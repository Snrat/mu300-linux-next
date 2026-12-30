# 安装引擎契约（G1）：Go 命令行与 Python 参考实现之间的约定

状态：2026-12-02，阶段 G 的 G1。本文定下 Go 安装引擎（`installer/engine`，程序名 `fusion-install`）对外的全部接口：命令行、问题与答案变量、JSON 事件、退出码、协议 1 服务模式、事务记录、设备端脚本接口和机型配置数据。

- **参考实现**是现在随 R2 发布的 Python 代码，见第 0 节的表。凡本文没有列为“有意差异”（第 9 节，编号 D1…）的行为，Go 版都必须与参考实现一致，由对照工具（第 10 节，`installer/conformance/`）逐场景比对。
- **改动规则**：改动本文描述的任何接口，要在同一个提交里改本文、改对应测试，并在第 9 节登记差异和理由。对照基线只能随登记过的差异更新。
- 背景与功能测绘见 `docs/INSTALLER-FEATURE-MAP.zh-CN.md`（下文简称“测绘”），阶段计划见 `docs/FUSION-HANDOFF.zh-CN.md`。

## 0. 范围与参考实现

| 部分 | Go 版 | 参考实现（R2） |
|---|---|---|
| 入口、主菜单、包签名、选择机型产品 | `cmd/fusion-install` | `tools/fusion-install.py` |
| 安装（保留数据）、卸载、续装的控制台驱动 | 同上 | `tools/fusion_driver.py` 经协议 1 驱动 `installer/backend` |
| 经 SSH 升级、回退 | 同上 | `tools/fusion_remote.py` |
| “其他”菜单：TF、独立分区（可格式化）、重装、续装、临时启动 | 同上 | `desktop/installer.py`（便携包里的 `OpenWrt-Installer.py`） |
| 引擎：探测、规划、执行、事务、锁、台账 | `internal/...` | `installer/backend/*.py`（`service.py`、`state.py`、`adapter.py` 等，`adapter.py` 运行时加载 `desktop/installer.py`） |
| 协议 1 服务模式 | `fusion-install --protocol` | `installer/backend_entry.py` → `service.main` |
| 启动编解码器、签名、组包、机型识别 | `internal/boot`、`sig`、`bundle`、`profile`（已完成，逐字节对照） | `runtime/boot-codec/boot.py`、`fusion_signature.py`、`fusion_components.py`、`model_compat.py` |

- 只移植 MU300 的两个平台族：ums9620（F50、U30 Air、V50，产品 `mu300`）和 ums9632（U30 Pro、F50 Pro，原生产品）。E5 分支、OTA、Android 端安装器不在范围内。
- 图形界面在 R3 仍使用 Python 后端；下一个发行版把它的后端换成 `fusion-install --protocol`，第 5 节就是那时的接口。

## 1. 命令行

### 1.1 程序与包

- **文件名**：Windows `Fusion-Install.exe`；Linux `fusion-install-linux-x86_64`；macOS `fusion-install-macos-amd64`、`fusion-install-macos-arm64`。都是单个可执行文件，不需要 Python。
- **包目录**：默认是可执行文件所在的目录，也就是解压后的 Fusion ZIP。`--bundle DIR` 可另指（D11）。引擎只从验过签名的包里读取设备端脚本和载荷，自己不内嵌任何设备端脚本。唯一的例外是在线缩容的 `f2fs-online`：它属于安装器而不在包里，Python 后端也是自带它。引擎内嵌一份提交到仓库的副本（`internal/online/helper`）：
  - 运行时按它的 `build.json` 核对协议 1、静态 aarch64 ELF 和 SHA-256；
  - 测试保证它与 `installer/device` 的程序和构建记录相同，且构建记录里的源码哈希与 `f2fs-online.c` 一致。
- **签名**：包的 `fusion-bundle.json` 必须有有效的 SSH 签名（命名空间 `mu300-fusion-bundle`）。签名者名单编进程序（`internal/sig/fusion-signers`，测试保证它与 `installer/backend/fusion-signers` 相同），包不能自带名单（D19）。没有签名时只在给了 `--allow-unsigned` 时接受，并输出“未签名”警告；签名无效一律拒绝。规则与 `fusion_signature.py` 相同（`internal/sig` 已对照）。

### 1.2 模式（互斥，最多一个）

| 参数 | 作用 | 参考 |
|---|---|---|
| （无） | 交互菜单，见 1.4；标准输入不是终端时报用法错误 | `fusion-install.py: chosen_mode` |
| `--install` | 新建独立分区安装 OpenWrt，保留 Android 数据（方法 `part`；GPT 空闲区优先，否则在线 F2FS 缩容）；计划要格式化 Android 数据时拒绝，什么都不写 | `driver.operate(..., 'part')`、`driver.refusal` |
| `--uninstall` | 删除 OpenWrt 分区，空间还给 Android，保留 Android 数据；计划要求格式化时拒绝 | `driver.operate(..., 'uninstall')` |
| `--resume [ID]` | 继续未完成的操作。省略 ID 时：只有一条未完成记录就用它，多条则提问 `FUSION_ANS_RESUME` | `driver.resume`、`desktop --resume` |
| `--update` | 经 SSH 把已安装的 Fusion OpenWrt 升级到本包版本，保留设置。只接受有效签名的包；上传的设备端更新程序要与签名目录的 `updater` 表相符（D25） | `fusion_remote.update` |
| `--rollback` | 经 SSH 回退到设备保留的上一版本。上传的更新程序同样按签名目录核对，所以包要有有效签名，或给 `--allow-unsigned`（D25） | `fusion_remote.rollback` |
| `--tf` | 安装到 TF 卡（会格式化所选 TF 分区） | `desktop --tf` |
| `--part` | 独立内置分区，可选格式化 Android 数据（“其他”菜单的格式化安装） | `desktop --part`（含 `--format-userdata`） |
| `--reinstall-part` | 重装已有的 OpenWrt 分区（清空该分区及其设置） | `desktop --reinstall-part` |
| `--boot-openwrt` | 临时启动一次已安装的 OpenWrt（启动异常可修复，不重装） | `desktop --boot-openwrt` |
| `--check` | 只读检查。有已授权设备（或给了 `--serial`）时：验签、为该设备组出产品并逐个核对校验和，再做设备只读探测（GPT 两份、空闲区、存储清单）；没有设备时只检查包：签名、目录和三个产品的组合 | `desktop --check`、`--check-boot`、`--probe`（D10、D15） |
| `--backup` | 只做安装前的那份备份：GPT 两份、misc、boot/uboot/sml/teecfg/trustos/vbmeta 的两个槽，逐个在设备上暂存、拉回、核对，存进 `--state` 下一条方法为 `backup` 的记录。不写设备，也不做 USB 功能准备 | 后端 `Adapter.backup`（D10；对照场景 `backup-u30air`） |
| `--devices` | 列出 ADB 设备，显示完整序列号（给 `--serial` 用；其他输出里序列号只显示后四位） | 后端 `devices`（D10） |
| `--protocol` | 协议 1 服务模式，见第 5 节 | `backend_entry.py` |

### 1.3 其他选项

| 选项 | 默认 | 说明 | 参考 |
|---|---|---|---|
| `--serial S` | — | ADB 序列号；多台设备时必需（交互模式可改为提问，D2） | 两处都有 |
| `--address HOST[:PORT]` | — | 无线 ADB 地址，端口默认 5555；只用于 ADB 类模式 | `fusion-install.py --address` |
| `--adb PATH` | 包内 adb，再找 `PATH` | 指定 adb 可执行文件；包内 adb 要先核对包清单里的 SHA-256 | `adb_program` |
| `--host H` | `192.168.77.1` | `--update`、`--rollback` 和安装后 SSH 校验的 OpenWrt 地址 | `--host` |
| `--size GiB` | `4` | 分区大小。`--install` 和 `--part` 一样：给了就用，没给就提问 `FUSION_ANS_SIZE_GIB` | D54：原来 `--install` 不提问、直接用 4 |
| `--state DIR` | `<包目录>/fusion-state` | 事务记录、备份和组好的产品 | `--state` |
| `--extension FILE` | — | 可重复。`--update` 时上传给新系统（只收扩展包，合集在连接设备前拒绝，D66）；`--install`、`--tf`、`--part`、`--reinstall-part` 时导入扩展包或合集、核对并提问安装哪些（D29、D66）；其他模式（包括 `--resume`，它用记录里的文件）报用法错误 | 两处规则合并（D29） |
| `--allow-unsigned` | 否 | 接受未签名的包 | 照旧 |
| `--allow-unsigned-extension` | 否 | 与 `--extension` 一起用于安装：也接受未签名的扩展包（只限自己构建的包） | `desktop` 照旧 |
| `--answers FILE` | — | 答案模式，见第 2 节 | 新（D17） |
| `--json` | 否 | 标准输出只写 JSON 事件，见第 3 节；隐含答案模式 | 新（D13） |
| `--pause` / `--no-pause` | 见下 | 结束后是否等回车 | `desktop run_cli` |
| `--version` | — | 输出程序版本、引擎提交和 Go 版本 | 新 |

**结束时等回车**：Windows 上双击启动（控制台只属于本进程）时默认等回车，其余情况默认不等；`--pause`、`--no-pause` 覆盖默认。

### 1.4 菜单

主菜单与 R2 相同，默认 1：

```
1. Install OpenWrt and keep Android's data (recommended) / 安装 OpenWrt，保留 Android 数据（推荐）
2. Remove OpenWrt and give its space back to Android / 卸载 OpenWrt，空间还给 Android
3. Update an installed Fusion OpenWrt to this release (over SSH, settings kept) / 升级已安装的 Fusion OpenWrt（经 SSH，保留设置）
4. Roll back to the version the device kept / 回退到设备保留的上一版本
5. Other: TF card, reinstall, resume, formatting install / 其他：TF 卡、重装、续装、格式化安装
```

“其他”子菜单是 R2 命令行安装器的菜单去掉两项（D8、D9），默认 1：

```
1 TF card / TF 卡
2 Independent internal partition / 独立内置分区
3 Reinstall internal system / 重装独立分区
4 Resume / 续装
5 Boot OpenWrt once / 临时启动 OpenWrt（启动异常可修复，无需重装）
```

## 2. 问题与答案

### 2.1 两种模式

- **交互模式**（默认）：问题显示在终端，从标准输入读一行。
- **答案模式**：`--answers FILE`、环境变量 `FUSION_NONINTERACTIVE=1` 或 `--json`。此时从不读标准输入，每个问题由一个具名变量回答。

### 2.2 规则

1. **一个问题一个变量**，名字是 `FUSION_ANS_*`（见 2.4）。R2 及原版的 `MU300_ANS_*` 不接受（D17），出现在答案文件里就报用法错误。
2. **变量没有设置**：写入设备之前，以退出码 4 结束并写出变量名；事务已开始写入之后（例如等待进入 OpenWrt 时的口令或重启问题），引擎在下一个安全点停下（与协议模式输入结束时相同，事务为可续的 `cancelled`），以退出码 3 结束，可用 `--resume ID` 继续。不会悄悄使用默认答案。
3. **变量设为空值**：取该问题的默认答案。**没有一个问题的默认答案具有破坏性。**
4. **破坏性答案要写出确认词**：一般操作的确认词是 `yes`；会清除 Android 数据或 TF 卡内容的计划，确认词是 `ERASE`（D3）。确认词区分大小写，只接受原词。
5. **答案不被接受**（不在取值范围内、格式不对、确认词不对）：交互模式和答案模式都不重问，写入前以退出码 4 结束（确认被拒绝时以 130 结束，见第 4 节）。
6. **同一个问题在一次运行里第二次出现即报错**（退出码 4），防止答案死循环。
7. **秘密**（`FUSION_ANS_SSH_PASSWORD`、`FUSION_ANS_HOTSPOT_KEY`）：
   - 从不输出：文字里显示 `******`，`question` 事件带 `"secret":true` 而没有答案，涉及它的错误信息也只显示 `******`；
   - 程序启动时就从自己的环境变量中删除，adb 等子进程不会继承；
   - 只在内存中使用：SSH 口令只交给 SSH 库。热点密码随规划请求交给引擎（`hotspot_key` 参数，不是 `choices` 的一项），与生成的密码一样只存在事务记录的 `secrets.wifi_key` 里（本用户可读，D5），以便中断后续装；它写进推送到设备的私有设置文件（设备端目录 0700，用后删除，见第 7 节），操作完成时从记录里抹掉，只留指纹（D6）。快照、事件、日志和完成结果里都没有它（D28）；
   - 交互模式下 SSH 口令不回显；热点密码照 R2 明文输入（提示里写明“明文输入”）。

### 2.3 答案文件

- 每行 `NAME=value`；值取到行尾，不去引号、不展开；`#` 开头的行和空行忽略；UTF-8，LF 或 CRLF 都可以。
- 只接受 2.4 表里的名字和 `FUSION_NONINTERACTIVE`；其他名字、格式不对的行都报用法错误（退出码 2），错误只写行号，不写行内容。
- **Linux、macOS**：拒绝符号链接、属于其他用户的文件、组或其他人可读写的文件（权限必须是 0600 或更严）。**Windows**：拒绝符号链接和其他重解析点，不检查 ACL；说明里要求把文件放在自己的用户目录。
- 引擎只读一次，**从不修改或删除答案文件**。用完即删是调用方的责任，说明和示例里写明（`umask 077` 创建，运行后删除）。
- 环境变量与答案文件同时给出时，答案文件优先。

### 2.4 变量表

| 变量 | 取值 | 默认 | 何时询问 | 参考提示 |
|---|---|---|---|---|
| `FUSION_ANS_MENU` | `install`、`uninstall`、`update`、`rollback`、`other` | `install` | 没有模式参数时 | `Choose / 选择 [1]` |
| `FUSION_ANS_OTHER` | `tf`、`part`、`reinstall-part`、`resume`、`boot-openwrt` | `tf` | 选了“其他” | `desktop` 菜单 |
| `FUSION_ANS_DEVICE` | 一台已授权设备的序列号 | 无 | 多台设备且没有 `--serial` | `Select device number`（D2） |
| `FUSION_ANS_RESUME` | 一条未完成记录的 ID | 只有一条时为它 | `--resume` 未给 ID 且有多条 | 新 |
| `FUSION_ANS_MODEL_MISMATCH` | `yes`、`no` | `no` | 型号与包不符（带 token 的明确决定；D18） | `model_compat.confirm_mu300_cli` |
| `FUSION_ANS_SIZE_GIB` | 正数，如 `4`、`2.5` | `4` | `--install` 或 `--part`，且没有 `--size` | `OpenWrt partition GiB / 分区大小 [4]` |
| `FUSION_ANS_FORMAT_ANDROID` | `no`、`ERASE` | `no` | `--part` 且可以保留数据时 | `Format Android userdata instead of preserving it? [no]` |
| `FUSION_ANS_MIGRATE` | `no`、`MIGRATE` | `no` | 卸载的是第三方安装（带 token 的明确决定；INSTALLER-MIGRATION 7.6，D59），在 `FUSION_ANS_ERASE_SYSTEMS` 之前问 | `Type MIGRATE to remove this installation / 输入 MIGRATE 卸载这个安装 [no]` |
| `FUSION_ANS_TF_CARD` | `keep`、`erase` | `keep` | 卸载的安装在 TF 卡上（INSTALLER-MIGRATION 7.6，D65），在 `FUSION_ANS_MIGRATE` 之后、`FUSION_ANS_ERASE_SYSTEMS` 之前问；选 `erase` 的计划要输入 `ERASE` 确认（D3） | `TF card: keep or erase / TF 卡保留（keep）还是清空（erase） [keep]` |
| `FUSION_ANS_ERASE_SYSTEMS` | `no`、`ERASE` | `no` | 卸载的根里有 OpenWrt 以外的系统（带 token 的明确决定；INSTALLER-MIGRATION 7.6） | `Type ERASE to delete these systems / 输入 ERASE 删除这些系统 [no]` |
| `FUSION_ANS_EXTENSIONS` | 逗号分隔的扩展 id，或空 | 空（不装） | 给了 `--extension` 的安装类模式，列出导入的扩展之后（合集里适合本机的扩展一起列出，D66） | `Extensions to install, their ids separated by commas (empty: none)`（D29；R2 按扩展或互斥组逐个问） |
| `FUSION_ANS_HOTSPOT_SSID` | 1–32 字节 UTF-8，或空 | 空（导入 Android 热点，导入不了就生成） | “其他”菜单的安装类流程 | `Hotspot name / 热点名称 [import Android]` |
| `FUSION_ANS_HOTSPOT_KEY` | 8–63 个可见 ASCII 字符（秘密） | 无 | 给了热点名称时 | `Hotspot key / 热点密码 (visible / 明文输入)` |
| `FUSION_ANS_APN` | 符合 `[A-Za-z0-9][A-Za-z0-9.-]{0,99}`，或空 | 空（SIM 默认） | “其他”菜单的安装类流程 | `APN [SIM default / SIM 默认]` |
| `FUSION_ANS_CONFIRM` | `yes`；清除数据的计划为 `ERASE` | 空（不确认） | 每个写入操作的摘要之后 | `Type yes to continue / 输入 yes 继续` |
| `FUSION_ANS_REBOOT` | `yes`、`no` | `no`（自行重启） | 安装完成、等待进入 OpenWrt 时 | `Type yes to restart the device into it now` |
| `FUSION_ANS_SSH_PASSWORD` | OpenWrt root 口令（秘密，可为空） | 无 | `--update`、`--rollback` 登录；安装后 SSH 校验失败时 | `getpass` 提示 |

“何时询问”一栏沿用 R2 各路径各自的做法：主菜单的安装不问大小、热点和 APN（引擎导入或生成热点，APN 用 SIM 默认），“其他”菜单的安装类流程问。

## 3. 输出

### 3.1 文字

中英双语，一行一句，写到标准输出；`--json` 时改写到标准错误。序列号和 CID 只显示后四位（`••••1234`），秘密不显示。交互模式下标准输入不是终端时（答案来自管道，没有回显），提示之后补一个换行，每个提示独占一行；R2 不补。

### 3.2 JSON 事件（`--json`）

- 标准输出每行一个 JSON 对象，UTF-8，不转义非 ASCII 字符；每个对象都有 `"fusion":1` 和 `"event"`。
- **第一行是 `hello`，最后一行一定是 `done`**，不管运行怎样结束（包括错误和 Ctrl-C）。

| `event` | 字段 | 含义 |
|---|---|---|
| `hello` | `program`、`version`、`engine_commit`、`mode` | 第一行 |
| `step` | `id`、`title` | 一个阶段的标题（`id` 与事务的 `stage` 同名，见第 6 节） |
| `info` | `key`、`value` | 一项事实：设备型号、机型配置、槽位、存储、签名者、计划摘要等，键名在实现时列入本表 |
| `question` | `id`（变量名）、`text`、`default`，以及 `answer` 或 `"secret":true` | 一个问题和它得到的答案 |
| `transaction` | 与协议 1 的 `transaction` 事件的 `data` 相同 | 事务状态变化（公开快照，见 6.5） |
| `transfer` | `name`、`bytes`、`total`、`bytes_per_second` | 传输进度 |
| `notice` | `level`、`code`、`message` | 需要用户注意的提示 |
| `log` | `level`、`scope`、`stage`、`message` | 诊断日志（已脱敏）；`debug` 级别不进事件流，只写记录目录的 `debug.ndjson` |
| `done` | `status`、`exit`，可选 `transaction`、`message`、`result`、`error_code` | 最后一行。`status` 取 `completed`、`failed`、`paused`、`declined`、`usage`、`unanswered`。因错误失败时，`message` 是说明文字，`error_code` 是失败的种类（与协议的 `code` 相同，D31） |

- **生成的热点密码**只出现在一个地方：操作完成时交给调用方的结果里（`done.result.hotspot.password`、文字输出的完成摘要、协议 1 完成时的 `transaction` 事件）。进度事件、`log`、诊断报告、导出文件里都不出现（D6）。

## 4. 退出码

| 码 | 含义 | `done.status` |
|---|---|---|
| 0 | 完成（包括只读检查通过） | `completed` |
| 1 | 失败：检查拒绝、设备或引擎报错。写入后失败时事务为 `failed`，按提示用 `--resume ID` 继续或恢复 | `failed` |
| 2 | 用法错误：参数、答案文件格式、未知变量；什么都没做 | `usage` |
| 3 | 已暂停：事务停在可续的状态（`waiting_user`、`waiting_device`、`cancelled`），用 `--resume ID` 继续 | `paused` |
| 4 | 答案缺失或不被接受，写入前结束 | `unanswered` |
| 130 | 用户没有确认，或在写入前按了 Ctrl-C；什么都没写 | `declined` |

与 R2 的对应（D1）：R2 失败为 1；拒绝确认在 `fusion_driver` 为 130、在 `fusion_remote` 为 1；argparse 用法错误为 2；`cancelled` 的事务在 `fusion_driver` 为 1。

**Ctrl-C**：写入前直接结束（130）。事务执行中第一次 Ctrl-C 请求在下一个安全点停下（与 `fusion_driver` 相同，事务进入 `cancelled`，退出码 3）；再按只提示“操作仍在进行”，不中断写入。

## 5. 协议 1 服务模式

命令行（以及 G7 的图形界面）在同一进程里直接调用服务层的操作，不经协议（G6c-5，D42）：`SelectPackage`、`Probe`、`Devices`、`ConnectADB`、`Plan`（`PlanRequest` → `Planned`：保存的就绪记录，或要先确认的 `Confirmation`）、`Run`（`RunRequest`）、`Cancel`、`CanClose`、`VerifyOpenWrt`、`RebootDevice`；进度来自 `Events` 的事件。协议 1 把请求参数按原来的顺序检查后读成同样的请求，结果写成 JSON，所以协议的行为不变。

- **启动**：`fusion-install --protocol --package-root DIR [--data-dir DIR]`，参数与 `backend_entry.py` 相同，图形界面换后端时只换可执行文件路径。`--data-dir` 默认是按系统的应用数据目录：Windows `%LOCALAPPDATA%\OpenWrt-Installer`，macOS `~/Library/Application Support/OpenWrt-Installer`，Linux `$LOCALAPPDATA` 或 `~/.local/share/OpenWrt-Installer`（与 `state.app_directory` 相同）。
- **格式**：与 `installer/PROTOCOL.md` 相同。请求 `{"protocol":1,"id":N,"command":"…","params":{…}}`；响应 `{"protocol":1,"type":"response","id":N,"data":{"ok":true,"result":…}}` 或 `{"ok":false,"error":"<信息>","code":"<错误代码>"}`；事件 `type` 为 `transaction`、`transfer`、`log`、`notice`。超过 1 MiB 的行忽略。
- **错误**（G6b，D31）：`error` 只是给人看的中英文说明，已脱敏（请求里的 `serial`、`password` 和事务中的秘密），最多 2000 字符，不再带 Python 的类名。`code` 是失败的种类（`internal/fault`），供程序判断，例如：
  - `invalid`：请求、包或证据不被接受；
  - `recovery_required`：中断或不一致的状态，要先读回复核；
  - `connection`、`command_failed`、`command_timeout`、`timeout`：设备连接或设备命令的问题；
  - `io`：电脑上的文件；
  - `missing`：缺少参数；
  - `cancelled`、`pending`、`decision_required`、`format_required`、`capacity_mismatch`；
  - SSH 的 `ssh`、`authentication`；
  - 扩展包的 `extension_format`、`extension_integrity`、`extension_incompatible`、`extension_conflict`、`extension_origin`。

  完整列表见 `internal/fault`。界面不解析错误文字。记录里 `error.code` 的取值（`operation_failed`、`recovery_required`、`capacity_mismatch`）不变。
- **命令**：与 `Service.dispatch` 相同的 24 条。G2 的 Go 版已提供 `hello`、`snapshot`、`list`、`cancel`、`can_close`、`devices`、`package`、`probe`（`uninstall`、`expand` 两种方式的探测除外），其余命令在 G3 补齐之前返回“Unsupported command / 不支持的命令”，不做近似处理。

| 命令 | 说明 |
|---|---|
| `hello`、`snapshot`、`list`、`records`、`delete_record` | 记录与状态；`delete_record` 要 `confirmed:true`，运行中或扩容未完成的记录拒绝删除 |
| `package` | 验签并为所选设备组出产品；`allow_unsigned` 只接受布尔 `true` |
| `devices`、`adb_connect`、`adb_disconnect` | 设备列表和无线 ADB；不运行设备 shell，不配对，不重启 adb |
| `probe`、`probe_update`、`plan` | 只读探测和规划；`plan` 可能返回 `confirmation_required`（`format_android`、`model_mismatch`）而不建记录。Go 版的 `plan` 对安装（`part`、`tf`、`reinstall`）另外接受 `choices.hotspot_ssid`、`choices.apn` 和顶层参数 `hotspot_key`（D28），在探测设备之前按 2.4 的规则检查；另外接受 `choices.extensions`（扩展包文件和合集文件）、`choices.extension_ids`（从合集里选的 id，D66）和 `choices.allow_unsigned_extensions`（D29）。`choices` 的键和类型在探测设备之前整体检查（D36） |
| `start`、`resume`、`retry`、`cancel`、`can_close` | 执行与暂停；`start` 要 `confirmed:true`，并绑定已保存的事务 ID |
| `verify_openwrt`、`reboot_device` | 只在 `openwrt_boot` 等待时可用 |
| `online_fallback`、`expand_reset` | 生成新的**未确认**计划，仍要再次 `start` |
| `export`、`import`、`diagnostics` | 导出、导入恢复记录和已脱敏的诊断报告 |

  图形界面的 Tauri 外壳另有自己的白名单（`installer/ui/src-tauri/src/main.rs` 的 `COMMANDS`，22 条，没有 `records`、`delete_record`）。`installer/PROTOCOL.md` 的白名单段原来只列了 20 条，G1 已按代码更正。
- **标准输入结束**：请求安全取消并等待工作线程结束，不强行终止存储操作。

## 6. 事务记录

### 6.1 格式版本

**格式 2**（G6b，D32）：磁盘上的 `version` 为 2。格式 1（R2 的 Python 后端写的记录）不再读取。

- 记录在 Go 里是 `txn.Record` 结构体，每个键都有类型（G6c-4 完成，D40）。外壳字段：`id`、`created`、`updated`、`revision`、`status`、`stage`、`details`、`stage_started_at`、`stage_finished_at`、`completed`、`effects`、`unsafe`、`cancel_requested`、`error`、`result`。
- G6b-2 时各流程的字段先放在 `Data` 里，写出时与外壳摊平成同一个对象，字段名和结构与格式 1 相同，只是版本号不同，也去掉了 `installer_environment`。G6c 改写各流程时，这些字段逐个改成有类型的字段，有的分组或改名，都记在本节；全部改完后 `Data` 去掉。
- 读入时严格检查：记录里有不认识的键，或者某个字段类型不对、缺少必需的键，整条记录按损坏处理。
- 已改成有类型的字段（G6c-4）：`choices`（`txn.Choices`，D36）、`package`（`txn.Package`，D37）、`device`（`txn.Device`）、`plan`（`txn.Plan`，D38）。
  - `device` 照探测走到的那一档写出对应的键，键序与探测时相同（备份里的 `identity.json` 要逐字节不变）：只列出或未授权时是 `serial`、`readiness`；读到属性后加 `model`、`board`、`system`、`slot`、`root`、`boot_id`；就绪后再加平台、机型配置、存储清单、加密状态、容量，以及按需的 TF 卡、GPT、可回收空间和在线缩容资格。存储清单读回后保持原来的键序，整数仍是整数。
  - 在线缩容的 `online_shrink`（`txn.OnlineShrink`）和缩容被拒后提供的清空数据计划 `online_fallback`（`txn.Offer`）也有类型，只在有内容时写。`online_shrink` 的 `reclaimed_headers` 在登记了第一个旧文件系统头之后才写。
  - 卸载的 `uninstall`（`txn.Uninstall`）和扩容的 `expand`（`txn.Expand`）有类型，各自装下整个流程的状态（D39）：计划时的证据和 GPT 快照，以及执行中的进度。两者共用 GPT 快照的几何与校验和（`txn.Snapshots`）和数据扩容的进度（`txn.Growth`：`wait_boot_id`、`growth_pending`、`android_growth`）。
- 不再检查 `nv_recovery`：Go 引擎从不写这个键，只有 Python 后端写过，而格式 1 的记录已不再读取。
- 其余字段（D40），键名和内容不变，只在有内容时写：
  - 两段式安装的准备 `prepared`（`txn.Preparation`）；存储清单 `storage` 按探测时的键序写出。
  - 通用启动绑定的设备身份 `generic_device`，以及 `prepared.vendor_identity`（`txn.VendorIdentity`：`stock_sha256`、`build`、`profile`）。
  - 热点 `hotspot`（`txn.Hotspot`）和秘密 `secrets`（`txn.Secrets`：完成前是 `wifi_key`，完成后只留 `wifi_key_fingerprint`）。只有安装记录有 `secrets`；卸载、扩容的记录不再带一个用不到的随机热点密码。
  - 机型不符的确认 `model_override`（`txn.ModelApproval`）、记录目录 `data_directory`、扩展包 `extensions`（`txn.Extension` 列表）、备份暂存目录 `backup_staging`。
  - 等待 OpenWrt 时的 `openwrt_confirmed`、`adb_reboot_requested`：只在为真时写。ADB 重启请求失败后去掉这个键，不再写 `false`。
  - 最后的容量检查 `capacity_check`（`txn.CapacityCheck`）、卸载的 `android_capacity_check`（`txn.AndroidCapacityCheck`），以及卸载换过的连接 `transport_history`（`txn.TransportChange` 列表）。
- 6.4、6.6 的规则不变。

### 6.2 位置与写入

- 记录：`<数据目录>/transactions/<32 位小写十六进制 ID>/transaction.json`；同一目录放该事务的备份和 `debug.ndjson`（4 MiB 轮换，保留上一份）。命令行的数据目录是 `--state`，协议模式是 `--data-dir`。
- 写入：在同一目录建临时文件 `.checkpoint-*`，写完 `fsync`，再原子替换（Windows `MoveFileEx` 替换，POSIX `rename`）；不截断上一份好的记录。Go 版在 POSIX 上另外 `fsync` 目录（D5）。
- 每次保存 `revision` 加一，并更新 `updated`。界面忽略同一事务较旧的 `revision`。
- 新建的目录 0700、文件 0600（POSIX；D5）。

### 6.3 字段

`version`、`id`、`created`、`updated`、`revision`、`status`、`stage`、`device`、`package`、`choices`、`plan`、`completed`、`effects`、`unsafe`、`cancel_requested`、`error`、`result`、`details`、`stage_started_at`、`stage_finished_at`，以及按操作和进度出现的字段（`prepared`、`secrets`、`hotspot`、`uninstall`、`expand`、`online_shrink`、`online_fallback`、`model_override`、`transport_history`、`data_directory`、`extensions`、`generic_device`、`backup_staging`、`openwrt_confirmed`、`adb_reboot_requested`、`capacity_check`、`android_capacity_check`）。Go 引擎的记录只有这些键（6.1，D40）；Python 后端另写过 `nv_recovery`、`update_boot_id` 和散键 `expand_reset_offer` 等，格式 1 已不再读取。

- **状态**：`ready`、`running`、`waiting_user`、`waiting_device`、`failed`、`cancelled`（可续的暂停）、`completed`。
- **阶段**（`stage`）：`backup`、`online_shrink`、`online_fallback`、`root_ready`、`prepare`、`plan`、`transfer_install`、`openwrt_boot`、`verify_capacity`、`uninstall_prepare`、`uninstall_offline`、`uninstall_restore_boot`、`android_boot`、`verify_android`、`resume`、`reinstall`、`recheck`、`nv_recovery`、`firmware_convert`、`expand_prepare`、`expand_offline`、`expand_format`、`expand_android_prepare`、`boot_repair_write`、`boot_repair_backup`、`complete`，以及 Android 准备的等待阶段（`android_setup`、`usb_debugging`、`debug_authorization`、`magisk`、`root_permission`）。
- **写入台账**（`effects`）的名字与 Python 相同，例如 `backup-boot-repair`、`backup-expand`、`boot-repair-write`、`expand-clear-bootonce`、`expand-ext4`、`expand-gpt`、`expand-reset`、`uninstall-arm`、`uninstall-final-boot`、`uninstall-grow-rearm`，以及安装路径经 `desktop` 写入时的 `root-tf-write`、`root-image-write` 等。完整列表由对照工具从 Python 运行中收集，作为基线的一部分。
- `package` 是内容身份（适配器、机型、根布局、内核族、关键文件哈希），由 `inspect_package` 计算；Go 必须算出相同的值，否则续装时 `compatible()` 会拒绝（对照测试覆盖）。

### 6.4 台账规则（与 `Context.effect` 相同）

1. 写入前记 `{"state":"started"}` 并保存，不可重试的写入同时置 `unsafe=true`；完成后记 `{"state":"done","result":…}`，加入 `completed`，`unsafe=false`，再保存。
2. 已 `done` 的跳过；遇到 `started` 而不可重试的，抛 `RecoveryRequired`（“写入中断，必须复核”），不重放。
3. 安全点在每次写入之前和之后；取消只在安全点生效。
4. 预期的重启在发出重启命令之前就记入记录。

### 6.5 公开快照

事件和响应里的记录是脱敏副本：任何层级名为 `serial`、`cid`、`ssh_key` 的字符串只留后四位（`••••1234`）；去掉 `prepared`、`effects`、`secrets`。生成的热点密码只在完成时的那一次结果里加上（见 3.2、6.6）。

### 6.6 秘密与热点密码（D6）

- 规划安装时生成 MU300 默认热点密码（12 个字符，字母表与设备上 `hotspot-start` 相同），存为 `secrets.wifi_key`，只在设备没有可导入的 Android 热点时使用。卸载、扩容不装热点，Go 版的这两种记录没有 `secrets`（D40）。
- **状态变为 `completed` 时**：先组好完成结果（含生成的密码，如果用了的话），再在同一次保存里删去 `secrets.wifi_key`，改记 `secrets.wifi_key_fingerprint` = 密码 SHA-256 的前 8 个十六进制字符，然后把结果交给调用方。之后的快照（`list`、`hello`）不再含密码。
- 进程恰好在保存之后、输出之前退出时，生成的密码不会再从电脑端出现；它仍在设备的热点设置里，可在 OpenWrt 网页上查看。说明里写明。
- 未完成的记录保留 `secrets.wifi_key`，续装需要它；记录目录只有本用户可读（6.2）。

### 6.7 锁（D4）

- 每个操作按 CID 和序列号各加一把系统级锁，按字典序获取。
- 锁文件：`<锁目录>/<sha256(标识).hex()>.lock`；Windows 用 `LockFileEx` 锁第 0 字节（与 Python 的 `msvcrt.locking(…, LK_NBLCK, 1)` 互斥），POSIX 用 `flock(LOCK_EX|LOCK_NB)`。不用文件内容当租约；进程异常退出时由内核释放。
- **锁目录固定为每个用户的应用数据目录下的 `locks/`**（5 节的默认数据目录），不随 `--state` 变化。这样不同 `--state` 的命令行之间、命令行与图形界面之间都会互斥。R2 的锁在各自数据目录下（`fusion-state/locks`），两个便携包之间并不互斥。
- 设备端脚本自己的锁（TF 的 `lock-<boot_id>`、更新的锁）照旧。

### 6.8 旧记录

- Python 后端写下的记录（格式 1）不再读取，也不能导入（D32）。
- 命令行安装器（`desktop/installer.py`）在 `~/mu300-backups` 写下的续装记录不读取，也没有 `--backup-dir` 选项（D30）。

## 7. 设备端接口

细节见测绘第 3 节，这里只列引擎必须遵守的调用约定。

### 7.1 ADB

- 每条命令都带 `-s <序列号>`；序列号必须出现在 `adb devices -l` 中且状态为 `device`。
- root 命令写成 `adb shell 'su -c <整体引号的脚本>'`；用户输入不拼进命令，参数一律按 POSIX shell 规则加引号。
- **二进制只走文件**：设备上先写到私有暂存目录，再 `adb pull`，比对设备端、暂存文件和电脑端的 SHA-256。不用 `exec-out "su -c …"` 传二进制（pty 会把 LF 改成 CRLF），没有 Base64 或压缩流路径。
- **推送**：先在设备上建目录并 `chown 2000:2000`、`chmod 700`，`adb push` 后用 `sha256sum` 回读比对。
- **暂存目录**：`/data/local/tmp/mu300-desktop-<12 位随机十六进制>`，其下 `work/`、`busybox`；脚本以 `$BB nsenter -t 1 -m $BB sh run.sh` 在 init 的挂载命名空间运行，环境变量 `MU300_PAYLOAD_DIR`、`MU300_INSTALL_TMP`、`MU300_BUSYBOX`、`MU300_KEEP_PAYLOAD=1`（另有 `MU300_VENDOR_STAGE`、`MU300_VENDOR_SHA`），与 `desktop Android.run` 相同。
- 每条 adb 命令的时限默认 1800 秒，超时报“不要盲目重试存储写入”；运行超过 10 秒时每 10 秒输出一次“正在执行”。

### 7.2 设备端脚本与判定

引擎从验过签名的产品目录里推送这些脚本，按下表的标记判断结果，从不根据自然语言判断状态。

| 脚本 | 输入 | 结果判定 |
|---|---|---|
| `tools/android-install.sh` | `mu300-install.env`（测绘 3.1 的变量） | 输出最后一行 `MU300-INSTALL-OK` |
| `tools/tf-install-worker.sh` | `MU300_TF_BOOTDEV`、`payload.sha256`、`boot-linux.img(.sha256)`、`rootfs.requirements`；原生机型另有 `MU300_PLATFORM=u30pro`、`MU300_TF_DEFER_BOOT=1`（不写 boot、不切槽） | 退出码 0；124 表示超时并写了 `reboot-required` |
| `tools/android-bootchain.sh check/sync` | — | `BOOTCHAIN-PLAN`、`BOOTCHAIN-OK`、`BOOTCHAIN-REFUSED:`（退出 1，未写）、`BOOTCHAIN-FAILED:`（退出 1 已恢复，2 无法恢复） |
| `desktop/android-image.sh` | `desktop-settings.env` | 退出码 0，随后由引擎 `sha256sum` 取镜像哈希 |
| `desktop/android-write-part.sh DEV CID SECTORS SHA` | — | 退出码 0（脚本自己回读哈希） |
| `desktop/android-write-free.sh DISK CID TOTAL START NEED SHA FRONT TAIL` | — | 退出码 0（脚本自己回读 GPT） |
| 卸载与在线缩容的工作程序 | 见 `installer/PROTOCOL.md` | 各自的状态文件与标记，照 Python 实现 |
| 设备上的 `fusion-update`（经 SSH） | `apply --bundle ZIP [--extension …] --reboot`、`rollback --reboot` | `/mnt/mu300-disk/.fusion-update/status.json` 的 `operation`、`time`、`result`（`done`、`failed`） |

- `desktop-settings.env` 的变量：`IMAGE_MIB`、`DESKTOP_MODE`、`KERNEL`、`SSID`、`WIFI_KEY`、`DEVICE_MODEL`、`APN`、`PWHASH`（空）、`GROW_FS`；每行 `名字=值`，值按 `shlex.quote` 的规则加引号（`desktop env`）。`SSID`、`WIFI_KEY` 是用户给的热点（计划的 `hotspot_ssid` 和 `secrets.wifi_key`），没有给就导入 Android 热点（两项为空）或生成；`APN` 是计划的 `apn`，没有给为空（SIM 默认）。
- 计划带扩展包时（D29），暂存目录还有 `extensions/<id>-<版本>.fusion-ext.zip` 和 `extensions.sha256`（每行 `SHA-256  名字`）；`android-image.sh` 和 TF 的 `configure.sh` 核对后把它们复制进镜像的 `/etc/mu300/extensions/pending/`，OpenWrt 首次开机由 `mu300-ext` 安装。
- 写 boot 和 misc 的规则见测绘 4.1：写前复查槽位、写后整段读回、失败恢复；只写 misc 的 32 字节 `BCAB` 块并重算 CRC32，`tries_remaining=2`；永不写当前 Android 槽的 boot。
- **U30 Pro、F50 Pro 的原生启动容器**（包的 `platform` 为 `u30pro`，`native_u30pro.flash`）：
  - 写 boot 改为写 Linux 槽的 boot、vendor_boot、init_boot 和 dtbo。前三个由规范 boot 和当前 Android 槽的同名容器构建（运行库里的编解码器），dtbo 复制 Android 槽的。Android 槽、GPT、userdata、NV 都不写。
  - 写前把两槽共八个分区备份到操作目录的 `backup/<分区>.bin`。已有的备份要与今天的设备内容相符，否则停下。`backup/native-before.json` 记下设备序列号、Android 槽、各备份和计划容器的 SHA-256、规范 boot 的 SHA-256、写入是否开始和提交、设备端工作脚本的路径；`checksums.json` 一并更新。两个文件先写 `.new` 再改名。
  - 设备脚本先核对上传的容器和写前副本，再确认四个容器都能放进分区，然后逐个写入并回读。任何一步失败都恢复全部 Linux 容器和 misc，最后才提交 misc，输出 `BOOT-VERIFIED; OpenWrt selected`。
  - 安装开始前（包括在线缩容开始前和续装时）做一次不写设备的预检（`preflight_native`），同样备份和核对。上一次写入开始了却没有提交时，先用暂存的 busybox 的 `pgrep` 确认那个工作脚本已经停止（`NATIVE_BUSY`、`NATIVE_IDLE`，其他输出都当作无法确认），否则不开始。
  - TF 安装让工作程序跳过 boot，由电脑写原生容器。
  - 厂商导入用 `MU300_PLATFORM=u30pro`：先上传 `u30pro-map.tsv`，导入后核对三个调制解调器 XML（大小在 1 MiB 内、格式正确），不打 tar 包，规范 boot 不带 Android 运行库段。
  - 临时启动：规划时除了检查 Linux 槽的 boot，还记下该槽 vendor_boot、init_boot、dtbo 的 SHA-256（计划的 `native_before`、`targets`），并在设备上检查原生路线（`native_inspect_route`：三个 v4 容器的头和 AVB 尾部、boot 与 vendor_boot 的 ramdisk 一致（设备端 SHA-256）、vendor 片段表只有覆盖这份 ramdisk 的一项、init_boot 只有空 ramdisk）。路线不完整时同样只提示用重装重建；检查结束前三个分区变了就停下。开始临时启动时再检查一次路线。
  - 卸载：维护 boot 同样由原生写入器写成 Linux 槽的四个容器，收据在 `uninstall/native/backup`。写入前的守卫是分区表两份副本、BCB 和 Android boot 的哈希；提交 misc 前交接 BCB，并保留整块 BCB，失败时一起恢复。
  - 卸载写入中断后，按收据重新计算计划的容器（`native_receipt`），不信任收据自己的校验值；回读认出维护路线后再检查一次原生路线。
  - 显式重试时如果维护启动没有运行（布局仍是卸载前，且不清空数据），只有收据已提交、Android boot 和 Linux 槽四个容器都与收据相符，才重新准备一次。
  - 回到 Android 后，把当前槽的 vendor_boot、init_boot、dtbo 复制到另一槽：两侧先备份到 `uninstall/native-final`（收据 `restore.json`），一个设备脚本核对、写入、回读，失败全部恢复；开始过的恢复要先确认工作脚本已停止。
  - 保留数据的卸载和扩容做 Android 挂载前扩容时，原生机型临时修改的是 Android 槽的 init_boot（8 MiB；要求 Android 的 boot 不带 ramdisk），完成后恢复。

### 7.3 SSH（升级、回退、安装后校验）

- 用户 `root`，只用口令，不用密钥和代理；连接超时 15 秒，标语和认证超时 30 秒，保活 15 秒。
- 口令错误最多问 3 次（答案模式 1 次）。
- **主机密钥**：一次运行里第一次连上时记下指纹，之后的连接（含设备重启后的重连）必须是同一指纹，否则停下并说明设备端操作的状态（D7）。升级保留 `/etc/dropbear`（`mu300-update` 的保留列表），回退恢复的是同一设备原来的系统，所以正常情况下指纹不变。
- 上传：经 `cat > 目标`（dropbear 没有 SFTP），上传后 `sha256sum` 比对；不改设备端的 umask，与 `fusion_remote` 相同。
- 设备端时间用 `date +%s` 取，状态文件的时间只与设备时间比较。
- 升级前检查：机型在包里、新版本比已装的新（`version_key`）、Linux 分区剩余空间 ≥ 上传大小 + 1.5 GiB；完成后要求重启后的版本以新版本号加 `-r` 开头。
- 上传的更新程序是包里 `fusion-update/` 的九个文件（`fusion_remote.UPDATER_FILES` 的顺序），登录前逐个与签名目录的 `updater` 表核对（D25），上传的是核对过的内容。机型 ZIP 的成员与 R2 相同（D26）。
- 设备重启后的重连：先等 20 秒，再最多试 60 次、每次间隔 10 秒；主机密钥变了立即停下（D7）。

## 8. 机型配置数据

- 文件：`installer/engine/internal/profile/models.json`（Go 用 `go:embed` 读入）。
- **Python 不改为读这份文件**（G1 调整了计划的这一小步）：Python 的识别代码分布在便携包根目录的 `fusion_model_compat.py`、包内后端和图形界面冻结后端三处，改读数据文件要在每处加打包规则，而这些 Python 代码随 R3 和下一个发行版退役。两边的一致由 `installer/engine/vectors/generate.py --check` 保证：它用 Python 的 `mu300_android`、`fusion_profile` 重新算出全部 3328 组向量，与 Go 用 `models.json` 算出的比对，Tests 工作流每次都跑。增删机型时要在同一个提交里改 `models.json` 和 `model_compat.py`，再重新生成向量。
- `desktop/installer.py:android_profile` 的规则与 `model_compat` 不完全相同（例如 F50 Pro 名称的写法、错误而不是警告）。它只在 R2 便携包直接运行命令行安装器时生效；后端执行时 `adapter.py` 和 `legacy_cli.py` 都把它换成 `model_compat` 的规则。Go 引擎一律采用 `model_compat` 的规则（D14、D18）。
- 结构：

| 键 | 含义 |
|---|---|
| `rules` | 按顺序尝试的规则。`profile`；匹配条件 `names_any`（去空白、转大写后的 `ro.product.model`、`ro.product.device` 中任一等于其中一项）、`names_fullmatch`（正则整串匹配）、`text_search`（对“型号换行设备名”做正则搜索）；命中后的核对 `match`（`platform`、`names_all`、`names_exact`），核对失败时给出 `expected_board` 警告 |
| `unmatched_profile` | 都不命中时的名字（`mu300-family`），按型号不符处理 |
| `native_profiles` | 原生启动容器的机型（`u30pro`、`f50pro`） |
| `expected_models` | 型号不符提示里显示的期望型号 |
| `products` | 平台到产品的映射：ums9632 按机型各一个产品，ums9620 的三个机型共用产品 `mu300` |

- 型号不符是一个带 token 的 `yes` 决定（`FUSION_ANS_MODEL_MISMATCH`），不是写死的允许列表；分区、完整性、NV 检查照常进行。

## 9. 有意差异

每条差异都要在对照工具的差异表里有对应条目，G5 的回归记录逐条复核。

| 编号 | 差异 | 理由 |
|---|---|---|
| D1 | 退出码统一为第 4 节的表 | R2 三个入口各有一套，自动化无法区分暂停与失败 |
| D2 | 多台设备时所有路径都可交互选择（答案模式用 `FUSION_ANS_DEVICE`）；R2 的 `fusion_driver` 直接报错 | 与 `desktop` 一致，减少一种失败 |
| D3 | 清除 Android 数据或 TF 卡的计划，确认词是 `ERASE` 而不是 `yes` | 原版的规则（`ERASE`），防止习惯性输入 yes |
| D4 | 锁目录固定在用户应用数据目录 | 不同 `--state` 和图形界面之间也互斥 |
| D5 | 记录目录 0700、文件 0600，POSIX 上额外 `fsync` 目录 | 记录里有未完成操作的热点密码；断电后替换也持久 |
| D6 | 完成后抹掉 `secrets.wifi_key`，只留 8 位指纹；生成的密码只在完成结果里出现一次 | 已批准的决定 4 |
| D7 | SSH 主机密钥在一次运行内绑定 | R2 用 `AutoAddPolicy` 接受任何密钥 |
| D8 | 去掉“userdata 镜像（实验性）” | 已批准的决定 5 |
| D9 | “其他”菜单去掉“更新”：Fusion 格式 3 的包在 R2 里选它只会报“请用重装入口” | 死选项；升级在主菜单 3 |
| D10 | 新增 `--backup`、`--devices`；`--check` 合并包检查和设备只读预检 | 计划 G2 |
| D11 | 新增 `--bundle DIR` | 对照工具和测试需要从别处运行 |
| D12 | 不再需要 Python 与 paramiko、cryptography、lz4 | 迁移目的 |
| D13 | 新增 `--json` 事件流，隐含答案模式 | 自动化 |
| D14 | “其他”菜单的流程也经事务引擎执行（记录、台账、锁、续装），R2 是直接运行 `desktop/installer.py` | 一个引擎；`adapter.py` 本来就是这样执行同一套写入 |
| D15 | `--check-boot`、`--check-rootfs` 并入 `--check`；`--check-resume`、`--probe` 不单独保留（续装前的校验在写入前进行，只读预检并入 `--check`） | 精简入口，功能保留 |
| D16 | 便携包不再需要 `--output`、`--extract-only`（Go 版直接运行，不先解出一份安装器） | 不再有第二个程序 |
| D17 | 答案模式与 `FUSION_ANS_*` 变量 | R2 没有答案模式；原版变量名的含义与本项目的问题不同 |
| D18 | 型号不符时命令行也提供带 token 的 `yes` 决定；R2 便携包的两条命令行路径都直接拒绝（`fusion_driver.refusal`、`desktop android_profile`），只有图形界面和 `backend_entry --cli` 提供 | AGENTS.md：型号不符是明确的 yes 决定，不是写死的允许列表 |
| D19 | 签名者名单编进程序；R2 读包里的 `fusion-signers` | 包不能给自己作保 |
| D20 | `package` 和命令行只接受通用包（文件夹或 ZIP）和已解压的安装包；单个机型发行 ZIP（`universal.unpack_single`）不再支持 | Fusion 发行只有通用包；少一条未经签名的解包路径 |
| D21 | 存储清单脚本取自验过校验和的产品（`desktop/storage-lib.sh`），R2 取后端旁边的 `installer/runtime/storage-mu300.sh` | 同一份文件（`tests` 比对），发出的脚本逐字节相同；Go 版不读包里未签名的后端副本 |
| D22 | 在未就绪的设备上规划（`plan`）时报“设备尚未就绪”；R2 后端先做在线缩容检查，读不到存储清单而报 `KeyError: 'storage'` | 参考实现的缺陷；设备通信相同，只是错误文字（对照工具 `differences.json`） |
| D23 | 启动镜像里安装时压缩的两段（设备的 Android 运行库、桌面段）用引擎自己的 LZ4 压缩器（哈希链查 64 个位置，加一步懒惰匹配），不是 liblz4 的 HC-12。上传的镜像字节，以及以镜像 SHA-256 命名的效果 `boot-and-misc-<前 16 位>`，都与 R2 不同；解开后的内容相同。每个块压缩后先解开比对，不一致就在写入前停止 | liblz4 HC-12 的移植庞大，且绑定一个 liblz4 版本（R2 自己的字节也随主机的 liblz4 变）。在 U30 Air 的真实运行库和桌面段上只比 HC-12 大 1.6%（约 0.12 MB）。对照工具用“解开后的 boot 内容”观察来比较分区（`boot_content`），并屏蔽这两处字节 |
| D24 | 记录的 JSON 文本不同：Go 的记录按键名排序写出，数字写法也可能不同，内容相同。所以 `records` 报告的字节数、导出 ZIP 的字节和成员顺序、`diagnostics` 记录摘要的键序都与 R2 不同 | Go 不保留 JSON 对象的插入顺序；这些都只给人看或用于恢复，读回的内容相同。对照工具比较导出 ZIP 的成员名和解析后的内容、诊断摘要解析后的 JSON，以及记录的文件数 |
| D25 | `--update`、`--rollback` 上传的设备端更新程序（包里 `fusion-update/` 的九个文件）必须与签名目录的 `updater` 表（文件名 → SHA-256，`tools/fusion-bundle.py` 写入）逐个相符，否则在登录前拒绝；所以 `--rollback` 也要验包的签名（未签名的包要 `--allow-unsigned`）。R2 直接上传 `fusion-update/`，不核对，`--rollback` 也不验签。没有 `updater` 表的包（R2 及更早）不能由 Go 版升级 | 这些文件在设备上以 root 运行，还带着设备用来验包的签名者名单，原来不在签名覆盖之内；与 D19 同理，包不能给自己作保 |
| D26 | 上传的机型 ZIP 字节不同：Go 版成员时间固定为 1980-01-01，ZIP 结构（扩展字段、数据描述符）也不同；成员顺序和内容与 R2 相同（目录、签名、签名者名单，再按 SHA-256 排序的本机型组件）。ZIP 里的 `fusion-signers` 成员是程序内置的名单，R2 写包里的文件；正式包里两者相同，设备也不读这个成员（它用上传的更新程序自带的名单） | ZIP 只由设备按内容校验，R2 自己的字节也随时间变化。对照工具比较成员名和各成员的 SHA-256 |
| D27 | `--resume` 也继续已取消（`cancelled`）和可重试的失败（`failed` 且错误不是 `retryable:false`）记录，与图形界面的“重试”相同；不可重试的失败要求保留备份、导出恢复。R2 的 `fusion_driver.resume` 把这两种都当作已结束而拒绝，尽管它自己的失败提示让用户 `--resume` | 第 4 节把 `cancelled` 定为可续的暂停（退出码 3）；R2 两处提示互相矛盾 |
| D28 | 计划接受用户的热点名称、密码和 APN（`choices.hotspot_ssid`、`choices.apn`、参数 `hotspot_key`），“其他”菜单的安装类流程照 R2 命令行安装器问这三项并写进设备设置；用户给了热点名称时不再查询 Android 热点和 wlan0 MAC（R2 `hotspot_plan` 的做法）。密码与生成的密码一样只在记录的 `secrets` 里，完成后抹掉。R2 的“其他”菜单直接运行 `desktop/installer.py`，会问这三项；经后端的路径（图形界面、`fusion_driver`）没有这些选项，后端忽略它们（`adapter.args_for` 固定 `apn=''`、`ssid=None`）。D14 让“其他”菜单也经引擎，引擎就要接受它们 | 2026-12-03 用户决定（引擎扩展）；Python 后端不改。对照工具让参考一侧发同样的请求，屏蔽设置文件的上传并去掉那两次查询，再单独核对 Go 推送的设置（`go.settings`），并检查密码不出现在输出和状态目录里（`go.secrets`） |
| D29 | 计划接受扩展包（`choices.extensions` 为文件列表，`choices.allow_unsigned_extensions` 只接受 `true`），在探测设备之前照 R2 `desktop/installer.py` 的做法导入：格式、完整性、来源（程序内置的签名者名单，D19）、与包里 OpenWrt 载荷的版本、架构和平台相符、同一 id 只导入一次、每个互斥组最多选一个。记录写 `extensions`（id、版本、清单 SHA-256、文件和它的 SHA-256）；执行时文件必须仍与记录相符，原样上传到暂存目录的 `extensions/`，连同 `extensions.sha256`，由 `android-image.sh`（TF 卡为 `configure.sh`）放进镜像的 `/etc/mu300/extensions/pending/`。命令行的 `--install` 也接受 `--extension`；问题一次问要装的 id（`FUSION_ANS_EXTENSIONS`），R2 交互时按扩展或互斥组逐个问。续装不接受 `--extension`，用记录里的文件，文件不在或已改变就停下（R2 的续装可以重新给 `--extension`）。R2 经后端的路径（图形界面、`fusion_driver`）没有这个选项，Python 后端忽略它 | 用户要求扩展包可在安装器里选择安装（2026-12-03）；D14 让“其他”菜单经引擎，引擎就要接受它。对照工具让参考一侧发同样的请求，Go 多出的上传由 `extra` 规则去掉，镜像里的扩展包单独核对（`image_extensions`） |
| D30 | 不读取命令行安装器（`desktop/installer.py`）在 `~/mu300-backups` 写下的续装记录，也没有 `--backup-dir` 选项；给出它是用法错误 | R2 没有正式分发，不需要从它的命令行安装器接着装（2026-12-04 用户决定）。这种记录只能用开始时的同一个包续装，有那个包就用它自带的入口 |
| D31 | 错误不再带 Python 的类名。具体位置：协议失败响应的 `error`、记录的 `error.message`、日志里的异常行、命令行 `done` 的 `message`，现在都只是说明文字。失败的种类另放在协议响应的 `code` 和命令行 `done` 的 `error_code` 里（`internal/fault` 的代码，如 `invalid`、`recovery_required`）。种类与 R2 的异常类一一对应，判断哪些错误可重试、算作连接问题等分支照旧 | Go 原生（2026-12-04 用户决定）。界面不解析错误文字；对照工具第一层只比请求成败和记录的错误代码，第二层的重录用 `golden_diff.py` 证明差异只是去掉了类名前缀、加上了代码字段 |
| D32 | 记录格式 2：`version` 为 2，格式 1（Python 后端写的记录）不再读取、导入或续装；去掉 `installer_environment` 字段。执行开始时也不再为它多保存一次，所以修订号比 R2 少一，诊断摘要也去掉 `current_installer`、`operation_installer` 两项 | Go 原生（2026-12-04 用户决定），R2 没有真实发布，不需要接着装它留下的记录。图形界面在 R3 也改用 Go 引擎（G7），没有两个后端共用记录的情况 |
| D33 | 一套 ADB 调用（G6c-1）。命令行安装器那一套（`desktop/installer.py` 的 `Android.call`）并入引擎的主客户端，设备收到的命令不变。具体变化：①安装器的 root 命令改用核实过的 su，以前固定写 `su -c`；②命令失败时，消息含 stderr 和 stdout，最多 4000 字节，设备脚本在 stdout 里给出的拒绝原因不会丢；③分块推送只有一份实现，超时照各流程原来的值；④九处重启请求共用一种判断，超时 15 秒：命令超时，或连接类错误且提示连接已断开，才算请求已发出；其他失败（如设备未授权）照失败处理，不再在部分流程里被当作已重启 | 两套调用的错误种类、超时和容错各不相同，同一种失败在不同流程里处理不一。以前设备未授权时，有的流程会一直等一次没发出去的重启 |
| D34 | 安装的设备会话不再重新探测设备（G6c-2）。命令行安装器建会话时会再列一遍设备，读 shell 用户、型号、平台和槽位，共五六条命令；现在直接用执行开始时探测并核对过的结果，只创建暂存目录。型号不符的核准照旧按记录核对 | 执行开始时刚探测并核对过序列号、CID、机型和槽位，第二次查询只是重复，而且用的 `su` 不一定是核实过的那个。对照工具用 `absent_run` 规则只去掉这一段连续命令，别处同样的命令照常比较 |
| D35 | 两段式安装只用一份记录（G6c-3）。不再把已校验的备份另拷一份到 `legacy-backups/<时间>-<CID>`（连同 `identity.json`、`SHA256SUMS`、`package-manifest.json`），安装前直接核对备份完整、存储未变，并从备份取分区表（在线缩容之后取缩容后的那份）。清除数据的两段式安装把准备信息存进主记录的 `prepared` 字段，取代单独的 `transaction.json` 和记录里的 `legacy`、`legacy_phase`：令牌、存储身份、目标大小、包和设备身份；它不出现在公开快照里。导入记录也不再找、不再重写那份文件 | 一次操作不该有两份记录和两份备份。命令行安装器需要单独的续装文件，引擎有自己的记录，第二份文件只会和主记录不一致。设备上的命令不变 |
| D36 | 选择（`choices`）有类型（G6c-4）。计划请求的 `choices` 只接受这些键：`method`、`size_gib`、`wipe`、`grow`、`shrink_strategy`、`repair_boot`、`host`、`hotspot_ssid`、`apn`、`extensions`、`allow_unsigned_extensions`。文字项必须是文本，开关必须是 `true` 或 `false`，`size_gib` 必须是有限的正数；不认识的键（例如 `reset_android`）和类型不对的值整体拒绝，而且在探测设备之前拒绝。原来 `size_gib` 不是正数时，引擎先探测设备再报“容量必须为正数”。记录照旧写用户给的值；没选的文字项和关掉的开关不写，`grow` 关掉时写 `false`。`grow` 的值不再原样抄进计划，计划里是布尔值 | Python 后端把 `choices` 原样存进记录，哪个键都收，类型也不查；引擎再按 Python 的真值判断去读，未知或写错的键会被悄悄忽略。原生实现直接拒绝。对照工具：`plan-size-zero`、`plan-size-text` 两个场景用带 `from` 的 `absent` 规则去掉计划自己的探测，选包时的列设备和型号读取照常比较 |
| D37 | 包身份有类型（G6c-4）。`package` 命令的结果和记录里的 `package` 只有这些键：`adapter`、`profile`、`layout`、`kernel`、`name`、`path`、`payloads`（文件名到 SHA-256）、`protocol`、`boot_payload`（通用启动载荷，只有格式 3 的包有）、`release_version`，以及通用包产品的 `selection_serial` 和 `signer`。未签名的通用包不再写 `"signer": null`，直接不写这个键；读旧记录时 `null` 当作没有。清单的 `kernel` 必须是文本，`release.json` 的 `image_version` 必须是文本，否则校验失败。记录里的 `package` 有未知键或类型不对时，整条记录按损坏处理。设备上的命令不变 | 原来包身份是无类型的字典，四种形状并存；`signer` 的 `null` 和不写对命令行和界面没有区别（命令行事件里照旧是 `null`）。对照工具：第二层只放行 `signer` 这一个字段的消失 |
| D38 | 计划有类型（G6c-4）。卸载计划不再写 `source_transaction`：Go 引擎的卸载只按设备上的证据规划，这个键一直是 `null`（Python 用它指向原安装记录）。读记录时带这个键的计划按损坏处理；其余键照旧，只在用到时写（例如移除计划的 `reclaimed_bytes`、`released_unallocated_bytes` 为 0 也写，TF 计划写 `target_identity`）。没有计划的记录（命令行备份）写 `{}`，不能执行 | 一个永远是 `null` 的字段只是 Python 的遗留。对照工具：第二层只放行这一个键的消失 |
| D39 | 卸载、扩容的状态归组并有类型（G6c-4）。原来散在记录顶层的 `uninstall_*`、`expand_*` 键移进 `uninstall`、`expand` 对象，去掉前缀：例如 `uninstall_armed` 成为 `uninstall.armed`，`expand_reset_offer` 成为 `expand.reset_offer`。Android 挂载前扩容的四个键合成一个 `android_growth` 对象（`container`、`source_sha256`、`sha256`，扩容另有 `restored`），有这个对象就表示已经挂上维护启动，不再写 `android_growth_attempted`。值为假的进度标记不写（原来卸载完成时写 `uninstall_growth_pending: false`）。`uninstall`、`expand`、`online_shrink` 不再写各自的 `version`：卸载原来用 3、4 区分分区和上游裸区域，现在看 `root_layout` 是否存在。因此去掉两处只为旧版本存在的判断：`uninstall.version` 为 1 时要求重新生成计划，以及“只继续第 3、4 版卸载记录”的版本检查（E5 的卸载记录照旧拒绝，文字改为“Go 引擎只继续 MU300 卸载记录”）。读记录时，这三个对象里有未知键或类型不对，整条记录按损坏处理，所以带旧散键或 `version` 的记录不能读。设备上的命令不变 | 散键是 Python 后端逐个追加的结果，同一流程的状态分在十几个顶层键里，还要靠前缀拼出键名（`op+"_android_growth_sha256"`）；嵌套的格式版本在记录有了整体的格式 2 之后不再有用。对照工具：第二层按 D39 改写旧的 Go 基线（散键移入对象、去掉 `version` 和为假的标记）后，与重录的基线逐条相同，不另放行任何路径；`reference.py` 从 `expand.reset_offer` 读取扩容重置的确认码，也兼容 Python 的写法 |
| D40 | 记录的其余字段有类型，`Data` 去掉（G6c-4）。剩下的 13 个键：`prepared`、`hotspot`、`secrets`、`model_override`、`data_directory`、`extensions`、`generic_device`、`backup_staging`、`openwrt_confirmed`、`adb_reboot_requested`、`capacity_check`、`android_capacity_check`、`transport_history`，改成 `txn.Record` 上有类型的字段（见 6.1），键名和内容不变，只在有内容时写。看得到的变化有四处：（1）`adb_reboot_requested` 只在为真时写，ADB 重启请求失败后去掉这个键，原来写 `false`；（2）卸载、扩容的记录不再有 `secrets`，原来规划时也给它们生成一个随机热点密码，而这两种操作不装热点，从不使用它，完成时也不抹掉；（3）记录里有不认识的顶层键时整条记录按损坏处理，原来这样的键放进 `Data` 原样写回；（4）`prepared` 损坏（类型不对或有未知键）在读记录时就按损坏处理，原来记录能读，执行时才报“记录中的准备信息已损坏”。设备上的命令和推送的内容不变；容量检查的日志行照旧按原来的键序写出 | `Data` 是 G6b-2 为逐步加类型留的过渡，G6c-4 全部改完后不再需要；所有键都有类型，读写只有一处定义，`Truthy` 这类按 Python 真值读 map 的写法随之去掉（G6c-4.5 清理剩下的辅助函数）。卸载、扩容的随机密码是从 Python 后端照搬的，只会让记录多存一个秘密。对照工具：第二层按 D40 改写旧的 Go 基线（去掉为假的 `adb_reboot_requested`、卸载和扩容记录的 `secrets`）后，与重录的基线逐条相同，不另放行任何路径 |
| D41 | 去掉 Python 式的辅助函数（G6c-4.5）。（1）`Truthy`（Python 的真值判断）、`sameJSON`、`same`/`normalize`、`mapOf`、把未定类型的值转成整数的五种写法（`planInt`、`intField`、`intValue`、`intOf`、`number`）和两份 `floorDiv`（Python 的 `//`）去掉：有类型的字段直接读，仍在有序表（omap）里的值用 `omap.Map.Int`、`String` 读，比较时按键的类型比。（2）设备命令输出的整数统一由 `decimal.Int` 读：去掉首尾空白后必须是十进制整数，可带正负号。原来 4 个 `pyInt`/`parseInt` 函数和 17 处内联的 Python `int()` 仿写合为这一处。读不出时的错误文字从 Python 的 `invalid literal for int() with base 10: '…'` 改为 `Not a whole number / 不是整数: "…"`，也不再接受数字间的下划线（`1_000`）。（3）SSH 更新状态的 `time` 只接受整数秒，不再按 Python `int()` 接受小数、布尔值或数字字符串。（4）`resume`、`retry` 的 `serial` 参数不是字符串时一律拒绝；原来按 Python 真值，`0`、`false` 被忽略，其他值才被拒绝。（5）在线缩容的分配（`plan.Allocation`）先检查界限再按整段计算块数，不用向下取整的除法；`section_blocks` 为 0 时报空间不足，原来会除以零。设备上的命令不变 | 这些函数是为了在无类型的 map 上模仿 Python 语义；记录和设备有了类型以后，多数调用的参数本来就是布尔值、整数或字符串，真值判断和整数转换只是掩盖了类型。`floorDiv` 处的被除数大多不会为负；可能为负的两处，结果与原公式相同：`plan.Allocation` 有单元测试，在覆盖各界限、包括负操作数的一组输入上与原公式逐个比较；`shrinkMax` 只和不小于 0 的 `freeMax` 取较大值。设备只会输出整数秒和不带下划线的十进制数（`date +%s`、`blockdev`、`stat`、`cat …/size`），收紧只影响异常输出。剩下的有序表、`pystr`、`pyjson` 在 G6d 去掉；启动编解码器里的十六进制 `int()` 仿写也留到 G6d，随编解码器向量一起改。向量：`generate.py` 把 Python 自身的 `int()` 报错文字标为不逐字比较，与其他来自模块之外的报错一样，存储向量里只有两处 `exact` 改为 false。对照：两层 128 个场景全部相同，不重录 |
| D42 | 命令行直接调用服务层（G6c-5）。命令行不再在进程内把请求编成协议 JSON 发给自己、再把结果解回 map：选择安装包、探测、列设备、无线 ADB、计划、开始或继续、取消、确认 OpenWrt 启动、请求重启，都直接调用服务层的有类型操作（`service.Plan`、`service.Run` 等，见第 5 节开头），读到的是有类型的记录、计划和设备。协议 1 的命令改为这些操作的薄适配层：参数检查的顺序、错误文字和结果的 JSON 都不变（`confirmation_required` 的回答由 `service.Confirmation` 按原来的键和键序写出）。看得到的变化：（1）型号不符时命令行的警告改为一句可读的话（设备的型号、主板、平台和安装包对应的机型），原来打印的是 Go map 的文字；（2）`Plan`、`Run` 在有操作运行时拒绝，与协议原来对这些命令的限制相同，现在直接调用也受这个限制。命令行的选择不再经过 `txn.ParseChoices`，改由 `Choices.Check` 检查容量和扩展包文件（与 `ParseChoices` 共用同一检查），容量按 JSON 的写法记入（`txn.SizeChoice`）。设备上的命令不变 | 命令行在进程内对自己说 JSON 是从 Python 版照搬的结构，每次调用都要编码、解码，再在 map 上按字符串取字段；图形界面（G7）也要在进程内调用引擎，需要同一套有类型的接口。协议保留给对照工具和自动化。事务事件仍是记录的公开快照（6.5），命令行照旧按快照显示进度。对照：两层 128 个场景全部相同，不重录；命令行没有型号不符的场景，这句警告的新文字没有对照覆盖 |
| D43 | 去掉 `pystr`（G6d-1）。（1）设备命令的引号改由 `sh.Quote` 加，规则不变（只含安全字符的词不加引号，其余用单引号），设备收到的命令逐字节不变；原生写入进程检查用的 pgrep 模式也照原样转义（`pgrepLiteral`）。（2）读设备输出改用 Go 的规则：去首尾空白用 `strings.TrimSpace`，分词用 `strings.Fields`，分行用 `sh.Lines`（在换行符处分开，去掉行尾的回车）。与 Python 的差别：U+001C 到 U+001F 不再算空白或换行，单独的回车、垂直制表、换页、U+0085、U+2028、U+2029 也不再分行。（3）文件不存在的报错从 Python 的 `[Errno 2] No such file or directory: '…'` 改为 `File not found / 文件不存在: …`；`Not a Fusion release version`、`Not a Fusion build version` 的引号改用 Go 的写法。（4）`pystr` 只剩 `Repr`，留给扩展包和组包里还要和 Python 向量逐字比较的报错，在 G6d-4、G6d-5 随向量一起去掉 | 设备输出里不会出现这些控制字符；Linux 内核分命令行也只认空格、制表、换行、垂直制表、换页和回车，Python 把 U+001C 到 U+001F 当空白，反而和设备看到的不一样。向量：机型识别有 696/2496、232/832 个向量只因这些字符的 Python 规则存在（组合表里含这类字符的行），测试里跳过，其余照旧与 Python 比较；启动镜像检查的 “file separator splits” 向量改为只要求仍被拒绝。对照：第一层不变；第二层只有 `record-diagnostics-delete` 的一条报错文字变了，按新文字改写旧基线后与重录的基线逐条相同（反例 1 处） |
| D44 | 哈希和比较改用引擎自己的规范 JSON（G6d-2）。`canon.JSON`：各层的键按字节排序，不加空格，数字照原文，不为 HTML 转义。用到的地方：（1）两段式安装的包摘要 `prepared.payload_identity`，输入都是 ASCII，与原来逐字节相同，记录里的值不变；（2）型号不符确认的指纹（`model_token`、记录的 `model_override.fingerprint`），原来按 Python 带空格的 `json.dumps` 计算，值变了，旧版做的计划续装时要重新确认；（3）卸载、扩容清空数据确认所绑定的证据指纹，只在内存里；（4）卸载时现场安装证明和 Android 扩容证据与记录的比较，数字按原文比较，不再先转成浮点数。另外，修复工具清单（`repair/manifest.json`）按顺序读成有类型的列表（`boot.RepairTools`），工具重复列出或校验和不是文本都按清单无效拒绝（原来照 Python 取最后一个值，或到校验时才失败）；`native-before.json` 用 `omap` 的有序解码读取。`pyjson` 只剩组包目录和扩展包清单要用的部分，随 G6d-4、G6d-5 的向量一起去掉 | 这些哈希只在 Go 引擎内部生成和核对，格式由 Go 定义即可；R2 没有分发，没有要兼容的旧 token。对照：没有场景走到型号不符；两层 128 个场景全部相同，不重录 |
| D45 | Android 数据卷和在线缩容资格有类型（G6d-3a，去掉 `omap` 的第一步）。`txn.Volume`（`source`、`mapped_bytes`、`filesystem_bytes`、`filesystem`、`uuid`、`mapping_overhead`）和原厂挂载前扩容证据 `txn.GrowthProof` 取代 `removal.Volume`、`plan.AndroidVolume` 返回的有序表；记录里的 `uninstall.volume`、`current_volume`、`expand.volume` 严格读取。设备的 `online_shrink` 改为 `txn.OnlineEligibility`，`plan.Superblocks` 返回 F2FS 几何，`plan.Allocation` 返回缩容目标。等待阶段的详情、`records` 的条目、诊断头和确认回答的 JSON 改用结构体或普通的 map。看得到的变化：读不出 Android 数据时，卸载计划原来写不完整的 `volume`（`filesystem` 为 `unknown`，`mapping_overhead`、`filesystem_bytes` 为 0），扩容写空对象；现在六个键都写，缺的为空或 0，引擎读到的值相同 | 数据卷和在线缩容资格的键是固定的；两者必须一起改，因为资格里包着数据卷，在线缩容又把它当有序表读回来。对照：重录后 128 个场景的基线都没有变化，两层全部相同；没有场景走到读不出 Android 数据的情况，六个键都写由 `txn` 的单元测试覆盖 |
| D46 | 扩容空间和启动检查有类型（G6d-3b）。`txn.Space`（磁盘、userdata、未分配和可回收的字节数，空隙列表 `txn.SpaceGap`，userdata 节点和存储类型）取代 `evidence.DescribeSpace`、`InspectSpace` 返回的有序表，设备和扩容计划里的 `space` 严格读取；临时启动计划的 `boot_check` 改为 `txn.BootCheck`，U30 Pro / F50 Pro 原生容器的摘要用 `txn.NativeBoot`。键和值都不变 | 两者的键是固定的。对照：两层 128 个场景全部相同，不重录 |
| D47 | 安装证据有类型（G6d-3c）。`txn.InstallationProof` 取代 `evidence.Installation` 的 `Inspect` 返回的有序表：Linux 启动镜像头和 ramdisk 的摘要、根文件系统超级块的摘要、标记文件（路径到 SHA-256），以及可选的维护启动、上游系统和上游区域头。卸载记录的 `installation_evidence` 严格读取，卸载执行按有类型的字段检查。标记文件只按集合检查、用规范 JSON 比较，改为普通的 map，写出时键按字母排序。键和值都不变 | 证据的键是固定的。对照：两层 128 个场景全部相同，不重录（第二层按解析后的 JSON 比较，不比键序） |
| D48 | 原生启动的收据有类型（G6d-3d）。原生写入的 `native-before.json` 改为 `NativeRecord`（设备和槽位、备份和计划容器的摘要、规范启动镜像、写入进度和写入进程），`checksums.json` 是摘要的 map，两者严格读取；原生恢复的 `restore.json` 改为有类型的结构；`NativeImages` 返回有序列表，设备收到容器的顺序和 `native-SHA256SUMS` 的内容不变。去掉 `pythonIndent`、`dumpIndent`、`pyWriteText`、`replaceText`、`loadOrdered`，由 `writeReceipt` 写出同样的缩进 JSON（结尾换行，原来经 `.new` 替换的照旧）、`readReceipt` 读取。看得到的变化：Windows 上换行改为 LF（原来照 Python 的 `write_text` 写 CRLF），这些文件只有引擎自己读 | 文件的键、值和格式不变，对照工具比较的解析内容和文件大小都不变。对照：两层 128 个场景全部相同，不重录 |
| D49 | 存储清单有类型，去掉 `omap`（G6d-3e）。`storage.Inventory` 把清单脚本的 `KEY=VALUE` 行存为文本，几何（START、SIZE、DISK_SIZE、FREE、SECTOR_SIZE，探测补上的 ROOT_START、ROOT_SIZE）存为整数，键保持第一次设置的顺序（脚本的顺序，然后是解析和探测补上的键）；写出时按这个顺序，读回时保留 JSON 对象里的顺序，只接受文本和整数，`null`、小数、布尔、数组和对象都拒绝。`txn.Device` 由一张字段表按探测阶段写出，读取按键名严格进行（除 `tf` 外 `null` 一律拒绝）；准备记录的 `storage` 是清单的副本。`omap` 包删除，引擎里不再有有序 map | 键序必须不变：主备份的 `checksums.json` 记着 `identity.json` 的 SHA-256，`identity.json` 里清单的键序一变，记下的摘要就变，第一层会报不同（试过按字母排序，第一层多个场景不同，已放弃）。对照：两层 128 个场景全部相同，不重录 |
| D50 | 扩展包读取改为 Go 自己的严格规则（G6d-4），不再仿 Python 的 zipfile、`json` 和 `repr`。压缩包按设备上 `mu300-ext` 的检查来读，两边不同时取更严的：结束记录在文件末尾，不分卷，不用 ZIP64，中央目录紧挨结束记录且没有多余字节，本地文件头重复同一个名字，存储方式的成员两个大小一致，成员数据不重叠；成员名只收可打印 ASCII（不再按 CP437 解码，也不在 NUL 处截断）；成员数据由 `archive/zip` 解压，CRC 或大小不符报“无法从扩展包解出”。清单里同一对象有重复的键就拒绝；清单字段的空白照 `extension.py` 把 U+001C–U+001F 也算进去。报错里的成员名用 Go 的引号写法，清单里的值用 JSON 写法（`true`、`null`、`"1"`、`[1,"a",null]`）。所有拒绝都是带代码的扩展包错误，原来 zipfile 和编解码器抛出的另一类错误不再有。检查顺序照 `mu300-ext`：每个 APK 先查在不在、大小对不对，再算摘要。`internal/extension/testdata/vectors.json` 改为这个 Go 包自己的黄金文件（`go test -run TestUpdate -update` 重写），`vectors/generate.py` 不再生成和核对它；新增 15 个向量覆盖新规则 | 安装器收下、放进镜像的包，设备上 `mu300-ext` 和整包更新时 `fusion-update` 用的 `extension.py` 也都要收：已核对黄金文件里 Go 收下的 10 个包 `extension.py` 都收（`mu300-ext` 没有实跑，靠它的检查都包含在这里）。旧的 103 个读取向量里 32 个结果变了，都在声明范围内：22 处引号和值的写法，5 处原来就不比较的报错文字，5 处行为（CP437 名字、NUL 截断的名字、带 UTF-8 标志的无效名字、本地头名字不符、重复的 `id` 键），由检查脚本逐条核对、范围外 0 处（反例 1 处）。没有删掉向量：原来只为 zipfile 怪癖而设的几个，现在测的是新的拒绝规则。对照：两层 128 个场景全部相同，不重录 |
| D51 | 组包清单（`fusion-bundle.json`）改为 Go 自己的严格读取，删除 `pystr` 和 `pyjson`（G6d-5a）。清单用新包 `strictjson` 解码（扩展清单也改用它）：合法 UTF-8、只有一个值、同一对象里的键不能重复（原来取最后一个值）。格式号、各个大小和文件权限必须是整数（原来照 Python 的相等比较，`2.0` 和 `420.0` 也收）。三个产品按 `mu300`、`u30pro`、`f50pro` 的固定顺序检查，报第一个有问题的（原来按清单里的出现顺序）。不安全路径的报错里，路径值用 JSON 写法（`"a/../b"`、`null`、`123`）；原来 Python 从别处抛出的类型错误，改为本来的拒绝文字（比如 “Invalid Fusion bundle identity”、“invalid root filesystem segments”）。产品身份（缓存目录名）定义为 `{files, rootfs}` 的规范 ASCII JSON 的 SHA-256：新增 `canon.ASCII`，在 `canon.JSON` 的基础上把 U+007E 以上的字符都写成转义；身份值和原来完全一样。`internal/bundle/testdata/vectors.json` 改为这个 Go 包自己的黄金文件（`go test -run TestUpdate -update` 重写），`vectors/generate.py` 不再生成和核对它，合成组包 `testdata/bundle/` 作为固定输入保留 | 发布工具用 `installer/backend/fusion_components.py` 写清单，它读得比这里宽，这里收下的清单它都收。91 个清单向量里 38 个结果变了，都在声明范围内：25 处路径的写法，8 处 Python 异常换成本来的拒绝文字，5 处行为（`format: 2.0`、`mode: 420.0`、两处重复的键、有两个产品出错时先报哪个）；所有收下的清单身份值不变，三个产品组合出的文件不变。检查脚本逐条核对，范围外 0 处（反例 1 处）。对照：两层 128 个场景全部相同，不重录 |
| D52 | 删掉只会报错的安装方式和 R2 变量的特判（G6e-1）。计划和探测不再认 `image`（userdata 镜像，D8 已去掉）和 `update`（R2 Python 后端的“更新”安装方式）：原来两者只给出各自的拒绝说明，现在和其他未知方式一样报 “Unknown installation method” / “不支持的 Android 安装方式”；执行、续装、手动重启和完成判断里为它们留的分支（从不写入的 `update-commit`、恒不成立的非 `mu300` 适配器）一并删除，`planTarget` 只核对组包选定的设备。答案文件里的 `MU300_ANS_*` 不再单独提示“用了 R2 的变量”，按未知变量报用法错误（仍不接受，D17 不变）。命令行的 `--update`（经 SSH 升级）与此无关，不变 | 没有场景用这两种方式或 `MU300_ANS_*`。对照：两层 128 个场景全部相同，不重录 |
| D53 | 装进未分配空间的根写入记完成后中断，续装接着做（G6e-2，改掉 R2 的怪行为）。R2 续装时先重新计算计划，发现刚写的 `mu300root` 就以“已存在内置分区，请选择更新或重装”失败。现在根写入（`root-free-write`）一旦在写入台账里有记录，就不再重新计算计划：记完成而且没有别的写入停在中途时，核对读回的分区表正是电脑上备份的分区表加上计划位置和大小的 `mu300root`（`gpt.RootAdded`，用读回条目自己的 GUID 重算后逐字节比较；根分区内容在记完成之前已由设备侧核对），重新放置辅助脚本，再设置启动（启动镜像和 misc），之后照常等 OpenWrt；写入标为开始而没有记完成的（根写入或启动写入），按台账拒绝续装（recovery_required，不可重试，要导出备份恢复）。为此 `legacyGPT` 读分区表的部分抽成 `readTables`（设备命令不变），`freeWrite` 写完之后的启动设置抽成 `freeBoot`，`gpt.Part` 记下条目的 GUID（不写进记录） | 对照工具新增 `continues` 规则：参照停在中途、Go 引擎接着做的场景，参照的设备观察必须是 Go 运行最前面的那些、逐条相同，其后多出的设备观察交给第二层；规则里写明替换的结论（状态、阶段、错误代码、能否重试）和分区摘要，其余照常比较。三个场景登记 D53：`crash-gap-write-done` 现在完成（boot_b、misc 是装好的启动设置；boot_b 解出的启动内容与不中断的 `install-gap` 的 Python 基线相同），`crash-gap-write-end`、`crash-gap-boot-end` 改为 recovery_required。这三个场景的第二层重录：旧 Go 基线的设备观察是新基线的前缀，其余变化只在结论、记录、日志和分区摘要；其他场景不变。两次运行的输出逐字节相同。两层 128 个场景全部相同 |
| D54 | `--size` 对 `--install` 和 `--part` 一样（G6e-4）：给了就用，没给就提问 `FUSION_ANS_SIZE_GIB`（默认 4）。原来 `--install` 不提问、直接用 4，`--part` 才问。两处共用 `driver.size` | 三个 `--install` 场景补上这一问的回答（交互模式多一个空回答，答案模式加 `FUSION_ANS_SIZE_GIB=4`），设备观察不变。第二层重录两个场景：`cli-install-declined` 多一行提问，`cli-install-gap` 多一个提问事件和它在 stderr 的回显；`cli-install-extension-unsigned` 在提问之前就因未签名的扩展包停下，不变。范围检查只放行这两个场景里的这一问，范围外 0 处（不放行时 3 处）。两层 128 个场景全部相同 |
| D55 | 引擎该发的重启在中断里丢了，续装由引擎自己补发（G6e-3，改掉 R2 的怪行为）。卸载：已准备好（`uninstall-arm` 记完成）而设备还在准备时的那次启动里，R2 一直等用户手动重启；现在引擎自己请求重启一次（这个进程已经请求过的不再重复），之后设备仍在那次启动里连续 10 次，才改为等用户手动重启。临时启动：`misc-trial` 记完成后续装时，先探测记录的设备，它还在 Android、身份相同、启动 ID 与记录的相同（从未重启过），引擎就自己请求重启；在 OpenWrt、正在重启或已换过一次启动的，只等待。临时启动等 OpenWrt 时也接受“重启设备”（`reboot_device`），安装仍只在等用户手动重启时接受 | 对照工具：场景的 `go.requests` 可以给 Go 引擎另一份请求，这两个场景里去掉夹具的手动重启；差异表新增 `extra_run`（参照没有的一段连续观察，只在紧挨 `followed_by` 那一行之前去掉一次）。`crash-uninstall-arm-done` 设备观察完全相同（引擎的重启与夹具的重启是同一个观察），结论里等待从 waiting_user 变成 waiting_device；`crash-boot-trial-done` 只在重启前多出 17 条只读探测，其余相同。第二层重录这两个场景，范围检查只放行这些探测、两条“正在请求重启”的日志、等待状态及其 STAGE 日志、一次快照的连接状态，范围外 0 处（不放行时 22 处）。`canRebootDevice` 有单元测试。两层 128 个场景全部相同 |
| D56 | 包的检查和身份不再依赖主机侧 Python 安装器（G6e-5）。`pkg.Locate` 只认 `desktop/manifest.json`（或 E5 的 `files/device-profile.json`），只有 `OpenWrt-Installer.py` 的目录不算安装包，找不到时的说明不再提它；`pkg.Inspect` 不再要求 `OpenWrt-Installer.py`。包身份（记录和协议回答里的 `payloads`）只留设备和 OpenWrt 用到的文件：通用包格式 3 仍要求、仍计入设备上 `fusion-update` 运行的 `desktop/boot-payload.py`、`desktop/boot-runtime.py`，不再要求也不计入主机侧的 `desktop/model-compat.py`、`desktop/device-payload.py`；U30 Pro / F50 Pro 不再要求、不计入主机侧原生适配 `desktop/native_u30pro.py`（Go 引擎自带原生支持）。这些文件仍在包的校验清单里时照样逐个核对摘要 | 设备观察不变。第二层全部重录：101 个基线变化，全都是包信息里少了这三个文件的条目（记录、事件、协议回答、命令行 JSON、导出包里的记录），没有新增或减少的观察；范围检查只放行 `payloads` 下这三个键，范围外 0 处（换成放行 `boot-runtime.py` 时 820 处）。`pkg.Locate` 有单元测试。两层 128 个场景全部相同 |
| D57 | 产品不再带主机侧 Python 安装器（G6f）。`desktop/package.py` 不再放根目录的 `OpenWrt-Installer.py`、`launchers/`、`tools/legacy/installer.exe`，`desktop/` 里不再放 `installer.py`、`binary_io.py`、`boot_control.py`、`update_control.py`、`local-update.sh`、`mu300-update-library.sh`、`windows_mtp.py`、`storage.py`、`gpt.py`、`extension.py`、`fusion_signature.py`、`fusion-signers`、`model-compat.py`、`device-payload.py`、`native_u30pro.py`。留下 Go 安装器在 Android 上运行的脚本（`android-*.sh`、`configure.sh`、`storage-lib.sh`、`bootchain.sh`、`android-bootchain.sh`、`files/boot/`）和设备上 `fusion-update` 从新版本里载入的模块（`boot_image.py`、`boot-runtime.py`、`boot-payload.py`）。清单的 `source` 只记 `boot_image.py`。便携检查改为：`build-release.py` 要求产品有 `desktop/release.json`，还带着 Python 安装器（`OpenWrt-Installer.py`、`desktop/installer.py`、`launchers/`）的拒绝；`fusion-bundle.py` 只要求 `desktop/release.json`（对照组包还要带 Python 安装器）。Pro 打包用来自检的 Python 后端 `inspect_package` 不再要求 `native_u30pro.py`、`model-compat.py`、`device-payload.py` 和 `OpenWrt-Installer.py`；这些文件在时照旧按原来的顺序计入，所以对旧布局的包结果不变。对照工具：Python 参考实现要从产品里的 `OpenWrt-Installer.py` 运行，`make_bundle.py` 因此改用冻结的 G6f 之前的打包程序 `installer/conformance/r2_package.py` 组对照组包，G5 删参考实现时一起删 | 从这一步到 G4 之间，通用便携包顶层的 Python 入口（`Fusion-Install.py`）起不了各产品的安装器（产品里已经没有）；这期间的构建只用于验证，不发布，G4 换成 Go 程序。产品里的 `START-HERE.md`、`docs/DESKTOP-INSTALL.md` 仍是旧说明，G4 重写。非便携（原生图形界面）版本这期间不构建，由 G7 的 Go 图形界面取代。测试：产品组装、组包、发布检查的测试改为新内容（75 个通过），后端 526 个测试通过；新组的对照组包上 Go 引擎和 Python 参考各自 128 个场景与基线相同。构建：在构建机上分别构建 G6f 之前（`d9d732ab`）和之后（`93d24608`）的便携通用包并逐个产品比较：三款产品都只少了上面这些主机侧文件，没有新增；根文件系统成员一个不差，变化只在身份文件 `etc/mu300/image-version`、`etc/mu300/release.json`（MU300 另有构建日志 `tmp/log/apk.log`）；MU300 的启动载荷里 ramdisk 和 210 个内核模块相同，内核只差构建记号（构建序号、构建时间和随之变化的 build-id：每次 `--compile-only` 都重新链接内核）；Pro 两款的载荷除身份外相同。第一次 G6f 构建停在 Pro 打包的自检（`inspect_package` 还要求 `native_u30pro.py`），修正后清掉保留的 Pro 打包目录再构建 |
| D58 | 卸载的安装证明按来源分类并列出系统（G9b-1，INSTALLER-MIGRATION 7.6）。另一槽 Linux 启动的 ramdisk 有 `etc/mu300-desktop-root-mode` 的是本项目的安装（`source: fusion`），按桌面规则核对；没有根模式、有 `etc/misc-bc-slot-a.bin` 或 `-b.bin`、init 同时有 `is_mu300root()` 和 `find_root_offset()` 的是上游的（`source: upstream`）。R2 只看 init 里这两个函数，本项目自己的实机启动镜像也带着它们，于是被当作上游证明（6.3 的发现）；现在它们按桌面规则核对，读 `openwrt/etc/mu300/desktop-mode`，不再去找上游裸区域。证明记录升为版本 2，加 `source` 和 `systems`：容器根本身和根下每个目录（`lost+found` 除外）里有 `etc/os-release`（符号链接只在该目录内解析）或 `etc/openwrt_release` 的，记下目录、名称、ID、版本、所读文件和它的 SHA-256；启动的系统必须在其中。上游的启动选择可以是 `ubuntu`（B5）。清单里有 OpenWrt 以外的系统时，计划先回答 `erase_systems` 确认（列出全部系统，协议参数 `systems_token`，命令行 `FUSION_ANS_ERASE_SYSTEMS` 要输入 `ERASE`，图形界面要输入 `ERASE`），令牌绑定设备、两份 GPT 和安装证明；记录写 `systems_erase_authorized`，运行前复核没有它就拒绝。三个确认的顺序：系统的 `ERASE` 在清 Android 数据的 `ERASE` 之前问 | R2 会不说明就把 Ubuntu 和 OpenWrt 一起删掉（B6），也拒绝启动 Ubuntu 的上游安装（B5）。对照：已有的卸载场景第一层不变（系统清单只用证明已经读过的块），第二层只有证明的 `version`、`source`、`systems` 变化，按 golden_diff 限定范围重录；新场景 `plan-uninstall-upstream` 两侧比较，另有 3 个 Go 专有场景（`go_only`）。真实设备上多出的读取只有 `os-release` 的符号链接和其他系统目录 |
| D59 | 卸载认第三方安装（G9b-2，INSTALLER-MIGRATION 7.6）。GPT 里没有 `mu300root`/`e5root` 时，探测在两个上游起点（GPT 空隙内）找任何标签的 ext4，再读起点在 userdata 之后的每个 GPT 条目的超级块；多于一个候选就拒绝。标签为空、等于或只是以 `mu300root`、`mu300sd`、`e5root` 开头的拒绝。另一槽 boot 既不是本项目的也不是上游的时按第三方证明：共用的 boot 检查之外，生效的 init 是脚本且出现容器标签；容器范围等于文件系统；每个系统都有 `etc/os-release`；证明 `source: third-party`，记下标签和隐藏目录。U30 Pro / F50 Pro 上的第三方安装拒绝。计划先问 `migrate_third_party`（显示位置、标签、偏移、大小和系统，输入 `MIGRATE`；协议 `migrate_token`，命令行 `FUSION_ANS_MIGRATE`，图形界面输入框），再问系统的 `ERASE`、清 Android 的 `ERASE`；记录写 `migrate_authorized`，第三方分区另写 `root_name`。执行沿用现有卸载事务 | R2 只认标签恰为 `mu300root` 的上游区域，第三方安装（例如 OpenF50）一概报“没有安装”。对照：已有场景第一层不变（候选查找在没有 GPT 根时读的块与原来找上游区域相同；标准布局 userdata 之后没有条目），第二层不变；新增 7 个 Go 专有场景（`go_only`，D59）：裸区域和 GPT 条目的计划、MIGRATE 后再 ERASE、两次完整的命令行卸载、三种拒绝（前缀标签、boot 没有引用标签、两个候选） |
| D60 | 迁移的说不清情况与安装前保护（G9b-3，INSTALLER-MIGRATION 7.5、7.6）。不能迁移的拒绝都附下一步（用它自己的卸载工具或恢复原厂，再装 Fusion）。上游和第三方的卸载在计划时和运行前比较两槽 `trustos`、`vbmeta` 的 SHA-256，不同就拒绝；逻辑块不是 512 字节时裸区域和第三方容器在探测时拒绝；卸载找不到容器时读另一槽 boot 的命令行，有 `loglevel=5` 就说明根可能在内存或原厂分区里。新的内置和 TF 安装在备份之后、写入之前检查备份的另一槽 boot，是别的 Linux 系统（init 是脚本、没有本项目的根模式）就停下，提醒先卸载或迁移 | R2 不比较启动链，找不到容器时只说没有安装，安装时直接覆盖另一槽的 Linux 启动镜像，让那套系统无法启动、空间也无法再证明。对照：`plan-uninstall-upstream` 多一条 `sha256sum`、`plan-uninstall-not-installed` 多一条读命令行，各登记一条 `extra`；其余共用场景两层不变（安装保护用的是备份已读的字节）。假设备加 `bootchain_synced`，上游和第三方场景用它；新增 3 个 Go 专有场景：启动链不同、只有 Linux 启动、安装前遇到别的 Linux 启动 |
| D61 | 安装器认出 M3 Pro（2026-12-06）。`u30pro` 产品上 Android 型号为 `MU5358E` 时写机型标记 `device-model=m3pro`，主机名和默认热点名为 `M3Pro`（原来当作 U30 Pro）。M3 Pro 没有屏幕，系统据此不启动屏幕程序，按键由公共按键服务按 U30 Pro 的键码处理（`platforms/ums9632/docs/M3PRO-NO-SCREEN-20261206.zh-CN.md`） | R2 没有这条，M3 Pro 显示为 U30Pro，屏幕程序照 U30 Pro 的面板运行。对照场景没有 M3 Pro，两层不受影响；由 `TestHotspotModel` 和 Pro 的离线测试覆盖，未经实机验证 |
| D62 | 上游复查后的两种迁移情况（G9b-4，INSTALLER-MIGRATION 7.6）。上游裸区域在计算起点、文件系统盖住旧固定偏移时，旧固定偏移处的 ext4 头是这个文件系统的数据，不算第二个候选，扇区记进证明的 `leftover_header`；反方向和第三方不放宽。两个上游起点开头是 `MU300-PREPARED-V1 `（上游腾空间没做完）时，卸载整次拒绝，提示先用上游安装器续装或放弃 | R2 会把残留头当成第二个上游系统而拒绝，也不认识上游的腾空间标记（会报没有安装，或落到残留头上）。对照：新增两侧比较的 `plan-uninstall-upstream-region`（上游裸区域，多一条 D60 的 `sha256sum`），以及 2 个 Go 专有场景（残留头、腾空间标记）；其余场景两层不变 |
| D63 | 卸载清理旧安装器在 Android 上的残留（G9c-1，INSTALLER-MIGRATION 7.4、7.6）。计划时只读列出实际存在的确切项写进计划的 `leftovers`（Magisk 模块 `mu300_linux_switch`、`mu300_linux_tf_deploy`、`openf50_linux_switch`，上游和 OpenF50 的安装配置及口令文件，`/data/local/tmp` 下上游留下的文件和空挂载点，旧缩容安装的中间文件），确认页逐项列出；核验完 Android 后逐项再查再清：模块建 `remove` 标记由 Magisk 删，文件删除，空挂载点在没有挂载时删。启动链备份、`/sdcard` 文件、网页安装器目录和 userdata 镜像保留 | R2 的卸载不碰 Android 侧，旧安装器的开关模块、配置和口令文件一直留着。对照：每次卸载计划多一条只读检测命令，17 个两侧比较的场景各登记一条 `extra`；Go 专有场景 `cli-uninstall-leftovers` 用新的 `device_paths` 观察核对哪些清掉、哪些留下 |
| D64 | 迁移的安装一侧（G9c-2，INSTALLER-MIGRATION 7.6）。空闲区扫描补读上游自己的区域起点（按最后分区的结束位置算 `(last_end/4096+1)*4096`，一条只读的 `od` 文本命令，放在原有读取之后）：ext4 或 F2FS 就不算空闲区；上游的 `MU300-PREPARED-V1` 标记（原有读取里也认）让新的内置安装和扩容拒绝。上游或第三方的卸载完成后，命令行提示接着安装，图形界面完成页有“接着安装 Fusion”按钮 | R2 的扫描按最后一个扇区算起点，最后分区结束在 4096 扇区边界时读不到上游区域，可能把上游的区域或没做完的腾空间当成空闲区写掉。对照：读 GPT 的 59 个两侧比较的场景多一条 `od` 命令，各登记一条 `extra`；上游和第三方裸区域的 4 个场景里，那块区域现在记为 ext4 签名（`gap_signatures`、`safe_gaps`、`largest` 随之变化，这正是修正）；Go 专有 `install-gap-upstream-prepared`；迁移卸载的命令行场景多一行提示 |
| D65 | 卸载 TF 卡和 userdata 镜像上的安装（G9c-3，INSTALLER-MIGRATION 7.6）。盘上没有容器、另一槽是这一系的 Linux 启动时，一条只读命令找 `/data/mu300linux/openwrt.ext4`（及旧副本）和 TF 卡的身份，卡上有 ext4 才算候选；证明与内置分区共用（`evidence.InspectOutside`）：卡或镜像空闲，本项目的根模式是 `sd` 或 `data-image` 且与容器的 `desktop-mode` 一致，上游和第三方只配卡，标签为 `mu300sd`、`mu300root` 或第三方规则；证明记录加 `outside`。第三方先 `MIGRATE`，卡的去留是不带令牌的选择 `tf_card`（协议 `choices.erase_card`，命令行 `FUSION_ANS_TF_CARD`，图形界面三个按钮），清卡时其他系统要 `ERASE`、计划也要 `ERASE`（D3）；计划时 Linux 槽仍优先于 Android 启动就拒绝。计划写 `container`、`erase_card`、`offline:false`、`data_action:"keep"`，记录写 `uninstall.outside`。执行不经维护启动、不重启：再找、再证明、再比较启动链和两槽摘要，照常备份，用卸载收尾的代码恢复 Linux 槽 boot 和 misc，再删除空闲且超级块未变的镜像（连同旧副本和空目录），或清掉卡的前 64 MiB 并回读；每步可重跑。U30 Pro / F50 Pro 上拒绝。找不到容器时的拒绝改为先提示插入 TF 卡 | R2 不认这两种安装：盘上没有容器时报没有安装；G9b-3 起按“根可能在内存里”拒绝。对照：129 个两侧比较的场景两层都不变（只有盘上没有容器、另一槽是 Linux 启动时才多读，标准场景没有这种情况）；已有场景里只有 Go 专有的 `plan-uninstall-linux-only` 变化：多一条只读查找命令，拒绝说明先提示插入 TF 卡，按 golden_diff 限定范围重录；新增 6 个 Go 专有场景（`go_only`，D65）：保留卡、清卡（上游）、第三方的卡（MIGRATE）、userdata 镜像（连同旧副本）四次完整的命令行卸载，`tf_card` 选择与清卡时的 `ERASE`，没插卡时的拒绝。假设备的 TF 卡可以放一个安装（`tf.root`），`image` 放 userdata 镜像；场景的 `block_head_hash` 比较块节点的前 64 MiB |
| D66 | 安装器接受扩展合集（G8，docs/EXTENSIONS.zh-CN.md「扩展合集」「安装时导入」）。`--extension`、协议的 `choices.extensions` 和图形界面的「导入」都可以给 `fusion-extensions-bundle.zip`：有 `extension.json` 的文件按扩展包读，只有 `fusion-extensions.json` 的才是合集（同 `mu300-ext`）。合集按设备的规则检查，两边不同时取更严的一条：只有顶层的普通文件，没有目录、子路径、重名（不分大小写）、加密、特殊文件、ZIP64 或 stored/deflate 以外的压缩；索引和签名在大小限制内，签名对 `mu300-fusion-extensions` 命名空间有效（程序内置的签名者名单，没有不签名的合集）；索引照 `fusion_extensions.parse` 逐字段检查，重复的键拒绝；索引列出的每个包都在、大小和 SHA-256 相符，没有别的文件。适合当前载荷的每个包取到临时目录，按单个扩展包完整校验（D50），id、版本、清单 SHA-256 与索引一致，且必须有自己的签名（`--allow-unsigned-extension` 不适用）。这些包与单独的包一起列出，同一 id 只能导入一次；选择照旧（`FUSION_ANS_EXTENSIONS`，每个互斥组最多一个，默认不选）。计划的 `choices.extension_ids` 是从合集里选的 id（互不相同的扩展 id），`extensions` 列出选中的扩展包文件和合集文件；给了合集却没选、选了合集里没有或不适合当前载荷的 id、只给 `extension_ids`、合集里没有适合当前载荷的扩展，都在计划时拒绝。记录的扩展加 `member`（包在合集里的名字），`file` 是合集，`sha256` 是包本身的；执行时从合集再取出这个包，SHA-256 与记录相符才原样上传，暂存目录和镜像里与单独的包没有区别。`--update` 不收合集，连接设备之前就拒绝（设备只要已装扩展的包，缺的从扩展索引下载）。扩展包的报错文字不变，合集的报错说“bundle / 扩展合集” | 用户要求扩展合集在安装器里也能选（2026-12-03 决定：一个签名的合集文件，安装时从中选一个）。设备端的合集读取和切换已在 1ef8f973 合并，这里是安装器一侧；电脑安装器只往新装或重装的镜像里放扩展，所以没有切换。对照：两侧比较的场景两层都不变（不给合集时读取路径与原来相同，扩展包的向量不变）；新增 3 个 Go 专有场景（`go_only`，D66）：TF 安装从合集选一个（镜像里是合集里那份字节）、计划的四种拒绝和一次成功、`--update` 给合集的拒绝。合集由 `installer/backend/fusion_extensions.py` 生成，对照工具的测试密钥签名；Go 的对照构建只在 `sig.ExtensionSigners` 里加这把密钥（`FUSION_CONFORMANCE_EXTENSION_SIGNERS`），不进 `sig.Signers`，因为 `--update` 会把后者上传给设备 |
| D67 | 发布包带主机程序（G4，含 G7 收尾）。一次发布是同一固件的四个包（用户 2026-12-06 决定按系统分包、不支持 Intel Mac）：`MU300-<版本>-windows-x64.zip` 顶层放 `Fusion-Installer.exe`、`fusion-install.exe` 和 `tools/adb.exe`（连同两个 DLL），`-macos-arm64.zip`（Apple 芯片）和 `-linux-x64.zip` 顶层放 `Fusion-Installer`、`fusion-install` 和 `tools/macos/adb`、`tools/linux/adb`，各带 `ADB-NOTICE.txt`；`-device-update.zip` 不带电脑端程序，版本索引指向它（设备在线升级整个下载）。程序和 ADB 来自按 installer/engine tree 核对过的主机程序集（`tools/fusion-host-set.py`），签名目录的 `installer_set` 写明是哪个包、`host` 列出本包每个主机文件的 SHA-256，顶层另附程序内嵌的 `fusion-signers`；四个包各自签名。发布目录还要有一份扩展合集。各机型的发行包不带主机程序，带了就拒绝（`build-release.py verify_archive`、`fusion-bundle.py check_product`）。命令行没给 `--adb` 时，固定使用总包里给这台电脑的 adb（`adb.Find`：Windows `tools/adb.exe`，macOS `tools/macos/adb`，Linux 先 `tools/linux/adb`），因为选定机型后产品组装在记录目录里，那里没有 adb；只在 PATH 上找到的不固定，和以前一样每次重新找。图形界面本来就这样。Python 入口、`Start-Fusion.cmd` 和安装器后端不再随包发布；对照参考用的便携版由 `installer/conformance/make_bundle.py` 用同一核心写出 | R2 的便携版用 Python 入口和本机 ADB；原生版每个产品附 Tauri 界面、PyInstaller 后端和 Windows/macOS 的 ADB，命令行组装产品后用产品里的 adb。对照：156 个场景两层都相同；对照总包与改动前的工具写出的逐字节相同（bb43d2e3），它没有 `tools/` 下的 adb，命令行照旧从 PATH 找，不重录 |
| D68 | 主机侧 Python 安装器退役（G5，2026-12-06；产品自 G6f 起已不带它，D57）。删除 `tools/fusion-install.py`、`fusion_driver.py`、`fusion_remote.py`，`installer/backend_entry.py`、`installer/resources.py`，`installer/backend` 里只给主机用的 33 个模块，`desktop/installer.py` 和它的 `binary_io.py`、`boot_control.py`、`update_control.py`，以及只测这些的测试（`installer/tests` 53 个、`tests/` 11 个；其中两条仍有用的检查移到 `tests/test_vendor_stage_and_audit.py`）。留在仓库的后端模块是设备的 `fusion-update` 和发布工具要用的：`extension`、`fusion_components`、`fusion_extensions`、`fusion_index`、`fusion_signature`、`fusion-signers`、`boot_payload`、`boot_image`、`package`（`sha` 改为自带，不再依赖 `state`）。`tools/fusion-bundle.py` 自带升级器文件表（`UPDATER_FILES`，顺序不变）、机型表和 `payload_identity`、`digest`。暂缓到 R3 之后：根目录的 `install.sh`、`install.ps1`、`uninstall.sh`、`uninstall.ps1` 及其专用工具（与 CI、国际化工具、`make-release.sh` 和设备上两条提示相连）；U30 Pro 发布检查用到的 `platforms/ums9632/desktop/native_u30pro.py`、`desktop/local-update.sh`、`u30pro_boot_adapter.py`、`u30pro_uninstall_storage.py`、`installer/tests/test_native_worker.py`、`test_u30pro_boot.py`，它们改为从冻结副本导入已删除的模块 | AGENTS.md 的迁移规则：六轮回归之后删除旧实现。对照：参考实现退役，第一层基线冻结为黄金文件，`run.py` 去掉 `--reference`；冻结副本在 `installer/conformance/frozen-r2/`，测试包经 `frozen.py` 仍取到录基线时的字节，退役后仍是 `10bbe383…`；`reference.py` 改名 `driver.py`，只发请求给 Go 引擎；`crash_backend.py` 删除。之后新加的场景都是 Go 专有的（`go_only`） |
| D69 | 扩展包可以写明需要的最早系统版本（清单和扩展索引的可选字段 `min_system`，docs/EXTENSIONS.zh-CN.md）。安装器从载荷的 `etc/mu300/release.json` 读出要装的 Fusion 版本：单独的扩展包需要更新的系统时，导入即拒绝；合集里这样的扩展不列出，合集里只剩这样的扩展时在计划时拒绝并说明需要哪个系统版本。`--update` 带的扩展包由设备端按要安装的新系统检查。版本规则移到 `internal/fusionver`，`--update` 用同一份 | 否则要到新系统首次启动时才由 `mu300-ext` 拒绝，用户装完才发现扩展没装上。没有这个字段的包和合集行为不变 |
| D70 | 认出 dikeckaan/mu5358-linux（INSTALLER-MIGRATION 7.6 G9d，C6）。U30 Pro / F50 Pro（含 M3 Pro）的新内置安装和 TF 安装在原生写入器预检之后、写任何分区之前，检查刚备份的另一槽 `init_boot`：init 是脚本、没有本项目的根模式就停下，首行是 `#!/mu/busybox` 的点名，提示先用它自己的网页安装器卸载、重启一次 Android 再装。在线缩容前也做这项检查，MU300 机型（检查 `boot`，D60）同样提前到缩容之前。卸载在 UMS9632 上找不到容器、另一槽也不是这一系的 Linux 启动时，按标签 `mu5358root` 查 `fulldumpdb` 和 userdata 之后的起点，找到就说明位置和下一步，不代为卸载；这个标签的裸区域不算第三方候选 | R2 对 U30 Pro / F50 Pro 不做这项检查，会覆盖那套系统的启动分区；卸载只说没有安装。D60 的检查在在线缩容时要等缩容完成才做。对照：已有的 156 个场景两层不变；新增 6 个 Go 专有场景（区域和 `fulldumpdb` 各一个安装、一个卸载计划，U30 Air 在线缩容前停下，没有安装的 U30 Pro 照旧报没有安装）。未经 Pro 实机验证 |
| D71 | 有线 ADB 去掉 MTP 后，什么时候算连接已恢复。`setprop sys.usb.config` 只是排队，Android 过一会儿才断开并重建 USB。现在要先看到切换的迹象（连接断过，或 `sys.usb.state` 已是目标组合），之后连续两轮（间隔 0.5 秒）设备在线、启动 ID 不变，再核对 root，才报 `usb_ready`。一直看不到迹象的设备（例如厂商服务不理会这个属性），在 `setprop` 返回 5 秒后照样接受：保留 MTP、属性没有更新都不会拦住安装，这一点与 R2 相同。命令的内容和只写一次的规则不变，总时限仍是 120 秒 | R2 只看连续两轮，约 0.5 秒就可能在旧连接上报告恢复，随后的备份会碰上断线。这是从代码推断的，没有收到实机报告，新的等待也没有在实机上验证。代价是看不到迹象的设备每次 Android 启动后多等约 4.5 秒。对照：没有一个场景的 USB 组合带 MTP，两层基线都不变；由 `internal/service/usb_test.go` 覆盖 |

## 10. 对照工具

设计见 `installer/conformance/README.md`。要点：

- 一个假的 `adb`（`installer/engine/cmd/fakeadb`，Go 写的，Linux、Windows、macOS 都能编译）按场景文件扮演设备，把每次调用记成轨迹；块设备、`/sys`、`/proc`、`/data/local/tmp` 指向场景目录里的普通文件，写入真实发生，写后的状态可以检查。
- 升级、回退由假 SSH（`installer/engine/cmd/fakessh`）扮演已安装的 Fusion：口令登录、`cat >` 上传、在沙箱里真实执行的 `sha256sum` 和目录操作、按次序变化的 `status.json`，读到最后一个状态后“重启”，之后的规则描述新系统。`fusion-update` 本身不在这里运行，它的状态由场景给出。
- 签名包的场景用对照工具自己的测试密钥签名（由固定种子派生，签名确定，绝不是发行密钥）：参考实现经包里扩展过的 `fusion-signers` 信任它；Go 版只在 `-tags conformance` 的构建里经环境变量 `FUSION_CONFORMANCE_SIGNERS` 信任它（`internal/sig/conformance.go`），发行构建不含这个文件。
- U30 Pro、F50 Pro 的假设备在两槽的 vendor_boot、init_boot、dtbo 里放 v4 容器（与编解码器向量同一套构建函数）。vendor_boot 按解开后的内容比较（头、ramdisk 各段的文件、DTB、片段表、bootconfig、AVB），`native-before.json` 比较时屏蔽随 LZ4 字节变化的规范 boot 与计划容器的 SHA-256（D23），其余字段原样比较。
- 每个场景先用参考实现跑一遍，规范化后的轨迹作为基线提交；Go 版跑同一场景比对。命令顺序、写入内容和确认点都要一致，差异只能是第 9 节登记过的。
- G6a 起 Go 版分两层比较：
  - 第一层与 Python 基线比较：设备侧逐字节（调用的全文、顺序、次数，推送内容，文件，分区和启动内容）；主机侧只比结论（请求成败，状态、阶段、错误代码、能否重试的序列）。
  - 第二层与重构前的 Go 基线（`baselines-go/`）逐字节比较，覆盖全部输出：协议全文、记录全文和日志、命令行的输出和退出码。
  - 有意的改动重录第二层时，用 `golden_diff.py` 限定范围。
