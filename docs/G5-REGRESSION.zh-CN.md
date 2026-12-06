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

Windows 部分：28 个引擎测试程序在 Windows 上全部通过；离屏画出 30 张界面截图；浏览器检查 25 个通过，
`browser_wifi_ciphers` 要用构建出的 `wireless.js`、`ui.js`，留到上机前的完整构建之后跑。`boot_settings_browser` 失败：
脚本读菜单 JSON 时没指定编码，Windows 按 GBK 解码 UTF-8 出错（菜单在 189eeb60 加进扩展页的多语言文字后才暴露）；
改为按 UTF-8 读取后通过。

第一轮结论：一处真问题（Pro 打包的发布一步）已修，三处测试问题已改，一处偶发的对照差异待观察；其余与基线相同。
