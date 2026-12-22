"""The mainline build ships the DDR and modem DVFS modules stock Android loads.

R0.1 on a U30 Air: extra-modules asked for sprd_ddr_dvfs and sprd_cp_dvfs and
modprobe found neither, because the root build compiled no DVFS module; the
DDR stayed at one frequency. dikeckaan's port of the vendor drivers
(upstream/modules/sprd_dvfs, from the dikeckaan snapshot) is now built after
the modem stack whose SIPC exports and headers it uses.
"""
import hashlib
import re
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
DVFS = TOP / 'upstream/modules/sprd_dvfs'


class DdrCpDvfsBuild(unittest.TestCase):
    def test_built_after_the_modem_stack(self):
        text = (TOP / 'upstream/build-modules.sh').read_text(encoding='utf-8')
        mods = re.search(r'^mods=\$\{\*:-([^}]*)\}', text, re.M).group(1).split()
        self.assertIn('sprd_dvfs', mods)
        self.assertLess(mods.index('sprd_modem'), mods.index('sprd_dvfs'))

    def test_module_names_match_what_extra_modules_loads(self):
        made = set(re.findall(r'(\w+)\.o', re.search(r'^obj-m \+= (.*)$', (DVFS / 'Makefile').read_text(encoding='utf-8'), re.M).group(1)))
        self.assertEqual(made, {'sprd_ddr_dvfs', 'sprd_cp_dvfs'})
        loader = (TOP / 'rootfs/overlay/opt/mu300/bin/extra-modules').read_text(encoding='utf-8')
        listed = re.search(r'^for m in ([^;\n]*); do\n    if modprobe "\$m"', loader, re.M).group(1).split()
        self.assertTrue(made <= set(listed), listed)

    def test_pm_sys_is_reached_from_a_work_item_not_probe(self):
        core = (DVFS / 'sprd_ddr_dvfs_core.c').read_text(encoding='utf-8')
        work = core[core.index('static void dvfs_init_work(struct work_struct *work)'):]
        work = work[:work.index('\n}\n')]
        self.assertIn('smsg_ch_open(SIPC_ID_PM_SYS, SMSG_CH_PM_CTRL, msecs_to_jiffies(1000))', work)

    def test_same_source_as_the_reviewed_snapshot(self):
        # The snapshot left the main tree; tag reference/dikeckaan-snapshot keeps it
        # (upstream/dikeckaan/upstream/modules/sprd_dvfs). These are its files' hashes.
        snapshot = {
            'Makefile': '2610117e7d5e1b6248dc00f626f13971e3d6a367a732c4f7f7a1a836aaf9ffa8',
            'sprd_cp_dvfs.c': 'cd32c40fd7bc640c853665b26c623627ae67ef0bb585b8d36326fcf1dc0cce88',
            'sprd_cp_dvfs.h': 'ad26291a843530f2bf98151378ab8eb9aee842ffb8082edcddd28ef9b36f60be',
            'sprd_ddr_dvfs.h': '85154d717f186b071b4084cd69530f24e051ce7155efabe8cdcf1304b38b6b7e',
            'sprd_ddr_dvfs_core.c': 'd3fc6bbf2ec42cd28d293de0fc7401f68808eeb9705b105cd21ca278a2a4aa87',
            'sprd_ddr_dvfs_sp.c': '470cd5d68c9e592b6dc76d08f750434a250b3ba5fb7eb5201a3a450e2f91defc',
            'sprd_governor_vote.c': '44fbccc01741ed17f0667a86a60f6e96bad238ab0385a786001b31e49a2ab88d',
        }
        self.assertEqual(sorted(p.name for p in DVFS.iterdir()), sorted(snapshot))
        for name, sha in snapshot.items():
            with self.subTest(name):
                self.assertEqual(hashlib.sha256((DVFS / name).read_bytes()).hexdigest(), sha)


if __name__ == '__main__':
    unittest.main()
