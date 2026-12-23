'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';
'require fusion-portal.csv as C';
'require fusion-portal.forms as F';

/* The people who may sign in with a name and a password. Passwords are never read back: a new one is shown once, to the
 * administrator who made it. */
var t = P.t, fill = P.fill, el = P.el;
// no characters that are taken for each other on paper (0 O o, 1 l I)
var LETTERS = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
var COLUMNS = ['name', 'enabled', 'valid_until', 'session_minutes', 'data_mb', 'down_kbit', 'up_kbit', 'devices', 'manage'];
var MANY = 200;

function password(length) {
	var out = '', bytes = new Uint8Array(1);
	while (out.length < (length || 10)) {
		window.crypto.getRandomValues(bytes);
		// a byte above the last full round would favour the first letters
		if (bytes[0] < 256 - 256 % LETTERS.length) out += LETTERS[bytes[0] % LETTERS.length];
	}
	return out;
}
function checkName(input) {
	var name = input.value.trim();
	if (!A.goodName(name)) throw P.refuse('name', input);
	return name;
}
function checkPassword(input) {
	if (!A.goodPassword(input.value)) throw P.refuse('password_rule', input);
	return input.value;
}
function secretField(value) {
	var input = el('input', {type: 'text', 'class': 'fp-secret', maxlength: 128, autocomplete: 'new-password', autocapitalize: 'off', spellcheck: 'false', value: value || ''});
	return {input: input, node: el('div', {'class': 'fp-unit'}, [input, P.button(t('generate'), function() { input.value = password(); input.focus(); })])};
}
function dateField(value) {
	return el('input', {type: 'date', value: value || '', min: '2020-01-01', max: '2099-12-31'});
}
function readDate(input) {
	// a half-typed date reads as empty: say so instead of storing "no end"
	if (input.validity && input.validity.badInput || input.value && !A.goodDate(input.value)) throw P.refuse('date', input);
	return input.value || null;
}

/* ---- passwords shown once ---- */
function printSecrets(rows) {
	var old = document.querySelector('.fp-print');
	if (old) old.remove();
	var sheet = el('div', {'class': 'fp-print'}, [el('h2', null, t('portal')), el('p', null, fill(t('print_hint'), {url: A.pageUrl()})),
		el('table', {'class': 'fp-table'}, [el('tr', null, [el('th', null, t('name')), el('th', null, t('password'))])].concat(rows.map(function(row) {
			return el('tr', null, [el('td', null, row.name), el('td', {'class': 'fp-secret'}, row.password)]); })))]);
	document.body.append(sheet);
	document.body.classList.add('fp-printing');
	// the passwords do not stay in the page after printing
	window.addEventListener('afterprint', function done() {
		window.removeEventListener('afterprint', done);
		document.body.classList.remove('fp-printing'); sheet.remove();
	});
	window.print();
}
function secrets(rows, problems) {
	var text = rows.map(function(row) { return row.name + '\t' + row.password; }).join('\n');
	return P.dialog({title: t('passwords_once_title'), wide: true, sticky: true, cancel: null, ok: t('passwords_saved'), body: [
		problems && problems.length ? P.notice('bad', problems.join('\n')) : null,
		rows.length ? [P.notice('warn', t('passwords_once')), el('br'),
			el('div', {'class': 'fp-bar'}, [P.action(t('copy'), function() { return P.copy(text).then(function() { P.toast(t('copied'), 'success'); }); }),
				P.button(t('print'), function() { printSecrets(rows); }),
				P.button(t('save_csv'), function() { P.download('portal-passwords.csv', C.write(['name', 'password'], rows.map(function(row) { return [row.name, row.password]; })), 'text/csv;charset=utf-8'); })]),
			el('div', {'class': 'fp-scroll'}, el('table', {'class': 'fp-table'}, [el('tr', null, [el('th', null, t('name')), el('th', null, t('password'))])].concat(rows.map(function(row) {
				return el('tr', null, [el('td', null, row.name), el('td', {'class': 'fp-secret'}, row.password)]); }))))] : null]});
}

/* ---- one account ---- */
// The name of the account by which this very browser is here, or null: taking that account away takes the browser's way in,
// which is said first. (Not while the root password has unlocked these pages for it.)
function mine(ctx) {
	return ctx.whoami().then(function(me) {
		if (!me || !ctx.state.enabled) return null;
		return A.sessions().then(function(r) {
			var own = (r.sessions || []).filter(function(s) { return s.mac === me.mac && s.kind === 'user' && !(s.manage > 0); })[0];
			return own ? own.name : null;
		});
	});
}
function warning(ctx, account, key) { return ctx.mine != null && ctx.mine === account.name ? P.say(key, P.wayBack(ctx.state)) : null; }
// what the account loses, run in the way that suits this browser
function taking(ctx, account, run) { return ctx.mine != null && ctx.mine === account.name ? ctx.leave(run) : run(); }
function edit(ctx, account) {
	var fresh = !account;
	account = account || {enabled: true, time: 43200, data: 0, down: 0, up: 0, devices: 0, manage: false, valid_until: null};
	var name = el('input', {type: 'text', maxlength: A.NAME_MAX, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', value: account.name || '', disabled: !fresh});
	var secret = fresh ? secretField(password()) : null, until = dateField(account.valid_until);
	var limits = F.limits(account, {devices: true, days: true});
	var enabled = P.toggle(t('account_enabled'), account.enabled), manage = P.toggle(t('may_manage'), account.manage), own = fresh ? null : warning(ctx, account, 'own_account_edit');
	return P.dialog({title: fresh ? t('add_account') : t('edit_account'), wide: true, body: el('div', {'class': 'fp-form'}, [
		own ? el('div', {'class': 'wide'}, P.notice('warn', own)) : null,
		P.field(t('name'), name, fresh ? t('name_hint') : null),
		fresh ? P.field(t('password'), secret.node, t('password_hint'), secret.input) : null,
		P.field(t('valid_until'), until, t('valid_until_hint')), limits.nodes,
		el('div', {'class': 'wide fp-switches'}, [enabled, el('div', null, [manage, el('small', {'class': 'fp-hint'}, t('may_manage_hint'))])])]),
		ok: t('save'), accept: function() {
			var values = Object.assign({name: fresh ? checkName(name) : account.name, enabled: enabled.input.checked, manage: manage.input.checked,
				valid_until: readDate(until)}, limits.read());
			if (fresh && ctx.names && ctx.names.indexOf(values.name) >= 0) throw P.refuse('exists', name);
			if (own && !(values.enabled && values.manage)) return ctx.leave(function() { return A.accountSet(values, null); });
			return A.accountSet(values, fresh ? checkPassword(secret.input) : null);
		}}).then(function(ok) {
			if (!ok) return;
			P.toast(t('saved'), 'success');
			return ctx.refresh();
		});
}
function newPassword(ctx, account) {
	var secret = secretField(password()), own = warning(ctx, account, 'own_account');
	return P.dialog({title: t('change_password'), ok: t('save'), body: [el('p', null, account.name), P.field(t('new_password'), secret.node, t('password_hint'), secret.input),
		el('p', {'class': 'fp-sub'}, t('change_password_hint')), own ? P.notice('warn', own) : null],
		accept: function() {
			var next = checkPassword(secret.input);
			return taking(ctx, account, function() { return A.accountPassword(account.name, next); });
		}}).then(function(ok) { if (ok) { P.toast(t('password_changed'), 'success'); return ctx.refresh(); } });
}
function remove(ctx, account) {
	return P.ask(t('delete_account'), [account.name, t('delete_account_text'), warning(ctx, account, 'own_account')].filter(Boolean).join('\n'), {ok: t('delete'), danger: true,
		accept: function() { return taking(ctx, account, function() { return A.accountDelete(account.name); }); }})
		.then(function(ok) { if (ok) { P.toast(t('deleted'), 'success'); return ctx.refresh(); } });
}
function enable(ctx, account, on) {
	var run = function() { return A.accountSet({name: account.name, enabled: on}); }, own = on ? null : warning(ctx, account, 'own_account');
	return !own ? run() : P.ask(fill(t('disable_named'), {name: account.name}), own, {ok: t('disable'), danger: true, accept: function() { return ctx.leave(run); }})
		.then(function(ok) { if (!ok) throw {silent: true}; });
}

/* ---- many accounts ---- */
function several(ctx) {
	var count = el('input', {type: 'text', inputmode: 'numeric', maxlength: 3, value: '10'}), prefix = el('input', {type: 'text', maxlength: A.PREFIX_MAX, autocapitalize: 'off', spellcheck: 'false', value: 'user-'});
	var until = dateField(null), limits = F.limits({time: 43200}, {devices: true, days: true}), made;
	return P.dialog({title: t('create_several'), wide: true, ok: t('create'), body: el('div', {'class': 'fp-form'}, [
		P.field(t('how_many'), count, fill(t('how_many_hint'), {n: MANY})), P.field(t('prefix'), prefix, t('prefix_hint')), P.field(t('valid_until'), until, t('valid_until_hint')), limits.nodes]),
		accept: function() {
			var n = /^\d+$/.test(count.value.trim()) ? Number(count.value.trim()) : 0;
			if (n < 1 || n > MANY) throw P.refuse('count', count, {n: MANY});
			if (!A.goodName(prefix.value.trim() + '1')) throw P.refuse('name', prefix);
			return A.accountsCreate(Object.assign({count: n, prefix: prefix.value.trim(), valid_until: readDate(until)}, limits.read())).then(function(rows) { made = rows; });
		}}).then(function(ok) { if (ok) return Promise.all([ctx.refresh(), secrets(made)]); });
}
function exportCsv(accounts) {
	P.download('portal-accounts.csv', C.write(COLUMNS, accounts.map(function(a) {
		return [a.name, a.enabled ? 1 : 0, a.valid_until || '', a.time, a.data, a.down, a.up, a.devices, a.manage ? 1 : 0];
	})), 'text/csv;charset=utf-8');
}
/* What the file asks for: [{line, values, fresh}] and the problems, line by line. Only known columns count; a column that
 * is missing leaves that setting of an existing account alone and gives a new one the usual value. */
function readImport(text, known) {
	var rows = C.parse(text), out = {rows: [], problems: []};
	if (!rows || !rows.length) { out.problems.push(t('import_unreadable')); return out; }
	var header = rows[0].map(function(h) { return h.trim().toLowerCase(); }), seen = Object.create(null);
	if (header.indexOf('name') < 0) { out.problems.push(t('import_no_name')); return out; }
	function bad(line, what) { out.problems.push(fill(t('import_line'), {line: line, what: what})); }
	rows.slice(1).forEach(function(cells, index) {
		var line = index + 2, wrong = null, values = {};
		function get(column) { var at = header.indexOf(column); return at < 0 || cells[at] == null ? null : cells[at].trim(); }
		function number(column, key, max, min) {
			var cell = get(column);
			if (cell == null) return;
			if (cell !== '' && (!/^\d+$/.test(cell) || Number(cell) > max || Number(cell) && Number(cell) < (min || 0))) wrong = wrong || column;
			else values[key] = Number(cell || 0);
		}
		function flag(column, key) {
			var cell = get(column);
			if (cell == null || cell === '') return;
			if (!/^(0|1|yes|no|true|false)$/i.test(cell)) wrong = wrong || column;
			else values[key] = /^(1|yes|true)$/i.test(cell);
		}
		values.name = get('name') || '';
		if (!A.goodName(values.name)) { bad(line, 'name'); return; }
		if (values.name in seen) { bad(line, t('import_twice') + ' ' + values.name); return; }
		seen[values.name] = true;
		flag('enabled', 'enabled'); flag('manage', 'manage');
		number('session_minutes', 'time', F.MAX.time); number('data_mb', 'data', F.MAX.data);
		number('down_kbit', 'down', F.MAX.rate, F.RATE_MIN); number('up_kbit', 'up', F.MAX.rate, F.RATE_MIN); number('devices', 'devices', F.MAX.devices);
		var date = get('valid_until');
		if (date != null) { if (date === '' || A.goodDate(date)) values.valid_until = date || null; else wrong = wrong || 'valid_until'; }
		if (wrong) { bad(line, wrong); return; }
		out.rows.push({line: line, values: values, fresh: known.indexOf(values.name) < 0});
	});
	return out;
}
function importCsv(ctx, text) {
	var plan = readImport(text, ctx.names || []), fresh = plan.rows.filter(function(r) { return r.fresh; }).length;
	var made = [], problems = plan.problems.slice();
	if (!plan.rows.length) return P.dialog({title: t('import_title'), cancel: null, body: plan.problems.length ? plan.problems.map(function(p) { return el('p', null, p); }) : el('p', null, t('import_empty'))});
	var progress = el('p', {'class': 'fp-sub', 'aria-live': 'polite'});
	return P.dialog({title: t('import_title'), wide: true, sticky: true, ok: t('import'), body: el('div', {'class': 'fp-switches'}, [
		el('p', null, fill(t('import_plan'), {fresh: fresh, changed: plan.rows.length - fresh})), fresh ? el('p', null, t('import_passwords')) : null,
		plan.rows.some(function(r) { return r.values.manage; }) ? P.notice('warn', t('import_manage')) : null,
		plan.problems.length ? P.notice('bad', fill(t('import_skipped'), {n: plan.problems.length}) + ' ' + plan.problems.slice(0, 20).join('; ')) : null,
		el('div', {'class': 'fp-scroll'}, el('table', {'class': 'fp-table'}, plan.rows.map(function(r) {
			return el('tr', null, [el('td', null, r.values.name), el('td', null, t(r.fresh ? 'import_new' : 'import_change'))]); }))), progress]),
		accept: function() {
			// one after the other: the daemon writes the settings file for each
			return plan.rows.reduce(function(before, r, index) {
				return before.then(function() {
					var secret = r.fresh ? password() : null;
					progress.textContent = (index + 1) + ' / ' + plan.rows.length;
					return A.accountSet(r.fresh ? Object.assign({enabled: true, time: 43200, data: 0, down: 0, up: 0, devices: 0, manage: false, valid_until: null}, r.values) : r.values, secret)
						.then(function() { if (secret) made.push({name: r.values.name, password: secret}); }, function(error) { problems.push(r.values.name + ': ' + P.reason(error)); });
				});
			}, Promise.resolve());
		}}).then(function(ok) {
			if (!ok) return;
			P.toast(t('import_done'), problems.length ? 'info' : 'success');
			return Promise.all([ctx.refresh(), made.length || problems.length ? secrets(made, problems) : null]);
		});
}

/* ---- the list ---- */
function limitsText(a) {
	var parts = [a.time ? P.duration(a.time * 60) : null, a.down || a.up ? '↓ ' + P.rate(a.down) + ' ↑ ' + P.rate(a.up) : null,
		a.devices ? fill(t(a.devices === 1 ? 'n_device' : 'n_devices'), {n: a.devices}) : null, a.valid_until ? fill(t('until'), {date: a.valid_until}) : null].filter(Boolean);
	return parts.length ? parts.join(' · ') : t('no_limits');
}
function row(ctx, a) {
	var limit = a.data * 1000000, share = limit ? Math.min(100, a.used / limit * 100) : 0;
	var enabled = P.toggle('', a.enabled, function(on, input) {
		input.disabled = true;
		enable(ctx, a, on).then(ctx.refresh, function(error) { input.checked = !on; P.failed(error); }).finally(function() { input.disabled = false; });
	}, {'aria-label': fill(t('enable_named'), {name: a.name}), 'data-fp': 'on ' + a.name});
	return el('div', {'class': 'fp-item'}, [
		el('div', null, [
			el('div', {'class': 'fp-name'}, [el('span', null, a.name), a.online ? P.badge(fill(t('n_online'), {n: a.online}), 'good') : null,
				!a.enabled ? P.badge(t('disabled')) : a.expired ? P.badge(t('expired'), 'bad') : limit && a.used >= limit ? P.badge(t('used_up'), 'bad') : null, a.manage ? P.badge(t('manages'), 'warn') : null]),
			el('div', {'class': 'fp-sub'}, limitsText(a))]),
		el('div', null, [el('div', {'class': 'fp-facts'}, el('div', null, [el('span', null, t('used') + ' '), el('b', null, (a.counted ? P.bytes(a.used) : '-') + (limit ? ' / ' + P.bytes(limit) : ''))])),
			limit ? el('div', {'class': 'fp-meter' + (share >= 100 ? ' full' : ''), role: 'progressbar', 'aria-valuenow': Math.round(share), 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-label': t('used')}, el('i', {style: 'width:' + share.toFixed(1) + '%'})) : null]),
		el('div', {'class': 'fp-actions'}, [enabled,
			P.button(t('edit'), function() { return edit(ctx, a); }, null, {'data-fp': 'edit ' + a.name}),
			P.button(t('password'), function() { return newPassword(ctx, a); }, null, {'data-fp': 'password ' + a.name}),
			a.counted && a.used ? P.button(t('reset_use'), function() {
				return P.ask(t('reset_use'), a.name + '\n' + t('reset_use_text'), {ok: t('reset_use'), accept: function() { return A.resetUse(a.name); }}).then(function(ok) { if (ok) { P.toast(t('reset_done'), 'success'); return ctx.refresh(); } });
			}, null, {'data-fp': 'reset ' + a.name}) : null,
			a.tokens ? P.button(fill(t('forget_browsers'), {n: a.tokens}), function() {
				return P.ask(t('forget_title'), a.name + '\n' + t('forget_text'), {ok: t('forget'), danger: true, accept: function() { return A.revokeTokens(a.name); }}).then(function(ok) { if (ok) { P.toast(t('forgotten'), 'success'); return ctx.refresh(); } });
			}, null, {'data-fp': 'tokens ' + a.name}) : null,
			P.button(t('delete'), function() { return remove(ctx, a); }, 'warn', {'data-fp': 'delete ' + a.name})])
	]);
}
function create(ctx) {
	var data = [], list = el('div', {'class': 'fp-list fp-accounts'}), filter = el('input', {type: 'search', placeholder: t('search_accounts'), 'aria-label': t('search_accounts')});
	var file = el('input', {type: 'file', accept: '.csv,text/csv', hidden: true, onchange: function() {
		var chosen = file.files[0];
		file.value = '';
		if (!chosen) return;
		if (chosen.size > 1000000) { P.toast(t('import_unreadable'), 'error'); return; }
		chosen.text().then(function(text) { return importCsv(ctx, text); }).catch(P.failed);
	}});
	function show() {
		var wanted = filter.value.trim().toLowerCase();
		var rows = data.filter(function(a) { return a.name.toLowerCase().indexOf(wanted) >= 0; });
		P.repaint(list, rows.length ? rows.map(function(a) { return row(ctx, a); }) : el('div', {'class': 'fp-empty'}, t(data.length ? 'no_match' : 'no_accounts')));
	}
	filter.addEventListener('input', show);
	var node = el('div', {'class': 'fp-panel'}, P.card(t('accounts'), [
		el('div', {'class': 'fp-bar'}, [P.button(t('add_account'), function() { return edit(ctx); }, 'on'), P.button(t('create_several'), function() { return several(ctx); }),
			P.button(t('import'), function() { file.click(); }), P.button(t('export'), function() { exportCsv(data); }), el('div', {'class': 'fp-grow'}, filter), file]),
		list, P.note(t('csv_hint'))]));
	return {node: node, load: function() { return Promise.all([A.accounts(), mine(ctx)]); }, paint: function(got) {
		data = got[0]; ctx.mine = got[1];
		ctx.names = data.map(function(a) { return a.name; });
		show();
	}};
}
return baseclass.extend({create: create, readImport: readImport, password: password, COLUMNS: COLUMNS});
