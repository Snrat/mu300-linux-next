"""The private vendor stage is built with the modes it will have in the rootfs.

The stage is merged into the target rootfs as it is. Built under umask 077, its
lib/ and opt/ were 0700, the installed /lib was closed to every service that
does not run as root, and procd waited for ubusd forever (R0.1 on a U30 Air).
The parent firmware repository runs the staging command end to end.
"""
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / 'backend/device_payload.py').read_text(encoding='utf-8')


class VendorStage(unittest.TestCase):
    def test_stage_stays_private_while_its_tree_uses_the_install_umask(self):
        self.assertIn("'set -eu; umask 077; stage='", SOURCE)
        self.assertIn('chmod 700 "$stage/vendor" "$stage/vendor-tmp"', SOURCE)
        self.assertIn("'(umask 022; MU300_PLATFORM='", SOURCE)

    def test_subset_archive_is_written_in_a_private_directory(self):
        self.assertIn('TMPDIR="$stage/vendor-tmp"', SOURCE)
        self.assertNotIn('TMPDIR="$stage" ', SOURCE)
        self.assertIn('rmdir "$stage/vendor-tmp"', SOURCE)


if __name__ == '__main__':
    unittest.main()
