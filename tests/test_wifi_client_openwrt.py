"""wifi-client on OpenWrt, where wpa_passphrase and pkill do not exist, wpa_cli looks for its socket in /var/run (not
/run), dnsmasq is the resolver and netifd owns the radio; and its boot service, which build-rootfs.sh enables. Ubuntu
keeps wpa_passphrase's hash and its own commands. The scripts run on a fake / with stubs for what touches the device.

The sharing with the LAN and the IPv6 that follows the network are mu300.uplink-share's (its own test:
tests/test_uplink_share.py; with packets: tests/test_wifi_client_sharing.py). Here the shell's part: when it calls the
module (a stand-in that logs and refuses on cue) against the supplicant, the lease and the address - the rules before
the supplicant and the subnet before the address, gone once the radio has left; the lease renewed and followed, never
dropped while the lock is busy, and udhcpc ended at once when leaving (a real busybox udhcpc, as root); the link events,
and the daemon told after the lock is let go; one wifi-client at a time; the hotspot given back only when it was on; the
boot service's leftovers; scan mode, and the toolkit's "Reboot with the hotspot off" in the OpenWrt image itself; and
LuCI's switch of the hotspot, through mu300-post's procd trigger, with the image's procd and rpcd."""
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

from helpers import BIN, TOP, ShellTest, requires, ucode

INIT = TOP / 'openwrt/overlay/etc/init.d/mu300-wifi-client'
HOTSPOT = TOP / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/hotspot.uc'
UCODE = ucode()
BUILD = TOP / 'openwrt/build-rootfs.sh'
PSKHEX = 'ab' * 32
LOG = 'echo "$(basename "$0") $*" >> "$STUBLOG/events"\n'
JOB = '[ ! -e "$STUBLOG/leave-job" ] || /bin/sleep 3 </dev/null >/dev/null 2>&1 &\n'
# mu300.uplink-share's CLI as far as the shell sees it: register refuses without fw4 loaded (only --start-firewall
# starts a firewall that is enabled), on share-refuse, or with networks on share-nonets; withdraw fails on share-stuck;
# status prints two lines; every call logs "share ARGS", and whether the client's lock was free then
SHARE = LOG.replace('basename "$0"', 'echo share') + \
    """if command -v flock >/dev/null 2>&1; then
  flock -n "$STUBLOG/root/run/mu300-wifi-client.lock" true && echo "lock free: $1 $3" >> "$STUBLOG/locks" ||
      echo "lock held: $1 $3" >> "$STUBLOG/locks"
fi
case "$1" in
  register) shift 3; start=; nets=
            for a; do case $a in --start-firewall) start=1 ;; *) nets="$nets $a" ;; esac; done
            [ ! -e "$STUBLOG/share-refuse" ] || exit 1
            if [ ! -e "$STUBLOG/fw4-up" ]; then
              [ -n "$start" ] && [ ! -e "$STUBLOG/fw-disabled" ] || exit 1
              : > "$STUBLOG/fw4-up"
            fi
            [ -z "$nets" ] || [ ! -e "$STUBLOG/share-nonets" ] || exit 1
            echo "${nets# }" > "$STUBLOG/shared"
            [ ! -e "$STUBLOG/leave-job" ] || /bin/sleep 3 </dev/null >/dev/null 2>&1 & ;;
  withdraw) [ ! -e "$STUBLOG/share-stuck" ] || exit 1; rm -f "$STUBLOG/shared"
            [ ! -e "$STUBLOG/leave-job" ] || /bin/sleep 3 </dev/null >/dev/null 2>&1 & ;;
  status) echo "sharing     (the module's line for $3)"; echo "ipv6        (the module's IPv6 line)" ;;
esac
exit 0
"""
# uci as wifi-client still uses it: dnsmasq's section, the LAN's address, the hotspot (the first wifi-iface on radio0,
# its saved "disabled" $STUBLOG/ap-disabled, missing: on)
UCI = LOG + """case "$*" in
  "-q -X show dhcp.@dnsmasq[0]") printf "dhcp.cfg01411c=dnsmasq\\ndhcp.cfg01411c.local=x\\n" ;;
  *.noresolv) [ -e "$STUBLOG/noresolv" ] && echo 1 || exit 1 ;;
  "-q get network.lan.ipaddr") cat "$STUBLOG/lan-ipaddr" 2>/dev/null || exit 1 ;;
  "-q get network.lan.netmask") cat "$STUBLOG/lan-netmask" 2>/dev/null || exit 1 ;;
  "-q get wireless.@wifi-iface[0].device") echo radio0 ;;
  "-q get wireless.@wifi-iface[0].disabled") cat "$STUBLOG/ap-disabled" 2>/dev/null || exit 1 ;;
  "-q set wireless.@wifi-iface[0].disabled="*) echo "${3#*=}" > "$STUBLOG/ap-disabled" ;;
  "-q get wireless.@wifi-iface[1].device") [ -e "$STUBLOG/second-ap" ] && echo radio0 || exit 1 ;;
  "-q get wireless.radio0.disabled") cat "$STUBLOG/radio-disabled" 2>/dev/null || exit 1 ;;
  "-q get "*) exit 1 ;;
esac"""
REGISTER = 'share register wifi-client wlan0 --start-firewall'
# The toolkit's "Reboot with the hotspot off" in OpenWrt itself (ScanModeInTheImage): the image's uci, rc.common and
# busybox, the toolkit, wifi-client and its boot service as they are, and the dashboard's switch (hotspot.uc); stand-ins
# for the radio (iw, the supplicant, udhcpc, ip on "lo"), for netifd ("wifi" puts the hotspot up when its saved setting
# and its radio's are on, as netifd's start at S20 and its reloads do), for mu300.uplink-share, for reboot and for the
# sync before it (in a container, the host's file systems). A reboot: /run and /tmp/.uci go, then the boot service (S15)
# and netifd's start.
IN_THE_IMAGE = r"""set -u
W=/tmp/wcs S=/tmp/stub
fail() { echo "FAIL: $*"; for f in "$W"/*.out; do echo "--- $f"; cat "$f"; done; echo "--- events"; cat "$W/events"
         echo "--- /etc/config/wireless"; cat /etc/config/wireless; exit 1; }
mkdir -p "$W" "$S" /run /var/run/wpa_supplicant /opt/mu300/bin /etc/mu300 /usr/libexec
stub() { printf '#!/bin/sh\necho "%s $*" >> %s/events\n%s\n' "$1" "$W" "$2" > "$S/$1"; chmod 755 "$S/$1"; }
stub iw 'case "$*" in
  *" info") [ -e /tmp/wcs/ap-up ] && printf "\ttype AP\n" || printf "\ttype managed\n" ;;
  *" link") echo "Not connected." ;;
  *" scan") [ ! -e /tmp/wcs/ap-up ] || { echo "command failed: Device or resource busy (-16)"; exit 1; }
            printf "BSS 02:00:00:00:00:01(on lo)\n\tsignal: -45.00 dBm\n\tSSID: TestNet\n\tRSN:\t * Version: 1\n"
            printf "BSS 02:00:00:00:00:02(on lo)\n\tsignal: -70.00 dBm\n\tSSID: Other Net\n" ;;
esac'
stub wifi 'if [ "$(uci -q get wireless.ap0.disabled)" = 1 ] || [ "$(uci -q get wireless.radio0.disabled)" = 1 ]; then
  rm -f /tmp/wcs/ap-up; else : > /tmp/wcs/ap-up; fi'
stub wpa_supplicant ': > /tmp/wcs/supplicant'
stub wpa_cli 'case "$*" in
  *" status") [ -e /tmp/wcs/supplicant ] && printf "wpa_state=COMPLETED\nssid=TestNet\n" ;;
  *" terminate") rm -f /tmp/wcs/supplicant ;;
esac; exit 0'
stub udhcpc 'while [ $# -gt 0 ]; do [ "$1" = -s ] && s=$2; shift; done
exec env interface=lo ip=198.51.100.61 mask=24 router=198.51.100.1 dns=198.51.100.1 "$s" bound'
stub ip 'case "$*" in
  "-4 addr add "*" dev lo") echo "$4" > /tmp/wcs/addr ;;
  "-4 addr flush dev lo") rm -f /tmp/wcs/addr ;;
  "-4 -br addr show lo") [ ! -e /tmp/wcs/addr ] || echo "lo UP $(cat /tmp/wcs/addr)" ;;
esac; exit 0'
stub reboot 'exit 0'
stub sync 'exit 0'
stub sleep 'exit 0'
stub rfkill 'exit 0'
stub timeout 'shift; exec "$@"'
# (wifi-client's name in hex, and its byte counts: a byte each)
stub od 'case "$*" in
  *-tu1*) n=$(wc -c | tr -d " "); while [ "$n" -gt 0 ]; do printf " 97"; n=$((n - 1)); done; echo ;;
  *) cat >/dev/null; echo " 54 65" ;;
esac'
stub mu300-uplink-share '[ "$1" != status ] || printf "sharing     (stand-in)\n"; exit 0'
mv "$S/mu300-uplink-share" /usr/libexec/mu300-uplink-share
export PATH="$S:$PATH" MU300_WIFI_IFACE=lo
cat > /etc/config/wireless <<'C'

config wifi-device 'radio0'
	option type 'mac80211'
	option path 'platform/soc/sprd-wlan'
	option band '5g'
	option channel '36'
	option htmode 'VHT80'
	option country 'CN'

config wifi-iface 'ap0'
	option device 'radio0'
	option network 'lan'
	option mode 'ap'
	option ifname 'wlan0'
	option ssid 'U30Air-ABCD'
	option encryption 'psk2'
	option key 'testkey123'
C
toolkit() { printf "$2" | /opt/mu300/bin/mu300-toolkit menu > "$W/$1.out" 2>&1; }
boot() { rm -rf /run/mu300-wifi-client* /tmp/.uci "$W/ap-up" "$W/supplicant" "$W/addr"
         /etc/init.d/mu300-wifi-client start; wifi up; }
saved() { sed -n "/^config wifi-iface 'ap0'/,/^$/s/^[[:space:]]*option disabled '\(.*\)'/\1/p" /etc/config/wireless; }
FLAG=/etc/mu300/wifi-client-had-ap SCAN=/etc/mu300/wifi-scan-mode
# the dashboard's switch (hotspot.uc's set(), which the keys' toggle goes through too), then netifd's reload
cat > /tmp/panel.uc <<'U'
import { set } from '/src/openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/hotspot.uc';
import { cursor } from 'uci';
let r = set(cursor(), ARGV[0] == 'on', {}, null, null, () => true);
exit(r.ok ? 0 : 1);
U
panel() { ucode /tmp/panel.uc "$1" || fail "the dashboard's switch $1"; wifi up; }
"""
# this tree's wifi-client, toolkit and boot service over the image's (an update keeps /etc/mu300 as it is)
INSTALL = r"""cp /src/rootfs/overlay/opt/mu300/bin/wifi-client /src/rootfs/overlay/opt/mu300/bin/mu300-toolkit \
   /opt/mu300/bin/
cp /src/openwrt/overlay/etc/init.d/mu300-wifi-client /etc/init.d/
"""
SCAN_IN_THE_IMAGE = IN_THE_IMAGE + INSTALL + r"""
boot
[ -e "$W/ap-up" ] || fail "the hotspot at the start"
# Wi-Fi > Join: the radio is the hotspot, so "Reboot with the hotspot off", and yes
toolkit join1 '4\n7\n2\n1\ny\n'
grep -q 'The radio is the hotspot right now' "$W/join1.out" && grep -q '^reboot $' "$W/events" || fail "the toolkit's offer"
[ -e "$SCAN" ] || fail "scan mode armed"
boot
[ ! -e "$W/ap-up" ] || fail "netifd put the hotspot up at the scan-mode boot"
[ "$(saved)" = 1 ] && [ -e "$FLAG" ] || fail "the hotspot's setting off, committed, and owed"
/opt/mu300/bin/wifi-client status > "$W/status1.out"
grep -q '^mode  *off' "$W/status1.out" && grep -q '^scan mode   on: the hotspot stays off, after a reboot too' "$W/status1.out" ||
    fail "status in scan mode"
# a reboot before anything was joined: still off
boot
[ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ -e "$FLAG" ] || fail "the second boot in scan mode"
# Wi-Fi > Join again: the list, the first network, its password
toolkit join2 '4\n7\n2\n1\npassword1\n\n'
grep -q 'scanning' "$W/join2.out" && grep -q 'TestNet' "$W/join2.out" && grep -q 'connected: TestNet' "$W/join2.out" ||
    fail "the scan and the join"
[ -e /run/mu300-wifi-client.active ] && [ ! -e "$SCAN" ] && [ -e "$FLAG" ] && [ ! -e "$W/ap-up" ] || fail "joined"
# Wi-Fi > Disconnect (hotspot comes back)
toolkit leave '4\n7\n4\n'
grep -q 'disconnected' "$W/leave.out" || fail "disconnect"
[ "$(saved)" = 0 ] && [ -e "$W/ap-up" ] && [ ! -e "$FLAG" ] || fail "the hotspot back"
# Wi-Fi > Forget, and the next boot is an ordinary one
toolkit forget '4\n7\n5\n'
boot
[ -e "$W/ap-up" ] && [ ! -e /etc/mu300/wifi-client.conf ] || fail "an ordinary boot afterwards"
echo "ok: the toolkit's reboot with the hotspot off"

# scan-mode off gives the hotspot back
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
boot
[ ! -e "$W/ap-up" ] && [ -e "$FLAG" ] || fail "scan mode, second round"
/opt/mu300/bin/wifi-client scan-mode off > "$W/off.out" || fail "scan-mode off"
grep -q 'the hotspot is on' "$W/off.out" && [ "$(saved)" = 0 ] && [ -e "$W/ap-up" ] && [ ! -e "$FLAG" ] && [ ! -e "$SCAN" ] ||
    fail "scan-mode off: the hotspot back"
echo "ok: scan-mode off"

# the dashboard's switch during scan mode, on and off again, is the user's: the hotspot scan mode held is no longer
# owed, and ending scan mode does not undo that switch-off (the sixth review: it switched the hotspot on)
for end in 'scan-mode off' disconnect forget; do
    /opt/mu300/bin/wifi-client scan-mode on >/dev/null
    boot
    [ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ -e "$FLAG" ] || fail "$end: scan mode holds the hotspot"
    panel on
    [ -e "$W/ap-up" ] && [ "$(saved)" = 0 ] && [ ! -e "$FLAG" ] || fail "$end: the dashboard's switch-on"
    panel off
    /opt/mu300/bin/wifi-client $end > "$W/end.out" 2>&1 || fail "$end after the dashboard's switch"
    [ "$(saved)" = 1 ] && [ ! -e "$W/ap-up" ] && [ ! -e "$SCAN" ] || fail "$end: the dashboard's switch-off undone"
    boot
    [ "$(saved)" = 1 ] && [ ! -e "$W/ap-up" ] || fail "$end: the next boot"
    panel on
done
echo "ok: the user's switch during scan mode"

# the user's own switch-off (the dashboard's) is never undone: scan mode keeps nothing off, ending it gives nothing back
panel off
[ "$(saved)" = 1 ] && [ ! -e "$W/ap-up" ] || fail "switched off"
for end in 'scan-mode off' disconnect; do
    /opt/mu300/bin/wifi-client scan-mode on >/dev/null
    boot
    /opt/mu300/bin/wifi-client $end > "$W/end.out" 2>&1 || fail "$end"
    [ "$(saved)" = 1 ] && [ ! -e "$W/ap-up" ] && [ ! -e "$FLAG" ] && [ ! -e "$SCAN" ] || fail "$end: switched on"
done
echo "ok: the user's switch-off"
echo PASS
"""
# An update from a release whose scan mode did nothing on OpenWrt (1.3.3, in fusion-133-mu300's image): its own
# "scan-mode on" and boot service first, then this tree's over them, /etc/mu300 as the release left it (the sixth
# review: the first boot after the update switched the hotspot off, and it stayed off at every boot)
UPDATE_IN_THE_IMAGE = IN_THE_IMAGE + r"""
if ! grep -q wifi-scan-mode /opt/mu300/bin/wifi-client 2>/dev/null || grep -q SCANMARK /opt/mu300/bin/wifi-client ||
   [ ! -x /etc/init.d/mu300-wifi-client ]; then
    echo "SKIP: no release's wifi-client with the old scan mode in this image"; exit 0
fi
boot
[ -e "$W/ap-up" ] || fail "the hotspot at the start"
/opt/mu300/bin/wifi-client scan-mode on > "$W/release.out" 2>&1 || fail "the release's scan-mode on"
[ -e "$SCAN" ] && [ ! -s "$SCAN" ] || fail "the release's scan-mode file (empty)"
boot
[ -e "$W/ap-up" ] && [ -e "$SCAN" ] || fail "the release's boot (its scan mode did nothing on OpenWrt)"
""" + INSTALL + r"""
for n in 1 2; do
    boot
    [ -e "$W/ap-up" ] && [ "$(saved)" != 1 ] && [ ! -e "$FLAG" ] && [ ! -e "$SCAN" ] || fail "boot $n after the update"
done
/opt/mu300/bin/wifi-client status > "$W/status.out" 2>&1
! grep -q '^scan mode' "$W/status.out" || fail "status after the update"
# scan mode that this one arms holds the hotspot as before
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
boot
[ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ -e "$FLAG" ] || fail "scan mode armed after the update"
echo PASS
"""
# LuCI's wireless page in OpenWrt itself (the seventh review): its switch on and off of the hotspot scan mode holds,
# then disconnect, forget or "scan-mode off", undid that switch-off. LuCI saves and applies through rpcd in its own
# session, as the image's wireless.js does it (the eighth review: the test had set disabled=0 and applied with
# rollback): Enable deletes the "disabled" of the network and of its radio, Disable sets both to 1, and the page
# applies at once, unchecked (rpcd's apply without rollback); its Edit dialog's Save & Apply goes with rollback, and
# the page confirms.
# rpcd's apply sends procd's config.change for the package; mu300-post's trigger runs "wifi-client settle" then. And an
# rpcd client's switch-on applied with rollback, confirmed or rolled back. The image's ubusd, procd (its service
# manager only: not as init) and rpcd, and mu300-post's service_triggers as they are (its start_service is not run
# here). A wrapper around wifi-client records the settles it ran, so each step waits for its trigger (procd delays it
# by a second); netifd's reload is "wifi up".
LUCI_IN_THE_IMAGE = IN_THE_IMAGE + INSTALL + r"""
mv /opt/mu300/bin/wifi-client /opt/mu300/bin/wifi-client.real
cat > /opt/mu300/bin/wifi-client <<'X'
#!/bin/sh
/opt/mu300/bin/wifi-client.real "$@"; rc=$?
[ "${1:-}" != settle ] || { echo "$rc" >> /tmp/wcs/settled; echo "$rc" >> /tmp/wcs/settled.all; }
exit $rc
X
chmod 755 /opt/mu300/bin/wifi-client
{ cat /src/openwrt/overlay/etc/init.d/mu300-post; echo 'start_service() { :; }'; } > /etc/init.d/mu300-post
chmod 755 /etc/init.d/mu300-post
up() {  # up WHAT TEST...: wait (30 s at most) until TEST holds (the image's sleep takes whole seconds)
    what=$1; shift; n=0
    until "$@" >/dev/null 2>&1; do n=$((n + 1)); [ "$n" -lt 30 ] || fail "$what did not start"; /bin/sleep 1; done
}
mkdir -p /var/run/ubus /var/lock   # (as /etc/init.d/boot makes them; procd_lock's file is in /var/lock)
/sbin/ubusd </dev/null >/dev/null 2>&1 &
up ubusd ubus list
/sbin/procd </dev/null >/dev/null 2>&1 &
up procd ubus -t 1 wait_for service
/sbin/rpcd </dev/null >/dev/null 2>&1 &
up rpcd ubus -t 1 wait_for uci session
/etc/init.d/mu300-post start >/dev/null 2>&1 || fail "mu300-post's triggers"
ubus call service list '{"name":"mu300-post","verbose":true}' > "$W/service.out"
grep -q '"/opt/mu300/bin/wifi-client"' "$W/service.out" || fail "no trigger runs wifi-client"
SID=$(ubus call session create '{"timeout":3600}' | jsonfilter -e '@.ubus_rpc_session')
ACL='[["wireless","read"],["wireless","write"]]'
ubus call session grant "{\"ubus_rpc_session\":\"$SID\",\"scope\":\"uci\",\"objects\":$ACL}" || fail "the grant"
MISSED=
settled() {  # settled WHAT: wait (30 s at most) for the settle the trigger runs for WHAT's commit
    n=0
    until [ -s "$W/settled" ]; do
        n=$((n + 1)); [ "$n" -lt 30 ] || { MISSED="$MISSED, $1"; return; }; /bin/sleep 1
    done
    : > "$W/settled"
}
quiet() {  # a reload_config whose event depends on what came before: its settle, if any, is over
    /bin/sleep 3; : > "$W/settled"
}
rpc() { ubus call uci "$1" "$2" >/dev/null || fail "rpcd uci $1 $2"; }
luci() {  # luci on|off [PACKAGE]: LuCI's Enable or Disable of the hotspot, as its network_updown does it; netifd
          # reloads. PACKAGE: another package's config.change right after it, within procd's trigger delay
    if [ "$1" = on ]; then   # the network's "disabled" and its radio's deleted (those that are set)
        for s in ap0 radio0; do
            [ -z "$(uci -q get "wireless.$s.disabled")" ] ||
                rpc delete "{\"ubus_rpc_session\":\"$SID\",\"config\":\"wireless\",\"section\":\"$s\",
                             \"options\":[\"disabled\"]}"
        done
    else                     # both set to 1 (radio0 has no other network)
        for s in ap0 radio0; do
            rpc set "{\"ubus_rpc_session\":\"$SID\",\"config\":\"wireless\",\"section\":\"$s\",
                      \"values\":{\"disabled\":\"1\"}}"
        done
    fi
    # map.save(), then ui.changes.apply() with no argument: apply_unchecked, rpcd's apply without rollback
    rpc apply "{\"ubus_rpc_session\":\"$SID\",\"rollback\":false}"
    [ -z "${2:-}" ] || ubus call service event "{\"type\":\"config.change\",\"data\":{\"package\":\"$2\"}}"
    settled "LuCI's switch $1"; wifi up
}
luci_edit() {  # luci_edit OPTION VALUE: the network's Edit dialog, then Save & Apply (with rollback; the page confirms)
    rpc set "{\"ubus_rpc_session\":\"$SID\",\"config\":\"wireless\",\"section\":\"ap0\",\"values\":{\"$1\":\"$2\"}}"
    rpc apply "{\"ubus_rpc_session\":\"$SID\",\"rollback\":true,\"timeout\":60}"
    rpc confirm "{\"ubus_rpc_session\":\"$SID\"}"
    settled "LuCI's $1=$2"; wifi up
}
# another rpcd client, in a session of its own: the hotspot's switch-on applied with rollback (client_on SECONDS)
CID=$(ubus call session create '{"timeout":3600}' | jsonfilter -e '@.ubus_rpc_session')
ubus call session grant "{\"ubus_rpc_session\":\"$CID\",\"scope\":\"uci\",\"objects\":$ACL}" ||
    fail "the client's grant"
client_on() {
    rpc revert "{\"ubus_rpc_session\":\"$CID\",\"config\":\"wireless\"}"   # (what a rollback put back in its session)
    rpc delete "{\"ubus_rpc_session\":\"$CID\",\"config\":\"wireless\",\"section\":\"ap0\",\"options\":[\"disabled\"]}"
    rpc apply "{\"ubus_rpc_session\":\"$CID\",\"rollback\":true,\"timeout\":$1}"
    settled "the client's switch-on"; wifi up
}
radio() {
    sed -n "/^config wifi-device 'radio0'/,/^$/s/^[[:space:]]*option disabled '\(.*\)'/\1/p" /etc/config/wireless
}
state() { echo "hotspot $([ -e "$W/ap-up" ] && echo UP || echo DOWN), disabled=$(saved), radio0 disabled=$(radio)," \
               "had-ap $([ -e "$FLAG" ] && echo present || echo absent)"; }
reload_config   # (the first one only takes the configuration's sums)
boot
[ -e "$W/ap-up" ] || fail "the hotspot at the start"
for end in disconnect forget 'scan-mode off'; do
    /opt/mu300/bin/wifi-client scan-mode on >/dev/null
    reload_config; quiet   # (its sums with the hotspot on, as it is)
    boot
    [ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ -e "$FLAG" ] || fail "$end: scan mode holds the hotspot"
    # wifi-client's own commit, seen through reload_config's event: still owed
    reload_config; settled "reload_config after the hold"
    [ -e "$FLAG" ] || fail "$end: wifi-client's own hold taken for the user's switch"
    luci on
    [ -e "$W/ap-up" ] && [ -z "$(saved)" ] && [ -z "$(radio)" ] || fail "$end: LuCI's switch-on: $(state)"
    owed=$([ -e "$FLAG" ] && echo "still owed after LuCI's switch-on")
    luci off
    [ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ "$(radio)" = 1 ] || fail "$end: LuCI's switch-off: $(state)"
    /opt/mu300/bin/wifi-client $end > "$W/end.out" 2>&1 || fail "$end"
    [ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ "$(radio)" = 1 ] || fail "$end: LuCI's switch-off undone: $(state)"
    boot
    [ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ "$(radio)" = 1 ] || fail "$end: the next boot: $(state)"
    [ -z "$owed" ] || fail "$end: $owed"
    luci on
done
echo "ok: LuCI's switch during scan mode"
# (the ninth review) another package's event within procd's trigger delay, as a second apply or reload_config's next
# package sends it: procd matches each event against the trigger's rule as it comes, and only the command waits
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
boot
luci on dhcp
[ -e "$W/ap-up" ] && [ ! -e "$FLAG" ] || fail "LuCI's switch-on, then another package's event: $(state)"
/opt/mu300/bin/wifi-client scan-mode off >/dev/null || fail "scan-mode off after another package's event"
echo "ok: another package's event within the delay"
# an edit of LuCI's that leaves the held hotspot off (its name): still owed, and leaving gives it back
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
boot
luci_edit ssid Other
[ ! -e "$W/ap-up" ] && [ -e "$FLAG" ] || fail "LuCI's other edit: $(state)"
/opt/mu300/bin/wifi-client scan-mode off >/dev/null || fail "scan-mode off after LuCI's other edit"
[ -e "$W/ap-up" ] && [ "$(saved)" = 0 ] && [ ! -e "$FLAG" ] || fail "LuCI's other edit, then scan-mode off: $(state)"
echo "ok: what stays owed"
# (the eighth review) the client's switch-on never confirmed: rpcd rolls it back, and the hotspot is owed again -
# ending scan mode gives it back (87809f2dd: the same; the seventh review's fix left it off, no longer owed)
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
boot
[ ! -e "$W/ap-up" ] && [ -e "$FLAG" ] || fail "rolled back: scan mode holds the hotspot"
client_on 5
[ -e "$W/ap-up" ] && [ ! -e "$FLAG" ] || fail "the client's switch-on, not confirmed yet: $(state)"
settled "rpcd's rollback"; wifi up
[ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ -e "$FLAG" ] || fail "the switch-on rolled back: $(state)"
/opt/mu300/bin/wifi-client scan-mode off > "$W/off.out" || fail "scan-mode off after the rollback"
grep -qx 'scan mode is off, the hotspot is on' "$W/off.out" && [ -e "$W/ap-up" ] && [ ! -e "$FLAG" ] ||
    fail "rolled back, then scan-mode off: $(state)"
# scan mode ended while it stood: the rollback gives the hotspot back at once
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
boot
client_on 8
/opt/mu300/bin/wifi-client scan-mode off > "$W/off.out" || fail "scan-mode off before the rollback"
grep -qx 'scan mode is off, the hotspot is on' "$W/off.out" || fail "scan-mode off before the rollback: $(state)"
settled "rpcd's rollback after scan mode"; wifi up
[ -e "$W/ap-up" ] && [ "$(saved)" = 0 ] && [ ! -e "$FLAG" ] || fail "rolled back after scan mode ended: $(state)"
echo "ok: a rolled-back switch-on"
# confirmed: the switch-on stands, and LuCI's switch-off after it stays
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
boot
client_on 60
rpc confirm "{\"ubus_rpc_session\":\"$CID\"}"
luci off
/opt/mu300/bin/wifi-client scan-mode off >/dev/null || fail "scan-mode off after the confirm"
[ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ ! -e "$FLAG" ] || fail "confirmed, then LuCI's switch-off: $(state)"
luci on
# confirmed, then switched off by hand into the very file it was before (another file, the same bytes): no rollback
/opt/mu300/bin/wifi-client scan-mode on >/dev/null
reload_config; quiet   # (its sums with the hotspot on)
boot
cp /etc/config/wireless "$W/before"
client_on 60
rpc confirm "{\"ubus_rpc_session\":\"$CID\"}"
uci set wireless.ap0.disabled=1; uci commit wireless
cmp -s "$W/before" /etc/config/wireless || fail "by hand: not the file as it was before the switch-on"
reload_config; settled "reload_config after the switch-off by hand"; wifi up
/opt/mu300/bin/wifi-client scan-mode off >/dev/null || fail "scan-mode off after the switch-off by hand"
[ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] && [ ! -e "$FLAG" ] || fail "confirmed, then switched off by hand: $(state)"
echo "ok: a confirmed switch-on"
# uci by hand: with reload_config its event settles it; with "wifi" alone there is none, and leaving gives it back
for how in reload_config wifi; do
    uci set wireless.ap0.disabled=0; uci commit wireless; wifi up
    /opt/mu300/bin/wifi-client scan-mode on >/dev/null
    boot
    [ ! -e "$W/ap-up" ] && [ -e "$FLAG" ] || fail "uci by hand ($how): scan mode holds the hotspot"
    for v in 0 1; do
        uci set wireless.ap0.disabled=$v; uci commit wireless
        if [ "$how" = reload_config ]; then reload_config; settled "uci by hand ($v), reload_config"; fi
        wifi up
    done
    /opt/mu300/bin/wifi-client disconnect >/dev/null 2>&1 || fail "disconnect after uci by hand"
    if [ "$how" = reload_config ]; then
        [ ! -e "$W/ap-up" ] && [ "$(saved)" = 1 ] || fail "uci by hand, reload_config: $(state)"
    else
        [ -e "$W/ap-up" ] && [ "$(saved)" = 0 ] || fail "uci by hand, wifi: $(state)"
    fi
done
echo "ok: uci by hand"
[ -z "$MISSED" ] || fail "no settle from the trigger for: ${MISSED#, }"
grep -qvx 0 "$W/settled.all" && fail "a settle that failed"
echo PASS
"""


def alive(pid):
    """PID is a process that has not ended (a zombie has)."""
    try:
        with open(f'/proc/{pid}/stat') as f:
            return f.read().rsplit(')', 1)[1].split()[0] != 'Z'
    except (OSError, IndexError):
        return False


class OpenWrtWifiClient(ShellTest):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root'
        for d in ('sys/class/net/wlan0', 'etc/mu300', 'etc/init.d', 'run', 'tmp', 'usr/libexec'):
            (self.root / d).mkdir(parents=True)
        # (not /var/run: the control socket's directory is only a line in the supplicant's configuration)
        text = re.sub(r'(?<![\w/}])(/(?:etc|run|sys|tmp|usr/libexec)/)', lambda m: f'{self.root}{m[1]}',
                      (BIN / 'wifi-client').read_text())
        # (rpcd's snapshot of a configuration it may still roll back: settle_ap)
        text = text.replace('/var/run/rpcd/', f'{self.root}/var/run/rpcd/')
        self.wifi = self.tmp / 'wifi-client'
        self.wifi.write_text(text)
        self.wifi.chmod(0o755)
        share = self.root / 'usr/libexec/mu300-uplink-share'
        share.write_text('#!/bin/sh\n' + SHARE)
        share.chmod(0o755)
        self.conf = self.root / 'etc/mu300/wifi-client.conf'
        self.dns = self.root / 'tmp/dnsmasq.cfg01411c.d/mu300-wifi-client.conf'
        self.lock = self.root / 'run/mu300-wifi-client.lock'
        self.flag = self.root / 'etc/mu300/wifi-client-had-ap'
        self.scan = self.root / 'etc/mu300/wifi-scan-mode'
        self.active = self.root / 'run/mu300-wifi-client.active'
        self.lease_pid = self.root / 'run/mu300-wifi-client.dhcp.pid'
        dnsmasq = self.root / 'etc/init.d/dnsmasq'
        dnsmasq.write_text('#!/bin/sh\n[ "$1" = running ] && { [ -e "$STUBLOG/dnsmasq-up" ]; exit; }\n'
                           'echo "dnsmasq $*" >> "$STUBLOG/events"\n' + JOB)
        dnsmasq.chmod(0o755)
        self.stub('id', 'echo 0')
        self.stub('sleep', 'exit 0')
        self.stub('rfkill', 'exit 0')
        self.stub('systemctl', LOG)
        self.stub('wifi', LOG + JOB)
        self.stub('logger', LOG)
        self.stub('pgrep', 'exit 1')
        # OpenWrt has no pkill (and the host's would kill other processes that match)
        self.stub('pkill', 'exit 127')
        self.stub('iw', 'case "$*" in *info) printf "\\ttype %s\\n" "$(cat "$STUBLOG/iftype" 2>/dev/null || echo managed)" ;;\n'
                  '  *link) [ -e "$STUBLOG/assoc" ] && echo "Connected to 02:00:00:00:00:01 (on wlan0)" || echo "Not connected." ;;\nesac')
        # the supplicant: the configuration it was started with, joined at once unless $STUBLOG/never
        self.stub('wpa_supplicant', LOG + 'cp "$5" "$STUBLOG/used"; : > "$STUBLOG/supplicant"')
        self.stub('wpa_cli', LOG + 'case "$3" in\n'
                  '  status) [ -e "$STUBLOG/supplicant" ] || exit 1\n'
                  '          [ -e "$STUBLOG/never" ] && echo wpa_state=SCANNING || printf "wpa_state=COMPLETED\\nssid=x\\n" ;;\n'
                  '  terminate) [ -e "$STUBLOG/supplicant" ] || exit 1; rm "$STUBLOG/supplicant" ;;\nesac')
        # the first lease, from udhcpc (which writes its pid file again once in the background: the tests do that)
        self.stub('udhcpc', LOG + 'exec env interface=wlan0 ip=10.20.30.61 mask=24 router=10.20.30.1 dns="10.20.30.1 10.20.30.2" '
                                  f'"{self.wifi}" bound')
        self.stub('ip', LOG + 'case "$*" in\n'
                  '  "-4 route show default") cat "$STUBLOG/routes" 2>/dev/null ;;\n'
                  '  "-4 addr add "*" dev wlan0") echo "$4" > "$STUBLOG/addr" ;;\n'
                  '  "-4 addr flush dev wlan0") rm -f "$STUBLOG/addr" ;;\n'
                  '  "-4 -br addr show wlan0") [ ! -e "$STUBLOG/addr" ] || echo "wlan0 UP $(cat "$STUBLOG/addr")" ;;\n'
                  '  "link show dev wlan0") cat "$STUBLOG/link" 2>/dev/null ;;\n'
                  '  "-4 -o addr show dev br-lan") [ ! -e "$STUBLOG/br-lan" ] || cat "$STUBLOG/br-lan" ;;\nesac')
        self.stub('uci', UCI)

    def fresh(self, openwrt=True, firewall=True):
        for name in ('events', 'locks', 'used', 'supplicant', 'never', 'noresolv', 'dnsmasq-up', 'addr', 'assoc', 'shared',
                     'fw4-up', 'fw-disabled', 'share-refuse', 'share-nonets', 'share-stuck', 'ap-disabled', 'lan-ipaddr',
                     'lan-netmask', 'br-lan', 'routes', 'leave-job', 'second-ap', 'radio-disabled', 'link',
                     'iftype'):
            (self.tmp / name).unlink(missing_ok=True)
        # the firewall is up, as it is for any join but the one at boot
        if firewall:
            (self.tmp / 'fw4-up').touch()
        for path in (self.conf, self.dns, self.flag, self.scan, *(self.root / 'run').iterdir()):
            path.unlink(missing_ok=True)
        shutil.rmtree(self.root / 'var', ignore_errors=True)
        shutil.rmtree(self.root / 'etc/config', ignore_errors=True)
        release = self.root / 'etc/openwrt_release'
        release.write_text("DISTRIB_ID='OpenWrt'\n") if openwrt else release.unlink(missing_ok=True)

    def events(self):
        path = self.tmp / 'events'
        return path.read_text().splitlines() if path.exists() else []

    def shares(self, events=None):
        return [e for e in (self.events() if events is None else events) if e.startswith('share ')]

    def connect(self, shell, *args):
        return self.script(shell, self.wifi, 'connect', *args)

    def assertBefore(self, events, *steps):
        at = [next((i for i, e in enumerate(events) if e.startswith(s)), None) for s in steps]
        self.assertNotIn(None, at, f'{steps} in {events}')
        self.assertEqual(at, sorted(at), f'{steps} out of order in {events}')

    def lease(self, shell, action, **lease):
        """udhcpc's later call, from a parent whose pid is in the pid file, as udhcpc's once in the background (gone
        afterwards: a disconnect signals that pid)."""
        return subprocess.run(['sh', '-c', 'echo $$ > "$0"; "$@"; exit $?', str(self.lease_pid), *shell, str(self.wifi),
                               action], capture_output=True, text=True, env=self.env(**lease), timeout=60)

    def test_password_without_wpa_passphrase(self):
        self.stub('wpa_passphrase', LOG + 'exit 127')
        for shell in self.each_shell():
            for ssid, password in (('Home', 'plain pass#1'), ('Test "Net" \\back ü', 'pa"ss\\wo rd $x ü\''),
                                   (' "', '  ""# "odd  ')):
                self.fresh()
                r = self.connect(shell, ssid, password)
                self.assertEqual(r.returncode, 0, r.stderr)
                used = (self.tmp / 'used').read_text()
                self.assertIn('ctrl_interface=/var/run/wpa_supplicant\n', used)
                # (the SC2355's scheduled scan ends after one result: the supplicant scans by itself)
                self.assertIn('\ndisable_scan_offload=1\nnetwork={\n', used)
                self.assertIn(f'\tssid={ssid.encode().hex()}\n', used)
                self.assertIn(f'\tpsk="{password}"\n', used)
                self.assertFalse([e for e in self.events() if e.startswith('wpa_passphrase')])

    def test_a_password_the_file_cannot_say_is_refused(self):
        # the reader takes a # after an odd number of quotes for a comment, and would join with half the password;
        # refused, like one that is too short, before anything is touched: the hotspot stays as it is
        for shell in self.each_shell():
            for password, why in (('a"b#cdefgh', 'could not build'), ('a"b"c"d#ef', 'could not build'),
                                  ('short', '8 to 63 bytes')):
                self.fresh()
                r = self.connect(shell, 'Home', password)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
                self.assertFalse((self.tmp / 'used').exists())
                self.assertFalse([e for e in self.events() if e.startswith(('uci -q set wireless', 'wpa_cli', 'share'))])

    def assertRefusedUntouched(self, r, why):
        """Refused before anything changed: the hotspot, the supplicant, the sharing and the saved network as they were."""
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(why, r.stderr)
        self.assertFalse((self.tmp / 'used').exists())
        self.assertFalse([e for e in self.events()
                          if e.startswith(('uci -q set wireless', 'wifi', 'wpa_', 'share', 'systemctl', 'pkill'))], self.events())

    def test_names_and_passphrases_are_counted_in_bytes_before_anything_is_touched(self):
        # wpa_supplicant takes a name of 1 to 32 bytes and a passphrase of 8 to 63 (or the key, 64 hex digits). The
        # old check counted only a passphrase's length, in characters under bash and bytes under dash, so the rest came
        # through, the hotspot was taken down, and the supplicant refused it only then; a newline also wrote a line of
        # its own into wifi-client.conf. The same rules whichever shell runs it, and for the saved file at boot.
        name_bad = ('x' * 33, 'é' * 17, 'Home\nPSK=injected', 'Tab\there', 'del\x7f', 'esc\x1b[0m')
        psk_bad = ('pass12', 'ü' * 3 + 'x', 'p' * 64, 'p' * 65, 'é' * 32, 'ab' * 31 + 'gh', 'ab' * 32 + 'a',
                   'password1\nENABLE=0', 'pass\tword1', 'password\x7f')
        for shell in self.each_shell():
            for ssid in name_bad:
                with self.subTest(ssid=ssid):
                    self.fresh()
                    self.assertRefusedUntouched(self.connect(shell, ssid, 'password1'), '1 to 32 bytes')
                    self.assertFalse(self.conf.exists())
            for password in psk_bad:
                with self.subTest(password=password):
                    self.fresh()
                    self.assertRefusedUntouched(self.connect(shell, 'Home', password), '8 to 63 bytes')
                    self.assertFalse(self.conf.exists())
            # a saved network that would not do is refused at the boot join the same way
            self.fresh()
            saved = 'SSID=Home\nPSK=pass12\nENABLE=1\nMETRIC=50\n'
            self.conf.write_text(saved)
            self.assertRefusedUntouched(self.script(shell, self.wifi, 'up'), '8 to 63 bytes')
            self.assertEqual(self.conf.read_text(), saved)
            # what does: bytes, not characters (32 of them, 8 and 63), and the key itself as it is
            for ssid, password in (('é' * 16, 'ü' * 4), ('x' * 32, 'p' * 63), ('Home', 'Ab' * 32)):
                with self.subTest(ssid=ssid, password=password):
                    self.fresh()
                    r = self.connect(shell, ssid, password)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    used = (self.tmp / 'used').read_text(encoding='utf-8')
                    self.assertIn(f'\tssid={ssid.encode().hex()}\n', used)
                    psk = password if len(password) == 64 else f'"{password}"'
                    self.assertIn(f'\tpsk={psk}\n\tkey_mgmt=WPA-PSK\n', used)
                    self.assertEqual(self.conf.read_text(encoding='utf-8').splitlines()[:3], [f'SSID={ssid}', f'PSK={password}', 'ENABLE=1'])

    def test_the_key_itself_on_ubuntu(self):
        # wpa_passphrase takes passphrases only: the key goes in as it would have written it
        self.stub('wpa_passphrase', LOG + 'exit 1')
        self.stub('resolvectl', LOG)
        self.stub('pkill', LOG + 'case "$*" in *wpa_supplicant*) rm -f "$STUBLOG/supplicant" ;; esac')
        for shell in self.each_shell():
            self.fresh(openwrt=False)
            r = self.connect(shell, 'Home', 'Ab' * 32)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertRegex((self.tmp / 'used').read_text(),
                             r'\Actrl_interface=\S*/run/wpa_supplicant\nnetwork=\{\n\tssid="Home"\n\tpsk=' + 'Ab' * 32 + r'\n\}\n\Z')
            self.assertFalse([e for e in self.events() if e.startswith('wpa_passphrase')])
            self.fresh(openwrt=False)
            self.assertRefusedUntouched(self.connect(shell, 'Home\nx', 'password1'), '1 to 32 bytes')

    def test_open_network(self):
        for shell in self.each_shell():
            self.fresh()
            r = self.connect(shell, 'Cafe # 1')
            self.assertEqual(r.returncode, 0, r.stderr)
            used = (self.tmp / 'used').read_text()
            self.assertIn(f'\tssid={b"Cafe # 1".hex()}\n\tkey_mgmt=NONE\n', used)
            self.assertNotIn('psk', used)

    def test_the_networks_dns_servers_reach_dnsmasq(self):
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertEqual(self.dns.read_text(), 'server=10.20.30.1\nserver=10.20.30.2\n')
            self.assertEqual(self.events().count('dnsmasq restart'), 1)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse(self.dns.exists())
            self.assertEqual(self.events().count('dnsmasq restart'), 2)
            # at the boot join dnsmasq is not up yet and reads the directory when it starts
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue(self.dns.exists())
            self.assertNotIn('dnsmasq restart', self.events())
            # "noresolv": only the servers the user chose
            self.fresh()
            (self.tmp / 'noresolv').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertFalse(self.dns.exists())

    def test_the_radio_is_kept_and_given_back(self):
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            # netifd deletes a station that is not connected when the Wi-Fi goes down
            self.assertNotIn('wifi down', self.events())
            self.assertIn('uci -q set wireless.@wifi-iface[0].disabled=1', self.events())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse((self.tmp / 'supplicant').exists(), 'the supplicant is still running')
            self.assertIn('uci -q set wireless.@wifi-iface[0].disabled=0', self.events())
            self.assertEqual(self.events()[-1], 'wifi up')
            # a join that fails ends the same way
            self.fresh()
            (self.tmp / 'never').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 1)
            self.assertFalse((self.tmp / 'supplicant').exists())
            self.assertEqual(self.events()[-1], 'wifi up')

    def test_a_hotspot_switched_off_stays_off(self):
        # On OpenWrt the hotspot counted as on whatever its setting (the processes of wpad always run, and the check
        # ended in "is_openwrt ||"), so leaving, and every failed join, switched on a hotspot the user had switched off
        for shell in self.each_shell():
            for leave in ('disconnect', 'forget', 'failed join', 'no address'):
                self.fresh()
                (self.tmp / 'ap-disabled').write_text('1\n')
                if leave == 'failed join':
                    (self.tmp / 'never').touch()
                if leave == 'no address':
                    (self.tmp / 'share-nonets').touch()
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 0 if leave in ('disconnect', 'forget') else 1, r.stderr)
                if r.returncode == 0:
                    self.assertEqual(self.script(shell, self.wifi, leave).returncode, 0)
                events = self.events()
                self.assertFalse([e for e in events if e.startswith(('wifi', 'uci -q set wireless'))], (leave, events))
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')
                self.assertFalse(self.flag.exists())
                self.assertIn('mode        off', self.script(shell, self.wifi, 'status').stdout)

    def test_the_hotspot_comes_back_after_a_reboot_in_between(self):
        # the setting that keeps netifd off the radio is saved, so the boot join after a reboot finds the hotspot off -
        # by wifi-client's doing: leaving gives it back all the same
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue(self.flag.exists())
            for path in (self.root / 'run').iterdir():   # the reboot: /run is gone, the radio a station again
                path.unlink()
            (self.tmp / 'supplicant').unlink()
            (self.tmp / 'addr').unlink()
            self.assertEqual(self.script(shell, self.wifi, 'up').returncode, 0)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertEqual(self.events()[-3:], ['uci -q set wireless.@wifi-iface[0].disabled=0', 'uci -q commit wireless',
                                                  'wifi up'])
            self.assertFalse(self.flag.exists())

    def test_a_network_the_released_builds_saved(self):
        # (wifi-client-core#6) The releases up to 1.3.3 kept the flag in /run, but they never had the radio with the
        # hotspot up: an access point cannot become a station, so they saved the network and asked for a reboot, and
        # joined nothing (their image had no wpa_cli, no wpa_passphrase and no boot link). A network they saved comes with
        # the hotspot on, and its first boot join here records that: leaving, or that join failing, gives it back. One
        # that is off (disabled=1: all that a switch-off leaves, the dashboard's or the old build's own, byte for byte)
        # stays off - nothing tells the build's from the user's - through disconnect, leftovers and forget. (1.3.3's
        # disconnect and forget switched the hotspot on whatever had switched it off, the dashboard included: measured
        # in its image. This pins the decision; it is no fix.)
        for shell in self.each_shell():
            for on, joins in ((True, True), (True, False), (False, True), (False, False)):
                self.fresh(firewall=False)
                self.conf.write_text('SSID=Home\nPSK=password1\nENABLE=1\nMETRIC=50\n')
                if not on:
                    (self.tmp / 'ap-disabled').write_text('1\n')
                if not joins:
                    (self.tmp / 'never').touch()
                r = self.script(shell, self.wifi, 'up')
                self.assertEqual(r.returncode, 0 if joins else 1, r.stderr)
                if joins:
                    self.assertEqual(self.flag.exists(), on, (on, joins))
                    self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                else:
                    self.assertEqual(self.script(shell, self.wifi, 'leftovers').returncode, 0)
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n' if on else '1\n', (on, joins))
                self.assertEqual(self.events().count('wifi up'), 1 if on else 0, (on, joins))
                self.assertFalse(self.flag.exists())
                self.assertEqual(self.script(shell, self.wifi, 'forget').returncode, 0)
                self.assertFalse(self.conf.exists())
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n' if on else '1\n', (on, joins, 'forget'))
                self.assertEqual(self.events().count('wifi up'), 1 if on else 0, (on, joins, 'forget'))

    def test_ubuntu_is_unchanged(self):
        self.stub('wpa_passphrase', LOG + f'printf \'network={{\\n\\tssid="%s"\\n\\tpsk={PSKHEX}\\n}}\\n\' "$1"')
        self.stub('resolvectl', LOG)
        self.stub('pkill', LOG + 'case "$*" in *wpa_supplicant*) rm -f "$STUBLOG/supplicant" ;; esac')
        for shell in self.each_shell():
            self.fresh(openwrt=False)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            used = (self.tmp / 'used').read_text()
            self.assertRegex(used, r'\Actrl_interface=\S*/run/wpa_supplicant\nnetwork=')
            self.assertNotIn('/var/run', used)
            self.assertIn(f'psk={PSKHEX}', used)
            self.assertNotIn('password1', used)
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            events = self.events()
            self.assertIn('resolvectl dns wlan0 10.20.30.1 10.20.30.2', events)
            self.assertIn('pkill -f wpa_supplicant -B -i wlan0', events)
            self.assertFalse([e for e in events if e.startswith(('uci', 'wifi', 'dnsmasq', 'wpa_cli -i wlan0 terminate'))])
            # and no sharing there: Fusion ships OpenWrt only
            self.assertFalse(self.shares(events))
            # the hotspot service back as before
            self.assertEqual(events[-1], 'systemctl start mu300-hotspot')

    # ------------------------------------------------------------------------------------- sharing with the LAN
    def test_the_steps_of_a_join_and_of_leaving(self):
        # the rules before the supplicant (and wlan0's IPv6 settings, so the link's first RA counts), the lease's
        # networks before its address, the daemon once joined; leaving: the daemon first, wlan0's IPv6 settings and the
        # LAN's IPv6 back, and the rules only once the radio has left
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            events = self.events()
            self.assertBefore(events, REGISTER, 'share station-on wifi-client wlan0', 'wpa_supplicant -B -i wlan0',
                              REGISTER + ' 10.20.30.0/24 10.20.30.1/32', 'ip -4 addr add 10.20.30.61/24',
                              'wpa_cli -i wlan0 -a', 'share start wifi-client wlan0')
            self.assertEqual(self.shares(events)[:1], ['share stop wifi-client'], 'a join first stops what was there')
            self.assertEqual((self.tmp / 'shared').read_text(), '10.20.30.0/24 10.20.30.1/32\n')
            self.assertEqual(self.root.joinpath('run/mu300-wifi-client.dhcp.nets').read_text(),
                             '10.20.30.0/24\n10.20.30.1/32\n', 'the networks fw4 has, for the daemon')
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertBefore(self.events()[done:], 'share stop wifi-client', 'wpa_cli -i wlan0 terminate',
                              'ip -4 addr flush dev wlan0', 'share station-off wifi-client wlan0', 'share resume',
                              'share withdraw wifi-client wlan0', 'wifi up')
            self.assertFalse((self.tmp / 'shared').exists())

    def test_nothing_started_under_the_lock_keeps_it(self):
        # fw4 runs the includes of extensions (OpenClash's leaves "check_core_status &" behind), and init scripts and
        # "wifi up" can leave jobs too: none of them may inherit the lock's descriptor, or wifi-client's next command,
        # its lease handler and its link events wait for them
        if not shutil.which('flock'):
            self.skipTest('no flock')
        free = lambda: subprocess.run(['flock', '-n', str(self.lock), 'true']).returncode == 0
        lease = dict(interface='wlan0', ip='192.0.2.70', mask='24', router='192.0.2.1', dns='192.0.2.1')
        for shell in self.each_shell():
            for firewall in (True, False):
                self.fresh(firewall=firewall)
                (self.tmp / 'dnsmasq-up').touch()
                (self.tmp / 'leave-job').touch()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                self.assertTrue(free(), 'held after connect')
                self.assertEqual(self.lease(shell, 'bound', **lease).returncode, 0)
                self.assertTrue(free(), 'held after a lease change')
                self.assertEqual((self.tmp / 'addr').read_text(), '192.0.2.70/24\n')
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                self.assertTrue(free(), 'held after disconnect')
                self.assertIn('wifi up', self.events())

    def test_only_a_join_starts_the_firewall(self):
        # the user stopped the firewall while joined: a changed lease does not start it again - no address without the
        # rules - while a join does (the boot join, before the firewall's own start)
        lease = dict(interface='wlan0', ip='192.0.2.70', mask='24', router='192.0.2.1', dns='192.0.2.1')
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            (self.tmp / 'fw4-up').unlink()
            done = len(self.events())
            self.assertEqual(self.lease(shell, 'bound', **lease).returncode, 1)
            events = self.events()[done:]
            self.assertIn('share register wifi-client wlan0 192.0.2.0/24 192.0.2.1/32', events)
            self.assertFalse((self.tmp / 'fw4-up').exists())
            self.assertFalse((self.tmp / 'addr').exists())
            self.assertIn('logger -t wifi-client new address from the network, not used: the firewall (fw4) would not take '
                          'the rules for its network (192.0.2.0/24)', events)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue((self.tmp / 'fw4-up').exists())

    def test_mobile_datas_route_is_not_replaced(self):
        # "route replace" keys on the metric: a wan at the Wi-Fi's 50 would lose its default route to the Wi-Fi's, and
        # have none once the Wi-Fi goes. Refused, with the reason; another metric joins
        for shell in self.each_shell():
            for routes, metric, refused in (('default dev sipa_eth0 proto static scope link metric 50\n', None, True),
                                            ('default dev sipa_eth0 proto static scope link metric 100\n', None, False),
                                            ('default dev sipa_eth0 proto static scope link metric 100\n', '100', True),
                                            ('default via 192.0.2.1 dev eth1 proto static\n', '0', True)):
                self.fresh()
                (self.tmp / 'routes').write_text(routes)
                if metric:
                    self.conf.write_text(f'SSID=Home\nPSK=password1\nENABLE=1\nMETRIC={metric}\n')
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 1 if refused else 0, (routes, metric, r.stderr))
                events = self.events()
                self.assertEqual(bool([e for e in events if e.startswith('ip -4 route replace')]), not refused)
                if refused:
                    dev = routes.split(' dev ')[1].split()[0]
                    self.assertIn(f"its default route would take the place of {dev}'s, which has the same metric "
                                  f"({metric or 50})", r.stderr)
                    self.assertFalse([e for e in events if e.startswith('ip -4 addr add')])
                    self.assertEqual(events[-1], 'wifi up')

    def test_the_boot_join_starts_the_firewall(self):
        # S15, before the firewall's own S19: fw4 is not loaded yet; only a join may start it
        for shell in self.each_shell():
            self.fresh(firewall=False)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertTrue((self.tmp / 'fw4-up').exists())
            self.assertIn(REGISTER + ' 10.20.30.0/24 10.20.30.1/32', self.events())

    def test_without_the_rules_there_is_no_join(self):
        for shell in self.each_shell():
            for flag, firewall in (('fw-disabled', False), ('share-refuse', True)):
                self.fresh(firewall=firewall)
                (self.tmp / flag).touch()
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 1, flag)
                self.assertIn('would not take the rules for wlan0', r.stderr)
                events = self.events()
                self.assertFalse([e for e in events if e.startswith(('wpa_supplicant', 'share station-on'))], flag)
                self.assertEqual(events[-1], 'wifi up', flag)

    def test_a_subnet_fw4_did_not_take_gets_no_address(self):
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'share-nonets').touch()
            r = self.connect(shell, 'Home', 'password1')
            self.assertEqual(r.returncode, 1)
            self.assertIn('but the firewall (fw4) would not take the rules for its network (10.20.30.0/24)', r.stderr)
            events = self.events()
            self.assertFalse([e for e in events if e.startswith('ip -4 addr add')])
            self.assertFalse([e for e in events if e.startswith(('ip -4 route replace', 'ip -4 route add'))])
            self.assertFalse((self.tmp / 'supplicant').exists())
            self.assertFalse((self.tmp / 'shared').exists())
            self.assertFalse(self.root.joinpath('run/mu300-wifi-client.dhcp.fail').exists())
            self.assertNotIn('share start wifi-client wlan0', events)
            self.assertEqual(events[-1], 'wifi up')

    def test_still_on_the_network_nothing_takes_the_radio(self):
        # the supplicant would not go and the radio is still associated: the rules stay, and neither leaving nor
        # another join may hand the radio on - no hotspot, no forgetting, no other network (the original's
        # "stop_client || exit 1")
        for shell in self.each_shell():
            for command in ('disconnect', 'forget', 'connect'):
                self.fresh()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                (self.tmp / 'assoc').touch()
                done = len(self.events())
                args = ('Other', 'password2') if command == 'connect' else ()
                r = self.script(shell, self.wifi, command, *args)
                self.assertEqual(r.returncode, 1, command)
                self.assertIn('still on the network', r.stderr)
                events = self.events()[done:]
                self.assertFalse([e for e in events if e.startswith(('wifi', 'uci -q set wireless', 'share withdraw',
                                                                     'share register', 'wpa_supplicant'))], (command, events))
                self.assertTrue((self.tmp / 'shared').exists())
                self.assertIn('SSID=Home\n', self.conf.read_text())
                self.assertTrue(self.flag.exists(), 'the hotspot still owed')

    def test_a_boot_join_that_leaves_the_radio_on_the_network(self):
        # (wifi-client-core#2) the boot join fails and its supplicant does not go (here: "terminate" answers, the radio
        # stays associated): the join keeps the rules and the owed hotspot and leaves no session, so the boot service
        # runs leftovers - which took the rules away and switched the hotspot on over the station. It keeps them too, as
        # stop_client does; once the radio has left, leftovers undoes them.
        self.stub('wpa_supplicant', LOG + 'cp "$5" "$STUBLOG/used"; : > "$STUBLOG/supplicant"; : > "$STUBLOG/assoc"')
        for shell in self.each_shell():
            self.fresh(firewall=False)
            self.flag.touch()
            (self.tmp / 'ap-disabled').write_text('1\n')
            self.conf.write_text('SSID=Home\nPSK=password1\nENABLE=1\nMETRIC=50\n')
            (self.tmp / 'never').touch()
            r = self.script(shell, self.wifi, 'up')
            self.assertEqual(r.returncode, 1)
            self.assertIn('still on the network', r.stderr)
            self.assertFalse(self.active.exists())
            done = len(self.events())
            r = self.script(shell, self.wifi, 'leftovers')
            self.assertEqual(r.returncode, 0)
            events = self.events()[done:]
            self.assertFalse([e for e in events if e.startswith(('share', 'wifi', 'uci -q set wireless', 'uci -q commit'))],
                             events)
            self.assertTrue((self.tmp / 'shared').exists(), 'the rules stay')
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')
            self.assertTrue(self.flag.exists(), 'the hotspot still owed')
            self.assertIn('wlan0 is still on the network', r.stderr)
            # the radio has left by the next boot
            (self.tmp / 'assoc').unlink()
            self.assertEqual(self.script(shell, self.wifi, 'leftovers').returncode, 0)
            self.assertFalse((self.tmp / 'shared').exists())
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n', 'the hotspot back')
            self.assertFalse(self.flag.exists())

    def test_one_wifi_client_at_a_time(self):
        # the boot's join, the toolkit's commands and the link events take the original's lock (flock FD, no -w)
        if not shutil.which('flock'):
            self.skipTest('no flock')
        for shell in self.each_shell():
            for command in ('disconnect', 'forget', 'connect', 'up'):
                self.fresh()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                holder = subprocess.Popen(['flock', str(self.lock), 'sh', '-c',
                                           f'echo held > "{self.tmp}/held"; /bin/sleep 1.5; echo "holder done" >> "{self.tmp}/events"'])
                try:
                    end = time.monotonic() + 10
                    while not (self.tmp / 'held').exists() and time.monotonic() < end:
                        time.sleep(0.05)
                    done = len(self.events())
                    args = ('Home', 'password1') if command == 'connect' else ()
                    self.assertEqual(self.script(shell, self.wifi, command, *args).returncode, 0, command)
                finally:
                    holder.wait()
                    (self.tmp / 'held').unlink(missing_ok=True)
                self.assertEqual(self.events()[done], 'holder done', command)

    def test_the_lease_decides_the_subnet(self):
        cases = (('10.20.30.61', '24', '10.20.30.1', ['10.20.30.0/24', '10.20.30.1/32']),
                 ('198.51.100.77', '23', '198.51.101.1 198.51.100.2', ['198.51.100.0/23', '198.51.101.1/32',
                                                                       '198.51.100.2/32']),
                 ('203.0.113.9', '32', '203.0.113.1', ['203.0.113.9/32', '203.0.113.1/32']),
                 ('192.168.7.130', '25', '', ['192.168.7.128/25']),
                 ('255.255.255.254', '31', '', ['255.255.255.254/31']),
                 ('8.8.4.4', '0', '', ['0.0.0.0/0']))
        first = self.root / 'run/mu300-wifi-client.dhcp.first'
        for shell in self.each_shell():
            for ip, mask, router, nets in cases:
                self.fresh()
                first.touch()   # the lease a join waits for
                r = self.script(shell, self.wifi, 'bound', interface='wlan0', ip=ip, mask=mask, router=router)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.shares()[-1], REGISTER + ' ' + ' '.join(nets), ip)
                self.assertIn(f'ip -4 addr add {ip}/{mask} dev wlan0', self.events())
            # what is not an address is not shared, nor applied
            for ip, mask, router in (('10.20.30', '24', ''), ('10.20.30.300', '24', ''), ('10.20.30.61', '33', ''),
                                     ('10.20.30.61', '24', '10.20.30.1 x'), ('10.20.30.61', '2 4', '')):
                self.fresh()
                first.touch()
                r = self.script(shell, self.wifi, 'bound', interface='wlan0', ip=ip, mask=mask, router=router)
                self.assertEqual(self.shares(), [], (ip, mask, router))
                self.assertFalse([e for e in self.events() if e.startswith('ip -4 addr add')], (ip, mask, router))
                self.assertTrue(self.root.joinpath('run/mu300-wifi-client.dhcp.fail').exists())

    def test_the_lease_is_renewed_and_followed(self):
        # udhcpc stays after the first lease, to renew it (-q kept an address past its lease); a renewal with the same
        # address changes nothing, another address is applied as a join's (the old one off first, the new subnet in
        # the rules before its address), a lost lease takes the address, its routes and its DNS - the rules stay
        lease = dict(interface='wlan0', ip='10.20.30.61', mask='24', router='10.20.30.1', dns='10.20.30.1')
        new = dict(lease, ip='192.0.2.70', router='192.0.2.1', dns='192.0.2.1')
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            dhcp = [e for e in self.events() if e.startswith('udhcpc')]
            self.assertEqual(dhcp, [f'udhcpc -i wlan0 -n -t 8 -s {self.wifi} -p {self.root}/run/mu300-wifi-client.dhcp.pid'])
            done = len(self.events())
            self.assertEqual(self.lease(shell, 'renew', **lease).returncode, 0)
            self.assertEqual(self.events()[done:], [])
            self.assertEqual(self.lease(shell, 'bound', **new).returncode, 0)
            events = self.events()[done:]
            self.assertBefore(events, 'ip -4 addr flush dev wlan0', 'share register wifi-client wlan0 192.0.2.0/24 192.0.2.1/32',
                              'ip -4 addr add 192.0.2.70/24')
            self.assertEqual((self.tmp / 'addr').read_text(), '192.0.2.70/24\n')
            self.assertEqual(self.dns.read_text(), 'server=192.0.2.1\n')
            self.assertIn('logger -t wifi-client new address from the network: 192.0.2.70/24', self.events())
            # a lease it cannot use: no address, and why in the log
            (self.tmp / 'lan-ipaddr').write_text('10.20.30.1\n')
            self.assertEqual(self.lease(shell, 'bound', **lease).returncode, 1)
            self.assertFalse((self.tmp / 'addr').exists())
            self.assertIn('logger -t wifi-client new address from the network, not used: it uses 10.20.30.0/24, which '
                          "overlaps this device's own LAN (10.20.30.1/24): give the LAN another subnet (network.lan), or "
                          'join another network', self.events())
            (self.tmp / 'lan-ipaddr').unlink()
            self.assertEqual(self.lease(shell, 'bound', **new).returncode, 0)
            done = len(self.events())
            self.assertEqual(self.lease(shell, 'deconfig', interface='wlan0').returncode, 0)
            self.assertFalse((self.tmp / 'addr').exists())
            self.assertFalse(self.dns.exists())
            self.assertTrue((self.tmp / 'shared').exists())
            self.assertFalse(self.shares(self.events()[done:]), 'the rules stay')
            # an old udhcpc (its pid not in the pid file), or the client not up: nothing
            self.lease_pid.write_text('1\n')
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'bound', **new).returncode, 0)
            self.assertEqual(self.events()[done:], [], 'an old udhcpc\'s lease')
            self.active.unlink()
            done = len(self.events())
            self.assertEqual(self.lease(shell, 'bound', **new).returncode, 0)
            self.assertEqual(self.events()[done:], [])

    def test_a_lease_waits_for_the_lock(self):
        # the IPv6 daemon, a link event or a join holds the lock while udhcpc's answer comes: the lease is applied once
        # the lock is free, not dropped until udhcpc's next renewal (hours away)
        if not shutil.which('flock'):
            self.skipTest('no flock')
        new = dict(interface='wlan0', ip='192.0.2.70', mask='24', router='192.0.2.1', dns='192.0.2.1')
        for shell in self.each_shell():
            for action in ('bound', 'deconfig'):
                self.fresh()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                holder = subprocess.Popen(['flock', str(self.lock), 'sh', '-c',
                                           f'echo held > "{self.tmp}/held"; /bin/sleep 1; echo "holder done" >> "{self.tmp}/events"'])
                try:
                    end = time.monotonic() + 10
                    while not (self.tmp / 'held').exists() and time.monotonic() < end:
                        time.sleep(0.05)
                    done = len(self.events())
                    args = new if action == 'bound' else {'interface': 'wlan0'}
                    self.assertEqual(self.lease(shell, action, **args).returncode, 0)
                finally:
                    holder.wait()
                    (self.tmp / 'held').unlink(missing_ok=True)
                events = self.events()[done:]
                self.assertEqual(events[:1], ['holder done'], action)
                if action == 'bound':
                    self.assertEqual((self.tmp / 'addr').read_text(), '192.0.2.70/24\n', 'applied after the lock')
                else:
                    self.assertFalse((self.tmp / 'addr').exists(), 'the lost lease taken off after the lock')

    def test_leaving_leaves_another_process_of_a_stale_pid_alone(self):
        # (wifi-client-core#1) only the process a pid file names while it is still the udhcpc, or the wpa_cli, of that pid
        # file: a pid a crash left behind may be another process's by now
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            with subprocess.Popen(['sleep', '30']) as other:
                self.lease_pid.write_text(f'{other.pid}\n')
                (self.root / 'run/mu300-wifi-client.events.pid').write_text(f'{other.pid}\n')
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                self.assertIsNone(other.poll(), 'another process killed')
                other.kill()

    @requires('/proc/self', why="wifi-client knows its udhcpc by /proc/PID/cmdline, as on the device")
    def test_leaving_ends_its_own_udhcpc_at_once(self):
        # (wifi-client-core#1) udhcpc goes with SIGKILL (busybox's acts on SIGTERM only after its script, see the next
        # test)
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            with subprocess.Popen(['sh', '-c', 'while :; do /bin/sleep 1; done', 'udhcpc', '-i', 'wlan0', '-n', '-p',
                                   str(self.lease_pid)]) as dhcp:
                self.lease_pid.write_text(f'{dhcp.pid}\n')
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                try:
                    self.assertEqual(dhcp.wait(10), -signal.SIGKILL)
                finally:
                    dhcp.kill()
            self.assertFalse(self.lease_pid.exists())

    @requires('root', 'linux', 'unshare', 'ip', 'busybox', 'flock', why='a real busybox udhcpc, on a dummy wlan0 of its netns')
    def test_a_lease_handler_left_waiting_does_not_outlive_the_next_join(self):
        # (wifi-client-core#1) The link comes back and udhcpc's answer waits for the lock (the daemon has it); "up" (or
        # connect) gets the lock first. busybox's udhcpc acts on SIGTERM only once its script has returned, and deletes
        # its pid file then: told to go by that join, the old udhcpc lived through it, and its end deleted the pid file of
        # the new one - that session's leases were ignored, its link events reached no udhcpc, disconnect left it running.
        # The old udhcpc is the real one here (its first call, deconfig, goes to lease_changed); the new session's is a
        # stand-in that leaves a process naming the pid file, as udhcpc's renewal does.
        if 'udhcpc' not in subprocess.run(['busybox', '--list'], capture_output=True, text=True).stdout.split():
            self.skipTest('busybox has no udhcpc')
        ip, flock = shutil.which('ip'), shutil.which('flock')
        # the lease handler's flock waits until "up" holds the lock (its "share stop"), as the race has it
        self.stub('flock', f'case " $(tr \'\\000\' \' \' < /proc/$PPID/cmdline) " in *" deconfig "*)\n'
                           '  : > "$STUBLOG/handler-waits"; n=0\n'
                           '  while [ ! -e "$STUBLOG/cue" ] && [ "$n" -lt 300 ]; do /bin/sleep 0.1; n=$((n + 1)); done ;;\nesac\n'
                           f'exec "{flock}" "$@"')
        share = self.root / 'usr/libexec/mu300-uplink-share'
        share.write_text('#!/bin/sh\n[ "$1" != stop ] || : > "$STUBLOG/cue"\n' + SHARE)
        udhcpc = (self.stubs / 'udhcpc').read_text()
        renew = (LOG + 'p=; prev=; for a; do [ "$prev" != -p ] || p=$a; prev=$a; done\n'
                 f'env interface=wlan0 ip=10.20.30.61 mask=24 router=10.20.30.1 dns=10.20.30.1 "{self.wifi}" bound || exit 1\n'
                 'sh -c "while :; do /bin/sleep 1; done" udhcpc -i wlan0 -p "$p" &\n'
                 'echo $! > "$p"; echo $! > "$STUBLOG/renewer"')
        for shell in self.each_shell():
            (self.stubs / 'udhcpc').write_text(udhcpc)
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.stub('udhcpc', renew)
            for name in ('cue', 'handler-waits', 'renewer'):
                (self.tmp / name).unlink(missing_ok=True)
            old = subprocess.Popen(['unshare', '-n', 'sh', '-c', f'"{ip}" link add wlan0 type dummy && "{ip}" link set wlan0 up'
                                    ' && exec busybox udhcpc -i wlan0 -n -t 8 -s "$0" -p "$1"', str(self.wifi),
                                    str(self.lease_pid)], env=self.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            renewer = None
            try:
                end = time.monotonic() + 20
                while not (self.tmp / 'handler-waits').exists() and time.monotonic() < end:
                    time.sleep(0.05)
                self.assertTrue((self.tmp / 'handler-waits').exists(), 'the old udhcpc\'s deconfig never reached the lock')
                self.assertEqual(self.lease_pid.read_text().strip(), str(old.pid))
                r = self.script(shell, self.wifi, 'up')
                self.assertEqual(r.returncode, 0, r.stderr)
                renewer = int((self.tmp / 'renewer').read_text())
                old.wait(20)   # its handler, once "up" has let the lock go, finds another session's pid file
                self.assertTrue(self.lease_pid.exists(), 'the new udhcpc\'s pid file was deleted')
                self.assertEqual(self.lease_pid.read_text().strip(), str(renewer))
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                end = time.monotonic() + 10
                while alive(renewer) and time.monotonic() < end:
                    time.sleep(0.05)
                self.assertFalse(alive(renewer), 'disconnect left the udhcpc running')
            finally:
                if old.poll() is None:
                    old.kill()
                    old.wait()
                if renewer:
                    try:
                        os.kill(renewer, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    @requires('/proc/self')
    def test_the_link_events(self):
        # wpa_cli -a, started once joined: a lost link takes the address (so mobile data carries the traffic), has
        # udhcpc give the lease up (USR2) and the daemon drop wlan0's IPv6; the link back has udhcpc ask again (USR1) and
        # the daemon solicit an RA, with a new time for IPv6. Both are told once the lock is free. Only this session's
        # wpa_cli (its pid, the handler's parent) counts.
        events_pid = self.root / 'run/mu300-wifi-client.events.pid'
        for shell in self.each_shell():
            self.fresh()
            (self.tmp / 'dnsmasq-up').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertBefore(self.events(), 'ip -4 addr add 10.20.30.61/24', 'wpa_cli -i wlan0 scan_interval 20',
                              f'wpa_cli -i wlan0 -a {self.wifi} -B -P {events_pid}')
            for event, sig, told in (('DISCONNECTED', signal.SIGUSR2, 'lost'), ('CONNECTED', signal.SIGUSR1, 'link')):
                (self.tmp / 'addr').write_text('10.20.30.61/24\n')
                self.dns.write_text('server=10.20.30.1\n')
                (self.tmp / 'locks').unlink(missing_ok=True)
                with subprocess.Popen(['sleep', '30']) as dhcp:
                    self.lease_pid.write_text(f'{dhcp.pid}\n')
                    # a stale handler (another wpa_cli), then this session's
                    events_pid.write_text('1\n')
                    done = len(self.events())
                    self.assertEqual(self.script(shell, self.wifi, 'wlan0', event).returncode, 0)
                    self.assertIsNone(dhcp.poll())
                    self.assertTrue((self.tmp / 'addr').exists())
                    self.assertFalse(self.shares(self.events()[done:]))
                    events_pid.write_text(f'{os.getpid()}\n')
                    self.assertEqual(self.script(shell, self.wifi, 'wlan0', event).returncode, 0)
                    self.assertEqual(dhcp.wait(10), -sig)
                self.assertEqual((self.tmp / 'addr').exists(), event == 'CONNECTED', event)
                self.assertEqual(self.dns.exists(), event == 'CONNECTED', event)
                self.assertEqual(self.shares()[-1], f'share signal wifi-client {told}', event)
                if shutil.which('flock'):
                    self.assertIn(f'lock free: signal {told}', (self.tmp / 'locks').read_text(),
                                  'the daemon told while the lock was held')
                self.assertTrue((self.tmp / 'shared').exists(), 'the rules stay')
            # (no pid of a process that has gone, for the disconnect to signal)
            self.lease_pid.unlink()
            # disconnect stops the watcher, at once (on SIGTERM wpa_cli may take 10 s, see the next test)
            with subprocess.Popen(['sh', '-c', 'while :; do /bin/sleep 1; done', 'wpa_cli', '-i', 'wlan0', '-P',
                                   str(events_pid)]) as watcher:
                events_pid.write_text(f'{watcher.pid}\n')
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                try:
                    self.assertEqual(watcher.wait(10), -signal.SIGKILL)
                finally:
                    watcher.kill()
            self.assertFalse(events_pid.exists())

    @requires('/proc/self')
    def test_an_old_watcher_does_not_take_the_next_joins_pid_file(self):
        # wpa_cli told to go by SIGTERM waits up to 10 s for a busy supplicant to answer its leave and deletes its pid
        # file then (measured with the image's own wpa_cli, 2026-12-31): the file was the next join's by that time, and
        # event() ignores every link event without it. The stand-in ends like that, once another pid is in the file.
        events_pid = self.root / 'run/mu300-wifi-client.events.pid'
        watcher = self.tmp / 'watcher'
        watcher.write_text('trap \'while [ "$(cat "$2" 2>/dev/null || echo $$)" = $$ ]; do /bin/sleep 0.05; done; rm -f "$2"; exit\' TERM\n'
                           'while :; do /bin/sleep 0.1; done\n')
        self.stub('wpa_cli', (self.stubs / 'wpa_cli').read_text() + f"""
[ "$3" != -a ] || {{ sh "{watcher}" -P "$7" </dev/null >/dev/null 2>&1 & echo $! > "$7"; }}""")
        for shell in self.each_shell():
            self.fresh()
            watchers = []
            try:
                for _ in range(2):
                    self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                    watchers.append(int(events_pid.read_text()))
                self.assertNotEqual(*watchers)
                end = time.monotonic() + 10
                while alive(watchers[0]) and time.monotonic() < end:
                    time.sleep(0.05)
                self.assertFalse(alive(watchers[0]), 'the old watcher is still there')
                self.assertTrue(events_pid.exists(), "the new watcher's pid file was deleted")
                self.assertEqual(int(events_pid.read_text()), watchers[1])
                self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
                end = time.monotonic() + 10
                while alive(watchers[1]) and time.monotonic() < end:
                    time.sleep(0.05)
                self.assertFalse(alive(watchers[1]), 'disconnect left the watcher running')
            finally:
                for pid in watchers:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def test_a_network_on_the_lans_addresses_is_not_joined(self):
        # the lease is 10.20.30.61/24
        cases = ((('10.20.30.1', '255.255.255.0', None), '10.20.30.1/24'),
                 (('10.20.0.1/16', None, None), '10.20.0.1/16'),             # (OpenWrt's list form, with the length)
                 (('10.20.30.200', '255.255.255.128', None), '10.20.30.200/25'),
                 (('192.168.77.1', '255.255.255.0', '10.20.30.1/24'), '10.20.30.1/24'),  # br-lan, not applied yet
                 (('192.168.77.1', '255.255.255.0', '192.168.77.1/24'), None),
                 (('10.20.31.1', '255.255.255.0', None), None),
                 ((None, None, None), None))
        for shell in self.each_shell():
            for (ipaddr, netmask, live), lan in cases:
                self.fresh()
                for name, value in (('lan-ipaddr', ipaddr), ('lan-netmask', netmask)):
                    if value:
                        (self.tmp / name).write_text(value + '\n')
                if live:
                    (self.tmp / 'br-lan').write_text(f'5: br-lan    inet {live} brd 10.20.30.255 scope global br-lan\n')
                r = self.connect(shell, 'Home', 'password1')
                if lan is None:
                    self.assertEqual(r.returncode, 0, (ipaddr, netmask, live, r.stderr))
                    continue
                self.assertEqual(r.returncode, 1, (ipaddr, netmask, live))
                self.assertIn(f"joined Home but it uses 10.20.30.0/24, which overlaps this device's own LAN ({lan})",
                              r.stderr)
                self.assertFalse([e for e in self.events() if e.startswith('ip -4 addr add')])
                self.assertEqual([e for e in self.shares() if e.startswith('share register')], [REGISTER],
                                 'only the rules before the join')
                self.assertFalse((self.tmp / 'shared').exists())
                self.assertEqual(self.events()[-1], 'wifi up')

    def test_status_has_the_modules_lines(self):
        # sharing and IPv6 from fw4's live ruleset and the kernel: mu300.uplink-share's status
        for shell in self.each_shell():
            self.fresh()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            out = self.script(shell, self.wifi, 'status').stdout
            self.assertIn("sharing     (the module's line for wlan0)\nipv6        (the module's IPv6 line)\n", out)

    def test_what_a_boot_without_a_join_finds_is_undone(self):
        # a crash or a reboot while joined, or a restored backup: wlan0's entry in the wan zone and the hotspot switched
        # off stay for good when no join follows (ENABLE=0, no saved network, a join that fails before it takes the
        # radio) - the boot service's leftovers; while a client is up it does nothing. It needs no radio.
        for shell in self.each_shell():
            self.fresh(firewall=False)
            self.flag.touch()
            (self.tmp / 'ap-disabled').write_text('1\n')
            shutil.rmtree(self.root / 'sys/class/net/wlan0')
            try:
                self.assertEqual(self.script(shell, self.wifi, 'leftovers').returncode, 0)
                self.assertEqual(self.shares(), ['share withdraw wifi-client wlan0'])
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n', 'the hotspot back')
                self.assertFalse(self.flag.exists())
                self.fresh()
                self.active.write_text('1\n')
                self.flag.touch()
                self.assertEqual(self.script(shell, self.wifi, 'leftovers').returncode, 0)
                self.assertEqual(self.events(), [], 'a client is up: nothing')
                # a pause of the LAN's IPv6 a reboot left: undone (also without the radio)
                self.assertEqual(self.script(shell, self.wifi, 'lan6-restore').returncode, 0)
                self.assertEqual(self.shares(), ['share resume'])
            finally:
                (self.root / 'sys/class/net/wlan0').mkdir(exist_ok=True)
                self.active.unlink(missing_ok=True)

    # ------------------------------------------------------------------------------------------------- scan mode
    # (client#3) Only Ubuntu's hotspot unit read the scan-mode file: on OpenWrt netifd brought the hotspot up at the next
    # boot all the same, so the toolkit's "Reboot with the hotspot off" came back to the hotspot, and "scan-mode off"
    # switched it on whatever had switched it off, over a joined station too, without the lock. Now the boot service keeps
    # it off as a join does (the setting off before netifd, and owed), and leaving scan mode gives back only that.

    def changes(self, done=0):
        """What was done to the hotspot since event DONE: its setting written and committed, the Wi-Fi reloaded."""
        return [e for e in self.events()[done:] if e.startswith(('uci -q set wireless', 'uci -q commit', 'wifi'))]

    def boot(self, shell):
        """The boot service's part when nothing was joined: leftovers (the radio not there yet; /run and rpcd's state in
        /var/run empty again)."""
        for path in (self.root / 'run').iterdir():
            path.unlink()
        shutil.rmtree(self.root / 'var', ignore_errors=True)
        for name in ('supplicant', 'addr', 'assoc'):
            (self.tmp / name).unlink(missing_ok=True)
        shutil.rmtree(self.root / 'sys/class/net/wlan0')
        try:
            return self.script(shell, self.wifi, 'leftovers')
        finally:
            (self.root / 'sys/class/net/wlan0').mkdir()

    def test_owns_radio_tells_the_boot_reconcile_to_leave_the_station(self):
        # (U30 Air, fusion-1.3.4) mu300-hw's "wifi down" deleted the station wlan0 of a scan-mode boot: it asks this first
        for shell in self.each_shell():
            self.fresh(firewall=False)
            owns = lambda: self.script(shell, self.wifi, 'owns-radio').returncode
            self.assertEqual(owns(), 1, 'the hotspot\'s radio')
            self.script(shell, self.wifi, 'scan-mode', 'on')
            self.assertEqual(owns(), 0, 'scan mode armed')
            self.scan.write_text('')
            self.assertEqual(owns(), 1, 'the empty file of a release up to 1.3.3 is not scan mode')
            self.scan.unlink()
            self.active.write_text('1\n')
            self.assertEqual(owns(), 0, 'a joined network')
            self.active.unlink()
            self.assertEqual(owns(), 1)
            # (U30 Air, 2026-12-31) the hotspot switched off by the user, and the same boot deleted wlan0: "wifi-client
            # connect" then found no interface and did not even save the network
            (self.tmp / 'ap-disabled').write_text('1\n')
            self.assertEqual(owns(), 0, 'the hotspot is off, nothing else is configured')
            (self.tmp / 'second-ap').touch()
            self.assertEqual(owns(), 1, "another access point of the user's waits for the reconcile")
            (self.tmp / 'radio-disabled').write_text('1\n')
            self.assertEqual(owns(), 0, 'the radio is off')
            self.assertFalse(self.changes(), 'a question only')

    def test_a_network_is_saved_when_the_hotspots_going_took_the_interface(self):
        # the hotspot switched off while the system runs: netifd deletes wlan0, and only the next start makes it again
        (self.root / 'sys/class/ieee80211/phy0').mkdir(parents=True)
        for shell in self.each_shell():
            self.fresh()
            shutil.rmtree(self.root / 'sys/class/net/wlan0')
            try:
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn('SSID=Home\nPSK=password1\nENABLE=1\n', self.conf.read_text())
                self.assertIn('after a reboot', r.stderr)
                self.assertNotIn('access point right now', r.stderr)
                self.assertFalse([e for e in self.events() if e.startswith(('wpa_supplicant', 'share register', 'uci -q set'))])
                r = self.script(shell, self.wifi, 'scan')
                self.assertNotEqual(r.returncode, 0)
                self.assertNotIn('saved', r.stderr)
                self.assertEqual(self.script(shell, self.wifi, 'forget').returncode, 0)
                self.assertFalse(self.conf.exists())
                # no radio at all: as before
                (self.root / 'sys/class/ieee80211/phy0').rmdir()
                r = self.connect(shell, 'Home', 'password1')
                self.assertEqual(r.returncode, 1)
                self.assertIn('does not exist', r.stderr)
                self.assertFalse(self.conf.exists())
            finally:
                (self.root / 'sys/class/net/wlan0').mkdir(exist_ok=True)
                (self.root / 'sys/class/ieee80211/phy0').mkdir(exist_ok=True)

    def test_a_station_is_opened_anew_after_a_chip_reset(self):
        # wcn-reopen's question and, for a station, its work: the interface down and up (which powers the chip on), and
        # a joined network joined again. The hotspot's radio is not touched here.
        link = '9: wlan0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc mq state UP mode DEFAULT\n'
        anew = ['ip link set wlan0 down', 'ip link set wlan0 up']
        for shell in self.each_shell():
            reopen = lambda: self.script(shell, self.wifi, 'reopen')
            self.fresh()
            (self.tmp / 'link').write_text(link)
            self.assertEqual(reopen().returncode, 1, "the hotspot's")
            # a running access point is wcn-reopen's also with scan mode armed for the next boot, or with the session
            # file of a network the user left by switching the hotspot on
            (self.tmp / 'iftype').write_text('AP\n')
            self.conf.write_text('SSID=Home\nPSK=password1\nENABLE=1\n')
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            self.active.write_text('1\n')
            self.assertEqual(reopen().returncode, 1)
            self.assertFalse([e for e in self.events() if e.startswith(('ip link set', 'wpa_supplicant'))])
            self.assertFalse(self.changes())
            for path in (self.tmp / 'iftype', self.active, self.scan, self.conf):
                path.unlink()
            # scan mode, or the hotspot switched off: no network to join
            (self.tmp / 'ap-disabled').write_text('1\n')
            self.assertEqual(reopen().returncode, 0)
            self.assertEqual([e for e in self.events() if e.startswith(('ip link set', 'wpa_supplicant'))], anew)
            self.assertFalse(self.flag.exists(), 'a hotspot that was off is not owed')
            # an interface that is not open has no power to get back
            (self.tmp / 'link').write_text('9: wlan0: <BROADCAST,MULTICAST> mtu 1500 qdisc noop state DOWN\n')
            done = len(self.events())
            self.assertEqual(reopen().returncode, 0)
            self.assertFalse([e for e in self.events()[done:] if e.startswith('ip link set')])
            # joined: the old session goes and the saved network is joined again
            self.fresh()
            (self.tmp / 'link').write_text(link)
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            done = len(self.events())
            self.assertEqual(reopen().returncode, 0)
            self.assertBefore(self.events()[done:], *anew, 'share stop wifi-client', 'wpa_cli -i wlan0 terminate',
                              'wpa_supplicant -B -i wlan0', 'udhcpc -i wlan0')
            self.assertTrue(self.active.exists())
            self.assertTrue(self.flag.exists(), 'the hotspot is still owed')
            # one that cannot be joined any more gives the hotspot back, as at boot
            (self.tmp / 'never').touch()
            self.assertEqual(reopen().returncode, 0)
            self.assertFalse(self.active.exists())
            self.assertFalse(self.flag.exists())
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n')
            self.assertIn('SSID=Home', self.conf.read_text())

    def test_scan_mode_keeps_the_hotspot_off_at_boot(self):
        for shell in self.each_shell():
            self.fresh(firewall=False)
            r = self.script(shell, self.wifi, 'scan-mode', 'on')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('armed: from the next boot the hotspot stays off',
                          self.script(shell, self.wifi, 'status').stdout)
            self.assertFalse(self.changes(), 'nothing until the boot')
            self.assertIn('a join, disconnect or forget ends it', r.stdout)
            self.assertIn('off, a join, disconnect or forget end it\n', self.script(shell, self.wifi, 'help').stdout)
            for n in (1, 2):   # every boot while it is armed
                self.assertEqual(self.boot(shell).returncode, 0)
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n', n)
                self.assertTrue(self.flag.exists(), 'owed, as a join leaves it')
                self.assertFalse([e for e in self.events() if e.startswith('wifi')], 'nothing starts it')
            self.assertEqual(self.events().count('uci -q commit wireless'), 1)
            out = self.script(shell, self.wifi, 'status').stdout
            self.assertIn('mode        off', out)
            self.assertIn('scan mode   on: the hotspot stays off, after a reboot too, until scan mode ends\n'
                          '            (scan-mode off, disconnect, forget or a join end it)\n', out)
            self.assertTrue(self.script(shell, self.wifi, 'scan-mode').stdout.startswith('scan mode: on: '))
            done = len(self.events())
            r = self.script(shell, self.wifi, 'scan-mode', 'off')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('the hotspot is on', r.stdout)
            self.assertEqual(self.changes(done), ['uci -q set wireless.@wifi-iface[0].disabled=0', 'uci -q commit wireless',
                                                  'wifi up'])
            self.assertFalse(self.scan.exists())
            self.assertFalse(self.flag.exists())
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode').stdout, 'scan mode: off\n')
            # and the next boot is an ordinary one
            self.assertEqual(self.boot(shell).returncode, 0)
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n')

    def test_scan_mode_leaves_a_hotspot_switched_off_off(self):
        # the user's own switch-off: nothing to keep off at boot, and nothing to give back when scan mode ends
        for shell in self.each_shell():
            for end in ('scan-mode off', 'disconnect', 'forget'):
                self.fresh(firewall=False)
                (self.tmp / 'ap-disabled').write_text('1\n')
                self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
                self.assertEqual(self.boot(shell).returncode, 0)
                self.assertIn('scan mode   on: the hotspot was switched off before, and stays off when scan mode ends',
                              self.script(shell, self.wifi, 'status').stdout)
                r = self.script(shell, self.wifi, *end.split())
                self.assertEqual(r.returncode, 0, r.stderr)
                if end == 'scan-mode off':
                    self.assertIn('the hotspot was switched off before, and stays off', r.stdout)
                self.assertFalse(self.changes(), end)
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')
                self.assertFalse(self.flag.exists())
                self.assertFalse(self.scan.exists())

    def test_scan_mode_off_does_not_take_the_radio_from_a_network(self):
        # joined (or a supplicant that would not go): "scan-mode off" switched the hotspot on over the station; it is
        # refused now, and scan mode, the setting and the owed hotspot stay as they are
        for shell in self.each_shell():
            for joined in ('active', 'associated'):
                self.fresh()
                self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
                self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
                if joined == 'associated':
                    self.active.unlink()
                    (self.tmp / 'assoc').touch()
                done = len(self.events())
                r = self.script(shell, self.wifi, 'scan-mode', 'off')
                self.assertEqual(r.returncode, 1, joined)
                self.assertIn('wifi-client disconnect', r.stderr)
                self.assertFalse([e for e in self.events()[done:] if e.startswith(('wifi', 'uci', 'share'))], joined)
                self.assertTrue(self.scan.exists())
                self.assertTrue(self.flag.exists())
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')

    def test_scan_mode_ends_without_the_radio(self):
        # a radio that is gone, or not there yet, is on no network: scan mode still ends, and the owed hotspot is given back
        # (otherwise each boot would keep the hotspot off again)
        for shell in self.each_shell():
            self.fresh(firewall=False)
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            self.assertEqual(self.boot(shell).returncode, 0)
            shutil.rmtree(self.root / 'sys/class/net/wlan0')
            try:
                self.assertTrue(self.script(shell, self.wifi, 'scan-mode').stdout.startswith('scan mode: on: '))
                r = self.script(shell, self.wifi, 'scan-mode', 'off')
                self.assertEqual(r.returncode, 0, r.stderr)
            finally:
                (self.root / 'sys/class/net/wlan0').mkdir()
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n')
            self.assertFalse(self.flag.exists())
            self.assertFalse(self.scan.exists())

    def test_scan_mode_off_waits_for_the_lock(self):
        if not shutil.which('flock'):
            self.skipTest('no flock')
        for shell in self.each_shell():
            self.fresh(firewall=False)
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            self.assertEqual(self.boot(shell).returncode, 0)
            holder = subprocess.Popen(['flock', str(self.lock), 'sh', '-c',
                                       f'echo held > "{self.tmp}/held"; /bin/sleep 1.5; echo "holder done" >> "{self.tmp}/events"'])
            try:
                end = time.monotonic() + 10
                while not (self.tmp / 'held').exists() and time.monotonic() < end:
                    time.sleep(0.05)
                done = len(self.events())
                self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'off').returncode, 0)
            finally:
                holder.wait()
                (self.tmp / 'held').unlink(missing_ok=True)
            self.assertEqual(self.events()[done], 'holder done')
            self.assertEqual(self.changes(done), ['uci -q set wireless.@wifi-iface[0].disabled=0', 'uci -q commit wireless',
                                                  'wifi up'])

    def test_a_join_in_scan_mode(self):
        # a join that fails leaves the radio a station, to try again (the hotspot owed, as Ubuntu's unit keeps it off
        # then); one that works ends scan mode, and leaving gives the hotspot back
        for shell in self.each_shell():
            self.fresh(firewall=False)
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            self.assertEqual(self.boot(shell).returncode, 0)
            (self.tmp / 'never').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 1)
            self.assertFalse([e for e in self.events() if e.startswith('wifi')])
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')
            self.assertTrue(self.flag.exists())
            self.assertTrue(self.scan.exists())
            (self.tmp / 'never').unlink()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 0)
            self.assertFalse(self.scan.exists())
            self.assertTrue(self.flag.exists())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertEqual(self.events()[-3:], ['uci -q set wireless.@wifi-iface[0].disabled=0', 'uci -q commit wireless',
                                                  'wifi up'])
            self.assertFalse(self.flag.exists())
            # the boot join of a saved network, in scan mode with the hotspot on, fails: the hotspot stays off for that
            # boot and owed, and leftovers leaves it so
            self.fresh(firewall=False)
            self.conf.write_text('SSID=Home\nPSK=password1\nENABLE=1\nMETRIC=50\n')
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            (self.tmp / 'never').touch()
            self.assertEqual(self.script(shell, self.wifi, 'up').returncode, 1)
            self.assertEqual(self.script(shell, self.wifi, 'leftovers').returncode, 0)
            self.assertFalse([e for e in self.events() if e.startswith('wifi')])
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')
            self.assertTrue(self.flag.exists())

    def test_scan_mode_on_ubuntu_and_its_one_change(self):
        # Its hotspot unit reads the file (whatever it holds: an empty one, as the releases wrote it, is scan mode
        # there), and leaving scan mode starts the unit, as before. One change, as on OpenWrt: while a network has the
        # radio, "scan-mode off" is refused (it used to remove the file and start the unit, which its condition on the
        # client's ACTIVE file kept down); leaving the network ends scan mode.
        for shell in self.each_shell():
            self.fresh(openwrt=False)
            self.scan.write_text('')
            self.assertTrue(self.script(shell, self.wifi, 'scan-mode').stdout.startswith('scan mode: on: '))
            self.assertIn('scan mode   on: ', self.script(shell, self.wifi, 'status').stdout)
            self.fresh(openwrt=False)
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            r = self.script(shell, self.wifi, 'scan-mode', 'off')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, 'scan mode is off, the hotspot is back\n')
            self.assertEqual(self.events(), ['systemctl start mu300-hotspot'])
            self.assertFalse(self.scan.exists())
            self.fresh(openwrt=False)
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            self.active.write_text('1\n')
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'off').returncode, 1)
            self.assertNotIn('systemctl start mu300-hotspot', self.events())
            self.assertTrue(self.scan.exists())

    def test_a_scan_mode_file_an_older_release_left(self):
        # (the sixth review) The releases up to 1.3.3 wrote the file empty, and on OpenWrt it did nothing: nothing
        # read it, and no join could end it there (#594), so it stayed with those who tried "Reboot with the hotspot
        # off", and an update carries /etc/mu300 over. Taken for scan mode, it switched their hotspot off at the first
        # boot after the update and kept it off at every boot. It is not scan mode: the boot service removes it (said
        # in the log), the hotspot stays as it was, on or switched off; and nothing else counts it - a join that fails
        # gives the hotspot back. (The update itself, from 1.3.3's image: ScanModeInTheImage.)
        for shell in self.each_shell():
            for on in (True, False):
                self.fresh(firewall=False)
                if not on:
                    (self.tmp / 'ap-disabled').write_text('1\n')
                self.scan.write_text('')
                self.assertNotIn('scan mode', self.script(shell, self.wifi, 'status').stdout)
                self.assertEqual(self.script(shell, self.wifi, 'scan-mode').stdout, 'scan mode: off\n')
                for n in (1, 2):
                    self.assertEqual(self.boot(shell).returncode, 0)
                    self.assertFalse(self.scan.exists(), n)
                    self.assertFalse(self.flag.exists(), n)
                self.assertFalse(self.changes(), on)
                self.assertEqual((self.tmp / 'ap-disabled').exists(), not on)
                logged = [e for e in self.events() if e.startswith('logger -t wifi-client removed the scan-mode')]
                self.assertEqual(len(logged), 1, self.events())
            self.fresh()
            self.scan.write_text('')
            (self.tmp / 'never').touch()
            self.assertEqual(self.connect(shell, 'Home', 'password1').returncode, 1)
            self.assertEqual(self.changes()[-3:], ['uci -q set wireless.@wifi-iface[0].disabled=0',
                                                   'uci -q commit wireless', 'wifi up'])
            self.assertFalse(self.flag.exists())
            # "scan-mode on" writes one that counts
            self.fresh(firewall=False)
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            self.assertEqual(self.scan.read_text(), 'wifi-client scan-mode on\n')
            self.assertEqual(self.boot(shell).returncode, 0)
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n')
            self.assertTrue(self.flag.exists())

    # ------------------------------------------------------------------------- LuCI's switch (wifi-client settle)
    # (the seventh review) A switch-on and switch-off of the held hotspot in LuCI's wireless page was undone by
    # leaving: only the dashboard's switch (hotspot.uc) settled the record. rpcd's commit and apply send procd's
    # config.change, and mu300-post's trigger runs "wifi-client settle" then (with procd and rpcd: ScanModeInTheImage).
    # Here: what settle does with the record and the saved setting, under the lock, and what such a switch leaves.
    # (the eighth review) What LuCI's page sends (its network_updown): Enable deletes the "disabled" option of the
    # wifi-iface and of its radio, Disable sets both to 1 (no other network on radio0), and it applies unchecked.

    def luci(self, shell, on):
        """LuCI's Enable or Disable of the hotspot (the stub's radio0 has no "disabled"); then mu300-post's trigger."""
        if on:
            (self.tmp / 'ap-disabled').unlink(missing_ok=True)
        else:
            (self.tmp / 'ap-disabled').write_text('1\n')
        return self.script(shell, self.wifi, 'settle')

    def test_a_switch_on_in_luci_settles_the_owed_hotspot(self):
        # the setting deleted (LuCI's Enable), 0 (the dashboard's, uci by hand), 1 (held, or switched off)
        for shell in self.each_shell():
            for disabled, on in ((None, True), ('0', True), ('1', False)):
                self.fresh(firewall=False)
                self.flag.touch()
                if disabled is not None:
                    (self.tmp / 'ap-disabled').write_text(f'{disabled}\n')
                shutil.rmtree(self.root / 'sys/class/net/wlan0')   # the radio is not needed
                try:
                    r = self.script(shell, self.wifi, 'settle')
                finally:
                    (self.root / 'sys/class/net/wlan0').mkdir()
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
                # on: the user's (wifi-client's holds commit it off) - nothing owed any more; off: still held
                self.assertEqual(self.flag.exists(), not on, disabled)
                self.assertFalse(self.changes(), 'the setting is only read')
                logged = [e for e in self.events() if e.startswith('logger -t wifi-client the hotspot was switched on')]
                self.assertEqual(len(logged), 1 if on else 0, disabled)
            # nothing owed: nothing read
            self.fresh()
            self.assertEqual(self.script(shell, self.wifi, 'settle').returncode, 0)
            self.assertEqual(self.events(), [])

    def test_luci_switches_during_scan_mode_are_the_users(self):
        # the review's sequence: scan mode, a reboot, LuCI's switch on and off again, then leaving it
        for shell in self.each_shell():
            for end in ('scan-mode off', 'disconnect', 'forget'):
                self.fresh(firewall=False)
                self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
                self.assertEqual(self.boot(shell).returncode, 0)
                # wifi-client's own hold, seen by a later commit's trigger (reload_config's, an unrelated edit): owed
                self.assertEqual(self.script(shell, self.wifi, 'settle').returncode, 0)
                self.assertTrue(self.flag.exists(), end)
                self.assertEqual(self.luci(shell, True).returncode, 0)
                self.assertFalse(self.flag.exists(), end)
                self.assertEqual(self.luci(shell, False).returncode, 0)
                done = len(self.events())
                r = self.script(shell, self.wifi, *end.split())
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertFalse(self.changes(done), end)
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n', end)
                self.assertEqual(self.boot(shell).returncode, 0)
                self.assertEqual((self.tmp / 'ap-disabled').read_text(), '1\n', end)
            # held and not switched: leaving gives it back
            self.fresh(firewall=False)
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
            self.assertEqual(self.boot(shell).returncode, 0)
            self.assertEqual(self.script(shell, self.wifi, 'settle').returncode, 0)
            done = len(self.events())
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'off').returncode, 0)
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n')
            self.assertEqual(self.changes(done), ['uci -q set wireless.@wifi-iface[0].disabled=0',
                                                  'uci -q commit wireless', 'wifi up'])

    # (the eighth review) A switch-on that an rpcd client applies with rollback (ubus "uci apply" rollback:true; LuCI's
    # wireless page applies its switch unchecked) and never confirms: rpcd rolls it back, and the hotspot was no longer
    # owed (87809f2dd kept it owed). rpcd copies the file to its snapshot before it commits (a new file renamed in); a
    # confirm removes the snapshot and sends no event, a rollback writes the copy back into the same file, removes it
    # and sends the event (measured with the image's rpcd: ScanModeInTheImage).
    HELD = ("\nconfig wifi-device 'radio0'\n\toption type 'mac80211'\n"
            "\nconfig wifi-iface 'ap0'\n\toption device 'radio0'\n\toption mode 'ap'\n\toption ssid 'U30Air-ABCD'\n"
            "\toption disabled '1'\n")
    ON = HELD.replace("\toption disabled '1'\n", '')

    def commit(self, text):
        """A commit of the wireless configuration (libuci's: another file renamed over it); the stub's setting."""
        cfg = self.root / 'etc/config/wireless'
        cfg.parent.mkdir(exist_ok=True)
        new = cfg.with_name('.wireless.uci-new')
        new.write_text(text)
        os.replace(new, cfg)
        self.setting()

    def setting(self):
        if "option disabled '1'" in (self.root / 'etc/config/wireless').read_text():
            (self.tmp / 'ap-disabled').write_text('1\n')
        else:
            (self.tmp / 'ap-disabled').unlink(missing_ok=True)

    def rpcd_apply(self, text):
        """An rpcd client's apply with rollback: rpcd's snapshot of the file, then its commit."""
        snap = self.root / 'var/run/rpcd/snapshot-files/wireless'
        snap.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.root / 'etc/config/wireless', snap)
        self.commit(text)

    def rpcd_end(self, rollback):
        """rpcd's confirm (the snapshot goes), or its rollback (written back into the same file first)."""
        snap = self.root / 'var/run/rpcd/snapshot-files/wireless'
        if rollback:
            (self.root / 'etc/config/wireless').write_text(snap.read_text())
            self.setting()
        shutil.rmtree(snap.parent)

    def held_by_scan_mode(self, shell):
        self.fresh(firewall=False)
        self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'on').returncode, 0)
        self.assertEqual(self.boot(shell).returncode, 0)
        self.commit(self.HELD)   # (the file the hold's "uci commit" wrote)
        self.assertTrue(self.flag.exists())

    def settle(self, shell):
        r = self.script(shell, self.wifi, 'settle')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
        return len(self.events())

    def test_a_switch_on_that_rpcd_rolls_back_is_owed_again(self):
        stash = self.root / 'run/mu300-wifi-client-had-ap.rollback'
        for shell in self.each_shell():
            self.held_by_scan_mode(shell)
            self.rpcd_apply(self.ON)
            self.settle(shell)
            # while it stands, nothing is owed (leaving gives nothing back over it)
            self.assertFalse(self.flag.exists())
            self.assertTrue(stash.exists())
            self.rpcd_end(rollback=True)
            done = self.settle(shell)
            self.assertTrue(self.flag.exists())
            self.assertFalse(stash.exists())
            self.assertIn("logger -t wifi-client rpcd rolled the hotspot's switch-on back: it is owed again",
                          self.events())
            self.assertFalse(self.changes(done), 'scan mode still holds it')
            # an unrelated event later: still owed; ending scan mode gives it back, as before the switch-on
            done = self.settle(shell)
            self.assertTrue(self.flag.exists())
            r = self.script(shell, self.wifi, 'scan-mode', 'off')
            self.assertEqual((r.returncode, r.stdout), (0, 'scan mode is off, the hotspot is on\n'))
            self.assertEqual(self.changes(done), ['uci -q set wireless.@wifi-iface[0].disabled=0',
                                                  'uci -q commit wireless', 'wifi up'])

    def test_a_switch_on_that_rpcd_rolls_back_after_leaving_is_given_back(self):
        # scan mode ended while the switch-on stood (nothing owed: nothing given back); the rollback switches the
        # hotspot off again, and nothing holds it any more: what leaving would have given back, at once
        for shell in self.each_shell():
            self.held_by_scan_mode(shell)
            self.rpcd_apply(self.ON)
            done = self.settle(shell)
            r = self.script(shell, self.wifi, 'scan-mode', 'off')
            self.assertEqual((r.returncode, r.stdout), (0, 'scan mode is off, the hotspot is on\n'))
            self.assertFalse(self.changes(done))
            self.rpcd_end(rollback=True)
            done = self.settle(shell)
            self.assertFalse(self.flag.exists())
            self.assertEqual(self.changes(), ['uci -q set wireless.@wifi-iface[0].disabled=1', 'uci -q commit wireless',
                                              'uci -q set wireless.@wifi-iface[0].disabled=0', 'uci -q commit wireless',
                                              'wifi up'])
            self.assertEqual((self.tmp / 'ap-disabled').read_text(), '0\n')
            # a join that still has the radio (or scan mode, above) keeps it owed instead
            self.held_by_scan_mode(shell)
            self.rpcd_apply(self.ON)
            self.settle(shell)
            self.scan.unlink()
            self.active.write_text('1\n')
            self.rpcd_end(rollback=True)
            done = self.settle(shell)
            self.assertTrue(self.flag.exists())
            self.assertFalse(self.changes(done))
            # so does a radio still on a network with neither: a leave whose supplicant would not go (stop_client:
            # nothing else may have the radio then)
            self.held_by_scan_mode(shell)
            self.rpcd_apply(self.ON)
            self.settle(shell)
            self.scan.unlink()
            (self.tmp / 'assoc').touch()
            self.rpcd_end(rollback=True)
            done = self.settle(shell)
            self.assertFalse(self.active.exists())
            self.assertTrue(self.flag.exists())
            self.assertFalse(self.changes(done))

    def test_a_switch_on_that_rpcd_confirms_stands(self):
        stash = self.root / 'run/mu300-wifi-client-had-ap.rollback'
        for shell in self.each_shell():
            # confirmed (no event), then LuCI's Disable: the switch-off is the user's
            self.held_by_scan_mode(shell)
            self.rpcd_apply(self.ON)
            self.settle(shell)
            self.rpcd_end(rollback=False)
            self.commit(self.HELD.replace("\toption type", "\toption disabled '1'\n\toption type"))
            done = self.settle(shell)
            self.assertFalse(stash.exists())
            self.assertFalse(self.flag.exists())
            r = self.script(shell, self.wifi, 'scan-mode', 'off')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(self.changes(done))
            # confirmed, then a switch-off by hand that leaves the file as it was before the switch-on, byte for byte:
            # another file all the same, no rollback
            self.held_by_scan_mode(shell)
            before = (self.root / 'etc/config/wireless').read_text()
            self.rpcd_apply(self.ON)
            self.settle(shell)
            self.rpcd_end(rollback=False)
            self.commit(before)
            done = self.settle(shell)
            self.assertFalse(self.flag.exists())
            self.assertFalse(stash.exists())
            self.assertEqual(self.script(shell, self.wifi, 'scan-mode', 'off').returncode, 0)
            self.assertFalse(self.changes(done))
            # confirmed, then the same file written in place (switched off and renamed in vi, then reload_config): other
            # contents than rpcd's copy, no rollback
            self.held_by_scan_mode(shell)
            self.rpcd_apply(self.ON)
            self.settle(shell)
            self.rpcd_end(rollback=False)
            (self.root / 'etc/config/wireless').write_text(self.HELD.replace('U30Air-ABCD', 'Other'))
            self.setting()
            done = self.settle(shell)
            self.assertFalse(self.flag.exists())
            self.assertFalse(stash.exists())
            self.assertEqual(self.script(shell, self.wifi, 'disconnect').returncode, 0)
            self.assertFalse(self.changes(done))

    def test_a_rollback_after_another_commit_leaves_the_switch_on_standing(self):
        # another writer committed while the apply was not confirmed (the dashboard's switch, say, which sends no
        # event): rpcd's rollback then writes into that file, and it is not taken for one - nothing owed comes back
        for shell in self.each_shell():
            self.held_by_scan_mode(shell)
            self.rpcd_apply(self.ON)
            self.settle(shell)
            self.commit(self.ON.replace("'U30Air-ABCD'", "'U30Air-ABCD'\n\toption hidden '1'"))
            self.rpcd_end(rollback=True)
            done = self.settle(shell)
            self.assertFalse(self.flag.exists())
            self.assertFalse(self.changes(done))

    def test_an_apply_with_rollback_that_leaves_the_hotspot_held(self):
        # an rpcd client's other edit (LuCI's modal: Save & Apply, with rollback) while held: still owed throughout
        stash = self.root / 'run/mu300-wifi-client-had-ap.rollback'
        for shell in self.each_shell():
            for rollback in (True, False):
                self.held_by_scan_mode(shell)
                self.rpcd_apply(self.HELD.replace('U30Air-ABCD', 'Other'))
                self.settle(shell)
                self.assertTrue(self.flag.exists())
                self.assertFalse(stash.exists())
                self.rpcd_end(rollback)
                done = self.settle(shell)
                self.assertTrue(self.flag.exists())
                self.assertFalse(self.changes(done))
            # rpcd's copy cannot be read (gone in between): the record stays where it is
            self.held_by_scan_mode(shell)
            (self.root / 'var/run/rpcd/snapshot-files/wireless').mkdir(parents=True)
            self.commit(self.ON)
            self.settle(shell)
            self.assertTrue(self.flag.exists())
            self.assertFalse(stash.exists())

    def test_settle_waits_for_the_lock_in_the_background(self):
        # procd runs its triggers' commands one at a time (netifd's reload of the same change among them): settle does
        # not wait there for a join's lock, and reads the setting once the join has let it go
        if not shutil.which('flock'):
            self.skipTest('no flock')
        for shell in self.each_shell():
            self.fresh()
            self.flag.touch()
            (self.tmp / 'ap-disabled').write_text('0\n')
            holder = subprocess.Popen(['flock', str(self.lock), 'sh', '-c',
                                       f'echo held > "{self.tmp}/held"; /bin/sleep 3; '
                                       f'echo "holder done" >> "{self.tmp}/events"'])
            try:
                end = time.monotonic() + 10
                while not (self.tmp / 'held').exists() and time.monotonic() < end:
                    time.sleep(0.05)
                r = self.script(shell, self.wifi, 'settle')
                self.assertIsNone(holder.poll(), 'settle waited for the lock')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(self.flag.exists(), 'nothing read while the lock is held')
            finally:
                holder.wait()
                (self.tmp / 'held').unlink(missing_ok=True)
            end = time.monotonic() + 10
            while self.flag.exists() and time.monotonic() < end:
                time.sleep(0.05)
            self.assertFalse(self.flag.exists())
            self.assertBefore(self.events(), 'holder done', 'logger -t wifi-client the hotspot was switched on')

    def test_scan_holds_the_hotspot_under_the_lock(self):
        # a scan may hold the hotspot (record, then the setting off): settle must not read the two halfway
        if not shutil.which('flock'):
            self.skipTest('no flock')
        for shell in self.each_shell():
            self.fresh()
            holder = subprocess.Popen(['flock', str(self.lock), 'sh', '-c',
                                       f'echo held > "{self.tmp}/held"; /bin/sleep 1.5; '
                                       f'echo "holder done" >> "{self.tmp}/events"'])
            try:
                end = time.monotonic() + 10
                while not (self.tmp / 'held').exists() and time.monotonic() < end:
                    time.sleep(0.05)
                self.script(shell, self.wifi, 'scan')
            finally:
                holder.wait()
                (self.tmp / 'held').unlink(missing_ok=True)
            self.assertBefore(self.events(), 'holder done', 'uci -q set wireless.@wifi-iface[0].disabled=1')
            self.assertTrue(self.flag.exists())

    def test_settle_on_ubuntu_does_nothing(self):
        for shell in self.each_shell():
            self.fresh(openwrt=False)
            flag = self.root / 'run/mu300-wifi-client-had-ap'
            flag.touch()
            self.assertEqual(self.script(shell, self.wifi, 'settle').returncode, 0)
            self.assertTrue(flag.exists())
            self.assertEqual(self.events(), [])


@unittest.skipUnless(os.environ.get('MU300_TEST_RUNTIME_IMAGE') and shutil.which('docker'),
                     'Set MU300_TEST_RUNTIME_IMAGE to run the toolkit in OpenWrt')
class ScanModeInTheImage(unittest.TestCase):
    def run_in_the_image(self, script):
        r = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--network=none', '--platform', 'linux/arm64',
                            '-v', f'{TOP}:/src:ro', os.environ['MU300_TEST_RUNTIME_IMAGE'], 'sh', '-c', script],
                           capture_output=True, text=True, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_the_toolkits_reboot_with_the_hotspot_off(self):
        self.assertIn('PASS', self.run_in_the_image(SCAN_IN_THE_IMAGE))

    def test_an_update_from_a_release_whose_scan_mode_did_nothing(self):
        out = self.run_in_the_image(UPDATE_IN_THE_IMAGE)
        if out.startswith('SKIP: '):
            self.skipTest(out.strip()[6:] + ' (localhost/fusion-133-mu300:root has 1.3.3\'s)')
        self.assertIn('PASS', out)

    def test_luci_switches_the_hotspot_during_scan_mode(self):
        self.assertIn('PASS', self.run_in_the_image(LUCI_IN_THE_IMAGE))


@unittest.skipUnless(UCODE, 'native ucode with fs/uci modules required')
class TheUsersSwitchSettlesTheOwedHotspot(unittest.TestCase):
    """(the sixth review) wifi-client's record that it switched the hotspot off, to give it back (wifi-client-had-ap),
    stayed when the user switched the hotspot on and off again in the dashboard or with the Wi-Fi key during scan mode
    or a join, and the next disconnect, forget or "scan-mode off" switched it on over that switch-off. hotspot.uc's
    set(), which the dashboard and the keys' toggle go through, settles it once the user's switch is saved, or the
    hotspot is already as asked - for the first wifi-iface, the one wifi-client holds. A switch it refuses changes
    nothing. (With wifi-client and the image's uci: ScanModeInTheImage.)"""
    WIRELESS = """
config wifi-device 'radio0'
	option type 'mac80211'
	option channel '36'

config wifi-iface 'ap0'
	option device 'radio0'
	option mode 'ap'
	option ifname 'wlan0'
	option disabled '1'
	option ssid 'U30Air-ABCD'
"""
    SECOND = """
config wifi-device 'radio1'
	option type 'mac80211'

config wifi-iface 'ap1'
	option device 'radio1'
	option mode 'ap'
	option ifname 'wlan1'
	option disabled '1'
"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='hotspot-owed-')
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        for name in ('config', 'delta'):
            (self.root / name).mkdir()
        self.owed = self.root / 'wifi-client-had-ap'
        module = HOTSPOT.read_text(encoding='utf-8').replace('/etc/mu300/wifi-client-had-ap', str(self.owed))
        (self.root / 'hotspot.uc').write_text(module, encoding='utf-8')
        (self.root / 'switch.uc').write_text("""import * as hotspot from './hotspot.uc';
import { cursor } from 'uci';
let c = cursor(ARGV[0], ARGV[1]), rt = json(ARGV[3]), dev = ARGV[4] || null, reload = () => ARGV[5] != 'fail';
print(sprintf('%J\\n', ARGV[2] == 'key' ? hotspot.toggle(c, false, rt, null, dev, reload) :
                     hotspot.set(c, ARGV[2] == 'on', rt, null, dev, reload)));
""")

    def state(self, wireless, owed=True):
        (self.root / 'config/wireless').write_text(wireless)
        for f in (self.root / 'delta').iterdir():
            f.unlink()
        if owed:
            self.owed.write_text('')
        else:
            self.owed.unlink(missing_ok=True)

    def switch(self, what, runtime='{}', device='', reload=True):
        r = subprocess.run(UCODE + [str(self.root / 'switch.uc'), str(self.root / 'config'), str(self.root / 'delta'),
                                    what, runtime, device, 'ok' if reload else 'fail'],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def disabled(self, section='ap0'):
        return re.search(rf"(?ms)^config wifi-iface '{section}'$.*?^\toption disabled '(.)'",
                         (self.root / 'config/wireless').read_text())[1]

    def test_the_record_is_wifi_clients(self):
        self.assertIn("is_openwrt && AP_FLAG=/etc/mu300/wifi-client-had-ap\n", (BIN / 'wifi-client').read_text())
        self.assertIn("const OWED='/etc/mu300/wifi-client-had-ap';\n", HOTSPOT.read_text(encoding='utf-8'))

    def test_a_switch_the_user_saved(self):
        # held by wifi-client (off, owed): switched on - in the dashboard, or with the key
        for what in ('on', 'key'):
            self.state(self.WIRELESS)
            r = self.switch(what)
            self.assertEqual((r['ok'], r['op']), (1, 'wifi on'), what)
            self.assertEqual(self.disabled(), '0')
            self.assertFalse(self.owed.exists(), what)
        # and off again: nothing is owed then either
        self.state(self.WIRELESS.replace("disabled '1'", "disabled '0'"))
        r = self.switch('off')
        self.assertEqual((r['ok'], r['op']), (1, 'wifi off'))
        self.assertEqual(self.disabled(), '1')
        self.assertFalse(self.owed.exists())

    def test_a_switch_saved_whose_reload_failed(self):
        # (the seventh review) the switch is committed, so it is the user's even when netifd's reload fails: the record
        # goes all the same (settling only once the reload worked would leave it, and leaving would then switch on a
        # hotspot switched off)
        for what, before, after in (('on', "disabled '1'", '0'), ('off', "disabled '0'", '1'),
                                    ('key', "disabled '1'", '0')):
            self.state(self.WIRELESS.replace("disabled '1'", before))
            r = self.switch(what, reload=False)
            self.assertEqual((r['ok'], r.get('saved')), (0, 1), what)
            self.assertEqual(self.disabled(), after, what)
            self.assertFalse(self.owed.exists(), what)

    def test_off_when_it_is_off_already(self):
        # held, and the user asks for off (a dashboard that still showed it on): their choice, nothing saved again
        self.state(self.WIRELESS)
        before = (self.root / 'config/wireless').read_text()
        r = self.switch('off')
        self.assertEqual((r['ok'], r.get('unchanged')), (1, 1))
        self.assertEqual((self.root / 'config/wireless').read_text(), before)
        self.assertFalse(self.owed.exists())

    def test_a_switch_it_refuses_leaves_the_record(self):
        # netifd still applying the radio, or the user's unapplied edits in LuCI's wireless page
        self.state(self.WIRELESS)
        self.assertEqual(self.switch('on', runtime='{"radio0":{"pending":true}}')['ok'], 0)
        self.assertTrue(self.owed.exists())
        subprocess.run(UCODE + ['-e', "import {cursor} from 'uci'; let c=cursor(ARGV[0],ARGV[1]); "
                                      "c.set('wireless','ap0','ssid','PENDING'); c.save('wireless');",
                                str(self.root / 'config'), str(self.root / 'delta')], check=True, timeout=30)
        self.assertEqual(self.switch('on')['ok'], 0)
        self.assertTrue(self.owed.exists())
        self.assertEqual(self.disabled(), '1')

    def test_another_hotspot_is_not_wifi_clients(self):
        self.state(self.WIRELESS + self.SECOND)
        r = self.switch('on', device='wlan1')
        self.assertEqual((r['ok'], r['op']), (1, 'wifi on'))
        self.assertEqual((self.disabled('ap0'), self.disabled('ap1')), ('1', '0'))
        self.assertTrue(self.owed.exists())


class OpenWrtBootJoin(ShellTest):
    def test_the_image_has_the_tool_and_enables_the_service(self):
        build = BUILD.read_text()
        self.assertRegex(build, r'(?m)^apk_retry add (?:[^\n]*\\\n)*[^\n]*\bwpa-cli\b')
        # the lock: OpenWrt's busybox has no flock applet
        self.assertRegex(build, r'(?m)^apk_retry add (?:[^\n]*\\\n)*[^\n]*\bflock\b')
        # the build's own loop makes the link: a comment after START=15 ended up in its name
        loop = re.search(r'(?ms)^for s in (mu300-accounts .*?); do\n.*?^done$', build)
        self.assertIn('mu300-wifi-client', loop[1].split())
        for shell in self.each_shell():
            root = self.tmp / 'image'
            shutil.rmtree(root, ignore_errors=True)
            (root / 'etc/rc.d').mkdir(parents=True)
            (root / 'etc/init.d').mkdir()
            shutil.copy(INIT, root / 'etc/init.d')
            r = subprocess.run(shell + ['-c', loop[0].replace(loop[1], 'mu300-wifi-client')], cwd=root,
                               env=self.env(R=root), capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([p.name for p in (root / 'etc/rc.d').iterdir()], ['S15mu300-wifi-client'])

    def test_luci_s_switch_reaches_wifi_client_through_mu300_post(self):
        # rpcd's commit and apply send procd's config.change: mu300-post's trigger runs "wifi-client settle" for the
        # wireless package (LuCI's switch, with procd and rpcd: ScanModeInTheImage). Not mu300-wifi-client's: that procd
        # service is the IPv6 daemon's while joined - uplink-share sets it, which drops a service's triggers, and
        # deletes it when the client leaves - and the boot script is no procd service.
        post = (TOP / 'openwrt/overlay/etc/init.d/mu300-post').read_text().replace('/opt/mu300/bin/mu300-nfc', 'false')
        for shell in self.each_shell():
            r = self.sh(shell, 'procd_add_reload_trigger() { echo "reload $*"; }\n'
                               'procd_add_config_trigger() { echo "config $*"; }\n' + post + '\nservice_triggers')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('config config.change wireless /opt/mu300/bin/wifi-client settle\n', r.stdout)
        self.assertNotIn('USE_PROCD', INIT.read_text())
        share = (TOP / 'openwrt/overlay/usr/share/ucode/mu300/uplink-share.uc').read_text()
        self.assertIn("procd: { service: 'mu300-wifi-client', instance: 'uplink',", share)
        self.assertIn("env.bus.call('service', 'set', { name: p.procd.service, instances });", share)
        self.assertIn("export function stop(env, p) { env.bus.call('service', 'delete', { name: p.procd.service }); };",
                      share)

    def test_waits_for_the_radio_and_starts_the_systems_supplicant_first(self):
        root = self.tmp / 'root'
        (root / 'etc/mu300').mkdir(parents=True)
        (root / 'net').mkdir()
        conf = root / 'etc/mu300/wifi-client.conf'
        # the driver brings wlan0 with the third look
        self.stub('sleep', 'echo sleep >> "$STUBLOG/events"; '
                           f'[ "$(grep -c sleep "$STUBLOG/events")" -lt 3 ] || mkdir -p "{root}/net/wlan0"')
        for name in ('wpad', 'wifi-client', 'ubus'):
            self.stub(name, LOG)
        script = INIT.read_text().replace('/etc/mu300/', f'{root}/etc/mu300/').replace('/sys/class/net/', f'{root}/net/') \
                                 .replace('/run/', f'{root}/run/')
        script = script.replace('/etc/init.d/wpad', 'wpad').replace('/opt/mu300/bin/wifi-client', 'wifi-client')
        for shell in self.each_shell():
            if shell[-1] == 'sh' and len(shell) > 1:
                continue   # busybox sh can run its own sleep applet instead of the stub
            (self.tmp / 'events').unlink(missing_ok=True)
            shutil.rmtree(root / 'net/wlan0', ignore_errors=True)
            conf.write_text('SSID=Home\nENABLE=0\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            self.assertEqual((self.tmp / 'events').read_text().splitlines(), ['wifi-client leftovers'])
            (self.tmp / 'events').unlink()
            # a pause of the LAN's IPv6 a reboot left: undone first, whatever follows
            (root / 'etc/mu300/lan6-pause').write_text('{}\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            self.assertEqual((self.tmp / 'events').read_text().splitlines(), ['wifi-client lan6-restore', 'wifi-client leftovers'])
            (root / 'etc/mu300/lan6-pause').unlink()
            (self.tmp / 'events').unlink()
            # a client that came up: nothing to undo
            (root / 'run').mkdir(exist_ok=True)
            (root / 'run/mu300-wifi-client.active').write_text('1\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            self.assertFalse((self.tmp / 'events').exists())
            (root / 'run/mu300-wifi-client.active').unlink()
            conf.write_text('SSID=Home\nENABLE=1\n')
            self.assertEqual(self.sh(shell, script + '\nstart').returncode, 0)
            # (no client came up: the stub's join leaves no session) what a crash or a restored backup left, undone
            self.assertEqual((self.tmp / 'events').read_text().splitlines(),
                             ['sleep'] * 3 + ['wpad start', 'ubus -t 10 wait_for wpa_supplicant', 'wifi-client up',
                                              'wifi-client leftovers'])


if __name__ == '__main__':
    unittest.main()
