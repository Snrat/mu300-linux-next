# 对照工具：Go 引擎与 Python 参考实现逐场景比对

`docs/INSTALLER-CONTRACT.zh-CN.md` 定下的接口，在这里落实成可重复运行的比对。每个场景先让 Python 参考实现跑一遍，把规范化后的轨迹作为基线提交；之后 Go 版跑同一个场景，轨迹必须相同，差异只能是契约第 9 节登记过的（D1…）。

状态：G1。下面的“组成”一节按实现顺序排列。

进度：

- [x] 假 adb：`installer/engine/internal/fakedev` 与 `cmd/fakeadb`。测试在 Linux 上跑脚本层和沙箱存储层（含“沙箱里的命令写不到主机”的检查），在 Windows 上跑脚本层。
- [ ] 测试包、场景运行器、第一批基线（设备列表、`--check`、`--backup`）
- [ ] 假 SSH

## 组成

| 部分 | 位置 | 作用 |
|---|---|---|
| 假 adb | `installer/engine/cmd/fakeadb`（Go，Linux、Windows、macOS 都能编译） | 按场景扮演一台 Android 设备，记录每次调用 |
| 假 SSH | `installer/engine/cmd/fakessh`（Go，`golang.org/x/crypto/ssh`） | 扮演已安装 Fusion 的 OpenWrt：口令登录、`cat >` 上传、`sha256sum`、`status.json` 序列、重启断线 |
| 测试包 | `installer/conformance/make_bundle.py` | 用仓库里的设备端脚本和很小的合成载荷组出格式 2 的包（经 `tools/fusion-bundle.py` 的 `assemble`），可选用临时密钥签名 |
| 场景 | `installer/conformance/scenarios/<名字>.json` | 设备描述、运行的模式和参数、答案、预期退出码 |
| 基线 | `installer/conformance/baselines/<名字>.ndjson` | 参考实现的规范化轨迹 |
| 运行器 | `installer/conformance/run.py` | 组设备、跑参考或 Go 版、规范化、比对或更新基线 |
| 差异表 | `installer/conformance/differences.json` | 场景 → 允许的差异条目（每条引用契约的 D 编号和说明） |

与计划的不同：升级、回退的逐条轨迹用假 SSH 而不是 OpenWrt 容器。容器里跑的是上传上去的真实 `fusion-update`，它要真的改分区，轨迹也不确定；假 SSH 可以精确控制 `status.json` 和重启时机，Windows 上也能跑。另外保留一个 dropbear 容器的冒烟测试（只登录、`cat >` 上传、`sha256sum`、无 SFTP），在 G3 加入，用来证明 Go 的 SSH 客户端与真实 dropbear 兼容。

## 假 adb

调用方式与真 adb 相同（`fakeadb -s SERIAL shell …`）。设备状态在环境变量 `FUSION_FAKEADB_STATE` 指向的目录里：

```
<state>/
  device.json      属性与行为：序列号、ADB 状态、型号、平台、槽位、root、CID、加密、存储布局、各类命令的脚本化回答
  root/            设备的文件树：dev/block/（分区用普通文件，整盘是带 GPT 的稀疏文件）、sys/、proc/、data/local/tmp/
  trace.ndjson     每次调用追加一行
```

两个层次，场景自己选：

1. **脚本层**（所有平台）：按 `device.json` 的规则（正则 → 输出、退出码）回答。`getprop`、`devices -l`、`get-state`、`connect`、`reboot` 和执行推送脚本（`run.sh`、`android-install.sh` 等）都在这一层；执行推送脚本时不真正运行它，只按规则给出 `MU300-INSTALL-OK`、`BOOTCHAIN-PLAN …` 这类标记。设备端脚本在两种实现之间完全相同，对照的是主机端发出了什么、按什么顺序、推送了什么内容。
2. **存储层**（只在 Linux，需要 bubblewrap）：命令里出现的设备路径（`/dev/block/`、`/sys/`、`/proc/`、`/data/`、`/mnt/`、`/system/` 等，`/dev/null` 之类不动）改写到 `root/` 下，在 bubblewrap 沙箱里用 `bash` 真正执行：主机只读、没有网络、私有的 `/tmp`，只有设备目录可写，所以出错的命令（变量为空的 `rm -rf`、`reboot`）碰不到构建机。`push`、`pull` 复制文件。于是 GPT 读取与校验、空闲区判断、boot 和 misc 的写入与读回都作用在真实字节上，写后的状态可以检查。`su -c '…'` 去掉 `su` 后执行；Android 专有的程序（`getprop`、`setprop`、`blockdev`、`su`、`nsenter`）由假 adb 自己扮演：它把自己复制到 `tools/`，再以这些名字建链接，`setprop`、`blockdev --rereadpt` 也记入轨迹。推送的 ARM64 `busybox` 改名保留，原位换成调用主机 busybox 的小脚本，轨迹记录原文件的哈希。规则仍然优先：标了 `exec` 的规则在沙箱里执行并带上规则名，其余规则直接给出回答。

**没有规则的命令**记为 `unknown` 并以退出码 127 失败。参考实现跑出 `unknown` 说明场景不完整，要补规则；Go 版跑出 `unknown` 就是与参考不同。

## 轨迹

每行一个 JSON 对象：

```json
{"seq":12,"kind":"shell","serial":"••••4950","root":true,"cmd":"dd if=/dev/block/by-name/boot_b bs=512 count=8 2>/dev/null","exit":0}
{"seq":13,"kind":"push","remote":"/data/local/tmp/mu300-desktop-<P>/run.sh","sha256":"…","size":812}
```

`kind`：`devices`、`state`、`connect`、`disconnect`、`shell`、`push`、`pull`、`reboot`、`unknown`。另外由运行器追加主机端的观察：

- `question`：问到的变量名和给出的答案（秘密只记 `"secret":true`）；参考实现没有变量名，运行器按提示文字对照 `prompts.json` 换成变量名，问到表里没有的提示就失败；
- `record`：每次事务记录落盘后的规范化副本（去掉时间，`revision` 只比较单调递增）；
- `files`：结束时数据目录里的文件名和哈希（备份文件逐字节比较）；
- `exit`：退出码，参考实现的退出码先按契约第 4 节的对应关系换算（D1）。

### 规范化

比较前把这些随机或随时间变化的值换成占位符：

| 内容 | 规则 |
|---|---|
| 设备暂存目录 | `/data/local/tmp/mu300-desktop-[0-9a-f]{12}` → `…-<P>` |
| 事务 ID | 32 位十六进制 → `<TXN>`（按出现顺序编号） |
| token、nonce | `reset_token`、`model_token`、准备 token 等已知字段与命令参数 → `<TOKEN>` |
| 时间 | 备份目录名里的 `\d{8}-\d{6}`、记录里的时间字段 → `<TIME>` |
| 电脑端路径 | 临时目录和数据目录 → `<LOCAL>`、`<STATE>` |
| 生成的热点密码 | 推送的设置文件里 `WIFI_KEY=` 的值 → `<WIFI_KEY>`，同时检查它是 12 个字符且来自规定的字母表 |
| 序列号、CID | 按公开快照的规则只留后四位 |

推送的文本文件（64 KiB 以内、UTF-8）先规范化再取哈希，其余文件直接取哈希。

## 场景

每个场景一个 JSON 文件：

```json
{
  "name": "install-gpt-gap-u30air",
  "device": {"profile": "u30air", "layout": "gap-8g", "slot": "a", "encryption": "fbe"},
  "level": "storage",
  "run": {"mode": "--install", "args": ["--size", "4"]},
  "answers": {"FUSION_ANS_CONFIRM": "yes"},
  "expect_exit": 0
}
```

`device.layout` 是运行器内置的几种存储布局（有空闲区、userdata 占满、已有 OpenWrt 分区、UFS 4K 块等），由 GPT 生成器写成整盘文件。场景按 G 的步骤逐批加入：

| 批次 | 场景 |
|---|---|
| G1 | 设备列表、多台设备、未授权；`--check`、`--backup` 的只读部分 |
| G2 | 机型识别各分支与型号不符；包签名的有效、未签名、篡改；GPT 读取与空闲区判断 |
| G3 | 三种安装（GPT 空闲区、在线缩容、格式化）、重装、卸载、TF、临时启动、扩展包随装；每个台账节点中断后续装；两个进程抢同一台设备；Python 建立、Go 续装 |
| G3 | 升级、回退（假 SSH）：口令错误、空间不足、版本不新、设备端失败、重启后版本不符 |

## 运行

```sh
python3 installer/conformance/run.py --reference SCENARIO...   # 用参考实现跑，更新基线（要人工审阅差异后提交）
python3 installer/conformance/run.py SCENARIO...               # 用 Go 版跑，与基线比对
```

- 参考实现：主菜单路径用 `tools/fusion-install.py`（`--install`、`--uninstall`、`--resume`、`--update`、`--rollback`），“其他”路径用包里的 `OpenWrt-Installer.py`，协议 1 场景用 `installer/backend_entry.py`。
- Go 版：WSL 里 `go build` 出 `fusion-install` 和 `fakeadb`；Windows 上用交叉编出的可执行文件，只跑脚本层场景。
- `tests/test_engine.py` 在 Go 可用时运行全部 Go 场景；参考实现的基线只在有 Python 依赖（paramiko、lz4）的环境里重新生成。
