'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';

/* The switch, what is wrong or worth knowing, and how much is going on. */
var t = P.t, fill = P.fill, el = P.el;

// the daemon's warnings: how loud, and the tab where it can be changed
var WARNINGS = {rules: ['bad'], lan_input: ['bad'], nobody: ['bad', 'accounts'], hotspot_open: ['warn'], strict_open: ['warn', 'settings'], strict_events: ['bad', 'settings'],
	no_way_in: ['bad', 'accounts'], default_password: ['warn', 'password'], no_isolation: ['warn', 'settings'], strict_trusted: ['info', 'settings'], clock: ['info']};
/* [{code, kind, text, go}] in the daemon's order. only: the codes to keep. A code this page does not know is shown as it is:
 * better an odd line than a silent one. */
function warnings(s, only) {
	var out = [];
	if (s.offline) out.push({code: 'offline', kind: 'bad', text: t('warn_offline'), go: null});
	(s.warnings || []).forEach(function(code) {
		if (only && only.indexOf(code) < 0) return;
		var known = Object.prototype.hasOwnProperty.call(WARNINGS, code) ? WARNINGS[code] : ['warn'];
		var text = Object.prototype.hasOwnProperty.call(WARNINGS, code) ? fill(t('warn_' + code), {ports: s.page_port + ', ' + s.catch_port, n: s.trusted}) : code;
		// the last good rules can still be there: the hotspot is only open when the gate itself is missing
		if (code === 'rules' && s.gate === 'on') text = t('warn_rules_partly');
		if (code === 'rules' && s.error) text += '\n' + s.error;
		out.push({code: code, kind: known[0], text: text, go: known[1] || null});
	});
	return out;
}
function stateText(s) {
	if (s.offline) return ['state_offline', 'state_offline_text'];
	if (!s.enabled) return ['state_off', 'state_off_text'];
	if (s.gate === 'error') return ['state_failed', 'state_failed_text'];
	return ['state_on', s.strict ? 'state_on_strict' : 'state_on_text'];
}
function link(text) { return el('a', {href: A.pageUrl(), target: '_blank', rel: 'noopener'}, text || A.pageUrl()); }

/* ---- switching on and off ---- */
function turnOn(ctx) {
	return Promise.all([A.ports(true), A.status()]).then(function(got) {
		var ports = got[0], s = got[1], me = ports.client, body = [el('p', null, t('on_text'))], free = null, isolate = null, stuck = null, wired = !!me && me.kind === 'wired';
		var way = P.wayBack(s), phone = !!me && me.kind === 'wifi', notice;
		// ports knows whether the port asks for a sign-in; this device may be exempt already, from the last time
		var gated = !!me && me.gated && (s.strict || !ctx.settings.trusted.some(function(d) { return d.mac === me.mac; }));
		function option(toggle, hint) { body.push(el('div', null, [toggle, el('small', {'class': 'fp-hint'}, hint)])); return toggle; }
		// without the two ports nobody could open the sign-in page: nothing to switch on yet
		if (s.lan_input === false) return P.ask(t('on_title'), fill(t('warn_lan_input'), {ports: s.page_port + ', ' + s.catch_port}), {cancel: null, ok: t('close')});
		// nor when this phone could not come back: strict verification exempts nobody
		if (gated && phone && s.strict && way === 'way_none') return P.dialog({title: t('on_title'), cancel: null, ok: t('close'), body: [el('p', null, P.say('on_wifi', 'own_never', 'first_password')), P.passwordLink()]});
		warnings(s, ['nobody', 'hotspot_open', 'strict_open', 'strict_events'].concat(gated && phone ? [] : 'no_way_in')).forEach(function(w) {
			var box = P.notice(w.kind, w.text);
			if (w.code === 'no_way_in') stuck = box;
			body.push(box);
		});
		if (gated) {
			var exempts = !wired && !s.strict && !!me.mac, lonely = exempts && way === 'way_none';
			notice = P.notice('warn', wired ? t('on_wired') : P.say('on_wifi', lonely ? 'way_exempt' : way), s.default_password ? P.passwordLink() : null);
			body.push(notice);
			// a device is exempt by its MAC address, which strict verification does not allow; a port is no address
			if (wired) free = option(P.toggle(fill(t('on_free_port'), {port: me.port}), true), t('on_free_port_hint'));
			// ticked when it is the only way back for somebody who has nothing but this phone
			else if (exempts) free = option(P.toggle(t('on_free_device'), lonely), t('on_free_device_hint'));
			if (lonely) free.input.addEventListener('change', function() { notice.className = 'fp-notice ' + (free.input.checked ? 'warn' : 'bad'); });
		}
		// the exemption is a way back in: the warning goes while it is ticked
		if (stuck && free) {
			free.input.addEventListener('change', function() { stuck.hidden = free.input.checked; });
			stuck.hidden = free.input.checked;
		}
		if ((s.hotspots || []).some(function(h) { return h.isolate === false; })) isolate = option(P.toggle(t('isolate'), true), t('isolate_hint'));
		return P.dialog({title: t('on_title'), wide: true, ok: t('turn_on'), body: el('div', {'class': 'fp-switches'}, body), accept: function() {
			var values = {enabled: true}, exempt = !!free && free.input.checked, lost = gated && !exempt;
			if (exempt && wired) values.exempt_ports = (ports.exempt || []).filter(function(name) { return name !== me.port; }).concat([me.port]);
			return ctx.save(values, {lost: lost ? 'on' : null, trust: exempt && !wired ? {mac: me.mac, name: t('this_device')} : null,
				isolate: isolate && isolate.input.checked ? {hotspots: s.hotspots, on: true} : null});
		}}).then(function(ok) { if (ok) return ctx.reload(); });
	});
}
function turnOff(ctx) {
	return P.ask(t('off_title'), t('off_text'), {ok: t('turn_off'), danger: true, accept: function() { return ctx.save({enabled: false}); }}).then(function(ok) { if (ok) return ctx.reload(); });
}

function kpi(value, label) { return el('div', {'class': 'mud-kpi'}, [el('b', null, value), el('span', null, label)]); }
function create(ctx) {
	var node = el('div', {'class': 'fp-panel'}), busy = false;
	function paint() {
		var s = ctx.state, text = stateText(s), online = s.online || {}, used = s.used, lanes = s.lanes;
		if (busy) return;
		var toggle = P.toggle(t(s.enabled ? 'switch_on' : 'switch_off'), s.enabled, function(on, input) {
			// the switch shows what is stored, not what was clicked: it moves when the change is done
			input.checked = !on; busy = true; input.disabled = true;
			(on ? turnOn : turnOff)(ctx).catch(P.failed).finally(function() { busy = false; paint(); });
		}, {'data-fp': 'switch', role: 'switch', disabled: !!s.offline});
		P.repaint(node, [
			el('section', {'class': 'mud-card mud-hero fp-hero'}, [el('div', {'class': 'fp-hero-text'}, [el('b', null, [el('i', {'class': 'mud-dot' + (s.gate === 'on' ? ' on' : s.gate === 'error' ? ' bad' : '')}), t(text[0])]), el('span', null, t(text[1]))]), toggle]),
			warnings(s, s.enabled || s.offline ? null : []).map(function(w) {
				return P.notice(w.kind, w.text, w.go === 'password' ? P.passwordLink() : w.go ? P.button(t('go_' + w.go), function() { return ctx.go(w.go); }, null, {'data-fp': 'go ' + w.code}) : null);
			}),
			P.card(t('now'), [el('div', {'class': 'mud-kpis'}, [kpi(online.total || 0, t('online_devices')), kpi(online.user || 0, t('by_account')), kpi(online.guest || 0, t('as_guest')),
				kpi(used && (used.up || used.down || !used.partial) ? P.bytes((used.up || 0) + (used.down || 0)) : '-', t(used && used.partial ? 'used_partly' : 'used_now'))])]),
			el('div', {'class': 'fp-two'}, [
				P.card(t('speed'), [lanes ? el('div', {'class': 'mud-rows'}, [P.pair(t('lane_fast'), String(lanes.fast)), P.pair(t('lane_limited'), String(lanes.limited))]) : null, P.note(t('speed_text')),
					s.offload === false ? P.notice('info', t('speed_no_offload')) : null]),
				P.card(t('way_back'), [P.note(t('way_back_text')), P.note([t('page_address') + ' ', link()])])])
		]);
	}
	paint();
	return {node: node, load: null, paint: paint};
}
return baseclass.extend({create: create, warnings: warnings, stateText: stateText, link: link});
