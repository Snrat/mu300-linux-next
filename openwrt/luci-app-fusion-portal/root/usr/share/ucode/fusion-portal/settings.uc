// The settings file /etc/config/fusion_portal: read, checked, and written for accounts and blocked devices.
import { cursor } from 'uci';
import { stat } from 'fs';

const FILE = 'fusion_portal';
// loaded by its path the file is taken as it is. By its name uci would add what somebody has staged with `uci set`, and
// committing an account here would store that too
const PATH = '/etc/config/fusion_portal', WIRELESS = '/etc/config/wireless';
export const MAX = { time: 525600, data: 10000000, rate: 10000000, devices: 250, remember_days: 365, accounts: 1000 };
const MIN_RATE = 64;

// from libucode 2026.07.09 a pattern without the s flag is multi-line: only a match of the whole value counts
export function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; };
export function good_mac(s) {
	s = lc(type(s) == 'string' ? s : '');
	return whole(s, /^([0-9a-f]{2}:){5}[0-9a-f]{2}$/) && !(hex(substr(s, 0, 2)) & 1) && s != '00:00:00:00:00:00' ? s : null;
};
function clean(s) {
	for (let i = 0; i < length(s); i++) { let c = ord(s, i); if (c < 32 || c == 127) return false; }
	return true;
}
// characters of a UTF-8 text, or -1 when it is none
export function characters(s) {
	let n = 0;
	for (let i = 0; i < length(s); n++) {
		let c = ord(s, i), more = c < 0x80 ? 0 : c >= 0xc2 && c < 0xe0 ? 1 : c >= 0xe0 && c < 0xf0 ? 2 : c >= 0xf0 && c < 0xf5 ? 3 : -1;
		if (more < 0) return -1;
		for (let k = 1; k <= more; k++) if (i + k >= length(s) || (ord(s, i + k) & 0xc0) != 0x80) return -1;
		i += more + 1;
	}
	return n;
};
export function good_name(s, max) {
	if (type(s) != 'string' || length(s) < 1 || length(s) > 64 || !clean(s) || trim(s) !== s) return false;
	let n = characters(s);
	return n > 0 && n <= (max || 32);
};
export function good_password(s) { return type(s) == 'string' && length(s) > 0 && length(s) <= 128 && clean(s); };
export function good_hash(s) { return !!whole(s, /^\$6\$[A-Za-z0-9.\/]{1,16}\$[A-Za-z0-9.\/]{86}$/); };
// the moment a day ends, in the device's time zone; null when it is no date
export function day_end(s) {
	let m = whole(s, /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/);
	if (!m) return null;
	let y = int(m[1], 10), mon = int(m[2], 10), d = int(m[3], 10);
	if (y < 2020 || y > 2099) return null;
	let t = timelocal({ year: y, mon, mday: d, hour: 12, min: 0, sec: 0 }), back = localtime(t);
	if (back.mon != mon || back.mday != d) return null;
	return timelocal({ year: y, mon, mday: d + 1, hour: 0, min: 0, sec: 0 });
};
export function good_number(key, n) {
	if (type(n) != 'int' || n < 0) return false;
	if (key in ['down', 'up']) return n == 0 || (n >= MIN_RATE && n <= MAX.rate);
	return n <= MAX[key];
};

function number(v, key, usual, note) {
	if (v == null) return usual;
	let n = whole(v, /^[0-9]{1,9}$/) ? int(v, 10) : null;
	if (n != null && good_number(key, n)) return n;
	note?.(`setting ${key}: '${v}' is out of range` + (usual == null ? '' : `, using ${usual}`));
	return usual;
}
// data, speed, devices, the pause: null when there is something that cannot be read. Taking the usual value, which is none,
// would lift a limit that somebody wanted, so whoever it is for is switched off instead, as with an unreadable date
function limit(v, key, note) { return length(v) ? number(v, key, null, note) : 0; }
function unreadable(limits) { return length(filter(values(limits), n => n == null)) > 0; }
function port(v, usual) { let n = whole(v, /^[0-9]{4,5}$/) ? int(v, 10) : 0; return n >= 1024 && n < 65535 ? n : usual; }
function names(v) {
	let l = type(v) == 'array' ? v : v == null ? [] : split(v, ' ');
	return uniq(filter(l, n => whole(n, /^[A-Za-z0-9_.:-]{1,15}$/)));
}
function flag(v, usual) { return v == null ? usual : v in ['1', 'on', 'true', 'yes', 'enabled']; }

// changes with every commit, which puts a new file in the place of the old one
export function stamp(path) { let s = stat(path || PATH); return s ? `${s.inode}.${s.mtime}.${s.size}` : null; };

export function load(note) {
	let u = cursor(), read_as = stamp();
	// a file that is there and cannot be read does not say "switched off": the caller has to leave everything as it is
	let unknown = !u.load(PATH) && !!read_as;
	let m = u.get_all(FILE, 'main') || {};
	let c = { enabled: flag(m.enabled, false), strict: flag(m.strict, false), count_use: flag(m.count_use, false),
		bridge: names(m.bridge)[0] || 'br-lan', page: port(m.page_port, 8880), catcher: port(m.catch_port, 8881),
		title: m.title || '', notice: m.notice || '', lang: m.lang in ['zh', 'en', 'tr'] ? m.lang : 'auto',
		exempt_ports: names(m.exempt_port), accounts: {}, trusted: {}, blocked: {}, stamp: read_as, unreadable: unknown };
	// the port after the second one is the closed one. The init script decides in the same way
	if (c.page == c.catcher || c.page == c.catcher + 1) {
		note?.(`page_port ${c.page} and catch_port ${c.catcher} do not go together, using 8880 and 8881`);
		c.page = 8880; c.catcher = 8881;
	}
	// remembering a browser is what makes strict verification bearable; without it a sign-in already survives
	c.remember = c.strict && flag(m.remember, false);
	c.remember_days = max(1, number(m.remember_days, 'remember_days', 30, note));
	c.guest = flag(m.guest, false) ? { time: number(m.guest_time, 'time', 10080, note), data: limit(m.guest_data, 'data', note),
		down: limit(m.guest_down, 'down', note), up: limit(m.guest_up, 'up', note), again: limit(m.guest_again, 'time', note) } : null;
	if (c.guest && unreadable(c.guest)) { note?.('guests: unreadable limit, switched off'); c.guest = null; }
	u.foreach(FILE, 'account', s => {
		if (!good_name(s.name) || !good_hash(s.password)) { note?.(`account section ${s['.name']} has no usable name or password, ignored`); return; }
		if (c.accounts[s.name]) { note?.(`account ${s.name} is there twice, the first one counts`); return; }
		let l = { data: limit(s.data, 'data', note), down: limit(s.down, 'down', note), up: limit(s.up, 'up', note), devices: limit(s.devices, 'devices', note) };
		c.accounts[s.name] = { name: s.name, password: s.password, enabled: flag(s.enabled, true),
			valid_until: day_end(s.valid_until) ? s.valid_until : null,
			time: number(s.time, 'time', 43200, note), data: l.data || 0, down: l.down || 0, up: l.up || 0, devices: l.devices || 0, manage: flag(s.manage, false) };
		if (unreadable(l)) { note?.(`account ${s.name}: unreadable limit, switched off`); c.accounts[s.name].enabled = false; }
		// a date that cannot be read must not turn into "for ever"
		if (length(s.valid_until) && !c.accounts[s.name].valid_until) { note?.(`account ${s.name}: unreadable date, switched off`); c.accounts[s.name].enabled = false; }
	});
	u.foreach(FILE, 'trusted', s => { let mac = good_mac(s.mac); if (mac) c.trusted[mac] = clean(s.name || '') ? s.name || '' : ''; });
	u.foreach(FILE, 'blocked', s => { let mac = good_mac(s.mac); if (mac) c.blocked[mac] = true; });
	u.unload();
	return c;
};

// change(cursor) stages what it wants; false when nothing could be stored
function store(change) {
	let u = cursor(), ok = u.load(PATH);
	if (ok) { change(u); ok = u.commit(FILE); }
	u.unload();
	return !!ok;
}
const TEXT = { enabled: v => v ? '1' : '0', manage: v => v ? '1' : '0' };
// looked up by name each time: the names of anonymous sections change with their place in the file
function section_of(u, name) {
	let found = null;
	u.foreach(FILE, 'account', s => { if (found == null && s.name === name) found = s['.name']; });
	return found;
}
// list: [ { name, values } ], made when there is no such account; an empty text removes an option
export function store_accounts(list) {
	return store(u => {
		for (let a in list) {
			let section = section_of(u, a.name);
			if (!section) u.set(FILE, section = u.add(FILE, 'account'), 'name', a.name);
			for (let k, v in a.values)
				if (v === '') u.delete(FILE, section, k);
				else u.set(FILE, section, k, TEXT[k] ? TEXT[k](v) : '' + v);
		}
	});
};
export function delete_account(name) { return store(u => { let section = section_of(u, name); if (section) u.delete(FILE, section); }); };
export function store_blocked(mac, on) {
	return store(u => {
		let there = [];
		u.foreach(FILE, 'blocked', s => { if (lc(s.mac || '') == mac) push(there, s['.name']); });
		if (on && !length(there)) u.set(FILE, u.add(FILE, 'blocked'), 'mac', mac);
		if (!on) for (let s in there) u.delete(FILE, s);
	});
};

// ---- what other settings say about the hotspot ---------------------------------------------------------------------
function has(v, name) { return name in (type(v) == 'array' ? v : split(v || '', ' ')); }
function port_in(list, port) {
	for (let p in (type(list) == 'array' ? list : split(list || '', ' '))) {
		let m = whole(p, /^([0-9]+)[-:]([0-9]+)$/);
		if (m ? port >= int(m[1], 10) && port <= int(m[2], 10) : p == '' + port) return true;
	}
	return false;
}
// the ones on the LAN that are switched on
function hotspots(u) {
	let out = [];
	u.foreach('wireless', 'wifi-iface', s => {
		if (s.mode != 'ap' || flag(s.disabled, false) || flag(u.get('wireless', s.device || '', 'disabled'), false) || !has(s.network || 'lan', 'lan')) return;
		let e = s.encryption || 'none';
		push(out, { section: s['.name'], ifname: s.ifname || null, ssid: s.ssid || '', encryption: e, open: !!match(e, /^(none|open|wep)/),
			isolate: flag(s.isolate, false), wpa3: !!match(e, /sae|wpa3/) });
	});
	return out;
}
export function readable(name) { return type(name) == 'string' && length(name) && clean(name) && characters(name) > 0 ? name : null; };
// the name that people have picked in their list of networks: of the hotspot on this port, or else of the first one; null when
// there is none that can be shown. Every look at the sign-in page asks, so the file is read again only when it has changed
let aired = {};
export function network_name(port) {
	let mark = stamp(WIRELESS);
	if (!mark) return null;
	if (aired.mark !== mark) { let u = cursor(); aired = { mark, list: u.load(WIRELESS) ? hotspots(u) : [] }; u.unload(); }
	return readable((filter(aired.list, h => port && h.ifname == port)[0] || aired.list[0])?.ssid);
};
export function surroundings(page, catcher) {
	let u = cursor(), out = { hotspots: hotspots(u), lan_input: true, offload: false }, zone = null, input = null, rules = {};
	u.foreach('firewall', 'defaults', s => { input = s.input; out.offload = flag(s.flow_offloading, false); });
	u.foreach('firewall', 'zone', s => { if (zone == null && has(s.network, 'lan')) { zone = s.name; input = s.input || input; } });
	if (zone != null && uc(input || 'REJECT') != 'ACCEPT') {
		for (let p in [page, catcher]) rules[p] = false;
		u.foreach('firewall', 'rule', s => {
			if (!flag(s.enabled, true) || !(s.src in [zone, '*']) || length(s.dest) || uc(s.target || '') != 'ACCEPT' || length(s.src_ip) || length(s.src_mac)) return;
			let proto = lc(type(s.proto) == 'array' ? join(' ', s.proto) : s.proto || 'tcp udp');
			if (!match(proto, /tcp|all|any/)) return;
			for (let p in [page, catcher]) if (!length(s.dest_port) || port_in(s.dest_port, p)) rules[p] = true;
		});
		out.lan_input = rules[page] && rules[catcher];
	}
	u.unload();
	return out;
};
