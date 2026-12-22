"""extra-modules asks only for the vendor modules the shipped mainline kernel has.

Its modprobe list was the vendor 5.4 kernel's. On 6.18.67 seven of its names exist neither as a module nor built in,
and each logged FAILED at every boot (h2ch, kanoqwq/mu300-linux#25). The CP/DDR frequency scaling and the GPU stay:
the build makes them and stock Android loads them (sprd_dvfs, docs/FUSION-HANDOFF.zh-CN.md R0.4/R0.5).
"""
import re
import unittest

from helpers import BIN, TOP, ShellTest

LOADER = BIN / 'extra-modules'
GONE = ('sprd_soc_thm', 'thermal-generic-adc', 'sprd_cpu_cooling', 'zte_sar', 'zte_card_holder_det', 'sc27xx-vibra',
        'sprd_gpu_cooling')
# built into the kernel: the symbol in the mainline configuration
BUILT_IN = {'leds-sc27xx-bltc': 'CONFIG_LEDS_SC27XX_BLTC'}
# built by upstream/build-modules.sh: the directory under upstream/modules
OUT_OF_TREE = {'sprd_cp_dvfs': 'sprd_dvfs', 'sprd_ddr_dvfs': 'sprd_dvfs', 'mali_kbase': 'mali'}


def modprobe_loop():
    """(the names, the code) of extra-modules' modprobe loop."""
    found = re.search(r'^for m in ([^;\n]*); do\n    if modprobe "\$m" .*?^done\n', LOADER.read_text(encoding='utf-8'),
                      re.M | re.S)
    return found.group(1).split(), found.group(0)


class ModuleList(unittest.TestCase):
    def test_every_name_is_a_module_the_mainline_build_provides(self):
        listed, _ = modprobe_loop()
        self.assertEqual(sorted(listed), sorted([*BUILT_IN, *OUT_OF_TREE]))
        self.assertFalse(set(GONE) & set(listed))
        config = (TOP / 'upstream/mu300-mainline.config').read_text(encoding='utf-8')
        for name, symbol in BUILT_IN.items():
            self.assertRegex(config, rf'(?m)^{symbol}=y$', name)
        build = (TOP / 'upstream/build-modules.sh').read_text(encoding='utf-8')
        mods = re.search(r'^mods=\$\{\*:-([^}]*)\}', build, re.M).group(1).split()
        for name, folder in OUT_OF_TREE.items():
            with self.subTest(name):
                self.assertIn(folder, mods)
                kbuild = ''.join(p.read_text(encoding='utf-8') for p in (TOP / 'upstream/modules' / folder).glob('*')
                                 if p.name in ('Makefile', 'Kbuild'))
                self.assertRegex(kbuild, rf'(?m)^obj-\S+\s*[+:]?=.*\b{re.escape(name)}\.o\b')


class Loading(ShellTest):
    def test_the_vendor_names_are_not_asked_for_and_a_missing_module_is_logged(self):
        _, code = modprobe_loop()
        code = code.replace('/tmp/mu300-modprobe.err', str(self.tmp / 'modprobe.err'))
        self.stub('modprobe', 'echo "$1" >> "$STUBLOG/asked"\n'
                              '[ "$1" != "$MISSING" ] || { echo "modprobe: module $1 not found" >&2; exit 1; }')
        for shell in self.each_shell():
            (self.tmp / 'asked').unlink(missing_ok=True)
            r = self.sh(shell, code, MISSING='sprd_ddr_dvfs')
            self.assertEqual(r.stderr, '')
            self.assertEqual((self.tmp / 'asked').read_text().split(),
                             ['leds-sc27xx-bltc', 'sprd_cp_dvfs', 'sprd_ddr_dvfs', 'mali_kbase'])
            self.assertEqual(r.stdout.splitlines(),
                             ['loaded leds-sc27xx-bltc', 'loaded sprd_cp_dvfs',
                              'FAILED sprd_ddr_dvfs: modprobe: module sprd_ddr_dvfs not found', 'loaded mali_kbase'])


if __name__ == '__main__':
    unittest.main()
