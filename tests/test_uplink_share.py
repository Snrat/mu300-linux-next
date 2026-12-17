"""mu300.uplink-share, the one implementation of a Wi-Fi uplink shared with the LAN (MU300's wifi-client and the U30
Pro's relay): the rules, what it learns from the kernel, the decision, the LAN's IPv6 pause and resume with its record,
the station's settings and the daemon's events and deadlines (tests/uplink_share.uc: fake rtnetlink, uloop, procd and
fw4, real uci on a scratch configuration, its shared change files in a /tmp/.uci of its own). The module's commits
against the real uci, its CLI and mu300cell-v6's publish_dns6 in an OpenWrt image (UciInTheImage). With packets and the
kernel's real events: test_wifi_client_sharing (MU300) and platforms/ums9632/tests/test_u30pro_relay_sharing (the
relay)."""
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import TOP, requires, ucode, ucode_paths

FIXTURE = TOP / 'tests/uplink_share.uc'
MODULE = TOP / 'openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc'
# uci's shared change files are /tmp/.uci, as on the device, where libuci applies them in every context: the fixture
# gets one of its own (a tmpfs in a private user and mount namespace) and never sees or changes the host's
PRIVATE_UCI = 'mkdir -p /tmp/.uci && mount -t tmpfs -o mode=0755 uplink-share /tmp/.uci && : > /tmp/.uci/.fixture && exec "$@"'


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
        return subprocess.run(['unshare', '-rm', 'sh', '-c', PRIVATE_UCI, 'uplink-share'] + ucode() + paths +
                              [str(FIXTURE), f'{d}/world'], capture_output=True, text=True, timeout=300)


@unittest.skipUnless(ucode(), 'ucode with the fs and uci modules required (MU300_TEST_UCODE)')
@requires('linux', 'unshare', why='the fixture\'s own /tmp/.uci, in a private mount namespace')
class UplinkShare(unittest.TestCase):
    def setUp(self):
        probe = subprocess.run(['unshare', '-rm', 'sh', '-c', PRIVATE_UCI, 'probe', 'true'], capture_output=True,
                               text=True, timeout=30)
        if probe.returncode:
            self.skipTest('no private user and mount namespace here: ' + probe.stderr.strip())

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
            'the user\'s own values during a pause stay': ("let marked = r.mark == MARK ? c.get('dhcp', 'lan', MARK) != null : true,",
                                                            "let marked = true,"),
            'a pair of the user\'s own stays': ("if (r['staged_' + k] != null && c.get('dhcp', 'lan', k) != r['staged_' + k]) paused = false;",
                                                 ""),
            'the pause is marked': ("    c.set('dhcp', 'lan', MARK, by);\n", ""),
            'a committed mark goes': ("if (r.mark == MARK && marked) { c.delete('dhcp', 'lan', MARK); back = true; }", ""),
            'a failed resume keeps the record': ("        if (back && !c.commit('dhcp')) {", "        if (back && !c.commit('dhcp') && false) {"),
            'other pending changes are not committed': ("return c && c.load(confdir + '/' + pkg) ? c : null;",
                                                        "return c;"),
            'the zone record comes first, on the flash': (
                "    if (!env.write(p.zone, '', true)) return false;\n    // loaded anew after the sync: its commit writes what it loaded, and no other commit should come in between\n"
                "    c = env.cursor('firewall');\n    let devices = list(c?.get('firewall', z, 'device'));\n    if (c && index(devices, dev) < 0) {\n"
                "        c.set('firewall', z, 'device', [...devices, dev]);\n        if (c.commit('firewall')) return true;",
                "    c = env.cursor('firewall');\n    let devices = list(c?.get('firewall', z, 'device'));\n    if (c && index(devices, dev) < 0) {\n"
                "        c.set('firewall', z, 'device', [...devices, dev]);\n        if (c.commit('firewall') && env.write(p.zone, '')) return true;"),
            'a failed commit leaves no zone record': ("        if (c.commit('firewall')) return true;\n    }\n    env.unlink(p.zone);",
                                                      "        if (c.commit('firewall')) return true;\n    }\n    env.write(p.zone, '');\n    return true;"),
            'a failed withdraw keeps the zone record': ("            if (!c.commit('firewall')) return false;", "            c.commit('firewall');"),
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


# The module's commits against the image's own libuci and uci CLI, with /tmp/.uci and /etc/config where the device has
# them (a disposable container): the real environment()'s cursor (the image's ucode has no rtnl module: a stand-in lets
# environment() load, the commits do not use it), the real CLI and mu300cell-v6's real publish_dns6.
IN_THE_IMAGE = r"""set -eu
fail() { echo "FAIL: $*"; echo "--- /etc/config/dhcp"; cat /etc/config/dhcp; echo "--- staged"; uci changes; exit 1; }
mkdir -p /usr/share/ucode/mu300 /etc/mu300 /tmp/.uci
cp /src/openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc /usr/share/ucode/mu300/
cp /src/openwrt/overlay/usr/libexec/mu300-uplink-share /usr/libexec/mu300-uplink-share
chmod 755 /usr/libexec/mu300-uplink-share
[ -e /usr/lib/ucode/rtnl.so ] || echo 'return { const: {}, request: () => null, listener: () => null };' > /usr/share/ucode/rtnl.uc
printf '#!/bin/sh\nexit 0\n' > /etc/init.d/odhcpd; chmod 755 /etc/init.d/odhcpd
printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n\toption dhcpv6 'server'\n" > /etc/config/dhcp
printf "config zone 'wan'\n\toption name 'wan'\n\tlist network 'wan'\n\toption input 'REJECT'\n" > /etc/config/firewall
cat > /tmp/share.uc <<'U'
import * as share from 'mu300.uplink-share';
let env = share.environment({ call: () => null }), p = share.WIFI_CLIENT;
env.log = m => null;
let r = { pause: () => share.pause(env, 'wifi-client'), resume: () => share.resume(env),
          register: () => share.register(env, p, 'wlan0', [], false), withdraw: () => share.withdraw(env, p, 'wlan0') }[ARGV[0]]();
print(r, '\n');
U
share() { ucode /tmp/share.uc "$1" >/dev/null; }
lan() { sed -n '/^config dhcp .lan./,/^$/p' /etc/config/dhcp; }
sed -n '/^LAN6_PAUSE=/,/^}/p' /src/openwrt/overlay/lib/netifd/proto/mu300cell-v6.sh > /tmp/publish.sh
logtag=test; dns6_publish=lan; peerdns=1; dns6_ready=1
. /tmp/publish.sh

# the zone entry beside another editor's staged firewall changes: committed alone, theirs staged and not doubled
uci add_list firewall.wan.device=foo; uci set firewall.wan.input=ACCEPT
fw=$(uci changes firewall)
share register
[ "$(grep -c "list device" /etc/config/firewall)" = 1 ] && grep -q "list device 'wlan0'" /etc/config/firewall || fail zone entry
grep -q "option input 'REJECT'" /etc/config/firewall || fail "another editor's input committed"
[ "$(uci changes firewall)" = "$fw" ] && [ "$(uci get firewall.wan.device)" = "wlan0 foo" ] || fail "staged firewall changes"
[ -e /etc/mu300/wifi-client-wan-zone ] || fail zone record
share withdraw
! grep -q "list device" /etc/config/firewall && [ "$(uci changes firewall)" = "$fw" ] || fail "withdrawn alone"
[ "$(uci get firewall.wan.device)" = foo ] && [ ! -e /etc/mu300/wifi-client-wan-zone ] || fail "withdrawn"
uci revert firewall

# the pause staged; the DNS list published meanwhile, alone: the pause stays staged and out of /etc/config
share pause
paused=$(uci changes dhcp)
[ "$(printf '%s\n' "$paused" | wc -l)" = 3 ] && [ "$(uci get dhcp.lan.ra)" = server ] || fail "pause staged"
dns6_extra='2001:db8::53 2001:db8::54'; publish_dns6 || fail "publish_dns6 during the pause"
[ "$(uci get dhcp.lan.dns)" = "$dns6_extra" ] || fail "the list"
lan | grep -q "list dns '2001:db8::54'" || fail "the list committed"
! lan | grep -q -e "option ra 'server'" -e ra_lifetime -e mu300_lan6_pause || fail "the pause committed with the list"
[ "$(uci changes dhcp)" = "$paused" ] || fail "the staging changed"
# another editor's pending change defers it; the resume commits nothing of theirs
uci set dhcp.lan.leasetime=1h
dns6_extra=2001:db8::55; if publish_dns6; then fail "published over another editor's change"; fi
share resume
lan | grep -q "option ra 'relay'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause -e leasetime || fail "resume"
[ "$(uci changes dhcp)" = "dhcp.lan.leasetime='1h'" ] || fail "the other change still pending"
uci revert dhcp

# the user's own choice during the pause (by hand: the staging unseen) stays
share pause
sed -i "s/option ra 'relay'/option ra 'server'/" /etc/config/dhcp
share resume
lan | grep -q "option ra 'server'" && [ -z "$(uci changes dhcp)" ] || fail "the user's ra=server"
sed -i "s/option ra 'server'/option ra 'relay'/" /etc/config/dhcp
# the pause committed by uci commit, or from a change directory of its own (uci -t): undone
mkdir -p /tmp/elsewhere
for how in "uci commit dhcp" "uci -t /tmp/elsewhere commit dhcp"; do
    share pause
    $how
    lan | grep -q mu300_lan6_pause || fail "$how: not committed"
    share resume
    lan | grep -q "option ra 'relay'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause || fail "$how: not undone"
    [ -z "$(uci changes dhcp)" ] || fail "$how: still staged"
done
echo PASS
"""


@unittest.skipUnless(os.environ.get('MU300_TEST_RUNTIME_IMAGE') and shutil.which('docker'),
                     'MU300_TEST_RUNTIME_IMAGE (an OpenWrt image) and docker needed: the real uci in its own container')
class UciInTheImage(unittest.TestCase):
    def test_commits_of_its_own_leave_every_staged_change_staged(self):
        r = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--network=none', '--platform', 'linux/arm64',
                            '-v', f'{TOP}:/src:ro', os.environ['MU300_TEST_RUNTIME_IMAGE'], 'sh', '-c', IN_THE_IMAGE],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('PASS', r.stdout)


if __name__ == '__main__':
    unittest.main()
