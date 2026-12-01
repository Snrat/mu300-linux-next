"""mu300-modemd's own ucode modules resolve the way ucode loads them, in both trees.

The tree merge (4e0b85c3) loaded the u30pro-only modules with require(), which
resolves neither a hyphenated name ('mu300.native-channel') nor a module's
exported functions: on a U30 Pro or F50 Pro the daemon opened no AT channel,
and the B1 build's Pro release checks stopped on it. Static imports resolve by
path, so every imported mu300.* module must be shipped where each image's
build copies usr/share/ucode/mu300 from: the repository's tree for every image, plus the
UMS9632 platform directory's additions for U30 Pro and F50 Pro.
"""
import re
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
PRO = TOP / 'platforms/ums9632'
DAEMON = 'rootfs/overlay/opt/mu300/bin/mu300-modemd'
MODULES = 'rootfs/overlay/usr/share/ucode/mu300'


class ModemdModules(unittest.TestCase):
    def test_every_imported_module_ships_in_both_images(self):
        source = (TOP / DAEMON).read_text(encoding='utf-8')
        names = re.findall(r"^import [^;]*? from 'mu300\.([A-Za-z0-9_-]+)';", source, re.M)
        self.assertIn('native-channel', names)
        self.assertIn('high-rail', names)
        for image, trees in (('mu300', (TOP,)), ('ums9632', (TOP, PRO))):
            for name in names:
                with self.subTest(image=image, module=name):
                    self.assertTrue(any((tree / MODULES / (name + '.uc')).is_file() for tree in trees))

    def test_require_names_are_resolvable(self):
        source = (TOP / DAEMON).read_text(encoding='utf-8')
        for name in re.findall(r"require\('([^']+)'\)", source):
            with self.subTest(module=name):
                self.assertRegex(name, r'^[A-Za-z0-9_.]+$')

    def test_u30pro_behaviour_stays_behind_the_platform_gate(self):
        source = (TOP / DAEMON).read_text(encoding='utf-8')
        self.assertIn('let wire = IS_U30PRO ? native_channel.wire(b.dev,r.cmd) : r.cmd;', source)
        self.assertRegex(source, r'const high_rail = IS_U30PRO\s*\?\s*high_rail_tracker\(true,')

    def test_platform_modules_never_shadow_shared_ones(self):
        # The platform directory only adds modules; a second copy would silently win in its image.
        for path in sorted((PRO / MODULES).glob('*.uc')):
            with self.subTest(module=path.name):
                self.assertFalse((TOP / MODULES / path.name).exists())


if __name__ == '__main__':
    unittest.main()
