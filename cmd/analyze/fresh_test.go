package main

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

const testMiB = 1 << 20

func largeFileNames(out jsonOutput) []string {
	var names []string
	for _, f := range out.LargeFiles {
		names = append(names, f.Name)
	}
	return names
}

// manyFiles makes dir large enough for its result to be cached on disk.
func manyFiles(t *testing.T, dir string) {
	t.Helper()
	for i := range subdirCacheMinFiles + 1 {
		writeFileWithSize(t, filepath.Join(dir, "f"+strings.Repeat("x", i%7)+string(rune('a'+i%26))+strings.Repeat("y", i/26)), 1)
	}
}

func TestFreshDirectoryScanIgnoresCachedSizes(t *testing.T) {
	home := scanHome(t)
	t.Setenv("HOME", home)
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)

	root := filepath.Join(home, "Videos")
	big := filepath.Join(root, "a", "b", "clip.mov")
	writeFileWithSize(t, big, 4*testMiB)
	manyFiles(t, filepath.Join(root, "a", "b"))
	before := performScanForJSON(root, false, scanCacheReuse)
	if before.TotalSize < 4*testMiB {
		t.Fatalf("first scan = %d", before.TotalSize)
	}
	if err := os.Remove(big); err != nil {
		t.Fatal(err)
	}

	if got := performScanForJSON(root, false, scanCacheReuse); got.TotalSize != before.TotalSize {
		t.Fatalf("cached scan = %d; the fixture must have a cache for --fresh to ignore", got.TotalSize)
	}
	fresh := performScanForJSON(root, false, scanCacheBypass)
	if fresh.TotalSize != before.TotalSize-4*testMiB || slices.Contains(largeFileNames(fresh), "clip.mov") {
		t.Fatalf("fresh scan = %d with %v, want the file gone", fresh.TotalSize, largeFileNames(fresh))
	}
	// The fresh result replaced the stale one.
	if again := performScanForJSON(root, false, scanCacheReuse); again.TotalSize != fresh.TotalSize {
		t.Fatalf("cached scan after a fresh one = %d, want %d", again.TotalSize, fresh.TotalSize)
	}
}

func TestFreshOverviewForgetsARowThatIsNowEmpty(t *testing.T) {
	home := scanHome(t)
	t.Setenv("HOME", home)
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)

	row := filepath.Join(home, "store")
	if err := os.MkdirAll(row, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := storeOverviewSize(row, 80*testMiB); err != nil {
		t.Fatal(err)
	}
	entries := []dirEntry{{Name: "Store", Path: row, IsDir: true, Size: -1}}
	if got := performOverviewScanForJSONWithEntries("/", nil, entries, scanCacheReuse); got.TotalSize != 80*testMiB {
		t.Fatalf("overview = %d, want the stored measurement", got.TotalSize)
	}
	for _, policy := range []scanCachePolicy{scanCacheBypass, scanCacheReuse} {
		if got := performOverviewScanForJSONWithEntries("/", nil, entries, policy); got.TotalSize >= testMiB {
			t.Fatalf("overview after a fresh one = %d, want the empty folder", got.TotalSize)
		}
	}
}

func TestFreshOverviewForgetsFolderScansBelowItsRows(t *testing.T) {
	home := scanHome(t)
	t.Setenv("HOME", home)
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)

	root := filepath.Join(home, "Proj")
	big := filepath.Join(root, "a", "b", "c", "f.sql")
	writeFileWithSize(t, big, 4*testMiB)
	manyFiles(t, filepath.Dir(big))
	before := performScanForJSON(root, false, scanCacheReuse)
	_ = performScanForJSON(home, false, scanCacheReuse)
	if err := os.Remove(big); err != nil {
		t.Fatal(err)
	}
	if got := performScanForJSON(root, false, scanCacheReuse); got.TotalSize != before.TotalSize {
		t.Fatalf("cached scan = %d; the fixture must have a cache for --fresh to forget", got.TotalSize)
	}

	performOverviewScanForJSONWithEntries("/", nil, []dirEntry{{Name: "Home", Path: home, IsDir: true, Size: -1}}, scanCacheBypass)
	for _, path := range []string{home, root} {
		got := performScanForJSON(path, false, scanCacheReuse)
		if got.TotalSize >= 4*testMiB || slices.Contains(largeFileNames(got), "f.sql") {
			t.Fatalf("%s after a fresh overview = %d with %v, want the file gone", path, got.TotalSize, largeFileNames(got))
		}
	}
}

// "Measure again" on the home and then back to the overview: its rows inside the
// home must not keep the sizes from before.
func TestFreshFolderScanForgetsOverviewSizesBelowIt(t *testing.T) {
	home := scanHome(t)
	t.Setenv("HOME", home)
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)

	link := filepath.Join(t.TempDir(), "home")
	if err := os.Symlink(home, link); err != nil {
		t.Fatal(err)
	}
	inside, beside := filepath.Join(home, ".cache"), home+"-other"
	for _, root := range []string{home, link} {
		for _, path := range []string{home, inside, beside} {
			if err := storeOverviewSize(path, 5*testMiB); err != nil {
				t.Fatal(err)
			}
		}
		performScanForJSON(root, false, scanCacheBypass)
		if size, err := loadStoredOverviewSize(inside); err == nil {
			t.Fatalf("fresh scan of %s: the row inside still says %d", root, size)
		}
		if _, err := loadStoredOverviewSize(beside); err != nil {
			t.Fatalf("a folder outside lost its size: %v", err)
		}
	}
}

// The view that moved something to the Trash is not the only one that changed.
func TestInteractiveDeleteForgetsTheSizeOfTheTrash(t *testing.T) {
	home := scanHome(t)
	t.Setenv("HOME", home)
	t.Setenv("XDG_DATA_HOME", "")
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)

	folder := filepath.Join(home, "P")
	removed := filepath.Join(folder, "big")
	trash := filepath.Join(home, ".local", "share", "Trash")
	music := filepath.Join(home, "Music")
	for _, path := range []string{folder, trash, music} {
		if err := os.MkdirAll(path, 0o700); err != nil {
			t.Fatal(err)
		}
		if err := storeOverviewSize(path, 3*testMiB); err != nil {
			t.Fatal(err)
		}
	}
	m := newModel(folder, false)
	m.overviewSizeCache = map[string]int64{trash: 3 * testMiB, music: 3 * testMiB}
	m.deleting = true
	updated, _ := m.Update(deleteProgressMsg{done: true, count: 1, path: removed})
	m = updated.(model)
	if _, err := loadStoredOverviewSize(trash); err == nil {
		t.Fatal("the Trash keeps its size from before the move")
	}
	if _, ok := m.overviewSizeCache[trash]; ok {
		t.Fatal("the model keeps the size of the Trash from before the move")
	}
	if _, ok := m.overviewSizeCache[music]; !ok {
		t.Fatal("a folder that did not change lost its size")
	}
	if _, err := loadStoredOverviewSize(music); err != nil {
		t.Fatalf("a folder that did not change lost its stored size: %v", err)
	}
}

func TestTrashModeRefreshesFoldersAbove(t *testing.T) {
	home := isolateTrashAndLog(t)
	resetOverviewSnapshotForTest()
	t.Cleanup(resetOverviewSnapshotForTest)

	root := filepath.Join(home, "proj")
	big := filepath.Join(root, "a", "b", "deep", "big.bin")
	writeFileWithSize(t, big, 4*testMiB)
	manyFiles(t, filepath.Join(root, "a", "b"))
	before := performScanForJSON(root, false, scanCacheReuse)
	if !slices.Contains(largeFileNames(before), "big.bin") {
		t.Fatalf("large files = %v", largeFileNames(before))
	}
	trash := filepath.Join(home, ".local", "share", "Trash")
	for _, path := range []string{home, trash} {
		if err := storeOverviewSize(path, 80*testMiB); err != nil {
			t.Fatal(err)
		}
	}

	if code := runTrashMode([]string{big, filepath.Join(home, "missing")}, io.Discard, io.Discard); code != 1 {
		t.Fatalf("exit code = %d, want 1 for the missing path", code)
	}
	after := performScanForJSON(root, false, scanCacheReuse)
	if after.TotalSize != before.TotalSize-4*testMiB || slices.Contains(largeFileNames(after), "big.bin") {
		t.Fatalf("after the move: %d with %v, want %d without big.bin",
			after.TotalSize, largeFileNames(after), before.TotalSize-4*testMiB)
	}
	for _, path := range []string{home, trash} {
		if size, err := loadStoredOverviewSize(path); err == nil {
			t.Fatalf("%s still has the overview size %d", path, size)
		}
	}
}

func TestLargestFilesIncludeDatabasesAndDumps(t *testing.T) {
	t.Setenv("HOME", scanHome(t))
	root := t.TempDir()
	want := []string{"dump.sql", "app.db", "export.json"}
	for i, name := range want {
		writeFileWithSize(t, filepath.Join(root, name), (5-i)*testMiB)
	}
	if got := largeFileNames(performScanForJSON(root, false, scanCacheReuse)); !slices.Equal(got, want) {
		t.Fatalf("large files = %v, want %v", got, want)
	}
}

func TestFoldedDirectoriesShareHardlinks(t *testing.T) {
	t.Setenv("HOME", scanHome(t))
	root := t.TempDir()
	store := filepath.Join(root, "store", "pkg.bin")
	writeFileWithSize(t, store, 2*testMiB)
	for _, project := range []string{"one", "two", "three"} {
		dir := filepath.Join(root, project, "node_modules")
		if err := os.MkdirAll(dir, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.Link(store, filepath.Join(dir, "pkg.bin")); err != nil {
			t.Skipf("hard links unsupported here: %v", err)
		}
	}
	// Twice: which folder gets the bytes differs, so no part may be reused.
	for range 2 {
		if got := performScanForJSON(root, false, scanCacheReuse); got.TotalSize != allocatedSize(t, store) {
			t.Fatalf("total = %d, want the stored file once, %d", got.TotalSize, allocatedSize(t, store))
		}
	}
}

func TestLinkedCacheHasAnOverviewSizeAndCountsOnce(t *testing.T) {
	for _, tc := range []struct {
		name   string
		inHome bool
	}{{"another place", false}, {"a folder in Home", true}} {
		t.Run(tc.name, func(t *testing.T) {
			home := scanHome(t)
			t.Setenv("HOME", home)
			useMountTable(t, newMountTable(nil))
			resetOverviewSnapshotForTest()
			t.Cleanup(resetOverviewSnapshotForTest)

			target := filepath.Join(t.TempDir(), "cache")
			if tc.inHome {
				target = filepath.Join(home, "big", "cache")
			}
			writeFileWithSize(t, filepath.Join(target, "pip", "wheel"), 3*testMiB)
			writeFileWithSize(t, filepath.Join(home, "notes"), testMiB)
			cache := filepath.Join(home, homeCacheDirName)
			if err := os.Symlink(target, cache); err != nil {
				t.Fatal(err)
			}

			out := performOverviewScanForJSONWithEntries("/", nil, []dirEntry{
				{Name: "Home", Path: home, IsDir: true, Size: -1},
				{Name: "User Cache", Path: cache, IsDir: true, Size: -1},
				{Name: "pip Cache", Path: filepath.Join(cache, "pip"), IsDir: true, Size: -1},
			}, scanCacheReuse)
			if i := slices.IndexFunc(out.Entries, func(e jsonEntry) bool { return e.Name == "User Cache" }); i < 0 || out.Entries[i].Size < 3*testMiB {
				t.Fatalf("no measured User Cache row: %+v", out.Entries)
			}
			// Directory blocks add a few KiB.
			if out.TotalSize < 4*testMiB || out.TotalSize > 4*testMiB+testMiB/4 {
				t.Fatalf("total = %d, want the 3 MiB cache and the 1 MiB file once", out.TotalSize)
			}
		})
	}
}

func TestLinkedFolderFallbackWalkFollowsTheRoot(t *testing.T) {
	target := t.TempDir()
	file := filepath.Join(target, "data")
	writeFileWithSize(t, file, 8192)
	link := filepath.Join(t.TempDir(), "link")
	if err := os.Symlink(target, link); err != nil {
		t.Fatal(err)
	}
	if size, err := getDirectoryLogicalSizeWithExclude(context.Background(), link, "", nil); err != nil || size != allocatedSize(t, file) {
		t.Fatalf("size = %d, %v, want %d", size, err, allocatedSize(t, file))
	}
}

func TestJSONKeepsTheRawBytesOfANonUTF8Name(t *testing.T) {
	t.Setenv("HOME", scanHome(t))
	root := t.TempDir()
	odd := filepath.Join(root, "caf\xe9.bin")
	writeFileWithSize(t, odd, 2*testMiB)
	writeFileWithSize(t, filepath.Join(root, "café.txt"), 1)

	encoded, err := json.Marshal(performScanForJSON(root, false, scanCacheReuse))
	if err != nil {
		t.Fatal(err)
	}
	var out struct {
		LargeFiles []jsonFileEntry `json:"large_files"`
	}
	if err := json.Unmarshal(encoded, &out); err != nil {
		t.Fatal(err)
	}
	if len(out.LargeFiles) != 1 {
		t.Fatalf("large files = %+v", out.LargeFiles)
	}
	if raw, err := base64.StdEncoding.DecodeString(out.LargeFiles[0].PathB64); err != nil || string(raw) != odd {
		t.Fatalf("path_b64 names %q, %v, want %q", raw, err, odd)
	}
	if n := strings.Count(string(encoded), `"path_b64"`); n != 2 {
		t.Fatalf("path_b64 appears %d times, want the entry and the large file only:\n%s", n, encoded)
	}
}

func TestJSONSaysWhatWasNotMeasured(t *testing.T) {
	entries := jsonEntriesFromDirEntries([]dirEntry{
		{Name: "nas", Path: "/x/nas", IsDir: true, Mounted: true},
		{Name: "locked", Path: "/x/locked", IsDir: true, State: scanUnavailable},
		{Name: "empty", Path: "/x/empty", IsDir: true},
	}, false, nil)
	for i, want := range []bool{true, true, false} {
		encoded, err := json.Marshal(entries[i])
		if err != nil {
			t.Fatal(err)
		}
		if got := strings.Contains(string(encoded), `"measured":false`); got != want {
			t.Errorf("%s: measured:false = %t, want %t: %s", entries[i].Name, got, want, encoded)
		}
	}
}

func TestOldDownloadsRowNamesItsAge(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	downloads, other := filepath.Join(home, "Downloads"), filepath.Join(home, ".ollama")
	rows := []dirEntry{{Path: downloads, IsDir: true, Size: 5}, {Path: other, IsDir: true, Size: 5}}
	got := jsonEntriesFromDirEntries(rows, true, map[string]bool{downloads: true, other: true})
	if got[0].OlderThanDays != oldDownloadsDays || got[1].OlderThanDays != 0 {
		t.Fatalf("older_than_days = %d and %d, want %d and none", got[0].OlderThanDays, got[1].OlderThanDays, oldDownloadsDays)
	}
}
