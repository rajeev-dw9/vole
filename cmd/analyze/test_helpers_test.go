package main

import (
	"os"
	"syscall"
	"testing"
	"time"
)

// useDuStub points the size probe at a stub du for the rest of the test.
func useDuStub(t *testing.T, stub string) {
	t.Helper()
	previous := duBinary
	duBinary = stub
	t.Cleanup(func() { duBinary = previous })
}

// expireFoldedWalk makes every folded folder look too large to walk in time, so
// the du that takes over is what gets tested.
func expireFoldedWalk(t *testing.T) {
	t.Helper()
	previous := foldedWalkTimeout
	foldedWalkTimeout = -time.Second
	t.Cleanup(func() { foldedWalkTimeout = previous })
}

// allocatedSize is what du counts for the named files.
func allocatedSize(t *testing.T, paths ...string) int64 {
	t.Helper()
	var total int64
	for _, path := range paths {
		var stat syscall.Stat_t
		if err := syscall.Lstat(path, &stat); err != nil {
			t.Fatal(err)
		}
		total += stat.Blocks * 512
	}
	return total
}

// scanHome returns a HOME for a test that applies a scan result. Applying one
// saves the cache in a goroutine nothing waits for, so a write can land while
// t.TempDir's cleanup is removing the folder and fail a test whose assertions
// all passed. This cleanup retries until that write has finished.
func scanHome(t *testing.T) string {
	t.Helper()
	home, err := os.MkdirTemp("", "vole-analyze-home-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		deadline := time.Now().Add(5 * time.Second)
		for {
			err := os.RemoveAll(home)
			if err == nil {
				return
			}
			if time.Now().After(deadline) {
				t.Errorf("remove test home: %v", err)
				return
			}
			time.Sleep(10 * time.Millisecond)
		}
	})
	return home
}
