// The report's numbers, from made-up records in a scratch root (WIFI_SLEEP_ROOT); WIFI_SLEEP_DMESG reads the file below.
import * as fs from 'fs';
import * as test from '/policy/standby-test.uc';
const ROOT=getenv('WIFI_SLEEP_ROOT'), DIR='/etc/mu300/standby-test', DAY=1798300800;       // 2026-12-26 16:00 UTC
function put(path,text) {
    let at='';
    for (let part in split(fs.dirname(ROOT+path),'/')) {at+=part+'/';fs.mkdir(at);}
    fs.writefile(ROOT+path,text);
}
let rows, log;
function battery(from,to,pct,ma,state) {for (let t=DAY+from;t<DAY+to;t+=60) rows+=sprintf('%d,%d,%d,%d,3900,%s,300\n',t,pct,-ma,-ma*4,state ?? 'D');}
function entry(at,up,boot,e) {log+=sprintf('%J\n',{t:DAY+at,up,boot,...e});}
function lines(cut) {
    put('/etc/mu300/battery/battery.csv',rows);put(DIR+'/log',log+(cut ?? ''));
    return map(filter(split(test.report(null),'\n'),l=>match(l,/^[0-9]{2}-[0-9]{2} |^休眠 |^到时间|^出错/)),l=>replace(l,/^[0-9]{2}-[0-9]{2} /,''));
}
function same(what,got,want) {if (sprintf('%J',got)!=sprintf('%J',want)) die(sprintf('%s:\n%J\nexpected\n%J\n',what,got,want));}
function begin() {rows='';log='';put('/proc/sys/kernel/random/boot_id','cccc3333-now');put('/proc/uptime','500.5 1');put('/dmesg','');}

// Woken by a key, then switched off and started again; a last line cut short.
begin();
battery(0,300,91,900,'C');battery(300,600,90,400);battery(600,720,90,300);battery(720,4200,89,60);battery(4200,4800,88,400);
battery(4800,12000,87,50);battery(40000,40300,87,420);
entry(0,10,'aaaa1111',{e:'boot',pct:90});entry(600,610,'aaaa1111',{e:'sleep',pct:90});entry(4200,4210,'aaaa1111',{e:'wake',why:'key'});entry(4203,4213,'aaaa1111',{e:'up',s:3.21});
entry(4800,4810,'aaaa1111',{e:'sleep',pct:88});entry(12000,12010,'aaaa1111',{e:'off',why:'standby',pct:87});entry(12001,12011,'aaaa1111',{e:'stop'});entry(40000,40,'bbbb2222',{e:'boot',pct:87});
same('a night',lines('{"t":17'),['休眠 2 次，热点恢复 1 次，没有恢复 0 次；恢复用时 最短 3.2、中间 3.2、最长 3.2 秒',
    '16:10 | 60 分钟 | 90% → 89% | 400 mA | 60 mA | 按键，3.2 秒后热点恢复','17:20 | 120 分钟 | 88% → 87% | 400 mA | 50 mA | 自动关机',
    '19:20 待机时间到，电量 87%；466 分钟后再次开机，电量 87%']);
// It died asleep and was started again at once: the hours in use after that are not the sleep's.
begin();
battery(0,600,90,400);battery(600,2400,88,60);battery(2520,30000,40,380);
entry(0,10,'aaaa1111',{e:'boot',pct:90});entry(600,610,'aaaa1111',{e:'sleep',pct:90});entry(2520,40,'bbbb2222',{e:'boot',pct:88});
same('a restart',lines(),['休眠 1 次，热点恢复 0 次，没有恢复 0 次','16:10 | 29 分钟 | 90% → 88% | 400 mA | 60 mA | 设备关机或重启']);
// A power-off that did not happen; a hotspot that came late by itself, one that needed another key, one that stayed away.
begin();
entry(0,10,'aaaa1111',{e:'boot',pct:90});entry(600,610,'aaaa1111',{e:'sleep',pct:90});entry(7800,7810,'aaaa1111',{e:'off',why:'standby',pct:80});
entry(7860,7870,'aaaa1111',{e:'error',error:'poweroff_failed'});entry(7860,7870,'aaaa1111',{e:'stay',why:'poweroff_failed'});
entry(11400,11410,'aaaa1111',{e:'wake',why:'power'});entry(11490,11500,'aaaa1111',{e:'up_failed'});entry(11510,11520,'aaaa1111',{e:'up',s:110,late:true});
entry(12000,12010,'aaaa1111',{e:'sleep',pct:80});entry(12600,12610,'aaaa1111',{e:'wake',why:'screen'});entry(12690,12700,'aaaa1111',{e:'up_failed'});
entry(12700,12710,'aaaa1111',{e:'error',error:'started_again'});entry(12705,12715,'aaaa1111',{e:'up',s:5});
entry(13200,13210,'aaaa1111',{e:'sleep',pct:79});entry(13800,13810,'aaaa1111',{e:'wake',why:'key'});entry(13890,13900,'aaaa1111',{e:'up_failed'});
entry(20000,40,'bbbb2222',{e:'boot',pct:70});
same('faults',lines(),['休眠 3 次，热点恢复 2 次，没有恢复 2 次；恢复用时 最短 5.0、中间 5.0、最长 110.0 秒','出错：poweroff_failed 1、started_again 1',
    '16:10 | 180 分钟 | 90% → ?% | 没有数据 | 没有数据 | 插电，110.0 秒后热点恢复','19:20 | 10 分钟 | 80% → ?% | 没有数据 | 没有数据 | 按键或屏幕，热点没有恢复，再按一次后恢复',
    '19:40 | 10 分钟 | 79% → ?% | 没有数据 | 没有数据 | 按键，热点没有恢复','到时间但没有关机：关机没有完成 1']);

// The kernel's lines: the newest 40 in their order however often they are read, and no address.
function faults() {return filter(split(fs.readfile(ROOT+DIR+'/faults') || '','\n'),l=>length(l));}
let kernel='';
for (let n=1;n<=60;n++) kernel+=sprintf('[%5d.0] cmd timed-out of 02:00:00:00:00:%02d\n',n,n);
put('/dmesg',kernel);
for (let n=0;n<3;n++) {test.note({e:'stop'});same('forty',[length(faults()),faults()[0],faults()[-1]],[40,'cccc3333 [   21.0] cmd timed-out of xx','cccc3333 [   60.0] cmd timed-out of xx']);}
fs.unlink(ROOT+DIR+'/faults');kernel='[ 1.0] cmd timed-out\n';
for (let n=2;n<=30;n++) kernel+=sprintf('[%5d.0] aicwf_sdio mmc1:390b:1: SDIO TX wake failed: -110\n',n);
put('/dmesg',kernel);test.note({e:'stop'});test.note({e:'stop'});same('a chip that does not wake',length(faults()),6);
if (index(test.report(null),'Wi-Fi 芯片叫不醒（SDIO TX wake failed，本次开机）：至少 29 次')<0) die(test.report(null));
// Whether the chip confirms a wake is the driver's own word: its log line may be gone by the time the test is switched on.
let first=()=>filter(split(test.report(null),'\n'),l=>index(l,'Wi-Fi 芯片')==0)[0], WAKES='Wi-Fi 芯片叫不醒（SDIO TX wake failed，本次开机）：';
same('no driver',first(),WAKES+'至少 29 次；还不知道它会不会确认醒来');
put('/dmesg','');same('put aside, and gone from the log',first(),WAKES+'至少 5 次；还不知道它会不会确认醒来');
put(DIR+'/faults','bbbb2222 [ 2.0] SDIO TX wake failed: -110\n');        // another boot's
for (let value,text in {'0':'还不知道它会不会确认醒来','1':'它会确认醒来','-1':'它从不确认醒来，驱动照样发送'}) {
    put('/sys/module/aic8800_fdrv/parameters/wake_confirmed',value+'\n');same('wake_confirmed '+value,first(),WAKES+'0 次；'+text);
}
// What the driver says of it is put aside too, and a report just after the record was cleared still has the kernel's lines.
put('/dmesg','[ 9.0] aicwf_sdio mmc1:390b:1: SDIO wake never confirmed: sending all the same\n[ 9.1] fine\n');test.clear();
if (index(test.report(null),'内核报错（最近 40 行）：\ncccc3333 [ 9.0] aicwf_sdio mmc1:390b:1: SDIO wake never confirmed: sending all the same\n')<0 || fs.stat(ROOT+DIR)) die('after clearing: '+test.report(null));
fs.unlink(ROOT+'/dmesg');same('a log that cannot be read',[first(),split(trim(test.report(null)),'\n')[-1]],[WAKES+'?；它从不确认醒来，驱动照样发送','读不到内核日志']);put('/dmesg','');
// The record stays small and whole.
for (let n=0;n<900;n++) test.note({e:'stay',why:'forward'});
if (fs.stat(ROOT+DIR+'/log').size>65536 || length(test.entries())<300 || length(test.entries())!=length(split(trim(fs.readfile(ROOT+DIR+'/log')),'\n'))) die('the record\n');
test.clear();if (fs.stat(ROOT+DIR)) die('cleared\n');
print('PASS report: times, currents, restarts, power-offs, late and missing hotspots, kernel lines, size\n');
