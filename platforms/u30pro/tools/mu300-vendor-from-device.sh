#!/system/bin/sh
# Add this device's proprietary modem/WCN runtime to a generic rootfs.
set -eu
R=${1:?rootfs destination required}
OS=${2:-openwrt}
# A generic install has already collected this device's payload before any
# storage write. Refuse a changed/missing stage instead of reading another copy.
have_stage=0
if [ -n "${MU300_VENDOR_STAGE:-}" ]; then
    [ "$OS" = openwrt ] || exit 2
    [ -d "$MU300_VENDOR_STAGE" ]
    manifest=$MU300_VENDOR_STAGE.sha256
    [ "$(sha256sum "$manifest" | cut -d ' ' -f1)" = "${MU300_VENDOR_SHA:?}" ]
    (cd "$MU300_VENDOR_STAGE" && sha256sum -c "$manifest" >/dev/null)
    # Merge the staged entries, never the stage directory itself: the stage is
    # private (0700) and cp -a "$STAGE/." gave the rootfs root that mode, so no
    # service running as its own user (ubusd) could reach /lib and procd stopped
    # before init. A staged directory others cannot search would close the
    # rootfs directory it merges into in the same way.
    closed=$(find "$MU300_VENDOR_STAGE"/* -type d ! -perm -0001 | head -n 1)
    [ -z "$closed" ] || {
        if [ "${MU300_INSTALL_LANG:-en}" = zh ]; then
            echo "设备文件暂存目录不可访问：${closed#"$MU300_VENDOR_STAGE"/}" >&2
        else
            echo "staged vendor directory is not searchable: ${closed#"$MU300_VENDOR_STAGE"/}" >&2
        fi
        exit 1
    }
    mkdir -p "$R"
    for entry in "$MU300_VENDOR_STAGE"/*; do cp -a "$entry" "$R/"; done
    (cd "$R" && sha256sum -c "$manifest" >/dev/null)
    have_stage=1
fi
if [ "${MU300_PLATFORM:-$(cat "$R/etc/mu300/platform" 2>/dev/null)}" = u30pro ]; then
    # Hardware inputs only. U30 Pro uses the native CP loader, never the F50
    # Bionic chroot, property snapshot, WCN files or partition-number map.
    [ "$OS" = openwrt ] || exit 2
    V=$R/opt/mu300/vendor/u30pro
    mkdir -p "$V/modem" "$V/firmware/aic8800" "$R/etc/mu300"
    echo u30pro > "$R/etc/mu300/platform"
    if [ "$have_stage" = 0 ]; then
        for name in modem_cp_info.xml modem_sp_info.xml modem_ch_info.xml; do
            [ -s "/vendor/etc/$name" ] || { echo "Missing U30 Pro modem XML: $name" >&2; exit 1; }
            cp -L -p "/vendor/etc/$name" "$V/modem/$name"
        done
        awk 'NF >= 1 { print $1 "\t/dev/block/by-name/" $1 }' "${MU300_PAYLOAD_DIR:?}/u30pro-map.tsv" > "$V/modem/map.tsv"
        [ -s "$V/modem/map.tsv" ]
        for name in aic_powerlimit_8800d80x2.txt aic_userconfig_8800d80x2.txt fmacfw_8800d80x2.bin \
                    fw_adid_8800d80x2_u05.bin fw_patch_8800d80x2_u05.bin fw_patch_table_8800d80x2_u05.bin lmacfw_rf_8800d80x2.bin; do
            found=
            for directory in /odm/firmware/aic8800 /vendor/firmware/aic8800; do
                [ -s "$directory/$name" ] || continue
                cp -L -p "$directory/$name" "$V/firmware/aic8800/$name"
                found=1
                break
            done
            [ -n "$found" ] || { echo "Missing target AIC8800 file: $name" >&2; exit 1; }
        done
    fi
    # MU3356's stock physical-card selection is distinct from its logical SIM
    # index. Import once into the NEW root, never send AT or touch Android NV.
    # Later upgrades keep an explicit OpenWrt choice instead of reimporting it.
    if [ "$(cat "$R/etc/mu300/model" 2>/dev/null)" = f50pro ] &&
       [ "$(getprop ro.product.model)" = MU3356 ]; then
        . "$R/opt/mu300/lib/f50pro-card.sh"
        board=$(f50pro_board_id) || board=
        card=$(settings get system zte_webserver_sim_slot_id 2>/dev/null || true)
        dsds=$(settings get system car_mode_dual_sim_switch 2>/dev/null || true)
        case $dsds in 0|1) ;; *) dsds=;; esac
        chip=$(cat /sys/module/sim_gpio_ctl/parameters/gpio_sim_ctrl 2>/dev/null || true)
        # Stock getter prints detect level followed by the chip selector.
        case $chip in [01][01]) chip=${chip#?};; esac
        psim=$(cat /sys/module/sim_gpio_ctl/parameters/gpio_sim_ctrl_psim 2>/dev/null || true)
        if f50pro_card_map "$board" "$card" >/dev/null; then
            if f50pro_import_card "$R" "$board" "$card" "$dsds" "$chip" "$psim"; then
                :
            else
                rc=$?
                if [ "$rc" = 2 ]; then
                    echo "Stock SIM settings inconsistent (board=$board card=$card chip=$chip psim=$psim); keeping new OpenWrt defaults" >&2
                else
                    echo 'Failed to write initial F50 Pro SIM settings' >&2
                    exit "$rc"
                fi
            fi
        fi
    fi
    exit 0
fi
[ "$have_stage" = 0 ] || exit 0
case $OS in openwrt) F=$R/lib/firmware ;; ubuntu) F=$R/usr/lib/firmware ;; *) exit 2 ;; esac
mkdir -p "$F"
for f in wcnmodem.bin gnssmodem.bin wifi_board_config.ini wifi_board_config_ab.ini \
         bt_configure_pskey.ini bt_configure_rf.ini; do
    found=
    for d in /odm/firmware /vendor/firmware /vendor/etc; do
        [ -s "$d/$f" ] && { cp -p "$d/$f" "$F/$f"; found=1; break; }
    done
    [ -n "$found" ] || {
        if [ "${MU300_INSTALL_LANG:-en}" = zh ]; then
            echo "设备缺少固件 $f" >&2
        else
            echo "device firmware is missing $f" >&2
        fi
        exit 1
    }
done
A=$R/opt/mu300/android
S=${TMPDIR:-/data/local/tmp}/mu300-vendor-subset.$$.tar
rm -f "$S"
tar -chf "$S" \
  /apex/com.android.runtime/bin/linker64 /apex/com.android.runtime/lib64/bionic \
  /system/lib64/libcutils.so /system/lib64/libexpat.so /system/lib64/liblog.so \
  /system/lib64/libhardware_legacy.so /system/lib64/libc++.so /system/lib64/libbase.so \
  /system/lib64/libbinder.so /system/lib64/libbinder_ndk.so /system/lib64/libhidlbase.so \
  /system/lib64/libutils.so /system/lib64/android.system.suspend-V1-ndk.so \
  /system/lib64/libtrusty.so /system/lib64/libandroid_runtime_lazy.so /system/lib64/libvndksupport.so \
  /system/lib64/libz.so /system/lib64/libcrypto.so /system/lib64/libselinux.so /system/lib64/libpcre2.so \
  /system/lib64/libpackagelistparser.so /system/lib64/libprocessgroup.so /system/lib64/libcgrouprc.so \
  /vendor/lib64/libkernelbootcp.trusty.so /vendor/lib64/lib_crypto.so \
  /vendor/bin/modem_control /vendor/bin/cp_diskserver /vendor/bin/refnotify \
  /vendor/bin/sh /vendor/bin/toybox_vendor /vendor/bin/getprop \
  /vendor/etc/modem_cp_info.xml /vendor/etc/modem_sp_info.xml /vendor/etc/modem_ch_info.xml \
  /vendor/etc/cp_dump_info.xml /vendor/etc/ueventd.rc /dev/__properties__
rm -rf "$A"; mkdir -p "$A"; tar -xf "$S" -C "$A"; rm -f "$S"
[ -d "$A/dev/__properties__" ] || {
    if [ "${MU300_INSTALL_LANG:-en}" = zh ]; then
        echo '缺少 Android 属性快照' >&2
    else
        echo 'Android property snapshot is missing' >&2
    fi
    exit 1
}
mv "$A/dev/__properties__" "$A/dev-properties"; rmdir "$A/dev" 2>/dev/null || true
mkdir -p "$A/system/bin" "$A/linkerconfig"
ln -sfn /apex/com.android.runtime/bin/linker64 "$A/system/bin/linker64" 2>/dev/null || \
    cp "$A/apex/com.android.runtime/bin/linker64" "$A/system/bin/linker64"
: > "$A/linkerconfig/ld.config.txt"
chmod 755 "$A/vendor/bin/modem_control"
