# Wi-Fi 自动休眠

来源：kanoqwq/mu300-linux `177081c6`（功能），`2160662c`（取消后新建定时器），`aedb8e6c`（合并重复唤醒事件）。后台和网页代码照搬 kano 的最新版本，只改了适用机型的判断（见下）。kano 的完整设计和回归记录见他的 `docs/WIFI-AUTO-SLEEP.zh-CN.md`。

## 行为

- 电池供电、热点上没有任何关联的客户端、并且到了设定时间，就暂停热点（`network.wireless down`，不改 `wireless.disabled`）。统计的是关联客户端，不是流量。
- 接外部电源时不休眠；插电会唤醒本服务关掉的热点。OTG 对外供电不算外部电源。
- 有客户端、客户端数量未知、netifd 正在应用配置、启用了 Wi-Fi 中继时，都不休眠。
- 唤醒：U30 Air 上任意实体按键（短按或长按）都会唤醒，按键原有的动作不变。只有 Wi-Fi 键长按和“开关 Wi-Fi”自定义动作把休眠中的热点当作关：`mu300-sysd` 在发唤醒之前读本服务的记录 `/run/unisoc-wifi-sleep/sleep.json`，所以按下去是打开热点，不会把它存成关闭（见 [按键动作](BUTTON-ACTIONS.zh-CN.md)）。改这个记录的路径或字段时要同时改 `mu300-sysd` 的 `wifi_asleep()`。
- 只恢复本服务自己关掉的热点；手动关闭的热点、SSID、密码、信道都不动。
- 网页入口：设备管理 → Wi-Fi 自动休眠。可选 5、10、30 分钟，1、2 小时，或不休眠。

## Fusion 的取舍

- **默认 10 分钟**（用户 2026-12-10 决定），新装和系统更新都生效：保留下来的旧配置里没有这一项时，后台也按 10 分钟处理。
- **只在 U30 Air 上启用**。按键唤醒靠 `mu300-sysd`：在有 `charger_policy_service` 设备树节点的 U30 Air 上，每次实体按键都发 `unisoc.wifi-wake`。
  - U30 Pro 的唤醒来自它的屏幕（`u30pro.panel.request`）。Fusion 的屏幕程序按键时会发唤醒，但还缺三样：亮屏和解锁时的唤醒（kano u30pro_openwrt `626f1aa9`）、把唤醒前的休眠状态带给按键动作（`8e816a76`，否则在休眠中按“开关 Wi-Fi”会把热点存成关闭），以及 M3 Pro 的按键。补齐之前后台在 `u30pro` 平台上报告不支持，Pro 的服务清单里也没有它；屏幕的 Wi-Fi 页只在后台支持时才显示“自动休眠”这一行。
  - F50、V50、F50 Pro 没有电池，不启用。
- **不带 kano 的 `uci-defaults/98-unisoc-wifi-sleep`**：Fusion 镜像本身带有 `S97`/`K01` 启动链接，系统更新时由新镜像带来；那个脚本还会在共用这个插件的 Pro 镜像上启用服务。单独安装插件包时由 Makefile 的 postinst 启用。
- E5 用的 evdev 按键读取模块（`wifi-sleep-input.uc`）留在共享代码里；Fusion 的 `keys` 文件写的是 `events`，不会启用它。

## 测试

`tests/test_wifi_sleep.py`：

- kano 的 7 个场景在隔离的 OpenWrt 容器里运行真实的 ucode 后台、私有 ubusd 和 uloop 定时器，`openwrt/tests/wifi-sleep-fixture.uc` 模拟 netifd 和 hostapd：空闲期限、客户端、手动关闭、后台重启、真实定时器到期、插电、故障与并发、成批唤醒事件。1500 轮的压力测试要设 `MU300_WIFI_SLEEP_STRESS` 才跑。
- 机型判断：只有带电池的 U30 Air 支持。
- 交付：镜像和插件包的启动链接、10 分钟默认值、RPC、页面、权限、按键唤醒挂钩。

以上都是离线测试。下一轮 U30 Air 实测要看：无人连接 10 分钟后热点关闭、按键唤醒、插电唤醒和插电不休眠、手动关闭的热点不被打开，以及休眠时的功耗。
