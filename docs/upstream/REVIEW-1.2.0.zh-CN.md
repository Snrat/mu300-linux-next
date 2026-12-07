# 1.2.0 发布前的上游复查（2026-12-07 晚）

`tools/upstream-triage.py scan`：dikeckaan/mu300-linux、kanoqwq/mu300-linux、kanoqwq/u30pro_openwrt、kanoqwq/openwrt-tools
自当天上午的水位以来都没有新提交、PR、Issue 或 Release。台账里仍开着的 43 项（待定 20、观察 23）逐项复查，维护者同意按以下建议处理。

## 受影响并修复

- kanoqwq/u30pro_openwrt#6（U30 Pro 插卡版切上网卡回滚不彻底）：我们的 `mu300-physical-sim` 有同样的三处问题。修了失败路径里安全的部分
  （8d5d3dcd）：回滚先恢复保存的选卡，重启回到能用的卡；无论成败都按原意图恢复 WAN；只有完整回滚才清“未完成”标记；标记残留时允许再切卡
  （含切回原卡，会重新给 SIM 上电、开射频）；网页按实际原因提示，只有读不到选卡驱动时才提示更新内核。路由在 SIM 断电后失败时自动重新上电
  涉及基带时序，留到 Pro 实机轮次。只有离线测试。

## 不受影响（记录结论）

- dikeckaan#500（面板停在 Modem busy）：上游给 IMEI 加的 `/dev/sdiag_nr` 后备会卡在不可中断读；我们的采集器只用带超时的 AT+CGSN。
- dikeckaan#508（F50 Wi-Fi 灯模块不加载）：只在上游 5.4 厂商内核；我们 6.18 的 `leds-sc27xx-kpled` 按设备树自动绑定，U30 Air 上已确认。

## 已被 1.2.0 覆盖

- dikeckaan#451（安装器的 OpenClash 默认选项）：改为签名的功能拓展包，安装器导入后勾选，默认不装。
- dikeckaan#472（不保留配置的更新）：安装器的“重装”。
- dikeckaan#455（给小白的一键安装包）：各系统独立的图形安装器。

## 推迟（需要实机或另开工作，不进 1.2.0）

USB3（dikeckaan#341、#355、#54）、DDR 调频和电源域（#454）、充电（#459、#461、#490）、基带断言后的 300 秒转储（#502）、
Wi-Fi Direct（#505）、IPv6 DNS 的 DHCPv6 下发（#509 的剩余部分）、RPS（#512）、kanoqwq/mu300-linux 的 V50 SIM1 路由（PR 1）和
F50 锁定 Linux（PR 7）、u30pro_openwrt 的 NV 写回（32a943ab）、PIN/PUK 面板（PR 7）、AIC8800 SDIO 挂死（#8）、MU5358 B24 的恢复说明（#4）、
MU5353 机型（#9）。观察项（WoWLAN、温控、日志级别、WPA3 保留等）维持原决定。

## 同时处理的软件包

- libmbedtls21 3.6.8、zlib 1.3.2 升级（安全修复）；iwinfo、libiwinfo-data、libiwinfo20230701 升到 2026.11.28，MU300 镜像自编的
  libiwinfo（SC2355 扫描补丁）改用同一份源码（上游这段时间只增加了设备 ID）。
- ucode 一组继续暂不更新：官方源的 libucode 2026.07.09 r3 在 Beta 镜像里实测仍让 `^good$` 匹配 "good\nevil"。维护者决定不在镜像里锁版本，
  发布说明提醒不要单独升级 ucode。
