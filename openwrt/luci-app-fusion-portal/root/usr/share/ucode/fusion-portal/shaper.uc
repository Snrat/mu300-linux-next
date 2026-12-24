// Speed limits for downloads, as queues. A rule that throws away what is too fast does so after it has crossed the mobile
// network: at the limit a long download was up to a fifth larger for the data plan than for the device. Here a limited
// device has a queue of its own on the hotspot's port, which lets its packets go at the pace of the limit; the sender finds
// that pace by itself. Uploads need no such thing: what is thrown away there has not been sent yet.
//
// HTB with one class per limited device, fq_codel in each, so that its own calls and pages do not wait behind its download.
// The class of a packet is set in nftables (rules.uc, down_class). Everything else has one class without a limit, which on a
// full port takes turns with the others (HTB's own way past the classes would always go first).
//
// Only for ports with one transmit queue, such as the hotspot of the MU300 models (SC2355). The driver of the Pro models
// (AIC8800) has some for each station and picks one by writing over the mark that says which class a packet belongs to; and
// one queue for all of them would let everybody wait for a station that sleeps. There the rules hold the limit.
import { lsdir, readfile } from 'fs';
import { le16, le32, attr, message, talk } from 'fusion-portal.netlink';

const NETLINK_ROUTE = 0, NEWQDISC = 36, DELQDISC = 37, NEWTCLASS = 40, DELTCLASS = 41;
const ACK = 5, REPLACE = 0x100, EXCL = 0x200, CREATE = 0x400;       // (each with NLM_F_REQUEST)
const ROOT = 0xffffffff, KIND = 1, OPTIONS = 2;
// the number of our queues: how they are told from somebody else's, for example a QoS package's, which are left alone
export const MAJOR = 0x7719;
const OTHERS = 0xffff, LINE = 10000000;     // the class of everything else, faster than any port: kbit/s
// What may go at once after a pause: 15 ms of the limit, but at least one packet. In units of 64 ns. More makes a page start
// a little faster and every download worse: the sender takes the burst for the speed of the line, and what is on its way
// when the burst is over is lost (measured, see the document)
function burst(kbit) { return int(max(15000000, 12112000000 / kbit) / 64); }

function change(kind, flags, index, handle, parent, name, options) {
	return message(kind, ACK | flags, 1, chr(0, 0, 0, 0) + le32(index) + le32(handle) + le32(parent) + le32(0) + (name ? attr(KIND, name + '\0') + attr(OPTIONS, options) : ''));
}
function id(n) { return MAJOR << 16 | n; }
export function drop(index) { return change(DELQDISC, 0, index, id(0), ROOT); };
export function root(index) { return change(NEWQDISC, CREATE | EXCL, index, id(0), ROOT, 'htb', attr(2, le32(3) + le32(10) + le32(OTHERS) + le32(0) + le32(0))); };
export function pace(index, n, kbit) {
	let rate = chr(0, 1, 0, 0, 0, 0, 0, 0) + le32(int(kbit * 1000 / 8));
	return change(NEWTCLASS, CREATE | REPLACE, index, id(n), id(0), 'htb', attr(1, rate + rate + le32(burst(kbit)) + le32(burst(kbit)) + le32(n == OTHERS ? 15140 : 3028) + le32(0) + le32(0)));
};
// (how many flows it tells apart can only be said once)
export function queue(index, n, kbit, there) {
	// at a slow pace one packet alone takes longer than the 5 ms fq_codel is made for
	let target = max(5000, int(18168000 / kbit));
	return change(NEWQDISC, CREATE | REPLACE, index, 0, id(n), 'fq_codel', attr(1, le32(target)) + attr(2, le32(1000)) + attr(3, le32(target + 95000)) + attr(9, le32(4194304)) + (there ? '' : attr(5, le32(128))));
};
export function unpace(index, n) { return change(DELTCLASS, 0, index, id(n), 0); };

// from { index of a port: { number of a class: kbit/s } } to another. When the kernel refuses something, or a port has
// somebody else's queues, none of ours is left and the answer says why; otherwise null
export function shape(have, want) {
	let k = talk(NETLINK_ROUTE), wrong = null, there = {};
	if (!k) return 'no socket';
	const make = index => {
		k.ask(drop(+index));
		let r = k.ask(root(+index)) || k.ask(pace(+index, OTHERS, LINE));
		there[index] = {};
		return r ? `port ${index}: ${r == -17 ? 'it has queues of another kind' : r}` : null;
	};
	const fill = (index, classes, old) => {
		for (let n, kbit in classes) if (old[n] != kbit) {
			let r = k.ask(pace(+index, +n, kbit)) || k.ask(queue(+index, +n, kbit, old[n] != null));
			if (r) return `port ${index}, ${kbit} kbit/s: ${r}`;
		}
		for (let n in keys(old)) if (classes[n] == null) k.ask(unpace(+index, +n));
		return null;
	};
	for (let index in keys(have)) if (want[index]) there[index] = have[index]; else k.ask(drop(+index));
	// first whether every port takes them: one that does not must not cost the others anything
	for (let index in keys(want)) if (!wrong && !there[index]) wrong = make(index);
	// what somebody has taken away meanwhile is made anew, once
	for (let index, classes in want) if (!wrong && fill(index, classes, there[index])) wrong = make(index) || fill(index, classes, {});
	if (wrong) for (let index in keys(there)) k.ask(drop(+index));
	k.close();
	return wrong;
};
// also what a daemon that is gone has left
export function clear() {
	let k = talk(NETLINK_ROUTE);
	for (let port in (lsdir('/sys/class/net') || [])) { let index = +trim(readfile(`/sys/class/net/${port}/ifindex`) || ''); if (index > 0) k?.ask(drop(index)); }
	k?.close();
};
