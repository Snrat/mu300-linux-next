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
const document = {body: new Node('body'), head: new Node('head'), documentElement: new Node('html'), activeElement: null, hidden: false, createElement: tag => new Node(tag), createTextNode: text => new Node(null, text),
	getElementById: id => document.body.all(n => n.id === id)[0] || document.head.all(n => n.id === id)[0] || null, querySelector: s => document.body.querySelector(s), addEventListener() {}, removeEventListener() {}};
const L = {env: {lang: 'zh-cn'}}, toasts = [], downloads = [];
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
	assert.deepEqual([s.guest, s.enabled, s.guest_time, s.exempt_ports, s.trusted], [true, true, 120, ['eth9'], [{section: 'cfg0a', mac: '4e:00:00:00:00:0a', name: 'TV'}]]);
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
	assert.equal(P.rate(0), 'No limit'); assert.equal(P.rate(64), '64 kbit/s'); assert.equal(P.rate(2500), '2.5 Mbit/s'); assert.equal(P.rate(20000), '20 Mbit/s');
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
(async () => { texts(); csv(); imports(); rules(); await api(); wording(); await pages(); console.log('ok'); })().catch(e => { console.error(e); process.exit(1); });
