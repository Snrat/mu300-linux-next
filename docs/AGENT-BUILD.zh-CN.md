# 给 Agent 的本机编译与发布操作手册

先读本文件和 `LOCAL-BUILD.zh-CN.md`。不要寻找用户不存在的 Mac Agent。
Windows 和固件在本机编译；Apple Silicon 安装器可以使用 GitHub macOS CI
原生重编。2026-10-25 用户已明确允许 Mac 部分使用上游 CI。

## 固定环境与边界

- Windows 仓库：`D:\Git\mu300-linux-clean-tf-7.2`；维护分支：`minikano-openwrt-feats`（不得误用历史 main）。
- WSL：`Ubuntu-22.04`，用户 `kano`，仓库 `/mnt/d/Git/mu300-linux-clean-tf-7.2`。
- 唯一 Linux 工作区：`/home/kano/openwrt-build`。
- Windows Python：`C:\Python312\python.exe`，Node/Rust 使用本机已有环境。
- 发行线：`mu300-6.18`（7.x 内核 2026-12-07 起暂时拿掉）；运行时区分 MU300/F50/V50/U30 Air。
- 输入路径由 `tools/build-layout.json` 登记。缺输入先报告，不随意换旧包。
- 正式包：`release/<task>/`；日志：`out/build-logs/<task>/`。
- 不复制整份源码/rootfs，不导出 Docker volume，不迁往 C 盘，不删除缓存或旧包。
- U30 Pro 是另一个仓库；不能把它混入本次发布。

## 1. 确定需要编译的组件

先看 `git status`、最近提交和登记的交付件。安装器源码变化必须重编安装器；
内核、DTS、驱动、内核配置变化必须重编相应 Image 和完整配套模块。
只有用户态文件变化时可以复用已验证且输入未变的内核；不能仅凭文件日期复用，
也不能为了“全量打包”无意义地重编未变依赖。

WSL 中执行：

```sh
cd /mnt/d/Git/mu300-linux-clean-tf-7.2
python3 tools/build-release.py plan --workspace /home/kano/openwrt-build --profiles all
python3 tools/build-release.py check --workspace /home/kano/openwrt-build --profiles all
```

过期输入导致 check 失败是正常的：重编对应组件后重新检查，禁止改指纹绕过。
编译通过 `tools/build-release.py run --label <组件> -- <真实构建命令>`
记录日志并获取互斥锁。内核沿用 upstream/build.sh 和 upstream/build-modules.sh，复用既有 Docker volume。用 tools/build-layout.json 中匹配的两套 Image/模块，不能跨内核混搭；具体规则见 LOCAL-BUILD。

## 2. 主机程序集，每个 installer/engine 版本做一次

通用包顶层的安装器和 ADB（G4）由 `tools/fusion-host-set.py` 准备，各机型的发行包不带主机程序。
程序集按 installer/engine 的 tree 哈希放在 `<workspace>/artifacts/fusion-host/<前 7 位>`，已有的不覆盖。

1. 提交并推送安装器改动，等 `.github/workflows/gui-native.yml` 成功：它在 CI 上编译要 cgo 的
   `Fusion-Installer-linux`、`fusion-install-linux` 和 macOS（只有 Apple 芯片，ad hoc 签名）的两个程序，
   每个产物带 SHA256SUMS 和 source.json。CI 失败或没跑时如实报告，不拿旧产物改记录冒充。
2. 在已登录 gh 的环境下载同一 tree 的产物：

   ```sh
   python3 tools/fusion-host-set.py fetch-ci --output <空目录>
   ```

3. 在构建机上（要有 Go，版本见 `installer/engine/go.mod`）组装：

   ```sh
   python3 tools/build-release.py run --workspace <工作区> --label host-set --      python3 tools/fusion-host-set.py build --workspace <工作区> --ci <上一步的目录> --platform-tools <目录>
   ```

   Windows 版（`Fusion-Installer.exe`、`fusion-install.exe`）在这里不用 cgo 编译；`--platform-tools` 目录要事先放好
   `installer/platform-tools*.json` 固定的三个压缩包（下载前先问用户），工具只核对哈希、不下载。
   installer/engine 或固定清单有未提交改动时拒绝。
4. `python3 tools/fusion-host-set.py check <程序集目录>` 复核；组包时还会再核对一次。

React/Tauri 界面、PyInstaller 后端、`installer/build.py` 和 `gui.yml`、`gui-macos.yml` 已在 G4 删除，
`OPENWRT_GUI_*`、`OPENWRT_INSTALLER_SET` 不再有作用。

## 4. 最终组包

差分 OTA 和 Diff Studio 在阶段 F（2026-12-02）删除，正式包不再附带它们；系统更新一律用全量包。

所有输入通过检查后，WSL 执行：

```sh
sudo python3 tools/build-release.py package --workspace /home/kano/openwrt-build --profiles all
python3 tools/build-release.py status --workspace /home/kano/openwrt-build
```

两条内核发行线串行组包。成功的正式目录必须有 `BUILD-RUN.json`，校验 ZIP、
manifest、SHA-256、单份 boot/rootfs，以及不含任何主机程序。`.building-*` 不是正式包。

三款机型的发行包和主机程序集合成通用包（`fusion-build.py build --package-only` 默认取第 2 节的位置）：

```sh
python3 tools/fusion-build.py bundle --mu300-zip <...> --u30pro-zip <...> --f50pro-zip <...>   --host-set <工作区>/artifacts/fusion-host/<前 7 位>
```
失败保留现场，按 LOCAL-BUILD 的 `clean-staging` 规则处理，禁止另写 worker。
打包期间不改源码；与 MU300 共用锁，不并行修改共享构建缓存。

## 交付标准

报告每个包的完整路径、构建提交、校验结果及失败项。CI 上的 macOS、Linux 构建和测试通过不等于
设备硬件验证；本次本地构建不得擅自连接或刷入用户机器。


## 在线保数据缩容工具

图形安装器的 F2FS 在线缩容使用仓库内置的静态 ARM64 小工具。
修改 installer/device/f2fs-online.c 后，在既有 WSL 工作区通过固定入口执行：

```sh
python3 tools/build-release.py run --workspace /home/kano/openwrt-build \
  --label online-f2fs-helper -- python3 installer/build-online-helper.py
```

构建器先跑原生 C 回归，再生成 installer/device/f2fs-online-arm64 和 build.json。
Go 引擎内嵌它的副本（installer/engine/internal/online/helper/），不另找 Android Python，
不为此重编内核或复制 rootfs。源变化必须重编工具、更新引擎里的副本，再重做主机程序集；禁止修改
指纹绕过。工作流、证据及硬件验收边界见 ONLINE-F2FS-INSTALL-20261029.zh-CN.md。


## 安装器

installer/ 是本仓库的普通目录，历史由 openwrt-tools 合并而来，不再是子模块。构建方法见 installer/docs/BUILD.zh-CN.md；E5/MU300 的 NV、UFS 身份和启动流程继续分开处理。安装器改动和用到它的固件改动一起提交，不要重新复制一整份安装器。

主机程序集见第 2 节：一个程序集供同一 installer/engine 版本的所有发行共用，tree 或 platform-tools 清单不符就拒绝，
重做程序集而不是改 `host-set.json`。不要复制 Go 模块缓存或整份源码到另一个构建目录凑路径。


## Android 应用

Android 应用（OpenWrt-Tools.apk）在阶段 F 删除，发布包不再附带，构建也不再读取 OPENWRT_GUI_ANDROID_ARTIFACT。

## UMS9632 产品（U30 Pro、F50 Pro）

先读 [UMS9632 产品的本地构建](../platforms/ums9632/docs/UMS9632-BUILD.zh-CN.md)、
[公开构建指南](../platforms/ums9632/docs/BUILD.zh-CN.md) 和
[U30 Pro 移植记录](../platforms/ums9632/docs/U30PRO-PORT.zh-CN.md)。

- 平台目录 `platforms/ums9632/` 来自 `kanoqwq/u30pro_openwrt`，基底是用户的
  `minikano-openwrt-feats`，不是 MU300 main；历史保留在本仓库。
- Pro 与 MU300 锁定同一个 Linux 版本（`platforms/ums9632/tools/public-inputs.lock.json` 的 `kernel`，现为 6.18.67）。两条构建各自应用板级补丁，并分别验证 Image 与模块。
- F50 Pro / MU3356 有独立产品配置 `--profiles f50pro-6.18`。平台 ABI 仍为 u30pro，
  产品标记为 f50pro；不要把它当作旧 F50 的安装布局，不要复制另一套内核或 rootfs。
  两款共享内核对象，产品构建按顺序使用固定 staging。
- 根布局 `tools/build-layout.json` 的 `ums9632` 一节从
  `platforms/ums9632/devices/u30pro/build-inputs/` 读取已收录的必要原生输入，其他依赖固定公开下载；
  首次运行 `build` 会自动准备并校验。不要再访问原作者的私有 `build-inputs-20261025` Release。
- 本机复用原有内核缓存时，显式传 `--config tools/build-layout.local.json`。这个被忽略的本机配置
  只覆盖缓存选择，不是其他用户的构建前提，也不自动搜索其他仓库。
- 编译和测试通过 `tools/build-release.py run --profiles u30pro-6.18 --label <名称> -- <真实命令>`；
  工作区锁与 MU300 共用。禁止生成临时发布 worker。
- 通过 build/package 入口组装 U30 Pro 的根、驱动和启动容器，不能把 MU300 ZIP 改名交付。
  每轮新改动的离线检查仍不代表新的实机验收。
- 原 U30 Pro 程序采用三镜像、自己的显示程序与基带加载器；槽位及几何必须动态识别。
- 用户提供的两个参考工作区和原 MU300/E5 仓库均只读；不对它们做 reset/clean 或清缓存。
- 实机默认只读，试启动、刷写、重启另需用户对具体动作的授权。禁止 fastboot/SPD。
  NV 和 IMEI 不改。离线通过不等于硬件验收。

### 热修必须回到构建链路

每轮热修同时更新正式源码、机型配置和组包安装路径；新增服务必须核对启动顺序，
新增翻译必须同时收入 PO/LMO。驱动修改须重新生成匹配的 Image/模块，不能仅改实机。
`work/` 中的备份、临时日志和手动实验配置不作为正式输入。

热修入口：CP 加载和原生驱动在 `platforms/ums9632/devices/u30pro/native/`，本机硬件服务和屏幕
适配在 `platforms/ums9632/devices/u30pro/overlay/`，AT、短信、IPv6 与看板修改在仓库根的共享源码。
`platforms/ums9632/tools/u30pro-runtime.py` 编译辅助程序；
`platforms/ums9632/tools/u30pro-package.py sources/finish` 复制上述文件、模块、翻译并启用服务。
发布前执行 `platforms/ums9632/tools/test-u30pro-root.py`，它会比对关键热修源文件和构建根内容，
不能仅凭旧 root-ready 状态认定已收录。
