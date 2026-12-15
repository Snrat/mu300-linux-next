"""AP selection is shared and quick actions cannot disable arbitrary radios."""
import re
import json
from helpers import TOP, ShellTest

APP=TOP/'openwrt/luci-app-mu300'
LIB=APP/'root/usr/libexec/unisoc-modem'


class Hotspot(ShellTest):
    def test_action_delegates_without_global_wifi_down(self):
        self.stub('uci','exit 1')
        self.stub('hotspot','printf \'{"ok":1,"op":"wifi %s"}\\n\' "$1"')
        for shell in self.each_shell():
            for state in ('on','off'):
                result=self.script(shell,LIB/'action','wifi',state,MU300_DASH_BIN=self.stubs)
                self.assertEqual(json.loads(result.stdout),{'ok':1,'op':'wifi '+state})
        text=(LIB/'action').read_text()
        self.assertNotIn('wireless.@wifi-device[0]',text)
        self.assertNotIn('wifi down',text[text.index('    wifi:on|wifi:off)'):text.index('    modem-reset:)')])

    def test_keys_switch_the_saved_setting_through_the_owner(self):
        # Behaviour: tests/test_hotspot_key_toggle.py. A key never probes hostapd and runs `wifi up/down`, which
        # cannot bring back an AP disabled in LuCI; the LED follows hostapd (mu300-led-events), not the key.
        sysd=(TOP/'rootfs/overlay/opt/mu300/bin/mu300-sysd').read_text()
        hold=sysd[sysd.index('function press_rest('):sysd.index('\npress_next = function')]
        self.assertIn("['/usr/libexec/unisoc-modem/hotspot','toggle',...(asleep ? ['asleep'] : [])]",hold)
        shell=(TOP/'rootfs/overlay/opt/mu300/bin/mu300-buttons').read_text()
        shell=shell[shell.index('hotspot_toggle() {'):shell.index('\n}\n',shell.index('hotspot_toggle() {'))]
        self.assertIn('/usr/libexec/unisoc-modem/hotspot toggle',shell)
        backend=(LIB/'buttons.py').read_text()
        backend=backend[backend.index("elif action == 'toggle-wifi':"):backend.index("elif action == 'nfc-toggle':")]
        self.assertIn("call([LIB / 'hotspot', 'toggle', *(['asleep'] if asleep else [])])",backend)
        for text in (hold,shell,backend):
            self.assertNotRegex(text,r'\bwifi (up|down)\b')
            self.assertNotIn('hostapd.wlan0',text)
            self.assertNotIn('mu300-led wifi',text)
        cli=(LIB/'hotspot').read_text()
        self.assertIn("hotspot.toggle(c,ARGV[1]=='asleep',runtime,selected,device,reload)",cli)

    def test_backend_errors_translated(self):
        common=(APP/'htdocs/luci-static/resources/mu300/common.js').read_text()
        for name in ('hotspot','hotspot.uc'):
            for error in re.findall(r"error:\s*'([^']+)'",(LIB/name).read_text()):
                self.assertIn("'"+error+"': [",common)

    def test_inventory_and_shared_display(self):
        for name in ('build-openwrt-tf-magisk.sh','make-release.sh'):
            source=(TOP/'tools'/name).read_text()
            self.assertIn('./usr/libexec/unisoc-modem/hotspot ',source)
            self.assertIn('./usr/libexec/unisoc-modem/hotspot.uc ',source)
        info=(APP/'root/usr/share/ucode/mu300/dash.uc').read_text()
        self.assertIn('hotspot.status(',info)
        self.assertNotIn('wireless.radio0.',info)
