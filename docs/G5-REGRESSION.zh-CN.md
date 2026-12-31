# G5 回归对照记录

阶段 G 的重构（Go 原生安装器、按系统分包、扩展合集、迁移）在 R3 之前要做至少六轮回归（AGENTS.md 迁移规则），
每轮跑完整的离线矩阵，与原实现比较设备效果；发现差异就修，最后一轮完整矩阵重跑。离线结果和实机验收分开记录，
U30 Air 上机两次：第一次和前三轮一起，第二次在 R3 验收时。

## 离线矩阵

每一轮用已推送的提交跑下面全部内容。构建机部分由 `work/g5/round.sh LABEL`（WSL AlmaLinux-10）完成，
Windows 部分由 `work/g5/windows.sh LABEL` 完成；两个脚本在仓库忽略的 `work/` 下，不进发布。

| 部分 | 内容 | 覆盖 |
|---|---|---|
| 引擎 | gofmt；linux、conformance 标签、windows、darwin/arm64 编译；两种标签的 vet；全部 go test；服务层、记录、锁、adb、图形界面加竞态检测；go mod tidy；测试向量对照 Python 模块；Windows 测试程序 | 引擎逻辑、并发、图形界面状态机 |
| 对照 | 当前代码新生成的对照总包；全部场景两层比较：设备效果对 Python 参考逐字节，其余（协议、事件、记录、命令行输出）对 Go 基线逐字节 | 只读、计划、保数据安装卸载、崩溃续装、重装、SSH 升级回退、锁争用、扩展、迁移 |
| 设备端 | 主树与 Pro 树的全量测试，用镜像里的 ucode、ubus、ubusd、uci 真跑（`/srv/fusion/tools/full-run.sh`），加 Pro 发布检查脚本 | 设备上的 RPC 和事件派发、扩展换装、更新与回退保留用户数据、LuCI 页面逻辑 |
| 后端 | `installer/tests`：G5 退役前作为对照参考的 Python 后端 | 参考实现本身 |
| Windows | 引擎测试程序在 Windows 上运行；图形界面离屏截图；LuCI 页面的浏览器检查（Playwright） | Windows 行为、界面渲染、网页 |

失败集合和基线比较（`work/g5/summary.py`），新出现的每一条都要说清原因。基线：
- 设备端：12-05 G6f 之后的全量（主树 5 个已知的环境性失败，Pro 树 0 个）；Pro 发布检查里
  `u30pro_battery_history.py`、`u30pro_uninstall_storage.py` 在构建锁外本来就失败；
- 后端：G4 删除 Tauri 界面之前的 4069b831，526 个测试全部通过。

## 第一轮（r1，2026-12-06，1cafa284）

| 部分 | 结果 |
|---|---|
| 引擎 | 全部通过：27 个包，竞态检测无报告，28 个 Windows 测试程序 |
| 对照 | 156 个场景两层全部相同；对照总包 bb43d2e3，与 G4 之前的工具写出的相同 |
| 后端 | 505 个测试通过（G4 删掉了 21 个旧界面、热补和 macOS 打包的测试） |
| 设备端 | 主树比基线多 3 条、少 1 条，Pro 树多 4 条，见下 |

设备端新出现的失败：

1. **`u30pro-package.py` 的发布一步**（Pro 树 `test_u30pro_publish_archive` 4 条）：G4 去掉了 `windows`、`portable`
   两个变量和装入 `installer/` 导入路径的那一行，但发布一步还在用它们，真跑 Pro 打包会在最后一步出错。
   **真问题，已修**（9dd3a077）：发布前按所有机型发行包的同一检查核对，包名不再带 `-portable`，导入路径照旧设置。
2. **`test_fusion_remote`**：仍按 G4 之前的做法要求发行总包里有 Python 远端文件。测试过时，已改（9dd3a077）。
3. **`test_engine` 里的对照**：在另一个检出目录、和其他 15 个测试模块同时运行时，`cli-reinstall-apn` 第二层有一处不同：
   记录的调试日志少了最后一条「STAGE complete」。同一提交单独跑对照时 156 个都相同；这个场景另外单独重跑 6 次
   （其中 3 次加了 40 个满负载进程）都相同。调试日志是同步写入的，不会丢最后一行，所以更可能是那次运行没走到完成。
   **原因未明，继续观察**（见下面的复跑）。
4. **`test_charge_control` 的 `test_default_read_only_and_no_battery_boards`**：容器里第一次调用返回空输出，同一时间
   日志里有别的容器停不下来的警告；同模块的另一条失败是基线里已知的权限问题（测试挂载了 0644 的 git 副本）。
   判断为负载下的环境问题，复跑确认。
5. 基线里「`test_mu300_ext` 没跑完（超时）」这一轮跑完了。

复跑（g5-r1b，9dd3a077，`test_engine`、`test_charge_control`、`test_fusion_remote` 和 Pro 的
`test_u30pro_publish_archive`）：只剩基线里已知的 `test_real_watch_receives_events_and_checks_soc_without_events`。
`test_engine` 的对照这次全部相同，`test_default_read_only_and_no_battery_boards` 通过。`cli-reinstall-apn` 那处不同在约
9 次运行里出现 1 次，复现不了；`test_engine` 现在在对照不同时保留运行目录并报出路径，以后几轮再出现就能看到现场。

**2026-12-18 查明并修复**：refactor/b-extensions 60c16cb1a 的全量运行里，`cli-uninstall-gap` 出现同样的不同，保留的现场
显示记录已是 complete/completed、标准输出也报了完成，只有 `debug.ndjson` 少最后一条「STAGE complete / completed」。
原因：`txn.Context.Stage` 先保存记录、发出带终态的 transaction 事件，再写这一行日志；命令行（`fusion-install` 的
`follow`）一收到终态事件就报完成并结束进程，负载下引擎的 worker 来不及写。上面「同步写入不会丢最后一行」只对写入
本身成立，没算到进程先退出。现在 `follow` 在报出结束前等 worker 结束（`Service.Wait`，`Stop` 也用它），事件和顺序
不变，对照基线不用改。`cmd/fusion-install` 的 `TestFollowWaitsForTheWorkerToFinish` 在终态事件之后拖住 worker：
不等时日志停在 exception 那一行（测试失败），等了才以「STAGE plan / failed」结束。图形界面关窗前本来就查
`CanClose`，协议模式在输入结束时经 `Stop` 等 worker，不受影响。

Windows 部分：28 个引擎测试程序在 Windows 上全部通过；离屏画出 30 张界面截图；浏览器检查 25 个通过，
`browser_wifi_ciphers` 要用构建出的 `wireless.js`、`ui.js`，留到上机前的完整构建之后跑。`boot_settings_browser` 失败：
脚本读菜单 JSON 时没指定编码，Windows 按 GBK 解码 UTF-8 出错（菜单在 189eeb60 加进扩展页的多语言文字后才暴露）；
改为按 UTF-8 读取后通过。

第一轮结论：一处真问题（Pro 打包的发布一步）已修，三处测试问题已改，一处偶发的对照差异待观察；其余与基线相同。

## 第二轮（r2，2026-12-06/07，78703da0）

内容：第一次上机问题 1、3、4、5 的修复（mu300-update 保留软件源和改过的配置文件、换装删除声明的配置文件、主机密钥优先 ed25519、只填 ASCII 的输入框关输入法）。
从这一轮起，`round.sh` 和 `windows.sh` 都在已推送提交的独立检出上运行（构建机 `/srv/fusion/wt-b3`，Windows 的 `mu300-g5-round`），
不再读正在修改的工作目录；`windows.sh` 可以指定这一轮的提交。

| 部分 | 结果 |
|---|---|
| 引擎 | 全部通过：27 个包，竞态检测无报告，28 个 Windows 测试程序 |
| 对照 | 156 个场景两层全部相同；对照总包 `10bbe383…`（问题 1 的修复改了 `mu300-update`，已在 662dc657 重录并证明范围） |
| 后端 | 505 个测试通过 |
| 设备端 | 补跑后与基线相同，见下 |
| Windows | 28 个引擎测试程序通过；离屏 30 张界面截图；浏览器检查 26 个通过（`browser_wifi_ciphers` 照旧要构建出的根目录） |

两次环境问题，都已查明并排除，不是代码问题：

1. **`docker` 不在**：为腾出磁盘删除旧对照工作目录时（维护者同意），一并删掉了 `/tmp/fusion-docker-shim`，快速运行器把它放在 PATH 上。
   设备端因此新增 15 条失败（`test_mu300_ext` 7 个类、`test_nfc_wifi_encoding`、`test_button_events` 5 条、`test_ntp_start`、Pro 的
   `test_u30pro_nfc`）。快速运行器改用 `/srv/fusion/dockershim`（同样是 `exec podman`）后，在同一提交上补跑这些模块全部通过；
   基线里“`test_mu300_ext` 没跑完”这一轮也跑完了。剩下的 `test_desktop_installer` 一条是基线里已知的。
2. **`sync` 全部挂住**：约 23:42 起，另一个 WSL 发行版的磁盘（`sdd`）停用后没卸载干净，构建机上每个 `sync` 都卡在 `iterate_supers`。
   后端部分（`installer/tests`）卡在一个测试脚本最后的 `sync` 上 30 多分钟；同一时段别的测试里 `android-bootchain.sh` 超时、假 adb 的
   `getprop` 返回 1 也是它。重启 WSL 后补跑后端，505 个全部通过。

Pro 发布检查 34 个，失败的仍是构建锁外本来就失败的 `u30pro_battery_history.py`、`u30pro_uninstall_storage.py`。

第二轮结论：与基线相同，没有新的代码问题。

## 第三轮（r3，2026-12-07，52b20abe）

内容：退役主机上的 Python 安装器（D68）。对照第一层改读 `installer/conformance/frozen-r2/` 里逐字节冻结的参考实现，
新场景只比第二层。设备端部分在 7b302d8a 上跑（只比 52b20abe 多了第二轮记录）。

| 部分 | 结果 |
|---|---|
| 引擎 | 全部通过：27 个包，竞态检测无报告 |
| 对照 | 156 个场景两层全部相同；对照总包仍是 `10bbe383…` |
| 后端 | 退役后剩下的 `installer/tests` 73 个测试通过（4 个跳过） |
| 设备端 | 主树 3 条失败，基线 5 条，少的两条是「`test_mu300_ext` 没跑完」和 `test_desktop_installer` 的旧主机密钥一条；Pro 树 0 条 |
| Pro 发布检查 | 34 个，失败的仍是构建锁外本来就失败的两个 |
| Windows | 28 个引擎测试程序通过；离屏 30 张界面截图；浏览器检查 26 个通过 |

第三轮结论：退役没有改变任何场景的设备效果，没有新的失败。

## 第四轮（r4，2026-12-07，9a7ad114）

内容：R3 前上游复查合入的 8 个提交（#511 的 `tx.c`、ucode 正则整段匹配 `whole()`、软件包升级清单、Aurora 1.4.3 等），
加 `rehash.py`（第一层换哈希要带范围证明）和 `mu300-gpt` 的整段匹配豁免：合入时 `mu300-gpt` 是对照总包的输入，
改动它会让 131 个场景第一层不同，所以恢复原样并在 `tests/test_ucode_whole_match.py` 里说明豁免理由（分区名和大小只来自安装器自己的脚本），
留到 R3 之后带范围证明重录。

| 部分 | 结果 |
|---|---|
| 引擎 | 全部通过：27 个包，竞态检测无报告 |
| 对照 | 156 个场景两层全部相同；对照总包仍是 `10bbe383…` |
| 后端 | 73 个测试通过（4 个跳过） |
| 设备端 | 与第三轮相同：主树 3 条，Pro 树 0 条 |
| Pro 发布检查 | 与第三轮相同 |
| Windows | 与第三轮相同 |

第四轮结论：合入的上游改动没有改变设备效果，没有新的失败。

主树剩下的 3 条（`test_cellular_route_metric`、`test_forward_profiles`、`test_charge_control` 各一条）和 Pro 发布检查的
`u30pro_battery_history.py` 都是测试环境问题，见下一节。

## 环境性失败的修复（2026-12-07，eb3dbfcf）

| 失败 | 原因 | 修法 | 结果 |
|---|---|---|---|
| `test_charge_control` 的事件监视一条 | 测试把 git 里的 `usr/libexec/unisoc-modem` 原样挂进容器，多数文件是 0644，监视进程调用 `charge apply` 执行不了。产品镜像两条构建路径都把这个目录设成 0755（`openwrt/build-rootfs.sh`、`u30pro-package.py`），设备上没有这个问题 | 挂载一份改成 0755 的副本 | 13 条通过 |
| `test_forward_profiles` | 普通 OpenWrt 镜像里没有 `/opt/mu300`，短信池的库找不到 | 夹具用 `MU300_SMS_POOL_LIB` 指向本检出的 `rootfs/overlay` | 3 条通过 |
| `test_cellular_route_metric` | 在 qemu-user 模拟的 arm64 镜像里，netifd 收到承载的第一次更新后卡在 rtnetlink 套接字的 `recvmsg` 上，套接字里没有待收的回复；同一容器里用 `ip` 手工加同样的默认路由是成功的。这个测试在构建机上从来没跑通过（以前不是超时就是没给镜像而跳过） | 构建机的快速运行器改用与基础系统同版本的原生镜像 `openwrt/rootfs:x86-64-25.12.6`（按摘要固定），测试里写明要求 | 9 个阶段全部通过，11 秒 |
| Pro 发布检查 `u30pro_battery_history.py` | 检查脚本的环境里没有 `docker`，也没有本地镜像名 | 构建机的 `pro-checks.sh` 加上 docker 垫片和 `U30PRO_ROOTFS_IMAGE` | 9 条通过 |

前三条改的是测试本身（eb3dbfcf），后两条改的是构建机工具（`/srv/fusion/tools/`，不在仓库里）。
`u30pro_uninstall_storage.py` 仍在构建锁外失败，按计划和 Pro 副本退役一起在 R3 之后处理。

route_metric 卡住的确切机制没有继续追：已知的是 netifd 在等一个内核没有给出的回复，原生运行时不出现；
设备上 netifd 本来就是原生运行，U30 Air 的移动数据和第一次上机的结果都正常。这是模拟环境的限制，不是代码问题。

**候选版构建 rc1 第二、三次停下**（b68e9b4c、fd56151c）：Pro 编译里的发布检查 `u30pro_wallpaper_scenes` 失败，
壁纸 RPC（一次是安装，一次是安装后的读取）返回码 0，标准输出却是空的。这个检查之前 15 次构建都通过。
最初在构建机上单独重跑 13 次都通过，曾判断为偶发；第三次构建又停在这里，说明不是偶发，于是继续查：

- 只重跑 Pro 编译那一步通过；在构建锁下跑全部 56 个原生检查也通过；同样的调用单独循环 900 次（其中 200 次在写回负载下）、整个检查 8 个并行跑 24 次，没有一次空输出。
- 一边不停写大文件、一边反复 `sync`（模拟构建刚写完预备根目录时的磁盘写回），再跑这个检查：14 次里出现 2 次。
- 把模块的回复同时追加到挂载目录里的一个文件后再复现：空输出那次，模块**已经写出了回复**，是 `podman exec`
  （Podman 6.1.4）在磁盘写回负载下没有把标准输出交回来，同时报告退出码 0。

所以这是测试环境里容器引擎的问题，不是壁纸模块的问题；设备上 rpcd 直接通过管道读模块的输出，不经过 podman。
测试改为让模块把回复写进挂载目录里的文件再读取（rpcd 签名那一次调用也一样），不再依赖 exec 的标准输出；
回复缺失或为空时仍然失败，并报出退出码和 stderr。改后在同样的写回负载下连续跑 16 次，全部通过。
其他测试同样用 `docker exec` 的标准输出取结果，到目前没有出现过这种失败，先记录这个引擎问题，出现时按同样方式处理。

## 候选版 rc1（2026-12-07，8db319e4）

`work/g5/rc-build.sh` 在构建机上用 8db319e4 构建，版本 fusion-1.2.0；预备根目录沿用 b68e9b4c 那次按软件包升级清单重建的。
四个包的 SHA-256 与各自的 `.sha256` 文件一致：

| 包 | 字节 | SHA-256 |
|---|---|---|
| `MU300-fusion-1.2.0-device-update.zip` | 79551185 | `44899912bf4cec7e749ebd3f15c284183cf6d10a0187ab5f76a22255141cf304` |
| `MU300-fusion-1.2.0-linux-x64.zip` | 94702944 | `09422cc3e1b9d7998de7a693164abefa952870e5382c78297e63388af74715cf` |
| `MU300-fusion-1.2.0-macos-arm64.zip` | 97573050 | `dca4cd4722e755d78892599b05d31e2753ca7d7a4dda4c5a769d09700759d756` |
| `MU300-fusion-1.2.0-windows-x64.zip` | 94276312 | `95a33a3ac57b667e1e3a4dbce4100e2c8e8e433dad62ab635e013adb767a51f3` |

三个机型的镜像都在包里（MU300 内核 6.18.54，U30 Pro 和 F50 Pro 内核 6.18.54-u30pro-p1）。
从发行包读出的升级记录：三个机型都把 26 个包升级到 OpenWrt 25.12.6 软件源审阅过的版本，ucode 和它的 13 个模块按审阅结论暂缓。
生成这张表时发现 `package-upgrades.py notes` 只认旧的按机型发布 ZIP，读不了第 2 版发行包，已修（1a1a57f1，不影响构建记录的内容）。

## 第五轮（r5，2026-12-07，1a1a57f1）

内容：rc1 的全部内容，加上 `package-upgrades.py notes` 的修复。从这一轮起，构建机的快速运行器用原生 x86-64 镜像跑路由测试，
Pro 发布检查脚本带上 docker 垫片和镜像名（见「环境性失败的修复」）。

| 部分 | 结果 |
|---|---|
| 引擎 | 全部通过：gofmt、四种编译、vet、27 个包的测试、竞态检测、tidy、测试向量 |
| 对照 | 156 个场景两层全部相同；对照总包仍是 `10bbe383…` |
| 后端 | 73 个测试通过（4 个跳过） |
| 设备端 | 主树 **0 条**失败（基线 5 条全部消失），Pro 树 0 条 |
| Pro 发布检查 | 34 个，33 个通过；`u30pro_uninstall_storage.py` 按计划留到 R3 之后 |
| Windows | 28 个引擎测试程序通过；离屏 30 张界面截图；浏览器检查 27 个全部通过 |

浏览器检查第一次跑全：`browser_wifi_ciphers` 以前缺构建出的文件而跳过，这次用 rc1 的 MU300 镜像里的 `ui.js` 和 `wireless.js`
（后者用 `filter-wifi-ciphers --remove` 还原成过滤前的版本；还原结果与 U30 Pro 镜像里未过滤的那份逐字节相同，两个机型的 `ui.js` 也相同）通过。
MU300 镜像在构建时套用加密方式过滤，U30 Pro、F50 Pro 镜像在首次启动时由 `96-mu300-wifi-ciphers` 套用，三个镜像都带过滤脚本。

第五轮结论：离线矩阵全部通过，设备端第一次没有已知的环境性失败；Pro 发布检查只剩计划内的一个。

## 上机构建 B25（2026-12-06，c72a10f2）

测试构建的版本号改为 `fusion-1.2.0-g5`（c72a10f2）：设备上是 R2（fusion-1.1.0），SSH 升级只接受更新的版本；
它排在 1.1.0 之后、正式版 1.2.0 之前，R3 再改回 `fusion-1.2.0`。构建机 `work/g5/build.sh` 从已推送的提交构建：
主机程序集 d500493（已有，核对通过），编译 7 分半，四个包 3 分钟，未签名，在 `/srv/fusion/t-ext/release/g5-b25-c72a10f2/`。

| 包 | 字节 | SHA-256 |
|---|---|---|
| `MU300-fusion-1.2.0-g5-windows-x64.zip` | 96,269,346 | `8da15c596d3094a18bd504550f282357a328ebd9b9c0106d25b002f83fa113ae` |
| `MU300-fusion-1.2.0-g5-macos-arm64.zip` | 99,569,559 | `6cb9120fc920d5c1825ec0007e8ed1c1b8dd0e197e676dc523241d6e500482b4` |
| `MU300-fusion-1.2.0-g5-linux-x64.zip` | 96,699,086 | `db1040da4c2b6f1aa58c47148bd0f5b2f386260099137db6b87ad56b76d22aec` |
| `MU300-fusion-1.2.0-g5-device-update.zip` | 81,551,499 | `6e56b92b89f70847beaece06513f59731addd7a8dcb471361159af7d42433113` |

- 四个包的 `fusion-bundle.json` 版本、源提交相同，`installer_set` 分别是 windows、macos、linux、device；三个电脑端包的
  `host` 各列出自己的程序和 ADB（Windows 6 个文件，macOS、Linux 各 4 个，Unix 程序带执行位），设备升级包没有 `host`、没有主机程序。
  组件（100 个）、三个机型的镜像和设备端更新器的文件表在四个包里完全相同；`.sha256` 与文件一致。
- 主机部分（包大小减设备升级包）：Windows 14.0 MiB、macOS 17.2 MiB、Linux 14.4 MiB，与 G4 冒烟相同。
- 离线扩展合集 `fusion-extensions-bundle.zip`（67,164,378 字节，`218e331c…`）由 `fusion-release.py extensions-bundle`
  从已发布的 `extensions` 那套签名文件生成（索引 `a7a2c41c…`、PassWall2 26.11.23-3、OpenClash 0.48.002-1），`extensions-bundle-check` 通过。
- `browser_wifi_ciphers`：从 B25 的 mu300 根文件系统取出 LuCI 的 `wireless.js` 和 `ui.js`，用镜像自己的 ucode（构建机经 qemu-user）
  对副本运行 `filter-wifi-ciphers --remove` 还原后检查，通过。第一轮的 Windows 浏览器检查至此 26 个全部通过。

签名（2026-12-06，维护者同意）：四个包和一份只在本地上机用的版本索引，用发布密钥 `mu300-fusion`（`SHA256:79gukGbu…`）签名，
在 `/srv/fusion/t-ext/release/g5-b25-c72a10f2-signed/`；未签名的原包不变。签名版只多了 `fusion-bundle.json.sig`。

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `MU300-fusion-1.2.0-g5-windows-x64.zip` | 96,269,711 | `d11ed7ac694fef2104cd68f10c29b12117ca462a9c4f1aa9f2ee056bfe43548d` |
| `MU300-fusion-1.2.0-g5-macos-arm64.zip` | 99,569,925 | `325d34bac93bba9306fe9f321f4c2be6a8a1f369e8f47653e170a9ba016ea3e9` |
| `MU300-fusion-1.2.0-g5-linux-x64.zip` | 96,699,452 | `1b804aea5748511d483e18a1470ca625d55b5c037e3aac2e423a63a1aef4e232` |
| `MU300-fusion-1.2.0-g5-device-update.zip` | 81,551,865 | `0b0e07543cacfce3f314b7550b563667fe041b73bd06de048dbb64c8e6bd8d37` |
| `fusion-index.json`（说明写明只用于本地上机、不发布） | 1,050 | `d724d90c7cec7cd558cd48ce327fd44afa8a3484e2da2e132cb143ad2d2a21f2` |
| `fusion-index.json.sig` | 314 | `c387573b8f9c89b36cd3ad0581d57eac2f916c61a4dbedb8bc601b2c3b0c72a9` |

- `fusion-sign.py attach` 用仓库的 `fusion-signers` 核对每个签名；`fusion-release.py check` 对整个目录（四个包、索引、扩展合集）通过；
  OpenSSH 的 `ssh-keygen -Y verify` 对四个包（`mu300-fusion-bundle`）和索引（`mu300-fusion-index`）都报告签名正确。
- 签名版 Windows 包解开后，`fusion-install.exe --check` 在没有设备时只检查包：签名者 mu300-fusion，三个机型的镜像都已校验。
  程序自报的引擎提交是 92127791（建主机程序集时的提交），它的 `installer/engine` 目录树 d500493 与 c72a10f2 相同。

## U30 Air 第一次上机（计划）

与第一至三轮回归一起做，包是 B25。设备端 `fusion-update` 只装签名的包，没有跳过签名的选项；电脑端程序默认也拒绝未签名的包。
所以上机用上面的签名版；第 4 步的设备网页在线升级用同一目录里只在本地使用的签名版本索引。

起点：设备上的 R2（fusion-1.1.0），先只读确认版本、扩展和数据卡。用户状态和 R2 那一轮相同：主机名、时区、指示灯亮度、
PassWall2 和一处配置、htop、标记文件、数据卡 SIM2。每次升级、回退、重装之后都和起点比较：`/etc/config` 全部文件、
系统文件比对、整套检查，以及扩展是否按预期重装。

| 步 | 内容 | 入口 |
|---|---|---|
| 1 | 只读检查、计划；导出和导入记录 | Windows 图形界面、命令行，USB ADB 和 SSH |
| 2 | SSH 升级 R2 → B25；设备重装已装的扩展（用保留的副本，缺的从扩展索引取；升级不收扩展合集） | Windows 图形界面 |
| 3 | 回退到 R2 | 命令行 `fusion-install`（SSH） |
| 4 | 设备网页在线升级 R2 → B25：电脑上用本地 HTTP 服务放设备升级包和签名索引，升级完恢复默认地址 | 设备网页 |
| 5 | 再回退到 R2，然后命令行升级到 B25 | 命令行（SSH） |
| 6 | 扩展换装：PassWall2 → OpenClash（网页扩展页，在线索引），OpenClash → PassWall2（网页扩展页上传离线合集；图形界面在已装系统上没有换装入口）；旧插件和它的配置删除 | 设备网页 |
| 7 | 保留数据重装 B25：只清空 OpenWrt 分区，从 Android 经 USB ADB，安装时导入离线扩展合集；在写 OpenWrt 分区数据的阶段断开一次 USB（不在写启动分区时断开），重新连上后续装 | 图形界面 |
| 8 | 无线 ADB：只读检查、计划；Linux 版在 WSL 里经无线 ADB 和 SSH 只读检查 | 命令行（Windows、Linux） |
| 9 | 卸载 B25 再全新安装（先看计划；任何会清空 Android 数据或有变砖风险的选项都先停下来问） | 命令行 |

另加的用例（上游复查和 X1）：

| 用例 | 做法 | 需要维护者 |
|---|---|---|
| H1（#511） | 手机连 Wi‑Fi、不走 IPv4 DHCP（静态或无 IPv4），在设备的 AP 接口抓包看 IPv6 的 RA、邻居发现和 ping6 是否到达；复现后再改驱动 | 一部手机 |
| H2（#496） | 5G SA 和 LTE 下各跑一批 HTTPS 下载（设备本机和局域网客户端），统计 TLS `bad_record_mac`；出现时再到原厂 Android 下对照（2026-12-15 起的做法见第二次上机结论后的更正） | 切换网络制式按现有的设置入口 |
| H3（#491/#494） | 关机 → 插电 → 长按开机，数据卡仍是 SIM2 | 在设备旁操作 |
| I1 | 在线缩容并重启后观察连接是否稳定 | — |
| X1-507 | 收发一条带 emoji 的短信：收到的不乱码，发出的对方能收到 | 提供收信号码；每条发送先确认 |
| X1-501 | 断电一段时间后，在不联网（或 DNS 不通）的情况下开机，时间能自己校准 | 在设备旁断电、开机 |
| X1-498 | 长时间运行（过夜）统计 `sipa overflow`、下行断流和恢复的次数 | 设备保持接电和联网 |

V50、U30 Pro、F50 Pro 和 macOS 版仍只有离线验证；第二次上机在 R3 验收时。

2026-12-06 准备时设备不在电脑的网络上（192.168.77.1 不通；电脑经以太网的另一台路由器上网），上机时设备经 USB 接电脑。

## U30 Air 第一次上机（结果）

记录和日志在 `work/g5/hw/out/`（仓库忽略）。系统文件比对按 R2 那一轮的方法：构建机从签名包拼出机型根文件系统，
逐个文件和设备上的 SHA-256 比较；整套检查是 R2 用的同一份 27 节脚本。

**起点**（15:37）：设备上是 R2（`mu300-fusion-1.1.0-r20261202…-g2751b2ed`），数据卡 SIM2 已联网；R2 那一轮的用户状态都在
（主机名 U30Air-F7、时区、指示灯亮度、PassWall2 26.11.23-3 和 `remote_dns` 9.9.9.9、htop、标记文件），另加 G5 标记文件。
系统文件 2585 个里 2543 个与 R2 镜像相同；其余是保留的设置、首次启动脚本、软件包数据库和 R2 已知的 4 项，另有一项是
R2 之后的用户改动：12-02 19:37 用 Aurora 主题设置程序的“添加更新源”加的第三方软件源（`customfeeds.list` 和公钥 `eamonxg.pem`）。
整套检查各节返回码与 R2 最后一轮相同。

**第 2 步：命令行 SSH 升级 R2 → B25**（15:50）：图形界面要维护者本人操作，这一步改用命令行（`fusion-install.exe --update`，
答案文件给密码和确认），图形界面的升级挪到第 5 步。上传 71 MiB，86 秒完成（含重启）。

| 项 | 结果 |
|---|---|
| 版本 | `mu300-fusion-1.2.0-g5-r20261206.071517-gc72a10f2`，签名者 mu300-fusion |
| 设置 | `/etc/config` 全部 22 个文件和 `/root` 的两个标记文件与升级前相同；`etc/apk/world` 和扩展记录变化（重装扩展所致） |
| 扩展 | PassWall2 26.11.23-3 用保留的副本重装，36/36 个软件包 |
| 自装软件包 | htop 联网后自动装回（1 of 1） |
| 系统文件 | 2585 个里 2544 个与 B25 镜像相同；“其他”类是 R2 已知的同样 4 项 |
| 整套检查 | 各节返回码与起点相同；1.1.1.1 的 ping 不通在 R2 各轮也一样，下载 1 MB 正常并计入卡 2 |
| 网页 | 维护者在内置浏览器里登录后：Aurora 主题市场的“热门”列表能从作者服务器加载；收件箱出现“添加 Aurora 更新源”，点添加后软件源和公钥写回，软件包页面列出 `luci-theme-aurora` 1.4.0 → 1.4.3 可升级（没有升级） |

发现的问题：

1. **更新丢了用户加的软件源和公钥**（确认的缺陷，R2 起就有，不是 G 阶段引入的）：旧系统里 `etc/apk/repositories.d/customfeeds.list`
   有 Aurora 的源，`etc/apk/keys/eamonxg.pem` 也在；更新后两者都回到镜像默认（`openwrt.old` 里仍保留）。`mu300-update`
   的 OpenWrt 保留清单是固定的几个目录（`etc/config`、`etc/mu300`……），Ubuntu 有 `upk_apt_keep` 保留用户加的 apt 源，OpenWrt 没有对应的一步。
   原生 OpenWrt 的 `sysupgrade` 会保留所有已装软件包里改动过的配置文件（`customfeeds.list` 是 `apk-mbedtls` 的配置文件）、
   `/lib/upgrade/keep.d` 和 `/etc/sysupgrade.conf` 列出的文件，但不保留 `/etc/apk/keys` 里另加的公钥。
   从自定义源装的软件包也因此无法在更新后装回。
2. 观察：登录页的控制台有一条 `"%s/%s.js%s".format is not a function`（`luci.js`），登录和之后的页面都正常；
   回退到 R2 后登录页同样有这一条，所以是 R2 就有的（同一版 LuCI），不是 B25 引入的。

**第 3 步：命令行回退到 R2**（16:01，`fusion-install.exe --rollback`）：50 秒完成（含重启），设备回到
`mu300-fusion-1.1.0-r20261202…-g2751b2ed`。`/etc/config`、扩展记录、`etc/apk/world` 和 `/root` 与起点全部相同（28 个文件）；
PassWall2 36/36、htop 都在；Aurora 软件源和公钥也在（回退恢复的是升级前的旧系统）。

**问题 1 的修复**（维护者 2026-12-06 同意“按原生 sysupgrade 的规则修，并带上源用到的公钥”）：`mu300-update` 新增 `owrt_keep_changed`，
在 OpenWrt 的保留清单和账户合并之后执行：

- 已装软件包里改动过的配置文件（与 `lib/apk/packages/*.conffiles_static` 里软件包自己的 SHA-256 不同），在新镜像也有这个包、
  并且新镜像的这个文件就是软件包原样时保留设备上的版本；本构建改过的文件（如 `hosts`、`shells`，与软件包原样不同）仍用镜像的；
  保留清单和账户文件各有自己的步骤，不重复处理；新镜像已没有的包不处理（自装软件包的配置由原来的步骤负责）。
- `/etc/sysupgrade.conf` 列出的路径（按 sysupgrade 的方式展开通配符；含 `..` 的条目跳过）。
- 设备上另加的软件源文件（`etc/apk/repositories.d/` 下新镜像没有的 `.list`、`etc/apk/repositories`）；保留了任何设备的软件源时，
  `etc/apk/keys` 里新镜像没有的公钥一起保留（原生 sysupgrade 不保留公钥，源会验签失败）。

测试：`tests/test_update_kept_conffiles.py`（bash、busybox 下 5 个用例），连同更新器相关的 `test_user_packages`、`test_update`、
`test_update_layouts`、`test_update_lock`、`test_fusion_update` 共 94 个通过。上机复测放在下一个构建。

对照：对照总包带着 `mu300-update`，改动后第一层有 4 个 SSH 升级、回退场景不同（上传的 `mu300-update` 的 SHA-256 和大小），
第二层 132 个场景不同（机型包名即包的哈希）。两层在同一提交里重录（`run.py --reference`、`--record-go`），`golden_diff.py` 只放行
六处替换，两层都是 0 处未放行的差异：三个机型包的哈希、`mu300-update` 的哈希和大小、机型包清单的哈希（`da09c385…` → `d231ac94…`，
也就是记录里的 `prepared.package`）、升级时上传的机型包 zip 的哈希。逐项核对过：新清单里把更新器哈希换回旧值后就是旧清单的哈希；
新旧对照总包相差的组件，换回旧的更新器哈希后都与旧组件相同，目录里其余的差异只是三个机型包的哈希和更新器的大小。
用新基线比较 156 个场景全部相同；基线文件逐行替换（+1754 −1754）。

**第 4 步：设备网页在线升级 R2 → B25**（16:36，维护者登录后由内置浏览器操作）：电脑上用 `python -m http.server` 在
192.168.77.200:18080 放签名的设备升级包、本地索引和签名（8000 在 Windows 的保留端口段里，绑定被拒）。网页“更新源”改成本地索引并保存，
“检查更新”显示 fusion-1.2.0-g5、77.8 MB 和更新说明，“下载并升级”两次确认后开始；设备下载、校验、生成启动镜像后自动重启，
从点击到 SSH 回到新系统约 2 分钟。结果与第 2 步相同：`/etc/config` 只有 `fusion_update`（这次改的更新源）变化，其余 21 个文件和标记文件相同；
PassWall2 36/36、htop 装回；系统文件 2544/2585，“其他”类同样 4 项；整套检查各节返回码与起点相同；Aurora 软件源和公钥同样丢失（问题 1，B25 的更新器还没修）。
重新登录后更新页显示当前 fusion-1.2.0-g5、已是最新、可回退到 R2；点“恢复默认”后设备上的 `fusion_update.main.source` 已删除，
`/etc/config/fusion_update` 回到起点的内容，电脑上的下载服务随后关闭。

观察：
- 打开更新页时页面自动用默认地址（GitHub）检查一次，比保存新地址早；设备当时连不上 github.com（15 秒超时，资源域名能连上），
  这次检查约 90 秒后失败，期间“检查更新”按钮不可用。之后用新地址检查正常。
- 状态行在重启之后仍显示上一操作的“正在重启”或“reboot to start it”（回退后和升级后各一次），容易误解为还没完成。

**第 5 步：图形界面回退到 R2，再升级到 B25**（17:28–17:35，维护者在 Windows 上操作签名版包里的 `Fusion-Installer.exe`）：

| 项 | 结果 |
|---|---|
| 回退 | “回退到设备保留的上一版本”，核对主机密钥、输入 yes 后完成，设备回到 R2；设置与起点相同，只有更新源是网页升级前在 R2 上改的本地地址（旧系统保留了它，已恢复默认，之后 28 个文件全部相同） |
| 升级 | “升级已安装的 Fusion OpenWrt”，不另给扩展包；完成后是 B25，`/etc/config` 与起点相同，PassWall2 36/36、htop 装回，系统文件 2544/2585 与“其他”4 项、整套检查各节返回码都与第 2、4 步相同；Aurora 软件源同样丢失（问题 1） |

发现的问题：

3. **主机密钥核对页的说明对不上显示的密钥**（确认的缺陷，G 阶段的 Go 图形界面）：设备有 ed25519 和 RSA 两把主机密钥，
   Go 的 SSH 客户端协商到 RSA（页面显示 `ssh-rsa`、`SHA256:ADBOMZZP…dUQ0`），Python 参考用 paramiko 协商到 ed25519；
   页面说明却让用户运行 `dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key` 核对，算出的是另一把密钥的指纹。
   照说明核对的用户会判定“不一致”而取消。修法待定：说明里的命令随显示的密钥类型变，或者客户端优先 ed25519（与参考一致）。
4. **只能填 ASCII 的输入框也会开输入法**（维护者反馈，确认）：Gio 0.10.3 在 Windows 上 `SetInputHint` 是空函数，
   密码、OpenWrt 地址、无线 ADB 地址、确认词（yes、ERASE、MIGRATE）、分区大小、热点密码、APN 这些框都会用当前输入法，
   中文输入法下可能打出全角或中文而被拒绝。建议：Windows 上焦点进入这些框时关闭输入法（浏览器对密码框也这样做），
   所有系统上把全角字母数字转成半角、其余非 ASCII 字符提示；热点名称允许中文，保留输入法。

**第 6 步：扩展换装**（18:14–21:37，设备网页，维护者登录后由内置浏览器操作）：

| 项 | 结果 |
|---|---|
| PassWall2 → OpenClash（在线索引） | 电脑上 18080 放签名的扩展索引、签名和两个扩展包；“扩展索引地址”改成本地索引并保存，“检查扩展”验签通过；点 OpenClash 的“切换”，确认框写明卸载 PassWall2、删除它的配置、不保留备份，约 30 秒完成。OpenClash 0.48.002-1 29/29 个软件包，服务已启用，`/etc/config/openclash` 归 `luci-app-openclash`；PassWall2 的软件包（含 xray-core、sing-box）和 `/usr/share/passwall2` 删除，记录的删除配置是 `/etc/config/passwall2_server`、`/etc/config/sing-box`、`/etc/sing-box` |
| OpenClash → PassWall2（上传离线合集） | 图形界面只在安装时导入扩展合集，所以这一程改在扩展页上传，图形界面导入合集放到第 7 步。上传、校验和安装走页面原来的代码（`cgi-upload`、`inspect_upload`、`install_upload`），只有选文件这一下由测试代办（见下）。第一次点上传时 LuCI 登录会话已过期，重新登录后上传 67 MB，校验列出合集里的两个扩展（OpenClash“已安装此版本”，PassWall2 可切换），确认框是上传版的说明，约 20 秒完成。PassWall2 26.11.23-3 36/36，保留的副本换成 PassWall2 的；OpenClash 的软件包、`/etc/config/openclash`、`/etc/openclash`、`/usr/share/openclash` 都删除，`/etc/rc.d` 只剩 PassWall2 的服务；上传的文件装完后删除 |
| 收尾 | “恢复默认”后设备上的 `fusion_update.main.extensions_source` 已删除；电脑上的服务关闭 |

选文件的代办：内置浏览器不能操作系统的文件选择框，也不允许访问电脑的地址（192.168.77.200 被拒）。于是让设备从电脑的本地服务取合集放到内存
（`/tmp`，SHA-256 `218e331c…` 与签名的合集相同），临时链接到网页根目录；页面同源读出后放进“选择文件”框。用完链接和副本都已删除。

发现的问题：

5. **换装没有删除 PassWall2 的主配置**（确认的缺陷，G8 的换装）：`/etc/config/passwall2` 不归任何软件包（`apk info -W` 找不到属主），
   是 PassWall2 安装时由它的 uci-defaults 从 `/usr/share/passwall2/0_default_config` 复制出来的；`mu300-ext` 换装时只按软件包数据库的归属
   和自装软件包记录找要删的配置，所以漏了它。PassWall2 → OpenClash 后它还在（6350 字节，12-02，`remote_dns` 9.9.9.9）；
   换回 PassWall2 后它原样被用上（前后 SHA-256 都是 `59d79add…`，而软件包自带的默认配置是 `remote_dns` 1.1.1.1）。
   确认框说“删除它的配置……不保留备份”，实际旧设置在下次装回时回来。修法待定：安装扩展时记下 `/etc/config` 里新出现、
   不归任何软件包的文件（安装脚本生成的配置），写进扩展记录，换装时一起删除；卸载仍按“修改过的配置文件会保留”。

观察：
- 扩展页的状态行在中文页面里显示英文（`upload-extension.fusion-ext.zip is checked`、`passwall2 26.11.23-3 is installed; openclash was removed
  and its configuration deleted`），与更新页的 “up to date” 同类。
- 打开扩展页时也先用默认地址（GitHub）检查一次，与第 4 步更新页的现象相同。
- 点“恢复默认”（重复点了一次）后设备上的设置已删除，但输入框仍显示本地地址，也没看到“扩展索引地址已保存”的提示；刷新页面后显示默认地址。
  页面代码在保存成功后会提示并重新取状态；排查时内置浏览器的脚本工具自身也超时，原因没有查清，不算确认的缺陷，下一轮换一个浏览器复核。

**问题 3、4、5 的修复**（维护者 2026-12-06 让第 7 步和这些修复同时进行；三项都只有离线验证，实机复测放在下一个构建）：

- 问题 3：`remote` 包规定取主机密钥的算法顺序，与参考实现（paramiko）相同：ed25519 优先，然后 ECDSA、RSA。图形界面核对页取密钥和之后每次登录
  用同一顺序，设备有 ed25519 密钥时显示和绑定的都是它（原来 Go 的默认顺序取到 RSA）。说明里的命令随显示的密钥类型变：ed25519、rsa、ecdsa
  各对应 dropbear 的密钥文件，别的类型列出全部密钥。测试：一个先加 RSA、再加 ed25519 密钥的 SSH 服务，取到的是 ed25519，用它绑定登录成功；
  各类型的命令和两种语言的说明。对照的假设备只有 ed25519 密钥，算法顺序不改变录下的结果。
- 问题 4：只能填 ASCII 的 14 个输入框（各处密码、OpenWrt 和无线 ADB 地址、分区大小、确认词、热点密码、APN）有焦点时，Windows 上用
  `ImmAssociateContextEx` 关掉窗口的输入法，焦点离开后恢复默认；IMM 调用经 Gio 的 `Window.Run` 在窗口线程上执行（Gio 等一帧时也处理这类调用，
  不会互相等待；Gio 自己的输入法处理遇到没有输入上下文时直接返回）。所有系统上，这些框把全角字母、数字、符号和全角空格转成半角，
  其他字符去掉并提示“这里只能输入英文字母、数字和符号”。热点名称和文件路径保留输入法。测试：用 Gio 的编辑事件模拟输入法输入（原来的测试要求
  中文能进热点密码、APN 和 SSH 密码，按这次的决定改写），中文被去掉并提示、全角转半角、焦点进出时输入法开关的状态；字段清单与页面一致。
- 问题 5：换装时要删的 `/etc/config` 文件，除了软件包自带的，还有被卸载的软件包在自己的配置文件清单（`/lib/apk/packages/<包名>.conffiles`，
  随软件包安装）里声明的；还装着的别的软件包自带或声明的同名文件不删（base-files 声明、系统生成的 `network` 这类）。PassWall2 上游
  Makefile 的 conffiles 声明了 `/etc/config/passwall2`，文件由它的 uci-defaults 生成。依据来自软件包本身，不改扩展记录，已装的扩展也适用。
  B25 镜像里 22 个软件包带清单，`block-mount` 声明而不自带 `/etc/config/fstab`，是同一种情况。测试：假 apk 随软件包装上清单；换装删除声明的
  `alpha-made`，留下另一个包也声明的 `net` 和另一个包自带的 `other`；安装失败时声明的文件随旧扩展一起放回。设备上 PassWall2 清单的实际内容
  在下一轮核对。

验证：Windows 上引擎全部包的 go vet 和 go test 通过；构建机上 `test_mu300_ext`、`test_fusion_extensions`、`test_fusion_update`、
`test_update_kept_conffiles` 共 84 个通过（8 个跳过，与之前相同）；对照总包 `10bbe383…`（与问题 1 修复后相同，`mu300-ext` 不在对照总包里），
156 个场景两层全部相同。第一次跑时构建机磁盘已满（可用 0），`test_fusion_update` 的 12 个用例因“空间不足”失败；维护者同意后删除了 83 个
G3–G6 的旧对照工作目录（约 800G），重跑全部通过。

## 第二次上机：R3 前上游复查带来的验收项（2026-12-06）

以下改动在上游复查后按建议做了（`work/upstream-review-r3/REPORT.zh-CN.md`，台账 U1、P1–P3），只有离线验证，在第二次上机时验收。

| 用例 | 做法 | 通过标准 |
|---|---|---|
| H1（#511）验收 | 驱动去掉了 AP/GO 模式的 IPv6 门槛（提交“Send unicast IPv6 to stations that had no DHCPv4 exchange”）。手机连热点后改成静态 IPv4（或关掉 IPv4），在设备 AP 接口抓包，并在手机上 ping6 设备的链路本地地址和外网 | 邻居应答到达手机，ping6 通，dmesg 里没有 `ipv6 ethhdr->h_proto` |
| H1 回归 | 普通 DHCP 客户端（IPv4 和 IPv6）、一台只有 IPv4 的客户端；热点下载测速，和第一次上机比较 | 都能上网，吞吐与第一次上机相当，没有新的 WCN 报错 |
| 软件包升级（P1） | 读 `/usr/share/mu300/package-upgrades.json`；打开软件包页面看“可升级” | 记录里的每个包都在 `openwrt/package-upgrades.json` 里，版本相同（构建时新加的包直接装成新版本，不计入记录）；可升级的只剩 ucode 一组 8 个，以及清单审阅日之后官方源新出的版本 |
| LuCI 页面 | 无线设置（频宽选项、加密选项，5 GHz 自动信道下新出现的“排除 DFS 信道”）、备份与刷机页、信道分析、防火墙、软件包、终端、网页在线升级 | 页面正常；频宽和加密仍按本机能力过滤；刷机页只有备份和恢复；信道分析仍是停用页；“排除 DFS 信道”这个开关没有实际作用（信道为自动时本来就排除 DFS），记下它的显示 |
| ucode 暂缓（P2） | `apk list --upgradable` | 列出 ucode 一组；不要在这一轮升级 ucode |
| Aurora 1.4.3（P3） | 登录页、出错后的通知、侧栏导航、“Aurora 主题设计”页 | 登录正常；通知能关掉；导航和配置页正常 |

U30 Pro、F50 Pro 的预备根要用 `u30pro-package.py rebuild-root` 重建一次（依赖记录新增了升级清单的哈希），仍只有离线验证。

## U30 Air 第二次上机（R3 验收，计划）

包是 rc1 的签名版。2026-12-07 维护者同意签名：四个包和一份只在本地上机用的版本索引，用发布密钥 `mu300-fusion` 签名，
放在 `/srv/fusion/t-ext/release/rc1-signed/`；未签名的 rc1 不变，签名版只多了 `fusion-bundle.json.sig`。

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `MU300-fusion-1.2.0-windows-x64.zip` | 94,276,678 | `ab474404b5b83a29f7eec4dddbb7c99b2c1a9c814634d05ec9afed5a732e4eaf` |
| `MU300-fusion-1.2.0-macos-arm64.zip` | 97,573,415 | `f1c3169d731d6be6b29eea4048142003bf10ffbe6cd71d71703327603dd34580` |
| `MU300-fusion-1.2.0-linux-x64.zip` | 94,703,308 | `86fc1dfd149fc9dfd5924bc3bfa5e91858cc359a9e45237f563773b9ecf8ce04` |
| `MU300-fusion-1.2.0-device-update.zip` | 79,551,552 | `540a9adc25ff727cc66103c225301bacea0d341362a6cb1be57eac92c11b41b5` |
| `fusion-index.json`（说明写明只用于本地上机、不发布） | 1,042 | `57fb950fe3deff73648575bc48040272513b555dbddb45e8108f4f43d4635d7e` |
| `fusion-index.json.sig` | 314 | `a9171cbe31808cdbd87e7c1ac18b8c9d3becdfdf2fe24cd0bf1b2d581515dc8f` |

- `fusion-release.py check` 对整个目录（四个包、索引、扩展合集 `218e331c…`）通过；`ssh-keygen -Y verify` 对四个包和索引都报告签名正确。
- 签名版 Windows 包里的 `fusion-install.exe --check` 在没有设备时只检查包：签名者 mu300-fusion，三个机型的镜像都已校验。
- 从签名的设备升级包拼出的 mu300 根文件系统有 2583 个文件（`work/g5/hw/out/expected-rc1.txt`），升级后逐个和设备比较。
- 验收通过时，这四个签名包就是发布的包，不再重新构建；正式的版本索引另写说明，另外签名。

起点：第一次上机第 7 步之后的 B25。维护者报告图形界面的保留数据重装（导入离线扩展合集，写 OpenWrt 分区时断开一次 USB）正常完成；
先只读核对，并和重装前记下的状态（`b25-pre-reinstall`）比较，作为第 7 步的结果。

| 步 | 内容 | 入口 | 复测 |
|---|---|---|---|
| 1 | 只读：版本、扩展、数据卡；与重装前的状态比较；系统文件与 B25 镜像比较 | 命令行（SSH） | 第一次第 7 步 |
| 2 | 确认 B25 上有 Aurora 软件源和公钥（没有就用收件箱的“添加 Aurora 更新源”加上），作为问题 1 的复测起点 | 设备网页 | — |
| 3 | SSH 升级 B25 → rc1。核对页应显示 ed25519 主机密钥，说明里的命令是 ed25519 的那一条；中文输入法下在密码框、确认词里输入，输入法应关闭，全角转半角 | Windows 图形界面（维护者操作） | 3、4 |
| 4 | 升级后核对：设置和起点比较、PassWall2 重装、htop 装回、系统文件与 rc1 镜像比较、整套检查；Aurora 软件源和公钥保留；软件包升级记录、“可升级”只剩 ucode 一组；LuCI 页面和 Aurora 1.4.3 | 命令行（SSH）、设备网页 | 1、P1–P3 |
| 5 | 命令行回退到 B25；再从设备网页在线升级到 rc1（电脑上放签名的设备升级包和本地索引），完成后恢复默认地址 | 命令行、设备网页 | — |
| 6 | 扩展换装：PassWall2 → OpenClash（在线索引），`/etc/config/passwall2` 应被删除；OpenClash → PassWall2（上传离线合集），PassWall2 用回软件包的默认配置 | 设备网页 | 5 |
| 7 | 无线 ADB 只读检查和计划；Linux 版在 WSL 里经无线 ADB 和 SSH 只读检查 | 命令行（Windows、Linux） | 第一次第 8 步 |
| 8 | 卸载 rc1 再全新安装：先看计划，任何会清空 Android 数据或有变砖风险的选项都先停下来问；装完用 `mu300-data-sim apply 1` 把数据卡设回 SIM2 | 命令行 | 第一次第 9 步 |

另加的用例照前两节的表做：H1 验收和回归（一部手机）、H2（5G SA 和 LTE）、H3（在设备旁）、I1、X1-507（给收信号码，每条发送先确认）、
X1-501（在设备旁断电、开机）。X1-498 的计数在整个上机期间持续记录，第 8 步之前读一次。迁移没有第三方固件的样本，仍只有离线验证。

## U30 Air 第二次上机（结果）

记录和日志在 `work/g5/hw-rc1/out/`（仓库忽略），比较方法与第一次上机相同（`work/g5/hw/` 的脚本）。

**第一次上机第 7 步没有做成**（2026-12-07 11:50 查明）：设备在安卓里，已开机 14 小时（12-06 21:53 起，开机原因 `reboot,shell`）。
OpenWrt 分区 mmcblk0p76 的文件系统建于 12-02 18:26（R2 安装），最后挂载 12-06 17:34，之后没有被清空或重写；电脑上各处 `fusion-state`
在 12-06 21:00 之后都没有新记录。设备默认从安卓启动，OpenWrt 只用 misc 的启动选择临时启动；21:53 那次重启没有这个选择，所以进了安卓。
维护者记不清当时图形界面的结果，按“没做完”处理，重装改在本轮第 6 步之后用 rc1 做（重装会清掉后面复测升级要用的设置）。
另：安卓下电脑认不出 USB ADB（没开 USB 调试，设备管理器里有一个 0:30 起的“未知 USB 设备（端口重置失败）”），进入 OpenWrt 后 USB 网络立即可用，线没有问题。

**回到 OpenWrt**（12:25）：电脑连设备热点 `ZTE_288C1A`，经无线 ADB（192.168.0.1:5555）用 B25 自己的命令行安装器
`--boot-openwrt`：计划只改 misc 的启动选择、默认启动仍是安卓、不需要修复启动镜像；确认后 44 秒完成。电脑上网仍走以太网（接口优先级 20，WLAN 35）。

| 步 | 结果 |
|---|---|
| 1 只读 | B25 的 `/etc/config`、扩展记录、world 和 `/root` 共 28 个文件与重装前（12-06 21:52）全部相同；系统文件 2544/2585、“其他”4 项与第一次上机第 5 步相同；PassWall2 36/36、htop、数据卡 SIM2 已联网。主机密钥 ed25519 `SHA256:S+gkN320…`、RSA `SHA256:ADBOMZZP…` |
| 2 Aurora 源 | 设备上原本没有（上次升级丢的）；收件箱“添加 Aurora 更新源”后 `customfeeds.list`（`63c0a83e…`）和 `eamonxg.pem`（`b1ca40fd…`）写入，均为 0600 |
| 3 图形界面升级 B25 → rc1 | 维护者操作 rc1 的 `Fusion-Installer.exe`。核对页显示 ed25519 `S+gkN320…`，说明里的命令是 `dropbear_ed25519_host_key` 那一条（**问题 3 已修**）；中文输入法下进入密码框、确认词框时输入法自动关闭（**问题 4 已修**） |
| 4 升级后核对 | 软件源和公钥保留，SHA-256、权限和时间与升级前相同（**问题 1 已修**）；设置 25 个相同，world 和扩展记录变化（重装扩展）；PassWall2 36/36 用保留的副本重装，htop 开机 30 秒后装回；系统文件 2544/2583，“其他”是已知 4 项加按设计保留的 `customfeeds.list`；整套检查 27 节返回码与第一次上机相同 |
| 4 软件包（P1、P2） | 升级记录 26 个包，版本都与 `openwrt/package-upgrades.json` 相同；“可升级”14 个：ucode 一组 8 个（暂缓），以及 PassWall2 扩展合集自带的 6 个 LuCI Lua 库（`luci-compat`、`luci-lib-base/ip/jsonc/nixio`、`luci-lua-runtime`，26.331 → 26.339，不在镜像里，设备的扩展记录列着它们） |
| 4 Aurora（P3）和 LuCI | Aurora 1.4.3（作者源最新也是 1.4.3），登录、通知关闭、侧栏导航、设计工作台正常；无线频宽 20/40/80 MHz、模式 Legacy/N/AC、加密无 WEP 和企业级、保留 WPA3；5 GHz 自动信道时出现“Exclude DFS channels”（默认勾选，标题和说明未翻译成中文）；刷机页只有备份和恢复；信道分析未注册（404）；防火墙、软件包、系统更新、扩展包、PassWall2 页面正常 |
| 5 命令行回退到 B25 | 35 秒（含重启）；设置 28 个文件与升级前相同，软件源、公钥、htop、PassWall2 都在 |
| 5 网页在线升级 B25 → rc1 | 电脑 18080 放签名的设备升级包和本地索引；检查显示 fusion-1.2.0、2026-12-07、75.9 MB、本地上机说明；点击到回到 rc1 约 85 秒。设置 24 个相同（world、扩展记录、更新源变化），PassWall2 36/36，htop 装回，系统文件 2545/2583、“其他”4 项，整套检查返回码相同。**软件源和公钥丢失**：网页升级用正在运行的系统自带的更新器（`fusion-update` 加载本机的 `mu300-update`），这次跑的是 B25 未修的那份；电脑端升级上传新包的更新器，所以保留 |
| 5 恢复默认 | 更新页“恢复默认”后提示已保存、输入框立即变回默认地址、设备上的 `source` 已删除 |
| 6 PassWall2 → OpenClash（在线索引） | 约 25 秒；`/etc/config/passwall2`（`59d79add…`，`remote_dns` 9.9.9.9，不归任何软件包，由 `luci-app-passwall2.conffiles` 声明）和 `passwall2_server`、`sing-box`、`/etc/sing-box`、`/usr/share/passwall2` 都删除（**问题 5 已修**）；OpenClash 29/29，服务已启用 |
| 6 OpenClash → PassWall2（上传离线合集） | 选文件仍由测试代办（设备从电脑取合集放到内存、临时链接到网页根目录，页面同源读出放进选择框），上传、校验、安装走页面原来的代码；约 25 秒。`/etc/config/passwall2` 与软件包默认配置 `0_default_config` 相同（`8e3cad59…`，`remote_dns` 1.1.1.1），旧设置没有回来；OpenClash 的配置、`/etc/openclash`、`/usr/share/openclash` 和服务都删除；临时文件已删 |

发现：

6. **软件包升级记录多列了两个镜像里没有的包**（确认的缺陷）：`owut` 和 `luci-app-attendedsysupgrade` 在记录里，设备上没有装。
   `build-rootfs.sh` 先按清单升级并写记录，之后才 `apk del luci-app-attendedsysupgrade attendedsysupgrade-common owut`（整盘刷机的在线升级）。
   设备运行不受影响；发布说明的升级表由这份记录生成，会多出这两行。
7. **网页在线升级从旧版本出发时，自己加的软件源和公钥仍会丢**（设计如此，不是 rc1 的缺陷）：已发布的 1.1.0 在网页上升级到 1.2.0 时用 1.1.0 的更新器，
   问题 1 的修复从 1.2.0 起的网页升级才生效；电脑端升级不受影响。需要写进发布说明。
8. 观察：rc1 图形界面升级后、整套检查之后，网页终端的 ttyd 已退出（procd 记录退出码 139，没有重启），终端页空白；前台手动运行正常。
   ttyd、libwebsockets、libuv 在 B25 和 rc1 里逐字节相同；回退到 B25 后、网页升级回 rc1 后（含又一次整套检查）都正常运行，没能复现。
9. 观察：上传 67 MB 合集之后，内置浏览器里的扩展页不再发出任何请求（设备上看不到来自电脑的 HTTP 连接，页面的 RPC 8 秒不返回），
   刷新后恢复，“恢复默认”随即正常。第一次上机“恢复默认后输入框不刷新”是同一现象。只在内置浏览器里见过，以后用普通浏览器复核。
10. 观察：OpenClash 卸载时，它自己的卸载脚本在内存盘留下 `/tmp/openclash`、`/tmp/openclash_ui`（约 75 MB，配置和数据副本），重启后消失。
11. 观察：系统更新页、扩展页的状态行仍有英文（`up to date`、`... is installed; reboot to start it`、`the extension catalog is verified`），与第一次上机相同；
    设备连 GitHub 时好时坏（更新索引一次成功，扩展索引和两次手动下载 20 秒超时）。

另加的用例：

| 用例 | 结果 |
|---|---|
| Linux 版（WSL） | rc1 的 Linux 包在 WSL 里 `--check` 只检查包通过；经 SSH 读出回退计划（当前 rc1，可回退到 B25），没有确认。经无线 ADB 的检查放到设备进安卓时 |
| H2（#496） | 每种制式：设备本机 curl 20 次、电脑经设备（`--interface 192.168.77.200`）10 次，各 2 MB，`speed.cloudflare.com`。5G SA（n41，SINR 约 0）：19/20、10/10，失败一次是 60 秒内没建立连接；LTE（“网络锁定”页切“仅 4G”，B3/B8）：19/20、10/10，失败一次是 TLS 握手时对端重置连接（curl 35）。两种制式都没有 `bad_record_mac`，不需要对照原厂安卓。测完切回“自动”，EN-DC 和开机自动应用与原来相同 |
| H1 回归 | 手机经 DHCP 连热点（13:55），拿到 IPv6 全局地址；设备 ping 手机链路本地 IPv6 4/4、全局 IPv6 4/4、IPv4 3/3 |
| H1 验收（#511） | 手机改静态 IPv4（192.168.77.50）后关开 Wi‑Fi 重新关联（13:58:08），之后没有 DHCP 记录。设备 ping 手机：IPv4 3/3、链路本地 IPv6 单播 4/4、新的全局 IPv6 3/3，组播 ping 有手机应答，dmesg 没有 `h_proto`。手机侧换用其他 IPv6 测试网站可用（`ipw.cn` 本身没有地址记录，公共 DNS 也查不到）。设备上没有 tcpdump，没有为此安装（会记成自装软件包），改用邻居表和单播 ping |
| X1-501 | 关机前把 `network.wan.auto` 设为 0；14:11:37 关机，约 14:22 开机（约 10 分半），开机时 WAN 没有启动、没有默认路由，设备时间与电脑相差 1 秒以内（`sysfixtime` 从 RTC 读取；本机 RTC 有电池，RTC 掉电的情形测不到）。之后删除 `auto` 恢复，SIM2 立即联网。插 USB 会让电脑可能经设备出网，所以这段改用电脑 Wi‑Fi 连设备热点检查 |
| H3（#491/#494） | 上面那次是电池开机，数据卡仍是 SIM2。补做：插着 USB 关机（14:24:50），充电画面下长按开机，rc1 起来后保存和实际的数据卡都是 SIM2，1 分钟内联网 |
| X1-498 | rc1 网页升级后这次开机的 42 分钟里 `sipa overflow` 45 条：开机约 2 分钟时一批，其余在 H2 批量下载的第 34–40 分钟；网络恢复程序没有触发。保留数据重装后那次开机 13 分钟里 27 条，同样没有触发 |
| X1-507 | 维护者这次没有条件收发短信，只有离线验证（`tests/test_sms_pdu_emoji.py`） |

重装、无线 ADB、卸载和全新安装：

| 步 | 结果 |
|---|---|
| 切到安卓 | 经 SSH 执行网页“切换到 Android”同一入口（`action os android`）；安卓下没开 USB 调试，电脑 Wi‑Fi 连安卓热点走无线 ADB（192.168.0.1:5555） |
| 7 无线 ADB | Windows 版 `--check` 和 Linux 版（WSL，包内 adb）`--check` 都通过：安卓、eMMC、OpenWrt 分区 mmcblk0p76、userdata 18.95 GiB；设备的 adbd 一次只接一个无线连接，两边轮流连接。命令行 `--reinstall-part` 先问热点名称和 APN，没有回答，停在提问处 |
| 重装（第一次上机第 7 步重做） | 维护者用 rc1 图形界面经无线 ADB“保留数据重装”，14:46–14:54；14:47:06 断开电脑 Wi‑Fi 时报 `ADB 命令失败：connect failed: closed`，转为等待设备重连，14:47:39 继续，之后写入、重启、校验完成。断网落在准备与备份阶段，写 OpenWrt 分区时的中断这次没有覆盖。没有导入扩展合集（维护者确认），所以没有扩展。版本 rc1，设置是新的（主机名 U30Air），数据卡回到 SIM1，`mu300-data-sim apply 1` 后 SIM2 联网；系统文件 2556/2583（首次启动改的 4 个设置、19 个首次启动脚本、已知 4 项），软件包数据库与镜像相同；整套检查 27 节返回码相同（第一次经热点跑时，检查关热点断了电脑的连接而中止，热点本身随即恢复，改经 USB 重跑） |
| 卸载 | 计划：删除 mmcblk0p76（4 GiB），userdata 18.95 → 22.95 GiB，回到安卓后标记旧 Magisk 模块 `mu300_linux_switch` 删除、删旧安装器的三个文件；维护者同意后 15:08–15:13 完成（两次重启离线卸载）。之后 userdata 22.95 GiB、可用 17.76 GiB、数据在，三个文件已删；`/data/local/tmp/mu300-desktop-*` 按设计保留（启动链备份） |
| 全新安装 | 计划：新建 4 GiB 分区，userdata 在线缩回 18.95 GiB，PassWall2 放进镜像首次开机安装，不需要清空安卓数据；维护者同意后命令行 15:30–15:37 完成（在线缩小、安卓重启、写入校验、重启进 OpenWrt、校验）。mmcblk0p76 正好 4 GiB，mmcblk0p75 18.95 GiB；PassWall2 15:36:46 装上 36/36；数据卡回到 SIM1，`mu300-data-sim apply 1` 后 SIM2 联网；系统文件 2549/2583（首次启动的 8 个设置和账户文件、PassWall2 的软件包数据库 3 项、已知 4 项） |

12. **图形界面的日志把终端控制字符显示成方块**（确认的缺陷，G 阶段的 Go 图形界面）：重装时 `mke2fs` 的进度行靠退格符原地刷新
    （`0/16□□□□□□ done`），备份块列表前是制表符（`□32768, 98304…`）。`gui.Model.log` 原样追加，Gio 的字体没有这些字形。命令行在终端里正常。
    第一次上机只做了升级和回退，不运行 `mke2fs`，所以没出现。

| 项 | 结果 |
|---|---|
| I1 | 全新安装（在线缩小 userdata）后，设备上连续 ping 223.5.5.5 15 分钟（15:41:42 起）：900/900，丢包 0%，平均 45 ms、最大 543 ms |
| 最后的整套检查 | 经 USB（电脑到设备走 USB 接口，优先级 20；WLAN 35），27 节返回码与第一次上机相同 |
| X1-498 | 全新安装后这次开机 29 分钟里 `sipa overflow` 18 条，网络恢复程序没有触发；整轮没有看到下行断流 |

**第二次上机结论**：rc1 在 U30 Air 上完成了计划的全部步骤：图形界面和命令行经 SSH 升级、回退，网页在线升级，扩展在线和离线换装，
经无线 ADB 的检查（Windows、Linux）、保留数据重装、卸载和在线缩容的全新安装。第一次上机的问题 1、3、4、5 都已修好；#511 的驱动修复、
#496、#491/#494、#501 和 I1 验收通过；X1-507 只有离线验证。新发现两个确认的缺陷（6：升级记录多列两个包；12：图形界面日志显示控制字符），
都不影响设备运行；另有设计限制 7（从旧版本网页升级仍丢自加软件源，写进发布说明）和观察 8–11。V50、U30 Pro、F50 Pro 和 macOS 仍只有离线验证。

> 2026-12-15 更正：这里 #496 的“验收通过”只覆盖 H2 当时的做法，即 HTTPS 下载。dikeckaan/mu300-linux#577、#581 表明出错的是紧跟
> 另一个包发出的上行小包（IP 长度 ≡8 mod 16，TLS 1.3 握手后立即发请求），下载碰不到。之后的轮次 H2 改为：设备本机直接经 sipa_eth0
> 跑 TLS 1.3 握手后 0 ms 和 2 ms 发请求、TLS 1.2 对照，`tx_tail` 开和关各一次，记下 `tx_tail_count`；另加设备本机的 IPv6 TCP 上传
> 下载和电脑（不带 TCP 时间戳）经设备下载，见 [SIPA 数据通路](SIPA-DATAPATH-20261125.zh-CN.md) 2026-12-15 的补充。

## rc2 的修复（2026-12-07）

维护者 2026-12-07 决定“修好出 rc2”，并要求扩展卸载后不留多余文件（观察 10 改为缺陷）：

| 问题 | 修复 | 测试 |
|---|---|---|
| 6 升级记录多列两个包 | `build-rootfs.sh` 删除整盘刷机的 `luci-app-attendedsysupgrade`、`attendedsysupgrade-common`、`owut` 挪到最后一次 `apk add` 之后、升级计划之前，记录只写镜像留下的包（9157cb43） | `test_package_upgrades` 检查顺序且只删一次 |
| 10 OpenClash 卸载后在 `/tmp` 留副本 | `mu300-ext` 换装和 `remove` 在 `apk del` 前记下 `/tmp` 顶层已有的条目，之后删掉新出现的文件、目录和链接（隐藏条目、管道、套接字不动），删了什么写进输出和系统日志；不针对某个扩展。OpenClash 的 pre-deinstall 把配置、`/etc/openclash`、界面和 PAC 复制到 `/tmp`，post-deinstall 不删：占约 75 MB 内存到重启，重启前再装回会恢复已删除的设置（80584c1d） | fake apk 加卸载脚本钩子；`test_mu300_ext.Switch` 新用例：换装和卸载删掉脚本留下的副本，原有的、隐藏的和管道留下 |
| 12 图形界面日志显示控制字符 | `gui.TerminalText`：退格左移、回车回到行首后覆盖，制表符到 8 的倍数，转义序列和其他控制字符去掉，行尾空格去掉；`Model.log` 统一经过它（19765148） | `TestTerminalText`（mke2fs 实际输出等 14 例）、`TestLogShowsWhatATerminalShows` |

Windows 上引擎全部包 go vet、go test 通过；构建机上 `test_mu300_ext`、`test_package_upgrades`、`test_fusion_extensions`、
`test_update_kept_conffiles`、`test_stock_upgrade_disabled` 共 75 个通过（9 个跳过：需要真实扩展包和镜像的几组）。

## 候选版 rc2（2026-12-07，1ac4e4f3）

构建机 `work/g5/rc-build.sh 1ac4e4f3 rc2 <CI 产物> keep`：CI 运行 47779982902 的 macOS、Linux 程序（`fusion-host-set.py fetch-ci`），
新的主机程序集 421172a（installer/engine 的 tree），U30 Pro、F50 Pro 的预备根沿用，16:27–16:42。签名（维护者 2026-12-07 同意）：

| 文件（`/srv/fusion/t-ext/release/rc2-signed/`） | 字节 | SHA-256 |
|---|---|---|
| `MU300-fusion-1.2.0-windows-x64.zip` | 94,278,153 | `13ceafd41674051e21548743ec32a23a7e8bf3662f66a6e70de9a2fe89c0273c` |
| `MU300-fusion-1.2.0-macos-arm64.zip` | 97,575,374 | `182077bbe2a951cfeadb95adb06f78129da1cd993b3289473ffa56f4fddb3cc6` |
| `MU300-fusion-1.2.0-linux-x64.zip` | 94,704,346 | `dfef4c0480e0dc9bb3b79f92d0882b6c8646f99b21256daed71ca9dc1638f32b` |
| `MU300-fusion-1.2.0-device-update.zip` | 79,552,098 | `6523df2108202383704a3bdf28246d061f529452c7b071afa4766057ac4a6724` |
| `fusion-index.json`（只用于本地上机） | 1,042 | `d22f4dae3348c92a3e8870e71159b50a2f0741aaa323edc622a68d5025f9284e` |

- `fusion-release.py check` 通过，`ssh-keygen -Y verify` 五个签名都正确；Windows 包 `--check`：三个机型镜像已校验
  （mu300 `mu300-fusion-1.2.0-r20261207.083725-g1ac4e4f3-sbb3a267a`）。
- 与 rc1 比较 MU300 根文件系统（2583 个文件）：只有 `opt/mu300/bin/mu300-ext`、`usr/share/mu300/package-upgrades.json`、
  `etc/mu300/image-version`、`etc/mu300/release.json` 和构建日志 `tmp/log/apk.log` 不同，软件包数据库相同。
- 软件包表（`package-upgrades.py notes`）只变两行：`luci-app-attendedsysupgrade`、`owut` 只属于 U30 Pro、F50 Pro（这两款镜像保留它们，
  网页入口由 `disable-stock-upgrade` 停用；命令行仍可用，MU300 则删除。两款机型都有 OpenWrt 自带的 sysupgrade，这次没有变化，以后统一处理）。

上机复测（U30 Air）：

| 项 | 结果 |
|---|---|
| 装上 rc2 | 版本号与 rc1 相同，不能升级；维护者用 rc2 图形界面经无线 ADB“重装已有内置分区”（只清空 OpenWrt 分区及设置，Android 数据不变），16:49–16:55，版本 `…-g1ac4e4f3-sbb3a267a`。没有导入扩展合集（记录里没有扩展），PassWall2 改在设备上用 `mu300-ext install` 装 |
| 6 升级记录 | `/usr/share/mu300/package-upgrades.json` 24 个包，没有 `owut`、`luci-app-attendedsysupgrade`，设备上也没有这两个包 |
| 10 `/tmp` 残留 | 签名扩展包经 SSH 放到 Linux 分区。PassWall2 → OpenClash：`/tmp` 没有新增；OpenClash → PassWall2：输出和系统日志都写“已删除卸载 OpenClash 时留在 /tmp 的文件: /tmp/openclash /tmp/openclash.bak /tmp/openclash_ui”，换完 `/tmp` 没有新增、共 252K（rc1 时留下约 75 MB）。测试文件已删 |
| 12 日志控制字符 | 维护者没有留意界面；从这次重装记录（debug.ndjson）取出 mke2fs 的原文，用 rc2 的 `gui.TerminalText` 处理后没有控制字符，离屏渲染进度页：原样显示是方块（与第二次上机的截图相同），处理后是 `done` 和缩进 |

另：重装后数据卡回到 SIM1，`mu300-data-sim apply 1` 后 SIM2 联网。

## rc3 的修改（2026-12-07）

维护者 2026-12-07 要求第一版正式包尽可能完善，选了全部四项（中文状态和 DFS 翻译、重启后的状态、Pro 镜像去掉整盘升级、按新 LuCI 依赖重建扩展），
四个代理扩展都发；发布形式为各系统的安装工具、系统包、扩展合集和每个扩展的单独包，并要求设备网页能上传系统包更新：

| 项 | 修改 | 测试 |
|---|---|---|
| 更新和扩展页显示英文消息（第二次上机） | `fusion-update` 每条完成和失败消息另写中文 `message_zh`（63 处 `fail`、各 `status ... done`），中文页面显示它；停止的操作两边都写“已中断”（002ecdcd） | `test_fusion_update`：失败消息带中文、页面显示的每条消息都有中文；`test_fusion_update_page`、`test_fusion_extensions_page`；浏览器测试 |
| 重启后仍显示“重启后生效” | `update.uc`：升级、上传升级或回退已完成，记录时间早于本次开机，且版本就是正在运行的系统时加 `rebooted`，页面写“已安装并重启 · 正在运行 版本”（回退写“已回退并重启”）（002ecdcd） | `test_fusion_update_page` 的重启前、重启后、回退、别的版本四种；浏览器测试 |
| 网页上传系统包 | 系统更新页新增“上传系统包”：文件经 cgi-io 只能写到 Linux 分区上固定的 `/mnt/mu300-disk/.fusion-update/upload-system.zip`；`fusion-update inspect-file` 按 `apply --bundle` 的规则校验（签名、本机型、比已装的新），不合格的删除并写明原因；通过后列出版本、签名者、大小，确认两次后 `apply-file` 安装（大小和修改时间须与校验时相同），装完或失败都删除上传的文件（002ecdcd）；命令开始时上传区的按钮也立即停用（370839ef） | `test_fusion_update`：校验后安装并删除、不是更新的签名包被拒绝并删除；`test_fusion_update_page`：ACL 只开放 6 个方法和这一个文件，没上传、没校验、换了文件都拒绝；浏览器测试：只写固定位置、校验、两次确认、未校验的文件只能再校验 |
| 无线页“Exclude DFS channels”未翻译 | 应用自带的 `mu300.zh-cn.lmo` 补这两条（luci-i18n-base-zh-cn 26.339 没有），LuCI 加载所有 `*.zh-cn.lmo`（b891095f） | `test_mu300_i18n` 新用例 |
| U30 Pro、F50 Pro 镜像保留整盘升级 | `u30pro-package.py` 在升级软件包前删除 `luci-app-attendedsysupgrade`、`attendedsysupgrade-common`、`owut`（不跑卸载脚本），并检查确实删掉；依赖记录写 `removed`，所以预备根要重建（1cc9411d） | `test_package_upgrades` 新用例；rc3 构建的 Pro 发布检查 |
| 扩展带的 LuCI 库落后（第二次上机：6 个可升级） | 四个扩展按 1.2.0 镜像和当前软件源重建，上游锁定不变：PassWall2 build 4，OpenClash、Nikki、HomeProxy build 2（551439d4） | `test-extension-build` |
| 发布只带扩展合集 | `fusion-release.py check` 还要求合集里的每个扩展包放在旁边（同样字节，不多不少），`publish` 一起上传（e627a8e3） | `test_fusion_release` 新用例 |

构建机上 `test_fusion_update`、`test_fusion_update_page`、`test_fusion_extensions_page`、`test_fusion_extensions`、`test_mu300_ext`、
`test_mu300_i18n`、`test_package_upgrades`、`test_stock_upgrade_disabled` 共 136 个，1 个失败：`test_fixed_commands_only` 的期望里少了两个上传命令，
补上后（0b59af62）与 `test_fusion_release` 一起重跑 23 个通过。Windows 上浏览器测试 `fusion-update-browser.py`、`fusion-extensions-browser.py`
各 6 轮（中英土，360/1280 px）通过，`test-extension-build` 37 个通过。

## 候选版 rc3（2026-12-07，370839ef）

构建机 `work/g5/rc-build.sh 370839ef rc3 <CI 产物>`（主机程序集 421172a 沿用，installer/engine 没变；U30 Pro、F50 Pro 的预备根按新的
`removed` 重建），18:05–18:24。三份镜像（`work/g5/bundle-rootfs.py` 用安装器的 `fusion_components.compose` 从设备升级包还原）：
MU300 254 个软件包，U30 Pro、F50 Pro 各 253 个，都没有 `owut`、`luci-app-attendedsysupgrade`、`attendedsysupgrade-common`，LuCI 都是
26.339.72443~397a3fe。rc3-pre（本地分支 `rc3-pre`，c864f229，只改 `release-version`）18:27–18:36。

四个扩展按 rc3 的 MU300 镜像构建、U30 Pro 和 F50 Pro 镜像离线核对（`work/g5/rc3-ext-build.sh`），18:36–18:50，SDK 编译结果复用缓存。
PassWall2 和 OpenClash 带的 6 个 LuCI Lua 库从 26.331.75246~a3a5e96 变为 26.339.72443~397a3fe；Nikki、HomeProxy 不带 LuCI 库。
真实 apk 模拟（`RealPackages`、`RealReinstall`，`work/g5/rc3-ext-real.sh`）在 rc3 和 1.1.0 各三份镜像上都通过：四个扩展都能装，系统整包
重装后配置保留（HomeProxy 2 份配置和 /etc/homeproxy、/etc/sing-box，Nikki、OpenClash 各 1 份，PassWall2 2 份），所以还在 1.1.0
的设备也能从新的扩展索引安装。

签名（维护者 2026-12-07 同意）：

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `MU300-fusion-1.2.0-windows-x64.zip` | 94,252,372 | `39017cafed11dc7268061546d09933c0764a95d736cc7d208254856ea72c5e70` |
| `MU300-fusion-1.2.0-macos-arm64.zip` | 97,549,592 | `38a10576d69360779ff50a64dae2778df0f1e723ad3b21fe2950a1c87018274d` |
| `MU300-fusion-1.2.0-linux-x64.zip` | 94,678,567 | `ceb544fe55452f919cae5fe46e5a331e2868b862ae29843196fe3a117251e379` |
| `MU300-fusion-1.2.0-device-update.zip` | 79,526,318 | `6e0c498c241cf1cf00791068ff40b4953499ccd9342668dd3f8f50f215138f96` |
| `fusion-index.json`（只用于本地上机） | 1,042 | `2d2304742d61b44139e1f68651db69b2fc459b8ba1a336cb7a6b2c105cf157bd` |
| `passwall2-26.11.23-4.fusion-ext.zip` | 36,059,191 | `1fc7ea274236ee3c93ff494d22390ead58a3fb448309fd653eb07c4f32c70188` |
| `openclash-0.48.002-2.fusion-ext.zip` | 31,101,265 | `98ecb993d77cb3f4d65e597b5bb28f1f57ef3a4f874770038bbefd55916c9130` |
| `nikki-1.26.2-2.fusion-ext.zip` | 25,646,562 | `45188790d398c2d2a576fde0003f94f4861eaf6787b382ee365d6beef3997840` |
| `homeproxy-26.275.28698-2.fusion-ext.zip` | 16,244,996 | `1a177bdee64e7769c12f2cfe1081f0ee52ea8ca40ffa2852730dcdcada7cb210` |
| `fusion-extensions.json`（2026-12-07） | 5,092 | `8ac8deef6bf560867e32bf7e042e8470b5b55bb5c40e1b942d1e782fa9728dbe` |
| `fusion-extensions-bundle.zip` | 109,058,278 | `30f73c1e9ca7b55680d025896715eb20ee40404ff1555f83f51a8581e804bf67` |
| `MU300-fusion-1.2.0-rc3-windows-x64.zip`（rc3-pre，只用于上机） | 94,252,324 | `1bcdab422abc88658c883dff12c7517091e13905d9cebda5ce920ddd9b21f5b2` |

- `fusion-release.py extensions-check`、`extensions-bundle-check` 和整个发布目录的 `check`（含新加的单独扩展包）通过，`ssh-keygen -Y verify`
  七个签名都正确。rc3-pre 的 Windows 包 `--check`：三个机型镜像已校验。
- 观察 13：rc3-pre 的 Windows 包刚解开时第一次 `--check`，校验完 mu300、u30pro 后合成 f50pro 时把暂存目录改名为缓存目录失败
  （`rename …\fusion-packages\fusion-100006052\package …: Access is denied.`）；立即重试和另用三个全新的状态目录都通过，没能复现。
  推测是杀毒软件在扫描刚写出的文件（未证实）。安装时同一处失败会在动设备之前停止，重试即可。

## U30 Air 第三次上机（rc3，计划）

rc3 的版本号仍是 fusion-1.2.0。为了在设备上走一遍上传升级，另构建一份只改版本号的 rc3-pre（fusion-1.2.0-rc3，本地分支 `rc3-pre`，
不推送；按版本排序低于 fusion-1.2.0），先装它，再从网页上传真正的 rc3，这样设备最后运行的就是要发布的那份 rc3。

1. 维护者用 rc3-pre 的图形界面“重装已有内置分区”（只清空 OpenWrt 分区及设置），之后 `mu300-data-sim apply 1`。
2. 网页上传：`.txt` 在页面上拒绝；上传 rc3-pre 自己的设备升级包，校验拒绝（版本不比已装的新）并删除；上传 rc3 的设备升级包，
   校验通过后列出版本、签名者和大小，确认两次安装，重启后页面写“已安装并重启 · 正在运行 fusion-1.2.0”，设置保留。
3. 网页回退到 rc3-pre，重启后写“已回退并重启”；再上传 rc3 升回。
4. 中文：更新页和扩展页的完成、失败消息，无线页“排除 DFS 信道”。
5. 扩展：四个扩展的单独包和扩展合集都从网页上传；安装、换装（PassWall2 → OpenClash → Nikki → HomeProxy → PassWall2）、卸载；
   每次看 `/tmp` 没有残留，“软件包”页不再把扩展带的 LuCI 库列为可升级；在线索引（电脑上的本地索引）换装一次。
6. 最后的整套检查经 USB。U30 Pro、F50 Pro（去掉整盘升级）、V50、F50、M3、M3 Pro 和 macOS 版仍只有离线验证。

## U30 Air 第三次上机（rc3，结果，2026-12-07）

| 项 | 结果 |
|---|---|
| 1 装 rc3-pre | 维护者用 rc3-pre 图形界面经无线 ADB“重装已有内置分区”，版本 `…-rc3-…-gc864f229-s36551b30`；`mu300-data-sim apply 1` 后 SIM2 联网。重装时计划页输入 yes 处仍弹出输入法（见下，问题 16） |
| 4 DFS 中文 | 设备无线页的两条原文（`Exclude DFS channels` 和说明）在页面的翻译里都是中文 |
| 4 中文消息 | 打开更新页时自动检查 GitHub 失败（设备连不上 GitHub）：“失败 · 正在获取版本信息 · 无法从 … 下载版本索引”；本地索引：“检查完成 · 已是最新版本”“检查完成 · 有新版本 fusion-1.2.0”；扩展页“检查完成 · 扩展索引已通过校验”“passwall2 26.11.23-4 已安装”“… 已卸载，它的配置已删除”“homeproxy 已卸载” |
| 2 上传 `.txt` | 页面提示“文件名必须以 .zip 结尾”，没有发出上传 |
| 2 上传 rc3 设备升级包 | 79,526,318 字节（`6e0c498c…`）5 秒内上传并校验：fusion-1.2.0、签名者 mu300-fusion、75.8 MB；两次确认框文字正确，开始后全部按钮停用；安装、重启，运行 `…-g370839ef-s87f1dbb5`，标记配置和热点名保留，上传的文件和 `upload.json` 删除，rc3-pre 留作可回退版本 |
| 2 再上传同一包 | “失败 · 正在校验 · upload-system.zip 不是适合本机的、更新的签名 Fusion 发行包，已删除：版本不比已安装的新（旧版本只能通过回退安装）”，设备上文件已删 |
| 3 网页回退 | 确认框正确；约 20:12 回退并立即重启（热点约 20:15 才恢复，维护者一度以为没重启），运行 rc3-pre，后端 `rebooted: true`；页面一打开就自动检查，状态行随即被检查结果替换（重启后的说明只在下一次操作之前显示） |
| 3 在线升回 rc3 | 更新源在页面改成电脑上的本地索引，检查到 fusion-1.2.0，“下载并升级”两次确认，下载、安装、重启，后端 `rebooted: true`，标记和更新源保留 |
| 5 扩展（本地扩展索引） | PassWall2 26.11.23-4 在线安装 36/36，“软件包”页的可升级里不再有 6 个 LuCI 库（已是 26.339）；切换到 OpenClash 0.48.002-2 29/29，删除 PassWall2 的配置和 `/usr/share/passwall2`；上传 Nikki 单独包切换 14/14，OpenClash 的配置、`/etc/openclash`、`/usr/share/openclash` 删除；上传功能拓展包（109,058,278 字节）切换到 HomeProxy 7/7，Nikki 的配置删除；卸载 HomeProxy 后没有扩展和它的软件包。每一步 `/tmp` 都没有卸载留下的文件，上传的文件都已删除 |

新的问题和观察：

14. 观察：回退后“最新版本”仍显示回退前那次检查的结果（“fusion-1.2.0 · 已是最新版本”），而运行的是更旧的 rc3-pre；连不上更新源时会一直留着。检查记录里有当时已装的版本（`installed`），后端可以不给出为别的版本做的检查。正式版修。
15. 观察：每次打开登录页（403）控制台有一条 `"%s/%s.js%s".format is not a function`（`luci.js` 的 `require`），登录正常。待查是 LuCI 26.339 还是主题的问题。
16. 缺陷（已修，0a060b6f）：电脑安装器计划页的确认词（yes、ERASE）和迁移确认（MIGRATE、ERASE）两个输入框不在“只能英文”的名单里，Windows 上不关输入法，全角字母也不转。测试现在要求每个输入框都归入“只能英文”或“可以中文”。
17. 观察：上传单独的扩展包时，页面上的说明是包内清单的英文说明（扩展索引里才有中文说明）。
18. 观察：rc3 之后 OpenWrt 25.12 源上了 libmbedtls21 3.6.8、zlib 1.3.2 和 iwinfo/libiwinfo 2026.11.28，Beta 构建因未审阅而停止；Beta 暂不更新它们（bc6575be、7c426dc6），正式版审阅。

维护者 2026-12-07 决定先出 Beta（fusion-1.2.0-beta，GitHub 预发布，不成为最新版本），剩下的上机项（经 USB 的整套检查、用 Beta 图形界面重装验证输入法）在 Beta 之后继续；发布只附一个“功能拓展包”（扩展合集），不单独附扩展包，发布说明不提扩展的用途。

## 发布 fusion-1.2.0-beta（2026-12-07，7c426dc6）

维护者 2026-12-07 决定：Beta 是第一个对外发布的版本，不考虑旧版兼容，设为 GitHub 的最新版本（不标预发布）；发布只附一个功能拓展包，
说明不提扩展的用途。与 rc3 相比：安装器两处修正（0a060b6f 输入法、9e6f93fc 改名重试），版本号，以及构建当天官方源的变化
（iwinfo 2026.11.28、liblzma 5.8.5、r8152-firmware r3 是新版；curl、OpenSSL、ttyd、libelf、libgio、libgdbm 和 Python 的 zlib 模块
由官方源按 zlib 1.3.2 重新编译，版本号不变；libmbedtls21 3.6.7、zlib 1.3.1、libiwinfo 2026.05.26 暂不更新）。三个机型的镜像里
这些程序和库都能加载（podman 里运行 curl、openssl、ttyd、python3 的 zlib/ssl/lzma，musl 加载库时没有未解析的符号）；iwinfo 的程序文件与
rc3 逐字节相同。构建：主机程序集 96a36aa（CI 运行 47816841837），第一次在打包时因未审阅的升级停止（bc6575be 暂不更新），第二次 Pro
编译同样停止（7c426dc6 加上 libiwinfo20230701、iwinfo），清理第一次留下的暂存后打包，20:51 完成。

| 文件（`fusion-1.2.0-beta` 发布） | 字节 | SHA-256 |
|---|---|---|
| `MU300-fusion-1.2.0-beta-windows-x64.zip` | 94,256,628 | `48e03ceefced3be791469607f3557335076fe305bb41edad6c189a7225f3dd4c` |
| `MU300-fusion-1.2.0-beta-macos-arm64.zip` | 97,553,644 | `90c74cb9f22c382615d14c64e7a5743ba558c1e10784ae6abc527538a9dfc705` |
| `MU300-fusion-1.2.0-beta-linux-x64.zip` | 94,682,754 | `c88f397b271ca32a54c183fe3344eb894d1d41e56795b75656c0af94e8d78f7e` |
| `MU300-fusion-1.2.0-beta-device-update.zip` | 79,530,154 | `1e9dc529de14e0f9aa0041288431ad2ee57cb889fdc76d223366254c55a0bccf` |
| `fusion-extensions-bundle.zip`（功能拓展包） | 109,058,278 | `30f73c1e9ca7b55680d025896715eb20ee40404ff1555f83f51a8581e804bf67` |
| `fusion-index.json` | 18,618 | `87ec82d9…` |

- 签名（维护者同意）后 `fusion-release.py check` 通过，`ssh-keygen -Y verify` 五个签名都正确；`main` 快进到 393185fe 并推送；
  标签 `fusion-1.2.0-beta`（附注标签）指向 7c426dc6；`fusion-release.py publish --as-latest --yes` 建发布，`releases/latest` 指向它。
- 发布 `extensions`：`extensions-publish --yes` 上传 PassWall2 26.11.23-4、OpenClash 0.48.002-2、Nikki 1.26.2-2、HomeProxy 26.275.28698-2，
  再替换索引（`8ac8deef…`）、签名和功能拓展包；旧的 PassWall2 26.11.23-3、OpenClash 0.48.002-1 文件留着。

Beta 之后继续：用 Beta 图形界面重装验证输入法、经 USB 的整套检查；正式版前处理观察 14、15、17、18（mbedtls、zlib、iwinfo 的审阅），
第 7 轮离线总回归。

## Beta 之后（2026-12-07）

| 项 | 结果 |
|---|---|
| Beta 重装（实机） | 维护者让我直接检查：用 Beta 的 `fusion-install.exe --reinstall-part --address 192.168.0.1:5555 --answers …`（只答 `CONFIRM=yes`、`REBOOT=yes`，热点、APN、扩展留空）经无线 ADB 重装，21:09–21:12，校验通过，运行 `mu300-fusion-1.2.0-beta-r20261207.124639-g7c426dc6-s1e08732b`，热点名和密码从安卓导入。答案文件要回答每个被问到的问题（空值表示默认），第一次少了热点名，在动设备之前就停下。图形界面与命令行同一引擎；输入法的修复由窗口测试（离屏、输入路由）覆盖，没有在维护者的桌面上操作界面 |
| 观察 14 修复 | `update.uc` 只给出为正在运行的版本做的检查（`check.installed` 等于运行的版本），否则视为尚未检查，“下载并升级”按没有检查拒绝（f3df494a，测试 452fbcf0、860fcfb5）；构建机 `test_fusion_update_page` 12 个通过 |
| 观察 15 结论 | 原因：LuCI 核心的头部在每个页面（含登录页）加载 `luci.js` 并创建 `L = new LuCI()`；Aurora 1.4.3 登录页不加载 `cbi.js`，而 `luci.js`（26.339）要用其中的 `String.prototype.format`。在 Beta 上临时让登录页加载 `cbi.js`，这条错误消失，但随后 `luci.js` 初始化时在未登录状态下调用 `luci/getFeatures`、`file/list`、`uci/get` 被拒绝，控制台出现 `RPCError … Access denied`；临时切到 LuCI 自带的 Bootstrap 主题，登录页有同样的 `uci/get` 拒绝。登录页上只有 `cbi.js`、`luci.js` 和两段内联脚本，没有我们的插件。所以要让控制台完全干净只能改 LuCI 核心；补丁（cc43d6a2）只是把一条报错换成默认主题也有的另一条，已撤回（c95e8664），设备上的主题文件已恢复原样。登录不受影响，记为上游问题（Aurora 与 LuCI 26.339），维护者同意后报给作者：eamonxg/luci-theme-aurora#104 |
| 观察 18 审阅 | Mbed TLS 3.6.8（2026-11-16）修 21 个安全公告，含 TLS 1.3 HelloRetryRequest 的 SNI 认证绕过（高危）和 TLS 1.2 重新协商的内存泄露；zlib 1.3.2 带 2026 年安全审计的修复（gzprintf 堆溢出、crc32_combine64 死循环、inflateCopy/deflateCopy 未初始化内存），1.3.2 仍有已公布未修的问题。正式版升级这两个（6bc4ef23），同时消除 Beta 里“按 zlib 1.3.2 编译、运行 1.3.1”的不一致。iwinfo、libiwinfo 仍暂不更新：MU300 镜像的 libiwinfo 是在 OpenWrt v25.12.6 标签的源码（66bdd1a0）上加 SC2355 扫描补丁自编的，新版来自标签之后的 25.12 分支，要一起升级就得改这个软件包的源码版本、确认补丁、实机测周边热点扫描 |
| 第 8 轮离线总回归（f875eff8） | 主树 1662 个，1 个错误；Pro 231 个通过；Pro 发布检查 34 个脚本全部通过。那个错误是 `test_charge_control` 的 `test_native_screen_resume_preserves_limit_and_otg_guard`：容器里一次 `charge.uc pause` 退出码 0、输出为空。`charge.uc` 每条路径（含异常）都会输出一行 JSON，所以是容器运行时在 16 路并发下丢了输出，和第 1 轮第 4 条同类；同样的空输出在第 1 轮和上游原版的基线运行（kano-cf-base1、kano-cf-base4、kano-re1 等）里都出现过。同一检出单独重跑这个模块 3 次，13 个全部通过。判断为负载下的环境问题，不改产品代码 |

## 正式版 fusion-1.2.0（2026-12-08）

| 项 | 结果 |
|---|---|
| Beta 之后的代码检查 | 25 个提交逐项看过；一处问题：iwinfo 的构建在复用的源码卷里改 Makefile，改动留在卷里，第二次构建会停在旧版本检查上；改为只改旧版本、每次核对新版本（9e3e1693，带测试）。7.x 移除不影响装了 Beta 的设备：Fusion 只发过 6.18，fusion-update 不读旧的内核选择 |
| 版本号 | `release-version` 改为 `fusion-1.2.0`（183ed1fd） |
| 构建 | 第一次：Pro 根文件系统装包时 downloads.openwrt.org 连接中断（3 个包），网络问题；第二次（`keep`）：libiwinfo 新版编好，但输出目录留着 Beta 的 66bdd1a0 apk，`iwinfo-ap-scan-state.py` 拒绝两个，改为复制前删掉旧的（1f92c7a7，带测试）；第三次在 1f92c7a7 上 00:07 完成 |
| 镜像对比 | 三个机型相对 Beta 只差 libiwinfo/libiwinfo-data（2026.11.28~c67b30a5；MU300 为带扫描补丁的 r1001）、libmbedtls21 3.6.8-r1、zlib 1.3.2-r2；都带 `96-aurora-feed`。Pro 镜像只有 luci-theme-aurora，没有主题设计页和公钥，脚本在 Pro 上直接跳过 |
| 功能拓展包 | 沿用 Beta 发布的 `fusion-extensions-bundle.zip`（`30f73c1e…`）；RealPackages、RealReinstall 在三个机型的正式版镜像上通过 |
| 签名 | 维护者同意后，在内存中签名四个包的目录文件（mu300-fusion-bundle）；索引在实机测完、发布说明定稿后签 |

| 文件 | 字节 | SHA-256 |
|---|---:|---|
| `MU300-fusion-1.2.0-windows-x64.zip` | 94,263,415 | `8e9e26b040c781851dbf127da5633e3d4410ec0bd9e4e380203d05004de155ec` |
| `MU300-fusion-1.2.0-macos-arm64.zip` | 97,560,438 | `4ad0c7c0b10ca855d50bba437fe4a0ccf181b19c9befd740ce60a298e5a539c8` |
| `MU300-fusion-1.2.0-linux-x64.zip` | 94,689,547 | `37782d57d91dfd2cb9796ee0eaa24d5f5e01f6519d99fda54907691134c49a33` |
| `MU300-fusion-1.2.0-device-update.zip` | 79,536,948 | `73be616aaf5f76309e00aec33bd077f01f39c1ce062e58da184823b6a3eb45d3` |
| `fusion-extensions-bundle.zip`（功能拓展包，同 Beta） | 109,058,278 | `30f73c1e9ca7b55680d025896715eb20ee40404ff1555f83f51a8581e804bf67` |

U30 Air 实机（经 USB，电脑的上网改走有线网络后）：

| 项 | 结果 |
|---|---|
| 升级前 | 运行 Beta；在 Beta 上做一次在线检查（“已是最新”，GitHub 最新为 Beta）。维护者在主题设计页加过的 Aurora 源和公钥备份到设备 `/root/fusion-final-backup` 后移除，`customfeeds.list` 与镜像原文件一致（`95e2e8de…`） |
| 网页上传升级 | 设备从电脑取包、同源交给上传控件；上传后校验通过（fusion-1.2.0，签名者 mu300-fusion，75.9 MB），两次确认后安装，00:16 重启，约 45 秒后运行 `mu300-fusion-1.2.0-r20261207.155947-g1f92c7a7-s3fabd5f2`，可回退到 Beta；上传文件已删除，测试用的同源链接已从旧系统删除 |
| 更新页 | 当前 fusion-1.2.0；打开页面时自动检查（设计如此），之前显示“尚未检查”，不沿用 Beta 的检查；检查结果“fusion-1.2.0-beta · 已是最新版本”（GitHub 最新仍是 Beta）。重启后的“已安装并重启”被这次自动检查替换，没有看到 |
| Aurora 源 | 首次开机 `96-aurora-feed` 加回 snapshots 源和公钥（与主题自带的一致），脚本执行后删除；最终状态与升级前相同 |
| 软件包 | libiwinfo20230701 2026.11.28~c67b30a5-r1001（world 固定本地构建）、libiwinfo-data r1、libmbedtls21 3.6.8-r1、zlib 1.3.2-r2 |
| 周边热点扫描 | 热点开着（5 GHz 36 信道）：开机约 30 秒时第一次命令行扫描 0 个；之后命令行和 ubus 各三次，22–27 个，每次 1–3 秒 |
| 整套硬件检查 | 27 节，退出码全部与 Beta 一致；文字差异只有时间、任务 ID、地址、流量计数，以及 Wi‑Fi 客户端 1→0（电脑 Wi‑Fi 未连）和电池 92% 充电中→100% 已充满（“充满一次”在真正充满后不再接管） |

| 项 | 结果 |
|---|---|
| 第 9 轮离线总回归（1f92c7a7） | 主树 1667 个通过（跳过 44）；Pro 231 个通过（跳过 9）；Pro 发布检查 34 个脚本全部通过 |
| 索引 | 发布说明定稿（b249bf16）后生成 `fusion-index.json`（发布日期 2026-12-08，`145d4ec6…`），维护者同意后在内存中签名（mu300-fusion-index）；`fusion-release.py check` 通过，`ssh-keygen -Y verify` 五个签名都正确 |
| 发布 | 维护者同意后：附注标签 `fusion-1.2.0` 指向 1f92c7a7；`fusion-release.py publish --yes` 建发布（不是预发布，设为最新），11 个文件；`releases/latest` 指向 fusion-1.2.0，从 latest 地址下载的索引与签名的那份一致；`main` 快进到本记录所在提交 |
| 发布后在线检查 | U30 Air（正式版）对 GitHub 的在线检查：第一次 curl 56（连接被断开），之后 3 次连接超时；00:18 页面自动检查时还能连上，是设备移动网络到 GitHub 时通时不通。改用 `fusion-update check --source` 从电脑提供与 GitHub 发布相同的索引和签名（`145d4ec6…`）：签名校验通过，“installed fusion-1.2.0; the newest release is fusion-1.2.0: up to date”，更新源设置仍是默认 |

## 正式版之后（2026-12-08）

| 项 | 结果 |
|---|---|
| 扩展包装好后没有菜单入口 | LuCI 把菜单缓存在浏览器会话里，装扩展前打开的标签页一直用旧菜单（Nikki）。扩展包页面打开时和已装扩展变化时调用 `ui.menu.flushCache()`，与 LuCI 的软件包页相同（47b69c62）；U30 Air 上用旧缓存的标签页验证，打开扩展包页后再进其他页面就有 Nikki |
| Nikki 连不上节点 | 不是 Fusion 的问题：订阅的 `proxy-server-nameserver: udp://127.0.0.1:7874` 是给 OpenClash／手机客户端的写法，路由器上没有这个端口。打开 Nikki 的“覆盖 DNS 服务器”并启用 `proxy-server-nameserver` 一行后正常（节点约 50 ms，Google 200）。开“遵循规则”而不启用这一行时，mihomo 拒绝配置、Nikki 退出 |
| WPA3 热点起不来 | OpenWrt 25.12.6 的 wifi-scripts（2e905e0ca5）默认 `sae_groups=19 20 21`，SC2355 的固件 SAE 只做组 19，hostapd 里的 Unisoc 检查拒绝；检查本身还把 hostapd 以 -1 结尾的组列表读成“有第二个组”，只写 19 也被拒。纯 WPA3 和混合模式都起不来，自动信道时显示为“ACS 失败”。25.12.5 不写组，所以 10 月 19 日 U30 Air 的混合模式实测（一加 11 走 SAE）能用。修复：钩子默认组 19（明确写的保留），检查只把大于 0 的第二项当第二个组（93251009，测试 `test_wifi_sae_policy`）|
| WPA3 实机 | 两台 SC2355 设备都装上 93251009 编出的 wpad／hostapd-common／wifi-scripts（原文件备份在各自的 `/root/wifi-sae-before.tar.gz`）。先是另一台同系统包的设备（无线网卡 5c:4d:bf…，晚间在它上面配 Nikki 并出现 WPA3 问题；起初误记为 U30 Air）：自动信道选 149、80 MHz，纯 WPA3，组 19、PMF 必需、信标保护开，hostapd 6 秒内启用；手机 `auth_alg=sae`、四次握手完成、`mfp: true`，DHCP 和 ping 正常。然后 U30 Air（b8:d4:bc…，36 信道）临时改成纯 WPA3：4 秒内启用，手机 `auth_alg=sae`、`mfp: true`，IPv4／IPv6 地址和 ping 正常；原 WPA2 设置在 `/root/wireless.before-wpa3-test`。混合模式、修改密码后重连，以及组 20／21 是否被固件接受（需要能指定组的客户端）还没有测 |

## fusion-1.2.1（2026-12-08）

| 项 | 结果 |
|---|---|
| 内容 | WPA3 热点修正（93251009）和扩展包页面的菜单缓存（47b69c62）；许可证和 README 的改动 |
| 构建 | 1b442181，03:28–03:52 一次完成 |
| 镜像对比 | 三个机型的软件包名称和版本与 1.2.0 相同；`wpad`、`unisoc-sae.uc`（含默认组 19）、扩展包页面（与 U30 Air 上试过的同一文件 `c7ddfc0e…`）都已更新 |
| 第 10 轮离线总回归（1b442181） | 主树 1671 个通过（跳过 44）；Pro 231 个通过（跳过 9）；Pro 发布检查 34 个脚本全部通过 |
| 实机 | 维护者决定本版是组件更新，不做整包实机升级；两个修正的组件此前已在设备上实测（见上节） |
| 签名与发布 | 维护者同意后签名四个包和索引（发布说明 22aac59a，发布日期 2026-12-08），五个签名都正确；附注标签 `fusion-1.2.1` 指向 1b442181；发布设为最新，11 个文件；从 latest 地址下载的索引与签名的那份一致（`5f5aaa53…`）；`main` 快进到本记录所在提交 |

## 上游第 1、2 批的测试构建 fusion-1.2.2-batch12（2026-12-10）

只用于这一轮上机，不发布。版本名排在已发布的 1.2.1 之后、以后任何正式版之前，装了它的测试机不会把 1.2.1 当成更新（b40dcebb）。

| 项 | 结果 |
|---|---|
| 内容 | 第 1 批：WiFi 驱动不打印密码和固件命令数据（5f9a199a）、SIM 身份只缓存完整结果（a180e8ca）、OpenWrt 下载清单验签（0ae8b997）、镜像文件属主检查（836eb678）、按机型和基带固件的 LTE 频段表与开机检测（32d16ecc、897620e1）、日志排空停服务时回收读进程（f06ef315）。第 2 批：换卡后 WAN 恢复（48f150ae）、U30 Air 的 Wi‑Fi 自动休眠（58c1ccda）、全局流量提醒（b3b15ee9）、局域网 IPv6 DNS（1a82c97a）、只有 IPv6 的承载（4d39705f） |
| 离线总回归（4d39705f） | 主树 1744 个通过（跳过 45）；Pro 234 个通过（跳过 9）；Pro 发布检查 34 个脚本全部通过；与第 2 批基线相比没有新增失败 |
| 构建 | b40dcebb，`fusion-build.py build`，10 分钟一次完成；WiFi 驱动源码变了，`sprd_wlan_combo` 随模块一起重编；主机程序集沿用（安装器没有变） |
| 包 | 未签名，在 `/srv/fusion/t-ext/release/batch12/`：windows-x64 94,277,779 字节（`fd8d73a9…`）、macos-arm64 97,574,802（`dae9d778…`）、linux-x64 94,703,911（`9fd6646f…`）、device-update 79,551,310（`79ff22fb…`） |
| 签名 | 维护者同意后只签 device-update 一个包（密钥 `mu300-fusion`，`SHA256:79gukGbu…`），`ssh-keygen -Y verify` 正确；在 `release/batch12-signed/`，79,551,676 字节，`6f6df39b0d95508fbd5d3502d156eeb56ef64503ee0f394dd0a63ae3201e06b7` |

### U30 Air 上机（经 USB，SSH 测试账号）

起点：`fusion-1.2.0-beta`（7c426dc6），数据卡 SIM2，没有装扩展，插着电。记录在 `work/b12/hw/`（仓库忽略）。

| 项 | 做法 | 结果 |
|---|---|---|
| 升级 | 签名包经 SSH 传到 Linux 分区，`fusion-update apply --bundle … --reboot` | 87 秒完成（含重启），版本 `fusion-1.2.2-batch12-r20261209.193916-gb40dcebb`；`/etc/config` 全部文件与升级前相同；`/etc/apk/world` 只有三个本地编译包（libiwinfo、wifi-scripts、wpad）的校验和变了，行数相同；旧系统保留为 `openwrt.old` |
| 整套检查 | B7 起用的 27 节脚本 | 各节返回码与 1.2.0 正式版那一轮相同 |
| LTE 频段表 | 开机的早期重放窗口里读一次 | 记录 `u30air W26.25.1 1,3,5,8,34,39,40,41`，没有留下中断日志；模组的 `AT+SPLBAND=0` 读回 `0,450,0,149,0`，与升级前相同；频段页的 LTE 不再显示成“锁定 8 个频段”（`locked` 为空），来源是“本机检测”，可写频段是这 8 个（升级前是 F50 的 9 个） |
| WiFi 驱动日志 | 模块字符串；开机和 `wifi down`／`wifi up` 后数内核日志里热点密码出现的次数（不打印密码） | 新模块里没有 `CMD RSP`、`cp2 cmd data dump`；密码 0 次，固件命令转储 0 条；热点重新起来（36 信道，VHT80） |
| 基带日志排空 | `/etc/init.d/mu300-modem-log restart` | 旧的 3 个进程全部退出，没有残留读进程；新的父进程挂在 procd 下，两个通道是它的子进程 |
| Wi‑Fi 自动休眠 | 服务状态 | 已启用、在运行；保留下来的旧配置没有这个选项，按默认 10 分钟；接着电时状态为 `power`（不休眠） |
| 流量提醒 | ubus | `unisoc.traffic-alerts` 在线，`available: true`，当前没有提醒 |
| 局域网 IPv6 DNS | 升级保留旧配置（中继），复现：电脑 USB 网口的 IPv6 DNS 是 0 个；按文档的命令开启后，从电脑发一个 DHCPv6 信息请求 | 设备日志 `downstream IPv6 DNS: 2409:8020:2000::6 …::66`；设备的 DHCPv6 回复带这两个 DNS，用它解析正常。测完按原样恢复（dhcp、network 两个文件的校验和与升级前相同）。Windows 要到 DHCPv6 信息刷新时才会用上，这次没有改电脑的网络 |
| 数据 | — | SIM2，IPv4、IPv6 都通；重拨日志 `connected: 100.141.2.167/8 on sipa_eth8` |

没有在 U30 Air 上测的：换卡后 WAN 恢复（改的是 V50 和 Pro 的脚本，U30 Air 的 `mu300-data-sim` 原来就有）、只有 IPv6 的承载（没有这样的运营商）、OpenWrt 下载清单验签和镜像属主检查（构建时的检查，这次构建本身通过了）。SIM 身份缓存只由整套检查的面板部分顺带覆盖，没有专门制造不完整的读数。

维护者在设备旁（同日 03:53–04:50）：

| 用例 | 做法 | 结果 |
|---|---|---|
| Wi‑Fi 自动休眠 | 休眠时间临时设成 5 分钟；拔掉 USB 线用电池，热点上没有设备；之后短按电源键，再插线 | 通过：拔线约 5 分钟后 03:59:09 热点关闭（`AP-DISABLED`）；04:01:08 短按后热点回来（`AP-ENABLED`），插线在 04:01:19，所以是按键唤醒；维护者在手机上看到热点消失又出现。休眠时间恢复为默认（选项删除，服务重新读取后为 10 分钟）。唤醒时的 `command failed: … (-95)／(-12)` 和 `MAC: 00:00:00:00:00:00` 在平时 `wifi down／up` 和前几轮也有，实际 MAC 正常 |
| 充电开机后长按（#565、#569） | 插着电 `poweroff`，进入充电模式后维护者长按电源键 | 通过：启动参数 `androidboot.mode=charger`，充电门放行；`/run/mu300/coldboot/modem_control` 已就位；SIM2 `CFUN: 1`，数据连上、ping 通，热点正常。Fusion 走 kano 的路径，上游 #565 的问题在 Fusion 上没有出现 |
| 不插线开机、之后再插（#490） | 安排 60 秒后重启，维护者先拔线；用电池运行约 19 分钟后插线 | 通过：内核从第 3 秒起没有 USB 供电；第 1158 秒插线后 BC1.2 识别为 SDP，`charging on`；之后状态充电中、快充、输入电流上限 2 A，电量 99%。开机前 3 秒内核短暂看到过一次供电（重启时线还没拔下），不影响结论：开机后的服务都在没插线时启动 |
| 流量提醒的网页显示 | 维护者登录 LuCI；数据卡的每日参考额度临时设为 0.001 GB（今天已用 873 MB，只提醒、不断网），看其他页面 | **不通过**：设备端有提醒（`unisoc.traffic-alerts get` 给出 `kind: notice`），流量页自己显示“已达到每日参考额度”，但概览等页面不出现全局提醒。测完额度改回 0，设备端提醒消失 |

流量提醒不通过的原因（kano 原版 `177081c6` 的写法相同，离线测试没有覆盖网页这条路径）。同日已修（见下一节），以下是当时的分析：

- 已确认：网页先用 `get` 取当前状态。uhttpd 的 JSON-RPC 会给每次调用加上 `ubus_rpc_session` 参数，而 `traffic-alert.uc` 发布 `get` 时没有声明参数，ucode 的 ubus 模块因此返回 2（参数无效）。用临时对象复现：不声明参数的方法带上这个参数就被拒；声明 `args:{ubus_rpc_session:''}` 后正常。
- 已观察，原因还没查清：页面订阅推送后，服务每 30 秒把对象撤下再发布一次，用来让网页会话重新鉴权。实测页面的推送连接一直保持打开，服务重启后 75 秒内 `ubus monitor` 里没有一次新的订阅，页面也没有收到数据；看起来 uhttpd 在对象撤下后没有结束这条连接，页面就不会重连（推测，没有读 uhttpd 源码确认）。之后连命令行的 `ubus subscribe` 也收不到：ubusd 已经把 `active: true` 通知给服务，服务却不发 `update`，重启服务后才恢复。同一个模块用假数据单独挂一个对象，经过撤下和重新发布（也开着垃圾回收）都正常，所以问题和运行中的服务或 uhttpd 订阅者有关。

5 V 普通充电头（#461）和 5G 下 183/184 字节的 TLS（#496）需要普通充电头和 5G SA 环境，留到以后。

### 流量提醒的修复和复测（同日）

- 第二个原因查清：ucode 的 `timer.cancel()` 会释放回调，取消过的定时器再 `set()` 返回成功但永远不触发（设备上用小脚本实测；`set(-1)` 则让定时器立刻触发）。`traffic-alert.uc` 在最后一个订阅者离开时取消推送和重新授权两个定时器，之后的订阅者就收不到推送。设备上临时挂载带日志的模块看到：重启后第一个命令行订阅者收到推送；页面的订阅进来时回调触发了，推送定时器却再也没有触发。
- 修复：`get` 声明 `ubus_rpc_session`；推送和重新授权在需要时新建一次性定时器，取消后丢弃（kano 在 Wi‑Fi 休眠里的修法）。容器测试补了 JSON-RPC 的 `get`、所有订阅者离开后再订阅、重新授权之后再订阅三项；修复前分别在前两项失败。改动中一度把 `publish` 写在 `renew()` 之后，ucode 编译时把它当成未声明的变量，重新授权时记账服务退出，这个测试也抓到了。
- 设备复测：修好的模块临时挂载在原文件上并重启记账服务；每日参考额度设为 0.001 GB 后，概览页和系统页都弹出提醒（SIM 2，今日已用 1.14 GB，额度 1 MB，仅提醒不断网），此时距服务启动已超过 30 秒；关闭后同一登录里换页面不再弹出。测完额度改回不限量，卸载临时挂载，原文件校验和与测试前相同（`4eb79224…`），记账服务重新启动；两次重启记账服务期间流量计数没有中断。修复还要随下一次构建进镜像。
- 同类写法还有一处：蓝牙事件桥 `openwrt/overlay/usr/lib/unisoc-bluetooth/events.uc` 在 `cancel()` 之后又对 `retry`、`deadline`、`lease` 调用 `set()`。随后在设备上复现：事件桥重启后第一个订阅者 1 秒内收到更新，退订再订阅后 25 秒内收不到。同日按同样的修法修复，修好的文件临时挂载后连续三轮订阅都收到更新，测完卸载、原文件校验和与测试前相同（`ff48d98e…`），见 [蓝牙网关](BLUETOOTH-GATEWAY.zh-CN.md)。电池保护的 `events.uc` 用 `set(-1)` 当取消，实际是立刻多跑一次检查（看起来无害，没有改）。
- 登录页控制台的 `"%s/%s.js%s".format is not a function` 是 Aurora 主题的问题，我们报给作者的 eamonxg/luci-theme-aurora#104 已在 `1e0488f3` 修复（12-09，还没有正式版）；镜像锁定的 `1.4.3-r20261104` 早于这个修复，而且已从作者的软件源撤下（返回 404，构建用 `work/` 里的缓存副本）。维护者同意后，同日从作者源取到签名索引（作者公钥验证通过，不带公钥时被拒）和其中唯一的主题版本 `1.4.4-r20261209`（即 `1e0488f3`，与 1.4.3 之间只有这一个提交；逐文件对比只有 `header.ut` 不同），锁定改为它，见 `openwrt/AURORA.md`；要等下一次构建，设备上还是 1.4.3。


## 上游第 1–3 批的测试构建 fusion-1.2.2-batch123（2026-12-10）

只用于这一轮上机，不发布；版本名排在 batch12 之后（48713381）。在 batch12 的基础上多了：流量提醒的网页修复（fb5edb55）、蓝牙事件桥（f8209797）、Aurora 1.4.4（d34fc5d0），以及第 3 批：Linux 6.18.67（d1f89e70）、Marlin3 蓝牙 LE（5f358109）、关掉不用的电源域（f5151122）、原厂长时间插电保护（a7d2c509）、Pro 打包退役旧内核模块目录（aaa80f2d）。

| 项 | 结果 |
|---|---|
| 离线总回归（54f10599） | 主树 1764 个（跳过 45），其中 1 个是满负载下容器偶发丢输出（`test_charge_control` 的 f50 查询返回空），同一提交单独重跑三次都通过；Pro 237 个通过（跳过 9）；Pro 发布检查 34 个脚本全部通过 |
| 构建 | 48713381，两套内核都在 6.18.67 上编译（MU300 的 Image 自报 6.18.67；两个新驱动和两个蓝牙补丁都在；Pro 两个预备根里旧的 6.18.54 模块目录已退役） |
| 包 | 未签名在 `/srv/fusion/t-ext/release/batch123/`：windows-x64 94,500,938（`b07d7e09…`）、macos-arm64 97,797,962（`a92be8dc…`）、linux-x64 94,927,070（`cd0b60ad…`）、device-update 79,774,468（`e70065bd…`） |
| 签名 | 维护者同意后只签 device-update（`mu300-fusion`），`ssh-keygen -Y verify` 正确；`release/batch123-signed/`，79,774,833 字节，`486def006ad026c699953201029b45e35c433c7bce67cf885bc1302a2350fe62` |

### U30 Air 上机（经 USB，SSH 测试账号）

起点：batch12，数据卡 SIM2，接着电、满电。记录在 `work/b123/hw/`（仓库忽略）。

| 项 | 结果 |
|---|---|
| 升级 | `fusion-update apply --bundle … --reboot`，78 秒（含重启）；`uname -r` 6.18.67；内核日志没有 Oops/BUG/WARNING |
| 整套检查 | 27 节返回码与 batch12 那一轮相同；数据（SIM2，IPv4、IPv6）、热点、USB 网络正常 |
| #544 电源域 | 0.14 s `soc:mm:mm_domain: powered off`、`soc:mm:power-domain@0: powered off`；三个 VPU 子域照上游记录多出“deferred probe timeout … -110”日志；debugfs 里只剩 AON 的 `mm-eb`、`dpu-vsp-eb` 两个总线门控；`clk_summary` 读完（454 行），设备没有挂住。功耗没有测 |
| #446 长时间插电保护 | 驱动绑定（“expired mode on: after 57600 s … 70-90 %”），冷却设备 `battery` 注册（4 档）。`timeout_seconds` 临时设 60：69 秒后进入到期模式，100% 下暂停充电（N/A，Not charging）；`charge pause` 时 `host_policy` 变 Y、驱动记“rests”；`charge resume` 后交还，驱动随即按已超时重新暂停（原厂行为）。之后超时改回 -1、状态复位并恢复充电；用户的充电设置（全关）前后相同 |
| #515 蓝牙 LE | 蓝牙栈正常加载；没有在设备上连 LE 对端（需要另一台 BLE 设备） |
| 流量提醒、蓝牙事件桥 | 镜像里的 `traffic-alert.uc`、`events.uc`、`charge.uc` 与仓库相同（前两者也与之前临时挂载测过的那份相同）；带会话参数的 `get` 正常；蓝牙事件桥订阅、退订、再订阅后第二个订阅者在 20 秒内收到更新 |
| Aurora 1.4.4 | 已安装；登录页加载 `cbi.js?v=1.4.4`，`format` 报错没有了。登录页控制台现在多了一条 `uci/get … Access denied`：`luci.js` 能跑完初始化后，未登录时读配置被拒，登录不受影响 |
| 其他 | 频段表记录、日志排空、Wi‑Fi 自动休眠服务和 batch12 一样 |

没有在设备上做的：蓝牙 LE 连接、电源域的省电量、网页流量提醒在新镜像里的显示（同一文件已在 batch12 上临时挂载测过）、长时间插电保护的真实 16 小时。

## 上游第 1–4 批的测试构建 fusion-1.2.2-batch1234（2026-12-10）

只用于这一轮上机，不发布；版本名排在 batch123 之后（67528805）。在 batch123 的基础上多了第 4 批：LTE 时间提前量（dc1fcd0e、db014ba4）、SIM PIN/PUK 解锁（9ac57579）、未接和通话结束通知（186d9019）、计费年和按剩余校准（3fc8bd66、b423f687）、U30 Pro 屏幕流量页（14327686），以及 LuCI 26.342（f1ac388b）。

| 项 | 结果 |
|---|---|
| 离线总回归（01b27fd3，对比 54f10599） | 主树 1786 个（跳过 45），新出现的两项：`test_modemd` 的采集一致性检查发现 modemd 没写 `lte_ta`，已在 db014ba4 修好并重跑通过；`test_charge_control` 满负载下输出为空（与基线同类的偶发，单独重跑通过）。Pro 237 个通过（跳过 9）；Pro 发布检查 35 个脚本全部通过 |
| 构建 | 第一次停在软件包清单：官方源的 LuCI 已从审阅过的 397a3fe 变成 beae246，两者之间只有 luci-app-mwan3 的权限修改，镜像里的 LuCI 包源码相同。按 LOCAL-BUILD 刷新清单（f1ac388b），U30 Pro、F50 Pro 的预备根 `rebuild-root`，清理失败的 MU300 组包目录后在 f1ac388b 上构建完成 |
| 包 | 未签名在 `/srv/fusion/t-ext/release/batch1234/`：windows-x64 94,529,524（`764b225b…`）、macos-arm64 97,826,548（`0bb54f13…`）、linux-x64 94,955,657（`cb4dddf1…`）、device-update 79,803,056（`fa607bc1…`） |
| 签名 | 维护者同意后只签 device-update（`mu300-fusion`），`ssh-keygen -Y verify` 正确；`release/batch1234-signed/`，79,803,422 字节，`763e71cdb9341198b9e22cf974084438b02bd0c7cf32e2ba9c127a19433a662d` |

### U30 Air 上机（经 USB，SSH 测试账号）

起点：batch123，数据卡 SIM2（5G SA），SIM1 未注册。记录在 `work/b1234/hw/`（仓库忽略）。

| 项 | 结果 |
|---|---|
| 升级 | `fusion-update apply --bundle … --reboot`，78 秒（含重启）；内核日志没有 Oops/BUG/WARNING |
| 整套检查 | 27 节返回码与 batch123 那一轮相同；数据（SIM2，IPv4、IPv6）、Wi‑Fi 正常 |
| 文件和设置 | 本批改到的 13 个文件与仓库逐字节相同；用户设置不变，只多了新字段的默认值（转发的未接/结束通知关、流量年度额度 0 和起始日 01-01、断网策略的年度断网关） |
| #547 时间提前量 | 两张卡各问一次 `AT+CCED=0,1`：SIM2 在 SA 上回占位值 `460,00,0,…,0,0,99,99`，SIM1 没有回答；modemd 两张卡的完整采集都写出 `lte_ta` 为空，看板不显示 TA。LTE 下的数值没有在这台设备上测到 |
| SIM PIN/PUK | `sim_pin_get` 两张卡都是 READY（经网页会话的只读权限也能调用）；页面上解锁区块存在且隐藏。没有在设备上做解锁 |
| #551 来电通知 | call-notify 在运行，新开关默认关；转发本来是关的，没有实测来电 |
| #519 计费年 | 两张卡的账本都有计费年（2026-01-01 至 2027-01-01，从账本开始的 12-09 起统计）；导出的备份是第 2 版；断网策略带 `yearly_cut:false`；流量服务没有报错 |
| 网页（LuCI 26.342） | 流量页先显示剩余量，有年度额度、起始日、按剩余校准和“年度额度用完也断网”；SIM 页、短信转发页、看板正常；控制台只有登录前已知的 `uci/get` 拒绝 |

没有在设备上做的：LTE 下的时间提前量、PIN/PUK 实际解锁、未接和通话结束通知的实际来电、年度额度到达后的提醒和断网、U30 Pro 屏幕（没有这台设备）。

## fusion-1.3.0（2026-12-10）

| 项 | 结果 |
|---|---|
| 内容 | 上游第 1–4 批（见上面三个测试构建的小节）和 LuCI 26.342（f1ac388b）；发布说明 9c2a7cdd |
| 构建 | 5b393608（版本提交）一次完成 |
| 镜像对比 | 与 1.2.1 相比，三个机型只有 14 个 LuCI 包的版本从 26.339.72443~397a3fe 变成 26.342.43300~beae246，其他软件包名称和版本相同 |
| 第 11 轮离线总回归（5b393608，对比 01b27fd3） | 主树 1786 个（跳过 45）：`test_modemd` 的采集一致性已在 db014ba4 修好；`test_charge_control` 有 3 个测试拿到空输出（返回码 0）。`charge.uc` 每条路径都输出 JSON，同一镜像里 300 次普通 `podman exec` 没有丢输出，这个测试单独跑三次有一次也丢一次；自批 3 起就有，原因还没查（测试环境问题，不是发布内容的问题，留作后续）。Pro 237 个通过（跳过 9）；Pro 发布检查 35 个脚本全部通过 |
| 实机 | batch1234 那一轮（上一节）就是本版代码，只差版本号；本版没有另做整包实机升级 |
| 签名与发布 | 维护者同意后签名四个包和索引（发布日期 2026-12-10），五个签名都正确；附注标签 `fusion-1.3.0` 指向 5b393608；发布设为最新，11 个文件，GitHub 记录的每个文件的 SHA-256 都与本地一致；从 latest 地址下载的索引与签名的那份一致（`a5b40cc0…`），签名验证正确；`main` 快进到本记录所在提交 |
| 上游 | 流量账本 `prune()` 的修复：kanoqwq/mu300-linux#15、kanoqwq/u30pro_openwrt#10；在 kanoqwq/u30pro_openwrt#7 留了审阅意见（PIN/PUK 经通用 AT 接口会进 AT 历史） |

## fusion-1.3.1（2026-12-10）

| 项 | 结果 |
|---|---|
| 内容 | dikeckaan/mu300-linux#573 的修复：IPv4 地址被替换时交回 netifd 重建，USR1 的 trap 提前装、退出清理时忽略（6d7b5c5b、a5936f07）；`mobile-data watch` 的输出进日志（6a8a2b8a）。U30 Air 上的模拟和报告者的真实换地址见 FINDINGS 2026-12-10 一节；发布说明 c609003a |
| 构建 | 第一次停在 Pro 的发布检查：`test_cellular_mobility` 在 U30 Pro 根的快照里读不到 MU300 的 `mu300-post`。30871ae2 让这一项只在有这个文件时运行，Pro 快照里跳过；没有留下组包目录，重新构建一次完成。附注标签 `fusion-1.3.1` 指向 30871ae2（版本提交 cc531bc3 之后两个提交） |
| 镜像对比 | 与 1.3.0 相比，三个机型的软件包名称和版本都相同 |
| 离线总回归（30871ae2，对比 r130-5b393608） | 主树 1792 个（跳过 45）。新失败 1 项：`test_wifi_channels.test_hostapd_config`，下载出错（`wget` 退出码 4），单独重跑 21 项全部通过，是网络偶发。1.3.0 那次 `test_charge_control` 的 3 个空输出已由 6a6b30ed 修好，这次没有出现。Pro 237 个通过（跳过 9）；Pro 发布检查 35 个脚本全部通过 |
| 签名 | 维护者同意后先签四个包（为了上机），两次 `ssh-keygen -Y verify` 都正确；发布说明定稿后，经同意签了索引（发布日期 2026-12-10），五个签名都正确 |
| U30 Air 上机（经 USB，SSH 测试账号） | 起点 batch1234，数据卡 SIM2。`fusion-update apply … --reboot` 用时 78 秒，内核日志没有 Oops/BUG/WARNING；改动的 4 个文件与仓库逐字节相同；watch 的 stdout/stderr 是 procd 的管道；27 节返回码与 batch1234 那一轮相同（IPv6 ping Cloudflare 这一轮没有回应，随后重测 `::1111` 3/3、其他地址有偶发丢包，是网络侧）；用户状态除版本和更新记录外不变。记录在 `work/r131/hw/`（仓库忽略） |
| 实机模拟（1.3.1） | `AT+CGACT=0,1;+CGACT=1,1`：不发 renew 时，日志写出 `mobile-data[…]: mobile data lost (modem reset or detached), reconnecting`，第 54 秒恢复；第 8 秒发 renew 时，监视器确认失活后交回 netifd，第 19 秒恢复，没有多一轮 teardown。换地址的分支在 Fusion 设备上没有触发过 |
| 发布 | 设为最新版，11 个文件，GitHub 记录的每个文件的 SHA-256 都与本地一致；从 latest 地址下载的索引与签名的那份一致（`101d1852…`），签名验证正确；`main` 快进到本记录所在提交 |
| 上游 | #573 的报告者在他的 F50 上用同样的改法遇到真实换地址，2 秒恢复；kanoqwq/mu300-linux#16 已提交 |

## fusion-1.3.2（2026-12-13）

| 项 | 结果 |
|---|---|
| 内容 | 在线更新的下载目录取自索引发布的位置（b8c004ea，对照基线 97121ef1）；卸载其他安装器的 OpenWrt 时，misc 里没用掉的 fastbootd 请求不再拦住卸载，确认文字写明是分区外的区域（10e7323e）；图形安装器的点击（aa6dd4ae、fc976176、f236d79d）；软件源的 LuCI 26.345 和 uhttpd r3（4d67c000、7b1e8dea）；发布说明 11048560 |
| 构建 | 第一次停在软件包审核：源里的 LuCI 到了 26.345（beae246..a82301f 只改 luci-app-acme 和 luci-app-babeld，镜像都不带），uhttpd 到了 2026.11.05 r3（OpenWrt 1488834fa4 证书编号用 `hexdump -v`，1d170536da 新 EC 密钥默认 P-384）。刷新清单（4d67c000）后，Pro 的预备根按依赖记录要求 `rebuild-root`；Pro 镜像另装的 6 个 LuCI 包和 `luci-i18n-ttyd-tr` 一并登记（7b1e8dea）。第一次成功的输出里 U30 Pro 的升级记录不完整：上一次失败的 `dependencies` 已经在预备根上做过升级，重跑只记下剩余几项，构建没有报错。这份输出保留为 `fusion-1.3.2-try1`，U30 Pro 再次 `rebuild-root` 后重建。附注标签 `fusion-1.3.2` 指向 7b1e8dea（版本提交 a0eeecae 之后两个提交）；主机程序集 6376068 |
| 镜像对比 | 与 1.3.1 相比只有 LuCI（14 个包）和 uhttpd（2 个包）的版本不同，三个机型都是。MU300 内核因 `upstream/` 的输入变化重新编译：216 个模块逐字节相同，Image 只差构建号、时间和 Build ID。uhttpd 的配置沿用基底的 `/etc/config/uhttpd`，镜像仍生成 P-256 密钥（在 U30 Air 上看到），r3 的默认 P-384 不起作用 |
| 离线总回归（7b1e8dea，对比 r131-30871ae2） | 主树 1800 个通过（跳过 45），没有新失败；Pro 237 个通过（跳过 9）；Pro 发布检查 35 个脚本全部通过。安装器引擎 28 个包通过；对照工具 156 个场景两层相同 |
| 签名 | 维护者提前同意本轮的签名和发布：四个包和索引（发布日期 2026-12-13）的签名都正确 |
| U30 Air 上机（经 USB） | 设备原装上游 mu300-linux。1.3.1 的卸载停在 BCB（command `bootonce-bootloader`，recovery `recovery\n--fastboot\n`），修正后的命令行续接那次事务完成：userdata 22.96 GiB，已用空间不变，区域头清零，Magisk 模块标记删除。随后用签名的 1.3.2 Windows 包安装：在线缩容到 18.96 GiB，新建 4 GiB 分区，版本、内核、软件包和服务正常，内核日志没有 Oops/BUG/WARNING。数据卡切到 SIM2 后联网，但连不上 github.com（连接超时）。在设备本机的 GitHub 式跳转服务上，检查更新、检查扩展、在线安装并卸载 homeproxy 都正常，下载目录都是版本目录 |
| 发布 | 设为最新版，11 个文件的 SHA-256 都与本地一致。用 1.3.2 的 `fetch` 从 latest 取到的下载目录是 `releases/download/fusion-1.3.2`，索引 `d4d6899e…` 的签名正确，升级包返回 200。`main` 快进到本记录所在提交 |

## 2026-12-14 上游审查采用批次的测试构建 fusion-1.3.3-batch1（2026-12-15）

只用于这一轮上机，不发布；版本名排在 1.3.2 之后（e362262f）。

| 项 | 结果 |
|---|---|
| 内容 | 用户 2026-12-15 同意执行审查报告的全部建议（含可选）：sipa_v3（补齐 #557、#576 重载、#577/#581 上行补尾，2ec5ad9a）、SC2355 转发元数据（8e588e85）、短信文本模式 emoji（3b2b75ea）、锁频回读（711d18ae）、`/run` 0755（b457881d）、Wi-Fi 键长按切换热点（9a22ff92）、实体卡切换（8aeea2a0），复核修正（22e24570），软件源的 busybox 1.37.0-r8（9b8ed938，只有安全修复） |
| 离线总回归（9b8ed938，对比 93e2d405） | 主树 1843 个（跳过 45）没有失败，比基线多 42 个；Pro 240 个（跳过 9）；Pro 发布检查 36 个脚本全部通过。第一遍里 `test_mu300_ext` 超时：构建机上一个没有后台程序的 FUSE 挂载让每次 `sync` 都卡住，重启 WSL 后单独重跑通过 |
| 对照工具 | `boot/init` 和 Pro 的两个 init 变了（`/run` 那一行），测试包的哈希随之变化。按 README 用 27 个一一对应的替换改写第一层、重录第二层，`golden_diff.py` 两层都没有别的差异，156 个场景两层相同（f2ace25d） |
| 构建 | 第一次停在软件包审核：源里的 busybox 到了 r8（OpenWrt 20a90b487bbc、b8e9f5fbd877）。核对后登记，两个 Pro 预备根 `rebuild-root`，第二次 15 分钟完成；`sipa-core.ko`、`sipa_eth.ko`、`sprd_wlan_combo.ko` 重新编译，`sipa_eth.ko` 带 `tx_tail` 参数 |
| 与 1.3.2 对比 | 软件包只多 busybox 1.37.0-r6 → r8；三个机型都有启动文件、内核模块和系统根的变化 |
| 包 | 未签名在 `/srv/fusion/t-ext/release/batch1215/`：device-update 79,807,735 字节 |
| U30 Air 上机 | 2026-12-15 完成，见下 |

### U30 Air 上机（2026-12-15，经热点）

用的是 10 月起一直跑上游系统、12-13 装 1.3.2 的那台，不是 12-10 之前测试的那台。基带 5G_MODEM_V2_23A_W25.24.1，
数据在 SIM2（中国移动）。device-update 经维护者同意签名，只签这一个。

上机查出两个问题，都已修复，`batch1` 本身两个都有：

| 问题 | 原因和修复 |
|---|---|
| 重启后约一半的次数基带不启动（1.3.2 就有） | `mu300-lowlatency` 禁用 CPU0 休眠状态的顺序让 CPU0 断电，丢了安全区的定时器。4d53efaf 改为从最深的开始。旧脚本 6 次里失败 3 次，新脚本 8 次全部正常。见 [记录](U30AIR-MODEM-SECURE-TIMER-20261215.zh-CN.md) |
| `ip`、`flock` 变回 BusyBox 的（只有 batch1） | 构建时把 busybox 升到 r8，包里的链接覆盖了 `ip-full` 和 `flock` 的；`ndp-learn` 用的 `ip monitor` 因此没有了。9737534d 在升级后按优先级重建链接，缺目标就停止构建。离线比较只看了软件包列表，没有看链接。修复要等下一次构建在镜像里确认 |

升级到 batch1 后换上修好的两个脚本，把两个链接改回，再测其余项目：

| 项 | 做法 | 结果 |
|---|---|---|
| 升级 | 1.3.2 → batch1，`fusion-update apply --reboot` | 103 秒，数据和设置保留，数据卡仍是 SIM2 |
| 上行补尾（H2） | 5G SA 和 NSA，IPv4 和 IPv6，逐次随机开关 `tx_tail` | 这个基带上关着也不损坏；开着没有副作用。数字见 [SIPA 说明](SIPA-DATAPATH-20261125.zh-CN.md) |
| `sipa_eth` 重载（#576） | 断开数据后卸载、加载 3 次 | 每次 2–3 秒恢复，没有警告 |
| 两台客户端互传（SC2355 转发） | 电脑 ping 手机：IPv4 56／1400／4000 字节共 140 次，链路本地 IPv6 56／1400 字节共 100 次 | 0 丢包，没有 `protocol 0000 is buggy` |
| Wi‑Fi 键长按 | 热点开着、再按一次、在设置里关掉之后、自动休眠（临时 5 分钟）之后 | 关 → 开 → 开 → 开；休眠后按一次就打开，`disabled` 没有被存成 1。在设置里关掉后打开的那次，热点在 4 秒后又重启了一次（2 秒），原因没有查 |
| 短信文本模式 emoji | 设备上的解码函数 | `0041D83DDE00` → `A😀`；半个代理对变成替代符 |
| 锁频回读 | 数据卡上 `SPLBAND=0/3`、`SPTESTMODE?` 和 `lock get fresh` | 完整，页面数据一致 |
| `/run` | `ls -ld`、`/proc/mounts` | 0755，`nosuid,nodev` |

测完删除临时文件，锁网、休眠时间和无线设置都和测试前相同。没有测的：LTE 下的补尾、实体卡切换（8aeea2a0，没有
Pro／V50 实机）。

## fusion-1.3.3（2026-12-16）

| 项 | 结果 |
|---|---|
| 内容 | 上一节采用批次的全部改动；上机查出的基带启动（4d53efaf）和镜像链接（9737534d）；四个扩展的新版本（318fc42b）；扩展更新后重启在运行的服务、整包更新不带未改文件（0ba45763）；`/etc/sysupgrade.conf` 点名扩展目录一部分时带上整个目录（e0efc6a1）；扩展更新失败时恢复原样（08e13f90）；软件源的 dnsmasq 2.93-r5 和 OpenSSL 3.5.10（5fc1175a） |
| 发布前审查 | 三路独立检查，每条发现由第二个人复核。代码：没有发现 4d53efaf、9737534d 的缺陷，查出 sysupgrade.conf 会丢扩展配置（1.2.0-beta 起）。预演：在容器里用真实的 procd、ubus、apk、fw4 和新旧扩展包，四个扩展运行中更新、12 种互相切换、卸载都正常；安装包损坏或磁盘满时，1.2.0-beta 起的回滚会删掉原来就装着的软件包，OpenClash 的设置一起丢（原因：apk 失败时也写入新的 `world`，以前的 `fake-apk` 没有模拟这一点）。发布说明：按代码和记录逐句核对后重写 |
| 构建 | 第一次（5fc1175a，两个 Pro 预备根 `rebuild-root`）成功，保留为 `fusion-1.3.3-try1`；加入 e0efc6a1、08e13f90 后从 08e13f90 重新构建，12 分钟完成 |
| 镜像对比 | 与 1.3.2 逐文件比较内容、权限、属主和链接：三个机型都只有 busybox r6 → r8、dnsmasq-full r4 → r5、OpenSSL 3.5.9 → 3.5.10 换版本，没有增减文件；`/sbin/ip` 指向 `ip-full`，`/usr/bin/flock` 指向 `util-linux-flock`。libelf1、libgdbm、python3-cryptography 等版本号不变、内容不同，是软件源重新编译的 |
| 离线总回归（08e13f90，对比 9b8ed938） | 主树 1873 个（跳过 45），只有 `test_atd_io` 的 SIPC 读测试失败：虚拟终端关闭后先读到 EIO、再读到 0 字节，程序按设计各报一行，测试只允许一行；a1dfe021 改正测试。Pro 240 个通过（跳过 9）；Pro 发布检查 36 个脚本全部通过 |
| 镜像上的补测 | 用 1.3.3 的 MU300 镜像跑平时跳过的签名和合集用例，连同更新和服务用例共 25 个通过；四个新扩展包用真实 apk 在三个机型的 1.3.3 镜像上安装、按整包更新的方式重装，全部通过 |
| 对照工具 | `fusion-update`、`fusion_update.py` 变了，`update-ssh`、`rollback-ssh`、`update-fell-back`、`update-device-failed` 四个场景按 README 改写第一层、重录第二层，两层都没有别的差异 |
| 签名（上机用） | 维护者同意后，四个系统包和四个扩展包都在内存中签名，`ssh-keygen -Y verify` 八个都正确；升级包 `b4bd1987…`（79813026 字节） |
| U30 Air 上机：升级 | 设备先从 batch1 `rollback` 到 1.3.2（44 秒），装上并运行旧版 Nikki（用户改过 `mixin.yaml`），再用签名包 `apply --reboot`：写入约 60 秒，41 秒后 SSH 恢复，首次启动时从留存的包装回 Nikki 并运行。`/etc/config` 与升级前相比只有 Nikki 自己加的 firewall 和 luci 条目；`world` 相同；SIM2 数据、IPv4/IPv6、对 127.0.0.1 和 ::1 的 DNS（dnsmasq 2.93-r5）、HTTPS 正常；`/sbin/ip`、`/usr/bin/flock` 正确 |
| U30 Air 上机：重启 | 1.3.3 共启动 8 次（升级后 1 次，重启 7 次），基带 8 次都启动，约 60 秒内 SIM2 联网、`ping` 正常；内核日志没有 Oops/BUG/WARNING。对比：未修正的 1.3.2 是 8 次里 5 次不启动 |
| U30 Air 上机：扩展 | 按网页上传的方式（`extension-inspect-file`、`extension-install-file`）更新运行中的 Nikki：核心 1.19.34 → 1.19.35，停约 1 秒，用户文件不变，上传的文件已删除；`extension-remove` 后 `world` 复原。再用脚本对四个扩展各做一遍安装旧版、运行、更新、卸载：更新后运行的都是新文件，`uci`、用户文件、防火墙、规则、cron 不变，下一条命令不会被锁住；核心停 0.5–9 秒，DNS 最多停 7 秒，`ping` 0 丢包；卸载后软件包、`world`、防火墙与安装前相同，0 个问题。测试前后 `/etc/config` 相同 |
| 上机看到的旧问题 | 1）更新不保留 `/etc/uhttpd.crt` 和 `/etc/uhttpd.key`（镜像不带这两个文件，`conffiles_static` 里没有它们，`owrt_keep_changed` 就不处理），每次升级都重新生成，用户换上的证书也会丢；原版 sysupgrade 按 `uhttpd.conffiles` 保留。以前的版本就这样，已写进发布说明，留到以后修。2）卸载 PassWall2 会留下指向 busybox 的 `base64`、`nohup`、`timeout` 死链接，卸载 OpenClash 会留下 `/lib/upgrade/keep.d/luci-app-openclash`；都无害 |
| GitHub 测试 | 第一次在 a1dfe021 上失败：同版本更新的测试第二轮写穿了指向 `/root/rules.list` 的链接，root 能写、普通用户不能，42edac1a 改正测试；重跑后 Windows、Ubuntu、macOS 全部通过。“Mainline kernel build”总是取最新的 6.18.y，6.18.68 改了 UFS 接口，`main` 从 2026-12-14 起就因此失败；1.3.3 用 6.18.67，不受影响 |
| 发布 | 维护者同意后签名扩展目录（`8553118d…`）和发布索引（`7b481309…`），发布日期 2026-12-16。先更新固定发布 `extensions`（四个新包先传，再换目录、签名和合集，旧包保留），再发布 `fusion-1.3.3` 并设为最新版，11 个文件的 SHA-256 与本地一致；附注标签指向 08e13f90，`main` 快进 |
| 发布后核对 | 1.3.2 镜像的容器里用它自己的 `fusion-update` 对真实 GitHub：`check` 查到 1.3.3，下载目录是 `releases/download/fusion-1.3.3`，`download` 的文件与签名包相同，扩展目录列出四个新版本。U30 Air 这次能直接连 GitHub：`check` 报已是最新，`extension-install homeproxy` 在线安装 9 秒完成，卸载后 `/etc/config`、`world`、cron 与之前相同 |

扩展包（未签名构建，默认镜像是 1.3.3-batch1，另在 1.3.0–1.3.2 的九份镜像上核对）：

| 包 | 字节 | SHA-256 | 清单 SHA-256 |
|---|---|---|---|
| openclash-0.48.002-3 | 31114966 | `cb36f0a9…` | `c4c4a476…` |
| nikki-1.27.0-1 | 25660035 | `02c6a4cc…` | `7a02de43…` |
| homeproxy-26.275.28698-3 | 16255579 | `f50a4c0a…` | `b8b28dd8…` |
| passwall2-26.12.1-1 | 36095098 | `17a144ed…` | `581d1304…` |

两个 mihomo 逐字节相同（`27238fa4…`），Xray 是官方的 26.11.9-r2，sing-box 是 1.13.21-r2。

## 1.3.3 之后（开发中，未发布）：先升级系统，再更新扩展

| 项 | 结果 |
|---|---|
| 内容 | “扩展包”页和更新确认框在有新系统时建议先升级系统；清单和扩展索引可选的 `min_system`，系统较旧时设备、网页和桌面安装器都拒绝；`check` 和 `extensions` 互相顺带刷新对方的索引；“系统更新”页提醒已装扩展有新版本。设计见 [扩展包设计](EXTENSIONS.zh-CN.md) 和 [设备端全量更新](FUSION-UPDATE.zh-CN.md) |
| 限制 | 1.3.3 及以前的系统不认识 `min_system`，也没有这些提示，只能靠发布说明 |
| 审查 | 四路独立检查，每条由第二个代理复现，13 处全部属实并修正，各有测试。主要的：上传的合集在系统升级后仍按旧系统判断；从“扩展包”页点“去升级系统”时检查撞锁，按钮卡住约 30 秒；签名另有跳转目录时把它记成下载目录；顺带刷新会换掉 `--source` 取来的索引、删掉没下完的扩展包，最长要等约 100 秒（现在合计最多 15 秒） |
| 对照工具 | 更新器的四个文件变了，`update-ssh`、`rollback-ssh`、`update-fell-back`、`update-device-failed` 按 README 改写第一层、重录第二层，都没有别的差异；`plan-extension-bundle` 不变 |
| 离线测试 | 主树 1887 个通过（跳过 46），Pro 240 个通过（跳过 9），Pro 发布检查 36 个脚本全部通过；带 Python 的 1.3.3 镜像里另跑签名、合集和版本限制的用例 23 个通过；安装器引擎（Go）全部通过 |
| U30 Air（1.3.3，只读） | 新程序放在 `/tmp`、用单独的状态目录访问真实 GitHub：`extensions` 6 秒、`check` 3 秒，两份索引都取到；系统更新源连不上时 `extensions` 17 秒，结果照常。设备自己的状态没有改动。网页和安装没有上机，留到下一版的实机轮次 |

## 1.3.3 之后（开发中，未发布）：整包更新保留证书、页面设置和用户规则文件

| 项 | 结果 |
|---|---|
| 内容 | `mu300-update` 的 `owrt_keep_changed` 现在读 `/lib/apk/packages/*.conffiles` 和 `/lib/upgrade/keep.d/*`，登记的文件和目录里，设备或用户新建、改过的文件带进新系统；规则见 [设备端全量更新](FUSION-UPDATE.zh-CN.md) |
| 以前会丢的 | HTTPS 证书和私钥；网页保存的 CPU 核心、CPU 空闲、网络性能设置（`/etc/unisoc-*.json`）；`/etc/nftables.d`、`dnsmasq.d`、`udhcpc.user.d`、`odhcp6c.user.d`、`profile.d`、`luci-uploads` 里用户的文件 |
| 历次镜像 | 构建机上 71 个根系统镜像：在这些目录里没有去掉过文件，都不带 `/etc/uhttpd.*`，不会把旧文件或共用私钥带回来；不属于软件包的只有 `profile.d/mu300.sh` 和 `mu300-update.sh`，规则不带 `mu300*.sh` |
| 真实镜像 | MU300、U30 Pro、F50 Pro 的 1.3.2 → 1.3.3，用镜像自带的 busybox 跑完整 `apply_one`：带过去的文件逐字节相同，属主和权限不变；与旧代码的结果只差这些文件。1.3.3 的 `conffiles_static` 每个机型 42 条，与 apk 数据库的校验和全部一致 |
| 不带链接的理由 | 实测 nft 1.1.5：`include "目录/*.nft"` 里有一个指向不存在文件的链接，整个规则集都不加载 |
| 对照工具 | 测试包里带着 `mu300-update`：两层基线只换 6 个一一对应的哈希和脚本大小，`golden_diff.py` 报 0 处未声明的差异；重跑 156 个场景，两层全部一致 |
| 离线测试 | `tests/test_update_kept_conffiles.py` 26 个用例，其中 9 个在只保留证书的前一提交上失败。受影响的 16 个模块用 root 和设备上的 ucode 跑，267 个通过（跳过 3）；核心的 7 个模块用普通用户和 root 各跑一遍，各 164 个通过（普通用户跳过 1 个改属主的用例）。当时构建机的 `sync` 卡在等 FUSE 应答，这几轮把 `sync` 换成了空操作。重启 WSL 后用真正的 `sync` 重跑完整测试：主树 1908 个通过（跳过 46），Pro 240 个通过（跳过 9），Pro 发布检查 36 个脚本全部通过。GitHub 的 Ubuntu 测试先失败了一次：它的 busybox 没有编译 awk 的数学函数，而 `owrt_pkg_sum` 用了乘方 `^`；改成乘法循环后，在同版 Ubuntu 容器里通过。设备的 busybox 有数学函数，不受影响 |
| 限制 | 没有上机，留到下一版的实机轮次。1.3.3 及以前的设备从网页升级，用的是旧系统的更新程序，这一次仍会丢；电脑端 `--update` 不受影响 |

## 1.3.3 之后（开发中，未发布）：U30 Pro、F50 Pro 重启后热点消失

**影响 fusion-1.0.0 到 1.3.3 在 U30 Pro、F50 Pro（含 M3 Pro）上的全新安装。** 首次开机热点正常，重启后没有热点，以后每次开机再多一个空的网卡配置。
USB 管理和移动数据不受影响。从别的系统更新过来、配置里写着 `phy0` 的设备不受影响。

| 项目 | 内容 |
|---|---|
| 原因 | Pro 的 AIC8800 是 SDIO 卡，设备路径里带卡地址（真机日志里是 `mmc2:d9c8`）。参考项目 33333s 在真机上记录过：这个地址每次开机都变，所以它按名字 `phy0` 找网卡。我们在 `7d44e0da` 删掉了镜像自带的无线配置（里面有固定密码，也有 `phy0`），改由首次开机生成，而 OpenWrt 的检测写的是路径 |
| 改法 | 新增 Pro 专用的 `/usr/libexec/u30pro-wifi-radio`，由 `openwrt-wifi-config` 调用：网卡改用名字 `phy0`，不留路径。所有带这种路径的网卡都是同一张卡，所以合并成一个 `radio0`（中继页和频段切换用这个名字），参数优先取已经按名字工作的那个，其次取开着热点的，再次取用户设过的。用户的网络全部移过来，一个不删；保留的网卡上已经开着热点，或者它本来就能工作时，原先失效的热点移过来后保持关闭，可以在网页里打开。接口名 `wlan0` 归正在用的热点，首页开关和指示灯才会对应到它；用户在适配设置里选过别的接口时不动。OpenWrt 自己加的空网络删除。有未提交的修改时不动。从其他机型恢复的配置（PCIe 路径）也能认出来 |
| 时机 | 新增 `hotplug.d/ieee80211/05-u30pro-radio`，在 OpenWrt 的检测之前先修好，检测就不会再加网卡；它和开机服务用同一把锁。驱动在一次开机里重新加载时网卡叫 `phy1`，也会跟着改 |
| 重现 | 1.3.3 镜像自带的 `uci`、`ucode`、检测脚本和 netifd，每次开机换一个卡地址：旧脚本第二次起 `radio0` 找不到网卡，四次后有四个网卡配置；新程序四次都找到，只有一个。八种用户配置结果都对；另有 1200 种随机配置，没有丢网络、丢参数或让关着的网络自己打开；检测和开机服务同时启动 40 次，没有一次多出网卡；120 个残留网卡处理 0.02 秒（电脑上） |
| 离线测试 | `platforms/ums9632/tests/test_u30pro_hotspot_defaults.py` 的 `ProRadio`，16 个用例 |
| 限制 | 没有 Pro 实机。“地址每次开机都变”来自参考项目的真机记录，没有亲自测过；hostapd 在重现里是替身，只记录收到的配置。热点和中继同时开着能否正常工作没有测过 |

更新前的临时办法：用 USB 连上设备，在终端运行下面的命令，设备会重启。名称和密码不变。要重启才有效：
当时另一个网卡配置还指着同一张卡，netifd 会用它的空配置把热点清掉。

```sh
uci set wireless.radio0.phy=phy0; uci -q delete wireless.radio0.path; uci commit wireless; reboot
```

## 1.3.3 之后（开发中，未发布）：常驻程序的内存慢慢增加，首次开机断电

| 问题 | 改法 | 依据 |
|---|---|---|
| ucode 的计时器触发以后不会自己释放，连同回调一直留到 `cancel()`。`mu300-sysd` 每次检查指示灯留下一个（5 到 90 秒一次），蓝牙页开着时每个事件留下一个，流量提醒每次推送一个 | 触发时先 `cancel()`。回调和计时器互相引用时也不会释放，所以同时清掉变量 | 每个约 200 字节。U30 Air 连续开机 18 小时，`mu300-sysd` 占 2 MB，影响很小，但会一直增加。`gc('count')` 计数：旧的蓝牙事件程序每 1000 个事件多约 9000 个对象，新的不增加。`tests/test_fired_timers.py` 同时检查所有随包程序不再这样写 |
| 首次开机先保存 `system`，其中的 `mu300_leds` 表示“已经设置过”。在它和 `network` 之间断电，下次开机就不再写 LAN、WAN 和 DHCP 的默认值 | `90-mu300` 最后才保存 `system` | 审查时读代码发现，没有遇到过。`tests/test_model_name.py` |

## 1.3.3 之后（开发中，未发布）：核对上游时找到的七个问题

2026-12-16 核对“我们修过、原版还有”的缺陷时，反过来发现我们自己的七处。都没有上机，留到下一版的实机轮次。

| 问题 | 改法 | 依据 |
|---|---|---|
| 热点名或密码带 `'` 时，首次配置得到残缺的热点（1.3.3 镜像重现） | `openwrt-wifi-config` 给 uci batch 的值加引号 | 名称带 `'`：没有名称、加密方式和密码，内核拒绝空名称，热点起不来；密码带 `'`：有加密但没有密码，看得到、谁都连不上。都不会变成无密码热点（用镜像的 wifi-scripts 生成配置，在带 `mac80211_hwsim` 的 6.18.67 用户态内核里实测）。已经这样装坏的设备更新后不会自动修好，要在网页里重设名称和密码 |
| 安卓热点名里的 `&`、`<`、`>`、引号变成 `&amp;` 之类 | 四个读取处都解码，`&amp;` 最后解 | `tests/test_hotspot_names.py`；另用 U30 Air 原厂的 mksh 和 toybox 跑过 57 组 |
| 内核丢了承载的 IPv4 地址后，地址补回、默认路由不回来 | 先向 netifd 撤回 IPv4 再上报；任何一次上报失败都从头重试 | 真实 netifd 重现，旧脚本失败。代价是多一次 `ifupdate` 事件。仍不处理：只有路由被删、地址还在的情况（例如网卡被手动关再开），仓库里没有脚本会这样做 |
| 读不到 netifd 设备信息时 fw4 不输出任何规则，开机碰上就没有防火墙 | 告警，这次不建 flowtable，其余规则照常 | 1.3.3 的代码在没有 ubusd 时输出 0 字节；上游 `90056b8a` 先指出。见 [FLOW-OFFLOAD](FLOW-OFFLOAD-20261105.zh-CN.md) |
| F50、V50 的移动数据监视程序每检查一轮正常就退出，30 秒后由 procd 重新启动 | `led_up` 最后一步的返回值是 1，`set -e` 下结束了整个程序；现在总是正常返回 | 旧脚本的测试里第一轮就退出。掉线重连没有因此失效：检查结果不正常时不走这一步 |
| 换卡或拔卡后（关机时），新卡读不全时首页显示上一张卡的 IMSI、ICCID | 读不全时只沿用本次开机存下的身份，`mu300-modemd` 和 shell 版一致 | 两个程序的旧版都重现；新卡读得全时本来就正确 |
| `mobile-data signal` 在 5G SA 下显示 `+CSQ: 99,99` | 读 `+CESQ` 的 NR 字段 | #471 的应答；网页早已这样读 |

对照基线：测试包带着两个安装脚本，读取热点名的命令本身也在记录里。两层都只换 8 个一一对应的哈希、3 个脚本大小和
这条命令的文本，`golden_diff.py` 报 0 处未声明的差异，156 个场景两层全部一致。

另记两个旧缺陷，这次没有改。`fw4 reload` 在 nft 拒绝规则时也返回 0，所以流量卸载开关的
`offload_apply_failed` 不会触发，页面会显示成功。锁小区的读回（`AT+SPFORCEFRQ`）没有应答时，锁定页显示成没有锁小区；
不知道各机型是否都支持这条命令，要先在实机上看过应答，才能把“没有应答”当成读取失败。

## 1.3.3 之后（开发中，未发布）：2026-12-17 合并的修复

都只有离线测试，没有上机，留到下一版的实机轮次。

| 问题 | 改法 | 依据 |
|---|---|---|
| U30 Pro、M3 Pro 电量耗尽时不关机，一直运行到硬件断电（Pro 镜像带着 `unisoc-battery` 的文件，但没有启动链接） | 有电池的 Pro 机型启用公共的低电量保护：0% 且不在充电，或持续欠压（门槛取自本机设备树的 `cm-shutdown-voltage`），正常 `poweroff`。接着外部电源时只认“充电中”，PD 硬复位、开始充电的瞬间和用户暂停充电都不算拔线。F50 Pro 没有电池，不启用 | 见 [U30 Pro 低电量](../platforms/ums9632/docs/U30PRO-LOW-BATTERY-20261217.zh-CN.md)。`test_u30pro_battery_guard.py` 在真实 ubus 上由电量历史唤醒、只关机一次；外接电源时 0% 不关机 |
| M3 Pro 长按电源不能关机，网页的按键设置不起作用（到 1.3.3 为止 Pro 镜像里没有服务启动按键程序） | 新服务 `m3pro-buttons`，只在 M3 Pro 上运行，只开按键部分，做法同 `f50pro-buttons` | `test_m3pro_buttons.py` |
| 装着 dikeckaan/mu5358-linux 的 U30 Pro、F50 Pro，安装器直接覆盖它的启动分区；卸载说什么都没装 | 新装在写任何分区之前检查 Linux 槽的 init_boot（在线缩小在缩小之前检查）；卸载只读找到 `mu5358root`，说明位置并指向那个项目自己的安装器，不删它 | 单元测试和假设备 |
| 面板的蜂窝数据停在“刷新中”，数值越来越旧，直到重启（采集锁或通道池的锁里 pid 为空，锁多旧都不收回；原版 #595） | 空 pid 只在锁目录建好后 5 秒内算正在获取，过后收回；时钟回拨时也收回。`mu300-modemd` 和 `cell` 同一规则 | `tests/test_modemd.py`：旧代码六项失败 |
| 记住过接入点的 SIM 再也回不到全局 APN（弹窗的复选框被禁用，后端回 `apn_scope`） | 复选框可改；取消“记住”时先写 WAN 的 APN 并保存，再只删这张卡的绑定，失败时把 WAN 改回去。按卡槽里实际的卡解绑，不用缓存的 ICCID（kano b7711366） | `tests/test_apn.py` 在独立的 UCI 树上跑 RPC；`test_apn_ui` 的浏览器检查。旧代码四项失败 |
| 开机第一次免 DNS 校时成功后，常驻的 ntpd 只剩 4 个 Cloudflare 地址，它们不通就没有别的可试 | 常驻的 ntpd 总是带着这 4 个地址和 4 个域名。默认服务器按用户选择改成 time.apple.com、time.windows.com、time.cloudflare.com、time.aws.com，只替换没改过的 OpenWrt 默认列表（`96-unisoc-ntp`）。busybox ntpd 同时问全部服务器，没有主备 | `tests/test_ntp_start.py`、Pro 的同名检查。旧程序三项失败、两项出错 |
| M3 每次开机按 U30 Air 的接线驱动 NFC 复位脚（GPIO 190）和 I2C 2-0x57，网页还给出 NFC 开关 | `mu300-nfc` 见到 M3 标记就以 3 退出，不碰 GPIO 和 I2C；面板把 3 当作不支持，隐藏 NFC 卡片（kano #4 的 NFC 部分） | `tests/test_device_scripts.py` 在 M3 根目录上跑全部 NFC 命令，复位脚、总线和锁都没动。M3 没有 NFC 标签的说法来自 PR，没有 M3 实机 |
| 用 `wifi-client` 保存的 Wi-Fi 在 OpenWrt 上重启后从来不会加入（开机服务没有启用，共六处原因；原版 #594） | 六处都改：装 wpa-cli、不用 wpa_passphrase，开机服务等 wlan0，控制套接字在 /var/run，不再 `wifi down`，DNS 交给 dnsmasq | `tests/test_wifi_client_openwrt.py` 在 OpenWrt 25.12.6 容器里用真实的 netifd、wpa_supplicant 和报文测 |
| 加入别的 Wi-Fi 后，USB 和热点上的设备怎么上网（用户决定：只能上网，进不了那个 Wi-Fi 的内网，同原版） | wlan0 进 fw4 的 wan 区，对方的内网拒绝。IPv6：对方有 IPv6 就经它走（NAT66）；没有就暂停局域网的 IPv6，离开时恢复，只还原仍是暂停值的设置；用户把 SIM 设成优先时不暂停。规则和事件处理在一个 ucode 模块 `uplink-share` 里，由内核的 rtnetlink 事件驱动，不轮询。IPv6 只挡得住对方通告的前缀和路由 | `tests/test_wifi_client_sharing.py`：容器里真实的 fw4、odhcpd 和报文，重复三轮；`tests/test_uplink_share.py`：21 处变异都被抓到 |
| 加入的 Wi-Fi 的默认路由输给 SIM（`mu300cell` 自己装 metric 0 的默认路由；原版 #591） | 用户决定 Wi-Fi 优先：`90-mu300` 只在协议是 mu300cell 且没设 metric 时给 wan 设 100，用户设的不动；Wi-Fi 50，Pro 的 wwan 40。运营商的 DNS 服务器经承载走 | `tests/test_cellular_route_metric.py` |
| U30 Pro 的 Wi-Fi 中继：中继上的设备能进对方内网；规则写死 wlan1 和 wwan；升级后的旧中继没有 IPv6 | 规则同 `wifi-client`；设备名从 netifd 取，网络名从 STA 的配置取（phy0-sta0、不叫 wwan 的网络都行）；升级时 `u30pro-relay-share migrate` 补上 wwan6 | `test_u30pro_relay_share.py`、`test_u30pro_relay_sharing.py`：从没有 wwan6 的旧配置开始跑迁移 |

2026-12-18 对上面三行 Wi-Fi 上行修复做了第四轮复核，确认的问题全部修掉，小问题也一起修了。每块修完后，都由另一个代理对照旧代码复现核对；核对中新发现的问题也已修掉。

| 问题 | 改法 | 依据 |
|---|---|---|
| 暂停局域网 IPv6 时，模块自己的 uci 提交会把别人暂存的修改一起写进闪存，`mu300cell-v6` 发布 DNS 列表时还会把暂停本身也写进去（libuci 带自己的暂存目录照样读写 `/tmp/.uci`） | 模块自己的提交按路径加载配置包，只写自己改的键，别人暂存的修改留在暂存区。DNS 列表改走 `mu300-uplink-share commit-list`。防火墙区的记录先落盘再提交，提交失败就撤回 | `tests/test_uplink_share.py` 的 `UciInTheImage` 在 OpenWrt 镜像里用真实的 uci、rpcd 测；夹具的暂存区放在私有的 `/tmp/.uci` |
| 暂停期间用户自己改 ra（LuCI、手改、命令行），恢复时被改回 relay；别人提交时顺带写进闪存的 `ra_lifetime=0` 恢复后留在闪存里 | 暂停时同时暂存一个标记，只有标记被提交了才算暂停被写进了闪存。恢复时只在提交的 ra 和 ra_lifetime 两个值与暂停时完全一致才改回 ra；暂停写的寿命 0 只要还在闪存里就改回原值 | 镜像里真实的 rpcd 和 uci 各场景。剩下一个分不出来的情况：暂停期间用命令行设成和暂停完全相同的值再提交，会被当作暂停撤回，已写进文档 |
| 运营商 DNS 的 /32 主机路由把局域网转发到这些地址的流量也拉到承载上 | 主机路由放进 530 表，只有本机自己的流量（`iif lo`）查这张表，而且排在主表里比默认路由更具体的路由之后，所以落在已加入网络子网里的 DNS 仍经那个网络走 | `tests/test_cellular_route_metric.py`：真实 netifd 下 18 项 PASS，断开后路由和规则都清掉 |
| MU300 收不到 RA 里的路由信息选项（RIO）和路由器优先级（内核配置缺 `CONFIG_IPV6_ROUTER_PREF`、`CONFIG_IPV6_ROUTE_INFO`） | `upstream/mu300-mainline.config` 补上两项，Pro 和原厂内核本来就有。**下次构建要重编 MU300 内核才生效。** wlan0 只接受 /16 及更长的 RIO | `tests/test_kernel_config_route_info.py`。WSL 内核没有这两项，RIO 本身没有在内核上跑过 |
| 移动数据断开时，开着 IPv6 共享的局域网留着一条失效的 IPv6 默认路由；每次重拨又会来回暂停、恢复，各重载两次 fw4 和 odhcpd | 局域网没有前缀就暂停；前缀消失后先给 10 秒宽限，重拨回来就不动。server/NAT6 模式的局域网按它自己的前缀判断（含 ULA） | 夹具和变异测试；三次重拨从 6 次重载降到 0 次 |
| 刚连上时 Wi-Fi 的 IPv6 路由在决定之前就排到移动数据前面；`METRIC=0` 关掉 IPv6 还反复重新请求 RA；带源地址的默认路由被当成可用 | 连上时先排在移动数据后面（8192），决定后再提前；跃点限制在 1 到 1023，写入后读回确认；每次跃点变化只重新请求一次 RA；带源地址的默认路由不算可用 | 夹具，以及 `RealEnvironment` 在网络命名空间里用设备的 ucode 测 |
| `mu300cell-v6.sh` 丢了可执行位 | 恢复 0755，测试检查索引里的权限 | `ProtocolScripts` |
| 重新加入时，旧的 udhcpc 还活着，它退出时删掉新 udhcpc 的 pid 文件；开机清理在无线仍连着时清掉规则 | 按 `/proc/PID/cmdline` 认准旧的 udhcpc，直接结束；开机时仍连着网络就保留规则 | `tests/test_wifi_client_openwrt.py`；报文测试检查每次加入只剩一个 udhcpc，离开后一个不剩 |
| 1.3.3 关掉的热点，升级后要不要恢复 | 不做迁移：1.3.3 留下的状态和用户自己在面板上关热点完全一样。迁移会在升级后第一次开机时，把用户关掉的热点全部打开，之后一直开着，直到用户再关掉。原因写进 `docs/FINDINGS.md` | 在 1.3.3 镜像里复测 |
| U30 Pro 中继：有两个 STA 时规则失效、放行对方内网；LuCI 建的中继拿不到 IPv6；用户关掉或删掉的 IPv6 配套接口被加回；中继进程重启时局域网 IPv6 解除暂停 10 秒；热插拔为不相关的设备也抢锁 | 只认生效的那个 STA，其他 STA 的设备单独挡住；设备出现时补上配套接口并单独提交，别人暂存的修改不提交，暂存了网络或无线修改时不重载 netifd；记录写在网络自己的配置节（`mu300_companion`）；用户关掉或删掉的不再加回；重启时如果暂停还在就保持；tun0、热点和不相关的设备不抢锁 | `test_u30pro_relay_share.py` 各场景和变异测试；`test_u30pro_relay_sharing.py` 从升级后再在 LuCI 加入中继开始测 |

之后又对局域网 IPv6 的暂停和恢复（`uplink-share`）、U30 Pro 中继做了几轮复核，确认的问题全部修掉，小问题也一起修了。每轮修完都由另一个代理对照上一版复现核对。细节见 `docs/FINDINGS.md` 的 IPv6 一节：

| 问题 | 改法 | 依据 |
|---|---|---|
| 暂停期间用户用 `uci commit` 提交了 `ra=relay`（局域网本来是 server 时，在 LuCI 改成 relay、hybrid 也一样）：odhcpd 已经在转发运营商的路由寿命，暂停其实不起作用，状态却仍说局域网 IPv6 已暂停 | 只有 odhcpd 读到的是 server、寿命是暂停写的值，才算暂停；否则按 `dhcp.lan` 自己的值重做记录，重新暂存 | 夹具和变异测试；`UciInTheImage` 用镜像里真实的 uci |
| 暂停期间用户在 LuCI 把局域网改成 server/NAT6：局域网按寿命 0 一直暂停着；暂存被撤掉后，用户的 server 又被当成暂停，odhcpd 发默认路由，转发出去的 IPv6 却全被拒绝 | 暂停期间局域网的模式按 `dhcp.lan` 自己的值算（`mu300-uplink-share lan-mode`，`ndp-learn` 每次用时读），从守护进程下一次决定起生效 | 同上，加 `LanModeInTheImage` |
| 用户自己用 `uci set`、`uci delete` 暂存的 `ra`、`ra_lifetime`（暂停前或暂停期间）：重新暂停时被盖掉，之后一 `uci commit` 就丢了；恢复时的撤销把没提交的也撤掉；暂停期间先设 hybrid 再设 server，恢复后暂存的是被替换掉的 hybrid；暂停前暂存的寿命 0 被丢掉 | 每个键别人最后一次的修改都算用户的，不管是什么值：重做记录时当作 `dhcp.lan` 自己的值，恢复撤销之后重新暂存。记录里存下暂停留下的修改，用来分出之后别人的修改。剩下的限制：记录里没有这些修改时（旧版本留下的记录，或者暂停查看和保存之间有人改了暂存），用户暂存的 `ra=server`、`ra_lifetime=0` 仍当作暂停的值，已写进 FINDINGS | 夹具各场景和变异测试；镜像里真实的 uci 走重启、撤销、提交 |
| `mu300cell-v6` 发布 DNS 列表时，暂停期间把 `dhcp.lan` 所有 ra、ra_lifetime 暂存行都当成暂停的：别人暂存的 hybrid 不会推迟发布，列表一提交、odhcpd 一重载就按没提交的 hybrid 转发，这期间暂停不起作用 | 只跳过设成暂停自己的值的行（ra 为 server、寿命 0、标记），其他暂存照样推迟发布 | `test_cellular_mobility`；镜像里真实的 `publish_dns6` |
| 恢复时撤销提交不了（闪存只读或满）：原来先撤掉暂存再重新暂存用户的值，用户最后改成和暂停相同的值（hybrid 之后 server、1800 之后 0）就什么也没暂存，下次恢复时换成了局域网原来的值 | 先提交撤销，失败就什么都不动：记录和所有暂存原样留着，odhcpd 照旧，等下次恢复。代价（接受的，不是缺陷）：暂停用 `uci -t 目录 commit dhcp` 提交、又仍在暂存区时，撤销失败期间用户在 LuCI 提交的 ra 或寿命不生效，局域网仍按寿命 0 暂停；设备上没有这样提交 dhcp 的地方 | 夹具；`UciInTheImage` 把 `/etc/config` 重新挂成只读，用真实的 uci 测。真实的只读或写满的闪存没有上机测过 |
| U30 Pro 中继升级迁移：配套接口的检查用了不带 `whole()` 的锚定匹配（libucode 2026.07.09 起按多行匹配）；迁移和别人的暂存一起提交 | 改用 `whole()`；迁移单独提交，只看已提交的配置 | `test_ucode_whole_match`；`test_u30pro_relay_share` 的迁移各例 |
| 测试本身：几处变异（暂停前暂存后重启或撤销、暂停期间保存寿命、两次修改只认第一次、撤销失败时仍重新暂存）所有测试照样通过 | 补上对应场景，变异加进 `test_the_fixture_catches_broken_key_lines` | 同名测试：这些变异现在都失败 |

第五轮复核另外找到一个 1.0.0 起就有的问题，也已修掉：

| 问题 | 改法 | 依据 |
|---|---|---|
| OpenWrt 上扫描模式不起作用：只有 Ubuntu 的热点服务读它的文件，工具箱的“关掉热点重启”重启后热点照样打开，状态却说会关着；`scan-mode off` 不拿锁，不管热点是不是用户自己关的都打开，连着网络时也打开 | 没有加入网络时，开机服务在 netifd 启动前关掉热点设置并记下（和加入网络一样）；扫描模式期间不开热点，加入失败后无线仍是客户端，可以再试；`scan-mode off` 拿锁，连着网络时拒绝并提示先断开，只还回原来开着的热点（用户在面板、按键或 LuCI 无线页面上关的热点一直关着，见下面第六、七轮） | `tests/test_wifi_client_openwrt.py`；`ScanModeInTheImage` 在 OpenWrt 镜像里用真实的 uci、rc.common 和工具箱走完整个流程，旧代码停在“重启后热点照样打开” |

第六轮复核找到扫描模式改法的两个问题和两处小毛病，都已修掉：

| 问题 | 改法 | 依据 |
|---|---|---|
| 1.3.3 及以前的 `scan-mode on` 写的是空文件，在 OpenWrt 上本来不起作用，也没有哪次加入能结束它（#594），试过“关掉热点重启”的用户都留着它，升级又会把 `/etc/mu300` 整个带过来。第五轮的改法把它当成扫描模式：升级后第一次开机起热点一直关着，用户什么也没做 | `scan-mode on` 在文件里写一行自己的标记，OpenWrt 上只认这一行。没有标记的旧文件由开机服务删掉并记进日志，热点保持原样；状态和 `start_ap` 也不认它。Ubuntu 的热点服务照旧只看文件在不在 | `test_a_scan_mode_file_an_older_release_left`；`ScanModeInTheImage` 在 1.3.3 镜像里先用 1.3.3 自己的 `scan-mode on` 和开机服务，再换成新的 wifi-client，连开两次机热点都开着，旧改法第一次开机就关掉 |
| 扫描模式或加入网络期间，用户在面板或用 Wi-Fi 键把热点开了又关，之后 `disconnect`、`forget` 或 `scan-mode off` 又把它打开：wifi-client 记的“欠一个热点”没有清掉 | 面板和按键都经过 `hotspot.uc` 的 `set()`：用户对这个热点（wifi-client 占用的第一个 wifi-iface）的开关保存后，或者热点本来就是要的状态，就清掉这条记录，之后离开不再还回；被拒绝的开关不动它。这是 wifi-client 之外最小的一处改动。LuCI 自带的无线页面和手动 uci 不经过它（LuCI 的开关见下面第七轮） | `TheUsersSwitchSettlesTheOwedHotspot`；`ScanModeInTheImage` 用镜像里真实的 uci 走“扫描模式开机、面板开、面板关、三种结束方式、再开机”，旧代码三种都把热点打开 |
| `wifi-client help` 和 `scan-mode on` 的提示漏了 `forget` 也会结束扫描模式 | 补上 | `test_scan_mode_keeps_the_hotspot_off_at_boot` |
| Ubuntu 上连着网络时 `scan-mode off` 现在也会拒绝（以前删掉文件，热点服务因为 ACTIVE 文件不启动），测试名却写着 Ubuntu 不变 | 行为保留（两个系统一致，离开网络就结束扫描模式），写进 `docs/FINDINGS.md`；测试改名为 `test_scan_mode_on_ubuntu_and_its_one_change` | 同名测试 |

第七轮复核找到一个问题和两处小毛病，都已修掉：

| 问题 | 改法 | 依据 |
|---|---|---|
| 扫描模式或加入网络期间，在 LuCI 自带的无线页面把热点开了又关，之后 `disconnect`、`forget` 或 `scan-mode off` 又把它打开（`disconnect`、`forget` 对 c042596e4 是回退）。第六轮说没有事件能分辨，这不对：rpcd 的提交和应用会发 procd 的 `config.change`，netifd 就是这样应用 LuCI 的无线修改的 | `mu300-post` 加一个 wireless 的 procd 触发器，运行 `wifi-client settle`：在 wifi-client 的锁下，热点保存的设置是开着时清掉“欠一个热点”的记录，和面板的开关一样。`mu300-wifi-client` 这个 procd 服务是加入网络时 IPv6 守护进程的，随它设置和删除，放不了触发器。只关不开分不出是用户还是 wifi-client 自己关的（同样是 `disabled=1`；wifi-client 自己的 `uci commit` 不发事件，之后 `reload_config` 发的事件看到的设置是关），所以仍按欠着处理；开过之后再关就是用户的（带回滚应用、没确认就被 rpcd 回滚的开启，见第八轮）。procd 一次只跑一个触发器命令（netifd 对同一次修改的重载也在其中），锁被加入网络占着时在后台等，不堵 procd；`wifi-client scan` 关热点也改在锁下。手动 uci 后跑 `reload_config` 一样有事件；只跑 `wifi` 没有事件，离开时仍会还回。Ubuntu 不变 | `test_wifi_client_openwrt.py` 的 settle 各例（锁被占时立即返回、锁放开后才读设置）；`ScanModeInTheImage.test_luci_switches_the_hotspot_during_scan_mode` 在镜像里起真实的 ubusd、procd、rpcd，经 rpcd 开、关热点（第八轮改成 LuCI 实际发的请求），再走三种结束方式和下一次开机，87809f2dd 的代码三种都把热点打开 |
| `test_hotspot_key_toggle` 原样复制 `hotspot.uc`，测试以 root 运行时，开关会删掉测试机真实的 `/etc/mu300/wifi-client-had-ap` | 复制时把记录路径换到测试目录，并检查模块里不再有真实路径；其他复制或加载 `hotspot.uc`、wifi-client 的测试都已核对 | `test_the_key_settles_the_owed_hotspot_in_the_test_root`：旧测试删的是测试机上的文件，测试目录里的留着 |
| 没有测试固定“开关已保存、netifd 重载失败”时也清掉记录 | `TheUsersSwitchSettlesTheOwedHotspot` 加这一例（ok 0、saved 1、设置已提交、记录已删）；复核的 m3 变异（重载成功后才清）现在会失败 | `test_a_switch_saved_whose_reload_failed` |

第八轮复核找到两个问题，都已修掉：

| 问题 | 改法 | 依据 |
|---|---|---|
| LuCI 的测试发的不是 LuCI 实际发的：测试在会话里 `set disabled=0`、带回滚 apply 再 confirm；镜像里的 `wireless.js`（`network_updown`）启用时删掉这个网络和它的 radio 的 `disabled`，禁用时两个都设成 1（radio0 上没有别的网络），然后立即应用、不带回滚（apply_unchecked）。把 settle 的“不是 1 就算开”改成“是 0 才算开”（复核的 M1 变异），所有测试照样通过 | 测试改成 LuCI 实际的请求：启用是 rpcd 的 `delete`（radio0 只在设了时删），禁用是两处 `set` 为 1，`apply` 不带回滚、不 confirm；编辑对话框的“保存并应用”才带回滚并确认；netifd 的替身也看 radio0 的设置；单元测试加上选项被删掉（LuCI 的启用）这一例。代码本身不用改 | `test_a_switch_on_in_luci_settles_the_owed_hotspot`（删掉、0、1 三种）、`test_luci_switches_during_scan_mode_are_the_users`、`ScanModeInTheImage.test_luci_switches_the_hotspot_during_scan_mode`：M1 在这三处都失败 |
| 带回滚应用的开启没有确认、被 rpcd 回滚后，热点关着却不再欠，结束扫描模式时不还回（87809f2dd 还会还回）。FINDINGS 和镜像测试说这是 LuCI 应用了没确认，这不对：LuCI 无线页面列表里的启用/禁用和编辑对话框里的那个（`_toggle`）都经过 `network_updown`，都不带回滚（这里原来写的是编辑对话框里没有这个开关，第九轮更正），只有别的 rpcd 客户端（`ubus call uci apply` 带 `rollback`）会这样 | rpcd 的快照（`/var/run/rpcd/snapshot-files/wireless`）还在时，也就是还没确认也没回滚，settle 只把记录放到一边（`/run/mu300-wifi-client-had-ap.rollback`，记下配置文件的 inode 和 rpcd 的副本）。回滚时 rpcd 把副本写回同一个文件再发事件：记录放回去，热点仍欠着；这期间如果已经离开（离开时不欠，没有还回），而现在没有别的占着热点，就立即还回。确认不发事件：下一个事件看到的是另一个文件（每次提交都换成新文件）或内容不同，开启就算数；这期间别人提交过（例如面板的开关，它不发事件）也一样，不当作回滚。确认之后，只有同一个 inode 上的文件又和 rpcd 的副本一字不差（就地编辑回去，或者后来的文件恰好拿到同一个 inode 号）才会被当成回滚 | `test_wifi_client_openwrt.py` 的回滚、确认（之后 LuCI 禁用、提交成一字不差的新文件、就地改成别的内容）、离开后回滚、别人提交后回滚、带回滚的其他修改、读不到副本各例；镜像测试用真实的 rpcd 走“没确认被回滚，再结束扫描模式”“回滚之前已结束扫描模式”“确认后 LuCI 禁用”“确认后手动关成和原来一字不差的文件”，第七轮修复（b884c490d）的代码在“被回滚”这一步失败 |

第九轮复核找到三处小毛病和一个待证实的推测，都已处理（推测经复现不成立）；修的时候另外发现两处测试问题（最后两行），也已修掉：

| 问题 | 改法 | 依据 |
|---|---|---|
| 回滚后立即还回热点时的 `on_network` 条件没有测试：去掉它所有测试照样通过。无线还连着网络时（离开时 supplicant 没退出：没有 ACTIVE，也不在扫描模式），回滚会在还是客户端的无线上开热点 | 回滚的单元测试加上这一例：`iw link` 答 `Connected to`，没有 ACTIVE，也不在扫描模式；记录放回，不改配置，也不跑 `wifi`。代码本身不用改 | `test_a_switch_on_that_rpcd_rolls_back_after_leaving_is_given_back`：去掉 `on_network ||` 的变异现在失败，改之前通过 |
| FINDINGS 和上面第八轮那一行说 LuCI 的编辑对话框里没有热点开关，其实有（`_toggle`） | 改成：列表里和编辑对话框里的启用/禁用都经过 `network_updown`，都不带回滚。结论不变 | 镜像里的 `wireless.js` |
| `tests/hotspot.uc` 从加进来起就没有测试运行它；手动运行时，开热点那一步会删掉本机真实的 `/etc/mu300/wifi-client-had-ap`，测试用的 uci 文件也留在 `/tmp` | 改由 `tests/test_hotspot.py` 运行：模块复制到临时目录，记录路径换成那里的，uci 文件也放那里，并检查开热点删的是那里的记录；没有 `TEST_ROOT` 时第一项检查就停下，什么也不写不删；设了 `TEST_ROOT`、导入的却不是那里的副本（或副本的记录不在那里）时，第二项检查停下（第十轮补上：原来设了 `TEST_ROOT`、用真实模块，照样会删） | `HotspotModule.test_selection_and_switch`：用旧的 `hotspot.uc` 失败；在镜像里手动运行旧文件会删掉真实记录，新文件不设、设了 `TEST_ROOT` 都不会（第十轮更正） |
| 推测：procd 触发器的 1 秒延迟里来了别的包的 `config.change`，会替换掉 wireless 那次的数据，settle 就不跑了（LuCI 一次保存并应用常提交几个包） | 不成立，代码不用改。镜像里的 procd（2026.03.13~58eb263d）的 `service/trigger.c` 在事件到来时就按规则匹配，只延迟命令，并按命令本身合并。用镜像里的 ubusd、procd、rpcd 实测：wireless 后紧跟 dhcp、反过来、连发四个包、rpcd 一次应用三个包、手动提交两个包后 `reload_config`，`wifi-client settle` 和 `mu300-nfc sync` 都各跑一次。netifd 自己的重载触发器走同一段代码。镜像测试加上“开热点后紧跟别的包的事件”这一步，procd 以后改回旧做法会被发现 | `ScanModeInTheImage.test_luci_switches_the_hotspot_during_scan_mode` |
| `test_hotspot_names` 的首次开机热点测试用真实的 uci，只带 `-c`：配置改动暂存在测试机真实的 `/tmp/.uci/wireless`，直到提交（还留下一个空文件）。同时运行、用 libuci 读无线配置的测试（`test_hotspot_key_toggle`，以及上面新接上的 `hotspot.uc`）就看到“有未应用更改”，开关被拒绝：并行跑全套时 `test_hotspot_key_toggle` 偶尔出现的 `KeyError: 'op'` 就是它 | 替身和测试自己的读取都加 `-t`，暂存目录放在测试目录里，并检查改动确实在那里暂存、提交 | 在独立的挂载命名空间里（有自己的 `/tmp/.uci`，不碰测试机的）让它和那两个测试同时跑 10 轮：改之前 `test_hotspot_key_toggle` 10 轮都失败、`HotspotModule` 失败 1 轮，改之后都通过 |
| 镜像测试里工具箱的“关掉热点重启”先跑 `sync` 再 `reboot`，测试只替换了 `reboot`：容器里真实的 `sync` 刷的是整台测试机的文件系统，其中哪一个不应答它就一直等。本轮验证时测试机上一个 FUSE 连接不再应答，`sync` 停在 `fuse_sync_fs` 等它，`test_the_toolkits_reboot_with_the_hotspot_off` 超过 900 秒超时失败（容器停在 `sync`；这里原来写的是测试机负载高时卡住，和负载无关，第十轮更正） | `sync` 和 `reboot` 一样换成替身：测试不在容器里刷测试机的文件系统 | 同名测试 |

第十轮复核找到两处小毛病，都已修掉（上面第九轮的两行已就地更正）：

| 问题 | 改法 | 依据 |
|---|---|---|
| `tests/hotspot.uc` 的检查只看 `TEST_ROOT` 是不是目录，不看导入的模块是不是那里的副本：手动运行时照第一项检查的提示设上 `TEST_ROOT`，模块仍用真实的，开热点那一步照样删掉本机真实的 `/etc/mu300/wifi-client-had-ap`。第九轮那一行说手动运行新文件不会删，说得过头了 | 紧接着再查一项，在写、删任何东西之前：导入的 `hotspot` 必须是 `TEST_ROOT/hotspot.uc`，而且它用双引号记着 `TEST_ROOT` 里的记录路径（`tests/test_hotspot.py` 写的副本是双引号，真实模块是单引号）。用真实模块、另一份副本排在前面、把真实模块原样复制到 `TEST_ROOT`，都停在这一项；`TEST_ROOT` 是 `/etc/mu300`、`/mu300` 这种记录路径和真实的相同或是它后半段的目录，也一样。ucode 导入时取 `REQUIRE_SEARCH_PATH` 里第一个找得到文件的条目，只把第一个 `*` 换成模块名；相对路径的条目从命令行给的脚本路径所在的目录找，不从当前目录找，脚本经符号链接运行时也不从 `sourcepath()` 给的目录找。检查不重做这一步，排在前面的相对条目一律停下（第十一轮更正：这里原来写“按 ucode 的解析顺序”，其实检查把每个 `*` 都换掉、相对条目从当前目录找，特意摆出来的目录下会放过真实模块。第十二轮更正：原来按子串找记录路径，`TEST_ROOT` 是 `/mu300` 或 `/etc/mu300`、那里放原样复制的模块时会放过，删掉真实记录；这里原来还写“脚本里拿不到这个路径”，其实 ucode 的 `SCRIPT_NAME` 就是它） | `HotspotModule.test_selection_and_switch` 用放在别处的一份记录代替真实记录，三种都要停在这一项、那份记录留着：第九轮的 `hotspot.uc` 三种都失败，记录被删；去掉新检查、只留它的模块路径那半、去掉第一项检查的变异也都失败。在镜像里照复核的办法手动运行（不设 `TEST_ROOT`、设了用真实模块、设了用原样复制的模块）：第九轮的文件后两种删掉真实记录，新文件三种都留着。第十一轮补上五种：`-L` 用目录形式、前面还有一个空目录的条目（要通过）；`TEST_ROOT` 设成那份记录所在的目录、导入的副本记的正是它；当前目录和脚本旁边各有一份副本的相对条目；经符号链接运行脚本的相对条目，后面跟着 `TEST_ROOT` 的条目；带两个 `*` 的条目（都要停下）。只取第一个条目、只留记录那半的两个变异在第十轮的测试下通过，现在失败；第十轮的检查在后三种删掉那份记录；相对条目从当前目录或 `sourcepath()` 找、换掉每个 `*` 的变异也都失败。在镜像里手动摆出后三种：第十轮的检查都删掉真实记录，复核建议的从 `sourcepath(0,true)` 找在符号链接那种也删，新检查都留着；正常运行照样 33 项通过。第十二轮补上四种（都要停下）：`TEST_ROOT` 设成那份记录所在的目录，那里放一份原样复制的副本（单引号）；`TEST_ROOT` 设成路径是那个目录后半段的目录，也放这份副本；两个条目各指到一个就叫 `*.uc` 的文件。第十一轮的检查在前两种删掉那份记录，也认单引号的变异在第一种删掉；只在找文件时、只在取路径时换掉每个 `*` 的两个变异在第十一轮的测试下通过，现在失败。副本改成单引号后，只留记录那半的变异由相对条目那两种拦下。在镜像里手动运行：`TEST_ROOT` 设成 `/mu300` 或 `/etc/mu300`、那里放原样复制的模块，第十一轮的检查都删掉真实记录，新检查都留着；双引号的副本照样 33 项通过，用 sed 换了路径、仍是单引号的副本现在停下。第十三轮补上两种（都要停下）：一份用双引号记着那份记录的副本，从 `TEST_ROOT` 之外的条目导入、`TEST_ROOT` 是那份记录所在的目录；同样的副本放在路径是那个目录后半段的 `TEST_ROOT` 里。不比模块路径、只认结尾引号的两个变异在第十二轮的测试下通过，现在失败；失败提示也写上双引号这一条。第十四轮：停下时的断言原来只比对提示开头的 `FAIL TEST_ROOT/hotspot.uc`，提示改回第十二轮的写法（不提双引号）照样通过；现在两项检查的提示都整句比对。提示改回旧写法、换回第十二轮的 `hotspot.uc`、提示里删掉 `in double quotes` 或 `absolute`、改短第一项检查的提示，这五个变异在第十三轮的测试下通过，现在失败；不比模块路径、只认结尾引号的两个变异仍然失败 |
| 第九轮最后一行把容器里 `sync` 卡住归到测试机负载高。卡住的 `sync`（包括容器里经 qemu 跑的 `/bin/sync`）内核栈都是 `ksys_sync → iterate_supers → fuse_sync_fs → fuse_simple_request → request_wait_answer`：`sync()` 要刷内核里的每个文件系统，其中一个 FUSE 连接不再应答，和负载无关 | 那一行改成这个原因；要点不变：测试不在容器里刷测试机的文件系统，哪一个都可能让它卡住 | 测试机上卡住的 `sync` 的 `/proc/<pid>/stack` |

下一轮实机要看的 Wi-Fi 上行部分（离线做不到）：

- U30 Air（SC2355）：真实断开和漫游时的事件、租约续期、真实路由器在 wlan0 上的 RA，以及 procd 下常驻的 `uplink-share`。
- U30 Pro：LuCI 建的 STA 的真实设备名、net 热插拔是否在关联之前、真实路由器下 odhcp6c 的跃点，以及从 1.3.3 真实升级后的迁移。
- 两种机型：开了 MLD 监听的接入点后面的 IPv6，以及运营商 DNS 是否拒绝网外查询。
- MU300 重编内核后：wlan0 是否接受 RIO（/16 及更长）和路由器优先级；真实重拨能否在 10 秒宽限内拿回同一个前缀。
- 局域网是 server/NAT6 模式时，经 Wi-Fi 走 NAT66 的真实 IPv6 流量；暂停和恢复后 odhcpd 实际发出的 RA。
- U30 Pro：真实 AIC8800 的 STA、procd 重启中继进程、LuCI 切换协议后 `mu300_companion` 是否保留。
- U30 Air 扫描模式：重启后 `radio0` 没有启用的接口（和面板关掉热点后开机一样），`wlan0` 能不能照常扫描和加入；mu300-hw 开机时的 `wifi down`、`wifi up` 会不会影响它。
- U30 Air 从 1.3.3 实机升级：试过“关掉热点重启”的机器升级后热点照常开着；扫描模式期间在面板上开、关热点之后，结束扫描模式不再把它打开。
- U30 Air 扫描模式期间在 LuCI 无线页面开、关热点（列表里的和编辑对话框里的启用/禁用各试一次）：procd 跑了 mu300-post 的触发器（`logread` 里 wifi-client 那一行），结束扫描模式后热点仍关着；开机时 mu300-post（S99）注册触发器之前的那几秒里 LuCI 的开关不会被看到。LuCI 的禁用同时把 `radio0` 设成禁用：之后 wifi-client 加入网络时 `wlan0` 还能不能作为客户端用。

## fusion-1.3.4（2026-12-19）

| 项 | 结果 |
|---|---|
| 内容 | 上面“1.3.3 之后”各节的改动；发布前审查查出的 ndp-learn 默认路由（dcb1348a）、移动数据刚连上时读指示灯状态失败不再断开（019a6210）、`fusion-update` 的索引和扩展目录下载（eaae7b9d、3df6efbf）、打包时按片段核对内核配置（e5f64e2f、eb143793、095039a9）、在没有 `/proc` 的系统上跳过依赖它的测试（4faf2017）；短信“本地 + SIM”删除（293a97fb、3ec889b6、75480836，测试 SIM 卡没有短信服务，只做离线测试）；控制台等工作线程结束（94897db6）；软件源审核（26465963）；上机查出的扫描模式（13423367）；GitHub 测试查出的 AT 客户端信号窗口和 macOS 解析（1e64eddb） |
| 构建 | 第一次打包（e612107f）停在软件包审核：源里有 6 个没审阅的升级。审阅后收 procd r2（热插拔两项安全修正）和 uclient r2（读缓冲 16 KiB）；odhcpd 2026.12.14 暂缓，因为 MU300 构建在容器里带包脚本升级，`15_odhcpd` 找不到 `/etc/board.json`，把 LAN 的 DHCPv4、DHCPv6 和 RA 都关掉（26465963；构建的修正在 `fix/uci-defaults-first-boot`，留到下一版）。两个 Pro 预备根按依赖记录 `rebuild-root` 后，第一次构建在 26465963 完成，保留为 `fusion-1.3.4-build1`。上机修正后在 1e64eddb 上第二次构建（编译 12 分钟，打包 4 分钟），发布的是这一次 |
| 镜像对比 | 第一次构建与 1.3.3：只有 libexpat 2.8.4 → 2.11.0（随 `apk add` 取源里的版本）、libuclient 和 uclient-fetch r1 → r2、procd 和 procd-seccomp r1 → r2（Pro 另有 procd-ujail）换版本，MU300 新增 wpa-cli；增加的文件都是新功能的；`/sbin/ip`、`/usr/bin/flock`、`/usr/bin/wget` 指向正确。第二次与第一次：软件包和文件列表相同，MU300 只有 `mu300-hw`、`wifi-client`、`mu300-at`、`mu300-sms` 和版本记录不同，Pro 只有 `mu300-at`、`mu300-sms` 和版本记录；MU300 内核按原配置重新编译（#18） |
| 镜像上的检查 | 在第一次构建的镜像上做；第二次构建只多改了四个脚本，见上一行。三个镜像：odhcpd 仍是 5d7be43f-r1，`15_odhcpd`（74127917…）和 `dhcp`（a3ab720d…）不变；procd r2；ucode-mod-uclient r1 能加载；5 KiB 的响应头行能读，17 KiB 的 5 秒后超时（预期）。MU300 镜像的签名、合集、服务和更新用例 26 个通过；四个扩展包在三个镜像上用真实 apk 安装和重装，全部通过 |
| 离线总回归 | 第一次（94897db6）：主树 2048 个只有对照基线失败（`fusion-update` 的哈希和大小变了），e612107f 按 README 改写第一层、重录第二层，`golden_diff` 没有不允许的差异，四个场景一致；Pro 286 个通过，Pro 发布检查 36/36。第二次（1e64eddb）：主树 2050 个只有 `test_alarm_siren` 失败，它和编译同时运行，按时间采样指示灯颜色时采到了切换的中间（指示灯脚本没改，单独重跑 5 次都通过）；Pro 286 个通过（跳过 9），Pro 发布检查 36/36 |
| GitHub 测试 | 94897db6 的 Tests：Windows 通过。ubuntu-latest 的 `test_at_client_boundary` 碰上 `mu300-at` 写下 pid 到设好信号处理之间的窗口，TERM 让客户端带着锁退出；macos-latest 的 bash 3.2 在 `$( )` 里遇到不带左括号的 case 模式就提前结束替换，`mu300-sms` 整个解析失败。1e64eddb 两处都改了：终止用例连跑 40 次通过，设备的 BusyBox sh 能解析两个脚本。在 c4c404a2 上重跑（运行 50355705072），Windows、Ubuntu、macOS 全部通过 |
| 签名（上机用） | 维护者同意后两次构建各签四个系统包（内存中签名），`ssh-keygen -Y verify` 都正确；扩展包没有新版本，不重签。发布的升级包 `c444d832…`（79916980 字节） |
| U30 Air 上机：升级 | 12-15 起测试的那台，数据卡 SIM2，经热点和 USB。第一次构建：1.3.3 → 1.3.4 `apply --reboot`，约 50 秒写完，41 秒后 SSH 恢复；`/etc/config` 只多了 wan 跃点 100，校时服务器从 OpenWrt 默认列表换成四个新的，`/etc/shadow`、cron 不变，证书按发布说明重新生成。第二次构建：先 `rollback` 回 1.3.3（50 秒，换下的系统留作 `openwrt.broken`），再 `apply --reboot`，29 秒后 SSH 恢复，设置变化同上；内核日志没有 Oops/BUG/WARNING |
| U30 Air 上机：基本功能 | 两次构建共启动十多次，查过的每次基带都在约 40 秒内起来，IPv4、IPv6、DNS 正常。内核电源事件送到处理脚本（3 个 `unisoc.battery`）；经 ubus 触发热插拔只放行 ACTION 和 DNSMASQ_*，自定的变量丢弃、PATH 不变；USB 主机拿到 LAN 地址。`wget` 经 github.com 跳转下载扩展目录（5090 字节）和扩展包的一段，与 GitHub 上的内容一致；`wget -c` 不是续传而是从头重写（uclient-fetch 本身如此，r2 没改，系统和扩展的下载用 curl）；`apk update` 正常；信号页在 5G 下显示 RSRP 和 RSRQ |
| U30 Air 上机：加入 Wi-Fi | 网络是 5 GHz 40 信道、160 MHz、Wi-Fi 7、PSK 和 SAE 混合、管理帧保护可选。开机加入 6 次 5 次成功：失败的那次设备上开着诊断，诊断用的 `wpa_supplicant -f` 没有写出日志，原因没查到；在 1.3.3 上保存的网络，第二次构建升级后的第一次开机就加入。加入后 Wi-Fi 跃点 50、wan 100；电脑经 USB 连发 300 个 IPv4、300 个 IPv6 包期间，wlan0 多发 18813、14555 个包，移动数据只多 96、105 个；到那个网络路由器的包被拒绝，从那个网络 ping 设备被拒绝，22、80 端口连不上；电脑的 IPv6 经 NAT66 出去。`wpa_cli disconnect` 后改走移动数据、热点保持关闭，`reconnect` 后重新取得地址；`disconnect`、`forget` 后热点马上回来。保存不存在的网络时，约 30 秒后放弃，热点照常打开 |
| U30 Air 上机：查出的问题 | 扫描模式重启后，`mu300-hw` 看到 radio0 失败（netifd 在驱动建好 phy0 之前就试过），执行 `wifi down`，把驱动建的客户端 wlan0 删掉，WCN 随之断电；热点关着，之后没人再建，扫描只报 wlan0 不存在。13423367 让 `mu300-hw` 先问 `wifi-client owns-radio`。第一次构建上换上新脚本、第二次构建上复测：扫描列出 12、14 个网络，从扫描模式直接加入 7–8 秒，已加入时 `scan-mode off` 被拒绝，`disconnect` 后热点回来。开机加入不受这个问题影响：加入在 netifd 之前，netifd 之后的设置也没删已连上的网卡 |
| 上机看到的其他情况 | 1）中文网络名在中文 Windows 的终端（代码页 936）里经 ssh 输入时按 GBK 发出，设备找不到网络，只报“wrong password, out of range, or WPA3/SAE”；发布说明提示先运行 `chcp 65001`，或在扫描模式里从列表选。2）wifi-client 的配置不设 `scan_ssid`，隐藏网络加不上，写进说明。3）电脑的 known_hosts 里有这台设备以前的主机密钥，ssh 直接拒绝；这次用临时文件存设备现在的密钥，没改 known_hosts。4）测完忘记了网络，删除了测试文件和复制进 `openwrt.old`、`openwrt.broken` 的网络配置 |
| 没有上机 | 见发布说明；另外，加入网络期间开关热点、加入的网络没有 IPv6 时暂停局域网 IPv6，都没有在设备上试 |
| 发布说明的长度 | 索引里每种语言的说明最多 16384 个字符，已装设备的 `fusion_index.py` 超过就拒绝整个索引。英文稿原有 25499 个字符，生成索引时报错；压到 16105（中文 9184），两路检查对照中文稿和英文长稿，查出的遗漏都已补回（d5d4310d）。以后写说明先按这个上限 |
| 发布 | 维护者同意后签名发布索引（`9b976b93…`），发布日期 2026-12-19；附注标签 `fusion-1.3.4` 指向 1e64eddb；设为最新版，11 个文件的 SHA-256 都与本地一致，从 latest 地址下载的索引和签名与本地相同；扩展合集是 `extensions` 发布里现有的那份（`b77163a7…`）。`main` 快进到本记录所在提交 |
| 发布后核对 | 发布前用 1.3.3 的 MU300、U30 Pro、F50 Pro 镜像里的更新程序离线验证索引，都认出 1.3.4。发布后在这三个镜像的容器里用各自的 `fusion-update` 对真实 GitHub：`check` 都查到 1.3.4，下载目录是 `releases/download/fusion-1.3.4`，扩展目录能取到；MU300 上 `download` 的文件与签名包相同（`c444d832…`）。到 GitHub 的连接有几次超时，重试后成功 |

## fusion-1.3.5 上机和发布（2026-12-22 至 23）

测试机是 12-15 起用的那台 U30 Air（eMMC，数据卡 SIM2），电脑只经热点连接，设备插着 PD 充电器。清单见 [HARDWARE-ROUND-1.3.5.zh-CN.md](HARDWARE-ROUND-1.3.5.zh-CN.md)。

| 项 | 结果 |
|---|---|
| 升级 | 1.3.4 → batch1 `apply --reboot`：53 秒写完，断开 41 秒后恢复。`/etc/config`（除测试时装的 vnstat）、`/etc/passwd`、`shadow`、`group`、`hotspot.conf` 逐字节不变；`/etc/uci-defaults` 已清空；温度传感器校准值相同。回退到 1.3.4（49 秒）再升级一次，同样正常 |
| 用户软件包 | 升级前装的 iperf3、vnstat2 在首次开机约 100 秒后装回，vnstat 的设置恢复、服务已启动 |
| 内核 6.18.70 | 41 个模块都加载；没有 WARNING、Oops；与 1.3.4 相同的几条驱动提示（sipa_dele、unused-pd）仍在 |
| 重启 5 次 | 每次发出命令后约 55 秒 SSH 恢复；移动数据、IPv4、IPv6、DNS、热点正常，根文件系统可写 |
| 热点大流量 | 四路 TCP 下行 45 秒平均 553 Mbps，上行 317 Mbps；期间 `push_failures` 到 2469，流量没有停过（e8a7068d4 的真机证据）；双向同时 558/38 Mbps |
| 经设备上网 | 电脑绑定热点地址：IPv4 下载 30 MB 3.7 秒、上传 8 MB 5.4 秒；国内镜像站 IPv6 与 IPv4 相当；`ping -6` 3000 字节 3/3；`ifdown wan`、`ifup wan` 后 2 秒 IPv6 恢复 |
| WPA3 | 临时改成 `sae`：电脑用 SAE 连上，断开重连 3 次都在 1 秒内；每 20 秒更新一次组密钥，3 次更新前后都能收到组播。之后恢复原配置 |
| wifi-client | 过短、过长、非十六进制的 64 位密码，空的、33 字节的、含换行的名称都拒绝；热点、`/etc/config/wireless` 不变 |
| 蓝牙 | 打开、扫描 10 秒找到 7 个设备、关闭；热点不断 |
| 充电 | 插着 PD：开机 0.35 秒时 `battery at … up to 3000 mA`；7% → 66%，约 1.6–1.7 A（与 1.3.4 相同），4.304 V；电池从 21.7 °C 升到最高 39.7 °C，没有到 41 °C 的降流点；REG08 0x34、REG09 0 |
| 降流点 | 从 PD 换到电脑 USB 口时读数短暂到 41.1 °C：日志 `up to 2000 mA`，0.3 秒后 39.0 °C，`up to 3000 mA`。同一块电池，充电时 39.3 °C、放电 0.4 A 时 41.2 °C，差约 2 °C，来自按电流的补偿 |
| USB | NCM 上下行约 1.09、0.99 Gbps；RNDIS（只用一次的设置，开机后自动用掉）472、293 Mbps；插着电脑重启，发出命令后约 25 秒拿到地址；`ip link set usb0 down`、`up`，电脑断开并恢复；主机模式来回 5 次，每次都恢复；RNDIS 的 MAC 与 NCM 不同，所以是动态地址（.212），不是保留的 .200 |
| 自动休眠 | 拔线、没有客户端，等待时间临时缩到 30 秒：三轮都按时关闭，内核日志里 WCN 真的断电（35、8、8 秒），`wake` 后 2 秒热点恢复。按键唤醒：休眠时向 `/dev/input/event0` 写入一次电源键短按，热点 2 秒后恢复、指示灯计时更新；真实按键的中断和指示灯响应也有记录，但那次按下时热点已经醒着 |
| batch2（deff0ab4） | 四个包签名并验证；从 batch1 升级，断开 16 秒后恢复，`/etc/config` 不变；包里的扫描库、脚本与单独验证过的逐字节相同，网页和命令行扫描都有结果，电脑不断网 |
| 首次开机 | 没有走安装器：把 batch2 包里的系统解到分区上的另一个目录，照 `android-install.sh` 补上本机的 vendor 文件、热点名称和密码、root 密码哈希，换名后启动，原系统留在旁边。首次开机 14 秒内可连；`/etc/uci-defaults` 清空，`dhcp.lan.dhcpv4=server`，主题 Aurora（列表有 Bootstrap），`ubus_prefix=/ubus`，HTTPS 为设备自己的 P-384 证书，主机名 U30Air，时区 Asia/Singapore；USB 和热点的电脑都分到地址；数据卡从 SIM1 切到 SIM2 后 8 秒联网 |
| 首次开机断电 | 每次用一份新的系统，首次开机到 2.6、3.0、3.6、4.0、5.0、10.0 秒时用 `sysrq b` 立即重启（不同步、不卸载，替代长按电源键；eMMC 本身没有断电）。下一次开机 ext4 都做了日志恢复，上一行的各项设置都正确。`procd: - init -` 在 2.5 秒；3.6 秒时 uci-defaults 已经全部执行完。第一次开机早于 3.6 秒的那几次，没有记录到断开时还剩几个 |
| 回退到 Android | 连着断电和重启、没有等到 `--rearm`，第 6 次启动后 LK 按设计进了 Android（slot b tries 0）。经 USB ADB 执行 `su -c /data/adb/mu300/mu300-linux`，23 秒后回到 OpenWrt。之后换回原系统，`/etc/config` 逐字节相同 |
| 加入 Wi-Fi | batch2，维护者自己输入密码（5 GHz 44 信道，WPA2/WPA3 混合）：重启一次就自动加入，约 40 秒；IPv4、IPv6 都从 wlan0（跃点 50）出去；USB 上的电脑能经它上网，访问不到那个网络的路由器；`wpa_cli disconnect` 后默认路由立即回到移动数据，`reconnect` 后 5 秒拿回地址并切回。`forget` 后 2 秒热点恢复，`/etc/config` 与加入前逐字节相同 |
| 改热点密码 | 换成随机密码再 `wifi reload`：电脑用旧密码报 `POSSIBLE-PSK-MISMATCH`，连不上；改回后 14 秒内连上 |
| 充满 | 接在电脑 USB 口上收尾：4.28 V、0.31 A 之后 5 分钟内转为 `Full`，电流 0，电压 4.225 V，REG08 0x3c；之后在同一个 USB 口上又插了 12 个多小时，每分钟的 756 条记录都是 `Full`，REG08 不变，电源没有掉过，内核日志没有异常 |
| 功能拓展包 | 用发布里现有的合集（`b77163a7…`）在 6.18.70 上逐个安装：HomeProxy、Nikki、OpenClash、PassWall2。各自的内核用只含 TUN 和本地代理的最小配置启动、关闭 4 次，每次 TUN 都建起来，经代理能访问外网；卸载后联网正常，内核没有报错。卸载会留下被改过的配置（`/etc/config/nikki`、`passwall2`，`dhcp` 的 `localuse`，LuCI 的几个语言选项），`mu300-ext` 从 1.3.4 起没有改过；测试后已手动恢复 |
| 查出的问题 | 热点上连着设备时扫描附近热点，这台设备断网，1.3.4 也有。改为从 P2P 设备扫描，见 [WIFI-AP-SCAN-20261111.zh-CN.md](WIFI-AP-SCAN-20261111.zh-CN.md) 末节；换上新的库、脚本和驱动模块后在同一台上验证通过 |
| 正式包 | 457abf2d 构建。和 batch2 逐个文件比较：三个系统只差版本号、构建信息和一份 apk 日志；MU300 的 Image 重新链接过，启动组件 33 MB 里差 30 个字节（编译序号、时间、build ID）；电脑端的包只差固件清单 |
| 离线测试 | 686dc9e2：主测试 2125 项、Pro 287 项通过（跳过 53、10 项），Pro 发布检查 36/36；用正式包的 MU300 系统跑镜像测试 47 项通过（跳过 2 项）。前一次完整运行有 2 项失败，都是测试在机器繁忙时等得不够（`test_modemd` 在保存程序写完时就读日志、`test_atd_io` 要求半秒内重试两次），改成限时等待，满载下各重复 24 次通过 |
| GitHub | 构建提交 457abf2d 在 Windows、macOS、Ubuntu 上通过 |
| 发布说明 | 两轮独立复核共改 20 多处：哪个测试包测了什么、UFS 驱动没有在模拟器里跑过、从 1.3.3 及以前网页升级还会丢的内容、新系统启动不了时怎么办、M3 没有温度表时的表现等。中文 4851、英文 12845 个字符 |
| 发布 | 维护者同意后签名四个包和索引（`b7ac3d43…`），发布日期 2026-12-23；附注标签 `fusion-1.3.5` 指向 457abf2d；设为最新版，11 个文件的 SHA-256 都与本地一致；扩展合集仍是 `b77163a7…`。`main` 快进到本记录所在提交 |
| 发布后核对 | 发布前用 1.3.2、1.3.3、1.3.4 的 MU300、U30 Pro、F50 Pro 镜像里的更新程序离线验证索引，九个都认出 1.3.5。发布后在容器里对真实 GitHub：1.3.2、1.3.3、1.3.4 的 MU300 和 1.3.4 的两个 Pro 镜像 `check` 都查到 1.3.5；1.3.4 的 MU300 上 `download` 的文件与签名包相同（`04a0912b…`）。测试用的 U30 Air 从 batch2 也查到 1.3.5 |
| 正式版装到测试机 | 从 batch2 升级：49 秒写完，断开 23 秒后恢复；`/etc/config`、账户、热点和证书等 27 个文件逐字节不变，移动数据、IPv4、IPv6、DNS、热点和 USB 上的电脑正常，内核没有 WARNING、Oops。包是经 USB 传上去再用 `apply --bundle` 装的：设备当时的移动网络连不上 `github.com`（DNS 正常，`release-assets` 域名和其他网站都通），在线下载一直停在连接阶段，所以这一版的在线下载没有在真机上走完 |
| M3 | 维护者 2026-12-23 说明：M3 也已实机验收，README 已照此更新。这里没有当时的版本、项目和读数；本节的结果都来自 U30 Air |
| M3 上的 1.3.5 | 2026-12-23 维护者在网页上从 1.3.4 升级，之后只读查看：Nikki 1.27.0 开机后约半分钟自动装回（局域网先通，约 15 秒后 14 个软件包装完），`/etc/config/nikki` 与 1.3.4 逐字节相同，服务在运行。在那之前打开的网页看不到它的菜单，要刷新或重新登录。电池温度读数 27.2 °C，设备树有 `voltage-temp-table`，所以不会把毫伏数当成过热。当时用电池供电，充电没有看 |
| 留到以后 | MU300 内核的版本信息带着编译电脑的主机名，下个版本换成固定的通用名（Pro 已经是） |

## fusion-1.3.6 上机和发布（2026-12-25 至 26）

上机过程、待机电流和 USB 的测量见 [HARDWARE-ROUND-1.3.6.zh-CN.md](HARDWARE-ROUND-1.3.6.zh-CN.md)，待机清理规则和代理扩展的测试见 [WIFI-AUTO-SLEEP.zh-CN.md](WIFI-AUTO-SLEEP.zh-CN.md)。

| 项目 | 结果 |
| --- | --- |
| 测试包 | batch1（7ab137c8）、batch2（609b4134）在一台 M3 上测过；batch3（14078144）只做过离线检查，没有上机 |
| 正式包 | 0c81c6a1 构建。和 batch3 逐个文件比较：三个系统只差版本信息，Pro 少了构建检查留在根目录的 `uc.out`；Image 与模块配对正确（MU300 215 个，Pro 254 个） |
| 离线测试 | 0c81c6a1：主测试 2228 项、Pro 297 项通过（跳过 56、10 项），Pro 发布检查 36/36。主测试第一次有 1 项失败：同一批测试向 WSL 的 1 号进程发了 SIGTERM，systemd 重新加载时断开了一个容器，单独重跑通过。用正式包的 MU300 系统跑 42 项和 58 项，通过（跳过 1、2 项） |
| GitHub | cce88b07（代码与构建提交相同）在 Windows 和 Ubuntu 上通过。macOS 有 3 个测试失败：它们运行设备上的更新程序，用到只有 Linux 才有的 `posix_fadvise`（0472d152 引入），成品不受影响；已标明只在 Linux 上跑 |
| 正式版装到 M3 | 从 batch2 升级：约 51 秒写完，断开约 22 秒后恢复；除更新期间关掉的热点（已恢复）外设置不变，账户、会话、扩展都在，移动数据、热点正常，内核没有 WARNING、Oops；重启网络后 Windows 电脑 4 秒自己连回。待机没有再测 |
| 上网认证 1.0.0-6 | 从锁定的 3af8c9aa 构建，28 个文件与源码一致，与 1.0.0-5 只差 `fusion-portald` |
| 发布说明 | 两个独立复核改了 10 处，主要是：自动关机有两个开关；网页升级用的是旧版更新程序，Pro 要等开机 8 分钟；上网认证要手动更新；哪些没有上机。中文 3442、英文 9573 个字符 |
| 发布前核对 | 1.3.2 到 1.3.5 的 MU300、U30 Pro、F50 Pro 镜像里的更新程序离线验证索引，十二个都认出 1.3.6 |
| 发布 | 维护者说可以发版后签名四个包、两个索引和上网认证 1.0.0-6，发布日期 2026-12-26；附注标签 `fusion-1.3.6` 指向 0c81c6a1；设为最新版，11 个文件的 SHA-256 都与本地一致，正文与签名索引里的说明相同；扩展合集是 `d46960a8…`，`extensions` 的列表同时更新 |
| 发布后核对 | 对真实 GitHub：1.3.2、1.3.4、1.3.5 的 MU300 镜像都查到 1.3.6，1.3.5 下载 80044544 字节并通过校验；装着 1.3.6 的 M3 显示已是最新 |
| 留到以后 | MU300 内核的版本信息仍带着编译电脑的主机名；测试向 1 号进程发 SIGTERM 的来源要查 |

## fusion-1.3.7 上机和发布（2026-12-26 至 31）

上机过程和没有测的见 [HARDWARE-ROUND-1.3.7.zh-CN.md](HARDWARE-ROUND-1.3.7.zh-CN.md)，Pro 机型的休眠测试功能见 [TEST-U30PRO-STANDBY.zh-CN.md](TEST-U30PRO-STANDBY.zh-CN.md)。

| 项目 | 结果 |
| --- | --- |
| 测试包 | batch1（52b4008b）在一台 M3 上测过；batch2（df1bfe40）和 batch3（f99e433a）在一台 U30 Air 上测过 |
| 正式包 | 9f1264d2 构建。和 batch3 逐个文件比较：三个系统只差 `image-version`、`release.json`，MU300 另有构建时的 `apk.log`；没有模块变化，四个包里的安装器程序逐字节相同。Image 与模块配对正确（MU300 215 个，Pro 254 个）。**正式包本身没有装到真机** |
| 离线测试 | f99e433a（之后只有文档和版本号变化）：主测试 2347 项、Pro 306 项通过（跳过 53、8 项），Pro 发布检查 36/36 |
| GitHub | 1e00ac4c（与构建提交只差发布说明）在 Windows、Ubuntu、macOS 上都通过 |
| 模拟器 | 正式包的 MU300 系统按 U30 Air 启动：全新启动、带着 1.3.6 的设置启动，服务都在运行，没有 Oops，设置文件不变，电脑 6 秒和 8 秒拿到地址 |
| 发布说明 | 两轮独立复核改了二十多处，主要是：模块清理在网页升级时下一次才生效；F50 的 VoNR 参数是别人测的；Pro 用过蓝牙以后芯片不会断电（1.3.6 的说明写成关掉蓝牙就行，是错的）；从旧版本升级的备份、重试和会丢的设置；哪些测试是在哪个包上做的。中文 4361、英文 12536 个字符。最后的修改在构建提交之后，标签里的说明是前一稿，以 Release 正文和签名索引为准 |
| 发布前核对 | 1.3.2 到 1.3.6 的 MU300、U30 Pro、F50 Pro 镜像里的更新程序离线验证索引，十五个都认出 1.3.7 |
| 发布 | 维护者同意后签名四个包和索引，发布日期 2026-12-31；附注标签 `fusion-1.3.7` 指向 9f1264d2；设为最新版，11 个文件的 SHA-256 都与本地一致，正文与签名索引里的说明相同；扩展合集没有变，仍是 `d46960a8…` |
| 发布后核对 | 对真实 GitHub：1.3.2、1.3.5、1.3.6 的 MU300 镜像和 1.3.6 的 U30 Pro 镜像都查到 1.3.7，1.3.6 下载 80079654 字节并通过校验 |
| 留到以后 | 23A W26.25.1（M3）的 VoNR 参数；Pro 上关掉蓝牙后没有代码再关上板级 rfkill，芯片到重启前不断电；等 Pro 用户发回的休眠测试报告；原项目 #623 的发送停住还没有原因 |
