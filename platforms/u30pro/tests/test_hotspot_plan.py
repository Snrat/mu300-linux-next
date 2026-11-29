"""The installer's hotspot choice: Android's hotspot when it can be read, else <ModelName>-<MAC4> and a random password.

desktop/installer.py (the CLI, and the code the GUI drives) decides on the host. The device-side scripts that write
/etc/mu300/hotspot.conf (desktop/android-image.sh, desktop/configure.sh) only carry out that decision. Nothing here
connects to a device: Android is a fake whose shell answers the two questions the plan asks.
"""
import importlib.util
import io
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TOP = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('desktop_installer_hotspot', TOP / 'desktop' / 'installer.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

PSK = re.compile(r'^[A-HJ-NP-Za-km-z2-9]{12}$')


class FakeAndroid:
    def __init__(self, profile='f50', model='F50\nmu300', softap='', mac='02:11:22:33:ab:cd'):
        self.profile, self.model, self.softap, self.mac, self.asked = profile, model, softap, mac, []

    def shell(self, script, root=True, timeout=1800):
        self.asked.append(script)
        if 'WifiSsid' in script:
            return self.softap
        if '/sys/class/net/wlan0/address' in script:
            return (self.mac or '') + '\n'
        raise AssertionError('unexpected device command: ' + script)


def env_values(text):
    return {line.split('=', 1)[0]: shlex.split(line.split('=', 1)[1])[0] if line.split('=', 1)[1] != "''" else ''
            for line in text.splitlines()}


class ModelNames(unittest.TestCase):
    def test_names_follow_the_profile_and_the_m3_identity(self):
        for profile, model, name, marker in [
                ('f50', 'F50\nmu300', 'F50', ''), ('v50', 'V50\nMU3351', 'V50', ''),
                ('u30air', 'ZTE U30 Air\nu30air', 'U30Air', ''), ('u30air', 'MU5352\r\nMU5352\r\n', 'M3', 'm3'),
                ('u30pro', 'MU5358E\nMU5358E', 'U30Pro', ''), ('f50pro', 'MU3356', 'F50Pro', '')]:
            self.assertEqual(installer.hotspot_model(profile, model), (name, marker), (profile, model))

    def test_an_unknown_profile_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'No hotspot model name'):
            installer.hotspot_model('e5', '')

    def test_key_alphabet_is_the_one_hotspot_start_uses(self):
        start = (TOP / 'rootfs/overlay/opt/mu300/bin/hotspot-start').read_text()
        self.assertIn("tr -dc 'A-HJ-NP-Za-km-z2-9'", (TOP / 'rootfs/overlay/opt/mu300/lib/model-name.sh').read_text())
        self.assertNotIn('urandom', start)
        for _ in range(20):
            self.assertRegex(installer.hotspot_key(), PSK)
        self.assertEqual(set(installer.HOTSPOT_KEY_CHARS) & set('IOl01'), set())


class Plan(unittest.TestCase):
    def test_an_explicit_name_and_password_win_without_asking_the_device(self):
        a = FakeAndroid(softap='Android AP')
        plan = installer.hotspot_plan(a, SimpleNamespace(wifi_key='ABCDEFGHJKLM'), 'My AP', 'my password')
        self.assertEqual((plan['source'], plan['ssid'], plan['key'], plan['generated']), ('user', 'My AP', 'my password', False))
        self.assertEqual(a.asked, [])

    def test_android_hotspot_is_imported_when_readable(self):
        a = FakeAndroid(softap='Home Wi-Fi')
        plan = installer.hotspot_plan(a, SimpleNamespace(wifi_key=''))
        self.assertEqual((plan['source'], plan['ssid'], plan['key'], plan['generated']), ('android', 'Home Wi-Fi', '', False))
        self.assertEqual(len(a.asked), 1, 'the MAC is not needed when Android supplies the hotspot')

    def test_otherwise_model_mac_and_a_random_password(self):
        for profile, model, name in [('f50', 'F50', 'F50'), ('v50', 'V50\nMU3351', 'V50'), ('u30air', 'U30 Air', 'U30Air'),
                                     ('u30air', 'MU5352\nMU5352', 'M3'), ('u30pro', 'MU5358', 'U30Pro'),
                                     ('f50pro', 'MU3356', 'F50Pro')]:
            plan = installer.hotspot_plan(FakeAndroid(profile, model), SimpleNamespace())
            self.assertEqual((plan['source'], plan['ssid'], plan['generated']), ('generated', name + '-ABCD', True))
            self.assertRegex(plan['key'], PSK)
            self.assertNotEqual(plan['key'], 'openwrt1234')

    def test_a_password_that_was_already_shown_is_kept_and_a_bad_one_is_replaced(self):
        good = installer.hotspot_plan(FakeAndroid(), SimpleNamespace(wifi_key='ABCDEFGHJKLM'))
        self.assertEqual(good['key'], 'ABCDEFGHJKLM')
        for bad in ('', None, 'short', 'has0ambiguous1', 'ABCDEFGHJKLMN'):
            plan = installer.hotspot_plan(FakeAndroid(), SimpleNamespace(wifi_key=bad))
            self.assertRegex(plan['key'], PSK)
            self.assertNotEqual(plan['key'], bad)

    def test_no_android_mac_leaves_the_name_to_first_boot(self):
        for mac in ('', 'not a mac', '02:11:22'):
            plan = installer.hotspot_plan(FakeAndroid(mac=mac), SimpleNamespace())
            self.assertEqual((plan['source'], plan['ssid'], plan['ssid_pattern']), ('generated', '', 'F50-<MAC4>'))
            self.assertRegex(plan['key'], PSK)

    def test_the_device_side_import_check_matches_the_installer_scripts(self):
        """ANDROID_SOFTAP_SSID run for real: the name only when the password has 8+ characters."""
        sh = shutil.which('sh')
        if not sh:
            self.skipTest('no sh')
        xml = ('<string name="WifiSsid">&quot;Home Away&quot;</string>\n<string name="Passphrase">%s</string>\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'softap.xml'
            script = installer.ANDROID_SOFTAP_SSID.replace('/data/misc/apexdata/com.android.wifi/WifiConfigStoreSoftAp.xml', str(path))
            for passphrase, want in [('longenough', 'Home Away'), ('seven77', ''), ('', '')]:
                path.write_text(xml % passphrase)
                out = subprocess.run([sh, '-c', script], capture_output=True, text=True).stdout
                self.assertEqual(out, want, passphrase)
            path.unlink()
            self.assertEqual(subprocess.run([sh, '-c', script], capture_output=True, text=True).stdout, '')
        names = (TOP / 'tools/android-install.sh').read_text()
        self.assertIn('WifiSsid">&quot;', names)
        self.assertIn('WifiSsid">&quot;', installer.ANDROID_SOFTAP_SSID)


class Settings(unittest.TestCase):
    def settings(self, android, typed=(), **args):
        with patch('builtins.input', side_effect=list(typed) or ['', '']):
            return env_values(installer.settings(SimpleNamespace(**args), 2048, 'sd', '7.2', android))

    def test_default_imports_android_and_sends_nothing(self):
        values = self.settings(FakeAndroid(softap='Home'))
        self.assertEqual((values['SSID'], values['WIFI_KEY'], values['DEVICE_MODEL']), ('', '', ''))
        self.assertEqual((installer.HOTSPOT_PLAN['source'], installer.HOTSPOT_PLAN['ssid']), ('android', 'Home'))

    def test_fallback_sends_the_generated_pair_and_the_m3_marker(self):
        values = self.settings(FakeAndroid('u30air', 'MU5352\nMU5352'))
        self.assertEqual(values['SSID'], 'M3-ABCD')
        self.assertRegex(values['WIFI_KEY'], PSK)
        self.assertEqual(values['DEVICE_MODEL'], 'm3')
        self.assertEqual(installer.HOTSPOT_PLAN['key'], values['WIFI_KEY'])

    def test_fallback_without_mac_sends_only_the_password(self):
        values = self.settings(FakeAndroid(mac=''))
        self.assertEqual(values['SSID'], '')
        self.assertRegex(values['WIFI_KEY'], PSK)

    def test_what_the_user_types_wins(self):
        values = self.settings(FakeAndroid(softap='Home'), typed=['Mine', 'my own pass', ''])
        self.assertEqual((values['SSID'], values['WIFI_KEY']), ('Mine', 'my own pass'))
        self.assertEqual(installer.HOTSPOT_PLAN['source'], 'user')

    def test_a_short_typed_password_is_refused(self):
        with patch('builtins.input', side_effect=['Mine', 'short']):
            with self.assertRaisesRegex(ValueError, '8–63'):
                installer.settings(SimpleNamespace(), 2048, 'sd', '7.2', FakeAndroid())

    def test_gui_never_prompts_and_reports_the_plan(self):
        notes = []
        with patch.object(installer, 'GUI', SimpleNamespace(note_hotspot=notes.append)), \
                patch('builtins.input', side_effect=AssertionError('prompt')):
            values = env_values(installer.settings(SimpleNamespace(wifi_key='ABCDEFGHJKLM'), 2048, 'part', '7.2', FakeAndroid()))
        self.assertEqual((values['SSID'], values['WIFI_KEY']), ('F50-ABCD', 'ABCDEFGHJKLM'))
        self.assertEqual([n['source'] for n in notes], ['generated'])


class Summary(unittest.TestCase):
    def shown(self, plan):
        with patch.object(installer, 'HOTSPOT_PLAN', plan), redirect_stdout(io.StringIO()) as out:
            installer.display_outcome(installer.Outcome('success', 'done', 'reboot'), 1)
        return out.getvalue()

    def test_a_generated_pair_is_shown_at_the_end(self):
        text = self.shown(installer.hotspot_plan(FakeAndroid('v50', 'V50'), SimpleNamespace(wifi_key='ABCDEFGHJKLM')))
        self.assertIn('SSID: V50-ABCD', text)
        self.assertIn('Password / 密码: ABCDEFGHJKLM', text)
        self.assertLess(text.index('done'), text.index('V50-ABCD'))

    def test_a_generated_password_without_a_name_says_how_the_name_is_made(self):
        text = self.shown(installer.hotspot_plan(FakeAndroid('v50', 'V50', mac=''), SimpleNamespace(wifi_key='ABCDEFGHJKLM')))
        self.assertIn('V50-<MAC4>', text)
        self.assertIn('ABCDEFGHJKLM', text)

    def test_an_imported_or_typed_password_is_never_printed(self):
        text = self.shown(installer.hotspot_plan(FakeAndroid(softap='Home'), SimpleNamespace()))
        self.assertIn('Home', text)
        self.assertNotIn('Password', text)
        text = self.shown(installer.hotspot_plan(FakeAndroid(), SimpleNamespace(), 'Mine', 'typed secret'))
        self.assertIn('Mine', text)
        self.assertNotIn('typed secret', text)

    def test_no_plan_adds_nothing(self):
        self.assertNotIn('Hotspot', self.shown(None))


class DeviceScripts(unittest.TestCase):
    """desktop/configure.sh and the hotspot block of desktop/android-image.sh carry out the host's decision."""

    def configure(self, ssid, key, marker='', existing=None):
        sh = shutil.which('sh')
        if not sh:
            self.skipTest('no sh')
        with tempfile.TemporaryDirectory() as tmp:
            root, payload = Path(tmp) / 'root', Path(tmp) / 'payload'
            (root / 'etc' / 'mu300').mkdir(parents=True)
            payload.mkdir()
            (payload / 'desktop-settings.env').write_text(f"SSID={shlex.quote(ssid)}\nWIFI_KEY={shlex.quote(key)}\nAPN=''\n"
                                                          f"DEVICE_MODEL={shlex.quote(marker)}\n")
            conf = root / 'etc' / 'mu300' / 'hotspot.conf'
            if existing:
                conf.write_text(existing)
            code = f'P={shlex.quote(str(payload))}; . {shlex.quote(str(TOP / "desktop/configure.sh"))}; desktop_configure {shlex.quote(str(root))}'
            r = subprocess.run([sh, '-c', code], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            return (conf.read_text() if conf.exists() else None,
                    (root / 'etc/mu300/device-model').read_text() if (root / 'etc/mu300/device-model').exists() else None)

    def test_name_and_password_replace_the_imported_file(self):
        conf, _ = self.configure('F50-ABCD', 'ABCDEFGHJKLM', existing='SSID=Home\nPSK=home password\n')
        self.assertEqual(conf, 'SSID=F50-ABCD\nPSK=ABCDEFGHJKLM\nBAND=5\nCHANNEL=auto\nCOUNTRY=CN\n')

    def test_password_only_leaves_the_name_to_first_boot(self):
        conf, _ = self.configure('', 'ABCDEFGHJKLM')
        self.assertEqual(conf, 'PSK=ABCDEFGHJKLM\nBAND=5\nCHANNEL=auto\nCOUNTRY=CN\n')

    def test_nothing_sent_keeps_what_the_device_imported(self):
        conf, marker = self.configure('', '', existing='SSID=Home\nPSK=home password\n')
        self.assertEqual((conf, marker), ('SSID=Home\nPSK=home password\n', None))
        self.assertIsNone(self.configure('', '')[0])

    def test_the_m3_marker_is_written_only_when_sent(self):
        self.assertEqual(self.configure('', '', 'm3')[1], 'm3\n')

    def test_image_script_has_the_same_rules(self):
        text = (TOP / 'desktop/android-image.sh').read_text()
        self.assertIn('if [ -z "${SSID:-}" ] && [ -z "${WIFI_KEY:-}" ]; then', text)
        self.assertIn('[ "${#WIFI_KEY}" -ge 8 ] || { SSID=; WIFI_KEY=; }', text)
        self.assertIn('if [ -n "${SSID:-}" ] || [ -n "${WIFI_KEY:-}" ]; then', text)
        self.assertIn('/etc/mu300/device-model', text)
        self.assertNotIn('openwrt1234', text)


if __name__ == '__main__':
    unittest.main()
