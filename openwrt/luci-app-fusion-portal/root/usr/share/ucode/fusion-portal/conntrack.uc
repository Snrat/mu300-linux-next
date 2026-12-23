// Ends the running connections of one address. fw4's flowtable forwards a connection at the port, before the gate, for as
// long as its conntrack entry lives; the kernel stops doing so in the moment the entry is deleted (flow_offload_lookup
// returns nothing for a dying entry), and the next packet meets the gate again.
// The kernel deletes by a partial tuple (CTA_FILTER), so one message per direction is enough: no list, no tool.
import { create as socket } from 'socket';

const AF_NETLINK = 16, SOCK_RAW = 3, NETLINK_NETFILTER = 12, AF_INET = 2, AF_INET6 = 10;
const CT_DELETE = 0x0102, REQUEST_ACK = 5, NESTED = 0x8000;
const TUPLE_ORIG = 1, TUPLE_REPLY = 2, TUPLE_IP = 1, IP_V4_SRC = 1, IP_V6_SRC = 3, FILTER = 25, BY_SOURCE = 1;

function le16(n) { return chr(n & 255, (n >> 8) & 255); }
function le32(n) { return le16(n & 0xffff) + le16((n >> 16) & 0xffff); }
function attr(kind, data) {
	let len = length(data) + 4, pad = (4 - len % 4) % 4;
	return le16(len) + le16(kind) + data + substr('\0\0\0', 0, pad);
}

// the message that deletes every entry whose original (or answering) side has this source address
export function message(addr, tuple, seq) {
	let bytes = iptoarr(addr);
	if (!bytes) return null;
	let v6 = length(bytes) == 16;
	// nfgenmsg: family, version, resource id
	let body = chr(v6 ? AF_INET6 : AF_INET, 0, 0, 0) +
		attr(tuple | NESTED, attr(TUPLE_IP | NESTED, attr(v6 ? IP_V6_SRC : IP_V4_SRC, chr(...bytes)))) +
		attr(FILTER | NESTED, attr(tuple, le32(BY_SOURCE)));
	return le32(16 + length(body)) + le16(CT_DELETE) + le16(REQUEST_ACK) + le32(seq) + le32(0) + body;
};

// sends each message and waits for its confirmation (NLMSG_ERROR with the number 0); false when one failed
function send(messages, report) {
	let s = socket(AF_NETLINK, SOCK_RAW, NETLINK_NETFILTER), ok = !!s;
	if (!s) { report?.('conntrack: no netfilter socket'); return false; }
	for (let m in messages) {
		let answer = m && s.send(m) == length(m) ? s.recv(4096) : null;
		let failed = answer == null || length(answer) < 20 || ord(answer, 4) != 2 ? -1 :
			(ord(answer, 16) | ord(answer, 17) << 8 | ord(answer, 18) << 16 | ord(answer, 19) << 24);
		if (failed) { ok = false; report?.(`conntrack: a connection was not cut (${failed})`); }
	}
	s.close();
	return ok;
}

// everything that runs from or to these addresses
export function cut(addrs, report) {
	let messages = [];
	for (let addr in addrs) for (let tuple in [TUPLE_ORIG, TUPLE_REPLY]) push(messages, message(addr, tuple, length(messages) + 1));
	return !length(messages) || send(messages, report);
};
// everything there is. Running TCP connections are picked up again with their next packet if the rules let them pass
export function cut_all(report) {
	return send([ le32(20) + le16(CT_DELETE) + le16(REQUEST_ACK) + le32(1) + le32(0) + chr(0, 0, 0, 0) ], report);
};
