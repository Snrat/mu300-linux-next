"""ZTE's expired mode on the U30 Air (upstream/port/drivers/power/supply/charger_policy_service.c, from
dikeckaan/mu300-linux#446) and Fusion's host_policy hand-over to charge.uc.

The driver's own policy_get/policy_set/policy_charging/policy_step are cut out of the source and compiled with a host C
compiler against stand-ins for the power-supply calls, so the state machine that runs on the device is the one tested:
after the time on the charger the battery is kept between the window's middle and its minimum, unplugging or the cold
ends it, and with host_policy the mode rests without one write to the charger. Then the source-level contract: the
registration, the config, the compatible and the parameter's lock.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
DRIVER = TOP / 'upstream/port/drivers/power/supply/charger_policy_service.c'
CC = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')

STUBS = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdbool.h>
typedef long long time64_t;
typedef unsigned int u32;
struct device { int unused; };
struct mutex { int unused; };
struct notifier_block { int unused; };
struct delayed_work { int unused; };
struct thermal_cooling_device;
enum power_supply_property { POWER_SUPPLY_PROP_ONLINE, POWER_SUPPLY_PROP_CAPACITY, POWER_SUPPLY_PROP_TEMP,
                             POWER_SUPPLY_PROP_CHARGE_TYPE, POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT,
                             POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT_MAX };
enum { POWER_SUPPLY_CHARGE_TYPE_NONE = 1, POWER_SUPPLY_CHARGE_TYPE_FAST = 3 };
union power_supply_propval { int intval; };
struct power_supply { const char *name; };
#define READ_ONCE(x) (x)
#define fallthrough __attribute__((fallthrough))
#define dev_info(dev, ...) ((void)0)
#define dev_warn_ratelimited(dev, ...) ((void)0)
#define module_param(name, type, perm)
#define MODULE_PARM_DESC(name, text)
#define ENODEV 19
static int sim_limit = 3000000, sim_temperature_limit = 360000;
static int sim_online = 1, sim_cap = 50, sim_temp = 250, sim_type = POWER_SUPPLY_CHARGE_TYPE_FAST, writes;
static time64_t sim_now;
static struct power_supply charger = { "bq256xx-charger" }, battery = { "sc27xx-fgu" };
static struct power_supply *power_supply_get_by_name(const char *name)
{
	return !strcmp(name, charger.name) ? &charger : !strcmp(name, battery.name) ? &battery : NULL;
}
static void power_supply_put(struct power_supply *psy) { (void)psy; }
static int power_supply_get_property(struct power_supply *psy, enum power_supply_property psp,
				     union power_supply_propval *v)
{
	v->intval = psp == POWER_SUPPLY_PROP_ONLINE ? sim_online : psp == POWER_SUPPLY_PROP_CAPACITY ? sim_cap :
		    psp == POWER_SUPPLY_PROP_TEMP ? sim_temp : psp == POWER_SUPPLY_PROP_CHARGE_TYPE ? sim_type :
		    psp == POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT_MAX ? sim_limit :
		    psp == POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT ? (sim_limit < sim_temperature_limit ? sim_limit : sim_temperature_limit) : 0;
	return v->intval;   /* like bq256xx: the value, not 0 */
}
static int power_supply_set_property(struct power_supply *psy, enum power_supply_property psp,
				     const union power_supply_propval *v)
{
	if (psp == POWER_SUPPLY_PROP_CHARGE_TYPE) { sim_type = v->intval; writes++; }
	if (psp == POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT) sim_limit = v->intval;
	return 0;
}
static time64_t ktime_get_boottime_seconds(void) { return sim_now; }
'''

MAIN = r'''
static const char *type_name(void) { return sim_type == POWER_SUPPLY_CHARGE_TYPE_NONE ? "N/A" : "Fast"; }
static void show(const char *what, struct charger_policy *p)
{
	printf("%s: %s %s writes=%d\n", what, policy_state_names[p->state], type_name(), writes);
}
int main(void)
{
	struct charger_policy p = { 0 };
	p.expired_mode = true; p.low_temp = true; p.timeout_s = 57600; p.cap_min = 70; p.cap_max = 90;
	/* boot time 100 s: the driver's 0 means unplugged */
	sim_cap = 60; sim_now = 100;
	policy_step(&p); show("plugged in", &p);
	sim_now = 100 + 57599; policy_step(&p); show("15:59:59 later", &p);
	sim_now = 100 + 57600; policy_step(&p); show("16 hours", &p);
	sim_cap = 80; policy_step(&p); show("at 80", &p);
	sim_cap = 75; sim_now += 30; policy_step(&p); show("down to 75", &p);
	sim_cap = 70; policy_step(&p); show("down to 70", &p);
	sim_cap = 80; policy_step(&p); show("80 again", &p);
	host_policy = true; policy_step(&p); show("host takes it", &p);
	sim_type = POWER_SUPPLY_CHARGE_TYPE_FAST; sim_cap = 95; policy_step(&p); show("host charges to 95", &p);
	host_policy = false; policy_step(&p); show("host hands it back", &p);
	sim_online = 0; policy_step(&p); show("unplugged", &p);
	sim_online = 1; sim_now += 100; policy_step(&p); show("plugged in again", &p);
	sim_now += 57600; sim_cap = 85; sim_temp = 150; policy_step(&p); show("cold", &p);
	sim_temp = 250; policy_step(&p); show("warm again", &p);
	return 0;
}
'''

EXPECTED = '''plugged in: idle Fast writes=0
15:59:59 later: idle Fast writes=0
16 hours: charging Fast writes=0
at 80: holding N/A writes=1
down to 75: holding N/A writes=1
down to 70: charging Fast writes=2
80 again: holding N/A writes=3
host takes it: idle N/A writes=3
host charges to 95: idle Fast writes=3
host hands it back: holding N/A writes=4
unplugged: idle Fast writes=5
plugged in again: idle Fast writes=5
cold: idle Fast writes=5
warm again: holding N/A writes=6
'''

# the cooling device: the charger's current is lower than its limit while the battery is cold (patch 0044)
COOLING = r'''
struct thermal_cooling_device { void *devdata; };
#define EINVAL 22
static void mutex_lock(struct mutex *m) { (void)m; }
static void mutex_unlock(struct mutex *m) { (void)m; }
'''
COOLING_MAIN = r'''
int main(void)
{
	struct charger_policy p = { 0 };
	struct thermal_cooling_device cdev = { &p };
	for (int state = 1; state <= 3; state++) {
		int ret = batt_cool_set_cur(&cdev, state);
		printf("%d %d", ret, sim_limit);
		ret = batt_cool_set_cur(&cdev, 0);
		printf(" %d %d\n", ret, sim_limit);
	}
	return 0;
}
'''


def between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


class StateMachine(unittest.TestCase):
    @unittest.skipUnless(CC, 'needs a host C compiler')
    def test_expired_mode_and_host_policy(self):
        source = DRIVER.read_text(encoding='utf-8')
        parts = [between(source, '#define POLICY_CHARGER', 'static struct charger_policy *policy;'),
                 between(source, 'static int timeout_seconds = -1;', 'static int policy_get('),
                 between(source, 'static int policy_get(', 'static void policy_work(')]
        self.assertEqual(self.run_c(STUBS + '\n'.join(parts) + MAIN), EXPECTED)

    @unittest.skipUnless(CC, 'needs a host C compiler')
    def test_cooling_goes_back_to_the_chargers_limit(self):
        """three quarters, a half and a quarter of the charger's limit, and the limit again; not of the current that the
        battery's temperature allows at that moment, which would stay for good"""
        source = DRIVER.read_text(encoding='utf-8')
        parts = [between(source, '#define POLICY_CHARGER', 'static struct charger_policy *policy;'),
                 between(source, 'static int policy_get(', 'static bool policy_psy_there('),
                 between(source, 'static int batt_cool_set_cur(', 'static const struct thermal_cooling_device_ops')]
        self.assertEqual(self.run_c(STUBS + COOLING + '\n'.join(parts) + COOLING_MAIN),
                         '0 2250000 0 3000000\n0 1500000 0 3000000\n0 750000 0 3000000\n')

    def run_c(self, code):
        with tempfile.TemporaryDirectory(prefix='charger-policy-') as d:
            c, exe = Path(d) / 'policy.c', Path(d) / 'policy'
            c.write_text(code)
            build = subprocess.run([CC, '-std=gnu11', '-Wall', '-Werror', '-Wno-unused-function',
                                    '-Wno-unused-const-variable', '-o', str(exe), str(c)],
                                   capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        return run.stdout


class Source(unittest.TestCase):
    def setUp(self):
        self.text = DRIVER.read_text(encoding='utf-8')

    def test_binds_to_the_policy_node_only(self):
        self.assertIn('{ .compatible = "zte,charger-policy-service" },', self.text)
        self.assertIn('return dev_err_probe(dev, -EPROBE_DEFER, "the charger and the fuel gauge\\n");', self.text)

    def test_host_policy_is_a_writable_parameter_that_steps_under_the_lock(self):
        self.assertIn('module_param_cb(host_policy, &param_host_policy_ops, &host_policy, 0644);', self.text)
        setter = between(self.text, 'static int param_host_policy_set(', 'static const struct kernel_param_ops param_host_policy_ops')
        self.assertLess(setter.index('mutex_lock(&p->lock);'), setter.index('policy_step(p);'))
        self.assertLess(setter.index('policy_step(p);'), setter.index('mutex_unlock(&p->lock);'))
        step = between(self.text, 'static void policy_step(', 'static void policy_work(')
        rest = step[step.index('if (READ_ONCE(host_policy)) {'):step.index('return;', step.index('if (READ_ONCE(host_policy)) {'))]
        self.assertNotIn('policy_charging', rest)   # resting writes nothing to the charger

    def test_registered_and_built_in(self):
        install = (TOP / 'upstream/port/install.py').read_text(encoding='utf-8')
        self.assertIn("'obj-$(CONFIG_CHARGER_POLICY_SERVICE) += charger_policy_service.o\\n'", install)
        self.assertIn('config CHARGER_POLICY_SERVICE\\n', install)
        config = (TOP / 'upstream/mu300-mainline.config').read_text(encoding='utf-8')
        self.assertRegex(config, re.compile(r'^CONFIG_CHARGER_POLICY_SERVICE=y$', re.M))

    def test_charge_uc_hands_the_charger_over(self):
        charge = (TOP / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/charge.uc').read_text(encoding='utf-8')
        self.assertIn("'/sys/module/charger_policy_service/parameters/host_policy'", charge)
        apply = between(charge, 'function apply(c) {', '\n}\n')
        # taking it before our first write, handing it back after our last one
        self.assertLess(apply.index('if (owned) host_policy(true);'), apply.index('fs.writefile(CHG'))
        self.assertGreater(apply.rindex('if (!owned) host_policy(false);'), apply.index('fs.writefile(CHG'))


if __name__ == '__main__':
    unittest.main()
