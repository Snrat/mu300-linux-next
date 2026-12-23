'use strict';
'require view';
'require mu300.common as M';
'require mu300.refresh as R';
'require fusion-portal.api as A';
'require fusion-portal.common as P';
'require fusion-portal.overview as Overview';
'require fusion-portal.devices as Devices';
'require fusion-portal.accounts as Accounts';
'require fusion-portal.guests as Guests';
'require fusion-portal.log as Log';
'require fusion-portal.page as Page';
'require fusion-portal.settings as Settings';

/* Network > 上网认证. One view with seven tabs; the tab stays in the address (#accounts). While the page is visible it asks
 * for what the open tab shows every five seconds; a hidden or closed page asks for nothing. */
var TABS = [['overview', Overview], ['devices', Devices], ['accounts', Accounts], ['guests', Guests], ['log', Log], ['page', Page], ['settings', Settings]];
var t = P.t, el = P.el, EVERY = 5000;

function problem(error) {
	return P.notice('bad', P.reason(error), error && error.code === 'unreachable' ? el('a', {'class': 'mud-btn on', href: A.pageUrl() + 'manage'}, t('unlock_again')) : null);
}

return view.extend({
	load: function() {
		// a failed settings read must not end as a form full of defaults that could be saved
		return Promise.all([A.status().catch(A.offline), A.settings()]).catch(function(error) {
			if (error.code !== 'unreachable') throw error;
			return null;
		});
	},
	render: function(data) {
		var self = this, tabs = {}, strip, current = null, panel = el('div'), alert = el('div', {'class': 'fp-panel'}), visitor = null;
		P.style(); M.localizeMenu();
		if (!data) return el('div', {'class': 'mud fp'}, [el('h2', null, t('portal')), problem({code: 'unreachable'})]);
		var ctx = {
			state: data[0], settings: data[1], names: null, me: null, mine: null,
			refresh: load,
			go: function(name) { return open(name); },
			// the device this browser runs on, {mac, port, kind, gated}, or null. Asked once, and again when settings changed
			whoami: function() {
				visitor = visitor || A.ports(true).then(function(r) {
					var tab = tabs[current];
					ctx.me = r.client || null;
					// marked at once, not with the next round of questions
					if (tab && 'value' in tab) paint(current, tab.value);
					return ctx.me;
				}, function() { visitor = null; return null; });
				return visitor;
			},
			// stores settings and waits until they are in force; reload() then shows what is stored. opts.lost: this browser
			// is behind the gate afterwards; 'on' when it was not there before
			save: function(values, opts) {
				return A.save(values, opts).then(function() { if (opts && opts.lost) farewell(opts.lost); });
			},
			// runs what takes this browser's own access away: the answer may not arrive any more
			leave: function(run) {
				var done = Promise.resolve().then(run).catch(function(error) { if (error.code !== 'unreachable') throw error; });
				return Promise.race([done, A.wait(4000)]).then(function() { farewell('change'); });
			},
			reload: function() {
				if (self.disposed) return Promise.resolve();
				return Promise.all([A.settings(), A.status().catch(A.offline)]).then(function(now) {
					ctx.settings = now[0]; ctx.state = now[1]; visitor = null;
					ctx.whoami();
					// forms with unsaved changes keep them
					Object.keys(tabs).forEach(function(name) { if (tabs[name].reset) tabs[name].reset(); });
					return load();
				}, trouble);
			}
		};
		// what the lists mark and the dialogs ask about; it is not worth waiting for
		ctx.whoami();
		function paint(name, value) {
			if (self.disposed || name !== current) return;
			alert.replaceChildren(); tabs[name].value = value;
			// five hundred log lines are not drawn again every five seconds for nothing
			var seen = JSON.stringify([ctx.state, value, ctx.me]);
			if (!tabs[name].paint || tabs[name].seen === seen) return;
			tabs[name].seen = seen;
			tabs[name].paint(value);
		}
		function trouble(error) {
			if (!self.disposed) P.fillNode(alert, problem(error));
		}
		function request() {
			var name = current, tab = tabs[name];
			return Promise.all([A.status().catch(A.offline), tab.load ? tab.load(ctx) : null]).then(function(got) { ctx.state = got[0]; return {name: name, value: got[1]}; });
		}
		function load() {
			if (self.disposed) return Promise.resolve();
			return request().then(function(got) { paint(got.name, got.value); }, function(error) { trouble(error); });
		}
		// this browser is behind the gate now: say how it gets back in instead of failing every five seconds
		function farewell(how) {
			self.unload();
			P.fillNode(self.root, [el('h2', null, t('portal')), P.card(t(how === 'on' ? 'lost_title' : 'lost_title_change'), [P.notice('info', P.say('lost_text', P.wayBack(ctx.state))), el('div', {'class': 'fp-save'}, [
				el('a', {'class': 'mud-btn on', href: A.pageUrl()}, t('lost_open')), P.button(t('lost_reload'), function() { window.location.reload(); })])])]);
		}
		function mount(name) {
			if (!tabs[name]) {
				var module = TABS.filter(function(tab) { return tab[0] === name; })[0][1], tab = tabs[name] = module.create(ctx);
				tab.node.id = 'fp-panel-' + name;
				tab.node.setAttribute('role', 'tabpanel'); tab.node.setAttribute('aria-labelledby', 'fp-tab-' + name);
				panel.append(tab.node);
				// not before there is something to point to
				strip.children[TABS.indexOf(TABS.filter(function(tab) { return tab[0] === name; })[0])].setAttribute('aria-controls', tab.node.id);
			}
			current = name;
			Object.keys(tabs).forEach(function(other) { tabs[other].node.hidden = other !== name; });
			Array.prototype.forEach.call(strip.children, function(button) {
				var selected = button.id === 'fp-tab-' + name;
				button.setAttribute('aria-selected', String(selected)); button.tabIndex = selected ? 0 : -1;
				if (selected && button.isConnected) button.scrollIntoView({block: 'nearest', inline: 'nearest'});
			});
		}
		function open(name) {
			var leaving = tabs[current];
			if (name === current) return Promise.resolve(true);
			return (leaving && leaving.dirty && leaving.dirty() ? P.ask(t('leave_unsaved'), t('leave_text'), {ok: t('discard'), danger: true}) : Promise.resolve(true)).then(function(ok) {
				if (!ok) return false;
				if (leaving && leaving.dirty && leaving.dirty()) leaving.reset(true);
				mount(name);
				window.history.replaceState(window.history.state, '', '#' + name);
				return load().then(function() { return true; });
			});
		}
		strip = el('div', {'class': 'fp-tabs', role: 'tablist', 'aria-label': t('tabs'), onkeydown: function(event) {
			var step = {ArrowRight: 1, ArrowLeft: -1, Home: -99, End: 99}[event.key];
			if (!step) return;
			event.preventDefault();
			var at = Array.prototype.indexOf.call(strip.children, document.activeElement);
			var next = strip.children[Math.abs(step) === 99 ? (step < 0 ? 0 : TABS.length - 1) : (at + step + TABS.length) % TABS.length];
			open(next.id.slice(7)).then(function(ok) { if (ok) next.focus(); });
		}}, TABS.map(function(tab) {
			return el('button', {type: 'button', id: 'fp-tab-' + tab[0], role: 'tab', onclick: function() { return open(tab[0]).catch(P.failed); }}, t('tab_' + tab[0]));
		}));
		self.root = el('div', {'class': 'mud fp'}, [el('h2', null, t('portal')), P.note(t('intro')), strip, alert, panel]);
		self.disposed = false;
		var wanted = window.location.hash.slice(1);
		mount(TABS.some(function(tab) { return tab[0] === wanted; }) ? wanted : 'overview');
		self.guard = function(event) {
			if (!self.root.isConnected) return window.removeEventListener('beforeunload', self.guard);
			if (tabs[current].dirty && tabs[current].dirty()) event.preventDefault();
		};
		window.addEventListener('beforeunload', self.guard);
		self.stop = R.poll(request, function(got) { paint(got.name, got.value); }, function() { return EVERY; }, trouble, null,
			function() { return !self.disposed && self.root.isConnected; });
		return self.root;
	},
	unload: function() {
		this.disposed = true;
		if (this.stop) this.stop();
		window.removeEventListener('beforeunload', this.guard);
	},
	handleSaveApply: null, handleSave: null, handleReset: null
});
