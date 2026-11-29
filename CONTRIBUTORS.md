# 贡献者

MU300 Fusion 合并了三个项目的源码和 Git 历史：[dikeckaan/mu300-linux](https://github.com/dikeckaan/mu300-linux)、[kanoqwq/mu300-linux](https://github.com/kanoqwq/mu300-linux) 和 [kanoqwq/u30pro_openwrt](https://github.com/kanoqwq/u30pro_openwrt)，共享安装器来自 [kanoqwq/openwrt-tools](https://github.com/kanoqwq/openwrt-tools)。下列每个人都在这段历史中留下了提交或署名。

GitHub 的 Contributors 侧栏只统计默认分支上的提交作者，而且提交邮箱要关联到 GitHub 账号。没有自己提交的共同作者，或者提交邮箱没有关联账号的作者，侧栏里看不到或者显示为匿名。这份名单把他们一并列出。

## 提交作者

| GitHub | 提交署名 | 贡献 |
|---|---|---|
| [@dikeckaan](https://github.com/dikeckaan) | Abdurrahman Kaan Dikeç、KAAN DIKEC | dikeckaan/mu300-linux 原项目作者：内核、驱动、Ubuntu 和 OpenWrt 系统、安装器 |
| [@kanoqwq](https://github.com/kanoqwq) | kanoqwq、Minikano | MU300 维护版、U30 Pro 平台、openwrt-tools 共享安装器 |
| [@Snrat](https://github.com/Snrat) | Snrat | Fusion 集成；kanoqwq/mu300-linux#3、#4，kanoqwq/u30pro_openwrt#1 |
| [@MichaelJiangg](https://github.com/MichaelJiangg) | Michael Jiang、MichaelJiang、michael | 上游修复；dikeckaan/mu300-linux#355、#451，kanoqwq/mu300-linux#7，kanoqwq/u30pro_openwrt#5 |
| [@liuwang97](https://github.com/liuwang97) | Akira、liuwang97 | 上游修复；dikeckaan/mu300-linux#454 |
| [@Sheldontao](https://github.com/Sheldontao) | Sheldonato | 系统更新与启动相关修复 |
| [@f5x-safe](https://github.com/f5x-safe) | f5x-safe | F50 SIM 卡位选择与数据路由（dikeckaan/mu300-linux#72，经 #158 合入） |
| [@hanxi-p](https://github.com/hanxi-p) | pHx | F50 只读内核诊断工具 |
| [@Ximingyue200](https://github.com/Ximingyue200) | Ximingyue200 | UFS 主机设备树补丁 |
| [@woyin](https://github.com/woyin) | Francis Chen | kanoqwq/mu300-linux#2：基带日志同时读取 slog_phy 通道 |
| [@Gardelll](https://github.com/Gardelll) | Gardel | 语音通话 DTMF 修复 |
| [@karllee830](https://github.com/karllee830) | Karl Lee | Marlin3 蓝牙 LE 地址解析修复 |
| [@LingJingMaster](https://github.com/LingJingMaster) | LingJingMaster | rpcd 温度采样问题排查 |
| [@lioisme](https://github.com/lioisme) | lioisme | 局域网 IPv6 邻居发布 |
| [@oswaldxdd](https://github.com/oswaldxdd) | oswaldxdd | 流量池备份与恢复 |
| [@tx1ee](https://github.com/tx1ee) | tx1ee | 向下游路由器传递基带 IPv6 DNS |
| [@InsulateJustf](https://github.com/InsulateJustf) | InsulateJustf | kanoqwq/mu300-linux#8：WCN 自动转储、复位与断电串行化 |
| [@gonav8](https://github.com/gonav8) | gonav8 | dikeckaan/mu300-linux#398：服务小区 LBS 面板 |
| [@ckls](https://github.com/ckls) | ckls | kanoqwq/mu300-linux#1：V50 启动前内置 SIM1 路由修正 |
| [@shangjie1998](https://github.com/shangjie1998) | 商杰 | kanoqwq/mu300-linux#5：可选的来电通知。提交邮箱未关联账号，GitHub 显示为匿名 |
| [@tinyc-z](https://github.com/tinyc-z) | ibcker | kanoqwq/u30pro_openwrt#7：SIM PIN/PUK 解锁面板。提交署名的账号已不存在，GitHub 显示为匿名 |

未合入或改写后合入的 PR，原始提交以合并父提交的方式记在 `main` 历史中，文件内容不变。各 PR 的处理结果见 [Fusion PR 集成结果](docs/FUSION-PR-STATUS.md)。

## 共同作者与致谢

| GitHub | 方式 |
|---|---|
| [@cyjx007](https://github.com/cyjx007) | 报告 dikeckaan/mu300-linux#339（WCN EDMA 日志刷屏），修复提交 `91027fa6` 以 Co-authored-by 署名 |
| [@Xiaol1n173](https://github.com/Xiaol1n173) | 问题报告，提交 `0c63d0a4` 中致谢 |
| [@eamonxg](https://github.com/eamonxg) | OpenWrt 面板相关工作，提交 `d2aea7dc` 中致谢 |
| [@33333s](https://github.com/33333s) | U30 Pro 硬件适配的逐文件来源，见 [Pro 硬件来源](platforms/u30pro/docs/U30PRO-PORT.zh-CN.md) |

## 工具与自动化

部分提交由 github-actions[bot]、Claude、Codex 和 ZCode (GLM) 署名或共同署名。

## 已知的署名差异

- 5 个来自 f5x-safe PR #72 的提交，作者邮箱是占位地址 `test@gmail.com`，GitHub 会把它们关联到一个无关账号。修正它需要重写之后的全部历史，所以没有改动。
- dikeckaan 的部分提交使用另一个邮箱，在 GitHub 上显示为匿名。作者把这个邮箱添加到自己的账号后即可合并显示。
