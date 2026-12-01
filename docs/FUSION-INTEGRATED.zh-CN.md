# MU300 Fusion 0.1.0-preview.3

一条源码集成分支，包含三个项目各自的源码和 Git 历史。

| 源码位置 | 用途 |
|---|---|
| 仓库根目录 | kanoqwq MU300 平台，U30 Air／M3、F50、V50 |
| `platforms/ums9632/` | kanoqwq Pro 平台，U30 Pro／F50 Pro |
| `upstream/dikeckaan/`（已移出主树） | dikeckaan 的完整源码与待合并 PR 的集成结果，保留原构建入口，供单独对照；保存在标签 `reference/dikeckaan-snapshot` |

根目录与 Pro 目录共用仓库内的 `installer/`，它的历史由 openwrt-tools 合并而来。Pro 侧通过 `platforms/ums9632/installer` 这个符号链接访问它，平台树合并后去掉。各平台继续核验自己的镜像、驱动、启动容器和安装器。两边默认尝试 OpenWrt 5 次，保留现有显式设置。本版安装和重装使用格式 3 通用载荷。详见 [交付与验收](FUSION-DELIVERY.zh-CN.md)。

## 统一构建入口

```sh
python3 tools/fusion-build.py plan
python3 tools/fusion-build.py check --model 'U30 Air' --workspace /path/to/openwrt-build
sudo python3 tools/fusion-build.py build --workspace /path/to/openwrt-build --jobs 4
```

省略型号时处理所有目标。使用多个 `--model` 可选出一组目标；U30 Air 和 M3 会合并到同一次 MU300 打包。机型型号如 MU5352、MU5358 和 MU3356 可以直接传入。按 UMS9620 的 6.18 与 UMS9632 的 6.18 调用现有构建器。工作区输入与默认路径不同的，传入 `--mu300-config` 和／或 `--pro-config`。每个目标先通过原生检查，才开始依次组包。该入口使用已经登记的内核、驱动、软件包与安装器产物。准备这些输入时，请使用各平台原有的编译命令和校验流程。

源码中的 5.4、7.2 和 7.3 入口保留用于对照。上游发布树的旧发布脚本及其更新来源只用于原版对照；默认组包矩阵只包含上述两个适配平台。

## 固件来源

| 内容 | MU300（U30 Air／M3、F50、V50） | Pro（U30 Pro、F50 Pro） |
|---|---|---|
| 基础系统 | 官方 OpenWrt 25.12.6 `armsr/armv8` 根文件系统，加本项目的包和配置 | 同一官方根文件系统，加 Pro 板级工具和配置 |
| Linux 内核 | kernel.org 的 6.18.54 源码，加 UMS9620 设备树、板级补丁及 SC2355 驱动 | kernel.org 的 6.18.54 源码，加 UMS9632 补丁和 AIC8800 SDIO 驱动。硬件适配有 `33333s/U30pro-openwrt` 的逐文件来源记录 |
| 芯片固件与启动输入 | 安装时从目标设备的当前 Android 槽读取原厂启动容器、基带和无线运行文件 | 安装时从目标设备核验 AIC 固件、基带 XML 和启动容器，并生成机型对应的 Linux 启动镜像 |

对应入口见 [MU300 根文件系统](../openwrt/build-rootfs.sh)、[MU300 内核](../upstream/build.sh)、[MU300 原厂文件提取脚本](../tools/mu300-vendor-from-device.sh)、[Pro 构建输入](../platforms/ums9632/docs/BUILD.zh-CN.md)和 [Pro 硬件来源](../platforms/ums9632/docs/U30PRO-PORT.zh-CN.md)。

## 通用安装 ZIP

把同一干净源码提交生成的三个原生安装 ZIP 一起校验并归档：

```sh
python3 tools/fusion-build.py bundle \
  --mu300-zip /path/to/mu300.zip \
  --u30pro-zip /path/to/u30pro.zip \
  --f50pro-zip /path/to/f50pro.zip
```

默认在 `release/` 输出通用 ZIP 和 SHA-256 校验文件。通用 ZIP 保留三份机型载荷，体积约为三份 ZIP 之和。Windows 版用 `bundle --windows-only` 组包，附带 Windows 原生入口和 Linux Python 入口。完整组包附加 Apple Silicon Mac 和 Android 原生入口。用户解压后按 `START-HERE.md` 启动，入口读取已授权的 Android ADB 设备身份，只解包匹配的载荷。连接多台时可传入 `--serial`，用 `--extract-only` 可只校验和解包。Linux 命令行入口需要 Python 3.11+ 和本机 ADB。安装器继续按机型检查并确认实际写入。

## 提交与 PR

[逐条集成清单](FUSION-PR-STATUS.md)记录所有 30 个开放 PR 的原始 SHA 和处理结果。直接合入的提交是本分支祖先；其余 14 个开放 PR 的原始 head，连同已改写合入的 dikeckaan/mu300-linux#398，以 ours 策略合并为父提交，文件树不变，作者名单见 [CONTRIBUTORS.md](../CONTRIBUTORS.md)。按平台改写的部分单列提交并保留作者署名。合并结果还需要完整组包以及不同机型的实机验收。
