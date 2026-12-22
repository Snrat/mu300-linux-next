#!/usr/bin/env python3
"""Apply the reviewed Wi-Fi patches to the caller's owned root staging.

The existing DFS patch stays immutable. A prepared root may add the new band
guard without bypassing its prior source/result receipt or reinstalling rootfs.
"""
import hashlib
import json
from pathlib import Path
import subprocess

PATCHES = ('wifi-scripts-no-dfs.patch', 'wifi-scripts-chanlist-band.patch')
RELATIVE = 'usr/share/ucode/wifi/hostapd.uc'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def leftovers(root):
    """What patching left beside the generator (GNU patch's backup or rejects): none may reach an image."""
    target = Path(root)/RELATIVE
    return sorted(p.name for p in target.parent.iterdir()
                  if p.name != target.name and p.name.startswith((target.name+'.', target.name+'~')))


def stage(root, patch_dir, receipt):
    root, patch_dir, receipt = Path(root), Path(patch_dir), Path(receipt)
    target = root / RELATIVE
    applied = json.loads(receipt.read_text()) if receipt.is_file() else {}
    # Verify every existing contribution against the composed current file
    # before modifying anything, including when another patch is newly added.
    for name in PATCHES:
        if name in applied and applied[name] != {'patch': digest(patch_dir/name), 'result': digest(target)}:
            raise ValueError('Shared root patch source/result changed: ' + name)
    for name in PATCHES:
        if name in applied:
            continue
        # (GNU patch keeps the file as it found it, hostapd.uc.orig, when a
        # hunk applies at an offset: the U30 Pro and F50 Pro 1.3.4 images had it)
        argv = ['patch', '--batch', '--fuzz=0', '--no-backup-if-mismatch', '-d', str(root), '-p1', '-i',
                str(patch_dir/name)]
        subprocess.run(argv + ['--dry-run'], check=True, capture_output=True, text=True)
        subprocess.run(argv, check=True, capture_output=True, text=True)
        applied[name] = {'patch': digest(patch_dir/name), 'result': digest(target)}
        # Both reviewed patches contribute to one file. Record the verified
        # composed result, so a later repeat validates the real final file.
        for previous in PATCHES:
            if previous in applied:
                applied[previous]['result'] = digest(target)
        temporary = receipt.with_suffix(receipt.suffix+'.new')
        temporary.write_text(json.dumps(applied, indent=2)+'\n')
        temporary.replace(receipt)
    # The backup an earlier staging of these patches left in a prepared root
    # (the receipt records them, so it is this tool's own) goes; anything else
    # stops the build.
    backup = target.with_name(target.name+'.orig')
    if backup.is_file() and not backup.is_symlink():
        backup.unlink()
    left = leftovers(root)
    if left:
        raise ValueError('Patch leftovers beside the Wi-Fi generator: '+', '.join(left))
    text = target.read_text()
    for function in ('device_no_dfs', 'device_chanlist_band'):
        if text.count(function+'(config);') != 1:
            raise ValueError('Shared Wi-Fi policy missing or duplicated: '+function)
    return applied
