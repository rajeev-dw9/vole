package main

import (
	"path/filepath"
	"testing"
)

// `vole remove` deletes $XDG_CACHE_HOME/vole, so the analyzer must write there.
func TestCacheDirFollowsXDGCacheHome(t *testing.T) {
	home, cache := t.TempDir(), t.TempDir()
	t.Setenv("HOME", home)
	for value, want := range map[string]string{
		cache:      filepath.Join(cache, "vole", analyzerCacheDirName),
		"":         filepath.Join(home, ".cache", "vole", analyzerCacheDirName),
		"relative": filepath.Join(home, ".cache", "vole", analyzerCacheDirName),
	} {
		t.Setenv("XDG_CACHE_HOME", value)
		if got, err := getCacheDir(); err != nil || got != want {
			t.Errorf("XDG_CACHE_HOME=%q: getCacheDir() = %q, %v; want %q", value, got, err, want)
		}
	}
}
