"""Verified MU300 writes and asynchronous results without touching a modem."""
import json
import re
import shutil
import subprocess
import time
import unittest
from pathlib import Path

from helpers import ShellTest, TOP, requires

LIB = TOP / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem'


class LockWrites(ShellTest):
    def setUp(self):
        super().setUp()
        self.state = self.tmp / 'saved'
        self.state.mkdir()
        self.run = self.tmp / 'run'
        self.run.mkdir()
        self.lock = self.tmp / 'lib/lock'
        self.lock.parent.mkdir()
        for name in ('lock', 'lock-apply.sh', 'lock-jobs.sh'):
            shutil.copyfile(LIB / name, self.lock.parent / name)
            (self.lock.parent / name).chmod(0o755)
        self.modem = self.tmp / 'modem.json'
        self.stub('uci', f'case "$3" in unisoc_modem.main.state_dir) echo "{self.state}";; *.sim_slots) echo "${{TEST_SIM_SLOTS:-1}}";; *.auto_work_mode) echo "${{TEST_AUTO_MODE:-default}}";; *.auto_work_mode_default) echo "${{TEST_DEFAULT_MODE:-134}}";; esac')
        self.stub('logger', ':')
        self.stub('ifup', 'echo ifup >> "$STUBLOG/commands"')
        self.stub('sleep', ':')
        self.stub('jsonfilter', 'exit 1')
        at = self.tmp / 'fake-at'
        at.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
p=Path(os.environ['STUBLOG']); f=p/'modem.json'; s=json.loads(f.read_text())
cmd=sys.argv[-1]
with (p/'commands').open('a') as log: log.write(cmd+'\\n')
reads={'AT+SPTESTMODE?':('SPTESTMODE','tm'), 'AT+SP5GRAN?':('SP5GRAN','gran'),
 'AT+CAVIMS?':('CAVIMS','volte'),
 'AT+SPENDC?':('ENDC','endc'), 'AT+SPLBAND=0':('SPLBAND','lte'),
 'AT+SPLBAND=3':('SPLBAND','nr'), 'AT+CFUN?':('CFUN','cfun')}
if cmd in reads:
 if cmd=='AT+CAVIMS?' and s.get('no_voice_query'): print('ERROR'); sys.exit(1)
 if s.get('silent'): sys.exit(1)
 label,key=reads[cmd]; value=s.get('read_override',{}).get(key,s[key])
 if key=='endc' and value=='2': value=s.get('endc_off_reply','0')
 print('+'+label+': '+value); print('OK'); sys.exit(0)
if cmd=='AT+CGMR' and 'cgmr' in s:
 print('\\n'.join(s['cgmr'])); print('OK'); sys.exit(0)
if s.get('pro_nr_gate') and s['tm'].split(',')[int(os.environ.get('MU300_SIM_SLOT','0'))]=='3' and cmd.startswith(('AT+SP5GRAN=','AT+SPENDC=')):
 print('+CME ERROR: 3'); sys.exit(0)
if s.get('reject_nr_setter') and cmd.startswith('AT+SP5GRAN='):
 print('+CME ERROR: 3'); sys.exit(0)
if cmd=='AT+SP5GCMDS="get nr support_band"':
 print('+SP5GCMDS: get nr support_band,6,41,78,1,8,28,5'); print('OK'); sys.exit(0)
if cmd=='AT+SP5GCMDS="get nr synch_param",42':
 print('+SP5GCMDS: "get nr synch_param",42,'+s['vonr']); print('OK'); sys.exit(0)
if cmd in ('AT+SPFORCEFRQ=12,3','AT+SPFORCEFRQ=16,3'):
 tag=cmd.split('=')[1].split(',')[0]; cells=s.get('cell_read_override',{}).get(tag,s['cells'+tag])
 print('+SPFORCEFRQ: '+tag+',3'+(''.join(','+x for x in cells))); print('OK'); sys.exit(0)
if s.get('reject'): print('+CME ERROR: 3'); sys.exit(0)
if s.get('reject_lte_clear') and cmd=='AT+SPLBAND=1,0,0,0,0,0': print('ERROR'); sys.exit(0)
if s.get('reject_restart') and cmd.startswith('AT+SFUN='): print('ERROR'); sys.exit(0)
for prefix,key in [('AT+SPTESTMODE=','tm'),('AT+SP5GRAN=','gran'),('AT+SPENDC=','endc'),
 ('AT+CAVIMS=','volte'),
 # the number that sets VoNR depends on the firmware generation; the other one answers OK and changes nothing
 ('AT+SP5GCMDS="set nr param",%s,'%('34' if any('_22C_W' in x for x in s.get('cgmr',[])) else '45'),'vonr'),
 ('AT+SPLBAND=1,','lte'),('AT+SPLBAND=2,','nr')]:
 if cmd.startswith(prefix) and not s.get('ignore'): s[key]=cmd[len(prefix):]
# a firmware LTE table: a cleared mask reads back as the whole table, other masks lose the bands it lacks
if cmd.startswith('AT+SPLBAND=1,') and not s.get('ignore') and s.get('lte_table'):
 t=[int(x) for x in s['lte_table'].split(',')]; w=[int(x) for x in cmd[len('AT+SPLBAND=1,'):].split(',')]
 s['lte']=','.join(str(a&b) for a,b in zip(w,t)) if any(w) else s['lte_table']
if cmd.startswith('AT+SPTESTMODE=') and s.get('corrupt_mode_fields'): s['tm']=s['tm'].split(',')[0]+',134,0'
if cmd.startswith('AT+SPFORCEFRQ='):
 args=cmd.split('=')[1].split(','); key='cells'+args[0]
 if args[1]=='4': s[key]=[]
 elif args[1]=='6': s[key]=sorted(set(s[key]+[','.join(args[2:])]))
if cmd=='AT+SFUN=4' and s.get('drift'): s['lte']='0,0,0,0,0'
if cmd=='AT+SFUN=4' and s.get('reset_drift'): s['lte']='0,0,0,5,0'
f.write_text(json.dumps(s))
if s.get('omit_ok'): sys.exit(1)
print('OK')
''')
        at.chmod(0o755)
        self.extra = dict(MU300_AT=at, MU300_DASH_DIR=self.run,
                          UNISOC_APPLY_DIR=self.tmp / 'mutex', UNISOC_REPLAY_MARKER=self.tmp / 'marker')
        self.reset()

    F50_FW = ['Platform Version: MOCORTM_V2_22C_W25.15.3_Debug', 'BASE  Version: 5G_MODEM_V2_22C_W25.15.3']
    U30AIR_FW = ['Platform Version: MOCORTM_V2_23A_W25.24.1_Debug', 'BASE  Version: 5G_MODEM_V2_23A_W25.24.1']

    def reset(self, **extra):
        state = dict(tm='134,128,1,0,0,0', gran='1', endc='1',
            lte='0,0,0,0,0', nr='0,0,0,0', cfun='1', cells12=['1650,10'], cells16=[],
            volte='1',vonr='0')
        state.update(extra)
        self.modem.write_text(json.dumps(state))
        (self.tmp / 'commands').write_text('')

    # Band-lock readback (kanoqwq/mu300-linux 1c7e47ea): an empty or truncated
    # read is unknown, never "automatic", and never replaces a complete cache.
    def test_incomplete_band_queries_preserve_cache_and_saved_locks(self):
        for shell in self.each_shell():
            for override in ({'nr': ''}, {'lte': ''}, {'nr': '0,0'},
                             {'lte': '0,0,5,0'}, {'nr': 'invalid'}, {'tm': ''}):
                with self.subTest(shell=shell, override=override):
                    self.reset(lte='0,0,0,5,0', nr='0,0,272,0')
                    (self.state/'nr').write_text('41,78')
                    result = self.script(shell, self.lock, 'get', 'fresh', **self.extra)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)['nr']['locked'], '41,78')
                    cache = (self.run/'lock.json').read_bytes()
                    modem = json.loads(self.modem.read_text())
                    modem['read_override'] = override
                    self.modem.write_text(json.dumps(modem))
                    (self.tmp/'commands').write_text('')
                    result = self.script(shell, self.lock, 'get', 'fresh', **self.extra)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(json.loads(result.stdout)['error'])
                    self.assertNotIn('nr', json.loads(result.stdout))
                    self.assertEqual((self.run/'lock.json').read_bytes(), cache)
                    self.assertEqual((self.state/'nr').read_text(), '41,78')
                    self.assertEqual(json.loads(self.modem.read_text())['nr'], '0,0,272,0')
                    self.assertNotIn('AT+SFUN=', (self.tmp/'commands').read_text())
                    self.assertNotIn('AT+SPLBAND=2,', (self.tmp/'commands').read_text())

    def test_unreadable_first_snapshot_does_not_create_automatic_cache(self):
        for shell in self.each_shell():
            self.reset(read_override={'lte': '', 'nr': ''})
            (self.run/'lock.json').unlink(missing_ok=True)
            for args in (('get', 'fresh'), ('get',)):
                result = self.script(shell, self.lock, *args, **self.extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout),
                                 {'auto_apply': 1, 'error': '锁定状态读取失败，请刷新'})
                self.assertFalse((self.run/'lock.json').exists())
            # the RPC wrapper's own fallback must not add a second JSON object
            source = (LIB.parent/'rpcd/mu300dash').read_text()
            command = re.search(r"run_m lock_get:fresh '([^'\n]+)'", source)[1]
            wrapper = self.tmp/'rpc-refresh'
            wrapper.write_text('#!/bin/sh\n' + command + '\n')
            result = self.script(shell, wrapper, **dict(self.extra, DASH=self.lock.parent))
            self.assertTrue(json.loads(result.stdout)['error'])
            self.assertFalse((self.run/'lock.json').exists())

    def test_valid_zero_and_short_nr_masks_remain_readable(self):
        for shell in self.each_shell():
            for mask, expected in [('0,0,0,0', ''), ('0,0,272', '41,78'),
                                   (' 0, 0, 272, 0 ', '41,78')]:
                self.reset(lte='0,0,0,0,0', nr=mask)
                result = self.script(shell, self.lock, 'get', 'fresh', **self.extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)['nr']['locked'], expected)

    def test_applied_lock_never_shows_the_pre_apply_cache_when_its_refresh_is_incomplete(self):
        for shell in self.each_shell():
            self.reset()
            result = self.script(shell, self.lock, 'get', 'fresh', **self.extra)
            self.assertEqual(json.loads(result.stdout)['nr']['locked'], '')
            # the stack restart answers the write, but SPLBAND=3 not yet
            modem = json.loads(self.modem.read_text())
            modem['read_override'] = {'nr': ''}
            self.modem.write_text(json.dumps(modem))
            r = self.apply(shell, 'nr', '41,78')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.state/'nr').read_text(), '41,78')
            self.assertFalse((self.run/'lock.json').exists())
            result = self.script(shell, self.lock, 'get', **self.extra)
            self.assertTrue(json.loads(result.stdout)['error'])
            modem = json.loads(self.modem.read_text())
            del modem['read_override']
            self.modem.write_text(json.dumps(modem))
            result = self.script(shell, self.lock, 'get', **self.extra)
            self.assertEqual(json.loads(result.stdout)['nr']['locked'], '41,78')

    def test_scheduled_restart_reuses_stack_sequence_without_changing_locks(self):
        for shell in self.each_shell():
            self.reset(cfun='1')
            (self.state/'lte').write_text('1,3,5')
            result = self.script(shell, self.lock, 'restart', **self.extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            trace = (self.tmp/'commands').read_text()
            self.assertLess(trace.index('AT+SFUN=5'), trace.index('AT+SFUN=4'))
            self.assertEqual((self.state/'lte').read_text(), '1,3,5')
            self.reset(cfun='0')
            result = self.script(shell, self.lock, 'restart', **self.extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('RECONNECT-DEFERRED radio-off', result.stdout)
            self.assertNotIn('AT+SFUN=', (self.tmp/'commands').read_text())

    def apply(self, shell, kind, val):
        return self.script(shell, self.lock, 'apply', kind, val, **self.extra)

    def test_automatic_mode_override_and_reset_share_codec(self):
        for shell in self.each_shell():
            for default,choice,expected in [('134','default','134'),('134','152','152'),('152','default','152'),('152','134','134')]:
                for kind in ('mode','reset'):
                    self.reset(tm='131,128,1', gran='0')
                    result=self.script(shell,self.lock,'apply',kind,'auto',
                        **dict(self.extra,TEST_AUTO_MODE=choice,TEST_DEFAULT_MODE=default))
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertEqual(json.loads(self.modem.read_text())['tm'],expected+',128,1')

    def test_auto_mode_boot_replay_uses_selected_code_before_dial(self):
        for shell in self.each_shell():
            (self.tmp/'marker').unlink(missing_ok=True)
            self.reset(tm='134,128,1', gran='1')
            (self.state/'mode').write_text('auto')
            (self.state/'auto_apply').write_text('on')
            result=self.script(shell,self.lock,'replay','early',**dict(self.extra,TEST_AUTO_MODE='152'))
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(self.modem.read_text())['tm'],'152,128,1')
            self.assertNotIn('AT+SFUN=',(self.tmp/'commands').read_text())

    def pro_env(self, slot=0):
        platform = self.tmp/'platform'
        platform.write_text('u30pro\n')
        return dict(self.extra, MU300_PLATFORM_FILE=platform,
                    MU300_SIM_SLOT=str(slot), TEST_AUTO_MODE='152')

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_pro_lte_to_auto_restores_mode_before_nr_setters_for_both_slots(self):
        for shell in self.each_shell():
            for slot in (0, 1):
                raw = ['128', '128']; raw[slot] = '3'
                self.reset(tm=','.join(raw)+',0,20,3,1', pro_nr_gate=True)
                result = self.script(shell, self.lock, 'apply', 'mode', 'auto', **self.pro_env(slot))
                self.assertEqual(result.returncode, 0, result.stderr)
                raw[slot] = '152'
                expected = ','.join(raw)+',0'
                self.assertEqual(json.loads(self.modem.read_text())['tm'], expected)
                commands = (self.tmp/'commands').read_text()
                self.assertLess(commands.index('AT+SPTESTMODE='+expected), commands.index('AT+SP5GRAN=1'))
                self.assertEqual((self.state/'mode').read_text(), 'auto')

    def test_pro_nsa_to_lte_does_not_write_or_verify_an_unavailable_nr_setter(self):
        for shell in self.each_shell():
            self.reset(tm='131,152,1', gran='0', pro_nr_gate=True)
            result = self.script(shell, self.lock, 'apply', 'mode', '4g', **self.pro_env())
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(self.modem.read_text())['tm'], '3,152,1')
            self.assertEqual(json.loads(self.modem.read_text())['gran'], '0')
            self.assertNotIn('AT+SP5GRAN=', (self.tmp/'commands').read_text())
            cache = json.loads((self.run/'lock.json').read_text())
            self.assertEqual(cache['mode']['label'], '4g')
            self.assertEqual(cache['endc_deferred'], 1)

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_pro_lte_endc_preference_is_deferred_then_verified_on_auto(self):
        for shell in self.each_shell():
            for slot in (0, 1):
                (self.state/'endc').unlink(missing_ok=True)
                raw = ['152', '152']; raw[slot] = '3'
                self.reset(tm=','.join(raw)+',1', pro_nr_gate=True)
                env = self.pro_env(slot)
                result = self.script(shell, self.lock, 'apply', 'endc', 'off', **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.state/'endc').read_text(), 'off')
                self.assertNotIn('AT+SPENDC=', (self.tmp/'commands').read_text())
                self.assertNotIn('AT+SFUN=', (self.tmp/'commands').read_text())
                cache = json.loads((self.run/'lock.json').read_text())
                self.assertEqual((cache['endc'],cache['endc_saved'],cache['endc_deferred']), ('1','off',1))
                result = self.script(shell, self.lock, 'apply', 'mode', 'auto', **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                commands = (self.tmp/'commands').read_text()
                self.assertLess(commands.index('AT+SPTESTMODE=152,152,1'), commands.index('AT+SPENDC=2'))
                cache = json.loads((self.run/'lock.json').read_text())
                self.assertEqual((cache['endc'],cache['endc_saved'],cache['endc_deferred']), ('0','off',0))

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_pro_replay_handles_saved_lte_and_deferred_endc_before_later_auto(self):
        for shell in self.each_shell():
            env = self.pro_env(1)
            self.reset(tm='152,152,0', gran='0', pro_nr_gate=True)
            (self.state/'mode').write_text('4g')
            (self.state/'endc').write_text('off')
            (self.tmp/'marker').unlink(missing_ok=True)
            result = self.script(shell, self.lock, 'replay', 'early', **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = (self.tmp/'commands').read_text()
            self.assertNotIn('AT+SPENDC=', commands)
            self.assertNotIn('AT+SP5GRAN=', commands)
            self.assertNotIn('AT+SFUN=', commands)
            (self.state/'mode').write_text('auto')
            (self.tmp/'marker').unlink()
            (self.tmp/'commands').write_text('')
            result = self.script(shell, self.lock, 'replay', 'early', **env)
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = (self.tmp/'commands').read_text()
            self.assertLess(commands.index('AT+SPTESTMODE=152,152,0'), commands.index('AT+SP5GRAN=1'))
            self.assertLess(commands.index('AT+SP5GRAN=1'), commands.index('AT+SPENDC=2'))
            self.assertEqual(json.loads(self.modem.read_text())['endc'], '2')

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_pro_reset_from_lte_restores_nr_before_endc_and_clears_saved_intent(self):
        for shell in self.each_shell():
            self.reset(tm='152,3,0', pro_nr_gate=True)
            (self.state/'mode').write_text('4g')
            (self.state/'endc').write_text('off')
            result = self.script(shell, self.lock, 'apply', 'reset', 'auto', **self.pro_env(1))
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = (self.tmp/'commands').read_text()
            self.assertLess(commands.index('AT+SPTESTMODE=152,152,0'), commands.index('AT+SP5GRAN=1'))
            self.assertLess(commands.index('AT+SP5GRAN=1'), commands.index('AT+SPENDC=1'))
            self.assertFalse((self.state/'mode').exists())
            self.assertFalse((self.state/'endc').exists())

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_pro_ignored_mode_and_real_nr_rejection_are_not_reported_as_saved(self):
        for shell in self.each_shell():
            (self.state/'mode').write_text('4g')
            (self.state/'endc').unlink(missing_ok=True)
            self.reset(tm='152,3,0', pro_nr_gate=True, ignore=True)
            result = self.script(shell, self.lock, 'apply', 'mode', 'auto', **self.pro_env(1))
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('AT+SP5GRAN=', (self.tmp/'commands').read_text())
            self.assertEqual((self.state/'mode').read_text(), '4g')
            self.reset(tm='152,3,0', gran='0', pro_nr_gate=True, reject_nr_setter=True)
            (self.run/'lock.json').write_text('{"mode":{"work":"3"}}')
            result = self.script(shell, self.lock, 'apply', 'mode', 'auto', **self.pro_env(1))
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(self.modem.read_text())['tm'], '152,152,0')
            self.assertEqual((self.state/'mode').read_text(), '4g')
            self.assertFalse((self.run/'lock.json').exists())
            self.reset(tm='152,152,0', pro_nr_gate=True, reject=True)
            result = self.script(shell, self.lock, 'apply', 'endc', 'off', **self.pro_env(1))
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.state/'endc').exists())

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_second_slot_override_preserves_first_slot(self):
        for shell in self.each_shell():
            for kind in ('mode','reset'):
                self.reset(tm='128,131,0',gran='0')
                scoped=self.state/'sim1';scoped.mkdir(exist_ok=True)
                env=dict(self.extra,TEST_AUTO_MODE='152',MU300_SIM_SLOT='1',
                         MU300_STATE_DIR=scoped,MU300_DASH_DIR=self.run/'sim1')
                result=self.script(shell,self.lock,'apply',kind,'auto',**env)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(json.loads(self.modem.read_text())['tm'],'128,152,0')

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_disabled_sim2_accepts_settings_without_enabling_rf(self):
        for shell in self.each_shell():
            for kind in ('mode','reset'):
                self.reset(tm='128,131,0',gran='0',cfun='4')
                (self.tmp/'sim-radio-policy').write_text('1 0\n')
                scoped=self.state/'sim1';scoped.mkdir(exist_ok=True)
                env=dict(self.extra,TEST_AUTO_MODE='152',MU300_SIM_SLOT='1',
                         MU300_STATE_DIR=scoped,MU300_DASH_DIR=self.run/'sim1')
                result=self.script(shell,self.lock,'apply',kind,'auto',**env)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(json.loads(self.modem.read_text())['tm'],'128,152,0')
                self.assertEqual(json.loads(self.modem.read_text())['cfun'],'4')
                self.assertNotIn('AT+SFUN=',(self.tmp/'commands').read_text())

    def seed_locks(self, directory=None):
        directory = directory or self.state
        directory.mkdir(parents=True, exist_ok=True)
        saved = dict(mode='nsa', endc='off', lte='1,3', nr='41,78',
                     cell='lte:1650,10\nnr:627264,393', auto_apply='off')
        for key, value in saved.items():
            (directory / key).write_text(value)
        return saved

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_voice_switches_save_verified_state_and_do_not_cycle_radio(self):
        for shell in self.each_shell():
            for fw, param in ((self.F50_FW, 34), (self.U30AIR_FW, 45),
                              (['Platform Version: MOCORTM_V2_24A_W25.15.1_P13.16_Debug'], 45)):
                with self.subTest(shell=shell, fw=fw[0]):
                    self.reset(cgmr=fw)
                    for kind, value in [('volte','off'), ('vonr','on')]:
                        result=self.apply(shell,kind,value)
                        self.assertEqual(result.returncode,0,result.stderr)
                        self.assertEqual((self.state/kind).read_text(),value)
                    current=json.loads((self.run/'lock.json').read_text())
                    self.assertNotIn('ims',current)
                    self.assertIs(current['volte']['enabled'],False)
                    self.assertEqual(current['volte']['source'],'modem')
                    self.assertIs(current['vonr']['enabled'],True)
                    trace=(self.tmp/'commands').read_text()
                    self.assertNotIn('SFUN',trace)
                    self.assertNotIn('ifup',trace)
                    self.assertNotIn('AT+IMSEN',trace)
                    self.assertNotIn('AT+CASIMS=',trace)
                    self.assertEqual([line for line in trace.splitlines() if 'set nr param' in line],
                                     ['AT+SP5GCMDS="set nr param",%d,1' % param])

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_vonr_is_not_sent_without_the_modem_version(self):
        for shell in self.each_shell():
            for extra in ({}, {'cgmr': ['Platform Version: unknown']}):
                with self.subTest(shell=shell, extra=extra):
                    self.reset(**extra)
                    (self.state / 'vonr').unlink(missing_ok=True)
                    result = self.apply(shell, 'vonr', 'on')
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('读不到基带版本，未发送设置', result.stdout + result.stderr)
                    self.assertFalse((self.state / 'vonr').exists())
                    self.assertNotIn('set nr param', (self.tmp / 'commands').read_text())

    def test_non_voice_apply_keeps_both_live_voice_states(self):
        for shell in self.each_shell():
            self.reset()
            result = self.apply(shell, 'endc', 'off')
            self.assertEqual(result.returncode, 0, result.stderr)
            current = json.loads((self.run / 'lock.json').read_text())
            self.assertIs(current['volte']['enabled'], True)
            self.assertIs(current['vonr']['enabled'], False)
            self.assertEqual(current['volte']['source'], 'modem')
            self.assertFalse((self.run / 'voice-volte').exists())
            self.assertFalse((self.run / 'voice-vonr').exists())
            trace = (self.tmp / 'commands').read_text()
            self.assertNotIn('AT+CAVIMS=', trace)
            self.assertNotIn('AT+SFUN=', trace)

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_single_voice_apply_keeps_other_unmodified_voice_state(self):
        for shell in self.each_shell():
            self.reset()
            result = self.apply(shell, 'volte', 'off')
            self.assertEqual(result.returncode, 0, result.stderr)
            current = json.loads((self.run / 'lock.json').read_text())
            self.assertIs(current['volte']['enabled'], False)
            self.assertIs(current['vonr']['enabled'], False)
            self.assertFalse((self.run / 'voice-vonr').exists())

    def test_unrelated_reader_does_not_query_voice_during_apply(self):
        for shell in self.each_shell():
            self.reset()
            mutex = self.tmp / 'mutex'
            mutex.mkdir(exist_ok=True)
            # A live sibling worker owns the mutex, not the getter's parent.
            owner = subprocess.Popen(['/bin/sleep', '60'])
            (mutex / 'pid').write_text(str(owner.pid))
            try:
                result = self.script(shell, self.lock, 'get', 'fresh', **self.extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                trace = (self.tmp / 'commands').read_text()
                self.assertNotIn('AT+CAVIMS?', trace)
                self.assertNotIn('get nr synch_param', trace)
            finally:
                owner.terminate()
                owner.wait()
                (mutex / 'pid').unlink()
                mutex.rmdir()

    def test_voice_rejection_or_readback_mismatch_never_save(self):
        for shell in self.each_shell():
            for kind, value, fault in [('volte','off','reject'),
                                       ('volte','off','ignore'),('vonr','on','ignore')]:
                self.reset(cgmr=self.U30AIR_FW, **{fault:True})
                (self.state/kind).unlink(missing_ok=True)
                result=self.apply(shell,kind,value)
                self.assertNotEqual(result.returncode,0,(kind,fault))
                self.assertFalse((self.state/kind).exists())
                trace=(self.tmp/'commands').read_text()
                self.assertNotIn('SFUN',trace)
                # A mismatch is reported; no other parameter number is tried.
                self.assertEqual(trace.count('set nr param'),int(kind=='vonr'))

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_voice_only_replay_is_early_once_and_never_restarts(self):
        for shell in self.each_shell():
            for fw, param in ((self.F50_FW, 34), (self.U30AIR_FW, 45)):
                with self.subTest(shell=shell, param=param):
                    self.reset(cgmr=fw)
                    (self.tmp/'marker').unlink(missing_ok=True)
                    for kind,value in [('ims','off'),('volte','off'),('vonr','on')]:
                        (self.state/kind).write_text(value)
                    result=self.replay(shell,'early')
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertTrue((self.tmp/'marker').exists())
                    trace=(self.tmp/'commands').read_text()
                    self.assertEqual(trace.count('AT+CAVIMS=0'),1)
                    self.assertEqual([line for line in trace.splitlines() if 'set nr param' in line],
                                     ['AT+SP5GCMDS="set nr param",%d,1' % param])
                    self.assertNotIn('SFUN',trace)
                    self.assertNotIn('AT+IMSEN',trace)
                    self.assertEqual(self.script(shell,self.lock,'replay','late',**self.extra).returncode,0)
                    self.assertEqual((self.tmp/'commands').read_text(),trace)

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_failed_fresh_voice_query_never_falls_back_to_write_receipt(self):
        for shell in self.each_shell():
            self.reset()
            result=self.apply(shell,'volte','off')
            self.assertEqual(result.returncode,0,result.stderr)
            self.reset(no_voice_query=True)
            result=self.script(shell,self.lock,'get','fresh',**self.extra)
            current=json.loads(result.stdout)
            self.assertIn('mode',current)
            self.assertNotIn('ims',current)
            self.assertIsNone(current['volte']['enabled'])
            self.assertEqual(current['volte']['source'],'unknown')
            self.assertIs(current['vonr']['enabled'],False)

    def test_removed_ims_is_rejected_and_old_preference_is_ignored(self):
        for shell in self.each_shell():
            self.reset()
            (self.state/'ims').write_text('off')
            result=self.apply(shell,'ims','off')
            self.assertNotEqual(result.returncode,0)
            result=self.replay(shell,'early')
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((self.tmp/'commands').read_text(),'')

    def test_native_cavims_read_does_not_assume_saved_preference_is_live(self):
        for shell in self.each_shell():
            self.reset()
            (self.state/'volte').write_text('off')
            result=self.script(shell,self.lock,'get','fresh',**self.extra)
            current=json.loads(result.stdout)
            self.assertIs(current['volte']['enabled'],True)
            self.assertEqual(current['volte']['saved'],'off')
            self.assertEqual((self.tmp/'commands').read_text().count('AT+CAVIMS?'),1)

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_secondary_voice_settings_do_not_write_primary_preferences(self):
        for shell in self.each_shell():
            self.reset()
            second=self.state/'sim1';second.mkdir(exist_ok=True)
            scoped=self.run/'sim1';scoped.mkdir(exist_ok=True)
            (self.state/'volte').write_text('on')
            result=self.script(shell,self.lock,'apply','volte','off',**dict(self.extra,
                MU300_SIM_SLOT='1',MU300_STATE_DIR=second,MU300_DASH_DIR=scoped))
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual((second/'volte').read_text(),'off')
            self.assertEqual((self.state/'volte').read_text(),'on')
            self.assertTrue((scoped/'voice-volte').exists())
            self.assertFalse((self.run/'voice-volte').exists())

    def test_reset_keeps_voice_preferences(self):
        for shell in self.each_shell():
            self.reset(ims='0',volte='0',vonr='1')
            for kind,val in [('ims','off'),('volte','off'),('vonr','on')]:
                (self.state/kind).write_text(val)
            result=self.apply(shell,'reset','auto')
            self.assertEqual(result.returncode,0,result.stderr)
            for kind,val in [('ims','off'),('volte','off'),('vonr','on')]:
                self.assertEqual((self.state/kind).read_text(),val)
            trace=(self.tmp/'commands').read_text()
            self.assertNotIn('AT+IMSEN=',trace)
            self.assertNotIn('AT+CAVIMS=',trace)

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_voice_only_boot_worker_detects_retained_settings(self):
        for shell in self.each_shell():
            for kind in ('volte','vonr'):
                with self.subTest(kind=kind):
                    self.reset(cgmr=self.U30AIR_FW)
                    path=self.state/kind;path.write_text('off')
                    (self.tmp/'marker').unlink(missing_ok=True)
                    env=dict(self.extra,UNISOC_AT_BIN=self.tmp/'fake-at',
                        UNISOC_LOCK_BIN=self.lock,UNISOC_EARLY_PENDING=self.tmp/'pending')
                    result=self.script(shell,LIB/'boot-replay',**env)
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertTrue((self.tmp/'marker').exists())
                    self.assertNotIn('SFUN',(self.tmp/'commands').read_text())
                    path.unlink()

    def test_reset_clears_all_types_once_preserving_other_sim_and_identity(self):
        for shell in self.each_shell():
            for omit_ok in (False, True):
                self.reset(tm='131,128,1', gran='0', endc='0', lte='0,0,0,5,0',
                           nr='0,0,272,0', cells16=['627264,393'], omit_ok=omit_ok)
                self.seed_locks()
                other = self.seed_locks(self.state / 'sim1')
                (self.state / 'identity').mkdir(exist_ok=True)
                (self.state / 'identity/iccid').write_text('keep')
                r = self.apply(shell, 'reset', 'auto')
                if omit_ok:
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn('频段设置未确认', r.stderr)
                    self.assertTrue((self.state / 'lte').exists())
                    self.assertTrue((self.state / 'nr').exists())
                    self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())
                    continue
                self.assertEqual(r.returncode, 0, r.stderr)
                modem = json.loads(self.modem.read_text())
                for key, value in dict(tm='134,128,1', gran='1', endc='1',
                                       lte='0,0,0,0,0', nr='0,0,0,0', cells12=[], cells16=[]).items():
                    self.assertEqual(modem[key], value, key)
                for key in ('mode', 'endc', 'lte', 'nr', 'cell', 'reset_pending'):
                    self.assertFalse((self.state / key).exists(), key)
                self.assertEqual((self.state / 'auto_apply').read_text(), 'off')
                self.assertEqual((self.state / 'identity/iccid').read_text(), 'keep')
                for key, value in other.items():
                    self.assertEqual((self.state / 'sim1' / key).read_text(), value)
                commands = (self.tmp / 'commands').read_text()
                self.assertEqual(commands.count('AT+SFUN=5\n'), 1)
                self.assertEqual(commands.count('AT+SFUN=4\n'), 1)
                self.assertEqual(json.loads((self.run / 'lock.json').read_text())['cells'], [])

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_reset_slot1_keeps_slot0_state_and_mode_and_does_not_redial_it(self):
        for shell in self.each_shell():
            self.reset(tm='128,131,0', gran='0')
            original = self.seed_locks()
            self.seed_locks(self.state / 'sim1')
            env = dict(self.extra, MU300_SIM_SLOT='1', MU300_STATE_DIR=self.state / 'sim1',
                       MU300_DASH_DIR=self.run / 'sim1')
            r = self.script(shell, self.lock, 'apply', 'reset', 'auto', **env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(self.modem.read_text())['tm'], '128,134,0')
            for key, value in original.items():
                self.assertEqual((self.state / key).read_text(), value)
            self.assertEqual(list(p.name for p in (self.state / 'sim1').iterdir()), ['auto_apply'])
            self.assertNotIn('ifup\n', (self.tmp / 'commands').read_text())

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_reset_invalidates_other_sim_cache_but_not_its_saved_settings(self):
        for shell in self.each_shell():
            for slot in ('0', '1'):
                self.reset()
                self.seed_locks()
                self.seed_locks(self.state / 'sim1')
                (self.run / 'sim1').mkdir(exist_ok=True)
                (self.run / 'lock.json').write_text('{}')
                (self.run / 'sim1/lock.json').write_text('{}')
                state = self.state if slot == '0' else self.state / 'sim1'
                cache = self.run if slot == '0' else self.run / 'sim1'
                other_state = self.state / 'sim1' if slot == '0' else self.state
                other_cache = self.run / 'sim1' if slot == '0' else self.run
                env = dict(self.extra, TEST_SIM_SLOTS='2', MU300_SIM_SLOT=slot,
                           MU300_STATE_DIR=state, MU300_DASH_DIR=cache)
                r = self.script(shell, self.lock, 'apply', 'reset', 'auto', **env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertFalse((other_cache / 'lock.json').exists())
                self.assertTrue((cache / 'lock.json').exists())
                self.assertEqual((other_state / 'mode').read_text(), 'nsa')
                self.assertEqual((other_state / 'nr').read_text(), '41,78')

    def test_reset_failure_never_discards_saved_intent(self):
        for shell in self.each_shell():
            for failure in ('reject', 'ignore', 'silent', 'reject_restart', 'corrupt_mode_fields'):
                self.reset(tm='131,128,1', **{failure: True})
                original = self.seed_locks()
                r = self.apply(shell, 'reset', 'auto')
                self.assertNotEqual(r.returncode, 0, failure)
                for key, value in original.items():
                    self.assertEqual((self.state / key).read_text(), value, (failure, key))
                self.assertFalse((self.state / 'reset_pending').exists())
                if failure in ('reject', 'ignore', 'silent', 'corrupt_mode_fields'):
                    self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    def test_reset_checks_each_readback_not_just_mode(self):
        for shell in self.each_shell():
            for key, value in [('endc', '0'), ('gran', '0')]:
                self.reset(read_override={key: value})
                original = self.seed_locks()
                r = self.apply(shell, 'reset', 'auto')
                self.assertNotEqual(r.returncode, 0, (key, value))
                self.assertEqual((self.state / 'mode').read_text(), original['mode'])
                self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    def test_interrupted_reset_cleanup_prevents_replay_even_with_marker_and_auto_off(self):
        for shell in self.each_shell():
            for phase in ('early', 'late'):
                self.reset()
                self.seed_locks()
                other = self.seed_locks(self.state / 'sim1')
                (self.state / 'reset_pending').write_text('1')
                (self.tmp / 'marker').write_text('')
                r = self.script(shell, self.lock, 'replay', phase, **self.extra)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual((self.tmp / 'commands').read_text(), '')
                self.assertFalse((self.state / 'mode').exists())
                self.assertFalse((self.state / 'reset_pending').exists())
                self.assertEqual((self.state / 'auto_apply').read_text(), 'off')
                for key, value in other.items():
                    self.assertEqual((self.state / 'sim1' / key).read_text(), value)

    def test_reset_rejects_remaining_cells_on_either_rat(self):
        for shell in self.each_shell():
            for rat in ('12', '16'):
                self.reset(cell_read_override={rat: ['1650,10']})
                self.seed_locks()
                r = self.apply(shell, 'reset', 'auto')
                self.assertNotEqual(r.returncode, 0, rat)
                self.assertIn('清除回读不一致', r.stderr)
                self.assertTrue((self.state / 'cell').exists())
                self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    def test_reset_barrier_publication_failure_keeps_all_old_files(self):
        # BusyBox ash may use its built-in mv instead of a PATH stub.
        # A shell function injects the same publication failure in every shell.
        self.lock.write_text('mv() { case "$2" in */reset_pending) return 1;; esac; command mv "$@"; }\n' + self.lock.read_text())
        for shell in self.each_shell():
            self.reset()
            original = self.seed_locks()
            r = self.apply(shell, 'reset', 'auto')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('旧锁定仍可能在开机回放', r.stderr)
            self.assertFalse((self.state / 'reset_pending').exists())
            for key, value in original.items():
                self.assertEqual((self.state / key).read_text(), value)

    def test_reset_persistence_failures_are_explicit_and_block_old_replay(self):
        for shell in self.each_shell():
            self.reset()
            self.seed_locks()
            (self.state / 'mode').unlink()
            (self.state / 'mode').mkdir()
            r = self.apply(shell, 'reset', 'auto')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('旧锁定回放已阻止', r.stderr)
            self.assertTrue((self.state / 'reset_pending').exists())
            self.reset()
            for phase in ('early', 'late'):
                self.assertNotEqual(self.replay(shell, phase).returncode, 0)
            self.assertNotEqual(self.apply(shell, 'endc', 'on').returncode, 0)
            self.assertEqual((self.tmp / 'commands').read_text(), '')
            (self.state / 'mode').rmdir()
            # Once storage is repaired, replay finishes cleanup without AT.
            self.assertEqual(self.replay(shell, 'early').returncode, 0)
            self.assertFalse((self.state / 'reset_pending').exists())
            self.assertEqual((self.tmp / 'commands').read_text(), '')

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_reset_job_done_only_after_verified_cleanup(self):
        for shell in self.each_shell():
            self.reset()
            self.seed_locks()
            job = json.loads(self.script(shell, self.lock, 'start', 'reset', 'auto', **self.extra).stdout)
            self.assertEqual(job['ok'], 1, job)
            self.assertEqual(job['kind'], 'reset')
            for _ in range(150):
                result = json.loads(self.script(shell, self.lock, 'status', job['id'], **self.extra).stdout)
                if result.get('state') in ('done', 'error'):
                    break
                time.sleep(.02)
            self.assertEqual(result['state'], 'done', result)
            self.assertEqual(result['ok'], 1)
            self.assertFalse((self.state / 'mode').exists())
            commands = (self.tmp / 'commands').read_text()
            self.script(shell, self.lock, 'status', job['id'], **self.extra)
            self.assertEqual((self.tmp / 'commands').read_text(), commands)

    def test_verified_mode_preserves_slot1_and_primary(self):
        for shell in self.each_shell():
            self.reset()
            r = self.apply(shell, 'mode', 'nsa')
            self.assertEqual(r.returncode, 0, r.stderr)
            commands = (self.tmp / 'commands').read_text()
            self.assertIn('AT+SPTESTMODE=131,128,1\n', commands)
            self.assertEqual((self.state / 'mode').read_text(), 'nsa')
            self.assertEqual(commands.count('AT+SFUN=5'), 1)
            cache = json.loads((self.run / 'lock.json').read_text())
            self.assertNotIn('6', cache['write_caps']['nr'].split(','))
            self.assertIn('6', cache['caps']['nr'].split(','))

    # AT+CGMR as the U30 Air answers it (W26.25.1 measured 2026-12-09)
    CGMR = ('Platform Version: MOCORTM_V2_23A_W{fw}_Debug', 'Project Version:   QogirN6Pro_PS',
            'BASE  Version:    5G_MODEM_V2_23A_W{fw}', 'HW Version:        ums9620_modem', '06-15-2026 18:33:52')
    F50 = '1,3,5,8,34,38,39,40,41'
    U30AIR = '1,3,5,8,34,39,40,41'
    U30AIR_W25302 = '1,2,3,4,5,7,8,12,17,20,28,34,38,39,40,41,42,43,66'

    def board(self, name, fw=None, **state):
        self.stub('mu300-device', f'echo {name}')
        if fw:
            state['cgmr'] = [line.format(fw=fw) for line in self.CGMR]
        self.reset(**state)
        (self.run / 'modem-fw').unlink(missing_ok=True)
        (self.state / 'lte').unlink(missing_ok=True)

    def get(self, shell):
        r = self.script(shell, self.lock, 'get', 'fresh', **self.extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads((self.run / 'lock.json').read_text())

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_lte_table_follows_the_board_and_its_modem_firmware(self):
        cases = [
            # board, firmware, cleared-mask read-back, table, bands, shown as locked
            ('u30air', '26.25.1', '0,450,0,149,0', 'u30air-W26.25.1', self.U30AIR, ''),
            ('u30air', '25.13.5', '0,450,0,149,0', 'u30air-W25.13.5', self.U30AIR, ''),
            ('u30air', '25.30.2', '0,2018,2057,2271,2', 'u30air-W25.30.2', self.U30AIR_W25302, ''),
            # eight bands on the nineteen-band firmware are a lock, not the table
            ('u30air', '25.30.2', '0,450,0,149,0', 'u30air-W25.30.2', self.U30AIR_W25302, '34,39,40,41,1,3,5,8'),
            # an unmeasured firmware: the bands of every measured U30 Air build
            ('u30air', '25.03.2', '0,450,0,149,0', 'u30air-unmeasured', self.U30AIR, ''),
            ('u30air', '25.03.2', '0,2018,2057,2271,2', 'u30air-unmeasured', self.U30AIR, ''),
            ('u30air', None, '0,450,0,149,0', 'u30air-unmeasured', self.U30AIR, ''),
            # the U30 Air read-back on the F50 table lacks B38: that is a lock there
            ('f50', None, '0,482,0,149,0', 'f50', self.F50, ''),
            ('f50', None, '0,450,0,149,0', 'f50', self.F50, '34,39,40,41,1,3,5,8'),
            ('v50', None, '0,482,0,149,0', 'f50', self.F50, ''),
            ('u30pro', None, '0,482,0,149,0', 'f50', self.F50, ''),
            ('u30air', '26.25.1', '0,0,0,4,0', 'u30air-W26.25.1', self.U30AIR, '3'),
            ('u30air', '26.25.1', '0,0,0,0,0', 'u30air-W26.25.1', self.U30AIR, ''),
        ]
        for shell in self.each_shell():
            for board, fw, raw, table, bands, locked in cases:
                with self.subTest(board=board, fw=fw, raw=raw):
                    self.board(board, fw, lte=raw)
                    cache = self.get(shell)
                    self.assertEqual(cache['lte'], {'locked': locked, 'raw': raw, 'table': table})
                    self.assertEqual(cache['write_caps']['lte'], bands)
                    self.assertEqual(cache['caps']['lte'], bands)
                    commands = (self.tmp / 'commands').read_text()
                    self.assertEqual(commands.count('AT+CGMR'), 1 if board == 'u30air' else 0)

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_lte_writes_only_bands_of_the_firmware_table(self):
        cases = [('26.25.1', '38', None), ('26.25.1', '3', '0,0,0,4,0'), ('25.30.2', '7', '0,0,0,64,0'),
                 ('25.30.2', '38', '0,32,0,0,0'), ('25.03.2', '7', None), ('25.03.2', '40', '0,128,0,0,0'),
                 ('26.25.1', '3,7', None)]
        for shell in self.each_shell():
            for fw, bands, mask in cases:
                with self.subTest(fw=fw, bands=bands):
                    self.board('u30air', fw)
                    r = self.apply(shell, 'lte', bands)
                    commands = (self.tmp / 'commands').read_text()
                    if mask:
                        self.assertEqual(r.returncode, 0, r.stderr)
                        self.assertIn(f'AT+SPLBAND=1,{mask}\n', commands)
                        self.assertEqual((self.state / 'lte').read_text(), bands)
                    else:
                        self.assertNotEqual(r.returncode, 0)
                        self.assertIn('所选频段不受此模组支持', r.stderr)
                        self.assertNotIn('AT+SPLBAND=1,', commands)
                        self.assertFalse((self.state / 'lte').exists())
            # automatic (an empty list) is always written, whatever the table
            self.board('u30air', '25.03.2', lte='0,0,0,4,0')
            r = self.apply(shell, 'lte', '')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('AT+SPLBAND=1,0,0,0,0,0\n', (self.tmp / 'commands').read_text())

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_modem_firmware_is_read_once_per_boot_and_a_failed_read_is_retried(self):
        for shell in self.each_shell():
            self.board('u30air', None, lte='0,450,0,149,0')
            self.assertEqual(self.get(shell)['lte']['table'], 'u30air-unmeasured')
            self.assertFalse((self.run / 'modem-fw').exists())
            self.board('u30air', '25.30.2', lte='0,450,0,149,0')
            self.assertEqual(self.get(shell)['lte']['table'], 'u30air-W25.30.2')
            self.assertEqual((self.run / 'modem-fw').read_text(), 'W25.30.2\n')
            self.get(shell)
            self.assertEqual((self.tmp / 'commands').read_text().count('AT+CGMR'), 1)
            # the live collector's identity needs no AT round trip at all
            self.board('u30air', '25.30.2', lte='0,450,0,149,0')
            self.stub('jsonfilter', 'case "$*" in *@.ident.fw*) echo "Platform Version: MOCORTM_V2_23A_W26.25.1_Debug";; '
                                    '*) exit 1;; esac')
            cache = self.get(shell)
            self.assertEqual(cache['lte']['table'], 'u30air-W26.25.1')
            self.assertEqual(cache['lte']['locked'], '')
            self.assertNotIn('AT+CGMR', (self.tmp / 'commands').read_text())
            self.stub('jsonfilter', 'exit 1')

    # Boot detection: the early replay clears the mask, reads the firmware's table back and puts the mask back.
    TABLE_U30AIR = '0,450,0,149,0'
    TABLE_W25302 = '0,2018,2057,2271,2'
    CLEAR = 'AT+SPLBAND=1,0,0,0,0,0'

    def boot(self, shell, phase='early', **env):
        (self.tmp / 'marker').unlink(missing_ok=True)
        (self.tmp / 'commands').write_text('')
        r = self.script(shell, self.lock, 'replay', phase, **dict(self.extra, **env))
        self.assertEqual(r.returncode, 0, r.stderr)
        return [c for c in (self.tmp / 'commands').read_text().splitlines() if c.startswith('AT+SPLBAND=1,')]

    def detect_board(self, name, fw, **state):
        self.board(name, fw, **state)
        for f in ('lte-table', 'lte-table.restore', 'auto_apply'):
            (self.state / f).unlink(missing_ok=True)
        (self.run / 'lock.log').unlink(missing_ok=True)

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_boot_detection_records_the_table_and_puts_the_mask_back(self):
        for shell in self.each_shell():
            # a lock, and the automatic (whole-table) mask: automatic is put back as the cleared mask
            for before, back in [('0,0,0,4,0', '0,0,0,4,0'), (self.TABLE_U30AIR, '0,0,0,0,0')]:
                with self.subTest(before=before):
                    self.detect_board('u30air', '26.25.1', lte=before, lte_table=self.TABLE_U30AIR)
                    self.assertEqual(self.boot(shell), [self.CLEAR, 'AT+SPLBAND=1,' + back])
                    self.assertEqual(json.loads(self.modem.read_text())['lte'], before)
                    self.assertEqual((self.state / 'lte-table').read_text(), 'u30air W26.25.1 ' + self.U30AIR + '\n')
                    self.assertFalse((self.state / 'lte-table.restore').exists())
                    self.assertTrue((self.tmp / 'marker').exists())
                    # recorded for this firmware: the next boot sends no band command
                    self.assertEqual(self.boot(shell), [])
                    cache = self.get(shell)
                    self.assertEqual(cache['lte']['table'], 'detected-W26.25.1')
                    self.assertEqual(cache['write_caps']['lte'], self.U30AIR)
                    # another firmware measures again
                    (self.run / 'modem-fw').unlink()
                    state = json.loads(self.modem.read_text())
                    state['cgmr'] = [line.format(fw='25.30.2') for line in self.CGMR]
                    state['lte_table'] = self.TABLE_W25302
                    self.modem.write_text(json.dumps(state))
                    self.assertEqual(len(self.boot(shell)), 2)
                    self.assertEqual((self.state / 'lte-table').read_text(),
                                     'u30air W25.30.2 ' + self.U30AIR_W25302 + '\n')

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_the_modems_own_table_comes_before_the_built_in_one(self):
        for shell in self.each_shell():
            # an unmeasured firmware that has nineteen bands: B7 becomes lockable
            self.detect_board('u30air', '25.03.2', lte=self.TABLE_W25302, lte_table=self.TABLE_W25302)
            self.boot(shell)
            cache = self.get(shell)
            self.assertEqual(cache['lte'], {'locked': '', 'raw': self.TABLE_W25302, 'table': 'detected-W25.03.2'})
            self.assertEqual(cache['write_caps']['lte'], self.U30AIR_W25302)
            r = self.apply(shell, 'lte', '7')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('AT+SPLBAND=1,0,0,0,64,0\n', (self.tmp / 'commands').read_text())
            # a modem that disagrees with the built-in table is recorded, and the difference logged
            self.detect_board('f50', '26.25.1', lte=self.TABLE_U30AIR, lte_table=self.TABLE_U30AIR)
            self.boot(shell)
            self.assertEqual((self.state / 'lte-table').read_text(), 'f50 W26.25.1 ' + self.U30AIR + '\n')
            self.assertIn('the built-in table is ' + self.F50, (self.run / 'lock.log').read_text())
            cache = self.get(shell)
            self.assertEqual((cache['lte']['locked'], cache['lte']['table']), ('', 'detected-W26.25.1'))
            r = self.apply(shell, 'lte', '38')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('所选频段不受此模组支持', r.stderr)
            # a record of another board is not this board's table
            (self.state / 'lte-table').write_text('u30air W26.25.1 ' + self.U30AIR_W25302 + '\n')
            self.assertEqual(self.get(shell)['lte']['table'], 'f50')

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_an_interrupted_detection_puts_the_mask_back_first(self):
        for shell in self.each_shell():
            # power lost after the clear: the modem holds the cleared mask, the journal the lock
            self.detect_board('u30air', '26.25.1', lte=self.TABLE_U30AIR, lte_table=self.TABLE_U30AIR)
            (self.state / 'lte-table.restore').write_text('0 0,0,0,4,0\n')
            self.assertEqual(self.boot(shell), ['AT+SPLBAND=1,0,0,0,4,0', self.CLEAR, 'AT+SPLBAND=1,0,0,0,4,0'])
            self.assertEqual(json.loads(self.modem.read_text())['lte'], '0,0,0,4,0')
            self.assertFalse((self.state / 'lte-table.restore').exists())
            self.assertTrue((self.state / 'lte-table').exists())
            # the other SIM's journal waits for that SIM's replay; nothing is measured meanwhile
            self.detect_board('u30air', '26.25.1', lte=self.TABLE_U30AIR, lte_table=self.TABLE_U30AIR)
            (self.state / 'lte-table.restore').write_text('1 0,0,0,4,0\n')
            self.assertEqual(self.boot(shell), [])
            self.assertEqual((self.state / 'lte-table.restore').read_text(), '1 0,0,0,4,0\n')
            self.assertFalse((self.state / 'lte-table').exists())
            # an unreadable journal is kept and nothing is written
            (self.state / 'lte-table.restore').write_text('0 garbage\n')
            self.assertEqual(self.boot(shell), [])
            self.assertTrue((self.state / 'lte-table.restore').exists())

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_a_refused_clear_records_nothing_and_the_replay_goes_on(self):
        for shell in self.each_shell():
            self.detect_board('u30air', '26.25.1', lte='0,0,0,4,0', lte_table=self.TABLE_U30AIR, reject_lte_clear=True)
            (self.state / 'nr').write_text('78')
            writes = self.boot(shell)
            self.assertEqual(writes, [self.CLEAR, 'AT+SPLBAND=1,0,0,0,4,0'])
            self.assertEqual(json.loads(self.modem.read_text())['lte'], '0,0,0,4,0')
            self.assertFalse((self.state / 'lte-table').exists())
            self.assertFalse((self.state / 'lte-table.restore').exists())
            self.assertIn('AT+SPLBAND=2,', (self.tmp / 'commands').read_text())
            self.assertIn('LTE table detection unfinished', (self.run / 'lock.log').read_text())
            self.assertEqual(self.get(shell)['lte']['table'], 'u30air-W26.25.1')
            (self.state / 'nr').unlink()

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_no_detection_outside_the_early_window_or_on_other_boards(self):
        for shell in self.each_shell():
            for board, phase, auto_apply in [('u30air', 'late', None), ('u30pro', 'early', None),
                                             ('u30air', 'early', 'off'), ('', 'early', None)]:
                with self.subTest(board=board, phase=phase, auto_apply=auto_apply):
                    self.detect_board(board or 'none', '26.25.1', lte=self.TABLE_U30AIR, lte_table=self.TABLE_U30AIR)
                    if not board:
                        self.stub('mu300-device', 'exit 1')
                    if auto_apply:
                        (self.state / 'auto_apply').write_text(auto_apply)
                    self.assertEqual(self.boot(shell, phase), [])
                    self.assertFalse((self.state / 'lte-table').exists())
                    self.assertFalse((self.state / 'lte-table.restore').exists())

    @requires('linux', why='the lock script parses the modem replies with BusyBox or GNU awk')
    def test_the_second_sim_records_the_shared_table(self):
        for shell in self.each_shell():
            self.detect_board('u30air', '26.25.1', lte='0,0,0,4,0', lte_table=self.TABLE_U30AIR)
            sim1 = dict(MU300_SIM_SLOT='1', MU300_STATE_DIR=self.state / 'sim1', MU300_DASH_DIR=self.run / 'sim1')
            self.assertEqual(self.boot(shell, **sim1), [self.CLEAR, 'AT+SPLBAND=1,0,0,0,4,0'])
            self.assertEqual((self.state / 'lte-table').read_text(), 'u30air W26.25.1 ' + self.U30AIR + '\n')
            self.assertFalse((self.state / 'sim1' / 'lte-table').exists())
            # the first SIM's view uses the same record without measuring again
            self.assertEqual(self.boot(shell), [])
            self.assertEqual(self.get(shell)['lte']['table'], 'detected-W26.25.1')

    def test_missing_ok_can_only_succeed_with_real_readback(self):
        for shell in self.each_shell():
            self.reset(omit_ok=True)
            r = self.apply(shell, 'endc', 'off')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.state / 'endc').read_text(), 'off')
            self.assertEqual(json.loads((self.run / 'lock.json').read_text())['endc'], '0')
            self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_slot1_mode_preserves_slot0_and_does_not_redial_slot0(self):
        for shell in self.each_shell():
            self.reset()
            r = self.script(shell, self.lock, 'apply', 'mode', 'nsa',
                            MU300_SIM_SLOT='1', **self.extra)
            self.assertEqual(r.returncode, 0, r.stderr)
            commands = (self.tmp / 'commands').read_text()
            self.assertIn('AT+SPTESTMODE=134,131,1\n', commands)
            self.assertNotIn('ifup\n', commands)
            cache = json.loads((self.run / 'lock.json').read_text())
            self.assertEqual(cache['mode']['work'], '131')

    def test_endc_write_two_accepts_only_off_query_values(self):
        for shell in self.each_shell():
            for reply in ('0', '2'):
                self.reset(endc_off_reply=reply)
                r = self.apply(shell, 'endc', 'off')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('AT+SPENDC=2\n', (self.tmp / 'commands').read_text())
                self.assertEqual((self.state / 'endc').read_text(), 'off')
                self.assertEqual(json.loads((self.run / 'lock.json').read_text())['endc'], reply)
            for reply in ('', '1', '3', '-1', 'ERROR'):
                self.reset(endc_off_reply=reply)
                (self.state / 'endc').write_text('on')
                r = self.apply(shell, 'endc', 'off')
                self.assertNotEqual(r.returncode, 0, repr(reply))
                self.assertEqual((self.state / 'endc').read_text(), 'on')

    def test_endc_enable_cannot_be_confirmed_by_off_reply(self):
        for shell in self.each_shell():
            self.reset(ignore=True)
            state = json.loads(self.modem.read_text())
            state['endc'] = '0'
            self.modem.write_text(json.dumps(state))
            r = self.apply(shell, 'endc', 'on')
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse((self.state / 'endc').exists())

    def test_early_endc_off_replay_accepts_zero_without_sfun(self):
        for shell in self.each_shell():
            self.reset()
            (self.state / 'endc').write_text('off')
            (self.tmp / 'marker').unlink(missing_ok=True)
            r = self.script(shell, self.lock, 'replay', 'early', **self.extra)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((self.tmp / 'marker').exists())
            commands = (self.tmp / 'commands').read_text()
            self.assertIn('AT+SPENDC=2\n', commands)
            self.assertIn('AT+SPENDC?\n', commands)
            self.assertNotIn('SFUN', commands)

    def replay(self, shell, phase):
        (self.tmp / 'marker').unlink(missing_ok=True)
        return self.script(shell, self.lock, 'replay', phase, **self.extra)

    def test_late_replay_requires_readback_and_successful_activation(self):
        (self.state / 'lte').write_text('1')
        for shell in self.each_shell():
            for failure in ('reject', 'omit_ok', 'reject_restart', 'silent'):
                self.reset(**{failure: True})
                r = self.replay(shell, 'late')
                self.assertNotEqual(r.returncode, 0, failure)
                self.assertFalse((self.tmp / 'marker').exists(), failure)
                if failure in ('reject', 'omit_ok'):
                    self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    def test_replay_preserves_mode_fields_and_refuses_missing_source(self):
        (self.state / 'mode').write_text('nsa')
        for shell in self.each_shell():
            self.reset()
            r = self.replay(shell, 'early')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('AT+SPTESTMODE=131,128,1\n', (self.tmp / 'commands').read_text())
            self.reset(silent=True)
            r = self.replay(shell, 'early')
            self.assertNotEqual(r.returncode, 0)
            commands = (self.tmp / 'commands').read_text()
            self.assertNotIn('AT+SPTESTMODE=', commands)
            self.assertNotIn('AT+SP5GRAN=', commands)

    def test_early_success_suppresses_all_late_replay_traffic(self):
        (self.state / 'lte').write_text('1')
        for shell in self.each_shell():
            self.reset()
            self.assertEqual(self.replay(shell, 'early').returncode, 0)
            before = (self.tmp / 'commands').read_text()
            r = self.script(shell, self.lock, 'replay', 'late', **self.extra)
            self.assertEqual(r.returncode, 0)
            self.assertEqual((self.tmp / 'commands').read_text(), before)
            self.assertNotIn('SFUN', before)

    def test_replay_empty_unlock_and_final_cell_without_newline(self):
        for shell in self.each_shell():
            for value in ('', 'nr:627264,393'):
                self.reset()
                (self.state / 'cell').write_text(value)
                r = self.replay(shell, 'early')
                self.assertEqual(r.returncode, 0, r.stderr)
                modem = json.loads(self.modem.read_text())
                self.assertEqual(modem['cells12'], [])
                self.assertEqual(modem['cells16'], ['627264,393'] if value else [])

    def test_invalid_saved_replay_never_sends_partial_settings(self):
        (self.state / 'mode').write_text('4g')
        for shell in self.each_shell():
            for kind, value in [('endc', 'bad'), ('nr', '6'), ('lte', '79'), ('cell', 'bad:1,2')]:
                self.reset()
                (self.state / kind).write_text(value)
                r = self.replay(shell, 'early')
                self.assertNotEqual(r.returncode, 0, (kind, value))
                self.assertEqual((self.tmp / 'commands').read_text(), '')
                (self.state / kind).unlink()

    def test_replay_duplicate_bands_are_canonicalized(self):
        (self.state / 'lte').write_text('3,1,3')
        (self.state / 'nr').write_text('78,41,78')
        for shell in self.each_shell():
            self.reset()
            r = self.replay(shell, 'early')
            self.assertEqual(r.returncode, 0, r.stderr)
            modem = json.loads(self.modem.read_text())
            self.assertEqual(modem['lte'], '0,0,0,5,0')
            self.assertEqual(modem['nr'], '0,0,272,0')

    def test_replay_rejects_corrupt_mode_but_does_not_compare_band_readback(self):
        for shell in self.each_shell():
            (self.state / 'mode').write_text('nsa')
            self.reset(corrupt_mode_fields=True)
            self.assertNotEqual(self.replay(shell, 'early').returncode, 0)
            self.assertFalse((self.tmp / 'marker').exists())
            (self.state / 'mode').unlink()
            for kind, raw in [('lte','ERROR'), ('lte','0,0'), ('nr','0,0'), ('nr','bad')]:
                (self.state / kind).write_text('')
                self.reset(read_override={kind:raw})
                self.assertEqual(self.replay(shell, 'early').returncode, 0, (kind,raw))
                self.assertTrue((self.tmp / 'marker').exists())
                (self.state / kind).unlink()

    def test_replay_silent_setter_requires_fresh_proof_but_error_always_fails(self):
        (self.state / 'endc').write_text('on')
        for shell in self.each_shell():
            self.reset(omit_ok=True)
            self.assertEqual(self.replay(shell, 'early').returncode, 0)
            self.reset(reject=True) # readback was already on, but ERROR is not success
            self.assertNotEqual(self.replay(shell, 'early').returncode, 0)
            self.assertFalse((self.tmp / 'marker').exists())

    def test_rejected_and_unacknowledged_band_writes_do_not_save_or_restart(self):
        for shell in self.each_shell():
            for failure in ('reject', 'omit_ok'):
                self.reset(**{failure: True})
                (self.state / 'lte').write_text('3')
                r = self.apply(shell, 'lte', '1')
                self.assertNotEqual(r.returncode, 0, failure)
                self.assertEqual((self.state / 'lte').read_text(), '3')
                self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    def test_band_mask_change_after_restart_is_still_saved(self):
        for shell in self.each_shell():
            self.reset(drift=True)
            (self.state / 'lte').write_text('3')
            r = self.apply(shell, 'lte', '1')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.state / 'lte').read_text(), '1')
            self.assertEqual(json.loads(self.modem.read_text())['lte'], '0,0,0,0,0')

    def test_acknowledged_band_subset_is_saved_and_cache_shows_actual(self):
        for shell in self.each_shell():
            for kind, val, actual in [('lte', '1,3', '0,0,0,1,0'), ('nr', '1,41,78', '0,0,16,0')]:
                self.reset(read_override={kind: actual})
                r = self.apply(shell, kind, val)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual((self.state / kind).read_text(), val)
                commands = (self.tmp / 'commands').read_text()
                self.assertEqual(commands.count('AT+SFUN=5'), 1)
                cache = json.loads((self.run / 'lock.json').read_text())
                self.assertEqual(cache[kind]['locked'], '1' if kind == 'lte' else '41')

    def test_acknowledged_band_drift_or_unchanged_mask_does_not_fail_replay(self):
        for shell in self.each_shell():
            for phase in ('early', 'late'):
                for failure in ('ignore', 'drift'):
                    self.reset(**{failure: True})
                    (self.state / 'lte').write_text('1')
                    r = self.replay(shell, phase)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue((self.tmp / 'marker').exists())
                    self.assertEqual((self.state / 'lte').read_text(), '1')
                    if phase == 'early': self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    def test_reset_does_not_require_band_mask_equality(self):
        for shell in self.each_shell():
            for key, value in [('lte', '0,0,0,1,0'), ('nr', '0,0,256,0'), ('lte', 'ERROR'), ('nr', '0,0')]:
                self.reset(read_override={key: value})
                self.seed_locks()
                r = self.apply(shell, 'reset', 'auto')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertFalse((self.state / 'lte').exists())
                self.assertFalse((self.state / 'nr').exists())

    def test_band_missing_ok_is_not_proven_by_matching_old_mask(self):
        for shell in self.each_shell():
            self.reset(omit_ok=True, lte='0,0,0,1,0')
            r = self.apply(shell, 'lte', '1')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('频段设置未确认', r.stderr)
            self.assertFalse((self.state / 'lte').exists())
            self.assertNotIn('SFUN', (self.tmp / 'commands').read_text())

    def test_restart_error_restores_radio_attempt_but_does_not_save(self):
        for shell in self.each_shell():
            self.reset(reject_restart=True)
            r = self.apply(shell, 'lte', '1')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('协议栈重启被拒绝', r.stderr)
            self.assertIn('AT+SFUN=4', (self.tmp / 'commands').read_text())
            self.assertFalse((self.state / 'lte').exists())

    def test_persistence_error_is_not_reported_as_success(self):
        (self.state / 'endc').mkdir()
        for shell in self.each_shell():
            self.reset()
            r = self.apply(shell, 'endc', 'off')
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('设置保存失败', r.stderr)

    def test_invalid_inputs_never_send_at(self):
        for shell in self.each_shell():
            for kind, val in [('lte', '1,79'), ('nr', '6'), ('nr','78;reboot'), ('nr','1,,2'),
                              ('mode','bogus'), ('endc','2'), ('cell','nr:123,1008'),
                              ('cell','lte:123,504'), ('cell','other:1,2'), ('auto_apply','yes'),
                              ('reset',''), ('reset','all'), ('reset','auto;reboot')]:
                self.reset()
                r = self.apply(shell, kind, val)
                self.assertNotEqual(r.returncode, 0, (kind,val))
                self.assertEqual((self.tmp / 'commands').read_text(), '')

    def test_manual_cell_channel_boundaries(self):
        for shell in self.each_shell():
            for value in ('lte:0,0', 'lte:262143,503', 'nr:1,0', 'nr:3279165,1007'):
                self.reset()
                result = self.apply(shell, 'cell', value)
                self.assertEqual(result.returncode, 0, (value, result.stderr))
                self.assertIn(value, (self.state / 'cell').read_text().splitlines())
            for value in ('nr:0,0', 'lte:262144,0', 'nr:3279166,0', 'lte:1,-1', 'nr:1,1008'):
                self.reset()
                result = self.apply(shell, 'cell', value)
                self.assertNotEqual(result.returncode, 0, value)
                self.assertEqual((self.tmp / 'commands').read_text(), '')

    def test_duplicate_bands_and_multi_rat_cells(self):
        for shell in self.each_shell():
            self.reset()
            self.assertEqual(self.apply(shell, 'nr', '78,41,78').returncode, 0)
            self.assertEqual((self.state / 'nr').read_text(), '41,78')
            r = self.apply(shell, 'cell', 'nr:627264,393')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.state / 'cell').read_text(), 'lte:1650,10\nnr:627264,393\n')
            self.assertEqual(self.apply(shell, 'cell', 'off-nr').returncode, 0)
            self.assertEqual((self.state / 'cell').read_text(), 'lte:1650,10\n')
            self.assertEqual(self.apply(shell, 'cell', 'off').returncode, 0)
            self.assertEqual((self.state / 'cell').read_text(), '')

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_job_completion_and_status_have_no_at_for_auto_apply(self):
        for shell in self.each_shell():
            self.reset()
            start = self.script(shell, self.lock, 'start', 'auto_apply', 'off', **self.extra)
            job = json.loads(start.stdout)
            self.assertEqual(job['ok'], 1, start.stderr)
            self.assertRegex(job['id'], r'^[A-Za-z0-9]{10}$')
            result = {}
            for _ in range(50):
                result = json.loads(self.script(shell, self.lock, 'status', job['id'], **self.extra).stdout)
                if result.get('state') in ('done','error'): break
                time.sleep(.02)
            self.assertEqual(result['state'], 'done', result)
            self.assertEqual(result['ok'], 1)
            self.assertEqual((self.state / 'auto_apply').read_text(), 'off')
            self.assertEqual((self.tmp / 'commands').read_text(), '')

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_expired_missing_and_dead_job_results_are_explicit(self):
        for shell in self.each_shell():
            for id, age, pid in [('a'*10, 300, '1'), ('b'*10, 5, '99999999')]:
                path = self.run / 'lock-jobs' / id
                path.mkdir(parents=True, exist_ok=True)
                path.joinpath('result').write_text(json.dumps(dict(id=id, state='running')))
                path.joinpath('started').write_text(str(int(float(Path('/proc/uptime').read_text().split()[0]))-age))
                path.joinpath('pid').write_text(pid)
                r = self.script(shell, self.lock, 'status', id, **self.extra)
                self.assertEqual(json.loads(r.stdout)['state'], 'error', r)
            for id in ('../lock.json', 'missing000'):
                r = self.script(shell, self.lock, 'status', id, **self.extra)
                self.assertEqual(json.loads(r.stdout)['state'], 'error')

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_job_reports_real_modem_failure(self):
        for shell in self.each_shell():
            self.reset(reject=True)
            job = json.loads(self.script(shell, self.lock, 'start', 'endc', 'off', **self.extra).stdout)
            for _ in range(50):
                result = json.loads(self.script(shell, self.lock, 'status', job['id'], **self.extra).stdout)
                if result['state'] in ('done','error'): break
                time.sleep(.02)
            self.assertEqual(result['state'], 'error')
            self.assertEqual(result['ok'], 0)
            self.assertIn('模组拒绝', result['error'])
            self.assertFalse((self.state / 'endc').exists())

    @requires('linux', why='the lock jobs read /proc/uptime and the boot id and parse replies with BusyBox or GNU awk')
    def test_dead_mutex_reclaimed_but_live_owner_not_removed(self):
        for shell in self.each_shell():
            mutex = self.tmp / 'mutex'
            mutex.mkdir(exist_ok=True)
            (mutex / 'pid').write_text('99999999')
            self.assertEqual(self.apply(shell, 'endc', 'on').returncode, 0)
            mutex.mkdir(exist_ok=True)
            (mutex / 'pid').write_text('1')
            self.reset()
            r = self.apply(shell, 'endc', 'off')
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual((mutex / 'pid').read_text(), '1')
            self.assertEqual((self.tmp / 'commands').read_text(), '')
            shutil.rmtree(mutex)


class LockFrontend(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_result_waiter(self):
        r = subprocess.run(['node', str(TOP / 'tests/dashboard_lock_jobs.js')], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_packaging_and_no_timestamp_success(self):
        for name in ('home', 'locks'):
            src = (LIB.parents[3] / f'htdocs/luci-static/resources/view/mu300/{name}.js').read_text()
            self.assertNotIn('readback(Date.now()', src)
            self.assertNotIn('35000', src)
        for path in ('tools/build-openwrt-tf-magisk.sh','tools/make-release.sh'):
            for name in ('lock-apply.sh','lock-jobs.sh'):
                self.assertIn('/unisoc-modem/'+name, (TOP / path).read_text())
