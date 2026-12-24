'use strict';
'require baseclass';
'require fs';
'require rpc';

/* The calls of the back-office: the daemon's bus object fusion.portal for people and sessions, UCI for the settings.
 *
 * UCI goes through single calls instead of LuCI's uci module and its Apply:
 * - the settings file also holds the accounts' password hashes, and reading only what is shown keeps them out of the browser;
 * - "commit" stores and announces one file, while Apply would also carry out whatever else was left staged in this LuCI
 *   session, such as a half-finished change of the wireless settings. */
var CONFIG = 'fusion_portal';
function declare(object, method, params, expect) {
	var call = rpc.declare({object: object, method: method, params: params, expect: expect, reject: true});
	return function() {
		return call.apply(null, arguments).catch(function(error) {
			// no answer of any kind: this browser is behind the gate. What the bus answers is named by LuCI: "RPC call to ..."
			throw /XHR request/i.test(error && error.message || '') ? failure('unreachable') : error;
		});
	};
}
function portal(method, params) { return declare('fusion.portal', method, params, {'': {}}); }
function uci(method, params, expect) { return declare('uci', method, params, expect); }
var LIMITS = ['time', 'data', 'down', 'up', 'devices'];
var calls = {
	status: portal('status'), sessions: portal('sessions'), accounts: portal('accounts'), log: portal('log', ['limit']), ports: portal('ports', ['ip']),
	disconnect: portal('disconnect', ['mac']), extend: portal('extend', ['mac', 'seconds']), block: portal('block', ['mac', 'on']),
	accountSet: portal('account_set', ['name', 'password', 'enabled', 'valid_until', 'manage', 'create'].concat(LIMITS)),
	accountDelete: portal('account_delete', ['name']), accountPassword: portal('account_password', ['name', 'password']),
	accountsCreate: portal('accounts_create', ['count', 'prefix', 'digits', 'valid_until', 'manage'].concat(LIMITS)),
	resetUse: portal('reset_use', ['name']), revokeTokens: portal('revoke_tokens', ['name']), clearLog: portal('clear_log'),
	uciGet: uci('get', ['config', 'section', 'type'], {values: {}}), uciSet: uci('set', ['config', 'section', 'values']), uciAdd: uci('add', ['config', 'type', 'values'], {section: ''}),
	uciDelete: uci('delete', ['config', 'section']), uciCommit: uci('commit', ['config']), uciRevert: uci('revert', ['config']), uciChanges: uci('changes', ['config'], {changes: []})
};

function failure(code, vars) {
	var error = new Error(code);
	error.code = code; error.vars = vars || {};
	return error;
}
// a refusal of the daemon becomes a rejection with its code
function ok(reply) {
	if (reply && reply.ok === true) return reply;
	throw failure(reply && reply.error || 'unavailable', reply);
}
function ask(name) {
	return calls[name].apply(null, Array.prototype.slice.call(arguments, 1)).then(ok, function(error) {
		// the bus has no such object: the service is not running (a lost session is LuCI's own message)
		throw /not found/i.test(error && error.message || '') ? failure('unavailable') : error;
	});
}
function wait(ms) { return new Promise(function(done) { setTimeout(done, ms); }); }

/* ---- state ---- */
var url = null;
function status() {
	return ask('status').then(function(s) { url = /^http:\/\/[^\s"'<>]+$/.test(s.url || '') ? s.url : null; return s; });
}
// what the pages show while the service does not answer. Only a service that is not there counts as one that does not run
function offline(error) {
	if (error && error.code !== 'unavailable') throw error;
	return {offline: true, enabled: false, gate: 'off', warnings: [], hotspots: [], online: {total: 0, user: 0, guest: 0, manage: 0}};
}
// the address people type when no page opens by itself
function pageUrl() { return url || 'http://' + (window.location.hostname || '192.168.77.1') + ':8880/'; }
function ports(withClient) {
	if (!withClient) return ask('ports');
	// LuCI's own helper says where this browser comes from; without it the dialog only loses that hint
	return fs.exec_direct('/usr/libexec/luci-peeraddr', null, 'json').catch(function() { return null; }).then(function(peer) {
		return ask('ports', peer && peer.remote_addr || undefined);
	});
}

/* ---- settings ---- */
var FLAGS = ['enabled', 'strict', 'remember', 'count_use', 'guest'], NUMBERS = {remember_days: 30, guest_time: 10080, guest_data: 0, guest_down: 0, guest_up: 0, guest_again: 0};
function list(value) { return value == null ? [] : Array.isArray(value) ? value : String(value).split(/\s+/).filter(Boolean); }
function settings() {
	return Promise.all([calls.uciGet(CONFIG, 'main'), calls.uciGet(CONFIG, undefined, 'trusted')]).then(function(got) {
		var main = got[0], out = {title: String(main.title || ''), notice: String(main.notice || ''), lang: /^(zh|en|tr)$/.test(main.lang) ? main.lang : 'auto', exempt_ports: list(main.exempt_port)};
		FLAGS.forEach(function(name) { out[name] = main[name] == null ? name === 'guest' : main[name] === '1'; });
		Object.keys(NUMBERS).forEach(function(name) { out[name] = /^\d+$/.test(main[name]) ? Number(main[name]) : NUMBERS[name]; });
		out.trusted = Object.keys(got[1]).map(function(id) { return got[1][id]; }).sort(function(a, b) { return a['.index'] - b['.index']; })
			.map(function(s) { return {section: s['.name'], mac: String(s.mac || '').toLowerCase(), name: String(s.name || '')}; });
		return out;
	});
}
// the daemon reads the file again a moment after the commit: the change is done when its state says so
function applied(values, patience) {
	var wanted = {}, until = Date.now() + patience;
	FLAGS.forEach(function(name) { if (typeof values[name] === 'boolean') wanted[name] = values[name]; });
	// the daemon reports it as off while strict verification is off, whatever the file says
	delete wanted.remember;
	function look() {
		return status().then(function(s) {
			if (s.applied !== false && Object.keys(wanted).every(function(name) { return s[name] === wanted[name]; })) return s;
			if (Date.now() > until) throw failure('slow');
			return wait(500).then(look);
		}, function() {
			// the hotspot may be restarting under this browser; what was committed stays stored either way
			if (Date.now() > until) throw failure('slow');
			return wait(1000).then(look);
		});
	}
	return wait(300).then(look);
}
// all or nothing: what a failed change left staged would otherwise be stored by the next one
function commit(configs, stage) {
	return Promise.resolve().then(stage).then(function() { return Promise.all(configs.map(function(name) { return calls.uciCommit(name); })); }).catch(function(error) {
		return Promise.all(configs.map(function(name) { return calls.uciRevert(name).catch(function() {}); })).then(function() { throw error; });
	});
}
/* Stores settings and waits until they are in force. opts:
 * - isolate {hotspots, on}: client isolation, a setting of the hotspot itself, which restarts for it;
 * - trust {mac, name}: one more exempt device;
 * - lost: this browser is behind the gate from now on, so do not wait for an answer.
 * Everything is staged first and committed in one request: afterwards this browser may be cut off for a moment, or for good. */
function save(values, opts) {
	opts = opts || {};
	var main = {}, wireless = !!opts.isolate;
	Object.keys(values).forEach(function(name) {
		var value = values[name];
		main[name === 'exempt_ports' ? 'exempt_port' : name] = typeof value === 'boolean' ? (value ? '1' : '0') : Array.isArray(value) ? value : String(value);
	});
	return (wireless ? calls.uciChanges('wireless') : Promise.resolve([])).then(function(changes) {
		// what the user left staged on the wireless page must not be stored along with this
		if (changes.length) throw failure('wireless_staged');
		return commit([CONFIG].concat(wireless ? ['wireless'] : []), stage);
	}).then(function() { return opts.lost ? null : applied(values, wireless ? 45000 : 15000); });
	function stage() {
		var staged = [Object.keys(main).length ? calls.uciSet(CONFIG, 'main', main) : null, opts.trust ? calls.uciAdd(CONFIG, 'trusted', {mac: opts.trust.mac, name: opts.trust.name || ''}) : null];
		if (wireless) opts.isolate.hotspots.forEach(function(h) { if (h.section && h.isolate !== opts.isolate.on) staged.push(calls.uciSet('wireless', h.section, {isolate: opts.isolate.on ? '1' : '0'})); });
		return Promise.all(staged);
	}
}
function distrust(section) {
	return commit([CONFIG], function() { return calls.uciDelete(CONFIG, section); });
}

/* ---- accounts ---- */
function accountArgs(v) { return LIMITS.map(function(name) { return v[name]; }); }
function until(v) { return v.valid_until === null ? '' : v.valid_until; }      // the bus drops null, "" means none
// only the fields that are given change; a password with create makes a new account
function accountSet(v, password) {
	return ask.apply(null, ['accountSet', v.name, password || undefined, v.enabled, until(v), v.manage, password ? true : undefined].concat(accountArgs(v)));
}
function accountsCreate(v) {
	return ask.apply(null, ['accountsCreate', v.count, v.prefix, Math.max(2, String(v.count).length), until(v), false].concat(accountArgs(v))).then(function(r) { return r.accounts || []; });
}

/* ---- the daemon's rules, so that a form can name the field at once ---- */
function utf8(text) { return new TextEncoder().encode(text).length; }
function plain(text) { return typeof text === 'string' && !/[\u0000-\u001f\u007f-\u009f]/.test(text); }
function goodName(name) { return plain(name) && name === name.trim() && Array.from(name).length >= 1 && Array.from(name).length <= 32 && utf8(name) <= 64; }
// longer than the daemon asks for: anybody near the hotspot can try passwords
function goodPassword(password) { return plain(password) && Array.from(password).length >= 8 && utf8(password) <= 128; }
function goodDate(text) {
	var m = /^(20\d\d)-(\d\d)-(\d\d)$/.exec(text), d = m && new Date(Date.UTC(+m[1], m[2] - 1, +m[3]));
	return !!d && d.getUTCMonth() === m[2] - 1 && d.getUTCDate() === +m[3];
}
function mac(text) {
	var hex = String(text).trim().toLowerCase().replace(/[^0-9a-f]/g, '');
	if (!/^\s*([0-9a-f]{2}[:-]?){5}[0-9a-f]{2}\s*$/i.test(text) || hex.length !== 12 || hex === '000000000000' || parseInt(hex.slice(0, 2), 16) & 1) return null;
	return hex.match(/../g).join(':');
}

return baseclass.extend({
	wait: wait, NAME_MAX: 32, PREFIX_MAX: 24, TITLE_MAX: 60, NOTICE_MAX: 500,
	status: status, offline: offline, pageUrl: pageUrl, ports: ports, settings: settings, save: save, distrust: distrust,
	sessions: function() { return ask('sessions'); }, accounts: function() { return ask('accounts').then(function(r) { return r.accounts || []; }); },
	log: function() { return ask('log', 500).then(function(r) { return r.entries || []; }); }, clearLog: function() { return ask('clearLog'); },
	disconnect: function(m) { return ask('disconnect', m); }, extend: function(m, seconds) { return ask('extend', m, seconds); }, block: function(m, on) { return ask('block', m, on); },
	accountSet: accountSet, accountsCreate: accountsCreate, accountDelete: function(n) { return ask('accountDelete', n); }, accountPassword: function(n, p) { return ask('accountPassword', n, p); },
	resetUse: function(n) { return ask('resetUse', n); }, revokeTokens: function(n) { return ask('revokeTokens', n); },
	goodName: goodName, goodPassword: goodPassword, goodDate: goodDate, mac: mac
});
