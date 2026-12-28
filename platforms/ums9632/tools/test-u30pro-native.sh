#!/bin/sh
# Host-only integration checks. All modem bytes go to synthetic PTYs. The checks
# are independent (each owns its temporary files, containers and sockets) and
# read only the Pro sources, so tools/parallel-checks.py runs them at once and
# prints each one's output as a block (U30PRO_CHECK_JOBS, default 4).
set -eu
[ "${U30PRO_BUILD_LOCKED:-}" = 1 ] || { echo 'Use tools/build-release.py run' >&2; exit 2; }
top=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# Shared sources and tests live at the repository root; this directory keeps the platform's own.
repo=$(CDPATH= cd -- "$top/../.." && pwd)
native=$top/devices/u30pro/native
testdir=$(mktemp -d "${TMPDIR:?runner supplies owned temporary storage}/u30pro-native.XXXXXX")
trap 'rm -rf -- "$testdir"' EXIT HUP INT TERM
test_busybox=$(python3 -c 'import runpy,sys; print(runpy.run_path(sys.argv[1])["settings"]()[2]["busybox"])' "$top/tools/build-settings.py")
# The production native tools use Zig/Clang, not GCC-specific diagnostics.
cc=${CC:-clang}
export top repo native testdir test_busybox cc
python3 "$top/tools/parallel-checks.py" <<'CHECKS'
sources-only	python3 "$top/tools/u30pro-build.py" check --sources-only
u30pro_port	python3 "$top/tests/u30pro_port.py"
u30pro_sdio_clock	python3 "$top/tests/u30pro_sdio_clock.py"
u30pro_sdio_pipeline	python3 "$top/tests/u30pro_sdio_pipeline.py"
u30pro_sdio_recovery	python3 "$top/tests/u30pro_sdio_recovery.py"
u30pro_sipa_flow	python3 "$top/tests/u30pro_sipa_flow.py"
u30pro_sipa_datapath	python3 "$top/tests/u30pro_sipa_datapath.py"
u30pro_sipa_buffers	python3 "$top/tests/u30pro_sipa_buffers.py"
u30pro_sipa_reload	python3 "$top/tests/u30pro_sipa_reload.py"
test_pdp_ipv6	python3 "$repo/tests/test_pdp_ipv6.py"
test_cell_signal	python3 "$repo/tests/test_cell_signal.py"
u30pro_restart	python3 "$top/tests/u30pro_restart.py"
ra-renew	python3 "$repo/openwrt/tests/ra-renew.py"
ttl	python3 "$repo/openwrt/tests/ttl.py"
test_u30pro_package_state	python3 -m unittest discover -s "$top/tests" -p test_u30pro_package_state.py
test_u30pro_public_build	python3 -m unittest discover -s "$top/tests" -p test_u30pro_public_build.py
call-notify	python3 "$repo/openwrt/tests/call-notify.py"
u30pro_incoming_call	python3 "$top/tests/u30pro_incoming_call.py"
u30pro_navigation	python3 "$top/tests/u30pro_navigation.py"
test_configurable_buttons	python3 "$repo/tests/test_configurable_buttons.py"
u30pro_sim_status	python3 "$top/tests/u30pro_sim_status.py"
u30pro_screen_sms	python3 "$top/tests/u30pro_screen_sms.py"
u30pro_power_events	python3 "$top/tests/u30pro_power_events.py"
u30pro_screen_charge	python3 "$top/tests/u30pro_screen_charge.py"
u30pro_screen_data_sim	python3 "$top/tests/u30pro_screen_data_sim.py"
u30pro_screen_traffic	python3 "$top/tests/u30pro_screen_traffic.py"
u30pro_wallpaper_scenes	python3 "$top/tests/u30pro_wallpaper_scenes.py"
u30pro_wallpaper_tiles	python3 "$top/tests/u30pro_wallpaper_tiles.py"
u30pro_high_refresh	python3 "$top/tests/u30pro_high_refresh.py"
u30pro_charging_animation	python3 "$top/tests/u30pro_charging_animation.py"
u30pro_charge_screen	python3 "$top/tests/u30pro_charge_screen.py"
test_u30pro_charge_boot	python3 "$top/tests/test_u30pro_charge_boot.py"
u30pro_glass_colour	python3 "$top/tests/u30pro_glass_colour.py"
u30pro_uninstall_storage	python3 "$top/tests/u30pro_uninstall_storage.py"
test_native_worker	OPENWRT_TEST_BUSYBOX="$test_busybox" python3 -m unittest discover -s "$repo/installer/tests" -p test_native_worker.py
u30pro_battery_history	python3 "$top/tests/u30pro_battery_history.py"
test_power_supply	python3 -m unittest discover -s "$repo/tests" -p test_power_supply.py
u30pro_charge_sources	python3 "$top/tests/u30pro_charge_sources.py"
u30pro_pd9	python3 "$top/tests/u30pro_pd9.py"
u30pro_charge_profile	python3 "$top/tests/u30pro_charge_profile.py"
u30pro_fgu_accounting	python3 "$top/tests/u30pro_fgu_accounting.py"
u30pro_usb_roles	python3 "$top/tests/u30pro_usb_roles.py"
test_usb_link	python3 "$repo/tests/test_usb_link.py"
test_u30pro_nfc	python3 -m unittest discover -s "$top/tests" -p test_u30pro_nfc.py
test_nfc_dashboard	python3 -m unittest discover -s "$repo/tests" -p test_nfc_dashboard.py
test_v50_sim	python3 -m unittest discover -s "$repo/tests" -p test_v50_sim.py
test_u30pro_cards	python3 -m unittest discover -s "$top/tests" -p test_u30pro_cards.py
test_u30pro_product_identity	python3 -m unittest discover -s "$top/tests" -p test_u30pro_product_identity.py
test_product_form	python3 -m unittest discover -s "$repo/tests" -p test_product_form.py
test_wifi_config_preserve	python3 -m unittest discover -s "$repo/tests" -p test_wifi_config_preserve.py
test_f50pro_cards	python3 -m unittest discover -s "$top/tests" -p test_f50pro_cards.py
test_physical_sim_readiness	python3 -m unittest discover -s "$repo/tests" -p test_physical_sim_readiness.py
test_physical_sim_rf	python3 -m unittest discover -s "$repo/tests" -p test_physical_sim_rf.py
test_lock_jobs	python3 -m unittest discover -s "$repo/tests" -p test_lock_jobs.py
sim-radio-dsds	PYTHONPATH="$top/tests:$repo/tests" python3 -m unittest test_sim_radio test_u30_dsds test_data_sim test_dual_radio
native-charger	python3 "$native/tests/test_charger.py"
native-atd	"$cc" -std=gnu11 -O2 -Wall -Wextra -Werror -DATD_TEST "$native/tools/u30pro_atd.c" -o "$testdir/atd" && "$cc" -std=gnu11 -O2 -Wall -Wextra -Werror "$native/tools/u30pro_atc.c" -o "$testdir/atc" && python3 "$native/tests/test_atd.py" "$testdir/atd" "$testdir/atc"
native-celld	"$cc" -std=gnu11 -O2 -Wall -Wextra -Werror -DCELL_TEST "$native/tools/u30pro_celld.c" -o "$testdir/celld" && python3 "$native/tests/test_cellular_native.py" "$testdir/celld"
u30pro_bus_lifetime	python3 "$top/tests/u30pro_bus_lifetime.py"
u30pro_display_handoff	python3 "$top/tests/u30pro_display_handoff.py"
u30pro_power_menu	python3 "$top/tests/u30pro_power_menu.py"
test_u30pro_wifi_wake	python3 -m unittest discover -s "$top/tests" -p test_u30pro_wifi_wake.py
CHECKS
