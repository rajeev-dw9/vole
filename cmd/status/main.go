// Package main provides the mo status command for real-time system monitoring.
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"os"
	"strings"
	"time"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/colorprofile"
	"github.com/charmbracelet/lipgloss"
)

const (
	refreshInterval      = time.Second
	processWatchInterval = refreshInterval
	slowRefreshInterval  = 30 * time.Second
)

var (
	// Command-line flags
	jsonOutput       = flag.Bool("json", false, "output metrics as JSON instead of TUI")
	procCPUThreshold = flag.Float64("proc-cpu-threshold", 100, "alert when a process stays above this CPU percent")
	procCPUWindow    = flag.Duration("proc-cpu-window", 5*time.Minute, "continuous duration a process must exceed the CPU threshold")
	procCPUAlerts    = flag.Bool("proc-cpu-alerts", true, "enable persistent high-CPU process alerts")

	// Watch mode: stream NDJSON (one snapshot per line) from a single warm collector.
	watchMode     = flag.Bool("watch", false, "stream metrics continuously as newline-delimited JSON instead of the one-shot TUI/JSON")
	watchInterval = flag.String("interval", "", "with --watch, collection interval (e.g. 1s, 2s); defaults to 1s")
)

func shouldUseJSONOutput(forceJSON bool, stdout *os.File) bool {
	if forceJSON {
		return true
	}
	if stdout == nil {
		return false
	}
	info, err := stdout.Stat()
	if err != nil {
		return false
	}
	return (info.Mode() & os.ModeCharDevice) == 0
}

type tickMsg struct{}
type animTickMsg struct{ gen uint64 }

type model struct {
	collector     *Collector
	width         int
	height        int
	metrics       MetricsSnapshot
	errMessage    string
	schedule      collectionSchedule
	fullCollected bool
	lastUpdated   time.Time
	collecting    bool
	animFrame     int
	animGen       uint64 // current animation chain; ticks from older chains are dropped
	catHidden     bool   // true = hidden, false = visible
	cpuCores      int    // how many CPU cores to list; 0 = all
	metricsRev    uint64
	bodyCache     *statusBodyCache
}

type statusBodyCache struct {
	valid         bool
	rev           uint64
	width         int
	height        int
	cpuCores      int
	fullCollected bool
	catHidden     bool
	errMessage    string
	body          string
	hideMole      bool // the animal did not fit with this body
	needHeight    int  // > 0: nothing fits; the rows the smallest layout takes
}

// padViewToHeight ensures the rendered frame always overwrites the full
// terminal region by padding with empty lines up to the current height.
func padViewToHeight(view string, height int) string {
	if height <= 0 {
		return view
	}

	contentHeight := lipgloss.Height(view)
	if contentHeight >= height {
		return view
	}

	return view + strings.Repeat("\n", height-contentHeight)
}

func newModel() model {
	return model{
		collector: NewCollector(processWatchOptionsFromFlags()),
		catHidden: loadCatHidden(),
		cpuCores:  loadCPUCores(),
		bodyCache: &statusBodyCache{},
	}
}

func processWatchOptionsFromFlags() ProcessWatchOptions {
	return ProcessWatchOptions{
		Enabled:      *procCPUAlerts,
		CPUThreshold: *procCPUThreshold,
		Window:       *procCPUWindow,
	}
}

func validateFlags() error {
	if *procCPUThreshold < 0 || math.IsNaN(*procCPUThreshold) || math.IsInf(*procCPUThreshold, 0) {
		return fmt.Errorf("--proc-cpu-threshold must be a finite number >= 0")
	}
	if *procCPUWindow <= 0 {
		return fmt.Errorf("--proc-cpu-window must be > 0")
	}
	return nil
}

func (m model) Init() tea.Cmd {
	if m.catHidden {
		return tickAfter(0)
	}
	return tea.Batch(tickAfter(0), animTick(m.animGen))
}

func (m model) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	switch msg := msg.(type) {
	case tea.KeyPressMsg:
		key := msg.String()
		if msg.Mod&(tea.ModCtrl|tea.ModAlt|tea.ModMeta|tea.ModHyper|tea.ModSuper) != 0 {
			key = msg.Keystroke()
		}
		switch key {
		case "q", "esc", "ctrl+c":
			return m, tea.Quit
		case "k":
			// Toggle cat visibility and persist preference
			m.catHidden = !m.catHidden
			saveCatHidden(m.catHidden)
			// Retire any tick still in flight; showing starts one fresh chain.
			m.animGen++
			if !m.catHidden {
				return m, animTick(m.animGen)
			}
			return m, nil
		case "c":
			// Cycle how many CPU cores the card lists (2 → 4 → 8 → all) and persist.
			m.cpuCores = nextCPUCores(m.cpuCores)
			saveCPUCores(m.cpuCores)
			return m, nil
		}
	case tea.WindowSizeMsg:
		m.width = msg.Width
		m.height = msg.Height
		return m, nil
	case tickMsg:
		if m.collecting {
			return m, nil
		}
		m.collecting = true
		return m, m.collectCmd(m.schedule.nextMode(time.Now()))
	case collectionResult:
		if msg.err != nil {
			m.errMessage = msg.err.Error()
		} else {
			m.errMessage = ""
		}
		if !msg.data.CollectedAt.IsZero() {
			m.metrics = msg.data
			m.lastUpdated = msg.data.CollectedAt
			m.metricsRev++
		}
		if msg.mode == collectionFull && msg.err == nil {
			m.fullCollected = true
		}
		m.collecting = false
		delay := m.schedule.recordCompletion(msg, refreshInterval)
		return m, tickAfter(delay)
	case animTickMsg:
		if m.catHidden || msg.gen != m.animGen {
			return m, nil
		}
		m.animFrame++
		return m, animTickWithSpeed(m.animGen, m.metrics.CPU.Usage)
	}
	return m, nil
}

func (m model) View() tea.View {
	view := tea.NewView(m.renderView())
	view.AltScreen = true
	return view
}

// primaryCards are CPU, Memory and Disk. A window too short even for these gets
// the resize message.
const primaryCards = 3

func (m model) renderView() string {
	if !m.schedule.hasSnapshot {
		return "Loading..."
	}

	termWidth := m.width
	if termWidth <= 0 {
		termWidth = 80
	}

	alertBar := renderProcessAlertBar(
		m.metrics.ProcessAlerts,
		m.metrics.ProcessStale,
		m.metrics.ProcessCollectedAt,
		termWidth,
	)
	assembleOutput := func(cardBody string, hideMole bool) string {
		// Combine header, mole, and cards with consistent spacing
		header, mole := renderHeader(m.metrics, m.errMessage, m.animFrame, termWidth, hideMole)
		parts := []string{header}
		if alertBar != "" {
			parts = append(parts, alertBar)
		}
		if mole != "" {
			parts = append(parts, mole)
		}
		parts = append(parts, cardBody)
		return lipgloss.JoinVertical(lipgloss.Left, parts...)
	}

	// Fast path for cat-animation ticks: cards, alert bar, and terminal size
	// stay fixed across frames, so reuse cached rendered card body.
	if m.bodyCache != nil && m.bodyCache.valid &&
		m.bodyCache.rev == m.metricsRev &&
		m.bodyCache.width == termWidth &&
		m.bodyCache.height == m.height &&
		m.bodyCache.cpuCores == m.cpuCores &&
		m.bodyCache.fullCollected == m.fullCollected &&
		m.bodyCache.catHidden == m.catHidden &&
		m.bodyCache.errMessage == m.errMessage {
		if m.bodyCache.needHeight > 0 {
			return padViewToHeight(renderTerminalTooSmall(termWidth, m.height, m.bodyCache.needHeight), m.height)
		}
		return padViewToHeight(assembleOutput(m.bodyCache.body, m.bodyCache.hideMole), m.height)
	}

	cpuCores := m.cpuCores
	hideMole := m.catHidden
	twoColumns := termWidth > 80
	droppedCards := 0
	cardCount := 0

	var body, output string
	render := func() {
		// Two columns also fit a standard 80-column window, just not by default.
		cardWidth := max(24, termWidth/2-4)
		if !twoColumns {
			cardWidth = termWidth
			if cardWidth > 2 {
				cardWidth -= 2
			}
		}
		cards := buildCards(m.metrics, cardWidth, cpuCores, m.fullCollected)
		cardCount = len(cards)
		cards = cards[:max(cardCount-droppedCards, 0)]
		if twoColumns {
			body = renderTwoColumns(cards, termWidth)
		} else {
			rendered := make([]string, 0, len(cards)*2)
			for i, c := range cards {
				if i > 0 {
					rendered = append(rendered, "")
				}
				rendered = append(rendered, renderCard(c, cardWidth))
			}
			body = lipgloss.JoinVertical(lipgloss.Left, rendered...)
		}
		output = assembleOutput(body, hideMole)
	}
	tooTall := func() bool { return m.height > 0 && lipgloss.Height(output) > m.height }

	// The frame has no scrollback, so a short window gives up the least useful
	// rows first: extra cores (on a 20-core host "all" adds ~18 lines), the
	// animal, the single column, then cards from the end. The stored preferences
	// are untouched, so a taller window gets everything back.
	render()
	for tooTall() && cpuCores != cpuCoresCycle[0] {
		cpuCores = smallerCPUCores(cpuCores)
		render()
	}
	if tooTall() && !hideMole {
		hideMole = true
		render()
	}
	if tooTall() && !twoColumns && termWidth >= twoColumnsMinWidth {
		twoColumns = true
		render()
	}
	for tooTall() && cardCount-droppedCards > primaryCards {
		droppedCards++
		render()
	}
	// Still taller than the window: the terminal clips the frame from the top,
	// hiding the heading, so say so instead.
	needHeight := 0
	if tooTall() {
		needHeight = lipgloss.Height(output)
		output = renderTerminalTooSmall(termWidth, m.height, needHeight)
	}
	if m.bodyCache != nil {
		m.bodyCache.valid = true
		m.bodyCache.rev = m.metricsRev
		m.bodyCache.width = termWidth
		m.bodyCache.height = m.height
		m.bodyCache.cpuCores = m.cpuCores
		m.bodyCache.fullCollected = m.fullCollected
		m.bodyCache.catHidden = m.catHidden
		m.bodyCache.errMessage = m.errMessage
		m.bodyCache.body = body
		m.bodyCache.hideMole = hideMole
		m.bodyCache.needHeight = needHeight
	}
	return padViewToHeight(output, m.height)
}

func (m model) collectCmd(mode collectionMode) tea.Cmd {
	return func() tea.Msg {
		return m.collector.collectMode(mode)
	}
}

func tickAfter(delay time.Duration) tea.Cmd {
	return tea.Tick(delay, func(time.Time) tea.Msg { return tickMsg{} })
}

func animTick(gen uint64) tea.Cmd {
	return tea.Tick(200*time.Millisecond, func(time.Time) tea.Msg { return animTickMsg{gen: gen} })
}

func animTickWithSpeed(gen uint64, cpuUsage float64) tea.Cmd {
	// Higher CPU = faster animation.
	interval := max(300-int(cpuUsage*2.5), 50)
	return tea.Tick(time.Duration(interval)*time.Millisecond, func(time.Time) tea.Msg { return animTickMsg{gen: gen} })
}

// runJSONMode collects metrics once and outputs as JSON.
func runJSONMode() {
	collector := NewCollector(processWatchOptionsFromFlags())

	data, err := collector.Collect()
	if code := writeJSONSnapshot(os.Stdout, os.Stderr, data, err); code != 0 {
		os.Exit(code)
	}
}

// writeJSONSnapshot follows the watch stream and the dashboard: one failed
// collector is reported on stderr, and the metrics that did succeed are still
// printed and exit 0. A snapshot with no core metrics, or an encoding error, fails.
func writeJSONSnapshot(stdout, stderr io.Writer, data MetricsSnapshot, err error) int {
	if err != nil {
		_, _ = fmt.Fprintf(stderr, "status: collect failed: %v\n", err)
	}
	if !hasCoreMetrics(data) {
		if err == nil {
			_, _ = fmt.Fprintln(stderr, "status: collect failed: no metrics collected")
		}
		return 1
	}

	encoder := json.NewEncoder(stdout)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(data); err != nil {
		_, _ = fmt.Fprintf(stderr, "error encoding JSON: %v\n", err)
		return 1
	}
	return 0
}

// CollectedAt records the attempt even if every collector failed. Core metrics
// establish a usable sample; idle CPU and an empty process list are valid too.
func hasCoreMetrics(data MetricsSnapshot) bool {
	if data.CPU.LogicalCPU > 0 || data.Memory.Total > 0 || data.ProcessCollectedAt != nil {
		return true
	}
	for _, disk := range data.Disks {
		if disk.Total > 0 {
			return true
		}
	}
	return false
}

// runTUIMode runs the interactive terminal UI.
func runTUIMode() {
	// Lip Gloss has already adapted the styles to the terminal's color profile.
	p := tea.NewProgram(newModel(), tea.WithColorProfile(colorprofile.TrueColor))
	if _, err := p.Run(); err != nil {
		fmt.Fprintf(os.Stderr, "system status error: %v\n", err)
		os.Exit(1)
	}
}

func parseWatchInterval(raw string) (time.Duration, error) {
	if raw == "" {
		return refreshInterval, nil
	}

	d, err := time.ParseDuration(raw)
	if err != nil {
		return 0, fmt.Errorf("invalid --interval %q (want e.g. 1s, 2s): %w", raw, err)
	}
	if d <= 0 {
		return 0, fmt.Errorf("invalid --interval %q (must be > 0)", raw)
	}
	return d, nil
}

// usageText is the help every other Mole subcommand prints by hand. The Go flag
// package would otherwise render "Usage of /usr/local/bin/status-go:", naming a
// bundled binary the user never typed, so the text is written out here instead.
const usageText = `Usage: vole status [OPTIONS]

Monitor system health. Without options it opens the interactive dashboard, and
switches to a single JSON snapshot when stdout is not a terminal.

Options:
  --json                          Output one metrics snapshot as JSON
  --watch                         Stream snapshots as newline-delimited JSON
  --interval DURATION             With --watch, collection interval (default 1s)
  --proc-cpu-alerts               Enable high-CPU process alerts (default true)
  --proc-cpu-threshold PERCENT    Alert above this CPU percent (default 100)
  --proc-cpu-window DURATION      Time above the threshold before alerting (default 5m)
  -h, --help                      Show this help message

Examples:
  vole status                       Interactive dashboard
  vole status --json                One machine-readable snapshot
  vole status --watch --interval 2s Continuous NDJSON stream
`

// parseArgs applies Mole's CLI conventions to the flag package: help goes to
// stdout and exits 0, and a bad invocation goes to stderr and exits 1 the way
// every bash subcommand does, rather than the flag package's stderr-and-2.
// It returns the exit code and whether main should keep running.
func parseArgs(args []string, stdout, stderr io.Writer) (int, bool) {
	flag.CommandLine.Init("vole status", flag.ContinueOnError)
	// Parse must not print: this function decides which stream each message
	// belongs on, and the default handler writes usage to stderr for both.
	flag.CommandLine.SetOutput(io.Discard)
	flag.CommandLine.Usage = func() {}

	err := flag.CommandLine.Parse(args)
	// Parse stops at the first non-flag, so anything left over was never read.
	if err == nil && flag.CommandLine.NArg() > 0 {
		err = fmt.Errorf("unexpected argument: %s", flag.CommandLine.Arg(0))
	}
	switch {
	case errors.Is(err, flag.ErrHelp):
		_, _ = fmt.Fprint(stdout, usageText)
		return 0, false
	case err != nil:
		_, _ = fmt.Fprintln(stderr, err)
		_, _ = fmt.Fprintln(stderr, "Use 'vole status --help' for usage information")
		return 1, false
	}

	if err := validateFlags(); err != nil {
		_, _ = fmt.Fprintln(stderr, err)
		_, _ = fmt.Fprintln(stderr, "Use 'vole status --help' for usage information")
		return 1, false
	}
	return 0, true
}

func main() {
	if code, keepGoing := parseArgs(os.Args[1:], os.Stdout, os.Stderr); !keepGoing {
		os.Exit(code)
	}

	if *watchMode {
		interval, err := parseWatchInterval(*watchInterval)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			fmt.Fprintln(os.Stderr, "Use 'vole status --help' for usage information")
			os.Exit(1)
		}
		os.Exit(runWatchMode(interval))
	}

	if shouldUseJSONOutput(*jsonOutput, os.Stdout) {
		runJSONMode()
	} else {
		runTUIMode()
	}
}

func activeAlerts(alerts []ProcessAlert) []ProcessAlert {
	var active []ProcessAlert
	for _, alert := range alerts {
		if alert.Status == "active" {
			active = append(active, alert)
		}
	}
	return active
}
