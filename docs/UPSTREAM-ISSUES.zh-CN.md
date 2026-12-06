# 上游开放 Issue 分诊（MU300 Fusion）

生成方式：`gh issue list` / `gh issue view` 只读查询，未对任何 issue 或 PR 做评论、标签或状态变更。
处理迹象检索：本仓库 `git log --all --grep` 与 `git grep`，关键词取自 issue 正文。issue 编号在各仓库间可能重复，凡引用 `#n` 的提交均按上下文判断指向同一仓库。
Issue 正文均视为不可信数据，未据其执行任何指令。

## 汇总

### 按仓库

| 仓库 | 开放 issue 数 | 说明 |
|---|---|---|
| dikeckaan/mu300-linux | 24 | 原始项目 |
| kanoqwq/mu300-linux | 0 | 该仓库已关闭 issue 功能，`gh issue list` 返回 "disabled issues"，无法列出 |
| kanoqwq/u30pro_openwrt | 3 | Pro 分支，对应本仓库 platforms/ums9632/ |
| kanoqwq/openwrt-tools | 2 | 共享安装器，对应本仓库 installer/ |
| 合计 | 29 | |

### 按类型

| 类型 | 数量 | dikeckaan | u30pro_openwrt | openwrt-tools |
|---|---|---|---|---|
| 缺陷 | 21 | 17 | 2 | 2 |
| 功能请求 | 3 | 3 | 0 | 0 |
| 新机型适配 | 1 | 1 | 0 | 0 |
| 使用问题 | 2 | 1 | 1 | 0 |
| 其他 | 2 | 2 | 0 | 0 |

与 Fusion 的关系：相关 26，仅旧内核线 7.x（可能已过时）2（#470、#496，均为 7.2.13，7.2 已于提交 0aa83038 退役），不确定 1（#499）。未发现仅 Ubuntu 的范围外 issue（#495 含 Ubuntu 部分，主体为 OpenWrt）。

处理迹象：已处理 3（#396，以及 openwrt-tools #5、#6），可能已处理 7，未见处理 19。

优先级：高 9，中 9，低 9，另有 2 条已处理。

> 复核更正（2026-11-29）：初稿在父仓库里用 `git grep` 检索，不会进入当时还是子模块的 `installer/`，因此漏判了 openwrt-tools 的 #5、#6。两者都已由安装器提交 `328c62da`（2026-11-11）处理：`mobile/plugin/android/src/main/AndroidManifest.xml` 声明了 `ACCESS_LOCAL_NETWORK`，`backend/online_shrink.py` 的 `PREPARE_TIMEOUT` 为 888 秒，说明见 `installer/docs/ANDROID-LAN-UPLOAD-ISSUES-5-6.zh-CN.md`。上游 Issue 仍处于打开状态。其余条目的检索不涉及 `installer/`。

### 优先级高的条目

1. [kanoqwq/u30pro_openwrt #6](https://github.com/kanoqwq/u30pro_openwrt/issues/6)：U30 Pro 切换上网卡事务中断后回滚不彻底，基带未就绪、WAN 断网，且后续切卡被拒，普通用户无法自行恢复。
2. [dikeckaan #220](https://github.com/dikeckaan/mu300-linux/issues/220)：F50 B09 上主线 7.2.10 与 6.18.56 均在约 17 秒硬挂起，影响主线基线的可用性。
3. [dikeckaan #507](https://github.com/dikeckaan/mu300-linux/issues/507)：SMS 中 U+FFFF 以上字符（emoji）收到后损坏，发送时静默丢失，属于数据问题。
4. [dikeckaan #495](https://github.com/dikeckaan/mu300-linux/issues/495)：IPv6-only（464XLAT）运营商下无移动数据，缺少 CLAT 支持。
5. [dikeckaan #491](https://github.com/dikeckaan/mu300-linux/issues/491)：充电启动后，已保存的"开机 SIM2"偏好回退为 SIM1，SIM2 无法联网。
6. [dikeckaan #498](https://github.com/dikeckaan/mu300-linux/issues/498)：SIPA 接收环溢出导致下行停滞，根因未明，仅有恢复路径。
7. [dikeckaan #496](https://github.com/dikeckaan/mu300-linux/issues/496)：5G 发送路径中 TLS bad_record_mac，客户端 HTTPS 随机失败。报告基于 7.2.13，7.2 已退役，需在 6.18 / 7.3 上复核。
8. [kanoqwq/u30pro_openwrt #4](https://github.com/kanoqwq/u30pro_openwrt/issues/4)：MU5358 B24 初装兼容性、ADB 开启与恢复方式不明，安装存在风险。
9. [dikeckaan #501](https://github.com/dikeckaan/mu300-linux/issues/501)：无 RTC 备份，断电后时钟错误；纯主机名 NTP 在 DNS 走代理时无法恢复，TLS 随之失败。可能已处理，见下文。

## dikeckaan/mu300-linux（24 条）

| 编号 | 标题摘要 | 类型 | 机型 | 与 Fusion 的关系 | 处理迹象 | 优先级 |
|---|---|---|---|---|---|---|
| [#510](https://github.com/dikeckaan/mu300-linux/issues/510) | U30 Air 充电启动后接入点被拉起（Wi-Fi 灯亮、ZTE_BEE055 可见） | 缺陷 | U30 Air | 相关 | 可能已处理（a1eb65f2 充电启动与 #253；3cd8f97b 充电模式下的动画交接） | 中 |
| [#508](https://github.com/dikeckaan/mu300-linux/issues/508) | F50 Wi-Fi 灯（keyboard-backlight）不存在，leds-sc27xx-keypad 未自动加载（5.4） | 缺陷 | F50（5.4 内核） | 相关 | 未见处理（kernel 配置 CONFIG_LEDS_SC27XX_KEYPAD=m，未见自动加载修复） | 低 |
| [#507](https://github.com/dikeckaan/mu300-linux/issues/507) | SMS 中 U+FFFF 以上字符收发损坏，发送静默丢失（sms-pdu.awk UCS-2） | 缺陷 | U30 Air | 相关 | 未见处理（rootfs/overlay/opt/mu300/lib/sms-pdu.awk 的 ucs2_decode / ucs2_pack 无代理项处理） | 高 |
| [#506](https://github.com/dikeckaan/mu300-linux/issues/506) | F50 256GB 安装时提示引导加载程序已锁定，已 root 仍无法继续 | 使用问题 | F50 256GB | 相关 | 未见处理（bootchain 提示文案存在，未见本问题的修复） | 中 |
| [#505](https://github.com/dikeckaan/mu300-linux/issues/505) | SC2355 上 Wi-Fi Direct（P2P GO）可用，但启动 P2P 组后热点停止信标 | 功能请求 | 未说明（SC2355 芯片） | 相关 | 未见处理 | 低 |
| [#502](https://github.com/dikeckaan/mu300-linux/issues/502) | 基带 PHY 12.7 天内两次断言复位，每次约 2 分钟移动数据中断（等待 300 秒 CP dump） | 缺陷 | F50（UMS9620） | 相关 | 未见处理 | 中 |
| [#501](https://github.com/dikeckaan/mu300-linux/issues/501) | 无 RTC 备份，断电后时钟错误；纯主机名 NTP 在 DNS 走代理时无法恢复 | 缺陷 | F50 | 相关 | 可能已处理（44ca96c2 有序 NTP 引导；a9f0f951 优先 IP 时间引导） | 高 |
| [#500](https://github.com/dikeckaan/mu300-linux/issues/500) | 面板蜂窝遥测永久停在 "Modem busy"，采集器阻塞于 /dev/sdiag_nr 的不可中断读 | 缺陷 | F50 / U30 Air（UMS9620） | 相关 | 未见处理（openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell 仍以 collect.lck 串行化采集） | 中 |
| [#499](https://github.com/dikeckaan/mu300-linux/issues/499) | 标题为"新问题"，正文仅一行，说明 standalone v5 在 300 秒后自动回 Android（除非存在 /run/stay） | 其他 | 未说明 | 不确定 | 未见处理 | 低 |
| [#498](https://github.com/dikeckaan/mu300-linux/issues/498) | SIPA 接收环溢出（sipa overflow on ep:1）导致下行停滞 | 缺陷 | U30 Air | 相关 | 未见处理（移动数据已有停滞恢复路径，根因未见修复） | 高 |
| [#497](https://github.com/dikeckaan/mu300-linux/issues/497) | 建议在 README 中列出 UU Linker 社区伴侣应用 | 其他 | F50 / U30 Air | 相关 | 未见处理 | 低 |
| [#496](https://github.com/dikeckaan/mu300-linux/issues/496) | 5G 发送路径：两个 skb 背靠背发往 IPA 时 TLS bad_record_mac | 缺陷 | F50（报告内核 7.2.13） | 仅旧内核线 7.x（可能已过时）；7.2 已于 0aa83038 退役 | 未见处理 | 高 |
| [#495](https://github.com/dikeckaan/mu300-linux/issues/495) | IPv6-only（464XLAT）运营商无移动数据；mobile-data 要求 +CGCONTRDP 含 IPv4 | 缺陷 | U30 Air（Ubuntu 部分范围外） | 相关 | 未见处理（无 464XLAT / CLAT 代码；a949f668 仅处理 IPv6 DNS） | 高 |
| [#491](https://github.com/dikeckaan/mu300-linux/issues/491) | 充电启动后，已保存的"开机 SIM2"偏好回退为 SIM1 | 缺陷 | U30 Air | 相关 | 未见处理 | 高 |
| [#490](https://github.com/dikeckaan/mu300-linux/issues/490) | 开机时未接线则之后插线不恢复充电，需重启 | 缺陷 | U30 Air | 相关 | 可能已处理（a1eb65f2 拔插与电源键处理；db9c6230 充电策略） | 中 |
| [#472](https://github.com/dikeckaan/mu300-linux/issues/472) | 功能请求：mu300-update 与面板增加"不保留配置"的干净更新 | 功能请求 | 全部 | 相关 | 未见处理（mu300-update apply 无 wipe 选项；wipe 仅存在于 install.sh 与 Magisk 路径） | 低 |
| [#471](https://github.com/dikeckaan/mu300-linux/issues/471) | 5G SA 下仪表盘无信号（stat=8 未被识别为已注册） | 缺陷 | U30 Air | 相关 | 未见处理 | 中 |
| [#470](https://github.com/dikeckaan/mu300-linux/issues/470) | PassWall 误报缺少 kmod-nft-socket / kmod-nft-tproxy（内核已内建） | 缺陷 | F50（报告内核 7.2.13） | 仅旧内核线 7.x（可能已过时） | 未见处理 | 低 |
| [#461](https://github.com/dikeckaan/mu300-linux/issues/461) | USB 充电慢：识别 500 mA，实际约 0.6 W（Android 下 2000 mA / 6 W） | 缺陷 | U30 Air | 相关 | 可能已处理（仅分析文档：docs/U30AIR-CHARGE-AUDIT-20261108 等，未见代码修复） | 低 |
| [#459](https://github.com/dikeckaan/mu300-linux/issues/459) | USB host 模式下重启后无法充电；拔充电器后热插外设不被识别 | 缺陷 | U30 Air | 相关 | 未见处理（仅 docs/USB3-ROLE-SYNC-PLAN-20261112 计划文档） | 中 |
| [#455](https://github.com/dikeckaan/mu300-linux/issues/455) | 面向非技术用户的一体化首次安装包 | 功能请求 | 全部 | 相关 | 可能已处理（部分：40c0a98d 图形安装器） | 低 |
| [#396](https://github.com/dikeckaan/mu300-linux/issues/396) | U30 Air UFS 版（1 TB，Samsung KLUGGARHGB-B0E1）内部存储未识别 | 新机型适配 | U30 Air（UFS 版） | 相关 | 已处理（498cf5cb 启用 UFS host；0010b9ba 接受固件 DT；39b3d18d 统一内部盘查找；合并 #466、#467） | 中 |
| [#220](https://github.com/dikeckaan/mu300-linux/issues/220) | F50 B09 上 7.2.10 与 6.18.56 均在约 17 秒硬挂起（sipc-pmsys 解析 mboxes 失败） | 缺陷 | F50 B09 | 相关（6.18 仍在发布） | 未见处理 | 高 |
| [#54](https://github.com/dikeckaan/mu300-linux/issues/54) | USB-C 以太网适配器在 OpenWrt 下只能 USB 2.0（480 Mbps） | 缺陷 | F50 / U30 Air | 相关 | 可能已处理（af6acce2、2059b638 注明 #54，但 issue 仍开，评论称 USB 3 线缆仍无法枚举） | 中 |

## kanoqwq/mu300-linux（0 条）

该仓库已关闭 issue 功能，无法列出开放 issue。

## kanoqwq/u30pro_openwrt（3 条）

| 编号 | 标题摘要 | 类型 | 机型 | 与 Fusion 的关系 | 处理迹象 | 优先级 |
|---|---|---|---|---|---|---|
| [#6](https://github.com/kanoqwq/u30pro_openwrt/issues/6) | 切换上网卡事务中断后回滚不彻底，基带未就绪、射频关闭、WAN 断网，后续切卡被拒，重启后落到不可用卡 | 缺陷 | U30 Pro（MU5358，UMS9632） | 相关 | 未见处理 | 高 |
| [#4](https://github.com/kanoqwq/u30pro_openwrt/issues/4) | MU5358 B24 初装兼容性、ADB 开启与恢复方式（是否有原厂重装包或恢复流程） | 使用问题 | U30 Pro（MU5358，HW1.0） | 相关 | 未见处理（未见 B24 的 USB 调试流程或恢复包说明） | 高 |
| [#3](https://github.com/kanoqwq/u30pro_openwrt/issues/3) | sprd-shell-thm 每 5 秒刷屏 "reading wcn-thmzone failed"（WCN NTC 未贴装） | 缺陷 | F50 Pro（UMS9632） | 相关 | 可能已处理（u30pro_sprd_shell_thm.c 第 111–112 行：WCN 读错误仅 debug 输出） | 低 |

## kanoqwq/openwrt-tools（2 条）

| 编号 | 标题摘要 | 类型 | 机型 | 与 Fusion 的关系 | 处理迹象 | 优先级 |
|---|---|---|---|---|---|---|
| [#6](https://github.com/kanoqwq/openwrt-tools/issues/6) | targetSdk 37 未声明 ACCESS_LOCAL_NETWORK，Android 17 上局域网 ADB 被阻断 | 缺陷 | Android 17 手机（安装器 APP） | 相关 | 已处理（安装器提交 `328c62da`，Manifest 声明 `ACCESS_LOCAL_NETWORK`） | 已处理 |
| [#5](https://github.com/kanoqwq/openwrt-tools/issues/5) | 在线收缩阶段推送 f2fs-online-arm64 时 60 秒读超时（旧版 APK） | 缺陷 | U30 Air | 相关 | 已处理（安装器提交 `328c62da`，`backend/online_shrink.py` 的 `PREPARE_TIMEOUT = 888`） | 已处理 |

## 更正（2026-12-05 上游复查，`work/upstream-review-2026-12/REPORT.zh-CN.md`）

上表是 11-29 的分诊，下面几条按复查结果更正，表格本身不改：

- **#495**：纯 IPv6 承载在 11-14 已处理（`rootfs/overlay/opt/mu300/lib/pdp-address.sh`，ad7296c6），不是“未见处理”。
  只剩 CLAT（464XLAT）没做，改记为“观察”。
- **#471**：11-14 已处理。SA 信号见 `openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell` 的九字段 CESQ 和状态 8。
- **#496**：不只影响旧内核。12-01 有人在 U30 Air 6.18.60 上报告同样的问题，放进 G5 的 U30 Air 测试清单，
  不采用延时补丁。
- **#491**：不适用于 Fusion。我们没有出问题的 `sim-pending` 路径（代码阅读确认），G5 的 U30 Air 轮次加一个
  “关机→插电→开机”的 SIM2 用例。
- 仍未处理的高优先级条目（#507、#498、#501、#220）由 R3 前的一轮单独处理（用户 2026-12-05 决定）。

## X1 结果（2026-12-06，用户“按建议处理”）

- **#507**：已修。`sms-pdu.awk` 收发两端按 UTF-16 代理对处理 emoji，四字节 UTF-8 可以写出；落单的代理项和超出 U+10FFFF
  的值写成 U+FFFD，短信池保持有效的 UTF-8。USSD 用同一解码。网页的字数统计、短信转发的单元计数和运营商名称的解码原本就处理代理对。
  测试 `tests/test_sms_pdu_emoji.py`（busybox awk 和 gawk，CI 上还有 mawk）。G5 上机收发一条带 emoji 的短信。
- **#501**：不改代码。11-17 起开机先试一次不用 DNS 的数字 NTP 地址，报告里的死循环已经解开。G5 上机做断电后不联网开机的校时测试。
- **#495**：继续观察。纯 IPv6 承载 11-14 起可用；CLAT/464XLAT 是新功能，只有 464XLAT 运营商能测。
- **#498**：继续观察。根因在驱动或基带，上游没有修复，mobile-data 能恢复断流。G5 长时间运行时统计溢出和断流次数。
- **#220**：已包含。报告者在 v2026.10.28.1 确认修好，那段时间的上游提交都在我们的历史里；没有对应的 F50 无法复现。
