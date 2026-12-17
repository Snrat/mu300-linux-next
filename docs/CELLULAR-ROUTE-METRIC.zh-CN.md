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
失败时把地址再拿掉，让重试从头来。用真实 netifd 重现并验证（见下面的路由测试）。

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
  不变。于是 Wi-Fi 连着时 IPv4 走 Wi-Fi（40、50 都小于 100），Wi-Fi 断开、路由撤掉后回落移动数据。只看
  `proto` 为 `mu300cell` 的 `wan`：保留的配置里 `wan` 若是用户自己的上行（比如 DHCP），不给它设跃点。
- `wan` 的跃点直接管 IPv4，IPv6 跟着 IPv4 走（2026-12-17 用户决定，目的是省流量；第三轮评审定下的做法，
  MU300 的 `wifi-client` 和 U30 Pro 的中继是同一份代码 `mu300.uplink-share`）：Wi-Fi 拿着 IPv4 默认路由时
  （按内核对一个公网地址的路由查询所到的默认路由，用户的跃点都算在里面，不发包；运营商解析服务器的主机路由
  恰好是这个地址时不算），加入的网络有 IPv6，`wlan0` 就从它的 RA 拿地址和默认路由，跃点用 `ra_defrtr_metric`
  设成 Wi-Fi 的 50（`METRIC` 取 1 到 1023：内核不收 0，也要排在承载 RA 路由的 1024 前面；加入时先排在移动数据
  后面的 8192，守护进程判定后再提前），排在移动数据的两条（承载上内核的 RA 路由 1024、`mu300cell-v6.sh` 报的
  4096）前面，USB 电脑的 IPv6 也经 Wi-Fi 出去（wan 区的 NAT66，只能上网）；没有 IPv6 时暂停 LAN 的 IPv6（odhcpd
  发路由器寿命 0 的 RA，电脑立刻删掉 IPv6 默认路由，改用经 Wi-Fi 的 IPv4），离开、断线或网络有了 IPv6 后恢复。
  LAN 没有 IPv6 前缀时（移动数据关了、只有 IPv4，或者中途断线，`ndp-learn` 把运营商的 /64 从 `br-lan` 撤掉）
  也暂停：电脑手里的默认路由已经通不了，前缀回来后恢复。前缀没了先等 10 秒（和 Wi-Fi 等 IPv6 的时间一样）
  再暂停：移动数据重拨时 `mu300cell.sh` 清掉承载的地址，下一个 RA 又把同一个 /64 带回来，不为这一下重载 fw4
  和 odhcpd（`ndp-learn` 也不因为 WAN 短暂消失就撤前缀）。这里说的前缀是默认的中继模式（`relay`，`hybrid`
  也按中继）下运营商的前缀；用户把 LAN 改成服务器/NAT6 模式（`dhcp.lan.ra=server`）时，LAN 自己的前缀（包括
  `ip6assign` 分的 ULA，fw4 的 `masq6` 把它 NAT 出去）就是它的 IPv6，没有运营商前缀也经 Wi-Fi 出去，不暂停。
  暂停时日志写明原因（Wi-Fi 没有 IPv6、LAN 没有前缀、fw4 不做 IPv6 NAT 等）。只给自己前缀用的源地址默认路由
  （Pro 中继用户自己建的 DHCPv6 伴随接口开着 `sourcefilter`）带不了 LAN 的 IPv6，不算 Wi-Fi 有 IPv6。用户让
  移动数据优先时（`wan` 跃点比 Wi-Fi 的小，或者恢复的旧备份里 `wan` 没有跃点、即 0），IPv4 和 LAN 的 IPv6 都走
  移动数据，不暂停，`wlan0` 的 IPv6 默认路由排到承载后面（8192）。
  见 FINDINGS 14b。U30 Pro 的中继同样处理，只是它的 IPv6 默认路由由 odhcp6c 按 RA 的优先级给跃点（中等优先级
  是 512），不随 `wwan` 的跃点：中继拿不到 IPv4 默认路由时（“优先蜂窝”的 `wwan` 跃点 200）把伴随接口 `wwan6`
  停掉，见 [Pro Wi-Fi 中继](../platforms/ums9632/docs/WIFI-RELAY.zh-CN.md)。
- IPv6 的“只能上网”只能拒绝那个网络公布出来的东西：`wlan0` 地址所在的前缀、它给 `wlan0` 的路由（RA 的
  on-link 前缀，内核接收 RIO 时还有 RIO 的路由：只收 /16 到 /64。那个网络用 RIO 公布的是它自己的站点，可以很大
  （家里的 /56、园区的 /48、机构的 /32 甚至更宽），都拒绝；比 /16 更宽的 `::/0`、`2000::/3`、地址注册机构的
  /12 是互联网的路由，不收，这么宽的路由也不拒绝；U30 Pro 的 odhcp6c 会装下每条 RIO 路由，拒绝时同样按 /16
  判断。MU300 的 6.18.67 原来没开 `CONFIG_IPV6_ROUTER_PREF` 和 `CONFIG_IPV6_ROUTE_INFO`，不接收 RIO；下一次构建的
  MU300 内核开了，和原厂内核、Pro 一样，要重编内核才生效）。
  同一个网站没公布的其他子网（家里 /56 里的 IoT、访客 /64）和互联网一样是公网地址，分不出来，不拒绝（也不猜
  /56、/48，会挡住无关的主机）；IPv4 有私有地址段可拒，IPv6 没有。
- 运营商的 DNS 服务器走承载，只给设备自己的查询（dnsmasq 的）：`mu300cell.sh` 和 `mu300cell-v6.sh` 给每个 IPv4
  解析服务器报一条经承载的 /32 路由（和 U30 Pro 参考固件的 `u30cell.sh` 一样），`mu300cell-v6.sh` 拿到承载 RA 的
  路由器后再给每个 IPv6 解析服务器（CGCONTRDP 给的和 `dns6_extra`）报一条经那个路由器的 /128。不然 Wi-Fi 赢了
  以后，dnsmasq 会把这些服务器的查询从酒店 Wi-Fi 发出去（只服务自家用户的解析器会拒绝或超时，私有 APN 的
  解析器地址还会落进那个网络的内网）。这些路由归 netifd 管（随快照更新，承载的 RA 路由器没了就撤，接口关掉时
  删掉），放在单独的路由表 530 里，`mu300cell.sh` 加两条策略规则（IPv4、IPv6 各一组，接口关掉时删掉）：只有
  设备自己发出的流量（`iif lo`）先查主表里比默认路由更具体的路由（`suppress_prefixlength 0`），再查 530。
  所以 LAN 电脑转发出去、发往这些地址的流量照常走默认路由（Wi-Fi 赢了就走 Wi-Fi，不再被拉到承载上；LAN 电脑
  直接用 DHCPv6 拿到的运营商 IPv6 DNS 时，查询也经 Wi-Fi 的 NAT66 出去，只服务自家用户的解析器可能拒绝，电脑
  一般还有设备自己的 DNS 可用），解析服务器地址落在加入网络的子网里时设备自己的查询也走 Wi-Fi（主表里那个
  子网的路由更具体）。以前是主表里的普通主机路由，发往这些地址的所有流量（包括 LAN 转发的）都走承载，加入
  网络里恰好用同一地址的主机经 Wi-Fi 到不了，`mu300.uplink-share` 判断上行是否拿着 IPv4 默认路由的查询
  （1.0.0.1）也会被运营商给的 1.0.0.1 截走（现在按查询所到的默认路由判断）。`wan` 的 `ip4table` 不管这张表。
- 想让移动数据优先：在 LuCI“网络 → 接口 → wan → 高级设置”里把跃点设成比 Wi-Fi 小的值，更新不会改回来。
  不能和 Wi-Fi 的相同：`wifi-client` 装默认路由用的是 `ip route replace`，跃点相同就会顶掉移动数据的那条，
  Wi-Fi 一断就一条默认路由都没有了，所以 `wifi-client` 发现另一个上行的默认路由跃点和它的一样（默认 50）时
  不加入，说明原因；改 `wan` 的跃点或 `wifi-client.conf` 的 `METRIC`。
- 已知限制：Wi-Fi 连着时，从移动数据进来的 IPv4 连接不通——端口转发、从外面 SSH 或打开 LuCI、SIM 有公网
  IPv4 时的 WireGuard 服务端。请求从 `sipa_eth0` 进来，回包按默认路由走 Wi-Fi，带着 SIM 的地址被丢掉（镜像
  没开 rp_filter）。以前 `wan` 跃点为 0 时回包走承载。加入的网络有 IPv6 时，从移动数据进来的 IPv6 连接同样不通。完整的修法是按 `wan`
  地址的源地址策略路由，目前没有做。
- 恢复设置备份（`sysupgrade -b` 做的备份用 `sysupgrade -r` 恢复）会带回备份时的 `/etc/config/network`：备份
  早于这个版本时 `wan` 又没有跃点，移动数据重新优先。恢复不会再运行 90-mu300，要到下一次全量更新，或在
  LuCI 里给 `wan` 设跃点。
- 哪些更新带到：`fusion-update` 的全量更新——设备网页“系统更新”（下载或上传系统包）、`fusion-update apply`、
  电脑端安装器的 `--update`——带过 `/etc/config`，新系统首次启动时镜像的 uci-defaults 再运行一次（见
  [FUSION-UPDATE](FUSION-UPDATE.zh-CN.md)），90-mu300 就给没有跃点的 `wan` 补上 100；保留配置重装（安装器、
  Magisk 包）也一样。安装扩展、`apk upgrade` 不运行 uci-defaults，带不到；没更新的设备不变。`fusion-update
  rollback` 回到旧系统和它当时的配置。

测试：`tests/test_cellular_route_metric.py` 的配置改为 Pro 出厂的 `/etc/config/network` 经真实 uci 运行真实
90-mu300 之后的结果（首次启动 100、保留配置补 100、用户的 0 和 30 不动、不是 `mu300cell` 的 `wan` 不设），
再用真实 netifd 验证 `wwan` 40 优先、`wan` 100 回落、运营商 DNS（不在承载子网里）在 Wi-Fi 赢了以后、以及
监视器重报之后仍走承载，IPv6 解析服务器经承载 RA 的路由器，这些路由只给设备自己（LAN 转发的走 Wi-Fi，
加入网络子网里的走 Wi-Fi），承载 RA 路由没了就撤，接口关掉时路由和规则都删掉（等 netifd 报告关掉，不用
固定的 sleep），共十八项（以测试里的 PASS 行为准）；`tests/test_cellular_route_metric.py` 还检查两个协议脚本在
git 索引里是可执行的（8287e4c01 把 `mu300cell-v6.sh` 改成了 100644，从 Linux 检出构建的 MU300 镜像里监视器
起不来，netifd 不停重拨）；`tests/test_cellular_mobility.py` 检查上报和 setup 把解析服务器的路由放进表 530、
加规则，teardown 删规则；`tests/test_uplink_share.py` 在单独的网络命名空间里用设备的 ucode 检查 1.0.0.1 被
解析服务器路由截走时仍判定 Wi-Fi 拿着 IPv4，它的 fixture 还覆盖服务器/NAT6 模式的 ULA、重拨时前缀短暂消失、
/16 到 /64 的 RIO 路由和暂停日志里的原因；`tests/test_model_name.py` 覆盖新装、保留、没有 `wan`、用户自己的
`wan` 和用户已设跃点；`tests/test_wifi_client_openwrt.py` 覆盖跃点相同时拒绝加入；
`tests/test_wifi_client_sharing.py` 在 OpenWrt 25.12.6 容器里按出厂配置（真实 90-mu300）验证 Wi-Fi 连着时
USB 电脑的流量走 Wi-Fi、断开后回到移动数据。三者在旧的 90-mu300 上都失败。都是离线验证，没有上机。
