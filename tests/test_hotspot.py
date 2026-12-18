"""AP selection is shared and quick actions cannot disable arbitrary radios."""
import os
import re
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from helpers import TOP, ShellTest, ucode

APP=TOP/'openwrt/luci-app-mu300'
LIB=APP/'root/usr/libexec/unisoc-modem'
UCODE=ucode()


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


@unittest.skipUnless(UCODE, 'native ucode with fs/uci modules required')
class HotspotModule(unittest.TestCase):
    def test_selection_and_switch(self):
        # tests/hotspot.uc on a copy of the module whose record of an owed hotspot (wifi-client's, which a saved
        # switch-on of the first wifi-iface removes) is the test root's, and with its libuci files there too: a run
        # never touches the host's /etc or /tmp
        script=TOP/'tests/hotspot.uc'
        self.assertNotRegex(script.read_text(encoding='utf-8'),r"'/(etc|run|tmp)/")
        with tempfile.TemporaryDirectory(prefix='hotspot-module-') as tmp:
            root=Path(tmp)
            module=(LIB/'hotspot.uc').read_text(encoding='utf-8')
            self.assertIn("'/etc/mu300/wifi-client-had-ap'",module)
            module=module.replace("'/etc/mu300/wifi-client-had-ap'",json.dumps(str(root/'wifi-client-had-ap')))
            self.assertNotRegex(module,r"'/(etc|run|tmp)/")
            (root/'hotspot.uc').write_text(module,encoding='utf-8')
            r=subprocess.run(UCODE+['-L',f'{root}/*.uc',str(script)],env=dict(os.environ,TEST_ROOT=tmp),
                             capture_output=True,text=True,timeout=60)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            self.assertRegex(r.stdout,r'^hotspot: \d+ checks passed\n$')
            self.assertIn("option disabled '0'",(root/'uci/wireless').read_text())
            # it stops before anything without a test root, and with one whose module copy is not the one imported
            # (by hand with the real module) or does not name the record there (a plain copy of the real module):
            # here the other copy's record, in host/, stands in for the host's /etc/mu300/wifi-client-had-ap
            shutil.rmtree(root/'uci')
            host=root/'host'
            host.mkdir()
            (host/'wifi-client-had-ap').write_text('')
            other=module.replace(json.dumps(str(root/'wifi-client-had-ap')),json.dumps(str(host/'wifi-client-had-ap')))
            self.assertIn(json.dumps(str(host/'wifi-client-had-ap')),other)
            (host/'hotspot.uc').write_text(other,encoding='utf-8')
            plain={k:v for k,v in os.environ.items() if k!='TEST_ROOT'}
            for dirs,test_root,copy,fail in (([root],None,module,'FAIL TEST_ROOT (run through'),
                                             ([host],tmp,module,'FAIL TEST_ROOT/hotspot.uc'),
                                             ([host,root],tmp,module,'FAIL TEST_ROOT/hotspot.uc'),
                                             ([root],tmp,other,'FAIL TEST_ROOT/hotspot.uc')):
                (root/'hotspot.uc').write_text(copy,encoding='utf-8')
                with self.subTest(dirs=dirs,test_root=test_root,plain_copy=copy is other):
                    r=subprocess.run(UCODE+[a for d in dirs for a in ('-L',f'{d}/*.uc')]+[str(script)],
                                     env=dict(plain,TEST_ROOT=test_root) if test_root else plain,
                                     capture_output=True,text=True,timeout=60)
                    self.assertNotEqual(r.returncode,0)
                    self.assertIn(fail,r.stderr)
                    self.assertFalse((root/'uci').exists())
                    self.assertFalse((root/'wifi-client-had-ap').exists())
                    self.assertTrue((host/'wifi-client-had-ap').exists())
