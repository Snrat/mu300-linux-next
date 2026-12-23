import { world as w } from 'world';
export const ULOOP_READ = 1;
export function init() {};
export function end() {};
export function signal() {};
export function handle(target) { return { delete: () => null, fileno: () => 0 }; };
export function timer(ms, run) {
	// uloop takes the milliseconds as a signed 32-bit number: more than that and the timer never comes
	let t = { run, at: ms > 2147483647 ? null : w.mono + ms / 1000.0, ms };
	push(w.timers, t); w.timers = filter(w.timers, x => !x.gone);
	return { cancel: () => { t.gone = true; }, remaining: () => t.at == null ? -1 : (t.at - w.mono) * 1000 };
};
export function process(command, args, env, done) {
	if (match(args[1], /nft monitor/)) return { pid: () => 1, delete: () => null };
	let rc = system([ command, ...args ]);
	push(w.waiting, () => done(rc));
	return { pid: () => 1, delete: () => null };
};
// the daemon is ready: the test plays its case
export function run() { w.turn(); loadfile(getenv('PORTAL_CASES'))(); };
