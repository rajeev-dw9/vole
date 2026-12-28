package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"syscall"
	"time"
)

// runWatchMode streams metrics continuously as newline-delimited JSON (one full
// MetricsSnapshot per line) using a single warm Collector, so rate metrics
// (network, disk IO) stay accurate across ticks.
func runWatchMode(interval time.Duration) int {
	return runWatchStdout(interval)
}

// runWatchStdout emits the first snapshot immediately (so the consumer paints
// without waiting a full interval), then mirrors the TUI cadence: the first
// usable fast snapshot is followed by an immediate full snapshot, and later
// ticks wait for the configured interval after each collection finishes. Returns
// the exit code: 0 when stdout closes (parent process gone).
func runWatchStdout(interval time.Duration) int {
	collector := NewCollector(processWatchOptionsFromFlags())
	enc := json.NewEncoder(os.Stdout)
	var schedule collectionSchedule

	for {
		result := collector.collectMode(schedule.nextMode(time.Now()))
		delay := schedule.recordCompletion(result, interval)
		if result.err != nil {
			fmt.Fprintf(os.Stderr, "status: collect failed: %v\n", result.err)
		}
		if !result.data.CollectedAt.IsZero() {
			if err := enc.Encode(result.data); err != nil {
				return watchEncodeExitCode(err, os.Stderr)
			}
		}
		time.Sleep(delay)
	}
}

// watchEncodeExitCode tells a closed stdout (parent died, nothing left to feed)
// from a real failure, such as a value JSON cannot hold or a full disk, which
// must not end the stream in silence.
func watchEncodeExitCode(err error, stderr io.Writer) int {
	if errors.Is(err, syscall.EPIPE) || errors.Is(err, os.ErrClosed) {
		return 0
	}
	_, _ = fmt.Fprintf(stderr, "status: cannot write snapshot: %v\n", err)
	return 1
}
