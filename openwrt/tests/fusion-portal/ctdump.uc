// test helper: the conntrack entries whose original source is ADDR: how many, how many offloaded
import { create as socket } from 'socket';
let addr = ARGV[0], b = iptoarr(addr), v6 = length(b) == 16;
const le16 = n => chr(n & 255, (n >> 8) & 255), le32 = n => le16(n & 0xffff) + le16((n >> 16) & 0xffff);
const attr = (k, d) => le16(length(d) + 4) + le16(k) + d;
let body = chr(v6 ? 10 : 2, 0, 0, 0) + attr(1 | 0x8000, attr(1 | 0x8000, attr(v6 ? 3 : 1, chr(...b)))) + attr(25 | 0x8000, attr(1, le32(1)));
let s = socket(16, 3, 12), m = le32(16 + length(body)) + le16(0x0101) + le16(0x301) + le32(1) + le32(0) + body, n = 0, off = 0, end = false, bytes = 0;
s.send(m);
const u16 = (d, o) => ord(d, o) | ord(d, o + 1) << 8, u32 = (d, o) => u16(d, o) | u16(d, o + 2) << 16;
while (!end) {
	let d = s.recv(65536), o = 0;
	if (d == null) break;
	while (o + 16 <= length(d)) {
		let len = u32(d, o), t = u16(d, o + 4);
		if (t == 3) { end = true; break; }
		if (t == 2) { print('error ', u32(d, o + 16), '\n'); end = true; break; }
		n++;
		for (let a = o + 20; a + 4 <= o + len;) {
			let al = u16(d, a), at = u16(d, a + 2) & 0x3fff;
			if (at == 3) { let st = ord(d, a + 4) << 24 | ord(d, a + 5) << 16 | ord(d, a + 6) << 8 | ord(d, a + 7); if (st & 0x4000) off++; }
			a += (al + 3) & ~3;
		}
		o += (len + 3) & ~3;
	}
}
printf('%d entries, %d offloaded\n', n, off);
