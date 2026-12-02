# MU300 Linux 6.18.54 抢占模型：PREEMPT_LAZY 评估

状态（2026-12-02）：配置已改，离线构建和检查通过，**尚未上机**。下面分开写离线结果和实机验收，
离线通过不等于硬件验收。实机测试只在用户批准后进行，并入下一次合批的 U30 Air 轮次，不用 fastboot。

## 原因与证据

- 已确认：`upstream/build.sh` 先 `allnoconfig`，再合并 `upstream/mu300-mainline.config`，最后 `olddefconfig`。
  片段原来没有写抢占模型，所以已装的 6.18.54（R2 `fusion-1.1.0`）取了 Kconfig 默认值 `PREEMPT_NONE`，
  连带打开 arm64 的 `ARCH_INLINE_*`/`INLINE_SPIN_*`、`INLINE_READ_*`、`INLINE_WRITE_*`（内联自旋锁和读写锁，共 51 项）。
  这是默认值被动生效，不是有意的选择。
- 已确认：原厂参考是完全抢占。F50 B09 的 `/proc/config.gz`（`kernel/f50-stock-B09.config`，5.4.254）为
  `CONFIG_PREEMPT=y`、`CONFIG_PREEMPT_RCU=y`、`HZ=250`。[FINDINGS 第 33 节](FINDINGS.md)记录 U30 Air
  `U30Air_SSV1.0.0B14` 的配置与 F50 只差 19 个电池相关符号，因此 U30 Air 原厂也是完全抢占
  （由该记录推断，本轮没有重新读取 U30 Air 的 config.gz）。WCN、modem、Mali 等原厂驱动一直在可抢占内核上运行。
- 已确认：6.18.54 的 arm64 选择 `ARCH_HAS_PREEMPT_LAZY` 和 `HAVE_PREEMPT_DYNAMIC_KEY`；`HZ=250` 不变。
- 没有已确认的缺陷归因于 `PREEMPT_NONE`。这是改进评估，不是修复。

## 选择：PREEMPT_LAZY，同时打开 PREEMPT_DYNAMIC

片段在 HZ/NO_HZ 一段之后新增：

```
CONFIG_PREEMPT_NONE=n
CONFIG_PREEMPT_LAZY=y
CONFIG_PREEMPT_DYNAMIC=y
```

`build.sh` 逐项核对这三行，Kconfig 若退回默认模型会停止构建（`tests/test_kernel_preemption.py` 用 build.sh
自己的核对循环验证这一点）。

**为什么是 LAZY**：6.18 的 lazy 模型与完全抢占一样让内核代码可抢占（`PREEMPT_BUILD`、`PREEMPT_COUNT`），
但普通（SCHED_NORMAL）任务之间的抢占推迟到下一个 tick 或返回用户态，RT/DL 任务仍立即抢占，
用来减少持锁者被抢占、找回一部分 voluntary 模型的吞吐。相比 NONE，内核长路径不再阻塞其他任务的调度；
相比原厂的 PREEMPT，普通任务的抢占少一些。

**为什么同时开 PREEMPT_DYNAMIC**：

1. 同一个 Image 和同一套模块可以在运行时切换 none/voluntary/full/lazy：`/sys/kernel/debug/sched/preempt`
   （`boot/init` 已挂载 debugfs）。内核用 `CMDLINE_FORCE=y`，`preempt=` 启动参数用不上，debugfs 是唯一途径。
   写入不持久，每次启动都回到 lazy。一轮实机测试就能比较 lazy、full（原厂同类）和 none，不用重刷。
2. 各模式的模块 vermagic 相同，切换模式不涉及模块。
3. 代价：arm64 通过静态键（`JUMP_LABEL`）实现，每个抢占点多一条可打补丁的分支；PREEMPT_DYNAMIC 强制
   `PREEMPT_RCU=y`（只开 LAZY 时为 n）。因此 debugfs 的 `none` **不等于** R2 的 PREEMPT_NONE 内核
   （自旋锁不内联、计数 preempt_count、RCU 可抢占）。真正的基线只能是已装的 R2 内核本身。
4. 如果实机结果说明不需要运行时切换，可以单独去掉 `CONFIG_PREEMPT_DYNAMIC=y` 重新构建，这是另一个决定。

## 兼容与部署约束

- 模块 vermagic 从 `6.18.54 SMP mod_unload aarch64` 变为 `6.18.54 SMP preempt mod_unload aarch64`。
  新内核拒绝旧模块，旧内核拒绝新模块：boot（含 initramfs 里的 26 个模块）和 `/lib/modules/6.18.54`
  只能一起更换、一起回退。Fusion 的更新和回退本来就同时处理 boot 与系统。
  `check-container-support.py`、`boot/build-boot-image.py`、`installer/backend/boot_recovery.py` 只比较 vermagic
  的第一段（版本号），所以检查照常通过，但这不表示可以混用。
- 扩展包的 armsr `kmod-*` 装在 `/lib/modules/6.12.112/`，运行内核本来就不加载（见 [扩展包](EXTENSIONS.zh-CN.md)），不受影响。
- 版本串（`uname -v`）由 `# SMP` 变为 `# SMP PREEMPT_DYNAMIC`。
- 片段由 6.18 和 7.2 共用。7.2 不在 Fusion 构建内，工作区也没有 7.2 源码，本轮没有构建 7.2。
- UMS9632（U30 Pro、F50 Pro）用自己的 `platforms/ums9632/devices/u30pro/port.config`，不受这次改动影响。

## 离线构建收据

构建机 WSL AlmaLinux-10，工作区 `/srv/fusion/ws`，经 `tools/build-release.py run`（持工作区锁、记任务日志）
调用现有 `upstream/build.sh` 和 `upstream/build-modules.sh`，参数与 `tools/fusion-source-build.py` 的 MU300 步骤相同
（`KV=6.18.54`、`MU300_JOBS=24`、源码卷 `sources/mu300-mainline`）。复用已有内核源码与对象树，没有新建源码树。
输出放在未登记的 `kernels/mu300-6.18.54-preempt-lazy`，登记的 `kernels/mu300-6.18.54`（R2 同款）没有改动。

| 项目 | 值 |
| --- | --- |
| 源码提交 | `af518d8d`（基于 `refactor/b-extensions` 的 `35b1a233`） |
| 构建镜像 | `mu300-mainline-build` `a342dbd7…`（2026-12-02 07:11 UTC 构建，Dockerfile 未改） |
| 内核源码包 | `linux-6.18.54.tar.xz` SHA-256 `9df30b02…`（与 public-inputs 锁定值一致；源码树已存在，未下载） |
| Image | 15:42:15–15:44:42 UTC；30,349,320 字节，SHA-256 `5bb79f35b38d…`；`Linux version 6.18.54 … # SMP PREEMPT_DYNAMIC` |
| kernel.config | SHA-256 `52bbc3f8975b…`；与基线相比只差抢占项、`PREEMPT_RCU`、`TASKS_RCU`、`UNINLINE_SPIN_UNLOCK`（新增）和 51 个内联锁项（去掉） |
| 模块 | 15:44:42–15:46:09 UTC；209 个，名称、`modules.in-tree`、`modules.builtin`、DTB 与基线相同；全部 vermagic `6.18.54 SMP preempt mod_unload aarch64` |
| 检查 | build.sh 选项核对、内核与全部模块的 `.BTF` 检查、`check-container-support.py`（构建内与单独再跑）、`audit-bundle.py` 均通过 |
| 编译警告 | 模块构建 664 条，与同日基线构建（15:21，R2 同款）条数相同，归一化后集合相同；没有与抢占相关的警告 |
| 日志 | 构建克隆 `/srv/fusion/t-preempt/out/build-logs/`（`preempt-lazy-build`、`preempt-lazy-build-modules`、`preempt-baseline-image`）；汇总 `/srv/fusion/xswap/preempt-lazy/` |
| 共享对象树 | 评估结束时用基线提交重编了一次 Image，`sources/mu300-mainline/out-6.18.54/.config` 已回到与登记 `kernel.config` 相同的生产配置；树内模块对象仍是 lazy 版，下次生产构建的 `build-modules.sh` 会由 make 按配置依赖重编 |

## 大小与启动分区预算

| 项目 | 基线（R2，NONE） | LAZY + DYNAMIC | 差 |
| --- | ---: | ---: | ---: |
| Image 文件 | 30,349,320 | 30,349,320 | 0 |
| 加 LK 跳板（0x180000）后的 boot 内核 | 31,922,184 | 31,922,184 | 0 |
| Image 头的 image_size（含 BSS） | 30,801,920 | 30,801,920 | 0 |
| 全部模块（rootfs） | 24,953,376 | 25,191,256 | +237,880 |
| boot ramdisk 里的 26 个模块（未压缩） | 1,095,808 | 1,093,456 | −2,352 |

文件大小不变不是没有变化：两份 Image 内容不同（SHA-256 `0b214ac6…` 与 `5bb79f35…`）。为了比较各段，用基线提交
`35b1a233` 只重编了一次 Image（输出在 `/srv/fusion/xswap/preempt-lazy/baseline-out`，不是登记目录）；它与登记的
R2 Image 大小相同，只差 34 个字节（构建时间等），配置完全相同。两边 vmlinux 的段：

| 段 | NONE | LAZY + DYNAMIC | 差 |
| --- | ---: | ---: | ---: |
| `.text` | 13,656,064 | 13,676,544 | +20,480 |
| `.rodata` | 4,325,598 | 4,330,414 | +4,816 |
| `.BTF` | 4,993,769 | 4,993,996 | +227 |
| `.init.text` / `.init.data` | 284,908 / 506,440 | 285,172 / 506,496 | +264 / +56 |
| `.data` / `.bss` | 1,914,000 / 351,216 | 1,914,536 / 351,408 | +536 / +192 |

自旋锁变成外部函数（`_raw_spin_lock` 等）、加入 `preempt_schedule` 和动态抢占的静态键，代码约多 20 KB。
arm64 按 64 KiB 对齐各段，`_etext`（0xd20000）、`__init_begin`（0x1670000）、`_sdata`（0x1b00000）、
`_edata`（0x1cf1808，即文件末端）和 `_end`（0x1d60000）都没有移动，这些增长落在原有的对齐空隙里。
以后再加内核代码时，越过对齐边界会一次多出 64 KiB，届时再按下面的预算核对。

启动分区：Linux boot 必须在 48 MiB（50,331,648）之前结束。已装 boot 结束于 43,557,768，余 6,773,880 字节。
内核部分大小不变，ramdisk 里的模块略小，新 boot 的末端与现在相同（最多差一个 4 KiB 页）。
最坏情况按设备端更新计算：R2 通用 boot 组件的桌面段压缩后 1,562,452 字节、解压 3,154,336 字节，
设备端更新改用只含字面量的 LZ4 帧（约 3,166,715 字节，多 1,604,263）。即使已装的 43,557,768 是压缩版、
下一次由设备端写入，末端约为 45,166,127（再加一页），仍余约 5.16 MB。这次改动不占用新的启动空间。

## 离线测试

WSL 快速扩展测试器（镜像 `localhost/u30pro-rootfs:25.12.6`，16 个进程）跑完整根测试集，新旧两棵树各一次：

| 树 | 测试数 | 结果 |
| --- | ---: | --- |
| `35b1a233`（基线） | 1,690 | 2 failures、2 errors、45 skipped |
| `af518d8d`（本改动） | 1,694 | 2 failures、2 errors、45 skipped；失败集合与基线相同 |
| `cb07d034`（加探针与日志扫描） | 1,704 | 2 failures、2 errors、46 skipped（多的一项是 WSL 拒绝 SCHED_FIFO）；失败集合与基线相同 |
| `b7617ef0`（修复更新器的中途停止与回退配对） | 1,710 | 2 failures、2 errors、46 skipped；失败集合与基线相同；Pro 测试无受影响模块 |

多出的 4 项是新的 `tests/test_kernel_preemption.py`：片段只选 lazy、显式去掉 NONE、开 DYNAMIC；原厂参考配置为 PREEMPT；
用 build.sh 自己的核对循环确认片段能通过，而 Kconfig 退回默认模型时报 `NOT DISABLED: CONFIG_PREEMPT_NONE` 并停止。
读取片段的 `test_container_support`、`test_call_audio_removed`、`test_cpu_voltage`、`test_v50_sim` 以及
`test_build_release`、`test_boot_image`、`test_fusion_update`、`test_fusion_bundle`、`test_kernel_patch_reuse` 均通过。
两边相同的 4 项失败是本机环境问题（`test_cellular_route_metric`、`test_forward_profiles`、`test_charge_control` 的容器/镜像前提，
`test_desktop_installer` 的主机密钥缓存用例），与本改动无关。`platforms/ums9632` 没有改动，Pro 测试和 Pro 发布检查没有运行。
在 Windows 主机上，`BuildCheck` 和现有的 `test_kernel_patch_reuse` 一样经 Git Bash 运行时失败（主机环境，与改动无关）；
CI 的 Windows 作业只跑 `test_boot_image`。

另外两个只在实机轮次上用的工具（离线测试 `tests/test_kernel_acceptance_tools.py`，10 项，WSL 上 9 项通过、
SCHED_FIFO 一项因 WSL 的 RT 组调度拒绝而跳过；设备内核没有 `RT_GROUP_SCHED`，root 可用 FIFO）：

- `tests/sched_jitter_probe.c`：不依赖内核 tracer 的调度抖动探针。每个 CPU 一个绑核线程，按绝对时刻
  `clock_nanosleep` 睡眠，记录比预定时刻晚多少才运行（定时器中断 + 唤醒 + 当前任务让出 CPU 前的时间，
  后者正是抢占模型决定的部分）。默认 SCHED_OTHER（lazy 会把普通任务的抢占推迟到下一个 tick），
  `-p N` 用 SCHED_FIFO（所有可抢占模型都立即抢占，NONE 要等到下一个抢占点）。错过整整一个周期的时刻跳过并计数，
  不补测。输出每个 CPU 一行 JSON 和一行汇总（min/avg/p50/p99/p99.9/max、超过 1/4/20 ms 的次数），
  并写明内核版本串和当前动态抢占模式。设备工具链静态编译（`aarch64-linux-gnu-gcc -static -O2 -pthread`）
  无警告，796,400 字节，在 qemu 下冒烟正常；时间数字只在实机上有意义。
- `tests/dmesg_anomaly_scan.sh`：内核日志异常扫描（POSIX sh + awk，设备的 BusyBox 可直接运行）。把 panic、oops、
  `BUG:`（scheduling while atomic、sleeping function called from invalid context、preemptible 下的 smp_processor_id 等）、
  soft/hard lockup、RCU stall、hung task、模块 vermagic/符号错误、kmodloader 加载失败、WARNING、probe 失败、
  OOM、用户态崩溃归成去掉时间戳、PID 和 worker 编号的“签名”并计数。`--against 基线输出` 列出 NEW / KNOWN / GONE，
  有 NEW 时退出码为 1。按配置片段的说明，R2 本来就会报一些签名（供应商线程永久睡眠引起的 hung task），
所以验收按基线比较。

## PREEMPT_RCU 与生产配置（2026-12-03 补充）

问题：PREEMPT_DYNAMIC 会强制 PREEMPT_RCU，在这类 ARM64 SoC 上读侧开销和回调处理比非抢占 RCU 重，
所以横评后若采用 LAZY，生产版应关掉 PREEMPT_DYNAMIC 并单独和 R2 再比一次。核对 6.18.54 源码后的结论：

- **方法上对**：发出去的内核必须本身和 R2 比过。生产配置若与测过的配置不同（关掉 DYNAMIC 后 RCU 实现也变了），
  就需要它自己的实测。
- **说法要修正一处**：两者都是 `TREE_RCU`（基线和本分支的 kernel.config 都是 `CONFIG_TREE_RCU=y`），
  `PREEMPT_RCU=y` 只是把它换成可抢占的读侧。`PREEMPT_RCU` 没有菜单项，默认
  `y if (PREEMPT || PREEMPT_RT || PREEMPT_DYNAMIC)`，所以只开 LAZY 时为 n。
- **读侧开销：对**。非抢占 RCU 的 `rcu_read_lock()`/`unlock()` 就是内联的 `preempt_disable()`/`preempt_enable()`；
  可抢占 RCU 调用外部函数 `__rcu_read_lock()`/`__rcu_read_unlock()`（`kernel/rcu/tree_plugin.h`），
  改写 `current->rcu_read_lock_nesting`，出临界区时检查 `rcu_read_unlock_special`。网络转发路径每个包要进出多次。
  单次只差几条指令和一次调用，在这台设备上合计有多大没有测过。
- **“回调处理更重”：不准确**。回调的执行（`rcu_do_batch`）两种实现是同一份代码。不同的是宽限期的记账：
  可抢占 RCU 要把在读侧被抢占的任务挂到 `blkd_tasks`，在 `rcu_read_unlock_special` 里补报静止状态，
  读者被抢占时宽限期可能更长、回调攒得更多；回调本身并不更重。
- **原厂参考**：原厂 5.4 是 `PREEMPT=y` 加 `PREEMPT_RCU=y`，可抢占 RCU 正是原厂行为；R2 是非抢占 RCU。
  只开 LAZY（B）在 RCU 上与 R2 相同，在抢占上接近原厂；A 在两方面都接近原厂。

因此实机轮次同时测两个内核，仍在同一轮里完成，不另开一轮：

- **A**（本分支，LAZY + DYNAMIC）：可在运行时切换 lazy/full/none，用来比较模型。
- **B**（生产候选，只开 LAZY，`PREEMPT_RCU=n`）：去掉 `CONFIG_PREEMPT_DYNAMIC=y` 一行，从单独的测试提交构建。
  还没有构建；需要它的构建收据（配置里 `PREEMPT_RCU` 未设、模块 vermagic 仍含 `preempt`）后再上机。

采用与否由 B 对 R2 的结果决定；如果 A 的 lazy 与 B 在吞吐和功耗上看不出差别，保留 DYNAMIC 的诊断价值也可以考虑，
这一点另行决定。

## 回退与 USB 救援通道（2026-12-03 核对，未在实机演练）

已确认（代码与配置）：

1. **USB 救援不依赖可加载模块**。DWC3、gadget configfs（ECM、NCM、RNDIS、ACM）、Type-C TCPM 与 SC27xx Type-C、
   UMS9620 SS PHY 都是 `=y`。initramfs（`boot/init`）先绑定 gadget、起 udhcpd（`stage=usb-dhcp-early`），
   然后才加载模块；切换到新根后继续使用这个已绑定的 gadget（`boot/init` 的 KEEP PREPARED GADGET 一段）。
2. **initramfs 的 26 个模块与内核同在一个 boot 镜像里**（modem 栈和 `sprd_pmic_wdt`，见 `etc/module-order`），
   每次都是同一次构建的产物。PMIC 看门狗驱动不加载会让 pm_sys 在几分钟后断电，它不会因 rootfs 模块失配而失效。
3. **内核与 rootfs 模块失配时**（两边 vermagic 不同）：rootfs 里的模块都会被拒——Wi‑Fi/BT、Mali、`mu300_thermal`
   （退回 thermal-guard）、`ums9620_lpintc`、cpufreq 驱动（停在出厂电压和频率）、DDR/CP DVFS、`sipa-dele`
   （推断：蜂窝下行不可用）。USB 网络、DHCP、dropbear SSH 不受影响；`mu300-post` 启动 30 s 后的 `--rearm`
   照常把这次启动记为成功，所以不会自动回 Android，但可以经 USB 救回。
4. **便携入口的 `--update`/`--rollback` 走 USB 上的 SSH**（`tools/fusion_remote.py`，默认 192.168.77.1），
   不需要外网。电脑经设备上网，设备断网只影响电脑的外网，不影响救援。
5. **写入顺序决定失配窗口**：
   - `apply`：`apply_one` 先删除已有的 `openwrt.old`，把当前系统改名为 `openwrt.old`、新系统就位，然后才写新 boot
     （窗口 W1）。W1 内断电或死机：旧内核 + 新系统。
   - `rollback`：先写旧 boot（回读校验），再交换目录（窗口 W2）。W2 内中断：旧内核 + 新系统；
     `rollback/plan.json` 还在，`boot-write` 接受分区已是计划中的旧 boot，重新执行 `--rollback` 即可完成。
6. **最终兜底**：`fusion-update` 只写 Linux 槽（计划里的分区都必须以 `_<linux_slot>` 结尾），Android 槽不动。
   内核在 rearm 之前 panic 或卡死时，LK 的 tries 与 initramfs 的计数在 N 次（默认 5）后回 Android，之后电脑端经 ADB 重装。

找到的两个缺口（与抢占无关的既有问题，本轮的更新/回退循环会走到）及修复（2026-12-03，离线验证）：

- **W1 没有自动恢复路径**。`fusion-update rollback` 和电脑端 `--rollback` 都要求 `rollback/plan.json`；
  首次更新时（设备现在就是：R2 轮次最后的回退删掉了它）不存在，两者都拒绝；对同一版本再 `apply` 也会被拒。
- **旧回退计划失配**。若设备上留着上一次更新的 `rollback/`，W1 期间它仍描述被 `apply_one` 删掉的那一版；
  这时 `--rollback` 的检查全部通过（plan.json 与 `openwrt.old` 都在，分区内容等于旧计划的 new），
  结果是两版之前的 boot 配上一版的系统。
- **修复**（细节见 [FUSION-UPDATE.zh-CN.md](FUSION-UPDATE.zh-CN.md) 的“中途停止与回退的配对”）：计划记下备份 boot
  所属系统的 `release.json` 摘要；交换目录之前删掉旧的 `rollback/`；`rollback` 在没有 `rollback/` 时用这次更新暂存的
  `boot/`，并且只把备份写在它所属的系统下；在这种状态上再 `apply` 会被拒绝。网页和电脑端 `--rollback` 认两种计划。
  `tests/test_fusion_update.py` 用 `kill -KILL` 在写 boot 前后杀掉更新来模拟断电；新测试在原代码上全部失败，
  在修复后通过。这次修复本身也要在实机轮次中验证：A、B 的每次 `--update`/`--rollback` 都走新的更新器
  （便携入口会把包里的更新器上传到设备）。
- 不带新更新器的设备（例如只从网页用旧版 `fusion-update` 更新）仍有上述缺口；人工恢复：经 USB SSH 换回目录
  （`cd /mnt/mu300-disk && mv openwrt openwrt.failed && mv openwrt.old openwrt`，旧 boot 还在分区上，重启），或电脑端重装。
- 电脑端“修复启动”（`installer/backend/boot_recovery.py`）只比对模块 vermagic 的第一段（版本号）。Fusion 格式 3
  包带 `boot_payload`，修复启动会直接拒绝并要求“重装”，所以 Fusion 路径用不到这个比对；旧格式包仍有此风险。
- rearm 之后才崩溃的内核（例如负载下 oops：`panic_on_oops=1`、`softlockup_panic=1` 会重启）每次启动都先被记为成功，
  形成循环而不会自动回 Android。救法：在下次崩溃前经 USB 执行
  `/opt/mu300/bin/mu300-next-boot android && reboot`（或 `--rollback`），或在启动早期（rearm 之前）连续断电 N 次。
  USB 本身在新内核下失效时，改用 Wi‑Fi 上的 SSH（同一 LAN 192.168.77.1）或同样的断电办法。

## 实机测试计划（下一次合批的 U30 Air 轮次，需用户批准）

前提：设备当前为 R2 `fusion-1.1.0`（PREEMPT_NONE）；数据卡是 SIM2（`/opt/mu300/bin/mu300-data-sim get` 应为 1，
重装后用 `mu300-data-sim apply 1` 改回，更新会保留）。A、B 两个测试包按正常 Fusion 流程构建，版本号高于 1.1.0
（参照之前的 1.1.1-test），由用户签名；用便携入口 `--update` 安装（保留设置，留下上一版 boot 和 `openwrt.old`），
用便携入口 `--rollback` 回退。不用 fastboot，不改 NV/IMEI。电脑经设备上网：拔 USB 或数据断开时电脑也断网，
SSH 改走 Wi‑Fi。

顺序：救援准备 → R2 基线（第 1–8 项）→ `--update` A，测第 1–9 项 → `--rollback`（第 10 项）→ `--update` B，
测第 1–8 项 → `--rollback` 或按用户决定保留。每次更新都从 R2 开始，A、B 都直接与 R2 比较；每次 `--update`/`--rollback`
也顺带在实机上验证新的更新器（中途断电的恢复路径只做了离线测试，不在实机上故意断电）。
吞吐和延迟每项 3 次取中位数；R2 基线的第 2、3 项做两遍，两遍之差作为噪声范围。

工具准备（电脑端，WSL）：

```sh
podman run --rm --security-opt label=disable -v "$PWD/tests":/src:ro -v <临时目录>:/out mu300-mainline-build \
  aarch64-linux-gnu-gcc -static -O2 -pthread -Wall -Wextra -Werror -o /out/sched-jitter /src/sched_jitter_probe.c
ssh root@192.168.77.1 'cat > /tmp/sched-jitter && chmod 755 /tmp/sched-jitter' < <临时目录>/sched-jitter
ssh root@192.168.77.1 'cat > /tmp/dmesg_anomaly_scan.sh' < tests/dmesg_anomaly_scan.sh
```

`/tmp` 是内存文件系统，每次重启（包括更新、回退后）都要重新复制。结果用 `ssh … cat` 取回电脑保存。

0. **救援准备（改动前）**：确认电脑经 USB `ssh root@192.168.77.1` 可用，并准备好静态地址（192.168.77.10/24）以防 DHCP 不来；
   `mu300-next-boot attempts` 和 `mu300-next-boot status` 记下允许失败的次数（默认 5）和当前计数；`ls /mnt/mu300-disk/.fusion-update /mnt/mu300-disk` 记下有无
   `rollback/` 和 `openwrt.old`；Android 能正常启动，R2 通用包和安装器在手边（ADB 重装路径）；电量 50% 以上，
   更新和回退期间不拔 USB 供电。
1. **识别与内核日志**
   - `uname -v`（A：`SMP PREEMPT_DYNAMIC`）；`cat /sys/kernel/debug/sched/preempt`（A：`none voluntary full (lazy)`，
     R2 和 B 无此文件）；`dmesg | grep -i 'dynamic preempt'`；`zcat /proc/config.gz | grep -E '^CONFIG_(PREEMPT|TREE_RCU)'`。
   - 模块：`lsmod | wc -l` 与基线相同。
   - 日志扫描：启动 5 分钟后、每段负载后、持续运行后各一次。R2 上保存为基线
     （`sh /tmp/dmesg_anomaly_scan.sh > /tmp/scan-r2-<阶段>.txt`），新内核上
     `sh /tmp/dmesg_anomaly_scan.sh --against /tmp/scan-r2-<阶段>.txt`。若有意外重启，先看
     `/sys/fs/pstore/`，把其中的文件也交给扫描脚本。
2. **吞吐**
   - 蜂窝转发：电脑 `curl.exe -o NUL -s -w "%{speed_download}\n" <固定的大文件 URL>`，同一 URL、相近时段，记录用掉的流量。
   - USB 网络：设备 `head -c 268435456 /dev/zero > /tmp/fusion-zero.bin; ln -s /tmp/fusion-zero.bin /www/fusion-zero.bin`，
     电脑 `curl.exe -o NUL -s -w "%{speed_download}\n" http://192.168.77.1/fusion-zero.bin`；测完删除这两个文件。
   - Wi‑Fi：热点客户端下载同一文件，记录 `iwinfo` 的频段和信道。
   - 不装 iperf3（需要下载软件包，另经用户同意才用）。
3. **负载下的延迟**：三种状态各 60 秒——空闲；蜂窝下载中；蜂窝下载加本机内核负载
   （`while :; do dd if=/dev/zero of=/tmp/fusion-load bs=1M count=256 2>/dev/null; sync; rm -f /tmp/fusion-load; done &`
   再加 `while :; do find / -xdev >/dev/null 2>&1; done &`，测完 `kill`）。每种状态：
   - 调度抖动：`/tmp/sched-jitter -d 60 -l <内核>-<状态>-other`；空闲和内核负载两种状态再跑 `-p 40`（SCHED_FIFO）。
   - ping：设备端 `ping -q -c 300 -i 0.2 <电脑的 LAN 地址>` 和 `<运营商侧可达地址>`，电脑同时 `ping -n 120 192.168.77.1`。
   - 每段前后读 `/proc/pressure/cpu`。
4. **调制解调器 AT 与数据（SIM2）**
   - 只用现有的 `mu300-at`（经 mu300-atd，不新增 AT 读者，不动 NR0 和各通道归属）：
     `mu300-at 'AT+CSQ'`、`'AT+CEREG?'`、`'AT+C5GREG?'`、`'AT+CGPADDR'` 均 OK。
   - `ubus call network.interface.wan status` 为 up 且有 IPv4/IPv6；IPv4/IPv6 外网 `ping -c 5`
     （选该运营商可达的地址，1.1.1.1 曾经不可达）。
   - 重连：`ifdown wan; ifup wan`，记录恢复上网的时间，与基线比较。
5. **USB**：两个插头方向各插一次，电脑拿到 192.168.77.x；`/opt/mu300/bin/mu300-usb` 显示的角色与基线相同；拔插后 USB 网络恢复。
6. **Wi‑Fi**：热点按 R2 的设置启动（5 GHz），`iwinfo` 正常，客户端能连接和下载，`dmesg` 没有 `CMD_START_AP` 失败。
7. **电源与充电**
   - 拔掉 USB 供电，经 Wi‑Fi SSH，空闲 10 分钟，每分钟记
     `/sys/class/power_supply/battery/{status,capacity,current_now,voltage_now}`，比较平均放电功率；
     前后各记一次 `/sys/devices/system/cpu/cpu*/cpuidle/state*/time` 的差值。B 与 R2 的这一项是 RCU 问题的直接证据。
   - 插回：`status` 变为 Charging，电池页面的功率为正。
8. **持续运行**：第 2 项的蜂窝下载循环、第 3 项的本机负载、设备端 ping 和 `sched-jitter -d 1800` 同时运行至少 5 分钟
   （建议 30 分钟）。之后 `uptime` 没有重启，`/opt/mu300/bin/mu300-next-boot status` 的启动计数没有增加，
   日志扫描没有 NEW，`free` 正常，`/sys/class/thermal/thermal_zone*/temp` 与基线相近。
9. **运行时模式对比（只在 A 上）**：`echo full > /sys/kernel/debug/sched/preempt`，重复第 3 项的抖动与 ping 一次；
   再 `echo none`，重复一次；最后 `echo lazy`。重启后确认回到 `(lazy)`。这些模式都在同一个 PREEMPT_DYNAMIC 内核上，
   `none` 不等于 R2。
10. **回退**：便携入口 `--rollback` 回 R2。`uname -v` 不含 PREEMPT，`/sys/kernel/debug/sched/preempt` 不存在，
    日志扫描对 R2 基线没有 NEW（尤其没有 module-vermagic），第 1、4、5、6 项的快速检查与基线相同，
    设置（主机名、数据卡 SIM2、热点）保持。

判定：

- 必须满足：正常启动；每个阶段的日志扫描对 R2 基线没有 NEW（KNOWN 中的硬性类别——panic、oops、bug、
  sched-while-atomic、sleep-in-atomic、lockup、rcu-stall、module-*——作为既有缺陷记录）；任何 NEW 都按新内核的缺陷记录
  签名和 dmesg 片段，查明前不采用，不靠换回抢占模型来掩盖；AT、数据、USB、Wi‑Fi、充电与基线相同；
  持续运行没有重启或回落到 Android；回退成功。
- 吞吐中位数比基线低 5% 以上算回归，要记录。
- 抖动：按状态比较汇总行和两组 CPU 的 p99、p99.9、max、over_4ms。预期（未验证）是内核负载下 FIFO 的 max 明显低于 R2；
  lazy 下普通任务在负载时可能晚到一个 tick（4 ms）。B 在空闲 SCHED_OTHER 下不得差于 R2 的噪声范围；其余结果如实记录，
  作为是否采用的依据。
- 功耗：空闲平均放电功率与基线比较，以 R2 两次测量之差为噪声，不把单次结果当结论。

## 未验证

- 全部实机行为：启动、驱动在可抢占内核下的日志、吞吐、调度抖动、功耗、充电、持续运行、回退与救援路径。
- 两种 RCU 读侧在这台设备上的实际开销差别。
- B（只开 LAZY）还没有构建。7.2 线和 UMS9632 产品没有构建或测试。
