# MU300 Fusion

把中兴（ZTE）基于紫光展锐 UMS9620、UMS9632 的随身 5G 路由器变成一台运行 OpenWrt 的小型 Linux 设备：5G/LTE 上网、Wi‑Fi 热点、USB 网络、短信、蓝牙和 SSH 都可以用，原厂 Android 保留在设备上，随时可以切回去。

Fusion 把三个原本分开维护的项目合到一起：dikeckaan 的 MU300 原项目、kanoqwq 的 MU300 维护版和 U30 Pro 移植。所有机型共用一套构建入口、一个通用安装包和同一套更新方式，安装时按机型自动选用对应的系统。

> **当前版本：`fusion-1.3.7`（2026-12-31）**，修正 Wi-Fi 芯片复位后蓝牙失灵、热点没有数据；长短信不再丢失，可以整段删除会话；U30 Pro 和 M3 Pro 可以试用热点自动休眠（默认关闭）。1.3.1 及以前的设备请用“上传系统包”或电脑端安装器升级到本版。下载见 [Releases](https://github.com/Snrat/mu300-linux-next/releases/latest)，更新内容见 [1.3.7](docs/releases/fusion-1.3.7.zh.md)、[1.3.6](docs/releases/fusion-1.3.6.zh.md)、[1.3.5](docs/releases/fusion-1.3.5.zh.md) 和 [1.3.4](docs/releases/fusion-1.3.4.zh.md) 的发布说明。
> U30 Air 和 M3 已通过实机验收；其他机型只做过离线验证，没有在实机上装过 Fusion，请不要用在需要稳定工作的设备上。

## 目录

- [支持的设备](#支持的设备)
- [功能](#功能)
- [使用前须知](#使用前须知)
- [免责声明](#免责声明)
- [安装](#安装)
- [日常使用](#日常使用)
- [更新、回退和功能拓展包](#更新回退和功能拓展包)
- [从源码构建](#从源码构建)
- [项目结构](#项目结构)
- [代码来源](#代码来源)
- [文档](#文档)
- [贡献者](#贡献者)
- [许可](#许可)

## 支持的设备

| 处理器 | 机型 | Android 型号 | 系统 | 验证情况 |
|---|---|---|---|---|
| UMS9620（紫光展锐 T760） | ZTE U30 Air | MU5352 | `mu300` | **Fusion 已实机验收**：全新安装、重装、卸载、Android 与 OpenWrt 切换、升级与回退、功能拓展包 |
| | ZTE M3 | MU5352 | `mu300` | **Fusion 已实机验收**。U30 Air 的变体，没有 NFC，按 U30 Air 安装 |
| | ZTE F50 | MU300 | `mu300` | 来源项目在旧内核上验证较完整；Fusion 只做过离线验证 |
| | ZTE V50 | MU3351 | `mu300` | 来源项目做过部分验证；Fusion 只做过离线验证 |
| UMS9632 | ZTE U30 Pro | MU5358 / MU5358D | `u30pro` | 多数改动只做过离线验证 |
| | ZTE M3 Pro | MU5358E | `u30pro` | U30 Pro 的变体，没有屏幕，按 U30 Pro 安装，主机名为 M3Pro；未验证 |
| | ZTE F50 Pro | MU3356 | `f50pro` | 只做过首轮试启动 |

所有机型都使用 **Linux 6.18.71（LTS）** 和 **OpenWrt 25.12.6**；内核 7.x 暂不提供。安装器读取 Android 上报的型号、板型和 SoC 来选择系统，不需要手动指定机型。

## 功能

- **系统**：OpenWrt 25.12.6，LuCI 网页界面（Aurora 主题）加本项目的设备面板，SSH 管理。默认管理地址 `192.168.77.1`。
- **蜂窝网络**：通过设备自带的基带上 5G/LTE，网络共享给所有连接的设备。双卡和上网卡切换、eSIM 管理（需要插入实体 eUICC 卡，用 lpac）、APN、网络锁定、短信和短信转发、AT 终端、流量管理、TTL。
- **Wi‑Fi 和 USB**：2.4 GHz / 5 GHz 热点；插到电脑上会显示为一块网卡。也可以加入别的 Wi‑Fi，分享给 USB 上的电脑（这时热点关闭）；U30 Pro、M3 Pro 和 F50 Pro 用 Wi‑Fi 中继，热点保持开着。
- **硬件**：状态看板、电池与电量历史、充电上限、指示灯、按键动作、CPU 设置、USB 设备管理和 NFC（视机型而定）。
- **蓝牙**：网页管理 BLE 和经典蓝牙设备，可作为传感器数据网关（BTHome、Theengs Decoder，经 MQTT 接入 Home Assistant），详见[蓝牙文档](docs/BLUETOOTH-GATEWAY.zh-CN.md)。
- **U30 Pro 机身屏幕**：状态与网络信息、触摸操作、电源菜单、壁纸、电池历史和 NFC 开关。
- **更新和扩展**：在设备网页在线升级、上传系统包升级或回退到上一版本；签名的功能拓展包可以在安装时导入，也可以在设备网页安装。内核内置 WireGuard、TUN、nft TPROXY 和 nft socket，默认系统不附带额外的网络应用（见 `openwrt/no-vpn-payload.py`）。
- **Android 不受影响**：Linux 装在独立分区或 TF 卡上，启动失败时会自动回到 Android。

## 使用前须知

- **Android 和 Linux 共用设备**，同一时间只能运行其中一个，重启后切换。
- **没有屏幕输出**：USB‑C 输出 HDMI 不可用，这是一台通过 SSH 或网页管理的无头设备（U30 Pro 的机身小屏除外）。
- **安装会写入启动分区和 misc 分区**。严重出错时，可能需要用 SPD/BROM 工具救砖。
- **32 GB 版本没有空闲空间**：安装器会提出缩小 userdata 来腾出空间，这会改写分区表，并可能清空 Android 数据，执行前会明确询问。走这条路之前，请先做完整备份。
- **只支持 OpenWrt**：不再提供 Ubuntu 和双系统。
- 安装前请先读下面的[免责声明](#免责声明)。

## 免责声明

- **免费发布，没有付费版**：MU300 Fusion 只在本仓库的 [Releases](https://github.com/Snrat/mu300-linux-next/releases) 免费发布，没有付费版本，也不提供收费的激活、授权、会员或刷机服务。以 MU300 Fusion 名义收费的，均与本项目无关。从其他渠道拿到的安装包，请先和 Releases 里的 `.sha256` 核对。
- **不对设备承担任何责任**：本项目按“现状”提供，不作任何明示或默示的保证。安装、升级、回退、卸载或使用本项目，都可能导致设备无法启动（变砖）、数据丢失、保修失效、基带或射频参数损坏等直接或间接的损失，作者和贡献者对此不承担任何责任。使用本项目，即表示你自行承担全部风险。
- **与厂商无关**：本项目与中兴（ZTE）、紫光展锐（Unisoc）都没有关系，也没有得到它们的认可或支持；相关商标归各自的所有者。

## 安装

### 需要准备

- 一台电脑：Windows x64、macOS（只支持 Apple 芯片）或 Linux x86_64。安装包自带安装器和 ADB，不需要另装 Python 或 platform-tools。
- 设备运行原厂 Android，已经 **root**（Magisk、KernelSU 或 APatch 均可），并且开启了 USB 调试、授权了这台电脑。

### 发布里的文件

| 文件 | 用途 |
|---|---|
| `MU300-fusion-<版本>-windows-x64.zip`、`-macos-arm64.zip`、`-linux-x64.zip` | 电脑端安装包：图形界面安装器、命令行、固定版本的 ADB 和所有机型的系统 |
| `MU300-fusion-<版本>-device-update.zip` | 系统包：不带电脑端程序，供设备网页在线升级或上传升级 |
| `fusion-extensions-bundle.zip` | 功能拓展包：签名的扩展合集，安装时或在设备网页导入 |
| `fusion-index.json`、`.sig` | 签名的版本索引，设备在线检查更新时读取 |
| `*.sha256` | 各文件的校验值 |

### 步骤

1. 下载这台电脑对应的安装包和同名的 `.sha256` 文件，先核对校验值。
2. 完整解压，用 USB 连接设备（也可以用无线 ADB）。
3. 打开安装器：
   - Windows：双击 `Fusion-Installer.exe`（图形界面），命令行用 `fusion-install.exe`；
   - macOS：`Fusion-Installer`，命令行用 `fusion-install`。程序没有经过 Apple 公证，第一次打开会被拦下：到「系统设置 → 隐私与安全性」点「仍要打开」（macOS 14 及以前也可以在访达里按住 Control 点按它、选「打开」）；
   - Linux：`Fusion-Installer`（需要 X11 或 Wayland），命令行用 `fusion-install`。当前用户要能访问 USB 设备（Android 的 udev 规则，或用 sudo）；WSL 里只能用无线 ADB。
4. 安装器读取设备身份，核对安装包的签名和组件，再为这个机型准备安装文件。分区、格式化或任何写入之前，都会先显示计划并要求确认。

图形界面按功能分区：安装、卸载、其他方式（TF 卡、独立分区、重装、临时启动）、升级、回退、续装和记录管理。命令行的常用参数（全部见 `fusion-install --help`）：

| 参数 | 作用 |
|---|---|
| `--install`、`--uninstall`、`--update`、`--rollback` | 直接进入对应操作，不显示菜单 |
| `--serial SERIAL` | 连接了多台设备时，指定要操作的那一台 |
| `--address HOST[:PORT]` | 用无线 ADB 连接设备 |
| `--resume [ID]` | 继续中断的操作 |
| `--adb PATH` | 指定要使用的 ADB（默认用安装包自带的） |
| `--extension FILE` | 安装时一起导入功能拓展包或单个扩展 |

首次安装的默认账号和密码都是 `root`，更新时会保留原有密码。

**Wi‑Fi 热点的默认值**：安装时优先导入 Android 的热点名称和密码；读不到时，使用 `机型名-MAC末四位`（机型名为 F50、V50、U30Air、M3、U30Pro、F50Pro 或 M3Pro，MAC 为 wlan0 的最后 4 位十六进制，大写）和一个 12 位随机密码。随机密码永远不是固定值，安装器会在结束时的输出（命令行）和结果页（图形界面）里显示名称和密码，请当场记下。在安装器里手动填写的名称和密码优先；重装、更新保留的原有配置不会被改动。主机名与机型名相同，所有机型的 LAN 地址都是 `192.168.77.1`。

**重装和续装**：已经有 OpenWrt 独立分区时，可以在「其他方式」里选择「重装」，它会替换该分区里的 OpenWrt 和全部设置，开始前请先导出要保留的配置。安装中途被打断时，用原设备和原安装包在「续装」里继续（命令行用 `--resume`），记录和备份在安装包目录的 `fusion-state` 里。

**从其他系统换到 Fusion**：设备上装着旧版 Fusion、上游 mu300-linux 或其他第三方移植时，安装器先确认那块空间确实属于旧系统，卸载后再按全新安装装 Fusion，旧配置不迁移。容器里还有 Ubuntu 等其他系统时要输入 ERASE，第三方移植另要输入 MIGRATE；说不清的情况会拒绝并说明原因。详见[迁移说明](docs/INSTALLER-MIGRATION.zh-CN.md)。

## 日常使用

- **管理**：浏览器打开 `http://192.168.77.1`，或者执行 `ssh root@192.168.77.1`。
- **从 OpenWrt 切回 Android**：在设备网页「系统 → 切换到 Android」里选择，或执行 `mu300-next-boot android`。
- **从 Android 进入 OpenWrt**：每次安装成功后，设备上会留下 root 命令 `/data/adb/mu300/mu300-linux`，在 Magisk、KernelSU 或 APatch 下执行 `su -c /data/adb/mu300/mu300-linux` 即可（`status` 查看两个槽，`--dry-run` 只演示不写入）。也可以在安装时选择「默认启动 OpenWrt」，或使用电脑端安装器的「临时启动」、UFI-TOOLS 面板插件（安装包里的 `extras/openwrt-system-switch-plugin.js`）。四种方式的说明见 [docs/ANDROID-LINUX-SWITCH.zh-CN.md](docs/ANDROID-LINUX-SWITCH.zh-CN.md)。
- **启动失败时的回退**：连续启动失败达到设定次数（默认 5 次）后，设备会自动回到 Android。可以用 `mu300-next-boot attempts` 查看或修改这个次数。

## 更新、回退和功能拓展包

**系统更新**在设备网页「系统 → 系统更新」：

- 打开页面时检查一次本项目 GitHub Releases 上的最新版本（可以改成镜像地址），有新版时点「下载并升级」。只安装签名正确、适合本机、比当前版本新的完整系统包。
- 不能联网时，可以上传 `-device-update.zip` 离线升级：上传后先校验，确认两次才安装，装完删除上传的文件。
- 升级保留设置、账号、自装软件包、你加的软件源和它们的公钥、改过的软件包配置文件，以及 `/etc/sysupgrade.conf` 列出的文件；装好的扩展在新系统首次开机时重新安装。旧系统保留为上一版本，可以在同一页「回退到上一版本」。
- 电脑端安装器的「升级」「回退」（命令行 `--update`、`--rollback`）经 SSH 做同样的事。设备上的命令是 `fusion-update`，说明见 [docs/FUSION-UPDATE.zh-CN.md](docs/FUSION-UPDATE.zh-CN.md)。

**功能拓展包**在设备网页「系统 → 扩展包」：可以在线安装、上传 `fusion-extensions-bundle.zip` 离线安装，也可以在电脑端安装时导入、勾选（默认不装）。同一互斥组的扩展一次只装一个，换装时会先卸载旧扩展并删除它的配置，失败时恢复。详见 [docs/EXTENSIONS.zh-CN.md](docs/EXTENSIONS.zh-CN.md)。

其中的**上网认证**（Fusion Portal）让热点上的设备先登录再上网：用账号登录，或以访客身份进入（默认 7 天，上下行各 20 Mbit/s，都可以改）；账号、限时、限速、流量额度和在线设备在「网络 → 上网认证」管理。需要 fusion-1.3.5 或更新的系统，可以和其他扩展同时安装。用法、限制和测试情况见 [docs/PORTAL-EXTENSION.zh-CN.md](docs/PORTAL-EXTENSION.zh-CN.md)。

**软件包**：系统里的软件包是从 OpenWrt 官方软件源审阅过的版本。ucode 一组暂不更新，请不要在「软件包」页单独升级 ucode（原因见 `openwrt/package-upgrades.json`）。F50、V50、U30 Air、M3 已内置 Aurora 主题作者的更新源，是否从这个源升级主题由你自己决定。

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
# 电脑端程序：Windows 版在本机编译，macOS、Linux 版取同一源码的 CI 产物（gui-native.yml），ADB 按固定清单
python3 tools/fusion-host-set.py fetch-ci --output "$ws/cache/fusion-host-ci"
python3 tools/fusion-host-set.py build --workspace "$ws" --ci "$ws/cache/fusion-host-ci" --platform-tools "$ws/cache/platform-tools"
sudo python3 tools/fusion-build.py build --workspace "$ws" --container-engine podman --package-only
```

`--platform-tools` 目录里要预先放好 `installer/platform-tools*.json` 固定的三个 platform-tools 压缩包，工具只核对、不下载。所有下载的输入都锁定了来源地址和 SHA-256，见 [`platforms/ums9632/tools/public-inputs.lock.json`](platforms/ums9632/tools/public-inputs.lock.json)；系统里的软件包升级要先登记在 [`openwrt/package-upgrades.json`](openwrt/package-upgrades.json)。构建只接受已经提交、工作区干净的源码。安装包和 `.sha256` 放在 `release/` 下，各阶段的日志在 `out/build-logs/`。签名和发布的流程见 [docs/FUSION-SIGNING.zh-CN.md](docs/FUSION-SIGNING.zh-CN.md)、[docs/FUSION-RELEASE.zh-CN.md](docs/FUSION-RELEASE.zh-CN.md)。

## 项目结构

| 路径 | 内容 |
|---|---|
| 仓库根目录 | UMS9620 平台（F50、V50、U30 Air、M3）和共享部分：构建与打包工具、测试 |
| `upstream/` | UMS9620 主线内核移植：设备树、驱动、补丁 |
| `platforms/ums9632/` | UMS9632 平台（U30 Pro、M3 Pro、F50 Pro）独有的内容：设备配置与原生驱动源码（`devices/`）、构建工具、测试和产品文档 |
| `openwrt/` | LuCI 设备面板、蓝牙等网页插件、系统覆盖层、自编软件包和根文件系统构建 |
| `rootfs/` | 设备端的系统程序（基带、热点、启动切换、更新程序 `fusion-update` 等，装在 `/opt/mu300`）和根文件系统组装 |
| `installer/` | 安装器：Go 引擎、命令行和 Gio 图形界面（`installer/engine`）、启动镜像编解码器；Python 后端的签名和索引模块仍供构建与发布工具使用，`installer/conformance` 是安装行为的一致性测试 |
| `desktop/` | 安装包里的电脑端部署脚本 |
| `tools/` | 统一构建入口 `fusion-build.py`、签名与发布工具 `fusion-release.py`，以及设备端安装脚本 |
| `docs/` | 设计说明、发布说明、审查和实测记录 |

dikeckaan 上游源码的快照只用于对照，已移出主树，保存在标签 `reference/dikeckaan-snapshot`。

## 代码来源

Fusion 的代码主要继承自下面这些项目，各部分沿用原项目的许可。完整的来源清单，包括内核、驱动和用户空间组件，见 [CONTRIBUTORS.md](CONTRIBUTORS.md#来源项目)。

| 来源 | 继承的内容 |
|---|---|
| [dikeckaan/mu300-linux](https://github.com/dikeckaan/mu300-linux) | 原项目：主线内核移植、OpenWrt 和 Ubuntu 系统、原版安装器。是整个项目的起点 |
| [kanoqwq/mu300-linux](https://github.com/kanoqwq/mu300-linux) | MU300 维护版：U30 Air、M3、V50 适配，设备面板，桌面安装器。也就是现在的仓库根目录 |
| [kanoqwq/u30pro_openwrt](https://github.com/kanoqwq/u30pro_openwrt) | UMS9632 移植：U30 Pro、F50 Pro 的内核、AIC8800 驱动、屏幕和卡位适配 |
| [kanoqwq/openwrt-tools](https://github.com/kanoqwq/openwrt-tools) | 共享安装器的来源，最初在 E5 项目中开发；Fusion 的 Go 安装器以它的行为为基准重写 |
| [sprd-linux-devs/e5-linux](https://github.com/sprd-linux-devs/e5-linux)（Enceka） | E5 项目：MU300 的 5.4 音频修复和通话音频流程都移植自这里 |
| 33333s/U30pro-openwrt | U30 Pro 硬件适配的原始来源（原仓库已无法访问） |
| Linux 6.18.71、OpenWrt 25.12.6、ZTE/realme 原厂内核源码 | 内核基线、用户空间，以及 Unisoc 厂商驱动的参考 |

U30 Pro 原生驱动、屏幕与硬件服务逐文件的来源和本地改动记录在 [reference.json](platforms/ums9632/devices/u30pro/reference.json) 与 [adaptations.json](platforms/ums9632/devices/u30pro/adaptations.json)。三个主要来源的 Git 历史在提交 `d344fe53` 合并，原作者和原始提交都保留在历史中；之后与上游的同步和取舍记录在 [docs/UPSTREAM-LEDGER.zh-CN.md](docs/UPSTREAM-LEDGER.zh-CN.md)。

## 文档

- 发布：[fusion-1.3.7 发布说明](docs/releases/fusion-1.3.7.zh.md)、[fusion-1.3.6 发布说明](docs/releases/fusion-1.3.6.zh.md)、[fusion-1.3.5 发布说明](docs/releases/fusion-1.3.5.zh.md)、[fusion-1.3.4 发布说明](docs/releases/fusion-1.3.4.zh.md)、[fusion-1.3.3 发布说明](docs/releases/fusion-1.3.3.zh.md)、[fusion-1.3.2 发布说明](docs/releases/fusion-1.3.2.zh.md)、[fusion-1.3.1 发布说明](docs/releases/fusion-1.3.1.zh.md)、[fusion-1.3.0 发布说明](docs/releases/fusion-1.3.0.zh.md)、[fusion-1.2.1 发布说明](docs/releases/fusion-1.2.1.zh.md)、[fusion-1.2.0 发布说明](docs/releases/fusion-1.2.0.zh.md)、[签名](docs/FUSION-SIGNING.zh-CN.md)、[发布流程](docs/FUSION-RELEASE.zh-CN.md)、[1.2.0 的回归与实机记录](docs/G5-REGRESSION.zh-CN.md)
- 使用：[Android 与 OpenWrt 切换](docs/ANDROID-LINUX-SWITCH.zh-CN.md)、[系统更新](docs/FUSION-UPDATE.zh-CN.md)、[功能拓展包](docs/EXTENSIONS.zh-CN.md)、[上网认证](docs/PORTAL-EXTENSION.zh-CN.md)、[从其他系统迁移](docs/INSTALLER-MIGRATION.zh-CN.md)、[eSIM](docs/EUICC.zh-CN.md)、[蓝牙](docs/BLUETOOTH-GATEWAY.zh-CN.md)、[按键](docs/BUTTON-ACTIONS.zh-CN.md)、[流量管理](docs/TRAFFIC-MANAGEMENT.zh-CN.md)
- 构建与交付：[交付与验收](docs/FUSION-DELIVERY.zh-CN.md)、[源码布局](docs/FUSION-INTEGRATED.zh-CN.md)、[本地构建](docs/LOCAL-BUILD.zh-CN.md)
- 安装器：[接口约定](docs/INSTALLER-CONTRACT.zh-CN.md)、[五条安装路径的功能测绘](docs/INSTALLER-FEATURE-MAP.zh-CN.md)
- UMS9632 平台：[U30 Pro 移植与验证](platforms/ums9632/docs/U30PRO-PORT.zh-CN.md)、[F50 Pro 适配](platforms/ums9632/docs/F50PRO-PORTING.zh-CN.md)、[安装器接入](platforms/ums9632/docs/U30PRO-INSTALLER-20261102.zh-CN.md)、[双卡与硬件版本](platforms/ums9632/docs/U30PRO-SIM-TOPOLOGY-20261103.zh-CN.md)、[电池历史](platforms/ums9632/docs/U30PRO-BATTERY-HISTORY.zh-CN.md)、[本地构建](platforms/ums9632/docs/UMS9632-BUILD.zh-CN.md)
- 审查：[PR 集成结果](docs/FUSION-PR-STATUS.md)、[未合入 PR 复审](docs/FUSION-PR-REVIEW.zh-CN.md)、[上游 Issue 分诊](docs/UPSTREAM-ISSUES.zh-CN.md)、[上游同步台账](docs/UPSTREAM-LEDGER.zh-CN.md)

## 贡献者

感谢所有为这些项目写过代码、提交过 PR、报告过问题的人。四个来源仓库全部 PR 的作者，都已以原始提交的形式记入历史。完整名单和各自的贡献见 [CONTRIBUTORS.md](CONTRIBUTORS.md)。

**作者与维护者**：[@dikeckaan](https://github.com/dikeckaan)（原项目作者）、[@kanoqwq](https://github.com/kanoqwq)（MU300 维护版、U30 Pro 平台、安装器）、[@Snrat](https://github.com/Snrat)（Fusion 集成）、[@Enceka](https://github.com/Enceka)（E5 项目）、33333s（U30 Pro 硬件适配来源）

**代码贡献者**：[@MichaelJiangg](https://github.com/MichaelJiangg)、[@liuwang97](https://github.com/liuwang97)、[@Sheldontao](https://github.com/Sheldontao)、[@f5x-safe](https://github.com/f5x-safe)、[@hanxi-p](https://github.com/hanxi-p)、[@Ximingyue200](https://github.com/Ximingyue200)、[@woyin](https://github.com/woyin)、[@Gardelll](https://github.com/Gardelll)、[@karllee830](https://github.com/karllee830)、[@LingJingMaster](https://github.com/LingJingMaster)、[@lioisme](https://github.com/lioisme)、[@oswaldxdd](https://github.com/oswaldxdd)、[@tx1ee](https://github.com/tx1ee)、[@InsulateJustf](https://github.com/InsulateJustf)、[@gonav8](https://github.com/gonav8)、[@ckls](https://github.com/ckls)、[@shangjie1998](https://github.com/shangjie1998)、[@tinyc-z](https://github.com/tinyc-z)、[@AgentFan0315](https://github.com/AgentFan0315)、[@XiaoMengXinX](https://github.com/XiaoMengXinX)、[@alal167](https://github.com/alal167)、[@dynamicfire](https://github.com/dynamicfire)、[@jizni](https://github.com/jizni)、[@lylus](https://github.com/lylus)、[@tri-dev3](https://github.com/tri-dev3)、[@ly-fv](https://github.com/ly-fv)、[@MakeBlackSheepGreat](https://github.com/MakeBlackSheepGreat)

**问题报告与致谢**：[@cyjx007](https://github.com/cyjx007)、[@Xiaol1n173](https://github.com/Xiaol1n173)、[@eamonxg](https://github.com/eamonxg)

部分提交由 Claude、Codex、ZCode (GLM) 和 github-actions[bot] 署名或共同署名。

## 许可

仓库根目录的代码使用 [MIT 许可](LICENSE)（Copyright © 2026 dikeckaan；Copyright © 2026 kanoqwq；Copyright © 2026 Enceka；Copyright © 2026 Snrat，MU300 Fusion）；内核补丁修改的是 GPL-2.0 的内核代码，按 GPL-2.0 发布。合并进来的各部分沿用原项目的许可，许可文件保留在对应目录中，例如安装器为 [MIT](installer/LICENSE)（Copyright © 2026 Enceka、dikeckaan、minikano／kanoqwq），Theengs Decoder 为 GPL-3.0-or-later，U30 Pro 原生适配为 MIT（Copyright © 2026 33333s）。
