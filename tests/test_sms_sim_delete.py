"""The SMS page's "Local + SIM" delete, through the real rpcd script and mu300-sms, against a stand-in modem.

The page sends `sim` as a JSON boolean; rpcd only understood 1, so the choice deleted the local copy and answered ok.
Even `mu300-sms delete ID --sim` looked the message up in a text-mode listing by md5(from|scts|body), while every
normally imported message (live +CMT, archive-sim, multipart reassembly) is identified by the md5 of its original
PDU(s), so the lookup never matched. And the page only treated `ok === false` as a failure, so rpcd's ok:0 showed as
"deleted".

Here rpcd mu300dash runs under each shell, calls mu300-sms under the same shell, and mu300-sms talks to `mu300-at`,
which is a stand-in modem keeping each SIM's PDU storage in a JSON file (scratch directory only). It answers the AT
commands the scripts send, in PDU and in text mode. No real modem, SIM, SMS pool or network; every sender is a fake
number.
"""
import json
import os
import shutil
import subprocess
import unittest

from helpers import BIN, TOP, ShellTest, requires

SMS = BIN / 'mu300-sms'
PDU_AWK = BIN.parent / 'lib/sms-pdu.awk'
DASH = TOP / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem'
RPC = DASH.parent / 'rpcd/mu300dash'
VIEW = TOP / 'openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/sms.js'

# The stand-in modem: `mu300-at -t TIMEOUT CMD`. "AT+SPACTCARD=N;" selects card slot N's storage (no prefix: "n").
# State per slot in $STUBLOG/sim<slot>.json: entries {index: {stat, pdu, oa, scts, body}} plus test switches:
# after_list (entries that replace others right after a listing: another writer between list and delete),
# omit (indexes a listing leaves out), refuse (indexes CMGD refuses), cmgl_error, urc_after (a +CMTI inside a list).
FAKE_MODEM = r'''
import json, os, sys
log = os.environ['STUBLOG']
cmd = sys.argv[-1]
slot = 'n'
if cmd.startswith('AT+SPACTCARD='):
    slot, cmd = cmd[13], 'AT' + cmd[cmd.index(';') + 1:]
with open(os.path.join(log, 'at.log'), 'a') as f:
    f.write('%s|%s|%s\n' % (slot, os.environ.get('MU300_AT_DIR', ''), cmd))
path = os.path.join(log, 'sim%s.json' % slot)
state = json.load(open(path)) if os.path.exists(path) else {'total': 50, 'entries': {}}
entries, mode = state['entries'], state.get('mode', 0)
STAT = ['REC UNREAD', 'REC READ', 'STO UNSENT', 'STO SENT']
def listing():
    for idx in sorted(entries, key=int):
        if idx in state.get('omit', []):
            continue
        e = entries[idx]
        if mode == 0:
            yield '+CMGL: %s,%d,,%d' % (idx, e['stat'], len(e['pdu']) // 2 - 1)
            yield e['pdu']
        else:
            yield '+CMGL: %s,"%s","%s",,"%s"' % (idx, STAT[e['stat']], e['oa'], e['scts'])
            yield e['body']
        if idx == state.get('urc_after'):
            yield '+CMTI: "SM",49'
if cmd == 'AT+CPMS="SM"':
    n, t = len(entries), state['total']
    out = ['+CPMS: %d,%d,%d,%d,%d,%d' % (n, t, n, t, n, t), 'OK']
elif cmd in ('AT+CMGF=0', 'AT+CMGF=1'):
    state['mode'] = int(cmd[-1])
    out = ['OK']
elif cmd == 'AT+CNMI=2,1,0,0,0':
    out = ['OK']
elif (cmd == 'AT+CMGL=4' and mode == 0) or (cmd == 'AT+CMGL="ALL"' and mode == 1):
    out = ['+CMS ERROR: 500'] if state.get('cmgl_error') else list(listing()) + ['OK']
    entries.update(state.pop('after_list', {}))
elif cmd.startswith('AT+CMGR='):
    e = entries.get(cmd[8:])
    if e is None:
        out = ['+CMS ERROR: 321']
    elif mode == 0:
        out = ['+CMGR: %d,,%d' % (e['stat'], len(e['pdu']) // 2 - 1), e['pdu'], 'OK']
    else:
        out = ['+CMGR: "%s","%s",,"%s"' % (STAT[e['stat']], e['oa'], e['scts']), e['body'], 'OK']
elif cmd.startswith('AT+CMGD='):
    if cmd[8:] in state.get('refuse', []):
        out = ['+CMS ERROR: 500']
    else:
        entries.pop(cmd[8:], None)
        out = ['OK']
else:
    out = ['ERROR']
json.dump(state, open(path, 'w'))
print('\n'.join(out))
'''

# jsonfilter as the device prints a value: strings raw, booleans and numbers as JSON; a missing key prints nothing.
JSONFILTER = '''exec python3 -c '
import json, sys
x = json.load(sys.stdin); k = sys.argv[1][2:]
if k not in x: sys.exit(1)
v = x[k]; print(v if isinstance(v, str) else json.dumps(v))' "$2"'''


def semi_octets(digits):
    d = digits + 'F' * (len(digits) % 2)
    return ''.join(d[i + 1] + d[i] for i in range(0, len(d), 2))


def entry(sender, text, second, udh=''):
    """One stored SMS-DELIVER (empty SMSC field) as the SIM holds it, with its text-mode view. 'hello' is GSM 7-bit,
    anything else UCS-2. Sent 2026-10-07 12:34:SECOND +08:00."""
    if text == 'hello' and not udh:
        dcs, ud = '00', 'E8329BFD06'
        udl = 5
    else:
        dcs, ud = '08', udh + text.encode('utf-16-be').hex().upper()
        udl = len(ud) // 2
    scts = '6201702143' + f'{second:02d}'[::-1] + '23'
    pdu = ('00' + ('44' if udh else '04') + f'{len(sender):02X}81' + semi_octets(sender) + '00' + dcs + scts +
           f'{udl:02X}' + ud)
    return {'stat': 1, 'pdu': pdu, 'oa': sender.encode().hex().upper(),
            'scts': f'26/10/07,12:34:{second:02d}+32', 'body': text.encode('utf-16-be').hex().upper()}


def multipart(sender, parts, ref, second):
    return [entry(sender, text, second + i, udh='050003%02X%02X%02X' % (ref, len(parts), i + 1))
            for i, text in enumerate(parts)]


HELLO = entry('1234', 'hello', 10)                         # GSM 7-bit
CHINESE = entry('5678', '中文短信测试', 20)
EMOJI = entry('1234', '你好😀👍 emoji', 30)
LONG = multipart('5678', ['第一段😀，', '第二段👍，', '第三段完。'], 0x2A, 40)
OTHER_LONG = multipart('1234', ['还有一条 ', '长短信'], 0x2B, 50)


@requires('linux', 'python3', why='mu300-sms reads /proc/uptime; the stand-in modem and jsonfilter run in python3')
class SimDelete(ShellTest):
    def setUp(self):
        super().setUp()
        (self.tmp / 'fake_modem.py').write_text(FAKE_MODEM)
        self.stub('mu300-at', 'exec python3 "$STUBLOG/fake_modem.py" "$@"')
        self.stub('sleep', ':')
        self.stub('uci', 'case "$*" in *main.sim_slots) echo 2 ;; *main.sms_command) echo ;; *) exit 1 ;; esac')
        if not shutil.which('jsonfilter'):
            self.stub('jsonfilter', JSONFILTER)
        self.pool = self.tmp / 'pool'
        (self.tmp / 'dash/sim1').mkdir(parents=True)
        self.base = dict(MU300_SMS_PDU_AWK=PDU_AWK, MU300_SMS_OP_LOCK=self.tmp / 'op.lock',
                         MU300_SMS_DIRECT_FLAG=self.tmp / 'direct', MU300_SMS_STORE_CACHE=self.tmp / 'store',
                         MU300_SIM_SLOT='', MU300_SCOPED_SLOT='', MU300_AT_DIR='')

    # ---------------------------------------------------------------- fixtures
    def fresh(self, sims):
        """Empty pools and the SIM storage of each slot in SIMS ({slot: {index: entry}})."""
        shutil.rmtree(self.pool, ignore_errors=True)
        for f in self.tmp.glob('sim*.json'):
            f.unlink()
        for slot, entries in sims.items():
            self.set_sim(slot, entries)
        (self.tmp / 'at.log').unlink(missing_ok=True)

    def set_sim(self, slot, entries, **switches):
        state = {'total': 50, 'entries': {str(i): e for i, e in entries.items()}}
        state.update(switches)
        (self.tmp / f'sim{slot}.json').write_text(json.dumps(state))

    def switch(self, slot, **switches):
        state = json.loads((self.tmp / f'sim{slot}.json').read_text())
        state.update(switches)
        (self.tmp / f'sim{slot}.json').write_text(json.dumps(state))

    def on_sim(self, slot):
        state = json.loads((self.tmp / f'sim{slot}.json').read_text())
        return {int(i): e['pdu'] for i, e in state['entries'].items()}

    def at_log(self):
        """The AT commands since the last call, as (slot, MU300_AT_DIR, command); the log starts over."""
        log = self.tmp / 'at.log'
        lines = log.read_text().splitlines() if log.exists() else []
        log.unlink(missing_ok=True)
        return [tuple(line.split('|', 2)) for line in lines]

    def deletes(self, log):
        return [cmd for _, _, cmd in log if cmd.startswith('AT+CMGD=')]

    def pool_of(self, slot):
        return self.pool / 'sim1' if str(slot) == '1' else self.pool

    def import_pdus(self, shell, slot, entries):
        """Import each stored PDU the way archive-sim does before it frees the slot."""
        for n, e in enumerate(entries):
            raw = self.tmp / f'in-{n}.pdu'
            raw.write_text(e['pdu'] + '\n')
            r = self.script(shell, SMS, 'import-pdu', raw, 'sim', MU300_SMS_POOL=self.pool_of(slot), **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.at_log()

    def ids(self, slot=0):
        """{message text: pool id}."""
        out = {}
        for f in (self.pool_of(slot) / 'msg').glob('[0-9]*'):
            out[f.read_text(encoding='utf-8').partition('\n\n')[2].rstrip('\n')] = f.name
        return out

    def tombstones(self, slot=0):
        f = self.pool_of(slot) / 'deleted'
        return set(f.read_text().split()) if f.exists() else set()

    def sms_under(self, shell):
        """mu300-sms run by SHELL, so the whole chain from rpcd down uses the shell under test."""
        wrapper = self.tmp / ('sms-' + '-'.join(shell))
        argv = [shutil.which(shell[0])] + shell[1:]
        wrapper.write_text('#!/bin/sh\nexec ' + ' '.join(argv) + f' "{SMS}" "$@"\n')
        wrapper.chmod(0o755)
        return wrapper

    def rpc(self, shell, slot='0', **args):
        payload = dict(args, slot=str(slot))
        r = self.script(shell, RPC, 'call', 'sms_delete', stdin=json.dumps(payload, ensure_ascii=False),
                        MU300_SMS_BIN=self.sms_under(shell), MU300_DASH_BIN=DASH, MU300_DASH_DIR=self.tmp / 'dash',
                        MU300_SMS_POOL=self.pool, **self.base)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    # ---------------------------------------------------------------- tests
    def test_every_form_of_the_sim_argument_reaches_the_script(self):
        texts = [f'第{n}条 message' for n in range(1, 12)]
        stored = {n + 1: entry('1234', t, n) for n, t in enumerate(texts)}
        for shell in self.each_shell():
            self.fresh({0: stored})
            self.import_pdus(shell, 0, list(stored.values()))
            ids = self.ids()
            # true from the page, and the 1/"1"/"true" forms: the SIM copy goes, nothing else does
            for n, form in enumerate([True, 1, '1', 'true'], start=1):
                with self.subTest(sim=form):
                    self.assertEqual(self.rpc(shell, id=ids[texts[n - 1]], sim=form), {'ok': 1, 'sim': 'deleted'})
                    log = self.at_log()
                    self.assertEqual(self.deletes(log), [f'AT+CMGD={n}'])
                    cmds = [c for _, _, c in log]
                    self.assertLess(cmds.index(f'AT+CMGR={n}'), cmds.index(f'AT+CMGD={n}'))
                    self.assertNotIn(n, self.on_sim(0))
                    self.assertNotIn(texts[n - 1], self.ids())
            self.assertEqual(sorted(self.on_sim(0)), list(range(5, 12)))
            # false, 0, "0", "" and no argument: local only, the modem is not asked anything
            for n, form in enumerate([False, 0, '0', '', None], start=5):
                with self.subTest(sim=form):
                    args = {'id': ids[texts[n - 1]]} if form is None else {'id': ids[texts[n - 1]], 'sim': form}
                    self.assertEqual(self.rpc(shell, **args), {'ok': 1})
                    self.assertEqual(self.at_log(), [])
                    self.assertIn(n, self.on_sim(0))
                    self.assertNotIn(texts[n - 1], self.ids())
            # an id without the pool's zero padding names the same message
            self.assertEqual(self.rpc(shell, id=str(int(ids[texts[9]])), sim=True), {'ok': 1, 'sim': 'deleted'})
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=10'])
            # an argument that means neither is refused, nothing is deleted anywhere
            for form in ('yes', 2):
                with self.subTest(sim=form):
                    reply = self.rpc(shell, id=ids[texts[10]], sim=form)
                    self.assertEqual(reply['ok'], 0)
                    self.assertEqual(self.at_log(), [])
                    self.assertIn(texts[10], self.ids())
                    self.assertIn(11, self.on_sim(0))

    def test_single_chinese_emoji_and_multipart_delete_exactly_their_own_entries(self):
        stored = {1: HELLO, 2: LONG[0], 3: CHINESE, 4: OTHER_LONG[0], 5: LONG[1], 6: OTHER_LONG[1], 7: LONG[2],
                  8: EMOJI}
        for shell in self.each_shell():
            self.fresh({0: stored})
            self.switch(0, urc_after='3')
            # parts out of order, as they can arrive
            self.import_pdus(shell, 0, [HELLO, LONG[2], CHINESE, OTHER_LONG[1], LONG[0], OTHER_LONG[0], LONG[1], EMOJI])
            ids = self.ids()
            long_text, other_text = ''.join(['第一段😀，', '第二段👍，', '第三段完。']), '还有一条 长短信'
            self.assertEqual(len(ids), 5)
            record = (self.pool / 'msg' / ids[long_text]).read_text(encoding='utf-8')
            self.assertIn('multipart_hashes:', record)
            # every part of the long message, highest index first, each re-read just before its CMGD
            self.assertEqual(self.rpc(shell, id=ids[long_text], sim=True), {'ok': 1, 'sim': 'deleted'})
            cmds = [c for _, _, c in self.at_log() if c.startswith(('AT+CMGR=', 'AT+CMGD='))]
            self.assertEqual(cmds, ['AT+CMGR=7', 'AT+CMGD=7', 'AT+CMGR=5', 'AT+CMGD=5', 'AT+CMGR=2', 'AT+CMGD=2'])
            self.assertEqual(sorted(self.on_sim(0)), [1, 3, 4, 6, 8])
            for text, index in (('你好😀👍 emoji', 8), ('中文短信测试', 3), ('hello', 1)):
                with self.subTest(text=text):
                    self.assertEqual(self.rpc(shell, id=ids[text], sim=True), {'ok': 1, 'sim': 'deleted'})
                    self.assertEqual(self.deletes(self.at_log()), [f'AT+CMGD={index}'])
            # the other long message is untouched, on the SIM and in the pool
            self.assertEqual(self.on_sim(0), {4: OTHER_LONG[0]['pdu'], 6: OTHER_LONG[1]['pdu']})
            self.assertEqual(set(self.ids()), {other_text})
            hashes = record.split('multipart_hashes:', 1)[1].split('\n', 1)[0].split()
            self.assertEqual(len(hashes), 3)
            self.assertTrue(set(hashes) <= self.tombstones())

    def test_a_message_no_longer_on_the_sim_is_reported_and_deleted_locally(self):
        for shell in self.each_shell():
            # the normal path: archive-sim imported everything and freed the SIM
            self.fresh({0: {1: CHINESE, 2: LONG[0], 3: LONG[1], 4: LONG[2]}})
            r = self.script(shell, SMS, 'archive-sim', MU300_SMS_POOL=self.pool, **dict(self.base, MU300_SIM_SLOT='0'))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.on_sim(0), {})
            self.at_log()
            ids = self.ids()
            for text in ('中文短信测试', '第一段😀，第二段👍，第三段完。'):
                with self.subTest(text=text):
                    self.assertEqual(self.rpc(shell, id=ids[text], sim=True), {'ok': 1, 'sim': 'absent'})
                    cmds = [c for _, _, c in self.at_log()]
                    # an empty storage needs no listing; the receive mode is put back as it was
                    self.assertEqual(cmds, ['AT+CNMI=2,1,0,0,0', 'AT+CPMS="SM"', 'AT+CMGF=0', 'AT+CNMI=2,1,0,0,0'])
                    self.assertNotIn(text, self.ids())
            # other messages on the SIM, this one not: listed, nothing deleted
            self.fresh({0: {1: HELLO, 2: OTHER_LONG[0]}})
            self.import_pdus(shell, 0, [EMOJI])
            self.assertEqual(self.rpc(shell, id=self.ids()['你好😀👍 emoji'], sim=True), {'ok': 1, 'sim': 'absent'})
            log = self.at_log()
            self.assertIn('AT+CMGL=4', [c for _, _, c in log])
            self.assertEqual(self.deletes(log), [])
            self.assertEqual(sorted(self.on_sim(0)), [1, 2])
            # a long message whose middle part archive-sim already freed: the rest goes
            self.fresh({0: {3: LONG[0], 9: LONG[2], 4: HELLO}})
            self.import_pdus(shell, 0, LONG)
            self.assertEqual(self.rpc(shell, id=self.ids()['第一段😀，第二段👍，第三段完。'], sim=True),
                             {'ok': 1, 'sim': 'deleted'})
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=9', 'AT+CMGD=3'])
            self.assertEqual(sorted(self.on_sim(0)), [4])
            # a sent message never was on the SIM: no AT at all
            sent = self.pool / 'msg/000099'
            sent.write_text('id: 000099\ndir: mo\nstatus: sent\nto: 1234\nscts: 26/10/07,12:00:00\nsource: sim\n'
                            'sim_index: \ncoding: ucs2\nfingerprint: 0123456789abcdef0123456789abcdef\n\n已发送\n',
                            encoding='utf-8')
            self.assertEqual(self.rpc(shell, id='000099', sim=True), {'ok': 1, 'sim': 'absent'})
            self.assertEqual(self.at_log(), [])
            self.assertFalse(sent.exists())

    def test_an_entry_that_changed_after_the_listing_is_never_deleted(self):
        for shell in self.each_shell():
            self.fresh({0: {3: CHINESE, 4: HELLO}})
            self.import_pdus(shell, 0, [CHINESE])
            cid = self.ids()['中文短信测试']
            # another writer frees index 3 and a new message takes it between the listing and the CMGD
            self.switch(0, after_list={'3': EMOJI})
            reply = self.rpc(shell, id=cid, sim=True)
            self.assertEqual(reply['ok'], 0)
            self.assertIn('changed', reply['error'])
            self.assertEqual(self.deletes(self.at_log()), [])
            self.assertEqual(self.on_sim(0), {3: EMOJI['pdu'], 4: HELLO['pdu']})
            self.assertIn('中文短信测试', self.ids(), 'a failed SIM delete keeps the local copy')
            self.assertEqual(self.tombstones(), set())
            # a long message: the part re-read unchanged goes, the changed one stays, nothing after it is touched
            self.fresh({0: {2: LONG[0], 5: LONG[1], 7: LONG[2], 8: HELLO}})
            self.import_pdus(shell, 0, LONG)
            lid = self.ids()['第一段😀，第二段👍，第三段完。']
            self.switch(0, after_list={'5': CHINESE})
            reply = self.rpc(shell, id=lid, sim=True)
            self.assertEqual(reply['ok'], 0)
            self.assertIn('index 5 changed', reply['error'])
            self.assertIn('already deleted: 7', reply['error'])
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=7'])
            self.assertEqual(self.on_sim(0), {2: LONG[0]['pdu'], 5: CHINESE['pdu'], 8: HELLO['pdu']})
            self.assertIn(lid, self.ids().values())
            # asking again deletes what is left of it, and only that
            self.assertEqual(self.rpc(shell, id=lid, sim=True), {'ok': 1, 'sim': 'deleted'})
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=2'])
            self.assertEqual(self.on_sim(0), {5: CHINESE['pdu'], 8: HELLO['pdu']})

    def test_both_card_slots_are_addressed_and_kept_apart(self):
        for shell in self.each_shell():
            # the same message (identical PDU) stored on both cards, at different indexes
            self.fresh({0: {1: CHINESE, 2: HELLO}, 1: {1: EMOJI, 2: CHINESE}})
            self.import_pdus(shell, 0, [CHINESE, HELLO])
            self.import_pdus(shell, 1, [EMOJI, CHINESE])
            sim2 = self.ids(1)['中文短信测试']
            self.assertEqual(self.rpc(shell, slot=1, id=sim2, sim=True), {'ok': 1, 'sim': 'deleted'})
            log = self.at_log()
            self.assertEqual({(slot, atdir) for slot, atdir, _ in log}, {('1', '/run/mu300-at4')})
            self.assertEqual(self.deletes(log), ['AT+CMGD=2'])
            self.assertEqual(self.on_sim(1), {1: EMOJI['pdu']})
            self.assertEqual(self.on_sim(0), {1: CHINESE['pdu'], 2: HELLO['pdu']})
            self.assertEqual(set(self.ids(0)), {'中文短信测试', 'hello'})
            self.assertEqual(set(self.ids(1)), {'你好😀👍 emoji'})
            self.assertEqual(self.rpc(shell, slot=0, id=self.ids(0)['中文短信测试'], sim=True),
                             {'ok': 1, 'sim': 'deleted'})
            log = self.at_log()
            self.assertEqual({(slot, atdir) for slot, atdir, _ in log}, {('0', '')})
            self.assertEqual(self.deletes(log), ['AT+CMGD=1'])
            self.assertEqual(self.on_sim(0), {2: HELLO['pdu']})
            self.assertEqual(self.on_sim(1), {1: EMOJI['pdu']})

    def test_a_failed_sim_delete_is_reported_and_keeps_the_local_copy(self):
        for shell in self.each_shell():
            for name, switches, deleted in (('refused', {'refuse': ['3']}, ['AT+CMGD=3']),
                                            ('incomplete listing', {'omit': ['4']}, []),
                                            ('listing error', {'cmgl_error': True}, [])):
                with self.subTest(case=name):
                    self.fresh({0: {3: CHINESE, 4: HELLO}})
                    self.import_pdus(shell, 0, [CHINESE])
                    self.switch(0, **switches)
                    reply = self.rpc(shell, id=self.ids()['中文短信测试'], sim=True)
                    self.assertEqual(reply['ok'], 0)
                    self.assertTrue(reply['error'].endswith('the local copy was kept'), reply['error'])
                    log = self.at_log()
                    self.assertEqual(self.deletes(log), deleted)
                    self.assertEqual([c for _, _, c in log][-2:], ['AT+CMGF=0', 'AT+CNMI=2,1,0,0,0'])
                    self.assertIn('中文短信测试', self.ids())
                    self.assertEqual(self.tombstones(), set())
                    self.assertIn(3, self.on_sim(0))

    def test_text_mode_records_keep_their_lookup_and_are_rechecked_before_deletion(self):
        # `mu300-sms sync` without a card slot (the CLI) stores md5(from|scts|body) as text mode shows them
        for shell in self.each_shell():
            self.fresh({'n': {3: CHINESE, 4: EMOJI}})
            r = self.script(shell, SMS, 'sync', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            ids = self.ids()
            self.assertIn('coding: ucs2\n', (self.pool / 'msg' / ids['中文短信测试']).read_text(encoding='utf-8'))
            self.at_log()
            self.switch('n', after_list={'3': HELLO})
            r = self.script(shell, SMS, 'delete', ids['中文短信测试'], '--sim', MU300_SMS_POOL=self.pool, **self.base)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('changed', r.stderr)
            self.assertEqual(self.deletes(self.at_log()), [])
            self.assertIn('中文短信测试', self.ids())
            r = self.script(shell, SMS, 'delete', ids['你好😀👍 emoji'], '--sim', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('SIM: deleted storage index 4', r.stdout)
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=4'])
            # index 3 now holds another message: this one is no longer on the SIM
            r = self.script(shell, SMS, 'delete', ids['中文短信测试'], '--sim', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('is not on the SIM', r.stdout)
            self.assertEqual(self.deletes(self.at_log()), [])
            self.assertEqual(self.on_sim('n'), {3: HELLO['pdu']})


@unittest.skipUnless(shutil.which('node'), 'Node.js runs the LuCI view')
class SmsViewDelete(unittest.TestCase):
    def test_the_choice_is_sent_and_every_outcome_is_shown(self):
        code = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
let calls = [], replies = [], notes = [], choice = 'sim', reloads = 0;
const M = {
    choiceBox: () => Promise.resolve(choice),
    callSmsDel: (...a) => { calls.push(a); const r = replies.shift();
                            return r instanceof Error ? Promise.reject(r) : Promise.resolve(r); },
    translate: x => x
};
const view = vm.runInNewContext('(function(){' + fs.readFileSync(process.argv[1], 'utf8') + '})()', {
    view: { extend: o => o }, M, Promise,
    L: { resolveDefault: (p, d) => p.catch(() => d), bind: (f, o) => f.bind(o) }
});
view.cache = {};
view.note = (text, kind) => { notes.push([text, kind]); };
view.reload = () => { reloads++; };
const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
const del = async (id, reply) => { replies = [reply]; notes = []; view.delMsg(id); await flush(); return notes; };
(async () => {
    // "Local + SIM" sends a boolean true; the reply says whether the SIM still had it
    assert.deepStrictEqual(await del('000001', { ok: 1, sim: 'deleted' }), [['已删除（本地 + SIM）', 'success']]);
    assert.deepStrictEqual(calls.pop(), ['000001', true]);
    assert.deepStrictEqual(await del('000002', { ok: 1, sim: 'absent' }),
                           [['SIM 上没有这条短信，已删除本地副本', 'success']]);
    // rpcd answers ok:0 (a number) on failure; it is shown as a failure and nothing is reloaded
    let before = reloads;
    assert.deepStrictEqual(await del('000003', { ok: 0, error: 'SIM deletion failed: x; the local copy was kept' }),
                           [['删除失败: SIM deletion failed: x; the local copy was kept', 'error']]);
    assert.strictEqual(reloads, before);
    // a rejected call or no reply at all is a failure too
    assert.deepStrictEqual(await del('000004', new Error('查看卡槽已改变，请重新确认操作')),
                           [['删除失败: 查看卡槽已改变，请重新确认操作', 'error']]);
    assert.deepStrictEqual(await del('000005', null), [['删除失败', 'error']]);
    assert.strictEqual(reloads, before);
    // "Local only" sends false
    choice = 'local';
    assert.deepStrictEqual(await del('000006', { ok: 1 }), [['已删除（仅本地）', 'success']]);
    assert.deepStrictEqual(calls.pop(), ['000006', false]);
    assert.strictEqual(reloads, before + 1);
    // cancel sends nothing
    choice = null; const n = calls.length;
    assert.deepStrictEqual(await del('000007', { ok: 1 }), []);
    assert.strictEqual(calls.length, n);
    console.log('SMS view delete: choice, deleted, absent, failures and cancel OK');
})().catch(e => { console.error(e); process.exitCode = 1; });
'''
        result = subprocess.run(['node', '-e', code, str(VIEW)], capture_output=True, text=True, timeout=60,
                                env=dict(os.environ))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
