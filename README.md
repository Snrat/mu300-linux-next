# MU300 Fusion

把中兴（ZTE）基于紫光展锐 UMS9620、UMS9632 的随身 5G 路由器变成一台运行 OpenWrt 的小型 Linux 设备。5G/LTE 上网、Wi‑Fi 热点、USB 网络和 SSH 都可以用，Android 保留在设备上，随时可以切回去。

Fusion 把三个原本分开维护的项目合到一起：dikeckaan 的 MU300 原项目、kanoqwq 的 MU300 维护版和 U30 Pro 移植。它们共用一套构建入口和一个通用安装包，安装时按机型自动选用对应的载荷。

> **当前状态：`fusion-1.1.0`（R2），见 [Releases](https://github.com/Snrat/mu300-linux-next/releases)。**
> U30 Air 已通过实机验收：保留 Android 数据的全新安装和卸载、重装、Android 与 OpenWrt 互相切换（R1）；从 1.0.0 经电脑升级、在设备网页在线升级和回退、扩展包的安装和更新（R2）。U30 Pro、F50 Pro、V50 只做过离线验证，没有在实机上安装过，请不要用在需要稳定工作的设备上。
> 代码正在按[重构路线图](#路线图)整理，详细进度见 [docs/FUSION-HANDOFF.zh-CN.md](docs/FUSION-HANDOFF.zh-CN.md)。

## 目录

- [支持的设备](#支持的设备)
- [功能](#功能)
- [使用前须知](#使用前须知)
- [安装](#安装)
- [日常使用](#日常使用)
- [从源码构建](#从源码构建)
- [项目结构](#项目结构)
- [代码来源](#代码来源)
- [路线图](#路线图)
- [文档](#文档)
- [贡献者](#贡献者)
- [许可](#许可)

## 支持的设备

| 处理器 | 机型 | Android 型号 | 安装载荷 | 实机验证 |
|---|---|---|---|---|
| UMS9620（紫光展锐 T760） | ZTE F50 | MU300 | `mu300` | 来源项目在旧内核上验证较完整；Fusion 尚未验证 |
| | ZTE U30 Air | MU5352 | `mu300` | 来源项目在 5.4、6.18、7.2 上验证过；Fusion 验收进行中 |
| | ZTE M3（U30 Air 的变体，无 NFC） | MU5352 | `mu300` | Fusion 验收进行中 |
| | ZTE V50 | MU3351 | `mu300` | 部分验证 |
| UMS9632 | ZTE U30 Pro | MU5358 / MU5358D | `u30pro` | 多数改动只做过离线验证 |
| | ZTE M3 Pro（U30 Pro 的变体，没有屏幕） | MU5358E | `u30pro` | 未验证。安装时标记为 M3Pro；不启动屏幕程序，按键按 U30 Pro 的键码处理 |
| | ZTE F50 Pro | MU3356 | `f50pro` | 只做过首轮试启动 |

两个平台都使用 **Linux 6.18.54** 和 **OpenWrt 25.12.6**。安装器读取 Android 上报的型号、板型和 SoC 来选择载荷，不需要手动指定机型。

## 功能

- **真正的 Linux 系统**：OpenWrt 25.12.6，带 LuCI 网页界面和本项目的设备面板。
- **5G/LTE 上网**：通过设备自带的基带，网络共享给所有连接的设备；支持双 SIM 卡和 eSIM（lpac）。
- **Wi‑Fi 热点**（2.4 GHz / 5 GHz）和 **USB 网络**：插到电脑上会显示为一块网卡。
- **SSH 和串口控制台**：管理地址默认 `192.168.77.1`。
- **短信、蓝牙**，以及电池、充电、指示灯、按键、NFC 等硬件功能（视机型而定）。
- **VPN 和代理的内核支持**：两套内核都内置了 WireGuard、TUN、nft TPROXY 和 nft socket。默认镜像不附带 VPN 或代理应用（见 `openwrt/no-vpn-payload.py`）。PassWall2（Xray 和 sing-box 内核）和 OpenClash（mihomo 内核）不在通用安装包里，作为签名扩展包在本仓库 Release `extensions` 单独发布，在设备网页“系统 → 扩展包”安装和更新，两者只能选一个。
- **Android 不受影响**：Linux 装在独立分区或 TF 卡上，启动失败时引导程序会自动回到 Android。
- **U30 Pro 机身屏幕**：状态与网络信息、触摸操作、电源菜单、壁纸、电池历史和 NFC 开关。

## 使用前须知

- **Android 和 Linux 共用设备**，同一时间只能运行其中一个，重启后切换。
- **没有屏幕输出**：通过 USB‑C 输出 HDMI 不可用，这是一台通过 SSH 或网页管理的无头设备。
- **安装会写入启动分区和 misc 分区**。严重出错时，可能需要用 SPD/BROM 工具救砖。
- **32 GB 版本没有空闲空间**：安装器会提出缩小 userdata 来腾出空间，这会改写分区表，并可能清空 Android 数据，执行前会明确询问。走这条路之前，请先做完整备份。
- 本项目与中兴、紫光展锐都没有关系，使用风险自负。

## 安装

### 需要准备

- 一台电脑：Windows x64、macOS（只支持 Apple 芯片）或 Linux x86_64。安装包自带安装器和 ADB，不需要另装 Python 或 platform-tools。
- 设备运行原厂 Android，已经 **root**（Magisk、KernelSU 或 APatch 均可），并且开启了 USB 调试、授权了这台电脑。

### 步骤

1. 下载这台电脑对应的安装包和同名的 `.sha256` 文件，先核对校验值：`MU300-fusion-<版本>-windows-x64.zip`、`-macos-arm64.zip` 或 `-linux-x64.zip`。同一发布里的 `-device-update.zip` 是给设备在线升级用的，没有电脑端程序；`fusion-extensions-bundle.zip` 是扩展合集，安装时可以一起导入。
2. 完整解压，用 USB 连接设备（也可以用无线 ADB）。
3. 打开这台电脑对应的安装器：
   - Windows：双击 `Fusion-Installer.exe`（图形界面），命令行用 `fusion-install.exe`；
   - macOS：`Fusion-Installer`，命令行用 `fusion-install`。程序没有经过 Apple 公证，第一次在访达里按住 Control 点按它、选「打开」；
   - Linux：`Fusion-Installer`（需要 X11 或 Wayland），命令行用 `fusion-install`。当前用户要能访问 USB 设备（Android 的 udev 规则，或用 sudo）；WSL 里只能用无线 ADB。
4. 安装器读取设备身份，核对安装包的签名和组件，再为这个机型准备安装文件。分区、格式化或任何写入之前，都会先显示计划并要求确认。

命令行的常用参数（全部见 `fusion-install --help`）：

| 参数 | 作用 |
|---|---|
| `--install`、`--uninstall`、`--update`、`--rollback` | 直接进入对应操作，不显示菜单 |
| `--serial SERIAL` | 连接了多台设备时，指定要操作的那一台 |
| `--address HOST[:PORT]` | 用无线 ADB 连接设备 |
| `--resume [ID]` | 继续中断的操作 |
| `--adb PATH` | 指定要使用的 ADB（默认用安装包自带的） |
| `--extension FILE` | 安装时一起装入扩展包或扩展合集 |

首次安装的默认账号和密码都是 `root`，更新时会保留原有密码。

**Wi‑Fi 热点的默认值**：安装时优先导入 Android 的热点名称和密码；读不到时，使用 `机型名-MAC末四位`（机型名为 F50、V50、U30Air、M3、U30Pro、F50Pro 或 M3Pro，MAC 为 wlan0 的最后 4 位十六进制，大写）和一个 12 位随机密码。随机密码永远不是固定值，安装器会在结束时的输出（命令行）和结果页（图形界面）里显示名称和密码，请当场记下。在安装器里手动填写的名称和密码优先；重装、更新保留的原有配置不会被改动。主机名与机型名相同，所有机型的 LAN 地址都是 `192.168.77.1`。

**重装和续装**：已经有 OpenWrt 独立分区时，可以在安装器的「其他方式」里选择「重装」，它会替换该分区里的 OpenWrt 和全部设置，开始前请先导出要保留的配置。安装中途被打断时，用原设备和原安装包在「续装」里继续（命令行用 `--resume`），记录和备份在安装包目录的 `fusion-state` 里。

## 日常使用

- **管理**：浏览器打开 `http://192.168.77.1`，或者执行 `ssh root@192.168.77.1`。
- **从 OpenWrt 切回 Android**：在设备面板里选择，或执行 `mu300-next-boot android`。
- **从 Android 进入 OpenWrt**：每次安装成功后，设备上会留下 root 命令 `/data/adb/mu300/mu300-linux`，在 Magisk、KernelSU 或 APatch 下执行 `su -c /data/adb/mu300/mu300-linux` 即可（`status` 查看两个槽，`--dry-run` 只演示不写入）。也可以在安装时选择「默认启动 OpenWrt」，或使用电脑端安装器的「临时启动已安装的 OpenWrt」、UFI-TOOLS 面板插件（安装包里的 `extras/openwrt-system-switch-plugin.js`）。四种方式的说明见 [docs/ANDROID-LINUX-SWITCH.zh-CN.md](docs/ANDROID-LINUX-SWITCH.zh-CN.md)。
- **启动失败时的回退**：连续启动失败达到设定次数（默认 5 次）后，设备会自动回到 Android。可以用 `mu300-next-boot attempts` 查看或修改这个次数。

## 从源码构建

构建需要 Linux x86_64，或者 Windows 上的 WSL2，并且要有 root 权限，这样才能保留目标根文件系统里的文件属主。需要准备：

- 容器引擎 **Podman**（推荐）或 Docker。构建脚本按 Docker 的命令行接口编写，使用 Podman 时由 `tools/fusion-podman/docker` 转接；
- 用 QEMU 用户态和 `binfmt_misc` 来运行 ARM64 程序；
- Python 3.11 或更新版本、Clang/LLVM/LLD、GCC、cmake、dtc、lz4 等，完整清单见 [docs/FUSION-DELIVERY.zh-CN.md](docs/FUSION-DELIVERY.zh-CN.md)；
- 组包时还要 Go（版本见 `installer/engine/go.mod`，编译 Windows 版安装器）和 GitHub CLI `gh`（下载 CI 编好的 macOS、Linux 版）。

```sh
git clone https://github.com/Snrat/mu300-linux-next.git
cd mu300-linux-next
ws=/srv/fusion/ws   # 专用工作区，放在 Linux 文件系统上
python3 tools/fusion-build.py plan --workspace "$ws"
sudo python3 tools/fusion-build.py build --workspace "$ws" --container-engine podman --jobs 24 --compile-only
# 主机程序：Windows 版在本机编译，macOS、Linux 版取同一源码的 CI 产物（gui-native.yml），ADB 按固定清单
python3 tools/fusion-host-set.py fetch-ci --output "$ws/cache/fusion-host-ci"
python3 tools/fusion-host-set.py build --workspace "$ws" --ci "$ws/cache/fusion-host-ci" --platform-tools "$ws/cache/platform-tools"
sudo python3 tools/fusion-build.py build --workspace "$ws" --container-engine podman --package-only
```

`--platform-tools` 目录里要预先放好 `installer/platform-tools*.json` 固定的三个 platform-tools 压缩包，工具只核对、不下载。所有下载的输入都锁定了来源地址和 SHA-256，见 [`platforms/ums9632/tools/public-inputs.lock.json`](platforms/ums9632/tools/public-inputs.lock.json)。构建只接受已经提交、工作区干净的源码。最终的通用 ZIP 和 `.sha256` 放在 `release/` 下，各阶段的日志在 `out/build-logs/`。

## 项目结构

| 路径 | 内容 |
|---|---|
| 仓库根目录 | UMS9620 平台（F50、V50、U30 Air、M3）：OpenWrt 覆盖层、设备端脚本、构建与打包工具、测试 |
| `upstream/` | UMS9620 主线内核移植：设备树、驱动、补丁 |
| `platforms/ums9632/` | UMS9632 平台（U30 Pro、F50 Pro）独有的内容：设备配置与原生驱动源码（`devices/`）、构建工具、测试和产品文档；共享源码只在仓库根目录 |
| `installer/` | 安装器：Go 引擎、命令行和 Gio 图形界面（`installer/engine`）、启动编解码器，以及 G5 退役前作为对照参考的 Python 后端（已并入本仓库，不再是子模块） |
| `desktop/` | 安装包里的电脑端部署脚本 |
| `openwrt/`、`rootfs/` | LuCI 设备面板、系统覆盖层和根文件系统构建 |
| `tools/` | 统一构建入口 `fusion-build.py`，以及设备端安装脚本 |
| `upstream/dikeckaan/` | dikeckaan 上游源码的快照，只用于对照；已移出主树，保存在标签 `reference/dikeckaan-snapshot` |
| `docs/` | 设计、交接、审查和实测记录 |

## 代码来源

Fusion 的代码主要继承自下面这些项目，各部分沿用原项目的许可。完整的来源清单，包括内核、驱动和用户空间组件，见 [CONTRIBUTORS.md](CONTRIBUTORS.md#来源项目)。

| 来源 | 继承的内容 |
|---|---|
| [dikeckaan/mu300-linux](https://github.com/dikeckaan/mu300-linux) | 原项目：主线内核移植、OpenWrt 和 Ubuntu 系统、原版安装器。是整个项目的起点 |
| [kanoqwq/mu300-linux](https://github.com/kanoqwq/mu300-linux) | MU300 维护版：U30 Air、M3、V50 适配，设备面板，桌面安装器。也就是现在的仓库根目录 |
| [kanoqwq/u30pro_openwrt](https://github.com/kanoqwq/u30pro_openwrt) | UMS9632 移植：U30 Pro、F50 Pro 的内核、AIC8800 驱动、屏幕和卡位适配 |
| [kanoqwq/openwrt-tools](https://github.com/kanoqwq/openwrt-tools) | 共享安装器（原先还有 OTA 和 Diff Studio，阶段 F 删除）。最初在 E5 项目中开发 |
| [sprd-linux-devs/e5-linux](https://github.com/sprd-linux-devs/e5-linux)（Enceka） | E5 项目：MU300 的 5.4 音频修复和通话音频流程都移植自这里 |
| 33333s/U30pro-openwrt | U30 Pro 硬件适配的原始来源（原仓库已无法访问） |
| Linux 6.18.54、OpenWrt 25.12.6、ZTE/realme 原厂内核源码 | 内核基线、用户空间，以及 Unisoc 厂商驱动的参考 |

U30 Pro 原生驱动、屏幕与硬件服务逐文件的来源和本地改动记录在 [reference.json](platforms/ums9632/devices/u30pro/reference.json) 与 [adaptations.json](platforms/ums9632/devices/u30pro/adaptations.json)。

三个主要来源的 Git 历史在提交 `d344fe53` 合并，原作者和原始提交都保留在历史中。

## 路线图

| 阶段 | 内容 | 状态 |
|---|---|---|
| R0 | 用未重构的代码做基线：完整构建、离线测试、U30 Air 实机验收 | 已完成 |
| A | 安装器并入主仓库，不再使用子模块 | 已完成 |
| B | 合并两棵平台树，消除重复代码 | 已完成 |
| C | 统一构建入口，并固定构建环境 | 已完成 |
| D | 组件化安装包：共享的根文件系统只放一份，按机型选择组件；安装包签名 | 已完成 |
| E | 第一个完整发行版 R1，作为 OTA 的起点 | 已完成 |
| F | 全量更新：签名的版本索引，设备网页在线升级和回退，便携入口从电脑升级；OpenWrt 扩展包。R2 `fusion-1.1.0` | 已完成 |
| G | 用 Rust 重写安装器：单一引擎，跨平台原生 | 设计中 |

已经确定的范围：只支持 OpenWrt，不再支持 Ubuntu 和双系统；Magisk 的 TF 部署和切换模块已经退役，改用不依赖 Magisk 的 root 切换命令。

## 文档

- [交接与当前状态](docs/FUSION-HANDOFF.zh-CN.md)、[交付与验收](docs/FUSION-DELIVERY.zh-CN.md)、[源码布局](docs/FUSION-INTEGRATED.zh-CN.md)
- 重构：[差异归类](docs/REFACTOR-RECONCILE.zh-CN.md)、[需人工判断文件的合并方案](docs/REFACTOR-F-DECISIONS.zh-CN.md)
- 安装器：[重构设计](docs/INSTALLER-REFACTOR.zh-CN.md)、[五条安装路径的功能测绘](docs/INSTALLER-FEATURE-MAP.zh-CN.md)
- UMS9632 平台：[U30 Pro 移植与验证](platforms/ums9632/docs/U30PRO-PORT.zh-CN.md)、[F50 Pro 适配](platforms/ums9632/docs/F50PRO-PORTING.zh-CN.md)、[安装器接入](platforms/ums9632/docs/U30PRO-INSTALLER-20261102.zh-CN.md)、[双卡与硬件版本](platforms/ums9632/docs/U30PRO-SIM-TOPOLOGY-20261103.zh-CN.md)、[电池历史](platforms/ums9632/docs/U30PRO-BATTERY-HISTORY.zh-CN.md)、[本地构建](platforms/ums9632/docs/UMS9632-BUILD.zh-CN.md)
- 审查：[PR 集成结果](docs/FUSION-PR-STATUS.md)、[未合入 PR 复审](docs/FUSION-PR-REVIEW.zh-CN.md)、[上游 Issue 分诊](docs/UPSTREAM-ISSUES.zh-CN.md)

## 贡献者

感谢所有为这些项目写过代码、提交过 PR、报告过问题的人。四个来源仓库全部 PR 的作者，都已以原始提交的形式记入历史。完整名单和各自的贡献见 [CONTRIBUTORS.md](CONTRIBUTORS.md)。

**作者与维护者**：[@dikeckaan](https://github.com/dikeckaan)（原项目作者）、[@kanoqwq](https://github.com/kanoqwq)（MU300 维护版、U30 Pro 平台、安装器）、[@Snrat](https://github.com/Snrat)（Fusion 集成）、[@Enceka](https://github.com/Enceka)（E5 项目）、33333s（U30 Pro 硬件适配来源）

**代码贡献者**：[@MichaelJiangg](https://github.com/MichaelJiangg)、[@liuwang97](https://github.com/liuwang97)、[@Sheldontao](https://github.com/Sheldontao)、[@f5x-safe](https://github.com/f5x-safe)、[@hanxi-p](https://github.com/hanxi-p)、[@Ximingyue200](https://github.com/Ximingyue200)、[@woyin](https://github.com/woyin)、[@Gardelll](https://github.com/Gardelll)、[@karllee830](https://github.com/karllee830)、[@LingJingMaster](https://github.com/LingJingMaster)、[@lioisme](https://github.com/lioisme)、[@oswaldxdd](https://github.com/oswaldxdd)、[@tx1ee](https://github.com/tx1ee)、[@InsulateJustf](https://github.com/InsulateJustf)、[@gonav8](https://github.com/gonav8)、[@ckls](https://github.com/ckls)、[@shangjie1998](https://github.com/shangjie1998)、[@tinyc-z](https://github.com/tinyc-z)、[@AgentFan0315](https://github.com/AgentFan0315)、[@XiaoMengXinX](https://github.com/XiaoMengXinX)、[@alal167](https://github.com/alal167)、[@dynamicfire](https://github.com/dynamicfire)、[@jizni](https://github.com/jizni)、[@lylus](https://github.com/lylus)、[@tri-dev3](https://github.com/tri-dev3)、[@ly-fv](https://github.com/ly-fv)、[@MakeBlackSheepGreat](https://github.com/MakeBlackSheepGreat)

**问题报告与致谢**：[@cyjx007](https://github.com/cyjx007)、[@Xiaol1n173](https://github.com/Xiaol1n173)、[@eamonxg](https://github.com/eamonxg)

部分提交由 Claude、Codex、ZCode (GLM) 和 github-actions[bot] 署名或共同署名。

## 许可

仓库根目录的代码使用 [MIT 许可](LICENSE)（Copyright © 2026 dikeckaan）；内核补丁修改的是 GPL-2.0 的内核代码，按 GPL-2.0 发布。合并进来的各部分沿用原项目的许可，许可文件保留在对应目录中，例如 Theengs Decoder 为 GPL-3.0-or-later，U30 Pro 原生适配为 MIT（Copyright © 2026 33333s）。
