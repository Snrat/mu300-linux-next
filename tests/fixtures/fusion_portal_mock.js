// The bus of the sign-in back-office without a device: the daemon's object fusion.portal and the UCI calls the pages
// make, with people on it. Node (unit tests) and browsers (tests/fusion_portal_browser.py) use the same file.
//   const mock = FusionPortalMock.create('default');  mock.call('fusion.portal', 'status', {})
// A reply is what the daemon would answer; a thrown {code: 'missing'} means that the object is not on the bus.
'use strict';
(function(root) {
const HOSTILE = '<img src=x onerror="window.pwned=1">', now = () => Math.floor(Date.now() / 1000);
const LIMITS = ['time', 'data', 'down', 'up', 'devices'], MAX = {time: 525600, data: 10000000, down: 10000000, up: 10000000, devices: 250};

function people(name) {
	const mac = n => '4e:00:00:00:00:' + n.toString(16).padStart(2, '0');
	const account = (name, more) => ({name, enabled: true, valid_until: null, expired: false, time: 43200, data: 0, down: 0, up: 0, devices: 0, manage: false, used: 0, counted: false, online: 0, tokens: 0, ...more});
	const session = (n, more) => ({mac: mac(n), kind: 'guest', name: null, ip: '192.168.77.' + (140 + n), ip6: [], host: null, port: 'wlan0', since: 65, left: 7135, up: null, down: null, data_left: null, limit_up: 0, limit_down: 0, lane: 'fast', present: true, manage: 0, ...more});
	const entry = (ago, event, reason, group, more) => ({time: now() - ago, clock: true, event, reason, group, mac: mac(1), ip: '192.168.77.141', host: null, kind: null, name: null, count: 1, ...more});
	const empty = {accounts: [], sessions: [], waiting: [], blocked: [], log: []};
	if (name === 'empty') return empty;
	if (name === 'hostile') return {
		accounts: [account(HOSTILE.slice(0, 32), {online: 1}), account('=1+1', {data: 100, used: 5000000, counted: true}), account("'; DROP--")],
		sessions: [session(1, {kind: 'user', name: HOSTILE, host: HOSTILE, ip: HOSTILE, port: HOSTILE}), session(2, {host: '"><script>window.pwned=1</script>'})],
		waiting: [session(3, {host: HOSTILE})], blocked: [{mac: mac(8), host: HOSTILE}],
		log: [entry(30, 'refused', HOSTILE, 'refused', {host: HOSTILE, name: HOSTILE}), entry(60, HOSTILE, 'x', 'in', {name: '<b>bold</b>'})]};
	const many = [];
	if (name === 'many') for (let i = 1; i <= 120; i++) many.push(account('user-' + String(i).padStart(3, '0'), {data: 2000, used: i * 20000000, counted: true}));
	return {
		accounts: [account('anna', {online: 2, tokens: 2, manage: true}), account('前台小王', {data: 5000, used: 3725000000, counted: true, down: 20000, up: 5000, devices: 2, online: 1, valid_until: '2027-01-31'}),
			account('mehmet', {enabled: false}), account('konferans-2026', {expired: true, valid_until: '2026-12-01', time: 480}), account('besucher', {data: 1000, used: 1000000000, counted: true})].concat(many),
		sessions: [session(1, {kind: 'user', name: 'anna', host: 'Pixel-8', since: 4210, left: 2587790, manage: 1210}),
			session(2, {kind: 'user', name: '前台小王', host: 'iPhone', since: 905, left: 2591095, lane: 'limited', up: 18200000, down: 512000000, data_left: 1275000000, limit_down: 20000, limit_up: 5000}),
			session(3, {host: 'Galaxy-S25-von-einem-Gast-mit-langem-Namen', since: 6900, left: 300, ip6: ['2001:db8::1']}), session(4, {kind: 'user', name: 'anna', left: null, present: false, port: 'eth1'})],
		waiting: [session(5, {host: 'LivingRoom-TV'}), session(6, {ip: '192.168.77.146', manage: 1500})],
		blocked: [{mac: mac(8), host: null}, {mac: mac(9), host: 'old-phone'}],
		log: [entry(20, 'login', 'guest', 'in', {kind: 'guest', host: 'Galaxy-S25'}), entry(95, 'refused', 'password', 'refused', {name: 'anna', host: 'Pixel-8', count: 6}), entry(300, 'login', 'password', 'in', {kind: 'user', name: '前台小王', host: 'iPhone', mac: mac(2)}),
			entry(900, 'admin', 'account_set', 'admin', {name: 'mehmet', mac: null, ip: null}), entry(4000, 'end', 'time', 'out', {kind: 'guest', mac: mac(7)}), entry(90000, 'end', 'reconnect', 'out', {kind: 'user', name: 'anna'}), entry(99999, 'login', 'token', 'in', {name: 'anna', clock: false})]};
}
/* The administrator's own device, 4e:00:00:00:00:20 on the hotspot unless said otherwise, in the scenarios
 *   lockout   sign-in off, nothing else: default password, no account that may manage, no computer on the USB cable
 *   weak      the same with a computer on the USB cable, and an encrypted hotspot
 *   locked    the same with strict verification on, which exempts no device
 *   exempted  sign-in on, and the only way in is that this device is exempt
 *   own       signed in as anna, who may manage
 * and mock.broken = true: from now on this browser is behind the gate. */
function create(scenario, lag) {
	const name = scenario || 'default', d = people(name), calls = [], weak = ['lockout', 'weak', 'locked', 'exempted'].includes(name), ME = name === 'own' ? '4e:00:00:00:00:01' : '4e:00:00:00:00:20';
	if (weak) d.accounts.forEach(a => { a.manage = false; });
	if (name === 'own') d.sessions[0].manage = 0;
	let broken = false;
	const main = {'.name': 'main', '.type': 'portal', enabled: ['off', 'lockout', 'weak', 'locked'].includes(name) ? '0' : '1', strict: name === 'strict' || name === 'locked' ? '1' : '0', remember: name === 'strict' ? '1' : '0', remember_days: '30', count_use: '0', title: '', notice: '', lang: 'auto',
		guest: name === 'empty' ? '0' : '1', guest_time: '10080', guest_data: '0', guest_down: '20000', guest_up: '20000', guest_again: '0', exempt_port: ['eth9']};
	if (name === 'hostile') Object.assign(main, {title: HOSTILE, notice: HOSTILE + '\n<script>window.pwned=1</script>'});
	let trusted = name === 'empty' ? [] : [{'.name': 'cfg0a', '.type': 'trusted', '.index': 1, mac: '4e:00:00:00:00:0a', name: name === 'hostile' ? HOSTILE : 'TV'}];
	if (name === 'exempted') trusted.push({'.name': 'cfg0b', '.type': 'trusted', '.index': 2, mac: ME, name: 'phone'});
	const wifi = {isolate: false, open: name === 'open' || name === 'lockout'};
	const staged = {fusion_portal: [], wireless: name === 'staged' ? [['set', 'default_radio0', 'key', 'x']] : []};
	let added = 0;
	const no = (error, more) => ({ok: false, error, ...more}), find = n => d.accounts.find(a => a.name === n), here = m => d.sessions.find(s => s.mac === m), on = k => main[k] === '1';
	function note(reason, more) { d.log.unshift({time: now(), clock: true, event: 'admin', reason, group: 'admin', mac: null, ip: null, host: null, kind: null, name: null, count: 1, ...more}); }
	function goodName(n) { return typeof n === 'string' && n.length > 0 && [...n].length <= 32 && n === n.trim() && !/[\x00-\x1f]/.test(n); }
	function limits(a, args) {
		for (const k of LIMITS) if (args[k] != null) {
			if (!Number.isInteger(args[k]) || args[k] < 0 || args[k] > MAX[k] || (k === 'down' || k === 'up') && args[k] && args[k] < 64) return no('value', {field: k});
			a[k] = args[k];
		}
		if (args.valid_until != null) {
			if (args.valid_until !== '' && !/^\d{4}-\d\d-\d\d$/.test(args.valid_until)) return no('value', {field: 'valid_until'});
			a.valid_until = args.valid_until || null; a.expired = !!args.valid_until && args.valid_until < new Date().toISOString().slice(0, 10);
		}
		for (const k of ['enabled', 'manage']) if (args[k] != null) a[k] = args[k];
		a.counted = !!(a.data || a.down || a.up);
	}
	let behind = 0;
	const portal = {
		status() {
			const warnings = [], managers = d.accounts.filter(a => a.enabled && a.manage).length, usable = d.accounts.filter(a => a.enabled && !a.expired).length;
			if (name === 'error') warnings.push('rules');
			if (name === 'closed') warnings.push('lan_input');
			if (!usable && !on('guest')) warnings.push('nobody');
			if (wifi.open) warnings.push(on('strict') ? 'strict_open' : 'hotspot_open');
			if (weak && name !== 'weak' && (on('strict') || !trusted.some(x => x.mac === ME))) warnings.push('no_way_in');
			if (weak) warnings.push('default_password');
			if (!wifi.isolate) warnings.push('no_isolation');
			if (on('strict') && trusted.length) warnings.push('strict_trusted');
			if (name === 'hostile') warnings.push(HOSTILE);
			const kind = k => d.sessions.filter(s => s.kind === k).length;
			return {ok: true, applied: --behind < 0, enabled: on('enabled'), gate: !on('enabled') ? 'off' : name === 'error' ? 'error' : 'on', error: name === 'error' ? 'netlink: Error: Could not process rule: Not supported' : null, strict: on('strict'), remember: on('strict') && on('remember'), count_use: on('count_use'), guest: on('guest'),
				page_port: 8880, catch_port: 8881, url: 'http://192.168.77.1:8880/', ports: ['wlan0'], online: {total: d.sessions.length, user: kind('user'), guest: kind('guest'), manage: 0},
				lanes: {fast: d.sessions.filter(s => s.lane === 'fast').length, limited: d.sessions.filter(s => s.lane === 'limited').length}, used: {up: 18200000, down: 512000000, partial: true},
				accounts: d.accounts.length, enabled_accounts: usable, managers, trusted: trusted.length, blocked: d.blocked.length, lan_input: name !== 'closed', default_password: weak, offload: name !== 'error', clock: true,
				hotspots: [{section: 'default_radio0', ifname: 'wlan0', ssid: name === 'hostile' ? HOSTILE : 'Cafe.Mitte', encryption: wifi.open ? 'none' : 'psk2', open: wifi.open, isolate: wifi.isolate, wpa3: false}], warnings};
		},
		sessions: () => ({ok: true, sessions: on('enabled') ? d.sessions : [], waiting: d.waiting, trusted: trusted.map(x => ({mac: x.mac, name: x.name, active: !on('strict'), present: false})), blocked: d.blocked}),
		accounts: () => ({ok: true, accounts: d.accounts}),
		log: a => ({ok: true, entries: d.log.slice(0, a.limit || 500)}),
		ports: a => {
			const free = [].concat(main.exempt_port || []), wired = {name: 'eth1', kind: 'wired', up: true, gated: !free.includes('eth1'), exempt: free.includes('eth1')};
			const client = name === 'wired' ? {ip: a.ip, mac: '4e:00:00:00:00:21', port: 'eth1', kind: 'wired', gated: wired.gated} : name === 'usb' ? {ip: a.ip, mac: '4e:00:00:00:00:22', port: 'usb0', kind: 'gadget', gated: false} : {ip: a.ip, mac: ME, port: 'wlan0', kind: 'wifi', gated: true};
			return {ok: true, ports: [{name: 'wlan0', kind: 'wifi', up: true, gated: true, exempt: false}, {name: 'usb0', kind: 'gadget', up: name === 'weak' || name === 'usb', gated: false, exempt: false}, wired], exempt: free, client: a.ip ? client : undefined};
		},
		disconnect: a => { if (!here(a.mac)) return no('device'); d.sessions.splice(d.sessions.indexOf(here(a.mac)), 1); return {ok: true}; },
		extend: a => { const s = here(a.mac); if (!s) return no('device'); if (s.left == null || a.seconds < 60) return no('value', {field: 'seconds'}); s.left += a.seconds; note('extend', {mac: a.mac}); return {ok: true, left: s.left}; },
		block: a => {
			if (!/^([0-9a-f]{2}:){5}[0-9a-f]{2}$/.test(a.mac) || typeof a.on !== 'boolean') return no('value', {field: 'mac'});
			d.blocked = d.blocked.filter(b => b.mac !== a.mac); d.sessions = d.sessions.filter(s => !a.on || s.mac !== a.mac); d.waiting = d.waiting.filter(s => !a.on || s.mac !== a.mac);
			if (a.on) d.blocked.push({mac: a.mac, host: null});
			note(a.on ? 'block' : 'unblock', {mac: a.mac}); return {ok: true};
		},
		account_set: a => {
			if (!goodName(a.name)) return no('name');
			const old = find(a.name), next = old ? {...old} : {name: a.name, enabled: true, valid_until: null, expired: false, time: 0, data: 0, down: 0, up: 0, devices: 0, manage: false, used: 0, counted: false, online: 0, tokens: 0};
			if (old && a.create) return no('exists');
			if (!old && !a.password) return no('value', {field: 'password'});
			const wrong = limits(next, a); if (wrong) return wrong;
			if (old) Object.assign(old, next); else d.accounts.push(next);
			note(old ? 'account_set' : 'account_new', {name: a.name}); return {ok: true};
		},
		account_delete: a => { if (!find(a.name)) return no('name'); d.accounts.splice(d.accounts.indexOf(find(a.name)), 1); d.sessions = d.sessions.filter(s => s.name !== a.name); note('account_delete', {name: a.name}); return {ok: true}; },
		account_password: a => { const x = find(a.name); if (!x) return no('name'); if (!a.password) return no('value', {field: 'password'}); x.tokens = 0; x.online = 0; d.sessions = d.sessions.filter(s => s.name !== a.name); note('account_password', {name: a.name}); return {ok: true}; },
		accounts_create: a => {
			if (!(a.count >= 1 && a.count <= 200)) return no('value', {field: 'count'});
			const made = [];
			for (let i = 1, n = 0; n < a.count; i++) {
				const id = a.prefix + String(i).padStart(a.digits || 2, '0');
				if (find(id)) continue;
				portal.account_set({...a, name: id, password: 'x'}); made.push({name: id, password: 'k' + (i * 7919 % 99991).toString(36) + 'Rq7'}); n++;
			}
			return {ok: true, accounts: made};
		},
		reset_use: a => { const x = find(a.name); if (!x) return no('name'); x.used = 0; note('reset_use', {name: a.name}); return {ok: true}; },
		revoke_tokens: a => { const x = find(a.name); if (!x) return no('name'); const count = x.tokens; x.tokens = 0; note('revoke', {name: a.name}); return {ok: true, count}; },
		clear_log: () => { d.log = []; note('clear_log'); return {ok: true}; }
	};
	// set, add and delete are staged and count with the commit, as in rpcd
	const uci = {
		get: a => {
			if (a.config !== 'fusion_portal') throw {code: 'denied'};
			if (a.section === 'main') return {values: {...main}};
			if (a.type === 'trusted') return {values: Object.fromEntries(trusted.map((x, i) => [x['.name'], {...x, '.index': i}]))};
			throw new Error('the whole settings file, with the password hashes, was asked for');
		},
		changes: a => ({changes: staged[a.config]}),
		set: a => { if (name === 'readonly' && a.config === 'wireless') throw new Error('RPC call to uci/set failed with ubus code 4: Resource not found'); staged[a.config].push(['set', a.section, a.values]); return {}; },
		add: a => { const id = 'new' + (++added); staged[a.config].push(['add', id, a.values]); return {section: id}; },
		'delete': a => { staged[a.config].push(['delete', a.section]); return {}; },
		revert: a => { staged[a.config] = []; return {}; },
		commit: a => {
			for (const [what, section, values] of staged[a.config]) {
				if (a.config === 'wireless') { if (what === 'set' && values && values.isolate != null) wifi.isolate = values.isolate === '1'; }
				else if (what === 'add') trusted.push({'.name': section, '.type': 'trusted', ...values});
				else if (what === 'delete') trusted = trusted.filter(x => x['.name'] !== section);
				else if (section === 'main') Object.assign(main, values);
			}
			// the daemon reads the file a moment after the commit: that many questions still find the old settings
			if (a.config === 'fusion_portal') behind = lag || 0;
			staged[a.config] = []; return {};
		}
	};
	return {get broken() { return broken; }, set broken(value) { broken = value; }, calls, data: d, main, scenario: name, get trusted() { return trusted; }, wifi, staged,
		call(object, method, args) {
			const clean = JSON.parse(JSON.stringify(args || {}));       // undefined does not travel, as on the bus
			calls.push([object, method, clean]);
			// what LuCI's request.js says when the gate leads its question to another address
			if (broken) throw new Error('XHR request aborted by browser');
			const table = object === 'uci' ? uci : object === 'fusion.portal' && name !== 'offline' ? portal : null;
			if (!table) throw {code: 'missing'};
			if (!table[method]) throw new Error(object + ' has no method ' + method);
			return JSON.parse(JSON.stringify(table[method](clean)));
		}};
}
const api = {create, HOSTILE, SCENARIOS: ['default', 'off', 'empty', 'hostile', 'many', 'strict', 'open', 'lockout', 'weak', 'locked', 'exempted', 'own', 'error', 'closed', 'wired', 'usb', 'staged', 'readonly', 'offline']};
if (typeof module === 'object' && module.exports) module.exports = api; else root.FusionPortalMock = api;
})(typeof window === 'object' ? window : globalThis);
