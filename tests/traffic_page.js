// The traffic page while the accounting service does not answer: the real view, protection card, CSV card and common.js
// over a small DOM; only the RPCs are stand-ins. tests/traffic_slot_browser.py looks at the same in a browser.
'use strict';
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const RES = path.join(__dirname, '../openwrt/luci-app-mu300/htdocs/luci-static/resources');
const source = name => fs.readFileSync(path.join(RES, name + '.js'), 'utf8');
const settle = () => new Promise(resolve => setTimeout(resolve, 5));
const clone = value => JSON.parse(JSON.stringify(value));

// Every tag of an innerHTML becomes one element of a flat list: enough for these pages, which look elements up by id,
// by data-csv and by tag name.
class Element {
	constructor(tag, attributes) {
		Object.assign(this, {tagName: tag.toUpperCase(), attributes, inner: [], style: {}, textContent: '', value: '', checked: false, files: [], disabled: 'disabled' in attributes, hidden: 'hidden' in attributes});
		this.classList = {toggle() {}, add() {}, remove() {}, contains: () => false};
	}
	set innerHTML(html) {
		this.html = html;
		this.inner = [...html.replace(/<style>[\s\S]*?<\/style>/, '').matchAll(/<([a-z]\w*)((?:\s+[\w-]+(?:="[^"]*")?)*)\s*>/g)].map(m =>
			new Element(m[1], Object.fromEntries([...m[2].matchAll(/([\w-]+)(?:="([^"]*)")?/g)].map(a => [a[1], a[2] || '']))));
		for (const e of this.inner) e.owner = this;
	}
	get innerHTML() { return this.html || ''; }
	all() { return this.inner.flatMap(e => [e, ...e.all()]); }
	querySelectorAll(selector) {
		const id = /^#([\w-]+)$/.exec(selector), data = /^\[data-csv="(\w+)"\]$/.exec(selector), prefix = /^\[id\^="([\w-]+)"\]$/.exec(selector);
		const wanted = id ? e => e.attributes.id === id[1] : data ? e => e.attributes['data-csv'] === data[1] :
			prefix ? e => (e.attributes.id || '').startsWith(prefix[1]) : e => selector.split(',').includes(e.tagName.toLowerCase());
		assert(id || data || prefix || /^[a-z]+(,[a-z]+)*$/.test(selector), 'selector ' + selector);
		return this.all().filter(wanted);
	}
	querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
	closest(selector) { for (let e = this; e; e = e.owner) if ('#' + e.attributes.id === selector) return e; return null; }
	addEventListener(name, f) { (this.handlers ||= []).push(f); }
	type(text) { this.value = text; for (const f of this.handlers || []) f(); }
	click() { return this.disabled ? undefined : this.onclick(); }   // as a browser: a disabled button does nothing
}

const plan = slot => ({
	config: {plan_name: 'Plan ' + slot, monthly_gb: 300, daily_gb: 10, yearly_gb: 3000, yearly_start: '01-01', reset_day: 5, count_mode: 'total', device: ''},
	status: {slot, available: true, clock_ok: true, today_used: 2e9, month_used: 50e9, cycle_used: 40e9, monthly_limit: 300e9, remaining: 260e9, daily_limit: 10e9,
		yearly_limit: 3000e9, yearly_used: 90e9, yearly_remaining: 2910e9, cycle_start: '2026-12-05', cycle_end: '2027-01-05', year_start: '2026-01-01', year_end: '2027-01-01', device: 'sipa_eth0', updated_at: 1766700000},
	days: [{date: '2026-12-25', rx: 1e9, tx: 1e9}], months: [{date: '2026-12', rx: 4e10, tx: 1e10}], csv_backup: false});

async function open(reply) {
	const f = {reply, calls: [], plans: [plan(0), plan(1)], quota: {enabled: true, limit_gb: 280, yearly_cut: false}, runtime: {}};
	const storage = new Map([['mu300-view-choice', '0']]);
	const rpc = {declare: spec => (...args) => {
		const named = Object.fromEntries((spec.params || []).map((name, i) => [name, args[i]])), slot = Number(named.slot);
		f.calls.push([spec.method, clone(named)]);
		if (spec.method === 'traffic_get') {
			const answer = f.reply;
			return answer === 'reject' ? Promise.reject(new Error('XHR timeout')) : answer === 'wait' ? new Promise(resolve => f.late = () => resolve(clone(f.plans[slot]))) :
				Promise.resolve(answer === 'good' ? clone(f.plans[slot]) : clone(answer));
		}
		if (spec.method === 'traffic_policy_get') return Promise.resolve({ok: 1, slot, quota: clone(f.quota), schedule: {enabled: false, time: '07:00'}, runtime: clone(f.runtime)});
		if (spec.method === 'traffic_import') return Promise.resolve(named.confirm ? {ok: 1} : {ok: 1, preview: {source_slot: slot, days: 1, months: 1, conflicts: 0}});
		if (spec.method === 'traffic_set' && f.hold) return f.hold;
		if (spec.method === 'sim_get') return Promise.resolve({slots: 2, data_sim: 0});
		return Promise.resolve({ok: 1});
	}};
	const base = {extend: v => v}, L = {env: {lang: 'zh'}, resolveDefault: (p, d) => Promise.resolve(p).catch(() => d)};
	const document = {createElement: tag => new Element(tag, {})};
	const M = f.M = new Function('rpc', 'baseclass', 'L', 'sessionStorage', 'document', source('mu300/common'))(rpc, base, L, {getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v)}, document);
	// no Chinese text without its English and Turkish
	const words = f.words = new Set(), translate = M.translate;
	M.translate = text => { words.add(text); return translate(text); };
	for (const name of ['injectCss', 'localizeMenu', 'localize', 'simSelector', 'busy']) M[name] = () => {};
	f.toasts = []; M.toast = text => { f.toasts.push(text); return {update: t => f.toasts.push(t), close() {}}; }; M.confirmBox = () => Promise.resolve(true);
	const load = (name, ...rest) => new Function('baseclass', 'rpc', source(name))(base, rpc, ...rest);
	const v = f.v = new Function('view', 'poll', 'M', 'L', 'TrafficCsv', 'TrafficControls', 'document', source('view/mu300/traffic'))(
		base, {add() {}, remove() {}}, M, L, load('mu300/traffic-csv'), load('mu300/traffic-controls'), document);
	f.view = slot => storage.set('mu300-view-choice', String(slot));
	f.poll = async answer => { if (answer) f.reply = answer; await v.refresh(); await settle(); };
	f.text = name => v.q(name).textContent; f.state = () => v.root.querySelector('#mud-tr-controls').querySelector('#mud-quota-state').textContent;
	f.sent = () => f.calls.filter(c => c[0] === 'traffic_set' || c[0] === 'traffic_clear').map(c => [c[0], c[1].slot]);
	f.editable = () => !v.q('save').disabled && !v.q('clear').disabled; f.locked = () => v.q('save').disabled && v.q('clear').disabled;
	v.render(await v.load()); await settle();
	return f;
}
const DOWN = '流量统计服务暂不可用', OLD = '流量统计服务暂不可用，显示的是上次读到的数据', NO_CLOCK = '系统时间尚未同步';
const SHOWN = ['remaining', 'plan-name', 'quota', 'daily', 'today', 'month', 'cycle', 'cycle-date', 'reset', 'updated', 'other'];
const FAILURES = {rejected: 'reject', empty: {}, error: {error: 'traffic_unavailable'}, 'an error beside data': {...plan(0), error: 'traffic_unavailable'}, 'no counters': {config: plan(0).config}, 'no settings': {status: plan(0).status}};

function nothing_known(f, name) {
	for (const key of ['remaining', 'plan-name', 'today', 'month', 'cycle', 'cycle-date']) assert.equal(f.text(key), '--', name + ': ' + key);
	assert.equal(f.text('quota'), '每周期额度：--', name); assert.equal(f.text('daily'), '每日参考额度：--', name);
	assert(!f.v.q('days').innerHTML.includes('暂无统计记录') && !f.v.q('months').innerHTML.includes('暂无统计记录'), name);
	assert(f.locked(), name + ': nothing to save or clear');
}

(async () => {
	// one read without an answer: the page of the same card stays as it was and says why
	for (const [name, failure] of Object.entries(FAILURES)) {
		const f = await open('good'), before = SHOWN.map(f.text), days = f.v.q('days').innerHTML;
		assert.equal(f.text('remaining'), '260 GB'); assert.equal(f.text('warning'), ''); assert.equal(f.state(), '正常'); assert(f.editable());
		await f.poll(failure);
		assert.deepEqual(SHOWN.map(f.text), before, name); assert.equal(f.v.q('days').innerHTML, days, name);
		assert.equal(f.text('warning'), OLD, name); assert.equal(f.state(), DOWN, name);
		assert(f.editable(), name + ': the settings shown are still those of this card');
		await f.poll(); assert.equal(f.text('warning'), OLD, name + ': as long as it lasts');
		await f.poll('good'); assert.equal(f.text('warning'), '', name); assert.equal(f.state(), '正常', name);
		// the year picked with the switch is no exception
		f.v._period = 'year'; f.v.paint(); assert.equal(f.text('quota'), '年度额度：3 TB');
		await f.poll(failure); assert.equal(f.text('quota'), '年度额度：3 TB', name); assert.equal(f.text('remaining'), '2.91 TB', name);
	}
	{	// what is being typed stays through a failure and is saved on its card
		const f = await open('good'); f.v.q('plan_name').type('typing'); await f.poll('reject'); await f.poll('good');
		assert.equal(f.v.q('plan_name').value, 'typing'); await f.poll('reject'); f.v.q('save').click(); await settle();
		assert.deepEqual(f.sent(), [['traffic_set', '0']]);
	}
	{	// a real "no limit" is still called that
		const f = await open('good'); Object.assign(f.plans[0].status, {monthly_limit: 0, remaining: null, daily_limit: 0, yearly_limit: 0, yearly_remaining: null});
		f.plans[0].config.plan_name = ''; f.plans[0].days = []; await f.poll();
		assert.equal(f.text('remaining'), '不限量'); assert.equal(f.text('quota'), '每周期额度：不限量'); assert.equal(f.text('daily'), '每日参考额度：不限量');
		assert.equal(f.text('plan-name'), '未设置套餐名称'); assert(f.v.q('days').innerHTML.includes('暂无统计记录'));
	}
	// no answer since the page was opened, or since the other card was chosen: nothing is claimed and nothing is sent
	for (const [name, failure] of Object.entries(FAILURES)) {
		const f = await open(failure); nothing_known(f, name); assert.equal(f.text('warning'), DOWN, name); assert.equal(f.state(), DOWN, name);
		f.v.q('monthly_gb').type('5'); f.v.q('save').click(); f.v.q('clear').click(); f.v.q('save').onclick(); f.v.q('clear').onclick(); await settle();
		assert.deepEqual(f.sent(), [], name);
		const later = f.poll('wait'); assert.equal(f.text('warning'), DOWN, name + ': the next question is no answer'); f.late(); await later;
		assert.equal(f.text('remaining'), '260 GB', name); assert.equal(f.v.q('monthly_gb').value, 300, name); assert(f.editable(), name);
		f.view(1); await f.poll(failure); nothing_known(f, name + ', other card'); assert.equal(f.v.q('plan_name').value, '', name); assert.equal(f.text('warning'), DOWN, name);
		f.v.q('save').onclick(); await settle(); assert.deepEqual(f.sent(), [], name);
		await f.poll('good'); assert.equal(f.v.q('plan_name').value, 'Plan 1', name); assert(f.editable(), name);
	}
	{	// while the answer for another card is on its way the page knows nothing yet, and says no more than that
		const f = await open('good'); f.view(1); const later = f.poll('wait'); await settle();
		nothing_known(f, 'on its way'); assert.equal(f.text('warning'), ''); assert.equal(f.state(), '--');
		f.late(); await later; assert.equal(f.text('plan-name'), 'Plan 1'); assert(f.editable());
		// one card's failure is not the other card's
		await f.poll('reject'); assert.equal(f.text('warning'), OLD); f.view(0); const back = f.poll('wait'); await settle(); assert.equal(f.text('warning'), ''); f.late(); await back;
	}
	{	// the protection card: the clock is judged by what the device says, and a cut that holds stays named
		const f = await open('good'); f.plans[0].status.clock_ok = false; await f.poll(); assert.equal(f.state(), NO_CLOCK); assert(f.text('warning').includes(NO_CLOCK));
		Object.assign(f.plans[0].status, {clock_ok: true, cycle_used: 290e9}); f.runtime = {active_slot: 0, blocked: true}; await f.poll(); assert.equal(f.state(), 'WAN 已停用');
		await f.poll('reject'); assert.equal(f.state(), 'WAN 已停用');
		// the cut came after the last figures, or the page never got any; the other card is not cut
		const g = await open('good'); g.runtime = {active_slot: 0, blocked: true}; await g.poll('reject'); assert.equal(g.state(), 'WAN 已停用');
		const h = await open('reject'); h.runtime = {active_slot: 0, blocked: true}; await h.poll(); assert.equal(h.state(), 'WAN 已停用');
		h.view(1); await h.poll(); assert.equal(h.state(), DOWN);
		f.quota.enabled = false; await f.poll(); assert.equal(f.state(), '未启用');
	}
	{	// Save and Clear are back with the restored CSV, not with the next poll
		const f = await open('good'), box = f.v.q('csv'), item = name => box.querySelector('[data-csv="' + name + '"]');
		item('file').files = [{size: 10, text: () => Promise.resolve('csv')}]; item('file').onchange(); item('mode').value = 'merge';
		const done = item('restore').click(); await done; assert(f.toasts.includes('流量记录已恢复'), f.toasts.join()); assert(f.editable());
	}
	{	// an operation that ends without the settings of the card leaves the two buttons off
		const f = await open('reject'); f.v.q('export').click(); assert(f.locked()); await settle(); assert(!f.v.q('export').disabled); assert(f.locked());
		// off while it is saved, also when the page is drawn again; on right afterwards, before the next answer
		await f.poll('good'); assert(f.editable()); f.hold = new Promise(resolve => f.go = resolve); f.v.q('save').click(); await settle();
		assert(f.locked(), 'while saving'); f.v.paint(); assert(f.locked(), 'while saving, drawn again');
		f.reply = 'wait'; f.go({ok: 1}); await settle(); assert.deepEqual(f.sent(), [['traffic_set', '0']]); assert(f.editable()); f.late(); await settle(); assert(f.editable());
		// the texts of both places, in the three languages
		const M = f.M; for (const lang of ['en', 'tr']) {
			const other = new Function('rpc', 'baseclass', 'L', source('mu300/common'))({declare: () => () => {}}, {extend: v => v}, {env: {lang}});
			for (const text of [...f.words, OLD]) assert(!/[\u3400-\u9fff]/.test(other.translate(text)), lang + ': ' + text);
		}
		assert.equal(M.translate(OLD), OLD);
	}
	console.log('PASS the traffic page without an answer');
})().catch(e => { console.error(e); process.exit(1); });
