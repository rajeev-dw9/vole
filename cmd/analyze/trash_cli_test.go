package main

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"
)

// isolateTrashAndLog also keeps the operations log of a --trash run inside the
// test home, whatever XDG_STATE_HOME the developer's shell exports.
func isolateTrashAndLog(t *testing.T) string {
	t.Helper()
	home := isolateTrash(t)
	t.Setenv("XDG_STATE_HOME", filepath.Join(home, ".local", "state"))
	// The package's TestMain switches the log off for every other test.
	t.Setenv("MO_NO_OPLOG", "")
	return home
}

func TestRunTrashModeMovesAllowedPathsAndRefusesProtectedOnes(t *testing.T) {
	home := isolateTrashAndLog(t)
	work := t.TempDir()
	folder := filepath.Join(work, "project", "build")
	inside := filepath.Join(folder, "out.bin")
	if err := os.MkdirAll(folder, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(inside, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	sshKey := filepath.Join(home, ".ssh", "id_ed25519")
	if err := os.MkdirAll(filepath.Dir(sshKey), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(sshKey, []byte("key"), 0o600); err != nil {
		t.Fatal(err)
	}

	var stdout, stderr bytes.Buffer
	// A folder and a file inside it in one call: the deeper path goes first.
	code := runTrashMode([]string{folder, inside, sshKey, "/usr/bin/env", home}, &stdout, &stderr)
	if code != 1 {
		t.Fatalf("exit code = %d, want 1 when any path is refused", code)
	}
	for _, want := range []string{"ok\t" + inside + "\n", "ok\t" + folder + "\n"} {
		if !strings.Contains(stdout.String(), want) {
			t.Fatalf("stdout missing %q:\n%s", want, stdout.String())
		}
	}
	if strings.Index(stdout.String(), inside) > strings.Index(stdout.String(), "ok\t"+folder+"\n") {
		t.Fatalf("deeper path must be moved first:\n%s", stdout.String())
	}
	for _, refused := range []string{sshKey, "/usr/bin/env", home} {
		if !strings.Contains(stderr.String(), "error\t"+refused+"\t") {
			t.Fatalf("stderr missing refusal for %s:\n%s", refused, stderr.String())
		}
		if strings.Contains(stdout.String(), "ok\t"+refused+"\n") {
			t.Fatalf("%s must never be reported as moved", refused)
		}
	}
	if _, err := os.Stat(sshKey); err != nil {
		t.Fatalf("protected file is gone: %v", err)
	}
	if _, err := os.Lstat(folder); !os.IsNotExist(err) {
		t.Fatalf("folder should be in the Trash, stat err = %v", err)
	}
	// The move is on record for `vole history`, like one made in the TUI.
	log, err := os.ReadFile(filepath.Join(home, ".local", "state", "vole", "operations.log"))
	if err != nil {
		t.Fatalf("operations log missing: %v", err)
	}
	if !strings.Contains(string(log), "TRASHED "+folder) || !strings.Contains(string(log), "FAILED "+sshKey) {
		t.Fatalf("operations log incomplete:\n%s", log)
	}
}

func TestRunTrashModeNeedsAPath(t *testing.T) {
	var stdout, stderr bytes.Buffer
	if code := runTrashMode(nil, &stdout, &stderr); code != 1 {
		t.Fatalf("exit code = %d, want 1", code)
	}
	if stdout.Len() != 0 || !strings.Contains(stderr.String(), "--trash needs at least one path") {
		t.Fatalf("unexpected output: stdout=%q stderr=%q", stdout.String(), stderr.String())
	}
}

func TestRunTrashModeKeepsOneLinePerPath(t *testing.T) {
	isolateTrashAndLog(t)
	var stdout, stderr bytes.Buffer
	odd := "/nonexistent/a\tb\nok\t/forged"
	if code := runTrashMode([]string{odd}, &stdout, &stderr); code != 1 {
		t.Fatalf("exit code = %d, want 1", code)
	}
	if stdout.Len() != 0 {
		t.Fatalf("a failed path must print nothing on stdout, got %q", stdout.String())
	}
	if n := strings.Count(strings.TrimRight(stderr.String(), "\n"), "\n"); n != 0 {
		t.Fatalf("one path must stay one line, got %d line breaks:\n%s", n, stderr.String())
	}
}

func TestRunTrashModeRepeatsTheResultOfARepeatedPath(t *testing.T) {
	isolateTrashAndLog(t)
	parent := filepath.Join(t.TempDir(), "par")
	child := filepath.Join(parent, "ch")
	if err := os.MkdirAll(child, 0o755); err != nil {
		t.Fatal(err)
	}
	var stdout, stderr bytes.Buffer
	// The trailing slash must not make the parent look as deep as the child.
	if code := runTrashMode([]string{parent + "/", child, parent}, &stdout, &stderr); code != 0 {
		t.Fatalf("exit code = %d, stderr:\n%s", code, &stderr)
	}
	if want := "ok\t" + child + "\nok\t" + parent + "/\nok\t" + parent + "\n"; stdout.String() != want {
		t.Fatalf("stdout = %q, want %q", stdout.String(), want)
	}
}

func TestRunTrashModeRefusesTraversalBesideTheRealPath(t *testing.T) {
	isolateTrashAndLog(t)
	item := filepath.Join(t.TempDir(), "item")
	if err := os.WriteFile(item, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	odd := filepath.Dir(item) + "/x/../item"
	var stdout, stderr bytes.Buffer
	if code := runTrashMode([]string{odd, item}, &stdout, &stderr); code != 1 ||
		stdout.String() != "ok\t"+item+"\n" || !strings.Contains(stderr.String(), "error\t"+odd+"\t") {
		t.Fatalf("code=%d stdout=%q stderr=%q", code, &stdout, &stderr)
	}
}

// The Trash of another drive must be measured again after it took something in,
// or the app shows the size it had before.
func TestVolumeTrashesAbove(t *testing.T) {
	drive := t.TempDir()
	trash := filepath.Join(drive, fmt.Sprintf(".Trash-%d", os.Getuid()))
	folder := filepath.Join(drive, "a", "b")
	for _, path := range []string{trash, folder} {
		if err := os.MkdirAll(path, 0o700); err != nil {
			t.Fatal(err)
		}
	}
	if got := volumeTrashesAbove(folder); !slices.Contains(got, trash) {
		t.Fatalf("volumeTrashesAbove = %q, want %q in it", got, trash)
	}
}

// writeFunc lets a test act the moment a line is written.
type writeFunc func([]byte) (int, error)

func (f writeFunc) Write(p []byte) (int, error) { return f(p) }

func TestStoppedTrashRunClosesItsBooks(t *testing.T) {
	home := isolateTrashAndLog(t)
	work := t.TempDir()
	var paths []string
	for i := range 50 {
		path := filepath.Join(work, fmt.Sprintf("file%02d", i))
		if err := os.WriteFile(path, []byte("x"), 0o644); err != nil {
			t.Fatal(err)
		}
		paths = append(paths, path)
	}
	stop := make(chan os.Signal, 1)
	lines := 0
	stdout := writeFunc(func(p []byte) (int, error) {
		lines++
		if lines == 3 {
			stop <- os.Interrupt
			time.Sleep(50 * time.Millisecond)
		}
		return len(p), nil
	})
	var stderr bytes.Buffer
	if code := trashPaths(paths, stdout, &stderr, stop); code != 130 {
		t.Fatalf("exit code = %d, want 130: %s", code, stderr.String())
	}
	left := 0
	for _, path := range paths {
		if _, err := os.Lstat(path); err == nil {
			left++
		}
	}
	if left == 0 || left != len(paths)-lines {
		t.Fatalf("%d files left after %d were reported as moved", left, lines)
	}
	log, err := os.ReadFile(filepath.Join(home, ".local", "state", "vole", "operations.log"))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(string(log), "session ended at ") || strings.Count(string(log), "TRASHED") != lines {
		t.Fatalf("the log does not close with what was moved:\n%s", log)
	}
}
