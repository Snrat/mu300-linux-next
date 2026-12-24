"""mu300.uplink-share, the one implementation of a Wi-Fi uplink shared with the LAN (MU300's wifi-client and the U30
Pro's relay): the rules, what it learns from the kernel, the decision, the LAN's IPv6 pause and resume with its record,
the station's settings and the daemon's events and deadlines (tests/uplink_share.uc: fake rtnetlink, uloop, procd and
fw4, real uci on a scratch configuration, its shared change files in a /tmp/.uci of its own). The module's commits
against the real uci, its CLI and mu300cell-v6's publish_dns6 in an OpenWrt image (UciInTheImage). The environment's
own kernel side (the IPv4 uplink's lookup, a sysctl write the kernel refuses) in a network namespace: RealEnvironment.
With packets and the kernel's real events: test_wifi_client_sharing (MU300) and
platforms/ums9632/tests/test_u30pro_relay_sharing (the relay)."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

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
        """Each of these lines carries a decision of the review; the fixture fails without it (a mutation: one change,
        or several made together)."""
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
            'a change in uci\'s files counts at the check': ("let changed = env.stamp() != st.stamp,", "let changed = false,"),
            'and once more, after fw4\'s reload': ("            st.again = changed;\n", "            st.again = false;\n"),
            'another uplink for the IPv4 lookup counts': ("moved = st.up4 && (env.route4() == dev) != st.wins4;", "moved = false;"),
            'refused rules are tried again': ("                    st.undone = true;\n                    if (d.share6)", "                    if (d.share6)"),
            'a resume left undone is tried again': (": env.exists(RECORD))\n                st.undone = true;", ": false)\n                st.undone = true;"),
            'no check decides without a cause': ("if (!changed && !moved && !st.undone && !st.again) return check();", ""),
            'the lock is taken without waiting': ("if (!lock) return schedule(RETRY);", "if (!lock) lock = { close: () => null };"),
            'hybrid is paused as a server': ("let staged_ra = ra == 'server' && now == 'server' ? null : 'server';",
                                             "let staged_ra = ra == 'relay' ? 'server' : null;"),
            'a server staged wherever odhcpd would not serve one': ("ra == 'server' && now == 'server' ? null", "ra == 'server' ? null"),
            'the user\'s own values during a pause stay': ("let marked = r.mark == MARK ? c.get('dhcp', 'lan', MARK) != null : true,",
                                                            "let marked = true,"),
            'a pair of the user\'s own stays': ("if (r['staged_' + k] != null && c.get('dhcp', 'lan', k) != r['staged_' + k]) pair = false;",
                                                 ""),
            'the pause\'s lifetime goes beside the user\'s ra': ("now == staged && (k != 'ra' || pair) ? r[k] : now;",
                                                                  "now == staged && pair ? r[k] : now;"),
            'the pause is marked': ("    c.set('dhcp', 'lan', MARK, by);\n", ""),
            'a committed mark goes': ("if (r.mark == MARK && c.get('dhcp', 'lan', MARK) != null) { c.delete('dhcp', 'lan', MARK); back = true; }",
                                      ""),
            'dhcp.lan\'s own: the record\'s only where its staged value is committed': (
                "marked && staged != null && now == staged &&", "marked && staged != null &&"),
            'dhcp.lan\'s own: what is committed otherwise': ("? r[k] : now;", "? r[k] : r[k];"),
            'the resume gives dhcp.lan\'s own back': ("        if (o[k] == c.get('dhcp', 'lan', k)) continue;\n",
                                                     "        continue;\n"),
            'held: every staged value in effect': ("?? 'server') &&\n           c.get('dhcp', 'lan', 'ra_lifetime') == r.staged_ra_lifetime;",
                                                   "?? 'server') ||\n           c.get('dhcp', 'lan', 'ra_lifetime') == r.staged_ra_lifetime;"),
            'held: the staged ra in effect': ("c.get('dhcp', 'lan', 'ra') == (r.staged_ra ?? 'server') &&", ""),
            'held: a server LAN\'s pause needs its server in effect': (
                "c.get('dhcp', 'lan', 'ra') == (r.staged_ra ?? 'server')",
                "(r.staged_ra == null || c.get('dhcp', 'lan', 'ra') == r.staged_ra)"),
            'held: the staged lifetime in effect': (" &&\n           c.get('dhcp', 'lan', 'ra_lifetime') == r.staged_ra_lifetime;", ";"),
            'no new pause while one holds': ("o = was && !held(env) ? own(env, was) : null;", "o = was ? own(env, was) : null;"),
            'a pause made anew from dhcp.lan\'s own': ("    if (o) { ra = o.ra; lifetime = o.ra_lifetime; }\n", ""),
            'a server staged over a LAN whose own ra is none': (
                "let staged_ra = ra == 'server' && now == 'server' ? null : 'server';",
                "let staged_ra = now == 'server' ? null : 'server';"),
            'a value someone else staged is theirs': ("            push(l[x[2]], x[0] == 'set' ? x[3] : null);\n", ""),
            'a delete someone else staged is theirs': ("x[0] in ['set', 'remove']", "x[0] == 'set'"),
            'only dhcp.lan\'s changes': ("if (x[1] == 'lan' && x[2] in ['ra', 'ra_lifetime']", "if (x[2] in ['ra', 'ra_lifetime']"),
            'their last change after the pause\'s': ("t[k] = l[k][-1];", "t[k] = l[k][kept ? length(seen) : 0];"),
            'a change after the pause\'s is theirs, whatever its value': ("        if (type(seen) != 'array')\n", "        if (true)\n"),
            'the pause\'s changes taken: every change there is theirs': ("        if (type(seen) != 'array')\n",
                                                                          "        if (type(seen) != 'array' || !kept)\n"),
            'theirs among the pause\'s changes, from the record': (
                "        else if (kept && type(r.theirs) == 'object' && exists(r.theirs, k)) t[k] = r.theirs[k];\n", ""),
            'without the changes recorded the pause\'s own values are not theirs': (
                "{ if (v != (k == 'ra' ? 'server' : '0')) t[k] = v; }", "{ t[k] = v; }"),
            'without the changes recorded their last change': (
                "{ if (v != (k == 'ra' ? 'server' : '0')) t[k] = v; }", "{ if (v != (k == 'ra' ? 'server' : '0') && !(k in t)) t[k] = v; }"),
            'before a pause every change there is theirs': (
                "    if (!was) for (let k in changes) if (length(changes[k])) t[k] = changes[k][-1];\n", ""),
            'the pause\'s own ra among the changes': ("    if (staged_ra && now != staged_ra) push(changes.ra, staged_ra);\n", ""),
            'the pause\'s own lifetime among the changes': ("    if (shown != '0') push(changes.ra_lifetime, '0');\n", ""),
            'a set of the value there is no change of the pause\'s': (
                ("if (staged_ra && now != staged_ra) push", "if (staged_ra) push"),
                ("    if (shown != '0') push(changes.ra_lifetime, '0');", "    push(changes.ra_lifetime, '0');")),
            'the changes recorded only as foreseen': (
                "    if (begins(l.ra, changes.ra) && begins(l.ra_lifetime, changes.ra_lifetime) &&\n        !env.write",
                "    if (!env.write"),
            'the resume by the recorded changes': ("let r = record(env), t = theirs(env.cursor(), r);",
                                                   "let r = record(env), t = theirs(env.cursor(), null);"),
            'the LAN\'s mode by the recorded changes': ("let o = own_of(c, r), t = theirs(env.cursor(), r);",
                                                         "let o = own_of(c, r), t = theirs(env.cursor(), null);"),
            'dhcp.lan\'s own is theirs where they staged one': ("    for (let k in t) o[k] = t[k];\n", ""),
            'theirs staged again at the resume': ("    restage(env, t);\n", ""),
            'theirs staged again after the undo': (
                ("    if (r && !undo(env, r)) {\n", "    if (false) {\n"),
                ("    restage(env, t);\n    env.unlink(RECORD);\n", "    restage(env, t);\n    if (r && !undo(env, r)) return false;\n    env.unlink(RECORD);\n")),
            'nothing reverted or staged while the undo fails': (
                "    if (r && !undo(env, r)) {\n",
                "    env.exec('uci -q revert dhcp.lan.ra');\n    env.exec('uci -q revert dhcp.lan.ra_lifetime');\n"
                "    env.exec('uci -q revert dhcp.lan.' + MARK);\n    if (r && !undo(env, r)) {\n        restage(env, t);\n"),
            'theirs staged again while the undo fails': ("    if (r && !undo(env, r)) {\n",
                                                         "    if (r && !undo(env, r)) {\n        restage(env, t);\n"),
            'theirs from the record only while the change files begin with the recorded ones': (
                "else if (kept && type(r.theirs) == 'object' && exists(r.theirs, k))",
                "else if (type(r.theirs) == 'object' && exists(r.theirs, k))"),
            'the changes recorded only as foreseen, the lifetime\'s too': (
                "if (begins(l.ra, changes.ra) && begins(l.ra_lifetime, changes.ra_lifetime) &&", "if (begins(l.ra, changes.ra) &&"),
            'their last change before the pause': ("if (length(changes[k])) t[k] = changes[k][-1];",
                                                   "if (length(changes[k])) t[k] = changes[k][0];"),
            'a committed pause undone before it is made anew': ("        if (!undo(env, was)) {", "        if (false) {"),
            'no new pause while that undo fails': ("        if (!undo(env, was)) {", "        if (!undo(env, was) && false) {"),
            'the pause staged on the shared view loaded after that undo': (
                ("    let o = null, was = null;\n    if (env.exists(RECORD)) {",
                 "    let o = null, was = null, early = env.cursor(), seen = early.get('dhcp', 'lan', 'ra');\n    if (env.exists(RECORD)) {"),
                ("    let c = env.cursor(), now = c.get('dhcp', 'lan', 'ra'),", "    let c = early, now = c.get('dhcp', 'lan', 'ra'),")),
            'paused, the LAN\'s mode is dhcp.lan\'s own': ("return r ? own(env, r)?.ra :", "return r ? r.ra :"),
            'not paused, the LAN\'s mode is what odhcpd sees': (
                "if (!env.exists(RECORD)) return env.cursor().get('dhcp', 'lan', 'ra');",
                "if (!env.exists(RECORD)) return env.cursor('dhcp').get('dhcp', 'lan', 'ra');"),
            'a failed resume keeps the record': ("return !back || !!c.commit('dhcp');", "return !back || !!c.commit('dhcp') || true;"),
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
            'the LAN\'s IPv6 needs its prefix': ("length(s.nets6) && s.lan6)", "length(s.nets6))"),
            'the LAN\'s prefix is an event': (" || (m.family == INET6 && lan_route(m, lan_dev(), true))", ""),
            'a client\'s host route is no prefix': ("!!lan_net(r.dst, own) &&\n           !match(r.dst, /\\/128$/);",
                                                   "!!lan_net(r.dst, own);"),
            'a server LAN\'s own prefixes count': ("own ? /^([23]|f[cd])/ : /^[23]/", "/^[23]/"),
            'the LAN\'s prefix by lan_mode': ("let server = lan_mode(env) == 'server';",
                                              "let server = env.cursor().get('dhcp', 'lan', 'ra') == 'server';"),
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
        for what, change in mutations.items():
            with self.subTest(what):
                mutated = source
                for old, new in change if isinstance(change[0], tuple) else [change]:
                    self.assertEqual(source.count(old), 1, what)
                    mutated = mutated.replace(old, new)
                r = run_fixture(mutated)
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


# The module's commits against the image's own libuci and uci CLI, with /tmp/.uci and /etc/config where the device has
# them (a disposable container): the real environment()'s cursor (the image's ucode has no rtnl module: a stand-in lets
# environment() load, the commits do not use it), the real CLI and mu300cell-v6's real publish_dns6; LuCI's sessions
# (the real rpcd) changing dhcp.lan during a pause, the pause after someone's commit or revert, and values someone
# stages with the CLI during it, committed or not.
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
paused_anew() { [ "$(ucode /tmp/share.uc pause)" = true ]; }
mode() { /usr/libexec/mu300-uplink-share lan-mode; }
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
# the user's ra alone committed with the change files (uci set, uci commit: the pause's lifetime and mark go along):
# their ra stays, the pause's lifetime goes; their own pair (server, 1800) stays whole
for ra in relay hybrid disabled; do
    share pause
    uci set dhcp.lan.ra=$ra; uci commit dhcp
    lan | grep -q "option ra_lifetime '0'" || fail "ra=$ra: the pause's lifetime not committed"
    share resume
    lan | grep -q "option ra '$ra'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause || fail "the user's ra=$ra"
    [ -z "$(uci changes dhcp)" ] || fail "ra=$ra: still staged"
    uci set dhcp.lan.ra=relay; uci commit dhcp
done
share pause
uci set dhcp.lan.ra=server; uci set dhcp.lan.ra_lifetime=1800; uci commit dhcp
share resume
lan | grep -q "option ra 'server'" && lan | grep -q "option ra_lifetime '1800'" && ! lan | grep -q mu300_lan6_pause ||
    fail "the user's server with 1800"
uci delete dhcp.lan.ra_lifetime; uci set dhcp.lan.ra=relay; uci commit dhcp
# LuCI (rpcd takes /tmp/.uci out of its sessions' delta path) sets ra after an unrelated commit of the change files
# took the pause along: the user's ra and leasetime stay, the pause's lifetime and mark go
mkdir -p /var/run/ubus
/sbin/ubusd & i=0
until ubus list >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 20 ] || fail ubusd; sleep 1; done
/sbin/rpcd & i=0
until ubus list uci >/dev/null 2>&1 && ubus list session >/dev/null 2>&1; do i=$((i + 1)); [ $i -lt 20 ] || fail rpcd; sleep 1; done
share pause
uci set dhcp.lan.leasetime=12h; uci commit dhcp
sid=$(ubus call session create '{"timeout":300}' | jsonfilter -e '@.ubus_rpc_session')
ubus call session grant "{\"ubus_rpc_session\":\"$sid\",\"scope\":\"uci\",\"objects\":[[\"dhcp\",\"read\"],[\"dhcp\",\"write\"]]}"
[ "$(ubus call uci get "{\"ubus_rpc_session\":\"$sid\",\"config\":\"dhcp\",\"section\":\"lan\",\"option\":\"ra_lifetime\"}" |
     jsonfilter -e '@.value')" = 0 ] || fail "LuCI does not see the committed pause"
ubus call uci set "{\"ubus_rpc_session\":\"$sid\",\"config\":\"dhcp\",\"section\":\"lan\",\"values\":{\"ra\":\"relay\"}}"
ubus call uci commit "{\"ubus_rpc_session\":\"$sid\",\"config\":\"dhcp\"}"
share resume
lan | grep -q "option ra 'relay'" && lan | grep -q "option leasetime '12h'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause ||
    fail "LuCI's ra after a commit of the change files"
[ -z "$(uci changes dhcp)" ] || fail "LuCI: still staged"
uci delete dhcp.lan.leasetime; uci commit dhcp
luci() {
    ubus call uci set "{\"ubus_rpc_session\":\"$sid\",\"config\":\"dhcp\",\"section\":\"lan\",\"values\":$1}" &&
        ubus call uci commit "{\"ubus_rpc_session\":\"$sid\",\"config\":\"dhcp\"}"
}
# an ra of the user's own committed over the pause with the change files (the pause's lifetime and mark go along): no
# pause any more (relay passes the carrier's router lifetime on) - staged again, and the LAN's own lifetime back after
share pause
uci set dhcp.lan.ra=relay; uci commit dhcp
lan | grep -q "option ra_lifetime '0'" || fail "relay over the pause: the pause's lifetime not committed"
paused_anew || fail "relay over the pause: not paused again"
[ "$(uci get dhcp.lan.ra)" = server ] && [ "$(uci get dhcp.lan.ra_lifetime)" = 0 ] || fail "relay over the pause: not staged"
[ "$(mode)" = relay ] || fail "relay over the pause: lan-mode"
! paused_anew || fail "relay over the pause: a new pause over a held one"
share resume
lan | grep -q "option ra 'relay'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause || fail "relay over the pause: resumed"
[ -z "$(uci changes dhcp)" ] || fail "relay over the pause: still staged"
# the staging reverted, then LuCI's server/NAT6 mode: the staged ra, but the user's - paused again over it (its lifetime
# alone), and theirs after the resume
share pause
uci revert dhcp
luci '{"ra":"server","ra_default":"1"}'
paused_anew || fail "reverted, then LuCI's server: not paused again"
[ "$(uci get dhcp.lan.ra)" = server ] && [ "$(uci get dhcp.lan.ra_lifetime)" = 0 ] || fail "reverted, then LuCI's server: lifetime 0"
[ "$(mode)" = server ] || fail "reverted, then LuCI's server: lan-mode"
share resume
lan | grep -q "option ra 'server'" && lan | grep -q "option ra_default '1'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause ||
    fail "reverted, then LuCI's server: resumed"
[ -z "$(uci changes dhcp)" ] || fail "reverted, then LuCI's server: still staged"
# LuCI's server while the pause holds: the LAN's mode is the user's at once (lan-mode, which ndp-learn reads), no new
# pause, and theirs after the resume
uci set dhcp.lan.ra=relay; uci delete dhcp.lan.ra_default; uci commit dhcp
[ "$(mode)" = relay ] || fail "lan-mode, not paused"
share pause
[ "$(uci get dhcp.lan.ra)" = server ] && [ "$(mode)" = relay ] || fail "lan-mode while paused: the LAN's own relay"
luci '{"ra":"server","ra_default":"1"}'
[ "$(mode)" = server ] || fail "LuCI's server during the pause: lan-mode"
! paused_anew || fail "LuCI's server during the pause: a new pause over a held one"
share resume
lan | grep -q "option ra 'server'" && lan | grep -q "option ra_default '1'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause ||
    fail "LuCI's server: resumed"
[ -z "$(uci changes dhcp)" ] && [ "$(mode)" = server ] || fail "LuCI's server: still staged"
# a LAN in the user's server mode paused (its lifetime alone staged), then LuCI's relay over it, or a relay committed
# with the change files (the pause's lifetime and mark go along): odhcpd relays, which passes the carrier's router
# lifetime on - no longer held, a server staged over it, and the user's relay after the resume
for how in luci cli; do
    share pause
    [ "$(uci changes dhcp | wc -l)" = 2 ] && [ "$(uci get dhcp.lan.ra_lifetime)" = 0 ] || fail "$how: a server LAN paused"
    ! paused_anew || fail "$how: a server LAN's pause not held"
    if [ $how = luci ]; then luci '{"ra":"relay"}'; else uci set dhcp.lan.ra=relay; uci commit dhcp; fi
    [ "$(uci get dhcp.lan.ra)" = relay ] || fail "$how: relay over a server LAN's pause"
    paused_anew || fail "$how: relay over a server LAN's pause: not paused again"
    [ "$(uci get dhcp.lan.ra)" = server ] && [ "$(uci get dhcp.lan.ra_lifetime)" = 0 ] && [ "$(mode)" = relay ] ||
        fail "$how: relay over a server LAN's pause: not staged"
    ! paused_anew || fail "$how: relay over a server LAN's pause: a new pause over a held one"
    share resume
    lan | grep -q "option ra 'relay'" && lan | grep -q "option ra_default '1'" && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause ||
        fail "$how: relay over a server LAN's pause: resumed"
    [ -z "$(uci changes dhcp)" ] || fail "$how: relay over a server LAN's pause: still staged"
    uci set dhcp.lan.ra=server; uci commit dhcp
done
# a value of someone's own staged with uci set or delete during the pause, then a decision (the daemon's pause()), then
# uci commit dhcp or none, then the resume: theirs after it - committed as they committed it, staged as they staged it;
# also with the resume before a decision, and for a value staged before the pause
committed() { lan | sed -n "s/^[[:space:]]*option $1 '\(.*\)'\$/\1/p"; }
for t in "relay - ra hybrid" "server - ra relay" "server - ra hybrid" "server - ra_lifetime 1800" "relay - ra_lifetime 1800" \
         "relay 600 ra_lifetime -"; do
    set -- $t
    ra=$1 lt=${2#-} key=$3 val=${4#-}
    for how in decision,commit decision none before; do
        what="a $ra LAN (lifetime $lt), $key=$val staged ($how)"
        printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra '%s'\n" "$ra" > /etc/config/dhcp
        [ -z "$lt" ] || printf "\toption ra_lifetime '%s'\n" "$lt" >> /etc/config/dhcp
        uci revert dhcp
        theirs() { if [ -z "$val" ]; then uci delete "dhcp.lan.$key"; else uci set "dhcp.lan.$key=$val"; fi; mine=$(uci changes dhcp | tail -n 1); }
        [ $how != before ] || theirs
        share pause
        [ $how = before ] || theirs
        case $how in decision*)
            paused_anew || fail "$what: not paused again"
            [ "$(uci get dhcp.lan.ra)" = server ] && [ "$(uci get dhcp.lan.ra_lifetime)" = 0 ] || fail "$what: not staged again" ;;
        esac
        # (dhcp.lan as they have it: theirs over the LAN's own)
        want_ra=$ra want_lt=$lt
        if [ $key = ra ]; then want_ra=$val; else want_lt=$val; fi
        [ $how = none ] || [ "$(mode)" = "$want_ra" ] || fail "$what: lan-mode while paused"
        [ $how != decision,commit ] || uci commit dhcp
        share resume
        [ ! -e /etc/mu300/lan6-pause ] && ! lan | grep -q mu300_lan6_pause || fail "$what: not resumed"
        [ "$(uci -q get dhcp.lan.ra)" = "$want_ra" ] && [ "$(uci -q get dhcp.lan.ra_lifetime)" = "$want_lt" ] ||
            fail "$what: not theirs where odhcpd reads it"
        if [ $how = decision,commit ]; then
            [ "$(committed ra)" = "$want_ra" ] && [ "$(committed ra_lifetime)" = "$want_lt" ] && [ -z "$(uci changes dhcp)" ] ||
                fail "$what: not committed as they committed it"
        else
            [ "$(committed ra)" = "$ra" ] && [ "$(committed ra_lifetime)" = "$lt" ] || fail "$what: committed"
            [ "$(uci changes dhcp)" = "$mine" ] || fail "$what: not staged as they staged it"
        fi
    done
done
# the pause committed with the change files first, then hybrid staged and a decision: the commit undone at it, and
# their hybrid still staged, not committed, after the resume
printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n" > /etc/config/dhcp
uci revert dhcp
share pause
uci commit dhcp
uci set dhcp.lan.ra=hybrid
paused_anew || fail "the pause committed, then hybrid staged: not paused again"
[ "$(committed ra)" = relay ] && ! lan | grep -q -e ra_lifetime -e mu300_lan6_pause && [ "$(mode)" = hybrid ] ||
    fail "the pause committed, then hybrid staged: not undone"
share resume
[ "$(committed ra)" = relay ] && [ "$(uci changes dhcp)" = "dhcp.lan.ra='hybrid'" ] || fail "the pause committed, then hybrid staged: resumed"
# their last change of a key counts, whatever its value: uci set ra=hybrid, then ra=server (ra_lifetime 1800, then 0)
# during the pause, with no decision in between - staged after the resume, not the value they replaced; also after the
# pause was committed with the change files; and a lifetime 0 staged before the pause
for t in "ra hybrid server" "ra_lifetime 1800 0" "ra hybrid server commit" "ra_lifetime 0 - before"; do
    set -- $t
    printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n\toption ra_lifetime '600'\n" > /etc/config/dhcp
    uci revert dhcp
    what="$1=$2 then ${3#-} (${4:-during the pause})"
    if [ "${4:-}" = before ]; then uci set "dhcp.lan.$1=$2"; share pause; else
        share pause
        [ "${4:-}" != commit ] || uci commit dhcp
        uci set "dhcp.lan.$1=$2"; uci set "dhcp.lan.$1=$3"
    fi
    last=$3; [ "$last" != - ] || last=$2
    [ $1 != ra ] || [ "$(mode)" = "$last" ] || fail "$what: lan-mode"
    share resume
    [ "$(committed ra)" = relay ] && [ "$(committed ra_lifetime)" = 600 ] && [ "$(uci changes dhcp)" = "dhcp.lan.$1='$last'" ] ||
        fail "$what: not their last change"
done
# the DNS list during a pause: the pause's own values defer nothing; another value of ra or ra_lifetime someone staged
# (theirs, which the pause keeps) defers it, with a decision after it too
for t in "ra hybrid" "ra_lifetime 1800" "ra hybrid decision"; do
    set -- $t
    printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n\toption dhcpv6 'server'\n" > /etc/config/dhcp
    uci revert dhcp
    share pause
    dns6_extra=2001:db8::56; publish_dns6 || fail "$t: publish_dns6 during the pause alone"
    uci set "dhcp.lan.$1=$2"
    [ "${3:-}" != decision ] || share pause
    dns6_extra=2001:db8::57; if publish_dns6; then fail "$t: published over someone's staged $1=$2 during the pause"; fi
    share resume
    [ "$(uci changes dhcp)" = "dhcp.lan.$1='$2'" ] || fail "$t: their value after the resume"
done
echo PASS
"""
# A resume whose undo cannot be committed (/etc/config read-only, as a full or read-only overlay leaves it: a tmpfs of
# the container's own, remounted): nothing reverted or staged, the record kept - someone's changes staged after the
# pause was committed with the change files, their last one equal to the committed pause's own value (a set to it
# would stage nothing) too - and their last change staged after the next resume, which undoes the pause. Also where
# theirs differs from what odhcpd sees, so that staging it again would change that: a change staged before the pause,
# which a commit from a change directory of its own (uci -t) takes along under the pause's values, still staged; two
# staged after a plain commit under a record without the changes (the record with them not written), the last the
# pause's own value, which such a record takes for the pause's - odhcpd keeps the pause (server, 0) while the undo
# fails, and the next resume gives dhcp.lan's own back with theirs, committed where that commit took it, else staged
UNDO_FAILS = r"""set -eu
fail() { mount -o remount,rw /etc/config || :; echo "FAIL: $*"; echo "--- /etc/config/dhcp"; cat /etc/config/dhcp; echo "--- staged"; uci changes; exit 1; }
mount -o remount,ro /etc/config && mount -o remount,rw /etc/config || { echo "SKIP: /etc/config cannot be remounted here"; exit 0; }
mkdir -p /usr/share/ucode/mu300 /etc/mu300 /tmp/.uci /tmp/elsewhere
cp /src/openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc /usr/share/ucode/mu300/
[ -e /usr/lib/ucode/rtnl.so ] || echo 'return { const: {}, request: () => null, listener: () => null };' > /usr/share/ucode/rtnl.uc
printf '#!/bin/sh\nexit 0\n' > /etc/init.d/odhcpd; chmod 755 /etc/init.d/odhcpd
cat > /tmp/share.uc <<'U'
import * as share from 'mu300.uplink-share';
let env = share.environment({ call: () => null }), write = env.write, n = 0;
env.log = m => null;
// (unrecorded: the pause whose record with the changes is not written, the first one kept)
if (ARGV[0] == 'unrecorded') env.write = (path, text, durable) => path == share.RECORD && ++n == 2 ? false : write(path, text, durable);
print({ pause: () => share.pause(env, 'wifi-client'), unrecorded: () => share.pause(env, 'wifi-client'),
        resume: () => share.resume(env) }[ARGV[0]](), '\n');
U
share() { ucode /tmp/share.uc "$1"; }
lan() { sed -n '/^config dhcp .lan./,/^$/p' /etc/config/dhcp; }
committed() { lan | sed -n "s/^[[:space:]]*option $1 '\(.*\)'\$/\1/p"; }
for t in "ra hybrid" "ra hybrid server" "ra_lifetime 1800" "ra_lifetime 1800 0"; do
    set -- $t; key=$1; shift
    printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n\toption ra_lifetime '600'\n" > /etc/config/dhcp
    uci revert dhcp
    [ "$(share pause)" = true ] || fail "$t: not paused"
    uci commit dhcp
    for v; do uci set "dhcp.lan.$key=$v"; last=$v; done
    staged=$(uci changes dhcp)
    mount -o remount,ro /etc/config
    resumed=$(share resume)
    now=$(uci changes dhcp)
    mount -o remount,rw /etc/config
    [ "$resumed" = false ] && [ -e /etc/mu300/lan6-pause ] || fail "$t: resumed on a read-only /etc/config"
    [ "$now" = "$staged" ] || fail "$t: the staging changed while the undo failed: '$now'"
    [ "$(committed ra)" = server ] && [ "$(committed ra_lifetime)" = 0 ] || fail "$t: the committed pause changed"
    [ "$(share resume)" = true ] && [ ! -e /etc/mu300/lan6-pause ] || fail "$t: not resumed at the next one"
    [ "$(committed ra)" = relay ] && [ "$(committed ra_lifetime)" = 600 ] && ! lan | grep -q mu300_lan6_pause ||
        fail "$t: not undone"
    [ "$(uci changes dhcp)" = "dhcp.lan.$key='$last'" ] || fail "$t: their last change not staged"
done
# (when, the key, their changes; dhcp.lan's committed ra and ra_lifetime after the next resume, what stays staged)
for t in "before ra hybrid : hybrid 600 :" "before ra_lifetime 1800 : relay 1800 :" \
         "after ra hybrid server : relay 600 : dhcp.lan.ra='hybrid'" "after ra_lifetime 1800 0 : relay 600 : dhcp.lan.ra_lifetime='1800'"; do
    vals=${t%% : *} rest=${t#* : }; want=${rest%% :*} left=${rest#* :}; left=${left# }
    set -- $vals; how=$1 key=$2; shift 2
    printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n\toption ra_lifetime '600'\n" > /etc/config/dhcp
    uci revert dhcp
    if [ $how = before ]; then
        for v; do uci set "dhcp.lan.$key=$v"; done
        [ "$(share pause)" = true ] || fail "$vals: not paused"
        uci -t /tmp/elsewhere commit dhcp
    else
        [ "$(share unrecorded)" = true ] && ! grep -q changes /etc/mu300/lan6-pause || fail "$vals: not paused without the changes"
        uci commit dhcp
        for v; do uci set "dhcp.lan.$key=$v"; done
    fi
    [ "$(committed ra) $(committed ra_lifetime) $(uci get dhcp.lan.ra) $(uci get dhcp.lan.ra_lifetime)" = "server 0 server 0" ] ||
        fail "$vals: the pause not committed and in effect"
    staged=$(uci changes dhcp)
    mount -o remount,ro /etc/config
    resumed=$(share resume)
    now=$(uci changes dhcp); shown="$(uci -q get dhcp.lan.ra) $(uci -q get dhcp.lan.ra_lifetime)" || :
    mount -o remount,rw /etc/config
    [ "$resumed" = false ] && [ -e /etc/mu300/lan6-pause ] || fail "$vals: resumed on a read-only /etc/config"
    [ "$now" = "$staged" ] && [ "$shown" = "server 0" ] || fail "$vals: staged over the pause while the undo failed: '$now' ($shown)"
    [ "$(share resume)" = true ] && [ ! -e /etc/mu300/lan6-pause ] || fail "$vals: not resumed at the next one"
    [ "$(committed ra) $(committed ra_lifetime)" = "$want" ] && ! lan | grep -q mu300_lan6_pause || fail "$vals: not undone"
    [ "$(uci changes dhcp)" = "$left" ] || fail "$vals: theirs not as they had it"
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

    def test_a_failed_undo_changes_nothing_staged(self):
        # (SYS_ADMIN for the remount of the container's own tmpfs: a disposable container without a network)
        r = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--network=none', '--platform', 'linux/arm64',
                            '--cap-add', 'SYS_ADMIN', '--mount', 'type=tmpfs,destination=/etc/config',
                            '-v', f'{TOP}:/src:ro', os.environ['MU300_TEST_RUNTIME_IMAGE'], 'sh', '-c', UNDO_FAILS],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        if 'SKIP:' in r.stdout:
            self.skipTest(r.stdout.strip())
        self.assertIn('PASS', r.stdout)


if __name__ == '__main__':
    unittest.main()
