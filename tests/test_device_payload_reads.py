"""Generic payload preparation reads large stock files: every read states its size.

Without an expected size the desktop installer's binary reader accepts at most
16 MiB, so the 64 MiB stock boot template and the target vendor archive were
rejected with "Binary read size mismatch" on every MU300 command-line install.
"""
import re
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / 'backend/device_payload.py').read_text(encoding='utf-8')
ADAPTER = (Path(__file__).resolve().parents[1] / 'backend/adapter.py').read_text(encoding='utf-8')


class DevicePayloadReads(unittest.TestCase):
    def test_every_android_read_passes_the_expected_size(self):
        calls = re.findall(r'android\.read\(([^)]*)\)', SOURCE)
        self.assertGreaterEqual(len(calls), 3)
        for call in calls:
            self.assertIn('expected_size=', call, call)

    def test_stock_boot_template_is_read_at_its_verified_size(self):
        self.assertIn("android.read('cat ' + part, expected_size=64 << 20)", SOURCE)

    def test_gui_read_accepts_and_checks_the_expected_size(self):
        self.assertIn('lambda android, command, expected_size=None:self.read_legacy(android, command, expected_size)',
                      ADAPTER)
        self.assertIn('if expected_size is not None and len(data) != expected_size:', ADAPTER)


if __name__ == '__main__':
    unittest.main()
