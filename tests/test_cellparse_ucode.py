"""Local dashboard semantics on the imported pure ucode parser."""
import json
import subprocess
import unittest
from helpers import ucode, ucode_paths
from test_dashboard_neighbors import NR_REPLY, LTE_REPLY

@unittest.skipUnless(ucode(), 'ucode required')
class CellParser(unittest.TestCase):
    def call(self,name,*args):
        code="import * as cp from 'mu300.cellparse'; print(sprintf('%J', cp."+name+"("+','.join(json.dumps(a) for a in args)+")));"
        p=subprocess.run(ucode()+ucode_paths()[2:]+['-e',code],capture_output=True,text=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        return json.loads(p.stdout)

    def test_nr_array_signed_values_and_reported_band(self):
        rows=self.call('nr_neighbours',NR_REPLY,'spengmd')
        self.assertEqual(len(rows),6)
        self.assertEqual({r['band'] for r in rows},{78})
        self.assertEqual(rows[0]['rsrp'],-108.7)
        self.assertEqual(rows[0]['sinr'],3.4)
        self.assertEqual(rows[2]['sinr'],-7.5)

    def test_lte_csv_blocks_and_full_band_table(self):
        rows=self.call('sp_ltenb',LTE_REPLY)
        self.assertEqual([(r['band'],r['arfcn'],r['pci']) for r in rows],[(3,1650,211),(45,46600,123)])
        self.assertEqual(rows[0]['rsrp'],-95)

    def test_spq_ambiguous_and_unknown_frequency_never_guesses_band(self):
        for frequency, candidates in [(627264,[77,78]),(999999,[])]:
            rows=self.call('nr_neighbours',f'0,0,0,0,0,0,0,0,1,{frequency},687,-10830,-1100,330,0,0,0','spq')
            self.assertIsNone(rows[0]['band'])
            self.assertEqual(rows[0]['band_candidates'],candidates)

    def test_operator_decodes_only_explicit_ucs2(self):
        for charset,want in [('UCS2','中国'),('GSM','4E2D56FD'),('unknown','4E2D56FD')]:
            self.assertEqual(self.call('cops_fragment','+COPS: 0,0,"4E2D56FD",7','',charset)['name'],want)
        self.assertEqual(self.call('cops_fragment','+COPS: 0,2,"46001",7','','UCS2')['plmn'],'46001')

    def identity(self, reply):
        """mu300-modemd's identity reads: IMEI, IMSI and ICCID of one reply each (dikeckaan#66, #289)."""
        code = ("import * as cp from 'mu300.cellparse'; let r = " + json.dumps(reply) + "; print(sprintf('%J', ["
                "substr(cp.ident_token(r, /^[0-9]{15,17}$/), 0, 15), cp.ident_token(r, /^[0-9]{6,15}$/),"
                "cp.iccid_value(cp.ident_token(r, /^[0-9A-Fa-f]{18,22}$/))]));")
        p = subprocess.run(ucode() + ucode_paths()[2:] + ['-e', code], capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_identity_error_lines_are_no_value(self):
        # with tr -cd 0-9, "+CME ERROR: 10" was IMEI/IMSI "10"
        for reply in ['+CME ERROR: 10', '+CME ERROR: 10\r\n', 'ERROR', '+CME ERROR: 8604600123456789012']:
            self.assertEqual(self.identity(reply), ['', '', ''], reply)
        self.assertEqual(self.identity('\r\n867530012345678\r\nOK\r\n')[0], '867530012345678')
        self.assertEqual(self.identity('+CGSN: "8675300123456789"\nOK')[0], '867530012345678')
        self.assertEqual(self.identity('460011234567890\nOK')[1], '460011234567890')

    def test_iccid_forms(self):
        for reply, want in [
            ('+CCID: 8990011234567890123\nOK', '8990011234567890123'),
            ('+CCID: "89900112345678901234"\nOK', '89900112345678901234'),
            ('+CCID: 8990011234567890123F\nOK', '8990011234567890123'),       # the F that pads 19 digits
            ('+CCID: 89860a1b2c3d4e5f6071\nOK', '89860A1B2C3D4E5F6071'),      # letters kept, upper case
            ('^ICCID: 98680021436587092143\nOK', '98680021436587092143'),
            ('+CCID: 12345\nOK', ''), ('+CCID: 8990011234567890123ZZ\nOK', ''),
        ]:
            self.assertEqual(self.identity(reply)[2], want, reply)

    def test_qos_rejects_invalid_cid_and_qci(self):
        for row in ['x,9,0,0,0,0,1000,2000','1,0','1,256','1,-1']:
            self.assertIsNone(self.call('qos_fragment',row))
        self.assertEqual(self.call('qos_fragment','1,9,0,0,0,0,1000,2000'),dict(qci=9,dl=1,ul=2))
