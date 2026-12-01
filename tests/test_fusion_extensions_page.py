"""The device's Extensions page: its ucode backend on a fixture root, its RPC surface and its view.

The catalog is checked when the page is opened or asked; the page polls only while an operation runs. Commands are
fixed fusion-update commands with an id checked against what is installed or offered.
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
VIEW = APP / 'htdocs/luci-static/resources/view/mu300/extensions.js'
PLUGIN = APP / 'root/usr/share/rpcd/ucode/fusionextensions.uc'
MODULE = APP / 'root/usr/share/ucode/mu300/extensions.uc'
UPDATER = TOP / 'rootfs/overlay/opt/mu300/bin/fusion-update'


def entry(ident, name, version, group, manifest):
    return {'id': ident, 'name': name, 'group': group, 'version': version, 'openwrt': '25.12.6', 'arch': 'aarch64_generic',
            'platforms': ['ums9620'], 'file': f'{ident}-{version}.fusion-ext.zip', 'bytes': 2000, 'payload_bytes': 1800,
            'sha256': 'a' * 64, 'manifest_sha256': manifest, 'description': {'zh': name + ' 说明', 'en': name + ' text'},
            'sources': [{'name': ident, 'url': 'https://example.invalid/' + ident, 'license': 'MIT'}],
            'installed': None, 'update': False, 'kept': False}


@unittest.skipUnless(ucode(), 'ucode required')
class Backend(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='extensions-page-')
        self.addCleanup(self.temp.cleanup)
        root = self.root = Path(self.temp.name) / 'root'
        listing = {'published': '2026-12-10', 'signer': 'mu300-fusion',
                   'target': {'openwrt': '25.12.6', 'arch': 'aarch64_generic', 'platform': 'ums9620'},
                   'extensions': {'alpha': entry('alpha', 'Alpha', '1.0-2', 'proxy', 'c' * 64),
                                  'beta': entry('beta', 'Beta', '1.0-1', 'proxy', 'd' * 64)},
                   'installed': {}}
        for path, data in {
            'etc/mu300/extensions/alpha.json': json.dumps({'id': 'alpha', 'name': 'Alpha', 'version': '1.0-1', 'group': 'proxy',
                                                           'signer': 'mu300-fusion', 'manifest_sha256': 'b' * 64,
                                                           'packages': ['alpha']}),
            'etc/mu300/extensions/packages/alpha.fusion-ext.zip': 'kept',
            'etc/mu300/extensions/last-install.json': json.dumps({'format': 1, 'results': [
                {'file': 'gamma-1.0-1.fusion-ext.zip', 'status': 'failed', 'message': 'Gamma would change packages'}]}),
            'etc/mu300/extensions/pending/delta-1.0-1.fusion-ext.zip': 'waiting',
            'etc/mu300/extensions/pending/failed/gamma-1.0-1.fusion-ext.zip': 'set aside',
            'mnt/mu300-disk/.fusion-update/extensions/list.json': json.dumps(listing),
            'mnt/mu300-disk/.fusion-update/extensions/download/beta-1.0-1.fusion-ext.zip.part': 'x' * 400,
            'mnt/mu300-disk/.fusion-update/extensions-web.log': ''.join(f'line {i}\n' for i in range(40)),
            'proc/4242/cmdline': 'sh\0/opt/mu300/bin/fusion-update\0extension-install\0beta\0',
            'proc/4343/cmdline': 'sh\0/opt/mu300/bin/fusion-update\0apply\0',
        }.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(data, encoding='utf-8')
        self.confdir = Path(self.temp.name) / 'config'
        self.confdir.mkdir()
        (self.confdir / 'fusion_update').write_text((TOP / 'openwrt/overlay/etc/config/fusion_update').read_text())
        p = subprocess.run(ucode() + ucode_paths() + [str(TOP / 'tests/fusion_extensions_page.uc'), str(root), str(self.confdir)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.out = json.loads(p.stdout)

    def test_status_lists_installed_offered_pending_and_the_first_boot(self):
        first = self.out['first']
        self.assertEqual(first['installed'], [{'id': 'alpha', 'name': 'Alpha', 'version': '1.0-1', 'group': 'proxy',
                                               'signer': 'mu300-fusion', 'kept': True, 'offered': True, 'update': '1.0-2'}])
        offered = {e['id']: e for e in first['offered']}
        self.assertEqual((offered['alpha']['installed'], offered['alpha']['update']), ('1.0-1', True))
        self.assertEqual((offered['beta']['installed'], offered['beta']['update']), (None, False))
        self.assertEqual(offered['beta']['description'], {'zh': 'Beta 说明', 'en': 'Beta text'})
        self.assertEqual(first['pending'], ['delta-1.0-1.fusion-ext.zip'])
        self.assertEqual(first['last']['results'][0]['status'], 'failed')
        self.assertEqual(first['catalog']['signer'], 'mu300-fusion')
        self.assertEqual(first['source'], self.out['default'])
        self.assertEqual(first['log'], [f'line {i}' for i in range(10, 40)])
        self.assertEqual((first['status']['stage'], first['running']), ('idle', False))

    def test_fixed_commands_with_checked_ids_only(self):
        self.assertEqual(self.out['check'], {'ok': True})
        self.assertEqual(self.out['install'], [{'ok': True}, {'ok': True}, {'ok': False, 'error': 'not_offered'},
                                               {'ok': False, 'error': 'invalid_id'}, {'ok': False, 'error': 'invalid_id'}])
        self.assertEqual(self.out['remove'], [{'ok': True}, {'ok': False, 'error': 'not_installed'},
                                              {'ok': False, 'error': 'invalid_id'}])
        self.assertEqual(self.out['upload_missing'], {'ok': False, 'error': 'no_upload'})
        self.assertEqual(self.out['upload'], {'ok': True})
        bin_ = '/opt/mu300/bin/fusion-update'
        self.assertEqual(self.out['started'], [
            [bin_, 'extensions'], [bin_, 'extension-install', 'beta'], [bin_, 'extension-install', 'alpha'],
            [bin_, 'extension-remove', 'alpha'],
            [bin_, 'extension-install-file', '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip']])

    def test_running_operations_refuse_commands_and_show_progress(self):
        running = self.out['running']
        self.assertTrue(running['running'])
        self.assertEqual(running['progress'], {'done': 400, 'total': 1000})
        self.assertEqual(self.out['busy'], [{'ok': False, 'error': 'busy'}] * 4)
        gone = self.out['gone']
        self.assertEqual((gone['running'], gone['status']['result'], gone['status']['message']), (False, 'failed', 'stopped'))
        self.assertEqual(self.out['system_busy'], {'ok': False, 'error': 'busy'})

    def test_source_is_a_checked_http_url_kept_in_uci(self):
        self.assertEqual(self.out['sources'][0]['ok'], True)
        self.assertEqual(self.out['stored'], 'https://mirror.example.test/ext/fusion-extensions.json')
        self.assertEqual(self.out['invalid'], [{'ok': False, 'error': 'invalid_source'}] * 2)
        self.assertEqual(self.out['reset'], {'ok': True, 'source': self.out['default']})
        self.assertNotIn('extensions_source', (self.confdir / 'fusion_update').read_text())
        self.assertEqual(self.out['valid'], [True, False])


class Surface(unittest.TestCase):
    def test_acl_rpc_and_module(self):
        acl = json.loads((APP / 'root/usr/share/rpcd/acl.d/fusion-extensions.json').read_text())['luci-app-mu300']
        self.assertEqual(acl['read'], {'ubus': {'fusionextensions': ['status']}})
        self.assertEqual(acl['write']['ubus'], {'fusionextensions': ['check', 'install', 'remove', 'install_upload', 'set_source']})
        # uploads: one fixed file on the Linux partition, nothing else
        self.assertEqual(acl['write']['cgi-io'], ['upload'])
        self.assertEqual(acl['write']['file'], {'/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip': ['write']})
        plugin = PLUGIN.read_text()
        self.assertEqual(re.findall(r'^\t\t(\w+): \{', plugin, re.M),
                         ['status', 'check', 'install', 'remove', 'install_upload', 'set_source'])
        self.assertEqual(re.findall(r'args: \{ (\w+): \'\' \}', plugin), ['id', 'id', 'url'])
        module = MODULE.read_text()
        self.assertNotIn('popen', module)
        self.assertEqual(module.count('system('), 1)
        self.assertIn("'https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json'", module)
        self.assertIn("const UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip';", module)
        # the same defaults and upload path as fusion-update and the view
        updater = UPDATER.read_text()
        self.assertIn('DEFAULT_EXTENSIONS=https://github.com/Snrat/mu300-linux-next/releases/download/extensions/'
                      'fusion-extensions.json', updater)
        for command in ('extensions)', 'extension-install)', 'extension-install-file)', 'extension-remove)'):
            self.assertIn('    ' + command, updater)
        self.assertIn("var UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip';",
                      VIEW.read_text(encoding='utf-8'))

    def test_menu_entry_and_its_translations(self):
        menu = json.loads((APP / 'root/usr/share/luci/menu.d/luci-app-mu300.json').read_text(encoding='utf-8'))
        entry_ = menu['admin/system/fusion-extensions']
        self.assertEqual((entry_['title'], entry_['action']['path']), ('扩展包', 'mu300/extensions'))
        for lang, text in (('en', 'Extensions'), ('tr', 'Eklentiler')):
            self.assertIn(f'msgid "扩展包"\nmsgstr "{text}"', (APP / f'po/{lang}/mu300.po').read_text(encoding='utf-8'))
            data = (APP / f'lmo/mu300.{lang}.lmo').read_bytes()
            index = struct.unpack('>I', data[-4:])[0]
            texts = {data[o:o + n].decode() for _, _, o, n in
                     (struct.unpack('>IIII', data[at:at + 16]) for at in range(index, len(data) - 4, 16))}
            self.assertIn(text, texts)

    def test_view_checks_on_open_polls_only_while_running_and_translates(self):
        source = VIEW.read_text(encoding='utf-8')
        self.assertNotIn('setInterval', source)
        self.assertEqual(set(re.findall(r"object: '([\w-]+)'", source)), {'fusionextensions'})
        self.assertIn('self.start(callCheck, true)', source)
        self.assertIn('if (s.running) self.timer = setTimeout', source)
        # one confirmation each: install or update, remove, an uploaded package
        self.assertEqual(source.count('M.confirmBox('), 3)
        for text in re.findall(r"el\('\w+', '([^']+)'", source) + re.findall(r"t\('([^']+)'\)", source):
            if re.search(r'[一-鿿]', text):
                self.assertIn(f"'{text}':", source, 'untranslated: ' + text)
        for text in re.findall(r"'([^']*[一-鿿][^']*)'", source.split('var STAGES')[1]):
            self.assertIn(f"'{text}':", source, 'untranslated: ' + text)


if __name__ == '__main__':
    unittest.main()
