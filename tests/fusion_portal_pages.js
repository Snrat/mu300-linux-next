#!/usr/bin/env node
// The modules of the sign-in back-office with a small DOM and the mock bus, in every language: what is sent to the bus,
// what the page makes of the answers, the CSV, the texts. Any use of HTML from a string throws here.
'use strict';
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const Mock = require('./fixtures/fusion_portal_mock.js');
const APP = path.join(__dirname, '../openwrt/luci-app-fusion-portal/htdocs/luci-static/resources'), SHARED = path.join(__dirname, '../openwrt/luci-app-mu300/htdocs/luci-static/resources');

class Node {
	constructor(tag, text) {
		Object.assign(this, {tagName: String(tag || '#text').toUpperCase(), childNodes: [], attributes: {}, handlers: {}, hidden: false, disabled: false, checked: false, text: text == null ? '' : String(text), parentNode: null, style: {}});
		this.classList = {contains: c => this.className.split(' ').includes(c), add: c => { if (!this.classList.contains(c)) this.className = (this.className + ' ' + c).trim(); }, remove: c => { this.className = this.className.split(' ').filter(x => x !== c).join(' '); },
			toggle: (c, on) => on ? this.classList.add(c) : this.classList.remove(c)};
		this._value = null;
	}
	get className() { return this.attributes.class || ''; } set className(v) { this.attributes.class = v; }
	get id() { return this.attributes.id || ''; } set id(v) { this.attributes.id = v; }
	get children() { return this.childNodes.filter(n => n.tagName !== '#TEXT'); }
	get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
	get value() { return this._value != null ? this._value : this.tagName === 'SELECT' ? (this.children[0] || {value: ''}).value : ''; } set value(v) { this._value = String(v); }
	get textContent() { return this.text + this.childNodes.map(n => n.textContent).join(''); }
	set textContent(v) { this.childNodes = []; this.text = v == null ? '' : String(v); }
	set innerHTML(_) { throw new Error('HTML from a string'); }
	set outerHTML(_) { throw new Error('HTML from a string'); }
	insertAdjacentHTML() { throw new Error('HTML from a string'); }
	append(...nodes) { for (const n of nodes) { const node = n instanceof Node ? n : new Node(null, n); node.remove(); node.parentNode = this; this.childNodes.push(node); } }
	appendChild(n) { this.append(n); return n; }
	replaceChildren(...nodes) { this.childNodes = []; this.text = ''; this.append(...nodes); }
	remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter(n => n !== this); this.parentNode = null; }
	setAttribute(k, v) { this.attributes[k] = String(v); } getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; } removeAttribute(k) { delete this.attributes[k]; }
	addEventListener(name, f) { (this.handlers[name] ||= []).push(f); } removeEventListener() {}
	get isConnected() { for (let n = this; n; n = n.parentNode) if (n === document.body) return true; return false; }
	get offsetParent() { return this.parentNode; }
	contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
	focus() { document.activeElement = this; } select() {} scrollIntoView() {} click() { return this.fire('click'); }
	fire(name, event) { return Promise.all((this.handlers[name] || []).map(f => f({preventDefault() {}, stopPropagation() {}, target: this, ...event}))); }
	all(test, out = []) { for (const c of this.childNodes) { if (test(c)) out.push(c); c.all(test, out); } return out; }
	querySelectorAll(selector) {
		const tests = selector.split(',').map(one => one.trim().split(/\s+/).pop()).map(one => {
			const m = /^([a-z0-9]*)((?:\.[\w-]+)*)(?:\[([\w-]+)(?:="?([^"\]]*)"?)?\])?$/.exec(one);
			if (!m) throw new Error('selector ' + selector);
			return n => (!m[1] || n.tagName === m[1].toUpperCase()) && m[2].split('.').filter(Boolean).every(c => n.classList.contains(c)) && (!m[3] || (m[4] == null ? n.getAttribute(m[3]) != null : n.getAttribute(m[3]) === m[4]));
		});
		return this.all(n => n.tagName !== '#TEXT' && tests.some(t => t(n)));
	}
	querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
const document = {body: new Node('body'), head: new Node('head'), documentElement: new Node('html'), activeElement: null, hidden: false, createElement: tag => new Node(tag), createElementNS: (space, tag) => { assert.equal(space, 'http://www.w3.org/2000/svg'); return new Node(tag); }, createTextNode: text => new Node(null, text),
	getElementById: id => document.body.all(n => n.id === id)[0] || document.head.all(n => n.id === id)[0] || null, querySelector: s => document.body.querySelector(s), addEventListener() {}, removeEventListener() {}};
const L = {env: {lang: 'zh-cn'}, url: (...parts) => '/cgi-bin/luci/' + parts.join('/')}, toasts = [], downloads = [];
const window = {location: {hostname: '192.168.77.1', hash: ''}, history: {replaceState() {}}, addEventListener() {}, removeEventListener() {}, crypto: globalThis.crypto, isSecureContext: false};
class Blob { constructor(parts) { this.text = parts.join(''); } }
const URL = {createObjectURL: blob => { downloads.push(blob.text); return 'blob:'; }, revokeObjectURL() {}};
// what the pages may use of the shared helper; anything else is undefined here and throws
const M = {injectCss() {}, localizeMenu() {}, busy() {}, fmtTrafficBytes: n => n + ' B', toast(text, opts) {
	assert.equal(text, '', 'a text must not go through the dictionary of the other pages');
	let box = document.getElementById('mud-toasts');
	if (!box) { box = new Node('div'); box.id = 'mud-toasts'; document.body.append(box); }
	const t = new Node('div'); t.append(new Node('i'), new Node('span')); box.append(t); toasts.push([opts.type, t]); return {};
}};
let mock = Mock.create();
function modules() {
	const base = {extend: x => x}, loaded = {}, builtin = {baseclass: base, view: base, 'mu300.common': M, 'mu300.refresh': {poll: () => () => {}}, fs: {exec_direct: () => Promise.resolve({remote_addr: '192.168.77.160'})},
		rpc: {declare: spec => async (...args) => {
			const named = {}; (spec.params || []).forEach((n, i) => { named[n] = args[i]; });
			let reply; try { reply = mock.call(spec.object, spec.method, named); } catch (e) { throw e.code === 'missing' ? new Error('RPC call failed with error -32000: Object not found') : e; }
			for (const key in spec.expect || {}) if (key) reply = reply[key];
			return reply;
		}}};
	const globals = {L, document, window, navigator: {language: 'en'}, Node, Blob, URL, setTimeout, clearTimeout};
	return function load(name) {
		if (builtin[name]) return builtin[name];
		if (loaded[name]) return loaded[name];
		const source = fs.readFileSync(path.join(APP, name.replace(/\./g, '/') + '.js'), 'utf8'), deps = {};
		for (const m of source.matchAll(/^'require ([\w.-]+)(?: as (\w+))?';$/mg)) deps[m[2] || m[1].split('.').pop()] = load(m[1]);
		const all = {...globals, ...deps};
		return loaded[name] = new Function(...Object.keys(all), source)(...Object.values(all));
	};
}
const load = modules(), I = load('fusion-portal.i18n'), A = load('fusion-portal.api'), C = load('fusion-portal.csv'), P = load('fusion-portal.common'), Accounts = load('fusion-portal.accounts'), Overview = load('fusion-portal.overview'), Log = load('fusion-portal.log');
const sent = (object, method) => mock.calls.filter(c => c[0] === object && (!method || c[1] === method));
const wait = ms => new Promise(r => setTimeout(r, ms));
async function code(promise) { try { await promise; } catch (e) { return e.code || e.message; } return null; }

function texts() {
	const slots = s => [...s.matchAll(/\{\w+\}/g)].map(m => m[0]).sort().join();
	for (const [key, row] of [...Object.entries(I.rows), ...Object.entries(I.errors)]) {
		assert.equal(row.length, 3, key);
		assert.ok(row.every(x => typeof x === 'string' && x.trim() === x && x), key);
		assert.equal(slots(row[0]), slots(row[1]), key); assert.equal(slots(row[0]), slots(row[2]), key);
		assert.ok(!/[\u4e00-\u9fff]/.test(row[1] + row[2]), key + ' is not translated');
	}
	assert.equal(I.t('no_such_text'), 'no_such_text'); assert.equal(I.t('constructor'), 'constructor');
	assert.equal(I.fill('{a} {b}', {a: '{b}', b: 'x'}), '{b} x', 'a value is not searched for slots');
	for (const [tag, want] of [['zh-cn', 'zh'], ['zh_Hant', 'zh'], ['tr', 'tr'], ['de', 'en'], ['', 'en']]) { L.env.lang = tag; assert.equal(I.lang(), want, tag); }
	L.env.lang = 'en';
	assert.equal(I.error({code: 'value', vars: {field: 'data'}}), 'A value is missing or out of range: Data allowance');
	assert.equal(I.error({code: 'something_new'}), 'It did not work (something_new)');
	assert.equal(I.error(new Error('boom')), 'It did not work (boom)');
}
function csv() {
	const rows = [['=1+1', '+49', '-1', '@x', "'=y", "''-z", 'a,b', 'a;b', 'say "hi"', 'two\nlines', ' edge ', '前台', '', 5, -5]];
	const text = C.write(rows[0].map((_, i) => 'c' + i), rows);
	assert.ok(text.startsWith('\ufeff'));
	assert.deepEqual(C.parse(text)[1], rows[0].map(String));
	// nothing a spreadsheet would run: no cell of the raw file starts with one of its signs
	assert.ok(!/(^|,)"?[=+@]/m.test(text.slice(1)), text);
	assert.deepEqual(C.parse('name;data\r\n"a;1";2\r\n\r\nb;3'), [['name', 'data'], ['a;1', '2'], ['b', '3']]);
	assert.deepEqual(C.parse('a,b\n1,\n'), [['a', 'b'], ['1', '']]);
	assert.equal(C.parse('a,"b\nc'), null);
}
function imports() {
	L.env.lang = 'en';
	const read = (text, known = ['anna']) => Accounts.readImport(text, known);
	let r = read('\ufeffName,Enabled,Valid_until,Session_minutes,Data_mb,Down_kbit,Up_kbit,Devices,Manage\r\nanna,0,2027-01-31,60,100,64,0,3,yes\r\nneu,,,,,,,,\r\n');
	assert.deepEqual(r.problems, []);
	assert.deepEqual(r.rows[0], {line: 2, fresh: false, values: {name: 'anna', enabled: false, manage: true, time: 60, data: 100, down: 64, up: 0, devices: 3, valid_until: '2027-01-31'}});
	assert.deepEqual(r.rows[1].values, {name: 'neu', time: 0, data: 0, down: 0, up: 0, devices: 0, valid_until: null}); assert.ok(r.rows[1].fresh);
	// a column that is missing leaves that setting alone
	assert.deepEqual(read('name\nanna').rows[0].values, {name: 'anna'});
	r = read('name,data_mb,down_kbit,valid_until,manage\na,-1,,,\nb,1.5,,,\nc,99999999999,,,\nd,,63,,\ne,,,2027-02-30,\nf,,,,maybe\n__proto__,1,,,\n__proto__,1,,,\n,1,,,\n' + 'x'.repeat(33) + ',1,,,');
	assert.deepEqual(r.rows.map(x => x.values.name), ['__proto__']);
	assert.deepEqual(r.problems, ['line 2: data_mb', 'line 3: data_mb', 'line 4: data_mb', 'line 5: down_kbit', 'line 6: valid_until', 'line 7: manage', 'line 9: listed twice: __proto__', 'line 10: name', 'line 11: name']);
	assert.equal(read('user,data\nx,1').problems.length, 1); assert.equal(read('').problems.length, 1); assert.equal(read('name,"').problems.length, 1);
	const seen = new Set(Array.from({length: 300}, () => Accounts.password())), letters = new Set([...seen].join(''));
	assert.equal(seen.size, 300);
	for (const p of seen) assert.match(p, /^[a-km-np-zA-HJ-NP-Z2-9]{10}$/);
	assert.ok(letters.size > 50);
}
function rules() {
	for (const [name, good] of [['a', 1], ['前台 小王', 1], ['x'.repeat(32), 1], ['x'.repeat(33), 0], ['字'.repeat(21), 1], ['字'.repeat(22), 0], [' a', 0], ['a ', 0], ['', 0], ['a\nb', 0], ['a\u007f', 0], ['😀'.repeat(16), 1]]) assert.equal(A.goodName(name), !!good, name);
	for (const [p, good] of [['12345678', 1], ['1234567', 0], ['x'.repeat(128), 1], ['ü'.repeat(65), 0], ['1234\t5678', 0]]) assert.equal(A.goodPassword(p), !!good, p);
	for (const [d, good] of [['2027-01-31', 1], ['2027-02-29', 0], ['2028-02-29', 1], ['1999-01-01', 0], ['2027-1-1', 0], ['x', 0]]) assert.equal(A.goodDate(d), !!good, d);
	for (const [m, want] of [['4E-00-00-00-00-33', '4e:00:00:00:00:33'], ['4e0000000033', '4e:00:00:00:00:33'], ['01:00:00:00:00:01', null], ['00:00:00:00:00:00', null], ['4e:00:00:00:00', null], ['zz:00:00:00:00:01', null], ['4e:00:00:00:00:33:44', null]]) assert.equal(A.mac(m), want, m);
}
async function api() {
	mock = Mock.create('default', 1);
	const s = await A.settings();
	assert.deepEqual([s.guest, s.enabled, s.guest_time, s.exempt_ports, s.trusted], [true, true, 10080, ['eth9'], [{section: 'cfg0a', mac: '4e:00:00:00:00:0a', name: 'TV'}]]);
	// the settings file is never read as a whole: it holds the password hashes
	assert.ok(sent('uci', 'get').every(c => c[2].section === 'main' || c[2].type === 'trusted'));
	await A.save({guest: false, guest_time: 30, title: 'x', exempt_ports: []});
	assert.deepEqual(sent('uci', 'set')[0][2], {config: 'fusion_portal', section: 'main', values: {guest: '0', guest_time: '30', title: 'x', exempt_port: []}});
	assert.deepEqual(sent('uci', 'commit').map(c => c[2]), [{config: 'fusion_portal'}]);
	assert.equal(sent('fusion.portal', 'status').length, 2, 'saved is said when the daemon has read it, not before');
	assert.deepEqual([...new Set(sent('uci').map(c => c[1]))].sort(), ['commit', 'get', 'set'], 'LuCI\'s Apply would carry out what others left staged');
	// remember is reported as off while strict is off: saving must not wait for it
	await A.save({strict: false, remember: true});
	await A.save({}, {trust: {mac: '4e:00:00:00:00:44', name: 'x'}, isolate: {hotspots: [{section: 'a', isolate: false}, {section: 'b', isolate: true}, {isolate: false}], on: true}, lost: true});
	assert.deepEqual(sent('uci', 'set').slice(2).map(c => c[2]), [{config: 'wireless', section: 'a', values: {isolate: '1'}}]);
	assert.equal(mock.trusted.length, 2); assert.equal(mock.wifi.isolate, true);
	await A.distrust('cfg0a'); assert.equal(mock.trusted.length, 1);
	mock = Mock.create('staged');
	assert.equal(await code(A.save({strict: true}, {isolate: {hotspots: [{section: 'a', isolate: false}], on: true}})), 'wireless_staged');
	assert.equal(sent('uci', 'set').length + sent('uci', 'commit').length, 0, 'nothing is stored when the page says no');
	// half a change is no change: the next save must not store what this one left behind
	mock = Mock.create('readonly');
	assert.match(await code(A.save({enabled: false}, {isolate: {hotspots: [{section: 'a', isolate: false}], on: true}})), /ubus code 4/);
	assert.deepEqual([mock.staged.fusion_portal.length, mock.staged.wireless.length, mock.main.enabled], [0, 0, '1']);
	mock = Mock.create('default');
	assert.equal(await code(A.disconnect('4e:00:00:00:00:99')), 'device');
	assert.equal(await code(A.accountSet({name: 'anna'}, 'password')), 'exists');
	await A.accountSet({name: 'anna', enabled: false});
	assert.deepEqual(sent('fusion.portal', 'account_set')[1][2], {name: 'anna', enabled: false}, 'only what was given travels');
	assert.equal((await A.accountsCreate({count: 120, prefix: 'g', valid_until: null, time: 60, data: 0, down: 0, up: 0, devices: 0}))[0].name, 'g001');
	assert.equal((await A.ports(true)).client.ip, '192.168.77.160');
	mock = Mock.create('offline');
	assert.equal(await code(A.status()), 'unavailable'); assert.equal(A.offline().enabled, false);
	assert.equal(A.pageUrl(), 'http://192.168.77.1:8880/');
	// behind the gate: said as what it is, not as a service that does not run
	mock = Mock.create('default'); mock.broken = true;
	assert.equal(await code(A.status()), 'unreachable'); assert.equal(await code(A.settings()), 'unreachable'); assert.equal(await code(A.disconnect('4e:00:00:00:00:01')), 'unreachable');
	assert.throws(() => A.offline(Object.assign(new Error(), {code: 'unreachable'})), {code: 'unreachable'}); assert.equal(A.offline(Object.assign(new Error(), {code: 'unavailable'})).offline, true);
}
function wording() {
	// the daemon's contract: every code it can send has a text in every language
	const w = {warnings: ['rules', 'lan_input', 'nobody', 'hotspot_open', 'strict_open', 'strict_events', 'no_way_in', 'default_password', 'no_isolation', 'strict_trusted', 'clock'], page_port: 8880, catch_port: 8881, trusted: 1};
	const events = {login: 'password guest token manage', end: 'logout time data admin account expired blocked replaced reconnect link limit restart off', refused: 'password wait busy devices data expired blocked again manage strict internal',
		admin: 'extend block unblock account_new account_set account_delete account_password reset_use revoke clear_log on off'};
	for (const lang of ['zh-cn', 'en', 'tr']) {
		L.env.lang = lang;
		for (const x of Overview.warnings(w)) assert.ok(x.text.length > 12 && !/warn_|\{/.test(x.text), x.code);
		for (const event in events) for (const reason of events[event].split(' ')) assert.ok(!/ev_|: /.test(Log.what({event, reason})), event + ' ' + reason);
		for (const c of ['device', 'name', 'exists', 'value', 'store', 'internal', 'off', 'unavailable', 'slow', 'wireless_staged']) assert.ok(I.error({code: c, vars: {field: 'x'}}).indexOf(I.errors.unknown[0]) !== 0 || c === 'internal', c);
	}
	L.env.lang = 'en';
	assert.deepEqual(Overview.warnings({warnings: ['brand_new', 'constructor']}).map(x => [x.kind, x.text]), [['warn', 'brand_new'], ['warn', 'constructor']]);
	assert.equal(Log.what({event: 'refused', reason: 'password', count: 3}), 'Wrong name or password × 3'); assert.equal(Log.what({event: 'login', reason: 'fingerprint'}), 'login: fingerprint');
	assert.match(Overview.warnings({warnings: ['rules'], gate: 'on', error: 'x'})[0].text, /still have to sign in[^]*\nx$/); assert.match(Overview.warnings({warnings: ['rules'], gate: 'error'})[0].text, /the hotspot is open/);
	assert.deepEqual([{offline: true}, {}, {enabled: true, gate: 'error'}, {enabled: true, gate: 'on'}, {enabled: true, gate: 'on', strict: true}].map(s => Overview.stateText(s)[0]), ['state_offline', 'state_off', 'state_failed', 'state_on', 'state_on']);
	assert.equal(P.duration(null), '-'); assert.equal(P.duration(59), '59 s'); assert.equal(P.duration(3600), '1 h'); assert.equal(P.duration(7170), '2 h'); assert.equal(P.duration(90061), '1 day 1 h'); assert.equal(P.duration(2592000), '30 days');
	assert.equal(P.rate(0), 'No limit'); assert.equal(P.rate(64), '64 kbps'); assert.equal(P.rate(2500), '2.5 Mbps'); assert.equal(P.rate(20000), '20 Mbps');
	assert.equal(P.bytes(null), '-'); assert.equal(P.bytes(0), '0 B');
}
// every tab in every language, with people whose names are HTML
async function pages() {
	const View = load('view.fusion-portal.main');
	for (const lang of ['zh-cn', 'en', 'tr']) for (const scenario of Mock.SCENARIOS) {
		L.env.lang = lang; mock = Mock.create(scenario); document.body.replaceChildren(); window.location.hash = '#accounts';
		const view = {...View}, root = await view.render(await view.load());
		document.body.append(root);
		const tab = name => root.all(n => n.id === 'fp-tab-' + name)[0], panel = name => root.all(n => n.id === 'fp-panel-' + name)[0];
		assert.equal(tab('accounts').getAttribute('aria-selected'), 'true', 'the tab of the address');
		for (const name of ['overview', 'devices', 'accounts', 'guests', 'log', 'page', 'settings']) {
			await tab(name).click(); await wait(1);
			const text = panel(name).textContent;
			assert.equal(root.all(n => n.getAttribute && n.getAttribute('role') === 'tabpanel' && !n.hidden).length, 1);
			assert.ok(!/undefined|NaN|\[object|\{\w+\}|(warn|ev|port|kind|go|tab)_[a-z]/.test(text), [lang, scenario, name, text].join(' '));
			if (scenario === 'hostile' && ['devices', 'log', 'settings', 'page'].includes(name)) assert.ok(text.includes(Mock.HOSTILE), name);
		}
		if (scenario === 'hostile') assert.equal(root.all(n => ['IMG', 'SCRIPT'].includes(n.tagName)).length, 0);
		view.unload();
	}
}
/* The administrator's own device: what would cut it off is asked first, and nothing is said that is not so. */
async function open(scenario, name, prepare) {
	const View = load('view.fusion-portal.main');
	L.env.lang = 'en'; mock = Mock.create(scenario); if (prepare) prepare(mock); document.body.replaceChildren(); window.location.hash = name === 'page' ? '#guests' : '#page';
	const view = {...View}, root = await view.render(await view.load());
	document.body.append(root); root.all(n => n.id === 'fp-tab-' + name)[0].click(); await wait(5);
	const panel = () => root.all(n => n.id === 'fp-panel-' + name)[0], dialog = () => document.body.querySelector('.fp-dialog');
	const find = (where, text, tag) => where.all(n => (tag || ['BUTTON', 'A']).includes(n.tagName) && n.textContent === text)[0];
	return {view, root, panel, dialog, find, tab: async other => { root.all(n => n.id === 'fp-tab-' + other)[0].click(); await wait(5); },
		press: async (where, text) => { find(where, text).click(); await wait(5); }, tick: async (where, text, on) => {
			const input = where.all(n => n.tagName === 'LABEL' && n.textContent === text)[0].querySelector('input'); input.checked = on; await input.fire('change'); await where.fire('change'); await wait(5); return input; },
		submit: async form => { await form.fire('submit'); await wait(5); }, boxes: () => dialog().querySelectorAll('input').map(i => i.checked)};
}
async function own() {
	const stored = () => sent('uci', 'commit').length;
	const turnOn = async scenario => { const p = await open(scenario, 'overview'), s = p.panel().all(n => n.getAttribute && n.getAttribute('role') === 'switch')[0]; s.checked = true; s.fire('change'); await wait(10); return p; };
	// only this phone and the default password: the exemption is offered ticked, with or without a computer on the cable
	for (const scenario of ['weak', 'lockout']) {
		const p = await turnOn(scenario), notice = () => p.dialog().all(n => n.className && n.className.startsWith('fp-notice') && n.textContent.includes('exempt this device'))[0];
		assert.deepEqual(p.boxes(), [true, true], scenario); assert.equal(notice().className, 'fp-notice warn'); assert.ok(p.find(p.dialog(), 'Change password').getAttribute('href').endsWith('/admin/system/admin/password'));
		await p.tick(p.dialog(), 'Exempt this device', false); assert.equal(notice().className, 'fp-notice bad', 'without it');
		await p.submit(p.dialog()); assert.match(p.root.textContent, /Sign-in is on.*the only way back to this page is a computer on the USB cable/); assert.ok(!/sign in with an account that may manage/.test(p.root.textContent), 'no account may');
	}
	// strict verification exempts nobody: not switched on, and why
	let p = await turnOn('locked'); assert.equal(p.boxes().length, 0); assert.match(p.dialog().textContent, /could not get back.*Change the administrator password first/); assert.ok(!/exempt this device/.test(p.dialog().textContent));
	await p.submit(p.dialog()); assert.equal(stored(), 0); assert.equal(mock.main.enabled, '0');
	// with a password of its own the page says how to come back
	p = await turnOn('off'); assert.match(p.dialog().textContent, /tap “Manage this device”/); assert.deepEqual(p.boxes(), [false, true]);
	// strict verification from an exempt phone: the exemption stops with it, and there is no other way in
	p = await open('exempted', 'settings'); await p.tick(p.panel().querySelectorAll('form')[0], 'Strict verification (against copied MAC addresses)', true); p.panel().querySelectorAll('form')[0].fire('submit'); await wait(5);
	assert.match(p.dialog().textContent, /could not get back to this page/); await p.submit(p.dialog()); assert.equal(stored(), 0, 'nothing is stored'); assert.match(p.panel().textContent, /Unsaved changes/);
	// removing its own exemption is asked about, another one's is not
	p = await open('exempted', 'settings'); const items = () => p.panel().querySelectorAll('.fp-item');
	const row = text => items().filter(n => n.textContent.includes(text))[0];
	p.find(row('phone'), 'Remove').click(); await wait(5); assert.match(p.dialog().textContent, /on this device/); await p.press(p.dialog(), 'Cancel'); assert.equal(mock.trusted.length, 2);
	p.find(row('TV'), 'Remove').click(); await wait(20); assert.equal(p.dialog(), null); assert.equal(mock.trusted.length, 1);
	p.find(row('phone'), 'Remove').click(); await wait(5); await p.submit(p.dialog()); await wait(5); assert.equal(mock.trusted.length, 0); assert.match(p.root.textContent, /has to sign in again/);
	// strict verification with a way back: asked, then stored without waiting for an answer that cannot come
	p = await open('own', 'settings'); await p.tick(p.panel().querySelectorAll('form')[0], 'Strict verification (against copied MAC addresses)', true); p.panel().querySelectorAll('form')[0].fire('submit'); await wait(5);
	assert.match(p.dialog().textContent, /has to sign in again after this.*tap “Manage this device”/); p.dialog().fire('submit'); await wait(20); assert.equal(mock.main.strict, '1'); assert.match(p.root.textContent, /This device has to sign in again/);
	// in the list it is marked, and cannot be blocked by mistake
	p = await open('own', 'devices'); let mine = p.panel().querySelectorAll('.fp-item').filter(n => n.textContent.includes('4e:00:00:00:00:01'))[0];
	assert.ok(mine.textContent.includes('This device')); assert.equal(p.find(mine, 'Block'), undefined); assert.equal(p.panel().querySelectorAll('.fp-badge').filter(n => n.textContent === 'This device').length, 1);
	await p.press(p.panel(), 'Block by MAC address'); p.dialog().querySelector('input').value = '4E:00:00:00:00:01'; await p.submit(p.dialog()); assert.match(p.dialog().textContent, /the device you are using/); assert.equal(sent('fusion.portal', 'block').length, 0);
	await p.press(p.dialog(), 'Cancel'); p.find(mine, 'Disconnect').click(); await wait(5); assert.match(p.dialog().textContent, /on this device/); mock.broken = true; await p.submit(p.dialog()); await wait(5);
	assert.match(p.root.textContent, /has to sign in again/, 'the answer did not arrive: done all the same');
	// the account it is here by
	for (const [button, method] of [['Delete', 'account_delete'], ['Password', 'account_password']]) {
		p = await open('own', 'accounts'); const account = text => p.panel().querySelectorAll('.fp-item').filter(n => n.textContent.includes(text))[0];
		p.find(account('mehmet'), button).click(); await wait(5); assert.ok(!/with this account/.test(p.dialog().textContent)); await p.press(p.dialog(), 'Cancel');
		p.find(account('anna'), button).click(); await wait(5); assert.match(p.dialog().textContent, /with this account/); await p.submit(p.dialog()); await wait(5); assert.equal(sent('fusion.portal', method).length, 1); assert.match(p.root.textContent, /has to sign in again/);
	}
	p = await open('own', 'accounts'); let toggle = p.panel().querySelectorAll('input').filter(n => n.getAttribute('data-fp') === 'on anna')[0]; toggle.checked = false; toggle.fire('change'); await wait(10);
	assert.match(p.dialog().textContent, /Disable account anna\?/); await p.press(p.dialog(), 'Cancel'); assert.equal(toggle.checked, true); assert.equal(sent('fusion.portal', 'account_set').length, 0);
	// nothing is asked when sign-in is off, or by somebody at the computer on the cable
	p = await open('usb', 'settings'); await p.tick(p.panel().querySelectorAll('form')[0], 'Strict verification (against copied MAC addresses)', true); p.panel().querySelectorAll('form')[0].fire('submit'); await wait(400); assert.equal(p.dialog(), null); assert.equal(mock.main.strict, '1');
	// nor on a port that the switch-on dialog has exempted a moment ago
	p = await turnOn('wired'); assert.deepEqual(p.boxes(), [true, true]); p.dialog().fire('submit'); await wait(400); assert.deepEqual(mock.main.exempt_port, ['eth9', 'eth1']);
	await p.tab('settings'); const form = p.root.all(n => n.id === 'fp-panel-settings')[0].querySelectorAll('form')[0]; await p.tick(form, 'Strict verification (against copied MAC addresses)', true); form.fire('submit'); await wait(400); assert.equal(p.dialog(), null); assert.equal(mock.main.strict, '1');
	// the half hour of "Manage this device" is over: the last state stays, with what to do, and no word of a service that does not run
	p = await open('default', 'overview'); mock.broken = true; await p.tab('devices'); await p.tab('overview');
	assert.match(p.root.textContent, /cannot reach the back-office.*the 30 minutes may be over/); assert.ok(!/not running/.test(p.root.textContent)); assert.equal(p.find(p.root, 'Unlock again').getAttribute('href'), 'http://192.168.77.1:8880/manage');
	assert.equal(p.panel().all(n => n.getAttribute && n.getAttribute('role') === 'switch')[0].checked, true, 'the switch is where it was');
	mock.broken = false; await p.tab('devices'); assert.ok(!/cannot reach/.test(p.root.textContent), 'and gone when it is over');
	const View = load('view.fusion-portal.main'); mock = Mock.create('default'); mock.broken = true; assert.match((await {...View}.render(await View.load())).textContent, /cannot reach the back-office/);
	// every tab points to its panel, and only when there is one
	p = await open('default', 'overview'); const strip = () => p.root.all(n => n.getAttribute && n.getAttribute('role') === 'tab').map(n => n.getAttribute('aria-controls')).filter(Boolean);
	assert.deepEqual(strip(), ['fp-panel-overview', 'fp-panel-page']); await p.tab('log'); assert.deepEqual(strip(), ['fp-panel-overview', 'fp-panel-log', 'fp-panel-page']);
	// guests with a limit that the service could not read
	p = await open('default', 'guests'); assert.ok(!/cannot be read/.test(p.panel().textContent));
	mock = Mock.create('default'); const real = mock.call; mock.call = (o, m, a) => { const r = real.call(mock, o, m, a); if (m === 'status') r.guest = false; return r; };
	document.body.replaceChildren(); const v = {...View}; window.location.hash = '#guests'; assert.match((await v.render(await v.load())).textContent, /limits for guests cannot be read/);
}
/* The drawing of the sign-in page shows what the page itself will: which rows, whose name, which limits. */
async function preview() {
	const seen = async (scenario, prepare, change) => {
		const p = await open(scenario, 'page', prepare), inputs = p.panel().querySelectorAll('input'), draw = p.panel().querySelector('.fp-preview');
		if (change) await change(p, inputs[0], p.panel().querySelector('textarea'), p.panel().querySelectorAll('select'));
		const read = selector => draw.querySelectorAll(selector).map(n => n.textContent);
		const got = {title: read('strong')[0], line: read('p')[0] || null, rows: draw.querySelectorAll('.fp-pv-row').map(r => [r.querySelector('b').textContent, r.querySelector('span').textContent]), first: read('.first b')[0] || null,
			form: read('em').concat(read('.fp-pv-go')), foot: read('small')[0], marks: draw.querySelectorAll('.fp-pv-mark').length, dots: read('i').length, node: draw};
		p.view.unload();
		return got;
	};
	const main = values => m => Object.assign(m.main, values), limited = m => m.call('fusion.portal', 'account_set', {name: '前台小王', down: 0, up: 0});
	const form = ['User name', 'Password', 'Sign in'], guest = ['Continue as a guest', 'No password · 20 Mbps up and down · 7 days'], sign = 'Sign in to use the internet';
	// both; no name set: the hotspot's, and the usual words below it. One enabled account has a speed limit
	let r = await seen('default');
	assert.deepEqual([r.title, r.line, r.rows, r.first, r.form, r.foot, r.marks, r.dots], ['Cafe.Mitte', sign, [['Sign in with an account', 'User name and password'], guest], 'Sign in with an account', [], 'Manage this device', 1, 1]);
	r = await seen('default', limited); assert.equal(r.rows[0][1], 'User name and password · no speed limit');
	// the limit of an account that is switched off counts for nothing, as on the page
	r = await seen('default', m => m.call('fusion.portal', 'account_set', {name: '前台小王', enabled: false})); assert.equal(r.rows[0][1], 'User name and password · no speed limit');
	r = await seen('default', m => { const real = m.call; m.call = (o, name, a) => { if (name === 'accounts') throw {code: 'missing'}; return real.call(m, o, name, a); }; }); assert.deepEqual(r.rows, [['Sign in with an account', 'User name and password'], guest], 'unknown: not promised');
	// guests alone get the row that stands out
	r = await seen('empty', main({guest: '1'})); assert.deepEqual([r.rows, r.first, r.form], [[guest], guest[0], []]);
	r = await seen('default', m => { for (const a of m.call('fusion.portal', 'accounts', {}).accounts) m.call('fusion.portal', 'account_set', {name: a.name, enabled: false}); }); assert.deepEqual(r.rows, [guest], 'no account that may sign in');
	// accounts alone, and nobody: the form at once
	r = await seen('default', main({guest: '0'})); assert.deepEqual([r.rows, r.form, r.title], [[], form, 'Cafe.Mitte']);
	r = await seen('empty'); assert.deepEqual([r.rows, r.form, r.line], [[], [], 'Signing in is not possible at the moment. Ask the person who runs this hotspot.'], 'nobody can sign in');
	for (const [values, line] of [[{guest_time: '0', guest_down: '0', guest_up: '0'}, 'No password'], [{guest_time: '90', guest_down: '2500', guest_up: '512'}, 'No password · ↓ 2.5 Mbps · ↑ 512 kbps · 1 h 30 min'],
		[{guest_time: '1440', guest_data: '1500', guest_up: '0'}, 'No password · ↓ 20 Mbps · 1.5 GB · 1 day'], [{guest_time: '0', guest_data: '500'}, 'No password · 20 Mbps up and down · 500 MB']])
		assert.equal((await seen('default', main(values))).rows[1][1], line);
	// what is typed shows at once, as text; the language of the preview is its own
	r = await seen('default', null, async (p, title, text) => { title.value = ' A.B.C '; await title.fire('input'); text.value = 'one\ntwo'; await text.fire('input'); }); assert.deepEqual([r.title, r.line, r.dots], ['A.B.C', 'one\ntwo', 2]);
	r = await seen('default', m => { const real = m.call; m.call = (o, name, a) => { const s = real.call(m, o, name, a); if (name === 'status') s.hotspots = []; return s; }; }); assert.deepEqual([r.title, r.line], [sign, null], 'no name to show');
	r = await seen('default', null, async (p, title, text, selects) => { selects[1].value = 'zh'; await selects[1].fire('change'); }); assert.deepEqual([r.line, r.rows[1], r.node.getAttribute('lang')], ['登录后即可上网', ['访客上网', '免密码 · 上下行 20 Mbps · 7 天'], 'zh-CN']);
	r = await seen('hostile'); assert.deepEqual([r.title, r.line], [Mock.HOSTILE, Mock.HOSTILE + '\n<script>window.pwned=1</script>']); assert.equal(r.node.all(n => ['IMG', 'SCRIPT'].includes(n.tagName)).length, 0);
	r = await seen('hostile', main({title: '', notice: ''})); assert.equal(r.title, Mock.HOSTILE, 'the name of the hotspot'); assert.equal(r.node.all(n => ['IMG', 'SCRIPT'].includes(n.tagName)).length, 0);
}
(async () => { texts(); csv(); imports(); rules(); await api(); wording(); await pages(); await own(); await preview(); console.log('ok'); })().catch(e => { console.error(e); process.exit(1); });
