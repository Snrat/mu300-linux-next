// The cases of tests/test_fusion_portal.py: the daemon has started in the world of fixtures/fusion-portal/world.uc and one
// case (PORTAL_CASE) plays people, time, hostapd and the kernel. The rules themselves are tried out on the real kernels by
// openwrt/tests/fusion-portal-emulator.py; here it is who may, until when, and what is remembered.
import * as fs from 'fs';
import * as nl80211 from 'nl80211';

const w = global.world, DAY = 86400;
function text(v) { return type(v) == 'string' ? v : sprintf('%J', v); }
function is(got, want, what) { if (text(got) != text(want)) die(`${what}: ${text(got)}, not ${text(want)}`); }
// of a long text only the lines about this device or account are worth reading
function part(got) { let t = text(got); return length(t) < 800 ? t : join('\n', filter(split(t, '\n'), l => index(l, '4e:') >= 0 || index(l, '4e_') >= 0 || index(l, 'a_') >= 0)); }
function has(got, re, what) { if (!match(text(got), re)) die(`${what}: ${part(got)}`); }
function hasnt(got, re, what) { if (match(text(got), re)) die(`${what}: ${part(got)}`); }
function form(ip) { return w.call('client', { ip }).form; }
function login(ip, user, password, remember) { return w.call('login', { ip, user, password: password ?? 'right', remember: !!remember, form: form(ip) }); }
function guest(ip) { return w.call('guest', { ip, form: form(ip) }); }
function logout(ip) { return w.call('logout', { ip, form: form(ip), forget: '' }); }
function state(ip) { return w.call('client', { ip }).state; }
function left(ip) { return w.call('client', { ip }).left; }
function account(name, more) { let r = w.call('account_set', { name, password: 'right', ...(more || {}) }); if (!r.ok) die(`${name}: ${text(r)}`); }
function settings(change) { let c = require('uci').cursor(getenv('PORTAL_WORLD') + '/config', getenv('PORTAL_WORLD') + '/delta'); c.load('fusion_portal'); change(c); c.commit('fusion_portal'); w.call('reload', {}); }
function main(values) { settings(c => { for (let k, v in values) c.set('fusion_portal', 'main', k, v); }); }
function saved() { return json(w.file('etc/state.json')); }
// the kernel has counted this for the limited lane; used: { quota: bytes }
function counted(used, up, down) {
	let list = [];
	for (let name, n in used) push(list, { quota: { name, bytes: n[1], used: n[0] } });
	push(list, { set: { name: 'up', elem: map(keys(up || {}), m => ({ elem: { val: m, counter: { bytes: up[m] } } })) } }, { set: { name: 'down', elem: map(keys(down || {}), m => ({ elem: { val: m, counter: { bytes: down[m] } } })) } });
	w.write('nft/lane.json', sprintf('%J', { nftables: list }));
}
// how often nft has been started since the last look, and with what
function nft() { let l = filter(split(w.file('nft-calls') || '', '\n'), length); w.write('nft-calls', ''); return l; }
function last(event) { return filter(w.call('log', {}).entries, e => !event || e.event == event)[0]; }

const cases = {
	guests: () => {
		let a = w.device(1), t = w.rules();
		is(state(a), 'none', 'before'); is(guest(a), { ok: true }, 'guest'); is(state(a), 'guest', 'after'); is(left(a), 7 * DAY, 'the default week');
		t = w.rules();
		has(t, /add element bridge fusion_portal by_mac \{ 4e:00:00:00:00:01 timeout 604800s \}/, 'let in, with an end the kernel knows');
		has(t, /add element inet fusion_portal internet_only \{ 4e:00:00:00:00:01 \}/, 'kept from the device\'s own pages');
		has(t, /up_4e_3a00_3a00_3a00_3a00_3a01 \{ rate over 2500000 bytes.second /, 'the default 20 Mbit/s, up'); has(t, /down_4e_3a00_3a00_3a00_3a00_3a01 \{ rate over 3125000 bytes.second /, 'down: the backstop above the queue');
		has(t, /down_class \{ 4e:00:00:00:00:01 : 7719:1 \}/, 'its queue'); is([ w.queues['3'], w.queues['4'], length(w.queues) ], [ { '1': { rate: 2500000, leaf: true } }, { '1': { rate: 2500000, leaf: true } }, 2 ], 'which has the pace, on both ports behind the gate');
		is(w.call('sessions', {}).sessions[0].lane, 'limited', 'which is counted packet by packet');
		counted({}, { [w.mac(1)]: 1000000 }, { [w.mac(1)]: 9000000 }); let seen = w.call('client', { ip: a }); is([ seen.up, seen.down ], [ 1000000, 9000000 ], 'and its page says so at once'); counted({});
		main({ guest_time: '120', guest_down: '0', guest_up: '0' }); is(left(a), 7200, 'two hours instead, also for who is online'); is(w.call('sessions', {}).sessions[0].lane, 'fast', 'and no speed limit'); w.rules(); w.cut = [];
		w.pass(7000); is(left(a), 200, 'later'); w.pass(199); is(state(a), 'guest', 'the last second'); w.pass(3);
		is(state(a), 'none', 'over'); is(last('end').reason, 'time', 'why'); is(w.call('client', { ip: a }).ended, 'time', 'the page says why');
		has(w.rules(), /destroy element bridge fusion_portal by_mac \{ 4e:00:00:00:00:01 \}/, 'out of the gate');
		is(length(w.cut) > 0, true, 'and its connections cut');
		is(w.kicked, [ w.mac(1) ], 'sent away once'); w.kicked = [];
		w.rules(); is(guest(a), { ok: true }, 'again at once'); is(logout(a), { ok: true }, 'signs out');
		has(w.rules(), /destroy element bridge fusion_portal new4 \{ 4e:00:00:00:00:01 \}/, 'its next sign-in may write its address down again'); is(w.kicked, [], 'nobody is sent away for signing out');
		main({ guest: '0' }); is(guest(a).error, 'guest', 'guests are off');
		is(w.call('guest', { ip: '192.168.77.99', form: 'x' }).error, 'device', 'an address nobody has');
	},
	week: () => {           // twice over the same files: a guest leaves and comes back, then the daemon starts again meanwhile
		let strict = getenv('PORTAL_STRICT') == '1', a = w.device(1), W = nl80211.const, station = cmd => w.station({ cmd, msg: { mac: w.mac(1), sta_info: {} } });
		if (getenv('PORTAL_AGAIN') == '1') {
			is(state(a), strict ? 'none' : 'guest', 'back after the restart'); is(left(a), strict ? null : 3 * DAY, 'with the end it had');
			if (!strict) { has(w.rules(), /by_mac \{ 4e:00:00:00:00:01 timeout 259200s \}/, 'in the kernel too'); w.pass(3 * DAY - 1); is(state(a), 'guest', 'the last second of the week'); w.pass(2); is(state(a), 'none', 'over'); is(last('end').reason, 'time', 'why'); }
			return;
		}
		is(guest(a), { ok: true }, 'guest'); w.pass(2 * DAY); w.rules(); w.cut = [];
		w.gone(1); station(W.NL80211_CMD_DEL_STATION); w.pass(DAY); w.device(1); station(W.NL80211_CMD_NEW_STATION); w.pass(1);
		is(state(a), strict ? 'none' : 'guest', 'back a day later'); is(left(a), strict ? null : 4 * DAY - 1, 'the end stays where it was');
		if (strict) is(guest(a), { ok: true }, 'the button once more');
		else is([ w.rules(), w.cut, w.kicked ], [ '', [], [] ], 'nothing was done to it for that');
		w.gone(1); w.pass(DAY + (strict ? 0 : -1)); w.call('save', {}); is(length(saved().sessions), 1, 'saved, though it is not there');
	},
	network: () => {        // what the page is headed with, and what it may promise
		let a = w.device(1), b = w.device(2, 'wlan1'), name = ip => w.call('client', { ip }).network;
		const air = list => w.write('config/wireless', join('', map(list, h => `config wifi-iface\n\toption mode '${h.mode || 'ap'}'\n\toption network '${h.lan || 'lan'}'\n\toption ssid '${h.ssid}'\n` + (h.port ? `\toption ifname '${h.port}'\n` : '') + (h.off ? "\toption disabled '1'\n" : ''))));
		is(name(a), null, 'no hotspot'); air([ { ssid: 'Haus', port: 'wlan0' }, { ssid: 'Garten', port: 'wlan1' } ]);
		is([ name(a), name(b), name('192.168.77.99') ], [ 'Haus', 'Garten', 'Haus' ], 'each its own; whoever is not known the first one');
		air([ { ssid: 'elsewhere', mode: 'sta' }, { ssid: 'guests of another network', lan: 'guest' }, { ssid: 'switched off', off: true }, { ssid: 'Café 链接 "x"' } ]);
		is([ name(a), name(b) ], [ 'Café 链接 "x"', 'Café 链接 "x"' ], 'the one of the LAN that is on, as soon as the file has changed');
		w.write('delta/wireless', "wireless.@wifi-iface[3].ssid='only staged'\n"); air([ { ssid: 'a' }, { ssid: 'b' }, { ssid: 'c' }, { ssid: 'd' } ]); is(name(a), 'a', 'not what somebody has only staged');
		for (let bad in [ '', 'tab\there', 'half \xc3', '\xff\xfe name' ]) { air([ { ssid: bad } ]); is(name(a), null, 'nothing that can be shown'); }
		// what the port really sends out comes first: a second hotspot that LuCI adds has no port in the file
		air([ { ssid: 'Haus', port: 'wlan0' }, { ssid: 'Gäste' } ]); for (let d in [ '', '/phy80211' ]) fs.mkdir(w.dir + '/sys/net/wlan1' + d); w.air = { wlan0: 'Haus', wlan1: 'Gäste' }; is([ name(a), name(b) ], [ 'Haus', 'Gäste' ], 'by the port, as the kernel has it');
		w.air = { wlan0: 'half \xc3' }; is([ name(a), name(b) ], [ 'Haus', 'Haus' ], 'or else by the file'); w.air = null;
		w.write('config/wireless', "config wifi-device 'radio0'\n\toption disabled '1'\nconfig wifi-device 'radio1'\nconfig wifi-iface\n\toption device 'radio0'\n\toption mode 'ap'\n\toption ssid 'Off'\nconfig wifi-iface\n\toption device 'radio1'\n\toption mode 'ap'\n\toption ssid 'On'\n");
		is(name(a), 'On', 'not the one of a radio that is switched off');
		const fast = () => w.call('client', { ip: a }).full_speed;
		is(fast(), true, 'no accounts'); account('anna'); account('carl', { data: 5, time: 60 }); is(fast(), true, 'other limits are none of the speed');
		account('dora', { up: 5000 }); is(fast(), false, 'one that is slower'); w.call('account_set', { name: 'dora', enabled: false }); is(fast(), true, 'but nobody can sign in with it');
		w.call('account_set', { name: 'anna', down: 64 }); is(fast(), false, 'the other way');
	},
	queues: () => {         // downloads at the limit wait in a queue: one for each limited device, only what changes is touched
		const at = (n, port) => w.queues[port || 3]?.[n]?.rate, asked = () => { let n = length(w.asked); w.asked = []; return n; }, line = n => match(w.rules(), regexp(`down_4e_3a00_3a00_3a00_3a00_3a0${n} \\{ rate over ([0-9]+) `))?.[1];
		let a = w.device(1), b = w.device(2), c = w.device(3), d = w.device(4);
		account('free'); account('slow', { down: 8000 }); account('up', { up: 8000 }); account('more', { down: 100000 });
		login(a, 'free'); login(b, 'up'); is([ w.queues, length(filter(w.asked, k => k != 37)) ], [ {}, 0 ], 'nobody has a limited download'); asked();
		login(c, 'slow'); is(at(1), 1000000, 'the first one'); is(at(1, 4), 1000000, 'also on the other port'); is(line(3), '1250000', 'the rule is only the backstop now'); asked();
		login(d, 'more'); is([ at(1), at(2) ], [ 1000000, 12500000 ], 'the second beside it'); is(asked(), 4, 'nothing else is touched: a class and its queue on two ports');
		w.call('account_set', { name: 'more', down: 50000 }); is(at(2), 6250000, 'another speed for who is online'); is(asked(), 4, 'changed where it stands');
		logout(c); is(keys(w.queues['3']), [ '2' ], 'gone with its session'); login(c, 'slow'); is(at(1), 1000000, 'its number is free again'); logout(c); asked();
		w.call('account_set', { name: 'more', down: 0 }); is(w.queues, {}, 'none is left when nobody needs one'); w.call('account_set', { name: 'more', down: 50000 }); is(at(1), 6250000, 'and back');
		// the hotspot restarts: the kernel has a new port of the same name
		w.indexes = [ 9, 4, 5 ]; delete w.queues['3']; w.write('sys/net/wlan0/ifindex', '9\n'); w.link({ msg: { dev: 'wlan0' } }); w.pass(1); is(at(1, 9), 6250000, 'the new port has it too'); is(at(1, 4), 6250000, 'the other one still');
		delete w.queues['9']; w.call('account_set', { name: 'more', down: 48000 }); is([ at(1, 9), at(1, 4) ], [ 6000000, 6000000 ], 'taken away by somebody: made anew');
		is(w.others['9'], 1250000000, 'everything else has a class too, faster than any port');
		const said = what => length(filter(w.said, x => match(x, regexp('speed limits without queues: .*' + what)))), speed = n => { w.rules(); w.said = []; w.call('account_set', { name: 'more', down: n }); };
		// somebody else's queues are left alone: then the rule holds the limit itself, and the log says so
		w.foreign = { '9': true }; delete w.queues['9']; speed(16000);
		is(w.queues, {}, 'nowhere, so that the limit is the same on every port'); is(line(4), '2000000', 'exactly the limit'); is(said('queues of another kind'), 1, 'said');
		asked(); login(c, 'slow'); is([ asked(), line(3), said('') ], [ 0, '1000000', 1 ], 'who signs in now has the limit from the rule, without another try'); logout(c); is(asked(), 0, 'nor when they leave');
		w.foreign = {}; w.refuse_class = true; speed(32000); is([ w.queues, line(4), said('port .*: -22') ], [ {}, '4000000', 1 ], 'a kernel that refuses: the same'); w.refuse_class = false;
		speed(40000); is([ at(1, 9), line(4), said('') ], [ 5000000, '6250000', 0 ], 'queues again with the next change of the settings');
		// the Wi-Fi of the Pro models: its driver would write over the mark, and one queue for all would stop all
		for (let d in [ '', '/tx-0', '/tx-1' ]) fs.mkdir(w.dir + '/sys/net/wlan0/queues' + d);
		asked(); speed(48000); is([ w.queues, line(4), said('wlan0 has several transmit queues') ], [ {}, '6000000', 1 ], 'a port with several transmit queues: by the rule, exactly');
		asked(); login(c, 'slow'); is([ asked(), line(3) ], [ 0, '1000000' ], 'nothing is tried there');
		main({ enabled: '0' }); is(w.queues, {}, 'switched off');
	},
	driver: () => {         // what the Wi-Fi driver counts for each station: anew with each association, and once more when it leaves
		let a = w.device(1), b = w.device(2), W = nl80211.const;
		const used = ip => { let s = filter(w.call('sessions', {}).sessions, s => s.mac == (ip == a ? w.mac(1) : w.mac(2)))[0]; return [ s.up, s.down ]; }, has_now = (n, up, down) => w.stations[w.mac(n)] = { rx_bytes64: up, tx_bytes64: down };
		const leaves = n => { let i = w.stations[w.mac(n)]; w.gone(n); w.station({ cmd: W.NL80211_CMD_DEL_STATION, msg: { mac: w.mac(n), sta_info: i } }); }, joins = n => { w.device(n); has_now(n, 0, 0); w.station({ cmd: W.NL80211_CMD_NEW_STATION, msg: { mac: w.mac(n), sta_info: {} } }); };
		account('anna'); account('ben'); has_now(1, 500, 600); has_now(2, 70, 80); w.write('sys/net/wlan0/statistics/rx_bytes', '9000000\n'); w.write('sys/net/wlan0/statistics/tx_bytes', '9000000\n');
		login(a, 'anna'); login(b, 'ben'); is(used(a), [ 0, 0 ], 'from the sign-in on'); has_now(1, 100500, 1000600); is(used(a), [ 100000, 1000000 ], 'its own'); is(used(b), [ 0, 0 ], 'not those of another');
		leaves(1); is(used(a), [ 100000, 1000000 ], 'it is away: still what it had'); joins(1); is(used(a), [ 100000, 1000000 ], 'back'); has_now(1, 7, 8); is(used(a), [ 100007, 1000008 ], 'and on from there');
		leaves(1); joins(1); is(used(a), [ 100007, 1000008 ], 'once more, nothing counts twice');
		// a limit in the middle of it: from then on the lane counts, and the driver's numbers are not added to that
		has_now(1, 3000, 4000); w.call('account_set', { name: 'anna', down: 50000 }); counted({}, { [w.mac(1)]: 5000 }, { [w.mac(1)]: 9000 }); is(used(a), [ 5000, 9000 ], 'the lane\'s');
		leaves(1); joins(1); is(used(a), [ 5000, 9000 ], 'also after it was away');
		w.stations[w.mac(2)] = {}; is(used(b), [ 0, 0 ], 'a driver that says nothing for once'); leaves(2);
		// one that counts nothing, or the whole hotspot for everybody, as the Pro models' driver did until fusion-1.3.5
		for (let what in [ {}, { rx_bytes64: 9000000, tx_bytes64: 9000000 } ]) { logout(b); w.device(2); w.stations[w.mac(2)] = what; login(b, 'ben'); is(used(b), [ null, null ], 'no numbers of its own'); }
	},
	pause: () => {
		let a = w.device(1);
		main({ guest_time: '60', guest_again: '30' });
		guest(a); w.pass(2400); logout(a); w.pass(600); guest(a); is(left(a), 3600 - 3000, 'out and in again is the same hour');
		w.pass(700); let r = guest(a); is(r.error, 'again', 'now the pause'); is(r.wait > 1600 && r.wait <= 1800, true, 'half an hour');
		is(w.call('client', { ip: a }).guest_wait, r.wait, 'the page says how long'); w.pass(1801); is(guest(a), { ok: true }, 'after it');
		is(left(a), 3600, 'a new hour');
		w.pass(3540); logout(a); is(w.call('client', { ip: a }).guest_wait, 0, 'signed out a minute before the end: the minute is still there');
		is(guest(a), { ok: true }, 'to be used'); is(left(a), 60, 'and no more'); is(guest(a), { ok: true }, 'the button once more'); logout(a);
		w.pass(61); r = guest(a); is(r.error, 'again', 'but it does not save the pause'); is(r.wait, 1799, 'which began with the end of the hour');
		w.call('save', {}); is(saved().again[w.mac(1)], 1799, 'also over a restart');
		main({ guest_again: '0' }); is(guest(a), { ok: true }, 'no pause any more: nobody waits');
	},
	long: () => {
		let a = w.device(1), n = 0;
		for (let days in [ 25, 30, 50, 365 ]) {
			account('d' + days, { time: days * 1440 });
			is(login(a, 'd' + days), { ok: true }, days + ' days'); is(left(a), days * DAY, 'left');
			for (let t in w.timers) if (!t.gone && t.at != null) is(t.ms <= DAY * 1000 + 100, true, `a wait of ${t.ms} ms`);
			w.pass(days * DAY - 60); is(state(a), 'user', 'the last minute of ' + days); w.pass(61); is(state(a), 'none', 'the end of ' + days);
			is(last('end').reason, 'time', 'why');
		}
		// whatever the timer does: past its end a session is over for everybody who asks
		login(a, 'd30'); w.mono += 30 * DAY + 5; is(state(a), 'none', 'without the timer'); is(w.call('status', {}).online.total, 0, 'not counted');
	},
	clock: () => {
		let a = w.device(1), b = w.device(2);
		guest(a); w.wall += 400 * DAY; is(left(a), 7 * DAY, 'a jump of the wall clock'); w.wall -= 700 * DAY; is(left(a), 7 * DAY, 'and back');
		w.wall = timelocal({ year: 2027, mon: 1, mday: 30, hour: 12, min: 0, sec: 0 });
		account('anna', { valid_until: '2027-01-31' }); login(b, 'anna'); is(left(b), 36 * 3600, 'until the end of the last day');
		w.wall += 20 * 3600; w.call('clock', {}); is(left(b), 16 * 3600, 'the day follows the wall clock');
		// put back: the kernel, which shuts the gate at the end by itself, has to hear of the later one
		w.rules(); w.wall -= 2 * 3600; w.call('clock', {}); is(left(b), 18 * 3600, 'and back'); has(w.rules(), /add element bridge fusion_portal by_mac \{ 4e:00:00:00:00:02 timeout 64800s \}/, 'in the kernel too');
		w.call('clock', {}); is(w.rules(), '', 'nothing to say when nothing has changed');
		// another time zone, two hours to the west: the day ends later, also without a word from ntpd
		let there = global.timelocal; global.timelocal = v => there(v) + 7200; w.pass(601); is(left(b), 20 * 3600 - 601, 'the day of the new zone'); has(w.rules(), /by_mac \{ 4e:00:00:00:00:02 timeout 7[01]/, 'and the kernel');
		is(w.call('extend', { mac: w.mac(2), seconds: 86400 }).error, 'expires', 'no more time than the account\'s last day has'); is(left(b), 20 * 3600 - 601, 'unchanged');
		is(last('admin').reason != 'extend', true, 'and not recorded as done');
		global.timelocal = there; w.call('clock', {});
		w.pass(18 * 3600 - 601 + 2); is(state(b), 'none', 'the day is over'); is(last('end').reason, 'expired', 'why');
		is(login(b, 'anna').error, 'expired', 'no new one');
		account('part', { time: 60, valid_until: '2027-02-01' }); w.wall = timelocal({ year: 2027, mon: 2, mday: 1, hour: 22, min: 0, sec: 0 }); login(b, 'part');
		let more = w.call('extend', { mac: w.mac(2), seconds: 86400 }); is([ more.ok, more.left ], [ true, 7200 ], 'as much as the last day allows'); logout(b);
		account('late', { time: 60, valid_until: '2027-03-31' }); login(b, 'late'); is(left(b), 3600, 'the earlier end counts');
	},
	data: () => {
		let a = w.device(1), b = w.device(2), c = w.device(3);
		account('carl', { data: 10 }); login(a, 'carl'); login(b, 'carl');
		has(w.rules(), /add quota netdev fusion_portal a_carl \{ over 10000000 bytes used 0 bytes \}/, 'one allowance for the account');
		counted({ a_carl: [ 4000000, 10000000 ] }, { [w.mac(1)]: 1000000 }, { [w.mac(1)]: 2000000, [w.mac(2)]: 1000000 });
		is(w.call('client', { ip: a }).data_left, 6000000, 'what is left is the account\'s');
		is(w.call('client', { ip: a }).down, 2000000, 'the use is the device\'s');
		counted({ a_carl: [ 10000500, 10000000 ] }); is(state(a), 'none', 'used up'); is(last('end').reason, 'data', 'why');
		is(state(b), 'none', 'for both'); counted({});
		is(login(a, 'carl').error, 'data', 'signing in again does not renew it'); w.call('account_password', { name: 'carl', password: 'right' });
		is(login(a, 'carl').error, 'data', 'nor does a new password'); is(saved().use.carl, 10000500, 'kept over a restart');
		is(w.call('accounts', {}).accounts[0].used, 10000500, 'shown'); w.call('reset_use', { name: 'carl' });
		is(login(a, 'carl'), { ok: true }, 'until it is reset');
		w.rules(); counted({}); account('dora', { down: 64, up: 5000 }); is(login(c, 'dora'), { ok: true }, 'dora'); let t = w.rules();
		has(t, /limit netdev fusion_portal down_4e_3a00_3a00_3a00_3a00_3a03 \{ rate over 10000 bytes.second burst 131072 bytes \}/, 'kbit are not kB, and a quarter more');
		has(t, /up_4e_3a00_3a00_3a00_3a00_3a03 \{ rate over 625000 /, 'each way its own');
		is(w.call('sessions', {}).sessions[1].lane, 'limited', 'lane');
		// names are other people's: one that ends another command must not reach nft
		account('x } ; flush ruleset', { data: 5 }); login(c, 'x } ; flush ruleset'); t = w.rules(); hasnt(t, /flush ruleset/, 'a name in the rules');
		has(t, /a_x_20_7d_20_3b_20flush_20ruleset/, 'is written out');
	},
	limits_change: () => {
		let a = w.device(1);
		account('anna', { time: 60 }); login(a, 'anna'); w.pass(600); is(left(a), 3000, 'before');
		w.call('account_set', { name: 'anna', time: 120 }); is(left(a), 6600, 'longer, counted from the sign-in');
		is(w.call('extend', { mac: w.mac(1), seconds: 600 }), { ok: true, left: 7200 }, 'extended'); w.call('account_set', { name: 'anna', time: 5 });
		is(left(a), 300, 'shorter, with what was added');
		w.pass(301); is(state(a), 'none', 'over'); is(w.call('extend', { mac: w.mac(1), seconds: 600 }).error, 'device', 'nothing to extend');
		w.call('account_set', { name: 'anna', time: 0 }); login(a, 'anna'); is(left(a), null, 'no limit');
		is(w.call('extend', { mac: w.mac(1), seconds: 600 }).error, 'value', 'nor to add to');
		for (let bad in [ 59, 31536001, -5 ]) is(w.call('extend', { mac: w.mac(1), seconds: bad }).field ?? 'seconds', 'seconds', 'out of range');
		w.call('account_set', { name: 'anna', enabled: false }); is(state(a), 'none', 'switched off: out');
		is(login(a, 'anna').error, 'password', 'like a wrong password');
		w.call('account_set', { name: 'anna', enabled: true }); login(a, 'anna'); w.call('account_password', { name: 'anna', password: 'other' });
		is(state(a), 'none', 'a new password: out');
		is(login(a, 'anna').error, 'password', 'the old one'); is(login(a, 'anna', 'other'), { ok: true }, 'the new one');
		w.call('account_delete', { name: 'anna' }); is(state(a), 'none', 'deleted: out'); is(last('end').reason, 'account', 'why');
	},
	devices: () => {
		let a = w.device(1), b = w.device(2), c = w.device(3);
		account('two', { devices: 2 }); login(a, 'two'); w.pass(10); login(b, 'two'); w.pass(10);
		is(login(c, 'two').error, 'devices', 'both are there'); w.gone(1); is(login(c, 'two'), { ok: true }, 'the one that left makes room');
		is(map(w.call('sessions', {}).sessions, s => s.mac), [ w.mac(3), w.mac(2) ], 'who is in'); is(last('end').reason, 'limit', 'why');
	},
	crowd: () => {          // Python has made the gate's lists small: three sessions fill them
		for (let i = 1; i < 4; i++) { is(guest(w.device(i)), { ok: true }, 'guest ' + i); w.pass(10); }
		let d = w.device(4); is(guest(d).error, 'busy', 'nobody is told to be online when there is no room'); is(last('refused').reason, 'busy', 'and it is in the record');
		is(guest('192.168.77.142'), { ok: true }, 'who is in stays in'); account('anna'); is(login('192.168.77.142', 'anna'), { ok: true }, 'and may change to an account');
		w.gone(1); w.gone(3); is(guest(d), { ok: true }, 'one that left makes room');
		is(sort(map(w.call('sessions', {}).sessions, s => s.mac)), [ w.mac(2), w.mac(3), w.mac(4) ], 'the oldest, and only that one');
	},
	restart: () => {
		let a = w.device(1), b = w.device(2);
		account('carl', { data: 10 }); login(a, 'carl'); guest(b); counted({ a_carl: [ 3000000, 10000000 ] }); w.pass(1000);
		w.call('extend', { mac: w.mac(2), seconds: 60 }); w.call('save', {}); let s = saved();
		is(s.format, 1, 'format'); is(s.use.carl, 3000000, 'use');
		is(map(s.sessions, x => [ x.kind, x.age, x.extra ]), [ [ 'user', 1000, 0 ], [ 'guest', 1000, 60 ] ], 'ages, no clock times');
		is(fs.stat(getenv('PORTAL_WORLD') + '/etc/state.json').mode & 0777, 0600, 'only for root');
	},
	restarted: () => {      // the daemon has started with the state that Python wrote: another boot, the monotonic clock near 0
		is(state('192.168.77.141'), 'user', 'the account is still in'); is(left('192.168.77.141'), 30 * DAY - 1000, 'its time went on from there');
		is(left('192.168.77.142'), 7 * DAY + 60 - 1000, 'the guest\'s too');
		is(state('192.168.77.143'), 'none', 'whose time was over'); is(state('192.168.77.144'), 'none', 'whose account is gone');
		is(state('192.168.77.145'), 'blocked', 'who is blocked');
		let t = w.rules(); has(t, /by_mac \{ 4e:00:00:00:00:02 timeout 603860s \}/, 'the kernel has the ends'); has(t, /used 3000000 bytes/, 'and the use');
		hasnt(t, /by_mac \{ 4e:00:00:00:00:0[345]/, 'nobody else');
	},
	saving: () => {
		let a = w.device(1), n = 0, before;
		main({ guest_time: '0' }); guest(a); before = w.file('etc/state.json'); w.pass(3 * DAY);
		is(w.file('etc/state.json'), before, 'nothing to save for a session without limits');
		is(length(filter(w.timers, t => !t.gone && t.at != null)), 0, 'and no timer'); logout(a);
		account('carl', { data: 900 }); login(a, 'carl'); counted({ a_carl: [ 50000000, 900000000 ] }); w.pass(599);
		is(saved().use.carl ?? 0, 0, 'not before ten minutes'); w.pass(5); is(saved().use.carl, 50000000, 'after ten');
		// the default account: 30 days, which a power cut must not start again
		const lag = () => { let s = w.call('sessions', {}).sessions; return max(...map(saved().sessions, x => filter(s, y => y.mac == x.mac)[0].since - x.age)); };
		w.pass(3 * DAY); is(lag() <= 601, true, `time and an allowance that nobody uses: ${lag()} s behind`); logout(a);
		account('time'); w.call('account_set', { name: 'time', time: 43200 }); login(a, 'time'); w.pass(3 * DAY); is(lag() <= 601, true, `only time: ${lag()} s behind`); logout(a);
		// five hours a day and then the plug
		account('data', { data: 900 }); w.call('account_set', { name: 'data', time: 0 }); login(a, 'data'); counted({ a_data: [ 0, 900000000 ] }); w.pass(700);
		let at = saved().sessions[0].age; w.pass(3000); is(saved().sessions[0].age, at, 'only an allowance and no new use: no writing');
		counted({ a_data: [ 200000, 900000000 ] }); w.pass(601); is(saved().use.data, 200000, 'until there is some'); logout(a);
	},
	crashed: () => {        // Python has left the state of the last save, and the kernel's table that has counted on
		let of = name => filter(w.call('accounts', {}).accounts, a => a.name == name)[0].used;
		is(of('carl'), 9000000, 'what the kernel has counted since the last save');
		if (getenv('PORTAL_STRICT')) { is(state('192.168.77.141'), 'none', 'nobody can say who is behind the address now'); return; }
		is(of('dora'), 1500, 'also where only the speed is limited');
		is(w.call('client', { ip: '192.168.77.141' }).data_left, 1000000, 'left'); has(w.rules(), /add quota netdev fusion_portal a_carl \{ over 10000000 bytes used 9000000 bytes \}/, 'and it goes on from there');
	},
	many: () => {           // LuCI asks every five seconds, and hostapd waits a tenth of a second for its answers
		main({ guest_data: '500', strict: '1' });
		for (let i = 1; i <= 40; i++) is(guest(w.device(i)), { ok: true }, 'guest ' + i);
		w.pass(1); for (let what in [ 'status', 'sessions', 'accounts' ]) { nft(); w.call(what, {}); let n = length(nft()); is(n <= 1, true, `${what} beside 40 devices with an allowance: ${n} questions to the kernel`); }
		// a new association: the gate is shut before anything is counted
		nft(); w.watched['hostapd.wlan0'].heard({ type: 'assoc', data: { address: w.mac(7) } }); let first = nft();
		has(first[0], /^-f /, 'first the gate'); is(length(first) <= 2, true, `then one look at the counters: ${first}`);
		w.pass(1); is(state('192.168.77.147'), 'none', 'over'); is(w.call('status', {}).online.guest, 39, 'the others are not');
		// used up by two of them: found by whoever looks first
		counted({ g_4e_3a00_3a00_3a00_3a00_3a01: [ 500000001, 500000000 ], g_4e_3a00_3a00_3a00_3a00_3a02: [ 500000001, 500000000 ] });
		is(w.call('status', {}).online.guest, 37, 'both are over'); is(last('end').reason, 'data', 'why');
	},
	twice: () => {          // a double click: the browser shows the answer to the second form
		let a = w.device(1), m = w.objects['fusion.portal'], out = []; account('anna'); let f = form(a);
		const send = (what, args) => m[what].call({ args: { ip: a, form: f, ...args }, defer: () => null, reply: r => push(out, r) });
		for (let i = 0; i < 2; i++) send('login', { user: 'anna', password: 'right', remember: false });
		w.turn(); is(out, [ { ok: true }, { ok: true } ], 'both'); is(length(filter(w.call('log', {}).entries, e => e.event == 'login')), 1, 'one sign-in'); logout(a); out = [];
		for (let i = 0; i < 2; i++) send('login', { user: 'anna', password: 'wrong', remember: false });
		w.turn(); is(out, [ { ok: false, error: 'password' }, { ok: false, error: 'password' } ], 'both wrong'); is(last('refused').count, 1, 'which counts once'); out = [];
		send('login', { user: 'anna', password: 'wrong', remember: false }); send('login', { user: 'anna', password: 'right', remember: false });
		w.turn(); is(map(out, r => r.error), [ 'busy', 'password' ], 'another password has to wait for the first one\'s answer');
	},
	passwords: () => {
		let a = w.device(1), b = w.device(2), r;
		account('anna');
		is(login(a, 'anna', 'wrong'), { ok: false, error: 'password' }, 'wrong');
		is(login(a, 'nobody', 'right'), { ok: false, error: 'password' }, 'a name that does not exist reads the same');
		is(last('refused').name, null, 'a name nobody has is not written down: people type passwords there');
		is(login(a, 'anna'), { ok: true }, 'right'); logout(a);
		for (let i = 0; i < 4; i++) is(login(a, 'anna', 'wrong').wait ?? 0, 0, 'four are free');
		is(login(a, 'anna', 'wrong').wait, 30, 'the fifth locks the device for half a minute');
		r = login(a, 'anna'); is(r.error, 'wait', 'the right one has to wait too'); is(r.wait, 30, 'how long');
		is(login(b, 'anna'), { ok: true }, 'another device does not'); logout(b);
		w.pass(31); is(login(a, 'anna', 'wrong').wait, 60, 'doubled'); w.pass(61); is(login(a, 'anna'), { ok: true }, 'then the right one');
		logout(a); is(login(a, 'anna', 'wrong').wait ?? 0, 0, 'which clears the count');
		is(length(fs.glob(getenv('PORTAL_WORLD') + '/run/check.*')), 0, 'no file with a password is left');
	},
	budget: () => {
		account('anna'); let n = 0, r;
		for (let i = 1; i < 60; i++) { r = login(w.device(i), 'user' + i, 'wrong'); if (r.error == 'wait') break; n++; }
		is(n, 20, 'a new address for each try: twenty in all'); is(r.wait > 0 && r.wait <= 10, true, 'then one every ten seconds');
		is(guest(w.device(90)), { ok: true }, 'guests are not held up');
		w.pass(35); n = 0;
		for (let i = 100; i < 120; i++) { if (login(w.device(i), 'x' + i, 'wrong').error == 'wait') break; n++; } is(n, 3, 'three more after 35 s');
	},
	account_lock: () => {
		account('anna'); let most = 0;
		for (let i = 1; i < 40; i++) { w.pass(11); let r = login(w.device(i), 'anna', 'wrong'); most = max(most, r.wait || 0); w.pass(r.wait || 0); }
		is(most, 60, 'an account is never locked for more than a minute: anybody can cause it');
	},
	manage: () => {
		let a = w.device(1), f = ip => ({ ip, form: form(ip) });
		is(w.call('manage', { ...f(a), password: 'root' }).error, 'default_password', 'refused while it is the one everybody knows');
		has(w.call('status', {}).warnings, /no_way_in.*default_password/, 'and said so');
		w.write('sys/net/net7/carrier', '1\n'); hasnt(w.call('status', {}).warnings, /no_way_in/, 'a computer on the cable is a way in'); w.write('sys/net/net7/carrier', '0\n');
		w.root_password = 'mine'; w.write('shadow', 'root:changed:\n'); is(w.call('status', {}).default_password, false, 'noticed');
		hasnt(w.call('status', {}).warnings, /no_way_in/, 'there is a way in now');
		is(w.call('manage', { ...f(a), password: 'root' }).error, 'password', 'the old one'); w.rules();
		is(w.call('manage', { ...f(a), password: 'mine' }), { ok: true, left: 1800 }, 'half an hour');
		has(w.rules(), /add element inet fusion_portal manage \{ 4e:00:00:00:00:01 timeout 1800s \}/, 'in the rules');
		is(state(a), 'manage', 'not the internet'); w.pass(1801); is(state(a), 'none', 'over');
		w.call('manage', { ...f(a), password: 'mine' }); logout(a); is(state(a), 'none', 'locked again');
		// "lock them again" beside a session: only the pages
		guest(a); w.call('manage', { ...f(a), password: 'mine' }); w.rules(); is(w.call('logout', { ...f(a), forget: '', only: 'manage' }), { ok: true }, 'lock them again');
		is([ state(a), w.call('client', { ip: a }).manage ], [ 'guest', 0 ], 'still signed in, no pages'); has(w.rules(), /destroy element inet fusion_portal manage \{ 4e:00:00:00:00:01 \}/, 'in the kernel too'); logout(a);
		// who may open the pages anyway is not asked for the password
		const pages = ip => w.call('client', { ip }).pages; is(pages(a), false, 'nobody'); guest(a); is(pages(a), false, 'nor a guest'); logout(a);
		account('chef', { manage: true }); login(a, 'chef'); is(pages(a), true, 'an account that may manage'); logout(a);
		settings(c => { c.set('fusion_portal', 't', 'trusted'); c.set('fusion_portal', 't', 'mac', w.mac(1)); }); is([ state(a), pages(a) ], [ 'trusted', true ], 'an exempt device');
	},
	forms: () => {
		let a = w.device(1), b = w.device(2), f = form(a);
		is(w.call('guest', { ip: b, form: f }).error, 'form', 'another device\'s form'); is(w.call('guest', { ip: a, form: '' }).error, 'form', 'none');
		w.pass(2 * 3600); is(w.call('guest', { ip: a, form: f }), { ok: true }, 'two hours old'); logout(a); w.pass(3600);
		is(w.call('guest', { ip: a, form: f }).error, 'form', 'three');
		w.call('block', { mac: w.mac(1), on: true }); is(state(a), 'blocked', 'blocked'); is(guest(a).error, 'blocked', 'may not');
		w.call('block', { mac: uc(w.mac(1)), on: false }); is(guest(a), { ok: true }, 'may again');
		w.call('block', { mac: w.mac(1), on: true }); is(last('end').reason, 'blocked', 'blocking ends the session');
		is(w.call('block', { mac: '01:00:00:00:00:01', on: true }).field, 'mac', 'no device\'s address');
		main({ enabled: '0' }); is(w.call('guest', { ip: a, form: form(a) }).error, 'off', 'switched off'); is(state(b), 'open', 'and open');
	},
	strict: () => {
		let a = w.device(1), b = w.device(2), hears, r, k;
		settings(c => { c.set('fusion_portal', 'main', 'strict', '1'); c.set('fusion_portal', 'main', 'remember', '1'); c.set('fusion_portal', 't', 'trusted'); c.set('fusion_portal', 't', 'mac', w.mac(9)); });
		hears = w.watched['hostapd.wlan0'].heard; account('anna'); w.rules(); r = login(a, 'anna', 'right', true); k = r.token;
		has(k, /^[0-9a-f]{64}$/, 'a token'); hasnt(w.file('etc/state.json'), regexp(k), 'only its hash is stored');
		has(w.rules(), /by_port \{ 4e:00:00:00:00:01 \. "wlan0" timeout/, 'the session belongs to the port too');
		// hostapd asks before it lets a station join: when this returns the session must be gone already
		w.cut = []; hears({ type: 'assoc', data: { address: w.mac(1) } });
		has(w.rules(), /destroy element bridge fusion_portal by_port \{ 4e:00:00:00:00:01/, 'out of the gate before the answer');
		is(length(w.cut) > 0, true, 'and cut');
		w.pass(1); is(state(a), 'none', 'over'); is(last('end').reason, 'reconnect', 'why'); is(w.kicked, [], 'the newcomer is not sent away');
		r = w.call('resume', { ip: a, token: k }); is(r.ok, true, 'the browser is known'); is(r.token != k, true, 'a new token');
		is(w.call('resume', { ip: b, token: r.token }).ok, true, 'on another address too: it is the browser that is remembered');
		w.pass(61); logout(a); is(w.call('resume', { ip: a, token: k }).error, 'token', 'the old token is spent');
		is(w.call('resume', { ip: a, token: 'x' }).error, 'token', 'nonsense');
		for (let type in [ 'auth', 'probe' ]) { guest(b); hears({ type, data: { address: w.mac(2) } }); w.pass(1); is(state(b), 'guest', `${type} can be sent by anybody and ends nothing`); }
		hears({ type: 'disassoc', data: { address: w.mac(2) } }); w.pass(1); is(state(b), 'none', 'leaving ends it');
		guest(b); w.watched['hostapd.wlan0'].gone(); w.turn(); is(state(b), 'none', 'hostapd ended'); is(last('end').reason, 'restart', 'why');
		is(state(w.device(9)), 'none', 'an exempt device has to sign in');
		has(w.call('status', {}).warnings, /strict_trusted/, 'and the page says so'); is(w.call('sessions', {}).trusted[0].active, false, 'inactive');
		// the browser keeps its cookie for one address
		const home = ip => w.call('client', { ip }).url4; push(w.neighbours, { dev: 'br-lan', dst: 'fd00:77::5', lladdr: w.mac(1) }, { dev: 'br-lan', dst: 'fd00:77::6', lladdr: w.mac(6) }); push(w.heard, { master: 'br-lan', dev: 'wlan0', lladdr: w.mac(6), state: 0 });
		is(home('fd00:77::5'), 'http://192.168.77.1:8880/', 'who has IPv4 too belongs there'); is(home(a), null, 'and is there already'); is(home('fd00:77::6'), null, 'a device with IPv6 only stays');
		login(a, 'anna', 'right', true); is(w.call('accounts', {}).accounts[0].tokens > 0, true, 'counted');
		w.call('revoke_tokens', { name: 'anna' }); is(w.call('accounts', {}).accounts[0].tokens, 0, 'revoked');
	},
	strict_blind: () => {
		w.hostapd = false; let a = w.device(1); main({ strict: '1' }); is(guest(a).error, 'strict', 'without hostapd\'s events nobody is let in');
		has(w.call('status', {}).warnings, /strict_events/, 'said so');
	},
	strict_check: () => {   // somebody else joins with the address while the password is being checked
		let a = w.device(1), m = w.objects['fusion.portal'].login, out; account('anna'); main({ strict: '1' }); let f = form(a);
		m.call({ args: { ip: a, user: 'anna', password: 'right', remember: false, form: f }, defer: () => null, reply: r => { out = r; } });
		w.watched['hostapd.wlan0'].heard({ type: 'assoc', data: { address: w.mac(1) } }); w.turn(); is(out.error, 'device', 'not for the newcomer');
		is(state(a), 'none', 'nobody is in');
	},
	refused: () => {        // Python lets nft refuse everything
		is(w.call('status', {}).gate, 'error', 'said so'); has(w.call('status', {}), /"error": "Error: .*refused/, 'with the kernel\'s words');
		is(guest(w.device(1)).error, 'internal', 'nobody is told to be online');
		fs.unlink(getenv('PORTAL_WORLD') + '/nft/refuse'); w.link({ msg: { dev: 'wlan0' } }); w.pass(1);
		is(w.call('status', {}).gate, 'on', 'tried again at the next event');
	},
	other_version: () => {  // Python has left a gate whose sets nft will not change
		is(w.call('status', {}).gate, 'on', 'replaced'); has(w.rules(), /^destroy table bridge fusion_portal\ndestroy table inet fusion_portal\nadd table bridge/, 'in one step');
		is(guest(w.device(1)), { ok: true }, 'and it works');
	},
	ports: () => {
		let p = {}; for (let x in w.call('ports', { ip: w.device(1) }).ports) p[x.name] = [ x.kind, x.gated ];
		is(p, { eth1: [ 'wired', true ], net7: [ 'gadget', false ], wlan0: [ 'wifi', true ] }, 'the USB port is known by its bus');
		has(w.rules(), /add element bridge fusion_portal exempt \{ "net7" \}/, 'exempt');
		is(w.call('ports', { ip: '192.168.77.141' }).client.port, 'wlan0', 'where the browser is');
		settings(c => { c.set('fusion_portal', 'main', 'exempt_port', [ 'eth1', 'wlan0' ]); });
		has(w.rules(), /exempt \{ "eth1", "net7" \}/, 'a wired port may be; the hotspot may not');
		is(state(w.device(2, 'eth1')), 'open', 'there nobody signs in');
	},
	accounts: () => {
		for (let n in [ '', ' a', 'a ', "a\nb", "\x7f", "\xff\xfe" ]) is(w.call('account_set', { name: n, password: 'x' }).error, 'name', 'name ' + n);
		is(w.call('account_set', { name: '前台 小王', password: 'x' }), { ok: true }, 'characters are not bytes');
		is(w.call('account_set', { name: 'a', create: true }).error, 'value', 'a new one needs a password');
		for (let f, v in { time: 525601, data: -1, down: 63, up: 10000001, devices: 251, valid_until: '2027-02-29' }) is(w.call('account_set', { name: 'b', password: 'x', [f]: v }).field, f, f);
		is(w.call('account_set', { name: '前台 小王', password: 'x', create: true }).error, 'exists', 'there already');
		let r = w.call('accounts_create', { count: 12, prefix: 'g-', digits: 3, length: 12, time: 60 }); is(length(r.accounts), 12, 'twelve');
		is(r.accounts[11].name, 'g-012', 'numbered'); is(length(uniq(map(r.accounts, x => x.password))), 12, 'each its own');
		has(r.accounts[0].password, /^[a-km-np-z2-9]{12}$/, 'readable on paper');
		is(login(w.device(1), 'g-007', r.accounts[6].password), { ok: true }, 'and it works'); is(left('192.168.77.141'), 3600, 'with the limits');
		hasnt(w.file('config/fusion_portal') + w.file('etc/state.json') + w.file('etc/log.json'), regexp(r.accounts[6].password), 'the passwords are nowhere');
		hasnt(w.call('accounts', {}), /\$6\$/, 'nor the hashes in an answer');
		for (let bad in [ { count: 0, prefix: 'a' }, { count: 201, prefix: 'a' }, { count: 1, prefix: '' }, { count: 1, prefix: 'a', digits: 7 }, { count: 1, prefix: 'a', length: 5 } ]) is(w.call('accounts_create', bad).error, 'value', text(bad));
	},
	staged: () => {         // `uci set` without a commit, by somebody else
		is(w.call('client', { ip: w.device(1) }).title, '', 'does not count yet'); is(guest('192.168.77.141'), { ok: true }, 'nor does this');
		account('anna'); w.call('block', { mac: w.mac(9), on: true });
		has(w.file('config/fusion_portal'), /anna/, 'the account is stored');
		hasnt(w.file('config/fusion_portal'), /staged|option guest '0'/, 'and nothing else');
		has(w.file('delta/fusion_portal'), /staged/, 'which stays staged');
	},
	applied: () => {        // the page says "saved" when the daemon has read what was stored, not before
		is(w.call('status', {}).applied, true, 'at rest');
		let c = require('uci').cursor(getenv('PORTAL_WORLD') + '/config', getenv('PORTAL_WORLD') + '/delta');
		c.set('fusion_portal', 'main', 'title', 'Bar'); c.commit('fusion_portal');
		is(w.call('status', {}).applied, false, 'stored, not read'); is(w.call('client', { ip: w.device(1) }).title, '', 'the old one');
		w.call('reload', {}); is(w.call('status', {}).applied, true, 'read');
		is(w.call('client', { ip: '192.168.77.141' }).title, 'Bar', 'the new one');
	},
	unreadable: () => {     // half a file: "switched off" is not what it says
		let a = w.device(1), b = w.device(2), good; account('anna'); login(a, 'anna'); w.pass(700); let kept = w.file('etc/state.json');
		good = w.file('config/fusion_portal'); w.write('config/fusion_portal', good + "config account\n\toption name 'x\n"); w.rules(); w.call('reload', {});
		is(w.rules(), '', 'the gate stays'); is(state(a), 'user', 'the session too'); is(guest(b), { ok: true }, 'and the page works');
		let s = w.call('status', {}); is([ s.applied, s.enabled, s.gate, s.error ], [ false, true, 'on', 'the settings file cannot be read' ], 'said so'); has(s.warnings, /rules/, 'where people look');
		is(w.call('account_set', { name: 'new', password: 'x' }).error, 'store', 'nothing is written into it');
		w.write('config/fusion_portal', good); w.call('reload', {}); s = w.call('status', {}); is([ s.applied, s.error, s.warnings[0] != 'rules' ], [ true, null, true ], 'repaired'); is(state(a), 'user', 'still in');
	},
	started_unreadable: () => {     // the daemon has started with half a file: somebody's gate may be there, and the flash knows the sessions
		is(w.rules(), '', 'whatever gate there is stays'); let s = w.call('status', {}); is([ s.applied, s.error ], [ false, 'the settings file cannot be read' ], 'said so');
		is(guest(w.device(2)).error, 'off', 'nobody is let in'); w.call('save', {}); is(json(w.file('etc/state.json')).use.carl, 5, 'the state is not overwritten');
		w.write('config/fusion_portal', w.file('config/good')); w.device(1); w.call('reload', {}); is(state('192.168.77.141'), 'user', 'repaired: everybody as before');
		has(w.rules(), /add table bridge fusion_portal/, 'with a gate'); is(w.call('accounts', {}).accounts[0].used, 5, 'and the use');
	},
	bad_numbers: () => {    // written by hand: a limit that cannot be read is not "no limit"
		let a = w.device(1), of = () => w.call('accounts', {}).accounts[0];
		for (let k, v in { guest_data: '500MB', guest_down: '32', guest_up: 'fast', guest_again: '-1' }) { main({ [k]: v }); is(guest(a).error, 'guest', `${k} ${v}: no guests`); main({ [k]: '0' }); }
		is(guest(a), { ok: true }, 'repaired'); logout(a); main({ guest_time: '30m' }); guest(a); is(left(a), 7 * DAY, 'a time has a usual value'); logout(a);
		account('carl', { data: 5 });
		for (let k, v in { data: '1.5', devices: 'one', down: '63', up: '1 Mbit' }) {
			let old; settings(c => { c.foreach('fusion_portal', 'account', s => { old = s[k]; c.set('fusion_portal', s['.name'], k, v); }); });
			is(of().enabled, false, `${k} ${v}: switched off`); is(login(a, 'carl').error, 'password', 'for everybody'); w.pass(20);
			settings(c => { c.foreach('fusion_portal', 'account', s => { c.set('fusion_portal', s['.name'], k, old ?? '0'); }); }); is(of().enabled, true, 'repaired');
		}
		has(w.said, /account carl: unreadable limit, switched off/, 'and why');
	},
	bad_places: () => {
		for (let p in [ [ '8880', '8880', 8880 ], [ '8880', '8879', 8880 ], [ '9000', '8999', 8880 ], [ '8000', '8001', 8000 ] ]) {
			main({ page_port: p[0], catch_port: p[1] }); let s = w.call('status', {}); is([ s.page_port, s.catch_port ], [ p[2], p[2] + 1 ], `page ${p[0]}, second port ${p[1]}`);
			has(w.rules(), regexp(`tcp dport ${p[2]} accept`), 'in the rules');
		}
		main({ bridge: 'br-wlan' }); let s = w.call('status', {}); is([ s.gate, s.error, s.warnings[0] ], [ 'error', 'there is no bridge br-wlan', 'rules' ], 'a bridge that is not there');
		main({ bridge: 'br-lan' }); is(w.call('status', {}).gate, 'on', 'and one that is');
	},
	record: () => {
		let a = w.device(1); main({ guest: '0' });
		for (let i = 0; i < 300; i++) { guest(a); login(w.device(2), 'x', 'wrong'); w.pass(700); }
		let n = length(filter(w.call('log', {}).entries, e => e.event == 'refused')); is(n <= 200, true, `refusals do not fill the record: ${n}`);
		main({ guest: '1', guest_down: '0', guest_up: '0' });     // without limits, whose rules are a program or two for each of them
		for (let i = 0; i < 300; i++) { guest(a); logout(a); } is(length(w.call('log', {}).entries), 500, 'five hundred at the most');
		is(w.call('log', { limit: 3, filter: 'in' }).entries[2].event, 'login', 'filtered'); w.call('clear_log', {});
		is(length(w.call('log', {}).entries), 1, 'cleared');
	}
};
cases[getenv('PORTAL_CASE')]();
let faults = filter(w.said, s => index(s, 'ERROR') == 0 && !match(s, regexp(getenv('PORTAL_MAY_SAY') || 'nothing')));
is(faults, [], 'errors in the system log');
print('ok\n');
