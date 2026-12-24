// mu300.uplink-share with a fake world: rtnetlink's dumps and events, uloop's timers and signals, procd's ubus, fw4 and
// nft are stand-ins; uci is real, on a scratch configuration, with its shared change files where the device has them:
// /tmp/.uci, which libuci applies in every context (the runner gives the fixture a /tmp/.uci of its own: a tmpfs in a
// private mount namespace, marked .fixture). Every other path the module uses is moved under the scratch directory.
// ARGV[0]: the directory.
import * as fs from 'fs';
import * as uci from 'uci';
import * as share from 'mu300.uplink-share';
const dir = ARGV[0], cursor = uci.cursor, UCI = '/tmp/.uci';
let passed = 0, logs = [];
function check(ok, message) { if (!ok) die('FAIL: ' + message + '\nlog: ' + join('\n     ', logs) + '\n'); passed++; }
function eq(a, b, message) { check(sprintf('%J', a) == sprintf('%J', b), message + ': ' + sprintf('%J', a) + ' != ' + sprintf('%J', b)); }
check(fs.access(UCI + '/.fixture'), 'a /tmp/.uci of its own (never the host\'s shared change files)');
for (let d in ['config', 'etc', 'etc/mu300', 'run', 'var', 'var/run'])
    fs.mkdir(dir + '/' + d);
function configure() {
    fs.writefile(dir + '/config/firewall', "config zone 'lan'\n\toption name 'lan'\nconfig zone 'wan'\n\toption name 'wan'\n\tlist network 'wan'\n\toption masq6 '1'\n");
    fs.writefile(dir + '/config/dhcp', "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n");
    for (let f in ['dhcp', 'firewall']) fs.unlink(UCI + '/' + f);
}
configure();
let shared = () => cursor(dir + '/config');                      // what odhcpd and every uci reader see (and uci commit)
// /etc/config alone, as LuCI's sessions see it (rpcd takes /tmp/.uci out of the delta path) and commit to it
let committed = () => { let c = cursor(dir + '/config'); c.load(dir + '/config/dhcp'); c.load(dir + '/config/firewall'); return c; };
let staged_file = pkg => fs.readfile(UCI + '/' + pkg) || '';

// ------------------------------------------------------------------------------------------------- the fake world
let K = { addrs: [], routes: [] }, route4 = 'wlan0', masq6 = true, refuse = false, busy = false, loaded4 = true;
let data = null, calls = [], cmds = [], timers = [], listeners = [], signals = {}, sysctls = {}, writes = [];
let instance = null, files = [], refuse_write = null, refuse_commit = false;
// called with each path written (once, then gone): false refuses that write
let on_write = null;
// sysctl values the kernel refuses ("DEV/KEY=VALUE"): the write leaves the old value (the environment reads it back)
let refused = {};
function timer(ms, cb) {
    let t;
    t = { ms, cb, active: true, cancel: function() { t.active = false; } };
    push(timers, t);
    return t;
}
function pending() { return filter(timers, t => t.active); }
function fire(t) { check(t?.active, 'the timer is set'); t.cb(); check(!t.active, 'a timer that fired was cancelled (it would stay in memory)'); }
// the decisions due now (and RETRY: the ones waiting for the lock), until none is left (the next check, CHECK, is not one)
function settle(retry) {
    for (let n = 0; n < 20; n++) {
        let due = filter(pending(), t => !(t.ms in [share.GRACE, share.CHECK]) && (retry || t.ms != share.RETRY));
        if (!length(due)) return;
        fire(due[0]);
    }
    check(false, 'decisions keep coming');
}
// the check for what no event tells: one is set at any time after a decision
function tick() {
    let t = filter(pending(), t => t.ms == share.CHECK);
    eq(length(t), 1, 'one check set');
    fire(t[0]);
    settle();
}
function grace_timers() { return filter(pending(), t => t.ms == share.GRACE); }
function zone_devices() {
    let z = committed().get('firewall', 'wan', 'device');
    return type(z) == 'array' ? z : z ? split(z, ' ') : [];
}
let env = {
    bus: { call: function(object, method, args) {
        push(calls, object + ' ' + method);
        if (object == 'service' && method == 'set') { if (args.instances) instance = args; else data = args; }
        if (object == 'service' && method == 'delete') { if (args.name == 'mu300-wifi-client') instance = null; else data = null; }
        if (object == 'service' && method == 'list') {
            let out = {};
            if (instance) out[instance.name] = { instances: { uplink: { running: true, command: instance.instances.uplink.command } } };
            return out;
        }
        if (object == 'network.interface.lan') return { l3_device: 'br-lan' };
        return null;
    } },
    // the module's own commits: PKG as committed (the module's committed(), in the scratch configuration); one whose
    // commit fails while refuse_commit
    cursor: function(pkg) {
        if (!pkg) return shared();
        let c = share.committed(uci, dir + '/config', pkg);
        return !refuse_commit || !c ? c : { get: (...a) => c.get(...a), set: (...a) => c.set(...a), 'delete': (...a) => c.delete(...a),
                                            foreach: (...a) => c.foreach(...a), commit: () => false };
    },
    run: function(cmd) {
        push(cmds, cmd);
        if (cmd == 'nft list table inet fw4') {
            if (!loaded4) return { code: 1, out: '' };
            let lines = ['table inet fw4 {'];
            if (data && !refuse) for (let e in data.data.firewall) if (e.type == 'rule') push(lines, '\t\tcomment "!fw4: ubus:' + data.name + '[*] rule"');
            return { code: 0, out: join('\n', lines) };
        }
        if (cmd == 'nft list chain inet fw4 input')
            return { code: 0, out: sprintf('\tiifname { "sipa_eth0"%s } jump input_wan\n', join('', map(zone_devices(), d => ', "' + d + '"'))) };
        if (cmd == 'nft list chain inet fw4 srcnat_wan')
            return { code: 0, out: 'meta nfproto ipv4 masquerade\n' + (masq6 ? 'meta nfproto ipv6 masquerade\n' : '') };
        let m = match(cmd, /^nft get element inet fw4 ([a-z0-9_]+) '\{ ([^ ]+) \}'$/);
        if (m) {
            let set = filter(data?.data?.firewall || [], e => e.type == 'ipset' && e.name == m[1])[0];
            return { code: !refuse && set && index(set.entry, m[2]) >= 0 ? 0 : 1, out: '' };
        }
        return { code: 0, out: '' };
    },
    exec: function(cmd) {
        push(cmds, cmd);
        // uci's revert of one option: its lines out of the shared change file
        let m = match(cmd, /^uci -q revert dhcp\.lan\.([a-z0-9_]+)$/);
        if (m) {
            let file = UCI + '/dhcp', kept = filter(split(fs.readfile(file) || '', '\n'),
                l => length(l) && !match(l, regexp('^[-+@]?dhcp\\.lan\\.' + m[1] + "(=|$)")));
            if (fs.access(file)) fs.writefile(file, length(kept) ? join('\n', kept) + '\n' : '');
            return 0;
        }
        return cmd == 'fw4 -q reload' && (refuse || !loaded4) ? 1 : 0;
    },
    kernel: () => K,
    route4: () => route4,
    stamp: () => join(' ', map([dir + '/config/dhcp', dir + '/config/firewall', UCI + '/dhcp', UCI + '/firewall'],
                               function(f) { let s = fs.stat(f); return s ? `${s.inode}:${s.size}:${s.mtime}` : '-'; })),
    sysctl: function(dev, key, value) {
        let k = dev + '/' + key;
        if (value == null) return sysctls[k];
        if (!(k in sysctls) || refused[k + '=' + value]) return false;
        push(writes, k + '=' + value);
        sysctls[k] = '' + value;
        return true;
    },
    read: path => fs.readfile(dir + path),
    exists: path => fs.access(dir + path),
    unlink: path => fs.unlink(dir + path),
    write: function(path, text, durable) {
        push(files, path + (durable ? ' (durable)' : ''));
        let hook = on_write;
        on_write = null;
        if (hook && hook(path) === false) return false;
        return path != refuse_write && fs.writefile(dir + path, text) == length(text);
    },
    lock: function(path) { return busy ? null : { close: () => null }; },
    log: msg => push(logs, msg),
    timer,
    listen: function(cb) { push(listeners, cb); return {}; },
    signal: function(name, cb) { signals[name] = cb; return {}; }
};
let P = share.WIFI_CLIENT;
let rules_of = () => filter(data.data.firewall, e => e.type == 'rule');
let set_of = name => filter(data.data.firewall, e => e.type == 'ipset' && e.name == name)[0].entry;
let record = () => json(fs.readfile(dir + share.RECORD) || 'null');
let staged = () => shared().changes('dhcp');
function v4(on) {
    K.addrs = filter(K.addrs, a => a.family != 2);
    K.routes = filter(K.routes, r => r.family != 2 || r.oif != 'wlan0');
    if (on) {
        push(K.addrs, { family: 2, dev: 'wlan0', scope: 0, flags: 128, address: '10.20.30.61/24' });
        push(K.routes, { family: 2, oif: 'wlan0', table: 254, type: 1, dst: '10.20.30.0/24' },
                       { family: 2, oif: 'wlan0', table: 254, type: 1, gateway: '10.20.30.1', priority: 50 });
    }
}
function v6(on, prefix, metric, flags, onlink) {
    K.addrs = filter(K.addrs, a => a.family != 10 || a.dev != 'wlan0');
    K.routes = filter(K.routes, r => r.family != 10 || r.oif != 'wlan0');
    push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, dst: 'fe80::/64', priority: 256 });
    if (!on) return;
    prefix ??= '2a0e:5::';
    push(K.addrs, { family: 10, dev: 'wlan0', scope: 0, flags: flags ?? 0, address: prefix + '61/64' },
                  { family: 10, dev: 'wlan0', scope: 253, flags: 128, address: 'fe80::61/64' });
    if (onlink ?? true) push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, dst: prefix + '/64', priority: 256 });
    // (the local table's own address route: not the network's)
    push(K.routes, { family: 10, oif: 'wlan0', table: 255, type: 2, dst: prefix + '61/128' });
    if (metric != null) push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, gateway: 'fe80::1', priority: metric });
}
function event(cmd, msg) { for (let l in listeners) l({ cmd, msg }); }

// ------------------------------------------------------------------------------------------------------ rules
let r = share.rules(P, 'wlan0', [], false);
eq(map(r.data.firewall, e => e.type), ['ipset', 'ipset', 'rule', 'rule', 'rule', 'rule', 'rule', 'rule'], 'two sets, six rules');
eq(r.name, 'wifi-client', 'procd service data of "wifi-client"');
eq(r.data.firewall[0].entry, share.PRIVATE4, 'the IPv4 special-purpose ranges');
eq(r.data.firewall[1].entry, share.SPECIAL6, 'the IPv6 special-purpose ranges');
eq(r.data.firewall[2], { type: 'rule', src: '*', device: 'wlan0', direction: 'in', family: 'ipv6', proto: 'icmp',
    icmp_type: ['133', '134', '135', '136', '137'], target: 'ACCEPT' }, 'discovery in');
eq(r.data.firewall[3], { type: 'rule', src: '*', device: 'wlan0', direction: 'in', family: 'ipv6', proto: 'icmp',
    src_ip: 'fe80::/10', icmp_type: ['130', '131', '132', '143'], target: 'ACCEPT' }, 'MLD in, as fw4\'s Allow-MLD');
eq(r.data.firewall[4], { type: 'rule', src: '*', device: 'wlan0', direction: 'in', proto: 'all', target: 'REJECT' }, 'input rejected');
eq(r.data.firewall[5], { type: 'rule', src: '*', dest: '*', device: 'wlan0', direction: 'in', proto: 'all', target: 'DROP' },
   'nothing forwarded from it');
eq(r.data.firewall[6], { type: 'rule', src: '*', dest: '*', device: 'wlan0', direction: 'out', proto: 'all', family: 'ipv4',
    ipset: P.set, target: 'REJECT' }, 'IPv4 out: the deny set');
eq(r.data.firewall[7], { type: 'rule', src: '*', dest: '*', device: 'wlan0', direction: 'out', proto: 'all', family: 'ipv6',
    target: 'REJECT' }, 'IPv6 out: none while the LAN\'s does not go through it');
r = share.rules(P, 'wlan0', ['10.20.30.0/24', '2a0e:5::/64'], true);
eq([r.data.firewall[0].entry, r.data.firewall[1].entry], [[...share.PRIVATE4, '10.20.30.0/24'], [...share.SPECIAL6, '2a0e:5::/64']],
   'the networks among the denied');
eq(r.data.firewall[7].ipset, P.set6, 'IPv6 out: the deny set while shared');
let relay = { ...P, svc: 'relay', set: 'r4', set6: 'r6', dhcpv6: true };
r = share.rules(relay, 'phy0-sta0', [], false);
eq(r.data.firewall[4], { type: 'rule', src: '*', device: 'phy0-sta0', direction: 'in', family: 'ipv6', proto: 'udp',
    src_port: '547', dest_port: '546', target: 'ACCEPT' }, 'the relay: DHCPv6\'s answers in');
eq([share.count(P), share.count(relay), length(filter(r.data.firewall, e => e.type == 'rule'))], [6, 7, 7], 'rule counts');

// --------------------------------------------------------------------------------------------- what the kernel has
v4(true); v6(true, '2a0e:5::', 50);
push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, dst: '2a0e:5:0:100::/56', priority: 1024 },   // (an RIO's)
               { family: 10, oif: 'sipa_eth0', table: 254, type: 1, dst: '2001:db8:c::/64' },
               { family: 10, oif: 'wlan0', table: 254, type: 5, dst: 'ff00::/8' });
let s = share.observe(K, 'wlan0');
eq([s.nets4, s.routers4, s.nets6, s.up4, s.usable6, s.default6],
   [['10.20.30.0/24'], ['10.20.30.1/32'], ['2a0e:5::/64', '2a0e:5:0:100::/56'], true, true, 50], 'what wlan0 has');
v6(true, '2a0e:7::', 50, 0, false);
eq(share.observe(K, 'wlan0').nets6, ['2a0e:7::/64'], 'a prefix without the on-link flag: its address\'s network');
v6(true, '2a0e:7::', 50, 0x40);
check(!share.observe(K, 'wlan0').usable6, 'a tentative address is not usable');
v6(true, '2a0e:7::', null);
check(!share.observe(K, 'wlan0').usable6, 'no default route: not usable');
// a default route only from its own prefix (netifd's source routing: the relay's DHCPv6 companion with sourcefilter on)
// carries none of the LAN's IPv6, which leaves from the carrier's addresses
push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, src: '2a0e:7::/64', gateway: 'fe80::1', priority: 512 });
s = share.observe(K, 'wlan0');
eq([s.usable6, s.sourced6, s.default6], [false, true, null], 'a default route only from its own prefix: not usable');
push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, src: '::/0', gateway: 'fe80::1', priority: 1024 });
eq(share.observe(K, 'wlan0').default6, 1024, 'one from any source is');
// routes wider than a /16 (RIOs of the internet's: 2000::/3, a registry's /12) are not that network's; its sites' are,
// however large (the U30 Pro's relay installs every RIO's route: a /40 and a /56 of the network's own are denied)
v6(true, '2a0e:7::', 50);
for (let n in ['2000::/3', '2a00::/12', '2a0e::/16', '2a0e:7:100::/40', '2a0e:7:1::/48', '2a0e:7:2::/56'])
    push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, dst: n, gateway: 'fe80::1', priority: 1024 });
eq(share.observe(K, 'wlan0').nets6, ['2a0e:7::/64', '2a0e::/16', '2a0e:7:100::/40', '2a0e:7:1::/48', '2a0e:7:2::/56'],
   'wider than a /16: not denied; a site\'s /40 and /56 are');
eq([share.network('10.1.2.3', 8), share.network('2a0e:5:1:2::9', 48), share.network('bad', 24)],
   ['10.0.0.0/8', '2a0e:5:1::/48', null], 'networks of addresses');

// ------------------------------------------------------------------------------------------------------ decide
let base = { nets4: ['10.20.30.0/24'], routers4: ['10.20.30.1/32'], nets6: ['2a0e:5::/64'], usable6: true, lan6: true };
eq(share.decide({ ...base, wins4: true, masq6: true, grace: false }),
   { nets: ['10.20.30.0/24', '10.20.30.1/32', '2a0e:5::/64'], share6: true, lan: 'resume', ahead: true }, 'IPv6 there: shared');
eq(share.decide({ ...base, usable6: false, wins4: true, masq6: true, grace: true }).lan, 'resume', 'within its time: no pause');
eq(share.decide({ ...base, usable6: false, wins4: true, masq6: true, grace: false }).lan, 'pause', 'its time over: paused');
eq(share.decide({ ...base, wins4: true, masq6: false, grace: false }), { nets: ['10.20.30.0/24', '10.20.30.1/32', '2a0e:5::/64'],
   share6: false, lan: 'pause', ahead: true }, 'no IPv6 NAT on wan: not shared, paused');
eq(share.decide({ ...base, wins4: false, masq6: true, grace: false }), { nets: ['10.20.30.0/24', '10.20.30.1/32', '2a0e:5::/64'],
   share6: false, lan: 'resume', ahead: false }, 'mobile data has IPv4: the LAN\'s IPv6 stays on it, the Wi-Fi\'s behind');
eq(share.decide({ ...base, lan6: false, wins4: true, masq6: true, grace: false }), { nets: ['10.20.30.0/24', '10.20.30.1/32',
   '2a0e:5::/64'], share6: false, lan: 'pause', ahead: true }, 'no LAN prefix (mobile data\'s bearer gone): not shared, paused');
eq(share.decide({ ...base, lease4: ['10.20.30.0/24', '10.20.30.2/32'], wins4: true, masq6: true }).nets,
   ['10.20.30.0/24', '10.20.30.2/32', '2a0e:5::/64'], 'the lease\'s networks for wifi-client');

// ---------------------------------------------------------------------------------- the LAN's IPv6: pause, resume
files = [];
check(share.pause(env, 'wifi-client'), 'paused');
eq(files, [share.RECORD + ' (durable)', share.RECORD + ' (durable)'], 'the record first, then with the changes, on the flash');
eq([shared().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'lan', 'ra_lifetime')], ['server', '0'], 'odhcpd sees a server, lifetime 0');
eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime')], ['relay', null], 'nothing committed');
eq([shared().get('dhcp', 'lan', share.MARK), committed().get('dhcp', 'lan', share.MARK)], ['wifi-client', null], 'its mark staged with it');
eq(record(), { by: 'wifi-client', ra: 'relay', ra_lifetime: null, staged_ra: 'server', staged_ra_lifetime: '0', mark: share.MARK,
               changes: { ra: ['server'], ra_lifetime: ['0'] }, theirs: {} },
   'the record, with uci\'s changes of the two as the pause left them');
check(match(fs.readfile(dir + share.RECORD), /^[^\n]*"ra": *"relay"[^\n]*\n$/), 'one line');
check(index(cmds, '/etc/init.d/odhcpd reload') >= 0, 'odhcpd reloaded');
check(!share.pause(env, 'wifi-client'), 'not twice');
// mu300cell-v6's DNS list meanwhile (mu300-uplink-share commit-list): committed alone, the pause still only staged
let before = staged_file('dhcp');
check(share.commit_list(uci, dir + '/config', 'dhcp', 'lan', 'dns', ['2001:db8::53', '2001:db8::54']), 'the DNS list committed');
eq(map(['dns', 'ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), [['2001:db8::53', '2001:db8::54'], 'relay', null, null],
   'the list alone: the pause not committed with it');
eq([staged_file('dhcp'), shared().get('dhcp', 'lan', 'ra')], [before, 'server'], 'the change file as it was: still paused');
check(share.commit_list(uci, dir + '/config', 'dhcp', 'lan', 'dns', []) && committed().get('dhcp', 'lan', 'dns') == null, 'an empty list: none');
check(!share.commit_list(uci, dir + '/config', 'dhcp', 'nosuch', 'dns', ['2001:db8::53']), 'no such section: nothing committed');
check(share.resume(env), 'resumed');
eq([shared().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'lan', 'ra_lifetime'), length(staged() || [])], ['relay', null, 0],
   'as it was, nothing staged');
check(!fs.access(dir + share.RECORD), 'no record left');
// hybrid: odhcpd resolves it to relay under a relaying master, which ignores ra_lifetime - staged as a server too
let c = committed(); c.set('dhcp', 'lan', 'ra', 'hybrid'); c.commit('dhcp');
share.pause(env, 'wifi-client');
eq([shared().get('dhcp', 'lan', 'ra'), record().ra], ['server', 'hybrid'], 'hybrid paused as a server');
share.resume(env);
eq(committed().get('dhcp', 'lan', 'ra'), 'hybrid', 'hybrid back');
// a server LAN: only the lifetime
c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.commit('dhcp');
share.pause(env, 'wifi-client');
eq([record().staged_ra, shared().get('dhcp', 'lan', 'ra_lifetime')], [null, '0'], 'a server: only the lifetime staged');
c = shared(); c.load('dhcp'); c.commit('dhcp');
share.resume(env);
eq(map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), ['server', null, null], 'a server\'s committed pause undone');
// no RA to the LAN: nothing to withdraw
c = committed(); c.set('dhcp', 'lan', 'ra', 'disabled'); c.commit('dhcp');
check(!share.pause(env, 'wifi-client') && !fs.access(dir + share.RECORD), 'no RA to the LAN: no pause');
c = committed(); c.set('dhcp', 'lan', 'ra', 'relay'); c.commit('dhcp');
// the user changes the LAN during the pause in LuCI (its own session: the staging unseen) or by hand - their choice
// stays, the pause's own values too (server alone, or the very pair it staged), also after a reboot (the staging gone)
for (let pair in [['disabled', '1800'], ['server', null], ['server', '0']]) for (let reboot in [false, true]) {
    configure();
    share.pause(env, 'wifi-client');
    c = committed(); c.set('dhcp', 'lan', 'ra', pair[0]); if (pair[1]) c.set('dhcp', 'lan', 'ra_lifetime', pair[1]); c.commit('dhcp');
    if (reboot) fs.unlink(UCI + '/dhcp');
    share.resume(env);
    eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime'), length(staged() || [])], [...pair, 0],
       sprintf('the user\'s %J during the pause stays%s', pair, reboot ? ' (a reboot meanwhile)' : ''));
}
// a pair of the user's own committed with uci's change files (the pause's mark with it): theirs, the mark goes
configure();
share.pause(env, 'wifi-client');
c = shared(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_lifetime', '1800'); c.commit('dhcp');
eq(committed().get('dhcp', 'lan', share.MARK), 'wifi-client', 'the mark committed with the change files');
share.resume(env);
eq(map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), ['server', '1800', null],
   'the user\'s pair in a commit of the change files stays, the mark goes');
// an ra of the user's own alone in such a commit (uci set, uci commit): theirs stays, the pause's lifetime goes (left in
// the flash, it would take effect whenever odhcpd serves the LAN); the LAN's own lifetime comes back
for (let t in [['relay', null], ['hybrid', null], ['disabled', null], ['relay', '600']]) {
    configure();
    if (t[1]) { c = committed(); c.set('dhcp', 'lan', 'ra_lifetime', t[1]); c.commit('dhcp'); }
    share.pause(env, 'wifi-client');
    c = shared(); c.set('dhcp', 'lan', 'ra', t[0]); c.commit('dhcp');
    eq(map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), [t[0], '0', 'wifi-client'],
       'the pause\'s lifetime and mark committed with ra ' + t[0]);
    share.resume(env);
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), length(staged() || [])], [...t, null, 0],
       sprintf('the user\'s ra %s stays, the lifetime is the LAN\'s own (%J)', t[0], t[1]));
}
// an unrelated commit of the change files during the pause (the pause and its mark go along), then LuCI's ra (its
// session sees that commit): the user's ra and the unrelated change stay, the pause's lifetime and mark go
configure();
share.pause(env, 'wifi-client');
c = shared(); c.set('dhcp', 'lan', 'leasetime', '12h'); c.commit('dhcp');
c = committed(); c.set('dhcp', 'lan', 'ra', 'relay'); c.commit('dhcp');
share.resume(env);
eq([...map(['ra', 'ra_lifetime', share.MARK, 'leasetime'], k => committed().get('dhcp', 'lan', k)), length(staged() || [])],
   ['relay', null, null, '12h', 0], 'LuCI\'s ra after an unrelated commit of the change files: the pause\'s lifetime gone');
// the pause committed by a cursor with a save directory of its own (libuci applies /tmp/.uci and flushes only its
// own): undone, the staging reverted
configure();
share.pause(env, 'wifi-client');
c = cursor(dir + '/config', dir + '/var/other'); c.load('dhcp'); c.commit('dhcp');
eq([committed().get('dhcp', 'lan', 'ra'), length(staged().dhcp)], ['server', 3], 'committed, and still staged');
share.resume(env);
eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), length(staged() || [])], ['relay', null, null, 0],
   'undone, nothing staged');
// a commit that fails keeps the record: the next resume undoes it
configure();
share.pause(env, 'wifi-client');
c = shared(); c.load('dhcp'); c.commit('dhcp');
refuse_commit = true;
check(!share.resume(env) && fs.access(dir + share.RECORD), 'not undone: the record kept');
refuse_commit = false;
check(share.resume(env) && !fs.access(dir + share.RECORD), 'resumed at the next one');
eq(map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), ['relay', null, null], 'and undone');
// with someone's changes staged after that commit - ra hybrid, or hybrid then server; ra_lifetime 1800, or 1800 then 0
// (their last equal to the committed pause's own value): while the undo fails nothing is reverted or staged (the
// committed pause keeps odhcpd at its values anyway; a set to a value still committed would stage nothing), and their
// last change is theirs at the next resume
for (let t in [['ra', ['hybrid']], ['ra', ['hybrid', 'server']], ['ra_lifetime', ['1800']], ['ra_lifetime', ['1800', '0']]]) {
    let what = sprintf('the pause committed, %s staged as %J', t[0], t[1]);
    configure();
    c = committed(); c.set('dhcp', 'lan', 'ra_lifetime', '600'); c.commit('dhcp');
    share.pause(env, 'wifi-client');
    c = shared(); c.load('dhcp'); c.commit('dhcp');
    for (let v in t[1]) { c = shared(); c.set('dhcp', 'lan', t[0], v); c.save('dhcp'); }
    before = staged_file('dhcp');
    refuse_commit = true;
    check(!share.resume(env) && fs.access(dir + share.RECORD), what + ': not undone, the record kept');
    eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime'), staged_file('dhcp')], ['server', '0', before],
       what + ': nothing reverted or staged while the undo fails');
    refuse_commit = false;
    check(share.resume(env) && !fs.access(dir + share.RECORD), what + ': resumed at the next one');
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), staged().dhcp],
       ['relay', '600', null, [['set', 'lan', t[0], t[1][-1]]]], what + ': undone, their last change staged');
}
// the cost of that, accepted: the pause committed from a save directory of its own (so still staged too), then LuCI's
// ra relay or ra_lifetime 1800 committed over it - while the undo fails the pause's staging stays over their value
// (odhcpd keeps server, 0), and the next resume keeps their value (with the committed server under their own lifetime)
for (let t in [['ra', 'relay', ['relay', '600']], ['ra_lifetime', '1800', ['server', '1800']]]) {
    let what = sprintf('the pause committed and still staged, LuCI\'s %s %s', t[0], t[1]);
    configure();
    c = committed(); c.set('dhcp', 'lan', 'ra_lifetime', '600'); c.commit('dhcp');
    share.pause(env, 'wifi-client');
    c = cursor(dir + '/config', dir + '/var/other'); c.load('dhcp'); c.commit('dhcp');
    c = committed(); c.set('dhcp', 'lan', t[0], t[1]); c.commit('dhcp');
    before = staged_file('dhcp');
    refuse_commit = true;
    check(!share.resume(env) && fs.access(dir + share.RECORD), what + ': not undone, the record kept');
    eq([committed().get('dhcp', 'lan', t[0]), shared().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'lan', 'ra_lifetime'),
        length(staged().dhcp), staged_file('dhcp')], [t[1], 'server', '0', 3, before],
       what + ': while the undo fails the staged pause stays over their committed value');
    refuse_commit = false;
    check(share.resume(env) && !fs.access(dir + share.RECORD), what + ': resumed at the next one');
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => shared().get('dhcp', 'lan', k)), length(staged() || [])], [...t[2], null, 0],
       what + ': their value kept, nothing staged');
}
// someone's change that differs from what odhcpd sees while the undo fails (in the cases above theirs is empty, or a
// set of the value shown, which stages nothing): staged before the pause, which a commit from a save directory of its
// own takes along under the pause's values (and leaves staged); or two staged after a plain commit, under a record
// without the changes (the record with them not written), the last the pause's own value, which such a record takes
// for the pause's - theirs is the one before. Nothing is staged over the pause then: staged again, theirs would take
// effect while the undo has failed (hybrid relays the carrier's router lifetime, 1800 is one). The next resume gives
// dhcp.lan's own back with theirs, as it does without the failure: committed where that commit took it along, else
// staged again. (T: when, the key, their changes, dhcp.lan's committed ra and ra_lifetime after it, what stays staged)
for (let t in [['before', 'ra', ['hybrid'], ['hybrid', '600'], null], ['before', 'ra_lifetime', ['1800'], ['relay', '1800'], null],
               ['after', 'ra', ['hybrid', 'server'], ['relay', '600'], [['set', 'lan', 'ra', 'hybrid']]],
               ['after', 'ra_lifetime', ['1800', '0'], ['relay', '600'], [['set', 'lan', 'ra_lifetime', '1800']]]]) {
    let what = sprintf('%s %J staged %s', t[1], t[2], t[0] == 'before' ? 'before the pause, committed from a save directory'
                                                                       : 'after a plain commit, a record without the changes');
    configure();
    c = committed(); c.set('dhcp', 'lan', 'ra_lifetime', '600'); c.commit('dhcp');
    let stage = function() { for (let v in t[2]) { c = shared(); c.set('dhcp', 'lan', t[1], v); c.save('dhcp'); } };
    if (t[0] == 'before') {
        stage();
        check(share.pause(env, 'wifi-client'), what + ': paused');
        c = cursor(dir + '/config', dir + '/var/other'); c.load('dhcp'); c.commit('dhcp');
    } else {
        on_write = function(path) { if (path == share.RECORD) on_write = path2 => path2 != share.RECORD; };
        check(share.pause(env, 'wifi-client') && !('changes' in record()), what + ': paused, no changes recorded');
        on_write = null;
        c = shared(); c.load('dhcp'); c.commit('dhcp');
        stage();
    }
    eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime'), shared().get('dhcp', 'lan', 'ra'),
        shared().get('dhcp', 'lan', 'ra_lifetime'), share.own(env, record())[t[1]]], ['server', '0', 'server', '0', t[2][0]],
       what + ': the pause committed and in effect, theirs another value');
    before = staged_file('dhcp');
    refuse_commit = true;
    check(!share.resume(env) && fs.access(dir + share.RECORD), what + ': not undone, the record kept');
    eq([shared().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'lan', 'ra_lifetime'), staged_file('dhcp')], ['server', '0', before],
       what + ': nothing staged over the pause while the undo fails');
    refuse_commit = false;
    check(share.resume(env) && !fs.access(dir + share.RECORD), what + ': resumed at the next one');
    let seen = [...t[3]];
    seen[t[1] == 'ra' ? 0 : 1] = t[2][0];
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k)),
        staged().dhcp], [...t[3], null, ...seen, t[4]], what + ': undone, theirs');
}
// a record from before the mark: committed values taken for the pause's by the same rule (its lifetime goes, its ra
// only with the whole pair)
for (let t in [[['server', '0'], ['relay', null]], [['server', null], ['server', null]], [['hybrid', '0'], ['hybrid', null]]]) {
    let pair = t[0];
    configure();
    c = committed(); c.set('dhcp', 'lan', 'ra', pair[0]); if (pair[1]) c.set('dhcp', 'lan', 'ra_lifetime', pair[1]); c.commit('dhcp');
    fs.writefile(dir + share.RECORD, '{ "by": "wifi-client", "ra": "relay", "ra_lifetime": null, "staged_ra": "server", "staged_ra_lifetime": "0" }\n');
    share.resume(env);
    eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime')], t[1],
       sprintf('a record from before the mark, %J committed', pair));
}
configure();
// someone commits the pause itself (a CLI commit of the shared change files): undone, and nothing else committed
share.pause(env, 'wifi-client');
c = shared(); c.load('dhcp'); c.commit('dhcp');
c = shared(); c.set('dhcp', 'lan', 'dns', '2001:db8::53'); c.list_append('dhcp', 'lan', 'dhcp_option', '6,192.0.2.53'); c.save('dhcp');
before = staged_file('dhcp');   // another editor's pending changes
eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime')], ['server', '0'], 'the pause committed');
share.resume(env);
eq(map(['ra', 'ra_lifetime', share.MARK, 'dns', 'dhcp_option'], k => committed().get('dhcp', 'lan', k)), ['relay', null, null, null, null],
   'the committed pause undone; the other changes not committed');
eq([staged_file('dhcp'), shared().get('dhcp', 'lan', 'dns'), shared().get('dhcp', 'lan', 'dhcp_option')], [before, '2001:db8::53', ['6,192.0.2.53']],
   'the other changes still pending, once');
// (the uci module's revert needs the package loaded in the cursor: on a fresh one it fails, "Entry not found", and
// reverts nothing)
c = shared(); c.load('dhcp');
check(c.revert('dhcp') && staged_file('dhcp') == '', 'the other editor\'s changes reverted');
// a record a power loss left empty or cut: only the staged values reverted, nothing deleted or committed
for (let text in ['', '{"ra":"rel', '{"ra":"bogus","staged_ra":"server"}']) {
    configure();
    c = shared(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_lifetime', '0'); c.save('dhcp');
    fs.writefile(dir + share.RECORD, text);
    check(share.resume(env), 'resumed from a bad record: ' + text);
    eq([committed().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'lan', 'ra_lifetime')],
       ['relay', 'relay', null], 'a bad record (' + text + '): staged values reverted, dhcp.lan kept');
    check(!fs.access(dir + share.RECORD), 'the bad record gone');
}
// one without dhcp.lan's own values, after someone committed the pause: what is committed stays (nothing to restore)
configure();
c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_lifetime', '0'); c.commit('dhcp');
fs.writefile(dir + share.RECORD, '{ "by": "wifi-client", "staged_ra": "server", "staged_ra_lifetime": "0" }\n');
share.resume(env);
eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime')], ['server', '0'],
   'a record without dhcp.lan\'s values deletes nothing');
// someone commits an ra of their own over the pause with the change files (uci set ra relay, uci commit: the pause's
// lifetime and mark go along): relay passes the carrier's router lifetime on, so nothing is paused any more - the pause
// no longer holds and is staged again, its record with dhcp.lan's own lifetime (not the committed 0), which the resume
// gives back
for (let t in [['relay', null], ['hybrid', null], ['relay', '600']]) {
    configure();
    if (t[1]) { c = committed(); c.set('dhcp', 'lan', 'ra_lifetime', t[1]); c.commit('dhcp'); }
    share.pause(env, 'wifi-client');
    c = shared(); c.set('dhcp', 'lan', 'ra', t[0]); c.commit('dhcp');
    check(share.pause(env, 'wifi-client'), sprintf('ra %s committed over the pause: paused again', t[0]));
    eq([record().ra, record().ra_lifetime, ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k))], [...t, 'server', '0'],
       sprintf('ra %s committed over the pause: the record has dhcp.lan\'s own, odhcpd a server with lifetime 0', t[0]));
    check(share.held(env) && share.lan_mode(env) == t[0] && !share.pause(env, 'wifi-client'), 'held, the user\'s ra the LAN\'s mode');
    share.resume(env);
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), length(staged() || [])], [...t, null, 0],
       sprintf('ra %s committed over the pause: theirs back, with the LAN\'s own lifetime (%J)', t[0], t[1]));
}
// the staging reverted (uci revert dhcp), then LuCI's server/NAT6 mode (a commit by the file's path, its session never
// sees the staging): the user's server is the staged ra, but not the pause's - no longer held, paused again over it,
// from dhcp.lan's own (a server: its lifetime alone staged), and the resume keeps the user's settings
configure();
share.pause(env, 'wifi-client');
fs.writefile(UCI + '/dhcp', '');
c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_default', '1'); c.commit('dhcp');
check(share.pause(env, 'wifi-client'), 'reverted, then LuCI\'s server: paused again');
eq(record(), { by: 'wifi-client', ra: 'server', ra_lifetime: null, staged_ra: null, staged_ra_lifetime: '0', mark: share.MARK,
               changes: { ra: [], ra_lifetime: ['0'] }, theirs: {} },
   'reverted, then LuCI\'s server: the record has the user\'s server');
eq(map(['ra', 'ra_lifetime', share.MARK, 'ra_default'], k => shared().get('dhcp', 'lan', k)), ['server', '0', 'wifi-client', '1'],
   'reverted, then LuCI\'s server: odhcpd sees it with lifetime 0');
check(share.held(env) && share.lan_mode(env) == 'server' && !share.pause(env, 'wifi-client'), 'held, the user\'s server the LAN\'s mode');
share.resume(env);
eq([...map(['ra', 'ra_lifetime', 'ra_default', share.MARK], k => committed().get('dhcp', 'lan', k)), length(staged() || [])],
   ['server', null, '1', null, 0], 'reverted, then LuCI\'s server: theirs after the resume');
// LuCI's server committed while the pause holds (what it staged in effect): the LAN's mode is the user's at once (the
// record's is what dhcp.lan had when the pause began), no new pause, and the resume keeps it
configure();
share.pause(env, 'wifi-client');
c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_default', '1'); c.commit('dhcp');
eq([share.lan_mode(env), share.held(env), share.pause(env, 'wifi-client'), record().ra], ['server', true, false, 'relay'],
   'LuCI\'s server during the pause: the user\'s mode, the pause held');
share.resume(env);
eq([...map(['ra', 'ra_lifetime', 'ra_default', share.MARK], k => committed().get('dhcp', 'lan', k)), length(staged() || [])],
   ['server', null, '1', null, 0], 'LuCI\'s server during the pause: theirs after the resume');
// held, own, lan_mode: the pause holds while it is in effect where odhcpd reads dhcp.lan - a server (the ra it
// staged, or a server LAN's own, over which it stages none) with the lifetime it staged; dhcp.lan's own (what resume
// gives back) is someone else's last staged change of a key where there is one (theirs), else what is committed - the
// record's value only where a committed pause (its mark committed, or a record from before the mark) left the value it
// staged, its ra only with the whole pair; the LAN's mode is that while a pause is recorded, what odhcpd sees otherwise
configure();
c = shared(); c.set('dhcp', 'lan', 'ra', 'server'); c.save('dhcp');
eq([share.held(env), share.lan_mode(env)], [false, 'server'], 'no record: not held, the mode odhcpd sees (a staged one too)');
fs.writefile(UCI + '/dhcp', '');
share.pause(env, 'wifi-client');
eq([share.held(env), share.lan_mode(env), share.own(env, record())], [true, 'relay', { ra: 'relay', ra_lifetime: null }],
   'paused: held, dhcp.lan\'s own (not the staged server)');
c = shared(); c.load('dhcp'); c.commit('dhcp');
eq([share.held(env), share.lan_mode(env), share.own(env, record())], [true, 'relay', { ra: 'relay', ra_lifetime: null }],
   'the pause committed with the change files: held, the record\'s own');
share.resume(env);
// a record that is not one: no pause, and what is committed is the mode (what resume leaves)
c = shared(); c.set('dhcp', 'lan', 'ra', 'server'); c.save('dhcp');
fs.writefile(dir + share.RECORD, '{"ra":"rel');
eq([share.held(env), share.lan_mode(env), share.pause(env, 'wifi-client')], [false, 'relay', false], 'a cut record');
share.resume(env);
// a server LAN's pause (its lifetime alone staged) under an ra of someone's own - LuCI's relay or hybrid (committed by
// the file's path: the staging stays), one committed with the change files (the pause's lifetime and mark go along),
// or one only staged: odhcpd relays, which passes the carrier's router lifetime on, so the pause no longer holds - a
// server staged over it, the record with dhcp.lan's own (the user's ra, committed or staged), held after it and no new
// pause, and dhcp.lan's own after the resume (a staged ra staged again, the committed server under it)
for (let t in [['relay', 'luci'], ['hybrid', 'luci'], ['relay', 'cli'], ['hybrid', 'cli'], ['relay', 'staged']]) {
    let what = sprintf('%s %s over a server LAN\'s pause', t[1], t[0]), mine = t[0], only = t[1] == 'staged';
    configure();
    c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_default', '1'); c.commit('dhcp');
    share.pause(env, 'wifi-client');
    eq([record().staged_ra, shared().get('dhcp', 'lan', 'ra_lifetime'), share.held(env)], [null, '0', true], what + ': paused, held');
    if (t[1] == 'luci') { c = committed(); c.set('dhcp', 'lan', 'ra', t[0]); c.commit('dhcp'); }
    else { c = shared(); c.set('dhcp', 'lan', 'ra', t[0]); if (t[1] == 'cli') c.commit('dhcp'); else c.save('dhcp'); }
    eq([...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k)), share.held(env)], [t[0], '0', false],
       what + ': odhcpd relays (its lifetime 0 does nothing), not held');
    check(share.pause(env, 'wifi-client'), what + ': paused again');
    eq([record().ra, record().ra_lifetime, record().staged_ra, ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k))],
       [mine, null, 'server', 'server', '0'], what + ': a server staged over it, the record with dhcp.lan\'s own');
    eq([share.held(env), share.lan_mode(env), share.pause(env, 'wifi-client')], [true, mine, false], what + ': held, no new pause');
    share.resume(env);
    eq([...map(['ra', 'ra_lifetime', 'ra_default', share.MARK], k => committed().get('dhcp', 'lan', k)), shared().get('dhcp', 'lan', 'ra'),
        staged().dhcp], [only ? 'server' : mine, null, '1', null, mine, only ? [['set', 'lan', 'ra', mine]] : null],
       what + ': dhcp.lan\'s own after the resume');
}
// a server LAN's ra renamed during its pause (uci rename: no value of anyone's, and odhcpd sees no ra): a server staged
// over it by what odhcpd sees, held
configure();
c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.commit('dhcp');
share.pause(env, 'wifi-client');
c = shared(); c.rename('dhcp', 'lan', 'ra', 'ra_was'); c.save('dhcp');
eq([shared().get('dhcp', 'lan', 'ra'), share.held(env)], [null, false], 'a server LAN\'s ra renamed during the pause: not held');
check(share.pause(env, 'wifi-client') && share.held(env) && record().ra == 'server' && record().staged_ra == 'server',
      'a server LAN\'s ra renamed during the pause: a server staged over it, held');
share.resume(env);
// one staged value reverted, the other still staged: no longer held, staged again - with a server wherever dhcp.lan's
// own ra is none, also where the shared view still shows the pause's (only its lifetime reverted, or replaced by
// someone's own): committed with the change files after that, the resume gives the LAN's relay back
for (let k in ['ra', 'ra_lifetime', '1800']) for (let commit in [false, true]) {
    let what = (k == '1800' ? 'ra_lifetime 1800 staged' : k + ' reverted') + (commit ? ', committed' : '');
    configure();
    share.pause(env, 'wifi-client');
    if (k == '1800') { c = shared(); c.set('dhcp', 'lan', 'ra_lifetime', '1800'); c.save('dhcp'); }
    else env.exec('uci -q revert dhcp.lan.' + k);
    check(!share.held(env), what + ': no longer held');
    check(share.pause(env, 'wifi-client') && share.held(env), what + ': staged again');
    eq([record().staged_ra, ...map(['ra', 'ra_lifetime'], x => shared().get('dhcp', 'lan', x))], ['server', 'server', '0'],
       what + ': odhcpd sees the pause again, its server staged');
    // (its own only where a set changes the value there: the server still staged, or the lifetime 0)
    eq([record().changes, record().theirs], k == '1800' ? [{ ra: ['server'], ra_lifetime: ['0', '1800', '0'] }, { ra_lifetime: '1800' }]
                                                         : [{ ra: ['server'], ra_lifetime: ['0'] }, {}],
       what + ': the changes as the pause left them, and theirs');
    if (commit) { c = shared(); c.load('dhcp'); c.commit('dhcp'); }
    share.resume(env);
    eq([...map(['ra', 'ra_lifetime', share.MARK], x => committed().get('dhcp', 'lan', x)), shared().get('dhcp', 'lan', 'ra_lifetime')],
       ['relay', k == '1800' && commit ? '1800' : null, null, k == '1800' ? '1800' : null], what + ': resumed, the LAN\'s relay');
}
// a value of someone's own staged with uci set or delete during the pause, over what it staged, before a decision (a
// commit of the change files later takes it along with the pause): no longer held, made anew with their value and
// staged again - after a commit their value is committed, without one it is still staged (the resume stages it again
// after its revert), in both cases what dhcp.lan has after the resume; the LAN's mode is theirs meanwhile. Also when
// the resume comes before a decision, and for a value staged before the pause began.
for (let t in [['relay', null, 'ra', 'hybrid'], ['server', null, 'ra', 'relay'], ['server', null, 'ra', 'hybrid'],
               ['server', null, 'ra_lifetime', '1800'], ['relay', null, 'ra_lifetime', '1800'], ['relay', '600', 'ra_lifetime', null]])
    for (let how in ['decision, commit', 'decision', 'no decision', 'before the pause']) {
        let what = sprintf('%s LAN%s, %s %s staged (%s)', t[0], t[1] ? ' with lifetime ' + t[1] : '', t[2], t[3] ?? 'deleted', how);
        configure();
        c = committed(); c.set('dhcp', 'lan', 'ra', t[0]); if (t[1]) c.set('dhcp', 'lan', 'ra_lifetime', t[1]); c.commit('dhcp');
        // (their change as uci recorded it)
        let mine = null, theirs = function() {
            c = shared(); if (t[3] != null) c.set('dhcp', 'lan', t[2], t[3]); else c.delete('dhcp', 'lan', t[2]); c.save('dhcp');
            mine = shared().changes('dhcp').dhcp[-1];
        };
        if (how == 'before the pause') theirs();
        check(share.pause(env, 'wifi-client'), what + ': paused');
        if (how != 'before the pause') theirs();
        let own = [t[0], t[1]], want = [...own];
        want[t[2] == 'ra' ? 0 : 1] = t[3];
        if (index(how, 'decision') == 0) {
            check(!share.held(env) && share.pause(env, 'wifi-client'), what + ': no longer held, paused again');
            eq([record()[t[2]], ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k))], [t[3], 'server', '0'],
               what + ': the record has their value, odhcpd the pause');
        }
        if (how != 'no decision') eq(share.lan_mode(env), want[0], what + ': the LAN\'s mode while paused');
        if (how == 'decision, commit') { c = shared(); c.load('dhcp'); c.commit('dhcp'); }
        check(share.resume(env) && !fs.access(dir + share.RECORD), what + ': resumed');
        eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k)),
            staged().dhcp], [...(how == 'decision, commit' ? want : own), null, ...want, how == 'decision, commit' ? null : [mine]],
           what + ': theirs after the resume, committed as they did, staged as they did');
    }
// the pause committed with the change files first, then a value of someone's own staged, a decision and the resume: what
// the commit took of the pause is undone at that decision (the new record's values stand over dhcp.lan's own alone),
// and their staged value stays staged, not committed; such a commit undone again after it (their value committed too)
for (let twice in [false, true]) {
    let what = 'the pause committed, then hybrid staged' + (twice ? ', committed, relay staged' : '');
    configure();
    share.pause(env, 'wifi-client');
    c = shared(); c.load('dhcp'); c.commit('dhcp');
    c = shared(); c.set('dhcp', 'lan', 'ra', 'hybrid'); c.save('dhcp');
    check(share.pause(env, 'wifi-client'), what + ': paused again');
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), record().ra, share.lan_mode(env)],
       ['relay', null, null, 'hybrid', 'hybrid'], what + ': the committed pause undone, the record has their hybrid');
    if (twice) {
        c = shared(); c.load('dhcp'); c.commit('dhcp');
        c = shared(); c.set('dhcp', 'lan', 'ra', 'relay'); c.save('dhcp');
        check(share.pause(env, 'wifi-client'), what + ': paused again');
    }
    share.resume(env);
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), shared().get('dhcp', 'lan', 'ra'), staged().dhcp],
       [twice ? 'hybrid' : 'relay', null, null, twice ? 'relay' : 'hybrid', [['set', 'lan', 'ra', twice ? 'relay' : 'hybrid']]],
       what + ': resumed, as committed and staged');
}
// that undo's commit failing: no new pause (the record kept, nothing staged over it), made at the next decision
configure();
share.pause(env, 'wifi-client');
c = shared(); c.load('dhcp'); c.commit('dhcp');
c = shared(); c.set('dhcp', 'lan', 'ra', 'hybrid'); c.save('dhcp');
before = staged_file('dhcp');
refuse_commit = true;
check(!share.pause(env, 'wifi-client') && record().ra == 'relay' && staged_file('dhcp') == before, 'the undo not committed: no new pause');
refuse_commit = false;
check(share.pause(env, 'wifi-client') && share.held(env) && record().ra == 'hybrid', 'made at the next decision');
share.resume(env);
eq([committed().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'lan', 'ra')], ['relay', 'hybrid'], 'and resumed');

// theirs is their last change of each key, whatever its value, after what the pause staged: uci set hybrid, then
// server, with no decision in between (both after the pause's own, which uci only appends to) - the server is theirs,
// staged again after the resume, not the hybrid they replaced; a decision after them changes nothing (held, or made
// anew with their last). Two changes on a server LAN (whose pause stages no ra): their last.
let set_lan = function(k, v) { let x = shared(); if (v != null) x.set('dhcp', 'lan', k, v); else x.delete('dhcp', 'lan', k); x.save('dhcp'); };
for (let t in [['relay', 'ra', ['hybrid', 'server']], ['relay', 'ra_lifetime', ['1800', '0']], ['server', 'ra', ['hybrid', 'relay']],
               ['relay', 'ra', ['hybrid', null]]])
    for (let decision in [false, true]) {
        let last = t[2][-1], what = sprintf('a %s LAN paused, %s staged as %J%s', t[0], t[1], t[2], decision ? ', a decision' : '');
        configure();
        c = committed(); c.set('dhcp', 'lan', 'ra', t[0]); c.commit('dhcp');
        share.pause(env, 'wifi-client');
        for (let v in t[2]) set_lan(t[1], v);
        if (decision) share.pause(env, 'wifi-client');
        if (t[1] == 'ra') eq(share.lan_mode(env), last, what + ': the LAN\'s mode is their last');
        check(share.resume(env), what + ': resumed');
        let want = { ra: t[0], ra_lifetime: null };
        want[t[1]] = last;
        eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime'),
            ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k)), staged().dhcp],
           [t[0], null, want.ra, want.ra_lifetime, [last != null ? ['set', 'lan', t[1], last] : ['remove', 'lan', t[1]]]],
           what + ': their last change staged again');
    }
// another section's ra staged during the pause is none of dhcp.lan's
configure();
fs.writefile(dir + '/config/dhcp', "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n\nconfig dhcp 'wan'\n\toption interface 'wan'\n\toption ra 'relay'\n");
share.pause(env, 'wifi-client');
c = shared(); c.set('dhcp', 'wan', 'ra', 'disabled'); c.save('dhcp');
eq([share.held(env), share.lan_mode(env)], [true, 'relay'], 'dhcp.wan\'s ra staged during the pause: held, the LAN\'s relay');
share.resume(env);
eq([shared().get('dhcp', 'lan', 'ra'), shared().get('dhcp', 'wan', 'ra'), staged().dhcp], ['relay', 'disabled', [['set', 'wan', 'ra', 'disabled']]],
   'dhcp.wan\'s ra staged during the pause: still staged, dhcp.lan\'s relay back');
// a server or a lifetime 0 of someone's own staged before the pause began (every change there is theirs; their last,
// also after another one): staged again after the resume, as they staged it - unless a reboot or their revert of the
// key took it before the resume (the change files no longer begin with the ones recorded): then nothing is theirs
for (let t in [['relay', null, 'ra', ['server']], ['relay', '600', 'ra_lifetime', ['0']], ['relay', null, 'ra', ['hybrid', 'server']],
               ['relay', '600', 'ra_lifetime', ['1800', '900']]])
    for (let how in ['', 'reboot', 'revert']) {
        let last = t[3][-1], what = sprintf('a %s LAN%s, %s %J staged before the pause%s', t[0], t[1] ? ' with lifetime ' + t[1] : '', t[2],
                                            t[3], how ? ', then a ' + how : '');
        configure();
        c = committed(); c.set('dhcp', 'lan', 'ra', t[0]); if (t[1]) c.set('dhcp', 'lan', 'ra_lifetime', t[1]); c.commit('dhcp');
        for (let v in t[3]) set_lan(t[2], v);
        check(share.pause(env, 'wifi-client') && share.held(env), what + ': paused, held');
        let theirs = {};
        theirs[t[2]] = last;
        eq(record().theirs, theirs, what + ': theirs in the record');
        if (t[2] == 'ra') eq(share.lan_mode(env), last, what + ': the LAN\'s mode');
        if (how == 'reboot') fs.unlink(UCI + '/dhcp');
        else if (how == 'revert') env.exec('uci -q revert dhcp.lan.' + t[2]);
        check(share.resume(env), what + ': resumed');
        eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime'), staged().dhcp],
           [t[0], t[1], how ? null : [['set', 'lan', t[2], last]]], what + (how ? ': nothing staged' : ': staged again'));
    }
// what the pause staged taken - committed with the change files, a reboot, or its ra reverted alone (uci revert takes
// every change of a key) - then hybrid and server of someone's own: every change of ra there is theirs, their server
// staged after the resume
for (let how in ['commit', 'reboot', 'revert']) {
    let what = sprintf('the pause\'s staging taken (%s), then hybrid and server staged', how);
    configure();
    share.pause(env, 'wifi-client');
    if (how == 'commit') { c = shared(); c.load('dhcp'); c.commit('dhcp'); }
    else if (how == 'reboot') fs.unlink(UCI + '/dhcp');
    else env.exec('uci -q revert dhcp.lan.ra');
    set_lan('ra', 'hybrid'); set_lan('ra', 'server');
    eq(share.lan_mode(env), 'server', what + ': the LAN\'s mode is their server');
    check(share.resume(env), what + ': resumed');
    eq([...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), shared().get('dhcp', 'lan', 'ra'), staged().dhcp],
       ['relay', null, null, 'server', [['set', 'lan', 'ra', 'server']]], what + ': their server staged');
}
// someone's change saved while the pause stages its own (between its view and its save): the change files do not begin
// with the ones foreseen - no changes recorded, and a set to the pause's own value is the pause's (their hybrid theirs,
// the pause's server not; their lifetime 1800 theirs, the pause's 0 not); likewise when the record with them cannot be
// written
for (let how in ['saved meanwhile', 'not written']) for (let kv in [['ra', 'hybrid'], ['ra_lifetime', '1800']]) {
    let what = sprintf('%s=%s %s', kv[0], kv[1], how);
    configure();
    on_write = how == 'saved meanwhile' ? function(path) { if (path == share.RECORD) set_lan(kv[0], kv[1]); }
                                        : function(path) { if (path == share.RECORD) on_write = path2 => path2 != share.RECORD; };
    check(share.pause(env, 'wifi-client') && share.held(env), what + ': paused, held');
    on_write = null;
    check(!('changes' in record()) && !('theirs' in record()), what + ': no changes recorded');
    if (how == 'not written') set_lan(kv[0], kv[1]);
    if (kv[0] == 'ra') eq(share.lan_mode(env), 'hybrid', what + ': the LAN\'s mode is their hybrid');
    check(share.resume(env), what + ': resumed');
    eq([committed().get('dhcp', 'lan', 'ra'), committed().get('dhcp', 'lan', 'ra_lifetime'), shared().get('dhcp', 'lan', kv[0]), staged().dhcp],
       ['relay', null, kv[1], [['set', 'lan', kv[0], kv[1]]]], what + ': theirs staged, not the pause\'s own value');
}
// a record from before the changes were recorded: their last change that is not the pause's own value
configure();
c = shared(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_lifetime', '0'); c.set('dhcp', 'lan', share.MARK, 'wifi-client'); c.save('dhcp');
set_lan('ra', 'hybrid'); set_lan('ra_lifetime', '1800'); set_lan('ra_lifetime', '600');
fs.writefile(dir + share.RECORD, '{ "by": "wifi-client", "ra": "relay", "ra_lifetime": null, "staged_ra": "server", "staged_ra_lifetime": "0", "mark": "mu300_lan6_pause" }\n');
check(share.resume(env), 'a record without the changes: resumed');
eq([committed().get('dhcp', 'lan', 'ra'), ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k))], ['relay', 'hybrid', '600'],
   'a record without the changes: their last values that are not the pause\'s staged again');

// ----------------------------------------------------------------------------------------------- register, withdraw
configure();
check(share.register(env, P, 'wlan0', [], false), 'registered');
eq(zone_devices(), ['wlan0'], 'wlan0 in the wan zone');
check(fs.access(dir + P.zone), 'recorded as added');
eq(length(rules_of()), 6, 'six rules');
check(share.register_lease(env, P, 'wlan0', ['10.20.30.0/24', '10.20.30.1/32'], false), 'the lease\'s networks');
eq(set_of(P.set), [...share.PRIVATE4, '10.20.30.0/24', '10.20.30.1/32'], 'the lease\'s subnet and router denied');
check(index(cmds, "nft get element inet fw4 mu300_wifi_client_deny '{ 10.20.30.0/24 }'") >= 0, 'checked in fw4\'s live set');
eq(json(fs.readfile(dir + P.state)), { dev: 'wlan0', nets: ['10.20.30.0/24', '10.20.30.1/32'], share6: false, nets6: [] }, 'remembered');
// the daemon found IPv6: a later lease keeps it
fs.writefile(dir + P.state, sprintf('%J', { dev: 'wlan0', nets: [], share6: true, nets6: ['2a0e:5::/64'] }));
share.register_lease(env, P, 'wlan0', ['192.0.2.0/24'], false);
eq([set_of(P.set6), rules_of()[5].ipset], [[...share.SPECIAL6, '2a0e:5::/64'], P.set6], 'a new lease keeps the IPv6 the daemon found');
refuse = true;
check(!share.register_lease(env, P, 'wlan0', ['198.51.100.0/24'], false), 'fw4 refused: not registered');
refuse = false;
// fw4 not loaded: only a join starts it
loaded4 = false;
check(!share.register(env, P, 'wlan0', [], false) && index(cmds, '/etc/init.d/firewall start') < 0, 'a stopped firewall stays stopped');
share.register(env, P, 'wlan0', [], false, true);
check(index(cmds, '/etc/init.d/firewall start') >= 0, 'a join starts it');
loaded4 = true;
cmds = [];
check(share.withdraw(env, P, 'wlan0'), 'withdrawn');
check(data == null && !length(zone_devices()) && !fs.access(dir + P.zone) && !fs.access(dir + P.state), 'rules, zone entry and record gone');
eq(filter(cmds, x => match(x, /^(fw4|nft delete)/)), ['fw4 -q reload', 'nft delete set inet fw4 ' + P.set, 'nft delete set inet fw4 ' + P.set6],
   'one reload for both, then the sets it leaves');
// an entry the user made stays theirs
c = committed(); c.set('firewall', 'wan', 'device', ['wlan0']); c.commit('firewall');
share.register(env, P, 'wlan0', [], false);
check(!fs.access(dir + P.zone), 'not recorded: the user\'s');
share.withdraw(env, P, 'wlan0');
eq(zone_devices(), ['wlan0'], 'the user\'s entry stays');
// another editor's staged firewall changes (uci add_list/set without a commit) stay staged and uncommitted - and are
// not doubled: the entry is committed alone, and recorded first, on the flash
configure();
c = shared(); c.list_append('firewall', 'wan', 'device', 'foo'); c.set('firewall', 'wan', 'input', 'ACCEPT'); c.save('firewall');
let fw = staged_file('firewall');
files = [];
check(share.register(env, P, 'wlan0', [], false), 'registered beside them');
eq([zone_devices(), committed().get('firewall', 'wan', 'input')], [['wlan0'], null], 'only wlan0 committed');
eq([staged_file('firewall'), shared().get('firewall', 'wan', 'device')], [fw, ['wlan0', 'foo']], 'the others still staged, once');
eq(files, [P.zone + ' (durable)'], 'the zone record on the flash');
share.withdraw(env, P, 'wlan0');
eq([zone_devices(), staged_file('firewall'), shared().get('firewall', 'wan', 'device')], [[], fw, ['foo']], 'taken out alone');
// a record that cannot be written: no entry; a commit that fails: no record
configure();
refuse_write = P.zone;
check(!share.register(env, P, 'wlan0', [], false), 'the record not written: not registered');
eq([zone_devices(), !!fs.access(dir + P.zone)], [[], false], 'and nothing committed');
refuse_write = null; refuse_commit = true;
check(!share.register(env, P, 'wlan0', [], false), 'the commit failed: not registered');
eq([zone_devices(), !!fs.access(dir + P.zone)], [[], false], 'and no record left');
// a commit that fails at the withdraw keeps the record: the entry goes at the next one
refuse_commit = false;
share.register(env, P, 'wlan0', [], false);
refuse_commit = true;
share.withdraw(env, P, 'wlan0');
eq([zone_devices(), !!fs.access(dir + P.zone)], [['wlan0'], true], 'the entry and its record kept');
refuse_commit = false;
share.withdraw(env, P, 'wlan0');
eq([zone_devices(), !!fs.access(dir + P.zone)], [[], false], 'taken out at the next withdraw');
configure();

// ------------------------------------------------------------------------------------------------------ station
sysctls = { 'wlan0/accept_ra': '0', 'wlan0/autoconf': '1', 'wlan0/ra_defrtr_metric': '1024', 'wlan0/disable_ipv6': '0',
            'wlan0/accept_ra_rt_info_min_plen': '0', 'wlan0/accept_ra_rt_info_max_plen': '0' };
let STATION_KEYS = ['accept_ra', 'autoconf', 'ra_defrtr_metric', 'accept_ra_rt_info_min_plen', 'accept_ra_rt_info_max_plen'];
fs.writefile(dir + P.conf, 'SSID=Home\nMETRIC=30\n');
share.station_on(env, P, 'wlan0');
eq(map(STATION_KEYS, k => sysctls['wlan0/' + k]), ['2', '1', '' + share.BEHIND6, '' + share.SITE6, '64'],
   'the network\'s RA, its default route behind mobile data\'s until the daemon decides, RIOs from a /16 to /64');
writes = [];
share.station_off(env, P, 'wlan0');
eq(map(STATION_KEYS, k => sysctls['wlan0/' + k]), ['0', '1', '1024', '0', '0'], 'the settings back');
eq(slice(writes, -2), ['wlan0/disable_ipv6=1', 'wlan0/disable_ipv6=0'], 'then what the network gave it gone (after accept_ra 0)');
check(!fs.access(dir + P.station), 'no record left');
delete sysctls['wlan0/ra_defrtr_metric'];
share.station_on(env, P, 'wlan0');
eq(sysctls['wlan0/accept_ra'], '0', 'a kernel without ra_defrtr_metric: no IPv6 from the Wi-Fi');
share.station_off(env, P, 'wlan0');
sysctls['wlan0/ra_defrtr_metric'] = '1024';
refused['wlan0/ra_defrtr_metric=' + share.BEHIND6] = true;
share.station_on(env, P, 'wlan0');
eq([sysctls['wlan0/accept_ra'], sysctls['wlan0/ra_defrtr_metric']], ['0', '1024'], 'one that refuses the value: none either');
share.station_off(env, P, 'wlan0');
refused = {};
fs.writefile(dir + P.conf, 'SSID=Home\n');

// -------------------------------------------------------------------------------------------- the daemon (wifi-client)
// (the LAN's prefix: the carrier's /64, which ndp-learn routes to br-lan)
let LAN6 = { family: 10, oif: 'br-lan', table: 254, type: 1, dst: '2001:db8:c::/64', priority: 128 };
K = { addrs: [], routes: [LAN6] }; v4(true); v6(false);
share.station_on(env, P, 'wlan0');
fs.writefile(dir + P.lease, '10.20.30.0/24\n10.20.30.1/32\n');
share.register_lease(env, P, 'wlan0', ['10.20.30.0/24', '10.20.30.1/32'], true);
timers = []; writes = []; calls = []; cmds = [];
let st = share.watch(env, P, 'wlan0');
eq(length(listeners), 1, 'kernel events');
check(signals.USR1 && signals.USR2, 'the link events (procd signals)');
eq(length(pending()), 1, 'the first decision set off');
settle();
eq(slice(writes, 0, 2), ['wlan0/disable_ipv6=1', 'wlan0/disable_ipv6=0'], 'an RA solicited at the start (just joined)');
eq(sysctls['wlan0/ra_defrtr_metric'], '50', 'the Wi-Fi holds IPv4: its RA\'s default route at the Wi-Fi\'s metric');
eq(length(grace_timers()), 1, 'its time for IPv6');
check(!fs.access(dir + share.RECORD), 'not paused within it');
check(index(calls, 'service set') < 0, 'nothing new for fw4');
// a burst of events: one decision
calls = [];
for (let i = 0; i < 6; i++) event(24, { family: 10, oif: 'wlan0', table: 254, dst: 'fe80::/64' });
event(20, { family: 10, dev: 'usb0', address: 'fd00::1/64' });   // (another device's)
eq(length(filter(pending(), t => t.ms == share.SETTLE)), 1, 'a burst coalesced into one decision');
settle();
check(index(calls, 'service set') < 0, 'nothing changed: no reload');
// its time over without IPv6: the LAN's IPv6 paused
fire(grace_timers()[0]);
settle();
check(fs.access(dir + share.RECORD) && shared().get('dhcp', 'lan', 'ra') == 'server', 'paused once its time is over');
eq(st.last.lan, 'pause', 'the decision');
eq(slice(logs, -2), ['the LAN\'s IPv6 paused: none of it goes through wifi-client (its clients use IPv4 through it)',
   'wifi-client has no IPv6'], 'logged with what the uplink lacks');
// the network's RA: wlan0 has IPv6 - its prefix into the rules, the LAN's IPv6 through it
v6(true, '2a0e:5::', 30);
fs.writefile(dir + P.conf, 'METRIC=30\n');
event(20, { family: 10, dev: 'wlan0', address: '2a0e:5::61/64' });
settle();
eq([set_of(P.set6), rules_of()[5].ipset], [[...share.SPECIAL6, '2a0e:5::/64'], P.set6], 'its prefix denied, the LAN\'s IPv6 out through it');
eq(set_of(P.set), [...share.PRIVATE4, '10.20.30.0/24', '10.20.30.1/32'], 'the lease\'s networks kept');
check(!fs.access(dir + share.RECORD) && shared().get('dhcp', 'lan', 'ra') == 'relay', 'given back');
eq(json(fs.readfile(dir + P.state)).share6, true, 'remembered for the next lease');
// the same again (an RA's refresh): no reload
calls = [];
event(20, { family: 10, dev: 'wlan0', address: '2a0e:5::61/64' });
settle();
check(index(calls, 'service set') < 0, 'a refresh changes nothing');
// the lock busy (a lease being applied): tried again shortly, nothing done meanwhile
busy = true; calls = [];
event(24, { family: 10, oif: 'wlan0', table: 254, dst: '2a0e:6::/64' });
v6(true, '2a0e:6::', 30);
settle();
eq(map(filter(pending(), t => t.ms != share.CHECK), t => t.ms), [share.RETRY], 'the lock busy: tried again');
check(index(calls, 'service set') < 0, 'nothing done without the lock');
busy = false;
settle(true);
eq(set_of(P.set6), [...share.SPECIAL6, '2a0e:6::/64'], 'done once the lock is free');
// mobile data takes the IPv4 default (the user lowers wan's metric): the LAN's IPv6 back on it, wlan0's behind
route4 = 'sipa_eth0'; writes = [];
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 10 });
settle();
eq(st.last, { nets: ['10.20.30.0/24', '10.20.30.1/32', '2a0e:6::/64'], share6: false, lan: 'resume', ahead: false }, 'mobile data preferred');
eq(sysctls['wlan0/ra_defrtr_metric'], '' + share.BEHIND6, 'wlan0\'s RA route behind the bearer\'s');
eq(slice(writes, -2), ['wlan0/disable_ipv6=1', 'wlan0/disable_ipv6=0'], 'its route at the old metric replaced at a solicited RA');
check(rules_of()[5].ipset == P.set6, 'no rules from the view before the solicitation');
// what the solicitation took (the kernel's events): the rules from that
v6(true, '2a0e:6::', null, 0x40);
event(21, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
settle();
eq(rules_of()[5].target, 'REJECT', 'no forwarded IPv6 out through it');
check(rules_of()[5].ipset == null, '(all of it)');
check(!fs.access(dir + share.RECORD), 'not paused');
v6(true, '2a0e:6::', share.BEHIND6);
writes = [];
event(24, { family: 10, oif: 'wlan0', table: 254, priority: share.BEHIND6 });
settle();
check(!length(writes), 'at the right metric: left alone');
// back to the Wi-Fi while wlan0's IPv6 is usable behind the bearer: the solicitation for the Wi-Fi's metric takes it
// away for a moment - a new time for IPv6, so that the next decision, without it, does not pause the LAN
route4 = 'wlan0';
for (let t in grace_timers()) t.cancel();
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 100 });
settle();
eq(length(grace_timers()), 1, 'a solicitation starts a new time for IPv6 even while shared');
v6(true, '2a0e:6::', null, 0x40);
event(21, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
settle();
check(!fs.access(dir + share.RECORD), 'no pause while the solicited RA is on its way');
v6(true, '2a0e:6::', 30);
event(20, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
settle();
check(rules_of()[5].ipset == P.set6, 'shared at the Wi-Fi\'s metric');
// the same from a tentative address: its own metric again, and a new time for IPv6 rather than a pause
route4 = 'sipa_eth0';
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 10 });
settle();
route4 = 'wlan0'; v6(true, '2a0e:6::', share.BEHIND6, 0x40);
for (let t in grace_timers()) t.cancel();
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 100 });
settle();
eq(sysctls['wlan0/ra_defrtr_metric'], '30', 'the Wi-Fi\'s metric again');
eq(length(grace_timers()), 1, 'a new time for IPv6 (the RA solicited)');
check(!fs.access(dir + share.RECORD), 'no pause meanwhile');
v6(true, '2a0e:6::', 30);
event(20, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
settle();
check(rules_of()[5].ipset == P.set6, 'shared again');
// the link lost (USR2): wlan0's IPv6 dropped, its time ended; IPv4 gone too - mobile data carries it, nothing paused
writes = [];
signals.USR2();
v4(false); v6(false);
settle();
eq(slice(writes, 0, 2), ['wlan0/disable_ipv6=1', 'wlan0/disable_ipv6=0'], 'the dead link\'s IPv6 gone');
eq(length(grace_timers()), 0, 'no time for IPv6 while the link is lost');
check(!fs.access(dir + share.RECORD), 'nothing paused without IPv4 on wlan0');
// the link back (USR1) before its lease: no RA solicited yet - it would come at the metric of mobile data's IPv4, and
// need another solicitation once the lease is there
writes = [];
signals.USR1();
settle();
eq(filter(writes, w => w == 'wlan0/disable_ipv6=1'), [], 'the link back without IPv4: nothing solicited yet');
eq(length(grace_timers()), 0, 'no time for IPv6 before its IPv4');
// the lease: one RA solicited, at the Wi-Fi's metric, and a new time
v4(true);
event(20, { family: 2, dev: 'wlan0', address: '10.20.30.61/24' });
settle();
eq(filter(writes, w => w == 'wlan0/disable_ipv6=1'), ['wlan0/disable_ipv6=1'], 'the lease after the link: one solicitation');
eq(sysctls['wlan0/ra_defrtr_metric'], '30', 'at the Wi-Fi\'s metric');
let first = grace_timers();
eq(length(first), 1, 'one time for IPv6');
// a second link event with the address kept (a roam): solicited at once, and another time, which the first one's
// deadline cannot end
signals.USR1();
settle();
let second = grace_timers();
eq(length(second), 1, 'one time for IPv6');
check(!first[0].active && second[0] != first[0], 'the earlier one cancelled: it never fires');
check(!fs.access(dir + share.RECORD), 'IPv4 back within its time: no pause');
fire(second[0]);
settle();
check(fs.access(dir + share.RECORD), 'paused once the latest time is over');
// fw4 refuses the rules for its prefixes: not shared, paused
v6(true, '2a0e:8::', 30);
refuse = true;
event(20, { family: 10, dev: 'wlan0', address: '2a0e:8::61/64' });
settle();
eq([st.last.share6, st.last.lan], [false, 'pause'], 'fw4 refused: not shared, paused');
check(length(filter(logs, l => index(l, 'fw4 would not take the rules') >= 0)), 'and logged');
refuse = false;
settle();
event(20, { family: 10, dev: 'wlan0', address: '2a0e:8::61/64' });
settle();
check(st.last.share6 && !fs.access(dir + share.RECORD), 'taken at the next event');
// an IPv4 address after none (a lease back) starts a new time for IPv6 too
v4(false); v6(false);
event(21, { family: 2, dev: 'wlan0', address: '10.20.30.61/24' });
settle();
for (let t in grace_timers()) t.cancel();
v4(true);
event(20, { family: 2, dev: 'wlan0', address: '10.20.30.61/24' });
settle();
eq(length(grace_timers()), 1, 'a new IPv4 address: a new time for IPv6');
// mobile data's bearer lost while the LAN's IPv6 goes through the Wi-Fi: ndp-learn takes the carrier's /64 off br-lan
// (a client's host route may stay), and the clients' default route would lead nowhere - paused until the prefix is back
v6(true, '2a0e:6::', 30);
event(20, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
settle();
check(st.last.share6 && !fs.access(dir + share.RECORD), 'shared before the bearer goes');
for (let t in grace_timers()) fire(t);
settle();
K.routes = filter(K.routes, r => r.oif != 'br-lan');
push(K.routes, { family: 10, oif: 'br-lan', table: 254, type: 1, dst: '2001:db8:c::50/128', priority: 1024 });
cmds = [];
event(25, { family: 10, oif: 'br-lan', table: 254, type: 1, dst: '2001:db8:c::/64' });
settle();
// (first its time to come back, as from a redial: the decision stands)
eq([st.last.share6, st.last.lan, length(grace_timers()), !!fs.access(dir + share.RECORD)], [true, 'resume', 1, false],
   'the prefix gone: its time to come back, still shared');
fire(grace_timers()[0]);
settle();
eq([st.last.share6, st.last.lan], [false, 'pause'], 'the bearer lost: not shared, paused');
check(fs.access(dir + share.RECORD) && shared().get('dhcp', 'lan', 'ra_lifetime') == '0', 'the clients\' default route withdrawn');
eq([rules_of()[5].target, rules_of()[5].ipset], ['REJECT', null], 'no forwarded IPv6 out through it');
eq(slice(logs, -2), ['the LAN\'s IPv6 paused: none of it goes through wifi-client (its clients use IPv4 through it)',
   'wifi-client has IPv6, but the LAN has no IPv6 prefix to send through it'], 'logged: the LAN\'s prefix, not the uplink\'s IPv6');
eq(share.status(env, P, 'wlan0')[1], 'ipv6        it has IPv6, but the LAN has no IPv6 prefix (mobile data has none): no IPv6 for '
   + 'the USB clients', 'status: the bearer lost');
push(K.routes, LAN6);
event(24, LAN6);
settle();
check(st.last.share6 && !fs.access(dir + share.RECORD) && shared().get('dhcp', 'lan', 'ra') == 'relay',
      'the bearer back: shared, given back');
// mobile data redialling while shared: mu300cell's setup flushes the bearer's address, ndp-learn takes the /64 off
// br-lan, and the next RA brings the same /64 back - within its time to come back: nothing paused, reloaded or staged
cmds = []; calls = [];
for (let i = 0; i < 3; i++) {
    K.routes = filter(K.routes, r => r !== LAN6);
    event(25, LAN6);
    settle();
    check(st.last.share6 && !fs.access(dir + share.RECORD) && length(grace_timers()) == 1, 'a redial: still shared, its time running');
    push(K.routes, LAN6);
    event(24, LAN6);
    settle();
    eq(length(grace_timers()), 0, 'the prefix back: its time ended (cancelled, it never fires)');
}
eq([length(filter(cmds, c => c == 'fw4 -q reload' || match(c, /odhcpd|^uci /))), index(calls, 'service set'), length(staged() || [])],
   [0, -1, 0], 'three redials: no reload of fw4 or odhcpd, nothing staged or reverted');
// a reconnect from there costs the dead link's IPv6 dropped and one solicitation, once the lease is back, and a reload
// for each change of the rules: the link lost, the lease (the shell's), IPv6 back. The network's router answers
// solicitations (its RA at the metric the station has then); the link is down between USR2 and USR1.
let asked = 0;
function answer() {
    let n = length(filter(writes, w => w == 'wlan0/disable_ipv6=0'));
    if (n == asked) return;
    asked = n;
    v6(true, '2a0e:6::', +sysctls['wlan0/ra_defrtr_metric']);
    event(20, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
    settle();
}
cmds = []; writes = [];
signals.USR2(); v4(false); v6(false);
settle();
asked = length(filter(writes, w => w == 'wlan0/disable_ipv6=0'));
signals.USR1();
settle();
answer();
share.register_lease(env, P, 'wlan0', ['10.20.30.0/24', '10.20.30.1/32'], false);
v4(true);
event(20, { family: 2, dev: 'wlan0', address: '10.20.30.61/24' });
settle();
answer();
eq([length(filter(writes, w => w == 'wlan0/disable_ipv6=1')), length(filter(cmds, c => c == 'fw4 -q reload'))], [2, 3],
   'a reconnect: two cycles (the dead link, one solicitation), three reloads');
check(st.last.share6 && rules_of()[5].ipset == P.set6 && sysctls['wlan0/ra_defrtr_metric'] == '30', 'shared after it');
// an RIO's default route (::/0 at the kernel's 1024, whatever ra_defrtr_metric says) beside the RA's while mobile data
// is preferred: solicited for once, then left alone - not again at every RA that brings it back
route4 = 'sipa_eth0'; writes = [];
for (let t in grace_timers()) t.cancel();
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 10 });
settle();
for (let i = 0; i < 5; i++) {
    v6(true, '2a0e:6::', null);
    push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, gateway: 'fe80::2', priority: 1024 },
                   { family: 10, oif: 'wlan0', table: 254, type: 1, gateway: 'fe80::1', priority: share.BEHIND6 });
    event(24, { family: 10, oif: 'wlan0', table: 254, priority: 1024 });
    settle();
}
eq([length(filter(writes, w => w == 'wlan0/disable_ipv6=1')), length(grace_timers())], [1, 1],
   'a default route the RA does not move: one solicitation and one time, not one per RA');
// a metric the kernel does not take (read back): nothing solicited for it, the RA would bring the old one again
route4 = 'wlan0';
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 100 });
settle();
refused['wlan0/ra_defrtr_metric=' + share.BEHIND6] = true;
v6(true, '2a0e:6::', 30);
route4 = 'sipa_eth0'; writes = [];
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 10 });
settle();
eq(filter(writes, w => w == 'wlan0/disable_ipv6=1'), [], 'a refused metric: no solicitation');
refused = {};
// METRIC=0 (the Wi-Fi's IPv4 route first): ra_defrtr_metric takes 1 at the least (the kernel refuses 0), and the
// route goes there with one solicitation, not one at every RA; a METRIC past the bearer's RA route (1024) stays ahead
refused['wlan0/ra_defrtr_metric=0'] = true;
fs.writefile(dir + P.conf, 'METRIC=0\n');
route4 = 'wlan0'; writes = [];
event(24, { family: 2, oif: 'sipa_eth0', table: 254, priority: 100 });
settle();
for (let i = 0; i < 3; i++) {
    v6(true, '2a0e:6::', +sysctls['wlan0/ra_defrtr_metric']);
    event(20, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
    settle();
}
eq([sysctls['wlan0/ra_defrtr_metric'], length(filter(writes, w => w == 'wlan0/disable_ipv6=1'))], ['1', 1],
   'METRIC=0: the station\'s at 1, one solicitation');
fs.writefile(dir + P.conf, 'METRIC=5000\n');
event(20, { family: 10, dev: 'wlan0', address: '2a0e:6::61/64' });
settle();
eq(sysctls['wlan0/ra_defrtr_metric'], '1023', 'METRIC=5000: ahead of the bearer\'s RA route still');
refused = {};
fs.writefile(dir + P.conf, 'METRIC=30\n');
// the LAN in the user's server/NAT6 mode (dhcp.lan ra server, ra_default 1; a ULA from ip6assign, which fw4's masq6
// NATs and br-lan's route takes the answers back to) with mobile data off (no carrier prefix): its own prefix is its
// IPv6, which goes through the Wi-Fi - not paused, nothing staged over the user's settings. Relayed, a ULA is none of
// the clients' (odhcpd relays the carrier's prefix), also while a pause has a server staged (dhcp.lan's own mode counts).
let ULA6 = { family: 10, oif: 'br-lan', table: 254, type: 1, dst: 'fd66:1126:7956::/64', priority: 1024 };
c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_default', '1'); c.commit('dhcp');
v6(true, '2a0e:6::', 30);
K.routes = filter(K.routes, r => r.oif != 'br-lan');
push(K.routes, ULA6);
push(K.addrs, { family: 10, dev: 'br-lan', scope: 0, flags: 128, address: 'fd66:1126:7956::1/60' });
event(25, LAN6);
settle();
for (let t in grace_timers()) fire(t);
settle();
eq([st.last.share6, st.last.lan, !!fs.access(dir + share.RECORD), length(staged() || [])], [true, 'resume', false, 0],
   'a server LAN\'s ULA, mobile data off: shared through the Wi-Fi, not paused, nothing staged');
eq(rules_of()[5].ipset, P.set6, 'its IPv6 out through the Wi-Fi but to the denied');
check(share.lan_prefix(env), 'a server LAN\'s ULA is its prefix');
c = committed(); c.set('dhcp', 'lan', 'ra', 'relay'); c.delete('dhcp', 'lan', 'ra_default'); c.commit('dhcp');
event(24, ULA6);
settle();
for (let t in grace_timers()) fire(t);
settle();
eq([st.last.share6, st.last.lan, record()?.ra, shared().get('dhcp', 'lan', 'ra')], [false, 'pause', 'relay', 'server'],
   'relayed, a ULA alone: no prefix of the clients\', paused');
check(!share.lan_prefix(env), 'paused (a server staged), the mode is dhcp.lan\'s own: still none');
share.resume(env);
c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.commit('dhcp');
share.pause(env, 'wifi-client');
eq([record()?.ra, record()?.staged_ra, shared().get('dhcp', 'lan', 'ra_lifetime')], ['server', null, '0'], 'a server LAN paused');
check(share.lan_prefix(env), 'a paused server LAN: its ULA counts');
share.resume(env);
configure();
K.addrs = filter(K.addrs, a => a.dev != 'br-lan');
// the user's server/NAT6 mode committed in LuCI during a pause, in the daemon (a profile without a station, the relay's
// way): a relayed LAN with a ULA alone (mobile data off) is paused; the user's server makes the ULA the LAN's IPv6 at the
// next decision - shared through the Wi-Fi, the pause given back, the user's settings kept - also when someone reverted
// the staging first (then the user's server is the staged ra: no pause that holds)
for (let revert in [false, true]) {
    configure(); K = { addrs: [], routes: [ULA6] }; route4 = 'wlan0'; masq6 = true; timers = []; listeners = []; data = null;
    v4(true); v6(true, '2a0e:5::', 50);
    push(K.addrs, { family: 10, dev: 'br-lan', scope: 0, flags: 128, address: 'fd66:1126:7956::1/60' });
    st = share.watch(env, { ...P, station: null, lease: null, ipv6: (e, d, ahead) => false }, 'wlan0');
    settle();
    eq([st.last.share6, st.last.lan, record()?.ra], [false, 'pause', 'relay'], 'relayed, a ULA alone: paused');
    if (revert) fs.writefile(UCI + '/dhcp', '');
    c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.set('dhcp', 'lan', 'ra_default', '1'); c.commit('dhcp');
    // (the mode is the user's at once, but a commit is no event of the daemon's: the decision stands until the next one
    // or the check)
    settle(true);
    eq([share.lan_mode(env), share.lan_prefix(env), st.last.lan, length(filter(pending(), t => !(t.ms in [share.GRACE, share.CHECK])))],
       ['server', true, 'pause', 0], 'LuCI\'s server during the pause: the user\'s mode, no decision before the next event');
    event(20, { family: 10, dev: 'wlan0', scope: 0, address: '2a0e:5::61/64' });
    settle();
    let out6 = filter(rules_of(), e => e.direction == 'out' && e.family == 'ipv6')[0];
    eq([st.last.share6, st.last.lan, !!fs.access(dir + share.RECORD), out6.ipset], [true, 'resume', false, P.set6],
       sprintf('LuCI\'s server during the pause%s: its ULA shared through the Wi-Fi, given back', revert ? ' (staging reverted)' : ''));
    eq([...map(['ra', 'ra_lifetime', 'ra_default', share.MARK], k => shared().get('dhcp', 'lan', k)), length(staged() || [])],
       ['server', null, '1', null, 0], 'the user\'s server/NAT6 mode as they set it');
}
// a LAN in the user's server mode paused in the daemon (mobile data's /64 on the LAN, the Wi-Fi without IPv6: its
// lifetime alone staged), then LuCI's relay over it: odhcpd relays, which passes the carrier's router lifetime on - at
// the next decision a server is staged over it again, the user's relay the LAN's mode, the status's pause one in effect;
// the Wi-Fi's IPv6 later gives the user's relay back
{
    let Q = { ...P, station: null, lease: null, ipv6: (e, d, ahead) => false };
    configure(); route4 = 'wlan0'; masq6 = true; timers = []; listeners = []; data = null;
    K = { addrs: [], routes: [{ family: 10, oif: 'br-lan', table: 254, type: 1, dst: '2408:1:2:3::/64', priority: 1024 }] };
    c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.commit('dhcp');
    v4(true); v6(false);
    st = share.watch(env, Q, 'wlan0');
    settle();
    eq([st.last.lan, record()?.staged_ra, ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k))], ['pause', null, 'server', '0'],
       'a server LAN paused in the daemon: its lifetime alone staged');
    c = committed(); c.set('dhcp', 'lan', 'ra', 'relay'); c.commit('dhcp');
    eq([shared().get('dhcp', 'lan', 'ra'), share.held(env)], ['relay', false], 'LuCI\'s relay over it: odhcpd relays, no pause in effect');
    event(20, { family: 2, dev: 'wlan0', scope: 0, address: '10.20.30.61/24' });
    settle();
    eq([st.last.lan, ...map(['ra', 'ra_lifetime'], k => shared().get('dhcp', 'lan', k)), share.held(env), share.lan_mode(env), record()?.ra],
       ['pause', 'server', '0', true, 'relay', 'relay'], 'LuCI\'s relay over a server LAN\'s pause: a server staged over it at the next decision');
    eq(share.status(env, Q, 'wlan0')[1], 'ipv6        none on that network: paused for the USB clients (they use IPv4 through it)',
       'the status\'s pause is one in effect');
    v6(true, '2a0e:5::', 50);
    event(20, { family: 10, dev: 'wlan0', scope: 0, address: '2a0e:5::61/64' });
    settle();
    eq([st.last.share6, st.last.lan, !!fs.access(dir + share.RECORD), ...map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)),
        length(staged() || [])], [true, 'resume', false, 'relay', null, null, 0], 'the Wi-Fi\'s IPv6: shared, the user\'s relay back');
}

// what no kernel event tells, found at the daemon's own check (until ndp-learn stopped rewriting the LAN's prefix route
// every 10 s, those events hid that nothing else did)
{
    let Q = { ...P, station: null, lease: null, ipv6: (e, d, ahead) => false };
    let set = (pkg, section, option, value) => { let c = committed(); c.set(pkg, section, option, value); c.commit(pkg); };
    let lan = () => [st.last.lan, st.last.share6, share.held(env), shared().get('dhcp', 'lan', 'ra')];
    function begin(ipv6) {
        configure(); route4 = 'wlan0'; masq6 = true; refuse = false; timers = []; listeners = []; data = null;
        fs.unlink(dir + P.state); fs.unlink(dir + share.RECORD);
        K = { addrs: [], routes: [LAN6] }; v4(true); v6(ipv6, '2a0e:5::', 50);
        st = share.watch(env, Q, 'wlan0');
        settle();
        // its own changes (a pause staged) are seen once, and once more; then a check runs nothing
        tick(); tick(); cmds = []; calls = [];
        tick();
        eq([length(cmds), length(calls)], [0, 0], 'nothing changed: the check runs no command');
    }
    // the pause's staging replaced and committed from a shell: the clients would be back on the SIM's IPv6
    begin(false);
    eq(lan(), ['pause', false, true, 'server'], 'paused');
    c = shared(); c.set('dhcp', 'lan', 'ra', 'relay'); c.commit('dhcp');
    eq([share.held(env), shared().get('dhcp', 'lan', 'ra')], [false, 'relay'], 'uci commit dhcp with a relay of the user\'s: no pause');
    tick();
    eq([...lan(), share.lan_mode(env)], ['pause', false, true, 'server', 'relay'], 'paused again at the check, the user\'s relay kept');
    // masq6 switched off: fw4 loads it only after the check that saw the commit
    begin(true);
    eq(lan(), ['resume', true, false, 'relay'], 'shared');
    set('firewall', 'wan', 'masq6', '0');
    tick();
    eq(lan(), ['resume', true, false, 'relay'], 'committed, not loaded yet');
    masq6 = false;
    tick();
    eq(lan(), ['pause', false, true, 'server'], 'fw4 without IPv6 NAT: paused at the next check');
    // fw4 refuses the rules (a rule of the user's it cannot load), then takes them
    begin(true);
    refuse = true; v6(true, '2a0e:7::', 50);
    event(24, { family: 10, oif: 'wlan0', table: 254, dst: '2a0e:7::/64' }); settle();
    eq(lan(), ['pause', false, true, 'server'], 'the rules refused: paused');
    // (more checks than its own pause causes: only the refused rules bring the later ones)
    tick(); tick(); tick();
    eq(lan(), ['pause', false, true, 'server'], 'tried again, still refused');
    refuse = false;
    tick();
    eq([...lan(), index(set_of(P.set6), '2a0e:7::/64') >= 0], ['resume', true, false, 'relay', true], 'taken: shared again');
    // the IPv4 lookup leads elsewhere without a route of the main table (a VPN's rule and table), and back
    begin(false);
    route4 = 'tun0';
    tick();
    eq(lan(), ['resume', false, false, 'relay'], 'another uplink has the IPv4: not paused');
    route4 = 'wlan0';
    tick();
    eq(st.last.lan == 'pause' || length(grace_timers()) == 1, true, 'back: its time for IPv6, or paused');
    for (let t in grace_timers()) fire(t);
    settle();
    eq(lan(), ['pause', false, true, 'server'], 'paused as before');
    // a resume that could not commit the undo of a committed pause: tried again
    c = shared(); c.load('dhcp'); c.commit('dhcp');
    eq(committed().get('dhcp', 'lan', share.MARK) != null, true, 'the pause committed (uci commit dhcp)');
    v6(true, '2a0e:5::', 50); refuse_commit = true;
    event(20, { family: 10, dev: 'wlan0', scope: 0, address: '2a0e:5::61/64' }); settle();
    tick(); tick(); tick();
    check(st.last.lan == 'resume' && fs.access(dir + share.RECORD), 'the undo not committed: the record kept');
    refuse_commit = false;
    tick();
    eq([...lan(), !!fs.access(dir + share.RECORD)], ['resume', true, false, 'relay', false], 'given back at the check');
    // a LAN without RA has nothing to pause: no decision after decision
    begin(true);
    set('dhcp', 'lan', 'ra', 'disabled'); v6(false);
    event(20, { family: 10, dev: 'wlan0', scope: 0, address: '2a0e:5::61/64' }); settle();
    tick(); tick(); cmds = [];
    tick();
    eq([st.last.lan, length(cmds)], ['pause', 0], 'no RA on the LAN: nothing left undone');
    configure(); fs.unlink(dir + share.RECORD); fs.unlink(dir + P.state);
}

// ---------------------------------------------------------------------------- a profile with its own IPv6 route
configure(); K = { addrs: [], routes: [] }; route4 = null; timers = []; listeners = [];
let routes = [];
let other = { ...relay, lock: '/var/run/relay.lock', state: '/var/run/relay.share', zone: null, lease: null, station: null,
              ipv6: function(e, dev, ahead) { push(routes, ahead); return false; } };
st = share.watch(env, other, 'phy0-sta0');
settle();
eq([routes, length(grace_timers())], [[false], 0], 'no IPv4 yet: its IPv6 behind, no time running');
push(K.addrs, { family: 2, dev: 'phy0-sta0', scope: 0, address: '198.51.100.61/24' });
push(K.routes, { family: 2, oif: 'phy0-sta0', table: 254, type: 1, gateway: '198.51.100.1', priority: 40 });
route4 = 'phy0-sta0';
event(20, { family: 2, dev: 'phy0-sta0', address: '198.51.100.61/24' });
settle();
eq([routes[-1], length(grace_timers())], [true, 1], 'the relay up with IPv4: its IPv6 ahead, its time running');
eq(set_of('r4'), [...share.PRIVATE4, '198.51.100.0/24', '198.51.100.1/32'], 'its subnet and router from the kernel');
eq(writes[-1] != 'phy0-sta0/disable_ipv6=0', true, 'no solicitation of its own (odhcp6c\'s)');

// ------------------------------------------------------------------------------------------------------ status
configure(); K = { addrs: [], routes: [] }; v4(true); v6(true, '2a0e:5::', 30); route4 = 'wlan0'; data = null;
share.register(env, P, 'wlan0', [], false);
fs.writefile(dir + P.state, sprintf('%J', { dev: 'wlan0', nets: [], share6: true, nets6: ['2a0e:5::/64'] }));
push(K.routes, { family: 10, oif: 'br-lan', table: 254, type: 1, dst: '2001:db8:c::/64', priority: 128 });
let lines = share.status(env, P, 'wlan0');
eq(lines, ['sharing     the USB clients reach the internet through it, nothing else on that network',
           'ipv6        the USB clients use it for IPv6 too (NAT66; 2a0e:5::/64 denied)'], 'status: shared');
K.routes = filter(K.routes, r => r.oif != 'br-lan');
eq(share.status(env, P, 'wlan0')[1], 'ipv6        it has IPv6, but the LAN has no IPv6 prefix (mobile data has none): no IPv6 for the USB clients',
   'status: no LAN prefix');
route4 = 'sipa_eth0';
eq(share.status(env, P, 'wlan0')[1], 'ipv6        mobile data carries IPv4, and the USB clients\' IPv6 with it', 'status: mobile data preferred');
route4 = 'wlan0'; v6(false); fs.writefile(dir + share.RECORD, '{}');
eq(share.status(env, P, 'wlan0')[1], 'ipv6        none on that network: paused for the USB clients (they use IPv4 through it)', 'status: paused');
fs.unlink(dir + share.RECORD);
eq(share.status(env, P, 'wlan0')[1], 'ipv6        none on that network yet: the USB clients still use mobile data for IPv6', 'status: not yet');
// a default route only from its own prefix (the relay's companion with source routing)
v6(true, '2a0e:7::', null);
push(K.routes, { family: 10, oif: 'wlan0', table: 254, type: 1, src: '2a0e:7::/64', gateway: 'fe80::1', priority: 512 });
eq(share.status(env, P, 'wlan0')[1], 'ipv6        its IPv6 default route is only for its own prefix (source routing: the IPv6 '
   + 'companion\'s sourcefilter): the USB clients still use mobile data for IPv6', 'status: source routing');
fs.writefile(dir + share.RECORD, '{}');
eq(share.status(env, P, 'wlan0')[1], 'ipv6        its IPv6 default route is only for its own prefix (source routing: the IPv6 '
   + 'companion\'s sourcefilter): paused for the USB clients (they use IPv4 through it)', 'status: source routing, paused');
fs.unlink(dir + share.RECORD);
data = null;
eq(share.status(env, P, 'wlan0')[0], 'sharing     not shared: fw4 does not have the rules for wlan0 (wifi-client up)', 'status: not shared');

// --------------------------------------------------------------------------------------- the daemon's procd instance
share.start(env, P, 'wlan0');
eq(instance, { name: 'mu300-wifi-client', instances: { uplink: { command: ['/usr/libexec/mu300-uplink-share', 'watch', 'wifi-client', 'wlan0'],
   respawn: ['3600', '5', '0'] } } }, 'the daemon as an instance of mu300-wifi-client');
eq(share.running(env, P), ['/usr/libexec/mu300-uplink-share', 'watch', 'wifi-client', 'wlan0'], 'running');
calls = [];
share.signal(env, P, 'USR1');
eq(calls, ['service signal'], 'the link back: USR1 through procd');
share.stop(env, P);
check(instance == null && share.running(env, P) == null, 'stopped');
printf('uplink-share: %d assertions passed; fake kernel, timers, procd and fw4, real uci\n', passed);
