'use strict';
// The real SMS page (view/mu300/sms.js) with stand-in elements and RPC answers: what a refresh may change, and what
// it may not. No browser, device or network; every number is made up.
const assert = require('assert'), fs = require('fs'), path = require('path'), vm = require('vm');
const source = fs.readFileSync(path.join(__dirname,
    '../openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/sms.js'), 'utf8');

// Just enough of an element: innerHTML that knows its conversations (data-peer), children, a value and a style
function element() {
    let html = '', text = null;
    const el = {
        style: {}, value: '', className: '', scrollTop: 0, scrollHeight: 0, isConnected: true, attributes: {},
        children: [], classList: { add() {} }, addEventListener() {},
        get innerHTML() { return html; },
        set innerHTML(v) {
            html = v; text = null; el.children = [];
            el.convs = [...v.matchAll(/data-peer="([^"]*)"/g)].map(m => ({ getAttribute: () => m[1] }));
            el.body = { style: {}, classList: { add() {} } };
        },
        get textContent() { return text ?? html.replace(/<[^>]*>/g, ''); },
        set textContent(v) { html = ''; text = String(v); el.children = []; el.convs = []; },
        setAttribute(k, v) { el.attributes[k] = v; }, getAttribute: k => el.attributes[k],
        appendChild(child) { el.children.push(child); },
        querySelectorAll: () => el.convs || [], querySelector: () => el.body
    };
    return el;
}

function fixture() {
    const f = { elements: {}, answers: [], notes: [], pending: [] };
    const M = {
        translate: x => x, localize() {}, esc: String, busy(el, on) { el.busy = on; }, toast() {},
        selectedSlot: () => '0', confirmBox: () => Promise.resolve(true),
        callSmsList: page => {
            f.asked = (f.asked || []).concat(page);
            const answer = f.answers.length ? f.answers.shift() : list([]);
            return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
        },
        callSmsShow: id => Promise.resolve({ ok: 1, text: 'from: x\n---\nbody of ' + id }),
        callSmsDel: () => Promise.resolve(f.deleteReply || { ok: 1 })
    };
    const view = vm.runInNewContext('(function(){' + source + '})()', {
        view: { extend: o => o }, poll: { add() {} }, M, Promise, Date, setTimeout: () => 0,
        L: { resolveDefault: (p, d) => p.catch(() => d), bind: (fn, o) => fn.bind(o), resource: x => x },
        document: { createElement: element, contains: () => true }
    });
    view.Q = id => f.elements[id] || (f.elements[id] = element());
    view.note = (text, kind) => f.notes.push([text, kind]);
    view.sel = null; view.convs = {};
    view.wire({});
    return Object.assign(f, { M, view, el: view.Q });
}
const settle = async () => { for (let i = 0; i < 40; i++) await Promise.resolve(); };
const msg = (id, peer, more) => Object.assign({ id: String(id).padStart(6, '0'), peer, dir: 'mt', status: 'read',
    time: '2026-12-26 10:00:00', preview: 'message ' + id }, more);
const list = (msgs, more) => Object.assign({ total: msgs.length, unread: 0, page: 1, pages: 1, msgs }, more);
const bubbles = f => f.el('sms-msgs').children.map(c => c.getAttribute('data-id'));
const HINT = '选择左侧会话，或直接在下方输入号码发送。';

const tests = {
    async 'the recipient follows the user, never a refresh'() {
        const f = fixture();
        f.answers = [list([msg(2, '10010'), msg(1, '10086')])];
        await f.view.reload();
        f.view.open('10010');
        assert.strictEqual(f.el('sms-num').value, '10010');
        // the user types another number, then another sender's message changes the list
        f.el('sms-num').value = '+8613900000000';
        f.answers = [list([msg(3, '95588', { status: 'unread' }), msg(2, '10010'), msg(1, '10086')], { unread: 1 })];
        await f.view.reload();
        assert.strictEqual(f.view.sel, '10010');
        assert.deepStrictEqual(bubbles(f), ['000002'], 'the open conversation is still drawn');
        assert.strictEqual(f.el('sms-num').value, '+8613900000000');
        // choosing a conversation sets it again
        f.view.open('10086');
        assert.strictEqual(f.el('sms-num').value, '10086');
    },

    async 'a list answer that arrives late is dropped'() {
        const f = fixture();
        const two = [msg(2, '10010'), msg(1, '10086')];
        let late;
        f.M.callSmsList = () => new Promise(resolve => { late = resolve; });
        const slow = f.view.reload();
        f.M.callSmsList = () => Promise.resolve(list([two[0]]));
        await f.view.reload();
        late(list(two));
        await slow;
        assert.deepStrictEqual(Object.keys(f.view.convs), ['10010'], 'the deleted message does not come back');
        // a late failure does not claim the newer answer failed either
        f.M.callSmsList = () => new Promise((resolve, reject) => { late = reject; });
        const failing = f.view.reload();
        f.M.callSmsList = () => Promise.resolve(list([two[0]]));
        await f.view.reload();
        late(new Error('timed out'));
        await failing;
        assert.strictEqual(f.el('sms-fault').style.display, 'none');
    },

    async 'a failed or empty answer keeps what is shown and says so'() {
        const f = fixture();
        const rows = Array.from({ length: 12 }, (_, i) => msg(12 - i, i % 2 ? '10010' : '10086'));
        const pages = () => [list(rows.slice(0, 10), { total: 12, pages: 2 }),
                             list(rows.slice(10), { total: 12, page: 2, pages: 2 })];
        f.answers = pages();
        await f.view.reload();
        f.view.open('10010');
        await settle();
        const shown = () => [f.el('sms-convs').innerHTML, bubbles(f).join(), f.view.sel, f.el('sms-stat').textContent];
        const before = shown();
        for (const [answer, why] of [
                [[new Error('XHR request timed out')], ''], [[null], ''], [[{}], ''],
                [[{ error: 'mu300-sms 不可用' }], 'mu300-sms 不可用'], [[pages()[0], new Error('timed out')], '']]) {
            f.answers = answer.slice();
            await f.view.reload();
            await settle();
            assert.deepStrictEqual(shown(), before);
            assert.strictEqual(f.el('sms-fault').style.display, '');
            assert.strictEqual(f.el('sms-fault').textContent,
                ['短信列表读取失败，稍后自动重试。', '下面显示的是之前读到的内容。', why].filter(Boolean).join(' '));
        }
        // the next good answer takes the notice away
        f.answers = pages();
        await f.view.reload();
        assert.strictEqual(f.el('sms-fault').style.display, 'none');
        assert.deepStrictEqual(shown(), before);
        // nothing was ever read: no "pool is empty", and no "loading" for ever
        const g = fixture();
        g.el('sms-convs').innerHTML = '加载中…';
        g.answers = [new Error('timed out')];
        await g.view.reload();
        assert.strictEqual(g.el('sms-convs').textContent, '');
        assert.strictEqual(g.el('sms-fault').textContent, '短信列表读取失败，稍后自动重试。');
        // a pool that really is empty is still called empty
        g.answers = [list([])];
        await g.view.reload();
        assert(g.el('sms-convs').textContent.startsWith('池子是空的'));
        assert.strictEqual(g.el('sms-fault').style.display, 'none');
    },

    async 'a conversation that is gone leaves the pane'() {
        const f = fixture();
        f.answers = [list([msg(2, '10010'), msg(1, '10086')])];
        await f.view.reload();
        f.view.open('10010');
        assert.deepStrictEqual(bubbles(f), ['000002']);
        f.answers = [list([msg(1, '10086')])];
        await f.view.reload();
        assert.strictEqual(f.view.sel, null);
        assert.deepStrictEqual(bubbles(f), []);
        assert.strictEqual(f.el('sms-msgs').textContent, HINT);
        // the same when the pool was cleared
        f.view.open('10086');
        f.answers = [list([])];
        f.el('sms-clear').onclick();
        await settle();
        assert.strictEqual(f.view.sel, null);
        assert.strictEqual(f.el('sms-msgs').textContent, HINT);
        // a refused "clear" keeps the open conversation
        f.answers = [list([msg(1, '10086')])];
        await f.view.reload();
        f.view.open('10086');
        f.deleteReply = { ok: 0, error: 'refused' };
        f.answers = [list([msg(1, '10086')])];
        f.el('sms-clear').onclick();
        await settle();
        assert.deepStrictEqual(f.notes.pop(), ['删除失败: refused', 'error']);
        assert.strictEqual(f.view.sel, '10086');
        assert.deepStrictEqual(bubbles(f), ['000001']);
    }
};

(async () => {
    const failed = [];
    for (const [name, test] of Object.entries(tests)) {
        try { await test(); console.log('ok   ' + name); }
        catch (e) { failed.push(name); console.error('FAIL ' + name + '\n' + (e.stack || e)); }
    }
    if (failed.length) process.exitCode = 1;
    else console.log(`SMS page: ${Object.keys(tests).length} groups passed`);
})();
