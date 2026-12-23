// what the page's own user (nobody) is allowed to ask the bus for
import { connect } from 'ubus';
let bus = connect(), out = [];
for (let m in ['client', 'status', 'accounts', 'account_set', 'disconnect', 'save'])
	push(out, `${m}=${bus.call('fusion.portal', m, m == 'client' ? { ip: '192.168.77.143' } : {}) ? 'yes' : 'no'}`);
push(out, `uci=${bus.call('uci', 'get', { config: 'fusion_portal' }) ? 'yes' : 'no'}`);
print(join(' ', out), '\n');
