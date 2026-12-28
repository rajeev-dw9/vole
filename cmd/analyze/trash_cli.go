package main

import (
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"slices"
	"sort"
	"strings"
	"sync"
	"syscall"
	"time"
)

// runTrashMode is `vole analyze --trash <path>...`: it moves each path to the
// Trash through the same guarded sink and the same operations-log audit as the
// interactive view, so a front end (the Vole desktop app) can offer "Move to
// Trash" without a second, weaker implementation of the checks.
//
// Output, one line per path as it was given, tab separated:
//
//	ok	<path>                 (stdout)
//	error	<path>	<reason>   (stderr)
//
// The exit status is 1 when any path failed, and 130 when it was stopped: the
// paths without a line then were not reached.
func runTrashMode(paths []string, stdout, stderr io.Writer) int {
	stop := make(chan os.Signal, 2)
	signal.Notify(stop, os.Interrupt, syscall.SIGTERM)
	defer signal.Stop(stop)
	return trashPaths(paths, stdout, stderr, stop)
}

// trashStopGrace is how long the item being moved may take to finish after a
// stop. Another drive's Trash is reached by copying, which can take minutes.
const trashStopGrace = 2 * time.Second

func trashPaths(paths []string, stdout, stderr io.Writer, stop <-chan os.Signal) int {
	if len(paths) == 0 {
		_, _ = fmt.Fprintln(stderr, "--trash needs at least one path")
		_, _ = fmt.Fprintln(stderr, "Use 'vole analyze --help' for usage information")
		return 1
	}

	// Deeper paths first, as in the interactive view, so a folder and something
	// inside it can be named in one call.
	ordered := append([]string(nil), paths...)
	sort.SliceStable(ordered, func(i, j int) bool {
		return trashPathDepth(ordered[i]) > trashPathDepth(ordered[j])
	})

	audit := newDeleteAudit(map[string]int64{})
	audit.begin()
	failed := false
	// One item named twice, or once with a trailing slash, moves once; the
	// other names report what became of it.
	results := make(map[string]error)
	var moved []string
	// What was moved is on record whole, however the run ends: the end of the
	// session, and the sizes measured before, which count the moved items.
	var books sync.Mutex
	closeBooks := func() {
		audit.end()
		if warning := audit.warning(); warning != "" {
			_, _ = fmt.Fprintf(stderr, "warning\t%s\n", trashField(warning))
		}
		if len(moved) > 0 {
			// The next --json run is another process. Only the folder that held the
			// item changed its time, so every folder above it, and the Trash, would
			// still pass as fresh with the old total and the old largest files.
			invalidateCacheAncestry(pathsChangedByTrashing(moved))
		}
	}
	stopped, done := make(chan struct{}), make(chan struct{})
	defer close(done)
	go func() {
		select {
		case <-stop:
		case <-done:
			return
		}
		close(stopped)
		select {
		case <-stop: // asked again
		case <-time.After(trashStopGrace):
		case <-done:
			return
		}
		books.Lock() // never given back: nothing may follow the end
		closeBooks()
		os.Exit(130)
	}()
	for _, path := range ordered {
		select {
		case <-stopped:
			books.Lock()
			closeBooks()
			return 130
		default:
		}
		key := trashPathKey(path)
		err, done := results[key]
		if !done {
			_, err = trashPathWithProgress(path, nil)
			books.Lock()
			results[key] = err
			audit.record(path, err)
			if err == nil {
				moved = append(moved, key)
			}
			books.Unlock()
		}
		if err != nil {
			failed = true
			_, _ = fmt.Fprintf(stderr, "error\t%s\t%s\n", trashField(path), trashField(err.Error()))
			continue
		}
		_, _ = fmt.Fprintf(stdout, "ok\t%s\n", trashField(path))
	}
	books.Lock()
	closeBooks()
	if failed {
		return 1
	}
	return 0
}

// pathsChangedByTrashing lists what has another size once these items were moved
// to the Trash: the items, also under the name of the folder that really holds
// each one, which can have been measured as well as the link leading there, and
// every Trash that may have taken them in.
func pathsChangedByTrashing(items []string) []string {
	changed := protectedTrashRoots()
	for _, item := range items {
		changed = append(changed, item)
		if holder, err := filepath.EvalSymlinks(filepath.Dir(item)); err == nil {
			changed = append(changed, filepath.Join(holder, filepath.Base(item)))
			changed = append(changed, volumeTrashesAbove(holder)...)
		}
	}
	slices.Sort(changed)
	return slices.Compact(changed)
}

// volumeTrashesAbove lists the volume Trash folders ($topdir/.Trash-$uid) in dir
// and above it: where an item of dir goes when it is not on the drive of the
// home Trash. Like that one, it keeps its own time when it takes something in.
func volumeTrashesAbove(dir string) []string {
	var found []string
	for {
		trash := filepath.Join(dir, fmt.Sprintf(".Trash-%d", os.Getuid()))
		if info, err := os.Lstat(trash); err == nil && info.IsDir() {
			found = append(found, trash)
		}
		if dir == filepath.Dir(dir) {
			return found
		}
		dir = filepath.Dir(dir)
	}
}

// trashPathKey names the item a path means. A path with ".." is refused as
// given, so it must not share a result with the path it would resolve to.
func trashPathKey(path string) string {
	if slices.Contains(strings.Split(path, string(filepath.Separator)), "..") {
		return path
	}
	return filepath.Clean(path)
}

func trashPathDepth(path string) int {
	return strings.Count(filepath.Clean(path), string(filepath.Separator))
}

// trashField keeps one value on one tab-separated line: a name holding a line
// break or a tab must never forge a second "ok" line for the caller to count.
func trashField(s string) string {
	return strings.NewReplacer("\\", "\\\\", "\n", "\\n", "\t", "\\t", "\r", "\\r").Replace(s)
}
