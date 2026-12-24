import { world as w } from 'world';
export const SOCK_STREAM = 1, MSG_DONTWAIT = 64;
// netfilter's netlink socket: takes down what is cut and says yes
// or its routing one: keeps the queues and refuses what the real one refuses (w.foreign: a port with somebody else's)
function u32(m, at) { return ord(m, at) | ord(m, at + 1) << 8 | ord(m, at + 2) << 16 | ord(m, at + 3) << 24; }
function flows(m) { for (let i = 36; i < length(m); i += 4) if (u32(m, i) == 0x00050008) return true; return false; }
function tc(m) {
	let kind = ord(m, 4), flags = ord(m, 6) | ord(m, 7) << 8, index = u32(m, 20), handle = u32(m, 24), parent = u32(m, 28), q = w.queues[index], minor = handle & 0xffff;
	push(w.asked, kind);
	if (!(index in w.indexes)) return -19;
	if (kind == 37) { if (!q || w.foreign[index]) return -2; delete w.queues[index]; return 0; }
	if (kind == 36 && parent == 0xffffffff) { if (q || w.foreign[index]) return -17; w.queues[index] = {}; return 0; }
	if (!q) return -2;
	if (kind == 40 && minor == 0xffff) { w.others[index] = u32(m, 60); return 0; }
	if (kind == 40) { if (w.refuse_class) return -22; q[minor] = { ...(q[minor] || {}), rate: u32(m, 60) }; return 0; }
	if (kind == 36) { let c = q[parent & 0xffff], anew = flows(m); if (!c || (c.leaf && anew) || (!c.leaf && !anew)) return -22; c.leaf = true; return 0; }
	if (kind == 41) { if (!q[minor]) return -2; delete q[minor]; return 0; }
	return -95;
}
function yes(r) { return chr(36, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, r & 255, (r >> 8) & 255, (r >> 16) & 255, (r >> 24) & 255); }
export function create(family, type, protocol) {
	let said = 0;
	if (!protocol) return { send: m => { said = tc(m); return length(m); }, recv: () => yes(said), close: () => null };
	return { send: m => { push(w.cut, m); return length(m); }, recv: () => chr(36, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0), close: () => null };
};
export function pair() { let end = { fileno: () => 0, close: () => null, recv: () => '' }; return [ end, end ]; };
