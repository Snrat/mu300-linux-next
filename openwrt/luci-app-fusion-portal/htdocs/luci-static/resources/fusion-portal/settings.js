'use strict';
'require baseclass';
'require fusion-portal.api as A';
'require fusion-portal.common as P';

/* Strict verification, isolation, which ports ask for a sign-in, and the devices that never have to. */
var t = P.t, fill = P.fill, el = P.el;

function create(ctx) {
	var known = null, forms = {verification: null, ports: null};
	var boxes = {verification: el('div', {'class': 'fp-panel'}), ports: el('div', {'class': 'fp-panel'}), devices: el('div', {'class': 'fp-panel'})};
	/* Runs change(lost) after asking, if this browser would have to sign in again because of it. after: what is different then,
	 * {strict, exempt: this device, gated: its port}. never: refuse when it could not come back at all. */
	function mindful(title, after, never, change) {
		return ctx.whoami().then(function(me) {
			var s = ctx.settings, listed = !!me && s.trusted.some(function(d) { return d.mac === me.mac; });
			var now = {strict: s.strict, exempt: listed, gated: !!me && me.gated}, then = Object.assign({}, now, after);
			function open(x) { return !x.gated || x.exempt && !x.strict; }
			// switched off nothing is cut off; the switch asks its own questions later
			if (!me || !ctx.state.enabled || open(then) || !open(now) && !(then.strict && !now.strict)) return change(null);
			return P.askOwn(ctx, title, {ok: t('ok'), never: never && me.kind === 'wifi'}).then(function(ok) { return ok ? change('change') : Promise.reject({silent: true}); });
		});
	}
	function hinted(toggle, hint) { return el('div', null, [toggle, el('small', {'class': 'fp-hint'}, hint)]); }

	function verification(s) {
		var strict = P.toggle(t('strict'), s.strict), remember = P.toggle(t('remember'), s.remember), count = P.toggle(t('count_use'), s.count_use);
		var days = el('input', {type: 'text', inputmode: 'numeric', maxlength: 3, value: String(s.remember_days)});
		var hotspots = ctx.state.hotspots || [], warned = ctx.state.warnings || [];
		var isolated = hotspots.length > 0 && hotspots.every(function(h) { return h.isolate === true; }), isolate = hotspots.length ? P.toggle(t('isolate'), isolated) : null;
		function follow() { remember.input.disabled = !strict.input.checked; days.disabled = !strict.input.checked || !remember.input.checked; }
		strict.input.addEventListener('change', follow); remember.input.addEventListener('change', follow);
		follow();
		forms.verification = P.form(el('div', {'class': 'fp-switches'}, [hinted(strict, t('strict_hint')),
			hotspots.some(function(h) { return h.open; }) ? P.notice('warn', t('warn_strict_open')) : null, warned.indexOf('strict_events') >= 0 ? P.notice('bad', t('warn_strict_events')) : null,
			hinted(remember, t('remember_hint')), el('div', {'class': 'fp-form'}, P.field(t('remember_days'), days)),
			isolate ? hinted(isolate, t('isolate_hint')) : null, hinted(count, t('count_use_hint'))]), function() {
			var n = /^\d+$/.test(days.value.trim()) ? Number(days.value.trim()) : 0;
			if (n < 1 || n > 365) throw P.refuse('count', days, {n: 365});
			return mindful(t('strict'), {strict: strict.input.checked}, true, function(lost) {
				return ctx.save({strict: strict.input.checked, remember: remember.input.checked, remember_days: n, count_use: count.input.checked},
					{lost: lost, isolate: isolate && isolate.input.checked !== isolated ? {hotspots: hotspots, on: isolate.input.checked} : null});
			});
		}, ctx.reload);
		return P.card(t('verification'), forms.verification.node);
	}
	function portList() {
		var switches = [];
		if (!known) return P.card(t('ports'), P.note(t('loading')));
		forms.ports = P.form([P.note(t('ports_hint')), el('div', {'class': 'fp-list'}, known.ports.map(function(p) {
			var on = P.toggle(t('needs_sign_in'), p.gated, null, {disabled: p.kind !== 'wired', 'aria-label': p.name + ': ' + t('needs_sign_in')});
			if (p.kind === 'wired') switches.push({name: p.name, input: on.input});
			return el('div', {'class': 'fp-item'}, [el('div', null, [el('div', {'class': 'fp-name'}, [el('span', null, p.name), P.badge(t('port_' + p.kind)), p.up ? null : P.badge(t('port_down'))]),
				el('div', {'class': 'fp-sub'}, t('port_' + p.kind + '_hint'))]), el('div'), el('div', {'class': 'fp-actions'}, on)]);
		}))], function() {
			// an exempt port that is not plugged in now stays exempt
			var there = switches.map(function(x) { return x.name; }), free = switches.filter(function(x) { return !x.input.checked; }).map(function(x) { return x.name; });
			return ctx.whoami().then(function(me) {
				return mindful(t('ports'), me && me.kind === 'wired' ? {gated: free.indexOf(me.port) < 0} : {}, false, function(lost) {
					return ctx.save({exempt_ports: known.exempt.filter(function(name) { return there.indexOf(name) < 0; }).concat(free)}, {lost: lost});
				});
			});
		}, ctx.reload);
		return P.card(t('ports'), switches.length ? forms.ports.node : Array.prototype.slice.call(forms.ports.node.childNodes, 0, 2));
	}
	function devices(s) {
		function addOne() {
			var mac = el('input', {type: 'text', maxlength: 17, autocomplete: 'off', spellcheck: 'false', placeholder: 'aa:bb:cc:dd:ee:ff', 'data-focus': true}), name = el('input', {type: 'text', maxlength: 32, autocomplete: 'off'});
			return P.dialog({title: t('exempt_add'), ok: t('add'), body: el('div', {'class': 'fp-switches'}, [P.notice('warn', t('exempt_warning')), P.field(t('mac'), mac), P.field(t('exempt_name'), name)]), accept: function() {
				var address = A.mac(mac.value);
				if (!address) throw P.refuse('mac', mac);
				if (s.trusted.some(function(d) { return d.mac === address; })) throw P.refuse('listed', mac);
				return ctx.save({}, {trust: {mac: address, name: name.value.trim()}});
			}}).then(function(ok) { if (ok) return ctx.reload(); });
		}
		return P.card(t('exempt_devices'), [P.note(t('exempt_hint')), s.strict && s.trusted.length ? P.notice('warn', t('exempt_inactive')) : null,
			el('div', {'class': 'fp-list'}, s.trusted.length ? s.trusted.map(function(d) {
				return el('div', {'class': 'fp-item'}, [el('div', {'class': 'fp-name'}, [el('span', null, d.name || d.mac), s.strict ? P.badge(t('inactive')) : null]), el('div', {'class': 'fp-sub'}, d.name ? d.mac : ''),
					el('div', {'class': 'fp-actions'}, P.action(t('remove'), function() {
						return ctx.whoami().then(function(me) {
							return mindful(t('exempt_devices'), me && me.mac === d.mac ? {exempt: false} : {}, false, function(lost) {
								function run() { return A.distrust(d.section); }
								return lost ? ctx.leave(run) : run().then(ctx.reload);
							});
						});
					}))]);
			}) : el('div', {'class': 'fp-empty'}, t('exempt_none'))),
			el('div', {'class': 'fp-save'}, P.button(t('exempt_add'), addOne))]);
	}
	function dirty(name) { return !!forms[name] && forms[name].dirty(); }
	function build(force) {
		if (force === true || !dirty('verification')) P.fillNode(boxes.verification, verification(ctx.settings));
		if (force === true || !dirty('ports')) P.fillNode(boxes.ports, portList());
		P.fillNode(boxes.devices, devices(ctx.settings));
	}
	build();
	return {node: el('div', {'class': 'fp-panel'}, [boxes.verification, boxes.ports, boxes.devices]), load: function() { return A.ports(false); }, reset: build,
		dirty: function() { return dirty('verification') || dirty('ports'); }, paint: function(ports) {
			var news = JSON.stringify([ports.ports, ports.exempt]) !== JSON.stringify(known && [known.ports, known.exempt]);
			// a port that comes or goes redraws its list, but never under somebody's hands
			if (!news || known && (dirty('ports') || boxes.ports.contains(document.activeElement))) return;
			known = {ports: ports.ports || [], exempt: ports.exempt || []};
			P.fillNode(boxes.ports, portList());
		}};
}
return baseclass.extend({create: create});
