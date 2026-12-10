// Production projection, including independent warning/cutoff thresholds.
import * as a from '/policy/traffic-alert.uc';
let count=0;
function check(v) { assert(v);count++; }
let s={slot:0,clock_ok:true,cycle_used:11e9,monthly_limit:10e9,today_used:2e9,
    daily_limit:3e9,cycle_start:'2026-12-01',cycle_end:'2027-01-01'};
const now=1796601600;
let p=a.project(s,{}, {},{},0,now);
check(p.available && p.notice.kind=='notice' && p.notice.cutoff_enabled===false);
p=a.project(s,{enabled:true,limit_gb:12},{},{},0,now);
check(p.notice.kind=='notice' && p.notice.cutoff_enabled && p.notice.cutoff_limit==12e9);
check(p.notice.key!=a.project(s,{}, {},{},0,now).notice.key);
let q={enabled:true,limit_gb:10}, r={active_slot:0,blocked:true}, w={up:false,pending:false,autostart:false};
check(a.project(s,q,r,w,0,now).notice.kind=='cutoff');
for(let bad in [{up:true,pending:false,autostart:false},{up:false,pending:true,autostart:false},{up:false,pending:false,autostart:true},{}])
    check(a.project(s,q,r,bad,0,now).notice.kind=='pending');
check(a.project(s,q,{active_slot:1,blocked:true},w,0,now).notice.kind=='pending');
check(a.project(s,q,{active_slot:0,blocked:true,error:'failed'},w,0,now).notice.kind=='pending');
check(!a.project(s,q,r,w,1,now).available);
s.slot=1;
check(a.project(s,q,{active_slot:1,blocked:true},w,1,now).notice.slot===1);
s.clock_ok=false;check(!a.project(s,q,r,w,1,now).available);s.clock_ok=true;
s.cycle_used=0;s.today_used=3e9;
check(a.project(s,{}, {},{},1,now).notice.daily);
let day=a.project(s,{}, {},{},1,now).notice.key;
check(day!=a.project(s,{}, {},{},1,now+86400).notice.key);
s.today_used=0;check(a.project(s,{}, {},{},1,now).notice===null);
s.mapping_error='ambiguous';check(!a.project(s,{}, {},{},1,now).available);delete s.mapping_error;
for(let v in [-1,'200000',null]) {s.cycle_used=v;check(!a.project(s,{}, {},{},1,now).available);}
s.cycle_used=11e9;s.today_used=1e9;
let stable=a.project(s,{}, {},{},1,now).notice.key;
for(let i=0;i<12000;i++) {
    s.cycle_used=11e9+i;
    check(a.project(s,{}, {},{},1,now).notice.key==stable);
}
// The billing year (#519): its notice after the cycle's, before the day's; its cut when the policy asks for one.
let keys_before={cycle:a.project(s,{}, {},{},1,now).notice.key};
s.cycle_used=0; s.today_used=3e9; keys_before.day=a.project(s,{}, {},{},1,now).notice.key;
s.yearly_limit=100e9; s.yearly_used=100e9; s.year_start='2026-01-01'; s.year_end='2027-01-01';
p=a.project(s,{}, {},{},1,now).notice;
check(p.kind=='notice' && p.yearly && !p.daily && p.used==100e9 && p.limit==100e9 && p.cycle_start=='2026-01-01' &&
    p.cycle_end=='2027-01-01' && index(p.key,':year:2026-01-01:')>0);
s.cycle_used=11e9; check(a.project(s,{}, {},{},1,now).notice.key==keys_before.cycle && !a.project(s,{}, {},{},1,now).notice.yearly);
s.cycle_used=0; s.yearly_used=99e9; check(a.project(s,{}, {},{},1,now).notice.key==keys_before.day);
s.today_used=0; check(a.project(s,{}, {},{},1,now).notice===null);
let yq={enabled:false,limit_gb:0,yearly_cut:true}, r1={active_slot:1,blocked:true};
check(a.project(s,yq,r1,w,1,now).notice===null);
s.yearly_used=100e9;
p=a.project(s,yq,r1,w,1,now).notice;
check(p.kind=='cutoff' && p.yearly && p.limit==100e9 && index(p.key,':year-cutoff:')>0 && p.cutoff_enabled===false);
check(a.project(s,{enabled:false,limit_gb:0,yearly_cut:false},r1,w,1,now).notice.kind=='notice');
// the cycle's own cut line wins when both hold
s.cycle_used=12e9; p=a.project(s,{enabled:true,limit_gb:10,yearly_cut:true},r1,w,1,now).notice;
check(p.kind=='cutoff' && !p.yearly && p.limit==10e9 && index(p.key,':cutoff:')>0);
// a snapshot from before the year has no yearly numbers: no yearly notice and no yearly cut
for (let k in ['yearly_limit','yearly_used','year_start','year_end']) delete s[k];
s.cycle_used=0; check(a.project(s,yq,r1,w,1,now).notice===null);
printf('PASS %d projection/threshold/slot/fault/endurance assertions\n',count);
