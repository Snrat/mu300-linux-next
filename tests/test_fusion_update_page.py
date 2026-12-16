"""The device's System update page: its ucode backend on a fixture root, its RPC surface and its view.

Checking happens when the page is opened or asked; the page polls only while an operation runs.
"""
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest

from helpers import TOP, ucode, ucode_paths

APP = TOP / 'openwrt/luci-app-mu300'
VIEW = APP / 'htdocs/luci-static/resources/view/mu300/update.js'
PLUGIN = APP / 'root/usr/share/rpcd/ucode/fusionupdate.uc'
MODULE = APP / 'root/usr/share/ucode/mu300/update.uc'


@unittest.skipUnless(ucode(), 'ucode required')
class Backend(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='update-page-')
        self.addCleanup(self.temp.cleanup)
        root = self.root = Path(self.temp.name) / 'root'
        state = root / 'mnt/mu300-disk/.fusion-update'
        for path, data in {
            'etc/mu300/release.json': json.dumps({'profile': 'mu300', 'image_version': 'mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7',
                                                  'private_version': 'fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7'}),
            'mnt/mu300-disk/.fusion-update/index/check.json': json.dumps({
                'version': 'fusion-1.1.0', 'newer': True, 'installed': 'fusion-1.0.0', 'published': '2026-12-10',
                'bundle': {'name': 'MU300-fusion-1.1.0-universal-portable.zip', 'bytes': 1000, 'sha256': 'a' * 64},
                'notes': {'zh': '说明', 'en': 'notes'}}),
            'mnt/mu300-disk/.fusion-update/rollback/plan.json': '{}',
            'mnt/mu300-disk/openwrt.old/etc/mu300/image-version': 'mu300-fusion-0.9.0-r20261101.000000-gaaaaaaaa-sbbbbbbbb\n',
            'mnt/mu300-disk/.fusion-update/download/MU300-fusion-1.1.0-universal-portable.zip.part': 'x' * 400,
            'mnt/mu300-disk/.fusion-update/web.log': ''.join(f'line {i}\n' for i in range(40)),
            'proc/4242/cmdline': 'sh\0/opt/mu300/bin/fusion-update\0apply\0',
        }.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(data, encoding='utf-8')
        self.confdir = Path(self.temp.name) / 'config'
        self.confdir.mkdir()
        (self.confdir / 'fusion_update').write_text((TOP / 'openwrt/overlay/etc/config/fusion_update').read_text())
        p = subprocess.run(ucode() + ucode_paths() + [str(TOP / 'tests/fusion_update_page.uc'), str(root), str(self.confdir)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.out = json.loads(p.stdout)

    def test_status_reports_versions_check_rollback_and_log(self):
        first = self.out['first']
        self.assertEqual((first['installed'], first['profile'], first['running']), ('fusion-1.0.0', 'mu300', False))
        self.assertEqual(first['check']['version'], 'fusion-1.1.0')
        self.assertTrue(first['check']['newer'])
        self.assertEqual(first['rollback']['version'], 'mu300-fusion-0.9.0-r20261101.000000-gaaaaaaaa-sbbbbbbbb')
        self.assertEqual(first['source'], self.out['default'])
        self.assertEqual(first['log'], [f'line {i}' for i in range(10, 40)])
        self.assertEqual(first['status']['stage'], 'idle')

    def test_a_check_for_another_release_is_not_shown_or_used(self):
        # G5 observation 14: after a rollback the page showed the check made before it ("fusion-1.2.0 · up to date")
        other = self.out['other_release']
        self.assertEqual(other['status']['installed'], 'fusion-0.9.0')
        self.assertIsNone(other['status']['check'])
        self.assertEqual(other['upgrade'], {'ok': False, 'error': 'no_update'})
        no_installed = self.out['no_installed']
        self.assertIsNone(no_installed['status']['check'])
        self.assertEqual(no_installed['upgrade'], {'ok': False, 'error': 'no_update'})
        self.assertEqual(no_installed['started'], 0)

    def test_fixed_commands_only(self):
        self.assertEqual([self.out['check'], self.out['upgrade'], self.out['rollback']], [{'ok': True}] * 3)
        self.assertEqual(self.out['started'], [
            ['/opt/mu300/bin/fusion-update', 'check'],
            ['/bin/sh', '-c', '"$0" download && "$0" apply --reboot', '/opt/mu300/bin/fusion-update'],
            ['/opt/mu300/bin/fusion-update', 'rollback', '--reboot'],
            # the upload scenarios below: only the one fixed upload path, never a name from the page
            ['/opt/mu300/bin/fusion-update', 'inspect-file', '/mnt/mu300-disk/.fusion-update/upload-system.zip'],
            ['/opt/mu300/bin/fusion-update', 'apply-file', '/mnt/mu300-disk/.fusion-update/upload-system.zip',
             '--reboot']])

    def test_running_operation_refuses_commands_and_shows_progress(self):
        running = self.out['running']
        self.assertTrue(running['running'])
        self.assertEqual(running['progress'], {'done': 400, 'total': 1000})
        self.assertEqual(self.out['busy'], [{'ok': False, 'error': 'busy'}] * 3)
        # so does an extension operation, whose lock it is too; the page shows no operation of its own for it
        self.assertEqual(self.out['extensions_busy'], [{'ok': False, 'error': 'busy'}] * 3 + [False])
        gone = self.out['gone']
        self.assertFalse(gone['running'])
        self.assertEqual((gone['status']['result'], gone['status']['message']), ('failed', 'stopped'))
        self.assertEqual(gone['status']['message_zh'], '已中断')
        self.assertIsNone(gone['progress'])

    def test_a_finished_update_after_its_reboot_says_it_runs(self):
        # G5: after the reboot the line still read "reboot to start it"
        self.assertIs(self.out['rebooted'].get('rebooted'), True)
        self.assertEqual(self.out['rebooted']['message_zh'], 'fusion-1.0.0 已安装，重启后生效')
        self.assertNotIn('rebooted', self.out['not_yet'])
        self.assertIs(self.out['rolled_back'].get('rebooted'), True)
        self.assertNotIn('rebooted', self.out['other_version'])

    def test_an_uploaded_release_is_checked_before_it_can_be_installed(self):
        no = {'ok': False, 'error': 'no_upload'}
        self.assertEqual(self.out['no_upload'], [no, no])
        unchecked = self.out['unchecked']
        self.assertIs(unchecked['status']['uploaded'], True)
        self.assertIsNone(unchecked['status']['upload'])
        self.assertEqual(unchecked['apply'], {'ok': False, 'error': 'not_inspected'})
        self.assertEqual(self.out['inspect'], {'ok': True})
        checked = self.out['checked']
        self.assertEqual(checked['status']['upload'], {
            'version': 'fusion-1.1.0', 'installed': 'fusion-1.0.0', 'signer': 'mu300-fusion',
            'image_version': 'mu300-fusion-1.1.0-r20261210.000000-gcccccccc-sdddddddd', 'bytes': 3})
        self.assertEqual(checked['apply'], {'ok': True})
        replaced = self.out['replaced']
        self.assertIsNone(replaced['status']['upload'])
        self.assertEqual(replaced['apply'], {'ok': False, 'error': 'not_inspected'})
        upload = '/mnt/mu300-disk/.fusion-update/upload-system.zip'
        self.assertEqual(self.out['upload_started'], [['/opt/mu300/bin/fusion-update', 'inspect-file', upload],
                                                      ['/opt/mu300/bin/fusion-update', 'apply-file', upload, '--reboot']])

    def test_view_shows_the_chinese_message_and_the_reboot(self):
        source = VIEW.read_text(encoding='utf-8')
        self.assertIn("if (M.uiLanguage() === 'zh' && status.message_zh) return status.message_zh;", source)
        self.assertIn('if (status.rebooted) text = ', source)
        self.assertIn(r"/^stopped( during |$)/.test(status.message || '')", source)

    def test_source_is_a_checked_http_url_kept_in_uci(self):
        self.assertEqual([r['ok'] for r in self.out['sources']], [True, True])
        self.assertEqual(self.out['stored'], 'http://192.168.77.2:8000/fusion-index.json')
        self.assertEqual(self.out['invalid'], [{'ok': False, 'error': 'invalid_source'}] * 5)
        self.assertEqual(self.out['after_invalid'], 'http://192.168.77.2:8000/fusion-index.json')
        self.assertEqual(self.out['reset'], {'ok': True, 'source': self.out['default']})
        self.assertNotIn('option source', (self.confdir / 'fusion_update').read_text())
        self.assertEqual(self.out['valid'], [True, False, False])


class Surface(unittest.TestCase):
    def test_acl_exposes_status_for_reading_and_fixed_commands(self):
        acl = json.loads((APP / 'root/usr/share/rpcd/acl.d/fusion-update.json').read_text())['luci-app-mu300']
        self.assertEqual(acl['read']['ubus'], {'fusionupdate': ['status']})
        self.assertEqual(acl['write']['ubus'], {'fusionupdate': ['check', 'upgrade', 'rollback', 'inspect_upload',
                                                                 'apply_upload', 'set_source']})
        # the page may write the one upload file and nothing else
        self.assertEqual(acl['write']['cgi-io'], ['upload'])
        self.assertEqual(acl['write']['file'], {'/mnt/mu300-disk/.fusion-update/upload-system.zip': ['write']})
        plugin = PLUGIN.read_text()
        self.assertEqual(re.findall(r'^\t\t(\w+): \{', plugin, re.M),
                         ['status', 'check', 'upgrade', 'rollback', 'inspect_upload', 'apply_upload', 'set_source'])
        self.assertEqual(plugin.count('args:'), 1)
        self.assertIn("args: { url: '' }", plugin)
        module = MODULE.read_text(encoding='utf-8')
        self.assertNotIn('popen', module)
        self.assertEqual(module.count('system('), 1)
        self.assertIn("'https://github.com/Snrat/mu300-linux-next/releases/latest/download/fusion-index.json'", module)

    def test_menu_entry_and_its_translations(self):
        menu = json.loads((APP / 'root/usr/share/luci/menu.d/luci-app-mu300.json').read_text(encoding='utf-8'))
        entry = menu['admin/system/fusion-update']
        self.assertEqual((entry['title'], entry['action']['path']), ('系统更新', 'mu300/update'))
        for lang, text in (('en', 'System update'), ('tr', 'Sistem güncellemesi')):
            self.assertIn(f'msgid "系统更新"\nmsgstr "{text}"', (APP / f'po/{lang}/mu300.po').read_text(encoding='utf-8'))
            data = (APP / f'lmo/mu300.{lang}.lmo').read_bytes()
            index = struct.unpack('>I', data[-4:])[0]
            texts = {data[o:o + n].decode() for _, _, o, n in
                     (struct.unpack('>IIII', data[at:at + 16]) for at in range(index, len(data) - 4, 16))}
            self.assertIn(text, texts)

    def test_view_checks_on_open_and_polls_only_while_running(self):
        source = VIEW.read_text(encoding='utf-8')
        self.assertNotIn('setInterval', source)
        self.assertIn("object: 'fusionupdate'", source)
        self.assertEqual(set(re.findall(r"object: '([\w-]+)'", source)), {'fusionupdate', 'fusionextensions'})
        # of the extensions only their state is read, when an operation has ended; what installs them stays on their page
        self.assertEqual(re.findall(r"object: 'fusionextensions', method: '(\w+)'", source), ['status'])
        self.assertIn('self.start(callCheck, true)', source)
        self.assertIn('if (s.running) self.timer = setTimeout', source)
        # two confirmations before an update and before installing an upload, one before a rollback
        self.assertEqual(source.count('M.confirmBox('), 5)
        self.assertIn("var UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-system.zip';", source)
        self.assertIn("if (call === callUpgrade || call === callRollback || call === callApplyUpload) self.restarting = true;",
                      source)
        for text in re.findall(r"el\('\w+', '([^']+)'", source) + re.findall(r"t\('([^']+)'\)", source):
            if re.search(r'[一-鿿]', text):
                self.assertIn(f"'{text}':", source, 'untranslated: ' + text)

    def test_default_configuration_ships_with_the_image(self):
        self.assertEqual((TOP / 'openwrt/overlay/etc/config/fusion_update').read_text(), "config fusion_update 'main'\n")


if __name__ == '__main__':
    unittest.main()
