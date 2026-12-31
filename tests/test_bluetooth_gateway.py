#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Private D-Bus and local sockets only. Never opens HCI, UART or AT devices."""
import asyncio
import copy
import glob
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

TOP = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
BASE = TOP/'openwrt/overlay/usr/lib/unisoc-bluetooth'
sys.path[:0] = [str(BASE)] + glob.glob(str(BASE/'vendor/*.whl'))
from core import DEFAULT, Invalid, address, atomic_json, decode, hex_bytes, load_config, public_config, uuid, validate
from bluez import ADAPTER, AGENT, BLUEZ, CHAR, DEVICE, MANAGER, PROPS, SERVICE, Bluez, BluezError
from daemon import Gateway
from forward import Forwarder
from serial_bridge import SerialBridge
from hci import H4
import transport
from transport import unblock_adapter
from stream_auth import session
from dbus_next import Message, MessageType, Variant
from dbus_next.aio import MessageBus
from helpers import requires

MAC = '02:11:22:33:44:55'
AD = '/org/bluez/hci0'
DEV = AD+'/dev_'+MAC.replace(':','_')
SVC = DEV+'/service0001'
CHR = SVC+'/char0002'

class ConfigTests(unittest.TestCase):
    def test_defaults_and_secret_preservation(self):
        conf = copy.deepcopy(DEFAULT)
        conf['gateway']['mqtt']['password'] = 'secret'
        conf['gateway']['http']['token'] = 'bearer'
        public = public_config(conf)
        self.assertNotIn('secret', json.dumps(public))
        self.assertNotIn('bearer', json.dumps(public))
        self.assertTrue(public['gateway']['mqtt']['password_set'])
        new = validate({'gateway': {'mqtt': {'password':''}}}, conf)
        self.assertEqual(new['gateway']['mqtt']['password'], 'secret')
        new = validate({'gateway': {'mqtt': {'clear_secret':True}}}, conf)
        self.assertEqual(new['gateway']['mqtt']['password'], '')

    def test_atomic_storage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'config.json'
            atomic_json(path, DEFAULT)
            self.assertEqual(load_config(path), DEFAULT)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.write_text('{')
            with self.assertRaises(ValueError):
                load_config(path)

    def test_sdp_channel_discovery(self):
        raw=b'''Browsing device...\n<record><attribute id="0x0100"><text value="Serial port"/></attribute><attribute id="0x0004"><sequence><sequence><uuid value="0x0003"/><uint8 value="0x02"/></sequence></sequence></attribute></record>'''
        self.assertEqual(SerialBridge.parse_services(raw),[{'name':'Serial port','channel':2}])

    def test_only_selected_hci_soft_block_is_released(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for hci in ('hci0','hci1'):
                entry=root/hci/'rfkill2';entry.mkdir(parents=True)
                for key,value in (('type','bluetooth'),('soft','1'),('hard','0')):(entry/key).write_text(value+'\n')
            unblock_adapter('hci0',root)
            self.assertEqual((root/'hci0/rfkill2/soft').read_text(),'0\n')
            self.assertEqual((root/'hci1/rfkill2/soft').read_text(),'1\n')
            (root/'hci1/rfkill2/hard').write_text('1\n')
            with self.assertRaisesRegex(Invalid,'hard_blocked'):unblock_adapter('hci1',root)
            self.assertEqual((root/'hci1/rfkill2/soft').read_text(),'1\n')

    def board(self, root, soft='1', hard='0', name='bluetooth', index=0):
        entry=Path(root)/('rfkill%d'%index);entry.mkdir()
        for key,value in (('type','bluetooth'),('name',name),('hard',hard),('soft',soft)):(entry/key).write_text(value+'\n')
        return entry/'soft'

    def test_the_boards_power_is_taken_and_given_up_by_its_own_switch(self):
        with tempfile.TemporaryDirectory() as root:
            empty=Path(root)/'empty';empty.mkdir()
            transport.release('mu300-pcie',empty,empty)   # never started, or only a USB adapter is there
            with self.assertRaisesRegex(Invalid,'missing_or_ambiguous'):transport.rfkill_unblock(empty)
            sysfs=Path(root)/'rfkill';sysfs.mkdir()
            soft=self.board(sysfs);usb=self.board(sysfs,'0',name='hci1',index=3)
            transport.rfkill_unblock(sysfs);self.assertEqual(soft.read_text(),'0\n')
            for _ in range(2):transport.release('u30pro-aic-uart',sysfs,empty);self.assertEqual(soft.read_text(),'1\n')
            self.assertEqual(usb.read_text(),'0\n','another adapter is none of its business')
            with self.assertRaisesRegex(Invalid,'unknown_bluetooth_platform'):transport.release('other',sysfs,empty)
            # a driver that refuses: the kernel takes the state back and reports nothing
            with patch.object(Path,'write_text'):
                with self.assertRaisesRegex(Invalid,'power_on_failed'):transport.rfkill_unblock(sysfs)
            soft.write_text('0\n')
            with patch.object(Path,'write_text'):
                with self.assertRaisesRegex(Invalid,'power_off_refused'):transport.release('mu300-pcie',sysfs,empty)
            self.board(sysfs,'0',index=4)
            with self.assertRaisesRegex(Invalid,'missing_or_ambiguous'):transport.release('mu300-pcie',sysfs,empty)

    def test_the_power_stays_until_btattach_has_let_go_of_the_tty(self):
        with tempfile.TemporaryDirectory() as root:
            sysfs,proc=Path(root)/'rfkill',Path(root)/'proc';sysfs.mkdir();proc.mkdir()
            soft=self.board(sysfs,'0')
            for pid,comm,line in ((11,'btattach',b'/usr/bin/btattach\0-B\0/dev/ttyBT0\0-P\0h4\0'),(12,'btattach',b''),
                                  (13,'btattach',b'btattach\0-B\0/dev/ttyUSB0\0'),(14,'sh',b'sh\0/dev/ttyBT0\0'),(16,'x\u6d41\u91cf\u7edf\u8ba1\u811a',b'sh\0')):
                (proc/str(pid)).mkdir();(proc/str(pid)/'comm').write_bytes(comm.encode()[:15]+b'\n');(proc/str(pid)/'cmdline').write_bytes(line)
            (proc/'15').mkdir()   # ended while we looked
            waited=[]
            def wait(pid,seconds):
                self.assertEqual(soft.read_text(),'0\n');waited.append(pid)
            with patch('transport.wait_ended',wait):transport.release('mu300-pcie',sysfs,proc)
            self.assertEqual((sorted(waited),soft.read_text()),([11,12],'1\n'))
            soft.write_text('0\n')
            with patch('transport.wait_ended',side_effect=Invalid('bluetooth_transport_stop_timed_out')):
                with self.assertRaisesRegex(Invalid,'stop_timed_out'):transport.release('mu300-pcie',sysfs,proc)
            self.assertEqual(soft.read_text(),'0\n')

    @unittest.skipUnless(hasattr(os,'pidfd_open'),'process descriptors are Linux')
    def test_waiting_for_a_process_to_end(self):
        child=subprocess.Popen([sys.executable,'-c','input()'],stdin=subprocess.PIPE)
        try:
            with self.assertRaisesRegex(Invalid,'stop_timed_out'):transport.wait_ended(child.pid,.05)
            child.stdin.close()
            transport.wait_ended(child.pid,10)   # also with its parent not looking after it yet
        finally:child.wait()
        transport.wait_ended(child.pid,0)

    @requires('linux', why="the HCI UART opens the controller at Linux's termios.B1500000")
    def test_h4_vendor_command_framing_and_rejection(self):
        import pty
        import threading
        master,slave=pty.openpty()
        received=[]
        def controller():
            for status in (0,0x0c):
                packet=bytearray()
                while len(packet)<4:packet.extend(os.read(master,4-len(packet)))
                while len(packet)<4+packet[3]:packet.extend(os.read(master,4+packet[3]-len(packet)))
                received.append(bytes(packet))
                os.write(master,b'\x04\x0e\x04\x01'+packet[1:3]+bytes([status]))
        transport=H4(os.ttyname(slave),1500000)
        worker=threading.Thread(target=controller,daemon=True);worker.start()
        try:
            transport.command(0xfc70,b'\x55\x44\x33\x22\x11\x02')
            with self.assertRaisesRegex(Invalid,'rejected'):transport.command(0xfc70,b'\x00'*6)
            worker.join(2)
            self.assertEqual(received[0],b'\x01\x70\xfc\x06\x55\x44\x33\x22\x11\x02')
            self.assertFalse(worker.is_alive())
        finally:transport.close();os.close(master);os.close(slave)

    def test_retired_cgi_returns_promptly_without_an_event_stream(self):
        path=TOP/'openwrt/overlay/www/cgi-bin/unisoc-bluetooth-events'
        for cookie in ('','sysauth_http=not_a_valid_session'):
            result=subprocess.run(['sh',str(path)],env=dict(os.environ,HTTP_COOKIE=cookie),capture_output=True,text=True,timeout=3,check=True)
            self.assertIn('410 Gone',result.stdout)
            self.assertNotIn('text/event-stream',result.stdout)

    def test_sse_accepts_session_body_without_out_of_path_cookie(self):
        import io
        sid='1'*32;data=json.dumps({'session':sid}).encode()
        env={'REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(data))}
        self.assertEqual(session(env,io.BytesIO(data)),sid)
        with self.assertRaises(ValueError):session(dict(env,CONTENT_TYPE='text/plain'),io.BytesIO(data))
        with self.assertRaises(ValueError):session(dict(env,CONTENT_LENGTH='2048'),io.BytesIO(data))
        with self.assertRaises(ValueError):session(dict(env,CONTENT_LENGTH='2'),io.BytesIO(b'{}'))

    def test_validation(self):
        for item in ({'adapter':'hci0; reboot'}, {'autostart':1}, {'gateway':{'enabled':'true'}},
                     {'gateway':{'http':{'url':'file:///etc/shadow'}}},
                     {'gateway':{'http':{'url':'https://user:pass@localhost/'}}},
                     {'gateway':{'mqtt':{'topic':'bad/+'}}},
                     {'gateway':{'mqtt':{'host':'broker\nreboot'}}},
                     {'gateway':{'serial':[{'device':MAC,'bind':'0.0.0.0','port':1025}]}},
                     {'gateway':{'serial':[{'device':MAC,'bind':'8.8.8.8','port':1025}]}},
                     {'gateway':{'subscriptions':[{'device':MAC,'service':'180f','characteristic':'2a19','codec':'eval'}]}}):
            with self.subTest(item=item), self.assertRaises(Invalid):
                validate(item)
        self.assertEqual(uuid('180f'), '0000180f-0000-1000-8000-00805f9b34fb')
        self.assertEqual(decode(bytes.fromhex('80ff'),'i16le'), -128)
        with self.assertRaises(Invalid): decode(b'','u8')
        with self.assertRaises(Invalid): hex_bytes('gg')
        with self.assertRaises(Invalid): address('00:11')

    def test_stage_and_permissions(self):
        spec=importlib.util.spec_from_file_location('stage_bt',TOP/'tools/stage-bluetooth.py')
        module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for name in ('usr/bin/bluetoothd','usr/bin/rfcomm','usr/bin/btattach','usr/bin/sdptool','usr/bin/python3',
                         'usr/bin/ucode','usr/lib/ucode/socket.so','usr/lib/uhttpd_ubus.so'):
                path=root/name; path.parent.mkdir(parents=True,exist_ok=True); path.touch()
            for name,number in (('dbus',60),('bluetoothd',62)):
                path=root/'etc/init.d'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('START='+str(number)+'\n')
            path=root/'etc/bluetooth/main.conf';path.parent.mkdir(parents=True);path.write_text('[Policy]\nAutoEnable=true\n')
            import runpy,hashlib
            artifacts=root/'decoder-input';artifacts.mkdir()
            binary=b'\x7fELF\x02\x01'+b'\0'*12+(183).to_bytes(2,'little')
            (artifacts/'unisoc-ble-decode').write_bytes(binary);(artifacts/'SOURCE.tar.gz').write_bytes(b'test-source')
            fingerprint=runpy.run_path(str(TOP/'tools/ble-decoder/build.py'))['fingerprint']()
            (artifacts/'BUILD.json').write_text(json.dumps({'source_fingerprint':fingerprint,'sha256':hashlib.sha256(binary).hexdigest(),
                'source_archive_sha256':hashlib.sha256(b'test-source').hexdigest()}))
            module.stage(root,'mu300-pcie',decoder_artifacts=artifacts)
            module.stage(root,'mu300-pcie',decoder_artifacts=artifacts)
            self.assertEqual((root/'etc/rc.d/S65unisoc-bluetooth').readlink(),Path('../init.d/unisoc-bluetooth'))
            self.assertNotIn('true',path.read_text())
            self.assertEqual((root/'usr/libexec/rpcd/unisoc-bluetooth').stat().st_mode&0o777,0o755)
            self.assertIn('/etc/bluetooth/',(root/'lib/upgrade/keep.d/unisoc-bluetooth').read_text())
            self.assertTrue((root/'usr/lib/unisoc-bluetooth/events.uc').is_file())
            self.assertIn('events.uc',(root/'etc/init.d/unisoc-bluetooth').read_text())
            self.assertTrue((root/'usr/bin/unisoc-ble-decode').is_file())
            self.assertTrue((root/'usr/share/unisoc-bluetooth/decoder-source.tar.gz').is_file())
        acl=json.loads((TOP/'openwrt/overlay/usr/share/rpcd/acl.d/unisoc-bluetooth.json').read_text())['luci-app-unisoc-bluetooth']
        self.assertEqual(acl['read']['ubus']['unisoc-bluetooth'],['status','gatt_list','templates','advertising_list'])
        self.assertNotIn('backup',acl['read']['ubus']['unisoc-bluetooth'])
        self.assertIn('backup',acl['write']['ubus']['unisoc-bluetooth'])
        for method in ('advertising_save','advertising_delete','advertising_start','advertising_stop'):
            self.assertIn(method,acl['write']['ubus']['unisoc-bluetooth'])
            self.assertNotIn(method,acl['read']['ubus']['unisoc-bluetooth'])
        self.assertNotIn('file',acl['read'])

class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.events=[]

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_power_status_tracks_initialization_and_actual_controller_state(self):
        gateway=Gateway(str(Path(self.tmp.name)/'conf'))
        self.assertEqual(gateway.status()['power_state'],'off')
        # A failed pairing attempt must not turn a disabled radio into a power failure.
        gateway.jobs={'1':{'id':'1','state':'failed','error':'org.bluez.Error.ConnectionAttemptFailed'}}
        self.assertEqual(gateway.status()['power_state'],'off')
        available=asyncio.Event()
        async def configure():
            await available.wait()
            gateway.bluez.objects={AD:{ADAPTER:{'Powered':True}}}
            gateway.bluez.select('hci0')
        gateway.transport=AsyncMock(side_effect=configure);gateway.release=AsyncMock(return_value=False)
        gateway.activate=AsyncMock()
        task=asyncio.create_task(gateway.power_on())
        await asyncio.sleep(0)
        self.assertEqual(gateway.status()['power_state'],'starting')
        self.assertEqual(gateway.events[-1]['type'],'status')
        available.set();await task
        self.assertEqual(gateway.status()['power_state'],'on')
        gateway.bluez.objects={}
        self.assertEqual(gateway.status()['power_state'],'unavailable')
        gateway.transport=AsyncMock(side_effect=Invalid('bluetooth_transport_start_failed'))
        with self.assertRaisesRegex(Invalid,'bluetooth_transport_start_failed'):
            await gateway.power_on()
        self.assertEqual(gateway.status()['power_state'],'failed')
        # Explicit power-off clears the failed activation state, without enabling anything.
        gateway.bluez.objects={AD:{ADAPTER:{'Powered':False}}}
        gateway.bluez.power=AsyncMock();gateway.release=AsyncMock(return_value=False)
        result=await gateway.dispatch({'action':'power','enabled':False})
        self.assertEqual(result['power_state'],'off')
        gateway.bluez.power.assert_awaited_once_with(False)
        self.assertFalse(gateway.desired_on)
        self.assertFalse(load_config(gateway.config_path)['autostart'])
        gateway.catalog.close()

    async def test_autostart_failure_is_reported_without_changing_the_preference(self):
        gateway=Gateway(str(Path(self.tmp.name)/'conf'))
        gateway.config['autostart']=True
        gateway.bluez.start=AsyncMock();gateway.release=AsyncMock(return_value=False)
        gateway.transport=AsyncMock(side_effect=Invalid('bluetooth_transport_start_failed'))
        await gateway.initialize()
        self.assertEqual(gateway.status()['power_state'],'failed')
        self.assertEqual(gateway.status()['error'],'bluetooth_activation_failed')
        self.assertTrue(gateway.config['autostart'])
        # If only a gateway feature fails but the adapter is powered, report its real state.
        gateway.bluez.objects={AD:{ADAPTER:{'Powered':True}}};gateway.bluez.select('hci0')
        self.assertEqual(gateway.status()['power_state'],'on')
        gateway.catalog.close()

    async def test_advertisement_fields_refresh_without_commands_or_stale_timestamps(self):
        blue=Bluez(lambda k,d:self.events.append((k,d)))
        blue.objects={AD:{ADAPTER:{}},DEV:{DEVICE:{'Address':MAC,'AddressType':'random'}}};blue.select('hci0')
        blue.call=AsyncMock()
        change={'ManufacturerData':Variant('a{qv}',{911:Variant('ay',b'\x01\x02\xff')}),
                'ServiceData':Variant('a{sv}',{uuid('180f'):Variant('ay',b'\x64')}),
                'AdvertisingData':Variant('a{yv}',{0x26:Variant('ay',b'\x01')}),
                'AdvertisingFlags':Variant('ay',b'\x06'),'TxPower':Variant('n',0),'RSSI':Variant('n',-52)}
        blue.signal(Message.new_signal(DEV,PROPS,'PropertiesChanged','sa{sv}as',[DEVICE,change,[]]))
        d=blue.snapshot()['devices'][0]
        self.assertEqual(d['ManufacturerData'],{'911':'0102ff'});self.assertEqual(d['AdvertisingData'],{'38':'01'})
        self.assertEqual(d['AdvertisingFlags'],'06');self.assertEqual(d['TxPower'],0)
        self.assertGreater(d['LastAdvertisement'],0)
        stamp=d['LastAdvertisement'];blue._changed(DEV,{'Connected'})
        self.assertEqual(blue.snapshot()['devices'][0]['LastAdvertisement'],stamp)
        blue.call.assert_not_awaited()
        blue.signal(Message.new_signal('/',MANAGER,'InterfacesRemoved','oas',[DEV,[DEVICE]]))
        self.assertNotIn(DEV,blue.last_advertisement)

    async def test_event_cursor_restart_and_secret_filter(self):
        gateway=Gateway(str(Path(self.tmp.name)/'conf'))
        gateway.emit('device',{'Address':MAC,'RSSI':-30})
        reply=await gateway.dispatch({'action':'events','after':999,'event_id':'old','wait':0})
        self.assertEqual(len([e for e in reply['events'] if e['type']=='device']),1)
        self.assertEqual(reply['event_id'],gateway.event_id)
        cursor=gateway.sequence
        waiter=asyncio.create_task(gateway.dispatch({'action':'events','after':cursor,'event_id':gateway.event_id,'wait':1}))
        await asyncio.sleep(.01);gateway.emit('device',{'Address':MAC,'RSSI':-35})
        self.assertEqual((await waiter)['sequence'],cursor+1)
        gateway.catalog.close()
        with self.assertRaises(Invalid): await gateway.dispatch({'action':'power','enabled':'off'})

    async def test_manual_mode_alias_save_does_not_enable_radio(self):
        gateway=Gateway(str(Path(self.tmp.name)/'conf'))
        gateway.bluez.objects={AD:{ADAPTER:{'Address':MAC,'Powered':False}}}
        gateway.bluez.select('hci0')
        gateway.bluez.set_property=AsyncMock()
        gateway.bluez.power=AsyncMock()
        result=await gateway.reconfigure({'alias':'Living room gateway'})
        self.assertTrue(result['ok'])
        gateway.bluez.set_property.assert_awaited_once_with(AD,ADAPTER,'Alias','s','Living room gateway')
        gateway.bluez.power.assert_not_awaited()
        self.assertFalse(load_config(gateway.config_path)['autostart'])

    async def test_existing_adapter_does_not_start_another_transport(self):
        gateway=Gateway(str(Path(self.tmp.name)/'conf'))
        gateway.bluez.objects={AD:{ADAPTER:{'Address':MAC,'Powered':False}}}
        with patch('asyncio.create_subprocess_exec',new_callable=AsyncMock) as process:
            await gateway.transport()
            process.assert_not_awaited()
        self.assertEqual(gateway.bluez.adapter,'hci0')

    async def test_power_busy_requires_actual_state_confirmation(self):
        blue=Bluez(lambda *_:None)
        blue.objects={AD:{ADAPTER:{'Powered':False}}};blue.select('hci0')
        blue.set_property=AsyncMock(side_effect=BluezError(BLUEZ+'.Error.Busy'))
        pending=asyncio.create_task(blue.power(True,timeout=.2))
        await asyncio.sleep(.01)
        self.assertFalse(pending.done())
        blue.signal(Message.new_signal(AD,PROPS,'PropertiesChanged','sa{sv}as',[ADAPTER,{'Powered':Variant('b',True)},[]]))
        await pending
        blue.set_property.assert_awaited_once()
        blue.objects[AD][ADAPTER]['Powered']=False
        with self.assertRaisesRegex(Invalid,'transition_timed_out'):
            await blue.power(True,timeout=.01)

    async def test_bounded_independent_forwarding(self):
        forward=Forwarder();forward.config=copy.deepcopy(DEFAULT['gateway']);forward.config['enabled']=True
        forward.config['policy'].update(min_interval=0,change_only=False)
        forward.queues={'http':asyncio.Queue(128),'mqtt':asyncio.Queue(128)}
        for i in range(150):forward.push({'type':'device','data':{'Address':MAC,'RSSI':-i}})
        self.assertEqual(forward.state['dropped'],44)
        self.assertEqual(forward.queues['http'].qsize(),128)
        forward.config['devices']=['02:00:00:00:00:01']
        forward.push({'type':'device','data':{'Address':MAC}})
        self.assertEqual(forward.state['dropped'],44)
        self.assertEqual(forward.sensor({'type':'device','data':{'Address':MAC,'RSSI':-42}})[2],-42)

    async def test_mqtt_and_http_real_local_delivery(self):
        received=[]
        async def broker(reader, writer):
            try:
                while True:
                    kind=(await reader.readexactly(1))[0]
                    size,shift=0,0
                    while True:
                        byte=(await reader.readexactly(1))[0];size+=(byte&127)<<shift;shift+=7
                        if not byte&128:break
                    payload=await reader.readexactly(size)
                    if kind>>4==1:writer.write(b'\x20\x02\x00\x00');await writer.drain()
                    elif kind>>4==8:writer.write(b'\x90\x03'+payload[:2]+b'\x00');await writer.drain()
                    elif kind>>4==3:
                        length=int.from_bytes(payload[:2],'big')
                        body=payload[2+length:].decode()
                        try:body=json.loads(body)
                        except ValueError:pass
                        received.append(('mqtt',payload[2:2+length].decode(),body))
                    elif kind>>4==12:writer.write(b'\xd0\x00');await writer.drain()
                    elif kind>>4==14:break
            except asyncio.IncompleteReadError:pass
            finally:writer.close();await writer.wait_closed()
        async def webhook(reader,writer):
            headers=await reader.readuntil(b'\r\n\r\n')
            length=int(next(x.split(b':',1)[1] for x in headers.split(b'\r\n') if x.lower().startswith(b'content-length:')))
            received.append(('http',headers,json.loads(await reader.readexactly(length))))
            writer.write(b'HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n');await writer.drain();writer.close();await writer.wait_closed()
        mqtt=await asyncio.start_server(broker,'127.0.0.1',0)
        http=await asyncio.start_server(webhook,'127.0.0.1',0)
        config=copy.deepcopy(DEFAULT['gateway']);config['enabled']=True
        config['mqtt'].update(enabled=True,host='127.0.0.1',port=mqtt.sockets[0].getsockname()[1],ha_discovery=True)
        config['http'].update(enabled=True,url='http://127.0.0.1:'+str(http.sockets[0].getsockname()[1])+'/',token='local-test-token')
        forward=Forwarder()
        try:
            await forward.configure(config)
            forward.push({'seq':1,'time':1,'type':'device','data':{'Address':MAC,'RSSI':-40}})
            # The broker and the webhook are separate connections: wait for each kind the assertions read,
            # not for a count the MQTT messages alone can reach first.
            webhook_seen=lambda:any(x[0]=='http' for x in received)
            event_seen=lambda:any(x[0]=='mqtt' and x[1].endswith('/events') for x in received)
            discovery_seen=lambda:any(x[0]=='mqtt' and x[1].startswith('homeassistant/sensor/') for x in received)
            async def deliveries():
                while not (webhook_seen() and event_seen() and discovery_seen()):await asyncio.sleep(.01)
            await asyncio.wait_for(deliveries(),4)
            self.assertTrue(any(x[0]=='http' and b'Authorization: Bearer local-test-token' in x[1] for x in received))
            self.assertTrue(any(x[0]=='mqtt' and x[1].endswith('/events') and x[2]['data']['RSSI']==-40 for x in received))
            self.assertTrue(discovery_seen())
            self.assertEqual(forward.state['errors'],0)
        finally:
            await forward.close();mqtt.close();http.close();await mqtt.wait_closed();await http.wait_closed()

    async def test_serial_raw_bytes_use_event_reader(self):
        import pty
        import tty
        master,slave=pty.openpty();tty.setraw(slave);os.set_blocking(slave,False);os.set_blocking(master,False)
        serial=SerialBridge(lambda k,v:self.events.append((k,v)))
        link={'state':'connected','fd':slave,'client':None,'write_lock':asyncio.Lock()}
        serial.links[MAC]=link
        loop=asyncio.get_running_loop();loop.add_reader(slave,serial.received,MAC,link)
        try:
            os.write(master,b'\x00\xffabc')
            for _ in range(20):
                if self.events:break
                await asyncio.sleep(.01)
            self.assertEqual(self.events[0],('serial',{'address':MAC,'hex':'00ff616263'}))
            await serial.write(MAC,'1234ff')
            await asyncio.sleep(.01)
            self.assertEqual(os.read(master,512),b'\x12\x34\xff')
            with self.assertRaises(Invalid):await serial.write('02:00:00:00:00:01','12')
        finally:
            loop.remove_reader(slave);os.close(master);os.close(slave)

    @requires('dbus-daemon', why='a private D-Bus session bus')
    async def test_private_bluez_bus_pair_gatt_and_scan_lifetime(self):
        process=await asyncio.create_subprocess_exec('dbus-daemon','--session','--nofork','--print-address=1',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        bus_address=(await process.stdout.readline()).decode().strip()
        old=os.environ.get('DBUS_SYSTEM_BUS_ADDRESS');os.environ['DBUS_SYSTEM_BUS_ADDRESS']=bus_address
        fake=await MessageBus(bus_address=bus_address).connect()
        await fake.request_name(BLUEZ)
        objects={AD:{ADAPTER:{'Address':Variant('s',MAC),'Powered':Variant('b',True)}},
                 DEV:{DEVICE:{'Address':Variant('s',MAC),'Connected':Variant('b',True),'ServicesResolved':Variant('b',True)}},
                 SVC:{SERVICE:{'UUID':Variant('s',uuid('180f')),'Device':Variant('o',DEV)}},
                 CHR:{CHAR:{'UUID':Variant('s',uuid('2a19')),'Service':Variant('o',SVC),'Flags':Variant('as',['read','write','notify'])}}}
        calls=[];agent={}
        async def pair(message):
            answer=await fake.call(Message(destination=agent['sender'],path=AGENT,interface=BLUEZ+'.Agent1',member='RequestConfirmation',signature='ou',body=[DEV,123456]))
            fake.send(Message.new_method_return(message) if answer.message_type!=MessageType.ERROR else Message.new_error(message,answer.error_name,'rejected'))
        def handler(message):
            if message.message_type!=MessageType.METHOD_CALL:return
            calls.append((message.member,message.body))
            if message.member=='GetManagedObjects':return Message.new_method_return(message,'a{oa{sa{sv}}}',[objects])
            if message.member=='RegisterAgent':agent['sender']=message.sender
            if message.member=='Pair':asyncio.create_task(pair(message));return True
            if message.member=='ReadValue':return Message.new_method_return(message,'ay',[b'\x63'])
            return Message.new_method_return(message)
        fake.add_message_handler(handler)
        blue=Bluez(lambda k,v:self.events.append((k,v)))
        try:
            await blue.start();blue.select('hci0');await blue.refresh()
            self.assertEqual(sum(c[0]=='RegisterAgent' for c in calls),1)
            self.assertEqual((await blue.read(MAC,'180f','2a19'))['hex'],'63')
            await blue.write(MAC,'180f','2a19','01')
            await blue.notify(MAC,'180f','2a19',True);await blue.notify(MAC,'180f','2a19',True)
            self.assertEqual(sum(c[0]=='StartNotify' for c in calls),1)
            fake.send(Message.new_signal(CHR,PROPS,'PropertiesChanged','sa{sv}as',[CHAR,{'Value':Variant('ay',b'\x64')},[]]))
            await asyncio.sleep(.02)
            self.assertIn(('gatt',{'address':MAC,'path':CHR,'service':uuid('180f'),'characteristic':uuid('2a19'),'hex':'64'}),self.events)
            pairing=asyncio.create_task(blue.device_action(MAC,'pair'))
            for _ in range(100):
                if blue.pending:break
                await asyncio.sleep(.01)
            self.assertTrue(blue.pending)
            gateway=Gateway(str(Path(self.tmp.name)/'pair-conf'));gateway.bluez=blue
            token=next(iter(blue.pending))
            self.assertEqual(await gateway.dispatch({'action':'pair_reply','id':token,'accept':True}),{'ok':True})
            await pairing
            self.assertFalse(blue.pending)
            with self.assertRaisesRegex(Invalid,'pairing_request_expired'):
                await gateway.dispatch({'action':'pair_reply','id':token,'accept':True})
            await blue.scan('le',0)
            generation=blue.scan_generation
            await blue.scan('bredr',0)
            await blue._stop_scan_later(AD,0,generation)
            self.assertIn(AD,blue.discovery)
            await blue.stop_scan()
            count=len(calls);await asyncio.sleep(.05);self.assertEqual(len(calls),count)
        finally:
            if blue.bus:blue.bus.disconnect()
            fake.disconnect();process.terminate();await process.wait()
            if old is None:os.environ.pop('DBUS_SYSTEM_BUS_ADDRESS',None)
            else:os.environ['DBUS_SYSTEM_BUS_ADDRESS']=old

class Board(unittest.IsolatedAsyncioTestCase):
    """A gateway with the board's controller: BlueZ, procd and the rfkill switch are stand-ins."""
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.gateway=g=Gateway(str(Path(self.tmp.name)/'conf'))
        self.number=0;self.calls=[];self.running=self.chip=False;self.stuck=False   # chip: Bluetooth's share of its power
        g.starting=False
        g.transport_service=self.service
        g.attached=lambda:{a['id'] for a in g.bluez.snapshot()['adapters']}&{self.path[11:]}
        self.note=Path(self.tmp.name)/'chip-reset'
        note=patch('daemon.CHIP_RESET',str(self.note));note.start();self.addCleanup(note.stop)
        release=patch('daemon.release',self.release);release.start();self.addCleanup(release.stop)
        g.activate=AsyncMock(side_effect=self.activated)
        g.bluez.power=AsyncMock(side_effect=self.powered)

    async def asyncTearDown(self):
        self.gateway.catalog.close()
        self.tmp.cleanup()

    @property
    def path(self):return '/org/bluez/hci%d'%self.number

    def changed(self, props):
        self.gateway.bluez.signal(Message.new_signal(self.path,PROPS,'PropertiesChanged','sa{sv}as',
                                                     [ADAPTER,{k:Variant('b',v) for k,v in props.items()},[]]))

    def release(self):
        self.assertFalse(self.running,'the power goes under an open tty')
        self.assertNotIn(ADAPTER,self.gateway.bluez.objects.get(self.path,{}))
        self.chip=False

    def powered(self, on):
        path=self.gateway.bluez.adapter_path()   # it has to be there
        if path==self.path:self.changed({'Powered':on})
        else:self.gateway.bluez.objects[path][ADAPTER]['Powered']=on

    def activated(self):
        self.powered(True);self.gateway.error=''

    async def service(self, action):
        """procd's: "stop" returns before btattach has ended, "start" before the HCI is there; BlueZ tells later."""
        if action=='running':return 0 if self.running else 1
        self.calls.append(action)
        later=asyncio.get_running_loop().call_later
        if action=='stop':
            self.running=False
            if not self.stuck:later(.02,self.gateway.bluez.signal,Message.new_signal('/',MANAGER,'InterfacesRemoved','oas',[self.path,[ADAPTER,'org.bluez.LEAdvertisingManager1']]))
        else:
            self.running=self.chip=True
            later(.02,self.gateway.bluez.signal,Message.new_signal('/',MANAGER,'InterfacesAdded','oa{sa{sv}}',[self.path,{ADAPTER:{'Powered':Variant('b',False)}}]))
        return 0

    async def switch_on(self):
        self.gateway.job(self.gateway.power_on())
        await self.settled()
        self.assertEqual(self.gateway.status()['power_state'],'on')
        self.assertEqual(self.calls,['start']);self.calls.clear()

    async def reset(self):
        self.note.touch()
        self.assertEqual(await self.gateway.dispatch({'action':'chip_reset'}),{'ok':True})
        self.assertIsNotNone(self.gateway.reset_task)
        while self.gateway.reset_task:await asyncio.sleep(.01)
        self.assertFalse(self.note.exists())

    async def switch_off(self):
        return await self.gateway.dispatch({'action':'power','enabled':False})

    async def settled(self):
        async def done():
            while any(j['state']=='running' for j in self.gateway.jobs.values()):await asyncio.sleep(.005)
        await asyncio.wait_for(done(),5)

    @staticmethod
    def at_once(real, *limits):
        return lambda awaitable,timeout:real(awaitable,.05 if timeout in limits else timeout)

class PowerTests(Board):
    """Switching off gives up Bluetooth's share of the chip's power. Up to fusion-1.3.7 the chip kept it until the
    device was started again, also with the hotspot asleep."""
    async def test_off_takes_the_controller_and_then_the_power_and_on_starts_anew(self):
        await self.switch_on()
        g=self.gateway;order=[]
        g.bluez.power.side_effect=lambda on:(order.append(list(self.calls)),self.powered(on))
        self.assertEqual((await self.switch_off())['power_state'],'off')
        self.assertEqual(order,[[]],'BlueZ says goodbye to the connected devices first')
        self.assertEqual((self.calls,self.chip,g.status()['adapters']),(['stop'],False,[]))
        # again, from another tab: nothing to do and no error
        self.assertEqual((await self.switch_off())['error'],'')
        self.assertEqual(self.calls,['stop'])
        await self.gateway.dispatch({'action':'chip_reset'})
        while g.reset_task:await asyncio.sleep(.01)
        self.assertEqual((self.calls,g.status()['power_state']),(['stop'],'off'))
        self.calls.clear();await self.switch_on();self.assertTrue(self.chip)

    async def test_a_controller_that_answers_nothing_is_switched_off_too(self):
        g=self.gateway
        async def refuses(*_):raise BluezError(BLUEZ+'.Error.Failed')
        async def silent(*_):await asyncio.Event().wait()
        for dead in (refuses,silent):
            await self.switch_on()
            g.bluez.discovery.add(AD);g.advertising.active={'one':{'state':'active','object':SimpleNamespace(record={'id':'one','timeout':0}),
                'path':'/one','manager':AD,'bus':Mock()}};g.bluez.objects[AD]['org.bluez.LEAdvertisingManager1']={}
            with patch.object(g.bluez,'power',dead),patch.object(g.bluez,'call',dead),patch('asyncio.wait_for',self.at_once(asyncio.wait_for,3,6)):
                off=asyncio.create_task(self.switch_off());await asyncio.wait([off],timeout=5)
            self.assertEqual((off.result()['power_state'],self.calls,self.chip),('off',['stop'],False))
            self.assertFalse(g.advertising.active or g.bluez.discovery);self.calls.clear()

    async def test_a_controller_that_will_not_go_keeps_the_power(self):
        await self.switch_on()
        self.stuck=True
        for limit in (10,3):   # procd has given up on it the second time, and it is still there
            log=io.StringIO()
            with patch('asyncio.wait_for',self.at_once(asyncio.wait_for,limit)),patch('sys.stderr',log):
                off=asyncio.create_task(self.switch_off());await asyncio.wait([off],timeout=2)   # the page waits 20 s in all
            self.assertEqual((off.result()['power_state'],self.chip,self.gateway.powered()),('off',True,False))
            self.assertIn('bluetooth_transport_stop_timed_out',log.getvalue())

    async def test_off_during_a_start_waits_for_it(self):
        g=self.gateway;activate=g.activate.side_effect;slow=asyncio.Event()
        async def later():
            await slow.wait();activate()
        g.activate.side_effect=later
        g.job(g.power_on())
        while not g.activate.await_count:await asyncio.sleep(.005)
        self.assertEqual((await asyncio.wait_for(self.switch_off(),2))['power_state'],'starting')
        self.assertTrue(self.chip);self.assertEqual(self.calls,['start'])
        slow.set();await self.settled()
        self.assertEqual((g.status()['power_state'],self.calls,self.chip,g.desired_on,g.wanted),('off',['start','stop'],False,False,False))
        self.assertEqual([j['state'] for j in g.jobs.values()],['done'])
        g.activate.side_effect=activate;self.calls.clear();await self.switch_on()

    async def test_on_and_off_that_waited_together(self):
        g=self.gateway
        async with g.lock:
            asked=[asyncio.create_task(g.dispatch({'action':'power','enabled':on})) for on in (True,False)]
            await asyncio.sleep(.01)
        await asyncio.gather(*asked);await self.settled()
        self.assertEqual((g.status()['power_state'],self.calls,self.chip,g.desired_on,g.off_asked),('off',['start','stop'],False,False,False))

    async def test_presses_during_a_start_that_is_no_job_end_as_the_last_one_says(self):
        g=self.gateway;activate=g.activate.side_effect;g.config['autostart']=True;g.bluez.start=AsyncMock()
        for presses in ((True,False),(False,True,False),(False,True),(True,False,True)):
            with self.subTest(presses):
                slow=asyncio.Event();self.calls.clear();g.activate.reset_mock()
                async def later():
                    await slow.wait();activate()
                g.activate.side_effect=later
                start=asyncio.create_task(g.initialize())
                while not g.activate.await_count:await asyncio.sleep(.005)
                asked=[]
                for on in presses:
                    asked.append(asyncio.create_task(g.dispatch({'action':'power','enabled':on})));await asyncio.sleep(.005)
                slow.set();await asyncio.gather(start,*asked,return_exceptions=True);await self.settled()
                self.assertEqual((g.status()['power_state'],self.chip,g.wanted,g.off_asked),
                                 ('on' if presses[-1] else 'off',presses[-1],presses[-1],False))
                await self.switch_off()

    async def test_a_broadcast_that_will_not_stop_does_not_leave_the_start_open(self):
        g=self.gateway;again=[]
        async def close():
            again.append(g.off_later())   # pressed once more, in the middle of it
            raise asyncio.TimeoutError
        def pressed():
            self.activated();g.advertising.close=close;g.off_later()
        activate=g.activate.side_effect;g.activate.side_effect=pressed
        g.job(g.power_on());await self.settled()
        self.assertEqual(again,[False])
        self.assertEqual((g.status()['power_state'],g.off_asked,self.chip),('off',False,False))
        del g.advertising.close;g.activate.side_effect=activate;self.calls.clear();await self.switch_on()

    async def test_a_start_that_fails_gives_the_power_back(self):
        g=self.gateway;activate=g.activate.side_effect
        g.activate.side_effect=Invalid('bluetooth_power_transition_timed_out')
        g.job(g.power_on());await self.settled()
        self.assertEqual((g.status()['power_state'],self.calls,self.chip),('failed',['start','stop'],False))
        # "off" while it does so is not kept for the next start
        self.calls.clear();stop=self.gateway.transport_service
        async def pressed(action):
            if action=='stop':await self.switch_off()
            return await stop(action)
        g.transport_service=pressed
        g.job(g.power_on());await self.settled()
        self.assertEqual((g.status()['power_state'],self.chip,g.off_asked),('off',False,False))
        g.transport_service=stop;g.activate.side_effect=activate;self.calls.clear();await self.switch_on()

    async def test_a_service_that_fails_does_not_take_a_working_controller_away(self):
        g=self.gateway
        def proxy_failed():
            self.activated();raise Invalid('bluetooth_proxy_start_failed')
        g.activate.side_effect=proxy_failed
        g.job(g.power_on());await self.settled()
        self.assertEqual((g.status()['power_state'],self.calls,self.chip),('on',['start'],True))

    async def test_automatic_beside_a_usb_adapter_stays_with_the_board(self):
        await self.switch_on()
        g=self.gateway;usb='/org/bluez/hci1'
        g.bluez.objects[usb]={ADAPTER:{'Powered':False}}
        await self.switch_off();self.calls.clear();await self.switch_on()
        self.assertEqual((g.bluez.adapter,self.chip,g.bluez.objects[usb][ADAPTER]['Powered']),('hci0',True,False))
        # unless the user chooses the other one meanwhile
        await self.switch_off();self.calls.clear()
        g.bluez.set_property=AsyncMock();await g.dispatch({'action':'save','config':{'adapter':'hci1'}})
        g.job(g.power_on());await self.settled()
        self.assertEqual((g.bluez.adapter,self.calls,g.status()['power_state']),('hci1',[],'on'))

    async def test_a_usb_adapter_that_took_the_boards_number(self):
        for name in ('','hci0'):
            with self.subTest(name):
                g=self.gateway;g.config['adapter']=name
                await self.switch_on();await self.switch_off();self.calls.clear()
                self.assertEqual(g.status()['board'],'hci0')
                usb=AD;self.number=1
                g.bluez.objects[usb]={ADAPTER:{'Powered':False}}
                self.assertEqual((g.status()['board'],g.status()['power_state'],g.present()),('hci1','off',False))
                await self.switch_on()
                self.assertEqual((g.bluez.adapter,g.bluez.objects[usb][ADAPTER]['Powered']),('hci1',False))
                g.bluez.set_property=AsyncMock();await g.dispatch({'action':'save','config':{'alias':'Name'}})
                self.assertEqual((g.bluez.adapter,g.status()['power_state']),('hci1','on'))
                await g.ready();self.assertEqual(g.bluez.adapter,'hci1')
                await self.switch_off();self.assertFalse(self.chip)
                del g.bluez.objects[usb];self.number=0;self.calls.clear();g.on_board=False

    async def test_the_board_can_be_chosen_while_it_is_away(self):
        g=self.gateway;usb='/org/bluez/hci1'
        await self.switch_on();g.bluez.objects[usb]={ADAPTER:{'Powered':False}};g.bluez.set_property=AsyncMock()
        # another one is chosen: the board was switched on by us, so it goes off with that
        self.calls.clear();result=await g.dispatch({'action':'save','config':{'adapter':'hci1'}})
        self.assertEqual((result['adapter'],result['power_state'],self.calls,self.chip,g.desired_on),('hci1','off',['stop'],False,False))
        g.job(g.power_on());await self.settled()
        self.assertEqual((g.status()['power_state'],g.bluez.adapter,self.chip),('on','hci1',False))
        await self.switch_off();self.assertEqual(self.calls,['stop'])
        # and back: the other one goes off in the same way
        g.job(g.power_on());await self.settled();self.assertTrue(g.bluez.objects[usb][ADAPTER]['Powered'])
        result=await g.dispatch({'action':'save','config':{'adapter':g.status()['board']}});self.calls.clear()
        self.assertEqual((result['power_state'],result['error'],g.bluez.objects[usb][ADAPTER]['Powered']),('off','',False))
        await self.switch_on()
        self.assertEqual((g.bluez.adapter,g.bluez.objects[usb][ADAPTER]['Powered']),('hci0',False))
        # "automatic" means the one in use
        self.calls.clear();await g.dispatch({'action':'save','config':{'adapter':''}})
        self.assertEqual((g.bluez.adapter,g.status()['power_state'],self.calls),('hci0','on',[]))

    async def test_an_adapter_whose_service_failed_goes_off_with_the_change_too(self):
        g=self.gateway;usb='/org/bluez/hci1';activate=g.activate.side_effect
        def proxy_failed():
            activate();raise Invalid('bluetooth_proxy_start_failed')
        g.activate.side_effect=proxy_failed;g.job(g.power_on());await self.settled()
        self.assertEqual((g.status()['power_state'],g.desired_on),('on',False))
        g.bluez.objects[usb]={ADAPTER:{'Powered':False}};g.bluez.set_property=AsyncMock()
        g.proxy=Mock(close=AsyncMock(),snapshot=lambda:{})
        result=await g.dispatch({'action':'save','config':{'adapter':'hci1'}})
        self.assertEqual((result['power_state'],self.calls,self.chip),('off',['start','stop'],False))
        g.proxy.close.assert_awaited()
        # one that will not go off is not kept quiet
        g.proxy=None;g.activate.side_effect=activate;g.job(g.power_on());await self.settled()
        g.bluez.power.side_effect=Invalid('bluetooth_power_transition_timed_out')
        result=await g.dispatch({'action':'save','config':{'adapter':'hci0'}})
        self.assertEqual((result['error'],result['adapter'],g.on_board),('bluetooth_power_transition_timed_out','',True))

    async def test_the_boards_number_is_shown_as_it_is_and_kept_as_it_was_saved(self):
        g=self.gateway;g.config['adapter']='hci0';g.bluez.set_property=AsyncMock();usb=AD
        shown=lambda:g.status()['config']['adapter']
        await self.switch_on();await self.switch_off();self.calls.clear()
        self.number=1;g.bluez.objects[usb]={ADAPTER:{'Powered':False}}
        self.assertEqual(shown(),'hci1')
        await self.switch_on();self.assertEqual((g.bluez.adapter,shown()),('hci1','hci1'))
        # saved with something else, or by a template: still the board, and still its first number in the file
        await g.dispatch({'action':'save','config':{'adapter':'hci1','alias':'Name'}})
        g.templates=lambda:[{'id':'one'}];await g.dispatch({'action':'apply_template','id':'one','device':MAC});await self.settled()
        saved=lambda:load_config(g.config_path)['adapter']
        self.assertEqual((g.on_board,g.bluez.adapter,g.status()['power_state'],saved()),(True,'hci1','on','hci0'))
        # a backup has the number of the file, which is no change either
        backup=(await g.dispatch({'action':'backup'}))['backup']
        await g.dispatch({'action':'restore','backup':backup});await self.settled()
        self.assertEqual((g.on_board,g.bluez.adapter,saved()),(True,'hci1','hci0'))
        # and the USB adapter can be chosen by the number that it has taken
        self.calls.clear();result=await g.dispatch({'action':'save','config':{'adapter':'hci0'}})
        self.assertEqual((g.on_board,result['adapter'],shown(),self.calls),(False,'hci0','hci0',['stop']))
        self.calls.clear();g.job(g.power_on());await self.settled()
        self.assertEqual((g.bluez.adapter,self.calls,g.bluez.objects[usb][ADAPTER]['Powered']),('hci0',[],True))

    async def test_the_board_chosen_while_off_stays_chosen_when_its_number_is_taken(self):
        await self.switch_on();await self.switch_off();self.calls.clear()
        g=self.gateway;g.bluez.set_property=AsyncMock()
        await g.dispatch({'action':'save','config':{'adapter':g.status()['board']}})
        self.number=1;g.bluez.objects[AD]={ADAPTER:{'Powered':False}}
        await self.switch_on()
        self.assertEqual((g.bluez.adapter,g.bluez.objects[AD][ADAPTER]['Powered']),('hci1',False))

    async def test_off_after_bluez_has_come_back_without_showing_the_adapter(self):
        for usb in (False,True):
            with self.subTest(usb):
                await self.switch_on();g=self.gateway;shown=g.bluez.objects;self.calls.clear()
                if usb:
                    self.running=self.chip=g.on_board=False;self.number=1
                g.bluez.objects={};g.activation='on';await g.ready()
                g.bluez.objects=shown;self.assertEqual((g.bluez.adapter,g.status()['power_state']),('','unavailable'))
                self.assertEqual((await self.switch_off())['power_state'],'off')
                self.assertFalse(shown.get(AD,{}).get(ADAPTER,{}).get('Powered',False))
                self.assertEqual((self.calls,self.chip),([] if usb else ['stop'],False))
                self.calls.clear()

    async def test_a_controller_that_bluez_shows_late_is_waited_for(self):
        g=self.gateway;later=asyncio.get_running_loop().call_later
        added=Message.new_signal('/',MANAGER,'InterfacesAdded','oa{sa{sv}}',[AD,{ADAPTER:{'Powered':Variant('b',True)}}])
        gone=Message.new_signal('/',MANAGER,'InterfacesRemoved','oas',[AD,[ADAPTER]])
        # procd lists btattach no more, and its controller is still going
        g.bluez.signal(added);g.bluez.select('hci0');later(.03,g.bluez.signal,gone)
        self.assertTrue(await g.detach());self.assertEqual((g.bluez.snapshot()['adapters'],self.calls),([],[]))
        # btattach is stopped before BlueZ has shown its controller, which comes and goes after that
        self.running=True;service=g.transport_service
        async def stop(action):
            self.running=action!='stop' and self.running
            if action=='stop':g.bluez.signal(added);later(.03,g.bluez.signal,gone)
            return 0 if action=='stop' or self.running else 1
        g.transport_service=stop
        await g.detach();self.assertEqual(g.bluez.snapshot()['adapters'],[])
        # the kernel is quicker than BlueZ: the tty is free, and the entry still there
        g.transport_service=service;self.running=True;g.bluez.signal(added)
        with patch.object(g,'attached',Mock(side_effect=[{'hci0'},set(),set()])):await g.detach()
        self.assertEqual(g.bluez.snapshot()['adapters'],[])

    async def test_a_gateway_restarted_with_the_board_on_beside_a_usb_adapter(self):
        g=self.gateway;self.number=1;g.bluez.start=AsyncMock()
        def found():
            self.running=self.chip=True;self.calls.clear();g.on_board=False
            g.bluez.objects={AD:{ADAPTER:{'Powered':False}},self.path:{ADAPTER:{'Powered':True}}}
        found();g.bluez.select('');await g.initialize()
        self.assertEqual((g.bluez.adapter,g.status()['power_state'],self.calls,self.chip),('hci1','on',[],True))
        # not when the USB adapter is the chosen one: the board may be on for another program
        found();g.config['adapter']='hci0';g.bluez.select('hci0');await g.initialize()
        self.assertEqual((g.bluez.adapter,g.on_board),('hci0',False))

    async def test_a_board_that_does_not_come_is_not_replaced(self):
        await self.switch_on();await self.switch_off()
        g=self.gateway;g.bluez.objects['/org/bluez/hci1']={ADAPTER:{'Powered':False}}
        g.transport_service=AsyncMock(return_value=0)
        with patch('asyncio.wait_for',self.at_once(asyncio.wait_for,.25)):g.job(g.power_on());await self.settled()
        self.assertEqual((g.status()['power_state'],[j['error'] for j in g.jobs.values()]),('failed',['bluetooth_transport_start_failed']))
        self.assertFalse(g.bluez.objects['/org/bluez/hci1'][ADAPTER]['Powered'])

    async def test_bluez_that_comes_after_a_failed_autostart(self):
        g=self.gateway;g.config['autostart']=True;g.bluez.start=AsyncMock();service=g.transport_service
        async def no_bluez(action):self.running=self.chip=action=='start' or action=='running' and self.running;return 0
        g.transport_service=no_bluez
        with patch('asyncio.wait_for',self.at_once(asyncio.wait_for,.25)):await g.initialize()
        self.assertEqual((g.status()['power_state'],g.desired_on),('failed',True))
        g.transport_service=service;self.running=False;await g.ready()
        self.assertEqual((g.status()['power_state'],self.calls),('on',['start']))

    async def test_a_usb_adapter_alone(self):
        g=self.gateway;usb='/org/bluez/hci1'
        g.bluez.objects={usb:{ADAPTER:{'Powered':True}}};g.bluez.select('hci1');g.desired_on=g.wanted=True;g.activation='on'
        g.bluez.power.side_effect=Invalid('bluetooth_power_transition_timed_out')
        with self.assertRaisesRegex(Invalid,'transition_timed_out'):await self.switch_off()
        g.bluez.power.side_effect=self.powered
        self.assertEqual((await self.switch_off())['power_state'],'off')
        self.assertEqual(self.calls,[])
        # the board's own is on beside it, for a program that is not ours
        self.running=self.chip=True;g.bluez.objects[AD]={ADAPTER:{'Powered':True}}
        await self.switch_off()
        self.assertEqual((self.calls,self.chip),([],True))

    async def test_a_gateway_that_starts_with_bluetooth_off_releases_what_is_left(self):
        g=self.gateway;g.bluez.start=AsyncMock();g.config['alias']='Name';g.bluez.set_property=AsyncMock()
        self.running=self.chip=True;g.bluez.objects={AD:{ADAPTER:{'Powered':False}}};g.bluez.select('hci0')
        await g.initialize()
        self.assertEqual((self.calls,self.chip,g.status()['power_state'],g.error),(['stop'],False,'off',''))
        g.bluez.set_property.assert_not_awaited()

    async def test_on_pressed_while_the_gateway_is_starting(self):
        # its own tidying up comes first and does not take the controller of that start away
        g=self.gateway;g.starting=True;pressed=[]
        async def know():
            pressed.append(asyncio.create_task(g.dispatch({'action':'power','enabled':True})));await asyncio.sleep(.02)
        g.bluez.start=know
        await g.initialize();await pressed[0];await self.settled()
        self.assertEqual((g.status()['power_state'],self.calls,self.chip,g.wanted),('on',['start'],True,True))

    async def test_settings_saved_while_the_controller_is_away(self):
        g=self.gateway;g.config['adapter']='hci0';usb='/org/bluez/hci1'
        g.bluez.objects={usb:{ADAPTER:{'Powered':False}}};g.bluez.set_property=AsyncMock()
        await g.dispatch({'action':'save','config':{'alias':''}})   # no error, and not the other adapter's name
        g.bluez.set_property.assert_not_awaited()
        del g.activate   # the real one: the emptied name is a change for the controller
        with patch('daemon.unblock_adapter'):
            g.job(g.power_on());await self.settled()
        g.bluez.set_property.assert_awaited_once_with(AD,ADAPTER,'Alias','s','')
        self.assertEqual((g.status()['power_state'],g.bluez.adapter),('on','hci0'))

class ChipResetTests(Board):
    """The combo chip loses its power (a firmware assert, rebootwcn) with a controller attached. On a U30 Air
    (2026-12-31) every command timed out from then on, while BlueZ went on showing the adapter powered."""
    def broadcasts(self, **sessions):
        """Running broadcasts: id=(time limit, state)."""
        g=self.gateway
        g.advertising.profiles=[{'id':key} for key in sessions]
        g.advertising.active={key:{'state':state,'object':SimpleNamespace(record={'id':key,'timeout':timeout}),
            'path':'/'+key,'manager':AD,'bus':Mock()} for key,(timeout,state) in sessions.items()}
        for path in (AD,):g.bluez.objects[path].setdefault('org.bluez.LEAdvertisingManager1',{})
        g.bluez.call=AsyncMock();g.advertising.start=AsyncMock()

    async def test_a_controller_that_was_on_is_attached_anew_and_comes_back_on(self):
        await self.switch_on()
        g=self.gateway
        g.bluez.discovery.add(AD)
        self.broadcasts(always=(0,'active'),timed=(60,'active'),failing=(0,'uncertain'))
        await self.reset()
        self.assertEqual(self.calls,['stop','start'])
        self.assertEqual(g.status()['power_state'],'on')
        self.assertEqual(g.status()['error'],'')
        self.assertTrue(g.desired_on)
        self.assertFalse(g.bluez.discovery,'a scan of the old adapter is not the new one\'s')
        g.advertising.start.assert_awaited_once_with('always')
        # and what the user could not do before: off, and on again
        g.advertising.active={}
        self.assertEqual((await self.switch_off())['power_state'],'off')

    async def test_a_controller_that_was_off_is_detached_and_stays_off(self):
        # only one that is left from a gateway that ended before it had taken it off
        self.running=self.chip=True;self.gateway.bluez.objects={AD:{ADAPTER:{'Powered':False}}};self.gateway.bluez.select('hci0')
        await self.reset()
        self.assertEqual((self.calls,self.chip),(['stop'],False))
        self.assertEqual(self.gateway.status()['power_state'],'off')
        # the next power-on sets the chip up again instead of taking the dead controller for ready
        self.calls.clear();await self.switch_on()

    async def test_without_an_attached_controller_nothing_is_started(self):
        # an adapter of the user's own is on and in use: the reset is none of its business
        g=self.gateway
        g.bluez.objects={'/org/bluez/hci1':{ADAPTER:{'Powered':True}}};g.bluez.select('hci1')
        g.desired_on=g.wanted=True;g.activation='on'
        await self.reset()
        self.assertEqual(self.calls,[])
        g.activate.assert_not_awaited()
        self.assertEqual(g.status()['power_state'],'on')
        # nor with the board's controller attached beside it: that one is only taken off
        self.running=True;g.bluez.objects[AD]={ADAPTER:{'Powered':False}}
        await self.reset()
        self.assertEqual(self.calls,['stop'])
        g.activate.assert_not_awaited()
        self.assertEqual(g.bluez.adapter,'hci1')

    async def test_the_boards_controller_comes_back_beside_another_adapter(self):
        await self.switch_on()
        g=self.gateway
        g.bluez.objects['/org/bluez/hci1']={ADAPTER:{'Powered':False}}
        await self.reset()
        self.assertEqual(self.calls,['stop','start'])
        self.assertEqual(g.bluez.adapter,'hci0')
        self.assertEqual(g.status()['power_state'],'on')
        self.assertFalse(g.bluez.objects['/org/bluez/hci1'][ADAPTER]['Powered'])

    async def test_a_switch_off_during_the_recovery_stands(self):
        # a power-on is waiting for the controller, the chip is reset, and the user presses "off" before it is detached
        g=self.gateway
        async def lost():
            while ADAPTER in g.bluez.objects.get(AD,{}):await g.bluez.state_changed.wait()
            raise Invalid('bluetooth_adapter_removed')
        g.activate.side_effect=lost
        g.job(g.power_on())
        while not g.activate.await_count:await asyncio.sleep(.005)
        g.chip_reset()
        while 'stop' not in self.calls:await asyncio.sleep(.002)
        self.assertEqual((await self.switch_off())['power_state'],'starting')
        while g.reset_task:await asyncio.sleep(.01)
        self.assertEqual((self.calls,self.chip),(['start','stop'],False))
        self.assertEqual(g.status()['power_state'],'off')
        self.assertFalse(g.desired_on)

    async def test_a_broadcast_stopped_or_deleted_during_the_recovery_stays_so(self):
        await self.switch_on()
        g=self.gateway
        self.broadcasts(kept=(0,'active'),stopped=(0,'active'),gone=(0,'active'))
        g.advertising.start=AsyncMock(side_effect=lambda key:(_ for _ in ()).throw(Invalid('advertising_profile_not_found')) if key=='gone' else None)
        g.chip_reset()
        while 'stop' not in self.calls:await asyncio.sleep(.002)
        await g.dispatch({'action':'advertising_stop','id':'stopped'})
        while g.reset_task:await asyncio.sleep(.01)
        self.assertEqual([c.args for c in g.advertising.start.await_args_list],[('gone',),('kept',)])
        self.assertEqual(g.status()['power_state'],'on')
        self.assertEqual(g.status()['error'],'')
        self.assertIsNone(g.advertising.resume)
        # stopped once the adapter has gone, and before the new one is there
        g.advertising.resume={'kept','late'};await g.advertising.stop('late');self.assertEqual(g.advertising.resume,{'kept'})
        await g.advertising.close();self.assertEqual(g.advertising.resume,set())

    async def test_a_reset_that_breaks_the_recovery_is_handled_itself(self):
        # the second notice comes while the controller it kills is being powered on, and that then fails
        await self.switch_on()
        g=self.gateway
        activate=g.activate.side_effect
        def killed():
            g.activate.side_effect=activate;g.chip_reset()
            raise Invalid('bluetooth_power_transition_timed_out')
        g.activate.side_effect=killed
        await self.reset()
        self.assertEqual(self.calls,['stop','start']*2)
        self.assertEqual(g.status()['power_state'],'on')
        self.assertEqual(g.status()['error'],'')

    async def test_a_recovery_in_which_only_a_service_fails_keeps_the_controller(self):
        await self.switch_on()
        g=self.gateway
        def proxy_failed():
            self.activated();raise Invalid('bluetooth_proxy_start_failed')
        g.activate.side_effect=proxy_failed
        await self.reset()
        self.assertEqual((self.calls,self.chip,g.status()['power_state']),(['stop','start'],True,'on'))

    async def test_after_a_failed_recovery_the_next_power_on_starts_anew(self):
        await self.switch_on()
        g=self.gateway
        activate=g.activate.side_effect
        g.activate.side_effect=Invalid('bluetooth_power_transition_timed_out')
        await self.reset()
        self.assertEqual((self.calls,self.chip),(['stop','start','stop'],False))
        self.assertEqual(g.status()['power_state'],'failed')
        self.calls.clear();g.activate.side_effect=activate
        await self.switch_on()

    async def test_a_controller_attached_while_the_chip_was_reset_is_replaced(self):
        # the power-on has not started btattach yet when the notice comes, and then "succeeds" with a dead controller
        g=self.gateway
        slow=asyncio.Event();service=g.transport_service
        async def start(action):
            if action=='start' and not self.calls:await slow.wait()
            return await service(action)
        g.transport_service=start
        g.job(g.power_on())
        await asyncio.sleep(.01)
        g.chip_reset();await asyncio.sleep(.02)
        self.assertEqual(self.calls,[],'the job that is under way is waited for')
        slow.set()
        while g.reset_task:await asyncio.sleep(.01)
        self.assertEqual(self.calls,['start','stop','start'])
        self.assertEqual(g.status()['power_state'],'on')

    async def test_a_gateway_that_was_not_there_finds_the_note(self):
        # wcn-reopen could not tell it (it was being restarted): BlueZ still shows the dead controller as powered
        g=self.gateway
        self.running=True;g.bluez.objects={AD:{ADAPTER:{'Powered':True}}};g.bluez.select('hci0')
        g.bluez.start=AsyncMock();self.note.touch()
        await g.initialize()
        self.assertEqual(self.calls,['stop','start'])
        self.assertEqual(g.status()['power_state'],'on')
        self.assertFalse(self.note.exists())
        self.calls.clear();await g.initialize();self.assertEqual(self.calls,[])

    async def test_a_reset_while_the_gateway_starts(self):
        # before it knows BlueZ's state: left as a note for itself; while it switches the controller on: after that
        g=self.gateway
        g.config['autostart']=True;g.starting=True
        async def know():
            self.assertEqual(await g.dispatch({'action':'chip_reset'}),{'ok':True})
            self.assertIsNone(g.reset_task);self.assertTrue(self.note.exists())
            self.running=True;g.bluez.objects={AD:{ADAPTER:{'Powered':True}}};g.bluez.select('hci0')
        g.bluez.start=know
        activate=g.activate.side_effect;active=[]
        async def slow():
            active.append(1);self.assertEqual(len(active),1,'two activations at once')
            if len(self.calls)==2:g.chip_reset()
            try:await asyncio.sleep(.05);activate()
            finally:active.pop()
        g.activate.side_effect=slow
        await g.initialize()
        self.assertEqual(self.calls[:2],['stop','start'])
        while g.reset_task:await asyncio.sleep(.01)
        self.assertEqual(self.calls,['stop','start']*2)
        self.assertEqual(g.status()['power_state'],'on')

    async def test_requests_waiting_for_the_dead_controller_do_not_block_it(self):
        await self.switch_on()
        g=self.gateway
        async def dead(*_):
            while ADAPTER in g.bluez.objects.get(AD,{}):await g.bluez.state_changed.wait()
            raise Invalid('bluetooth_adapter_removed')
        g.bluez.device_action=dead;g.bluez.stop_scan=dead
        await g.dispatch({'action':'pair','device':MAC})   # a job
        stop=asyncio.create_task(g.dispatch({'action':'scan','enabled':False}))   # holds the lock
        await asyncio.sleep(.01);self.assertTrue(g.lock.locked())
        await asyncio.wait_for(self.reset(),5)
        with self.assertRaisesRegex(Invalid,'adapter_removed'):await stop
        self.assertEqual(self.calls,['stop','start'])
        self.assertEqual(g.status()['power_state'],'on')

    async def test_a_power_on_under_way_is_done_again(self):
        # the chip goes while btattach has just been started for it: that controller is dead from the beginning
        g=self.gateway
        activate=g.activate.side_effect
        async def lost():
            g.activate.side_effect=activate
            reset=asyncio.create_task(self.reset())
            while ADAPTER in g.bluez.objects.get(AD,{}):await g.bluez.state_changed.wait()
            self.waiting=reset
            raise Invalid('bluetooth_adapter_removed')
        g.activate.side_effect=lost
        g.job(g.power_on())
        while g.reset_task is None:await asyncio.sleep(.01)
        while g.reset_task:await asyncio.sleep(.01)
        await self.waiting
        self.assertEqual(self.calls,['start','stop','start'])
        self.assertEqual(g.status()['power_state'],'on')
        self.assertTrue(g.desired_on)

    async def test_a_second_reset_meanwhile_is_not_lost(self):
        await self.switch_on()
        g=self.gateway
        activate=g.activate.side_effect
        def again():
            g.activate.side_effect=activate;g.chip_reset();activate()
        g.activate.side_effect=again
        await self.reset()
        self.assertEqual(self.calls,['stop','start']*2)
        self.assertEqual(g.status()['power_state'],'on')

    async def test_a_transport_that_will_not_go_is_reported(self):
        await self.switch_on()
        self.stuck=True
        with patch('asyncio.wait_for',self.at_once(asyncio.wait_for,10)):await self.reset()
        self.assertEqual(self.calls,['stop'])
        self.assertEqual(self.gateway.status()['error'],'bluetooth_activation_failed')

    async def test_only_the_adapter_on_the_boards_tty_is_the_transports(self):
        g=Gateway(str(Path(self.tmp.name)/'other'))
        g.bluez.objects={'/org/bluez/hci'+n:{ADAPTER:{}} for n in '012'}
        where={'/sys/class/bluetooth/hci0':'/sys/devices/virtual/tty/ttyBT0/hci0',
               '/sys/class/bluetooth/hci1':'/sys/devices/platform/soc/usb1/1-1/1-1:1.0/bluetooth/hci1',
               '/sys/class/bluetooth/hci2':'/sys/devices/platform/soc/usb1/1-1/1-1:1.0/ttyUSB0/tty/ttyUSB0/hci2'}
        with patch('os.path.realpath',side_effect=where.__getitem__):self.assertEqual(g.attached(),{'hci0'})
        g.catalog.close()


class ServersWithClientsTests(unittest.IsolatedAsyncioTestCase):
    """Since Python 3.12 Server.wait_closed() waits until the last connection has gone: a close that waited before it
    closed its clients never returned while Home Assistant, or a serial link's client, was connected."""
    async def test_the_proxy_closes_with_a_client_connected(self):
        import proxy
        class Session:
            def __init__(self,owner,reader,writer):self.reader,self.writer=reader,writer
            async def run(self):await self.reader.read()
            async def close(self):self.writer.close()
        p=proxy.Proxy(Mock())
        with patch('proxy.Session',Session):
            p.server=await asyncio.start_server(p.accept,'127.0.0.1',0)
            reader,writer=await asyncio.open_connection(*p.server.sockets[0].getsockname())
            while not p.clients:await asyncio.sleep(.01)
            await asyncio.wait_for(p.close(),3)
        self.assertEqual(await asyncio.wait_for(reader.read(),3),b'')
        self.assertIsNone(p.server)
        writer.close()

    async def test_a_serial_link_ends_with_a_client_connected(self):
        bridge=SerialBridge(lambda *_:None)
        link={'fd':None,'process':None,'client':None}
        link['server']=await asyncio.start_server(lambda r,w:bridge.client(MAC,link,r,w),'127.0.0.1',0)
        reader,writer=await asyncio.open_connection(*link['server'].sockets[0].getsockname())
        while not link['client']:await asyncio.sleep(.01)
        await asyncio.wait_for(bridge.cleanup(link),3)
        self.assertEqual(await asyncio.wait_for(reader.read(),3),b'')
        self.assertIsNone(link['server'])
        writer.close()


class ClientDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_requester_that_left_before_the_reply_is_not_an_error(self):
        # U30 Air first boot: the requester closed first, drain() and then wait_closed() raised, and asyncio
        # logged an unhandled exception with two tracebacks for an ordinary early disconnect.
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"action":"status"}\n')
        reader.feed_eof()
        writer = Mock()
        writer.drain = AsyncMock(side_effect=ConnectionResetError('Connection lost'))
        writer.wait_closed = AsyncMock(side_effect=BrokenPipeError(32, 'Broken pipe'))
        gateway = SimpleNamespace(dispatch=AsyncMock(return_value={'ok': True}))
        await Gateway.client(gateway, reader, writer)
        gateway.dispatch.assert_awaited_once_with({'action': 'status'})
        writer.write.assert_called_once_with(b'{"ok": true}\n')
        writer.close.assert_called_once_with()

    async def test_other_write_failures_still_surface(self):
        reader = asyncio.StreamReader()
        reader.feed_data(b'{"action":"status"}\n')
        reader.feed_eof()
        writer = Mock()
        writer.drain = AsyncMock(side_effect=RuntimeError('loop closed'))
        writer.wait_closed = AsyncMock()
        gateway = SimpleNamespace(dispatch=AsyncMock(return_value={'ok': True}))
        with self.assertRaises(RuntimeError):
            await Gateway.client(gateway, reader, writer)
        writer.close.assert_called_once_with()

if __name__=='__main__':unittest.main(verbosity=2)
