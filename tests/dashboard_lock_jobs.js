'use strict';
const fs = require('fs'), path = require('path'), assert = require('assert');
const root = path.resolve(__dirname, '../openwrt/luci-app-mu300');
const common = fs.readFileSync(path.join(root, 'htdocs/luci-static/resources/mu300/common.js'), 'utf8');
let lang = 'zh', now = 0, serial = 0, calls = 0, response;
const timers = new Map();
const set = (fn, ms) => { let id=++serial; timers.set(id,{fn,at:now+ms}); return id; };
const clear = id => timers.delete(id);
const flush = async () => { for(let i=0;i<12;i++) await Promise.resolve(); };
async function advance(ms) {
    const end = now+ms;
    for (;;) {
        const next=[...timers].filter(([,t])=>t.at<=end).sort((a,b)=>a[1].at-b[1].at)[0];
        if(!next) break;
        now=next[1].at; timers.delete(next[0]); next[1].fn(); await flush();
    }
    now=end; await flush();
}
const M = new Function('rpc','baseclass','L','document','navigator','setTimeout','clearTimeout', common)(
    {declare:o=>o.method==='lock_status' ? (id,slot)=>{ assert.equal(slot,'0'); calls++; return response(id); } :
        o.method==='sim_get' ? async()=>({actual_sim:0,slots:2}) : ()=>{}},
    {extend:x=>x}, {env:{get lang(){return lang;}}}, {}, {}, set, clear);
const start = {ok:1,id:'abcdefghij'};
async function main() {
    // The LTE line names its table's source, in every page language.
    for (const [table, zh, en, tr] of [['detected-W26.25.1', '本机检测', 'reported by this modem', 'bu modemin bildirdiği'],
            ['u30air-unmeasured', '固件未实测', 'firmware not measured', 'yazılım ölçülmedi'],
            ['u30air-W26.25.1', '内置表', 'built-in table', 'yerleşik tablo'], ['f50', '内置表', 'built-in table', 'yerleşik tablo']]) {
        assert.equal(M.lteTableSource(table), zh);
        lang = 'en'; assert.equal(M.translate(M.lteTableSource(table)), en);
        lang = 'tr'; assert.equal(M.translate(M.lteTableSource(table)), tr);
        lang = 'zh';
    }
    for (const none of ['', null, undefined]) assert.equal(M.lteTableSource(none), '');
    // No wall-clock comparisons: even a huge client/device date difference is irrelevant.
    const oldDate = Date.now;
    Date.now = () => { throw Error('wall clock used'); };
    let resolveRequest, completed = false;
    response = () => new Promise(r=>{resolveRequest=r;});
    const pending = M.waitLockJob(start).then(()=>{completed=true;});
    await advance(5000); assert.equal(calls,1); assert.equal(completed,false);
    resolveRequest({...start,state:'running',ok:0}); await flush();
    await advance(1000); assert.equal(calls,2);
    resolveRequest({...start,state:'done'}); await pending;
    assert.equal(completed,true); assert.equal(timers.size,0);
    for (const result of [null, {...start,state:'error',error:'模组拒绝了设置'},
        {...start,state:'done',ok:0}, {...start,id:'different',state:'done'}, {...start,state:'unknown'}]) {
        response = async()=>result;
        await assert.rejects(M.waitLockJob(start)); assert.equal(timers.size,0);
    }
    response = async()=>{throw Error('offline');};
    await assert.rejects(M.waitLockJob(start), /无法查询操作结果/);
    response = async()=>({...start,state:'queued',ok:0});
    let error;
    M.waitLockJob(start).catch(e=>{error=e;});
    await advance(241000); assert.match(error.message,/应用超时/); assert.equal(timers.size,0);
    let active=true;
    M.waitLockJob(start,()=>active).catch(e=>{error=e;}); await flush(); active=false;
    let before=calls; await advance(1000); assert.equal(calls,before); assert.equal(timers.size,0);
    Date.now = oldDate;
    // All newly emitted backend error messages are translated in both locales.
    let messages = ['已应用并核对模组状态','等待模组能力数据','正在确认设置结果…'];
    messages.push('状态暂不可读，请刷新后重试',
        'EN-DC 将在支持 5G 的网络模式下生效。',
        'EN-DC 设置已保存，将在支持 5G 的网络模式下生效。',
        '关闭后只停止下次开机回放，已保存的网络、VoLTE 和 VoNR 设置不会被删除。',
        'VoLTE 用于 4G 通话，VoNR 用于 5G SA 通话。设置按当前查看的 SIM 保存，并跟随“开机自动应用”。',
        'VoNR 的改动要等模组重新注册网络后才用于通话，例如在状态看板关开一次“蜂窝射频”。',
        '关闭 VoLTE 或 VoNR 不等于屏蔽全部来电和短信，传统网络业务仍可能到达。');
    for (const file of ['lock','lock-apply.sh','lock-jobs.sh']) {
        const src=fs.readFileSync(path.join(root,'root/usr/libexec/unisoc-modem',file),'utf8');
        messages.push(...[...src.matchAll(/'([^'\n]*[\u3400-\u9fff][^'\n]*)'/g)]
            .map(m=>m[1]).filter(s=>!s.includes('{')));
        // JSON error replies (printf formats, braces and all) reach the page too
        messages.push(...[...src.matchAll(/"error":"([^"\n]*[\u3400-\u9fff][^"\n]*)"/g)].map(m=>m[1]));
    }
    assert(messages.includes('锁定状态读取失败，请刷新'));
    const locks = fs.readFileSync(path.join(root, 'htdocs/luci-static/resources/view/mu300/locks.js'), 'utf8');
    messages.push('清除全部蜂窝锁定', '清除当前 SIM 全部锁定', '清除 SIM %s 的全部锁定？', '确认清除',
        '查看卡槽已改变，请重新确认操作', '当前 SIM 的全部锁定已清除，已核对并清理保存配置',
        '正在后台应用 清除当前 SIM 全部锁定 …（SFUN 重启 + 重新驻网，约半分钟）');
    messages.push(...[...locks.matchAll(/(?:<div class="mud-note">|message: ')([^<'\n]*清除[^<'\n]*)/g)].map(m=>m[1]));
    for (lang of ['en','tr']) for (const text of messages)
        assert(!/[\u3400-\u9fff]/.test(M.translate(text)),lang+': '+text);
    // Execute the actual page handlers with a minimal DOM: don't clear a
    // modem in a browser test, but do check confirmation, SIM scope and busy.
    let selected=1, confirm, modal, requests=[], finishJob, failJob, notes=[];
    const elements=new Map();
    const voices=['volte','vonr'].map(kind=>({
        dataset:{voice:kind},setAttribute(k,v){this[k]=v;}
    }));
    assert(!locks.includes('data-enabled='));
    assert(!locks.includes("['ims','volte','vonr']"));
    assert(locks.includes('role="switch"'));
    const pageRoot={isConnected:true, querySelectorAll:selector=>selector==='[data-voice]' ? voices : voices.filter(b=>selector==='[data-voice="'+b.dataset.voice+'"]'), querySelector:selector=>{
        if(!elements.has(selector)) elements.set(selector, {
            classList:{toggle:()=>{}}, addEventListener:()=>{}, querySelectorAll:()=>[], children:[]
        });
        return elements.get(selector);
    }};
    const fakeM={selectedSlot:()=>selected, translate:M.translate, esc:s=>s,
        confirmBox:(title,message,options)=>{
            modal={title,message,options}; return new Promise(r=>{confirm=r;});
        }, busy:(button,on)=>{button.busy=on;},
        callLockSet:(kind,val)=>{requests.push({kind,val,slot:selected}); return Promise.resolve({...start,kind});},
        waitLockJob:()=>new Promise((resolve,reject)=>{finishJob=resolve;failJob=reject;})};
    const page = new Function('view','R','M','L','AutoMode','Roaming',locks)(
        {extend:x=>x},{poll:()=>()=>{}},fakeM,{resolveDefault:x=>Promise.resolve(x)},
        {attach:()=>({update(){},reload(){}})}, {mount:()=>({reload(){},dispose(){}})});
    page.refresh=()=>Promise.resolve();
    page.note=(text,type)=>notes.push({text,type});
    page.wire(pageRoot);
    page.lastLock={endc:'1',endc_saved:'off',endc_deferred:1};
    assert.equal(page.endcOn(),false);
    const endcButton=elements.get('#mud-lock-endc');
    endcButton.onclick();confirm(true);await flush();
    assert.deepEqual(requests,[{kind:'endc',val:'on',slot:1}]);
    finishJob({...start,kind:'endc'});await flush();
    assert.match(notes.at(-1).text,/EN-DC 设置已保存/);
    page.lastLock.endc_deferred=0;
    assert.equal(page.endcOn(),true); // Live modem state wins after NR is restored.
    requests.length=0;notes.length=0;
    page.lastLock={volte:{enabled:true},vonr:{enabled:true}};
    page._root=pageRoot;
    page.paintVoiceSwitches(page.lastLock);
    for(const kind of ['volte','vonr']) {
        const btn=voices.find(b=>b.dataset.voice===kind);
        assert.equal(btn['aria-checked'],'true');
        assert.equal(btn.disabled,false);
        btn.onclick();assert.equal(modal.options.danger,false);
        confirm(false);await flush();assert.equal(requests.length,0);
        btn.onclick();confirm(true);await flush();
        assert.deepEqual(requests,[{kind,val:'off',slot:1}]);
        assert.equal(btn.busy,true);
        finishJob({...start,kind});await flush();
        assert.equal(btn.busy,false);assert.equal(page._applying,false);
        requests.length=0;notes.length=0;
    }
    // The same button toggles in both directions, follows live readback,
    // and cannot guess an unreadable state or send a request while busy.
    const toggle=voices[0];
    page.lastLock.volte.enabled=false;
    page.paintVoiceSwitches(page.lastLock);
    assert.equal(toggle['aria-checked'],'false');
    toggle.onclick();confirm(true);await flush();
    assert.deepEqual(requests,[{kind:'volte',val:'on',slot:1}]);
    finishJob({...start,kind:'volte'});await flush();
    requests.length=0;
    page.lastLock.volte.enabled=null;
    page.paintVoiceSwitches(page.lastLock);
    assert.equal(toggle.disabled,true);
    toggle.onclick();await flush();assert.equal(requests.length,0);
    page.lastLock.volte.enabled=true;page._applying=true;
    page.paintVoiceSwitches(page.lastLock);
    assert.equal(toggle.disabled,true);
    page._applying=false;
    page.paintVoiceSwitches(page.lastLock);
    const reset=elements.get('#mud-lock-reset');
    lang='en'; reset.onclick();
    assert.equal(modal.title,'Clear all locks for SIM 2?');
    assert.equal(modal.options.danger,true);
    assert.equal(modal.options.okText,'确认清除');
    confirm(false); await flush(); assert.equal(requests.length,0);
    reset.onclick(); selected=0; confirm(true); await flush();
    assert.equal(requests.length,0); assert.match(notes.at(-1).text,/查看卡槽已改变/);
    selected=1; reset.onclick(); confirm(true); await flush();
    assert.deepEqual(requests,[{kind:'reset',val:'auto',slot:1}]);
    assert.equal(reset.busy,true); assert.equal(page._applying,true);
    reset.onclick(); confirm(true); await flush(); assert.equal(requests.length,1);
    finishJob({...start,kind:'reset'}); await flush();
    assert.equal(reset.busy,false); assert.equal(page._applying,false);
    assert.equal(notes.at(-1).type,'success'); assert.match(notes.at(-1).text,/全部锁定已清除/);
    reset.onclick(); confirm(true); await flush();
    failJob(Error('readback mismatch')); await flush();
    assert.equal(reset.busy,false); assert.equal(page._applying,false);
    assert.equal(notes.at(-1).type,'error'); assert.match(notes.at(-1).text,/readback mismatch/);
    reset.onclick(); page._disposed=true; confirm(true); await flush();
    assert.equal(requests.length,2);
    // An unreadable lock state is the getter's one error object: the readback
    // line shows it in the page language instead of painting automatic.
    page._disposed=false;
    page.lastLock={auto_apply:1,error:'锁定状态读取失败，请刷新'};
    page.paint();
    assert.equal(elements.get('#mud-lock-nrline').textContent,M.translate('锁定状态读取失败，请刷新'));
    assert(!/[\u3400-\u9fff]/.test(elements.get('#mud-lock-nrline').textContent));
    // The refresh button reports that error; only a readable state is "refreshed".
    let fresh={auto_apply:1,error:'锁定状态读取失败，请刷新'};
    fakeM.callLockFresh=()=>Promise.resolve(fresh);
    page.loadServing=()=>{};
    const refreshButton=elements.get('#mud-lock-refresh');
    refreshButton.onclick(); await flush();
    assert.deepEqual(notes.at(-1),{text:'锁定状态读取失败，请刷新',type:'error'});
    assert.equal(refreshButton.busy,false);
    fresh={auto_apply:1,mode:{label:'auto'}};
    refreshButton.onclick(); await flush();
    assert.deepEqual(notes.at(-1),{text:'已刷新',type:'success'});
    console.log('Lock jobs: verified completion, failures, clock skew, single-flight, timeout, dispose and i18n OK');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
