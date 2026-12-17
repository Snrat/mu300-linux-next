"""Optional browser regression: real shared dialogs/CSS, isolated mock RPC."""
import importlib.util
import os
import unittest
from helpers import TOP

@unittest.skipUnless(os.environ.get('MU300_BROWSER_TESTS')=='1' and importlib.util.find_spec('playwright'), 'opt-in Playwright test')
class ApnUI(unittest.TestCase):
    def test_responsive_crud_and_confirmation(self):
        from playwright.sync_api import sync_playwright
        src=TOP/'openwrt/luci-app-mu300/htdocs/luci-static/resources'
        common=(src/'mu300/common.js').read_text(encoding='utf-8')
        apn=(src/'view/mu300/apn.js').read_text(encoding='utf-8')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel=os.environ.get('MU300_BROWSER_CHANNEL') or None,headless=True)
            page=browser.new_page(viewport={'width':390,'height':844})
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.route('**/*',lambda r:r.abort())
            for lang in ('zh','en','tr'):
                page.set_content('<html><head></head><body style="margin:16px"></body></html>')
                page.evaluate('''async({common,apn,lang})=>{
                    window.L={env:{lang},bind:(fn,ctx)=>fn.bind(ctx)};
                    window._=s=>s; window.N_=(a,b,n)=>n===1?a:b;
                    window.calls=[];
                    window.state={ok:1,data_sim:1,current:{apn:'',pdptype:'IPV4V6'},profiles:[{id:'automatic',name:'SIM default',apn:'',pdptype:'IPV4V6',current:true}]};
                    window.simState={slots:2,actual_sim:1,saved_sim:1,physical:{model:'f50pro',supported:true,logical_cards:[0,4]}};
                    const rpc={declare:spec=>async(...args)=>{
                        if(spec.method==='apn_get')return JSON.parse(JSON.stringify(state));
                        if(spec.method==='sim_get'){
                            if(window.failSimInfo)throw new Error('fixture metadata unavailable');
                            return JSON.parse(JSON.stringify(simState));
                        }
                        if(spec.method!=='apn_set')return {};
                        if(window.failNext){window.failNext=false;return {ok:0,error:'apn_storage'};}
                        calls.push(args);let [action,payload]=args,p=JSON.parse(payload);
                        if(action==='save'){p.id=p.id||'p'+state.profiles.length;state.profiles=state.profiles.filter(x=>x.id!==p.id);state.profiles.push(p);}
                        if(action==='delete')state.profiles=state.profiles.filter(x=>x.id!==p.id);
                        if(action==='apply'){let q=state.profiles.find(x=>x.id===p.id);state.current={apn:q.apn,pdptype:q.pdptype};state.profiles.forEach(x=>x.current=x.id===p.id);}
                        return {ok:1};
                    }};
                    const M=new Function('rpc','baseclass',common)(rpc,{extend:x=>x});
                    const view=new Function('view','rpc','M',apn)({extend:x=>x},rpc,M);
                    window.M=M;window.apnView=view;document.body.append(view.render(await view.load()));
                }''',{'common':common,'apn':apn,'lang':lang})
                external={'zh':'外置 SIM','en':'External SIM','tr':'Harici SIM'}[lang]
                internal={'zh':'内置 SIM','en':'Built-in SIM','tr':'Dahili SIM'}[lang]
                self.assertTrue(page.locator('.apn-current').inner_text().endswith(external+' 1'))
                page.evaluate('async()=>{state.data_sim=0;simState.physical.logical_cards=[3,4];await apnView.refresh();}')
                self.assertTrue(page.locator('.apn-current').inner_text().endswith(external+' 2'))
                page.evaluate('async()=>{state.data_sim=1;simState.physical.logical_cards=[3,1];await apnView.refresh();}')
                self.assertTrue(page.locator('.apn-current').inner_text().endswith(internal+' 2'))
                page.evaluate('async()=>{M.selectViewedSlot("0");simState.physical.logical_cards=[0,4];await apnView.refresh();}')
                self.assertTrue(page.locator('.apn-current').inner_text().endswith(external+' 1'))
                page.evaluate('async()=>{simState.physical.logical_cards=[0,99];await apnView.refresh();}')
                self.assertNotIn('SIM 2',page.locator('.apn-current').inner_text())
                page.evaluate('async()=>{delete simState.physical;await apnView.refresh();}')
                self.assertTrue(page.locator('.apn-current').inner_text().endswith('SIM 2'))
                page.evaluate('async()=>{simState.physical={model:"f50pro",supported:true,logical_cards:[0,4]};await apnView.refresh();}')
                page.evaluate('async()=>{failSimInfo=true;await apnView.refresh();}')
                self.assertNotIn('SIM 2',page.locator('.apn-current').inner_text())
                self.assertFalse(page.locator('.apn-head button').nth(1).is_disabled())
                page.evaluate('async()=>{failSimInfo=false;await apnView.refresh();}')
                self.assertEqual(page.evaluate('calls.length'),0,'Reading card names must not change APN or SIM')
                page.locator('.apn-head button').nth(1).click()
                page.locator('.mud-apn-editor input').nth(0).fill('Carrier <Test>')
                page.locator('.mud-apn-editor input').nth(1).fill('internet.example')
                page.locator('.mud-apn-editor select').nth(1).select_option('chap')
                page.locator('.mud-apn-editor input').nth(2).fill('fixture-account')
                self.assertEqual(page.locator('.mud-apn-editor input').nth(2).get_attribute('type'),'text')
                self.assertTrue(page.locator('.mud-apn-editor input').nth(2).evaluate('(e)=>parseFloat(getComputedStyle(e).paddingLeft)>=10 && parseFloat(getComputedStyle(e).borderTopWidth)>=1'))
                self.assertTrue(page.locator('.mud-dlg').evaluate('(e)=>e.getBoundingClientRect().top>=0 && e.getBoundingClientRect().bottom<=innerHeight'))
                page.locator('.mud-apn-editor input[type=password]').fill('fixture-secret')
                if lang!='zh':
                    self.assertNotIn('鉴权方式',page.locator('.mud-apn-editor').inner_text())
                    self.assertNotIn('初始附着',page.locator('.mud-apn-editor').inner_text())
                page.locator('.mud-dlg [data-r="1"]').click()
                page.wait_for_function('state.profiles.length===2 && !apnView.busy')
                self.assertEqual(page.evaluate('calls.length'),1)
                self.assertEqual(page.evaluate('JSON.parse(calls[0][1]).auth'),'chap')
                self.assertEqual(page.evaluate('JSON.parse(calls[0][1]).username'),'fixture-account')
                self.assertEqual(page.locator('.apn-item strong').nth(1).inner_text(),'Carrier <Test>')
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                page.locator('.apn-item').nth(1).locator('button').nth(0).click()
                page.locator('.mud-dlg [data-r="0"]').click()
                self.assertEqual(page.evaluate('calls.length'),1)
                page.locator('.apn-item').nth(1).locator('button').nth(0).click()
                page.locator('.mud-dlg [data-r="1"]').click()
                page.wait_for_function('calls.length===2 && !apnView.busy')
                self.assertTrue(page.evaluate('JSON.parse(calls[1][1]).remember'))
                self.assertTrue(page.locator('.apn-item').nth(1).locator('button').nth(2).is_disabled())
                page.locator('.apn-item').nth(0).locator('button').nth(2).click()
                page.locator('.mud-dlg [data-r="1"]').click()
                page.wait_for_function('state.profiles.length===1 && !apnView.busy')
                self.assertEqual(page.locator('.mud-dlg-wrap').count(),0)
                self.assertFalse(page.locator('.apn-actions button').nth(0).is_disabled())
                page.evaluate('window.failNext=true')
                page.locator('.apn-actions button').nth(1).click()
                page.locator('.mud-apn-editor input').nth(0).fill('Failed edit')
                page.locator('.mud-dlg [data-r="1"]').click()
                page.wait_for_function('!window.failNext && !apnView.busy')
                self.assertEqual(page.locator('.apn-item strong').inner_text(),'Carrier <Test>')
                self.assertFalse(page.locator('.apn-actions button').nth(1).is_disabled())
            self.assertEqual(errors,[])
            browser.close()

    def test_remembered_sim_can_choose_global_apply(self):
        # kanoqwq/mu300-linux b7711366: once a SIM had a remembered APN the box stayed checked and disabled, so
        # Switch always sent remember:true. The box stays editable on a row of its own under the message.
        from playwright.sync_api import sync_playwright
        src=TOP/'openwrt/luci-app-mu300/htdocs/luci-static/resources'
        common=(src/'mu300/common.js').read_text(encoding='utf-8')
        apn=(src/'view/mu300/apn.js').read_text(encoding='utf-8')
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel=os.environ.get('MU300_BROWSER_CHANNEL') or None,headless=True)
            page=browser.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            page.route('**/*',lambda r:r.abort())
            for width in (390,1100):
                page.set_viewport_size({'width':width,'height':760})
                for remembered in (False,True):
                    with self.subTest(width=width,remembered=remembered):
                        page.set_content('<html><body></body></html>')
                        page.evaluate('''async({common,apn,remembered})=>{
                            window.L={env:{lang:'zh'},bind:(fn,ctx)=>fn.bind(ctx)};window._=s=>s;window.N_=(a,b,n)=>n===1?a:b;
                            window.calls=[];
                            const state={ok:1,remembered,mode:remembered?'manual':'global',identity_ready:true,data_sim:0,
                                current:{apn:'old',pdptype:'IPV4V6'},profiles:[{id:'carrier',name:'Carrier',apn:'internet',pdptype:'IPV4V6',current:false}]};
                            const rpc={declare:spec=>async(...args)=>{
                                if(spec.method==='apn_get')return JSON.parse(JSON.stringify(state));
                                if(spec.method==='sim_get')return {slots:2,actual_sim:0};
                                if(spec.method==='apn_set'){calls.push(args);return {ok:1};}
                                return {};
                            }};
                            const M=new Function('rpc','baseclass',common)(rpc,{extend:x=>x});
                            const view=new Function('view','rpc','M',apn)({extend:x=>x},rpc,M);
                            window.apnView=view;document.body.append(view.render(await view.load()));
                        }''',{'common':common,'apn':apn,'remembered':remembered})
                        page.locator('.apn-item button').first.click()
                        box=page.locator('.mud-dlg input[type=checkbox]')
                        self.assertTrue(box.is_enabled());self.assertTrue(box.is_checked())
                        self.assertTrue(box.evaluate('''e=>{let label=e.closest('label'),r=document.createRange();
                            r.selectNodeContents(label.parentNode.firstChild);let rs=[...r.getClientRects()];
                            return rs.length>0 && label.getBoundingClientRect().top>=rs.at(-1).bottom+8}'''),'option on its own row')
                        box.uncheck();self.assertFalse(box.is_checked());box.check();box.uncheck()
                        page.locator('.mud-dlg [data-r="0"]').click()
                        self.assertEqual(page.evaluate('calls.length'),0,'Cancel sends nothing')
                        page.locator('.apn-item button').first.click();box.uncheck()
                        page.locator('.mud-dlg [data-r="1"]').click()
                        page.wait_for_function('calls.length===1 && !apnView.busy')
                        self.assertEqual(page.evaluate('calls[0][0]'),'apply')
                        self.assertIs(page.evaluate('JSON.parse(calls[0][1]).remember'),False)
            self.assertEqual(errors,[])
            browser.close()
