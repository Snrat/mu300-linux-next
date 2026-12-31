# SPDX-License-Identifier: MIT
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import re
import signal
import sys
import time
import base64
import copy

from bluez import ADAPTER, BLUEZ, Bluez
from core import Invalid, atomic_json, boolean, integer, load_config, public_config, validate
from forward import Forwarder
from serial_bridge import SerialBridge
from transport import release, unblock_adapter
from catalog import Catalog
from recovery import Recovery
from commands import execute as execute_command
from decoder import Decoder
from bthome import SERVICE as BTHOME
from advertising import Advertising, validate_profiles

CONFIG = '/etc/unisoc-bluetooth/config.json'
SOCKET = '/run/unisoc-bluetooth/control.sock'
# wcn-reopen's note that the combo chip was reset, for a gateway that was not there to be told
CHIP_RESET = '/run/unisoc-bluetooth/chip-reset'

class Gateway:
    def __init__(self, config_path=CONFIG):
        self.config_path = config_path
        self.config = load_config(config_path)
        self.events = deque(maxlen=256)
        self.sequence = 0
        self.changed = asyncio.Event()
        self.bluez = Bluez(self.emit)
        self.bluez.on_ready = self.ready
        self.forward = Forwarder(self.execute_command,Path(config_path).parent/'discovery.json')
        self.serial = SerialBridge(self.emit)
        self.jobs = {}
        self.lock = asyncio.Lock()
        self.error = ''
        self.event_id = os.urandom(8).hex()
        self.catalog=Catalog(self.emit)
        self.catalog.configure(self.config['gateway']['known_devices'])
        self.forward.snapshot=self.catalog.snapshot
        self.recovery=Recovery(self.bluez,self.restore_subscriptions,self.emit)
        self.scan_task=None
        self.proxy=None
        self.decoder=Decoder(self.catalog.decoded,self.emit)
        self.starting = True
        self.reset_pending = False
        self.reset_task = None
        self.desired_on = self.config['autostart']
        self.wanted = self.desired_on   # what the user asked for last; desired_on follows once it is on
        self.alias_due = False   # saved while the adapter was not there
        self.off_asked = False   # while a start was under way
        self.overtaken = 0   # power requests that waited for such a start, by the "off" that did not
        self.on_board = False   # working with the board's own controller, also while that is switched off
        self.board = asyncio.Lock()   # one at a time: attaching the board's controller, or taking its power
        self.activation = 'starting' if self.desired_on else 'off'
        self.advertising = Advertising(self.bluez, Path(config_path).parent/'advertisements.json', self.emit)

    def emit(self, kind, data):
        if kind == 'status' and hasattr(self, 'advertising'):
            self.advertising.reconcile()
        self.sequence += 1
        event = {'seq': self.sequence, 'time': time.time(), 'type': kind, 'data': data}
        self.events.append(event)
        self.changed.set()
        self.changed = asyncio.Event()
        if kind in ('device', 'gatt', 'serial','measurement','availability'):
            self.forward.push(event)
        if kind=='gatt':
            path='/org/bluez/'+self.bluez.adapter+'/dev_'+data.get('address','').replace(':','_')
            connected=self.bluez.objects.get(path,{}).get(BLUEZ+'.Device1',{}).get('Connected',False)
            self.catalog.gatt(data,self.config['gateway']['subscriptions'],connected)
        if kind=='device':
            parsed=self.catalog.observe(data)
            if parsed:self.emit('measurement',parsed)
            mode=self.catalog.known.get(data.get('Address'),{}).get('decoder','auto')
            fresh='changed' not in data or bool(set(data['changed'])&{'ServiceData','ManufacturerData'})
            if fresh and mode in ('auto','theengs') and BTHOME not in data.get('ServiceData',{}) and (data.get('ServiceData') or data.get('ManufacturerData')):
                self.decoder.push(data)
            if not self.proxy or data.get('Address') not in self.proxy.owned:self.recovery.changed(data.get('Address'))
        if self.proxy:self.proxy.event(event)
        if kind in ('resolved', 'device') and self.config['gateway']['enabled']:
            mac = data.get('address', data.get('Address'))
            if any(s['device'] == mac for s in self.config['gateway']['subscriptions']):
                self.subscribe(mac)

    def status(self):
        snapshot = self.bluez.snapshot()
        selected = next((a for a in snapshot['adapters'] if a['id'] == snapshot['adapter']), None)
        state = self.activation
        if state != 'starting':
            if selected and selected.get('Powered'):
                state = 'on'
            elif state != 'failed':
                state = 'unavailable' if self.desired_on and not selected else 'off'
        return dict(snapshot, ok=True, board=self.board_id(), power_state=state, sequence=self.sequence, event_id=self.event_id,
                    config=dict(public_config(self.config), adapter=self.chosen()), forwarding=dict(self.forward.state),
                    serial=self.serial.snapshot(), jobs=list(self.jobs.values()), error=self.error,
                    catalog=self.catalog.snapshot(),proxy=self.proxy.snapshot() if self.proxy else {'enabled':False},
                    advertising=self.advertising.snapshot())

    def choose(self):
        # The board's own controller gives its number up with each switch-off, and a USB adapter can have it afterwards.
        own = self.attached() if self.on_board else ()
        if own:
            self.bluez.adapter = min(own)
        elif self.on_board and self.activation != 'on':
            self.bluez.adapter = ''
        else:   # also while BlueZ starts again and does not show it yet
            self.bluez.select(self.config['adapter'])

    def board_id(self):
        """The board's number, or the one that it gets next."""
        names = {a['id'] for a in self.bluez.snapshot()['adapters']}
        return min(self.attached(), default='') or next(n for n in map('hci{}'.format, range(1000)) if n not in names)

    def chosen(self):
        """The configured adapter; the board's by the number that it has now, not by the one it was saved under."""
        return self.board_id() if self.on_board and self.config['adapter'] else self.config['adapter']

    async def transport(self):
        """An adapter to work with: the board's own if it was that one before, else the chosen or first one that is
        there, and the board's own if there is none."""
        name = self.config['adapter']
        names = {a['id'] for a in self.bluez.snapshot()['adapters']}
        if self.on_board and self.attached():
            self.choose()
            return
        if not self.on_board and names and (not name or name in names):
            self.bluez.select(name)
            self.on_board = self.bluez.adapter in self.attached()
            return
        # This helper has an explicit platform profile; it never probes and falls back to MU300.
        async with self.board:
            if await self.transport_service('start'):
                raise Invalid('bluetooth_transport_start_failed')
        # HCI creation is asynchronous. Only wait while fulfilling this explicit power request.
        if not self.attached():
            pending = self.changed
            for _ in range(20):
                try:
                    await asyncio.wait_for(pending.wait(), .25)
                except asyncio.TimeoutError:
                    pass
                if self.attached():
                    break
                pending = self.changed
        own = self.attached()
        if self.on_board and not own:
            raise Invalid('bluetooth_transport_start_failed')   # not another adapter in its place
        self.on_board = bool(own) and (self.on_board or not name or name in own)
        self.choose()

    async def transport_service(self, action):
        process = await asyncio.create_subprocess_exec('/etc/init.d/unisoc-bt-transport', action,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        try:
            return await asyncio.wait_for(process.wait(), 60)
        except asyncio.TimeoutError:
            os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
            raise Invalid('bluetooth_transport_%s_timed_out' % action)

    def attached(self):
        """The board's own controller, by the tty that unisoc-bt-transport attaches. A serial adapter of the user's is on
        another one."""
        return {a['id'] for a in self.bluez.snapshot()['adapters']
                if re.search(r'/tty(BT0|S0)/hci\d+$', os.path.realpath('/sys/class/bluetooth/'+a['id']))}

    async def detach(self):
        """The board's controller away from its tty. True when it was the one the gateway works with (or the only one).
        A start that a gateway before this one has left under way ends first: procd's lock, which each call of the init
        script takes, stays with the programs that the start runs."""
        running = not await self.transport_service('running')
        own = self.attached()   # also one that is still going, or did not go the last time
        names = lambda: {a['id'] for a in self.bluez.snapshot()['adapters']}
        used = bool(running or own) and self.bluez.adapter not in names() - own
        if running and await self.transport_service('stop'):
            raise Invalid('bluetooth_transport_stop_failed')
        # procd ends btattach after its stop has returned; BlueZ says when the controller has gone. It may also show one
        # only now that btattach had just brought up.
        async def removed():
            left = own
            while left := (left | self.attached()) & names():
                await self.bluez.state_changed.wait()
        try:
            await asyncio.wait_for(removed(), 10 if running else 3)
        except asyncio.TimeoutError:
            raise Invalid('bluetooth_transport_stop_timed_out')
        return used

    def board_powered(self, but=''):
        return any(self.bluez.objects.get('/org/bluez/'+i, {}).get(ADAPTER, {}).get('Powered')
                   for i in self.attached() if i != but)

    async def release(self):
        """Bluetooth is off, so the combo chip need not keep its power for it. The controller goes from BlueZ; the next
        power-on sets it up as after a start of the device. Returns what detach() does. What fails here leaves the chip
        powered, as it was, and is no failure of the switch-off."""
        used = False
        async with self.board:
            try:
                used = await self.detach()
                if self.on_board:
                    self.choose()
                if not self.attached():
                    # Not in the event loop: the driver may be busy with the chip for seconds.
                    await asyncio.wait_for(asyncio.to_thread(release), 20)
            except (ValueError, OSError, asyncio.TimeoutError) as error:
                print('Bluetooth keeps the chip powered: '+(str(error) or type(error).__name__), file=sys.stderr, flush=True)
        return used

    def chip_reset(self):
        """The combo chip was power-cycled (wcn-reopen, after Wi-Fi). Not under the lock and not as a job: whoever has
        those may be waiting for the controller that has gone."""
        if self.starting:
            Path(CHIP_RESET).touch()   # initialize() looks for it
            return
        self.reset_pending = True
        if self.reset_task is None:
            self.reset_task = asyncio.create_task(self.after_chip_reset())

    async def after_chip_reset(self):
        # The controller lost its setup with the power and answers nothing, while BlueZ goes on showing it as it was: it
        # could be switched neither off nor on. Attach it anew, which sets it up again; one that was on comes back on.
        try:
            while self.reset_pending:
                self.reset_pending = False
                try:
                    await self.reattach()
                except (Invalid, OSError, asyncio.TimeoutError):
                    # Nothing half attached stays: the next power-on starts from the beginning. A controller that works
                    # stays, though, as after any start in which only one of the services failed.
                    if not self.board_powered():
                        await self.release()
                    self.error = 'bluetooth_activation_failed'
                    self.emit('status', {'error': self.error})
            Path(CHIP_RESET).unlink(missing_ok=True)   # not when the gateway ends before: its successor finds it
        finally:
            self.advertising.resume = None
            self.reset_task = None

    async def reattach(self):
        if self.advertising.resume is None:
            self.advertising.resume = set()   # filled as the adapter goes, less what the user stops meanwhile
        ours = await self.detach()
        async with self.lock:
            while any(j['state'] == 'running' for j in self.jobs.values()):
                await self.changed.wait()
            # A power-on that was under way may have attached the chip as it lost its power, or failed over it.
            ours = await self.detach() or ours
            if not self.wanted:
                if ours:
                    self.activation = 'off'
                    self.emit('status', {})
                await self.release()
            elif ours or self.activation == 'failed':   # not when another adapter is in use
                self.on_board = self.on_board or ours
                if await self.start_configured():
                    self.desired_on = True
                    await self.advertising.restore()

    async def ready(self):
        self.choose()
        if self.starting:
            return
        # A start that failed because BlueZ was not there has taken the board's controller off again.
        if self.bluez.snapshot()['adapters'] or self.desired_on and self.activation == 'failed':
            try:
                if self.desired_on:
                    await self.start_configured()
                elif self.config['alias']:
                    await self.apply_alias()
            except (Invalid, OSError, asyncio.TimeoutError):
                self.error = 'bluetooth_activation_failed'
                self.emit('status', {'error': self.error})

    def powered(self):
        path = '/org/bluez/' + self.bluez.adapter
        return bool(self.bluez.objects.get(path, {}).get(ADAPTER, {}).get('Powered'))

    def present(self):
        return ADAPTER in self.bluez.objects.get('/org/bluez/'+self.bluez.adapter, {})

    async def apply_alias(self):
        # Also retry a previously saved name if an earlier D-Bus application failed.
        self.alias_due = not self.present()   # one that was emptied meanwhile has to reach the controller, too
        if not self.alias_due:
            await self.bluez.set_property(self.bluez.adapter_path(), ADAPTER, 'Alias', 's', self.config['alias'])

    async def activate(self):
        # The newly registered HCI rfkill can still inherit a blocked type policy
        # even after the separate board transport rfkill was enabled.
        unblock_adapter(self.bluez.adapter)
        await self.bluez.power(True)
        if self.config['alias'] or self.alias_due:
            await self.apply_alias()
        await self.forward.configure(self.config['gateway'])
        await self.recovery.configure(self.config['gateway'])
        if self.config['gateway']['enabled']:
            await self.start_scan_policy()
            for sub in self.config['gateway']['subscriptions']:
                self.subscribe(sub['device'])
            for d in self.bluez.snapshot()['devices']:self.recovery.changed(d.get('Address'))
        self.error = ''
        await self.configure_proxy()

    def subscribe(self, mac):
        self.recovery.changed(mac)

    async def restore_subscriptions(self, mac):
        subs=[s for s in self.config['gateway']['subscriptions'] if s['device']==mac]
        if not subs:return
        path=self.bluez.device_path(mac)
        if not self.bluez.objects[path][BLUEZ+'.Device1'].get('Connected'):
            await self.bluez.device_action(mac,'connect')
        await self.bluez.wait_services(mac)
        for sub in subs:
            char=self.bluez.resolve_characteristic(mac,sub['service'],sub['characteristic'])
            flags=self.bluez.objects[char]['org.bluez.GattCharacteristic1'].get('Flags',[])
            if 'notify' in flags or 'indicate' in flags:
                await self.bluez.notify(mac,sub['service'],sub['characteristic'],True)
            elif 'read' not in flags:raise Invalid('characteristic_not_readable_or_notifiable')
            if 'read' in flags:
                value=await self.bluez.read(mac,sub['service'],sub['characteristic'])
                self.emit('gatt',dict(address=mac,service=sub['service'],characteristic=sub['characteristic'],**value))

    async def start_scan_policy(self):
        await self.stop_scan_policy()
        cfg=self.config['gateway'];policy=cfg['policy']
        await self.bluez.scan(cfg['transport'],0)
        if policy['pause_seconds']:
            async def cycle():
                while True:
                    await asyncio.sleep(policy['scan_seconds'])
                    await self.bluez.stop_scan()
                    await asyncio.sleep(policy['pause_seconds'])
                    await self.bluez.scan(cfg['transport'],0)
            self.scan_task=asyncio.create_task(cycle())

    async def stop_scan_policy(self):
        if self.scan_task:
            self.scan_task.cancel();await asyncio.gather(self.scan_task,return_exceptions=True);self.scan_task=None
        await self.bluez.stop_scan()

    async def execute_command(self, command, value):
        async with self.lock:
            if any(j['state']=='running' for j in self.jobs.values()):raise Invalid('bluetooth_operation_in_progress')
            if command['kind']=='disconnect':
                self.recovery.suspend(command['device']);await self.serial.suspend(command['device'])
            elif command['kind']=='connect':self.recovery.suppressed.discard(command['device'])
            result=await execute_command(self.bluez,self.serial,command,value)
            self.emit('command',result)
            return result

    async def reconfigure(self, candidate, replace=False):
        if any(j['state'] == 'running' for j in self.jobs.values()):
            raise Invalid('bluetooth_operation_in_progress')
        before = self.config['adapter'] if replace else self.chosen()   # a backup has the number as it was saved
        new = validate(candidate, None if replace else dict(self.config, adapter=before))
        changed = new['adapter'] != before
        if changed:
            await self.advertising.close()
        else:
            new['adapter'] = self.config['adapter']
        # Validate and persist before changing runtime. Preserve valid settings if activation fails.
        atomic_json(self.config_path, new)
        old = self.config
        self.config = new
        self.error = ''
        if changed and new['adapter']:   # "automatic" goes on with the one in use
            board = new['adapter'] == self.board_id()
            if self.powered() and self.activation != 'off' and new['adapter'] != self.bluez.adapter:
                # Switched on by this gateway, so nobody else would switch it off.
                try:
                    await self.switch_off()
                except (Invalid, OSError, asyncio.TimeoutError) as error:
                    self.error = str(error) or 'bluetooth_operation_failed_or_timed_out'
            self.on_board = board
        self.choose()
        await self.apply_alias()
        # Basic settings are independent of unfinished gateway forms. Changing
        # the startup preference must not power on a currently disabled radio.
        if new['gateway'] == old['gateway'] and not changed:
            self.emit('config', {})
            return self.status()
        await self.stop_scan_policy()
        await self.recovery.close()
        self.catalog.configure(new['gateway']['known_devices'])
        for path in list(self.bluez.notifying):
            await self.bluez.call(path, BLUEZ + '.GattCharacteristic1', 'StopNotify')
            self.bluez.notifying.discard(path)
        await self.forward.configure(dict(new['gateway'], enabled=False))
        if not new['gateway']['proxy']['enabled'] and self.proxy:await self.proxy.close()
        await self.serial.close()
        if self.powered():
            self.job(self.start_configured())
        self.emit('config', {})
        return self.status()

    async def start_configured(self):
        """True when it is on: the user may have pressed "off" meanwhile."""
        self.activation = 'starting'
        self.emit('status', {})
        failure = None
        try:
            try:
                await self.transport()
                await self.activate()
                if self.config['gateway']['enabled']:
                    await self.serial.configure(self.config['gateway']['serial'])
            except Exception as error:
                failure = error
                # One of the services failed, and the controller works: it stays on.
                if not self.off_asked and not self.board_powered():
                    await self.release()
            if self.off_asked:
                self.off_asked = False
                await self.switch_off()
                return False
            self.activation = 'failed' if failure else 'on'
            if failure:
                raise failure
            return True
        finally:
            self.emit('status', {})

    async def adapter_off(self):
        """What went wrong, if anything: a controller that no longer answers can still be taken off its tty."""
        try:
            if self.present():
                await asyncio.wait_for(self.bluez.power(False), 6)
        except (Invalid, OSError, asyncio.TimeoutError) as error:
            return error

    def off_later(self):
        """Taking the power from a chip that is being set up ends badly: the start ends first, and then switches off."""
        if self.activation != 'starting':
            return False
        self.desired_on = self.wanted = False
        self.off_asked = True
        return True

    async def switch_off(self):
        self.desired_on = self.wanted = False
        self.activation = 'off'
        if not self.present():
            self.choose()   # BlueZ may have started again and shown the controller only later
        for stop in (self.advertising.close, self.stop_scan_policy):
            try:
                await asyncio.wait_for(stop(), 3)
            except (Invalid, OSError, asyncio.TimeoutError):
                pass   # both end with the adapter's power
        await self.recovery.close()
        await self.serial.close()
        if self.proxy:await self.proxy.close()
        await self.forward.configure(dict(self.config['gateway'], enabled=False))
        failure = await self.adapter_off()
        if not self.board_powered(but=self.bluez.adapter):   # else it is on for somebody else
            await self.release()
        if failure and self.powered():
            raise failure

    async def configure_proxy(self):
        if not self.config['gateway']['proxy']['enabled']:
            if self.proxy:await self.proxy.close()
            return
        from proxy import Proxy
        if self.proxy is None:self.proxy=Proxy(self)
        try:await self.proxy.configure(self.config['gateway']['proxy'])
        except (Invalid,OSError,ImportError) as error:
            await self.proxy.close();self.proxy.error='bluetooth_proxy_start_failed'
            self.emit('proxy_error',{'error':'bluetooth_proxy_start_failed'})
            raise Invalid('bluetooth_proxy_start_failed') from error

    def templates(self):
        builtins=json.loads(Path('/usr/share/unisoc-bluetooth/templates.json').read_text())
        try:custom=json.loads((Path(self.config_path).parent/'templates.json').read_text())
        except FileNotFoundError:custom=[]
        return builtins+custom

    @staticmethod
    def validate_templates(record):
        import re
        from core import text
        if not isinstance(record,dict) or set(record)!={'format','kind','templates'} or record['format']!=1 or record['kind']!='unisoc-bluetooth-templates':
            raise Invalid('invalid_bluetooth_template')
        rows=record['templates']
        if not isinstance(rows,list) or len(rows)>32:raise Invalid('invalid_bluetooth_template')
        output=[];ids=set()
        for row in rows:
            if not isinstance(row,dict) or set(row)-{'id','name','description','decoder','subscriptions','commands'}:raise Invalid('invalid_bluetooth_template')
            key=text(row.get('id',''),48)
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,48}',key) or key in ids or key in ('bthome-v2','gatt-battery','raw-bridge'):
                raise Invalid('invalid_bluetooth_template')
            ids.add(key)
            item={'id':key,'name':text(row.get('name',key),64),'description':text(row.get('description',''),512),'decoder':row.get('decoder','auto')}
            sample='02:00:00:00:00:01'
            checked=validate({'gateway':{'known_devices':[{'device':sample,'decoder':item['decoder']}],
                'subscriptions':[dict(s,device=sample) for s in row.get('subscriptions',[])],
                'commands':[dict(c,device=sample) for c in row.get('commands',[])]}})['gateway']
            for section in ('subscriptions','commands'):
                item[section]=[{k:v for k,v in d.items() if k!='device'} for d in checked[section]]
            output.append(item)
        return output

    async def apply_template(self, request):
        from core import address
        mac=address(request.get('device'))
        template=next((t for t in self.templates() if t['id']==request.get('id')),None)
        if template is None:raise Invalid('invalid_bluetooth_template')
        g=copy.deepcopy(self.config['gateway']);candidate={'gateway':g}
        known=next((d for d in g['known_devices'] if d['device']==mac),None)
        if known is None:
            known={'device':mac};g['known_devices'].append(known)
        known['template']=template['id'];known['decoder']=template.get('decoder','auto')
        for sub in template.get('subscriptions',[]):
            sub=dict(sub,device=mac)
            if not any((d['device'],d['service'],d['characteristic'])==(mac,sub['service'],sub['characteristic']) for d in g['subscriptions']):
                g['subscriptions'].append(sub)
        for command in template.get('commands',[]):
            command=dict(command,device=mac,id=command['id'][:30]+'_'+mac.replace(':','').lower())
            if not any(c['id']==command['id'] for c in g['commands']):g['commands'].append(command)
        return await self.reconfigure(candidate)

    def job(self, operation):
        if any(j['state'] == 'running' for j in self.jobs.values()):
            operation.close()
            raise Invalid('bluetooth_operation_in_progress')
        token = str(self.sequence + 1)
        self.jobs = {token: {'id': token, 'state': 'running'}}
        async def run():
            try:
                await operation
                self.jobs[token]['state'] = 'done'
            except Exception as error:
                self.jobs[token].update(state='failed', error=str(error)[:256])
            finally:
                self.emit('job', self.jobs[token])
        asyncio.create_task(run())
        return {'ok': True, 'job': token}

    async def dispatch(self, request):
        action = request.get('action')
        if action == 'status':
            return self.status()
        if action == 'advertising_list':
            return {'ok': True, 'advertising': self.advertising.snapshot()}
        if action == 'events':
            after = integer(request.get('after', 0), 0, 2**53)
            wait = integer(request.get('wait', 0), 0, 25)
            if request.get('event_id') != self.event_id:
                after = 0
            if after >= self.sequence and wait:
                try:
                    await asyncio.wait_for(self.changed.wait(), wait)
                except asyncio.TimeoutError:
                    pass
            return {'ok': True, 'sequence': self.sequence, 'event_id': self.event_id,
                    'events': [e for e in self.events if e['seq'] > after][-40:]}
        if action == 'chip_reset':
            self.chip_reset()
            return {'ok': True}
        if action == 'pair_reply':
            self.bluez.reply(request.get('id'), request.get('accept'), request.get('value', ''))
            return {'ok': True}
        if action=='backup':
            try:templates=json.loads((Path(self.config_path).parent/'templates.json').read_text())
            except FileNotFoundError:templates=[]
            return {'ok':True,'backup':{'format':1,'kind':'unisoc-bluetooth-settings','config':copy.deepcopy(self.config),
                                      'templates':templates,'advertisements':copy.deepcopy(self.advertising.profiles)}}
        if action=='proxy_key':
            return {'ok':True,'key':base64.b64encode(os.urandom(32)).decode()}
        if action=='templates':
            return {'ok':True,'templates':self.templates()}
        if action=='command':
            key=request.get('id');command=next((c for c in self.config['gateway']['commands'] if c['id']==key),None)
            if command is None:raise Invalid('invalid_command_id')
            return dict(await self.execute_command(command,request.get('value')),ok=True)
        if action == 'power' and not boolean(request.get('enabled')) and self.off_later():
            self.overtaken += 1
            return self.status()
        overtaken = self.overtaken
        async with self.lock:
            if action == 'advertising_save':
                key = self.advertising.save(request.get('profile'))
                return {'ok': True, 'id': key, 'advertising': self.advertising.snapshot()}
            if action == 'advertising_delete':
                self.advertising.delete(request.get('id'))
                return {'ok': True, 'advertising': self.advertising.snapshot()}
            if action == 'advertising_start':
                await self.advertising.start(request.get('id'))
                return {'ok': True, 'advertising': self.advertising.snapshot()}
            if action == 'advertising_stop':
                if 'id' in request:
                    await self.advertising.stop(request['id'])
                else:
                    await self.advertising.close()
                return {'ok': True, 'advertising': self.advertising.snapshot()}
            if action=='import_templates':
                rows=self.validate_templates(request.get('templates'))
                existing={r['id']:r for r in self.templates() if r['id'] not in ('bthome-v2','gatt-battery','raw-bridge')}
                existing.update({r['id']:r for r in rows})
                if len(existing)>32:raise Invalid('invalid_bluetooth_template')
                atomic_json(Path(self.config_path).parent/'templates.json',list(existing.values()))
                return {'ok':True,'templates':self.templates()}
            if action=='restore':
                record=request.get('backup')
                if not isinstance(record,dict) or set(record)-{'format','kind','config','templates','advertisements'} or record.get('format')!=1 or record.get('kind')!='unisoc-bluetooth-settings' or 'config' not in record:
                    raise Invalid('invalid_bluetooth_backup')
                rows=self.validate_templates({'format':1,'kind':'unisoc-bluetooth-templates','templates':record.get('templates',[])})
                adverts=validate_profiles(record.get('advertisements',[]))
                # Validate the entire import before stopping current sessions.
                validate(record['config'])
                await self.advertising.close()
                await self.reconfigure(record['config'],replace=True)
                atomic_json(Path(self.config_path).parent/'templates.json',rows)
                self.advertising.replace(adverts)
                return self.status()
            if action=='apply_template':
                return await self.apply_template(request)
            if action == 'save':
                return await self.reconfigure(request.get('config'))
            if action == 'power':
                if boolean(request.get('enabled')):
                    if overtaken != self.overtaken:
                        return self.status()   # the user's last word was "off"
                    return self.job(self.power_on())
                if not self.off_later():   # a start may have come first while this one waited for the lock
                    await self.switch_off()
            elif action == 'visibility':
                enabled = boolean(request.get('enabled'))
                path = self.bluez.adapter_path()
                if enabled:
                    await self.bluez.call('/org/bluez', BLUEZ + '.AgentManager1', 'RequestDefaultAgent', 'o', ['/org/openwrt/UnisocBluetoothAgent'])
                # BlueZ owns the discoverability timer; no background shell sleep or permanent discoverability.
                await self.bluez.set_property(path, ADAPTER, 'DiscoverableTimeout', 'u', 120)
                await self.bluez.set_property(path, ADAPTER, 'Pairable', 'b', enabled)
                await self.bluez.set_property(path, ADAPTER, 'Discoverable', 'b', enabled)
            elif action == 'scan':
                if self.config['gateway']['enabled']:
                    raise Invalid('gateway_owns_discovery_change_gateway_settings')
                if boolean(request.get('enabled')):
                    await self.bluez.scan(request.get('transport', 'auto'), 30)
                else:
                    await self.bluez.stop_scan()
            elif action in ('pair', 'connect'):
                if action=='connect':self.recovery.suppressed.discard(request.get('device'))
                return self.job(self.bluez.device_action(request.get('device'), action))
            elif action in ('disconnect', 'forget', 'trust'):
                if action in ('disconnect','forget'):
                    self.recovery.suspend(request.get('device'))
                    await self.serial.suspend(request.get('device'))
                await self.bluez.device_action(request.get('device'), action, request.get('enabled'))
            elif action == 'gatt_list':
                return {'ok': True, 'characteristics': self.bluez.characteristics(request.get('device'))}
            elif action in ('read', 'write', 'notify'):
                args = [request.get(k) for k in ('device', 'service', 'characteristic')]
                if action != 'read':
                    args.append(boolean(request.get('enabled')) if action == 'notify' else request.get('hex'))
                return dict(await getattr(self.bluez, action)(*args), ok=True)
            elif action == 'serial_write':
                return dict(await self.serial.write(request.get('device'), request.get('hex')), ok=True)
            elif action == 'spp_services':
                return {'ok': True, 'services': await self.serial.services(request.get('device'))}
            else:
                raise Invalid('unknown_action')
        return self.status()

    async def power_on(self):
        self.wanted = True
        try:
            if await self.start_configured():
                self.desired_on = True
        except Exception:
            if self.reset_task is None:   # a chip reset under way does it again
                self.wanted = self.desired_on
            raise

    async def client(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
            request = json.loads(line)
            if not isinstance(request, dict):
                raise Invalid('invalid_request')
            result = await self.dispatch(request)
        except (Invalid, ValueError, TypeError, KeyError) as error:
            result = {'ok': False, 'error': str(error)[:256]}
        except (OSError, asyncio.TimeoutError):
            result = {'ok': False, 'error': 'bluetooth_operation_failed_or_timed_out'}
        try:
            writer.write(json.dumps(result).encode() + b'\n')
            await writer.drain()
        except ConnectionError:
            pass  # the requester left first (its own timeout); there is no one to answer
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass

    async def initialize(self):
        async with self.lock:   # requests wait until this is done, and so does a chip reset once BlueZ's state is known
            await self.bluez.start()
            self.starting = False
            if not self.powered() and not self.config['adapter'] and self.board_powered():
                self.on_board = True   # on beside a USB adapter that has the lower number
                self.choose()
            # BlueZ keeps manual power across a gateway-only restart. At boot its
            # AutoEnable=false policy leaves the radio off unless explicitly opted in.
            self.desired_on = self.wanted = self.config['autostart'] or self.powered()
            if Path(CHIP_RESET).exists():
                Path(CHIP_RESET).unlink(missing_ok=True)
                try:
                    await self.detach()
                except (Invalid, OSError, asyncio.TimeoutError):
                    self.error = 'bluetooth_activation_failed'
            if self.desired_on:
                try:
                    await self.start_configured()
                except (Invalid, OSError, asyncio.TimeoutError):
                    self.error = 'bluetooth_activation_failed'
            else:
                # A gateway that ended after switching off may have left the controller, and with it the chip's power.
                await self.release()
                self.choose()
                if self.config['alias']:
                    try:
                        await self.apply_alias()
                    except Invalid:
                        self.error = 'bluetooth_alias_apply_failed'

    async def run(self):
        Path(SOCKET).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        Path(SOCKET).unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self.client, SOCKET, limit=262144)
        os.chmod(SOCKET, 0o600)
        await self.initialize()
        done = asyncio.Event()
        loop = asyncio.get_running_loop()
        for name in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(name, done.set)
        try:
            await done.wait()
        finally:
            server.close()
            await server.wait_closed()
            if self.reset_task:
                self.reset_task.cancel()
                await asyncio.gather(self.reset_task, return_exceptions=True)
            await self.serial.close()
            await self.advertising.close()
            await self.stop_scan_policy()
            await self.recovery.close()
            self.catalog.close()
            await self.decoder.close()
            if self.proxy:await self.proxy.close()
            await self.forward.close()
            if self.bluez.bus:
                self.bluez.bus.disconnect()
            Path(SOCKET).unlink(missing_ok=True)

if __name__ == '__main__':
    asyncio.run(Gateway().run())
