"""The device's Extensions page: its ucode backend on a fixture root, its RPC surface and its view.

The catalog is checked when the page is opened or asked; the page polls only while an operation runs. Commands are
fixed fusion-update commands with an id checked against what is installed, offered or in the checked upload (a
package or an extension bundle); a switch within a group adds --switch only when the page confirmed it.
"""
import json
from pathlib import Path
import re
import shutil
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
                                               'signer': 'mu300-fusion', 'kept': True, 'offered': True, 'update': '1.0-2',
                                               'needs_system': None}])
        self.assertEqual(first['system'], {'installed': None, 'newer': None})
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
        self.assertEqual((first['uploaded'], first['upload'], first['switch_failed']), (False, None, False))

    def test_a_newer_system_is_named_and_what_needs_it_is_not_started(self):
        out, system = self.out['system'], 'fusion-1.3.4'
        self.assertEqual(out['unchecked'], [{'installed': system, 'newer': None}, '1.0-2', None, None, None])
        self.assertEqual(out['needed'], [{'installed': system, 'newer': 'fusion-1.4.0'}, '1.0-2', 'fusion-1.4.0', 'fusion-1.4.0', None])
        self.assertEqual(out['refused'], [{'ok': False, 'error': 'needs_system'}] * 2 + [0])
        # records about another system than the one that runs do not count (fusion-update looks again, mu300-ext checks)
        self.assertEqual(out['other'], [{'installed': system, 'newer': None}, '1.0-2', None, None, None])
        self.assertEqual(out['allowed'], [{'ok': True}, 1])
        nothing = [{'installed': None, 'newer': None}, '1.0-2', None, None, None]
        self.assertEqual((out['unknown'], out['unknown_both']), (nothing, nothing))

    def test_fixed_commands_with_checked_ids_only(self):
        self.assertEqual(self.out['check'], {'ok': True})
        self.assertEqual(self.out['install'], [{'ok': True}, {'ok': True}, {'ok': False, 'error': 'not_offered'},
                                               {'ok': False, 'error': 'invalid_id'}, {'ok': False, 'error': 'invalid_id'},
                                               {'ok': True}, {'ok': True}])
        self.assertEqual(self.out['remove'], [{'ok': True}, {'ok': False, 'error': 'not_installed'},
                                              {'ok': False, 'error': 'invalid_id'}])
        self.assertEqual(self.out['upload_missing'], [{'ok': False, 'error': 'no_upload'}] * 2)
        self.assertEqual(self.out['not_inspected'], {'ok': False, 'error': 'not_inspected'})
        self.assertEqual(self.out['inspect'], {'ok': True})
        self.assertEqual(self.out['upload'], [{'ok': True}, {'ok': True}, {'ok': False, 'error': 'not_offered'},
                                              {'ok': False, 'error': 'invalid_id'}, {'ok': False, 'error': 'invalid_id'},
                                              {'ok': False, 'error': 'needs_system'}])
        bin_, upload = '/opt/mu300/bin/fusion-update', '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip'
        # --switch only when the page passes exactly true
        self.assertEqual(self.out['started'], [
            [bin_, 'extensions'], [bin_, 'extension-install', 'beta'], [bin_, 'extension-install', 'alpha'],
            [bin_, 'extension-install', 'beta', '--switch'], [bin_, 'extension-install', 'beta'],
            [bin_, 'extension-remove', 'alpha'], [bin_, 'extension-inspect-file', upload],
            [bin_, 'extension-install-file', upload, 'beta', '--switch'], [bin_, 'extension-install-file', upload, 'alpha']])

    def test_an_uploaded_file_is_offered_only_as_checked(self):
        self.assertEqual((self.out['uploaded']['uploaded'], self.out['uploaded']['upload']), (True, None))
        upload = self.out['inspected']['upload']
        self.assertEqual({k: upload[k] for k in ('kind', 'published', 'signer', 'other')},
                         {'kind': 'bundle', 'published': '2026-12-10', 'signer': 'mu300-fusion', 'other': 1})
        self.assertEqual([(e['id'], e['present'], e['conflict']) for e in upload['extensions']],
                         [('alpha', True, None), ('beta', False, {'id': 'alpha', 'name': 'Alpha', 'version': '1.0-1'}),
                          ('gamma', False, None)])
        self.assertEqual([e['needs_system'] for e in upload['extensions']], [None, None, 'fusion-1.4.0'])
        # nor is one that was checked on another system (it outlives an update or a rollback): the page offers to check it
        self.assertEqual(self.out['other_system'], [True, None] + [{'ok': False, 'error': 'not_inspected'}] * 2)
        # a file uploaded after the check is not what was checked
        self.assertEqual(self.out['stale'], [None, {'ok': False, 'error': 'not_inspected'}])
        self.assertTrue(self.out['switch_failed'])

    def test_running_operations_refuse_commands_and_show_progress(self):
        running = self.out['running']
        self.assertTrue(running['running'])
        self.assertEqual(running['progress'], {'done': 400, 'total': 1000})
        self.assertEqual(self.out['busy'], [{'ok': False, 'error': 'busy'}] * 5)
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


@unittest.skipUnless(shutil.which('node'), 'Node.js required')
class Views(unittest.TestCase):
    """Both pages in a small DOM (extension_pages.js): update the system first, then the extensions."""

    @classmethod
    def setUpClass(cls):
        p = subprocess.run(['node', str(TOP / 'tests/extension_pages.js'), str(VIEW), str(VIEW.parent / 'update.js')],
                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        if p.returncode:
            raise AssertionError(p.stderr)
        cls.out = json.loads(p.stdout)

    def test_the_extensions_page_suggests_the_newer_system_first(self):
        for name in ('current', 'old_backend'):
            page = self.out[name]
            self.assertEqual((page['notice'], page['links'], page['needs']), ('', [], []), name)
            self.assertNotIn('升级系统', page['boxes'][0][1])
        page = self.out['newer']
        text = '系统有新版本 fusion-1.4.0，建议先升级系统，再更新扩展。'
        self.assertEqual(page['notice'], text + ' 去升级系统')
        self.assertEqual(page['links'], [['去升级系统', '/cgi-bin/luci/admin/system/fusion-update']])
        # a suggestion: the buttons still work, and only the update's confirmation repeats it
        self.assertEqual(page['installed'], [['更新', False], ['卸载', False]])
        self.assertTrue(page['boxes'][0][1].endswith(' ' + text))
        self.assertEqual([box[0] for box in page['boxes']], ['更新 Alpha 2.0-1？', '切换到 Beta 2.0-1？', '安装 Delta 2.0-1？'])
        for box in page['boxes'][1:]:
            self.assertNotIn(text, box[1])
        self.assertIn('System fusion-1.4.0 is out; update the system first', self.out['newer_en']['notice'])

    def test_what_needs_a_newer_system_cannot_be_started(self):
        page = self.out['needs']
        self.assertEqual((page['installed'], page['offered'], page['upload']),
                         ([['更新', True], ['卸载', False]], [['安装', True]], [['安装', True]]))
        self.assertEqual(page['needs'], ['需要系统 fusion-1.4.0 或更新的版本，请先升级系统'] * 3)
        self.assertEqual((page['boxes'], page['calls']), ([], []))

    def test_the_system_page_names_extension_updates_once_the_system_is_current(self):
        link = [['去更新扩展', '/cgi-bin/luci/admin/system/fusion-extensions']]
        for name in ('after_update', 'unchecked'):
            page = self.out[name]
            # Gamma's update needs a newer system than this one, Beta has none
            self.assertEqual((page['before'], page['hidden'], page['text'], page['links'], page['asked']),
                             (True, False, '已装的扩展有新版本：Alpha 1.0-1 → 2.0-1 去更新扩展', link, 1), name)
        self.assertIn('Installed extensions have updates: Alpha 1.0-1 → 2.0-1', self.out['after_update_en']['text'])
        for name in ('system_first', 'running', 'none', 'restart_pending', 'older_catalog'):
            self.assertEqual((self.out[name]['hidden'], self.out[name]['text']), (True, ''), name)
        self.assertEqual(self.out['leaves'], [False, True])
        self.assertIn('Alpha 1.9.2-3 → 1.10.0-1', self.out['by_number']['text'])

    def test_an_automatic_check_follows_the_other_pages(self):
        # the system page is opened from the extensions page's suggestion while that page's check still runs: its own
        # check is refused at first, the buttons stay usable, and it is made once the other one is over
        for page in ('update', 'extensions'):
            self.assertEqual(self.out['follows'][page], {'checks': 3, 'toasts': 0, 'usable': True}, page)


class Surface(unittest.TestCase):
    def test_acl_rpc_and_module(self):
        acl = json.loads((APP / 'root/usr/share/rpcd/acl.d/fusion-extensions.json').read_text())['luci-app-mu300']
        self.assertEqual(acl['read'], {'ubus': {'fusionextensions': ['status']}})
        self.assertEqual(acl['write']['ubus'], {'fusionextensions': ['check', 'install', 'remove', 'inspect_upload',
                                                                     'install_upload', 'set_source']})
        # uploads: one fixed file on the Linux partition, nothing else
        self.assertEqual(acl['write']['cgi-io'], ['upload'])
        self.assertEqual(acl['write']['file'], {'/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip': ['write']})
        plugin = PLUGIN.read_text()
        self.assertEqual(re.findall(r'^\t\t(\w+): \{', plugin, re.M),
                         ['status', 'check', 'install', 'remove', 'inspect_upload', 'install_upload', 'set_source'])
        self.assertEqual(re.findall(r'args: \{ ([^}]*) \}', plugin),
                         ["id: '', confirm_switch: false", "id: ''", "id: '', confirm_switch: false", "url: ''"])
        module = MODULE.read_text(encoding='utf-8')
        self.assertNotIn('popen', module)
        self.assertEqual(len(re.findall(r'(?<!\w)system\(', module)), 1)
        self.assertIn("'https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json'", module)
        self.assertIn("const UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip';", module)
        # the same defaults and upload path as fusion-update and the view
        updater = UPDATER.read_text(encoding='utf-8')
        self.assertIn('DEFAULT_EXTENSIONS=https://github.com/Snrat/mu300-linux-next/releases/download/extensions/'
                      'fusion-extensions.json', updater)
        for command in ('extensions)', 'extension-install)', 'extension-inspect-file)', 'extension-install-file)',
                        'extension-remove)'):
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
        # one confirmation for every way to install (install, update, switch; catalog or upload), one to remove
        self.assertEqual(source.count('M.confirmBox('), 2)
        # an upload is checked first and installed by the id the page offers; a switch says --switch is meant
        self.assertIn("request.onload", source)
        self.assertIn('self.start(callInspectUpload)', source.split('request.onload')[1].split('request.onerror')[0])
        self.assertIn("self.start(upload ? callInstallUpload : callInstall, false, [entry.id, mode === 'switch'])", source)
        self.assertEqual(set(re.findall(r"params: \[([^\]]*)\]", source)),
                         {"'id', 'confirm_switch'", "'id'", "'url'"})
        # the switch's confirmation names the extension whose configuration is deleted, in all three languages
        switch = [k for k in re.findall(r"'(将卸载 \{from\}[^']*)'", source)]
        self.assertEqual(len(set(switch)), 2)
        for text in set(switch):
            entry = source.split("'" + text + "':")[1].split(']')[0]
            self.assertEqual(entry.count('{from}'), 4, entry)
            self.assertIn('/etc/mu300/orphaned-config', entry)
        for text in re.findall(r"el\('\w+', '([^']+)'", source) + re.findall(r"t\('([^']+)'\)", source):
            if re.search(r'[一-鿿]', text):
                self.assertIn(f"'{text}':", source, 'untranslated: ' + text)
        for text in re.findall(r"'([^']*[一-鿿][^']*)'", source.split('var STAGES')[1]):
            self.assertIn(f"'{text}':", source, 'untranslated: ' + text)

    def test_view_drops_the_cached_menu_when_the_installed_extensions_change(self):
        # LuCI keeps the menu in the browser session: an installed extension's pages stayed out of the navigation
        # until the next login (Nikki on the U30 Air). The page drops that copy as LuCI's package manager does.
        source = VIEW.read_text(encoding='utf-8')
        self.assertIn("'require ui';", source)
        self.assertIn('if (ui.menu && ui.menu.flushCache) ui.menu.flushCache();', source)
        render = source.split('render: function(state) {')[1].split('\n\t},')[0]
        self.assertIn('freshMenu();', render)
        paint = source.split('paint: function(s) {')[1].split('\n\t},')[0]
        # a change of the installed extensions (by id and version) drops it again and says so; a state without the
        # list (a failed status call) is no change
        self.assertIn('var key = Array.isArray(s.installed) ? installedKey(s) : null;', paint)
        self.assertIn('if (key != null && self.installedKey != null && key !== self.installedKey) '
                      '{ freshMenu(); self.menuChanged = true; }', paint)
        self.assertIn("if (self.menuChanged) self.notice.append(el('div', '扩展的菜单入口已更新，打开其他页面后显示'", paint)
        self.assertIn("return r.id + ' ' + r.version;", source)


if __name__ == '__main__':
    unittest.main()
