"""Reload sipa_eth: the production probe/remove/init/exit through bind, unbind, rmmod and insmod.

Each rule is also removed again on its own (the earlier code where it had one) to show that the fixture catches it.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from helpers import requires

TOP = Path(__file__).resolve().parents[1]
BASE = Path(os.environ.get('SIPA_TEST_SOURCE', TOP / 'upstream/modules/sprd_modem/sipa_v3'))
FIXTURE = TOP / 'tests/fixtures/sipa_eth_reload.c'

SCENARIOS = {
    'insmod and rmmod, repeatedly': 0,
    'unbind and bind with the module loaded': 1,
    'interface renamed while bound': 2,
    'attribute group cannot be created': 3,
    'earlier probe failures': 4,
    'insmod after the rmmod of an older build': 5,
    'platform_driver_register fails': 6,
}

# (rule, production text, the text without the rule, scenario, report)
MUTATIONS = (
    ('reparse the DT on every probe', 'if (pdev->dev.of_node) {', 'if (pdev->dev.of_node && !pdata) {',
     0, 'heap-use-after-free'),
    ('remove() removes the attributes',
     '\tsysfs_remove_group(&pdev->dev.kobj, &sipa_eth_attribute_group);\n\tunregister_netdev(sipa_eth->netdev);',
     '\tunregister_netdev(sipa_eth->netdev);', 1, 'sysfs attributes removed'),
    ('probe clears attributes an older build left',
     '\tsysfs_remove_group(&pdev->dev.kobj, &sipa_eth_attribute_group);\n\tret = sysfs_create_group(',
     '\tret = sysfs_create_group(', 5, 'probe succeeds'),
    ('a failed attribute group unregisters the netdev',
     '\t\tplatform_set_drvdata(pdev, NULL);\n\t\tunregister_netdev(netdev);\n\t\tfree_netdev(netdev);\n',
     '', 3, 'netdev unregistered and freed'),
    ('a failed attribute group unregisters before free_netdev',
     '\t\tplatform_set_drvdata(pdev, NULL);\n\t\tunregister_netdev(netdev);\n',
     '', 3, 'unregister before free_netdev'),
    ('remove() removes the per-device debugfs directory', '\tsipa_eth_debugfs_rmnod(sipa_eth);\n', '',
     1, 'per-device debugfs directory removed'),
    ('the directory is found by its probe-time name',
     'debugfs_lookup_and_remove(sipa_eth->pdata->name, root)',
     'debugfs_lookup_and_remove(sipa_eth->netdev->name, root)', 2, 'per-device debugfs directory removed'),
    ('insmod removes the root an older build left', '\tdebugfs_lookup_and_remove(SIPA_ETH_IFACE_PREF, NULL);\n', '',
     5, 'debugfs stats of this binding'),
    ('rmmod removes the root',
     '\tplatform_driver_unregister(&sipa_eth_driver);\n\tsipa_eth_debugfs_exit();\n',
     '\tplatform_driver_unregister(&sipa_eth_driver);\n', 0, 'debugfs empty after rmmod'),
    ('a failed insmod removes the root', '\tif (ret)\n\t\tsipa_eth_debugfs_exit();\n', '',
     6, 'debugfs empty after rmmod'),
    ('an open stats file pins the module', '\t.owner = THIS_MODULE,\n\t.open = sipa_eth_debug_open,',
     '\t.open = sipa_eth_debug_open,', 0, 'debugfs fops owner'),
)


def production(text):
    """The debugfs declarations, then everything from the sysfs attributes to module_init()."""
    start = text.index('#ifdef CONFIG_DEBUG_FS\nstatic struct dentry *root;')
    declarations = text[start:text.index('#endif', start) + len('#endif')]
    return declarations + '\n' + text[text.index('static ssize_t gro_enable_show('):text.index('\nmodule_init(')]


@requires('linux', why='the kernel driver code builds against glibc headers')
class Reload(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cc = shutil.which('cc')
        if not cls.cc:
            raise unittest.SkipTest('requires a host C compiler')
        cls.temp = tempfile.TemporaryDirectory(prefix='sipa-reload-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.code = production((BASE / 'sipa_eth.c').read_text())
        cls.exe = cls.build(cls.code, 'reload')

    @classmethod
    def build(cls, code, name, *flags):
        source = Path(cls.temp.name) / (name + '.c')
        source.write_text(FIXTURE.read_text().replace('/* PRODUCTION_FUNCTIONS */', code))
        result = subprocess.run([cls.cc, '-std=gnu11', '-O1', '-g', '-Wall', '-Werror', *flags,
                                 '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                                 str(source), '-o', str(source.with_suffix(''))], capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stderr)
        return source.with_suffix('')

    @staticmethod
    def run_scenario(exe, scenario):
        return subprocess.run([str(exe), str(scenario)], capture_output=True, text=True, timeout=30)

    def test_reload_scenarios(self):
        for name, scenario in SCENARIOS.items():
            with self.subTest(name):
                result = self.run_scenario(self.exe, scenario)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_each_rule_is_needed(self):
        for index, (rule, present, absent, scenario, report) in enumerate(MUTATIONS):
            with self.subTest(rule):
                self.assertEqual(self.code.count(present), 1, present)
                # Without its only call, a helper is left unused.
                exe = self.build(self.code.replace(present, absent), f'without-{index}', '-Wno-unused-function')
                result = self.run_scenario(exe, scenario)
                self.assertNotEqual(result.returncode, 0, 'not detected: ' + rule)
                self.assertIn(report, result.stderr)


if __name__ == '__main__':
    unittest.main()
