"""wifi-client on OpenWrt, where wpa_passphrase and pkill do not exist, wpa_cli looks for its socket in /var/run (not
/run), dnsmasq is the resolver and netifd owns the radio; and its boot service, which build-rootfs.sh enables. Ubuntu
keeps wpa_passphrase's hash and its own commands. The scripts run on a fake / with stubs for what touches the device.

The sharing with the LAN (internet only: wlan0 in fw4's wan zone, and deny rules of its own as procd service data):
which rules, and when they come and go against the supplicant, the lease and the address; the lease renewed and
followed, and the link events; one wifi-client at a time; the hotspot given back only when it was on. IPv6: wlan0 takes
the network's RA, its prefixes go into the rules, and without it the LAN's IPv6 is paused (staged, never committed). The stubs stand
for uci, ubus, fw4 and nft; what OpenWrt's own fw4 and nft make of it, with packets, is
tests/test_wifi_client_sharing.py."""
import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
import time

from helpers import BIN, TOP, ShellTest

INIT = TOP / 'openwrt/overlay/etc/init.d/mu300-wifi-client'
BUILD = TOP / 'openwrt/build-rootfs.sh'
PSKHEX = 'ab' * 32
LOG = 'echo "$(basename "$0") $*" >> "$STUBLOG/events"\n'
PRIVATE4 = ['0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24',
            '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/3']
SET = 'mu300_wifi_client_deny'
SET6 = 'mu300_wifi_client_deny6'
SPECIAL6 = ['::/127', '::ffff:0:0/96', '64:ff9b::/96', '64:ff9b:1::/48', '100::/64', '2001:db8::/32', '3fff::/20',
            '5f00::/16', 'fc00::/7', 'fe80::/10', 'ff00::/8']
# the policy on top of the wan zone: nothing new from the other network (to the device: rejected, through it: dropped);
# out through it, from any zone, nothing on that network or any other special-purpose IPv4 range, and no IPv6. No
# ACCEPT and no NAT: the wan zone, the user's forwardings and rules and fw4's own checks decide what may go out.
RULES = [
    {'type': 'rule', 'src': '*', 'device': 'wlan0', 'direction': 'in', 'family': 'ipv6', 'proto': 'icmp',
     'icmp_type': ['133', '134', '135', '136', '137'], 'target': 'ACCEPT'},
    {'type': 'rule', 'src': '*', 'device': 'wlan0', 'direction': 'in', 'proto': 'all', 'target': 'REJECT'},
    {'type': 'rule', 'src': '*', 'dest': '*', 'device': 'wlan0', 'direction': 'in', 'proto': 'all', 'target': 'DROP'},
    {'type': 'rule', 'src': '*', 'dest': '*', 'device': 'wlan0', 'direction': 'out', 'proto': 'all', 'family': 'ipv4',
     'ipset': SET, 'target': 'REJECT'},
    {'type': 'rule', 'src': '*', 'dest': '*', 'device': 'wlan0', 'direction': 'out', 'proto': 'all', 'family': 'ipv6',
     'target': 'REJECT'},
]
# once the network's IPv6 prefixes are known: IPv6 out to them and the special ranges, not all of it
RULES6 = RULES[:-1] + [{'type': 'rule', 'src': '*', 'dest': '*', 'device': 'wlan0', 'direction': 'out', 'proto': 'all',
                        'family': 'ipv6', 'ipset': SET6, 'target': 'REJECT'}]
ZONE_ADD = 'uci -q add_list firewall.@zone[1].device=wlan0'
ZONE_DEL = 'uci -q del_list firewall.@zone[1].device=wlan0'
JOB = '[ ! -e "$STUBLOG/leave-job" ] || /bin/sleep 3 </dev/null >/dev/null 2>&1 &\n'
# fw4 and nft as far as wifi-client sees them: "loading" copies the service data procd holds ($STUBLOG/svc) into the
# live ruleset - its rules ($STUBLOG/live.rules, one line each, listed by nft with fw4's "ubus:wifi-client" comment),
# the set's elements ($STUBLOG/live.set) - and the wan zone's devices from the configuration ($STUBLOG/zone-devices,
# into $STUBLOG/live.wan). Flags: fw4-up (loaded), fw4-refuse (nft refuses a reload), fw4-nonets (the set without what
# the lease added), fw4-nowan (the zone's devices not rendered)
FWLOAD = """only() { if [ -e "$STUBLOG/$1" ]; then shift; "$@"; else cat; fi; }
if [ -e "$STUBLOG/zone-devices" ] && [ ! -e "$STUBLOG/fw4-nowan" ]; then
    cp "$STUBLOG/zone-devices" "$STUBLOG/live.wan"
else rm -f "$STUBLOG/live.wan"; fi
[ -e "$STUBLOG/svc" ] || { rm -f "$STUBLOG/live.rules" "$STUBLOG/live.set"; exit 0; }
tr '{' '\\n' < "$STUBLOG/svc" | grep -E '"type":"(rule|nat)"' > "$STUBLOG/live.rules"
grep -o '"entry":\\[[^]]*' "$STUBLOG/svc" | sed 's/^"entry":\\[//' | tr -d '"' | tr ',' '\\n' |
    only fw4-nonets head -n 9 > "$STUBLOG/live.set"
"""
# uci as wifi-client uses it. The firewall has zones lan and wan (no-wan-zone: no wan), the wan zone's devices are
# $STUBLOG/zone-devices; the hotspot is the first wifi-iface on radio0, its saved "disabled" $STUBLOG/ap-disabled
# (missing: on); network.lan from lan-ipaddr and lan-netmask
UCI = LOG + """case "$*" in
  "-q -X show dhcp.@dnsmasq[0]") printf "dhcp.cfg01411c=dnsmasq\\ndhcp.cfg01411c.local=x\\n" ;;
  *.noresolv) [ -e "$STUBLOG/noresolv" ] && echo 1 || exit 1 ;;
  "-q get network.lan.ipaddr") cat "$STUBLOG/lan-ipaddr" 2>/dev/null || exit 1 ;;
  "-q get network.lan.netmask") cat "$STUBLOG/lan-netmask" 2>/dev/null || exit 1 ;;
  "-q show firewall") echo "firewall.@defaults[0]=defaults"; echo "firewall.@zone[0]=zone"
                      echo "firewall.@zone[0].name='lan'"
                      [ -e "$STUBLOG/no-wan-zone" ] || { echo "firewall.@zone[1]=zone"; echo "firewall.@zone[1].name='wan'"; } ;;
  "-q get firewall.@zone[1].device") [ -s "$STUBLOG/zone-devices" ] || exit 1; tr '\\n' ' ' < "$STUBLOG/zone-devices"; echo ;;
  "-q add_list firewall.@zone[1].device="*) echo "${3#*=}" >> "$STUBLOG/zone-devices" ;;
  "-q del_list firewall.@zone[1].device="*) grep -vxF "${3#*=}" "$STUBLOG/zone-devices" > "$STUBLOG/zone-devices.new"
                                           mv "$STUBLOG/zone-devices.new" "$STUBLOG/zone-devices" ;;
  "-q get wireless.@wifi-iface[0].device") echo radio0 ;;
  "-q get wireless.@wifi-iface[0].disabled") cat "$STUBLOG/ap-disabled" 2>/dev/null || exit 1 ;;
  "-q set wireless.@wifi-iface[0].disabled="*) echo "${3#*=}" > "$STUBLOG/ap-disabled" ;;
  "-q get dhcp.lan."*) k=${3#dhcp.lan.}
                      if [ -e "$STUBLOG/staged.$k" ]; then v=$(cat "$STUBLOG/staged.$k"); [ "$v" != "<deleted>" ] || exit 1; echo "$v"
                      else cat "$STUBLOG/dhcp.$k" 2>/dev/null || exit 1; fi ;;
  "-q set dhcp.lan."*) kv=${3#dhcp.lan.}; echo "${kv#*=}" > "$STUBLOG/staged.${kv%%=*}" ;;
  "-q delete dhcp.lan."*) echo "<deleted>" > "$STUBLOG/staged.${3#dhcp.lan.}" ;;
  "-q revert dhcp.lan."*) rm -f "$STUBLOG/staged.${3#dhcp.lan.}" ;;
  "-q commit dhcp"|"commit dhcp") for f in "$STUBLOG"/staged.*; do
                      [ -e "$f" ] || continue; k=${f##*/staged.}; v=$(cat "$f"); rm -f "$f"
                      if [ "$v" = "<deleted>" ]; then rm -f "$STUBLOG/dhcp.$k"; else echo "$v" > "$STUBLOG/dhcp.$k"; fi
                  done ;;
  "-q get "*) exit 1 ;;
esac"""


class OpenWrtWifiClient(ShellTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root'
        for d in ('sys/class/net/wlan0', 'etc/mu300', 'etc/init.d', 'run', 'tmp', 'proc/sys/net/ipv6/conf/wlan0'):
            (self.root / d).mkdir(parents=True)
        self.v6conf = self.root / 'proc/sys/net/ipv6/conf/wlan0'
        self.lan6 = self.root / 'etc/mu300/wifi-client-lan6'
        odhcpd = self.root / 'etc/init.d/odhcpd'
        odhcpd.write_text('#!/bin/sh\necho "odhcpd $*" >> "$STUBLOG/events"\n')
        odhcpd.chmod(0o755)
        # (not /var/run: the control socket's directory is only a line in the supplicant's configuration)
        text = re.sub(r'(?<![\w/}])(/(?:etc|run|sys|tmp|proc)/)', lambda m: f'{self.root}{m[1]}', (BIN / 'wifi-client').read_text())
        self.wifi = self.tmp / 'wifi-client'
        self.wifi.write_text(text)
        self.wifi.chmod(0o755)
        self.conf = self.root / 'etc/mu300/wifi-client.conf'
        self.dns = self.root / 'tmp/dnsmasq.cfg01411c.d/mu300-wifi-client.conf'
        self.lock = self.root / 'run/mu300-wifi-client.lock'
        self.flag = self.root / 'etc/mu300/wifi-client-had-ap'
        self.zone_flag = self.root / 'etc/mu300/wifi-client-wan-zone'
        dnsmasq = self.root / 'etc/init.d/dnsmasq'
        dnsmasq.write_text('#!/bin/sh\n[ "$1" = running ] && { [ -e "$STUBLOG/dnsmasq-up" ]; exit; }\n'
                           'echo "dnsmasq $*" >> "$STUBLOG/events"\n' + JOB)
        dnsmasq.chmod(0o755)
        self.stub('id', 'echo 0')
        self.stub('sleep', 'exit 0')
        self.stub('rfkill', 'exit 0')
        self.stub('systemctl', LOG)
        self.stub('wifi', LOG + JOB)
        self.stub('logger', LOG)
        self.stub('pgrep', 'exit 1')
        # OpenWrt has no pkill (and the host's would kill other processes that match)
        self.stub('pkill', 'exit 127')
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
                  '  "-4 route show default") cat "$STUBLOG/routes" 2>/dev/null ;;\n'
                  '  "-6 addr show dev wlan0 scope global") cat "$STUBLOG/v6addr" 2>/dev/null ;;\n'
                  '  "-6 route show default dev wlan0") cat "$STUBLOG/v6default" 2>/dev/null ;;\n'
                  '  "-6 route show dev wlan0") cat "$STUBLOG/v6routes" "$STUBLOG/v6default" 2>/dev/null ;;\n'
                  '  "-6 addr flush dev wlan0 scope global") rm -f "$STUBLOG/v6addr" "$STUBLOG/v6routes" ;;\n'
                  '  "-6 route del default dev wlan0") [ -e "$STUBLOG/v6default" ] || exit 1; rm "$STUBLOG/v6default" ;;\n'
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
        self.stub('fw4', LOG + JOB + '[ "$*" = "-q reload" ] && [ -e "$STUBLOG/fw4-up" ] && [ ! -e "$STUBLOG/fw4-refuse" ] || '
                                     'exit 1\nfwload')
        self.stub('nft', 'case "$1 $2 $3 $4" in\n'
                  '  "list table inet fw4") [ -e "$STUBLOG/fw4-up" ] || exit 1; echo "table inet fw4 {"\n'
                  '    [ ! -e "$STUBLOG/live.rules" ] || awk \'{ printf "\\t\\tcounter comment \\"!fw4: ubus:wifi-client[*] rule %d\\"\\n", NR }\' "$STUBLOG/live.rules"\n'
                  '    echo "}" ;;\n'
                  '  "list chain inet fw4") [ -e "$STUBLOG/fw4-up" ] || exit 1\n'
                  '    if [ "$5" = srcnat_wan ]; then echo "meta nfproto ipv4 masquerade"\n'
                  '      [ -e "$STUBLOG/no-masq6" ] || echo "meta nfproto ipv6 masquerade"; exit 0; fi\n'
                  '    [ "$5" = input ] || exit 1\n'
                  '    echo "chain input {"; echo "  iifname \\"br-lan\\" jump input_lan"\n'
                  '    [ ! -e "$STUBLOG/live.wan" ] || printf "  iifname { \\"sipa_eth0\\", %s } jump input_wan\\n" '
                  '"$(sed \'s/.*/"&"/\' "$STUBLOG/live.wan" | paste -sd, -)"\n'
                  '    echo "}" ;;\n'
                  '  "delete set inet fw4") echo "nft $*" >> "$STUBLOG/events"; exit 1 ;;\n'
                  '  "get element inet fw4") echo "nft $*" >> "$STUBLOG/events"\n'
                  '    case "$5" in ' + SET + '|' + SET6 + ') ;; *) exit 1 ;; esac\n'
                  '    [ -e "$STUBLOG/live.set" ] && grep -qxF "$(echo "$6" | tr -d "{} ")" "$STUBLOG/live.set" ;;\n'
                  '  *) exit 1 ;;\nesac')
        firewall = self.root / 'etc/init.d/firewall'
        firewall.write_text('#!/bin/sh\necho "firewall $*" >> "$STUBLOG/events"\ncase $1 in\n'
                            '  enabled) [ ! -e "$STUBLOG/fw-disabled" ] ;;\n'
                            '  start) [ ! -e "$STUBLOG/fw4-up" ] || exit 1; : > "$STUBLOG/fw4-up"; fwload\n'
                            '         [ ! -e "$STUBLOG/leave-job" ] || /bin/sleep 3 </dev/null >/dev/null 2>&1 & ;;\n'
                            '  *) exit 1 ;;\nesac\n')
        firewall.chmod(0o755)
        self.stub('uci', UCI)

    def fresh(self, openwrt=True, firewall=True):
        for name in ('events', 'used', 'supplicant', 'never', 'noresolv', 'dnsmasq-up', 'addr', 'assoc', 'svc', 'sets',
                     'live.rules', 'live.set', 'live.wan', 'fw4-up', 'fw4-refuse', 'fw4-nonets', 'fw4-nowan',
                     'fw-disabled', 'no-wan-zone', 'zone-devices', 'ap-disabled', 'lan-ipaddr', 'lan-netmask', 'br-lan',
                     'routes', 'leave-job', 'v6addr', 'v6default', 'v6routes', 'no-masq6', 'dhcp.ra', 'dhcp.ra_lifetime',
                     'staged.ra', 'staged.ra_lifetime'):
            (self.tmp / name).unlink(missing_ok=True)
        # the firewall is up, as it is for any join but the one at boot
        if firewall:
            (self.tmp / 'fw4-up').touch()
        for path in (self.conf, self.dns, self.flag, self.zone_flag, self.lan6, *(self.root / 'run').iterdir()):
            path.unlink(missing_ok=True)
        # the images' LAN: the carrier's RA relayed; wlan0's IPv6 settings as the kernel has them
        (self.tmp / 'dhcp.ra').write_text('relay\n')
        for k, v in (('accept_ra', '0'), ('autoconf', '1'), ('ra_defrtr_metric', '1024')):
            (self.v6conf / k).write_text(v + '\n')
        release = self.root / 'etc/openwrt_release'
        release.write_text("DISTRIB_ID='OpenWrt'\n") if openwrt else release.unlink(missing_ok=True)

    def env(self, **extra):
        # no grace timer in the background: the tests send its deadline themselves
        return super().env(**{'MU300_WIFI_V6_WAIT': 'manual', **extra})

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
        # the reader takes a # after an odd number of quotes for a comment, and would join with half the password;
        # refused, like one that is too short, before anything is touched: the hotspot stays as it is
        for shell in self.each_shell():
            for password, why in (('a"b#cdefgh', 'could not build'), ('a"b"c"d#ef', 'could not build'),
                                  ('short', 'at least 8 characters')):
                self.fresh()
                r = self.connect(shell, 'Home', password)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
                self.assertFalse((self.tmp / 'used').exists())
                self.assertFalse([e for e in self.events() if e.startswith(('uci -q set wireless', 'wpa_cli', 'ubus'))])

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

    def test_a_hotspot_switched_off_stays_off(self):
        # On OpenWrt the hotspot counted as on whatever its setting (the processes of wpad always run, and the check
        # ended in "is_openwrt ||"), so leaving, and every failed join, switched on a hotspot the user had switched off
        for shell in self.each_shell():
            for leave in ('disconnect', 'forget', 'failed join', 'no address'):
                self.fresh()
                (self.tmp / 'ap-disabled').write_text('1\n')
                if leave == 'failed join':
                    (self.tmp / 'never').touch()
                if leave == 'no address':
                    (self.tmp / 'fw4-nonets').touch()
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 0 if leave in ('disconnect', 'forget') else 1, r.stderr)
                if r.returncode == 0:
                    self.assertEqual(self.script(shell, self.wifi, leave).returncode, 0)
                events = self.events()
                self.assertFalse([e for e in events if e.startswith(('wifi', 'uci -q set wireless'))], (leave, events))
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')
                self.assertFalse(self.flag.exists())
                self.assertIn('mode        off', self.script(shell, self.wifi, 'status').stdout)

    def test_the_hotspot_comes_back_after_a_reboot_in_between(self):
        # the setting that keeps netifd off the radio is saved, so the boot join after a reboot finds the hotspot off -
        # by wifi-client's doing: leaving gives it back all the same
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue(self.flag.exists())
            for path in (self.root / 'run').iterdir():   # the reboot: /run is gone, the radio a station again
                path.unlink()
            (self.tmp / 'supplicant').unlink()
            (self.tmp / 'addr').unlink()
            self.assertEqual(self.script(shell, self.wifi, 'up').returncode, 0)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertEqual(self.events()[-3:], ['uci -q set wireless.@wifi-iface[0].disabled=0', 'uci -q commit wireless',
                                                  'wifi up'])
            self.assertFalse(self.flag.exists())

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
            # the hotspot service back as before
            self.assertEqual(events[-1], 'systemctl start mu300-hotspot')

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
                deny, deny6, *rules = data['data']['firewall']
                self.assertEqual(rules, RULES)
                self.assertEqual({k: v for k, v in deny.items() if k != 'entry'},
                                 {'type': 'ipset', 'name': SET, 'family': 'ipv4', 'match': ['dest_net']})
                self.assertEqual(deny6, {'type': 'ipset', 'name': SET6, 'family': 'ipv6', 'match': ['dest_net'],
                                         'entry': SPECIAL6})
            # before the join the special-purpose ranges; from the lease on also its subnet and its router
            self.assertEqual(sets[0]['data']['firewall'][0]['entry'], PRIVATE4)
            self.assertEqual(sets[1]['data']['firewall'][0]['entry'], PRIVATE4 + ['10.20.30.0/24', '10.20.30.1/32'])
            self.assertEqual(self.live(), 5)

    def test_wlan0_is_in_the_wan_zone_while_joined(self):
        # as the original: the LAN reaches it through the user's lan->wan forwarding, rules and fw4's own checks, as
        # mobile data. Out again once the radio has left, in the same reload as the rules: a hotspot in a network of its
        # own (wlan0 the device fw4 sees, not a port of br-lan) would otherwise belong to the wan zone for good
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            events = self.events()
            self.assertEqual(events.count(ZONE_ADD), 1)
            self.assertBefore(events, ZONE_ADD, 'uci -q commit firewall', 'ubus call service set', 'fw4 -q reload',
                              'wpa_supplicant')
            self.assertEqual((self.tmp / 'zone-devices').read_text(), 'wlan0\n')
            self.assertTrue(self.zone_flag.exists())
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            events = self.events()[done:]
            self.assertEqual((self.tmp / 'zone-devices').read_text(), '', 'out of the zone')
            self.assertBefore(events, 'ubus call service delete', ZONE_DEL, 'uci -q commit firewall', 'fw4 -q reload',
                              'wifi up')
            self.assertEqual(events.count('fw4 -q reload'), 1, 'one reload for both')
            self.assertFalse(self.zone_flag.exists())
            # still on the network: it stays
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            (self.tmp / 'assoc').touch()
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 1)
            self.assertEqual((self.tmp / 'zone-devices').read_text(), 'wlan0\n')
            # a zone with devices of its own keeps them; an entry for wlan0 the user made stays theirs
            for before in ('wwan0\n', 'wlan0\n'):
                self.fresh()
                (self.tmp / 'zone-devices').write_text(before)
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                self.assertEqual((self.tmp / 'zone-devices').read_text(), before)
            # nothing was shared, the firewall not loaded (the boot join's first stop_client): no reload
            self.fresh(firewall=False)
            (self.tmp / 'zone-devices').write_text('wlan0\n')
            self.zone_flag.touch()
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertEqual((self.tmp / 'zone-devices').read_text(), '')
            self.assertFalse([e for e in self.events() if e.startswith('fw4')])

    def test_nothing_started_under_the_lock_keeps_it(self):
        # fw4 runs the includes of extensions (OpenClash's leaves "check_core_status &" behind), and init scripts and
        # "wifi up" can leave jobs too: none of them may inherit the lock's descriptor, or wifi-client's next command,
        # its lease handler and its link events wait for them
        if not shutil.which('flock'):
            self.skipTest('no flock')
        free = lambda: subprocess.run(['flock', '-n', str(self.lock), 'true']).returncode == 0
        lease = dict(interface='wlan0', ip='192.0.2.70', mask='24', router='192.0.2.1', dns='192.0.2.1')
        for shell in self.each_shell():
            for firewall in (True, False):
                self.fresh(firewall=firewall)
                (self.tmp / 'dnsmasq-up').touch()
                (self.tmp / 'leave-job').touch()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                self.assertTrue(free(), 'held after connect')
                self.assertEqual(self.script(shell, self.wifi, 'bound', **lease).returncode, 0)
                self.assertTrue(free(), 'held after a lease change')
                self.assertEqual((self.tmp / 'addr').read_text(), '192.0.2.70/24\n')
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                self.assertTrue(free(), 'held after disconnect')
                self.assertIn('wifi up', self.events())

    def test_only_a_join_starts_the_firewall(self):
        # the user stopped the firewall while joined: a changed lease (or the link back) does not start it again - no
        # address without the rules - while a join does (the boot join, before the firewall's own start)
        lease = dict(interface='wlan0', ip='192.0.2.70', mask='24', router='192.0.2.1', dns='192.0.2.1')
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            for name in ('fw4-up', 'live.rules', 'live.set', 'live.wan'):
                (self.tmp / name).unlink()
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'bound', **lease).returncode, 1)
            events = self.events()[done:]
            self.assertNotIn('firewall start', events)
            self.assertFalse((self.tmp / 'fw4-up').exists())
            self.assertFalse((self.tmp / 'addr').exists())
            self.assertIn('logger -t wifi-client new address from the network, not used: the firewall (fw4) would not take '
                          'the rules for its network (192.0.2.0/24)', events)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue((self.tmp / 'fw4-up').exists())

    def test_mobile_datas_route_is_not_replaced(self):
        # "route replace" keys on the metric: a wan at the Wi-Fi's 50 would lose its default route to the Wi-Fi's, and
        # have none once the Wi-Fi goes. Refused, with the reason; another metric joins
        for shell in self.each_shell():
            for routes, metric, refused in (('default dev sipa_eth0 proto static scope link metric 50\n', None, True),
                                            ('default dev sipa_eth0 proto static scope link metric 100\n', None, False),
                                            ('default dev sipa_eth0 proto static scope link metric 100\n', '100', True),
                                            ('default via 192.0.2.1 dev eth1 proto static\n', '0', True)):
                self.fresh()
                (self.tmp / 'routes').write_text(routes)
                if metric:
                    self.conf.write_text(f'SSID=Home\nPSK=password1\nENABLE=1\nMETRIC={metric}\n')
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 1 if refused else 0, (routes, metric, r.stderr))
                events = self.events()
                self.assertEqual(bool([e for e in events if e.startswith('ip -4 route replace')]), not refused)
                if refused:
                    dev = routes.split(' dev ')[1].split()[0]
                    self.assertIn(f"its default route would take the place of {dev}'s, which has the same metric "
                                  f"({metric or 50})", r.stderr)
                    self.assertFalse([e for e in events if e.startswith('ip -4 addr add')])
                    self.assertEqual(events[-1], 'wifi up')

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
            self.assertEqual(self.live(), 5)

    def test_without_the_rules_there_is_no_join(self):
        for shell in self.each_shell():
            for flag, firewall in (('fw-disabled', False), ('fw4-refuse', True), ('no-wan-zone', True),
                                   ('fw4-nowan', True)):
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
            self.assertFalse([e for e in events if e.startswith(('ip -4 route replace', 'ip -4 route add'))])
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
            # (and the sets the reload leaves behind, empty)
            self.assertBefore(events, 'wpa_cli -i wlan0 terminate', 'ip -4 addr flush dev wlan0',
                              'ubus call service delete', 'fw4 -q reload', 'nft delete set inet fw4 ' + SET,
                              'nft delete set inet fw4 ' + SET6, 'wifi up')
            self.assertEqual(self.live(), 0)
            # nothing was shared: no reload for it (the boot join's first stop_client, before the firewall is up)
            self.fresh(firewall=False)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse([e for e in self.events() if e.startswith('fw4')])

    def test_still_on_the_network_nothing_takes_the_radio(self):
        # the supplicant would not go and the radio is still associated: the rules stay, and neither leaving nor
        # another join may hand the radio on - no hotspot, no forgetting, no other network (the original's
        # "stop_client || exit 1")
        for shell in self.each_shell():
            for command in ('disconnect', 'forget', 'connect'):
                self.fresh()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                (self.tmp / 'assoc').touch()
                done = len(self.events())
                args = ('Other', 'password2') if command == 'connect' else ()
                r = self.script(shell, self.wifi, command, *args)
                self.assertEqual(r.returncode, 1, command)
                self.assertIn('still on the network', r.stderr)
                events = self.events()[done:]
                self.assertFalse([e for e in events if e.startswith(('wifi', 'uci -q set wireless', 'ubus call service',
                                                                     'wpa_supplicant'))], (command, events))
                self.assertEqual(self.live(), 5)
                self.assertIn('SSID=Home\n', self.conf.read_text())
                self.assertTrue(self.flag.exists(), 'the hotspot still owed')

    def test_one_wifi_client_at_a_time(self):
        # the boot's join, the toolkit's commands and the link events take the original's lock (flock FD, no -w)
        if not shutil.which('flock'):
            self.skipTest('no flock')
        for shell in self.each_shell():
            for command in ('disconnect', 'forget', 'connect', 'up'):
                self.fresh()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                holder = subprocess.Popen(['flock', str(self.lock), 'sh', '-c',
                                           f'echo held > "{self.tmp}/held"; /bin/sleep 1.5; echo "holder done" >> "{self.tmp}/events"'])
                try:
                    end = time.monotonic() + 10
                    while not (self.tmp / 'held').exists() and time.monotonic() < end:
                        time.sleep(0.05)
                    done = len(self.events())
                    args = ('Home', 'password1') if command == 'connect' else ()
                    self.assertEqual(self.script(shell, self.wifi, command, *args).returncode, 0, command)
                finally:
                    holder.wait()
                    (self.tmp / 'held').unlink(missing_ok=True)
                self.assertEqual(self.events()[done], 'holder done', command)

    def test_the_lease_decides_the_subnet(self):
        cases = (('10.20.30.61', '24', '10.20.30.1', ['10.20.30.0/24', '10.20.30.1/32']),
                 ('198.51.100.77', '23', '198.51.101.1 198.51.100.2', ['198.51.100.0/23', '198.51.101.1/32',
                                                                       '198.51.100.2/32']),
                 ('203.0.113.9', '32', '203.0.113.1', ['203.0.113.9/32', '203.0.113.1/32']),
                 ('192.168.7.130', '25', '', ['192.168.7.128/25']),
                 ('255.255.255.254', '31', '', ['255.255.255.254/31']),
                 ('8.8.4.4', '0', '', ['0.0.0.0/0']))
        first = self.root / 'run/mu300-wifi-client.dhcp.first'
        for shell in self.each_shell():
            for ip, mask, router, nets in cases:
                self.fresh()
                first.touch()   # the lease a join waits for
                r = self.script(shell, self.wifi, 'bound', interface='wlan0', ip=ip, mask=mask, router=router)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.sets()[-1]['data']['firewall'][0]['entry'], PRIVATE4 + nets, ip)
                self.assertIn(f'ip -4 addr add {ip}/{mask} dev wlan0', self.events())
            # what is not an address is not shared, nor applied
            for ip, mask, router in (('10.20.30', '24', ''), ('10.20.30.300', '24', ''), ('10.20.30.61', '33', ''),
                                     ('10.20.30.61', '24', '10.20.30.1 x'), ('10.20.30.61', '2 4', '')):
                self.fresh()
                first.touch()
                r = self.script(shell, self.wifi, 'bound', interface='wlan0', ip=ip, mask=mask, router=router)
                self.assertEqual(self.sets(), [], (ip, mask, router))
                self.assertFalse([e for e in self.events() if e.startswith('ip -4 addr add')], (ip, mask, router))
                self.assertTrue(self.root.joinpath('run/mu300-wifi-client.dhcp.fail').exists())

    def test_the_lease_is_renewed_and_followed(self):
        # udhcpc stays after the first lease, to renew it (-q kept an address past its lease); a renewal with the same
        # address changes nothing, another address is applied as a join's (the old one off first, the new subnet in
        # the rules before its address), a lost lease takes the address, its routes and its DNS - the rules stay
        lease = dict(interface='wlan0', ip='10.20.30.61', mask='24', router='10.20.30.1', dns='10.20.30.1')
        new = dict(lease, ip='192.0.2.70', router='192.0.2.1', dns='192.0.2.1')
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            dhcp = [e for e in self.events() if e.startswith('udhcpc')]
            self.assertEqual(dhcp, [f'udhcpc -i wlan0 -n -t 8 -s {self.wifi} -p {self.root}/run/mu300-wifi-client.dhcp.pid'])
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'renew', **lease).returncode, 0)
            self.assertEqual(self.events()[done:], [])
            self.assertEqual(self.script(shell, self.wifi, 'bound', **new).returncode, 0)
            events = self.events()[done:]
            self.assertBefore(events, 'ip -4 addr flush dev wlan0', 'ubus call service set', 'fw4 -q reload',
                              'nft get element inet fw4 ' + SET + ' { 192.0.2.0/24 }', 'ip -4 addr add 192.0.2.70/24')
            self.assertEqual(self.sets()[-1]['data']['firewall'][0]['entry'], PRIVATE4 + ['192.0.2.0/24', '192.0.2.1/32'])
            self.assertEqual((self.tmp / 'addr').read_text(), '192.0.2.70/24\n')
            self.assertEqual(self.dns.read_text(), 'server=192.0.2.1\n')
            self.assertIn('logger -t wifi-client new address from the network: 192.0.2.70/24', self.events())
            # a lease it cannot use: no address, and why in the log
            (self.tmp / 'lan-ipaddr').write_text('10.20.30.1\n')
            self.assertEqual(self.script(shell, self.wifi, 'bound', **lease).returncode, 1)
            self.assertFalse((self.tmp / 'addr').exists())
            self.assertIn('logger -t wifi-client new address from the network, not used: it uses 10.20.30.0/24, which '
                          "overlaps this device's own LAN (10.20.30.1/24): give the LAN another subnet (network.lan), or "
                          'join another network', self.events())
            (self.tmp / 'lan-ipaddr').unlink()
            self.assertEqual(self.script(shell, self.wifi, 'bound', **new).returncode, 0)
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'deconfig', interface='wlan0').returncode, 0)
            self.assertFalse((self.tmp / 'addr').exists())
            self.assertFalse(self.dns.exists())
            self.assertEqual(self.live(), 5)
            self.assertFalse([e for e in self.events()[done:] if e.startswith(('ubus', 'fw4'))])
            # the lock taken (a disconnect, which takes udhcpc down too), or the client not up: nothing
            if shutil.which('flock'):
                with subprocess.Popen(['flock', str(self.lock), '/bin/sleep', '3']) as holder:
                    time.sleep(0.5)
                    done = len(self.events())
                    self.assertEqual(self.script(shell, self.wifi, 'bound', **new).returncode, 0)
                    self.assertEqual(self.events()[done:], [])
                    holder.kill()
            self.root.joinpath('run/mu300-wifi-client.active').unlink()
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'bound', **new).returncode, 0)
            self.assertEqual(self.events()[done:], [])

    def test_the_link_events(self):
        # wpa_cli -a, started once joined: a lost link takes the address (so mobile data carries the traffic) and has
        # udhcpc give the lease up (USR2); the link back has udhcpc ask again (USR1), whose lease goes through
        # lease_changed. Only this session's wpa_cli (its pid, the handler's parent) counts.
        events_pid = self.root / 'run/mu300-wifi-client.events.pid'
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertBefore(self.events(), 'ip -4 addr add 10.20.30.61/24',
                              f'wpa_cli -i wlan0 -a {self.wifi} -B -P {events_pid}')
            for event, sig in (('DISCONNECTED', signal.SIGUSR2), ('CONNECTED', signal.SIGUSR1)):
                (self.tmp / 'addr').write_text('10.20.30.61/24\n')
                self.dns.write_text('server=10.20.30.1\n')
                with subprocess.Popen(['sleep', '30']) as dhcp:
                    self.root.joinpath('run/mu300-wifi-client.dhcp.pid').write_text(f'{dhcp.pid}\n')
                    # a stale handler (another wpa_cli), then this session's
                    events_pid.write_text('1\n')
                    self.assertEqual(self.script(shell, self.wifi, 'wlan0', event).returncode, 0)
                    self.assertIsNone(dhcp.poll())
                    self.assertTrue((self.tmp / 'addr').exists())
                    events_pid.write_text(f'{os.getpid()}\n')
                    self.assertEqual(self.script(shell, self.wifi, 'wlan0', event).returncode, 0)
                    self.assertEqual(dhcp.wait(10), -sig)
                self.assertEqual((self.tmp / 'addr').exists(), event == 'CONNECTED', event)
                self.assertEqual(self.dns.exists(), event == 'CONNECTED', event)
                self.assertEqual(self.live(), 5)
            # (no pid of a process that has gone, for the disconnect to signal)
            self.root.joinpath('run/mu300-wifi-client.dhcp.pid').unlink()
            # disconnect stops the watcher first
            with subprocess.Popen(['sleep', '30']) as watcher:
                events_pid.write_text(f'{watcher.pid}\n')
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                self.assertEqual(watcher.wait(10), -signal.SIGTERM)
            self.assertFalse(events_pid.exists())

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
            for lost in ('live.rules', 'live.wan'):
                self.fresh()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                self.assertIn('sharing     the USB clients reach the internet through it, nothing else on that network\n',
                              self.script(shell, self.wifi, 'status').stdout)
                # a firewall stopped or restarted without the service data loses the rules; wlan0 out of the wan zone
                # (the configuration changed back) leaves the LAN without it
                (self.tmp / lost).unlink()
                self.assertIn('sharing     not shared: fw4 does not have the rules for wlan0',
                              self.script(shell, self.wifi, 'status').stdout)


    # ---------------------------------------------------------------------------------------- IPv6 (OpenWrt)
    # through the joined Wi-Fi (the user's goal: save mobile data), internet only; without it the LAN's paused
    V6ADDR = '    inet6 2a0e:5::ff:fe00:7702/64 scope global dynamic mngtmpaddr\n'
    V6ROUTES = '2a0e:5::/64 proto kernel metric 256 expires 86391sec pref medium\nfe80::/64 proto kernel metric 256 pref medium\n'
    V6DEFAULT = 'default via fe80::5:1 proto ra metric 50 expires 1791sec hoplimit 64 pref medium\n'

    def session(self):
        return self.root.joinpath('run/mu300-wifi-client.active').read_text().strip()

    def v6(self, shell, *args):
        return self.script(shell, self.wifi, 'v6', self.session(), *args)

    def offer_v6(self, prefix='2a0e:5::'):
        (self.tmp / 'v6addr').write_text(self.V6ADDR.replace('2a0e:5::', prefix))
        (self.tmp / 'v6routes').write_text(self.V6ROUTES.replace('2a0e:5::', prefix))
        (self.tmp / 'v6default').write_text(self.V6DEFAULT)

    def staged(self):
        return {f.name[7:]: f.read_text().strip() for f in self.tmp.glob('staged.*')}

    def committed(self):
        return {f.name[5:]: f.read_text().strip() for f in self.tmp.glob('dhcp.*')}

    def test_wlan0_takes_the_networks_ra_with_the_wifis_metric(self):
        for shell in self.each_shell():
            for metric in (None, '30'):
                self.fresh()
                if metric:
                    self.conf.write_text(f'SSID=Home\nPSK=password1\nENABLE=1\nMETRIC={metric}\n')
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                # before the supplicant: the link's first RA (the kernel solicits it when the link comes up) counts
                got = {k: (self.v6conf / k).read_text().strip() for k in ('accept_ra', 'autoconf', 'ra_defrtr_metric')}
                self.assertEqual(got, {'accept_ra': '2', 'autoconf': '1', 'ra_defrtr_metric': metric or '50'})
                self.offer_v6()
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                got = {k: (self.v6conf / k).read_text().strip() for k in ('accept_ra', 'autoconf', 'ra_defrtr_metric')}
                self.assertEqual(got, {'accept_ra': '0', 'autoconf': '1', 'ra_defrtr_metric': '1024'})
                self.assertFalse((self.tmp / 'v6addr').exists(), 'its address left on wlan0')
                self.assertFalse((self.tmp / 'v6default').exists(), 'its default route left on wlan0')
            # a kernel without ra_defrtr_metric could not put the route ahead of mobile data's: no RA from it
            self.fresh()
            (self.v6conf / 'ra_defrtr_metric').unlink()
            (self.v6conf / 'ra_defrtr_metric').mkdir()   # (not writable, as on a kernel that lacks it)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertEqual((self.v6conf / 'accept_ra').read_text().strip(), '0')
            (self.v6conf / 'ra_defrtr_metric').rmdir()

    def test_the_networks_prefixes_go_into_the_rules(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertEqual(self.sets()[-1]['data']['firewall'][2:], RULES, 'no forwarded IPv6 before its prefixes are known')
            self.offer_v6()
            done = len(self.sets())
            self.assertEqual(self.v6(shell).returncode, 0)
            sets = self.sets()[done:]
            self.assertEqual(len(sets), 1)
            fw = sets[0]['data']['firewall']
            self.assertEqual(fw[1]['entry'], SPECIAL6 + ['2a0e:5::/64'])
            self.assertEqual(fw[0]['entry'], PRIVATE4 + ['10.20.30.0/24', '10.20.30.1/32'], 'the IPv4 ones stay')
            self.assertEqual(fw[2:], RULES6)
            self.assertIn('nft get element inet fw4 ' + SET6 + ' { 2a0e:5::/64 }', self.events())
            self.assertIn('ipv6        the USB clients use it for IPv6 too (NAT66; 2a0e:5::/64 denied)',
                          self.script(shell, self.wifi, 'status').stdout)
            # the same again (another event of the same RA): no reload; a new prefix: in the set before anything else
            done = len(self.events())
            self.assertEqual(self.v6(shell).returncode, 0)
            self.assertFalse([e for e in self.events()[done:] if e.startswith(('ubus', 'fw4'))])
            self.offer_v6('2a0e:6::')
            self.assertEqual(self.v6(shell).returncode, 0)
            self.assertEqual(self.sets()[-1]['data']['firewall'][1]['entry'], SPECIAL6 + ['2a0e:6::/64'])
            # a changed IPv4 lease keeps them in the rules
            lease = dict(interface='wlan0', ip='192.0.2.70', mask='24', router='192.0.2.1', dns='192.0.2.1')
            self.assertEqual(self.script(shell, self.wifi, 'bound', **lease).returncode, 0)
            self.assertEqual(self.sets()[-1]['data']['firewall'][1]['entry'], SPECIAL6 + ['2a0e:6::/64'])
            self.assertEqual(self.sets()[-1]['data']['firewall'][0]['entry'], PRIVATE4 + ['192.0.2.0/24', '192.0.2.1/32'])
            # no IPv6 NAT in the wan zone (masq6 off): not used
            self.fresh()
            (self.tmp / 'no-masq6').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.offer_v6()
            self.assertEqual(self.v6(shell, 'deadline').returncode, 0)
            self.assertEqual(self.sets()[-1]['data']['firewall'][2:], RULES)
            self.assertTrue(self.lan6.exists())
            # from an older session (the watcher of a client that has gone): nothing
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.offer_v6()
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'v6', '1').returncode, 0)
            self.assertEqual(self.events()[done:], [])

    def test_without_ipv6_the_lans_is_paused_and_given_back(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            # the time for the network to show IPv6: nothing yet
            self.assertEqual(self.v6(shell).returncode, 0)
            self.assertEqual(self.staged(), {})
            self.assertIn('ipv6        none on that network yet', self.script(shell, self.wifi, 'status').stdout)
            # its deadline: the LAN's IPv6 paused, staged only - odhcpd answers as a server with router lifetime 0
            done = len(self.events())
            self.assertEqual(self.v6(shell, 'deadline').returncode, 0)
            self.assertEqual(self.staged(), {'ra': 'server', 'ra_lifetime': '0'})
            self.assertEqual(self.committed(), {'ra': 'relay'}, 'nothing committed')
            self.assertFalse([e for e in self.events()[done:] if 'commit' in e])
            self.assertBefore(self.events()[done:], 'uci -q set dhcp.lan.ra=server', 'uci -q set dhcp.lan.ra_lifetime=0',
                              'odhcpd reload')
            self.assertEqual(self.lan6.read_text(), 'ra=relay\nra_lifetime=\n')
            self.assertIn('ipv6        none on that network: paused', self.script(shell, self.wifi, 'status').stdout)
            # it gains IPv6: given back (and through the Wi-Fi)
            self.offer_v6()
            self.assertEqual(self.v6(shell).returncode, 0)
            self.assertEqual((self.staged(), self.committed()), ({}, {'ra': 'relay'}))
            self.assertFalse(self.lan6.exists())
            self.assertEqual(self.events()[-2], 'odhcpd reload')
            # it loses it again: paused at once (the time for it is over)
            for name in ('v6addr', 'v6default', 'v6routes'):
                (self.tmp / name).unlink()
            self.assertEqual(self.v6(shell).returncode, 0)
            self.assertEqual(self.staged(), {'ra': 'server', 'ra_lifetime': '0'})
            # someone commits dhcp meanwhile (LuCI, a script): the resume puts back what dhcp.lan had
            self.assertEqual(self.sh(shell, 'uci commit dhcp').returncode, 0)
            self.assertEqual(self.committed(), {'ra': 'server', 'ra_lifetime': '0'})
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertEqual((self.staged(), self.committed()), ({}, {'ra': 'relay'}))
            self.assertFalse(self.lan6.exists())
            # the link lost (mobile data carries everything again): given back; the link back has its time again
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertEqual(self.v6(shell, 'deadline').returncode, 0)
            self.assertTrue(self.lan6.exists())
            self.root.joinpath('run/mu300-wifi-client.events.pid').write_text(f'{os.getpid()}\n')
            self.offer_v6()
            self.assertEqual(self.script(shell, self.wifi, 'wlan0', 'DISCONNECTED').returncode, 0)
            self.assertFalse(self.lan6.exists())
            self.assertFalse((self.tmp / 'v6addr').exists(), 'the dead link kept its IPv6 address')
            self.assertEqual(self.script(shell, self.wifi, 'wlan0', 'CONNECTED').returncode, 0)
            self.assertTrue(self.root.joinpath('run/mu300-wifi-client.v6.grace').exists())
            # a LAN that gets no RA from the device: nothing to withdraw; one served by odhcpd: only the lifetime
            for ra, staged in (('disabled', {}), ('server', {'ra_lifetime': '0'})):
                self.fresh()
                (self.tmp / 'dhcp.ra').write_text(ra + '\n')
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                self.assertEqual(self.v6(shell, 'deadline').returncode, 0)
                self.assertEqual(self.staged(), staged, ra)
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                self.assertEqual((self.staged(), self.committed()), ({}, {'ra': ra}))

    def test_a_pause_a_reboot_left_is_restored_at_boot(self):
        # a reboot forgets what was staged; a commit by someone else before it would have kept the pause: the boot
        # service puts back what dhcp.lan had, whether or not a network is joined (and before the radio is there)
        for shell in self.each_shell():
            self.fresh()
            self.lan6.write_text('ra=relay\nra_lifetime=\n')
            (self.tmp / 'dhcp.ra').write_text('server\n')
            (self.tmp / 'dhcp.ra_lifetime').write_text('0\n')
            shutil.rmtree(self.root / 'sys/class/net/wlan0')
            try:
                self.assertEqual(self.script(shell, self.wifi, 'lan6-restore').returncode, 0)
            finally:
                (self.root / 'sys/class/net/wlan0').mkdir()
            self.assertEqual((self.staged(), self.committed()), ({}, {'ra': 'relay'}))
            self.assertFalse(self.lan6.exists())
        self.assertIn('wifi-client lan6-restore', INIT.read_text())


class OpenWrtBootJoin(ShellTest):
    def test_the_image_has_the_tool_and_enables_the_service(self):
        build = BUILD.read_text()
        self.assertRegex(build, r'(?m)^apk_retry add (?:[^\n]*\\\n)*[^\n]*\bwpa-cli\b')
        # the lock: OpenWrt's busybox has no flock applet
        self.assertRegex(build, r'(?m)^apk_retry add (?:[^\n]*\\\n)*[^\n]*\bflock\b')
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
