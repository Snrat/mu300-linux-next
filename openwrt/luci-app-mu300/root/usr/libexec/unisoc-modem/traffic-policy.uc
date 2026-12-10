// Shared policy state machine: no daemon, AT reader or independent timer.
// Whole-subject match. From libucode 2026.07.09 a pattern without the s flag is multi-line: ^ and $ also
// anchor at line breaks, so a match must cover the entire value for the value to be valid.
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }
export function config(value) {
    if (type(value) != 'object' || 'slots' in value && type(value.slots) != 'object') die('invalid_config');
    let result={slots:{},schedule:'schedule' in value ? value.schedule : {enabled:false,time:'07:00'}};
    for (let slot in ['0','1']) {
        let c=value.slots && slot in value.slots ? value.slots[slot] : {enabled:false,limit_gb:0}, n=c?.limit_gb;
        // yearly_cut (#519): also off at the plan's yearly cap; absent in a policy from before, which keeps it off
        let yearly=type(c) == 'object' ? c.yearly_cut ?? false : null;
        if (type(c) != 'object' || type(c.enabled) != 'bool' || !(type(n) in ['int','double']) ||
            !(n>=0 && n<=100000) || c.enabled && n<=0 || type(yearly) != 'bool') die('invalid_config');
        result.slots[slot]={enabled:c.enabled,limit_gb:n,yearly_cut:yearly};
    }
    let s=result.schedule;
    if (type(s) != 'object' || type(s.enabled) != 'bool' || type(s.time) != 'string' ||
        !whole(s.time,/^([01][0-9]|2[0-3]):[0-5][0-9]$/)) die('invalid_config');
    result.schedule={enabled:s.enabled,time:s.time};
    return result;
};

// A disabled policy must finish restoring its own cutoff and reporting an
// interrupted restart before the accounting process stops launching workers.
export function needed(settings,state) {
    return !!(settings?.schedule?.enabled || settings?.slots?.['0']?.enabled ||
        settings?.slots?.['1']?.enabled || settings?.slots?.['0']?.yearly_cut || settings?.slots?.['1']?.yearly_cut ||
        state?.stopped || state?.last?.result=='running');
};

export function next_run(now,clock) {
    let day=localtime(now), parts=split(clock,':');
    day.hour=+parts[0]; day.min=+parts[1]; day.sec=0; day.isdst=-1;
    let at=timelocal(day);
    if (at>now) return at;
    day.mday++; day.isdst=-1;
    return timelocal(day);
};

function local(stamp,date_only) {
    if (!stamp) return null;
    let t=localtime(stamp), day=sprintf('%04d-%02d-%02d',t.year,t.mon,t.mday);
    return date_only ? day : day+sprintf(' %02d:%02d:%02d',t.hour,t.min,t.sec);
}

export function due(state,schedule,now) {
    if (!schedule.enabled || now<1704067200) return false;
    let at=state.next_run;
    if (!at || state.schedule_time!=schedule.time) {
        state.next_run=next_run(now,schedule.time); state.schedule_time=schedule.time;
        return false;
    }
    if (now<at) return false;
    state.next_run=next_run(now,schedule.time);
    let day=local(now,true);
    if ((state.last_day || '')>=day) return false;
    state.last_day=day;
    if (now-at>120) { state.last={at:now,result:'missed'}; return false; }
    return true;
};

// The cycle at this policy's own limit, or the year at the plan's yearly cap; null: not known yet.
export function exceeded(settings,snapshot) {
    if (!settings.enabled && settings.yearly_cut!==true) return false;
    if (snapshot.clock_ok!==true || !(type(snapshot.cycle_used) in ['int','double'])) return null;
    if (settings.enabled && snapshot.cycle_used>=settings.limit_gb*1000000000) return true;
    if (settings.yearly_cut!==true) return false;
    if (!(type(snapshot.yearly_used) in ['int','double']) || !(type(snapshot.yearly_limit) in ['int','double'])) return null;
    return snapshot.yearly_limit>0 && snapshot.yearly_used>=snapshot.yearly_limit;
};
// which of the two holds data off: 'cycle', 'year' or null
export function cut_by(settings,snapshot) {
    if (exceeded(settings,snapshot)!==true) return null;
    return settings.enabled && snapshot.cycle_used>=settings.limit_gb*1000000000 ? 'cycle' : 'year';
};

// Explicit I/O keeps offline tests on the real state machine without touching
// a WAN, RF permissions or the modem's command owner.
export function controller(io) {
    function reconcile(state,settings,slot,iface,status,boot) {
        let stop=state.stopped;
        if (stop && (stop.boot!=boot || stop.iface!=iface)) { delete state.stopped; stop=null; }
        let blocked=exceeded(settings.slots[slot],io.snapshot(slot));
        if (blocked==null) blocked=!!stop;
        if (blocked) {
            if (!stop && status.autostart===true) {
                state.stopped={boot,iface}; io.save(state); stop=state.stopped;
            }
            if (stop && (status.autostart===true || status.up || status.pending)) io.bus(iface,'down');
        }
        else if (stop) {
            if (status.autostart!==true && io.uci('network.'+iface+'.disabled','0')!='1' &&
                io.uci('network.'+iface+'.auto','1')!='0') io.bus(iface,'up');
            delete state.stopped;
        }
        return blocked;
    }
    function tick(force) {
        let now=io.now(), settings=config(io.settings()), state=io.state(), before=sprintf('%J',state);
        if (state.last?.result=='running') { state.last.result='failed'; state.last.detail='interrupted'; }
        let slot=io.active_slot(), iface=io.uci('unisoc_modem.main.data_interface','wan');
        if (!whole(iface,/^[a-zA-Z0-9_]{1,32}$/)) die('invalid_interface');
        if (io.switching()) return;
        let status=io.bus(iface,'status');
        if (io.active_slot()!=slot) return;
        let blocked=reconcile(state,settings,slot,iface,status,io.boot());
        let scheduled=due(state,settings.schedule,now);
        if (force || scheduled) {
            state.last={at:now,result:'running',slot:+slot}; io.save(state);
            try {
                state.last.result=blocked ? 'quota_blocked' : status.autostart!==true ||
                    io.uci('network.'+iface+'.disabled','0')=='1' ? 'wan_disabled' : io.restart(slot);
            } catch(e) { state.last.result='failed'; state.last.detail=e.message; }
        }
        if (before!=sprintf('%J',state)) io.save(state);
        io.status({active_slot:+slot,blocked,last_check:now});
    }
    // Explicit screen data control (kanoqwq/u30pro_openwrt f1992984) shares the cutoff worker's transaction lock.
    // Confirmations are tied to the active slot; never disable the peer quota. Consent turns off the cut that holds
    // data off: the cycle's line, the yearly cap's (#519), or both.
    function data(request) {
        let slot=''+request?.slot;
        if (!(slot in ['0','1']) || type(request?.enabled)!='bool' || type(request?.confirm)!='bool') die('invalid_config');
        if (io.switching() || io.active_slot()!=slot) die('selection_changed');
        let iface=io.uci('unisoc_modem.main.data_interface','wan');
        if (!whole(iface,/^[a-zA-Z0-9_]{1,32}$/)) die('invalid_interface');
        if (request.enabled && !io.data_allowed(slot)) die('radio_off');
        return io.configure(function() {
            if (io.switching() || io.active_slot()!=slot) die('selection_changed');
            let settings=config(io.settings()), state=io.state(), status=io.bus(iface,'status');
            let quota=settings.slots[slot], snapshot=io.snapshot(slot);
            let own=state.stopped?.boot==io.boot() && state.stopped?.iface==iface;
            let exceeded_now=exceeded(quota,snapshot);
            let blocked=exceeded_now===true || exceeded_now==null && own && (quota.enabled || quota.yearly_cut);
            if (request.enabled && blocked && !request.confirm)
                return {ok:1,slot:+slot,needs_confirm:true};
            if (io.switching() || io.active_slot()!=slot) die('selection_changed');
            if (request.enabled && blocked) {
                // with the accounting unknown, both cuts that could hold are released
                let by=cut_by(quota,snapshot), unknown=exceeded_now==null;
                if (unknown || by=='cycle') quota.enabled=false;
                if (quota.yearly_cut && (unknown || by=='year' || exceeded(quota,snapshot)===true)) quota.yearly_cut=false;
                io.write_config(settings); // Durable consent before WAN can resume.
            }
            if (state.stopped) {delete state.stopped;io.save(state);}
            if (request.enabled && status.available===false)
                io.bus(iface,'notify_proto',{action:5,available:true});
            io.bus(iface,request.enabled?'up':'down');
            io.status({active_slot:+slot,blocked:!request.enabled && blocked,last_check:io.now()});
            return {ok:1,slot:+slot,needs_confirm:false,enabled:request.enabled};
        });
    }
    function api(op,request) {
        if (type(request)!='object') die('invalid_config');
        if (op=='run') {
            if (request.confirm!==true) die('confirmation_required');
            io.check_idle(); io.spawn(true); return {ok:1};
        }
        let slot=''+request.slot;
        if (!(slot in ['0','1']) || slot=='1' && io.uci('unisoc_modem.main.sim_slots','1')!='2') die('invalid_slot');
        if (op=='set') {
            if (type(request.config)!='object') die('invalid_config');
            io.configure(function() {
                let settings=config(io.settings());
                if ('quota' in request.config) {
                    let quota=request.config.quota;
                    // a page from before sends no yearly_cut: the saved choice stays
                    if (type(quota)=='object' && !('yearly_cut' in quota))
                        quota={enabled:quota.enabled,limit_gb:quota.limit_gb,yearly_cut:settings.slots[slot].yearly_cut};
                    settings.slots[slot]=quota;
                }
                if ('schedule' in request.config) settings.schedule=request.config.schedule;
                io.write_config(config(settings));
            });
            io.spawn(false); return {ok:1};
        }
        if (op!='get') die('invalid_operation');
        let settings=config(io.settings()), state=io.state(), now=io.now();
        let planned=settings.schedule.enabled && now>=1704067200 ? next_run(now,settings.schedule.time) : null;
        return {ok:1,slot:+slot,quota:settings.slots[slot],schedule:settings.schedule,
            local_time:local(now),next_time:local(planned),last_time:local(state.last?.at),now,
            next_run:planned,last:state.last ?? null,runtime:io.runtime()};
    }
    return {reconcile,tick,api,data};
};
