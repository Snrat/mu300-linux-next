'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';
'require fusion-portal.forms as F';

/* What people without an account may do. */
var t = P.t, el = P.el;

function create(ctx) {
	var card = el('div', {'class': 'fp-panel'}), form;
	function build(force) {
		if (form && form.dirty() && force !== true) return;
		var s = ctx.settings, on = P.toggle(t('guests_allowed'), s.guest);
		var limits = F.limits({time: s.guest_time, data: s.guest_data, down: s.guest_down, up: s.guest_up});
		var again = F.amount(s.guest_again, F.TIME, F.MAX.time);
		again.input.placeholder = t('again_at_once');
		form = P.form([
			// written by hand, a limit that cannot be read: the service lets nobody in rather than everybody without it
			s.guest && ctx.state.guest === false ? [P.notice('bad', t('guests_unreadable')), el('br')] : null,
			el('div', {'class': 'fp-switches'}, el('div', null, [on, el('small', {'class': 'fp-hint'}, t('guests_hint'))])), el('br'),
			el('div', {'class': 'fp-form'}, [limits.nodes, F.labelled(t('again_after'), again, t('again_hint'))])], function() {
			var v = limits.read();
			return ctx.save({guest: on.input.checked, guest_time: v.time, guest_data: v.data, guest_down: v.down, guest_up: v.up, guest_again: again.read()});
		}, ctx.reload);
		P.fillNode(card, P.card(t('guests'), [form.node, P.note(t('guests_only_internet'))]));
	}
	build();
	return {node: card, load: null, reset: build, dirty: function() { return form.dirty(); }};
}
return baseclass.extend({create: create});
