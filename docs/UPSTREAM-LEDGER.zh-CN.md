# 上游变更对照（台账）

本页由 `tools/upstream-triage.py render` 从 [`docs/upstream/ledger.json`](upstream/ledger.json) 生成，请改 JSON，不要直接改本页。
收纳上游更新的做法：先运行 `python3 tools/upstream-triage.py scan --repo <仓库>`，按路径关系逐项判断，再把结论写进 JSON 的 `items`，更新该仓库的水位，最后运行 `check` 和 `render`。

## 水位

每个上游已经复查到哪里。之后的提交、Release、PR 和 Issue 都还没有看过。

| 仓库 | 提交 | 复查日期 | Release | PR 到 | Issue 到 | 报告 |
| --- | --- | --- | --- | --- | --- | --- |
| [dikeckaan/mu300-linux](https://github.com/dikeckaan/mu300-linux) | [c488e1b55c](https://github.com/dikeckaan/mu300-linux/commit/c488e1b55c0d3188953ff84f6a76555df0a95ff0) | 2026-12-10 | v2026.12.09.1 | #572 | #572 | `work/upstream-review-1209/REPORT.zh-CN.md` |
| [kanoqwq/mu300-linux](https://github.com/kanoqwq/mu300-linux) | [aedb8e6cdb](https://github.com/kanoqwq/mu300-linux/commit/aedb8e6cdbd9f4db116a46115e9972af4ba811b1) | 2026-12-10 | — | #14 | — | `work/upstream-review-1209/REPORT.zh-CN.md` |
| [kanoqwq/u30pro_openwrt](https://github.com/kanoqwq/u30pro_openwrt) | [626f1aa97e](https://github.com/kanoqwq/u30pro_openwrt/commit/626f1aa97e32b7ea183d0680c9dee2633c54d4dd) | 2026-12-10 | build-tools-78cfdd3 | #7 | #9 | `work/upstream-review-1209/REPORT.zh-CN.md` |
| [kanoqwq/openwrt-tools](https://github.com/kanoqwq/openwrt-tools) | [117e6b716c](https://github.com/kanoqwq/openwrt-tools/commit/117e6b716c015f7a910f44e09885d2c30627b4f8) | 2026-12-10 | build-tools-e59c3f3 | #7 | #6 | `work/upstream-review-1209/REPORT.zh-CN.md` |

## 路径对照

关系的含义：

- **同源跟踪**（`same`）：文件从上游复制而来，上游改动要逐个跟进。
- **已改写**（`ported`）：我们改写过（例如 Go 引擎），上游改动要人工对照后移植。
- **各自设计**（`diverged`）：我们自己的设计，上游只作参考。
- **不适用**（`unused`）：本项目不用，例如上游的网页安装器。

同一仓库内按顺序匹配，取第一条匹配的规则。

### dikeckaan/mu300-linux

| 上游路径 | 本仓库 | 关系 | 说明 |
| --- | --- | --- | --- |
| `upstream/modules/*` | `upstream/modules/` | 同源跟踪 | 主线内核模块源码；2026-12-05 时 789 个文件里 732 个与我们相同，其余 43 个是我们的修正，跟进前逐个比较 |
| `upstream/patches/*` | `upstream/patches/` | 同源跟踪 | 主线内核补丁；32 个里 14 个相同，16 个我们没有 |
| `upstream/port/*` | `upstream/port/` | 同源跟踪 | 内核源码准备脚本；58 个里 30 个相同 |
| `upstream/parity/*` | — | 不适用 | 上游的内核对齐检查清单 |
| `upstream/keys/*` | — | 不适用 | 上游自己的签名密钥 |
| `upstream/*` | `upstream/` | 各自设计 | 构建入口和机型配置（mu300-mainline.config、build*.sh、make-bundle.sh）是我们自己的；stub、tools、debug、dts 目前与上游相同 |
| `kernel/patches/*` | `kernel/patches/` | 同源跟踪 | 5.4 厂商内核补丁；38 个里 17 个相同 |
| `kernel/*` | `kernel/` | 同源跟踪 | 5.4 内核构建脚本和配置 |
| `tools/storage.sh` | `installer/engine/internal/evidence/region.go`、`installer/engine/internal/probe/probe.go`、`installer/backend/mu300_region.py`、`docs/INSTALLER-MIGRATION.zh-CN.md` | 已改写 | 上游裸区域的起点、标签、查找顺序和 4K 盘的 GPT 头尾；一有变化就要复核 G9 迁移识别 |
| `tools/resume.*` | `installer/engine/internal/evidence/`、`docs/INSTALLER-MIGRATION.zh-CN.md` | 已改写 | 腾空间事务和区域开头的 MU300-PREPARED-V1 标记 |
| `tools/android-online-shrink.sh` | `installer/engine/internal/online/`、`installer/backend/online_shrink.py` | 已改写 | 在线缩容 userdata 的设备端 |
| `tools/f2fs-online/*` | `installer/engine/internal/online/` | 已改写 | 在线缩容的 F2FS 工具 |
| `tools/resize-last-partition.py` | `tools/resize-last-partition.py`、`installer/engine/internal/gpt/` | 已改写 | 改 GPT 最后一个分区；4K 盘按逻辑块写 |
| `boot/init` | `boot/init`、`installer/engine/internal/evidence/installation.go` | 各自设计 | Linux 槽的 init；is_mu300root()、find_root_offset() 等函数和 ramdisk 文件是迁移识别的特征 |
| `boot/*` | `boot/` | 同源跟踪 | 启动辅助文件 |
| `install.*` | `install.sh`、`install.ps1`、`install.cmd`、`installer/engine/` | 各自设计 | 上游安装入口；它决定迁移要认的布局、标记和 Android 侧文件。我们根目录的同名脚本来自旧分支，Fusion 用 Go 引擎 |
| `uninstall.*` | `uninstall.sh`、`uninstall.ps1`、`uninstall.cmd`、`installer/engine/internal/removal/`、`installer/docs/MU300-UPSTREAM-UNINSTALL.zh-CN.md` | 各自设计 | 上游卸载，迁移文档 3.3 节对照用 |
| `tools/android-*` | `tools/`、`installer/engine/internal/service/` | 各自设计 | 设备端安装脚本：标记文件、Android 侧路径、启动链同步、USB 模式 |
| `tools/usb-adb.*` | `installer/engine/internal/service/usb.go` | 各自设计 | 安装期间只开 adb（关 MTP） |
| `tools/answers.*` | `installer/engine/internal/questions/` | 各自设计 | 上游的答案文件；我们用 FUSION_ANS_* 变量 |
| `android/magisk/*` | `docs/INSTALLER-MIGRATION.zh-CN.md` | 各自设计 | Fusion 不装 Magisk 模块；上游模块 id 和 Android 侧路径决定 G9c 要清理什么 |
| `gui/*` | — | 不适用 | 上游 Python/Tk 图形安装器 |
| `site/*` | — | 不适用 | 上游网站和网页安装器 |
| `wiki/*` | — | 不适用 | 上游 wiki，可作资料 |
| `.github/*` | — | 不适用 | 上游 CI |
| `docs/superpowers/*` | — | 不适用 | 上游的 AI 工作说明 |
| `rootfs/panel/*` | — | 不适用 | 上游 Ubuntu 的面板 |
| `tests/web/*` | — | 不适用 | 网页安装器测试 |
| `tests/update-experiment/*` | — | 不适用 | 上游已取消的增量更新实验 |
| `openwrt/luci-app-mu300/*` | `openwrt/luci-app-mu300/` | 各自设计 | LuCI 面板；95 个文件里只有 1 个相同 |
| `openwrt/overlay/*` | `openwrt/overlay/` | 各自设计 | OpenWrt 叠加层；46 个里 7 个相同 |
| `openwrt/*` | `openwrt/` | 各自设计 | build-rootfs.sh、补丁和 luci-overlay |
| `rootfs/overlay/*` | `rootfs/overlay/`、`platforms/ums9632/rootfs/` | 各自设计 | 设备脚本（/opt/mu300）；147 个里 26 个相同 |
| `rootfs/*` | `rootfs/` | 各自设计 | — |
| `tools/display/*` | `tools/display/` | 同源跟踪 | — |
| `tools/gpu/*` | `tools/gpu/` | 同源跟踪 | — |
| `tools/logdw/*` | `tools/logdw/` | 同源跟踪 | — |
| `tools/bt-init/*` | `tools/bt-init/` | 同源跟踪 | — |
| `tools/mu300-peek/*` | `tools/mu300-peek/` | 同源跟踪 | — |
| `tools/vbc-profile/*` | `tools/vbc-profile/` | 同源跟踪 | — |
| `tools/*` | `tools/` | 各自设计 | 其余电脑端和构建工具 |
| `android-vendor/*` | `android-vendor/` | 同源跟踪 | 原厂 vendor 文件提取 |
| `i18n/*` | `i18n/` | 各自设计 | — |
| `stock/*` | `stock/` | 各自设计 | — |
| `arch/*` | `arch/` | 各自设计 | — |
| `tests/*` | `tests/` | 各自设计 | — |
| `docs/*` | `docs/` | 各自设计 | 上游 FINDINGS 的编号常被我们当证据引用 |
| `README.md` | `README.md` | 各自设计 | — |
| `LICENSE` | `LICENSE` | 同源跟踪 | — |
| `.git*` | — | 不适用 | — |
| `.imgbotconfig` | — | 不适用 | — |

### kanoqwq/mu300-linux

| 上游路径 | 本仓库 | 关系 | 说明 |
| --- | --- | --- | --- |
| `upstream/*` | `upstream/` | 同源跟踪 | Fusion 根目录的直接来源；主线内核源码几乎全同 |
| `kernel/*` | `kernel/` | 同源跟踪 | — |
| `openwrt/luci-app-unisoc-ota/*` | — | 不适用 | Fusion 的更新改用 tools/stage-fusion-update.py |
| `openwrt/*` | `openwrt/` | 同源跟踪 | luci-app-mu300 里 169 个文件有 41 个已被 Fusion 改过 |
| `rootfs/*` | `rootfs/` | 同源跟踪 | — |
| `boot/*` | `boot/` | 同源跟踪 | — |
| `desktop/*` | `desktop/`、`docs/INSTALLER-MIGRATION.zh-CN.md` | 同源跟踪 | 桌面安装路径将退役；A 类迁移识别依赖它生成的 boot（etc/mu300-desktop-root-mode） |
| `android/magisk/*` | `docs/INSTALLER-MIGRATION.zh-CN.md` | 各自设计 | Fusion 不再装 Magisk 模块；模块 id 决定迁移清理 |
| `installer` | `installer/` | 不适用 | 子模块指针；内容按 kanoqwq/openwrt-tools 跟踪 |
| `tools/*` | `tools/` | 同源跟踪 | — |
| `tests/*` | `tests/` | 同源跟踪 | 304 个里 116 个已被 Fusion 改过 |
| `docs/*` | `docs/` | 同源跟踪 | — |
| `android-vendor/*` | `android-vendor/` | 同源跟踪 | — |
| `stock/*` | `stock/` | 同源跟踪 | — |
| `arch/*` | `arch/` | 同源跟踪 | — |
| `i18n/*` | `i18n/` | 同源跟踪 | — |
| `install.*` | `install.sh`、`install.ps1`、`install.cmd` | 同源跟踪 | — |
| `uninstall.*` | `uninstall.sh`、`uninstall.ps1`、`uninstall.cmd` | 同源跟踪 | — |
| `.github/*` | `.github/` | 各自设计 | — |
| `*.md` | `README.md`、`AGENTS.md`、`CHANGELOG.md` | 各自设计 | — |
| `.git*` | — | 不适用 | — |
| `LICENSE` | `LICENSE` | 同源跟踪 | — |

### kanoqwq/u30pro_openwrt

| 上游路径 | 本仓库 | 关系 | 说明 |
| --- | --- | --- | --- |
| `devices/*` | `platforms/ums9632/devices/` | 同源跟踪 | U30 Pro / F50 Pro 机型文件；634 个里 590 个相同 |
| `desktop/*` | `platforms/ums9632/desktop/`、`desktop/` | 各自设计 | Pro 的桌面安装辅助 |
| `openwrt/luci-app-unisoc-ota/*` | — | 不适用 | Fusion 的更新改用 tools/stage-fusion-update.py |
| `openwrt/luci-app-mu300/*` | `openwrt/luci-app-mu300/` | 同源跟踪 | 与 MU300 共用的 LuCI 面板 |
| `openwrt/overlay/*` | `openwrt/overlay/` | 同源跟踪 | 与 MU300 共用 |
| `openwrt/tests/*` | `openwrt/tests/` | 同源跟踪 | — |
| `openwrt/*` | `platforms/ums9632/openwrt/`、`openwrt/` | 各自设计 | Pro 的 rootfs 构建 |
| `rootfs/*` | `rootfs/`、`platforms/ums9632/rootfs/` | 同源跟踪 | — |
| `tools/*` | `platforms/ums9632/tools/`、`tools/` | 各自设计 | — |
| `tests/*` | `platforms/ums9632/tests/`、`tests/` | 各自设计 | — |
| `docs/*` | `docs/`、`platforms/ums9632/docs/` | 同源跟踪 | — |
| `upstream/*` | `upstream/` | 同源跟踪 | — |
| `kernel/*` | `kernel/` | 同源跟踪 | — |
| `boot/*` | `boot/` | 同源跟踪 | — |
| `android-vendor/*` | `android-vendor/` | 同源跟踪 | — |
| `stock/*` | `stock/` | 同源跟踪 | — |
| `arch/*` | `arch/` | 同源跟踪 | — |
| `i18n/*` | `i18n/` | 同源跟踪 | — |
| `android/magisk/*` | `docs/INSTALLER-MIGRATION.zh-CN.md` | 各自设计 | Fusion 不再装 Magisk 模块 |
| `installer` | `installer/` | 不适用 | 子模块指针；内容按 kanoqwq/openwrt-tools 跟踪 |
| `install.*` | `install.sh`、`install.ps1`、`install.cmd` | 同源跟踪 | — |
| `uninstall.*` | `uninstall.sh`、`uninstall.ps1`、`uninstall.cmd` | 同源跟踪 | — |
| `.github/*` | `.github/` | 各自设计 | — |
| `*.md` | `README.md`、`AGENTS.md`、`CHANGELOG.md`、`platforms/ums9632/` | 各自设计 | — |
| `.git*` | — | 不适用 | — |
| `LICENSE` | `LICENSE` | 同源跟踪 | — |

### kanoqwq/openwrt-tools

| 上游路径 | 本仓库 | 关系 | 说明 |
| --- | --- | --- | --- |
| `backend/*` | `installer/backend/`、`installer/engine/` | 已改写 | Fusion 的实现是 Go 引擎；Python 后端保留作参考和一致性测试（installer/conformance） |
| `device/*` | `installer/device/` | 同源跟踪 | — |
| `ota-native/*` | `installer/ota-native/` | 同源跟踪 | — |
| `runtime/luci-app-unisoc-ota/*` | — | 不适用 | Fusion 的更新改用 tools/stage-fusion-update.py |
| `runtime/*` | `installer/runtime/` | 同源跟踪 | — |
| `mobile/*` | — | 不适用 | Fusion 的 installer/ 不含移动端 App |
| `ui/*` | `installer/engine/internal/gui/` | 各自设计 | R3 用 Gio 原生图形界面（G7）；React/Tauri 界面在 G4 删除，只保留署名（gui.Credits） |
| `docs/*` | `installer/docs/` | 同源跟踪 | — |
| `tests/*` | `installer/tests/` | 各自设计 | — |
| `screenshots/*` | `installer/screenshots/` | 同源跟踪 | — |
| `tools/*` | `installer/tools/` | 各自设计 | — |
| `.github/*` | `.github/workflows/` | 各自设计 | 安装器的 CI 在仓库根目录：engine.yml、gui-native.yml、installer-backend.yml（G4） |
| `*.md` | `installer/` | 各自设计 | PROTOCOL、GUIDE、VERIFICATION 等说明 |
| `*.py` | `installer/`、`tools/fusion-build.py`、`tools/fusion-release.py` | 各自设计 | 构建和发布入口；Fusion 用 tools/fusion-*.py |
| `*.json` | `installer/` | 各自设计 | platform-tools 等清单 |
| `*.txt` | `installer/` | 各自设计 | — |
| `.git*` | `installer/` | 各自设计 | — |
| `LICENSE` | `installer/LICENSE` | 同源跟踪 | — |

## 条目

按结论分组，待决定和观察排在前面。

共 220 条：待决定 18, 观察 26, 改写后采用 32, 直接采用 12, 不采用 132。

### 待决定（`pending`）

| 仓库 | 类型 | 引用 | 标题 | 本仓库 | 阶段 | 理由 |
| --- | --- | --- | --- | --- | --- | --- |
| dikeckaan/mu300-linux | PR | [#426](https://github.com/dikeckaan/mu300-linux/pull/426) | Mainline parity: the SoC's TRNG (rng@e0000) gives /dev/hwrng | — | — | 可采纳：SoC 的硬件随机数（/dev/hwrng）；小，无副作用 |
| dikeckaan/mu300-linux | PR | [#427](https://github.com/dikeckaan/mu300-linux/pull/427) | Mainline parity: the SoC's ID registers and model (sprd_soc_id, sprd_manufacturer_model) | — | — | 可采纳：SoC 型号和 ID 寄存器（sprd_soc_id）；只读 |
| dikeckaan/mu300-linux | PR | [#441](https://github.com/dikeckaan/mu300-linux/pull/441) | Mainline parity: ZTE card holder detection, board state and the U30 Air's SAR sensor | — | — | 待评估：中兴卡托检测、板状态和 U30 Air 的 SAR 传感器；SAR 关系到原厂靠近人体时降发射功率，要先弄清原厂谁读它 |
| dikeckaan/mu300-linux | PR | [#443](https://github.com/dikeckaan/mu300-linux/pull/443) | Mainline parity: CPU hotplug cooling (thermal-cpu-0/1/2) | — | — | 建议采纳：原厂的 CPU 关核降温（thermal-cpu-0/1/2）；我们只有降频和用户态 thermal-guard；要上机测温度 |
| dikeckaan/mu300-linux | PR | [#444](https://github.com/dikeckaan/mu300-linux/pull/444) | Mainline parity: UMP9621/UMP9622 PMICs, tsensor zones, efuse, vibrator, 7 s reset, PMIC syscons | — | — | 待评估：第二、三块 PMIC（UMP9621/9622）、温度传感器、eFuse、振动、7 秒复位、PMIC syscon；7 秒复位会写 PMIC 寄存器，要对照原厂值 |
| dikeckaan/mu300-linux | PR | [#445](https://github.com/dikeckaan/mu300-linux/pull/445) | Mainline parity: Type-C port, partner, extcon and BC1.2 by default (sc27xx_typec, sprd_bc1p2) | `upstream/mu300-mainline.config` | — | 待评估：Type-C 端口、对端、extcon 和 BC1.2 默认开；我们已有 TYPEC_SC27XX_UMP9620 和 kano 的 BC1.2，要逐项对照 |
| dikeckaan/mu300-linux | PR | [#532](https://github.com/dikeckaan/mu300-linux/pull/532) | Security: NFC/2FA login protection and the reset pin (U30 Air, V50) | — | — | 可选功能，约 6.8k 行：NFC 轻触登录、二次验证和复位 PIN，新增免密登录入口，需要单独的安全设计评审 |
| dikeckaan/mu300-linux | PR | [#546](https://github.com/dikeckaan/mu300-linux/pull/546) | F50: USB 3 devices in host mode work in both plug orientations (lanes follow the Type-C CC pin) | `upstream/port/drivers/usb/phy/phy-sprd-ums9620-ssphy.c` | — | 默认只对 F50 生效；我们没有 F50 实机，上游在 F50 上测过；要和我们 ssphy.c 的差异手工合并。合并后的问题见 #54 在 2026-12-09 的评论（冷启动方向判错，只到 480M）；等上游修正后再合。2026-12-10 复查：上游合并后没有新的修正，#54 上 F50 用户报告的冷启动方向判断错误仍在；第 3 批不带 |
| dikeckaan/mu300-linux | Issue | [#54](https://github.com/dikeckaan/mu300-linux/issues/54) | OpenWrt, it is limited to USB 2.0 (480 Mbps) | `af6acce2`、`2059b638` | — | 上游以 #546 关闭（只对 F50）；见 #546。2026-12-09 F50 用户在 v2026.12.08.3 / 6.18.67 上报告 #546 的方向判断有误：每次冷启动都判成 flipped，只到 480M，热插拔后才到 5000M |
| dikeckaan/mu300-linux | Issue | [#459](https://github.com/dikeckaan/mu300-linux/issues/459) | U30 Air: USB host mode breaks charging after reboot; peripheral detection fails after hot-unplug charger | — | — | 能修：我们有 U30 Air，可复现“主机模式重启后不充电”“热拔充电器后外设识别不到”；见 docs/USB3-ROLE-SYNC-PLAN-20261112.zh-CN.md，BC1.2 的主机切换已有 e4d80b5b。2026-12-10：上游仍开着，打算在主机模式下加 VBUS 监视，按充电器插拔开关升压；Fusion 也还没有 |
| kanoqwq/mu300-linux | PR | [#1](https://github.com/kanoqwq/mu300-linux/pull/1) | fix(v50): 可选的启动前内置 SIM1 路由修正与失败保护 | — | — | 草稿，只适用于确认过的特定 V50 板型，缺少整理后版本的实机证据。2026-12-09：我们没有 V50 实机 |
| kanoqwq/mu300-linux | PR | [#7](https://github.com/kanoqwq/mu300-linux/pull/7) | Bring back "Lock Linux" on the F50 home page | — | — | 锁定 Linux 会改变自动回 Android 的约定（默认 5 次回退），待实机；迁移侧已有规则：锁定的设备先手动切回 Android。2026-12-09：没有 F50 实机；关掉自动回退要你决定 |
| kanoqwq/u30pro_openwrt | 提交 | [32a943ab8a](https://github.com/kanoqwq/u30pro_openwrt/commit/32a943ab8a714c02d48b05a4804983dd0deae041) | fix(pro): persist runtime NV notifications by default | `platforms/ums9632/devices/u30pro/overlay/etc/init.d/mu300-vendor` | Pro 实机 | A2：对齐原厂，改成默认写回；先做一次 Pro 实机轮次（nr_runtimenv1/2 前后哈希、拔电重启、核对双副本），在那之前保持关。用户 2026-12-05 按复查建议决定 |
| kanoqwq/u30pro_openwrt | 提交 | [626f1aa97e](https://github.com/kanoqwq/u30pro_openwrt/commit/626f1aa97e32b7ea183d0680c9dee2633c54d4dd) | fix(pro): coalesce Wi-Fi wakes and drain native modem logs | `platforms/ums9632/tools/u30pro-package.py` | — | Pro 双路 CP 日志排空：kano 从 U30 Pro 原厂 vendor_boot 设备树确认有 slog_nr、slog_phy 两路非循环 spool，Linux 下无人读；只确认了“没有读者”，没有测出会卡死基带。我们的 Pro 包更进一步：u30pro-package.py 的服务清单里根本没有 mu300-modem-log，两路都没人读（modem-log-drain 注释里“u30pro 只读 spool-5-5”在 Pro 包上并不成立）。待 Pro 实测轮次决定；ucode whole() 和 Wi-Fi 唤醒合并同上。唤醒合并已随 58c1ccda 进入共享代码；Pro 屏幕亮屏/解锁唤醒和 Pro 日志排空仍待定。2026-12-10：traffic-screen.uc 的 whole() 修复随 14327686 带上；亮屏唤醒 Wi-Fi 未采用，仍待决定 |
| kanoqwq/u30pro_openwrt | 提交 | [e2f4972836](https://github.com/kanoqwq/u30pro_openwrt/commit/e2f497283681290b6e859b594160c64c403aed09) | fix(pro): restore Wi-Fi sleep deadlines and preserve game scores | — | — | Wi-Fi 休眠定时器修复（同 2160662c）和游戏分数保留，随各自功能。定时器修复已随 58c1ccda 进入共享代码；Pro 启用休眠前还要屏幕唤醒；游戏分数随小游戏 |
| kanoqwq/u30pro_openwrt | Issue | [#4](https://github.com/kanoqwq/u30pro_openwrt/issues/4) | [MU5358] U30ProV1.0.0B24 初装兼容性、ADB 与恢复方式 | — | — | 分诊优先级高，未见 B24 的 USB 调试流程或恢复说明 |
| kanoqwq/u30pro_openwrt | Issue | [#8](https://github.com/kanoqwq/u30pro_openwrt/issues/8) | [U30 Pro] AIC8800 SDIO 总线挂死：AP 仍在广播但无法关联，需重启 Wi-Fi 才恢复 | `platforms/ums9632/devices/u30pro/native/kernel/ums9632/overlay/drivers/unisoc_platform/aic8800/` | R3 | 2026-11-30 新开：bus_if stopped 后 16 分钟不自愈，关开 Wi-Fi 才恢复；我们的 Pro 也用 aic8800_fdrv SDIO。没有 Pro 实机；出错后自动重启 Wi-Fi 属于掩盖症状（AGENTS.md），要先对照原厂怎么恢复 |
| kanoqwq/u30pro_openwrt | Issue | [#9](https://github.com/kanoqwq/u30pro_openwrt/issues/9) | MU5353 版支持吗？ | — | — | 2026-12-04 新开的机型询问，正文为空；没有设备资料前不处理 |

### 观察（`watch`）

| 仓库 | 类型 | 引用 | 标题 | 本仓库 | 阶段 | 理由 |
| --- | --- | --- | --- | --- | --- | --- |
| dikeckaan/mu300-linux | 提交 | [29b4c81a64](https://github.com/dikeckaan/mu300-linux/commit/29b4c81a6461470054977b6f3361673d12c2e9e9) | Disable the U30 Air firmware SAE offload in every layer: WPA2-PSK only (FINDINGS 80, 163) | — | — | 用户 2026-12-06 决定保留 WPA3（“原厂就是这样，我们保留就好了”）：原厂展锐 Android 的 hostapd 用同一条固件密钥交接，我们的实现由它移植并多了唯一记录、长度、SAE+PMF 检查；上游关于 PMK 来源的疑问未证实也未排除（PR #237、#257 已关闭），默认仍是 WPA2-PSK。此前 10-18 已决定在找到可信的密钥通道之前不改认证策略 |
| dikeckaan/mu300-linux | 提交 | [3429264f36](https://github.com/dikeckaan/mu300-linux/commit/3429264f36381b7910c9653e719cbfdde3139dd9) | Online shrink on a board: 64-bit byte offsets in Android's sh, a settled device after the restart, gib for a resume | `installer/engine/internal/service/online.go` | G5 | 我们的偏移在电脑上算，不受 mksh 32 位运算影响；重启后“连续 6 次检查才算稳定”这一点在 G5 实机上观察，有掉线再对齐 |
| dikeckaan/mu300-linux | 提交 | [3435100dc3](https://github.com/dikeckaan/mu300-linux/commit/3435100dc3e457d471c6450666285f404efd710c) | sprd_wlan_combo: WoWLAN "any" by default, so a system sleep leaves the interfaces open | — | — | 连同上游的休眠和功耗策略系列，需要单独做端到端的系统休眠评估后再定 |
| dikeckaan/mu300-linux | 提交 | [4c47e53eec](https://github.com/dikeckaan/mu300-linux/commit/4c47e53eecc2b8501bf1b695bb4597250df5d17f) | mu300_thermal: a trend step_wise can throttle by; thermal-guard backstop; stress stops at 95 C (FINDINGS 166) | — | — | 新的温控数值策略，没有各板原厂对照证据，按硬件修复原则暂不采用 |
| dikeckaan/mu300-linux | 提交 | [6d2796e6aa](https://github.com/dikeckaan/mu300-linux/commit/6d2796e6aaf37ca80c27918864628be63011ae15) | IPA, WCN and Wi-Fi TX lines at debug level (5.4 patches and mainline); OpenWrt's logd 1 MiB (FINDINGS 191) | — | — | 需要先区分正常的频繁日志和真实的传输失败，不能把我们的发送路径日志整体压成 debug |
| dikeckaan/mu300-linux | PR | [#458](https://github.com/dikeckaan/mu300-linux/pull/458) | Guard existing TCP ADB installer sessions and reconnects | — | — | 我们提交的 PR；上游未合并；作者的回复由单独会话处理。2026-12-09 晚：U30 Air 上实测通过（含只有 Wi-Fi 时推送中途断网），已回复，可合并，等审核 |
| dikeckaan/mu300-linux | PR | [#460](https://github.com/dikeckaan/mu300-linux/pull/460) | sim: add SIM2 NR locks with model defaults and experimental F50/V50 support | — | — | 我们提交的 PR；上游未合并，作者要求先合并 main；由单独会话处理。2026-12-09 晚：U30 Air（W26.25.1）实测通过，已回复，可合并，等审核 |
| dikeckaan/mu300-linux | PR | [#512](https://github.com/dikeckaan/mu300-linux/pull/512) | openwrt: spread network RX softirqs to the big cores | — | R3 之后 | 上游关闭，由 #540 取代。H4 仍有效：不原样合并；先读原厂的 RPS 和中断亲和设置作依据，要做就用事件驱动加 ucode。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | PR | [#540](https://github.com/dikeckaan/mu300-linux/pull/540) | OpenWrt: network RX on the fast cores (finishes #512) | — | — | H4（用户 2026-12-05）：不原样合并；先读原厂的 RPS 和中断亲和设置作依据，要做就用事件驱动加 ucode，并做吞吐和功耗的实机对比 |
| dikeckaan/mu300-linux | Issue | [#134](https://github.com/dikeckaan/mu300-linux/issues/134) | [F50 B13] v2026.10.18 / 7.2.9 trial returns to Android; LK boot verification returns 0x3 | — | — | 上游未修就关闭（not planned）。F50 B13 上 LK 校验启动镜像失败回 Android；我们的安装器运行 android-bootchain.sh check，锁定的 bootloader 提前拒绝；没有 F50 B13 实机 |
| dikeckaan/mu300-linux | Issue | [#351](https://github.com/dikeckaan/mu300-linux/issues/351) | 刷openwrt的WiFi功率、信号信息不显示 | — | — | 上游未修就关闭（not planned）。复核：我们的驱动在热点模式同样拿不到发射功率和单个客户端的信号（get_station 对 AP 只回空），固件没有对应数据；找到固件命令再做 |
| dikeckaan/mu300-linux | Issue | [#461](https://github.com/dikeckaan/mu300-linux/issues/461) | USB charging is slow | — | — | 只有分析文档（U30AIR-CHARGE-AUDIT-20261108 等）；以原厂充电行为为准。2026-12-09：已有 BC1.2 检测（kano b4748534、e4d80b5b），普通充电头不再卡 500 mA；下一轮用 5 V 普通充电头实测一次。2026-12-10：上游按 BC1.2 已修关闭（普通充电头应显示 DCP、2000000）；下一轮仍用 5 V 普通充电头实测一次 |
| dikeckaan/mu300-linux | Issue | [#491](https://github.com/dikeckaan/mu300-linux/issues/491) | U30 Air: saved "boot on SIM2" preference reverts to SIM1 after a charger boot | `rootfs/overlay/opt/mu300/bin/mu300-charge-mode`、`rootfs/overlay/opt/mu300/bin/mu300-modem-coldboot` | G5 | H3：不适用于 Fusion（没有 sim-pending 路径），G5 的 U30 Air 轮次加“关机→插电→开机”的 SIM2 用例。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | Issue | [#495](https://github.com/dikeckaan/mu300-linux/issues/495) | OpenWrt: no mobile data on IPv6-only carriers (464XLAT) | `4d39705f`、`rootfs/overlay/opt/mu300/lib/pdp-address.sh`、`rootfs/overlay/opt/mu300/bin/mobile-data`、`openwrt/overlay/lib/netifd/proto/mu300cell.sh`、`tests/test_pdp_ipv6.py`、`tests/test_cellular_mobility.py` | — | X1（2026-12-06）：纯 IPv6 承载 11-14 起可用，掉线检测也认它；CLAT/464XLAT 要加 tayga，只有 464XLAT 运营商能测，国内三家都是双栈，R3 不做，继续观察。2026-12-09 复核：mobile-data 接受只有 IPv6 的承载，监视也不误判；CLAT 需要 nat46 内核模块或用户态 tayga。2026-12-10：上游 #571（未合并）移植了只有 IPv6 承载的拨号部分，可采用，待用户定批次。2026-12-10：上游以 #571 合并修复后仍开着（等 CLAT）。我们的只有 IPv6 承载早已可用，#571 里缺的部分已随 4d39705f 采用；CLAT/464XLAT 仍未做，继续观察 |
| dikeckaan/mu300-linux | Issue | [#496](https://github.com/dikeckaan/mu300-linux/issues/496) | 5G TX: TLS bad_record_mac when two skbs go to the IPA back to back | — | G5 | H2：不采用延时补丁；G5 在 U30 Air 上按 5G SA 和 LTE 复现并对照原厂 Android。用户 2026-12-05 按复查建议决定。2026-12-09：上游认为 #534（我们已有等价的 kano c0185f41）可能修了它；SwordZT 在 U30 Air 的 5G SA n41 上也遇到，可在 U30 Air 上按 183/184 字节 TLS 测试复现。2026-12-10：上游以 #557 关闭（我们已有等价的 kano c0185f41）；G5 在 U30 Air 上按 183/184 字节 TLS 测试复核 |
| dikeckaan/mu300-linux | Issue | [#498](https://github.com/dikeckaan/mu300-linux/issues/498) | SIPA receive ring overflow on the downlink endpoint stalls the downlink | — | — | X1（2026-12-06）仍有效：G5 长时间运行时统计 sipa overflow 和断流次数。2026-12-09：上游以 #557 关闭；我们已有等价的 kano c0185f41 |
| dikeckaan/mu300-linux | Issue | [#510](https://github.com/dikeckaan/mu300-linux/issues/510) | U30 Air: a charger-started boot brings the access point back up | `a1eb65f2`、`3cd8f97b` | G5 | 可能已处理；G5 的充电启动用例顺带确认热点不会被拉起。2026-12-09：上游以 #517 改他们自己的 mu300-hw 等脚本后关闭；我们的充电开机门见 #516 |
| kanoqwq/mu300-linux | PR | [#3](https://github.com/kanoqwq/mu300-linux/pull/3) | openwrt: record built-in nft socket and TPROXY capabilities | — | — | 我们提交的 PR；上游未合并 |
| kanoqwq/mu300-linux | PR | [#4](https://github.com/kanoqwq/mu300-linux/pull/4) | mu300: recognize M3 MU5352 on the U30 Air hardware path | — | — | 已用现有实现；运行时的 M3 标签和 NFC 差异待验证 |
| kanoqwq/mu300-linux | PR | [#9](https://github.com/kanoqwq/mu300-linux/pull/9) | fix(wifi): send unicast IPv6 to stations without a DHCPv4 exchange | — | — | 我们提交的 PR（已关闭）；作者回复由单独会话跟进 |
| kanoqwq/mu300-linux | PR | [#10](https://github.com/kanoqwq/mu300-linux/pull/10) | fix(sms): keep emoji intact in SMS and USSD text | — | — | 我们提交的 PR（未合并）；作者回复由单独会话跟进 |
| kanoqwq/mu300-linux | PR | [#11](https://github.com/kanoqwq/mu300-linux/pull/11) | fix(wifi): give the U30 Air's Wi-Fi firmware its regulatory domain after power-on | — | — | 我们提交的 PR（未合并）；作者回复由单独会话跟进 |
| kanoqwq/mu300-linux | PR | [#12](https://github.com/kanoqwq/mu300-linux/pull/12) | fix(bluetooth): treat a requester that leaves before its reply as normal | — | — | 我们提交的 PR（未合并）；作者回复由单独会话跟进 |
| kanoqwq/mu300-linux | PR | [#13](https://github.com/kanoqwq/mu300-linux/pull/13) | fix(v50): start the modem even when the saved SIM route cannot be applied | — | — | 我们提交的 PR（未合并）；作者回复由单独会话跟进 |
| kanoqwq/mu300-linux | PR | [#14](https://github.com/kanoqwq/mu300-linux/pull/14) | fix(ucode): validate anchored patterns against the whole value | — | — | 我们提交的 PR（未合并）；作者回复由单独会话跟进 |
| kanoqwq/u30pro_openwrt | PR | [#1](https://github.com/kanoqwq/u30pro_openwrt/pull/1) | openwrt: record built-in nft socket and TPROXY capabilities | — | — | 我们提交的 PR；上游未合并 |

### 改写后采用（`adapted`）

| 仓库 | 类型 | 引用 | 标题 | 本仓库 | 阶段 | 理由 |
| --- | --- | --- | --- | --- | --- | --- |
| dikeckaan/mu300-linux | 提交 | [5a21c6667c](https://github.com/dikeckaan/mu300-linux/commit/5a21c6667c3536039c9142dc3a95794167850478) | openwrt: add opt-in U30 Air firmware SAE integration and SDK recipe | `upstream/modules/sprd_wlan_combo/common/cfg80211.c`、`upstream/modules/sprd_wlan_combo/sc2355/vendor.c`、`upstream/modules/sprd_wlan_combo/sc2355/cmdevt.c`、`upstream/modules/sprd_wlan_combo/sc2355/pcie.c`、`upstream/modules/sprd_wlan_combo/sc2355/sdio.c`、`tests/test_wifi_credential_logs.py` | — | 只取 vendor.c 删除密码日志的部分（5f9a199a）；上游关闭软 AP SAE 不采用，WPA3 按 2026-12-06 的决定保留原厂固件 SAE |
| dikeckaan/mu300-linux | 提交 | [c3519e829e](https://github.com/dikeckaan/mu300-linux/commit/c3519e829ee29fd091a3566fd20240142d220fb5) | Online shrink with #473: adb alone again after the restart; a resumed run takes the transaction's region only | `installer/engine/internal/evidence/region.go`、`installer/engine/internal/probe/probe.go` | G9b-4 | M2：计算起点处的上游区域盖住旧固定偏移时，那里的残留头不算第二个候选，记进证明的 leftover_header（D62）。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | PR | [#361](https://github.com/dikeckaan/mu300-linux/pull/361) | Band locks: say when a lock is refused; a modem ERROR is not saved as applied (#356) | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock-apply.sh`、`tests/test_lock_jobs.py`、`docs/BAND-LOCK-ACK-20261015.zh-CN.md` | — | 与 #387、#394、#430 一起改写：读回整张表也算自动；模块一个都不支持的频段列表要拒绝，不能写成自动；模块回 ERROR 不能当作已生效。2026-12-09 复核：已有部分——模块回 ERROR 不保存（lock-apply.sh write_band_setting 要求最后一行 OK）、不支持的频段拒绝（validate_apply）。缺的是按板卡和基带固件选 LTE 表：我们所有机型都用 F50 的 9 个频段，上游实测 U30 Air W25.30.2 有 19 个、W25.13.5 有 8 个（没有 B38）；我们的 U30 Air 是 W25.03.2，还没有测过。还缺“读回整张表显示为自动”。等 U30 Air 空出来只读查一次 AT+SPLBAND=0 再改。2026-12-10 已改写采用（32d16ecc）：按板卡和基带固件选 LTE 表，读回包含整张表即显示为自动，表固定写在代码里不从读回学习。本机 U30 Air 其实是 W26.25.1（AT+CGMR，06-15-2026 编译），不是 W25.03.2；经用户同意清空一次掩码后两个卡槽都读回 0,450,0,149,0，完整表是 8 个频段（无 B38），面板原先把自动显示成“已锁 8 个”。上游对未测过的 U30 Air 固件默认用 W25.30.2 的 19 频段表，不采用：W26.25.1 就是反例；我们给未测固件所有已测 U30 Air 固件共有的 8 个频段。V50 和 Pro 仍用 F50 表。2026-12-10 用户决定改为开机检测（897620e1）：早期重放时射频还关着，清空掩码读回本机固件的完整表，再写回原掩码，每个机型加基带固件只做一次，记录优先于内置表；作者署名见 CONTRIBUTORS.md |
| dikeckaan/mu300-linux | PR | [#387](https://github.com/dikeckaan/mu300-linux/pull/387) | LTE band locks: the U30 Air's W25.13.5 table is 0,450,0,149,0 | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock-apply.sh`、`tests/test_lock_jobs.py`、`docs/BAND-LOCK-ACK-20261015.zh-CN.md` | — | 建议改写：我们的锁频（kano 实现）把 1,3,5,8,34,38,39,40,41 当“自动”；不带 B38 的基带（如 W25.13.5）清除后读回 0,450,0,149,0，会显示成锁了 8 个频段，恢复自动的校验也不对。先在 U30 Air（W25.03.2）只读查一次 AT+SPLBAND=0。2026-12-09 复核：已有部分——模块回 ERROR 不保存（lock-apply.sh write_band_setting 要求最后一行 OK）、不支持的频段拒绝（validate_apply）。缺的是按板卡和基带固件选 LTE 表：我们所有机型都用 F50 的 9 个频段，上游实测 U30 Air W25.30.2 有 19 个、W25.13.5 有 8 个（没有 B38）；我们的 U30 Air 是 W25.03.2，还没有测过。还缺“读回整张表显示为自动”。等 U30 Air 空出来只读查一次 AT+SPLBAND=0 再改。2026-12-10 已改写采用（32d16ecc）：按板卡和基带固件选 LTE 表，读回包含整张表即显示为自动，表固定写在代码里不从读回学习。本机 U30 Air 其实是 W26.25.1（AT+CGMR，06-15-2026 编译），不是 W25.03.2；经用户同意清空一次掩码后两个卡槽都读回 0,450,0,149,0，完整表是 8 个频段（无 B38），面板原先把自动显示成“已锁 8 个”。上游对未测过的 U30 Air 固件默认用 W25.30.2 的 19 频段表，不采用：W26.25.1 就是反例；我们给未测固件所有已测 U30 Air 固件共有的 8 个频段。V50 和 Pro 仍用 F50 表。2026-12-10 用户决定改为开机检测（897620e1）：早期重放时射频还关着，清空掩码读回本机固件的完整表，再写回原掩码，每个机型加基带固件只做一次，记录优先于内置表；作者署名见 CONTRIBUTORS.md |
| dikeckaan/mu300-linux | PR | [#394](https://github.com/dikeckaan/mu300-linux/pull/394) | LTE band locks: each board's own LTE table; automatic reads as nothing locked | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock-apply.sh`、`tests/test_lock_jobs.py`、`docs/BAND-LOCK-ACK-20261015.zh-CN.md` | — | 见 #361：每个板子用自己的 LTE 表，读回空或整张表都算自动。2026-12-09 复核：已有部分——模块回 ERROR 不保存（lock-apply.sh write_band_setting 要求最后一行 OK）、不支持的频段拒绝（validate_apply）。缺的是按板卡和基带固件选 LTE 表：我们所有机型都用 F50 的 9 个频段，上游实测 U30 Air W25.30.2 有 19 个、W25.13.5 有 8 个（没有 B38）；我们的 U30 Air 是 W25.03.2，还没有测过。还缺“读回整张表显示为自动”。等 U30 Air 空出来只读查一次 AT+SPLBAND=0 再改。2026-12-10 已改写采用（32d16ecc）：按板卡和基带固件选 LTE 表，读回包含整张表即显示为自动，表固定写在代码里不从读回学习。本机 U30 Air 其实是 W26.25.1（AT+CGMR，06-15-2026 编译），不是 W25.03.2；经用户同意清空一次掩码后两个卡槽都读回 0,450,0,149,0，完整表是 8 个频段（无 B38），面板原先把自动显示成“已锁 8 个”。上游对未测过的 U30 Air 固件默认用 W25.30.2 的 19 频段表，不采用：W26.25.1 就是反例；我们给未测固件所有已测 U30 Air 固件共有的 8 个频段。V50 和 Pro 仍用 F50 表。2026-12-10 用户决定改为开机检测（897620e1）：早期重放时射频还关着，清空掩码读回本机固件的完整表，再写回原掩码，每个机型加基带固件只做一次，记录优先于内置表；作者署名见 CONTRIBUTORS.md |
| dikeckaan/mu300-linux | PR | [#430](https://github.com/dikeckaan/mu300-linux/pull/430) | LTE locks: the U30 Air W25.13.5 table (finishes #387 by Sheldontao) | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock-apply.sh`、`tests/test_lock_jobs.py`、`docs/BAND-LOCK-ACK-20261015.zh-CN.md` | — | 见 #361：上游采纳了 #387 的 W25.13.5 表。2026-12-09 复核：已有部分——模块回 ERROR 不保存（lock-apply.sh write_band_setting 要求最后一行 OK）、不支持的频段拒绝（validate_apply）。缺的是按板卡和基带固件选 LTE 表：我们所有机型都用 F50 的 9 个频段，上游实测 U30 Air W25.30.2 有 19 个、W25.13.5 有 8 个（没有 B38）；我们的 U30 Air 是 W25.03.2，还没有测过。还缺“读回整张表显示为自动”。等 U30 Air 空出来只读查一次 AT+SPLBAND=0 再改。2026-12-10 已改写采用（32d16ecc）：按板卡和基带固件选 LTE 表，读回包含整张表即显示为自动，表固定写在代码里不从读回学习。本机 U30 Air 其实是 W26.25.1（AT+CGMR，06-15-2026 编译），不是 W25.03.2；经用户同意清空一次掩码后两个卡槽都读回 0,450,0,149,0，完整表是 8 个频段（无 B38），面板原先把自动显示成“已锁 8 个”。上游对未测过的 U30 Air 固件默认用 W25.30.2 的 19 频段表，不采用：W26.25.1 就是反例；我们给未测固件所有已测 U30 Air 固件共有的 8 个频段。V50 和 Pro 仍用 F50 表。2026-12-10 用户决定改为开机检测（897620e1）：早期重放时射频还关着，清空掩码读回本机固件的完整表，再写回原掩码，每个机型加基带固件只做一次，记录优先于内置表；作者署名见 CONTRIBUTORS.md |
| dikeckaan/mu300-linux | PR | [#446](https://github.com/dikeckaan/mu300-linux/pull/446) | Mainline parity: U30 Air charge policy (expired mode) and battery cooling device | `a7d2c509`、`upstream/port/drivers/power/supply/charger_policy_service.c`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/charge.uc` | — | 建议采纳（重要）：原厂长时间插电保护（插电 16 小时后电量保持在 70–90%，低温不停）和电池降温设备；我们的文档早把它列为待补缺口，上游已在 U30 Air 上测过；要和我们的 charge.uc（用户限充、手动暂停）协调谁暂停谁恢复。2026-12-10 第 3 批（a7d2c509，Co-authored-by dikeckaan）：只移植长时间插电保护驱动（和冷却设备），其余对齐驱动不带；加 host_policy，用户限充、手动暂停、充满一次接管充电器时原厂模式让开，交回在 charge.uc 最后一次写之后。驱动状态机用主机 C 编译器测试。实机待下一轮（可用 timeout_seconds 缩短）。U30 Air 实测：timeout_seconds 临时 60 时进入到期模式、100% 暂停充电；charge pause/resume 交接按设计；设置复原 |
| dikeckaan/mu300-linux | PR | [#451](https://github.com/dikeckaan/mu300-linux/pull/451) | installer: an OpenClash option, on by default, installed as an extra at OpenWrt's first boot | — | — | 1.2.0：由签名的功能拓展包（扩展合集）提供，安装器导入后勾选安装，默认不装；不再做安装器里的 OpenClash 默认选项 |
| dikeckaan/mu300-linux | PR | [#467](https://github.com/dikeckaan/mu300-linux/pull/467) | UFS units on the 5.4 kernel: the make-room path on 4096-byte blocks (#396, step 2) | `installer/engine/internal/evidence/region.go`、`docs/INSTALLER-MIGRATION.zh-CN.md` | G9b-3 | M1：4K 逻辑块上的裸区域（含上游）在 R3 拒绝并给出下一步（D60，5537f98b）；支持要等 UFS 实机轮次。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | PR | [#468](https://github.com/dikeckaan/mu300-linux/pull/468) | Make room while Android keeps its data: online F2FS shrink of userdata (method: dikeckaan; implementation: kanoqwq) | `installer/engine/internal/evidence/region.go`、`installer/engine/internal/probe/probe.go` | G9b-4 | M3：卸载识别出 MU300-PREPARED-V1 标记就整次拒绝，提示用上游安装器续装或放弃（D62）；全新安装的提醒放 G9c。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | PR | [#509](https://github.com/dikeckaan/mu300-linux/pull/509) | fix(openwrt): propagate modem IPv6 DNS to downstream routers | `openwrt/overlay/lib/netifd/proto/mu300cell-v6.sh`、`openwrt/overlay/etc/uci-defaults/90-mu300`、`tests/test_cellular_mobility.py`、`docs/IPV6-DNS.zh-CN.md` | — | WAN 部分已移植（运营商额外的 IPv6 DNS 报给 netifd）；上游可选的 DHCPv6 直接下发仍待适配和实机验证。2026-12-09 作者在 MU300（中国移动 cmnet，内核 7.3.1）上补了实机日志：运营商 RA 不带 RDNSS，IPv6 DNS 只能从 AT+CGCONTRDP 拿到。我们默认 dhcp.lan.ra/dhcpv6=relay，这种运营商下局域网设备拿不到 IPv6 DNS（IPv4 DNS 不受影响）。上游维护者说有这种日志就合并；上游合并后适配下发部分，并在 U30 Air 上抓 RA 确认我们的运营商是否也不带 RDNSS。2026-12-10 第 2 批改写采用（1a82c97a，提交内 Co-authored-by tx1ee）：本机 U30 Air 上确认局域网设备拿不到 IPv6 DNS；我们早已把基带 IPv6 DNS 报给 netifd（a949f668），只移植发布到局域网无状态 DHCPv6 和首次配置；保留下来的旧配置不改，文档给出手动开启的命令 |
| dikeckaan/mu300-linux | PR | [#519](https://github.com/dikeckaan/mu300-linux/pull/519) | traffic: what is left of a cap comes first, and a yearly plan (from #457) | `3fc8bd66`、`b423f687`、`14327686`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic-core.uc`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic-policy.uc`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic-alert.uc`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/traffic.js`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/traffic-controls.js`、`tests/traffic_core.uc`、`tests/test_traffic_core.py`、`tests/traffic_year_browser.py` | — | 可选功能（年度套餐、先用剩余额度）；与 kano 177081c6 的流量提醒改同一批文件，先合 kano 再决定。2026-12-10 批 4 在 kano 的 ucode 账本上改写（3fc8bd66、b423f687）：每日记录保留 400 天，计费年由日记录累加；年度额度、起始日、按剩余校准（周期和年度）、备份 v2；页面和看板先显示离额度更近的周期的剩余量；年度提醒和独立的年度断网开关（默认关）。同时修复 kano traffic-core.uc 的 prune()（delete(obj,key) 在第 94 天起会使服务每次采样出错），并把 kano 的流量 ucode 测试和策略测试接入测试套件。U30 Pro 屏幕见 14327686。U30 Air 实测（batch1234）：两张卡的账本有计费年，备份为第 2 版，网页先显示剩余量、年度设置和年度断网开关正常；年度额度到达后的提醒和断网未实测 |
| dikeckaan/mu300-linux | PR | [#529](https://github.com/dikeckaan/mu300-linux/pull/529) | Mainline 6.18.67 and 7.3.8 (kernel.org stable, 2026-12-06); patch 0026 is upstream now | `d1f89e70`、`platforms/ums9632/tools/public-inputs.lock.json`、`upstream/build.sh`、`upstream/build-modules.sh` | — | 建议单独一轮：6.18.54 到 6.18.67 共 13 个稳定版；我们的 0025-usb-ncm-retry-busy-timer-flush 已进主线要去掉；整轮构建和实机。2026-12-10 第 3 批（d1f89e70）：MU300 和 Pro 一起从 6.18.54 升到 6.18.67（共用 Pro 输入锁里的版本）；源码包校验和取自 kernel.org 的 sha256sums.asc，签名用校验和自动签名密钥验证通过；我们的 0025-usb-ncm-retry-busy-timer-flush 与 6.18.67 收进的写法相同（无条件重试），删除。7.x 不在 Fusion 里。只编译验证，实机待下一轮。U30 Air 实测（fusion-1.2.2-batch123）：6.18.67 开机正常，没有 Oops，27 节整套检查与 batch12 相同 |
| dikeckaan/mu300-linux | PR | [#543](https://github.com/dikeckaan/mu300-linux/pull/543) | Modem: also drain the physical-layer log channel, so it cannot fill up and stall the modem | `rootfs/overlay/opt/mu300/bin/modem-log-drain`、`tests/test_modem_log_drain.py` | — | 已有：modem-log-drain 已排空 spool-7-5（/dev/slog_phy）。2026-12-10 复核更正：合并版 d35be594 还让 procd 停服务时带走 dd 和启动等待的 sleep（后台运行再 wait，TERM 陷阱 kill）；我们的 modem-log-drain 没有。U30 Air 上 /etc/init.d/mu300-modem-log restart 之后旧的两个读进程（及其 dd）变成孤儿，和新进程同时读（已确认，测试后已清掉）。待用户决定是否采用。用户 2026-12-10 决定现在修，已改写采用（f06ef315）：所有等待都在后台子进程上，TERM 陷阱结束并回收它；启动等待和两次读取之间的 sleep 也一样（kano aedb8e6c 的扩展）；按机型选通道仍是我们的 |
| dikeckaan/mu300-linux | PR | [#547](https://github.com/dikeckaan/mu300-linux/pull/547) | Dashboard: the LTE Timing Advance and the rough distance to the cell | `dc1fcd0e`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/home.js`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/common.js`、`tests/test_dashboard_timing_advance.py`、`db014ba4`、`rootfs/overlay/opt/mu300/bin/mu300-modemd`、`rootfs/overlay/usr/share/ucode/mu300/cellparse.uc` | — | 可选小功能：LTE 时间提前量和到基站的大致距离。2026-12-10 批 4 改写合入（dc1fcd0e）：完整查询时才在服务小区所在卡读一次 AT+CCED=0,1，只接受 8 个字段且 TA 不超过 1282；看板 LTE 行显示 TA 和约略距离，部分刷新保留上次的值。未在 U30 Air 实测。mu300-modemd 的进程内采集同样询问并写出 TA（db014ba4），与采集程序一致。U30 Air 实测（fusion-1.2.2-batch1234）：SIM2 在 5G SA 上 AT+CCED 回占位值，lte_ta 按设计为空、看板不显示；LTE 下的数值未实测 |
| dikeckaan/mu300-linux | PR | [#551](https://github.com/dikeckaan/mu300-linux/pull/551) | SMS forwarding: notices for incoming, missed and ended calls | `186d9019`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/call-notify`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/sms-forward`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/forward.js`、`openwrt/tests/call-notify.py`、`openwrt/tests/call-forward-fixture.sh`、`tests/test_forward_profiles.py` | — | 可选功能：来电、未接、挂断通知；依赖 dikeckaan 的 mu300-call-watch 和 mu300-sms-forward，我们的转发是 kano 的实现，要改写。2026-12-10 批 4 改写合入（186d9019）：不采用 3 秒一次的 AT+CLCC；call-notify 已在 NR0 通话事件后按卡读 CLCC，来电消失时判定未接（从未接通）或通话结束（接通过），屏幕上拒接的不提醒。单独开关 call_end_forward_enabled，默认关、须同时开来电转发；旧页面保存时保留原选择。离线测试，未实测来电。U30 Air 实测（batch1234）：call-notify 运行、新开关默认关、用户设置不变；未实测来电 |
| dikeckaan/mu300-linux | PR | [#558](https://github.com/dikeckaan/mu300-linux/pull/558) | Images: the files the build takes from the host are root's | `tools/rootfs-archive.py`、`tests/test_rootfs_archive.py` | — | 上游镜像构建。2026-12-09 复核：和 #560 是同一个修正，见 #560。已改写采用（836eb678），见 #560 |
| dikeckaan/mu300-linux | PR | [#560](https://github.com/dikeckaan/mu300-linux/pull/560) | Updates work again: the images' files are root's (on v2026.12.07.1–.08.3 run chown root:root /opt/mu300/lib/release.pub first) | `tools/rootfs-archive.py`、`tests/test_rootfs_archive.py` | — | 镜像里从构建主机复制的文件改为 root 所有，并在构建时拒绝非 root 文件（上游 v2026.12.07.1–.08.3 的 release.pub 是 uid 1001，更新器因此不信任发布密钥）。复核：我们 1.2.1 的 MU300 镜像（3226 项）和 Pro 镜像（3949 项）全部是 0:0，不受影响；我们从 root 所有的 /srv/fusion/src 构建，build-rootfs.sh 的 cp -a 保留了属主。建议照做构建检查：打包前拒绝非 root 文件，防止将来换成非 root 检出时出问题。已改写采用（836eb678）：检查放在两个平台共用的 rootfs-archive.py，规则取上游 Ubuntu 镜像那条（拒绝 1000 及以上的构建机用户 ID，nobody 除外；/opt/mu300 必须全是 root）；上游 OpenWrt 的 chown -R 0:0 不采用，我们的镜像本来就全是 root |
| dikeckaan/mu300-linux | PR | [#571](https://github.com/dikeckaan/mu300-linux/pull/571) | mobile-data, mu300cell: bring up an IPv6-only bearer, and keep it (#495) | `4d39705f`、`rootfs/overlay/opt/mu300/lib/pdp-address.sh`、`rootfs/overlay/opt/mu300/bin/mobile-data`、`openwrt/overlay/lib/netifd/proto/mu300cell.sh`、`tests/test_pdp_ipv6.py`、`tests/test_cellular_mobility.py` | — | 可采用（未合并，按证据评估）：只有 IPv6 的运营商（464XLAT）上 +CGCONTRDP 没有 IPv4，mobile-data 一直等 IPv4，wan 起不来，看门狗还每分钟重拨；2026-12-09 已确认我们的 mobile-data 有同样缺口（#495）。移植 issue 报告者的补丁（PR 内 Co-authored-by），CLAT 不在其中。我们的 mobile-data 是 kano 线的，要手工合并；没有只有 IPv6 的运营商可实测，只能离线验证。待用户决定放进哪一批。2026-12-10 复核更正：前面“我们的 mobile-data 有同样缺口”是误判。kano 线（ad7296c6、a949f668）早已支持只有 IPv6 的承载：pdp-address.sh 认点分 IPv6 地址和 DNS，mobile-data 报 PDP_TYPE=IPV6 且 IP 为空，mu300cell 当作已连接，看门狗也不重拨，原有测试都覆盖。上游 2026-12-09 已合并。按用户决定放进第 2 批，只移植我们缺的部分（4d39705f，提交内 Co-authored-by FR46M3N7-P4R71CL3、dikeckaan）：+CGPIAF 冒号写法地址后面带掩码（空格或 /长度）原先被拒；radio.log 记下网络只给了 IPv6，systemd 路径和 mu300cell 的日志不再显示“(/)”“/32”；测试用报告者模组的原样回复。没有采用：从 +CGCONTRDP 取接口标识（我们的 OpenWrt 处理不按 IID6 设 link-local，原厂 Android 用网络给的 IID；这只是差异，没有证据说明会出问题，要实机才能判断）；CLAT 上游也没做。没有只有 IPv6 的运营商可测，只做了离线验证 |
| dikeckaan/mu300-linux | Issue | [#396](https://github.com/dikeckaan/mu300-linux/issues/396) | U30 Air with UFS storage (1 TB, Samsung KLUGGARHGB-B0E1): internal storage not detected | `upstream/mu300-mainline.config`、`installer/engine/internal/evidence/region.go` | G9b-3 | M1：UFS 4K 上的上游区域在 R3 拒绝并提示先用上游卸载器（D60）。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | Issue | [#455](https://github.com/dikeckaan/mu300-linux/issues/455) | Installer: one guided first-install package for non-technical users | `installer/engine/internal/gui/` | — | 1.2.0：各系统独立的图形安装器（不需要 Python），按功能分区，写具体机型 |
| dikeckaan/mu300-linux | Issue | [#471](https://github.com/dikeckaan/mu300-linux/issues/471) | Dashboard shows no signal (RSRP/RSRQ null) on 5G SA: stat=8 not treated as registered | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` | — | 2026-11-14 已处理：九字段 CESQ，状态 8 且有有效 NR 小区时只放行只读查询。11-29 的分诊误记为未见处理 |
| dikeckaan/mu300-linux | Issue | [#501](https://github.com/dikeckaan/mu300-linux/issues/501) | Clock is wrong after every power cycle (no RTC backup): hostname-only NTP cannot recover when DNS goes through a proxy | `44ca96c2`、`a9f0f951` | X1 | X1（2026-12-06）：11-17 起开机先试一次不用 DNS 的数字 NTP 地址（44ca96c2、a9f0f951），死循环已解；不改 AT+CTZU（报告者测到 NITZ 不带时间）。G5 上机做断电后不联网开机的校时测试，Cloudflare 地址在国内不通再加国内的 |
| dikeckaan/mu300-linux | Issue | [#507](https://github.com/dikeckaan/mu300-linux/issues/507) | SMS: emoji (characters above U+FFFF) are garbled on receive and silently lost on send (sms-pdu.awk UCS-2) | `rootfs/overlay/opt/mu300/lib/sms-pdu.awk`、`tests/test_sms_pdu_emoji.py` | X1 | X1（2026-12-06）：按 issue 里的补丁改收发两端（UTF-16 代理对、四字节 UTF-8），另把落单的代理项和超出 U+10FFFF 的值写成 U+FFFD；USSD 同一解码；网页、转发、运营商名的计数和解码原本就处理代理对。G5 上机收发一条带 emoji 的短信 |
| dikeckaan/mu300-linux | Issue | [#511](https://github.com/dikeckaan/mu300-linux/issues/511) | IPV6 isn't available on certain devices and with certain settings | `upstream/modules/sprd_wlan_combo/sc2355/tx.c`、`tests/test_wifi_multicast_queue.py`、`docs/G5-REGRESSION.zh-CN.md` | R3 RC | U1（2026-12-06，用户按复查建议决定）：12-05 的新评论在 F50（6.18.60）上抓包实测，确认 AP 模式的 ip_acquired 门槛是唯一原因。不用评论里的二进制补丁，改主线模块：AP/GO 模式下不再按 ip_acquired 丢 IPv6（提交“Send unicast IPv6 to stations that had no DHCPv4 exchange”），测试桩覆盖 AP、GO、STA 和 PCIe、SDIO。R3 只用 6.18；Pro 用 AIC8800 不受影响。第二次上机按 H1 用例验收，影响 G5 已测的 Wi-Fi 驱动 |
| kanoqwq/mu300-linux | 提交 | [177081c6fb](https://github.com/kanoqwq/mu300-linux/commit/177081c6fbae08647e7e87a2b7bd6e8ee0792072) | feat: add power-aware Wi-Fi sleep and recover WAN after SIM switching | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/wifi-sleep`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/wifi-sleep.uc`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/wifi-sleep.js`、`rootfs/overlay/opt/mu300/bin/mu300-sysd`、`tests/test_wifi_sleep.py`、`docs/WIFI-AUTO-SLEEP.zh-CN.md`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic-alert.uc`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/traffic-alert.js`、`tests/test_traffic_alert.py`、`docs/TRAFFIC-WEB-ALERTS.zh-CN.md`、`rootfs/overlay/opt/mu300/bin/mu300-v50-sim`、`rootfs/overlay/opt/mu300/bin/mu300-v50-card-pair` | — | 建议合并：有电池机型的 Wi-Fi 自动休眠（默认 10 分钟，默认值待定）、V50 换卡后 WAN 恢复、全局流量提醒；12 个文件要手工合并，Pro 部分 kano 的 u30pro_openwrt 还没推送；构建和 U30 Air 实机。2026-12-10 第 2 批已改写采用：Wi-Fi 自动休眠（58c1ccda，默认 10 分钟按用户决定，只在 U30 Air 上启用，不带 uci-defaults/98），V50 物理换卡后 WAN 恢复（48f150ae，另给 mu300-v50-card-pair 同样处理），全局流量提醒（b3b15ee9）。提交内 Co-authored-by kanoqwq。2026-12-10 U30 Air 实测：Wi-Fi 自动休眠通过（电池下 5 分钟关闭热点，短按电源键唤醒）；全局流量提醒在网页上不显示，原版也一样：get 没有声明参数，被 uhttpd 加上的 ubus_rpc_session 拒掉（已确认）；30 秒重新发布之后推送不再送达（已观察，原因待查），见 docs/G5-REGRESSION.zh-CN.md。同日已修：get 声明 ubus_rpc_session；推送和重新授权改用新建的一次性定时器（ucode 的 cancel() 释放回调，取消过的定时器不再触发，kano 在 Wi-Fi 休眠里修过同样的问题 2160662c）。修好的模块临时挂载在 U30 Air 上复测，概览页和系统页都弹出提醒，见 docs/TRAFFIC-WEB-ALERTS.zh-CN.md；kano 原版仍是旧写法 |
| kanoqwq/mu300-linux | 提交 | [aedb8e6cdb](https://github.com/kanoqwq/mu300-linux/commit/aedb8e6cdbd9f4db116a46115e9972af4ba811b1) | fix(mu300): replay Wi-Fi country rules and drain both modem logs | `rootfs/overlay/opt/mu300/bin/modem-log-drain` | — | kano 移植 dikeckaan 的三处改动，来源都是我们：国家码重放（716f30d4，我们已有，代码相同）；ucode whole()（922d997f，我们已有，tests/test_ucode_whole_match.py 按理由豁免只读 sysfs、自身状态和只显示到页面的模组回复，kano 把这些也改了，不需要跟）；两路日志排空（d35be594）里 TERM 时回收读进程这部分我们没有，见 dikeckaan #543。另含 Wi-Fi 唤醒合并，随 177081c6。日志读进程回收部分已随 dikeckaan #543 采用（f06ef315）；Wi-Fi 唤醒合并仍随 177081c6。Wi-Fi 唤醒合并已随 58c1ccda 采用；至此这个提交的各部分都已处理 |
| kanoqwq/mu300-linux | PR | [#5](https://github.com/kanoqwq/mu300-linux/pull/5) | feat(luci): add opt-in call notifications | `f15c0c70`、`186d9019` | — | 来电转发已用 NR0 事件和现有 AT owner；接听、结束、未接的额外事件可以另行适配，原定时 CLCC 轮询不采用。2026-12-09：dikeckaan #551 是同一功能。2026-12-10：未接和通话结束通知按 dikeckaan #551 以 NR0 事件改写合入（186d9019），不用定时 CLCC |
| kanoqwq/mu300-linux | PR | [#6](https://github.com/kanoqwq/mu300-linux/pull/6) | feat(luci-app-mu300): add traffic pool backup and restore | `12b09e4d`、`e16d3053` | — | 可选：流量池备份和恢复（kano 面板，能直接合并）；与 kano 177081c6 改同一批流量文件，先合那个。已于 12b09e4d 合入（单独的 JSON 备份 RPC），原提交 e16d3053 记在历史中。2026-12-10 批 4：备份格式升为 v2（含计费年），仍接受 v1 |
| kanoqwq/u30pro_openwrt | 提交 | [f199298470](https://github.com/kanoqwq/u30pro_openwrt/commit/f199298470b84bb7e714275d246397f47d711962) | feat(pro): deliver screen data controls and power-aware Wi-Fi sleep | `platforms/ums9632/rootfs/overlay/opt/mu300/bin/mu300-physical-sim`、`platforms/ums9632/devices/f50pro/overlay/opt/mu300/bin/f50pro-card-pair`、`platforms/ums9632/devices/u30pro/overlay/usr/share/ucode/mu300/u30pro-card-pair.uc`、`14327686`、`platforms/ums9632/devices/u30pro/native/tools/ui/pages.h`、`platforms/ums9632/devices/u30pro/overlay/usr/sbin/u30pro-ui-feed`、`platforms/ums9632/devices/u30pro/overlay/usr/share/ucode/u30pro/traffic-screen.uc`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic-policy.uc`、`platforms/ums9632/tests/u30pro_screen_traffic.py`、`platforms/ums9632/docs/U30PRO-SCREEN-TRAFFIC-20261210.zh-CN.md` | — | 大部分是功能（屏幕流量页、LuCI 全局流量提醒、Pro 的 Wi-Fi 自动休眠、Pro 内核加 KVM/BTF），按批 2/3/4 再定。其中一处修复：换卡后 WAN 的 netifd 协议若被缺卡标成 available=false，ifup 不会拨号，要先 notify_proto 恢复可用。我们的 mu300-data-sim 已有，Pro 的 f50pro-card-pair、u30pro-card-pair.uc、mu300-physical-sim 和 mu300-v50-card-pair 没有，随 177081c6 一起。换卡后 WAN 恢复已采用（48f150ae，Pro 回滚保留我们 u30pro_openwrt#6 的顺序）。Pro 的 Wi-Fi 休眠要等屏幕唤醒一起移植；屏幕流量页、KVM/BTF 等功能仍待定。2026-12-10 批 4：屏幕部分合入（14327686）——流量卡、流量详情、全屏流量提醒、数据开关（策略 data 操作）、认证信息页、局域网地址、Wi-Fi 休眠菜单，原生文件与 kano 父版本逐字节相同、直接采用；另加计费年（#519）的显示和年度断网的确认。未在 U30 Pro 实机验证。batch1234 构建里 U30 Pro/F50 Pro 打包通过；没有 U30 Pro 实机 |
| kanoqwq/u30pro_openwrt | PR | [#7](https://github.com/kanoqwq/u30pro_openwrt/pull/7) | feat(sim): add PIN/PUK unlock panel to SIM management | `9ac57579`、`openwrt/luci-app-mu300/root/usr/libexec/rpcd/mu300dash`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/sim.js`、`tests/test_sim_pin_rpc.py`、`tests/dashboard_sim_pin.js` | — | 现有通用 AT 接口会记录解锁命令；需要专用的 PIN/PUK 接口和端到端日志脱敏。2026-12-09：功能值得做（锁 PIN 的卡现在只能在 AT 页手打），按上面的条件做专用接口；不常驻轮询，打开页面查一次、操作后再查。2026-12-10 批 4 改写合入（9ac57579）：专用 sim_pin_get / sim_pin_unlock，不经 AT 控制台和 run_m，PIN/PUK 不进历史、方法日志、syslog 或回复；校验 PIN 4–8 位、PUK 8 位；页面打开时和解锁后各查一次，不轮询。离线测试，未用锁卡实测。U30 Air 实测（batch1234）：两张卡 sim_pin_get 为 READY，网页解锁区块隐藏；未做实际解锁 |
| kanoqwq/u30pro_openwrt | Issue | [#6](https://github.com/kanoqwq/u30pro_openwrt/issues/6) | U30 Pro 插卡版 切上网卡异常 | `platforms/ums9632/rootfs/overlay/opt/mu300/bin/mu300-physical-sim`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/sim.js` | — | 1.2.0（8d5d3dcd，只有离线测试）：回滚先恢复保存的选卡（重启回到能用的卡），无论成败都按原意图恢复 WAN，只有完整回滚才清标记；标记残留时允许再切卡（含切回原卡，会重新给 SIM 上电、开射频），网页写明原因。路由在 SIM 断电后失败时自动重新上电涉及基带时序，留到 Pro 实机轮次 |

### 直接采用（`adopted`）

| 仓库 | 类型 | 引用 | 标题 | 本仓库 | 阶段 | 理由 |
| --- | --- | --- | --- | --- | --- | --- |
| dikeckaan/mu300-linux | 提交 | [833616a6c0](https://github.com/dikeckaan/mu300-linux/commit/833616a6c03a7c0245300c5946d98ec98b09bb94) | Merge pull request #486 from dikeckaan/parity-54-snd-loops（main 的最新提交） | `docs/INSTALLER-MIGRATION.zh-CN.md`、`installer/docs/MU300-UPSTREAM-UNINSTALL.zh-CN.md` | G9b-4 | M4：文档已更正（迁移文档第 3 节基线、B8，上游卸载文档补 56f3c1c8..833616a6 的差异）。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | 提交 | [9dbe58938a](https://github.com/dikeckaan/mu300-linux/commit/9dbe58938ad7692036a9505e00fa905026ae45f2) | Close control payload log leaks and document SAE review hold | `upstream/modules/sprd_wlan_combo/common/cfg80211.c`、`upstream/modules/sprd_wlan_combo/sc2355/vendor.c`、`upstream/modules/sprd_wlan_combo/sc2355/cmdevt.c`、`upstream/modules/sprd_wlan_combo/sc2355/pcie.c`、`upstream/modules/sprd_wlan_combo/sc2355/sdio.c`、`tests/test_wifi_credential_logs.py` | — | 建议采用：我们的 cfg80211.c 连接时用 netdev_info 打出 PSK，vendor.c 打出 WPA3 密码，上游早已删掉；只换 sprd_wlan_combo.ko。已采用（5f9a199a）：驱动部分照搬；9dbe5893 只经由署名合并进入我们的历史，内容从未生效。文档和 5.4 补丁不适用 |
| dikeckaan/mu300-linux | PR | [#66](https://github.com/dikeckaan/mu300-linux/pull/66) | luci-app-mu300: the dashboard's SIM identity is validated before it is cached | `rootfs/overlay/opt/mu300/bin/mu300-modemd`、`rootfs/overlay/usr/share/ucode/mu300/cellparse.uc`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` | — | 建议改写采用：我们的 cell 仍用 tr -cd 0-9 取 IMEI、IMSI，“+CME ERROR: 10”会变成 IMSI“10”并缓存到本次开机结束；按长度和错误字样校验后再缓存（ICCID 我们已按 +CCID 行解析）。2026-12-09 复核：实际采集的 mu300-modemd 早已按 #289 严格读取、只缓存完整身份；随镜像发布的 shell 兼容采集器 cell 写同一个 sim.json，仍用 tr -cd 0-9，本批改成同样规则并保留开机 ID 检查（a180e8ca），补了 ucode 解析器的测试 |
| dikeckaan/mu300-linux | PR | [#289](https://github.com/dikeckaan/mu300-linux/pull/289) | cell: cache a complete SIM identity only; keep ICCIDs with letters (FINDINGS 174) | `rootfs/overlay/opt/mu300/bin/mu300-modemd`、`rootfs/overlay/usr/share/ucode/mu300/cellparse.uc`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` | — | 与 #66 一起：只缓存完整的 SIM 身份，ICCID 允许字母。见 #66（a180e8ca） |
| dikeckaan/mu300-linux | PR | [#392](https://github.com/dikeckaan/mu300-linux/pull/392) | OpenWrt rootfs: verify sha256sums' usign signature against the pinned 25.12 key | `openwrt/build-rootfs.sh`、`openwrt/signed-sha256.sh`、`tools/usign-verify.py`、`openwrt/keys/usign/`、`tests/test_usign_verify.py` | — | 建议采纳：我们构建时信任 HTTPS 下载的 sha256sums，没有验证它的 usign 签名；上游按固定的 OpenWrt 25.12 公钥验证，下载被改就停止构建。已采用（0ae8b997）：校验器、两把公钥和 25.12.6 签名样本照搬（公钥已对照 OpenWrt 和 ImmortalWrt 官方密钥库，样本与当天下载一致）；下载和验签放进 openwrt/signed-sha256.sh，因为我们的 build-rootfs.sh 在下载前先构建好几样输入 |
| dikeckaan/mu300-linux | PR | [#488](https://github.com/dikeckaan/mu300-linux/pull/488) | ndp-learn: publish the router's own address on the LAN | `docs/FUSION-PR-STATUS.md` | R3 | P1：作者 2026-12-01 关闭、未合并；我们保留已有集成，已记入 docs/FUSION-PR-STATUS.md。用户 2026-12-05 按复查建议决定 |
| dikeckaan/mu300-linux | PR | [#515](https://github.com/dikeckaan/mu300-linux/pull/515) | Bluetooth LE on Marlin3: leave address resolution to the host (from #503, FINDINGS 243) | `5f358109`、`upstream/patches/0035-bluetooth-hci-sync-scan-unfiltered-for-host-resolved-RPAs.patch`、`upstream/patches/0036-bluetooth-marlin3-host-address-resolution.patch` | — | 建议采用：0035 是主线提交 397464709a20 的回移，0036 让 Marlin3 把 LE 地址解析交给主机；要换内核 Image，U30 Air 蓝牙 LE 实机测试。2026-12-10 第 3 批（5f358109，Co-authored-by karllee830、dikeckaan）：两个补丁原样，保留上游编号；只进 MU300 补丁集（UMS9632 没有 Marlin3）。U30 Air 蓝牙 LE 实机待下一轮。U30 Air 上蓝牙栈正常加载，LE 连接没有实测（需要另一台 BLE 设备） |
| dikeckaan/mu300-linux | PR | [#544](https://github.com/dikeckaan/mu300-linux/pull/544) | Kernel: the unused camera and display power domains are switched off to save power | `f5151122`、`upstream/port/drivers/pmdomain/sprd/ums9620-unused-pd.c`、`upstream/port/drivers/clk/sprd/ums9620-clk.c` | — | 省电（liuwang97 733045dd）：不按机型区分，要先确认 Fusion 支持的 UMS9620 机型都不用显示和摄像头（上游只写了 F50、U30 Air），再做功耗实测。2026-12-10 第 3 批（f5151122，Co-authored-by liuwang97、dikeckaan）：M3 按 U30 Air 安装，四个 UMS9620 机型都没有屏幕和摄像头；U30 Air 运行时设备树里确认有 4 个时钟控制器、摄像头电源域和 4 个 VPU 子域。dikeckaan 的 dt-compatibles.txt 作为测试数据带过来。功耗未测，实机待下一轮。U30 Air 实测：开机 0.14 s 两个域 powered off，VPU 子域只多日志；clk_summary 读完不挂；功耗未测 |
| dikeckaan/mu300-linux | Issue | [#220](https://github.com/dikeckaan/mu300-linux/issues/220) | Both mainline kernels (7.2.10 AND 6.18.56) hard-hang at ~17 s on this ZTE F50 (B09) | `上游 10-23 至 10-28 的 100 个提交（v2026.10.28.1）` | X1 | X1（2026-12-06）：报告者 linkzero64 在 v2026.10.28.1（6.18.59）确认修好；那段时间的 100 个上游提交都是 HEAD 的祖先。没有装 2025-01-20 LK 的 F50，无法复现 |
| kanoqwq/mu300-linux | 提交 | [2160662cf6](https://github.com/kanoqwq/mu300-linux/commit/2160662cf6f0f239006572b57a9879e9cde3ce88) | fix: recreate Wi-Fi sleep timers after cancellation | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/wifi-sleep`、`openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/wifi-sleep.uc`、`openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/wifi-sleep.js`、`rootfs/overlay/opt/mu300/bin/mu300-sysd`、`tests/test_wifi_sleep.py`、`docs/WIFI-AUTO-SLEEP.zh-CN.md` | — | Wi-Fi 自动休眠的修复：cancel() 之后 ucode 定时器的回调不再触发，改成每次新建一次性定时器。我们还没有这个功能，随 177081c6 一起处理（默认值待用户定）。已随 58c1ccda 采用 |
| kanoqwq/openwrt-tools | Issue | [#5](https://github.com/kanoqwq/openwrt-tools/issues/5) | 在线收缩：推送 f2fs-online-arm64 到 /data/local/tmp 时 60 秒读取超时 | `328c62da`、`installer/backend/online_shrink.py` | — | 安装器提交 328c62da：PREPARE_TIMEOUT 为 888 秒；上游 Issue 仍开 |
| kanoqwq/openwrt-tools | Issue | [#6](https://github.com/kanoqwq/openwrt-tools/issues/6) | Android 17（targetSdk 37）未声明 ACCESS_LOCAL_NETWORK，局域网 ADB 被系统默认阻断 | `328c62da` | — | 安装器提交 328c62da 已声明；Fusion 的 installer/ 已不含移动端 App，R3 的界面是 Go 原生 |

### 不采用（`ignored`）

| 仓库 | 类型 | 引用 | 标题 | 本仓库 | 阶段 | 理由 |
| --- | --- | --- | --- | --- | --- | --- |
| dikeckaan/mu300-linux | 提交 | [3c2235983f](https://github.com/dikeckaan/mu300-linux/commit/3c2235983f5971b6ff830f1659451816848bbc25) | Installers: Android's USB set to adb alone for the run (MTP off) | `installer/engine/internal/service/usb.go` | — | 已有等价实现：安装期间检查 MTP、切换 sys.usb.config 并在结束时恢复 |
| dikeckaan/mu300-linux | PR | [#10](https://github.com/dikeckaan/mu300-linux/pull/10) | ZTE U30 Air support | — | — | 上游早期草稿 |
| dikeckaan/mu300-linux | PR | [#21](https://github.com/dikeckaan/mu300-linux/pull/21) | Install OpenWrt to TF with Linux 7.2 from Magisk | — | — | kano 最早的 TF 安装，是我们的基础 |
| dikeckaan/mu300-linux | PR | [#22](https://github.com/dikeckaan/mu300-linux/pull/22) | Add standalone LuCI modem app with Bootstrap dark mode and dashboard i18n | — | — | kano 最早的 OpenWrt 面板，是我们的基础 |
| dikeckaan/mu300-linux | PR | [#28](https://github.com/dikeckaan/mu300-linux/pull/28) | Driver fixes from the overnight device tests and kanoqwq's fork | `upstream/modules/sprd_wlan_combo/sc2355/rx.c` | — | 其中 Wi-Fi 收包校验固件校验和只是性能优化，我们设 CHECKSUM_NONE 由内核自己算，正确；SIPC 调试设备只建一次我们已在模块初始化里做 |
| dikeckaan/mu300-linux | PR | [#33](https://github.com/dikeckaan/mu300-linux/pull/33) | The eMMC stays mmc0, and init finds eMMC and card by type | `rootfs/overlay/opt/mu300/lib/storage.sh` | — | 我们的 init 按类型找内部磁盘（mu300_storage_disk），不依赖 mmcblk0 编号 |
| dikeckaan/mu300-linux | PR | [#57](https://github.com/dikeckaan/mu300-linux/pull/57) | Mainline: system suspend - tickless idle, PMIC watchdog, PCIe WAKE#, the Wi-Fi firmware assert | — | — | 系统休眠（WoWLAN、PCIe WAKE#）只在用系统休眠时有用，Fusion 不让整机休眠 |
| dikeckaan/mu300-linux | PR | [#69](https://github.com/dikeckaan/mu300-linux/pull/69) | Users' reports: the region probe never reads past the eMMC, RNDIS joins the bridge first, fw4's LAN rules on 5.4 | — | — | 旧的安装器和 5.4 修复，Go 安装器已重写 |
| dikeckaan/mu300-linux | PR | [#73](https://github.com/dikeckaan/mu300-linux/pull/73) | OpenWrt: U30 Air native dual-SIM boot and persistent live switching | — | — | 我们提交的 PR；双卡已在 Fusion |
| dikeckaan/mu300-linux | PR | [#74](https://github.com/dikeckaan/mu300-linux/pull/74) | OpenWrt: opt-in U30 Air SC2355 SAE offload and private-log suppression | — | — | 我们提交的 PR；WPA3 已在 Fusion |
| dikeckaan/mu300-linux | PR | [#78](https://github.com/dikeckaan/mu300-linux/pull/78) | Handoff 2026-10-09: what is in flight and what comes next | — | — | 上游交接文档 |
| dikeckaan/mu300-linux | PR | [#81](https://github.com/dikeckaan/mu300-linux/pull/81) | Codex/v50 tf pages | — | — | V50 的旧 TF 页面方案 |
| dikeckaan/mu300-linux | PR | [#115](https://github.com/dikeckaan/mu300-linux/pull/115) | [ImgBot] Optimize images | — | — | 图片压缩机器人 |
| dikeckaan/mu300-linux | PR | [#128](https://github.com/dikeckaan/mu300-linux/pull/128) | kano review: AT request framing, one Wi-Fi reopen per WCN reset | — | — | 已有：kano 25f8d0c（一条请求一条 AT 命令）在我们历史里；WCN 重开由 kano 的恢复逻辑处理 |
| dikeckaan/mu300-linux | PR | [#137](https://github.com/dikeckaan/mu300-linux/pull/137) | Panel: one stuck AT command no longer wedges the control panel | `rootfs/overlay/opt/mu300/bin/mu300-atd` | — | 我们的 mu300-atd 在上一条命令干净结束时跳过等待（kano 的快路径），没有每条 AT 多等 1 秒的问题 |
| dikeckaan/mu300-linux | PR | [#143](https://github.com/dikeckaan/mu300-linux/pull/143) | Vendor daemons get their own account; no node writable by the login user | — | — | 给厂商守护进程单独建账户是针对有登录用户的 Ubuntu；OpenWrt 只有 root，守护进程仍用 uid 1000 |
| dikeckaan/mu300-linux | PR | [#149](https://github.com/dikeckaan/mu300-linux/pull/149) | voice API: call control with JSON, call events (socket, feed, hooks), audio pipes, LAN-only SIP drop-ins | — | — | 通话 API，Fusion 不做通话 |
| dikeckaan/mu300-linux | PR | [#163](https://github.com/dikeckaan/mu300-linux/pull/163) | [ImgBot] Optimize images | — | — | 图片压缩机器人 |
| dikeckaan/mu300-linux | PR | [#168](https://github.com/dikeckaan/mu300-linux/pull/168) | A system added later gets the running system's password; mu300-os refuses one nobody can log in to | — | — | 上游多系统共用密码，Fusion 只装 OpenWrt |
| dikeckaan/mu300-linux | PR | [#190](https://github.com/dikeckaan/mu300-linux/pull/190) | mainline: the stock virtual thermal zone (mu300_thermal), thermal-guard hands over to the kernel | `upstream/modules/mu300_thermal/mu300_thermal.c` | — | 我们已有 mu300_thermal（kano 的版本）；上游版本在单个传感器读失败时仍报其余最高温，可在下次改热管理时顺带对齐 |
| dikeckaan/mu300-linux | PR | [#227](https://github.com/dikeckaan/mu300-linux/pull/227) | power: reject dummy 0x00 part reads for SGM41513 at 0x1a on ZTE F50 (fixes #225) | `upstream/patches/0016-power-bq256xx-SGM41513-only-with-a-battery.patch` | — | 已有：0016：没有电池的 F50 不再探测 0x1a |
| dikeckaan/mu300-linux | PR | [#237](https://github.com/dikeckaan/mu300-linux/pull/237) | U30 Air: add experimental mixed WPA2-PSK/WPA3-SAE AP offload integration | `openwrt/hostapd-unisoc-sae.h` | — | 我们有自己的 WPA3 实现（来自我们的 #74） |
| dikeckaan/mu300-linux | PR | [#245](https://github.com/dikeckaan/mu300-linux/pull/245) | [ImgBot] Optimize images | — | — | 图片压缩机器人 |
| dikeckaan/mu300-linux | PR | [#262](https://github.com/dikeckaan/mu300-linux/pull/262) | Add GitHub Actions workflow for kernel build | — | — | 上游 CI |
| dikeckaan/mu300-linux | PR | [#265](https://github.com/dikeckaan/mu300-linux/pull/265) | the release source: a Mirror (release files) field, and a fallback when it is unreachable | — | — | 上游的安装器，我们用 Go 安装器 |
| dikeckaan/mu300-linux | PR | [#269](https://github.com/dikeckaan/mu300-linux/pull/269) | mu300-atd: wait for a SIPC tty that is not ready instead of dying at the first open (#226) | `rootfs/overlay/opt/mu300/bin/mu300-atd` | — | 已有：首次打开失败可重试 |
| dikeckaan/mu300-linux | PR | [#272](https://github.com/dikeckaan/mu300-linux/pull/272) | CPU voltage offset (EXPERIMENTAL): built-in DVFS waits for the initramfs, kernel limits, crash revert, CLI and panels | — | — | CPU 电压偏移（实验功能），不采纳 |
| dikeckaan/mu300-linux | PR | [#329](https://github.com/dikeckaan/mu300-linux/pull/329) | VoLTE video calls on the mainline kernels: ims_bridge built and loaded, mu300-voice call --video (FINDINGS 192) | — | — | VoLTE 视频通话，Fusion 不做通话 |
| dikeckaan/mu300-linux | PR | [#336](https://github.com/dikeckaan/mu300-linux/pull/336) | 5.4 audio: FE_ST_VOICE_C's MCDT watermark and DMA fragment as module parameters | — | — | 5.4 的音频 |
| dikeckaan/mu300-linux | PR | [#341](https://github.com/dikeckaan/mu300-linux/pull/341) | USB 3 lanes follow the plug: TCA flip and PTN38003A redriver at every attach (#54) | — | — | 上游关闭，由 #546（只对 F50）取代 |
| dikeckaan/mu300-linux | PR | [#354](https://github.com/dikeckaan/mu300-linux/pull/354) | FINDINGS 205: the U30 Air's USB 3 link in device mode follows the plug orientation (#54) | — | — | 资料（FINDINGS 205） |
| dikeckaan/mu300-linux | PR | [#355](https://github.com/dikeckaan/mu300-linux/pull/355) | phy-sprd-ums9620: do not flip the TCA when there is no redriver to follow it (draft, #341/#54) | — | — | 上游关闭，由 #546 取代 |
| dikeckaan/mu300-linux | PR | [#357](https://github.com/dikeckaan/mu300-linux/pull/357) | install.ps1: define the resume and GPT helpers before the resume path uses them | — | — | 上游的安装器，我们用 Go 安装器 |
| dikeckaan/mu300-linux | PR | [#370](https://github.com/dikeckaan/mu300-linux/pull/370) | Kernel oops on an adbd restart: a double free in f_ncm/f_rndis on every mainline kernel, fixed (patch 0027, FINDINGS 213) | `upstream/patches/0025-usb-gadget-ncm-rndis-os-desc-table-double-free.patch` | — | 已有：0025 补丁 |
| dikeckaan/mu300-linux | PR | [#372](https://github.com/dikeckaan/mu300-linux/pull/372) | CPU load: idle 0.3 % of a core instead of 9.5-11 %, the home page 2.6 % instead of 70.7 % (FINDINGS 215-217) | — | — | 即 liuwang97 的 cpu-load，2026-11-29 复查已跳过（思路 main 已有，docs/LIUWANG97-BRANCHES-REVIEW-20261129.zh-CN.md） |
| dikeckaan/mu300-linux | PR | [#398](https://github.com/dikeckaan/mu300-linux/pull/398) | Add cached serving-cell LBS panel | — | — | 只把 TAC、小区号换成十进制显示，还另加 10 秒轮询，价值低 |
| dikeckaan/mu300-linux | PR | [#448](https://github.com/dikeckaan/mu300-linux/pull/448) | carry: a service the previous system had from another package stays enabled | — | — | 针对 dikeckaan 的 mu300-update 更新器；Fusion 的更新流程不同 |
| dikeckaan/mu300-linux | PR | [#454](https://github.com/dikeckaan/mu300-linux/pull/454) | Mainline: DDR frequency scaling (sprd_ddr_dfs) and the unused MM and DPU/VSP power domains off (FINDINGS 238) | — | — | 上游关闭：DDR 部分与已有的 sprd_dvfs 重复；电源域那部分由 #544 重新合并（见 #544，待定）；smsg.c 的修正我们已有（smsg_recv 成功时 rval = 0，debug 设备只在模块初始化时建一次） |
| dikeckaan/mu300-linux | PR | [#456](https://github.com/dikeckaan/mu300-linux/pull/456) | Add ZTE M3 (MU5352) support using the existing U30 Air hardware path | — | — | 我们提交的 PR；上游 2026-12-07 合并的就是我们的提交（fbab4918..056c5f4b） |
| dikeckaan/mu300-linux | PR | [#457](https://github.com/dikeckaan/mu300-linux/pull/457) | traffic: what is left of a cap comes first, and a yearly plan with corrections by the remaining | — | — | 上游合并（加了剩余量不为负的修正，见 #519）；见 #519。#519 已于 2026-12-10 改写合入（3fc8bd66、b423f687） |
| dikeckaan/mu300-linux | PR | [#476](https://github.com/dikeckaan/mu300-linux/pull/476) | OpenWrt: package built-in nft socket and TPROXY capabilities | — | — | 上游关闭，由 #538 取代（不采用） |
| dikeckaan/mu300-linux | PR | [#478](https://github.com/dikeckaan/mu300-linux/pull/478) | mu300-device-code: per-device code for mu300-audio licences | — | — | 上游的付费音频包许可，不适用 |
| dikeckaan/mu300-linux | PR | [#479](https://github.com/dikeckaan/mu300-linux/pull/479) | Installers: ask about the audio package; the web installer adds it (sponsors) | — | — | 上游的付费音频包（赞助者），不适用 |
| dikeckaan/mu300-linux | PR | [#484](https://github.com/dikeckaan/mu300-linux/pull/484) | extras: add optional Passwall2 with shared cores and installer support | — | — | 我们提交的 PR；上游不收代理客户端而关闭；Fusion 用签名的功能拓展包提供 PassWall2 |
| dikeckaan/mu300-linux | PR | [#487](https://github.com/dikeckaan/mu300-linux/pull/487) | Online shrink: accept superblock copies that differ only in the kernel version string | `installer/device/f2fs-online.c` | — | 我们提交的 PR；上游以 #518 合并；我们已有 |
| dikeckaan/mu300-linux | PR | [#489](https://github.com/dikeckaan/mu300-linux/pull/489) | luci: add an optional browser speed test for MU300 | — | — | 上游关闭：SDK 包不会被构建，还内置 LibreSpeed、图片和固定测速服务器；要做的话适合做成功能拓展包 |
| dikeckaan/mu300-linux | PR | [#492](https://github.com/dikeckaan/mu300-linux/pull/492) | Add read-only F50 audio and kernel ABI diagnostics | — | — | 上游关闭：只是没接入任何流程的 F50 诊断脚本 |
| dikeckaan/mu300-linux | PR | [#493](https://github.com/dikeckaan/mu300-linux/pull/493) | docs: diagnose rpcd FD exhaustion and provide temperature sampler workaround | — | — | 上游关闭：问题在 luci-mod-dashboard 的 temperature.uc，我们的镜像没有这个包 |
| dikeckaan/mu300-linux | PR | [#494](https://github.com/dikeckaan/mu300-linux/pull/494) | sim: preserve the selected SIM across charging-only boots | `tests/test_u30air_integration.py` | — | 我们提交的 PR；上游以 #516 合并；Fusion 没有 sim-pending 回滚路径（见 #491） |
| dikeckaan/mu300-linux | PR | [#503](https://github.com/dikeckaan/mu300-linux/pull/503) | Bluetooth LE on Marlin3: leave address resolution to the host (FINDINGS 243) | — | — | 上游以 #515 合并；见 #515 |
| dikeckaan/mu300-linux | PR | [#504](https://github.com/dikeckaan/mu300-linux/pull/504) | ufs: accept the firmware DT (sprd,ufshc) and enable the UFS host (#396) | — | — | 上游以 #514 合并；见 #514 |
| dikeckaan/mu300-linux | PR | [#514](https://github.com/dikeckaan/mu300-linux/pull/514) | UFS: accept the firmware DT (sprd,ufshc) and enable the UFS host (#396, from #504) | `upstream/port/drivers/ufs/host/ufs-sprd-qogirn6pro.c` | — | 我们用自己移植的 ufs-sprd-qogirn6pro 驱动（docs/UFS-PORTING.zh-CN.md），不走主线 ufs-sprd.c |
| dikeckaan/mu300-linux | PR | [#516](https://github.com/dikeckaan/mu300-linux/pull/516) | SIM: keep the selected SIM across charging-only boots (#491, from #494) | `rootfs/overlay/opt/mu300/bin/mu300-charge-mode` | — | Fusion 的充电开机是 kano 的 mu300-charge-mode 门（START=09，阻塞到开机；CP、Wi-Fi、netifd、mu300-atd 都在其后，离开时删标记），没有 sim2 warmup/pending 路径；同 #494 |
| dikeckaan/mu300-linux | PR | [#517](https://github.com/dikeckaan/mu300-linux/pull/517) | Issue fixes: 5G SA stat 8, F50 Wi-Fi LED on 5.4, charging boot hotspot, SMS emoji | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` | — | stat 8：我们的 cell 另有处理（有 NR 服务小区时允许只读工程查询，不算已注册）；5.4 的 LED：不用 5.4；充电开机热点：同 #516；短信 emoji：已有：我们的 #507 修正 |
| dikeckaan/mu300-linux | PR | [#518](https://github.com/dikeckaan/mu300-linux/pull/518) | Online shrink: superblock copies that differ only in the kernel version string (from #487) | `installer/device/f2fs-online.c` | — | 已有：源自我们的 #487，f2fs-online.c 同样只放过 version 和 crc |
| dikeckaan/mu300-linux | PR | [#520](https://github.com/dikeckaan/mu300-linux/pull/520) | Port kanoqwq's driver and system fixes of Nov-Dec 2026 | — | — | 已有：引用的 kano 提交（115621f5、144f2582、1ebe6dd0、72a3b21b、82c969c0、8e7c46a4、a9f0f951、e4d80b5b、f0acccd0）都在我们历史里；8355e49d 的 IPv6 修正我们有等价实现 |
| dikeckaan/mu300-linux | PR | [#521](https://github.com/dikeckaan/mu300-linux/pull/521) | README: ZTE V50 officially supported (tested on a V50) | — | — | 上游 README |
| dikeckaan/mu300-linux | PR | [#522](https://github.com/dikeckaan/mu300-linux/pull/522) | wlan: unicast IPv6 reaches stations without a DHCPv4 exchange, mainline and 5.4 (#511) | `upstream/modules/sprd_wlan_combo/sc2355/tx.c` | — | 我们的 PR，上游关闭；等价修正已在 tx.c |
| dikeckaan/mu300-linux | PR | [#523](https://github.com/dikeckaan/mu300-linux/pull/523) | SMS: emoji stay intact in received and sent text, and in USSD (#507) | — | — | 我们的 PR，上游自己的提交 5692a2c4 已修 |
| dikeckaan/mu300-linux | PR | [#524](https://github.com/dikeckaan/mu300-linux/pull/524) | wlan (SC2355 PCIe): the firmware gets the regulatory domain again after each power-on | `upstream/modules/sprd_wlan_combo/sc2355/cmdevt.c` | — | 已有：我们提交的 PR，代码相同 |
| dikeckaan/mu300-linux | PR | [#525](https://github.com/dikeckaan/mu300-linux/pull/525) | Hotspot country selectable (CLI, API, LuCI dashboard, Cockpit) | `rootfs/overlay/opt/mu300/bin/openwrt-wifi-config` | — | LuCI 无线页已能设国家码，openwrt-wifi-config 保留它；dikeckaan 的 mu300-wifi-country、mu300-api 我们没有 |
| dikeckaan/mu300-linux | PR | [#526](https://github.com/dikeckaan/mu300-linux/pull/526) | OpenWrt: allow unsigned packages in LuCI's package manager (option, off by default) | — | — | 与 A1 决定相反：LuCI 不允许 --allow-untrusted |
| dikeckaan/mu300-linux | PR | [#527](https://github.com/dikeckaan/mu300-linux/pull/527) | OpenWrt: forwarded connections take the fast path on the real LAN ports (usb0, wlan0), not br-lan (kano) | — | — | 已有：kano 1ba12fd4 在我们历史里 |
| dikeckaan/mu300-linux | PR | [#528](https://github.com/dikeckaan/mu300-linux/pull/528) | README and site titles: add the ZTE V50 | — | — | 上游 README 和网站标题 |
| dikeckaan/mu300-linux | PR | [#530](https://github.com/dikeckaan/mu300-linux/pull/530) | test_sms_forward: fix the flaky test-gate check (gap 2 s, not 1) | — | — | dikeckaan 自己的测试 |
| dikeckaan/mu300-linux | PR | [#531](https://github.com/dikeckaan/mu300-linux/pull/531) | Website: /login/ page that shows an NFC login code | — | — | 上游网站 |
| dikeckaan/mu300-linux | PR | [#533](https://github.com/dikeckaan/mu300-linux/pull/533) | Ubuntu images: newest packages (dist-upgrade) on a freshly pulled base | — | — | Ubuntu 镜像 |
| dikeckaan/mu300-linux | PR | [#534](https://github.com/dikeckaan/mu300-linux/pull/534) | sipa_v3: fix TX skb ownership, completion reclaim race, and RX DMA sync | — | — | 由 #557 取代 |
| dikeckaan/mu300-linux | PR | [#535](https://github.com/dikeckaan/mu300-linux/pull/535) | The global ZTE V50 (MU3351_GEN_HK b03): it installs as the Chinese one (FINDINGS 245) | `installer/engine/internal/profile/models.json` | — | 国际版身份与国内版相同（model V50、device MU3351、ums9620），models.json 已识别；上游只是文档 |
| dikeckaan/mu300-linux | PR | [#536](https://github.com/dikeckaan/mu300-linux/pull/536) | Two kano fixes that never landed: mobile-data down cancels a bring-up; cell neighbour parsing | — | — | 已有：kano 25f8d0c、373e191 在我们历史里 |
| dikeckaan/mu300-linux | PR | [#537](https://github.com/dikeckaan/mu300-linux/pull/537) | wlan (5.4): unicast IPv6 without a DHCPv4 exchange (#511, finishes #522) | — | — | 5.4 的 IPv6；Fusion 的 MU300 系列用 6.18 主线内核 |
| dikeckaan/mu300-linux | PR | [#538](https://github.com/dikeckaan/mu300-linux/pull/538) | OpenWrt: built-in nft socket and TPROXY declared as packages (finishes #476, closes #470) | — | — | AGENTS.md：不生成能力包；我们按自己的方式记录内置 nft 能力 |
| dikeckaan/mu300-linux | PR | [#539](https://github.com/dikeckaan/mu300-linux/pull/539) | Panel: a diag read that never returns no longer holds the collector (#500) | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` | — | 我们的采集器不读 /dev/sdiag_nr |
| dikeckaan/mu300-linux | PR | [#541](https://github.com/dikeckaan/mu300-linux/pull/541) | Releases: a "What's new" list in the notes and in both Telegram messages | — | — | 上游发布流程 |
| dikeckaan/mu300-linux | PR | [#542](https://github.com/dikeckaan/mu300-linux/pull/542) | Bluetooth gateway: no error tracebacks when a client disconnects before the reply | `openwrt/overlay/usr/lib/unisoc-bluetooth/daemon.py` | — | 已有：来自我们的提交 5f564d03 |
| dikeckaan/mu300-linux | PR | [#545](https://github.com/dikeckaan/mu300-linux/pull/545) | Docs: U30 Air battery power measurements and a USB Wi-Fi (MT7921AU) finding, with the measuring scripts | — | — | 资料：U30 Air 功耗测量，功耗轮次参考 |
| dikeckaan/mu300-linux | PR | [#548](https://github.com/dikeckaan/mu300-linux/pull/548) | Installer: a clear message when the device has no root, and su found at /debug_ramdisk/su on Android 13 Magisk | `installer/conformance/baselines-go/check-no-root.ndjson` | — | 已有：Go 安装器已查 /debug_ramdisk/su |
| dikeckaan/mu300-linux | PR | [#549](https://github.com/dikeckaan/mu300-linux/pull/549) | OpenWrt: a value with a line break no longer passes our ucode checks (ucode 2026.07.09) | `tests/test_ucode_whole_match.py` | — | 已有：来自我们的 d50b2a1a、b8178b51 |
| dikeckaan/mu300-linux | PR | [#550](https://github.com/dikeckaan/mu300-linux/pull/550) | OpenWrt (kano line): panel input checks match the whole value, so a second line can't reach an AT command | `tests/test_ucode_whole_match.py` | — | 已有：来自我们的 d50b2a1a、b8178b51 |
| dikeckaan/mu300-linux | PR | [#552](https://github.com/dikeckaan/mu300-linux/pull/552) | Release workflow: kernel outputs from the cache no longer fail as stale builds | — | — | 上游发布流程 |
| dikeckaan/mu300-linux | PR | [#553](https://github.com/dikeckaan/mu300-linux/pull/553) | Backup: the settings backup now keeps the data usage count, and a restore merges it in | — | — | dikeckaan 的 mu300-backup、mu300-traffic，我们没有 |
| dikeckaan/mu300-linux | PR | [#554](https://github.com/dikeckaan/mu300-linux/pull/554) | Release workflow: the Telegram release message is sent for every release | — | — | 上游发布流程 |
| dikeckaan/mu300-linux | PR | [#555](https://github.com/dikeckaan/mu300-linux/pull/555) | Docs: Wi-Fi Direct on the SC2355 (FINDINGS 249, phobbi's report) | — | — | 资料：SC2355 的 Wi-Fi Direct |
| dikeckaan/mu300-linux | PR | [#556](https://github.com/dikeckaan/mu300-linux/pull/556) | Releases: the Telegram list shows device changes only, and says when it is cut | — | — | 上游发布流程 |
| dikeckaan/mu300-linux | PR | [#557](https://github.com/dikeckaan/mu300-linux/pull/557) | Mobile data: sipa_v3 TX skb ownership, completion reclaim race and RX DMA sync fixed (subezhj) | `upstream/modules/sprd_modem/sipa_v3/sipa_skb_send.c` | — | 已有：kano c0185f41（2026-11-25）是等价修正，覆盖 TX 所有权、完成回收、NULL 前缀、重新同步和 RX 双向 DMA |
| dikeckaan/mu300-linux | PR | [#559](https://github.com/dikeckaan/mu300-linux/pull/559) | Telegram: the list once per release; a promotion lists every change since the last latest | — | — | 上游 Telegram 发布通知，我们不用 |
| dikeckaan/mu300-linux | PR | [#561](https://github.com/dikeckaan/mu300-linux/pull/561) | CI: move actions to their Node 24 versions | — | — | 上游 CI（GitHub Actions 升到 Node 24） |
| dikeckaan/mu300-linux | PR | [#562](https://github.com/dikeckaan/mu300-linux/pull/562) | Release notes: the uid 1001 recovery names the release to update to | — | — | 上游发布说明（uid 1001 的恢复步骤） |
| dikeckaan/mu300-linux | PR | [#566](https://github.com/dikeckaan/mu300-linux/pull/566) | Installer (Windows): an adbkey.pub with a stray NUL byte after the key is accepted | — | — | 不适用：修的是上游 install.ps1 读取 adbkey.pub（我们的 #563）。Fusion 的安装器不读 adbkey.pub（installer 子模块里没有这段），仓库里留着的上游 install.ps1 不随 Fusion 发布。上游 2026-12-09 已合并 |
| dikeckaan/mu300-linux | PR | [#567](https://github.com/dikeckaan/mu300-linux/pull/567) | README: Community apps, with UU Linker | — | — | 不适用：上游 README。上游 2026-12-09 已合并 |
| dikeckaan/mu300-linux | PR | [#568](https://github.com/dikeckaan/mu300-linux/pull/568) | Windows updates: vendor tarball lists its directories; tarlink makes a missing one (#564) | — | — | 不适用（未合并 PR 也已按证据评估）：问题出在上游从 Windows 端 windows-source.tar.gz 打 vendor 包（vendor-overlay.py add_members）再由 mu300-carry tarlink 增量解包。Fusion 的 vendor 层在构建机上从完整目录打包，更新走组件包，没有 mu300-carry；仓库里的 install.ps1/install.sh 是上游旧路径，不随 Fusion 发布。上游 2026-12-09 已合并 |
| dikeckaan/mu300-linux | PR | [#569](https://github.com/dikeckaan/mu300-linux/pull/569) | Charging boot: the key restarts a boot that cannot have a modem (#565) | — | — | 不能照搬：改的是上游 mu300-power（我们没有）和按哈希校验的 modem_control 副本。Fusion 用 kano 的路径：mu300-charge-mode 在 rcS 里挡住启动，长按后同一次开机继续；mu300-modem-coldboot 按 ELF 指令给 modem_control 打补丁，打不了就报错退出（android-vendor-start exit 5），双卡也是在挡住之后才启动。Fusion 充电开机后长按能否起基带没有实测：放进下一轮 U30 Air 测试（插充电器关机 → 进充电 → 长按 → 看 /run/mu300/coldboot 和基带）。上游 2026-12-09 已合并，仍不能照搬；Fusion 充电开机后长按能否起基带留在下一轮 U30 Air 实测。2026-12-10 实测 Fusion 的充电开机长按能起基带（#565），不需要这个改动 |
| dikeckaan/mu300-linux | PR | [#570](https://github.com/dikeckaan/mu300-linux/pull/570) | Release notes: the uid 1001 recovery gives every system file back to root | — | — | 不适用：上游 v2026.12.07.1–.09.1 镜像文件属主问题的恢复说明；Fusion 镜像全是 root，构建检查见 836eb678。上游 2026-12-09 已合并 |
| dikeckaan/mu300-linux | PR | [#572](https://github.com/dikeckaan/mu300-linux/pull/572) | The Telegram group (t.me/mu300projectchat) next to the channel everywhere | — | — | 不适用：在上游自己的 README、网站、wiki、旧 GUI、安装脚本和 Telegram 公告脚本里加上项目的 Telegram 群链接；这些文件都不随 Fusion 发布 |
| dikeckaan/mu300-linux | Issue | [#188](https://github.com/dikeckaan/mu300-linux/issues/188) | Is there a plan to support the U30pro SoC, which is the Unisoc T780? | — | — | 上游未修就关闭（not planned）。机型询问；Fusion 已支持 U30 Pro（UMS9632） |
| dikeckaan/mu300-linux | Issue | [#222](https://github.com/dikeckaan/mu300-linux/issues/222) | [Bug] WiFi connection fails when switching encryption protocols (Only WPA2-PSK works) | — | — | 上游未修就关闭（not planned）。已有：Fusion 1.2.1 起热点支持 WPA3 和 WPA2/WPA3 混合（固件 SAE，见 WPA3 决定） |
| dikeckaan/mu300-linux | Issue | [#349](https://github.com/dikeckaan/mu300-linux/issues/349) | U30 Air (vendor 5.4): distinguish FGU estimate from system UI SOC; do not infer Full from USB + 100% | — | — | 上游未修就关闭（not planned）。针对 5.4 厂商内核 SQC 的电量显示；Fusion 用 6.18 和自己的电量计补丁 |
| dikeckaan/mu300-linux | Issue | [#350](https://github.com/dikeckaan/mu300-linux/issues/350) | 强烈期盼大佬增加M3机型！！！ | — | — | 上游未修就关闭（not planned）。机型请求；Fusion 已支持 M3 |
| dikeckaan/mu300-linux | Issue | [#353](https://github.com/dikeckaan/mu300-linux/issues/353) | Hi, does mu300-linux support the ZTE F50 Pro (MU3356)? | — | — | 上游未修就关闭（not planned）。机型询问；Fusion 已支持 F50 Pro |
| dikeckaan/mu300-linux | Issue | [#385](https://github.com/dikeckaan/mu300-linux/issues/385) | [F50 Storage Edition 256G, 7.2.8] Unused sdio_wifi host (22220000.sdio / mmc2) continuously logs unexpected command interrupts | — | — | 已有：upstream/port/sdhci_hosts.py 在 UMS9620 上不探测空闲的 sdio_wifi 主机 |
| dikeckaan/mu300-linux | Issue | [#423](https://github.com/dikeckaan/mu300-linux/issues/423) | 7.3 (v2026.10.27.2): sprd_wlan_combo Oopses in sprd_iface_probe on the first probe, 25 s after boot | — | — | 上游未修就关闭（not planned）。报告者自己更正：更新中途重启，模块和内核不配套；我们的构建和安装都核对 Image 与模块配套 |
| dikeckaan/mu300-linux | Issue | [#470](https://github.com/dikeckaan/mu300-linux/issues/470) | OpenWrt: false-positive "missing kmod-nft-socket / kmod-nft-tproxy" | — | — | 上游以 #538 关闭；报告基于已退役的 7.2，按 AGENTS.md 不为对齐记录而改包元数据 |
| dikeckaan/mu300-linux | Issue | [#472](https://github.com/dikeckaan/mu300-linux/issues/472) | [Feature Request] Add an option to update without keeping user configurations/packages | — | — | 1.2.0 复查：安装器的“重装”就是不保留 OpenWrt 设置和软件包的更新（Android 数据不动），不另加选项 |
| dikeckaan/mu300-linux | Issue | [#490](https://github.com/dikeckaan/mu300-linux/issues/490) | U30 Air: charging starts only when the cable is attached at boot; a replug afterwards never resumes it | `a1eb65f2`、`db9c6230` | G5 | 可能已处理；G5 的 U30 Air 轮次顺带确认开机后插线能否开始充电。2026-12-09：B7 实机开机后拔掉 22 秒再插回能继续充电（FUSION-HANDOFF）；“不插线开机、之后再插”还没测，下一轮加这个用例。2026-12-10：上游关闭，推测是他们 mu300-power 的电池温度保护（45 °C 暂停，40 °C 以下才恢复，重插不复位）。Fusion 没有 mu300-power，也没有这样的温度暂停，这个解释不适用；“不插线开机、之后再插”仍按计划实测。2026-12-10 U30 Air 实测（fusion-1.2.2-batch12）：拔线开机、运行约 19 分钟后插线，立即开始充电（SDP，charging on，状态充电中）；Fusion 不受影响，见 docs/G5-REGRESSION.zh-CN.md |
| dikeckaan/mu300-linux | Issue | [#497](https://github.com/dikeckaan/mu300-linux/issues/497) | Proposal: list UU Linker as a community companion app in the README | — | — | README 推荐第三方 App，不涉及代码。上游以 #567 关闭 |
| dikeckaan/mu300-linux | Issue | [#499](https://github.com/dikeckaan/mu300-linux/issues/499) | 新问题 | — | — | 上游关闭：正文只有一行，信息不足 |
| dikeckaan/mu300-linux | Issue | [#500](https://github.com/dikeckaan/mu300-linux/issues/500) | [Bug] 面板蜂窝遥测永久停在 Modem busy：采集器在身份阶段阻塞于 /dev/sdiag_nr | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` | — | 1.2.0 复查（2026-12-07）：不受影响，我们的采集器只用带超时的 AT+CGSN，不读 /dev/sdiag_nr。2026-12-09：上游以 #539 关闭 |
| dikeckaan/mu300-linux | Issue | [#502](https://github.com/dikeckaan/mu300-linux/issues/502) | PHY CP assert twice in 12.7 days; each reset costs 2 min of mobile data because the 300 s CP dump blocks it | — | — | 上游以已知限制关闭。复核：原厂 U30 Air vendor（20250702、20260819 两版）同样设 persist.vendor.sys.modem.save_dump=1，300 秒 dump 等待是原厂行为，按 AGENTS.md 以原厂为准不改；分析见 docs/MU300-ISSUES-501-502-WCN-PR8.zh-CN.md |
| dikeckaan/mu300-linux | Issue | [#505](https://github.com/dikeckaan/mu300-linux/issues/505) | Wi-Fi Direct (P2P GO) on the SC2355: two hostap fixes make a phone join | — | — | 上游以资料关闭（#555） |
| dikeckaan/mu300-linux | Issue | [#506](https://github.com/dikeckaan/mu300-linux/issues/506) | 提示引导已锁定 F50 存储版256GB 已经root安装了面具，F50SPV1.0.0B08 | — | — | 上游答复：锁定 bootloader 只是警告，不阻止安装；报告者用的是源码包，不是 Release；关闭 |
| dikeckaan/mu300-linux | Issue | [#508](https://github.com/dikeckaan/mu300-linux/issues/508) | F50 (5.4, OpenWrt): Wi-Fi LED (keyboard-backlight) never appears — leds-sc27xx-keypad is not autoloaded | — | — | 1.2.0 复查：只在上游的 5.4 厂商内核。我们的 6.18 用移植的 leds-sc27xx-kpled，按设备树（sprd,ump9620-keypad-led）自动绑定，U30 Air 上已确认；F50 没有实机验证 |
| dikeckaan/mu300-linux | Issue | [#513](https://github.com/dikeckaan/mu300-linux/issues/513) | V50 (MU3351): download-mode entry / U1TXD test point location — device has no power button | — | — | 上游关闭：没有 V50 的下载模式测试点资料 |
| dikeckaan/mu300-linux | Issue | [#563](https://github.com/dikeckaan/mu300-linux/issues/563) | install.ps1 refuses an adbkey.pub that has a NUL byte after the key | — | — | 我们提交的 issue（回复会话跟进）。上游 #566 已修（install.ps1），Fusion 不适用。上游 2026-12-09 以 #566 关闭 |
| dikeckaan/mu300-linux | Issue | [#564](https://github.com/dikeckaan/mu300-linux/issues/564) | Update from Windows: the vendor tarball has no parent directories under opt/mu300/android/apex | — | — | 我们提交的 issue（回复会话跟进）。上游 #568（未合并）在修，Fusion 不适用。上游 2026-12-09 以 #568 关闭；Fusion 不适用 |
| dikeckaan/mu300-linux | Issue | [#565](https://github.com/dikeckaan/mu300-linux/issues/565) | U30 Air (OpenWrt): after a held power key starts the device from the charging boot, the modem never comes up | — | — | 我们提交的 issue（回复会话跟进）；“充电模式下 bootloader 不加载基带”只是推测。上游 #569（未合并）在修；Fusion 的充电开机走 kano 的路径，下一轮 U30 Air 实测。上游 2026-12-09 以 #569 关闭；Fusion 的结论仍等下一轮 U30 Air 实测。2026-12-10 U30 Air 实测（fusion-1.2.2-batch12）：插着电关机进入充电模式，长按开机后基带和数据都起来了（androidboot.mode=charger，coldboot 的 modem_control 已就位）；Fusion 不受影响，见 docs/G5-REGRESSION.zh-CN.md |
| dikeckaan/mu300-linux | Release | [v2026.12.07.1](https://github.com/dikeckaan/mu300-linux/releases/tag/v2026.12.07.1) | MU300 Linux v2026.12.07.1 | — | — | 上游发布，内容见同期 PR |
| dikeckaan/mu300-linux | Release | [v2026.12.08.1](https://github.com/dikeckaan/mu300-linux/releases/tag/v2026.12.08.1) | MU300 Linux v2026.12.08.1 | — | — | 上游发布，内容见同期 PR |
| dikeckaan/mu300-linux | Release | [v2026.12.08.2](https://github.com/dikeckaan/mu300-linux/releases/tag/v2026.12.08.2) | MU300 Linux v2026.12.08.2 | — | — | 上游发布，内容见同期 PR |
| dikeckaan/mu300-linux | Release | [v2026.12.08.3](https://github.com/dikeckaan/mu300-linux/releases/tag/v2026.12.08.3) | MU300 Linux v2026.12.08.3 | — | — | 上游发布，内容见同期 PR |
| dikeckaan/mu300-linux | Release | [v2026.12.09.1](https://github.com/dikeckaan/mu300-linux/releases/tag/v2026.12.09.1) | MU300 Linux v2026.12.09.1 | — | — | 上游发布，只含 #559–#562，没有内核和驱动改动 |
| kanoqwq/mu300-linux | 提交 | [47a96b3289](https://github.com/kanoqwq/mu300-linux/commit/47a96b3289bdbf6386fc9010ab43731bc98a7410) | fix(luci): preserve official VPN menus and allow untrusted APK installs | `tools/release-ui-policy.py` | R3 | A1：网页安装默认跳过 APK 签名检查，与我们靠签名保证扩展来源的做法相反，不采用。用户 2026-12-05 按复查建议决定 |
| kanoqwq/mu300-linux | 提交 | [8355e49d8a](https://github.com/kanoqwq/mu300-linux/commit/8355e49d8a4f1c5ce46a1bbdf2ce8aae80e3eb03) | fix(wifi): allow IPv6 before DHCPv4 acquisition | `upstream/modules/sprd_wlan_combo/sc2355/tx.c` | — | 已有：等价修正，只差注释 |
| kanoqwq/mu300-linux | PR | [#2](https://github.com/kanoqwq/mu300-linux/pull/2) | fix(modem-log-drain): read spool-7-5 (slog_phy) as well as spool-5-5 | `rootfs/overlay/opt/mu300/bin/modem-log-drain` | — | 已有：modem-log-drain 已排空 spool-7-5 |
| kanoqwq/mu300-linux | PR | [#8](https://github.com/kanoqwq/mu300-linux/pull/8) | fix(wcn): serialize automatic dump/reset with powerdown | `upstream/modules/wcn_bsp/platform/wcn_procfs.c` | — | 已有：kano 已作为 72a3b21b 收进他的分支（reset_dump_safe 在我们的代码里） |
| kanoqwq/openwrt-tools | PR | [#7](https://github.com/kanoqwq/openwrt-tools/pull/7) | fix(android): 声明并申请 ACCESS_LOCAL_NETWORK（Android 17 局域网被默认阻断） | `328c62da` | — | 已有对应实现，不引入重复初始化 |
| kanoqwq/openwrt-tools | Release | [build-tools-e59c3f3](https://github.com/kanoqwq/openwrt-tools/releases/tag/build-tools-e59c3f3) | Installer build inputs e59c3f3 | — | — | 2026-11-25 发布，只是旧提交 e59c3f3 的构建输入，用不上 |
| kanoqwq/u30pro_openwrt | 提交 | [6924849133](https://github.com/kanoqwq/u30pro_openwrt/commit/692484913351347c766b71e3478eb8bbd893d967) | feat(u30pro): add native screen mini-games | — | — | 纯功能（U30 Pro 屏幕上的 6 个小游戏），批 4 再定。用户 2026-12-10 决定不采用（“小游戏就算了”） |
| kanoqwq/u30pro_openwrt | 提交 | [d35114fa20](https://github.com/kanoqwq/u30pro_openwrt/commit/d35114fa20611b9692da5ef5a491f9083d49f973) | fix(luci): preserve official VPN menus and allow untrusted APK installs | `tools/release-ui-policy.py` | R3 | A1：同上，不采用。用户 2026-12-05 按复查建议决定 |
| kanoqwq/u30pro_openwrt | PR | [#2](https://github.com/kanoqwq/u30pro_openwrt/pull/2) | feat: PD support for U30 Pro (UMP9651 Type-C base fix + 9V sink PDO) | `platforms/ums9632/docs/U30PRO-PD9-20261111.zh-CN.md` | — | 已有：作者自己关闭，kano 的 9 V PD 实现取代了它，UMP9651 基址修正已包含 |
| kanoqwq/u30pro_openwrt | PR | [#5](https://github.com/kanoqwq/u30pro_openwrt/pull/5) | openwrt: add U30 Pro boot switch dashboard | — | — | 我们的启动页对所有机型已有默认启动和切到 Android；“下次启动”的只读校验可作参考 |
| kanoqwq/u30pro_openwrt | Issue | [#3](https://github.com/kanoqwq/u30pro_openwrt/issues/3) | [F50 Pro] sprd-shell-thm 每 5 秒刷屏 reading wcn-thmzone failed | `platforms/ums9632/devices/u30pro/native/kernel/ums9632/overlay/drivers/unisoc_platform/thermal_sensor/u30pro_sprd_shell_thm.c` | — | 已有：WCN 读错误只在 debug 级输出 |
| kanoqwq/u30pro_openwrt | Release | [build-tools-78cfdd3](https://github.com/kanoqwq/u30pro_openwrt/releases/tag/build-tools-78cfdd3) | Native installer build inputs 78cfdd3（及 11-04 至 11-07 的其余 6 个 build-tools-* Release） | — | — | U2（2026-12-06，用户按复查建议决定）：旧 openwrt-tools 安装器的 Windows、macOS、Android 主机程序；Fusion 的主机程序由 installer/engine 构建（tools/fusion-host-set.py），不采用 |
