// Drive the Extensions and System update views with a small DOM and recorded RPC answers; prints one JSON object for
// test_fusion_extensions_page.py. node extension_pages.js EXTENSIONS_JS UPDATE_JS
'use strict';
const fs = require('fs');

class Node {
	constructor(tag) { this.tag = tag; this.children = []; this.own = ''; this.hidden = false; this.className = ''; this.isConnected = true; }
	get textContent() { return this.own + this.children.map(c => c instanceof Node ? c.textContent : String(c)).join(''); }
	set textContent(text) { this.own = text == null ? '' : String(text); this.children = []; }
	append(...nodes) { for (const n of nodes) { n.parent = this; this.children.push(n); } }
	prepend(...nodes) { for (const n of nodes) n.parent = this; this.children.unshift(...nodes); }
	replaceChildren(...nodes) { this.own = ''; this.children = []; this.append(...nodes); }
	remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); }
	setAttribute() {}
	all(test, found = []) { for (const c of this.children) if (c instanceof Node) { if (test(c)) found.push(c); c.all(test, found); } return found; }
	querySelector(selector) { return this.all(n => n.className.split(' ').includes(selector.slice(1)))[0] || null; }
	querySelectorAll(selector) { return this.all(n => n.tag === selector); }
}
const document = {createElement: tag => new Node(tag), activeElement: null};
const L = {url: (...path) => '/cgi-bin/luci/' + path.join('/'), env: {}};

function load(file, language, answers) {
	const calls = [], boxes = [], timers = [], toasts = [];
	const rpc = {declare: spec => (...args) => {
		calls.push([spec.object, spec.method, ...args]);
		const answer = answers[spec.object + '.' + spec.method];
		return Promise.resolve(typeof answer === 'function' ? answer(...args) : answer || {});
	}};
	const M = {injectCss() {}, localizeMenu() {}, uiLanguage: () => language, toast(text) { toasts.push(text); }, fmtBytes: n => n + ' B',
		confirmBox: (title, body) => { boxes.push([title, body]); return Promise.resolve(false); }};
	const view = {extend: object => object};
	const page = new Function('view', 'rpc', 'ui', 'M', 'L', 'document', 'setTimeout', 'clearTimeout', fs.readFileSync(file, 'utf8'))(
		view, rpc, {}, M, L, document, (fn) => { timers.push(fn); return timers.length; }, () => {});
	return {page, calls, boxes, timers, toasts};
}
const settle = () => new Promise(resolve => setImmediate(resolve));
const links = node => node.all(n => n.tag === 'a').map(a => [a.textContent, a.href]);
const buttons = node => node.all(n => n.tag === 'button').map(b => [b.textContent, !!b.disabled]);

const entry = (id, over) => Object.assign({id, name: id[0].toUpperCase() + id.slice(1), group: 'proxy', version: '2.0-1', bytes: 9,
	description: {zh: '说明', en: 'text'}, sources: [], installed: null, update: false, needs_system: null}, over);
const state = over => Object.assign({status: {stage: 'idle'}, running: false, log: [], pending: [], last: null,
	catalog: {published: '2026-12-20'}, system: {installed: 'fusion-1.3.4', newer: null},
	installed: [{id: 'alpha', name: 'Alpha', version: '1.0-1', group: 'proxy', update: '2.0-1', needs_system: null}],
	offered: [entry('alpha', {installed: '1.0-1', update: true}), entry('beta')]}, over);

function extensions(language, s) {
	const run = load(process.argv[2], language, {});
	run.page.render(s);
	return run;
}

(async () => {
	const out = {};
	for (const [name, language, s] of [
		['current', 'zh', state()],
		['newer', 'zh', state({system: {installed: 'fusion-1.3.4', newer: 'fusion-1.4.0'},
			offered: [entry('alpha', {installed: '1.0-1', update: true}), entry('beta'), entry('delta', {group: null})]})],
		['newer_en', 'en', state({system: {installed: 'fusion-1.3.4', newer: 'fusion-1.4.0'}})],
		['needs', 'zh', state({system: {installed: 'fusion-1.3.4', newer: 'fusion-1.4.0'},
			installed: [{id: 'alpha', name: 'Alpha', version: '1.0-1', update: '2.0-1', needs_system: 'fusion-1.4.0'}],
			offered: [entry('alpha', {installed: '1.0-1', update: true, needs_system: 'fusion-1.4.0'}), entry('beta', {needs_system: 'fusion-1.4.0'})],
			upload: {kind: 'bundle', other: 0, extensions: [entry('gamma', {needs_system: 'fusion-1.4.0'})]}})],
		['old_backend', 'zh', state({system: undefined})],
	]) {
		const {page, boxes, calls} = extensions(language, s);
		const notes = node => node.all(n => n.className.includes('fx-needs')).map(n => n.textContent);
		out[name] = {notice: page.notice.textContent, links: links(page.notice), installed: buttons(page.installedCard),
			offered: buttons(page.offeredCard), upload: buttons(page.uploadedBox), needs: notes(page.root)};
		page.installedCard.all(n => n.tag === 'button')[0].onclick();
		page.offeredCard.all(n => n.tag === 'button').forEach(button => button.onclick());
		await settle();
		out[name].boxes = boxes; out[name].calls = calls;
	}

	const updates = {installed: [{name: 'Alpha', version: '1.0-1', update: '2.0-1', needs_system: null},
		{name: 'Beta', version: '1.0-1', update: null, needs_system: null},
		{name: 'Gamma', version: '1.0-1', update: '3.0-1', needs_system: 'fusion-1.9.0'}]};
	const system = over => Object.assign({installed: 'fusion-1.4.0', status: {stage: 'checked', result: 'done'}, running: false, log: [],
		check: {version: 'fusion-1.4.0', newer: false}}, over);
	for (const [name, language, s, e] of [
		['after_update', 'zh', system(), updates],
		['after_update_en', 'en', system(), updates],
		['system_first', 'zh', system({check: {version: 'fusion-1.5.0', newer: true, notes: {zh: '', en: ''}}}), updates],
		['running', 'zh', system({running: true}), updates],
		['none', 'zh', system(), {installed: [updates.installed[1], updates.installed[2]]}],
		['unchecked', 'zh', system({check: null}), updates],
		['restart_pending', 'zh', system({check: null, status: {stage: 'installed', result: 'done'}}), updates],
		['older_catalog', 'zh', system(), {installed: [{name: 'Alpha', version: '1.10.0-1', update: '1.9.2-3'},
			{name: 'Beta', version: '2.0-2', update: '2.0-1'}]}],
		['by_number', 'zh', system(), {installed: [{name: 'Alpha', version: '1.9.2-3', update: '1.10.0-1'}]}],
	]) {
		const run = load(process.argv[3], language, {'fusionupdate.status': s, 'fusionupdate.check': {ok: true}, 'fusionextensions.status': e});
		run.page.render(s);
		const before = run.page.extensionsNote.hidden;
		// opening the page starts one check; its end is what asks for the extensions
		for (let i = 0; i < 40 && run.timers.length; i++) { run.timers.shift()(); await settle(); if (s.running && i > 3) break; }
		const note = run.page.extensionsNote;
		out[name] = {before, hidden: note.hidden, text: note.textContent, links: links(note),
			asked: run.calls.filter(c => c[0] === 'fusionextensions').length};
	}
	// the note leaves as soon as another operation runs
	const run = load(process.argv[3], 'zh', {'fusionupdate.status': system(), 'fusionextensions.status': updates});
	run.page.render(system());
	await run.page.refreshExtensions();
	const shown = run.page.extensionsNote.hidden;
	run.page.paint(system({running: true}));
	out.leaves = [shown, run.page.extensionsNote.hidden];
	// the other page's check runs while this page opens: "busy" twice, then this page's own check
	out.follows = {};
	for (const [name, file, object, s, button] of [['update', process.argv[3], 'fusionupdate', system({check: {version: 'fusion-1.5.0', newer: true}}), 'upgradeButton'],
		['extensions', process.argv[2], 'fusionextensions', state(), 'uploadButton']]) {
		let refused = 2;
		const other = load(file, 'zh', {[object + '.status']: s, [object + '.check']: () => refused-- > 0 ? {ok: false, error: 'busy'} : {ok: true}});
		other.page.render(s);
		other.timers.shift()(); await settle(); await settle();
		const usable = !other.page[button].disabled && !other.page.checkButton.disabled;
		for (let i = 0; i < 10 && other.timers.length; i++) { other.timers.shift()(); await settle(); await settle(); }
		out.follows[name] = {checks: other.calls.filter(c => c[1] === 'check').length, toasts: other.toasts.length, usable};
	}
	console.log(JSON.stringify(out));
})().catch(error => { console.error(error); process.exit(1); });
