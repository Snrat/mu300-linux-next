"""Own-number lookup is fresh on full rounds, while static identity stays cached."""
import json
import os
import shutil
from pathlib import Path

from helpers import ShellTest, TOP, requires


CELL = TOP / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell'


@requires('/proc/sys/kernel/random/boot_id', why='the cell script keys its cache to the boot id')
class DashboardIdentity(ShellTest):
    def test_ims_uri_parsing(self):
        source = CELL.read_text(encoding='utf-8')
        helper = source[source.index('ims_number() {'):source.index('# --------------------------------------------------------------- one collector')]
        cases = [
            ('+SPPAURI: sip:+8613800000000@ims.example.org\nOK\n', '+8613800000000'),
            ('+SPPAURI: "sip:+8613800000000@ims.example.org","tel:+905551234567"\n', '+905551234567'),
            ('+SPPAURI: <tel:13800000000;phone-context=+86>\n', '13800000000'),
            ('+SPPAURI: sips:+90-555-1234567@ims.example.org;user=phone\n', '+905551234567'),
            ('+SPPAURI: sip:460011234567890@ims.example.org\n', ''),
            ('+SPPAURI: sip:alice@ims.example.org\n', ''),
            ('+SPPAURI: tel:+1234567890123456\n', ''),
            ('+SPPAURI: ""\nOK\n', ''), ('ERROR\n', ''),
        ]
        for shell in self.each_shell():
            for reply, expected in cases:
                result = self.sh(shell, helper + '\nprintf "%s" "$REPLY" | ims_number', REPLY=reply)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)

    def test_cnum_parsing(self):
        source = CELL.read_text(encoding='utf-8')
        helper = source[source.index('cnum_number() {'):source.index('# --------------------------------------------------------------- one collector')]
        cases = [
            ('AT+CNUM\r\n+CNUM: "","+8613800000000",145\r\nOK\r\n', '+8613800000000'),
            ('+CNUM: "SIM, voice","8613800000000",145,,,4\nOK\n', '+8613800000000'),
            ('+CNUM: "","13800000000",129\nOK\n', '13800000000'),
            ('+CNUM: "","",129\n+CNUM: "voice","+90 555 123 4567",145\n', '+905551234567'),
            ('OK\n', ''), ('ERROR\n', ''),
            ('+CNUM: "my number","",129\n', ''),
            ('+CNUM: "","unknown",129\n', ''),
        ]
        for shell in self.each_shell():
            for reply, expected in cases:
                result = self.sh(shell, helper + '\nprintf "%s" "$REPLY" | tr -d "\\r" | cnum_number', REPLY=reply)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)

    def test_empty_number_retries_without_requerying_static_identity(self):
        self.stub('uci', 'exit 1')
        self.stub('fake-at', '''printf '%s\\n' "$*" >> "$STUBLOG/at-commands"
case "$*" in
  *AT+CFUN?*) printf '+CFUN: 1\\nOK\\n' ;;
  *AT+CIMI*) printf '460011234567890\\nOK\\n' ;;
  *) printf 'OK\\n' ;;
esac''')
        for i, shell in enumerate(self.each_shell()):
            ident = self.tmp / f'ident-{i}'
            ident.mkdir()
            (ident / 'sim.json').write_text('{"imsi":"460011234567890"}')
            log = self.tmp / 'at-commands'
            log.unlink(missing_ok=True)
            env = dict(MU300_AT=self.stubs / 'fake-at', MU300_DASH_IDENT_DIR=ident,
                       MU300_DASH_DIR=self.tmp / f'cache-{i}', MU300_DASH_POOL_DIR=self.tmp / f'pool-{i}')
            for mode in ('full', 'full', 'fast'):
                result = self.script(shell, CELL, mode, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
            cached = json.loads((ident / 'sim.json').read_text())
            self.assertNotIn('msisdn', cached)
            self.assertNotIn('msisdn_source', cached)
            self.assertEqual(log.read_text().count('AT+CNUM'), 2)
            self.assertEqual(log.read_text().count('AT+SPPAURI?'), 2)
            self.assertEqual(log.read_text().count('AT+CIMI'), 1)
            data = json.loads((self.tmp / f'cache-{i}' / 'cell.json').read_text())
            self.assertIsNone(data['ident']['msisdn'])

    def test_ims_fallback_and_reboot_invalidation(self):
        self.stub('uci', 'exit 1')
        self.stub('fake-at', '''printf '%s\\n' "$*" >> "$STUBLOG/at-commands"
case "$*" in
  *AT+CFUN?*) printf '+CFUN: 1\\nOK\\n' ;;
  *AT+CGSN*) printf '867530012345678\\nOK\\n' ;;
  *AT+CIMI*) printf '460011234567890\\nOK\\n' ;;
  *AT+CCID*) printf '+CCID: 8986001234567890123\\nOK\\n' ;;
  *AT+CNUM*) printf '%s\\n' "$CNUM_REPLY" ;;
  *AT+SPPAURI?*) printf '+SPPAURI: sip:+8613800000000@ims.example.org\\nOK\\n' ;;
  *) printf 'OK\\n' ;;
esac''')
        for i, shell in enumerate(self.each_shell()):
            ident = self.tmp / f'ims-ident-{i}'
            ident.mkdir()
            cache = ident / 'sim.json'
            cache.write_text(json.dumps({'msisdn': '+905550000000', 'boot_id': 'previous-boot'}))
            log = self.tmp / 'at-commands'
            log.unlink(missing_ok=True)
            env = dict(MU300_AT=self.stubs / 'fake-at', MU300_DASH_IDENT_DIR=ident,
                       MU300_DASH_DIR=self.tmp / f'ims-cache-{i}', MU300_DASH_POOL_DIR=self.tmp / f'ims-pool-{i}',
                       CNUM_REPLY='+CME ERROR: 22')
            result = self.script(shell, CELL, 'full', **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            cached = json.loads(cache.read_text())
            data = json.loads((env['MU300_DASH_DIR'] / 'cell.json').read_text())
            self.assertEqual(data['ident']['msisdn'], '+8613800000000')
            self.assertEqual(data['ident']['msisdn_source'], 'ims')
            self.assertNotIn('msisdn', cached)
            self.assertNotEqual(cached['boot_id'], 'previous-boot')
            # Same boot reuses static identity, but always queries the number.
            result = self.script(shell, CELL, 'full', **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_text().count('AT+SPPAURI?'), 2)
            self.assertEqual(log.read_text().count('AT+CIMI'), 1)
            cached['boot_id'] = 'previous-boot'
            cache.write_text(json.dumps(cached))
            env['CNUM_REPLY'] = '+CNUM: "","+905551234567",145\nOK'
            result = self.script(shell, CELL, 'full', **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            cached = json.loads(cache.read_text())
            data = json.loads((env['MU300_DASH_DIR'] / 'cell.json').read_text())
            self.assertEqual(data['ident']['msisdn'], '+905551234567')
            self.assertEqual(data['ident']['msisdn_source'], 'sim')
            self.assertNotIn('msisdn', cached)
            self.assertEqual(log.read_text().count('AT+SPPAURI?'), 2)
            self.assertEqual(log.read_text().count('AT+CIMI'), 2)

    def test_live_number_recovers_after_startup_and_never_reuses_old_value(self):
        self.stub('uci', 'exit 1')
        self.stub('fake-at', '''printf '%s\\n' "$*" >> "$STUBLOG/at-commands"
case "$*" in
  *AT+CFUN?*) printf '+CFUN: 1\\nOK\\n' ;;
  *AT+CGSN*) printf '867530012345678\\nOK\\n' ;;
  *AT+CIMI*) printf '460011234567890\\nOK\\n' ;;
  *AT+CCID*) printf '+CCID: 8986001234567890123\\nOK\\n' ;;
  *AT+CNUM*) printf '%s\\n' "$CNUM_REPLY" ;;
  *AT+SPPAURI?*) printf '%s\\n' "$IMS_REPLY" ;;
  *) printf 'OK\\n' ;;
esac''')
        for i, shell in enumerate(self.each_shell()):
            ident = self.tmp / f'live-ident-{i}'
            ident.mkdir()
            cache = ident / 'sim.json'
            # A fresh legacy cache containing a stale number must migrate too.
            boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
            cache.write_text(json.dumps({'msisdn': '+905550000000', 'boot_id': boot}, separators=(',', ':')))
            log = self.tmp / 'at-commands'
            log.unlink(missing_ok=True)
            env = dict(MU300_AT=self.stubs / 'fake-at', MU300_DASH_IDENT_DIR=ident,
                       MU300_DASH_DIR=self.tmp / f'live-cache-{i}', MU300_DASH_POOL_DIR=self.tmp / f'live-pool-{i}')
            previous = None
            for cnum, ims, number, source in [
                ('ERROR', 'OK', None, None),
                ('ERROR', '+SPPAURI: tel:+8613800000000\nOK', '+8613800000000', 'ims'),
                ('+CNUM: "","+905551234567",145\nOK', 'ERROR', '+905551234567', 'sim'),
                ('ERROR', 'ERROR', None, None),
            ]:
                result = self.script(shell, CELL, 'full', CNUM_REPLY=cnum, IMS_REPLY=ims, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                data = json.loads((env['MU300_DASH_DIR'] / 'cell.json').read_text())
                self.assertEqual(data['ident']['msisdn'], number)
                self.assertEqual(data['ident']['msisdn_source'], source)
                self.assertNotIn('msisdn', json.loads(cache.read_text()))
                if previous is not None:
                    self.assertEqual((cache.read_bytes(), cache.stat().st_mtime_ns), previous)
                previous = (cache.read_bytes(), cache.stat().st_mtime_ns)
            self.assertEqual(log.read_text().count('AT+CIMI'), 1)
            self.assertEqual(log.read_text().count('AT+CNUM'), 4)
            self.assertEqual(log.read_text().count('AT+SPPAURI?'), 3)


@requires('/proc/sys/kernel/random/boot_id', why='the cell script keys its cache to the boot id')
class IdentityCache(ShellTest):
    """The identity cache on flash (sim.json) holds a complete identity only, as mu300-modemd's collector keeps it
    (dikeckaan#66, #289). A round where the modem was not ready (AT+CGSN timed out while AT+CCID answered) is shown,
    kept a minute in the runtime directory and asked again; it never replaces a complete cache. An error reply is no
    value ("+CME ERROR: 10" was IMEI "10"). ICCIDs with letters are kept, the F that pads a 19-digit one is dropped."""

    IMEI = '867530012345678'
    IMSI = '286016012345678'
    ICCID = '8990011234567890123'

    def setUp(self):
        super().setUp()
        self.stub('uci', 'exit 1')
        # $STUBLOG/cgsn-fail: AT+CGSN times out (the adapter fails); cgsn-error: it answers an error; ccid: the reply
        self.stub('fake-at', r"""printf '%s\n' "$*" >> "$STUBLOG/at-commands"
case "$*" in
  *AT+CFUN?*)     printf '+CFUN: 1\nOK\n' ;;
  *AT+CGSN*)      [ ! -e "$STUBLOG/cgsn-fail" ] || exit 1
                  [ ! -e "$STUBLOG/cgsn-error" ] || { printf '+CME ERROR: 10\n'; exit 0; }
                  printf '867530012345678\nOK\n' ;;
  *AT+CIMI*)      [ ! -e "$STUBLOG/cimi-error" ] || { printf '+CME ERROR: 10\n'; exit 0; }
                  printf '286016012345678\nOK\n' ;;
  *AT+CCID*)      if [ -e "$STUBLOG/ccid" ]; then cat "$STUBLOG/ccid"; else printf '+CCID: 8990011234567890123\nOK\n'; fi ;;
  *)              printf 'OK\n' ;;
esac""")
        self.log = self.tmp / 'at-commands'

    def collect(self, shell, tag):
        run, ident = self.tmp / f'run-{tag}', self.tmp / f'ident-{tag}'
        r = self.script(shell, CELL, 'full', MU300_AT=self.stubs / 'fake-at', MU300_DASH_DIR=run,
                        MU300_DASH_IDENT_DIR=ident, MU300_DASH_POOL_DIR=self.tmp / f'pool-{tag}')
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads((run / 'cell.json').read_text())['ident']

    def fresh(self, tag):
        self.log.unlink(missing_ok=True)
        for f in ('cgsn-fail', 'cgsn-error', 'cimi-error', 'ccid'):
            (self.tmp / f).unlink(missing_ok=True)
        for d in (f'run-{tag}', f'ident-{tag}', f'pool-{tag}'):
            shutil.rmtree(self.tmp / d, ignore_errors=True)

    def asked(self, cmd):
        return (self.log.read_text() if self.log.exists() else '').count(cmd)

    @staticmethod
    def age(path, seconds):
        t = path.stat().st_mtime - seconds
        os.utime(path, (t, t))

    def test_a_round_without_the_imei_is_not_cached_and_the_next_fills_it(self):
        for i, shell in enumerate(self.each_shell()):
            self.fresh(i)
            cache, part = self.tmp / f'ident-{i}' / 'sim.json', self.tmp / f'run-{i}' / 'sim.json.partial'
            (self.tmp / 'cgsn-fail').write_text('')
            idn = self.collect(shell, i)
            self.assertIsNone(idn['imei'])                       # shown as it was read: IMSI and ICCID, no IMEI
            self.assertEqual((idn['imsi'], idn['iccid']), (self.IMSI, self.ICCID))
            self.assertFalse(cache.exists())                     # never on flash
            self.assertTrue(part.exists())
            # within the minute the partial read is served, not asked again
            self.collect(shell, i)
            self.assertEqual(self.asked('AT+CGSN'), 1)
            # a minute later, with the modem ready: the next round fills the IMEI and the 6 h cache is written
            (self.tmp / 'cgsn-fail').unlink()
            self.age(part, 61)
            idn = self.collect(shell, i)
            self.assertEqual((idn['imei'], idn['imsi'], idn['iccid']), (self.IMEI, self.IMSI, self.ICCID))
            self.assertEqual(json.loads(cache.read_text())['imei'], self.IMEI)
            self.assertFalse(part.exists())
            self.assertEqual(self.asked('AT+CGSN'), 2)
            # and that one is served for the rest of the boot (6 h at most)
            self.collect(shell, i)
            self.assertEqual(self.asked('AT+CGSN'), 2)

    def test_an_error_reply_is_no_value(self):
        for flag, field in (('cgsn-error', 'imei'), ('cimi-error', 'imsi')):
            for i, shell in enumerate(self.each_shell()):
                tag = f'{flag}-{i}'
                self.fresh(tag)
                (self.tmp / flag).write_text('')
                self.assertIsNone(self.collect(shell, tag)[field])  # not "10" from "+CME ERROR: 10"
                self.assertFalse((self.tmp / f'ident-{tag}' / 'sim.json').exists())

    def test_a_partial_read_never_replaces_a_complete_cache(self):
        for i, shell in enumerate(self.each_shell()):
            self.fresh(i)
            cache = self.tmp / f'ident-{i}' / 'sim.json'
            self.collect(shell, i)
            before = cache.read_text()
            self.age(cache, 7 * 3600)                            # expired: asked again
            (self.tmp / 'cgsn-fail').write_text('')
            idn = self.collect(shell, i)
            self.assertEqual(self.asked('AT+CGSN'), 2)
            self.assertEqual(idn['imei'], self.IMEI)             # the earlier complete identity is what is shown
            self.assertEqual(cache.read_text(), before)          # and stays on flash

    def test_the_card_of_an_earlier_boot_is_not_shown_for_one_that_cannot_be_read(self):
        """The card was changed or taken out with the device off: the file on flash is the previous card's."""
        for i, shell in enumerate(self.each_shell()):
            for flag, iccid in (('cimi-error', self.ICCID), ('cimi-error', None)):
                self.fresh(i)
                cache = self.tmp / f'ident-{i}' / 'sim.json'
                self.collect(shell, i)
                old = cache.read_text()
                boot = json.loads(old)['boot_id']
                cache.write_text(old.replace(boot, '00000000-0000-4000-8000-000000000000').replace(self.IMSI, '286010000000001'))
                before = cache.read_text()
                (self.tmp / flag).write_text('')
                if iccid is None:
                    (self.tmp / 'ccid').write_text('+CME ERROR: 10\n')
                idn = self.collect(shell, i)
                self.assertEqual((idn['imei'], idn['imsi'], idn['iccid']), (self.IMEI, None, iccid))
                self.assertEqual(cache.read_text(), before)      # kept on flash, read again when the card answers

    def test_an_incomplete_cache_of_this_boot_is_read_again(self):
        boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        for i, shell in enumerate(self.each_shell()):
            self.fresh(i)
            cache = self.tmp / f'ident-{i}' / 'sim.json'
            cache.parent.mkdir(parents=True)
            cache.write_text('{"ts":1,"boot_id":"%s","mfg":null,"model":null,"fw":null,"imei":"10","imsi":null,'
                             '"iccid":"8990011234567890123"}\n' % boot)
            os.utime(cache)
            idn = self.collect(shell, i)
            self.assertEqual(idn['imei'], self.IMEI)
            self.assertEqual(json.loads(cache.read_text())['imsi'], self.IMSI)

    def test_iccid_forms(self):
        cases = [
            ('+CCID: 8990011234567890123\nOK', '8990011234567890123'),
            ('+CCID: "89900112345678901234"\nOK', '89900112345678901234'),
            ('+CCID: 8990011234567890123F\nOK', '8990011234567890123'),       # the F that pads 19 digits
            ('+CCID: 89860a1b2c3d4e5f6071\nOK', '89860A1B2C3D4E5F6071'),      # letters kept, upper case
            ('^ICCID: 98680021436587092143\nOK', '98680021436587092143'),
            ('8944500102198304826\nOK', '8944500102198304826'),               # a bare line
            ('+CME ERROR: 10', None),
            ('+CCID: 12345\nOK', None),                                        # too short for one
            ('+CCID: 8990011234567890123ZZ\nOK', None),
        ]
        for i, shell in enumerate(self.each_shell()):
            for j, (reply, want) in enumerate(cases):
                tag = f'{i}-{j}'
                self.fresh(tag)
                (self.tmp / 'ccid').write_text(reply + '\n')
                self.assertEqual(self.collect(shell, tag)['iccid'], want, reply)
