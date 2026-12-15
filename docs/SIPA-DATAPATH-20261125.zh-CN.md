# SIPA 发送回收与接收 DMA 修正

日期：2026-11-25。范围是与 Pro 五项 SIPA 检查对应的 MU300 实现；
没有把 Pro 的整套驱动移植到 MU300。

## 核对与改动

| 检查项 | MU300 原状 | 本次处理 |
| --- | --- | --- |
| 发送失败后的 skb 所有权 | 已释放 skb 的分支已返回 OK；永久错误仍返回 BUSY | 保留前者；永久错误计错、释放一次并返回 OK，只有流控错误继续 BUSY |
| 重试包头 | 已按是否实际 push 回退包头、还原校验和 | 补充 skb_cow_head，在获取校验和字段指针前保证包头空间与可写性 |
| 普通 NCM 触发旁路 | 没有 Pro 的那段误触发逻辑 | 无需引入新的旁路判断 |
| TX 完成队列 | NULL 项推进数量错误，匹配重试未重新同步 DMA；解锁后继续访问可复用 pair | 按实际处理的前缀推进；未匹配项最多重新同步三次；锁内摘除、解除映射并取走 skb，解锁后释放 |
| RX DMA | 持久页 FROM_DEVICE 映射却以 TO_DEVICE 同步；初始化与重建缺少所有权交接 | 页映射及交接统一 BIDIRECTIONAL；堆 skb 保持单次 FROM_DEVICE 映射 |

持久页同时存放设备写入的数据和 CPU 写入的 skb_shared_info，因此双向映射
不是把所有接收内存都改为双向。首次填充、整页补充和剩余节点补充共用
sipa_build_rx_skb；CPU 构造前取得所有权，软件所有权环接纳后才同步给设备、
发布描述符。初始化跳过分配失败的槽位时，DMA 地址仍对应实际缓冲。
接收完成先取得 CPU 所有权，再校验或释放，避免异常路径重复解除映射。

TX 未匹配描述符不会释放其他 skb 或虚增发送额度，后续有效项仍可回收。
如果硬件永久丢失完成记录，本修正不凭空重建它。保留 MU300 的接收参数、
校验和行为、诊断、流控通知及原有线程生命周期，不加入周期轮询或硬件重置。

## 离线验证与构建

测试直接提取生产 C 函数编译运行；接收与完成测试启用 ASan／UBSan。

| 项目 | 结果 |
| --- | --- |
| TX 协议／包头／校验和 16 组合，每组连续 50 次 BUSY | 通过 |
| 包头空间 0–63 字节，每种连续 16 次重试，COW 失败及永久错误 | 通过 |
| RX 四条生产路径，批次边界、分配／映射／描述符失败、所有权环满、部分提交后重试 | 通过 |
| 初始化失败后 DMA 地址、错误接收的同步／释放顺序 | 通过 |
| TX 完成的重复／未知／零地址、陈旧 DMA、NULL 前缀、错误码、已解除映射 | 通过 |
| 两线程竞争同一完成记录，2000 轮；空队列和迟到流控通知、挂起与停止 | 通过 |
| 7.2.8、6.18.54 的 sprd_modem 与匹配模块集合构建 | 通过 |

最终回归为 12 个 unittest 方法，内部包含上述矩阵与并发循环：

- out/build-logs/20261125-090902-sipa-final-regression-4259/command.log
- out/build-logs/20261125-090400-sipa-dual-kernel-modules-88803/command.log

生产输入仍为 upstream/modules/sprd_modem/sipa_v3，F50、V50、U30 Air 共用。
通过 tools/build-release.py 的受锁入口复用既有 Docker 卷、源码和对象缓存。
本次只改外部模块；Image／内核配置未变，构建器验证与现有 Image 的配置
一致，并重新生成完整 modules.sha256、检查配套模块。

| 内核 | sipa-core.ko SHA-256 | sipa_eth.ko SHA-256 |
| --- | --- | --- |
| 7.2.8 | 9b8d0cba754a7274bc497e69d7f546ec1675c6cfbfde9cdf9f92d3485add1372 | 8477c61baed01361b068961ad7e6b02e764c9d890fb94fcb5b8c03266bdf8299 |
| 6.18.54 | 7a9dea5f026e3a19bc2e18f8db3a5cffe9c172d8d67e07400aa3382b1ac16a8e | 46c056743cd5052e1dfac8d39215981d2b27fffa2b3a71eb60b649851745075e |

接收及完成测试夹具沿用同工作区 Pro 修正的测试基础，并适配 MU300 的接收
函数签名、通知和诊断。以上是离线及构建结果，尚未实机验收；没有部署、
刷写或生成新固件 ZIP。

## 2026-12-15 补充：#557 遗漏的两处与驱动重载

来源：dikeckaan/mu300-linux#557 里 subezhj 的两处修正（kanoqwq/mu300-linux
1c7e47ea、kanoqwq/u30pro_openwrt beef1e1b 补齐，kano c0185f41 当时没带），
以及 dikeckaan/mu300-linux#576（6jjvv6c56r-droid，未合并）。#577 的 4 字节
尾部见下一节。

| 位置 | 原状 | 处理 |
| --- | --- | --- |
| sipa_eth_start_xmit（MU300） | 两条路径都把 TCP/UDP 校验和清零，只有 raw-IP 路径 skb_cow_head；已带以太网头的克隆包（抓包副本等）会改到兄弟包 | 已带以太网头时 skb_cow_head(skb, 0)。Pro 的 sipa_eth.c 不写校验和，不适用 |
| sipa_alloc_mem（MU300、Pro） | devm_kzalloc 的记录在 DMA 映射失败时 kfree，设备拆除时再释放一次 | devm_kfree |
| sipa_eth probe（MU300、Pro） | 只在 platform_data 为空时解析 DT；解绑或 rmmod 后它仍指向上次 probe 已释放的 devm 内存 | 有 of_node 就重新解析 |
| sipa_eth 属性文件 | remove 不删，卸载后留在设备上；再次 probe 时创建失败。创建失败时 MU300 不注销 netdev，Pro 直接 free_netdev（已注册，会触发 BUG） | remove 删除；probe 先清掉旧版本留下的；创建失败先 unregister_netdev 再 free_netdev |
| sipa_eth debugfs | 每个设备的目录 remove 不删（#576 也漏了），解绑后 stats 指向已释放的数据，重新绑定时目录已存在；MU300 退出不删根目录；注册失败时根目录留下 | remove 删除本设备目录（按 probe 时的名字，接口改名不影响）；退出和注册失败时删除根目录；insmod 先删旧版本留下的根目录；stats 的 fops 带 THIS_MODULE，打开时不能卸载 |

Fusion 运行中不卸载 sipa_eth，重载只发生在开发时的 ifdown、rmmod、insmod、
ifup。Pro 把 sipa_eth 编进内核（native-modem.config 的
CONFIG_UNISOC_SIPA_ETH=y），只会经 sysfs 解绑再绑定；init、exit 的改动
只在编成模块时起作用。所用的 debugfs_lookup_and_remove、递归的 debugfs_remove、
sysfs_remove_group 已对照 6.18.67 和 7.3.8 源码核对（Pro 同为 6.18）。

离线验证：test_sipa_buffers.py（夹具 tests/fixtures/sipa_alloc_mem.c，
换回 kfree 被检出）、test_sipa_tx_retry.py（换回旧条件时，已带以太网头的
克隆包经共享头部改到兄弟包，以退出码 3 检出），test_sipa_reload.py 与 Pro 的
u30pro_sipa_reload.py（共用夹具 tests/fixtures/sipa_eth_reload.c）用生产的
probe、remove、init、exit 跑七种情形：反复 insmod/rmmod、解绑再绑定、改名后
解绑、属性组创建失败、其他 probe 失败、旧版本卸载后加载、驱动注册失败。每条
规则单独去掉都被检出；原实现七种情形都失败，#576 原样（不算 fops 的
THIS_MODULE）在解绑再绑定、改名和注册失败三种情形失败。新增的两项 MU300 夹具
测试只在 Linux 主机上运行，和其他内核驱动夹具一样。Pro 两份文件的摘要已更新到
platforms/ums9632/devices/u30pro/adaptations.json。

以上是主机上的 ASan/UBSan 结果：没有重编模块，也没有实机验证。sipa_skb_recv.c
编在常驻的 sipa-core.ko 里，要随完整的内核模块更新并重启。

## 2026-12-15 补充：5G 上行长度 ≡8 (mod 16) 的包补 4 字节尾部

来源：dikeckaan/mu300-linux#577（6jjvv6c56r-droid，未合并）和 #581（yukko233）。
#496 的 TLS `bad_record_mac` 在含 #557 等价修正的树上仍能复现：#581 在中国移动
5G NSA（B3 + n41，基带 MOCORTM_V2_23A_W24.36.2_P3）上，TLS 1.3 握手后立即发请求
7/15 失败，等 2 ms 为 0/15，TLS 1.2 为 0/5；联通、电信和 LTE 不出现。#577 的作者在
U30 Air 的 5G NSA 上（运营商和基带版本未写明）测到触发条件和损坏特征：紧跟另一个
包发出、IP 总长 ≡8 (mod 16) 的上行包（实测 IP 104、120、136 命中，108、116、124
不命中），IP 偏移 长度−24 处的一个字节被换成该承载上行包计数的低字节；TCP/UDP
校验和到达时仍然有效，sipa_eth0 上抓到的包是完好的，所以错在 IPA/基带一侧。
原厂 Android 同样失败（#496），原厂 F50 的 sipa_eth.ko 也没有规避，所以原厂不能作为
“已修好”的参照。

处理（sipa_eth.c 的 sipa_eth_tail）：交给 IPA 的缓冲区里，这类包的 IP 包之后
补 4 个零字节，描述符长度随之加 4，IP 头不变。#577 的 IPv4 实测里基带侧按 IP 长度
截断，对端收到的包不变、没有丢包。只在 IP 长度恰好等于剩余数据长度时补（已有填充
的包不动），克隆包或尾部空间不足时先 pskb_expand_head，失败就丢包计 tx_dropped。
和 PR 的不同：BUSY 重试前撤回尾巴，重试时按原长度重新判断（和以太网头、校验和种子
的撤回一致）；tx_bytes 不计尾巴；`tx_tail_count` 只在 IPA 接收后加一（多个
sipa_eth 网卡共用、不加锁，只作诊断）。模块参数 `tx_tail` 默认开，可在
/sys/module/sipa_eth/parameters/tx_tail 运行中关掉，用来检查某个网络在没有尾巴时
是否出错。这不是限速、复位或关功能，也不加延时。

实测依据（都是 IPv4）：#577 作者在 U30 Air 上交替开关同一模块，设备发出和 Wi-Fi
客户端转发两种情况下，不补时 TCP、UDP 都有约 2–5% 的小包被改，补后 0；#581 报告者
用 cls_bpf 照同样规则补尾：TLS 1.3 87/87、1448+68 字节背靠背上传 20/20，不补时
8/20 和 3/10 失败。他测的 8 MB 下载 21.9 对 21.9 Mbps 里，带时间戳的 IPv4 ACK 是
52 字节，不补尾，所以不能说明尾巴对下载的影响。#581 提出的 sch_fq + EDT 1.5 ms
间隔仍按 H2 不采用。

U30 Air 实测（2026-12-15，中国移动，基带 5G_MODEM_V2_23A_W25.24.1，fusion-1.3.3-batch1，
设备本机发出；每次连接随机开关 tx_tail）：

- 这个基带上没有复现损坏。5G NSA 和 SA、IPv4 和 IPv6 各发 20 条 TLS 1.3 连接，每条 40
  对“满包 + 紧跟的小包”（IP 总长 120／136），补尾关着的也没有一次认证失败。补尾开着的同样
  的包里有 502–638 个命中长度条件；按 #577 的 2–5%，关着时应当坏十个以上。#581 的基带是
  W24.36.2，所以损坏和基带版本有关（推测，只有这两个版本的数据）。
- 补尾没有副作用。IPv6 下载 5.8 MB 时约 1400 个 72 字节的 ACK 补了尾，速度 5.1–5.2 MB/s，
  关着 5.1 MB/s；IPv4 下载、IPv4 和 IPv6 上传的差别在波动范围内（各 1–2 次），重传各 0–2 个。TLS 1.3 逐次开关
  对照共 1960 次连接，关着失败 3 次，开着 2 次，都是到 Cloudflare 的 IPv6 在握手阶段被重置或
  超时，长度不集中。
- 仍未实测：Wi-Fi 客户端转发的 IPv4 不带时间戳的 ACK（40 字节，Windows 默认，补尾）、
  raw-IP/464XLAT 路径、LTE、其他运营商，以及共用这个模块的 F50、V50。

sipa_eth 没有声明 TSO，GSO 包在进入 ndo_start_xmit 之前已经分段，所以每个分段都会
单独判断。Pro（UMS9632）的描述符路径相同，但基带不同，没有报告也没有实测，不改。

离线验证（test_sipa_tx_retry.py 的长度矩阵）：IPv4 20–160、IPv6 40–160 字节，
raw-IP 和带以太网头两条路径，有尾部空间、克隆头部、尾部空间不足三种缓冲区，开关
两种状态；只有长度 ≡8 且没有填充的包补 4 个零字节，IP 头不变，兄弟包不变；BUSY
重试后只发一份尾巴，克隆包只复制一次；计数、tx_bytes 正确；永久失败、补尾后
skb_cow_head 失败和内存不足时丢包且不计数。去掉任一条规则（开关反向、重试不撤回、
不计数、tx_bytes 计入尾巴、所有长度都补、有填充也补、克隆包直接写、去掉网络头偏移
检查）都被检出。

## 2026-12-15 补充：重载的残留

U30 Air 实测（同日）：断开数据后卸载、加载 sipa_eth 连续 3 次，debugfs 的 16 个目录每次都删净
再建好，2–3 秒内恢复 IPv4 和 IPv6，内核日志没有警告。剩下的：

- sipa_usb.c（MU300 和 Pro）有和 #576 同样的问题（只在 platform_data 为空时解析 DT，
  remove 不删 debugfs），这次没有改；它同样只在开发时重载才会碰到。
- sipa-core.ko 的 sipa_dummy.c 在 NETDEV_UNREGISTER 后仍保留 sipa_dummy_ndev_arr[netid].ndev，
  只清状态（代码阅读得出，未实测）。sipa_eth 卸载期间或注册后 probe 失败时，这个 netid
  再收到包会在打印“ndev %s down”时读已释放的 netdev。开发时重载要先 ifdown，卸载的时间
  尽量短。
