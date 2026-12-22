# 下一版（fusion-1.3.5）的 U30 Air 上机清单

测试包：`fusion-1.3.5-batch1`，从 ff684e69 构建。以下各项都只做过离线检查。结果记到 [G5-REGRESSION.zh-CN.md](G5-REGRESSION.zh-CN.md)。

测试机是 eMMC 的 U30 Air。没有 UFS、M3、F50、V50 和 Pro 真机，相关改动仍只有离线验证。

## 第一部分：从 1.3.4 升级，保留设置

升级前先记录：`/etc/config` 各文件的校验值、`sen id` 温度校准日志、充电状态、内核日志。

1. 升级能完成并自动重启，`/etc/config` 不变（发布说明列出的除外）。
2. `uname -r` 是 6.18.70，内核日志没有 WARNING、Oops，Wi-Fi、蓝牙、基带模块都加载。
3. 冷启动 5 次：每次基带、热点、USB 网络都起来，根文件系统可写。
4. 网络：`ping`、`ping -6`、`traceroute`；转发加速开着时上下行测速；`ping -6 -s 3000`；飞行模式开关后 IPv6 恢复；局域网设备拿到全部 IPv6 DNS。
5. USB：Windows 上 NCM 和 RNDIS 各一次；插着线开机；`ip link set usb0 down` 再 `up`，电脑能掉线再恢复。
6. USB 主机模式来回切换 5 次，之后 USB 网络正常。
7. 热点：WPA2 和 WPA3 各连一次；WPA3 设备关掉 Wi-Fi 再连；改密码后用新密码能连；连着放过一次组密钥更新后仍能收到广播。
8. 自动休眠唤醒几次，热点和指示灯恢复。
9. `wifi-client`：保存的网络开机自动加入；路由器重启后重连；名字或密码不合法时直接拒绝，热点不受影响。密码由用户输入。
10. 热点上连着设备时扫描附近热点（LuCI 和 `iwinfo wlan0 scan` 各一次）：有结果，设备不断网。
11. 发送压力：大流量上传几分钟，`tx_push_failures` 增加时流量不停。
12. 用户自己装的软件包升级后还在，服务已启动；`stat /sys/…/sipa_dele_reset` 的属主是 radio。
13. 回退到 1.3.4 再升级一次。

## 第二部分：充电（只读，正常使用时顺带看）

按 [U30AIR-BATTERY-TEMP-20261222.zh-CN.md](U30AIR-BATTERY-TEMP-20261222.zh-CN.md) 的“下次上机”和“修法”末尾两份清单。**不人为加热或冷却电池。** 重点：

1. 常温插上后约 1 秒内到 `up to 3000 mA`，电流和 1.3.4 一样。
2. 暂停、限充、充满一次、OTG、PD 照常，充满后显示“已充满”。
3. 弱电源（电脑 USB 口）插着放几小时，REG08 和温度检查一直正常。

## 第三部分：全新安装（清空 OpenWrt 分区）

放在最后做，会清掉这台设备上的 OpenWrt 设置。

1. 用安装器全新安装，装完开机。
2. `uci get dhcp.lan.dhcpv4` 是 `server`；USB（NCM、RNDIS）和热点的设备都拿到 192.168.77.x。
3. `/etc/uci-defaults` 已清空；主题是 Aurora，列表里有 Bootstrap；`uci get uhttpd.main.ubus_prefix` 是 `/ubus`；HTTPS 能打开，密钥是 P-384。
4. 再装一次，首次开机约 5 秒和 10 秒时各断一次电（长按电源键），下次开机 DHCP、主机名、时区都正常。
5. 数据卡切回 SIM2。
