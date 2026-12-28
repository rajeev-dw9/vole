// Package mountinfo reads the kernel's mount table. Analyze decides from it what
// to walk, and the Trash sink what must not be moved, so both see one parser.
package mountinfo

import (
	"os"
	"strings"
)

// Read returns the text of /proc/self/mountinfo.
func Read() (string, error) {
	data, err := os.ReadFile("/proc/self/mountinfo")
	return string(data), err
}

// Mount is one parsed line of /proc/self/mountinfo.
type Mount struct {
	Major, Minor string
	Root         string // path within the filesystem that forms this mount's root
	Mountpoint   string
	Options      string
	FSType       string
	Source       string
}

// unescape decodes the octal escapes (\040 for a space, \011, \012,
// \134) the kernel writes into mountinfo path fields.
func unescape(s string) string {
	if !strings.Contains(s, `\`) {
		return s
	}
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if s[i] == '\\' && i+4 <= len(s) {
			if v, ok := octalByte(s[i+1 : i+4]); ok {
				b.WriteByte(v)
				i += 3
				continue
			}
		}
		b.WriteByte(s[i])
	}
	return b.String()
}

func octalByte(s string) (byte, bool) {
	if len(s) != 3 {
		return 0, false
	}
	v := 0
	for i := 0; i < 3; i++ {
		if s[i] < '0' || s[i] > '7' {
			return 0, false
		}
		v = v*8 + int(s[i]-'0')
	}
	if v > 255 {
		return 0, false
	}
	return byte(v), true
}

// Parse parses proc(5) mountinfo text; the optional fields before the "-"
// separator vary in number. Lines it cannot read are left out and counted, for
// a caller that must know about every mount.
func Parse(text string) (mounts []Mount, unread int) {
	for line := range strings.Lines(text) {
		line = strings.TrimSuffix(line, "\n")
		if line == "" {
			continue
		}
		// One space separates two fields. The kernel escapes only space, tab,
		// newline and backslash, so any other white space (a no-break or an
		// ideographic space, \r) belongs to a name; strings.Fields would cut it.
		fields := strings.Split(line, " ")
		sep := -1
		for i := 6; i < len(fields); i++ {
			if fields[i] == "-" {
				sep = i
				break
			}
		}
		if sep < 0 || len(fields) < sep+3 {
			unread++
			continue
		}
		dev := strings.SplitN(fields[2], ":", 2)
		if len(dev) != 2 {
			unread++
			continue
		}
		mounts = append(mounts, Mount{
			Major:      dev[0],
			Minor:      dev[1],
			Root:       unescape(fields[3]),
			Mountpoint: unescape(fields[4]),
			Options:    fields[5],
			FSType:     fields[sep+1],
			Source:     unescape(fields[sep+2]),
		})
	}
	return mounts, unread
}
