# M3 Pro：没有屏幕的 U30 Pro（2026-12-06）

M3 Pro（Android 型号 `MU5358E`）是 U30 Pro 同一块板的变体，没有屏幕（用户确认）。它装 U30 Pro 的产品（`u30pro`），
系统里用机型标记 `/etc/mu300/device-model=m3pro` 区分，不另做产品或镜像。SIM、充电、基带、AT 归属等与 U30 Pro 共用的部分不变。

## 安装

Go 安装器（`installer/engine/internal/service/device_hotspot.go` 的 `hotspotModel`）在 `u30pro` 产品上看到 `MU5358E`
时写 `device-model=m3pro`，主机名和默认热点名为 `M3Pro`（`rootfs/overlay/opt/mu300/lib/model-name.sh`）。

## 不调用屏幕

- `u30pro-panel` 服务（屏幕程序和 `u30pro-ui-feed`）在 M3 Pro 上不启动，与 F50 Pro 相同。U30 Pro 的镜像带着 U30 Pro 的设备树，
  不关掉的话屏幕程序会照面板去驱动 GPIO。
- 充电开机模式不启动充电显示；长按电源开机照旧（`mu300-keys` 本来就不依赖屏幕）。
- 来电不推给屏幕（`call-notify` 另用 `screen` 判断）；基带的 AT 归属仍按 Pro 走，不变。

## 按键

U30 Pro 的按键全部由屏幕程序读取，长按电源 1.5 秒打开关机菜单；U30 Pro 上不启动 `mu300-sysd`，否则按到 3 秒会越过菜单直接关机。
M3 Pro 没有屏幕程序，改由 `mu300-sysd` 按 U30 Pro 的键码处理（用户 2026-12-06 决定，未经实机核对键码）：

| 键 | 动作 |
| --- | --- |
| 电源键（KEY_POWER 116）长按 | 关机，固定 |
| 电源键短按 | 不设动作（没有屏幕可唤醒） |
| 电源键双击 | 可在网页设置（默认无动作） |
| Wi‑Fi/Home 键（KEY_HOME 102）短按 | 不设动作（没有页面可翻，也不切频段） |
| Wi‑Fi/Home 键长按、双击 | 可在网页设置：切换上网卡（物理卡源，`pair`/`list` 切卡方式）、开关 Wi‑Fi、切换频段、NFC、自定义命令；默认无动作 |

设置保存在 `unisoc_modem.main.m3pro_button_*`，“默认行为”在 M3 Pro 上等于无动作。

启动它的服务是 `m3pro-buttons`（2026-12-17 补上）：随 U30 Pro 产品启用，只在 `device-model=m3pro` 时运行，只开按键部分
（`MU300_SYSD_PARTS=keys`），做法与 `f50pro-buttons` 相同。在此之前（到 fusion-1.3.3 为止）U30 Pro 镜像（M3 Pro 也用它）里没有任何服务启动 `mu300-sysd`，
M3 Pro 开机后长按电源不能关机，网页上的按键设置也不起作用；装了这些版本的 M3 Pro 更新后才生效。

按键也会发 `unisoc.wifi-wake`（2026-12-28），供 Wi-Fi 自动休眠唤醒热点；键码核对之前，M3 Pro 上不启用自动休眠，
见 [Wi-Fi 自动休眠](../../../docs/WIFI-AUTO-SLEEP.zh-CN.md)。

## 验证

只有离线测试，没有 M3 Pro 实机：
- `TestHotspotModel`；
- `tests/test_configurable_buttons.py` 的 `test_m3pro_keys_without_a_screen`；
- `tests/test_button_events.py` 的 M3 Pro 按键分发；
- `platforms/ums9632/tests/test_m3pro_buttons.py`：服务只在 M3 Pro 上启动、只开按键，长按电源调用关机；
- `platforms/ums9632/tests/test_u30pro_charge_boot.py` 的 `test_m3pro_has_no_charging_display_but_keeps_the_power_key`。

实机上要核对：键码与实体键是否一致（运行 `/opt/mu300/bin/mu300-keys`，逐个按键看输出）、有没有指示灯、NFC 是否存在。
