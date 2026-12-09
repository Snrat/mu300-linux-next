# MU300 Fusion 项目交接

记录日期为 2026-12-02。项目仓库为 [Snrat/mu300-linux-next](https://github.com/Snrat/mu300-linux-next)，可见性为公开（早先的记录写成私有，有误）。当前版本为 `fusion-1.1.0`（R2，2026-12-02 在 U30 Air 验收并发布到 GitHub Releases）；上一版是 `fusion-1.0.0`（R1），R1 之前的构建都叫 `fusion-0.1.0-preview.4`。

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
| `installer/` | 安装器源码，历史由原 `installer-source` 分支（openwrt-tools）合并而来；Pro 侧经 `platforms/ums9632/installer` 符号链接访问 |
| 根目录与 `upstream/` | UMS9620 板级驱动、根文件系统、TF 和独立分区安装 |
| `platforms/ums9632/` | UMS9632 的内核、两款 Pro 板型、显示和卡位适配 |
| `upstream/dikeckaan/`（已移出主树） | dikeckaan 上游源码快照与原版安装入口，包括 Python/Tk 界面和各平台脚本；保存在标签 `reference/dikeckaan-snapshot` |
| `tools/fusion-build.py` | 统一构建、组包入口与型号计划 |
| `tools/fusion-bundle.py`、`tools/fusion-install.py` | 外层通用 ZIP 生成、验证、设备识别和启动所选安装器 |

三棵源树在 Git 提交 `d344fe53` 汇合，保留原作者、提交信息和父提交。已审核的 30 个 PR 逐项记录在[集成表](FUSION-PR-STATUS.md)。其中有默认构建已接入的改动，也有保存在源树、仍待实机或专项验证的改动。USB #341/#355、DDR #454 等项目以表中范围为准。各源树与第三方程序沿用其原有许可文件。

安装器已并入 `installer/`，原 `installer-source` 分支的 93 个提交是 `main` 历史的一部分，不再需要子模块。安装器改动和用到它的固件改动一起提交。已编译固件、设备备份、Android 私有暂存文件、现场日志、网络配置和凭证保存在工作区之外或 Git 忽略目录。

## 交付包和机型

| 外层包选中的内层载荷 | 目标机型 | 运行内核 |
| --- | --- | --- |
| `mu300` | MU300 系列，包括 U30 Air、经对应标识识别的 M3、F50、V50 | `6.18.67` |
| `u30pro` | U30 Pro / MU5358 系列（UMS9632） | `6.18.67-u30pro-p1` |
| `f50pro` | F50 Pro / MU3356（UMS9632） | `6.18.67-u30pro-p1` |

同一个外层 ZIP 包含上述三个内层包。便携版用 Python 3.11 或更新版本和本机的 ADB，选择匹配 Android 型号、板型和 SoC 的载荷，并绑定设备序列号。Windows 使用 `Start-Fusion.cmd`，macOS 和 Linux 使用 `python3 Fusion-Install.py`。桌面入口可以直接运行源码。OpenWrt 固件和设备内维护工具仍按 ARM64 构建。便携版提供命令行界面，安装原生 GUI 的选项另见[构建说明](FUSION-DELIVERY.zh-CN.md)。

外层清单 `fusion-bundle.json` 格式为 1，核对内层包的大小、SHA-256、源码提交、型号和版本。内层 `desktop/manifest.json` 格式为 3，带通用内核、ramdisk、根文件系统和对应校验清单。Android 启动模板、基带与 Wi‑Fi 供应商文件由安装器先从目标设备提取并验证，启动镜像随后在设备事务中组装。Pro 保留其原生启动容器和板型规则。细节见[载荷规范](FUSION-PAYLOAD.md)。

已有 OpenWrt 独立分区可以选择重装，重装会替换 OpenWrt 文件系统及配置。从 1.0.0 起，用签名的完整发行包升级：设备网页“系统 → 系统更新”在线升级，或者用便携入口 `--update` 从电脑升级；设置、账号和自装软件包保留，旧系统可以回退，见[设备端全量更新](FUSION-UPDATE.zh-CN.md)。基础镜像的构建会检查可选 VPN 引擎；PassWall2、OpenClash 作为签名扩展包单独发布，在设备网页“系统 → 扩展包”安装，见[扩展包设计](EXTENSIONS.zh-CN.md)。Wi‑Fi 兼容逻辑随板级源码保留，实际 SAE 互操作性以机型测试为准。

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
- 完整便携 ZIP 的默认位置为 `release/MU300-fusion-<版本>-universal-portable.zip`（R1 为 `fusion-1.0.0`），外层 `.sha256` 在同一目录。三款内层包位于根目录和 Pro 子树的 `release/`。校验成功的真实输出才进入实机测试清单。

## 首次上机、重装和回退

1. 核对外层 ZIP 的 SHA-256，完整解压。用 USB 把原厂 Android 连接到安装电脑，确认 ADB 已授权，安装流程能获得该设备正常提供的 root。电脑使用独立上网连接时，刷机期间可保留诊断会话。
2. 备份当前 OpenWrt 配置、扩展设置和设备当前状态。先运行 `python3 Fusion-Install.py --extract-only`，Windows 可用 `Start-Fusion.cmd --extract-only`。多台设备时传入 `--serial`。在已选出的目录运行 `OpenWrt-Installer.py --check --no-pause`，核对型号、内核和包完整性。
3. 按机型验证可恢复的首次安装。优先在支持 TF 的配置上验证可替换 TF 卡。使用内置空间时核对磁盘、目标范围和分区计划，先看现有空闲区，遇到需要格式化 Android 数据的方案应停止并重新核对。安装器应在任何分区或格式化前完成设备文件提取与校验。
4. 已有 OpenWrt 独立分区时，使用安装器的重装入口并核对显示的分区与容量。首次启动记录 `uname -r`、Wi‑Fi、USB 网络、SIM1/SIM2、热切换和下次启动卡的持久行为。按 U30 Air、M3、F50/V50、U30 Pro、F50 Pro 分别登记实测机型。
5. 安装中断时保留原 ZIP、原设备、原事务和安装备份，以安装器显示的 `--resume --transaction` 续装。错机、错槽、Android 构建变动或分区边界改变应中止。遇到未确认的部分写入，以原事务和回读作为恢复依据。
6. 验证 Android 原槽能启动和数据仍可访问。在当前机型支持的范围内分别验证手动切回 Android、Linux 冷启动和连续启动失败的回退。USB 两个插头方向、5 GHz/DFS、Wi‑Fi 加密和双卡掉网恢复分别记录结果。
7. 每台设备记录源码提交、ZIP 校验和、机型与 SoC、Android 槽位、安装类型、结果和是否顺利回退。删除公开报告中的设备序列号、账号及网络详情。

首次启动的网络默认值（离线测试覆盖脚本逻辑，真机上仍需逐项核对）：所有机型 LAN 为 `192.168.77.1/24`；主机名等于机型名（F50、V50、U30Air、M3、U30Pro、F50Pro、M3Pro）；热点默认导入 Android 的名称和密码，读不到时为 `机型名-wlan0 MAC 末四位（大写）` 加 12 位随机密码，安装器结束时显示该密码，不存在固定密码。每台设备请记录首次启动后的 SSID 与 `hostname`，M3 还需确认 `/etc/mu300/device-model` 为 `m3`。M3 Pro（MU5358E）目前与 U30 Pro 不作区分，设备端尚无写入者。

## U30 Air 实机基线（R0）

| 项 | R0.1 | R0.2 |
| --- | --- | --- |
| 源码 | `15477a42`，安装器 `24fd42f6` | `2d9405be`，安装器 `7de7a41e` |
| 外层 ZIP SHA-256 | `6e8bab230df73e9872938dc951161b58eb175e167b32826e00753ef781f11083` | `c0089e0bb21b4aec647e52301691e199328205a656aec8775f473d52969891b7` |
| 机型 | U30 Air，UMS9620，Android 13 `U30AirV1.0.0B33`，Android 在 a 槽，Linux 在 b 槽 | 同左 |
| 安装 | Windows 便携版命令行，经无线 ADB（5555）。独立内置分区，用 GPT 中原旧 OpenWrt 占用的 4.00 GiB 未分配空间，不缩小、不格式化 userdata | 同一设备、同一包入口，选“重装独立分区”，只清空已有的 4.00 GiB OpenWrt 分区 |
| 结果 | 安装和校验成功，首次启动停在 procd 的 ubus 阶段，见下 | 安装和校验成功。写入后从 Android 核对：`/`、`/lib`、`/opt` 及厂商目录为 755，`/run` 为空。首次启动 24 s 开放 SSH，首启检查全部通过，见下 |

外层 ZIP 文件名均为 `MU300-fusion-0.1.0-preview.4-universal-portable.zip`。

### R0.1 首次启动停止

- 现象：电脑经 USB 拿到预启动阶段的临时地址，ping 通，但所有 TCP 端口关闭，DNS 不响应，串口无登录。
- 证据：早期记录器写入 boot_b 的日志显示，procd 在 2.48 s 输出 `- ubus -` 后再无进展；391 s 时只剩预启动阶段的进程，没有 ubusd。从 Android 挂载分区，`/`、`/lib`、`/lib/firmware`、`/opt`、`/opt/mu300` 及 `/opt/mu300/android` 下的目录均为 0700。
- 根因（已确认）：通用载荷在 `umask 077` 下建立私有的设备文件暂存目录（0700），`mu300-vendor-from-device.sh` 再用 `cp -a "$STAGE/." "$R/"` 合并。暂存目录本身和其中 0700 的 `lib/`、`opt/` 的权限因此覆盖到了 rootfs。ubusd 以 `ubus` 用户运行，无法加载 C 库，procd 一直等待 ubus，后续服务全部没有启动。只有 Fusion 的通用载荷路径会这样，原版的直接安装路径不经过暂存目录。
- 验证：从 Android 把这些目录恢复为 0755，经安装器“临时启动 OpenWrt”，同一镜像 15 s 内开放 SSH。离线用旧脚本复现出 0700 的根目录，新脚本保持 0755。
- 修复：`8b8c758f`，安装器 `7de7a41e`。合并时只复制暂存目录里的条目，拒绝其他用户无法进入的暂存目录；暂存树改用直接安装时的 umask，暂存目录本身仍为 0700。
- 同时发现：Podman 构建把 `run/.containerenv` 和 `run/secrets` 打进了 rootfs，由 `2d9405be` 修正。`15477a42` 改动读取接口后，通用载荷测试的替身没有跟上，10 个用例报错，由 `03eeef99` 修正。

### R0.1 手工恢复目录权限后的首次启动检查

这些结果来自手工修正过的 R0.1，不能代替修复后版本的验收。

| 项 | 结果 |
| --- | --- |
| 系统 | Linux 6.18.54，OpenWrt 25.12.6 |
| 默认值 | 时区 Asia/Singapore，LuCI `zh_cn`，LAN `192.168.77.1`，Wi‑Fi 国家 CN |
| 主机名 | `mu300`。统一为机型名的改动在重构分支，尚未进入 `main` |
| 热点 | 已导入 Android 热点名称和密码，5 GHz 36 信道 VHT80、WPA2。未用客户端连接测试 |
| USB 网络 | NCM，电脑经 DHCP 取得地址。USB 与 RJ45 的默认路由跃点相同，Windows 仍走 RJ45 |
| 蜂窝 | 卡 1 就绪但只有紧急注册，这张卡没有数据业务。新安装默认用卡 1 上网，这是设计行为。经仪表盘 `data_sim_set` 切到卡 2 后，5G SA 双栈拨号成功，外网 ping 和 DNS 正常 |
| 调制解调器 | AT 代理 nr1、nr2、nr4、nr5、nr6 就绪。`modem_control` 以 uid 1000 运行，同样依赖上面的目录权限 |
| 电池 | 电量计 100% Full，充电器在线 |
| NFC | 已启用，标签内容为 Wi‑Fi 信息 |
| 启动确认 | `mu300-post` 标记本次启动成功，b 槽重新设为 6 次尝试 |
| 回退 | 首次启动未确认成功时，强制断电后的下一次开机回到 Android |
| LED | 接 USB 供电时常亮，电源灯、5G 数据灯和 5 GHz Wi‑Fi 灯亮。这是设计行为：外部供电时保持显示，拔电后按 `LED_TIMEOUT`（U30 Air 默认 60 秒）熄灭，按键唤醒。用户确认实物常亮 |
| 按键 | 功能键双击切 Wi‑Fi 频段，长按为默认动作（开关热点），电源键双击无动作。可在设备管理中把任一可配置动作设为切上网卡（`data-switch`） |

### R0.2 首次启动检查

| 项 | 结果 |
| --- | --- |
| 系统 | Linux 6.18.54，OpenWrt 25.12.6，镜像 `mu300-fusion-0.1.0-preview.4-r20261129.122626-g2d9405be-sd89655fa` |
| 启动 | ubusd 运行，uci-defaults 全部完成；未运行的服务与 R0.1 相同，均为一次性服务 |
| 默认值 | 时区 Asia/Singapore，LuCI `zh_cn`，LAN `192.168.77.1`，Wi‑Fi 国家 CN，WPA2，热点名称和密码从 Android 导入；主机名仍为 `mu300` |
| 蜂窝 | AT 代理 6 个就绪。新安装默认卡 1；经 `data_sim_set` 切到卡 2 后 9 s 拨号成功，外网 ping 与 DNS 正常 |
| 按键 | 电源键双击设为切上网卡，实测两个方向均可切换，从按下到新卡拨号成功约 30 s。双击窗口为 250 ms，按慢会被当成两次单击 |
| 电池、NFC | 100% Full；NFC 已启用 |
| 启动确认 | 开机 1 分钟内完成，b 槽重新设为 6 次尝试 |
| 手动切回 Android | 在 OpenWrt 执行 `mu300-next-boot android` 后重启，33 s 内 Android 从 a 槽启动完成，无线 ADB 可用。先在手工恢复权限的 R0.1 上验证，后在 R0.2 上复测（37 s） |
| 自动回退 | R0.1 首次启动未确认成功时，强制断电后的下一次开机回到 Android。默认 Linux 模式下连续 5 次失败后回退的路径未实测，需要在启动过程中连续断电 |

### R0.3：Wi‑Fi 固件监管域

| 项 | 结果 |
| --- | --- |
| 包 | 源码 `72fe85d5`，外层 ZIP SHA-256 `4804f3a492f92a3906371d823b3f10c445d6a1a886887295fe5ed7f6683095f3`，经 R0.2 的手动切回 Android 后用重装入口安装 |
| 监管域 | 10.34 s 的 CN 通知仍因 WCN 下电而失败；芯片 11.46 s 上电，13.51 s 日志 `sc2355_open_fw: regulatory domain CN restored`。AP 在 36 信道 VHT80 正常启用 |
| 默认按键 | 未作任何设置，电源键双击即为切上网卡 |
| 其余 | 卡 2 拨号 9 s，外网正常；启动确认完成；日志无回溯或崩溃（含 `5de34a1e` 的蓝牙修正） |
| 手动切回 Android | 在 R0.2 上执行 `mu300-next-boot android` 后重启，37 s 内 Android 从 a 槽启动完成 |

### R0.4、R0.5：DDR/CP 调频与合并测试

按“多项改动一次构建、一次上机”的方式，R0.5 一轮验证了 DDR 调频、WireGuard、机型主机名和此前的修复。

| 项 | 结果 |
| --- | --- |
| 包 | R0.4：`9e27961a`，SHA-256 `34c708a36d2456a49040ae39050b9cf68d78aa3f39362fd80455334da3c5243e`。R0.5：`36722043`，SHA-256 `aba33d0c1c8a06d9068f71332da6e0eb376018a744d70d4e0666691c9f175d0d`。均经手动切回 Android 后重装 |
| DDR 调频 | 启动时 pm_sys 报告 DFS 关、DDR 在 1866 MHz；`sprd_ddr_dvfs` 打开自动调频，7 档 384–1866 MHz，调速器 `sprd-governor`。无数据连接时空闲降到 533 MHz（R0.4）；卡 2 数据连接后空闲在 1536 MHz，内存负载时升到 1866 MHz，结束后回到 1536 MHz（R0.5）。数据连接维持 1536 MHz 是推断，与 liuwang97 在 U30 Air 上记录的 533/1536 MHz 一致 |
| CP 调频 | `sprd_cp_dvfs` 的 `dvfs_pscp`、`dvfs_phycp` 正常探测；日志无 smsg 报错 |
| 功耗 | 未测量：插 USB 且充满时电量计电流为 0，需拔电后在设备上记录电流 |
| 主机名 | `U30Air`，LuCI 状态栏显示机型名 |
| WireGuard | `wireguard-tools` v1.0.20260223 和 LuCI 协议文件在 mu300 镜像中；临时创建 `wg` 接口、生成密钥、设置监听端口成功，内核 WireGuard 正常，测试接口已删除。U30 Pro、F50 Pro 镜像实际未带，见 B1 的问题 1 |
| 其余 | Wi‑Fi 固件监管域在上电后恢复为 CN，AP 启用；电源键双击默认切卡；卡 2 拨号 9 s，外网和 DNS 正常；启动确认完成，ubusd 运行，日志无回溯 |

### R0.1 启动日志中的报错

| 报错 | 结论 |
| --- | --- |
| `extra-modules` 找不到 `sprd_soc_thm`、`thermal-generic-adc`、`sprd_cpu_cooling`、`sprd_gpu_cooling` | 5.4 厂商内核的模块名，加载列表两套内核共用。6.18 由内置 `sprd_thermal_r5p0` 和 `mu300_thermal.ko` 提供 `soc-thmzone`（70/85/110 °C，step_wise），三组 CPU 频率与 GPU 降温设备均已绑定。只是日志噪声 |
| 找不到 `zte_sar`、`zte_card_holder_det`、`sc27xx-vibra`、`snd-aloop` | 主线树没有移植。U30 Air 未焊 SAR 传感器；卡托检测、振动马达没有主线驱动；主线配置没有开启 `CONFIG_SND`，虚拟声卡无法加载 |
| 找不到 `sprd_cp_dvfs`、`sprd_ddr_dvfs` | 已确认 6.18 的根目录构建没有编译任何调频模块，DDR 一直在 1866 MHz。由 `2b7bb4bc`（smsg_recv 超时返回值）和 `9e27961a`（接入 dikeckaan 的 `sprd_dvfs`）修正，R0.4/R0.5 实机确认，见下 |
| `sprd-wlan` 的 `CMD_DOWNLOAD_INI` 未知错误、`CMD_POWER_SAVE` 参数错误 | 原厂 Android 内核日志相同，见 `U30AIR-SIPA-WIFI-20261027` |
| `sc2355_reg_notify failed to set regdomain!` | 已确认的时序缺口。`mac80211.sh` 在射频配置时执行 `iw reg set CN`，此时 AP 接口未起，WCN 芯片已下电，固件命令失败；芯片随后上电，hostapd 设置相同国家码不再触发通知，本次启动固件未收到 CN。驱动打开固件后的国家码重发只覆盖 SDIO/SIPC，不含 U30 Air 的 PCIe。主机侧 cfg80211 和 hostapd 仍按 CN 限制。原版 OpenWrt 发行版时序相同，不是 Fusion 引入。由 `72fe85d5` 修正，R0.3 实机确认，见下 |
| `sprd-pcie ... reinit fail`、`Phy link never came up` | 每次 WCN 上电第一次链路训练超时，驱动约 0.2 秒后重试，随后 Gen1 x1 链路建立，Wi‑Fi 正常 |
| `of_irq_parse_pci: failed with rc=-22` | 无害，WCN 使用 MSI，见 `WIFI-R4-AUDIT-20261010` |
| `unisoc-bluetooth` 的 `ConnectionResetError`、`BrokenPipeError` | 已确认的代码缺陷，只影响日志：请求方先断开时，回写和关闭各抛一次异常。守护进程未退出。由 `5de34a1e` 修正 |
| `iwinfo` 显示 Tx-Power 0 dBm | 驱动没有实现发射功率查询，不代表实际功率 |

## U30 Air 实机测试：重构分支 B1

B1 是阶段 A（安装器并入）、阶段 B（两棵平台树合并）和扩展包的第一次合并上机，与 R0.5 同一台 U30 Air。

| 项 | 结果 |
| --- | --- |
| 包 | `refactor/b-extensions` 的 `c97edfc4`，外层 ZIP SHA-256 `39637d585ea3fa54011c222ef588e4de40f1da8b1ebef0e186b7db15f01fe713`。扩展包 PassWall2 26.11.23-2（`d8f4377b9ebe591ce221fd5e1baff0cba6ebe3415f155a2cb2a29f80fd4cfbe3`），OpenClash 0.48.002-1（`a8f171a639384aab31e208edb8ac2162c702dd351a346f1269778340afc59a5a`） |
| 安装 | 在 R0.5 上执行 `mu300-next-boot android` 后重启，55 s 无线 ADB 可用。`--reinstall-part` 加两个 `--extension`，互斥组 `proxy` 选 PassWall2，只清空 4.00 GiB 的 OpenWrt 分区，启动链两槽相同未写入，140 s 完成 |
| 首次开机 | 25 s 开放 SSH；`mu300-ext` 自动安装 PassWall2 的 33 个包，`pending/` 清空，`last-install.json` 记为 installed |

### 扩展包

| 项 | 结果 |
| --- | --- |
| PassWall2 | LuCI 基本设置、节点列表均为 200，界面中文；Xray 26.11.9、ChinaDNS-NG 2025.08.09、Geoview 0.2.9 可运行，geo 数据在位；按上游默认未启用 |
| 互斥 | PassWall2 在时，`mu300-ext check`、`install` OpenClash 都退出 1，提示先 `mu300-ext remove passwall2`，系统不变 |
| 卸载 PassWall2 | 删除的 33 个包与扩展记录一致，没有新增；world 去掉 33 个按校验和钉住的条目，余下 169 条不变。`/etc/config/passwall2` 保留，这是 OpenWrt 对改过的配置文件的处理 |
| OpenClash | 29 个新包，不改已有包；LuCI 运行状态、插件设置、配置管理均为 200；Ruby 3.4.13 可解析 YAML。mihomo 1.19.34 以 direct 模式单独运行，经它的 HTTP 和 SOCKS5（HTTPS）请求均为 200；未启用时防火墙只有 fw4，dnsmasq 未改 |
| 重启 | OpenClash 保留，开机钩子不重复安装；卡 2 选择保留 |
| 卸载 OpenClash | 254 个包和 169 条 world 与 B1 镜像出厂的软件包数据库逐项相同；`/etc/openclash` 已删除 |
| 内核 | `CONFIG_NFT_TPROXY`、`CONFIG_NFT_SOCKET`、`CONFIG_TUN` 内置；`socket transparent` 与 `tproxy` 规则可创建，测试表已删除 |

### R0.5 项复查

| 项 | 结果 |
| --- | --- |
| 默认值 | 主机名 `U30Air`；时区 Asia/Singapore，LuCI `zh_cn`，Wi‑Fi 国家 CN；热点沿用 Android 的名称和密码 |
| 蜂窝 | 新装默认卡 1；`data_sim_set` 切到卡 2 用时 3 s，外网 ping 27 ms，DNS 正常，重启后保持 |
| 按键 | 电源键双击（未作设置）：卡 2 到卡 1 约 6 s 完成切换（卡 1 无数据业务），再双击回到卡 2，10 s 拨号成功；日志无 `Button action failed` |
| 其余 | WireGuard 接口可建；DDR 调频 7 档，数据连接时 1536 MHz；监管域上电后恢复为 CN；flowtable 含 `sipa_eth8`、`usb0`、`wlan0`；启动确认完成；日志无回溯 |

### 与 R0 的差异

- 载荷：三款内层包都新增 `desktop/extension.py`、删除 `payload/locale.sh`。安装器和启动链脚本的变化分别来自 `a5fd1156`（安装器并入）、`271eaa4b`、`decc1781`（Magisk 模块退役）、`c65ff6ee`（默认时区、语言和国家码）、`5472b41d`（导入 Android 热点）、`f453f170`（放入扩展包）。
- mu300 内核：配置和 211 个模块的哈希不变。Image 只差 28 字节，即版本串（`#7` 变为 `#8` 和构建时间）及 GNU build-id：这次构建重新链接了没有改动的内核。Pro 内核未变。
- 根文件系统（相对 R0.5，三款都没有权限或属主变化）：新增 `mu300-ext`、开机钩子 `mu300-extensions` 和两个 ucode 模块（mu300 镜像另有 `/usr/bin/mu300-ext` 链接）。改动的 7 个运行时文件来自阶段 B 合并：`mobile-data`、`modem-log-drain`、`mu300-charge-mode`、`mu300-keys`、`mu300-modemd`、`mu300-usb`、`device-usb`。逐行核对后，Pro 逻辑都在 `IS_U30PRO` 或 `mu300-device` 判断之后，U30 Air 的路径不变；`device-usb` 状态多 5 个字段，U30 Air 上为空值或 0；`mu300-charge-mode` 的 `-L` 保持 U30 Air 原有的充电 LED 刷新，脚本在其他机型上第 7 行退出。
- 相对 R0.2 的其余差异就是 R0.3 至 R0.5 已验收的改动。

### B1 发现的问题

1. 已确认的构建缺陷：U30 Pro、F50 Pro 镜像没有 WireGuard。`platforms/ums9632/tools/u30pro-package.py` 的软件包清单从 `44ba4868` 起含 `wireguard-tools`、`luci-proto-wireguard`，但 Pro 的预备根目录（工作区里每个产品一份：`package-work/u30pro-release/root`、`package-work/f50pro-release/root`）在加入前建立，R0.5 和 B1 都沿用了它们，`dependencies` 没有重跑。其状态文件只记录基础 rootfs 的 SHA-256，不记录软件包清单；Pro 发布检查也不核对已装软件包。
2. 已确认的兼容缺口：扩展包按 U30 Air 镜像收集闭包，配方却声明 ums9620 和 ums9632。PassWall2 build 2 对 B1 的 u30pro rootfs 模拟失败，缺 `coreutils`（Pro 不装 `coreutils-stty`）和 `resolveip`（问题 1）。拒绝发生在模拟阶段，系统不变。
3. 未实测：仅充电开机（合并后 `mu300-keys -L` 的路径）、拔电功耗、默认 Linux 模式连续 5 次失败的回退，以及全部 Pro 硬件。
4. 待办（用户决定，2026-11-30）：Pro 的 `stty` 暂不统一。问题 2 只给 Pro 的软件包清单补了空的 `coreutils` 基础包；mu300 镜像另有 `coreutils-stty`，它以 alternatives 优先级 300 接管 `/bin/stty`，Pro 装上后 AT 通道设置（`mu300-at`、`mu300-atd`、`mobile-data` 的 `stty raw -echo`）会从 BusyBox 版换成 GNU 版。等有 U30 Pro 或 F50 Pro 实机时，再把 `coreutils-stty` 加入 Pro 清单并实测 AT 通道。

### B2：Pro 镜像修复（离线验证）

B2 只修 B1 的问题 1、2，没有上机；U30 Air 部分与 B1 相同，Pro 部分只有离线检查。

| 项 | 结果 |
| --- | --- |
| 包 | `refactor/b-extensions` 的 `457f411f`，外层 ZIP SHA-256 `7b3bc6ec642ece14ced8b6dd766544ed4d949b994d930e6dae830384eb57165e`。B1 的外层 ZIP 不覆盖，B2 在 `release/b2-457f411f/` |
| 问题 1 | `e0616c90`：`dependencies` 在预备根目录旁写 `dependencies.json`（基础 rootfs、执行 apk 的镜像、`PACKAGES`）；构建在编译内核前、`sources`、`package` 中核对，记录缺失或不同即停止并要求显式 `rebuild-root`；发布检查要求 `PACKAGES` 全部安装并在 world 中。在构建机上先后拦下两个旧根目录（无记录；`packages added: coreutils`），根目录未被改动；u30pro、f50pro 分别显式重建 |
| 问题 2 | `457f411f`：Pro 清单补空的 `coreutils` 基础包（见待办 4）；`tools/build-extension.py` 按 `etc/mu300/release.json` 的 profile 把每个镜像显式对应到平台，配方声明的平台都要有镜像（`--check-rootfs`），否则在取源码前停止；包在每个镜像上都只用自带 APK 模拟安装 |
| Pro 镜像 | U30 Pro、F50 Pro 各 256 个软件包，含 `wireguard-tools`、`luci-proto-wireguard`、`resolveip`、`coreutils`，有 `/usr/bin/wg`；没有 `coreutils-stty`，`/bin/stty` 仍指向 BusyBox。Pro 内核配置的 `WIREGUARD`、`NFT_TPROXY`、`NFT_SOCKET`、`TUN` 为内置 |
| 扩展包 | 以 B2 的 mu300 镜像决定闭包、u30pro 和 f50pro 镜像检查，重建出的 PassWall2 26.11.23-2、OpenClash 0.48.002-1 与现有包逐字节相同；真实 apk 模拟在三个镜像上都通过 |
| 与 B1 的差异 | mu300：版本标识、`model-name.sh`（C locale 修正，B1 之后合入）和重新链接的内核版本串。Pro：新增 24 个 WireGuard 相关文件和 `resolveip`，删除 `etc/config/wireless`（见问题 5），`model-name.sh` 同上 |
| 测试 | Pro 套件 1605 个用例，失败集合与改动前相同（26 个环境相关）；扩展构建、安装器扩展、桌面和 `mu300-ext` 套件通过 |

5. 已确认的缺陷（B2 对比时发现）：R0.2、R0.5、B1 的 U30 Pro、F50 Pro 镜像都带 `/etc/config/wireless`，热点名称和密码是最初 Pro 移植写死的固定值。R0.2 构建时源码仍会写这个文件；`84cbf81b` 删除后，沿用的预备根目录仍保留它，构建中的 uci-defaults 只改了其中几个选项。`openwrt-wifi-config` 遇到非空的该文件就不再生成热点，所以这些 Pro 镜像首次开机会用固定密码，而不是导入的 Android 热点或随机密码。这些 Pro 镜像都没有装到实机上。B2 的根目录重新建立，不含该文件；Pro 发布检查现在拒绝带 `etc/config/wireless` 的根目录。
6. 未解决的设计问题：沿用的预备根目录会保留旧源码写入、现已不再生成的文件。依赖记录只覆盖软件包清单，问题 5 只为这一个文件加了检查；是否改为每次发布都从官方基础 rootfs 重建，留到阶段 C 的统一构建入口决定。

### B3 至 B7：第三批合并与两项决定（B7 上机）

B3 至 B6 只构建、没有上机（U30 Air 在重装前断开过 USB）。B7 包含它们的全部改动，见[调和记录](REFACTOR-RECONCILE.zh-CN.md) 6.6 至 6.10，与 B1 同一台 U30 Air。

| 项 | 结果 |
| --- | --- |
| 包 | `refactor/b-extensions` 的 `486b4362`，外层 ZIP SHA-256 `bdf425822aa90fbbee865e56afaf99c63cb7beb15815a4ddd0f427e6451276bf`，在 `release/b7-486b4362/` |
| 与 B6 的差异 | mu300：新增 `mu300/battery-view.js`、`view/mu300/battery-u30pro.js`，改动 `mu300dash`、`data-sim`、`product-form`、菜单、ACL、`battery.js`、`sim.js`，其余为版本标识和重新链接的内核。Pro：新增 `mu300-v50-card-pair`（0755）和同样两个电量页文件，改动 `mu300-physical-sim`、`mu300-v50-sim`、`v50-card.sh`、`mu300dash`、`data-sim`、菜单、ACL、`battery.js`、`sim.js`。三款都没有权限或属主变化 |
| 安装 | 在 B1 上执行 `mu300-next-boot android` 后重启，37 s 无线 ADB 可用。`--reinstall-part` 只清空 `mmcblk0p76`（`mu300root`，8388608 个扇区，即 4.00 GiB），Android 的 `userdata` 是另一个分区；启动链两槽相同未写入，129 s 完成。重启后 35 s 开放 SSH |
| 对照方法 | 重装前在 B1 上运行同一份检查脚本，B7 上再运行一次，逐项比较 |
| 双卡与外网 | 重装后恢复默认卡 1（卡 1 无数据业务）；切到卡 2 后 IPv4、运营商 IPv6 /64、DNS 正常。结束时卡 2 上网、卡 1 射频关闭（`/etc/mu300/sim-radio` 为 `0 1`），与重装前相同 |
| 流量记账 | 下载 1 MB 后 `sipa_eth8` 计数与账本一致，计入卡 2（slot 1） |
| 本次改动 | `physical_sim_get`、`v50_sim_get` 和 `sim_get` 的 `physical` 都是 `supported: false`；只有 `/run/unisoc-battery-history/present`，菜单只出现原有的电量项；`history` 正常，充电时 `mw` 为正。看板多出 Pro 合入的 `high_rail`，在 U30 Air 上为 `supported: false` |
| 与 B1 相同 | 数据开关关后再开，WAN 恢复；热点关后再开；频段 5 GHz → 2.4 GHz（HT20）→ 5 GHz（VHT80）；NFC；USB 角色（只读）；按键设置（电源键双击切卡、功能键双击切频段）；`full_once` 热插拔后恢复；短信转发的电量状态；`mu300-sysd` 运行；CPU 电压 3 个电压域；日志只有 B1 已有的 `sprd-wlan`、PCIe 报错，没有回溯 |

B7 的问题和未测项：

1. 网络侧，未证实：1.1.1.1 和 114.114.114.114 的 ICMP、HTTP 都不通，223.5.5.5、8.8.8.8、1.0.0.1 和域名访问正常，traceroute 到 1.1.1.1 能经过运营商前三跳。这次拨号的运营商地址段是 100.75.x，B1 那次是 100.143.x（当时到 1.1.1.1 的延迟 225 ms，路径不同）。B1 到 B7 没有改动防火墙或路由，判断与镜像无关。
2. **物理检查（2026-12-01 18:44–18:52 补测，设备仍是 B7）**：B8 到 B13 的 MU300 镜像与 B7 只差版本标识和重新链接的内核，没有重装。结果来自设备日志和状态，灯色由测试者目视确认。
   - 功能键双击两次：热点重启两次（18:45:56、18:46:06 AP-ENABLED），最后回到 5 GHz、36 信道、VHT80。设备的日志缓冲区被内核 sipa/WCN 消息刷得很快，第一次双击的日志已被覆盖，起始标记也不在了；之后改为在设备上用 `logread -f` 持续写文件。
   - 电源键双击两次：18:46:17 WAN 断开切到卡 1（卡 1 只能注册紧急服务，11 s 内没有拨上），18:46:29 再双击切回卡 2，18:46:39 重新上线（9 s）。日志没有 `Button action failed`。卡 1 期间网络灯不是白色或蓝色：按原厂规则，无服务为红，已注册无数据为灭。
   - 拔掉 USB 22 s 再插回：Type-C 断开、`usb0` 下线，插回后充电芯片识别 1500 mA 输入并开始充电，USB 网络恢复；电池 100% 由“已充满”转为补电（+248 mA），电池灯为充电动画；`/run/mu300-charge.json` 前后不变（未设充电上限，不接管）。
   - 长按电源键关机后再开机：启动标识变化（新的一次启动），约 35 s 内卡 2 拨号成功（`boot-timeline` 的 `dial-addr-ok` t=35.22），热点 5 GHz VHT80，外网和 DNS 正常，`mu300-sysd` 运行，日志无回溯。
3. 未实测：V50、U30 Pro、F50 Pro 没有实机，方案 A 和电量页分流在这些机型上只有离线验证。

### B8：Pro 发布检查按组去重（离线）

B8（`b29fea21`，外层 ZIP SHA-256 `2c111531f484a8141dcccbcc782985b86ad972d91c04985db45d9ac0eb4e7501`，在 `release/b8-b29fea21/`）只改构建工具：`test-u30pro-native.sh` 和 `u30pro_boot_adapter.py` 只读源码，一次构建只跑一遍；`test-u30pro-root.py` 读各产品的预备根，每个产品都跑（见 Pro 的 `docs/LOCAL-BUILD.zh-CN.md`）。

| 项 | 结果 |
| --- | --- |
| 用时 | 第一个产品：源码检查 405 s、启动适配 2 s、根目录检查 338 s，共 755 s；第二个产品日志写明沿用源码检查的记录，只跑根目录检查 333 s，共 343 s。编译从 B7 的 26 min 降到 19 min |
| 与 B7 的差异 | 三款镜像只差版本标识（`image-version`、`release.json`、OTA `current.json`）、mu300 的 `apk.log` 和重新链接的内核，没有文件增删或权限变化；不需要再上机 |
| 剩余的大头 | 每个产品的 `test-u30pro-root.py` 约 5.5 min，第一个产品的源码检查约 6.8 min，都是串行运行 |

### B9：Pro 发布检查并行（离线）

B9（`311ffeec`，外层 ZIP SHA-256 `d1eb5958dc82c36ad9acddf4a02f29e7031d28d57fac89b01b7bab6d39d15b7e`，在 `release/b9-311ffeec/`）只改构建工具：`test-u30pro-native.sh` 的 59 项检查由 `tools/parallel-checks.py` 同时运行（默认 8 项）；`test-u30pro-root.py` 在目标 Python 下的单元测试分 8 个容器同时运行（原来一个容器约 200 s）；根目录检查不再重复源码检查已跑的屏幕、面板和 NFC 测试，只保留读预备根的 `u30pro_screen_bandwidth`。

| 项 | 结果 |
| --- | --- |
| 用时 | 源码检查 405 s → 88 s（最慢的一项 `native-celld` 69 s），根目录检查约 335 s → 86 s。两款 Pro 产品合计 18.3 min → 4.7 min，编译阶段 19 min → 5.5 min（B7 为 26 min） |
| 与 B8 的差异 | 三款镜像只差版本标识、mu300 的 `apk.log` 和重新链接的内核，没有文件增删或权限变化；不需要再上机 |
| 测量方法 | 在构建锁下（`build-release.py run`）给根目录检查的每次子进程调用计时，找到最慢的是目标 Python 下的单元测试 |

### B10、B11：阶段 C 删除 Pro 副本（离线）

Pro 代码改从仓库根读共享文件，并删除了 2212 个与根目录相同的副本、3 份旧构建脚本和符号链接（详见[调和记录](REFACTOR-RECONCILE.zh-CN.md) 第 7 节）。B11（`316db775`，外层 ZIP SHA-256 `b7618eb60fd479dcde3696e654b7c5bf159e3a1fcfc33ddc1b75a805c2f791c9`，在 `release/b11-316db775/`）的三款根文件系统与 B9 只差版本标识，不需要上机。

### B12：统一构建入口（离线）

B12（`357657aa`，外层 ZIP SHA-256 `26ac8a7be71e43513fb0a5543f42a6b89d3fb34d197d1e035958b72d49ca9616`，在 `release/b12-357657aa/`）由仓库根唯一的 `tools/build-release.py` 编译和打包三款产品，根文件系统与 B11 只差版本标识，不需要上机。构建命令和布局的变化见[调和记录](REFACTOR-RECONCILE.zh-CN.md) 7.4。

### B13：阶段 C 收尾（离线）

B13（`5f0a24b7`，外层 ZIP SHA-256 `d0e1f9e8be00f8706db35fdf0151d2d06766418b177bdaf734141e9dc9180c7a`，在 `release/b13-5f0a24b7/`）
包含 C5：剩余的同名文件合并、按产品分场景的共享测试、合并后的文档。三款根文件系统与 B12 只差版本标识，
不需要上机。Pro 目录里仍与根目录同名的文件只剩按平台保留的几类，见[调和记录](REFACTOR-RECONCILE.zh-CN.md) 7.6。

### B14–B16：阶段 D 的离线构建

- B14（`504e6cb5`）：平台目录改名 `platforms/ums9632`，三款根文件系统与 B13 只差版本标识。
- B15（`5b10b5f1`）：一个 `desktop/`，根文件系统只差标识，安装器文件有预期的改动。
- B16（`41814c06`，通用包 81.7 MB，SHA-256 `258c0f67fb027841d1a2dc1b5b63864ec9aed5bbdbcfe5fd22ec0df4dd1a9835`）：规范 tar 和通用包 format 2，未签名。
- 这三版没有单独上机，由签名的 B17 一并上机，见下节。设计和验证见[调和记录](REFACTOR-RECONCILE.zh-CN.md)第 8 节和[签名说明](FUSION-SIGNING.zh-CN.md)。

### B17：签名通用包上机（D5，2026-12-01）

B17 比 B16 只多了 Windows 上的签名工具 `tools/fusion-sign.py` 和列入仓库的发布公钥。与 B7 同一台 U30 Air，用同一份检查脚本。

| 项 | 结果 |
| --- | --- |
| 包 | `refactor/b-extensions` 的 `1affdb12`。WSL 构建出未签名通用包后，经维护者同意，在 Windows 上用发布密钥 `mu300-fusion` 签名：`release/b17-1affdb12-signed/MU300-fusion-0.1.0-preview.4-universal-portable.zip`，81.8 MB，SHA-256 `2ee131e3bbb171fe718bc8a97465f7980c97cf1d656bfcdcb085d6c455e2c2de`。Windows 的 `ssh-keygen -Y verify` 校验通过（用的是一行不带 `valid-after` 的临时列表；仓库列表的格式问题见 R1 一节） |
| 签名和组装 | 便携入口 `Fusion-Install.py` 和后端的 `package` 命令都显示签名者 `mu300-fusion`，按设备型号拼出 MU300 安装目录。两条路径拼出的 `mu300-openwrt.tar.gz` 逐字节相同（SHA-256 `1db11c7d…`） |
| 卸载 | 第一次（20:41）：后端找不到 `boot-linux.img`，误要求清空 Android 数据，驱动脚本拒绝，没有写设备。合并修复 `bc72dc6d` 后重做（22:06–22:09，约 3.5 min）：计划不再要求清空数据；删除 `mu300root`，把 4 GiB 并回 Android 数据分区（20.35 GB → 24.65 GB）并扩容加密的 f2fs，数据保留（已用 3.76 GB 不变，开机设置仍为已完成）；两个槽位的启动分区恢复为原厂镜像，验证启动状态 green。设备自动重启两次，驱动脚本自动重连。卸载前备份了 B7 和 B17 的 `/etc` |
| 全新安装 | CLI 安装器 `--part` 在没有空闲分区空间时要格式化 userdata、清空 Android，回答 no 取消，没有写入（见问题 3）。改用后端的在线缩容安装：第一次在计划阶段因“root 未验证”停止，没有写入（见问题 2）；修复 `9634bd68` 后按同一计划执行（22:20–22:25，约 5 min）：Android 运行中在线缩容到 20.35 GB，正常重启一次，写入 OpenWrt，重启后经 SSH 校验文件系统 4 GiB；热点从 Android 导入。这也是图形界面读取 64 MiB 原厂 boot（`2f9c02c6`）的第一次实机验证 |
| 全新安装后的检查 | 2342 个系统文件与安装包逐个相同；整套检查各节返回码与重装那轮相同，卡 2 拨号（100.79.x 和 IPv6 /64）、DNS、流量记账、热点、NFC 等一致，满电时不接管充电，日志报错种类相同 |
| 重装 | 在 B7 上执行 `mu300-next-boot android` 后，用拼好的目录 `--reinstall-part` 重装：只清空 `mmcblk0p76`（`mu300root`，4.00 GiB），启动链两槽相同、未写入，124 s 完成，热点从 Android 导入。D2 合并后的 `desktop/installer.py` 在 MU300 上走通 |
| 系统文件 | `/bin`、`/sbin`、`/lib`、`/usr`、`/opt`、`/www` 下，设备上的 2342 个普通文件与安装包逐个 SHA-256 相同。修改时间都是提交时间 1796127328（D3a 的规范 tar）。设备上多出的 380 个文件是安装时从 Android 导入的固件和运行库：`/lib/firmware` 6 个，`/opt/mu300/android` 374 个 |
| 整套检查 | 各节返回码与 B7 相同。重装后数据卡回到卡 1，切到卡 2 后拿到 IPv4（100.79.x）和运营商 IPv6 /64，DNS 正常；下载 1 MB 计入卡 2（slot 1）。以下各项与 B7 相同：数据开关关后再开、热点关后再开、5 GHz 与 2.4 GHz 切换、NFC、USB 角色、按键设置、短信转发电量、`mu300-sysd`、CPU 电压。日志只有 B7 已有的 `sprd-wlan`、PCIe 报错，没有回溯 |
| 与 B7 的差异 | 只有 `/run/mu300-charge.json` 的 `owned`：B7 为 `true`，B17 为 `false`。B7 检查时电量 27%、正在充电，`full_once` 有效；这次电量 100%、状态 Full，`charge.uc` 在满电时清除 `full_once`，所以不接管。属预期行为 |

B17 的问题和未测项：

1. **卸载**（已修，`bc72dc6d`，阶段 D 之前就有）：后端卸载 format 3 的包时需要 `boot-linux.img`，而且把“文件不存在”误判为要清空 Android 数据。修复后按安装的做法，用包内的启动组件和当前槽位的原厂 boot 生成卸载镜像；包文件缺失或被改动一律报错停止，不再提议格式化。
2. **图形界面的在线缩容安装**（已修，`9634bd68`，以前就有）：`check_generic_storage()` 重新建立 ADB 连接后没有重新验证 root，读取 64 MiB 原厂 boot 被拒绝。所以图形界面用在线缩容安装 format 3 的包从来没有走通过。
3. CLI 安装器没有在线缩容：设备上没有空闲分区空间时，`--part` 只能格式化 userdata。这是现有设计，安装器会明确提示并要求输入 yes；要保留数据就用图形界面或后端。
4. 卸载后 Android 上还留着安装时放的切换命令 `/data/adb/mu300/mu300-linux`，它会报告“未安装 Linux”并拒绝切换；早期的 Magisk 模块 `mu300_linux_switch` 也还在。两者都不影响使用，没有清理。
5. 1.1.1.1 仍然不通，与 B7 相同（网络侧）。
6. 只验证了 Python 后端和便携入口。电脑端原生安装器和 OpenWrt-Tools.apk 要用新后端重建后才能读 format 2 和签名，放在阶段 E。V50、U30 Pro、F50 Pro 没有实机，只有离线验证。

### R1：fusion-1.0.0 上机验收（阶段 E，2026-12-02）

| 项 | 结果 |
| --- | --- |
| 包 | `refactor/b-extensions` 的 `97a7d641`，构建 B19。签名版 `release/b19-97a7d641-signed/MU300-fusion-1.0.0-universal-portable.zip`，82.4 MB，SHA-256 `e26480541c8f65a6b1be3ee381163836f305ba46eaf967b66c97a7ffc30097cf`；未签名的原包在 `release/b19-97a7d641/`（SHA-256 `e80d0886…`）。经维护者同意，用发布密钥 `mu300-fusion` 签名 |
| 签名校验 | 用仓库的 `installer/backend/fusion-signers`：Windows 的 `ssh-keygen`（9.5p2）、Git 的 `ssh-keygen`（10.2p1）和包内校验器都显示签名者 `mu300-fusion`；包里带的签名者列表与仓库相同 |
| 与 B17 的差异 | 三款根文件系统只差版本标识（`image-version`、`release.json`，Pro 的 OTA `current.json`）和 MU300 的 `apk.log`；内层包只差标识、清单哈希和 MU300 重新链接的内核启动组件。通用包多了 `fusion_driver.py` 和 `installer/` 下的后端（81 个文件） |
| 卸载（`Fusion-Install.py --uninstall`） | 从 B17 卸载，00:01–00:05，约 3.5 min。计划：删除 `mmcblk0p76`，数据分区 18.95 → 22.95 GiB，`wipe=false`，输入 yes 后执行；设备自动重启两次，入口自动重连无线 ADB。之后验证启动状态 green，开机设置仍为已完成，`/data` 已用 3.98 GiB（前一晚 3.59 GiB，增加的是 Android 自身的数据），两槽启动分区都是原厂镜像 |
| 全新安装（`--install`） | 00:05–00:11，约 5.5 min。计划：Android 运行中在线缩容 22.95 → 18.95 GiB，新建 4 GiB OpenWrt 分区，`wipe=false`；Android 正常重启一次，写入并校验后，入口询问是否立即重启进 OpenWrt，回答 yes 由后端执行重启，再经 SSH 校验 4 GiB。热点从 Android 导入 |
| 系统文件 | 全新安装后和重装后各比对一次：2342 个系统文件与安装包逐个 SHA-256 相同，多出的 380 个是安装时从 Android 导入的固件和运行库 |
| 整套检查 | 各节返回码与 B17 的全新安装那轮相同：卡 2 拨号（IPv4 100.79.x 和运营商 IPv6 /64）、DNS、流量记账、热点、NFC、按键设置、`mu300-sysd`；满电时不接管充电；日志报错种类相同、没有回溯。检查时到 Cloudflare `2606:4700:4700::1111` 的 IPv6 ping 不通，几分钟后再测通了，阿里、Google 的 IPv6 也通，属网络侧的偶发 |
| 重装（菜单“其他”进入命令行安装器，选 4） | 只清空 OpenWrt 分区，启动链两槽相同未写入，约 2.5 min |
| Android 与 OpenWrt 切换 | OpenWrt 上 `mu300-next-boot android` 后重启，58 s 进入 Android；Android 上 `su -c /data/adb/mu300/mu300-linux`（先 `--dry-run`）切回，27 s 后 OpenWrt 的 SSH 可用 |
| 发行身份 | 设备上 `image-version` 为 `mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7`，`release.json` 的源码提交为 `97a7d641` |
| 扩展包 | 按 R1 镜像重新构建，放在构建机 `/srv/fusion/ext-ws/release/extensions-r1/`：OpenClash `openclash-0.48.002-1`（SHA-256 `a8f171a6…`）、PassWall2 `passwall2-26.11.23-2`（`d8f4377b…`），都通过三款 R1 根文件系统的依赖检查。没有上机安装 |

R1 过程中发现并已修复的问题：

1. **签名者列表的格式**（`97a7d641`）：`fusion-signers` 的选项用空格分隔，`ssh-keygen` 读不了（报 invalid key），文档里的手动验证因此不能用；包内的校验器却接受。B17 当时是用一行不带 `valid-after` 的临时列表验证的，没有发现。签名本身不受影响。现在选项写成一个逗号分隔的字段，校验器也按 `ssh-keygen` 的规则解析。B18（`92d1c304`）因此作废，没有发布。
2. **便携版只能格式化安装**（E2，`92d1c304`）：CLI 安装器在 userdata 加密时只能格式化 Android。便携包现在带上后端，菜单第 1、2 项保留数据安装和卸载。

R1 的未测项：

1. V50、U30 Pro、F50 Pro 没有实机，后端的保留数据安装和卸载在这些机型上只有离线覆盖。
2. 电脑端原生安装器和 OpenWrt-Tools.apk 不在 R1 内，由阶段 G 取代。
3. GitHub 上 main 的 Tests 工作流：Ubuntu、Windows 通过；macOS 两次排队 15 分钟没有分到运行器就被取消，没有执行任何步骤，待重跑。

### R2：fusion-1.1.0 上机验收和发布（阶段 F，2026-12-02）

| 项 | 结果 |
| --- | --- |
| 包 | `refactor/b-extensions` 的 `2751b2ed`，构建 B24。签名通用包 `MU300-fusion-1.1.0-universal-portable.zip`，84,046,754 字节，SHA-256 `34179f9d0d05d49760df0cb58df8b36d8986caac83365c50927a10655b032e72`；版本索引 `fusion-index.json`（`5c00d7db…`，签名 `f58be653…`）。构建机 `/srv/fusion/t-ext/release/r2-2751b2ed/` |
| 签名 | 通用包、版本索引、扩展包和扩展索引都经维护者逐次同意，用发布密钥 `mu300-fusion`（`SHA256:79gukGbu…`）签名；仓库工具、OpenSSH 的 `ssh-keygen` 和设备端校验器都验证通过 |
| 发布 | GitHub Release `fusion-1.1.0`（最新版），带说明的标签指向 `2751b2ed`；Release `extensions`（不是最新版）：扩展索引 `a7a2c41c…`、PassWall2 26.11.23-3（`df157bc3…`）、OpenClash 0.48.002-1（`6e350d1b…`）。GitHub 记录的资产摘要与签名文件一致 |
| 最后一轮（U30 Air） | 用 R1 便携包的命令行重装 1.0.0（364 s，只清空 `mu300root`），准备用户状态：主机名、时区、指示灯亮度、R1 的 PassWall2 包和一处配置、htop、标记文件、数据卡 SIM2。然后依次：① 便携入口 `--update` 到 R2：所有 `etc/config` 与升级前相同，htop 联网重装，PassWall2 从扩展索引重装（33/33），旧 OTA 插件和 `/etc/unisoc-ota` 已清理，系统文件比对和整套检查（27 节）与上一轮相同；② 网页升级到只用于测试的 1.1.1-test（rpcd 的 umask 为 0077）：约 1 min 进入新系统，根目录 0755，设置相同，PassWall2 用保留的副本离线重装；③ 网页后端回退到 R2，约 45 s；④ 便携入口 `--update` 到 1.1.1-test，再 `--rollback` 回 R2 |
| 在线检查 | 发布后恢复默认地址，设备直接从 GitHub 检查：系统“已是最新版本”（fusion-1.1.0）；扩展索引验签通过，PassWall2 26.11.23-3 已装、无更新，OpenClash 可装 |
| PassWall2 build 3 | 经扩展页后端从 26.11.23-2 原地升级：新增 `sing-box` 1.13.21、`kmod-tun`、`kmod-inet-diag`，更新 `luci-app-passwall2`（r1 → r2）和 4 个翻译包，36/36 个软件包在系统中，配置保留，没有 `*.apk-new`。页面上“路由器本机代理”“客户端代理”恢复为可勾选，“高级设置”的“TCP 代理方式”恢复（REDIRECT/TPROXY），节点类型有 Xray 和 sing-box；sing-box 的编译标签与文档一致，它自带的服务默认关闭、没有运行 |

R2 过程中发现并已修复的问题：

1. **R1 的 dropbear 没有 SFTP**（`f75d08ff`）：便携入口的上传改为经 `cat` 流式写入，上传后核对 SHA-256，损坏时什么都不启动。
2. **更新后首次启动把设置改回默认**（`9636d665`、`f3974a70`、`24930809`）：`90-mu300` 和 Pro 的 `99-u30pro` 每次首次启动都写默认值，主机名、时区、语言、主题、指示灯、LAN、WAN、DHCP 和防火墙被改回。现在这些默认值只在首次设置（还没有 `system.mu300_leds`）时写，发布说明已补充。
3. **网页在很快结束的操作后停在旧状态**（`831fd366`）：开始操作后第一次查询可能还读到上一次的记录，页面就停止查询。现在开始后一直查询，直到记录变化（最多 30 次）。
4. **网页升级后卡在首次启动**（`2751b2ed`）：rpcd 的 umask 是 077，网页启动的 `fusion-update` 解出的新系统根目录（打包的 tar 没有 `./` 条目）成了 0700，非 root 的 ubusd 进不去，系统只回应 ping。在设备旁断电重启后进入 Android，经无线 ADB 和 root 只把 `openwrt` 改回 0755、清零 `boot-tries` 再切回，系统就正常启动，证实了原因。同一原因还使 `release.json`、`image-version`、`image-packages`、`user-packages/`、`opt/mu300/android` 成为 600/700。修复：`fusion-update` 开头设 `umask 022`，`apply_one` 显式把新根目录设为 0755；测试以 umask 077 运行更新器。修复后网页升级的这些文件都是 0644/0755。
5. **PassWall2 页面误报“缺少组件，透明代理不可用”**（`16c7772b`）：两套内核把 `nft_redir`、`nft_tproxy`、`nft_socket` 编进内核，`lsmod` 里看不到，页面隐藏了透明代理的开关，实际规则能正常加载。扩展构建器新增配方补丁（随包放在 `LICENSES/patches/`），PassWall2 build 3 同时读取 `modules.builtin`，并加入 sing-box。

观察和未处理的小问题：

1. 官方软件源在同一版本号下重新发布过部分包（bluez 5.83-r1、glib2、python3-cryptography 和 5 个 LuCI 包，大小不同），所以 B22 与 B23 的镜像包含的这些包不同；B23 与 B24 相同。构建锁定的是签名索引，不是单个包。
2. 网页“运行记录”里会出现扩展索引的整段 JSON；页面状态里有英文消息（如“up to date”）。
3. 更新日志“packages installed on the device”一节会列出扩展的软件包并说要挪开其配置，随后 `new_system_hook` 才把它们去掉、把配置放回。结果正确，日志容易误读。
4. 残留同名的旧下载文件时，第一次下载会失败一次，重试成功。
5. 镜像里 `dev/null` 和 `tmp/log/apk.log` 是普通文件（系统文件比对“其他”类的 4 项，各轮相同）。
6. PassWall2 的节点类型下拉框改变时会自动提交表单，改动进入 LuCI 会话的暂存区（未保存）。测试时误触一次，已用 `uci revert` 撤销。
7. 重装后数据卡回到默认的 SIM1。这台设备的 SIM1 在 4G/5G 都只注册到紧急服务（状态 8），SIM2 正常；与系统更新无关。
8. 浏览器面板曾提示页面写过剪贴板；系统更新页和它加载的脚本没有剪贴板代码，没有复现。
9. `extensions` 比 R2 早约 2 分钟发布，期间它是仓库唯一的 Release，被 GitHub 标为最新；R2 以最新版发布后恢复。

R2 的未测项：

1. V50、U30 Pro、F50 Pro 没有实机：Pro 的原生 boot 更新和扩展包只有离线覆盖。
2. 网页在线升级要能访问 GitHub；镜像地址的用法没有实测。
3. PassWall2 只验证了页面、程序版本和规则加载，没有接真实节点做端到端的代理测试；OpenClash 在 B22 那一轮上过机（安装、互斥组提示、卸载），R2 上没有重新安装。

相关资料还有[整合结构](FUSION-INTEGRATED.zh-CN.md)、[离线测试和构建依赖](FUSION-DELIVERY.zh-CN.md)及[源码集成记录](FUSION-PR-STATUS.md)。
