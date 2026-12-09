'use strict';
// The SIM page's PIN/PUK block: read once when the page opens and again after an unlock, never polled; shown only
// for a card that asks for its PIN or PUK; the codes are checked here, sent once and cleared from the fields.
const fs=require('fs'),path=require('path'),assert=require('assert');
const source=fs.readFileSync(path.resolve(__dirname,'../openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/sim.js'),'utf8');
function element(tag) {
    const n={tag,children:[],style:{},isConnected:true,className:'',hidden:false,
        append(...c){this.children.push(...c);},get options(){return this.children;}};
    Object.defineProperty(n,'textContent',{get(){return this._text||'';},set(v){this._text=v;if(v==='')this.children=[];}});
    return n;
}
function all(n,test){return (test(n)?[n]:[]).concat(...n.children.map(c=>all(c,test)));}
const tick=async()=>{for(let i=0;i<40;i++)await Promise.resolve();};

function page(slots,states) {
    const calls=[],toasts=[],polled=[];
    const M={injectCss(){},localizeMenu(){},translate:s=>s,selectViewedSlot(){},confirmBox:()=>Promise.resolve(false),
        busy(){},toast:(text,o)=>{toasts.push([text,o&&o.type]);return {close(){}};}};
    const rpc={declare:o=>(...args)=>{
        calls.push([o.method,...args]);
        if(o.method==='sim_pin_get')return Promise.resolve({ok:1,slot:args[0],state:states[args[0]]});
        if(o.method==='sim_pin_unlock') {
            const [slot,pin,puk]=args;
            const good=states[slot]==='SIM PUK'?puk==='84261937':pin==='2580';
            if(good)states[slot]='READY';
            return Promise.resolve(good?{ok:1,state:'READY'}:{ok:0,error:'pin_wrong',state:states[slot]});
        }
        return Promise.resolve({ok:1,ready:true,saved_sim:0,actual_sim:0});
    }};
    const view=new Function('view','rpc','poll','M','document','SimRadio',source)(
        {extend:o=>o},rpc,{add(f){polled.push(f);},remove(){}},M,{createElement:element},
        {attach:()=>({refresh:()=>Promise.resolve(),dispose(){}})});
    const root=view.render([{slots},{ok:1,ready:true,saved_sim:0,actual_sim:0},{}]);
    const box=all(root,n=>n.className.includes('mud-sim-pin'))[0];
    return {view,root,box,calls,toasts,polled,
        pinCalls:m=>calls.filter(c=>c[0]===m),
        inputs:()=>all(box,n=>n.tag==='input'),
        button:()=>all(box,n=>n.tag==='button')[0],
        labels:()=>all(box,n=>n.tag==='label').map(n=>n.textContent)};
}

(async()=>{
    {   // two cards, the second asks for its PIN
        const p=page(2,{'0':'READY','1':'SIM PIN'});
        assert(p.box,'the PIN block exists');
        assert.equal(p.box.hidden,true,'hidden until the state is known');
        await tick();
        assert.deepEqual(p.pinCalls('sim_pin_get'),[['sim_pin_get','0'],['sim_pin_get','1']]);
        assert.equal(p.box.hidden,false);
        assert.deepEqual(p.labels(),['SIM 2 · 需要 PIN','PIN']);
        const [pin]=p.inputs();
        assert.equal(pin.type,'password');assert.equal(pin.autocomplete,'off');assert.equal(pin.inputMode,'numeric');
        // the page's 2 s refreshers never read the PIN state
        for(const f of p.polled)await f();
        await tick();
        assert.equal(p.pinCalls('sim_pin_get').length,2,'PIN state is not polled');
        // a malformed PIN never leaves the page
        pin.value='12';p.button().onclick();await tick();
        assert.equal(p.pinCalls('sim_pin_unlock').length,0);
        assert.deepEqual(p.toasts.pop(),['PIN 应为 4–8 位数字','error']);
        // a wrong PIN: one call, cleared field, a re-read
        pin.value='1111';p.button().onclick();await tick();
        assert.deepEqual(p.pinCalls('sim_pin_unlock'),[['sim_pin_unlock','1','1111','']]);
        assert.equal(pin.value,'');
        assert.deepEqual(p.toasts.pop(),['PIN 或 PUK 不正确，剩余次数用完会锁卡','error']);
        assert.equal(p.pinCalls('sim_pin_get').length,4);
        assert.equal(p.box.hidden,false);
        // the right one unlocks and the block goes away
        p.inputs()[0].value='2580';p.button().onclick();await tick();
        assert.deepEqual(p.pinCalls('sim_pin_unlock')[1],['sim_pin_unlock','1','2580','']);
        assert.deepEqual(p.toasts.pop(),['SIM 2 · 已解锁','success']);
        assert.equal(p.box.hidden,true);
        assert.equal(p.inputs().length,0);
        p.view.unload();
    }
    {   // a PUK-locked single card: PUK and a new PIN, both checked before anything is sent
        const p=page(1,{'0':'SIM PUK'});
        await tick();
        assert.deepEqual(p.pinCalls('sim_pin_get'),[['sim_pin_get','0']]);
        assert.deepEqual(p.labels(),['SIM 1 · 需要 PUK','PUK','新 PIN']);
        const [puk,pin]=p.inputs();
        puk.value='1234';pin.value='7391';p.button().onclick();await tick();
        assert.equal(p.pinCalls('sim_pin_unlock').length,0);
        assert.deepEqual(p.toasts.pop(),['PUK 应为 8 位数字','error']);
        puk.value='84261937';pin.value='73';p.button().onclick();await tick();
        assert.equal(p.pinCalls('sim_pin_unlock').length,0);
        puk.value='84261937';pin.value='7391';p.button().onclick();await tick();
        assert.deepEqual(p.pinCalls('sim_pin_unlock'),[['sim_pin_unlock','0','7391','84261937']]);
        assert.equal(puk.value,'');assert.equal(pin.value,'');
        assert.equal(p.box.hidden,true);
        p.view.unload();
    }
    {   // a card that cannot be read leaves the block hidden
        const p=page(2,{'0':undefined,'1':'READY'});
        await tick();
        assert.equal(p.box.hidden,true);
        p.view.unload();
    }
    console.log('dashboard_sim_pin ok');
})().catch(e=>{console.error(e);process.exit(1);});
