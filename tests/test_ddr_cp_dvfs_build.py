"""The mainline build ships the DDR and modem DVFS modules stock Android loads.

R0.1 on a U30 Air: extra-modules asked for sprd_ddr_dvfs and sprd_cp_dvfs and
modprobe found neither, because the root build compiled no DVFS module; the
DDR stayed at one frequency. dikeckaan's port of the vendor drivers
(upstream/modules/sprd_dvfs, from the dikeckaan snapshot) is now built after
the modem stack whose SIPC exports and headers it uses.
"""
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
        listed = re.search(r'^for m in (sprd_soc_thm .*?); do', loader, re.M).group(1).split()
        self.assertTrue(made <= set(listed), listed)

    def test_pm_sys_is_reached_from_a_work_item_not_probe(self):
        core = (DVFS / 'sprd_ddr_dvfs_core.c').read_text(encoding='utf-8')
        work = core[core.index('static void dvfs_init_work(struct work_struct *work)'):]
        work = work[:work.index('\n}\n')]
        self.assertIn('smsg_ch_open(SIPC_ID_PM_SYS, SMSG_CH_PM_CTRL, msecs_to_jiffies(1000))', work)

    def test_same_source_as_the_reviewed_snapshot(self):
        snapshot = TOP / 'upstream/dikeckaan/upstream/modules/sprd_dvfs'
        if not snapshot.is_dir():
            self.skipTest('dikeckaan snapshot no longer in the tree')
        for path in sorted(snapshot.iterdir()):
            self.assertEqual((DVFS / path.name).read_bytes(), path.read_bytes(), path.name)


if __name__ == '__main__':
    unittest.main()
