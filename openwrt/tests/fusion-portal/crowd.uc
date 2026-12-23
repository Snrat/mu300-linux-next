// crowd.uc FIRST COUNT: COUNT devices behind wlan0 that nobody carries, in the router's tables of neighbours and of the
// bridge, each signed in as a guest
import * as rtnl from 'rtnl';
import { connect } from 'ubus';
const C = rtnl.const, first = int(ARGV[0]), count = int(ARGV[1]), AGAIN = C.NLM_F_CREATE | C.NLM_F_REPLACE;
let bus = connect(null, 60), refused = 0;
for (let i = first; i < first + count; i++) {
	let lladdr = sprintf('4e:00:00:01:%02x:%02x', i >> 8, i & 255), ip = sprintf('fd00:aaaa::%x', i);
	rtnl.request(C.RTM_NEWNEIGH, AGAIN, { family: C.AF_INET6, dev: 'br-lan', dst: ip, lladdr, state: C.NUD_PERMANENT });
	rtnl.request(C.RTM_NEWNEIGH, AGAIN, { family: C.AF_BRIDGE, dev: 'wlan0', lladdr, state: C.NUD_NOARP, flags: C.NTF_MASTER });
	if (!bus.call('fusion.portal', 'guest', { ip, form: bus.call('fusion.portal', 'client', { ip })?.form })?.ok) refused++;
}
print(count - refused, ' guests\n');
