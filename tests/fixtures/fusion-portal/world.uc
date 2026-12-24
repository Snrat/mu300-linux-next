// The world of tests/test_fusion_portal.py: what the daemon finds around it, on a clock the test moves. The stubs of its
// modules (uloop, ubus, rtnl, nl80211, socket, log, digest) read and write this one object; fs and uci are the real ones.
import * as fs from 'fs';

let w = global.world ||= {
	mono: 5000, wall: 1798000000, timers: [], waiting: [], objects: {}, cut: [], kicked: [], said: [], neighbours: [], heard: [],
	addresses: [ { dev: 'br-lan', address: '192.168.77.1/24' }, { dev: 'br-lan', address: 'fd00:77::1/64', flags: 0 }, { dev: 'br-lan', address: 'fe80::1/64', flags: 0 } ],
	queues: {}, others: {}, foreign: {}, indexes: [ 3, 4, 5 ], asked: [], stations: {}, watched: {}, hostapd: true, root_password: 'root', kernel: [],
	dir: getenv('PORTAL_WORLD')
};
// whole seconds, as the real ones
global.clock = () => [ int(w.mono), 0 ];
global.time = () => int(w.wall);

w.mac = n => sprintf('4e:00:00:00:00:%02x', n);
// a device that has just spoken: in the neighbour table and in the bridge's
w.device = (n, port) => {
	let mac = w.mac(n), ip = '192.168.77.' + (140 + n);
	push(w.neighbours, { dev: 'br-lan', dst: ip, lladdr: mac });
	push(w.heard, { master: 'br-lan', dev: port || 'wlan0', lladdr: mac, state: 0 });
	w.stations[mac] = {};
	return ip;
};
w.gone = n => { delete w.stations[w.mac(n)]; w.heard = filter(w.heard, x => x.lladdr != w.mac(n)); };
// everything that is due by now: answers of the bus, processes that ended, timers
w.turn = () => {
	for (let i = 0; i < 10000; i++) {
		if (length(w.waiting)) { shift(w.waiting)(); continue; }
		let due = sort(filter(w.timers, t => !t.gone && t.at != null && t.at <= w.mono), (a, b) => a.at - b.at)[0];
		if (!due) return;
		due.at = null; due.run();
	}
	die('the daemon does not come to rest');
};
// time passes, timer by timer; the wall clock goes along unless told otherwise
w.pass = (seconds, still) => {
	let end = w.mono + seconds;
	w.turn();
	for (;;) {
		let next = sort(filter(w.timers, t => !t.gone && t.at != null && t.at <= end), (a, b) => a.at - b.at)[0];
		if (!next) break;
		let step = max(0, next.at - w.mono);
		w.mono += step; if (!still) w.wall += step;
		w.turn();
	}
	if (!still) w.wall += end - w.mono;
	w.mono = end;
	w.turn();
};
w.call = (name, args, object) => {
	let m = w.objects[object || 'fusion.portal'][name], out, late = false;
	for (let k in args) if (!(k in m.args)) die(`${name} has no argument ${k}`);
	let direct = m.call({ args: args || {}, defer: () => { late = true; }, reply: r => { out = r; } });
	w.turn();
	if (late && out == null) die(`${name} gave no answer`);
	return late ? out : direct;
};
w.file = name => fs.readfile(`${w.dir}/${name}`);
w.write = (name, text) => fs.writefile(`${w.dir}/${name}`, text);
// what the daemon has given nft since the last look
w.rules = () => { let text = ''; for (let f in sort(fs.glob(w.dir + '/nft/*.nft'))) { text += fs.readfile(f); fs.unlink(f); } return text; };

export const world = w;
