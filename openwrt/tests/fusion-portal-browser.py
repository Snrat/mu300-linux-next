#!/usr/bin/env python3
"""The back-office of the sign-in extension in a real browser, on the released system with real sessions behind it.

    sudo python3 openwrt/tests/fusion-portal-emulator.py ... --port 18080 look     # keeps running
    python openwrt/tests/fusion-portal-browser.py [--port 18080] [--shots DIR]     # ends it when it is done

LuCI, rpcd, the daemon and the gate are the real ones; the stations are network namespaces of the test machine. What the page
shows is compared with what the stations can do: first from the computer on the USB cable, then from a phone on the hotspot,
which is all that its administrator has. (tests/fusion_portal_browser.py checks layout and languages on a mock.)
Needs Playwright with Chromium."""
import argparse
from pathlib import Path
import re
import urllib.request

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument('--port', type=int, default=18080)
parser.add_argument('--shots', type=Path)
parser.add_argument('--keep', action='store_true', help='leave the machine running')
args = parser.parse_args()
LUCI = f'http://127.0.0.1:{args.port}/cgi-bin/luci/'
done = 0


def machine(script):
    request = urllib.request.Request(f'http://127.0.0.1:{args.port + 1}/', script.encode(), method='POST')
    with urllib.request.urlopen(request, timeout=120) as answer:
        return answer.read().decode().strip()


def check(what, got, wanted):
    global done
    if not re.search(wanted, str(got), re.S):
        raise SystemExit(f'FAIL {what}: {got!r}, wanted /{wanted}/')
    done += 1
    print('ok  ', what, flush=True)


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(locale='en-US', viewport={'width': 1200, 'height': 900})
        page.set_default_timeout(30000)
        faults = []
        page.on('pageerror', lambda e: faults.append(f'{page.url}: {e}'))
        shot = lambda name: args.shots and page.screenshot(path=args.shots / f'{name}.png', full_page=True)
        tab = lambda name: page.click(f'#fp-tab-{name}')
        panel = lambda name: page.locator(f'#fp-panel-{name}')
        control = lambda name: page.locator(f'[data-fp="{name}"]')
        dialog = page.locator('.fp-dialog')

        def accept(title):
            expect(dialog).to_contain_text(title)
            dialog.locator('button[type=submit]').click()
            expect(dialog).to_have_count(0, timeout=60000)

        def save(form):
            form.locator('button[type=submit]').click()
            # neither "unsaved" nor "applying" beside the button: the daemon has it
            expect(form.locator('.fp-save')).to_have_text('Save and apply', timeout=60000)

        # as after an installation, whatever an earlier run has left; only in English instead of Chinese, and with guests who
        # have two hours and no speed limit, so that a day more and a new limit show
        machine('''/etc/init.d/fusion-portal forget; while uci -q delete fusion_portal.@account[0]; do :; done
            for o in exempt_port title strict; do uci -q delete fusion_portal.main.$o; done; for o in time=120 down=0 up=0; do uci set fusion_portal.main.guest_$o; done; while uci -q delete fusion_portal.@trusted[0]; do :; done; uci commit fusion_portal
            [ ! -e /tmp/daemon.good ] || cat /tmp/daemon.good > /usr/libexec/fusion-portald; echo 'root
root' | passwd root
            /etc/init.d/fusion-portal start; ubus -t 20 wait_for fusion.portal; uci set luci.main.lang=en; uci commit luci''')
        page.goto(LUCI)
        page.fill('input[name=luci_password]', 'root')
        page.keyboard.press('Enter')
        expect(page.locator('input[name=luci_password]')).to_have_count(0)
        page.goto(LUCI + 'admin/network/fusion-portal')
        expect(page.locator('.fp > h2')).to_be_visible()
        entry = page.locator('a[href$="/admin/network/fusion-portal"]').first
        expect(entry).to_be_attached()
        check('the menu has the page, in the language of LuCI', entry.text_content(), 'Network sign-in')
        check('switched off, a station is online', panel('overview').inner_text() + machine('probe c1'), 'Off.*204')

        tab('accounts')
        page.get_by_role('button', name='Add account').click()
        fields = dialog.locator('input[type=text]')
        fields.nth(0).fill('anna')
        fields.nth(1).fill('secret one')
        accept('Add account')
        expect(panel('accounts')).to_contain_text('anna')
        page.get_by_role('button', name='Create several').click()
        dialog.locator('input[type=text]').nth(0).fill('3')
        dialog.locator('button[type=submit]').click()
        rows = dialog.locator('.fp-secret')
        expect(rows).to_have_count(3)
        second = dialog.locator('tr').nth(2).locator('td').all_inner_texts()
        accept('user-')
        check('three with passwords that are shown once', second[1], r'^\w{10}$')
        shot('accounts')

        tab('overview')
        control('switch').locator('..').click()
        expect(dialog).to_contain_text('usb0')
        shot('switch-on')
        accept('sign-in')
        expect(panel('overview')).to_contain_text('have to sign in first', timeout=60000)
        check('switched on: the gate is there, this computer keeps its access', machine('probe c1; probe pc'), '^302.*204')
        check('and was exempted by the dialog', machine('uci get fusion_portal.main.exempt_port'), '^usb0$')
        shot('overview')

        check('a guest and two accounts sign in', machine(f'guest c1; signin c2 anna; signin c3 {second[0]} {second[1]}'), '^303303303$')
        tab('devices')
        online = panel('devices')
        expect(online).to_contain_text('3 signed in')
        for text in ('anna', second[0], '4e:00:00:00:00:01', machine('address c1'), 'wlan0'):
            expect(online).to_contain_text(text)
        shot('devices')
        control('extend 4e:00:00:00:00:01').click()
        dialog.get_by_role('button', name='+ 1 day').click()
        accept('More time')
        check('a day more for the guest', machine("fp sessions | jf '@.sessions[@.kind=\"guest\"].left'"), '^9[23][0-9]{3}$')
        expect(online).to_contain_text('1 day 2 h')
        machine('{ x c2 curl -s -m 300 -o /dev/null http://$IN4/big?n=900000000000; } >/dev/null 2>&1 &')
        control('disconnect 4e:00:00:00:00:02').click()
        accept('Disconnect')
        check('disconnected: the running download stops', machine('sleep 1; a=$(rx c2); sleep 1; echo $(($(rx c2)-a)); unload'), r'^\d{1,4}$')
        check('and the page says why', machine('see c2'), 'administrator ended')
        expect(online).to_contain_text('2 signed in')
        control('block 4e:00:00:00:00:03').click()
        accept('Block')
        check('blocked', machine('see c3; probe c3'), 'blocked.*302')
        control('unblock 4e:00:00:00:00:03').click()
        expect(control('unblock 4e:00:00:00:00:03')).to_have_count(0)
        check('and free again', machine('guest c3; probe c3'), '^303204')

        tab('page')
        page.locator('#fp-panel-page input[type=text]').first.fill('Café <b>"Mitte"</b>')
        save(page.locator('#fp-panel-page form').first)
        check('the title is on the sign-in page, as text', machine('x c2 curl -s $G/'), '<h1[^>]*>' + re.escape('Café &lt;b&gt;&quot;Mitte&quot;&lt;/b&gt;</h1>'))
        tab('guests')
        page.locator('#fp-panel-guests input[type=text]').nth(2).fill('20')
        save(page.locator('#fp-panel-guests form').first)
        check('a limit for guests holds for who is online', machine("sleep 2; fp status | jf '@.lanes.limited'; uci show fusion_portal.main | grep guest_"), "^2.*guest_(down|up|data)='[1-9]")
        shot('guests')
        tab('settings')
        page.locator('#fp-panel-settings .fp-toggle', has_text='Strict').click()
        save(page.locator('#fp-panel-settings form').first)
        check('strict verification is on, everybody signs in again', machine("fp status | jf '@.strict'; probe c1"), '^true.*302')
        shot('settings')
        tab('log')
        for text in ('anna', 'Signed in', '4e:00:00:00:00:03'):
            expect(panel('log')).to_contain_text(text)
        shot('log')
        tab('overview')
        control('switch').locator('..').click()
        accept('Turn off')
        expect(panel('overview')).to_contain_text('without signing in')
        check('switched off: open', machine('probe c1; nft list tables | grep -c fusion_portal'), '204.*0$')
        check('no script error in the page', [f for f in faults if 'fusion-portal' in f], r'^\[\]$')
        print('elsewhere in LuCI:', faults)
        browser.close()
        phone(p)
    print(f'{done} checks passed')


def phone(p):
    """An administrator with nothing but a phone on the hotspot and the password that every device has at first."""
    router, own = 'http://192.168.77.1', '4e:00:00:00:00:01'
    # the ports are veth pairs: for the daemon wlan0 is a radio and usb0 the USB port now, with nobody on the cable
    machine(r'''/etc/init.d/fusion-portal forget; for o in exempt_port title strict; do uci -q delete fusion_portal.main.$o; done; uci commit fusion_portal
        cat /usr/libexec/fusion-portald > /tmp/daemon.good; sed -i 's/^function wireless(p) { return /&p == "wlan0" || /; s/^function gadget(p) { return /&p == "usb0" || /' /usr/libexec/fusion-portald
        while uci -q delete fusion_portal.@account[0]; do :; done; uci commit fusion_portal
        printf 'root\nroot\n' | passwd root; /etc/init.d/fusion-portal start; ubus -t 20 wait_for fusion.portal''')
    check('the ports are what they are on a device', machine("fp ports | jf '@.ports[*].kind'"), 'gadget\nwifi')
    browser = p.chromium.launch(proxy={'server': f'http://127.0.0.1:{args.port + 2}'}, args=['--disable-features=HttpsUpgrades,HttpsFirstBalancedMode'])
    page = browser.new_page(locale='en-US', viewport={'width': 360, 'height': 740})
    page.set_default_timeout(30000)
    shot = lambda name: args.shots and page.screenshot(path=args.shots / f'phone-{name}.png')
    dialog, panel = page.locator('.fp-dialog'), lambda name: page.locator(f'#fp-panel-{name}')
    page.goto(router + '/cgi-bin/luci/')
    page.fill('input[name=luci_password]', 'root')
    page.keyboard.press('Enter')
    expect(page.locator('input[name=luci_password]')).to_have_count(0)
    page.goto(router + '/cgi-bin/luci/admin/network/fusion-portal')
    page.locator('[data-fp=switch]').locator('..').click()
    expect(dialog).to_contain_text('exempt this device, or change the password first')
    boxes = dialog.locator('input[type=checkbox]')
    check('the exemption of this phone is ticked', boxes.first.is_checked(), 'True')
    shot('switch-on')
    dialog.locator('button[type=submit]').click()
    expect(dialog).to_have_count(0, timeout=60000)
    expect(panel('overview')).to_contain_text('have to sign in first', timeout=60000)
    check('switched on: this phone keeps its access, another one is at the page', machine('probe c1; probe c2'), '^204.*302')

    page.click('#fp-tab-settings')
    strict = page.locator('#fp-panel-settings .fp-toggle', has_text='Strict')
    strict.click()
    page.locator('#fp-panel-settings button[type=submit]').first.click()
    expect(dialog).to_contain_text('could not get back to this page')
    shot('strict')
    dialog.locator('button[type=submit]').click()
    check('strict verification, which would lock it out for good, is not stored', machine("uci -q get fusion_portal.main.strict; fp status | jf '@.strict'"), '^false$')
    strict.click()

    machine("printf 'better one\nbetter one\n' | passwd root; fp status; sleep 1; fp status")
    page.reload()
    page.click('#fp-tab-settings')
    page.locator('#fp-panel-settings .fp-item', has_text=own).get_by_role('button', name='Remove').click()
    expect(dialog).to_contain_text('has to sign in again after this')
    expect(dialog).to_contain_text('Manage this device')
    dialog.locator('button[type=submit]').click()
    expect(page.locator('.fp')).to_contain_text('This device has to sign in again')
    shot('left')
    check('its exemption is gone, and it is behind the gate', machine('sleep 3; uci show fusion_portal | grep -c trusted; probe c1'), '^0\n302')
    page.click('text=Open the sign-in page')

    def unlock():
        page.fill('#password', 'better one')
        page.click('main button')
        page.wait_for_selector('text=Open the settings pages')
        page.click('text=Open the settings pages')
        page.goto(router + '/cgi-bin/luci/admin/network/fusion-portal')
        expect(page.locator('.fp > h2')).to_be_visible()

    page.click('text=Manage this device')
    unlock()
    page.click('#fp-tab-devices')
    row = panel('devices').locator('.fp-item', has_text=own)
    expect(row).to_contain_text('This device')
    check('its own row: marked, with the half hour, and no way to block it', row.inner_text(), 'This device.*May manage for (30|29) min')
    check('others can be blocked', [row.locator('button', has_text='Block').count(), panel('devices').locator('button', has_text='Block').count() > 1], r'\[0, True\]')
    shot('devices')
    machine('post c1 logout -d only=manage')
    expect(page.locator('.fp')).to_contain_text('the 30 minutes may be over', timeout=20000)
    check('the half hour is over: said so, and not that the service does not run', page.locator('.fp').inner_text(), r'^(?!.*not running).*This device cannot reach')
    shot('over')
    page.click('text=Unlock again')
    unlock()
    page.locator('[data-fp=switch]').locator('..').click()
    dialog.locator('button[type=submit]').click()
    expect(panel('overview')).to_contain_text('without signing in')
    check('unlocked again, switched off: open', machine('probe c1; probe c2'), '^204.*204')
    browser.close()


try:
    main()
finally:
    if not args.keep:
        try:
            machine('exit')
        except OSError:
            pass
