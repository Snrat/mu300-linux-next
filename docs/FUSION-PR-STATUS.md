# Fusion PR 集成结果

来源分支快照与开放 PR 于 2026-11-28 复查。以下 30 个 PR 均保留原始 Git 对象。合入上游树的改动随完整源码保留；Fusion 默认构建使用 MU300 和 Pro 两条目标。

2026-12-17 更正：表中的“上游树”是当时的 `upstream/dikeckaan/` 快照，2026-11-30 已移出主树（a2bb525af），保存在标签 `reference/dikeckaan-snapshot`。“曾合入上游树快照”只说明那份快照里有这个 PR，不表示 Fusion 带有它；各 PR 现在的结论和我们的对应实现见[上游变更对照](UPSTREAM-LEDGER.zh-CN.md)。

| 来源 PR | 原始 HEAD | 处理 | 范围及限制 |
|---|---|---|---|
| [dikeckaan/mu300-linux#509](https://github.com/dikeckaan/mu300-linux/pull/509) | `bcfc90fe28` | 曾合入上游树快照，默认构建已移植 WAN 部分 | MU300 和 Pro 在拨号及上下文更新时将额外的运营商 IPv6 DNS 报给 netifd，遵循 `peerdns`。上游的可选 DHCPv6 直接下发仍待适配和实机验证。 |
| [dikeckaan/mu300-linux#504](https://github.com/dikeckaan/mu300-linux/pull/504) | `498cf5cb9e` | 曾合入上游树快照 | 保持在上游内核构建线。维护版 MU300 使用已有 QogirN6Pro 驱动，避免两套模块匹配同一设备。 |
| [dikeckaan/mu300-linux#503](https://github.com/dikeckaan/mu300-linux/pull/503) | `a9252028ea` | 曾合入上游树快照 | 并存两项 BLE 补丁与 M3 测试文档。仍需 F50 真机；Pro 的原生蓝牙不套用。 |
| [dikeckaan/mu300-linux#494](https://github.com/dikeckaan/mu300-linux/pull/494) | `cb1f97c519` | 曾合入上游树快照 | 保留充电启动修复，维护版不恢复旧 pending 回滚通路。 |
| [dikeckaan/mu300-linux#493](https://github.com/dikeckaan/mu300-linux/pull/493) | `8ced84850f` | 曾合入上游树快照 | 保留排查文档、隔离复现和目标温度模块补丁。 |
| [dikeckaan/mu300-linux#492](https://github.com/dikeckaan/mu300-linux/pull/492) | `4e8647691d` | 曾合入上游树快照 | 只读 F50 音频／ABI 诊断工具。 |
| [dikeckaan/mu300-linux#489](https://github.com/dikeckaan/mu300-linux/pull/489) | `89a30d2033` | 曾合入上游树快照 | 独立测速软件包和许可文件，保留 Passwall2 的目录检查。 |
| [dikeckaan/mu300-linux#488](https://github.com/dikeckaan/mu300-linux/pull/488) | `21efdaec44` | 三棵树已集成 | 上游修正新地址添加失败的处理，MU300 和 Pro 使用各自已有的事件监视器。2026-12-01 作者关闭了这个 PR，没有合并；我们保留已有的集成（2026-12-05 上游复查）。 |
| [dikeckaan/mu300-linux#487](https://github.com/dikeckaan/mu300-linux/pull/487) | `5b0667ddc9` | 曾合入上游树快照 | 包含与 C 源一致的已校验 ARM64 helper。两条默认构建线的共用安装器已有逐副本 CRC 校验。 |
| [dikeckaan/mu300-linux#484](https://github.com/dikeckaan/mu300-linux/pull/484) | `da2cbb1cb5` | 曾合入上游树快照 | 保留可选 Passwall2 extra 和桌面安装选项。 |
| [dikeckaan/mu300-linux#476](https://github.com/dikeckaan/mu300-linux/pull/476) | `82ccd7afab` | 曾合入上游树快照 | 原能力 APK 方案保留在上游树，维护版和 Pro 沿用当前 APK 政策。 |
| [dikeckaan/mu300-linux#460](https://github.com/dikeckaan/mu300-linux/pull/460) | `38fad3ff20` | 曾合入上游树快照 | 按消息键合并 31 份翻译，维护版继续各自的分卡锁定与回放。 |
| [dikeckaan/mu300-linux#458](https://github.com/dikeckaan/mu300-linux/pull/458) | `d1633fe361` | 曾合入上游树快照 | 保留上游 TCP ADB 流程；默认构建线沿用共享安装器。 |
| [dikeckaan/mu300-linux#457](https://github.com/dikeckaan/mu300-linux/pull/457) | `fa8712319b` | 曾合入上游树快照 | 保留年套餐；在维护版 ucode 账本新增字段时需兼容已有备份。 |
| [dikeckaan/mu300-linux#456](https://github.com/dikeckaan/mu300-linux/pull/456) | `056c5f4be3` | 曾合入上游树快照 | M3 支持与 Bluetooth 测试说明并存；维护版已有精确安装识别。 |
| [dikeckaan/mu300-linux#454](https://github.com/dikeckaan/mu300-linux/pull/454) | `0e31c9ebe9` | 保留待实机 | DDR／电源域涉及内核、外设与挂起。需确认特定 UMS9620 型号上的功耗和稳定性。 |
| [dikeckaan/mu300-linux#451](https://github.com/dikeckaan/mu300-linux/pull/451) | `a624a32d1e` | 部分集成 | 接入独立 OpenClash extra 构建器及已知工具路径修正。安装器默认安装选项及依赖补齐留待验收。 |
| [dikeckaan/mu300-linux#355](https://github.com/dikeckaan/mu300-linux/pull/355) | `07cb1d149d` | 保留草稿 | 需与 #341 做同一组 Type-C 两方向、冷启动和持续传输实机对照。 |
| [dikeckaan/mu300-linux#341](https://github.com/dikeckaan/mu300-linux/pull/341) | `e80f04691c` | 保留草稿 | 与 #355 修改同一个 PHY，故障验收前不改变默认 USB 路径。 |
| [kanoqwq/mu300-linux#8](https://github.com/kanoqwq/mu300-linux/pull/8) | `8b18b7f6fb` | 使用已有实现 | 维护版 a9f0f951 已署名采纳，并扩展人工恢复保护。 |
| [kanoqwq/mu300-linux#7](https://github.com/kanoqwq/mu300-linux/pull/7) | `f63003a02b` | 保留待实机 | 锁定 Linux 会改变自动回 Android 的约定，默认使用 5 次回退。 |
| [kanoqwq/mu300-linux#6](https://github.com/kanoqwq/mu300-linux/pull/6) | `e16d305356` | MU300 已合入 | 将 JSON 备份与已有 CSV 导入导出分开命名。保留活动 SIM 验证、ACL、流量策略与导入确认。 |
| [kanoqwq/mu300-linux#5](https://github.com/kanoqwq/mu300-linux/pull/5) | `c41006aa4d` | 使用已有实现 | 来电转发现用 NR0 事件和现有 AT owner。原定时 CLCC 轮询暂缓，接听／结束／未接的额外事件仍可另行适配。 |
| [kanoqwq/mu300-linux#4](https://github.com/kanoqwq/mu300-linux/pull/4) | `fa7034a597` | 使用已有实现 | 采用新主线旧入口别名和共用安装器。2026-12-17：M3 上 `mu300-nfc` 在碰 GPIO 和 I2C 之前退出，网页显示不支持 NFC（e05dcece8，只有离线测试，没有 M3 实机）；运行时 M3 型号标签不采用。 |
| [kanoqwq/mu300-linux#3](https://github.com/kanoqwq/mu300-linux/pull/3) | `6490c4f4b1` | 按平台保留 | 原提案会恢复已撤回的能力 APK 政策。对应功能只在上游代码树保留。 |
| [kanoqwq/mu300-linux#2](https://github.com/kanoqwq/mu300-linux/pull/2) | `2153040fed` | MU300 已移植 | 保留 Francis Chen 作者和原始提交引用。独立运行测试覆盖双通道、第二通道缺失和指定通道。 |
| [kanoqwq/mu300-linux#1](https://github.com/kanoqwq/mu300-linux/pull/1) | `d6a35a1c9c` | 保留草稿 | 只适用于已确认的特定 V50 板型。缺少整理后版本的实机证据。 |
| [kanoqwq/u30pro_openwrt#7](https://github.com/kanoqwq/u30pro_openwrt/pull/7) | `512ae3e7d6` | 保留待修 | 当前通用 AT 接口会记录解锁命令。需专用的 PIN／PUK 接口和端到端日志脱敏。 |
| [kanoqwq/u30pro_openwrt#5](https://github.com/kanoqwq/u30pro_openwrt/pull/5) | `d73775bf20` | 使用已有实现 | Pro 主线 9a58a0b8 已有首页入口、共享启动控制和管理页。 |
| [kanoqwq/u30pro_openwrt#1](https://github.com/kanoqwq/u30pro_openwrt/pull/1) | `c7f56d3415` | 按平台保留 | Pro 默认沿用基础 APK 元数据和原生 Image／模块校验。 |

整合基线使用共享安装器 e59c3f3b。它的 Android 局域网权限处理已有对应实现，未引入 [openwrt-tools #7](https://github.com/kanoqwq/openwrt-tools/pull/7) 的重复初始化。后续 Fusion 通用安装包由两处子模块一起固定到同一安装器源码提交，见 [交付说明](FUSION-DELIVERY.zh-CN.md)；2026-11-29 起 `installer/` 已带着历史并入本仓库（a5fd1156f），不再是子模块。

这些状态描述源码集成。硬件相关的合入仍需在对应机型做完整组包、安装和回退验收。
