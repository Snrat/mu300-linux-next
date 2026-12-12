package main

import (
	"strings"
	"testing"

	"github.com/Snrat/mu300-linux-next/installer/engine/internal/probe"
	"github.com/Snrat/mu300-linux-next/installer/engine/internal/txn"
)

// Upstream's root lies after userdata outside any partition, so the removal's target is the whole disk: the
// confirmation names the area and where it starts. "Remove OpenWrt partition mmcblk0" read as erasing the disk
// (U30 Air with the upstream mu300-linux).
func TestUninstallSummaryNamesAnUpstreamArea(t *testing.T) {
	var device probe.Device = &txn.Device{UserdataBytes: 20350763008}
	previous, offset := int64(20350763008), int64(26638024704)
	plan := &txn.Plan{Method: "uninstall", Target: "mmcblk0", OpenWrtBytes: 4 << 30, AndroidBytes: 24647827456,
		PreviousAndroidBytes: &previous, RootLayout: "mu300-upstream-region-v1", RootOffsetBytes: &offset}
	lines := summary("uninstall", device, plan)
	want := "Remove the OpenWrt area an earlier installer put on mmcblk0 at 24.81 GiB (4.00 GiB) / " +
		"删除旧安装器放在 mmcblk0 上 24.81 GiB 处的 OpenWrt 区域（4.00 GiB）"
	if lines[0] != want {
		t.Fatalf("%q, want %q", lines[0], want)
	}
	if !strings.Contains(lines[1], "18.95 GiB -> 22.96 GiB") {
		t.Fatalf("%q", lines[1])
	}
	plan.Target, plan.RootLayout, plan.RootOffsetBytes = "mmcblk0p76", "", nil
	if lines := summary("uninstall", device, plan); lines[0] != "Remove OpenWrt partition mmcblk0p76 (4.00 GiB) / 删除 OpenWrt 分区" {
		t.Fatalf("a partition: %q", lines[0])
	}
}
