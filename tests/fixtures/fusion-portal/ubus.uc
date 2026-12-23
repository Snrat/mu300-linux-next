import * as fs from 'fs';
import { world as w } from 'world';
const PAGE = getenv('PORTAL_PAGE');     // the sign-in page: answers from a file, questions into another
export function connect() {
	if (PAGE) return { call: (object, method, args) => {
		let f = fs.open(PAGE + '.asked', 'a'); f.write(sprintf('%J\n', { object, method, args })); f.close();
		let replies = json(fs.readfile(PAGE)), r = replies[method];
		return type(r) == 'array' ? r[min(length(r) - 1, length(filter(split(fs.readfile(PAGE + '.asked'), '\n'), l => index(l, `"method":"${method}"`) >= 0 || index(l, `"method": "${method}"`) >= 0)) - 1)] : r;
	} };
	return {
		publish: (name, methods) => { w.objects[name] = methods; return { notify: () => null }; },
		call: () => null,
		defer: (object, method, args, done) => {
			let rc = 0, r = {};
			if (object == 'session' && method == 'login') { rc = args.password == w.root_password ? 0 : 6; if (!rc) r.ubus_rpc_session = 'x'; }
			if (method == 'del_client') push(w.kicked, args.addr);
			push(w.waiting, () => done(rc, r));
			return true;
		},
		listener: (name, heard) => ({ remove: () => null }),
		subscriber: (heard, gone) => ({ subscribe: name => { if (w.hostapd) w.watched[name] = { heard, gone }; return w.hostapd; }, remove: () => { w.watched = {}; } })
	};
};
