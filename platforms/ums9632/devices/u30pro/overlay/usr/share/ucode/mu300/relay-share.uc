// U30 Pro Wi-Fi relay: netifd's STA (on the network its own "network" option names - wwan as the relay page makes it -
// in fw4's wan zone, with that network's IPv6 companion, proto dhcpv6 on "@NETWORK") shared with the LAN for the
// internet only, and the LAN's IPv6 with it, as MU300's wifi-client shares its joined network: one implementation,
// mu300.uplink-share, which says what and why. This is the relay's profile and its glue:
//   * the rules come when the relay's device appears (the net hotplug: netifd creates it before it associates) and go
//     when it has gone (a disconnect, a forget: the radio has left first), under the hotplug lock;
//   * meanwhile the daemon (a procd instance, mu300.uplink-share's watch) follows the device's addresses and routes from
//     the kernel's events: its IPv4 subnet and router and its IPv6 prefixes into the rules, the LAN's IPv6 through it or
//     paused - and the companion up only while the relay holds the IPv4 default route (odhcp6c's default route takes its
//     RA preference's metric, about 512, ahead of mobile data's whatever wwan's metric says: down is how it stays behind
//     when the user prefers mobile data);
//   * the device is the one netifd names (an STA without an ifname, as LuCI's "Join network" makes it, is phyN-staM).
import * as share from 'mu300.uplink-share';

export const PROFILE = {
    name: 'u30pro-relay', svc: 'u30pro-relay', set: 'u30pro_relay_deny', set6: 'u30pro_relay_deny6', dhcpv6: true,
    lock: '/var/run/u30pro-relay.lock', state: '/var/run/u30pro-relay.share',
    procd: { service: 'u30pro-relay-uplink', instance: 'uplink',
             command: dev => ['/usr/libexec/u30pro-relay-share', 'watch', dev] }
};

function nets_of(v) { return type(v) == 'array' ? v : v ? split(v, /[ \t]+/) : []; }
// the relay's IPv6 companion of NET: an interface with proto dhcpv6 on "@NET"
export function companion(c, net) {
    let found = null;
    c.foreach('network', 'interface', s => { if (s.device == '@' + net && s.proto == 'dhcpv6' && !found) found = s['.name']; });
    return found;
};
// relay(C, BUS): the STA the relay uses (the one chosen in unisoc_modem.main.wifi_client_iface, or the only one), the
// network it is on (its first, which must be an interface), that network's companion, and its kernel device as netifd
// has it (BUS null: the configured ifname only); null without a relay
export function relay(c, bus) {
    let chosen = c.get('unisoc_modem', 'main', 'wifi_client_iface'), stas = [];
    c.foreach('wireless', 'wifi-iface', s => { if (s.mode == 'sta' && (!chosen || s['.name'] == chosen)) push(stas, s); });
    if (length(stas) != 1) return null;
    let s = stas[0], net = nets_of(s.network)[0];
    if (!net || c.get('network', net) != 'interface') return null;
    let device = s.ifname || null;
    for (let i in bus?.call('network.wireless', 'status', {})?.[s.device]?.interfaces || [])
        if (i.section == s['.name'] && i.ifname) device = i.ifname;
    return { section: s['.name'], radio: s.device, network: net, companion: companion(c, net), device };
};

// the relay's IPv6 next to its IPv4: NET6 (DHCPv6/RA through odhcp6c on the same device) in NET's zone. Not
// source-specific (sourcefilter 0): the LAN's IPv6 leaves NATed (the wan zone's masq6), and NAT comes after the route is
// chosen - a default route only for the relay's own prefix would send it to mobile data. Added to a network that has
// none; one the user configured stays theirs. True when the configuration changed.
export function ensure_companion(c, net) {
    if (c.get('network', net) != 'interface' || companion(c, net)) return false;
    let name = net + '6';
    if (c.get('network', name) != null) return false;   // (that name is something of the user's)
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
    return true;
};
// an update keeps the configuration: a relay set up before the companion existed gets one (etc/uci-defaults/99-u30pro)
export function migrate(c) {
    let done = false;
    c.foreach('wireless', 'wifi-iface', s => {
        if (s.mode == 'sta') for (let net in nets_of(s.network)) if (ensure_companion(c, net)) done = true;
    });
    if (done) { c.commit('network'); c.commit('firewall'); }
    return done;
};

// the profile with the relay's own way to keep its IPv6 default route ahead of mobile data's or behind it
export function profile(c, bus) {
    let r = relay(c, bus);
    return { ...PROFILE,
        ipv6: function(env, dev, ahead) {
            if (!r?.companion) return false;
            let object = 'network.interface.' + r.companion, up = env.bus.call(object, 'status', {})?.autostart !== false;
            if (ahead != up) env.bus.call(object, ahead ? 'up' : 'down', {});
            return false;
        } };
};

// the relay's device appeared: its rules first (none of its networks known yet), then the daemon; a device that is not
// the relay's is left alone. The relay page's "up" calls it too, before netifd's reload, for a device that exists.
export function device_added(env, dev) {
    let r = relay(env.cursor(), env.bus);
    if (!r || r.device != dev) return { relay: false, registered: false };
    if (share.running(env, PROFILE)?.[2] == dev) return { relay: true, device: dev, registered: share.loaded(env, PROFILE) == share.count(PROFILE) };
    let registered = share.register(env, PROFILE, dev, [], false);
    if (registered) env.write(PROFILE.state, sprintf('%J\n', { dev, nets: [], share6: false, nets6: [] }));
    share.start(env, PROFILE, dev);
    return { relay: true, device: dev, registered };
};
// a device went: if it was the relay's (the daemon's, or the rules'), the daemon stops, the rules go and the LAN's IPv6
// is given back
export function device_removed(env, dev) {
    let mine = share.running(env, PROFILE)?.[2] == dev || share.registered(env, PROFILE)?.dev == dev;
    if (!mine) return { relay: false };
    share.stop(env, PROFILE);
    let withdrawn = share.withdraw(env, PROFILE, dev);
    share.resume(env);
    return { relay: true, device: dev, withdrawn };
};
