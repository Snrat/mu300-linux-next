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

多出的 4 项是新的 `tests/test_kernel_preemption.py`：片段只选 lazy、显式去掉 NONE、开 DYNAMIC；原厂参考配置为 PREEMPT；
用 build.sh 自己的核对循环确认片段能通过，而 Kconfig 退回默认模型时报 `NOT DISABLED: CONFIG_PREEMPT_NONE` 并停止。
读取片段的 `test_container_support`、`test_call_audio_removed`、`test_cpu_voltage`、`test_v50_sim` 以及
`test_build_release`、`test_boot_image`、`test_fusion_update`、`test_fusion_bundle`、`test_kernel_patch_reuse` 均通过。
两边相同的 4 项失败是本机环境问题（`test_cellular_route_metric`、`test_forward_profiles`、`test_charge_control` 的容器/镜像前提，
`test_desktop_installer` 的主机密钥缓存用例），与本改动无关。`platforms/ums9632` 没有改动，Pro 测试和 Pro 发布检查没有运行。
在 Windows 主机上，`BuildCheck` 和现有的 `test_kernel_patch_reuse` 一样经 Git Bash 运行时失败（主机环境，与改动无关）；
CI 的 Windows 作业只跑 `test_boot_image`。

## 实机测试计划（下一次合批的 U30 Air 轮次，需用户批准）

前提：设备当前为 R2 `fusion-1.1.0`（PREEMPT_NONE）；数据卡是 SIM2（`/opt/mu300/bin/mu300-data-sim get` 应为 1，
重装后用 `mu300-data-sim apply 1` 改回，更新会保留）。测试包由含本提交的分支按正常 Fusion 流程构建，
版本号高于 1.1.0（参照之前的 1.1.1-test），由用户签名；用便携入口 `--update` 安装（保留设置，
留下上一版 boot 和 `openwrt.old`），回退用便携入口 `--rollback`。不用 fastboot，不改 NV/IMEI。
电脑经设备上网：拔 USB 或数据断开时电脑也断网，SSH 改走 Wi‑Fi。

每一项先在 R2 上测（基线），装新内核后用相同步骤再测；吞吐和延迟每项 3 次，记中位数。设备端命令经 SSH 执行。

1. **识别与内核日志**
   - `uname -v`（新：`SMP PREEMPT_DYNAMIC`）；`cat /sys/kernel/debug/sched/preempt`（新：`none voluntary full (lazy)`，R2 无此文件）；
     `dmesg | grep -i 'dynamic preempt'`（`Dynamic Preempt: lazy`）；`zcat /proc/config.gz | grep '^CONFIG_PREEMPT'`。
   - 模块：`dmesg | grep -iE 'version magic|disagrees|unknown symbol'` 为空，`lsmod | wc -l` 与基线相同。
   - 日志计数（启动后、每段负载后各一次）：
     `dmesg | grep -cE 'BUG:|WARNING:|Oops|scheduling while atomic|rcu.*stall|soft lockup|hung_task|blocked for more than'`。
     可抢占内核会计数 preempt_count，持自旋锁时调度会报 `scheduling while atomic`。若出现，是驱动的真实缺陷：
     记录模块和调用栈，不用改回抢占模型来掩盖。
2. **吞吐**
   - 蜂窝转发：电脑 `curl.exe -o NUL -s -w "%{speed_download}\n" <固定的大文件 URL>`，同一 URL、相近时段，记录用掉的流量。
   - USB 网络：设备 `head -c 268435456 /dev/zero > /tmp/fusion-zero.bin; ln -s /tmp/fusion-zero.bin /www/fusion-zero.bin`，
     电脑 `curl.exe -o NUL -s -w "%{speed_download}\n" http://192.168.77.1/fusion-zero.bin`；测完删除这两个文件。
   - Wi‑Fi：热点客户端下载同一文件，记录 `iwinfo` 的频段和信道。
   - 不装 iperf3（需要下载软件包，另经用户同意才用）。
3. **负载下的延迟**
   - 设备端 `ping -q -c 300 -i 0.2 <电脑的 LAN 地址>` 和 `ping -q -c 300 -i 0.2 <运营商侧可达地址>`，
     分三种状态：空闲；蜂窝下载中；蜂窝下载加本机内核负载
     （`while :; do dd if=/dev/zero of=/tmp/fusion-load bs=1M count=256 2>/dev/null; sync; rm -f /tmp/fusion-load; done &`
     再加 `while :; do find / -xdev >/dev/null 2>&1; done &`，测完 `kill`）。记录 min/avg/max 和丢包；
     电脑同时 `ping -n 120 192.168.77.1`。每段前后读 `/proc/pressure/cpu`。
   - ping 主要反映网络和 softirq 路径；抢占模型影响的是内核长路径里任务的唤醒。要直接的调度延迟数字，
     需要另写 cyclictest 式探针（本轮没有做；内核没有 timerlat/osnoise tracer）。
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
     前后各记一次 `/sys/devices/system/cpu/cpu*/cpuidle/state*/time` 的差值。
   - 插回：`status` 变为 Charging，电池页面的功率为正。
8. **持续运行**：第 2 项的蜂窝下载循环、第 3 项的本机负载和设备端 ping 同时运行至少 5 分钟（建议 30 分钟）。
   之后 `uptime` 没有重启，`/opt/mu300/bin/mu300-next-boot status` 的启动计数没有增加，第 1 项的日志计数不变，
   `free` 正常，`/sys/class/thermal/thermal_zone*/temp` 与基线相近。
9. **运行时模式对比（只在新内核上）**：`echo full > /sys/kernel/debug/sched/preempt`，重复第 2、3 项各一次；
   再 `echo none`，重复一次；最后 `echo lazy`。重启后确认回到 `(lazy)`。这些模式都在同一个 PREEMPT_DYNAMIC 内核上，
   `none` 不等于 R2。
10. **回退**：便携入口 `--rollback` 回 R2。`uname -v` 不含 PREEMPT，`/sys/kernel/debug/sched/preempt` 不存在，
    `dmesg` 没有 vermagic 错误，第 1、4、5、6 项的快速检查与基线相同，设置（主机名、数据卡 SIM2、热点）保持。
    决定保留新内核时再 `--update` 一次。

判定：

- 必须满足：正常启动；第 1 项没有新增日志类别（或已作为驱动缺陷记录）；AT、数据、USB、Wi‑Fi、充电与基线相同；
  持续运行没有重启或回落到 Android；回退成功。
- 吞吐中位数比基线低 5% 以上算回归，要记录。延迟、功耗与基线比较，并以两次基线之间的差作为噪声，
  不把单次结果当结论。

## 未验证

- 全部实机行为：启动、驱动在可抢占内核下的日志、吞吐、延迟、功耗、充电、持续运行、回退。
- 7.2 线和 UMS9632 产品没有构建或测试。
- 只开 LAZY、不开 DYNAMIC 的变体没有构建（它的 `PREEMPT_RCU=n`）。
