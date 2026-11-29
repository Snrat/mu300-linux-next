"""The OpenWrt image is copied out of its build container without the engine's runtime files.

Built with Podman, R0.1 shipped run/.containerenv and run/secrets: /run was copied
with the rest of the container's root. Docker keeps its marker in /.dockerenv,
which the /* glob never matched, so earlier Docker builds did not show this.
"""
import re
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
BUILDERS = (TOP/'openwrt/build-rootfs.sh', TOP/'platforms/u30pro/openwrt/build-rootfs.sh')


class ContainerCopy(unittest.TestCase):
    def test_run_stays_in_the_build_container(self):
        for builder in BUILDERS:
            with self.subTest(builder=builder.relative_to(TOP).as_posix()):
                text = builder.read_text(encoding='utf-8')
                skip = re.search(r'for e in /\*; do\n\s+case "\$e" in ([^)]*)\) continue', text)
                self.assertIsNotNone(skip)
                self.assertIn('/run', skip.group(1).split('|'))
                # the image still has an empty /run for the initramfs to move its own onto
                self.assertIn('mkdir -p $R/proc $R/sys $R/dev $R/tmp $R/run $R/opt', text)


if __name__ == '__main__':
    unittest.main()
