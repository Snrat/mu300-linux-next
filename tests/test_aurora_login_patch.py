"""The Aurora login page patch (G5 observation 15).

LuCI's header creates L = new LuCI() on every page, the login page too, and luci.js of LuCI 26.339 formats with
String.prototype.format, which cbi.js defines. Aurora 1.4.3 leaves cbi.js out of its login page (blank_page), so the
login page logged "format is not a function". openwrt/patches/aurora-login-cbi.patch loads cbi.js on every page, as
the Bootstrap theme does; the MU300 rootfs build and the U30 Pro / F50 Pro roots apply it.
"""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOP

PATCH = TOP / 'openwrt/patches/aurora-login-cbi.patch'
HEADER = 'usr/share/ucode/luci/template/themes/aurora/header.ut'
CBI = '\t\t<script src="{{ resource }}/cbi.js?v=1.4.3"></script>'
MARK = "Fusion: LuCI's header creates"


def side(kind):
    """The hunk's lines as the original ('a') or the patched ('b') header has them."""
    out = []
    for line in PATCH.read_text(encoding='utf-8').splitlines()[3:]:
        if line.startswith(' ') or line.startswith('-' if kind == 'a' else '+'):
            out.append(line[1:])
    return out


class AuroraLoginPatch(unittest.TestCase):
    def test_only_cbi_js_leaves_the_blank_page_condition(self):
        lines = PATCH.read_text(encoding='utf-8').splitlines()
        self.assertEqual(lines[:2], ['--- a/' + HEADER, '+++ b/' + HEADER])
        self.assertEqual(sum(1 for line in lines if line.startswith('@@')), 1)
        removed = [line[1:] for line in lines[2:] if line.startswith('-')]
        added = [line[1:] for line in lines[2:] if line.startswith('+')]
        self.assertEqual(removed, [CBI])
        self.assertEqual(added[-1], CBI)
        comment = '\n'.join(added[:-1])
        self.assertTrue(comment.strip().startswith('{#') and comment.strip().endswith('#}'), comment)
        self.assertIn(MARK, comment)

        def inside_blank_page_condition(text):
            depth, found = 0, []
            for line in text:
                if '{% if (!blank_page): %}' in line:
                    depth += 1
                elif '{% endif %}' in line and depth:
                    depth -= 1
                elif line == CBI:
                    found.append(depth > 0)
            return found
        self.assertEqual(inside_blank_page_condition(side('a')), [True])
        self.assertEqual(inside_blank_page_condition(side('b')), [False])
        # the translations stay for the pages after the login
        self.assertTrue(any('admin/translations' in line for line in side('b')))

    @unittest.skipUnless(shutil.which('patch'), 'needs patch')
    def test_applies_to_the_original_and_only_once(self):
        with tempfile.TemporaryDirectory(prefix='aurora-') as temp:
            root = Path(temp)
            header = root / HEADER
            header.parent.mkdir(parents=True)
            # the original region at another offset, as in the theme's real file
            header.write_text('\n'.join(['<!-- earlier -->'] * 5 + side('a') + ['<!-- later -->']) + '\n', encoding='utf-8')
            argv = ['patch', '--batch', '--fuzz=0', '-d', str(root), '-p1', '-i', str(PATCH)]
            subprocess.run(argv + ['--dry-run'], check=True, capture_output=True)
            subprocess.run(argv, check=True, capture_output=True)
            text = header.read_text(encoding='utf-8')
            self.assertEqual(text.count('cbi.js?v='), 1)
            self.assertIn(MARK, text)
            # a second run is refused by patch: the builds skip an already patched header by the mark
            again = subprocess.run(argv + ['--dry-run', '--forward'], capture_output=True)
            self.assertNotEqual(again.returncode, 0)

    def test_both_builds_apply_it(self):
        rootfs = (TOP / 'openwrt/build-rootfs.sh').read_text(encoding='utf-8')
        self.assertIn('/in/aurora-login-cbi.patch:ro', rootfs)
        self.assertEqual(rootfs.count('-p1 -i /in/aurora-login-cbi.patch'), 1)
        self.assertLess(rootfs.index('add --allow-untrusted /in/luci-theme-aurora.apk'),
                        rootfs.index('-p1 -i /in/aurora-login-cbi.patch'))
        pro = (TOP / 'platforms/ums9632/tools/u30pro-package.py').read_text(encoding='utf-8')
        self.assertIn("REPO/'openwrt/patches/aurora-login-cbi.patch'", pro)
        self.assertIn('THEME_MARK = "' + MARK + '"', pro)
        install = pro.index("'/theme.apk'],check=True)")
        self.assertEqual(pro.index('stage_theme_patch(ROOT)', install) - install, len("'/theme.apk'],check=True)\n    "))
        self.assertTrue(re.search(r'if THEME_MARK not in header\.read_text', pro))


if __name__ == '__main__':
    unittest.main()
