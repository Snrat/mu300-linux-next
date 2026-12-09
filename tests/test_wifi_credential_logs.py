"""The Wi-Fi driver never writes credentials to the kernel log.

The vendor driver printed the station PSK (connect), the soft-AP passwords and SAE passphrase (vendor commands) at
info level, and at the debug level dumped whole firmware command/reply payloads, which carry keys, PSKs and PMKs.
dikeckaan/mu300-linux removed them in 9dbe5893 and 5a21c666; our tree had kept them."""
import re
import unittest

from helpers import TOP

WLAN = TOP / 'upstream/modules/sprd_wlan_combo'
LOG_CALL = re.compile(r'(?s)\b(pr_\w+|netdev_\w+|printk|dev_(?:info|err|warn|dbg|notice)|wl_\w+)\s*\((.*?)\);')
SECRET = re.compile(r'(?:->|\.)(password|passwd|passphrase|psk|pmk|key)\b(?!_)')
PAYLOAD_DUMPS = ('"tx to cp2 cmd data dump"', '"CMD: "', '"CMD RSP: "', '"rx data"', '"rx data 100B"')


class WifiCredentialLogs(unittest.TestCase):
    def sources(self):
        files = sorted(WLAN.rglob('*.c'))
        self.assertTrue(files)
        return files

    def test_no_log_call_prints_a_credential_field(self):
        hits = []
        for path in self.sources():
            text = path.read_text(errors='replace')
            for m in LOG_CALL.finditer(text):
                fmt_and_args = m.group(2)
                if '%s' in fmt_and_args and SECRET.search(fmt_and_args):
                    hits.append('%s:%d %s' % (path.relative_to(TOP), text.count('\n', 0, m.start()) + 1,
                                              ' '.join(m.group(0).split())[:120]))
        self.assertEqual(hits, [])

    def test_no_firmware_control_payload_is_dumped(self):
        hits = []
        for path in self.sources():
            text = path.read_text(errors='replace')
            for label in PAYLOAD_DUMPS:
                if re.search(r'hex_dump\w*\(\s*' + re.escape(label), text):
                    hits.append('%s %s' % (path.relative_to(TOP), label))
        self.assertEqual(hits, [])

    def test_the_station_psk_is_still_handed_to_the_firmware(self):
        text = (WLAN / 'common/cfg80211.c').read_text()
        self.assertIn('con.psk_len = sme->key_len;\n\t\t\tmemcpy(con.psk, sme->key, sme->key_len);', text)

    def test_the_sae_passphrase_is_still_handed_to_the_firmware(self):
        text = (WLAN / 'sc2355/vendor.c').read_text()
        self.assertIn('memcpy(tlv->data, setting->passphrase, setting->passphrase_len);\n'
                      '\t\tpos += (header_len + setting->passphrase_len);', text)
        self.assertIn('memcpy(tlv->data, tmp->password, tmp->passwd_len);\n'
                      '\t\t\tpos += (header_len + tmp->passwd_len);', text)


if __name__ == '__main__':
    unittest.main()
