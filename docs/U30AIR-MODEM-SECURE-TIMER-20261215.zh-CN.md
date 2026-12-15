# U30 Air 重启后基带不启动：CPU0 断电丢掉安全区的定时器（2026-12-15）

## 现象

`fusion-1.3.2` 的 U30 Air 重启后没有移动网络，AT 没有应答，`mu300-data-sim get` 给出 `"actual_sim":null`。
`/sys/kernel/debug/modem/modem` 的 `run_state` 一直是 0。原地重启 `mu300-vendor` 无效：旧进程持有的加载锁没有释放，
新进程停在 `modem_cmd_lock`。重启设备约有一半的次数照旧。装好后的第一次开机（12-13）是正常的，所以上一轮没有发现。

## 证据

都取自同一台 U30 Air（内核 6.18.67，`fusion-1.3.2`），正常和失败的开机用的是同样的分区和启动参数。

1. 厂商的 `modem_control` 把 CP、CH、PM 全部读入，安全区（Trusty 的 `kernelbootcp`）验签通过，最后一行日志是
   `call sprdimgversion_open`。进程停在 `tipc_read_iter`，等安全区答复。
2. 走到这一步是因为 Linux 槽的防回滚版本记录（RPMB 块 16380）全是 0，镜像的是 3，安全区想补写。Android 槽的记录
   （块 16382）已经是 3。从没在 b 槽启动过 Android 的机器大概都是这样（推测，只看过这一台）。
3. 反汇编 `trustos_b` 里的 `kernelbootcp`：`sprdimgversion_open` 异步连接 `com.spreadtrum.sprdimgversion`，然后
   `wait(handle, …, 1000)`。这个端口要等 Android 的存储代理连上才会建立，Linux 下没有代理，所以正常结果是 1 秒后
   超时、打印 `sprdimgversion_open error: -13`，接着照常 `SEC_KBC_START_CP`。版本记录没有写入，不影响启动。
4. 正常的开机正是这样：`sprdimgversion_open` 在 5.2449 s，`error: -13` 在 6.2451 s，`modem run = 1!` 在 6.3957 s。
   失败的开机里这个 1 秒的定时器一直没有触发。
5. 内核跟踪（`power:cpu_idle`，开机 2.7–25 s）连续记录 6 次开机，脚本都是旧的。安全区每次都在 CPU0 上开始等待。成败只取决于
   CPU0 有没有在这 1 秒里断电：

   | 开机 | 开始等待 | CPU0 断电 | 结果 |
   |---|---|---|---|
   | 1 | 4.9240 s | 等待中，7 次，+0.103 s 起 | 基带没有启动 |
   | 2（保持 `/dev/cpu_dma_latency` 为 0） | 5.2449 s | 没有 | 1.0002 s 后超时，基带启动 |
   | 3 | 5.0692 s | 等待之前，9 次，4.186 s 起 | 1.0002 s 后超时，基带启动 |
   | 4（保持 `/dev/cpu_dma_latency` 为 0） | 4.9920 s | 等待中，4 次，+0.154 s | 基带没有启动 |
   | 5 | 4.9719 s | 等待中，8 次，+0.070 s 起 | 基带没有启动 |
   | 6（保持 `/dev/cpu_dma_latency` 为 0） | 5.0777 s | 等待之前，2 次，4.630 s 起 | 1.0000 s 后超时，基带启动 |

   断电都集中在约 2 毫秒里，先 `core-sleep`，再 `cluster-pd`，其他核心在 12 秒前没有断过电。第 4 次说明“禁止深睡”的延迟请求
   挡不住它。

## 原因

那 2 毫秒是 `mu300-lowlatency` 造成的。它在开机约 5 秒时（`S12mu300-hw`）按 state0、state1、state2 的顺序逐个禁用 CPU0
的休眠状态。WFI（state0）先被禁用，这时只剩断电的状态可选。

移植的 Trusty 驱动知道断电会丢掉安全区的定时器，所以每次调用安全区后的 10 秒里保持一个“CPU 延迟为 0”的请求，让内核只用
WFI。但 `menu` 调度器只在 WFI 可用时才遵守这个请求：`menu_select()` 的判断是
`!dev->states_usage[0].disable && latency_req == 0`。WFI 被禁用后，它返回第一个没有禁用的状态，也就是断电的状态。

原厂不受影响，有两个原因：

- 原厂 `init.md.rc` 写的顺序相同，但时机是 `sys.boot_completed=1`，基带早已加载完
  （见 [CPU idle 对照](U30AIR-WIFI-IDLE-20261019.zh-CN.md)）。
- 原厂内核在核心断电前用 `SMC_FC_CPU_CAN_DOWN` 问安全区能不能关（Android 的 PSCI vendor hook）。主线内核没有这个
  hook。U30 Pro 的内核移植了它，MU300 的没有。

能不能撞上取决于这 2 毫秒是否落在那 1 秒里，所以同一个镜像有时正常、有时不正常。

## 修复

- `mu300-lowlatency` 改为从最深的状态开始禁用，最后才是 WFI。中途任何时刻 WFI 都可用，延迟请求一直有效。某个深层状态
  禁用失败时停下，不再禁用更浅的状态。最终结果不变，仍是三个都禁用。
- `cpu-idle.uc`（网页的“CPU0 深度休眠”）：打开开关时原来只启用两个断电状态，WFI 还是禁用的，CPU0 从此只会断电，
  直到下次重启。现在先启用 WFI 再改其他状态，关闭时从最深的开始。结果和带着已保存的选择重启后一样。

没有改内核，也没有写 RPMB。补写版本记录能绕开这次等待，但那是不可逆的防回滚写入，不做。

## 没有做的

- 没有把 `SMC_FC_CPU_CAN_DOWN` 的 hook 移植到 MU300 内核。顺序改对后，驱动的延迟请求已经覆盖基带加载；这个 hook 会让每次
  断电前多一次安全调用，要单独评估。
- 加载器卡住后没有自动恢复，只能重启设备。
- F50、V50 用同一个脚本，原因相同，但没有实机验证。

## 上游

- kanoqwq/mu300-linux `minikano-openwrt-feats`（aedb8e6c）的 `mu300-lowlatency` 和 `cpu-idle.uc` 与我们的旧版相同，默认
  执行，有同样的问题。
- dikeckaan/mu300-linux（c488e1b5）的 `mu300-cpu` 按同样的顺序写，但默认关闭；打开 `LOWLATENCY` 后才会
  碰到（代码阅读得出，未实测）。

## 测试

- `tests/test_cpu_idle_order.py` 用 inotify 记录真实脚本的写入顺序，要求任何时刻都不出现“WFI 已禁用、断电状态还可用”，
  覆盖 `mu300-lowlatency`（各种 shell、部分已禁用、没有 cpuidle、写入被拒）和 `cpu-idle.uc`。旧代码有 8 处失败。
- `tests/test_cpu_idle.py` 按新的结果更新：打开开关后 WFI 也启用。

## 实机结果

同一台 U30 Air，同一个临时脚本自动重启并记录跟踪：

| 脚本 | 系统 | 开机次数 | 基带启动 | 2.7–12 s 内的核心断电 |
|---|---|---|---|---|
| 旧 | fusion-1.3.2 | 6 | 3 | 5 次开机里出现，都在 CPU0 |
| 新（替换上去的两个文件） | fusion-1.3.2 | 8 | 8 | 没有 |

新脚本的 8 次里，安全区的等待都按时结束（0.9997–1.0032 s），SIM2 数据都连上。在这之前还有两次旧脚本的开机没有记录
跟踪，基带也都没有启动。升级到 fusion-1.3.3-batch1 并换上新脚本后重启一次，正常。
