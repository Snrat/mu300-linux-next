// Ends the running connections of one address. fw4's flowtable forwards a connection at the port, before the gate, for as
// long as its conntrack entry lives; the kernel stops doing so in the moment the entry is deleted (flow_offload_lookup
// returns nothing for a dying entry), and the next packet meets the gate again.
// The kernel deletes by a partial tuple (CTA_FILTER), so one message per direction is enough: no list, no tool.
import { le32, attr, message as whole, talk } from 'fusion-portal.netlink';

const NETLINK_NETFILTER = 12, AF_INET = 2, AF_INET6 = 10;
const CT_DELETE = 0x0102, REQUEST_ACK = 5, NESTED = 0x8000;
const TUPLE_ORIG = 1, TUPLE_REPLY = 2, TUPLE_IP = 1, IP_V4_SRC = 1, IP_V6_SRC = 3, FILTER = 25, BY_SOURCE = 1;

// the message that deletes every entry whose original (or answering) side has this source address
export function message(addr, tuple, seq) {
	let bytes = iptoarr(addr);
	if (!bytes) return null;
	let v6 = length(bytes) == 16;
	// nfgenmsg: family, version, resource id
	let body = chr(v6 ? AF_INET6 : AF_INET, 0, 0, 0) +
		attr(tuple | NESTED, attr(TUPLE_IP | NESTED, attr(v6 ? IP_V6_SRC : IP_V4_SRC, chr(...bytes)))) +
		attr(FILTER | NESTED, attr(tuple, le32(BY_SOURCE)));
	return whole(CT_DELETE, REQUEST_ACK, seq, body);
};

// sends each message and waits for its confirmation; false when one failed
function send(messages, report) {
	let k = talk(NETLINK_NETFILTER), ok = !!k;
	if (!k) { report?.('conntrack: no netfilter socket'); return false; }
	for (let m in messages) { let failed = k.ask(m); if (failed) { ok = false; report?.(`conntrack: a connection was not cut (${failed})`); } }
	k.close();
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
	return send([ whole(CT_DELETE, REQUEST_ACK, 1, chr(0, 0, 0, 0)) ], report);
};
