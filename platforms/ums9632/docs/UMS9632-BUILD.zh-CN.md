# UMS9632 产品（U30 Pro、F50 Pro）的本地构建

统一入口见[本地构建与打包规范](../../../docs/LOCAL-BUILD.zh-CN.md)：仓库根目录的
`tools/build-release.py` 同时负责 MU300 和 UMS9632 的配置，一次调用只选一个系列，命令都在仓库根目录
运行。本文记录 UMS9632 两款产品的细节。其他用户首次构建请按 [BUILD.zh-CN.md](BUILD.zh-CN.md)；
下面的 `/home/kano` 是维护机的既有缓存，不是公开构建的必要条件。

这里构建 U30 Pro（MU5358）和 F50 Pro（MU3356，不是旧 F50/UMS9620），不是 MU300/F50/V50/U30 Air；
不能使用它们的 Image、模块、SC2355 固件或单 boot 安装布局。硬件代码来自[移植记录](U30PRO-PORT.zh-CN.md)。
两款共用同一份已核验的 UMS9632 内核及对象缓存，机型配置和 SIM 拓扑独立。
`--profiles u30pro-6.18` 构建 U30 Pro，`--profiles f50pro-6.18` 选择无屏、无电池的 MU3356 布局；
两个都写时按顺序构建，用同一个受锁定的根 staging 切换明确配置，不会复制第二份完整根或内核树。
不能同时在该 staging 组装两个机型。使用 `run` 手动执行 sources/finish/package/canonical_boot/
test-u30pro-root.py 时，同样须给 runner 指定对应的 `--profiles`，它会传递 UMS9632_MODEL。

## 固定环境

| 内容 | 路径 |
| --- | --- |
| 源码 | 本仓库；平台文件在 `platforms/ums9632/` |
| Linux 工作区 | /home/kano/openwrt-build |
| 已有 Linux 6.18.70 源码 | 工作区 sources/u30pro-linux-6.18.70 |
| 已有独立对象缓存 | 工作区 objects/u30pro/release |
| 默认公开输入登记 | 仓库根 `tools/build-layout.json` 的 `ums9632` 一节、`platforms/ums9632/tools/public-inputs.lock.json` |
| 本机缓存覆盖 | 仓库根 `tools/build-layout.local.json`（忽略，不自动选择；`extends` 根布局，只在自己的 `ums9632` 一节写要改的键） |
| 原生输入归档 | `platforms/ums9632/devices/u30pro/build-inputs/`（普通 Git 文件） |
| 提取后的模板与板级资源 | 工作区 cache/u30pro-inputs/templates、artifacts/u30pro-board |
| 固定版本原生安装器产物 | 工作区 artifacts/openwrt-tools/<固定提交前7位>（公开 Release 下载并校验，与 E5 共用） |
| 日志 / 状态 | 仓库根 `out/build-logs/`、`out/build-state/` |
| 后续正式交付 | 内层 ZIP 在 `platforms/ums9632/release/`，合并后的 Fusion 包在仓库根 `release/` |

原生构建输入归档随仓库提供，逐成员校验后将通用启动模板提取到
工作区 `cache/u30pro-inputs/templates/`，不再访问原作者的私有 Release。
安装器仍以目标设备自己的启动容器和槽位生成镜像。
缺失输入必须报出，不能从 MU300 或 E5 包里补一个相似内核/根。
登记的现成对象缓存不等于新源已编译；修改驱动后要重编 Image 和完整模块。

## 检查与离线测试

在 WSL Ubuntu-22.04 执行：

```sh
cd <仓库根目录>
python3 tools/build-release.py build --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --jobs 4
python3 tools/build-release.py check --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build
python3 tools/build-release.py run --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label u30pro-native-regression -- \
  env U30PRO_CHECK_JOBS=2 taskset -c 14,15 nice -n 19 ionice -c 3 sh platforms/ums9632/tools/test-u30pro-native.sh
```

`check` 校验源文件来源、显式输入、公开启动模板及其摘要；不访问实机。
测试使用合成 PTY 和临时目录，不连接真实 AT 端口或 NV。

`build` 在组装根目录之后分两组运行发布检查，每组通过后在工作区 `state/u30pro-release-checks/`
各记一份输入：

- 源码检查 `test-u30pro-native.sh`、`u30pro_boot_adapter.py`：输入是仓库源码树、安装器、
  内核 Image 和准备好的根目录的软件包数据库（`lib/apk/db/installed`，只用作 ARM64 运行环境）。
  这些检查不读所选机型，U30 Pro 和 F50 Pro 装的软件包相同，所以同一次构建里第二个机型沿用
  第一个机型的记录，不再重跑。
- 根目录检查 `test-u30pro-root.py`：另加机型和准备好的根目录内容（不含打包时写入的
  `release.json`、`image-version` 和 OTA `current.json`），每个机型都运行。

`test-u30pro-native.sh` 的约 60 项检查彼此独立（各自的临时目录、容器和套接字），由
`platforms/ums9632/tools/parallel-checks.py` 同时运行，默认 4 项（8 项时 podman 争用曾让一项容器检查失败），`U30PRO_CHECK_JOBS` 可改；每项的输出在结束后
整段打印，出现失败后不再启动新的检查。`test-u30pro-root.py` 中目标 Python 下的 8 组单元测试
各用一个容器，每次最多同时运行 4 个（8 个同时跑时，一个依赖退出时限的用例曾经超时）。

下次构建输入完全相同时跳过对应的组，日志写明沿用的记录；每一步通过时日志记下用时。
设 `U30PRO_FORCE_TESTS=1` 强制两组都重跑。源码有未提交改动时照常运行，不写记录。

内核编译入口（需要重编时再运行）：

```sh
python3 tools/build-release.py run --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label u30pro-kernel -- \
  taskset -c 14,15 nice -n 19 ionice -c 3 python3 platforms/ums9632/tools/u30pro-build.py kernel --jobs 2
```

内核 builder 在登记的现有源/对象树增量构建，使用 U30 Pro 配置断言。
不会寻找原作者 `/home/sunyi` 路径，不新克隆 Linux，也不创建第二份根文件系统。
`--configure-only` 可仅解析配置，但仍修改登记的配置/准备树，必须经过 `run`。
不要直接运行 native 参考目录中的历史 builder 或尝试它未导入的旧流水线。

## 发布状态

U30 Pro 采用 MU300 mu300root 容器，根文件系统内是 /openwrt，绝不采用参考库
的独立 overlay 或固定扇区。动态三镜像只适配启动硬件，原 Android 槽不写入。

准备依赖后的固定根 staging 分阶段操作：

```sh
python3 tools/build-release.py run --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label runtime -- python3 platforms/ums9632/tools/u30pro-runtime.py
python3 tools/build-release.py run --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label sources -- python3 platforms/ums9632/tools/u30pro-package.py sources
python3 tools/build-release.py run --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label root -- python3 platforms/ums9632/tools/u30pro-package.py finish
python3 tools/build-release.py run --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label native-boot-test -- python3 platforms/ums9632/tests/u30pro_boot_adapter.py
python3 tools/build-release.py run --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label target-root-test -- python3 platforms/ums9632/tools/test-u30pro-root.py
python3 tools/build-release.py package --profiles u30pro-6.18 --config tools/build-layout.local.json --workspace /home/kano/openwrt-build --label u30pro-release
```

首次且 staging 不存在时，先在 runner 中运行 bootstrap、dependencies；不能在准备根
上重新解包基础归档。sources 仅刷新本工具所管理的源/模块；finish 物化配置和服务。
失败的 package staging 保留供检查，不得手动覆盖。发布只包含一个 rootfs 和一个
规范 boot，实际设备三镜像在电脑端使用本机模板构造。

Windows/macOS 安装器复用公开 Release 中经源码指纹和文件摘要校验的
固定产物；变化才重编，绝不调用旧目录的构建 worker。Android 应用在阶段 F 删除。

也支持与 E5/MU300 相同的 `OPENWRT_GUI_ARTIFACT`、
`OPENWRT_GUI_MACOS_ARTIFACT` 显式输入。
本机三仓库安装器提交一致时，也可显式指向某个已验证的共用产物目录；
默认由公开 Release 下载，不需要 E5 仓库或被 Git 忽略的 `installer/artifacts/`。
只构建一次，不复制 SDK、Cargo、
Gradle 或整份原生工具。每项仍独立校验当前源码与哈希，
校验失败不会改选默认目录；未指定的项目才使用 `build-layout.json` 登记的本仓库默认值。

不迁移到 C 盘，不重复 SDK/node_modules/Cargo/根文件系统，不自动删除缓存、
旧包、设备备份或失败 staging。Mac 安装器需原生 macOS CI 时再使用已获授权的
上游 CI，不寻找用户不存在的 Mac Agent。

## 2026-11-02 完整安装包构建记录

当前安装器产物登记到本仓库 installer/artifacts，Windows/Android 本机原生构建，
macOS 使用固定 installer 提交的 Apple Silicon CI，三者均先校验源码指纹，不能
从旧包复制 EXE/APK 冒充新构建。完整安装包不再使用 preview1 文件名后缀；这不
等于已完成所有硬件验收。

复用已有 Rust target 时，要确认当前 Android 项目 generated/ 下存在 TauriActivity.kt、
WryActivity.kt 等官方生成类。切换工作区后若 Cargo 复用了旧目录的生成步骤，可对
既有生成类更新时间戳，触发原版 build.rs 重生成；不要复制或修改第三方模板。
Windows C/D 跨盘 Kotlin 缓存报 different roots 时，本次构建通过进程环境设置
ORG_GRADLE_PROJECT_kotlin.incremental=false 和
ORG_GRADLE_PROJECT_kotlin.compiler.execution.strategy=in-process，不改全局 Gradle
设置、不清 SDK/依赖缓存。命令和回执保留在 out/build-logs/。

固定 staging 重新收录源码用 sources，接受 root-ready 和 packaged 状态；随后 finish。
刷新前核对缓存归属、OpenWrt 基底及 U30 Pro 机型标记，不依赖上一版 ZIP 是否仍在原目录。
Image.wrapped 若属于旧 Image，先检查并运行
clean-staging，仅清本工具拥有的组包/包装输出，再由 canonical_boot 重生成。

若已确认准备根被撤回的构建策略修改（例如生成式内核 APK 记录），可在同一
runner 中显式执行 `tools/u30pro-package.py rebuild-root`，再执行
`dependencies`、`sources`、`finish`。该操作先检查归属、完成状态、基础归档和
挂载，仅重新创建固定 `package-work/u30pro-release/`；不删除源码、对象、下载、
原生产物或历史发布，也不在准备根上覆盖解包。正常打包不自动调用此操作。

`dependencies` 安装完成后在 staging 写 `dependencies.json`，记录官方基底 SHA-256、
执行 apk 的目标镜像和 `PACKAGES` 清单。之后每次构建在编译内核前、`sources` 和
`package` 中核对这份记录：记录缺失、无法读取或与当前输入不同（增删软件包、换镜像、
换基底、清单顺序变化）时停止，并列出差异，要求按上一段显式 `rebuild-root` 后重新构建。
准备根按产品各有一份（`package-work/u30pro-release/`、`package-work/f50pro-release/`），
需分别在 `--profiles u30pro-6.18`、`--profiles f50pro-6.18` 的 runner 中执行。
发布前的根目录检查另外核对 `PACKAGES` 中的每个软件包都已安装并在 world 中。
起因：`44ba4868` 把 WireGuard 加入清单，此前建立的准备根被后续构建沿用，
U30 Pro 和 F50 Pro 镜像一直没有 WireGuard（B1 对比时发现）。

`dependencies` 只在刚解包的官方基底上从头跑到尾一次：开始前核对准备根的
`lib/apk/db/installed` 与基底归档里的完全相同；`apk update` 之后、第一次改动软件包
（`apk add`）之前把 `state.json` 记为 `dependencies-started`，跑完才改为
`dependencies-installed`。中途失败或被打断（例如 `apk upgrade` 已经升级、
`package-upgrades.py record` 才停下）的根保留这个标记，之后的 `dependencies`、
编译内核前的核对、`sources` 都停下，要求先按 staging 里的 `package-upgrades.*`
刷新清单（若停在清单上），再显式 `rebuild-root`；`rebuild-root` 接受这个状态。
起因：fusion-1.3.2 构建时 `record` 失败，下一次构建在已升级的根上重跑 `dependencies`，
计划里只剩几项，U30 Pro 镜像的升级记录只有这几项，构建却通过了
（docs/G5-REGRESSION.zh-CN.md，fusion-1.3.2-try1）。
