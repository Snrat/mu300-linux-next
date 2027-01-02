# 贡献者

MU300 Fusion 合并了三个项目的源码和 Git 历史：[dikeckaan/mu300-linux](https://github.com/dikeckaan/mu300-linux)、[kanoqwq/mu300-linux](https://github.com/kanoqwq/mu300-linux) 和 [kanoqwq/u30pro_openwrt](https://github.com/kanoqwq/u30pro_openwrt)，共享安装器来自 [kanoqwq/openwrt-tools](https://github.com/kanoqwq/openwrt-tools)。下列每个人都在这段历史中留下了提交或署名。

GitHub 的 Contributors 侧栏只统计默认分支上的提交作者，而且提交邮箱要关联到 GitHub 账号。没有自己提交的共同作者，或者提交邮箱没有关联账号的作者，侧栏里看不到或者显示为匿名。这份名单把他们一并列出。

## 来源项目

各部分沿用原项目的许可，许可文件保留在对应目录中。

### 合并或吸收进本仓库的项目

| 项目 | 在本仓库中的位置或用途 |
|---|---|
| [dikeckaan/mu300-linux](https://github.com/dikeckaan/mu300-linux) | 原项目：内核移植、Ubuntu 和 OpenWrt 系统、原版安装器；它的快照曾在 `upstream/dikeckaan/`，现保存在标签 `reference/dikeckaan-snapshot`（MIT，内核补丁为 GPL-2.0） |
| [kanoqwq/mu300-linux](https://github.com/kanoqwq/mu300-linux) | 根目录的 MU300 维护版（U30 Air/M3、F50、V50，UMS9620） |
| [kanoqwq/u30pro_openwrt](https://github.com/kanoqwq/u30pro_openwrt) | `platforms/ums9632/`：U30 Pro、F50 Pro（UMS9632） |
| [kanoqwq/openwrt-tools](https://github.com/kanoqwq/openwrt-tools) | `installer/`：共享安装器（Diff Studio 和 OTA 工具已在阶段 F 删除） |
| [sprd-linux-devs/e5-linux](https://github.com/sprd-linux-devs/e5-linux) | E5 项目；openwrt-tools 安装器的正统源码原先维护在这里 |
| [33333s/U30pro-openwrt](https://github.com/33333s/U30pro-openwrt) | U30 Pro 硬件适配的原始来源，包括 `platforms/ums9632/devices/u30pro/native/`（MIT）和 AIC8800 SDIO 驱动 |
| [liuwang97/mu300-linux](https://github.com/liuwang97/mu300-linux) | cpu-load、boot-speed 等分支，经审查后部分回移，见 `docs/LIUWANG97-BACKPORT-AUDIT-20261023.zh-CN.md` |
| [AgentFan0315/f50-openwrt](https://github.com/AgentFan0315/f50-openwrt) | `kernel/patches/wlan_combo-logspam-quiet.patch` |
| [XiaoMengXinX/luci-app-e5-esim](https://github.com/XiaoMengXinX/luci-app-e5-esim)、[e5-webapp-esim](https://github.com/XiaoMengXinX/e5-webapp-esim) | eSIM 进度处理 `euicc-progress.py`（MIT）和 eSIM 界面参考 |

### 内核与驱动的参考源码

| 项目 | 用途 |
|---|---|
| [Linux 6.18.54](https://cdn.kernel.org/pub/linux/kernel/v6.x/)（kernel.org） | 两条主线内核的源码（GPL-2.0） |
| [Enceka/android_kernel_zte_ums9620_mifi_u30air](https://github.com/Enceka/android_kernel_zte_ums9620_mifi_u30air) | ZTE U30 Air 原厂内核源码，作为充电、电源等原厂行为的参考 |
| [dikeckaan/mu5358-linux](https://github.com/dikeckaan/mu5358-linux) | 原项目作者给 U30 Pro（MU5358）做的 OpenWrt，用原厂 6.6 内核（MIT，内核补丁为 GPL-2.0）。只作 U30 Pro 硬件事实和迁移识别的参考，没有复制代码 |
| [dikeckaan/zte-ums9620-kernel-5.4.254](https://github.com/dikeckaan/zte-ums9620-kernel-5.4.254) | UMS9620 原厂 5.4 内核树 |
| [realme C51/C53/Narzo N53 内核源码](https://github.com/realme-kernel-opensource/realme_C51_C53_Narzo-N53-AndroidT-kernel-source) | Wi‑Fi（wlan_combo）、蓝牙 tty-pcie 和 Mali kbase 的厂商模块源码，供 5.4 内核线构建（`kernel/build-all.sh`） |
| Unisoc 厂商驱动 | `upstream/modules/` 中的 `wcn_bsp`、`sprd_wlan_combo`（SC2355）、`sprd_modem` 等，来自上述原厂内核源码（GPL-2.0） |

### 用户空间组件

| 项目 | 用途 |
|---|---|
| [OpenWrt](https://github.com/openwrt/openwrt) 25.12.6 | 根文件系统、工具链、SDK，以及 hostapd、procd、netifd、json-c、libubox、ubus、uci 等软件包 |
| [BusyBox](https://busybox.net/) 1.37.0 | 静态 ARM64 工具 |
| [estkme-group/lpac](https://github.com/estkme-group/lpac) 2.3.0 | eUICC 管理，带本项目补丁 |
| [eamonxg/luci-theme-aurora](https://github.com/eamonxg/luci-theme-aurora)、[luci-app-aurora-config](https://github.com/eamonxg/luci-app-aurora-config) | LuCI 主题和主题设置 |
| [Theengs Decoder](https://github.com/Theengs/decoder) 2.5.0、[ArduinoJson](https://github.com/bblanchon/ArduinoJson) | BLE 解码辅助程序（GPL-3.0-or-later、MIT），见 `tools/ble-decoder/PROVENANCE.json` |
| btproxy、noiseprotocol、aiomqtt、dbus-next、paho-mqtt、typing_extensions | 蓝牙代理的 Python 依赖，许可见 `openwrt/overlay/usr/lib/unisoc-bluetooth/vendor/licenses/` |
| [nothings/stb](https://github.com/nothings/stb) | U30 Pro 屏幕程序使用的 `stb_image.h` |
| [XTLS/Xray-core](https://github.com/XTLS/Xray-core)、[heiher/hev-socks5-tunnel](https://github.com/heiher/hev-socks5-tunnel) | 上游 VPN 模块使用的引擎（也可改用 sing-box）。Fusion 的默认镜像不带这类代理应用，Xray-core 只进入单独分发的 PassWall2 扩展包 |
| [Go](https://go.dev/) 标准库、[golang.org/x/text](https://pkg.go.dev/golang.org/x/text)、[golang.org/x/crypto](https://pkg.go.dev/golang.org/x/crypto)、[golang.org/x/term](https://pkg.go.dev/golang.org/x/term) | 安装引擎 `installer/engine`（BSD-3-Clause）；`x/text` 提供与 Python `str.casefold` 对应的 Unicode case folding；`x/crypto/ssh` 是经 SSH 校验安装、升级和回退的客户端，也是对照工具的假 SSH 服务器（它依赖的 `golang.org/x/sys` 随之引入，Windows 上的设备锁也直接用它）；`x/term` 在终端上不回显地读入 SSH 口令（`x/crypto` 原本就依赖它的同一版本）。依赖版本见 `installer/engine/go.mod` 和 `go.sum` |
| [Gio](https://gioui.org) v0.10.3、[gioui.org/shader](https://pkg.go.dev/gioui.org/shader) v1.0.9 | 图形安装器 `Fusion-Installer`（`installer/engine/internal/gui/window`）的窗口、GPU 绘制、控件和输入法（Unlicense 或 MIT，任选其一） |
| [go-text/typesetting](https://github.com/go-text/typesetting) v0.3.5 | Gio 的文字排版和系统字体查找，中文用系统字体显示（Unlicense 或 BSD-3-Clause，任选其一） |
| [golang.org/x/image](https://pkg.go.dev/golang.org/x/image) v0.26.0、[golang.org/x/exp/shiny](https://pkg.go.dev/golang.org/x/exp/shiny)、[golang.org/x/net](https://pkg.go.dev/golang.org/x/net) v0.62.0 | Gio 的依赖：Go 字体和字形处理、Material 图标数据、`idna`（BSD-3-Clause） |
| [godbus/dbus](https://github.com/godbus/dbus) v5.2.2 | 只链接进 Linux 版图形安装器：Gio 经 D-Bus 与桌面服务通信（BSD-2-Clause）。`go.sum` 里的 `eliasnaur.com/font` 和 `go-text/typesetting-utils` 只是 Gio 与 typesetting 自身测试用的校验和，不进入任何程序 |

## 提交作者

| GitHub | 提交署名 | 贡献 |
|---|---|---|
| [@dikeckaan](https://github.com/dikeckaan) | Abdurrahman Kaan Dikeç、KAAN DIKEC | dikeckaan/mu300-linux 原项目作者：内核、驱动、Ubuntu 和 OpenWrt 系统、安装器 |
| [@kanoqwq](https://github.com/kanoqwq) | kanoqwq、Minikano | MU300 维护版、U30 Pro 平台、openwrt-tools 共享安装器 |
| [@Snrat](https://github.com/Snrat) | Snrat | Fusion 集成；kanoqwq/mu300-linux#3、#4，kanoqwq/u30pro_openwrt#1 |
| [@MichaelJiangg](https://github.com/MichaelJiangg) | Michael Jiang、MichaelJiang、michael | 上游修复；dikeckaan/mu300-linux#355、#451，kanoqwq/mu300-linux#7，kanoqwq/u30pro_openwrt#5 |
| [@liuwang97](https://github.com/liuwang97) | Akira、liuwang97 | 上游修复；dikeckaan/mu300-linux#454；#544：关掉不用的摄像头和显示电源域 |
| [@Sheldontao](https://github.com/Sheldontao) | Sheldonato | 系统更新与启动相关修复；dikeckaan/mu300-linux#387、#430：U30 Air W25.13.5 的 LTE 频段表；#558：镜像文件属主检查 |
| [@f5x-safe](https://github.com/f5x-safe) | f5x-safe | F50 SIM 卡位选择与数据路由（dikeckaan/mu300-linux#72，经 #158 合入） |
| [@hanxi-p](https://github.com/hanxi-p) | pHx | F50 只读内核诊断工具 |
| [@Ximingyue200](https://github.com/Ximingyue200) | Ximingyue200 | UFS 主机设备树补丁 |
| [@woyin](https://github.com/woyin) | Francis Chen | kanoqwq/mu300-linux#2：基带日志同时读取 slog_phy 通道；dikeckaan/mu300-linux#543 共同作者：停服务时回收读进程 |
| [@Gardelll](https://github.com/Gardelll) | Gardel | 语音通话 DTMF 修复 |
| [@karllee830](https://github.com/karllee830) | Karl Lee | Marlin3 蓝牙 LE 地址解析修复（dikeckaan/mu300-linux#503、#515） |
| [@LingJingMaster](https://github.com/LingJingMaster) | LingJingMaster | rpcd 温度采样问题排查 |
| [@lioisme](https://github.com/lioisme) | lioisme | 局域网 IPv6 邻居发布 |
| [@oswaldxdd](https://github.com/oswaldxdd) | oswaldxdd | 流量池备份与恢复；kanoqwq/mu300-linux#27：不重复广播 LAN 的 IPv6 路由 |
| [@tx1ee](https://github.com/tx1ee) | tx1ee | 向下游路由器传递基带 IPv6 DNS（dikeckaan/mu300-linux#509） |
| [@InsulateJustf](https://github.com/InsulateJustf) | InsulateJustf | kanoqwq/mu300-linux#8：WCN 自动转储、复位与断电串行化 |
| [@gonav8](https://github.com/gonav8) | gonav8 | dikeckaan/mu300-linux#398：服务小区 LBS 面板 |
| [@ckls](https://github.com/ckls) | ckls | kanoqwq/mu300-linux#1：V50 启动前内置 SIM1 路由修正 |
| [@shangjie1998](https://github.com/shangjie1998) | 商杰 | kanoqwq/mu300-linux#5：可选的来电通知。原提交的邮箱是本机地址，无法关联账号；已用他的 GitHub 地址原样重新记录（`f15c0c70`，原提交 `235b6bb6`、`c41006aa`） |
| [@tinyc-z](https://github.com/tinyc-z) | ibcker | kanoqwq/u30pro_openwrt#7（PR 作者）：SIM PIN/PUK 解锁面板。提交署名 ibcker 的账号已不存在；已用 PR 作者的 GitHub 地址原样重新记录（`1ff05ce1`，原提交 `5b535e2b`、`512ae3e7`） |
| [@AgentFan0315](https://github.com/AgentFan0315) | AgentFan0315 | AgentFan0315/f50-openwrt `37aae16b`：`kernel/patches/wlan_combo-logspam-quiet.patch` |
| [@XiaoMengXinX](https://github.com/XiaoMengXinX) | xiaomengxin | XiaoMengXinX/luci-app-e5-esim `6fb6b318`：eSIM 进度处理 `euicc-progress.py` |
| [@alal167](https://github.com/alal167) | alal167 | dikeckaan/mu300-linux#262：内核构建工作流 |
| [@dynamicfire](https://github.com/dynamicfire) | XuanZhou | dikeckaan/mu300-linux#336：5.4 语音 DMA 水位 |
| [@jizni](https://github.com/jizni) | jizni | dikeckaan/mu300-linux#66：面板 SIM 身份校验 |
| [@lylus](https://github.com/lylus) | Lylus | dikeckaan/mu300-linux#227：SGM41513 读数修正 |
| [@tri-dev3](https://github.com/tri-dev3) | tri-dev3、solace | dikeckaan/mu300-linux#81：V50 TF 页面。其中 13 个提交署名 `solace@localhost`，无法关联账号，GitHub 显示为匿名 |
| [@ly-fv](https://github.com/ly-fv) | SJH | kanoqwq/u30pro_openwrt#2：U30 Pro PD 支持 |
| [@MakeBlackSheepGreat](https://github.com/MakeBlackSheepGreat) | MakeBlackSheepGreat | kanoqwq/openwrt-tools#7：Android 局域网访问权限 |
| [@Enceka](https://github.com/Enceka) | Enceka | E5 项目（sprd-linux-devs/e5-linux）的作者：MU300 的 5.4 音频修复和通话音频流程移植自他的提交（本仓库 `6b495e29`、`9fdf546b`、`dcac7c64` 引用 `13b485c` 至 `2c726fc`）；`euicc-progress.py` 的版权人；U30 Air 原厂内核源码的发布者 |
| [@phobbi](https://github.com/phobbi) | phobbi | dikeckaan/mu300-linux#612：升级后装回的软件包，服务等全部装完再启动 |
| [@h2ch](https://github.com/h2ch) | Longfella | kanoqwq/mu300-linux#25：基带重启节点的属主、短信命令的库路径、模块列表 |
| [@LittleNineTails](https://github.com/LittleNineTails) | 棕榈树 | dikeckaan/mu300-linux#584：U30 Air 电池温度补偿和平均 |
| [@HLenu](https://github.com/HLenu) | Sihang Zhou | kanoqwq/u30pro_openwrt#25、#26、#27：Pro 的每台设备流量计数、F50 Pro 温度日志、启动记录程序和 `/dev` 重建的问题 |
| [@raywang5800](https://github.com/raywang5800) | RayWang | kanoqwq/u30pro_openwrt#28：长短信各段经不同短信中心送达时的合并 |
| [@BackZhao](https://github.com/BackZhao) | BackZhao | kanoqwq/mu300-linux#38：VoNR 开关的模组参数和 F50 实测 |
| [@xietianzheng](https://github.com/xietianzheng) | xietianzheng | kanoqwq/mu300-linux#35、#37：网页的英文和土耳其文翻译，页面测试修复 |
| [@VORYTAB](https://github.com/VORYTAB) | UNCLE_WU | dikeckaan/mu300-linux#623：用看门狗观察 Wi-Fi 发送有没有进展 |

未合入或改写后合入的 PR，以及从其他项目采用的代码，原始提交都以合并父提交的方式记在 `main` 历史中，文件内容不变。各 PR 的处理结果见 [Fusion PR 集成结果](docs/FUSION-PR-STATUS.md)。

### 按上游审查采用的改动

2026-12-09 起，按[上游变更台账](docs/UPSTREAM-LEDGER.zh-CN.md)采用或改写别人的代码、实测数据时，本仓库的提交用 `Co-authored-by` 署名原作者（GitHub noreply 地址），并记在下表。

| 本仓库提交 | 来源 | 作者 |
|---|---|---|
| `a180e8ca` 面板 SIM 身份校验（shell 采集器） | dikeckaan/mu300-linux#289，最早由 #66 提出 | @dikeckaan、@jizni |
| `0ae8b997` OpenWrt 下载清单验签 | dikeckaan/mu300-linux#392（校验器、公钥和测试样本原样照搬） | @dikeckaan |
| `836eb678` 镜像文件属主检查 | dikeckaan/mu300-linux#558、#560 | @Sheldontao、@dikeckaan |
| `32d16ecc` 按机型和基带固件的 LTE 频段表 | dikeckaan/mu300-linux#361、#387、#394、#430（W25.30.2、W25.13.5 两张表的实测） | @dikeckaan、@Sheldontao |
| `f06ef315` 停服务时回收基带日志读进程 | dikeckaan/mu300-linux#543（`d35be594`），kanoqwq/mu300-linux `aedb8e6c` | @dikeckaan、@woyin、@kanoqwq（提交内 Co-authored-by） |
| `48f150ae` 换卡后 netifd 不可用时恢复 WAN | kanoqwq/mu300-linux `177081c6`，kanoqwq/u30pro_openwrt `f1992984` | @kanoqwq（提交内 Co-authored-by） |
| `58c1ccda` Wi-Fi 自动休眠 | kanoqwq/mu300-linux `177081c6`、`2160662c`、`aedb8e6c` | @kanoqwq（提交内 Co-authored-by） |
| `b3b15ee9` 全局流量提醒 | kanoqwq/mu300-linux `177081c6` | @kanoqwq（提交内 Co-authored-by） |
| `1a82c97a` 局域网的 IPv6 DNS | dikeckaan/mu300-linux#509（未合并 PR） | @tx1ee（提交内 Co-authored-by） |
| `4d39705f` 只有 IPv6 的承载：带掩码的冒号地址、日志和报告者的实测回复 | dikeckaan/mu300-linux#571，移植自 #495 报告者贴出的补丁 | @FR46M3N7-P4R71CL3、@dikeckaan（提交内 Co-authored-by） |
| `d1f89e70` Linux 6.18.67 | dikeckaan/mu300-linux#529 | @dikeckaan（提交内 Co-authored-by） |
| `5f358109` Marlin3 蓝牙 LE 地址解析交给主机 | dikeckaan/mu300-linux#515（karllee830 的修复，#503） | @karllee830、@dikeckaan（提交内 Co-authored-by） |
| `f5151122` 关掉不用的摄像头和显示电源域 | dikeckaan/mu300-linux#544（liuwang97 `733045dd`，来自 #454）；`upstream/dt-compatibles.txt` 是 dikeckaan 整理的设备树清单 | @liuwang97、@dikeckaan（提交内 Co-authored-by） |
| `a7d2c509` U30 Air 原厂长时间插电保护 | dikeckaan/mu300-linux#446（驱动部分，另加 host_policy 交接） | @dikeckaan（提交内 Co-authored-by） |
| `dc1fcd0e` 看板的 LTE 时间提前量和到基站的大致距离 | dikeckaan/mu300-linux#547，移植自 DeeJayMX/mu300-linux `330b4f9d` | Eliott PXL、@dikeckaan（提交内 Co-authored-by） |
| `9ac57579` SIM 卡 PIN/PUK 解锁 | kanoqwq/u30pro_openwrt#7（未合并 PR），改为专用接口 | @tinyc-z（提交内 Co-authored-by） |
| `186d9019` 来电转发的未接和通话结束通知 | dikeckaan/mu300-linux#551（移植自商杰的来电通知），改为 NR0 事件 | @dikeckaan、@shangjie1998（提交内 Co-authored-by） |
| `3fc8bd66`、`b423f687` 计费年和按剩余量校准，先显示剩余 | dikeckaan/mu300-linux#519（MichaelJiangg 的 #457），在 kano 的流量账本上改写 | @MichaelJiangg、@dikeckaan（提交内 Co-authored-by） |
| `14327686` U30 Pro 屏幕流量页、数据开关和认证信息页 | kanoqwq/u30pro_openwrt `f1992984` 的屏幕部分 | @kanoqwq（提交内 Co-authored-by） |
| `01034733`、`f7998bd8` 主线 7.3：`PROC_SYSCTL` 并入 `SYSCTL` 的配置检查；Wi-Fi 驱动按值取 cookie、新的 `dma_capable()` | dikeckaan/mu300-linux `2ea6d42b`、`6bc5ee1d` | @dikeckaan（提交内 Co-authored-by） |
| `2ec5ad9a` sipa_v3：补齐 #557 漏掉的两处、驱动可以卸载重载、5G 上行长度 ≡8 (mod 16) 的包补 4 字节尾部 | dikeckaan/mu300-linux#557（subezhj）、#576、#577（未合并 PR）、#581 的实测，kanoqwq/mu300-linux `1c7e47ea`，kanoqwq/u30pro_openwrt `beef1e1b` | @subezhj、@6jjvv6c56r-droid、@yukko233、@kanoqwq（提交内 Co-authored-by） |
| `8e588e85` SC2355 转发的 Wi-Fi 帧带上协议和报头 | kanoqwq/mu300-linux `1c7e47ea` | @kanoqwq（提交内 Co-authored-by） |
| `3b2b75ea` 短信文本模式的 emoji | kanoqwq/mu300-linux `1c7e47ea` | @kanoqwq（提交内 Co-authored-by） |
| `711d18ae` 锁频回读不完整时保留缓存 | kanoqwq/mu300-linux `1c7e47ea` | @kanoqwq（提交内 Co-authored-by） |
| `b457881d` `/run` 按 0755、nosuid、nodev 挂载 | dikeckaan/mu300-linux#453 | @dikeckaan（提交内 Co-authored-by） |
| `9a22ff92` Wi-Fi 键长按切换保存的热点开关，自动休眠中算作关 | kanoqwq/mu300-linux `1c7e47ea`（休眠部分是改写） | @kanoqwq（提交内 Co-authored-by） |
| `8aeea2a0` 实体卡切换：选卡只写数字、AT 无回复按一次未就绪、回滚规则 | kanoqwq/u30pro_openwrt `81220ec5`、`beef1e1b`，kanoqwq/mu300-linux `1c7e47ea` | @kanoqwq（提交内 Co-authored-by） |
| APN 页面：SIM 记住接入点后可以改回全局应用，解除失败时恢复 WAN 选项（`apn.uc`、`apn`、`apn.js`） | kanoqwq/mu300-linux `b7711366`，kanoqwq/u30pro_openwrt `79ae61b2` | @kanoqwq（提交内 Co-authored-by） |
| OpenClash 扩展的补丁 `openwrt/extensions/openclash/patches/0001`（Ruby 3.4 的覆写命令）、`0002`（丢失的 TUN 默认路由） | vernesong/OpenClash `ac3c7bf1`、`4cf0b328`（#5416）、`255b45c0`（dev 分支） | @vernesong、@OiCkilL（提交内 Co-authored-by） |
| `openwrt/overlay/opt/mu300/bin/mu300-ntpd`：数字地址校时成功后，常驻 ntpd 仍保留原域名作后备 | kanoqwq/mu300-linux `17778054` 中保留域名的部分（kanoqwq/u30pro_openwrt `99615636` 相同）；没有采用改为国内默认服务器的部分 | @kanoqwq（提交内 Co-authored-by） |
| `14a4723c` 首次开机：列表写法的 LAN 地址取第一个 | kanoqwq/mu300-linux `1b37975a` | @kanoqwq（提交内 Co-authored-by） |
| `e8a7068d` SC2355 直接提交失败后发送继续 | kanoqwq/mu300-linux `1b37975a`（含离线测试），补丁源头 dikeckaan/mu300-linux#359（`91027fa6`、`b3240024`） | @kanoqwq、@dikeckaan、@cyjx007（提交内 Co-authored-by） |
| `98cd4a62` 热点配置提交成功后才写标记 | kanoqwq/u30pro_openwrt `7a971dc6` | @kanoqwq（提交内 Co-authored-by） |
| `1c79c98e` 升级装回的软件包按开机顺序重启服务 | dikeckaan/mu300-linux#612（未合并 PR） | @phobbi（提交内 Co-authored-by） |
| `df5790f9` 用户加的软件源失效不算没联网 | dikeckaan/mu300-linux `6c365f76` | @dikeckaan（提交内 Co-authored-by） |
| `b939651e` mu300-sms 从 PATH 运行、空卡归档不记日志，`bc80789f` 模块列表，`fefd15eb` sipa_dele_reset 的属主 | kanoqwq/mu300-linux#25（未合并 PR，`d44245a6`、`bd626d70`） | @h2ch（提交内 Co-authored-by） |
| `c4bfe02c` U30 Air 电池温度的电流补偿和平均 | dikeckaan/mu300-linux#584（未合并 PR，0039、0042；算法按原厂模块核对） | @LittleNineTails（提交内 Co-authored-by） |
| `1a8637cb` wifi-client 按字节检查网络名和密码 | dikeckaan/mu300-linux `cc3447eb` | @dikeckaan（提交内 Co-authored-by） |
| `fb747f23` 局域网发布全部 IPv6 DNS | dikeckaan/mu300-linux#606（来自 #509） | @tx1ee（提交内 Co-authored-by） |
| `0472d152c` 启动记录程序在 `/dev` 重建时不再写出普通文件 | kanoqwq/u30pro_openwrt#27（未合并 PR）的问题分析，改为开头只打开一次分区 | @HLenu（提交内 Co-authored-by） |
| `d93535de5` RNDIS 模式的 `earlyusb` 防火墙区 | kanoqwq/mu300-linux `ac67c01e`；早期 DHCP 和两个 MAC 的固定地址是本仓库加的 | @kanoqwq（提交内 Co-authored-by） |
| `37fbac99b` LAN 的 IPv6 前缀路由只在缺失时写 | kanoqwq/mu300-linux#27（未合并 PR）的前一半，改写 | @oswaldxdd（提交内 Co-authored-by） |
| `7711e2697` CPU0 省电状态恢复不完整时保留 WFI | kanoqwq/mu300-linux `ac67c01e` | @kanoqwq（提交内 Co-authored-by） |
| `6abfafef8` 看板页脚的设计者署名 | dikeckaan/mu300-linux#618，仓库链接改为本项目 | @kanoqwq（提交内 Co-authored-by） |
| `f469ab57b` Pro 机型 Wi-Fi 的每台设备流量计数 | kanoqwq/u30pro_openwrt#25（未合并 PR）的计数位置和加锁方式，改写；同一提交里的其他修复是本仓库的 | @HLenu（提交内 Co-authored-by） |
| `395523b7b` F50 Pro 温度日志只报一次，SIPA 队列指针的边界检查 | kanoqwq/u30pro_openwrt#26（未合并 PR），日志部分改写 | @HLenu（提交内 Co-authored-by） |
| `29d1bf86c` 长短信各段经不同短信中心送达时也能合并 | kanoqwq/u30pro_openwrt#28（未合并 PR）的问题和测试，分组和旧分段的处理是改写 | @raywang5800（提交内 Co-authored-by） |
| `2bd0b1778`、`a796464c9`、`1f02cf274` 短信页删除整个会话，刷新不改动用户正在做的事 | kanoqwq/u30pro_openwrt `ab4e2358`，改为设备成批删除 | @kanoqwq（提交内 Co-authored-by） |
| `6d49bd60b` 流量页一次读取失败后保留上次的数据 | kanoqwq/u30pro_openwrt `fac29204` 的页面部分，改写 | @kanoqwq（提交内 Co-authored-by） |
| `0290cd117` U30 Pro 亮屏和解锁时唤醒休眠的热点，按键动作带上按之前的休眠状态 | kanoqwq/u30pro_openwrt `626f1aa9`、`8e816a76` 的屏幕部分和测试，唤醒的时机是改写 | @kanoqwq（提交内 Co-authored-by） |
| `aaebae80d` Pro 机型 Wi-Fi：芯片确认唤醒后才发送，命令等回应时不休眠 | kanoqwq/u30pro_openwrt `cca66edce` 的这一部分，重复唤醒请求是本仓库加的；同一提交里的扫描修复是本仓库的 | @kanoqwq（提交内 Co-authored-by） |
| `508d38449` Wi-Fi 发送停住时记录状态，不复位 | dikeckaan/mu300-linux#623 的思路，没有用它的补丁；同一提交里收回断电芯片的帧是本仓库的 | @VORYTAB（提交内 Co-authored-by） |
| `2afba52c2` VoNR 改用模组参数 34 | kanoqwq/mu300-linux#38；参数 45 不生效的另一份实测来自 dikeckaan/mu300-linux FINDINGS 184 | @BackZhao、@dikeckaan（提交内 Co-authored-by） |
| `74e5ee7c8` 去切换上网卡的链接、补全翻译、修复手动页面测试 | kanoqwq/mu300-linux `9a57388db`、#35、#37，均为改写 | @kanoqwq、@xietianzheng（提交内 Co-authored-by） |
| `11d084904` 所有安装包都检查有没有设备专属文件 | kanoqwq/mu300-linux `0777db14a` 的思路 | @kanoqwq（提交内 Co-authored-by） |
| `d895439f1` Pro“关机失败”测试放宽到 15 秒 | kanoqwq/u30pro_openwrt `e52bb0a62` | @kanoqwq（提交内 Co-authored-by） |
| `b2e4eb287` Pro 构建依赖补上 Pillow | kanoqwq/u30pro_openwrt `645ccb632` | @kanoqwq（提交内 Co-authored-by） |
| `f1e7745f5` 安装器：ADB 能用就继续的测试用例 | kanoqwq/openwrt-tools `e59c3f3bc`，移植成 Go；等 USB 切换后才算就绪是本仓库的 | @kanoqwq（提交内 Co-authored-by） |
| `6b050f357` Wi-Fi 热点有客户端时不从热点接口扫描 | dikeckaan/mu300-linux#630；“热点已经启动”的条件是本仓库加的 | @Sheldontao（提交内 Co-authored-by） |
| `9693cc3c3` 聚合被拒和超时丢帧不再写满内核日志 | 问题来自 dikeckaan/mu300-linux#629，代码是本仓库的 | @Sheldontao（报告） |
| `a76c58d21` 无线客户端的 64 位十六进制密钥 | OpenWrt `c1ce215cb`（openwrt-25.12） | @nbd168（提交内 Co-authored-by） |
| `e271b121e` Pro 构建输入断点续传和镜像站 | kanoqwq/u30pro_openwrt `0eac5fe20`、`4f3f8b8a0` | @kanoqwq（提交内 Co-authored-by） |
| `9ecfb553b` Pro 构建依赖补上 python3-lz4 | kanoqwq/u30pro_openwrt `790b4ec85` | @kanoqwq（提交内 Co-authored-by） |
| `7f2cd0ca1` PassWall2 扩展的三处修正（LAN 网段、更新时关闭、日志不写订阅链接） | Openwrt-Passwall/openwrt-passwall2 `6c11926`、`5485629`、`23ee45b`，原样采用 | @lwbwrt、@Graveyard9988（提交内 Co-authored-by） |
| `7f2cd0ca1` OpenClash 扩展的三处修正（规则丢失后补回、WAN 流量、AGE 私钥） | vernesong/OpenClash `28f6f130`、`a4b70735`（#5359）、`4d433ed1`，均为改写 | @vernesong、@pickrui（提交内 Co-authored-by） |

`5f9a199a`（WiFi 驱动不打印密码）取自上游 `9dbe5893`、`5a21c666`，这两个提交本来就是 Snrat 的。

四个源仓库全部 416 个 PR 的作者和 PR 中的提交作者都已收入（机器人账号除外），包括已关闭、未合入的 PR。只靠致谢或共同署名、没有自己提交的贡献者（见下节），以及原仓库已不存在的 33333s，无法出现在 GitHub 的 Contributors 页面上。

## 共同作者与致谢

| GitHub | 方式 |
|---|---|
| [@cyjx007](https://github.com/cyjx007) | 报告 dikeckaan/mu300-linux#339（WCN EDMA 日志刷屏），修复提交 `91027fa6` 以 Co-authored-by 署名 |
| [@FR46M3N7-P4R71CL3](https://github.com/FR46M3N7-P4R71CL3) | 报告 dikeckaan/mu300-linux#495（只有 IPv6 的运营商拨不上号）并贴出补丁，`4d39705f` 以 Co-authored-by 署名 |
| [@atopos31](https://github.com/atopos31) | 报告 dikeckaan/mu300-linux#573（运营商换 IPv4 后下行停滞），附实测日志和换地址时重建连接的本地验证；`6d7b5c5b` 改写采用，以 Co-authored-by 署名 |
| [@subezhj](https://github.com/subezhj) | dikeckaan/mu300-linux#557（来自 #534）的 sipa_v3 修正，其中两处在 `2ec5ad9a` 补齐，以 Co-authored-by 署名 |
| [@6jjvv6c56r-droid](https://github.com/6jjvv6c56r-droid) | dikeckaan/mu300-linux#576（sipa_eth 卸载重载）和 #577（5G 上行补尾，附 U30 Air 上的定位实测），`2ec5ad9a` 改写采用，以 Co-authored-by 署名 |
| [@yukko233](https://github.com/yukko233) | 报告 dikeckaan/mu300-linux#581（中国移动 5G 的 TLS 1.3 `bad_record_mac`）并实测 #577 的补尾规则；`2ec5ad9a` 以 Co-authored-by 署名 |
| [@softsoftsoftsoft](https://github.com/softsoftsoftsoft) | 报告 dikeckaan/mu300-linux#595（采集锁的 pid 为空时面板一直显示“忙”），附复现和“空 pid 只在锁目录几秒内算获取窗口”的修法；修复按这个思路改写，用在 mu300-modemd 和 cell 的采集锁与通道池上，以 Co-authored-by 署名 |
| [@kzaoaai](https://github.com/kzaoaai) | 在 dikeckaan/mu300-linux#608 报告 `wifi-client` 的四个问题，附 U30 Air 实测和自己的修法；其中“扫描停住”和“断线事件丢失”两个本仓库也有，`68c0a7d00` 用别的办法修复，以 Co-authored-by 署名 |
| [@nbd168](https://github.com/nbd168) | OpenWrt wifi-scripts 的修正 `c1ce215cb`，`a76c58d21` 以 Co-authored-by 署名 |
| Eliott PXL（没有 GitHub 账号） | DeeJayMX/mu300-linux `330b4f9d` 的作者：LTE 时间提前量，经 dikeckaan/mu300-linux#547 移植，`dc1fcd0e` 以 Co-authored-by 署名 |
| [@Xiaol1n173](https://github.com/Xiaol1n173) | 问题报告，提交 `0c63d0a4` 中致谢 |
| [@eamonxg](https://github.com/eamonxg) | OpenWrt 面板相关工作，提交 `d2aea7dc` 中致谢 |
| [@33333s](https://github.com/33333s) | U30 Pro 硬件适配的逐文件来源，见 [Pro 硬件来源](platforms/ums9632/docs/U30PRO-PORT.zh-CN.md) |

## 工具与自动化

部分提交由 github-actions[bot]、Claude、Codex 和 ZCode (GLM) 署名或共同署名。

## 已知的署名差异

- 5 个来自 f5x-safe PR #72 的提交，作者邮箱是占位地址 `test@gmail.com`，GitHub 会把它们关联到一个无关账号。修正它需要重写之后的全部历史，所以没有改动。
- dikeckaan 的部分提交使用另一个邮箱，在 GitHub 上显示为匿名。作者把这个邮箱添加到自己的账号后即可合并显示。
- `a180e8ca`、`0ae8b997`、`836eb678`、`32d16ecc` 采用了上游作者的代码或实测数据，推送时提交里还没有 `Co-authored-by`。不重写已推送的历史，署名记在上面的“按上游审查采用的改动”表中。
