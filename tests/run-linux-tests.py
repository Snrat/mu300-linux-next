"""Run the firmware suite with root ownership in fixtures that require it."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


TESTS = Path(__file__).resolve().parent
FILESYSTEM_MODULES = {'test_bluetooth_delivery', 'test_buttons_delivery', 'test_data_events', 'test_modemd',
                      'test_nfc_delivery', 'test_sms_broker', 'test_sms_events'}
FILESYSTEM_CASE = 'test_boot_backport.StartupDelivery.test_actual_diff_updates_startup_scripts_and_preserves_disabled_wifi'


def cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from cases(test)
        else:
            yield test


def main():
    os.chdir(TESTS.parent)
    regular = unittest.TestSuite()
    filesystem = []
    for test in cases(unittest.defaultTestLoader.discover(str(TESTS))):
        ident = test.id()
        if ident.partition('.')[0] in FILESYSTEM_MODULES or ident == FILESYSTEM_CASE:
            filesystem.append(ident)
        else:
            regular.addTest(test)
    success = unittest.TextTestRunner(verbosity=2).run(regular).wasSuccessful()
    # Run the privileged filesystem fixtures even if an ordinary test failed.
    env = os.environ.copy()
    env['PYTHONPATH'] = os.pathsep.join(filter(None, (str(TESTS), env.get('PYTHONPATH'))))
    transactions = subprocess.run(
        ['sh', str(TESTS/'run-openwrt-fixtures.sh'), sys.executable,
         '-m', 'unittest', '-v', *filesystem],
        cwd=TESTS.parent, env=env,
    )
    return int(not success or transactions.returncode != 0)


if __name__ == '__main__':
    sys.exit(main())
