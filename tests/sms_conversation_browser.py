"""Deleting a whole conversation on the real SMS page, in a browser: the real page, dialogs, notices and texts, and the
RPC arguments as rpcd declares them. The device behind the RPCs is a stand-in with made-up messages.

Run explicitly: python tests/sms_conversation_browser.py [--browser PATH] [--shots DIRECTORY]
No router, modem, external URL or saved browser profile is used. After kanoqwq's test of the same name in
u30pro_openwrt (ab4e23586). The page's logic is tested without a browser in tests/sms_page.js.
"""
import argparse
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

TOP = Path(__file__).resolve().parents[1]
APP = TOP / 'openwrt/luci-app-mu300'
RES = APP / 'htdocs/luci-static/resources'
COMMON = (RES / 'mu300/common.js').read_text(encoding='utf-8')
SMS = (RES / 'view/mu300/sms.js').read_text(encoding='utf-8')
CSS = (RES / 'view/mu300/sms.css').read_text(encoding='utf-8')
RPCD = (APP / 'root/usr/libexec/rpcd/mu300dash').read_text(encoding='utf-8')
PARAMS = {name: list(json.loads(re.search(rf'"{name}": (\{{[^}}]+\}})', RPCD).group(1)))
          for name in ('sms_list', 'sms_show', 'sms_thread', 'sms_delete_many')}

SETUP = '''([common, sms, params, lang]) => {
    const peers = ['10086', '10690123456789012345', '10690123456789012399'];
    const make = (n, full, first) => Array.from({length: n}, (_, i) => ({id: String(first + n - 1 - i).padStart(6, '0'),
        full, peer: full.slice(0, 18), dir: i % 5 ? 'mt' : 'mo', status: 'read', time: '2026-12-26 10:00:00',
        preview: 'message ' + (first + n - 1 - i)}));
    // newest first; the same ids exist on the other card
    window.pool = {0: [...make(2, peers[1], 70), ...make(1, peers[2], 69), ...make(61, peers[0], 1)], 1: make(30, peers[0], 1)};
    window.card = 0;
    window.many = [];              // the arguments of every sms_delete_many
    window.behave = () => null;    // (ids, drop, number of the call) -> an answer of its own, or a promise of one
    window.errors = [];
    const fail = text => { errors.push(text); throw Error(text); };
    const own = slot => pool[slot] || fail('unknown slot ' + slot);
    const drop = (slot, ids) => {
        const n = own(slot).length;
        pool[slot] = own(slot).filter(m => !ids.includes(m.id));
        return n - pool[slot].length;
    };
    const answers = {
        sim_get: () => ({ok: 1, slots: 2, actual_sim: card, saved_sim: 0}),
        sms_job: () => ({none: 1}),
        sms_list: ({page, slot}) => ({total: own(slot).length, unread: 0, page, pages: Math.max(1, Math.ceil(own(slot).length / 10)),
            msgs: structuredClone(own(slot).slice(page * 10 - 10, page * 10))}),
        sms_show: ({id}) => ({ok: 1, text: 'from: x\\n---\\nmessage ' + Number(id)}),
        sms_thread: ({id, slot}) => {
            const first = id.split(',').map(x => own(slot).find(m => m.id === x)).find(Boolean);
            return first ? {ok: 1, address: first.full, ids: own(slot).filter(m => m.full === first.full).map(m => m.id)} :
                {ok: 0, gone: 1, error: '这条短信已不在本地'};
        },
        sms_delete_many: ({ids, sim, slot}) => {
            many.push([ids, sim, slot]);
            const list = ids.split(',');
            return behave(list, some => drop(slot, some), many.length) ||
                {ok: 1, deleted: drop(slot, list), absent: 0, gone: 0, later: [], kept: [], stopped: ''};
        }
    };
    const rpc = {declare: spec => (...args) => {
        const names = spec.params || [];
        if (params[spec.method] && JSON.stringify(names) !== JSON.stringify(params[spec.method])) fail('parameters of ' + spec.method);
        if (names.length !== args.length) fail('arguments of ' + spec.method);
        if (/thread|many/.test(spec.method) && args.some(a => typeof a !== 'string')) fail('types of ' + spec.method);
        if (!answers[spec.method]) return Promise.resolve({});
        // a device takes its time: a double click is over before the question comes
        return new Promise(resolve => setTimeout(resolve, spec.method === 'sms_thread' ? 200 : 0)).then(() => answers[spec.method](Object.fromEntries(names.map((n, i) => [n, args[i]]))));
    }};
    const L = {env: {lang}, url: (...p) => '/cgi-bin/luci/' + p.join('/'), resource: p => 'https://offline.invalid/' + p,
               bind: (f, o) => f.bind(o),
               resolveDefault: (p, d) => Promise.resolve(p).catch(() => d)};
    const base = {extend: x => x};
    window.M = new Function('rpc', 'baseclass', 'L', common)(rpc, base, L);
    M.watchSms = () => {};
    const E = (tag, attrs) => { const e = document.createElement(tag); Object.entries(attrs).forEach(([k, v]) => e.setAttribute(k, v)); return e; };
    window.app = new Function('view', 'poll', 'M', 'L', 'E', sms)(base, {add: f => { window.tick = f; }}, M, L, E);
    document.querySelector('main').appendChild(app.render());
}'''

CHINESE = re.compile('[㐀-鿿]')
BUTTON, DIALOG, TOAST = '#mud-sms-delconv', '.mud-dlg', '#mud-toasts .mud-toast'
HOLD = '''() => { behave = (ids, drop, n) => new Promise(resolve => {
    window.go = () => { delete window.go; resolve({ok: 1, deleted: drop(ids), absent: 0, gone: 0, later: [], kept: [], stopped: ''}); };
}); }'''


class Page:
    def __init__(self, browser, lang='zh', width=1280, peer='10086'):
        self.page = page = browser.new_page(viewport={'width': width, 'height': 900})
        self.problems = []
        page.on('pageerror', lambda e: self.problems.append(str(e)))
        page.route('**/*', lambda route: route.abort())
        page.set_content('<html><head></head><body><main></main></body></html>')
        page.add_style_tag(content='body{margin:0;padding:12px;font:14px sans-serif}main{max-width:1050px;margin:auto}')
        page.evaluate(SETUP, [COMMON, SMS, PARAMS, lang])
        page.add_style_tag(content=CSS)
        page.wait_for_selector('.mud-conv')
        page.wait_for_selector('.mud-sim-selector')  # the page drops the SIM box silently when it fails
        if peer:
            page.locator(f'.mud-conv[data-peer="{peer}"]').click()

    def choose(self, name):
        """Press the button, and the answer NAME in the question; returns the question's text."""
        self.page.locator(BUTTON).click()
        self.page.wait_for_selector(DIALOG)
        text = self.page.locator('.mud-dlg-msg').inner_text()
        self.page.locator(DIALOG).get_by_role('button', name=name, exact=True).click()
        return text

    def ended(self):
        """Wait for the deletion to end; returns the text of the closing notice or dialog."""
        self.page.wait_for_function('!app._deleting')
        self.page.wait_for_function('!document.querySelector("#mud-toasts .mud-toast.busy:not(.out)")')
        return self.page.locator(f'{DIALOG}-msg, {TOAST}.success').last.inner_text()

    def left(self, slot=0):
        return self.page.evaluate(f'pool[{slot}].map(m => m.id)')

    def batches(self):
        return self.page.evaluate('many.map(m => m[0].split(",").length)')

    def close(self):
        assert not self.problems, self.problems
        assert self.page.evaluate('errors') == []
        self.page.close()


def the_whole_conversation(browser):
    p = Page(browser, peer=None)
    assert p.page.locator(BUTTON).is_disabled(), 'no conversation is open'
    p.page.locator('.mud-conv[data-peer="10086"]').click()
    assert p.page.locator('#mud-sms-peer').inner_text() == '10086'
    # what the user wrote stays, whatever is deleted
    p.page.fill('#mud-sms-text', '草稿')
    p.page.fill('#mud-sms-num', '+8613900000000')
    p.page.evaluate(HOLD)
    assert p.choose('仅删本地') == '完整号码: 10086\nSIM 1\n共 61 条短信，删除后不可恢复。'
    for count in ('0/61', '20/61', '40/61', '60/61'):
        p.page.wait_for_function('!!window.go')
        assert p.page.locator(f'{TOAST}.busy').inner_text().endswith(count)
        assert p.page.locator(BUTTON).is_disabled()
        if count == '20/61':
            p.page.wait_for_timeout(4000)     # longer than an ordinary notice lives
            assert p.page.locator(f'{TOAST}.busy').is_visible()
        p.page.evaluate('go()')
    assert p.ended() == '已删除 61 条短信（仅本地）。'
    assert p.batches() == [20, 20, 20, 1]
    assert p.page.evaluate('many.every(m => m[1] === "0" && m[2] === "0")')
    assert (len(p.left()), len(p.left(1))) == (3, 30)
    assert '选择左侧会话' in p.page.locator('#mud-sms-msgs').inner_text()
    assert p.page.locator(BUTTON).is_disabled()
    assert p.page.input_value('#mud-sms-text') == '草稿' and p.page.input_value('#mud-sms-num') == '+8613900000000'
    p.close()


def cancel_double_click_and_arrival(browser):
    p = Page(browser)
    p.page.locator(BUTTON).dblclick()
    p.page.wait_for_selector(DIALOG)
    assert p.page.locator(DIALOG).count() == 1
    assert p.page.evaluate('document.activeElement.textContent') == '取消', 'Enter must not delete'
    p.page.keyboard.press('Escape')
    p.page.wait_for_function('!app._deleting')
    p.choose('取消')
    p.page.wait_for_function('!app._deleting')
    assert p.batches() == [] and len(p.left()) == 64
    p.page.locator(BUTTON).click()
    p.page.wait_for_selector(DIALOG)
    p.page.evaluate('''() => { pool[0].unshift({...pool[0].at(-1), id: '000099', preview: 'just arrived'}); return tick(); }''')
    p.page.get_by_role('button', name='本地 + SIM', exact=True).click()
    assert p.ended() == '已删除 61 条短信。'
    assert p.left()[0] == '000099' and len(p.left()) == 4
    p.page.wait_for_function('document.querySelector("#mud-sms-msgs").innerText.includes("message 99")')
    assert p.page.locator('#mud-sms-msgs .mud-bub').count() == 1
    p.close()


def two_numbers_that_look_alike(browser):
    p = Page(browser, peer='106901234567890123')
    assert p.page.locator('#mud-sms-msgs .mud-bub').count() == 3
    p.page.wait_for_timeout(400)
    assert p.page.input_value('#mud-sms-num') == '', 'which of the two is not for the page to choose'
    text = p.choose('本地 + SIM')
    assert '10690123456789012345' in text and '共 2 条' in text and '它们不会被删除' in text
    p.ended()
    assert p.page.evaluate('pool[0].filter(m => m.peer.length === 18).map(m => m.full)') == ['10690123456789012399']
    # one is left, and a reply to it goes to the whole number
    if p.page.locator(DIALOG).count():
        p.page.locator(DIALOG).get_by_role('button').click()
    p.page.locator('.mud-conv[data-peer="106901234567890123"]').click()
    p.page.wait_for_function('document.querySelector("#mud-sms-num").value === "10690123456789012399"')
    p.close()


def kept_messages_and_a_retry(browser):
    p = Page(browser)
    p.page.evaluate('''() => { behave = (ids, drop, n) => {
        const no = (some, why) => some.map(id => ({id, why, error: 'in words'}));
        if (n === 1) { drop(ids.slice(1)); return {ok: 1, deleted: 9, absent: 10, gone: 0, later: [], kept: no(ids.slice(0, 1), 'refused'), stopped: ''}; }
        if (n === 2) return {ok: 1, deleted: 0, absent: 0, gone: 0, later: [], kept: no(ids, 'busy'), stopped: 'busy'};
    }; }''')
    p.choose('本地 + SIM')
    assert p.ended() == ('已删除 19 条短信。\n其中 10 条 SIM 上没有，只删除了本地副本。\n保留 1 条：SIM 拒绝删除。\n'
                         '保留 41 条：短信通道正忙，请稍后再试。')
    assert p.batches() == [20, 20]
    p.page.locator(DIALOG).get_by_role('button').click()
    p.page.evaluate('() => { behave = () => null; }')
    assert '共 42 条' in p.choose('本地 + SIM')
    p.ended()
    assert len(p.left()) == 3
    p.close()


def an_answer_that_never_came(browser):
    p = Page(browser)
    p.page.evaluate('''() => { behave = (ids, drop, n) => {
        if (n === 2) { drop(ids.slice(0, 5)); setTimeout(() => drop(ids), 1500); return Promise.reject(Error('XHR request timed out')); }
    }; }''')
    p.choose('本地 + SIM')
    assert p.ended() == '已删除 25 条短信。\n保留 36 条：设备没有及时回应，删除可能还在进行，列表会自动更新。'
    p.page.wait_for_timeout(1600)
    p.page.evaluate('tick()')
    p.page.wait_for_function('document.querySelector("#mud-sms-stat").textContent.includes(" 24 ")')
    p.close()


def the_data_card_changes(browser):
    p = Page(browser)
    p.page.evaluate('''() => { behave = (ids, drop, n) => n > 1 ? null :
        Promise.resolve().then(() => { card = 1; return M.callSimGet(); }).then(() => ({ok: 1, deleted: drop(ids), absent: 0, gone: 0, later: [], kept: [], stopped: ''})); }''')
    p.choose('本地 + SIM')
    assert p.ended() == '已删除 20 条短信。\n保留 41 条：查看的卡已改变。'
    assert (p.batches(), len(p.left()), len(p.left(1))) == ([20], 44, 30)
    # the page shows the other card now; its conversation has the same number and the same ids
    p.page.locator(DIALOG).get_by_role('button').click()
    p.page.evaluate('() => { behave = () => null; }')
    assert 'SIM 2\n共 30 条' in p.choose('本地 + SIM')
    p.ended()
    assert (len(p.left()), len(p.left(1))) == (44, 0)
    p.close()


def leaving_the_page(browser):
    p = Page(browser)
    p.page.evaluate(HOLD)
    p.choose('本地 + SIM')
    p.page.wait_for_function('!!window.go')
    p.page.evaluate('document.querySelector("main").remove(); go()')
    p.page.wait_for_function('!app._deleting')
    p.page.wait_for_timeout(300)
    assert p.batches() == [20]
    assert p.page.locator(DIALOG).count() == 0 and p.page.locator(TOAST).count() == 0
    p.close()


FITS = '''selector => [...document.querySelectorAll(selector)].every(e => {
    const r = e.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && e.scrollWidth <= e.clientWidth + 1; })'''


def texts_and_widths(browser, shots):
    """The title bar, the question, the count and the closing dialog in three languages at two widths."""
    names = {'zh': '本地 + SIM', 'en': 'Local + SIM', 'tr': 'Yerel + SIM'}
    for lang, both in names.items():
        for width in (390, 1280):
            p = Page(browser, lang=lang, width=width, peer='106901234567890123')

            def shot(name):
                if shots:
                    p.page.wait_for_timeout(300)
                    p.page.screenshot(path=str(Path(shots) / f'sms-{lang}-{width}-{name}.png'))

            shot('1-page')
            title = p.page.locator('.mud-sms-thread-title')
            seen = [title.inner_text()]
            assert p.page.evaluate(FITS, '.mud-sms-thread-title, .mud-sms-thread-title *')
            boxes = [p.page.locator(s).bounding_box() for s in ('#mud-sms-peer', BUTTON)]
            assert boxes[0]['x'] + boxes[0]['width'] <= boxes[1]['x'], 'the number and the button do not overlap'
            p.page.locator(BUTTON).click()
            p.page.wait_for_selector(DIALOG)
            shot('2-question')
            seen.append(p.page.locator(DIALOG).inner_text())
            assert p.page.evaluate(FITS, '.mud-dlg, .mud-dlg-msg, .mud-dlg .mud-btn')
            p.page.evaluate('''() => { behave = ids => new Promise(resolve => { window.go = () => resolve({ok: 1, deleted: 0, absent: 1,
                gone: 0, later: [], kept: [{id: ids[0], why: 'unsure', error: 'in words'}], stopped: 'unsure'}); }); }''')
            p.page.get_by_role('button', name=both, exact=True).click()
            p.page.wait_for_function('!!window.go')
            shot('3-progress')
            seen.append(p.page.locator(f'{TOAST}.busy').inner_text())
            assert seen[-1].endswith('0/2')
            assert p.page.evaluate(FITS, '#mud-toasts .mud-toast')
            p.page.evaluate('go()')
            p.page.wait_for_selector(DIALOG)
            shot('4-result')
            seen.append(p.page.locator(DIALOG).inner_text())
            assert p.page.evaluate(FITS, '.mud-dlg, .mud-dlg-msg, .mud-dlg .mud-btn')
            p.page.locator(DIALOG).get_by_role('button').click()
            # every reason the page can give, translated
            reasons = re.findall(r"^\t[a-z]+: '([^']+)',?$", SMS[SMS.index('var KEPT'):SMS.index('var HINT')], re.M)
            assert len(reasons) == 11
            seen += [p.page.evaluate('x => M.translate(x)', r) for r in
                     reasons + ['当前短信适配器不支持删除会话', '这条短信已不在本地', '已删除 %d 条短信。', '有 %d 条之前就已经不在了。']]
            if lang != 'zh':
                assert not [s for s in seen if CHINESE.search(s)], seen
            assert p.page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            p.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--browser')
    parser.add_argument('--shots', help='write screenshots of every state here')
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **({'executable_path': args.browser} if args.browser else {}))
        for test in (the_whole_conversation, cancel_double_click_and_arrival, two_numbers_that_look_alike,
                     kept_messages_and_a_retry, an_answer_that_never_came, the_data_card_changes, leaving_the_page):
            test(browser)
            print('PASS', test.__name__)
        texts_and_widths(browser, args.shots)
        print('PASS texts_and_widths: zh, en and tr at 390 and 1280 px')
        browser.close()


if __name__ == '__main__':
    main()
