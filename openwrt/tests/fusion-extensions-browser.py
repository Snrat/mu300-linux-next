"""The Extensions page (view/mu300/extensions.js) in a real browser with synthetic RPC and upload; no device.

Checks: the page checks the catalog when opened; lists the installed extension with its update and the offered ones
with size, description, licences and sources in the page language; an extension of an installed one's group is a
switch, and its one confirmation names the extension whose configuration is deleted; install, update and remove ask
once; the download progress shows and polling stops when the operation ends; an operation whose first state comes
late and finished already still shows its result; an upload (a package or an extension bundle) goes to the one allowed
path and is checked, then the extensions it offers this system are listed, each installed (or switched to) by id
after one confirmation; the first boot's failures and waiting packages show; the catalog source is validated; narrow
and wide windows fit, and English and Turkish show no untranslated text.
"""
import argparse
from pathlib import Path
import re
from playwright.sync_api import sync_playwright

TOP = Path(__file__).resolve().parents[2]
APP = TOP / 'openwrt/luci-app-mu300'
UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip'


def mount(page, lang):
    common = (APP / 'htdocs/luci-static/resources/mu300/common.js').read_text(encoding='utf-8')
    source = (APP / 'htdocs/luci-static/resources/view/mu300/extensions.js').read_text(encoding='utf-8')
    page.evaluate('''async ([common, source, lang]) => {
      window.calls = []; window.uploads = [];
      const entry = (id, name, version, group, bytes) => ({id, name, group, version, bytes, payload_bytes: bytes - 1000,
        description: {zh: name + ' 的中文说明', en: name + ' in English'},
        sources: [{name: id, url: 'https://github.com/example/' + id, license: 'GPL-3.0'}], installed: null, update: false});
      window.catalog = {published: '2026-12-10', signer: 'mu300-fusion', target: {openwrt: '25.12.6', arch: 'aarch64_generic', platform: 'ums9620'}};
      window.fixture = {running: false, progress: null, status: {stage: 'idle', result: ''},
        installed: [{id: 'alpha', name: 'Alpha', version: '1.0-1', group: 'proxy', signer: 'mu300-fusion', kept: true,
                     offered: true, update: '1.0-2'}],
        offered: [], pending: ['delta-1.0-1.fusion-ext.zip'],
        last: {results: [{file: 'gamma-0.9-1.fusion-ext.zip', status: 'failed', message: 'Gamma would change packages'}]},
        catalog: null, source: 'https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json',
        default_source: 'https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json', log: []};
      const offered = [Object.assign(entry('alpha', 'Alpha', '1.0-2', 'proxy', 20971520), {installed: '1.0-1', update: true}),
        entry('beta', 'Beta', '2.0-1', 'proxy', 31457280), entry('gamma', 'Gamma', '1.0-1', null, 5242880)];
      // what mu300-ext inspect finds in an uploaded extension bundle
      const upload = {kind: 'bundle', published: '2026-12-10', signer: 'mu300-fusion', other: 1, extensions: [
        Object.assign(entry('alpha', 'Alpha', '1.0-1', 'proxy', 20971520), {installed: '1.0-1', present: true, conflict: null}),
        Object.assign(entry('beta', 'Beta', '2.0-1', 'proxy', 31457280), {present: false, conflict: {id: 'alpha', name: 'Alpha', version: '1.0-1'}}),
        Object.assign(entry('delta', 'Delta', '3.0-1', null, 4194304), {present: false, conflict: null})]};
      // every state record the device writes carries the writer's pid and the time
      let clock = 0;
      window.put = st => { clock += 1; fixture.status = Object.assign({pid: 100 + clock, time: 1000 + clock}, st); };
      // window.late: the started operation writes its first record 1.5 s after the call returned, and it is
      // already finished then (an extension update that took 2 s on the U30 Air)
      window.late = false;
      const rpc = {declare: o => async (...args) => {
        if (o.object !== 'fusionextensions') return {};
        calls.push({method: o.method, args});
        if (o.method === 'status') return structuredClone(fixture);
        if (o.method === 'check') { fixture.catalog = catalog; fixture.offered = offered; put({stage: 'checked', result: 'done', message: 'the extension catalog is verified'}); return {ok: true}; }
        if (o.method === 'install' && late) {
          setTimeout(() => { fixture.installed[0] = Object.assign({}, fixture.installed[0], {version: '1.0-2', update: null});
                             put({stage: 'installed', result: 'done', message: 'alpha 1.0-2 is installed'}); }, 1500);
          return {ok: true};
        }
        if (o.method === 'install') { fixture.running = true; put({stage: 'downloading', result: 'running'}); fixture.progress = {done: 1048576, total: 5242880}; return {ok: true}; }
        if (o.method === 'remove') { fixture.running = true; put({stage: 'removing', result: 'running'}); return {ok: true}; }
        if (o.method === 'inspect_upload') { fixture.uploaded = true; fixture.upload = upload; put({stage: 'inspected', result: 'done', message: 'upload-extension.fusion-ext.zip is checked'}); return {ok: true}; }
        if (o.method === 'install_upload') { fixture.running = true; fixture.uploaded = false; fixture.upload = null; put({stage: 'verifying', result: 'running'}); return {ok: true}; }
        if (o.method === 'set_source') { fixture.source = args[0] || fixture.default_source; return {ok: true, source: fixture.source}; }
        return {};
      }};
      window.XMLHttpRequest = class {
        constructor() { this.upload = {}; }
        open(method, url) { this.url = url; this.method = method; }
        send(form) {
          uploads.push({url: this.url, filename: form.get('filename'), sessionid: form.get('sessionid'), name: form.get('filedata').name});
          setTimeout(() => { this.upload.onprogress && this.upload.onprogress({lengthComputable: true, loaded: 10, total: 10});
                             this.status = 200; this.onload(); }, 50);
        }
      };
      window.L = {env: {lang, sessionid: 'session-1', cgi_base: '/cgi-bin'}, hasViewPermission: () => true, resource: p => 'http://ext.test/' + p};
      window._ = s => s;
      const M = new Function('rpc', 'baseclass', common)(rpc, {extend: x => x});
      window.component = new Function('view', 'rpc', 'ui', 'M', source)({extend: x => x}, rpc, {menu: {flushCache() {}}}, M);
      document.body.replaceChildren(component.render(await component.load()));
    }''', [common, source, lang])


def confirm(page, accept=True):
    dialog = page.locator('.mud-dlg-wrap').last
    dialog.wait_for()
    buttons = dialog.locator('button')
    (buttons.last if accept else buttons.first).click()
    dialog.wait_for(state='detached')


def methods(page):
    return [c['method'] for c in page.evaluate('calls')]


def finish(page):
    page.evaluate("fixture.running = false; fixture.progress = null; put({stage: 'installed', result: 'done'})")
    page.wait_for_function("!document.querySelector('.fx-actions button').disabled")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chrome', help='a Chrome executable instead of Playwright\'s Chromium')
    args = parser.parse_args()
    checks = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=args.chrome) if args.chrome else pw.chromium.launch()
        for lang in ('zh', 'en', 'tr'):
            for width in (360, 1280):
                page = browser.new_page(viewport={'width': width, 'height': 900})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.set_content('<!doctype html><html><body></body></html>')
                mount(page, lang)
                # opened: one catalog check, then the lists
                page.wait_for_function("calls.some(c => c.method === 'check')")
                page.wait_for_function("document.querySelectorAll('.fx-offered .fx-item').length === 2")
                text = page.inner_text('body')
                for word in ('Alpha', '1.0-1', '1.0-2', 'Beta', 'Gamma', 'GPL-3.0', 'https://github.com/example/gamma',
                             'delta-1.0-1.fusion-ext.zip', 'Gamma would change packages', 'mu300-fusion'):
                    assert word in text, (lang, word)
                assert ('Gamma 的中文说明' if lang == 'zh' else 'Gamma in English') in text, (lang, text)
                if lang != 'zh':
                    assert not re.search(r'[一-鿿]', text), (lang, re.findall(r'[^\n]*[一-鿿][^\n]*', text))
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (lang, width)
                assert methods(page).count('check') == 1
                # Beta shares the group of the installed Alpha: a switch, whose confirmation names Alpha and what of it
                # is deleted; cancelling starts nothing
                beta = page.locator('.fx-offered .fx-item').filter(has_text='Beta')
                assert beta.locator('button.warn').is_enabled()
                assert 'Alpha' in beta.locator('.fx-warn').inner_text()
                beta.locator('button').click()
                dialog = page.locator('.mud-dlg-wrap').last
                dialog.wait_for()
                said = dialog.inner_text()
                assert 'Alpha 1.0-1' in said and '/etc/mu300/orphaned-config' in said and 'Beta 2.0-1' in said, said
                if lang != 'zh':
                    assert not re.search(r'[一-鿿]', said), (lang, said)
                confirm(page, accept=False)
                assert 'install' not in methods(page)
                # install Gamma: one confirmation; cancelling starts nothing
                gamma = page.locator('.fx-offered .fx-item').filter(has_text='Gamma')
                gamma.locator('button').click(); confirm(page, accept=False)
                assert 'install' not in methods(page)
                gamma.locator('button').click(); confirm(page)
                page.wait_for_function("calls.some(c => c.method === 'install' && c.args[0] === 'gamma')")
                page.wait_for_function("!document.querySelector('progress.fx-progress').hidden")
                assert page.evaluate("document.querySelector('progress.fx-progress').value") == 1048576
                assert all(b.is_disabled() for b in page.locator('.fx-item button').all())
                finish(page)
                count = len(page.evaluate('calls'))
                page.wait_for_timeout(5000)
                assert len(page.evaluate('calls')) == count, 'polled while idle'
                # update Alpha, then remove it: one confirmation each
                page.locator('.fx-installed button.primary').click(); confirm(page)
                page.wait_for_function("calls.some(c => c.method === 'install' && c.args[0] === 'alpha')")
                finish(page)
                page.locator('.fx-installed button.warn').click(); confirm(page)
                page.wait_for_function("calls.some(c => c.method === 'remove' && c.args[0] === 'alpha')")
                finish(page)
                # an upload: only *.zip, to the one allowed path; it is checked, then what it offers this system is
                # listed: the installed build as such, a switch for Beta, an install for Delta
                page.set_input_files('.fx-upload input[type=file]', files=[{'name': 'notes.txt', 'mimeType': 'text/plain', 'buffer': b'x'}])
                page.locator('.fx-upload button').click()
                assert page.evaluate('uploads.length') == 0
                page.set_input_files('.fx-upload input[type=file]', files=[{'name': 'fusion-extensions-bundle.zip',
                                     'mimeType': 'application/zip', 'buffer': b'PK fake bundle'}])
                page.locator('.fx-upload button').click()
                page.wait_for_function("calls.some(c => c.method === 'inspect_upload')")
                assert page.evaluate('uploads') == [{'url': '/cgi-bin/cgi-upload', 'filename': UPLOAD, 'sessionid': 'session-1',
                                                    'name': 'fusion-extensions-bundle.zip'}]
                page.wait_for_function("document.querySelectorAll('.fx-uploaded .fx-item').length === 3")
                assert 'install_upload' not in methods(page)
                uploaded = page.locator('.fx-uploaded')
                alpha = uploaded.locator('.fx-item').filter(has=page.locator('.fx-head b', has_text='Alpha'))
                assert alpha.count() == 1 and alpha.locator('button').count() == 0
                assert '2026-12-10' in uploaded.inner_text()
                if lang != 'zh':
                    assert not re.search(r'[一-鿿]', uploaded.inner_text()), (lang, uploaded.inner_text())
                delta = uploaded.locator('.fx-item').filter(has_text='Delta')
                delta.locator('button').click(); confirm(page, accept=False)
                assert 'install_upload' not in methods(page)
                uploaded.locator('.fx-item').filter(has_text='Beta').locator('button.warn').click()
                assert 'Alpha 1.0-1' in page.locator('.mud-dlg-wrap').last.inner_text()
                confirm(page)
                page.wait_for_function("calls.some(c => c.method === 'install_upload')")
                assert [c['args'] for c in page.evaluate('calls') if c['method'] == 'install_upload'] == [['beta', True]]
                finish(page)
                # an operation that writes its first state late and has already finished then: the page keeps
                # asking until it appears, with the buttons disabled, then shows the result and stops
                page.evaluate('window.late = true')
                installs = methods(page).count('install')
                page.locator('.fx-installed button.primary').click(); confirm(page)
                page.wait_for_function(f"calls.filter(c => c.method === 'install').length === {installs + 1}")
                page.wait_for_timeout(900)
                assert all(b.is_disabled() for b in page.locator('.fx-item button').all()), 'enabled before the run reported'
                page.wait_for_function("document.querySelector('.fx-installed').innerText.includes('1.0-2')", timeout=10000)
                page.wait_for_function("!document.querySelector('.fx-installed button.warn').disabled")
                count = len(page.evaluate('calls'))
                page.wait_for_timeout(3000)
                assert len(page.evaluate('calls')) == count, 'polled after the late run was seen'
                page.evaluate('window.late = false')
                # the catalog source: an invalid address is refused in the page, a valid one saved
                page.fill('.fx-source input', 'ftp://mirror.example.test/x')
                page.locator('.fx-source button').first.click()
                assert 'set_source' not in methods(page)
                page.fill('.fx-source input', 'http://192.168.77.2:8000/fusion-extensions.json')
                page.locator('.fx-source button').first.click()
                page.wait_for_function("calls.some(c => c.method === 'set_source' && c.args[0] === 'http://192.168.77.2:8000/fusion-extensions.json')")
                if lang == 'zh' and width == 1280:
                    out = TOP / 'out/screenshots'; out.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(out / 'fusion-extensions-zh.png'), full_page=True)
                assert not errors, errors
                page.close()
                checks += 1
        browser.close()
    print(f'PASS: {checks} Extensions page runs (zh/en/tr, 360/1280 px): check on open, lists, group rule, one '
          'confirmation each, progress, no idle polling, a late first state, upload path, first boot notes, '
          'source validation')


if __name__ == '__main__':
    main()
