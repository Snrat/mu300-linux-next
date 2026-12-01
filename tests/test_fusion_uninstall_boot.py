"""The real Fusion inits keep the hook that offline OpenWrt removal needs.

Removing a Fusion format 3 installation binds payload/boot-components.bin to
the device's stock Android boot, as installation does, and then cuts the
packaged init at a fixed anchor (installer/backend/uninstall_boot.py). This
builds that one-shot image from this repository's own init scripts: a change
on either side that loses the anchor fails here instead of on a device.
Offline only; the synthetic stock boot is not any model's real image.
"""
from pathlib import Path
import runpy
import struct
import sys
import unittest

TOP = Path(__file__).resolve().parents[1]
CODEC = runpy.run_path(str(TOP/'installer/runtime/luci-app-unisoc-ota/root/usr/lib/unisoc-ota/boot.py'))
sys.path.insert(0, str(TOP/'installer'))
from backend.uninstall_boot import archives, build, entries  # noqa: E402

INITS = {'mu300': TOP/'boot/init', 'u30pro': TOP/'platforms/ums9632/devices/u30pro/init'}


def stock_template():
    """64 MiB boot v4 with a stock command line and an AVB footer."""
    header = bytearray(4096); header[:8] = b'ANDROID!'
    struct.pack_into('<II', header, 8, 4096, 4096); struct.pack_into('<I', header, 40, 4)
    command = b'console=ttyS1 buildvariant=user'
    header[44:44+len(command)] = command
    body = bytes(header)+b'K'*4096+b'R'*4096
    footer = bytearray(64); footer[:4] = b'AVBf'
    struct.pack_into('>QQQ', footer, 12, len(body), len(body), 128)
    return (body+b'V'*128).ljust((64 << 20)-64, b'\0')+bytes(footer)


class RemovalHook(unittest.TestCase):
    def removal_image(self, init, slot):
        ramdisk = CODEC['overlay']({'init': (init, 0o100755)})
        base = CODEC['generic_image'](stock_template(), CODEC['generic_payload'](b'Image'*1000, ramdisk))
        image = build(base, 'mu300', {'openwrt-uninstall/request': b'fixture\n'}, android_slot=slot)
        kernel, size = struct.unpack_from('<II', image, 8)
        start = 4096+((kernel+4095) & ~4095)
        return image, {n: b for a in archives(image[start:start+size]) for n, b, _ in entries(a)}

    def test_generic_ramdisk_inits_stop_at_the_removal_hook(self):
        for profile, path in INITS.items():
            with self.subTest(profile=profile):
                init = path.read_bytes()
                image, files = self.removal_image(init, 'a')
                hooked = files['init'].decode()
                self.assertTrue(hooked.endswith('exec /bin/busybox sh /openwrt-uninstall/worker.sh\n'))
                self.assertIn('openwrt-uninstall/worker.sh', files)
                self.assertEqual(files['openwrt-uninstall/request'], b'fixture\n')
                self.assertIn(b'openwrt.uninstall=1', image[44:1580])
                if profile == 'mu300':
                    # Modules and partitions are set up before the anchor;
                    # nothing after it (root mount, switch_root) remains.
                    self.assertIn('\nload_vendor_modules\nfind_partitions\n', hooked)
                    self.assertNotIn('ROOT_OFFSET=', hooked)
                    self.assertIn('persist() { :; }', hooked)
                else:
                    self.assertIn("log 'stage=storage-ready'", init.decode())
                    self.assertEqual(files['etc/mu300-android-slot'], b'a\n')
                    self.assertNotIn('mu300-desktop-storage.sh', hooked)


if __name__ == '__main__':
    unittest.main()
