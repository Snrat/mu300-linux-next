# MU300 Fusion 安装器

MU300 Fusion 的电脑端安装和维护工具，源自 E5 与 MU300 共用的 OpenWrt Tools（作者 Minikano），G 阶段改为 Go 原生实现。
保留各机型独立的 NV、启动链和存储处理。

- 安装到 TF 卡、userdata 镜像或独立内置分区；支持在线保数据缩容、重置后续装、卸载归还空间，以及卸载上游和第三方安装后迁移到 Fusion。
- 使用 USB ADB、无线 ADB 或 SSH；提供安装计划、进度、日志、恢复记录管理及备份导入导出；安装时可一起装入扩展包或扩展合集。
- 同一份源码编出图形界面 `Fusion-Installer`（Gio，Windows 用 Direct3D，macOS 用 Metal）和命令行 `fusion-install`，界面与引擎在同一进程里。

## 目录

| 路径 | 内容 |
|---|---|
| `engine/` | Go 引擎：`cmd/fusion-install`（命令行）、`cmd/fusion-installer`（图形界面）、`internal/`（服务层、设备层、记录、签名、扩展包、图形界面） |
| `conformance/` | 对照工具：Go 引擎对 Python 参考逐字节比较设备效果，另有 Go 基线保护全部主机侧输出（见 `conformance/README.md`） |
| `backend/`、`backend_entry.py` | Python 后端：对照参考，以及设备上 `fusion-update` 载入的模块（`fusion_*`、`extension.py`、`fusion-signers`）。主机侧部分在 G5 退役 |
| `runtime/`、`device/`、`ota-native/` | 启动编解码器、在线缩容小工具等运行时资源 |
| `platform-tools*.json` | 通用包附带的 ADB：各系统固定的 platform-tools 版本和 SHA-256 |
| `PROTOCOL.md` | `--protocol`（一行一条 JSON）的命令和事件，给对照工具和自动化用 |

## 构建与测试

Go 版本见 `engine/go.mod`。Windows 版不需要 cgo，可以在 Linux/WSL 交叉编译；图形界面在 macOS 和 Linux 上需要 cgo，
由 `.github/workflows/gui-native.yml` 编译。

```sh
cd engine
go vet ./... && go test ./...
GOOS=windows CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -H windowsgui" -o Fusion-Installer.exe ./cmd/fusion-installer
GOOS=windows CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o fusion-install.exe ./cmd/fusion-install
```

通用包里的主机程序（三个系统各两个程序和各自的 ADB）由仓库根目录的 `tools/fusion-host-set.py` 准备，组包工具
`tools/fusion-bundle.py` 核对后放进通用包顶层；做法见 [构建指导](docs/BUILD.zh-CN.md) 和仓库的 `docs/LOCAL-BUILD.zh-CN.md`。

Python 后端的测试（G5 前保留）：`python -m unittest discover -s tests -v`。对照：`python3 conformance/run.py`。

React/Tauri 界面、PyInstaller 后端和它们的构建脚本已在 G4 删除；`GUIDE.md`、`VERIFICATION.md` 和 `screenshots/`
记录的是那个旧界面，留作历史。签名密钥只放在仓库外的本机配置里，不提交私钥或口令。

本目录不包含 Linux 内核、rootfs、机型固件或用户 NV，是本仓库的普通目录（不再是子模块）。
