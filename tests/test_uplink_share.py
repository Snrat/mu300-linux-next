"""mu300.uplink-share, the one implementation of a Wi-Fi uplink shared with the LAN (MU300's wifi-client and the U30
Pro's relay): the rules, what it learns from the kernel, the decision, the LAN's IPv6 pause and resume with its record,
the station's settings and the daemon's events and deadlines (tests/uplink_share.uc: fake rtnetlink, uloop, procd and
fw4, real uci on a scratch configuration). With packets and the kernel's real events: test_wifi_client_sharing (MU300)
and platforms/ums9632/tests/test_u30pro_relay_sharing (the relay). The environment's own kernel side (the IPv4 uplink's
lookup, a sysctl write the kernel refuses) in a network namespace: RealEnvironment."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOP, ucode, ucode_paths

FIXTURE = TOP / 'tests/uplink_share.uc'
MODULE = TOP / 'openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc'


def run_fixture(module_text=None):
    """The fixture, against the shipped module or MODULE_TEXT (a mutated copy, found first)."""
    with tempfile.TemporaryDirectory(prefix='uplink-share-') as d:
        paths = ucode_paths()
        if module_text is not None:
            os.makedirs(f'{d}/modules/mu300')
            with open(f'{d}/modules/mu300/uplink-share.uc', 'w', encoding='utf-8', newline='') as f:
                f.write(module_text)
            paths = ['-L', f'{d}/modules/*.uc'] + paths
        os.makedirs(f'{d}/world')
        return subprocess.run(ucode() + paths + [str(FIXTURE), f'{d}/world'], capture_output=True, text=True,
                              timeout=300)


@unittest.skipUnless(ucode(), 'ucode with the fs and uci modules required (MU300_TEST_UCODE)')
class UplinkShare(unittest.TestCase):
    def test_rules_kernel_decision_pause_station_and_daemon(self):
        r = run_fixture()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('uplink-share:', r.stdout)

    def test_the_fixture_catches_broken_key_lines(self):
        """Each of these lines carries a decision of the review; the fixture fails without it."""
        source = MODULE.read_text(encoding='utf-8')
        mutations = {
            'the daemon solicits an RA when it starts': ("want_resolicit: !!p.station", "want_resolicit: false"),
            'a link back solicits an RA': ("st.usr1 = env.signal('USR1', function() { st.want_resolicit = true;",
                                           "st.usr1 = env.signal('USR1', function() { st.want_resolicit = false;"),
            'a solicitation starts a new time for IPv6': ("st.want_resolicit = false; resolicit(env, dev); arm_grace();",
                                                          "st.want_resolicit = false; resolicit(env, dev);"),
            'a new IPv4 address starts a new time': ("if (s.up4 && st.up4 === false) arm_grace();", ""),
            'a solicitation for the route\'s metric starts a new time': ("if (solicited) { arm_grace(); if (d.lan == 'pause') d.lan = 'resume'; }",
                                                                          "if (solicited && d.lan == 'pause') { arm_grace(); d.lan = 'resume'; }"),
            'an earlier time is cancelled': ("function arm_grace() {\n        end_grace();", "function arm_grace() {"),
            'no pause within the time': ("!s.grace ? 'pause'", "true ? 'pause'"),
            'IPv6 follows the IPv4 choice': ("s.wins4 = s.up4 && env.route4() == dev;", "s.wins4 = s.up4;"),
            'prefixes from addresses too': ("if (a.family == INET) { s.up4 = true; push(s.nets4, n); continue; }\n        push(s.nets6, n);",
                                            "if (a.family == INET) { s.up4 = true; push(s.nets4, n); continue; }"),
            'a tentative address is not usable': ("if (!((a.flags ?? 0) & (TENTATIVE | DADFAILED))) s.addr6 = true;",
                                                  "s.addr6 = true;"),
            'usable IPv6 needs a default route': ("s.usable6 = s.addr6 && s.default6 != null;", "s.usable6 = s.addr6;"),
            'a burst is coalesced': ("if (st.settle) { let t = st.settle; st.settle = null; t.cancel(); }", ""),
            'the lock is taken without waiting': ("if (!lock) return schedule(RETRY);", "if (!lock) lock = { close: () => null };"),
            'hybrid is paused as a server': ("let staged_ra = ra == 'server' ? null : 'server';",
                                             "let staged_ra = ra == 'relay' ? 'server' : null;"),
            'the user\'s change during a pause stays': ("if (staged == null || now != staged || now == r[k]) continue;",
                                                         "if (staged == null || now == r[k]) continue;"),
            'other pending changes are not committed': ("let own = env.cursor(true), back = 0;",
                                                        "let own = env.cursor(), back = 0;"),
            'a bad record deletes nothing': ("return type(r) == 'object' && r.ra in ['relay', 'server', 'hybrid'] ? r : null;",
                                             "return type(r) == 'object' ? r : null;"),
            'the station takes RIOs up to /64': ("env.sysctl(dev, 'accept_ra_rt_info_max_plen', '64');", ""),
            'leaving removes what the network gave': ("    for (let k in STATION) if (was?.[k] != null) env.sysctl(dev, k, was[k]);\n    resolicit(env, dev);",
                                                      "    for (let k in STATION) if (was?.[k] != null) env.sysctl(dev, k, was[k]);"),
            'the station\'s route behind mobile data\'s': ("let want = ahead ? station_metric(env, p) : '' + BEHIND6;",
                                                           "let want = station_metric(env, p);"),
            'MLD is let in': ("icmp_type: ['130', '131', '132', '143'], target: 'ACCEPT' }", "icmp_type: ['130'], target: 'ACCEPT' }"),
            'the LAN\'s IPv6 needs its prefix': ("length(s.nets6) && s.lan6)", "length(s.nets6))"),
            'the LAN\'s prefix is an event': (" || (m.family == INET6 && lan_route(m, lan_dev(), true))", ""),
            'a client\'s host route is no prefix': ("!!lan_net(r.dst, own) &&\n           !match(r.dst, /\\/128$/);",
                                                   "!!lan_net(r.dst, own);"),
            'a server LAN\'s own prefixes count': ("own ? /^([23]|f[cd])/ : /^[23]/", "/^[23]/"),
            'paused, the LAN\'s mode is the record\'s': (
                "(env.exists(RECORD) ? record(env)?.ra : env.cursor().get('dhcp', 'lan', 'ra'))",
                "env.cursor().get('dhcp', 'lan', 'ra')"),
            'the LAN\'s prefix has time to come back': ("s.lan6 = lan6 || st.lan_grace != null;", "s.lan6 = lan6;"),
            'the prefix back ends its time': ("if (lan6) lan_grace(false); else", "if (lan6) {} else"),
            'a pause logs what the uplink lacks': ("else if (pause(env, p.name)) env.log(sprintf('%s %s', p.name, lacking(s)));",
                                                   "else pause(env, p.name);"),
            'the LAN\'s missing prefix is the reason given': (
                "        if (!s.lan6) return 'has IPv6, but the LAN has no IPv6 prefix to send through it';\n", ""),
            'a default route only from its own prefix is not usable': (
                "if (r.src && !match(r.src, /\\/0$/)) s.sourced6 = true;\n            else if (s.default6 == null)",
                "if (s.default6 == null)"),
            'routes wider than a /16 are not denied': (" && +split(n, '/')[1] >= SITE6", ""),
            'a site\'s routes wider than a /48 are denied': ("export const SITE6 = 16;", "export const SITE6 = 48;"),
            'the station takes no RIO wider than a /16': ("    env.sysctl(dev, 'accept_ra_rt_info_min_plen', '' + SITE6);\n", ""),
            'the station starts behind mobile data\'s': ("if (!env.sysctl(dev, 'ra_defrtr_metric', '' + BEHIND6)) return",
                                                         "if (!env.sysctl(dev, 'ra_defrtr_metric', station_metric(env, p))) return"),
            'the metric within what the kernel takes': ("return '' + (m < 1 ? 1 : m > 1023 ? 1023 : m);", "return '' + m;"),
            'one solicitation for each change of the metric': ("|| st.solicited6) return false;", ") return false;"),
            'a refused metric solicits nothing': ("!env.sysctl(dev, 'ra_defrtr_metric', want)) return false;",
                                                  "!env.sysctl(dev, 'ra_defrtr_metric', want)) {}"),
            'the link back waits for its IPv4': ("if (st.want_resolicit && s.up4) {", "if (st.want_resolicit) {"),
            'no rules from the view before a solicitation': ("if (!solicited &&\n", "if (true &&\n"),
        }
        for what, (old, new) in mutations.items():
            with self.subTest(what):
                self.assertEqual(source.count(old), 1, what)
                r = run_fixture(source.replace(old, new))
                self.assertNotEqual(r.returncode, 0, f'{what}: the fixture still passes\n{r.stdout}')


# the device's ucode and its rtnl module (the image's ucode has none), under the host's qemu-user, as for
# test_wifi_client_sharing
DEVICE_ROOT = os.environ.get('MU300_DEVICE_ROOT')
DEVICE_UCODE = bool(DEVICE_ROOT) and Path(DEVICE_ROOT, 'usr/lib/ucode/rtnl.so').exists() and \
    Path('/proc/sys/fs/binfmt_misc/qemu-aarch64').exists()
# the kernel side, in a network namespace: the Wi-Fi (metric 50) and the bearer (100), mobile data's resolver at PUBLIC4
# as mu300cell routes it now (table 530, for the device's own traffic) and as it did (the main table)
NETNS = r'''set -e
ip link set lo up
ip link add sipa type dummy; ip link set sipa up; ip addr add 192.0.2.2/24 dev sipa
ip link add wifi type dummy; ip link set wifi up; ip addr add 198.51.100.61/24 dev wifi
ip route add default via 198.51.100.1 dev wifi metric 50
ip route add default dev sipa metric 100
ip rule add iif lo lookup main suppress_prefixlength 0 pref 30052
ip rule add iif lo lookup 530 pref 30053
ip route add 1.0.0.1/32 dev sipa table 530
echo "lookup $(ip -4 route get 1.0.0.1 | head -n 1)"
run() { QEMU_LD_PREFIX="$ROOT" "$ROOT/usr/bin/ucode" -L "$MODULES/*.uc" -L "$ROOT/usr/lib/ucode/*.so" \
    -L "$ROOT/usr/share/ucode/*.uc" "$PROGRAM" "$@"; }
run resolver-table
ip route del 1.0.0.1/32 dev sipa table 530
ip route add 1.0.0.1/32 dev sipa metric 100
run resolver-main
ip route del 1.0.0.1/32 dev sipa metric 100
ip route del default via 198.51.100.1 dev wifi metric 50
ip route add default via 198.51.100.1 dev wifi metric 150
run mobile-data-preferred
ip link add wl0 type dummy
run sysctl
'''
PROGRAM = r'''import * as share from 'mu300.uplink-share';
let env = share.environment(null), what = ARGV[0];
if (what == 'sysctl') {
    let wrote0 = env.sysctl('wl0', 'ra_defrtr_metric', '0'), after0 = env.sysctl('wl0', 'ra_defrtr_metric');
    let wrote7 = env.sysctl('wl0', 'ra_defrtr_metric', '7'), after7 = env.sysctl('wl0', 'ra_defrtr_metric');
    print(sprintf('sysctl 0=%J (%s) 7=%J (%s)\n', wrote0, after0, wrote7, after7));
} else
    print(sprintf('%s %s\n', what, env.route4()));
'''


@unittest.skipUnless(DEVICE_UCODE and shutil.which('unshare') and shutil.which('ip') and hasattr(os, 'geteuid') and
                     os.geteuid() == 0, 'root, unshare, ip and MU300_DEVICE_ROOT (the device\'s ucode with rtnl) needed')
class RealEnvironment(unittest.TestCase):
    def run_netns(self, module_text=None):
        with tempfile.TemporaryDirectory(prefix='uplink-share-netns-') as d:
            modules = str(MODULE.parents[1])
            if module_text is not None:
                os.makedirs(f'{d}/modules/mu300')
                Path(f'{d}/modules/mu300/uplink-share.uc').write_text(module_text, encoding='utf-8')
                modules = f'{d}/modules'
            Path(f'{d}/program.uc').write_text(PROGRAM, encoding='utf-8')
            env = {**os.environ, 'ROOT': DEVICE_ROOT, 'MODULES': modules, 'PROGRAM': f'{d}/program.uc'}
            return subprocess.run(['unshare', '-n', 'sh', '-c', NETNS], capture_output=True, text=True, env=env,
                                  timeout=120)

    def test_the_ipv4_uplink_and_a_refused_sysctl(self):
        r = self.run_netns()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.splitlines()
        # the device's own lookup for PUBLIC4 goes to the bearer, as the resolver's route says - the IPv4 default is
        # still the Wi-Fi's
        self.assertIn('dev sipa', lines[0])
        self.assertEqual(lines[1:], ['resolver-table wifi', 'resolver-main wifi', 'mobile-data-preferred sipa',
                                     'sysctl 0=false (1024) 7=true (7)'], r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
