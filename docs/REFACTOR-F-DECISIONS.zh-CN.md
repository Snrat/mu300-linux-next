# F 类 9 个文件的合并决定（只读调查，未改任何源文件）

范围：`docs/REFACTOR-RECONCILE.zh-CN.md` 中分类为 F 的 9 个路径。三方视图为祖先 `29061dc8:P`、`HEAD:P`（根）、`HEAD:platforms/ums9632/P`（Pro）。Pro 合并前历史取 `d0c03066` 沿线的原路径。

约定：
- 「确认」指由 git 内容、代码或仓库文档直接证实；「未确认」指没有证据，只能当假设。
- 行号是当前 HEAD 上的近似行号，用于定位，不是精确引用。
- 本机只有 U30 Air 与 M3（UMS9620）。所有 UMS9632 结论只来自离线阅读；本文不构成任何实机验证。
- 选择器事实（确认）：`mu300-device` 在 Pro 树输出 `u30pro`（读 `/etc/mu300/platform`），F50 Pro 也输出 `u30pro`，产品要靠 `/etc/mu300/model` 区分（`f50pro`/`u30pro`）。根树的 `mu300-device`（`rootfs/overlay/opt/mu300/bin/mu300-device`）不认识 `u30pro`，所以合并 `mu300-device` 必须取 Pro 版本（只在最前多一个 `platform=u30pro` 分支，UMS9620 镜像没有该文件时行为不变）。下文凡写 `u30pro|f50pro` 的地方，实际代码里 `mu300-device` 只会给出 `u30pro`，F50 Pro 要额外读 `/etc/mu300/model`。
- 通用约束：不加静默回退，不加轮询，AT 属主与顺序不变，平台选择显式。

## 汇总表

| 文件 | 根目录独有 | Pro 独有 | 冲突 | 推荐 | 需要的验证 |
|---|---|---|---|---|---|
| 1 `boot/init` | 3 处（f50/v50 早期 host 角色、未绑定 gadget、保留 configfs），仅 f50/v50 生效 | 0（与祖先逐字节相同） | 无文本冲突 | 取根版本，作单一共享副本；Pro 实际用 `devices/u30pro/init`，不受影响 | U30 Air/M3 无回归；f50/v50 项由既有 `tests/test_usb_early_host.py` 等覆盖；Pro 只需确认打包仍选 `devices/u30pro/init` |
| 2 `device-usb` | 227 行：UMS9620 的 override、锁、USB3 lane 探测、gadget-bind（f50/v50/u30air） | 58 行：`u30pro-usb-role` 原生 Type-C 策略（全部以 `device_name=u30pro` 为界） | 6 处（`role_target`、挂起判断、`set-role`/`apply-role` 的 `auto`、`get` 的 JSON、启动应用段） | 两边都保留，按 `device_name` 显式分支，补一个统一的 `role_matches` 分发函数；JSON 取并集 | 根树 5 个 USB 测试 + Pro 的 `u30pro_usb_roles.py` 一起跑；U30 Air/M3 实机 USB 角色回归；UMS9632 只能离线 |
| 3 `mu300-usb` | 19 行：u30air 的 override 控制 `auto/host/device/boot` | 6 行：`u30pro` 先分流到 `u30pro-usb-role` | 1 处相邻文本冲突，语义无冲突 | Pro 分支放在 u30air 分支之前，u30air 块取根版本 | 与 2 同测；U30 Air 实机 `mu300-usb auto/host/device` |
| 4 `mu300-modemd` | 实质 0：根的修改全部已被 Pro 包含（仅 `single_collector` 一行不同） | 约 70 行：原生通道、高轨 URC、TSX 温度、`card` 字段、停机清理（大多按 `platform==u30pro` 判断） | 3 处，都能由 Pro 版本吸收 | 以 Pro 版本为基础，把 3 个模块搬到共享 overlay，平台读取收成一次；`card:` 与 `stop()` 清理是未设门的变化，需单独评估 | `tests/test_modemd*.py` 两边合集；U30 Air/M3 的 NR0、短信、信号轮询回归；UMS9632 只能离线 |
| 5 `mobile-data` | 3 处：v50 路由条件、v50 `--pair-route`、注释 | 8 处，全部由 `DEVICE=u30pro` 判断 | 2 处（`radio_on_locked` 的 v50 条件、`radio-locked` 的 case） | 取并集，不改任何已有门 | `mobile-data` 相关 shell 测试；U30 Air/M3 开机拨号与双卡回归 |
| 6 `modem-log-drain` | 36 行：第二通道 `spool-7-5`（`slog_phy`），F50 实测 | 0（与祖先相同） | 无 | 共享一份；默认通道集按型号选：u30pro 只排 `spool-5-5`，其余排两个 | U30 Air/M3 `/proc/devices` 有无 `spool-7-5`（未确认）；UMS9632 无证据，故保持原行为 |
| 7 `mu300-keys.c` | 16 行：充电时 LED 刷新回调 | 21 行：`-p/-a` 参数、Type-C sink 信号、`extcon` 事件 | 2 处（`charge_wait` 签名、调用点） | 合并签名 `charge_wait(..., online, sink, hold, refresh)`；LED 刷新用新选项显式开启；`extcon` 仅在给了 sink 路径时接收 | `test_charge_keys.py` 合集编译并跑；U30 Air 实机充电开机 LED；UMS9632 离线 |
| 8 `test_charge_keys.py` | 38 行：netlink 发送方 shim、`refresh` 夹具、Full 事件用例 | 42 行：`sink` 参数、PD 断电间隙、extcon 断开用例 | 2 处（夹具 `recvfrom` shim、`charge_wait` 调用） | 合并 shim，两组用例都保留，随 7 一起改 | 同 7 |
| 9 `test_usb_management.py` | 30 行：env 默认值、u30air override 用例 | 11 行：`call_usb(**extra)`、musb gadget 用例 | 无重叠行；语义依赖 2 | 两边取并集 | 同 2 |

---

## 1. `boot/init`

三方：祖先存在；`HEAD:platforms/ums9632/boot/init` 与祖先逐字节相同（`git diff 29061dc8:boot/init HEAD:platforms/ums9632/boot/init` 为空）。根相对祖先 +46/−10。

根独有（均来自 `0ae3a7ef fix(usb): honor F50 host boot and preserve device handover`，用 `git log -S` 确认）：
- 约 286–291 行 `BEGIN/END MU300 UNBOUND GADGET`：`MU300_USB_EARLY_HOST=1` 时 `setup_usb_gadget` 在建好 configfs 描述后直接返回，不绑定 UDC。仅 f50/v50。
- 约 379–408 行 `MU300 EARLY USB ROLE`：新增 `read_usb_boot_role`，只在 `DEVICE` 为 f50 或 v50、桌面模式为空/legacy/part/sd、且 `unisoc_modem.usb.role_auto=1` 且无 `role_command` 适配器时，往 `…dwc3-role-switch/role` 写 `host`。`has_init`/`pick_root` 从原来的约 554 行上移到这里（函数搬位置，内容未变）。
- 约 669–676 行 `MU300 KEEP PREPARED GADGET`：早期 host 时把 `/config` `mount --move` 到 `/sys/kernel/config`，否则保持原 `umount /config`。
- 机型：只对 f50/v50 生效（`case "$DEVICE" in f50|v50)`）；u30air/M3 走原路径，行为不变。

Pro 独有：无。

冲突：无（Pro 未改此文件）。

使用情况（确认）：
- Pro 打包 `platforms/ums9632/desktop/package.py:72`：存在 `devices/u30pro/profile.json` 时取 `devices/u30pro/init`，否则才取 `boot/init`；`tools/u30pro-package.py:518` 同样取 `devices/u30pro/init`；F50 Pro 用 `devices/f50pro/ram-init`（`tools/f50pro-ram-trial.py:58`）。`devices/u30pro/init` 只有 90 行，且 `read_usb_boot_policy() { :; }` 是空桩，不含早期 USB 角色。
- Pro 树里仍引用 `boot/init` 的只有 MU300 老路径：`install.sh:560`、`tools/build-openwrt-tf-magisk.sh:192`、`boot/build-boot-image.py` 的 `--init` 默认值，以及文档。这些是继承来的 MU300 安装流程，不是 U30 Pro 的出货路径（AGENTS 写明不得把 MU300 硬件镜像当 U30 Pro 发布）。
- 因此 Pro 的有效启动镜像不使用这个共享文件。

推荐：取根版本作为唯一共享副本，不加分支（所有新逻辑已按 f50/v50 门住）。`devices/u30pro/init` 与 `devices/f50pro/ram-init` 继续作为 Pro 的每机型文件，打包选择逻辑（`profile.json` 存在判断）保持。风险：低；唯一风险是合并后某个 Pro 脚本把共享 `boot/init` 当成 Pro 启动文件，需检索确认。测试：保留 `tests/test_usb_early_host.py`、`tests/test_boot_backport.py`、`tests/test_boot_partition_wait.py`、`tests/test_tf_reliability.py`、`tests/test_device_scripts.py`、`tests/test_generic_root.py`；`tests/test_generic_device_payload.py:167`（`profile=='mu300'` 选 `boot/init`，否则选 `devices/u30pro/init`）要保持。验证：这些离线测试 + U30 Air/M3 一次重启确认 `read_usb_boot_role` 不触发；f50/v50 项我们没有硬件，沿用 `0ae3a7ef` 记录。

## 2. `device-usb`（`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/device-usb`）

三方：祖先存在；根 +287/−11；Pro +73/−16；根与 Pro 直接对比 71/290。

根独有（均仅 f50/v50/u30air）：
- 约 14–60 行：新增 `BLOCK_CLASS`、`ROLE_LOCK`、`LANE_*`、`ROLE_DRIVER` 变量；`override_file`（只在 `u30air` 且 `ump9620-tcpm/*/usb_role_override` 恰有一个可写时有效）、`override_now`、`role_reached`、`role_apply_needed`。`dcf5dc40 feat(usb): add battery-only automatic and forced data roles`（`git log -S usb_role_override` 确认）。
- 约 118–216 行：`role_lock`（f50/v50/u30air 才加 flock）、`lane_release`、`lane_owned`、`lane_empty_reader`、`lane_peers_safe`、`lane_superspeed_present`、`lane_cleanup`：F50 USB3 lane 探测的辅助函数，`8b7c9d85 wip(usb3): checkpoint F50 lane recovery and powered-dock evidence` 引入（`-S probe_lanes`）。
- 约 219–280 行：`gadget_bind`：early-host 之后在 UDC add 事件时绑定预备好的 gadget（f50/v50，u30air 需 override 可用）。`0ae3a7ef`。
- 约 281–420 行：`probe_lanes`，仅 f50/v50；一次性、不轮询（`LANE_WAIT` 是单次截止时间）。`8b7c9d85`。
- 约 468–499 行 `get`：增加 `force_role_supported`、`role_override`，`role_target` 允许 `auto`。约 501–529 `set-role` 与 530–552 `apply-role`：支持 `auto`（仅 u30air override 可用时）、`role_lock`、`role_apply_needed`；约 553–558 新增 `gadget-bind`、`probe-lanes` 子命令；约 586 `boot` 段改用 `role_apply_needed`。
- 同线较早的 `b35932ab`（U30 Air 非 PD USB 角色）、`b66768e5`/`c5b91666`（F50 PD 试验加入后撤回）在同一文件中留有痕迹，是否仍有残留未逐行核对（未确认）。

Pro 独有（均由 `device_name = u30pro` 界定，`bc86739b fix:适配u30pro多卡策略、适配nfc、优化屏幕交互` 为主，`548eef39 feat: add F50 Pro support and harden UMS9632 runtime` 加 `external_power_only`）：
- 约 18 行 `NATIVE_ROLE=…/usr/sbin/u30pro-usb-role`；约 24–35 行 `role_now`：u30pro 先问原生角色，再读 `ROLE_FILE`，再退到「有已绑定 gadget 即 device」（旧内核）。注意最后一个分支只对 u30pro 生效，不授予 host 能力。
- 约 85–107 行：`role_available`/`role_policy`/`role_matches`、`role_command` 的 u30pro 分支（调 `u30pro-usb-role`）。
- 约 244–278 行 `get`：`role_native`、`role_policy`、`role_persist`、`role_saved`、`external_power_only`（F50 Pro 由 `/etc/mu300/model` 判定）；`role_target` 在 native 时允许 `auto`。
- 约 280–315 `set-role`：u30pro 允许 `auto`，持久化 `native_role_policy`/`native_role_persist`，且不套用「host 才能自动应用」的限制；约 316–335 `apply-role` 同理；约 350–370 `boot`：按 `native_role_policy` 应用。

冲突区域（两边在相同行上都改了）：
1. `get` 的最后一行 `printf` JSON：根加 `force_role_supported/role_override`，Pro 加 `role_native/role_policy/role_persist/role_saved/external_power_only`。需要并集；非 u30pro 的 Pro 字段给 0/空，u30pro 的 override 字段给 0/空。
2. `get` 的 `role_target` 白名单：根加 `auto`（要 override 可用），Pro 加 `auto`（要 `role_native=1`）。合并为 `auto)` 时「native 或 override 可用」才保留。
3. `get` 的挂起判断：根 `role_reached`，Pro `role_matches`（按策略而不是数据角色比较）。
4. `set-role` 的角色白名单 `auto`：根 `override_file`，Pro `device_name=u30pro`。
5. `apply-role`：根 `role_apply_needed`/`role_reached`，Pro `role_matches`。
6. `boot` 应用段：根 `role_apply_needed host`，Pro `native_role_policy`。

推荐的合并设计：
- 保留所有根独有函数不变（它们本身按 `device_name` 门住，u30pro 落入 `*) return 0`）。保留所有 Pro 独有函数不变。
- 把 `role_reached` 和 `role_apply_needed` 改成分发：`u30pro` 时委托给 Pro 的 `role_matches`（`role_apply_needed` 为 `! role_matches`），其余保持根逻辑。这样三个比较点（冲突 3、5、6）只剩一个选择点，Pro 的有效行为不变，u30air/f50/v50 不受影响。
- 选择器统一用 `case "$(device_name)" in u30pro) … ;; u30air|f50|v50) … ;; *) …`，不要在 shell 里另读 `/etc/mu300/platform`。F50 Pro 仍是 `u30pro`，`external_power_only` 保留读 `/etc/mu300/model`。
- JSON 取并集；两个平台各自的专属字段在另一平台输出 0 或空串，同时需同步前端 `device.js`（`docs/REFACTOR-RECONCILE.zh-CN.md` 已列为同决项：根有 USB 角色/速率 UI，Pro 去掉了 usb-role 开关并加 NFC/按钮，5 处冲突）。
- 不引入「原生失败就回退到 `ROLE_FILE`」的新分支（保持无静默回退）；Pro 的旧内核 gadget 兜底是已有行为，原样带入。

风险：中。u30pro 与 u30air 两个原生控制接口语义不同（Pro 的 `u30pro-usb-role` 是策略型；根的 `usb_role_override` 在内核驱动 `ump9620-tcpm`），合并里最危险的是分发函数写错门，把 Pro 路径变成根路径。风险在 Type-C 供电与数据角色，所以 UMS9632 无法实机验证这点要明确标注为未验证。

测试要保留/更新：根的 `tests/test_usb_management.py`、`test_usb_early_host.py`、`test_usb_gadget_handover.py`、`test_usb_lane_probe.py`、`test_usb_force_policy.py`、`usb_data_override.py`、`usb3_*.py`；Pro 的 `tests/u30pro_usb_roles.py`、`test_usb_link.py`、`dashboard_usb_state_layout.py`。要新增：对 `device-usb` 在 `MU300_USB_DEVICE=u30pro` 下 `get/set-role auto/apply-role/boot` 的断言（保证合并前后的输出逐字节一致），和 `u30air` 下对应断言。

验证：离线跑全部上述测试；U30 Air 与 M3 实机验证 `mu300-usb auto/host/device`、USB 网络、重启后角色；UMS9632 只能用合并前后对 `MU300_USB_DEVICE=u30pro` 的 stdout diff 证明不变，「实机是否一致」未确认。

## 3. `mu300-usb`（`rootfs/overlay/opt/mu300/bin/mu300-usb`）

三方：祖先存在；根 +20/−8；Pro +7/0。

根独有：约 3–6 行用法加 `auto`；约 56–82 行 u30air 块：改为用 `ump9620-tcpm/*/usb_role_override`，`boot|auto|host|device` 统一经 `port_type=dual` + 写 override，`status` 增加 `data override`。`dcf5dc40`（`-S usb_role_override`）；`b35932ab` 是更早的 u30air 非 PD 处理。仅 u30air。

Pro 独有：约 58–64 行：`[ "$(mu300-device)" = u30pro ]` 时 `boot` 直接退出（由 `device-usb` 之后应用策略），`auto|host|device|status` 交给 `/usr/sbin/u30pro-usb-role`，其余报用法。`bc86739b`。

冲突：Pro 的插入点紧邻根改写的注释和 u30air 块，git 判作冲突；语义上没有重叠（门不同）。

推荐：Pro 分支保留在 u30air 分支前，u30air 块取根版本，顶部用法加 `auto`。选择器已经是 `mu300-device`，不需要新判断。风险：低。测试：见 2。验证：U30 Air 上 `mu300-usb auto|host|device|status`（需要内核提供 `usb_role_override`，缺失时当前代码会报错退出，这是显式失败，保持）。

## 4. `mu300-modemd`（`rootfs/overlay/opt/mu300/bin/mu300-modemd`，ucode）

三方：祖先存在；根 +30/−13；Pro +102/−23；根对 Pro 只有 12 行是根独有。

根独有 / 共有：根的修改（`signal-queue` 导入与队列、`unassigned` SMS 池、NR0 唯一 URC 入口、`R.busy` 防误报、`C5GREG`、`round_end` 恢复队列、状态里加 `ready`）全部在 Pro 中同样存在（`a22f833d`、`1ba12fd4`、`e6d4d589` 沿线，`rootfs/overlay/usr/share/ucode/mu300/signal-queue.uc` 两边逐字节相同，确认）。根真正独有的只有一行 `single_collector`：根为 `slot=='1' || exists(RUN+'/mu300-radio-freeze')`，Pro 再加 `platform != u30pro` 前缀（约 698–699 行 vs Pro 约 749–752）。

Pro 独有（`09d920f3`、`bc86739b`、`548eef39`、`8f1b7ced`、`9a58a0b8`、`5c5339b8` 沿线）：
- 约 2–3 行导入 `mu300.native-channel`、`mu300.high-rail`（Pro 独有文件，在 `platforms/ums9632/rootfs/overlay/usr/share/ucode/mu300/`）；约 194–220 行 `high_rail` 跟踪 `+SPHIGHRAILINFO`，只在 NR0 上摄入，`supported` 由 `platform==u30pro` 决定；约 644/662/690/694/701 行在 nr0 状态变化时复位；约 1161 行新增 ubus 方法 `high_rail`。
- 约 462 行 `send_cmd`：u30pro 时经 `native_channel.wire` 加 bank 前缀并拒绝错 bank 请求（保留 SPACTCARD 前缀）。
- 约 485–500 行 `u30pro_tsx`：crystal=7 板在 `SFUN=4` 前插入 `AT+SPTSXTMP`，走已有队列，不开第二个 tty 属主。
- 约 513–540 行 `cmd_line`：u30pro 的 NR0 命令通道上，对 `+SPHIGHRAILINFO`、`+CGEV`、来电类 URC 只发 hint（`urc_event`），注册 URC 进缓存。约 613–620 行 `chan_open` 的 `inline_urc`：u30pro 的 nr0/nr3 即命令通道又是 URC 通道。
- 约 1075 行 `start_round` 的 u30pro 通道 6/7；约 1090–1092 行 `card_profile`（u30pro/f50pro 的 generation 文件）。
- 未设平台门的几处：`card: int(R.slot)` 加进信号/细胞 JSON（约 892、1013、1023、1035 行，`548eef39`）；`stop()` 加 `round_end` 与 `lock_drop`（约 1227–1229 行，`09d920f3`/`548eef39`）。后者是通用的停机清理，修复本身对两边都合理，但根没有硬件验证过（未确认）。

冲突区域：
1. 文件头导入（Pro 加两个导入，根加 `signalq`，同位置）；
2. `single_collector` 一行；
3. `start_round` 的 `if (native && slot == '0')`（Pro 加 u30pro 排除，根保持原样）。

AGENTS 约束核对（确认）：Pro 版本 `urc_event` 仍然只接受 `stty_nr0`（及内部 SMS hint），符合「NR0 是唯一 URC 入口」；`u30pro` 的 nr3 内联 URC 只用于注册缓存按 bank 区分，不是 SIM 号选通道。这与 `platforms/ums9632/AGENTS.md` 的「nr2/nr0 + nr5/nr3」布局一致。是否有 UMS9632 实机日志验证 nr3 内联 URC，仓库里有文档但我没有逐条核对（未确认）。

推荐：以 Pro 文件为基础。理由：根的所有内容已被 Pro 包含，且 Pro 的所有增量要么按 `platform==u30pro` 门住，要么是通用修复。具体：
- 把 `native-channel.uc`、`high-rail.uc` 移入共享 `rootfs/overlay/usr/share/ucode/mu300/`（与 `signal-queue.uc` 同处）。
- 把大量重复的 `trim(fs.readfile('/etc/mu300/platform') || '') == 'u30pro'` 收成文件顶部一个常量 `IS_U30PRO`（ucode 单次读取）。这是纯重构，需要靠测试证明等价。不要换成 `mu300-device` 子进程调用（ucode 守护进程里 fork 开销，不引入新依赖）。
- `card:` 字段与 `stop()` 清理：保留，视为共享修复。前提是确认读取这些 JSON 的前端（`signal`/dashboard）对多出的 `card` 字段无害；这个确认我没有做（未确认）。若要更保守，则 `card:` 仅在 u30pro 时写入。

风险：中。文件最大且是 AT 属主；唯一不同行为点是 `single_collector`（u30pro 为假）。UMS9620 上 `/etc/mu300/platform` 不存在，所以所有 Pro 门为假、与根行为相同，这一前提需要在 U30 Air/M3 上确认文件不存在（根树内其他文件如 `call-notify:319`、`euicc:95` 已使用同一判断，说明这是现有约定，但镜像是否写该文件未确认；`installer/runtime/…/boot.py:745` 仅在 U30 Pro 安装时写）。

测试：`tests/test_modemd.py`（Pro 多 159 行：原生 modemd 测试，为 D 类应取并集）、`tests/test_modemd_service.py`、`signal-queue` 相关；在合并后分别用 `platform=u30pro` 与无 platform 文件两种 sysroot 跑一遍。验证：U30 Air/M3：NR0 URC、SMS 的 `unassigned` 池、信号轮询 busy 语义、重启；UMS9632：只做离线、并 diff 合并前后 `platform=u30pro` 下的行为。

## 5. `mobile-data`（`rootfs/overlay/opt/mu300/bin/mobile-data`）

三方：祖先存在；根 +77/−67；Pro +98/−75；根对 Pro 29/16。两边都带有来自同一源的大量共有改动（`pdp-address.sh` 两边逐字节相同；IPv6 DNS `a949f668`、`ad7296c6` 流量 CSV、`8329139d`、`e6d4d589`、`1ba12fd4` 等是共有的，`sim_reset` 的失败传递也共有）。

根独有（仅对 v50）：
- 约 272–276 行：v50 的 `mu300-v50-sim boot` 条件加入 `v50_route0/v50_route1`（原来只看 `v50_card`）。`1ba12fd4 fix: stabilize SIM routing, NR0 recovery and IPv6 renewal`。
- 约 1061 行：`radio-locked` 允许 `mu300-v50-sim --pair-route [0-3]`。`1ba12fd4`。
- 一处注释措辞不同（约 521 行）。

Pro 独有（均由 `DEVICE` 判断）：
- 约 84 行：`case $DEVICE in u30air|u30pro) return 1` 不重开原生 SIPC 属主。`09d920f3`。
- 约 235–255 行：`urclog` 可由 `MU300_SIM_URC` 覆盖；u30pro 不等待 `urclog`；握手用 `AT` 而不是 `AT+SMMSWAP=0`（nr2 原生 RIL 通道）。`09d920f3`。
- 约 277 行：u30pro 开机调用 `mu300-u30pro-sim boot`。`bc86739b`。
- 约 1050–1075 行：`radio-dsds` 增加 u30pro；`radio-locked` 对 `v50|u30pro` 用 `mu300-$DEVICE-sim --route [0-3]`，`--route 4` 仅 F50 Pro，`--pair-route [0-4]` 仅 u30pro 且 model 属 `u30pro|f50pro`。`548eef39`。

冲突：
1. `radio_on_locked` 中 v50 条件那几行与 Pro 在下一行新增的 u30pro 块相邻。
2. `radio-locked` 的 case：根保留 `if [ "$DEVICE" = v50 ]`，Pro 改成 `case "$DEVICE" in v50|u30pro)`，同时根在 v50 下新增 `--pair-route`。

推荐：取 Pro 结构，v50 的两处改成根的值：v50 条件取根的三项 OR；`radio-locked` 里 v50 允许 `--route [0-3]` 与 `--pair-route [0-3]`（u30pro 保持 `--pair-route [0-4]` 与 `--route 4` 的现有限制）。不改任何已有 `DEVICE` 判断，所有选择器是 `$DEVICE`（来自 `mu300-device`，第 15 行已有）。要求共享树里同时存在 `mu300-u30pro-sim`、`mu300-v50-sim`（不在本次 9 个文件内，需保证入共享 overlay）。

风险：低到中；没有新增逻辑，只是并集。UMS9632 数据通路只能离线验证。测试：两边 mobile-data 的 shell 测试合集（`tests/test_mobile_data*.py` 一类，我没有逐个枚举，未确认具体文件名）。验证：U30 Air/M3 开机拨号、双卡切换、IPv6；Pro 离线 diff 合并前后在 `DEVICE=u30pro` 下的走向。

## 6. `modem-log-drain`

三方：祖先存在；Pro 与祖先逐字节相同；根 +41/−17（`869f3526 modem-log-drain: read spool-7-5 (slog_phy) as well as spool-5-5`，注明 cherry-pick 自上游 kanoqwq #2，仅 F50 实测）。

根独有：约 1–50 行：把循环封成 `drain NAME NODE`；无参数时并行排空 `spool-5-5 → /dev/slog_nr` 与 `spool-7-5 → /dev/slog_phy`，带参数则只排一个。原因（脚本注释）：F50 的 `openwrt-luci v2026.10.28.1` 上 `spool-7-5` 有 90 864 字节无人读，仅排 `slog_nr` 时调制解调器在开机后约 200 秒静默。

Pro 独有：无。冲突：无。

UMS9632 证据核查（grep 全部 `platforms/ums9632`）：
- 确认：Pro 内核覆盖 `…/modem/sipc/spool.c` 注释里列出 `/dev/slog_nr`、`/dev/slog_phy`、`/dev/slog_lte`，说明 UMS9632 的 SIPC spool 驱动有这些设备名；`android-vendor/ueventd-perms.sh:67` 对 `/dev/slog_phy` 设权限；`modem-native-re/src/logchan.c:189` 同时读取 `slog_nr` 与 `slog_phy` 的通道参数并把二者以 `log_chan=sblock,…` 传给 CP。
- 未确认：没有任何 Pro 文档或日志记录 `/proc/devices` 里 UMS9632 是否有 `spool-7-5`（目标编号 dst/channel 是否同为 7/5 也没有证据），也没有 UMS9632 上缺失排空导致静默的记录。`docs/FUSION-PR-REVIEW.zh-CN.md:207` 同样写明「是否需要同样的 shell 排空没有证据」。
- 另一未确认：UMS9632 的 CP 把 `slog_phy` 用 `sblock` 方式交给 `modem_control`（`log_chan=sblock`），此时另有读者是否会与 shell 排空冲突未知。
- Pro 的服务 `openwrt/overlay/etc/init.d/mu300-modem-log` 与 systemd 服务都无参数调用脚本，所以不改调用点的话，合并后 Pro 会自动多开 `spool-7-5` 排空，这是行为变化。

推荐：共享一份脚本（根版本），默认通道集按型号显式选择，不做「探测不到就静默跳过」：
```sh
case "$(/opt/mu300/bin/mu300-device)" in
    u30pro) drain spool-5-5 /dev/slog_nr ;;             # UMS9632：保持原行为
    *)      drain spool-5-5 /dev/slog_nr & drain spool-7-5 /dev/slog_phy & wait ;;
esac
```
带参数的调用形式不变。待 U30 Pro/F50 Pro 实机拿到 `grep spool /proc/devices` 与一次 AT 静默观察后，再决定去掉 u30pro 分支。注意 `mu300-device` 在 U30 Air/M3 上输出 `u30air`，也落在 `*)`，需要在这两台上补 `/proc/devices` 实测（`docs/FUSION-PR-REVIEW.zh-CN.md:24` 也列了此项）。

风险：低。当前没有测试覆盖这个脚本（`grep modem-log-drain|spool-7-5 tests` 无命中，确认）；建议新增一个 shell 测试，假冒 `/proc/devices` 与 `mu300-device`，检查两种分支的 drain 目标。验证：U30 Air/M3 实机；UMS9632 无。

## 7. `mu300-keys.c`（`tools/keys/mu300-keys.c`）

三方：祖先存在；根 +21/−2；Pro +24/−6。

根独有（`72a3b21b fix(mu300): refresh charger LEDs and serialize WCN dump teardown`）：
- 约 27 行 `#include <sys/wait.h>`；约 79–92 行 `charge_led_refresh()`：`fork` + `execl("/opt/mu300/bin/mu300-led","battery")` 并等待；`charge_wait` 增加最后一个 `refresh` 回调参数，`changed && refresh` 时调用；`main` 的充电路径传入它。用于仅充电开机（`mu300-charge-mode`，仅 `u30air`），事件驱动、不轮询 SOC。

Pro 独有（`e35cd6b0 fix: complete U30 Pro charge isolation and charger-only boot` 加 `charging_supply`；`459ac07f fix(charging): confirm physical detach before charger-only poweroff` 加其余）：
- 约 65–75 行 `charge_connected(online, sink)`：power-good 为 0 且给了 sink 路径时，以 Type-C sink 信号复核，避免 PD 硬复位时 power-good 丢失被当成拔出；
- `charge_event` 接受 `SUBSYSTEM=extcon`；
- `charge_wait` 在 `online_path` 后加 `sink_path`；`getopt` 加 `-p SUPPLY_ONLINE`、`-a TYPEC_SINK`，供电路径不再写死 `bq256xx-charger`。
- 使用方：`platforms/ums9632/devices/u30pro/overlay/usr/libexec/u30pro-charge-mode:107` 调 `/usr/sbin/mu300-keys`；根的 `mu300-charge-mode:28` 调 `mu300-keys -c -l 1500`。（Pro 的 `mu300-charge-mode` 与根逐字节相同，且仅对 u30air 生效。）

冲突：
1. `charge_wait` 签名：根在末尾加 `refresh`，Pro 在 `online_path` 后加 `sink_path`；
2. `main` 里调用 `charge_wait(...)`（同一行）。

推荐的合并设计：
- 签名 `charge_wait(keys, n, events, online_path, sink_path, hold, refresh)`；`sink_path` 默认 `NULL`，`refresh` 默认 `NULL`。
- Pro 的 `-p/-a` 保持；新增显式选项（例如 `-L`）开启 LED 刷新，只由 `mu300-charge-mode`（u30air 专用脚本）传入：`mu300-keys -c -L -l 1500`。这样 Pro 的 `u30pro-charge-mode` 不传 `-L`，不会在 UMS9632 上突然调用 `/opt/mu300/bin/mu300-led`（该脚本在 Pro 的 `-c` 路径下是否有对应的灯语义未确认）。
- `SUBSYSTEM=extcon` 仅在给了 `-a` 时接受（把 `charge_event` 加一个布尔参数或在 `charge_wait` 内过滤），使 U30 Air 的事件集合与现在完全相同。

风险：中，因为涉及充电关机判定（误判会导致充电中关机或拔电后不关机）。Pro 的有效行为在传入 `-a` 时不变。测试：见 8；`platforms/ums9632/tests/test_charge_boot.py` 也需跟着检查。验证：U30 Air 实机充电开机 + 插拔 + Full 事件 LED；M3 若有同类充电路径则同验；UMS9632 只能离线编译测试，PD 硬复位是 Pro 实机现象，未验证。

## 8. `tests/test_charge_keys.py`

三方：祖先存在；根 +45/−2；Pro +54/−5。

根独有：`#include <sys/socket.h>` 与 `charger_recvfrom` shim（用 `ENOBUFS` 模拟丢事件、伪造的非内核发送方 `U` 被拒）；`refresh()`、`value()` 夹具；`events` 与 `lost` 模式；用例 `test_full_supply_event_refreshes_without_polling_or_non_kernel_events`（期望输出 `Charging, Full, Discharging`）。`72a3b21b`。

Pro 独有：`fixture_recvfrom`（以 `recv` 包装并补 `sockaddr_nl`）、`events` socketpair；`pd-recover` 与 `detach` 模式；`wait(value, mode, sink=None)`；4 个用例（PD power-good 间隙保持门、旧的只看 online 路径会误判、extcon 断开唤醒并关机、确认拔出与坏 Type-C 信号）。`459ac07f`。

冲突：
1. `recvfrom` shim 两份实现且名称不同：根的版本带「发送方 pid 判伪」逻辑（`L`/`U` 首字节约定），Pro 的版本只补地址；合并必须保留根的判伪语义，Pro 夹具复用它（发送方 pid 为 0）。
2. 夹具里 `charge_wait(...)` 调用点：参数个数不同，合并为新签名，`events`/`lost` 传 `refresh`，`pd-recover`/`detach` 传 `sink`。

推荐：把两边用例全部保留；`argv` 约定统一为 `online mode [aux]`（`aux` 对 `events/lost` 是状态文件，对 `pd-recover/detach` 是 sink 文件），由模式决定如何解释。同步新增一个用例，证明 u30air 路径下（不传 `-a`）收到 `SUBSYSTEM=extcon` 不会唤醒（对应 7 的 extcon 门）。验证：纯离线（需要在有编译器的主机上编译 `mu300-keys.c`，本次我没有运行任何构建）。

## 9. `tests/test_usb_management.py`

三方：祖先存在；根 +51/0；Pro +13/−2。

根独有（`dcf5dc40` 引入的 override 用例，另外 `8b7c9d85`/`0ae3a7ef` 的 env 默认值）：`env()` 里加 `MU300_USB_ROLE_LOCK`、`MU300_USB_LANE_STATE`、`MU300_USB_LANE_PARAM`（约 16–18 行）；约 422–468 行用例 `test_native_override_waits_for_data_readback_and_cancellation_replaces_policy`（u30air，检查 `usb_role_override`/`port_type`/`role_pending`）。

Pro 独有（`09d920f3`）：`call_usb` 增加 `**extra`；用例 `test_native_musb_gadget_reports_device_without_a_role_switch`（`MU300_USB_DEVICE=u30pro` 的 `get` 报 `device`，`generic` 报 `unavailable`）。

冲突：没有重叠行（git 视为双边修改，由内容标成 F 以随 2 同决）；语义依赖：Pro 用例要求合并后的 `device-usb` 在无 role 文件时 u30pro 能凭已绑定 gadget 报 `device`，而根 override 用例要求 u30air 路径不变。

推荐：并集；`call_usb` 采用 Pro 的 `**extra` 签名，`env()` 保留根的默认值。保留 `MU300_USB_DEVICE` 注入的显式机型选择，不让测试依赖宿主机的 `mu300-device`。验证：随 2 一起离线跑 `shell` 参数化的全部变体（`each_shell`）。

---

## 开放问题（均为「未确认」）

1. UMS9632 是否存在 `spool-7-5`/`slog_phy` 的 SIPC spool 字符设备及其静默问题（6）。
2. UMS9620 的出货镜像是否可能写入 `/etc/mu300/platform=u30pro`（4、5 的所有门依赖该文件不存在）；仓库只见到 Pro 的安装路径写它。
3. `card:` 字段与 `stop()` 清理在 UMS9620 前端和 U30 Air/M3 上的实际影响（4）。
4. U30 Pro/F50 Pro 的 `mu300-led battery` 在仅充电路径的灯语义（7，因此建议把 LED 刷新做成显式选项）。
5. `device.js` 随 2 一并合并的前端字段并集（`docs/REFACTOR-RECONCILE.zh-CN.md` 的同决项，本文未展开）。
6. `mobile-data` 与 `modemd` 两边相关 shell/ucode 测试文件的具体清单未逐个枚举。
