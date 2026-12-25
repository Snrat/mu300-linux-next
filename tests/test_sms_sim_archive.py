"""archive-sim and the receiver around it with long messages, against the stand-in modem of test_sms_sim_delete.

What an older version saved in pieces is put together before the SIM is read, without counting as a new message. No
real modem, SIM, SMS pool or network.
"""
import json
import shutil

from helpers import ShellTest, requires
from test_sms_multipart import old_group, pdu
from test_sms_sim_delete import FAKE_MODEM, HELLO, PDU_AWK, SMS

CENTRE_A, CENTRE_B = '03911111', '03912222'


def part(text, number, smsc='00', ref=42, total=2):
    return {'stat': 1, 'pdu': pdu(text, ref=ref, part=number, total=total, smsc=smsc), 'oa': '', 'scts': '', 'body': ''}


@requires('linux', 'python3', why='mu300-sms reads /proc/uptime; the stand-in modem runs in python3')
class SimArchive(ShellTest):
    def setUp(self):
        super().setUp()
        (self.tmp / 'fake_modem.py').write_text(FAKE_MODEM)
        self.stub('mu300-at', 'exec python3 "$STUBLOG/fake_modem.py" "$@"')
        self.stub('sleep', ':')
        self.stub('sync', ':')
        self.pool = self.tmp / 'pool'
        self.base = dict(MU300_SMS_PDU_AWK=PDU_AWK, MU300_SMS_OP_LOCK=self.tmp / 'op.lock', MU300_SMS_POOL=self.pool,
                         MU300_SMS_DIRECT_FLAG=self.tmp / 'direct', MU300_SIM_SLOT='0', MU300_AT_DIR=self.tmp / 'at')

    def fresh(self, entries):
        shutil.rmtree(self.pool, ignore_errors=True)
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
