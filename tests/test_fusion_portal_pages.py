"""The back-office of the sign-in extension: what the package may use, what it may call, and its texts.

The package has to run on fusion-1.3.5, so it may use of the system's helpers only what that release has. Its pages show
names, host names and titles that strangers choose, so HTML from strings is not used at all. The modules themselves run in
fusion_portal_pages.js (Node, small DOM, mock bus); tests/fusion_portal_browser.py looks at every tab in a real browser.
"""
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import unittest

from helpers import TOP

PACKAGE = TOP / 'openwrt/luci-app-fusion-portal'
APP = PACKAGE / 'htdocs/luci-static/resources'
ACL = PACKAGE / 'root/usr/share/rpcd/acl.d/luci-app-fusion-portal.json'
MENU = PACKAGE / 'root/usr/share/luci/menu.d/luci-app-fusion-portal.json'
DAEMON = PACKAGE / 'root/usr/libexec/fusion-portald'
READ = {'status', 'sessions', 'accounts', 'log', 'ports'}
WRITE = {'disconnect', 'extend', 'block', 'account_set', 'account_delete', 'account_password', 'accounts_create', 'reset_use', 'revoke_tokens', 'clear_log'}
# the sign-in page's and the init script's methods: LuCI has no business with them
NOT_FOR_LUCI = {'client', 'login', 'resume', 'guest', 'manage', 'logout', 'save', 'reload', 'clock'}
# in the 1.3.5 images: LuCI's own modules, and these members of the shared helper
LUCI = {'baseclass', 'fs', 'rpc', 'view'}
RELEASED = {'mu300.common': {'injectCss', 'localizeMenu', 'busy', 'toast', 'fmtTrafficBytes'}, 'mu300.refresh': {'poll'}}


def sources():
    return {p.relative_to(APP).as_posix(): p.read_text(encoding='utf-8') for p in sorted(APP.rglob('*.js'))}


def code(text):
    """without comments, so that a comment may name what the code must not use"""
    return re.sub(r'/\*[\s\S]*?\*/|(^|[\s;{}(,])//[^\n]*', r'\1', text)


class Pages(unittest.TestCase):
    def test_only_modules_and_helpers_of_the_released_system(self):
        for name, text in sources().items():
            names = {}
            for module, alias in re.findall(r"^'require ([\w.-]+)(?: as (\w+))?';$", text, re.M):
                names[alias or module.split('.')[-1]] = module
                if module.startswith('fusion-portal.'):
                    self.assertTrue((APP / (module.replace('.', '/') + '.js')).is_file(), (name, module))
                elif module not in RELEASED:
                    self.assertIn(module, LUCI, name)
            for alias, module in names.items():
                if module in RELEASED:
                    used = set(re.findall(rf'(?<![\w.]){alias}\.(\w+)', code(text)))
                    self.assertTrue(used and used <= RELEASED[module], (name, module, used))
        shared = {m: (TOP / f'openwrt/luci-app-mu300/htdocs/luci-static/resources/{m.replace(".", "/")}.js').read_text(encoding='utf-8') for m in RELEASED}
        for module, members in RELEASED.items():
            for member in members:
                self.assertRegex(shared[module], rf'\b{member}: {member}\b', (module, member))

    def test_text_from_outside_is_never_html(self):
        for name, text in sources().items():
            self.assertNotRegex(code(text), r'innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|createContextualFragment|\beval\b|new Function|srcdoc', name)
            # E() and dom.content() take a string as HTML; M.toast(text) and M.confirmBox run it through a dictionary
            self.assertNotRegex(code(text), r'\bE\(|dom\.content|M\.(?:confirmBox|alertBox|choiceBox|notify|translate|localize)\b', name)
        self.assertEqual(len(re.findall(r'M\.toast\(', ''.join(sources().values()))), 2)   # the wrapper and its comment
        self.assertIn("M.toast('',", sources()['fusion-portal/common.js'])

    def test_settings_are_stored_one_file_at_a_time(self):
        api = code(sources()['fusion-portal/api.js'])
        self.assertNotRegex(''.join(map(code, sources().values())), r"uci\.(?:apply|save|load)\(|uci\('(?:apply|confirm)'|changes\.apply")
        # each get names a section or a type: the whole file has the password hashes
        self.assertEqual(re.findall(r'calls\.uciGet\(([^)]*)\)', api), ["CONFIG, 'main'", "CONFIG, undefined, 'trusted'"])

    def test_permissions_are_the_contracts_and_the_daemon_has_them(self):
        acl = json.loads(ACL.read_text(encoding='utf-8'))
        self.assertEqual(list(acl), ['luci-app-fusion-portal'])
        group = acl['luci-app-fusion-portal']
        self.assertEqual(set(group['read']['ubus']['fusion.portal']), READ)
        self.assertEqual(set(group['write']['ubus']['fusion.portal']), WRITE)
        self.assertEqual(set(group['read']['ubus']['uci']), {'get', 'changes'})
        self.assertEqual(set(group['write']['ubus']['uci']), {'set', 'add', 'delete', 'commit', 'revert'})
        for side in ('read', 'write'):
            self.assertEqual(set(group[side]['uci']), {'fusion_portal', 'wireless'})
        self.assertEqual(group['read']['file'], {'/usr/libexec/luci-peeraddr': ['exec']})
        self.assertNotIn('file', group['write'])
        called = set(re.findall(r"portal\('(\w+)'", sources()['fusion-portal/api.js']))
        self.assertEqual(called, READ | WRITE)
        if DAEMON.is_file():
            methods = set(re.findall(r'^\t(\w+): \{ args: ', DAEMON.read_text(encoding='utf-8'), re.M))
            self.assertEqual(methods, READ | WRITE | NOT_FOR_LUCI)

    def test_every_code_of_the_daemon_has_a_text(self):
        if not DAEMON.is_file():
            self.skipTest('no daemon in this tree')
        daemon, pages = DAEMON.read_text(encoding='utf-8'), sources()
        texts, overview = pages['fusion-portal/i18n.js'], pages['fusion-portal/overview.js']
        warnings = set(re.findall(r"warn_if\([^;]*?, '(\w+)'\);", daemon))
        self.assertGreater(len(warnings), 8)
        for warning in warnings:
            self.assertIn(f'warn_{warning}: ', texts)
            self.assertRegex(overview, rf"\b{warning}: \['(?:bad|warn|info)'")
        reasons = {('end', x) for x in re.findall(r"\b(?:finish|end_one)\([^;]*?, '(\w+)'\)", daemon)}
        reasons |= {(event, x) for event, first in re.findall(r"note\('(\w+)', ([^,]*),", daemon) for x in re.findall(r"'(\w+)'", first)}
        # a sign-in that begin() refuses is logged with its error
        begin = daemon[daemon.index('function begin('):]
        reasons |= {('refused', x) for x in re.findall(r"error: '(\w+)'", begin[:begin.index('\n}')])}
        self.assertGreater(len(reasons), 25)
        for event, reason in reasons:
            self.assertIn(f'ev_{event}_{reason}: ', texts)
        # what an administrator's call can be refused with; the others belong to the sign-in page
        for error in ('device', 'name', 'exists', 'value', 'store', 'internal'):
            self.assertIn(f"error: '{error}'", daemon)
            self.assertRegex(texts, rf"\n\t{error}: \['")

    def test_menu_entry_and_its_translations(self):
        menu = json.loads(MENU.read_text(encoding='utf-8'))
        self.assertEqual(list(menu), ['admin/network/fusion-portal'])
        entry = menu['admin/network/fusion-portal']
        self.assertEqual(entry['depends'], {'acl': ['luci-app-fusion-portal']})
        self.assertTrue((APP / 'view' / (entry['action']['path'] + '.js')).is_file())
        for lang in ('en', 'tr'):
            pairs = dict(re.findall(r'^msgid "(.+)"\nmsgstr "(.+)"$', (PACKAGE / f'po/{lang}/fusion-portal.po').read_text(encoding='utf-8'), re.M))
            self.assertEqual(set(pairs), {entry['title']})
            data = (PACKAGE / f'lmo/fusion-portal.{lang}.lmo').read_bytes()
            index = struct.unpack('>I', data[-4:])[0]
            found = [struct.unpack('>IIII', data[at:at + 16]) for at in range(index, len(data) - 4, 16)]
            self.assertEqual([data[o:o + n].decode() for _, _, o, n in found], [pairs[entry['title']]])
            # the heading of the page and the menu say the same
            self.assertIn("'" + pairs[entry['title']] + "'", re.search(r'\tportal: \[.*?\]', sources()['fusion-portal/i18n.js'])[0])

    def test_preview_has_the_words_of_the_sign_in_page(self):
        page = PACKAGE / 'root/usr/share/ucode/fusion-portal/texts.uc'
        if not page.is_file():
            self.skipTest('no sign-in page in this tree')
        words, texts = page.read_text(encoding='utf-8'), sources()['fusion-portal/i18n.js']
        for column, lang in enumerate(('zh', 'en', 'tr')):
            block = words[words.index(f'\n\t{lang}: {{'):]
            for ours, theirs in {'pv_title': 'title', 'pv_user': 'user', 'pv_nobody': 'nobody', 'pv_password': 'password', 'pv_sign_in': 'sign_in', 'pv_guest': 'guest', 'pv_manage': 'manage', 'pv_account': 'account',
                                 'pv_name_password': 'name_password', 'pv_full_speed': 'full_speed', 'pv_no_password': 'no_password', 'pv_both': 'both'}.items():
                row = re.search(rf"\b{ours}: \['([^']*)', '([^']*)', '([^']*)'\]", texts)
                self.assertEqual(row[column + 1].replace('{what}', '%s'), re.search(rf"\b{theirs}: '([^']*)'", block)[1], (lang, ours))
            # the button the other texts send people to
            manage = re.search(r"\bpv_manage: \['([^']*)', '([^']*)', '([^']*)'\]", texts)[column + 1]
            self.assertGreaterEqual(texts.count('“' + manage + '”'), 5, lang)

    def test_texts_name_no_other_kind_of_extension(self):
        words = r'(?i)proxy|vpn|代理|翻墙|passwall|openclash|nikki|homeproxy|vekil'
        for path in [*APP.rglob('*.js'), *(PACKAGE / 'po').rglob('*.po'), MENU, ACL]:
            self.assertNotRegex(path.read_text(encoding='utf-8'), words, path.name)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to run the pages')
    def test_pages_on_a_mock_bus(self):
        p = subprocess.run(['node', str(TOP / 'tests/fusion_portal_pages.js')], capture_output=True, text=True, encoding='utf-8', timeout=120)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, 'ok'), p.stderr)


if __name__ == '__main__':
    unittest.main()
