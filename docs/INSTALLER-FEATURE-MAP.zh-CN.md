# 安装器功能测绘（G0）：五条路径的“功能 × 路径”对照表

本文是 [`INSTALLER-REFACTOR.zh-CN.md`](INSTALLER-REFACTOR.zh-CN.md) 迁移步骤 G0 的产出，用作新引擎（Rust core）的对等清单。

**方法与边界。** 全部内容来自对仓库的静态阅读：没有运行任何安装器、构建或 adb，也没有改动其他文件。每个单元格写“有 / 无 / 部分”加位置（文件:函数或行号）。凡是我根据代码推断而非代码或文档直接写明的结论，都标了「推断」，事实与推断分开。行号是阅读时的行号，文件变动后可能漂移，以函数名为准。

**范围。** 项目已定只做 OpenWrt。只服务 Ubuntu 或双系统的功能一律标 「范围外（只做 OpenWrt）」，集中列在 2.8，不再进入其他表格。

## 1. 路径与缩写

| 代号 | 路径 | 缩写 |
|---|---|---|
| ① | dikeckaan 原版 | `U/` = 标签 `reference/dikeckaan-snapshot`中的 `upstream/dikeckaan/`（`install.sh`、`install.ps1`、`uninstall.sh`、`uninstall.ps1`、`gui/mu300gui/`、`tools/answers.sh`、`docs/INSTALLER-AUTOMATION.md`） |
| ② | 根目录精简脚本 | `install.sh`、`install.ps1`、`uninstall.sh`、`uninstall.ps1`（根目录），共用根目录 `tools/`（缩写 `T/`） |
| ③ | 根目录桌面部署 | `D/` = `desktop/`（`installer.py`、`android-*.sh`、`boot/`、`boot_control.py`、`update_control.py`、`boot_image.py`、`package.py`） |
| ④ | openwrt-tools 安装器 | `I/` = `installer/`（`backend/`、`ui/src-tauri/src/main.rs`、`ui/src/protocol.ts`、`mobile/`、`device/`、`runtime/`、`ota-native/`） |
| ⑤ | Magisk TF 模块 | `M/` = `android/magisk/`（`mu300-openwrt-tf/`、`mu300-linux-switch/`） |

阅读中发现的两个未列入任务、但确实存在的相关入口，表中以备注形式出现：

- **①′ 浏览器 WebUSB 安装器**：`U/site/web-installer/`、`U/docs/web-installer.md`、设备端 `U/tools/android-web.sh`、`U/tests/web/*.mjs`。
- **⑥ Fusion 包选择器**：`tools/fusion-install.py`（在解压的 Fusion 包里按设备属性选出对应安装器）和 `I/backend/universal.py:select`（GUI 内同类逻辑）。

`platforms/ums9632/` 是 ②③④⑤ 的副本，只在 2.9 记录有实质差异的地方。

## 2. 功能矩阵

### 2.1 设备识别与连接

| 功能 | ① 原版 | ② 根目录脚本 | ③ desktop | ④ installer | ⑤ Magisk |
|---|---|---|---|---|---|
| 型号识别 | 有：`U/install.sh` 401–420，f50 / u30air / v50 / M3(MU5352)；未知型号走 `ask MU300_ANS_UNKNOWN_MODEL`（默认 no）；V50 必须 `V50/MU3351/ums9620`，否则直接 die | 有：`install.sh` 114–128，调用 `T/android-profile.sh:mu300_android_profile`，返回 2 表示 V50/M3 身份不一致，直接拒绝；`install.ps1` 同 | 有：`D/installer.py:android_profile` 171–183；不认识就 raise，没有“继续”选项 | 有：`I/backend/model_compat.py:mu300_android` 31；`Adapter.confirm_mu300_model` adapter.py:163；型号不符返回 `confirmation_required:model_mismatch`，须字面 `yes`（PROTOCOL.md 末段） | 部分（间接）：`customize.sh` 本身无型号判断；仅当 `SYNC_BOOTCHAIN=1` 时由 `android-bootchain.sh:bc_setup` 48–63 拒绝未知机型 |
| 存储类型（eMMC / UFS） | 有：`U/tools/storage.sh:internal_disk`（mmcblk0 或 sda，逻辑块 `ILBS`）；`U/tools/android-install.sh` 有 UFS 处理 | 无：`install.sh` 硬编码 mmcblk0（12 处）；`T/android-install.sh` 内部区段分支也硬编码 mmcblk0（4 处） | 有：`D/boot/storage.sh:mu300_storage_parent`（mmcblk / sd）；`_storage.parse_inventory`；写入脚本经 `storage-lib.sh` | 有：`I/backend/storage.py`（`disk_node`、`inventory_script`、`parse_inventory`）、`I/runtime/storage-mu300.sh`；测试 `test_storage_ufs.py` | 部分：TF 只认 `mmcblk1`（`tf-storage.sh:tf_release` 拒绝其他节点） |
| 设备身份绑定（序列号 / eMMC CID） | 部分：`U/tools/resume.sh:resume_facts` 取序列号、CID、userdata 节点，写入事务 | 无 | 有：`Android.storage`（CID）；`validate_resume` 434；`android-write-part.sh` / `android-write-free.sh` 比对 `mu300_storage_identity` 与传入 CID | 有：`device.cid`、`DeviceLock`（按 CID 和序列号）state.py:64；重连后复核 CID 与 profile | 无 |
| USB 设备选择 | 有：`U/tools/linux-mode.sh:require_android` 157（多设备必须询问；`ANDROID_SERIAL`、`MU300_ANS_DEVICE`）；设备正在跑 Linux 时可经 SSH 重启回 Android（同文件 54，`MU300_ANS_REBOOT_ANDROID`）；测试 `U/tests/test_installer.py:SelectDevice` | 有：`T/linux-mode.sh:require_android` 86（没有 `MU300_ANS_REBOOT_ANDROID`）；ps1 `SelectDevice` 297 | 有：`Android.__init__` 198–222，`--serial`，多设备时 tty 编号选择，GUI 下不弹选择 | 有：`devices` 命令；`Adb.devices` transport.py:102；前端选的序列号必须对应真实设备 | 不适用（在设备上执行） |
| 无线 ADB | 有：`--adb-address` / `--adb-status` / `--adb-restart`；`U/tools/adb-network.py`（`connect`、`check`、`finish`、状态文件 `$WORK/wireless-install.json`）；只接受字面 IPv4:port；供电/电量警告（`U/docs/WIRELESS-ADB-INSTALL.md`） | 无 | 部分：靠先手动 `adb connect` 再 `--serial IP:5555`，无专门保护（推断） | 有：`adb_connect` / `adb_disconnect` service.py 103–125；`transport.py:adb_endpoint` 27；安装期间只在安全等待点允许连，且不能重绑事务（PROTOCOL.md） | 不适用 |
| 脱机任务 / 断线恢复 | 有：`adb-network.py` 的 `install` / `poll` / `status` / `job_result`；设备端独立执行，电脑断开不中断；`MU300_ADB_TIMEOUT` | 无 | 无：`Android.run` 同步 `adb shell`，超时即 `TimeoutError('do not retry a storage write blindly')` | 部分：在线 F2FS 缩容由单个 detached 原生 worker 持有提交（PROTOCOL.md，`I/device/f2fs-online.c`）；卸载的离线阶段在 ramdisk 里；其余写入走同步的 legacy；用 `Context.effect` 台账兜底 | 部分：`tf-stage.sh` 每个阶段独立进程组（setsid）并带超时，不是脱机但不受 Magisk 影响 |
| root / su 检查 | 有：`U/install.sh` 392 `su_do 'id -u'`，失败即 die；在有进度流时先发出不需要 root 的设备事实（`info root yes/no`） | 有：`install.sh` 113 | 有：`Android.__init__` 先看 shell 是否已是 uid 0，否则要求 su；失败提示“Grant the Android su permission” | 有：`Adb.root_status` transport.py:142；阶段 `magisk`、`root_permission` 无截止时间，等待用户授权 | 有：`customize.sh` `[ "$(id -u)" = 0 ]` |
| 槽位识别与限制 | 有：`slot_setup` 426：Android 在 a 则 Linux 写 b，反之亦然；校验 boot_a 与 boot_b 不是同一分区 | 有，但限制为只能 a：`install.sh` 130 `Android must be running from slot a`，只写 boot_b | 有：`Android.__init__` 取 `ro.boot.slot_suffix`，`self.linux` 为对侧 | 有：`probe` 取 slot，事务记录原始槽位，重连后比对 | 有：`customize.sh` 按 `slot_suffix` 取对侧 |
| USB 功能（去掉 MTP） | 有：`U/tools/usb-adb.sh:usb_adb_only`、`android-usb.sh`；`MU300_USB_ADB_ONLY`、`MU300_USB_WAIT`；运行末尾在 Android 下恢复 | 无 | 部分：`installer.py` 213–221 条件加载 `desktop/windows_mtp.py`，但该文件在 `I/backend/windows_mtp.py`，内容是空操作（见 5.3） | 有：`I/backend/usb_config.py:prepare` 33，只去掉 MTP，保留网络；事件 `usb_preparing` / `usb_ready` / `usb_prepare_failed` | 无 |

### 2.2 只读检查与备份

| 功能 | ① 原版 | ② 根目录脚本 | ③ desktop | ④ installer | ⑤ Magisk |
|---|---|---|---|---|---|
| 只读检查模式 | 有：`--check`（含 `U/tools/storage.sh` 的区域探测、SD、verdict 代码）；`--adb-status`；`--backup`；`--adb-path` | 部分：只有 `--check` / `-Check` | 有：`--probe`、`--check`、`--check-boot`、`--check-rootfs`、`--check-resume`（installer.py main 795–830）；`--probe` 的输出是 JSON，含 GPT 空闲区间、DTB 哈希、`device_writes:false` | 有：`probe` / `probe_update` / `plan`（计划在 `start(confirmed:true)` 之前不写设备） | 无；只有 `tf-install-worker.sh --preflight` 与 `android-bootchain.sh check` 作为写入前的预检 |
| 备份内容 | 有：`--backup` 只拷 Android boot 镜像和 misc 首块，并与设备端比对（`backup_only` 309）；make-room 路径另有 `resume_backup`（GPT 两份、misc、boot、两槽启动链）；手动脚本 `tools/backup-device.sh`、`backup-full.sh` | 无独立备份命令；make-room 把 GPT 头尾存到 `$WORK/gpt`；启动链备份由 `android-bootchain.sh sync` 做；根目录 `tools/backup-device.sh` / `backup-full.sh` 存在，是手动工具，且会拷 NV（与 ①③④ 的“安装器永不拷 NV”相反） | 有：`Android.backup` 372–400：`identity.json`、`misc-head.bin`（4096）、`gpt-first/last.bin`、`boot/uboot/sml/teecfg/trustos/vbmeta` 两槽、`SHA256SUMS`、`gpt-layout.json`；校验 GPT 两份一致且 CRC 正确 | 有：`Adapter.backup` adapter.py:465；`Adb.backup_partition` transport.py:222（设备端 dd 到私有目录，再 pull，三处 SHA-256 一致，失败留 `.partial`，不替换已有备份）；可导出事务与备份 | 部分：只有启动链备份（`android-bootchain.sh sync` 写到 `$M/.mu300/bootchain/<日期>`）；无分区备份 |

### 2.3 存储目标

| 功能 | ① 原版 | ② 根目录脚本 | ③ desktop | ④ installer | ⑤ Magisk |
|---|---|---|---|---|---|
| TF 卡 | 有：`U/tools/storage.sh`（`sd_probe`、`sd_existing`、`choose_storage`、`sd_kernel_ok`、`sd_erase`）；`SD_MODE=1`，ext4 标签 `mu300sd`；卡上已有安装时选内置须输入 `internal`（`MU300_ANS_INTERNAL_OVER_CARD`）；格式化需 `ERASE`（`MU300_ANS_ERASE_SD`） | 无：`install.sh` 从不设置 `SD_MODE`（只推送 `tf-storage.sh`） | 有：`--tf`，installer.py 559–598；改写 `android-install.sh`（插入 `desktop_configure` 钩子），运行 `tf-install-worker.sh`；确认语“会清空所选 TF 分区” | 有：method `tf`（`args_for` adapter.py:46） | 有（源码）：`M/mu300-openwrt-tf/customize.sh`，但现行构建把它替换成中止桩（见 5.3） |
| 内部空闲 GPT 范围（不缩容） | 部分：用的是最后一个分区之后的“隐藏”未分区区域（`region_probe`），不新建 GPT 条目；用 16 个采样点判断是否脏（`region_dirty`），脏则要输入 `overwrite` | 部分：同上，`install.sh` 277–330；`MU300_ANS_OVERWRITE` 对应的是 `Type overwrite` | 有：`free_write` 710；`Android.gpt` 321–346 找 `safe_gaps`，探测 ext4 魔数 `53ef` 与 F2FS 魔数 `1020f5f2`，命中则排除；用 `gpt_add_root` 新增 `mu300root` GPT 条目；`android-write-free.sh` | 有：method `part` 且计划带 `gap_start`（PROTOCOL.md `reclaimed` 相关字段；`expand` / `uninstall` 复用） | 无 |
| userdata 缩容·保留数据 | 有（在线）：`offer_repartition` 523 的 keep 分支；`U/tools/resume.sh:online_inspect/online_target/online_prepare/online_commit/online_recover`；`U/tools/android-online-shrink.sh`、`U/tools/f2fs-online`；条件是 `/data` 为占满 userdata 的 F2FS（可经单个 dm 映射），块加密不行 | 无 | 部分（离线）：未加密的 F2FS/ext4 走 `part-stage`：把 initramfs 写入对侧 boot，重启后离线 `check` + 缩容 + 改 GPT + 写根 + 扩 ext4（installer.py 686–693，`D/boot/install-part.sh`、`part-prepare.sh`） | 有（在线）：`I/backend/online_shrink.py:OnlineShrink` 166，`shrink_strategy: online-f2fs`，`online_fallback` 命令；有（离线）：经 legacy `part-stage`；在线失败后只生成**未确认**的擦除计划 | 无 |
| userdata 缩容·重置 | 有：`reset`：`resume_prepare` 112，写 GPT 前备份、在新区域起点放 token、经 recovery 的 `--wipe_data` 重置 | 部分，且做法不同：`offer_repartition` 约 170–250 先写 GPT 备份副本再写主副本，回读校验，然后**直接 `dd` 清零 userdata 前 32 MiB**（`install.sh` 244），无事务、无 token、无 recovery 请求、无备份（见 4.2 第 12 条） | 有：`destructive` 分支，installer.py 668–681：保存 `transaction.json`（含 token、CID、几何、包摘要），写“准备”启动镜像，设备经 recovery 格式化；用户重设 Android 后走 `--resume` | 有：`plan.wipe`，`format_android` 的 `reset_token`（单次使用，绑定当时读到的设备/布局/加密/卷证据）；`uninstall` 与 `expand` 也各有一个 | 无 |
| userdata 镜像（实验） | 无 | 无 | 有：`--data`，installer.py 644–，`android-image.sh`；仅限未加密；标注 EXPERIMENTAL，可能损坏 Android F2FS | 有：method `image`；`Package` 里 `boot_payload` | 无 |
| 独立分区（`mu300root` GPT 条目） | 部分：只识别“别的安装器建立的 `mu300root`”（`region_find_existing`，`IN_PART`）；卸载时清内容保留分区，且 `PART_COUNT>1` 时拒绝 | 无：`uninstall.sh` 28–30 遇到 GPT `mu300root` 直接拒绝并指向 GUI | 有：`--part`（`mu300root` 条目 + loop 写入）、`--reinstall-part`、`--resume` | 有：`part` / `reinstall` / `resume`，事务+证据全套 | 无 |
| 释放 / 归还空间 | 部分：卸载时 `MU300_ANS_GROW` + `ERASE` 把 userdata 后面的空间还给 userdata（会擦除 Android 数据，`U/uninstall.sh` 255–310，`resize-last-partition.py`） | 无 | 无（README 明说“不提供任意分区编辑”，删除根分区或盲目还原 GPT 都不是回滚） | 有：`uninstall`（`data_action`：`grow-ext4` / `grow-f2fs` / `grow-android-f2fs` / `reset` / `gap`）与 `expand`（把空闲区并入 userdata，`I/backend/expand_space.py`） | 无 |
| 原 Android 数据加密判断 | 有：`resume_facts` 的 `CRYPTO`（kano 规则）；未知则 die | 无 | 有：`encrypted()` 163：状态未知拒绝“保留数据”缩容 | 有：`uninstall_growth.py`、`android_growth_boot.py`、`online_shrink.inspect` | 无 |

### 2.4 载荷来源、启动链、启动镜像

| 功能 | ① 原版 | ② 根目录脚本 | ③ desktop | ④ installer | ⑤ Magisk |
|---|---|---|---|---|---|
| 发布包下载 | 有：`fetch_get`（8 路并行 Range、退化为单流）、`U/tools/releases.sh`（最新版与 beta，`MU300_ANS_BETA`、`MU300_RELEASE`）、逐文件 sha256 对 `SHA256SUMS`（`verify` 事件：ok / cached / mismatch）；`--package` 时改为校验包内文件 | 有：`install.sh` 的 `fetch`，默认 `REPO=dikeckaan/mu300-linux`（即上游仓库，不是本项目的发布）；无 beta 判断 | 无 | 无（`grep` 未发现任何 HTTP 下载；`I/backend` 没有 `urlopen`） | 无（ZIP 自带） |
| 本地包 / ZIP / 目录 | 有：`--package DIR`（解开的 Magisk ZIP，`U/tools/package.sh`） | 无 | 有：`package_root()` + `verify` 116（清单校验）；`payload_file` | 有：`package` 命令、`I/backend/package.py:inspect_package`、`I/backend/universal.py:select` 从 Fusion ZIP 选出单一原生载荷；校验和在 resume 时再验；`compatible()` state.py:51 比较 protocol/adapter/profile/layout/kernel 与各载荷哈希 | 有：ZIP 里 `payload.sha256`、`tf-payload-manifest.py`（`T/tf-payload-manifest.py`）；`--preflight` 校验 |
| 厂商文件（从设备取） | 有：`pull vendor data from the device`（1105）、`mu300-vendor-from-device.sh`；`U/tools/vendor-overlay.py` | 有：同上 | 有：`prepare_payload` 推送 `mu300-vendor-from-device.sh`；`vendor_identity` 写入事务（format 3） | 有：`device_payload.py:prepare`（按设备组装，写入前校验）、`boot_payload.py` | 有：`tf-install-worker.sh` 的 `vendor-preflight` 阶段先暂存并限定 192 MiB / 8192 个文件 |
| 启动链同步（uboot/sml/teecfg/trustos/vbmeta） | 有：`bootchain_plan` 481、`bootchain_pull` 496；`MU300_SYNC_BOOTCHAIN=0` 可跳过（未知型号自动跳过） | 有：`install.sh` 131–139；要求输出 `BOOTCHAIN-PLAN a b`；`-NoBootchainSync` | 有：`android-bootchain.sh check` 作为每次 `prepare_payload` 的末步；`_flash` 里 `sync` | 有：`boot_recovery.py`、`native_boot.py`（Pro）等；继承 desktop 的 `_flash` | 有：`tf-install-worker.sh --preflight` 与 `android-install.sh` 开头都调用 `check` / `sync` |
| 启动镜像生成 | 有：`install.sh` 的 prebuilt / build 段（`build-boot-image.py`，`--android-subset`，输出 `boot-linux-slot$X.img` 与 `.misc-slot-$X-trial.bin`） | 有：`install.sh` 568 生成 `boot-linux-slotb.img` | 有：`D/boot_image.py` 与 `boot()` 499；`--generic-ramdisk`，安装器内拼装（format 3 带 `boot-components.bin`） | 有：`I/backend/boot_image.py`、`boot_payload.py`；`uninstall_boot.py` 可向 boot v4 追加卸载请求 overlay | 部分：ZIP 带 `boot-components.bin`，但现行构建里没有生成 `boot-linux.img` 的步骤（由桌面安装器在电脑上生成） |
| 写 boot 与 misc | 有：`write_linux_boot` 451：写入前复查槽位未变、镜像确为对侧槽构建、推送后核对哈希、`dd` 后清缓存回读哈希，之后才写 misc 的 32 字节 | 有：`install.sh` 608–614；只有 `sha256sum /dev/block/by-name/boot_b` 比较，没有清缓存、没有“按长度回读” | 有：`Android._flash` 405–428：大小必须等于分区大小；先备份原 boot；写后全量 `cmp`，失败则恢复并再比对；misc 32 字节同样先备份、写后回读、不一致就恢复 | 有：沿用 `_flash`（经 `legacy`）；Pro 经 `native_u30pro.flash` | 有：`tf-install-worker.sh --write-boot` / `--verify-boot` / `switch.sh --no-reboot`；回读按 4096 对齐，校验 sha256 |
| 临时启动 / 回 Android | 有：`mu300-next-boot`、`mu300-os`（设备上）；`U/tools/linux-mode.sh` | 无 | 有：`--boot-openwrt` → `boot_control.py:boot_installed_mu300`：仅改 misc，先检查对侧确为 Linux boot、无未完成准备或卸载、本侧 slot 健康、对侧优先级不更高 | 有：method `boot`，含 `boot_recovery.repair`（修复已安装系统的启动路径） | 有：`M/mu300-linux-switch`（`switch.sh`、`action.sh`、`system/bin/mu300-linux`）；`tools/install-magisk-module.sh` 在安装后把它拷进设备 |

### 2.5 安装、重装、续装、事务、锁、确认

| 功能 | ① 原版 | ② 根目录脚本 | ③ desktop | ④ installer | ⑤ Magisk |
|---|---|---|---|---|---|
| 首次安装 | 有：`install.sh` 1296–1374；`MU300-INSTALL-OK` 为设备端成功标记（缺了即失败） | 有：`install.sh` 581–620，同标记 | 有：`install()` 554–696 | 有：`Service.run` service.py:590 → `Adapter.execute` adapter.py:509 → legacy | 有（源码）；现行构建中止（见 5.3） |
| 重装 | 有：`MU300_ANS_EXISTING=update|wipe`（同一文件系统内更新或重建） | 有：`install.sh` 400–411（existing → update / wipe） | 有：`--reinstall-part`：只清 `mu300root` | 有：method `reinstall` | 无（总是 `FORMAT=1`、`UPDATE=0`） |
| 续装 / 恢复 | 有：`U/tools/resume.sh` + `resume.py`：事务在 `~/mu300-backups/*/transaction.json`，`resume_validate` 201 校验设备/槽位/GPT 两份 CRC/区域/token/工具身份；`--resume` / `--no-resume` / `--transaction` | 无 | 有：`--resume` + `load_resume` 486 + `validate_resume_package` 458（boot/rootfs/文件系统工具校验和需匹配）；`package-manifest.json` 随事务保存 | 有：`resume` / `retry` / `cancel`；`export` / `import`（`recovery_records.py:import_record` 重定位路径，不改备份字节）；`boot_recovery`、`install_evidence` | 无 |
| 事务记录 | 有：`resume.py` 的 JSON，`state` 为 `prepared-request` … `installed`，原子替换（`save` 143） | 无 | 有：`transaction()` 430，格式 1，同目录同文件名 `transaction.json` | 有：`Store` state.py:99，`VERSION=1`；设备身份、profile、槽位、存储几何、原分区布局、内容寻址载荷身份、备份、`effects` 台账、`revision`；另有 `legacy` 字段指向 desktop 的 `transaction.json`（嵌套） | 无（只有 `$MU300_TF_STATE` 日志目录） |
| 写入台账 / 幂等 | 部分：靠 `resume.py` 的 `state` | 无 | 部分：GUI 下 `GUI.action(effect, …)`（如 `root-part-write`、`root-free-write`、`boot-and-misc-<哈希>`），CLI 下无 | 有：`Context.effect` state.py:227（started / done，`retry_safe`）；已完成的写入跳过，不确定且不可重复的写入停下读回 | 无 |
| 设备 / 事务锁 | 无（设备端 `android-install.sh` 没有锁；`resume` 靠事务态） | 无 | 无 | 有：`DeviceLock` state.py:64，按 CID 与按序列号两把 OS 级锁（Windows `msvcrt.locking`，其他 `flock`，进程异常退出内核自动释放）；`uninstall.py:292`、`install_evidence.py:290`、`legacy_cli.py:69` 也取锁 | 有：设备端 `lock-$boot_id` 目录（`tf-install-worker.sh` 55–58）：同一次开机内只允许跑一次，失败后须重启 Android |
| 阶段超时与卡死处理 | 无 | 无 | 部分：`Android.call` 每 10 秒打印“Working…”，超时抛错不重试 | 部分：`Context.boundary` 取消边界；等待 Android 初始化 / 授权 / root 不设截止 | 有：`tf-stage.sh`：每阶段有总时限；只看块设备计数和日志增长，120 秒无进展即终止、写 `reboot-required`、不再 sync |
| 破坏性操作的确认 | 有：输入词 `INSTALL`、`ERASE`、`overwrite`、`UNINSTALL`；`keep` / `reset` 需选择；默认答案永远不是破坏性的；`@stdin` 可由图形界面中途作答 | 有：`INSTALL`、`ERASE`、`overwrite`（`install.sh` 215、322、581；`uninstall.sh` 78 `UNINSTALL`），无答案文件，stdin 关闭时会阻塞（推断） | 有：CLI 下 `confirm()` 124 要求输入 `yes`；GUI 下 `confirm` 直接返回，由 `ctx.boundary()` 与 `start(confirmed:true)` 代替；删 userdata 需 `--format-userdata` 或交互 `yes` | 有：`plan` → `confirmed:true` 才能 `start`；`format_android` 需单次 `reset_token`；`model_mismatch` 需 `yes`+token；`online_fallback` 需 nonce+`yes`；`nv_recovery`、`expand_reset` 同类 | 无：刷入 ZIP 本身即确认；`FORMAT=1` 会清空 TF 第一分区或整卡 |
| 密码处理 | 有：`MU300_ANS_PASSWORD`、`MU300_ANS_KEEP_PASSWORD`、`MU300_ANS_CURRENT_PASSWORD*`；`U/tools/android-pwcheck.sh` 在设备上校验现有哈希（MATCH / NOMATCH / LOCKED / NOUSER / UNVERIFIABLE）；`sha512crypt.py` 在主机端生成哈希 | 有：`install.sh` 505 `PWHASH`（新密码）；无“保留密码并校验” | 部分：`PWHASH:''`，首次默认 `root/root`，更新保留（`D/README.md` 首行） | 部分：同 ③ 的默认；SSH 密码仅内存、不保存（`verify_openwrt`）；`record['secrets']['wifi_key']`（见 4.2 第 16 条） | 部分：`PWHASH=''` |

### 2.6 卸载、更新、OTA

| 功能 | ① 原版 | ② 根目录脚本 | ③ desktop | ④ installer | ⑤ Magisk |
|---|---|---|---|---|---|
| 卸载 | 有：`U/uninstall.sh` / `.ps1`：misc 设为 Android 槽、把 Android boot 拷到 Linux 槽、擦除 Linux 文件系统（secure / quick / keep）、清理残留；SD 卡擦 mu300sd 前 64 MiB；`MU300_ANS_WIPE`、`MU300_ANS_SD_WIPE`、`MU300_ANS_GROW` | 有：`uninstall.sh`（同一思路，只处理隐藏区域；遇到 GPT `mu300root` 拒绝）；`uninstall.ps1` | 无（README 明说不提供） | 有：`I/backend/uninstall.py:Uninstaller` 323，`uninstall_worker.py`、`uninstall_boot.py`、`uninstall_growth.py`；日志 schema 1/2/3；无原记录时用 `install_evidence.inspect_installation`；GPT 两份比对、`openwrt.uninstall=1` 阻止新安装 | 无（只有 `install-magisk-module.sh --remove` 移除切换模块） |
| 更新（保留设置） | 有：设备端 `android-install.sh UPDATE=1`（保留用户包 `upk_*`、`etc/config`、账户 `merge_accounts`）；降级保护 `DOWNGRADE` / `MU300_DOWNGRADE=yes`；`mu300-update`（设备上） | 部分：`install.sh` `UPDATE=1`，设备端用 `T/android-install.sh`，**没有降级保护**（`DOWNGRADE` 在 `T/android-install.sh` 中 0 处，在 `U/tools/android-install.sh` 中 10 处） | 有：`--update` → `update_control.py`（打包时被换成 `I/backend/mu300_update.py`），SSH 上传，`local-update.sh`，`openwrt.new` / `openwrt.old` 交换，保留旧目录做原生回滚 | 有：method `update`；`probe_update`；`Service.wait_openwrt` 743；更新前取 `update_boot_id`，提交后重启，用不同的启动 UUID + 绑定 CID + 实测容量确认；`verify_openwrt` | 无 |
| OTA / 差分 / 发布索引（阶段 F 已删除差分部分，改为设备端全量更新，不再移植） | 部分：设备上的 `mu300-update`（LuCI / 命令行）；`U/tests/update-experiment/` | 无 | 无 | 有：`ota_analyze` / `ota_export` / `ota_export_index` / `ota_package` / `ota_probe` / `ota_apply` / `ota_status` / `ota_reboot`；`I/backend/ota_desktop.py`；设备端运行时 `I/runtime/luci-app-unisoc-ota`（`engine.py`、`boot.py`）；`I/ota-native/lz4raw.c`；Diff Studio；`release-index` | 无 |
| SSH 绑定与最终校验 | 无（外部工具 `U/tools/mu300-ssh.py`） | 无 | 有：`ssh_exec` / `ssh_upload`（无 SFTP 时用 `cat >`）；不持久化主机密钥，换设备不阻塞；仍要求 root 密码 | 有：SSH 主机密钥指纹在计划与执行间绑定；最终校验绑定硬件 CID；读取原始 ext4 超级块核对容量，不依赖 `od` / SFTP | 无 |

### 2.7 自动化、协议、GUI、i18n、日志、测试

| 功能 | ① 原版 | ② 根目录脚本 | ③ desktop | ④ installer | ⑤ Magisk |
|---|---|---|---|---|---|
| 答案 / 自动化接口 | 有：`U/tools/answers.sh`（`answers_load` 61、`answers_private` 39、`ask` 143、`ask_secret` 192）；每个问题一个具名变量，缺失即报变量名，同一问题重复出现即报错；`--answers FILE`、`MU300_NONINTERACTIVE`；答案文件须 0600、不是链接、属主正确；`@stdin` | 部分：`install.ps1 -Answers FILE`（每行一个答案，顺序固定，仍可用）；`install.sh` 无 | 无：只有 `--no-pause` / `--pause`、各 `--xxx` 选项；交互用 `input()` | 部分：协议 1 的命令集合（见下行）取代答案文件；`choices` 参数承载选择 | 部分：`mu300-install.conf` / `MU300_ANSWERS`（`U/docs/INSTALLER-AUTOMATION.md` 的 Magisk 小节）；源码里 `customize.sh` 用写死的 `mu300-install.env` |
| 进度 / 事件协议 | 有：`@@mu300 {...}` 行；事件 `hello` / `step` / `info` / `question` / `download` / `verify` / `error` / `done`；最后一个事件必为 `done` 或 `error`；阶段名与百分比固定（`preflight` 2 … `done` 100） | 无 | 部分：文字输出；GUI 模式下经 `GUI.stage` / `transfer` / `action` | 有：协议 1，一行一个 JSON；响应 + `transaction` / `transfer` / `log` 事件；命令白名单（Rust `COMMANDS` main.rs:11 与 Python `Service.dispatch` service.py:152 两处）；`ui/src/protocol.ts` | 无：`ui_print` 文字；设备端阶段行 `[TF] stage: …` |
| 图形界面 | 有：Tk，`U/gui/mu300gui/`（`app.py` 1568 行、`controller.py`、`runner.py`、`model.py`），以答案模式 + 进度流驱动脚本，不复制安装逻辑；答案文件私有目录创建、运行结束必删 | 无 | 部分：`OpenWrt-Installer.exe` / `.py` 的菜单（文字）；GUI 由 ④ 提供 | 有：Tauri + React（`I/ui/src/main.tsx` 538 行）；移动端 `I/mobile/`（Android 当主机，`I/mobile/python/android_host/adb.py` 不需要 adb 可执行文件，USB Host 或 TCP） | 无（Magisk Action 按钮只用于切换模块） |
| i18n | 有：`U/tools/i18n.sh` + `U/i18n/{tr,zh}.tsv`（en 为源）；`tools/check-i18n.py`；GUI 另有 `U/gui/mu300gui/i18n.py`；答案可用本地语言（`evet`、`是`） | 有：同 ①（`tools/i18n.sh`，根目录 `i18n/{tr,zh}.tsv`） | 部分：字符串内嵌“英文 / 中文”双语，无语言选择 | 部分：UI 中英（`I/ui/src/i18n.ts`），无土耳其语；后端消息内嵌“英文 / 中文”；`help-i18n.ts` | 有：`locale.sh:mu300_install_lang`（zh / en）；`say_i18n`；`tf-stage.sh` 中英 |
| 日志 / 诊断 / 脱敏 | 有：`U/gui/mu300gui/masking.py:Masker`（序列号、IMEI/IMSI/ICCID、密码及哈希、Wi-Fi 密钥、adb 公钥、MAC、家目录名）；密码不进日志（事件只有 `"secret":"1"`）；`T/collect-logs.sh` | 无 | 部分：序列号只显示后 4 位（`Device ••••xxxx`）；其余明文 | 有：`debug.ndjson`（4 MiB 轮转，保留 1 份）；`diagnostics.redact` 8（序列号、CID、SSH 公钥、`record['secrets']`、密码类键、32 位十六进制 id 都会脱敏）；`diagnostics` 命令返回受限的脱敏报告；`traced()` 记录 legacy adb 调用 | 部分：`$MU300_TF_STATE` 日志目录留在 Android `/data`；vendor 暂存目录事后删除 |
| 测试与夹具 | 有：`U/tests/fakeadb.py`（566 行；带 `emmc` 目录时对块设备路径做真实 shell 执行）、`fakeemmc.py`、`fakegpt.py`、`fakedevice.py`、`fakeinstaller.py`、`fakeonline.py`、`fake_network_adb.py`；`test_answers.py`、`test_resume.py`、`test_online_shrink.py`、`test_android_install.py`、`test_bootchain.py`、`test_storage_lib.py`、`test_wireless_shrink.py`、`test_gui.py`、`test_magisk_installer.py`、PowerShell `answers.Tests.ps1`、`installer.Tests.ps1`；Web 端 `tests/web/fake-adbd.mjs` 等 | 部分：根 `tests/test_installer.py`（只测设备选择）、`tests/installer.Tests.ps1`，没有假 adb | 部分：`tests/test_desktop_installer.py`（583 行）、`test_desktop_free_space.py`、`test_desktop_free_loop.py`、`test_desktop_binary_io.py`、`test_desktop_fsck.py`、`test_tf_*.py`、`test_ufs_storage.py`、`tools/verify-desktop-installer.py` | 有：`I/tests/` 约 140 个测试文件（`test_state.py`、`test_recovery.py`、`test_uninstall*.py`、`test_online_shrink.py`、`test_wireless_adb.py`、`test_usb_config.py` 内的 `FakeAdb` 等）；没有统一的假 adb，各测试自带桩（推断） | 部分：`tests/test_tf_reliability.py`、`test_tf_slots.py`、`test_tf_requirements.py`、`test_bootchain.py`（Magisk 与 `android-bootchain.sh` 两份副本须逐字节一致） |
| 自更新 / 版本检查 | 有：`U/tools/self-update.sh`（先把本地工程更新到 GitHub 最新；`MU300_NO_SELF_UPDATE=1` 跳过；有未完成事务时不更新） | 有：`T/self-update.sh`（`install.sh` 在最前面调用） | 无 | 无（发布由包带版本；`hotfix.py` / `apply_hotfix.py` 为 Windows 主机侧补丁覆盖层） | 无 |

### 2.8 范围外（只做 OpenWrt）

下列功能只为 Ubuntu 或双系统存在，不进入新引擎，也不作为对等项。

| 功能 | 位置 |
|---|---|
| 范围外（只做 OpenWrt）：系统选择 Ubuntu / OpenWrt / 两者（`MU300_ANS_SYSTEMS`、`choose_systems`、`SystemsDefault`、`NEED_UBUNTU`、`NEED_BOTH`） | ① `U/install.sh:choose_systems` 856；`U/install.ps1:SystemsDefault` 等；② `install.sh` 265–267、311 |
| 范围外（只做 OpenWrt）：Ubuntu 版本（24.04 / 26.04，`rootfs_file`） | ① `U/install.sh` 893；② `install.sh` |
| 范围外（只做 OpenWrt）：双系统时“哪个系统启动”（`MU300_ANS_BOOT_OS`、`mu300-os`） | ① `U/install.sh`；设备端 `BOOT_OS` 对 OpenWrt 单系统仍写入 `.mu300/boot-os` |
| 范围外（只做 OpenWrt）：Ubuntu 的 Cockpit 面板（`MU300_ANS_PANEL`、`mu300-extra-panel`） | ① `U/install.sh`；`U/tools/make-extra.sh` |
| 范围外（只做 OpenWrt）：Ubuntu 的 apt 用户包保留（`upk_dpkg`、`upk_apt_keep`、`upk_units`）、Ubuntu 帐户 `ubuntu`、Ubuntu 密码单独答案 `MU300_ANS_CURRENT_PASSWORD_UBUNTU` | 设备端 `T/android-install.sh`、`U/tools/android-install.sh`（OpenWrt 的 apk `world` 保留逻辑要保留，见 4.1） |
| 范围外（只做 OpenWrt）：`WIPE_LEGACY`（清理“第一代”根目录里的 Ubuntu） | `T/android-install.sh` 150–156 |
| 范围外（只做 OpenWrt）：本地构建模式 `--build`（用 docker 构建 Ubuntu rootfs 并生成哈希；构建统一走 `tools/build-release.py`，见 AGENTS.md） | ① ② `install.sh` 1225 起 / 556 |
| 范围未定（不属于 Ubuntu，但需要先定是否在载荷格式 4 里作为组件）：VPN 模块、Passwall2 额外包 | ① `fetch_vpn_module` 241、`fetch_passwall2` 269，`MU300_ANS_VPN`、`MU300_ANS_PASSWALL2`、`MU300_PASSWALL2_EXTRA`；设备端 `mu300-extra-*.tar.gz` |

### 2.9 Pro 副本（`platforms/ums9632/`）与本测绘有关的实质差异

事实（按 `diff` 的行数，未运行任何东西）：

- `install.sh` / `install.ps1` / `uninstall.sh` / `uninstall.ps1`、`tf-storage.sh`、`tf-stage.sh`、`customize.sh`、`switch.sh` 与根目录相同。
- `desktop/installer.py`（57 行差异）：多了 `MU3356` / `F50PRO`（ums9632）与 `MU5358*` / `U30PRO` 的型号识别；`preflight_native`、`native_u30pro.py`（原生 boot 容器）；Pro 在备份时对 pull 加 888 秒传输预算；`update()` 改为直接加载 `installer/backend`（不经 `update_control.py`）。
- `tools/tf-install-worker.sh`：`MU300_TF_DEFER_BOOT=1` 时不在设备端写 boot 与切槽，由电脑端 `a.flash` 之后做。
- `tools/android-install.sh`：Pro 在 `MU300_VENDOR_STAGE` 下对新根重新导入厂商文件（`MU300_PLATFORM=u30pro`）。
- `tools/android-bootchain.sh` 与 `bootchain.sh`：ums9632 平台的型号门限。
- Pro 的 `tools/build-openwrt-tf-magisk.sh` 没有 MU300 版那条把 `customize.sh` 替换成中止桩的 `printf`，所以 **Pro 的 Magisk TF 模块仍然是可安装的**；MU300 的不是（5.3）。
- 推断：`installer/backend` 在两边内容一致（`diff -rq` 只发现 `.git` 文件不同）；Pro 的差异集中在 `desktop/` 与 `tools/`。

## 3. 设备端工作脚本：新引擎要保留的共同契约

设备端脚本是五条路径共享的“真正干活的人”。每个脚本列出：谁调用它、输入、输出与退出码、以及其中的安全检查。除非特别说明，输入来自环境变量文件或参数。

### 3.1 `tools/android-install.sh`（设备上以 root 运行，约 600 行；原版 1076 行）

- **调用方**：① `install.sh` / `install.ps1`（推送后 `su -c sh`）；② 根目录脚本；③ `D/installer.py --tf` 里的私有副本（插入 `desktop_configure` 钩子，替换点是行 `rm -rf "$M/$os" && mv "$M/$os.new" "$M/$os"`，该行必须恰好出现一次，否则报“Unsupported Android installer version”）；⑤ 由 `tf-install-worker.sh` 的 `rootfs` 阶段调用。④ 经 ③ 间接调用。
- **输入**（`/data/local/tmp/mu300-install.env` 或 `$MU300_PAYLOAD_DIR`）：`SD_MODE`、`SD_DEV`、`OFF`、`SIZE`、`OFF_S`、`SIZE_S`、`FORMAT`、`OSES`、`WIPE_LEGACY`、`UPDATE`、`BOOT_OS`、`DEFAULT_LINUX`、`BOOT_ATTEMPTS`、`PWHASH`、`IMPORT_HOTSPOT`、`KERNEL`、`SYNC_BOOTCHAIN`；原版另有 `DOWNGRADE`。文件：`mu300-<os>.tar.gz`、`mu300-vendor-<os>.tar.gz`（或 TF 路径的 `mu300-openwrt.tar.gz` + `$MU300_PREPARED_VENDOR`）、`rootfs-critical.sha256`、`rootfs.requirements`、`mu300-extra-*.tar.gz`。
- **输出**：行前缀 `[device]`；成功时最后输出 `MU300-INSTALL-OK`（主机端据此判定成功；`set -e` 保证失败时到不了这一行）；根上写 `.mu300/boot-os`、`.mu300/boot-attempts`、`boot/kernel`、`boot/installed.kernel`、`etc/mu300/*`。
- **关键检查**：内部区域在设备上再次验证不与任何分区或备份 GPT 重叠（`SIZE_S ≥ 8`、`OFF_S ≥ end`、`SIZE_S ≤ disk-34-OFF_S`）；区域已被 loop 附着则拒绝；`FORMAT=1` 但区域里是别人的 ext4（标签不是 `mu300root` / `mu300sd`）则拒绝格式化；`FORMAT=0` 但没有对应标签的文件系统则要求 `FORMAT=1`；SD 路径先 `tf_release`、超级块读取必须恰好 4096 字节；`rootfs-critical.sha256` 与（TF）`vendor.sha256` 校验；格式化后空间与 inode 充足检查；安装后再次校验并确认 `boot-os` 与请求一致。
- **路径差异**：`T/`（根）无 `DOWNGRADE`、无 UFS（`mmcblk0` 硬编码 4 处）；`U/tools/`（原版）有降级保护、UFS、Ubuntu 与 extras 的完整逻辑。TF 分支只在 `T/` 中使用 `MU300_TF_STATE`（需求文件检查、`required_kib` / `required_inodes`）。

### 3.2 `tools/tf-install-worker.sh`（约 92 行，只在根目录与 Pro）

- **调用方**：③ `D/installer.py --tf`（`a.run('… sh "$P/tf-install-worker.sh"')`）；⑤ `customize.sh`（源码）。
- **输入**：`MU300_PAYLOAD_DIR`、`MU300_INSTALL_TMP`、`MU300_BUSYBOX`、`MU300_TF_BOOTDEV`（对侧 `boot_X`）、`mu300-install.env`、`payload.sha256`、`boot-linux.img` + `boot-linux.sha256`、`rootfs.requirements`（一行：KiB、inode）。
- **阶段**（经 `tf-stage.sh`，括号为时限秒）：`preflight`(180)、`vendor-preflight`(180)、`staging-space`(30)、`rootfs`(1200)、`boot-write`(60)、`boot-readback`(60)、`arm-slot`(60，调用 `switch.sh --no-reboot`)。
- **关键检查**：`payload.sha256` 校验；boot 镜像的 sha256 与 `.sha256` 文件一致；`/system/bin/mke2fs` 存在；`SD_DEV`、boot 设备是块设备；容量够 `required_kib` 与 `required_inodes`（`tf_capacity`）；对齐后的 boot 读回大小不超过分区；`misc` 至少 4 KiB；启动链预检；需要 128 MiB 暂存空间；vendor 暂存不超过 192 MiB / 8192 个文件；回读需要 `boot 大小 + 32 MiB` 空间。
- **锁**：`/data/local/tmp/lock-<boot_id>` 目录；已存在即拒绝（失败后须重启 Android）。
- **输出**：日志目录 `$MU300_TF_STATE`（`log.XXXXXX`），每阶段 `output.log` / `result`；超时时写 `reboot-required`，退出码 124。

### 3.3 `tools/tf-storage.sh`（约 141 行）与 `tools/tf-stage.sh`（约 66 行）

- `tf-storage.sh` 被 `android-install.sh` 与 `tf-install-worker.sh` source。函数：`tf_die`、`tf_step`、`tf_mounts_for_ids`、`tf_namespace_gone`、`tf_release`（必须在 init 的挂载命名空间里；只接受 `mmcblk1` / `mmcblk1p*`；有 device-mapper 或堆叠持有者就拒绝；逐个 `sm unmount`，最多 15 秒；不用强制或懒卸载；其他命名空间里仍挂载则拒绝）、`tf_read_super`（读 8 个扇区，必须恰好 4096 字节，短读不当作空盘）、`tf_read_requirements`（容忍 CRLF，拒绝多余字段）、`tf_capacity`（按扇区算，避免 Android mksh 的 32 位字节算术溢出）。以 `--release DEV` 方式直接运行时只做释放。
- `tf-stage.sh`：`name limit cmd…`；子进程用 `setsid` 起新进程组；每 2 秒轮询输出，`mmcblk1/stat` 加日志大小无变化 120 秒或总时限到即 TERM 后 KILL，写 `reboot-required`，不做 sync、不重试，退出 124。

### 3.4 `tools/android-bootchain.sh`（约 203 行；`android/magisk/mu300-linux-switch/bootchain.sh` 必须与之逐字节一致，`tests/test_bootchain.py` 验证）

- **子命令**：`check`（只读）、`sync [BACKUP_DIR]`、`help`；`MU300_LIB=1` 只加载函数。
- **输出**：`BOOTCHAIN-PLAN <android槽> <linux槽> [有差异的名字]`；`BOOTCHAIN-REFUSED: <原因>`（退出 1，未写任何东西）；`BOOTCHAIN-OK …`；`BOOTCHAIN-FAILED: …`（退出 1 表示已恢复并校验，退出 2 表示无法恢复，备份在 BACKUP_DIR，不要启动该槽）。主机端依赖这些前缀，不解析自然语言。
- **只允许复制** `uboot sml teecfg trustos vbmeta`；`bc_allowed` 显式排除 nv、prodnv、miscdata、persist、cali、boot、userdata、modem 等。
- **拒绝条件**（`bc_setup`、`bc_scan`）：非 root；不是 Android（无 `getprop`）；型号不在 F50 / MU300 / U30Air / V50(MU3351，ums9620) / M3(MU5352，ums9620)；槽位未知；缺 misc / boot_a / boot_b；运行槽的 boot 是 Linux 镜像；misc 里没有 `BCAB` 魔数；Android 槽“未标记成功启动”（priority 位和 successful 位）；对侧槽被设置为下次启动且里面不是 Linux（例如有 Android 更新待重启）；任一镜像两槽是同一分区、大小不同或读不出。
- **sync 的写入顺序**：先把两槽中有差异的镜像备份，再复制 Android 槽的，逐个读回（先清缓存），失败则从备份恢复并再校验。

### 3.5 其他被调用的设备端脚本

| 脚本 | 谁调用 | 输入 / 输出 / 备注 |
|---|---|---|
| `D/android-image.sh` | ③ `--data`、`--part`、`--reinstall-part`、续装 | 读 `desktop-settings.env`；在 `$T` 生成 `openwrt.ext4.new`；主机随后用 `sha256sum` 取校验和 |
| `D/android-write-part.sh DEV CID SECTORS SHA` | ③ `direct_write` | 要求 `PARTNAME=mu300root`、CID 一致、大小一致、无 holders、未挂载（遍历 `/proc/*/mountinfo`）、镜像哈希一致；`dd conv=fsync` 后回读哈希 |
| `D/android-write-free.sh DISK CID TOTAL START NEED SHA FRONT TAIL` | ③ `free_write` | 必须是 `mmcblk*` 或 `sd*`；要求 Android Toybox `losetup -S`；GPT 新旧文件长度、对齐（2048 扇区）、`start+need ≤ tail`、loop 偏移与大小限制；GPT 先后写入并回读（`check_gpt`） |
| `D/android-loop.sh` | `android-write-free.sh` | 把 BusyBox 的 `/dev/loopN` 映射为 Android 的 `/dev/block/loopN`，必要时 `mknod`，占位非块设备则拒绝 |
| `D/boot/install-part.sh`、`part-prepare.sh`、`part-progress.sh`、`ext4-geometry.sh`、`storage.sh`、`mu300-gpt` | ③ 打包进“离线启动补充”，在 initramfs 中运行 | 离线缩容 / 建根；进度在 `http://192.168.77.1:8089/progress.txt`；安装完成后重启一次进入 OpenWrt |
| `T/mu300-vendor-from-device.sh` | `tf-install-worker.sh`、`prepare_payload` | 从当前 Android 导入 Wi-Fi/蓝牙固件与 Android 运行库；`MU300_VENDOR_FROM_DEVICE=1` |
| `T/android-mount-mu300root.sh [-u] DIR` | `android-install.sh` | 以 `MU300_OFF` / `MU300_SIZE` 做有界 loop 挂载；`-u` 卸载 |
| `M/mu300-linux-switch/switch.sh` | `tf-install-worker.sh arm-slot`、Magisk 的 Action、`mu300-linux` | `--no-reboot` 只设置试启动；只写 misc 的 32 字节（`BCAB` 块，目标槽优先级最高、`tries_remaining=2`，因为 LK 把 1 视为已失败）；必须先读现有块、改槽后缀与两个元数据字节并重新计算 CRC32 |
| `U/tools/android-online-shrink.sh`、`U/tools/f2fs-online`、`I/device/f2fs-online.c` | ① resume.sh、④ `online_shrink.py` | 在线 F2FS 缩容；`F2FS_IOC_RESIZE_FS` |
| `U/tools/android-pwcheck.sh`、`U/tools/android-usb.sh`、`U/tools/android-web.sh` | ①、①′ | 密码校验、USB 功能切换、浏览器安装器的设备端 |
| `I/backend/uninstall_worker.py`、`uninstall_boot.py` | ④ 卸载 | 以嵌入的 BusyBox 脚本作为 ramdisk overlay，在 root 挂载前运行 |
| `D/local-update.sh`、`I/runtime/…/mu300-update-library.sh` | ③④ 更新 | 在 OpenWrt 上执行：用 BusyBox 补缺失命令、`rootfs.requirements` 检查、`boot-desktop.img` 必须恰为 64 MiB、`/run/mu300/linux-slot`、`/run/mu300/misc-dev` |

## 4. 新引擎必须保留的行为

分两部分：4.1 是每条路径都有的安全规则，4.2 是我读代码时认为最容易在重写中丢掉的具体行为。每条后面是出处。凡是“推断”，说明它不是代码或文档直接写出的结论。

### 4.1 贯穿所有路径的安全原则

1. **先检查后写入，写入前复查。** 任何写 boot 或 misc 之前，必须再次确认 Android 仍在原槽、镜像确为对侧槽构建（`U/install.sh:write_linux_boot` 451；`D/installer.py:_flash` 405 的 `getprop` 复查）。
2. **写后读回，失败回滚。** boot 写后整段 `cmp`（或按长度的哈希），失败则恢复原镜像并再比对；misc 同样先备份 32 字节，写后回读，失败就恢复（`D/installer.py:_flash`；`D/boot_control.py:boot_installed_mu300`）。恢复失败要明确输出“不要切槽 / 不要重启”（`BOOT RESTORE FAILED`、`MISC RESTORE FAILED`）。
3. **永不写当前 Android 槽的 boot。** 它是镜像的基础，也是启动器失败时的回退。
4. **只写 misc 的 32 字节**（`BCAB` 块，偏移 0x800），而且必须基于读到的现有块修改并重算 CRC32，不能用写死的块；`tries_remaining=2`（LK 把 1 当成已失败）（`M/README.md`，`D/boot_control.py:trial_control`）。
5. **启动链只复制五个分区**，永远不碰 NV、校准、modem、persist（`android-bootchain.sh:bc_allowed`）。
6. **不使用 fastboot**（AGENTS.md）；保持 dd + 二进制 adb 传输。
7. **没有执行任意 shell 的命令**；协议命令有白名单；前端传来的序列号必须对应真实设备（PROTOCOL.md）。
8. **默认答案永远不是破坏性的**；破坏性词语（`INSTALL`、`ERASE`、`overwrite`、`UNINSTALL`）必须明确给出（`U/docs/INSTALLER-AUTOMATION.md`）。
9. **型号不符是一个带 token 的 `yes` 决定，不是写死的允许列表**；其他完整性与分区检查仍然有效（AGENTS.md；`I/backend/model_compat.py`）。
10. **保留无条件的 OpenWrt 用户包与配置保留逻辑**（`upk_manual`、`upk_installed`、`upk_record`、`image_own_save` / `restore`、`merge_accounts`、`stale_config_clean`；`T/android-install.sh` 约 150–340 行）。只有 Ubuntu 的 dpkg / apt 部分可删。

### 4.2 容易丢失的具体行为

存储与 GPT

1. **GPT 两份都要验证。** 主、备份头与表的 CRC、两份表内容相同、`userdata` 条目与运行中内核看到的起点和大小一致，否则停下并要求重启 Android（`D/installer.py:Android.gpt` 321–346；`U/install.sh` 552 对 `UD_START` 与 `LAST_FIRST` 的比较）。不要自动移动备份 GPT 或放宽可用边界（`D/README.md`）。
2. **写 GPT 的顺序：先备份副本，后主副本**，写后读回并比较；任何一步失败都不能再继续写 boot（`install.sh` 约 223–229 的注释；`D/installer.py:free_write` 的“GPT readback failed; boot selection was not changed”）。
3. **“未分配”不等于“空”。** 在候选区间起点读 4 个扇区：ext4 魔数 `53ef`（偏移 1080）或 F2FS 魔数 `1020f5f2`（偏移 1024）命中就排除该空闲区间（`Android.gpt`）；原版另有 16 点采样 `region_dirty`，脏则需要 `overwrite`。
4. **对齐规则**：userdata 起点须 2048 扇区对齐，新区域边界落在 2 MiB 对齐，`start+need ≤ tail`；用户请求的 GiB 要先向下取整到 4096 扇区倍数；原版 `new_end` 公式里多减一个 `4096` 是为了让之后“续装”看到的区域不比所问的小（`U/install.sh` 619，FINDINGS 112）。
5. **UFS 与 4K 逻辑块**：几何一律用 512 字节扇区表示，只有 GPT 编码器用设备逻辑块大小（`D/boot/storage.sh` 头注释）；不得按枚举顺序选盘，不得退回到可移动或 USB 磁盘（`mu300_storage_parent`）。
6. **TF 卡只认 `mmcblk1`**，有 dm / 堆叠持有者就拒绝，必须在 init 挂载命名空间里，不强制卸载，不进入其他进程的命名空间（`tf_release`）。
7. **绝不格式化“别人的”ext4**：区域或 TF 上有 ext4 但标签不是 `mu300root` / `mu300sd` 就拒绝（`android-install.sh`）。
8. **加密状态未知时拒绝“保留数据”的缩容**，同时也拒绝“重置”路径里的未知状态（kano 规则，`U/install.sh` 595、607；`D/installer.py:encrypted` 163）。原 Android 存在加密映射或开销时，卸载的直接增长也要拒绝（PROTOCOL.md，schema 2）。
9. **userdata 最小保留 4 GiB、Linux 最小 800 MiB**（`MIN_ANDROID`、`MIN_LINUX`）；保留数据的缩容还要保证 `Android 数据 + 1 GiB 余量` 放得下（`D/installer.py` 663）。
10. **缩容只改 userdata，因为它是最后一个分区**，别的分区偏移不动，AVB 描述符与启动链保持有效；这是这条路径的全部安全论证（`install.sh` 注释，`resize-last-partition.py` 在改前验证两份 GPT 与所有 CRC）。
11. **在线（保留数据）缩容不能把传输错误或超时变成擦除**：只有一个 detached worker 持有“文件系统 + GPT”的提交；GPT 和 UUID 要保存原始与候选两份，已知的混合状态按回读继续，未知字节要求恢复；失败后只生成**未确认**的擦除计划，再次 `start` 才能擦除（PROTOCOL.md，`online_fallback`）。
12. **根目录 `install.sh` 的 make-room 不是对等基线。** 它把 userdata 前 32 MiB 直接清零、没有事务、没有备份、没有 token、没有 recovery 请求、用 `mmcblk0` 硬编码（`install.sh` 244）。原版注释指出文件级加密下“从外面清掉文件系统”会让 Android 无法挂载（`U/tools/resume.sh` 头注释，FINDINGS 112）。新引擎不能把它当作要保留的行为，而要以 ①③④ 的“事务 + 备份 + recovery 重置”为准（事实：行为差异；推断：根目录版是旧版）。

事务、续装与锁

13. **续装必须核对**：设备（序列号、CID）、Android 槽、GPT 两份与 CRC、区域边界、设备上的准备 token、安装器工具身份（包摘要 `package`、boot / rootfs / 文件系统工具校验和）；任一不符就停在写入前（`resume_validate`、`validate_resume`、`validate_resume_package`、`bind_resume_package`）。**token 写在区域起点、任何分区之外**，因此 Android 重置不会抹掉它（`U/tools/resume.sh` 头注释）。
14. **`prepared-request` 状态不是可续装状态**：说明准备阶段没完成，要求按普通流程重来（`U/tools/resume.py:check`）。
15. **阶段二写根之前不得再次“准备”**；已完成的 GPT 写入和格式化不能重放；重连不是重复写的许可；一个已 `installed` 的事务不能再传给“准备”写入函数（`I/backend/adapter.py:execute` 里的 `saved.get('state') == 'installed'` 分支；PROTOCOL.md）。
16. **写入台账**：每次写入先记意图、后记完成；已完成的跳过；不确定且不可重复的写入停下读回（`Context.effect`）。事务含 `revision`，保存先 fsync 再原子替换；UI 忽略较旧的 revision。
17. **未确认的计划不能被续装当作已授权的安装**（PROTOCOL.md）。
18. **锁**：按 CID 与序列号两把 OS 级锁，进程异常退出时内核释放；设备端另有自己的升级与分区锁（TF 的 `lock-<boot_id>`）。三种事务格式的互相识别见 5.1。
19. **卸载有自己的前置证据**：优先用原安装记录与校验过的 GPT 备份；没有记录时核对 GPT 两份、Linux 分区类型、对齐、内核节点几何、空闲且未映射、反向的 boot / ramdisk 路由、干净的 ext4 元数据和固定安装标记；证据不足就停下；`openwrt.uninstall=1` 已暂存时阻止新的安装或试启动（PROTOCOL.md，`install_evidence.py`）。
20. **更新后的确认用启动 UUID**：写入前取 `update_boot_id`，提交后重启，要求新的启动 UUID 不同、CID 一致、容量实测；响应的旧运行时仍属于等待，用户手动确认也不能绕过 UUID 检查；已完成的 `update-commit` 重启后直接去验证，不重复更新（PROTOCOL.md）。

板级与槽位

21. **槽位规则分裂**：根目录脚本要求 Android 在 a 槽（只写 boot_b）；原版、desktop、installer、Magisk 都按“Android 在哪个槽，Linux 就写对侧”。新引擎应统一为后者，但需要为 b 槽的老版本发布加版本门槛（`U/install.sh:slot_release_ok` 441：Linux 在 a 槽需要发布 ≥ v2026.10.10；事实：这是原版的规则，我未检查本项目发布是否仍适用）。
22. **启动链同步的闸门**：Android 槽必须已标记“成功启动”（priority 位非零且 successful 位置位），对侧不能处于“下次启动”且不是 Linux，运行槽不能已是 Linux 镜像，两槽对应分区必须是不同的同大小分区（`android-bootchain.sh:bc_setup` / `bc_scan`）。**在写入任何 rootfs 之前执行**（`android-install.sh` 开头，主机端 `bootchain_plan`），这样失败时没有写入任何东西。
23. **启动链备份**必须先落在 Linux 文件系统（`.mu300/bootchain/<时间>`），再复制到主机（`bootchain_pull` 用 `SHA256SUMS` 校验，拉不下来时只提示备份在 Linux 文件系统里）。
24. **Magisk 与 `android-bootchain.sh` 的副本必须相同**（`tests/test_bootchain.py`）。
25. **Pro 的原生 boot 容器**：`MU300_TF_DEFER_BOOT=1` 时设备端不写 boot / 不切槽，由电脑端做；对 `MU3356` 与 `MU5358` 用 ums9632 平台门限（见 2.9）。

传输与格式

26. **绝不用 `adb exec-out "su -c …"` 传二进制**：su 给命令分配 pty 时会把 LF 改成 CRLF。所有二进制走“设备上先落到文件，再 `adb pull`”或 `binary_io.pull_binary`（`U/install.sh:dev_pull` 289 注释，issue #2；PROTOCOL.md“没有 Base64 或压缩流备份路径”）。
27. **Android mksh 只有 32 位算术**：设备端不要用字节数做运算，一律用 512 扇区或字符串比较（`android-install.sh` 头注释；`tf_capacity`、`bc_size`）。
28. **有界 loop 必须用 Android Toybox 的 `losetup -S`**，BusyBox 的 losetup 无大小限制，不能顶替（`android-write-free.sh`；`D/README.md`）。
29. **备份的暂存空间检查先于 `dd`，逐分区单独暂存**；pull 失败留 `.partial`，不替换已验证的备份；暂存在 finally 中清理（PROTOCOL.md 的备份一段）。
30. **Windows 的 CRLF**：`tf_read_requirements` 兼容 LF 与 CRLF；`T/install.ps1` 的 `WriteUnix` / `PushUnix` 是为了不把 CRLF 推到设备（推断：原因是设备端 `sh`；证据是函数存在与命名）。
31. **“调度参数不得是 shell 命令”**：`env_args` 使用 `shlex.quote`；`settings()` 校验 SSID 1–32 字节、密钥 8–63 个 ASCII 可见字符、APN 正则（`D/installer.py`）。

答案、日志与秘密

32. **同一个问题第二次出现即报错**（防止答案死循环），**缺失答案报变量名**，不默默使用默认值（`U/docs/INSTALLER-AUTOMATION.md`）。
33. **秘密不入日志、不入环境继承**：密码类值只在一条命令的 stdin 里出现；答案文件创建时就是 0600、放在用户目录、结束即删；拒绝链接文件和他人所有的文件（`answers_private` 39）。
34. **`record['secrets']['wifi_key']` 以明文随事务保存在磁盘上**（`service.py:406`；公开快照中会剔除，`state.py:198`；日志会脱敏）。这与原版“密码不落盘”的做法不一致；新引擎要决定是否沿用（事实：存在；是否风险为推断）。
35. **前端不得提供 GPT 快照或命令文本**；卸载的重连序列号选择只在已满足 CID / profile / 槽位一致时才允许（PROTOCOL.md）。

## 5. 路径之间的差异、重叠与疑似死代码

### 5.1 耦合关系（事实）

- **④ 的写入路径其实是 ③。** `I/backend/adapter.py:Adapter.__init__` 78–125 加载包里的 `OpenWrt-Installer.py`（即 `D/installer.py` 打包后的拷贝），然后对它做运行时打补丁：`legacy.GUI = self`、`legacy.confirm`、`legacy.input`、`legacy.android_profile`、`legacy.Android.read` / `backup` / `call`、`legacy._storage`。`execute()` 最终调用 `self.legacy.install(...)`。因此“④ 有而 ③ 无”的能力（锁、台账、确认、脱敏、取消边界）都是靠打补丁叠上去的；重写时这两层要一起替换，不能只换其中一层。
- **③ 打包时被 ④ 覆盖。** `D/package.py` 第 50–51 行把 `boot_control.py` 换成 `I/backend/boot_image.py`，`update_control.py` 换成 `I/backend/mu300_update.py`，`binary_io.py` 取自 `I/backend/binary_io.py`；`windows_mtp.py` 取自 `I/backend/windows_mtp.py`。源码树里的 `D/boot_control.py`、`D/update_control.py`（一行 `from installer.backend.mu300_update import *`）不是实际发布的内容。
- **三套事务格式并存。** ① `resume.py`（`~/mu300-backups/*/transaction.json`，`prepared-request` … `installed`）；③ `D/installer.py:transaction()`（格式 1，同目录同文件名）；④ `I/backend/state.py:Store`（应用数据目录 `transactions/<id>/transaction.json`，`version=1`，`legacy` 字段指向 ③ 的文件）。推断：①③ 的 `find` 都扫描 `*/transaction.json`，同一目录下并存时会互相看到对方的文件，各自靠字段校验拒绝；我没有验证这一行为。
- **Magisk 的两个模块角色不同。** `mu300-linux-switch` 是常驻的“切到 Linux”模块，被 `tf-install-worker.sh` 的 `arm-slot` 和 `tools/install-magisk-module.sh` 使用；`mu300-openwrt-tf` 是一次性 TF 安装模块，见 5.3。
- **GUI 到引擎的契约有两份。** Rust `COMMANDS`（`I/ui/src-tauri/src/main.rs:11`）与 Python `Service.dispatch` 各自维护白名单。Python 有 `records`、`delete_record` 而 Rust 没有（移动端通过插件调用，`record-manager.tsx`）；Rust 与 Python 有 `reboot_device`、`expand_reset`、`ota_*` 而 `I/PROTOCOL.md` 的白名单段没有列出（文档落后于代码）。G1 已按代码更正该段（`ota_*` 已在阶段 F 删除），Go 引擎以 `docs/INSTALLER-CONTRACT.zh-CN.md` 第 5 节为准。

### 5.2 与草案不一致的描述（事实）

- 草案把“根目录 `install.sh` / `install.ps1` / `uninstall.sh`”描述为“从 Magisk 包安装和卸载”。实际上根目录脚本是原版的**旧版精简分叉**：只有 `--check` 与 `--build`，没有 `--answers`（ps1 除外）、`--resume`、`--backup`、`--package`、无线 ADB、在线缩容、TF、UFS、降级保护；仍含 Ubuntu；默认从 `dikeckaan/mu300-linux` 下载（`install.sh` `REPO`）。与 Magisk 包没有直接关系。
- 草案说原版 `install.ps1` 为 2575 行：属实（`wc -l`）；根目录 `install.ps1` 为 793 行。

### 5.3 疑似死代码或不可达代码（每条列证据；“推断”是我的判断）

1. **`M/mu300-openwrt-tf/customize.sh`（及其 `locale.sh`）在 MU300 的现行构建里不可达。** 事实：`tools/build-openwrt-tf-magisk.sh` 在打包 ZIP 前执行 `printf … abort "Open this Fusion ZIP in OpenWrt Installer; choose TF for a card install." > "$STAGE/customize.sh"`，覆盖了该文件；`D/package.py:assemble` 再把它搬到 `payload/` 并写一个外层 `customize.sh` 去 source 它。所以刷入 Magisk 会直接中止。同一构建也只放 `boot-components.bin`，不放 `boot-linux.img`，而 `tf-install-worker.sh --preflight` 需要后者，只有桌面安装器会生成它。推断：设备端“Magisk 里直接装 TF”在 MU300 上已被有意关闭，TF 路径实际只通过 ③ / ④ 进入，`tf-install-worker.sh` 才是活的部分。Pro 的 Fusion 载荷由 `platforms/ums9632/tools/u30pro-package.py` 生成，同样写入直接中止的 `customize.sh`（第 621 行）。Pro 树里那份 `build-openwrt-tf-magisk.sh` 没有这条覆盖，但 Pro 构建并不调用它，只有测试把它当文本读取（2026-11-29 复核更正）。所以三个 Fusion 载荷都拒绝 Magisk 刷入。
2. **`D/windows_mtp.py` 的 Windows MTP 处理是空操作。** `I/backend/windows_mtp.py:prepare_devices` 返回 `None`，docstring 写明“Confirmed tasks now prepare Android USB functions through usb_config.py”；`D/installer.py` 213–221 仍条件加载它并调用。
3. **`D/boot_control.py`（源码树版本）与发布版本不同**（见 5.1）：源码树里的 `boot_installed_mu300` 没有 `repair` 参数，发布版（`I/backend/boot_image.py`）有；`D/update_control.py` 只是转发桩。推断：源码树版本只在“直接从源码树运行 `desktop/installer.py`”时才被用到，不是发布内容。
4. **根目录 `install.sh` / `install.ps1` / `uninstall.sh` / `uninstall.ps1`**：不是死代码，`README.md` 与若干文档仍引用，但已被 `OpenWrt-Installer` 取代（`docs/INSTALLER-UNINSTALL-20261016.zh-CN.md`：旧卸载脚本遇到 GPT `mu300root` 转而提示使用 GUI）。推断：功能上是原版的退化副本，见 5.2。
5. **文档漂移**：`I/PROTOCOL.md` 第二段声称“规范实现是 `e5-linux/installer`，`sync.py` 生成镜像”；AGENTS.md 已改为 submodule 固定提交，禁止镜像。该段落是过时的描述，不是执行路径。
6. **`I/backend/ota_engine.py`、`ota_package.py`、`ota_runtime.py`、`release_index.py`** 是 3–13 行的加载器，通过 `resource()` 执行 `I/runtime/` 里的真实代码（`exec(compile(...))`）。不是死代码，但要注意“新引擎要重写的是 `runtime/` 里的那份”。
7. **`U/` 下的 Ubuntu 与 Web 安装器相关代码** 与 OpenWrt 范围无关，见 2.8；①′ 的 WebUSB 安装器不在本项目五条路径内，但在 `upstream/` 里存在完整副本与测试。

### 5.4 我没有确认的事项

- 没有运行任何测试，因此“有测试”只表示测试文件存在，不表示通过。
- 没有核对 `U/install.ps1`（2575 行）与 `U/install.sh` 的逐项行为是否一致；表里把两者合并为“原版”。草案也指出两者各写一套，这是一个独立的对等风险。
- 没有逐行阅读 `I/backend/online_shrink.py`、`expand_space.py`、`uninstall.py`、`install_evidence.py`、`native_boot.py` 的全部实现，表里的描述来自函数名、模块 docstring 与 `PROTOCOL.md`。
- 没有检查 `D/boot/install-part.sh` 内部的离线缩容细节，也没有检查 `desktop/files/boot/repair`（`package.py` 引用但源码树中没有 `D/files/`，推断：由构建时注入）。
- `MU300_ANS_*` 变量表以 `U/docs/INSTALLER-AUTOMATION.md` 为准；其中仅 Ubuntu 的变量已在 2.8 标为范围外，其余在新引擎的问题模型里仍要有对应的具名变量，是否保留原名需要在 G1 定下。G1 的决定：不沿用原名，改用 `FUSION_ANS_*`，见 `docs/INSTALLER-CONTRACT.zh-CN.md` 2.4 与 D17。
