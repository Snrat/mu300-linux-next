# MU300 Fusion 项目交接

记录日期为 2026-11-29。项目仓库为 [Snrat/mu300-linux-next](https://github.com/Snrat/mu300-linux-next)，可见性为私有。当前版本名为 `fusion-0.1.0-preview.4`。

## 当前状态

- 已实际编译 Linux 6.18.54 的两套板级内核。MU300 记录为 207 个模块，U30 Pro 与 F50 Pro 共用的内核记录为 255 个。构建时核对 Image、配置、模块架构与 vermagic。
- OpenWrt 用户空间固定为 25.12.6 `armsr/armv8`，已在 ARM64 Podman 环境运行并验证基础依赖。定制 LPAC 和 Pro 的 Wi‑Fi APK 已编译，Pro 根文件系统已完成组装。发行用的内层 ZIP 仍需逐款通过发布前验证。
- 便携安装器已通过模拟组包、ADB 选型和内层 SHA-256 校验。Windows 和 macOS 的启动分支在 Linux 上模拟验证。Windows、macOS、各型号真机的首次安装及回退尚待实测。
- 最近一次全量构建在 Pro 发布前测试因工作区绝对路径超过 UNIX 套接字长度上限而停止。U30 Pro 和 F50 Pro 夹具现在以相对地址创建套接字，仍检查真实的 socket 类型。构建状态以工作区中最新日志和 `release/` 的产物为准。
- Fedora 用户命名空间不能创建私有测试块设备节点。依赖该权限的 Pro 维护启动用例会报告环境跳过。普通文件和模拟 ADB 的保护、续装和分区流程可独立验证。
- 截至本次交接检查，通用可刷 ZIP 尚未生成。模拟包只能验证安装流程。拿到真实 ZIP 及同名 `.sha256` 并核验后，再安排实机。

## 代码、历史和更新范围

| 位置或分支 | 职责 |
| --- | --- |
| `main` | Fusion 集成树、项目文档和可复现构建入口 |
| `installer/` | 安装器源码，历史由原 `installer-source` 分支（openwrt-tools）合并而来；Pro 侧经 `platforms/u30pro/installer` 符号链接访问 |
| 根目录与 `upstream/` | UMS9620 板级驱动、根文件系统、TF 和独立分区安装 |
| `platforms/u30pro/` | UMS9632 的内核、两款 Pro 板型、显示和卡位适配 |
| `upstream/dikeckaan/` | dikeckaan 上游源码快照与原版安装入口，包括 Python/Tk 界面和各平台脚本 |
| `tools/fusion-build.py` | 统一构建、组包入口与型号计划 |
| `tools/fusion-bundle.py`、`tools/fusion-install.py` | 外层通用 ZIP 生成、验证、设备识别和启动所选安装器 |

三棵源树在 Git 提交 `d344fe53` 汇合，保留原作者、提交信息和父提交。已审核的 30 个 PR 逐项记录在[集成表](FUSION-PR-STATUS.md)。其中有默认构建已接入的改动，也有保存在源树、仍待实机或专项验证的改动。USB #341/#355、DDR #454 等项目以表中范围为准。各源树与第三方程序沿用其原有许可文件。

安装器已并入 `installer/`，原 `installer-source` 分支的 93 个提交是 `main` 历史的一部分，不再需要子模块。安装器改动和用到它的固件改动一起提交。已编译固件、设备备份、Android 私有暂存文件、现场日志、网络配置和凭证保存在工作区之外或 Git 忽略目录。

## 交付包和机型

| 外层包选中的内层载荷 | 目标机型 | 运行内核 |
| --- | --- | --- |
| `mu300` | MU300 系列，包括 U30 Air、经对应标识识别的 M3、F50、V50 | `6.18.54` |
| `u30pro` | U30 Pro / MU5358 系列（UMS9632） | `6.18.54-u30pro-p1` |
| `f50pro` | F50 Pro / MU3356（UMS9632） | `6.18.54-u30pro-p1` |

同一个外层 ZIP 包含上述三个内层包。便携版用 Python 3.11 或更新版本和本机的 ADB，选择匹配 Android 型号、板型和 SoC 的载荷，并绑定设备序列号。Windows 使用 `Start-Fusion.cmd`，macOS 和 Linux 使用 `python3 Fusion-Install.py`。桌面入口可以直接运行源码。OpenWrt 固件和设备内维护工具仍按 ARM64 构建。便携版提供命令行界面，安装原生 GUI 的选项另见[构建说明](FUSION-DELIVERY.zh-CN.md)。

外层清单 `fusion-bundle.json` 格式为 1，核对内层包的大小、SHA-256、源码提交、型号和版本。内层 `desktop/manifest.json` 格式为 3，带通用内核、ramdisk、根文件系统和对应校验清单。Android 启动模板、基带与 Wi‑Fi 供应商文件由安装器先从目标设备提取并验证，启动镜像随后在设备事务中组装。Pro 保留其原生启动容器和板型规则。细节见[载荷规范](FUSION-PAYLOAD.md)。

这版以全新安装或重装建立升级基线。已有 OpenWrt 独立分区可以选择重装，重装会替换 OpenWrt 文件系统及配置。旧版到这版的 OTA 留待可刷基线建立后验收。基础镜像的构建会检查可选 VPN 引擎，Passwall2、OpenClash 等作为独立扩展管理。Wi‑Fi 兼容逻辑随板级源码保留，实际 SAE 互操作性以机型测试为准。

## 复现构建

在 Linux x86_64 上准备 Podman 或 Docker、Python 3.11+、C/C++ 与 Clang/LLVM、CMake、归档工具、LZ4、设备树工具及内核构建依赖。Python 测试需要 Pillow 和 lz4。ARM64 QEMU 用户态与 `binfmt_misc` 用于在 x86_64 构建机上执行目标版 `apk`、`uci`、`ucode` 和 BusyBox。Linux 构建进程需能保持目标文件系统的 UID/GID。使用已有的容器缓存和绑定到同一工作区的已校验输入。

```sh
git clone https://github.com/Snrat/mu300-linux-next.git
cd mu300-linux-next
fusion_workspace="$PWD/out/fusion-build-workspace"
python3 tools/fusion-build.py plan --workspace "$fusion_workspace"
sudo python3 tools/fusion-build.py build --workspace "$fusion_workspace" --container-engine podman --jobs 7 --portable
```

采用两阶段构建时，对同一源码提交、工作区和容器引擎先传 `--compile-only`，再传 `--package-only --portable`。分阶段工具会核对源码提交和编译记录。详细依赖、输入目录及原生构建选项见[交付说明](FUSION-DELIVERY.zh-CN.md)。

- 当前本机使用 Fedora x86_64。普通 Codex 进程无法通过 sudo 提权时，由用户级 systemd 启动 rootless Podman，使用完整的 subordinate UID/GID 映射与私有 `binfmt_misc`，并让绑定挂载保留原有 SELinux 标签。构建工具用本地 Python 3.13 虚拟环境，Pillow 与 lz4 可在其中加载。
- 任务状态保存在根目录和 Pro 子树的 `out/build-state/latest.json`，每阶段日志在对应 `out/build-logs/`。本机当前构建的服务名为 `mu300-fusion-portable-build.service`。只有取得已校验的新内层包才会生成外层 ZIP。失败后先读具体阶段日志，保留原有缓存与失败暂存；处理后再走同一入口。
- 完整便携 ZIP 的默认位置为 `release/MU300-fusion-0.1.0-preview.4-universal-portable.zip`，外层 `.sha256` 在同一目录。三款内层包位于根目录和 Pro 子树的 `release/`。校验成功的真实输出才进入实机测试清单。

## 首次上机、重装和回退

1. 核对外层 ZIP 的 SHA-256，完整解压。用 USB 把原厂 Android 连接到安装电脑，确认 ADB 已授权，安装流程能获得该设备正常提供的 root。电脑使用独立上网连接时，刷机期间可保留诊断会话。
2. 备份当前 OpenWrt 配置、扩展设置和设备当前状态。先运行 `python3 Fusion-Install.py --extract-only`，Windows 可用 `Start-Fusion.cmd --extract-only`。多台设备时传入 `--serial`。在已选出的目录运行 `OpenWrt-Installer.py --check --no-pause`，核对型号、内核和包完整性。
3. 按机型验证可恢复的首次安装。优先在支持 TF 的配置上验证可替换 TF 卡。使用内置空间时核对磁盘、目标范围和分区计划，先看现有空闲区，遇到需要格式化 Android 数据的方案应停止并重新核对。安装器应在任何分区或格式化前完成设备文件提取与校验。
4. 已有 OpenWrt 独立分区时，使用安装器的重装入口并核对显示的分区与容量。首次启动记录 `uname -r`、Wi‑Fi、USB 网络、SIM1/SIM2、热切换和下次启动卡的持久行为。按 U30 Air、M3、F50/V50、U30 Pro、F50 Pro 分别登记实测机型。
5. 安装中断时保留原 ZIP、原设备、原事务和安装备份，以安装器显示的 `--resume --transaction` 续装。错机、错槽、Android 构建变动或分区边界改变应中止。遇到未确认的部分写入，以原事务和回读作为恢复依据。
6. 验证 Android 原槽能启动和数据仍可访问。在当前机型支持的范围内分别验证手动切回 Android、Linux 冷启动和连续启动失败的回退。USB 两个插头方向、5 GHz/DFS、Wi‑Fi 加密和双卡掉网恢复分别记录结果。
7. 每台设备记录源码提交、ZIP 校验和、机型与 SoC、Android 槽位、安装类型、结果和是否顺利回退。删除公开报告中的设备序列号、账号及网络详情。

首次启动的网络默认值（离线测试覆盖脚本逻辑，真机上仍需逐项核对）：所有机型 LAN 为 `192.168.77.1/24`；主机名等于机型名（F50、V50、U30Air、M3、U30Pro、F50Pro、M3Pro）；热点默认导入 Android 的名称和密码，读不到时为 `机型名-wlan0 MAC 末四位（大写）` 加 12 位随机密码，安装器结束时显示该密码，不存在固定密码。每台设备请记录首次启动后的 SSID 与 `hostname`，M3 还需确认 `/etc/mu300/device-model` 为 `m3`。M3 Pro（MU5358E）目前与 U30 Pro 不作区分，设备端尚无写入者。

相关资料还有[整合结构](FUSION-INTEGRATED.zh-CN.md)、[离线测试和构建依赖](FUSION-DELIVERY.zh-CN.md)及[源码集成记录](FUSION-PR-STATUS.md)。
