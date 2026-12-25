// Connections that clients leave behind when they go (docs/WIFI-AUTO-SLEEP.zh-CN.md).
//
// With nobody on the hotspot a proxy, a VPN or a server far away still goes on with the connections the clients had.
// They carry nothing, but their keep-alives come more often than the modem falls asleep. No program is known by name
// here: once these rules are in place, whoever speaks on an older connection over an uplink is told that it is closed.
// Newer connections are left alone for as long as they carry something, and those somebody opened to the device from
// outside always.
export const table = 'mu300_left_behind';
export const remove = `table inet ${table} {\n}\ndelete table inet ${table}\n`;

// Require the match to cover the input: newer ucode may treat ^/$ as line anchors.
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }
function names(list) { return sort(uniq(filter(list, d => type(d) == 'string' && whole(d, /^[A-Za-z0-9_.@-]{1,15}$/)))); }
function quoted(list) { return join(', ', map(list, d => `"${d}"`)); }

// The devices Internet traffic leaves by, from the kernel's routes: Wi-Fi as an uplink is not netifd's. A proxy's own
// tables do not count.
export function uplinks(routes) {
    return names(map(filter(routes || [], r => r.table == 254 && r.type == 1 && (r.dst == null || r.dst in ['0.0.0.0/0', '::/0'])), r => r.oif));
};
// The devices the hotspot's clients are behind: those of the networks its access points belong to.
export function clients(networks, dump) {
    return names(map(filter(dump?.interface || [], i => i.interface in networks), i => i.l3_device));
};

// A packet that only says that its sender is still there: the headers and nothing after them.
function bare(field, header) {
    let sizes = [];
    for (let words = 5; words <= 15; words++) push(sizes, `${header + 4 * words} . ${words}`);
    return `${field} length . tcp doff { ${join(', ', sizes)} }`;
}
const BARE = [bare('ip', 20), bare('ip6', 0)];

// First only the connections opened from now on are noted, so that none of them is in the middle of something when the
// older ones are closed. An entry lasts for five minutes after the last data in either direction, bare keep-alives do
// not count: a proxy that looks up one name with nobody here would otherwise keep that connection, and the modem, awake
// for good. A TCP connection is new with its first packet only: one that conntrack forgot when the uplink came back with
// another address is an old one.
const opens = 'tcp flags & (fin | syn | rst | ack) == syn', noted = `ct state new meta l4proto udp add @newer { ct id }
		${opens} add @newer { ct id }`;
export const watch = `${remove}table inet ${table} {
	set newer {
		typeof ct id
		size 65535
		flags dynamic,timeout
		timeout 5m
	}
	chain opened {
		type filter hook output priority filter + 9; policy accept;
		${noted}
	}
	chain opened_through {
		type filter hook forward priority filter + 9; policy accept;
		${noted}
	}
	chain heard {
		type filter hook input priority filter - 10; policy accept;
		meta l4proto != tcp accept
		${join('\n\t\t', map(BARE, b => b + ' accept'))}
		ct id @newer update @newer { ct id }
	}
}
`;

// How they hear of it:
//   sent     the device's own programs: a reset for TCP, also for one that only listens, when it acknowledges what
//            arrives. The server's next packet then finds no connection and is reset as well. UDP has no reset, so with
//            HOLD it stays here for a minute: a QUIC tunnel gives up after half of that, WireGuard goes on afterwards.
//            A service that answers somebody outside has a low port, also when conntrack has forgotten who began.
//   through  a client's own connection, without a proxy: the server is told, the client is gone
export function close(uplinks, clients, hold) {
    let known = `ct state != { new, established } accept
		ct state new meta l4proto != tcp accept
		${opens} accept
		tcp flags & rst == rst accept
		ct status expected accept
		${join('\n\t\t', map(BARE, b => `ct id @newer ${b} accept`))}
		ct id @newer update @newer { ct id } accept`;
    return `table inet ${table} {
	set uplink {
		type ifname
		elements = { ${quoted(uplinks)} }
	}
	set hold {
		type ifname
		flags timeout${hold ? `\n		elements = { ${join(', ', map(uplinks, d => `"${d}" timeout 60s`))} }` : ''}
	}
	chain sent {
		type filter hook output priority filter + 10; policy accept;
		oifname != @uplink accept
		${known}
		ct direction reply accept
		tcp sport < 32768 accept
		meta l4proto tcp reject with tcp reset
		oifname @hold meta l4proto udp drop
	}
${length(clients) ? `	chain through {
		type filter hook forward priority filter - 10; policy accept;
		iifname != @uplink oifname != @uplink accept
		iifname != { ${quoted(clients)} } oifname != { ${quoted(clients)} } accept
		${known}
		meta l4proto tcp reject with tcp reset
		meta l4proto udp reject
	}
` : ''}}
`;
};
