# MU300 Fusion 0.1.0-preview.1

这是第一轮基线的历史记录。当前整合版本、通用安装包与出包命令见 [Fusion 通用安装版交付与验收](FUSION-DELIVERY.zh-CN.md)。

这是独立发行版的第一轮源码基线。两条分支位于同一个 Git 仓库，分别生成各自的固件包。当地实机和组包检查完成后才能作为刷机交付件。

| 构建线 | 分支 | 原始基线 |
|---|---|---|
| U30 Air／M3，沿用维护版 MU300 构建入口 | `codex/mu300-fusion` | [kanoqwq/mu300-linux · 494958b5](https://github.com/kanoqwq/mu300-linux/commit/494958b5dbf57dfa9c6170cc2b1bbe771f9e013c) |
| U30 Pro／F50 Pro，沿用 UMS9632 构建入口 | `codex/mu300-fusion-pro` | [kanoqwq/u30pro_openwrt · 37bba73a](https://github.com/kanoqwq/u30pro_openwrt/commit/37bba73ae5af01d47790790baaff8c89db8d7f9c) |

两条构建线共用 [openwrt-tools · e59c3f3b](https://github.com/kanoqwq/openwrt-tools/commit/e59c3f3bc4341fbbe45cf1529031d35c0a5e3c25)。包名和镜像版本包含 `release-version` 的发行版名称以及原有时间、源提交、源码指纹。平台 ID、安装器子模块引用和各机型的启动载荷继续由原构建线决定。

## 启动与双卡

- 新安装默认 OpenWrt 优先。连续 5 次未完成启动后，下一次进入 Android。启动和成功后重新设置尝试次数的默认值一致，保留已有合法的 1–6 次设置。
- 保留现有手动选择 Android 和新内核的临时试启动路径。双卡继续使用各机型现行的持久选择与回读事务。
- U30 Air 首轮验收用两张实体卡。目标卡选择、回读和保存成功但不能联网时，冷启动后仍应选中同一张卡。手动切回可用卡后应恢复联网。
- 出包使用本构建线现有的 `tools/build-release.py` 和已登记的输入。使用明确的机型和配套 Image、模块、安装器产物完成组包检查后，再进行安装、OTA 和回退验收。

## 原始提交与后续候选

原项目的提交、作者、版权和许可证随基线完整保留。下列来源标签指向原始 Git 对象。单独移植时保留提交粒度、原作者和来源 SHA，适配改动另写提交。

| 来源标签 | 原始代码 |
|---|---|
| `mu300-fusion-source/kanoq-mu300` | U30 Air／M3 构建线原始基线 |
| `mu300-fusion-source/kanoq-u30pro` | Pro 构建线原始基线 |
| `mu300-fusion-source/dikeckaan-main` | [dikeckaan/mu300-linux · 833616a6](https://github.com/dikeckaan/mu300-linux/commit/833616a6c03a7c0245300c5946d98ec98b09bb94) |
| `mu300-fusion-source/kanoq-pr2` | [woyin · 基带日志候选](https://github.com/kanoqwq/mu300-linux/commit/2153040fedc4373b9fa1669a8bd8489f7fb7269e) |
| `mu300-fusion-source/pr509` | [tx1ee · IPv6 DNS 原始提交](https://github.com/dikeckaan/mu300-linux/commit/bcfc90fe28894e578875c9d988ef0bfa330bb49b) |
| `mu300-fusion-source/pr488` | [lioisme · IPv6 LAN 地址原始提交](https://github.com/dikeckaan/mu300-linux/commit/21efdaec44e0a28bc00c550d0ae18a549449ed50) |

#509、#488 和 USB 草稿留在各自的功能验证阶段。先让测试机通过双卡冷启动和 Android 回退基线，再分别评估下游 IPv6 DNS、LAN 本机公网地址和 USB 稳定性。
