#!/usr/bin/env python3
"""Idempotent patches for the pinned OpenWrt 25.12 hostapd and wifi-scripts."""
from pathlib import Path
import argparse


def replace(path, old, new):
    text = path.read_text(encoding='utf-8')
    if new in text:
        return
    if text.count(old) != 1:
        raise ValueError('Unexpected hostapd source: ' + str(path) + ': ' + old[:65])
    path.write_text(text.replace(old, new, 1), encoding='utf-8')


def patch_source(root):
    root = Path(root)
    replace(root / 'src/ap/ap_config.h', '\tint sae_require_mfp;\n',
            '\tint sae_require_mfp;\n\tint unisoc_sae; /* trusted firmware PMK indication */\n')
    replace(root / 'hostapd/config_file.c',
            '\t} else if (os_strcmp(buf, "sae_require_mfp") == 0) {',
            '\t} else if (os_strcmp(buf, "unisoc_sae") == 0) {\n'
            '\t\tif (os_strcmp(pos, "0") && os_strcmp(pos, "1"))\n'
            '\t\t\treturn 1;\n\t\tbss->unisoc_sae = atoi(pos);\n'
            '\t} else if (os_strcmp(buf, "sae_require_mfp") == 0) {')
    path = root / 'src/ap/drv_callbacks.c'
    replace(path, '#include "nan_usd_ap.h"\n',
            '#include "nan_usd_ap.h"\n#include "unisoc_sae.h"\n')
    replace(path, '\t\twpa_auth_set_rsn_selection(sta->wpa_sm, elems.rsn_selection,',
            '''#ifdef CONFIG_SAE
		if (unisoc_sae_import(hapd, sta, req_ies, req_ies_len) < 0) {
			wpa_printf(MSG_INFO, "Unisoc SAE: missing or invalid firmware key indication");
			reason = WLAN_REASON_UNSPECIFIED;
			goto fail;
		}
#endif
		wpa_auth_set_rsn_selection(sta->wpa_sm, elems.rsn_selection,''')
    path = root / 'src/drivers/driver_nl80211_event.c'
    replace(path, 'wpa_hexdump(MSG_DEBUG, "nl80211: Assoc Req IEs",',
            'wpa_hexdump_key(MSG_DEBUG, "nl80211: Assoc Req IEs",')
    (root / 'src/ap/unisoc_sae.h').write_bytes(
        Path(__file__).with_name('hostapd-unisoc-sae.h').read_bytes())
    replace(root / 'src/ap/beacon.c',
            '\t/* If SAE offload is enabled, provide password to lower layer for',
            '''	/* This BSP ABI has no H2E/group negotiation fields. Fail clearly
	 * rather than advertise mechanisms the firmware cannot be configured for.
	 * sae_groups ends with -1 (hostapd_parse_intlist): only a second group
	 * greater than 0 is one the firmware cannot do.
	 */
	if (hapd->conf->unisoc_sae &&
	    (hapd->conf->wpa_key_mgmt & WPA_KEY_MGMT_SAE) &&
	    (!(hapd->iface->drv_flags2 & WPA_DRIVER_FLAGS2_SAE_OFFLOAD_AP) ||
	     (hapd->conf->sae_pwe != SAE_PWE_HUNT_AND_PECK &&
	      hapd->conf->sae_pwe != SAE_PWE_FORCE_HUNT_AND_PECK) ||
	     (hapd->conf->sae_groups &&
	      (hapd->conf->sae_groups[0] != 19 || hapd->conf->sae_groups[1] > 0)))) {
		wpa_printf(MSG_ERROR, "Unisoc SAE: requires firmware offload, hunting-and-pecking and group 19");
		return -1;
	}
	/* If SAE offload is enabled, provide password to lower layer for''')


def patch_reusable_wdev(path):
    """An interface that is administratively up belongs to someone, also without a carrier: the hotspot's while a scan
    or another role pauses its beacons. The UMS9632 build has the same edit (its patch_fullmac); until fusion-1.3.4
    this one got it from there, through the buildroot both use, so it is what the U30 Air was tested with."""
    replace(path,
            '\tfor (let res in data)\n'
            '\t\tif (trim(readfile(`/sys/class/net/${res.ifname}/operstate`)) == "down")\n'
            '\t\t\treturn res.ifname;\n',
            '''\tfor (let res in data) {
\t\tlet flags = readfile(`/sys/class/net/${res.ifname}/flags`);
\t\tif (flags != null && !(int(trim(flags), 16) & 1)) // IFF_UP: preserve configured AP/STA owners.
\t\t\treturn res.ifname;
\t}
''')


def patch_station_key(path):
    """A 64-digit key is the PSK itself, as for an access point: in quotes wpa_supplicant takes it for a passphrase,
    which has 63 characters at most, and the station never joins. OpenWrt c1ce215cb (openwrt-25.12, 2026-12-31)."""
    replace(path,
            '\t\t\tconfig.sae_password = `"${config.key}"`;\n\t\telse\n\t\t\tconfig.psk = `"${config.key}"`;\n',
            '\t\t\tconfig.sae_password = `"${config.key}"`;\n'
            '\t\telse if (length(config.key) == 64)\n\t\t\tconfig.psk = config.key;\n'
            '\t\telse\n\t\t\tconfig.psk = `"${config.key}"`;\n')


def patch_wifi(root):
    root = Path(root)
    patch_reusable_wdev(root / 'usr/share/hostap/common.uc')
    path = root / 'lib/netifd/hostapd.sh'
    # Shared hotspot policy: disable U-APSD advertisement, retaining WMM and
    # the existing beacon/DTIM settings. Also covers restored old UCI values.
    replace(path, '\tset_default uapsd 1\n',
            '\tuapsd=0 # U-APSD is disabled by the shared hotspot policy.\n')
    replace(path, 'hostapd_set_bss_options() {',
            '. /lib/netifd/hostapd-unisoc.sh\n\nhostapd_set_bss_options() {')
    replace(path, '\t[ -n "$spp_amsdu" ] && append bss_conf "spp_amsdu=$spp_amsdu" "$N"\n',
            '\t[ -n "$spp_amsdu" ] && append bss_conf "spp_amsdu=$spp_amsdu" "$N"\n'
            '\n\tunisoc_sae_bss_options\n')
    (root / 'lib/netifd/hostapd-unisoc.sh').write_bytes(
        Path(__file__).with_name('hostapd-unisoc.sh').read_bytes())
    # OpenWrt 25.12 normally uses the ucode generator; the shell path above
    # remains available to builds that deliberately select legacy scripts.
    ucode = root.parent / 'files-ucode/usr/share/ucode/wifi'
    patch_station_key(ucode / 'supplicant.uc')
    path = ucode / 'ap.uc'
    replace(path, '\tconfig.wmm_enabled = 1;\n',
            '\tconfig.wmm_enabled = 1;\n'
            '\tconfig.uapsd_advertisement_enabled = 0; // Shared hotspot policy.\n')
    replace(path, "import * as iface from 'wifi.iface';\n",
            "import * as iface from 'wifi.iface';\n"
            "import { configure as unisoc_sae_config } from 'wifi.unisoc-sae';\n")
    replace(path, '\tiface_auth_type(config, data.config.band);',
            "\tunisoc_sae_config(config, fs.realpath(`/sys/class/ieee80211/${data.phy}/device/driver/module`));\n"
            "\tif (config.unisoc_sae)\n\t\tappend('unisoc_sae', config.unisoc_sae);\n"
            '\tiface_auth_type(config, data.config.band);')
    (ucode / 'unisoc-sae.uc').write_bytes(
        Path(__file__).with_name('hostapd-unisoc.uc').read_bytes())


def patch_reload(root):
    root = Path(root)
    if '/* sc2355-security-reload:' in (root / 'hostapd.uc').read_text():
        return
    # SET_BEACON has no crypto-settings callback in cfg80211. Firmware-SAE
    # configuration changes require START_AP; WPA2 security changes below
    # also recreate the SC2355 BSS rather than retaining old key state.
    replace(root / 'hostapd.uc',
            '\tif (is_equal(old_config.bss, config.bss))\n\t\treturn true;\n',
            '''\tif (is_equal(old_config.bss, config.bss))
		return true;

	/* A changed firmware-SAE BSS needs START_AP with its new password. */
	for (let cfg in [ old_config, config ])
		for (let bss in cfg.bss ?? [])
			for (let line in bss.data ?? [])
				if (line == 'unisoc_sae=1')
					return false;
''')
    # SC2355's CHANGE_BEACON updates IEs only, unlike START_AP. A security
    # change must discard the previous BSS/key state, just as a width change
    # already does. Keep ordinary reloads and unrelated drivers incremental.
    path = root / 'hostapd.uc'
    replace(path, 'import { open, readfile, access } from "fs";',
            'import { open, readfile, access, realpath } from "fs";')
    replace(path, '\t/* A changed firmware-SAE BSS needs START_AP with its new password. */',
            '''	/* sc2355-security-reload: renew firmware BSS and key state together. */
	if (realpath(`/sys/class/ieee80211/${phy}/device/driver/module`) == '/sys/module/sprd_wlan_combo') {
		let security = (bss) => ({
			data: filter(bss.data ?? [], (line) => !!match(line,
				/^(wpa|wpa_passphrase|wpa_psk|wpa_key_mgmt|wpa_pairwise|rsn_pairwise|ieee80211w|sae_password|sae_pwe)=/)),
			psk: bss.hash?.wpa_psk_file,
			sae: bss.hash?.sae_password_file,
		});
		if (!is_equal(map(old_config.bss ?? [], security), map(config.bss ?? [], security)))
			return false;
	}

	/* A changed firmware-SAE BSS needs START_AP with its new password. */''')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=['source', 'wifi', 'reload'])
    parser.add_argument('root', type=Path)
    args = parser.parse_args()
    {'source': patch_source, 'wifi': patch_wifi, 'reload': patch_reload}[args.kind](args.root)
