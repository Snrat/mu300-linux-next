#!/usr/bin/ucode
// SPDX-License-Identifier: MIT
// One private daemon feed, delivered by uhttpd's native ubus SSE handler.
import * as socket from 'socket';
import * as uloop from 'uloop';
import * as ubus from 'ubus';

const PATH = getenv('UNISOC_BT_EVENTS_SOCKET') || '/run/unisoc-bluetooth/control.sock';
const NAME = 'unisoc-bluetooth-events';
const AUTH_LEASE = 30000;
const POLL_DEADLINE = 27000;
uloop.init();
const bus = ubus.connect(null, 2);
if (!bus) die('Bluetooth events: ubus unavailable\n');
let object, peer, reader, buffer = '', sequence = 0, event_id = '';
// ucode's timer.cancel() releases the callback: a cancelled timer accepts set() and never fires (measured on the
// U30 Air, 2026-12-10). Every wait is a fresh one-shot timer and a cancelled one is dropped; before this, the
// first reply disabled the poll deadline and the first time the last subscriber left disabled the feed and the
// auth lease, so no later page got an event until the bridge restarted. A timer that has fired is cancelled as well:
// ucode keeps it with its callback until then, and every answer of the daemon left about 200 bytes behind.
let retry = null, deadline = null, lease = null;
// Assigned below. ucode resolves names when it compiles a function, so one declared later would be an
// undeclared variable at run time.
let connect_peer, publish;

function close_peer() {
    deadline?.cancel(); deadline = null;
    if (reader) { reader.delete(); reader = null; }
    if (peer) { peer.close(); peer = null; }
    buffer = '';
}

function schedule(delay) {
    retry?.cancel();
    retry = uloop.timer(delay, function() { retry.cancel(); retry = null; connect_peer(); });
}

connect_peer = function() {
    if (!object.subscribed() || peer) return;
    peer = socket.connect({ path: PATH }, null, null, 100);
    if (!peer) { schedule(1000); return; }
    let request = sprintf('%J\n', {action:'events', after:sequence, event_id, wait:20});
    if (peer.send(request, socket.MSG_NOSIGNAL) != length(request)) {
        close_peer(); schedule(1000); return;
    }
    deadline = uloop.timer(POLL_DEADLINE, function() { close_peer(); schedule(1000); });
    reader = uloop.handle(peer, function() {
        let chunk = peer.recv(16384, socket.MSG_DONTWAIT);
        if (chunk == null || !length(chunk)) { close_peer(); schedule(1000); return; }
        buffer += chunk;
        if (length(buffer) > 262144) { close_peer(); schedule(1000); return; }
        let newline = index(buffer, '\n');
        if (newline < 0) return;
        let text = substr(buffer, 0, newline), packet;
        close_peer();
        try { packet = json(text); } catch(e) { schedule(1000); return; }
        if (packet.ok !== true || type(packet.sequence) != 'int' ||
            type(packet.event_id) != 'string' || type(packet.events) != 'array') {
            schedule(1000); return;
        }
        sequence = packet.sequence; event_id = packet.event_id;
        // Large raw GATT payloads must not disconnect a bus client. The UI
        // resyncs status; measurements/forwarding remain owned by the daemon.
        if (length(text) > 131072)
            packet = {sequence, event_id, events:[], resync:true};
        if (object.subscribed()) object.notify('update', packet);
        schedule(0);
    }, uloop.ULOOP_READ);
    if (!reader) { close_peer(); schedule(1000); }
};

function renew() {
    // Native SSE checks access on subscription. End the lease server-side so
    // an expired/revoked session cannot retain an indefinitely open stream.
    lease.cancel(); lease = null;
    close_peer();
    object.remove();
    publish();
}

function subscriptions() {
    if (object.subscribed()) {
        if (!lease) lease = uloop.timer(AUTH_LEASE, renew);
        schedule(0);
    } else {
        close_peer();
        retry?.cancel(); retry = null;
        lease?.cancel(); lease = null;
    }
}

publish = function() {
    object = bus.publish(NAME, {}, subscriptions);
    if (!object) die('Bluetooth events: could not publish ubus object\n');
};
publish();
uloop.run();
