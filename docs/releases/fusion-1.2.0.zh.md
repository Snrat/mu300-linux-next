MU300 Fusion 1.2.0

电脑端安装器

- 电脑端安装器改为原生程序，电脑上不再需要 Python。每个系统一个包：Windows x64、macOS（Apple 芯片）、Linux x64，各带图形界面 Fusion-Installer、命令行 fusion-install 和固定版本的 ADB。
- 图形界面按功能分区：安装、卸载、其他方式（TF 卡、独立分区、重装、临时启动）、升级、回退、续装和记录管理。界面写具体机型（U30 Air、V50、U30 Pro、F50 Pro）。
- 只能填英文的输入框（密码、地址、确认词、分区大小、热点密码、APN）在 Windows 上自动关闭输入法，全角字母和数字转成半角。
- 核对设备主机密钥时优先 ed25519，说明里的核对命令与显示的密钥类型一致。
- 卸载时识别其他安装器装的系统，回到 Android 后清理旧安装器留下的 Magisk 模块和安装文件。
- 另出不带电脑端程序的设备升级包（-device-update.zip），设备网页在线升级下载它。

扩展包

- 扩展合集：一个文件里带签名的扩展索引和其中的所有扩展包。电脑安装器安装或重装时可以导入合集并勾选扩展（默认不装），新系统首次开机时安装；设备网页“系统 → 扩展包”也可以上传合集离线安装。
- 同一互斥组里可以直接换装另一个扩展：确认后卸载旧扩展、删除它的配置（不留备份），再装新的；失败时恢复旧扩展和它的配置。删除的配置包括软件包配置清单声明、由软件包自己生成的文件（如 PassWall2 的 /etc/config/passwall2），以及卸载脚本在 /tmp 里留下的副本（如 OpenClash 的 /tmp/openclash）。单独卸载同样清理 /tmp。

系统

- 镜像里的软件包更新到 OpenWrt 25.12.6 官方软件源审阅过的版本，包括 libubox 的 blobmsg_json 越界读、uhttpd 的未认证拒绝服务（GHSA-p2hf-3hpj-hfpc）、px5g、ca-bundle 和 LuCI 26.339 等修正，清单见下表。
- ucode 一组暂不更新：feed 里的 libucode 2026.07.09 会让带锚点的校验接受第一行合法的多行值，上游 2026-11-27 才修。请不要在“软件包”页面单独升级 ucode。
- 设备端脚本的输入校验改为按整个值匹配，不受上面的 ucode 行为影响。
- Aurora 主题 1.4.3。
- 热点修正（#511）：没有经过 IPv4 DHCP 的客户端（静态 IPv4、只用 IPv6）现在能收到 IPv6 单播，邻居发现和 ping6 正常。
- 短信和 USSD 里的 emoji 不再乱码（#507）。

系统更新

- 更新会保留用户加的软件源和它们用到的公钥、改过的软件包配置文件，以及 /etc/sysupgrade.conf 列出的文件，规则与 OpenWrt 原生的 sysupgrade 相同。
- 注意：设备网页的在线升级用的是正在运行的系统自带的更新器。从 1.1.0 在网页上升级到 1.2.0 时，自己加的软件源、公钥和改过的软件包配置文件仍会按 1.1.0 的规则丢失，升级后请重新添加；用电脑端安装器升级会保留。1.2.0 之后的网页升级不受影响。

镜像里的软件包已更新到 OpenWrt 25.12.6 官方软件源审阅过的版本：

| 软件包 | 原版本 | 新版本 | 机型 |
| --- | --- | --- | --- |
| ca-bundle | 20260816-r1 | 20260816-r2 | 全部 |
| jshn | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | 全部 |
| libblobmsg-json20260213 | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | 全部 |
| libjson-script20260213 | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | 全部 |
| libubox20260213 | 2026.06.19~7dd12784-r1 | 2026.11.02~ff13b89e-r1 | 全部 |
| luci | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-app-attendedsysupgrade | 26.288.56989~75a306d | 26.339.72443~397a3fe | f50pro, u30pro |
| luci-app-firewall | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-app-package-manager | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-base | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-lib-uqr | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-light | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-mod-admin-full | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-mod-network | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-mod-status | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-mod-system | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-proto-ipv6 | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-proto-ppp | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-ssl | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| luci-theme-bootstrap | 26.288.56989~75a306d | 26.339.72443~397a3fe | 全部 |
| owut | 2026.08.30~9b51eeec-r1 | 2026.11.26~66b7fee4-r1 | f50pro, u30pro |
| ppp | 2.5.2-r4 | 2.5.2-r5 | 全部 |
| ppp-mod-pppoe | 2.5.2-r4 | 2.5.2-r5 | 全部 |
| px5g-mbedtls | 11 | 13 | 全部 |
| uhttpd | 2026.08.24~373145f7-r1 | 2026.11.05~93b05e0b-r1 | 全部 |
| uhttpd-mod-ubus | 2026.08.24~373145f7-r1 | 2026.11.05~93b05e0b-r1 | 全部 |

暂不更新（原因见 openwrt/package-upgrades.json）：libucode20230711, ucode, ucode-mod-digest, ucode-mod-fs, ucode-mod-html, ucode-mod-log, ucode-mod-math, ucode-mod-nl80211, ucode-mod-rtnl, ucode-mod-socket, ucode-mod-ubus, ucode-mod-uci, ucode-mod-uclient, ucode-mod-uloop.

<!-- 验证情况：rc2 上机复测后填写 -->
