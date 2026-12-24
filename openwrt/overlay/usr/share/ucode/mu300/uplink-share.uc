// mu300.uplink-share: a Wi-Fi uplink shared with the LAN for the internet only, and the LAN's IPv6 with it. One module
// for both models: MU300's wifi-client on OpenWrt (rootfs/overlay/opt/mu300/bin/wifi-client joins the network; its
// profile WIFI_CLIENT is below) and the U30 Pro's relay (netifd's STA; its profile is in mu300.relay-share). The users'
// decisions of 2026-12-17, as the third review settled them:
//   * the LAN (and any zone that forwards to wan) reaches the internet through the uplink, NATed by fw4's wan zone
//     (masq, masq6), under the user's forwardings and rules, and nothing else on that network: forwarded IPv4 to private,
//     link-local, CGNAT, multicast and other special-purpose ranges, to the network's subnet and its router, and
//     forwarded IPv6 to ULA, link-local, multicast, documentation, NAT64 and other special-purpose ranges and to what the
//     network advertises (the prefixes of its addresses and the routes it gives the device: its RA's prefixes, and the
//     routes of RIOs where the kernel takes them) are rejected - and all forwarded IPv6 while the LAN's IPv6 does not go
//     through it. Other subnets of the same site that it does not advertise are public addresses like the internet's:
//     over IPv6 they are not denied (no guessed /56 or /48).
//   * from that network only answers come in: input rejected and nothing forwarded from it, whatever the wan zone or the
//     user's rules allow mobile data. Let in is what the uplink's IPv6 needs: router and neighbour discovery, MLD from
//     link-local addresses (fw4's own Allow-MLD comes after these rules, and MLD is not tracked), and for the relay
//     DHCPv6's answers.
//   * IPv6 follows IPv4: while the uplink holds the IPv4 default route (the one a lookup for a public address reaches,
//     the kernel's choice with the user's metrics; none sent), its IPv6, when it offers some and fw4 NATs IPv6 on wan,
//     carries the LAN's IPv6 too; when it shows none within GRACE of its IPv4 (or of the link, for the station), the
//     LAN's IPv6 is paused: odhcpd answers the LAN as a server with router lifetime 0 (staged in uci's change files in
//     /tmp, which odhcpd reads and a reboot forgets, never committed; what dhcp.lan had is in RECORD), so its clients use
//     IPv4 through the uplink rather than IPv6 through the SIM. While mobile data holds the IPv4 default (the user prefers
//     it: a lower wan metric, a restored backup's wan without one, the Pro's "prefer cellular"), the LAN's IPv6 stays on
//     the SIM, not paused, and the uplink's own IPv6 default route stays behind the bearer's.
//   * relayed (dhcp.lan's ra relay, the default; hybrid resolves to it), the LAN's IPv6 addresses are the carrier's
//     prefix: without one (mobile data off, IPv4-only, its bearer lost) the LAN has no IPv6 to send through the uplink
//     either - paused once the prefix has had GRACE to come back (a redial), as its clients' default route would lead
//     nowhere - and status says so. In the user's server/NAT6 mode the LAN's own prefixes (a ULA too) are its IPv6.
// Events, no polling: rtnetlink's address and route events (the uplink's device, every IPv4 default route, the LAN's
// IPv6 prefix), a burst coalesced into one decision; deadlines are uloop timers, cancelled and set anew. The daemon
// (watch) runs as a procd instance while the uplink is there; it takes the profile's lock without waiting and tries
// again shortly, so whoever waits for the lock (a lease for wifi-client) never loses to it.
// What no such event tells is compared every CHECK while the uplink is there, without a command (watch's check): uci's
// files (a uci commit from a shell sends nothing, and fw4 loads what LuCI committed only afterwards), and where the
// IPv4 lookup leads (a rule or another table can move it); a decision that could not be carried out is tried again then.
// Until 2026-12-25 ndp-learn happened to do this: it rewrote the LAN's prefix route, an event, every 10 s.
import * as fs from 'fs';

export const PRIVATE4 = ['0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24',
    '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/3'];
export const SPECIAL6 = ['::/127', '::ffff:0:0/96', '64:ff9b::/96', '64:ff9b:1::/48', '100::/64', '2001:db8::/32',
    '3fff::/20', '5f00::/16', 'fc00::/7', 'fe80::/10', 'ff00::/8'];
// which uplink has the IPv4 internet: the default route the kernel would take to this address (a lookup only)
export const PUBLIC4 = '1.0.0.1';
// the LAN's IPv6 paused: what dhcp.lan had and what the pause staged, and uci's changes of the two as it left them
// (theirs), one JSON line (ndp-learn and mu300cell-v6 read only whether it exists; the LAN's mode meanwhile is
// lan_mode's); kept across a reboot, to undo a pause it left behind
export const RECORD = '/etc/mu300/lan6-pause';
// the pause's mark, an option of dhcp.lan staged with it: only a commit of uci's change files (uci commit, or a cursor
// with a save directory of its own) takes it into /etc/config, and the pause with it - LuCI's sessions and a hand edit
// never see it. How resume tells a committed pause from the user's own choice of the same values.
export const MARK = 'mu300_lan6_pause';
// milliseconds: the time an uplink has to show IPv6; a burst of kernel events; the lock busy
export const GRACE = 10000, SETTLE = 250, RETRY = 500;
// milliseconds: how soon what no event tells counts (above)
export const CHECK = 15000;
// the uplink's IPv6 default route behind mobile data's: above the bearer's RA route (1024) and mu300cell-v6's (4096)
export const BEHIND6 = 8192;
// the widest route taken for the joined network's own (its RIOs name its sites, however large: a home's /56, a campus's
// /48, an organisation's /32 or wider): a route wider than a /16 - an RIO for ::/0 or 2000::/3, a registry's /12 -
// names the internet, not that network: the station takes no such RIO, and none is denied
export const SITE6 = 16;
const MAIN = 254, UNICAST = 1, TENTATIVE = 0x40, DADFAILED = 0x08;
const NEWADDR = 20, DELADDR = 21, INET = 2, INET6 = 10;
// uci's configuration: the module's own commits load their package by its path in it (committed)
export const CONFDIR = '/etc/config';
// Whole-subject match: from libucode 2026.07.09 a pattern without the s flag is multi-line (^ and $ at line breaks)
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }

// MU300's wifi-client: wlan0 joins fw4's wan zone as a device (recorded, so that an entry the user made stays theirs);
// its IPv4 networks are the lease's (the shell writes them once fw4 has them); the station takes the network's RA itself
export const WIFI_CLIENT = {
    name: 'wifi-client', svc: 'wifi-client', set: 'mu300_wifi_client_deny', set6: 'mu300_wifi_client_deny6',
    lock: '/run/mu300-wifi-client.lock', state: '/run/mu300-wifi-client.share',
    zone: '/etc/mu300/wifi-client-wan-zone', lease: '/run/mu300-wifi-client.dhcp.nets',
    station: '/run/mu300-wifi-client.v6.sysctl', conf: '/etc/mu300/wifi-client.conf',
    procd: { service: 'mu300-wifi-client', instance: 'uplink',
             command: dev => ['/usr/libexec/mu300-uplink-share', 'watch', 'wifi-client', dev] }
};

// ------------------------------------------------------------------------------------------------- addresses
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
// "ADDR/BITS" or "ADDR" (a host) as its network
function prefix(s) {
    if (type(s) != 'string') return null;
    let p = split(s, '/'), a = iptoarr(p[0]);
    return a ? network(p[0], length(p) > 1 ? p[1] : length(a) * 8) : null;
}
function v6(n) { return index(n, ':') >= 0; }
function is_default(r) { return !r.dst || match(r.dst, /\/0$/); }

// ----------------------------------------------------------------------------------------------------- rules
// rules(P, DEV, NETS, SHARE6): the service data - NETS (IPv4 and IPv6) among the denied destinations; forwarded IPv6
// out through DEV only to what is not denied while SHARE6 (the LAN's IPv6 goes through it), none otherwise
export function rules(p, dev, nets, share6) {
    let v4 = [...PRIVATE4], v6s = [...SPECIAL6];
    for (let n in nets || []) push(v6(n) ? v6s : v4, n);
    let out = { type: 'rule', src: '*', dest: '*', device: dev, direction: 'out', proto: 'all' };
    let fw = [
        { type: 'ipset', name: p.set, family: 'ipv4', match: ['dest_net'], entry: v4 },
        { type: 'ipset', name: p.set6, family: 'ipv6', match: ['dest_net'], entry: v6s },
        // what the uplink needs for its IPv6 there: router and neighbour discovery, and MLD (fw4's Allow-MLD)
        { type: 'rule', src: '*', device: dev, direction: 'in', family: 'ipv6', proto: 'icmp',
          icmp_type: ['133', '134', '135', '136', '137'], target: 'ACCEPT' },
        { type: 'rule', src: '*', device: dev, direction: 'in', family: 'ipv6', proto: 'icmp', src_ip: 'fe80::/10',
          icmp_type: ['130', '131', '132', '143'], target: 'ACCEPT' }
    ];
    if (p.dhcpv6)
        push(fw, { type: 'rule', src: '*', device: dev, direction: 'in', family: 'ipv6', proto: 'udp', src_port: '547',
                   dest_port: '546', target: 'ACCEPT' });
    // nothing new from that network, to the device or through it (fw4 lets answers in before any rule)
    push(fw, { type: 'rule', src: '*', device: dev, direction: 'in', proto: 'all', target: 'REJECT' },
             { type: 'rule', src: '*', dest: '*', device: dev, direction: 'in', proto: 'all', target: 'DROP' },
             { ...out, family: 'ipv4', ipset: p.set, target: 'REJECT' },
             share6 ? { ...out, family: 'ipv6', ipset: p.set6, target: 'REJECT' } : { ...out, family: 'ipv6', target: 'REJECT' });
    return { name: p.svc, data: { firewall: fw } };
};
// the number of rules fw4 shows for a profile (its comments name the service)
export function count(p) { return p.dhcpv6 ? 7 : 6; };

function live(env) { return env.run('nft list table inet fw4'); }
export function loaded(env, p) {
    let t = live(env);
    return t.code ? 0 : length(filter(split(t.out || '', '\n'), l => index(l, 'ubus:' + p.svc) >= 0));
};
// whether DEV is in fw4's live wan zone: its input jump names it
function in_wan(env, dev) {
    for (let l in split(env.run('nft list chain inet fw4 input').out || '', '\n'))
        if (index(l, 'jump input_wan') >= 0 && index(l, '"' + dev + '"') >= 0) return true;
    return false;
}
function masq6(env) { return index(env.run('nft list chain inet fw4 srcnat_wan').out || '', 'meta nfproto ipv6 masquerade') >= 0; }

function wan_zone(c) {
    let z = null;
    c.foreach('firewall', 'zone', s => { if (s.name == 'wan' && !z) z = s['.name']; });
    return z;
}
function list(v) { return type(v) == 'array' ? v : v ? split(v, /[ \t]+/) : []; }
// the device among the wan zone's (a profile with a zone record): no wan zone, no NAT and no forwarding to share it with.
// Committed alone (env.cursor('firewall'): what anyone has staged in the firewall stays staged), and recorded first, on
// the flash: an entry without its record would be taken for the user's and never removed.
function zone_add(env, p, dev) {
    let c = env.cursor('firewall'), z = c && wan_zone(c);
    if (!z) return false;
    if (index(list(c.get('firewall', z, 'device')), dev) >= 0) return true;
    if (!env.write(p.zone, '', true)) return false;
    // loaded anew after the sync: its commit writes what it loaded, and no other commit should come in between
    c = env.cursor('firewall');
    let devices = list(c?.get('firewall', z, 'device'));
    if (c && index(devices, dev) < 0) {
        c.set('firewall', z, 'device', [...devices, dev]);
        if (c.commit('firewall')) return true;
    }
    env.unlink(p.zone);
    return false;
}
// the entry zone_add made taken out again, committed alone; true when the configuration changed. The record goes only
// with the entry: one that stayed is taken out at the next withdraw.
function zone_del(env, p, dev) {
    if (!env.exists(p.zone)) return false;
    let c = env.cursor('firewall'), z = c && wan_zone(c);
    if (z) {
        let devices = list(c.get('firewall', z, 'device'));
        if (index(devices, dev) >= 0) {
            let rest = filter(devices, d => d != dev);
            if (length(rest)) c.set('firewall', z, 'device', rest); else c.delete('firewall', z, 'device');
            if (!c.commit('firewall')) return false;
        }
    }
    env.unlink(p.zone);
    return true;
}

// register(ENV, P, DEV, NETS, SHARE6[, START]): the rules handed to fw4 and loaded; true only once fw4's live ruleset
// has every rule, DEV in the wan zone (a zone profile) and every NET in its set. A firewall that is not loaded is started
// only with START (a join: the boot's comes before the firewall's own start); one the user stopped stays stopped.
export function register(env, p, dev, nets, share6, start) {
    if (!whole(dev || '', /^[A-Za-z0-9_.-]+$/)) return false;
    for (let n in nets) if (!whole(n, /^[0-9A-Fa-f.:\/]+$/)) return false;
    if (p.zone && !zone_add(env, p, dev)) return false;
    env.bus.call('service', 'set', rules(p, dev, nets, share6));
    if (env.exec('fw4 -q reload') != 0 && start && env.exec('/etc/init.d/firewall enabled') == 0)
        env.exec('/etc/init.d/firewall start');
    if (loaded(env, p) != count(p) || (p.zone && !in_wan(env, dev))) return false;
    for (let n in nets)
        if (env.run(sprintf("nft get element inet fw4 %s '{ %s }'", v6(n) ? p.set6 : p.set, n)).code) return false;
    return true;
};

// withdraw(ENV, P, DEV): the rules gone and the device out of the wan zone again (if it was put there) - one reload for
// both - and the sets the reload leaves behind, empty; false while fw4 still has the rules
export function withdraw(env, p, dev) {
    env.unlink(p.state);
    env.bus.call('service', 'delete', { name: p.svc });
    let zone = p.zone ? zone_del(env, p, dev) : false;
    if (loaded(env, p) > 0 || (zone && live(env).code == 0)) {
        env.exec('fw4 -q reload');
        if (loaded(env, p) > 0) return false;
    }
    env.run('nft delete set inet fw4 ' + p.set);
    env.run('nft delete set inet fw4 ' + p.set6);
    return true;
};

// what was registered last (by the daemon or by a lease): { dev, nets, share6, nets6 }
export function registered(env, p) {
    try { return json(env.read(p.state) || 'null'); } catch (e) { return null; }
};
function remember(env, p, dev, nets, share6, nets6) {
    env.write(p.state, sprintf('%J\n', { dev, nets, share6: !!share6, nets6: nets6 || [] }));
}
// register a lease's IPv4 networks (wifi-client's shell, before the address goes on): with the IPv6 the daemon found
export function register_lease(env, p, dev, nets4, start) {
    let was = registered(env, p) || {}, nets6 = was.dev == dev ? was.nets6 || [] : [], share6 = was.dev == dev && was.share6;
    let nets = [...nets4, ...nets6];
    if (!register(env, p, dev, nets, share6, start)) return false;
    remember(env, p, dev, nets, share6, nets6);
    return true;
};

// --------------------------------------------------------------------------------------------- what the kernel has
// observe(K, DEV): from rtnetlink's addresses and routes (K: { addrs, routes }), what DEV has: its IPv4 networks and
// routers, the IPv6 prefixes it was given (each global address's network - an RA prefix without the on-link flag gives
// no route - and every main-table unicast route but the default, link-local and one wider than SITE6, the internet's),
// whether it has IPv4, and whether its IPv6 is usable (an address that passed DAD and a default route for any source).
// A default route only from the uplink's own prefix (netifd's source routing: a DHCPv6 companion's sourcefilter) does
// not count (sourced6): the LAN's IPv6 leaves from the carrier's addresses, which it never matches
export function observe(k, dev) {
    let s = { nets4: [], routers4: [], nets6: [], up4: false, addr6: false, default6: null, sourced6: false,
              usable6: false };
    for (let a in k.addrs || []) {
        if (a.dev != dev || (a.scope ?? 0) != 0) continue;
        let n = prefix(a.address);
        if (!n) continue;
        if (a.family == INET) { s.up4 = true; push(s.nets4, n); continue; }
        push(s.nets6, n);
        if (!((a.flags ?? 0) & (TENTATIVE | DADFAILED))) s.addr6 = true;
    }
    for (let r in k.routes || []) {
        if (r.oif != dev || (r.table ?? MAIN) != MAIN || (r.type ?? UNICAST) != UNICAST) continue;
        if (r.family == INET) {
            if (is_default(r) && r.gateway) push(s.routers4, r.gateway + '/32');
            continue;
        }
        if (is_default(r)) {
            if (r.src && !match(r.src, /\/0$/)) s.sourced6 = true;
            else if (s.default6 == null) s.default6 = r.priority ?? 0;
            continue;
        }
        let n = prefix(r.dst);
        if (n && !match(n, /^fe[89ab]/) && +split(n, '/')[1] >= SITE6) push(s.nets6, n);
    }
    s.nets4 = uniq(s.nets4); s.routers4 = uniq(s.routers4); s.nets6 = uniq(s.nets6);
    s.usable6 = s.addr6 && s.default6 != null;
    return s;
};

// decide(S): from what the uplink has (observe), whether it holds the IPv4 default (wins4), fw4's IPv6 NAT (masq6), its
// time for IPv6 (grace) and whether the LAN has a global IPv6 prefix (lan6: the carrier's, relayed - gone with mobile
// data's bearer, and with it every way back to the clients' addresses): the networks to deny, whether the LAN's IPv6
// goes through it (share6), the LAN's IPv6 paused (also when it has no prefix: its clients' default route would lead
// nowhere) or given back, and whether its own IPv6 default route goes ahead of mobile data's
export function decide(s) {
    let share6 = !!(s.wins4 && s.usable6 && s.masq6 && length(s.nets6) && s.lan6);
    return { nets: [...(s.lease4 ?? [...s.nets4, ...s.routers4]), ...s.nets6], share6,
             lan: s.wins4 && !share6 && !s.grace ? 'pause' : 'resume', ahead: !!s.wins4 };
};

// ------------------------------------------------------------------------------------ the LAN's IPv6: pause, resume
// the record, if it is one (an empty or cut file, from a power loss, is not)
export function record(env) {
    let r = null;
    try { r = json(env.read(RECORD) || ''); } catch (e) { r = null; }
    return type(r) == 'object' && r.ra in ['relay', 'server', 'hybrid'] ? r : null;
};
// dhcp.lan's own ra and ra_lifetime under the pause R (a record), from C (committed): what resume commits back. Someone
// committed the pause - its MARK is in /etc/config (a record from before the mark: taken so): the lifetime it staged,
// wherever it is still committed, stands for the record's (a commit of the change files that took it along with
// another ra - the user's, which stays - would leave it in the flash, and it takes effect whenever odhcpd serves the
// LAN); its ra only while the committed pair is still exactly the staged one (a server with a lifetime of the user's
// own is their choice). Any other committed value is someone's choice, and without the mark committed whatever is
// committed is the user's - the pause's own values too (LuCI's sessions and a hand edit never see the staging). (The
// record's value can be one someone had staged under the pause: such a commit took it along.)
function own_of(c, r) {
    let marked = r.mark == MARK ? c.get('dhcp', 'lan', MARK) != null : true, pair = true, o = {};
    for (let k in ['ra', 'ra_lifetime'])
        if (r['staged_' + k] != null && c.get('dhcp', 'lan', k) != r['staged_' + k]) pair = false;
    for (let k in ['ra', 'ra_lifetime']) {
        let staged = r['staged_' + k], now = c.get('dhcp', 'lan', k);
        o[k] = marked && staged != null && now == staged && (k != 'ra' || pair) ? r[k] : now;
    }
    return o;
}
// the changes of dhcp.lan's ra and ra_lifetime in uci's change files (C: the shared view), in their order: each one's
// value, null for a delete ({ ra: [...], ra_lifetime: [...] }; a rename or a list is no value of either)
function lan_changes(c) {
    let l = { ra: [], ra_lifetime: [] };
    for (let x in c.changes('dhcp')?.dhcp ?? [])
        if (x[1] == 'lan' && x[2] in ['ra', 'ra_lifetime'] && x[0] in ['set', 'remove'])
            push(l[x[2]], x[0] == 'set' ? x[3] : null);
    return l;
}
// whether the changes L begin with S (an array)
function begins(l, s) { return type(s) == 'array' && sprintf('%J', slice(l, 0, length(s))) == sprintf('%J', s); }
// theirs(C, R): what someone else staged for dhcp.lan's ra and ra_lifetime in uci's change files (C: the shared view) -
// before the pause or during it, under what it staged or over it: for each key their last change of it, { KEY: VALUE }
// (null: deleted); no entry for a key nobody else staged. The record R has each key's changes as the pause left them
// (R.changes: those there before it, its own last) and their last change among them (R.theirs). A change after those
// is someone else's, whatever its value - a set to the pause's own server or 0 too. Where the change files no longer
// begin with them, the pause's were taken (uci only appends a change, and a revert, a commit or a reboot takes every
// change of a key): every change of the key there is someone else's. A record without them (from before them, one
// whose changes were not as foreseen) takes a set to the pause's own value for the pause's, as a commit of one is.
function theirs(c, r) {
    let l = lan_changes(c), t = {};
    for (let k in ['ra', 'ra_lifetime']) {
        let seen = r?.changes?.[k], kept = begins(l[k], seen);
        if (type(seen) != 'array')
            for (let v in l[k]) { if (v != (k == 'ra' ? 'server' : '0')) t[k] = v; }
        else if (length(l[k]) > (kept ? length(seen) : 0)) t[k] = l[k][-1];
        else if (kept && type(r.theirs) == 'object' && exists(r.theirs, k)) t[k] = r.theirs[k];
    }
    return t;
}
// own(ENV, R): dhcp.lan's own { ra, ra_lifetime } while R is recorded: what resume gives back where odhcpd reads dhcp.lan
// - a value someone else staged (theirs, from env.cursor()), else the committed one (above, from env.cursor('dhcp'));
// null when dhcp cannot be loaded
export function own(env, r) {
    let c = env.cursor('dhcp');
    if (!c) return null;
    let o = own_of(c, r), t = theirs(env.cursor(), r);
    for (let k in t) o[k] = t[k];
    return o;
};
// undo(ENV, R): what a commit took of the pause R undone - dhcp.lan's own (own_of) committed in place of the pause's
// values, a committed mark gone (anything else committed stays) - in a commit of these keys alone (env.cursor('dhcp'):
// every change staged in dhcp stays staged, uncommitted); false when that commit fails (nothing to undo, or dhcp not
// loaded: true)
function undo(env, r) {
    let c = env.cursor('dhcp');
    if (!c) return true;
    let o = own_of(c, r), back = false;
    for (let k in ['ra', 'ra_lifetime']) {
        if (o[k] == c.get('dhcp', 'lan', k)) continue;
        if (o[k] != null) c.set('dhcp', 'lan', k, o[k]); else c.delete('dhcp', 'lan', k);
        back = true;
    }
    if (r.mark == MARK && c.get('dhcp', 'lan', MARK) != null) { c.delete('dhcp', 'lan', MARK); back = true; }
    return !back || !!c.commit('dhcp');
}
// held(ENV): the LAN's IPv6 paused, and still: a record, and the pause in effect where odhcpd reads dhcp.lan (the
// shared view) - a server, the ra it staged or a server LAN's own (over which it stages none), with the lifetime it
// staged. A reboot forgets the staging; someone may revert it, or put a value of their own over it (uci set ra relay and
// uci commit, which commits the pause's lifetime along; LuCI's relay over a server LAN, whose pause staged no ra): then
// the record is no pause - a relaying odhcpd passes the carrier's router lifetime on.
export function held(env) {
    let r = record(env), c = r ? env.cursor() : null;
    return !!c && c.get('dhcp', 'lan', 'ra') == (r.staged_ra ?? 'server') &&
           c.get('dhcp', 'lan', 'ra_lifetime') == r.staged_ra_lifetime;
};
// lan_mode(ENV): the LAN's RA mode as its user has it: dhcp.lan's ra as odhcpd sees it, or while a pause is recorded
// the one resume gives back (own: a mode committed meanwhile, in LuCI or by hand, or staged by someone else, is the
// user's; the staged server is not; for a record that is not one, what is committed). ndp-learn reads it through
// mu300-uplink-share lan-mode.
export function lan_mode(env) {
    if (!env.exists(RECORD)) return env.cursor().get('dhcp', 'lan', 'ra');
    let r = record(env);
    return r ? own(env, r)?.ra : env.cursor('dhcp')?.get('dhcp', 'lan', 'ra');
};
// pause(ENV, BY): the LAN's IPv6 default route withdrawn - odhcpd as a server with router lifetime 0, staged only, with
// the pause's MARK. hybrid follows a relaying master (odhcpd resolves it to relay), which passes the carrier's router
// lifetime on: it is staged as a server too. The record first: without it no pause. None while the pause holds (held);
// a record that is no pause any more is made anew from dhcp.lan's own (own: what resume gives back, not what the shared
// view shows - a value of the pause's left, or its lifetime committed under the user's ra; a value someone else staged,
// which a later commit of the change files takes along, is theirs) and staged again: a server wherever odhcpd would not
// serve one now, also over a server LAN whose ra someone replaced (else that pause would never hold again). What a
// commit took of the old pause is undone first (false while that fails): the new record's values stand over dhcp.lan's
// own alone. A record that is not one is left to resume. Once its values are staged, the record also has uci's changes
// of the two keys as the pause left them - those there, its own after them - and someone else's last among them (theirs;
// before a pause every change there is someone else's), for theirs() - only where the change files begin with the ones
// foreseen: a change someone saved meanwhile would be among them (no changes recorded then, as in a record from before).
export function pause(env, by) {
    let o = null, was = null;
    if (env.exists(RECORD)) {
        was = record(env);
        o = was && !held(env) ? own(env, was) : null;
        if (!o) return false;
        if (!undo(env, was)) {
            env.log('the LAN\'s IPv6: a committed pause could not be undone (dhcp not committed); paused again later');
            return false;
        }
    }
    // (the shared view loaded after that commit: a set to the value a cursor loaded as there stages nothing)
    let c = env.cursor(), now = c.get('dhcp', 'lan', 'ra'), ra = now, shown = c.get('dhcp', 'lan', 'ra_lifetime');
    let lifetime = shown;
    if (o) { ra = o.ra; lifetime = o.ra_lifetime; }
    if (!(ra in ['relay', 'server', 'hybrid'])) return false;   // no RA to the LAN: nothing to withdraw
    let staged_ra = ra == 'server' && now == 'server' ? null : 'server';
    let rec = { by, ra, ra_lifetime: lifetime, staged_ra, staged_ra_lifetime: '0', mark: MARK };
    if (!env.write(RECORD, sprintf('%J\n', rec), true))
        return false;
    // the changes there and theirs (from this view), and the ones it adds: a set to the value there stages nothing
    let changes = lan_changes(c), t = was ? theirs(c, was) : {};
    if (!was) for (let k in changes) if (length(changes[k])) t[k] = changes[k][-1];
    if (staged_ra && now != staged_ra) push(changes.ra, staged_ra);
    if (shown != '0') push(changes.ra_lifetime, '0');
    if (staged_ra) c.set('dhcp', 'lan', 'ra', staged_ra);
    c.set('dhcp', 'lan', 'ra_lifetime', '0');
    c.set('dhcp', 'lan', MARK, by);
    c.save('dhcp');
    let l = lan_changes(env.cursor());
    if (begins(l.ra, changes.ra) && begins(l.ra_lifetime, changes.ra_lifetime) &&
        !env.write(RECORD, sprintf('%J\n', { ...rec, changes, theirs: t }), true))
        env.log('the LAN\'s IPv6: the record of the changes staged could not be written');
    env.exec('/etc/init.d/odhcpd reload');
    env.log(sprintf('the LAN\'s IPv6 paused: none of it goes through %s (its clients use IPv4 through it)', by));
    return true;
};
// what someone else staged (T: theirs) staged again, as their uci set or delete had it
function restage(env, t) {
    if (!length(t)) return;
    let c = env.cursor();
    for (let k in t) if (t[k] != null) c.set('dhcp', 'lan', k, t[k]); else c.delete('dhcp', 'lan', k);
    if (!c.save('dhcp')) env.log('the LAN\'s IPv6: what was staged in dhcp.lan could not be staged again');
}
// resume(ENV): what a commit took of the pause undone first (undo); then the staged settings reverted and what someone
// else had staged of them (theirs) staged again - after that commit: staged over the pause's value still committed, a
// set of the same value would stage nothing. While that commit fails nothing else is done (false: the next resume tries
// again): the record and every staged change stay as they are, and odhcpd serves what it did (what is staged, over what
// is committed) until then - reverted, a last change of someone's equal to a value still committed (a server, a
// lifetime 0) could not be staged again, and the next resume would not find it. The cost, accepted: a pause committed
// and still staged (a commit from a save directory of its own, uci -t DIR commit dhcp, which nothing here makes) with
// ra or ra_lifetime then committed in LuCI or by hand - its staged values stay over that, and odhcpd keeps the pause
// (server, lifetime 0) until the undo is committed or a reboot drops the staging, where a revert first would have let
// their committed value take effect at once (it is still theirs at the next resume). A record that is not one only has
// the staged values reverted (and theirs staged again).
export function resume(env) {
    if (!env.exists(RECORD)) return false;
    let r = record(env), t = theirs(env.cursor(), r);
    if (r && !undo(env, r)) {
        env.log('the LAN\'s IPv6: the committed pause could not be undone (dhcp not committed); tried again later');
        return false;
    }
    // (uci's own revert, per option: the uci module's reverts every pending change of the package)
    env.exec('uci -q revert dhcp.lan.ra');
    env.exec('uci -q revert dhcp.lan.ra_lifetime');
    env.exec('uci -q revert dhcp.lan.' + MARK);
    restage(env, t);
    env.unlink(RECORD);
    env.exec('/etc/init.d/odhcpd reload');
    env.log('the LAN\'s IPv6 resumed');
    return true;
};

// a global IPv6 prefix or address (2000::/3), with OWN also a unique local one (fc00::/7)
function lan_net(n, own) { return match(n || '', own ? /^([23]|f[cd])/ : /^[23]/); }
// a route of such a prefix of the LAN's on DEV - not a host route: the clients' that odhcpd and ndp-learn add, which
// can outlast the prefix
function lan_route(r, dev, own) {
    return r.oif == dev && r.family == INET6 && (r.table ?? MAIN) == MAIN && !!lan_net(r.dst, own) &&
           !match(r.dst, /\/128$/);
}
// whether the LAN has an IPv6 prefix to send anywhere. Relayed (relay; hybrid, which odhcpd resolves to it): the
// carrier's, which ndp-learn routes to the LAN - a ULA there is no address of the clients'. As a server (the user's
// server/NAT6 mode: odhcpd hands out the LAN's own prefixes, fw4 NATs them, and their routes on the LAN take the answers
// back): any of its own, a ULA too. The mode is lan_mode's, as ndp-learn reads it: while paused (a server staged)
// dhcp.lan's own - a server the user committed meanwhile counts at the daemon's next decision, not only after a resume
// (within CHECK: a uci commit is no event)
export function lan_prefix(env) {
    let dev = env.bus.call('network.interface.lan', 'status', {})?.l3_device;
    if (!dev) return false;
    let server = lan_mode(env) == 'server';
    let k = env.kernel();
    for (let r in k.routes || [])
        if (lan_route(r, dev, server)) return true;
    for (let a in k.addrs || [])
        if (a.dev == dev && a.family == INET6 && (a.scope ?? 0) == 0 && lan_net(a.address, server)) return true;
    return false;
};

// ------------------------------------------------------------------------------ the station (MU300's wifi-client)
const STATION = ['accept_ra', 'autoconf', 'ra_defrtr_metric', 'accept_ra_rt_info_min_plen', 'accept_ra_rt_info_max_plen'];
// the station's IPv6 default route ahead of mobile data's: the Wi-Fi's metric (METRIC, wifi-client.conf: its IPv4 route's,
// which stays the user's), within what ra_defrtr_metric takes (the kernel refuses 0) and ahead of the bearer's RA route
// (1024) - IPv6 follows the IPv4 choice
function station_metric(env, p) {
    let m = 50;
    for (let l in split(env.read(p.conf) || '', '\n')) { let x = whole(l, /^METRIC=([0-9]+)$/); if (x) m = +x[1]; }
    return '' + (m < 1 ? 1 : m > 1023 ? 1023 : m);
}
// station_on(ENV, P, DEV): DEV takes the network's RA (accept_ra 2: the device forwards), its default route behind
// mobile data's until the daemon has decided (station_route puts it ahead while the Wi-Fi holds IPv4: a station without
// a daemon never takes IPv6 from mobile data), and Route Information Options from SITE6 up to /64 where the kernel
// has them (their routes are denied with the rest); what it had is kept for station_off. A kernel without
// ra_defrtr_metric could not keep the route behind mobile data's: no IPv6 from the Wi-Fi then.
export function station_on(env, p, dev) {
    if (!env.sysctl(dev, 'accept_ra')) return false;
    if (!env.exists(p.station)) {
        let was = {};
        for (let k in STATION) was[k] = env.sysctl(dev, k);
        env.write(p.station, sprintf('%J\n', was));
    }
    if (!env.sysctl(dev, 'ra_defrtr_metric', '' + BEHIND6)) return !!env.sysctl(dev, 'accept_ra', '0');
    env.sysctl(dev, 'autoconf', '1');
    env.sysctl(dev, 'accept_ra', '2');
    env.sysctl(dev, 'accept_ra_rt_info_min_plen', '' + SITE6);
    env.sysctl(dev, 'accept_ra_rt_info_max_plen', '64');
    return true;
};
// solicit an RA again: the kernel sends one only when the link first becomes ready, not when it comes back or the
// station joins again. The 1->0 cycle (as mu300cell does for the bearer) restarts addrconf - DAD, then a router
// solicitation with the kernel's own retries - and takes what the last RA gave (addresses, default and prefix routes);
// the settings stay.
export function resolicit(env, dev) {
    env.sysctl(dev, 'disable_ipv6', '1');
    env.sysctl(dev, 'disable_ipv6', '0');
};
// station_off(ENV, P, DEV): the settings back, then everything the network gave DEV gone (the cycle, with the RA no
// longer taken)
export function station_off(env, p, dev) {
    let was = null;
    try { was = json(env.read(p.station) || 'null'); } catch (e) { was = null; }
    for (let k in STATION) if (was?.[k] != null) env.sysctl(dev, k, was[k]);
    resolicit(env, dev);
    env.unlink(p.station);
};
// the station's IPv6 default route ahead of mobile data's (the Wi-Fi's metric) or behind it; a route there at the other
// metric is replaced at the next RA, solicited now - once for each change of the metric it is wanted at (ST.metric6,
// ST.solicited6): a default route the RA does not move (an RIO's, a route of the user's) is left alone rather than
// solicited for at every RA. True when it solicited one (a new time for IPv6).
function station_route(env, p, dev, ahead, s, st) {
    let want = ahead ? station_metric(env, p) : '' + BEHIND6;
    if (env.sysctl(dev, 'ra_defrtr_metric') == null || env.sysctl(dev, 'accept_ra') == '0') return false;
    if (env.sysctl(dev, 'ra_defrtr_metric') != want && !env.sysctl(dev, 'ra_defrtr_metric', want)) return false;
    if (st.metric6 != want) { st.metric6 = want; st.solicited6 = false; }
    if (s.default6 == null || '' + s.default6 == want || st.solicited6) return false;
    st.solicited6 = true;
    resolicit(env, dev);
    return true;
}

// ------------------------------------------------------------------------------------------------- the daemon
// watch(ENV, P, DEV): the uplink's rules and the LAN's IPv6, from the kernel's events. ENV gives timer(MS, CB) (one-shot,
// cancel()), listen(CB) (rtnetlink messages: { cmd, msg }), signal(NAME, CB); P.ipv6(ENV, DEV, AHEAD) puts the uplink's
// IPv6 default ahead of mobile data's or behind it (the relay's), else the station's metric (P.station: a station that
// solicits an RA when the daemon starts - it has just joined - and on USR1, the link back, each once it has IPv4, and
// drops its IPv6 on USR2).
export function watch(env, p, dev) {
    let st = { settle: null, grace: null, check: null, up4: null, want_resolicit: !!p.station, want_drop: false, last: null };
    let step;
    function schedule(ms) {
        if (st.settle) { let t = st.settle; st.settle = null; t.cancel(); }
        st.settle = env.timer(ms, function() {
            let fired = st.settle;
            st.settle = null;
            fired?.cancel();
            step();
        });
    }
    // the time for IPv6, from now: a new timer each time, so that an earlier one never ends a later one
    function end_grace() {
        if (st.grace) { let t = st.grace; st.grace = null; t.cancel(); }
    }
    function arm_grace() {
        end_grace();
        st.grace = env.timer(GRACE, function() {
            let fired = st.grace;
            st.grace = null;
            fired?.cancel();
            schedule(0);
        });
    }
    // what no event tells (CHECK): uci's files other than they were before the last decision - and once more at the next
    // check, as fw4 may load what was committed only after this one -, the IPv4 lookup elsewhere, or something of the
    // last decision not done. A decision sets the next check; so does a check that found nothing.
    function check() {
        if (st.check) { let t = st.check; st.check = null; t.cancel(); }
        st.check = env.timer(CHECK, function() {
            let fired = st.check;
            st.check = null;
            fired?.cancel();
            let changed = env.stamp() != st.stamp, moved = st.up4 && (env.route4() == dev) != st.wins4;
            if (!changed && !moved && !st.undone && !st.again) return check();
            st.again = changed;
            schedule(SETTLE);
        });
    }
    // the LAN's device, once netifd has it (the daemon can start before netifd, at the boot's join)
    function lan_dev() {
        if (!st.lan) st.lan = env.bus.call('network.interface.lan', 'status', {})?.l3_device;
        return st.lan;
    }
    function relevant(m, cmd) {
        if (cmd == NEWADDR || cmd == DELADDR)
            return m.dev == dev || (m.family == INET6 && (m.scope ?? 0) == 0 && m.dev == lan_dev());
        if ((m.table ?? MAIN) != MAIN) return false;
        // a route of the uplink's, an IPv4 default route anywhere (which uplink has the IPv4 internet), or an IPv6 prefix
        // of the LAN's (the carrier's, which mobile data's bearer brings and takes, or a server LAN's own: lan6)
        return m.oif == dev || (m.family == INET && is_default(m)) || (m.family == INET6 && lan_route(m, lan_dev(), true));
    }
    // the LAN's prefix gone - mobile data redialling: mu300cell's setup flushes the bearer's address, ndp-learn takes
    // the /64 off the LAN, the next RA brings both back - has GRACE to come back before it counts as gone (ndp-learn too
    // does not deprecate on a transient loss): the decision stands meanwhile, no reload of fw4 or odhcpd for a redial.
    // A new timer each time, as for the uplink's time.
    function lan_grace(on) {
        if (st.lan_grace) { let t = st.lan_grace; st.lan_grace = null; t.cancel(); }
        if (on)
            st.lan_grace = env.timer(GRACE, function() {
                let fired = st.lan_grace;
                st.lan_grace = null;
                fired?.cancel();
                schedule(0);
            });
    }
    // what the uplink lacks for the LAN's IPv6, for the log of a pause (whose own line gives no reason)
    function lacking(s) {
        if (!s.usable6) return s.sourced6 ? 'has an IPv6 default route only for its own prefix (source routing)' : 'has no IPv6';
        if (!s.lan6) return 'has IPv6, but the LAN has no IPv6 prefix to send through it';
        if (!s.masq6) return 'has IPv6, but fw4 does not NAT IPv6 on wan';
        return 'has IPv6, but fw4 would not take the rules that share it';
    }
    step = function() {
        let lock = env.lock(p.lock);
        if (!lock) return schedule(RETRY);
        let d = null;
        // (before anything is read: a change someone makes meanwhile, or the decision's own, shows at the next check)
        st.stamp = env.stamp();
        st.undone = false;
        try {
            if (st.want_drop) { st.want_drop = false; end_grace(); resolicit(env, dev); }
            let s = observe(env.kernel(), dev);
            // the start (just joined) and the link back: an RA solicited once wlan0 has its IPv4 again - the IPv4 choice
            // sets the metric the RA's default route comes at, which then needs no second solicitation
            if (st.want_resolicit && s.up4) {
                st.want_resolicit = false; resolicit(env, dev); arm_grace();
                s = observe(env.kernel(), dev);
            }
            // a new IPv4 address after none (a lease after the link came back, the relay up): a new time for IPv6
            if (s.up4 && st.up4 === false) arm_grace();
            st.up4 = s.up4;
            if (p.lease) s.lease4 = filter(split(env.read(p.lease) || '', '\n'), n => length(n));
            s.wins4 = s.up4 && env.route4() == dev;
            st.wins4 = s.wins4;
            s.masq6 = masq6(env);
            s.grace = st.grace != null;
            let lan6 = lan_prefix(env);
            if (lan6) lan_grace(false); else if (st.lan6) lan_grace(true);
            st.lan6 = lan6;
            s.lan6 = lan6 || st.lan_grace != null;
            d = decide(s);
            // (a solicitation takes the station's IPv6 away for a moment: a new time for it, never a pause meanwhile)
            let solicited = p.ipv6 ? p.ipv6(env, dev, d.ahead) : station_route(env, p, dev, d.ahead, s, st);
            if (solicited) { arm_grace(); if (d.lan == 'pause') d.lan = 'resume'; }
            // the rules from the view after it, at the next decision (this one's went with the solicitation)
            let was = registered(env, p);
            if (!solicited &&
                (!was || was.dev != dev || sprintf('%J', was.nets) != sprintf('%J', d.nets) || was.share6 != d.share6)) {
                if (register(env, p, dev, d.nets, d.share6)) remember(env, p, dev, d.nets, d.share6, s.nets6);
                else {
                    env.log(sprintf('fw4 would not take the rules for %s (%s)', dev, join(' ', d.nets)));
                    st.undone = true;
                    if (d.share6) { d.share6 = false; d.lan = 'pause'; }
                }
            }
            if (d.lan != 'pause') resume(env);
            else if (pause(env, p.name)) env.log(sprintf('%s %s', p.name, lacking(s)));
            if (d.lan == 'pause' ? !held(env) && lan_mode(env) in ['relay', 'server', 'hybrid'] : env.exists(RECORD))
                st.undone = true;
        } catch (e) {
            env.log(sprintf('%s: %s', dev, e));
            schedule(RETRY);
        }
        lock.close();
        st.last = d;
        check();
    };
    st.listener = env.listen(function(e) { if (relevant(e.msg || {}, e.cmd)) schedule(SETTLE); });
    if (p.station) {
        st.usr1 = env.signal('USR1', function() { st.want_resolicit = true; schedule(0); });
        st.usr2 = env.signal('USR2', function() { st.want_drop = true; schedule(0); });
    }
    schedule(0);
    return st;
};

// ------------------------------------------------------------------------------------------------- the real world
// committed(UCI, CONFDIR, PKG): a cursor on PKG as committed - its file in CONFDIR, loaded by its path, which libuci
// takes for a file without change files - for commits of this module's own changes and nothing else: its commit writes
// what was set on it to the file and leaves every change file as it was, so whatever anyone has staged in PKG (the
// LAN's IPv6 pause, another editor's changes) stays staged and uncommitted. A cursor with a save directory of its own
// would not do: libuci keeps /tmp/.uci in every context's delta path, applies it at the load and writes it into the
// commit, flushing only its own directory. (Never save() on it: for such a file that is a commit.) Null when the file
// cannot be loaded.
export function committed(uci, confdir, pkg) {
    let c = uci.cursor(confdir);
    return c && c.load(confdir + '/' + pkg) ? c : null;
};
// commit_list(UCI, CONFDIR, PKG, SECTION, OPTION, VALUES): the list OPTION of PKG's SECTION (which must exist) as VALUES,
// none: deleted - committed alone (committed above). mu300cell-v6's DNS list, through mu300-uplink-share commit-list.
export function commit_list(uci, confdir, pkg, section, option, values) {
    let c = committed(uci, confdir, pkg);
    if (!c || c.get(pkg, section) == null) return false;
    if (length(values)) c.set(pkg, section, option, values); else c.delete(pkg, section, option);
    return !!c.commit(pkg);
};

// environment(BUS): rtnetlink, uci (the shared view: /etc/config with the change files, as odhcpd and every uci reader
// see it; cursor(PKG): PKG as committed, for a commit of the module's own changes alone), procd's ubus, fw4 and nft.
// Commands get no descriptor of the caller's lock (the lock is opened close-on-exec) and none of its output: fw4's
// includes can leave jobs behind.
export function environment(bus) {
    let rtnl = require('rtnl'), uci = require('uci'), C = rtnl.const;
    let dump = (cmd, family) => rtnl.request(cmd, C.NLM_F_DUMP, { family }) || [];
    return {
        bus,
        cursor: pkg => pkg ? committed(uci, CONFDIR, pkg) : uci.cursor(),
        run: function(cmd) {
            let h = fs.popen(cmd + ' </dev/null 2>/dev/null', 'r');
            if (!h) return { code: 127, out: '' };
            let out = h.read('all');
            return { code: h.close(), out };
        },
        exec: cmd => system(cmd + ' </dev/null >/dev/null 2>&1'),
        kernel: () => ({ addrs: [...dump(C.RTM_GETADDR, C.AF_INET), ...dump(C.RTM_GETADDR, C.AF_INET6)],
                         routes: [...dump(C.RTM_GETROUTE, C.AF_INET), ...dump(C.RTM_GETROUTE, C.AF_INET6)] }),
        // the device of the IPv4 default route the lookup for PUBLIC4 reaches (the FIB entry it matched). A more specific
        // route can have that address - a carrier's resolver through the bearer (mu300cell's table for the device's own
        // traffic, such as this lookup): then the default routes of the table it matched in decide, or the main table's
        route4: function() {
            let r = rtnl.request(C.RTM_GETROUTE, 0, { family: C.AF_INET, dst: PUBLIC4, flags: C.RTM_F_FIB_MATCH });
            if (!r || is_default(r)) return r?.oif;
            let all = filter(dump(C.RTM_GETROUTE, C.AF_INET), d => is_default(d)), best = null;
            let defaults = filter(all, d => (d.table ?? MAIN) == (r.table ?? MAIN));
            for (let d in length(defaults) ? defaults : filter(all, d => (d.table ?? MAIN) == MAIN))
                if (best == null || (d.priority ?? 0) < (best.priority ?? 0)) best = d;
            return best && (best.type ?? UNICAST) == UNICAST ? best.oif : null;
        },
        // (a value the kernel refuses - ra_defrtr_metric 0 - is lost with the buffered write's error: read back)
        sysctl: function(dev, key, value) {
            let path = '/proc/sys/net/ipv6/conf/' + dev + '/' + key;
            if (value == null) { let v = fs.readfile(path); return v == null ? null : trim(v); }
            return fs.writefile(path, value + '\n') != null && trim(fs.readfile(path) ?? '') == '' + value;
        },
        // uci's files the decision depends on, committed and staged: another file, size or time after every change
        stamp: () => join(' ', map([CONFDIR + '/dhcp', CONFDIR + '/firewall', '/tmp/.uci/dhcp', '/tmp/.uci/firewall'],
                                   function(f) { let s = fs.stat(f); return s ? sprintf('%d:%d:%d', s.inode, s.size, s.mtime) : '-'; })),
        read: path => fs.readfile(path),
        exists: path => fs.access(path),
        unlink: path => fs.unlink(path),
        // a new file in place at once (DURABLE: and on the flash, before anything relies on it)
        write: function(path, text, durable) {
            let dir = replace(path, /\/[^\/]*$/, '');
            if (dir && !fs.access(dir)) fs.mkdir(dir, 0755);
            let tmp = path + '.new';
            if (fs.writefile(tmp, text) != length(text) || !fs.rename(tmp, path)) { fs.unlink(tmp); return false; }
            if (durable) system('sync');
            return true;
        },
        // the lock (WAIT: until it is free; the daemon never waits), close-on-exec
        lock: function(path, wait) {
            let f = fs.open(path, 'we');
            if (!f) return null;
            if (!f.lock(wait ? 'x' : 'xn')) { f.close(); return null; }
            return f;
        },
        log: msg => system(['logger', '-t', 'uplink-share', msg]),
        timer: function(ms, cb) { return require('uloop').timer(ms, cb); },
        listen: cb => rtnl.listener(cb, [C.RTM_NEWADDR, C.RTM_DELADDR, C.RTM_NEWROUTE, C.RTM_DELROUTE],
                                    [C.RTNLGRP_IPV4_IFADDR, C.RTNLGRP_IPV4_ROUTE, C.RTNLGRP_IPV6_IFADDR, C.RTNLGRP_IPV6_ROUTE]),
        signal: (name, cb) => require('uloop').signal(name, cb)
    };
};

// the daemon as a procd instance, and the signals the station's link events send it
export function start(env, p, dev) {
    let instances = {};
    instances[p.procd.instance] = { command: p.procd.command(dev), respawn: ['3600', '5', '0'] };
    env.bus.call('service', 'set', { name: p.procd.service, instances });
};
export function stop(env, p) { env.bus.call('service', 'delete', { name: p.procd.service }); };
export function running(env, p) {
    let s = env.bus.call('service', 'list', { name: p.procd.service })?.[p.procd.service];
    let i = s?.instances?.[p.procd.instance];
    return i?.running ? i.command : null;
};
export function signal(env, p, name) {
    env.bus.call('service', 'signal', { name: p.procd.service, instance: p.procd.instance,
                                         signal: name == 'USR2' ? 12 : 10 });
};

// status(ENV, P, DEV): the lines of wifi-client's status for sharing and IPv6, from fw4's live ruleset and the kernel
export function status(env, p, dev) {
    let lines = [];
    if (loaded(env, p) == count(p) && (!p.zone || in_wan(env, dev)))
        push(lines, 'sharing     the USB clients reach the internet through it, nothing else on that network');
    else
        push(lines, sprintf('sharing     not shared: fw4 does not have the rules for %s (wifi-client up)', dev));
    let s = observe(env.kernel(), dev), was = registered(env, p);
    if (!(s.up4 && env.route4() == dev))
        push(lines, 'ipv6        mobile data carries IPv4, and the USB clients\' IPv6 with it');
    else if (s.usable6 && !lan_prefix(env))
        push(lines, 'ipv6        it has IPv6, but the LAN has no IPv6 prefix (mobile data has none): no IPv6 for the USB clients');
    else if (was?.share6 && s.usable6)
        push(lines, sprintf('ipv6        the USB clients use it for IPv6 too (NAT66; %s denied)', join(' ', s.nets6)));
    else if (s.sourced6 && !s.usable6)
        push(lines, 'ipv6        its IPv6 default route is only for its own prefix (source routing: the IPv6 companion\'s ' +
             (env.exists(RECORD) ? 'sourcefilter): paused for the USB clients (they use IPv4 through it)'
                                 : 'sourcefilter): the USB clients still use mobile data for IPv6'));
    else if (env.exists(RECORD))
        push(lines, 'ipv6        none on that network: paused for the USB clients (they use IPv4 through it)');
    else
        push(lines, 'ipv6        none on that network yet: the USB clients still use mobile data for IPv6');
    return lines;
};
