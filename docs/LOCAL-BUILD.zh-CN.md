# 本地构建与打包规范

本机 Agent 的完整操作指南见 [AGENT-BUILD.zh-CN.md](AGENT-BUILD.zh-CN.md)。
Windows/固件在本机完成；Apple Silicon App 可按用户授权使用上游 macOS CI 原生重编，下载后仍须通过源码指纹校验。

本仓库维护分支为 `minikano-openwrt-feats`。不变更上游、分支及提交历史。
本地任务统一走受版本控制的 `tools/build-release.py`；不得复制/执行旧的
`work/` 日期 worker，或通过字符串替换拼接另一份发布流程。

## 固定目录

| 内容 | 位置 |
| --- | --- |
| Linux 构建工作区 | 本机既有 `/home/kano/openwrt-build`，不迁移 C 盘 |
| 内核/SDK 编译缓存 | 原有 WSL 目录或 Docker volume，不新建重复源码树 |
| 输入登记 | `tools/build-layout.json`，另一台机器用 `--config` 显式指定 |
| 打包 staging | 工作区 `package-work/mu300-release/<series>/assembly` |
| 正式发布 | 仓库 `release/<task>/` |
| 任务日志/状态 | `out/build-logs/<task>/`、`out/build-state/latest.json` |
| 临时文件 | 工作区 `tmp/mu300-release-*`，单步结束自动删除 |
| Windows/macOS 安装器 | `installer/artifacts/windows`、`installer/artifacts/macos-arm64` |

登记表显式引用当前已经存在的输入，包括相邻 `mu300-linux/work` 的固件/工具，
以及本仓库旧安装包中的维护工具。它们尚未迁移，所以不能当成垃圾删除。
路径记录不意味着另复制一份；缺失时报错，不会随机寻找旧包替代。

## 使用方式

在 WSL 内进入当前仓库，使用当前 Linux 用户的 `~/openwrt-build`；sudo 时必须
明确 `--workspace /home/kano/openwrt-build`。当前只有一条内核发行线
`mu300-6.18`（Linux 6.18 LTS；7.x 内核 2026-12-07 起暂时拿掉，以后再议）；共享固件继续在运行时区分 MU300/F50/V50/U30 Air，
不为每台机器重复构建同一份镜像。

```sh
python3 tools/build-release.py plan --profiles all
python3 tools/build-release.py check --profiles all
python3 tools/build-release.py package --profiles all
python3 tools/build-release.py status
```

`plan/check` 只读，验证固件/工具入口、内核与完整模块配套、Wi-Fi/block-mount
缓存，以及 Windows/macOS 安装器源码指纹。输入过期即停止，不启动编译或复制 root。
内核产物配套校验不能证明当前内核源码已经被编译；仍需核对变更范围。

编译有变更的依赖或内核时，使用固定日志与互斥入口，显式设置原构建器参数：

```sh
python3 tools/build-release.py run --label wifi -- sh openwrt/build-hostapd.sh
python3 tools/build-release.py run --label iwinfo-ap-scan -- sh openwrt/build-iwinfo-ap-scan.sh
python3 tools/build-release.py run --label block -- sh openwrt/build-block-mount.sh
# 内核：run --label mu300-kernel -- <现有构建命令>
```

内核继续复用现有 Docker volume 和 `upstream/build.sh` / `build-modules.sh`，
禁止临时克隆或导出另一份内核树。主机程序（各系统的安装器和 ADB）不进各机型的发行包，
只在组通用包时由 `tools/fusion-host-set.py` 准备一次（见下面“安装器”一节）。

## 组装与清理边界

组装复用原 `tools/build-openwrt-tf-magisk.sh`，不改 Magisk/桌面安装流程。
新增的 `MU300_PACKAGE_WORK` 和 `MU300_ROOTFS_OUT_DIR` 仅控制中间文件位置；
未设置时保留原脚本默认行为。现在 rootfs、boot、ramdisk、release JSON、
解压 staging 均能放入固定任务目录，成功后一起清理，不散落根目录。

原 rootfs 构建仍需安装软件包、编译少量辅助程序；不重新编译内核或 GUI。
Wi-Fi/block-mount 先验证缓存，现有构建器命中缓存即复用。
AP 扫描库也必须通过 `iwinfo_apks` 登记路径的源码指纹和校验和检查；
使用既有 OpenWrt SDK 编译，不复制另一套工具链。此用户态库共用于两条
内核发行线；WLAN ko 仍须按各自内核编译，不能跨内核复用。
完成 ZIP CRC、原 manifest 文件校验、单份 boot/rootfs 校验及复制 SHA-256
核对后，清理本机型 staging。全部发行线通过且源码未变，才把隐藏的
`.building-<task>` 目录改名为正式目录，写入 `BUILD-RUN.json`。

失败保留现场，状态为 failed；隐藏目录不是发布包。确认不再需要现场后：

```sh
python3 tools/build-release.py clean-staging --profiles mu300-6.18
```

只删除固定目录内带匹配所有权标记的 staging，拒绝符号链接、越界和仍有挂载
的目录。源码、对象、下载缓存、设备备份、当前安装器和旧发布包不自动清理。
历史遗留缓存应单独盘点处理，禁止例行 `docker system prune` 或删除 volume。

E5 与 MU300 工具共用工作区 `locks/openwrt-release.lock`，防止同时读写共享
SDK/源码缓存；staging 与日志按仓库分开。旧脚本直接执行无法受此锁保护，
所以本地构建必须经过固定入口。CI 的独立 runner 不受本规范改变。

## 镜像软件包升级

两条组包路径用同一套规则，把官方底包里旧的软件包升到审阅过的版本：
`openwrt/build-rootfs.sh` 在构建容器里做，UMS9632 的 `u30pro-package.py dependencies()` 在预备根上做。
工具是 `tools/package-upgrades.py`，审阅清单是 `openwrt/package-upgrades.json`（2026-12-06 起，R3）。

- 时机：所有 `apk add`（包括本地构建的包）之后，任何改已装文件的步骤之前。
  改文件的步骤有 wifi-scripts 补丁、LuCI 策略脚本、`stage-flow-offload.py`；先改后升级的话，升级会把改过的文件覆盖回去。
- 升级不运行软件包脚本（`apk upgrade --scripts=no`，两条路径相同）。被升级包的 `/etc/uci-defaults/*` 留到设备首次启动执行；
  `record` 发现被升级包的 uci-defaults 不在根里就停下。MU300 构建容器里另外补上新版本要求的用户（`*.rusers`），
  alternatives 由 `package-upgrades.py alternatives` 处理。原因见 [FINDINGS](FINDINGS.md) 2026-12-18 一节：
  脚本在构建容器里运行时，15_odhcpd 找不到 `/etc/board.json`，会关掉 LAN 的 DHCP。
- 不升级的包：
  - `kernel` 和 `kmod-*`：保留基础系统的内核记录，见 [自编内核的 APK 配套](NATIVE-KERNEL-APK.zh-CN.md)。
  - world 里锁定的包：本地构建的 hostapd/wpad、wifi-scripts、libiwinfo、block-mount、lpac 和 Aurora 按校验和锁定，base-files、libc 按版本锁定。
  - 清单 `hold` 里的包，每项写明原因。目前有 ucode 一组（libucode 2026.07.09 的正则锚点按行匹配，见 `tests/test_ucode_whole_match.py`）
    和 dropbear（新版会拒绝权限过宽的 `authorized_keys`，见下面的 target 软件源）。
- 遇到下面几种情况，构建停下来：
  - 计划里出现清单没写的包，或版本和清单不同。官方源每天在变。
  - 新加的包装成了别的版本。
  - 要升级的包和本地构建的包同源，例如官方 `iwinfo` 动了、而我们自编的 libiwinfo 没动。这时应先用新源码重编本地包。
- 停下时，计划和数据库留在输出目录（MU300：`<rootfs>.package-upgrades.plan`、`.apk-installed`；
  UMS9632：staging 里的 `package-upgrades.*`）。按下面的命令刷新清单，审阅改动、提交后再构建：

  ```sh
  python3 tools/package-upgrades.py refresh --plan <计划> [--db <数据库>] --write
  ```

- 只有 OpenWrt 有审阅清单；`MU300_FLAVOUR=immortalwrt` 不做升级，构建时会打印说明。
- 每个镜像把实际升级记在 `/usr/share/mu300/package-upgrades.json`（包、原版本、新版本、清单哈希、暂缓的包、取自后续小版本的包）。
  发行说明里的软件包表格从发布包生成：

  ```sh
  python3 tools/package-upgrades.py notes --lang zh <发布里任意一个 ZIP>
  ```

  Fusion 发行包（第 2 版）的每个 ZIP 都带全部机型的根文件系统，按机型分列；`--lang en` 生成英文版。
- UMS9632 的依赖记录包含清单的哈希，清单一变，预备根就要用 `u30pro-package.py rebuild-root` 显式重建。
- UMS9632 的 `dependencies` 停在清单上（`check` 或 `record`）或中途失败后，预备根已被改动，标记为
  `dependencies-started`：下一次构建停下，不在这个根上重跑（重跑只会记下剩余的升级）。先刷新清单，再 `rebuild-root`。
  MU300 每次在新容器里从基底镜像开始，没有这个问题。

### target 软件源：后续小版本里的修复

libc、dropbear、mtd 和内核包在 target 软件源里，每个 OpenWrt 小版本各有一份，发布后不再变。所以 25.12.6 的软件源永远看不到
25.12.7 在这里修了什么，而且修复可能不改版本号：两版的 libc 都叫 1.2.5-r5，内容不同。原因和实测见 [FINDINGS](FINDINGS.md) 2026-12-25 一节。

- 清单的 `target` 一节写明小版本、签名密钥、取用的包（`take`：文件名、SHA-256、装好后关键文件的 SHA-256）和不取的包
  （`leave`，每项写原因）。目前只取 25.12.7 的 libc。
- 两条组包路径在所有 `apk add` 之后、升级计划之前安装 `take` 里的包（`package-upgrades.py target`，Pro 用同一个函数）。
  只替换版本相同的包；world 保留底包原来的 `libc=1.2.5-r5`，不留校验和锁定。`record` 核对装好的文件，是旧文件就停下。
- 安装包只下载一次：MU300 放在 `work/target-packages/`（`MU300_TARGET_PACKAGES` 可改），Pro 放在工作区 `cache/target-packages/`。
  之后的构建不需要为它联网。
- 发布前运行下面的命令。它按文件哈希比较两个小版本带签名的 `sha256sums`，列出清单没有写的改动，有就以 1 退出：

  ```sh
  python3 tools/package-upgrades.py target-check
  ```

  MU300 构建也会运行它，但只打印警告（`--warn`），断网或以后出了新的小版本都不会让构建停下。
- 其他软件源会用同一版本号重新编译软件包。2026-12-25 逐个比较过镜像里这样的 18 个包，抽查的 busybox、libcrypto、apk 只差编译日期或 zlib 版本字样，
  不需要跟。

## 已移除的重打包入口

阶段 F（2026-12-02）去掉了差分 OTA、Diff Studio 和 Android 应用。原来给已发布包补工具或
替换安装器的 `add-diff`、`refresh-installers`、`repair-installer` 一并删除。安装器或入口有改动时，
按正常流程重新打包；系统更新一律用全量包。

## 中断批次中已完成的包

另一发行线中断后，无需重编或复制已经完成的 ZIP。使用固定入口单独验收发布：

```sh
python3 tools/build-release.py publish-completed --workspace /home/kano/openwrt-build \
  --profiles mu300-6.18 --source-release /absolute/repo/release/.building-<old-task> \
  --label publish-completed
```

只接受相同工作区中有失败任务记录、且所选构建步骤已完成的本地 pending 目录。
重新核对 ZIP 完整清单、CRC、SHA256 和干净 Git 来源；原版本号、
提交及载荷全部保持，不把旧包冒充当前源码重编。原失败任务日志保留，新的
BUILD-RUN.json 明确列出已完成的所选发行线。未完成的 staging 不会被发布或清理。


## 安装器

installer/ 是本仓库的普通目录，历史由 openwrt-tools 合并而来，不再是子模块。构建方法见 installer/docs/BUILD.zh-CN.md；E5/MU300 的 NV、UFS 身份和启动流程继续分开处理。安装器改动和用到它的固件改动一起提交，不要重新复制一整份安装器。

通用包的主机程序集（G4）按 installer/engine 的 tree 哈希命名，放在 `<workspace>/artifacts/fusion-host/<前 7 位>`，
一个程序集供同一源码的所有发行共用：

1. 推送提交，等 `.github/workflows/gui-native.yml` 跑完：它在 CI 上编译需要 cgo 的 macOS（只有 Apple 芯片）和 Linux 版，
   每个产物带 SHA256SUMS 和 source.json（提交与 installer/engine tree）。
2. `python3 tools/fusion-host-set.py fetch-ci --output DIR`：用 gh 下载同一 installer/engine tree 的 CI 产物。
3. `python3 tools/fusion-host-set.py build --workspace W --ci DIR --platform-tools DIR`：在本机不用 cgo 编译 Windows 版
   （`Fusion-Installer.exe` 和 `fusion-install.exe`），核对 CI 产物的来源和哈希，从 `installer/platform-tools*.json`
   固定的压缩包取出各系统的 ADB（压缩包要事先放进该目录，工具不下载），写出 `host-set.json`。已有的程序集不覆盖。
4. 组包（`tools/fusion-build.py bundle --host-set ...`，或 `fusion-build.py build` 默认取上面的位置）时再次核对
   程序集和当前检出的 tree、platform-tools 清单是否一致，不一致就拒绝，不能改 `host-set.json` 绕过。组包写出同一固件的
   四个包（用户 2026-12-06 决定按系统分包）：`MU300-<版本>-windows-x64.zip`、`-macos-arm64.zip`、`-linux-x64.zip`，
   各带本系统的两个程序（macOS、Linux 包里程序名不带系统后缀）和 ADB；`-device-update.zip` 不带电脑端程序，
   版本索引指向它，设备在线升级整个下载这个包。`--bundles` 可只写其中几个，`--output-dir` 指定目录（默认 `release/`）。

React/Tauri 界面、PyInstaller 后端和 `installer/build.py` 已在 G4 删除；`OPENWRT_GUI_ARTIFACT`、
`OPENWRT_GUI_MACOS_ARTIFACT`、`OPENWRT_GUI_OPTIONAL`、`OPENWRT_INSTALLER_SET` 不再有作用。
Android 应用（OpenWrt-Tools.apk）在阶段 F 删除，发布包不再附带。

## UMS9632 产品（U30 Pro、F50 Pro）

同一个 `tools/build-release.py` 也构建 UMS9632 的两款产品：`--profiles u30pro-6.18`、
`--profiles f50pro-6.18`，两款都写时按顺序构建。一次调用只选一个系列：`all` 仍表示
MU300 的配置，UMS9632 的产品要写明。两个系列共用工作区锁、任务日志（`out/build-logs/`、
`out/build-state/`）和布局文件（`tools/build-layout.json` 的 `ums9632` 一节）。
例如在构建锁下运行平台的源码检查：

```sh
python3 tools/build-release.py run --profiles u30pro-6.18 --workspace <工作区> --label u30pro-native -- \
  sh platforms/ums9632/tools/test-u30pro-native.sh
```

发布检查分组、预备根、内核和分阶段组装见
[UMS9632 产品的本地构建](../platforms/ums9632/docs/UMS9632-BUILD.zh-CN.md)。
