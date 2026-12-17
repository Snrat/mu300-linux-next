// mu300.relay-share and wifi-native's use of it, with real uci on a scratch configuration (staged changes in its own
// save directory) and a mock ubus and command runner standing for netifd, procd, fw4, nft and odhcpd.
import * as fs from 'fs';
import { cursor } from 'uci';
import * as share from 'mu300.relay-share';
import * as native from 'mu300.wifi-native';
const dir = ARGV[0];
let passed = 0;
function check(ok, message) { if (!ok) die('FAIL: ' + message + '\n'); passed++; }
function eq(a, b, message) { check(sprintf('%J', a) == sprintf('%J', b), message + ': ' + sprintf('%J', a) + ' != ' + sprintf('%J', b)); }
function fails(fn, message) { try { fn(); } catch (e) { passed++; return '' + e; } die('FAIL: expected a refusal: ' + message + '\n'); }
for (let d in ['config', 'save', 'committed']) fs.mkdir(dir + '/' + d);
fs.writefile(dir + '/config/wireless', "config wifi-device 'radio0'\n\toption type 'mac80211'\nconfig wifi-iface 'ap0'\n\toption mode 'ap'\n\toption device 'radio0'\n\toption network 'lan'\n\toption ssid 'AP'\nconfig wifi-iface 'wwan'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'wwan'\n\toption ifname 'wlan1'\n\toption ssid 'Hotel'\n\toption disabled '1'\n");
fs.writefile(dir + '/config/network', "config interface 'wan'\n\toption proto 'mu300cell'\n\toption metric '100'\nconfig interface 'wwan'\n\toption proto 'dhcp'\n\toption metric '40'\n");
fs.writefile(dir + '/config/firewall', "config zone 'wan'\n\toption name 'wan'\n\tlist network 'wan'\n\tlist network 'wwan'\n\toption masq6 '1'\n");
fs.writefile(dir + '/config/dhcp', "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n");
fs.writefile(dir + '/config/unisoc_modem', "config modem 'main'\n");
let cur = () => cursor(dir + '/config', dir + '/save');
let committed = () => cursor(dir + '/config', dir + '/committed');

// netifd, procd, fw4, nft, odhcpd
let state = { wwan: {}, wwan6: {}, masq6: true, refuse: false, data: null };
let calls = [], cmds = [];
let bus = { call: function(object, method, args) {
    push(calls, object + ' ' + method);
    if (object == 'network.interface.wwan') return state.wwan;
    if (object == 'network.interface.wwan6') return state.wwan6;
    if (object == 'service' && method == 'set') state.data = args;
    if (object == 'service' && method == 'delete') state.data = null;
    if (object == 'network.wireless') return { radio0: { interfaces: [{ section: 'wwan', ifname: 'wlan1' }] } };
    return {};
} };
function live_entries() {
    let out = [];
    if (state.data) for (let e in state.data.data.firewall) if (e.type == 'ipset') push(out, ...e.entry);
    return out;
}
let env = { bus, cursor: cur, paths: { paused: dir + '/mu300/lan6', grace: dir + '/grace', nets: dir + '/nets' },
    run: function(cmd) {
        push(cmds, cmd);
        if (cmd == 'fw4 -q reload') return { code: state.refuse ? 1 : 0, out: '' };
        if (cmd == 'nft list table inet fw4') {
            let lines = [];
            if (state.data && !state.refuse)
                for (let e in state.data.data.firewall) if (e.type == 'rule') push(lines, '\t\tcomment "!fw4: ubus:u30pro-relay[*] rule"');
            return { code: 0, out: join('\n', lines) };
        }
        if (index(cmd, 'nft get element inet fw4 ') == 0) {
            let net = match(cmd, /\{ ([^ ]+) \}/)[1];
            return { code: !state.refuse && index(live_entries(), net) >= 0 ? 0 : 1, out: '' };
        }
        if (cmd == 'nft list chain inet fw4 srcnat_wan')
            return { code: 0, out: 'meta nfproto ipv4 masquerade\n' + (state.masq6 ? 'meta nfproto ipv6 masquerade\n' : '') };
        return { code: 0, out: '' };
    } };
let rules_of = () => filter(state.data.data.firewall, e => e.type == 'rule');
let staged = () => length(cur().changes('dhcp') || []);
let up4 = { up: true, l3_device: 'wlan1', 'ipv4-address': [{ address: '198.51.100.61', mask: 24 }],
    route: [{ target: '0.0.0.0', mask: 0, nexthop: '198.51.100.1' }] };
let up6 = { up: true, l3_device: 'wlan1', 'ipv6-address': [{ address: '2a0e:5::61', mask: 64 }],
    route: [{ target: '::', mask: 0, nexthop: 'fe80::1' }, { target: '2a0e:5::', mask: 64, nexthop: '::' }] };

// ---- the rules
let r = share.rules('wlan1', []);
eq(map(r.data.firewall, e => e.type), ['ipset', 'ipset', 'rule', 'rule', 'rule', 'rule', 'rule', 'rule'], 'two sets, six rules');
eq(r.data.firewall[0].entry, share.PRIVATE4, 'the IPv4 special-purpose ranges');
eq(r.data.firewall[1].entry, share.SPECIAL6, 'the IPv6 special-purpose ranges');
eq(r.data.firewall[2], { type: 'rule', src: '*', device: 'wlan1', direction: 'in', family: 'ipv6', proto: 'icmp',
    icmp_type: ['133', '134', '135', '136', '137'], target: 'ACCEPT' }, 'discovery in');
eq(r.data.firewall[3], { type: 'rule', src: '*', device: 'wlan1', direction: 'in', family: 'ipv6', proto: 'udp',
    src_port: '547', dest_port: '546', target: 'ACCEPT' }, 'DHCPv6 answers in');
eq(r.data.firewall[4], { type: 'rule', src: '*', device: 'wlan1', direction: 'in', proto: 'all', target: 'REJECT' }, 'input rejected');
eq(r.data.firewall[5], { type: 'rule', src: '*', dest: '*', device: 'wlan1', direction: 'in', proto: 'all', target: 'DROP' },
    'nothing forwarded from it');
eq(r.data.firewall[6], { type: 'rule', src: '*', dest: '*', device: 'wlan1', direction: 'out', proto: 'all', family: 'ipv4',
    ipset: share.SET, target: 'REJECT' }, 'IPv4 out: the deny set');
eq(r.data.firewall[7], { type: 'rule', src: '*', dest: '*', device: 'wlan1', direction: 'out', proto: 'all', family: 'ipv6',
    target: 'REJECT' }, 'IPv6 out: none while its prefixes are unknown');
r = share.rules('wlan1', ['198.51.100.0/24', '2a0e:5::/64']);
eq(r.data.firewall[0].entry, [...share.PRIVATE4, '198.51.100.0/24'], 'the subnet denied');
eq(r.data.firewall[1].entry, [...share.SPECIAL6, '2a0e:5::/64'], 'the prefix denied');
eq(r.data.firewall[7].ipset, share.SET6, 'IPv6 out: the deny set once its prefixes are known');
eq([share.network('198.51.100.61', 24), share.network('10.1.2.3', 8), share.network('2a0e:5::61', 64),
    share.network('2a0e:5:1:2::9', 48), share.network('bad', 24)],
   ['198.51.100.0/24', '10.0.0.0/8', '2a0e:5::/64', '2a0e:5:1::/48', null], 'networks of addresses');
eq(share.nets_of(up4, up6), { v4: ['198.51.100.0/24', '198.51.100.1/32'], v6: ['2a0e:5::/64'], usable6: true, up4: true },
   'what netifd has of the relay');
eq(share.nets_of({}, {}), { v4: [], v6: [], usable6: false, up4: false }, 'nothing while it is down');
eq(share.device(cur()), 'wlan1', 'the relay\'s device');

// ---- its device appears (before it associates): the rules first; nothing else changes
let f = share.follow(env, true);
check(f.registered && length(rules_of()) == 6, 'the base rules at the device\'s appearance');
eq(rules_of()[5].target, 'REJECT', 'no forwarded IPv6 yet');
eq(staged(), 0, 'nothing staged');
// up with IPv4, within its time for IPv6: its subnet and router denied, no pause yet
fs.writefile(env.paths.grace, '');
state.wwan = up4;
f = share.follow(env);
eq(state.data.data.firewall[0].entry, [...share.PRIVATE4, '198.51.100.0/24', '198.51.100.1/32'], 'the subnet and router denied');
eq(staged(), 0, 'no pause within the time for IPv6');
// the same again: no reload
let done = length(cmds);
share.follow(env);
check(index(slice(cmds, done), 'fw4 -q reload') < 0, 'no reload without a change');
// its time is over without IPv6: the LAN's IPv6 paused - staged, never committed
fs.unlink(env.paths.grace);
done = length(cmds);
f = share.follow(env);
check(f.paused, 'paused');
eq(cur().get('dhcp', 'lan', 'ra'), 'server', 'odhcpd as a server');
eq(cur().get('dhcp', 'lan', 'ra_lifetime'), '0', 'router lifetime 0');
eq(committed().get('dhcp', 'lan', 'ra'), 'relay', 'nothing committed');
eq(committed().get('dhcp', 'lan', 'ra_lifetime'), null, 'nothing committed (lifetime)');
check(index(slice(cmds, done), '/etc/init.d/odhcpd reload') >= 0, 'odhcpd reloaded');
eq(json(fs.readfile(env.paths.paused)), { ra: 'relay', ra_lifetime: null }, 'what dhcp.lan had, recorded');
// it gains IPv6: the prefix denied, and the LAN's IPv6 through it
state.wwan6 = up6;
f = share.follow(env);
check(f.ipv6 && f.resumed, 'given back, through the relay');
eq(state.data.data.firewall[1].entry, [...share.SPECIAL6, '2a0e:5::/64'], 'the prefix denied');
eq(rules_of()[5].ipset, share.SET6, 'IPv6 out through the deny set');
eq([cur().get('dhcp', 'lan', 'ra'), cur().get('dhcp', 'lan', 'ra_lifetime')], ['relay', null], 'dhcp as it was');
check(!fs.access(env.paths.paused), 'no record left');
// no IPv6 NAT in the wan zone: not used
state.masq6 = false;
f = share.follow(env);
check(!f.ipv6 && f.paused, 'without masq6: paused');
eq(state.data.data.firewall[1].entry, share.SPECIAL6, 'its prefix out of the rules');
state.masq6 = true;
// someone commits dhcp meanwhile (LuCI from its own session, say) with the pause in it: the resume puts back what
// dhcp.lan had
let c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_lifetime', '0'); c.commit('dhcp');
eq(committed().get('dhcp', 'lan', 'ra'), 'server', 'the pause committed by someone else');
state.wwan = {}; state.wwan6 = {};
f = share.follow(env);
check(f.resumed, 'the relay down: given back');
eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime')], ['relay', null],
   'the commit undone');
eq(state.data.data.firewall[0].entry, share.PRIVATE4, 'its subnet out of the rules once it is down');
// fw4 refuses: not registered, retried at the next event
state.refuse = true; state.wwan = up4;
f = share.follow(env);
check(!f.registered, 'fw4 refused');
eq(trim(fs.readfile(env.paths.nets) || ''), '', 'not recorded as loaded');
state.refuse = false;
check(share.follow(env).registered, 'loaded at the next event');
state.wwan = {};
share.follow(env);
// a LAN without RA from the device: nothing to withdraw
c = cur(); c.set('dhcp', 'lan', 'ra', 'disabled'); c.commit('dhcp');
state.wwan = up4;
f = share.follow(env);
check(!f.paused && !fs.access(env.paths.paused), 'no RA to the LAN: no pause');
state.wwan = {};
c = cur(); c.set('dhcp', 'lan', 'ra', 'relay'); c.commit('dhcp');
share.follow(env);

// ---- the relay page's backend: wwan6 next to wwan, the rules before netifd's reload, no relay without them
calls = []; state.data = null;
let reply = native.dispatch(cur(), bus, 'connect', ['Hotel', 'hotel-key', 'psk2'], env);
check(reply.pending, 'connect accepted');
c = cur();
eq([c.get('network', 'wwan6'), c.get('network', 'wwan6', 'proto'), c.get('network', 'wwan6', 'device'),
    c.get('network', 'wwan6', 'reqprefix'), c.get('network', 'wwan6', 'sourcefilter'), c.get('network', 'wwan6', 'metric')],
   ['interface', 'dhcpv6', '@wwan', 'no', '0', '40'], 'wwan6 for the relay\'s IPv6, at its metric, for every source');
check(index(c.get('firewall', 'wan', 'network'), 'wwan6') >= 0, 'wwan6 in the wan zone');
check(index(calls, 'service set') >= 0 && index(calls, 'service set') < index(calls, 'network reload'),
      'the rules loaded before netifd brings the relay up');
// fw4 would not take them: no reload, the reason given
state.refuse = true; calls = [];
let why = fails(() => native.dispatch(cur(), bus, 'up', [], env), 'up without the rules');
check(index(why, 'firewall would not take the relay rules') >= 0, 'the reason: ' + why);
check(index(calls, 'network reload') < 0, 'no reload without the rules');
state.refuse = false;
// a wwan6 the user made stays theirs
c = cur(); c.set('network', 'wwan6', 'metric', '7'); c.commit('network');
native.dispatch(cur(), bus, 'up', [], env);
eq(cur().get('network', 'wwan6', 'metric'), '7', 'the user\'s wwan6 kept');
// forget: the rules withdrawn
calls = [];
native.dispatch(cur(), bus, 'forget', [], env);
check(state.data == null && index(calls, 'service delete') < index(calls, 'network reload'), 'withdrawn on forget');
printf('U30 Pro relay sharing: %d assertions passed; mock ubus and fw4, real uci\n', passed);
