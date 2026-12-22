# 从 Android 切换到 OpenWrt（2026-11-29）

项目自己的两个 Magisk 模块已经删除：`mu300-openwrt-tf`（TF 部署，早已被中止提示取代）和 `mu300-linux-switch`（常驻的“切到 Linux”模块，带 Magisk 的 Action 按钮），连同 `android/magisk/build.sh`、`android/magisk/README.md` 和 `tools/install-magisk-module.sh`。Magisk 作为 root 提供者的用法不受影响（`magiskboot`、传输状态里的 `magisk` 都保留），发布 ZIP 的格式和清单键名（`magisk`、`magisk_layout`）也不变，那是后面阶段的事。

切换逻辑本身保留，只是不再依赖 Magisk。现在从 Android 回到 OpenWrt有四种办法。

## 总览

| | 办法 | 需要什么 | 写入什么 |
|---|---|---|---|
| a | 安装时让 OpenWrt 成为默认系统，用 `mu300-next-boot` 管理 | 无；重启即可 | misc 偏移 0x800 的 32 字节 `bootloader_control` 块；`/etc/mu300/default-boot`；Linux 盘上的 `.mu300/boot-attempts` 计数 |
| b | 桌面安装器的“临时启动已安装的 OpenWrt” | 电脑、ADB、Android root | 仅 misc 偏移 0x800 的 32 字节；先把原来的 32 字节备份到 `/data/adb/openwrt-boot-control/` |
| c | root 命令 `/data/adb/mu300/mu300-linux` | 设备上有 root（Magisk、KernelSU 或 APatch 都行） | 仅 misc 偏移 0x800 的 32 字节 |
| d | UFI-TOOLS 网页面板插件 | 设备上运行 UFI-TOOLS | 仅 misc 偏移 0x800 的 32 字节 |

b、c、d 三种“切换”都只写这 32 字节：目标 Linux 槽优先级最高、`tries_remaining = 2`，Android 槽保持可启动并标记为 successful。LK 据此启动一次 Linux；Linux 启动早期会把 Android 槽的块写回，所以再重启就回到 Android，Linux 起不来时也会自己退回 Android。它们不写 boot、GPT、userdata，也不同步启动链。

## a. 安装时选 OpenWrt 为默认系统

安装器写入的默认启动系统就是 OpenWrt（环境里 `BOOT_OS=openwrt`、`DEFAULT_LINUX=1`），所以安装完成并重启后设备直接进入 OpenWrt，不需要任何 Android 侧工具。

之后在 OpenWrt 里用 `mu300-next-boot` 管理（来自 `rootfs/overlay/opt/mu300/bin/mu300-next-boot`）：

- `mu300-next-boot linux`：Linux 保持默认。每次成功启动后由 `mu300-boot-ok.service` 重新写入 Linux 槽的 `tries = N+1`、`successful = 0`。
- `mu300-next-boot android`：下一次和以后的重启都去 Android。
- `mu300-next-boot attempts [N]`：连续启动失败几次（1 到 6，默认 5）后由 Android 接管。
- `mu300-next-boot status`：打印 misc 里的块。

所以只要 OpenWrt 是默认并且能正常启动，从 Android 回 OpenWrt 就是“重启一次”。如果已经把默认改成 Android，或连续失败后落回了 Android，需要用下面的 b、c、d 之一。

## b. 桌面安装器临时启动已安装的 OpenWrt

命令行菜单第 7 项（`--boot-openwrt`，启动器 `switch-to-openwrt`）和图形界面的“临时启动”方式。实现在 `desktop/boot_control.py` 的 `boot_installed_mu300`：

1. 要求当前 Android 槽可识别，对侧槽的 boot 头是独立的 Linux 镜像（和 Android 的头相同则拒绝）。
2. 只读检查启动链（`android-bootchain.sh check`）。
3. 把现有 32 字节备份到 `/data/adb/openwrt-boot-control/before.*` 并核对校验和，写入新的 32 字节，读回校验，不一致则恢复原值。
4. 重启。原来的默认启动设置不变。

图形界面在检查发现 Linux 槽的启动镜像需要修复时，会先经确认修复该镜像（`boot_recovery`），这一步不属于单纯的切换。

## c. root 命令 `/data/adb/mu300/mu300-linux`

脚本源码是 `tools/android-linux-switch.sh`，发布 ZIP 里仍叫 `switch.sh`（`tf-install-worker.sh` 的 `arm-slot` 步骤运行 `switch.sh --no-reboot`），`bootchain.sh` 来自 `tools/android-bootchain.sh`。

**安装。** 安装器每次成功完成安装后，把它们复制到设备上：

| 设备上的文件 | 来源 | 权限 |
|---|---|---|
| `/data/adb/mu300/mu300-linux` | ZIP 的 `switch.sh` | root:root，0700 |
| `/data/adb/mu300/bootchain.sh` | ZIP 的 `bootchain.sh`（`desktop/bootchain.sh`） | root:root，0700 |
| `/data/adb/mu300/busybox` | ZIP 的 `busybox` | root:root，0700 |

目录 `/data/adb/mu300` 为 0700。带 `.new` 后缀先复制再改名，命令文件最后改名；复制后核对 SHA-256，不一致就报告失败。busybox 是为了不依赖具体的 root 管理器：`mu300-linux` 依次找 `MU300_BUSYBOX`、同目录的 `busybox`、Magisk（`$MAGISKTMP`、`/data/adb/magisk`）、KernelSU（`/data/adb/ksu/bin`）、APatch（`/data/adb/ap/bin`）、`/data/adb/busybox`，最后才是 `PATH` 里的 `busybox`。`bootchain.sh` 按脚本所在目录查找。

这一步在 `desktop/installer.py` 的 `install()` 里：命令行和图形界面都经由它，TF、独立分区重装、空闲区、userdata 镜像和续装等方式成功返回后统一执行。这一步是可选的：失败只会打印带 `WARNING` 的日志，安装结果仍是成功。仍在使用的根目录 `install.sh`/`install.ps1` 过去调用 Magisk 模块安装器，现在做同样的复制（`tools/install-linux-switch.sh`，PowerShell 版在 `install.ps1` 里内联；两者不带 busybox，靠 root 管理器自带的）；`uninstall.sh`/`uninstall.ps1` 会删除 `/data/adb/mu300`，并给旧版本留下的 Magisk 模块打上移除标记。

**使用。**

```sh
su -c /data/adb/mu300/mu300-linux            # 设置并重启到 Linux
su -c '/data/adb/mu300/mu300-linux status'   # 两个槽各是什么，不写入
su -c '/data/adb/mu300/mu300-linux --dry-run' # 打印将写入的块，不写入、不重启
su -c '/data/adb/mu300/mu300-linux --no-reboot' # 设置但不重启（安装器用）
su -c '/data/adb/mu300/mu300-linux bootchain [sync]' # 启动链检查或同步，另行执行
```

写入前它读取现有块，要求魔数 `BCAB`，对侧槽的 boot 是一个镜像且不是 Android 镜像的副本，然后只改槽后缀、两个槽的元数据字节并重算 CRC32（zlib，前 28 字节），写入后读回比较。`bootchain sync` 才会备份并复制 Linux 槽的 uboot、sml、teecfg、trustos、vbmeta，它是另一个子命令。

**核对状态。**

- 事实：离线测试用假的 `by-name` 目录和 busybox 验证了块内容、CRC、对侧槽选择、不触碰 boot 镜像，以及从安装位置（旁边带 `busybox`、不设 `MU300_BUSYBOX`）运行 `status` 和 `--help`；安装步骤的复制和失败处理用假设备做了单元测试。
- 事实：这段切换逻辑原来以 Magisk 模块形式在 MU300（Magisk 30.7，Android 13）上跑过 `status`、`--dry-run` 和切换。
- 事实（2026-12-23，U30 Air，fusion-1.3.2 安装时放下的文件）：经 `su -c` 在 `/data/adb/mu300` 运行 `status`、`--dry-run` 和切换都正常，连续启动失败落回 Android 之后由它回到了 OpenWrt。
- 假设，未在设备上验证：新位置 `/data/adb/mu300` 的文件在其他 root 管理器下可执行（SELinux 上下文取决于管理器的策略）；KernelSU 和 APatch 里的 busybox 路径；安装步骤本身的真机运行。
- 未覆盖：在线缩容安装（Android 里看到的结果是 `pending`，安装在设备重启后离线完成）返回时不是成功，所以不会复制命令。这是已知缺口，需要时可手动复制 `tools/android-linux-switch.sh` 和 `tools/android-bootchain.sh`。

## d. UFI-TOOLS 网页面板插件

`android/ufi-tools/mu300-system-switch.js`，打包进发布 ZIP 的 `extras/android/openwrt-system-switch-plugin.js`。它通过 UFI-TOOLS 自己的 root shell 执行，不需要 Magisk。操作语义是选择下次启动已安装的 OpenWrt，保持原来的默认启动策略；写入前验证原控制块的格式、CRC、Android successful 状态、对侧镜像头等，细节见 [`SYSTEM-SWITCH-PLUGIN-20261016.zh-CN.md`](SYSTEM-SWITCH-PLUGIN-20261016.zh-CN.md)。同样只写 misc 偏移 0x800 的 32 字节，不挂载根文件系统，不写 boot、GPT 或启动链。

## 删除和移动的文件

| 原路径 | 现状 |
|---|---|
| `android/magisk/mu300-openwrt-tf/`（`customize.sh`、`locale.sh`、`module.prop`） | 删除。ZIP 里的 `module.prop` 和只会中止的 `customize.sh` 由打包脚本内联写出（`tools/build-openwrt-tf-magisk.sh`、`platforms/ums9632/tools/u30pro-package.py`）；`locale.sh` 只被已删除的 `customize.sh` 使用，不再打包 |
| `android/magisk/mu300-linux-switch/`（`action.sh`、`customize.sh`、`module.prop`、`system/bin/mu300-linux`、`bootchain.sh`） | 删除。`bootchain.sh` 原本是 `tools/android-bootchain.sh` 的逐字节副本，现在直接取后者 |
| `android/magisk/mu300-linux-switch/switch.sh` | 移到 `tools/android-linux-switch.sh` |
| `android/magisk/webui-plugins/mu300-system-switch.js` | 移到 `android/ufi-tools/mu300-system-switch.js` |
| `android/magisk/build.sh`、`android/magisk/README.md`、`tools/install-magisk-module.sh` | 删除 |

两个树（根和 `platforms/ums9632/`）同样处理。`platforms/ums9632/tools/build-openwrt-tf-magisk.sh` 和 `make-release.sh` 是 Pro 构建不运行的旧脚本，为了平台树合并暂时保留，其中仍引用已删除的路径，不要运行。
