"""Actual LuCI battery view for both history owners: themes, languages, mobile, RPC races and controls."""
from itertools import product
from pathlib import Path
from playwright.sync_api import sync_playwright

TOP=next(p for p in Path(__file__).resolve().parents if (p/'tools/build-release.py').is_file())
PLUGIN='luci-app-t551m' if (TOP/'openwrt/luci-app-t551m').is_dir() else 'luci-app-mu300'
JS=TOP/'openwrt'/PLUGIN/'htdocs/luci-static/resources'
CHROME=Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
sources={k:(JS/p).read_text(encoding='utf8') for k,p in {
    'common':'mu300/common.js','charge':'mu300/charge.js','view':'mu300/battery-view.js'}.items()}
# One shared page; each entry fixes its ubus object and never calls the other.
ENTRIES=(('view/mu300/battery.js','unisoc-battery-history'),('view/mu300/battery-u30pro.js','u30pro.battery'))
entries={entry:(JS/entry).read_text(encoding='utf8') for entry,_ in ENTRIES}
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=str(CHROME)) if CHROME.is_file() else p.chromium.launch()
    for (entry,owner),theme,dark,lang,width in product(ENTRIES,('aurora','bootstrap'),(False,True),('zh-cn','en','tr'),(360,1280)):
        page=browser.new_page(viewport={'width':width,'height':1100})
        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.set_content('<main></main>')
        page.evaluate(r'''({sources,entry,owner,theme,dark,lang})=>{
            window.L={env:{lang},resolveDefault:(p,d)=>p.catch(()=>d)};
            document.documentElement.lang=lang;
            const surface=dark?'#202329':'#fff',text=dark?'#eee':'#202329',muted=dark?'#a5a9b0':'#626874',border=dark?'#383c44':'#dce0e6';
            const tokens=theme==='aurora'?{'surface':surface,'surface-sunken':dark?'#15171b':'#f4f5f7','text':text,'text-muted':muted,'hairline':border,'brand':'#22a474','on-brand':'#fff'}:{'background-color-high':surface,'background-color-low':dark?'#15171b':'#f4f5f7','text-color-high':text,'text-color-medium':muted,'text-color-low':muted,'border-color-low':border,'primary-color-high':'#22a474','on-primary-color':'#fff'};
            document.documentElement.style.cssText=Object.entries(tokens).map(([k,v])=>'--'+k+':'+v).join(';');
            document.body.style.cssText='font-family:Arial,sans-serif;margin:16px;background:'+(dark?'#15171b':'#f4f5f7')+';color:'+text;
            window.owner=owner;window.calls=[];window.saves=[];window.fail=false;window.deferred=null;window.present=true;
            window.charging={ok:true,supported:true,available:true,capacity:76,status:'Charging',online:true,start:70,stop:80,enabled:true,power_on:false,full_once:false};
            window.sample=range=>({range,found:true,first:100,now:1793712600,t0:1793705400,t1:1793712600,step:60,
                pct:Array.from({length:120},(_,i)=>i>45&&i<51?null:85-Math.floor(i/10)),
                mw:Array.from({length:120},(_,i)=>i>45&&i<51?null:i<30?null:2500),
                st:Array.from({length:120},(_,i)=>i>45&&i<51?null:i<30?'C':'D'),
                current:{pct:76,mv:3940,ma:-650,mw:-2561,temp:300,online:false,st:'D'},
                stats:{on_battery_s:4200},estimate_s:18000,present});
            const rpc={declare:o=>(...a)=>{
                calls.push([o.object,o.method,a]);
                if(o.method==='history'){
                    if(o.object!==owner)return Promise.reject(new Error('wrong history owner '+o.object));
                    if(fail)return Promise.reject(new Error('raw backend exception'));
                    if(deferred)return new Promise(resolve=>{window.release=()=>resolve(sample(a[0]));});
                    return Promise.resolve(sample(a[0]));
                }
                if((o.object==='mu300-charge'||o.object==='e5-charge')){
                    if(o.method==='configure'){saves.push(a);Object.assign(charging,{enabled:a[0]==='1',start:+a[1],stop:+a[2],power_on:a[3]==='1'});}
                    if(o.method==='pause')charging.paused=true;
                    if(o.method==='resume')charging.paused=false;
                    if(o.method==='full_once')charging.full_once=true;
                    return Promise.resolve({...charging});
                }
                return Promise.resolve({});
            }};
            const baseclass={extend:x=>x};const M=new Function('baseclass','rpc','L',sources.common)(baseclass,rpc,L);
            const Charge=new Function('baseclass','rpc','M',sources.charge)(baseclass,rpc,M);
            window.polls=[];window.removed=[];const poll={add:(fn)=>polls.push(fn),remove:fn=>removed.push(fn)};
            const BatteryView=new Function('baseclass','view','rpc','poll','M','Charge',sources.view)(baseclass,{extend:x=>x},rpc,poll,M,Charge);
            window.app=new Function('BatteryView',entry)(BatteryView);
            document.querySelector('main').appendChild(app.render());
        }''',dict(sources=sources,entry=entries[entry],owner=owner,theme=theme,dark=dark,lang=lang))
        page.wait_for_function("document.querySelector('.mud-battery-status').getAttribute('aria-busy')==='false'")
        assert page.locator('.mud-battery-grid>.mud-card').count()==4
        assert page.locator('.mud-battery h2').inner_text()=={'zh-cn':'电池与电量','en':'Battery & power','tr':'Pil ve güç'}[lang]
        assert page.evaluate('app.cards.state.sub.textContent') == '-2.56 W · -650 mA · 3.94 V'
        # Paused charging can still have either measured direction; never
        # turn a discharge magnitude into apparent battery input power.
        for mw, ma, expected in ((100,24,'+0.10 W · +24 mA'),(-100,-24,'-0.10 W · -24 mA'),(0,0,'0.00 W · 0 mA'),(None,None,'— W · — mA')):
            page.evaluate('([mw,ma])=>{const s=sample("full");Object.assign(s.current,{mw,ma,online:true,st:"P"});app.paint(s);}',[mw,ma])
            assert page.evaluate('app.cards.state.sub.textContent').startswith(expected)
        page.evaluate('app.paint(sample("full"))')
        assert page.locator('.mud-charge-card').evaluate('e=>e===e.parentNode.lastElementChild')
        assert page.locator('.charge-line').count()>=2, 'missing-data gap must split the line'
        assert page.locator('.mud-battery-meter>span').evaluate('e=>e.style.width')=='76%'
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(entry,theme,dark,lang,width)
        assert page.locator('.mud-battery-chart svg text').first.evaluate('e=>parseFloat(getComputedStyle(e).fontSize)')>=10
        for key in ('charge','24h','7d','full'):
            page.locator('[data-range="'+key+'"]').click()
            page.wait_for_function('app._pending===null')
            assert page.evaluate('calls.filter(x=>x[0]===owner).at(-1)[2][0]')==key
        page.locator('.mud-battery-chart svg').focus();page.keyboard.press('ArrowRight')
        assert '%' in page.locator('.mud-battery-tip').inner_text()
        page.locator('#mud-charge-stop').fill('90');page.locator('#mud-charge-start').fill('60');page.locator('[data-charge="save"]').click()
        page.wait_for_function('saves.length===1');assert page.evaluate('saves[0]')==['1','60','90','0']
        if (entry,theme,dark,lang,width)==(ENTRIES[0][0],'aurora',False,'zh-cn',1280):
            out=TOP/'out/battery-preview';out.mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(out/'desktop.png'),full_page=True)
        if (entry,theme,dark,lang,width)==(ENTRIES[0][0],'aurora',True,'zh-cn',360):
            page.screenshot(path=str(TOP/'out/battery-preview/mobile.png'),full_page=True)
        # Failed refresh is semantic; range switches never paint an older response.
        page.evaluate('fail=true;app.refresh()');page.wait_for_function('app._pending===null')
        assert 'raw backend' not in page.locator('.mud-battery-status').inner_text()
        page.evaluate('()=>{fail=false;deferred=true;app.refresh();}')
        page.locator('[data-range="7d"]').click()
        page.evaluate('deferred=null;release()');page.wait_for_function('app._pending===null')
        assert page.evaluate('calls.filter(x=>x[0]===owner).at(-1)[2][0]')=='7d'
        page.evaluate('present=false;app.refresh()');page.wait_for_function('app._pending===null')
        assert page.locator('.mud-battery-chart svg').count()==0
        assert page.evaluate('calls.filter(x=>x[1]==="history").every(x=>x[0]===owner)'),(entry,owner)
        page.evaluate('app.unload()');assert page.evaluate('removed.length===1')
        assert not errors,errors
        page.close()
    browser.close()
print('PASS: 48 actual battery page layouts (both history owners), chart gaps/ranges, signed power, lifecycle, RPC races and charging controls')
