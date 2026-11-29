# The product name of this device and the default Wi-Fi name built from it (POSIX sh, sourced).
# One source for the first-boot hostname (uci-defaults/90-mu300), the Ubuntu hotspot (hotspot-start) and the
# OpenWrt hotspot (openwrt-wifi-config): <ModelName> and <ModelName>-<last 4 hex digits of the wlan0 MAC, upper case>.
#
#   board (mu300-device)  marker                                      name
#   f50                                                               F50
#   v50                                                               V50
#   u30air                none, or /etc/mu300/device-model=u30air     U30Air
#   u30air                /etc/mu300/device-model=m3                  M3
#   u30pro                /etc/mu300/model=u30pro                     U30Pro
#   u30pro                /etc/mu300/model=f50pro                     F50Pro
#   u30pro                /etc/mu300/model=u30pro, device-model=m3pro M3Pro (reserved: nothing writes it yet)
#
# Anything else is an unknown model. It never becomes another model's name:
#   mu300_model_name        prints nothing, says why on stderr and returns 1;
#   mu300_model_name_or_id  (what first boot uses, so that a boot never stops on a name) prints the device's own id
#                           instead (the letters and digits of what mu300-device or /etc/mu300/model said, "unknown"
#                           when there is nothing) and says so on stderr and in the system log.
# (MU300_SYSROOT prefixes /etc/mu300 and /sys; MU300_DEVICE_CMD replaces mu300-device: both are for tests/)

_mu300_board() { ${MU300_DEVICE_CMD:-/opt/mu300/bin/mu300-device} 2>/dev/null; }
# a marker file's content without blanks and line ends; empty when there is no such file
_mu300_marker() { { cat "${MU300_SYSROOT:-}/etc/mu300/$1" 2>/dev/null || true; } | tr -d ' \r\n' || true; }

mu300_model_name() {
    _mn_board=$(_mu300_board) || _mn_board=
    case $_mn_board in
        f50) echo F50; return 0 ;;
        v50) echo V50; return 0 ;;
        u30air)
            case $(_mu300_marker device-model) in
                ''|u30air) echo U30Air; return 0 ;;
                m3) echo M3; return 0 ;;
            esac ;;
        u30pro)
            case $(_mu300_marker model) in
                f50pro) echo F50Pro; return 0 ;;
                u30pro)
                    case $(_mu300_marker device-model) in
                        ''|u30pro) echo U30Pro; return 0 ;;
                        m3pro) echo M3Pro; return 0 ;;
                    esac ;;
            esac ;;
    esac
    echo "mu300-model: unknown model (board '$_mn_board', model '$(_mu300_marker model)', device-model '$(_mu300_marker device-model)')" >&2
    return 1
}

mu300_model_name_or_id() {
    _mn_name=$(mu300_model_name 2>/dev/null) && { echo "$_mn_name"; return 0; }
    _mn_id=$(_mu300_board) || _mn_id=
    [ "$_mn_id" != u30pro ] || _mn_id=$(_mu300_marker model)
    _mn_id=$(printf '%s' "$_mn_id" | tr -cd 'A-Za-z0-9' | cut -c1-20) || _mn_id=
    [ -n "$_mn_id" ] || _mn_id=unknown
    echo "mu300-model: unknown model, using the device id '$_mn_id' as its name" >&2
    logger -t mu300-model "unknown model, using the device id '$_mn_id' as its name" 2>/dev/null || true
    echo "$_mn_id"
}

# the last 4 hex digits of the wlan0 MAC, upper case; nothing when there is no complete MAC address
mu300_wlan_mac4() {
    _mn_mac=$({ cat "${MU300_SYSROOT:-}/sys/class/net/wlan0/address" 2>/dev/null || true; } | tr -d '\r\n' | tr a-f A-F) || _mn_mac=
    _mn_h='[0-9A-F][0-9A-F]'
    case $_mn_mac in
        $_mn_h:$_mn_h:$_mn_h:$_mn_h:$_mn_h:$_mn_h)
            _mn_mac=${_mn_mac#??:??:??:??:}
            echo "${_mn_mac%:*}${_mn_mac#*:}" ;;
    esac
}

# the default hotspot name; without a MAC it is the bare model name (and says so), never a made-up suffix
mu300_default_ssid() {
    _mn_name=$(mu300_model_name_or_id)
    _mn_mac=$(mu300_wlan_mac4)
    if [ -n "$_mn_mac" ]; then
        echo "$_mn_name-$_mn_mac"
    else
        echo "mu300-model: no wlan0 MAC, the default hotspot name is '$_mn_name' without a suffix" >&2
        echo "$_mn_name"
    fi
}

# a fresh hotspot password: 12 characters without the easily confused I O l 0 1
# C locale: tr reads raw bytes (BusyBox does anyway; macOS tr refuses them in a UTF-8 locale and prints nothing)
mu300_random_psk() { { LC_ALL=C tr -dc 'A-HJ-NP-Za-km-z2-9' </dev/urandom | head -c 12; } 2>/dev/null || true; }
