"""archive-sim and the receiver around it with long messages, against the stand-in modem of test_sms_sim_delete.

A part of a long message that cannot be given to one of several messages safely keeps its SIM slot. It used to end
the archive run there, so nothing in a lower slot was ever imported, and to fail it, so mu300-smsd set the receiver up
again every five seconds for as long as the part was there. And what an older version saved in pieces is put
together before the SIM is read, without counting as a new message. No real modem, SIM, SMS pool or network.
"""
import json
import os
import shutil

from helpers import BIN, ShellTest, requires
from test_sms_multipart import old_group, pdu
from test_sms_sim_delete import CHINESE, FAKE_MODEM, HELLO, PDU_AWK, SMS

CENTRE_A, CENTRE_B, CENTRE_C = '03911111', '03912222', '03913333'


def part(text, number, smsc='00', ref=42, total=2):
    return {'stat': 1, 'pdu': pdu(text, ref=ref, part=number, total=total, smsc=smsc), 'oa': '', 'scts': '', 'body': ''}


@requires('linux', 'python3', why='mu300-sms reads /proc/uptime; the stand-in modem runs in python3')
class SimArchive(ShellTest):
    def setUp(self):
        super().setUp()
        (self.tmp / 'fake_modem.py').write_text(FAKE_MODEM)
        # the receiver's own setup, which the stand-in modem does not know
        self.stub('mu300-at', '''
case "$*" in
    *'+CPIN?') printf '+CPIN: READY\\nOK\\n'; exit ;;
    *'+CSMS=1'|*'+CPMS="SM","SM","SM"') echo "${*##*;}" >> "$STUBLOG/setup.log"; echo OK; exit ;;
esac
exec python3 "$STUBLOG/fake_modem.py" "$@"''')
        self.stub('sleep', ':')
        self.stub('sync', ':')
        self.pool = self.tmp / 'pool'
        self.base = dict(MU300_SMS_PDU_AWK=PDU_AWK, MU300_SMS_OP_LOCK=self.tmp / 'op.lock', MU300_SMS_POOL=self.pool,
                         MU300_SMS_DIRECT_FLAG=self.tmp / 'direct', MU300_SIM_SLOT='0', MU300_AT_DIR=self.tmp / 'at')

    def fresh(self, entries):
        shutil.rmtree(self.pool, ignore_errors=True)
        for name in ('at.log', 'setup.log'):
            (self.tmp / name).unlink(missing_ok=True)
        self.set_sim(entries)

    def set_sim(self, entries, **switches):
        state = dict({'total': 50, 'entries': {str(i): e for i, e in entries.items()}}, **switches)
        (self.tmp / 'sim0.json').write_text(json.dumps(state))

    def on_sim(self):
        return sorted(int(i) for i in json.loads((self.tmp / 'sim0.json').read_text())['entries'])

    def archive(self, shell, source='stored-live'):
        return self.script(shell, SMS, 'archive-sim', MU300_SMS_IMPORT_SOURCE=source, **self.base)

    def inbox(self):
        """[(text, source), ...] in the order of the ids."""
        out = []
        for f in sorted((self.pool / 'msg').glob('[0-9]*')):
            headers, _, body = f.read_text(encoding='utf-8').partition('\n\n')
            out.append((body.rstrip('\n'), headers.split('source: ', 1)[1].split('\n', 1)[0]))
        return out

    def test_an_unassignable_part_keeps_its_slot_and_holds_up_nothing(self):
        for shell in self.each_shell():
            # Two messages with one reference are open, and the part in slot 3 fits both: all came through one
            # service centre, or the part came through one that neither of the others did.
            for first, second, third in ((CENTRE_A, CENTRE_A, CENTRE_A), (CENTRE_A, CENTRE_B, CENTRE_C)):
                self.fresh({1: part('A1', 1, first), 2: part('B1', 1, second)})
                r = self.archive(shell)
                self.assertEqual((r.returncode, self.on_sim()), (0, []), r.stdout + r.stderr)
                self.set_sim({1: HELLO, 2: CHINESE, 3: part('?2', 2, third)})
                r = self.archive(shell)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(self.on_sim(), [3])
                self.assertEqual(self.inbox(), [('中文短信测试', 'stored-live'), ('hello', 'stored-live')])
                self.assertIn('SIM archive: 2 slot(s) freed', r.stdout)
                self.assertIn('could not safely assemble multipart SMS (part 2/2); it stays in SIM slot 3', r.stderr)
                # the periodic run has nothing to add; a manual one says it again
                r = self.archive(shell)
                self.assertEqual((r.returncode, r.stdout, r.stderr, self.on_sim()), (0, '', '', [3]))
                r = self.archive(shell, 'sim')
                self.assertEqual((r.returncode, self.on_sim()), (0, [3]))
                self.assertIn('stays in SIM slot 3', r.stderr)
            # once one of the two messages is complete, the part has only one place left
            self.set_sim({3: part('?2', 2, CENTRE_C), 4: part('A2', 2, CENTRE_A)})
            r = self.archive(shell)
            self.assertEqual((r.returncode, self.on_sim()), (0, []), r.stdout + r.stderr)
            self.assertEqual([text for text, _ in self.inbox()][2:], ['A1A2', 'B1?2'])

    def test_a_real_failure_still_fails(self):
        for shell in self.each_shell():
            # the modem refuses to free a slot
            self.fresh({})
            self.set_sim({1: HELLO}, refuse=['1'])
            r = self.archive(shell)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('SIM archive: 0 slot(s) freed', r.stdout)
            self.assertEqual(self.on_sim(), [1])
            # a part that cannot be saved (here a file is in the way of the directory) is not freed either
            self.fresh({1: HELLO, 2: part('A1', 1)})
            self.pool.mkdir()
            (self.pool / 'multipart').write_text('')
            r = self.archive(shell)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('could not save multipart SMS', r.stderr)
            self.assertEqual(self.on_sim(), [1, 2])

    def test_messages_split_by_an_older_version_are_recovered_with_an_empty_sim(self):
        for shell in self.each_shell():
            self.fresh({})
            old_group(self.pool, (1, 'A1', pdu('A1', smsc=CENTRE_A)))
            old_group(self.pool, (2, 'A2', pdu('A2', part=2, smsc=CENTRE_B)))
            old_group(self.pool, (1, 'B1', pdu('B1', ref=7, smsc=CENTRE_A)), ref=7)
            r = self.archive(shell, 'sim')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(self.inbox(), [('A1A2', 'recovered')])
            self.assertFalse((self.pool / '.lock').exists())
            # the rest of the other one arrives now: a new message
            self.set_sim({1: part('B2', 2, CENTRE_B, ref=7)})
            r = self.archive(shell)
            self.assertEqual((r.returncode, self.on_sim()), (0, []), r.stdout + r.stderr)
            self.assertEqual(self.inbox(), [('A1A2', 'recovered'), ('B1B2', 'stored-live')])
            self.assertEqual(list((self.pool / 'multipart').iterdir()), [])
            # nothing left to do or to say
            r = self.archive(shell)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))

    def test_the_receiver_does_not_start_over_because_of_such_a_part(self):
        (self.tmp / 'at').mkdir()
        os.mkfifo(self.tmp / 'at/cmd')
        events, registration = self.tmp / 'events.sh', self.tmp / 'registration.sh'
        registration.write_text('mu300_sim_absent() { return 1; }\nmu300_sim_is() { return 0; }\n')
        events.write_text('''
NOW=0 WAITS=0
sms_clock() { SMS_NOW=$NOW; }
sms_events_start() { :; }
sms_events_stop() { :; }
sms_events_wait() {
    WAITS=$((WAITS + 1))
    echo "$(($1 - NOW))" >> "$STUBLOG/waits"
    case $WAITS in
        1) cp "$STUBLOG/later.json" "$STUBLOG/sim0.json"; sms_event=sync ;;   # a message arrives
        2|3) NOW=$1 ;;                                                          # the safety deadline
        *) exit 0 ;;
    esac
}
''')
        for shell in self.each_shell():
            self.fresh({1: part('A1', 1), 2: part('B1', 1)})
            self.assertEqual(self.archive(shell, 'sim').returncode, 0)
            self.set_sim({1: HELLO, 3: part('?2', 2)})
            shutil.copy(self.tmp / 'sim0.json', self.tmp / 'boot.json')
            self.set_sim({1: CHINESE, 3: part('?2', 2)})
            shutil.copy(self.tmp / 'sim0.json', self.tmp / 'later.json')
            shutil.copy(self.tmp / 'boot.json', self.tmp / 'sim0.json')
            (self.tmp / 'waits').unlink(missing_ok=True)
            r = self.script(shell, BIN / 'mu300-smsd', MU300_SMS_LOCK=self.tmp / 'lock', MU300_SMS_BIN=SMS,
                            MU300_SMS_TRANSPORT='ubus', MU300_SMS_EVENTS_LIB=events,
                            MU300_REGISTRATION_LIB=registration, MU300_SMS_POLL='5', MU300_SMS_SYNC_INTERVAL='300',
                            **self.base)
            self.assertEqual(r.returncode, 0, r.stderr)
            # set up once, then it waits for events and for the safety deadline, not for five seconds at a time
            self.assertEqual((self.tmp / 'setup.log').read_text().count('+CSMS=1'), 1)
            self.assertEqual((self.tmp / 'waits').read_text().split(), ['300', '300', '300', '300'])
            self.assertNotIn('sync failed', r.stderr)
            self.assertEqual(r.stderr.count('stays in SIM slot 3'), 1)
            # what was on the SIM at the start is history, what arrives later is live
            self.assertEqual(self.inbox(), [('hello', 'sim'), ('中文短信测试', 'stored-live')])
            self.assertEqual(self.on_sim(), [3])
