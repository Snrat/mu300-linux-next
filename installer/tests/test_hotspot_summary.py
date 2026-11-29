"""The GUI keeps the hotspot decision of a MU300 installation and shows a generated password in the final result only."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.adapter import Adapter, args_for, mu300_hotspot_key
from backend.state import Context, Store

PSK = re.compile(r'^[A-HJ-NP-Za-km-z2-9]{12}$')
TID = 'a' * 32


def record(**extra):
    base = dict(id=TID, version=1, secrets={'wifi_key': 'ABCDEFGHJKLM'}, stage='prepare', status='running',
                device={'serial': 'SERIAL1234', 'cid': 'CID1234'}, choices={'method': 'part'}, plan={'openwrt_bytes': 1 << 30})
    base.update(extra)
    return base


class HotspotSummary(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)

    def context(self, rec, events=None):
        return Context(self.store, rec, (lambda kind, data: events.append((kind, data))) if events is not None else (lambda *_: None))

    def test_the_default_key_is_twelve_characters_of_the_hotspot_alphabet(self):
        keys = {mu300_hotspot_key() for _ in range(20)}
        self.assertEqual(len(keys), 20)
        for key in keys:
            self.assertRegex(key, PSK)

    def test_a_generated_plan_keeps_its_key_in_secrets_and_only_the_name_in_the_record(self):
        rec = record()
        ctx = self.context(rec)
        self.store.save(rec)
        Adapter.note_hotspot(SimpleNamespace(ctx=ctx), dict(source='generated', ssid='M3-ABCD', key='NeWKeyNeWKey',
                                                            generated=True, model='M3', marker='m3'))
        self.assertEqual(rec['hotspot'], {'source': 'generated', 'ssid': 'M3-ABCD', 'model': 'M3'})
        self.assertEqual(rec['secrets']['wifi_key'], 'NeWKeyNeWKey')
        on_disk = json.loads((self.store.directory(TID) / 'transaction.json').read_text())
        self.assertEqual(on_disk['secrets']['wifi_key'], 'NeWKeyNeWKey')
        self.assertNotIn('password', json.dumps(on_disk['hotspot']))

    def test_an_imported_plan_changes_no_secret(self):
        rec = record()
        self.store.save(rec)
        Adapter.note_hotspot(SimpleNamespace(ctx=self.context(rec)),
                             dict(source='android', ssid='Home', key='', generated=False, model='F50', marker=''))
        self.assertEqual(rec['secrets']['wifi_key'], 'ABCDEFGHJKLM')
        self.assertEqual(rec['hotspot']['source'], 'android')

    def test_the_gui_hands_the_stored_key_to_the_installer_as_a_candidate_not_a_choice(self):
        args = args_for(dict(record(), plan={'openwrt_bytes': 1 << 30, 'wipe': False}, device={'serial': 'S'}),
                        Path(self.temp.name))
        self.assertIsNone(args.ssid)
        self.assertEqual(args.wifi_key, 'ABCDEFGHJKLM')

    def test_the_final_result_shows_a_generated_password_and_nothing_else_secret(self):
        rec = record(result={'url': 'http://192.168.77.1', 'hotspot': {'source': 'generated', 'ssid': 'F50-ABCD'}})
        events = []
        out = self.context(rec, events).snapshot()
        self.assertEqual(out['result']['hotspot'], {'source': 'generated', 'ssid': 'F50-ABCD', 'password': 'ABCDEFGHJKLM'})
        self.assertNotIn('secrets', out)
        self.assertEqual(events[-1][1]['result']['hotspot']['password'], 'ABCDEFGHJKLM')
        self.assertNotIn('password', rec['result']['hotspot'], 'the stored result does not gain a second copy')

    def test_imported_or_missing_hotspot_results_carry_no_password(self):
        for result in ({'hotspot': {'source': 'android', 'ssid': 'Home'}}, {'hotspot': {'source': 'user', 'ssid': 'x'}}, {'url': 'u'}, None):
            out = self.context(record(result=result)).snapshot()
            self.assertNotIn('password', json.dumps(out))
            self.assertNotIn('ABCDEFGHJKLM', json.dumps(out))

    def test_logs_redact_the_key(self):
        ctx = self.context(record())
        self.assertNotIn('ABCDEFGHJKLM', ctx.sanitize('hotspot password ABCDEFGHJKLM'))


if __name__ == '__main__':
    unittest.main()
