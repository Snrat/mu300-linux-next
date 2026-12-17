"""Exercise the deployed ndp-learn withdrawal state machine without sending an RA."""
import os
import shutil
import subprocess
import unittest

from helpers import TOP, ShellTest

NDP = TOP / 'openwrt/overlay/opt/mu300/bin/ndp-learn'


class PrefixWithdrawal(ShellTest):
    def setUp(self):
        super().setUp()
        source=NDP.read_text()
        self.lib = 'IFACE=sipa_eth0\nIF_INET6=${MU300_IF_INET6:-/proc/net/if_inet6}\n' + source[source.index('bearer_prefixes() {'):source.index('\ncase ${1:-} in')]
        # Keep standalone BusyBox ash from bypassing the isolated ip fixture.
        self.lib = 'ip() { "$STUBLOG/stubs/ip" "$@"; }\n' + self.lib
        # while a pause is recorded the LAN's mode is mu300-uplink-share lan-mode's (LAN_MODE here: what the module
        # gives back - nothing committed meanwhile, the LAN's own); its calls are logged
        self.lib = 'MU300_UPLINK_SHARE=${MU300_UPLINK_SHARE:-$STUBLOG/stubs/mu300-uplink-share}\n' + self.lib
        self.stub('logger', ':')
        self.stub('uci', 'printf "%s\\n" "${RA_MODE:-relay}"')
        self.stub('mu300-uplink-share', 'echo "$*" >> "$STUBLOG/lan-mode"\n[ -z "${LAN_MODE_FAIL:-}" ] || exit 1\n'
                                        '[ -z "${LAN_MODE:-}" ] || printf "%s\\n" "$LAN_MODE"')
        self.stub('ip', 'printf "%s\\n" "${DEFAULT_ROUTE:-default via fe80::1 dev sipa_eth0 expires 1234sec}"')
        self.stub('ra-deprecate', 'echo "$*" >> "$STUBLOG/ras"\nexit "${RA_FAIL:-0}"')

    def run_sequence(self, shell, prefixes, **env):
        (self.tmp / 'ras').unlink(missing_ok=True)
        code = self.lib + '\nlast_prefixes=\n'
        for p in prefixes:
            code += f"prefixes='{p}'; withdraw_old; last_prefixes=$prefixes\n"
        r = self.sh(shell, code, MU300_RA_DEPRECATE=self.stubs / 'ra-deprecate', **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return (self.tmp / 'ras').read_text().splitlines() if (self.tmp / 'ras').exists() else []

    def test_same_prefix_after_disappearance_is_not_deprecated(self):
        for shell in self.each_shell():
            self.assertEqual(self.run_sequence(shell, ['2408:1:2:3::/64', '', '', '2408:1:2:3::/64']), [])

    def test_new_prefix_withdraws_old_three_times_and_retains_gateway(self):
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        for shell in self.each_shell():
            for gap in ([], ['', '']):
                got = self.run_sequence(shell, [a] + gap + [b] * 6)
                self.assertEqual(got, [f'br-lan 1234 {a}'] * 3)

    def test_returning_prefix_cancels_its_withdrawal(self):
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        for shell in self.each_shell():
            got = self.run_sequence(shell, [a, b, a, a, a, a])
            self.assertEqual(got, [f'br-lan 1234 {a}'] + [f'br-lan 1234 {b}'] * 3)

    def test_coexisting_prefixes_only_withdraw_the_one_that_left(self):
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        for shell in self.each_shell():
            self.assertEqual(self.run_sequence(shell, [a, f'{a}\n{b}', f'{b}\n{a}']), [])
            got = self.run_sequence(shell, [a, f'{a}\n{b}', b, b, b, b])
            self.assertEqual(got, [f'br-lan 1234 {a}'] * 3)

    def test_a_renumbering_during_a_pause_is_withdrawn_after_it(self):
        # a Wi-Fi uplink without IPv6 has the LAN's IPv6 paused (mu300.uplink-share): dhcp.lan.ra reads 'server' (staged
        # for odhcpd), the module's lan-mode gives the LAN's own 'relay'. A renumbering meanwhile is not forgotten: the
        # old /64 is withdrawn once the pause is over - not during it, when ra-deprecate's router lifetime would give the
        # clients their default route back
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        record = self.tmp / 'lan6-pause'
        line = '{ "by": "wifi-client", "ra": "relay", "ra_lifetime": null, "staged_ra": "server", "staged_ra_lifetime": "0" }'
        for shell in self.each_shell():
            (self.tmp / 'ras').unlink(missing_ok=True)
            code = self.lib + '\nlast_prefixes=\n' + f"prefixes='{a}'; withdraw_old; last_prefixes=$prefixes\n"
            code += f"printf '%s\\n' '{line}' > '{record}'; export RA_MODE=server LAN_MODE=relay\n"
            code += f"prefixes='{b}'; withdraw_old; last_prefixes=$prefixes\n" * 4
            code += 'echo paused >> "$STUBLOG/ras"\n' + f"rm '{record}'; export RA_MODE=relay LAN_MODE=\n"
            code += f"prefixes='{b}'; withdraw_old; last_prefixes=$prefixes\n" * 4
            r = self.sh(shell, code, MU300_RA_DEPRECATE=self.stubs / 'ra-deprecate', MU300_LAN6_PAUSE=record)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.tmp / 'ras').read_text().splitlines(), ['paused'] + [f'br-lan 1234 {a}'] * 3)

    def test_a_hybrid_lan_is_relayed_too(self):
        # odhcpd resolves hybrid to relay under a relaying master: a renumbering is withdrawn and the bearer's address
        # published on the LAN as for relay - also while a pause's record has the LAN's own 'hybrid' (the withdrawal
        # then after it)
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        record = self.tmp / 'lan6-pause'
        line = '{ "by": "wifi-client", "ra": "hybrid", "ra_lifetime": null, "staged_ra": "server", "staged_ra_lifetime": "0" }'
        publish = self.lib + f"""
ip() {{ echo '2606:4700:4700::1111 from :: via fe80::1 dev sipa_eth0 src 2408:1:2:3::5 metric 1024'; }}
prefix_hosts() {{ cat >> "$STUBLOG/published"; }}
prefixes='{a}'; router_address
"""
        for shell in self.each_shell():
            self.assertEqual(self.run_sequence(shell, [a, b, b, b, b], RA_MODE='hybrid'), [f'br-lan 1234 {a}'] * 3)
            (self.tmp / 'ras').unlink(missing_ok=True)
            code = self.lib + '\nlast_prefixes=\n' + f"prefixes='{a}'; withdraw_old; last_prefixes=$prefixes\n"
            code += f"printf '%s\\n' '{line}' > '{record}'; export RA_MODE=server LAN_MODE=hybrid\n"
            code += f"prefixes='{b}'; withdraw_old; last_prefixes=$prefixes\n" * 2
            code += 'echo paused >> "$STUBLOG/ras"\n' + f"rm '{record}'; export RA_MODE=hybrid LAN_MODE=\n"
            code += f"prefixes='{b}'; withdraw_old; last_prefixes=$prefixes\n" * 4
            r = self.sh(shell, code, MU300_RA_DEPRECATE=self.stubs / 'ra-deprecate', MU300_LAN6_PAUSE=record)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.tmp / 'ras').read_text().splitlines(), ['paused'] + [f'br-lan 1234 {a}'] * 3)
            # (paused: uci's mode is the staged server, lan-mode's the LAN's own - the record's hybrid, or a server
            # the user committed meanwhile)
            for mode, recorded, published in (('relay', None, True), ('hybrid', None, True), ('server', None, False),
                                              ('server', 'hybrid', True), ('server', 'server', False)):
                with self.subTest(shell=shell, mode=mode, recorded=recorded):
                    (self.tmp / 'published').unlink(missing_ok=True)
                    record.write_text(line + '\n') if recorded else record.unlink(missing_ok=True)
                    r = self.sh(shell, publish, RA_MODE=mode, LAN_MODE=recorded or '', MU300_LAN6_PAUSE=record)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    got = (self.tmp / 'published').read_text().split() if (self.tmp / 'published').exists() else []
                    self.assertEqual(got, ['2408:1:2:3::5'] if published else [])

    def test_the_mode_while_paused_is_the_modules_never_the_records(self):
        # the record has the mode dhcp.lan had when the pause began; a server/NAT6 mode the user committed meanwhile (in
        # LuCI, whose sessions do not see the staging) is theirs: ndp-learn takes the mode the module gives back
        # (mu300-uplink-share lan-mode). Should that fail, nothing - never the record's relay: the LAN counts as not
        # relayed (no withdrawal sent or kept, no address published) until the pause is over
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        record = self.tmp / 'lan6-pause'
        line = '{ "by": "wifi-client", "ra": "relay", "ra_lifetime": null, "staged_ra": "server", "staged_ra_lifetime": "0" }'
        publish = self.lib + f"""
ip() {{ echo '2606:4700:4700::1111 from :: via fe80::1 dev sipa_eth0 src 2408:1:2:3::5 metric 1024'; }}
prefix_hosts() {{ cat >> "$STUBLOG/published"; }}
prefixes='{a}'; router_address
"""
        for shell in self.each_shell():
            for lan_mode, fail in (('server', False), ('', True)):
                with self.subTest(shell=shell, lan_mode=lan_mode, fail=fail):
                    for f in ('ras', 'published', 'lan-mode'):
                        (self.tmp / f).unlink(missing_ok=True)
                    record.write_text(line + '\n')
                    env = dict(RA_MODE='server', LAN_MODE=lan_mode, LAN_MODE_FAIL='1' if fail else '',
                               MU300_LAN6_PAUSE=record, MU300_RA_DEPRECATE=self.stubs / 'ra-deprecate')
                    r = self.sh(shell, self.lib + '\nprintf "[%s]" "$(lan_ra)"', **env)
                    self.assertEqual((r.returncode, r.stdout), (0, f'[{lan_mode}]'), r.stderr)
                    # a renumbering during the pause: not relayed - no withdrawal kept for after it
                    code = self.lib + '\nlast_prefixes=\n' + f"prefixes='{a}'; withdraw_old; last_prefixes=$prefixes\n"
                    code += f"prefixes='{b}'; withdraw_old; last_prefixes=$prefixes\n" * 2
                    code += f"rm '{record}'; export RA_MODE={lan_mode or 'relay'}\n"
                    code += f"prefixes='{b}'; withdraw_old; last_prefixes=$prefixes\n" * 4
                    r = self.sh(shell, code, **env)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertFalse((self.tmp / 'ras').exists(), (self.tmp / 'ras').read_text() if (self.tmp / 'ras').exists() else '')
                    record.write_text(line + '\n')
                    r = self.sh(shell, publish, **env)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertFalse((self.tmp / 'published').exists(), 'published on a LAN that is not relayed')
                    self.assertIn('lan-mode', (self.tmp / 'lan-mode').read_text())
            with self.subTest(shell=shell, paused=False):
                # not paused: uci's mode, the module not asked
                (self.tmp / 'lan-mode').unlink(missing_ok=True)
                record.unlink(missing_ok=True)
                r = self.sh(shell, self.lib + '\nlan_ra', RA_MODE='hybrid', LAN_MODE='server', MU300_LAN6_PAUSE=record)
                self.assertEqual((r.returncode, r.stdout, (self.tmp / 'lan-mode').exists()), (0, 'hybrid\n', False), r.stderr)

    def test_multiple_prefixes_return_after_wan_restart(self):
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        for shell in self.each_shell():
            self.assertEqual(self.run_sequence(shell, [f'{a}\n{b}', '', '', f'{b}\n{a}']), [])
            got = self.run_sequence(shell, [f'{a}\n{b}', '', b, b, b, b])
            self.assertEqual(got, [f'br-lan 1234 {a}'] * 3)

    def test_no_ra_in_server_mode_and_failed_sends_are_bounded(self):
        a, b = '2408:1:2:3::/64', '2408:1:2:4::/64'
        for shell in self.each_shell():
            self.assertEqual(self.run_sequence(shell, [a, b, b, b], RA_MODE='server'), [])
            self.assertEqual(len(self.run_sequence(shell, [a] + [b]*100, RA_FAIL='1')), 3)

    def test_router_lifetime_fallback_and_clamp(self):
        for shell in self.each_shell():
            for expiry, expected in [('0', '1800'), ('1', '1'), ('2147483647', '9000'), ('forever', '1800')]:
                r = self.sh(shell, self.lib + '\nrouter_lifetime', DEFAULT_ROUTE=f'default expires {expiry}sec')
                self.assertEqual(r.stdout.strip(), expected)

    def test_our_routing_and_build_dependency_remain(self):
        text = NDP.read_text()
        for keep in ('LAN_PREFIX_METRIC=128', 'route del "$r/128" dev "$IFACE"', 'route add "$a/128" dev br-lan', 'accept_ra'):
            self.assertIn(keep, text)
        build = (TOP / 'openwrt/build-rootfs.sh').read_text()
        self.assertIn('ucode-mod-socket', build)
        self.assertIn('chmod 0755 $R/opt/mu300/bin/ra-deprecate', build)
        helper = (TOP / 'openwrt/overlay/opt/mu300/bin/ra-deprecate').read_text()
        for keep in ('IPV6_MULTICAST_HOPS, 255', 'u32(VALID) + u32(0)', 'rlt < 1', 'rlt > 9000'):
            self.assertIn(keep, helper)


# ndp-learn's mode through the real mu300-uplink-share lan-mode, with the image's own uci and the module's real
# environment (/etc/config, /tmp/.uci and the record where the device has them; a disposable container): the LAN's own
# mode while paused, a server the user committed meanwhile (by hand, as LuCI's sessions, without the staging) at once,
# and a mode someone staged with uci set during the pause
IN_THE_IMAGE = r"""set -eu
fail() { echo "FAIL: $*"; echo "--- /etc/config/dhcp"; cat /etc/config/dhcp; echo "--- staged"; uci changes; exit 1; }
mkdir -p /usr/share/ucode/mu300 /etc/mu300 /tmp/.uci
cp /src/openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc /usr/share/ucode/mu300/
cp /src/openwrt/overlay/usr/libexec/mu300-uplink-share /usr/libexec/mu300-uplink-share
chmod 755 /usr/libexec/mu300-uplink-share
[ -e /usr/lib/ucode/rtnl.so ] || echo 'return { const: {}, request: () => null, listener: () => null };' > /usr/share/ucode/rtnl.uc
printf '#!/bin/sh\nexit 0\n' > /etc/init.d/odhcpd; chmod 755 /etc/init.d/odhcpd
printf "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n" > /etc/config/dhcp
cat > /tmp/share.uc <<'U'
import * as share from 'mu300.uplink-share';
let env = share.environment({ call: () => null });
env.log = m => null;
print({ pause: () => share.pause(env, 'wifi-client'), resume: () => share.resume(env) }[ARGV[0]](), '\n');
U
share() { ucode /tmp/share.uc "$1" >/dev/null; }
# ndp-learn's own lan_ra, as it runs
sed -n '/^LAN6_PAUSE=/,/^}/p' /src/openwrt/overlay/opt/mu300/bin/ndp-learn > /tmp/lan_ra.sh
. /tmp/lan_ra.sh
[ "$(lan_ra)" = relay ] || fail "not paused: uci's relay"
share pause
[ "$(uci get dhcp.lan.ra)" = server ] && [ "$(lan_ra)" = relay ] || fail "paused: the LAN's own relay, not the staged server"
sed -i "s/option ra 'relay'/option ra 'server'/" /etc/config/dhcp
[ "$(lan_ra)" = server ] || fail "the user's server committed during the pause"
share resume
[ "$(lan_ra)" = server ] && [ -z "$(uci changes dhcp)" ] || fail "resumed: the user's server"
# the pause committed with the change files: the LAN's own relay still
sed -i "s/option ra 'server'/option ra 'relay'/" /etc/config/dhcp
share pause
uci commit dhcp
grep -q mu300_lan6_pause /etc/config/dhcp && [ "$(lan_ra)" = relay ] || fail "a committed pause: the LAN's own relay"
share resume
uci set dhcp.lan.ra=hybrid; uci commit dhcp
share pause
[ "$(lan_ra)" = hybrid ] || fail "a paused hybrid LAN"
# lan-mode failing: nothing, never the record's hybrid
[ -z "$(MU300_UPLINK_SHARE=/bin/false; . /tmp/lan_ra.sh; lan_ra)" ] || fail "a failed lan-mode"
# a mode someone staged during the pause (uci set, no commit) is the user's, the one the resume leaves staged
share resume
sed -i "s/option ra 'hybrid'/option ra 'server'/" /etc/config/dhcp
share pause
uci set dhcp.lan.ra=relay
[ "$(lan_ra)" = relay ] || fail "a relay staged over a server LAN's pause"
share resume
[ "$(lan_ra)" = relay ] && [ "$(uci changes dhcp)" = "dhcp.lan.ra='relay'" ] || fail "resumed: the staged relay"
echo PASS
"""


@unittest.skipUnless(os.environ.get('MU300_TEST_RUNTIME_IMAGE') and shutil.which('docker'),
                     'MU300_TEST_RUNTIME_IMAGE (an OpenWrt image) and docker needed: the real uci in its own container')
class LanModeInTheImage(unittest.TestCase):
    def test_the_mode_while_paused_through_the_module(self):
        r = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--network=none', '--platform', 'linux/arm64',
                            '-v', f'{TOP}:/src:ro', os.environ['MU300_TEST_RUNTIME_IMAGE'], 'sh', '-c', IN_THE_IMAGE],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('PASS', r.stdout)


if __name__ == '__main__':
    unittest.main()
