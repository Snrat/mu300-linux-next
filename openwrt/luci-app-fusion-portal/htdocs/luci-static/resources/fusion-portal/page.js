'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';

/* The words on the sign-in page. The preview is a drawing of it, made here from text nodes; the page itself must not be
 * shown inside another one. */
var t = P.t, el = P.el;

function create(ctx) {
	var panel = el('div', {'class': 'fp-panel'}), form;
	function build(force) {
		if (form && form.dirty() && force !== true) return;
		var s = ctx.settings;
		var title = el('input', {type: 'text', maxlength: A.TITLE_MAX, value: s.title}), text = el('textarea', {maxlength: A.NOTICE_MAX, rows: 4, value: s.notice});
		var lang = P.select([['auto', t('lang_auto')], ['zh', '简体中文'], ['en', 'English'], ['tr', 'Türkçe']], s.lang);
		var look = P.select([['zh', '简体中文'], ['en', 'English'], ['tr', 'Türkçe']], P.lang()), dark = P.toggle(t('dark'), document.documentElement.getAttribute('data-darkmode') === 'true');
		look.setAttribute('aria-label', t('preview_lang'));
		var preview = el('div', {'class': 'fp-preview'});
		function draw() {
			var l = lang.value === 'auto' ? look.value : lang.value;
			look.disabled = lang.value !== 'auto';
			function w(key) { return P.t(key, l); }
			// like the page: no form without accounts, no button without guests
			var people = ctx.state.accounts > 0, guest = ctx.settings.guest, gb = ctx.settings.guest_data / 1000;
			var gets = [ctx.settings.guest_time ? P.duration(ctx.settings.guest_time * 60, l) : null, gb ? gb >= 1 ? Number(gb.toFixed(1)) + ' GB' : ctx.settings.guest_data + ' MB' : null,
				ctx.settings.guest_down ? '↓ ' + P.rate(ctx.settings.guest_down) : null, ctx.settings.guest_up ? '↑ ' + P.rate(ctx.settings.guest_up) : null].filter(Boolean);
			preview.classList.toggle('dark', dark.input.checked);
			preview.setAttribute('lang', l === 'zh' ? 'zh-CN' : l);
			P.fillNode(preview, el('div', null, [el('strong', null, title.value.trim() || w('pv_title')), text.value.trim() ? el('p', null, text.value.trim()) : null,
				people || !guest ? [el('em', null, w('pv_user')), el('em', null, w('pv_password')), el('b', null, w('pv_sign_in'))] : null,
				guest ? [people ? el('small', null, w('pv_or')) : null, el('b', {'class': people ? 'second' : ''}, w('pv_guest')),
					gets.length ? el('small', null, P.fill(w('pv_guest_gets'), {what: gets.join(' · ')})) : null] : null,
				el('small', null, w('pv_manage'))]));
		}
		[title, text].forEach(function(n) { n.addEventListener('input', draw); });
		[lang, look, dark.input].forEach(function(n) { n.addEventListener('change', draw); });
		form = P.form(el('div', {'class': 'fp-form'}, [
			el('div', {'class': 'wide'}, P.field(t('page_title'), title, t('page_title_hint'))), el('div', {'class': 'wide'}, P.field(t('page_notice'), text, t('page_notice_hint'))),
			P.field(t('page_lang'), lang, t('page_lang_hint'))]), function() {
			return ctx.save({title: title.value.trim(), notice: text.value.trim(), lang: lang.value});
		}, ctx.reload);
		P.fillNode(panel, el('div', {'class': 'fp-two'}, [P.card(t('sign_in_page'), form.node),
			P.card(t('preview'), [el('div', {'class': 'fp-bar'}, [el('div', {'class': 'fp-grow'}, look), dark]), preview, P.note([t('preview_hint') + ' ', el('a', {href: A.pageUrl(), target: '_blank', rel: 'noopener'}, A.pageUrl())])])]));
		draw();
	}
	build();
	return {node: panel, load: null, reset: build, dirty: function() { return form.dirty(); }};
}
return baseclass.extend({create: create});
