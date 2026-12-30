// The Pro models' standby is a test the user switches on: nobody could try it on a device before the release. This
// keeps what the hotspot's sleep and the power-off did there, and makes the report the user may send. It stays on the
// device, and holds no network name, address, number or IMEI.
import * as fs from 'fs';

const ROOT=getenv('WIFI_SLEEP_ROOT') || '', DMESG=getenv('WIFI_SLEEP_DMESG') || 'dmesg';
// kept by an update, with the battery history beside it
const DIR=ROOT+'/etc/mu300/standby-test', LOG=DIR+'/log', FAULTS=DIR+'/faults', LIMIT=65536;
const FAULT=/set power on fail|firmware does not answer|cmd timed-out|SDIO (TX )?wake |BUG:|Oops|WARNING: /;
function read(path) {return trim(fs.readfile(ROOT+path) || '');}
function boot() {return substr(read('/proc/sys/kernel/random/boot_id'),0,8);}
function save(path,text) {return !!fs.writefile(path+'.new',text) && !!fs.rename(path+'.new',path);}
export function entries() {
    let out=[];
    for (let line in split(fs.readfile(LOG) || '','\n')) {
        let e=null;
        try {e=json(line);} catch(x) {}         // a line cut short by a power loss
        if (type(e)=='object') push(out,e);
    }
    return out;
};
// The kernel's log keeps only its newest lines: what matters of it is put aside with every entry, the newest 40 in their
// order. Returns these lines, and how often they or the log say that the Wi-Fi chip did not wake in this boot
// (aicwf_sdio.c, which limits the rate; only a boot's first five are kept, or they would leave no room for others), null
// when the log cannot be read.
const DEAD='SDIO TX wake failed';
function kernel() {
    let id=boot(), old=filter(split(fs.readfile(FAULTS) || '','\n'),l=>length(l)), fresh=[], dead=0, line;
    let few=length(filter(old,l=>index(l,id)==0 && index(l,DEAD)>=0)), pipe=fs.popen(DMESG+' 2>/dev/null','r');
    while (pipe && length(line=pipe.read('line'))) {
        let asleep=index(line,DEAD)>=0;
        if (asleep) dead++;
        if (!match(line,FAULT) || index(line,'ramoops')>=0) continue;
        line=id+' '+substr(replace(rtrim(line),/([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}/g,'xx'),0,200);
        if (line==fresh[-1] || (asleep && index(old,line)<0 && ++few>5)) continue;
        push(fresh,line);
    }
    let whole=pipe && pipe.close()===0;
    let lines=slice([...filter(old,l=>index(fresh,l)<0),...fresh],-40), text=join('\n',lines)+'\n';
    if (length(fresh) && text!=fs.readfile(FAULTS)) save(FAULTS,text);
    dead=max(dead,length(filter(lines,l=>index(l,id)==0 && index(l,DEAD)>=0)));
    return {dead:dead || whole ? dead : null,lines};
}
export function note(entry) {
    let id=boot();
    if (entry.e=='start') {          // of the device, after a stop, or again because it had died
        let last=entries()[-1];
        entry.e=last?.boot!=id ? 'boot' : last.e=='stop' ? 'start' : 'restart';
    }
    fs.mkdir(ROOT+'/etc/mu300',493);fs.mkdir(DIR,448);
    let line=sprintf('%J\n',{t:time(),up:+split(read('/proc/uptime'),' ')[0],boot:id,...entry});
    let text=fs.readfile(LOG) || '';
    if (length(text) && substr(text,-1)!='\n') text+='\n';
    if (length(text)+length(line)>LIMIT) {
        text=substr(text,-LIMIT/2);
        text=substr(text,index(text,'\n')+1);
    }
    save(LOG,text+line);
    kernel();
};
export function clear() {for (let path in [LOG,FAULTS]) fs.unlink(path);fs.rmdir(DIR);};

function clock(t) {let d=localtime(t);return sprintf('%02d-%02d %02d:%02d',d.mon,d.mday,d.hour,d.min);}
function battery() {
    let rows=[];
    for (let line in split(fs.readfile(ROOT+'/etc/mu300/battery/battery.csv') || '','\n')) {
        let f=split(line,',');
        if (length(f)>=6) push(rows,{t:+f[0],pct:+f[1],ma:-f[2],on:f[5]=='D'});
    }
    return rows;
}
function mean(rows,from,to) {
    let sum=0,n=0;
    for (let r in rows) if (r.on && r.t>=from && r.t<=to) {sum+=r.ma;n++;}
    return n ? sprintf('%d mA',sum/n+0.5) : '没有数据';
}
const WHY={key:'按键',screen:'按键或屏幕',power:'插电',setting:'改了设置',relay:'打开中继',off:'关掉热点',deaf:'读不到按键',outside:'别的程序打开',end:'服务停止',crash:'服务重启'};
const HELD={power:'接着电源',usb:'插着 USB 设备',bluetooth:'蓝牙在用',update:'正在更新或安装',forward:'开着短信转发',screen:'有人在用屏幕',poweroff_failed:'关机没有完成'};
function counted(list,names) {
    let n={}, out=[];
    for (let key in list) n[key]=(n[key] ?? 0)+1;
    for (let key,count in n) push(out,(names[key] ?? key)+' '+count);
    return join('、',out);
}
// status: what the service says now, null when it does not run.
export function report(status) {
    let seen=kernel(), dead=seen.dead, log=entries(), rows=battery(), out=['MU300 Fusion 待机测试报告'], now=time();
    let add=(...text)=>push(out,sprintf(...text));
    add('系统 %s，内核 %s，机型 %s %s',read('/etc/mu300/image-version') || '?',read('/proc/sys/kernel/osrelease') || '?',read('/etc/mu300/model'),read('/etc/mu300/device-model'));
    add('现在 %s，开机于 %s',clock(now),clock(now-int(split(read('/proc/uptime'),' ')[0])));
    if (status) add('设置：%s，自动关机 %s，低于 15%% 提前关机 %s；现在：%s%s',status.minutes ? status.minutes+' 分钟后休眠' : '不休眠',
        status.poweroff ? status.poweroff+' 分钟' : '关',status.low ? '开' : '关',status.state,status.error ? '，错误 '+status.error : '');
    else push(out,'测试没有打开，或服务没有运行');
    add('Wi-Fi 芯片叫不醒（%s，本次开机）：%s；%s',DEAD,dead==null ? '?' : dead ? '至少 '+dead+' 次' : '0 次',
        {'1':'它会确认醒来','-1':'它从不确认醒来，驱动照样发送'}[read('/sys/module/aic8800_fdrv/parameters/wake_confirmed')] ?? '还不知道它会不会确认醒来');
    let sleeps=[], ups=[], held=[], offs=[], lost=0, errors=[], restarts=0, open=null;
    for (let e in log) {
        if (open && e.boot!=open.boot) {
            open.how='设备关机或重启';
            if (e.t-e.up>open.t) open.until=e.t-e.up;        // what follows is the next boot's
            open=null;
        }
        if (e.e=='sleep') {open=e;push(sleeps,e);}
        else if (e.e=='wake') {
            if (open) {open.end=e.t;open.minutes=(e.up-open.up)/60;open.how=WHY[e.why] ?? e.why;open=null;}
        }
        else if (e.e=='up') {
            push(ups,e.s);
            if (e.late) {lost--;if (length(sleeps)) sleeps[-1].back=e.s;}      // by itself, after it had been given up
            else if (sleeps[-1]?.back===false) sleeps[-1].again=true;
            else if (length(sleeps)) sleeps[-1].back=e.s;
        }
        else if (e.e=='up_failed') {lost++;if (length(sleeps)) sleeps[-1].back=false;}
        else if (e.e=='stay') push(held,e.why);
        else if (e.e=='off') {
            push(offs,e);e.slept=open;
            if (open) {open.end=e.t;open.minutes=(e.up-open.up)/60;open.how='自动关机';open=null;}
        }
        else if (e.e=='error') {
            push(errors,e.error);
            if (e.error=='poweroff_failed' && length(offs) && !offs[-1].next) {     // it did not go off, the sleep went on
                open=pop(offs).slept;
                for (let key in ['end','minutes','how']) if (open) delete open[key];
            }
        }
        else if (e.e=='restart') restarts++;
        if (e.e=='boot' && length(offs) && offs[-1].next==null) offs[-1].next=e;
    }
    ups=sort(ups,(a,b)=>a-b);
    add('休眠 %d 次，热点恢复 %d 次，没有恢复 %d 次%s',length(sleeps),length(ups),lost,
        length(ups) ? sprintf('；恢复用时 最短 %.1f、中间 %.1f、最长 %.1f 秒',ups[0],ups[int((length(ups)-1)/2)],ups[-1]) : '');
    if (length(errors)) add('出错：%s',counted(errors,{}));
    if (restarts) add('服务异常重启 %d 次',restarts);
    if (length(sleeps)) push(out,'','每次休眠（最近 40 次）：开始 | 多久 | 电量 | 休眠前电流 | 休眠中电流 | 怎样结束');
    for (let s in slice(sleeps,-40)) {
        let end=s.end ?? (s===open ? now : null), till=end ?? s.until;
        let seen=filter(rows,r=>r.t>=s.t-60 && (till==null || r.t<till)), last=null;
        for (let r in seen) {if (last && r.t-last.t>300) break;last=r;}        // the record stops when the device does
        end ??= last?.t ?? s.t;
        add('%s | %d 分钟 | %s%% → %s%% | %s | %s | %s%s',clock(s.t),(s.minutes ?? (end-s.t)/60)+0.5,s.pct ?? '?',last?.pct ?? '?',
            mean(rows,s.t-420,s.t-60),mean(rows,s.t+120,end-60),s.how ?? '还在休眠',
            s.back===false ? '，热点没有恢复'+(s.again ? '，再按一次后恢复' : '') : s.back!=null ? sprintf('，%.1f 秒后热点恢复',s.back) : '');
    }
    if (length(offs) || length(held)) push(out,'','待机自动关机：');
    for (let o in offs) add('%s %s，电量 %s%%；%s',clock(o.t),o.why=='low_battery' ? '电量低' : '待机时间到',o.pct ?? '?',
        o.next ? sprintf('%d 分钟后再次开机，电量 %s%%',(o.next.t-o.t)/60,o.next.pct ?? '?') : '之后没有开机记录');
    if (length(held)) add('到时间但没有关机：%s',counted(held,HELD));
    push(out,'',length(seen.lines) ? '内核报错（最近 40 行）：' : dead==null ? '读不到内核日志' : '内核没有报错',...seen.lines);
    return join('\n',out)+'\n';
};
