package xdgdir

import "testing"

func TestDirFollowsTheShellRules(t *testing.T) {
	const env = "VOLE_XDGDIR_TEST"
	for value, want := range map[string]string{
		"":             "/home/me/.config",
		"relative/dir": "/home/me/.config",
		"/a|b":         "/home/me/.config",
		"/a\nb":        "/home/me/.config",
		"/srv/conf":    "/srv/conf",
		"/srv/conf//":  "/srv/conf",
	} {
		t.Setenv(env, value)
		if got := Dir(env, "/home/me/.config"); got != want {
			t.Errorf("Dir(%q) = %q, want %q", value, got, want)
		}
	}
}
