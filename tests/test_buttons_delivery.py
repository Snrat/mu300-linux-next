"""First introduction and later button-code updates through the pinned OTA generator.

One OTA procedure per product: its saved button and SIM settings survive two
updates and a rollback while the shared button code and the product's own files
are replaced.
"""
import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch as mock_patch
from helpers import openwrt_test_metadata, requires

TOP=Path(__file__).resolve().parents[1]
UMS9632=TOP/'platforms/ums9632'  # the U30 Pro / F50 Pro platform's own files
PLUGIN=TOP/'openwrt/luci-app-mu300'
sys.path[:0]=[str(TOP/'installer'),str(TOP/'installer/tests')]
from test_ota import mu_release
from backend.ota_package import analyze
from backend.ota_engine import Engine, Patch, main as ota_main

# Button code every product receives.
BUTTONS={
    'usr/libexec/unisoc-modem/buttons':PLUGIN/'root/usr/libexec/unisoc-modem/buttons',
    'usr/libexec/unisoc-modem/buttons.py':PLUGIN/'root/usr/libexec/unisoc-modem/buttons.py',
    'www/luci-static/resources/mu300/buttons.js':PLUGIN/'htdocs/luci-static/resources/mu300/buttons.js',
    'opt/mu300/bin/mu300-sysd':TOP/'rootfs/overlay/opt/mu300/bin/mu300-sysd',
}


def u30air():
    """U30 Air / V50: double-press actions and the V50 card pair."""
    saved={'etc/config/unisoc_modem':b"config modem 'main'\n option u30air_button_double 'custom'\n option u30air_button_double_command 'logger mine'\n",
           'etc/config/u30pro_native_control':b"config control 'settings'\n option power_short_action 'none'\n",
           'etc/mu300/sim-radio':b'1 0\n',
           'etc/config/wireless':b'USER WIFI','root/user-data':b'KEEP DATA'}
    code={
      **{'www/luci-static/resources/'+name:PLUGIN/'htdocs/luci-static/resources'/name
         for name in ('mu300/common.js','mu300/roaming.js','view/mu300/home.js','view/mu300/sim.js','view/mu300/traffic.js')},
      'usr/libexec/rpcd/mu300dash':PLUGIN/'root/usr/libexec/rpcd/mu300dash',
      **{name:TOP/'rootfs/overlay'/name for name in ('opt/mu300/bin/mu300-v50-sim',
          'opt/mu300/bin/mu300-v50-card-pair','opt/mu300/bin/mu300-data-sim',
          'opt/mu300/bin/mu300-sim-radio','opt/mu300/lib/v50-card.sh')},
      **BUTTONS}
    return saved,code


def u30pro_f50pro():
    """U30 Pro / F50 Pro: the home-button cycle and the saved card routes."""
    saved={'etc/config/unisoc_modem':b"config modem 'main'\n option u30air_button_double 'custom'\n option u30air_button_double_command 'logger mine'\n option f50pro_button_cycle 'list'\n option f50pro_route0 '3'\n option f50pro_route1 '4'\n option u30pro_route0 '3'\n option u30pro_route1 '2'\n",
           'etc/config/u30pro_native_control':b"config control 'settings'\n option power_short_action 'none'\n option home_button_cycle 'list'\n option home_double_action 'data-switch'\n",
           'etc/config/wireless':b'USER WIFI','root/user-data':b'KEEP DATA'}
    code={
      'opt/mu300/bin/u30pro-card-pair':UMS9632/'devices/u30pro/overlay/opt/mu300/bin/u30pro-card-pair',
      'usr/share/ucode/mu300/u30pro-card-pair.uc':UMS9632/'devices/u30pro/overlay/usr/share/ucode/mu300/u30pro-card-pair.uc',
      'usr/sbin/u30pro-sim-preinit':UMS9632/'devices/u30pro/overlay/usr/sbin/u30pro-sim-preinit',
      'opt/mu300/bin/mobile-data':TOP/'rootfs/overlay/opt/mu300/bin/mobile-data',
      'opt/mu300/bin/mu300-data-sim':TOP/'rootfs/overlay/opt/mu300/bin/mu300-data-sim',
      'usr/libexec/unisoc-modem/data-sim':PLUGIN/'root/usr/libexec/unisoc-modem/data-sim',
      'usr/libexec/unisoc-modem/product-form':PLUGIN/'root/usr/libexec/unisoc-modem/product-form',
      'www/luci-static/resources/view/mu300/sim.js':PLUGIN/'htdocs/luci-static/resources/view/mu300/sim.js',
      **{'www/luci-static/resources/'+name:PLUGIN/'htdocs/luci-static/resources'/name
         for name in ('mu300/common.js','view/mu300/traffic.js')},
      'opt/mu300/bin/mu300-physical-sim':UMS9632/'rootfs/overlay/opt/mu300/bin/mu300-physical-sim',
      'usr/share/ucode/mu300/f50pro-feedback.uc':UMS9632/'devices/f50pro/overlay/usr/share/ucode/mu300/f50pro-feedback.uc',
      'usr/sbin/f50pro-leds':UMS9632/'devices/f50pro/overlay/usr/sbin/f50pro-leds',
      'usr/libexec/unisoc-modem/f50pro-sim-key.uc':UMS9632/'devices/f50pro/overlay/usr/libexec/unisoc-modem/f50pro-sim-key.uc',
      'usr/libexec/unisoc-modem/button-cycle.uc':PLUGIN/'root/usr/libexec/unisoc-modem/button-cycle.uc',
      'usr/share/ucode/mu300/button-cycle.uc':TOP/'rootfs/overlay/usr/share/ucode/mu300/button-cycle.uc',
      **BUTTONS}
    return saved,code


PRODUCTS={'u30air-v50':u30air,'u30pro-f50pro':u30pro_f50pro}


@unittest.skipUnless(sys.platform=='linux','requires Linux file metadata')
@requires('root', why='the OTA engine chowns the release files to their recorded owners')
class Delivery(unittest.TestCase):
    def test_first_and_second_update_preserve_saved_actions_and_user_data(self):
        for product,case in PRODUCTS.items():
            with self.subTest(product=product):
                saved,sources=case()
                self.deliver(saved,{name:path.read_bytes() for name,path in sources.items()})

    def deliver(self,saved,code):
        with tempfile.TemporaryDirectory() as folder, openwrt_test_metadata():
            base=Path(folder);live=base/'live';live.mkdir()
            baseline={'usr/lib/anchor':b'old','etc/config/unisoc_modem':b'factory',
                      'etc/config/u30pro_native_control':b'factory'}
            for name,raw in dict(baseline,**saved).items():
                p=live/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
            # All payload ancestors already exist on the real control-center image.
            for name in code:(live/name).parent.mkdir(parents=True,exist_ok=True)
            identity=live/'etc/mu300/release.json';identity.parent.mkdir(exist_ok=True)
            identity.write_text(json.dumps(dict(image_version='mu300-r1',profile='mu300',kernel_release='7.2.8')))
            releases=[]
            for number,files in enumerate((baseline,dict(baseline,**code),
                    dict(baseline,**{name:raw+b'\n' for name,raw in code.items()})),1):
                path=base/str(number);mu_release(path,'mu300-r'+str(number),files)
                releases.append(path)
            for number in range(2):
                patch=base/(str(number)+'.ota')
                result=analyze(releases[number],releases[number+1],patch)
                self.assertTrue(result['can_export'],result['blockers'])
                ops={op['path'] for op in result['manifest']['operations']}
                self.assertTrue(set(code)<=ops)
                with Patch(patch) as archive:
                    self.assertEqual(Engine(live).apply(archive)['status'],'complete')
                for name,raw in saved.items():self.assertEqual((live/name).read_bytes(),raw)
                for name,raw in code.items():
                    self.assertEqual((live/name).read_bytes(),raw+(b'\n' if number else b''))
            with mock_patch.object(sys, 'argv', ['engine.py', 'rollback', '--root', str(live)]), \
                    redirect_stdout(StringIO()):
                ota_main()
            for name,raw in code.items():self.assertEqual((live/name).read_bytes(),raw)
            for name,raw in saved.items():self.assertEqual((live/name).read_bytes(),raw)


if __name__=='__main__':unittest.main()
