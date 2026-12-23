'use strict';
'require baseclass';
'require fusion-portal.common as P';

/* The limits an account, a batch of accounts and the guests have in common. An empty field or 0 means no limit; what is
 * read back is in the units of the settings: minutes, MB and kbit/s. */
var t = P.t, el = P.el;
var TIME = [[1, 'minutes'], [60, 'hours'], [1440, 'days']], DATA = [[1, 'MB'], [1000, 'GB']], RATE = [[1, 'kbit/s'], [1000, 'Mbit/s']];
var MAX = {time: 525600, data: 10000000, rate: 10000000, devices: 250}, RATE_MIN = 64;

// a number with its unit; shown in the largest unit that needs no fraction
function amount(value, units, max, preset) {
	var input = el('input', {type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: t('unlimited'), maxlength: 12});
	var choice = P.select(units.map(function(u) { return [u[0], units === TIME ? t('unit_' + u[1]) : u[1]]; }));
	function set(value) {
		var unit = units[value ? 0 : preset || 0];
		units.forEach(function(u) { if (value && value % u[0] === 0) unit = u; });
		input.value = value ? String(value / unit[0]) : ''; choice.value = String(unit[0]);
	}
	set(Number(value) || 0);
	choice.setAttribute('aria-label', t('unit'));
	var node = el('div', {'class': 'fp-unit'}, [input, choice]);
	return {node: node, input: input, set: set, read: function() {
		var text = input.value.trim().replace(',', '.');
		input.removeAttribute('aria-invalid');
		if (text === '') return 0;
		var number = /^\d+(\.\d+)?$/.test(text) ? Math.round(Number(text) * Number(choice.value)) : NaN;
		// 0.2 kbit/s would round to 0, which means no limit
		if (!(number <= max) || number === 0 && Number(text) > 0) { input.setAttribute('aria-invalid', 'true'); throw P.refuse('number', input); }
		if (units === RATE && number && number < RATE_MIN) { input.setAttribute('aria-invalid', 'true'); throw P.refuse('speed', input, {n: RATE_MIN}); }
		return number;
	}};
}
function whole(value, max) {
	var input = el('input', {type: 'text', inputmode: 'numeric', autocomplete: 'off', placeholder: t('unlimited'), maxlength: 4, value: value ? String(value) : ''});
	return {node: input, input: input, read: function() {
		var text = input.value.trim();
		input.removeAttribute('aria-invalid');
		if (text === '') return 0;
		if (!/^\d+$/.test(text) || Number(text) > max) { input.setAttribute('aria-invalid', 'true'); throw P.refuse('number', input); }
		return Number(text);
	}};
}
function labelled(label, control, hint) {
	return P.field(label, control.node, hint, control.input);
}
// values {time, data, down, up, devices}; opts.devices: with the number of devices; opts.time: hint under the time
function limits(values, opts) {
	values = values || {}; opts = opts || {};
	var parts = {time: amount(values.time, TIME, MAX.time, opts.days ? 2 : 0), data: amount(values.data, DATA, MAX.data, 1),
		down: amount(values.down, RATE, MAX.rate, 1), up: amount(values.up, RATE, MAX.rate, 1)};
	var nodes = [labelled(t('session_time'), parts.time, t('session_time_hint')), labelled(t(opts.devices ? 'data_total' : 'data_session'), parts.data, t(opts.devices ? 'data_total_hint' : 'data_session_hint')),
		labelled(t('speed_down'), parts.down), labelled(t('speed_up'), parts.up)];
	if (opts.devices) {
		parts.devices = whole(values.devices, MAX.devices);
		nodes.push(labelled(t('devices_max'), parts.devices, t('devices_max_hint')));
	}
	return {nodes: nodes, parts: parts, read: function() {
		var out = {};
		Object.keys(parts).forEach(function(name) { out[name] = parts[name].read(); });
		return out;
	}};
}
return baseclass.extend({TIME: TIME, MAX: MAX, RATE_MIN: RATE_MIN, amount: amount, whole: whole, labelled: labelled, limits: limits});
