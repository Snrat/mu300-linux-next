"""Every tab of the sign-in back-office in a real browser, on a mock bus (tests/fixtures/fusion_portal_mock.js).

  python tests/fusion_portal_browser.py [--shots DIR] [--www DIR] [--only TEXT] [--serve]

Checks layout, texts, dialogs, dangerous names and what is sent to the bus, at desktop and phone width, light and dark, in both
themes. --shots saves pictures to look at. --www is the /www of a built system: its real Aurora and Bootstrap style sheets
are used then instead of the theme's colours alone. --serve keeps a page open at http://127.0.0.1:8098/ for a look by hand
(?scenario=many&lang=tr&theme=bootstrap&dark=1#accounts)."""
import argparse
import http.server
import json
from pathlib import Path
import re
import sys
import urllib.parse

TOP = Path(__file__).resolve().parents[1]
APP = TOP / 'openwrt/luci-app-fusion-portal/htdocs/luci-static/resources'
SHARED = TOP / 'openwrt/luci-app-mu300/htdocs/luci-static/resources'
CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
TABS = ('overview', 'devices', 'accounts', 'guests', 'log', 'page', 'settings')
MODULES = {'view.fusion-portal.main': APP / 'view/fusion-portal/main.js', 'mu300.common': SHARED / 'mu300/common.js', 'mu300.refresh': SHARED / 'mu300/refresh.js',
           **{'fusion-portal.' + p.stem: p for p in (APP / 'fusion-portal').glob('*.js')}}
# what LuCI's loader does with the 'require' lines, and the few LuCI parts the pages use
LOADER = r'''
const query = new URLSearchParams(location.search), loaded = {};
window.L = {env: {lang: query.get('lang') || 'zh-cn', cgi_base: '/cgi-bin', sessionid: 'x'}, url: (...parts) => '/cgi-bin/luci/' + parts.join('/'), require: () => Promise.resolve({})};
window._ = text => text;
window.mock = FusionPortalMock.create(query.get('scenario') || 'default');
const base = {extend: members => members}, builtin = {baseclass: base, view: base,
  fs: {exec_direct: () => Promise.resolve({remote_addr: '192.168.77.160'})},
  rpc: {declare: spec => (...args) => new Promise((resolve, reject) => setTimeout(() => {
    const named = {};
    (spec.params || []).forEach((name, i) => { named[name] = args[i]; });
    if (!['fusion.portal', 'uci'].includes(spec.object)) return resolve({});
    try {
      let reply = mock.call(spec.object, spec.method, named);
      for (const key in spec.expect || {}) if (key) reply = reply[key];
      resolve(reply);
    } catch (error) { reject(error.code === 'missing' ? new Error('RPC call to ' + spec.object + '/' + spec.method + ' failed with error -32000: Object not found') : error); }
  }, 5))}};
function load(name) {
  if (builtin[name]) return builtin[name];
  if (loaded[name]) return loaded[name];
  if (!(name in SOURCES)) throw new Error('not in the package or the released system: ' + name);
  const names = [], values = [];
  for (const m of SOURCES[name].matchAll(/^'require ([\w.-]+)(?: as (\w+))?';$/mg)) { names.push(m[2] || m[1].split('.').pop()); values.push(load(m[1])); }
  return loaded[name] = new Function(...names, SOURCES[name])(...values);
}
window.start = async () => {
  const view = load('view.fusion-portal.main');
  document.getElementById('view').replaceChildren(await view.render(await view.load()));
  window.viewed = view;
};
start().catch(error => { document.getElementById('view').textContent = 'FAILED ' + error.stack; });
'''
TOKENS = {
    'aurora': (dict(surface='#fff', text='#1f2329', hairline='#dfe3e8', brand='#0d9488', **{'surface-sunken': '#f3f5f7', 'text-muted': '#66707b', 'success': '#1d9a58', 'warning': '#b76d00', 'danger': '#d64545', 'on-brand': '#fff'}),
               dict(surface='#1f242b', text='#e6e9ec', hairline='#363d47', brand='#2dd4bf', **{'surface-sunken': '#171b20', 'text-muted': '#98a2ad', 'success': '#4ade80', 'warning': '#fbbf24', 'danger': '#f87171', 'on-brand': '#06201d'})),
    'bootstrap': ({'background-color-high': '#fff', 'background-color-medium': '#eee', 'background-color-low': '#f5f5f5', 'text-color-high': '#404040', 'text-color-medium': '#808080', 'text-color-low': '#bfbfbf', 'border-color-low': '#eee',
                   'primary-color-high': '#0069d6', 'success-color-high': '#52a352', 'warn-color-high': '#ee9a13', 'error-color-high': '#ca3c3c', 'on-primary-color': '#fff'},
                  {'background-color-high': '#222', 'background-color-medium': '#444', 'background-color-low': '#333', 'text-color-high': '#ccc', 'text-color-medium': '#a0a0a0', 'text-color-low': '#666', 'border-color-low': '#444',
                   'primary-color-high': '#2f8fff', 'success-color-high': '#52a352', 'warn-color-high': '#ee9a13', 'error-color-high': '#e05c5c', 'on-primary-color': '#fff'})}


def document(query, www):
    args = dict(urllib.parse.parse_qsl(query))
    theme, dark = args.get('theme', 'aurora'), args.get('dark') == '1'
    if www:
        link = '/luci-static/' + ('aurora/main.css' if theme == 'aurora' else 'bootstrap/cascade.css')
        style = f'<link rel="stylesheet" href="{link}">'
        if theme == 'bootstrap':
            style += '<link rel="stylesheet" media="only screen and (max-device-width: 854px)" href="/luci-static/bootstrap/mobile.css">'
    else:
        colours = TOKENS[theme][dark]
        page = colours.get('surface-sunken') or colours['background-color-low']
        style = '<style>:root{' + ''.join(f'--{k}:{v};' for k, v in colours.items()) + f'}}body{{margin:0;background:{page};font:14px/1.5 sans-serif}}#maincontent{{max-width:1180px;margin:0 auto;padding:16px}}</style>'
    sources = json.dumps({name: path.read_text(encoding='utf-8') for name, path in MODULES.items()}).replace('</', '<\\/')
    mock = (TOP / 'tests/fixtures/fusion_portal_mock.js').read_text(encoding='utf-8').replace('</', '<\\/')
    return (f'<!DOCTYPE html><html lang="{args.get("lang", "zh-cn")}" data-darkmode="{str(dark).lower()}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'{style}</head><body><div id="maincontent" class="container"><div id="view"></div></div><script>{mock}</script><script>const SOURCES={sources};{LOADER}</script></body></html>')


def respond(path, www):
    """(type, body) of a request, or None; the page itself and, with --www, the style sheets of the built system."""
    parts = urllib.parse.urlsplit(path)
    if parts.path == '/':
        return 'text/html; charset=utf-8', document(parts.query, www).encode()
    file = www and (www / parts.path.lstrip('/')).resolve()
    if file and file.is_file() and www.resolve() in file.parents:
        return {'.css': 'text/css', '.svg': 'image/svg+xml'}.get(file.suffix, 'application/octet-stream'), file.read_bytes()
    return None


def serve(www):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            answer = respond(self.path, www)
            self.send_response(200 if answer else 404)
            if answer:
                self.send_header('Content-Type', answer[0])
            self.end_headers()
            self.wfile.write(answer[1] if answer else b'')

        def log_message(self, *_):
            pass
    print('http://127.0.0.1:8098/?scenario=default&lang=zh-cn&theme=aurora&dark=0#overview')
    http.server.ThreadingHTTPServer(('127.0.0.1', 8098), Handler).serve_forever()


class Page:
    """One browser page on one scenario; every failure of the page's own code fails the test."""
    def __init__(self, browser, www, scenario='default', lang='zh-cn', theme='aurora', dark=False, width=1280, height=900, tab='overview'):
        self.context = browser.new_context(viewport={'width': width, 'height': height}, color_scheme='dark' if dark else 'light', locale='en-GB', accept_downloads=True)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))
        self.page.route('http://portal.test/**', lambda route: self.answer(route, www))
        self.page.goto(f'http://portal.test/?scenario={scenario}&lang={lang}&theme={theme}&dark={int(dark)}#{tab}')
        self.page.wait_for_selector(f'#fp-panel-{tab}:not([hidden])')
        self.page.wait_for_timeout(120)

    @staticmethod
    def answer(route, www):
        url = urllib.parse.urlsplit(route.request.url)
        answer = respond(url.path + ('?' + url.query if url.query else ''), www)
        route.fulfill(status=200 if answer else 404, content_type=answer[0] if answer else 'text/plain', body=answer[1] if answer else b'')

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        if kind is None:
            assert not self.errors, self.errors
            assert self.page.evaluate('window.pwned') is None, 'text from outside ran as script'
        self.context.close()

    def shot(self, path):
        self.page.screenshot(path=str(path), full_page=True, animations='disabled')

    def calls(self, method=None):
        got = self.page.evaluate('mock.calls')
        return [c for c in got if c[1] == method] if method else got

    def tab(self, name):
        self.page.click(f'#fp-tab-{name}')
        self.page.wait_for_selector(f'#fp-panel-{name}:not([hidden])')
        self.page.wait_for_timeout(80)

    def dialog(self):
        return self.page.locator('.fp-dialog')

    def layout(self):
        """What sticks out sideways, and controls too small to hit on a phone."""
        return self.page.evaluate('''() => {
          const wide = [], width = document.documentElement.clientWidth;
          if (document.documentElement.scrollWidth > width) wide.push('page ' + document.documentElement.scrollWidth + ' > ' + width);
          for (const n of document.querySelectorAll('.fp *')) {
            const r = n.getBoundingClientRect();
            if (!r.width || !r.height || n.closest('.fp-tabs,.fp-scroll,.fp-toggle') || n.ownerSVGElement) continue;
            if (r.right > width + 1 || r.left < -1) wide.push(n.tagName + '.' + n.className + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
            if (/^(BUTTON|SELECT|INPUT)$/.test(n.tagName) && r.height < 28) wide.push('low ' + n.tagName + ' ' + n.textContent + ' ' + r.height);
          }
          return wide.slice(0, 8);
        }''')


def views(browser, www, shots, only):
    """Every tab, in every theme, width and language: nothing sticks out, nothing is untranslated."""
    count = 0
    for theme in ('aurora', 'bootstrap'):
        for dark in (False, True):
            for width in (1280, 390, 320):
                for lang in (('zh-cn', 'en', 'tr') if width != 1280 or not dark else ('zh-cn',)):
                    name = f'{theme}-{"dark" if dark else "light"}-{width}-{lang}'
                    if only and only not in name:
                        continue
                    with Page(browser, www, lang=lang, theme=theme, dark=dark, width=width) as p:
                        for tab in TABS:
                            p.tab(tab)
                            assert not p.layout(), (name, tab, p.layout())
                            text = p.page.inner_text('#fp-panel-' + tab)
                            assert not re.search(r'\b(undefined|NaN|null)\b|\{\w+\}|\[object', text), (name, tab, text)
                            keys = re.findall(r'\b(?:warn|ev|port|kind|tab|go|unit|log|lane)_\w+', text)
                            assert not keys, (name, tab, keys)
                            if lang != 'zh-cn':
                                # Chinese may only be what people entered themselves
                                chinese = [x for x in re.findall(r'[\u4e00-\u9fff]+', text) if x not in ('前台小王', '简体中文')]
                                assert not chinese, (name, tab, chinese)
                            if shots:
                                p.shot(shots / f'{name}-{tab}.png')
                            count += 1
    return count


def hostile(browser, www, shots):
    """Names, host names, titles, notices, addresses and log entries with HTML in them stay text, in lists and in dialogs."""
    with Page(browser, www, 'hostile', lang='en') as p:
        for tab in TABS:
            p.tab(tab)
            assert p.page.locator('.fp img, .fp script, .fp b:text-is("bold")').count() == 0, tab
            if tab in ('overview', 'devices', 'accounts', 'log', 'settings', 'page'):
                assert '<img src=x' in p.page.inner_html('#fp-panel-' + tab).replace('&lt;', '<') or 'value' in tab, tab
        p.tab('page')
        assert p.page.input_value('#fp-panel-page input[type=text]').startswith('<img')
        assert '<script>' in p.page.inner_text('.fp-preview')
        p.tab('devices')
        for label in ('Disconnect', 'Block', 'Extend', 'Exempt'):
            p.page.locator('#fp-panel-devices button', has_text=label).first.click()
            assert p.dialog().locator('img, script').count() == 0 and '<' in p.dialog().inner_text(), label
            p.page.keyboard.press('Escape')
        p.tab('accounts')
        p.page.locator('#fp-panel-accounts button', has_text='Delete').first.click()
        assert '<img' in p.dialog().inner_text()
        if shots:
            p.shot(shots / 'hostile-delete.png')


def switching(browser, www, shots):
    # off -> on over the hotspot: the page says goodbye and how to come back, and stops asking
    with Page(browser, www, 'off', lang='en') as p:
        assert not p.page.is_checked('#fp-panel-overview [role=switch]')
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        p.dialog().wait_for()
        text = p.dialog().inner_text()
        assert 'over the hotspot' in text and 'Keep hotspot devices apart' in text and 'Exempt this device' in text
        assert not p.page.is_checked('#fp-panel-overview [role=switch]'), 'the switch shows what is stored'
        boxes = p.dialog().locator('input[type=checkbox]')
        assert [boxes.nth(i).is_checked() for i in range(boxes.count())] == [False, True]
        if shots:
            p.shot(shots / 'turn-on.png')
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('text=Open the sign-in page')
        assert [c[2] for c in p.calls('commit')] == [{'config': 'fusion_portal'}, {'config': 'wireless'}]
        assert p.calls('set')[0][2]['values'] == {'enabled': '1'} and p.calls('set')[1][2] == {'config': 'wireless', 'section': 'default_radio0', 'values': {'isolate': '1'}}
        before = len(p.calls())
        p.page.wait_for_timeout(5600)
        assert len(p.calls()) == before, 'a page behind the gate keeps asking'
        if shots:
            p.shot(shots / 'turned-on.png')
    # with the default password and nothing else to come back with, the exemption is offered ticked, and it is red without it
    with Page(browser, www, 'lockout', lang='en') as p:
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        text = p.dialog().inner_text()
        assert 'exempt this device, or change the password first' in text and 'not encrypted' in text
        notice = p.dialog().locator('.fp-notice', has_text='exempt this device')
        assert 'warn' in notice.get_attribute('class')
        p.dialog().locator('.fp-toggle').first.click()
        assert 'bad' in notice.get_attribute('class')
        p.dialog().locator('.fp-toggle').first.click()
        assert p.dialog().locator('input[type=checkbox]').first.is_checked()
        if shots:
            p.shot(shots / 'lockout.png')
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        assert p.page.evaluate('mock.trusted').pop()['mac'] == '4e:00:00:00:00:20'
        p.page.wait_for_selector('#fp-panel-overview [role=switch]:checked', state='attached')
        # and off again, after a question
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        p.page.keyboard.press('Escape')
        p.page.wait_for_timeout(50)
        assert p.page.is_checked('#fp-panel-overview [role=switch]') and p.page.evaluate('mock.main.enabled') == '1'
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        p.page.wait_for_selector('#fp-panel-overview [role=switch]:not(:checked)', state='attached')
        assert p.page.evaluate('mock.main.enabled') == '0'
        # the second time this device is exempt already: nothing to warn about, not on the list twice, not sent away
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        assert 'over the hotspot' not in p.dialog().inner_text() and 'Exempt this device' not in p.dialog().inner_text()
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        p.page.wait_for_selector('#fp-panel-overview [role=switch]:checked', state='attached')
        assert len(p.page.evaluate('mock.trusted')) == 2
    # the LAN zone refuses the page's ports: named, and nothing to switch on
    with Page(browser, www, 'closed', lang='en') as p:
        p.page.evaluate("mock.main.enabled = '0'")
        p.page.evaluate('viewed.root.querySelector("#fp-tab-devices").click()')
        p.page.wait_for_timeout(80)
        p.tab('overview')
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        assert '8880, 8881' in p.dialog().inner_text() and p.dialog().locator('button').count() == 1
        p.page.keyboard.press('Enter')
        assert not p.calls('commit')
    # a wired port: the port is offered, not the device; the saved list keeps ports that are not there
    with Page(browser, www, 'wired', lang='en') as p:
        p.page.evaluate("mock.main.enabled = '0'")
        p.tab('devices')
        p.tab('overview')
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        assert 'No sign-in on port eth1' in p.dialog().inner_text() and 'Exempt this device' not in p.dialog().inner_text()
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        assert p.page.evaluate('mock.main.exempt_port') == ['eth9', 'eth1']
    # wireless changes the user left staged elsewhere are not applied along the way
    with Page(browser, www, 'staged', lang='en') as p:
        p.tab('settings')
        p.page.locator('.fp-toggle', has_text='Keep hotspot devices apart').click()
        p.page.click('#fp-panel-settings button[type=submit]')
        p.page.wait_for_selector('.fp-problem:has-text("not applied yet")')
        assert not p.calls('commit') and not p.calls('set')
    # strict verification exempts nobody: a phone that could not come back is told so, and nothing is switched on
    with Page(browser, www, 'locked', lang='en') as p:
        p.page.locator('#fp-panel-overview .fp-toggle').click()
        assert 'could not get back to this page' in p.dialog().inner_text() and p.dialog().locator('input').count() == 0
        if shots:
            p.shot(shots / 'locked.png')
        p.dialog().locator('button[type=submit]').click()
        assert not p.calls('commit')
    # the phone in the administrator's hand: marked, not to be blocked, asked about before it is cut off
    with Page(browser, www, 'own', lang='en', width=360, height=740) as p:
        p.tab('devices')
        mine = p.page.locator('#fp-panel-devices .fp-item', has_text='4e:00:00:00:00:01')
        assert 'This device' in mine.inner_text() and mine.locator('button', has_text='Block').count() == 0
        if shots:
            p.shot(shots / 'own-device.png')
        p.tab('settings')
        p.page.locator('.fp-toggle', has_text='Strict verification').click()
        p.page.locator('#fp-panel-settings button[type=submit]').nth(0).click()
        assert 'has to sign in again after this' in p.dialog().inner_text()
        if shots:
            p.shot(shots / 'own-strict.png')
        p.page.keyboard.press('Escape')
        p.page.wait_for_timeout(50)
        assert not p.calls('commit') and p.page.locator('#fp-panel-settings button[type=submit]').nth(0).is_enabled()
        p.page.locator('#fp-panel-settings button[type=submit]').nth(0).click()
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('text=This device has to sign in again')
    # the half hour of "Manage this device" is over: within one round of questions the page says so
    with Page(browser, www, lang='en', width=360, height=740) as p:
        p.page.evaluate('mock.broken = true')
        p.page.wait_for_selector('text=the 30 minutes may be over', timeout=8000)
        assert p.page.is_checked('#fp-panel-overview [role=switch]') and 'not running' not in p.page.inner_text('.fp')
        assert p.page.get_attribute('a:has-text("Unlock again")', 'href') == 'http://192.168.77.1:8880/manage'
        if shots:
            p.shot(shots / 'unreachable.png')
    with Page(browser, www, 'error', lang='en') as p:
        assert 'the hotspot is open right now' in p.page.inner_text('#fp-panel-overview') and 'Could not process rule' in p.page.inner_text('#fp-panel-overview')
        if shots:
            p.shot(shots / 'error.png')
    with Page(browser, www, 'offline', lang='en') as p:
        assert 'not running' in p.page.inner_text('#fp-panel-overview') and p.page.is_disabled('#fp-panel-overview [role=switch]')
        p.tab('devices')
        assert 'does not answer' in p.page.inner_text('.fp')


def accounts(browser, www, shots):
    with Page(browser, www, lang='en') as p:
        p.tab('accounts')
        panel = p.page.locator('#fp-panel-accounts')
        assert panel.locator('.fp-item').count() == 5
        # a new account: what is wrong is said in the dialog, which stays open
        panel.get_by_role('button', name='Add account').click()
        form = p.dialog()
        if shots:
            p.shot(shots / 'add-account.png')
        form.locator('button[type=submit]').click()
        assert form.locator('.fp-problem').is_visible()
        name, secret = form.locator('input[type=text]').nth(0), form.locator('.fp-secret')
        assert len(secret.input_value()) == 10
        name.fill('anna')
        form.locator('button[type=submit]').click()
        p.page.wait_for_timeout(50)
        assert 'already' in form.locator('.fp-problem').inner_text()
        name.fill('短信 "x" <i>')
        secret.fill('short')
        form.locator('button[type=submit]').click()
        p.page.wait_for_timeout(50)
        assert 'at least 8' in form.locator('.fp-problem').inner_text() and not p.calls('account_set')
        secret.fill('longer-password')
        form.locator('label', has_text='Download speed').locator('xpath=..').locator('input').fill('2,5')
        form.locator('label', has_text='Data allowance').locator('xpath=..').locator('input').fill('10')
        form.locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        assert p.calls('account_set')[0][2] == {'name': '短信 "x" <i>', 'password': 'longer-password', 'enabled': True, 'valid_until': '', 'manage': False, 'create': True, 'time': 43200, 'data': 10000, 'down': 2500, 'up': 0, 'devices': 0}
        # shown as it was typed, not run through the dictionary of the other pages; the list follows the dialog's end
        panel.locator('.fp-item', has_text='短信 "x" <i>').wait_for()
        # edit changes only that account; the switch works on its own field alone
        row = panel.locator('.fp-item', has_text='mehmet')
        row.locator('.fp-toggle').click()
        p.page.wait_for_timeout(80)
        assert p.calls('account_set')[1][2] == {'name': 'mehmet', 'enabled': True}
        panel.locator('.fp-item', has_text='前台小王').get_by_role('button', name='Edit').click()
        assert form.locator('input[type=text]').nth(0).is_disabled() and form.locator('input[type=date]').input_value() == '2027-01-31'
        form.locator('input[type=date]').fill('')
        form.locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        assert p.calls('account_set')[2][2]['valid_until'] == '' and 'password' not in p.calls('account_set')[2][2] and p.calls('account_set')[2][2]['down'] == 20000
        # deleting asks first, with the focus on Cancel
        panel.locator('.fp-item', has_text='besucher').get_by_role('button', name='Delete').click()
        assert p.page.evaluate('document.activeElement.textContent') == 'Cancel'
        p.page.keyboard.press('Enter')
        assert not p.calls('account_delete')
        panel.locator('.fp-item', has_text='besucher').get_by_role('button', name='Reset use').click()
        form.locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        assert p.calls('reset_use')[0][2] == {'name': 'besucher'}
        # several at once: the passwords are shown once and a click beside the dialog does not lose them
        panel.get_by_role('button', name='Create several').click()
        form.locator('input[type=text]').nth(0).fill('0')
        form.locator('button[type=submit]').click()
        assert '1 to 200' in form.locator('.fp-problem').inner_text()
        form.locator('input[type=text]').nth(0).fill('12')
        form.locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog:has-text("only this once")')
        assert form.locator('.fp-secret').count() == 12
        if shots:
            p.shot(shots / 'passwords.png')
        p.page.mouse.click(5, 5)
        p.page.keyboard.press('Escape')
        assert form.is_visible()
        with p.page.expect_download() as got:
            form.get_by_role('button', name='Save as CSV').click()
        text = Path(got.value.path()).read_text(encoding='utf-8-sig')
        assert text.startswith('name,password\n') or text.startswith('name,password\r\n'), text[:30]
        p.page.evaluate('void (window.print = () => { window.printed = [document.body.className, document.querySelector(".fp-print").textContent]; window.dispatchEvent(new Event("afterprint")); })')
        form.get_by_role('button', name='Print').click()
        printed = p.page.evaluate('printed')
        assert 'fp-printing' in printed[0] and 'user-01' in printed[1] and 'http://192.168.77.1:8880/' in printed[1]
        assert p.page.locator('.fp-print').count() == 0
        form.locator('button[type=submit]').click()
        # out and in again: no passwords in the file, and the import says what it would do first
        with p.page.expect_download() as got:
            panel.get_by_role('button', name='Export').click()
        exported = Path(got.value.path()).read_text(encoding='utf-8-sig')
        assert 'password' not in exported and exported.splitlines()[0].startswith('name,enabled,valid_until')
        csv = 'name;data_mb;manage\r\nanna;300;1\r\nneu;5;0\r\n bad\u0001;1;0\r\nneu;1;0\r\nx;-4;0\r\n'
        p.page.set_input_files('#fp-panel-accounts input[type=file]', files=[{'name': 'a.csv', 'mimeType': 'text/csv', 'buffer': csv.encode()}])
        p.page.wait_for_selector('.fp-dialog:has-text("Import accounts")')
        text = form.inner_text()
        assert '1 new, 1 updated' in text and '3 lines have problems' in text and 'may open this device' in text, text
        if shots:
            p.shot(shots / 'import.png')
        sent = len(p.calls('account_set'))
        form.locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog:has-text("only this once")')
        new = p.calls('account_set')[sent:]
        assert new[0][2] == {'name': 'anna', 'data': 300, 'manage': True}, new[0]
        assert new[1][2]['name'] == 'neu' and new[1][2]['create'] is True and len(new[1][2]['password']) == 10 and new[1][2]['time'] == 43200
        form.locator('button[type=submit]').click()


def forms(browser, www, shots):
    # from the computer on the USB cable, which no change of these settings cuts off
    with Page(browser, www, 'usb', lang='en') as p:
        p.tab('guests')
        save = p.page.locator('#fp-panel-guests button[type=submit]')
        assert save.is_disabled()
        time = p.page.locator('#fp-panel-guests label', has_text='Time per sign-in').locator('xpath=..').locator('input')
        assert time.input_value() == '7' and p.page.locator('#fp-panel-guests select').first.input_value() == '1440'
        # shown in the largest unit without a fraction
        speed = p.page.locator('#fp-panel-guests label', has_text='Download speed').locator('xpath=..')
        assert speed.locator('input').input_value() == '20' and speed.locator('select option:checked').inner_text() == 'Mbps'
        p.page.locator('#fp-panel-guests select').first.select_option('60')
        time.fill('abc')
        save.click()
        assert 'number' in p.page.locator('#fp-panel-guests .fp-problem').inner_text() and time.get_attribute('aria-invalid') == 'true'
        time.fill('1.5')
        # leaving with unsaved changes asks first
        p.page.click('#fp-tab-log')
        assert 'Discard' in p.dialog().inner_text()
        p.page.keyboard.press('Escape')
        p.page.wait_for_timeout(50)
        assert p.page.locator('#fp-panel-guests').is_visible() and time.input_value() == '1.5'
        save.click()
        p.page.wait_for_selector('.mud-toast.success')
        assert p.calls('set')[-1][2]['values'] == {'guest': '1', 'guest_time': '90', 'guest_data': '0', 'guest_down': '20000', 'guest_up': '20000', 'guest_again': '0'}
        p.page.wait_for_timeout(700)
        assert save.is_disabled() and p.page.locator('#fp-panel-guests label', has_text='Time per sign-in').locator('xpath=..').locator('input').input_value() == '90'
        p.tab('page')
        p.page.fill('#fp-panel-page input[type=text]', 'Café <b>')
        p.page.fill('#fp-panel-page textarea', 'line 1\nline 2')
        said = p.page.inner_text('.fp-preview')
        assert 'Café <b>' in said and 'line 1\nline 2' in said and 'Sign in with an account' in said and '20 Mbps up and down' in said, said
        p.page.click('#fp-panel-page button[type=submit]')
        p.page.wait_for_timeout(700)
        assert p.page.evaluate('mock.main.notice') == 'line 1\nline 2'
        p.tab('settings')
        strict = p.page.locator('.fp-toggle', has_text='Strict verification')
        remember = p.page.locator('.fp-toggle', has_text='Offer to remember')
        assert remember.locator('input').is_disabled()
        strict.click()
        assert remember.locator('input').is_enabled()
        # two forms: saving one keeps what is unsaved in the other
        p.page.locator('#fp-panel-settings .fp-item', has_text='eth1').locator('.fp-toggle').click()
        p.page.locator('#fp-panel-settings button[type=submit]').nth(0).click()
        p.page.wait_for_timeout(900)
        assert p.page.evaluate('mock.main.strict') == '1' and not p.page.locator('#fp-panel-settings .fp-item', has_text='eth1').locator('input').is_checked()
        assert 'have to sign in while it is on' in p.page.inner_text('#fp-panel-settings')
        p.page.locator('#fp-panel-settings button[type=submit]').nth(1).click()
        p.page.wait_for_timeout(900)
        assert p.page.evaluate('mock.main.exempt_port') == ['eth9', 'eth1']
        p.page.get_by_role('button', name='Exempt a device').click()
        p.dialog().locator('input').nth(0).fill('01:00:00:00:00:01')
        p.dialog().locator('button[type=submit]').click()
        assert 'MAC' in p.dialog().locator('.fp-problem').inner_text()
        p.dialog().locator('input').nth(0).fill('4E-00-00-00-00-33')
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        assert p.page.evaluate('mock.trusted').pop()['mac'] == '4e:00:00:00:00:33'
        p.page.wait_for_timeout(200)
        p.page.locator('#fp-panel-settings .fp-item', has_text='TV').get_by_role('button', name='Remove').click()
        p.page.wait_for_timeout(300)
        assert [x['mac'] for x in p.page.evaluate('mock.trusted')] == ['4e:00:00:00:00:33']
    # nothing ever asks for the whole settings file, which holds the password hashes (the mock throws)


def running(browser, www, shots):
    with Page(browser, www, 'many', lang='en') as p:
        # the open page follows the bus, keeps the focus, and a hidden one is silent
        p.tab('devices')
        p.page.locator('[data-fp="extend 4e:00:00:00:00:01"]').focus()
        before = len(p.calls('sessions'))
        p.page.wait_for_timeout(5400)
        assert len(p.calls('sessions')) == before + 1
        assert p.page.evaluate('document.activeElement.getAttribute("data-fp")') == 'extend 4e:00:00:00:00:01'
        p.page.keyboard.press('Enter')
        p.dialog().get_by_role('button', name='+ 2 h').click()
        p.dialog().locator('button[type=submit]').click()
        p.page.wait_for_selector('.fp-dialog', state='detached')
        assert p.calls('extend')[0][2] == {'mac': '4e:00:00:00:00:01', 'seconds': 7200}
        p.page.evaluate("Object.defineProperty(document, 'hidden', {value: true, configurable: true}); document.dispatchEvent(new Event('visibilitychange'))")
        before = len(p.calls())
        p.page.wait_for_timeout(5400)
        assert len(p.calls()) == before
        # the tabs by keyboard, and 125 accounts with a filter
        p.page.focus('#fp-tab-devices')
        p.page.keyboard.press('ArrowRight')
        p.page.wait_for_timeout(100)
        assert p.page.evaluate('document.activeElement.id') == 'fp-tab-accounts' and p.page.evaluate('location.hash') == '#accounts'
        assert p.page.locator('#fp-panel-accounts .fp-item').count() == 125
        p.page.fill('#fp-panel-accounts input[type=search]', 'user-01')
        assert p.page.locator('#fp-panel-accounts .fp-item').count() == 10
        p.tab('log')
        p.page.click('[data-group=refused]')
        assert p.page.locator('.fp-event').count() == 1 and 'Wrong name or password × 6' in p.page.inner_text('.fp-log')
        p.page.click('[data-group=all]')
        assert 'Time unknown' in p.page.inner_text('.fp-log')
        # leaving the page ends the asking
        p.page.evaluate("Object.defineProperty(document, 'hidden', {value: false, configurable: true}); document.dispatchEvent(new Event('visibilitychange'))")
        p.page.wait_for_timeout(100)
        p.page.evaluate('document.getElementById("view").replaceChildren()')
        p.page.wait_for_timeout(5400)
        before = len(p.calls())
        p.page.wait_for_timeout(5400)
        assert len(p.calls()) == before


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--shots', type=Path)
    parser.add_argument('--www', type=Path)
    parser.add_argument('--only', default='')
    parser.add_argument('--serve', action='store_true')
    args = parser.parse_args()
    if args.serve:
        return serve(args.www)
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=CHROME if Path(CHROME).exists() else None)
        for test in (hostile, switching, accounts, forms, running):
            if not args.only or args.only in test.__name__:
                test(browser, args.www, args.shots)
                print(test.__name__, 'ok', flush=True)
        print('views', views(browser, args.www, args.shots, args.only), 'ok')
        browser.close()


if __name__ == '__main__':
    sys.exit(main())
