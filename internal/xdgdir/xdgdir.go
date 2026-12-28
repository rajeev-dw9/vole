// Package xdgdir resolves XDG base directories the way the shell engine does
// (mole_xdg_dir in lib/core/base.sh), so both sides, and `vole remove`, agree
// on where Vole keeps its files.
package xdgdir

import (
	"os"
	"path/filepath"
	"strings"
	"unicode"
)

// Dir returns the directory named by the environment variable env, or fallback
// when it is unset, relative, or holds "|" or a control character.
func Dir(env, fallback string) string {
	value := os.Getenv(env)
	if !filepath.IsAbs(value) || strings.Contains(value, "|") || strings.ContainsFunc(value, unicode.IsControl) {
		return fallback
	}
	return filepath.Clean(value)
}
