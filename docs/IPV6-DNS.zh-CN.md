# 局域网的 IPv6 DNS

来源：dikeckaan/mu300-linux#509（tx1ee，未合并 PR，按证据评估后改写采用）。

## 问题

有的运营商在 RA 里不带 RDNSS，也不应答 DHCPv6。Fusion 的局域网原来对 RA 和 DHCPv6 都只做中继，这种情况下局域网设备能拿到公网 IPv6 地址和默认路由，却拿不到 IPv6 DNS。IPv4 DNS 不受影响，所以平时上网一般察觉不到。

2026-12-10 在 U30 Air（中国移动，SIM2）上确认：WAN 从基带拿到了 2 个 IPv6 DNS，局域网是中继模式，通过 U30 Air 上网的电脑拿到了公网 IPv6 地址，IPv6 DNS 服务器却是 0 个。

## 做法

- 基带通过 `AT+CGCONTRDP` 给出的 IPv6 DNS，`mu300cell-v6.sh` 早已读取并报给 netifd（a949f668）。现在它还会把这份列表写进局域网 DHCPv6 服务器要通告的 DNS 列表。
- 通告的是承载的全部 IPv6 DNS，按运营商给出的顺序。`pdp-address.sh` 把前两个 DNS（不分 IPv4、IPv6）放进 `dns1`/`dns2`，之后的 IPv6 DNS 放进 `dns6_extra`；1.3.4 及以前只通告 `dns6_extra`，所以一个 IPv4 DNS 加两个 IPv6 DNS 时只通告第二个 IPv6 DNS，纯 IPv6 承载或 IPv6 记录在前时一个都没有（odhcpd 改通告它自己的解析服务）。现在从这三个位置取出全部 IPv6 DNS（参照上游 #606 的 `parse_dns6`：两条记录的 DNS 都取，按顺序去重）。IPv4 DNS 不进这份列表，报给 netifd 的 DNS 不变。
- 局域网的 RA 仍然中继（地址仍是运营商 /64 里的 SLAAC 地址），DHCPv6 改为本地无状态服务器：不分配地址，不下发前缀，打开 odhcpd 自己的解析服务。
- 只有 `network.wan.dns6_publish` 指向的那一节由监控维护，而且那一节必须是 `dhcpv6 server`。
- DNS 变了才提交 `dhcp` 并重载 odhcpd。dhcp 有别人未提交的修改时不动，等下次。
- 读到的列表为空时清空，由 odhcpd 通告自己的解析服务。`peerdns=0` 时什么都不发布。
- 只有读过一次承载之后才发布：拨号时的读数，或之后任何一次完整读取。netifd 更新失败时也不发布。
- `mu300cell.sh` 声明了 `dns6_publish` 这个选项（上游 #606 的做法）：netifd 重载配置时只比较协议声明过的选项，改了它再 `/etc/init.d/network reload` 时 wan 会重新建立，监控随之读到新值。没有重载时仍需 `ifup wan`。

和上游的不同：上游的监控自己解析 IPv6 DNS；我们沿用已有的 `pdp-address.sh`，只移植发布这一部分。

## 适用范围

- 只对新装生效：`90-mu300` 首次配置时写入 `network.wan.dns6_publish='lan'`、`dhcp.lan.dhcpv6='server'`、`dhcpv6_na='0'`、`dhcpv6_pd='0'`、`dns_service='1'`。
- 系统更新保留原来的配置，不改动。已经在用的设备如果想要这个效果，可以执行：

```sh
uci set network.wan.dns6_publish='lan'
uci set dhcp.lan.dhcpv6='server'
uci set dhcp.lan.dhcpv6_na='0'
uci set dhcp.lan.dhcpv6_pd='0'
uci set dhcp.lan.dns_service='1'
uci commit network
uci commit dhcp
/etc/init.d/odhcpd reload
ifup wan
```

- 想自己维护通告的 DNS 列表，先删掉 `network.wan.dns6_publish`。
- U30 Pro、F50 Pro 共用这份首次配置和监控。

## 测试

- `tests/test_cellular_mobility.py`：DNS 变了才提交一次；一个 IPv4 DNS 加两个 IPv6 DNS、纯 IPv6、IPv6 记录在前、两种各两个时都通告全部 IPv6 DNS，纯 IPv4 时清空；`dns6_publish` 是声明过的选项；有效读数里没有 IPv6 DNS 时清空；没有打开发布、名字不合法、不是 server 模式、dhcp 有未提交的修改、`peerdns=0`、还没读过承载、netifd 更新失败时都不发布；拨号时的参数也算一次读取。
- `tests/test_model_name.py`：首次配置写入上面这些设置，保留下来的旧配置不改。
- 以上都是离线测试。U30 Air 上的实测（新装后局域网设备拿到 IPv6 DNS 并能解析）放进下一轮。
