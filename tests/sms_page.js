'use strict';
// The real SMS page (view/mu300/sms.js) with stand-in elements and RPC answers: what a refresh may change and what it
// may not, and the deletion of a whole conversation. No browser, device or network; every number is made up.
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
    const f = { elements: {}, answers: [], notes: [], slot: '0', choice: 'sim', asked: [], calls: [], toasts: [],
                alerts: [], questions: [] };
    const M = {
        translate: x => x, localize() {}, esc: String, busy(el, on) { el.busy = on; },
        toast(text, opts) {
            const t = { texts: [text], opts, open: true };
            f.toasts.push(t);
            return { update(x) { t.texts.push(x); }, close() { t.open = false; } };
        },
        selectedSlot: () => f.slot, resolveSelectedSlot: () => Promise.resolve(f.slot), slotName: s => 'SIM ' + (+s + 1),
        confirmBox: () => Promise.resolve(true), alertBox: (title, text) => { f.alerts.push([title, text]); },
        choiceBox: (title, text, choices) => {
            f.questions.push([title, text, Array.from(choices, c => c.value)]);
            return Promise.resolve(typeof f.choice === 'function' ? f.choice() : f.choice);
        },
        callSmsList: page => {
            const answer = f.answers.length ? f.answers.shift() : list([]);
            return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
        },
        callSmsShow: id => Promise.resolve({ ok: 1, text: 'from: x\n---\nbody of ' + id }),
        callSmsDel: (...a) => { f.calls.push(['one', ...a]); return Promise.resolve(f.deleteReply || { ok: 1 }); }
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

// A device with POOL ({slot: [message, ...]}, newest first) behind the page's four calls. f.many, if set, answers
// sms_delete_many itself (it is given the ids, a function that deletes, and the number of the call).
function device(pool) {
    const f = fixture();
    const mine = slot => pool[slot] || (pool[slot] = []);
    const remove = (slot, ids) => {
        const before = mine(slot).length;
        pool[slot] = mine(slot).filter(m => !ids.includes(m.id));
        return before - pool[slot].length;
    };
    f.pool = pool;
    f.M.callSmsList = (page, slot) => {
        f.asked.push([page, slot]);
        const all = mine(slot);
        return Promise.resolve(list(all.slice(page * 10 - 10, page * 10), { total: all.length, page,
            pages: Math.max(1, Math.ceil(all.length / 10)) }));
    };
    f.M.callSmsShow = (id, slot) => {
        const m = mine(slot).find(x => x.id === id);
        return Promise.resolve(m ? { ok: 1, text: `from: x\n---\nbody of ${id} on ${slot}` } : { ok: 0 });
    };
    f.M.callSmsThread = (id, slot) => {
        f.calls.push(['thread', id, slot]);
        if (f.noThread) return Promise.reject(new Error('timed out'));
        const first = id.split(',').map(x => mine(slot).find(m => m.id === x)).find(Boolean);
        if (!first) return Promise.resolve({ ok: 0, gone: 1, error: '这条短信已不在本地' });
        const address = first.full || first.peer;
        return Promise.resolve({ ok: 1, address, ids: mine(slot).filter(m => (m.full || m.peer) === address).map(m => m.id) });
    };
    f.M.callSmsDelMany = (ids, sim, slot) => {
        f.calls.push(['many', ids, sim, slot]);
        ids = ids.split(',');
        const n = f.calls.filter(c => c[0] === 'many').length;
        const drop = some => remove(slot, some);
        const answer = f.many && f.many(ids, drop, n);
        if (answer) return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
        const deleted = drop(ids);
        return Promise.resolve(done({ deleted, gone: ids.length - deleted }));
    };
    f.batches = () => f.calls.filter(c => c[0] === 'many').map(c => c[1].split(',').length);
    f.start = async peer => { await f.view.reload(); f.view.open(peer); await settle(); };
    return f;
}
const done = more => Object.assign({ ok: 1, deleted: 0, absent: 0, gone: 0, later: [], kept: [], stopped: '' }, more);
const keep = (ids, why) => ids.map(id => ({ id, why, error: 'in words' }));
const many = (n, peer, first = 1) => Array.from({ length: n }, (_, i) => msg(first + n - 1 - i, peer));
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

    async 'a reply goes to the whole number, or to none'() {
        const long = '10690123456789012345', cut = long.slice(0, 18), num = f => f.el('sms-num').value;
        const f = device({ 0: [msg(9, cut, { full: long }), msg(8, 'INFO12345'), msg(7, '+8613900000000'),
                               msg(6, '12345678901234567'), msg(5, '106901111111111111')] });
        await f.view.reload();
        // the list has 18 characters of it: nothing until the device has said the rest
        f.el('sms-num').value = '10086';
        f.view.open(cut);
        assert.strictEqual(num(f), '');
        await settle();
        assert.strictEqual(num(f), long);
        // exactly 18 digits are a whole number too
        f.view.open('106901111111111111');
        await settle();
        assert.strictEqual(num(f), '106901111111111111');
        f.calls = [];
        for (const [peer, want] of [['INFO12345', ''], ['+8613900000000', '+8613900000000'],
                                    ['12345678901234567', '12345678901234567']]) {
            f.view.open(peer);
            await settle();
            assert.strictEqual(num(f), want, peer);
        }
        assert.deepStrictEqual(f.calls, [], 'a number shown whole is not asked for');
        // typed while the answer is on its way
        f.view.open(cut);
        f.el('sms-num').value = '95588';
        await settle();
        assert.strictEqual(num(f), '95588');
        // another conversation was opened meanwhile, one without a number
        f.view.open(cut);
        f.view.open('INFO12345');
        await settle();
        assert.strictEqual(num(f), '');
        // a refresh with news while the answer is on its way changes nothing about it
        f.view.open(cut);
        f.pool[0].unshift(msg(10, '10086'));
        await f.view.reload();
        await settle();
        assert.strictEqual(num(f), long);
        // no answer
        f.noThread = true;
        f.view.open(cut);
        await settle();
        assert.strictEqual(num(f), '');
        // two numbers behind one title: the page does not choose
        const g = device({ 0: [msg(2, cut, { full: long }), msg(1, cut, { full: cut + '99' })] });
        await g.start(cut);
        assert.strictEqual(num(g), '');
    },

    async 'a list answer that arrives late is dropped'() {
        const f = fixture();
        const two = [msg(2, '10010'), msg(1, '10086')];
        let late;
        f.M.callSmsList = () => new Promise(resolve => { late = resolve; });
        const slow = f.view.reload();
        await settle();
        f.M.callSmsList = () => Promise.resolve(list([two[0]]));
        await f.view.reload();
        late(list(two));
        await slow;
        assert.deepStrictEqual(Object.keys(f.view.convs), ['10010'], 'the deleted message does not come back');
        // a late failure does not claim the newer answer failed either
        f.M.callSmsList = () => new Promise((resolve, reject) => { late = reject; });
        const failing = f.view.reload();
        await settle();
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
    },

    async 'the two cards are never mixed, although their ids repeat'() {
        const f = device({ 0: many(2, '10086'), 1: many(2, '10086') });
        await f.start('10086');
        assert.strictEqual(f.view.slot, '0');
        assert.strictEqual(f.view.cache['000002'], 'body of 000002 on 0');
        // the data card changes and the page follows it: same number, same ids, another card
        f.slot = '1';
        f.asked = [];
        await f.view.reload();
        await settle();
        assert.deepStrictEqual(f.asked, [[1, '1']]);
        assert.strictEqual(f.view.slot, '1');
        assert.strictEqual(f.view.cache['000002'], 'body of 000002 on 1');
        // changed again, but the list on the page is still the other card's: nothing is asked or deleted
        f.slot = '0';
        await f.view.delConversation();
        assert.deepStrictEqual([f.calls, f.questions], [[], []]);
        assert.deepStrictEqual(f.notes.pop(), ['删除失败: 查看卡槽已改变，请重新确认操作', 'error']);
        assert.deepStrictEqual([f.pool[0].length, f.pool[1].length], [2, 2]);
    },

    async 'a whole conversation goes in batches, and only what was there before the question'() {
        const f = device({ 0: [msg(90, '10010'), ...many(61, '10086')], 1: many(3, '10086') });
        const button = f.el('sms-delconv');
        await f.view.reload();
        assert.strictEqual(button.disabled, true, 'no conversation is open');
        assert.strictEqual(f.el('sms-peer').textContent, '未选择会话');
        await f.view.delConversation();
        assert.deepStrictEqual(f.calls, []);
        f.view.open('10086');
        assert.strictEqual(button.disabled, false);
        assert.strictEqual(f.el('sms-peer').textContent, '10086');
        // cancelled
        f.choice = null;
        await button.onclick();
        assert.deepStrictEqual(f.batches(), []);
        assert.strictEqual(button.disabled, false);
        // a message arrives while the question is open; the second click does nothing
        f.choice = () => { f.pool[0].unshift(msg(91, '10086')); return 'sim'; };
        f.questions = [];
        f.calls = [];
        const first = button.onclick(), second = button.onclick();
        assert.strictEqual(button.disabled, true);
        await Promise.all([first, second]);
        assert.deepStrictEqual(f.questions, [['删除整个会话', '完整号码: 10086\nSIM 1\n共 61 条短信，删除后不可恢复。',
                                              [null, 'local', 'sim']]]);
        assert.deepStrictEqual(f.batches(), [20, 20, 20, 1], 'beyond the 50 messages the page shows');
        assert(f.calls.filter(c => c[0] === 'many').every(c => c[2] === '1' && c[3] === '0'));
        assert.deepStrictEqual(f.pool[0].map(m => m.id), ['000091', '000090']);
        assert.strictEqual(f.pool[1].length, 3, 'the other card');
        const [bar, end] = f.toasts;
        assert.strictEqual(bar.opts.timeout, 0, 'the count stays visible');
        assert.deepStrictEqual(bar.texts.map(x => x.split(' · ')[1]), ['0/61', '20/61', '40/61', '60/61', '61/61']);
        assert.strictEqual(bar.open, false);
        assert.deepStrictEqual([end.texts, end.opts.type, f.alerts], [['已删除 61 条短信。'], 'success', []]);
        assert.strictEqual(button.disabled, false, 'the new message is a conversation of its own');
        assert.deepStrictEqual(bubbles(f), ['000091']);
        // local only
        f.choice = 'local';
        f.calls = [];
        await button.onclick();
        assert.deepStrictEqual(f.calls.filter(c => c[0] === 'many'), [['many', '000091', '0', '0']]);
        assert.deepStrictEqual(f.toasts.pop().texts, ['已删除 1 条短信（仅本地）。']);
        assert.strictEqual(button.disabled, true);
        assert.strictEqual(f.el('sms-msgs').textContent, HINT);
    },

    async 'two long numbers that look alike in the list'() {
        const a = '10690123456789012345', b = '10690123456789012399', cut = a.slice(0, 18);
        const f = device({ 0: [msg(3, cut, { full: b }), msg(2, cut, { full: a }), msg(1, cut, { full: b })] });
        await f.start(cut);
        await f.el('sms-delconv').onclick();
        assert.strictEqual(f.questions[0][1], `完整号码: ${b}\nSIM 1\n共 2 条短信，删除后不可恢复。\n` +
            '这里还显示着另一个号码的短信（前 18 位相同），它们不会被删除。');
        assert.deepStrictEqual(f.pool[0].map(m => m.full), [a]);
    },

    async 'what is kept is said, and only a channel that does not work ends it'() {
        const f = device({ 0: many(45, '10086') });
        await f.start('10086');
        f.many = (ids, drop, n) => {
            if (n === 1) {
                drop(ids.slice(2));
                return done({ deleted: 10, absent: 8,
                              kept: [...keep(ids.slice(0, 1), 'refused'), ...keep(ids.slice(1, 2), 'changed')] });
            }
            if (n === 2) {   // out of time
                drop(ids.slice(0, 5));
                return done({ deleted: 4, gone: 1, later: ids.slice(5) });
            }
        };
        await f.el('sms-delconv').onclick();
        assert.deepStrictEqual(f.batches(), [20, 20, 20]);
        assert.deepStrictEqual(f.calls.pop()[1].split(',').slice(0, 2), ['000020', '000019'], 'what was left comes first');
        assert.deepStrictEqual(f.pool[0].map(m => m.id), ['000045', '000044']);
        assert.deepStrictEqual(f.alerts, [['会话没有全部删除', ['已删除 42 条短信。', '其中 8 条 SIM 上没有，只删除了本地副本。',
            '有 1 条之前就已经不在了。', '保留 1 条：SIM 拒绝删除。', '保留 1 条：SIM 上的内容刚刚有变化，再删一次即可。'].join('\n')]]);
        assert.strictEqual(f.toasts.length, 1, 'no message of success');
        // busy in the second batch: the third is not sent, and everything untouched is counted
        for (const [why, text] of [['busy', '短信通道正忙，请稍后再试'], ['silent', '模组没有回应，请稍后再试'],
                                   ['unsure', '没能读全 SIM 上的短信，可以改选“仅删本地”'],
                                   ['mode', '收短信的设置没有切换成功，请再试一次']]) {
            const g = device({ 0: many(45, '10086') });
            await g.start('10086');
            g.many = (ids, drop, n) => {
                if (n === 2) { drop(ids.slice(0, 3)); return done({ deleted: 3, kept: keep(ids.slice(3), why), stopped: why }); }
            };
            await g.el('sms-delconv').onclick();
            assert.deepStrictEqual(g.batches(), [20, 20]);
            assert.deepStrictEqual(g.alerts, [['会话没有全部删除', `已删除 23 条短信。\n保留 22 条：${text}。`]]);
            assert.strictEqual(g.pool[0].length, 22);
            assert.deepStrictEqual(g.toasts[0].texts.at(-1).split(' · ')[1], '40/45');
            // and it can be asked again
            g.many = null;
            await g.el('sms-delconv').onclick();
            assert.strictEqual(g.pool[0].length, 0);
        }
        // the untouched ones get the reason that ended it, not the last one in the list
        const h = device({ 0: many(25, '10086') });
        await h.start('10086');
        h.many = ids => done({ kept: [...keep(ids.slice(0, 19), 'unsure'), ...keep(ids.slice(19), 'refused')], stopped: 'unsure' });
        await h.el('sms-delconv').onclick();
        assert.deepStrictEqual(h.alerts, [['会话没有全部删除',
            '保留 24 条：没能读全 SIM 上的短信，可以改选“仅删本地”。\n保留 1 条：SIM 拒绝删除。']]);
        // the device says no before it begins
        for (const [answer, text] of [[{ ok: 0, busy: 1, error: 'AT 通道正忙，命令未发出，请重试' }, '短信通道正忙，请稍后再试'],
                                      [{ ok: 0, error: '当前短信适配器不支持删除会话' }, '当前短信适配器不支持删除会话']]) {
            const g = device({ 0: many(3, '10086') });
            await g.start('10086');
            g.many = () => answer;
            await g.el('sms-delconv').onclick();
            assert.deepStrictEqual(g.alerts, [['会话没有全部删除', `保留 3 条：${text}。`]]);
        }
    },

    async 'a call without an answer is looked up, not called a failure'() {
        const slow = '设备没有及时回应，删除可能还在进行，列表会自动更新';
        for (const answer of [new Error('XHR request timed out'), {}]) {
            const f = device({ 0: many(45, '10086') });
            await f.start('10086');
            f.many = (ids, drop, n) => { if (n === 2) { drop(ids.slice(0, 15)); return answer; } };
            await f.el('sms-delconv').onclick();
            assert.deepStrictEqual(f.batches(), [20, 20], 'the device is still at it: nothing more is sent');
            assert.deepStrictEqual(f.alerts, [['会话没有全部删除', `已删除 35 条短信。\n保留 10 条：${slow}。`]]);
        }
        // the last batch finished although its answer was lost
        const g = device({ 0: many(3, '10086') });
        await g.start('10086');
        g.many = (ids, drop) => { drop(ids); return new Error('timed out'); };
        await g.el('sms-delconv').onclick();
        assert.deepStrictEqual([g.alerts, g.toasts.pop().texts], [[], ['已删除 3 条短信。']]);
        // nothing can be read either: no number is made up
        const h = device({ 0: many(3, '10086') });
        await h.start('10086');
        h.many = () => { h.noThread = true; return new Error('timed out'); };
        await h.el('sms-delconv').onclick();
        assert.deepStrictEqual(h.alerts, [['会话没有全部删除', '保留 3 条：设备没有回应，不知道已经删了多少，请等列表更新后核对。']]);
        // the question itself could not be prepared: nothing is asked or deleted, and the button works again
        const i = device({ 0: many(3, '10086') });
        await i.start('10086');
        i.noThread = true;
        await i.el('sms-delconv').onclick();
        assert.deepStrictEqual([i.questions, i.notes.pop()], [[], ['删除失败: timed out', 'error']]);
        assert.strictEqual(i.el('sms-delconv').disabled, false);
    },

    async 'another card or a closed page ends it after the running batch'() {
        const f = device({ 0: many(45, '10086'), 1: many(45, '10086') });
        await f.start('10086');
        f.many = (ids, drop, n) => { if (n === 1) f.slot = '1'; };
        await f.el('sms-delconv').onclick();
        assert.deepStrictEqual(f.batches(), [20]);
        assert.deepStrictEqual(f.alerts, [['会话没有全部删除', '已删除 20 条短信。\n保留 25 条：查看的卡已改变。']]);
        assert.deepStrictEqual([f.pool[0].length, f.pool[1].length], [25, 45]);
        const g = device({ 0: many(45, '10086') });
        await g.start('10086');
        g.many = (ids, drop, n) => { if (n === 1) g.el('sms-delconv').isConnected = false; };
        await g.el('sms-delconv').onclick();
        assert.deepStrictEqual([g.batches(), g.alerts, g.toasts.length, g.toasts[0].open], [[20], [], 1, false]);
    },

    async 'other deletions wait and say so'() {
        const f = device({ 0: many(3, '10086') });
        await f.start('10086');
        let answer;
        f.M.callSmsDelMany = () => new Promise(resolve => { answer = resolve; });
        const running = f.el('sms-delconv').onclick();
        await settle();
        f.view.delMsg('000001');
        f.el('sms-clear').onclick();
        await settle();
        assert.deepStrictEqual(f.notes, Array(2).fill(['正在删除会话，请保持页面打开', 'busy']));
        assert(!f.calls.some(c => c[0] === 'one'));
        answer(done({ deleted: 3 }));
        await running;
        f.view.delMsg('000001');
        await settle();
        assert.deepStrictEqual(f.calls.pop(), ['one', '000001', true]);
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
