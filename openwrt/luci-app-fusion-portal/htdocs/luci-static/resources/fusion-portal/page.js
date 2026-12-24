'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';

/* The words on the sign-in page. The preview is a drawing of its first page, made here from text nodes; the page itself
 * must not be shown inside another one. */
var t = P.t, el = P.el, SVG = 'http://www.w3.org/2000/svg';

function shape(tag, attrs, children) {
	var node = document.createElementNS(SVG, tag);
	Object.keys(attrs).forEach(function(name) { node.setAttribute(name, attrs[name]); });
	(children || []).forEach(function(child) { node.append(child); });
	return node;
}
// a dot and the rings that go out from it, cut off by the corner
function mark() {
	return shape('svg', {'class': 'fp-pv-mark', viewBox: '0 0 204 204', 'aria-hidden': 'true'}, [shape('circle', {cx: 144, cy: 58, r: 9, fill: 'currentColor'})].concat([34, 66, 102, 142].map(function(r, i) {
		return shape('circle', {cx: 144, cy: 58, r: r, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.25, 'stroke-opacity': [0.7, 0.48, 0.3, 0.16][i]}); })));
}
function arrow() {
	return shape('svg', {viewBox: '0 0 20 20', 'aria-hidden': 'true'}, [shape('path', {d: 'M4 10h11.5M10.5 5l5 5-5 5', fill: 'none', stroke: 'currentColor', 'stroke-width': 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round'})]);
}
function row(first, label, line) { return el('div', {'class': 'fp-pv-row' + (first ? ' first' : '')}, [el('div', null, [el('b', null, label), el('span', null, line)]), arrow()]); }
// the dots of a name like Cafe.Mitte have the colour of the mark
function dotted(title) {
	return title.split('.').reduce(function(out, part, i) { return out.concat(i ? el('i', null, '.') : null, part); }, []);
}

function create(ctx) {
	var panel = el('div', {'class': 'fp-panel'}), form, draw, people = null;
	function build(force) {
		if (form && form.dirty() && force !== true) return;
		var s = ctx.settings;
		var title = el('input', {type: 'text', maxlength: A.TITLE_MAX, value: s.title}), text = el('textarea', {maxlength: A.NOTICE_MAX, rows: 4, value: s.notice});
		var lang = P.select([['auto', t('lang_auto')], ['zh', '简体中文'], ['en', 'English'], ['tr', 'Türkçe']], s.lang);
		var look = P.select([['zh', '简体中文'], ['en', 'English'], ['tr', 'Türkçe']], P.lang());
		look.setAttribute('aria-label', t('preview_lang'));
		var preview = el('div', {'class': 'fp-preview'});
		draw = function() {
			var l = lang.value === 'auto' ? look.value : lang.value, now = ctx.settings, spot = (ctx.state.hotspots || []).filter(function(h) { return h.ssid; })[0];
			look.disabled = lang.value !== 'auto';
			function w(key) { return P.t(key, l); }
			var head = title.value.trim() || spot && spot.ssid || w('pv_title'), line;
			// like the page: no account row without an account that may sign in, no guest row without guests. The list comes a moment later
			var may = people && people.filter(function(a) { return a.enabled; }), accounts = may ? may.length > 0 : ctx.state.enabled_accounts > 0, guest = now.guest;
			line = text.value.trim() || (head !== w('pv_title') && (accounts || guest) ? w('pv_title') : '');
			var free = may && may.length && may.every(function(a) { return !a.down && !a.up; });
			var speed = now.guest_down && now.guest_down === now.guest_up ? [P.fill(w('pv_both'), {what: P.rate(now.guest_down)})]
				: [now.guest_down ? '↓ ' + P.rate(now.guest_down) : null, now.guest_up ? '↑ ' + P.rate(now.guest_up) : null];
			var gb = now.guest_data / 1000, gets = [w('pv_no_password')].concat(speed, gb ? gb >= 1 ? Number(gb.toFixed(1)) + ' GB' : now.guest_data + ' MB' : null, now.guest_time ? P.duration(now.guest_time * 60, l) : null).filter(Boolean);
			preview.setAttribute('lang', l === 'zh' ? 'zh-CN' : l);
			P.fillNode(preview, [mark(), el('div', null, [el('strong', {'class': head.length > 14 ? 'long' : null}, dotted(head)), line ? el('p', null, line) : null,
				guest ? [accounts ? row(true, w('pv_account'), [w('pv_name_password'), free ? w('pv_full_speed') : null].filter(Boolean).join(' · ')) : null, row(!accounts, w('pv_guest'), gets.join(' · '))]
					: !accounts ? el('p', {'class': 'fp-pv-nobody'}, w('pv_nobody')) : [el('em', null, w('pv_user')), el('em', null, w('pv_password')), el('div', {'class': 'fp-pv-go'}, w('pv_sign_in'))],
				el('small', null, w('pv_manage'))])]);
		};
		[title, text].forEach(function(n) { n.addEventListener('input', draw); });
		[lang, look].forEach(function(n) { n.addEventListener('change', draw); });
		form = P.form(el('div', {'class': 'fp-form'}, [
			el('div', {'class': 'wide'}, P.field(t('page_title'), title, t('page_title_hint'))), el('div', {'class': 'wide'}, P.field(t('page_notice'), text, t('page_notice_hint'))),
			P.field(t('page_lang'), lang, t('page_lang_hint'))]), function() {
			return ctx.save({title: title.value.trim(), notice: text.value.trim(), lang: lang.value});
		}, ctx.reload);
		P.fillNode(panel, el('div', {'class': 'fp-two'}, [P.card(t('sign_in_page'), form.node),
			P.card(t('preview'), [el('div', {'class': 'fp-bar'}, el('div', {'class': 'fp-grow'}, look)), preview, P.note([t('preview_hint') + ' ', el('a', {href: A.pageUrl(), target: '_blank', rel: 'noopener'}, A.pageUrl())])])]));
		draw();
	}
	build();
	// only the preview needs the accounts: whether they are limited
	return {node: panel, load: function() { return A.accounts().catch(function() { return null; }); }, paint: function(list) { people = list; draw(); }, reset: build, dirty: function() { return form.dirty(); }};
}
return baseclass.extend({create: create});
