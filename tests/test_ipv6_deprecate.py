"""Exercise the deployed ndp-learn withdrawal state machine without sending an RA."""
import os
import shutil
import subprocess
import unittest

from helpers import TOP, ShellTest, requires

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
ip() {{ case "$*" in *fibmatch) echo 'default via fe80::1 dev sipa_eth0 metric 1024 pref medium' ;;
    *) echo '2606:4700:4700::1111 from :: via fe80::1 dev sipa_eth0 src 2408:1:2:3::5 metric 1024' ;; esac; }}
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
ip() {{ case "$*" in *fibmatch) echo 'default via fe80::1 dev sipa_eth0 metric 1024 pref medium' ;;
    *) echo '2606:4700:4700::1111 from :: via fe80::1 dev sipa_eth0 src 2408:1:2:3::5 metric 1024' ;; esac; }}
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


# router_address's lookup for its probe (2606:4700:4700::1111) is the device's own (iif lo), which mu300cell's rules
# send to table 530 after the main table's routes more specific than a default one: mu300cell-v6.sh routes every
# carrier IPv6 resolver there as a /128 through the bearer's router, also while a joined Wi-Fi holds the IPv6 default
# route. A resolver at the probe's address made the lookup answer "dev sipa_eth0 table 530", and the bearer's address
# was published (or kept) on br-lan for a LAN whose IPv6 went through the Wi-Fi.
PROBE_IN_530 = '2606:4700:4700::1111 via fe80::1 dev sipa_eth0 table 530 src 2408:1:2:3::5 metric 100 pref medium'
MATCH_IN_530 = '2606:4700:4700::1111 via fe80::1 dev sipa_eth0 table 530 metric 100 pref medium'
PROBE_IN_MAIN = '2606:4700:4700::1111 via fe80::1 dev sipa_eth0 src 2408:1:2:3::5 metric 1024 pref medium'
WIFI = 'default via fe80::2 dev wlan0 metric 50 pref medium'
WIFI_BEHIND = 'default via fe80::2 dev wlan0 metric 2000 pref medium'
CELL = 'default via fe80::1 dev sipa_eth0 metric 1024 pref medium'


class RouterAddress(ShellTest):
    def setUp(self):
        super().setUp()
        source = NDP.read_text()
        self.lib = 'IFACE=sipa_eth0\n' + source[source.index('bearer_prefixes() {'):source.index('\ncase ${1:-} in')]
        # the kernel's answers (ip-full's output), a table's default routes from a file of their own
        self.lib = r'''ip() {
    case "$*" in
        '-6 route get 2606:4700:4700::1111') [ -n "$GET" ] && printf '%s\n' "$GET" ;;
        '-6 route get 2606:4700:4700::1111 fibmatch') [ -n "$MATCH" ] && printf '%s\n' "$MATCH" ;;
        '-6 route show default table '*) cat "$STUBLOG/table-$6" 2>/dev/null; return 0 ;;
        *) return 5 ;;
    esac
}
''' + self.lib
        self.stub('uci', 'echo relay')
        self.stub('logger', ':')

    def published(self, shell, get, match, tables):
        for f in self.tmp.glob('table-*'):
            f.unlink()
        for table, routes in tables.items():
            (self.tmp / f'table-{table}').write_text(''.join(r + '\n' for r in routes))
        r = self.sh(shell, self.lib + "\nprefixes='2408:1:2:3::/64'; router_address", GET=get, MATCH=match,
                    MU300_LAN6_PAUSE=self.tmp / 'no-pause')
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        return r.stdout.split()

    def test_the_default_route_decides_when_the_lookup_matched_a_more_specific_route(self):
        bearer = ['2408:1:2:3::5']
        multipath = 'default metric 20 pref medium\n\tnexthop via fe80::1 dev sipa_eth0 weight 1 \n' \
                    '\tnexthop via fe80::2 dev wlan0 weight 1 '
        cases = {
            # the carrier's resolver at the probe's address (table 530): the main table's best default route decides
            'a joined Wi-Fi holds the default route': (PROBE_IN_530, MATCH_IN_530, {'main': [WIFI, CELL]}, []),
            'the lowest metric, not the first line': (PROBE_IN_530, MATCH_IN_530, {'main': [CELL, WIFI]}, []),
            'the bearer holds it': (PROBE_IN_530, MATCH_IN_530, {'main': [CELL]}, bearer),
            'the Wi-Fi behind the bearer': (PROBE_IN_530, MATCH_IN_530, {'main': [WIFI_BEHIND, CELL]}, bearer),
            # the default routes of the table the lookup matched in, when it has any (as uplink-share's route4)
            "the matched table's own default route, the Wi-Fi's":
                (PROBE_IN_530, MATCH_IN_530, {'530': ['default via fe80::2 dev wlan0 metric 10 pref medium'],
                                              'main': [CELL]}, []),
            "the matched table's own default route, the bearer's":
                (PROBE_IN_530, MATCH_IN_530, {'530': ['default via fe80::1 dev sipa_eth0 metric 10 pref medium'],
                                              'main': [WIFI, CELL]}, bearer),
            'the best default route is not unicast':
                (PROBE_IN_530, MATCH_IN_530, {'main': ['unreachable default dev lo metric 10 pref medium', CELL]}, []),
            'the best default route has several next hops': (PROBE_IN_530, MATCH_IN_530, {'main': [multipath]}, []),
            # a default route only for some sources (the U30 Pro relay's DHCPv6 companion with sourcefilter) carries
            # neither the probe's lookup nor the LAN's traffic from the carrier's addresses
            'a default route only for the uplink\'s own prefix':
                (PROBE_IN_530, MATCH_IN_530,
                 {'main': ['default from 2a0e:5::/64 via fe80::5 dev wlan1 proto static metric 40 pref medium', CELL]},
                 bearer),
            'only default routes for some sources':
                (PROBE_IN_530, MATCH_IN_530,
                 {'main': ['default from 2a0e:5::/64 via fe80::5 dev wlan1 proto static metric 40 pref medium']}, []),
            'no default route at all': (PROBE_IN_530, MATCH_IN_530, {}, []),
            'the matched FIB entry is unknown': (PROBE_IN_530, '', {'main': [CELL]}, []),
            # a more specific route in the main table: its default routes decide as well
            'a more specific route through the bearer, the Wi-Fi the default':
                (PROBE_IN_MAIN, '2606:4700::/32 via fe80::1 dev sipa_eth0 metric 1024 pref medium',
                 {'main': [WIFI, CELL]}, []),
            'a more specific route through the bearer, the bearer the default':
                (PROBE_IN_MAIN, '2606:4700::/32 via fe80::1 dev sipa_eth0 metric 1024 pref medium',
                 {'main': [CELL]}, bearer),
            # no route of its own for the probe: the default route it reaches, as before
            'the lookup reaches the bearer\'s default route': (PROBE_IN_MAIN, CELL, {'main': [CELL]}, bearer),
            'the lookup reaches the Wi-Fi\'s default route':
                ('2606:4700:4700::1111 via fe80::2 dev wlan0 src 2001:db8:77::9 metric 50 pref medium', WIFI,
                 {'main': [WIFI, CELL]}, []),
            'no route': ('', '', {}, []),
        }
        for shell in self.each_shell():
            for what, (get, match, tables, expected) in cases.items():
                with self.subTest(shell=shell, what=what):
                    self.assertEqual(self.published(shell, get, match, tables), expected)

    def test_the_image_has_ip_full(self):
        # the FIB entry (fibmatch) is ip-full's; BusyBox's ip refuses the selector
        self.assertIn(' ip-full ', (TOP / 'openwrt/build-rootfs.sh').read_text())
        self.assertIn('fibmatch', NDP.read_text())


# The same in the kernel, in a network namespace of its own: mu300cell's rules and table 530 as the device has them,
# the real ip (ip-full on the device; the host's iproute2 here, by its path, so that a BusyBox shell does not take its
# own ip applet) and ndp-learn's own publish_address on a br-lan of the namespace.
NETNS = r'''set -e
ip link set lo up
for d in sipa_eth0 wlan0 br-lan; do ip link add "$d" type dummy; ip link set "$d" up; done
ip -6 addr add 2408:1:2:3::5/64 dev sipa_eth0 nodad
ip -6 addr add 2001:db8:77::9/64 dev wlan0 nodad
ip -6 route add default via fe80::1 dev sipa_eth0 metric 1024
ip -6 rule add iif lo lookup main suppress_prefixlength 0 pref 30052
ip -6 rule add iif lo lookup 530 pref 30053
ip -6 route add 2606:4700:4700::1111/128 via fe80::1 dev sipa_eth0 table 530 metric 100
prefixes='2408:1:2:3::/64'
state() {
    publish_address
    echo "$1|$(ip -6 route get 2606:4700:4700::1111 | grep -o 'dev [^ ]*')|$(ip -6 -o addr show dev br-lan scope global |
        awk '{ print $4 }')"
}
state bearer
ip -6 route add default via fe80::2 dev wlan0 metric 50
state wifi
ip -6 route del default via fe80::2 dev wlan0 metric 50
ip -6 route add default via fe80::2 dev wlan0 metric 2000
state wifi-behind
ip -6 route del default via fe80::2 dev wlan0 metric 2000
ip -6 route add default via fe80::2 dev wlan0 metric 50
state wifi-again
ip -6 route del 2606:4700:4700::1111/128 table 530
state wifi-no-resolver
ip -6 route del default via fe80::2 dev wlan0 metric 50
state bearer-no-resolver
'''


@requires('root', 'linux', 'unshare', 'ip', why='a network namespace of its own, with the kernel\'s routes and rules')
class RouterAddressInANetns(ShellTest):
    def test_a_resolver_at_the_probe_does_not_publish_over_a_wifi_default_route(self):
        source = NDP.read_text()
        lib = 'IFACE=sipa_eth0\n' + source[source.index('bearer_prefixes() {'):source.index('\ncase ${1:-} in')]
        code = f'ip() {{ "{shutil.which("ip")}" "$@"; }}\n' + lib + NETNS
        self.stub('uci', 'echo relay')
        self.stub('logger', ':')
        for shell in self.each_shell():
            with self.subTest(shell=shell):
                r = subprocess.run(['unshare', '-n'] + shell + ['-c', code], capture_output=True, text=True,
                                   env=self.env(MU300_LAN6_PAUSE=self.tmp / 'no-pause'), timeout=60)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                # the device's own lookup for the probe goes through the bearer throughout (table 530); the address is
                # on br-lan only while the bearer holds the IPv6 default route
                self.assertEqual(r.stdout.splitlines(), [
                    'bearer|dev sipa_eth0|2408:1:2:3::5/128',
                    'wifi|dev sipa_eth0|',
                    'wifi-behind|dev sipa_eth0|2408:1:2:3::5/128',
                    'wifi-again|dev sipa_eth0|',
                    'wifi-no-resolver|dev wlan0|',
                    'bearer-no-resolver|dev sipa_eth0|2408:1:2:3::5/128',
                ], r.stderr)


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
