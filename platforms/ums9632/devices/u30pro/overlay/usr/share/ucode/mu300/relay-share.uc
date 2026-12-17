// U30 Pro Wi-Fi relay: netifd's STA (on the network its own "network" option names - wwan as the relay page makes it -
// in fw4's wan zone, with that network's IPv6 companion, proto dhcpv6 on "@NETWORK") shared with the LAN for the
// internet only, and the LAN's IPv6 with it, as MU300's wifi-client shares its joined network: one implementation,
// mu300.uplink-share, which says what and why. This is the relay's profile and its glue:
//   * the rules come when the relay's device appears (the net hotplug: netifd creates it before it associates) and go
//     when it has gone (a disconnect, a forget: the radio has left first), under the hotplug lock; its network gets its
//     IPv6 companion then if it has none (an STA LuCI's "Join network" made);
//   * meanwhile the daemon (a procd instance, mu300.uplink-share's watch) follows the device's addresses and routes from
//     the kernel's events: its IPv4 subnet and router and its IPv6 prefixes into the rules, the LAN's IPv6 through it or
//     paused - and the companion up only while the relay holds the IPv4 default route (odhcp6c's default route takes its
//     RA preference's metric, about 512, ahead of mobile data's whatever wwan's metric says: down is how it stays behind
//     when the user prefers mobile data);
//   * the device is the one netifd names (an STA without an ifname, as LuCI's "Join network" makes it, is phyN-staM).
import { cursor } from 'uci';
import * as share from 'mu300.uplink-share';
// Whole-subject match: from libucode 2026.07.09 a pattern without the s flag is multi-line (^ and $ at line breaks)
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }

export const PROFILE = {
    name: 'u30pro-relay', svc: 'u30pro-relay', set: 'u30pro_relay_deny', set6: 'u30pro_relay_deny6', dhcpv6: true,
    lock: '/var/run/u30pro-relay.lock', state: '/var/run/u30pro-relay.share',
    // the devices this glue took charge of, one a line: the net hotplug handles a device going only if it is one
    devices: '/var/run/u30pro-relay.devices',
    procd: { service: 'u30pro-relay-uplink', instance: 'uplink',
             command: dev => ['/usr/libexec/u30pro-relay-share', 'watch', dev] }
};

export function nets_of(v) { return type(v) == 'array' ? v : v ? split(v, /[ \t]+/) : []; };
// what sits beside NET on its device: interfaces on "@NET", and the other networks of an STA that lists NET too (the
// classic "wwan wwan6")
function beside(c, net) {
    let found = [];
    c.foreach('network', 'interface', s => { if (s.device == '@' + net) push(found, s['.name']); });
    c.foreach('wireless', 'wifi-iface', s => {
        let nets = nets_of(s.network);
        if (s.mode == 'sta' && index(nets, net) >= 0)
            for (let n in nets) if (n != net && c.get('network', n) == 'interface') push(found, n);
    });
    return uniq(found);
}
// the relay's IPv6 companion of NET: an interface with proto dhcpv6 beside it
export function companion(c, net) {
    for (let n in beside(c, net)) if (c.get('network', n, 'proto') == 'dhcpv6') return n;
    return null;
};
// an STA section and its kernel device as netifd has it (STATUS: network.wireless status; else the configured ifname)
function sta(s, status) {
    let device = s.ifname || null, live = false;
    for (let i in status?.[s.device]?.interfaces || [])
        if (i.section == s['.name'] && i.ifname) { device = i.ifname; live = true; }
    return { s, device, live };
}
// the STAs that can be up: not disabled, on a radio that is not
function stas(c, bus) {
    let rows = [], status = bus?.call('network.wireless', 'status', {});
    c.foreach('wireless', 'wifi-iface', s => {
        if (s.mode == 'sta' && s.disabled != '1' && c.get('wireless', s.device, 'disabled') != '1') push(rows, sta(s, status));
    });
    return rows;
}
// the relay's record of an STA: the network it is on (its first, which must be an interface), that network's companion
// and its device; null without such a network
function describe(c, x) {
    let net = nets_of(x.s.network)[0];
    if (!net || c.get('network', net) != 'interface') return null;
    return { section: x.s['.name'], radio: x.s.device, network: net, companion: companion(c, net), device: x.device };
}
// relay(C, BUS[, DEV]): the STA the relay uses - of those that can be up, the one chosen in
// unisoc_modem.main.wifi_client_iface, else the only one, else the one whose device is DEV (it has just appeared), else
// the only one netifd has made a device for - as describe() gives it (BUS null: the configured ifname only); null
// without one, or when that is still more than one
export function relay(c, bus, dev) {
    let all = stas(c, bus), chosen = c.get('unisoc_modem', 'main', 'wifi_client_iface');
    let pick = filter(all, x => x.s['.name'] == chosen);
    if (!length(pick)) pick = length(all) == 1 ? all : filter(all, x => dev && x.device == dev);
    if (!length(pick)) pick = filter(all, x => x.live);
    return length(pick) == 1 ? describe(c, pick[0]) : null;
};
// the relay page's STA (SECTION) as relay() describes one, whatever its state
export function relay_of(c, bus, section) {
    let s = c.get_all('wireless', section);
    return s?.mode == 'sta' ? describe(c, sta(s, bus?.call('network.wireless', 'status', {}))) : null;
};

// a network that has had its companion carries this option, the companion's name: one gone since was removed by the
// user, and is not made again. In the network's own section, so that it goes with the network: a network of the same
// name made again later (LuCI's "Join network" takes the free wwan2 again, the relay page makes wwan again) is a new one.
export const NOTE = 'mu300_companion';
function noted(c, net) { return c.get('network', net, NOTE) != null; }
function note(c, net, name) {
    if (noted(c, net)) return false;
    c.set('network', net, NOTE, name);
    return true;
}
function in_wan(c, net) {
    let found = false;
    c.foreach('firewall', 'zone', z => { if (z.name == 'wan' && index(nets_of(z.network), net) >= 0) found = true; });
    return found;
}
// the relay's IPv6 next to its IPv4: NET6 (DHCPv6/RA through odhcp6c on the same device) in NET's zone. Not
// source-specific (sourcefilter 0): the LAN's IPv6 leaves NATed (the wan zone's masq6), and NAT comes after the route is
// chosen - a default route only for the relay's own prefix would send it to mobile data. Only for a network of the wan
// zone that is not DHCPv6 itself, and only where nothing sits beside it: one the user configured stays theirs (a
// dhcpv6 one is the companion), and one the user removed stays removed (noted). Named NET6, or NET6_N when the user has
// that name. True when the configuration changed (network and firewall, or only the note in NET's section).
export function ensure_companion(c, net) {
    if (c.get('network', net) != 'interface' || c.get('network', net, 'proto') == 'dhcpv6' || !in_wan(c, net)) return false;
    let there = companion(c, net);
    if (there) return note(c, net, there);
    if (length(beside(c, net)) || noted(c, net)) return false;
    let name = net + '6';
    for (let i = 1; c.get('network', name) != null; i++) name = net + '6_' + i;
    c.set('network', name, 'interface');
    c.set('network', name, 'proto', 'dhcpv6');
    c.set('network', name, 'device', '@' + net);
    c.set('network', name, 'reqaddress', 'try');
    c.set('network', name, 'reqprefix', 'no');
    c.set('network', name, 'sourcefilter', '0');
    c.foreach('firewall', 'zone', z => {
        let networks = nets_of(z.network);
        if (index(networks, net) >= 0 && index(networks, name) < 0) c.set('firewall', z['.name'], 'network', [...networks, name]);
    });
    note(c, net, name);
    return true;
};

// the LAN's IPv6 paused, and still (share.held): a valid record and the pause in effect where odhcpd reads dhcp.lan - a
// server (the ra it staged, or a server LAN's own) with the lifetime it staged. A reboot forgets the staging, someone may
// revert it or put a value of their own over it (LuCI's relay over a server LAN's pause, which staged no ra, too): then
// the record is no pause, and mu300.uplink-share's pause() makes it anew from dhcp.lan's own and stages it again
function held(env) {
    return share.held(env);
}

// the profile with the relay's own way to keep its IPv6 default route ahead of mobile data's or behind it: its
// companion, as the configuration has it at that step, up while the relay holds the IPv4 default route and down
// otherwise - never up when the user turned it off (auto 0, disabled: the relay offers no IPv6 then). True (a new time
// for IPv6) when it brings it up, and at the daemon's first step with the relay ahead (it may start after the IPv4: a
// respawn, a boot) - unless the LAN's IPv6 is paused, and still (held): a respawn while paused keeps the pause.
export function profile() {
    let first = true;
    return { ...PROFILE,
        ipv6: function(env, dev, ahead) {
            let fresh = first && ahead && !held(env), c = env.cursor(), r = relay(c, env.bus, dev);
            first = false;
            if (r?.device != dev || !r.companion) return fresh;
            let object = 'network.interface.' + r.companion, status = env.bus.call(object, 'status', {});
            if (!status) return fresh;   // (netifd has not made it yet)
            let up = status.autostart !== false;
            let off = c.get('network', r.companion, 'auto') == '0' || c.get('network', r.companion, 'disabled') == '1';
            if (!ahead && up) env.bus.call(object, 'down', {});
            else if (ahead && !up && !off) { env.bus.call(object, 'up', {}); return true; }
            return fresh;
        } };
};

// the devices taken charge of (PROFILE.devices)
function taken(env) { return filter(split(env.read(PROFILE.devices) || '', '\n'), d => length(d)); }
function take(env, dev) {
    let all = taken(env);
    if (index(all, dev) < 0) env.write(PROFILE.devices, join('\n', [...all, dev]) + '\n');
}
function drop(env, dev) {
    let rest = filter(taken(env), d => d != dev);
    if (length(rest)) env.write(PROFILE.devices, join('\n', rest) + '\n'); else env.unlink(PROFILE.devices);
}
// another STA's device while the relay's is there (several STAs can be up and none is chosen; the AIC8800 allows one
// STA, but netifd may still make a second device): the relay's rules for it under a service of its own, without its
// networks or a daemon - closed, not open - until it goes or the relay's device does
function other(dev) {
    let id = replace(dev, /[^A-Za-z0-9_]/g, '_');
    return { ...PROFILE, svc: 'u30pro-sta-' + id, set: 'u30pro_sta_deny_' + id, set6: 'u30pro_sta_deny6_' + id,
             state: '/var/run/u30pro-sta-' + id + '.share' };
}

// uci's configuration (ENV.confdir: a test's own)
const CONFDIR = '/etc/config';
// network and firewall as committed, and wireless to read, on a cursor of the relay's own: each loaded by its path in
// the configuration, which libuci takes for a file without change files - its commit writes what was set on it and
// leaves /tmp/.uci as it was, so whatever anyone has staged there (the CLI, a script) stays staged and uncommitted. A
// cursor with a save directory of its own would not do: libuci keeps /tmp/.uci in every context's delta path, applies
// it at the load and writes it into the commit. (No changes() on it: nothing is recorded for such a file.) Null when one
// cannot be loaded - but wireless with WIRELESS_OPTIONAL: none, no STA (a fresh image's first boot, before the radio's
// detection has written it).
function committed(env, wireless_optional) {
    let dir = env.confdir ?? CONFDIR, c = cursor(dir);
    for (let p in ['network', 'firewall', 'wireless'])
        if (!c.load(dir + '/' + p) && !(p == 'wireless' && wireless_optional)) return null;
    return c;
}
// the relay's network's IPv6 companion if it has none, committed alone (committed()), and netifd reloaded for a new one
// - not while anyone has network or wireless changes staged, which a reload would put into effect (C: the shared view):
// the companion is saved and comes up at the next reload then
function companion_saved(env, c, net) {
    let own = committed(env);
    if (!own) return env.log(sprintf('%s: its IPv6 companion: the configuration could not be loaded', net));
    let had = companion(own, net);
    if (!ensure_companion(own, net)) return;
    let made = !had && companion(own, net) != null;
    if ((made && !own.commit('firewall')) || !own.commit('network'))
        return env.log(sprintf('%s: its IPv6 companion could not be saved', net));
    if (!made) return;
    let staged = filter(['network', 'wireless'], p => length(c.changes(p) || {}));
    if (length(staged))
        env.log(sprintf('%s: its IPv6 companion saved; netifd not reloaded, which would put into effect the %s changes ' +
                        'someone has staged (uci changes): it comes up at the next reload', net, join(' and ', staged)));
    else env.bus.call('network', 'reload', {});
}
// an update keeps the configuration (etc/uci-defaults/99-u30pro, at the first boot of every image): the relay's network
// gets its companion if it never had one (a relay set up before the companion existed) - no other STA's network - and
// the networks that have one now are noted (the image ships wwan6). On the configuration as committed and committed
// alone, as companion_saved() does (committed(): what anyone has staged stays staged - a hand-run migrate, a defaults
// script that left its changes staged), the firewall only for a new companion; no wireless configuration yet, no STA:
// only the notes. ENV: confdir (a test's own), log. True when the configuration changed and was saved.
export function migrate(env) {
    let c = committed(env, true);
    if (!c) { env.log('the migration: the configuration could not be loaded'); return false; }
    let done = false, r = relay(c, null), had = r ? companion(c, r.network) : null, there = [];
    c.foreach('network', 'interface', s => {
        let on = s.proto == 'dhcpv6' ? whole(s.device || '', /^@(.+)$/) : null;
        if (on) push(there, [on[1], s['.name']]);
    });
    for (let x in there) if (c.get('network', x[0]) == 'interface' && note(c, x[0], x[1])) done = true;
    if (r && ensure_companion(c, r.network)) done = true;
    let made = !!r && !had && companion(c, r.network) != null;
    if (done && ((made && !c.commit('firewall')) || !c.commit('network'))) {
        env.log('the migration: the configuration could not be saved');
        return false;
    }
    return done;
};

// the relay's device appeared: its network's IPv6 companion if it has none (companion_saved()), its rules (none of its
// networks known yet), then the daemon. Another STA's device (see other()) gets closed; a device that is no STA's is left
// alone. PAGE: the relay page's "up" calls it, for a device that exists, before it saves its own changes - the companion
// among them - and reloads netifd itself.
export function device_added(env, dev, page) {
    let c = env.cursor(), r = relay(c, env.bus, dev);
    if (!length(filter(stas(c, env.bus), x => x.device == dev))) return { relay: false, registered: false };
    take(env, dev);
    let running = share.running(env, PROFILE)?.[2];
    if (r?.device == dev && running == dev)
        return { relay: true, device: dev, registered: share.loaded(env, PROFILE) == share.count(PROFILE) };
    let current = running ?? share.registered(env, PROFILE)?.dev;
    if (r?.device != dev || (current && current != dev && env.exists('/sys/class/net/' + current))) {
        // (its state first: its going withdraws whatever fw4 took)
        let o = other(dev);
        env.write(o.state, sprintf('%J\n', { dev, nets: [], share6: false, nets6: [] }));
        let registered = share.register(env, o, dev, [], false);
        env.log(sprintf('%s is another client interface\'s device (the relay\'s: %s): closed to the LAN; choose one in ' +
                        'unisoc_modem.main.wifi_client_iface or disable the others', dev, r ? r.device : 'undecided'));
        return { relay: false, device: dev, other: true, registered };
    }
    if (!page) companion_saved(env, c, r.network);
    let registered = share.register(env, PROFILE, dev, [], false);
    if (registered) env.write(PROFILE.state, sprintf('%J\n', { dev, nets: [], share6: false, nets6: [] }));
    share.start(env, PROFILE, dev);
    return { relay: true, device: dev, registered };
};
// a device went: if it was the relay's (the daemon's, or the rules'), the daemon stops, the rules go and the LAN's IPv6
// is given back, and another STA's device that is still there becomes the relay's; another STA's: its rules go
export function device_removed(env, dev) {
    let o = other(dev);
    if (env.exists(o.state)) {
        let withdrawn = share.withdraw(env, o, dev);
        drop(env, dev);
        return { relay: false, device: dev, other: true, withdrawn };
    }
    let mine = share.running(env, PROFILE)?.[2] == dev || share.registered(env, PROFILE)?.dev == dev;
    drop(env, dev);
    if (!mine) return { relay: false };
    share.stop(env, PROFILE);
    let withdrawn = share.withdraw(env, PROFILE, dev);
    share.resume(env);
    for (let d in taken(env))
        if (env.exists(other(d).state) && env.exists('/sys/class/net/' + d) && device_added(env, d).relay)
            share.withdraw(env, other(d), d);
    return { relay: true, device: dev, withdrawn };
};
