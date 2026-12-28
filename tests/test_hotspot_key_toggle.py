"""The physical keys' hotspot switch: the real hotspot CLI on isolated libuci files with a fake netifd, and the
mu300-sysd blocks that capture Wi-Fi auto-sleep before a key's wake and hand it on.

Adapted from kanoqwq/mu300-linux 1c7e47ea (tests/test_hotspot_key_toggle.py); the auto-sleep cases are Fusion's.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from helpers import ucode

TOP = Path(__file__).resolve().parents[1]
LIB = TOP/'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem'
SYSD = TOP/'rootfs/overlay/opt/mu300/bin/mu300-sysd'
UCODE = ucode()
WIRELESS = """config wifi-device 'radio0'
 option disabled '1'
 option channel '36'
config wifi-device 'radio1'
 option disabled '1'
config wifi-iface 'renamed_ap'
 option device 'radio0'
 option mode 'ap'
 option ifname 'wlan0'
 option disabled '1'
 option ssid 'KEEP SSID'
 option key 'KEEP PASSWORD'
config wifi-iface 'other_ap'
 option device 'radio1'
 option mode 'ap'
 option disabled '1'
"""
# radio0 and the AP on it saved as enabled (the state auto-sleep acts on)
ENABLED = WIRELESS.replace("option disabled '1'", "option disabled '0'", 1).replace(
    "option ifname 'wlan0'\n option disabled '1'", "option ifname 'wlan0'\n option disabled '0'")


def source(start, end):
    text = SYSD.read_text()
    return text[text.index(start):text.index(end, text.index(start))]


@unittest.skipUnless(UCODE, 'native ucode with fs/uci modules required')
class KeyToggle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='hotspot-key-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ('config', 'delta'):
            (self.root/name).mkdir()
        (self.root/'config/wireless').write_text(WIRELESS)
        self.original = self.config()
        (self.root/'runtime').write_text('{}')
        # wifi-client's record of an owed hotspot, which a saved switch removes: the test root's, not the host's
        module = (LIB/'hotspot.uc').read_text(encoding='utf-8')
        self.assertIn("'/etc/mu300/wifi-client-had-ap'", module)
        self.owed = self.root/'wifi-client-had-ap'
        module = module.replace("'/etc/mu300/wifi-client-had-ap'", json.dumps(str(self.owed)))
        self.assertNotRegex(module, r"'/(etc|run|tmp)/")
        (self.root/'hotspot.uc').write_text(module, encoding='utf-8')
        (self.root/'ubus.uc').write_text("""import * as fs from 'fs';
let failure=null;
export function connect() {
 return {call:(object,method,args)=>{
  if(object=='network.wireless' && method=='status')return json(fs.readfile(getenv('TEST_ROOT')+'/runtime'));
  if(object!='network' || method!='reload')die('unexpected RPC');
  let f=fs.open(getenv('TEST_ROOT')+'/calls','a');f.write('reload\\n');f.close();
  if(getenv('TEST_FAIL')){failure='failed';return null;}
  return {};
 }};
};
export function error(clear) {let e=failure;if(clear)failure=null;return e;};
""")
        cli = (LIB/'hotspot').read_text()
        for old, new in (("from 'ubus'", "from './ubus.uc'"),
                         ('c=cursor()', "c=cursor(getenv('TEST_ROOT')+'/config',getenv('TEST_ROOT')+'/delta')"),
                         ("'/run/unisoc-modem-hotspot.lock'", "getenv('TEST_ROOT')+'/lock'")):
            self.assertIn(old, cli)
            cli = cli.replace(old, new)
        (self.root/'cli.uc').write_text(cli)

    def config(self):
        return (self.root/'config/wireless').read_text()

    def calls(self):
        return (self.root/'calls').read_text().splitlines() if (self.root/'calls').exists() else []

    def invoke(self, *args, fail=False):
        env = dict(os.environ, TEST_ROOT=str(self.root))
        env.pop('TEST_FAIL', None)
        if fail:
            env['TEST_FAIL'] = '1'
        result = subprocess.run(UCODE + [str(self.root/'cli.uc'), *(args or ('toggle',))], env=env,
                                capture_output=True, text=True, timeout=20)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result.returncode, json.loads(result.stdout)

    # kano's six cases
    def test_luci_disabled_ap_and_radio_reopen_then_close(self):
        rc, result = self.invoke()
        self.assertEqual(rc, 0, result)
        self.assertEqual(result['op'], 'wifi on')
        state = self.config()
        self.assertIn("option disabled '0'", state)
        self.assertIn("option key 'KEEP PASSWORD'", state)
        self.assertIn("option ssid 'KEEP SSID'", state)
        self.assertIn("config wifi-device 'radio1'\n\toption disabled '1'", state)
        rc, result = self.invoke()
        self.assertEqual((rc, result['op']), (0, 'wifi off'))
        self.assertEqual(self.calls(), ['reload', 'reload'])

    def test_runtime_down_does_not_override_saved_enabled_intent(self):
        (self.root/'config/wireless').write_text(ENABLED)
        rc, result = self.invoke()
        self.assertEqual((rc, result['op']), (0, 'wifi off'))
        self.assertIn("option ifname 'wlan0'\n\toption disabled '1'", self.config())

    def test_the_key_settles_the_owed_hotspot_in_the_test_root(self):
        # (the seventh review) the module was copied as it is, so its saved switch removed the record at the host's
        # /etc/mu300 (the suite runs as root): a device or development box with an owed hotspot lost it
        self.owed.write_text('')
        rc, result = self.invoke()
        self.assertEqual((rc, result['op']), (0, 'wifi on'))
        self.assertFalse(self.owed.exists())

    def test_pending_radio_and_busy_lock_do_not_write(self):
        (self.root/'runtime').write_text('{"radio0":{"pending":true}}')
        rc, result = self.invoke()
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.config(), self.original)
        (self.root/'runtime').write_text('{}')
        (self.root/'lock').mkdir()
        (self.root/'lock/pid').write_text(str(os.getpid()))
        for args in (('toggle',), ('toggle', 'asleep')):
            rc, result = self.invoke(*args)
            self.assertNotEqual(rc, 0)
        self.assertEqual(self.config(), self.original)
        self.assertEqual(self.calls(), [])

    def test_unapplied_luci_edit_is_preserved(self):
        code = """import {cursor} from 'uci';let c=cursor(ARGV[0],ARGV[1]);
c.set('wireless','renamed_ap','ssid','PENDING USER EDIT');c.save('wireless');"""
        subprocess.run(UCODE + ['-e', code, str(self.root/'config'), str(self.root/'delta')], check=True, timeout=20)
        rc, result = self.invoke()
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.config(), self.original)
        self.assertIn('PENDING USER EDIT', (self.root/'delta/wireless').read_text())
        self.assertEqual(self.calls(), [])

    def test_reload_failure_reports_saved_state_and_explicit_retry(self):
        rc, result = self.invoke(fail=True)
        self.assertNotEqual(rc, 0)
        self.assertEqual(result['saved'], 1)
        rc, result = self.invoke('on')
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.calls(), ['reload', 'reload'])

    def test_default_hold_uses_the_hotspot_owner_with_the_captured_sleep_state(self):
        block = source('function press_rest(', '\npress_next = function')
        program = """let wifi_last=null,calls=[],finished=0;
const KEY_POWER=116;function is_openwrt(){return true;}
function button_model(){return 'u30air';}function press_next(){finished++;}
function button_done(argv,cb){push(calls,argv);cb(0);}
function log(tag,text){}function hotspot_is_up(cb){die('old runtime probe used');}
""" + block + """
press_rest(138,'long');press_rest(138,'long',false);press_rest(138,'long',true);
let want=[['/usr/libexec/unisoc-modem/hotspot','toggle'],['/usr/libexec/unisoc-modem/hotspot','toggle'],
 ['/usr/libexec/unisoc-modem/hotspot','toggle','asleep']];
if(sprintf('%J',calls)!=sprintf('%J',want) || finished!=3)
 die('wrong default Wi-Fi owner: '+sprintf('%J',calls)+'\\n');
"""
        result = subprocess.run(UCODE + ['-e', program], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    # Fusion: Wi-Fi auto-sleep takes the radio down without touching UCI
    def test_asleep_and_saved_on_switches_on_without_writing_or_reloading(self):
        (self.root/'config/wireless').write_text(ENABLED)
        before = self.config()
        # the key's wake may already be bringing the radio up: netifd pending must not turn this into an error
        for runtime in ('{}', '{"radio0":{"pending":true}}', '{"radio0":{"up":false}}'):
            (self.root/'runtime').write_text(runtime)
            rc, result = self.invoke('toggle', 'asleep')
            self.assertEqual((rc, result), (0, {'ok': 1, 'op': 'wifi on', 'unchanged': 1}), runtime)
        self.assertEqual(self.config(), before)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.root/'lock').exists())

    def test_awake_and_saved_on_switches_off(self):
        (self.root/'config/wireless').write_text(ENABLED)
        (self.root/'runtime').write_text(
            '{"radio0":{"up":true,"interfaces":[{"section":"renamed_ap","ifname":"wlan0"}]}}')
        rc, result = self.invoke('toggle')
        self.assertEqual((rc, result['op']), (0, 'wifi off'))
        self.assertIn("option ifname 'wlan0'\n\toption disabled '1'", self.config())
        self.assertEqual(self.calls(), ['reload'])

    def test_saved_off_switches_on_whatever_the_sleep_state(self):
        for args in (('toggle',), ('toggle', 'asleep')):
            with self.subTest(args=args):
                (self.root/'config/wireless').write_text(WIRELESS)
                (self.root/'calls').unlink(missing_ok=True)
                rc, result = self.invoke(*args)
                self.assertEqual((rc, result['op'], result.get('pending')), (0, 'wifi on', 1), result)
                self.assertIn("option ifname 'wlan0'\n\toption disabled '0'", self.config())
                self.assertIn("config wifi-device 'radio1'\n\toption disabled '1'", self.config())
                self.assertEqual(self.calls(), ['reload'])

    def test_unknown_toggle_argument_is_rejected_before_any_change(self):
        (self.root/'config/wireless').write_text(ENABLED)
        before = self.config()
        for arg in ('awake', 'sleeping', '1', ''):
            rc, result = self.invoke('toggle', arg)
            self.assertEqual((rc, result['ok']), (1, 0), arg)
        self.assertEqual(self.config(), before)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.root/'lock').exists())


@unittest.skipUnless(UCODE, 'native ucode required')
class SleepCapture(unittest.TestCase):
    """mu300-sysd reads wifi-sleep's record on the key line, before the wake, and carries it with the press."""

    def run_program(self, program, *args):
        result = subprocess.run(UCODE + ['-e', program, *args], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_record_reader_follows_wifi_sleep_ownership(self):
        reader = source('function rd(path) {', '\nfunction mkdir_p(') + source('const WIFI_SLEEP_RECORD', '\nlet led_arm;')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'proc/sys/kernel/random').mkdir(parents=True)
            (root/'proc/sys/kernel/random/boot_id').write_text('11111111-2222-3333-4444-555555555555\n')
            (root/'run/unisoc-wifi-sleep').mkdir(parents=True)
            record = root/'run/unisoc-wifi-sleep/sleep.json'
            program = "import { readfile } from 'fs';const R=ARGV[0];\n" + reader + "\nprint(wifi_asleep());"
            cases = [(None, 'false'),
                     ('{"boot":"11111111-2222-3333-4444-555555555555","radios":["radio0"],"signature":"x"}', 'true'),
                     ('{"boot":"11111111-2222-3333-4444-555555555555","radios":[]}', 'true'),
                     ('{"boot":"another-boot","radios":["radio0"]}', 'false'),
                     ('{"boot":"11111111-2222-3333-4444-555555555555","radios":"radio0"}', 'false'),
                     ('null', 'false'), ('{"boot":', 'false'), ('', 'false')]
            for text, want in cases:
                with self.subTest(record=text):
                    if text is None:
                        record.unlink(missing_ok=True)
                    else:
                        record.write_text(text)
                    self.assertEqual(self.run_program(program, str(root)), want)

    def test_key_line_reads_the_record_before_sending_the_wake(self):
        block = source('function on_line(line) {', '\nfunction helper_close()')
        program = """const R='',F50PRO_KEYS=false,M3PRO_KEYS=false,KEY_POWER=116,KEY_WIFI=138;let parts={keys:true,led:true};
let order=[],asleep_now=true,wifi_bus=null;
function exists(p){return p=='/proc/device-tree/charger_policy_service';}
function function_key(code){return code==KEY_WIFI;}
function wifi_asleep(){push(order,'read');let a=asleep_now;asleep_now=false;return a;}
function ubus_connect(){return {event:(name,msg)=>push(order,'wake '+name)};}
function press(code,kind,asleep){push(order,[code,kind,asleep]);}
function led_soon(){push(order,'uevent');}function led_look(){push(order,'tick');}
""" + block + """
for(let line in ['138 long','116 short','0 tick','uevent change power_supply battery'])on_line(line);
print(sprintf('%J',order));
"""
        order = json.loads(self.run_program(program))
        self.assertEqual(order, ['read', 'wake unisoc.wifi-wake', [138, 'long', True],
                                 'read', 'wake unisoc.wifi-wake', [116, 'short', False], 'tick', 'uevent'])

    def test_which_keys_wake_which_board(self):
        block = source('function on_line(line) {', '\nfunction helper_close()')
        for board, node, m3pro, woken in (('U30 Air, M3', True, False, [116, 138]), ('F50 and others', False, False, []),
                                          ('M3 Pro', False, True, [102, 116, 138, 464]), ('M3 Pro with the node', True, True, [102, 116, 138, 464])):
            keys = woken or [102, 116, 138]
            program = f"""const R='',F50PRO_KEYS=false,M3PRO_KEYS={str(m3pro).lower()},KEY_POWER=116,KEY_WIFI=138;let parts={{keys:true,led:false}};
let woken=[],code,wifi_bus=null;
function exists(p){{return {str(node).lower()};}}function function_key(code){{return false;}}function wifi_asleep(){{return false;}}
function ubus_connect(){{return {{event:(name,msg)=>push(woken,code)}};}}function press(){{}}
{block}
for(code in {json.dumps(sorted(set(keys + [464])))})on_line(code+' short');
code=0;on_line('0 short');code=-1;on_line('0 tick');on_line('uevent change power_supply battery');
print(sprintf('%J',woken));
"""
            with self.subTest(board=board):
                self.assertEqual(json.loads(self.run_program(program)), woken)

    def test_double_press_keeps_the_state_from_before_its_first_wake(self):
        block = source('let button_click_asleep = {};', '\n// The existing LED helper owns')
        program = """const F50PRO_KEYS=false,KEY_POWER=116,KEY_WIFI=138;let queued=[],timers=[];
const uloop={timer:(ms,cb)=>{let t={run:cb,cancelled:false};t.cancel=()=>{t.cancelled=true;};push(timers,t);return t;}};
function button_model(){return 'u30air';}function function_key(code){return code==KEY_WIFI;}
function is_openwrt(){return true;}function button_double_enabled(code){return true;}
function press_enqueue(code,kind,asleep){push(queued,[code,kind,asleep]);}
""" + block + """
press(138,'short',true);press(138,'short',false);
for(let t in timers)if(!t.cancelled)t.run();
press(138,'short',false);press(138,'short',false);
for(let t in timers)if(!t.cancelled)t.run();
press(116,'short',true);press(138,'long',true);press(116,'short',false);
print(sprintf('%J',queued));
"""
        queued = json.loads(self.run_program(program))
        self.assertEqual(queued, [[138, 'short', True], [138, 'double', True],
                                  [138, 'short', False], [138, 'double', False],
                                  [116, 'short', True], [138, 'long', True], [116, 'double', True]])


KEY_PREFIX = """
const R='', BIN='/opt/mu300/bin',parts={};
let calls=[],custom_result=0,timers=[],settings={};
const uloop={timer:(ms,cb)=>{let t={ms:ms,run:cb,cancelled:false};t.cancel=()=>{t.cancelled=true;};push(timers,t);return t;}};
function require(name){if(name!='uci')die('unexpected module');return {cursor:p=>({get:(config,section,key)=>settings[key],unload:()=>{}})};}
function num(k,v){return v;}
function readfile(p){return null;}
function exists(p){return p=='/etc/openwrt_release';}
function rd(p){return '10.00';}
function digits(s){return true;}
function deadline(s,p){return null;}
function idle_check(){}
function log(tag,text){push(calls,['log',text]);}
function spawn(argv,cb){
 push(calls,argv);if(cb)cb(argv[0]=='/usr/libexec/unisoc-modem/buttons'?custom_result:0);
 return null;
}
function check(want,msg){if(sprintf('%J',calls)!=sprintf('%J',want))die(msg+': '+sprintf('%J',calls)+'\\n');calls=[];}
"""
KEY_CHECKS = """
const B='/usr/libexec/unisoc-modem/buttons',H='/usr/libexec/unisoc-modem/hotspot';
key_model='u30air';custom_result=3;
press(KEY_WIFI,'long',true);
check([[B,'run','function','long','asleep'],['mu300-led','wake'],[H,'toggle','asleep']],'U30 Air default hold, asleep');
press(KEY_WIFI,'long',false);
check([[B,'run','function','long'],['mu300-led','wake'],[H,'toggle']],'U30 Air default hold, awake');
custom_result=0;settings.u30air_button_double='toggle-wifi';
press(KEY_WIFI,'short',true);press(KEY_WIFI,'short',false);
check([['mu300-led','wake'],[B,'run','function','double','asleep']],'configured double lost the first press state');
button_click_cancel();key_model='f50';
press(KEY_WIFI,'long',false);
check([['mu300-led','wake'],[H,'toggle']],'F50 default hold');
key_model='v50';press(464,'long',false);
check([[B,'run','function','long']],'V50 hold (default none in buttons)');
print('PASS');
"""


@unittest.skipUnless(UCODE, 'native ucode required')
class KeyDispatch(unittest.TestCase):
    def test_press_queue_hands_the_state_to_buttons_and_the_default_owner(self):
        block = source('const KEY_POWER', '// The existing LED helper owns')
        result = subprocess.run(UCODE + ['-e', KEY_PREFIX + block + KEY_CHECKS], capture_output=True, text=True,
                                timeout=20)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'PASS'), result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
