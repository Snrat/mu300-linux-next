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
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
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
# gone_after_list (indexes freed right after a listing), omit (indexes a listing leaves out), refuse (indexes CMGD
# refuses), cmgl_error, urc_after (a +CMTI inside a list), arrive {command: {index: entry}} (messages received and
# stored on the SIM when the modem handles that exact command, before it answers: an arrival during a deletion, as
# the receive mode AT+CNMI=2,1 stores it), and plan {command: [outcome, ...]}: the next uses of that exact command end
# as listed, then as usual again. Outcomes, as the real mu300-at reports them:
#   busy    - its client lock or SIM gate gave up: "mu300-at: busy", exit 1, the modem never sees the command
#   timeout - the modem carries the command out, the client gets no final line: exit 1 without a reply
#   error / cms - the modem answers ERROR / +CMS ERROR: 500 and does nothing
#   empty   - the modem answers a bare OK (a read that finds no message) and does nothing
#   answer  - as usual
FAKE_MODEM = r'''
import json, os, sys
log = os.environ['STUBLOG']
cmd = sys.argv[-1]
slot = 'n'
if cmd.startswith('AT+SPACTCARD='):
    slot, cmd = cmd[13], 'AT' + cmd[cmd.index(';') + 1:]
path = os.path.join(log, 'sim%s.json' % slot)
state = json.load(open(path)) if os.path.exists(path) else {'total': 50, 'entries': {}}
entries, mode = state['entries'], state.get('mode', 0)
plan = state.get('plan', {}).get(cmd) or []
how = plan.pop(0) if plan else 'answer'
with open(os.path.join(log, 'at.log'), 'a') as f:
    f.write('%s|%s|%s\n' % (slot, os.environ.get('MU300_AT_DIR', ''), ('(busy) ' if how == 'busy' else '') + cmd))
if how == 'busy':
    json.dump(state, open(path, 'w'))
    sys.stderr.write('mu300-at: busy\n')
    sys.exit(1)
entries.update(state.get('arrive', {}).pop(cmd, {}))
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
if how in ('error', 'cms'):
    out = ['ERROR' if how == 'error' else '+CMS ERROR: 500']
elif how == 'empty':
    out = ['OK']
elif cmd == 'AT+CPMS="SM"':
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
    for idx in state.pop('gone_after_list', []):
        entries.pop(idx, None)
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
if how == 'timeout':
    sys.stderr.write('mu300-at: modem returned no final response\n')
    sys.exit(1)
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


class SimPool(ShellTest):
    """The scripts' pools and the stand-in modem's SIMs."""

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

    def rpc(self, shell, slot='0', method='sms_delete', env=(), **args):
        payload = dict(args, slot=str(slot))
        r = self.script(shell, RPC, 'call', method, stdin=json.dumps(payload, ensure_ascii=False),
                        **{**dict(MU300_SMS_BIN=self.sms_under(shell), MU300_DASH_BIN=DASH,
                                  MU300_DASH_DIR=self.tmp / 'dash', MU300_SMS_POOL=self.pool), **self.base, **dict(env)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)


@requires('linux', 'python3', why='mu300-sms reads /proc/uptime; the stand-in modem and jsonfilter run in python3')
class SimDelete(SimPool):
    def test_every_form_of_the_sim_argument_reaches_the_script(self):
        texts = [f'第{n}条 message' for n in range(1, 12)]
        stored = {n + 1: entry('1234', t, n) for n, t in enumerate(texts)}
        for shell in self.each_shell():
            self.fresh({0: stored})
            self.import_pdus(shell, 0, list(stored.values()))
            ids = self.ids()
            # true from the page, and the 1/"1"/"true" forms: the SIM copy goes, nothing else does. The last one
            # names its message by a one-digit id without the pool's zero padding ("4" is 000004)
            for n, form in enumerate([True, 1, '1', 'true'], start=1):
                with self.subTest(sim=form):
                    mid = ids[texts[n - 1]] if n < 4 else str(int(ids[texts[n - 1]]))
                    self.assertEqual(len(mid), 6 if n < 4 else 1)
                    self.assertEqual(self.rpc(shell, id=mid, sim=form), {'ok': 1, 'sim': 'deleted'})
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
            # a two-digit id without the zero padding names the same message too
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
            self.assertEqual(len(hashes), 6)   # of every part: with and without its service centre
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

    def test_delete_all_with_the_sim_stops_at_a_failure_and_keeps_that_message_and_the_older_ones(self):
        # `delete all --sim` (rpcd sms_delete with id "all" and sim; the page's "clear local pool" sends no sim) goes
        # newest first, each SIM copy before its local one. A SIM deletion that fails ends it there: that message and
        # every older one stay in the pool, and the reason names the message
        for shell in self.each_shell():
            self.fresh({0: {3: HELLO, 4: CHINESE, 5: EMOJI}})
            self.import_pdus(shell, 0, [HELLO, CHINESE, EMOJI])
            ids = self.ids()
            self.assertEqual(sorted(ids.values()), ['000001', '000002', '000003'])
            self.switch(0, refuse=['4'])
            self.assertEqual(self.rpc(shell, id='all', sim=True),
                             {'ok': 0, 'error': f"mu300-sms: message {ids['中文短信测试']}: SIM deletion failed: the modem "
                                                'refused to delete SIM storage index 4 (+CMS ERROR: 500); it and the '
                                                'remaining messages were kept'})
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=5', 'AT+CMGD=4'])
            self.assertEqual(sorted(self.on_sim(0)), [3, 4])
            self.assertEqual(set(self.ids()), {'hello', '中文短信测试'})
            self.assertEqual(self.tombstones(), {hashlib.md5(EMOJI['pdu'].encode()).hexdigest()})
            # once the modem deletes again, the rest goes from the SIM and from the pool
            self.switch(0, refuse=[])
            self.assertEqual(self.rpc(shell, id='all', sim=True), {'ok': 1, 'sim': 'deleted'})
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=4', 'AT+CMGD=3'])
            self.assertEqual(self.on_sim(0), {})
            self.assertEqual(self.ids(), {})
            self.assertEqual(self.tombstones(), {hashlib.md5(e['pdu'].encode()).hexdigest()
                                                 for e in (HELLO, CHINESE, EMOJI)})

    def failed_rpc(self, shell, mid, expect, on_sim):
        """A "Local + SIM" delete of MID that must fail with exactly EXPECT as the reason, keep the local copy and
        leave the SIM holding the indexes ON_SIM."""
        reply = self.rpc(shell, id=mid, sim=True)
        self.assertEqual(reply, {'ok': 0, 'error': f'mu300-sms: {expect}; the local copy was kept'})
        self.assertIn(mid, self.ids().values())
        self.assertEqual(self.tombstones(), set())
        self.assertEqual(sorted(self.on_sim(0)), on_sim)

    def test_refused_never_sent_and_unanswered_at_steps_are_told_apart(self):
        # The modem refusing a command, mu300-at never sending it (busy) and a command with no final answer (the
        # modem may have carried it out) leave the SIM differently, so the reason says which one happened
        no_answer = 'got no final answer (mu300-at: modem returned no final response)'
        cases = (
            ('CMGD refused', {'refuse': ['3']},
             'SIM deletion failed: the modem refused to delete SIM storage index 3 (+CMS ERROR: 500)', [3, 4]),
            ('CMGD never sent', {'plan': {'AT+CMGD=3': ['busy']}},
             'SIM deletion failed: SIM storage index 3 was not deleted: AT+CMGD=3 was not sent (mu300-at: busy)',
             [3, 4]),
            ('CMGD carried out, no final answer', {'plan': {'AT+CMGD=3': ['timeout']}},
             f'SIM deletion failed: SIM storage index 3 may or may not have been deleted: AT+CMGD=3 {no_answer}', [4]),
            ('pause never sent', {'plan': {'AT+CNMI=2,1,0,0,0': ['busy']}},
             'SIM deletion failed: AT+CNMI=2,1,0,0,0 was not sent (mu300-at: busy); nothing deleted', [3, 4]),
            ('pause unanswered', {'plan': {'AT+CNMI=2,1,0,0,0': ['timeout']}},
             f'SIM deletion failed: AT+CNMI=2,1,0,0,0 {no_answer}; nothing deleted', [3, 4]),
            # the first step, selecting the SIM storage and reading its count
            ('storage never sent', {'plan': {'AT+CPMS="SM"': ['busy']}},
             'SIM deletion failed: AT+CPMS="SM" was not sent (mu300-at: busy); nothing deleted', [3, 4]),
            ('storage refused', {'plan': {'AT+CPMS="SM"': ['cms']}},
             'SIM deletion failed: the modem refused AT+CPMS="SM" (+CMS ERROR: 500); nothing deleted', [3, 4]),
            ('storage unanswered', {'plan': {'AT+CPMS="SM"': ['timeout']}},
             f'SIM deletion failed: AT+CPMS="SM" {no_answer}; nothing deleted', [3, 4]),
            ('storage without a count', {'plan': {'AT+CPMS="SM"': ['empty']}},
             'SIM deletion failed: the SIM capacity response was invalid; nothing deleted', [3, 4]),
            ('PDU mode unanswered', {'plan': {'AT+CMGF=0': ['timeout']}},
             f'SIM deletion failed: AT+CMGF=0 {no_answer}; nothing deleted', [3, 4]),
            ('listing unanswered', {'plan': {'AT+CMGL=4': ['timeout']}},
             f'SIM deletion failed: the SIM PDU listing failed: AT+CMGL=4 {no_answer}; nothing deleted', [3, 4]),
            # the count again after the listing, without which the listing proves nothing
            ('count after the listing never sent', {'plan': {'AT+CPMS="SM"': ['answer', 'busy']}},
             'SIM deletion failed: the count after the SIM listing failed: AT+CPMS="SM" was not sent (mu300-at: '
             'busy); nothing deleted', [3, 4]),
            ('count after the listing refused', {'plan': {'AT+CPMS="SM"': ['answer', 'error']}},
             'SIM deletion failed: the count after the SIM listing failed: the modem refused AT+CPMS="SM" (ERROR); '
             'nothing deleted', [3, 4]),
            ('count after the listing unanswered', {'plan': {'AT+CPMS="SM"': ['answer', 'timeout']}},
             f'SIM deletion failed: the count after the SIM listing failed: AT+CPMS="SM" {no_answer}; nothing '
             'deleted', [3, 4]),
            ('count after the listing missing', {'plan': {'AT+CPMS="SM"': ['answer', 'empty']}},
             'SIM deletion failed: the SIM capacity response after the listing was invalid; nothing deleted', [3, 4]),
            # freed between the listing and the re-read: empty, not "changed"
            ('emptied before the re-read', {'gone_after_list': ['3']},
             'SIM deletion failed: SIM storage index 3 is empty now (+CMS ERROR: 321); nothing was deleted there', [4]),
            ('re-read finds no message', {'plan': {'AT+CMGR=3': ['empty']}},
             'SIM deletion failed: SIM storage index 3 holds no message now; nothing was deleted there', [3, 4]),
            ('re-read refused', {'plan': {'AT+CMGR=3': ['cms']}},
             'SIM deletion failed: the modem refused to read SIM storage index 3 back (+CMS ERROR: 500), so it was '
             'not deleted', [3, 4]),
            ('re-read never sent', {'plan': {'AT+CMGR=3': ['busy']}},
             'SIM deletion failed: SIM storage index 3 could not be re-read (AT+CMGR=3 was not sent (mu300-at: '
             'busy)), so it was not deleted', [3, 4]),
        )
        for shell in self.each_shell():
            for name, switches, expect, on_sim in cases:
                with self.subTest(case=name):
                    self.fresh({0: {3: CHINESE, 4: HELLO}})
                    self.import_pdus(shell, 0, [CHINESE])
                    self.switch(0, **switches)
                    self.failed_rpc(shell, self.ids()['中文短信测试'], expect, on_sim)
                    log = self.at_log()
                    reached = name in ('CMGD refused', 'CMGD carried out, no final answer')
                    self.assertEqual(self.deletes(log), ['AT+CMGD=3'] if reached else [])
                    if name == 'CMGD never sent':
                        self.assertIn('(busy) AT+CMGD=3', [c for _, _, c in log])
                    if name.startswith('pause'):
                        self.assertEqual(len(log), 1, 'nothing follows a pause that failed')
                    if name.startswith('storage'):
                        self.assertEqual([c.replace('(busy) ', '') for _, _, c in log],
                                         ['AT+CNMI=2,1,0,0,0', 'AT+CPMS="SM"', 'AT+CMGF=0', 'AT+CNMI=2,1,0,0,0'],
                                         'nothing is listed or read when the storage step failed')
            # a long message: the reason lists the parts already deleted, and asking again deletes what is left
            for how, expect, on_sim in (
                    ('busy', 'SIM storage index 5 was not deleted: AT+CMGD=5 was not sent (mu300-at: busy)', [2, 5, 8]),
                    ('timeout', f'SIM storage index 5 may or may not have been deleted: AT+CMGD=5 {no_answer}', [2, 8])):
                with self.subTest(long=how):
                    self.fresh({0: {2: LONG[0], 5: LONG[1], 7: LONG[2], 8: HELLO}})
                    self.import_pdus(shell, 0, LONG)
                    lid = self.ids()['第一段😀，第二段👍，第三段完。']
                    self.switch(0, plan={'AT+CMGD=5': [how]})
                    self.failed_rpc(shell, lid, f'SIM deletion failed: {expect} (already deleted: 7)', on_sim)
                    self.assertEqual(self.rpc(shell, id=lid, sim=True), {'ok': 1, 'sim': 'deleted'})
                    self.assertEqual(self.on_sim(0), {8: HELLO['pdu']})

    def test_a_receive_mode_that_is_not_restored_fails_the_delete(self):
        # AT+CMGF=0 then AT+CNMI=2,1,0,0,0 put the receive mode back after the SIM side; if that fails, the page
        # hears what the SIM side did and what did not come back, and the local copy stays
        no_answer = 'got no final answer (mu300-at: modem returned no final response)'
        cases = (
            ('PDU mode refused after deleting', {3: CHINESE, 4: HELLO}, {'plan': {'AT+CMGF=0': ['answer', 'error']}},
             'the SIM side finished (deleted storage index 3 for message {id}), but the receive mode was not '
             'restored: the modem refused AT+CMGF=0 (ERROR)', [4], ['AT+CMGD=3', 'AT+CPMS="SM"', 'AT+CMGF=0']),
            ('CNMI unanswered after deleting', {3: CHINESE, 4: HELLO},
             {'plan': {'AT+CNMI=2,1,0,0,0': ['answer', 'timeout']}},
             'the SIM side finished (deleted storage index 3 for message {id}), but the receive mode was not '
             f'restored: AT+CNMI=2,1,0,0,0 {no_answer}', [4], ['AT+CMGF=0', 'AT+CNMI=2,1,0,0,0']),
            ('not on the SIM', {4: HELLO}, {'plan': {'AT+CMGF=0': ['answer', 'cms']}},
             'the SIM side finished (message {id} is not on the SIM), but the receive mode was not restored: the '
             'modem refused AT+CMGF=0 (+CMS ERROR: 500)', [4], ['AT+CMGL=4', 'AT+CPMS="SM"', 'AT+CMGF=0']),
            ('after a refused delete', {3: CHINESE, 4: HELLO},
             {'refuse': ['3'], 'plan': {'AT+CMGF=0': ['answer', 'error']}},
             'SIM deletion failed: the modem refused to delete SIM storage index 3 (+CMS ERROR: 500); the receive '
             'mode was not restored either: the modem refused AT+CMGF=0 (ERROR)', [3, 4], ['AT+CMGD=3', 'AT+CMGF=0']),
        )
        for shell in self.each_shell():
            for name, sim, switches, expect, on_sim, tail in cases:
                with self.subTest(case=name):
                    self.fresh({0: sim})
                    self.import_pdus(shell, 0, [CHINESE])
                    self.switch(0, **switches)
                    mid = self.ids()['中文短信测试']
                    self.failed_rpc(shell, mid, expect.format(id=mid), on_sim)
                    cmds = [c for _, _, c in self.at_log()]
                    self.assertEqual(cmds[-len(tail):], tail)

    def test_a_text_listing_that_failed_or_may_be_short_never_means_not_on_the_sim(self):
        # Text-mode records (`mu300-sms sync` without a card slot) are found in the text listing. A listing that
        # failed in a way it does not recognise as an error, or that shows fewer messages than CPMS counts, may have
        # left the message out: that is a failure, never "not on the SIM" (which deletes the local copy for good)
        unknown = ', so whether message {id} is still on the SIM is unknown; nothing deleted'
        cases = (
            # CMGL="ALL" gives +CMS ERROR, the CMGL=4 fallback a plain ERROR
            ('plain ERROR after the fallback', {3: CHINESE, 4: EMOJI}, {'cmgl_error': True},
             'the SIM listing ended in ERROR'),
            ('plain ERROR', {3: CHINESE, 4: EMOJI}, {'plan': {'AT+CMGL="ALL"': ['error']}},
             'the SIM listing ended in ERROR'),
            ('no final answer', {3: CHINESE, 4: EMOJI}, {'plan': {'AT+CMGL="ALL"': ['timeout']}},
             'the SIM listing got no answer from mu300-at (busy, or no final response)'),
            ('never sent', {3: CHINESE, 4: EMOJI}, {'plan': {'AT+CMGL="ALL"': ['busy']}},
             'the SIM listing got no answer from mu300-at (busy, or no final response)'),
            ('short listing', {3: CHINESE, 4: EMOJI}, {'omit': ['3']},
             'the SIM listing showed 1 of 2 stored messages'),
            # neither listing works, so slots are read one by one; three empty ones in a row end the scan
            ('short slot scan', {4: EMOJI, 9: CHINESE},
             {'plan': {'AT+CMGL="ALL"': ['cms'], 'AT+CMGL=4': ['cms']}},
             'the SIM slot scan showed 0 of 2 stored messages'),
        )
        for shell in self.each_shell():
            self.fresh({'n': {3: CHINESE, 4: EMOJI}})
            r = self.script(shell, SMS, 'sync', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            ids = self.ids()
            cid = ids['中文短信测试']
            for name, sim, switches, why in cases:
                with self.subTest(case=name):
                    self.set_sim('n', sim, **switches)
                    self.at_log()
                    r = self.script(shell, SMS, 'delete', cid, '--sim', MU300_SMS_POOL=self.pool, **self.base)
                    self.assertNotEqual(r.returncode, 0, r.stdout)
                    self.assertEqual(r.stderr.strip().splitlines()[-1],
                                     f'mu300-sms: SIM deletion failed: {why}{unknown.format(id=cid)}; '
                                     'the local copy was kept')
                    self.assertNotIn('not on the SIM', r.stdout)
                    self.assertEqual(self.deletes(self.at_log()), [])
                    self.assertIn('中文短信测试', self.ids())
                    self.assertEqual(self.tombstones(), set())
                    self.assertEqual(sorted(self.on_sim('n')), sorted(sim))
            # a listing that cannot even start (text mode refused, or never sent) lists nothing at all
            for switches, why in (({'plan': {'AT+CMGF=1': ['error']}}, 'the modem refused AT+CMGF=1 (ERROR)'),
                                  ({'plan': {'AT+CMGF=1': ['busy']}}, 'AT+CMGF=1 was not sent (mu300-at: busy)')):
                with self.subTest(case=why):
                    self.set_sim('n', {3: CHINESE, 4: EMOJI}, **switches)
                    self.at_log()
                    r = self.script(shell, SMS, 'delete', cid, '--sim', MU300_SMS_POOL=self.pool, **self.base)
                    self.assertNotEqual(r.returncode, 0, r.stdout)
                    self.assertEqual(r.stderr.strip().splitlines()[-1],
                                     f'mu300-sms: SIM deletion failed: cannot list the SIM storage ({why}); nothing '
                                     'deleted; the local copy was kept')
                    self.assertEqual([c for _, _, c in self.at_log() if 'CMGL' in c or 'CMGD' in c], [])
                    self.assertIn('中文短信测试', self.ids())
                    self.assertEqual(self.tombstones(), set())
                    self.assertEqual(sorted(self.on_sim('n')), [3, 4])
            # a slot scan that reaches every stored message is complete: found, it is deleted ...
            self.set_sim('n', {3: CHINESE, 4: EMOJI}, plan={'AT+CMGL="ALL"': ['cms'], 'AT+CMGL=4': ['cms']})
            r = self.script(shell, SMS, 'delete', cid, '--sim', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f'SIM: deleted storage index 3 for message {cid}', r.stdout)
            self.assertEqual(self.on_sim('n'), {4: EMOJI['pdu']})
            # ... and missing from it, the message is not on the SIM
            self.set_sim('n', {1: HELLO}, plan={'AT+CMGL="ALL"': ['cms'], 'AT+CMGL=4': ['cms']})
            r = self.script(shell, SMS, 'delete', ids['你好😀👍 emoji'], '--sim', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('is not on the SIM', r.stdout)
            self.assertEqual(self.ids(), {})
            self.assertEqual(self.on_sim('n'), {1: HELLO['pdu']})

    # The receive mode (AT+CNMI=2,1) stores new messages on the SIM while a deletion lists it. One that arrives
    # mid-listing can fill a slot the listing has not reached, so the listing shows as many messages as were counted
    # before it while it misses this one (a slot scan stops at three empty slots in a row; a modem may leave an entry
    # out of a listing). The store is counted again after the listing; a listing short of either count deletes
    # nothing, keeps the local copy and never says "not on the SIM"
    def text_record(self, shell):
        """The pool id of 中文短信测试 imported by the CLI's `mu300-sms sync` without a card slot (text mode)."""
        self.fresh({'n': {3: CHINESE, 4: EMOJI}})
        r = self.script(shell, SMS, 'sync', MU300_SMS_POOL=self.pool, **self.base)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.ids()['中文短信测试']

    def test_a_message_arriving_during_a_text_listing_never_makes_it_look_complete(self):
        no_listing = {'AT+CMGL="ALL"': ['cms'], 'AT+CMGL=4': ['cms']}
        unknown = ', so whether message {id} is still on the SIM is unknown; nothing deleted; the local copy was kept'
        for shell in self.each_shell():
            for name, sim, switches, why, on_sim in (
                    # neither listing works, so slots are read one by one: a message arrives in slot 4 as slot 1 is
                    # read, slots 1-4 make the 4 counted before, and slots 5-7 end the scan short of slot 8
                    ('slot scan', {1: HELLO, 2: EMOJI, 3: OTHER_LONG[0], 8: CHINESE},
                     {'plan': no_listing, 'arrive': {'AT+CMGR=1': {'4': OTHER_LONG[1]}}},
                     'the SIM slot scan showed 4 of 5 stored messages (4 when it began)', [1, 2, 3, 4, 8]),
                    # the listing leaves this message out and shows one that arrived just before it instead
                    ('listing', {1: HELLO, 3: CHINESE}, {'omit': ['3'], 'arrive': {'AT+CMGL="ALL"': {'2': EMOJI}}},
                     'the SIM listing showed 2 of 3 stored messages (2 when it began)', [1, 2, 3])):
                with self.subTest(case=name):
                    cid = self.text_record(shell)
                    self.set_sim('n', sim, **switches)
                    self.at_log()
                    r = self.script(shell, SMS, 'delete', cid, '--sim', MU300_SMS_POOL=self.pool, **self.base)
                    self.assertNotEqual(r.returncode, 0, r.stdout)
                    self.assertEqual(r.stderr.strip().splitlines()[-1],
                                     f'mu300-sms: SIM deletion failed: {why}{unknown.format(id=cid)}')
                    self.assertNotIn('not on the SIM', r.stdout)
                    cmds = [c for _, _, c in self.at_log()]
                    self.assertEqual(self.deletes([('', '', c) for c in cmds]), [])
                    self.assertEqual(cmds.count('AT+CPMS="SM"'), 2, 'counted before and after the listing')
                    self.assertIn('中文短信测试', self.ids())
                    self.assertEqual(self.tombstones(), set())
                    self.assertEqual(sorted(self.on_sim('n')), on_sim)
            # an arrival the listing does show leaves it complete: missing from it, the message is not on the SIM
            cid = self.text_record(shell)
            self.set_sim('n', {1: HELLO}, arrive={'AT+CMGL="ALL"': {'2': EMOJI}})
            r = self.script(shell, SMS, 'delete', cid, '--sim', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(f'SIM: message {cid} is not on the SIM', r.stdout)
            self.assertNotIn('中文短信测试', self.ids())
            self.assertEqual(sorted(self.on_sim('n')), [1, 2])

    def test_a_message_arriving_during_the_pdu_listing_never_makes_it_look_complete(self):
        for shell in self.each_shell():
            # a single message the AT+CMGL=4 listing leaves out, and the middle part of a long one. By the count
            # before alone, the first was "not on the SIM" and the other two parts of the second were deleted as if
            # they were all of it
            for name, sim, omit, arrival, imported, text, why, on_sim in (
                    ('single', {3: CHINESE, 4: HELLO}, ['3'], {'5': EMOJI}, [CHINESE], '中文短信测试',
                     'the SIM listing showed 2 of 3 stored messages (2 when it began)', [3, 4, 5]),
                    ('long', {2: LONG[0], 5: LONG[1], 7: LONG[2]}, ['5'], {'1': HELLO}, LONG,
                     '第一段😀，第二段👍，第三段完。', 'the SIM listing showed 3 of 4 stored messages (3 when it began)',
                     [1, 2, 5, 7])):
                with self.subTest(case=name):
                    self.fresh({0: sim})
                    self.import_pdus(shell, 0, imported)
                    self.switch(0, omit=omit, arrive={'AT+CMGL=4': arrival})
                    self.failed_rpc(shell, self.ids()[text], f'SIM deletion failed: {why}; nothing deleted', on_sim)
                    cmds = [c for _, _, c in self.at_log()]
                    self.assertEqual(self.deletes([('', '', c) for c in cmds]), [])
                    self.assertEqual(cmds[cmds.index('AT+CMGL=4') + 1], 'AT+CPMS="SM"', 'counted again at once')
            # arrivals the listing does show: found, a message is deleted; missing, it is not on the SIM
            self.fresh({0: {3: CHINESE, 4: HELLO}})
            self.import_pdus(shell, 0, [CHINESE, EMOJI])
            self.switch(0, arrive={'AT+CMGL=4': {'5': OTHER_LONG[0]}})
            self.assertEqual(self.rpc(shell, id=self.ids()['中文短信测试'], sim=True), {'ok': 1, 'sim': 'deleted'})
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=3'])
            self.switch(0, arrive={'AT+CMGL=4': {'6': OTHER_LONG[1]}})
            self.assertEqual(self.rpc(shell, id=self.ids()['你好😀👍 emoji'], sim=True), {'ok': 1, 'sim': 'absent'})
            self.assertEqual(self.deletes(self.at_log()), [])
            self.assertEqual(sorted(self.on_sim(0)), [4, 5, 6])
            self.assertEqual(self.ids(), {})

    def test_text_mode_records_keep_their_lookup_and_are_rechecked_before_deletion(self):
        # `mu300-sms sync` without a card slot (the CLI) stores md5(from|scts|body) as text mode shows them
        for shell in self.each_shell():
            self.fresh({'n': {3: CHINESE, 4: EMOJI}})
            r = self.script(shell, SMS, 'sync', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            ids = self.ids()
            self.assertIn('coding: ucs2\n', (self.pool / 'msg' / ids['中文短信测试']).read_text(encoding='utf-8'))
            self.at_log()
            # freed between the listing and the re-read, or read back without a message: kept, and said so
            for switches, why in (({'gone_after_list': ['3']}, 'is empty now (+CMS ERROR: 321)'),
                                  ({'plan': {'AT+CMGR=3': ['empty']}}, 'holds no message now')):
                with self.subTest(reread=why):
                    self.set_sim('n', {3: CHINESE, 4: EMOJI}, **switches)
                    r = self.script(shell, SMS, 'delete', ids['中文短信测试'], '--sim', MU300_SMS_POOL=self.pool,
                                    **self.base)
                    self.assertNotEqual(r.returncode, 0, r.stdout)
                    self.assertEqual(r.stderr.strip().splitlines()[-1],
                                     f'mu300-sms: SIM deletion failed: SIM storage index 3 {why}; nothing was deleted '
                                     'there; the local copy was kept')
                    self.assertEqual(self.deletes(self.at_log()), [])
                    self.assertIn('中文短信测试', self.ids())
            self.set_sim('n', {3: CHINESE, 4: EMOJI})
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


PAUSE, CPMS, PDU_MODE, LIST = 'AT+CNMI=2,1,0,0,0', 'AT+CPMS="SM"', 'AT+CMGF=0', 'AT+CMGL=4'


@requires('linux', 'python3', why='mu300-sms reads /proc/uptime; the stand-in modem and jsonfilter run in python3')
class DeleteConversation(SimPool):
    """The page's "delete conversation": sms_thread names the messages, sms_delete_many takes them a batch at a time
    (`mu300-sms thread` and `mu300-sms delete-many`)."""

    def many(self, shell, ids, sim=True, **more):
        return self.rpc(shell, method='sms_delete_many', ids=','.join(ids), sim=sim, **more)

    def said(self, reply, deleted=0, absent=0, gone=0, later=(), kept=(), stopped=''):
        """REPLY has these counts, and KEPT ({id: why}) in its list; returns {id: the reason in words}."""
        self.assertEqual({k: v for k, v in reply.items() if k != 'kept'},
                         dict(ok=1, deleted=deleted, absent=absent, gone=gone, later=list(later), stopped=stopped))
        self.assertEqual({k['id']: k['why'] for k in reply['kept']}, dict(kept))
        self.assertEqual(len(reply['kept']), len(dict(kept)))
        return {k['id']: k['error'] for k in reply['kept']}

    def commands(self):
        return [cmd for _, _, cmd in self.at_log()]

    def write(self, mid, peer, body='text', field='from', slot=0):
        """A pool record written by hand: sent (field "to") or, like an undecoded one, with any address."""
        folder = self.pool_of(slot) / 'msg'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / mid).write_text(
            f'id: {mid}\ndir: {"mo" if field == "to" else "mt"}\nstatus: read\n{field}: {peer}\n'
            f'scts: 26/12/26,10:00:00\nsource: sim\nsim_index: \ncoding: ucs2\nfingerprint: '
            f'{hashlib.md5(mid.encode()).hexdigest()}\nlength: 4\n\n{body}\n', encoding='utf-8')

    def test_a_conversation_is_every_message_with_exactly_the_same_address(self):
        a, b = '10690123456789012345', '10690123456789012399'       # the page's list shows 18 characters of them
        self.assertEqual(a[:18], b[:18])
        self.assertEqual(float(a), float(b), 'awk would call these two the same number')
        for shell in self.each_shell():
            self.fresh({})
            for n, (peer, field) in enumerate(((a, 'from'), (b, 'from'), (a, 'to'), ('+8613900000000', 'from'),
                                               ('8613900000000', 'from'), ('My "Bank" \\1', 'from'), (a, 'from')), 1):
                # a body may look like a header; only the header counts
                self.write(f'{n:06d}', peer, body=f'from: {b}\n\nto: {a}', field=field)
            self.write('000007', b, slot=1)
            for mid, address, ids in (('000007', a, ['000007', '000003', '000001']), ('3', a, ['000007', '000003', '000001']),
                                      ('000002', b, ['000002']), ('000004', '+8613900000000', ['000004']),
                                      ('000005', '8613900000000', ['000005']), ('000006', 'My "Bank" \\1', ['000006'])):
                with self.subTest(id=mid):
                    self.assertEqual(self.rpc(shell, method='sms_thread', id=mid), {'ok': 1, 'address': address, 'ids': ids})
            # the other card has its own pool, with ids of its own
            self.assertEqual(self.rpc(shell, slot=1, method='sms_thread', id='7'), {'ok': 1, 'address': b, 'ids': ['000007']})
            # several ids: the first that still exists; none: the conversation is gone
            self.assertEqual(self.rpc(shell, method='sms_thread', id='000099,000002,000001')['ids'], ['000002'])
            reply = self.rpc(shell, method='sms_thread', id='000099,000098')
            self.assertEqual((reply['ok'], reply['gone']), (0, 1))
            self.assertEqual(self.at_log(), [])
            # deleting one of the two leaves the other
            self.said(self.many(shell, ['000007', '000003', '000001'], sim=False), deleted=3)
            self.assertEqual(sorted(f.name for f in (self.pool / 'msg').iterdir()), ['000002', '000004', '000005', '000006'])
            self.assertTrue((self.pool_of(1) / 'msg/000007').exists())

    def test_the_arguments_are_checked_before_anything_is_deleted(self):
        for shell in self.each_shell():
            self.fresh({0: {1: HELLO}})
            self.import_pdus(shell, 0, [HELLO])
            for ids in ('', 'all', '1,', ',1', '1,,2', '1 2', '1;2', '../1', '1\n2', '-1', '1234567890',
                        ','.join(str(n) for n in range(1, 22))):
                with self.subTest(ids=ids):
                    self.assertEqual(self.rpc(shell, method='sms_delete_many', ids=ids, sim=True)['ok'], 0)
                    self.assertEqual(self.rpc(shell, method='sms_thread', id=ids)['ok'], 0)
            for sim in ('yes', 2, '--sim'):
                self.assertEqual(self.rpc(shell, method='sms_delete_many', ids='1', sim=sim)['ok'], 0)
            r = self.script(shell, SMS, 'delete-many', '1', 'all', MU300_SMS_POOL=self.pool, **self.base)
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(self.at_log(), [])
            self.assertEqual(set(self.ids()), {'hello'})
            # twenty are accepted, the zero padding is optional, and an id named twice is one message
            self.said(self.many(shell, [str(n) for n in range(1, 21)], sim=False), deleted=1, gone=19)
            self.write('000001', '1234')
            self.said(self.many(shell, ['1', '000001'], sim=False), deleted=1)

    def test_twenty_messages_cost_one_listing(self):
        texts = [f'第{n}条' for n in range(1, 21)]
        stored = {n: entry('1234', t, n) for n, t in enumerate(texts, 1)}
        for shell in self.each_shell():
            # the usual state: mu300-smsd imported them and freed the SIM, so there is nothing to list
            self.fresh({0: {}})
            self.import_pdus(shell, 0, list(stored.values()))
            ids = sorted(self.ids().values(), reverse=True)
            self.said(self.many(shell, ids), absent=20)
            self.assertEqual(self.commands(), [PAUSE, CPMS, PDU_MODE, PAUSE])
            self.assertEqual(self.ids(), {})
            # all of them still on the SIM, among others: 2 commands for each and 8 around them (one by one: 200)
            self.fresh({0: {**stored, 30: CHINESE, 31: EMOJI}})
            self.import_pdus(shell, 0, list(stored.values()) + [EMOJI])
            ids = [i for t, i in self.ids().items() if t in texts]
            self.said(self.many(shell, ids), deleted=20)
            cmds = self.commands()
            self.assertEqual((cmds[:5], cmds[-3:]), ([PAUSE, CPMS, PDU_MODE, LIST, CPMS], [CPMS, PDU_MODE, PAUSE]))
            self.assertEqual(sorted(cmds[5:-3]), sorted([f'AT+CMG{x}={n}' for n in stored for x in 'RD']))
            for read, delete in zip(cmds[5:-3:2], cmds[6:-3:2]):
                self.assertEqual(delete, read.replace('CMGR', 'CMGD'), 're-read right before its own deletion')
            self.assertEqual(self.on_sim(0), {30: CHINESE['pdu'], 31: EMOJI['pdu']})
            self.assertEqual(set(self.ids()), {'你好😀👍 emoji'})
            self.assertEqual(self.tombstones(), {hashlib.md5(e['pdu'].encode()).hexdigest() for e in stored.values()})
            self.assertEqual((self.pool / 'storage').read_text().split()[:3], ['SM', '2', '50'])
            # "local only" asks the modem nothing
            self.fresh({0: stored})
            self.import_pdus(shell, 0, list(stored.values()))
            self.said(self.many(shell, list(self.ids().values()), sim=False), deleted=20)
            self.assertEqual(self.commands(), [])
            self.assertEqual((self.ids(), len(self.on_sim(0)), len(self.tombstones())), ({}, 20, 20))

    def test_a_refused_a_changed_and_a_missing_message_do_not_stop_the_others(self):
        texts = ['一', '二', '三', '四', '五', '六']
        stored = {n: entry('1234', t, n) for n, t in enumerate(texts, 1)}
        for shell in self.each_shell():
            self.fresh({0: stored})
            self.import_pdus(shell, 0, list(stored.values()))
            ids = self.ids()
            order = [ids[t] for t in reversed(texts)]
            # deleted in another window meanwhile
            self.assertEqual(self.rpc(shell, id=ids['二'], sim=True), {'ok': 1, 'sim': 'deleted'})
            self.at_log()
            # the newest is refused; three changes and four is emptied between the listing and their turn
            self.switch(0, refuse=['6'], after_list={'3': EMOJI}, gone_after_list=['4'])
            why = self.said(self.many(shell, order), deleted=2, gone=1,
                            kept={ids['六']: 'refused', ids['三']: 'changed', ids['四']: 'changed'})
            self.assertIn('the modem refused to delete SIM storage index 6 (+CMS ERROR: 500)', why[ids['六']])
            self.assertIn('index 3 changed before it could be deleted', why[ids['三']])
            self.assertIn('index 4 is empty now', why[ids['四']])
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=6', 'AT+CMGD=5', 'AT+CMGD=1'])
            self.assertEqual(self.on_sim(0), {3: EMOJI['pdu'], 6: stored[6]['pdu']})
            self.assertEqual(set(self.ids()), {'三', '四', '六'})
            # asked again: what is kept is found as it is now
            self.switch(0, refuse=[])
            self.said(self.many(shell, order), deleted=1, absent=2, gone=3)
            self.assertEqual((self.on_sim(0), self.ids()), ({3: EMOJI['pdu']}, {}))

    def test_a_busy_or_silent_channel_ends_the_batch_and_keeps_the_rest(self):
        texts = ['一', '二', '三', '四']
        stored = {n: entry('1234', t, n) for n, t in enumerate(texts, 1)}
        cases = (  # name, plan, deleted, why, the SIM afterwards, commands that must not follow
            ('busy at a deletion', {'AT+CMGD=3': ['busy']}, ['四'], 'busy', [1, 2, 3]),
            ('silent at a deletion', {'AT+CMGD=3': ['timeout']}, ['四'], 'silent', [1, 2]),
            ('busy at a re-read', {'AT+CMGR=3': ['busy']}, ['四'], 'busy', [1, 2, 3]),
            ('busy at the pause', {PAUSE: ['busy']}, [], 'busy', [1, 2, 3, 4]),
            ('refused pause', {PAUSE: ['error']}, [], 'mode', [1, 2, 3, 4]),
            ('silent at the count', {CPMS: ['timeout']}, [], 'silent', [1, 2, 3, 4]),
            ('silent listing', {LIST: ['timeout']}, [], 'silent', [1, 2, 3, 4]),
            ('refused listing', {LIST: ['cms']}, [], 'unsure', [1, 2, 3, 4]),
            ('busy after the listing', {CPMS: ['answer', 'busy']}, [], 'busy', [1, 2, 3, 4]))
        for shell in self.each_shell():
            for name, plan, gone, why, on_sim in cases:
                with self.subTest(case=name):
                    self.fresh({0: stored})
                    self.import_pdus(shell, 0, list(stored.values()))
                    ids = self.ids()
                    self.switch(0, plan=plan)
                    left = [t for t in reversed(texts) if t not in gone]
                    said = self.said(self.many(shell, [ids[t] for t in reversed(texts)]), deleted=len(gone),
                                     kept={ids[t]: why for t in left}, stopped=why)
                    if gone:
                        self.assertTrue(said[ids['一']].startswith(f'not tried after message {ids["三"]}: '), said)
                    cmds = self.commands()
                    self.assertFalse([c for c in cmds if c.endswith(('=1', '=2')) and 'CMG' in c and 'CMGF' not in c], cmds)
                    if 'pause' not in name:
                        self.assertEqual(cmds[-2:], [PDU_MODE, PAUSE], 'the receive mode is restored')
                    self.assertEqual(cmds.count(LIST) + cmds.count('(busy) ' + LIST), int('listing' in name or bool(gone)))
                    self.assertEqual(sorted(self.on_sim(0)), on_sim)
                    self.assertEqual(set(self.ids()), set(left))
                    self.assertEqual(len(self.tombstones()), len(gone))

    def test_an_incomplete_listing_deletes_nothing(self):
        for shell in self.each_shell():
            self.fresh({0: {1: HELLO, 2: CHINESE, 3: EMOJI}})
            self.import_pdus(shell, 0, [HELLO, CHINESE, EMOJI])
            self.switch(0, omit=['2'])
            ids = list(self.ids().values())
            self.said(self.many(shell, ids), kept={i: 'unsure' for i in ids}, stopped='unsure')
            self.assertEqual(self.deletes(self.at_log()), [])
            self.assertEqual((len(self.on_sim(0)), len(self.ids())), (3, 3))

    def test_a_long_message_goes_with_all_its_parts_or_stays(self):
        long_text, other_text = ''.join(['第一段😀，', '第二段👍，', '第三段完。']), '还有一条 长短信'
        for shell in self.each_shell():
            stored = {1: CHINESE, 2: LONG[0], 3: OTHER_LONG[0], 5: LONG[1], 6: OTHER_LONG[1], 7: LONG[2]}
            self.fresh({0: stored})
            self.import_pdus(shell, 0, [CHINESE, *LONG, *OTHER_LONG])
            ids = self.ids()
            # a part changes: this message stays, the single one goes on; the other sender's is never touched
            self.switch(0, after_list={'5': HELLO})
            why = self.said(self.many(shell, [ids[long_text], ids['中文短信测试']]), deleted=1,
                            kept={ids[long_text]: 'changed'})
            self.assertIn('index 5 changed', why[ids[long_text]])
            self.assertIn('already deleted: 7', why[ids[long_text]])
            self.assertEqual(sorted(self.on_sim(0)), [2, 3, 5, 6])
            self.at_log()
            self.said(self.many(shell, [ids[long_text]]), deleted=1)
            self.assertEqual(self.deletes(self.at_log()), ['AT+CMGD=2'])
            self.assertEqual(self.on_sim(0), {3: OTHER_LONG[0]['pdu'], 5: HELLO['pdu'], 6: OTHER_LONG[1]['pdu']})
            self.assertEqual(set(self.ids()), {other_text})

    def test_the_other_card_is_not_touched(self):
        for shell in self.each_shell():
            # both cards hold the same messages and their pools the same ids
            self.fresh({0: {1: CHINESE, 2: HELLO}, 1: {1: CHINESE, 2: HELLO}})
            self.import_pdus(shell, 0, [CHINESE, HELLO])
            self.import_pdus(shell, 1, [CHINESE, HELLO])
            self.assertEqual(self.ids(0), self.ids(1))
            self.said(self.many(shell, list(self.ids(1).values()), slot=1), deleted=2)
            self.assertEqual({(slot, atdir) for slot, atdir, _ in self.at_log()}, {('1', '/run/mu300-at4')})
            self.assertEqual((self.on_sim(1), self.ids(1)), ({}, {}))
            self.assertEqual((len(self.on_sim(0)), len(self.ids(0))), (2, 2))
            self.said(self.many(shell, list(self.ids(0).values()), slot=0), deleted=2)
            self.assertEqual({(slot, atdir) for slot, atdir, _ in self.at_log()}, {('0', '')})
            self.assertEqual((self.on_sim(0), self.ids(0)), ({}, {}))

    def test_a_receive_mode_that_is_not_restored_keeps_what_the_sim_was_asked_about(self):
        for shell in self.each_shell():
            self.fresh({0: {3: CHINESE, 4: HELLO}})
            self.import_pdus(shell, 0, [CHINESE, EMOJI])
            self.write('000099', '5678', field='to')
            ids = self.ids()
            self.switch(0, plan={PAUSE: ['answer', 'timeout']})
            mine = [ids['中文短信测试'], ids['你好😀👍 emoji']]
            why = self.said(self.many(shell, mine + ['000099']), absent=1, kept={i: 'mode' for i in mine}, stopped='mode')
            self.assertIn(f'the SIM side finished (message {mine[0]}: deleted), but the receive mode was not restored',
                          why[mine[0]])
            self.assertIn(f'(message {mine[1]}: absent)', why[mine[1]])
            self.assertEqual((sorted(self.on_sim(0)), sorted(self.ids().values())), ([4], mine))
            self.said(self.many(shell, mine), absent=2)
            self.assertEqual(self.ids(), {})

    def test_sent_and_missing_messages_need_no_modem(self):
        for shell in self.each_shell():
            self.fresh({0: {1: HELLO}})
            self.write('000001', '1234', field='to')
            self.write('000002', '1234', field='to')
            self.said(self.many(shell, ['000003', '000002', '000001']), absent=2, gone=1)
            self.assertEqual(self.commands(), [])
            self.assertEqual(self.ids(), {})

    def test_a_batch_ends_in_time_and_says_what_is_left(self):
        for shell in self.each_shell():
            stored = {1: HELLO, 2: CHINESE, 3: EMOJI}
            self.fresh({0: stored})
            self.import_pdus(shell, 0, list(stored.values()))
            ids = sorted(self.ids().values(), reverse=True)
            for n, mid in enumerate(ids):
                # no time at all: still one message each call, the rest is named
                self.said(self.many(shell, ids[n:], env={'MU300_SMS_BATCH_S': '0'}), deleted=1, later=ids[n + 1:])
                self.assertNotIn(mid, self.ids().values())
            self.assertEqual((self.on_sim(0), self.ids()), ({}, {}))

    def test_another_sms_operation_is_reported_as_busy(self):
        for shell in self.each_shell():
            self.fresh({0: {1: HELLO}})
            self.import_pdus(shell, 0, [HELLO])
            owner = subprocess.Popen(['python3', '-c', 'import sys; sys.stdin.read()', 'mu300-sms'], stdin=subprocess.PIPE)
            try:
                (self.tmp / 'op.lock').mkdir()
                (self.tmp / 'op.lock/pid').write_text(f'{owner.pid}\n')
                reply = self.many(shell, ['000001'])
                self.assertEqual((reply['ok'], reply.get('busy')), (0, 1), reply)
                self.assertEqual((self.at_log(), set(self.ids())), ([], {'hello'}))
                # the local copies are free meanwhile
                self.said(self.many(shell, ['000001'], sim=False), deleted=1)
            finally:
                owner.communicate()
                shutil.rmtree(self.tmp / 'op.lock', ignore_errors=True)

    def test_deleted_by_another_call_while_waiting_is_gone(self):
        # the page got no answer, says the device may still be at it, and the user asks again
        self.stub('sleep', f'exec {shutil.which("sleep")} "$@"')     # the wait for the lock counts its sleeps
        for shell in self.each_shell():
            for gone in (['hello'], ['hello', '中文短信测试']):
                with self.subTest(gone=gone):
                    self.fresh({0: {1: HELLO, 2: CHINESE}})
                    self.import_pdus(shell, 0, [HELLO, CHINESE])
                    ids = self.ids()
                    replies = []
                    waiting = threading.Thread(target=lambda: replies.append(self.many(shell, sorted(ids.values()))))
                    owner = subprocess.Popen(['python3', '-c', 'import sys; sys.stdin.read()', 'mu300-sms'], stdin=subprocess.PIPE)
                    try:
                        (self.tmp / 'op.lock').mkdir()
                        (self.tmp / 'op.lock/pid').write_text(f'{owner.pid}\n')
                        waiting.start()
                        time.sleep(2)
                        for text in gone:
                            (self.pool / 'msg' / ids[text]).unlink()
                    finally:
                        shutil.rmtree(self.tmp / 'op.lock', ignore_errors=True)
                        owner.communicate()
                        waiting.join()
                    self.said(replies[0], deleted=2 - len(gone), gone=len(gone))
                    self.assertEqual(self.ids(), {})

    def test_a_record_without_a_fingerprint_stops_nothing(self):
        for shell in self.each_shell():
            self.fresh({0: {1: HELLO, 2: CHINESE, 3: EMOJI}})
            self.import_pdus(shell, 0, [HELLO, CHINESE, EMOJI])
            ids = self.ids()
            record = self.pool / 'msg' / ids['中文短信测试']
            record.write_text(re.sub('(?m)^fingerprint: .*\n', '', record.read_text(encoding='utf-8')), encoding='utf-8')
            self.said(self.many(shell, sorted(ids.values())), deleted=2, kept={record.name: 'record'})
            self.assertEqual((sorted(self.on_sim(0)), set(self.ids())), ([2], {'中文短信测试'}))

    def test_text_mode_records_share_one_text_listing(self):
        # `mu300-sms sync` without a card slot (the CLI) imports text-mode records; no slot, so no pause either
        def many(shell, *ids):
            return self.script(shell, SMS, 'delete-many', '--sim', *ids, MU300_SMS_POOL=self.pool, **self.base)
        for shell in self.each_shell():
            texts = {3: CHINESE, 4: EMOJI, 5: entry('1234', '第五条', 5)}
            self.fresh({'n': texts})
            r = self.script(shell, SMS, 'sync', MU300_SMS_POOL=self.pool, **self.base)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.import_pdus(shell, 0, [HELLO])
            ids = self.ids()
            five, chinese, emoji, hello = (ids[t] for t in ('第五条', '中文短信测试', '你好😀👍 emoji', 'hello'))
            # a listing that leaves one out: the ones it shows go, that one may still be there and stays
            self.set_sim('n', {**texts, 6: HELLO}, omit=['4'])
            r = many(shell, five, chinese, emoji)
            self.assertEqual(r.returncode, 1, r.stderr)
            lines = dict(line.split(' ', 1) for line in r.stdout.splitlines())
            self.assertEqual((lines.pop(five), lines.pop(chinese)), ('deleted', 'deleted'))
            self.assertRegex(lines.pop(emoji), r'^unsure .*showed 3 of 4 stored messages, so whether message .* is unknown')
            self.assertEqual(lines, {})
            cmds = self.commands()
            self.assertEqual((cmds.count('AT+CMGL="ALL"'), cmds.count(PAUSE)), (1, 0))
            self.assertEqual(self.deletes([('', '', c) for c in cmds]), ['AT+CMGD=5', 'AT+CMGD=3'])
            # both kinds together: one listing each
            self.switch('n', omit=[])
            r = many(shell, emoji, hello)
            self.assertEqual((r.returncode, sorted(r.stdout.splitlines())),
                             (0, sorted([f'{emoji} deleted', f'{hello} deleted'])), r.stderr)
            cmds = self.commands()
            self.assertEqual((cmds.count('AT+CMGL="ALL"'), cmds.count(LIST)), (1, 1))
            self.assertEqual((self.on_sim('n'), self.ids()), ({}, {}))

    def test_an_adapter_without_the_commands_is_reported(self):
        for name, body in (('old mu300-sms', 'echo "usage: mu300-sms list [PAGE]"; exit 2'),
                           ('one that ignores what it does not know', 'exit 0')):
            self.stub('other-sms', f'echo "$@" >> "$STUBLOG/adapter.log"; {body}')
            for shell in self.each_shell():
                for method, args in (('sms_thread', {'id': '1'}), ('sms_delete_many', {'ids': '1,2', 'sim': True})):
                    with self.subTest(adapter=name, method=method):
                        reply = self.rpc(shell, method=method, env={'MU300_SMS_BIN': self.stubs / 'other-sms'}, **args)
                        self.assertEqual(reply, {'ok': 0, 'error': '当前短信适配器不支持删除会话'})
            log = (self.tmp / 'adapter.log').read_text().splitlines()
            self.assertEqual(set(log), {'thread 1', 'delete-many --sim 1 2'}, 'and nothing else was tried instead')
            (self.tmp / 'adapter.log').unlink()

    def test_the_page_may_call_them(self):
        acl = json.loads((DASH.parents[1] / 'share/rpcd/acl.d/luci-app-mu300.json').read_text(encoding='utf-8'))
        access = acl['luci-app-mu300']
        self.assertIn('sms_thread', access['read']['ubus']['mu300dash'])
        self.assertNotIn('sms_delete_many', access['read']['ubus']['mu300dash'])
        self.assertEqual(access['write']['ubus']['mu300dash'], ['*'])
        for shell in self.each_shell():
            r = self.script(shell, RPC, 'list', MU300_SMS_POOL=self.pool, **self.base)
            methods = json.loads(r.stdout)
            self.assertEqual(list(methods['sms_thread']), ['id', 'slot'])
            self.assertEqual(list(methods['sms_delete_many']), ['ids', 'sim', 'slot'])


@unittest.skipUnless(shutil.which('node'), 'Node.js runs the LuCI view')
class SmsViewDelete(unittest.TestCase):
    def test_the_choice_is_sent_and_every_outcome_is_shown(self):
        code = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
let calls = [], replies = [], notes = [], choice = 'sim', reloads = 0, confirm = true, slot = '0';
const M = {
    choiceBox: () => Promise.resolve(choice),
    confirmBox: () => Promise.resolve(confirm),
    callSmsDel: (...a) => { calls.push(a); const r = replies.shift();
                            return r instanceof Error ? Promise.reject(r) : Promise.resolve(r); },
    translate: x => x, selectedSlot: () => slot
};
const view = vm.runInNewContext('(function(){' + fs.readFileSync(process.argv[1], 'utf8') + '})()', {
    view: { extend: o => o }, M, Promise, poll: { add: () => {} },
    L: { resolveDefault: (p, d) => p.catch(() => d), bind: (f, o) => f.bind(o) }
});
view.cache = {}; view.slot = '0';
view.note = (text, kind) => { notes.push([text, kind]); };
view.reload = () => { reloads++; };
// the page's own buttons, wired by the real wire()
const buttons = {};
view.Q = id => buttons[id] || (buttons[id] = { style: {}, addEventListener: () => {} });
view.wire({});
const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
const del = async (id, reply) => { replies = [reply]; notes = []; view.delMsg(id); await flush(); return notes; };
const clear = async reply => { replies = [reply]; notes = []; view.sel = 'x'; buttons['sms-clear'].onclick();
                               await flush(); return notes; };
(async () => {
    // "清空本地池" deletes the local pool only ('all', no SIM argument); a failure is shown, the list reloads
    let before = reloads;
    assert.deepStrictEqual(await clear({ ok: 1 }), []);
    assert.deepStrictEqual(calls.pop(), ['all']);
    assert.strictEqual(view.sel, null);
    assert.strictEqual(reloads, before + 1);
    assert.deepStrictEqual(await clear({ ok: 0, error: 'mu300-sms: busy' }), [['删除失败: mu300-sms: busy', 'error']]);
    assert.deepStrictEqual(await clear({ ok: 0 }), [['删除失败', 'error']]);
    assert.deepStrictEqual(await clear(null), [['删除失败', 'error']]);
    assert.deepStrictEqual(await clear(new Error('rejected')), [['删除失败', 'error']]);
    assert.strictEqual(reloads, before + 5);
    confirm = false; const asked = calls.length;
    assert.deepStrictEqual(await clear({ ok: 1 }), []);
    assert.strictEqual(calls.length, asked);
    assert.strictEqual(reloads, before + 5);
    // "Local + SIM" sends a boolean true; the reply says whether the SIM still had it
    assert.deepStrictEqual(await del('000001', { ok: 1, sim: 'deleted' }), [['已删除（本地 + SIM）', 'success']]);
    assert.deepStrictEqual(calls.pop(), ['000001', true]);
    assert.deepStrictEqual(await del('000002', { ok: 1, sim: 'absent' }),
                           [['SIM 上没有这条短信，已删除本地副本', 'success']]);
    // rpcd answers ok:0 (a number) on failure; it is shown as a failure and nothing is reloaded
    before = reloads;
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
    // the list on the page belongs to the other card by now: its ids would name other messages there
    choice = 'sim'; const n = calls.length;
    slot = '1';
    assert.deepStrictEqual(await del('000008', { ok: 1 }), [['删除失败: 查看卡槽已改变，请重新确认操作', 'error']]);
    slot = '0';
    // cancel sends nothing
    choice = null;
    assert.deepStrictEqual(await del('000007', { ok: 1 }), []);
    assert.strictEqual(calls.length, n);
    console.log('SMS view delete: clear pool, choice, deleted, absent, failures and cancel OK');
})().catch(e => { console.error(e); process.exitCode = 1; });
'''
        result = subprocess.run(['node', '-e', code, str(VIEW)], capture_output=True, text=True, timeout=60,
                                env=dict(os.environ))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
