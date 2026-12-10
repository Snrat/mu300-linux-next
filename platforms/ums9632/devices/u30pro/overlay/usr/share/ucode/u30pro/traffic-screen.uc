// Screen projection only. The existing traffic owner counts bytes and controls WAN.
// Require the match to cover the input: newer ucode may treat ^/$ as line anchors.
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }
function bytes(n) {
    return type(n) in ['int','double'] && n>=0 && n<=1e17;
}
export function project(snapshot,quota,runtime,wan,slot,label) {
    let s=snapshot?.status;
    if (!(slot in ['0','1']) || s?.slot!==+slot || s?.clock_ok!==true ||
        s.mapping_error || !bytes(s.cycle_used) || !bytes(s.monthly_limit) ||
        !bytes(s.daily_limit) || !bytes(s.today_used) || !bytes(s.month_used) ||
        !whole(s.cycle_start || '',/^\d{4}-\d{2}-\d{2}$/) ||
        !whole(s.cycle_end || '',/^\d{4}-\d{2}-\d{2}$/)) return {traffic_ready:0};
    // the billing year (#519), as on the web pages; a snapshot from before has none
    let has_year=bytes(s.yearly_limit) && bytes(s.yearly_used) && whole(s.year_start || '',/^\d{4}-\d{2}-\d{2}$/) &&
        whole(s.year_end || '',/^\d{4}-\d{2}-\d{2}$/);
    let cycle_cut=quota?.enabled===true && bytes(quota.limit_gb) && quota.limit_gb>0 &&
        s.cycle_used>=quota.limit_gb*1e9;
    let year_cut=quota?.yearly_cut===true && has_year && s.yearly_limit>0 && s.yearly_used>=s.yearly_limit;
    let cutoff=cycle_cut || year_cut;
    let stopped=cutoff && !runtime?.error && runtime?.active_slot===+slot && runtime?.blocked===true &&
        wan?.autostart===false && wan.up in [0,false] && wan.pending===false;
    let monthly=s.monthly_limit>0 && s.cycle_used>=s.monthly_limit;
    let yearly=has_year && s.yearly_limit>0 && s.yearly_used>=s.yearly_limit;
    let daily=s.daily_limit>0 && s.today_used>=s.daily_limit;
    let kind=cutoff ? (stopped?3:2) : monthly || yearly || daily ? 1 : 0;
    let period=cutoff ? (cycle_cut?'cycle':'year') : monthly ? 'cycle' : yearly ? 'year' : 'day';
    let today=localtime(time());
    // a cycle or daily alert keeps the key it had before the year, so one already confirmed stays confirmed
    let key=kind ? join(':',[slot,cutoff?(cycle_cut?'cutoff':'year-cutoff'):period,
        period=='day' ? sprintf('%04d-%02d-%02d',today.year,today.mon,today.mday) : period=='year' ? s.year_start : s.cycle_start,
        cycle_cut?quota.limit_gb*1e9:period=='year'?s.yearly_limit:period=='cycle'?s.monthly_limit:s.daily_limit,kind]) : '';
    // the card shows the period closer to its cap first, the year on a tie
    let show_year=has_year && s.yearly_limit>0 &&
        (!(s.monthly_limit>0) || s.yearly_used/s.yearly_limit>=s.cycle_used/s.monthly_limit);
    return {traffic_ready:1,traffic_slot:+slot,traffic_label:label || 'SIM '+(+slot+1),
        traffic_plan:s.plan_name || '',traffic_used:int(show_year?s.yearly_used:s.cycle_used),
        traffic_limit:int(show_year?s.yearly_limit:s.monthly_limit),
        traffic_today:int(s.today_used),traffic_month:int(s.month_used),traffic_end:show_year?s.year_end:s.cycle_end,
        traffic_yearly:show_year?1:0,
        traffic_alert:kind,traffic_key:key,
        traffic_alert_used:int(period=='day'?s.today_used:period=='year'?s.yearly_used:s.cycle_used),
        traffic_daily:kind==1 && period=='day'?1:0,traffic_alert_yearly:kind && period=='year'?1:0};
};
