"""Render the real Wi-Fi sleep and standby card on mobile and desktop, and work its switches and the Pro models' test."""
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / 'openwrt/luci-app-mu300/htdocs/luci-static/resources'
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else None
sources = {name: (JS / path).read_text(encoding='utf-8') for name, path in {
    'common': 'mu300/common.js', 'sleep': 'mu300/wifi-sleep.js', 'device': 'view/mu300/device.js'}.items()}
# the page's own style sheet, without the rest of the page
sources['style'] = sources['device'].split('<style>', 1)[1].split('</style>', 1)[0]
MOUNT = '''({sources,lang,dark,fail,trial})=>{
    window.unisocTrafficPreload=true;
    window.L={env:{lang},resolveDefault:(p,d)=>Promise.resolve(p).catch(()=>d)};
    document.documentElement.lang=lang;
    document.documentElement.style.cssText=dark
        ? '--surface:#20232b;--text:#eee;--text-muted:#aaa;--hairline:#454956;color:#eee;background:#11141a'
        : '--surface:#fff;--text:#222;--text-muted:#666;--hairline:#ddd;color:#222;background:#f3f4f6';
    document.body.style.cssText='font-family:sans-serif;margin:16px';
    window.saved=[];window.called=[];window.fail=fail;
    window.full={ok:true,supported:true,minutes:10,sleeping:false,state:'clients',clients:1,remaining:null,
        poweroff:120,low:true,off_in:null,off_reason:null,kept:null,last:null,error:null};
    window.now=trial?{ok:true,supported:false,...trial}:{...full};
    const rpc={declare:info=>(...args)=>{
        if(window.fail==='rejected')return Promise.reject(Error('no daemon'));
        if(window.fail==='silent')return Promise.resolve({ok:false,supported:true,error:'service_unavailable',test:true});
        if(window.fail)return Promise.resolve({});   // what LuCI's rpc.js makes of a ubus error
        called.push([info.method,...args]);
        if(info.method==='wifi_sleep_report')return Promise.resolve({ok:true,text:'the report'});
        if(info.method==='wifi_sleep_clear'){now.records=false;return Promise.resolve({ok:true});}
        if(info.method==='wifi_sleep_test'){
            if(args[0]==='1')Object.assign(now,{...full,test:true,state:'key'});
            else{for(const k in now)delete now[k];Object.assign(now,{ok:true,supported:false,test:false,records:true});}
        }
        if(window.ended)return Promise.resolve({ok:false,supported:false,test:false,records:true});
        if(info.method==='wifi_sleep_set'){saved.push(args);Object.assign(now,{minutes:+args[0],poweroff:+args[1],low:args[2]==='1'});}
        return Promise.resolve({...now});
    }};
    const baseclass={extend:x=>x};
    const M=new Function('baseclass','rpc','L',sources.common)(baseclass,rpc,L);
    window.toasts=window.toasts||[];window.ended=false;M.toast=(text,o)=>{toasts.push(o.type);};
    const Sleep=new Function('baseclass','rpc','M','L',sources.sleep)(baseclass,rpc,M,L);
    const main=document.querySelector('main');main.className='mud';main.innerHTML='';
    M.injectCss();
    const style=document.createElement('style');style.textContent=sources.style;main.append(style);
    window.sleepCard=Sleep.mount(main);
}'''
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe')
    for lang in ('zh-cn', 'en', 'tr'):
        for dark in (False, True):
            page = browser.new_page(viewport={'width': 375 if dark else 1100, 'height': 900})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.set_content('<main></main>')
            mount = lambda fail='', trial=None: page.evaluate(MOUNT, dict(sources=sources, lang=lang, dark=dark, fail=fail, trial=trial))
            text = lambda: page.locator('.mud-wifi-sleep').inner_text()
            mount()
            sleep, time = page.locator('#mud-wifi-sleep-time'), page.locator('#mud-standby-off-time')
            off, low = page.locator('.mud-wifi-sleep input').nth(0), page.locator('.mud-wifi-sleep input').nth(1)
            save = page.locator('.mud-wifi-sleep button').nth(0)
            page.wait_for_function("!document.querySelector('.mud-wifi-sleep button').disabled")
            # the defaults: two hours, early below 15 %
            assert (sleep.input_value(), time.input_value(), off.is_checked(), low.is_checked()) == ('10', '120', True, True)
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), (lang, dark)
            if lang != 'zh-cn':
                assert not page.evaluate(r'''/[\u4e00-\u9fff]/.test(document.querySelector('.mud-wifi-sleep').innerText)'''), (lang, text())
            if OUT:
                page.screenshot(path=str(OUT / f'standby-{lang}-{"dark" if dark else "light"}.png'), full_page=True)
            # a chosen time and both switches are sent together
            time.select_option('30'); low.uncheck(); save.click()
            page.wait_for_function('saved.length===1')
            assert page.evaluate('saved[0]') == ['10', '30', '0']
            # the switch turned off is 0 minutes, and its time cannot be chosen
            page.wait_for_function("!document.querySelector('.mud-wifi-sleep button').disabled")
            off.uncheck()
            assert time.is_disabled() and low.is_enabled()
            save.click()
            page.wait_for_function('saved.length===2')
            assert page.evaluate('saved[1]') == ['10', '0', '0']
            # without Wi-Fi sleep there is no standby: neither switch does anything, and the card says why
            page.wait_for_function("!document.querySelector('.mud-wifi-sleep button').disabled")
            before = text(); sleep.select_option('0')
            assert off.is_disabled() and low.is_disabled() and time.is_disabled() and len(text()) > len(before)
            # what keeps the device on, and the last time it went off by itself
            page.evaluate("Object.assign(now,{minutes:10,poweroff:240,low:true,kept:'forward',last:{time:1766000000,reason:'low_battery',capacity:14}})")
            page.locator('.mud-wifi-sleep button').nth(1).click()
            page.wait_for_function("document.querySelector('.mud-wifi-sleep').innerText.includes('14%')")
            assert time.input_value() == '240' and off.is_checked()
            if OUT:
                page.screenshot(path=str(OUT / f'standby-{lang}-{"dark" if dark else "light"}-kept.png'), full_page=True)
            if lang != 'zh-cn':
                assert not page.evaluate(r'''/[\u4e00-\u9fff]/.test(document.querySelector('.mud-wifi-sleep').innerText)'''), (lang, text())
            # settings that could not be read are never written back as "off"
            for fail in ('rejected', 'empty'):
                page.evaluate('sleepCard.dispose()'); mount(fail)
                page.wait_for_function("!document.querySelector('.mud-wifi-sleep').hidden && !document.querySelectorAll('.mud-wifi-sleep button')[1].disabled")
                assert save.is_disabled() and off.is_disabled(), fail
            # models without it show no card, and the test's part is not there where it is no test
            page.evaluate('sleepCard.dispose()'); mount(trial={})
            page.wait_for_function('called.length===1'); assert not page.locator('.mud-wifi-sleep').is_visible()
            page.evaluate('sleepCard.dispose()'); mount()
            page.wait_for_function("!document.querySelector('.mud-wifi-sleep button').disabled")
            card = page.locator('.mud-wifi-sleep'); buttons = lambda: [b.inner_text() for b in card.locator('button').all() if b.is_visible()]
            assert len(buttons()) == 2, buttons()
            # a Pro model: the offer and nothing else, then the settings with the report, then the offer with the record
            page.evaluate('sleepCard.dispose()'); mount(trial=dict(test=False, records=False))
            page.wait_for_function("[...document.querySelectorAll('.mud-wifi-sleep button')].some(b=>b.offsetParent&&!b.disabled)")
            assert len(buttons()) == 1 and not sleep.is_visible() and not off.is_visible() and not save.is_visible(), buttons()
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), (lang, dark)
            shot = lambda name: OUT and page.screenshot(path=str(OUT / f'trial-{lang}-{"dark" if dark else "light"}-{name}.png'), full_page=True)
            chinese = lambda: lang != 'zh-cn' and page.evaluate(r'''/[\u4e00-\u9fff]/.test(document.querySelector('.mud-wifi-sleep').innerText)''')
            shot('offer'); assert not chinese(), text()
            card.locator('button', has_text=buttons()[0]).click()
            page.wait_for_function("called.some(c=>c[0]==='wifi_sleep_test'&&c[1]==='1')")
            page.wait_for_function("document.querySelector('#mud-wifi-sleep-time').offsetParent&&!document.querySelector('#mud-wifi-sleep-time').disabled")
            assert len(buttons()) == 5 and page.evaluate('document.documentElement.scrollWidth<=innerWidth'), buttons()
            shot('on'); assert not chinese(), text()
            fetch, wipe, stop = buttons()[2:]
            with page.expect_download() as download:
                card.locator('button', has_text=fetch).click()
            assert Path(download.value.path()).read_text() == 'the report' and download.value.suggested_filename.startswith('mu300-standby-')
            idle = "[...document.querySelectorAll('.mud-wifi-sleep button')].filter(b=>b.offsetParent).every(b=>!b.disabled)"
            page.wait_for_function(idle)
            # what was chosen before the download is still there, and is what gets saved
            time.select_option('30'); low.uncheck(); reads = page.evaluate("called.filter(c=>c[0]==='wifi_sleep_get').length")
            for name in (fetch, wipe):
                card.locator('button', has_text=name).click(); page.wait_for_function(idle)
            assert (time.input_value(), low.is_checked()) == ('30', False)
            assert page.evaluate("called.filter(c=>c[0]==='wifi_sleep_get').length") == reads
            save.click(); page.wait_for_function('saved.length===1'); assert page.evaluate('saved[0]') == ['10', '30', '0']
            page.wait_for_function(idle)
            card.locator('button', has_text=stop).click()
            page.wait_for_function("called.some(c=>c[0]==='wifi_sleep_test'&&c[1]==='0')"); page.wait_for_function(idle)
            page.wait_for_function("!document.querySelector('#mud-wifi-sleep-time').offsetParent")
            assert len(buttons()) == 3, buttons()
            card.locator('button', has_text=wipe).click()
            page.wait_for_function("called.some(c=>c[0]==='wifi_sleep_clear')"); page.wait_for_function(idle)
            page.wait_for_function("[...document.querySelectorAll('.mud-wifi-sleep button')].filter(b=>b.offsetParent).length===1")
            # the service does not answer: the settings cannot be saved, but the test can be ended and its report fetched
            page.evaluate('sleepCard.dispose()'); mount('silent')
            page.wait_for_function("document.querySelectorAll('.mud-wifi-sleep button')[1].offsetParent&&!document.querySelectorAll('.mud-wifi-sleep button')[1].disabled")
            assert save.is_disabled() and all(card.locator('button', has_text=n).is_enabled() for n in (fetch, wipe, stop)), buttons()
            # ended elsewhere: nothing was saved, and nobody is told that it was
            page.evaluate('sleepCard.dispose()'); mount(trial=dict(test=False, records=False)); page.wait_for_function(idle)
            page.evaluate("Object.assign(now,{...full,test:true})"); page.evaluate('sleepCard.dispose()')
            page.evaluate("window.toasts=[]"); mount(); page.wait_for_function("!document.querySelector('.mud-wifi-sleep button').disabled")
            page.evaluate("window.ended=true"); save.click(); page.wait_for_function('toasts.length===1')
            assert page.evaluate('toasts[0]') == 'error' and not time.is_visible()
            assert not errors, errors
            page.close()
    browser.close()
print('PASS standby card: defaults, both switches, times, Wi-Fi sleep off, reasons, failed read, the Pro models\' test and its report; three languages, light and dark')
