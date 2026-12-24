"""Render the real Wi-Fi sleep and standby card on mobile and desktop, and work its switches."""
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
MOUNT = '''({sources,lang,dark,fail})=>{
    window.unisocTrafficPreload=true;
    window.L={env:{lang},resolveDefault:(p,d)=>Promise.resolve(p).catch(()=>d)};
    document.documentElement.lang=lang;
    document.documentElement.style.cssText=dark
        ? '--surface:#20232b;--text:#eee;--text-muted:#aaa;--hairline:#454956;color:#eee;background:#11141a'
        : '--surface:#fff;--text:#222;--text-muted:#666;--hairline:#ddd;color:#222;background:#f3f4f6';
    document.body.style.cssText='font-family:sans-serif;margin:16px';
    window.saved=[];window.fail=fail;
    window.now={ok:true,supported:true,minutes:10,sleeping:false,state:'clients',clients:1,remaining:null,
        poweroff:120,low:true,off_in:null,off_reason:null,kept:null,last:null,error:null};
    const rpc={declare:info=>(...args)=>{
        if(window.fail==='rejected')return Promise.reject(Error('no daemon'));
        if(window.fail)return Promise.resolve({});   // what LuCI's rpc.js makes of a ubus error
        if(info.method==='wifi_sleep_set'){saved.push(args);Object.assign(now,{minutes:+args[0],poweroff:+args[1],low:args[2]==='1'});}
        return Promise.resolve({...now});
    }};
    const baseclass={extend:x=>x};
    const M=new Function('baseclass','rpc','L',sources.common)(baseclass,rpc,L);
    M.toast=()=>{};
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
            mount = lambda fail='': page.evaluate(MOUNT, dict(sources=sources, lang=lang, dark=dark, fail=fail))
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
            assert not errors, errors
            page.close()
    browser.close()
print('PASS standby card: defaults, both switches, times, Wi-Fi sleep off, reasons, failed read; three languages, light and dark')
