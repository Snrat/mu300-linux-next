"""UTF-16 text in the production SMS codecs (kanoqwq/mu300-linux 1c7e47ea): no AT port, device or real SMS pool.

The text-mode SIM listing (`mu300-sms sync` without a slot, and the SIM lookup of `delete --sim`) decodes the
UCS-2 hex of +CMGL with ucs2_to_esc() in mu300-sms. It joined a surrogate pair and then took 65536 off a second
time, so an emoji became invalid UTF-8 (U+1F600 as f0 8f 98 80), and a lone surrogate became three invalid bytes.
The PDU decoder (sms-pdu.awk) is covered by test_sms_pdu_emoji.py; the cases here are the ones that file lacks:
the plane boundaries, lone halves in USSD, the longest single-part UCS-2 message and GSM 7-bit.
"""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

from helpers import TOP, ShellTest, requires

PDU = TOP / 'rootfs/overlay/opt/mu300/lib/sms-pdu.awk'
SMS = TOP / 'rootfs/overlay/opt/mu300/bin/mu300-sms'
STAMP = '62017021436500'


def awks():
    """[argv] of the awks the device scripts run with that are available here."""
    out = [['busybox', 'awk']] if shutil.which('busybox') else []
    return out + [[name] for name in ('mawk', 'gawk') if shutil.which(name)]


def expected(raw):
    """What a phone shows for UTF-16BE RAW: lone surrogates are U+FFFD."""
    return bytes.fromhex(raw).decode('utf-16-be', errors='replace')


@unittest.skipUnless(awks(), 'needs busybox awk, mawk or gawk')
class PduCodec(unittest.TestCase):
    def awk(self, awk, *args, stdin=b''):
        result = subprocess.run([*awk, *args, '-f', str(PDU)], input=stdin, capture_output=True,
                                env=dict(os.environ, LC_ALL='C'), timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def deliver(self, awk, user_data, dcs='08'):
        pdu = '000404812143' + '00' + dcs + STAMP + f'{len(user_data) // 2:02X}' + user_data
        row = self.awk(awk, '-F', '\t', '-v', 'mode=decode', stdin=('1\t' + pdu + '\n').encode())
        return row[:-1].split(b'\t')[6].decode('utf-8')   # strict: the pool must hold valid UTF-8

    def ussd(self, awk, raw):
        return self.awk(awk, '-v', 'mode=ussd', '-v', 'hex=' + raw, '-v', 'dcs=72')[:-1].decode('utf-8')

    def test_plane_boundaries_decode_in_sms_and_ussd(self):
        for awk in awks():
            for text in ('中文', '\U00010000', '\U00020000', '\U0010ffff', '😀中文👍'):
                with self.subTest(awk=awk[0], text=text):
                    raw = text.encode('utf-16-be').hex().upper()
                    self.assertEqual(self.deliver(awk, raw), text)
                    self.assertEqual(self.ussd(awk, raw), text)

    def test_lone_halves_next_to_pairs_become_the_replacement_character(self):
        for awk in awks():
            for raw in ('D83D', 'DE00', 'D83DD83DDE00', 'DE00D83D'):
                with self.subTest(awk=awk[0], raw=raw):
                    self.assertEqual(self.deliver(awk, raw), expected(raw))
                    self.assertEqual(self.ussd(awk, raw), expected(raw))

    def test_sent_boundaries_newline_and_the_longest_single_part(self):
        for awk in awks():
            # 35 emoji are 70 UTF-16 units: 140 octets, the most one UCS-2 part carries
            for text in ('\U00010000', '\U00020000', '\U0010ffff', '中文\n😀', '😀' * 35):
                with self.subTest(awk=awk[0], text=text[:4]):
                    out = self.awk(awk, '-v', 'mode=encode', '-v', 'number=+420123456789', '-v', 'text=' + text)
                    length, pdu = out.decode('ascii').split()
                    data = text.encode('utf-16-be')
                    self.assertTrue(pdu.endswith('0008AA' + f'{len(data):02X}' + data.hex().upper()), pdu)
                    self.assertEqual(int(length), len(pdu) // 2 - 1)

    def test_gsm_7bit_round_trip_is_unchanged(self):
        for awk in awks():
            with self.subTest(awk=awk[0]):
                out = self.awk(awk, '-v', 'mode=encode', '-v', 'number=+420123456789', '-v', 'text=hello')
                self.assertTrue(out.decode('ascii').split()[1].endswith('0000AA05E8329BFD06'), out)
                self.assertEqual(self.deliver(awk, 'E8329BFD06', dcs='00'), 'hello')


@requires('linux', why='the production text-mode decoder runs under the device shells and awks')
class TextModeDecoder(ShellTest):
    RAWS = ('0041D83DDE00D83DDC4D',   # A😀👍
            'D800DC00', 'DBFFDFFF',    # U+10000, U+10FFFF
            '4E2D6587',                # 中文
            'D83D', 'DE00', 'D83D0041', '0041D83D', 'DE00D83DDE00',
            '005C000A')                # a backslash and a newline survive printf %b

    def setUp(self):
        super().setUp()
        if not awks():
            self.skipTest('needs busybox awk, mawk or gawk')
        source = SMS.read_text(encoding='utf-8')
        start = source.index('ucs2_to_esc() {')
        # the production function, called the way cmd_sync and sim_text_fingerprint call it
        self.code = (source[start:source.index('\n}\n', start) + 3] +
                     'printf \'%b\' "$(printf \'%s\\n\' "$1" | ucs2_to_esc)"\n')

    def test_joined_pairs_keep_their_code_point_and_lone_halves_are_replaced(self):
        for shell in self.each_shell():
            for awk in awks():
                # ucs2_to_esc runs whatever "awk" is first on PATH, as on the device
                shim = self.tmp / ('awk-' + awk[0])
                shim.mkdir(exist_ok=True)
                (shim / 'awk').write_text('#!/bin/sh\nexec ' + ' '.join([shutil.which(awk[0]), *awk[1:]]) +
                                          ' "$@"\n')
                (shim / 'awk').chmod(0o755)
                for raw in self.RAWS:
                    with self.subTest(awk=awk[0], raw=raw):
                        result = subprocess.run(shell + ['-c', self.code, 'ucs2', raw], capture_output=True,
                                                env=self.env(PATH=f'{shim}{os.pathsep}{os.environ["PATH"]}'),
                                                timeout=30)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stdout.decode('utf-8'), expected(raw))


@requires('linux', why='mu300-sms reads /proc/uptime and runs the device shells')
class TextModeSync(ShellTest):
    """`mu300-sms sync` and `delete --sim` against a text-mode SIM listing with an emoji message."""
    PHONE = '17674544422'
    TEXT = 'Hi 😀 中文 👍'

    def setUp(self):
        super().setUp()
        self.pool = self.tmp / 'pool'
        header = '+CMGL: 3,"REC UNREAD","' + self.PHONE.encode().hex().upper() + '",,"26/10/07,12:00:00+08"'
        body = self.TEXT.encode('utf-16-be').hex().upper()
        self.stub('mu300-at', 'case "$3" in\n'
                  """  'AT+CPMS="SM"') printf '+CPMS: 1,50,0,0,0,0\\nOK\\n' ;;\n"""
                  """  'AT+CMGF=1') printf 'OK\\n' ;;\n"""
                  f"""  'AT+CMGL="ALL"') printf '%s\\n%s\\nOK\\n' '{header}' '{body}' ;;\n"""
                  # delete --sim re-reads the entry it matched before deleting it
                  f"""  'AT+CMGR=3') printf '%s\\n%s\\nOK\\n' '{header.replace('+CMGL: 3,', '+CMGR: ')}' '{body}' ;;\n"""
                  """  'AT+CMGD=3') printf '%s\\n' "$3" >> "$STUBLOG/deleted"; printf 'OK\\n' ;;\n"""
                  """  *) printf 'ERROR\\n' ;;\n"""
                  'esac')
        self.stub('sleep', ':')
        self.extra = dict(MU300_SMS_POOL=self.pool, MU300_SMS_STORE_CACHE=self.tmp / 'store',
                          MU300_SMS_OP_LOCK=self.tmp / 'op.lock', MU300_SMS_DIRECT_FLAG=self.tmp / 'direct')

    def sms(self, shell, *args):
        result = self.script(shell, SMS, *args, **self.extra)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_emoji_message_imports_once_as_valid_utf8_and_is_found_for_delete(self):
        for shell in self.each_shell():
            shutil.rmtree(self.pool, ignore_errors=True)
            (self.tmp / 'deleted').unlink(missing_ok=True)
            self.sms(shell, 'sync')
            self.sms(shell, 'sync')
            messages = sorted((self.pool / 'msg').iterdir())
            self.assertEqual(len(messages), 1)
            head, _, body = messages[0].read_bytes().partition(b'\n\n')
            self.assertEqual(body.decode('utf-8').rstrip('\n'), self.TEXT)
            self.assertIn(b'coding: ucs2\n', head)
            # the SIM copy is matched by the same decode, so it is the one deleted
            self.sms(shell, 'delete', messages[0].name, '--sim')
            self.assertEqual((self.tmp / 'deleted').read_text().splitlines(), ['AT+CMGD=3'])
            self.assertFalse(messages[0].exists())


if __name__ == '__main__':
    unittest.main()
