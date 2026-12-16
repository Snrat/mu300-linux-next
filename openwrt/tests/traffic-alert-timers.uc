// The alert endpoint (traffic-alert.uc, attach) with a stand-in bus: every alert sent is one timer that has fired, and it
// must leave nothing behind, because the accounting service runs for months. gc('count') is the number of objects ucode keeps.
import * as uloop from 'uloop';
import * as alert from '/policy/traffic-alert.uc';

const COUNT = 1000;
let sent = 0, first = 0, last = 0, owner, subscriptions;
uloop.init();
const object = {
    subscribed: () => true, remove: () => null,
    notify: (name, data) => {
        if (name != 'update' || data.available !== false) die('unexpected alert\n');
        sent++;
        if (sent == 100) first = gc('count');
        if (sent == 100 + COUNT) { last = gc('count'); uloop.end(); return; }
        owner.changed();
    }
};
const bus = { publish: (name, methods, changed) => { subscriptions = changed; return object; }, listener: () => true, call: () => null };
owner = alert.attach(bus, 'unisoc.traffic', () => ({}), () => 0);
subscriptions();
uloop.run();
if (sent != 100 + COUNT) die('only ' + sent + ' alerts\n');
printf('objects: %d, after %d more alerts %d\n', first, COUNT, last);
if (last - first > 10) die('the accounting service keeps something for every alert\n');
print('PASS alert timers\n');
