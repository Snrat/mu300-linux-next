'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';
'require fusion-portal.csv as C';

/* Sign-ins, ends and refused attempts, newest first: at most the last 500, kept by the service itself. */
var t = P.t, fill = P.fill, el = P.el;
var GROUPS = ['all', 'in', 'out', 'refused', 'admin'], TONE = {'in': 'good', out: '', refused: 'bad', admin: 'warn'};

function who(e) { return e.name || (e.kind === 'guest' ? t('kind_guest') : '') || e.host || e.mac || '-'; }
// an event or reason this page does not know is shown by its code
function what(e) {
	var key = 'ev_' + e.event + '_' + e.reason, text = t(key);
	return (text === key ? [e.event, e.reason].filter(Boolean).join(': ') : text) + (e.count > 1 ? ' × ' + e.count : '');
}
function when(e) { return e.time && e.clock !== false ? P.time(e.time, true) : null; }
function matches(e, group, text) {
	if (group !== 'all' && e.group !== group) return false;
	return !text || [who(e), what(e), e.mac, e.ip, e.host].some(function(v) { return v && String(v).toLowerCase().indexOf(text) >= 0; });
}
function create(ctx) {
	var data = [], group = 'all', shown = [];
	var list = el('div', {'class': 'fp-log'}), count = el('span', {'class': 'fp-sub'});
	var filter = el('input', {type: 'search', placeholder: t('search_log'), 'aria-label': t('search_log')});
	var chips = el('div', {'class': 'fp-chips', role: 'group', 'aria-label': t('log_filter')}, GROUPS.map(function(g) {
		return el('button', {type: 'button', 'aria-pressed': String(g === group), 'data-group': g, onclick: function() {
			group = g;
			Array.prototype.forEach.call(chips.children, function(c) { c.setAttribute('aria-pressed', String(c.getAttribute('data-group') === g)); });
			show();
		}}, t('log_' + g));
	}));
	function show() {
		var text = filter.value.trim().toLowerCase();
		shown = data.filter(function(e) { return matches(e, group, text); });
		count.textContent = fill(t('log_count'), {n: shown.length, all: data.length});
		P.repaint(list, shown.length ? shown.map(function(e) {
			return el('div', {'class': 'fp-event'}, [el('time', null, when(e) || t('time_unknown')),
				el('div', null, [el('div', {'class': 'fp-name'}, [el('span', null, who(e)), P.badge(what(e), TONE[e.group])]),
					el('div', {'class': 'fp-sub'}, [e.host, e.ip, e.mac].filter(function(v) { return v && v !== who(e); }).join(' · '))])]);
		}) : el('div', {'class': 'fp-empty'}, t(data.length ? 'no_match' : 'log_empty')));
	}
	filter.addEventListener('input', show);
	var node = el('div', {'class': 'fp-panel'}, P.card(t('log'), [
		el('div', {'class': 'fp-bar'}, [chips, el('div', {'class': 'fp-grow'}, filter),
			P.button(t('export'), function() {
				P.download('portal-log.csv', C.write(['time', 'event', 'who', 'host', 'ip', 'mac'], shown.map(function(e) {
					return [when(e) || '', what(e), who(e), e.host || '', e.ip || '', e.mac || '']; })), 'text/csv;charset=utf-8');
			}),
			P.button(t('clear_log'), function() {
				return P.ask(t('clear_log'), t('clear_log_text'), {ok: t('clear'), danger: true, accept: A.clearLog}).then(function(ok) { if (ok) return ctx.refresh(); });
			}, 'warn')]),
		count, list, P.note(t('log_hint'))]));
	return {node: node, load: A.log, paint: function(entries) { data = entries; show(); }};
}
return baseclass.extend({create: create, matches: matches, what: what});
