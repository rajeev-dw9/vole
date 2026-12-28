//go:build linux

// Package xdgtrash moves files into the freedesktop.org Trash. It is the only
// place Mole CLI (Linux) moves user files away: clean, uninstall and analyze
// all end here, so the rules live once.
//
// Rules (Trash spec 1.0, plus Mole's own fail-closed choices):
//   - The .trashinfo file is created with O_EXCL before the move, so the name
//     is reserved and two writers never share it.
//   - Path= is percent-encoded; home Trash stores absolute paths, a volume
//     Trash stores paths relative to its top directory.
//   - Items on the home filesystem go to $XDG_DATA_HOME/Trash. Items on
//     another filesystem go to that filesystem's $topdir/.Trash-$uid. Nothing
//     is ever copied across devices and then deleted: a cross-device rename
//     fails and the item stays where it is.
//   - A failed move removes the reserved .trashinfo again.
//   - A folder with something mounted inside is refused: the mount would move
//     along, and emptying the Trash would then erase the mounted disk.
package xdgtrash

import (
	"cmp"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unicode/utf8"

	"golang.org/x/sys/unix"

	"github.com/tw93/mole/internal/mountinfo"
)

// Result describes one completed move.
type Result struct {
	Source    string // absolute path the item had
	TrashFile string // where it now lives (…/Trash/files/<name>)
	TrashInfo string // its .trashinfo
}

// Env lets tests point the home Trash elsewhere and fix the clock.
type Env struct {
	Home        string
	DataHome    string // $XDG_DATA_HOME; empty means Home/.local/share
	UID         int
	Now         func() time.Time
	noReplaceOK bool // set after the first EINVAL to skip renameat2

	// Probes of the machine; nil means the real one. Tests replace them, since
	// a second filesystem or a mount cannot be made without root.
	readMounts func() (string, error)
	device     func(path string) (uint64, bool)
	fsType     func(path string) (int64, error)
	chmod      func(path string, mode os.FileMode) error
}

// DefaultEnv reads HOME, XDG_DATA_HOME and the real uid.
func DefaultEnv() (*Env, error) {
	home, err := os.UserHomeDir()
	if err != nil || !filepath.IsAbs(home) {
		return nil, fmt.Errorf("home directory is unknown")
	}
	data := os.Getenv("XDG_DATA_HOME")
	if !filepath.IsAbs(data) {
		data = ""
	}
	return &Env{Home: filepath.Clean(home), DataHome: data, UID: os.Getuid(), Now: time.Now}, nil
}

// Move trashes one path with the default environment.
func Move(path string) (Result, error) {
	env, err := DefaultEnv()
	if err != nil {
		return Result{}, err
	}
	return env.Move(path)
}

// HomeTrash returns the home Trash directory ($XDG_DATA_HOME/Trash).
func (e *Env) HomeTrash() string {
	data := e.DataHome
	if data == "" {
		data = filepath.Join(e.Home, ".local", "share")
	}
	return filepath.Join(data, "Trash")
}

// Move trashes path. The item itself is moved, never what a symlink points to.
func (e *Env) Move(path string) (Result, error) {
	if path == "" {
		return Result{}, errors.New("empty path")
	}
	abs, err := filepath.Abs(path)
	if err != nil {
		return Result{}, err
	}
	abs = filepath.Clean(abs)
	if abs == "/" || abs == e.Home {
		return Result{}, fmt.Errorf("refusing to trash %s", abs)
	}

	// Work on the physical path, with only the parent resolved so that a link
	// itself is still what moves. Climbing a path through a linked folder would
	// stop at the link's target and put a .Trash-$uid below the volume's root,
	// and the mount table knows real paths only.
	parent, err := filepath.EvalSymlinks(filepath.Dir(abs))
	if err != nil {
		return Result{}, err
	}
	real := filepath.Join(parent, filepath.Base(abs))
	if real == "/" || real == resolveExisting(e.Home) {
		return Result{}, fmt.Errorf("refusing to trash %s", abs)
	}

	var st unix.Stat_t
	if err := unix.Lstat(real, &st); err != nil {
		return Result{}, err
	}

	homeTrash := e.HomeTrash()
	for _, trash := range []string{homeTrash, resolveExisting(homeTrash)} {
		for _, item := range []string{abs, real} {
			if strings.HasPrefix(item+"/", trash+"/") || strings.HasPrefix(trash+"/", item+"/") {
				return Result{}, fmt.Errorf("refusing to trash the Trash itself or a folder holding it: %s", abs)
			}
		}
	}

	if st.Mode&unix.S_IFMT == unix.S_IFDIR {
		if err := e.refuseMounts(real); err != nil {
			return Result{}, err
		}
	}

	dev := st.Dev
	if e.device != nil {
		dev, _ = e.device(real)
	}
	trashDir, topdir, err := e.trashFor(real, dev)
	if err != nil {
		return Result{}, err
	}
	if strings.HasPrefix(trashDir+"/", real+"/") {
		return Result{}, fmt.Errorf("refusing to trash a folder holding a Trash: %s", abs)
	}

	filesDir := filepath.Join(trashDir, "files")
	infoDir := filepath.Join(trashDir, "info")
	for _, d := range []string{trashDir, filesDir, infoDir} {
		if err := e.ensureOwnedDir(d, topdir != ""); err != nil {
			return Result{}, err
		}
	}

	stored := abs
	if topdir != "" {
		rel, err := filepath.Rel(topdir, real)
		if err != nil || rel == "." || strings.HasPrefix(rel, "..") {
			return Result{}, fmt.Errorf("item is outside its volume: %s", abs)
		}
		stored = rel
	}

	now := time.Now
	if e.Now != nil {
		now = e.Now
	}
	body := "[Trash Info]\nPath=" + EncodePath(stored) + "\nDeletionDate=" + now().Format("2006-01-02T15:04:05") + "\n"

	name, infoPath, err := reserveInfo(infoDir, filesDir, filepath.Base(abs), body)
	if err != nil {
		return Result{}, err
	}
	dest := filepath.Join(filesDir, name)
	if err := e.rename(real, dest); err != nil {
		_ = os.Remove(infoPath)
		if errors.Is(err, unix.EXDEV) {
			return Result{}, fmt.Errorf("%s is on another filesystem than its Trash; left in place", abs)
		}
		return Result{}, err
	}
	return Result{Source: abs, TrashFile: dest, TrashInfo: infoPath}, nil
}

// refuseMounts fails when dir is a mount point or has one inside. It fails
// closed: with a mount table it cannot read in full nothing says the folder is safe to move.
func (e *Env) refuseMounts(dir string) error {
	read := e.readMounts
	if read == nil {
		read = mountinfo.Read
	}
	text, err := read()
	mounts, unread := mountinfo.Parse(text)
	if err != nil || len(mounts) == 0 || unread > 0 {
		return fmt.Errorf("cannot tell whether something is mounted inside %s; left in place", dir)
	}
	for _, m := range mounts {
		if m.Mountpoint == dir || strings.HasPrefix(m.Mountpoint, dir+"/") {
			return fmt.Errorf("refusing to trash %s: something is mounted at %s", dir, m.Mountpoint)
		}
	}
	return nil
}

// trashFor picks the home Trash when abs shares its device, else the volume's
// $topdir/.Trash-$uid. topdir is empty for the home Trash.
func (e *Env) trashFor(abs string, dev uint64) (trashDir, topdir string, err error) {
	home := e.HomeTrash()
	if hdev, ok := e.deviceOf(nearestExisting(home)); ok && hdev == dev {
		return home, "", nil
	}
	top := e.topDirectory(abs, dev)
	if top == "" || top == "/" {
		return "", "", fmt.Errorf("no Trash on the filesystem holding %s", abs)
	}
	if err := e.refuseHiddenVolume(top); err != nil {
		return "", "", err
	}
	return filepath.Join(top, fmt.Sprintf(".Trash-%d", e.UID)), top, nil
}

// refuseHiddenVolume refuses volumes whose Trash no file manager shows, where a
// "restorable" item could not be restored: memory filesystems, which a restart
// empties and where a move frees nothing, and the mounts GIO calls internal.
func (e *Env) refuseHiddenVolume(top string) error {
	probe := e.fsType
	if probe == nil {
		probe = func(path string) (int64, error) {
			var fs unix.Statfs_t
			err := unix.Statfs(path, &fs)
			return int64(fs.Type), err
		}
	}
	kind, err := probe(top)
	if err != nil {
		return fmt.Errorf("cannot read the filesystem type of %s: %w", top, err)
	}
	if kind == unix.TMPFS_MAGIC || kind == unix.RAMFS_MAGIC {
		return fmt.Errorf("%s is temporary memory and has no Trash; delete the item yourself or restart the computer", top)
	}
	switch top {
	case "/tmp", "/var", "/var/tmp":
		return fmt.Errorf("%s is a system disk whose Trash file managers do not show; delete the item yourself", top)
	}
	return nil
}

// topDirectory walks up from abs while the parent stays on the same device and
// returns the highest such directory: the mount point (or btrfs subvolume root).
func (e *Env) topDirectory(abs string, dev uint64) string {
	cur := filepath.Dir(abs)
	if d, ok := e.deviceOf(cur); !ok || d != dev {
		return ""
	}
	for i := 0; i < 4096; i++ {
		parent := filepath.Dir(cur)
		if parent == cur {
			return cur
		}
		d, ok := e.deviceOf(parent)
		if !ok || d != dev {
			return cur
		}
		cur = parent
	}
	return ""
}

func (e *Env) deviceOf(path string) (uint64, bool) {
	if e.device != nil {
		return e.device(path)
	}
	var st unix.Stat_t
	if err := unix.Stat(path, &st); err != nil {
		return 0, false
	}
	return st.Dev, true
}

func nearestExisting(path string) string {
	for i := 0; i < 4096; i++ {
		if _, err := os.Lstat(path); err == nil {
			return path
		}
		parent := filepath.Dir(path)
		if parent == path {
			return path
		}
		path = parent
	}
	return path
}

// resolveExisting resolves the links in the part of path that exists.
func resolveExisting(path string) string {
	existing := nearestExisting(path)
	resolved, err := filepath.EvalSymlinks(existing)
	if err != nil {
		return path
	}
	return filepath.Join(resolved, strings.TrimPrefix(path, existing))
}

// ensureOwnedDir creates dir with 0700 when missing and refuses one that is a
// symlink, not a directory, owned by someone else or writable by others. On a
// volume without Unix modes (NTFS, FAT) every folder can read back as 0777, so
// there the write bits count only when a chmod can clear them.
func (e *Env) ensureOwnedDir(dir string, volume bool) error {
	info, err := os.Lstat(dir)
	if os.IsNotExist(err) {
		if err := os.MkdirAll(dir, 0o700); err != nil {
			return fmt.Errorf("cannot create Trash directory %s: %w", dir, err)
		}
		info, err = os.Lstat(dir)
	}
	if err != nil {
		return err
	}
	if info.Mode()&os.ModeSymlink != 0 || !info.IsDir() {
		return fmt.Errorf("Trash path is not a normal directory: %s", dir)
	}
	st, ok := info.Sys().(*syscall.Stat_t)
	if !ok || int(st.Uid) != e.UID {
		return fmt.Errorf("Trash directory is not owned by you: %s", dir)
	}
	if volume && info.Mode().Perm()&0o022 != 0 {
		chmod := e.chmod
		if chmod == nil {
			chmod = os.Chmod
		}
		if err := chmod(dir, 0o700); err != nil && !errors.Is(err, unix.EOPNOTSUPP) {
			return fmt.Errorf("Trash directory is writable by others: %s: %w", dir, err)
		}
		// Still writable after that: the mount decides the modes, not the folder.
		return nil
	}
	if info.Mode().Perm()&0o022 != 0 {
		return fmt.Errorf("Trash directory is writable by others: %s", dir)
	}
	return nil
}

// maxTrashName leaves room in the 255 bytes of a file name for a ".1000"
// suffix and ".trashinfo".
const maxTrashName = 255 - len(".trashinfo") - len(".1000")

// shortTrashName cuts a long name between characters and keeps a short file
// extension. Path= holds the full name, so a restore gives it back.
func shortTrashName(base string) string {
	if len(base) <= maxTrashName {
		return base
	}
	ext := filepath.Ext(base)
	if len(ext) > 16 {
		ext = ""
	}
	cut := maxTrashName - len(ext)
	// A character has at most three continuation bytes; more means the name is
	// not UTF-8 and any cut is as good.
	for i := 0; i < utf8.UTFMax-1 && !utf8.RuneStart(base[cut]); i++ {
		cut--
	}
	return base[:cut] + ext
}

// reserveInfo creates <name>.trashinfo with O_EXCL, trying name, name.2, …
// reserveInfo claims the first free name: no info file and no item in files/
// (a stray item left without its info file would otherwise block the name).
func reserveInfo(infoDir, filesDir, base, body string) (string, string, error) {
	if base == "" || base == "." || base == "/" || base == ".." {
		return "", "", fmt.Errorf("invalid item name %q", base)
	}
	base = shortTrashName(base)
	for i := 1; i <= 1000; i++ {
		name := base
		if i > 1 {
			name = fmt.Sprintf("%s.%d", base, i)
		}
		if _, err := os.Lstat(filepath.Join(filesDir, name)); err == nil {
			continue
		}
		infoPath := filepath.Join(infoDir, name+".trashinfo")
		f, err := os.OpenFile(infoPath, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
		if errors.Is(err, os.ErrExist) {
			continue
		}
		if err != nil {
			return "", "", fmt.Errorf("cannot write Trash info: %w", err)
		}
		if err := writeInfo(f, body); err != nil {
			_ = os.Remove(infoPath)
			// The cause (no space left) is what the user can act on.
			return "", "", fmt.Errorf("cannot write Trash info for %s: %w", base, err)
		}
		return name, infoPath, nil
	}
	return "", "", fmt.Errorf("no free Trash name for %s", base)
}

// writeInfo writes, syncs and closes f and returns the first error.
func writeInfo(f *os.File, body string) error {
	_, werr := f.WriteString(body)
	serr := f.Sync()
	cerr := f.Close()
	return cmp.Or(werr, serr, cerr)
}

// rename never replaces an existing destination: renameat2(RENAME_NOREPLACE)
// where the filesystem supports it, else a checked plain rename.
func (e *Env) rename(src, dst string) error {
	if !e.noReplaceOK {
		err := unix.Renameat2(unix.AT_FDCWD, src, unix.AT_FDCWD, dst, unix.RENAME_NOREPLACE)
		if err == nil {
			return nil
		}
		if !errors.Is(err, unix.EINVAL) && !errors.Is(err, unix.ENOSYS) {
			return err
		}
		e.noReplaceOK = true
	}
	if _, err := os.Lstat(dst); err == nil {
		return fmt.Errorf("Trash destination already exists: %s", dst)
	}
	return os.Rename(src, dst)
}

// EncodePath percent-encodes a path for Path= (RFC 3986 unreserved and '/' stay).
func EncodePath(p string) string {
	const hex = "0123456789ABCDEF"
	var b strings.Builder
	for i := 0; i < len(p); i++ {
		c := p[i]
		switch {
		case c >= 'A' && c <= 'Z', c >= 'a' && c <= 'z', c >= '0' && c <= '9',
			c == '-', c == '.', c == '_', c == '~', c == '/':
			b.WriteByte(c)
		default:
			b.WriteByte('%')
			b.WriteByte(hex[c>>4])
			b.WriteByte(hex[c&15])
		}
	}
	return b.String()
}
