"""openwrt/overlay/etc/uci-defaults/96-aurora-feed: Aurora's update source, added on the first boot.

The Aurora design page keeps asking to add its author's feed until /etc/apk/repositories.d/customfeeds.list holds a
line of openwrt.eamonxg.fun; its "Add" button also installs the key that ships with luci-app-aurora-config. The
first-boot script does the same, keeps the device's own feeds, adds nothing twice, and leaves a channel the app chose.
The image keeps the package's own customfeeds.list, so a system update keeps the device's file (mu300-update).
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOP

SCRIPT = TOP / 'openwrt/overlay/etc/uci-defaults/96-aurora-feed'
LINE = 'https://openwrt.eamonxg.fun/snapshots/apk/packages.adb'
STOCK = '# add your custom package feeds here\n#\n# http://www.example.com/path/to/files/packages.adb\n'


@unittest.skipUnless(shutil.which('sh'), 'needs a POSIX shell')
class AuroraFeed(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-feed-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'usr/share/aurora/feed').mkdir(parents=True)
        (self.root / 'usr/share/aurora/feed/eamonxg.pem').write_text('-----BEGIN PUBLIC KEY-----\nfixture\n')
        (self.root / 'etc/apk/repositories.d').mkdir(parents=True)
        self.list = self.root / 'etc/apk/repositories.d/customfeeds.list'
        self.list.write_text(STOCK)

    def run_script(self):
        return subprocess.run(['sh', str(SCRIPT)], env={'IPKG_INSTROOT': str(self.root), 'PATH': '/usr/bin:/bin'},
                              capture_output=True, text=True, timeout=10)

    def test_adds_the_key_and_the_line_once(self):
        for _ in range(2):
            result = self.run_script()
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.list.read_text(), STOCK + LINE + '\n')
        self.assertEqual((self.root / 'etc/apk/keys/eamonxg.pem').read_text(),
                         (self.root / 'usr/share/aurora/feed/eamonxg.pem').read_text())

    def test_keeps_the_device_feeds_and_a_channel_the_app_chose(self):
        own = STOCK + 'https://example.org/feed/packages.adb\nhttps://openwrt.eamonxg.fun/releases/apk/packages.adb\n'
        self.list.write_text(own)
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(self.list.read_text(), own)

    def test_without_the_aurora_app_it_changes_nothing(self):
        shutil.rmtree(self.root / 'usr/share/aurora')
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(self.list.read_text(), STOCK)
        self.assertFalse((self.root / 'etc/apk/keys').exists())

    def test_the_image_keeps_the_stock_list_and_the_script_is_executable(self):
        # the image's customfeeds.list stays the package's own, so mu300-update keeps the device's file
        rootfs = (TOP / 'openwrt/build-rootfs.sh').read_text(encoding='utf-8')
        self.assertNotIn('customfeeds.list', rootfs)
        self.assertNotIn('/apk/packages.adb', rootfs.replace('downloads.openwrt.org', ''))
        mode = subprocess.run(['git', '-C', str(TOP), 'ls-files', '-s', str(SCRIPT.relative_to(TOP))],
                              capture_output=True, text=True).stdout.split()
        if mode:
            self.assertEqual(mode[0], '100755')
        self.assertTrue(SCRIPT.read_bytes().startswith(b'#!/bin/sh\n'))
        self.assertNotIn(b'\r', SCRIPT.read_bytes())


if __name__ == '__main__':
    unittest.main()
