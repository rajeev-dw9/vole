package main

import (
	"bytes"
	"fmt"
	"strings"
	"testing"
	"time"

	tea "charm.land/bubbletea/v2"
	"github.com/charmbracelet/lipgloss"
)

// linuxRichSnapshot fills the cards only Linux has (memory pressure, zram,
// btrfs allocation) on top of a 20-core CPU, so the minimum layout is the
// tallest one the dashboard can draw.
func linuxRichSnapshot() MetricsSnapshot {
	cpu := CPUStatus{Usage: 25, LogicalCPU: 20}
	for i := range 20 {
		cpu.PerCore = append(cpu.PerCore, float64(i))
	}
	return MetricsSnapshot{
		CPU: cpu,
		Memory: MemoryStatus{
			Total: 16 << 30, Used: 8 << 30, Available: 8 << 30, SwapTotal: 4 << 30, SwapUsed: 1 << 30,
			Pressure: "warn",
			PSI:      &MemoryPressureStats{SomeAvg10: 3, SomeAvg60: 2, FullAvg10: 1},
			Zram:     &ZramStatus{Devices: 1, Original: 2 << 30, Compressed: 1 << 29, MemUsed: 1 << 29, Ratio: 4},
		},
		Disks: []DiskStatus{{
			Mount: "/", Device: "/dev/nvme0n1p2", Total: 100 << 30, Used: 50 << 30, Available: 50 << 30, Fstype: "btrfs",
			Btrfs: &BtrfsAlloc{DataTotal: 60 << 30, DataUsed: 40 << 30, MetadataTotal: 2 << 30, MetadataUsed: 1 << 30, Unallocated: 30 << 30, UnallocatedOK: true},
		}},
		Network:   []NetworkStatus{{Name: "eth0", RxRateMBs: 1, TxRateMBs: 0.5}},
		Batteries: []BatteryStatus{{Percent: 70, Status: "Discharging"}},
	}
}

func TestStatusViewFitsShortViewport(t *testing.T) {
	snapshot := linuxRichSnapshot()
	for _, width := range []int{120, 80} {
		for _, height := range []int{1, 10, 12, 20, 60} {
			t.Run(fmt.Sprintf("%dx%d", width, height), func(t *testing.T) {
				m := model{width: width, height: 60, schedule: collectionSchedule{hasSnapshot: true}, metrics: snapshot, cpuCores: 0, fullCollected: true}
				next, _ := m.Update(tea.WindowSizeMsg{Width: width, Height: height})
				m = next.(model)
				view := m.View().Content
				plain := stripANSI(view)
				got := lipgloss.Height(view)
				t.Logf("frame=%d terminal=%d", got, height)
				if !strings.Contains(plain, "◉ CPU") && !strings.Contains(plain, "Terminal too small") {
					t.Fatal("neither dashboard nor resize guidance visible")
				}
				for line := range strings.SplitSeq(view, "\n") {
					if lipgloss.Width(line) > width {
						t.Fatal("frame exceeds terminal width")
					}
				}
				if m.cpuCores != 0 {
					t.Fatal("resize changed saved core preference")
				}
				if got != height {
					t.Fatalf("frame is %d lines for a %d-row terminal", got, height)
				}
				grown, _ := m.Update(tea.WindowSizeMsg{Width: width, Height: 100})
				restored := grown.(model)
				rv := stripANSI(restored.View().Content)
				if strings.Count(rv, "Core") != 20 || lipgloss.Height(restored.View().Content) != 100 || !strings.Contains(rv, "Network") || strings.Contains(rv, "Terminal too small") {
					t.Fatal("tall resize did not recover")
				}
			})
		}
	}
}

// The guidance appears exactly when CPU, Memory and Disk do not fit, and names
// the height they need. The Linux rows (pressure, zram, btrfs) are part of it.
func TestStatusTooSmallMessageNamesTheSmallestUsableHeight(t *testing.T) {
	for _, width := range []int{120, 80, 60} {
		m := model{width: width, schedule: collectionSchedule{hasSnapshot: true}, metrics: linuxRichSnapshot(), fullCollected: true}
		smallest := 0
		for height := 40; height > 1; height-- {
			m.height = height
			if v := stripANSI(m.View().Content); strings.Contains(v, "Terminal too small") {
				smallest = height + 1
				break
			} else if !strings.Contains(v, "CPU") || !strings.Contains(v, "Memory") || !strings.Contains(v, "Disk") {
				t.Fatalf("%dx%d: a primary card is missing:\n%s", width, height, v)
			}
		}
		want := fmt.Sprintf("needs %dx%d, this window is %dx%d.", width, smallest, width, smallest-1)
		if v := stripANSI(m.View().Content); !strings.Contains(strings.Join(strings.Fields(v), " "), want) {
			t.Fatalf("message %q does not say %q", v, want)
		}
	}
}

// 80x24 is the usual size of a new terminal window: every card must show.
func TestStatusDashboardFitsAStandardTerminal(t *testing.T) {
	m := model{width: 80, height: 24, schedule: collectionSchedule{hasSnapshot: true}, metrics: linuxRichSnapshot(), fullCollected: true}
	view := stripANSI(m.View().Content)
	for _, title := range []string{"CPU", "Memory", "Disk", "Power", "Processes", "Network"} {
		if !strings.Contains(view, title) {
			t.Errorf("no %s card at 80x24:\n%s", title, view)
		}
	}
	if !strings.Contains(view, "50G free") {
		t.Errorf("the free space is cut off at 80x24:\n%s", view)
	}
	// With room for the animal it stays.
	m.width, m.height = 120, 60
	if view := stripANSI(m.View().Content); !strings.Contains(view, "=-=") {
		t.Errorf("the animal is gone from a tall window:\n%s", view)
	}
}

func TestStatusHeightFallbackFitsTinyWidths(t *testing.T) {
	for _, width := range []int{1, 2, 10, 30} {
		for _, height := range []int{1, 2, 10} {
			m := model{width: width, height: height, schedule: collectionSchedule{hasSnapshot: true}, catHidden: true}
			view := m.View().Content
			if lipgloss.Height(view) != height {
				t.Fatalf("%dx%d: rendered %d rows", width, height, lipgloss.Height(view))
			}
			for line := range strings.SplitSeq(view, "\n") {
				if lipgloss.Width(line) > width {
					t.Fatalf("%dx%d: line exceeds width: %q", width, height, line)
				}
			}
		}
	}
}

type heightTestRuntime struct {
	dashboard model
	ready     bool
}

func (m heightTestRuntime) Init() tea.Cmd {
	return tea.Sequence(func() tea.Msg { return tea.WindowSizeMsg{Width: m.dashboard.width, Height: m.dashboard.height} }, tea.Tick(150*time.Millisecond, func(time.Time) tea.Msg { return tea.Quit() }))
}

func (m heightTestRuntime) Update(msg tea.Msg) (tea.Model, tea.Cmd) {
	if _, ok := msg.(tea.WindowSizeMsg); ok {
		next, _ := m.dashboard.Update(msg)
		m.dashboard = next.(model)
		m.ready = true
	}
	return m, nil
}

func (m heightTestRuntime) View() tea.View {
	if !m.ready {
		return tea.NewView("")
	}
	return m.dashboard.View()
}

func TestStatusRendererShowsHeightFallback(t *testing.T) {
	for _, height := range []int{6, 60} {
		t.Run(fmt.Sprint(height), func(t *testing.T) {
			cpu := CPUStatus{Usage: 25, LogicalCPU: 20}
			for range 20 {
				cpu.PerCore = append(cpu.PerCore, 25)
			}
			m := model{width: 120, height: height, schedule: collectionSchedule{hasSnapshot: true}, metrics: MetricsSnapshot{CPU: cpu}, fullCollected: true}
			var out bytes.Buffer
			p := tea.NewProgram(heightTestRuntime{dashboard: m}, tea.WithInput(nil), tea.WithOutput(&out), tea.WithWindowSize(m.width, m.height), tea.WithoutSignalHandler())
			if _, err := p.Run(); err != nil {
				t.Fatal(err)
			}
			plain := stripANSI(out.String())
			hasCPU := strings.Contains(plain, "CPU")
			if hasCPU != (height == 60) {
				t.Fatalf("unexpected CPU visibility at height %d: %q", height, plain)
			}
			if strings.Contains(plain, "Terminal too small") != (height == 6) {
				t.Fatalf("unexpected resize guidance at height %d: %q", height, plain)
			}
		})
	}
}
