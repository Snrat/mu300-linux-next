"""Compile real UMP9620 IRQ helper; no device, register or poweroff access."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


TOP = Path(__file__).resolve().parents[1]
DRIVER = Path("drivers/power/supply/sc27xx_fuel_gauge.c")
NAME = "0022-power-UMP9620-awake-battery-events.patch"
# one copy per series (build.sh applies patches/<major.minor>/): 7.3 dropped the probe's IRQ error messages
# (mainline 139c9e37448d), so the probe hunk's context differs; what the copies add is the same
SERIES = ("6.18", "7.3")
PATCHES = {series: TOP / "upstream/patches" / series / NAME for series in SERIES}


def added_lines(patch):
    return [line[1:] for line in patch.read_text().splitlines()
            if line.startswith('+') and not line.startswith('+++')]


def event_helper(source):
    start = source.index('static int ump9620_fgu_enable_events(')
    a = source.index('{', start)
    b, depth = a+1, 1
    while depth:
        depth += (source[b] == '{') - (source[b] == '}')
        b += 1
    return source[start:b]


model = r'''
#include <assert.h>
#include <errno.h>
static int ump9620_info, other_info, writes, failure, last_value;
#define SC27XX_FGU_INT_EN 0x14
#define SC27XX_FGU_LOW_OVERLOAD_INT 1
#define SC27XX_FGU_CLBCNT_DELTA_INT 4
struct sc27xx_fgu_data {void *var; int regmap,base,bat_present;};
static int regmap_update_bits(int map,int address,int mask,int value)
{ assert(map==7 && address==0x114 && mask==5); last_value=value; writes++; return failure; }
'''
tests = r'''
int main(void) {
 struct sc27xx_fgu_data data={.var=&other_info,.regmap=7,.base=0x100,.bat_present=1};
 assert(!ump9620_fgu_enable_events(&data)); assert(writes==0);
 data.var=&ump9620_info;
 assert(!ump9620_fgu_enable_events(&data)); assert(writes==1 && last_value==5);
 failure=-EIO; assert(ump9620_fgu_enable_events(&data)==-EIO); assert(writes==2);
 failure=0; data.bat_present=0; assert(!ump9620_fgu_enable_events(&data)); assert(writes==3 && last_value==0);
 data.bat_present=1; assert(!ump9620_fgu_enable_events(&data)); assert(writes==4 && last_value==5);
}
'''


class BatteryEvents(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_irq_helper(self):
        kernel = os.environ.get('MU300_TEST_KERNEL_SOURCE')
        if kernel:
            sources = {kernel: (Path(kernel) / DRIVER).read_text()}
        else:
            sources = {series: '\n'.join(added_lines(patch)) for series, patch in PATCHES.items()}
        for name, source in sources.items():
            with self.subTest(source=name), tempfile.TemporaryDirectory() as directory:
                path = Path(directory)
                (path/'events.c').write_text(model+event_helper(source)+tests)
                subprocess.run(['cc','-Wall','-Werror',str(path/'events.c'),'-o',str(path/'events')], check=True)
                subprocess.run([str(path/'events')], check=True)

    def test_one_copy_per_series_adding_the_same_lines(self):
        if os.environ.get('MU300_TEST_KERNEL_SOURCE'):
            self.skipTest('checks the repository, not a prepared kernel')
        root = TOP / 'upstream/patches'
        names = sorted(p.relative_to(root).as_posix() for p in root.rglob('0022-*.patch'))
        self.assertEqual([f'{series}/{NAME}' for series in SERIES], names)
        lines = {series: added_lines(patch) for series, patch in PATCHES.items()}
        self.assertEqual(lines['6.18'], lines['7.3'])
        for patch in PATCHES.values():
            text = patch.read_text()
            self.assertEqual(['+++ b/' + DRIVER.as_posix()], [l for l in text.splitlines() if l.startswith('+++ ')])
            self.assertFalse([l for l in text.splitlines() if l.startswith('-') and not l.startswith('---')])

    def test_patched_kernel_arms_events_at_the_right_points(self):
        kernel = os.environ.get('MU300_TEST_KERNEL_SOURCE')
        if not kernel:
            self.skipTest('prepared kernel source required')
        source = (Path(kernel) / DRIVER).read_text()
        self.assertIn('static int ump9620_fgu_enable_events(', source,
                      f'{NAME} is not applied: a new series needs its own copy in upstream/patches/<major.minor>/')
        probe = source[source.index('static int sc27xx_fgu_probe('):source.index('#ifdef CONFIG_PM_SLEEP')]
        assert probe.index('!ump9620_has_battery_policy()') < probe.index('devm_request_threaded_irq')
        assert probe.rindex('ump9620_fgu_enable_events(data)') > probe.rindex('devm_request_threaded_irq')
        resume = source[source.index('static int sc27xx_fgu_resume('):source.index('static int sc27xx_fgu_suspend(')]
        assert resume.index('return ump9620_fgu_enable_events(data)') < resume.index('ret = regmap_update_bits(')
        assert 'sc27xx_fgu_cap_to_clbcnt(data, 1)' in source
        detect = source[source.index('static irqreturn_t sc27xx_fgu_bat_detection'):source.index('static int sc27xx_fgu_calibration')]
        assert detect.index('data->bat_present = !!state') < detect.index('ump9620_fgu_enable_events(data)')
        # each point once: a hunk that drifted into the wrong function shows up as a second call
        for part in (probe, resume, detect):
            self.assertEqual(1, part.count('ump9620_fgu_enable_events(data)'))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        os.environ["MU300_TEST_KERNEL_SOURCE"] = sys.argv.pop(1)
    unittest.main()
