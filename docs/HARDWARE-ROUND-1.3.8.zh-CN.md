# 下一版（1.3.7 之后）的上机清单

还没有测试包。下面的改动只做过离线测试。

## 关蓝牙时交还芯片供电

改了什么见 [BLUETOOTH-GATEWAY](BLUETOOTH-GATEWAY.zh-CN.md)。三个内核模块也改了（`wcn_bsp`、`sprd_wlan_combo`、`sprdbt_tty`），所以要用测试包，不要只放网页后台的文件：旧的 `sprdbt_tty` 关串口时会释放芯片可能还在写的内存。测试机是 U30 Air，经 USB 连接（要关热点）。

1. **热点一直开着，蓝牙开、关各五次**（最重要）：手机连着热点，一直有流量。每次都能打开，能扫描到设备，流量不断。做完看日志：`dmesg` 里没有 `WCN in card dump`、`resetting the WCN`，`logread` 里没有 `mu300-wcn: reopening`（芯片出错后会自动恢复，光看结果发现不了）。这时芯片没有断电，`mu300-bt-init` 要对一个已经初始化过的蓝牙核心再做一遍，以前从来没有这种情况。如果第二次打不开，关闭前要先发原厂 E5 那条停用命令（HCI `0xFCA1`，参数 `00 00 00`），再测。
2. 热点关着，关蓝牙：内核日志有 `marlin power off!`。再开热点，能连上、有数据。做五轮。
3. 热点关着，开蓝牙、关、再开，最后开热点：蓝牙和热点都正常。做五轮，日志同第 1 项。
4. 下载中关热点（蓝牙开着），关蓝牙、开蓝牙、开热点：停下流量后 `mu300_tx_fc_stats` 里 `held=0 waiting=0`，速度和之前一样。
5. 热点关着、蓝牙开着时复位芯片（`echo rebootwcn > /proc/mdbg/at_cmd`）：蓝牙恢复，没有 Oops，之后开热点正常。
6. 打开蓝牙的过程中按关闭：网页提示“开启过程结束后会自动关闭”，几秒后显示关闭，再打开正常。
7. 连着一部手机时关蓝牙：手机显示断开；再打开，已配对的设备重新列出，能连回。
8. 关闭按钮从按下到显示“已关闭”用多久；热点开着和关着各量一次。网页的等待上限是 20 秒。
9. 待机电流：热点休眠时，蓝牙用过再关掉，和本次开机没用过蓝牙的各量半小时。旧系统用过蓝牙后的电流没有量过，能顺带量就量。
10. 按下开启后一秒内执行 `/etc/init.d/unisoc-bluetooth restart`，做五次：之后状态是开或关都可以，但再开、再关都正常，日志同第 1 项。（离线已确认：在镜像里杀掉启动脚本后，下一次调用会等它的子进程结束。）

没有 Pro 真机。Pro 上还要看：上面 1、2、3、6 项；热点和蓝牙都关掉时日志有 `power state change to 0`；Wi-Fi 固件卡死后，两个都关掉再打开热点能恢复。

## Wi-Fi：热点上有客户端时不从热点接口扫描

`sprd_wlan_combo` 也改了这一处，同样要用测试包。U30 Air，手机或电脑连着热点，持续 `ping`。

1. 运行 `iw dev wlan0 scan`，连做十次：每次立刻返回 `Resource busy (-16)`，`ping` 不断，客户端不用重连。内核日志有 `no scan from the access point while it has clients`，没有 `CMD_SCAN`。
2. 网页“网络 > 无线”的扫描和信道分析照常列出附近网络，客户端不断线（走的是 P2P 设备，和 1.3.5 起一样）。
3. 没有客户端时热点能正常开关；2.4 GHz、40 MHz 并且在无线设置里取消“强制 40MHz 模式”（`noscan=0`）时，热点也能启动，关热点前有客户端、复位芯片（`echo rebootwcn > /proc/mdbg/at_cmd`）各试一次。启动期间 `dmesg` 里没有新的 `no scan from the access point while it has clients`（看时间，第 1 项也会写这一行），`logread` 里没有 `Failed to request a scan of neighboring BSSes`，`wlan0` 还在 `br-lan` 里。不要只看是不是 40 MHz：附近有别的网络时，退回 20 MHz 是正常的。
4. 手机连着热点息屏半小时后唤醒：能上网。看 `dmesg`：`tx_addba failed` 只在第 1、2、4、8……次被拒时各写一行（末尾有 `times=`）。丢帧每批只写一行 `tx timeout drop num:…`；出现 `num` 大于 0 的，记下整行，并隔 10 秒读两次 `mu300_tx_fc_stats`。

## 无线客户端：64 位十六进制密钥

在网页“网络 > 无线”里加入一个网络，密钥填 `wpa_passphrase` 算出的 64 位十六进制数：能连上。以前一直连不上。U30 Air 和 Pro 都改了。

## 顺带量一次（有时间再做）

WPA2/WPA3 混合加密的速度：有人在 F50 上量到，PMF 为“可选”时聚合一直协商不成，四线程下载 110 Mbps，WPA2 是 604 Mbps（kanoqwq/mu300-linux#25）。U30 Air 上各用 `iperf3` 量一次，并看混合模式下只支持 WPA2 的客户端能不能加入、`tx_addba failed` 的 `reason` 是几。
