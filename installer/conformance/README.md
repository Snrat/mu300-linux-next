# 对照工具：Go 引擎与 Python 参考实现逐场景比对

`docs/INSTALLER-CONTRACT.zh-CN.md` 定下的接口，在这里落实成可重复运行的比对。每个场景先让 Python 参考实现跑一遍，把规范化后的轨迹作为基线提交；之后 Go 版跑同一个场景，轨迹必须相同，差异只能是契约第 9 节登记过的（D1…）。G6a 起 Go 版分两层比较，见“两层比较”一节。

状态：G1。下面的“组成”一节按实现顺序排列。

进度：

- [x] 假 adb：`installer/engine/internal/fakedev` 与 `cmd/fakeadb`。测试在 Linux 上跑脚本层和沙箱存储层（含“沙箱里的命令写不到主机”的检查），在 Windows 上跑脚本层。
- [x] 测试包（`make_bundle.py`）、假设备（`device.py`）、参考驱动（`reference.py`）、运行器（`run.py`）和第一批 6 个基线：设备列表 2 个，`--check` 的只读部分 3 个（原厂布局、已安装、未加密且有空闲区），`--backup` 1 个。从全新组出的包重跑，结果与基线逐行相同；`tests/test_engine.py` 的 `Conformance` 在 Linux（bubblewrap、Go 1.27）上每次都这样重跑。
- [x] Go 侧第一批（G2）：`devices-*` 和 `check-*` 由 Go 版的协议服务回答同样的请求，响应和设备轨迹与基线逐行相同；`backup-u30air` 由 `fusion-install --backup` 执行，设备轨迹和 17 个备份文件（含 `identity.json`、`checksums.json`）逐字节相同。`tests/test_engine.py` 的 `Conformance` 两个方向都跑。之后每实现一个模式，就给对应场景加上 `go` 一节。
- [x] G2 第二批 23 个场景，Python 与 Go 两侧逐行相同：五个机型（F50、V50、M3、U30 Pro、F50 Pro）的产品选择；型号不明和 V50 平台不符被拒绝；未签名（无 `allow_unsigned`）、签名文件损坏、非发布密钥签名、用途不符的签名被拒绝；未授权设备、两台设备时的序列号选择；Android 未开机完成、未完成初始化、没有 su、su 未授权四种未就绪状态；空闲区起点的旧 ext4 和早期 MU300 原始偏移处的旧 F2FS 不算空闲；以及 `fusion-install` 的 `--devices`、`--check` 在成功、未获 root、未签名时的设备通信与退出码。共 29 个场景。
- [x] G3a 规划（`plan`）17 个场景，两侧相同：GPT 空闲区、空闲区不够时的在线缩容、在线缩容空间不足时（加密）改为清空数据的离线两阶段、未加密保留数据的离线缩容、要求清空、2.5 GiB 的取整、重装；已有分区、无 TF 卡、大小为 0 或文字、过大、未知方式、缺少选择、另一槽已暂存卸载、设备未就绪时拒绝。未就绪一项按登记的差异 D22 比较（`differences.json`）。共 46 个场景。
- [x] 假 SSH（`cmd/fakessh`，与假 adb 共用设备目录和轨迹）。设备有 `openwrt` 一节的场景在私有的用户和网络命名空间里运行（`netns.sh`）：`192.168.77.1` 只在其中存在，由假 SSH 监听 22 端口，两种实现都连同一个地址。
- [x] G3b 执行框架（部分）5 个场景，两侧相同：未确认就 `start`、对未确认的计划 `resume`、空闲时 `cancel`；写入已完成、等待 OpenWrt 启动的重装经 `resume` 完成 SSH 校验（同一 CID、根分区 ext4 容量、系统可用），以及容量少 16 MiB 时以 `capacity_mismatch` 失败。记录的这种中间状态由参考驱动的 `{"harness": "set-record"}` 一步写入，两种实现相同。共 51 个场景。
- [x] G3c 参考一侧：`install-reinstall` 由 Python 从头跑到完成（备份、厂商导入、推送载荷、生成映像、写分区、启动链同步、刷写 boot 与 misc、安装切换命令、SSH 校验），617 条观察结果，从全新组包重跑完全相同。场景可以写 `expect_final`，参考运行没有到达这个状态就不记录基线。
- [x] G3c Go 一侧（重装）：`internal/mu300`（G6c-2 起并入 `internal/service` 的 `device_*.go`）移植了 `desktop/installer.py` 的重装路径，依次是：选择设备并验证 su、存储清单、设备载荷与厂商文件导入、推送、`run.sh`、热点与设置、在设备上生成并写入映像、刷写 boot 与 misc、安装切换命令。`internal/boot` 加上了构建器的 CPIO、A/B 控制记录、桌面段和引擎自己的 LZ4 压缩器。`install-reinstall` 两侧的 618 条观察结果相同，只差两处登记的差异：D23（启动镜像的压缩字节和以它命名的效果，改由解开后的 boot 内容比较）和 D6（完成后的 `list` 不再带生成的热点密码）。共 52 个场景。
- [x] G3c GPT 空闲区安装：`install-gap` 把 4 GiB 装进 userdata 后面的 4 GiB 未分配空间，Android 不动，然后经 SSH 校验。两侧的 715 条观察结果相同，同样只差 D23 和 D6。这一步包括：
  - 安装器自己读两份 GPT，并检查空闲区起点和早期 MU300 原始偏移处有没有旧文件系统；
  - 把已校验的电脑备份按安装器的文件名复制到 `legacy-backups/<时间>-<CID 末 8 位>`；
  - 往两份 GPT 加入根分区（`gpt.AddRoot`），由 `android-write-free.sh` 写入并提交；
  - 写入后独立回读分区表，然后才刷写 boot 和 misc。
  
  假设备用 `android-write-free.sh` 的替身：输入检查和分区表前后核对与原脚本相同，新表写进整盘映像；映像本身只落成它留下的 ext4 超级块，新分区像重启后内核看到的那样出现（节点、sysfs、by-name），供 SSH 校验读取。共 53 个场景。
- [x] G3d TF 卡：`install-tf` 把 OpenWrt 装到 8 GiB TF 卡的第一个分区，从 Linux 槽启动，然后经 SSH 校验。两侧的 504 条观察结果相同，只差 D23 和 D6。安装器上传的是私有副本：
  - 挂上桌面设置的 `android-install.sh`；
  - 卡用的桌面 boot（`sd` 模式）及其 `boot-linux.sha256`；
  - 按这些副本改写的 `payload.sha256`。

  TF 工作脚本校验这些上传后，格式化卡、写入并回读 boot。假设备有了 TF 卡（第二个 mmc 插槽、一个 MBR 分区、`SD` 类型和 CID），还有 `tf-install-worker.sh` 的替身：上传的校验与原脚本相同，卡上留下 mke2fs 写满整个分区的 ext4 超级块，boot 写入后回读；替身不运行切换槽位的 `switch.sh`。卡的节点在这里是普通文件，所以扫卡和找卡命令里的 `-b` 由规则改成 `-e`（轨迹保留原命令，标为 `tf-scan`、`tf-detect`）。共 54 个场景。
- [x] G3e 离线缩容（保留数据）：`install-offline-keep` 针对未加密 userdata：
  - 映像先暂存在 Android 数据里，安装器写好 `part-install.conf`，刷入 `install-part` 模式的桌面 boot 后重启；
  - 设备离线缩小 userdata 并装好根分区，然后经 SSH 校验；
  - 两侧 610 条观察结果相同，只差 D23 和 D6。
- [x] G3e 清空数据的两阶段：`install-wipe` 针对加密 userdata：
  - 第一阶段把带随机令牌的准备请求放进 `prepare` 模式的桌面 boot，续装记录（legacy `transaction.json`）存在复制的备份旁边，然后重启；
  - 设备离线缩小并重置 userdata，准备好带令牌标记的根分区；
  - 同一个操作等 Android 以新的启动 ID 回来后，从续装记录继续：核对设备、槽位、分区几何和令牌，重新绑定通用 boot，写入根分区并选中 OpenWrt；
  - 两侧 989 条观察结果相同，只差 D6。
  
  假设备有了重启钩子（`on_reboot`），重启时模拟离线阶段的结果：
  - `install-part`：userdata 变小，根分区及其 ext4 出现；
  - `prepare`：用参考编解码器从 Linux 槽的 boot 里读出请求，缩小并重置 userdata，在根分区写入令牌标记，misc 重新选中 Android，并换新的启动 ID。
  
  写分区替身也补上了映像留下的 ext4 超级块。场景写 `"random_token": true` 时：
  - 令牌从续装记录里取出，在文字、64 KiB 以内的推送和读取、解开的 boot 里都换成 `<TOKEN>`；
  - 设备上暂存的各个 boot 镜像解开后逐一比较；
  - 它们的压缩块哈希和以镜像命名的效果在两侧都被屏蔽。
  
  共 56 个场景。
- [x] G3e 在线 F2FS 缩容：`install-online` 针对加密（FBE）userdata，没有空闲区：
  - 准备：重新探测并核对计划，绑定通用 boot，做电脑备份；缩容前后的两份 GPT 和 metadata 分区存为恢复文件并登记哈希；
  - 把 `f2fs-online` 和 GPT 文件上传到设备上的私有目录，经内核检查（`probe`）后让它脱离会话运行（`start`），跟随它的状态文件；
  - 文件系统和 GPT 都变成目标值后记录为已提交，重启让内核采用较小的 userdata；
  - 回来后核对映射容量和回收出的空闲区，计划改为 GPT 空闲区安装，接着照常安装并经 SSH 校验；
  - 两侧 1081 条观察结果相同，只差 D23 和 D6。

  `install-online-refused`：内核检查失败时，先证明磁盘没有改变，再停在 `online_fallback`，等用户选择是否改用清空数据的方案（选择本身属于 G3g）。两侧 420 条相同。共 58 个场景。

  假设备的 `"online": true` 包括：
  - `f2fs-online` 的替身：`probe` 检查参数，`start` 立即完成工作，即改写映射卷两份超级块的块数、把暂存的新 GPT 写到整盘、留下 userdata 的新大小；
  - 设备上的 `/dev/openwrt-online-<id>` 由规则改到持久的 `/devstate/`（轨迹保留原命令，标为 `online-dev`）；
  - 重启钩子在下次启动时让内核采用新的 userdata 大小并换新的启动 ID。

  `"online": "probe-refused"` 让替身的 `probe` 以“不支持”失败。

  请求可以写 `"until": [阶段, 状态]`，到达这个阶段和状态也结束等待：`waiting_user` 不算终态，别的运行会经过它再继续。决定的随机确认码（`nonce`）规范化为 `<NONCE>`。
- [x] G3f 临时启动：`install-boot` 针对已装好内置分区的 U30 Air：
  - 规划时检查另一槽的 Linux 启动镜像：boot v4 头、命令行、AVB 尾部，以及 ramdisk 里的桌面 init 和根模式是否与现在的系统盘相符；记下它的 SHA-256；
  - 执行时重新探测，确认启动镜像自规划后没有变化，检查引导链（`android-bootchain.sh check`，不写入）；
  - 只改写 misc 的 A/B 记录（先备份，写后回读，不符就恢复），让下次启动试一次 Linux 槽，然后重启，经 SSH 校验；
  - 两侧 186 条观察结果相同；misc 和两个 boot 分区的最终内容也相同。

  通用（融合版）安装包只能经重装按本机原厂文件重建启动镜像，所以需要修复时，规划直接拒绝并提示改用重装，与 Python 相同。以下 4 种规划两侧相同：
  - `plan-boot-no-linux`：另一槽是原厂 Android 启动镜像，拒绝；
  - `plan-boot-repair`：要求修复（`repair_boot`），拒绝；
  - `plan-boot-root-gone`：启动镜像要求的内置分区已不存在，拒绝；
  - `plan-boot-tf`：TF 安装的启动镜像（根模式 `sd`）且 TF 卡在，通过。

  启动镜像识别、misc 的临时切换记录和 ramdisk 的文件提取另有 Python 生成的对照向量（`internal/boot/testdata/desktop.json`），共 66 组，包括读取的命令。共 63 个场景。

  假设备的 `"linux_boot": "part"`（或其他根模式）在 Android 未运行的那一槽放一个已安装的 Linux 启动镜像。场景的 `"partition_hash": ["misc"]` 在运行结束后比较这些分区的完整内容。
- [x] G3g-1 图形界面的记录命令和在线缩容的后备方案，4 个场景两侧相同：
  - `record-diagnostics-delete`：`records`（大小和文件数）、`diagnostics`（脱敏的记录摘要，还没有调试日志）、未确认时拒绝删除、确认后删除，以及删除后的列表和找不到记录的报错；
  - `record-export-import`：导出到记录之外的 ZIP（同一路径第二次导出被拒绝），比较 ZIP 的成员并解开；记录还在时导入被拒绝，删除后再导入，路径改为本机的；
  - `online-fallback`：内核拒绝在线缩容后（同 `install-online-refused`），确认码不对被拒绝；确认后重新探测，证明磁盘没变，计划换成清空数据的两阶段计划；
  - `adb-wireless`：无效地址、连不上的地址被拒绝，可达的地址连上并出现在设备列表里，断开，再次断开被拒绝。

  按契约 D24，记录 JSON 的键序和数字写法不同。因此：
  - `records` 的字节数不比较（它还随本次运行目录的长度变），只比较文件数；
  - 导出 ZIP 比较成员名和解析后的内容；
  - 诊断文本比较解析后的记录摘要，以及后面跟着哪些调试日志。

  Go 的 `online-fallback` 与 Python 一样：上一次运行的上下文还在时，重新探测会再要求一次型号批准，并准备 USB 连接。设备锁改放在记录目录的 `locks/` 下（与 Python 的 `DeviceLock(store.base)` 相同）。读取不存在的记录时报 `FileNotFoundError`，文字与 Python 相同。共 67 个场景。

  请求的参数里可以写 `<WORK>`（本次运行的目录）和 `<NONCE>`（记录里待确认决定的随机确认码，前端从记录读取）。另有两个测试步骤：
  - `{"harness": "idle"}`：等工作线程结束，不记观察结果，避免下一个请求与它最后的动作竞争；
  - `{"harness": "archive", "path": ..., "into": ...}`：把 ZIP 的成员记成一条观察并解开。
  被删除记录的 ID 取自 `plan` 的回答，同样规范化为 `<TXN1>`。
- [x] G3g-2 卸载规划，6 个场景两侧相同。规划只读，按磁盘现状计算，不依据安装历史：
  - 证明安装：GPT、空闲的根分区里 ext4 的系统标记、另一槽里已完成内置安装的 Linux 启动镜像；
  - 用本机原厂 boot 构建一次维护启动镜像，证明安装包支持离线卸载；
  - 再判断 Android 数据能否保留。

  各场景：
  - `plan-uninstall-android`：加密（FBE）userdata 后紧接系统分区，由原厂 Android 在挂载前扩容 F2FS（需要 Magisk 的启动工具、原厂 `resize.f2fs` 和调用它的文件系统管理程序）：`grow-android-f2fs`；
  - `plan-uninstall-reset`：缺少 Magisk 启动工具时无法保留数据，计划改为请求明确确认清空，确认码绑定这次的证据；确认码不对时再次提示，带上确认码的同一请求得到清空计划；
  - `plan-uninstall-unencrypted`：未加密 userdata 符合维护启动镜像自行扩容的条件，但包里的 F2FS 扩容工具没有 1.16 以上的版本号，所以请求确认清空；
  - `plan-uninstall-gap`：系统分区前有 1 GiB 未分配空间，只删除它的分区项，userdata 和 Android 数据不动，报告释放的空间（`gap`）；
  - `plan-uninstall-not-installed`：没有内置分区，拒绝；
  - `plan-uninstall-no-markers`：系统分区里只有一个没有身份的 ext4 超级块，无法证明安装，拒绝。

  基础组件另有 Python 生成的对照向量（G3g-2a）：
  - ext4 证据读取器：5 个 `mke2fs` 生成的镜像加改坏的超级块，共 14 组；
  - 维护启动镜像：9 组，比较解开后的内容（D23）；
  - GPT 新布局 6 组，保数据判断 22 组。
  维护启动镜像里的设备端工作程序是 Python `WORKER` 的副本，`generate.py --check` 核对两者逐字节相同。

  测试包启动组件的 init 加上了 `boot/init` 里维护启动镜像挂钩的两处：`persist()` 和 `ROOT_OFFSET=`。全部基线因此按新包重录。确认码 `reset_token` 规范化为 `<NONCE>`，下一个请求可以用 `<RESET_TOKEN>` 代入它。共 73 个场景。

  假设备新增以下选项：
  - `"root_fs": true`：系统分区是真实的 ext4，由 `mke2fs -d` 写入系统标记文件。`debugfs` 再把每个 inode 的时间改成固定值，因为 `mke2fs` 从源文件取 ctime，而 ctime 无法设定；这样每次构建都相同。
  - `"android_growth": true`：放入 `magiskboot`、`/system/bin/resize.f2fs` 和 `/system/lib64/libfs_mgr.so` 的替身。
  - 布局 `installed-gap`：系统分区前有 1 GiB 未分配空间。
  - 只要有系统分区，就提供它的 `holders`、`dev` 和 `/proc/self/mountinfo`，以便空闲检查。
- [x] G3g-3 卸载执行（`gap` 与清空数据），2 个场景两侧相同：
  - `run-uninstall-gap`：空闲区里的安装。按顺序做：
    - 电脑备份；
    - 用备份的 Android boot 构建维护启动镜像，连同这次的请求一起上传；
    - 在一个经回读校验的设备脚本里写入 Linux 槽的 boot，最后写 misc；
    - 重启，由维护启动镜像里的工作程序删除系统分区项并回到 Android；
    - 核对 Android：userdata 不变，两个槽都是 Android 的 boot，misc 选择 Android。
    两侧 673 条相同。
  - `run-uninstall-reset`：确认清空后，工作程序布置 recovery 清空数据，恢复的分区表让 userdata 覆盖原系统分区；recovery 按新大小格式化，Android 以恢复后的容量通过核对。两侧 837 条相同。

  维护启动镜像（`uninstall/boot-uninstall.img`）按契约 D23 解开后比较。场景的 `"image_hash"` 让它自身的 SHA-256 在两侧都换成 `<IMAGE-SHA256>`，因为上传、脚本和记录都以它命名；分块上传的哈希按 D23 屏蔽。Go 还移植了：
  - 中断后的复核（`recover_arm`）；
  - 暂停后换用另一个连接（`rebind_maintenance`）；
  - 规划时发现同一设备未完成的卸载并从它的记录继续（`pending_removal`）。
  卸载时保留 Android 数据的几种方式属于 G3g-4，目前 Go 明确拒绝。共 75 个场景。

  假设备的 `"uninstall": true` 在重启时运行卸载工作程序的替身（`files/uninstall-stand-in.py`）：
  - 用参考编解码器从 Linux 槽的维护启动镜像读出请求、GPT 快照和启动控制记录，按 `SHA256SUMS` 核对；
  - 照工作程序的做法写盘；
  - 下次开机时让内核按新分区表映射 userdata、去掉系统分区，清空时模拟 recovery 格式化并清除启动消息。
  这类设备 misc 的启动消息区是空的，与没有待办启动操作的真机相同。
- [x] G3g-4 卸载时保留 Android 数据，3 个场景两侧相同：
  - `run-uninstall-android`：加密（FBE）userdata 后紧接系统分区（`grow-android-f2fs`）。
    - 工作程序恢复分区表，userdata 扩到原系统分区的位置；
    - 回到 Android 后，用 Magisk 的启动工具在 Android 自己 boot 的副本里加入一次性的 overlay.d 挂钩，写入 Android 自己的槽；
    - 那次开机时，原厂在挂载前对 F2FS 的检查被挂钩接管，解密映射在挂载前扩容，随后换回原来的 boot；
    - 核对 Android：数据填满 userdata。
    两侧 868 条相同。
  - `run-uninstall-android-retry`：同上，但第一次扩容失败。原来的 boot 已换回，卸载带着扩容日志失败，不格式化。明确重试后，为当前文件系统重新生成挂钩，第二次扩容完成。两侧 1115 条相同。
  - `run-uninstall-ext4`：未加密的 ext4 userdata（`grow-ext4`）。维护启动镜像带上包里的 `e2fsck`/`resize2fs`，离线把 Android 文件系统扩到恢复后的范围。两侧 650 条相同。

  保留数据用的三份设备脚本（挂钩、准备、收尾）是 Python 模板的副本，`generate.py --check` 核对两者逐字节相同。共 78 个场景。

  假设备新增以下行为：
  - `"android_growth": true` 的 `magiskboot` 是一个 Python 替身：解包 boot v4，报告 ramdisk 已被 Magisk 修补，加入目录和文件，只换 ramdisk 重新打包。还放入原厂 `fsck.f2fs` 的替身。
  - 重启钩子发现 Android 槽里是带挂钩的维护镜像时：从挂钩脚本读出目标大小和文件系统身份，把解密映射上的 F2FS 扩到目标，写下结果和日志，换回暂存的原 boot。`"growth_failures": N` 让前 N 次以 `stock-resize-1` 失败。
  - 卸载工作程序的替身也会执行 `grow-ext4` / `grow-f2fs` 的离线扩容。
  - `"data_fs": "ext4"` 让未加密的 userdata 是 ext4。
  - 沙箱里没有 Android 的 shell 用户（uid 2000），开启 `android_growth` 的设备上，`chown 2000:2000` 由规则 `staging-owner` 当作成功处理。

  对照工具还会把推送或拉取的二进制内容、状态目录里的文件中出现的事务 ID 换成 `<TXN…>` 再算哈希（`txn:`），因为挂钩脚本里含有事务 ID。
- [x] G3g-5 扩容（把紧接 userdata 的未分配空间并入 userdata，不移动、不删除别的分区），6 个场景两侧相同：
  - `plan-expand-android`：加密（FBE）数据。核对：
    - 描述空闲空间；
    - 检查启动消息和槽位控制；
    - 证明 /data 是正好覆盖 userdata 的解密映射；
    - 证明原厂挂载前 F2FS 扩容可用。
    方式为 `grow-android-f2fs`。
  - `plan-expand-ext4`：未加密 ext4，Android 用更大的映射重启后，由包里的 `resize2fs` 在线扩容（`grow-online-ext4`）。
  - `plan-expand-no-space`：userdata 后面没有空间，拒绝。
  - `run-expand-android`：备份；由只接受两份确切副本的设备脚本写入扩大后的 GPT；重启进入新分区表；原厂挂载前挂钩扩大解密 F2FS，换回原 boot；按新大小核对 Android。两侧 495 条相同。
  - `run-expand-reset`：确认清空（没有 Magisk 启动工具）。扩大 GPT，在 misc 里布置 recovery 清空，重启；recovery 按新大小格式化，核对 Android。两侧 431 条相同。
  - `run-expand-android-fallback`：原厂扩容失败。原 boot 已换回，扩容停下来等待确认（`expand_format`）；确认码不对被拒绝，确认后的 `expand_reset` 把计划改为清空，随后经 recovery 清空完成。两侧 614 条相同。

  扩容备份里的 `identity.json` 按 Python 写记录设备信息的键序写出，计划时的 GPT 摘要和空闲空间描述也按各自的字段顺序；`checksums.json` 带着它的哈希，所以这一点要逐字节一致。共 84 个场景。

  `grow-online-ext4` 只比较规划：Python 收尾时 `rmdir` 的目录顺序取自一个集合，等长的目录在每次运行里顺序不同，命令文字不稳定。Go 按长度、再按名字排序。

  假设备的 `"expand": true` 使用同一个重启钩子，并有空的启动消息区。没有布置卸载时，钩子按一般的下次开机处理：内核按磁盘上的 GPT 映射 userdata；misc 有 recovery 清空请求时，按新大小格式化数据并清除请求。`<NONCE>` 也会取扩容待确认决定的确认码。
- [x] G3h 经 SSH 升级、回退（`fusion-install --update`、`--rollback`），10 个命令行场景两侧相同。参考一侧是包里的 `Fusion-Install.py` 所做的事：`fusion_remote.update`、`rollback` 经 paramiko 连假 SSH，逐个回答口令和确认。比较设备轨迹和输出的每一行：
  - `update-ssh`：第一次口令错误后重问；上传核对过的更新程序（九个文件，`sha256sum` 逐个比对）、本机型 ZIP 和一个扩展包；后台启动 `fusion-update`，跟随状态，忽略更早一次运行的状态，同一行只说一次；设备重启后核对新版本，删除上传目录。两侧 48 条相同；
  - `update-wrong-password`（三次都错）、`update-no-space`、`update-not-newer`、`update-declined`（退出码 130，D1）、`update-unsigned`（登录前拒绝）；
  - `update-device-failed`：设备报告失败，显示日志末尾，不等重启；
  - `update-fell-back`：重启后仍是旧版本，报告可能已回退；
  - `rollback-ssh`、`rollback-nothing-kept`。

  场景的 `openwrt.fusion` 一节描述已装的 Fusion（`device.py` 的 `fusion_rules`）：重启前后的 `release.json`、剩余空间、设备时钟、`status.json` 的一串回答（读到最后一个时设备“重启”，`restart: false` 不重启）、日志末尾、回退所需的上一版本。上传目录、校验和与删除在沙箱里对 `root/mnt` 真实执行；`fusion-update` 本身不运行。假 SSH 为此有两种规则：`outs`（按调用次序回答）和 `reboot`（回答后启动次数加一）。上传的内容像假 adb 的推送一样留存；上传的 ZIP 只比较成员名和各成员的 SHA-256（D26）。

  这些场景用 `"bundle": {"signature": "conformance"}`：包由对照工具自己的测试密钥签名（固定种子派生，签名确定），参考实现经包里加了一行的 `fusion-signers` 信任它；Go 版只在 `-tags conformance` 构建里经 `FUSION_CONFORMANCE_SIGNERS` 信任它，运行器为此用这个标签构建 `fusion-install`。Go 版上传前按签名目录的 `updater` 表核对更新程序（D25），所以 `tools/fusion-bundle.py` 从本步起写入这张表，测试包也带着它。

  命令行场景写 `"compare": ["adb", "text"]` 时比较输出的每一行；`"stdin"` 是依次输入的答案（交互模式，来自管道，Go 版在提示后补一个换行）。`"extension_files"` 生成场景给的扩展包（`<EXTENSIONS>/名字`）。参考一侧的 `expect_text` 防止基线记下一个意外的失败：参考实现没有说出这段文字就不记录。共 94 个场景。
- [x] G3j-1 U30 Pro / F50 Pro 原生启动容器的安装，4 个场景两侧相同（只有离线验证）：
  - `install-gap-u30pro`：装进 GPT 空闲区。安装前的预检把两槽的 boot、vendor_boot、init_boot、dtbo 备份到操作目录，记下 `native-before.json`；写入时由 Android 槽的容器构建 Linux 槽的 boot、vendor_boot、init_boot，dtbo 照抄，上传后在设备上逐个写入、回读，最后提交 misc。Android 槽的四个分区不变（逐字节比较）；
  - `install-reinstall-f50pro`：重装，vendor_boot 的命令行带上 F50 Pro 的四个参数；
  - `install-tf-f50pro`：TF 工作程序跳过 boot（`MU300_TF_DEFER_BOOT=1`），之后电脑写原生容器；
  - `install-online-u30pro`：在线缩容开始前（`check_generic_storage`）已做原生预检，之后的空闲区安装复用这些备份。

  厂商导入走 U30 Pro 分支（上传 `u30pro-map.tsv`、`MU300_PLATFORM=u30pro`、核对三个调制解调器 XML、不打 tar 包），所以假设备的导入替身也按 `MU300_PLATFORM` 分两支；TF 工作程序的替身照真脚本遵守 `MU300_TF_DEFER_BOOT`。U30 Pro、F50 Pro 假设备两槽的 vendor_boot、init_boot、dtbo 放的是 v4 容器，与编解码器向量同一套构建函数；`check-u30pro`、`check-f50pro` 的基线不变。

  `boot_content` 遇到 `VNDRBOOT` 时按 vendor_boot v4 解开：去掉 ramdisk 长度的头、ramdisk 各段的文件、DTB、去掉长度的片段表、bootconfig、AVB 与尾部，以及空隙是否全零。`native-before.json` 比较时把规范 boot 和三个构建出的容器的 SHA-256 换成 `<D23>`，其余字段原样比较；`checksums.json` 里它自己的那一项同样屏蔽。场景的 `staged_hash` 把留在设备暂存目录的镜像（原生 TF 的 `boot-linux.img`）的 SHA-256 换成 `<BOOT-SHA256>`。四个场景登记的差异只有 D23（原生容器、`native-SHA256SUMS` 的上传字节与效果名）和 D6。

  `run-uninstall-*` 五个场景的 D23 条目，替换文字原来被写成了控制字符，屏蔽时连远端路径一起抹掉；本步改正为只屏蔽哈希。共 98 个场景。
- [x] G3j-2 原生机型的临时启动，2 个场景两侧相同（只有离线验证）：
  - `install-boot-u30pro`：规划时检查 Linux 槽的 boot，记下 vendor_boot、init_boot、dtbo 的哈希，并在设备上检查原生路线（容器头、AVB 尾部、两份 ramdisk 的设备端哈希、片段表、空的 init_boot）；开始时再检查一次，只改 misc 的 A/B 记录，重启后经 SSH 校验。两槽的八个容器和 misc 逐字节比较；
  - `plan-boot-native-route`：F50 Pro 的 Linux 槽只换了 boot，vendor_boot 和 init_boot 还是 Android 的，路线检查发现两份 ramdisk 不同；通用包不修复，提示用重装重建。

  原生机型的假设备写 `linux_boot` 时，Linux 槽放的是安装器会写出的整条原生路线：用参考编解码器从该 Linux 启动镜像和 Android 的容器构建 boot、vendor_boot、init_boot，dtbo 照抄 Android 槽的；`native_route: "boot-only"` 只换 boot。共 100 个场景。
- [x] G3j-3 原生机型的卸载，2 个场景两侧相同（只有离线验证）：
  - `run-uninstall-gap-u30pro`：维护 boot 由原生写入器写成 Linux 槽的 boot、vendor_boot、init_boot（dtbo 照抄），写前守卫分区表、BCB 和 Android boot，提交 misc 前交接 BCB。工作程序（替身）删掉根分区的表项、把 Android 的 boot 复制到 Linux 槽后回到 Android；之后两侧先备份，再由一个设备脚本把 Android 槽的 vendor_boot、init_boot、dtbo 复制到 Linux 槽。八个容器和 misc 逐字节比较；
  - `run-uninstall-android-f50pro`：保留加密的 Android 数据。回到 Android 后，挂载前扩容的一次性挂钩加在 Android 自己 init_boot 的副本里（它的 boot 只有内核），扩容完成后恢复原来的 init_boot，再恢复配套容器。

  Python 参考在这里有一处缺陷：卸载写原生维护容器（`write_android`）和收尾恢复配套容器时，旧版 `Android.run` 的设备输出打印到了协议的标准输出（只有检查和备份包在 `debug_output` 里），图形界面卸载 U30 Pro / F50 Pro 时会混进协议数据。本步把这两处也收进调试日志；Go 版本来就写日志。

  假设备随之更贴近实机：原生机型 Android 的 boot 只有内核，通用 ramdisk 在 init_boot；扩容替身在 boot 和 init_boot 里都找挂钩，恢复对应的那一个。原生场景的基线因此重录，两侧仍相同。`files` 里，`native-final` 中的启动镜像按解开后的内容比较，`restore.json` 按规范化的 JSON 比较；场景的 `image_hash` 加上恢复时备份的维护 vendor_boot（它的 ramdisk 含引擎压缩的覆盖层，D23），上传它的分块登记为 D23。共 102 个场景。
- [x] G3i-1 主菜单和保留数据的两条主路径（`fusion-install --install`、`--uninstall`），4 个命令行场景两侧相同。命令行在本进程里像 `fusion_driver` 那样向引擎发请求：查未完成记录、列设备、验包、探测、规划、确认、`start`，再跟随事务到结束；参考一侧是同一串协议请求（`hello`、`devices`、`package`、`probe`、`plan`、`start`），比较设备轨迹和文件：
  - `cli-install-gap`：答案模式（`--json`，`FUSION_ANS_CONFIRM=yes`、`FUSION_ANS_REBOOT=no`），4 GiB 装进空闲区并经 SSH 校验；
  - `cli-uninstall-gap`：从标准输入回答 `yes`，删除空闲区里的安装，回到 Android 后核对；
  - `cli-install-declined`：回答 `no`，什么都不写，退出码 130；
  - `cli-uninstall-reset-refused`：保留不了 Android 数据（没有 Magisk 启动工具），计划要求清空，本入口拒绝，退出码 1，不问确认。

  命令行场景可以写 `"env"`：给 `fusion-install` 的环境变量（答案模式的 `FUSION_ANS_*`）。菜单、答案映射、`--json` 时用法错误也以 `hello` 开头、`done` 结尾，由 `cmd/fusion-install` 的单元测试覆盖。共 106 个场景。
- [x] G3i-2a 续装和“其他”菜单的四个模式（D14：都经事务引擎），6 个命令行场景两侧相同：
  - `cli-tf`：答案模式，清空 TF 卡的计划以 `ERASE` 确认（D3）；
  - `cli-part-gap`：`--part --size 4`，能保留数据时先问是否改为格式化（`no`），再确认和重启提问，都从标准输入回答；
  - `cli-part-erase`：答案模式，问分区大小，格式化问题答 `ERASE`，于是按清空数据重新规划（两阶段），以 `ERASE` 确认；Android 重置、重新设置后完成安装；
  - `cli-reinstall`：重装已有分区，从标准输入回答；
  - `cli-boot`：临时启动已安装的 OpenWrt；
  - `cli-resume`：`--resume` 不带 ID，续上唯一一条未完成的操作（OpenWrt 启动时暂停的重装），按记录里的包继续，经 SSH 校验后完成。

  命令行场景可以写 `"setup"`：运行命令行之前，先把这些协议请求发给 Go 的协议服务，留下命令行要处理的记录（例如一条暂停的操作）；参考一侧的请求以同样几步开头。参考驱动在等待终态时如果请求被拒绝，就不再等待（被拒绝的请求不会开始任何操作）；运行器给参考和 Go 的每次运行一个独立的进程组，超时时整组结束，不留下占住管道的子进程。共 112 个场景。
- [x] G3i-2b-1 “其他”菜单的安装类流程问热点名称、密码和 APN（D28：Python 后端忽略这些选项，参考一侧发同样的请求）。`cli-tf`、`cli-part-gap`、`cli-part-erase`、`cli-reinstall` 以默认答案回答新问题；新增 2 个场景，两侧相同：
  - `cli-tf-hotspot`：答案模式给热点名称、密码和 APN；Go 不再查询 Android 热点和 wlan0 MAC；
  - `cli-reinstall-apn`：从标准输入只给 APN，热点照旧决定。

  命令行场景可以写 `"settings"`：Go 推送的每份 `desktop-settings.env` 里，这些变量必须是给定的值（两侧比较时设置文件的上传被 D28 屏蔽）；`"secrets"`：这些文字不得出现在 Go 的输出和运行后状态目录的任何文件里。事务按创建时间编号（`<TXN1>` 是最先建立的记录），不再按随机 ID 排序：规划两次的场景（`cli-part-erase`）原来的编号取决于两个随机 ID 的大小。一个场景超时（`bounded()` 结束它的进程组）只记这个场景失败，其余场景照常运行；原来超时会中止整次运行。共 114 个场景。
- [x] G3i-2b-2 扩展包随装（D29：Python 后端忽略计划的 `extensions`，参考一侧发同样的请求）。新增 3 个场景，两侧相同：
  - `cli-part-gap-extension`：三个未签名的包（两个同属一个互斥组），从标准输入选两个，上传后由 `android-image.sh` 放进镜像；
  - `cli-tf-extension`：答案模式选一个，由 TF 的 `configure.sh` 放进卡上的镜像；
  - `cli-install-extension-unsigned`：未签名的包且没有 `--allow-unsigned-extension`，探测之后、规划之前拒绝，退出码 1。

  场景可以写 `"extension_packages"`：运行器按 id（以及可选的 group、version、platforms）生成字节固定的未签名扩展包，放在 `<EXTENSIONS>/<id>.fusion-ext.zip`。命令行场景的 `"image_extensions"`：设备脚本放进镜像待装目录的必须恰好是这些包、内容不变（假设备上 `android-image.sh` 和 TF 工作程序的替身照真实脚本核对并复制，结果留在 `/data/local/tmp/conformance-image/`）。差异规则 `extra` 去掉 Go 多出的观察，`preceding` 另去掉紧挨在前、文字里不带文件名的那一行（上传前建上级目录的 `mkdir`）。测试包的 OpenWrt 载荷加了 `etc/apk/arch`（扩展包要与它相符），所以全部基线随之重录，只有载荷和由它算出的哈希变了。扩展包的读取与校验另有逐项对照的向量（`internal/extension/testdata/vectors.json`，141 个）。共 117 个场景。
- [x] G3i-3a 锁、中断与跨实现续装。新增 12 个场景，两侧相同：
  - 写入台账每个节点的中断（`crash-*`，10 个）：安装进空闲区的根写入（`root-free-write`）在开始前、标为开始之后、写完未记完成、记完成之后中断，启动镜像和 misc 的写入（`boot-and-misc-…`）在写完未记完成、记完成之后中断，TF 的根写入、卸载的 `uninstall-arm`、临时启动的 `misc-trial` 记完成之后中断，卸载的 `uninstall-arm` 标为开始之后中断。实现进程被结束后重新启动，`hello` 列出记录、重新选包、`resume`。结果与 R2 相同：开始前中断的继续完成；写入标为开始而没有记完成的拒绝续装（RecoveryRequired，要先读回复核），只有卸载由它自己的恢复读回后继续；记完成之后中断的跳过已完成的写入继续。根写入记完成之后续装（`crash-gap-write-done`）：R2 重新计算计划时发现刚写的分区，以“已存在内置分区，请选择更新或重装”失败；Go 引擎（D53）核对读回的分区表正是备份的分区表加上计划的根分区，再设置启动、等 OpenWrt 并完成，留下的 boot_b 与不中断的安装相同。根写入或启动写入标为开始而没有记完成的（`crash-gap-write-end`、`crash-gap-boot-end`），Go 引擎不再重新计算计划，按写入台账拒绝续装（recovery_required）。这类“Go 引擎接着做、参照停在中途”的场景，差异表用 `continues` 登记：参照的设备观察必须是 Go 运行最前面的那些、逐条相同，后面多出的设备观察交给第二层；规则里写明替换的结论和分区摘要，其余照常逐条比较。卸载和临时启动在发出重启之前中断（`crash-uninstall-arm-done`、`crash-boot-trial-done`）：R2 续装后等用户手动重启，Go 引擎（D55）发现设备还在记录的那次启动里，就自己发出重启；这两个场景给 Go 引擎的请求里因此没有夹具的手动重启（场景的 `go.requests`）。临时启动等待 OpenWrt 时也接受 `reboot_device`。差异表的 `extra_run` 登记 Go 引擎在重启前多做的那段只读探测（只去掉紧挨着重启的那一段）。
  - 迁移的识别（G9b-1，D58）：假设备的 `linux_boot` 可以是 `upstream`（上游的 Linux 启动：init 有 `is_mu300root()`、`find_root_offset()`，有 `etc/misc-bc-slot-a.bin`、`-b.bin`，没有根模式）或 `part+upstream-init`（本项目的桌面启动，init 里留着上游的两个函数，并有这两份启动控制记录，与实机相同）；`root_files`、`root_links` 往已安装的 ext4 里加文件和符号链接（例如另一个系统的 `os-release`）。`plan-uninstall-upstream` 两侧都证明为上游安装，读的块相同。只有 Go 才有的行为（参照实现没有对应的做法）写成 Go 专有场景：`"go_only": {"contract": "D58", "reason": …}`，参照一侧跳过（`skipped`），没有 Python 基线，只比较第二层；`plan-uninstall-part-upstream-init`（参照按上游证明、去找上游裸区域，Go 按 ramdisk 文件认作本项目的安装、读桌面模式标记）、`plan-uninstall-ubuntu`（启动 Ubuntu 的上游安装：先问 `erase_systems`，错的令牌再问一次，用它自己的令牌才保存计划）、`cli-uninstall-ubuntu`（命令行列出 OpenWrt 和 Ubuntu、问 `FUSION_ANS_ERASE_SYSTEMS`，然后整次卸载跑完，运行前的复核带着系统删除的授权）。请求参数里的 `<SYSTEMS_TOKEN>` 换成上一次回答里的 `systems_token`。共 132 个场景（128 个两侧比较，4 个 Go 专有）。
  - 第三方安装（G9b-2，D59）：假设备的 `linux_boot` 可以是 `third-party:标签`（第三方移植自己的 init，按标签找根，如 OpenF50 的 `is_openf50root()`）；`region`（`start`、`sectors`、`label`）把根 ext4 写进整盘映像的裸区域，盘的 holders 目录为空；布局 `third-party-part` 在 userdata 之后放一个名为 `linux` 的 GPT 条目，`root_partition` 指出根分区的名字（Linux 文件系统类型），`root_label` 是它的 ext4 标签，`root_defaults: false` 时根里只有场景给的文件（没有本项目的标记）。7 个 Go 专有场景：裸区域、GPT 条目各一个计划（`migrate_third_party`，错的令牌再问一次），MIGRATE 之后再问系统的 ERASE，两次完整的命令行卸载（`FUSION_ANS_MIGRATE`），以及三种拒绝：标签只是以 `mu300root` 开头、启动镜像没有引用容器标签、两个候选。请求参数里的 `<MIGRATE_TOKEN>` 换成 `migrate_token`。共 139 个场景（128 个两侧比较，11 个 Go 专有）。
  - 说不清的情况与安装前保护（G9b-3，D60）：假设备的 `bootchain_synced` 让 Linux 槽的 uboot、sml、teecfg、trustos、vbmeta 与 Android 槽相同（安装器同步过的样子），上游和第三方的卸载场景都用它。`plan-uninstall-upstream` 多出的 `sha256sum`、`plan-uninstall-not-installed` 多出的读命令行各登记一条 `extra`。3 个 Go 专有场景：`plan-uninstall-upstream-bootchain`（两槽启动链不同，拒绝）、`plan-uninstall-linux-only`（没有容器、另一槽是 Linux 启动）、`install-gap-foreign-boot`（安装备份之后发现另一槽是别的 Linux 启动，写入之前停下）。共 142 个场景（128 个两侧比较，14 个 Go 专有）。
  - 上游复查后的两种情况（G9b-4，D62）：假设备的 `gap_filesystem` 可以带 `label`（例如旧固定偏移处残留的 `mu300root`），`region_prepared`（`start`、`token`）在区域开头写上游的 `MU300-PREPARED-V1` 标记。新增两侧比较的 `plan-uninstall-upstream-region`（上游裸区域，多一条 D60 的 `sha256sum`），Go 专有的 `plan-uninstall-upstream-region-leftover`、`plan-uninstall-upstream-prepared`。共 145 个场景（129 个两侧比较，16 个 Go 专有）。
  - Android 侧残留（G9c-1，D63）：假设备的 `android_files` 放旧安装器留下的文件，`magisk_modules` 放 Magisk 模块；场景的 `device_paths` 在运行后记录这些设备路径还在不在（观察类型 `device-path`）。每次卸载计划多一条只读检测命令，17 个两侧比较的场景各登记一条 `extra`。Go 专有场景 `cli-uninstall-leftovers`：上游开关模块建 `remove` 标记、配置和口令文件删除，另一个模块、启动链备份和 `/sdcard` 里的文件保留。共 146 个场景（129 个两侧比较，17 个 Go 专有）。
  - 安装一侧（G9c-2，D64）：空闲区扫描补读上游自己的区域起点（一条 `od` 文本命令，放在原有读取之后），59 个两侧比较的场景各登记一条 `extra`。Go 专有场景 `install-gap-upstream-prepared`：上游腾空间没做完时，新的内置安装在计划前就拒绝。迁移卸载的命令行场景多一行“接着安装 Fusion”的提示。共 147 个场景（129 个两侧比较，18 个 Go 专有）。
  - TF 卡和 userdata 镜像两条卸载路线（G9c-3，D65）：假设备 `tf` 的 `root` 在卡的第一个分区里放一个安装（标签默认 `mu300sd`，`desktop-mode` 默认 `sd`，`files`、`links`、`label`、`defaults` 同根分区的写法），分区有 `dev`、空的 holders；`image` 在 `/data/mu300linux/openwrt.ext4` 放 userdata 镜像（`bytes`，默认 2 GiB，`desktop-mode` 为 `data-image`），`backup` 再放一个旧副本。场景的 `block_head_hash` 在运行后比较块节点（如 `mmcblk1p1`）前 64 MiB 的 SHA-256（观察类型 `block-head`），用来看卡是原样还是清零。6 个 Go 专有场景：`cli-uninstall-tf`（本项目的 TF 安装，保留卡，旧的 TF 部署模块建 `remove` 标记）、`cli-uninstall-tf-erase`（上游的 SD 安装，清卡并输入 `ERASE`）、`cli-uninstall-tf-third-party`（OpenF50 式的 `openf50sd`，先 `MIGRATE`）、`cli-uninstall-image`（userdata 镜像连同旧副本和空目录删除）、`plan-uninstall-tf-card`（`tf_card` 选择，`erase_card` 为真时卡上的 Ubuntu 要 `ERASE`）、`plan-uninstall-sd-no-card`（本项目的 TF 启动，但没插卡）。共 153 个场景（129 个两侧比较，24 个 Go 专有）。
  - 扩展合集（G8，D66）：场景的 `extension_bundles` 列出要生成的合集（`name` 和 `packages`，每个包的写法同 `extension_packages`），写到 `<EXTENSIONS>/NAME`：包和索引由对照工具的测试密钥签名，索引和合集用 `installer/backend/fusion_extensions.py` 的 `build`、`write_bundle` 写，每次运行逐字节相同；有合集的场景给 Go 的对照构建加 `FUSION_CONFORMANCE_EXTENSION_SIGNERS`（同一把密钥，扩展的两个命名空间），它只进扩展的签名者名单。`go.image_extensions` 对来自合集的包比较合集里的那份字节。3 个 Go 专有场景：`cli-tf-extension-bundle`（TF 安装从合集选 beta）、`plan-extension-bundle`（没选、同组两个、只适合别的平台的 id、整个合集都不适合，然后合集的包加单独的未签名包一起计划）、`cli-update-extension-bundle`（`--update` 给合集，连接设备前拒绝）。共 156 个场景（129 个两侧比较，27 个 Go 专有）。
  - dikeckaan/mu5358-linux（D70）：假设备的 `mu5358`（`region` 或 `fulldumpdb`，只用于原生机型）在另一槽放它的 `boot`（只换内核，原厂命令行）和 `init_boot`（脚本式 init），并在 userdata 之后的起点或 `fulldumpdb` 写标签为 `mu5358root` 的 ext4 超级块。6 个 Go 专有场景：`install-online-mu5358`、`install-gap-mu5358`（预检之后、写分区之前停下）、`install-online-foreign-boot`（U30 Air，在线缩容之前停下）、`plan-uninstall-mu5358-region`、`plan-uninstall-mu5358-fulldumpdb`、`plan-uninstall-not-installed-u30pro`。共 162 个场景。
  - `contention-gap`：另一个安装器持有设备锁时开始安装，在写入之前失败（“另一个安装器正在操作此设备”），锁释放后 `retry` 完成。
  - `cli-resume-python-crash`：Python 后端建立的记录（格式 1）在启动镜像写完后中断，`fusion-install --resume` 用记录里的包继续完成。G6b-2 删除了这个场景：记录格式 2 起，Go 不再读格式 1（D32）。

  场景可以写 `"crash": "EFFECT:POINT"`：实现在该写入台账节点结束自己的进程（`os._exit(137)`，与被杀死相同），POINT 为 `before`（将要执行，未保存）、`begin`（已保存“开始”，写入前）、`end`（写入返回，未保存“完成”）、`done`（已保存“完成”）。Python 后端由 `crash_backend.py` 包住运行（不改后端代码，只包住 `Context.effect`），Go 引擎在对照构建里读同一个变量（`internal/txn/conformance.go`），发布构建没有这段代码。请求写 `"crashes": true` 时，参考驱动等实现结束、记下 `{"kind": "exit"}`，再不带中断设置重新启动它，继续后面的请求。其他新的步骤：`{"harness": "reboot"}` 经假 adb 重启设备（用户手动重启）；`{"harness": "hold-lock", "identity": …}` 和 `release-lock` 在两种实现取锁的位置各持有设备锁（Python 是记录目录的 `locks/`，Go 是每个用户的应用数据目录，D4）；请求参数里的 `<PACKAGE>` 换成记录里的包路径。缺少基线的场景只记这一个失败，不中断整次运行。共 129 个场景。
- [x] G6a 两层逐字节保护（见“两层比较”一节）：
  - 现在的 Go 引擎把 129 个场景的全部观察录成 `baselines-go/`，共 40122 条；
  - 再跑一遍，两层都相同；
  - 记录日志里只有随时机变化的三类行不比较；
  - 反例测试 `tests/test_conformance_compare.py`，16 个。

场景可以写 `"boot_content": ["boot_b"]`：运行结束后用参考编解码器解开该分区，记一条观察，两侧都比较这一条。观察包括：去掉 ramdisk 长度的头部、内核、每段 ramdisk 的文件、AVB 数据、去掉长度字段的尾部，以及其余部分是否全零。

场景写 `"boot_hash": "boot_b"` 时，该分区最终内容的 SHA-256（即上传的启动镜像的哈希）在所有文字里换成 `<BOOT-SHA256>`：TF 的上传用它命名镜像，它随压缩字节而不同（D23）。

场景写 `"random_gpt": true` 时，推送或读回的分区表若含新加的 `mu300root` 项，就先把这一项的分区 GUID 和覆盖它的两个 CRC 置零再取哈希：两种实现都给新根分区随机生成 GUID。这之后单独读回的 GPT 头（至多一个扇区，续装时重新检查）也把两个 CRC 置零再取哈希，其余字段照常比较。假 adb 为此把 64 KiB 以内的读取也像推送一样留存。安装器复制备份的文件夹带时间，规范化成 `legacy-backups/<L1>`。

差异表的条目有五种：
- `baseline`/`go`：把基线里的文字换成 Go 的，可以用 `line_contains` 限定只改哪些行；
- `pattern`/`replacement`：在两侧同时屏蔽 Go 值不固定的字节（D23）；
- `absent`：去掉基线里匹配的行，即 Go 不做的观察（D28：用户给了热点名称时不查询 Android 热点）；加 `from`（和 `occurrence`，默认 1）时只去掉从那一行的第几次出现起的匹配行（D36：选包时的列设备保留，计划自己的探测去掉）；
- `absent_run`：一组正则，去掉基线里依次匹配、连续出现的那几行，别处同样的行照常比较（D34：设备会话不再重新探测）；
- `extra`：去掉 Go 一侧匹配的行，即参考不做的观察，另行核对（D29：扩展包的上传）；可加 `preceding`。

## 两层比较（G6a）

Go 引擎要改成 Go 原生的写法（阶段 G6）。重构期间比较不放宽，Go 的每次运行分两层比较（`compare.py`），两层都相同才算“same”。

**第一层：与 Python 基线（`baselines/`）比较。**
- 设备侧逐字节比较，规则与以前相同：
  - 每一条 adb 和 SSH 调用的完整文字、顺序和次数；
  - 推送和读回内容的哈希；
  - 记录目录里的文件；
  - 分区的最终字节和启动镜像解开后的内容。
- 重构造成的设备侧差异，只能在 `differences.json` 里逐条登记，并写明契约编号。
- 主机侧只比较结论：
  - 每个请求成功与否；
  - 每条记录的状态、阶段、错误代码、能否重试的变化序列（不改变这几项的事务事件不计）；
  - notice 的代码；
  - 实现进程的重启。
- 文字、结果内容和导出成员留给第二层。

**第二层：与 Go 自己的基线（`baselines-go/`）逐字节比较。** 基线是重构开始前由当时的 Go 引擎录下的，覆盖：
- 第一层的全部观察（不套用差异表），包括协议的响应和事件的全文；
- 每条记录最后的全文（`record`），有两处规范化：
  - 生成的热点密码只留下随机的指纹，规范化为 `<FINGERPRINT>`；
  - 有随机准备令牌的场景里，以随机镜像命名的启动写入 `boot-and-misc-…`，按完成顺序编号为 `<RANDOM-BOOT-1>`、`<RANDOM-BOOT-2>`。如果都换成同一个占位符，它们会成为 `effects` 里的同一个键，留下哪一个就随随机名字的顺序而变；
- 记录的日志（`log`）：`debug.ndjson`，去掉时间，也去掉三类行：与设备轨迹重复的 `transport`，以及随时机变化的 `transfer`（传输速率）和 `reconnect`（等待 OpenWrt 重连的次数和端口）；
- 命令行场景的标准输出和标准错误逐行比较（`stdout`、`stderr`），只有三处规范化：
  - 阶段行的时钟换成 `[<CLOCK>]`；
  - `hello` 的版本和提交换成占位符；
  - 去掉 `transfer` 事件（条数随时间变化）；
- 命令行场景的退出码（`exit-code`）。

**重录与范围检查。** 有意的改动（例如记录格式 2、错误代码、文字）要在同一个提交里重录第二层，并用 `golden_diff.py` 证明差异只在这一步声明的范围内：

```sh
cp -r installer/conformance/baselines-go /tmp/before
python3 installer/conformance/run.py --record-go [SCENARIO...]
python3 installer/conformance/golden_diff.py /tmp/before --allow 'path:record:record\.version' --rename OLD=NEW ...
```

- `--record-go`：第一层相同的场景才重写 Go 基线。
- `golden_diff.py` 的放行方式：`kind:K`、`added:K`、`removed:K`、`added-match:正则`、`removed-match:正则`、`path:K:正则`、`--rename 旧=新`（值必须不变）、`--replace 正则=>文字`；任何一种前面加 `in:场景,场景:` 就只在这些场景里放行（场景名写错会报错）。没有放行的差异逐条列出，并让检查失败。
- 反例测试 `tests/test_conformance_compare.py`：
  - 改一条设备命令、一个上传字节，或少一次设备调用，两层都报不同；
  - 改主机侧的文字，第一层相同、第二层报不同；
  - 改请求的成败或状态，第一层也报不同；
  - 范围检查只放行声明过的路径；改名后值也必须相同；主机侧的放行规则不能放过设备命令。

## 组成

| 部分 | 位置 | 作用 |
|---|---|---|
| 假 adb | `installer/engine/cmd/fakeadb`（Go，Linux、Windows、macOS 都能编译） | 按场景扮演一台 Android 设备，记录每次调用 |
| 假 SSH | `installer/engine/cmd/fakessh`（Go，`golang.org/x/crypto/ssh`） | 扮演已安装 Fusion 的 OpenWrt：口令登录、`cat >` 上传、`sha256sum`、`status.json` 序列、重启断线 |
| 测试包 | `installer/conformance/make_bundle.py` | 三个机型的发行包按发行构建的步骤组装（Magisk 暂存、`desktop/package.py`、`tools/tf-payload-manifest.py`），再由 `tools/fusion-bundle.py` 合成便携包；脚本、安装器和检查都是仓库自己的，只有根文件系统、内核与 ramdisk、ARM64 程序换成很小的合成数据。未签名，场景用 `allow_unsigned`；升级、回退场景用对照工具密钥签名的变体 |
| 假设备 | `installer/conformance/device.py` | 按 U30 Air 的真实分区表（名称、起点、大小）生成整盘稀疏映像和两份 GPT、每个分区的稀疏文件、sysfs 块设备树、`/proc/mounts`、属性和 `df`；CID、序列号、GUID、启动 ID 全是合成的。布局：`stock`（userdata 占满）、`gap-4g`、`installed` |
| 驱动 | `installer/conformance/driver.py` | 协议 1 场景的客户端：逐条把请求发给 Go 引擎的协议服务器，中间执行对照工具自己的步骤（`idle`、`hold-lock`、`reboot`、`archive`、`set-record`）。G5 之前是 `reference.py`，也用来运行 Python 参考实现（见“G5 退役”） |
| 冻结的参考实现 | `installer/conformance/frozen-r2/`、`frozen.py` | G5 退役的主机侧 Python 安装器，按仓库路径原样保存：测试包仍带着它（字节不变，基线就是用这个包录的），假设备和引擎的测试向量把其中的模块当作测试工具用。不再作为安装器运行 |
| 场景 | `installer/conformance/scenarios/<名字>.json` | 设备描述、运行的模式和参数、答案、预期退出码 |
| 基线 | `installer/conformance/baselines/<名字>.ndjson` | 参考实现的规范化轨迹；G5 起是冻结的黄金文件 |
| 运行器 | `installer/conformance/run.py` | 组设备、跑 Go 版、规范化、两层比对或重录 Go 基线 |
| 差异表 | `installer/conformance/differences.json` | 场景 → 允许的差异条目（每条引用契约的 D 编号和说明） |

与计划的不同：升级、回退的逐条轨迹用假 SSH 而不是 OpenWrt 容器。容器里跑的是上传上去的真实 `fusion-update`，它要真的改分区，轨迹也不确定；假 SSH 可以精确控制 `status.json` 和重启时机，Windows 上也能跑。原计划另加一个 dropbear 容器的冒烟测试（只登录、`cat >` 上传、`sha256sum`、无 SFTP），证明 Go 的 SSH 客户端与真实 dropbear 兼容；WSL 构建机上没有 dropbear，安装要下载软件包，尚未加入。在那之前，Go 的 SSH 客户端只对过假 SSH（`golang.org/x/crypto/ssh` 的服务器），与真实 dropbear 的兼容由 G3 之后的 U30 Air 上机一轮验证。

## 假 adb

调用方式与真 adb 相同（`fakeadb -s SERIAL shell …`）。设备状态在环境变量 `FUSION_FAKEADB_STATE` 指向的目录里：

```
<state>/
  device.json      属性与行为：序列号、ADB 状态、型号、平台、槽位、root、CID、加密、存储布局、各类命令的脚本化回答
  root/            设备的文件树：dev/block/（分区用普通文件，整盘是带 GPT 的稀疏文件）、sys/、proc/、data/local/tmp/
  trace.ndjson     每次调用追加一行
```

两个层次，场景自己选：

1. **脚本层**（所有平台）：按 `device.json` 的规则（正则 → 输出、退出码）回答。`getprop`、`devices -l`、`get-state`、`connect`、`reboot` 和执行推送脚本（`run.sh`、`android-install.sh` 等）都在这一层；执行推送脚本时不真正运行它，只按规则给出 `MU300-INSTALL-OK`、`BOOTCHAIN-PLAN …` 这类标记。设备端脚本在两种实现之间完全相同，对照的是主机端发出了什么、按什么顺序、推送了什么内容。
2. **存储层**（只在 Linux，需要 bubblewrap）：规则没有回答的命令在一个“设备形状”的沙箱里用 `bash` 真正执行：根目录是空的 tmpfs，主机的程序目录只读挂入，设备目录的 `root/` 按设备自己的路径挂上（`/data`、`/dev/block`、`/sys`、`/proc` 等），所以命令和它们调用的脚本都直接用设备路径，不做任何改写。没有网络、私有的 `/tmp`，只有设备目录可写，出错的命令（变量为空的 `rm -rf`、`reboot`）碰不到构建机。`push`、`pull` 复制文件。GPT、boot、misc 的读写和回读都作用在真实字节上。Android 专有的程序（`getprop`、`setprop`、`blockdev`、`su`、`nsenter`、`df`）由假 adb 自己扮演（复制到 `tools/` 并建链接）；`tar` 和 `find` 也由它代为调用主机程序，名称排序、时间和属主固定，同样的文件在任何机器上得到同样的字节。设备脚本里的 `sync` 也由它扮演，不计入轨迹：只刷写设备目录所在的文件系统（syncfs），不再同步主机上的所有文件系统。2026-12-04 曾有一个与本项目无关的 FUSE 文件系统在 WSL 虚拟机里停止应答，主机上的每个 `sync` 因此永久卡住，带 `sync` 的场景（在线缩容、原生卸载）只能超时。
   - 测试包里的 busybox 是调用主机 busybox 的小脚本（`make_bundle.py` 的 `BUSYBOX`）：`nsenter -t 1 -m CMD` 直接运行 CMD；`--install -s DIR` 之后把假设备的工具链接覆盖进 DIR。
   - 替身（`device.json` 的 `stand_ins`）：生成 ext4 映像（需要 loop 设备和 Android 的 `mke2fs`）和整块写分区的设备端脚本，只在执行 `run.sh` 时把替身只读挂到推送的真脚本上；安装器推送后核对哈希时看到的仍是真脚本。替身检查同样的输入、生成大小正确的稀疏映像，不写入数 GB。
   - 规则的 `replace`：执行前替换命令里的一段文字（`{{DIR}}` 是设备目录），例如厂商文件导入换成设备目录里的替身；轨迹记录原命令。
   - 覆盖（`device.json` 的 `overlays`）：命令含 `when` 的文字时，把替身只读挂到 `root/` 下匹配 `glob` 的每个设备文件上，例如运行 `f2fs-online` 的命令；其余命令（如它的 `sha256sum`）看到的仍是上传的真程序。
   - 规则仍然优先：标了 `exec` 的规则在沙箱里执行并带上规则名，其余规则直接给出回答。

**没有规则的命令**记为 `unknown` 并以退出码 127 失败。参考实现跑出 `unknown` 说明场景不完整，要补规则；Go 版跑出 `unknown` 就是与参考不同。

## 轨迹

每行一个 JSON 对象：

```json
{"seq":12,"kind":"shell","serial":"••••4950","root":true,"cmd":"dd if=/dev/block/by-name/boot_b bs=512 count=8 2>/dev/null","exit":0}
{"seq":13,"kind":"push","remote":"/data/local/tmp/mu300-desktop-<P>/run.sh","sha256":"…","size":812}
```

`kind`：`devices`、`state`、`connect`、`disconnect`、`shell`、`push`、`pull`、`reboot`、`unknown`。另外由运行器追加主机端的观察：

- `question`：问到的变量名和给出的答案（秘密只记 `"secret":true`）；参考实现没有变量名，运行器按提示文字对照 `prompts.json` 换成变量名，问到表里没有的提示就失败；
- `record`：每次事务记录落盘后的规范化副本（去掉时间，`revision` 只比较单调递增）；
- `files`：结束时数据目录里的文件名和哈希（备份文件逐字节比较）；
- `exit`：退出码，参考实现的退出码先按契约第 4 节的对应关系换算（D1）。

### 规范化

`start`、`resume`、`retry` 的响应是工作线程开始时的记录；Python 后端先启动线程再生成响应，线程可能已经又存了一次记录，所以这三种响应里的 `installer_environment`、`revision`、`updated`、`stage`、`status`、`details` 和阶段时间不比较，随后的事务事件逐条比较。

比较前把这些随机或随时间变化的值换成占位符：

| 内容 | 规则 |
|---|---|
| 设备暂存目录 | `/data/local/tmp/mu300-desktop-[0-9a-f]{12}` → `…-<P>` |
| 事务 ID | 32 位十六进制 → `<TXN>`（按记录的创建时间编号） |
| token、nonce | `reset_token`、`model_token`、准备 token 等已知字段与命令参数 → `<TOKEN>` |
| 时间 | 备份目录名里的 `\d{8}-\d{6}`、记录里的时间字段 → `<TIME>` |
| 电脑端路径 | 临时目录和数据目录 → `<LOCAL>`、`<STATE>` |
| 生成的热点密码 | 推送的设置文件里的 `WIFI_KEY=`，以及完成结果里的 `password`，只要是 12 个字符且来自 hotspot-start 的字母表，就换成占位符 |
| 序列号、CID | 按公开快照的规则只留后四位 |

推送的文本文件（64 KiB 以内、UTF-8）先规范化再取哈希，其余文件直接取哈希。

## 场景

每个场景一个 JSON 文件：

```json
{
  "name": "install-gpt-gap-u30air",
  "device": {"profile": "u30air", "layout": "gap-8g", "slot": "a", "encryption": "fbe"},
  "level": "storage",
  "run": {"mode": "--install", "args": ["--size", "4"]},
  "answers": {"FUSION_ANS_CONFIRM": "yes"},
  "expect_exit": 0
}
```

场景的 `device` 交给 `device.py`：`profile`（u30air、f50、v50、m3、u30pro、f50pro、unknown）、`layout`（stock、gap-4g、installed）、`encryption`（fbe、none）、`slot`、`state`、`props`（覆盖属性）、`rules`（排在默认规则之前）、`more_devices`、`gap_filesystem`（在空闲区写一个旧 ext4 或 F2FS 超级块的魔数）、`linux_boot`（另一槽放已安装的 Linux 启动镜像，值为它的根模式；原生机型放整条原生路线）、`native_route`（`boot-only`：原生路线只换了 boot）。`bundle` 可以要求测试包的变体：`signature` 为 `garbage`、`foreign`（临时密钥）或 `other-purpose`（另一个命名空间）。UFS 和 4K 逻辑块目前只由存储向量覆盖。`go` 一节：`{"kind": "protocol"}` 把同样的请求发给 Go 版的协议服务；`{"kind": "cli", "args": [...], "exit": N, "compare": ["adb", "file"]}` 运行 `fusion-install`，只比较设备通信和文件。场景按 G 的步骤逐批加入：

| 批次 | 场景 |
|---|---|
| G1（已完成） | 设备列表、多台设备、未授权；`--check`、`--backup` 的只读部分 |
| G2（已完成） | 机型识别各分支与型号不符；包签名的未签名、损坏、非发布密钥、用途不符；GPT 读取与空闲区判断；设备未就绪的各状态；命令行的退出码 |
| G3a（已完成） | 规划：各种安装方式的计划与拒绝 |
| G3b | 执行框架：`start`、`resume`、`retry`、`cancel`，工作线程与设备锁，等待 Android，写入台账；安装后的 SSH 校验（假 SSH） |
| G3c | 重装与 GPT 空闲区安装：备份、载荷准备（厂商文件导入）、启动镜像构建、写入与回读、boot 和 misc 切换；扩展包随装 |
| G3d | TF 卡 |
| G3e | 在线缩容，离线缩容与清空数据的两阶段（重置后续装） |
| G3f | 临时启动；需要修复时，通用安装包改由重装重建启动镜像 |
| G3g | 卸载及其离线工作程序；扩容、在线缩容失败后的清空方案、NV 恢复、导出导入、诊断（图形界面用） |
| G3h | 经 SSH 升级、回退：口令错误、空间不足、版本不新、设备端失败、重启后版本不符 |
| G3j | U30 Pro / F50 Pro 原生启动容器：安装、重装、TF、临时启动的写入与回滚，卸载时恢复给 Android（只有离线验证）；排在 G3i 之前 |
| G3i | 命令行流程：菜单、问题与答案、JSON 事件、`--resume`；每个台账节点中断后续装；两个进程抢同一台设备；Python 建立、Go 续装 |

## 运行

```sh
python3 installer/conformance/run.py SCENARIO...                        # 用 Go 版跑，两层比较
python3 installer/conformance/run.py --record-go SCENARIO...            # 用 Go 版跑，重写 Go 基线（第一层相同时）
python3 installer/conformance/golden_diff.py OLD [NEW] --allow ...      # 检查重录的 Go 基线只在声明的范围内改变
```

- 不写场景名就跑 `scenarios/` 里的全部。`--work DIR` 保留每个场景的设备目录、状态目录和观察结果；`--bundle DIR` 复用已组好的测试包。
- 参考实现（G5 退役前）：只读和协议 1 场景用包内的 `installer/backend_entry.py`；之后主菜单的写入路径用 `tools/fusion-install.py`，“其他”路径用包里的 `OpenWrt-Installer.py`。这些文件现在只在 `frozen-r2/` 里，测试包照旧带着它们。
- 观察结果的顺序：设备轨迹，参考实现的响应和事件，最后是记录目录里的文件（大小和哈希）。基线里的协议响应用于协议 1 场景的对照；命令行场景比对轨迹、退出码和文件。
- Go 版：WSL 里 `go build` 出 `fusion-install` 和 `fakeadb`；Windows 上用交叉编出的可执行文件，只跑脚本层场景。
- `tests/test_engine.py` 的 `Conformance` 在 Linux（bubblewrap、Go 1.27）上用 Go 版重跑全部场景并做两层比较。G5 之前它还用参考实现重跑、与第一层基线比对；参考实现退役后第一层是冻结的黄金文件，这一项随之删除。

## G5 退役（2026-12-06）

按 AGENTS.md 完成六轮回归之后，主机侧 Python 安装器退役（产品自 G6f 起已不带它，D57）。对照工具这样处理：

- **第一层基线冻结**：`baselines/` 不再能用参考实现重录。`run.py` 去掉了 `--reference`、`--compare`；之后新加的场景都是 Go 专有的（`go_only`，写明契约条目），只有第二层。第二层照旧可以用 `--record-go` 重录，并用 `golden_diff.py` 证明范围。
- **测试包不变**：`make_bundle.py`、`r2_package.py` 经 `frozen.py` 的 `src()` 取文件：`frozen-r2/` 里有冻结副本的用副本（退役删除的文件，以及 G5 改了仓库版本的 `installer/backend/package.py`、`desktop/README.md`、`desktop/START-HERE.md`），其余照旧取仓库里的。退役后测试包仍是 `10bbe383…`，与退役前逐字节相同。
- **测试工具**：假设备和 `installer/engine/vectors/generate.py` 用 `frozen.py` 的 `backend()` 导入后端：仓库里还在的模块用仓库的，已删除的从冻结副本里取。`generate.py --check` 仍逐条核对向量。
- **驱动**：`reference.py` 改名为 `driver.py`，只保留发往 Go 引擎协议服务器的客户端和对照工具自己的步骤（两个锁目录照旧都建，观察结果不变）；`crash_backend.py` 删除，Go 的对照构建本来就自己读中断设置。
- 冻结副本只能整体保留或整体删除，不能修改：改了就不再是录基线时的字节。
- **测试包里的设备文件变了**（例如 `desktop/boot/` 的脚本、`rootfs` 里的 `mu300-update`）：测试包照旧跟着仓库变，第一层里的哈希
  （机型包的名字、清单、上传文件和启动镜像里归档的 SHA-256）随之变化。先跑一次对照，从各场景的差异找出每个旧哈希对应的新哈希；
  `rehash.py --replace 旧=>新 …` 只按这些字面替换改写第一层（替换落空就失败），第二层用 `--record-go` 重录，两层都用
  `golden_diff.py` 加同样的替换证明没有别的差异，再跑一次对照确认全部场景两层相同。
