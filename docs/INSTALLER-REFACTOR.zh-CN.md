# 安装器重构设计（草案）

目标：结合 dikeckaan 原版安装器和 openwrt-tools 安装器各自的长处，做成一个归属本项目的引擎。用 Rust 实现，在各平台编译成原生可执行文件，命令行和图形界面共用这一个引擎。安装时按机型挑选组件来刷写、重装和 OTA。本文是重构路线图阶段 G 的设计依据，载荷格式和 OTA 部分等阶段 D、F 定下来后再补全。

## 现状：同一件事有五条路径

| 路径 | 实现 | 规模 | 主要能力 |
|---|---|---|---|
| `upstream/dikeckaan/install.sh`、`install.ps1`、`gui/` | POSIX sh 和 PowerShell 各写一套引擎，外加 Tk 界面 | 1374 + 2575 行脚本，界面约 4100 行 Python | Ubuntu 和 OpenWrt 双系统、答案文件与进度流、腾出空间（keep/reset）、续装事务、无线 ADB 脱机任务、从发布页下载 |
| 根目录 `install.sh`、`install.ps1`、`uninstall.sh` | 原版的精简分叉 | 626 / 793 / 206 行 | 安装到内置空闲区和卸载；没有续装、备份、TF、UFS 和在线缩容；仍带 Ubuntu；默认从 dikeckaan 的发布页下载；reset 腾空间时直接清零 userdata 开头 32 MiB，没有事务记录 |
| 根目录 `desktop/` | Python 桌面部署和设备端 `android-write-*.sh` | 约 1290 行 | 同一个 ZIP 的电脑端入口：TF、userdata 镜像、独立分区、SSH 更新 |
| `installer/`（openwrt-tools） | Python 后端，Tauri 界面（React + Rust 外壳），Android 端 | 后端 41 个模块、约 8300 行，141 个测试 | 协议 1、事务和锁、卸载、OTA 和 Diff Studio、release index |
| `android/magisk/`（已退役） | Magisk 模块 | | 原版的 TF 部署和常驻的“切到 Linux”模块，现已删除。TF 部署早已被 `customize.sh` 的中止提示取代，只能经桌面安装器完成；切换逻辑移到 `tools/android-linux-switch.sh`，安装后以 root 命令 `/data/adb/mu300/mu300-linux` 留在设备上，见 [`ANDROID-LINUX-SWITCH.zh-CN.md`](ANDROID-LINUX-SWITCH.zh-CN.md)。网页插件移到 `android/ufi-tools/` |

`platforms/ums9632/` 把第 2 到第 5 条又复制了一份。openwrt-tools 的 `backend/adapter.py` 在运行时加载打包后的 `desktop/installer.py`，再替换其中的 `GUI`、`confirm`、`android_profile` 和 `Android` 读写方法；锁、写入台账、确认词和脱敏都是叠在上面的一层。因此第 3、第 4 条实际上是同一套逻辑，并且并存三种事务格式：原版的 `resume.py`、桌面的 `transaction.json`、安装器的 `Store`（把桌面记录嵌套为 `legacy`）。逐项对照见 [INSTALLER-FEATURE-MAP.zh-CN.md](INSTALLER-FEATURE-MAP.zh-CN.md)。

## 保留哪些长处

**来自 dikeckaan 原版**（标签 `reference/dikeckaan-snapshot`中的 `upstream/dikeckaan/docs/INSTALLER-AUTOMATION.md`）：
- 每个问题对应一个具名变量。没给答案就停下并报出变量名，不悄悄套用默认值。
- 默认答案永远不是破坏性的，`INSTALL`、`ERASE`、`overwrite` 这类词必须明确写出。同一个问题重复出现即报错，防止答案死循环。
- `@stdin` 可以在运行中途交互作答。进度以一行一条 JSON 输出。图形界面只负责驱动引擎，不复制安装逻辑。
- 答案文件创建时权限就是 0600，放在用户自己的目录里，运行结束立即删除，密码不进日志。
- 无线 ADB 的脱机任务：写入由设备端独立完成，电脑断开也不会中断（`--adb-status`、`--adb-restart`）。
- 腾出空间有两种方式：keep 保留 Android 数据，在线收缩 F2FS；reset 交给原厂 recovery 清空。
- `--check`、`--backup` 两种只读模式。
- `tests/fakeadb.py` 这类假 ADB 测试夹具。

**来自 openwrt-tools**（[`PROTOCOL.md`](../installer/PROTOCOL.md)）：
- 协议 1：一行一条 JSON，命令有白名单，没有任何执行 shell 的命令。前端选的序列号必须对应真实存在的设备。
- 流程 plan → confirm → start → resume / retry / cancel。计划必须对已保存的事务 ID 明确 `confirmed:true` 才能执行。
- 事务记录内容：设备身份、CID、槽位和存储几何、原分区布局、按内容寻址的载荷身份、备份、已完成的写入台账，以及 `revision`。写入时先 fsync，再原子替换。
- 按 CID 和序列号加操作系统级锁，进程异常退出也能正确释放。
- 卸载时核对 GPT 的两份副本，原始安装记录优先，证据不足就停下。
- SSH 绑定主机密钥指纹，最终校验绑定硬件 CID。更新用启动 UUID 确认设备确实重启过。
- 已有的 OTA 引擎、Diff Studio、release index，以及多语言的 Tauri 界面。

## 要去掉的短板

- 原版把同一套逻辑在 sh 和 ps1 里各写一遍，Tk 界面也比较简陋。
- openwrt-tools 要随包分发 Python 运行时；为了和 E5 共用，在适配层里有 E5、MU300 两族的分支；还背着不少旧格式兼容代码（旧事务路径、版本 1 记录）。新项目从 R1 起步，这些都不需要继承。
- 本仓库里同一个功能有五条路径，再加上 Pro 的副本。

## 目标架构

```
installer/
  core/          Rust 库：唯一的引擎
    transport    ADB（USB、无线）、SSH
    device       识别 Android 型号、板型、SoC、存储（eMMC/UFS）、CID、槽位
    payload      格式 4 组件清单：签名、校验、按机型选组件
    planner      存储规划：GPT 空闲区、独立分区、TF、keep/reset 腾空间、重装、卸载
    txn          事务日志、revision、锁、写入台账、恢复
    exec         调用设备端工作脚本，回读校验
    questions    问题和答案模型：变量名、默认值、破坏性答案
    ota          组件级 OTA（阶段 F）
  cli/           单个可执行文件：交互、--answers FILE、--json 进度、--check、--backup、--resume
  gui/           Tauri 外壳加现有 React 界面，直接调用 core，不再起 Python 子进程
device/          设备端工作脚本（共享，按平台和机型配置），沿用 tools/android-install.sh、tf-install-worker.sh 等
```

- 前端都只是壳。外部程序和图形界面都通过协议 1 的命令集合访问引擎。
- 机型差异全部来自 `platforms/<soc>/` 的机型配置，引擎代码里不按机型名写分支。这和 AGENTS.md 一致：型号不符要用户明确输入 yes 才继续，不用写死的允许列表。
- 发布形态：Windows x64、Linux x86_64 的单文件可执行程序。core 本身可移植，以后需要时可以再加 macOS 或 Android。

## 迁移步骤

1. **G0 功能测绘**：把五条路径的功能逐项列成“功能 × 路径”对照表，作为对等清单。
2. **G1 写定契约**：把协议、事务格式 v2、问题清单和设备端工作脚本的接口写成规范，并配上一致性测试。测试复用两边已有的假 ADB 夹具，用普通文件模拟分区。
3. **G2 只读部分**：用 Rust 实现 devices、probe、check、backup，和 Python 后端跑同一批夹具，比对输出是否一致。
4. **G3 写入部分**：先做独立分区安装，再做 TF、重装、卸载、续装。
5. **G4 切换前端**：图形界面改为调用 core；命令行版取代 `install.sh`、`install.ps1` 和 `desktop/installer.py`。
6. **G5 退役旧路径**：按 AGENTS.md 完成至少 6 轮回归对照后，删除旧路径和 Pro 副本。
7. **G6 OTA**：和阶段 F 对接。

## 已定的范围（2026-11-29）

1. **只做 OpenWrt。** 新安装器和组件包都不再支持 Ubuntu，也不做双系统启动。Ubuntu 相关代码随重构退役，保留在 Git 历史和 `reference/dikeckaan-snapshot` 标签里。
2. **Magisk 的 TF 部署和系统切换模块都已退役（2026-11-29）。** 三个 Fusion 载荷本来就拒绝 Magisk 刷入，所以运行行为不变：Pro 树里没被调用的旧打包脚本随阶段 B 删除；ZIP 里的 Magisk 结构（`module.prop`、`customize.sh`、`desktop/package.py` 里的 Magisk 包装）随阶段 D 改格式，现在只保留格式（两个文件由打包脚本内联写出，`customize.sh` 只会中止）。项目自己的两个 Magisk 模块 `mu300-openwrt-tf`、`mu300-linux-switch` 以及 `android/magisk/build.sh`、`tools/install-magisk-module.sh` 已删除；Magisk 作为 root 提供者的用法（`magiskboot`、传输状态里的 `magisk`）不变。“在 Android 里切到 OpenWrt”的逻辑保留并去掉 Magisk：`tools/android-linux-switch.sh`（发布包里仍叫 `switch.sh`，`tf-install-worker.sh` 的 `arm-slot` 继续用它）。桌面安装器在每次成功安装后把它复制为 `/data/adb/mu300/mu300-linux`，Magisk、KernelSU、APatch 都能用 `su -c` 运行；旧的根目录 `install.sh`/`install.ps1` 通过 `tools/install-linux-switch.sh` 做同样的复制。UFI-TOOLS 网页插件保留，移到 `android/ufi-tools/`。四种切换方式的说明见 [`ANDROID-LINUX-SWITCH.zh-CN.md`](ANDROID-LINUX-SWITCH.zh-CN.md)。
3. **E5 的修复按需手动挑选。** 不再自动镜像，有价值的修复经人工审查后移植，保留原作者署名。

## 待定问题

1. 载荷签名：阶段 D 已定（2026-12-01），见 [FUSION-SIGNING.zh-CN.md](FUSION-SIGNING.zh-CN.md)。Ed25519 SSH 签名，私钥只在维护者的构建机上经 ssh-agent 使用，允许签名者列表在 `installer/backend/fusion-signers`。
2. 安装器目前把随机生成的 Wi‑Fi 密钥以明文写在事务记录里（`installer/backend/service.py`）。新事务格式要决定密钥是否单独加密保存。
