"""Execute the real ucode backend in an isolated OpenWrt ARM64 container.

Set MU300_CHARGE_TEST_IMAGE to a locally built OpenWrt image with ucode/fs/uci.
No device access or external network is used.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid

TOP = Path(__file__).resolve().parents[1]
ROOT = TOP/'openwrt/luci-app-mu300/root'
IMAGE = os.environ.get('MU300_CHARGE_TEST_IMAGE')


@unittest.skipUnless(IMAGE and shutil.which('docker'), 'Set MU300_CHARGE_TEST_IMAGE to run actual OpenWrt ucode')
class ChargeControl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='mu300-charge-')
        cls.fixture = Path(cls.temp.name)
        # The scripts as the image has them: git keeps most of them 0644, and the build makes every file of this
        # directory 0755 (openwrt/build-rootfs.sh), so the watcher's own call of `charge apply` runs as on a device.
        cls.scripts_temp = tempfile.TemporaryDirectory(prefix='mu300-charge-libexec-')
        cls.scripts = Path(cls.scripts_temp.name)/'unisoc-modem'
        shutil.copytree(ROOT/'usr/libexec/unisoc-modem', cls.scripts)
        for path in cls.scripts.rglob('*'):
            if path.is_file():
                path.chmod(0o755)
        # The request, charge.uc's reply and its exit status pass through files here: see call().
        cls.io_temp = tempfile.TemporaryDirectory(prefix='mu300-charge-io-')
        cls.io = Path(cls.io_temp.name)
        cls.container = 'mu300-charge-test-'+uuid.uuid4().hex[:8]
        subprocess.run(['docker','run','-d','--name',cls.container,'--network','none','--platform','linux/arm64',
                        '-v',str(ROOT)+':/feature:ro','-v',str(cls.fixture)+':/fixture',
                        '-v',str(cls.scripts)+':/usr/libexec/unisoc-modem:ro','-v',str(cls.io)+':/io',
                        IMAGE,'/bin/sleep','3600'],check=True,stdout=subprocess.DEVNULL)

    @classmethod
    def tearDownClass(cls):
        subprocess.run(['docker','rm','-f',cls.container],check=True,stdout=subprocess.DEVNULL)
        cls.temp.cleanup()
        cls.scripts_temp.cleanup()
        cls.io_temp.cleanup()

    def setUp(self):
        for path in self.fixture.iterdir():
            if path.is_dir():shutil.rmtree(path)
            else:path.unlink()
        self.config = self.fixture/'config'
        self.config.mkdir()
        shutil.copy2(ROOT/'etc/config/mu300-charge',self.config/'mu300-charge')
        self.sys = self.fixture/'power'
        self.charger = self.sys/'bq256xx-charger'
        self.battery = self.sys/'sc27xx-fgu'
        self.charger.mkdir(parents=True);self.battery.mkdir()
        for name,value in {'charge_type':'Fast','online':'1','status':'Charging','usb_type':'[SDP] DCP',
                           'input_current_limit':'2000000'}.items():self.write(self.charger/name,value)
        for name,value in {'capacity':'76','current_now':'500000','present':'1','calibrate':'untouched'}.items():
            self.write(self.battery/name,value)

    def write(self,path,value):path.write_text(str(value)+'\n')

    def call(self,action='get',data=None,board='u30air'):
        # charge.uc reads the request from a file and writes its reply and exit status to files, not through the
        # stdio of `docker exec -i`. podman's exec (6.1.4 with conmon 2.2.1) can drop a command's whole output and
        # still report exit 0: if the command ends before conmon has read the stdin podman sent, conmon closes the
        # SOCK_SEQPACKET attach socket with those bytes unread, the kernel resets podman's end, and a read then gets
        # ECONNRESET ahead of the output already queued, which podman takes for the end of the output. charge.uc
        # reads stdin only for `configure`, so any other call could lose its reply under load. Without -i podman
        # sends nothing on that socket; a call whose command never ran leaves no status file and fails here.
        for name in ('reply','error','status'):(self.io/name).unlink(missing_ok=True)
        (self.io/'request').write_text(json.dumps(data or {}))
        cmd=['docker','exec',self.container,'env','MU300_CHARGE_CONFIG=/fixture/config',
             'MU300_CHARGE_SYS=/fixture/power','MU300_CHARGE_STATE=/fixture/state.json',
             'MU300_CHARGE_TYPEC=/fixture/typec','MU300_CHARGE_DEVICE='+board,
             'MU300_CHARGE_POLICY=/fixture/host_policy',
             '/bin/sh','-c','"$@" </io/request >/io/reply 2>/io/error; echo $? >/io/status','sh',
             '/usr/bin/ucode','/feature/usr/libexec/unisoc-modem/charge.uc',action]
        r=subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=15)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertTrue((self.io/'status').exists(),'docker exec did not run charge.uc: '+r.stderr)
        error=(self.io/'error').read_text()
        self.assertEqual((self.io/'status').read_text().strip(),'0',error)
        reply=(self.io/'reply').read_text()
        self.assertTrue(reply.strip(),'charge.uc printed nothing: '+error)
        result=json.loads(reply)
        self.assertEqual((self.charger/'input_current_limit').read_text().strip(),'2000000')
        self.assertEqual((self.battery/'calibrate').read_text().strip(),'untouched')
        return result

    def configure(self,**change):
        return self.call('configure',dict(enabled='1',start='70',stop='80',**change))

    def test_default_read_only_and_no_battery_boards(self):
        self.assertTrue(self.call()['available'])
        self.assertEqual(self.call()['health'],'')
        for health in ('Hot','Cold','Good'):        # the charger's word on the battery's temperature
            self.write(self.charger/'health',health);self.assertEqual(self.call()['health'],health)
        self.assertFalse((self.fixture/'state.json').exists())
        for board in ('f50','v50','unknown'):
            self.assertFalse(self.call(board=board)['supported'])
            self.assertEqual(self.call('pause',board=board)['error'],'charge_unavailable')
        self.assertEqual((self.charger/'charge_type').read_text().strip(),'Fast')

    def test_limit_hysteresis_and_persistence(self):
        self.write(self.battery/'capacity',90)
        self.assertTrue(self.configure()['stopped'])
        self.assertEqual((self.charger/'charge_type').read_text(),'N/A')
        self.write(self.battery/'capacity',75)
        self.assertTrue(self.call('apply')['stopped'])
        self.write(self.battery/'capacity',70)
        self.assertFalse(self.call('apply')['stopped'])
        self.assertEqual((self.charger/'charge_type').read_text(),'Fast')
        self.assertTrue(self.call()['enabled'])

    def test_power_on_persisted_optional_for_older_clients(self):
        self.assertFalse(self.call()['power_on'])
        self.assertFalse(self.configure(power_on='0')['power_on'])
        self.assertFalse(self.call()['power_on'])
        # Existing callers that only change thresholds preserve the boot choice.
        self.assertFalse(self.configure()['power_on'])
        self.assertTrue(self.configure(power_on='1')['power_on'])
        for board in ('f50', 'v50', 'unknown'):
            before=(self.config/'mu300-charge').read_bytes()
            self.assertFalse(self.call('configure',dict(enabled='0',start='70',stop='80',power_on='0'),board=board)['ok'])
            self.assertEqual((self.config/'mu300-charge').read_bytes(),before)

    def test_manual_pause_resume_and_boot_apply(self):
        self.assertTrue(self.call('pause')['paused'])
        (self.fixture/'state.json').unlink()
        self.write(self.charger/'charge_type','Fast')
        self.assertTrue(self.call('apply')['stopped'])
        self.assertEqual((self.charger/'charge_type').read_text(),'N/A')
        self.assertFalse(self.call('resume')['stopped'])

    def test_charge_once_returns_to_limit_after_real_full(self):
        self.write(self.battery/'capacity',95)
        self.assertTrue(self.configure()['stopped'])
        self.assertFalse(self.call('full_once')['stopped'])
        self.write(self.battery/'capacity',100)
        self.write(self.charger/'status','Charging')
        self.assertTrue(self.call('apply')['full_once'])
        self.write(self.charger/'status','Full')
        full=self.call('apply')
        self.assertFalse(full['full_once']);self.assertTrue(full['stopped'])

    def test_the_kernel_expired_mode_rests_while_these_settings_own_the_charger(self):
        # charger_policy_service (U30 Air): host_policy is Y/N when read back, written as 1/0
        policy=self.fixture/'host_policy'
        self.write(policy,'N')
        self.call('apply')
        self.assertEqual(policy.read_text().strip(),'N')          # default settings: the stock behaviour, untouched
        self.write(self.battery/'capacity',90)
        self.assertTrue(self.configure()['stopped'])
        self.assertEqual(policy.read_text(),'1')
        self.assertEqual((self.charger/'charge_type').read_text(),'N/A')
        self.write(policy,'Y')                                      # as the kernel shows it
        self.call('apply')
        self.assertEqual(policy.read_text().strip(),'Y')          # no rewrite while it is already ours
        self.assertFalse(self.call('configure',dict(enabled='0',start='70',stop='80'))['stopped'])
        self.assertEqual((self.charger/'charge_type').read_text(),'Fast')
        self.assertEqual(policy.read_text(),'0')                  # handed back after our own resume
        self.assertTrue(self.call('pause')['stopped'])
        self.assertEqual(policy.read_text(),'1')
        self.assertFalse(self.call('resume')['stopped'])
        self.assertEqual(policy.read_text(),'0')
        self.call('full_once')
        self.assertEqual(policy.read_text(),'1')
        # a pause kept pending while the port sources OTG power stays ours
        self.write(policy,'N')
        self.configure()
        self.assertEqual(policy.read_text(),'1')
        self.write(self.charger/'usb_type','[ACA]')
        self.call('configure',dict(enabled='0',start='70',stop='80'))
        self.assertTrue(json.loads((self.fixture/'state.json').read_text())['pending'])
        self.assertEqual(policy.read_text(),'1')
        # the U30 Pro has no such policy
        self.write(policy,'N')
        self.call('pause',board='u30pro')
        self.assertEqual(policy.read_text().strip(),'N')

    def test_early_hardware_full_is_not_the_user_limit(self):
        # A charger reporting Full below the configured SOC threshold must
        # not become a policy-owned stop or clear a one-time full request.
        self.write(self.battery/'capacity',84)
        self.write(self.charger/'status','Full')
        result=self.call('configure',dict(enabled='1',start='70',stop='90'))
        self.assertFalse(result['stopped'])
        self.assertEqual((self.charger/'charge_type').read_text().strip(),'Fast')
        self.assertFalse(self.call('full_once')['stopped'])
        self.assertTrue(self.call('apply')['full_once'])

    def test_disable_limit_releases_owned_pause(self):
        self.write(self.battery/'capacity',90)
        self.configure()
        result=self.call('configure',dict(enabled='0',start='70',stop='80'))
        self.assertFalse(result['stopped'])
        self.assertEqual((self.charger/'charge_type').read_text(),'Fast')

    def test_bad_input_does_not_change_config_or_hardware(self):
        initial=(self.config/'mu300-charge').read_bytes()
        for body in [dict(enabled='1',start='80',stop='80'),dict(enabled='1',start='1',stop='80'),
                     dict(enabled='1',start='70',stop='101'),dict(enabled='1;reboot',start='70',stop='80'),
                     dict(enabled=True,start='70',stop='80')]:
            self.assertFalse(self.call('configure',body)['ok'])
            self.assertEqual((self.config/'mu300-charge').read_bytes(),initial)
            self.assertEqual((self.charger/'charge_type').read_text().strip(),'Fast')

    def test_invalid_power_on_leaves_settings_untouched(self):
        before=(self.config/'mu300-charge').read_bytes()
        for value in ('2', '-1', '1;reboot', True):
            self.assertFalse(self.configure(power_on=value)['ok'])
            self.assertEqual((self.config/'mu300-charge').read_bytes(),before)

    def test_otg_source_keeps_pause_until_power_sink_returns(self):
        self.call('pause')
        self.write(self.charger/'usb_type','SDP [ACA]')
        result=self.call('resume')
        self.assertTrue(result['pending'])
        self.assertEqual((self.charger/'charge_type').read_text(),'N/A')
        self.write(self.charger/'usb_type','[SDP] ACA')
        self.assertFalse(self.call('apply')['stopped'])
        self.assertEqual((self.charger/'charge_type').read_text(),'Fast')

    def test_unavailable_battery_is_not_a_percentage(self):
        self.write(self.battery/'capacity','invalid')
        self.assertIsNone(self.call()['capacity'])
        self.assertEqual(self.call('pause')['error'],'charge_unavailable')

    def test_native_screen_resume_preserves_limit_and_otg_guard(self):
        self.charger.rename(self.sys/'u30pro-charger-master')
        self.battery.rename(self.sys/'u30pro-battery')
        self.charger=self.sys/'u30pro-charger-master';self.battery=self.sys/'u30pro-battery'
        self.write(self.charger/'charge_behaviour','auto')
        self.write(self.battery/'capacity',90)
        r=self.call('configure',dict(enabled='1',start='70',stop='80'),board='u30pro')
        self.assertFalse(r['paused']);self.assertEqual(r['reason'],'limit')
        self.assertEqual((self.charger/'charge_behaviour').read_text(),'inhibit-charge')
        self.assertTrue(self.call('pause',board='u30pro')['paused'])
        r=self.call('resume',board='u30pro')
        self.assertFalse(r['paused']);self.assertTrue(r['enabled']);self.assertTrue(r['stopped'])
        self.assertEqual(r['reason'],'limit')
        self.assertEqual((self.charger/'charge_behaviour').read_text(),'inhibit-charge')
        self.assertFalse(self.call(board='u30pro')['paused'])
        self.write(self.battery/'capacity',70)
        self.call('pause',board='u30pro')
        self.write(self.charger/'usb_type','SDP [ACA]')
        r=self.call('resume',board='u30pro')
        self.assertFalse(r['paused']);self.assertTrue(r['pending'])
        self.assertEqual((self.charger/'charge_behaviour').read_text(),'inhibit-charge')
        self.write(self.charger/'usb_type','[SDP] ACA')
        self.assertFalse(self.call('apply',board='u30pro')['stopped'])
        self.assertEqual((self.charger/'charge_behaviour').read_text(),'auto')

    def test_real_watch_receives_events_and_checks_soc_without_events(self):
        # charge-watch.uc checks the SOC every 30 s, the first time 30 s after it has set up its event listener.
        # The deadlines below follow from that interval, not from how fast emulated ARM processes start: under
        # load a `docker exec` alone can take seconds, and the former 3 s limits failed then.
        period=30
        self.assertIn('check.set(30000)',(self.scripts/'charge-watch.uc').read_text())
        docker=['docker','exec',self.container]
        # The base image has not run procd, which normally creates /run.
        subprocess.run(docker+['/bin/sh','-c','mkdir -p /run /var/run/ubus; /sbin/ubusd >/tmp/charge-ubus.log 2>&1 &'],check=True)
        for attempt in range(30):
            if subprocess.run(docker+['ubus','list'],capture_output=True).returncode==0:break
            time.sleep(.1)
        else:self.fail('Fixture ubus did not start')
        self.write(self.battery/'capacity',90)
        self.configure()
        # A shell whose exec comes after the cleanup below finds /io/watch.stop and leaves no watcher behind.
        command=('echo $$ > /fixture/watch.pid; [ ! -e /io/watch.stop ] || exit 0; '
                 'exec env MU300_CHARGE_CONFIG=/fixture/config '
                 'MU300_CHARGE_SYS=/fixture/power MU300_CHARGE_STATE=/fixture/state.json '
                 'MU300_CHARGE_TYPEC=/fixture/typec MU300_CHARGE_DEVICE=u30air '
                 '/usr/bin/ucode /usr/libexec/unisoc-modem/charge-watch.uc')
        watch_log=self.fixture/'watch.log'
        errors=watch_log.open('wb');self.addCleanup(errors.close)
        launched=time.monotonic()
        watcher=subprocess.Popen(docker+['/bin/sh','-c',command],stdout=subprocess.PIPE,stderr=errors)
        def wait_for(predicate,deadline,what):
            # Returns when the predicate was last seen false (None if never) and when it was seen true.
            before=None
            while True:
                if watcher.poll() is not None:self.fail('The watcher exited: '+watch_log.read_text())
                start=time.monotonic()
                if predicate():return before,time.monotonic()
                if start>=deadline:self.fail(what+' did not happen in time: '+watch_log.read_text())
                before=start;time.sleep(.1)
        charge_type=lambda:(self.charger/'charge_type').read_text()
        try:
            wait_for(lambda:(self.fixture/'watch.pid').exists(),launched+period,'The watcher start')
            # Real FGU percentages do not generate regular change events. No event is sent before this check, and
            # charge-watch.uc's first SOC check cannot come before `launched + period`.
            self.write(self.battery/'capacity',70)
            before,seen=wait_for(lambda:charge_type()=='Fast',launched+3*period,'The first SOC check')
            self.assertGreaterEqual(seen,launched+period,'The charger changed before the first SOC check could run')
            # The listener has existed since before that check, so one event is enough. The next SOC check comes
            # at least one period after the write just seen: a change before then is the reply to the event.
            next_check=max(before or launched,launched+period)+period
            written=time.monotonic();self.write(self.battery/'capacity',90)
            subprocess.run(docker+['ubus','send','mu300.charge','{}'],check=True)
            before,seen=wait_for(lambda:charge_type()=='N/A',next_check,'The reaction to the event')
            self.assertLess(seen,next_check,'The charger changed only by the time of the next SOC check')
            # After an event the SOC checks go on: with no further event, the next one comes a period after it.
            replied=max(before or written,written)
            self.write(self.battery/'capacity',70)
            _,seen=wait_for(lambda:charge_type()=='Fast',seen+3*period,'The SOC check after the event')
            self.assertGreaterEqual(seen,replied+period,'The charger changed before the next SOC check could run')
        finally:
            (self.io/'watch.stop').touch()
            if (self.fixture/'watch.pid').exists():
                subprocess.run(docker+['/bin/busybox','kill','-TERM',(self.fixture/'watch.pid').read_text().strip()],check=False)
            try:watcher.communicate(timeout=period)
            except subprocess.TimeoutExpired:
                # Do not hide the failure that brought us here behind this one; the assertion below reports it.
                # Nor leave a watcher applying the policy in the next tests' fixture.
                subprocess.run(docker+['/bin/sh','-c','kill $(pgrep -f "[c]harge-watch.uc") 2>/dev/null'],check=False)
                watcher.kill();watcher.communicate()
        self.assertEqual(watcher.returncode,0)


if __name__=='__main__':unittest.main()
