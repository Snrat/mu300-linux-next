# Fusion 通用安装版交付与验收

[通用载荷规范](FUSION-PAYLOAD.md)

## 模块

- 共享安装器负责设备识别、包校验、写入前预检和恢复记录。默认发行包包含 Windows x64 安装器和 Linux 命令行入口。Apple Silicon macOS 原生安装器由完整发行选项启用，共用后端源码。Android 应用在阶段 F 删除。
- MU300 构建通过 Linux 6.18.71 生成通用启动载荷。安装器从目标机收集原厂 Android 的启动镜像、启动控制块、SC2355 配置和基带运行文件。TF 和内置分区使用同一份经过核验的私有暂存文件。
- U30 Pro 和 F50 Pro 使用 Linux 6.18.71。两款共用已编译内核和只读依赖缓存，分别准备根文件系统。设备的三个启动容器、DTB、基带 XML 和 AIC8800 固件在安装期验证。F50 Pro 的卡位映射及初始化仍走原生适配器。
- 两条内核线使用同一版本的 Linux 源码归档，分别应用 UMS9620 和 UMS9632 的板级适配。用户空间基于 OpenWrt 25.12.6 `armsr/armv8`。软件源中的官方 `kmod` 依赖保持该发行版的记录，设备实际加载同次构建生成的原生模块。
- Pro 的 `u30pro-nodes` 和 `u30pro-watchdog-keeper` 由同次编译的 `kernel.release` 决定，组包会核对辅助程序的内核版本。
- 本版提供全新安装、指定已有 OpenWrt 独立分区重装、可验证的断点续装。重装按确认的范围替换 OpenWrt 文件系统及其配置。阶段 F 起，升级一律用签名的完整发行包：设备网页“系统更新”、设备命令 `fusion-update` 和电脑端安装器的 `--update`/`--rollback`，见 [设备端全量更新](FUSION-UPDATE.zh-CN.md)。

## 准备构建环境

完整构建需要 Linux x86_64 或具备 Linux 容器支持的 WSL2、Python 3.11 以上、Podman 或 Docker，以及保留目标根文件系统属主所需的权限。Linux x86_64 原生运行内核交叉编译器、OpenWrt SDK 和获取无线监管数据库的容器。

MU300 和 Pro 的根文件系统组装在 ARM64 OpenWrt 容器内调用目标版 `apk`、`uci`、`ucode` 和 BusyBox。x86_64 宿主用 QEMU 用户态和 `binfmt_misc` 执行这些程序。Fedora 上可只装 ARM64 用户态包并确认注册。

```sh
sudo dnf install qemu-user-static-aarch64
sudo systemctl restart systemd-binfmt
ls /proc/sys/fs/binfmt_misc/*aarch64*
```

Fedora 上用已有的 Podman 时传入 `--container-engine podman`。Fusion 在当前构建进程内适配镜像导入和缓存卷重复创建，并让绑定挂载保留现有 SELinux 标签。编译和组包阶段需使用同一容器引擎。Ubuntu 24.04 构建机也可使用下列 Docker 配置。

```sh
sudo apt-get install -y git python3 python3-venv build-essential clang llvm lld cmake ninja-build \
  pkg-config bc bison flex libelf-dev libssl-dev libncurses-dev libasan8 libubsan1 busybox \
  rsync cpio xz-utils zstd lz4 patch curl ca-certificates openssl file kmod \
  docker.io qemu-user-static binfmt-support python3-pil python3-lz4
sudo update-binfmts --enable qemu-aarch64
```

Fedora 的宿主编译依赖可通过以下软件包准备。工作区缓存中的 OpenWrt 工具链负责目标程序和目标库的 C/C++ 编译，宿主 Clang/LLD 负责 Pro 内核。

```sh
sudo dnf install git python3 gcc make cmake clang llvm lld bison flex m4 \
  elfutils-libelf-devel openssl-devel pkgconf-pkg-config binutils bc \
  cpio patch xz zstd lz4 kmod curl ca-certificates python3-pillow python3-lz4
```

一次发布有同一固件的四个包（G4 起，按系统分包）：`MU300-<版本>-windows-x64.zip` 顶层放 `Fusion-Installer.exe`
（图形界面，默认）和 `fusion-install.exe`（命令行），`-macos-arm64.zip`（只支持 Apple 芯片）和 `-linux-x64.zip`
顶层放 `Fusion-Installer` 和 `fusion-install`，各带 `tools/` 下本系统一套固定版本的 ADB；`-device-update.zip`
不带电脑端程序，版本索引指向它，设备在线升级整个下载这个包。发布里还附一份扩展合集 `fusion-extensions-bundle.zip`（发布说明里叫“功能拓展包”，从发布 `extensions`
复制），不单独附扩展包。四个包来自主机程序集
（`tools/fusion-host-set.py`）：Windows 版在构建机上不用 cgo 编译，macOS、Linux 版取 `gui-native.yml` 对同一
installer/engine tree 编好的 CI 产物，ADB 从 `installer/platform-tools*.json` 固定的压缩包取出。各机型的发行包不带主机程序。
用户不需要 Python 或 platform-tools。设备内执行的 ARM64 工具和固件仍走固件构建与校验流程。

**R1（`fusion-1.0.0`）只发便携版。**电脑端原生安装器和 OpenWrt-Tools.apk 不在 R1 内，由阶段 G 的 Go 安装器取代。

命令行安装器 `fusion-install` 运行后先给菜单（图形界面的分区相同）：

1. 安装 OpenWrt 并保留 Android 数据，也可用 `--install` 直接进入；
2. 卸载 OpenWrt，空间还给 Android，也可用 `--uninstall` 直接进入；
3. 升级已安装的 Fusion OpenWrt（经 SSH，保留设置），也可用 `--update` 直接进入（R2 起）；
4. 回退到设备保留的上一版本，也可用 `--rollback` 直接进入（R2 起）；
5. 其他，进入命令行安装器。

3 和 4 不需要 ADB，只连 OpenWrt 的 SSH（默认 `root@192.168.77.1`，`--host` 可改），过程见 [设备端全量更新](FUSION-UPDATE.zh-CN.md)。升级时已装的扩展包会在新系统里重新安装；设备取不到扩展索引时，可以用 `--extension FILE` 一起提供，见 [扩展包设计](EXTENSIONS.zh-CN.md)。

1 和 2 由安装器的 Go 引擎直接执行（R2 的便携版用 Python 后端和 `fusion_driver.py`，G4 起不再随包发布，只留作对照参考）：

- **加密 F2FS 设备**：安装时由 Android 内核在线缩小数据分区，卸载时把空间扩回。原厂 U30 Air 等机型都是这种情况。
- **确认**：先显示计划，输入 yes 后才开始。
- **拒绝格式化**：后端提议格式化 Android 时，这条路径一律停止，设备不做改动。
- **记录和续接**：记录和备份放在 `fusion-state/`，中断后用 `--resume 记录号` 继续。

命令行安装器在 userdata 加密时只能格式化 Android 后安装，保留数据要用 1。

主机程序集的做法见 [本地构建](LOCAL-BUILD.zh-CN.md) 的“安装器”一节和 [代理构建](AGENT-BUILD.zh-CN.md) 第 2 节。
CI 和构建机用同一提交，`git rev-parse HEAD:installer/engine` 一致；组包时程序集的 tree 或 platform-tools 清单与
当前检出不符就拒绝。

在 Linux x86_64 源码根目录执行。可以在主机程序集准备好之前先编译，准备好后使用相同源码提交和工作区组包
（`--package-only` 默认取 `<工作区>/artifacts/fusion-host/<tree 前 7 位>`，也可用 `--host-set` 指定）。最终 ZIP 和 SHA-256 位于 `release/`。

```sh
fusion_workspace="$PWD/out/fusion-build-workspace"
sudo python3 tools/fusion-build.py build --workspace "$fusion_workspace" --container-engine podman --jobs 4 --compile-only
sudo python3 tools/fusion-build.py build --workspace "$fusion_workspace" --container-engine podman --package-only
```

主机程序集已准备好时也可省略阶段选项，一次完成编译和组包。已有三款同一源码提交的内层安装 ZIP 时，可用 `bundle --host-set <程序集>` 组装这四个包。见 [整合说明](FUSION-INTEGRATED.zh-CN.md)。

默认工作区中的 OpenWrt SDK 提供 ARM64 C/C++ 工具链。Fusion 用它编译 BLE 解码器和 MU300 根文件系统的静态辅助程序。已有 Linux 6.18.71 源码缓存在工作区时，可在 Pro 子树运行内核构建，独立核对 Image 和模块。

```sh
cd platforms/ums9632
python3 tools/build-release.py run --workspace "$fusion_workspace" --profiles u30pro-6.18 \
  --label fusion-pro-kernel -- python3 tools/u30pro-build.py kernel --jobs 4
```

## 离线验证

本次验证通过三种载荷的原厂文件提取、启动镜像组装、TF 安装及内置分区重装模拟。
缺少原厂文件、校验失败、换设备或更换载荷都会中止。普通文件模拟还覆盖了 Pro
的两种槽位方向、写入中断后的恢复，以及重装续接时跳过已完成的写入。

Fedora 上使用工作区的 Python 3.13 和匹配的 OpenWrt `ucode` 模块运行全量测试。
基带和旧 OTA 测试用临时 ext4 执行属主及扩展属性校验，其他用例使用普通宿主机
环境。测试入口和依赖见 [测试说明](../tests/README.md)。源码构建、三端原生产物
和真机验收仍待实际环境完成。

在源码根目录运行下列测试。它们使用模拟 ADB、临时目录或普通文件作为分区。Pro 启动回退夹具使用宿主机 BusyBox 和 LZ4。Windows、macOS 与 Android 的完整原生构建及 UI 烟测依赖对应工具链。

```sh
PYTHONPATH=tests python3 -m unittest test_fusion_integration test_fusion_bundle \
  test_generic_device_payload test_tf_reliability test_build_release
OPENWRT_MU300_SOURCE="$PWD" python3 -m unittest discover -s installer/tests -p test_fusion_native.py
python3 platforms/ums9632/tests/u30pro_boot_adapter.py
PYTHONPATH=tests python3 -m unittest test_fusion_host_set test_fusion_sign
```

## 统一上机验收

1. 在原厂 Android 留存当前槽、设备型号、分区布局和起始容量。备份需要保留的 OpenWrt 配置与插件数据。每台设备选择自己的文件，保存设备指纹和备份校验。
2. 解压通用 ZIP，在 Windows 上打开 `Fusion-Installer.exe`，命令行 `fusion-install.exe` 也走一遍；Linux 版在 WSL 里走无线 ADB 和 SSH。macOS 版只有 CI 上的构建和测试，没有实机。校验型号、目标磁盘和容量。分别验证单设备、两台在线设备、无线 ADB 及未授权 ADB 的处理。
3. 首先用可替换的 TF 卡验证对应产品。先用缺失或不可读取的原厂输入验证安装中止，比较 GPT、boot 和 misc 的前后读数。恢复正常输入后再运行实际写入，在安装日志中核对写入和回读。
4. 在独立的 OpenWrt 分区测试首次安装及重装。重装前导出所需配置，核对确认页只指向已有 OpenWrt 区域。观察 OpenWrt 首次启动、Wi‑Fi、USB 网络、卡位和持久配置。核对 Android 数据及原槽可启动。
5. 用可恢复的测试方法中断各个阶段。校验错机、错槽、变更 Android 构建、改包及改变分区边界会中止。验证已回读确认的 OpenWrt 根写入可从原事务继续，尚未确认的写入需要人工检查恢复记录。
6. 单独验收正常切回 Android，以及 Linux 多次启动失败后的自动回退。恢复时以安装器导出的原设备记录和读回结果为依据。独立分区重装替换的是 OpenWrt 内容，旧 OpenWrt 设置和文件从事先导出的备份恢复。
7. 按 U30 Air、M3、F50/V50、U30 Pro、F50 Pro 分别记录版本、机型、安装方式、失败和恢复结果。通过当前实机范围后再标记可刷发行版。
