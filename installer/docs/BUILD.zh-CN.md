# 安装器构建指导

## 工作区与边界

安装器是本仓库的普通目录 `installer/`，和固件一起提交。Linux/WSL 构建用仓库登记的唯一工作区（`tools/build-layout.json`），
任务日志和互斥锁走 `tools/build-release.py run`。已有的 Go 模块缓存不复制、不迁移；不要另建带时间戳的源码树。

## 引擎和测试

Go 版本见 `engine/go.mod`。在 `installer/engine` 里：

```sh
go vet ./... && go vet -tags conformance ./...
go test ./...
```

单元测试从不连接真实的 adb 或设备。Windows 上的行为用 `GOOS=windows go test -c` 编出的测试程序在 Windows 本机运行。
图形界面的单元测试用假设备和假服务；界面截图用离屏渲染（`FUSION_GUI_RENDER=<目录> go test -run TestRenderScreens ./internal/gui/window/`），
不在用户桌面上点按。

对照工具（`installer/conformance/run.py`）对 Python 参考逐字节比较设备效果，并对录下的 Go 基线比较全部主机侧输出；
有意的差异按 `docs/INSTALLER-CONTRACT.zh-CN.md` 登记 D 规则。

## 主机程序集

通用包顶层的安装器和 ADB 由 `tools/fusion-host-set.py` 准备，按 installer/engine 的 tree 哈希命名。发行用的程序都不带符号表和调试信息（`-ldflags "-s -w"`，用户 2026-12-06 决定；崩溃时的调用栈仍有函数名），Windows 两个程序因此从 33.0 MiB 降到 23.3 MiB；CI 把所用参数写进 source.json，程序集工具核对：

- **Windows x64**：`Fusion-Installer.exe`（`-H windowsgui`，不弹控制台）和 `fusion-install.exe`，在构建机上不用 cgo 编译。
- **macOS**：`gui-native.yml` 在 macOS 运行器上编出 Apple 芯片（arm64）版并做 ad hoc 签名；不支持 Intel Mac（用户 2026-12-06 决定）。
  没有 Apple Developer ID 签名和公证，第一次打开会被 macOS 拦下：用户到“系统设置 → 隐私与安全性”点“仍要打开”
  （macOS 14 及以前也可以在访达里按住 Control 点按并选“打开”），或对解压目录运行 `xattr -dr com.apple.quarantine`。
  没有实机，只有 CI 上的构建和测试。
- **Linux x86_64**：`gui-native.yml` 在 Ubuntu 运行器上编出（图形界面需要 X11/Wayland 开发库）。WSL 没有 USB，只能用无线 ADB。
- **ADB**：`installer/platform-tools.json`、`platform-tools-macos.json`、`platform-tools-linux.json` 固定版本和 SHA-256，
  macOS 的 adb 是 platform-tools 原样的通用程序。压缩包要事先放进构建机的目录，工具只核对、不下载；更换版本前先问用户。

每个 CI 产物带 SHA256SUMS 和 source.json（提交与 installer/engine tree）。`fetch-ci` 下载同一 tree 的产物，`build` 核对来源和哈希、
编译 Windows 版、取出 ADB，写出 `host-set.json`；组包时再核对一次，tree 或固定清单不符就拒绝，不能手改记录冒充重编。

## Python 后端（G5 前）

`installer/backend` 的主机侧部分只作对照参考，测试：`python -m unittest discover -s installer/tests -v`
（CI 上手动运行 `installer-backend.yml`）。设备上 `fusion-update` 载入的模块和 `fusion-signers` 随镜像发布，G5 后仍保留。

React/Tauri 界面、PyInstaller 后端、`build.py`、`package_gui.py`、`release.py` 和热补工具已在 G4 删除，
`OPENWRT_GUI_*`、`OPENWRT_INSTALLER_SET` 环境变量不再有作用。Android 控制端应用在阶段 F 删除。
