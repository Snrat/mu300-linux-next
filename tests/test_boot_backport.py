"""Boot ordering and readiness checks with private command/file fixtures only."""
import json
import os
import re
import shutil
import subprocess
import signal
import time
import tempfile
import unittest
from pathlib import Path
from helpers import TOP, BIN, ShellTest, requires, ucode

class HardwareOrdering(ShellTest):
    def setUp(self):
        super().setUp()
        for name in ['led-status','extra-modules','zram-start','wifi-start','regdb-load','openwrt-wifi-config','mu300-nfc']:
            self.stub(name,'echo "'+name+'" >> "$STUBLOG/order"\nexit 0')
        self.stub('openwrt-board-check','echo board-check >> "$STUBLOG/order"; exit "${BOARD_FAIL:-0}"')
        self.stub('wifi-ready','exit "${READY_FAIL:-0}"')
        self.stub('wifi-client','[ "$1" = owns-radio ] || exit 90; exit "${OWNS:-1}"')
        self.stub('uci','echo CN')
        self.stub('iw','echo "iw:$*" >> "$STUBLOG/order"; echo "country CN:"')
        self.stub('wifi','echo "wifi:$*" >> "$STUBLOG/order"')
        self.stub('sha256sum','echo "${CONFIG_HASH:-same}"')
        source=(TOP/'openwrt/overlay/etc/init.d/mu300-hw').read_text()
        source=source.replace('/tmp/mu300-',str(self.tmp)+'/mu300-').replace('/opt/mu300/bin/',str(self.stubs)+'/')
        source=source.replace('sha256sum ',str(self.stubs/'sha256sum')+' ')
        self.code=source+'\nhw_bringup\n'

    def test_rules_precede_phy_and_ready_ap_is_not_restarted(self):
        for shell in self.each_shell():
            (self.tmp/'order').unlink(missing_ok=True)
            r=self.sh(shell,self.code);self.assertEqual(r.returncode,0,r.stderr)
            events=(self.tmp/'order').read_text().splitlines()
            self.assertLess(events.index('board-check'),events.index('wifi-start'))
            self.assertLess(events.index('regdb-load'),events.index('wifi-start'))
            self.assertLess(events.index('wifi-start'),events.index('extra-modules'))
            self.assertNotIn('wifi:down',events);self.assertNotIn('wifi:up',events)

    def test_unready_ap_reconciles_once_and_invalid_board_stops_bringup(self):
        for shell in self.each_shell():
            for fail in [0,1]:
                (self.tmp/'order').unlink(missing_ok=True)
                r=self.sh(shell,self.code,READY_FAIL=2,BOARD_FAIL=fail)
                events=(self.tmp/'order').read_text().splitlines()
                if fail:self.assertNotEqual(r.returncode,0);self.assertNotIn('wifi-start',events)
                else:self.assertEqual(events.count('wifi:down'),1);self.assertEqual(events.count('wifi:up'),1)

    def test_a_station_of_wifi_client_is_not_torn_down(self):
        # (U30 Air, fusion-1.3.4) scan mode and a joined network leave the hotspot off: netifd's radio is then "failed" (it
        # tried before the driver made phy0), and "wifi down" deleted the driver's station wlan0 - nothing made it again,
        # so scan mode could not list a single network. Neither an unready radio nor changed settings reconcile then.
        for shell in self.each_shell():
            (self.tmp/'order').unlink(missing_ok=True)
            r=self.sh(shell,self.code,READY_FAIL=2,OWNS=0);self.assertEqual(r.returncode,0,r.stderr)
            events=(self.tmp/'order').read_text().splitlines()
            self.assertNotIn('wifi:down',events);self.assertNotIn('wifi:up',events)
            self.assertIn('wifi-client holds the radio',(self.tmp/'mu300-wifi-start.log').read_text())
            # the boot service's hold of the hotspot (a commit of the wireless settings) landing during the bring-up
            self.stub('sha256sum','if [ -e "$STUBLOG/hashed" ]; then echo changed; else touch "$STUBLOG/hashed"; echo old; fi')
            for name in ('hashed','order'):(self.tmp/name).unlink(missing_ok=True)
            r=self.sh(shell,self.code,READY_FAIL=1,OWNS=0);self.assertEqual(r.returncode,0,r.stderr)
            self.assertNotIn('wifi:down',(self.tmp/'order').read_text().splitlines())
            self.stub('sha256sum','echo "${CONFIG_HASH:-same}"')
            # the hotspot's own boot is unchanged: an unready access point is still reconciled once
            (self.tmp/'order').unlink(missing_ok=True)
            r=self.sh(shell,self.code,READY_FAIL=2,OWNS=1)
            events=(self.tmp/'order').read_text().splitlines()
            self.assertEqual(events.count('wifi:down'),1);self.assertEqual(events.count('wifi:up'),1)

    def test_pending_ap_is_not_restarted_and_changed_settings_still_apply(self):
        for shell in self.each_shell():
            (self.tmp/'order').unlink(missing_ok=True)
            result=self.sh(shell,self.code,READY_FAIL=1)
            self.assertEqual(result.returncode,0,result.stderr)
            events=(self.tmp/'order').read_text().splitlines()
            self.assertNotIn('wifi:down',events);self.assertNotIn('wifi:up',events)
            # A changed configuration still needs one real application.
            self.stub('sha256sum', 'if [ -e "$STUBLOG/hashed" ]; then echo changed; else touch "$STUBLOG/hashed"; echo old; fi')
            (self.tmp/'hashed').unlink(missing_ok=True)
            (self.tmp/'order').unlink(missing_ok=True)
            result=self.sh(shell,self.code,READY_FAIL=1)
            self.assertEqual(result.returncode,0,result.stderr)
            events=(self.tmp/'order').read_text().splitlines()
            self.assertEqual(events.count('wifi:down'),1);self.assertEqual(events.count('wifi:up'),1)
            self.stub('sha256sum','echo "${CONFIG_HASH:-same}"')

    def test_country_already_matches_without_duplicate_request_and_restores_after_phy_reset(self):
        self.stub('sleep','echo "sleep:$*" >> "$STUBLOG/order"')
        self.code=self.code.replace('sleep ',str(self.stubs/'sleep')+' ')
        self.stub('iw', '''echo "iw:$*" >> "$STUBLOG/order"
case "$*" in
 "reg set CN") touch "$STUBLOG/reg-cn" ;;
 "reg get") if [ "${REG_NEVER_READY:-0}" = 0 ] && [ -e "$STUBLOG/reg-cn" ]; then echo "country CN:"; else echo "country 00:"; fi ;;
esac''')
        self.stub('wifi-start', '''echo wifi-start >> "$STUBLOG/order"
[ "${PHY_RESETS_REG:-0}" != 1 ] || rm -f "$STUBLOG/reg-cn"
exit 0''')
        for shell in self.each_shell():
            for reset, never in ((0,0),(1,0),(1,1)):
                (self.tmp/'order').unlink(missing_ok=True)
                (self.tmp/'reg-cn').unlink(missing_ok=True)
                result=self.sh(shell,self.code,PHY_RESETS_REG=reset,REG_NEVER_READY=never,READY_FAIL=1)
                self.assertEqual(result.returncode,0,result.stderr)
                events=(self.tmp/'order').read_text().splitlines()
                self.assertEqual(events.count('iw:reg set CN'),1+reset)
                self.assertEqual(events.count('sleep:1'),10 if never else 0)
                self.assertEqual(events.count('wifi:up'),1 if never else 0)

    def test_optional_modules_do_not_block_ap_and_nfc_waits_for_them(self):
        for shell in self.each_shell():
            gate=self.tmp/'extra-gate';gate.unlink(missing_ok=True);os.mkfifo(gate)
            (self.tmp/'order').unlink(missing_ok=True)
            done=self.tmp/'main-returned';done.unlink(missing_ok=True)
            self.stub('extra-modules','echo extras-start >> "$STUBLOG/order"; read -r line < "$STUBLOG/extra-gate"; echo extras-done >> "$STUBLOG/order"')
            with (self.tmp/'process.log').open('w') as output:
                process=subprocess.Popen(shell+['-c',self.code+'\necho done > "$STUBLOG/main-returned"\n'],
                                         env=self.env(READY_FAIL=2),stdout=output,stderr=output,start_new_session=True)
                try:
                    deadline=time.monotonic()+4
                    while not done.exists() and time.monotonic()<deadline:time.sleep(.02)
                    self.assertTrue(done.exists(),'AP reconciliation waited for optional modules')
                    events=(self.tmp/'order').read_text().splitlines()
                    self.assertIn('wifi:up',events)
                    self.assertNotIn('mu300-nfc',events)
                    with gate.open('w') as writer:writer.write('continue\n')
                    deadline=time.monotonic()+4
                    while time.monotonic()<deadline:
                        events=(self.tmp/'order').read_text().splitlines()
                        if events.count('mu300-nfc')==2:break
                        time.sleep(.02)
                    self.assertLess(events.index('openwrt-wifi-config'),events.index('mu300-nfc'))
                    self.assertLess(events.index('extras-done'),events.index('zram-start'))
                    self.assertLess(events.index('zram-start'),events.index('mu300-nfc'))
                    self.assertEqual(process.wait(timeout=2),0)
                finally:
                    try:os.killpg(process.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                    process.wait(timeout=2)

class WirelessInterfaceWait(ShellTest):
    def setUp(self):
        super().setUp()
        self.net=self.tmp/'net';self.net.mkdir()
        modules=self.tmp/'modules';modules.mkdir()
        for name in ('wcn_bsp','sprd_wlan_combo'):(modules/(name+'.ko')).touch()
        (self.tmp/'loaded').write_text('')
        self.stub('depmod','exit 0')
        self.stub('uname','echo test-kernel')
        self.stub('modprobe','exit 0')
        self.stub('insmod','echo insmod >> "$STUBLOG/loads"')
        self.stub('readiness-timer', '''[ "$1:$2" = usleep:100000 ] || exit 90
[ "${TIMER_FAIL:-0}" = 0 ] || exit 91
n=0; [ ! -f "$STUBLOG/ticks" ] || read -r n < "$STUBLOG/ticks"
n=$((n + 1)); echo "$n" > "$STUBLOG/ticks"
[ "$n" != "${READY_AFTER:-3}" ] || mkdir -p "$STUBLOG/net/wlan0"
exit 0''')
        source=(BIN/'wifi-start').read_text().replace('/opt/mu300/bin/',str(self.stubs)+'/')
        source=source.replace('/lib/modules/$(uname -r)',str(modules))
        source=source.replace(str(self.stubs/'busybox'),str(self.stubs/'readiness-timer'))
        source=source.replace('/proc/modules',str(self.tmp/'loaded'))
        source=source.replace('/sys/class/net',str(self.net))
        source=source.replace('/proc/mdbg/at_cmd',str(self.tmp/'no-at-cmd'))
        for command in ('depmod','modprobe','insmod'):
            source=source.replace(command+' ',str(self.stubs/command)+' ')
        self.code=source

    def test_stops_as_soon_as_interface_appears_and_preserves_timeout(self):
        for shell in self.each_shell():
            for ready_after,want in ((3,3),(0,300)):
                (self.net/'wlan0').rmdir() if (self.net/'wlan0').exists() else None
                (self.tmp/'ticks').unlink(missing_ok=True)
                result=self.sh(shell,self.code,READY_AFTER=ready_after)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(int((self.tmp/'ticks').read_text()),want)

    def test_loaded_driver_does_not_reload_and_timer_failure_is_reported(self):
        for shell in self.each_shell():
            (self.net/'wlan0').mkdir(exist_ok=True)
            (self.tmp/'loads').unlink(missing_ok=True)
            result=self.sh(shell,self.code)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertFalse((self.tmp/'loads').exists())
            (self.net/'wlan0').rmdir()
            result=self.sh(shell,self.code,TIMER_FAIL=1)
            self.assertEqual(result.returncode,91,result.stderr)


class WirelessReadiness(unittest.TestCase):
    def test_all_enabled_interfaces_and_user_disabled_radio(self):
        from native_dashboard_fixture import Snapshot
        cmd=ucode()
        if not cmd:self.skipTest('ucode required')
        with tempfile.TemporaryDirectory() as td:
            s=Snapshot(td)
            source=(BIN/'wifi-ready').read_text().replace("from 'ubus'","from './bus.uc'")
            source=source.replace('cursor()','cursor(getenv("MU300_DASH_CONFIG"))')
            script=s.module/'wifi-ready';script.write_text(source)
            def run(*args):
                (s.root/'rpc.json').write_text(json.dumps(s.responses))
                return subprocess.run(cmd+['--',str(script),*args],env=dict(os.environ,MU300_DASH_CONFIG=str(s.config),DASH_FIXTURE=td),capture_output=True,text=True,timeout=5)
            result=run();self.assertEqual(result.returncode,0,result.stderr)
            radio=s.responses['network.wireless.status']['radio0']
            radio['config']={'ssid':'private-ssid','key':'private-wifi-key'}
            diagnostic=run('--state')
            self.assertEqual(diagnostic.returncode,0,diagnostic.stderr)
            self.assertEqual(json.loads(diagnostic.stdout)['result'],0)
            self.assertNotIn('private-ssid',diagnostic.stdout)
            self.assertNotIn('private-wifi-key',diagnostic.stdout)
            s.responses['hostapd.wlan0.get_status']={'status':'DISABLED'};self.assertEqual(run().returncode,2)
            s.responses['hostapd.wlan0.get_status']={'status':'ENABLED'}
            radio=s.responses['network.wireless.status']['radio0']
            radio['pending']=True;self.assertEqual(run().returncode,1)
            radio['pending']=False;radio['retry_setup_failed']=True;self.assertEqual(run().returncode,2)
            radio['retry_setup_failed']=False;radio['up']=False;self.assertEqual(run().returncode,2)
            radio['autostart']=False;self.assertEqual(run().returncode,0)
            radio['autostart']=True;radio['up']=True
            (s.config/'wireless').write_text("config wifi-device 'radio0'\n option disabled '1'\n")
            self.assertEqual(run().returncode,0,'a disabled radio must stay disabled without a global restart')


class BootContracts(unittest.TestCase):
    def test_device_entrypoints_have_unix_line_endings(self):
        for name in ['boot/init','openwrt/build-rootfs.sh',
                     'openwrt/overlay/lib/preinit/04_mu300_early_leds',
                     'openwrt/overlay/lib/preinit/81_mu300_board_json',
                     'rootfs/overlay/opt/mu300/bin/openwrt-board-check',
                     'openwrt/overlay/etc/init.d/mu300-hw',
                     'openwrt/overlay/etc/init.d/mu300-service-cpus',
                     'rootfs/overlay/opt/mu300/bin/mu300-led',
                     'rootfs/overlay/opt/mu300/bin/mu300-modemd',
                     'rootfs/overlay/opt/mu300/bin/mu300-service-cpus',
                     'rootfs/overlay/opt/mu300/bin/wifi-ready',
                     'rootfs/overlay/opt/mu300/bin/sipa-dele-start']:
            self.assertNotIn(b'\r\n',(TOP/name).read_bytes(),name)

    def test_recovery_and_full_resume_wait_are_retained(self):
        init=(TOP/'boot/init').read_text()
        self.assertNotIn('.kmodloader-once',init)
        self.assertIn('head -c 1 /dev/random',init)
        self.assertIn('echo 4 > /proc/sys/kernel/printk',init)
        driver=(TOP/'upstream/port/drivers/pci/controller/dwc/pcie-sprd.c').read_text()
        probe=driver[driver.index('static int sprd_pcie_probe('):]
        self.assertIn('sprd_pcie_link_up_soon(pci)',probe)
        self.assertIn('dw_pcie_wait_for_link(pci)',driver[:driver.index('static int sprd_pcie_probe(')])
        self.assertIn('sprd_pcie_clear_unhandled_msi',driver)

class RunMount(unittest.TestCase):
    """dikeckaan/mu300-linux#453: a tmpfs mounted without a mode is 1777. Each of these /run mounts is moved
    into the system that boots, where any user could then take the names root services lock or mark with."""
    INITS = ('boot/init', 'platforms/ums9632/devices/u30pro/init', 'platforms/ums9632/devices/f50pro/ram-init')
    LINE = 'mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs /run'

    def test_every_initramfs_mounts_a_root_owned_run_that_the_system_keeps(self):
        for name in self.INITS:
            source = (TOP / name).read_text()
            self.assertEqual(re.findall(r'^\s*mount\b.*\s/run$', source, re.M), [self.LINE], name)
            self.assertRegex(source, r'mount --move /(run|\$path) /newroot/(run|\$path)', name)
        # The native PID 1 of the U30 Pro mounts its own /run (no initramfs, no move): already 0755, nosuid.
        stage0 = (TOP / 'platforms/ums9632/devices/u30pro/native/kernel/ums9632/native/stage0_linux.c').read_text()
        self.assertIn('mountfs("tmpfs","/run","mode=0755,', stage0)
        self.assertIn('mount(type, target, type, MS_NOSUID, options)', stage0)

    @requires('linux', 'busybox', 'unshare', why='mounts the tmpfs in a private user and mount namespace')
    def test_busybox_mount_accepts_the_line_and_gives_mode_0755(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = ('busybox ' + self.LINE[:-len('/run')] + '"$1" && busybox stat -c %a "$1" && '
                      'busybox awk -v m="$1" \'$5 == m { print $6 }\' /proc/self/mountinfo')
            result = subprocess.run(['unshare', '-rm', 'sh', '-c', script, 'run-mount', tmp],
                                    capture_output=True, text=True, timeout=30)
            if result.returncode and 'unshare' in result.stderr:
                self.skipTest('no unprivileged mount namespace here: ' + result.stderr.strip())
            self.assertEqual(result.returncode, 0, result.stderr)
            mode, options = result.stdout.split()
            self.assertEqual(mode, '755')
            self.assertTrue({'nosuid', 'nodev'} <= set(options.split(',')), options)


class EarlyLeds(ShellTest):
    def test_preinit_lights_before_usb_or_recorder_without_a_usb_interface(self):
        hooks=TOP/'openwrt/overlay/lib/preinit'
        self.assertLess('04_mu300_early_leds','05_mu300_early_recorder')
        for name in ('led-status','bootmark'):
            self.stub(name,'echo "'+name+' $*" >> "$STUBLOG/calls"')
        source=(hooks/'04_mu300_early_leds').read_text().replace('/opt/mu300/bin/',str(self.stubs)+'/')
        code='''boot_hook_add() { printf '%s %s' "$1" "$2"; }
'''+source+'\nmu300_early_leds\n'
        for shell in self.each_shell():
            (self.tmp/'calls').write_text('')
            result=self.sh(shell,code)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,'preinit_essential mu300_early_leds')
            self.assertEqual((self.tmp/'calls').read_text().splitlines(),
                             ['led-status boot','bootmark early-leds'])
        self.assertNotIn('led-status boot',(hooks/'06_mu300_early_usb').read_text())

class EarlyUsb(ShellTest):
    def test_the_gadgets_own_interface_gets_the_address_and_the_lease(self):
        # usb0 for NCM and ECM, rndis0 with RNDIS chosen (boot/init's early_net): the PC keeps its address from
        # switch_root until dnsmasq is up in both
        source=(TOP/'openwrt/overlay/lib/preinit/06_mu300_early_usb').read_text()
        net=self.tmp/'net';run=self.tmp/'run';busybox=self.tmp/'busybox'
        busybox.write_text('#!/bin/sh\necho "$*" >> "$STUBLOG/calls"\n');busybox.chmod(0o755)
        for old,new in (('/sys/class/net',str(net)),('/run/',str(run)+'/'),('/opt/mu300/bin/busybox',str(busybox))):
            self.assertIn(old,source);source=source.replace(old,new)
        code='boot_hook_add() { :; }\n'+source+'\nmu300_early_usb\nwait\n'
        for shell in self.each_shell():
            for present,nic in (('usb0','usb0'),('rndis0','rndis0'),('usb0 rndis0','usb0'),('eth0',None)):
                shutil.rmtree(net,ignore_errors=True);shutil.rmtree(run,ignore_errors=True);run.mkdir()
                (self.tmp/'calls').write_text('')
                for name in present.split():(net/name).mkdir(parents=True)
                result=self.sh(shell,code)
                self.assertEqual((result.returncode,result.stderr),(0,''))
                calls=(self.tmp/'calls').read_text().splitlines()
                if not nic:
                    self.assertEqual((calls,list(run.iterdir())),([],[]));continue
                self.assertEqual(calls,[f'ifconfig {nic} 192.168.77.1 netmask 255.255.255.0 up',f'udhcpd -f {run}/udhcpd-usb0.conf'])
                self.assertIn(f'\ninterface {nic}\n',(run/'udhcpd-usb0.conf').read_text())
                self.assertTrue((run/'mu300-early-udhcpd.pid').read_text().strip().isdigit())


class BoardJsonBeforeConfigGenerate(ShellTest):
    """81_mu300_board_json: after the root is mounted (80_mount_root), before OpenWrt's 82_config_generate generates a
    missing board.json and the configurations missing with it (test_board_recovery runs both in the OpenWrt image)."""
    def test_it_runs_between_mount_root_and_config_generate(self):
        # /etc/preinit sources /lib/preinit/* in glob order, and preinit_main's hooks run in the order they were added
        preinit=self.tmp/'preinit';preinit.mkdir()
        for name in ('82_config_generate','81_urandom_seed','80_mount_root','81_mu300_board_json','79_move_config'):
            (preinit/name).write_text('')
        for shell in self.each_shell():
            result=self.sh(shell,f'for f in "{preinit}"/*; do echo "${{f##*/}}"; done')
            self.assertEqual(result.stdout.split(),['79_move_config','80_mount_root','81_mu300_board_json',
                                                    '81_urandom_seed','82_config_generate'])

    def test_what_the_check_says_goes_to_the_kernel_log_and_preinit_goes_on(self):
        hook=TOP/'openwrt/overlay/lib/preinit/81_mu300_board_json'
        self.assertNotIn(b'\r\n',hook.read_bytes())
        source=hook.read_text().replace('/opt/mu300/bin/',str(self.stubs)+'/').replace('/dev/kmsg',str(self.tmp/'kmsg'))
        code='boot_hook_add() { printf "%s %s" "$1" "$2"; }\n'+source+'\nmu300_board_json; echo " rc=$?"\n'
        for out,status,logged in (('',0,''),('board.json was empty; OpenWrt generates it again',0,
                                              'mu300-board: board.json was empty; OpenWrt generates it again\n'),
                                  ('ucode unavailable; board.json not checked',1,
                                   'mu300-board: ucode unavailable; board.json not checked\n')):
            self.stub('openwrt-board-check',f'echo "$*" >> "$STUBLOG/args"\n[ -z "{out}" ] || echo "{out}" >&{2 if status else 1}\nexit {status}')
            for shell in self.each_shell():
                for f in ('args','kmsg'):(self.tmp/f).unlink(missing_ok=True)
                result=self.sh(shell,code)
                self.assertEqual((result.returncode,result.stdout),(0,'preinit_main mu300_board_json rc=0\n'),result.stderr)
                self.assertEqual((self.tmp/'args').read_text(),'--preinit\n')
                kmsg=self.tmp/'kmsg'
                self.assertEqual(kmsg.read_text() if kmsg.exists() else '',logged)


DELE_RESET='/sys/devices/platform/soc/soc:ipa-apb/soc:ipa-apb:sipa-dele/sipa_dele_reset'

class DelegateReadiness(ShellTest):
    def setUp(self):
        super().setUp()
        (self.tmp/'modules').mkdir();(self.tmp/'modules/sipa-dele.ko').write_text('test file only')
        (self.tmp/'loaded-modules').write_text('');(self.tmp/'tty').touch()
        node=self.tmp/'sysfs'/'cp';node.mkdir(parents=True)
        (node/'sipa_dele_wait').write_text('1\n')
        (node/'sipa_dele_ready').write_text('1\n')
        # the reset node the probe creates, and the image's own ueventd-perms.sh pointed at it
        self.reset=self.tmp/'device'/'sipa_dele_reset';self.reset.parent.mkdir()
        self.perms=self.tmp/'ueventd-perms.sh'
        self.perms.write_text((BIN/'ueventd-perms.sh').read_text().replace(DELE_RESET,str(self.reset)))
        self.stub('chown','echo "$*" >> "$STUBLOG/chowns"; exit "${CHOWN_FAIL:-0}"')
        self.stub('chmod','echo "$*" >> "$STUBLOG/chmods"')
        self.stub('logger','echo "$*" >> "$STUBLOG/logger"')
        self.stub('dmesg','echo unexpected >> "$STUBLOG/dmesg-calls"; exit 99')
        self.stub('uci',"case \"$*\" in *sim_slots) echo 2;; *data_sim) echo 0;; *) exit 1;; esac")
        self.stub('mu300-at',"""[ "$MU300_AT_DAEMON_ONLY" = 1 ] || exit 99
printf '%s %s\n' "$MU300_AT_DIR" "$*" >> "$STUBLOG/at-calls"
case "$MU300_AT_DIR:$*" in
 /run/mu300-at:*'AT+SPACTCARD=0;+CGATT?'|/run/mu300-at4:*'AT+SPACTCARD=1;+CGATT?') ;;
 *) exit 98;;
esac
printf '+CGATT: %s\\n' "${ATTACHED:-1}"
""")
        self.stub('cat',"""case "$1" in
 */sipa_dele_wait)
  echo wait >> "$STUBLOG/gate-calls"
  [ "${GATE_FAIL:-0}" = 0 ] || exit 1
  ;;
esac
exec /bin/cat "$@"
""")
        self.stub('insmod',f'''echo load >> "$STUBLOG/loads"
[ "${{LOAD_FAIL:-0}}" = 0 ] || exit 1
[ -n "${{NO_NODE:-}}" ] || : > "{self.reset}"''')
        self.stub('sleep','echo "$1" >> "$STUBLOG/sleeps"; echo "1.0 0" > "$STUBLOG/uptime"')
        source=(BIN/'sipa-dele-start').read_text().replace(DELE_RESET,str(self.reset))
        source=source.replace('/lib/modules/$(uname -r)',str(self.tmp/'modules'))
        source=source.replace('/proc/modules',str(self.tmp/'loaded-modules')).replace('/proc/uptime',str(self.tmp/'uptime'))
        source=source.replace('/dev/stty_nr1',str(self.tmp/'tty')).replace('[ -c ','[ -f ')
        for command in ['mu300-at','insmod','dmesg','sleep','cat']:
            source=source.replace(command+' ',str(self.stubs/command)+' ')
        source=source.replace('${MU300_SIM_ENV_LIB:-/opt/mu300/bin/mu300-sim-env}',str(BIN/'mu300-sim-env'))
        source=source.replace('${MU300_DELE_SYSFS:-/sys/bus/platform/drivers/sipa_delegate}',str(self.tmp/'sysfs'))
        self.code=source

    def run_delegate(self,shell,node=False,**env):
        for name in ['loads','sleeps','at-calls','gate-calls','dmesg-calls','chowns','chmods','logger']:
            (self.tmp/name).unlink(missing_ok=True)
        # a node there before the load only when the module is already in
        self.reset.unlink(missing_ok=True)
        if node:self.reset.touch()
        (self.tmp/'uptime').write_text('0.0 0')
        return self.sh(shell,self.code,MU300_DELE_WAIT=1,MU300_UEVENTD_PERMS=self.perms,**env)

    def lines(self,name):
        p=self.tmp/name
        return p.read_text().splitlines() if p.exists() else []

    def test_reset_node_gets_the_ueventd_owner_once_the_module_is_in(self):
        # modem_control (uid 1000) writes sipa_dele_reset at a CP restart; ueventd-perms.sh ran at boot, before
        # the node existed (h2ch: Permission denied, kanoqwq/mu300-linux#25)
        for shell in self.each_shell():
            p=self.run_delegate(shell)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual(self.lines('loads'),['load'])
            # exactly that node's rule of the file, after the load created the node
            self.assertEqual(self.lines('chowns'),[f'1000:1000 {self.reset}'])
            self.assertEqual((self.lines('chmods'),self.lines('logger')),([],[]))
            # a redial with the module in: the same rule, no load
            (self.tmp/'loaded-modules').write_text('sipa_dele 123 0\n')
            p=self.run_delegate(shell,node=True)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual((self.lines('loads'),self.lines('chowns')),([],[f'1000:1000 {self.reset}']))
            (self.tmp/'loaded-modules').write_text('')

    def test_reset_node_failures_are_reported_and_the_data_path_goes_on(self):
        rules=self.perms.read_text()
        for shell in self.each_shell():
            for env,message in ((dict(CHOWN_FAIL=1),'failed: modem_control cannot write it'),
                                (dict(NO_NODE=1),f'no {self.reset} after the delegate probe')):
                p=self.run_delegate(shell,**env)
                self.assertEqual(p.returncode,0,p.stderr)
                self.assertIn('delegate channel and resource callbacks ready',p.stdout)
                self.assertIn(message,p.stdout)
                self.assertTrue(any(message in l for l in self.lines('logger')),self.lines('logger'))
            self.perms.write_text(rules.replace(f'for n in {self.reset}; do','for n in /elsewhere; do'))
            p=self.run_delegate(shell)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn(f'no ownership rule for {self.reset} in {self.perms}',p.stdout)
            self.assertEqual(self.lines('chowns'),[])
            self.perms.write_text(rules)

    def test_the_image_rule_for_the_reset_node_is_the_vendor_init_chown(self):
        # what sipa-dele-start applies; both copies are the same generated file
        for path in (BIN/'ueventd-perms.sh',TOP/'android-vendor/ueventd-perms.sh'):
            rules=[l for l in path.read_text().splitlines() if f'for n in {DELE_RESET}; do ' in l]
            self.assertEqual(rules,[f'for n in {DELE_RESET}; do [ -e "$n" ] && chown 1000:1000 "$n"; done'],path)

    def test_packet_attach_and_handshake_finish_without_fixed_delay(self):
        for shell in self.each_shell():
            p=self.run_delegate(shell)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertEqual((self.tmp/'loads').read_text().splitlines(),['load'])
            self.assertFalse((self.tmp/'sleeps').exists())
            self.assertFalse((self.tmp/'dmesg-calls').exists())
            self.assertEqual((self.tmp/'gate-calls').read_text().splitlines(),['wait'])

    def test_no_packet_attach_never_loads_and_load_failure_is_not_success(self):
        for shell in self.each_shell():
            p=self.run_delegate(shell,ATTACHED=0)
            self.assertNotEqual(p.returncode,0);self.assertFalse((self.tmp/'loads').exists())
            p=self.run_delegate(shell,LOAD_FAIL=1)
            self.assertNotEqual(p.returncode,0);self.assertNotIn('channel and resource callbacks ready',p.stdout)

    def test_sim2_attach_uses_sim2_owner_and_explicit_scope(self):
        for shell in self.each_shell():
            p=self.run_delegate(shell,MU300_SIM_SLOT=1)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn('/run/mu300-at4', (self.tmp/'at-calls').read_text())
            self.assertIn('AT+SPACTCARD=1;+CGATT?',(self.tmp/'at-calls').read_text())
            self.assertNotIn('SPACTCARD=0',(self.tmp/'at-calls').read_text())

    def test_failed_or_missing_handshake_is_not_success(self):
        for shell in self.each_shell():
            p=self.run_delegate(shell,GATE_FAIL=1)
            self.assertNotEqual(p.returncode,0)
            self.assertIn('handshake not ready',p.stdout)
            node=self.tmp/'sysfs/cp/sipa_dele_wait'
            node.rename(node.with_suffix('.saved'))
            p=self.run_delegate(shell)
            self.assertNotEqual(p.returncode,0)
            self.assertIn('matching delegate module required',p.stdout)
            node.with_suffix('.saved').rename(node)

    def test_loaded_module_still_requires_handshake_but_no_more_at(self):
        for shell in self.each_shell():
            (self.tmp/'loaded-modules').write_text('sipa_dele 123 0\n')
            for fail in (0,1):
                p=self.run_delegate(shell,GATE_FAIL=fail)
                self.assertEqual(p.returncode==0,fail==0,p.stderr)
                self.assertFalse((self.tmp/'loads').exists())
                self.assertFalse((self.tmp/'at-calls').exists())
            (self.tmp/'loaded-modules').write_text('')

    def test_invalid_handshake_value_is_not_success(self):
        for shell in self.each_shell():
            node=self.tmp/'sysfs/cp/sipa_dele_wait'
            for value in ('0\n','2\n','-19\n',''):
                node.write_text(value)
                self.assertNotEqual(self.run_delegate(shell).returncode,0)
            node.write_text('1\n')
