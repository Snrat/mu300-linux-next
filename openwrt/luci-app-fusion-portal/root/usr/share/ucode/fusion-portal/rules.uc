// The nftables text of the hotspot's sign-in. Three tables, each where only it can work:
//
// bridge fusion_portal   the gate: every port of the LAN bridge except the exempt ones. fw4's software flowtable forwards
//                        a running connection at the port itself, before the bridge, so a signed-in device passes these
//                        rules only with the first packets of a connection and costs nothing after them. A device that is
//                        not signed in never gets that far: nothing of it reaches the forward chain, where flows begin.
//                        Ending a session is therefore two steps: take it out here, then cut its connections
//                        (conntrack.uc), which makes the flowtable let go of them at once.
// netdev fusion_portal   speed and data limits, before the flowtable. Exists only while a session needs it. Downloads get
//                        their pace from the queue whose number is set here (shaper.uc), where the port can have one;
//                        the limit in these rules is then a quarter higher and only stops what does not slow down, or
//                        what passes in the moment in which a new port has no queues yet.
// inet fusion_portal     keeps devices that may only use the internet away from the device's own pages and from other
//                        devices on the LAN. Before NAT: another extension may redirect their DNS or TCP to itself.
//
// A new port of the bridge is behind the gate without any action, because the rules name the exempt ports, not the others.

import { MAJOR } from 'fusion-portal.shaper';

const LIMITED = -150;         // before the flowtable (filter = 0)
const GATE = -250, OUT = 250; // the bridge's own hooks; nothing else in the images uses them
// how many may be signed in, and how many new addresses each of them may use at once and then in an hour. The lists of used
// addresses have room for that and forget what has opened no connection for a day: a full list would mean "signed in" and no
// network for whoever comes next
export const SESSIONS = 1000, NEW4 = 20, NEW6 = 60;

function list(items) { return length(items) ? `elements = { ${join(', ', items)} }` : ''; }
function quoted(names) { return map(names, n => `"${n}"`); }
// a name for nftables out of anything: every other byte as _xx
function id(s) { return replace(s, /[^A-Za-z0-9]/g, c => sprintf('_%02x', ord(c))); }

// the names of a session's objects: an account's allowance is one object for all its devices
export function quota_name(s) { return s.kind == 'user' ? 'a_' + id(s.user) : 'g_' + id(s.mac); };
function rate_name(s, dir) { return dir + '_' + id(s.mac); }
function rate_text(kbit) {
	// kbit/s to bytes; a burst of 125 ms, at least 128 KiB: one GSO packet alone is up to 64 KiB
	let rate = int(kbit * 1000 / 8), burst = max(int(rate / 8), 131072);
	return `rate over ${rate} bytes/second burst ${burst} bytes`;
}
// strict: the session belongs to the port too, so the same address elsewhere is a stranger
function gate_element(s, strict) {
	return strict ? { set: 'by_port', key: `${s.mac} . "${s.port}"` } : { set: 'by_mac', key: s.mac };
}
function lasts(left) { return left == null ? '' : ` timeout ${max(1, int(left))}s`; }

// ---- the gate -------------------------------------------------------------------------------------------------------
// s: { mac, port, own_pages }, left: seconds or null
export function open_gate(s, left, strict) {
	let e = gate_element(s, strict), out = [];
	if (!s.own_pages) {
		push(out, `add element bridge fusion_portal internet_only { ${s.mac} }`);
		push(out, `add element inet fusion_portal internet_only { ${s.mac} }`);
	}
	// last: this is what lets it through
	push(out, `add element bridge fusion_portal ${e.set} { ${e.key}${lasts(left)} }`);
	return out;
};
export function close_gate(s, strict) {
	let e = gate_element(s, strict);
	return [ `destroy element bridge fusion_portal ${e.set} { ${e.key} }`,
		`destroy element bridge fusion_portal internet_only { ${s.mac} }`,
		`destroy element inet fusion_portal internet_only { ${s.mac} }` ];
};
// a new end for a running session: out and in again in one transaction
export function change_gate(s, left, strict) { return [ ...close_gate(s, strict), ...open_gate(s, left, strict) ]; };

// 30 minutes for the device's own pages
export function manage(mac, left) {
	let out = [];
	for (let family in ['bridge', 'inet']) {
		push(out, `destroy element ${family} fusion_portal manage { ${mac} }`);
		if (left > 0) push(out, `add element ${family} fusion_portal manage { ${mac}${lasts(left)} }`);
	}
	return out;
};
// the addresses a device has used, so that its connections can be found when its session ends
export function forget_addresses(seen, mac) {
	let out = [];
	for (let a in (seen?.v4?.[mac] || [])) push(out, `destroy element bridge fusion_portal seen4 { ${mac} . ${a} }`);
	for (let a in (seen?.v6?.[mac] || [])) push(out, `destroy element bridge fusion_portal seen6 { ${mac} . ${a} }`);
	// what is forgotten may be written down again, or a device that signs in often would at last be in without a network
	for (let v in [4, 6]) push(out, `destroy element bridge fusion_portal new${v} { ${mac} }`);
	return out;
};

// c: { bridge, mac, ip4, own4[], ip6, own6[], page, catcher, exempt[], trusted[], strict,
//      sessions: [ { s, left } ], managers: { mac: seconds }, seen: { v4: { mac: [] }, v6: { mac: [] } } }
// One transaction, also over a table that is there: `flush table` takes the rules out and leaves the sets. anew: the sets go
// too, for a table of another version of this file, whose sets the kernel would not change.
export function gate(c, anew) {
	let closed = c.catcher + 1, own = [];
	const members = c.strict ? { up: 'ether saddr . iifname @by_port', down: 'ether daddr . oifname @by_port' }
		: { up: 'ether saddr @by_mac', down: 'ether daddr @by_mac' };
	const unicast = 'ether daddr & 01:00:00:00:00:00 == 00:00:00:00:00:00';
	let sets = [ 'by_mac', 'by_port', 'trusted', 'exempt', 'internet_only', 'manage', 'own4', 'own6' ];
	let text = `${anew ? 'destroy table bridge fusion_portal\ndestroy table inet fusion_portal\n' : ''}add table bridge fusion_portal
add table inet fusion_portal
flush table bridge fusion_portal
flush table inet fusion_portal
table bridge fusion_portal {
	set by_mac { type ether_addr; flags timeout; }
	set by_port { type ether_addr . ifname; flags timeout; }
	set trusted { type ether_addr; }
	set exempt { type ifname; }
	set internet_only { type ether_addr; }
	set manage { type ether_addr; flags timeout; }
	set own4 { type ipv4_addr; }
	set own6 { type ipv6_addr; }
	set seen4 { type ether_addr . ipv4_addr; flags dynamic,timeout; timeout 1d; size 32768; }
	set seen6 { type ether_addr . ipv6_addr; flags dynamic,timeout; timeout 1d; size 65536; }
	set new4 { type ether_addr; flags dynamic,timeout; timeout 1h; size 2048; }
	set new6 { type ether_addr; flags dynamic,timeout; timeout 1h; size 2048; }
	# how much each device that is not signed in may ask for; full means no answer, not no limit
	set dns_rate { type ether_addr; flags dynamic,timeout; timeout 1m; size 1024; }
	set tcp_rate { type ether_addr; flags dynamic,timeout; timeout 1m; size 1024; }
	# where such a device wanted to go before it was sent to this router: put back in the answers. All that the limits below
	# let in during one timeout has to fit: whoever could keep a map full would keep the page from every new device
	map dns4 { type ipv4_addr . inet_service : ipv4_addr; flags dynamic,timeout; timeout 30s; size 8192; }
	map dns6 { type ipv6_addr . inet_service : ipv6_addr; flags dynamic,timeout; timeout 30s; size 8192; }
	map web4 { type ipv4_addr . inet_service : ipv4_addr; flags dynamic,timeout; timeout 10s; size 16384; }
	map web6 { type ipv6_addr . inet_service : ipv6_addr; flags dynamic,timeout; timeout 10s; size 16384; }
	map no4 { type ipv4_addr . inet_service : ipv4_addr; flags dynamic,timeout; timeout 10s; size 16384; }
	map no6 { type ipv6_addr . inet_service : ipv6_addr; flags dynamic,timeout; timeout 10s; size 16384; }
	map no4p { type ipv4_addr . inet_service : inet_service; flags dynamic,timeout; timeout 10s; size 16384; }
	map no6p { type ipv6_addr . inet_service : inet_service; flags dynamic,timeout; timeout 10s; size 16384; }

	chain member {
		# only through this router: not to a computer on another port
		ether saddr @internet_only ${unicast} ether daddr != ${c.mac} drop
		# an address is written down once; the list is what a session's end cuts. A few new ones at a time: a device
		# that invents addresses must not fill it for the others
		ether saddr . ip saddr @seen4 update @seen4 { ether saddr . ip saddr } accept
		ether saddr . ip6 saddr @seen6 update @seen6 { ether saddr . ip6 saddr } accept
		ip saddr 0.0.0.0 udp dport 67 accept
		meta protocol ip update @new4 { ether saddr limit rate ${NEW4}/hour burst ${NEW4} packets } add @seen4 { ether saddr . ip saddr } accept
		meta protocol ip6 update @new6 { ether saddr limit rate ${NEW6}/hour burst ${NEW6} packets } add @seen6 { ether saddr . ip6 saddr } accept
		meta protocol { ip, ip6, vlan } drop
		accept
	}
	chain stranger {
		meta protocol 0x888e accept
		# nobody else speaks for the router
		arp saddr ip @own4 drop
		meta protocol arp accept
		${unicast} ether daddr != ${c.mac} drop
		# an address, neighbours, ping to the router
		ip daddr { 255.255.255.255${c.ip4 ? ', ' + c.ip4 : ''} } udp sport 68 udp dport 67 accept
		ip6 daddr { fe80::/10, ff02::/16 } udp dport 547 accept
		ip6 daddr { fe80::/10, ff02::/16 } icmpv6 type { 130, 131, 132, 133, 135, 136, 143 } accept
		ip6 daddr @own6 icmpv6 type { 128, 135, 136 } accept
		ip daddr @own4 icmp type echo-request accept
		# the 30 minutes for the device's own pages
		ether saddr @manage ip daddr @own4 accept
		ether saddr @manage ip6 daddr @own6 accept
		# names: any server it asks is this router
		udp dport 53 update @dns_rate { ether saddr limit rate 10/second burst 60 packets } limit rate 100/second burst 300 packets jump names
		meta l4proto tcp update @tcp_rate { ether saddr limit rate 100/second burst 400 packets } limit rate 1000/second burst 4000 packets jump pages
		drop
	}
	chain names {${c.ip4 ? `
		update @dns4 { ip saddr . udp sport : ip daddr } ip daddr set ${c.ip4} accept` : ''}
		update @dns6 { ip6 saddr . udp sport : ip6 daddr } ip6 daddr set ${c.ip6} accept
	}
	chain pages {
		ip daddr @own4 tcp dport ${c.page} accept
		ip6 daddr @own6 tcp dport ${c.page} accept${c.ip4 ? `
		tcp dport 80 update @web4 { ip saddr . tcp sport : ip daddr } ip daddr set ${c.ip4} tcp dport set ${c.catcher} accept` : ''}
		tcp dport 80 update @web6 { ip6 saddr . tcp sport : ip6 daddr } ip6 daddr set ${c.ip6} tcp dport set ${c.catcher} accept
		# anything else goes to a closed port here: a refusal at once instead of a page that never loads${c.ip4 ? `
		update @no4 { ip saddr . tcp sport : ip daddr } update @no4p { ip saddr . tcp sport : tcp dport } ip daddr set ${c.ip4} tcp dport set ${closed} accept` : ''}
		update @no6 { ip6 saddr . tcp sport : ip6 daddr } update @no6p { ip6 saddr . tcp sport : tcp dport } ip6 daddr set ${c.ip6} tcp dport set ${closed} accept
	}
	chain from_device {
		type filter hook prerouting priority ${GATE}; policy drop;
		meta ibrname != "${c.bridge}" accept
		iifname @exempt accept${c.strict ? '' : `
		ether saddr @trusted goto member`}
		${members.up} goto member
		goto stranger
	}
	chain to_device {
		type filter hook postrouting priority ${OUT}; policy drop;
		meta obrname != "${c.bridge}" accept
		oifname @exempt accept${c.strict ? '' : `
		ether daddr @trusted accept`}
		${members.down} accept
		ether daddr & 01:00:00:00:00:00 != 00:00:00:00:00:00 accept
		tcp sport ${c.catcher} ip saddr set ip daddr . tcp dport map @web4 tcp sport set 80 accept
		tcp sport ${c.catcher} ip6 saddr set ip6 daddr . tcp dport map @web6 tcp sport set 80 accept
		tcp sport ${closed} ip saddr set ip daddr . tcp dport map @no4 tcp sport set ip daddr . tcp dport map @no4p accept
		tcp sport ${closed} ip6 saddr set ip6 daddr . tcp dport map @no6 tcp sport set ip6 daddr . tcp dport map @no6p accept
		udp sport 53 ip saddr set ip daddr . udp dport map @dns4 accept
		udp sport 53 ip6 saddr set ip6 daddr . udp dport map @dns6 accept
		meta protocol { arp, 0x888e } accept
		ip saddr @own4 accept
		ip6 saddr @own6 accept
		ip6 saddr fe80::/10 icmpv6 type { 129, 134, 135, 136 } accept
		icmpv6 type { 135, 136 } accept
	}
}
table inet fusion_portal {
	set internet_only { type ether_addr; }
	set manage { type ether_addr; flags timeout; }
	chain own_pages {
		type filter hook prerouting priority raw - 10; policy accept;
		iifname != "${c.bridge}" accept
		ether saddr != @internet_only accept
		ether saddr @manage accept
		fib daddr type != local accept
		tcp dport != { 53, ${c.page}, ${c.catcher}, ${closed} } reject with tcp reset
		udp dport != { 53, 67, 123, 547 } drop
	}
	chain other_devices {
		type filter hook forward priority filter - 10; policy accept;
		iifname "${c.bridge}" oifname "${c.bridge}" ether saddr @internet_only drop
	}
}
`;
	for (let set in sets) text += `flush set bridge fusion_portal ${set}\n`;
	text += 'flush set inet fusion_portal internet_only\nflush set inet fusion_portal manage\n';
	const fill = (set, items) => { if (length(items)) push(own, `add element bridge fusion_portal ${set} { ${join(', ', items)} }`); };
	fill('exempt', quoted(c.exempt)); fill('own4', c.own4); fill('own6', c.own6);
	if (!c.strict) fill('trusted', c.trusted);
	for (let mac, left in c.managers) push(own, ...manage(mac, left));
	for (let mac, addrs in (c.seen?.v4 || {})) fill('seen4', map(addrs, a => `${mac} . ${a}`));
	for (let mac, addrs in (c.seen?.v6 || {})) fill('seen6', map(addrs, a => `${mac} . ${a}`));
	for (let x in c.sessions) push(own, ...open_gate(x.s, x.left, c.strict));
	return text + join('\n', own) + '\n';
};

// everything gone: the hotspot is open
export function nothing() {
	return 'destroy table bridge fusion_portal\ndestroy table inet fusion_portal\ndestroy table netdev fusion_portal\n';
};

// ---- the limited lane ----------------------------------------------------------------------------------------------
// l: { down, up } kbit/s, quota: null or { fresh, limit, used } in bytes, and the number of the download's queue, if any
export function limited_adds(s, l, quota, queue) {
	let out = [], q = quota_name(s);
	const el = (set, text) => push(out, `add element netdev fusion_portal ${set} { ${text} }`);
	if (quota) {
		if (quota.fresh) push(out, `add quota netdev fusion_portal ${q} { over ${quota.limit} bytes used ${quota.used} bytes }`);
		el('allowance', `${s.mac} : "${q}"`);
	}
	for (let dir in ['up', 'down'])
		if (l[dir]) {
			push(out, `add limit netdev fusion_portal ${rate_name(s, dir)} { ${rate_text(dir == 'down' && queue ? int(l.down * 5 / 4) : l[dir])} }`);
			el(dir + '_rate', `${s.mac} : "${rate_name(s, dir)}"`);
		}
	if (l.down && queue) el('down_class', `${s.mac} : ${sprintf('%x:%x', MAJOR, queue)}`);
	el('up', `${s.mac} counter packets 0 bytes ${s.up || 0}`);
	el('down', `${s.mac} counter packets 0 bytes ${s.down || 0}`);
	el('members', s.mac);
	return out;
};
export function limited_drops(s, last_of_quota) {
	let out = map(['members', 'allowance', 'up_rate', 'down_rate', 'down_class', 'up', 'down'], set => `destroy element netdev fusion_portal ${set} { ${s.mac} }`);
	if (last_of_quota) push(out, `destroy quota netdev fusion_portal ${quota_name(s)}`);
	for (let dir in ['up', 'down']) push(out, `destroy limit netdev fusion_portal ${rate_name(s, dir)}`);
	return out;
};
// for everybody else one lookup per packet and direction, and that only while this table exists
export function limited(ports, adds) {
	let on = `devices = { ${join(', ', quoted(ports))} } priority ${LIMITED}; policy accept;`;
	return `add table netdev fusion_portal
delete table netdev fusion_portal
table netdev fusion_portal {
	set members { type ether_addr; }
	map allowance { type ether_addr : quota; }
	map up_rate { type ether_addr : limit; }
	map down_rate { type ether_addr : limit; }
	map down_class { type ether_addr : classid; }
	set up { type ether_addr; counter; }
	set down { type ether_addr; counter; }
	chain up_limits {
		limit name ether saddr map @up_rate drop
		quota name ether saddr map @allowance drop
		ether saddr @up accept
	}
	chain down_limits {
		limit name ether daddr map @down_rate drop
		quota name ether daddr map @allowance drop
		meta priority set ether daddr map @down_class
		ether daddr @down accept
	}
	chain from_device { type filter hook ingress ${on}
		ether saddr @members goto up_limits
	}
	chain to_device { type filter hook egress ${on}
		ether daddr @members goto down_limits
	}
}
${join('\n', adds)}
`;
};
