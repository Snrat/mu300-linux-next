"""The System update page (view/mu300/update.js) in a real browser with synthetic RPC; no device.

Checks: the page checks for a release when opened, shows the versions and the notes in the page
language, asks twice before an update and once before a rollback, shows the download progress and
polls only while an operation runs (and, after starting one, until its first state appears), validates the update source, and fits narrow and wide windows
without untranslated text in English or Turkish. Messages are shown in Chinese on a Chinese page, an update older than
this boot shows the running system, and an uploaded release goes to the one fixed file, is checked, and installs only
after two confirmations.
"""
import argparse
from pathlib import Path
import re
from playwright.sync_api import sync_playwright

TOP = Path(__file__).resolve().parents[2]
APP = TOP / 'openwrt/luci-app-mu300'


def mount(page, lang):
    common = (APP / 'htdocs/luci-static/resources/mu300/common.js').read_text(encoding='utf-8')
    source = (APP / 'htdocs/luci-static/resources/view/mu300/update.js').read_text(encoding='utf-8')
    page.evaluate('''async ([common, source, lang]) => {
      window.calls = [];
      window.fixture = {installed: 'fusion-1.0.0', image_version: 'mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7',
        profile: 'mu300', running: false, progress: null, status: {stage: 'idle', result: ''},
        check: null, rollback: {version: 'mu300-fusion-0.9.0-r20261101.000000-gaaaaaaaa-sbbbbbbbb'},
        source: 'https://github.com/Snrat/mu300-linux-next/releases/latest/download/fusion-index.json',
        default_source: 'https://github.com/Snrat/mu300-linux-next/releases/latest/download/fusion-index.json', log: [],
        uploaded: false, upload: null};
      // cgi-io's upload: the page posts the session, the target file and the data; window.uploads records them
      window.uploads = [];
      window.XMLHttpRequest = class {
        constructor() { this.upload = {}; this.status = 0; }
        open(method, url) { this.method = method; this.url = url; }
        send(form) {
          const file = form.get('filedata');
          uploads.push({method: this.method, url: this.url, sessionid: form.get('sessionid'), filename: form.get('filename'),
                        name: file.name, bytes: file.size});
          setTimeout(() => { this.upload.onprogress && this.upload.onprogress({lengthComputable: true, loaded: file.size});
                             this.status = 200; this.onload(); }, 50);
        }
      };
      const checked = {version: 'fusion-1.1.0', installed: 'fusion-1.0.0', signer: 'mu300-fusion',
        image_version: 'mu300-fusion-1.1.0-r20261210.120000-gcccccccc-sdddddddd', bytes: 157286400};
      const newer = {version: 'fusion-1.1.0', newer: true, published: '2026-12-10',
        bundle: {name: 'MU300-fusion-1.1.0-universal-portable.zip', bytes: 157286400},
        notes: {zh: '去掉差分 OTA，加入在线更新。<b>不会当作网页</b>', en: 'Removes the differential OTA. <b>not markup</b>'}};
      // every state record the device writes carries the writer's pid and the time
      let clock = 0;
      window.put = st => { clock += 1; fixture.status = Object.assign({pid: 100 + clock, time: 1000 + clock}, st); };
      // window.late: the started update writes its first record 1.5 s after the call returned
      window.late = false;
      const rpc = {declare: o => async (...args) => {
        if (o.object !== 'fusionupdate') return {};
        calls.push({method: o.method, args});
        if (o.method === 'status') return structuredClone(fixture);
        if (o.method === 'check') { fixture.check = newer; put({stage: 'checked', result: 'done', message: 'fusion-1.1.0 is available'}); return {ok: true}; }
        if (o.method === 'upgrade' && late) {
          setTimeout(() => { fixture.running = true; put({stage: 'downloading', result: 'running'}); fixture.progress = {done: 104857600, total: 157286400}; }, 1500);
          return {ok: true};
        }
        if (o.method === 'upgrade') { fixture.running = true; put({stage: 'downloading', result: 'running'}); fixture.progress = {done: 52428800, total: 157286400}; return {ok: true}; }
        if (o.method === 'rollback') { fixture.running = true; put({stage: 'writing', result: 'running'}); return {ok: true}; }
        if (o.method === 'inspect_upload') {
          if (!fixture.uploaded) return {ok: false, error: 'no_upload'};
          put({stage: 'inspected', result: 'done', operation: 'inspect-file',
               message: 'upload-system.zip is checked: fusion-1.1.0 can be installed',
               message_zh: 'upload-system.zip 已通过校验：可以安装 fusion-1.1.0'});
          fixture.upload = checked; return {ok: true};
        }
        if (o.method === 'apply_upload') {
          if (!fixture.upload) return {ok: false, error: 'not_inspected'};
          fixture.running = true; put({stage: 'preparing', result: 'running', operation: 'apply-file'}); return {ok: true};
        }
        if (o.method === 'set_source') { if (args[0]) fixture.source = args[0]; else fixture.source = fixture.default_source; return {ok: true, source: fixture.source}; }
        return {};
      }};
      window.L = {env: {lang, sessionid: 'session-1', cgi_base: '/cgi-bin'}, hasViewPermission: () => true, resource: p => 'http://update.test/' + p};
      window._ = s => s;
      const M = new Function('rpc', 'baseclass', common)(rpc, {extend: x => x});
      window.component = new Function('view', 'rpc', 'M', source)({extend: x => x}, rpc, M);
      document.body.replaceChildren(component.render(await component.load()));
    }''', [common, source, lang])


def confirm(page, accept=True):
    dialog = page.locator('.mud-dlg-wrap').last
    dialog.wait_for()
    buttons = dialog.locator('button')
    (buttons.last if accept else buttons.first).click()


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
                # opened: one check, no other command
                page.wait_for_function("calls.some(c => c.method === 'check')")
                page.wait_for_function("document.querySelector('.fu-notes') !== null")
                text = page.inner_text('body')
                assert 'fusion-1.1.0' in text and 'fusion-1.0.0' in text, text
                notes = page.inner_text('.fu-notes')
                assert notes == ('去掉差分 OTA，加入在线更新。<b>不会当作网页</b>' if lang == 'zh' else
                                 'Removes the differential OTA. <b>not markup</b>'), notes
                if lang != 'zh':
                    visible = re.sub(r'去掉差分 OTA，加入在线更新。<b>不会当作网页</b>', '', text)
                    assert not re.search(r'[一-鿿]', visible), (lang, visible)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (lang, width)
                assert [c['method'] for c in page.evaluate('calls')].count('check') == 1
                # an update needs two confirmations; cancelling the second starts nothing
                page.locator('button.primary').click(); confirm(page); confirm(page, accept=False)
                assert 'upgrade' not in [c['method'] for c in page.evaluate('calls')]
                page.locator('button.primary').click(); confirm(page); confirm(page)
                page.wait_for_function("calls.some(c => c.method === 'upgrade')")
                page.wait_for_function("document.querySelector('progress.fu-progress') && !document.querySelector('progress.fu-progress').hidden")
                assert page.evaluate("document.querySelector('progress.fu-progress').value") == 52428800
                for button in page.locator('.fu-actions button').all():
                    assert button.is_hidden() or button.is_disabled()
                # the operation ends (the device restarts in reality): polling stops
                page.evaluate("fixture.running = false; put({stage: 'installed', result: 'done'}); fixture.progress = null")
                page.wait_for_function("!document.querySelector('.fu-actions button').disabled")
                count = len(page.evaluate('calls'))
                page.wait_for_timeout(5000)
                assert len(page.evaluate('calls')) == count, 'polled while idle'
                # an update whose first state comes late: the page keeps asking, buttons disabled, until it runs
                page.evaluate('window.late = true')
                page.locator('button.primary').click(); confirm(page); confirm(page)
                page.wait_for_function("calls.filter(c => c.method === 'upgrade').length === 2")
                page.wait_for_timeout(900)
                for button in page.locator('.fu-actions button').all():
                    assert button.is_hidden() or button.is_disabled(), 'enabled before the update reported'
                page.wait_for_function("document.querySelector('progress.fu-progress').value === 104857600", timeout=10000)
                page.evaluate("fixture.running = false; put({stage: 'installed', result: 'done'}); fixture.progress = null")
                page.wait_for_function("!document.querySelector('.fu-actions button').disabled")
                page.evaluate('window.late = false')
                # the update source: an invalid address is refused in the page, a valid one saved
                page.fill('.fu-source input', 'ftp://mirror.example.test/x')
                page.locator('.fu-source button').first.click()
                assert 'set_source' not in [c['method'] for c in page.evaluate('calls')]
                page.fill('.fu-source input', 'http://192.168.77.2:8000/fusion-index.json')
                page.locator('.fu-source button').first.click()
                page.wait_for_function("calls.some(c => c.method === 'set_source' && c.args[0] === 'http://192.168.77.2:8000/fusion-index.json')")
                # the finished update's message: Chinese on a Chinese page, English otherwise
                page.evaluate("put({stage: 'installed', result: 'done', operation: 'apply', version: 'fusion-1.1.0', "
                              "message: 'fusion-1.1.0 is installed; reboot to start it', "
                              "message_zh: 'fusion-1.1.0 已安装，重启后生效'}); component.refresh()")
                state = page.inner_text('.fu-state')
                if lang == 'zh':
                    assert state == '安装完成，正在重启 · fusion-1.1.0 已安装，重启后生效', state
                else:
                    assert state.endswith(' · fusion-1.1.0 is installed; reboot to start it'), (lang, state)
                # after that reboot (the record is older than this boot and names the running system)
                page.evaluate("fixture.installed = 'fusion-1.1.0'; fixture.status.rebooted = true; component.refresh()")
                state = page.inner_text('.fu-state')
                assert state == {'zh': '已安装并重启 · 正在运行 fusion-1.1.0', 'en': 'Installed and restarted · Running fusion-1.1.0',
                                 'tr': 'Kuruldu ve yeniden başladı · Çalışan: fusion-1.1.0'}[lang], (lang, state)
                page.evaluate("fixture.installed = 'fusion-1.0.0'; put({stage: 'idle', result: ''}); component.refresh()")
                # an upload: a name that is not .zip is refused in the page
                files = '.fu-upload input[type=file]'
                page.set_input_files(files, files=[{'name': 'notes.txt', 'mimeType': 'text/plain', 'buffer': b'x'}])
                page.locator('.fu-upload button').click()
                assert page.evaluate('uploads.length') == 0
                # a release goes to the one fixed file, then the page asks fusion-update to check it
                page.evaluate('fixture.uploaded = true')
                page.set_input_files(files, files=[{'name': 'MU300-fusion-1.1.0-device-update.zip',
                                                    'mimeType': 'application/zip', 'buffer': b'z' * 4096}])
                page.locator('.fu-upload button').click()
                page.wait_for_function("calls.some(c => c.method === 'inspect_upload')")
                assert page.evaluate('uploads') == [{'method': 'POST', 'url': '/cgi-bin/cgi-upload', 'sessionid': 'session-1',
                    'filename': '/mnt/mu300-disk/.fusion-update/upload-system.zip',
                    'name': 'MU300-fusion-1.1.0-device-update.zip', 'bytes': 4096}], page.evaluate('uploads')
                page.wait_for_function("document.querySelector('.fu-uploaded button.primary') !== null")
                box = page.inner_text('.fu-upload-card')
                assert 'fusion-1.1.0' in box and 'mu300-fusion' in box, box
                if lang != 'zh':
                    assert not re.search(r'[一-鿿]', box), (lang, box)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (lang, width, 'upload')
                # installing it needs two confirmations; cancelling the second starts nothing
                page.locator('.fu-uploaded button.primary').click(); confirm(page); confirm(page, accept=False)
                assert 'apply_upload' not in [c['method'] for c in page.evaluate('calls')]
                page.locator('.fu-uploaded button.primary').click(); confirm(page); confirm(page)
                page.wait_for_function("calls.some(c => c.method === 'apply_upload')")
                for button in page.locator('.fu-actions button, .fu-upload-card button').all():
                    assert button.is_hidden() or button.is_disabled(), 'enabled while the upload installs'
                page.evaluate("fixture.running = false; put({stage: 'installed', result: 'done'}); "
                              "fixture.uploaded = false; fixture.upload = null")
                page.wait_for_function("!document.querySelector('.fu-actions button').disabled")
                # an uploaded file that is not (or no longer) the checked one: check it again, no install button
                page.evaluate("fixture.uploaded = true; component.refresh()")
                assert page.locator('.fu-uploaded button.primary').count() == 0
                inspected = [c['method'] for c in page.evaluate('calls')].count('inspect_upload')
                page.locator('.fu-uploaded button').click()
                page.wait_for_function(f"calls.filter(c => c.method === 'inspect_upload').length === {inspected + 1}")
                page.evaluate("fixture.uploaded = false; fixture.upload = null; put({stage: 'idle', result: ''}); component.refresh()")
                # rollback: one confirmation
                page.locator('button.warn').click(); confirm(page)
                page.wait_for_function("calls.some(c => c.method === 'rollback')")
                if lang == 'zh' and width == 1280:
                    out = TOP / 'out/screenshots'; out.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(out / 'fusion-update-zh.png'), full_page=True)
                assert not errors, errors
                page.close()
                checks += 1
        browser.close()
    print(f'PASS: {checks} System update page runs (zh/en/tr, 360/1280 px): check on open, notes as text, '
          'two confirmations, progress, no idle polling, a late first state, source validation, Chinese messages, '
          'the state after the reboot, an upload checked and installed after two confirmations, rollback')


if __name__ == '__main__':
    main()
