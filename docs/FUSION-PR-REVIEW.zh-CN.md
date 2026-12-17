# Fusion 未合入 PR 复审（15 个）

复审日期：2026-11-29。范围：`docs/FUSION-PR-STATUS.md`（2026-11-28 记录）中保留原始提交、但内容没有应用到主线的 15 个 PR，
外加 dikeckaan/mu300-linux#398（已关闭，不在状态表内）。原始 HEAD 以 `refs/fusion-pr/<owner>/<repo>/<n>` 为准，
讨论取自 `gh pr view --comments`（只读）。本文只写事实与判断，没有改动任何其他文件，没有发起任何 GitHub 写操作。

判断依据：`AGENTS.md`（以原厂行为为准；不掩盖症状；保持 AT owner；NR0 是自动 URC 唯一入口；已有事件时不另行轮询；
不生成内核能力包；已确认缺陷、假设、未测硬件分开写）。硬件范围：项目只有 U30 Air 和 M3（均为 UMS9620），
没有 F50、V50、U30 Pro、F50 Pro 实机。

约定：每节的“已确认”指能由 PR 文本、仓库代码或他人公开的实测日志直接核对的内容；“假设”指我读代码推出但没有实机或运行证据的内容。
本次没有运行任何构建或测试，所有“已确认”都是读代码、`git apply --check`（不写工作区）和阅读讨论得出的。

## 一、汇总表

| PR | 现状（主线是否已有等价实现） | 建议 | 需要的验证 |
|---|---|---|---|
| dikeckaan#341 USB3 线对跟随插头方向（TCA 翻转＋PTN38003A） | 否。主线另有独立实现：`upstream/port/drivers/usb/phy/ums9620-tca.h`、`sprd_ssphy_sync_orientation()`，在 DWC3 角色边界、链路停止时同步方向；不写 redriver | 不采纳 | 若将来要做 redriver：先在 U30 Air/M3 证明 PTN38003A 在 i2c6/0x30 有应答（目前 `-EIO`），再做双方向冷启动与持续传输 |
| dikeckaan#355 没有 redriver 时不翻 TCA | 否（主线不写 redriver，不存在该问题） | 不采纳（保留其实测作证据） | 同 #341；它自己的守卫版本也只是编译通过，未在板上验证过修复 |
| dikeckaan#398 缓存的服务小区 LBS 面板（已关闭） | 部分：上游 dikeckaan 树已用 #431 方式实现（`upstream/dikeckaan/.../mu300/common.js` 的 `cellIdentity()`＋`home.js`）；维护主线只显示十六进制 TAC | 不采纳（该 PR 本身）；如需功能按 #431 方式改写 | 带 SA/NSA 注册的 U30 Air/M3：十进制 TAC/CID 与注册行一致，含 9 位十六进制 NCI |
| dikeckaan#451 安装器 OpenClash 选项（默认“是”） | 部分：`upstream/dikeckaan/tools/` 有 OpenClash extra 构建器和 hook（`bin/mu300-openclash` 已有路径修正）；安装器询问部分不存在；维护主线无 `mu300-extra` 机制，改用 `mu300-user-packages` | 改写后合入（可选、默认关、低优先级） | U30 Air/M3：干净安装、有/无上联、重启重试、卸载、OpenWrt 升级后保留；DHCP/DNS/防火墙配置前后哈希 |
| dikeckaan#454 DDR 调频＋关闭未用电源域 | 部分：DDR 调频与上游树已有 `sprd_dvfs`（`sprd_ddr_dvfs`）重复；未用电源域驱动和时钟控制器精简在任何树中都没有 | 等实机验证（拆分：DDR 部分不采纳，电源域部分待测，`smsg_recv` 两行可单独改写合入） | U30 Air/M3：挂起/唤醒、屏幕/摄像相关节点、整机功耗对照、冷启动 20 次；其他机型不可验 |
| kanoqwq#1 V50 board 2 启动前 SIM1 路由（草稿） | 大部分概念已在主线：`mu300-v50-sim preinit`（1ba12fd4，`docs/V50-SIM-SOURCES-20261106.zh-CN.md`）在 `modem_control` 之前恢复保存的选卡 | 不采纳（被 preinit 取代；V50 复测现行版本，症状仍在再议） | 仅 V50 board 2 双内置卡实机，项目无此硬件 |
| kanoqwq#2 modem-log-drain 同时读 spool-7-5 | 完全：`rootfs/overlay/opt/mu300/bin/modem-log-drain` 与 PR 内容逐字节一致（869f3526，保留署名） | 合入（已完成，无需再动） | 已有 F50 上的原始实测；U30 Air/M3 补测 `/proc/devices` 是否有 `spool-7-5`；Pro 树未带此改动，机型存在性未证 |
| kanoqwq#3 内置 nft socket/TPROXY 能力包 | 否（主线没有 `openwrt/nft-builtins`）；与现行架构约定冲突 | 不采纳 | 无（政策问题，不是测试问题） |
| kanoqwq#4 识别 M3 MU5352 | 部分：安装/启动链别名已由主线 494958b5、37bba73a 补全；M3 NFC 拦截 2026-12-17 已改写合入（e05dcece8：`mu300-nfc` 见 M3 标记退出码 3，网页显示不支持）；运行时 `mu300-device --model`、OpenWrt 型号标签不在主线 | NFC 部分已合入；型号标签不采纳 | M3 实机（可用）：型号标签、NFC 命令是否在 M3 上碰 GPIO190/I2C 0x57、U30 Air 回归 |
| kanoqwq#5 来电通知（ringing/answered/ended/missed） | 部分：主线已有 NR0 驱动的 `unisoc-modem/call-notify`（`docs/INCOMING-CALL-ALERTS.zh-CN.md`），只覆盖来电提醒 | 不采纳（CLCC 常驻轮询违反 NR0 规则）；接听/结束/未接事件另行基于 NR0 改写 | U30 Air/M3 真实来电全流程（响铃→接听→挂断、未接、两张卡）；Webhook 投递 |
| kanoqwq#7 恢复“锁定 Linux” | 维护主线没有；上游 dikeckaan 树有并在 U30 Air 7.2.9 实测（`upstream/dikeckaan/boot/init`、README 的 Locked Linux） | 改写后合入（必须 U30 Air/M3 实机后才可合入） | U30 Air/M3：锁定→misc 位、新内核试启动、成功后重新锁定、断电 N 次、根文件系统不可用时的 USB 救援与手动回 Android |
| kanoqwq#8 WCN 转储/复位与掉电串行化 | 完全：a9f0f951 已署名采纳并扩展；`wcn_boot.c`、`wcn_procfs.c` 含 `wcn_mu300_reserve_reset_dump()`、`reset_dump_safe`、`fail_count` 清零 | 合入（已完成，无需再动） | 已有离线测试；U30 Air/M3 的 WCN 触发复位与关机竞争只能实机复现，仍记为未硬件验证 |
| u30pro#1 UMS9632 内置 nft 能力包 | 否；与 #3 同一政策冲突 | 不采纳 | 无 |
| u30pro#5 U30 Pro 启动开关看板 | 部分：Pro 主线 9a58a0b8 已有 `boot-controls.js`、`boot.js`、首页永久/临时启动按钮；缺“下次启动”的 misc 只读核验行 | 不采纳（其余已被取代；只读核验行若要需 Pro 实机） | U30 Pro 实机，项目无此硬件 |
| u30pro#7 SIM 管理的 PIN/PUK 解锁面板 | 否（三棵树都没有） | 改写后合入（专用 PIN/PUK 接口＋日志脱敏＋不轮询） | U30 Air/M3：PIN 锁卡解锁、PUK 流程（用测试卡）、历史/日志不含 PIN；Pro 路径无法验证 |

“未在状态表内的新开放 PR”：无，见第四节。

## 二、dikeckaan #341 与 #355（同一个 USB PHY，直接比较）

### 2.1 两者改了什么

- #341（草稿，作者 dikeckaan，834 行增/41 行删，4 个文件，两个提交 e80f04691c、af6acce26a）：
  `upstream/port/drivers/usb/phy/phy-sprd-ums9620-ssphy.c` +401/-41，另有 `docs/FINDINGS.md` +74、`tests/test_usb_orientation.py` +358、`tests/README.md`。
  目的：照 ZTE 内核的做法，在每次 attach 重写 TCA 的 TCPC/SYSMODE_CFG（从 AON `BOOT_MODE` bit10 的 USB_SW 取方向，或 `orientation=cc` 时取 PMIC CC），
  并让 NXP PTN38003A redriver（i2c6，0x30）经 deep power saving 再进 `0x81` 重新自动检测。触发点：PHY init、`otg_set_vbus`（100 ms 后）、
  VBUS 出现后 300 ms、主机模式下每秒读 PMIC Type-C STATUS。新增模块参数 `orientation=auto|cc|off`。
- #355（草稿，作者 MichaelJiangg，778 行增/41 行删，3 个文件，提交 07cb1d149d，叠在 #341 之上）：
  与 #341 相比只改 ssphy.c 里约 20 行：`sprd_ssphy_lanes()` 增加 `flip` 参数，先 arm redriver，成功（返回 0）才翻 TCA；
  失败（`-EIO`/无节点）时保持 PHY init 那一次写入并只告警一次（`no_redriver_warned`）。PHY init 仍无条件写。

### 2.2 板上实测（均来自 PR 讨论，不是我复现的）

- MichaelJiangg，U30 Air，设备模式接 Mac，内核由 `usb-typec-orientation-54` 构建：A 面 `super-speed-plus` 10 Gb/s；
  B 面（翻面）“完全不枚举”；回到 A 面恢复。#341 之前 B 面回落到 `high-speed`。该机 `i2cget -y 6 0x30 0x04` 在 4 条总线上都返回 `-EIO`，
  同总线的充电器 0x6b 会应答（“Resource busy”）。
- Snrat，U30 Air，设备模式接笔记本，同一根 C-C 线，A/B 为 U30 Air 端的两个物理方向，#355 未应用：
  `off`：A 10000M，B 480M；`cc`：A 设备消失、B 480M；`auto`：A、B 都曾短暂枚举为 SuperSpeed Plus 然后在笔记本侧消失。
  三种模式 `redriver: -5`。他随后在原内核上也复现了断开重连，并发现 ADB/FunctionFS 的恢复脚本问题（他另提 #374），所以断开不能全部归因于 #341。
- MichaelJiangg 随后在 #355 守卫版本上：A 面 10 Gb/s、B 面 480 Mb/s 可用；但他明说没有重跑“不带守卫的 #341”，
  “B 面完全不枚举”来自 2026-10-22 的旧记录。

### 2.3 与当前主线的对应关系（已确认）

维护主线（根树）的 `phy-sprd-ums9620-ssphy.c`（1043 行）已走另一条路线，演进记录在 `docs/USB3-ROLE-SYNC-PLAN-20261112.zh-CN.md`：

- 方向来源：AON `BOOT_MODE` bit10（`sprd_ssphy_tca_flip()`），与 #341 的 `auto` 同源；`tca_flip_override` 仅为诊断参数。
  该文档记录 AON 回读随方向变化（normal=0x41d，reverse=0x1d）。
- 写入时机：只在 DWC3 已停掉旧链路、新链路尚未启动时（`ums9620_ssphy_orientation_changed()` 与 `sprd_ssphy_sync_orientation()`），
  用 TCA system 模式：GCFG 选 system 模式，SYSMODE 先置 TCPC_DISABLE，等 GEN_STATUS 出现禁用，再改 FLIP，再清 disable，均有 100 ms 上限，失败阻止新链路启动。
  同时补写原厂的 GCFG bit4（host 清零/device 置位）与 host 交接时的 VBUS 有效输入。
- redriver：文档明确“不向无法响应 I2C 读取的 redriver 写入，也不推断其一定实装”。设备树里 6-0030 `sprd,ptn38003a redriver` 无驱动绑定，
  只读 0x00、0x04 均 I/O 失败（与两位贡献者的结果一致）。
- 实测结论（该文档的头部与 #100 等章节）：F50 原两级 hub 扩展坞双面 5000 Mbps、直连电脑 NCM 通过；U30 Air（#100 提交 de0bbf36）双面枚举 5000，
  但带外供扩展坞重启仍有间歇降到 480，根因未定位，文档明确不能宣布已解决。
- 因此主线已经有“按实际方向在角色边界切 TCA”的实现，并在两块板上拿到双面 5000，而 #341 想修的“B 面没有 SuperSpeed”在主线当前内核上没有复现记录。

这里还有一个与 #341 直接相关的主线教训：主线第一版（#81）在活动状态下写 TCPC/SYSMODE 并等 controller-synced ACK，实机得到 `-110`、
新链路起不来，之后才改成 system 模式＋禁用握手。#341 的 `sprd_ssphy_tca_set()` 恰好是“直接写 TCPC＋SYSMODE_CFG，等 INTR_STS ACK，超时 500 ms 仅打印 `tca interrupt not ready`”，
而且在链路已运行时由 `otg_set_vbus`、VBUS 回调和轮询触发。

### 2.4 #341 与 #355 的直接比较

| 项目 | #341 | #355 |
|---|---|---|
| 无 redriver（U30 Air 实况）时 | 仍翻 TCA；MichaelJiangg 实测 B 面完全不枚举 | 不翻 TCA；B 面回落 480 Mb/s（他的实测），行为与 #341 之前一致 |
| redriver 错误提示 | 每次 attach 都打 `redriver: -5` | 每次 probe 只告警一次 |
| 是否修复了 SuperSpeed 方向问题 | 没有证据（Snrat：`cc`/`auto` 都无稳定 SuperSpeed） | 没有；等价于“不碰 B 面”。作者自己写明未声称修复 |
| 代码增量 | 401 行 | 在 #341 上约 20 行 |
| 是否仍依赖 redriver 真实存在 | 是 | 是（没有就不翻） |
| 与主线冲突 | 与主线 ssphy.c 已分叉，`git apply --check` 对 ssphy.c 失败 | 同 |

结论：#355 只是 #341 的安全垫。#341 的前提（redriver 存在并会跟随）在 U30 Air 上不成立，F50 上没有任何证据；主线已选择不写 redriver，所以两者都不需要。

### 2.5 代码审查

已确认（读代码）：

1. #341 在 host 模式下用 `delayed_work` 每秒读一次 PMIC Type-C STATUS（`next = 1000`），并在 `otg_set_vbus`、VBUS 回调里再踢一次。
   这是独立轮询；`AGENTS.md` 要求优先用已有事件，主线文档也写“无需新增 CC 轮询”。
2. TCA 写入路径 `sprd_ssphy_tca_set()` 没有 system 模式/禁用握手，在运行中的链路上改 TCPC/SYSMODE，且失败只记日志、继续执行。
   主线 #81/#82 的实机失败已经证明这一类写法在 U30 Air 上会 `-110`。
3. `orientation=cc` 假设 CC1=normal。Snrat 的日志显示同一次插入 A 面时 USB_SW=0（normal）而 CC 为 CC2（按该映射是 flipped），两个来源互相矛盾；
   `cc` 模式在 A 面让设备消失。PR 的“Uncertain”清单自己也列了这一点。
4. work 使用 `system_wq`，与 DWC3 角色切换 worker 没有序列关系；主线文档强调必须在 DWC3 停旧链路之后、启新链路之前完成方向准备。
5. redriver 写入使用 `of_find_i2c_device_by_node()` 取一个无驱动绑定的 client 直接 `i2c_smbus_*`，对没有应答的芯片会在每次 attach 重复尝试（#341）。
6. #355 的 `-EPROBE_DEFER` 分支（最多 30 次、每秒一次）在 redriver client 尚未找到时仍会先翻 TCA（`flip=true`），这与它的守卫意图相反；30 次后才进入“不翻”。
7. #355 的“不翻”分支把 `phy->applied` 记成目标方向，之后同一方向不会再重试；而 TCA 实际仍停在 PHY init 时的方向，状态记录与硬件不一致。

假设（无实机证据）：

- PTN38003A 的数据手册章节与 ZTE 内核每次 attach 都做 deep power saving 的描述（#341 正文引用）可能适用于 F50，但没有 F50 板上读寄存器的结果。
- “B 面完全不枚举是 #341 的 TCA 翻转造成”只有一次 10-22 的记录，且 Snrat 指出原内核上同样存在断开重连，不能单独归因。

### 2.6 需要的硬件验证与建议

不采纳 #341、#355。若以后要重启 redriver 路线，前置条件是：在 U30 Air 和 M3 上（可用）证明 0x30 能读写、`0x04` 的自检位变化，
再用同一根 C-C 线做双方向×冷启动×设备/主机模式×持续 10 分钟传输，并保持与主线 system 模式握手兼容。
两者留作证据：特别是 `-EIO` 在 4 条总线上一致、同总线 0x6b 正常这条观察。

## 三、其余 PR

### 3.1 dikeckaan #398 缓存的服务小区 LBS 面板（已关闭）

- 变更：4 个文件，+61/-2：新增 `mu300dash.lbs_get` RPC（读 `sig.json` 缓存，十六进制 TAC/CID 转十进制，限制 8 位、缓存年龄 ≤30 s），
  ACL 追加，`common.js` 声明，`home.js` 增加每 10 秒一次的独立轮询显示 TAC/Cell ID。作者 gonav8，2026-10-27 开，2026-10-28 被 dikeckaan 关闭。
- 关闭原因（评论）：已合并为 #431，“用 `common.js` 里由快照计算十进制 TAC/CID，不新增 RPC、ACL、第二个 10 秒轮询，并接受 5G SA 的 36 位 NCI（9 位十六进制）”，
  gonav8 署名为共同作者。
- 主线对应：`upstream/dikeckaan/.../mu300/common.js:445` `cellIdentity()`（正则 `{1,6}`/`{1,9}`）、`home.js:788` 已在上游树内；
  本仓库维护根树的 `view/mu300/home.js:573` 只有 `TAC <hex>`，没有十进制 TAC/CID。根树的 `mu300dash` 已是另一套兼容层（无 `SIGF`、`age_of`、`run_m`），
  补丁 `git apply --check` 对根树和上游树都失败。
- 审查：已确认——PR 的 8 位限制会拒绝 SA 的 9 位 NCI（上游评论已指出）；它新增的第二个 10 秒轮询与 AGENTS 的“不另行轮询”相悖。
  `lbs` 只是显示网络标识，没有定位，隐私上无新增风险。
- 实机：U30 Air/M3 在 LTE、NSA、SA 下各看一次，十进制值与 `AT+C5GREG?`/`AT+CEREG?` 一致。
- 建议：不采纳该 PR；若要功能，按 #431 的方式在根树 `common.js` 里由现有 `status` 快照计算（`c.reg`/`c.reg5g` 已含 tac/cid 十六进制字符串）。

### 3.2 dikeckaan #451 安装器 OpenClash 选项

- 变更：22 个文件，+717/-31（`install.sh`、`install.ps1`、GUI、`tools/make-openclash-extra.{py,sh}`、`tools/openclash-extra/{bin,hooks}`、测试、wiki）。
  安装器新增“安装 OpenClash？”（选了 OpenWrt 时默认是），固定下载 `luci-app-openclash 0.48.002` 并校验 sha256，做成 `openclash` extra
  放在 Linux 分区；OpenWrt 每次开机由 extra 的 link hook 在有上联时 `apk add --allow-untrusted` 安装，依赖从 feed 拉取（`dnsmasq-full` 替换镜像里的 `dnsmasq`）。
- 主线对应：
  - `upstream/dikeckaan/tools/make-openclash-extra.{py,sh}`、`hooks/link`、`hooks/unlink` 与 PR 头逐字节一致；`bin/mu300-openclash` 已改成默认目录
    `${MU300_DISK:-/mnt/mu300-disk}/extra/openclash`（对应 Snrat 报告的符号链接路径错误）。
  - 安装器询问部分（`MU300_ANS_OPENCLASH`、`MU300_OPENCLASH_APK`、GUI）在上游树里不存在；根树没有 `install.sh` 里的旧安装器逻辑，
    安装由 `installer/` 子模块（openwrt-tools）负责，且根树没有 `mu300-extra`。
  - 根树有 `mu300-user-packages`，用于保留用户装的包（`tests/test_user_packages.py` 把 `luci-app-openclash` 当作被保留包），部分解决了 PR 所说“升级后包消失”的问题。
  - `upstream/dikeckaan/android/magisk/computer/files.txt`（62 行）没有 openclash 构建器条目，Snrat 报告的打包遗漏在快照里仍然存在。
- 审查，已确认：
  1. 默认“是”会在用户没有主动选择时替换 `dnsmasq` 为 `dnsmasq-full`，影响 DNS/DHCP；
  2. hook 在没有默认路由时静默 `exit 0`，`apk add` 失败后也 `exit 0`，只向被丢弃的输出写一行；用户看不到“待安装/失败”，与“不掩盖症状”相悖；
  3. `--allow-untrusted` 安装；校验只覆盖安装器下载，不覆盖设备端依赖；
  4. 依赖里的 `kmod-tun`：设备内核已内置 TUN，但 APK 库没有对应记录，需要装 feed 里为别的内核编的 kmod。
     这正是 `AGENTS.md`/`docs/NATIVE-KERNEL-APK.zh-CN.md` 禁止用“能力包”或强行装异内核 `.ko` 解决的区域，所以不能照 Snrat 的元数据能力包办法直接收入；
  5. Snrat 另在设备上复现了“扩展与菜单都不存在”，原因未追到具体步骤（讨论里明说未归因）。
- 假设：OpenClash 0.48.002 在 25.12.x + 当前内核上的端到端代理能力没有被任何人验证（Snrat 只验证了安装与打开 LuCI 页）。
- 实机：U30 Air/M3；离线与在线首次启动、反复开机幂等、卸载、OpenWrt 升级后保留与依赖冲突；配置哈希前后对比。
- 建议：改写后合入。要求默认关闭；失败状态可见并可重试；依赖离线打包或明确声明；不在 hook 里静默忽略失败；放进共享安装器而非根树旧脚本；低优先级。

### 3.3 dikeckaan #454 DDR 调频＋关闭未用电源域

- 变更：17 个文件，+1087/-799：新模块 `upstream/modules/sprd_ddr_dfs/`（`sprd_ddr_dfs.c` 388 行、`ddr_dfs.h`）、内置驱动
  `upstream/port/drivers/pmdomain/sprd/ums9620-unused-pd.c`（235 行）、`ums9620-clk.c` 删除 MM 与 DPU/VSP 时钟控制器（-790 行）、`smsg.c` +2、
  `build-modules.sh`、`module-order.txt`、`parity-*`、配置与两份测试、FINDINGS。作者 liuwang97，移植自其 mu300-wrt。
- 作者实测（U30 Air，7.3.0）：DDR 空闲 533/1536 MHz、负载升到 1866；电源域 `mm_domain`、`power-domain@0` 报 powered off；Wi-Fi AP、移动数据、USB、LuCI 正常。
  功耗：空闲带 AP 时约省 8-9 mA（30-40 mW），关闭 Wi-Fi 后无可测差；电源域本身“没有单独数据”。
- 主线对应：
  - DDR 部分：上游树已有 `upstream/dikeckaan/upstream/modules/sprd_dvfs/`（`sprd_ddr_dvfs_core.c` 同样走 SIPC pm_sys，匹配 `sprd,ddr-dvfs`、
    “scene-frequency”，`scaling` 默认开）；根树 `rootfs/overlay/opt/mu300/bin/extra-modules` 会 modprobe `sprd_ddr_dvfs`。
    Snrat 在评论里已指出两个驱动匹配同一 DT 设备会互相抢，需保留一份。
  - 电源域与时钟控制器精简：任何树里都没有 `ums9620-unused-pd`；`ums9620-clk.c` 在根树与上游树逐字节相同，仍注册 mm_eb、dpu_vsp_eb 等。
  - `smsg_recv()`：根树 `upstream/modules/sprd_modem/sipc/smsg.c` 的定时等待分支确实返回 `wait_event_interruptible_timeout()` 的剩余 jiffies，
    `smsg_ch_open()` 把非 0 当错误；但根树所有调用方都用 `-1`（无超时），所以是潜在缺陷，当前没有触发者。
- 审查：
  - 已确认：根树无 `sprd_dvfs` 源码目录，根树 `upstream/module-order.txt` 与 `build-modules.sh` 也没有 DDR 相关条目，
    所以“主线是否真的有 DDR 调频”要看实际 bundle 里的 `sprd_ddr_dvfs.ko` 从哪来（本次没有构建，未核实）。
  - 已确认：`unused-pd` 只在子域全部为 off 且 PMU 状态为 on 时动手；失败会把域拉回开启；不注册 genpd provider；写入限定在 PMU/AON APB。写法保守。
  - 已确认：作者自己记录三个 VPU 子域节点在 deferred probe 超时后 `probe failed -110`（无害日志，但要确认不是别的驱动的依赖）。
  - 已确认：功耗结论很弱（8-9 mA，只有开 AP 时可见；电源域无数字）。
  - 假设：“F50 和 U30 Air 没有显示/摄像/编解码”只对 U30 Air/M3 有实机依据；V50/F50 板型是否有显示等外设没有核对，不能直接推广。
  - 假设：挂起/唤醒、`pd_ignore_unused clk_ignore_unused` 取消后的行为，PR 没有测。
- 实机：U30 Air/M3：冷启动多次、挂起/唤醒循环、Wi-Fi/蜂窝/USB 持续运行、同一电池条件下与现行内核对照整机功耗。
- 建议：等实机验证。DDR 部分不采纳（与现有 `sprd_ddr_dvfs` 重复，要改进就改那一份）；电源域部分在 U30 Air/M3 验证后可作为单独补丁；
  `smsg_recv` 两行可单独改写合入（零风险、当前无调用者）。

### 3.4 kanoqwq #1 V50 board 2 启动前 SIM1 路由（草稿）

- 变更：5 个文件，+604/-0：`docs/V50-PREBOOT-SIM1.zh-CN.md`、`android-vendor-start` 调用点、`mu300-v50-sim-preboot`（145 行）、
  `mu300-v50-selector-write.py`（89 行）、`tests/test_v50_sim_preboot.py`。UCI `unisoc_modem.main.v50_preboot_sim1=1` 才启用；
  限定 board 2、保存卡与数据卡为 `0:0`/`1:1`；单次写 `psim_select=0`、三次回读、5 秒超时、失败后“inflight”标记使之后各次启动暂停；清理 SIM0 过期缓存。
  作者在一台 V50 的 R3/R3P 版本上实测两卡 READY、注册、数据通。
- 主线对应：`rootfs/overlay/opt/mu300/bin/android-vendor-start:79-83` 在 `exec chroot ... modem_control` 前调用 `mu300-v50-sim preinit`
  （引入于 1ba12fd4，2026-11-06；PR 基线是 2026-10-29，当时没有 preinit）。`preinit` 校验保存的 `v50_route0/1` 或 `v50_card`，只写有变化的选择器，
  已有 CP 启动标记或 `modem_control` 在运行时拒绝。PR 的核心想法（在 modem 启动前恢复内置卡路由）已被它覆盖。
  该 PR 的补丁对根树 `git apply --check` 通过，但会与 preinit 并存产生重复写入。
- 没有被覆盖的差异：失败闩锁、5 秒超时、显式 errno 记录、SIM0 缓存清理。
- 审查：已确认——`android-vendor-start` 头部有 `set -e`，而 `mu300-v50-sim preinit` 在 `hw_ready` 失败、`v50_mux_write_failed`、`modem_busy` 时 `fail` 会退出 1，
  调用没有 `|| true`，所以这些失败会终止 vendor 启动脚本（我读代码得出，没有运行）。这正是该 PR 单独做了超时包装、失败仍继续原厂启动的原因，
  值得单独核对主线 preinit 的失败面（与本 PR 是否合入无关）。
- 假设：该 PR 的症状在装了 preinit 的版本上是否仍会出现——没有 V50 复测数据。
- 实机：V50 board 2、两张内置卡、未插外置卡；项目没有此硬件。
- 建议：不采纳；等 V50 用户在现行版本上复测。若症状仍在，只摘取失败闩锁与超时包装，而不是整体合入。

### 3.5 kanoqwq #2 modem-log-drain 读 spool-7-5

- 变更：1 个文件，+41/-17，`rootfs/overlay/opt/mu300/bin/modem-log-drain`（作者 woyin/Francis Chen）。
  原脚本只排空 `spool-5-5`（`/dev/slog_nr`）；新增 `spool-7-5`（`/dev/slog_phy`），无参数时两个通道各一个循环，带参数则仍只处理一个。
  作者在 F50（CP 固件 MOCORTM_V2_22C_W24.26.4_Debug，镜像 v2026.10.28.1）实测：只排空 5-5 时约 200 s 后 AT 无最终响应，两个通道都排空后越过该窗口。
- 主线对应：根树文件与 PR 头逐字节相同（`git diff` 为空），提交 869f3526 保留作者 Francis Chen 署名。
  `platforms/ums9632/.../modem-log-drain` 仍是旧版（没有 7-5）；Pro 的 UMS9632 另有原生 `logchan.c`（`mon_get_log_chan(..."slog_phy")`），是否需要同样的 shell 排空没有证据。
- 审查：已确认逻辑与 PR 描述一致；有一点保留：`docs/FUSION-PR-STATUS.md` 写“独立运行测试覆盖双通道、第二通道缺失和指定通道”，
  但我在 `tests/` 里没有 grep 到 `slog_phy`/`modem-log-drain` 的测试文件（`git grep spool-7-5` 只命中脚本、`ueventd-perms.sh` 与文档），请确认该测试在不在库内。
- 实机：已有 F50 记录；U30 Air/M3 上看 `grep spool /proc/devices` 是否有 `spool-7-5` 并观察 AT 静默窗口。
- 建议：合入（已完成）。

### 3.6 kanoqwq #3 与 u30pro #1 内置 nft socket/TPROXY 能力包

- 变更：#3 为 5 个文件 +277/-0（`openwrt/nft-builtins/{build.py,pre-install.sh.in,README.md}`、`build-rootfs.sh`、测试）；
  u30pro#1 为 5 个文件 +332/-0（同一生成器，接入 `tools/u30pro-package.py finish`，先核对 UMS9632 Image/配置/来源凭据）。
  生成两个很小的 APK（`kmod-nft-socket`、`kmod-nft-tproxy`），只含能力标记，pre-install 脚本检查 `/proc/config.gz` 并 `nft --check`；映像安装时跳过脚本，由宿主校验内核配置。
  作者 Snrat，移植自 dikeckaan#476。
- 主线对应：根树和 Pro 树都没有 `openwrt/nft-builtins`；只有上游树有。
- 审查（已确认）：`AGENTS.md` “Rootfs and kernel package architecture”写明不要生成能力包、不要为让记录对齐而加原生内核 world 约束，
  先诊断实际仓库/包冲突；`docs/NATIVE-KERNEL-APK.zh-CN.md` 开头记录 2026-11-22 已撤回该元数据迁移。这两个 PR 正是“生成能力包”。
  `docs/FUSION-PR-STATUS.md` 也记为“按平台保留，只在上游树保留”。
- 实机：不适用（政策冲突，而非功能问题）。
- 建议：不采纳（两个都是）。如果 OpenClash 之类需要 `kmod-nft-socket`，应按“针对实际缺失能力处理”，另做诊断。

### 3.7 kanoqwq #4 识别 M3 MU5352

- 变更：18 个文件，+174/-10：`mu300-device` 新增 `--model`（在 U30 Air 板上读 `/etc/mu300/device-model`==m3 时返回 m3）、
  `mu300-hw` 在 m3 时写 `/tmp/sysinfo/model` 为 `ZTE M3 (MU5352)`、`mu300-nfc` 在 m3 时 `die "M3 has no supported NFC tag"`；
  安装、启动链、卸载、桌面入口的 `MU5352 / MU5352`＋`ums9620` 别名；子模块 `installer` 指针。
- 主线对应：
  - 安装/启动链别名：已有。`tools/android-profile.sh`、`tools/android-bootchain.sh`、`android/magisk/mu300-linux-switch/bootchain.sh`、
    `desktop/installer.py`、`install.ps1`、测试 `tests/test_installer.py`、`test_bootchain.py`、`test_fusion_bundle.py` 都有 MU5352 分支，
    来自 494958b5、37bba73a（`docs/M3-INSTALLER-ALIAS-20261127.zh-CN.md`）。这些补丁与 PR 对应文件相互冲突（`git apply --check` 失败），是同一内容的另一份实现。
  - 运行时部分：没有。根树 `mu300-device` 只有板型检测，没有 `--model`；没有 `/etc/mu300/device-model` 的写入者（`git grep device-model` 在非上游树无命中）；
    `mu300-nfc` 没有 M3 判断。`mu300-device`、`mu300-hw`、`mu300-nfc` 三处补丁在根树 `git apply --check` 都能干净应用。
- 审查：
  - 已确认：在根树 M3 被识别为 `u30air`，`mu300-nfc supported` 对 u30air 直接 `exit 0`（`mu300-nfc:269`），所以 `mu300-hw` 会在 M3 上运行 `mu300-nfc sync`。
  - 假设：M3 没有 NFC tag（PR 引用“earlier M3 B18 hardware testing”，本仓库无对应记录）。若属实，当前行为会在 M3 上访问 GPIO 190 与 I2C bus 2/0x57。
  - 缺口：PR 的标记依赖安装器在恢复设置后写入；根树安装器是共享子模块，目前没有写这个标记，需要和子模块一起改，或改为运行时直接判断（需 M3 上证明有可用的区分依据）。
- 实机：M3（项目有）：`mu300-device --model`、`/tmp/sysinfo/model`、NFC 命令是否碰硬件、U30 Air 回归（标签不变）。
- 建议：改写后合入，仅运行时部分；先在 M3 上确认 NFC 事实，再决定标记来源。

### 3.8 kanoqwq #5 来电通知

- 变更：6 个文件，+789/-14：新增 LuCI 页面 `call.js`、`unisoc-modem/call-forward`（429 行 shell）、`init.d/unisoc-call-forward`，`mu300dash` 新增 `call_get/status/set/test/log_clear`，
  菜单、Makefile。`call-forward` 每 2 秒（`cfg_poll=2`）对每个卡槽执行一次 `AT+CLCC`，由状态推导 ringing/answered/ended/missed，经现有转发 Webhook 设置投递。默认关闭。
- 主线对应：已有 `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/call-notify`（465 行）、`call-notify-events.uc`、
  `openwrt/tests/call-notify.py`、`call-forward-fixture.sh`，设计见 `docs/INCOMING-CALL-ALERTS.zh-CN.md`：订阅 NR0 通知，再经既有命令队列执行带 `SPACTCARD` 的 `CLCC`，
  去重、有界合并、同一通电话只投递一次；只覆盖“来电提醒”，没有接听/结束/未接事件。补丁对根树 `git apply --check` 只有 `Makefile` 与 `menu.d` 冲突。
- 审查：
  - 已确认：常驻 2 秒 `AT+CLCC` 轮询与 `AGENTS.md` 的 NR0 规则及“不独立轮询”相悖，并且每次拿 `at` 锁，会与拨号/短信竞争（读代码）。
  - 已确认：PR 的实机验证只覆盖空闲下 `AT+CLCC` 返回、投递 HTTP 200 与设备信息解析；没有真实来电、接听、挂断、未接的实测，作者也写“LuCI 页面没有在浏览器点过”“没有用 SDK 构建”。
  - 已确认：它的“未接/结束”状态机依赖 2 秒采样，短于 2 秒的响铃会漏记。
  - 附带：该 PR 的头提交里对 UCS-2 运营商名和 CESQ 的处理是独立修复，若需要应单独摘出并在 M3/U30 Air 上看 `AT+COPS?`、`AT+CNUM` 的实际返回。
- 实机：U30 Air/M3 真实来电（两张卡）：响铃、接听、挂断、未接；Webhook 重复投递检查。
- 建议：不采纳；若要 answered/ended/missed，在现有 NR0 事件与 `call-notify` 里扩展。

### 3.9 kanoqwq #7 恢复“锁定 Linux”

- 变更：15 个文件，+761/-85：`boot/init`（`lk_locked`、`boot_tries_exceeded`，锁定时跳过 initramfs 的失败回退；根文件系统不可用时留在 USB 救援并生成 `/run/to-android`）、
  `mu300-next-boot`（`lock`/`unlock`，把 Linux 槽置 `successful=1` 并写 `.mu300/boot-lock` 标记；`--trial` 临时清掉 successful 位，成功后 `--rearm` 重新锁）、
  `mu300-update` 的 `boot_control`、`action`、`dash.uc`、`home.js`、`common.js`、测试。默认不锁。作者 MichaelJiangg，未在 F50 上刷测。
- 主线对应：维护根树没有（`git grep boot-lock` 无命中）。上游树已有并实测：`upstream/dikeckaan/boot/init:943`（`lk_locked`、`boot-locked (no backstop)`）、
  `mu300-next-boot lock`、README 的“Locked Linux”、`docs/FINDINGS.md:1435`（U30 Air 7.2.9 实测：lock→`ef`，新 boot→`6f`，首次成功后→`ef`，`boot-tries=9` 仍留在 Linux）。
  该 PR 是把这一特性重新移植到维护树。对根树 `git apply --check`：`mu300-next-boot`、`home.js`、两个测试文件已与主线漂移而冲突，`boot/init` 和 `action` 无冲突。
- 审查：
  - 已确认：锁定的语义改变了现行约定（失败 N 次回 Android），也让 README 提到的“断电 N 次回 Android”的出路失效（上游 README 写明锁定时该出路不可用）；因此必须保持显式 opt-in。
  - 已确认：把 Linux 槽标为 successful 与原厂 A/B 的“成功启动”语义一致；新内核试启动清除该位是对的。
  - 已确认：`arm_linux` 的“无法重建槽块”分支现在总是 `return 1`（即使 `write_bc` 成功），调用方在 `set -eu` 下会把这当失败；`--rearm` 不再无条件清 `boot-tries`
    （只有默认是 linux 时才清）；这两处是行为变化，需要决定是否有意。
  - 已确认：`lk_locked()` 读取 misc 偏移 2052/2060/2062 与 `BCAB` 魔数、位 128；这依赖现有 misc 布局常量（与 `mu300-next-boot` 中 `successful<<7` 一致）。
  - 假设：根文件系统不可用时留在 USB 救援，需要用户有 USB/telnet 通道；AGENTS 禁用 fastboot，LK 本身启动失败时没有任何自动出路，锁定后这一点要在 UI 文案里写清。
- 实机：U30 Air/M3（有）：锁定→读 misc 槽字节；新内核试启动字节与回退；成功后重新锁；`boot-tries` 大于上限仍留 Linux；拔掉磁盘/损坏根文件系统时的 USB 救援与 `sh /run/to-android`；解锁后恢复原回退；断电 N 次。
- 建议：改写后合入。以上游树已实测的实现为参照在维护树重做冲突文件，并过 U30 Air/M3 实机后才合入。

### 3.10 kanoqwq #8 WCN 转储/复位与掉电串行化

- 变更：5 个文件，+262/-21：`wcn_boot.c`（`wcn_chip_power_off()` 已掉电时跳过 `runtime_put`、新增 `wcn_mu300_reserve_reset_dump()`、`marlin_power_off()` 持 `power_lock`）、
  `wcn_procfs.c`（`reset_dump_safe` 只读模块参数，setter 返回 `-EPERM`；复位路径清 `fail_count`；PCIe `reset_dump` 先预留）、头文件、测试、README。
- 主线对应：完全。`git diff` 显示这些函数和参数已在 `upstream/modules/wcn_bsp/platform/` 中，提交 a9f0f951 署名 InsulateJustf 并保留“人工复位保护”（`wcn_procfs.c:1041/1083` 的额外预留判断）。
  补丁对根树无法干净应用恰好因为内容已存在（上下文已变）。Pro 树的 `wcn_bsp` 没有 `wcn_mu300_reserve_reset_dump`，该 PR 的目标仅是 MU300 树；Pro 是否需要（UMS9632 的 WCN 总线）没有证据。
- 审查：没有新增问题；本 PR 的“before/after”宿主测试仍属离线证据，不是硬件验证。
- 实机：触发 Wi-Fi 固件 assert 与关机竞争只能实机；U30 Air/M3 上长跑和 Wi-Fi 开关循环可作回归。
- 建议：合入（已完成）。

### 3.11 u30pro #5 U30 Pro 启动开关看板

- 变更：6 个文件，+229/-18：`home.js` 新增常驻看板（当前系统/默认启动/下次启动/临时启动/启动控制），`dash.uc` 新增 `u30pro_next_boot()`
  只读校验 A/B 启动块（CRC32、字节常量 0x1e/0x9f/0x2f/0x9e）判断下次启动，`common.js`、测试、一张截图。
- 主线对应：Pro 树已有 9a58a0b8（2026-11-27）：`mu300/boot-controls.js`、`view/mu300/boot.js`、首页的 `Boot.bind()`、永久/临时启动与切换 Android；
  `docs/DASHBOARD-BOOT-UI-20261126.zh-CN.md`、`docs/BOOT-AUTO-DEFAULT-20261126.zh-CN.md`。缺少的只是“下次启动”这一行及其 misc 校验。补丁在 `home.js` 上冲突。
- 审查：
  - 已确认：两处文案相反：PR 写“回到 OpenWrt 只能通过 USB 用安装器临时启动”，主线写“在 Android 上执行 `mu300-next-boot linux` 或 7 次开机失败自动回退”。
    不同 Pro 启动实现的恢复路径不清楚，项目没有 Pro 实机，不能裁决。
  - 假设：`u30pro_next_boot()` 里硬编码的槽字节常量是这一台固件的 misc 布局；换固件会显示“未确认”（设计上是降级），但没有第二台机器的证据。
- 实机：U30 Pro，项目无。
- 建议：不采纳（主线已有控制；只读核验行待 Pro 实机再看）。

### 3.12 u30pro #7 SIM 管理的 PIN/PUK 解锁面板

- 变更：4 个文件，+111/-2：`sim.js` 新增“PIN 解锁”块；对两个逻辑栈每 2 秒（并入现有 `poll.add(this.refresh,2)`）通过 `mu300dash at`
  发 `AT+CPIN?`，只在 `SIM PIN`/`SIM PUK` 时显示输入，`AT+CPIN=<pin>`（PUK 时 `<puk>,<newpin>`）经通用 AT 通道提交；英/土翻译。
  作者在 F50 Pro 上用一张 PIN 锁卡验证解锁成功。
- 主线对应：任何树都没有 PIN/PUK 面板（`git grep` 无 UI 命中）。该补丁对 Pro 树 `git apply --check` 通过。
- 审查，已确认：
  1. 通用 `mu300dash at`（Pro 树 `m_at()`，`mu300dash:160-161`）把命令原文追加进 `$DIR/at-history`（保留 40 行，`at_history` RPC 可读），
     所以 `AT+CPIN=1234` 或 PUK 会以明文落盘并显示在 AT 页；这正是状态表里写的“需专用 PIN/PUK 接口和端到端日志脱敏”。
  2. 每 2 秒两次 `AT+CPIN?` 经同一通道，每次都被写进同一份 40 行历史，会把用户的 AT 历史冲掉；而且 `docs/SIM-HOTPLUG-RECOVERY-20261105.zh-CN.md` 明确“不增加每轮 CPIN 请求”。
  3. 前端只校验 4-16 位数字；PIN/PUK 次数耗尽（PUK 锁死）的防护只有一句提示文字，没有“剩余次数”读取（`AT+SPIC`/`AT+CPINR` 之类）或二次确认。
  4. 提交后无论成功与否，输入框内容只在成功时清空；失败时 PIN 仍留在 DOM 的 password 输入里（影响小）。
- 假设：`mu300-at` 自身或 ops 日志是否另外记录命令文本，我没有核对，需要端到端检查。
- 实机：U30 Air/M3 用测试 SIM（PIN 锁、PUK 锁）；检查 `at-history`、ops 日志、系统日志、浏览器网络面板都不含 PIN；双卡下目标栈正确且不改变路由。Pro 与 F50 Pro 路径无法验证。
- 建议：改写后合入：专用 `pin_status`/`pin_unlock` RPC，不经通用 AT 历史；`SPACTCARD` 由服务端注入；事件触发而不是定时轮询；返回剩余次数；脱敏测试；放到共享 LuCI（MU300 与 Pro 同用）。

## 四、仍开放的 PR 与状态表的差异

`gh pr list --state open`（2026-11-29）：

- dikeckaan/mu300-linux：19 个（#509 #504 #503 #494 #493 #492 #489 #488 #487 #484 #476 #460 #458 #457 #456 #454 #451 #355 #341）。
- kanoqwq/mu300-linux：8 个（#1 到 #8）。
- kanoqwq/u30pro_openwrt：3 个（#1 #5 #7）。

共 30 个，与 `docs/FUSION-PR-STATUS.md` 完全一致，**没有 2026-11-28 之后新开的 PR**。
15 个被复审的 PR 的 HEAD 与 `refs/fusion-pr` 记录相同，最近的更新时间是 u30pro#7 的 2026-11-27，没有新的评审或评论。
dikeckaan#398 已于 2026-10-28 关闭，不在状态表内，本文补记。

## 五、没有核实或本次未做的事

- 没有构建或运行任何测试；所有补丁适用性只用了 `git apply --check`（不改工作区）。
- 没有访问任何硬件；“实机”结论全部来自 PR 讨论或仓库文档的记载。
- 没有核对 PR 自身引用的外部数据手册（PTN38003A Rev.2.1）和 ZTE 内核行号。
- #454：没有确认根树最终 bundle 的 `sprd_ddr_dvfs.ko` 来源。
- #2：状态表里提到的“独立运行测试”我在 `tests/` 里没有找到。
