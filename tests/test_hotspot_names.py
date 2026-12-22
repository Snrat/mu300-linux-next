"""A hotspot name or password with special characters arrives whole: from Android's XML through the installers' scripts,
and from hotspot.conf into /etc/config/wireless on the first boot. With a ' in the name openwrt-wifi-config used to
configure a hotspot without name, encryption and password, and "Tom & Jerry" became "Tom &amp; Jerry" (2026-12-16)."""
import re
import shutil
import subprocess
import unittest
from xml.sax.saxutils import escape

from helpers import BIN, TOP, ShellTest, requires

XML = '/data/misc/apexdata/com.android.wifi/WifiConfigStoreSoftAp.xml'
NAMES = ['Plain', "Leo's", "'", "''a'", 'Tom & Jerry', 'say "hi"', 'a<b>c', 'R&amp;D', 'x &lt; y', '50% $HOME `id` \\n \\', '热点 😀',
         ' two  spaces ', '#;|*?', '-n']
PASSWORDS = ['password123', "it's-my-wifi", "''''''''", 'a&lt;b&amp;c', '"quoted" & <more>', 'back\\slash\\\\', '$(reboot) `id`']


class AndroidHotspot(ShellTest):
    """The sed lines of every script that reads Android's hotspot, on a file as Android writes it: AOSP's serializer
    leaves a ' as it is; &apos; is read too."""

    def readers(self):
        install = (TOP / 'tools/android-install.sh').read_text()
        image = (TOP / 'desktop/android-image.sh').read_text()
        engine = (TOP / 'installer/engine/internal/service/device_hotspot.go').read_text()
        yield 'android-install.sh', re.search(r'\n    X=/data/misc.*?\n    psk=.*?\n', install, re.S).group(0), 'ssid', 'psk'
        yield 'android-image.sh', re.search(r'\n    X=/data/misc.*?\n    WIFI_KEY=.*?\n', image, re.S).group(0), 'SSID', 'WIFI_KEY'
        yield 'device_hotspot.go', re.search(r'const androidSoftAP = `(.*?)`', engine, re.S).group(1) + '\n', 'ssid', 'psk'

    def write(self, name, password, apostrophe="'"):
        entities = {'"': '&quot;', "'": apostrophe}
        path = self.tmp / 'softap.xml'
        path.write_text("<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n<WifiConfigStoreData>\n<SoftAp>\n"
                        f'<string name="WifiSsid">{escape(name, entities)}</string>\n<boolean name="HiddenSSID" value="false" />\n'
                        f'<string name="Passphrase">{escape(password, entities)}</string>\n</SoftAp>\n</WifiConfigStoreData>\n',
                        encoding='utf-8')
        return path

    def read(self, shell, code, ssid, psk, path):
        r = self.sh(shell, code.replace(XML, str(path)) + f'\nprintf "\\n[%s]\\n[%s]\\n" "${ssid}" "${psk}"')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_every_reader_gives_the_name_and_password_as_android_shows_them(self):
        readers = list(self.readers())
        self.assertEqual(len(readers), 3)
        for shell in self.each_shell():
            for reader, code, ssid, psk in readers:
                for i, name in enumerate(NAMES):
                    password = PASSWORDS[i % len(PASSWORDS)]
                    for apostrophe in ("'", '&apos;') if "'" in name + password else ("'",):
                        with self.subTest(reader=reader, name=name, apostrophe=apostrophe):
                            out = self.read(shell, code, ssid, psk, self.write(f'"{name}"', password, apostrophe))
                            self.assertTrue(out.endswith(f'\n[{name}]\n[{password}]\n'), out)
                            if reader == 'device_hotspot.go':   # what the host reads: the name alone
                                self.assertEqual(out, f'{name}\n[{name}]\n[{password}]\n')

    def test_an_unquoted_name(self):
        for shell in self.each_shell():
            for reader, code, ssid, psk in self.readers():
                out = self.read(shell, code, ssid, psk, self.write('Plain', 'password123'))
                self.assertTrue(out.endswith('\n[Plain]\n[password123]\n'), (reader, out))

    def test_the_import_from_a_computer(self):
        """tools/android-import-hotspot.sh quotes the same lines twice more, for adb and su."""
        self.stub('adb', 'printf "%s" "$2" > "$STUBLOG/command"')
        r = subprocess.run(['sh', str(TOP / 'tools/android-import-hotspot.sh')], capture_output=True, text=True,
                           env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        command = (self.tmp / 'command').read_text()
        # run what su gets: the part that reads the file
        lines = re.search(r'\nX=/data/misc.*?\n(psk=.*?\n)', command, re.S).group(0).replace("'\"'\"'", "'")
        for shell in self.each_shell():
            for name, password in zip(NAMES, PASSWORDS * 2):
                out = self.read(shell, lines, 'ssid', 'psk', self.write(f'"{name}"', password))
                self.assertTrue(out.endswith(f'\n[{name}]\n[{password}]\n'), (name, out))


@requires('uci', why="OpenWrt's own parser reads the batch")
class FirstBootHotspot(ShellTest):
    def test_name_and_password_reach_the_wireless_configuration(self):
        root = self.tmp / 'root'
        for folder in ('etc/mu300', 'etc/config', 'sys/class/ieee80211/phy0', 'tmp/.uci'):
            (root / folder).mkdir(parents=True)
        (root / 'etc/openwrt_release').write_text("DISTRIB_ID='OpenWrt'\n")
        # (its changes staged in the test root: in the host's /tmp/.uci, a test running beside it that reads the
        # wireless configuration with libuci found them pending - test_hotspot_key_toggle, test_hotspot)
        self.stub('uci', f'exec {shutil.which("uci")} -c "{root}/etc/config" -t "{root}/tmp/.uci" "$@"')
        self.stub('wifi', 'exit 0')
        self.stub('logger', ':')
        for shell in self.each_shell():
            for i, name in enumerate(NAMES):
                password = PASSWORDS[i % len(PASSWORDS)]
                with self.subTest(name=name, password=password):
                    (root / 'etc/mu300/wifi-configured').unlink(missing_ok=True)
                    (root / 'etc/config/wireless').write_text('')
                    (root / 'etc/mu300/hotspot.conf').write_text(
                        f'SSID={name}\nPSK={password}\nBAND=5\nCHANNEL=36\nCOUNTRY=CN\n', encoding='utf-8')
                    r = self.script(shell, BIN / 'openwrt-wifi-config', MU300_SYSROOT=root)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual((root / 'tmp/.uci/wireless').read_text(), '', 'staged and committed here')
                    for option, value in (('ssid', name), ('key', password), ('encryption', 'psk2'), ('mode', 'ap')):
                        got = subprocess.run([shutil.which('uci'), '-c', str(root / 'etc/config'), '-t', str(root / 'tmp/.uci'), '-q',
                                              'get', f'wireless.ap0.{option}'],
                                             capture_output=True, text=True).stdout
                        self.assertEqual(got, value + '\n', option)


@requires('uci', why="OpenWrt's own uci stages and commits the wireless configuration")
class HotspotCommit(ShellTest):
    """The configured stamp follows a saved configuration only (kanoqwq/u30pro_openwrt 7a971dc6). "uci batch" exits 0
    even when its lines fail; without the stamp the next boot imports the hotspot again, with it never."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root'
        for folder in ('etc/mu300', 'etc/config', 'sys/class/ieee80211/phy0', 'tmp/.uci'):
            (self.root / folder).mkdir(parents=True)
        (self.root / 'etc/openwrt_release').write_text("DISTRIB_ID='OpenWrt'\n")
        (self.root / 'etc/mu300/hotspot.conf').write_text('SSID=Name\nPSK=password123\nBAND=5\nCHANNEL=36\nCOUNTRY=CN\n')
        (self.tmp / 'no-changes').mkdir()
        # what is saved in /etc/config/wireless, without the changes staged in the test root's /tmp/.uci
        self.uci = [shutil.which('uci'), '-c', str(self.root / 'etc/config'), '-t', str(self.tmp / 'no-changes')]
        # UCI_COMMIT=fail: the commit fails (a full or read-only overlay); skip: it says 0 and saves nothing
        self.stub('uci', f'''case " $* " in *" commit "*)
    case "${{UCI_COMMIT:-}}" in fail) echo "uci: I/O error" >&2; exit 1 ;; skip) exit 0 ;; esac ;;
esac
exec "{shutil.which('uci')}" -c "{self.root}/etc/config" -t "{self.root}/tmp/.uci" "$@"''')
        self.stub('wifi', 'exit 0')
        self.stub('logger', 'echo "$*" >> "$STUBLOG/logger"')
        self.stamp = self.root / 'etc/mu300/wifi-configured'

    def configure(self, shell, wireless='', **env):
        (self.root / 'etc/config/wireless').write_text(wireless)
        (self.root / 'tmp/.uci/wireless').unlink(missing_ok=True)
        (self.tmp / 'logger').unlink(missing_ok=True)
        return self.script(shell, BIN / 'openwrt-wifi-config', MU300_SYSROOT=self.root, **env)

    def saved(self, option):
        return subprocess.run(self.uci + ['-q', 'get', option], capture_output=True, text=True).stdout.strip()

    def test_the_stamp_is_written_only_after_the_settings_are_saved(self):
        for shell in self.each_shell():
            for commit, why in (('fail', 'uci commit wireless failed'), ('skip', 'the commit left wireless changes staged')):
                with self.subTest(commit=commit):
                    self.stamp.unlink(missing_ok=True)
                    r = self.configure(shell, UCI_COMMIT=commit)
                    self.assertEqual(r.returncode, 1, r.stdout)
                    self.assertIn(f'hotspot: first configuration: {why}', r.stderr)
                    self.assertIn(why, (self.tmp / 'logger').read_text())
                    self.assertNotIn('wireless configured', r.stdout)
                    self.assertFalse(self.stamp.exists())
                    self.assertEqual(self.saved('wireless.ap0.ssid'), '')
            self.stamp.unlink(missing_ok=True)
            r = self.configure(shell)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(self.stamp.exists())
            self.assertEqual((self.saved('wireless.ap0.ssid'), self.saved('wireless.ap0.key')), ('Name', 'password123'))

    def test_a_stamp_that_cannot_be_written_is_an_error(self):
        for shell in self.each_shell():
            self.stamp.unlink(missing_ok=True)
            self.stamp.symlink_to(self.tmp / 'no such directory' / 'wifi-configured')
            r = self.configure(shell)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn('wifi-configured could not be written', r.stderr)
            self.assertNotIn('wireless configured', r.stdout)
            self.assertEqual(self.saved('wireless.ap0.ssid'), 'Name')
            self.stamp.unlink()

    def test_the_dfs_correction_reports_a_failed_commit(self):
        radio = ("config wifi-device 'radio0'\n\toption type 'mac80211'\n\toption band '5g'\n\toption channel '60'\n"
                 "\toption htmode 'VHT80'\n\toption country 'CN'\n")
        self.stamp.touch()
        for shell in self.each_shell():
            for commit, why in (('fail', 'uci commit wireless failed'), ('skip', 'the commit left wireless changes staged')):
                with self.subTest(commit=commit):
                    r = self.configure(shell, radio, UCI_COMMIT=commit)
                    self.assertEqual(r.returncode, 1, r.stderr)
                    self.assertIn(f'channel 36 for DFS channel 60: {why}', r.stderr)
                    self.assertEqual(self.saved('wireless.radio0.channel'), '60')
            r = self.configure(shell, radio)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.saved('wireless.radio0.channel'), self.saved('wireless.radio0.htmode')), ('36', 'VHT80'))


if __name__ == '__main__':
    unittest.main()
