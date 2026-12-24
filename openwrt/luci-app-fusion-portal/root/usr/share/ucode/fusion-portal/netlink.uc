// Messages to the kernel for which ucode has no module: what conntrack.uc and shaper.uc have in common.
import { create as socket } from 'socket';

const AF_NETLINK = 16, SOCK_RAW = 3;

export function le16(n) { return chr(n & 255, (n >> 8) & 255); };
export function le32(n) { return le16(n & 0xffff) + le16((n >> 16) & 0xffff); };
export function attr(kind, data) {
	let len = length(data) + 4, pad = (4 - len % 4) % 4;
	return le16(len) + le16(kind) + data + substr('\0\0\0', 0, pad);
};
export function message(kind, flags, seq, body) { return le32(16 + length(body)) + le16(kind) + le16(flags) + le32(seq) + le32(0) + body; };
// { ask, close }, or null. ask sends one message, which has to want an answer (NLM_F_ACK), and says what the kernel did:
// 0, or the negative number of the error
export function talk(protocol) {
	let s = socket(AF_NETLINK, SOCK_RAW, protocol);
	if (!s) return null;
	return {
		ask: m => {
			let answer = m && s.send(m) == length(m) ? s.recv(4096) : null;
			if (answer == null || length(answer) < 20 || ord(answer, 4) != 2) return -1;
			let n = ord(answer, 16) | ord(answer, 17) << 8 | ord(answer, 18) << 16 | ord(answer, 19) << 24;
			return n > 0x7fffffff ? n - 0x100000000 : n;
		},
		close: () => s.close()
	};
};
