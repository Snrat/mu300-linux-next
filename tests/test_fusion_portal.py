"""The sign-in extension without a network: the daemon's sessions, limits, passwords and strict verification on a clock the
test moves, the sign-in page's HTML, the rule texts, the package's files and the contract between daemon, pages and
document. The real ucode runs over the stubs in fixtures/fusion-portal; nft and openssl are small scripts. What the rules do
to packets is tried out by openwrt/tests/fusion-portal-emulator.py, the back-office by test_fusion_portal_pages.py.

Needs ucode with fs and uci (tools/build-test-ucode.sh, or MU300_TEST_UCODE)."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from urllib.parse import quote

from helpers import TOP, missing, ucode

PACKAGE = TOP / 'openwrt/luci-app-fusion-portal'
ROOT = PACKAGE / 'root'
DAEMON = ROOT / 'usr/libexec/fusion-portald'
MODULES = ROOT / 'usr/share/ucode/fusion-portal'
PAGE = ROOT / 'usr/share/fusion-portal/www/cgi/portal'
STUBS = TOP / 'tests/fixtures/fusion-portal'
DOCUMENT = TOP / 'docs/PORTAL-EXTENSION.zh-CN.md'
UCODE = ucode()
NEEDS = missing('linux', 'sha512sum')

NFT = '''#!/bin/sh
# keeps what it is given; knows which tables would be there
d=$PORTAL_WORLD/nft
echo "$*" >> $PORTAL_WORLD/nft-calls
case "$*" in
"-f "*) [ ! -e $d/refuse ] || { echo "Error: Could not process rule: refused"; exit 1; }
	[ ! -e $d/keeps-its-sets ] || grep -q '^destroy table bridge' "$2" || ! grep -q '^add table bridge' "$2" || { echo "Error: Could not process rule: File exists"; exit 1; }
	n=$(ls $d | wc -l); cp "$2" "$d/$(printf %05d $n)-$$.nft"
	grep -q '^add table bridge fusion_portal' "$2" && : > $d/there; grep -q '^destroy table bridge fusion_portal' "$2" && rm -f $d/there; exit 0 ;;
"list tables bridge"|"list tables") [ ! -e $d/there ] || echo 'table bridge fusion_portal' ;;
"-j list table netdev fusion_portal") cat $d/lane.json 2>/dev/null ;;
"-j list set bridge fusion_portal seen"?) cat $d/${*##* }.json 2>/dev/null ;;
*) exit 1 ;;
esac
'''
OPENSSL = '''#!/bin/sh
# passwd -6 [-salt SALT] -stdin: not the real function, but as long and as sure
salt=; while [ $# -gt 0 ]; do [ "$1" != -salt ] || { salt=$2; shift; }; shift; done
while IFS= read -r line; do
	s=${salt:-$(od -An -N8 -tx1 /dev/urandom | tr -d ' ')}
	echo "\\$6\\$$s\\$$(printf '%s %s' "$s" "$line" | sha512sum | cut -c1-86)"
done
'''


def world(test):
    """A scratch copy of the package's ucode whose files are all under one directory, and that directory."""
    top = Path(tempfile.mkdtemp(prefix='mu300-portal-'))
    test.addCleanup(shutil.rmtree, top, ignore_errors=True)
    for name in ('etc', 'run', 'nft', 'bin', 'config', 'delta', 'lib', 'sys/net/br-lan/brif', 'sys/bus/gadget', 'sys/bus/usb'):
        (top / name).mkdir(parents=True)
    paths = {'/var/run/fusion-portal/private': top / 'run', '/etc/fusion-portal': top / 'etc', '/sys/class/net': top / 'sys/net',
             '/etc/config/fusion_portal': top / 'config/fusion_portal', '/etc/config/wireless': top / 'config/wireless', '/etc/shadow': top / 'shadow', '/tmp/dhcp.leases': top / 'leases', '/var/state/dnsmasqsec': top / 'clock'}
    for source in [*MODULES.glob('*.uc'), DAEMON, PAGE]:
        text = source.read_text(encoding='utf-8')
        for old, new in paths.items():
            text = text.replace(old, str(new))
        text = text.replace('cursor()', f"cursor('{top}/config', '{top}/delta')")
        target = top / 'lib/fusion-portal' / source.name if source.suffix else top / source.name
        target.parent.mkdir(exist_ok=True)
        target.write_text(text, encoding='utf-8')
    for name, text in (('nft', NFT), ('openssl', OPENSSL)):
        (top / 'bin' / name).write_text(text)
        (top / 'bin' / name).chmod(0o755)
    (top / 'sys/net/br-lan/address').write_text('02:50:00:00:77:01\n')
    for number, (port, bus) in enumerate((('wlan0', None), ('eth1', 'usb'), ('net7', 'gadget')), 3):
        folder = top / 'sys/net' / port
        (folder / 'statistics').mkdir(parents=True)
        (folder / 'ifindex').write_text(f'{number}\n')
        for counter in ('rx', 'tx'):
            (folder / f'statistics/{counter}_bytes').write_text('0\n')
        (folder / 'carrier').write_text('1\n')
        (top / 'sys/net/br-lan/brif' / port).mkdir()
        if bus:
            (folder / 'device').mkdir()
            (folder / 'device/subsystem').symlink_to(top / 'sys/bus' / bus)
        else:
            (folder / 'phy80211').mkdir()
    (top / 'shadow').write_text('root:x:\n')
    (top / 'config/fusion_portal').write_text((ROOT / 'etc/config/fusion_portal').read_text(encoding='utf-8').replace("enabled '0'", "enabled '1'"))
    (top / 'config/firewall').write_text("config defaults\n\toption flow_offloading '1'\nconfig zone\n\toption name 'lan'\n\tlist network 'lan'\n\toption input 'ACCEPT'\n")
    (top / 'config/wireless').write_text('')
    return top


def run(top, program, text='', **env):
    """PROGRAM of the scratch copy over the stubs, with TEXT on its input. Its output keeps the \\r of HTTP."""
    env = {**os.environ, 'PATH': f'{top}/bin:' + os.environ['PATH'], 'TZ': 'CST-8', 'PORTAL_WORLD': str(top), **env}
    r = subprocess.run([*UCODE, '-L', f'{STUBS}/*.uc', '-L', f'{top}/lib/*.uc', str(top / program)], capture_output=True, input=text.encode(), timeout=120, env=env)
    r.stdout, r.stderr = r.stdout.decode(), r.stderr.decode(errors='replace')
    return r


@unittest.skipUnless(UCODE and not NEEDS, 'needs ucode and a Linux host')
class Daemon(unittest.TestCase):
    def play(self, case, prepare=None, **env):
        top = world(self)
        if prepare:
            prepare(top)
        r = run(top, 'fusion-portald', PORTAL_CASE=case, PORTAL_CASES=str(TOP / 'tests/fusion_portal_daemon.uc'), **env)
        if r.returncode or r.stdout.strip() != 'ok':
            self.fail(f'{case}: {r.stdout[-2000:]}{r.stderr[-2000:]}')
        return top

    def test_guests(self):
        self.play('guests')

    def test_what_the_driver_counts(self):
        self.play('driver')

    def test_downloads_wait_in_queues(self):
        self.play('queues')

    def test_a_guest_who_comes_back_within_the_week(self):
        # without strict verification it goes on where it was, whoever was away or started again meanwhile
        for strict in '01':
            top = world(self)
            settings = top / 'config/fusion_portal'
            # without the speed limit, whose counters are read with a program every ten minutes of the week
            settings.write_text(settings.read_text(encoding='utf-8').replace("strict '0'", f"strict '{strict}'").replace("'20000'", "'0'"), encoding='utf-8')
            for again in '01':
                r = run(top, 'fusion-portald', PORTAL_CASE='week', PORTAL_CASES=str(TOP / 'tests/fusion_portal_daemon.uc'), PORTAL_STRICT=strict, PORTAL_AGAIN=again)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, 'ok'), (strict, again, r.stdout[-2000:], r.stderr[-2000:]))

    def test_the_name_of_the_network_and_the_speed_of_accounts(self):
        self.play('network')

    def test_pause_between_two_guest_sessions(self):
        self.play('pause')

    def test_sessions_of_weeks_and_months(self):
        self.play('long')

    def test_a_jump_of_the_clock(self):
        self.play('clock')

    def test_data_allowance_and_speed(self):
        self.play('data')

    def test_changed_limits_and_accounts(self):
        self.play('limits_change')

    def test_number_of_devices(self):
        self.play('devices')

    def test_no_room_for_another_session(self):
        rules = lambda top: top / 'lib/fusion-portal/rules.uc'
        self.play('crowd', lambda top: rules(top).write_text(rules(top).read_text(encoding='utf-8').replace('SESSIONS = 1000', 'SESSIONS = 3'), encoding='utf-8'))

    def test_what_a_restart_keeps(self):
        self.play('restart')

    def test_after_a_restart(self):
        def state(top):
            sessions = [('user', 'anna', 1000, 0), ('guest', None, 1000, 60), ('guest', None, 8 * 86400, 0), ('user', 'gone', 10, 0), ('guest', None, 10, 0), ('user', 'carl', 10, 0)]
            (top / 'etc/state.json').write_text(json.dumps({
                'format': 1, 'ports': ['wlan0'], 'use': {'carl': 3000000, 'gone': 5}, 'again': {}, 'rest': {}, 'tokens': [],
                'sessions': [{'mac': f'4e:00:00:00:00:0{n}', 'kind': kind, 'user': user, 'port': 'wlan0', 'wired': False, 'age': age, 'extra': extra, 'up': 0, 'down': 0}
                             for n, (kind, user, age, extra) in enumerate(sessions, 1)]}))
            text = '$6$' + 'a' * 16 + '$' + 'b' * 86
            with (top / 'config/fusion_portal').open('a') as f:
                f.write(f"config account\n\toption name 'anna'\n\toption password '{text}'\nconfig account\n\toption name 'carl'\n\toption password '{text}'\n\toption data '10'\n"
                        "config blocked\n\toption mac '4e:00:00:00:00:05'\n")
            # the neighbours are known again after a boot
            cases = (TOP / 'tests/fusion_portal_daemon.uc').read_text(encoding='utf-8')
            (top / 'cases.uc').write_text(cases.replace('const w = global.world, DAY = 86400;', 'const w = global.world, DAY = 86400; for (let n = 1; n < 7; n++) w.device(n);'), encoding='utf-8')
        top = world(self)
        state(top)
        r = run(top, 'fusion-portald', PORTAL_CASE='restarted', PORTAL_CASES=str(top / 'cases.uc'))
        if r.returncode or r.stdout.strip() != 'ok':
            self.fail(r.stdout[-2000:] + r.stderr[-2000:])

    def test_what_the_kernel_knows_after_a_crash(self):
        def left(top):
            sessions = [{'mac': f'4e:00:00:00:00:0{n}', 'kind': 'user', 'user': user, 'port': 'wlan0', 'wired': False, 'age': 100, 'extra': 0, 'up': 100, 'down': 200} for n, user in ((1, 'carl'), (2, 'dora'))]
            (top / 'etc/state.json').write_text(json.dumps({'format': 1, 'ports': ['wlan0'], 'use': {'carl': 2000000, 'dora': 300}, 'again': {}, 'rest': {}, 'tokens': [], 'sessions': sessions}))
            text = '$6$' + 'a' * 16 + '$' + 'b' * 86
            with (top / 'config/fusion_portal').open('a') as f:
                f.write(f"config account\n\toption name 'carl'\n\toption password '{text}'\n\toption data '10'\nconfig account\n\toption name 'dora'\n\toption password '{text}'\n\toption down '1000'\n")
            count = lambda values: [{'elem': {'val': mac, 'counter': {'bytes': n}}} for mac, n in values.items()]
            (top / 'nft/lane.json').write_text(json.dumps({'nftables': [{'quota': {'name': 'a_carl', 'bytes': 10000000, 'used': 9000000}},
                {'set': {'name': 'up', 'elem': count({'4e:00:00:00:00:01': 1000, '4e:00:00:00:00:02': 600})}}, {'set': {'name': 'down', 'elem': count({'4e:00:00:00:00:01': 8999000, '4e:00:00:00:00:02': 900})}}]}))
        cases = (TOP / 'tests/fusion_portal_daemon.uc').read_text(encoding='utf-8').replace('const w = global.world, DAY = 86400;', 'const w = global.world, DAY = 86400; w.device(1); w.device(2);')
        for strict in ('', '1'):
            top = world(self)
            left(top)
            settings = top / 'config/fusion_portal'
            settings.write_text(settings.read_text(encoding='utf-8').replace("strict '0'", f"strict '{strict or 0}'"), encoding='utf-8')
            (top / 'cases.uc').write_text(cases, encoding='utf-8')
            r = run(top, 'fusion-portald', PORTAL_CASE='crashed', PORTAL_CASES=str(top / 'cases.uc'), PORTAL_STRICT=strict)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, 'ok'), r.stdout[-2000:] + r.stderr[-2000:])

    def test_one_question_to_the_kernel_for_everybody(self):
        self.play('many')

    def test_a_form_sent_twice(self):
        self.play('twice')

    def test_an_unreadable_state_is_no_state(self):
        # an empty or half a file: people sign in again, the service starts
        self.play('guests', lambda top: (top / 'etc/state.json').write_text('{"format": 1, "sess'), PORTAL_MAY_SAY='unreadable')

    def test_writing_to_the_flash(self):
        self.play('saving')

    def test_wrong_passwords(self):
        self.play('passwords')

    def test_wrong_passwords_from_changing_addresses(self):
        self.play('budget')

    def test_an_account_cannot_be_locked_by_others_for_long(self):
        self.play('account_lock')

    def test_managing_from_a_phone(self):
        # nobody is on the USB cable, whose port is always there: the phone is all there is
        self.play('manage', lambda top: (top / 'sys/net/net7/carrier').write_text('0\n'))

    def test_forms_blocking_and_switching_off(self):
        self.play('forms')

    def test_strict_verification(self):
        self.play('strict')

    def test_strict_verification_without_events(self):
        self.play('strict_blind')

    def test_strict_verification_during_the_password_check(self):
        self.play('strict_check')

    def test_rules_that_are_refused(self):
        self.play('refused', lambda top: (top / 'nft/refuse').write_text(''), PORTAL_MAY_SAY='refused')

    def test_a_gate_of_another_version(self):
        # the kernel refuses to change the sets that are there: then they are replaced
        def there(top):
            for name in ('there', 'keeps-its-sets'):
                (top / 'nft' / name).write_text('')
        self.play('other_version', there, PORTAL_MAY_SAY='File exists')

    def test_ports(self):
        self.play('ports')

    def test_accounts(self):
        self.play('accounts')

    def test_changes_that_somebody_has_only_staged(self):
        self.play('staged', lambda top: (top / 'delta/fusion_portal').write_text("fusion_portal.main.title='staged'\nfusion_portal.main.guest='0'\n"))

    def test_when_new_settings_count(self):
        self.play('applied')

    def test_settings_that_cannot_be_read(self):
        self.play('unreadable', PORTAL_MAY_SAY='cannot be read')

    def test_a_start_with_settings_that_cannot_be_read(self):
        def broken(top):
            text = '$6$' + 'a' * 16 + '$' + 'b' * 86
            good = (top / 'config/fusion_portal').read_text() + f"config account\n\toption name 'carl'\n\toption password '{text}'\n"
            (top / 'config/good').write_text(good)
            (top / 'config/fusion_portal').write_text(good + "config account\n\toption name 'x\n")
            (top / 'etc/state.json').write_text(json.dumps({'format': 1, 'ports': ['wlan0'], 'use': {'carl': 5}, 'again': {}, 'rest': {}, 'tokens': [],
                'sessions': [{'mac': '4e:00:00:00:00:01', 'kind': 'user', 'user': 'carl', 'port': 'wlan0', 'wired': False, 'age': 100, 'extra': 0, 'up': 0, 'down': 0}]}))
        self.play('started_unreadable', broken, PORTAL_MAY_SAY='cannot be read')

    def test_limits_that_cannot_be_read(self):
        self.play('bad_numbers', PORTAL_MAY_SAY='out of range|unreadable limit')

    def test_ports_and_bridges_that_cannot_work(self):
        self.play('bad_places', PORTAL_MAY_SAY='do not go together')

    def test_the_init_script_takes_the_same_ports(self):
        init = (ROOT / 'etc/init.d/fusion-portal').read_text()
        code = re.search(r'^port\(\) \{.*?^\}\n', init, re.M | re.S)[0] + 'x() {\n' + re.search(r'^\tpage=\$\(port .*?\tfi\n|^\tpage=\$\(port .*?; fi\n', init, re.M | re.S)[0] + '\techo $page $catcher\n}\n'
        for given, taken in ((('', ''), '8880 8881'), (('8880', '8880'), '8880 8881'), (('8880', '8879'), '8880 8881'), (('8000', '8001'), '8000 8001'), (('80; reboot', '99999'), '8880 8881')):
            said = subprocess.run(['sh', '-c', code + 'page=$1 catcher=$2; x', 'x', *given], capture_output=True, text=True)
            self.assertEqual((said.stdout.strip(), said.stderr), (taken, ''), given)

    def test_record(self):
        self.play('record')


@unittest.skipUnless(UCODE and not NEEDS, 'needs ucode and a Linux host')
class Rules(unittest.TestCase):
    def ask(self, script):
        top = world(self)
        (top / 'ask').write_text(script, encoding='utf-8')
        r = run(top, 'ask')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    GATE = '''import * as r from 'fusion-portal.rules';
let c = { bridge: 'br-lan', mac: '02:50:00:00:77:01', ip4: '192.168.77.1', own4: [ '192.168.77.1' ], ip6: 'fd00::1', own6: [ 'fd00::1', 'fe80::1' ], page: 8880, catcher: 8881,
	exempt: [ 'usb0' ], trusted: [ '4e:00:00:00:00:09' ], strict: %s, managers: {}, seen: { v4: {}, v6: {} },
	sessions: [ { s: { mac: '4e:00:00:00:00:01', port: 'wlan0' }, left: 60 }, { s: { mac: '4e:00:00:00:00:02', port: 'wlan0', own_pages: true }, left: null } ] };
print(r.gate(c));'''

    def test_the_gate_is_closed_by_default(self):
        for strict in ('false', 'true'):
            text = self.ask(self.GATE % strict)
            # a port that is not named, a frame that no rule knows: not let through, in both directions
            self.assertEqual(len(re.findall(r'type filter hook (?:prerouting|postrouting) priority -?\d+; policy drop;', text)), 2)
            stranger = text[text.index('chain stranger'):text.index('chain names')]
            self.assertTrue(stranger.rstrip().endswith('drop\n\t}'), stranger)
            self.assertNotIn('wlan0"', text[:text.index('flush set')])
            # one transaction: the old rules go as the new ones come
            self.assertTrue(text.startswith('add table bridge fusion_portal\nadd table inet fusion_portal\nflush table bridge'))
            self.assertEqual(text.count('{'), text.count('}'))
            # the session is let in after what limits it
            self.assertLess(text.index('internet_only { 4e:00:00:00:00:01 }'), text.rindex('{ 4e:00:00:00:00:01'))
            self.assertNotIn('internet_only { 4e:00:00:00:00:02 }', text)

    def test_strict_binds_the_session_to_its_port(self):
        loose, strict = (self.ask(self.GATE % s) for s in ('false', 'true'))
        self.assertIn('add element bridge fusion_portal by_mac { 4e:00:00:00:00:01 timeout 60s }', loose)
        self.assertIn('add element bridge fusion_portal by_port { 4e:00:00:00:00:01 . "wlan0" timeout 60s }', strict)
        self.assertIn('trusted { 4e:00:00:00:00:09 }', loose)
        self.assertNotIn('4e:00:00:00:00:09', strict)
        self.assertNotIn('ether saddr @trusted', strict)

    def test_nobody_can_keep_a_list_full(self):
        text = self.ask(self.GATE % 'false')
        found = {name: (int(seconds or 0), int(size)) for name, seconds, size in re.findall(r'^\t(?:set|map) (\w+) \{ .*?(?:timeout (\d+)s; )?size (\d+); \}', text, re.M)}
        # maps that devices without a sign-in fill: everything that their limit lets in until an entry times out (the kernel
        # clears those once a second) has to fit
        for chain, maps in (('names', {'dns4', 'dns6'}), ('pages', {'web4', 'web6', 'no4', 'no6', 'no4p', 'no6p'})):
            rate, burst = map(int, re.search(rf'limit rate (\d+)/second burst (\d+) packets jump {chain}', text).groups())
            self.assertEqual(set(re.findall(r'update @(\w+)', re.search(rf'chain {chain} \{{(.*?)\n\t\}}', text, re.S)[1])), maps)
            for name in maps:
                seconds, size = found[name]
                self.assertLess(burst + rate * (seconds + 1), size, name)
        # the addresses that signed-in devices have used: every session may use up what it is allowed at once
        sessions = int(self.ask("import { SESSIONS } from 'fusion-portal.rules'; print(SESSIONS);"))
        for v in '46':
            rate, burst = map(int, re.search(rf'update @new{v} \{{ ether saddr limit rate (\d+)/hour burst (\d+) packets \}} add @seen{v} ', text).groups())
            self.assertLessEqual(sessions * burst, found['seen' + v][1])
            self.assertGreater(found['new' + v][1], sessions)
            # and they are not kept for ever
            self.assertRegex(text, rf'set seen{v} \{{ .*timeout 1d; ')
            self.assertRegex(text, rf'@seen{v} update @seen{v} ')

    def test_sets_of_another_version_make_way(self):
        plain, anew = self.ask(self.GATE % 'false'), self.ask((self.GATE % 'false').replace('r.gate(c)', 'r.gate(c, true)'))
        # in the same transaction, so that the gate is never away
        self.assertEqual(anew, 'destroy table bridge fusion_portal\ndestroy table inet fusion_portal\n' + plain)

    def test_conntrack_messages(self):
        out = self.ask('''import { message } from 'fusion-portal.conntrack';
for (let a in [ [ '192.168.77.143', 1 ], [ 'fd00::5', 2 ] ]) print(hexenc(message(a[0], a[1], 7)), '\\n');
print(message('no address', 1, 1) == null, '\\n');''').split()
        self.assertEqual(out[2], 'true')
        # nlmsghdr, nfgenmsg, the tuple's source address, the filter that says: only this one counts
        head = lambda size, family: size.to_bytes(4, 'little') + bytes.fromhex('0201' '0500' '07000000' '00000000') + bytes([family, 0, 0, 0])
        v4 = bytes.fromhex('1000' '0180' '0c00' '0180' '0800' '0100') + bytes([192, 168, 77, 143]) + bytes.fromhex('0c00' '1980' '0800' '0100' '01000000')
        v6 = bytes.fromhex('1c00' '0280' '1800' '0180' '1400' '0300') + bytes.fromhex('fd00' + '00' * 13 + '05') + bytes.fromhex('0c00' '1980' '0800' '0200' '01000000')
        self.assertEqual(out[0], (head(20 + len(v4), 2) + v4).hex())
        self.assertEqual(out[1], (head(20 + len(v6), 10) + v6).hex())


@unittest.skipUnless(UCODE and not NEEDS, 'needs ucode and a Linux host')
class SignInPage(unittest.TestCase):
    EVIL = '''"><img src=x onerror=alert(1)>'&<script>alert(2)</script>'''
    CLIENT = {'ok': True, 'mac': '4e:00:00:00:00:01', 'state': 'none', 'name': None, 'left': None, 'up': None, 'down': None, 'data_left': None, 'limits': None, 'manage': 0, 'ended': None,
              'strict': False, 'remember': False, 'guest': True, 'guest_limits': {'time': 120, 'data': 0, 'down': 0, 'up': 0}, 'guest_wait': 0, 'accounts': True, 'manage_open': True,
              'title': '', 'notice': '', 'network': None, 'full_speed': True, 'lang': 'auto', 'form': 'f' * 32, 'url': 'http://192.168.77.1:8880/', 'url4': None, 'pages': False}

    def ask(self, replies=None, body=None, client=None, **env):
        top = world(self)
        answers = {'client': {**self.CLIENT, **(client or {})}, **(replies or {})}
        (top / 'page.json').write_text(json.dumps(answers), encoding='utf-8')
        env = {'REQUEST_METHOD': 'GET', 'REMOTE_ADDR': '192.168.77.141', 'HTTP_HOST': '192.168.77.1:8880', 'PATH_INFO': '/', **env}
        if body is not None:
            env = {'CONTENT_LENGTH': str(len(body.encode())), 'HTTP_ORIGIN': 'http://192.168.77.1:8880', **env, 'REQUEST_METHOD': 'POST'}
        r = run(top, 'portal', body or '', PORTAL_PAGE=str(top / 'page.json'), **env)
        self.assertEqual((r.returncode, r.stderr), (0, ''), r.stdout[:500])
        head, _, text = r.stdout.partition('\r\n\r\n')
        lines = head.split('\r\n')
        fields = dict(line.split(': ', 1) for line in lines)
        self.assertEqual(int(fields['Content-Length']), len(text.encode()), 'length')
        asked = [json.loads(line) for line in (top / 'page.json.asked').read_text(encoding='utf-8').splitlines()]
        return fields, text, asked

    def test_nothing_from_outside_becomes_html(self):
        states = [{}, {'state': 'guest', 'left': 60}, {'state': 'user', 'name': self.EVIL, 'left': 90000, 'up': 5, 'down': 6, 'data_left': 7, 'limits': {'time': 1, 'data': 1, 'down': 500, 'up': 2500}},
                  {'state': 'blocked'}, {'state': 'trusted'}, {'state': 'open'}, {'state': 'manage', 'manage': 900}, {'accounts': False, 'guest': False}, {'ended': 'time'}, {'strict': True, 'remember': True}, {'guest_wait': 90},
                  {'state': 'trusted', 'pages': True}, {'guest_limits': {'time': 90, 'data': 1500, 'down': 2000, 'up': 500}}]
        for state in states:
            for path in ('/', '/login', '/manage'):
                for language in ('zh-CN', 'en', 'tr'):
                    _, text, _ = self.ask(client={'title': self.EVIL, 'notice': self.EVIL + '\n' + self.EVIL, 'form': self.EVIL, 'network': self.EVIL, **state}, PATH_INFO=path, HTTP_ACCEPT_LANGUAGE=language,
                                          QUERY_STRING='again', HTTP_COOKIE='a="><script>')
                    self.assertNotRegex(text, r'<img|<script|onerror=alert\(1\)>', (state, path))
                    self.assertNotRegex(re.sub(r'<style>.*?</style>', '', text, flags=re.S), r'%[sd]|undefined|null|NaN', (state, path, language))
                    self.assertIn(f'lang="{language}"', text)
        _, text, _ = self.ask(client={'title': 'Café & "Bar"', 'notice': 'a\nb'})
        self.assertIn('>Café &amp; &quot;Bar&quot;</h1>', text)
        # the full stops of a name are set in colour, which must not touch what was escaped
        for name, shown in (('A.b & <i>.', 'A<i>.</i><wbr>b &amp; &lt;i&gt;<i>.</i><wbr>'), ('&#46;', '&amp;#46;'), ('Haus_5G', 'Haus_<wbr>5G')):
            self.assertIn(f'>{shown}</h1>', self.ask(client={'title': name})[1])
            self.assertIn(f'>{shown}</p>', self.ask(client={'notice': name})[1])
        # the name that was typed comes back with a refusal, as text
        _, text, _ = self.ask({'login': {'ok': False, 'error': 'password'}}, body='form=x&password=geheim&user=' + quote(self.EVIL), PATH_INFO='/login')
        self.assertNotRegex(text, r'<img|<script|geheim')
        self.assertIn('value="&quot;&gt;&lt;img src=x onerror=alert(1)&gt;&#39;&amp;&lt;script', text)
        # the name in Host goes into a link, but only an address gets that far
        _, text, _ = self.ask(client={'manage': 60}, PATH_INFO='/manage', HTTP_HOST='192.168.77.1:8880')
        self.assertIn('href="http://192.168.77.1/"', text)

    def test_headers(self):
        fields, _, _ = self.ask()
        self.assertEqual(fields['Status'], '200 OK')
        self.assertEqual(fields['Content-Security-Policy'], "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.assertEqual((fields['X-Frame-Options'], fields['Cache-Control'], fields['X-Content-Type-Options']), ('DENY', 'no-store', 'nosniff'))

    def test_only_its_own_forms(self):
        ok = {'guest': {'ok': True}, 'login': {'ok': True}}
        for bad in ({'HTTP_ORIGIN': 'http://evil.example'}, {'HTTP_ORIGIN': 'null'}, {'HTTP_ORIGIN': 'http://192.168.77.1'}, {'HTTP_HOST': 'evil.example:8880', 'HTTP_ORIGIN': 'http://evil.example:8880'}):
            fields, _, asked = self.ask(ok, body='form=x', PATH_INFO='/guest', **bad)
            self.assertEqual(fields['Status'], '403 Forbidden', bad)
            self.assertEqual([a['method'] for a in asked], ['client'], bad)
        fields, _, asked = self.ask(ok, body='form=abc&user=a%2Bb+%C3%BC&password=p%26%3D%25&remember=1&user=second', PATH_INFO='/login')
        self.assertEqual((fields['Status'], fields['Location']), ('303 See Other', '/'))
        self.assertEqual(asked[1]['args'], {'ip': '192.168.77.141', 'user': 'a+b ü', 'password': 'p&=%', 'remember': True, 'form': 'abc'})
        fields, _, asked = self.ask(ok, HTTP_HOST='evil.example')       # reading by a name that somebody points here
        self.assertEqual((fields['Status'], fields['Location']), ('303 See Other', 'http://192.168.77.1:8880/'))
        for size in ('', '0', '4097', '-1', '99999999999', 'x'):
            _, _, asked = self.ask(ok, body='form=x', PATH_INFO='/guest', CONTENT_LENGTH=size)
            self.assertEqual(asked[1]['args']['form'], '', size)
        self.assertEqual(self.ask(ok, body='x=1', PATH_INFO='/client')[0]['Status'], '404 Not Found')
        self.assertEqual(self.ask(REQUEST_METHOD='PUT')[0]['Status'], '405 Method Not Allowed')

    def test_the_remembered_browser(self):
        token, new = 'a' * 64, 'b' * 64
        strict = {'strict': True, 'remember': True, 'remember_days': 7}
        fields, _, _ = self.ask({'login': {'ok': True, 'token': new}}, body='form=x&user=a&password=b&remember=1', PATH_INFO='/login', client=strict)
        self.assertEqual(fields['Set-Cookie'], f'fusion_portal={new}; Max-Age=604800; Path=/; HttpOnly; SameSite=Strict')
        fields, _, asked = self.ask({'resume': {'ok': True, 'token': new}}, client=strict, HTTP_COOKIE=f'other=1; fusion_portal={token}')
        self.assertEqual((asked[1]['args']['token'], fields['Status']), (token, '303 See Other'))
        fields, text, _ = self.ask({'resume': {'ok': False, 'error': 'token'}}, client=strict, HTTP_COOKIE=f'fusion_portal={token}')
        self.assertIn('Max-Age=0', fields['Set-Cookie'])
        self.assertIn('href="/login"', text)
        for cookie in ('fusion_portal=short', 'fusion_portal=' + 'g' * 64, ''):
            _, text, asked = self.ask(client=strict, HTTP_COOKIE=cookie, QUERY_STRING='again')
            self.assertEqual([a['method'] for a in asked], ['client'])

    def test_every_refusal_has_its_text(self):
        # every code but the one of the remembered browser, which no form is answered with
        errors = set(re.findall(r'(\w+): ', re.search(r'\n\t\terror: \{(.*?) \}', (MODULES / 'texts.uc').read_text(encoding='utf-8'), re.S)[1])) - {'root', 'token'}
        self.assertGreater(len(errors), 14)
        for error in sorted(errors):
            for path in ('/login', '/manage'):
                _, text, _ = self.ask({'login': {'ok': False, 'error': error, 'wait': 65}, 'manage': {'ok': False, 'error': error, 'wait': 65}}, body='form=x', PATH_INFO=path)
                alert = re.search(r'role="alert">([^<]+)</p>', text)
                self.assertTrue(alert, (error, path))
                self.assertNotIn('%', alert[1])
                if error in ('wait', 'password', 'again'):
                    self.assertIn('2 min', alert[1])
        # the daemon is not there
        fields, text, _ = self.ask({'client': None})
        self.assertEqual(fields['Status'], '200 OK')
        self.assertIn('did not work', text)
        self.assertIn('<a class="k" href="/"><b>Try again</b>', text)       # some of these windows have no button for it

    def test_one_address_for_one_browser(self):
        # a cookie counts for one address: who comes by IPv6 and has IPv4 too is sent to the page that people also type
        strict, home, v6 = {'strict': True, 'remember': True, 'url4': 'http://192.168.77.1:8880/'}, 'http://192.168.77.1:8880/', '[fd00::1]:8880'
        for path in ('/', '/manage'):
            fields, _, asked = self.ask(client=strict, HTTP_HOST=v6, REMOTE_ADDR='fd00::5', PATH_INFO=path)
            self.assertEqual((fields['Status'], fields['Location'], len(asked)), ('303 See Other', home + path[1:], 1))
        # at that address already, the question of the phone itself, a device with IPv6 only: no redirection
        self.assertEqual(self.ask(client=strict, QUERY_STRING='again')[0]['Status'], '200 OK')
        self.assertEqual(self.ask(client=strict, HTTP_HOST=v6, PATH_INFO='/api')[0]['Status'], '200 OK')
        self.assertEqual(self.ask(client={**strict, 'url4': None}, HTTP_HOST=v6, QUERY_STRING='again')[0]['Status'], '200 OK')
        # signed in at one address and led to the other one first after a reconnect: the cookie is asked for where it is
        fields, _, _ = self.ask({'login': {'ok': True, 'token': 'b' * 64}}, body='form=x&user=a&password=b&remember=1', PATH_INFO='/login', client=strict)
        cookie = fields['Set-Cookie'].split(';')[0]
        fields, _, _ = self.ask({'resume': {'ok': True}}, client=strict, HTTP_HOST=v6)
        self.assertEqual(fields['Location'], home)
        fields, _, asked = self.ask({'resume': {'ok': True}}, client=strict, HTTP_COOKIE=cookie)
        self.assertEqual((asked[1]['method'], fields['Location']), ('resume', '/'))

    def test_the_box_says_where_it_works(self):
        for strict, remember, accounts, where, again in ((False, False, True, 0, 0), (True, False, True, 0, 1), (True, True, True, 1, 1), (True, True, False, 0, 1)):
            _, text, _ = self.ask(client={'strict': strict, 'remember': remember, 'accounts': accounts}, QUERY_STRING='again', PATH_INFO='/login')
            self.assertEqual((text.count('open http://192.168.77.1:8880/ in your browser'), text.count('again each time')), (where, again), (strict, remember, accounts))
        # where one chooses, nobody is told what the box one step further avoids
        for remember, said in ((True, False), (False, True)):
            self.assertEqual('again each time' in self.ask(client={'strict': True, 'remember': remember}, QUERY_STRING='again')[1], said, remember)

    def test_ways_to_the_settings(self):
        link, form = '<footer><a href="http://192.168.77.1/">Open the settings pages</a></footer>', 'name="password"'
        for state in ({'state': 'trusted', 'pages': True}, {'state': 'user', 'name': 'chef', 'pages': True}):
            self.assertIn(link, self.ask(client=state)[1], state)
        # an exempt device is not asked for a password that would lead back to the same question
        self.assertNotIn(form, self.ask(client={'state': 'trusted', 'pages': True}, PATH_INFO='/manage')[1])
        _, text, _ = self.ask({'manage': {'ok': False, 'error': 'off'}}, body='form=x&password=y', PATH_INFO='/manage')
        self.assertIn('role="alert">This device needs no sign-in.<', text)
        for state in ({}, {'state': 'user', 'name': 'anna'}):
            self.assertIn('<footer><a href="/manage">', self.ask(client=state)[1], state)
        # locking the pages again is not signing out
        _, text, _ = self.ask(client={'state': 'user', 'name': 'anna', 'manage': 900}, PATH_INFO='/manage')
        self.assertIn('<input type="hidden" name="only" value="manage"><button class="c">Lock them again', text)
        fields, _, asked = self.ask({'logout': {'ok': True}}, body='form=x&only=manage', PATH_INFO='/logout', HTTP_COOKIE='fusion_portal=' + 'a' * 64)
        self.assertEqual((asked[1]['args'], fields['Location'], 'Set-Cookie' in fields), ({'ip': '192.168.77.141', 'form': 'x', 'only': 'manage'}, '/manage', False))
        fields, _, asked = self.ask({'logout': {'ok': True}}, body='form=x', PATH_INFO='/logout', HTTP_COOKIE='fusion_portal=' + 'a' * 64)
        self.assertEqual((asked[1]['args'].get('forget'), fields['Location'], 'Max-Age=0' in fields['Set-Cookie']), ('a' * 64, '/', True))

    def test_two_ways_in(self):
        link, name, guest = 'href="/login"', 'name="user"', 'action="/guest"'
        shown = lambda text: [x in text for x in (link, name, guest)]
        self.assertEqual(shown(self.ask()[1]), [True, False, True])
        self.assertEqual(shown(self.ask(PATH_INFO='/login')[1]), [False, True, False])
        # with one way there is nothing to choose, and nothing to go back to
        for path in ('/', '/login'):
            text = self.ask(client={'guest': False}, PATH_INFO=path)[1]
            self.assertEqual((shown(text), 'href="/"' in text), ([False, True, False], False), path)
            self.assertEqual(shown(self.ask(client={'accounts': False}, PATH_INFO=path)[1]), [False, False, True], path)
            self.assertIn('not possible at the moment', self.ask(client={'accounts': False, 'guest': False}, PATH_INFO=path)[1])
            # who is online is told so, wherever they come back to
            self.assertIn('You are online', self.ask(client={'state': 'guest', 'left': 60}, PATH_INFO=path)[1])
        # refused: where it was typed, or where the choice is
        self.assertEqual(shown(self.ask({'login': {'ok': False, 'error': 'password'}}, body='form=x&user=a&password=b', PATH_INFO='/login')[1]), [False, True, False])
        self.assertEqual(shown(self.ask({'guest': {'ok': False, 'error': 'busy'}}, body='form=x', PATH_INFO='/guest')[1]), [True, False, True])
        # the form comes from this page, so its cookie has been asked for already
        strict = {'strict': True, 'remember': True}
        self.assertIn('http-equiv="refresh"', self.ask(client=strict)[1])
        self.assertIn(name, self.ask(client=strict, PATH_INFO='/login')[1])
        self.assertEqual('no speed limit' in self.ask()[1].replace('\xa0', ' '), True)
        self.assertEqual('no speed limit' in self.ask(client={'full_speed': False})[1].replace('\xa0', ' '), False)

    def test_whose_page_it_is(self):
        head = lambda **client: re.search(r'<h1[^>]*>(.*?)</h1>(?:<p class="n[^"]*">(.*?)</p>)?', self.ask(client=client)[1], re.S).groups()
        usual = 'Sign in to use the internet'
        self.assertEqual(head(), (usual, None))
        self.assertEqual(head(network='Cafe Mitte'), ('Cafe Mitte', usual))
        self.assertEqual(head(network='Cafe Mitte', title='Bar'), ('Bar', usual))
        self.assertEqual(head(network='Cafe Mitte', notice='Be nice'), ('Cafe Mitte', 'Be nice'))
        self.assertEqual(head(notice='a\nb'), (usual, 'a\nb'))
        self.assertIn('<title>Cafe Mitte</title>', self.ask(client={'network': 'Cafe Mitte'})[1])

    def test_what_a_guest_gets(self):
        limits = lambda **values: {'guest_limits': {'time': 0, 'data': 0, 'down': 0, 'up': 0, **values}}
        for client, said in ((limits(time=10080, down=20000, up=20000), 'No password · 20 Mbps up and down · 7 days'), (limits(time=90, data=500, down=2000, up=512), 'No password · ↓ 2 Mbps · ↑ 512 kbps · 500 MB · 1 h 30 min'),
                             (limits(data=1500), 'No password · 1.5 GB'), (limits(data=2000, up=2500), 'No password · ↑ 2.5 Mbps · 2 GB'), (limits(), 'No password')):
            text = self.ask(client=client)[1].replace('\xa0', ' ')
            self.assertEqual(re.findall(r'<b>Continue as a guest</b><small>([^<]*)', text), [said])
        text = self.ask(client={'guest_wait': 1700})[1].replace('\xa0', ' ')
        self.assertNotIn('action="/guest"', text)
        self.assertIn('Guests can continue in 29 min.', text)
        self.assertIn('<meta http-equiv="refresh" content="1702;url=/">', text)
        self.assertIn('<small>No password · 1 day</small>', self.ask(client=limits(time=1440))[1].replace('\xa0', ' '))

    def test_what_somebody_online_sees(self):
        rows = lambda **client: dict(re.findall(r'<dt>(.*?)</dt><dd>(.*?)</dd>', self.ask(client=client)[1]))
        self.assertEqual(rows(state='guest', left=604799, limits={'down': 20000, 'up': 20000}), {'Signed in as': 'Guest', 'Time left': '7 days', 'Speed limit': '20 Mbps'})
        self.assertEqual(rows(state='user', name='anna', left=None, limits={'down': 0, 'up': 0}), {'Signed in as': 'anna', 'Time left': 'no limit', 'Speed limit': 'no limit'})
        self.assertEqual(rows(state='user', name='anna', left=60, limits={'down': 0, 'up': 500})['Speed limit'], '↓ no limit ↑ 500 kbps')
        # coming back without a new sign-in: only while the address is what counts
        for strict in (False, True):
            self.assertEqual('come back without signing in again' in self.ask(client={'state': 'guest', 'left': 60, 'strict': strict})[1], not strict)

    def test_what_phones_ask(self):
        for state, captive in (('none', True), ('manage', True), ('blocked', True), ('user', False), ('guest', False), ('trusted', False), ('open', False)):
            fields, text, _ = self.ask(client={'state': state, 'left': 5}, PATH_INFO='/api')
            self.assertEqual((fields['Content-Type'], json.loads(text)['captive']), ('application/captive+json', captive), state)


def errors_in(code):
    """The codes after `error:`, also where one of two is chosen."""
    return {x for said in re.findall(r'\berror: ([^,}]+)', code) for x in re.findall(r"(?:^|[?:] )'(\w+)'", said)}


class Texts(unittest.TestCase):
    def test_three_languages_say_the_same_things(self):
        blocks = re.split(r'\n\t(en|zh|tr): \{', (MODULES / 'texts.uc').read_text(encoding='utf-8'))[1:]
        found = {}
        for language, block in zip(blocks[::2], blocks[1::2]):
            groups = {'': re.sub(r'\b(ended|error): \{.*?\n?\t*\}', '', block, flags=re.S)}
            for group in ('ended', 'error'):
                groups[group] = re.search(rf'\b{group}: \{{(.*?) \}}', block, re.S)[1]
            found[language] = {f'{group}.{key}': value for group, text in groups.items()
                               for key, value in re.findall(r"\b(\w+): (null|'(?:[^'\\]|\\.)*')", text)}
        self.assertEqual(set(found), {'en', 'zh', 'tr'})
        self.assertGreater(len(found['en']), 60)
        slots = lambda text: sorted(re.findall(r'%[sd]', text))
        for language in ('zh', 'tr'):
            self.assertEqual(set(found[language]), set(found['en']))
            for key, text in found['en'].items():
                self.assertEqual(slots(found[language][key]), slots(text), (language, key))
                self.assertEqual(found[language][key] == 'null', text == 'null', (language, key))
                if text != 'null' and len(text) > 12:
                    self.assertNotEqual(found[language][key], text, (language, key))
        for text in found['en'].values():
            self.assertNotRegex(text, r'[^\x00-\x7f]')
        for text in found['tr'].values():
            self.assertNotRegex(text, r'[一-鿿]')

    def test_reasons_and_errors_of_the_daemon_are_known_to_the_page(self):
        daemon, texts = DAEMON.read_text(encoding='utf-8'), (MODULES / 'texts.uc').read_text(encoding='utf-8')
        page_part = daemon[:daemon.index('// ---- changes from LuCI')] + daemon[daemon.index('const methods'):daemon.index('\tstatus: { args: ses')]
        errors = errors_in(page_part)
        known = set(re.findall(r'(\w+): ', re.search(r'\n\t\terror: \{(.*?) \}', texts, re.S)[1]))
        self.assertLessEqual(errors, known)
        self.assertLessEqual(set(re.findall(r"\b(?:finish|end_one)\([^;]*?, '(\w+)'\)", daemon)) - {'logout'}, set(re.findall(r'(\w+): ', re.search(r'\n\t\tended: \{(.*?) \}', texts, re.S)[1])) | {'blocked'})


class Package(unittest.TestCase):
    MAKEFILE = (PACKAGE / 'Makefile').read_text(encoding='utf-8')

    def test_what_strangers_may_ask_the_bus(self):
        acl = json.loads((ROOT / 'usr/share/acl.d/fusion-portal.json').read_text())
        self.assertEqual(acl, {'user': 'nobody', 'access': {'fusion.portal': {'methods': ['client', 'login', 'resume', 'guest', 'manage', 'logout']}}})
        # each of them finds the device by the visitor's address, and each that changes something asks for the page's token
        methods = dict(re.findall(r'^\t(\w+): \{ args: (.*?)\n(?=\t\w+: \{ args|\n)', DAEMON.read_text(encoding='utf-8'), re.M | re.S))
        for name in ('login', 'guest', 'manage', 'logout'):
            self.assertRegex(methods[name], r'req => page\(req, [\s\S]*, true\) \}', name)
        self.assertRegex(methods['resume'], r'token: S \}, call: req => page\(req')

    def test_installed_switched_off_and_started_in_time(self):
        self.assertIn("option enabled '0'", (ROOT / 'etc/config/fusion_portal').read_text())
        init = (ROOT / 'etc/init.d/fusion-portal').read_text()
        start, stop = (int(re.search(rf'^{word}=(\d+)$', init, re.M)[1]) for word in ('START', 'STOP'))
        self.assertLess(start, 19)      # the firewall; the network is 20
        self.assertTrue(21 < stop < 90, 'after wpad, which ends the hotspot, and before umount')
        self.assertIn('restart() { KEEP_GATE=1;', init)

    def test_what_guests_get_at_first(self):
        shipped = dict(re.findall(r"^\toption (guest\w*) '(.*)'$", (ROOT / 'etc/config/fusion_portal').read_text(), re.M))
        self.assertEqual(shipped, {'guest': '1', 'guest_time': str(7 * 24 * 60), 'guest_data': '0', 'guest_down': '20000', 'guest_up': '20000', 'guest_again': '0'})
        # a time that is missing or cannot be read falls back to the same one
        self.assertIn(f"number(m.guest_time, 'time', {shipped['guest_time']}, note)", (MODULES / 'settings.uc').read_text(encoding='utf-8'))

    def test_makefile(self):
        self.assertRegex(self.MAKEFILE, r'define Package/luci-app-fusion-portal/conffiles\n/etc/config/fusion_portal\nendef')
        self.assertIn('/etc/init.d/fusion-portal forget', re.search(r'/prerm\n(.*?)endef', self.MAKEFILE, re.S)[1])
        # every ucode module the programs import is asked for, and every program they run
        needs = set(re.findall(r'([\w-]+) \(>=0\)', self.MAKEFILE))
        imported = {m for p in [DAEMON, PAGE, *MODULES.glob('*.uc')] for m in re.findall(r"^import .* from '([\w-]+)';", p.read_text(encoding='utf-8'), re.M)}
        self.assertEqual({n[len('ucode-mod-'):] for n in needs if n.startswith('ucode-mod-')}, imported)
        self.assertLessEqual({'uhttpd', 'nftables-json', 'openssl-util', 'rpcd', 'luci-base', 'ucode'}, needs)
        # the three programs are executable whatever the checkout made of the modes, and nothing else is
        programs = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*') if p.is_file() and p.read_bytes().startswith(b'#!')}
        self.assertEqual({p[5:] for p in re.search(r'^\tchmod 0755 (.*)', self.MAKEFILE, re.M)[1].split()}, programs)

    def test_recipe_names_this_package(self):
        recipe = json.loads((TOP / 'openwrt/extensions/fusion-portal/recipe.json').read_text(encoding='utf-8'))
        values = dict(re.findall(r'^(PKG_\w+):=(.*)$', self.MAKEFILE, re.M))
        self.assertEqual(recipe['world'], [values['PKG_NAME']])
        (package,) = recipe['sdk']['packages']
        self.assertEqual(package['path'], PACKAGE.relative_to(TOP).as_posix())
        self.assertNotIn('group', recipe)
        self.assertEqual(recipe['version']['upstream'], package['expect']['PKG_VERSION'])
        # a changed package with the version of the pinned one would not replace it on a device that has it (apk skips it)
        commit = recipe['sources'][0]['commit']
        git = lambda *args: subprocess.run(['git', '-C', str(TOP), *args], capture_output=True, text=True, encoding='utf-8')
        if git('cat-file', '-e', commit + '^{commit}').returncode:
            self.skipTest('the pinned commit is not in this checkout')
        if git('diff', '--quiet', commit, '--', package['path']).returncode == 0:
            self.assertEqual({k: values[k] for k in package['expect']}, package['expect'])
        else:
            self.assertNotEqual([values['PKG_VERSION'], values['PKG_RELEASE']], [package['expect']['PKG_VERSION'], package['expect']['PKG_RELEASE']],
                                'the package differs from the commit in the recipe: raise PKG_RELEASE or PKG_VERSION, then pin the new commit')


class Contract(unittest.TestCase):
    """docs/PORTAL-EXTENSION.zh-CN.md names every method, argument, setting and code of the daemon, and nothing else."""
    daemon = DAEMON.read_text(encoding='utf-8')

    def setUp(self):
        self.text = DOCUMENT.read_text(encoding='utf-8')

    def table(self, title):
        part = self.text[self.text.index(title):]
        rows = re.search(r'\n\|.*?\n\|[-| :]+\|\n((?:\|.*\n)+)', part)[1]
        return [[c.strip() for c in re.split(r'(?<!\\)\|', row)[1:-1]] for row in rows.splitlines()]

    def test_methods(self):
        documented = {re.fullmatch(r'`(\w+)`', row[0])[1]: set(re.findall(r'`(\w+)`', row[1])) for row in self.table('### 总线方法')}
        real = {}
        for name, args in re.findall(r'^\t(\w+): \{ args: (\{.*?\}|ses)', self.daemon, re.M):
            real[name] = set(re.findall(r'(\w+): [SIB]', args))
        self.assertEqual(documented, real)

    def test_settings(self):
        documented = {re.fullmatch(r'`(\w+)`', row[0])[1]: row[1].strip('`') for row in self.table('### 设置文件')}
        shipped = dict(re.findall(r"^\toption (\w+) '(.*)'$", (ROOT / 'etc/config/fusion_portal').read_text(), re.M))
        self.assertEqual({k: v for k, v in documented.items() if k != 'exempt_port'}, {k: v or '空' for k, v in shipped.items()})
        read = set(re.findall(r'\bm\.(\w+)', (MODULES / 'settings.uc').read_text(encoding='utf-8')))
        self.assertEqual(read, set(documented))

    def test_codes(self):
        errors = {re.fullmatch(r'`(\w+)`', row[0])[1] for row in self.table('### 错误代码')}
        self.assertEqual(errors, errors_in(self.daemon))
        warnings = {re.fullmatch(r'`(\w+)`', row[0])[1] for row in self.table('### 提醒代码')}
        self.assertEqual(warnings, set(re.findall(r"warn_if\([^;]*?, '(\w+)'\);", self.daemon)))


if __name__ == '__main__':
    unittest.main()
