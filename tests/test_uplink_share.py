"""mu300.uplink-share, the one implementation of a Wi-Fi uplink shared with the LAN (MU300's wifi-client and the U30
Pro's relay): the rules, what it learns from the kernel, the decision, the LAN's IPv6 pause and resume with its record,
the station's settings and the daemon's events and deadlines (tests/uplink_share.uc: fake rtnetlink, uloop, procd and
fw4, real uci on a scratch configuration). With packets and the kernel's real events: test_wifi_client_sharing (MU300)
and platforms/ums9632/tests/test_u30pro_relay_sharing (the relay)."""
import os
import subprocess
import tempfile
import unittest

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
            'a solicitation starts a new time for IPv6': ("resolicit(env, dev); arm_grace(); }", "resolicit(env, dev); }"),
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
        }
        for what, (old, new) in mutations.items():
            with self.subTest(what):
                self.assertEqual(source.count(old), 1, what)
                r = run_fixture(source.replace(old, new))
                self.assertNotEqual(r.returncode, 0, f'{what}: the fixture still passes\n{r.stdout}')


if __name__ == '__main__':
    unittest.main()
