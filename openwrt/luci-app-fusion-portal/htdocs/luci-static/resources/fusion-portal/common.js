'use strict';
'require baseclass';
'require mu300.common as M';
'require fusion-portal.i18n as I';

/* Building blocks of the sign-in back-office: nodes, buttons, switches, dialogs, number formats and the style sheet.
 * Names, host names, titles and log entries come from people on the hotspot. They reach the page only through
 * textContent and value, never as HTML, and never through M.translate, M.toast(text) or M.confirmBox: those replace
 * known Chinese words inside any text, so an account called 短信 would be shown under another name. */

var t = I.t, fill = I.fill;

function add(node, children) {
	(Array.isArray(children) ? children : [children]).forEach(function(child) {
		if (Array.isArray(child)) add(node, child);
		else if (child != null && child !== false && child !== '') node.append(child instanceof Node ? child : document.createTextNode(String(child)));
	});
	return node;
}
// el('div', {class, title, onclick, ...}, children): strings among the children become text nodes
function el(tag, attrs, children) {
	var node = document.createElement(tag);
	Object.keys(attrs || {}).forEach(function(name) {
		var value = attrs[name];
		if (value == null || value === false) return;
		if (name === 'class') node.className = value;
		else if (name.slice(0, 2) === 'on') node.addEventListener(name.slice(2), value);
		else if (name === 'value' || name === 'checked' || name === 'disabled' || name === 'hidden') node[name] = value;
		else node.setAttribute(name, value === true ? '' : String(value));
	});
	return add(node, children);
}
function fillNode(node, children) {
	node.replaceChildren();
	return add(node, children);
}
// A list is rebuilt every few seconds while it is looked at: a control that had the focus (named by data-fp) gets it back.
function repaint(node, children) {
	var focused = node.contains(document.activeElement) ? document.activeElement.getAttribute('data-fp') : null;
	fillNode(node, children);
	if (focused) Array.prototype.some.call(node.querySelectorAll('[data-fp]'), function(control) {
		if (control.getAttribute('data-fp') !== focused) return false;
		control.focus({preventScroll: true});
		return true;
	});
	return node;
}
function button(label, onclick, cls, attrs) {
	return el('button', Object.assign({type: 'button', 'class': 'mud-btn' + (cls ? ' ' + cls : ''), onclick: onclick}, attrs || {}), label);
}
// one action at a time per button; the failure is shown, never swallowed
function action(label, run, cls, attrs) {
	var node = button(label, function() {
		if (node.disabled) return;
		node.disabled = true;
		M.busy(node, true);
		return Promise.resolve().then(run).catch(failed).finally(function() { node.disabled = false; M.busy(node, false); });
	}, cls, attrs);
	return node;
}
function toggle(label, on, changed, attrs) {
	var input = el('input', Object.assign({type: 'checkbox', checked: !!on}, attrs || {}));
	if (changed) input.addEventListener('change', function() { changed(input.checked, input); });
	var node = el('label', {'class': 'mud-boot-toggle fp-toggle'}, [input, el('i'), el('span', null, label)]);
	node.input = input;
	return node;
}
// target: the input the label belongs to, when control is a box around it
function field(label, control, hint, target) {
	target = target || control;
	var id = target.id || (target.id = 'fp-' + (++field.count));
	return el('div', {'class': 'fp-field'}, [el('label', {'for': id}, label), control, hint ? el('small', null, hint) : null]);
}
field.count = 0;
function select(options, value) {
	var node = el('select', null, options.map(function(option) { return el('option', {value: String(option[0])}, option[1]); }));
	node.value = value == null ? '' : String(value);
	return node;
}
function badge(text, kind) { return el('span', {'class': 'fp-badge' + (kind ? ' ' + kind : '')}, text); }
function card(title, children, attrs) {
	return el('section', Object.assign({'class': 'mud-card'}, attrs || {}), [title ? el('h3', null, title) : null, children]);
}
function note(text, cls) { return el('p', {'class': 'mud-note' + (cls ? ' ' + cls : '')}, text); }
function notice(kind, text, extra) {
	return el('div', {'class': 'fp-notice ' + kind, role: kind === 'bad' ? 'alert' : 'status'}, [el('span', null, text), extra || null]);
}
function pair(label, value) { return el('div', {'class': 'mud-r'}, [el('span', {'class': 'mud-k'}, label), el('span', {'class': 'mud-v'}, value)]); }

/* ---- this browser's own way back ---- */
// several texts as one paragraph
function say() { return Array.prototype.map.call(arguments, function(key) { return t(key); }).join(I.lang() === 'zh' ? '' : ' '); }
// how somebody behind the gate gets to these pages: "Manage this device" takes no default password, so what is left then is
// an account that may manage, and without one only the computer on the USB cable
function wayBack(state) { return !state.default_password ? 'way_manage' : state.managers > 0 ? 'way_account' : 'way_none'; }
function passwordLink() { return el('a', {'class': 'mud-btn', href: L.url('admin/system/admin/password')}, t('change_password')); }
// a change after which this device has to sign in again. Resolves to false when somebody who has only this phone would not
// get back at all, or does not want it
function askOwn(ctx, title, opts) {
	var way = wayBack(ctx.state);
	if (way === 'way_none' && opts.never) return dialog({title: title, cancel: null, ok: t('close'), body: [el('p', null, say('own_never', 'first_password')), passwordLink()]}).then(function() { return false; });
	return ask(title, say('own_device', way), {ok: opts.ok, danger: true});
}

/* ---- messages ---- */
function toast(text, type) {
	var handle = M.toast('', {type: type || 'info', timeout: type === 'error' ? 6000 : 3500});
	var box = document.getElementById('mud-toasts');
	// M.toast would translate the text, see above: set it as it is
	if (box && box.lastChild) box.lastChild.lastChild.textContent = text;
	return handle;
}
function failed(error) {
	if (error && error.silent) return;
	toast(I.error(error), 'error');
}

/* A dialog in the look of M.confirmBox that can hold a form. opts: {title, body, ok, cancel (null: none), danger, wide,
 * accept()}. accept may return a promise; when it rejects the dialog stays open and shows why. Resolves to true or false. */
function dialog(opts) {
	return new Promise(function(resolve) {
		var before = document.activeElement;
		var problem = el('div', {'class': 'fp-problem', role: 'alert', hidden: true});
		var ok = el('button', {type: 'submit', 'class': 'mud-btn ' + (opts.danger ? 'warn' : 'on')}, opts.ok || t('ok'));
		var cancel = opts.cancel === null ? null : button(opts.cancel || t('cancel'), function() { close(false); });
		var title = el('h4', {id: 'fp-dialog-title'}, opts.title);
		var form = el('form', {'class': 'mud-dlg fp-dialog' + (opts.wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true',
			'aria-labelledby': 'fp-dialog-title', novalidate: true, autocomplete: 'off'},
			[title, el('div', {'class': 'fp-dialog-body'}, opts.body), problem, el('div', {'class': 'mud-dlg-btns'}, [cancel, ok])]);
		var wrap = el('div', {'class': 'mud-dlg-wrap mud fp'}, form), pending = false;
		function close(result) {
			document.removeEventListener('keydown', key, true);
			wrap.remove();
			if (before && before.isConnected && before.focus) before.focus();
			resolve(result);
		}
		function key(event) {
			if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); if (!pending && cancel) close(false); return; }
			if (event.key !== 'Tab') return;
			// the page behind the dialog is not reachable by keyboard
			var stops = Array.prototype.filter.call(form.querySelectorAll('button,input,select,textarea,a[href]'), function(node) {
				return !node.disabled && node.offsetParent !== null; });
			if (!stops.length) return;
			var first = stops[0], last = stops[stops.length - 1];
			if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
			else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
			else if (!form.contains(document.activeElement)) { event.preventDefault(); first.focus(); }
		}
		form.addEventListener('submit', function(event) {
			event.preventDefault();
			if (pending) return;
			pending = true; problem.hidden = true; ok.disabled = true; M.busy(ok, true);
			Promise.resolve().then(opts.accept || function() {}).then(function() { close(true); }, function(error) {
				problem.textContent = I.error(error); problem.hidden = false;
				if (error && error.field) error.field.focus();
			}).finally(function() { pending = false; ok.disabled = false; M.busy(ok, false); });
		});
		wrap.addEventListener('mousedown', function(event) { if (event.target === wrap && !pending && cancel && !opts.sticky) close(false); });
		document.addEventListener('keydown', key, true);
		document.body.appendChild(wrap);
		var start = form.querySelector('[data-focus]') || (opts.danger ? cancel : null) || form.querySelector('.fp-dialog-body input,.fp-dialog-body select,.fp-dialog-body textarea') || ok;
		start.focus();
	});
}
function ask(title, text, opts) {
	return dialog(Object.assign({title: title, body: String(text).split('\n').map(function(line) { return el('p', null, line); })}, opts || {}));
}
// what the form refuses: the message stays in the dialog and the field gets the focus
function refuse(code, control, vars) {
	var error = new Error(code);
	error.code = code; error.field = control; error.vars = vars;
	return error;
}

/* Settings that are saved together: the button wakes up with the first change, and what the page refuses is said beside
 * it. after() runs once the form counts as clean again, so that the page may draw it anew with what was stored. */
function form(children, save, after) {
	var changed = false, state = el('span', {'class': 'fp-sub', role: 'status'});
	var problem = el('div', {'class': 'fp-problem', role: 'alert', hidden: true});
	var ok = el('button', {type: 'submit', 'class': 'mud-btn on', disabled: true}, t('save_apply')), pending = false;
	var node = el('form', {novalidate: true, autocomplete: 'off'}, [children, problem, el('div', {'class': 'fp-save'}, [ok, state])]);
	function mark() { changed = true; if (pending) return; ok.disabled = false; state.textContent = t('unsaved'); }
	node.addEventListener('input', mark); node.addEventListener('change', mark);
	node.addEventListener('submit', function(event) {
		event.preventDefault();
		if (pending || !changed) return;
		pending = true; problem.hidden = true; ok.disabled = true; M.busy(ok, true); state.textContent = t('applying');
		changed = false;
		Promise.resolve().then(save).then(function() { state.textContent = ''; toast(t('saved'), 'success'); return after && after(); }, function(error) {
			changed = true;
			if (error && error.silent) { state.textContent = ''; return; }
			problem.textContent = I.error(error); problem.hidden = false;
			if (error && error.field) error.field.focus();
		}).catch(failed).finally(function() { pending = false; M.busy(ok, false); if (changed) mark(); });
	});
	return {node: node, mark: mark, dirty: function() { return changed; }};
}

/* ---- files and the clipboard ---- */
function download(name, text, type) {
	var url = URL.createObjectURL(new Blob([text], {type: type || 'text/plain;charset=utf-8'}));
	var link = el('a', {href: url, download: name});
	document.body.append(link); link.click(); link.remove();
	setTimeout(function() { URL.revokeObjectURL(url); }, 1000);
}
// LuCI is served over plain HTTP, where navigator.clipboard does not exist
function copy(text) {
	if (window.isSecureContext && navigator.clipboard) return navigator.clipboard.writeText(text);
	var area = el('textarea', {readonly: true, 'class': 'fp-offscreen', value: text});
	(document.querySelector('.fp-dialog') || document.body).append(area);
	area.select();
	var done = document.execCommand('copy');
	area.remove();
	return done ? Promise.resolve() : Promise.reject(refuse('copy_failed'));
}

/* ---- numbers ---- */
function bytes(n) { return n == null ? '-' : M.fmtTrafficBytes(n); }
// minutes and more, rounded so that "119 min 50 s left" reads 2 h
function duration(seconds, as) {
	function say(key, n) { return fill(t(key, as), {n: n}); }
	if (seconds == null) return '-';
	if (seconds < 60) return say('n_seconds', Math.max(0, Math.round(seconds)));
	var minutes = Math.round(seconds / 60), days = Math.floor(minutes / 1440), hours = Math.floor(minutes % 1440 / 60), rest = minutes % 60;
	return [days ? say(days === 1 ? 'n_day' : 'n_days', days) : null, hours ? say(hours === 1 ? 'n_hour' : 'n_hours', hours) : null, rest && !days ? say('n_minutes', rest) : null].filter(Boolean).join(' ');
}
function rate(kbit) {
	if (!kbit) return t('unlimited');
	return kbit >= 1000 ? Number((kbit / 1000).toFixed(kbit % 1000 ? 1 : 0)) + ' Mbps' : kbit + ' kbps';
}
function two(n) { return (n < 10 ? '0' : '') + n; }
// the browser's own time zone, always in the same order
function time(seconds, full) {
	var d = new Date(seconds * 1000), now = new Date();
	var day = d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate()), clock = two(d.getHours()) + ':' + two(d.getMinutes()) + (full ? ':' + two(d.getSeconds()) : '');
	return !full && d.toDateString() === now.toDateString() ? clock : day + ' ' + clock;
}

/* ---- style ---- */
var CSS = `
.fp [hidden]{display:none!important}.fp-dialog,.fp .fp-dialog *{box-sizing:border-box}
.fp>h2{margin:0 0 4px}.fp .mud-note{color:var(--text-muted,var(--text-light,#777));line-height:1.55}.fp>.mud-note{margin:0 0 12px;font-size:.8rem}
.fp-tabs{display:flex;gap:4px;overflow-x:auto;margin:0 0 14px;padding:4px;border-radius:calc(var(--radius-base,.5rem) + .25rem);background:var(--surface-sunken,rgba(127,127,127,.08));scrollbar-width:none}
.fp-tabs::-webkit-scrollbar{display:none}
.fp-tabs button{flex:1 0 auto;min-height:36px;padding:6px 14px;border:0;border-radius:var(--radius-base,.5rem);background:transparent;color:var(--text-muted,var(--text-light,#666));font:inherit;font-weight:600;white-space:nowrap;cursor:pointer;box-shadow:none}
.fp-tabs button[aria-selected=true]{background:var(--surface,var(--background,#fff));color:var(--text,#222);box-shadow:0 1px 3px rgba(0,0,0,.12)}
.fp-tabs button:focus-visible,.fp .mud-btn:focus-visible{outline:2px solid var(--brand,var(--primary,#2f7bf6));outline-offset:1px}
.fp-panel{display:grid;gap:12px}.fp-panel[hidden]{display:none}.fp>.fp-panel:not(:empty){margin-bottom:12px}.fp-panel>*{min-width:0}
.fp-two{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:12px}
.fp-hero{display:flex;flex-wrap:wrap;gap:14px 28px;align-items:center;justify-content:space-between;padding:16px 20px}
.fp-hero-text{flex:1 1 260px;min-width:0}.fp-hero-text b{display:block;font-size:1.25rem;line-height:1.3}
.fp-hero-text span{color:var(--text-muted,var(--text-light,#777));font-size:.82rem}
.fp .mud-dot.bad{background:var(--danger,#e25555)}
.fp-toggle{line-height:1.4}.fp-hero .fp-toggle{font-weight:600}
.fp-list{display:grid}
.fp-item{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1.3fr) minmax(0,1fr);gap:6px 18px;align-items:center;padding:12px 2px;border-top:1px solid color-mix(in oklab,var(--hairline,var(--border,#ddd)) 70%,transparent)}
.fp-item:first-child{border-top:0}.fp-accounts .fp-item{grid-template-columns:minmax(0,1.2fr) minmax(0,.9fr) minmax(0,1.6fr)}
.fp-item>*{min-width:0}
.fp-name{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;font-weight:650;overflow-wrap:anywhere}
.fp-sub{font-size:.75rem;color:var(--text-muted,var(--text-light,#777));overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
.fp-facts{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:.78rem;font-variant-numeric:tabular-nums}
.fp-facts span{color:var(--text-muted,var(--text-light,#777))}.fp-facts b{font-weight:600;color:var(--text,#222)}
.fp-actions{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end;align-items:center}
.fp-bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:8px}
.fp-bar .fp-grow{flex:1 1 180px;min-width:0}
.fp .mud-btn{min-height:34px;margin:0;line-height:1.35;box-shadow:none;text-transform:none;font-weight:500;width:auto}
.fp-item .mud-btn{padding:5px 10px;font-size:.78rem}
.fp-badge{display:inline-block;padding:1px 8px;border-radius:99px;background:var(--surface-sunken,rgba(127,127,127,.12));color:var(--text-muted,var(--text-light,#666));font-size:.7rem;font-weight:600;line-height:1.6;white-space:nowrap}
.fp-badge.good{--fp-tone:var(--success,#2fbf71)}.fp-badge.warn{--fp-tone:var(--warning,#e8a33d)}.fp-badge.bad{--fp-tone:var(--danger,#e25555)}.fp-badge.brand{--fp-tone:var(--brand,var(--primary,#2f7bf6))}
.fp-badge.good,.fp-badge.warn,.fp-badge.bad,.fp-badge.brand{color:color-mix(in srgb,var(--fp-tone) 50%,var(--text,#222));background:color-mix(in srgb,var(--fp-tone) 15%,transparent)}
.fp-badge.warn{color:color-mix(in srgb,var(--fp-tone) 35%,var(--text,#222))}
.fp-notice{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;justify-content:space-between;padding:10px 14px;border-radius:var(--radius-base,.5rem);border:1px solid color-mix(in srgb,var(--fp-tone) 40%,transparent);border-left-width:4px;background:color-mix(in srgb,var(--fp-tone) 8%,transparent);--fp-tone:var(--info,var(--brand,#2f7bf6));font-size:.82rem;line-height:1.55;overflow-wrap:anywhere}
.fp-notice>span{flex:1 1 220px;min-width:0;white-space:pre-line}
.fp-notice.warn{--fp-tone:var(--warning,#e8a33d)}.fp-notice.bad{--fp-tone:var(--danger,#e25555)}.fp-notice.good{--fp-tone:var(--success,#2fbf71)}
.fp-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 16px}
.fp-form>.wide,.fp-form>.fp-toggle{grid-column:1/-1}
.fp-field{display:flex;flex-direction:column;gap:5px;min-width:0}
.fp-field label{margin:0;padding:0;width:auto;float:none;text-align:left;font-size:.78rem;font-weight:600;color:var(--text-muted,var(--text-light,#777))}
.fp-field small,.fp-hint{font-size:.72rem;line-height:1.5;color:var(--text-muted,var(--text-light,#777));overflow-wrap:anywhere}
.fp input:not([type=checkbox]):not([type=file]),.fp select,.fp textarea{box-sizing:border-box;width:100%;max-width:100%;min-width:0;min-height:38px;height:auto;margin:0;padding:7px 10px;border:1px solid var(--hairline,var(--border,#ccc));border-radius:var(--radius-base,.5rem);background-color:var(--surface,var(--background,#fff));color:var(--text,#222);font:inherit;font-size:.85rem;line-height:1.4;box-shadow:none}
.fp select{padding-right:30px;text-overflow:ellipsis}
.fp textarea{resize:vertical;min-height:84px}
.fp input:focus,.fp select:focus,.fp textarea:focus{outline:2px solid var(--brand,var(--primary,#2f7bf6));outline-offset:0}
.fp input[aria-invalid=true]{border-color:var(--danger,#e25555)}
.fp-unit{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:6px}.fp .fp-unit select{width:auto;min-width:88px}
.fp-switches{display:grid;gap:14px}.fp-switches .fp-hint{display:block;margin:4px 0 0 50px}
.fp-meter{height:5px;border-radius:3px;background:var(--surface-sunken,rgba(127,127,127,.18));overflow:hidden;margin-top:5px;max-width:260px}
.fp-meter i{display:block;height:100%;border-radius:3px;background:var(--brand,var(--primary,#2f7bf6))}.fp-meter.full i{background:var(--danger,#e25555)}
.fp-empty{padding:22px 8px;text-align:center;color:var(--text-muted,var(--text-light,#777));font-size:.84rem}
.fp-save{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:14px}
.fp-dialog{max-width:480px;max-height:calc(100vh - 40px);max-height:calc(100dvh - 40px);display:flex;flex-direction:column;margin:0}
.fp-dialog.wide{max-width:680px}
.fp-dialog-body{overflow:auto;overscroll-behavior:contain;font-size:.84rem;line-height:1.6;color:var(--text,#222);padding:2px}
.fp-dialog-body p{margin:0 0 8px;overflow-wrap:anywhere}
.fp-problem{margin-top:10px;padding:8px 12px;border-radius:var(--radius-base,.5rem);color:var(--danger,#d64545);background:color-mix(in srgb,var(--danger,#e25555) 10%,transparent);font-size:.82rem;overflow-wrap:anywhere}
.fp-table{width:100%;border-collapse:collapse;font-size:.8rem;font-variant-numeric:tabular-nums}
.fp-table th,.fp-table td{padding:6px 8px;text-align:left;border-bottom:1px solid color-mix(in oklab,var(--hairline,var(--border,#ddd)) 60%,transparent);overflow-wrap:anywhere;vertical-align:top}
.fp-table th{font-weight:600;color:var(--text-muted,var(--text-light,#777));font-size:.72rem}
.fp-scroll{max-height:320px;overflow:auto}
.fp-secret{font-family:var(--font-mono,ui-monospace,monospace);letter-spacing:.02em}
.fp-log{display:grid}
.fp-event{display:grid;grid-template-columns:9.5em minmax(0,1fr);gap:2px 14px;padding:8px 2px;border-top:1px solid color-mix(in oklab,var(--hairline,var(--border,#ddd)) 60%,transparent);font-size:.8rem}
.fp-event:first-child{border-top:0}.fp-event time{color:var(--text-muted,var(--text-light,#777));font-variant-numeric:tabular-nums;font-size:.76rem;padding-top:2px}
.fp-event div{min-width:0;overflow-wrap:anywhere}
.fp-chips{display:flex;gap:6px;flex-wrap:wrap}
.fp-chips button{padding:4px 12px;min-height:30px;border-radius:99px;border:1px solid var(--hairline,var(--border,#ccc));background:transparent;color:var(--text,#222);font:inherit;font-size:.76rem;cursor:pointer;margin:0;box-shadow:none;line-height:1.4}
.fp-chips button[aria-pressed=true]{background:var(--brand,var(--primary,#2f7bf6));border-color:var(--brand,var(--primary,#2f7bf6));color:var(--on-brand,#fff)}
.fp-preview{position:relative;overflow:hidden;display:flex;justify-content:center;max-width:390px;margin:0 auto;padding:96px 22px 18px;border-radius:var(--radius-base,.5rem);background:#0b3b36;color:#f3fbf6}
.fp-preview>div{position:relative;width:100%;max-width:340px;display:grid;gap:10px;min-width:0}
.fp-pv-mark{position:absolute;top:0;right:0;width:204px;height:204px;color:#c6f452}
.fp-preview strong{font-size:1.9rem;line-height:1.1;font-weight:700;letter-spacing:-.025em;color:#f3fbf6;overflow-wrap:anywhere;text-wrap:balance}.fp-preview strong.long{font-size:1.35rem;line-height:1.2;letter-spacing:-.015em}
.fp-preview strong i{font-style:normal;color:#c6f452}
.fp-preview p{margin:0 0 12px;white-space:pre-wrap;overflow-wrap:anywhere;color:#a9cbc0;font-size:.88rem;line-height:1.5}
.fp-preview .fp-pv-nobody{color:#f3fbf6}
.fp-pv-row{display:flex;align-items:center;gap:12px;padding:12px 16px;border-radius:18px;border:1px solid rgba(214,246,229,.22);background:rgba(214,246,229,.08)}
.fp-pv-row div{flex:1;min-width:0}.fp-pv-row b{display:block;font-size:.95rem;font-weight:650;line-height:1.35;overflow-wrap:anywhere}.fp-pv-row span{display:block;font-size:.78rem;line-height:1.45;color:#a9cbc0;overflow-wrap:anywhere}
.fp-pv-row svg{flex:none;width:18px;height:18px}.fp-pv-row.first{background:#c6f452;border-color:#c6f452;color:#06211e}.fp-pv-row.first span{color:#2f4a17}
.fp-preview em{font-style:normal;border:1px solid rgba(214,246,229,.22);border-radius:14px;padding:12px 14px;font-size:.85rem;color:#a9cbc0;background:rgba(214,246,229,.08)}
.fp-pv-go{text-align:center;border-radius:18px;padding:13px;font-size:.92rem;font-weight:650;background:#c6f452;color:#06211e}
.fp-preview small{text-align:center;color:#a9cbc0;font-size:.76rem;padding-top:6px}
.fp-offscreen{position:fixed!important;left:-9999px;top:0;width:10px!important;height:10px!important}
@media(max-width:760px){.fp-item,.fp-accounts .fp-item{grid-template-columns:minmax(0,1fr)}.fp-item .fp-actions{justify-content:flex-start}.fp-event{grid-template-columns:minmax(0,1fr)}}
@media(max-width:520px){.fp-form{grid-template-columns:minmax(0,1fr)}.fp-hero{padding:14px 16px}.fp-dialog .mud-dlg-btns .mud-btn{flex:1 1 auto}.fp-tabs button{padding:6px 12px}}
.fp-print{display:none}
@media print{body.fp-printing>*{display:none!important}body.fp-printing>.fp-print{display:block!important;color:#000;background:#fff}}
`;
function style() {
	M.injectCss();
	if (!document.getElementById('fp-style')) document.head.append(el('style', {id: 'fp-style'}, CSS));
}

return baseclass.extend({
	el: el, fillNode: fillNode, repaint: repaint, button: button, action: action, toggle: toggle, field: field, select: select, badge: badge, card: card, note: note,
	notice: notice, pair: pair, say: say, wayBack: wayBack, passwordLink: passwordLink, askOwn: askOwn, toast: toast, failed: failed, dialog: dialog, ask: ask, refuse: refuse, form: form, reason: I.error, lang: I.lang, download: download, copy: copy,
	bytes: bytes, duration: duration, rate: rate, time: time, style: style, t: t, fill: fill
});
