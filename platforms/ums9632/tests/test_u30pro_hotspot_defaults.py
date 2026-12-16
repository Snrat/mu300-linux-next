"""U30 Pro and F50 Pro first boot follow the same hotspot rule as the other models: no fixed password, no shipped name."""
import re
import runpy
import shlex
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import BIN, requires, ucode_argv
import test_model_name as shared
TOP = Path(__file__).resolve().parents[1]  # this platform directory

SCAN = ('tools', 'devices', 'rootfs', 'openwrt', 'desktop')


class ProDefaults(unittest.TestCase):
    def test_the_shipped_wireless_config_with_a_fixed_key_is_gone(self):
        self.assertFalse((TOP / 'devices/u30pro/overlay/etc/config/wireless').exists())
        self.assertTrue((TOP / 'devices/u30pro/overlay/etc/config/network').is_file())

    def test_the_root_checks_refuse_a_shipped_wireless_config(self):
        # The overlay file was gone from the tree, but a retained prepared root still carried it into R0.5 and B1.
        text = (TOP / 'tools/test-u30pro-root.py').read_text(encoding='utf-8')
        self.assertIn("assert not (ROOT/'etc/config/wireless').exists()", text)

    def test_no_fixed_password_is_left_in_the_platform_tree(self):
        found = []
        for top in SCAN:
            for path in (TOP / top).rglob('*'):
                if path.is_file() and path.suffix in ('', '.py', '.sh', '.json', '.md', '.uc', '.js', '.conf') and path.stat().st_size < 2 << 20:
                    try:
                        if 'openwrt1234' in path.read_text(encoding='utf-8'):
                            found.append(str(path.relative_to(TOP)))
                    except (UnicodeDecodeError, OSError):
                        pass
        self.assertEqual(found, [])

    def test_the_package_ships_no_hotspot_name_or_password(self):
        text = (TOP / 'tools/u30pro-package.py').read_text(encoding='utf-8')
        line = next(l for l in text.splitlines() if "'hotspot.conf'" in l)
        self.assertNotIn('SSID', line)
        self.assertNotIn('PSK', line)
        self.assertNotIn('-OpenWrt', text)

    def test_product_hostnames_are_the_model_names_of_the_device_library(self):
        profile = runpy.run_path(str(TOP / 'tools/ums9632-profile.py'))['selected']
        self.assertEqual(profile('u30pro')['hostname'], 'U30Pro')
        self.assertEqual(profile('f50pro')['hostname'], 'F50Pro')
        names = {name for _, _, _, name in shared.MODELS}
        self.assertLessEqual({'U30Pro', 'F50Pro', 'M3Pro'}, names)

    def test_the_package_checks_its_hostname_against_the_model(self):
        text = (TOP / 'tools/u30pro-package.py').read_text(encoding='utf-8')
        self.assertIn("{'u30pro':'U30Pro','f50pro':'F50Pro'}[MODEL['id']]", text)
        # the hostname itself is 90-mu300's first-setup default (the model name lib/model-name.sh reads from
        # /etc/mu300/model); 99-u30pro no longer writes it, so an update keeps the hostname the user chose
        self.assertNotIn("hostname='", text)
        first = (TOP.parents[1] / 'openwrt/overlay/etc/uci-defaults/90-mu300').read_text(encoding='utf-8')
        self.assertIn("set system.@system[0].hostname='$model_name'", first)


class ProWifiConfig(shared.FakeRoot):
    def test_generated_ap_keeps_the_two_options_the_old_overlay_carried(self):
        (self.root / 'etc' / 'config').mkdir()
        (self.root / 'sys' / 'class' / 'ieee80211' / 'phy0').mkdir(parents=True)
        (self.root / 'etc' / 'openwrt_release').write_text('DISTRIB_ID=OpenWrt\n')
        (self.root / 'etc' / 'mu300' / 'platform').write_text('u30pro\n')
        self.stub('uci', shared.UCI)
        self.stub('wifi', 'exit 0')
        for shell in self.each_shell():
            (self.tmp / 'uci.batch').unlink(missing_ok=True)
            (self.root / 'etc' / 'mu300' / 'wifi-configured').unlink(missing_ok=True)
            (self.root / 'etc' / 'mu300' / 'hotspot.conf').write_text('BAND=5\nCHANNEL=36\nCOUNTRY=CN\n')
            r = self.script(shell, BIN / 'openwrt-wifi-config', **self.device('u30pro', 'u30pro'))
            self.assertEqual(r.returncode, 0, r.stderr)
            batch = (self.tmp / 'uci.batch').read_text()
            self.assertIn("set wireless.ap0.ssid='U30Pro-ABCD'\n", batch)
            self.assertIn("set wireless.ap0.bss_load_update_period='0'\n", batch)
            self.assertIn("set wireless.ap0.disassoc_low_ack='0'\n", batch)
            self.assertIn("set wireless.radio0.htmode='HE80'\n", batch)
            self.assertRegex(re.search(r"set wireless\.ap0\.key='(.*)'", batch).group(1), shared.PSK)


# What `wifi config` does (wifi-scripts' lib/wifi/mac80211.uc): a radio it does not find by its path or name is added under the
# first free number, with the path, and with a disabled open network named OpenWrt.
DETECT = r'''
[ "$1" = config ] || exit 0
path=$(cat "$STUBLOG/path")
for r in $(uci -q show wireless | sed -n 's/^wireless\.\([^.=]*\)=wifi-device$/\1/p'); do
    [ "$(uci -q get "wireless.$r.phy")" != phy0 ] && [ "$(uci -q get "wireless.$r.path")" != "$path" ] || exit 0
done
n=0
while uci -q get "wireless.radio$n" >/dev/null; do n=$((n + 1)); done
uci -q batch <<UCI
set wireless.radio$n=wifi-device
set wireless.radio$n.type='mac80211'
set wireless.radio$n.path='$path'
set wireless.radio$n.band='2g'
set wireless.radio$n.channel='1'
set wireless.radio$n.htmode='HE20'
set wireless.default_radio$n=wifi-iface
set wireless.default_radio$n.device='radio$n'
set wireless.default_radio$n.network='lan'
set wireless.default_radio$n.mode='ap'
set wireless.default_radio$n.ssid='OpenWrt'
set wireless.default_radio$n.encryption='none'
set wireless.default_radio$n.disabled='1'
commit wireless
UCI
'''


HOOK = TOP / 'devices/u30pro/overlay/etc/hotplug.d/ieee80211/05-u30pro-radio'
RADIO = TOP / 'devices/u30pro/overlay/usr/libexec/u30pro-wifi-radio'
SDIO = 'platform/soc/soc:ap-ahb/22220000.sdio/mmc_host/mmc2/mmc2:{0}/mmc2:{0}:1'
SECOND = ("set wireless.default_radio1.ssid='Second'", "set wireless.default_radio1.encryption='psk2'",
          "set wireless.default_radio1.key='password456'", 'delete wireless.default_radio1.disabled')


@requires('uci', 'ucode', 'flock', why='the Wi-Fi configuration over several boots')
class ProRadio(shared.FakeRoot):
    """The AIC8800 is an SDIO card with a new address at every boot, and the address is in its device path."""

    def setUp(self):
        super().setUp()
        (self.root / 'etc/config').mkdir()
        (self.root / 'sys/class/ieee80211/phy0').mkdir(parents=True)
        (self.root / 'etc/openwrt_release').write_text('DISTRIB_ID=OpenWrt\n')
        (self.tmp / 'changes').mkdir()
        self.uci = [shutil.which('uci'), '-c', str(self.root / 'etc/config'), '-t', str(self.tmp / 'changes'), '-q']
        self.stub('uci', f'exec {" ".join(self.uci[:-1])} "$@"')
        self.stub('wifi', DETECT)
        # the shipped program on this test's configuration
        self.stub('u30pro-wifi-radio', f"MU300_UCI_CONFIG='{self.root}/etc/config' MU300_UCI_DELTA='{self.tmp}/changes' exec "
                  + shlex.join(ucode_argv(RADIO)))

    def device(self, *args, **kwargs):
        return {**super().device(*args, **kwargs), 'MU300_WIFI_RADIO': self.stubs / 'u30pro-wifi-radio'}

    def fresh(self, platform='u30pro'):
        (self.root / 'etc/config/wireless').write_text('')
        (self.root / 'etc/mu300/wifi-configured').unlink(missing_ok=True)
        (self.root / 'etc/mu300/hotspot.conf').write_text('SSID=Mine\nPSK=password123\nBAND=5\nCHANNEL=36\nCOUNTRY=CN\n')
        (self.root / 'etc/mu300/platform').write_text(platform + '\n')

    def event(self, shell, hook=True):
        """The driver registers the radio: the scripts of hotplug.d/ieee80211 run one after the other."""
        if hook:
            text = HOOK.read_text(encoding='utf-8').replace('/opt/mu300/bin/openwrt-wifi-config',
                                                            ' '.join(shell + [str(BIN / 'openwrt-wifi-config')]))
            r = self.sh(shell, text, ACTION='add', **self.device('u30pro', 'u30pro'))
            self.assertEqual((r.returncode, r.stderr), (0, ''))
        r = self.sh(shell, 'wifi config')
        self.assertEqual(r.returncode, 0, r.stderr)

    def boot(self, shell, address, event_first=True):
        """One boot: the event of the driver, and mu300-hw, which runs the script."""
        self.card(address)
        for step in (True, False) if event_first else (False, True):
            if step:
                self.event(shell)
            else:
                r = self.script(shell, BIN / 'openwrt-wifi-config', **self.device('u30pro', 'u30pro'))
                self.assertEqual(r.returncode, 0, r.stderr)

    def card(self, address):
        (self.tmp / 'path').write_text(SDIO.format(address) + '\n')

    def uci_do(self, *lines):
        subprocess.run(self.uci + ['batch'], input='\n'.join((*lines, 'commit wireless', '')), text=True, check=True)

    def wireless(self):
        sections = {}
        for line in subprocess.run(self.uci + ['show', 'wireless'], capture_output=True, text=True).stdout.splitlines():
            key, value = line.split('=', 1)
            _, section, *option = key.split('.')
            sections.setdefault(section, {})[option[0] if option else ''] = value.strip("'")
        return sections

    def radios(self):
        return sorted(name for name, options in self.wireless().items() if options[''] == 'wifi-device')

    def old(self, *addresses):
        """What fusion-1.0.0 to 1.3.3 left after a new installation and one boot for each further address."""
        text = (f"config wifi-device 'radio0'\n\toption type 'mac80211'\n\toption path '{SDIO.format(addresses[0])}'\n"
                "\toption band '5g'\n\toption channel '149'\n\toption htmode 'HE80'\n\toption country 'CN'\n\n"
                "config wifi-iface 'ap0'\n\toption device 'radio0'\n\toption network 'lan'\n\toption mode 'ap'\n"
                "\toption ifname 'wlan0'\n\toption ssid 'Mine'\n\toption encryption 'psk2'\n\toption key 'password123'\n\n")
        for n, address in enumerate(addresses[1:], 1):
            text += (f"config wifi-device 'radio{n}'\n\toption type 'mac80211'\n\toption path '{SDIO.format(address)}'\n"
                     f"\toption band '2g'\n\toption channel '1'\n\toption htmode 'HE20'\n\n"
                     f"config wifi-iface 'default_radio{n}'\n\toption device 'radio{n}'\n\toption network 'lan'\n"
                     "\toption mode 'ap'\n\toption ssid 'OpenWrt'\n\toption encryption 'none'\n\toption disabled '1'\n\n")
        (self.root / 'etc/config/wireless').write_text(text)
        (self.root / 'etc/mu300/wifi-configured').write_text('')

    def test_the_event_names_the_radio_before_openwrts_detection(self):
        self.assertLess(HOOK.name, '10-wifi-detect')
        self.assertIn('[ "${ACTION:-}" = add ] || exit 0\n/opt/mu300/bin/openwrt-wifi-config radio', HOOK.read_text(encoding='utf-8'))

    def test_a_new_installation_keeps_its_radio_over_restarts(self):
        for shell in self.each_shell():
            for event_first in (True, False):
                self.fresh()
                self.boot(shell, 'd9c8', event_first)
                first = self.wireless()
                self.assertEqual((first['radio0'].get('phy'), first['radio0'].get('path')), ('phy0', None))
                self.assertEqual((first['ap0']['ssid'], first['ap0']['key'], first['ap0']['device']), ('Mine', 'password123', 'radio0'))
                for address in ('390b', '0001'):
                    self.boot(shell, address, event_first)
                    self.assertEqual(self.wireless(), first)

    def test_an_earlier_release_installation_is_repaired(self):
        for shell in self.each_shell():
            for event_first in (True, False):
                self.fresh()
                self.old('d9c8', '390b', '1234')
                before = self.wireless()
                self.boot(shell, '5678', event_first)
                after = self.wireless()
                self.assertEqual(self.radios(), ['radio0'])
                self.assertEqual((after['radio0'].pop('phy'), after['radio0'].get('path')), ('phy0', None))
                before['radio0'].pop('path')
                self.assertEqual(after, {name: before[name] for name in ('radio0', 'ap0')})   # channel, name and password as they were
                log = (self.tmp / 'logger.log').read_text()
                self.assertIn('hotspot: the Wi-Fi is found by its name now (radio0), merged the radios radio1 radio2', log)
                (self.tmp / 'logger.log').unlink()
                self.boot(shell, '9abc', event_first)
                self.assertEqual(self.radios(), ['radio0'])
                self.assertFalse((self.tmp / 'logger.log').exists())

    def test_the_event_and_the_start_at_the_same_moment(self):
        """Without the event's own step both read the old configuration, and the detection added a radio after the repair."""
        for shell in self.each_shell():
            hook = HOOK.read_text(encoding='utf-8').replace('/opt/mu300/bin/openwrt-wifi-config',
                                                            ' '.join(shell + [str(BIN / 'openwrt-wifi-config')]))
            start = ' '.join(shell + [str(BIN / 'openwrt-wifi-config')])
            for _ in range(8):
                self.fresh()
                self.old('d9c8', '390b')
                self.card('5678')
                r = self.sh(shell, f'( ({hook}) ; wifi config ) & {start} 2>/dev/null & wait', ACTION='add', **self.device('u30pro', 'u30pro'))
                self.assertEqual(r.returncode, 0, r.stderr)
                after = self.wireless()
                self.assertEqual(self.radios(), ['radio0'])
                self.assertEqual((after['radio0'].get('phy'), after['radio0'].get('path'), after['ap0']['ssid']), ('phy0', None, 'Mine'))

    def log(self):
        return (self.tmp / 'logger.log').read_text()

    def test_the_network_that_is_switched_on_gets_the_radio(self):
        for shell in self.each_shell():
            # the lost hotspot is switched off, the user's new one is on the radio OpenWrt added later
            self.fresh()
            self.old('d9c8', '390b', '1234')
            self.uci_do("set wireless.ap0.disabled='1'", *SECOND, "set wireless.radio1.channel='6'")
            before = self.wireless()
            self.boot(shell, '5678')
            after = self.wireless()
            self.assertEqual(self.radios(), ['radio0'])
            self.assertEqual((after['radio0']['phy'], after['radio0']['channel']), ('phy0', '6'))
            # both networks are there, and wlan0, which the hotspot switch and the lamps go by, belongs to the one that is on
            self.assertEqual(after['default_radio1'], {**before['default_radio1'], 'device': 'radio0', 'ifname': 'wlan0'})
            before['ap0'].pop('ifname')
            self.assertEqual(after['ap0'], before['ap0'])
            self.assertEqual(next(iter(after)), 'radio0')   # mu300-hw and the channel check take the first radio
            self.assertIn('moved ap0', self.log())
            self.assertNotIn('switched off', self.log())
            self.boot(shell, '9abc')
            self.assertEqual(self.wireless(), after)
            (self.tmp / 'logger.log').unlink()

    def test_a_second_hotspot_that_was_lost_comes_back_switched_off(self):
        for shell in self.each_shell():
            self.fresh()
            self.old('d9c8', '390b')
            self.uci_do(*SECOND)
            self.boot(shell, '5678')
            after = self.wireless()
            self.assertEqual((after['ap0'].get('disabled'), after['ap0']['ifname']), (None, 'wlan0'))
            second = after['default_radio1']
            self.assertEqual((second['ssid'], second['key'], second['device'], second['disabled'], second.get('ifname')),
                             ('Second', 'password456', 'radio0', '1', None))
            self.assertIn('moved default_radio1, switched off default_radio1', self.log())
            (self.tmp / 'logger.log').unlink()

    def test_a_relay_next_to_the_hotspot(self):
        relay = ("set wireless.wwan=wifi-iface", "set wireless.wwan.device='radio1'", "set wireless.wwan.mode='sta'",
                 "set wireless.wwan.network='wwan'", "set wireless.wwan.ssid='Uplink'", "set wireless.wwan.ifname='wlan1'")
        for shell in self.each_shell():
            for hotspot_off in (False, True):
                self.fresh()
                self.old('d9c8', '390b')
                self.uci_do(*relay, *(["set wireless.ap0.disabled='1'"] if hotspot_off else []))
                before = self.wireless()
                self.boot(shell, '5678')
                after = self.wireless()
                self.assertEqual(self.radios(), ['radio0'])   # the driver runs both on the one card
                self.assertEqual(after['wwan'], {**before['wwan'], 'device': 'radio0'})
                self.assertEqual(after['ap0'], before['ap0'])

    def test_the_radio_is_called_radio0_afterwards(self):
        """The relay page and mu300-wifi-band use radio0, and the detection adds nothing once a radio has the card's name."""
        for shell in self.each_shell():
            for radio0 in ('unused', 'deleted'):
                self.fresh()
                self.old('d9c8', '390b')
                self.uci_do('delete wireless.ap0', *SECOND, *(['delete wireless.radio0'] if radio0 == 'deleted' else []))
                (self.root / 'etc/config/unisoc_modem').write_text("config modem 'main'\n\toption wifi_radio 'radio1'\n")
                self.boot(shell, '5678', event_first=radio0 == 'unused')
                after = self.wireless()
                self.assertEqual((self.radios(), after['radio0']['phy'], after['radio0'].get('path')), (['radio0'], 'phy0', None))
                second = after['default_radio1']
                self.assertEqual((second['ssid'], second['device'], second['ifname']), ('Second', 'radio0', 'wlan0'))
                self.assertIn("option wifi_radio 'radio0'", (self.root / 'etc/config/unisoc_modem').read_text())

    def test_a_radio_that_already_worked_by_its_name(self):
        """The workaround in docs/G5-REGRESSION, or a configuration from before: the update puts nothing new on the air."""
        for shell in self.each_shell():
            self.fresh()
            self.old('d9c8', '390b')
            self.uci_do("set wireless.radio0.phy='phy0'", 'delete wireless.radio0.path', "set wireless.ap0.disabled='1'", *SECOND)
            before = self.wireless()
            self.boot(shell, '5678')
            after = self.wireless()
            self.assertEqual((after['radio0'], after['ap0']), (before['radio0'], before['ap0']))
            self.assertEqual((after['default_radio1']['device'], after['default_radio1']['disabled']), ('radio0', '1'))

    def test_the_settings_of_the_hotspot_switch(self):
        for shell in self.each_shell():
            modem = self.root / 'etc/config/unisoc_modem'
            # another interface chosen for the switch: the networks keep their interface names
            self.fresh()
            self.old('d9c8', '390b')
            self.uci_do("set wireless.ap0.disabled='1'", *SECOND)
            modem.write_text("config modem 'main'\n\toption wifi_device 'phy0-ap0'\n\toption wifi_iface 'ap0'\n")
            self.boot(shell, '5678')
            self.assertEqual((self.wireless()['ap0']['ifname'], self.wireless()['default_radio1'].get('ifname')), ('wlan0', None))
            self.assertIn("option wifi_iface 'ap0'", modem.read_text())
            # OpenWrt's default network was selected, and it goes
            self.fresh()
            self.old('d9c8', '390b')
            modem.write_text("config modem 'main'\n\toption wifi_iface 'default_radio1'\n\toption keep 'this'\n")
            self.boot(shell, '5678')
            self.assertEqual(modem.read_text().split(), ['config', 'modem', "'main'", 'option', 'keep', "'this'"])

    def test_networks_of_the_user_are_never_removed(self):
        for shell in self.each_shell():
            # OpenWrt's section of the second radio, moved by hand to the first, and one without a name
            self.fresh()
            self.old('d9c8', '390b', '1234')
            self.uci_do("set wireless.default_radio1.device='radio0'", "set wireless.default_radio1.ssid='Guest'",
                        "set wireless.default_radio1.key='password456'", 'delete wireless.default_radio1.disabled',
                        'add wireless wifi-iface', "set wireless.@wifi-iface[-1].device='radio2'", "set wireless.@wifi-iface[-1].mode='ap'",
                        "set wireless.@wifi-iface[-1].ssid='It'\\''s'", "set wireless.@wifi-iface[-1].disabled='1'")
            self.boot(shell, '5678')
            after = self.wireless()
            self.assertEqual(self.radios(), ['radio0'])
            networks = {options['ssid']: (options['device'], options.get('disabled')) for options in after.values() if options[''] == 'wifi-iface'}
            self.assertEqual(networks, {'Mine': ('radio0', None), 'Guest': ('radio0', None), "It'\\''s": ('radio0', '1')})

    def test_many_radios_of_many_restarts(self):
        for shell in self.each_shell():
            self.fresh()
            self.old(*(f'{n:04x}' for n in range(1, 61)))
            self.boot(shell, 'ffff')
            self.assertEqual((self.radios(), self.wireless()['ap0']['ssid']), (['radio0'], 'Mine'))

    def test_a_driver_loaded_again_in_the_same_boot(self):
        """The card is phy1 then. The detection would add a radio for it, and the hotspot would stay off."""
        card = self.root / 'sys/devices/soc/mmc_host/mmc2/mmc2:5678/mmc2:5678:1'
        card.mkdir(parents=True)
        phys = self.root / 'sys/class/ieee80211'
        self.stub('wifi', DETECT.replace('phy0', '$(ls "$MU300_SYSROOT/sys/class/ieee80211")'))
        for shell in self.each_shell():
            self.fresh()
            for name in ('phy0', 'phy1', 'phy0'):
                shutil.rmtree(phys)
                (phys / name).mkdir(parents=True)
                (phys / name / 'device').symlink_to(card)
                self.card('5678')
                self.event(shell)
                if name == 'phy0':
                    r = self.script(shell, BIN / 'openwrt-wifi-config', **self.device('u30pro', 'u30pro'))
                    self.assertEqual(r.returncode, 0, r.stderr)
                after = self.wireless()
                self.assertEqual((self.radios(), after['radio0']['phy'], after['ap0']['ssid']), (['radio0'], name, 'Mine'))

    def test_a_configuration_that_was_never_set_up(self):
        """An interrupted first boot leaves OpenWrt's own radio and no stamp: the next boot imports the hotspot on one radio."""
        for shell in self.each_shell():
            self.fresh()
            self.card('d9c8')
            self.event(shell, hook=False)
            self.assertIn('mmc2:d9c8', self.wireless()['radio0']['path'])
            self.boot(shell, '5678')
            after = self.wireless()
            self.assertEqual((self.radios(), after['radio0']['phy'], after['ap0']['ssid']), (['radio0'], 'phy0', 'Mine'))
            self.assertNotIn('default_radio0', after)

    def test_the_restored_configuration_of_another_model(self):
        for shell in self.each_shell():
            self.fresh()
            self.old('d9c8')
            self.uci_do("set wireless.radio0.path='platform/soc/soc:ap-apb/2b100000.pcie/pci0001:00/0001:00:00.0/0001:01:00.0'")
            self.boot(shell, '5678')
            after = self.wireless()
            self.assertEqual((self.radios(), after['radio0'].get('path'), after['radio0']['phy']), (['radio0'], None, 'phy0'))
            self.assertEqual(after['ap0']['ssid'], 'Mine')

    def test_unsaved_changes_and_other_models_are_left_alone(self):
        for shell in self.each_shell():
            self.fresh()
            self.old('d9c8', '390b')
            subprocess.run(self.uci + ['set', 'wireless.radio0.channel=44'], check=True)
            saved = (self.root / 'etc/config/wireless').read_text()
            self.boot(shell, '390b')
            self.assertEqual((self.root / 'etc/config/wireless').read_text(), saved)
            subprocess.run(self.uci + ['revert', 'wireless'], check=True)
            (self.root / 'etc/mu300/platform').write_text('mu300\n')   # its radio is on PCIe, with a fixed path
            self.boot(shell, '390b')
            self.assertEqual((self.root / 'etc/config/wireless').read_text(), saved)
            self.fresh('mu300')
            self.boot(shell, 'd9c8')
            self.assertIn('mmc2:d9c8', self.wireless()['radio0']['path'])


if __name__ == '__main__':
    unittest.main()
