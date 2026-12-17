"""wifi-client on OpenWrt, where wpa_passphrase and pkill do not exist, wpa_cli looks for its socket in /var/run (not
/run), dnsmasq is the resolver and netifd owns the radio; and its boot service, which build-rootfs.sh enables. Ubuntu
keeps wpa_passphrase's hash and its own commands. The scripts run on a fake / with stubs for what touches the device.

The sharing with the LAN (internet only, fw4's rules as procd service data): which rules, and when they come and go
against the supplicant, the lease and the address. The stubs stand for ubus, fw4 and nft; what OpenWrt's own fw4 and
nft make of the rules, with packets, is tests/test_wifi_client_sharing.py."""
import ipaddress
import json
import re
import shutil
import subprocess

from helpers import BIN, TOP, ShellTest

INIT = TOP / 'openwrt/overlay/etc/init.d/mu300-wifi-client'
BUILD = TOP / 'openwrt/build-rootfs.sh'
PSKHEX = 'ab' * 32
LOG = 'echo "$(basename "$0") $*" >> "$STUBLOG/events"\n'
PRIVATE4 = ['0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24',
            '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/3']
SET = 'mu300_wifi_client_deny'
# the policy: nothing new from the other network (to the device: rejected, through it: dropped); the LAN out through
# it to the internet (IPv4, NATed) and to nothing on that network or any other special-purpose range
RULES = [
    {'type': 'rule', 'src': '*', 'device': 'wlan0', 'direction': 'in', 'proto': 'all', 'target': 'REJECT'},
    {'type': 'rule', 'src': '*', 'dest': '*', 'device': 'wlan0', 'direction': 'in', 'proto': 'all', 'target': 'DROP'},
    {'type': 'rule', 'src': 'lan', 'dest': '*', 'device': 'wlan0', 'direction': 'out', 'family': 'ipv4', 'proto': 'all',
     'ipset': SET, 'target': 'REJECT'},
    {'type': 'rule', 'src': 'lan', 'dest': '*', 'device': 'wlan0', 'direction': 'out', 'family': 'ipv4', 'proto': 'all',
     'target': 'ACCEPT'},
    {'type': 'rule', 'src': 'lan', 'dest': '*', 'device': 'wlan0', 'direction': 'out', 'proto': 'all', 'target': 'REJECT'},
    {'type': 'nat', 'device': 'wlan0', 'family': 'ipv4', 'proto': 'all', 'target': 'MASQUERADE'},
]
# fw4 and nft as far as wifi-client sees them: "loading" copies the service data procd holds ($STUBLOG/svc) into the
# live ruleset - its rules ($STUBLOG/live.rules, one line each, listed by nft with fw4's "ubus:wifi-client" comment)
# and the set's elements ($STUBLOG/live.set). Flags: fw4-up (loaded), fw4-refuse (nft refuses a reload), fw4-nolan
# (no zone named lan: the LAN's rules are skipped), fw4-nonets (the set without what the lease added)
FWLOAD = """[ -e "$STUBLOG/svc" ] || { rm -f "$STUBLOG/live.rules" "$STUBLOG/live.set"; exit 0; }
only() { if [ -e "$STUBLOG/$1" ]; then shift; "$@"; else cat; fi; }
tr '{' '\\n' < "$STUBLOG/svc" | grep -E '"type":"(rule|nat)"' | only fw4-nolan grep -v '"src":"lan"' > "$STUBLOG/live.rules"
grep -o '"entry":\\[[^]]*' "$STUBLOG/svc" | sed 's/^"entry":\\[//' | tr -d '"' | tr ',' '\\n' |
    only fw4-nonets head -n 9 > "$STUBLOG/live.set"
"""


class OpenWrtWifiClient(ShellTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root'
        for d in ('sys/class/net/wlan0', 'etc/mu300', 'etc/init.d', 'run', 'tmp'):
            (self.root / d).mkdir(parents=True)
        # (not /var/run: the control socket's directory is only a line in the supplicant's configuration)
        text = re.sub(r'(?<![\w/}])(/(?:etc|run|sys|tmp)/)', lambda m: f'{self.root}{m[1]}', (BIN / 'wifi-client').read_text())
        self.wifi = self.tmp / 'wifi-client'
        self.wifi.write_text(text)
        self.wifi.chmod(0o755)
        self.conf = self.root / 'etc/mu300/wifi-client.conf'
        self.dns = self.root / 'tmp/dnsmasq.cfg01411c.d/mu300-wifi-client.conf'
        dnsmasq = self.root / 'etc/init.d/dnsmasq'
        dnsmasq.write_text('#!/bin/sh\n[ "$1" = running ] && { [ -e "$STUBLOG/dnsmasq-up" ]; exit; }\n'
                           'echo "dnsmasq $*" >> "$STUBLOG/events"\n')
        dnsmasq.chmod(0o755)
        self.stub('id', 'echo 0')
        self.stub('sleep', 'exit 0')
        self.stub('rfkill', 'exit 0')
        self.stub('systemctl', LOG)
        self.stub('wifi', LOG)
        self.stub('pgrep', 'exit 1')
        self.stub('iw', 'case "$*" in *info) printf "\\ttype managed\\n" ;;\n'
                  '  *link) [ -e "$STUBLOG/assoc" ] && echo "Connected to 02:00:00:00:00:01 (on wlan0)" || echo "Not connected." ;;\nesac')
        # the supplicant: the configuration it was started with, joined at once unless $STUBLOG/never
        self.stub('wpa_supplicant', LOG + 'cp "$5" "$STUBLOG/used"; : > "$STUBLOG/supplicant"')
        self.stub('wpa_cli', LOG + 'case "$3" in\n'
                  '  status) [ -e "$STUBLOG/supplicant" ] || exit 1\n'
                  '          [ -e "$STUBLOG/never" ] && echo wpa_state=SCANNING || printf "wpa_state=COMPLETED\\nssid=x\\n" ;;\n'
                  '  terminate) [ -e "$STUBLOG/supplicant" ] || exit 1; rm "$STUBLOG/supplicant" ;;\nesac')
        self.stub('udhcpc', LOG + 'exec env interface=wlan0 ip=10.20.30.61 mask=24 router=10.20.30.1 dns="10.20.30.1 10.20.30.2" '
                                  f'"{self.wifi}" bound')
        self.stub('ip', LOG + 'case "$*" in\n'
                  '  "-4 addr add "*" dev wlan0") echo "$4" > "$STUBLOG/addr" ;;\n'
                  '  "-4 addr flush dev wlan0") rm -f "$STUBLOG/addr" ;;\n'
                  '  "-4 -br addr show wlan0") [ ! -e "$STUBLOG/addr" ] || echo "wlan0 UP $(cat "$STUBLOG/addr")" ;;\n'
                  '  "-4 -o addr show dev br-lan") [ ! -e "$STUBLOG/br-lan" ] || cat "$STUBLOG/br-lan" ;;\nesac')
        self.stub('fwload', FWLOAD)
        self.stub('ubus', 'case "$1 $2 $3" in\n'
                  '  "call service set") echo "ubus call service set" >> "$STUBLOG/events"\n'
                  '                      printf "%s\\n" "$4" | tee -a "$STUBLOG/sets" > "$STUBLOG/svc" ;;\n'
                  '  "call service delete") echo "ubus $*" >> "$STUBLOG/events"; [ -e "$STUBLOG/svc" ] || exit 4\n'
                  '                         rm "$STUBLOG/svc" ;;\n'
                  '  *) echo "ubus $*" >> "$STUBLOG/events" ;;\nesac')
        self.stub('fw4', LOG + '[ "$*" = "-q reload" ] && [ -e "$STUBLOG/fw4-up" ] && [ ! -e "$STUBLOG/fw4-refuse" ] || exit 1\n'
                               'fwload')
        self.stub('nft', 'case "$1 $2 $3 $4" in\n'
                  '  "list table inet fw4") [ -e "$STUBLOG/fw4-up" ] || exit 1; echo "table inet fw4 {"\n'
                  '    [ ! -e "$STUBLOG/live.rules" ] || awk \'{ printf "\\t\\tcounter comment \\"!fw4: ubus:wifi-client[*] rule %d\\"\\n", NR }\' "$STUBLOG/live.rules"\n'
                  '    echo "}" ;;\n'
                  '  "delete set inet fw4") echo "nft $*" >> "$STUBLOG/events"; exit 1 ;;\n'
                  '  "get element inet fw4") echo "nft $*" >> "$STUBLOG/events"\n'
                  '    [ "$5" = ' + SET + ' ] && [ -e "$STUBLOG/live.set" ] && grep -qxF "$(echo "$6" | tr -d "{} ")" "$STUBLOG/live.set" ;;\n'
                  '  *) exit 1 ;;\nesac')
        firewall = self.root / 'etc/init.d/firewall'
        firewall.write_text('#!/bin/sh\necho "firewall $*" >> "$STUBLOG/events"\ncase $1 in\n'
                            '  enabled) [ ! -e "$STUBLOG/fw-disabled" ] ;;\n'
                            '  start) [ ! -e "$STUBLOG/fw4-up" ] || exit 1; : > "$STUBLOG/fw4-up"; fwload ;;\n'
                            '  *) exit 1 ;;\nesac\n')
        firewall.chmod(0o755)
        self.stub('uci', LOG + 'case "$*" in\n'
                  '  "-q -X show dhcp.@dnsmasq[0]") printf "dhcp.cfg01411c=dnsmasq\\ndhcp.cfg01411c.local=x\\n" ;;\n'
                  '  *.noresolv) [ -e "$STUBLOG/noresolv" ] && echo 1 || exit 1 ;;\n'
                  '  "-q get network.lan.ipaddr") cat "$STUBLOG/lan-ipaddr" 2>/dev/null || exit 1 ;;\n'
                  '  "-q get network.lan.netmask") cat "$STUBLOG/lan-netmask" 2>/dev/null || exit 1 ;;\n'
                  '  "-q get "*) exit 1 ;;\nesac')

    def fresh(self, openwrt=True, firewall=True):
        for name in ('events', 'used', 'supplicant', 'never', 'noresolv', 'dnsmasq-up', 'addr', 'assoc', 'svc', 'sets',
                     'live.rules', 'live.set', 'fw4-up', 'fw4-refuse', 'fw4-nolan', 'fw4-nonets', 'fw-disabled',
                     'lan-ipaddr', 'lan-netmask', 'br-lan'):
            (self.tmp / name).unlink(missing_ok=True)
        # the firewall is up, as it is for any join but the one at boot
        if firewall:
            (self.tmp / 'fw4-up').touch()
        for path in (self.conf, self.dns, self.root / 'run/mu300-wifi-client.active',
                     self.root / 'run/mu300-wifi-client-had-ap', self.root / 'run/mu300-wifi-client.dhcp.fail'):
            path.unlink(missing_ok=True)
        release = self.root / 'etc/openwrt_release'
        release.write_text("DISTRIB_ID='OpenWrt'\n") if openwrt else release.unlink(missing_ok=True)

    def events(self):
        path = self.tmp / 'events'
        return path.read_text().splitlines() if path.exists() else []

    def connect(self, shell, *args):
        return self.script(shell, self.wifi, 'connect', *args)

    def test_password_without_wpa_passphrase(self):
        self.stub('wpa_passphrase', LOG + 'exit 127')
        for shell in self.each_shell():
            for ssid, password in (('Home', 'plain pass#1'), ('Test "Net" \\back ü', 'pa"ss\\wo rd $x ü\''),
                                   (' "', '  ""# "odd  ')):
                self.fresh()
                r = self.connect(shell, ssid, password)
                self.assertEqual(r.returncode, 0, r.stderr)
                used = (self.tmp / 'used').read_text()
                self.assertIn('ctrl_interface=/var/run/wpa_supplicant\n', used)
                self.assertIn(f'\tssid={ssid.encode().hex()}\n', used)
                self.assertIn(f'\tpsk="{password}"\n', used)
                self.assertFalse([e for e in self.events() if e.startswith('wpa_passphrase')])

    def test_a_password_the_file_cannot_say_is_refused(self):
        # the reader takes a # after an odd number of quotes for a comment, and would join with half the password
        for shell in self.each_shell():
            for password in ('a"b#cdefgh', 'a"b"c"d#ef'):
                self.fresh()
                r = self.connect(shell, 'Home', password)
                self.assertEqual(r.returncode, 1)
                self.assertIn('could not build', r.stderr)
                self.assertFalse((self.tmp / 'used').exists())

    def test_open_network(self):
        for shell in self.each_shell():
            self.fresh()
            r = self.connect(shell, 'Cafe # 1')
            self.assertEqual(r.returncode, 0, r.stderr)
            used = (self.tmp / 'used').read_text()
            self.assertIn(f'\tssid={b"Cafe # 1".hex()}\n\tkey_mgmt=NONE\n', used)
            self.assertNotIn('psk', used)

    def test_the_networks_dns_servers_reach_dnsmasq(self):
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertEqual(self.dns.read_text(), 'server=10.20.30.1\nserver=10.20.30.2\n')
            self.assertEqual(self.events().count('dnsmasq restart'), 1)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse(self.dns.exists())
            self.assertEqual(self.events().count('dnsmasq restart'), 2)
            # at the boot join dnsmasq is not up yet and reads the directory when it starts
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue(self.dns.exists())
            self.assertNotIn('dnsmasq restart', self.events())
            # "noresolv": only the servers the user chose
            self.fresh()
            (self.tmp / 'noresolv').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertFalse(self.dns.exists())

    def test_the_radio_is_kept_and_given_back(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            # netifd deletes a station that is not connected when the Wi-Fi goes down
            self.assertNotIn('wifi down', self.events())
            self.assertIn('uci -q set wireless.@wifi-iface[0].disabled=1', self.events())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse((self.tmp / 'supplicant').exists(), 'the supplicant is still running')
            self.assertIn('uci -q set wireless.@wifi-iface[0].disabled=0', self.events())
            self.assertEqual(self.events()[-1], 'wifi up')
            # a join that fails ends the same way
            self.fresh()
            (self.tmp / 'never').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 1)
            self.assertFalse((self.tmp / 'supplicant').exists())
            self.assertEqual(self.events()[-1], 'wifi up')

    def test_ubuntu_is_unchanged(self):
        self.stub('wpa_passphrase', LOG + f'printf \'network={{\\n\\tssid="%s"\\n\\tpsk={PSKHEX}\\n}}\\n\' "$1"')
        self.stub('resolvectl', LOG)
        self.stub('pkill', LOG + 'case "$*" in *wpa_supplicant*) rm -f "$STUBLOG/supplicant" ;; esac')
        for shell in self.each_shell():
            self.fresh(openwrt=False)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            used = (self.tmp / 'used').read_text()
            self.assertRegex(used, r'\Actrl_interface=\S*/run/wpa_supplicant\nnetwork=')
            self.assertNotIn('/var/run', used)
            self.assertIn(f'psk={PSKHEX}', used)
            self.assertNotIn('password1', used)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            events = self.events()
            self.assertIn('resolvectl dns wlan0 10.20.30.1 10.20.30.2', events)
            self.assertIn('pkill -f wpa_supplicant -B -i wlan0', events)
            self.assertFalse([e for e in events if e.startswith(('uci', 'wifi', 'dnsmasq', 'wpa_cli -i wlan0 terminate'))])
            # and no sharing there: Fusion ships OpenWrt only
            self.assertFalse([e for e in events if e.startswith(('ubus', 'fw4', 'firewall', 'nft'))])

    # ------------------------------------------------------------------------------------- sharing with the LAN
    def sets(self):
        """The service data wifi-client handed to procd, each time."""
        path = self.tmp / 'sets'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def live(self):
        """The rules fw4 has loaded now (the stub's live ruleset): 0 when none."""
        path = self.tmp / 'live.rules'
        return len(path.read_text().splitlines()) if path.exists() else 0

    def assertBefore(self, events, *steps):
        at = [next((i for i, e in enumerate(events) if e.startswith(s)), None) for s in steps]
        self.assertNotIn(None, at, f'{steps} in {events}')
        self.assertEqual(at, sorted(at), f'{steps} out of order in {events}')

    def test_the_rules(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            sets = self.sets()
            self.assertEqual(len(sets), 2)
            for data in sets:
                self.assertEqual(data['name'], 'wifi-client')
                deny, *rules = data['data']['firewall']
                self.assertEqual(rules, RULES)
                self.assertEqual({k: v for k, v in deny.items() if k != 'entry'},
                                 {'type': 'ipset', 'name': SET, 'family': 'ipv4', 'match': ['dest_net']})
            # before the join the special-purpose ranges; from the lease on also its subnet and its router
            self.assertEqual(sets[0]['data']['firewall'][0]['entry'], PRIVATE4)
            self.assertEqual(sets[1]['data']['firewall'][0]['entry'], PRIVATE4 + ['10.20.30.0/24', '10.20.30.1/32'])
            self.assertEqual(self.live(), 6)

    def test_the_denied_ranges_are_everything_but_the_internet(self):
        nets = [ipaddress.ip_network(n) for n in PRIVATE4]
        denied = lambda a: any(ipaddress.ip_address(a) in n for n in nets)
        for a in ('0.1.2.3', '10.20.30.40', '100.64.0.1', '100.127.255.254', '169.254.1.1', '172.16.0.1', '172.31.255.1',
                  '192.0.0.8', '192.168.1.1', '198.18.0.1', '198.19.255.1', '224.0.0.251', '239.255.255.250',
                  '240.0.0.1', '255.255.255.255'):
            self.assertTrue(denied(a), a)
            self.assertTrue(not ipaddress.ip_address(a).is_global or ipaddress.ip_address(a).is_multicast, a)
        for a in ('1.1.1.1', '8.8.8.8', '114.114.114.114', '223.5.5.5', '100.63.255.255', '100.128.0.1', '172.32.0.1',
                  '192.169.0.1', '198.20.0.1', '223.255.255.255'):
            self.assertFalse(denied(a), a)

    def test_the_rules_are_up_before_the_supplicant_and_the_subnet_before_the_address(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            events = self.events()
            first = events.index('ubus call service set')
            second = events.index('ubus call service set', first + 1)
            self.assertLess(events.index('fw4 -q reload'), events.index('wpa_supplicant -B -i wlan0 -c ' +
                                                                         str(self.root / 'run/mu300-wifi-client.conf')))
            self.assertLess(events.index('wpa_supplicant -B -i wlan0 -c ' + str(self.root / 'run/mu300-wifi-client.conf')),
                            second)
            # checked in fw4's live set, and only then the address
            self.assertBefore(events[second:], 'fw4 -q reload', 'nft get element inet fw4 ' + SET + ' { 10.20.30.0/24 }',
                              'nft get element inet fw4 ' + SET + ' { 10.20.30.1/32 }', 'ip -4 addr add 10.20.30.61/24')

    def test_the_boot_join_starts_the_firewall(self):
        # S15, before the firewall's own S19: fw4 is not loaded yet
        for shell in self.each_shell():
            self.fresh(firewall=False)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertBefore(self.events(), 'fw4 -q reload', 'firewall enabled', 'firewall start', 'wpa_supplicant')
            self.assertEqual(self.live(), 6)

    def test_without_the_rules_there_is_no_join(self):
        for shell in self.each_shell():
            for flag, firewall in (('fw-disabled', False), ('fw4-refuse', True), ('fw4-nolan', True)):
                self.fresh(firewall=firewall)
                (self.tmp / flag).touch()
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 1, flag)
                self.assertIn('would not take the rules for wlan0', r.stderr)
                events = self.events()
                self.assertFalse([e for e in events if e.startswith('wpa_supplicant')], flag)
                self.assertFalse((self.tmp / 'svc').exists(), flag)
                self.assertEqual(events[-1], 'wifi up', flag)

    def test_a_subnet_fw4_did_not_take_gets_no_address(self):
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'fw4-nonets').touch()
            r = self.connect(shell, 'Home', 'password1')
            self.assertEqual(r.returncode, 1)
            self.assertIn('but the firewall (fw4) would not take the rules for its network (10.20.30.0/24)', r.stderr)
            events = self.events()
            self.assertFalse([e for e in events if e.startswith('ip -4 addr add')])
            self.assertFalse([e for e in events if e.startswith('ip -4 route')])
            self.assertFalse((self.tmp / 'supplicant').exists())
            self.assertFalse((self.tmp / 'svc').exists())
            self.assertFalse(self.root.joinpath('run/mu300-wifi-client.dhcp.fail').exists())
            self.assertEqual(events[-1], 'wifi up')

    def test_the_rules_go_once_the_radio_has_left(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            events = self.events()[done:]
            # (and the set the reload leaves behind, empty)
            self.assertBefore(events, 'wpa_cli -i wlan0 terminate', 'ip -4 addr flush dev wlan0',
                              'ubus call service delete', 'fw4 -q reload', 'nft delete set inet fw4 ' + SET, 'wifi up')
            self.assertEqual(self.live(), 0)
            # still associated (the supplicant would not go): the rules stay, and it says so
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            (self.tmp / 'assoc').touch()
            done = len(self.events())
            r = self.script(shell, self.wifi, 'disconnect')
            self.assertIn('still on the network', r.stderr)
            self.assertNotIn('ubus call service delete {"name":"wifi-client"}', self.events()[done:])
            self.assertEqual(self.live(), 6)
            # nothing was shared: no reload for it (the boot join's first stop_client, before the firewall is up)
            self.fresh(firewall=False)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse([e for e in self.events() if e.startswith('fw4')])

    def test_the_lease_decides_the_subnet(self):
        cases = (('10.20.30.61', '24', '10.20.30.1', ['10.20.30.0/24', '10.20.30.1/32']),
                 ('198.51.100.77', '23', '198.51.101.1 198.51.100.2', ['198.51.100.0/23', '198.51.101.1/32',
                                                                       '198.51.100.2/32']),
                 ('203.0.113.9', '32', '203.0.113.1', ['203.0.113.9/32', '203.0.113.1/32']),
                 ('192.168.7.130', '25', '', ['192.168.7.128/25']),
                 ('255.255.255.254', '31', '', ['255.255.255.254/31']),
                 ('8.8.4.4', '0', '', ['0.0.0.0/0']))
        for shell in self.each_shell():
            for ip, mask, router, nets in cases:
                self.fresh()
                r = self.script(shell, self.wifi, 'bound', interface='wlan0', ip=ip, mask=mask, router=router)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.sets()[-1]['data']['firewall'][0]['entry'], PRIVATE4 + nets, ip)
                self.assertIn(f'ip -4 addr add {ip}/{mask} dev wlan0', self.events())
            # what is not an address is not shared, nor applied
            for ip, mask, router in (('10.20.30', '24', ''), ('10.20.30.300', '24', ''), ('10.20.30.61', '33', ''),
                                     ('10.20.30.61', '24', '10.20.30.1 x'), ('10.20.30.61', '2 4', '')):
                self.fresh()
                r = self.script(shell, self.wifi, 'bound', interface='wlan0', ip=ip, mask=mask, router=router)
                self.assertEqual(self.sets(), [], (ip, mask, router))
                self.assertFalse([e for e in self.events() if e.startswith('ip -4 addr add')], (ip, mask, router))
                self.assertTrue(self.root.joinpath('run/mu300-wifi-client.dhcp.fail').exists())

    def test_a_network_on_the_lans_addresses_is_not_joined(self):
        # the lease is 10.20.30.61/24
        cases = ((('10.20.30.1', '255.255.255.0', None), '10.20.30.1/24'),
                 (('10.20.0.1/16', None, None), '10.20.0.1/16'),             # (OpenWrt's list form, with the length)
                 (('10.20.30.200', '255.255.255.128', None), '10.20.30.200/25'),
                 (('192.168.77.1', '255.255.255.0', '10.20.30.1/24'), '10.20.30.1/24'),  # br-lan, not applied yet
                 (('192.168.77.1', '255.255.255.0', '192.168.77.1/24'), None),
                 (('10.20.31.1', '255.255.255.0', None), None),
                 ((None, None, None), None))
        for shell in self.each_shell():
            for (ipaddr, netmask, live), lan in cases:
                self.fresh()
                for name, value in (('lan-ipaddr', ipaddr), ('lan-netmask', netmask)):
                    if value:
                        (self.tmp / name).write_text(value + '\n')
                if live:
                    (self.tmp / 'br-lan').write_text(f'5: br-lan    inet {live} brd 10.20.30.255 scope global br-lan\n')
                r = self.connect(shell, 'Home', 'password1')
                if lan is None:
                    self.assertEqual(r.returncode, 0, (ipaddr, netmask, live, r.stderr))
                    continue
                self.assertEqual(r.returncode, 1, (ipaddr, netmask, live))
                self.assertIn(f"joined Home but it uses 10.20.30.0/24, which overlaps this device's own LAN ({lan})",
                              r.stderr)
                self.assertFalse([e for e in self.events() if e.startswith('ip -4 addr add')])
                self.assertEqual(len(self.sets()), 1, 'only the rules before the join')
                self.assertFalse((self.tmp / 'svc').exists())
                self.assertEqual(self.events()[-1], 'wifi up')

    def test_status_says_what_fw4_has(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertIn('sharing     the USB clients reach the internet through it, nothing else on that network\n',
                          self.script(shell, self.wifi, 'status').stdout)
            # a firewall restart without the service data (fw4 flush, say) loses the rules
            (self.tmp / 'live.rules').unlink()
            self.assertIn('sharing     not shared: fw4 does not have the rules for wlan0',
                          self.script(shell, self.wifi, 'status').stdout)


class OpenWrtBootJoin(ShellTest):
    def test_the_image_has_the_tool_and_enables_the_service(self):
        build = BUILD.read_text()
        self.assertRegex(build, r'(?m)^apk_retry add (?:[^\n]*\\\n)*[^\n]*\bwpa-cli\b')
        # the build's own loop makes the link: a comment after START=15 ended up in its name
        loop = re.search(r'(?ms)^for s in (mu300-accounts .*?); do\n.*?^done$', build)
        self.assertIn('mu300-wifi-client', loop[1].split())
        for shell in self.each_shell():
            root = self.tmp / 'image'
            shutil.rmtree(root, ignore_errors=True)
            (root / 'etc/rc.d').mkdir(parents=True)
            (root / 'etc/init.d').mkdir()
            shutil.copy(INIT, root / 'etc/init.d')
            r = subprocess.run(shell + ['-c', loop[0].replace(loop[1], 'mu300-wifi-client')], cwd=root,
                               env=self.env(R=root), capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([p.name for p in (root / 'etc/rc.d').iterdir()], ['S15mu300-wifi-client'])

    def test_waits_for_the_radio_and_starts_the_systems_supplicant_first(self):
        root = self.tmp / 'root'
        (root / 'etc/mu300').mkdir(parents=True)
        (root / 'net').mkdir()
        conf = root / 'etc/mu300/wifi-client.conf'
        # the driver brings wlan0 with the third look
        self.stub('sleep', 'echo sleep >> "$STUBLOG/events"; '
                           f'[ "$(grep -c sleep "$STUBLOG/events")" -lt 3 ] || mkdir -p "{root}/net/wlan0"')
        for name in ('wpad', 'wifi-client', 'ubus'):
            self.stub(name, LOG)
        script = INIT.read_text().replace('/etc/mu300/', f'{root}/etc/mu300/').replace('/sys/class/net/', f'{root}/net/')
        script = script.replace('/etc/init.d/wpad', 'wpad').replace('/opt/mu300/bin/wifi-client', 'wifi-client')
        for shell in self.each_shell():
            if shell[-1] == 'sh' and len(shell) > 1:
                continue   # busybox sh can run its own sleep applet instead of the stub
            (self.tmp / 'events').unlink(missing_ok=True)
            shutil.rmtree(root / 'net/wlan0', ignore_errors=True)
            conf.write_text('SSID=Home\nENABLE=0\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            self.assertFalse((self.tmp / 'events').exists())
            conf.write_text('SSID=Home\nENABLE=1\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            self.assertEqual((self.tmp / 'events').read_text().splitlines(),
                             ['sleep'] * 3 + ['wpad start', 'ubus -t 10 wait_for wpa_supplicant', 'wifi-client up'])


if __name__ == '__main__':
    import unittest
    unittest.main()
