"""Real PDP parser and dial fetch, including IPv6-only and dual-record replies."""
import unittest
import shlex
import shutil
from helpers import ShellTest, TOP, BIN

LIB = TOP/'rootfs/overlay/opt/mu300/lib/pdp-address.sh'
V6 = '0.0.0.0.0.0.0.0.128.0.0.0.0.0.0.0'
MASK = '.'.join(['0']*16)
DNS = '32.1.72.96.72.96.0.0.0.0.0.0.0.0.136.136'
# dikeckaan/mu300-linux#495 (adopted with #571): an IPv6-only bearer of a 464XLAT carrier, as the reporter's modem
# answered - quoted fields, only the interface identifier filled in, a /64 mask, the DNS servers in the dotted form
MASK64 = '.'.join(['255']*8+['0']*8)
RDP_464XLAT = (f'+CGCONTRDP: 1,5,"apn.mnc001.mcc001.gprs","{V6}.{MASK64}",,'
               '"32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.83","32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.84",,,,,0')


class PdpAddresses(ShellTest):
    def parse(self, reply, cid=1):
        for shell in self.each_shell():
            result=self.sh(shell, '. '+shlex.quote(str(LIB))+'''
pdp_address_parse "$REPLY" "$CID" || exit $?
printf '%s|%s|%s|%s|%s\n' "$PDP_IP4" "$PDP_PREFIX4" "$PDP_IP6" "$PDP_DNS1" "$PDP_DNS2"
''', REPLY=reply, CID=str(cid))
            yield result

    def test_ipv6_iid_and_dotted_dns_are_not_ipv4(self):
        reply=f'+CGCONTRDP: 1,5,internet,{V6}.{MASK},,{DNS},::\r\nOK'
        for r in self.parse(reply):
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(r.stdout.strip(),'||0:0:0:0:8000:0:0:0|2001:4860:4860:0:0:0:0:8888|')

    def test_dual_record_order_and_cid_isolation(self):
        v4='+CGCONTRDP: 1,5,internet,10.2.3.4.255.255.255.0,,1.1.1.1,8.8.8.8'
        v6=f'+CGCONTRDP: 1,5,internet,{V6}.{MASK},,{DNS},'
        for reply in (v4+'\n'+v6,v6+'\n'+v4):
            for r in self.parse('+CGCONTRDP: 11,5,other,9.9.9.9.255.0.0.0,,4.4.4.4,\n'+reply):
                self.assertEqual(r.returncode,0,r.stderr)
                self.assertTrue(r.stdout.startswith('10.2.3.4|24|0:0:0:0:8000:0:0:0|'))

    def test_ipv4_and_colon_ipv6(self):
        for address,expected in [('10.1.2.3.255.0.0.0','10.1.2.3|8||9.9.9.9|'),
                                 ('2001:db8::42','||2001:db8::42|9.9.9.9|')]:
            for r in self.parse(f'+CGCONTRDP: 1,5,internet,{address},,9.9.9.9,0.0.0.0'):
                self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(r.stdout.strip(),expected)

    def test_the_464xlat_reporters_ipv6_only_answer(self):
        for r in self.parse(RDP_464XLAT+'\r\nOK'):
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(r.stdout.strip(),'||0:0:0:0:8000:0:0:0|2001:db8:0:0:0:0:0:53|2001:db8:0:0:0:0:0:54')

    def test_colon_notation_with_a_mask_is_the_address_before_it(self):
        # +CGPIAF colon notation, the mask after a space or as a prefix length
        for address in ('2001:db8:1:2:8000:: ffff:ffff:ffff:ffff::','"2001:DB8:1:2:8000::/64"'):
            for r in self.parse(f'+CGCONTRDP: 1,5,internet,{address},,2001:db8::53,'):
                self.assertEqual(r.returncode,0,r.stderr)
                self.assertEqual(r.stdout.strip(),'||2001:db8:1:2:8000::|2001:db8::53|')

    def test_unknown_and_malformed_replies_do_not_publish(self):
        for value in ('','0.0.0.0.0.0.0.0','.'.join(['0']*32),'1.2.3.999.255.0.0.0',
                      '10.1.2.3.255.0.255.0','1:::2','1:2:3:4:5:6:7:8:9','::','::/64',
                      ':: ffff:ffff:ffff:ffff::','.'.join(['0']*16)+'.'+MASK64,
                      '10.1.2.3.255.0.0.0,,bad-dns'):
            for r in self.parse(f'+CGCONTRDP: 1,5,internet,{value},,,'):
                self.assertNotEqual(r.returncode,0,(value,r.stdout))

    def test_fetch_wait_accepts_full_reply_not_just_first_record(self):
        source=(BIN/'mobile-data').read_text()
        fn=source[source.index('fetch_addr() {'):source.index('\nis_registered() {')]
        fn=fn.replace('/run/mu300-mobile-data-down',str(self.tmp/'down'))
        r=self.sh(['bash'], '. '+shlex.quote(str(LIB))+'\n'+fn+'''
CID=1
at() { printf '%s\n' "$REPLY"; }
fetch_addr 2
printf '%s|%s\n' "$PDP_IP4" "$PDP_IP6"
''', REPLY=f'+CGCONTRDP: 11,5,wrong,10.0.0.2.255.0.0.0,,,\n+CGCONTRDP: 1,5,internet,{V6}.{MASK},,{DNS},')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(r.stdout.strip(),'|0:0:0:0:8000:0:0:0')

    def dial_code(self, netifd='1', device='f50', cereg="echo '+CEREG: 2,1,\"01\",\"01\",7'"):
        source=(BIN/'mobile-data').read_text()
        functions=source[source.index('led_up() {'):source.index('\n# radio.log')]
        functions+=source[source.index('fetch_addr() {'):source.index('\nis_registered() {')]
        functions+=source[source.index('v6_iid() {'):source.index('\nLAN6=')]
        functions+=source[source.index('configure_pdp_context() {'):source.index('\nresolve_apn_selection() {')]
        functions+=source[source.index('configure_initial_apn() {'):source.index('\ndown() {')]
        functions=functions.replace('/usr/libexec/unisoc-modem/roaming',shutil.which('true'))  # /usr/bin/true on macOS
        functions=functions.replace('/run/mu300-mobile-data-down',str(self.tmp/'down'))
        functions=functions.replace('/run/mu300-mobile-data-manual-down',str(self.tmp/'manual-down'))
        functions=functions.replace('/proc/sys/',str(self.tmp/'sys')+'/')
        # Prevent the host's module directory from being used as a fixture.
        functions=functions.replace('_m=/lib/modules/$(uname -r)','_m="$STUBLOG/no-modules"')
        self.stub('uci','exit 1');self.stub('led-status',':')
        return '. '+shlex.quote(str(LIB))+'\n'+functions+'''
set -euo pipefail
CID=1; IFACE=sipa_eth8; DEVICE='''+device+'''; MU300_SIM_SLOT=1; MU300_NETIFD='''+netifd+'''
modem_stack() { :; }; tty_setup() { :; }; radio_on() { :; }; mark() { :; }
radio_say() { echo "$*" >> "$STUBLOG/radio"; }
wait_registered() { :; }; resolve_apn_selection() { APN_RESOLVED=0; }
at() {
    echo "$1" >> "$STUBLOG/at-order"
    case "$1" in
        *CGCONTRDP*) printf '%s\n' "$RDP" ;;
        *CGDATA*) echo CONNECT ;;
        *CGPADDR*) printf '%s\n' "${CGPADDR:-+CGPADDR: 1,0.0.0.0.0.0.0.0.128.0.0.0.0.0.0.0}" ;;
        *CEREG*) '''+cereg+''' ;;
        *) echo OK ;;
    esac
}
up_locked internet
'''

    def test_the_464xlat_reporters_bearer_comes_up_ipv6_only(self):
        """dikeckaan/mu300-linux#495/#571: netifd gets no IPv4, PDP_TYPE=IPV6 and the IPv6 DNS servers, also when
        +CGPADDR names no address; radio.log says why. The systemd path sets no IPv4 and says "IPv6 only"."""
        code=self.dial_code()
        for cgpaddr in ('+CGPADDR: 1,"0.0.0.0.0.0.0.0.128.0.0.0.0.0.0.0"','+CGPADDR: 1'):
            with self.subTest(cgpaddr=cgpaddr):
                (self.tmp/'radio').unlink(missing_ok=True)
                r=self.sh(['bash'],code,MU300_PDP_TYPE='IPV4V6',RDP=RDP_464XLAT,CGPADDR=cgpaddr)
                self.assertEqual(r.returncode,0,r.stderr)
                self.assertIn('\nIP=\nPREFIX=\nDNS1=2001:db8:0:0:0:0:0:53\nDNS2=2001:db8:0:0:0:0:0:54\n',r.stdout)
                self.assertIn('PDP_TYPE=IPV6\n',r.stdout)
                self.assertIn('IID6=8000:0:0:0\n' if '128' in cgpaddr else 'IID6=\n',r.stdout)
                self.assertIn('网络只给了 IPv6',(self.tmp/'radio').read_text(encoding='utf-8'))
        self.stub('ip','echo "ip $*" >> "$STUBLOG/ipcalls"')
        for name in ('ethtool','sysctl','resolvectl'):
            self.stub(name,':')
        self.stub('nft','cat >/dev/null')
        r=self.sh(['bash'],self.dial_code(netifd='0'),MU300_PDP_TYPE='IPV4V6',RDP=RDP_464XLAT)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('mobile data up on sipa_eth8 (IPv6 only)',r.stdout)
        calls=(self.tmp/'ipcalls').read_text().splitlines()
        self.assertFalse([c for c in calls if c.startswith(('ip addr add','ip route replace default'))],calls)

    def test_real_dial_path_reports_granted_family_and_keeps_at_order(self):
        for kind,address,expected in [('IP','10.1.2.3.255.0.0.0','IP'),
                                      ('IPV4V6',V6+'.'+MASK,'IPV6'),('IPV6',V6+'.'+MASK,'IPV6')]:
            code=self.dial_code()
            dns=DNS if expected=='IPV6' else '1.1.1.1'
            (self.tmp/'at-order').unlink(missing_ok=True)
            (self.tmp/'radio').unlink(missing_ok=True)
            r=self.sh(['bash'],code,MU300_PDP_TYPE=kind,RDP=f'+CGCONTRDP: 1,5,internet,{address},,{dns},')
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertIn('PDP_TYPE='+expected,r.stdout)
            radio=(self.tmp/'radio').read_text(encoding='utf-8') if (self.tmp/'radio').exists() else ''
            self.assertEqual('网络只给了 IPv6' in radio,expected=='IPV6',radio)
            self.assertIn('IFACE=sipa_eth8',r.stdout)
            self.assertIn('IP=\n' if expected=='IPV6' else 'IP=10.1.2.3\n',r.stdout)
            order=(self.tmp/'at-order').read_text()
            self.assertLess(order.index('AT+CGDCONT'),order.index('AT+CGACT=1'))
            self.assertLess(order.index('AT+CGACT=1'),order.index('AT+CGCONTRDP'))
            self.assertLess(order.index('AT+CGCONTRDP'),order.index('AT+CGDATA'))

    def test_a_failed_lamp_status_read_does_not_fail_the_dial(self):
        """The lamp's status read once the bearer is up is cosmetic. On every board but the U30 Air it was a bare
        assignment under set -e: an AT+CEREG? that failed, timed out or had no +CEREG: line ended up() with status 1
        before the lines netifd reads, and netifd tore the live bearer down. Now led_up, as the watch: the lamp stays
        as it is, the query and its place in the order unchanged."""
        rdp='+CGCONTRDP: 1,5,internet,10.1.2.3.255.0.0.0,,1.1.1.1,8.8.8.8'
        cases=[('echo ERROR',None),('return 1',None),('echo \'+CEREG: 2,1,"01","01",11\'; return 1',None),
               ('echo \'+CEREG: 2,1,"01","01",7\'','online-4g'),('echo \'+CEREG: 2,1,"01","01",11\'','online-5g')]
        for device in ('f50','v50','u30pro'):
            for cereg,lamp in cases:
                with self.subTest(device=device,cereg=cereg):
                    code=self.dial_code(device=device,cereg=cereg)
                    self.stub('led-status','echo "$*" >> "$STUBLOG/lamp"')
                    for name in ('at-order','lamp','radio'):
                        (self.tmp/name).unlink(missing_ok=True)
                    r=self.sh(['bash'],code,MU300_PDP_TYPE='IP',RDP=rdp)
                    self.assertEqual(r.returncode,0,r.stderr)
                    self.assertIn('IFACE=sipa_eth8\nIP=10.1.2.3\nPREFIX=8\nDNS1=1.1.1.1\nDNS2=8.8.8.8\n',r.stdout)
                    lamps=(self.tmp/'lamp').read_text().split() if (self.tmp/'lamp').exists() else []
                    self.assertEqual(lamps,[lamp] if lamp else [])
                    order=(self.tmp/'at-order').read_text().splitlines()
                    self.assertEqual(order.count('AT+CEREG?'),1,order)
                    self.assertLess(order.index('AT+CGPADDR=1'),order.index('AT+CEREG?'))

    def test_a_failed_lamp_write_does_not_stop_the_teardown(self):
        """down() turns the lamp to offline first. led-status's status (a brightness write the PMIC refused) ended it
        under set -e before the bearer's routes, address and context were taken down."""
        source=(BIN/'mobile-data').read_text()
        functions=source[source.index('v6_lan_down() {'):source.index('\n# Make sure the radio is on')]
        functions+=source[source.index('down() {'):source.index('\nsim_reset() {')]
        functions=functions.replace('/run/mu300-mobile-data-down',str(self.tmp/'down'))
        functions=functions.replace('/run/mu300-mobile-data-manual-down',str(self.tmp/'manual-down'))
        functions=functions.replace('/proc/sys/',str(self.tmp/'sys')+'/')
        self.stub('led-status','echo "$*" >> "$STUBLOG/lamp"; exit 1')
        self.stub('ip','echo "ip $*" >> "$STUBLOG/calls"')
        self.stub('nft','echo "nft $*" >> "$STUBLOG/calls"')
        self.stub('systemctl','echo running')
        r=self.sh(['bash'],functions+'''
set -euo pipefail
CID=1; IFACE=sipa_eth8; MU300_NETIFD=1; LAN6="$STUBLOG/lan6"; UPLOCK="$STUBLOG/up.owner"
tty_setup() { :; }
at() { echo "at $1" >> "$STUBLOG/calls"; echo OK; }
down
''')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual((self.tmp/'lamp').read_text(),'offline\n')
        calls=(self.tmp/'calls').read_text().splitlines()
        for step in ('ip -6 route del default dev sipa_eth8','ip route del default dev sipa_eth8',
                     'ip addr flush dev sipa_eth8','ip link set sipa_eth8 down','at AT+CGACT=0,1'):
            self.assertIn(step,calls)


if __name__=='__main__': unittest.main()
