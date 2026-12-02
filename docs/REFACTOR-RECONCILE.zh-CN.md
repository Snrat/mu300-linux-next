# 根目录与 platforms/ums9632 的 217 个差异文件分类

> 只读分析结果。**事实**来自 git（提交、blob、三方比较）；**推断**为作者读 diff 后的判断，未经实机验证，在“建议处理”列和下文以“推断”标出。

## 1. 方法

1. 取 `git ls-tree -r HEAD` 中不在 `platforms/ums9632/` 与 `upstream/dikeckaan/` 下的路径 P，比较 `P` 与 `platforms/ums9632/P` 的 blob id，得到两侧都存在且不同的 217 个路径（与已知 2280/2063/217 一致）。
2. 历史事实：合并提交 d344fe53 的父提交为 52304adb（根线）、d0c03066（Pro 线）、0055d98f（第三棵树，本分析不用）。根线与 Pro 线有共同祖先 **29061dc8（2026-11-02）**；其后根线 72 个提交、Pro 线 76 个提交。Pro 线在合并前以原路径 P 存放文件，所以“Pro 侧最近提交”优先取合并后触碰 `platforms/ums9632/P` 的提交，没有则取 `git log d0c03066 -- P`（标“合并前”）。单独的 `git log -- platforms/ums9632/P` 只会看到合并提交 d344fe53。
3. 对每个文件做三方比较（基线 = 29061dc8）：
   - 仅根改：Pro 内容等于基线，根有后续改动 → 倾向 A（根专属硬件则 D）。
   - 仅Pro改：根等于基线 → 倾向 B（通用修复）或 D（Pro/UMS9632 专有）。
   - 双方改：用 `git merge-file` 判断能否干净合并，并统计“只在一侧出现的新增行数”（根独有 n / Pro 独有 m）。两边都有独有行 → C 或 D。
   - 分叉点后双方新增：基线没有此文件，两侧各自新增（多为同一功能的两份实现）。
4. 事实：两条线在合并前多次互相同步，“双方改”的文件里大量行是相同的；表中的“独有行”已排除相同行（按去重后的行比较，是近似值）。
5. 分类判断是推断。凡涉及电源/充电/射频/modem AT/启动/存储且无法确定哪边正确，一律归 F，并写明原因。

## 2. 统计

| 类 | 含义 | 数量 |
|---|---|---|
| A | 漂移，根目录较新 | 26 |
| B | 漂移，Pro 较新 | 23 |
| C | 两边各有独立修复，需合并 | 26 |
| D | 平台或机型差异 | 118 |
| E | 文档、测试或构建说明，内容合理分叉 | 15 |
| F | 不确定，需人工判断 | 9 |
| 合计 | | 217 |

按顶层目录分组：

| 顶层目录 | A | B | C | D | E | F | 小计 |
|---|---|---|---|---|---|---|---|
| android | 0 | 0 | 0 | 1 | 0 | 0 | 1 |
| boot | 0 | 0 | 0 | 0 | 0 | 1 | 1 |
| desktop | 1 | 1 | 0 | 5 | 0 | 0 | 7 |
| docs | 4 | 0 | 1 | 0 | 6 | 0 | 11 |
| kernel | 0 | 0 | 0 | 1 | 0 | 0 | 1 |
| openwrt | 5 | 5 | 11 | 26 | 3 | 1 | 51 |
| rootfs | 3 | 4 | 4 | 14 | 0 | 4 | 29 |
| tests | 7 | 12 | 10 | 44 | 1 | 2 | 76 |
| tools | 2 | 1 | 0 | 7 | 0 | 1 | 11 |
| upstream | 4 | 0 | 0 | 20 | 0 | 0 | 24 |
| (根目录文件) | 0 | 0 | 0 | 0 | 5 | 0 | 5 |

三方状态分布（事实）：仅根改 54，仅Pro改 43，双方改 92，分叉点后双方新增 28。

### 总体观察（推断）

- 根线独有的改动多为 V50/U30 Air/F50 机型分支（USB3 通道、modem loader、V50 选卡），Pro 独有的多为以 `/etc/mu300/platform==u30pro` 或 `model==f50pro` 门控的分支。合并成单份共享文件、按机型 profile 取分支是可行的（D）。
- `upstream/modules` 与 `upstream/port` 下的 UMS9620 内核源码，Pro 侧可能只是继承的旧副本：Pro 的产品内核在 `devices/u30pro/native/kernel/ums9632`（事实：其中自带 sipa_v3），AGENTS.md 写 Pro 用 AIC8800（事实）。推断这些副本未被 Pro 产品使用；删除前须确认没有 Pro 构建脚本引用（事实：`tools/build-openwrt-tf-magisk.sh` 有一处按 `upstream/modules/<wireless_driver>` 比较新旧）。
- `tools/build-release.py`、`tests/test_build_release.py`、`tools/build-layout.json` 两侧是不同的构建驱动实现，而不是同一文件的漂移；与 Fusion “按机型路由构建”（321d2c14）相关，需先决定统一入口。

## 3. 最需要人工判断的 10 个文件

| # | 路径 | 类 | 理由 |
|---|---|---|---|
| 1 | `boot/init` | F | 根新增 f50/v50 早期 USB 角色与 boot-os 选根；Pro 未改且另有 devices/u30pro/init。无法确认 Pro 是否仍执行此文件，涉及启动。 |
| 2 | `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/device-usb` | F | 根独有 227 行（UMS9620 TCA 翻转/重驱 lane 探测），Pro 独有 58 行（调用 /usr/sbin/u30pro-usb-role）；6 处冲突，涉及 Type-C 供电与数据角色。 |
| 3 | `rootfs/overlay/opt/mu300/bin/mu300-usb` | F | 根的 data-role 覆盖（要求 native Type-C 接口）与 Pro 交给 u30pro-usb-role 的语义不同；与 device-usb、device.js 同决。 |
| 4 | `rootfs/overlay/opt/mu300/bin/mu300-modemd` | F | modem AT 属主与 SMS 时隙归属：Pro 独有 65 行（原生 nr 通道、高轨），根独有 2 行；3 处冲突。Pro 的 AGENTS.md 对 NR0 事件入口有明确约束。 |
| 5 | `rootfs/overlay/opt/mu300/bin/mobile-data` | F | 数据承载建立：根（V50/U30 Air）与 Pro（原生 SIPC 属主不重开）各有独立修复，2 处冲突。 |
| 6 | `rootfs/overlay/opt/mu300/bin/modem-log-drain` | F | 根新增排空 spool-7-5（slog_phy），由 f50 实测支持；无法判断 UMS9632 是否存在同名通道。 |
| 7 | `tools/keys/mu300-keys.c` | F | 仅充电开机 LED 重绘（根）与 PD 硬复位期间 power-good 丢失的处理（Pro）；2 处冲突，涉及充电；配套 tests/test_charge_keys.py。 |
| 8 | `rootfs/overlay/opt/mu300/bin/mu300-sysd` | C | 键位事件：根按 V50 KEY_FN(464)，Pro 按 F50 Pro KEY_HOME(102)；3 处冲突，涉及关机/电源键语义。 |
| 9 | `openwrt/patch-hostapd-sae.py` | C | 两侧各自重写 SAE/hostapd 补丁，2 处冲突，关乎 Wi-Fi 安全；需人工合并并用补丁布局测试验证。 |
| 10 | `rootfs/overlay/opt/mu300/bin/mu300-v50-sim` | C | 根在原 V50 脚本上加 eUICC 守卫（独有 108 行），Pro 删去 214 行改用 mu300-physical-sim；同一问题的两种重构，涉及 SIM 路由。 |

另有两个 F 随上面决定：`tests/test_charge_keys.py`、`tests/test_usb_management.py`。

## 4. 分目录明细

列：路径 | 分类 | 依据（事实：根侧、Pro 侧最近一次相关提交的短哈希与主题；三方状态；独有行数）| 建议处理（推断）。Pro 侧标“(合并前)”表示最近提交来自 d0c03066 线，否则是合并后提交。

### android（1）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `android/magisk/mu300-linux-switch/bootchain.sh` | D | 根 494958b5 fix(installer): recognize M3 across MU300 ins…；Pro 37bba73a fix(installer): skip inconsistent stock SIM s…(合并前)；双方改，根独有0/Pro独有5行 | Pro 多 MU3356/F50 Pro 的 ums9632 平台校验分支，根为其子集；以机型到平台白名单表达 |

### boot（1）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `boot/init` | F | 根 cc6ccf1f release: establish MU300 Fusion preview basel…；Pro b7cae0c9 release: establish MU300 Fusion preview basel…(合并前)；仅根改，根独有30/Pro独有0行 | 根新增 f50/v50 早期 USB 角色与 boot-os 选根逻辑，Pro 未改；Pro 另有 devices/u30pro/init。无法确认 Pro 是否仍执行此文件，涉及启动 |

### desktop（7）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `desktop/START-HERE.md` | A | 根 dad5a84f Offer a portable Fusion installer for Windows…；Pro f59a2968 fix: align U30 Air stock power and recovery a…(合并前)；仅根改，根独有2/Pro独有0行 | 根的便携安装器说明较新，Pro 缺；以根为准 |
| `desktop/android-image.sh` | D | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有5行 | Pro 按 /etc/mu300/platform==u30pro 改查 map.tsv/u30-modemd；根未改。用平台 profile 分支 |
| `desktop/boot_image.py` | D | 根 fe52afe3 Add UFS installation and resumable online F2F…；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有4行 | Pro 多 U30 Pro 原生存储引导标记与 android 槽位文件；根自分叉未改。用平台 profile 分支 |
| `desktop/installer.py` | D | 根 8e786545 Build Fusion generic installers without build…；Pro 8e786545 Build Fusion generic installers without build…；双方改，根独有0/Pro独有48行 | Pro 为超集：原生 U30 Pro 安装流程(+48 独有行)；根无独有行。安装器重构按机型分派 |
| `desktop/local-update.sh` | D | 根 6f6242b8 feat(buttons): configure short double and lon…；Pro 48bd1b70 feat(buttons): configure press actions and re…(合并前)；双方改，根独有0/Pro独有56行 | Pro 多 u30pro 原生更新分支(+56 独有行)，根无独有行；用平台 profile 分支 |
| `desktop/package.py` | D | 根 dad5a84f Offer a portable Fusion installer for Windows…；Pro dad5a84f Offer a portable Fusion installer for Windows…；双方改，根独有0/Pro独有8行 | Pro 为超集(原生包名/校验)，根无独有行；与 installer.py 同步处理 |
| `desktop/prepare-tools.py` | B | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 430d2b43 build: assemble U30 Pro releases from pinned …(合并前)；仅Pro改，根独有0/Pro独有11行 | Pro 引入 tools/target-root.py 解析目标文件(含 usr 合并布局)，根未改；该辅助脚本仅在 Pro 树 |

### docs（11）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `docs/AGENT-BUILD.zh-CN.md` | E | 根 0ed52647 build: ship shared signed Android host in ful…；Pro dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；仅Pro改，根独有0/Pro独有30行 | Agent 构建手册：根与 Pro 面向不同构建主机，各保留；去重共同段 |
| `docs/BUILD.md` | A | 根 15d086bc fix: validate firmware ABI and avoid idle SMS…；Pro 35a1c550 fix(tf): harden installer, slot boot and dash…(合并前)；仅根改，根独有2/Pro独有0行 | Pro 缺根后来加的 modem-loader 构建步骤；以根为准 |
| `docs/DATA-ROAMING-20261103.zh-CN.md` | E | 根 e6d4d589 feat:支持电量历史查看和统计功能；Pro 856114db feat:支持电量历史查看和统计功能(合并前)；分叉点后双方新增，根独有25/Pro独有51行 | 两边各自记录同一功能的验证过程，Pro 含 U30 Pro 实机段；保留 Pro 段为平台附注 |
| `docs/FINDINGS.md` | A | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 04e60232 Remove legacy call helpers, DSP reservation a…(合并前)；仅根改，根独有20/Pro独有0行 | 根为追加型日志，Pro 缺根 11-09 起 24 行；以根为准 |
| `docs/FUSION-RELEASE.zh-CN.md` | A | 根 8e786545 Build Fusion generic installers without build…；Pro b7cae0c9 release: establish MU300 Fusion preview basel…(合并前)；分叉点后双方新增，根独有1/Pro独有0行 | 根的第一轮基线历史记录，Pro 缺根新增的指向说明 |
| `docs/INCOMING-CALL-ALERTS.zh-CN.md` | E | 根 71df27e0 feat: add eUICC management, call alerts and V…；Pro 5c5339b8 feat: integrate eUICC, call alerts and Pro ca…(合并前)；分叉点后双方新增，根独有0/Pro独有36行 | 两边各自记录同一功能的验证过程，Pro 含 U30 Pro 实机段；保留 Pro 段为平台附注 |
| `docs/LOCAL-BUILD.zh-CN.md` | E | 根 82c969c0 fix: support explicit AP scans and refresh OT…；Pro dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；双方改，根独有4/Pro独有97行 | Agent 构建手册：根与 Pro 面向不同构建主机，各保留；去重共同段 |
| `docs/NATIVE-KERNEL-APK.zh-CN.md` | E | 根 adfa25ba fix(packages): restore armsr package policy a…；Pro be0e4816 fix(packages): restore armsr metadata and reb…(合并前)；分叉点后双方新增，根独有6/Pro独有34行 | 两边各自记录同一功能的验证过程，Pro 含 U30 Pro 实机段；保留 Pro 段为平台附注 |
| `docs/PRODUCT-FORM.zh-CN.md` | E | 根 71df27e0 feat: add eUICC management, call alerts and V…；Pro a03a43a7 fix: preserve upgrade identity and Wi-Fi sett…(合并前)；分叉点后双方新增，根独有0/Pro独有33行 | 两边各自记录同一功能的验证过程，Pro 含 U30 Pro 实机段；保留 Pro 段为平台附注 |
| `docs/U30AIR-CHARGER-BOOT-20261019.zh-CN.md` | A | 根 15d086bc fix: validate firmware ABI and avoid idle SMS…；Pro 85d72fa9 feat: add U30 Air charger boot policy and sel…(合并前)；仅根改，根独有11/Pro独有0行 | U30 Air 专用文档；Pro 缺后来对 loader 白名单的修订；以根为准，移入 UMS9620 文档目录 |
| `docs/WIFI-CONFIG-PRESERVATION.zh-CN.md` | C | 根 e7a9d06c fix: preserve wireless settings across update…；Pro a03a43a7 fix: preserve upgrade identity and Wi-Fi sett…(合并前)；分叉点后双方新增，根独有23/Pro独有25行 | 两侧各写一份无线配置保留调查，Pro 加充电动画修复；合并为一篇 |

### kernel（1）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `kernel/mu300-linux.fragment` | D | 根 09593e87 build: enable nftables NFQUEUE support；Pro 04e60232 Remove legacy call helpers, DSP reservation a…(合并前)；仅根改，根独有3/Pro独有0行 | 根改 NFT_QUEUE 等 mainline 内核配置；Pro 内核为 devices/u30pro/native/kernel/ums9632，推断此片段不适用于 Pro。放 UMS9620 overlay |

### openwrt（51）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `openwrt/build-rootfs.sh` | A | 根 dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；Pro dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；双方改，根独有51/Pro独有2行 | 根较新：OpenWrt 25.12.6、apk 路径可覆盖、主机架构处理；Pro 仍 25.12.5 相关片段 |
| `openwrt/luci-app-mu300/Makefile` | A | 根 f8e748cb feat(mu300): add traffic controls and full DN…；Pro 832c9379 feat(pro): deliver full DNS and traffic manag…(合并前)；双方改，根独有5/Pro独有1行 | 根 PKG_RELEASE=28 与新增依赖；Pro 为 27 |
| `openwrt/luci-app-mu300/README.md` | E | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 5c5339b8 feat: integrate eUICC, call alerts and Pro ca…(合并前)；仅Pro改，根独有0/Pro独有4行 | Pro 增加 U30 Pro 电量/充电状态通知说明 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/buttons.js` | D | 根 c0b0addb fix: refine button dispatch, SIM switching an…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；分叉点后双方新增，根独有5/Pro独有20行 | Pro 增 home 按钮循环 cycle 选项(f50pro/u30pro)；根无 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/common.js` | C | 根 eadb8cad Keep CSV actions distinct from JSON backup af…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有58/Pro独有36行 | 根与 Pro 在 common.js 各 36~58 独有行(视图选择/SIM 选择器)，6 处冲突 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/cpu-cores.js` | D | 根 c1293746 feat: add CPU core controls and improve MU300…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；仅Pro改，根独有0/Pro独有10行 | Pro 加 TEE 要求 CPU0 保持在线(UMS9632)；按平台 profile 与 core.required_online 表达 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/nfc.js` | D | 根 144f2582 feat:nfc开关；Pro 73d7c61b fix(pro): correct NFC personal modes and AIC …(合并前)；分叉点后双方新增，根独有2/Pro独有14行 | Pro 加原生 NFC 内容状态(u30pro/f50pro)；根只有开/关 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/sim-radio.js` | D | 根 0043a5d8 Add single-standby radio policy and gate dial…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有22行 | Pro 把 SIM 名改为内置/外置并放宽 dsds 不支持文案；机型 profile 提供名称 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/apn.js` | B | 根 ad7296c6 feat: add traffic CSV and improve cellular da…；Pro c83f30ab feat: add traffic CSV and fix Pro SIM data re…(合并前)；双方改，根独有0/Pro独有18行 | Pro 让 APN 页跟随 data_sim 而非仪表盘所选卡；通用修复，根缺 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/battery.js` | D | 根 e6d4d589 feat:支持电量历史查看和统计功能；Pro e35cd6b0 fix: complete U30 Pro charge isolation and ch…(合并前)；分叉点后双方新增，根独有2/Pro独有3行 | RPC 对象 unisoc-battery-history 与 u30pro.battery 不同；平台 profile 提供对象名 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/cpu.js` | D | 根 fb0b28e7 feat: add reusable diff indexes and preserve …；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有3行 | Pro 加 UMS9632 CPU 电压域数(2 域)；根固定 3 域 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/device.js` | C | 根 6f6242b8 feat(buttons): configure short double and lon…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有12/Pro独有13行 | 根有 USB 角色/速率 UI，Pro 去掉 usb-role 开关并增 NFC/按钮；5 处冲突，随 device-usb 一并决定 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/home.js` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有1/Pro独有13行 | Pro 加高轨(high-rail)通知与轮询回调；UMS9632 专有 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/locks.js` | D | 根 e6d4d589 feat:支持电量历史查看和统计功能；Pro 4e86b23d fix: harden Pro SDIO and SIPA, restore networ…(合并前)；双方改，根独有0/Pro独有12行 | Pro 加 EN-DC 延后生效(UMS9632 NR 设置仅在 NR 模式下可写)；按平台 profile |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/sim.js` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有12/Pro独有39行 | V50 配对选卡 vs Pro 物理卡(physical_sim_get)；各自实现按机型选 |
| `openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/traffic.js` | A | 根 eadb8cad Keep CSV actions distinct from JSON backup af…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有99/Pro独有2行 | 根新增流量 CSV/策略/控件，Pro 缺 |
| `openwrt/luci-app-mu300/lmo/mu300.en.lmo` | E | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有0/Pro独有0行 | 生成物(由 po 编译)；根与 Pro 的 po 不同故二进制不同，不应入库分叉，应由构建生成 |
| `openwrt/luci-app-mu300/lmo/mu300.tr.lmo` | E | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有0/Pro独有0行 | 生成物(由 po 编译)；根与 Pro 的 po 不同故二进制不同，不应入库分叉，应由构建生成 |
| `openwrt/luci-app-mu300/po/en/mu300.po` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有0/Pro独有88行 | Pro 另有 88 条 Pro 功能译文，根无独有；以并集为共用 po |
| `openwrt/luci-app-mu300/po/tr/mu300.po` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有0/Pro独有88行 | Pro 另有 88 条 Pro 功能译文，根无独有；以并集为共用 po |
| `openwrt/luci-app-mu300/root/etc/hotplug.d/net/90-unisoc-usb-host` | D | 根 8b7c9d85 wip(usb3): checkpoint F50 lane recovery and p…；Pro efa034df fix(tf): mark USB control scripts executable(合并前)；仅根改，根独有5/Pro独有0行 | 根新增 USB 链路 probe-lanes(UMS9620 TCA 翻转/重驱)；Pro 无此硬件路径。按平台 profile 门控 |
| `openwrt/luci-app-mu300/root/etc/hotplug.d/power_supply/75-mu300-charge` | D | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro e35cd6b0 fix: complete U30 Pro charge isolation and ch…(合并前)；仅Pro改，根独有0/Pro独有6行 | 充电门控：Pro 增 u30pro 并排除 f50pro；根仅 u30air。机型 profile 判断 |
| `openwrt/luci-app-mu300/root/etc/init.d/mu300-charge` | D | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有2行 | 充电门控：Pro 增 u30pro 并排除 f50pro；根仅 u30air。机型 profile 判断 |
| `openwrt/luci-app-mu300/root/usr/libexec/rpcd/mu300dash` | C | 根 ecab2ea9 Repair offline regressions on Fedora test hos…；Pro ecab2ea9 Repair offline regressions on Fedora test hos…；双方改，根独有12/Pro独有8行 | 根加流量导出/导入/策略，Pro 加 physical_sim_get 与按键 RPC；合并 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/action` | B | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有0/Pro独有4行 | Pro 对 ifup/ifdown 结果做检查并报错；通用修复 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/buttons.py` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；分叉点后双方新增，根独有8/Pro独有25行 | Pro 增 home 按钮循环 cycle 选项(f50pro/u30pro)；根无 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` | D | 根 ad7296c6 feat: add traffic CSV and improve cellular da…；Pro c83f30ab feat: add traffic CSV and fix Pro SIM data re…(合并前)；双方改，根独有0/Pro独有5行 | V50 配对选卡 vs Pro 物理卡(physical_sim_get)；各自实现按机型选 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/charge.uc` | D | 根 85d72fa9 feat: add U30 Air charger boot policy and sel…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有9行 | 充电门控：Pro 增 u30pro 并排除 f50pro；根仅 u30air。机型 profile 判断 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cpu-cores.uc` | D | 根 c1293746 feat: add CPU core controls and improve MU300…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；仅Pro改，根独有0/Pro独有20行 | Pro 加 TEE 要求 CPU0 保持在线(UMS9632)；按平台 profile 与 core.required_online 表达 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cpu-voltage.uc` | D | 根 29061dc8 feat: validate SML voltage controls across fi…；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有19行 | Pro 加 UMS9632 CPU 电压域数(2 域)；根固定 3 域 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/data-sim` | C | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有4/Pro独有21行 | 两侧各改 data-sim：根 v50-pair，Pro u30pro-card 与 f50pro 校验；2 处冲突 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/device-usb` | F | 根 dcf5dc40 feat(usb): add battery-only automatic and for…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有227/Pro独有58行 | 根为 UMS9620 data-role/auto 与 native controls，Pro 把 usb 交给 u30pro-usb-role(UMS9632 原生)；两套语义互不兼容，涉及 USB/Type-C 供电，无法判断 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/hotspot` | B | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有5行 | Pro 对 ifup/ifdown 结果做检查并报错；通用修复 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock` | D | 根 f8e748cb feat(mu300): add traffic controls and full DN…；Pro 832c9379 feat(pro): deliver full DNS and traffic manag…(合并前)；双方改，根独有0/Pro独有15行 | Pro 加 EN-DC 延后生效(UMS9632 NR 设置仅在 NR 模式下可写)；按平台 profile |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/lock-apply.sh` | D | 根 b8d4f222 feat: add OTA diff tools and shared installat…；Pro 4e86b23d fix: harden Pro SDIO and SIPA, restore networ…(合并前)；仅Pro改，根独有0/Pro独有49行 | Pro 加 EN-DC 延后生效(UMS9632 NR 设置仅在 NR 模式下可写)；按平台 profile |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/nfc` | D | 根 1ebe6dd0 fix(nfc): latch disabled state and refresh sa…；Pro 73d7c61b fix(pro): correct NFC personal modes and AIC …(合并前)；分叉点后双方新增，根独有1/Pro独有11行 | Pro 加原生 NFC 内容状态(u30pro/f50pro)；根只有开/关 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/power-supply.sh` | D | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 5c5339b8 feat: integrate eUICC, call alerts and Pro ca…(合并前)；仅Pro改，根独有0/Pro独有11行 | 充电门控：Pro 增 u30pro 并排除 f50pro；根仅 u30air。机型 profile 判断 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/product-form` | D | 根 e7a9d06c fix: preserve wireless settings across update…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；分叉点后双方新增，根独有2/Pro独有2行 | 根 V50 product-form 范围 range(6)，Pro 为 f50pro range(7) 且含 u30pro；机型表由 profile 给 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/sms-forward` | B | 根 553381cb feat(sms): consolidate forwarding into expand…；Pro e0ab8989 feat(sms): consolidate forwarding into expand…(合并前)；双方改，根独有0/Pro独有2行 | Pro 对 ifup/ifdown 结果做检查并报错；通用修复 |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic` | C | 根 12b09e4d Integrate MU300 PR #6 with separate JSON back…；Pro 77f17fa4 feat: complete Wi-Fi relay and refine buttons…(合并前)；双方改，根独有25/Pro独有19行 | 两侧各自扩展流量服务(根 CSV/policy，Pro 与 plan_name 统计) |
| `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/traffic-core.uc` | A | 根 12b09e4d Integrate MU300 PR #6 with separate JSON back…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有77/Pro独有0行 | 根新增流量 CSV/策略/控件，Pro 缺 |
| `openwrt/luci-app-mu300/root/usr/share/luci/menu.d/luci-app-mu300.json` | C | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有1/Pro独有1行 | 根加流量导出/导入/策略，Pro 加 physical_sim_get 与按键 RPC；合并 |
| `openwrt/luci-app-mu300/root/usr/share/rpcd/acl.d/luci-app-mu300.json` | C | 根 12b09e4d Integrate MU300 PR #6 with separate JSON back…；Pro 832c9379 feat(pro): deliver full DNS and traffic manag…(合并前)；双方改，根独有4/Pro独有3行 | 根加流量导出/导入/策略，Pro 加 physical_sim_get 与按键 RPC；合并 |
| `openwrt/luci-app-mu300/root/usr/share/ucode/mu300/dash.uc` | C | 根 b35932ab fix: scope traffic pools by SIM and handle U3…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有2/Pro独有53行 | 根加 traffic_slot 视图，Pro 加已确认空卡在 RF 关闭后仍可见；两者独立 |
| `openwrt/overlay/etc/init.d/mu300-hw` | A | 根 b91e2974 perf(mu300): shorten normal startup and inclu…；Pro ac21653d fix:u30air boot led(合并前)；仅根改，根独有28/Pro独有0行 | 根把 extra-modules/zram/NFC 放后台并做 iw reg 判断；Pro 未改。通用启动编排，核对 Pro 无顺序依赖 |
| `openwrt/overlay/etc/init.d/mu300-vendor` | D | 根 71df27e0 feat: add eUICC management, call alerts and V…；Pro b2876096 openwrt: event-driven cellular lease renewal,…(合并前)；仅根改，根独有5/Pro独有0行 | 根 V50 启动前 product-form boot；仅 V50 分支，Pro 不需要。保持 device==v50 判断 |
| `openwrt/overlay/etc/uci-defaults/90-mu300` | D | 根 495c820f fix(f50): default the Wi-Fi indicator brightn…；Pro 2af101f8 feat: complete U30 Air power, LED and PD dock…(合并前)；仅根改，根独有3/Pro独有0行 | 根按机型把 F50 Wi-Fi 灯默认亮度设 55；改为机型 profile 默认值(Pro 机型另配) |
| `openwrt/overlay/lib/netifd/proto/mu300cell.sh` | B | 根 a949f668 Preserve carrier IPv6 DNS in the Fusion netif…；Pro a949f668 Preserve carrier IPv6 DNS in the Fusion netif…；双方改，根独有1/Pro独有9行 | Pro 加 URC 参数并先设 router 模式再启 addrconf；根仅差一参数，Pro 较新 |
| `openwrt/overlay/www/luci-static/resources/view/system/leds.js` | C | 根 495c820f fix(f50): default the Wi-Fi indicator brightn…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有2/Pro独有33行 | 根 F50 Wi-Fi 亮度默认 55，Pro 加 F50 Pro 颜色控件与翻译；两者独立，合并 |
| `openwrt/patch-hostapd-sae.py` | C | 根 c22c9b40 Adapt Fusion Wi-Fi package patches to OpenWrt…；Pro c22c9b40 Adapt Fusion Wi-Fi package patches to OpenWrt…；双方改，根独有22/Pro独有140行 | 两侧各改 SAE/hostapd 补丁(根按频段传 band，Pro 抽出 insert_import)；有重叠冲突，关乎 Wi-Fi 安全，需人工合并并跑补丁布局测试 |
| `openwrt/patches/wifi-scripts-no-dfs.patch` | C | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 616d9560 fix:dfs keep 36 ch(合并前)；仅根改，根独有35/Pro独有0行 | 根把 chanlist 频段过滤(dikeckaan#432)并入 no-dfs 补丁，Pro 另立 wifi-scripts-chanlist-band.patch；两种实现需统一 |

### rootfs（29）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `rootfs/assemble.sh` | D | 根 15d086bc fix: validate firmware ABI and avoid idle SMS…；Pro 29061dc8 feat: validate SML voltage controls across fi…(合并前)；仅根改，根独有4/Pro独有0行 | 根在组装时拷入 modem-loader-patch(U30 Air 专用)；Pro 无此件。仅 U30 Air 机型要求该输入 |
| `rootfs/overlay/opt/mu300/bin/android-vendor-start` | D | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro fe52afe3 Add UFS installation and resumable online F2F…(合并前)；仅根改，根独有4/Pro独有0行 | 根 V50 在 modem_control 前 preinit；仅 V50 分支。保持 device==v50 判断 |
| `rootfs/overlay/opt/mu300/bin/led-status` | D | 根 495c820f fix(f50): default the Wi-Fi indicator brightn…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有3/Pro独有8行 | 根加 U30 Air 关机红灯锁存；Pro 把 F50 Pro 委托给 f50pro-leds。两者按机型各取 |
| `rootfs/overlay/opt/mu300/bin/mobile-data` | F | 根 a949f668 Preserve carrier IPv6 DNS in the Fusion netif…；Pro a949f668 Preserve carrier IPv6 DNS in the Fusion netif…；双方改，根独有7/Pro独有23行 | 数据承载建立：根 V50/U30Air 路径与 Pro 原生 SIPC 属主(不重开)各有独立修复，有 2 处冲突，涉及数据通路 |
| `rootfs/overlay/opt/mu300/bin/modem-log-drain` | F | 根 869f3526 modem-log-drain: read spool-7-5 (slog_phy) as…；Pro 37217055 Drain the modem's log channel, and write down…(合并前)；仅根改，根独有36/Pro独有0行 | 根新增同时排空 slog_phy 第二通道(f50 实测)；Pro 未改。不知 UMS9632 是否有 spool-7-5，涉及调制解调器，无法判断 |
| `rootfs/overlay/opt/mu300/bin/mu300-at` | D | 根 fe52afe3 Add UFS installation and resumable online F2F…；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有3行 | Pro 的 at-daemon 仅模式 + 锁目录清理；锁清理为通用修复，仅模式分支为 u30pro |
| `rootfs/overlay/opt/mu300/bin/mu300-buttons` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 0877b11a Add internal uninstall workflow and refresh p…(合并前)；仅根改，根独有4/Pro独有0行 | 根在 U30 Air 关机时点红灯呼吸；Pro 无此机型。机型 profile 门控 |
| `rootfs/overlay/opt/mu300/bin/mu300-data-sim` | C | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有8/Pro独有4行 | 两侧各改 data-sim：根 v50-pair，Pro u30pro-card 与 f50pro 校验；2 处冲突 |
| `rootfs/overlay/opt/mu300/bin/mu300-device` | D | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有3行 | Pro 在 /etc/mu300/platform==u30pro 时返回 u30pro；机型识别入口，由平台 profile 决定 |
| `rootfs/overlay/opt/mu300/bin/mu300-dual-radio` | D | 根 0043a5d8 Add single-standby radio policy and gate dial…；Pro 96a594bc fix: correct U30 Pro SIM status and dashboard…(合并前)；仅Pro改，根独有0/Pro独有15行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `rootfs/overlay/opt/mu300/bin/mu300-led` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有35/Pro独有4行 | 根加 U30 Air 关机红灯锁存；Pro 把 F50 Pro 委托给 f50pro-leds。两者按机型各取 |
| `rootfs/overlay/opt/mu300/bin/mu300-modem-coldboot` | D | 根 15d086bc fix: validate firmware ABI and avoid idle SMS…；Pro 85d72fa9 feat: add U30 Air charger boot policy and sel…(合并前)；仅根改，根独有3/Pro独有0行 | 根改为按 ELF 指令定位 U30 Air modem_control 补丁(取代哈希+固定偏移白名单)；U30 专用，Pro 副本仍旧法但不应被调用。U30 Air 专用 |
| `rootfs/overlay/opt/mu300/bin/mu300-modemd` | F | 根 8e786545 Build Fusion generic installers without build…；Pro 8e786545 Build Fusion generic installers without build…；双方改，根独有2/Pro独有65行 | 涉及 modem AT 属主与 SMS 时隙归属：Pro(+65 独有，原生 nr 通道、高轨)与根(信号队列)独立演进，有 3 处冲突，不能凭文本取舍 |
| `rootfs/overlay/opt/mu300/bin/mu300-platform-config` | D | 根 8e786545 Build Fusion generic installers without build…；Pro 8e786545 Build Fusion generic installers without build…；仅Pro改，根独有0/Pro独有3行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `rootfs/overlay/opt/mu300/bin/mu300-radio-allowed` | D | 根 0043a5d8 Add single-standby radio policy and gate dial…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有3行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `rootfs/overlay/opt/mu300/bin/mu300-sim-env` | D | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有0/Pro独有2行 | Pro 超集：u30pro 的 SIM URC 路径；根无独有行 |
| `rootfs/overlay/opt/mu300/bin/mu300-sim-radio` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有13/Pro独有4行 | Pro 的 supports_dsds 含 u30pro；根在 V50 走单射频。DSDS 机型表放 profile |
| `rootfs/overlay/opt/mu300/bin/mu300-sysd` | C | 根 8e786545 Build Fusion generic installers without build…；Pro 8e786545 Build Fusion generic installers without build…；双方改，根独有35/Pro独有12行 | 键位/事件：根按 V50 KEY_FN(464)、spawn 回调；Pro 按 F50 Pro KEY_HOME(102)；3 处冲突，合并并以机型表选键 |
| `rootfs/overlay/opt/mu300/bin/mu300-update` | C | 根 321d2c14 Route Fusion builds by model and record all P…；Pro 321d2c14 Route Fusion builds by model and record all P…；双方改，根独有0/Pro独有1行 | 各自加了不同的更新保留项(根 +20、Pro +21)，有共同提交 |
| `rootfs/overlay/opt/mu300/bin/mu300-usb` | F | 根 dcf5dc40 feat(usb): add battery-only automatic and for…；Pro bc86739b fix:适配u30pro多卡策略、适配nfc、优化屏幕交互(合并前)；双方改，根独有19/Pro独有6行 | 根为 UMS9620 data-role/auto 与 native controls，Pro 把 usb 交给 u30pro-usb-role(UMS9632 原生)；两套语义互不兼容，涉及 USB/Type-C 供电，无法判断 |
| `rootfs/overlay/opt/mu300/bin/mu300-v50-sim` | C | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro bc86739b fix:适配u30pro多卡策略、适配nfc、优化屏幕交互(合并前)；双方改，根独有108/Pro独有4行 | 根 eUICC 守卫/验证与 Pro 重构为 mu300-physical-sim 并行演进；根保留 V50 实现 |
| `rootfs/overlay/opt/mu300/bin/mu300-wifi-band` | B | 根 156be1c6 fix(wifi): default hotspot country to CN；Pro bccba30d fix(wifi): default hotspot country to CN(合并前)；双方改，根独有0/Pro独有24行 | Pro 记忆旧频段/带宽、AX 宽度检查，根仅改默认国家码 |
| `rootfs/overlay/opt/mu300/bin/openwrt-wifi-config` | B | 根 e7a9d06c fix: preserve wireless settings across update…；Pro a03a43a7 fix: preserve upgrade identity and Wi-Fi sett…(合并前)；双方改，根独有0/Pro独有3行 | Pro 多 3 行保留 Wi-Fi 配置修复，根无独有 |
| `rootfs/overlay/opt/mu300/bin/wifi-ready` | A | 根 8e786545 Build Fusion generic installers without build…；Pro 8e786545 Build Fusion generic installers without build…；仅根改，根独有21/Pro独有0行 | 根较新：区分 pending/failed，避免开机拆掉 netifd 待处理工作；Pro 未更新。通用无线就绪检查，核对 AIC8800 |
| `rootfs/overlay/opt/mu300/bin/wifi-start` | A | 根 b91e2974 perf(mu300): shorten normal startup and inclu…；Pro f0b5ad43 feat: backport event-driven MU300 services an…(合并前)；仅根改，根独有8/Pro独有0行 | 根较新：100ms 轮询 wlan0，保持 30 秒预算；Pro 仍每秒轮询 |
| `rootfs/overlay/opt/mu300/lib/modemd-service.sh` | D | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有0/Pro独有19行 | Pro 超集：u30pro 原生 bank 布局(nr2/nr0) 与 nr5/nr3 镜像；根无独有行 |
| `rootfs/overlay/opt/mu300/lib/registration.sh` | B | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有0/Pro独有6行 | Pro 先使旧卡快照失效再收 CEREG 提示；根无独有行 |
| `rootfs/overlay/opt/mu300/lib/v50-card.sh` | A | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 5c5339b8 feat: integrate eUICC, call alerts and Pro ca…(合并前)；双方改，根独有6/Pro独有0行 | 根重命名 v50_detected_board_id；Pro 缺 |
| `rootfs/overlay/usr/share/ucode/mu300/registration.uc` | B | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有0/Pro独有8行 | Pro 先使旧卡快照失效再收 CEREG 提示；根无独有行 |

### tests（76）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `tests/README.md` | E | 根 ecab2ea9 Repair offline regressions on Fedora test hos…；Pro f59a2968 fix: align U30 Air stock power and recovery a…(合并前)；仅根改，根独有17/Pro独有0行 | 测试说明随运行环境与平台不同；根较新(SELinux/ext4 runner)，合并为一篇 |
| `tests/boot_settings_target.sh` | B | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；分叉点后双方新增，根独有0/Pro独有5行 | Pro 的测试环境修补(私有 /proc、sync 桩)，通用 |
| `tests/bq256xx_stock_cv.py` | D | 根 115621f5 fix: handle BQ battery metadata lookup and cl…；Pro b4748534 fix u30air stock charging detection and PD re…(合并前)；仅根改，根独有10/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |
| `tests/browser_forward_results.py` | B | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 5c5339b8 feat: integrate eUICC, call alerts and Pro ca…(合并前)；仅Pro改，根独有0/Pro独有8行 | Pro 加通话转发回归，根无独有 |
| `tests/buttons_rpc_http.py` | D | 根 c0b0addb fix: refine button dispatch, SIM switching an…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；分叉点后双方新增，根独有0/Pro独有5行 | Pro 增 home 按钮循环 cycle 选项(f50pro/u30pro)；根无 |
| `tests/cpu_cores_browser.py` | D | 根 cc0ecce7 feat: add CPU0 idle controls and reduce backg…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；仅Pro改，根独有0/Pro独有31行 | Pro 加 TEE 要求 CPU0 保持在线(UMS9632)；按平台 profile 与 core.required_online 表达 |
| `tests/cpu_cores_fixture.sh` | D | 根 c1293746 feat: add CPU core controls and improve MU300…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；仅Pro改，根独有0/Pro独有40行 | Pro 加 TEE 要求 CPU0 保持在线(UMS9632)；按平台 profile 与 core.required_online 表达 |
| `tests/cpu_voltage_fixture.sh` | D | 根 fb0b28e7 feat: add reusable diff indexes and preserve …；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有3行 | Pro 加 UMS9632 CPU 电压域数(2 域)；根固定 3 域 |
| `tests/dashboard_battery_history.py` | D | 根 e6d4d589 feat:支持电量历史查看和统计功能；Pro e35cd6b0 fix: complete U30 Pro charge isolation and ch…(合并前)；分叉点后双方新增，根独有9/Pro独有14行 | RPC 对象 unisoc-battery-history 与 u30pro.battery 不同；平台 profile 提供对象名 |
| `tests/dashboard_cache_browser.py` | C | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有0/Pro独有12行 | 两侧各自扩展流量服务(根 CSV/policy，Pro 与 plan_name 统计) |
| `tests/dashboard_charge_layout.py` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 8f1b7ced fix: harden modem events, wireless settings a…(合并前)；双方改，根独有1/Pro独有1行 | RPC 对象 unisoc-battery-history 与 u30pro.battery 不同；平台 profile 提供对象名 |
| `tests/dashboard_equipment_browser.py` | B | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有0/Pro独有1行 | Pro 的测试夹具改进；根无独有行 |
| `tests/dashboard_lock_jobs.js` | C | 根 75caf3d3 Repair Fusion storage and platform test fixtu…；Pro 4e86b23d fix: harden Pro SDIO and SIPA, restore networ…(合并前)；双方改，根独有3/Pro独有15行 | 两侧各改夹具(根断言 slot 参数，Pro 增 sim_get) |
| `tests/dashboard_nfc.py` | D | 根 144f2582 feat:nfc开关；Pro 73d7c61b fix(pro): correct NFC personal modes and AIC …(合并前)；分叉点后双方新增，根独有0/Pro独有5行 | Pro 加原生 NFC 内容状态(u30pro/f50pro)；根只有开/关 |
| `tests/dashboard_sim.js` | D | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有1/Pro独有45行 | Pro 把 SIM 名改为内置/外置并放宽 dsds 不支持文案；机型 profile 提供名称 |
| `tests/dashboard_traffic_clear_layout.py` | B | 根 f8e748cb feat(mu300): add traffic controls and full DN…；Pro 832c9379 feat(pro): deliver full DNS and traffic manag…(合并前)；双方改，根独有0/Pro独有1行 | Pro 的测试夹具改进；根无独有行 |
| `tests/dashboard_usb_state_layout.py` | C | 根 dcf5dc40 feat(usb): add battery-only automatic and for…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有12/Pro独有18行 | 两侧各改夹具(根断言 slot 参数，Pro 增 sim_get) |
| `tests/fixtures/sipa_completion.c` | D | 根 c0185f41 fix(sipa): preserve packet and DMA ownership …；Pro 3ec8289d fix(sipa): repair Pro DMA ownership and NCM b…(合并前)；分叉点后双方新增，根独有19/Pro独有6行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `tests/fixtures/sipa_receive_buffers.c` | D | 根 c0185f41 fix(sipa): preserve packet and DMA ownership …；Pro 3ec8289d fix(sipa): repair Pro DMA ownership and NCM b…(合并前)；分叉点后双方新增，根独有3/Pro独有3行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `tests/native_dashboard_fixture.py` | B | 根 ecab2ea9 Repair offline regressions on Fedora test hos…；Pro ecab2ea9 Repair offline regressions on Fedora test hos…；双方改，根独有0/Pro独有1行 | Pro 的测试夹具改进；根无独有行 |
| `tests/roaming_target.sh` | D | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；分叉点后双方新增，根独有8/Pro独有9行 | Pro 另有 u30pro 原生通道/卡槽测试(roaming 目标脚本) |
| `tests/sim_selector_browser.py` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；分叉点后双方新增，根独有2/Pro独有18行 | V50 配对选卡 vs Pro 物理卡(physical_sim_get)；各自实现按机型选 |
| `tests/test_apn_ui.py` | D | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有24行 | Pro 把 SIM 名改为内置/外置并放宽 dsds 不支持文案；机型 profile 提供名称 |
| `tests/test_at_client_boundary.py` | D | 根 fe52afe3 Add UFS installation and resumable online F2F…；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有8行 | Pro 的 at-daemon 仅模式 + 锁目录清理；锁清理为通用修复，仅模式分支为 u30pro |
| `tests/test_boot_backport.py` | A | 根 ecab2ea9 Repair offline regressions on Fedora test hos…；Pro bbd5052f perf(pro): skip normal preinit rescue delay a…(合并前)；双方改，根独有180/Pro独有0行 | 根新增测试(根 +180/+59/+16/+12 行)，Pro 缺或已删 |
| `tests/test_bootchain.py` | D | 根 494958b5 fix(installer): recognize M3 across MU300 ins…；Pro 37bba73a fix(installer): skip inconsistent stock SIM s…(合并前)；双方改，根独有0/Pro独有15行 | Pro 的 native 路径；Pro 无根独有行 |
| `tests/test_build_release.py` | D | 根 4d9e39c2 Finish Fusion cross-build and Windows release…；Pro dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；双方改，根独有48/Pro独有44行 | 根/Pro 构建驱动不同：Pro 为 U30 Pro 源码构建器(锁定工作区)；根为发布构建器。两套实现按机型选，与 Fusion 构建路由对齐 |
| `tests/test_button_events.py` | D | 根 c0b0addb fix: refine button dispatch, SIM switching an…；Pro 73d7c61b fix(pro): correct NFC personal modes and AIC …(合并前)；分叉点后双方新增，根独有35/Pro独有19行 | Pro 增 home 按钮循环 cycle 选项(f50pro/u30pro)；根无 |
| `tests/test_buttons_delivery.py` | C | 根 59c1a8c2 Use OpenWrt file attributes in both Pro OTA i…；Pro 59c1a8c2 Use OpenWrt file attributes in both Pro OTA i…；分叉点后双方新增，根独有9/Pro独有18行 | 根 V50 键测试与 Pro f50pro/u30pro 键测试各自独立 |
| `tests/test_cellular_mobility.py` | A | 根 a949f668 Preserve carrier IPv6 DNS in the Fusion netif…；Pro 77f17fa4 feat: complete Wi-Fi relay and refine buttons…(合并前)；双方改，根独有16/Pro独有0行 | 根新增测试(根 +180/+59/+16/+12 行)，Pro 缺或已删 |
| `tests/test_charge_boot.py` | D | 根 15d086bc fix: validate firmware ABI and avoid idle SMS…；Pro 3cd8f97b fix: hand off U30 Air boot animation during c…(合并前)；仅根改，根独有5/Pro独有0行 | 根改为按 ELF 指令定位 U30 Air modem_control 补丁(取代哈希+固定偏移白名单)；U30 专用，Pro 副本仍旧法但不应被调用。U30 Air 专用 |
| `tests/test_charge_control.py` | D | 根 c031a58a fix: align U30 Air charging and restore initi…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有17行 | 充电门控：Pro 增 u30pro 并排除 f50pro；根仅 u30air。机型 profile 判断 |
| `tests/test_charge_keys.py` | F | 根 72a3b21b fix(mu300): refresh charger LEDs and serializ…；Pro 459ac07f fix(charging): confirm physical detach before…(合并前)；双方改，根独有38/Pro独有42行 | 根在仅充电开机重绘 LED，Pro 处理 PD 硬复位时电源良好丢失、改用原生 Type-C sink 信号；两处冲突，涉及充电，无法判断 |
| `tests/test_configurable_buttons.py` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；分叉点后双方新增，根独有2/Pro独有62行 | Pro 增 home 按钮循环 cycle 选项(f50pro/u30pro)；根无 |
| `tests/test_dashboard_info.py` | B | 根 fe52afe3 Add UFS installation and resumable online F2F…；Pro ecab2ea9 Repair offline regressions on Fedora test hos…；仅Pro改，根独有0/Pro独有4行 | Pro 先使旧卡快照失效再收 CEREG 提示；根无独有行 |
| `tests/test_data_sim.py` | C | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有0/Pro独有2行 | 两侧各改 data-sim：根 v50-pair，Pro u30pro-card 与 f50pro 校验；2 处冲突 |
| `tests/test_desktop_binary_io.py` | D | 根 cf4dcd61 fix: refine SIM radio policy and Wi-Fi receiv…；Pro 856114db feat:支持电量历史查看和统计功能(合并前)；仅Pro改，根独有0/Pro独有16行 | Pro 的 native 路径；Pro 无根独有行 |
| `tests/test_device_scripts.py` | A | 根 a032dee0 Observe complete LED frames in the siren fixt…；Pro a032dee0 Observe complete LED frames in the siren fixt…；双方改，根独有12/Pro独有0行 | 根新增测试(根 +180/+59/+16/+12 行)，Pro 缺或已删 |
| `tests/test_dual_radio.py` | D | 根 0043a5d8 Add single-standby radio policy and gate dial…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有36行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `tests/test_kernel_patch_reuse.py` | A | 根 dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；Pro 5db63fe1 fix(mu300): backport wireless, upgrade and TF…(合并前)；仅根改，根独有2/Pro独有0行 | 根较新：MU300_KERNEL_WORKSPACE/PORT/JOBS 参数化；Pro 仍写死 /src /work；以根为准 |
| `tests/test_led_settings.py` | D | 根 495c820f fix(f50): default the Wi-Fi indicator brightn…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有8/Pro独有25行 | 根加 U30 Air 关机红灯锁存；Pro 把 F50 Pro 委托给 f50pro-leds。两者按机型各取 |
| `tests/test_lock_jobs.py` | D | 根 f8e748cb feat(mu300): add traffic controls and full DN…；Pro 832c9379 feat(pro): deliver full DNS and traffic manag…(合并前)；双方改，根独有0/Pro独有74行 | Pro 加 EN-DC 延后生效(UMS9632 NR 设置仅在 NR 模式下可写)；按平台 profile |
| `tests/test_modemd.py` | D | 根 ecab2ea9 Repair offline regressions on Fedora test hos…；Pro ecab2ea9 Repair offline regressions on Fedora test hos…；双方改，根独有0/Pro独有159行 | Pro 超集：原生 modemd 测试(+159 行)；根无独有行 |
| `tests/test_modemd_service.py` | D | 根 f0b5ad43 feat: backport event-driven MU300 services an…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有13行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `tests/test_mu300_i18n.py` | B | 根 75caf3d3 Repair Fusion storage and platform test fixtu…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有1/Pro独有6行 | Pro 的测试夹具改进；根无独有行 |
| `tests/test_native_dashboard.py` | C | 根 b35932ab fix: scope traffic pools by SIM and handle U3…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有13/Pro独有75行 | 根加 traffic_slot 视图，Pro 加已确认空卡在 RF 关闭后仍可见；两者独立 |
| `tests/test_nfc_dashboard.py` | D | 根 1ebe6dd0 fix(nfc): latch disabled state and refresh sa…；Pro 73d7c61b fix(pro): correct NFC personal modes and AIC …(合并前)；分叉点后双方新增，根独有0/Pro独有11行 | Pro 加原生 NFC 内容状态(u30pro/f50pro)；根只有开/关 |
| `tests/test_physical_sim_rf.py` | D | 根 c0b0addb fix: refine button dispatch, SIM switching an…；Pro 77f17fa4 feat: complete Wi-Fi relay and refine buttons…(合并前)；分叉点后双方新增，根独有7/Pro独有13行 | V50 配对选卡 vs Pro 物理卡(physical_sim_get)；各自实现按机型选 |
| `tests/test_power_idle_scheduling.py` | A | 根 ecab2ea9 Repair offline regressions on Fedora test hos…；Pro ecab2ea9 Repair offline regressions on Fedora test hos…；双方改，根独有59/Pro独有0行 | 根新增测试(根 +180/+59/+16/+12 行)，Pro 缺或已删 |
| `tests/test_power_supply.py` | D | 根 f0b5ad43 feat: backport event-driven MU300 services an…；Pro 5c5339b8 feat: integrate eUICC, call alerts and Pro ca…(合并前)；仅Pro改，根独有0/Pro独有22行 | 充电门控：Pro 增 u30pro 并排除 f50pro；根仅 u30air。机型 profile 判断 |
| `tests/test_product_form.py` | D | 根 e7a9d06c fix: preserve wireless settings across update…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；分叉点后双方新增，根独有0/Pro独有23行 | 根 V50 product-form 范围 range(6)，Pro 为 f50pro range(7) 且含 u30pro；机型表由 profile 给 |
| `tests/test_publish_completed.py` | D | 根 695cfb71 Publish verified completed archives from inte…；Pro f5ca3362 Preserve Pro SIM worker environment and valid…；仅Pro改，根独有0/Pro独有33行 | Pro 专测单个原生包发布；根的批量发布测试对应另一实现 |
| `tests/test_registration_ucode.py` | B | 根 1ba12fd4 fix: stabilize SIM routing, NR0 recovery and …；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；双方改，根独有0/Pro独有12行 | Pro 先使旧卡快照失效再收 CEREG 提示；根无独有行 |
| `tests/test_rootfs_shell.py` | C | 根 8e786545 Build Fusion generic installers without build…；Pro 95a95d64 Support Podman on the Linux Fusion build host；双方改，根独有2/Pro独有1行 | 两侧各改了测试夹具(充电/USB/TF) |
| `tests/test_shell_thermal_logging.py` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 8f1b7ced fix: harden modem events, wireless settings a…(合并前)；分叉点后双方新增，根独有28/Pro独有40行 | Pro 用原生热区驱动估算；根测 mainline mu300_thermal |
| `tests/test_sim_events.py` | B | 根 ecab2ea9 Repair offline regressions on Fedora test hos…；Pro ecab2ea9 Repair offline regressions on Fedora test hos…；双方改，根独有0/Pro独有10行 | Pro 先使旧卡快照失效再收 CEREG 提示；根无独有行 |
| `tests/test_sim_radio.py` | D | 根 0043a5d8 Add single-standby radio policy and gate dial…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有20行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `tests/test_sipa_tx_retry.py` | D | 根 c0185f41 fix(sipa): preserve packet and DMA ownership …；Pro 149c9d2a fix(net): preserve TX retries and route PCIe …(合并前)；仅根改，根独有27/Pro独有0行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `tests/test_sipa_worker_lifecycle.py` | D | 根 ad7296c6 feat: add traffic CSV and improve cellular da…；Pro fe52afe3 Add UFS installation and resumable online F2F…(合并前)；仅根改，根独有39/Pro独有0行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `tests/test_sms_slot_receive.py` | B | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 5c5339b8 feat: integrate eUICC, call alerts and Pro ca…(合并前)；分叉点后双方新增，根独有2/Pro独有10行 | Pro 的测试环境修补(私有 /proc、sync 桩)，通用 |
| `tests/test_static.py` | A | 根 8e786545 Build Fusion generic installers without build…；Pro f59a2968 fix: align U30 Air stock power and recovery a…(合并前)；仅根改，根独有2/Pro独有0行 | 根较新：modem-loader-patch 作为构建输入；Pro 缺 |
| `tests/test_tf_reliability.py` | C | 根 8e786545 Build Fusion generic installers without build…；Pro f5ca3362 Preserve Pro SIM worker environment and valid…；双方改，根独有1/Pro独有2行 | 两侧各改了测试夹具(充电/USB/TF) |
| `tests/test_u30_dsds.py` | D | 根 0043a5d8 Add single-standby radio policy and gate dial…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有2行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `tests/test_u30air_leds.py` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 3cd8f97b fix: hand off U30 Air boot animation during c…(合并前)；仅根改，根独有26/Pro独有0行 | U30 Air 专用灯语测试(根新增 deadline 回归)；随 mu300-led 机型分支 |
| `tests/test_u30air_pd.py` | D | 根 dcf5dc40 feat(usb): add battery-only automatic and for…；Pro b4748534 fix u30air stock charging detection and PD re…(合并前)；仅根改，根独有69/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |
| `tests/test_update.py` | D | 根 5161859d fix: harden MU300 storage updates and align s…；Pro e35cd6b0 fix: complete U30 Pro charge isolation and ch…(合并前)；仅Pro改，根独有0/Pro独有52行 | Pro 加 u30pro 原生更新用例；根无独有行 |
| `tests/test_usb_management.py` | F | 根 dcf5dc40 feat(usb): add battery-only automatic and for…；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；双方改，根独有30/Pro独有11行 | USB 角色测试随 device-usb/mu300-usb 同决 |
| `tests/test_v50_sim.py` | D | 根 57a5590a fix(mu300): follow active SIM across shortcut…；Pro 9a58a0b8 feat(pro): add rail status and boot controls,…(合并前)；双方改，根独有169/Pro独有14行 | V50 配对选卡 vs Pro 物理卡(physical_sim_get)；各自实现按机型选 |
| `tests/test_wcn_recovery.py` | D | 根 a9f0f951 fix(mu300): harden WCN recovery and prefer IP…；Pro 2d3f7438 fix: improve Wi-Fi receive handling and share…(合并前)；仅根改，根独有136/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `tests/test_wifi_channels.py` | C | 根 156be1c6 fix(wifi): default hotspot country to CN；Pro bccba30d fix(wifi): default hotspot country to CN(合并前)；双方改，根独有0/Pro独有27行 | 根把 chanlist 频段过滤(dikeckaan#432)并入 no-dfs 补丁，Pro 另立 wifi-scripts-chanlist-band.patch；两种实现需统一 |
| `tests/test_wifi_patch_layout.py` | C | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro 8f1b7ced fix: harden modem events, wireless settings a…(合并前)；双方改，根独有0/Pro独有29行 | 根把 chanlist 频段过滤(dikeckaan#432)并入 no-dfs 补丁，Pro 另立 wifi-scripts-chanlist-band.patch；两种实现需统一 |
| `tests/traffic_browser_rpc.uc` | A | 根 ad7296c6 feat: add traffic CSV and improve cellular da…；Pro c83f30ab feat: add traffic CSV and fix Pro SIM data re…(合并前)；双方改，根独有2/Pro独有0行 | 根新增流量 CSV/策略/控件，Pro 缺 |
| `tests/traffic_core.uc` | B | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有1行 | Pro 的测试夹具改进；根无独有行 |
| `tests/traffic_dual.uc` | B | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有16行 | Pro 的测试夹具改进；根无独有行 |
| `tests/u30_dsds_browser.py` | D | 根 0043a5d8 Add single-standby radio policy and gate dial…；Pro 548eef39 feat: add F50 Pro support and harden UMS9632 …(合并前)；仅Pro改，根独有0/Pro独有31行 | Pro 的 u30pro 使用 mu300-at2/at5 内联数据通道 URC 属主；根用 at/at4。modem URC 属主按机型选择 |
| `tests/u30air_bc12.py` | D | 根 e4d80b5b fix(usb): retain completed charging budget ac…；Pro b4748534 fix u30air stock charging detection and PD re…(合并前)；仅根改，根独有10/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |

### tools（11）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `tools/android-bootchain.sh` | D | 根 494958b5 fix(installer): recognize M3 across MU300 ins…；Pro 37bba73a fix(installer): skip inconsistent stock SIM s…(合并前)；双方改，根独有0/Pro独有5行 | Pro 多 MU3356/F50 Pro 的 ums9632 平台校验分支，根为其子集；以机型到平台白名单表达 |
| `tools/android-install.sh` | D | 根 f6915d09 feat(bluetooth): add dual-mode web gateway an…；Pro 8e786545 Build Fusion generic installers without build…；双方改，根独有0/Pro独有3行 | Pro 多 1~3 行产品标识/物理卡配置；机型 profile |
| `tools/build-layout.json` | D | 根 8e786545 Build Fusion generic installers without build…；Pro dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；双方改，根独有11/Pro独有17行 | 根/Pro 构建驱动不同：Pro 为 U30 Pro 源码构建器(锁定工作区)；根为发布构建器。两套实现按机型选，与 Fusion 构建路由对齐 |
| `tools/build-openwrt-tf-magisk.sh` | A | 根 0addb69b Separate Linux firmware compilation and defau…；Pro 77f17fa4 feat: complete Wi-Fi relay and refine buttons…(合并前)；双方改，根独有37/Pro独有0行 | 根较新：modem-loader-patch 作为构建输入；Pro 缺 |
| `tools/build-release.py` | D | 根 dad5a84f Offer a portable Fusion installer for Windows…；Pro dad5a84f Offer a portable Fusion installer for Windows…；双方改，根独有42/Pro独有21行 | 根/Pro 构建驱动不同：Pro 为 U30 Pro 源码构建器(锁定工作区)；根为发布构建器。两套实现按机型选，与 Fusion 构建路由对齐 |
| `tools/keys/mu300-keys.c` | F | 根 72a3b21b fix(mu300): refresh charger LEDs and serializ…；Pro 459ac07f fix(charging): confirm physical detach before…(合并前)；双方改，根独有16/Pro独有21行 | 根在仅充电开机重绘 LED，Pro 处理 PD 硬复位时电源良好丢失、改用原生 Type-C sink 信号；两处冲突，涉及充电，无法判断 |
| `tools/make-release.sh` | A | 根 dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；Pro dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；双方改，根独有7/Pro独有0行 | 根较新：modem-loader-patch 作为构建输入；Pro 缺 |
| `tools/mu300-vendor-from-device.sh` | D | 根 8e786545 Build Fusion generic installers without build…；Pro 8e786545 Build Fusion generic installers without build…；双方改，根独有0/Pro独有50行 | Pro 超集：原生 vendor 提取(+50 独有行)；根无独有行 |
| `tools/sml-voltage/sml-voltage-check.c` | D | 根 29061dc8 feat: validate SML voltage controls across fi…；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有87行 | Pro 增 UMS9632 的 Clang 版 SML 解码(+87 行)；按 SoC 选择检查器，不跨平台套用 |
| `tools/tf-install-worker.sh` | D | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 09d920f3 Port U30 Pro hardware and complete shared ins…(合并前)；仅Pro改，根独有0/Pro独有4行 | Pro 加 MU300_TF_DEFER_BOOT 以延后启动写入(原生 U30 Pro)；环境变量门控 |
| `tools/tf-payload-manifest.py` | B | 根 8e786545 Build Fusion generic installers without build…；Pro 8e786545 Build Fusion generic installers without build…；双方改，根独有0/Pro独有1行 | Pro 多一行，根无独有 |

### upstream（24）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `upstream/Dockerfile` | A | 根 95a95d64 Support Podman on the Linux Fusion build host；Pro 5c8c2f95 feat(mu300): enable kernel capabilities and r…(合并前)；仅根改，根独有1/Pro独有0行 | 根较新(docker.io 全限定名)；通用构建脚本 |
| `upstream/README.md` | A | 根 a9f0f951 fix(mu300): harden WCN recovery and prefer IP…；Pro f0b5ad43 feat: backport event-driven MU300 services an…(合并前)；仅根改，根独有4/Pro独有0行 | 根较新(记录 WCN PR#8 说明) |
| `upstream/build-modules.sh` | A | 根 dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；Pro f0b5ad43 feat: backport event-driven MU300 services an…(合并前)；仅根改，根独有19/Pro独有0行 | 根较新：MU300_KERNEL_WORKSPACE/PORT/JOBS 参数化；Pro 仍写死 /src /work；以根为准 |
| `upstream/build.sh` | A | 根 dd1fef04 Unify Fusion on Linux 6.18.54 and OpenWrt 25.…；Pro 48c6ad76 Allow Linux-native kernel outputs for case-di…(合并前)；仅根改，根独有25/Pro独有0行 | 根较新：MU300_KERNEL_WORKSPACE/PORT/JOBS 参数化；Pro 仍写死 /src /work；以根为准 |
| `upstream/modules/sprd_modem/sipa_v3/sipa_eth.c` | D | 根 c0185f41 fix(sipa): preserve packet and DMA ownership …；Pro 149c9d2a fix(net): preserve TX retries and route PCIe …(合并前)；仅根改，根独有14/Pro独有0行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `upstream/modules/sprd_modem/sipa_v3/sipa_nic.c` | D | 根 ad7296c6 feat: add traffic CSV and improve cellular da…；Pro 77a3b62b upstream: vendor modem stack on mainline (Tru…(合并前)；仅根改，根独有8/Pro独有0行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `upstream/modules/sprd_modem/sipa_v3/sipa_skb_recv.c` | D | 根 c0185f41 fix(sipa): preserve packet and DMA ownership …；Pro fe52afe3 Add UFS installation and resumable online F2F…(合并前)；仅根改，根独有37/Pro独有0行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `upstream/modules/sprd_modem/sipa_v3/sipa_skb_send.c` | D | 根 c0185f41 fix(sipa): preserve packet and DMA ownership …；Pro fe52afe3 Add UFS installation and resumable online F2F…(合并前)；仅根改，根独有61/Pro独有0行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `upstream/modules/sprd_modem/sipa_v3/sipa_usb.c` | D | 根 9b4da05f fix: correct SIPA resource wakeups and retain…；Pro 74668a8e mainline: fix the three vendor bugs behind 6.…(合并前)；仅根改，根独有9/Pro独有0行 | 根较新的 sipa_v3 修复；Pro 产品用 devices/u30pro/native/kernel/ums9632 自带 sipa_v3，推断此副本是未用的 UMS9620 继承件。确认无 Pro 构建引用后移入 UMS9620 overlay |
| `upstream/modules/sprd_wlan_combo/common/report.c` | D | 根 82c969c0 fix: support explicit AP scans and refresh OT…；Pro 0f27b0e5 mainline: the vendor modules build on 7.2.8 t…(合并前)；仅根改，根独有1/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/sprd_wlan_combo/sc2355/cmdevt.c` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro c21b0045 fix: backport upstream Wi-Fi bounds and build…(合并前)；仅根改，根独有0/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/sprd_wlan_combo/sc2355/pcie.c` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro cf4dcd61 fix: refine SIM radio policy and Wi-Fi receiv…(合并前)；仅根改，根独有46/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/sprd_wlan_combo/sc2355/pcie.h` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro b826b195 upstream: Marlin3 Wi-Fi/BT on mainline (pcie-…(合并前)；仅根改，根独有1/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/sprd_wlan_combo/sc2355/rx.c` | D | 根 a22f833d fix: stabilize SMS, Wi-Fi completions and U30…；Pro cf4dcd61 fix: refine SIM radio policy and Wi-Fi receiv…(合并前)；仅根改，根独有4/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/sprd_wlan_combo/sc2355/scan.c` | D | 根 82c969c0 fix: support explicit AP scans and refresh OT…；Pro b826b195 upstream: Marlin3 Wi-Fi/BT on mainline (pcie-…(合并前)；仅根改，根独有24/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/wcn_bsp/kinclude/misc/marlin_platform.h` | D | 根 a9f0f951 fix(mu300): harden WCN recovery and prefer IP…；Pro b826b195 upstream: Marlin3 Wi-Fi/BT on mainline (pcie-…(合并前)；仅根改，根独有1/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/wcn_bsp/platform/wcn_boot.c` | D | 根 a9f0f951 fix(mu300): harden WCN recovery and prefer IP…；Pro b826b195 upstream: Marlin3 Wi-Fi/BT on mainline (pcie-…(合并前)；仅根改，根独有15/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/modules/wcn_bsp/platform/wcn_procfs.c` | D | 根 a9f0f951 fix(mu300): harden WCN recovery and prefer IP…；Pro 23361cea feat(mu300): add verified lock reset and back…(合并前)；仅根改，根独有30/Pro独有0行 | 根较新的 WCN/SC2355 Wi-Fi 修复；Pro 使用 AIC8800(AGENTS.md)，推断此副本未用。移入 UMS9620 overlay，确认后再删 Pro 副本 |
| `upstream/mu300-mainline.config` | D | 根 94476e23 fix(packages): align MU300 APK metadata with …；Pro fe52afe3 Add UFS installation and resumable online F2F…(合并前)；仅根改，根独有12/Pro独有0行 | 根改 NFT_QUEUE 等 mainline 内核配置；Pro 内核为 devices/u30pro/native/kernel/ums9632，推断此片段不适用于 Pro。放 UMS9620 overlay |
| `upstream/port/drivers/leds/leds-sc27xx-bltc.c` | D | 根 8e7c46a4 fix(leds): clear steady mode when enabling SC…；Pro c5780b3d upstream: UMP9620 status LEDs (vendor sc27xx-…(合并前)；仅根改，根独有3/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |
| `upstream/port/drivers/usb/phy/phy-sprd-ums9620-ssphy.c` | D | 根 8b7c9d85 wip(usb3): checkpoint F50 lane recovery and p…；Pro b4748534 fix u30air stock charging detection and PD re…(合并前)；仅根改，根独有94/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |
| `upstream/port/drivers/usb/phy/ums9620-bc12.h` | D | 根 e4d80b5b fix(usb): retain completed charging budget ac…；Pro b4748534 fix u30air stock charging detection and PD re…(合并前)；仅根改，根独有8/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |
| `upstream/port/drivers/usb/typec/tcpm/sc27xx-ump9620.c` | D | 根 dcf5dc40 feat(usb): add battery-only automatic and for…；Pro b4748534 fix u30air stock charging detection and PD re…(合并前)；仅根改，根独有62/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |
| `upstream/port/install.py` | D | 根 2041e4e2 feat(mu300): reserve AUDCP memory from the de…；Pro fe52afe3 Add UFS installation and resumable online F2F…(合并前)；仅根改，根独有103/Pro独有0行 | 根较新的 UMS9620 LED/USB PHY/TCPM/BC1.2 驱动与安装脚本；Pro 为未更新的继承件。移入 UMS9620 overlay |

### (根目录文件)（5）

| 路径 | 类 | 依据 | 建议处理 |
|---|---|---|---|
| `.gitattributes` | E | 根 f6915d09 feat(bluetooth): add dual-mode web gateway an…；Pro 150e9654 feat(bluetooth): add native AIC transport and…(合并前)；双方改，根独有0/Pro独有2行 | Pro 多 *.xz binary 与 devices/u30pro 行尾规则；合并成带路径前缀的并集 |
| `.gitignore` | E | 根 0ad0e882 Merge maintained OpenWrt branch into main；Pro 430d2b43 build: assemble U30 Pro releases from pinned …(合并前)；仅Pro改，根独有0/Pro独有9行 | Pro 多 U30 Pro 缓存/构建目录忽略项；取并集 |
| `.gitmodules` | E | 根 1134c1aa Make the private Fusion project self-containe…；Pro 7d8c39e3 refactor: consume pinned shared OpenWrt Tools…(合并前)；仅根改，根独有3/Pro独有0行 | 根目录已按 Fusion 合并改写子模块；Pro 副本是合并前旧引用，合并后应删除 |
| `AGENTS.md` | E | 根 1134c1aa Make the private Fusion project self-containe…；Pro be0e4816 fix(packages): restore armsr metadata and reb…(合并前)；双方改，根独有1/Pro独有45行 | 两棵树项目规则各自合理；Fusion 总则放根，Pro 约束段转入平台文档 |
| `README.md` | E | 根 1134c1aa Make the private Fusion project self-containe…；Pro 430d2b43 build: assemble U30 Pro releases from pinned …(合并前)；双方改，根独有7/Pro独有54行 | 根为 Fusion 总览，Pro 为 U30 Pro 专用说明；各自保留，Pro 移入平台目录 |

## 5. 落地建议（推断）

1. 先处理 A/B（共 49 个）：A 以根为准、B 以 Pro 为准，取单份；`openwrt/build-rootfs.sh`、`mu300-hw`、`wifi-ready`、`wifi-start` 属启动/无线编排，合并后需在 Pro 机型跑既有离线测试。
2. D（118 个）：建立平台/机型 profile（platform=ums9620|ums9632，model=f50|v50|u30air|u30pro|f50pro|m3pro），把现有 `/etc/mu300/platform`、`/etc/mu300/model`、`mu300-device` 的分支集中成一份表；Pro 为超集的文件取 Pro 版本并保留分支；UMS9620 专用内核源码放平台 overlay 目录。
3. C（26 个）：逐个三方合并，基线用 29061dc8；“双方改”且冲突数为 0 的文件可先试 `git merge-file`。
4. F（9 个）：涉及启动、USB Type-C、modem、充电，先由熟悉硬件的人确认两侧语义，再决定保留两套实现还是统一。
5. E（15 个）：文档与测试说明不强求单份，按平台目录组织并去重共同段。

## 6. 处理进度

### 6.1 删除方式（2026-11-30 决定）

完全相同的约 2068 个 Pro 副本不在阶段 B 删除。Pro 的构建、测试和安装脚本在几百处直接按 `platforms/ums9632/…` 路径读取它们，现在改路径的话，阶段 C 合并构建入口时还要再改一遍；改用符号链接则会让 Windows 检出变成一行路径的小文本文件。所以阶段 B 只做调和：让两份内容变成同一份，并且两棵树各自的测试都能通过。阶段 C 改为从仓库根目录构建时，再统一删除所有相同副本。

### 6.2 第一批：dikeckaan 快照移出主树

`a2bb525a` 删除 `upstream/dikeckaan/`（1891 个文件），内容保留在标签 `reference/dikeckaan-snapshot`（`5b1b84e4`）。唯一用到快照的 DVFS 测试改为核对记录下来的 7 个文件哈希。删除前后根目录 1490 个测试、安装器 831 个测试的失败集合相同。

### 6.3 第二批：测试文件的交叉运行（事实）

以 `a2bb525a` 为准，74 个两边不同的 `tests/` 文件做了互换：把 Pro 的版本放进根目录树，把根目录的版本放进 Pro 树，各跑完整测试，与未互换时的失败集合比较。

| 运行方式 | 根目录树放入 Pro 版本 | Pro 树放入根目录版本 |
|---|---|---|
| 普通运行 | 新增 83 个失败，分布在 36 个测试模块 | 新增 94 个失败，分布在 24 个测试模块 |
| 扩展运行（见 6.5） | 失败由 11+10 增至 66+51（失败+错误） | 失败由 54+13 增至 100+76 |

结论：大多数测试差异是跟着各自代码走的，不能单独把测试改成一份，要和被测代码按功能一起调和。只看普通运行时，`test_charge_control`、`test_registration_ucode` 看起来可以直接合并；扩展运行真正执行 ucode 后，它们在对方树里失败，原先只是被跳过。两边一份完全包含另一份、放到对方树里也不出新失败的，只剩 10 个文件：`u30air_bc12.py` 随 6.4 同步；`test_modemd.py` 在根目录这次的镜像里因缺 `socket` 模块被跳过，在 Pro 基线里 ubus 用例又因环境问题全部失败（见 6.5），这次的比较不可信，要在修正后的环境里重新比较；其余 8 个是不在 unittest 里的手动辅助脚本（浏览器、chroot、容器内运行），需要 Node.js/playwright 或单独运行，留到对应功能一起处理。

文档差异同理：两边多出的段落各自描述本树的代码（例如 Pro 的 `PRODUCT-FORM.zh-CN.md` 写“MU300 共用入口同步该修复”，指的是 Pro 树里那份共享代码）。直接合并会让另一棵树的文档说错事实，所以文档留到阶段 C 按平台重写。`AGENTS.md`、`README.md`、`.gitignore`、`.gitattributes` 是两棵树各自的规则，同样留到阶段 C。两份 `tools/build-release.py`、`tools/build-layout.json`、`tests/test_build_release.py` 是两套构建驱动，属于阶段 C。

### 6.4 第二批：同步 Pro 树里的 UMS9620 专用文件

Pro 树里的 `upstream/` 是继承来的 UMS9620 主线内核与模块源码。事实：`tools/u30pro-package.py`、`tools/u30pro-build-all.py`、`tools/build-release.py` 不读 `upstream/`；Pro 发布检查（`tools/test-u30pro-native.sh`、`tools/test-u30pro-root.py`、`tests/u30pro_boot_adapter.py`）也不读。读它的只有 Pro 的旧脚本（`tools/build-openwrt-tf-magisk.sh`、`tools/make-release.sh`、`openwrt/build-rootfs.sh`，Pro 构建不调用）、不会运行的嵌套工作流 `platforms/ums9632/.github/` 和下面这些测试。

因此把以下 35 个文件改成与根目录逐字节相同，两边镜像都不受影响，根目录树不变：

- `upstream/` 下 28 个：`Dockerfile`、`README.md`、`build-modules.sh`、`build.sh`、`mu300-mainline.config`，`modules/sprd_modem/sipa_v3/` 的 5 个、`modules/sprd_modem/sipc/smsg.c`，`modules/sprd_wlan_combo/` 的 9 个，`modules/wcn_bsp/` 的 3 个，`port/` 的 5 个（LED、USB PHY、BC1.2、TCPM 驱动和 `install.py`）。其中 `smsg.c`、`cfg80211.c`、`common.h`、`sc2355/init.c` 是分类之后才变成不同的（R0 的修复只进了根目录）。
- 读这些源码的测试 7 个：`test_sipa_tx_retry.py`、`test_sipa_worker_lifecycle.py`、`test_wcn_recovery.py`、`test_kernel_patch_reuse.py`、`fixtures/sipa_completion.c`，以及要求传入已准备内核源码的手动脚本 `u30air_bc12.py`、`bq256xx_stock_cv.py`（bq256xx 是 U30 Air 的充电芯片，补丁在 `upstream/patches/`，Pro 内核不带它）。

`tests/fixtures/sipa_receive_buffers.c` 不同步：Pro 的 `u30pro_sipa_buffers.py` 用它套 UMS9632 原生 sipa 代码，是 Pro 自己在用的文件。

验证（离线）：Pro 树扩展运行 1615 个测试，与未改时相比没有新失败（未改时多出的 `test_cpu_thermal`、`test_cpu_voltage` 两个错误是并发运行下的时序波动）。同步的 4 个 unittest 模块逐个确认真正执行：10 个用例通过，0 个跳过，`test_wcn_recovery` 比原来多 1 个用例。`u30air_bc12.py`、`bq256xx_stock_cv.py` 需要已准备的 UMS9620 内核源码，没有运行。这一批没有构建镜像；下一次构建时用镜像逐文件比对确认两边镜像不变。

调和后，两边不同的文件从 210 个减到 175 个。

更正（B3 构建时发现）：`fixtures/sipa_completion.c` 不该同步。Pro 的发布检查 `tests/u30pro_sipa_datapath.py` 用它套 UMS9632 原生 `sipa_skb_send.c`，换成根目录内容后编译失败，B3 的 Pro 编译停在 `tools/test-u30pro-native.sh`。这个脚本运行的是 `u30pro_*.py` 等非 `test_*.py` 的检查，unittest 自动发现不到，所以上面的离线验证漏掉了它。`ff0cfc37` 恢复了 Pro 自己的版本，三个 SIPA 检查通过。实际同步的是 34 个文件，不同文件数相应为 176 个；第三批的计数从这里起算以实际比较为准。

### 6.5 测试环境说明

在 WSL 构建机上直接运行 `python3 -m unittest discover`，大部分运行时测试会跳过：根目录 242 个、Pro 271 个。原因是主机上没有 OpenWrt 的 `ucode`、`ubus`、`uci`、`jsonfilter`，当时也没有 Node.js，测试需要的镜像环境变量也没设。所以普通运行的失败集合比较，对 ucode 与 LuCI 代码没有说服力。

扩展运行用 podman 和 qemu 执行 ARM64 OpenWrt 镜像里的这些程序，并设置 `MU300_TEST_UCODE`、`MU300_TEST_UBUSD`、`MU300_TEST_UBUS`、`MU300_TEST_RUNTIME_IMAGE`、`MU300_TEST_OPENWRT_IMAGE`、`MU300_CHARGE_TEST_IMAGE`、`MU300_WRT_IMAGE`、`MU300_WIFI_TEST_IMAGE`、`MU300_ROUTE_TEST_IMAGE`、`MU300_TEST_BUSYBOX`。两棵树都用 `u30pro-rootfs:25.12.6`：它带 ucode 的 `socket` 模块，不含本项目 overlay；`mu300-openwrt-base:25.12.6` 缺 `socket`，需要它的用例会跳过。2026-11-30 起构建机装了 Node.js 22.23.4（AlmaLinux appstream 的 `nodejs` 和 `nodejs-full-i18n`，LuCI JS 测试只用 Node 内置模块）。

ubusd 不论是否用 `-s` 指定套接字，启动时都先建 `/var/run/ubus`。镜像里没有 `/var/run`（真机由启动脚本建立），ubusd 立即以 255 退出。扩展运行的 ubusd 包装因此先建这个目录。修正之前，所有 ubus 用例都在 setUp 等不到套接字而失败：6.3、6.4 里 Pro 基线 `test_modemd` 的 23 个失败就是这个原因，不是先前记录的“并发下 ubusd 启动超时”。

`f053d6dc` 上两棵树的扩展运行（两个同时跑）：

| 树 | 用例 | 跳过 | 失败+错误 |
|---|---|---|---|
| 根目录 | 1498 | 38 | 9+13 |
| Pro | 1615 | 48 | 12+15 |

`test_modemd`、`test_sms_events` 在两棵树都通过（Pro 有 3 个需要 U30 Pro/F50 Pro 目标配置的用例跳过）。环境修正后暴露了一个测试问题：Pro 的 `test_the_collection_writes_what_the_collector_program_writes` 在没有 u30pro 平台标记时仍断言 `card` 字段。`80d42989` 改了同类的三处，漏了这一处；它不在 Pro 发布检查的用例列表里，以前在主机上又总被跳过，所以一直没执行过。`f053d6dc` 按同样方式改成跟随平台标记。

剩下的失败逐个查过，都不是被测代码的缺陷（事实）：

- 扩展运行把 ucode 放在 ARM64 容器里执行，下面这些测试却让 ucode 程序去调用主机上的 `python3` 或 `bash` 桩和脚本，容器里没有：`test_power_idle_scheduling`（3～5 个）；`test_sysd_compat` 的 U30 Air 双击用例（`sleep` 桩用 python3，0.65 秒间隔失效）；`test_boot_auto_default` 的两个计时用例（启动辅助脚本是 bash）；`test_cellular_route_metric`（`mobile-data` 是 bash，60 秒超时）；Pro 的 `test_u30pro_card_pair`（5 个，模拟硬件用 python3）。B2 的两个根文件系统都带 `bash` 和 `python3`。
- 主机缺 `dbus-daemon`、Python `cryptography`（蓝牙 6 个）和 `dash`（`test_sms_send_transaction` 1 个，另有 10 个跳过）。
- `test_forward_profiles` 的集成用例要求镜像里有本项目 overlay（`/opt/mu300/lib/sms-pool.sh`）。
- `test_charge_control` 的 watch 用例把 git 检出目录挂进容器，`charge` 在 git 里是 0644。打包时 Makefile 把它改成 0755，B2 两个根文件系统里都是 0755。这是测试夹具的问题，两棵树相同，留到调和充电这组功能时处理。
- 两个运行同时跑时有时序波动：`test_data_events` 3 个；Pro `test_modemd` 有 2 个用例跳过后，tearDown 等 ubusd 退出超过 5 秒。这几个模块单独串行重跑时，分别剩 1 个和 0 个。

比较只在相同环境、相同并发下的两次运行之间做。6.3 的交叉运行数字来自旧环境（根目录用缺 `socket` 的镜像、ubus 用例全部失败、没有 Node.js）。“测试跟着代码走”的结论不受影响，但那些数字不能和上表直接比较。

快速运行方式（2026-11-30 起）：把镜像解到构建机的一个目录，ucode、ubus、ubusd、uci、jsonfilter 经内核的 qemu binfmt 直接执行，`QEMU_LD_PREFIX` 指向这个目录，不再每次调用都起一个容器；测试模块按进程并行跑（16 个）。同一提交 `8c0b35ea` 上与上面的方式对比：

| 树 | 用例 | 跳过 | 旧方式 失败+错误 / 用时 | 快速方式 失败+错误 / 用时 |
|---|---|---|---|---|
| 根目录 | 1503 | 41 | 22，约 1550 秒 | 10，117 秒 |
| Pro | 1615 | 48 | 26，约 1830 秒 | 11，121 秒 |

少掉的都是 6.5 里列出的环境失败：ucode 现在能调用主机的 `python3` 和 `bash` 桩，并行后也没有出现旧方式没有的失败。剩下的是主机缺 `dbus-daemon`、Python `cryptography` 和 `dash`，`test_forward_profiles` 要带 overlay 的镜像，`test_cellular_route_metric` 的容器镜像没有 `bash`，`charge` 的 git 文件模式，以及 Pro 用例跳过后 `test_modemd` 在 tearDown 等 ubusd 退出超过 5 秒（推断：ubusd 在进入事件循环前收到 SIGTERM 时会忽略它，未验证）。

unittest 自动发现不到 Pro 的发布检查脚本（`tools/test-u30pro-native.sh` 里的 `u30pro_*.py`、`openwrt/tests/*.py` 等 31 个）。现在每次改动另外直接运行它们（约 8 秒）；`u30pro_uninstall_storage.py`、`u30pro_battery_history.py` 在构建锁之外运行会失败，基线 `a2bb525a` 上也一样。根目录的构建不跑测试。

### 6.6 第三批：一边包含另一边的文件

在 `707c2925` 重新比较 175 个文件：Pro 包含根目录全部行的 40 个，根目录包含 Pro 全部行的 12 个，两边都有独有改动的 121 个，二进制 2 个。先处理前两类里能确认不改变另一平台行为的文件。

| 提交 | 内容 | 依据 |
|---|---|---|
| `b5d39051` | 根目录用 Pro 的 `tests/test_modemd.py`（多 192 行）和 `tests/cpu_voltage_fixture.sh` | 只改测试。`mu300-modemd` 两边已相同；Pro 多出的 U30 Pro 用例在没有 Pro 目标配置时跳过 |
| `6c32d9f8` | 根目录用 Pro 的 `power-supply.sh`、`mu300-sim-env`、`openwrt-wifi-config`、`modemd-service.sh`、`mu300-wifi-band`、`mu300-device` 和 `test_modemd_service.py` | Pro 多出的分支只在 UMS9632 上执行：`/etc/mu300/platform` 为 `u30pro`（根目录镜像没有这个文件）、`mu300-device` 输出 `u30pro`、电源名为 `u30pro-battery`、或 Wi‑Fi 宽度为 HE（SC2355 不用）。UMS9620 上唯一的变化：`mu300-wifi-band` 在 `uci batch` 失败时报错，不再用未保存的设置重载 Wi‑Fi |
| `54eb8020` | 根目录用 Pro 的 `sms-forward` | 只差 `power_read`：改为调用共享的 `power_battery_status`。UMS9620 上接受的状态和 `power_ok` 不变，读 `current_status` 的地方都先要求 `power_ok=1` |
| `8c0b35ea` | 根目录的 `test_power_supply.py` 恢复为根目录版本 | Pro 版本有一个用例同时检查原生看板 `dash.uc` 的 `power()`，`dash.uc` 两边差异较多，归入看板组 |
| `73df491d` | Pro 用根目录的 `rootfs/assemble.sh`、`kernel/mu300-linux.fragment`、`mu300-vendor`、`android-vendor-start` | Pro 构建不运行 `assemble.sh`、不读这个内核片段；另两个文件新增的步骤只在 `mu300-device` 输出 `v50` 时执行 |

暂缓：`90-unisoc-usb-host` 调用 `device-usb probe-lanes`，随 F 类的 `device-usb` 一起决定；`traffic-core.uc` 多出的是根目录的流量备份导出/导入，与 `traffic`、`traffic.js` 作为一组处理；其余 Pro 较全的测试（DSDS、锁频任务、Wi‑Fi 补丁布局、升级、产品形态等）放进对方树会因为对应代码没调和而失败，随各自代码处理；几个浏览器或手动辅助脚本 unittest 不运行，也随代码处理。根目录版本的 `test_power_idle_scheduling` 和 `test_device_scripts` 测的是根目录 sysd/LED/按键的行为，随那一组处理。

验证（离线）：`8c0b35ea` 两棵树扩展运行的失败集合与基线相同，几个差异逐个单独重跑确认是时序波动或已知的 ubusd tearDown 问题；`ff0cfc37` 的 Pro 发布检查全部通过（B3 构建）。

B3 构建（`ff0cfc37`，外层包 `release/b3-ff0cfc37/`，SHA-256 `23dc0c838fab4670acb396acb38a372f9f8bc2391cb2600c0ab8ad56c26d16de`）与 B2 逐文件比较（事实）：

- mu300：根文件系统 3235 个文件，内容变化的是上面 7 个运行时文件、`etc/mu300/image-version`、`etc/mu300/release.json` 和 `tmp/log/apk.log`。内核 Image 的哈希变了，逐字节比较只差 92 字节：构建序号（#9 → #10）、构建时间和 GNU build-id；210 个模块的哈希不变。根目录的构建每次都重新链接 Image，B1→B2 也一样。
- U30 Pro、F50 Pro：根文件系统分别 3979、3976 个文件，内容变化的只有 `opt/mu300/bin/android-vendor-start` 和版本信息（`image-version`、`release.json`、`etc/unisoc-ota/current.json`）。Pro 镜像里的 `mu300-vendor` 来自 `devices/u30pro/overlay`，共享副本的变化不进入 Pro 镜像。

第三批到这里，两边不同的文件为 162 个。B3 还没有实机测试。

### 6.7 第三批：按功能合并两边都改过的文件

方法：以分叉点 `29061dc8` 为基线，用 `git merge-file` 做三方合并，冲突逐处判断；合并后的同一份内容写进两棵树。每组用快速扩展运行跑受影响的模块（`affected.py` 按改动文件名选出），再跑 Pro 发布检查脚本。

**看板与 SIM 状态缓存**（`7c5b7bec`、`c1e67332`）：`dash.uc`、`registration.uc`、`registration.sh` 采用 Pro 版本（包含根目录的全部逻辑），连同看板测试夹具和 `test_native_dashboard`、`test_dashboard_info`、`test_power_supply`、`test_sim_events`、`test_registration_ucode`。Pro 的平台分支由 `/etc/mu300/platform`、`/etc/mu300/model` 或 modemd 的 `card` 字段决定，UMS9620 上都不存在。UMS9620 上会变的行为：

- 开机后经 CPIN 确认的空卡槽，在关射频（`SFUN=3/5`、`CFUN=0`）后仍显示“无卡”，不再变成“未知”；换卡提示会清掉旧快照（提示本身不算无卡证据）。
- hostapd 回退路径（station dump 为空时）只列出已关联的终端。
- rpcd/命令行调用自己建立的 ubus 连接用完即关。
- Wi‑Fi 宽度显示全部数字（SC2355 的 20/40/80 MHz 显示不变）。

`mu300dash` 同时涉及物理 SIM、流量备份和按键，留到对应组都合并后处理。

**流量统计后台**（`975bd3de`）：`traffic` 三方合并只有一处冲突（根目录的备份导出/导入方法，保留）。`traffic-core.uc` 采用根目录版本。Pro 的改动：默认映射为 `sipa_eth0`/`sipa_eth8` 时，统计该卡整组 8 个 SIPA 端口，迁移时不导入旧计数。根目录自己的代码已经按“每卡 8 个 CID 端口”处理数据接口（`mobile-data` 用 `sipa_eth$((CID-1))`，`dashboard-network.sh` 的 `dash_data_cid`），所以这在 UMS9620 上也是该卡的数据范围，空闲端口计数为 0。合并时另做两处衔接：整组判断用实际生效的配置（导入时按导入的设备覆盖解析）；导入的账本直接标记为整组计数。手动运行的账本测试（直接执行）：`traffic_core` 42 项、`traffic_csv` 25 项、`traffic_dual` 52 项两棵树都通过；`traffic_service` 需要带 overlay 的镜像（`/opt/mu300/lib/sms-pool.sh`），合并前后同样失败。流量页面 `traffic.js`、`common.js`、`mu300dash` 和 ACL 留到 LuCI 页面组：Pro 采用根目录页面需要 `common.js` 先有备份 RPC。

**按键、LED、sysd**（`46693452`、`aa0db3d1`、`04e2e740`）：

- `mu300-sysd` 三处冲突都在按键分发。合并规则：F50 Pro 的单键路径（MU3356 的 KEY_HOME，`f50pro-key-action`）先判断，其余机型沿用根目录规则（U30 Air 功能键/电源键、V50 的 KEY_FN 可配置动作）。U30 Pro 上 `button_model()` 为 `u30pro`，处理方式不变。共享后事件过滤不再丢掉 V50 的 KEY_FN（Pro 版本的过滤条件只认 138/116）。
- `mu300-led`、`led-status`、`mu300-buttons` 和五个测试三方合并无冲突。根目录侧新增的内容都以 `/etc/mu300/model == f50pro` 为条件；Pro 侧得到 U30 Air 的关机指示和电量颜色规则（按设备判断）。
- `buttons.py` 采用 Pro 版本（新增的循环设置和 `button-cycle.uc` 只用于 f50pro/u30pro）；两个 `button-cycle.uc` 加入根目录树（UMS9620 机型不用），`test_configurable_buttons` 采用 Pro 版本。
- LED 设置页 `leds.js` 一处冲突：两边各加了一个机型判断，都保留，并先判断 F50 Pro（它的 PMIC 节点与 F50 同名），使 F50 Pro 的默认亮度保持 127。`uci-defaults/90-mu300` 采用根目录版本：只有 `mu300-device` 输出 `f50` 时默认 55，两个 Pro 产品输出 `u30pro`，仍为 127。
- `mu300-hw` 暂不合并：Pro 镜像用的是 `devices/u30pro/overlay` 里的副本，但 Pro 的 `test_boot_backport` 仍描述 Pro 的共享副本，随 Wi‑Fi 启动组（`wifi-ready`、`wifi-start`、`test_boot_backport`）处理。
- 仍按平台各自保留的测试：`test_button_events`（两边分别测 U30 Air/V50 与 F50 Pro 的场景，都针对合并后的 `mu300-sysd` 通过）、`test_buttons_delivery`、`test_shell_thermal_logging`（两边测的是不同驱动）；按键/LED 的 LuCI 页面 `buttons.js` 留到 LuCI 页面组。

**测试夹具**（`94f96510`）：`test_modemd` 的 ubusd 在启动途中收到 SIGTERM 会忽略（qemu 下 20 次中 19 次；启动 1 秒后再发，10 次中 0 次）。跳过的用例在 setUp 后立即结束，正好落在这个窗口。tearDown 等 5 秒后改为强制结束这个夹具进程。

验证（离线）：三组各自受影响的模块全部通过（根目录 19 个模块 227 个用例、Pro 22 个模块 267 个用例），Pro 发布检查脚本与基线相同；`94f96510` 上两棵树的全量运行只剩已知的环境失败。

U30 Air 实机要看的：看板的 SIM 状态和终端列表；双卡流量账本，以及各 `sipa_eth*` 的计数（确认非数据端口是否有流量）；Wi‑Fi 频段切换；功能键双击、电源键双击、长按关机的指示灯；短信转发里的电量状态。

到这里两边不同的文件为 137 个。

B4 构建（`e5747b8c`，外层包 `release/b4-e5747b8c/`，SHA-256 `53b0f411d5d9a445db4bfa68d9d32390ce6c319b33e9cf42b50dac7987d93512`）。第一次构建停在 Pro 根文件系统检查 `tools/test-u30pro-root.py`：它把 `mu300-sysd` 的 `on_line()` 截出来，配上常量桩在 Pro 根里执行，合并后的事件过滤调用了桩里没有的 `function_key()`。`e5747b8c` 在桩里补上（V50 以外就是 `code == KEY_WIFI`），两种期望的按键分发都用镜像的 ucode 复现通过后重新构建。

与 B3 逐文件比较（事实）：

- U30 Pro、F50 Pro：根文件系统文件数不变，内容变化的是 `mu300-sysd`、`mu300-led`、`led-status`、`mu300-buttons`、`traffic`、`traffic-core.uc`、`leds.js`、`uci-defaults/90-mu300` 和版本信息。
- mu300：本组合并的 `dash.uc`、`registration.uc`、`registration.sh`、`traffic`、`buttons.py`、`mu300-sysd`、`mu300-led`、`led-status`、`leds.js` 有变化，新增两个 `button-cycle.uc`。另外还有一项不是代码改动带来的：根目录的构建每次都从基础根文件系统重新组装，并从在线源 `downloads.openwrt.org/releases/25.12.6` 下载软件包。这次第一次下载失败（`wget ... Operation not permitted`），重试成功；源里的 `dnsmasq-full` 已从 2.93-r2 更新到 2.93-r4，`libcrypto.so.3`、`libelf`、`libgdbm` 和几个 Python 包的 `RECORD` 版本号不变、内容变了。下载出错的 `libreadline` 与 B3 相同。内核仍只差构建序号、时间和 build-id。

### 6.8 第三批：其余可干净合并的文件

对剩下的文件统一做一次三方合并：68 个没有冲突。没有冲突只说明文本能合，另一侧带进来的改动仍逐个看是否有平台判断；下面按功能分组提交（`12f06b48`～`46bbb2e5`），每组跑受影响的模块和 Pro 发布检查。

| 组 | 提交 | 内容与在 UMS9620 上的影响 |
|---|---|---|
| 充电与 CPU | `12f06b48`、`a5cc5400`、`68bd395e` | 充电：根目录得到 U30 Pro 原生充电路径（按 `u30pro` 判断，F50 Pro 除外）；U30 Air 上一处变化：只设置了“充满一次”时，供电事件也会重新应用策略。CPU：电压域数量和 TEE 的 CPU0 规则看 `/etc/mu300/platform`；`sml-voltage-check` 只有 `--domains 2` 才走 UMS9632 解码，`cpu-voltage-platform` 只传一个文件，UMS9620 仍走三域路径。**有意保留根目录行为的一处**：Pro `548eef39` 让其他平台按内核能力关闭 CPU0，UMS9620 上没有验证过；Pro `9a58a0b8` 又因 TEE 把 U30 Pro 的 CPU0 固定。共享版本在所有平台都保持 CPU0 在线（两个已发布产品本来就是这样），手动夹具 `cpu_cores_fixture.sh` 相应改写，两棵树直接运行都通过 |
| 锁频后台 | `7b1b1531` | `lock`、`lock-apply.sh` 采用 Pro 版本，新增内容都在 `pro_mode_order()`（平台为 `u30pro`）之后。UMS9620 上命令和顺序不变：仍先 `SP5GRAN` 后 `SPTESTMODE`；开机回放读 ENDC 改走 `read_field`，但仍是同一个 2 秒的 `lock_at` 调用 |
| 调制解调器 | `0c92d0b1` | `mu300-at`、`cell`、`mu300cell.sh` 采用 Pro 版本：U30 Pro 的仅守护进程模式和卡代际文件名有平台判断；传给 `mu300cell-v6.sh` 的 `MU300_SIM_URC` 在 UMS9620 上就是它的默认值。**U30 Air 上会变**：IPv6 先设 `accept_ra=2` 再重新启用，第一次路由请求不会在 `accept_ra=0` 时发出 |
| 设备端安装与升级 | `719002b6`、`951bf184` | `android-install.sh`、`tf-install-worker.sh`、`tf-payload-manifest.py`、`mu300-update` 采用 Pro 版本，新增内容要么只在 Pro（`MU300_PLATFORM=u30pro`），要么需要显式开启（`MU300_TF_DEFER_BOOT=1`）；`mu300-update` 多保留 `opt/mu300/vendor`，旧根没有这个目录时跳过。Pro 的 `test_update` 有两个用例读 `devices/u30pro` 文件，根目录暂用自己的版本 |
| Wi‑Fi 启动 | `0c015633` | `mu300-hw`、`wifi-ready`、`wifi-start`、`test_boot_backport` 由 Pro 采用根目录版本。Pro 镜像用自己的 `mu300-hw`，不调用这两个脚本，`wifi-start` 加载的是 SC2355 驱动，所以 Pro 镜像行为不变 |
| SIM 与杂项 | `855ebb6f`、`46bbb2e5` | `mu300-dual-radio`、`mu300-platform-config`、`mu300-radio-allowed` 的新增分支只对 `u30pro`；`mu300-data-sim`、`mu300-sim-radio` 两边合并（Pro 得到 V50 单射频处理，根目录得到 U30 Pro 分支，都按设备判断）。**U30 Air 上会变**：`action` 在 `ifup`/`ifdown` 失败时报错，不再返回成功；`hotspot` 给 `network reload` 10 秒并检查 ubus 错误。USB 主机热插拔的通道探测进入 Pro 树（`device-usb` 已在 b-f-usb 共享） |

暂不合并、各自保留的（原因）：`desktop/`（桌面安装路径将退役，Pro 版本还依赖只在 Pro 树的 `tools/target-root.py`）；`mu300-modem-coldboot` 与 `test_charge_boot`（U30 Air 加载器补丁，Pro 镜像删除这个文件，测试依赖根目录的 `test_modem_loader`）；`v50-card.sh`（参数变为 4 个，等 V50 SIM 组的 `mu300-v50-sim`）；Wi‑Fi 补丁（Pro 构建另外暂存 chanlist-band 补丁，根目录已并入 no-DFS 补丁）；`test_wifi_channels`、`test_sim_radio`、`test_static`、`test_update` 中依赖上述组或 Pro 设备文件的用例；页面和浏览器辅助脚本（等 LuCI 组的 `common.js`）。

验证（离线）：`46bbb2e5` 上两棵树全量运行（根目录 1541 个用例，Pro 1629 个），失败集合都只剩相同的 10 个已知环境失败。还没有构建。

U30 Air 实机要多看的：只设“充满一次”时插拔电源；移动网络的 IPv6 地址；看板上的数据开关和热点开关。

B5 构建（`abf3e0bd`，外层包 `release/b5-abf3e0bd/`，SHA-256 `264c1da1d5353201834c41880846deed5abe6415558d4f140d262f2a8ce6fdfa`）。第一次打包时构建容器短暂连不上 `archive.ubuntu.com`，找不到 `wireless-regdb`；确认网络恢复后按规定 `clean-staging` 清掉失败的暂存再构建。与 B4 逐文件比较：U30 Air 镜像只有本节合并的文件和版本信息变化，这次软件包数据库没有变化；两个 Pro 镜像变化的是 `90-unisoc-usb-host`、`mu300-data-sim`、`mu300-sim-radio`、`wifi-ready`、`wifi-start`、`cpu-cores.uc` 和版本信息。B5 尚未上机：重装前设备从 USB 断开，未再连上。

上机前的 B1 状态（U30 Air，供对照）：内核提供 `/sys/devices/system/cpu/cpu0/online`（0644），所以 Pro 的“按内核能力关闭 CPU0”在 U30 Air 上确实会生效，共享版本保持 CPU0 固定是必要的；当时数据卡为卡 1（无数据业务），卡 2 射频关闭，WAN 未连接，各 `sipa_eth*` 计数为 0。

到这里两边不同的文件为 97 个。剩下的主要是：LuCI 页面组（`common.js`、各页面、`mu300dash`、ACL、菜单、翻译、Makefile）、有冲突的 SIM/V50 组（`data-sim`、`product-form`、`mu300-v50-sim`、`sim.js` 等）、Wi‑Fi 补丁组、NFC 组、`desktop/`、旧构建脚本，以及文档和两套构建驱动（阶段 C）。

### 6.9 第三批：LuCI 页面、NFC、启动链

方法同 6.7、6.8：三方合并，冲突逐处判断。页面没有自动化的浏览器测试，合并后的 JS 都用 Node 编译检查；`device.js` 另用假 DOM 跑了 `paint()`。

| 组 | 提交 | 内容 |
|---|---|---|
| 页面与 `common.js` | `75e1edb4`、`e857e6c0` | `common.js` 六处冲突：`slotName` 和物理卡判断用 Pro 的（多了 F50 Pro、U30 Pro，V50 的显示相同）；流量 RPC 用根目录的（显式卡槽、备份调用；不传卡槽时取当前选择的卡，与 Pro 的 `scopedRpc` 一致）；翻译取条目多的一方；导出列表取并集。`home.js` 加 Pro 的高速轨显示，`traffic.js` 用根目录页面（备份界面、按卡刷新），`locks.js`、`apn.js`、`sim-radio.js` 用 Pro 的。翻译目录 `.po` 和 `.lmo` 用 Pro 的（包含根目录的每一行）。Node 测试 `dashboard_sim_follow.js` 补进根目录树 |
| NFC | `c223199f` | 后端、页面、测试用 Pro 的：Wi‑Fi 标签状态 `content_state` 只在 u30pro/f50pro 输出，UMS9620 上输出和显示不变；保存后的提示改为显示保存后的状态 |
| 按键设置页 | `966cfef2` | 循环切卡设置（只在 F50 Pro/U30 Pro 显示）用 Pro 的；保留根目录关于“单击立即响应、250 毫秒双击”的说明和翻译 |
| USB 角色页 | `73b2e741` | `device.js` 合成三种模式：`role_native`（UMS9632，原生选择 自动/主机/设备，F50 Pro 外部供电提示）、`force_role_supported`（UMS9620，强制数据角色，自动跟随 Type‑C）、两者都没有（只有主机/设备）。假 DOM 检查三种模式的选项文字、可见性和默认值 |
| 启动链与安装 | `c5008a89` | `android-bootchain.sh` 只在 ums9632 上接受 MU3356/MU5358（U30 Air 的 MU5352 不匹配）；`mu300-vendor-from-device.sh` 的 U30 Pro 分支看平台标记；`test_bootchain`、`test_tf_reliability` |
| 测试 | `cad42340` | `test_sms_slot_receive` 用 Pro 的 `sync` 桩；`test_bluetooth_gateway` 保留根目录的“请求方提前断开”用例（网关代码两边已相同） |

试过又撤回的（`12ec4212`、`32eb92bf`）：让 Pro 树也用根目录的 `build-rootfs.sh`、`build-openwrt-tf-magisk.sh`、`make-release.sh`。Pro 构建不调用它们，但 Pro 的 `test_wifi_channels`、`test_static` 描述的是 Pro 自己的副本；而且 Pro 构建把 Wi‑Fi 补丁（no-DFS 加单独的 chanlist-band）打进保留的预备根目录、用摘要回执校验，改补丁需要阶段 C 的统一构建入口。

验证（离线）：每组受影响的模块和 Pro 发布检查脚本都只剩已知的环境失败。

到这里两边不同的文件为 66 个。分类：

- 需要你决定（2026-12-01 已决定，两项都按建议实施，见 6.10）：
  1. V50 物理 SIM 的实现。根目录的 `mu300-v50-sim` 是完整的原实现（含 eUICC 保护等后续改动）；Pro 把它改成调用共享引擎 `mu300-physical-sim` 的 7 行入口，引擎同时服务 V50、U30 Pro、F50 Pro。选项 A：V50 继续用根目录实现，Pro 产品用引擎，`mu300dash` 等按机型分流（按 AGENTS.md“迁移未完成就保留原实现”）。选项 B：把根目录之后的 V50 改动移植进引擎，统一一套实现，但没有 V50 实机可以验证。涉及 `mu300-v50-sim`、`v50-card.sh`、`data-sim`、`product-form`、`sim.js`、`mu300dash`、ACL、`test_v50_sim`、`test_physical_sim_rf`、`test_product_form` 等。分析（事实）：两条线分叉后对 V50 切卡各有对应的提交（11-06、11-10 eUICC、11-20 按键与切卡、11-27 切卡修复），根目录 `mu300-v50-sim` 的 298 行代码中有 109 行在 Pro 引擎里找不到原样对应，其中包括 `preinit`（基带启动前恢复 SIM 线路，`android-vendor-start` 在 V50 上调用）和带板号的 `v50_card_map`/`v50_active_card`。选项 B 因此是约百行、涉及 SIM 线路的语义移植，没有 V50 实机可验证；建议选项 A。
  2. 电量历史页面按平台选后端：根目录是 `unisoc-battery-history`，Pro 是 `u30pro.battery`，菜单各自依赖不同的标记文件。LuCI 菜单的多个文件依赖是“都要存在”，需要定一种显式的分流方式（例如两个菜单项各依赖自己的标记，或者两个后端发布同一个标记和对象名）。涉及 `battery.js`、菜单、ACL、`dashboard_battery_history.py`。分析（事实）：根目录的后端是 ucode 守护进程 `battery-history`（`unisoc-battery-history`）；Pro 的 `u30pro.battery` 由 U30 Pro 的 ucode 守护进程 `u30pro-battlog` 发布（这里原写“屏幕程序 `u30pro_ui.c`”，有误，见 6.10 的更正），F50 Pro 没有电池，不提供。两边都提供 `history(range, points)`。建议：页面代码抽成一个共用模块，两个很薄的入口各自固定对象名，菜单两项各依赖自己的标记文件（每台设备只会出现一项）；不在运行时“试一个、失败换另一个”。
- 阶段 C：文档和根目录说明文件、两套构建驱动、旧构建脚本与 Wi‑Fi 补丁、包的 Makefile（两棵树文件集合不同）、`mu300-modem-coldboot` 与 `test_charge_boot`（UMS9620 专用，依赖只在根目录的 `test_modem_loader`）、SIPA 测试夹具、读 `devices/u30pro` 的测试（`test_update`、`dashboard_sim.js`、`test_product_form` 的部分用例）、`roaming_target.sh`。
- 阶段 D：`desktop/`（桌面安装路径退役）和 `test_desktop_binary_io`。
- 各平台分别保留的测试：`test_button_events`、`test_buttons_delivery`、`test_shell_thermal_logging`，以及几个浏览器辅助脚本。

### 6.10 两项决定的实施：V50 物理 SIM（方案 A）与电量历史

决定（2026-12-01）：两项都按 6.9 的建议实施。

| 组 | 提交 | 内容 |
|---|---|---|
| V50 物理 SIM | `c3504172`、`d24f72d2` | V50 继续用根目录的 `mu300-v50-sim`（含 `preinit`、按板号的卡映射、eUICC 保护）、`v50-card.sh` 和 `mu300-v50-card-pair`，三者进入 Pro 树。Pro 引擎 `mu300-physical-sim` 只服务 U30 Pro/F50 Pro，去掉 V50 分支（它按旧的三参数调用 `v50_active_card`，换成根目录的 `v50-card.sh` 后本来就会出错）。`mu300dash` 的 `sim_get` 和共享的 `physical_sim_get` 按 `mu300-device` 选后端：u30pro 用引擎，其余用 `mu300-v50-sim`（非 V50 机型返回 unsupported）。`data-sim` 合并两边的单卡和卡源组合目标；`sim.js` 只留一份页面，V50 的标签、说明和卡源组合编辑器保持根目录的样子，U30 Pro/F50 Pro 保持 Pro 的样子（引擎的状态带 `model` 字段，V50 的不带）。Pro 树得到根目录的流量备份 RPC，根目录得到 Pro 按键设置的 `cycle` 参数。`product-form` 用 Pro 的 F50 Pro/U30 Pro 配置。测试：`test_v50_sim` 抽出共用夹具，V50 用例测根目录实现，Pro 的 `test_u30pro_cards`/`test_f50pro_cards` 继承 `PhysicalCardsFixture` 测引擎；`test_physical_sim_rf` 只在有 `devices/u30pro` 时加入 Pro 夹具；`dashboard_sim.js` 两棵树都检查 V50 卡源组合；根目录独有的 `test_v50_single_rf_update`、`v50_sources_browser.py` 进入 Pro 树 |
| 电量历史 | `6abd10ef` | 页面主体移到 `mu300/battery-view.js`；`view/mu300/battery.js` 固定 `unisoc-battery-history`，新增的 `view/mu300/battery-u30pro.js` 固定 `u30pro.battery`。菜单两项：原有的 `admin/modem/battery` 依赖 `/run/unisoc-battery-history/present`，新增的 `admin/modem/battery-u30pro` 依赖 `/run/u30pro-battery/present`，标题和顺序相同，每台设备最多出现一项；运行时不试探、不回退。ACL 允许读取两个对象的 `history`。新测试 `test_battery_entries`（菜单、ACL、入口，并用 Node 跑一次刷新，确认只调用固定的对象）；浏览器辅助脚本改为加载共用模块和各个入口；Pro 的菜单检查和 `test-u30pro-root` 跟随新节点和新文件 |

更正：6.9 说 `u30pro.battery` 由屏幕程序 `u30pro_ui.c` 发布，这不对。发布者是 U30 Pro native-control 覆盖层里的 ucode 守护进程 `u30pro-battlog`，它同时写 `/run/u30pro-battery/present`；屏幕程序只读它的输出。F50 Pro 镜像也装了这个守护进程，但因为没有电池（`profile.json` 中 `battery: false`），打包时不启用，所以 F50 Pro 仍然没有电量页。分流方式不受影响。

**U30 Air 上会变**：电量页的功率改用 Pro 的带符号显示，放电时显示负值（例如“-2.56 W”，原来是“2.56 W”），和电流的符号一致。U30 Pro 的电量页地址从 `admin/modem/battery` 变为 `admin/modem/battery-u30pro`，菜单位置和标题不变。

验证（离线）：
- 两棵树全量运行（根目录 1551 个用例，Pro 1654 个），失败集合都只剩相同的 10 个已知环境失败。
- Pro 发布检查 31 个脚本中 29 个通过，另两个是构建外的基线失败。其中 `u30pro_battery_history` 改用 podman 代替 `docker`、指向 25.12.6 镜像单独运行后，9 项全部通过（包括用镜像里真实的 ucode 解析新菜单节点）；根目录的 `battery_history.py` 同样 12 项通过。
- 两个电量页入口用本机 Chrome 无头模式实际渲染：4 张卡片和图表正常，时间范围切换只调用各自的对象。
- 没有 V50 和 U30 Pro 实机，这两组只有离线验证；U30 Air 上可见的变化只有电量页的功率符号。

到这里两边不同的文件为 51 个，都属于阶段 C、阶段 D 或各平台分别保留的测试（分类见 6.9）。

## 7. 阶段 C：删除 Pro 树里的重复副本

阶段 C 的原则是只改结构、不改镜像：每一步都要构建，三款镜像与 B9（`311ffeec`）逐文件比较。

### 7.1 C1：Pro 改从仓库根读共享文件

| 内容 | 做法 |
|---|---|
| 两个根 | Pro 代码里 `TOP` 是平台目录（`platforms/ums9632`：`devices/`、Pro 的工具、测试、文档），`REPO = TOP.parents[1]` 是仓库根，共享文件一律从 `REPO` 读。规则写死，没有“先找这里、找不到再找那里” |
| 打包 | `u30pro-package.py` 先复制仓库根的 `rootfs/overlay` 和 LuCI 插件，再叠加平台目录里 Pro 独有的 `mu300-physical-sim`、`carrier.uc`；插件里 6 个只属于 UMS9620 的文件（电量历史守护进程、其 init、配置和 ucode 模块，USB gadget 热插拔，`usb-superspeed-capable`）显式删除，因此变空的目录一并删除，根目录检查断言它们不在镜像里。`release-identity` 改读仓库根的 `release-version` |
| 发布检查 | `test-u30pro-root.py` 的源码表都相对仓库根，平台文件写全路径 `platforms/ums9632/...`；`test-u30pro-native.sh` 里共享的检查从仓库根运行。回执记录整个仓库的源码树 |
| 构建记录 | `u30pro-runtime.py` 的输入名改为相对仓库根；编译时把仓库根也映射成 `/source`（平台目录的映射在后，GCC 先匹配后者），二进制里嵌入的路径与以前相同 |
| 测试 | Pro 的 `tests/helpers.py` 改成加载根目录 `tests/helpers.py` 的薄入口；Pro 测试自己推算 `TOP`、`REPO`；混合了平台和共享文件的源码表按“`devices/` 走平台目录，其余走仓库根”读取。被 Pro 测试导入的共享测试模块按自身位置推算仓库根。共享测试原来看 `TOP/devices` 决定是否运行 Pro 用例，改为看 `platforms/ums9632/devices`，所以 Pro 用例现在也在根目录测试里运行 |
| 文本比对的测试 | `test_bootchain`、`test_desktop_extensions`、`test_mu300_ext` 按源码文本断言，改为同时接受 `TOP/` 和 `REPO/` 写法 |

### 7.2 C2：删除

| 删除 | 数量和说明 |
|---|---|
| 与根目录相同的副本 | 2212 个（含整个 `upstream/` 副本） |
| Pro 发布从不调用的旧构建脚本 | `openwrt/build-rootfs.sh`、`tools/make-release.sh`、`tools/build-openwrt-tf-magisk.sh` |
| 其他 | Pro 的 `mu300-modem-coldboot`（Pro 打包本来就从镜像里删掉它）、`installer` 符号链接、过时的 `.gitmodules`、Pro 的 `test_static.py`（根目录版本套在 Pro 树上，只多了对旧构建脚本的断言） |

按平台保留、暂不删除的相同文件（22 个），原因是共享脚本会从自身目录读到按平台不同的文件：

- hostapd 构建单元（8 个文件：`build-hostapd.sh`、`build-hostapd-inner.sh`、`hostapd.Dockerfile`、`patch-hostapd-sae.py`、`hostapd-unisoc-sae.h`、`hostapd-unisoc.sh`、`hostapd-unisoc.uc`、`wifi-sae-state.py`）：`wifi-sae-state.py` 用同目录的 SAE 补丁计算 Wi‑Fi 包的指纹，两个平台的补丁不同。等 SAE 补丁经实机测试合并后删除。
- `desktop/`：Pro 打包运行 Pro 的 `desktop/package.py`，它导入同目录的模块，其中几个按平台不同。阶段 D 随桌面安装路径退役。

配套改动：`fusion-build.py` 只读唯一的 `release-version`；`test_modemd_modules` 改为检查各镜像实际取模块的位置，并断言平台目录不遮盖共享模块；`test_mu300_ext`、`test_rootfs_container_copy`、`test_fusion_integration` 不再比较平台副本；Pro 的 `test_charge_boot`、`test_build_release`、`test_wifi_channels` 删掉针对已删除文件的用例。

Pro 树从 3124 个文件减到 905 个，没有符号链接。

### 7.3 验证

- 删除前先在临时检出里试删，按测试和预跑的发布检查结果补齐 C1 漏改的路径。只在构建里才会走到的地方，靠在构建锁下单独预跑源码检查和根目录检查发现（`build-release.py run`）。
- 两套全量测试（根目录 1551 个用例，Pro 295 个）只剩已知的 10 个环境失败；删除前 Pro 测试实际运行的 1588 个用例，删除后全部仍在根目录或 Pro 测试里运行。
- B10（`44d7888a`）与 B9 相比多了两个空目录（上面 6 个文件删除后留下的），已修正。B11（`316db775`，外层 ZIP SHA-256 `b7618eb60fd479dcde3696e654b7c5bf159e3a1fcfc33ddc1b75a805c2f791c9`）与 B9 的三款根文件系统只差版本标识；MU300 另有每次重新链接的内核。安装包里另外三处差异都有原因：Pro 的 `desktop/installer.py`（从源码树运行时找仓库根的安装器，发布包里不走这条分支）；`docs/HARDWARE-RUNTIME.json`（构建记录里源文件名多了 `platforms/ums9632/` 前缀、构建脚本哈希变了，9 个原生程序的哈希和大小都不变）；版本信息。
- 因为编辑了 `u30pro-compiler.py` 和 `u30pro-runtime.py`（它们把自身哈希记入构建记录），B10 重编了 busybox、开发库和 Pro 原生程序，结果与 B9 逐字节相同。
- 根目录检查里目标 Python 下的单元测试原来 8 组同时运行，预跑时 `test_data_events` 一个依赖 5 秒退出时限的用例超时过一次，改为每次最多 4 组。

### 7.4 C3：一个构建入口、一份布局

| 内容 | 做法 |
|---|---|
| 入口 | 仓库根的 `tools/build-release.py` 也接收 `u30pro-6.18`、`f50pro-6.18` 和 UMS9632 的 `bootstrap`、`compile`、`build`，交给 `platforms/ums9632/tools/u30pro-build.py` 的 `dispatch_release`，用同一把工作区锁和同一个任务类，所有日志写到仓库根的 `out/build-logs/`、`out/build-state/`。一次调用只选一个系列；`all` 仍表示 MU300 的配置，UMS9632 的产品要写明。Pro 的 `build-release.py` 删除（它的锁、任务、产物校验与根目录的几乎相同） |
| 任务编号 | 精确到微秒（原来 Pro 就是这样）：同一进程先后为两款产品建任务时编号不会重复 |
| 布局 | 只留 `tools/build-layout.json`。MU300 的键仍在顶层（MU300 构建、`lpac-state.py`、安装器工具照旧读取），UMS9632 的设置原样放在 `ums9632` 一节；`build-settings.py` 只读这一节，缺这一节直接报错。本地覆盖文件 `extends` 这个文件，只在自己的 `ums9632` 一节里写要改的键 |
| fusion | `fusion-source-build.py`、`fusion-build.py`、`fusion-bundle.py` 都调用这一个入口；UMS9632 的内层 ZIP 仍输出到 `platforms/ums9632/release/` |

在构建锁下手动运行命令时，当前目录是仓库根，例如：
`python3 tools/build-release.py run --profiles u30pro-6.18 --workspace /srv/fusion/ws --label X -- sh platforms/ums9632/tools/test-u30pro-native.sh`。

验证：B12（`357657aa`，外层 ZIP SHA-256 `26ac8a7be71e43513fb0a5543f42a6b89d3fb34d197d1e035958b72d49ca9616`）经由统一入口编译、打包，三款根文件系统与 B11 只差版本标识。第一次 B12 因并行检查的偶发失败停止（见下），第二次停在合并步骤（`fusion-bundle.py` 还在加载已删除的 Pro 入口，已修正后用同一批内层包合并）。两套全量测试只剩已知的环境失败。

Pro 源码检查的默认并行数从 8 降到 4：8 项同时运行时，`u30pro_wallpaper_scenes` 的 `docker exec` 曾一次拿不到输出（podman 争用）；4 项时源码检查用时 138 s（串行时 405 s）。

### 7.5 C4：测试和 CI

- `tools/run-tests.py` 运行 `tests/` 和 `platforms/ums9632/tests/`，每个目录一个 unittest 进程（平台目录保留了部分与共享测试同名的模块）。`test_run_tests` 保证每个平台的测试目录都在入口里、CI 运行平台测试。
- `Tests` 工作流在 Linux 上增加 UMS9632 平台测试；Pro 嵌套的 `.github/`（GitHub 从不执行，且调用已删除的 Pro 入口）删除。
- `test_u30pro_charge_boot` 改为镜像确实存在才运行（CI 机器有 docker 但没有这个 ARM64 测试镜像）。
- 在没有任何测试环境变量的普通环境里，平台测试 295 个全部通过（43 个按条件跳过）。

### 7.6 C5：剩余差异和文档

到 C5 结束，Pro 目录里和仓库根同名的文件只剩按平台保留的几类。`tests/test_platform_tree.py`
逐个登记原因：新出现的同名文件，或登记了但已经不存在的文件，都会让测试失败。

| 文件 | 去向 |
|---|---|
| `.gitattributes`、`.gitignore` | 平台的规则加上 `platforms/ums9632/` 前缀并入根目录；合并前后每个平台文件的属性、每个探测路径的忽略结果都不变。根目录另外忽略 `tools/build-layout.local.json`（C3 之后本地布局放在这里） |
| luci 插件的 `Makefile`、`README.md` | 平台的 Makefile 副本没有构建读取，删除；README 并入 U30 Pro 电源通知一段 |
| `test_sim_radio`、`buttons_rpc_http.py`、`boot_settings_target.sh` | 平台版本是超集，根目录采用，删除副本 |
| Wi‑Fi 无 DFS 补丁 | **合并撤回，按平台保留**。根目录改用平台的拆分方式后，生成的 `hostapd.uc` 与 B12 不同（`device_chanlist_band` 的位置和空行，逻辑相同）；反过来改平台的补丁会让预备根的补丁回执失效 |
| `test_wifi_channels`、`test_wifi_patch_layout` | 合成一套：`test_wifi_patch_layout.PLATFORMS` 写明各平台的补丁清单和应用顺序，布局、内容和 OpenWrt 容器测试对每个平台都跑，并核对 `stage-wifi-patches.py` 的清单；平台的 `mu300-wifi-band` 宽度用例并入共享测试；暂存工具自己的测试改名 `test_u30pro_wifi_patches` |
| `test_button_events` | 一个测试，按产品分场景（U30 Air/V50、F50 Pro），各带自己的桩 |
| `test_buttons_delivery` | 一个 OTA 流程，按产品分别给保存的设置和载荷 |
| `test_update` | 并入 U30 Pro 充电模式和 Wi‑Fi 中继的两个更新用例 |
| `dashboard_sim.js` | 采用平台版本（覆盖 V50、U30 Pro 和全部 F50 Pro 变体） |
| `roaming_target.sh` | 保留根目录的真实私有 ubus，加入共享的 `signal_queue.uc`（平台的 `u30pro_channels.uc` 已在 `test-u30pro-root.py` 里运行） |
| `test_charge_boot` | 平台版本是共享测试的子集，删除 |
| `test_shell_thermal_logging` | 两边测的是不同驱动，平台版本改名 `test_u30pro_shell_thermal_logging` |
| `test_build_release`、`test_publish_completed` | 平台版本改名 `test_u30pro_build_release`、`test_u30pro_publish_archive`；其中锁和归档用例与共享测试测的是同一个入口，删除 |
| `dashboard_usb_state_layout.py` | 暂按平台保留。这是手动运行的 Playwright 脚本，平台版本增加 U30 Pro 原生 Type-C 策略、缺少根目录的强制角色用例；本机没有 Playwright，合并后无法运行验证 |
| `AGENTS.md`、`README.md` | 平台规则并入根 `AGENTS.md` 的 UMS9632 一节，并删去已失效的安装器符号链接说明；README 增加 U30 Pro 屏幕功能、平台目录说明、来源记录和平台文档索引 |
| `AGENT-BUILD`、`LOCAL-BUILD` | 根目录文档各加 UMS9632 一节，描述统一入口；平台的本地构建细节改名 `platforms/ums9632/docs/UMS9632-BUILD.zh-CN.md`，命令改为在仓库根目录运行；平台的公开构建指南同步更新 |
| `BUILD.md`、`FINDINGS.md`、`FUSION-RELEASE`、`U30AIR-CHARGER-BOOT` | 平台副本是根目录的旧子集，或 U30 Air 专属的旧版本，删除 |
| `PRODUCT-FORM`、`INCOMING-CALL-ALERTS` | 平台版本是超集，根目录逐字节采用；UMS9632 发布包改从根目录取，包内文件不变 |
| `DATA-ROAMING` | 平台版本是 U30 Pro 的产品文档（nr6/nr7 通道和实机验证），改名 `U30PRO-DATA-ROAMING-20261103.zh-CN.md`，发布包里的文件名不变；根目录文档链接到它 |
| `NATIVE-KERNEL-APK`、`WIFI-CONFIG-PRESERVATION` | 根目录文档末尾加入平台独有的段落（U30 Pro 的交付和软件源退役；U30 Pro 充电圆环） |

顺带修正了 C2 留下的两处：`test-u30pro-cards.sh` 在平台目录里找已删除的共享测试，实际什么都没运行；
平台检查清单里的 `test_buttons_delivery` 指向已删除的副本。

按平台保留的文件（`test_platform_tree` 的登记）：hostapd 构建单元（8 个）、Wi‑Fi 无 DFS 补丁、
SIPA 夹具（2 个）、平台测试入口 `tests/helpers.py`、`desktop/` 和 `test_desktop_binary_io`（阶段 D 退役）、
`dashboard_usb_state_layout.py`。

验证：两套全量测试只剩已知的 10 个环境失败（与 C3 时的名单相同），平台测试 232 个全部通过；
Pro 源码检查（59 项）和根目录检查在 B13 构建中重新运行并通过。B13（`5f0a24b7`，外层 ZIP SHA-256
`d0e1f9e8be00f8706db35fdf0151d2d06766418b177bdaf734141e9dc9180c7a`）与 B12 相比，三款根文件系统只差版本标识
（`image-version`、`release.json`、OTA `current.json`，MU300 另有 `apk.log`），发布包只差标识和每次重新链接的
MU300 内核；UMS9632 包里的 `DATA-ROAMING`、`PRODUCT-FORM`、`INCOMING-CALL-ALERTS` 三份文档逐字节不变。

浏览器脚本（手动运行，Playwright 1.65.2 + Chromium 159，Windows）：26 个全部运行通过。其中 6 个在合并后已经失效，已修正：
`dashboard_usb_state_layout.py`（缺少按键组件桩，见上表）、`auto_mode_placement_browser.py`（锁定页加载漫游组件，缺少桩）、
`sim_follow_browser.py`（读文件未指定 UTF-8，在中文 Windows 上按 GBK 解码失败）、`cpu_idle_browser.py`（E5 仓库改为可选的 `--peer`）、
`u30pro_wallpaper_browser.py`（改用 Playwright 自带的 Chromium：已安装的 Chrome 在无头模式下录出的测试视频是空的；`--browser` 可另选）。
`boot_auto_browser.py`、`boot_settings_browser.py` 需要 `--repo`/`--browser`，`browser_wifi_ciphers.py` 需要未经 `filter-wifi-ciphers`
处理的 LuCI `wireless.js` 和 `ui.js`（从 B13 根文件系统取出，再用该脚本的 `--remove` 还原），带上参数后通过。

## 8. 阶段 D：组件化通用安装包和签名

计划和决定（2026-12-01）：私钥由维护者保管，公钥进仓库；未签名的包默认拒绝；本阶段只把 UMS9632 平台目录改名，
UMS9620 的专有文件以后再移到 `platforms/ums9620`。

| 步骤 | 内容 | 验证 |
|---|---|---|
| D1 | `platforms/u30pro` 改名 `platforms/ums9632`（产品名和平台 ABI 名 `u30pro` 不变）；编译器把平台目录和仓库根都映射到 `/source`，原生程序嵌入的路径不变 | B14（`504e6cb5`）：三款根文件系统与 B13 只差版本标识，重编的原生程序逐字节相同；构建记录里的源文件路径随目录改名 |
| D2 | 一个 `desktop/`：Pro 的分支并入根目录，按平台显式启用（`/etc/mu300/platform`、init 标记、清单的 `platform`）；`package.py` 的 `assemble(..., platform='u30pro')` 加入 UMS9632 原生启动适配器（平台目录只剩 `desktop/native_u30pro.py`）；`target-root.py` 移到共享的 `tools/` | B15（`5b10b5f1`）：根文件系统只差标识；MU300 包的 `desktop/` 有 4 个文件带上平台分支，两款 Pro 改用根目录的更新入口并多了 `update_control.py`；修复工具不变。MU300 的安装路径有改动，需 D5 实机验证 |
| D3a | `tools/rootfs-archive.py`：两个系列的根文件系统写成同一种规范 tar（成员名不带 `./`、不写根目录项，修改时间统一为源码提交时间，GNU 格式，按路径排序，硬链接在后）；内容、权限、属主、链接不变，带扩展属性的成员拒绝而不是丢弃 | B16（`41814c06`）：三款根文件系统的内容、权限、属主与 B15 相同，只差标识；MU300 少了根目录项 `.`；所有成员时间相同、无 `./`、无 PAX 记录。第一次 B16 因 MU300 打包脚本按 `./` 名字检查必需文件而停止，已修正 |
| D3 | 通用包 format 2（`installer/backend/fusion_components.py`）：每个文件和每段根文件系统按 SHA-256 只存一份；根文件系统压缩包是一个 gzip 流，由各段独立压缩的 deflate 数据（共享、平台、机型、tar 结束）加 gzip 头和各机型的尾部拼成，安装时原样连接，不重新压缩；`fusion-install.py` 和后端 `universal.py` 按设备型号拼出安装目录；打包后从通用包还原每一款并用发布校验器再验一遍 | B16：通用包 151.5 MB → 81.7 MB；共享段 26.1 MB、UMS9632 平台段 9.8 MB 各存一份；U30 Pro 与 F50 Pro 的 103 个安装器文件中 94 个是同一组件 |
| D4 | 签名：`installer/backend/fusion_signature.py` 用纯 Python 校验 SSH 签名和 Ed25519（RFC 8032）；`fusion-signers` 列出维护者的发布公钥（`mu300-fusion`，`SHA256:79gukGbuioOEqn35Bnpe27ucoHB8PGwoVdDZn3UvvHY`）；`fusion-bundle.py --sign` 经 ssh-agent 签名，`tools/fusion-sign.py` 在私钥所在的 Windows 上签名；安装入口未签名默认拒绝（`--allow-unsigned`），签名不符一律拒绝 | 离线：RFC 8032 测试向量、真实 `ssh-keygen` 签名、篡改、换用途、过期、未列出的密钥、包内列表缺这把公钥，在 WSL 和 Windows 都通过；B17（`1affdb12`）经维护者同意用发布密钥签名，Windows 的 `ssh-keygen -Y verify`、便携入口和后端的 `package` 命令都校验通过，显示签名者 `mu300-fusion`（`ssh-keygen` 当时用的是临时列表；仓库列表的格式到 `97a7d641` 才改对，见第 9 节） |
| D5 | U30 Air 实机，签名的 B17 | 重装（`--reinstall-part`）成功，D2 合并后的 MU300 安装路径通过；设备上 2342 个系统文件与安装包逐个相同，修改时间都是提交时间；整套检查与 B7 一致，唯一差异是满电时不接管充电（预期）。卸载后全新安装：先修好后端两个以前就有的缺陷（`bc72dc6d` 卸载 format 3 的包，`9634bd68` 在线缩容前验证 root），再用后端卸载（Android 数据分区扩回、数据保留），然后在线缩容全新安装，都通过；新装后 2342 个系统文件相同，整套检查与重装一致。详见[交接记录](FUSION-HANDOFF.zh-CN.md)的 B17 一节 |

实现中改动计划的三处：
- 多段 gzip 改为单个 gzip 流：Python `tarfile` 的流式模式读多段 gzip 时只读第一段，而且不报错。安装器的根文件系统审核和 OTA 生成器都这样读，会悄悄漏文件。
- 允许签名者列表放在 `installer/backend/fusion-signers`，不放仓库根的 `keys/`：原生安装器打包的是 `installer/backend`，列表要跟着它走。
- 计划中“同时写出每个机型的还原后内层 ZIP”没有做：构建本来就产出各机型的内层 ZIP（根文件系统是单段压缩，内容相同），从通用包可以用 `Fusion-Install.py --extract-only` 得到拼好的目录。

影响范围：电脑端原生安装器和 OpenWrt-Tools.apk 内置的后端要重新构建，才能读 format 2 和签名；便携版只用 `Fusion-Install.py`，不受影响。签名只用于通用安装包，设备上的 `apk`、Android 安装应用本身、Diff Studio 和 OTA 不受影响（OTA 的签名在阶段 F）。

阶段 D 的结束条件（2026-12-01）：
- 通用包里每个组件只存一份：满足，B16/B17 自检逐个还原三款并通过发布校验。
- 未签名的包默认被拒绝：满足，便携入口和后端都有测试。
- U30 Air 从签名包安装成功：重装、卸载、全新安装都满足（D5）。
- `platforms/ums9632` 只剩按平台保留的文件：满足，由 `test_platform_tree` 登记。

遗留：
- 电脑端原生安装器和 OpenWrt-Tools.apk：阶段 E 决定 R1 只发便携版，由阶段 G 取代。
- V50、U30 Pro、F50 Pro 只有离线验证。

## 9. 阶段 E：第一个完整发行版 R1（fusion-1.0.0）

计划和决定（2026-12-01）：先合并 `ci/tests-green` 再把 main 快进到合并提交；R1 只发便携版，给它加上保留数据的安装和卸载；版本名 `fusion-1.0.0`。

| 步骤 | 内容 | 验证 |
|---|---|---|
| E0 | `ci/tests-green`（C 阶段末切出，5 个提交）合并进 `refactor/b-extensions`（`ce124e8e`），两个平台测试随 D1 改到 `platforms/ums9632`；main 从 R0.5 `f1a53c19` 快进到 `ce124e8e` | WSL：根目录 1590 项只剩 3 项已知的环境失败（另 7 项现在按缺少的工具跳过），UMS9632 228 项全过，安装器失败集合与合并前相同。GitHub：Ubuntu、Windows 通过；macOS 两次没分到运行器被取消。经维护者同意，先快进 main，macOS 之后重跑 |
| E1 | `release-version` 改为 `fusion-1.0.0`，README 如实写验收范围 | 读版本号的测试在 WSL 通过 |
| E2 | 便携入口菜单：1 保留数据安装（`--install`）、2 卸载（`--uninstall`）、3 命令行安装器；`--resume` 续接。`tools/fusion_driver.py` 按协议 1 驱动包内后端，`format_android` 提议和 `wipe` 计划一律停止；`paramiko`、`cryptography`、`lz4` 先检查。`fusion-bundle.py` 把后端源码（`backend_files()`）放进包 | `tests/test_fusion_driver.py` 18 项（含从包内文件启动真实后端）；WSL 1608 项只差已知环境失败 |
| E3 | 构建 B18（`92d1c304`），发现签名者列表格式问题，修复（`97a7d641`）后构建 B19 并签名；扩展包按 R1 镜像重建 | B19 与 B18、B17 逐文件比对只有预期差异；三种校验器都认可签名；两个扩展包通过三款根文件系统的依赖检查 |
| E4 | U30 Air 只用 R1 便携入口：卸载、保留数据全新安装、整套检查、命令行重装、Android 与 OpenWrt 互切、发行身份 | 全部通过，详见[交接记录](FUSION-HANDOFF.zh-CN.md) R1 一节 |

R1 的完整包（签名通用包、三款内层 ZIP、`release.json`）和扩展包是阶段 F 组件级 OTA 的起点，保留在 `release/` 和构建机上，不能删除。

## 10. 阶段 F：全量更新和扩展包（R2，fusion-1.1.0）

决定（2026-12-02）：差分 OTA 无人维护，而且读不了 R1 的包，所以整体删除；更新一律用签名的完整发行包，设备网页只在打开或点击时检查，手动确认后升级，便携入口保留从电脑升级；发行放在本仓库（公开）的 GitHub Releases。补充决定：PassWall2、OpenClash 作为签名扩展包单独发布，有自己的版本，系统整包更新时自动保留。

| 步骤 | 内容 | 提交 |
|---|---|---|
| F0 | 启动编解码器原样搬出 OTA 插件目录；三款包的 `boot-runtime.py` 与 R1 逐字节相同 | `24c24779` |
| F1 | 删除差分 OTA、Diff Studio、Android 应用及其测试和文档；看板只读 `image-version` | `cc69bd38` |
| F2、F2b | 设备端更新器 `fusion-update`（MU300 通用 boot 复用 Android 运行库段，UMS9632 原生 boot）；编解码器按调用方精简，精简前后对固定夹具的输出逐字节相同 | `34d52c46`、`9c12a598`、`f96de4b6`、`b9f55775` |
| F3 | 签名的版本索引和 `tools/fusion-release.py` | `bd2a896b` |
| F4 | 设备网页“系统 → 系统更新”（LuCI + ucode rpcd） | `3e2510ac` |
| F5 | 便携入口 `--update`、`--rollback`（经 SSH） | `79c6648a`、`5106102a` |
| E1–E6 | Pro 根目录去掉旧 OTA 插件；签名扩展包、保留副本和原地更新；签名扩展索引和发布命令；`fusion-update` 的扩展命令和整包更新时的保留；网页“系统 → 扩展包”；文档 | `7d02671f`、`9cc18b42`、`43c05c45`、`3e9163f7`、`189eeb60`、`73477206` |
| F6 | `release-version` 改为 `fusion-1.1.0` 和发布说明；构建 B21–B24 | `ca3276d1`、`24930809` |
| F7 | U30 Air 上机，发现并修复 5 个问题（SFTP、首次启动重置设置、网页状态停留、umask 077 下网页升级卡住、PassWall2 页面误报），最终 B24 签名发布；PassWall2 build 3 加入 sing-box | `f75d08ff`、`9636d665`、`f3974a70`、`831fd366`、`2751b2ed`、`16c7772b` |

验证：每个提交都跑了对应的测试；B24 在 WSL 的回归与基线相同（根目录只有 3 项已知环境失败，UMS9632 228 项全过，Pro 发布检查只有 2 项已知失败，安装器少了删除的 1 项）。实机结果、发现的问题和未测项见[交接记录](FUSION-HANDOFF.zh-CN.md) R2 一节。

发布：标签 `fusion-1.1.0` 指向 `2751b2ed`（带说明），GitHub Release `fusion-1.1.0` 为最新版；`extensions` Release 放扩展索引和两个扩展包。语言上的取舍（字节处理用镜像自带的 python3，网页后端和扩展事务用 ucode）见 [设备端全量更新](FUSION-UPDATE.zh-CN.md)。

遗留：V50、U30 Pro、F50 Pro 只有离线验证；main 的快进待维护者同意；阶段 G（Rust 安装器）。
