//go:build linux

package xdgtrash

import (
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
	"unicode/utf8"

	"golang.org/x/sys/unix"
)

func testEnv(t *testing.T) (*Env, string) {
	t.Helper()
	home := t.TempDir()
	return &Env{
		Home: home,
		UID:  os.Getuid(),
		Now:  func() time.Time { return time.Date(2026, 11, 1, 9, 30, 5, 0, time.Local) },
	}, home
}

func TestMoveWritesInfoThenMovesItem(t *testing.T) {
	env, home := testEnv(t)
	src := filepath.Join(home, "a b%c.txt")
	if err := os.WriteFile(src, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	res, err := env.Move(src)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := os.Lstat(src); !os.IsNotExist(err) {
		t.Fatalf("source still present: %v", err)
	}
	if res.TrashFile != filepath.Join(home, ".local/share/Trash/files/a b%c.txt") {
		t.Fatalf("unexpected trash file %s", res.TrashFile)
	}
	info, _ := os.ReadFile(res.TrashInfo)
	want := "[Trash Info]\nPath=" + EncodePath(src) + "\nDeletionDate=2026-11-01T09:30:05\n"
	if string(info) != want {
		t.Fatalf("info = %q, want %q", info, want)
	}
	if !strings.Contains(string(info), "a%20b%25c.txt") {
		t.Fatalf("path not percent-encoded: %q", info)
	}
}

func TestMoveNeverReusesAName(t *testing.T) {
	env, home := testEnv(t)
	for i := 0; i < 3; i++ {
		p := filepath.Join(home, "same")
		if err := os.WriteFile(p, []byte{byte(i)}, 0o600); err != nil {
			t.Fatal(err)
		}
		if _, err := env.Move(p); err != nil {
			t.Fatal(err)
		}
	}
	for _, n := range []string{"same", "same.2", "same.3"} {
		if _, err := os.Stat(filepath.Join(env.HomeTrash(), "files", n)); err != nil {
			t.Fatalf("missing %s: %v", n, err)
		}
		if _, err := os.Stat(filepath.Join(env.HomeTrash(), "info", n+".trashinfo")); err != nil {
			t.Fatalf("missing info for %s: %v", n, err)
		}
	}
}

func TestMoveTrashesSymlinkNotTarget(t *testing.T) {
	env, home := testEnv(t)
	target := filepath.Join(home, "keep")
	if err := os.WriteFile(target, []byte("k"), 0o600); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(home, "link")
	if err := os.Symlink(target, link); err != nil {
		t.Fatal(err)
	}
	if _, err := env.Move(link); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(target); err != nil {
		t.Fatalf("symlink target was touched: %v", err)
	}
}

func TestMoveRefusesHomeRootAndTrash(t *testing.T) {
	env, home := testEnv(t)
	if err := os.MkdirAll(filepath.Join(env.HomeTrash(), "files"), 0o700); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{"/", home, env.HomeTrash(), filepath.Join(home, ".local"), filepath.Join(env.HomeTrash(), "files")} {
		if _, err := env.Move(p); err == nil {
			t.Fatalf("Move(%s) succeeded", p)
		}
	}
}

func TestFailedMoveRemovesReservedInfo(t *testing.T) {
	env, home := testEnv(t)
	if _, err := env.Move(filepath.Join(home, "missing")); err == nil {
		t.Fatal("expected error")
	}
	entries, _ := os.ReadDir(filepath.Join(env.HomeTrash(), "info"))
	if len(entries) != 0 {
		t.Fatalf("left %d info files", len(entries))
	}
}

func TestRefusesForeignWritableTrash(t *testing.T) {
	env, home := testEnv(t)
	trash := env.HomeTrash()
	if err := os.MkdirAll(trash, 0o777); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(trash, 0o777); err != nil {
		t.Fatal(err)
	}
	p := filepath.Join(home, "f")
	_ = os.WriteFile(p, nil, 0o600)
	if _, err := env.Move(p); err == nil {
		t.Fatal("expected refusal of a world-writable Trash")
	}
	if _, err := os.Stat(p); err != nil {
		t.Fatal("item moved despite refusal")
	}
}

func TestEncodePath(t *testing.T) {
	cases := map[string]string{
		"/home/u/a b":  "/home/u/a%20b",
		"/home/u/中":    "/home/u/%E4%B8%AD",
		"rel/x~y_z.-q": "rel/x~y_z.-q",
		"/a%b":         "/a%25b",
	}
	for in, want := range cases {
		if got := EncodePath(in); got != want {
			t.Errorf("EncodePath(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestStrayTrashItemDoesNotBlockItsName(t *testing.T) {
	env, home := testEnv(t)
	files := filepath.Join(home, ".local/share/Trash/files")
	if err := os.MkdirAll(files, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(files, "note"), []byte("stray"), 0o600); err != nil {
		t.Fatal(err)
	}
	src := filepath.Join(home, "note")
	if err := os.WriteFile(src, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	res, err := env.Move(src)
	if err != nil {
		t.Fatal(err)
	}
	if res.TrashFile != filepath.Join(files, "note.2") {
		t.Fatalf("trash file = %s, want note.2", res.TrashFile)
	}
}

func FuzzEncodePath(f *testing.F) {
	for _, seed := range []string{
		"",
		"/",
		"/home/user/plain.txt",
		"/home/user/my file [1].txt",
		"/home/user/中文/测试.png",
		"/home/user/a%25b%0A\n\r\x00",
		"relative/with spaces & % + =",
	} {
		f.Add(seed)
	}
	f.Fuzz(func(t *testing.T, in string) {
		got := EncodePath(in)
		for i := 0; i < len(got); i++ {
			c := got[i]
			if c == '\n' || c == '\r' || c == 0 {
				t.Fatalf("EncodePath(%q) emitted raw control byte %#x in %q", in, c, got)
			}
			if c == '%' {
				if i+2 >= len(got) {
					t.Fatalf("EncodePath(%q) emitted truncated percent escape in %q", in, got)
				}
			}
		}
		decoded, err := url.PathUnescape(got)
		if err != nil {
			t.Fatalf("EncodePath(%q) = %q failed PathUnescape: %v", in, got, err)
		}
		if decoded != in {
			t.Fatalf("EncodePath(%q) round-trip mismatch: got %q", in, decoded)
		}
	})
}

const rootMount = "1 0 8:1 / / rw - ext4 /dev/sda1 rw\n"

func TestMoveRefusesAFolderHoldingAMount(t *testing.T) {
	env, home := testEnv(t)
	folder := filepath.Join(home, "my proj")
	for _, dir := range []string{filepath.Join(folder, "remote"), folder + "-old"} {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			t.Fatal(err)
		}
	}
	mounted := func(path string) string {
		return rootMount + "2 1 0:50 / " + strings.ReplaceAll(path, " ", `\040`) + " rw - fuse.sshfs nas: rw\n"
	}
	link := filepath.Join(home, "link")
	if err := os.Symlink(home, link); err != nil {
		t.Fatal(err)
	}
	for name, tc := range map[string]struct {
		path  string
		table string
		err   error
	}{
		"mount inside":         {folder, mounted(filepath.Join(folder, "remote")), nil},
		"mount point":          {folder, mounted(folder), nil},
		"through a link":       {filepath.Join(link, "my proj"), mounted(filepath.Join(folder, "remote")), nil},
		"unreadable table":     {folder, "", os.ErrPermission},
		"table without mounts": {folder, "", nil},
		"line not understood":  {folder, rootMount + "2 1 0:50 / /x rw\n", nil},
	} {
		env.readMounts = func() (string, error) { return tc.table, tc.err }
		if _, err := env.Move(tc.path); err == nil {
			t.Fatalf("%s: folder was moved", name)
		}
		if _, err := os.Stat(filepath.Join(folder, "remote")); err != nil {
			t.Fatalf("%s: folder is gone: %v", name, err)
		}
	}
	// White space the kernel does not escape is part of the name.
	for _, space := range []string{"\u3000", "\u00a0", "\r"} {
		inside := filepath.Join(home, "my"+space+"proj", "disk")
		if err := os.MkdirAll(inside, 0o755); err != nil {
			t.Fatal(err)
		}
		env.readMounts = func() (string, error) { return mounted(inside), nil }
		if _, err := env.Move(filepath.Dir(inside)); err == nil {
			t.Fatalf("name with %q: folder was moved", space)
		}
	}
	// A mount beside the folder, with the same name prefix, is not inside it.
	env.readMounts = func() (string, error) { return mounted(folder + "-old"), nil }
	if _, err := env.Move(folder); err != nil {
		t.Fatal(err)
	}
}

// volumeEnv pretends that <dir>/disk is the root of another filesystem.
func volumeEnv(t *testing.T) (env *Env, home, disk string) {
	t.Helper()
	env, home = testEnv(t)
	base, err := filepath.EvalSymlinks(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	disk = filepath.Join(base, "disk")
	if err := os.MkdirAll(disk, 0o755); err != nil {
		t.Fatal(err)
	}
	env.device = func(path string) (uint64, bool) {
		real, err := filepath.EvalSymlinks(path)
		if err == nil && (real == disk || strings.HasPrefix(real, disk+"/")) {
			return 2, true
		}
		return 1, err == nil
	}
	env.fsType = func(string) (int64, error) { return unix.EXT4_SUPER_MAGIC, nil }
	return env, home, disk
}

func TestMoveThroughALinkedFolderUsesTheVolumeRootTrash(t *testing.T) {
	env, home, disk := volumeEnv(t)
	item := filepath.Join(disk, "Videos", "old clip")
	if err := os.MkdirAll(filepath.Dir(item), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(item, []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Dir(item), filepath.Join(home, "Videos")); err != nil {
		t.Fatal(err)
	}
	given := filepath.Join(home, "Videos", "old clip")
	res, err := env.Move(given)
	if err != nil {
		t.Fatal(err)
	}
	trash := filepath.Join(disk, fmt.Sprintf(".Trash-%d", env.UID))
	if res.Source != given || res.TrashFile != filepath.Join(trash, "files", "old clip") {
		t.Fatalf("result = %+v, want the Trash at the root of the disk", res)
	}
	info, _ := os.ReadFile(res.TrashInfo)
	if !strings.Contains(string(info), "\nPath=Videos/old%20clip\n") {
		t.Fatalf("info = %q", info)
	}
}

func TestMoveRefusesHomeAndTrashThroughALink(t *testing.T) {
	env, home := testEnv(t)
	if err := os.MkdirAll(env.HomeTrash(), 0o700); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(t.TempDir(), "link")
	if err := os.Symlink(filepath.Dir(home), link); err != nil {
		t.Fatal(err)
	}
	through := filepath.Join(link, filepath.Base(home))
	for _, path := range []string{through, filepath.Join(through, ".local"), filepath.Join(through, ".local/share/Trash")} {
		if _, err := env.Move(path); err == nil || !strings.Contains(err.Error(), "refusing") {
			t.Fatalf("Move(%s) = %v, want a refusal", path, err)
		}
	}
}

func TestMoveRefusesMemoryAndSystemVolumes(t *testing.T) {
	env, _, disk := volumeEnv(t)
	item := filepath.Join(disk, "item")
	if err := os.WriteFile(item, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	env.fsType = func(string) (int64, error) { return unix.TMPFS_MAGIC, nil }
	if _, err := env.Move(item); err == nil || !strings.Contains(err.Error(), "temporary memory") {
		t.Fatalf("Move from a tmpfs = %v", err)
	}
	if entries, _ := os.ReadDir(disk); len(entries) != 1 {
		t.Fatalf("a refused move left %v", entries)
	}
	env.fsType = func(string) (int64, error) { return unix.EXT4_SUPER_MAGIC, nil }
	for path, refused := range map[string]bool{"/tmp": true, "/var/tmp": true, "/mnt/data": false} {
		if err := env.refuseHiddenVolume(path); (err != nil) != refused {
			t.Errorf("refuseHiddenVolume(%s) = %v", path, err)
		}
	}
}

func TestVolumeTrashWithoutUnixModes(t *testing.T) {
	env, _ := testEnv(t)
	trash := filepath.Join(t.TempDir(), ".Trash-1")
	open := func() {
		t.Helper()
		if err := os.MkdirAll(trash, 0o700); err != nil {
			t.Fatal(err)
		}
		if err := os.Chmod(trash, 0o777); err != nil {
			t.Fatal(err)
		}
	}
	// NTFS and FAT: the chmod does nothing, whether or not it says so.
	for _, result := range []error{nil, unix.EOPNOTSUPP} {
		open()
		env.chmod = func(string, os.FileMode) error { return result }
		if err := env.ensureOwnedDir(trash, true); err != nil {
			t.Fatalf("chmod result %v: %v", result, err)
		}
	}
	env.chmod = func(string, os.FileMode) error { return unix.EPERM }
	if err := env.ensureOwnedDir(trash, true); err == nil {
		t.Fatal("accepted a folder that could not be made private")
	}
	// With Unix modes the folder is made private.
	env.chmod = nil
	if err := env.ensureOwnedDir(trash, true); err != nil {
		t.Fatal(err)
	}
	if info, err := os.Stat(trash); err != nil || info.Mode().Perm() != 0o700 {
		t.Fatalf("mode = %v, %v, want 0700", info.Mode(), err)
	}
}

func TestMoveLongNames(t *testing.T) {
	env, home := testEnv(t)
	for _, name := range []string{
		strings.Repeat("क", 82) + ".pdf",
		strings.Repeat("\u4e2d", 83),
		strings.Repeat("a", 255),
		strings.Repeat("\x80", 250),
	} {
		src := filepath.Join(home, name)
		for range 2 { // the second needs a ".2" as well
			if err := os.WriteFile(src, nil, 0o600); err != nil {
				t.Fatal(err)
			}
			res, err := env.Move(src)
			if err != nil {
				t.Fatalf("%d-byte name: %v", len(name), err)
			}
			info, _ := os.ReadFile(res.TrashInfo)
			if !strings.Contains(string(info), "\nPath="+EncodePath(src)+"\n") {
				t.Fatalf("the full name is lost: %q", info)
			}
			stored := filepath.Base(res.TrashFile)
			if utf8.ValidString(name) && !utf8.ValidString(stored) {
				t.Fatalf("name cut inside a character: %q", stored)
			}
			if strings.HasSuffix(name, ".pdf") && !strings.Contains(stored, ".pdf") {
				t.Fatalf("extension lost: %q", stored)
			}
		}
	}
}

func TestWriteInfoSaysWhyItFailed(t *testing.T) {
	f, err := os.OpenFile("/dev/full", os.O_WRONLY, 0)
	if err != nil {
		t.Skip("no /dev/full")
	}
	if err := writeInfo(f, "[Trash Info]\n"); !errors.Is(err, unix.ENOSPC) {
		t.Fatalf("writeInfo = %v, want ENOSPC", err)
	}
}
