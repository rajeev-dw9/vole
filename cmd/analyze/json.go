package main

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"time"
	"unicode/utf8"
)

type jsonOutput struct {
	ScanStatus scanState       `json:"scan_status"`
	Path       string          `json:"path"`
	Overview   bool            `json:"overview"`
	Entries    []jsonEntry     `json:"entries"`
	LargeFiles []jsonFileEntry `json:"large_files,omitempty"`
	TotalSize  int64           `json:"total_size"`
	TotalFiles int64           `json:"total_files,omitempty"`
}

type jsonEntry struct {
	ScanStatus scanState `json:"scan_status"`
	Name       string    `json:"name"`
	Path       string    `json:"path"`
	// PathB64 holds the raw bytes of a path that is not valid UTF-8, which JSON
	// cannot carry: Path then has replacement characters and names no file.
	PathB64 string `json:"path_b64,omitempty"`
	Size    int64  `json:"size"`
	// Measured is present, and false, only when Size says nothing about the
	// entry: a mountpoint that was not walked (Mounted) or a failed measurement
	// (ScanStatus "unavailable"). Size is 0 there and does not mean empty.
	Measured   *bool  `json:"measured,omitempty"`
	IsDir      bool   `json:"is_dir"`
	Insight    bool   `json:"insight,omitempty"`
	Cleanable  bool   `json:"cleanable,omitempty"`
	LastAccess string `json:"last_access,omitempty"`
	// OlderThanDays marks a row whose size counts only what lies directly in
	// Path, is not hidden and was last modified more than this many days ago.
	OlderThanDays int `json:"older_than_days,omitempty"`
	// Mounted marks a mountpoint of another filesystem that was not walked;
	// its size is not measured.
	Mounted bool `json:"mounted,omitempty"`
	// Covered marks an overview row whose bytes are part of another row, so that
	// the sizes of the rows without it add up to total_size.
	Covered bool `json:"covered,omitempty"`
}

type jsonFileEntry struct {
	Name    string `json:"name"`
	Path    string `json:"path"`
	PathB64 string `json:"path_b64,omitempty"` // as in jsonEntry
	Size    int64  `json:"size"`
}

// rawPathB64 is empty for a path JSON can carry as it is.
func rawPathB64(path string) string {
	if utf8.ValidString(path) {
		return ""
	}
	return base64.StdEncoding.EncodeToString([]byte(path))
}

func runJSONMode(path string, isOverview bool, policy scanCachePolicy) {
	result := performScanForJSON(path, isOverview, policy)

	encoder := json.NewEncoder(os.Stdout)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(result); err != nil {
		fmt.Fprintf(os.Stderr, "failed to encode JSON: %v\n", err)
		os.Exit(1)
	}
}

func performScanForJSON(path string, isOverview bool, policy scanCachePolicy) jsonOutput {
	if isOverview {
		return performOverviewScanForJSON(path, policy)
	}
	return performDirectoryScanForJSON(path, policy)
}

func performDirectoryScanForJSON(path string, policy scanCachePolicy) jsonOutput {
	if policy == scanCacheBypass {
		// The folders above recorded totals from before whatever made the caller
		// ask again; going up must not bring those back.
		invalidateCacheAncestry([]string{path})
		// Overview rows below the folder (~/.cache in the home) have sizes of
		// their own, which would contradict the new one on the next overview.
		removeOverviewSnapshotsWithin(path)
	}
	var filesScanned, dirsScanned, bytesScanned int64
	currentPath := &atomic.Value{}
	currentPath.Store("")

	result, err := scanPathConcurrentAllEntries(context.Background(), path, &filesScanned, &dirsScanned, &bytesScanned, currentPath, policy)
	if err != nil {
		fmt.Fprintf(os.Stderr, "failed to scan directory: %v\n", err)
		os.Exit(1)
	}

	return jsonOutput{
		Path:       path,
		ScanStatus: result.State,
		Overview:   false,
		Entries:    jsonEntriesFromDirEntries(result.Entries, false, nil),
		LargeFiles: jsonFileEntriesFromFileEntries(result.LargeFiles),
		TotalSize:  result.TotalSize,
		TotalFiles: result.TotalFiles,
	}
}

func performOverviewScanForJSON(path string, policy scanCachePolicy) jsonOutput {
	insightEntries := createInsightEntries()
	overviewEntries := createOverviewEntriesWithInsights(insightEntries)
	return performOverviewScanForJSONWithEntries(path, insightEntries, overviewEntries, policy)
}

func performOverviewScanForJSONWithEntries(path string, insightEntries, overviewEntries []dirEntry, policy scanCachePolicy) jsonOutput {
	if policy == scanCacheBypass {
		// A row whose size is known only from a folder scan keeps it as an
		// overview size, in case it cannot be measured now.
		for _, entry := range overviewEntries {
			_, _, _ = loadOverviewCachedMeasurement(entry.Path)
		}
		// The rows lead to folders at any depth, whose recorded listings would
		// bring the old sizes back one click later.
		clearScanCache()
	}
	insightPaths := make(map[string]bool, len(insightEntries))
	for _, insight := range insightEntries {
		insightPaths[insight.Path] = true
	}

	entries := make([]dirEntry, 0, len(overviewEntries))
	for _, entry := range measureOverviewEntriesForJSON(overviewEntries, insightPaths, policy) {
		// Match the TUI: omit scanned insight/tool entries that ended up empty.
		if entry.Size == 0 && entry.State == scanComplete {
			continue
		}
		entries = append(entries, entry)
	}

	sortDirEntriesBySize(entries)

	rows := jsonEntriesFromDirEntries(entries, true, insightPaths)
	for i, covered := range overviewCoveredRows(entries) {
		rows[i].Covered = covered
	}

	return jsonOutput{
		Path:       path,
		ScanStatus: entryScanState(entries),
		Overview:   true,
		Entries:    rows,
		TotalSize:  overviewTotalSize(entries),
	}
}

// overviewTotalSize adds each row once: a row that lies inside another measured
// row is already part of that row's size. Two measurements leave something out,
// and a row there still counts: Home skips ~/.cache, and du skips every foreign
// mount below the folder it measures.
func overviewTotalSize(entries []dirEntry) int64 {
	covered := overviewCoveredRows(entries)
	var total int64
	for i, entry := range entries {
		if entry.Size > 0 && !covered[i] {
			total += entry.Size
		}
	}
	return total
}

func overviewCoveredRows(entries []dirEntry) []bool {
	mounts := currentMountTable()
	home := overviewRealPath(os.Getenv("HOME"), mounts)
	// Rows are compared by where their bytes are: a ~/.cache linked to another
	// disk is not part of Home, one linked to a folder in Home is.
	real := make([]string, len(entries))
	for i, entry := range entries {
		real[i] = overviewRealPath(entry.Path, mounts)
	}
	covered := make([]bool, len(entries))
	for i := range entries {
		covered[i] = overviewRowCovered(i, entries, real, home, mounts)
	}
	return covered
}

func overviewRowCovered(row int, entries []dirEntry, real []string, home string, mounts *mountTable) bool {
	for i, parent := range entries {
		if i == row || parent.Size <= 0 || !pathIsWithin(real[row], real[i]) {
			continue
		}
		// Two rows that lead to one folder: the first one counts.
		if real[i] == real[row] && i > row {
			continue
		}
		if home != "" && real[i] == home && pathIsWithin(real[row], filepath.Join(home, homeCacheDirName)) {
			continue
		}
		skipped := false
		for _, mount := range mounts.foreignMountsUnder(real[i]) {
			if pathIsWithin(real[row], mount) {
				skipped = true
				break
			}
		}
		if !skipped {
			return true
		}
	}
	return false
}

// overviewRealPath resolves the links in path, as far as it exists. It stops at
// a mountpoint, which is real already and may be a share that no longer answers.
func overviewRealPath(path string, mounts *mountTable) string {
	if path == "" || path == "/" || !filepath.IsAbs(path) {
		return path
	}
	path = filepath.Join(overviewRealPath(filepath.Dir(path), mounts), filepath.Base(path))
	if _, ok := mounts.byPoint[path]; ok {
		return path
	}
	if resolved, err := filepath.EvalSymlinks(path); err == nil {
		return resolved
	}
	return path
}

// measureOverviewEntriesForJSON measures the rows, taking stored sizes unless
// policy is scanCacheBypass. A stored size goes only when its replacement is
// known, so a disk too slow to answer now does not lose it.
func measureOverviewEntriesForJSON(overviewEntries []dirEntry, insightPaths map[string]bool, policy scanCachePolicy) []dirEntry {
	if len(overviewEntries) == 0 {
		return nil
	}

	type measurement struct {
		index int
		entry dirEntry
	}

	// --json prints nothing before every row is known, so it gives up early on a
	// slow row. A caller that shows the rest meanwhile (the desktop app) asks
	// again with --wait, or a large home folder would never get its size.
	limit := duTimeout
	if *waitMode {
		limit = overviewDuTimeout
	}

	measured := make([]dirEntry, len(overviewEntries))
	sem := make(chan struct{}, maxConcurrentOverview)
	results := make(chan measurement, len(overviewEntries))

	var wg sync.WaitGroup
	for index, item := range overviewEntries {
		wg.Go(func() {
			sem <- struct{}{}
			defer func() { <-sem }()

			var (
				size  int64
				err   error
				known bool
			)

			if policy == scanCacheReuse {
				var cacheErr error
				size, item.State, cacheErr = loadOverviewCachedMeasurement(item.Path)
				known = cacheErr == nil && size > 0
			}
			if !known {
				ctx, cancel := context.WithTimeout(context.Background(), limit)
				defer cancel()
				if insightPaths[item.Path] {
					size, err = measureInsightSize(ctx, item.Path)
				} else {
					size, err = measureOverviewSize(ctx, item.Path)
				}
				item.State = measurementState(size, err)
				if policy == scanCacheBypass && size == 0 && err == nil {
					// A size of 0 is never stored, so the one from before the row
					// was emptied would return on the next cached overview.
					removeOverviewSnapshots(item.Path)
				}
			}

			item.Size = size
			results <- measurement{index: index, entry: item}
		})
	}

	wg.Wait()
	close(results)

	for result := range results {
		measured[result.index] = result.entry
	}
	return measured
}

func jsonEntriesFromDirEntries(entries []dirEntry, isOverview bool, insightPaths map[string]bool) []jsonEntry {
	output := make([]jsonEntry, 0, len(entries))
	for _, entry := range entries {
		item := jsonEntry{
			Name:       entry.Name,
			ScanStatus: entry.State,
			Path:       entry.Path,
			PathB64:    rawPathB64(entry.Path),
			Size:       entry.Size,
			IsDir:      entry.IsDir,
			Cleanable:  entry.IsDir && isCleanableDir(entry.Path),
			Mounted:    entry.Mounted,
		}

		if isOverview {
			item.Insight = insightPaths[entry.Path]
			if item.Insight && isOldDownloadsOverviewPath(entry.Path) {
				item.OlderThanDays = oldDownloadsDays
			}
		}
		if entry.Mounted || entry.State == scanUnavailable {
			item.Measured = new(bool)
		}

		if !entry.LastAccess.IsZero() {
			item.LastAccess = entry.LastAccess.UTC().Format(time.RFC3339)
		}

		output = append(output, item)
	}
	return output
}

func jsonFileEntriesFromFileEntries(files []fileEntry) []jsonFileEntry {
	output := make([]jsonFileEntry, 0, len(files))
	for _, f := range files {
		output = append(output, jsonFileEntry{Name: f.Name, Path: f.Path, PathB64: rawPathB64(f.Path), Size: f.Size})
	}
	return output
}
