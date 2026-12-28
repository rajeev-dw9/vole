package mountinfo

import "testing"

func TestParse(t *testing.T) {
	got, unread := Parse("36 35 98:0 /sub /mnt/a\\040b\\134c rw,noatime master:1 shared:2 - ext4 /dev/sdb1 rw\nbroken line\n" +
		"37 35 0:50 / /nas rw - nfs4 nas:/x rw\n")
	want := Mount{Major: "98", Minor: "0", Root: "/sub", Mountpoint: `/mnt/a b\c`, Options: "rw,noatime", FSType: "ext4", Source: "/dev/sdb1"}
	if len(got) != 2 || unread != 1 || got[0] != want || got[1].Mountpoint != "/nas" {
		t.Fatalf("Parse = %+v, %d unread", got, unread)
	}
}

// The kernel writes white space other than a space, tab or newline as it is.
func TestParseKeepsUnescapedWhiteSpaceInNames(t *testing.T) {
	for _, space := range []string{"\u3000", "\u00a0", "\u0085", "\r", "\v", "\f"} {
		got, unread := Parse("37 35 0:50 / /w/my" + space + "proj/disk rw - nfs4 nas:/x rw\n")
		if len(got) != 1 || unread != 0 || got[0].Mountpoint != "/w/my"+space+"proj/disk" || got[0].Source != "nas:/x" {
			t.Errorf("%q: Parse = %+v, %d unread", space, got, unread)
		}
	}
}
