// mu300.relay-share (the U30 Pro relay's profile on mu300.uplink-share) and wifi-native's use of it, with real uci on a
// scratch configuration (staged changes in /tmp/.uci, as on the device: the runner gives the fixture one of its own, a
// tmpfs in a private mount namespace, marked .fixture) and a mock ubus (netifd, procd), fw4 and nft.
import * as fs from 'fs';
import { cursor } from 'uci';
import * as share from 'mu300.uplink-share';
import * as relay from 'mu300.relay-share';
import * as native from 'mu300.wifi-native';
const dir = ARGV[0], UCI = '/tmp/.uci';
let passed = 0;
function check(ok, message) { if (!ok) die('FAIL: ' + message + '\n'); passed++; }
function eq(a, b, message) { check(sprintf('%J', a) == sprintf('%J', b), message + ': ' + sprintf('%J', a) + ' != ' + sprintf('%J', b)); }
function fails(fn, message) { try { fn(); } catch (e) { passed++; return '' + e; } die('FAIL: expected a refusal: ' + message + '\n'); }
check(fs.access(UCI + '/.fixture'), 'a /tmp/.uci of its own (never the host\'s shared change files)');
for (let d in ['config', 'var', 'var/run', 'etc', 'etc/mu300']) fs.mkdir(dir + '/' + d);
function configure(wireless, network) {
    fs.writefile(dir + '/config/wireless', "config wifi-device 'radio0'\n\toption type 'mac80211'\nconfig wifi-iface 'ap0'\n\toption mode 'ap'\n\toption device 'radio0'\n\toption network 'lan'\n\toption ssid 'AP'\n" + wireless);
    fs.writefile(dir + '/config/network', "config interface 'lan'\n\toption proto 'static'\nconfig interface 'wan'\n\toption proto 'mu300cell'\n\toption metric '100'\n" + network);
    fs.writefile(dir + '/config/firewall', "config zone 'lan'\n\toption name 'lan'\n\tlist network 'lan'\nconfig zone 'wan'\n\toption name 'wan'\n\tlist network 'wan'\n\tlist network 'wwan'\n\tlist network 'home'\n\toption masq6 '1'\n");
    fs.writefile(dir + '/config/dhcp', "config dhcp 'lan'\n\toption interface 'lan'\n\toption ra 'relay'\n");
    fs.writefile(dir + '/config/unisoc_modem', "config modem 'main'\n");
    for (let f in fs.lsdir(UCI) || []) if (f != '.fixture') fs.unlink(UCI + '/' + f);
}
let cur = () => cursor(dir + '/config');
// the configuration as committed (each package loaded by its path: no change files), as LuCI's sessions see it
let committed = () => { let c = cursor(dir + '/config'); for (let p in ['wireless', 'network', 'firewall', 'dhcp', 'unisoc_modem']) c.load(dir + '/config/' + p); return c; };

// netifd (wireless status: NETIFD, the STA section's device; interfaces), procd, fw4, nft
let netifd = {}, autostart = {}, devices = {}, refuse = false, fw4 = true, data = null, instance = null, calls = [], cmds = [];
let bus = { call: function(object, method, args) {
    push(calls, object + ' ' + method);
    if (object == 'network.wireless') return { radio0: { interfaces: map(keys(netifd), s => ({ section: s, ifname: netifd[s] })) } };
    let m = match(object, /^network\.interface\.(.+)$/);
    if (m && method == 'status') return { up: true, autostart: autostart[m[1]] ?? true };
    if (m && method in ['up', 'down']) { autostart[m[1]] = method == 'up'; return null; }
    if (object == 'service' && method == 'set') { if (args.instances) instance = args; else data = args; }
    if (object == 'service' && method == 'delete') { if (args.name == relay.PROFILE.procd.service) instance = null; else data = null; }
    if (object == 'service' && method == 'list') {
        let out = {};
        if (instance) out[instance.name] = { instances: { uplink: { running: true, command: instance.instances.uplink.command } } };
        return out;
    }
    if (object == 'iwinfo') return {};
    return null;
} };
let env = { bus,
    // the module's own commits: PKG as committed (the module's committed(), in the scratch configuration)
    cursor: pkg => pkg ? share.committed({ cursor }, dir + '/config', pkg) : cur(),
    run: function(cmd) {
        push(cmds, cmd);
        if (cmd == 'nft list table inet fw4') {
            if (!fw4) return { code: 1, out: '' };
            let lines = [];
            if (data && !refuse) for (let e in data.data.firewall) if (e.type == 'rule') push(lines, '\t\tcomment "!fw4: ubus:' + data.name + '[*] rule"');
            return { code: 0, out: join('\n', lines) };
        }
        return { code: 0, out: '' };
    },
    exec: function(cmd) { push(cmds, cmd); return cmd == 'fw4 -q reload' && refuse ? 1 : 0; },
    kernel: () => ({ addrs: [], routes: [] }),
    route4: () => null,
    exists: path => match(path, /^\/sys\/class\/net\//) ? !!devices[substr(path, 15)] : fs.access(dir + path),
    read: path => fs.readfile(dir + path),
    unlink: path => fs.unlink(dir + path),
    write: function(path, text) { return fs.writefile(dir + path, text) == length(text); },
    lock: function(path, wait) { push(cmds, 'lock ' + path + (wait ? ' (wait)' : '')); return { close: () => push(cmds, 'unlock') }; },
    log: msg => null
};
let rules_of = () => filter(data.data.firewall, e => e.type == 'rule');
const P = relay.PROFILE;

// ---- the relay: its STA, network, companion and the device netifd names
configure("config wifi-iface 'wwan'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'wwan'\n\toption ifname 'wlan1'\n\toption ssid 'Hotel'\n",
          "config interface 'wwan'\n\toption proto 'dhcp'\n\toption metric '40'\n");
eq(relay.relay(cur(), null), { section: 'wwan', radio: 'radio0', network: 'wwan', companion: null, device: 'wlan1' }, 'the relay page\'s STA');
// LuCI's "Join network": no ifname, a network of its own name; netifd names the device phyN-staM
configure("config wifi-iface 'wifinet1'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'home'\n\toption ssid 'Home'\n",
          "config interface 'home'\n\toption proto 'dhcp'\n");
eq(relay.relay(cur(), null)?.device, null, 'no ifname and no netifd: no device');
netifd = { wifinet1: 'phy0-sta0' };
eq(relay.relay(cur(), bus), { section: 'wifinet1', radio: 'radio0', network: 'home', companion: null, device: 'phy0-sta0' },
   'netifd\'s name for a STA without an ifname, on its own network');
let c = cur(); c.set('network', 'home', 'mtu', '1500'); c.save('network');
// two STAs: the chosen one, or none
c = committed(); c.set('wireless', 'second', 'wifi-iface'); c.set('wireless', 'second', 'mode', 'sta'); c.set('wireless', 'second', 'network', 'wwan'); c.commit('wireless');
eq(relay.relay(cur(), bus), null, 'two STAs, none chosen: no relay');
c = committed(); c.set('unisoc_modem', 'main', 'wifi_client_iface', 'wifinet1'); c.commit('unisoc_modem');
eq(relay.relay(cur(), bus)?.network, 'home', 'the chosen one');
c = committed(); c.delete('wireless', 'second'); c.delete('unisoc_modem', 'main', 'wifi_client_iface'); c.commit('wireless'); c.commit('unisoc_modem');
c = committed(); c.set('wireless', 'wifinet1', 'network', 'nowhere'); c.commit('wireless');
eq(relay.relay(cur(), bus), null, 'a network that is no interface: no relay');
c = committed(); c.set('wireless', 'wifinet1', 'network', 'home'); c.commit('wireless');

// ---- the IPv6 companion, and the migration of a relay an update kept
c = cur();
check(relay.ensure_companion(c, 'home'), 'a companion added');
eq([c.get('network', 'home6'), c.get('network', 'home6', 'proto'), c.get('network', 'home6', 'device'), c.get('network', 'home6', 'reqaddress'),
    c.get('network', 'home6', 'reqprefix'), c.get('network', 'home6', 'sourcefilter'), c.get('network', 'home6', 'metric')],
   ['interface', 'dhcpv6', '@home', 'try', 'no', '0', null], 'proto dhcpv6 on @home, for every source (no metric: the RA\'s priority sets the route\'s)');
check(index(c.get('firewall', 'wan', 'network'), 'home6') >= 0, 'in the zone of its network');
check(!relay.ensure_companion(c, 'home'), 'not twice');
eq(relay.companion(c, 'home'), 'home6', 'found by its device');
c.revert('network'); c.revert('firewall');
c = committed(); c.set('network', 'home6', 'interface'); c.set('network', 'home6', 'proto', 'static'); c.commit('network');
check(!relay.ensure_companion(cur(), 'home'), 'a name the user took stays theirs');
c = committed(); c.delete('network', 'home6'); c.commit('network');
check(relay.migrate(cur()), 'migrated');
eq([committed().get('network', 'home6', 'device'), relay.companion(committed(), 'home')], ['@home', 'home6'], 'committed by the migration');
check(!relay.migrate(cur()), 'the migration again: nothing');
// the profile's own IPv6 route: the companion up while the relay holds the IPv4 default, down otherwise
let p = relay.profile(cur(), bus);
calls = [];
p.ipv6(env, 'phy0-sta0', false);
eq([autostart.home6, calls], [false, ['network.interface.home6 status', 'network.interface.home6 down']], 'mobile data preferred: down');
calls = [];
p.ipv6(env, 'phy0-sta0', false);
eq(calls, ['network.interface.home6 status'], 'already down');
p.ipv6(env, 'phy0-sta0', true);
eq(autostart.home6, true, 'the relay has IPv4: up');

// ---- its device appears: the rules for it (whatever netifd named it), then the daemon
let r = relay.device_added(env, 'phy0-sta0');
eq(r, { relay: true, device: 'phy0-sta0', registered: true }, 'the relay\'s device');
eq([data.name, length(rules_of()), rules_of()[0].device], ['u30pro-relay', 7, 'phy0-sta0'], 'seven rules for phy0-sta0');
eq(instance, { name: 'u30pro-relay-uplink', instances: { uplink: { command: ['/usr/libexec/u30pro-relay-share', 'watch', 'phy0-sta0'],
   respawn: ['3600', '5', '0'] } } }, 'the daemon for it');
data = null;
r = relay.device_added(env, 'phy0-sta0');
check(data == null && r.relay, 'the daemon runs already: its rules are its own');
eq(relay.device_added(env, 'wlan9'), { relay: false, registered: false }, 'another device: no relay, said so');
// gone: daemon, rules and pause go
fs.writefile(dir + share.RECORD, '{ "by": "u30pro-relay", "ra": "relay", "staged_ra": "server", "staged_ra_lifetime": "0" }\n');
relay.device_added(env, 'phy0-sta0');
eq(relay.device_removed(env, 'wlan9'), { relay: false }, 'another device went: nothing');
r = relay.device_removed(env, 'phy0-sta0');
check(r.relay && r.withdrawn && instance == null && data == null, 'the relay\'s device went: daemon and rules gone');
check(!fs.access(dir + share.RECORD), 'and the LAN\'s IPv6 given back');
// the pause committed with the change files meanwhile: dhcp.lan's own back in a commit of its own, another editor's
// staged change still staged and uncommitted
relay.device_added(env, 'phy0-sta0');
check(share.pause(env, P.name), 'the LAN\'s IPv6 paused');
c = cur(); c.load('dhcp'); c.commit('dhcp');
c = cur(); c.set('dhcp', 'lan', 'leasetime', '1h'); c.save('dhcp');
eq(map(['ra', 'ra_lifetime', share.MARK], k => committed().get('dhcp', 'lan', k)), ['server', '0', P.name], 'the pause committed');
relay.device_removed(env, 'phy0-sta0');
eq([...map(['ra', 'ra_lifetime', share.MARK, 'leasetime'], k => committed().get('dhcp', 'lan', k)), cur().get('dhcp', 'lan', 'leasetime')],
   ['relay', null, null, null, '1h'], 'undone at the relay\'s leave; the other change staged, not committed');
check(!fs.access(dir + share.RECORD), 'the record gone');

// ---- the relay page's backend
configure("", "config interface 'wwan'\n\toption proto 'dhcp'\n\toption metric '40'\n");
netifd = {}; devices = {}; calls = []; cmds = []; data = null; instance = null;
let reply = native.dispatch(cur(), bus, 'connect', ['Hotel', 'hotel-key', 'psk2'], env);
check(reply.pending, 'connect accepted');
c = committed();
eq([c.get('wireless', 'wwan', 'network'), c.get('wireless', 'wwan', 'ifname'), relay.companion(c, 'wwan')], ['wwan', 'wlan1', 'wwan6'],
   'a STA on wwan with its companion');
check(index(calls, 'network reload') >= 0 && data == null, 'its device does not exist yet: its rules come when it appears');
// up with the device there: the rules (and the daemon) before netifd's reload, under the relay's lock
devices = { wlan1: true }; netifd = { wwan: 'wlan1' }; calls = []; cmds = [];
c = committed(); c.set('wireless', 'wwan', 'disabled', '1'); c.commit('wireless');
native.dispatch(cur(), bus, 'up', [], env);
check(length(rules_of()) == 7 && index(calls, 'service set') < index(calls, 'network reload'), 'the rules before the reload');
eq(filter(cmds, x => match(x, /^(lock|unlock)/)), ['lock ' + P.lock + ' (wait)', 'unlock'], 'under the relay\'s lock');
// fw4 would not take them: nothing saved
instance = null; data = null; refuse = true; calls = [];
c = committed(); c.set('wireless', 'wwan', 'disabled', '1'); c.commit('wireless');
let why = fails(() => native.dispatch(cur(), bus, 'up', [], env), 'up without the rules');
check(index(why, 'would not take the relay rules') >= 0, 'the reason: ' + why);
eq([committed().get('wireless', 'wwan', 'disabled'), index(calls, 'network reload')], ['1', -1], 'nothing saved, no reload');
refuse = false;
// fw4 not running: nothing saved
fw4 = false;
why = fails(() => native.dispatch(cur(), bus, 'up', [], env), 'up without fw4');
check(index(why, 'firewall is not running') >= 0 && committed().get('wireless', 'wwan', 'disabled') == '1', 'no firewall: nothing saved');
fw4 = true;
// a STA whose network is no interface: refused before anything is saved
c = committed(); c.set('wireless', 'wwan', 'network', 'gone'); c.commit('wireless');
why = fails(() => native.dispatch(cur(), bus, 'up', [], env), 'up without a network');
check(index(why, 'no network interface') >= 0 && committed().get('wireless', 'wwan', 'disabled') == '1', 'no network: nothing saved');
// LuCI's STA on its own network, named by netifd: the rules for phy0-sta0
configure("config wifi-iface 'wifinet1'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'home'\n\toption ssid 'Home'\n\toption disabled '1'\n",
          "config interface 'home'\n\toption proto 'dhcp'\n");
netifd = { wifinet1: 'phy0-sta0' }; devices = { 'phy0-sta0': true }; data = null; instance = null;
native.dispatch(cur(), bus, 'up', [], env);
eq([rules_of()[0].device, relay.companion(committed(), 'home'), committed().get('wireless', 'wifinet1', 'disabled')],
   ['phy0-sta0', 'home6', '0'], 'LuCI\'s STA: its device, its network\'s companion, up');
eq(native.status(cur(), bus).device, 'phy0-sta0', 'status: netifd\'s name');
// forget: saved and reloaded; the rules go once the device has (the net hotplug)
calls = [];
native.dispatch(cur(), bus, 'forget', [], env);
check(index(calls, 'network reload') >= 0 && index(calls, 'service delete') < 0 && data != null, 'forget: the radio leaves first');
relay.device_removed(env, 'phy0-sta0');
check(data == null, 'then its rules');
// a STA with no ifname nor netifd's: no device in status
configure("config wifi-iface 'wifinet1'\n\toption mode 'sta'\n\toption device 'radio0'\n\toption network 'home'\n\toption ssid 'Home'\n\toption disabled '1'\n",
          "config interface 'home'\n\toption proto 'dhcp'\n");
netifd = {};
eq(native.status(cur(), bus).device, null, 'status: no device assumed');
printf('U30 Pro relay sharing: %d assertions passed; mock ubus and fw4, real uci\n', passed);
