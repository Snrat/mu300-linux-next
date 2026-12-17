// U30 Pro Wi-Fi relay (netifd's wwan and wwan6 on the STA, in fw4's wan zone): shared with the LAN for the internet
// only, as MU300's wifi-client shares its joined network (rootfs/overlay/opt/mu300/bin/wifi-client), the user's decision
// of 2026-12-17:
//   * the LAN (and any zone that forwards to wan) reaches the internet through it, NATed by the wan zone (masq, masq6),
//     under the user's forwardings and rules, and nothing else on that network: forwarded IPv4 to private,
//     link-local, CGNAT, multicast and other special-purpose ranges, to the network's subnet and its router, and
//     forwarded IPv6 to ULA, link-local, multicast, documentation, NAT64 and other special-purpose ranges and to the
//     network's prefixes are rejected - all forwarded IPv6, until those prefixes are known;
//   * from that network only answers come in: nothing new is forwarded from it, and the device's services are closed
//     to it, whatever the wan zone or the user's rules allow mobile data. Let in is only what the relay needs for its
//     IPv6: router and neighbour discovery (ICMPv6 133 to 137) and DHCPv6's answers;
//   * IPv6 follows it: a network that offers IPv6 (wwan6, odhcp6c; its default route at the relay's metric, 40, ahead
//     of mobile data's) carries the LAN's IPv6 too; one that shows none within GRACE seconds of the relay coming up, or
//     loses it, has the LAN's IPv6 paused while the relay carries IPv4 - odhcpd answers the LAN with router lifetime 0
//     (staged in uci's change files in /tmp, never committed; what dhcp.lan had is recorded to undo a commit by someone
//     else), so its clients use IPv4 through the relay instead of IPv6 through the SIM.
// The rules are fw4's own, as procd service data ("u30pro-relay"): ahead of the zones and the configured rules, and but
// for discovery they only deny. They are handed over when the relay's device appears (before it associates), and follow
// netifd's interface events: no polling. The same lists as wifi-client's (a test keeps them equal).
import * as fs from 'fs';
import { cursor } from 'uci';

export const SVC = 'u30pro-relay';
export const SET = 'u30pro_relay_deny', SET6 = 'u30pro_relay_deny6';
export const PRIVATE4 = ['0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24',
    '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/3'];
export const SPECIAL6 = ['::/127', '::ffff:0:0/96', '64:ff9b::/96', '64:ff9b:1::/48', '100::/64', '2001:db8::/32',
    '3fff::/20', '5f00::/16', 'fc00::/7', 'fe80::/10', 'ff00::/8'];
export const RULES = 6;
export const GRACE = 10;
export const PATHS = { paused: '/etc/mu300/u30pro-relay-lan6', grace: '/var/run/u30pro-relay.v6.grace',
    nets: '/var/run/u30pro-relay.nets' };

function sh_quote(s) { return "'" + replace('' + s, "'", "'\\''") + "'"; }

// the network an address is on, as NET/BITS
export function network(address, bits) {
    let a = iptoarr(address), n = +bits;
    if (!a || n != n || n < 0 || n > length(a) * 8) return null;
    for (let i = 0; i < length(a); i++) {
        let keep = n - i * 8;
        keep = keep < 0 ? 0 : keep > 8 ? 8 : keep;
        a[i] = a[i] & ((0xff << (8 - keep)) & 0xff);
    }
    return arrtoip(a) + '/' + n;
};

// rules(DEV, NETS): the service data, with NETS (IPv4 and IPv6) among the denied destinations
export function rules(dev, nets) {
    let v4 = [...PRIVATE4], v6 = [...SPECIAL6], known6 = false;
    for (let n in nets || []) {
        if (index(n, ':') >= 0) { push(v6, n); known6 = true; }
        else push(v4, n);
    }
    let out = { type: 'rule', src: '*', dest: '*', device: dev, direction: 'out', proto: 'all' };
    let deny6 = known6 ? { ...out, family: 'ipv6', ipset: SET6, target: 'REJECT' } : { ...out, family: 'ipv6', target: 'REJECT' };
    return { name: SVC, data: { firewall: [
        { type: 'ipset', name: SET, family: 'ipv4', match: ['dest_net'], entry: v4 },
        { type: 'ipset', name: SET6, family: 'ipv6', match: ['dest_net'], entry: v6 },
        { type: 'rule', src: '*', device: dev, direction: 'in', family: 'ipv6', proto: 'icmp',
          icmp_type: ['133', '134', '135', '136', '137'], target: 'ACCEPT' },
        { type: 'rule', src: '*', device: dev, direction: 'in', family: 'ipv6', proto: 'udp', src_port: '547',
          dest_port: '546', target: 'ACCEPT' },
        { type: 'rule', src: '*', device: dev, direction: 'in', proto: 'all', target: 'REJECT' },
        { type: 'rule', src: '*', dest: '*', device: dev, direction: 'in', proto: 'all', target: 'DROP' },
        { ...out, family: 'ipv4', ipset: SET, target: 'REJECT' },
        deny6
    ] } };
};

// the relay's device: the STA of network wwan (wifi-native's, ifname wlan1), or the one the user selected
export function device(c) {
    let dev = null, chosen = c.get('unisoc_modem', 'main', 'wifi_client_iface');
    c.foreach('wireless', 'wifi-iface', s => {
        let nets = type(s.network) == 'array' ? s.network : split(s.network || '', ' ');
        if (s.mode == 'sta' && (chosen ? s['.name'] == chosen : index(nets, 'wwan') >= 0) && !dev)
            dev = s.ifname || 'wlan1';
    });
    return dev;
};

// what netifd says of the relay: its IPv4 nets (subnet, router), its IPv6 prefixes, and whether its IPv6 is usable
export function nets_of(wwan, wwan6) {
    let v4 = [], v6 = [], default6 = false;
    if (wwan?.up) {
        for (let a in wwan['ipv4-address'] || []) push(v4, network(a.address, a.mask));
        for (let r in wwan.route || [])
            if (r.target == '0.0.0.0' && +r.mask == 0 && r.nexthop && r.nexthop != '0.0.0.0') push(v4, r.nexthop + '/32');
    }
    if (wwan6?.up) {
        for (let a in wwan6['ipv6-address'] || []) push(v6, network(a.address, a.mask));
        for (let r in wwan6.route || []) {
            if (+r.mask == 0) { default6 = true; continue; }
            let n = network(r.target, r.mask);
            if (n && !match(n, /^fe[89ab]/)) push(v6, n);
        }
    }
    v4 = uniq(filter(v4, n => n)); v6 = uniq(filter(v6, n => n));
    return { v4, v6, usable6: !!(length(v6) && default6), up4: length(v4) > 0 };
};

// register(ENV, DEV, NETS): the rules handed to fw4 and loaded; true only once fw4's live ruleset has all of them and
// every NET in its set. ENV: { bus, run(cmd) -> { code, out } }
export function register(env, dev, nets) {
    if (!match(dev || '', /^[A-Za-z0-9_.-]+$/)) return false;
    for (let n in nets) if (!match(n, /^[0-9A-Fa-f.:\/]+$/)) return false;
    env.bus.call('service', 'set', rules(dev, nets));
    env.run('fw4 -q reload');
    let live = env.run('nft list table inet fw4').out || '';
    let count = length(filter(split(live, '\n'), l => index(l, 'ubus:' + SVC) >= 0));
    if (count != RULES) return false;
    for (let n in nets)
        if (env.run(sprintf('nft get element inet fw4 %s %s', index(n, ':') >= 0 ? SET6 : SET, sh_quote('{ ' + n + ' }'))).code)
            return false;
    return true;
};

// withdraw(ENV): the rules gone (the relay forgotten), and the sets the reload leaves behind
export function withdraw(env) {
    env.bus.call('service', 'delete', { name: SVC });
    env.run('fw4 -q reload');
    env.run('nft delete set inet fw4 ' + SET);
    env.run('nft delete set inet fw4 ' + SET6);
    fs.unlink(env.paths?.nets || PATHS.nets);
};

// pause / resume: the LAN's IPv6 default route withdrawn (odhcpd as a server with router lifetime 0, staged only) and
// given back (the staged settings reverted; a commit by someone else meanwhile undone from the record)
export function pause(env) {
    let paths = env.paths || PATHS, c = env.cursor();
    if (fs.access(paths.paused)) return false;
    let ra = c.get('dhcp', 'lan', 'ra'), lifetime = c.get('dhcp', 'lan', 'ra_lifetime');
    if (!(ra in ['relay', 'server', 'hybrid'])) return false;
    // (the record first: without it a commit by someone else could not be undone - no pause then)
    let parent = replace(paths.paused, /\/[^\/]*$/, '');
    if (!fs.access(parent)) fs.mkdir(parent, 0755);
    if (!fs.writefile(paths.paused, sprintf('%J\n', { ra, ra_lifetime: lifetime }))) return false;
    if (ra == 'relay') c.set('dhcp', 'lan', 'ra', 'server');
    c.set('dhcp', 'lan', 'ra_lifetime', '0');
    c.save('dhcp');
    env.run('/etc/init.d/odhcpd reload');
    return true;
};
export function resume(env) {
    let paths = env.paths || PATHS;
    if (!fs.access(paths.paused)) return false;
    let record = json(fs.readfile(paths.paused) || '{}') || {}, c = env.cursor();
    c.revert('dhcp', 'lan', 'ra'); c.revert('dhcp', 'lan', 'ra_lifetime');
    c = env.cursor();
    let changed = false;
    for (let k in ['ra', 'ra_lifetime']) {
        if (c.get('dhcp', 'lan', k) == record[k]) continue;
        if (record[k] != null) c.set('dhcp', 'lan', k, record[k]); else c.delete('dhcp', 'lan', k);
        changed = true;
    }
    if (changed) c.commit('dhcp');
    fs.unlink(paths.paused);
    env.run('/etc/init.d/odhcpd reload');
    return true;
};

// follow(ENV[, FORCE]): what netifd has of the relay now - its nets into the rules (on a change, or FORCE: the device
// has appeared), the LAN's IPv6 through it or paused, or given back when the relay carries no IPv4
export function follow(env, force) {
    let paths = env.paths || PATHS, c = env.cursor(), dev = device(c);
    if (!dev) return { relay: false, resumed: resume(env) };
    let wwan = env.bus.call('network.interface.wwan', 'status', {}), wwan6 = env.bus.call('network.interface.wwan6', 'status', {});
    let s = nets_of(wwan, wwan6);
    let masq6 = index(env.run('nft list chain inet fw4 srcnat_wan').out || '', 'meta nfproto ipv6 masquerade') >= 0;
    let use6 = s.usable6 && masq6, nets = [...s.v4, ...(use6 ? s.v6 : [])];
    let result = { relay: true, device: dev, nets, ipv6: use6, registered: true };
    let had = fs.readfile(paths.nets);
    if (force || had == null || join(' ', nets) != trim(had)) {
        result.registered = register(env, dev, nets);
        if (result.registered) fs.writefile(paths.nets, join(' ', nets) + '\n');
    }
    if (use6 && result.registered) result.resumed = resume(env);
    else if (s.up4 && !fs.access(paths.grace)) result.paused = pause(env);
    else result.resumed = resume(env);
    return result;
};

// the real environment (the CLI, the relay page's backend)
export function environment(bus) {
    return { bus, paths: PATHS, cursor: () => cursor(),
        run: cmd => {
            // (no descriptor of a caller's lock to the children: fw4 includes can leave jobs behind)
            let p = fs.popen(cmd + ' 2>/dev/null', 'r');
            if (!p) return { code: 127, out: '' };
            let out = p.read('all');
            return { code: p.close(), out };
        } };
};
