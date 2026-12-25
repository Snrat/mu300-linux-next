// Shared, read-only alert projection and native uhttpd/ubus SSE endpoint.
// Accounting and policy retain ownership of sampling, persistence and WAN control.
// Require the match to cover the input: newer ucode may treat ^/$ as line anchors.
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }

import * as fs from 'fs';
import * as uci from 'uci';
import * as uloop from 'uloop';
import * as core from './traffic-core.uc';
import * as policy from './traffic-policy.uc';

function amount(v) { return type(v) in ['int','double'] && v>=0 && v<=1e17; }

export function project(s,quota,runtime,wan,slot,now) {
    if (!(slot in [0,1]) || s?.slot!==slot || s.clock_ok!==true || s.mapping_error ||
        !amount(s.cycle_used) || !amount(s.monthly_limit) || !amount(s.today_used) ||
        !amount(s.daily_limit) || !whole(s.cycle_start || '',/^\d{4}-\d{2}-\d{2}$/) ||
        !whole(s.cycle_end || '',/^\d{4}-\d{2}-\d{2}$/)) return {available:false};
    let enabled=quota?.enabled===true && amount(quota.limit_gb) && quota.limit_gb>0;
    // the billing year (#519): its cap's notice after the cycle's, and the policy's yearly cut; a snapshot from
    // before has no year and gives neither
    let has_year=amount(s.yearly_limit) && amount(s.yearly_used) && whole(s.year_start || '',/^\d{4}-\d{2}-\d{2}$/) &&
        whole(s.year_end || '',/^\d{4}-\d{2}-\d{2}$/);
    let by=enabled || quota?.yearly_cut===true && has_year ? policy.cut_by(quota,s) : null;
    let cutoff=by!=null;
    let blocked=cutoff && !runtime?.error && runtime?.active_slot===slot && runtime.blocked===true &&
        wan?.up===false && wan.pending===false && wan.autostart===false;
    let cycle=s.monthly_limit>0 && s.cycle_used>=s.monthly_limit;
    let year=has_year && s.yearly_limit>0 && s.yearly_used>=s.yearly_limit;
    let daily=s.daily_limit>0 && s.today_used>=s.daily_limit;
    let kind=cutoff ? (blocked?'cutoff':'pending') : cycle || year || daily ? 'notice' : null;
    let period=cutoff ? by : cycle ? 'cycle' : year ? 'year' : 'day';
    let limit=int(cutoff ? (by=='cycle' ? quota.limit_gb*1e9 : s.yearly_limit) :
        period=='cycle' ? s.monthly_limit : period=='year' ? s.yearly_limit : s.daily_limit);
    // a monthly or daily notice keeps the key it had before the year, so one already closed stays closed
    let key=kind ? join(':',[slot,cutoff ? (by=='year' ? 'year-cutoff' : 'cutoff') : period,
        period=='day' ? core.day_key(now) : period=='year' ? s.year_start : s.cycle_start,
        limit,kind,enabled?int(quota.limit_gb*1e9):0]) : null;
    return {available:true,slot,notice:kind ? {key,kind,slot,daily:period=='day',yearly:period=='year',
        used:int(period=='day'?s.today_used:period=='year'?s.yearly_used:s.cycle_used),
        limit,plan:s.plan_name || '',
        cycle_start:period=='year'?s.year_start:s.cycle_start,cycle_end:period=='year'?s.year_end:s.cycle_end,
        cutoff_enabled:enabled,cutoff_limit:enabled?int(quota.limit_gb*1e9):0} : null};
};

export function active_slot() {
    for (let path in [getenv('MU300_TRAFFIC_CARD') || '/sys/module/sipc_wwan/parameters/card','/run/mu300-data-sim-actual']) {
        let value=trim(fs.readfile(path) || '');
        if (value in ['0','1']) return int(value);
    }
    let value=uci.cursor().get('unisoc_modem','main','data_sim');
    return value in ['0','1']?int(value):null;
};

export function attach(bus,name,status,active) {
    const base=getenv('MU300_TRAFFIC_DIR') || '/etc/unisoc-modem/traffic';
    const run=getenv('MU300_TRAFFIC_RUN') || '/run/unisoc-modem-traffic';
    const boot=trim(fs.readfile('/proc/sys/kernel/random/boot_id') || '');
    const event_id=trim(fs.readfile('/proc/sys/kernel/random/uuid') || '') || boot+':'+time();
    // publish is assigned below: renew() needs it and it needs subscriptions(), and ucode resolves names when it
    // compiles a function, so a function declared later is an undeclared variable at run time.
    let object, revision=0, lease=null, notify=null, publish;
    function read(path) { let text=fs.readfile(path); return text==null?{}:json(text); }
    function snapshot() {
        let generation=revision, slot=active(), state;
        try {
            if (fs.stat('/run/unisoc-data-sim-switch')) return {available:false,boot,event_id,revision};
            let s=status(slot), settings=read(base+'/policy.json'), runtime=read(run+'/policy-status.json');
            let wan={};
            if (settings?.slots?.[''+slot]?.enabled && policy.exceeded(settings.slots[''+slot],s)===true) {
                let cfg=uci.cursor(), iface=cfg.get('unisoc_modem','main','data_interface') || 'wan';
                wan=bus.call('network.interface.'+iface,'status',{}) || {};
            }
            state=project(s,settings?.slots?.[''+slot],runtime,wan,slot,time());
            if (generation!=revision || active()!==slot) state={available:false};
        } catch(e) { state={available:false}; }
        state.boot=boot;
        state.event_id=event_id;state.revision=revision;
        return state;
    }
    // ucode's timer.cancel() releases the callback: a cancelled timer accepts set() and never fires (measured on
    // the U30 Air). Every wait is a fresh one-shot timer, and a cancelled one is dropped, as in wifi-sleep. One that has
    // fired is cancelled too: ucode keeps it with its callback until then, about 200 bytes for each alert sent.
    function send() {
        notify.cancel();notify=null;
        if (object?.subscribed()) object.notify('update',snapshot());
    }
    function changed() { revision++; if (object?.subscribed() && !notify) notify=uloop.timer(1,send); }
    function renew() {
        // Reauthenticate native SSE sessions without replacing the accounting RPC object.
        lease.cancel();lease=null;object.remove();publish();
    }
    function subscriptions() {
        if (object.subscribed()) {
            if (!lease) lease=uloop.timer(30000,renew);
            changed();
        } else {notify?.cancel();notify=null;lease?.cancel();lease=null;}
    }
    // uhttpd's JSON-RPC adds ubus_rpc_session to every call; a method that declares no arguments rejects it
    // (UBUS_STATUS_INVALID_ARGUMENT), and the pages could never read the current alert. The handler names its request
    // although it does not use it: the periodic collection of `ucode -g` frees a request nobody holds, and the answer
    // is lost.
    publish=function() { object=bus.publish(name+'-alerts',{get:{args:{ubus_rpc_session:''},call:req=>snapshot()}},subscriptions); };
    publish();
    const events=bus.listener(name,changed);
    const network=bus.listener('network.interface',changed);
    const sim=bus.listener('mu300.sim-state',()=>{
        revision++;
        if(object?.subscribed())object.notify('update',{available:false,boot,event_id,revision});
        changed();
    });
    return {changed,object,events,network,sim};
};
