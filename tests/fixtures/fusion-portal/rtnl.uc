import { world as w } from 'world';
const names = [ 'RTM_GETADDR', 'RTM_GETNEIGH', 'NLM_F_DUMP', 'IFA_F_TENTATIVE', 'IFA_F_DADFAILED', 'IFA_F_DEPRECATED', 'NUD_PERMANENT', 'RTM_NEWLINK', 'RTM_DELLINK',
	'RTM_NEWADDR', 'RTM_DELADDR', 'RTNLGRP_LINK', 'RTNLGRP_IPV4_IFADDR', 'RTNLGRP_IPV6_IFADDR' ];
let c = { AF_INET: 2, AF_INET6: 10, AF_BRIDGE: 7 };
for (let i, n in names) c[n] = 1 << i;
export { c as 'const' };
export function request(what, flags, args) {
	if (what == c.RTM_GETADDR) return w.addresses;
	if (args.family == c.AF_BRIDGE) return w.heard;
	return filter(w.neighbours, n => (index(n.dst, ':') < 0) == (args.family == c.AF_INET));
};
export function listener(heard) { w.link = heard; return {}; };
