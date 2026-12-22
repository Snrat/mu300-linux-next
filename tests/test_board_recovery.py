"""Generated board metadata recovery with OpenWrt's real ucode parser.

MU300_WRT_IMAGE=mu300-openwrt-base:25.12.5 python -m unittest discover -s tests -p test_board_recovery.py

At bring-up (mu300-hw) openwrt-board-check replaces an invalid board.json with board_detect's. In preinit
(lib/preinit/81_mu300_board_json, --preinit) it sets an empty or unreadable one aside before OpenWrt's 82_config_generate,
so that OpenWrt generates it, and the network and system configurations that are missing, on that boot: a first boot
that lost power after board_detect left board.json empty (fusion-1.3.4, emulator, 2026-12-21), and the next boot
generated nothing, so odhcpd's first-boot defaults turned the LAN's DHCP off for good.
"""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

from helpers import ucode

TOP=Path(__file__).resolve().parents[1]
SCRIPT=TOP/'rootfs/overlay/opt/mu300/bin/openwrt-board-check'
HOOK=TOP/'openwrt/overlay/lib/preinit/81_mu300_board_json'
DEFAULTS=TOP/'openwrt/overlay/etc/uci-defaults/90-mu300'
IMAGE=os.environ.get('MU300_WRT_IMAGE')

@unittest.skipUnless(IMAGE and shutil.which('docker'),'OpenWrt Docker fixture is opt-in')
class BoardRecovery(unittest.TestCase):
    def run_case(self,original,generated):
        with tempfile.TemporaryDirectory(prefix='mu300-board-') as tmp:
            root=Path(tmp);cfg=root/'root/etc/board.json';cfg.parent.mkdir(parents=True)
            cfg.write_bytes(original)
            wireless=cfg.parent/'config/wireless';wireless.parent.mkdir();wireless.write_bytes(b'USER SETTINGS\n')
            (root/'generated').write_bytes(generated)
            detector=root/'detector'
            detector.write_text('#!/bin/sh\necho invoked >> /fixture/detector-called\ncp /fixture/generated "$1"\n',newline='\n')
            # chmod inside the fixture also works on Windows bind mounts.
            result=subprocess.run(['docker','run','--rm','--platform','linux/arm64',
                '-v',str(SCRIPT)+':/check:ro','-v',str(root)+':/fixture',
                '-e','MU300_SYSROOT=/fixture/root','-e','MU300_BOARD_DETECTOR=/fixture/detector',
                IMAGE,'sh','-c','chmod +x /fixture/detector; sh /check'],capture_output=True,text=True,timeout=30)
            self.assertEqual(wireless.read_bytes(),b'USER SETTINGS\n')
            self.assertFalse(list(cfg.parent.glob('board.json.rebuild.*')))
            return result,cfg.read_bytes(),[p.read_bytes() for p in cfg.parent.glob('board.json.corrupt.*')],(root/'detector-called').exists()

    def test_valid_custom_metadata_is_preserved_without_regeneration(self):
        original=b'{"model":{"name":"custom"},"wlan":{"phy0":{"custom":true}}}\n'
        r,data,backups,called=self.run_case(original,b'{}')
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(data,original)
        self.assertEqual(backups,[]);self.assertFalse(called)

    def test_corrupt_metadata_is_backed_up_and_atomically_replaced(self):
        original=b'bad\0JSON\xff';generated=b'{"model":{"name":"V50"}}\n'
        r,data,backups,called=self.run_case(original,generated)
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(data,generated)
        self.assertEqual(backups,[original]);self.assertTrue(called)

    def test_failed_regeneration_leaves_original_and_wireless_untouched(self):
        r,data,backups,called=self.run_case(b'broken',b'[1,2]')
        self.assertNotEqual(r.returncode,0);self.assertEqual(data,b'broken')
        self.assertEqual(backups,[]);self.assertTrue(called)


@unittest.skipUnless(ucode() and shutil.which('sh'),'needs OpenWrt ucode (MU300_TEST_UCODE) and sh')
class PreinitSetAside(unittest.TestCase):
    """--preinit with OpenWrt's ucode: what 82_config_generate then finds, and nothing generated here."""
    def setUp(self):
        self.tmp=Path(tempfile.mkdtemp(prefix='mu300-board-preinit-'))
        self.addCleanup(shutil.rmtree,self.tmp,True)
        self.etc=self.tmp/'root/etc';self.etc.mkdir(parents=True)
        self.cfg=self.etc/'board.json'
        bin_=self.tmp/'bin';bin_.mkdir()
        parser=bin_/'ucode';parser.write_text('#!/bin/sh\nexec '+' '.join(map(shlex.quote,ucode()))+' "$@"\n');parser.chmod(0o755)
        # sync and board_detect record that they ran: the first must follow a set-aside, the second never runs here
        for name in ('sync','board_detect'):
            p=bin_/name;p.write_text(f'#!/bin/sh\necho {name} >> "{self.tmp}/calls"\n');p.chmod(0o755)
        self.env=dict(os.environ,PATH=f'{bin_}{os.pathsep}{os.environ.get("PATH","")}',MU300_SYSROOT=str(self.tmp/'root'),
                      MU300_BOARD_UCODE=str(parser),MU300_BOARD_DETECTOR=str(bin_/'board_detect'))

    def check(self,prelude='',**env):
        r=subprocess.run(['sh','-c',prelude+'exec sh "$0" --preinit',str(SCRIPT)],capture_output=True,text=True,
                         env=dict(self.env,**env),timeout=60)
        calls=self.tmp/'calls'
        return r,(calls.read_text().split() if calls.exists() else []),sorted(p.name for p in self.etc.iterdir())

    def test_an_empty_board_json_goes_and_the_removal_is_synced(self):
        self.cfg.write_bytes(b'')
        r,calls,files=self.check()
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(r.stdout,'board.json was empty; OpenWrt generates it again\n')
        self.assertEqual(files,[]);self.assertEqual(calls,['sync'])

    def test_an_empty_one_goes_even_when_ucode_does_not_run(self):
        self.cfg.write_bytes(b'')
        r,calls,files=self.check(MU300_BOARD_UCODE='false')
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(files,[])

    def test_an_unreadable_one_is_kept_aside_for_evidence(self):
        for original in (b'{"model":{"id":"generic"},"network":{"lan":', b'\0'*4096, b'[1,2]\n'):
            with self.subTest(original=original[:12]):
                for p in self.etc.iterdir():p.unlink()
                (self.tmp/'calls').unlink(missing_ok=True)
                self.cfg.write_bytes(original)
                r,calls,files=self.check()
                self.assertEqual(r.returncode,0,r.stderr)
                self.assertEqual(len(files),1,files);self.assertRegex(files[0],r'^board\.json\.corrupt\.\d+$')
                self.assertEqual((self.etc/files[0]).read_bytes(),original)
                self.assertIn(f'(kept as {files[0]}); OpenWrt generates it again',r.stdout)
                self.assertEqual(calls,['sync'])

    def test_a_previous_backup_is_not_overwritten(self):
        # the script's PID is the one the prelude saw ($$ of the shell that execs it): both names are taken
        self.cfg.write_bytes(b'broken')
        r,calls,files=self.check('echo first > "$MU300_SYSROOT/etc/board.json.corrupt.$$"; '
                                 'echo second > "$MU300_SYSROOT/etc/board.json.corrupt.$(($$ + 1))"; ')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(len(files),3,files)
        self.assertEqual(sorted((self.etc/f).read_bytes() for f in files),[b'broken',b'first\n',b'second\n'])

    def test_valid_metadata_and_a_missing_file_are_left_to_openwrt(self):
        original=b'{"model":{"name":"custom"},"network":{"lan":{"device":"usb0","protocol":"static"}}}\n'
        self.cfg.write_bytes(original)
        r,calls,files=self.check()
        self.assertEqual((r.returncode,r.stdout,calls,files),(0,'',[],['board.json']))
        self.assertEqual(self.cfg.read_bytes(),original)
        self.cfg.unlink()
        r,calls,files=self.check()
        self.assertEqual((r.returncode,r.stdout,calls,files),(0,'',[],[]))

    def test_a_symlink_or_a_parser_that_does_not_run_leaves_the_file(self):
        target=self.tmp/'elsewhere.json';target.write_bytes(b'broken')
        self.cfg.symlink_to(target)
        r,calls,files=self.check()
        self.assertNotEqual(r.returncode,0);self.assertIn('symlink',r.stderr)
        self.assertTrue(self.cfg.is_symlink());self.assertEqual(target.read_bytes(),b'broken');self.assertEqual(calls,[])
        self.cfg.unlink();self.cfg.write_bytes(b'{"model":{}}')
        # not at all, and one whose fs module (which reads the file) is missing: a valid file is not taken for a broken one
        nofs=self.tmp/'nofs'
        nofs.write_text('#!/bin/sh\ncase $* in *\'from "fs"\'*) exit 1;; esac\nexec '+' '.join(map(shlex.quote,ucode()))+' "$@"\n');nofs.chmod(0o755)
        for parser in ('false',str(nofs)):
            with self.subTest(parser=parser):
                r,calls,files=self.check(MU300_BOARD_UCODE=parser)
                self.assertNotEqual(r.returncode,0);self.assertIn('ucode unavailable',r.stderr)
                self.assertEqual((files,calls,self.cfg.read_bytes()),(['board.json'],[],b'{"model":{}}'))


# The next boot after a power cut on the first one, in the OpenWrt image: its own preinit framework, 82_config_generate,
# board_detect, config_generate and odhcpd's 15_odhcpd, with the hook (HOOK=1) and 90-mu300 (DEFAULTS=1) of this tree.
NEXT_BOOT=r'''
set -eu
mkdir -p /tmp/.uci /opt/mu300/bin /opt/mu300/lib /tmp/stub
cp /src/openwrt-board-check /src/mu300-lan-ip /src/mu300-device /opt/mu300/bin/
cp /src/model-name.sh /opt/mu300/lib/
chmod 755 /opt/mu300/bin/*
# sync(2) is global: the test host's own disks stay out of it
printf '#!/bin/sh\necho sync >> /fixture/syncs\n' > /tmp/stub/sync; chmod 755 /tmp/stub/sync
export PATH=/tmp/stub:$PATH
boot() { # one boot's preinit_main, as /etc/preinit runs it
	HOOK=$HOOK sh -c '. /lib/functions.sh; . /lib/functions/preinit.sh; boot_hook_init preinit_main
		[ "$HOOK" = 0 ] || . /fixture/81_mu300_board_json
		. /lib/preinit/82_config_generate; boot_run_hook preinit_main; exit 0' >/dev/null
}
boot
# the power cut: board.json's copy from /tmp had not reached the disk, uci had synced the network file, and the system
# configuration was not written yet (CUT=system) or was
: > /etc/board.json
[ "$CUT" != system ] || rm /etc/config/system
md5sum /etc/config/network /etc/config/system > /tmp/kept.md5 2>/dev/null || md5sum /etc/config/network > /tmp/kept.md5
boot
md5sum -c /tmp/kept.md5 >/dev/null 2>&1 && echo kept=yes || echo kept=no
# the uci-defaults that were still pending, in their order (each in a shell of its own, as uci_apply_defaults runs them)
sh /etc/uci-defaults/15_odhcpd >/dev/null 2>&1
[ "$DEFAULTS" = 0 ] || sh /fixture/90-mu300 >/dev/null 2>&1
echo "syncs=$(cat /fixture/syncs 2>/dev/null | wc -l | tr -d ' ')"
echo "dhcpv4=$(uci -q get dhcp.lan.dhcpv4 || true)"
echo "hostname=$(uci -q get system.@system[0].hostname || true)"
echo "zonename=$(uci -q get system.@system[0].zonename || true)"
echo "lan=$(jsonfilter -i /etc/board.json -e @.network.lan.protocol 2>/dev/null || true)"
echo "kmsg=$(cat /fixture/kmsg 2>/dev/null || true)"
'''


@unittest.skipUnless(IMAGE and shutil.which('docker'),'OpenWrt Docker fixture is opt-in')
class FirstBootAfterAPowerCut(unittest.TestCase):
    def next_boot(self,hook,cut,defaults):
        with tempfile.TemporaryDirectory(prefix='mu300-board-cut-') as tmp:
            fixture=Path(tmp)
            for name,source in (('81_mu300_board_json',HOOK),('90-mu300',DEFAULTS)):
                (fixture/name).write_text(source.read_text().replace('/dev/kmsg','/fixture/kmsg'),newline='\n')
            (fixture/'next-boot.sh').write_text(NEXT_BOOT,newline='\n')
            sources={'openwrt-board-check':SCRIPT,'mu300-lan-ip':SCRIPT.parent/'mu300-lan-ip',
                     'mu300-device':SCRIPT.parent/'mu300-device','model-name.sh':SCRIPT.parents[1]/'lib/model-name.sh'}
            mounts=[a for name,path in sources.items() for a in ('-v',f'{path}:/src/{name}:ro')]
            r=subprocess.run(['docker','run','--rm','--network','none','--platform','linux/arm64',*mounts,
                              '-v',f'{fixture}:/fixture','-e',f'HOOK={hook}','-e',f'CUT={cut}','-e',f'DEFAULTS={defaults}',
                              IMAGE,'sh','/fixture/next-boot.sh'],capture_output=True,text=True,timeout=300)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            return dict(line.split('=',1) for line in r.stdout.splitlines() if '=' in line)

    def test_the_fixture_shows_what_fusion_1_3_4_did(self):
        # without the hook, as released: board.json stays empty, odhcpd's defaults turn DHCPv4 off, no system configuration
        got=self.next_boot(0,'system',0)
        self.assertEqual((got['dhcpv4'],got['hostname'],got['lan']),('disabled','',''),got)

    def test_the_next_boot_generates_what_was_lost_and_keeps_what_was_written(self):
        got=self.next_boot(1,'system',0)
        self.assertEqual((got['kept'],got['lan'],got['dhcpv4'],got['hostname']),('yes','static','server','OpenWrt'),got)
        self.assertEqual((got['kmsg'],got['syncs']),('mu300-board: board.json was empty; OpenWrt generates it again','1'))
        got=self.next_boot(1,'none',0)
        self.assertEqual((got['kept'],got['lan'],got['dhcpv4']),('yes','static','server'),got)

    def test_first_setup_alone_serves_dhcpv4_and_both_keep_the_name_and_time_zone(self):
        # 90-mu300's dhcpv4 server cures DHCP without the hook (the emulator's three cut moments); a cut before the
        # system configuration was written needs the hook for the hostname and the time zone
        got=self.next_boot(0,'none',1)
        self.assertEqual((got['dhcpv4'],got['hostname']),('server','F50'),got)
        got=self.next_boot(1,'system',1)
        self.assertEqual((got['dhcpv4'],got['hostname'],got['zonename']),('server','F50','Asia/Singapore'),got)


if __name__=='__main__':unittest.main()
