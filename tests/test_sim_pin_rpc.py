"""SIM PIN/PUK through its own RPC pair (from kanoqwq/u30pro_openwrt#7): never the AT console, never a log.

The fake modem keeps a +CPIN state and three PIN attempts. Every reply, the method log, the AT history and any
other file the backend may write are searched for the PIN and the PUK after each call."""
import json
import shutil
import subprocess
import unittest
from helpers import ShellTest, TOP

RPC = TOP / 'openwrt/luci-app-mu300/root/usr/libexec/rpcd/mu300dash'
PIN, NEW_PIN, PUK = '2580', '7391', '84261937'

MODEM = r'''
state=$(cat "$STUBLOG/modem/state")
[ "$1" = -t ] && shift 2
printf '%s|%s\n' "${MU300_SIM_SLOT:-}" "$1" >> "$STUBLOG/modem/commands"
case "$1" in
  'AT+CPIN?') printf '+CPIN: %s\r\nOK\r\n' "$state" ;;
  'AT+CPIN="'*'","'*'"')
    [ "$state" = 'SIM PUK' ] || { printf '+CME ERROR: 3\r\n'; exit 1; }
    [ "$1" = "AT+CPIN=\"$GOOD_PUK\",\"$NEW_PIN\"" ] || { printf '+CME ERROR: 16\r\n'; exit 1; }
    echo READY > "$STUBLOG/modem/state"; printf 'OK\r\n' ;;
  'AT+CPIN="'*'"')
    [ "$state" = 'SIM PIN' ] || { printf '+CME ERROR: 3\r\n'; exit 1; }
    if [ "$1" = "AT+CPIN=\"$GOOD_PIN\"" ]; then echo READY > "$STUBLOG/modem/state"; printf 'OK\r\n'; exit 0; fi
    # the card takes this one, but its answer never arrives
    if [ "$1" = 'AT+CPIN="6047"' ]; then echo READY > "$STUBLOG/modem/state"; exit 1; fi
    n=$(( $(cat "$STUBLOG/modem/tries") - 1 )); echo "$n" > "$STUBLOG/modem/tries"
    [ "$n" -gt 0 ] || echo 'SIM PUK' > "$STUBLOG/modem/state"
    printf '+CME ERROR: 16\r\n'; exit 1 ;;
  *) printf 'ERROR\r\n'; exit 1 ;;
esac
'''


class SimPinRpc(ShellTest):
    def setUp(self):
        super().setUp()
        self.busy = self.tmp / 'lock-apply'
        self.script_path = self.tmp / 'rpc'
        self.script_path.write_text(RPC.read_text().replace('/run/unisoc-modem-lock-apply', str(self.busy)))
        (self.tmp / 'pool').write_text('mu300_sms_pool() { echo /unused; }\n')
        self.stub('uci', 'case "$3" in *.sim_slots) echo 2;; esac')
        self.stub('modem', MODEM)
        # OpenWrt's jsonfilter, for the flat @.name paths the backend reads
        self.stub('jsonfilter', '''exec python3 -c 'import json,sys;x=json.load(sys.stdin);print(x.get(sys.argv[1][2:],""))' "$2"''')
        (self.tmp / 'modem').mkdir()

    def modem(self, state, tries=3):
        (self.tmp / 'modem/state').write_text(state + '\n')
        (self.tmp / 'modem/tries').write_text(f'{tries}\n')
        (self.tmp / 'modem/commands').write_text('')

    def commands(self):
        return (self.tmp / 'modem/commands').read_text().splitlines()

    def call(self, shell, method, **params):
        result = self.script(shell, self.script_path, 'call', method, stdin=json.dumps(params),
                             MU300_AT=self.stubs / 'modem', MU300_DASH_DIR=self.tmp / 'dash',
                             MU300_DASH_BIN=RPC.parents[1] / 'unisoc-modem',
                             MU300_SMS_POOL_LIB=self.tmp / 'pool', GOOD_PIN=PIN, GOOD_PUK=PUK, NEW_PIN=NEW_PIN)
        self.assertEqual(result.returncode, 0, result.stderr)
        secrets = {PIN, NEW_PIN, PUK, params.get('pin', ''), params.get('puk', '')}
        for secret in (s for s in secrets if len(s) >= 4):
            self.assertNotIn(secret, result.stdout + result.stderr)
            for path in self.tmp.rglob('*'):
                # the fake modem's own record of what it received is the only place a PIN may be
                if path.is_file() and path.parent not in (self.tmp / 'modem', self.stubs) and path != self.script_path:
                    self.assertNotIn(secret, path.read_text(errors='replace'), path)
        return json.loads(result.stdout)

    def test_list_declares_the_pair(self):
        for shell in self.each_shell():
            result = self.script(shell, self.script_path, 'list', MU300_SMS_POOL_LIB=self.tmp / 'pool')
            methods = json.loads(result.stdout)
            self.assertEqual(methods['sim_pin_get'], {'slot': 'String'})
            self.assertEqual(methods['sim_pin_unlock'], {'slot': 'String', 'pin': 'String', 'puk': 'String'})

    def test_state_is_read_once_per_call(self):
        for shell in self.each_shell():
            for state in ('READY', 'SIM PIN', 'SIM PUK', 'PH-NET PIN'):
                self.modem(state)
                self.assertEqual(self.call(shell, 'sim_pin_get', slot='0'), {'ok': 1, 'slot': '0', 'state': state})
                self.assertEqual(self.commands(), ['0|AT+CPIN?'])

    def test_second_slot_is_addressed_through_the_scope(self):
        for shell in self.each_shell():
            self.modem('SIM PIN')
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='1', pin=PIN), {'ok': 1, 'state': 'READY'})
            self.assertEqual(self.commands(), ['1|AT+CPIN?', f'1|AT+CPIN="{PIN}"', '1|AT+CPIN?'])

    def test_pin_wrong_then_right(self):
        for shell in self.each_shell():
            self.modem('SIM PIN')
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin='1111'),
                             {'ok': 0, 'error': 'pin_wrong', 'state': 'SIM PIN'})
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin=PIN), {'ok': 1, 'state': 'READY'})

    def test_an_answer_lost_after_the_card_took_the_pin_is_still_an_unlock(self):
        for shell in self.each_shell():
            self.modem('SIM PIN')
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin='6047'), {'ok': 1, 'state': 'READY'})
            self.modem('SIM PIN')
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin='6048'),
                             {'ok': 0, 'error': 'pin_wrong', 'state': 'SIM PIN'})

    def test_last_wrong_pin_reports_the_puk_lock_and_the_puk_sets_a_new_pin(self):
        for shell in self.each_shell():
            self.modem('SIM PIN', tries=1)
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin='1111'),
                             {'ok': 0, 'error': 'pin_wrong', 'state': 'SIM PUK'})
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin=NEW_PIN),
                             {'ok': 0, 'error': 'puk_required', 'state': 'SIM PUK'})
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin=NEW_PIN, puk='11112222'),
                             {'ok': 0, 'error': 'pin_wrong', 'state': 'SIM PUK'})
            self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', pin=NEW_PIN, puk=PUK),
                             {'ok': 1, 'state': 'READY'})
            self.assertIn(f'0|AT+CPIN="{PUK}","{NEW_PIN}"', self.commands())

    def test_nothing_is_sent_for_a_malformed_code_or_a_card_that_needs_none(self):
        for shell in self.each_shell():
            for params, error in (({'pin': '12a4'}, 'pin_invalid'), ({'pin': '123'}, 'pin_invalid'),
                                  ({'pin': '123456789'}, 'pin_invalid'), ({'pin': ''}, 'pin_invalid'),
                                  ({'pin': '1234",ATD112;"'}, 'pin_invalid'),
                                  ({'pin': PIN, 'puk': '1234567'}, 'puk_invalid'),
                                  ({'pin': PIN, 'puk': '1234567x'}, 'puk_invalid')):
                self.modem('SIM PUK')
                self.assertEqual(self.call(shell, 'sim_pin_unlock', slot='0', **params)['error'], error)
                self.assertEqual(self.commands(), [])
            for state, params, error in (('READY', {'pin': PIN}, 'pin_not_needed'),
                                         ('SIM PIN', {'pin': PIN, 'puk': PUK}, 'puk_not_needed'),
                                         ('PH-NET PIN', {'pin': PIN}, 'pin_unsupported')):
                self.modem(state)
                reply = self.call(shell, 'sim_pin_unlock', slot='0', **params)
                self.assertEqual((reply['error'], reply['state']), (error, state))
                self.assertEqual(self.commands(), ['0|AT+CPIN?'])

    def test_a_running_network_change_keeps_the_modem(self):
        for shell in self.each_shell():
            self.modem('SIM PIN')
            self.busy.mkdir()
            try:
                for method, params in (('sim_pin_get', {}), ('sim_pin_unlock', {'pin': PIN})):
                    self.assertEqual(self.call(shell, method, slot='0', **params),
                                     {'ok': 0, 'busy': 1, 'error': 'modem_busy'})
                self.assertEqual(self.commands(), [])
            finally:
                self.busy.rmdir()

    def test_the_pair_bypasses_the_method_log_and_the_acl_reads_only_the_state(self):
        source = RPC.read_text()
        self.assertIn('sim_pin_get) m_sim_pin_get ;;', source)
        self.assertIn('sim_pin_unlock) m_sim_pin_unlock ;;', source)
        self.assertNotIn("run_m sim_pin", source)
        acl = json.loads((TOP / 'openwrt/luci-app-mu300/root/usr/share/rpcd/acl.d/luci-app-mu300.json')
                         .read_text(encoding='utf-8'))['luci-app-mu300']
        self.assertIn('sim_pin_get', acl['read']['ubus']['mu300dash'])
        self.assertNotIn('sim_pin_unlock', acl['read']['ubus']['mu300dash'])


class SimPinPage(unittest.TestCase):
    def test_page_reads_on_open_and_after_an_unlock_only(self):
        if not shutil.which('node'): self.skipTest('Node required')
        r = subprocess.run(['node', str(TOP / 'tests/dashboard_sim_pin.js')], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
