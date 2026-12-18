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
        real=(LIB/'hotspot.uc').read_text(encoding='utf-8')
        self.assertIn("'/etc/mu300/wifi-client-had-ap'",real)
        # its only path on the host, and never in double quotes, which tests/hotspot.uc requires of a test's copy
        self.assertNotRegex(real.replace("'/etc/mu300/wifi-client-had-ap'",''),r"'/(etc|run|tmp)/")
        self.assertNotIn('wifi-client-had-ap"',real)

        def naming(record,quote='"'):  # a copy of the module whose record is that one; in single quotes, as the real
            # module has it, the copy is a plain one moved elsewhere
            text=real.replace("'/etc/mu300/wifi-client-had-ap'",quote+str(record)+quote)
            self.assertIn(quote+str(record)+quote,text)
            return text

        plain={k:v for k,v in os.environ.items() if k!='TEST_ROOT'}

        def run(entries,test_root,cwd=None,target=script):
            return subprocess.run(UCODE+[a for e in entries for a in ('-L',str(e))]+[str(target)],
                                  env=dict(plain,TEST_ROOT=str(test_root)) if test_root else plain,cwd=cwd,
                                  capture_output=True,text=True,timeout=60)
        with tempfile.TemporaryDirectory(prefix='hotspot-module-') as tmp:
            root=Path(tmp)
            module=naming(root/'wifi-client-had-ap')
            (root/'hotspot.uc').write_text(module,encoding='utf-8')
            # the runner's -L, and the directory form (its first entry is root/*.so) behind an empty directory's
            empty=root/'empty'
            empty.mkdir()
            for entries in ([f'{root}/*.uc'],[empty,root]):
                with self.subTest(entries=entries):
                    shutil.rmtree(root/'uci',ignore_errors=True)
                    r=run(entries,root)
                    self.assertEqual(r.returncode,0,r.stdout+r.stderr)
                    self.assertRegex(r.stdout,r'^hotspot: \d+ checks passed\n$')
                    self.assertIn("option disabled '0'",(root/'uci/wireless').read_text())
                    self.assertFalse((root/'wifi-client-had-ap').exists())
            # it stops before anything without a test root, and with one whose module copy is not the one imported
            # (by hand with the real module, also when the imported copy names the record there) or does not name
            # the record there in double quotes. Here the other copy stands in for the real module: a plain copy
            # whose record, in host/, stands in for the host's /etc/mu300/wifi-client-had-ap. The path of host/ ends
            # in that of mu300/, as /etc/mu300 ends in /mu300: the copy stops in either as TEST_ROOT
            mu300=root/'mu300'
            host=root.joinpath('host',*mu300.parts[1:])
            for d in (host,mu300):
                d.mkdir(parents=True)
            other=naming(host/'wifi-client-had-ap',"'")
            for d in (host,mu300):
                (d/'hotspot.uc').write_text(other,encoding='utf-8')
            # a relative entry: the import resolves it from the directory of the script's path as given, where the
            # other copy is. Split: not from the cwd, where TEST_ROOT and its copy are. Link: not from the directory
            # of the symlink's target either, and with no such directory in the cwd, the next entry is TEST_ROOT's
            split,link=root/'split',root/'link'
            for d in (split/'cwd/m',split/'script/m',link/'target/m',link/'via/m'):
                d.mkdir(parents=True)
            (split/'cwd/m/hotspot.uc').write_text(naming('m/wifi-client-had-ap'),encoding='utf-8')
            shutil.copy(script,split/'script/test.uc')
            (split/'script/m/hotspot.uc').write_text(other,encoding='utf-8')
            (link/'target/m/hotspot.uc').write_text(naming(link/'target/m/wifi-client-had-ap'),encoding='utf-8')
            shutil.copy(script,link/'target/test.uc')
            (link/'via/test.uc').symlink_to(link/'target/test.uc')
            (link/'via/m/hotspot.uc').write_text(other,encoding='utf-8')
            # an entry with two stars: the import replaces only the first, so star/hotspot/*.uc names no file and
            # lit*/hotspot/*.uc names a file called *.uc, a plain copy. A check that replaced both stars when looking
            # (lit2) or when naming what it found (lit) would pass a run that imports it
            star,lit,lit2=root/'star/hotspot',root/'lit/hotspot',root/'lit2/hotspot'
            for d in (star,lit,lit2):
                d.mkdir(parents=True)
            for d in (star,lit):
                (d/'hotspot.uc').write_text(naming(d/'wifi-client-had-ap'),encoding='utf-8')
            for d in (lit,lit2):
                (d/'*.uc').write_text(other,encoding='utf-8')

            def left():  # the libuci directories and records in the temporary directory
                return sorted(str(p.relative_to(root)) for p in root.rglob('*')
                              if p.name in ('uci','wifi-client-had-ap'))
            cases=(([f'{root}/*.uc'],None,module,None,script),
                   ([f'{host}/*.uc'],root,module,None,script),
                   ([f'{host}/*.uc',f'{root}/*.uc'],root,module,None,script),
                   ([f'{root}/*.uc'],root,other,None,script),
                   ([f'{root}/*.uc'],host,other,None,script),
                   ([f'{host}/*.uc'],host,module,None,script),
                   ([f'{mu300}/*.uc'],mu300,module,None,script),
                   (['m/*.uc'],'m',module,split/'cwd',split/'script/test.uc'),
                   (['m/*.uc',f'{link}/target/m/*.uc'],link/'target/m',module,link,link/'via/test.uc'),
                   ([f'{root}/star/*/*.uc',f'{host}/*.uc'],star,module,None,script),
                   ([f'{root}/lit/*/*.uc'],lit,module,None,script),
                   ([f'{root}/lit2/*/*.uc',f'{root}/*.uc'],root,module,None,script))
            stand_in=str((host/'wifi-client-had-ap').relative_to(root))
            # each stop's whole message: it tells a by-hand run what it needs, the double quotes included
            no_root='FAIL TEST_ROOT (run through tests/test_hotspot.py)\n'
            not_copy=('FAIL TEST_ROOT/hotspot.uc, the module copy naming its record in TEST_ROOT in double quotes, '
                      'first on an absolute -L (run through tests/test_hotspot.py)\n')
            for entries,test_root,copy,cwd,target in cases:
                with self.subTest(entries=entries,test_root=test_root,plain_copy=copy is other,cwd=cwd,target=target):
                    for p in left():
                        shutil.rmtree(root/p) if (root/p).is_dir() else (root/p).unlink()
                    (host/'wifi-client-had-ap').write_text('')
                    (root/'hotspot.uc').write_text(copy,encoding='utf-8')
                    r=run(entries,test_root,cwd,target)
                    self.assertNotEqual(r.returncode,0)
                    self.assertIn(not_copy if test_root else no_root,r.stderr)
                    self.assertEqual(left(),[stand_in])
            # a copy that does name the stand-in record in double quotes: imported from root/ with TEST_ROOT=host/,
            # it is not TEST_ROOT/hotspot.uc; in mu300/, whose path ends that of host/, its record is not the one in
            # TEST_ROOT although that path ends the record's
            otherdq=naming(host/'wifi-client-had-ap')
            for entries,test_root in (([f'{root}/*.uc'],host),([f'{mu300}/*.uc'],mu300)):
                with self.subTest(dq=True,entries=entries,test_root=test_root):
                    for p in left():
                        shutil.rmtree(root/p) if (root/p).is_dir() else (root/p).unlink()
                    (host/'wifi-client-had-ap').write_text('')
                    (root/'hotspot.uc').write_text(otherdq,encoding='utf-8')
                    (mu300/'hotspot.uc').write_text(otherdq,encoding='utf-8')
                    r=run(entries,test_root)
                    self.assertNotEqual(r.returncode,0)
                    self.assertIn(not_copy,r.stderr)
                    self.assertEqual(left(),[stand_in])
