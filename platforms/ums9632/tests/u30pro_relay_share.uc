// mu300.relay-share (the U30 Pro relay's profile on mu300.uplink-share) and wifi-native's use of it, with real uci on a
// scratch configuration (staged changes in /tmp/.uci, as on the device: the runner gives the fixture one of its own, a
// tmpfs in a private mount namespace, marked .fixture) and a mock ubus (netifd, procd), fw4, nft and kernel
// (rtnetlink's addresses and routes, uloop's timers for the daemon), scenario by scenario. ARGV[1] 'all': every
// scenario runs and the failed ones are listed (to check another tree against these expectations).
import * as fs from 'fs';
import { cursor } from 'uci';
import * as share from 'mu300.uplink-share';
import * as relay from 'mu300.relay-share';
import * as native from 'mu300.wifi-native';
const dir = ARGV[0], all = ARGV[1] == 'all', UCI = '/tmp/.uci';
const P = relay.PROFILE;
let passed = 0, failed = [];
function check(ok, message) { if (!ok) die('FAIL: ' + message + '\n'); passed++; }
function eq(a, b, message) { check(sprintf('%J', a) == sprintf('%J', b), message + ': ' + sprintf('%J', a) + ' != ' + sprintf('%J', b)); }
function fails(fn, message) { try { fn(); } catch (e) { passed++; return '' + e; } die('FAIL: expected a refusal: ' + message + '\n'); }
function scenario(name, fn) {
    if (!all) return fn();
    try { fn(); } catch (e) { push(failed, name + ': ' + trim('' + e)); }
}
check(fs.access(UCI + '/.fixture'), 'a /tmp/.uci of its own (never the host\'s shared change files)');
for (let d in ['config', 'var', 'var/run', 'etc', 'etc/mu300']) fs.mkdir(dir + '/' + d);
let cur = () => cursor(dir + '/config');
// the configuration as committed (each package loaded by its path: no change files), as LuCI's sessions see it
let committed = () => { let c = cursor(dir + '/config'); for (let p in ['wireless', 'network', 'firewall', 'dhcp', 'unisoc_modem']) c.load(dir + '/config/' + p); return c; };

// netifd (wireless status: NETIFD, the STA section's device; interfaces: up/down in AUTOSTART, those of the committed
// configuration exist, lan on br-lan), procd, fw4 (DATA: the relay's rules; OTHERS: other services'), nft, the kernel
// (K, ROUTE4; LAN6: the LAN's IPv6 prefix route - relayed, the carrier's /64, which ndp-learn routes to br-lan while
// mobile data has its bearer; none: mobile data off)
const LAN6 = { family: 10, oif: 'br-lan', table: 254, type: 1, dst: '2001:db8:c::/64', priority: 128 };
let netifd, autostart, devices, refuse, fw4, data, others, instance, calls, cmds, K, lan6, route4, timers, listeners;
function reset() {
    netifd = {}; autostart = {}; devices = {}; refuse = false; fw4 = true; data = null; others = {}; instance = null;
    calls = []; cmds = []; K = { addrs: [], routes: [] }; lan6 = [LAN6]; route4 = null; timers = []; listeners = [];
}
reset();
let bus = { call: function(object, method, args) {
    push(calls, object + ' ' + method);
    if (object == 'network.wireless') return { radio0: { interfaces: map(keys(netifd), s => ({ section: s, ifname: netifd[s] })) } };
    let m = match(object, /^network\.interface\.(.+)$/);
    if (m && method == 'status') {
        if (committed().get('network', m[1]) != 'interface') return null;
        let status = { up: true, autostart: autostart[m[1]] ?? true };
        if (m[1] == 'lan') status.l3_device = 'br-lan';
        return status;
    }
    if (m && method in ['up', 'down']) { autostart[m[1]] = method == 'up'; return null; }
    if (object == 'service' && method == 'set') {
        if (args.instances) instance = args; else if (args.name == P.svc) data = args; else others[args.name] = args;
    }
    if (object == 'service' && method == 'delete') {
        if (args.name == P.procd.service) instance = null; else if (args.name == P.svc) data = null; else delete others[args.name];
    }
    if (object == 'service' && method == 'list') {
        let out = {};
        if (instance) out[instance.name] = { instances: { uplink: { running: true, command: instance.instances.uplink.command } } };
        return out;
    }
    if (object == 'iwinfo') return {};
    return null;
} };
function timer(ms, cb) { let t; t = { ms, cb, active: true, cancel: function() { t.active = false; } }; push(timers, t); return t; }
let env = { bus,
    // uci's configuration (the relay's own commits load their packages by path in it)
    confdir: dir + '/config',
    // the module's own commits: PKG as committed (the module's committed(), in the scratch configuration)
    cursor: pkg => pkg ? share.committed({ cursor }, dir + '/config', pkg) : cur(),
    run: function(cmd) {
        push(cmds, cmd);
        if (cmd == 'nft list table inet fw4') {
            if (!fw4) return { code: 1, out: '' };
            let lines = [];
            for (let d in [data, ...values(others)])
                if (d && !refuse) for (let e in d.data.firewall) if (e.type == 'rule') push(lines, '\t\tcomment "!fw4: ubus:' + d.name + '[*] rule"');
            return { code: 0, out: join('\n', lines) };
        }
        if (cmd == 'nft list chain inet fw4 srcnat_wan') return { code: 0, out: 'meta nfproto ipv4 masquerade\nmeta nfproto ipv6 masquerade\n' };
        return { code: 0, out: '' };
    },
    exec: function(cmd) {
        push(cmds, cmd);
        // (uci's revert of one option, in the shared change files)
        let m = match(cmd, /^uci -q revert dhcp\.lan\.([a-z0-9_]+)$/), file = UCI + '/dhcp';
        if (m && fs.access(file)) {
            let kept = filter(split(fs.readfile(file), '\n'), l => length(l) && !match(l, regexp('^[-+@]?dhcp\\.lan\\.' + m[1] + '(=|$)')));
            fs.writefile(file, length(kept) ? join('\n', kept) + '\n' : '');
        }
        return cmd == 'fw4 -q reload' && refuse ? 1 : 0;
    },
    kernel: () => ({ addrs: K.addrs, routes: [...K.routes, ...lan6] }),
    route4: () => route4,
    sysctl: (dev, key, value) => null,
    exists: path => match(path, /^\/sys\/class\/net\//) ? !!devices[substr(path, 15)] : fs.access(dir + path),
    read: path => fs.readfile(dir + path),
    unlink: path => fs.unlink(dir + path),
    write: function(path, text) { return fs.writefile(dir + path, text) == length(text); },
    lock: function(path, wait) { push(cmds, 'lock ' + path + (wait ? ' (wait)' : '')); return { close: () => push(cmds, 'unlock') }; },
    log: msg => null,
    timer,
    stamp: () => '',
    listen: function(cb) { push(listeners, cb); return {}; },
    signal: (name, cb) => ({})
};
let rules_of = () => filter(data.data.firewall, e => e.type == 'rule');
let ifcalls = () => filter(calls, x => match(x, /^network\.interface\./));
// the daemon's world: timers due (SETTLE, RETRY) run, GRACE ones when it is over; kernel events
let pending = () => filter(timers, t => t.active);
let graces = () => length(filter(pending(), t => t.ms == share.GRACE));
function settle() {
    for (let n = 0; n < 50; n++) {
        let due = filter(pending(), t => !(t.ms in [share.GRACE, share.CHECK]));
        if (!length(due)) return;
        due[0].active = false;
        due[0].cb();
    }
}
function expire_grace() { for (let t in filter(pending(), t => t.ms == share.GRACE)) { t.active = false; t.cb(); } settle(); }
function event(cmd, msg) { for (let l in listeners) l({ cmd, msg }); settle(); }
function v4(dev, metric) {
    return { addrs: [{ dev, family: 2, address: '192.168.8.20/24' }],
             routes: [{ oif: dev, family: 2, dst: null, gateway: '192.168.8.1', priority: metric ?? 0 }] };
}
// the network's RA and DHCPv6 answered: odhcp6c gives DEV its IPv6 only while companion NAME is there and up
function add_v6(dev, name) {
    if (committed().get('network', name) != 'interface' || autostart[name] === false) return;
    push(K.addrs, { dev, family: 10, address: '2a0e:7::20/64' });
    push(K.routes, { oif: dev, family: 10, dst: '2a0e:7::/64', priority: 256 }, { oif: dev, family: 10, dst: null, gateway: 'fe80::1', priority: 512 });
}
let ra = () => cur().get('dhcp', 'lan', 'ra');
let paused = () => fs.access(dir + share.RECORD) ? true : false;

const ZONES = "config zone 'lan'\n\toption name 'lan'\n\tlist network 'lan'\nconfig zone 'wan'\n\toption name 'wan'\n\tlist network 'wan'\n\tlist network 'wwan'\n\tlist network 'home'\n\toption masq6 '1'\n";
function configure(wireless, network, zones) {
    fs.writefile(dir + '/config/wireless', "config wifi-device 'radio0'\n\toption type 'mac80211'\nconfig wifi-iface 'ap0'\n\toption mode 'ap'\n\toption device 'radio0'\n\toption network 'lan'\n\toption ssid 'AP'\n" + wireless);
    fs.writefile(dir + '/config/network', "config interface 'lan'\n\toption proto 'static'\nconfig interface 'wan'\n\toption proto 'mu300cell'\n\toption metric '100'\n" + network);
    fs.writefile(dir + '/config/firewall', zones ?? ZONES);
    fs.writefile(dir + '/config/dhcp', "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n");
    fs.writefile(dir + '/config/unisoc_modem', "config modem 'main'\n");
    for (let f in fs.lsdir(UCI) || []) if (f != '.fixture') fs.unlink(UCI + '/' + f);
    for (let f in fs.lsdir(dir + '/var/run') || []) fs.unlink(dir + '/var/run/' + f);
    fs.unlink(dir + share.RECORD);
    reset();
}
// a scenario's edits on a committed() cursor saved: every package, as libuci records no changes for one loaded by its
// path (changes() is {}) and its commit writes what was set on it, nothing staged. Never the shared view (cur()): its
// commit would take whatever /tmp/.uci has staged in the package too.
function commit(c) { for (let p in ['network', 'firewall', 'wireless', 'unisoc_modem']) c.commit(p); }
// the relay page's STA; LuCI's "Join network" (no ifname, a network of its own name); the image's wwan and wwan6
const PAGE_STA = "config wifi-iface 'wwan'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'wwan'\n\toption ifname 'wlan1'\n\toption ssid 'Hotel'\n";
const LUCI_STA = "config wifi-iface 'wifinet1'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'home'\n\toption ssid 'Home'\n";
const IMAGE_NET = "config interface 'wwan'\n\toption proto 'dhcp'\n\toption metric '40'\nconfig interface 'wwan6'\n\toption proto 'dhcpv6'\n\toption device '@wwan'\n\toption reqaddress 'try'\n\toption reqprefix 'no'\n\toption sourcefilter '0'\n";
const LUCI_WWAN2 = "config wifi-iface 'wifinet2'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'wwan2'\n\toption ssid 'Home'\n\toption encryption 'psk2'\n\toption key 'secretkey'\n";
const ZONES_WWAN2 = replace(ZONES, "\tlist network 'home'\n", "\tlist network 'home'\n\tlist network 'wwan6'\n\tlist network 'wwan2'\n");

// ---- the relay: its STA, network, companion and the device netifd names
scenario('the relay', function() {
    configure(PAGE_STA, "config interface 'wwan'\n\toption proto 'dhcp'\n\toption metric '40'\n");
    eq(relay.relay(cur(), null), { section: 'wwan', radio: 'radio0', network: 'wwan', companion: null, device: 'wlan1' }, 'the relay page\'s STA');
    configure(LUCI_STA, "config interface 'home'\n\toption proto 'dhcp'\n");
    eq(relay.relay(cur(), null)?.device, null, 'no ifname and no netifd: no device');
    netifd = { wifinet1: 'phy0-sta0' };
    eq(relay.relay(cur(), bus), { section: 'wifinet1', radio: 'radio0', network: 'home', companion: null, device: 'phy0-sta0' },
       'netifd\'s name for a STA without an ifname, on its own network');
    // several STA sections: only those that can be up count (pro-relay#0)
    let c = committed(); c.set('wireless', 'old', 'wifi-iface'); c.set('wireless', 'old', 'mode', 'sta'); c.set('wireless', 'old', 'device', 'radio0');
    c.set('wireless', 'old', 'network', 'home'); c.set('wireless', 'old', 'disabled', '1'); c.commit('wireless');
    // (without netifd's devices too: with them, the only STA netifd made a device for would be taken anyway)
    eq([relay.relay(cur(), bus)?.section, relay.relay(cur(), null)?.section], ['wifinet1', 'wifinet1'], 'a disabled STA does not count');
    c = committed(); c.set('wireless', 'radio1', 'wifi-device'); c.set('wireless', 'radio1', 'disabled', '1');
    c.set('wireless', 'old', 'device', 'radio1'); c.delete('wireless', 'old', 'disabled'); c.commit('wireless');
    eq([relay.relay(cur(), bus)?.section, relay.relay(cur(), null)?.section], ['wifinet1', 'wifinet1'], 'nor one on a disabled radio');
    c = committed(); c.set('wireless', 'old', 'device', 'radio0'); c.commit('wireless');
    eq(relay.relay(cur(), bus)?.section, 'wifinet1', 'of two that can be up, the one netifd has made a device for');
    netifd = { wifinet1: 'phy0-sta0', old: 'phy0-sta1' };
    eq(relay.relay(cur(), bus), null, 'two devices, none chosen: undecided');
    eq(relay.relay(cur(), bus, 'phy0-sta1')?.section, 'old', 'the one whose device appeared');
    c = committed(); c.set('unisoc_modem', 'main', 'wifi_client_iface', 'wifinet1'); c.commit('unisoc_modem');
    eq(relay.relay(cur(), bus, 'phy0-sta1')?.section, 'wifinet1', 'the chosen one, whichever appeared');
    c = committed(); c.delete('wireless', 'old'); c.delete('unisoc_modem', 'main', 'wifi_client_iface'); c.commit('wireless'); c.commit('unisoc_modem');
    c = committed(); c.set('wireless', 'wifinet1', 'network', 'nowhere'); c.commit('wireless');
    eq(relay.relay(cur(), bus), null, 'a network that is no interface: no relay');
});

// ---- the IPv6 companion
scenario('the companion', function() {
    configure(LUCI_STA, "config interface 'home'\n\toption proto 'dhcp'\n");
    let c = cur();
    check(relay.ensure_companion(c, 'home'), 'a companion added');
    eq([c.get('network', 'home6'), c.get('network', 'home6', 'proto'), c.get('network', 'home6', 'device'), c.get('network', 'home6', 'reqaddress'),
        c.get('network', 'home6', 'reqprefix'), c.get('network', 'home6', 'sourcefilter'), c.get('network', 'home6', 'metric')],
       ['interface', 'dhcpv6', '@home', 'try', 'no', '0', null], 'proto dhcpv6 on @home, for every source (no metric: the RA\'s priority sets the route\'s)');
    check(index(c.get('firewall', 'wan', 'network'), 'home6') >= 0, 'in the zone of its network');
    eq(c.get('network', 'home', relay.NOTE), 'home6', 'noted in its network');
    check(!relay.ensure_companion(c, 'home'), 'not twice');
    eq(relay.companion(c, 'home'), 'home6', 'found by its device');
    c.revert('network'); c.revert('firewall'); c.revert('unisoc_modem');
    // a name the user took stays theirs: the companion takes another
    c = committed(); c.set('network', 'home6', 'interface'); c.set('network', 'home6', 'proto', 'static'); c.commit('network');
    c = cur();
    check(relay.ensure_companion(c, 'home'), 'a companion beside the user\'s home6');
    eq([c.get('network', 'home6', 'proto'), c.get('network', 'home6_1', 'device'), relay.companion(c, 'home')], ['static', '@home', 'home6_1'],
       'the user\'s home6 stays theirs; the companion is home6_1');
    c.revert('network'); c.revert('firewall'); c.revert('unisoc_modem');
    c = committed(); c.delete('network', 'home6'); c.commit('network');
    // the user's own IPv6 on its device (pro-relay#3): theirs, nothing added
    c = committed(); c.set('network', 'myv6', 'interface'); c.set('network', 'myv6', 'proto', 'static'); c.set('network', 'myv6', 'device', '@home'); c.commit('network');
    c = cur();
    check(!relay.ensure_companion(c, 'home') && c.get('network', 'home6') == null, 'a static IPv6 of the user\'s on @home: nothing added');
    c = committed(); c.delete('network', 'myv6'); c.commit('network');
    // the classic "home home6": the user's dhcpv6 network that the STA lists is the companion - no second odhcp6c
    c = committed(); c.set('network', 'home6', 'interface'); c.set('network', 'home6', 'proto', 'dhcpv6'); c.set('wireless', 'wifinet1', 'network', ['home', 'home6']);
    c.commit('network'); c.commit('wireless');
    c = cur();
    eq(relay.companion(c, 'home'), 'home6', 'the network the STA lists with home');
    relay.ensure_companion(c, 'home');
    eq([c.get('network', 'home66'), c.get('network', 'home', relay.NOTE)], [null, 'home6'], 'no home66; home noted');
    c = committed(); c.delete('network', 'home6'); c.set('wireless', 'wifinet1', 'network', 'home'); c.commit('network'); c.commit('wireless');
    // only for a network of the wan zone that is not DHCPv6 itself
    c = committed(); c.set('network', 'away', 'interface'); c.set('network', 'away', 'proto', 'dhcp');
    c.set('network', 'v6only', 'interface'); c.set('network', 'v6only', 'proto', 'dhcpv6'); c.commit('network');
    c.set('firewall', 'wan', 'network', [...c.get('firewall', 'wan', 'network'), 'v6only']); c.commit('firewall');
    c = cur();
    check(!relay.ensure_companion(c, 'lan') && !relay.ensure_companion(c, 'away') && !relay.ensure_companion(c, 'v6only'),
          'none for lan, for a network outside the wan zone, for a DHCPv6 network');
    eq([c.get('network', 'lan6'), c.get('network', 'away6'), c.get('network', 'v6only6')], [null, null, null], 'nothing added');
    // one the user removed stays removed (pro-relay#4)
    c = committed(); relay.ensure_companion(c, 'home'); commit(c);
    c = committed(); c.delete('network', 'home6'); c.set('firewall', 'wan', 'network', filter(c.get('firewall', 'wan', 'network'), n => n != 'home6'));
    c.commit('network'); c.commit('firewall');
    c = cur();
    check(!relay.ensure_companion(c, 'home') && c.get('network', 'home6') == null, 'a companion the user removed is not made again');
});

// ---- the migration of a relay an update kept (prior#18, prior#23, pro-relay#3)
scenario('the migration', function() {
    // a relay from before the companion, and a disabled STA on another network of the wan zone
    configure(LUCI_STA + "config wifi-iface 'old'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'trip'\n\toption disabled '1'\n",
              "config interface 'home'\n\toption proto 'dhcp'\nconfig interface 'trip'\n\toption proto 'dhcp'\n",
              replace(ZONES, "\tlist network 'home'\n", "\tlist network 'home'\n\tlist network 'trip'\n"));
    check(relay.migrate(env), 'migrated');
    let c = committed();
    eq([c.get('network', 'home6', 'device'), relay.companion(c, 'home'), c.get('network', 'trip6'), c.get('network', 'home', relay.NOTE)],
       ['@home', 'home6', null, 'home6'], 'the relay\'s network only, committed and noted');
    check(!relay.migrate(env), 'the migration again: nothing');
    // the classic "wwan wwan6" (mobile data preferred): wwan6 is the companion, no wwan66
    configure("config wifi-iface 'wwan'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'wwan wwan6'\n\toption ifname 'wlan1'\n",
              "config interface 'wwan'\n\toption proto 'dhcp'\n\toption metric '200'\nconfig interface 'wwan6'\n\toption proto 'dhcpv6'\n");
    relay.migrate(env);
    c = committed();
    eq([c.get('network', 'wwan66'), relay.relay(c, null).companion, c.get('network', 'wwan', relay.NOTE)], [null, 'wwan6', 'wwan6'],
       'the user\'s wwan6 is the companion');
    // an STA in lan (a bridged client): no lan6
    configure("config wifi-iface 'cb'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'lan'\n\toption wds '1'\n", "");
    check(!relay.migrate(env) && committed().get('network', 'lan6') == null, 'no companion for lan');
    // a fresh image's first boot, before the radio's detection has written its wireless configuration: noted all the same
    configure("", IMAGE_NET, ZONES_WWAN2); fs.unlink(dir + '/config/wireless');
    check(relay.migrate(env) && committed().get('network', 'wwan', relay.NOTE) == 'wwan6', 'no wireless configuration yet: noted');
    // a fresh image: wwan6 shipped, no STA yet - noted, so that removing it before ever relaying is kept too
    configure("", IMAGE_NET, ZONES_WWAN2);
    check(relay.migrate(env), 'the shipped companion noted');
    eq(committed().get('network', 'wwan', relay.NOTE), 'wwan6', 'wwan noted');
    c = committed(); c.delete('network', 'wwan6'); c.commit('network');
    native.dispatch(cur(), bus, 'connect', ['Hotel', 'hotel-key', 'psk2'], env);
    eq([committed().get('wireless', 'wwan', 'network'), committed().get('network', 'wwan6')], ['wwan', null],
       'the relay page connects without bringing back the companion the user removed');
});

// ---- the migration with changes someone has staged (a hand-run migrate, a defaults script that leaves its changes
// staged): committed alone, as the device's companion is - theirs still staged, not committed
scenario('the migration with changes staged', function() {
    configure(LUCI_STA, "config interface 'home'\n\toption proto 'dhcp'\n");
    let c = cur(); c.set('network', 'lan', 'ipaddr', '10.9.9.1'); c.set('firewall', 'wan', 'input', 'ACCEPT');
    c.save('network'); c.save('firewall');
    check(relay.migrate(env), 'migrated');
    c = committed();
    eq([c.get('network', 'home6', 'proto'), c.get('network', 'home', relay.NOTE), index(c.get('firewall', 'wan', 'network'), 'home6') >= 0,
        c.get('network', 'lan', 'ipaddr'), c.get('firewall', 'wan', 'input')], ['dhcpv6', 'home6', true, null, null],
       'the companion committed, in its zone and noted; nothing of theirs');
    eq([cur().get('network', 'lan', 'ipaddr'), cur().get('firewall', 'wan', 'input')], ['10.9.9.1', 'ACCEPT'], 'theirs still staged');
    // only a note to add (the image's wwan6): the network committed, the firewall left as it was
    configure("", IMAGE_NET, ZONES_WWAN2);
    c = cur(); c.set('network', 'lan', 'ipaddr', '10.9.9.1'); c.save('network');
    check(relay.migrate(env), 'the shipped companion noted');
    eq([committed().get('network', 'wwan', relay.NOTE), committed().get('network', 'lan', 'ipaddr'), cur().get('network', 'lan', 'ipaddr'),
        fs.readfile(dir + '/config/firewall') == ZONES_WWAN2], ['wwan6', null, '10.9.9.1', true],
       'noted alone, theirs still staged; the firewall not written');
    // wireless as committed too: an STA only staged (a defaults script that left it so) is no relay yet - no companion
    // committed for it; its device's appearing gives it one
    configure("", "config interface 'home'\n\toption proto 'dhcp'\n");
    c = cur(); c.set('wireless', 'wifinet1', 'wifi-iface'); c.set('wireless', 'wifinet1', 'mode', 'sta');
    c.set('wireless', 'wifinet1', 'device', 'radio0'); c.set('wireless', 'wifinet1', 'network', 'home'); c.save('wireless');
    let done = relay.migrate(env);
    c = committed();
    eq([done, c.get('network', 'home6'), c.get('network', 'home', relay.NOTE), fs.readfile(dir + '/config/firewall') == ZONES,
        c.get('wireless', 'wifinet1'), cur().get('wireless', 'wifinet1', 'network')], [false, null, null, true, null, 'home'],
       'an STA only staged: nothing migrated, nothing written; it still staged');
});

// ---- the profile's own IPv6 route: the companion up while the relay holds the IPv4 default, down otherwise
scenario('the profile', function() {
    configure(LUCI_STA, "config interface 'home'\n\toption proto 'dhcp'\nconfig interface 'home6'\n\toption proto 'dhcpv6'\n\toption device '@home'\n");
    netifd = { wifinet1: 'phy0-sta0' };
    let p = relay.profile();
    eq([p.ipv6(env, 'phy0-sta0', false), autostart.home6, ifcalls()], [false, false, ['network.interface.home6 status', 'network.interface.home6 down']],
       'mobile data preferred: down');
    calls = [];
    eq([p.ipv6(env, 'phy0-sta0', false), ifcalls()], [false, ['network.interface.home6 status']], 'already down');
    // (uplink-share-uc#1, pro-relay#6) brought up: a new time for IPv6
    eq([p.ipv6(env, 'phy0-sta0', true), autostart.home6], [true, true], 'the relay has IPv4: up, and a new time for IPv6');
    eq(p.ipv6(env, 'phy0-sta0', true), false, 'already up: no new time');
    // (pro-relay#2) the daemon's first step with the relay ahead: a new time (it may start after the IPv4)
    eq([relay.profile().ipv6(env, 'phy0-sta0', true), relay.profile().ipv6(env, 'phy0-sta0', false)], [true, false],
       'a first step: a new time when the relay is ahead');
    // (pro-relay#4) the user turned it off: never up (down stays allowed)
    for (let off in [['auto', '0'], ['disabled', '1']]) {
        let c = committed(); c.set('network', 'home6', off[0], off[1]); c.commit('network');
        autostart.home6 = false; p = relay.profile(); p.ipv6(env, 'phy0-sta0', false); calls = [];
        eq([p.ipv6(env, 'phy0-sta0', true), autostart.home6, ifcalls()], [false, false, ['network.interface.home6 status']],
           'option ' + off[0] + ' ' + off[1] + ': never brought up, no new time');
        autostart.home6 = true;
        p.ipv6(env, 'phy0-sta0', false);
        eq(autostart.home6, false, 'option ' + off[0] + ' ' + off[1] + ': brought down');
        c = committed(); c.delete('network', 'home6', off[0]); c.commit('network');
    }
    // (pro-relay#5) the configuration at each step: a companion made while the daemon runs is followed
    configure(LUCI_STA, "config interface 'home'\n\toption proto 'dhcp'\n\toption metric '200'\n");
    netifd = { wifinet1: 'phy0-sta0' };
    p = relay.profile();
    p.ipv6(env, 'phy0-sta0', false);
    eq(ifcalls(), [], 'no companion: nothing');
    let c = committed(); relay.ensure_companion(c, 'home'); commit(c);
    autostart.home6 = true; calls = [];
    p.ipv6(env, 'phy0-sta0', false);
    eq([autostart.home6, ifcalls()], [false, ['network.interface.home6 status', 'network.interface.home6 down']], 'the new one brought down');
});

// ---- its device appears: the companion, the rules (whatever netifd named it), then the daemon; and goes
scenario('device added and removed', function() {
    // (pro-relay#1, prior#18, prior#23) LuCI's "Join network" on an image with wwan: wwan2, no companion
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    let r = relay.device_added(env, 'phy0-sta0');
    eq(r, { relay: true, device: 'phy0-sta0', registered: true }, 'the relay\'s device');
    let c = committed();
    eq([c.get('network', 'wwan26', 'proto'), c.get('network', 'wwan26', 'device'), index(c.get('firewall', 'wan', 'network'), 'wwan26') >= 0,
        c.get('network', 'wwan2', relay.NOTE)], ['dhcpv6', '@wwan2', true, 'wwan26'], 'its network\'s companion, committed');
    check(index(calls, 'network reload') >= 0 && index(calls, 'network reload') < index(calls, 'service set'), 'netifd reloaded, before the rules');
    eq([data.name, length(rules_of()), rules_of()[0].device], ['u30pro-relay', 7, 'phy0-sta0'], 'seven rules for phy0-sta0');
    eq(instance, { name: 'u30pro-relay-uplink', instances: { uplink: { command: ['/usr/libexec/u30pro-relay-share', 'watch', 'phy0-sta0'],
       respawn: ['3600', '5', '0'] } } }, 'the daemon for it');
    eq(fs.readfile(dir + P.devices), 'phy0-sta0\n', 'taken charge of (the net hotplug handles its going)');
    data = null; calls = [];
    r = relay.device_added(env, 'phy0-sta0');
    check(data == null && r.relay && index(calls, 'network reload') < 0, 'the daemon runs already: its rules are its own');
    eq(relay.device_added(env, 'wlan9'), { relay: false, registered: false }, 'another device: no relay, said so');
    eq(fs.readfile(dir + P.devices), 'phy0-sta0\n', 'not taken charge of');
    // gone: daemon, rules and pause go
    fs.writefile(dir + share.RECORD, '{ "by": "u30pro-relay", "ra": "relay", "staged_ra": "server", "staged_ra_lifetime": "0" }\n');
    relay.device_added(env, 'phy0-sta0');
    eq(relay.device_removed(env, 'wlan9'), { relay: false }, 'another device went: nothing');
    r = relay.device_removed(env, 'phy0-sta0');
    check(r.relay && r.withdrawn && instance == null && data == null, 'the relay\'s device went: daemon and rules gone');
    check(!fs.access(dir + share.RECORD) && !fs.access(dir + P.devices), 'and the LAN\'s IPv6 given back, nothing in charge');
    // a companion already there (the image's wwan6): noted, netifd not reloaded
    configure(PAGE_STA, IMAGE_NET);
    devices = { wlan1: true }; netifd = { wwan: 'wlan1' };
    eq(relay.device_added(env, 'wlan1').registered, true, 'the relay page\'s STA');
    eq([committed().get('network', 'wwan', relay.NOTE), index(calls, 'network reload')], ['wwan6', -1],
       'its companion there: noted, netifd not reloaded');

    // (pro-relay#0) the relay page's STA disconnected (disabled) and LuCI's on wwan2: LuCI's is the relay
    configure(replace(PAGE_STA, "\toption ssid 'Hotel'\n", "\toption ssid 'Hotel'\n\toption disabled '1'\n") + LUCI_WWAN2,
              IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    eq(relay.device_added(env, 'phy0-sta0'), { relay: true, device: 'phy0-sta0', registered: true }, 'a disabled STA beside: the active one is the relay');
    check(instance?.instances?.uplink?.command?.[2] == 'phy0-sta0' && length(rules_of()) == 7, 'its rules and its daemon');
    eq(native.status(cur(), bus).section, 'wifinet2', 'the relay page shows it');

    // two STAs that can be up, both with a device (none chosen): the first is the relay, the other closed, not open
    configure(LUCI_STA + LUCI_WWAN2, "config interface 'home'\n\toption proto 'dhcp'\n" + IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n",
              ZONES_WWAN2);
    netifd = { wifinet1: 'phy0-sta0', wifinet2: 'phy0-sta1' }; devices = { 'phy0-sta0': true, 'phy0-sta1': true };
    eq(relay.device_added(env, 'phy0-sta0').relay, true, 'the first is the relay');
    r = relay.device_added(env, 'phy0-sta1');
    eq(r, { relay: false, device: 'phy0-sta1', other: true, registered: true }, 'the second: another client interface\'s');
    let o = others['u30pro-sta-phy0_sta1'];
    eq([length(filter(o?.data?.firewall || [], e => e.type == 'rule')), o?.data?.firewall?.[2]?.device, instance.instances.uplink.command[2],
        rules_of()[0].device], [7, 'phy0-sta1', 'phy0-sta0', 'phy0-sta0'], 'the relay\'s rules for it too, under its own service; the daemon the relay\'s');
    eq(fs.readfile(dir + P.devices), 'phy0-sta0\nphy0-sta1\n', 'both taken charge of');
    // the relay's goes (disabled): the other becomes the relay
    c = committed(); c.set('wireless', 'wifinet1', 'disabled', '1'); c.commit('wireless');
    devices['phy0-sta0'] = false; netifd = { wifinet2: 'phy0-sta1' };
    r = relay.device_removed(env, 'phy0-sta0');
    eq([r.relay, instance?.instances?.uplink?.command?.[2], rules_of()[0].device, length(keys(others))], [true, 'phy0-sta1', 'phy0-sta1', 0],
       'the other now the relay: its rules and daemon, its closing gone');
    relay.device_removed(env, 'phy0-sta1');
    check(instance == null && data == null && !fs.access(dir + P.devices), 'then gone too');
    // fw4 would not take the closing: what it was handed still goes with the device
    configure(LUCI_STA + LUCI_WWAN2, "config interface 'home'\n\toption proto 'dhcp'\n" + IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n",
              ZONES_WWAN2);
    netifd = { wifinet1: 'phy0-sta0', wifinet2: 'phy0-sta1' }; devices = { 'phy0-sta0': true, 'phy0-sta1': true };
    relay.device_added(env, 'phy0-sta0');
    refuse = true;
    eq(relay.device_added(env, 'phy0-sta1'), { relay: false, device: 'phy0-sta1', other: true, registered: false }, 'refused, said so');
    refuse = false;
    eq([relay.device_removed(env, 'phy0-sta1').other, length(keys(others))], [true, 0], 'withdrawn when it goes');
});

// ---- the pause committed with the change files meanwhile (uci commit): dhcp.lan's own back at the relay's leave, in a
// commit of its own; another editor's staged change still staged and uncommitted
scenario('a pause committed meanwhile', function() {
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    relay.device_added(env, 'phy0-sta0');
    check(share.pause(env, P.name), 'the LAN\'s IPv6 paused');
    let c = cur(); c.load('dhcp'); c.commit('dhcp');
    c = cur(); c.set('dhcp', 'lan', 'leasetime', '1h'); c.save('dhcp');
    eq(map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), ['server', '0', P.name], 'the pause committed');
    relay.device_removed(env, 'phy0-sta0');
    eq([...map(['ra', 'ra_lifetime', share.MARK, 'leasetime'], k => committed().get('dhcp', 'lan', k)), cur().get('dhcp', 'lan', 'leasetime')],
       ['relay', null, null, null, '1h'], 'undone at the relay\'s leave; the other change staged, not committed');
    check(!fs.access(dir + share.RECORD), 'the record gone');
});

// ---- the pause still staged when the relay's device goes (a disconnect while its network has no IPv6): uci's own
// revert of the pause's options and of its mark, nothing committed; another editor's staged change still staged
scenario('a staged pause given back when the device goes', function() {
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    relay.device_added(env, 'phy0-sta0');
    share.watch(env, relay.profile(), 'phy0-sta0'); settle();
    K = v4('phy0-sta0'); route4 = 'phy0-sta0'; event(20, { dev: 'phy0-sta0', family: 2 }); expire_grace();
    let c = cur(); c.set('dhcp', 'lan', 'leasetime', '1h'); c.save('dhcp');
    eq([paused(), ...map(['ra', 'ra_lifetime', share.MARK], k => cur().get('dhcp', 'lan', k)), committed().get('dhcp', 'lan', 'ra')],
       [true, 'server', '0', P.name, 'relay'], 'a network without IPv6: paused, staged only');
    cmds = [];
    relay.device_removed(env, 'phy0-sta0');
    eq([paused(), ...map(['ra', 'ra_lifetime', share.MARK, 'leasetime'], k => cur().get('dhcp', 'lan', k))], [false, 'relay', null, null, '1h'],
       'given back: the pause\'s options and its mark reverted, the other change still staged');
    eq([...map(['ra', 'ra_lifetime', share.MARK, 'leasetime'], k => committed().get('dhcp', 'lan', k)),
        filter(split(fs.readfile(UCI + '/dhcp') || '', '\n'), l => length(l))], ['relay', null, null, null, ["dhcp.lan.leasetime='1h'"]],
       'nothing committed; only theirs staged');
    check(index(cmds, '/etc/init.d/odhcpd reload') >= 0, 'odhcpd reloaded');
});

// ---- the relay page's backend
scenario('the relay page', function() {
    configure("", "config interface 'wwan'\n\toption proto 'dhcp'\n\toption metric '40'\n");
    let reply = native.dispatch(cur(), bus, 'connect', ['Hotel', 'hotel-key', 'psk2'], env);
    check(reply.pending, 'connect accepted');
    let c = committed();
    eq([c.get('wireless', 'wwan', 'network'), c.get('wireless', 'wwan', 'ifname'), relay.companion(c, 'wwan'), c.get('network', 'wwan', relay.NOTE)],
       ['wwan', 'wlan1', 'wwan6', 'wwan6'], 'a STA on wwan with its companion, noted');
    check(index(calls, 'network reload') >= 0 && data == null, 'its device does not exist yet: its rules come when it appears');
    // up with its device there (a reconnect): the rules (and the daemon) before netifd's reload, under the relay's lock
    devices = { wlan1: true }; netifd = { wwan: 'wlan1' }; calls = []; cmds = [];
    native.dispatch(cur(), bus, 'up', [], env);
    check(length(rules_of()) == 7 && index(calls, 'service set') < index(calls, 'network reload'), 'the rules before the reload');
    eq(filter(cmds, x => match(x, /^(lock|unlock)/)), ['lock ' + P.lock + ' (wait)', 'unlock'], 'under the relay\'s lock');
    // fw4 would not take them: nothing saved
    instance = null; data = null; refuse = true; calls = [];
    let why = fails(() => native.dispatch(cur(), bus, 'connect', ['Hotel2', 'hotel-key', 'psk2'], env), 'connect without the rules');
    check(index(why, 'would not take the relay rules') >= 0, 'the reason: ' + why);
    eq([committed().get('wireless', 'wwan', 'ssid'), index(calls, 'network reload')], ['Hotel', -1], 'nothing saved, no reload');
    refuse = false;
    // fw4 not running: nothing saved
    fw4 = false;
    why = fails(() => native.dispatch(cur(), bus, 'connect', ['Hotel2', 'hotel-key', 'psk2'], env), 'connect without fw4');
    check(index(why, 'firewall is not running') >= 0 && committed().get('wireless', 'wwan', 'ssid') == 'Hotel', 'no firewall: nothing saved');
    fw4 = true;
    // the device of an STA that is off, still there (netifd removes it, and makes it again for the reload): its rules
    // come from the net hotplug
    instance = null; data = null; calls = []; fs.unlink(dir + P.state);
    c = committed(); c.set('wireless', 'wwan', 'disabled', '1'); c.commit('wireless');
    native.dispatch(cur(), bus, 'up', [], env);
    eq([committed().get('wireless', 'wwan', 'disabled'), data, index(calls, 'network reload') >= 0], ['0', null, true], 'saved; no rules yet');
    // a STA whose network is no interface: refused before anything is saved
    c = committed(); c.set('wireless', 'wwan', 'network', 'gone'); c.set('wireless', 'wwan', 'disabled', '1'); c.commit('wireless');
    why = fails(() => native.dispatch(cur(), bus, 'up', [], env), 'up without a network');
    check(index(why, 'no network interface') >= 0 && committed().get('wireless', 'wwan', 'disabled') == '1', 'no network: nothing saved');
    // another STA's device is the relay's: refused, nothing saved
    c = committed(); c.set('wireless', 'wwan', 'network', 'wwan'); c.set('wireless', 'wwan', 'disabled', '0'); c.commit('wireless');
    c = committed(); c.set('wireless', 'wifinet1', 'wifi-iface'); c.set('wireless', 'wifinet1', 'mode', 'sta'); c.set('wireless', 'wifinet1', 'device', 'radio0');
    c.set('wireless', 'wifinet1', 'network', 'wwan'); c.set('wireless', 'wifinet1', 'ssid', 'Home'); c.commit('wireless');
    netifd = { wwan: 'wlan1', wifinet1: 'phy0-sta0' }; devices = { wlan1: true, 'phy0-sta0': true }; data = null; instance = null;
    fs.unlink(dir + P.state);
    relay.device_added(env, 'phy0-sta0');
    c = committed(); c.set('unisoc_modem', 'main', 'wifi_client_iface', 'wwan'); c.commit('unisoc_modem');
    c = committed(); c.set('wireless', 'wwan', 'ssid', 'Hotel2'); c.commit('wireless');
    why = fails(() => native.dispatch(cur(), bus, 'connect', ['Hotel', 'hotel-key', 'psk2'], env), 'connect while another STA\'s device is the relay\'s');
    check(index(why, 'Another client interface') >= 0 && committed().get('wireless', 'wwan', 'ssid') == 'Hotel2', 'refused, nothing saved: ' + why);
    // LuCI's STA on its own network, named by netifd: up with its network's companion; the rules for phy0-sta0 when it
    // appears
    configure(LUCI_STA + "\toption disabled '1'\n", "config interface 'home'\n\toption proto 'dhcp'\n");
    netifd = { wifinet1: 'phy0-sta0' };
    native.dispatch(cur(), bus, 'up', [], env);
    eq([relay.companion(committed(), 'home'), committed().get('wireless', 'wifinet1', 'disabled'), data], ['home6', '0', null],
       'LuCI\'s STA: its network\'s companion, up');
    devices = { 'phy0-sta0': true };
    relay.device_added(env, 'phy0-sta0');
    eq(rules_of()[0].device, 'phy0-sta0', 'its rules on its device');
    eq(native.status(cur(), bus).device, 'phy0-sta0', 'status: netifd\'s name');
    // forget: saved and reloaded; the rules go once the device has (the net hotplug)
    calls = [];
    native.dispatch(cur(), bus, 'forget', [], env);
    check(index(calls, 'network reload') >= 0 && index(calls, 'service delete') < 0 && data != null, 'forget: the radio leaves first');
    relay.device_removed(env, 'phy0-sta0');
    check(data == null, 'then its rules');
    // a STA with no ifname nor netifd's: no device in status
    configure(LUCI_STA + "\toption disabled '1'\n", "config interface 'home'\n\toption proto 'dhcp'\n");
    eq(native.status(cur(), bus).device, null, 'status: no device assumed');
    // several STA sections: the one that can be up, else the page's own, else the user has to choose
    configure(replace(PAGE_STA, "\toption ssid 'Hotel'\n", "\toption ssid 'Hotel'\n\toption disabled '1'\n") + LUCI_STA + "\toption disabled '1'\n",
              "config interface 'wwan'\n\toption proto 'dhcp'\nconfig interface 'home'\n\toption proto 'dhcp'\n");
    eq(native.status(cur(), bus).section, 'wwan', 'none can be up: the page\'s own');
    c = committed(); c.rename('wireless', 'wwan', 'trip'); c.commit('wireless');
    fails(() => native.status(cur(), bus), 'several, none can be up, none the page\'s: choose');
});

// ---- the daemon (mu300.uplink-share's watch with the relay's profile)
scenario('a new time when the companion comes up', function() {
    // (uplink-share-uc#1, pro-relay#6) mobile data preferred, the relay's IPv4 up; then Wi-Fi preferred with no IPv4 change
    for (let has6 in [true, false]) {
        configure(PAGE_STA, IMAGE_NET);
        route4 = 'sipa_eth0';
        share.watch(env, relay.profile(), 'wlan1'); settle();
        K = v4('wlan1', 200); event(20, { dev: 'wlan1', family: 2 }); expire_grace();
        eq([autostart.wwan6, paused(), ra()], [false, false, 'relay'], 'mobile data preferred: companion down, not paused');
        route4 = 'wlan1';
        event(24, { oif: 'wlan1', family: 2, dst: null });
        eq([autostart.wwan6, graces(), paused(), ra()], [true, 1, false, 'relay'], 'Wi-Fi preferred: companion up, a new time, no pause meanwhile');
        if (has6) {
            add_v6('wlan1', 'wwan6'); event(20, { dev: 'wlan1', family: 10 });
            expire_grace();
            eq([paused(), ra(), share.registered(env, P).share6], [false, 'relay', true], 'its IPv6 within the time: shared, never paused');
        } else {
            expire_grace();
            eq([paused(), ra()], [true, 'server'], 'no IPv6 when the time is over: paused');
        }
    }
});
scenario('the daemon\'s first step', function() {
    // (pro-relay#2) the daemon starts with the relay's IPv4 already there (a respawn, a boot): a new time, no pause at once
    configure(PAGE_STA, IMAGE_NET);
    K = v4('wlan1', 40); route4 = 'wlan1';
    share.watch(env, relay.profile(), 'wlan1'); settle();
    eq([graces(), paused(), ra()], [1, false, 'relay'], 'first step with IPv4: a new time');
    expire_grace();
    eq([paused(), ra()], [true, 'server'], 'paused once it is over');
    // a reboot while paused: the record stays, its staged values are gone; the daemon's first step comes first
    configure(PAGE_STA, IMAGE_NET);
    fs.writefile(dir + share.RECORD, '{"by":"u30pro-relay","ra":"relay","ra_lifetime":null,"staged_ra":"server","staged_ra_lifetime":"0"}\n');
    K = v4('wlan1', 40); route4 = 'wlan1';
    share.watch(env, relay.profile(), 'wlan1'); settle();
    eq([paused(), graces()], [false, 1], 'the stale record given back at the first step');
    expire_grace();
    eq([paused(), ra(), cur().get('dhcp', 'lan', 'ra_lifetime')], [true, 'server', '0'], 'a hotel without IPv6: paused again');
    // the staged pause reverted by someone (uci revert dhcp): the next decision stages it again
    fs.writefile(UCI + '/dhcp', '');
    event(20, { dev: 'wlan1', family: 2 });
    eq([paused(), ra(), cur().get('dhcp', 'lan', 'ra_lifetime')], [true, 'server', '0'], 'a reverted pause staged again');
});
scenario('a companion the user turned off', function() {
    // (pro-relay#4) auto 0: never brought up; the relay offers no IPv6, the usual rules
    configure(PAGE_STA, IMAGE_NET + "\toption auto '0'\n");
    autostart.wwan6 = false;
    share.watch(env, relay.profile(), 'wlan1'); settle();
    K = v4('wlan1', 40); route4 = 'wlan1'; event(20, { dev: 'wlan1', family: 2 });
    eq([autostart.wwan6, index(ifcalls(), 'network.interface.wwan6 up'), graces(), paused()], [false, -1, 1, false], 'not brought up; the time from its IPv4');
    expire_grace();
    eq([autostart.wwan6, paused()], [false, true], 'no IPv6 then: paused');
});
scenario('a relay LuCI joined, on a network with IPv6', function() {
    // (pro-relay#1, prior#18, prior#23) wwan2 gets its companion when the device appears; the LAN's IPv6 goes through it
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    relay.device_added(env, 'phy0-sta0');
    share.watch(env, relay.profile(), 'phy0-sta0'); settle();
    K = v4('phy0-sta0'); route4 = 'phy0-sta0'; event(20, { dev: 'phy0-sta0', family: 2 });
    add_v6('phy0-sta0', 'wwan26'); event(20, { dev: 'phy0-sta0', family: 10 });
    expire_grace();
    eq([paused(), ra(), share.registered(env, P)?.share6], [false, 'relay', true], 'its companion\'s IPv6 shared, never paused');
});

// ---- the LAN without an IPv6 prefix (relayed, its addresses are the carrier's: mobile data off, IPv4-only, its bearer
// lost): nowhere for its IPv6 to go through the relay either - paused once the time is over, though the relay has IPv6;
// shared once the carrier's prefix is back
scenario('no LAN prefix: paused', function() {
    configure(PAGE_STA, IMAGE_NET);
    netifd = { wwan: 'wlan1' }; lan6 = [];
    share.watch(env, relay.profile(), 'wlan1'); settle();
    K = v4('wlan1', 40); route4 = 'wlan1'; event(20, { dev: 'wlan1', family: 2 });
    add_v6('wlan1', 'wwan6'); event(20, { dev: 'wlan1', family: 10 });
    eq([paused(), graces(), share.registered(env, P)?.share6], [false, 1, false], 'the relay\'s IPv6 within its time: not paused, not shared');
    expire_grace();
    eq([paused(), ra(), share.registered(env, P)?.share6], [true, 'server', false], 'the LAN without a prefix: paused, not shared');
    lan6 = [LAN6]; event(24, LAN6);
    eq([paused(), ra(), share.registered(env, P)?.share6], [false, 'relay', true], 'the carrier\'s prefix back: shared, given back');
});

// ---- what someone else has staged (the CLI, a script: uci's shared change files) stays theirs
scenario('changes someone has staged', function() {
    // their network and firewall changes, not committed; then the device of LuCI's STA on wwan2 (no companion) appears
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    let c = cur(); c.set('network', 'lan', 'ipaddr', '10.9.9.1'); c.set('firewall', 'wan', 'input', 'ACCEPT');
    c.save('network'); c.save('firewall');
    // (in the fixture's /tmp/.uci: libuci applies it in every context, a cursor with a save directory of its own too)
    let r = relay.device_added(env, 'phy0-sta0');
    c = committed();
    eq([c.get('network', 'lan', 'ipaddr'), c.get('firewall', 'wan', 'input')], [null, null], 'nothing of theirs committed');
    eq([cur().get('network', 'lan', 'ipaddr'), cur().get('firewall', 'wan', 'input')], ['10.9.9.1', 'ACCEPT'], 'theirs still staged');
    eq([r.registered, relay.companion(c, 'wwan2'), index(c.get('firewall', 'wan', 'network'), 'wwan26') >= 0, c.get('network', 'wwan2', relay.NOTE)],
       [true, 'wwan26', true, 'wwan26'], 'the companion committed, alone');
    eq(index(calls, 'network reload'), -1, 'netifd not reloaded: that would put their network changes into effect');
    // a wireless change staged: the same (a reload applies those too); a firewall change alone: reloaded
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    c = cur(); c.set('wireless', 'ap0', 'ssid', 'Other'); c.save('wireless');
    relay.device_added(env, 'phy0-sta0');
    eq([relay.companion(committed(), 'wwan2'), index(calls, 'network reload'), committed().get('wireless', 'ap0', 'ssid'), cur().get('wireless', 'ap0', 'ssid')],
       ['wwan26', -1, 'AP', 'Other'], 'a wireless change staged: the companion saved, netifd not reloaded, the change only staged');
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    c = cur(); c.set('firewall', 'wan', 'input', 'ACCEPT'); c.save('firewall');
    relay.device_added(env, 'phy0-sta0');
    eq([relay.companion(committed(), 'wwan2'), index(calls, 'network reload') >= 0, committed().get('firewall', 'wan', 'input')],
       ['wwan26', true, null], 'a firewall change alone: netifd reloaded, the change not committed');
    // the companion decided on wireless as committed too: the STA lists the user's own dhcpv6 network, and their removal
    // of it from the STA is only staged - that network is still the companion (noted), no second one is committed
    configure(replace(LUCI_WWAN2, "\toption network 'wwan2'\n", "\toption network 'wwan2 mine6'\n"),
              IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\nconfig interface 'mine6'\n\toption proto 'dhcpv6'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    c = cur(); c.set('wireless', 'wifinet2', 'network', 'wwan2'); c.save('wireless');
    r = relay.device_added(env, 'phy0-sta0');
    c = committed();
    eq([r.relay, c.get('network', 'wwan26'), index(c.get('firewall', 'wan', 'network'), 'wwan26'), c.get('network', 'wwan2', relay.NOTE),
        c.get('wireless', 'wifinet2', 'network'), cur().get('wireless', 'wifinet2', 'network'), index(calls, 'network reload')],
       [true, null, -1, 'mine6', 'wwan2 mine6', 'wwan2', -1],
       'the STA\'s networks as staged: the user\'s mine6 noted as its companion, no wwan26; their change still staged');
});

// ---- a network deleted and made again under the same name is a new one: its companion (the note went with it)
scenario('a network made again', function() {
    // LuCI's "Join network" on wwan2 (the image's wwan and wwan6 noted at its first boot): wwan26 when its device appears
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    relay.migrate(env);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    relay.device_added(env, 'phy0-sta0');
    eq(relay.companion(committed(), 'wwan2'), 'wwan26', 'the first join: its companion');
    relay.device_removed(env, 'phy0-sta0');
    // the user deletes that STA, its network and the companion in LuCI; a later "Join network" takes the free wwan2 again
    let c = committed();
    c.delete('wireless', 'wifinet2'); c.delete('network', 'wwan2'); c.delete('network', 'wwan26');
    c.set('firewall', 'wan', 'network', filter(c.get('firewall', 'wan', 'network'), n => !(n in ['wwan2', 'wwan26'])));
    commit(c);
    c = committed();
    c.set('wireless', 'wifinet3', 'wifi-iface'); c.set('wireless', 'wifinet3', 'device', 'radio0'); c.set('wireless', 'wifinet3', 'mode', 'sta');
    c.set('wireless', 'wifinet3', 'network', 'wwan2'); c.set('wireless', 'wifinet3', 'ssid', 'Cafe');
    c.set('network', 'wwan2', 'interface'); c.set('network', 'wwan2', 'proto', 'dhcp');
    c.set('firewall', 'wan', 'network', [...c.get('firewall', 'wan', 'network'), 'wwan2']);
    commit(c);
    netifd = { wifinet3: 'phy0-sta0' }; calls = [];
    relay.device_added(env, 'phy0-sta0');
    c = committed();
    eq([relay.companion(c, 'wwan2'), c.get('network', 'wwan2', relay.NOTE), index(calls, 'network reload') >= 0], ['wwan26', 'wwan26', true],
       'the new wwan2: its companion');
    share.watch(env, relay.profile(), 'phy0-sta0'); settle();
    K = v4('phy0-sta0'); route4 = 'phy0-sta0'; event(20, { dev: 'phy0-sta0', family: 2 });
    add_v6('phy0-sta0', 'wwan26'); event(20, { dev: 'phy0-sta0', family: 10 });
    expire_grace();
    eq([paused(), ra(), share.registered(env, P)?.share6], [false, 'relay', true], 'on a network with IPv6: shared, never paused');
    // the relay page's own: the user deletes wwan and wwan6, and the page's "connect" makes wwan again - and wwan6
    configure("", IMAGE_NET, ZONES_WWAN2);
    relay.migrate(env);
    c = committed(); c.delete('network', 'wwan'); c.delete('network', 'wwan6');
    c.set('firewall', 'wan', 'network', filter(c.get('firewall', 'wan', 'network'), n => !(n in ['wwan', 'wwan6'])));
    commit(c);
    native.dispatch(cur(), bus, 'connect', ['Hotel', 'hotel-key', 'psk2'], env);
    c = committed();
    eq([c.get('network', 'wwan', 'proto'), relay.companion(c, 'wwan'), index(c.get('firewall', 'wan', 'network'), 'wwan6') >= 0,
        c.get('network', 'wwan', relay.NOTE)], ['dhcp', 'wwan6', true, 'wwan6'], 'the page\'s new wwan: wwan6 with it');
});

// ---- the daemon started again (procd's respawn) while the LAN's IPv6 is paused, nothing else changed: still paused
scenario('a respawn while paused', function() {
    configure(PAGE_STA, IMAGE_NET);
    netifd = { wwan: 'wlan1' };
    share.watch(env, relay.profile(), 'wlan1'); settle();
    K = v4('wlan1', 40); route4 = 'wlan1'; event(20, { dev: 'wlan1', family: 2 }); expire_grace();
    eq([paused(), ra()], [true, 'server'], 'a network without IPv6: paused');
    listeners = []; timers = []; cmds = [];
    share.watch(env, relay.profile(), 'wlan1'); settle();
    let reloads = () => length(filter(cmds, x => x == '/etc/init.d/odhcpd reload'));
    eq([paused(), ra(), graces(), reloads()], [true, 'server', 0, 0], 'respawned: the pause kept, no new time, odhcpd not reloaded');
    expire_grace();
    eq([paused(), ra(), reloads()], [true, 'server', 0], 'and so it stays');
    // the LAN a server already: the pause staged only the router lifetime
    configure(PAGE_STA, IMAGE_NET);
    let c = committed(); c.set('dhcp', 'lan', 'ra', 'server'); c.commit('dhcp');
    netifd = { wwan: 'wlan1' };
    share.watch(env, relay.profile(), 'wlan1'); settle();
    K = v4('wlan1', 40); route4 = 'wlan1'; event(20, { dev: 'wlan1', family: 2 }); expire_grace();
    eq([paused(), cur().get('dhcp', 'lan', 'ra_lifetime')], [true, '0'], 'a server LAN without IPv6 through the relay: paused');
    listeners = []; timers = []; cmds = [];
    share.watch(env, relay.profile(), 'wlan1'); settle();
    eq([paused(), cur().get('dhcp', 'lan', 'ra_lifetime'), graces(), reloads()], [true, '0', 0, 0], 'respawned: the pause kept');
});

// ---- the relay page's "up" for LuCI's STA without a companion, its device there: the companion made and saved once
scenario('the page with the device there', function() {
    configure(LUCI_WWAN2, IMAGE_NET + "config interface 'wwan2'\n\toption proto 'dhcp'\n", ZONES_WWAN2);
    netifd = { wifinet2: 'phy0-sta0' }; devices = { 'phy0-sta0': true };
    native.dispatch(cur(), bus, 'up', [], env);
    let c = committed(), on = [];
    c.foreach('network', 'interface', s => { if (s.device == '@wwan2') push(on, s['.name']); });
    eq([on, c.get('network', 'wwan2', relay.NOTE), filter(c.get('firewall', 'wan', 'network'), n => n == 'wwan26'),
        length(filter(calls, x => x == 'network reload')), length(rules_of())], [['wwan26'], 'wwan26', ['wwan26'], 1, 7],
       'one companion, one note, one zone entry, netifd reloaded once (the page\'s), the rules');
});

// ---- the page changes nothing in unisoc_modem: a change another page left pending there neither stops it nor is saved
scenario('a modem setting pending', function() {
    configure(replace(PAGE_STA, "\toption ssid 'Hotel'\n", "\toption ssid 'Hotel'\n\toption disabled '1'\n"), IMAGE_NET);
    let c = cur(); c.set('unisoc_modem', 'main', 'wifi_device', 'wlan9');
    native.dispatch(c, bus, 'up', [], env);
    eq([committed().get('wireless', 'wwan', 'disabled'), committed().get('unisoc_modem', 'main', 'wifi_device'), length(c.changes('unisoc_modem') || {})],
       ['0', null, 1], 'up saved; the modem setting still pending, not committed');
});

if (all) {
    printf('U30 Pro relay sharing: %d assertions passed; %d scenarios failed\n%s', passed, length(failed), join('', map(failed, f => '  ' + f + '\n')));
    exit(length(failed) ? 1 : 0);
}
printf('U30 Pro relay sharing: %d assertions passed; mock ubus, fw4 and kernel, real uci\n', passed);
