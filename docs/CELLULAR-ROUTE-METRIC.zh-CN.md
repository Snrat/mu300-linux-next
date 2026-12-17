# 蜂窝默认路由继承接口策略

2026-11-20 核对 MU300 与 Pro 的公共 mu300cell 协议，确认两个入口都额外
执行了 `ip -4 route replace default dev "$ifname"`：初次拨号及 PDP 地址更新。
未指定 metric 时产生跃点为 0 的路由，会覆盖 netifd 按用户配置安装的默认路由。

历史提交 `cd4fb28ba532a22d8c41fa5c9ac003ca2a98d169`（2026-10-01）为解决
netifd 删除蜂窝地址、看门狗约每 60 秒重拨而引入 address-external 和手工路由。
手工路由有明确的修复目的，但注释误把 address-external 当成所有地址及路由
均为外部所有。OpenWrt 25.12.5 的 netifd `2026.02.26~cbb83a18` 实际只对
地址应用这个标志；通过协议上报的路由仍继承接口 metric、路由表与 defaultroute。

修复与 Pro 一致：保留原来的地址所有权及 AT 流程，删除手工 IPv4 默认路由
增删，继续通过 proto_add_ipv4_route 上报。由 netifd 负责路由建立、更新及清理。
没有写死新的优先级，没有改变 IPv6 RA 处理，没有增加轮询或触发射频重启。
E5 使用独立的 ModemManager 路径，不移植 mu300cell 脚本。

2026-12-16 补充：内核丢了承载的最后一个 IPv4 地址时，默认路由也一起没了。监视器会把地址补回并重报，
但 netifd 认为这条路由早已装好，不会再装，默认路由要等下一次重连才回来。现在这种情况先向 netifd
撤回 IPv4（IPv6 和 DNS 不动），补回地址后再报一次，netifd 就按接口的跃点和路由表重装。第二次上报
失败时把地址再拿掉，让重试从头来。用真实 netifd 重现并验证（见下面的路由测试，现为十项场景）。

离线验证：

- `tests/test_cellular_mobility.py`：24 项通过，覆盖地址续租、AT 失败、事件合并、
  无卡等待、双卡 owner 和看门狗；新增检查默认路由仅上报 netifd。
- `tests/test_cellular_route_metric.py`：在无外网的独立容器使用真实 netifd、ubus、
  内核 dummy 网卡及 AT stub；九项场景通过：Wi-Fi 优先、Wi-Fi 跃点重载、蜂窝
  跃点重载且不重拨、地址事件保留优先级、Wi-Fi 断开回落蜂窝、用户明确 metric=0、
  禁止默认路由、自定义路由表、关闭时清理。
- 记录：`out/build-logs/20261120-115509-mu300-cellular-route-metric-regression-4179/command.log`。

这是源码和离线集成验证，没有进行实机部署或硬件验收，本次未重新打包。

## 2026-12-17：Wi-Fi 上行优先于移动数据（用户决定）

上面的修复只让 netifd 按接口的跃点装路由，没有定优先级；而镜像里的 `wan` 一直没有 `metric`，netifd 给它 0，
排在所有 Wi-Fi 上行前面：MU300 的 `wifi-client`（跃点 50）和 U30 Pro、F50 Pro 的 Wi-Fi 中继 `wwan`（出厂 40）
连上了也不走，`wifi-client` 共享给 USB 电脑的上网也就只在移动数据断开时才有用。用户决定 Wi-Fi 优先：

- `openwrt/overlay/etc/uci-defaults/90-mu300` 给 `network.wan.metric` 设 100：新装的配置一定设；保留下来的配置
  只在没有这个选项时设，用户自己设过的值（包括 0）不动。两个平台都用这一份 90-mu300（Pro 镜像的根里也有，
  在 `99-u30pro` 之前运行），Pro 出厂 `/etc/config/network` 的 `wan` 没有跃点，首次启动就得到 100，`wwan` 的 40
  不变。于是 Wi-Fi 连着时走 Wi-Fi（40、50 都小于 100），Wi-Fi 断开、路由撤掉后回落移动数据。
- 想让移动数据优先：在 LuCI“网络 → 接口 → wan → 高级设置”里把跃点设成比 Wi-Fi 小的值，更新不会改回来。
- 哪些更新带到：`fusion-update` 的全量更新——设备网页“系统更新”（下载或上传系统包）、`fusion-update apply`、
  电脑端安装器的 `--update`——带过 `/etc/config`，新系统首次启动时镜像的 uci-defaults 再运行一次（见
  [FUSION-UPDATE](FUSION-UPDATE.zh-CN.md)），90-mu300 就给没有跃点的 `wan` 补上 100；保留配置重装（安装器、
  Magisk 包）也一样。安装扩展、`apk upgrade` 不运行 uci-defaults，带不到；没更新的设备不变。`fusion-update
  rollback` 回到旧系统和它当时的配置。

测试：`tests/test_cellular_route_metric.py` 的配置改为 Pro 出厂的 `/etc/config/network` 经真实 uci 运行真实
90-mu300 之后的结果（首次启动 100、保留配置补 100、用户的 0 和 30 不动），再用真实 netifd 验证 `wwan` 40
优先、`wan` 100 回落，共十三项；`tests/test_model_name.py` 覆盖新装、保留、没有 `wan` 和用户已设跃点；
`tests/test_wifi_client_sharing.py` 在 OpenWrt 25.12.6 容器里按出厂配置（真实 90-mu300）验证 Wi-Fi 连着时
USB 电脑的流量走 Wi-Fi、断开后回到移动数据。三者在旧的 90-mu300 上都失败。都是离线验证，没有上机。
