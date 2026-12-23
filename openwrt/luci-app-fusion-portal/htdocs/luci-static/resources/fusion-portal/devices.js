'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';
'require fusion-portal.forms as F';

/* Who is signed in now, who is on the hotspot without it, and which devices may not sign in at all. */
var t = P.t, fill = P.fill, el = P.el;

function title(s) { return s.kind === 'user' ? s.name : s.host || t('unnamed_device'); }
// what a dialog calls the device, so that the wrong one is not cut off
function called(s) { return [s.kind === 'user' ? s.name : null, s.host, s.mac].filter(Boolean).join(' · '); }
function fact(label, value) { return el('div', null, [el('span', null, label + ' '), el('b', null, value)]); }
function done(ctx, text) {
	return function(ok) {
		if (!ok) return;
		P.toast(t(text), 'success');
		return ctx.refresh();
	};
}
// the 30 minutes for the device's own pages that the root password gives, beside a session or without one
function managing(s) { return s.manage > 0 ? P.badge(fill(t('manages_for'), {left: P.duration(s.manage)}), 'warn') : null; }

function extend(ctx, s) {
	var time = F.amount(60, F.TIME, F.MAX.time);
	var quick = el('div', {'class': 'fp-chips'}, [30, 60, 120, 1440].map(function(minutes) {
		return el('button', {type: 'button', onclick: function() { time.set(minutes); }}, '+ ' + P.duration(minutes * 60));
	}));
	return P.dialog({title: t('extend_title'), ok: t('extend'), body: [el('p', null, called(s)), el('p', {'class': 'fp-sub'}, fill(t('extend_now'), {left: P.duration(s.left)})),
		quick, el('br'), P.field(t('extend_by'), time.node, null, time.input)],
		accept: function() {
			var minutes = time.read();
			if (!minutes) throw P.refuse('number', time.input);
			return A.extend(s.mac, minutes * 60);
		}}).then(done(ctx, 'extended'));
}
// the device this page is open on: blocking it is no use to anybody, and cutting it off needs a word about the way back
function own(ctx, s) { return !!ctx.me && ctx.me.mac === s.mac; }
function disconnect(ctx, s) {
	var mine = own(ctx, s), run = function() { return A.disconnect(s.mac); };
	return P.ask(t('disconnect_title'), called(s) + '\n' + t(s.kind === 'user' ? 'disconnect_user' : 'disconnect_guest') + (mine ? '\n' + P.say('own_device', P.wayBack(ctx.state)) : ''), {ok: t('disconnect'), danger: true,
		accept: function() { return mine ? ctx.leave(run) : run(); }}).then(done(ctx, 'disconnected'));
}
function block(ctx, mac, name) {
	return P.ask(t('block_title'), name + '\n' + t('block_text'), {ok: t('block'), danger: true, accept: function() { return A.block(mac, true); }}).then(done(ctx, 'blocked'));
}
function blockOther(ctx) {
	var input = el('input', {type: 'text', maxlength: 17, autocomplete: 'off', spellcheck: 'false', placeholder: 'aa:bb:cc:dd:ee:ff', 'data-focus': true});
	return P.dialog({title: t('block_title'), ok: t('block'), danger: true, body: P.field(t('mac'), input, t('block_text')), accept: function() {
		var mac = A.mac(input.value);
		if (!mac) throw P.refuse('mac', input);
		if (own(ctx, {mac: mac})) throw P.refuse('own_block', input);
		return A.block(mac, true);
	}}).then(done(ctx, 'blocked'));
}
function exempt(ctx, s) {
	return P.ask(t('exempt_add'), called(s) + '\n' + t('exempt_warning'), {ok: t('exempt'), accept: function() { return ctx.save({}, {trust: {mac: s.mac, name: (s.host || '').slice(0, 32)}}); }})
		.then(function(ok) { if (ok) { P.toast(t('saved'), 'success'); return ctx.reload(); } });
}

function signedIn(ctx, s) {
	var used = s.up == null && s.down == null ? '-' : '↓ ' + P.bytes(s.down) + '  ↑ ' + P.bytes(s.up);
	return el('div', {'class': 'fp-item'}, [
		el('div', null, [
			el('div', {'class': 'fp-name'}, [el('span', null, title(s)), P.badge(t(s.kind === 'user' ? 'kind_user' : 'kind_guest'), s.kind === 'user' ? 'brand' : ''), own(ctx, s) ? P.badge(t('own_badge'), 'brand') : null,
				s.lane === 'fast' ? P.badge(t('lane_fast'), 'good') : s.lane === 'limited' ? P.badge(t('lane_limited')) : null, managing(s), s.present === false ? P.badge(t('absent')) : null]),
			el('div', {'class': 'fp-sub'}, [s.kind === 'user' ? s.host : null, s.ip || (s.ip6 || [])[0], s.mac, s.port].filter(Boolean).join(' · '))]),
		el('div', {'class': 'fp-facts'}, [
			fact(t('online_for'), P.duration(s.since)), fact(t('time_left'), s.left == null ? t('unlimited') : P.duration(s.left)), fact(t('used'), used),
			s.data_left == null ? null : fact(t('data_left'), P.bytes(s.data_left)),
			s.limit_down || s.limit_up ? fact(t('speed_limit'), '↓ ' + P.rate(s.limit_down) + ' ↑ ' + P.rate(s.limit_up)) : null]),
		el('div', {'class': 'fp-actions'}, [
			s.left == null ? null : P.button(t('extend'), function() { return extend(ctx, s); }, null, {'data-fp': 'extend ' + s.mac}),
			P.button(t('disconnect'), function() { return disconnect(ctx, s); }, null, {'data-fp': 'disconnect ' + s.mac}),
			own(ctx, s) ? null : P.button(t('block'), function() { return block(ctx, s.mac, called(s)); }, 'warn', {'data-fp': 'block ' + s.mac})])]);
}
function waiting(ctx, s) {
	return el('div', {'class': 'fp-item'}, [
		el('div', null, [el('div', {'class': 'fp-name'}, [el('span', null, s.host || t('unnamed_device')), own(ctx, s) ? P.badge(t('own_badge'), 'brand') : null, managing(s)]), el('div', {'class': 'fp-sub'}, [s.ip, s.mac, s.port].filter(Boolean).join(' · '))]), el('div'),
		el('div', {'class': 'fp-actions'}, [ctx.settings.strict ? null : P.button(t('exempt'), function() { return exempt(ctx, s); }, null, {'data-fp': 'exempt ' + s.mac}),
			own(ctx, s) ? null : P.button(t('block'), function() { return block(ctx, s.mac, called(s)); }, 'warn', {'data-fp': 'block ' + s.mac})])]);
}

function create(ctx) {
	var online = el('div', {'class': 'fp-list'}), others = el('div', {'class': 'fp-list'}), blocked = el('div', {'class': 'fp-list'}), count = el('span', {'class': 'fp-sub'});
	var othersCard = P.card(t('waiting_devices'), [P.note(t('waiting_hint')), others]);
	var node = el('div', {'class': 'fp-panel'}, [P.card(t('online_devices'), [count, online]), othersCard,
		P.card(t('blocked_devices'), [P.note(t('blocked_hint')), blocked, el('div', {'class': 'fp-save'}, P.button(t('block_other'), function() { return blockOther(ctx); }))])]);
	return {node: node, load: A.sessions, paint: function(data) {
		var sessions = data.sessions || [], rest = data.waiting || [], refused = data.blocked || [], off = !ctx.state.enabled;
		count.textContent = fill(t('online_count'), {n: sessions.length});
		count.hidden = !sessions.length;
		P.repaint(online, sessions.length ? sessions.map(function(s) { return signedIn(ctx, s); }) : el('div', {'class': 'fp-empty'}, t(off ? 'portal_off_list' : 'nobody_online')));
		othersCard.hidden = off || !rest.length;
		P.repaint(others, rest.map(function(s) { return waiting(ctx, s); }));
		P.repaint(blocked, refused.length ? refused.map(function(b) {
			return el('div', {'class': 'fp-item'}, [el('div', {'class': 'fp-name'}, el('span', null, b.host || b.mac)), el('div', {'class': 'fp-sub'}, b.host ? b.mac : ''),
				el('div', {'class': 'fp-actions'}, P.action(t('unblock'), function() { return A.block(b.mac, false).then(ctx.refresh); }, null, {'data-fp': 'unblock ' + b.mac}))]);
		}) : el('div', {'class': 'fp-empty'}, t('nobody_blocked')));
	}};
}
return baseclass.extend({create: create});
