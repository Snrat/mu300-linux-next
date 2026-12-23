import { world as w } from 'world';
export const SOCK_STREAM = 1, MSG_DONTWAIT = 64;
// netfilter's netlink socket: takes down what is cut and says yes
export function create() {
	return { send: m => { push(w.cut, m); return length(m); }, recv: () => chr(36, 0, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0), close: () => null };
};
export function pair() { let end = { fileno: () => 0, close: () => null, recv: () => '' }; return [ end, end ]; };
