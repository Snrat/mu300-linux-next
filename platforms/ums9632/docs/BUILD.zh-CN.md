# 从公开源码构建 U30 Pro 固件

支持 Linux x86_64；Windows 可使用 WSL2 的 Ubuntu。构建不需要连接设备，
不需要个人分区备份、NV、其他固件仓库或 GitHub 登录。

发行载荷在安装期从目标机获取启动模板、固件和基带配置。安装器子模块和三平台
安装器由同一源码提交构建；验证会比对源码指纹和文件摘要。
缓存位于 `{workspace}/artifacts/openwrt-tools/<提交前7位>/`，与 E5 使用相同目录规则。
Fusion 的完整源码出包命令及原生安装器的构建入口见 [Fusion 交付说明](../../../docs/FUSION-DELIVERY.zh-CN.md)。

## 准备主机

Ubuntu 24.04 安装依赖：

```sh
sudo apt-get update
sudo apt-get install -y git python3 build-essential clang llvm lld cmake ninja-build \
  pkg-config bc bison flex libelf-dev libssl-dev libncurses-dev rsync cpio \
  xz-utils zstd lz4 patch curl ca-certificates openssl file kmod busybox \
  docker.io qemu-user-static binfmt-support g++-aarch64-linux-gnu binutils-aarch64-linux-gnu \
  python3-pil python3-lz4
```

启动 Docker。构建中的 ARM64 OpenWrt 容器使用
QEMU/binfmt；安装上述软件包后可执行 `sudo update-binfmts --enable qemu-aarch64`。
WSL2 也可以使用已启用 WSL 集成和 ARM64 模拟的 Docker Desktop。

## 克隆并构建

命令在仓库根目录运行，入口是仓库唯一的 `tools/build-release.py`（MU300 的配置也用它，
一次调用只选一个系列）：

```sh
sudo python3 tools/build-release.py build --profiles u30pro-6.18 --workspace "$HOME/openwrt-build" --jobs 4 --label public-build
```

`--profiles u30pro-6.18` 构建 U30 Pro。F50 Pro（MU3356）使用同一仓库的独立机型配置
`--profiles f50pro-6.18`；两款顺序构建时两个都写。`--profiles all` 表示 MU300 的配置。
F50 Pro 的实机验收状态见 [F50PRO-PORTING.zh-CN.md](F50PRO-PORTING.zh-CN.md)，
源码／构建入口接入不代表全部硬件已经验收。

默认工作区为 `~/openwrt-build`。首次构建需要下载、解压及编译依赖；后续使用同一
工作区增量构建，不再复制 Linux 源码、SDK 或根文件系统。最终 ZIP 和 SHA-256
位于 `platforms/ums9632/release/`，日志位于仓库根 `out/build-logs/`，最新状态位于
`out/build-state/latest.json`。

完整根文件系统的组装需要 root 权限，以保留系统文件的所有者和访问权限；因此
构建命令使用 `sudo`，并在提权前展开当前用户的工作区路径。不要改用另一个 HOME
再创建一套缓存。只读 `check`／`status` 不需要提权。

只准备依赖时使用 `bootstrap`；依赖准备后可以只读检查：

```sh
sudo python3 tools/build-release.py bootstrap --profiles u30pro-6.18 --workspace "$HOME/openwrt-build" --jobs 4
python3 tools/build-release.py check --profiles u30pro-6.18 --workspace "$HOME/openwrt-build"
python3 tools/build-release.py status --profiles u30pro-6.18
```

可用 `--workspace /absolute/path` 明确选择工作区。以 root/sudo 调用时应明确传入
原有工作区，避免因用户 HOME 不同再下载一份缓存。

## 输入从哪里来

所有默认下载 URL 和 SHA-256 固定在
[`tools/public-inputs.lock.json`](../tools/public-inputs.lock.json)：

| 输入 | 公开来源 |
| --- | --- |
| Linux 6.18.71 | kernel.org 官方源码归档 |
| OpenWrt 根文件系统 | OpenWrt 25.12.6 官方下载站 |
| ARM64 musl 工具链 | 先从 OpenWrt 25.12.6 官方下载站取，失败时改用中科大、清华镜像站，都按同一个 SHA-256 核对 |
| json-c / libubox / ubus / UCI 开发库与头文件 | 从 OpenWrt 对应版本的公开源码归档编译，供链接使用；不替换系统运行库 |
| BusyBox | busybox.net 官方源码，本仓库编译为静态 ARM64 程序 |
| AT 传输和硬件服务、屏幕程序 | 本仓库和已固定的原生源码，现场编译 |
| 启动模板、AIC 固件和基带 XML | 安装时直接提取自目标机，并按选定机型核验 |
| Aurora 主题 | 作者公开的固定版本 APK |
| Windows / Mac / Android 安装器 | 固定子模块提交生成的原生构建产物，使用源码指纹校验 |

构建会校验下载文件及提取成员，复核安装器文件和源码指纹。失败即报告具体输入，
不会读取旁边的 E5/MU300 目录、旧安装包、个人备份或任意其他缓存来填补缺失项。
安装器二进制来自对应原生平台的构建；Linux 不伪造 macOS App，APK 不包含私钥。
安装器源码始终通过 `installer/` 子模块公开；需要修改安装器时，应在相应原生
平台重编并更新所选构建输入的版本及校验值。

历史原生输入保留用于离线测试。精简包、来源和逐成员摘要见
[`devices/u30pro/build-inputs/README.md`](../devices/u30pro/build-inputs/README.md)。

实际安装从**目标设备本身**读取 Android 槽的 boot / vendor_boot / init_boot / dtbo，
保留其 DTB、启动容器和槽位关系。由这些输入构造的启动镜像仅供该次设备安装使用。

## 已有维护机的缓存

已有维护机可以显式选择仓库根的 `--config tools/build-layout.local.json`，文件通过
`"extends": "build-layout.json"` 在自己的 `ums9632` 一节覆盖本机缓存、已登记内核源或编译器位置。
它不进入 Git，不是其他用户的必要输入，也不会被默认自动选中。
本机 `/home/kano/openwrt-build` 的操作规则见
[UMS9632-BUILD.zh-CN.md](UMS9632-BUILD.zh-CN.md)。

刷新已经打过包的根文件系统不依赖旧 ZIP 是否还在；仍核对工作区归属、系统基底、
机型、当前源码、Image/模块及原生运行程序。失败的下载或组包现场保留供排查，
不自动清理用户备份、历史包或编译缓存。
