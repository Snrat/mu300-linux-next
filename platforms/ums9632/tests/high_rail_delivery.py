"""Real ordinary (full) updater on isolated Pro fixture roots."""
import io
import os
from pathlib import Path
import shutil
import tarfile
import unittest

import helpers  # noqa: F401  (repository tests/ on sys.path)
TOP = Path(__file__).resolve().parents[1]  # this platform directory
REPO = TOP.parents[1]  # repository root: shared sources
from test_update import Update

FILES={
 'opt/mu300/bin/mu300-modemd':'rootfs/overlay/opt/mu300/bin/mu300-modemd',
 'usr/share/ucode/mu300/high-rail.uc':'rootfs/overlay/usr/share/ucode/mu300/high-rail.uc',
 'usr/share/ucode/mu300/dash.uc':'openwrt/luci-app-mu300/root/usr/share/ucode/mu300/dash.uc',
 'usr/sbin/u30pro-ui-feed':'devices/u30pro/overlay/usr/sbin/u30pro-ui-feed',
 'www/luci-static/resources/view/mu300/home.js':'openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/home.js',
 'www/luci-static/resources/mu300/common.js':'openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/common.js',
 'usr/lib/lua/luci/i18n/mu300.en.lmo':'openwrt/luci-app-mu300/lmo/mu300.en.lmo',
 'usr/lib/lua/luci/i18n/mu300.tr.lmo':'openwrt/luci-app-mu300/lmo/mu300.tr.lmo',
 'usr/lib/lua/luci/i18n/mu300.zh-cn.lmo':'openwrt/luci-app-mu300/lmo/mu300.zh-cn.lmo',
}

def source_path(rel):
    """devices/ is this platform's; every other source is shared at the repository root."""
    return (TOP if rel.startswith('devices/') else REPO)/rel
USER={'etc/config/wireless':b'user AP/password',
      'etc/config/unisoc_modem':b'user RF permissions',
      'etc/config/u30pro_native_control':b'user wallpaper settings',
      'root/wallpaper.png':b'user wallpaper', 'root/plugin/settings':b'user plugin data'}

def current(iteration=0):
    data={p:source_path(source).read_bytes() for p,source in FILES.items()}
    data['usr/share/ucode/mu300/high-rail.uc']+=b'\n'*iteration
    panel=Path(os.environ.get('HIGH_RAIL_PANEL','/home/kano/openwrt-build/artifacts/u30pro-runtime/u30pro-panel'))
    binary=panel.read_bytes()
    assert binary[:6]==b'\x7fELF\x02\x01' and int.from_bytes(binary[18:20],'little')==183
    data['opt/u30pro/bin/u30pro-panel']=binary
    return data

def put(root,files):
    for name,data in files.items():
        path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        path.chmod(0o755 if data.startswith((b'#!',b'\x7fELF')) else 0o644)

def archive(path,files):
    with tarfile.open(path,'w:gz') as tar:
        parents=sorted({str(p) for n in files for p in Path(n).parents if str(p)!='.'},key=lambda x:(x.count('/'),x))
        for name in parents:
            t=tarfile.TarInfo(name);t.type=tarfile.DIRTYPE;t.mode=0o755;t.uid=os.getuid();t.gid=os.getgid();tar.addfile(t)
        for name,data in files.items():
            t=tarfile.TarInfo(name);t.size=len(data);t.uid=os.getuid();t.gid=os.getgid()
            t.mode=0o755 if data.startswith((b'#!',b'\x7fELF')) else 0o644
            tar.addfile(t,io.BytesIO(data))

class OrdinaryDelivery(Update):
    def test_first_and_followup_screen_delivery(self):
        for shell in self.each_shell():
            old,_=self.vendor_update_fixture();put(old,USER)
            for iteration in [0,1]:
                files=current(iteration);files['sbin/init']=b'#!/bin/sh\n'
                archive(self.disk/'.mu300-update/mu300-openwrt-rootfs.tar.gz',files)
                p=self.up(shell,'sync() { :; }; is_root() { false; }; apply_one openwrt rail-test')
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                for name,data in files.items():self.assertEqual((old/name).read_bytes(),data,name)
                for name,data in USER.items():self.assertEqual((old/name).read_bytes(),data,name)
                shutil.rmtree(self.disk/'openwrt.old')
            shutil.rmtree(old)

if __name__=='__main__':
    unittest.main(defaultTest=['OrdinaryDelivery.test_first_and_followup_screen_delivery'],verbosity=2)
