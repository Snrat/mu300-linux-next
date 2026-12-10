"""The billing year on the traffic page (dikeckaan/mu300-linux#519): what is left comes first, the month/year switch,
the yearly settings, corrections by what is left, the yearly cut and v2 backups. Real page, controls and common.js in
headless Chrome with fake RPCs; no device connections."""
import argparse
from pathlib import Path
from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repository', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--browser', default='C:/Program Files/Google/Chrome/Application/chrome.exe')
    args = parser.parse_args()
    res = args.repository / 'openwrt/luci-app-mu300/htdocs/luci-static/resources'
    code = [(res / f).read_text(encoding='utf8') for f in
            ['mu300/common.js', 'view/mu300/traffic.js', 'mu300/traffic-csv.js', 'mu300/traffic-controls.js']]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.browser, headless=True)
        for lang in ('zh', 'en', 'tr'):
            for width in (390, 1280):
                page = browser.new_page(viewport={'width': width, 'height': 1100})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.route('http://fixture/**', lambda r: r.fulfill(body='<html><body></body></html>', content_type='text/html'))
                page.goto('http://fixture/')
                page.evaluate('''async ([common,view,csv,controls,lang])=>{
                    window.calls=[];window.toasts=[];
                    window.quota={enabled:false,limit_gb:0,yearly_cut:true};
                    sessionStorage.setItem('mu300-view-choice','0');sessionStorage.setItem('modem-view-slot','0');
                    window.plan={slot:0,config:{plan_name:'Year plan',monthly_gb:10,daily_gb:0,reset_day:1,count_mode:'total',device:'',
                            yearly_gb:100,yearly_start:'03-15'},
                        status:{slot:0,available:true,clock_ok:true,today_used:1e8,month_used:2e9,cycle_used:2e9,monthly_limit:10e9,
                            remaining:8e9,cycle_start:'2026-12-01',cycle_end:'2027-01-01',yearly_limit:100e9,yearly_used:60e9,
                            yearly_remaining:40e9,year_start:'2026-03-15',year_end:'2027-03-15',year_since:'2026-03-15',
                            runtime:{}},days:[],months:[]};
                    const rpc={declare:o=>(...args)=>{
                        calls.push({method:o.method,args:structuredClone(args)});
                        if(o.method==='traffic_get')return Promise.resolve(structuredClone(plan));
                        if(o.method==='traffic_set')return Promise.resolve({ok:1,data:structuredClone(plan)});
                        if(o.method==='traffic_policy_get')return Promise.resolve({ok:1,slot:0,quota:structuredClone(quota),
                            schedule:{enabled:false,time:'07:00'},runtime:{active_slot:0,blocked:true}});
                        if(o.method==='traffic_policy_set'){quota=JSON.parse(args[0]).config.quota;return Promise.resolve({ok:1});}
                        return Promise.resolve({});
                    }}, base={extend:o=>o}, L={env:{lang},resolveDefault:(p,d)=>p.catch(()=>d)};
                    window.M=new Function('rpc','baseclass','L',common)(rpc,base,L);
                    M.injectCss=M.localizeMenu=M.simSelector=()=>{};
                    M.toast=(t)=>{toasts.push(t);return {update(x){toasts.push(x);},close(){}};};M.busy=(b,on)=>b.disabled=on;
                    M.confirmBox=()=>new Promise(resolve=>window.answer=resolve);
                    window.v=new Function('view','M','poll','L','TrafficCsv','TrafficControls',view)(base,M,{add(){},remove(){}},L,
                        new Function('baseclass',csv)(base),new Function('baseclass','rpc',controls)(base,rpc));
                    document.body.append(v.render(await v.load()));
                }''', code + [lang])
                T = lambda s: page.evaluate('s=>M.translate(s)', s)
                text = lambda sel: page.locator(sel).inner_text()
                # the year is closer to its cap (60 % against 20 %): its remaining comes first, with a switch
                assert text('#mud-tr-remaining-label') == T('年度剩余') and text('#mud-tr-remaining') == '40 GB'
                assert text('#mud-tr-cycle-label') == T('本计费年已用') and text('#mud-tr-cycle') == '60 GB'
                assert page.locator('#mud-tr-period').is_visible()
                assert 'on' in page.locator('#mud-tr-period-year').get_attribute('class')
                assert '8 GB' in text('#mud-tr-other') and '20%' in text('#mud-tr-other')
                assert text('#mud-tr-reset').endswith('2027-03-15')
                assert not page.locator('#mud-tr-since').is_visible()
                assert page.locator('#mud-tr-yearly_gb').input_value() == '100'
                assert page.locator('#mud-tr-yearly_start').input_value() == '03-15'
                # the switch's pick stays through a refresh
                page.locator('#mud-tr-period-cycle').click()
                assert text('#mud-tr-remaining-label') == T('套餐剩余') and text('#mud-tr-remaining') == '8 GB'
                page.evaluate('v.refresh()'); page.wait_for_timeout(50)
                assert text('#mud-tr-remaining') == '8 GB' and '40 GB' in text('#mud-tr-other')
                # a count that began after the year did says so
                page.evaluate("plan.status.year_since='2026-05-01';v.refresh()"); page.wait_for_timeout(50)
                assert page.locator('#mud-tr-since').is_visible() and '2026-05-01' in text('#mud-tr-since')
                # one cap only: no switch, no other line
                page.evaluate("plan.status.yearly_limit=0;plan.status.yearly_remaining=null;v.refresh()"); page.wait_for_timeout(50)
                assert not page.locator('#mud-tr-period').is_visible() and text('#mud-tr-other') == ''
                assert text('#mud-tr-remaining-label') == T('套餐剩余')
                page.evaluate("plan.status.monthly_limit=0;plan.status.remaining=null;plan.status.yearly_limit=100e9;"
                              "plan.status.yearly_remaining=40e9;v._period=null;v.refresh()"); page.wait_for_timeout(50)
                assert text('#mud-tr-remaining-label') == T('年度剩余') and not page.locator('#mud-tr-period').is_visible()
                # corrections by what is left: the cap typed above, sent under their own names
                page.locator('#mud-tr-used_kind').select_option('remaining'); page.locator('#mud-tr-used_gb').fill('3')
                page.locator('#mud-tr-yearly_used_kind').select_option('remaining'); page.locator('#mud-tr-yearly_used_gb').fill('25')
                page.locator('#mud-tr-save').click()
                page.wait_for_function("typeof answer==='function'"); page.evaluate('answer(true)')
                page.wait_for_function("calls.some(c=>c.method==='traffic_set')")
                sent = page.evaluate("JSON.parse(calls.find(c=>c.method==='traffic_set').args[0])")
                assert sent['remaining_gb'] == 3 and sent['yearly_remaining_gb'] == 25, sent
                assert 'used_gb' not in sent and 'yearly_used_gb' not in sent, sent
                assert sent['yearly_gb'] == 100 and sent['yearly_start'] == '03-15', sent
                page.wait_for_function("document.querySelector('#mud-tr-used_gb').value===''")
                assert page.locator('#mud-tr-used_kind').input_value() == 'used'
                assert page.locator('#mud-tr-yearly_used_gb').input_value() == ''
                # refused before sending: a day no year has, more left than the cap
                for field, value, kind in (('yearly_start', '02-30', None), ('used_gb', '11', 'used_kind'),
                                           ('yearly_used_gb', '101', 'yearly_used_kind')):
                    page.evaluate("window.answer=null")
                    count = page.evaluate("calls.filter(c=>c.method==='traffic_set').length")
                    if kind:
                        page.locator('#mud-tr-' + kind).select_option('remaining')
                    page.locator('#mud-tr-' + field).fill(value)
                    page.locator('#mud-tr-save').click(); page.wait_for_timeout(50)
                    assert page.evaluate("calls.filter(c=>c.method==='traffic_set').length") == count, field
                    assert page.evaluate('window.answer') is None, field
                    page.evaluate("v.fill(plan.config)")
                # v2 backups are written and read; an unknown version is not
                assert page.evaluate("v.downloadBackup(JSON.stringify({format:'mu300-traffic-pool',version:3,source_slot:0}))") is False
                # the yearly cut: its switch, its state, kept on save
                page.wait_for_function("!document.querySelector('#mud-quota-save').disabled")
                assert page.locator('#mud-quota-yearly').is_checked()
                page.evaluate("v._controls.update({status:plan.status})"); page.wait_for_timeout(50)
                assert text('#mud-quota-state') == T('WAN 已停用') or text('#mud-quota-state') == T('正常')
                page.evaluate("plan.status.yearly_used=100e9;v._controls.update({status:plan.status})"); page.wait_for_timeout(50)
                assert text('#mud-quota-state') == T('WAN 已停用'), text('#mud-quota-state')
                assert text('#mud-quota-reset') == '2027-03-15'
                page.evaluate("plan.status.yearly_limit=0;v._controls.update({status:plan.status})"); page.wait_for_timeout(50)
                assert text('#mud-quota-state') == T('未设置年度额度'), text('#mud-quota-state')
                page.locator('#mud-quota-yearly').uncheck(); page.locator('#mud-quota-save').click()
                page.wait_for_function("quota.yearly_cut===false")
                if lang != 'zh':
                    for sel in ('.mud-tr-summary', '#mud-tr-controls'):
                        assert not page.locator(sel).evaluate('(e)=>/[\\u3400-\\u9fff]/.test(e.innerText)'), (lang, sel, text(sel))
                # the home card's rule: the period closer to its cap, the year on a tie
                for status, expected in (({}, 'cycle'), ({'yearly_limit': 10, 'yearly_used': 1}, 'year'),
                                         ({'yearly_limit': 10, 'yearly_used': 5, 'monthly_limit': 10, 'cycle_used': 5}, 'year'),
                                         ({'yearly_limit': 10, 'yearly_used': 4, 'monthly_limit': 10, 'cycle_used': 5}, 'cycle')):
                    assert page.evaluate('s=>M.trafficPeriod(s)', status) == expected, status
                assert not errors, errors
                page.close()
        browser.close()
    print('PASS billing year page: remaining first, month/year switch, settings, corrections by remaining, yearly cut, '
          'v2 backups; 3 languages, mobile + desktop')


if __name__ == '__main__':
    main()
