"""The U30 Pro's screen feeder with a dark display: it does not ask the modem, which would wake it every 15 seconds all
through standby, and asks at once when the display lights up.

The real feeder and the real status reader (mu300.dash) on a private ubusd; the panel, the modem owner and the dashboard
are stand-ins.
"""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import time
import unittest

from helpers import requires, ucode, ucode_paths
from test_modemd import UBUS, UBUSD, has_modules, wait_for

TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]
FEED = TOP/'devices/u30pro/overlay/usr/sbin/u30pro-ui-feed'
DASH = REPO/'openwrt/luci-app-mu300/root/usr/share/ucode/mu300/dash.uc'
SERVER = r'''import * as fs from 'fs';import * as loop from 'uloop';import { connect } from 'ubus';
loop.init();const bus=connect(getenv('TEST_UBUS'));let lit=false, collects=0, feeds=0;
const panel=bus.publish('u30pro.panel',{
 status:{call:req=>({screen_on:lit})},
 feed:{args:{data:{},partial:false},call:req=>{if(!req.args.partial)feeds++;return {};}}});
const modem=bus.publish('mu300.modem',{collect:{args:{slot:'',mode:''},call:req=>{collects++;return {started:true};}}});
const dash=bus.publish('mu300dash',{sim_get:{call:req=>({})},sms_list:{args:{page:'',slot:''},call:req=>({msgs:[]})}});
const charge=bus.publish('mu300-charge',{get:{call:req=>({})}});
const test=bus.publish('test',{get:{call:req=>({collects,feeds})},
 light:{args:{on:false},call:req=>{lit=req.args.on;if(lit)bus.event('u30pro.panel.request',{request:'kick'});return {};}}});
loop.run();
'''


@unittest.skipUnless(ucode() and has_modules(ucode()) and os.access(UBUS, os.X_OK) and os.access(UBUSD, os.X_OK),
                     'real ucode/ubus required')
@requires('root', why='ubusd passes events for UID 0 only, as on the device; others need an ACL')
class Dark(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.socket = self.tmp/'ubus.sock'
        self.start([UBUSD, '-s', str(self.socket)])
        self.assertTrue(wait_for(self.socket.exists))
        text = DASH.read_text()

        def part(start, end):
            return text[text.index(start):text.index(end, text.index(start))]
        config = self.tmp/'config'
        config.mkdir()
        for name in ('wireless', 'network'):
            (config/name).write_text('')
        (config/'unisoc_modem').write_text("config core 'main'\n\toption sim_slots '1'\n")
        # the real status(); info() reads the whole machine and is not what this is about
        (self.tmp/'dash.uc').write_text(
            "import * as fs from 'fs';import { cursor } from 'uci';import { connect } from 'ubus';\n"
            + part('function whole(', '\n')+'\n'+part('const ROOT = ', 'function text(')+part('function exists(', '\n')+'\n'
            + part('function with_bus(', '\nexport function info(')
            + "\nexport function info(slot,bus,cfg) {return {modem:{alive:1,data_sim:0},wan:{up:false},wifi:{clients:[]},net:{}};};\n"
            + part('function age(path)', '\nexport function sms_head('))
        (self.tmp/'wifi.uc').write_text('export function status(cfg,bus){return {};};')
        (self.tmp/'carrier.uc').write_text('export function carrier_name(op){return op;};')
        (self.tmp/'traffic.uc').write_text('export function project(){return {};};')
        feed = FEED.read_text()
        for old, new in (("from 'mu300.dash'", "from './dash.uc'"), ("from 'mu300.wifi-native'", "from './wifi.uc'"),
                         ("from 'mu300.carrier'", "from './carrier.uc'"), ("from 'u30pro.traffic-screen'", "from './traffic.uc'"),
                         ('connect(null,3)', f"connect('{self.socket}',3)"), ('config=cursor()', f"config=cursor('{config}')"),
                         ('/run/u30pro-cellular', str(self.tmp/'cellular')), ('15000', '300')):
            self.assertIn(old, feed)
            feed = feed.replace(old, new)
        (self.tmp/'feed.uc').write_text(feed)
        (self.tmp/'server.uc').write_text(SERVER)
        self.root = self.tmp/'root'
        self.cells = self.root/'tmp/unisoc-modem'
        self.cells.mkdir(parents=True)

    def start(self, argv, **env):
        process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, **env})
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def call(self, *args):
        r = subprocess.run([UBUS, '-s', str(self.socket), 'call', *args], capture_output=True, text=True)
        return json.loads(r.stdout or '{}') if r.returncode == 0 else None

    def test_the_modem_is_asked_only_while_the_display_is_lit(self):
        run = [*ucode(), *ucode_paths()[2:]]
        old = time.time()-3600      # the readings from before the dark
        for name in ('cell.json', 'sig.json'):
            (self.cells/name).write_text('{"lte":{"band":3}}')
            os.utime(self.cells/name, (old, old))
        self.start([*run, str(self.tmp/'server.uc')], TEST_UBUS=str(self.socket))
        self.assertTrue(wait_for(lambda: self.call('test', 'get')))
        feeder = self.start([*run, str(self.tmp/'feed.uc')], MU300_DASH_SYSROOT=str(self.root))
        self.assertTrue(wait_for(lambda: self.call('test', 'get')['feeds'] >= 4), 'the screen is still fed')
        self.assertEqual(self.call('test', 'get')['collects'], 0)
        # lit: asked at once, and looked at every second until the modem has answered, for a few rounds
        self.call('test', 'light', '{"on":true}')
        self.assertTrue(wait_for(lambda: self.call('test', 'get')['collects'] == 1, 2))
        before = self.call('test', 'get')['feeds']
        time.sleep(2.5)
        self.assertGreaterEqual(self.call('test', 'get')['feeds'], before+2)
        for name in ('cell.json', 'sig.json'):
            os.utime(self.cells/name)
        time.sleep(1.5)
        before = self.call('test', 'get')['feeds']
        time.sleep(2.2)
        self.assertLessEqual(self.call('test', 'get')['feeds'], before+1, 'fresh: every three seconds')
        self.call('test', 'light', '{"on":false}')
        time.sleep(3.5)
        dark = self.call('test', 'get')
        time.sleep(1.5)
        after = self.call('test', 'get')
        self.assertGreater(after['feeds'], dark['feeds'])
        self.assertEqual(after['collects'], dark['collects'])
        self.assertIsNone(feeder.poll())


if __name__ == '__main__':
    unittest.main()
