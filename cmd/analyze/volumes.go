package main

import (
	"os"
	"path/filepath"
	"strings"

	"github.com/tw93/mole/internal/mountinfo"
)

// mountInfo is one parsed line of /proc/self/mountinfo.
type mountInfo = mountinfo.Mount

func parseMountInfo(text string) []mountInfo {
	mounts, _ := mountinfo.Parse(text)
	return mounts
}

// Read the mount table, without probing or waking mounted filesystems.
// The existing overview workers size eligible volumes after the first paint.
func mountedVolumeOverviewEntries() []dirEntry {
	data, err := os.ReadFile("/proc/self/mountinfo")
	if err != nil {
		return nil
	}
	return overviewEntriesForMounts(parseMountInfo(string(data)))
}

var pseudoFSTypes = map[string]bool{
	"proc": true, "sysfs": true, "tmpfs": true, "devtmpfs": true, "devpts": true,
	"overlay": true, "squashfs": true, "autofs": true, "nsfs": true,
	"tracefs": true, "debugfs": true, "bpf": true, "mqueue": true,
	"configfs": true, "securityfs": true, "pstore": true, "efivarfs": true,
	"hugetlbfs": true, "ramfs": true, "binfmt_misc": true, "fusectl": true,
	"fuse.portal": true, "rpc_pipefs": true, "selinuxfs": true,
}

var networkFSTypes = map[string]bool{
	"cifs": true, "smb3": true, "sshfs": true, "fuse.sshfs": true,
	"ncpfs": true, "9p": true, "afs": true, "ceph": true, "glusterfs": true,
	"fuse.glusterfs": true,
}

// skipMountFS reports filesystem types that never belong in the overview.
// fuseblk (NTFS-3g, exFAT over FUSE) is a real local disk and stays.
func skipMountFS(fstype string) bool {
	switch {
	case fstype == "fuseblk":
		return false
	case pseudoFSTypes[fstype], networkFSTypes[fstype]:
		return true
	case strings.HasPrefix(fstype, "cgroup"), strings.HasPrefix(fstype, "nfs"):
		return true
	case strings.HasPrefix(fstype, "fuse."):
		// gvfsd-fuse, portal, rclone, s3fs and similar user-space mounts.
		return true
	}
	return false
}

var skipMountPrefixes = []string{
	"/proc", "/sys", "/dev", "/snap", "/var/lib/docker", "/var/lib/containers",
	"/var/lib/flatpak/runtime", "/run/user", "/run/snapd", "/.snapshots", "/timeshift",
}

func mountPathSkipped(path string) bool {
	for _, p := range skipMountPrefixes {
		if path == p || strings.HasPrefix(path, p+"/") {
			return true
		}
	}
	return false
}

// overviewEntriesForMounts turns the mount table into overview rows. The root
// filesystem has its own rows (Home, /usr, /var), so it only registers itself
// to keep other mounts of the same btrfs filesystem from listing again.
func overviewEntriesForMounts(mounts []mountInfo) []dirEntry {
	var entries []dirEntry
	seenPath := make(map[string]bool)
	seenBtrfs := make(map[string]bool)
	for _, mount := range mounts {
		path := mount.Mountpoint
		// Each btrfs subvolume mount reports its own st_dev, but they are one
		// filesystem: decide by source and type, not by device number.
		btrfsKey := mount.FSType + "\x00" + mount.Source
		if mount.FSType == "btrfs" && seenBtrfs[btrfsKey] {
			continue
		}
		if path == "/" {
			seenBtrfs[btrfsKey] = true
			continue
		}
		// Local writable volumes only. Read-only images, bind mounts of a
		// directory (root other than "/"; btrfs subvolumes legitimately have
		// one), runtime trees and snapshot mounts do not belong in overview.
		if skipMountFS(mount.FSType) ||
			strings.Contains(","+mount.Options+",", ",ro,") ||
			(mount.FSType != "btrfs" && mount.Root != "/") ||
			!strings.HasPrefix(path, "/") || filepath.Clean(path) != path ||
			mountPathSkipped(path) || seenPath[path] {
			continue
		}
		if mount.FSType == "btrfs" {
			seenBtrfs[btrfsKey] = true
		}
		seenPath[path] = true
		entries = append(entries, dirEntry{Name: filepath.Base(path), Path: path, IsDir: true, Size: -1})
	}
	return entries
}
