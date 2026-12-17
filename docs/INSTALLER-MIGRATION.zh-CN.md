# 安装器迁移：现有 OpenWrt 安装的磁盘特征（G9a）

2026-12-04。计划步骤 G9a 的调查结果：安装器要先卸掉设备上的其他 OpenWrt，再装 Fusion，
不保留旧配置。本文只记录三类来源在磁盘和 Android 侧留下的痕迹、现有卸载器已经接受的证明，
以及给 G9b（识别与证明）、G9c（卸载后安装）的建议。2026-12-05 用户定下的做法见 7.5，
第 7 节已按它改写。

## 0. 依据与边界

- 全部是离线阅读：本仓库历史、`reference/dikeckaan-snapshot`（5b1b84e41e7e）里的
  `upstream/dikeckaan`、仓库里已有的 OpenF50 提交，以及 GitHub 上公开仓库的说明和
  Release 列表（`gh` 只读）。没有连接设备，没有下载任何固件、rootfs 或样本。
- 现有卸载器按 `refactor/b-extensions` 83e2056a 阅读：Python 后端
  `installer/backend/uninstall*.py`、`install_evidence.py`、`mu300_region.py`，
  Go 引擎 `installer/engine/internal/evidence`、`removal`、`probe`。
- 文中“已确认”只指代码或文档里能直接看到的事实；没有一条经过实机验证。
  “推测”“需要样本”另外标出。
- 真实 CID、序列号、磁盘 GUID 不写进本文和仓库；样本也一样（见第 8 节）。
- 2026-12-04 补充了 4.3（33333s 现行的 U30 Pro 固件），依据是 33333s 的三个公开仓库，同样只读查看，没有下载文件。
- 2026-12-17 按 dikeckaan/mu5358-linux 的源码（1820c8bc，2026-11-03：`boot/init`、`installer/mu5358-install.sh`）更正了 C6：
  原文说它会因命令行的 `loglevel=5` 被拒绝并说明原因，实际不会。更正后的做法见 7.6 G9d，同样没有经过实机验证。

### 0.1 标签更正

任务说明把 `v2026.10.16` … `v2026.11.23` 当作本项目 Fusion 之前的版本。核对后不是：

| 标签 | 提交 | 作者 | 说明 |
| --- | --- | --- | --- |
| `v2026.10.16`、`-2`、`-3` | a5b9bd7d、f810d4ba、cfea7ea9 | Tan Wei | sadpig/OpenF50 的 Release |
| `v2026.10.17` | 0d9dab45 | Tan Wei | 同上 |
| `v2026.10.19` … `v2026.11.23`（6 个） | 都是 4902943f（2026-10-18） | Tan Wei | 同上；之后每周自动发版，代码没有变 |

这些是轻量标签，只能从 OpenF50 分支（`remotes/openf50/OpenF50`）到达，和 `gh release list -R
sadpig/OpenF50` 的 10 个 Release 一一对应。它们因此归入第 4 节（第三方移植），而不是第 2 节。

本项目 Fusion 之前的版本是：

- MU300（UMS9620）：kanoqwq/mu300-linux 的 `minikano-openwrt-feats`，到 494958b5（2026-11-27）为止；
  Fusion 基线提交 cc6ccf1f 的父提交就是它。
- U30 Pro（UMS9632）：kanoqwq/u30pro_openwrt，到 37bba73a（2026-11-27）为止；基线提交 b7cae0c9 的父提交。
- 两个仓库都没有 GitHub Release 或标签（`gh release list` 为空）。用户拿到的是包内安装器：
  `desktop/installer.py`（OpenWrt-Installer）、子模块 openwrt-tools 的图形安装器（494958b5 固定在 e59c3f3）、
  根目录 `install.sh` / `install.ps1`、Magisk 模块。下文按这些安装方式而不是按版本号整理。

## 1. 共同背景

三类来源都从 dikeckaan/mu300-linux 分出来，共用一套启动方法：

- **A/B 槽**：Android 留在当前槽，Linux 写进另一槽。只改另一槽的 boot（U30 Pro 是 boot、vendor_boot、
  init_boot 三个容器）和 misc。
- **misc**：偏移 2048 的 32 字节 AOSP `bootloader_control`（魔数 `BCAB`）。安装时给 Linux 槽最高优先级
  （0x2f：优先级 15、剩 2 次、未成功），Android 槽 0x9e（优先级 14、1 次、已成功），Linux 启动失败自动回 Android。
  “默认启动 Linux”时 OpenWrt 每次启动后自己重新设好，失败计数在根文件系统的 `.mu300/boot-attempts` / `boot-tries`。
  0..2047 是 BCB（恢复模式命令区），普通安装不写。
- **启动链同步**：安装器把 Linux 槽的 uboot、sml、teecfg、trustos、vbmeta 换成 Android 槽的同名分区
  （`android-bootchain.sh sync`），先备份再回读。所以装过的设备上两槽启动链相同，Android 本身不受影响。
  Fusion 现在的安装也照样同步（`installer/engine/internal/service/device_session.go`，G6c-2 前在 `internal/mu300/android.go`）。
- **容器布局**：一个 ext4，系统放在子目录 `/openwrt`、`/openwrt-luci`、`/ubuntu`，
  `/.mu300/boot-os` 选择启动哪个。
- **裸区域起点**（以 512 字节扇区计）：最后一个分区结束之后的下一个 4096 扇区边界
  `(last_end/4096+1)*4096`（即 2 MiB 对齐，起点总在 last_end 之后）；最早几版用固定偏移
  27762098176 字节（第 54222848 扇区）。

## 2. 来源 A：本项目 Fusion 之前的版本

### 2.1 安装方式与落盘位置（494958b5）

| 方式（入口） | OpenWrt 根在哪里 | GPT 改动 | Linux 槽 boot 的模式 |
| --- | --- | --- | --- |
| 独立分区，未分配空间（`--part`，`free_write`） | GPT 新条目 `mu300root`，ext4 标签 `mu300root` | 加一个条目 | `part` |
| 独立分区，离线缩容保数据（`--part`，`install-part`） | 同上，紧跟在缩小后的 userdata 之后 | userdata 缩小 + 加条目（启动后离线做） | 先 `install-part`，完成后不变 |
| 独立分区，格式化 Android（`prepare`） | 同上；准备阶段分区首扇区是 `MU300-PART-PREPARED-V2 <token>`，续装后才是 ext4 | userdata 缩小 + 加条目 | `prepare`，续装后 `part` |
| 重装（`--reinstall-part`）、续装（`--resume`） | 已有 `mu300root` | 无 | `part` |
| userdata 镜像（`--data`，实验性） | 文件 `/data/mu300linux/openwrt.ext4`（ext4 标签 `mu300root`），开机经 loop 挂载 | 无 | `data-image` |
| TF（`--tf`，或 Magisk 模块 `mu300_linux_tf_deploy`） | TF 卡第一个分区或整卡，ext4 标签 `mu300sd` | 内置存储无 | `sd` |
| 根目录 `install.sh` / `install.ps1`（继承上游） | 裸区域（第 1 节的起点），标签 `mu300root`，无 GPT 条目；或 SD `mu300sd` | 无（腾空间时缩 userdata） | 上游 boot（含本项目 init） |
| U30 Pro 图形安装器（openwrt-tools） | UFS 上 GPT `mu300root`，`/openwrt` 容器 | 加条目，或在线缩容后加条目 | 原生三容器，`etc/mu300/platform`=`u30pro` |

`desktop/boot_image.py` 的模式还有 `legacy`（沿用原 init 的自动查找，`root_target=auto`），
Fusion 之前的代码里没有调用它的入口；Fusion 的 `mu300_update.py`、`boot_recovery.py` 仍认这个值。

### 2.2 Linux 槽 boot

- 原厂 64 MiB boot v4 模板：内核不动，命令行改为 `loglevel=5`，在原 ramdisk 后追加一段 LZ4 cpio，
  保留 AVB 尾部（`desktop/boot_image.py` 的 `build`）。不能超过 48 MiB（持久日志从这里开始）。
- 追加段里的文件：`init`（`boot/init` 加桌面分支）、`etc/mu300-desktop-root-mode`（上表的模式）、
  `etc/mu300-desktop-storage.sh`、`etc/mu300-internal-ext4.sh`、`etc/mu300-storage.sh`、
  `etc/part-prepare.sh`、`etc/part-progress.sh`、`etc/install-part.sh`、`etc/ext4-geometry.sh`、
  `usr/share/mu300-gpt`、`repair/`（e2fsck/fsck.f2fs 和 musl）、`etc/misc-bc-slot-{a,b,a-trial,b-trial}.bin`；
  缩容时另有 `etc/mu300-desktop-identity`，格式化路线另有 `etc/mu300-desktop-prepare`。
- `init` 里保留了 `boot/init` 的 `is_mu300root()`、`find_root_offset()`（见 6.3 的发现）。
- U30 Pro：`init` 以 `# U30PRO-MU300 storage bootstrap` 开头，boot、vendor_boot、init_boot 成套生成
  （`installer/docs/U30PRO-BOOT.zh-CN.md`）。

### 2.3 根文件系统里的标记

| 路径（相对 ext4 根） | 内容 | 写入者 |
| --- | --- | --- |
| `.mu300/boot-os` | `openwrt` | 各方式 |
| `.mu300/boot-attempts`、`.mu300/boot-tries` | 失败上限（默认 5）、计数 | 各方式 |
| `boot/kernel`、`boot/installed.kernel` | 内核系列（5.4 / 6.18 / 7.2） | 各方式 |
| `openwrt/etc/mu300/default-boot` | `linux` | 各方式 |
| `openwrt/etc/mu300/desktop-mode` | `part`、`data-image`、`sd` | 桌面安装器 |
| `openwrt/etc/mu300/platform` | `u30pro` | U30 Pro |
| `openwrt/etc/openwrt_release` | `DISTRIB_ID='OpenWrt'` | rootfs |
| `.mu300/bootchain/<日期>/` | 被替换的 Linux 槽启动链备份 | `tools/android-install.sh` |

### 2.4 Android 侧留下的文件

| 路径 | 来源 | 现有卸载器是否清理 |
| --- | --- | --- |
| `/data/local/tmp/mu300-desktop-<随机>/`（含 `work/bootchain-backup`） | `desktop/installer.py`；代码里没有看到删除 | 否 |
| `/data/mu300linux/openwrt.ext4`、`openwrt.ext4.backup` | `--data` | 否 |
| `/data/mu300linux/part-install.conf`、`part-install.img.gz`、`device-files.tar` | 缩容安装中途；成功后由离线脚本删除 | 否 |
| `/data/adb/modules/mu300_linux_switch/` | 根目录 `install.sh` 有 Magisk 时装入 | 否 |
| `/data/adb/modules/mu300_linux_tf_deploy/`、`/data/local/tmp/mu300-tf-install/` | Magisk TF 部署（安装后删掉载荷，模块目录和脚本留下） | 否 |
| `/data/local/tmp/mu300-install.env`、`mu300-bootchain-backup/` 等 | 根目录 `install.sh` | 否 |

电脑侧的 `legacy-backups/`、`transaction.json` 不在设备上，卸载不依赖它们
（`installer/docs/UNINSTALL-DEVICE-BASED.zh-CN.md`）。

Fusion（2026-11-29 起，decc1781、b676d6e2）不再装 Magisk 模块，改为
`/data/adb/mu300/{mu300-linux,bootchain.sh,busybox}`；切换 misc 时备份在 `/data/adb/openwrt-boot-control/before.*`。

### 2.5 卸载怎样恢复 Android

- `mu300root` 分区（含 U30 Pro）：现有卸载事务，见第 6 节。
- userdata 镜像：没有 GPT 改动，恢复只需三步：确认镜像未被 loop 占用后删除文件（以及 `.backup`），
  Linux 槽 boot 换回 Android 的 boot，misc 设回 Android 槽。现有卸载器不认这种安装（没有 root 条目，`existing` 为假）。
- TF：内置存储上只有 Linux 槽 boot、启动链和 misc 被改过；还原 boot 和 misc 即可。TF 卡上的 `mu300sd`
  要不要清空是单独的决定（D3：清 TF 用 `ERASE`）。
- 未完成的 `prepare` / `install-part`：不是完成的安装，应先续装或由用户明确放弃，不能当迁移来源。

## 3. 来源 B：上游原版安装器（dikeckaan/mu300-linux）

依据：快照 `upstream/dikeckaan`（2026-11-28 并入，`installer/docs/MU300-UPSTREAM-UNINSTALL.zh-CN.md`
另核对过上游 56f3c1c8）。2026-12-05 复查确认：快照就是上游 main `833616a6` 加当时开放 PR 的集成结果，之后上游没有新提交，
最新正式版仍是 `v2026.11.02.1`。上游 Release 从 `v2026.09.17` 到 `v2026.11.02.1` 共 64 个（含一个测试内核预发布），
布局随版本变过：

### 3.1 布局

| 布局 | 位置与识别 | 说明 |
| --- | --- | --- |
| 裸区域（当前） | userdata 后、最后分区之后的下一个 4096 扇区边界；ext4 标签恰为 `mu300root`；无 GPT 条目 | `tools/storage.sh` 的 `region_probe` |
| 裸区域（最早几版） | 固定 27762098176 字节 | 32 GB 机型上这个偏移在盘外；`region_on_disk` 先查 |
| 腾空间后的裸区域 | 32 GB 机型 userdata 填满全盘：`keep` 在线缩 F2FS，`reset` 改表后由原厂恢复清空 Android；之后区域紧跟在 userdata 后，仍无 GPT 条目 | |
| 装进 GPT `mu300root` | 本项目安装器建的分区（上游称“另一个安装器的”），上游可以把系统装进去（`IN_PART=1`），卸载时只清内容、不删条目 | 上游 init 的 `find_gpt_root` |
| SD | TF 卡第一个分区或整卡，ext4 标签 `mu300sd`；内置区域里另放 `.mu300/root-on-sd` 让 init 先等卡 | |
| 系统目录 | `/ubuntu`、`/openwrt`、`/openwrt-luci`，可以并存；最早的 Ubuntu 直接放在 ext4 根（`WIPE_LEGACY`） | |

上游也会探测 `/data/mu300linux/openwrt.ext4`，只作为“另一个安装器的镜像”（`FOREIGN_IMAGE=1`），自己不建。

### 3.2 启动链与 Android 侧

- Linux 槽 boot：v4，命令行 `loglevel=5`，AVB 尾部保留；ramdisk 有 `etc/mu300-device`、`etc/mu300-trial-guard`、
  `etc/mu300-storage.sh`、`etc/misc-bc-slot-*.bin`，`init` 有 `is_mu300root()`、`find_root_offset()`、`find_gpt_root`；
  没有 `etc/mu300-desktop-root-mode`。快照的构建器另写 `etc/mu300-linux-slot`；本项目 Fusion 前后的构建器都不写，
  较早的上游版本是否写没有逐版核对，所以不能拿它当必备特征。
- 启动链同步可选（`SYNC_BOOTCHAIN`）。备份在根文件系统 `.mu300/bootchain/<日期>/`，
  Magisk 路线默认在 `/data/adb/mu300-bootchain/<日期>/`。
- Android 侧：`/data/adb/modules/mu300_linux_switch/`（开关模块和安装 zip 用同一个 id）、
  `/data/adb/mu300-install.conf`、`/data/adb/mu300-linux-password.txt`、`/sdcard/mu300-install.conf`、
  `/sdcard/Download/mu300-install.conf`、`/data/local/tmp/mu300-*`、`/data/local/tmp/mu300root`（挂载点）、
  `/data/local/tmp/mu300-web/`（网页安装器）。
- 根文件系统标记：`.mu300/boot-os`、`boot-attempts`、`boot-tries`、`root-on-sd`、`bootchain/`；
  `<系统>/etc/mu300/` 下的 `default-boot`、`device-model`、`hotspot.conf`、`image-version`、`image-manifest.gz`、
  `image-packages`、`user-packages`、`orphaned-config`、`adb_keys` 等。

### 3.3 上游自己的卸载（对照用）

`uninstall.sh`：misc 设回 Android 槽 → Linux 槽 boot 复制成 Android 槽的 boot → 按选择全量或快速清除区域
（GPT `mu300root` 只清内容）→ 可选清 SD 前 64 MiB → 删 `/data/local/tmp` 下的残留。
只有用户再输入 `ERASE` 才把空间还给 userdata，而且是重置 Android。它不还原启动链，不删 Magisk 模块，
不删 `/data/adb` 下的配置。

## 4. 来源 C：第三方移植

### 4.1 OpenF50（sadpig/OpenF50，仓库里已有）

dikeckaan e7aa46ac（2026-10-15）的分支，独立仓库（不是 GitHub fork），10 个 Release 见 0.1。
布局与分叉时的上游相同，所有名字换成 openf50：

| 项目 | OpenF50 | 上游 |
| --- | --- | --- |
| 内置 ext4 标签 | `openf50root`（11 字节） | `mu300root` |
| 位置 | 同一裸区域规则：下一个 4096 扇区边界或 27762098176；没有 GPT 根条目 | 另支持 GPT `mu300root` |
| SD 标签 | `openf50sd` | `mu300sd` |
| 标记目录 | `.openf50/`（`boot-os`、`boot-attempts`、`boot-tries`、`root-on-sd`、`boot-lock`） | `.mu300/` |
| 系统目录 | `/ubuntu`、`/openwrt`、`/openwrt-luci` | 同 |
| boot 命令行 | `loglevel=5` | 同 |
| ramdisk | `etc/openf50-device`、`etc/openf50-linux-slot`、`etc/openf50-trial-guard`、`etc/misc-bc-slot-*.bin` | `etc/mu300-*` |
| init 查找函数 | `is_openf50root()`、`find_root_offset()` | `is_mu300root()`、`find_root_offset()` |
| Magisk 模块 | `openf50_linux_switch` | `mu300_linux_switch` |
| Android 侧 | `/data/adb/openf50-install.conf`、`/data/adb/openf50-bootchain/`、`/sdcard/openf50-install.conf` | 对应的 mu300 名 |

另外两点：
- OpenF50 有“锁定 Linux”（`openf50-next-boot lock`，init 的 `lk_locked`）：Linux 槽在 misc 里标为已成功，
  不再自动回 Android。这样的设备要先手动切回 Android，现有的槽位检查（Android 槽健康、优先级不低于另一槽）才会通过。
- OpenWrt 内容带品牌、内置 PassWall/iStore；`openwrt_release` 的 `DISTRIB_ID` 在仓库里没有看到被改（推测仍为 OpenWrt）。

现有卸载器完全不认：`Discover` 只接受标签恰为 `mu300root`；即使给了区域，boot 也会因为
init 没有 `is_mu300root()` 且没有桌面模式文件被拒绝。

### 4.2 其他候选（只看了公开说明，没有下载）

| 仓库 | 机型 | 说明中的落盘方式 | 与现有证明的关系 |
| --- | --- | --- | --- |
| Quan-0505/f50-openwrt | F50 | 基于上游 v2026.11.02.1 的 LuCI 镜像重新打包，经 `mu300-update` 离线更新装到已有上游安装上 | 容器和 boot 是上游的：被当作 B 接受 |
| yjy116/OpenWrt-CI-ZTE-F50 | F50 | 组装 `mu300-openwrt-rootfs.tar.gz` 和 7.2 内核，经上游安装器或 `mu300-update` 安装 | 同上 |
| dalong5/u30air-openwrt | U30 Air | 上游安装的 rootfs 恢复归档（不是安装器） | 同上 |
| mi179/mu300-linux | — | 上游说明的副本 | 同上 |
| maybe-kefka/mu3350s-openwrt | F50 MU3350S、U30 Air | F50：TF `mu300sd`；U30 Air：收缩 userdata 出 8 GiB 内置 `mu300root` 区域（清 Android）；锁 BL 机型用离线生成的 TrustOS AVB 补丁，U30 Air 经 BROM 刷第三方 root 包 | TF 不认；区域可能被当作 B；启动链被改过，需要样本 |
| Ximingyue200/mu300-1t-ufs | U30 Air 1 TB（UFS） | 改包后的本项目 Fusion 前安装包；UFS 上最后分区之后的裸区域，经 loop 挂载，按 `part` 处理 | 4096 字节扇区上的区域，boot 和区域关系不明，需要样本 |
| dikeckaan/mu5358-linux | U30 Pro（MU5358）；它只查平台是 UMS9632，所以 F50 Pro、M3 Pro 上也可能有 | 上游的姊妹项目，单次试启动。根是标签为 `mu5358root` 的 ext4，有两种位置：userdata 之后没有 GPT 条目的空间（起点是 userdata 结束处**向上取整**到 4096 扇区，正好对齐时就是结束处，不是上游 MU300 的下一个边界），或 2 GiB 的原厂分区 `fulldumpdb`；两处都有时先启动 `fulldumpdb` 的。可用区最后 1 MiB 是它的日志，不属于文件系统。`boot_b` 只换内核，沿用原厂启动头和命令行，没有 ramdisk；init 在 `init_boot_b`（首行 `#!/mu/busybox sh`） | 只认出，不代为卸载（7.6 G9d，D70）；`fulldumpdb` 是原厂分区，卸载不能删条目 |
| 33333s/U30pro-openwrt | U30 Pro | U30 Pro 端口的参考仓库（现已 404）：固定 LBA、userdata 前 8 GiB、A/B 更新窗口、reserve2 设置存储、u30prodata（`platforms/ums9632/docs/U30PRO-PORT.zh-CN.md`）。现在发布的固件见 4.3 | 完全不认；现行固件的布局见 4.3 |

其中前四个在磁盘上就是上游安装，只是 rootfs 内容不同；后四个各有自己的布局或启动链改动。

### 4.3 33333s 的 U30 Pro 原生固件（2026-12-04 补充）

本仓库 U30 Pro 硬件适配的原始作者 33333s 仍在发布自己的 U30 Pro（MU5358）OpenWrt 固件，
它和本项目的 U30 Pro 支持是两套系统。依据都是公开仓库，只读查看，没有下载任何文件：

- `33333s/firmware`：固件发布仓库。`mu5358/` 下是 `mu5358-openwrt-<版本>-a.enc`、`-b.enc`
  （p559-s145 到 p563-s149，每个约 17 MB；`-a` 给正在运行 B 槽的设备，`-b` 给运行 A 槽的），
  以及设备在线更新读取的 `index.enc`。文件全部加密，README 写明保留一切权利，所以内容没有分析，也不能使用。
- `33333s/u30pro-store`（MIT；内核模块按 GPL-2.0）：这套固件的 apk 软件源。README 写明内核是
  kernel.org 的 Linux 6.12.94 加 U30 Pro 移植补丁，并按固件版本列出每次内核构建的 build id
  （p540 到 p564）。
- `33333s/openwrt-tools`（MIT，kanoqwq/openwrt-tools 的分支）：提交 2c896c46（2026-11-02）
  新增 `backend/u30pro.py`，就是这套固件的电脑端安装器。下面的布局都出自它的说明和常量（已确认，代码阅读）。

**布局：**
- OpenWrt 只在一个 A/B 槽的三个启动分区里：`boot`（64 MiB）、`init_boot`（8 MiB）、`vendor_boot`（100 MiB），
  根文件系统在内存里。
- 不改分区表，不动 userdata，没有 TF 卡，没有 Magisk 模块，也没有本项目的 `mu300root` 或上游的裸区域。
- 写入的是设备当时没在用的那个槽，原厂 Android 留在另一个槽。
- 设备地址是 `192.168.25.1`。
- 设置保存在哪里没有核对：旧参考仓库用 `reserve2` 和 `u30prodata`（见上表），现行固件的根在内存里，
  设置一定另有存放处，需要样本确认（推测）。

**安装方式：**
- `spd`：Unisoc 下载模式，经 `spd_dump`，分两次会话：
  - 第一次备份除 userdata、cache、blackbox 以外的所有分区，在电脑上核对分区表和 A/B 控制块；
  - 第二次写入三个镜像，回读后设为启动槽，再重启。
- `adb`：已 root 的原厂 Android 经 ADB 备份，用 `dd` 写入三个分区并回读，把 misc 里的 BCAB 切到那个槽，再重启。
- `restore`：经 SPD 用它自己做的备份恢复两槽的启动分区和 misc。备份按刷机包的格式（`partition.xml`、`check.json`）
  只保存在电脑上，设备上没有。
- 它的“NV 修复”会写 `nr_downloadnv_a/b`。迁移不做任何 NV 操作。

**现有卸载器：** 完全不认。它没有 `mu300root` 条目，也没有可证明的裸区域；那个槽的 boot 既不是本项目的，也不是上游的。

**迁移建议：**
- 这一类比 4.1 的 OpenF50 简单：系统只占另一个槽的三个启动分区，恢复不需要改分区表、不需要维护启动、也没有离线阶段。
- **恢复：** 把 Android 槽的 `boot`、`init_boot`、`vendor_boot` 复制到另一个槽并回读，再把 misc 设回 Android 槽。
  这与现有原生卸载“把当前槽的 vendor_boot、init_boot、dtbo 复制到另一槽”的做法同类。这套安装器不写 `dtbo`，
  所以也不用改它。
- **之后：** 按全新安装装 Fusion。Fusion 的 U30 Pro 安装同样写那个槽的三个启动分区，另加 `mu300root` 分区。
- **识别和证明（需要样本，之前不处理）：**
  - 要确认的特征：那个槽三个分区的头、命令行、ramdisk 里的文件和标记；
  - Android 槽是否完好：三个分区是原厂 Android，AVB 尾部完整；
  - misc 的 A/B 控制块状态；
  - 设置分区是否要恢复原状。
- **确认：** 按 7.3 第三方的规则，另设确认词。
- **设备正在运行这套 OpenWrt 时：** 要先回到 Android 才能经 ADB 操作。安装器不替用户改 misc。

## 5. Fusion R1/R2（基线）

`fusion-1.0.0`、`fusion-1.1.0` 用 `mu300root` 分区（含 U30 Pro / F50 Pro 原生容器），现有卸载器就是为它们写的，
U30 Air 上已实测（REFACTOR-RECONCILE、FUSION-HANDOFF）。Fusion 自己仍保留 `--tf` 和 `--data` 安装，
它们与 2.5 的 TF、userdata 镜像同样没有卸载路线。

## 6. 现有卸载器接受什么

### 6.1 找目标（只读）

- 存储清单（`installer/engine/internal/storage`、`backend/storage.py`）：userdata 所在的盘、存储身份、扇区大小；
  `ROOT` = 唯一一个名为 `mu300root`（MU300 家族也查 `e5root`，有两个就报错）的 GPT 分区。
- 没有 `ROOT` 且方式为卸载时，`evidence.Discover`：只在 GPT 空隙里读两个上游起点各 2 KiB；ext4 魔数、
  标签恰为 `mu300root`、块不大于 4 KiB；找到两个就拒绝。`Geometry` 再要求：只有一个 userdata 且它是最后一个分区、
  没有 `mu300root`/`e5root` 条目、起点 4096 扇区对齐且是两个起点之一、大小不少于 4194304 扇区（2 GiB）且 4 KiB 对齐、
  不越过最后可用 LBA。

### 6.2 GPT 条目（`removal.DeviceLayout` / `uninstall.device_layout`）

类型 GUID 为 Linux 文件系统（0FC63DAF-8483-4772-8E79-3D69D8477DE4）、唯一 GUID 非零且不重复、属性为零、
起止 1 MiB 对齐、不少于 2 GiB。紧跟在 userdata 后才把 userdata 扩过去，否则只删条目、空间留作未分配。

### 6.3 安装证明（`evidence.Installation.Inspect` / `inspect_installation`）

1. 内核看到的节点与 GPT 一致；目标空闲（分区：无 holder、不在 mountinfo；区域：没有以该盘为后端的 loop）。
2. Android 另一槽的 boot：大小不小于 48 MiB；`ANDROID!` v4、头长 1584；命令行只含 ASCII，有 `loglevel=5`，
   没有 `e5.` 开头的参数；有 `e5.part_prepare=` 拒绝；`openwrt.uninstall=1`（维护镜像）只对 U30 Pro / F50 Pro 包接受；
   AVB 尾部的原始大小等于载荷结束处。
3. 读 ramdisk 里的 `init`、`etc/mu300-android-slot`、`etc/mu300-desktop-root-mode`、`etc/mu300-desktop-identity`、
   `etc/mu300-desktop-prepare`（普通文件，不超过 256 KiB），分三类：

   | 分类 | 条件 | 根文件系统里要核对的标记 |
   | --- | --- | --- |
   | 原生维护镜像 | `# U30PRO-MU300 storage bootstrap` + 卸载 worker，`etc/mu300-android-slot` 等于当前槽 | `openwrt/etc/mu300/desktop-mode`=`part`、`.mu300/boot-os`、`openwrt/etc/openwrt_release`、`openwrt/etc/mu300/platform`=`u30pro` |
   | 上游 | `init` 同时含 `is_mu300root()` 和 `find_root_offset()` | 标签恰为 `mu300root`；`.mu300/boot-os` ∈ {`openwrt`, `openwrt-luci`}；`<系统>/etc/openwrt_release`；GPT 根时两个上游起点不能再有 `mu300root` |
   | 桌面 | 模式为 `part` 或 `install-part`，没有 `etc/mu300-desktop-prepare`，`init` 引用 `/etc/mu300-desktop-storage.sh` | `openwrt/etc/mu300/desktop-mode`=`part`、`.mu300/boot-os` ∈ {`android`, `openwrt`}、`openwrt/etc/openwrt_release` |

   裸区域只接受“上游”分类，且文件系统大小必须正好等于区域大小。`openwrt_release` 要有 `DISTRIB_ID='OpenWrt'`。
4. ext4 按 inode/extent 只读解析，不挂载。需要日志回放时，在设备锁下重新核对 GPT 和超级块，用 Android 的
   `e2fsck -p -E journal_only`（区域经限定 offset/size 的 loop），然后整套重查。
5. 证明记录：boot 头、ramdisk、超级块和各标记值的 SHA-256，以及 `upstream_os`、`region_header_sha256`、`maintenance`。

**发现（已确认，代码阅读）：上游分类的判据也命中本项目自己的 MU300 boot。**
`desktop/package.py:79` 把 `boot/init` 复制成 `original-init`，`desktop/boot_image.py` 的 `desktop_init`
只替换中间一段，`boot/init:456`、`:464` 的两个函数原样留在 ramdisk 的 `init` 里；Fusion 之前的版本也一样。
所以 U30 Air 等 UMS9620 机型的 `part` 安装实际走的是“上游”分支：不检查 `etc/mu300-desktop-root-mode` 和
`prepare` 文件，标记只查 `.mu300/boot-os` 和 `openwrt_release`。测试用的 `original-init`
（`installer/engine/internal/boot/testdata/desktop-assets/original-init`、`installer/tests` 的桩）不含这两个函数，
所以测试走的是“桌面”分支。U30 Pro 的原生 init 不含这两个函数，不受影响。
目前看到的实际后果只是分类和证明字段不符（这些安装的 `.mu300/boot-os` 只会写 `openwrt`）；
但 G9b 要按来源分别处理，不能再用这两个函数名区分本项目和上游，应以 ramdisk 里有无
`etc/mu300-desktop-root-mode`、`etc/mu300-linux-slot` 等文件区分（第 7 节）。是否改现有代码由引擎重构的会话决定，本次未改。

### 6.4 卸载事务怎样恢复 Android

- 计划前：Android 已就绪且有 root；boot_a、boot_b、misc 存在；读当前槽 64 MiB 原厂 boot 作模板，生成一次性维护镜像
  （Go 引擎只用通用安装包卸载）。
- 确认并备份之后、改动之前：BCB 里有待执行命令就拒绝（`bootonce-bootloader` 除外，只清命令字段；它旁边的 recovery 字段
  只能为空，或恰好是一次没用掉的 fastbootd 请求 `recovery\n--fastboot\n`，保持原样，见 UNINSTALL-PRESERVE-20261030）。
- 离线：维护镜像启动后先写备份 GPT 再写主 GPT，删 `mu300root` 条目（裸区域用版本 4 事务：清掉并回读区域头 4 KiB，
  不造假条目），userdata 只扩到已证明的范围；文件系统扩容（ext4/F2FS 工具，或加密 F2FS 用原厂挂载前扩容）。
  不能保数据时，只有用户对这一份证据指纹输入 `ERASE` 才重置。
- 回到 Android 后：misc 设回 Android 槽（0x9f / 0x1e），Linux 槽 boot 复制成 Android 槽的 boot 并回读；
  U30 Pro / F50 Pro 另把当前槽的 vendor_boot、init_boot、dtbo 复制到另一槽。
- 不处理：启动链（两槽本来就相同，Fusion 安装会再同步一次）、Android 侧的模块和文件。

## 7. 覆盖与缺口

| # | 来源与布局 | 现有卸载器 | 缺口 | 建议 |
| --- | --- | --- | --- | --- |
| A1 | 本项目 `part`（UMS9620，GPT `mu300root`） | 接受（实际走上游分支） | 分类不准（6.3） | A 类，沿用现有事务 |
| A2 | 本项目 U30 Pro / F50 Pro `part` | 接受 | — | A 类 |
| A3 | 本项目 `install.sh` 裸区域 | 接受（与上游相同） | 无法和上游区分（boot 也是上游式的） | 并入 B 的证明，显示为“MU300 裸区域” |
| A4 | userdata 镜像（Fusion 前和 Fusion） | 不接受 | 没有路线 | 新路线：删文件、还原 boot 和 misc，无 GPT 改动（G9c-3 已做） |
| A5 | TF `mu300sd`（Fusion 前和 Fusion） | 不接受 | 没有路线 | 新路线：还原 boot 和 misc；清卡单独问，用 `ERASE`（G9c-3 已做） |
| A6 | 未完成的 `prepare` / `install-part` | 拒绝 | — | 保持拒绝，提示先续装 |
| B1 | 上游裸区域（当前起点 / 旧固定偏移） | 接受（版本 4） | — | B 类 |
| B2 | 上游腾空间后的区域 | 接受（userdata 为最后分区时） | userdata 不是最后分区的设备未见过 | B 类 |
| B3 | 上游装进 GPT `mu300root` | 接受 | — | B 类 |
| B4 | 上游 SD `mu300sd` | 不接受 | 同 A5 | 与 A5 共用路线（G9c-3 已做） |
| B5 | `boot-os` = `ubuntu`，或只有 Ubuntu | 拒绝 | 不是 OpenWrt | 接受（7.5）：列出系统，删 Ubuntu 要输入 `ERASE` |
| B6 | `/ubuntu` 与 `/openwrt` 并存，启动 OpenWrt | 接受 | 卸载会连 Ubuntu 一起删，确认页没有说 | 列出容器里所有系统目录；有 Ubuntu 时要输入 `ERASE`（7.5） |
| B7 | Magisk 模块、`/data/adb` 配置、`/data/local/tmp` 残留 | 不处理 | 卸载后仍在 | 迁移时按第 7.4 节清理 |
| B8 | 快照之后的上游版本、UFS 上的区域 | 2026-12-05 复查：快照之后没有新版本；UFS 4K 上的区域布局已知（v2026.11.01.1 起） | 4K 上的卸载路线没有实机验证 | R3 拒绝（7.6 G9b-3），提示先用上游自己的卸载器 |
| C1 | OpenF50 区域 `openf50root` | 不接受 | 识别和证明都没有 | 第三方通用路线（7.5），不另写专门识别器 |
| C2 | OpenF50 SD `openf50sd` | 不接受 | 同上 | 第三方通用路线，与 A5 共用 TF 路线（G9c-3 已做） |
| C3 | 装在上游容器里的第三方 rootfs | 当作上游接受 | 用户看不出是第三方 | 照 B 处理，确认页说明“内容未验证” |
| C4 | maybe-kefka（TF、8 GiB 区域、TrustOS 补丁） | 部分可能当作上游 | 启动链被改，Fusion 装后能否在锁 BL 机型上启动不明 | R3 拒绝并说明原因（7.5）；有样本后再支持 |
| C5 | 1 TB UFS 区域（Ximingyue200） | 不明 | 4096 字节扇区的区域 | R3 拒绝并说明原因（7.5）；有样本后再支持 |
| C6 | dikeckaan/mu5358-linux（U30 Pro） | 不接受 | 1.3.3 及以前认不出：卸载报“没有安装”，新安装不提醒就覆盖它的启动分区 | 按标签认出，卸载和新安装都停下，提示先用它自己的网页安装器卸载（7.6 G9d）；代为卸载要先有装过它的设备 |
| C7 | U30 Pro 参考移植（旧仓库：reserve2、固定 LBA） | 不接受 | 布局与 Fusion 规则冲突 | 不处理 |
| C8 | 33333s 现行 U30 Pro 固件（另一槽三个启动分区，根在内存，4.3） | 不接受 | 识别、证明和恢复路线都没有 | R3 拒绝并说明原因（7.5）；有样本后再做 4.3 的小路线 |

### 7.1 识别（只读）

1. 先收集，不写任何东西：两份 GPT；Android 槽与 Linux 槽；Linux 槽 boot（UMS9632 再加 vendor_boot、init_boot）
   的头和 ramdisk 文件清单；候选根：GPT `mu300root`、两个上游起点（只在 GPT 空隙里读）、TF 第一个分区和整卡的超级块、
   `/data/mu300linux/openwrt.ext4` 是否存在（只 stat）；`/data/adb/modules/*/module.prop` 的 id；misc 2048..2080 和 BCB。
2. 按“容器特征 × boot 特征”的组合分类，每一类都要求两边一致：

   | 类别 | 容器 | Linux 槽 boot |
   | --- | --- | --- |
   | A 本项目 | GPT `mu300root`、`/data/mu300linux/openwrt.ext4`、TF `mu300sd`；`openwrt/etc/mu300/desktop-mode` 与 boot 的模式一致 | ramdisk 有 `etc/mu300-desktop-root-mode`；或 U30 Pro 存储引导 init |
   | B 上游 | 裸区域或 GPT `mu300root` 中标签 `mu300root`，或 TF `mu300sd`；`.mu300/boot-os` ∈ {`openwrt`, `openwrt-luci`} | ramdisk 有设备专用段的 `etc/misc-bc-slot-*.bin`，没有 `etc/mu300-desktop-root-mode`；init 同时有 `is_mu300root()`、`find_root_offset()` |
   | C 第三方（通用，7.5） | 按位置找：上游几何规则下的裸区域（任意 ext4 标签）、userdata 之后的 GPT 条目、TF 第一个分区或整卡；里面至少有一个 Linux 根（`etc/os-release`）。OpenF50 的 `openf50root` / `openf50sd` 就属于这一类 | Linux 槽 boot 不是 Android 的（判断细则在 G9b 实现时定，只用只读检查） |

3. 以下都不处理，只报告看到了什么：两边特征不一致（例如 A 的 boot 配 C 的容器）、多个候选、标签只是前缀相同、
   容器里没有可识别的 Linux 根（没有 `etc/os-release`）、7.5 列出的四种情况、找不到任何特征。
   不按分区名或单个文件下结论。容器里是 OpenWrt、Ubuntu 还是两者都有，都不影响分类（7.5）。
4. A 和 B 的区分只看 ramdisk 文件，不看 init 里的函数名（6.3）。

### 7.2 证明

- 共同部分沿用 6.3、6.4：存储身份、两份 GPT、几何、空闲、超级块和标签、区域大小等于文件系统大小、
  只在证明之后经限定 loop 回放日志、Linux 槽 boot v4 + AVB + `loglevel=5`、Android 槽健康、BCB 无待执行命令。
- A：加上模式相关的标记（`desktop-mode` 与 ramdisk 模式一致；镜像路线还要核对镜像文件的超级块、大小、未被 loop 占用）。
- B：现有规则不变；证明记录写明 `source: upstream`，并列出容器里的系统目录。
- C（第三方通用证明，7.5）：下面全部满足才算，缺一项就拒绝：
  1. 位置：裸区域符合上游的几何规则（GPT 空隙内、userdata 为最后分区、起点为两个之一、大小等于文件系统大小）；
     或是 userdata 之后的 GPT 条目，条目范围等于文件系统大小；或是 TF 卡第一个分区、整卡。
     块大小不大于 4 KiB，存储的逻辑块是 512 字节；
  2. 内容：每个系统目录（容器根本身或其子目录）都有 `etc/os-release`，记下 `NAME`、`VERSION_ID`；
     标签和标记目录（`.mu300/`、`.openf50/` 或别的）记进证明，但不作为必需条件；
  3. Linux 槽 boot 不是 Android 的，判断细则在 G9b 实现时定，只用只读检查；共同部分（Android 槽健康、
     BCB 无待执行命令等）照旧；
  4. 7.5 列出的四种情况都不成立；
  5. Magisk 模块 id 记作旁证，但不能单独作为证据；
  6. 证明记录写 `source: third-party` 和上述各项的 SHA-256，执行前和离线阶段都要复核。

### 7.3 确认

- A、B 保留 Android 数据的内置卸载：沿用现有计划摘要和 `yes`。
- 计划要清 Android 数据或 TF 卡：`ERASE`（D3），不变。
- 不论来源，容器里只要有 OpenWrt 以外的系统（例如上游的 Ubuntu），就要输入 `ERASE`（7.5）。确认页列出
  每个系统目录和它的 `NAME`、`VERSION_ID`，写明其中的个人文件和设置全部删除、不迁移，建议用户先用 SSH 自己备份。
- C：计划写明识别出的位置、范围和偏移、会删除的全部系统目录，以及旧配置不保留；用户还要输入一个
  第三方专用的确认词 `MIGRATE`，与 `yes` / `ERASE` 分开问，答案模式的变量是 `FUSION_ANS_MIGRATE`（用户 2026-12-05 决定）。
- 每个确认只对应这一份证据指纹，不沿用之前的回答。

### 7.4 迁移执行（G9c）

1. 卸载：A1–A3、B1–B3 用现有事务；A4/A5/B4、C1/C2 需要新的小路线（只改 Linux 槽 boot、misc 和对应文件或区域）；C8 的路线最小，只把 Android 槽的三个启动分区复制回另一个槽，再设 misc（4.3）。
2. 回到 Android 并核验后，按普通的全新安装做 Fusion，不导入旧根里的任何配置（热点仍按现有规则从 Android 导入）。
3. 证明通过并卸载成功后，只清理第 2.4、3.2、4.1 节列出的确切路径。Magisk 模块在模块目录里建 `remove`
   标记，让 Magisk 下次启动时自己删，不直接 `rm -rf`（用户 2026-12-05 决定）。
4. 启动链不还原：Fusion 安装本来就会从 Android 槽重新同步。例外是 C4 这类改过 TrustOS 的设备，样本确认之前不处理。
5. OpenF50 锁定 Linux 的设备：提示用户先切回 Android；不由安装器改 misc 去“解锁”。

### 7.5 决定（2026-12-05，用户确认）

- **按容器识别，不按里面的系统。** A、B 两类和第三方都先按容器和 Linux 槽的特征判断是不是 MU300 一系的安装；
  容器里是 OpenWrt、Ubuntu 还是两者都有，都按同一条路线处理。B5（只有 Ubuntu）因此不再拒绝。
- **第三方走通用路线，不写逐个项目的识别器。** 位置、内容和 Linux 槽的证明见 7.1、7.2；证明成立就照上游的办法
  清掉容器，把 userdata 扩回去，再按全新安装装 Fusion。迁移本来就是“清掉旧系统占的地方”，难的只是证明哪些字节
  属于旧系统，所以证明不放松。
- **删除 Ubuntu 要输入 `ERASE`。** 它可能有用户的个人文件，比 OpenWrt 的配置重要，和清 Android 数据同一级确认（D3）。
  确认页列出容器里的每个系统。现有卸载器在 B6 会不说明就把 Ubuntu 一起删掉，这一点随迁移一起改。
- **不保留 Ubuntu。** Fusion 的启动只认自己的 OpenWrt 根；装上 Fusion 后 Ubuntu 也启动不了，留着没有用。
- **R3 不需要样本。** 下面四种情况说不清，R3 识别出来就拒绝并说明原因，以后有人提供样本再支持：
  1. 启动链被第三方改过（C4：锁 BL 机型的 TrustOS 补丁）。识别方法在 G9b 定：只读比较两槽的 `trustos`、`vbmeta`，
     无法确认差异来自原厂 OTA 时一律拒绝；
  2. 逻辑块为 4096 字节的存储上的区域（C5）；
  3. 根在原厂分区里，或有不止一个候选容器（C6 的 `fulldumpdb`；C6 按标签认出后单独说明，见 7.6 G9d）；
  4. 盘上找不到容器，而另一槽的启动分区不是原厂 Android（C8，根在内存）。
- 2026-12-05 用户决定：第三方专用的确认词是 `MIGRATE`、答案变量 `FUSION_ANS_MIGRATE`（7.3）；Magisk 模块建 `remove` 标记，由 Magisk 下次启动时删除（7.4）。

### 7.6 G9b 的实现细则（2026-12-05）

识别和证明都放在卸载计划里（`removal.Prepare`、`evidence.Installation`），只读。迁移就是“按来源证明后卸载，
再全新安装”（7.4）；TF、userdata 镜像两条新路线和 Android 侧残留的清理属于 G9c。分三小步：

**G9b-1 来源分类与系统清单。**
- 分类只看另一槽 boot 的 ramdisk 文件（6.3 的发现）：
  - 原生维护镜像：A（不变）；
  - 有 `etc/mu300-desktop-root-mode`：A，按“桌面”规则核对，不再因为 init 里有上游的两个函数而走上游分支；
  - 否则有 `etc/misc-bc-slot-a.bin` 或 `etc/misc-bc-slot-b.bin`，且 init 同时有 `is_mu300root()`、`find_root_offset()`：B；
  - 其余拒绝（G9b-2 起交给第三方通用证明）。裸区域只接受 B（A3 的 boot 是上游式的，也是 B）。
- 系统清单：容器根本身和根下每个目录（`lost+found` 除外）里，有 `etc/os-release` 或 `etc/openwrt_release` 的算一个系统。
  读 os-release 的 `NAME`、`ID`、`VERSION_ID`；它常是符号链接（`../usr/lib/os-release`），只在这个系统目录之内解析，
  最多 8 次。没有 os-release 时用 openwrt_release 的 `DISTRIB_ID`、`DISTRIB_RELEASE`。`ID` 为 `openwrt`
  或 `DISTRIB_ID` 为 `OpenWrt` 的才算 OpenWrt。
- B 的 `.mu300/boot-os` 可以是 `ubuntu`（B5），它必须是清单里的一个系统。
- 证明记录加 `source`（`fusion` 或 `upstream`，G9b-2 加 `third-party`）和 `systems`（目录、名称、ID、版本、所读文件的 SHA-256）。
- 清单里有 OpenWrt 以外的系统时，计划先要确认 `erase_systems`：确认页列出每个系统，要求输入 `ERASE`；
  命令行的答案变量是 `FUSION_ANS_ERASE_SYSTEMS`，协议参数是 `systems_token`。令牌绑定设备、两份 GPT 和安装证明。

**G9b-2 第三方通用识别（D59）。**
- 候选（方式为卸载、GPT 里没有 `mu300root`/`e5root` 时，`evidence.Candidates`）：两个上游起点处任何标签的 ext4
  （只在 GPT 空隙里读，读法与原来找上游裸区域相同），以及起点在 userdata 之后的每个 GPT 条目里的 ext4（经它自己的节点读超级块）。
  多于一个就拒绝，并列出看到的标签和起点。
- 标签：裸区域恰为 `mu300root` 照 A/B 走；为空、等于或只是以 `mu300root`、`mu300sd`、`e5root` 开头的，在探测时就拒绝；
  其余是 C 的候选。GPT 条目的名字记成 `ROOT_NAME`，计划和记录里的 `root_name`；本项目的启动镜像配上这样的条目算不一致，拒绝。
- C 的 boot：另一槽 boot 先过所有来源共用的检查（v4、AVB、`loglevel=5`，7.2）；ramdisk 生效的 `init`
  （最后一段里的）必须是脚本（`#!` 开头，Android 的是程序），并且出现容器的 ext4 标签，用它把 boot 和容器对上。
  R3 只认 MU300 系列（UMS9620）上的第三方安装；U30 Pro / F50 Pro 上的（C6、C8）一律拒绝。
- C 的容器：裸区域照上游几何规则；裸区域和 GPT 条目的范围都必须等于文件系统大小，GPT 条目的类型必须是 Linux 文件系统
  （删条目时的现有检查）；至少一个系统，每个系统都要有 `etc/os-release`。证明记下标签（`label`）和根下的隐藏目录
  （`marker_dirs`，如 `.openf50`），不作为必需条件；`markers` 为空。
- 确认 `migrate_third_party`：确认页写位置（裸区域或分区名）、标签、偏移和大小、全部系统和“旧配置不保留”，要求输入 `MIGRATE`
  （`FUSION_ANS_MIGRATE`，协议参数 `migrate_token`）。三个确认的顺序是 `MIGRATE` → 系统的 `ERASE` → 清 Android 的 `ERASE`。
  记录写 `migrate_authorized`。
- 执行沿用现有卸载事务（裸区域版本 4、GPT 删条目，维护启动里的工作程序不看分区名），运行前的复核按记录里的 `source`
  分别检查：第三方要有 `migrate_authorized`、标签，没有标记文件；按 `root_name` 找回分区。

**G9b-3 说不清的情况和安装前的保护（D60）。**
- 每条“不能迁移”的拒绝都说明看到了什么，并给出下一步：请先用它自己的卸载工具卸载，或恢复原厂系统，再安装 Fusion
  （`evidence.Unsupported`）。适用于多个候选、标签问题、第三方的各项证明、下面三种情况。
- 两槽启动链：上游和第三方的卸载在计划时和运行前各读一次两槽 `trustos`、`vbmeta` 的 SHA-256（一条 `sha256sum`），
  不同就拒绝（C4：锁 BL 机型的 TrustOS 补丁，和没有同步启动链又升级过 Android 的设备分不开）。本项目的安装器同步过，不查。
- 4K 逻辑块：存储的逻辑块不是 512 字节时，裸区域（包括上游的 `mu300root`）和第三方容器在探测时就拒绝（C5）。
- 没有容器：卸载找不到任何容器时，读另一槽 boot 的命令行（一条只读命令）；有 `loglevel=5`（这一系的 Linux 启动）就拒绝并说明
  “根可能在内存或原厂分区里”（C8），原厂 boot 照旧报“没有安装”。C6 的 `boot_b` 沿用原厂命令行，没有 `loglevel=5`，
  走不到这一条，由 G9d 按根的标签认出。
- 安装前的保护：新的内置安装和 TF 安装在备份之后、任何写入之前，检查刚备份的另一槽 boot：ramdisk 生效的 `init` 是脚本、
  又没有本项目的根模式，就是别的 Linux 系统的启动镜像，停下并提醒先卸载或迁移（直接覆盖会让那套系统无法启动、
  空间也无法再证明和收回）。用的是备份已经读到的字节，不加设备读取；读不懂的 boot 只记警告，不拦安装。
  U30 Pro / F50 Pro 的 ramdisk 不在 boot 里，检查的是 `init_boot`（G9d）。

**G9b-4 上游复查后的两种情况（D62，用户 2026-12-05 同意）。**
- 残留头（M2）：上游先看计算起点。计算起点处是标签为 `mu300root` 的 ext4、而且它的文件系统范围盖住旧固定偏移时，
  旧固定偏移处读到的 ext4 头只是这个文件系统里的数据（上游腾空间留下的），不算第二个候选，只把它的扇区记进证明
  （`leftover_header`）。反过来（旧固定偏移在前）和第三方的容器都不放宽，仍按多个候选拒绝。
- 腾空间没做完（M3）：两个上游起点里，开头是 `MU300-PREPARED-V1 ` 的，就是上游安装器还没完成的腾空间。
  卸载/迁移整次拒绝，不再证明任何别的候选，提示先用上游安装器续装或在那里放弃。用的是原来就读的起点开头，不加读取。
  全新安装遇到这个标记时的提醒放在 G9c。
- 依据：上游 `tools/storage.sh` 的 `region_find_existing()`（c3519e82）和 `tools/resume.py` 的 `MARKER`（833616a6）。

**G9c 迁移执行（分三小步）。**
- G9c-1 Android 侧残留（D63）：卸载计划只读列出实际存在的确切项（`removal.LeftoverScript`），写进计划的 `leftovers`，
  确认页逐项列出；卸载核验完 Android 之后逐项再查再清（可重复执行）。失败只记警告，卸载本身已经完成。
  - 清理：Magisk 模块 `mu300_linux_switch`、`mu300_linux_tf_deploy`、`openf50_linux_switch` 建 `remove` 标记
    （Magisk 下次启动时删，用户 2026-12-05 决定）；`/data/adb/mu300-install.conf`、`/data/adb/mu300-linux-password.txt`、
    `/data/adb/openf50-install.conf`；`/data/local/tmp` 下 `mu300-*` 的文件、`android-install.sh`、`android-mount-mu300root.sh`
    （与上游自己的卸载器相同）；空且没有挂载的 `/data/local/tmp/mu300root`；`/data/mu300linux` 下缩容安装的中间文件
    （`part-install.conf`、`part-install.img.gz`、`device-files.tar`）。只删普通文件，符号链接不跟。
  - 保留：启动链备份（`/data/adb/mu300-bootchain`、`/data/adb/openf50-bootchain`、`/data/local/tmp/mu300-bootchain-backup`、
    桌面安装器的 `/data/local/tmp/mu300-desktop-*`），`/sdcard` 里用户自己的配置文件，上游网页安装器的
    `/data/local/tmp/mu300-web`，userdata 镜像（G9c-3 的路线）。
  - 对每次卸载都做，不分来源；Fusion 自己（2026-11-29 起）不再留下这些，所以通常什么也找不到。
- G9c-2 安装那一侧（D64）：
  - 空闲区扫描补读上游自己的区域起点。上游按最后一个分区的结束位置（起点加大小）算 `(last_end/4096+1)*4096`；
    R2 的扫描按最后一个扇区算，最后分区的结束正好在 4096 扇区边界上时（常见）就读不到。补读用一条只读文本命令
    （`od`），放在原有读取之后：那里是 ext4 或 F2FS 就不算空闲区；是上游的 `MU300-PREPARED-V1` 标记，新的内置安装和
    扩容都拒绝，提示先用上游安装器续装或放弃。原来就读的几个起点也认这个标记。
  - 复查报告建议“提醒，确认放弃后继续”；这里改为直接拒绝：继续就要覆盖或清掉上游还没完成的那块空间，拒绝不损失任何东西，
    放弃由上游安装器自己做。以后需要的话可以再加“确认放弃并使用这块空间”。
  - 迁移的后半：上游或第三方的卸载完成后，命令行提示接着运行安装，图形界面的完成页给出“接着安装 Fusion”按钮；
    新安装不导入旧系统的任何设置（热点仍按现有规则从 Android 导入）。
- G9c-3 TF 和 userdata 镜像两条卸载路线（A4、A5、B4、C2；D65）：
  - 什么时候找：盘上找不到任何容器、另一槽的命令行有 `loglevel=5` 时（原来这里直接按 C6/C8 拒绝）。一条只读命令列出
    `/data/mu300linux/openwrt.ext4` 和它的旧副本 `openwrt.ext4.backup`（只认普通文件），探测找到 TF 卡时一并读卡的扇区数、
    起点和 CID；卡上有 ext4 才算候选。先试卡，再试镜像，证明成立的那个就是要卸的根；都不成立时报第一个的原因；
    一个也没有时拒绝，并说明“如果它从 TF 卡启动，请插入那张卡；否则根可能在内存或原厂分区里”。
  - 证明（`evidence.InspectOutside`，与内置分区共用同一套检查，只是读的是卡或镜像文件）：卡要没有 holder、不在
    mountinfo；镜像要是普通文件、大小与计划相同、没有 loop 设备以它为后端。另一槽的 boot 照旧（v4、AVB、`loglevel=5`），
    按 ramdisk 分来源：本项目的根模式必须是 `sd`（卡）或 `data-image`（镜像），容器里的 `desktop-mode` 与之相同；
    上游的 boot 只配卡；第三方的 boot 只配卡，init 要引用卡的标签。标签：本项目和上游的卡是 `mu300sd`，镜像是
    `mu300root`，第三方按第三方规则（OpenF50 的 `openf50sd`）。卡的文件系统可以小于分区（不要求范围相等）。
    日志需要回放时，照旧在设备锁下用 Android 的 `e2fsck -E journal_only` 只回放日志（卡用块节点，镜像用文件）。
    证明记录加 `outside`（种类、路径、字节数、卡的身份）。U30 Pro / F50 Pro 上的这两种安装拒绝（原生容器的恢复和
    证明没有样本，Pro 实机轮次之后再做）。
  - 确认：第三方先 `MIGRATE`；卡的去留是一个选择，不是确认（`tf_card`，没有令牌，协议用 `choices.erase_card` 回答，
    命令行 `FUSION_ANS_TF_CARD` 答 `keep` 或 `erase`，图形界面三个按钮）；清卡时卡上 OpenWrt 以外的系统要输入 `ERASE`，
    计划本身也要输入 `ERASE` 确认（D3）。镜像总是删除，有别的系统时同样先问 `ERASE`。计划时还读 misc 的 A/B 控制块：
    Linux 槽仍优先于 Android 启动（OpenF50 的“锁定 Linux”）就拒绝，提示先用它自己的开关切回 Android（7.4 第 5 条）。
  - 执行（没有维护启动、不重启，全部在 Android 里、设备锁下）：再找一次卡或镜像（身份必须与计划相同）、再证明一次、
    再比较一次两槽启动链（上游和第三方）、misc 和 Linux 槽 boot 的 SHA-256；照常备份；然后用卸载收尾的同一段代码把
    Android 的 boot 复制到 Linux 槽并回读、misc 设回 Android 并回读；最后删除镜像（再核对一次空闲和超级块，连同旧副本，
    再删空的 `/data/mu300linux`），或清掉卡的前 64 MiB（与上游自己的卸载相同；再核对一次卡的身份、空闲和超级块，写零后回读）。
    每一步都能重跑：boot 已恢复就只核对，镜像不在就算删过，卡的前 64 MiB 已是零就算清过。之后清理 Android 侧残留（G9c-1）。
  - 保留：卡默认保留，不会再被启动（Linux 槽已是 Android 的 boot）；用户之后可以在 Android 里格式化它；卡上是 `mu300sd`
    时也可以直接用 Fusion 的 TF 安装覆盖（TF 安装只肯格式化 `mu300sd` 或不是 ext4 的分区）。

每一步都有 Go 单元测试和假设备场景；Python 参考没有这些行为，场景的差异逐条登记 D 规则。

**G9d 认出 dikeckaan/mu5358-linux（C6，D70，2026-12-17）。** 只认出并说明，不代为卸载；依据是它的源码和合成布局，没有在 Pro 实机上试过。
- 新的内置安装和 TF 安装（U30 Pro、F50 Pro、M3 Pro 的原生启动容器）：原生写入器的预检在写任何分区之前就把两槽的 `init_boot` 备份到电脑，
  接着用 G9b-3 的同一条规则检查另一槽的这份备份。`init` 是脚本、没有本项目的根模式就停下；首行是 `#!/mu/busybox` 的点名
  dikeckaan/mu5358-linux，别的（包括 C8，如果它的 init 也是脚本）只说是别的 Linux 系统。这些机型上 Fusion 不卸载第三方系统，所以提示不再
  说“先用卸载迁移它”，而是用它自己的卸载工具或恢复原厂。原厂的 init 是程序，本项目写的 `init_boot` 是空 ramdisk，都照常通过。
- 在线缩容：检查放在缩容之前。原来 MU300 机型的这条检查在缩容之后才做，遇到别的 Linux 系统时 userdata 已经缩小；现在各机型都在缩容前停下。
- 卸载：平台是 UMS9632、盘上没有容器、另一槽也不是这一系的 Linux 启动时，只读查 `mu5358root` 标签，顺序和它的 init 相同：先 `fulldumpdb`
  （一条读超级块的命令），再 userdata 之后的起点（扫描空闲区时已经读到 ext4 才再读一次标签）。找到就说明在哪里，以及怎么做：先用它自己的
  网页安装器卸载，重启一次 Android（userdata 这时收回空间），再装 Fusion。
- 标签为 `mu5358root` 的裸区域不再算第三方候选。否则 userdata 结束处没有对齐时会先进第三方的证明，报出看不懂的启动镜像格式。
- 已经被旧版 Fusion 覆盖了启动分区的设备：Fusion 照常能卸载；卸载后再点一次卸载，会认出剩下的 `mu5358root`；按它的卸载脚本，用它的网页安装器可以收回那块空间。
  顺序不能反：它的卸载会先把 Android 的 boot、init_boot 复制到另一槽，Fusion 还装着时会因此启动不了。

## 8. 需要的样本（下载或采集前先问用户）

R3 不需要这些样本（7.5）；只有以后要支持 C4、C5、C6、C8 时才需要。每份样本都只在本机分析，不进仓库；
CID、序列号、磁盘 GUID 在任何记录里都要去掉。

| 候选 | 需要什么 | 来源 | 大小估计 |
| --- | --- | --- | --- |
| OpenF50（C1、C2） | 已装设备的两份 GPT（头和条目）、Linux 槽 boot 的前 8 KiB 和 ramdisk 文件清单、区域开头 4 KiB、根里 `.openf50/` 的文件列表、`/data/adb/modules` 的 id 列表、misc 2048..2080 | 有这类设备的用户自行导出；或在用户同意后从 sadpig/OpenF50 Release 下载 Magisk zip 只看 boot 生成脚本（实际文件名和大小下载前再列） | 每台不到 1 MiB；zip 约数百 MiB |
| maybe-kefka（C4） | 同上，另加 Linux 槽 trustos/vbmeta 的哈希和来源说明 | 该项目用户 | 不到 1 MiB |
| 1 TB UFS（C5） | 同上（4096 字节扇区） | 该项目作者或用户 | 不到 1 MiB |
| mu5358-linux（C6） | 源码已复查（1820c8bc）；代为卸载还缺一台装过它的 U30 Pro：两份 GPT、另一槽 `boot`、`init_boot` 的头和 ramdisk 文件清单、`fulldumpdb` 和区域的超级块 | 用户设备 | 不到 1 MiB |
| U30 Pro 参考移植（C7） | 若要处理：其安装器源码或说明 | 仓库已 404 | — |
| 33333s 现行 U30 Pro 固件（C8） | 已装设备另一槽 `boot`、`init_boot`、`vendor_boot` 的头和 ramdisk 文件清单、两槽 misc 2048..2080、分区表（看设置分区），以及设置存在哪里 | 有这类设备的用户自行导出；固件文件加密且保留一切权利，不从发布仓库下载分析 | 每台不到 1 MiB |

## 9. 本次没有做的事

- 没有连接设备，没有下载固件、rootfs 或 Release 附件；第三方候选只读了公开说明。4.3 也一样：33333s 的固件文件是加密的，没有下载，也没有分析。
- 没有修改 `installer/` 下的代码（6.3 的发现留给引擎重构的会话决定）。
- 上游在快照之后（2026-11-28 起）的变化没有核对，留给 R3 前的上游复查。
