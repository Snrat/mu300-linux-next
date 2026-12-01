# 扩展包设计

本文定义安装器的「扩展包」机制。第一批扩展包是 PassWall2 和 OpenClash。

## 已定的要求（2026-11-29）

1. **默认镜像不带代理软件**：发行版里没有 PassWall2、OpenClash 或它们的内核程序。原生 WireGuard 不受此限，直接放进默认镜像，见下文「WireGuard」一节。
2. **扩展包是独立的文件**：不随通用安装包分发。用户需要时单独获取，可以在安装时导入，也可以在 OpenWrt 运行后自行安装。
3. **默认完全看不到扩展**：没有导入扩展包时，安装器的界面、命令行帮助、提示、日志和翻译文本里，都不出现 PassWall2、OpenClash 或任何具体扩展的名字。安装器里只有一个中性的入口，叫「导入扩展包…」。
4. **导入后才显示选项**：导入的扩展包通过校验后，安装器才按它清单里写的名称显示对应选项。
5. **同组的扩展只能选一个**：PassWall2 和 OpenClash 都会接管 DNS 和透明代理规则，同时启用会互相冲突。所以它们属于同一个互斥组 `proxy`：可以都不选，也可以选其中一个，但不能两个都选。只导入了一个时，显示为一个复选框；同组导入了两个时，显示为单选：「不安装 / A / B」。
6. **安装只在 OpenWrt 里进行**（2026-11-29 用户决定）：Android 侧不运行 apk，也不执行任何软件包脚本。安装器最多只把用户选中的扩展包文件原样放进镜像，由 OpenWrt 自己安装。

## 扩展包格式

扩展包是一个 ZIP 文件，扩展名为 `.fusion-ext.zip`，根目录放一个 `extension.json`：

```json
{
  "format": 1,
  "id": "passwall2",
  "name": "PassWall2",
  "version": "<上游版本>-<构建号>",
  "description": "…",
  "group": "proxy",
  "openwrt": "25.12.6",
  "arch": "aarch64_generic",
  "platforms": ["ums9620", "ums9632"],
  "packages": [{"file": "apk/luci-app-passwall2-….apk", "sha256": "…", "bytes": 0}],
  "world": ["luci-app-passwall2"],
  "sources": [{"name": "…", "url": "…", "commit": "…", "license": "…"}]
}
```

- `packages` 列出包内每个 APK 的 SHA-256 和大小。安装器只接受和清单完全一致的文件。
- `world` 是用户要安装的顶层软件包；依赖关系由 apk 自己解析。
- `sources` 记录每个组件的上游地址、所用的提交和许可，满足 GPL 等许可对源码出处的要求。
- `openwrt`、`arch`、`platforms` 和当前载荷不一致时，安装器拒绝导入，并说明原因。
- 清单签名：阶段 D 定下的方案见 [FUSION-SIGNING.zh-CN.md](FUSION-SIGNING.zh-CN.md)，目前用于通用安装包。扩展包清单沿用同一把密钥和同一个校验器，尚未接入；在那之前只校验完整性，不校验来源，安装器要如实向用户说明这一点。

## 构建

- 由 `tools/build-extension.py` 构建，复用现有的 OpenWrt SDK 容器流水线（编 LPAC 和 hostapd 用的就是它）。所有上游源码都锁定提交，下载的内核程序锁定 SHA-256，和其他构建输入一样受校验。
- PassWall2：`luci-app-passwall2`，加上它默认需要的 Xray 核心和依赖。
- OpenClash：`luci-app-openclash`，加上 mihomo 内核。
- 构建时离线模拟一遍完整的 apk 依赖解析。缺依赖、版本不兼容或与默认镜像冲突时，构建失败。这部分可以复用 dikeckaan 快照里扩展构建器已有的逻辑。
- 扩展包不进入 `release/` 下的通用安装包，单独输出到 `release/extensions/`。

## 安装方式

扩展包只由 OpenWrt 里的扩展管理工具 `mu300-ext` 安装。它是固件自带的 ucode 程序，两种来源走同一条路径：

- **安装时导入**：安装器命令行 `--extension FILE`（可给多个），图形界面一个「导入扩展包…」按钮，默认文本中都不提任何具体扩展。导入时按格式、各文件 SHA-256、OpenWrt 版本、架构、平台、互斥组校验，通过后在安装计划里显示扩展选项和占用空间。默认不选，导入了也不自动勾选。选中的扩展包文件原样放进镜像的 `/etc/mu300/extensions/pending/`，安装器在 Android 侧不解包、不运行 apk。事务记录写明选中扩展的 id、版本和清单 SHA-256。
- **OpenWrt 中自行安装**：把 `.fusion-ext.zip` 上传到设备后执行 `mu300-ext install FILE`。以后 LuCI 可加一个中性的「扩展包」上传入口，未安装任何扩展时同样不显示具体扩展名。

`mu300-ext install` 依次执行：

1. 校验清单和每个文件的 SHA-256、OpenWrt 版本、架构、平台；与设备上已安装扩展的记录比较互斥组，同组已有另一个扩展时拒绝，并说明先卸载哪一个。
2. 只用包内 APK 做一次依赖模拟（`apk add --simulate --no-network`），会升级、降级、替换或删除已有软件包的，一律拒绝。
3. 一次 `apk add --no-network` 安装 `world` 中的全部软件包。apk 失败时整体回滚，不留下装了一半的扩展。
4. 写 `/etc/mu300/extensions/<id>.json`（id、版本、清单 SHA-256、安装的软件包），之后保留配置的更新和 OTA 依据它保留这个扩展。

首次启动时，一个只运行一次的启动脚本对 `pending/` 里的每个文件调用同一个 `mu300-ext install`，完成后删除待装文件，结果写系统日志和 `/etc/mu300/extensions/last-install.json`，便于 LuCI 显示。安装失败不影响系统启动，也不会重复尝试到卡住启动。

`mu300-ext list` 列出已安装扩展，`mu300-ext remove ID` 按记录卸载该扩展自己安装的软件包（`apk del`，同样先模拟，不删除默认镜像原有的软件包）。

### 实现细节（2026-11-29）

上面没定的细节，实现时这样定：

- **工具位置**：`/opt/mu300/bin/mu300-ext`，源码在 `openwrt/overlay/opt/mu300/bin/mu300-ext`（两套树各一份，内容相同）。MU300 镜像由 `openwrt/build-rootfs.sh` 放入并在 `/usr/bin/mu300-ext` 建链接；U30 Pro / F50 Pro 镜像由 `tools/u30pro-package.py` 放入，命令行靠 `/etc/profile.d/mu300.sh` 的 PATH 找到它。另有 `mu300-ext check FILE`：只做校验和模拟，什么都不改。
- **解包工具**：用镜像里已有的完整 busybox（`/opt/mu300/bin/busybox`，发行构建的必需输入，NTP 启动也依赖它）的 `unzip` 小程序，没有往默认镜像加任何软件包。ZIP 的中央目录由 `mu300-ext` 自己读，并与每个本地文件头核对；文件用 `unzip -p` 逐个输出到工作目录里由程序决定的文件名，压缩包里的路径不会落到设备上。busybox 缺 `unzip` 时，两套镜像的构建都直接失败。所以扩展包里的文件只能用存储或 deflate 压缩（`tools/build-extension.py` 就是这样写的），安装器导入时也按这一点拒绝。
- **平台**：`/etc/mu300/platform` 内容为 `u30pro` 时是 `ums9632`；没有这个文件是 MU300 镜像，即 `ums9620`；其他内容一律拒绝。安装器读安装包里 OpenWrt 载荷的同一组文件（`etc/openwrt_release`、`etc/apk/arch`、`etc/mu300/platform`）。
- **apk 的用法**：所有 apk 调用都带 `--no-network --repositories-file /dev/null`，不读设备上配置的软件源。模拟和安装都是 `apk add --allow-untrusted <world> <包内 APK 文件>`；设备上已装着同一版本的包不再传给 apk，也不记作这个扩展的包。apk 把按文件安装的包以哈希固定在 world 里，卸载时按名字 `apk del`，仍被别的包依赖的会留下并说明。
- **事务和回滚**：真正安装前，把当时的 world 和已安装软件包列表写进 `/etc/mu300/extensions/.transaction.json`，扩展记录写好后才删除它。apk 失败、结果与模拟不符，或上次在安装中途断电，都按这份记录 `apk del` 掉多出来的包；回滚仍有残留时记录改名为 `.transaction-failed.json` 并报告。同时只能运行一个 `mu300-ext`（`/var/lock/mu300-ext.lock`）。
- **扩展记录**：`/etc/mu300/extensions/<id>.json` 写 id、名称、版本、互斥组、清单 SHA-256、这个扩展装上的软件包、`world` 和时间。记录读不出来时拒绝再安装扩展（否则互斥组检查不可靠），`list` 照常显示其余记录。`last-install` 不能用作扩展 id。
- **启动脚本**：procd 服务 `/etc/init.d/mu300-extensions`，`START=99`，在其余服务之后、在后台启动一次 `mu300-ext install-pending`，没有待装文件也没有未完成的事务时什么都不做。正在处理的文件先改名为 `pending/.installing-<文件名>`；成功后删除，失败移到 `pending/failed/`，上次被中断的也移过去，都不会自动再试。手动重试：`mu300-ext install /etc/mu300/extensions/pending/failed/<文件>`。
- **安装器**：桌面安装器（两套树的 `desktop/installer.py`，以及打包后经 `openwrt-backend --cli` 调用的同一入口）接受 `--extension FILE`，可给多次；只用于新装和重装，与 `--update`、`--boot-openwrt`、各项检查一起给出时报错。只有一个可选时问「是 / 否」，同组两个时问「0 不安装 / 1 / 2」，直接回车都是不安装。选中的文件原样上传，在镜像里命名为 `<id>-<版本>.fusion-ext.zip`，由 `android-image.sh`（TF 卡为 `configure.sh`）复制进 `pending/` 并逐个核对 SHA-256。选择记在 `transaction.json`（需要重置再续装的方式，续装时沿用）或这次安装的备份目录里的 `extensions.json`；TF 卡和 userdata 镜像方式没有记录目录，只在输出里列出。图形界面的「导入扩展包…」按钮还没有做。

## WireGuard

- 默认镜像加入 `wireguard-tools` 和 `luci-proto-wireguard`。两套内核都已内置 `CONFIG_WIREGUARD=y`。
- `openwrt/no-vpn-payload.py` 的排除名单放行 `wg`，其余条目不变，对应的测试一起更新。

## 验证

- 离线：扩展包构建、清单校验、拒绝不匹配的包、互斥组、默认文本里不出现扩展名（用测试扫描安装器的界面、帮助和翻译）、离线安装到假根目录。
- 实机：只有 U30 Air / M3。分别验证不选、只选 PassWall2、只选 OpenClash 三种情况；验证保留配置的更新之后扩展仍在。Pro 只做离线测试。

## 构建方法与锁定版本（2026-11-29）

```sh
python3 tools/build-extension.py passwall2 --workspace WS --output release/extensions --default-rootfs MU300_ROOTFS \n    --check-rootfs U30PRO_ROOTFS --check-rootfs F50PRO_ROOTFS
python3 tools/build-extension.py openclash --workspace WS --output release/extensions --default-rootfs MU300_ROOTFS \n    --check-rootfs U30PRO_ROOTFS --check-rootfs F50PRO_ROOTFS
```

- 各 `*_ROOTFS` 是同一版发行的默认镜像：`mu300-openwrt.tar.gz`、含 `payload/mu300-openwrt.tar.gz` 的内层 ZIP，或已解开的目录。`--default-rootfs` 的镜像决定闭包：依赖模拟用它的 apk 数据库、密钥和软件源列表。每个镜像按 `etc/mu300/release.json` 的 profile 对应平台（mu300 为 ums9620，u30pro、f50pro 为 ums9632）；配方声明的每个平台都要有镜像，否则在取源码和编译之前就停止。
- 配方在 `openwrt/extensions/<id>/recipe.json`。容器引擎用 `--container-engine`（默认 `docker`；Linux 主机上可用 `tools/fusion-podman/docker` 并设置 `FUSION_PODMAN`）。SDK 放在新的命名卷 `fusion-ext-sdk-25.12.6`，不改动已有的构建卷。依赖模拟在 aarch64 容器 `u30pro-rootfs:25.12.6` 里跑（x86-64 主机经 qemu binfmt）。
- 输出：`release/extensions/<id>-<版本>.fusion-ext.zip`。构建中间文件、下载和 apk 索引缓存在 `WS/extensions/`；首次之后加 `--offline` 可只用缓存。
- 构建依次：按提交取源码 → 在 SDK 里编译 → 对默认镜像 + 官方 25.12.6 源 + 新编译的 APK 模拟 `apk add <world>`（任何对默认镜像已有软件包的升级、降级、替换、删除，以及缺依赖，都使构建失败）→ 收集闭包 → 写 `extension.json` 和 `LICENSES/` → 在每个给出的镜像上只用包内 APK 再模拟一次（不联网、不连软件源，即 `mu300-ext` 的安装方式）→ 用 `installer/backend/extension.py` 校验。
- 官方源的 APK 由 apk 按已签名索引校验下载；这些单个 APK 本身不带签名，所以构建只记录下载时的 SHA-256，复用缓存时核对。自己编译的 APK 未签名，安装时需要 `--allow-untrusted`（清单签名方案见上文，尚未定）。
- 离线测试：`python3 tools/tests/test-extension-build.py`、`python3 installer/tests/test_extension.py`、`python3 -m unittest tests.test_desktop_extensions tests.test_mu300_ext`。`test_mu300_ext` 在目标 rootfs 容器里运行真实的 `mu300-ext` 和 busybox `unzip`，apk 换成 `tests/fixtures/fake-apk`；需要 `MU300_TEST_RUNTIME_IMAGE=localhost/u30pro-rootfs:25.12.6` 和 `MU300_TEST_BUSYBOX`（发行输入里的完整 busybox）。再给 `MU300_TEST_EXTENSIONS`（构建好的扩展包目录）和 `MU300_TEST_DEFAULT_ROOTFS`（默认镜像的 `mu300-openwrt.tar.gz`）时，还会用真实 apk 对默认镜像的软件包数据库模拟每个扩展包；对三个镜像各运行一次。

| 扩展 | 版本 | 上游（锁定提交） | 许可 |
| --- | --- | --- | --- |
| PassWall2 | 26.11.23-2 | Openwrt-Passwall/openwrt-passwall2 `8900ebcb`（原 xiaorouji 地址已失效） | GPL-3.0-only |
| 包配方 | | Openwrt-Passwall/openwrt-passwall-packages `1ad22706` | 无许可文件，按组件 |
| Xray-core | 26.11.9（源码编译，Go 1.27） | XTLS/Xray-core `676eaf66` | MPL-2.0 |
| geoview | 0.2.9（源码编译） | snowie2000/geoview `eab57dff` | Apache-2.0（配方声明，上游无许可文件） |
| tcping | 0.3（源码编译） | Lienol/tcping `db910183` | GPL-2.0-only |
| chinadns-ng | 2025.08.09（上游预编译二进制，未重编） | zfl9/chinadns-ng `23af4b1b`，SHA-256 `42ddd494…` | AGPL-3.0-only |
| OpenClash | 0.48.002-1 | vernesong/OpenClash `e553e82e` | GPL-3.0-only |
| mihomo | 1.19.34（上游发行二进制，未重编） | MetaCubeX/mihomo `0455d0d2`，SHA-256 `daaf78a6…`，装到 `/etc/openclash/core/clash_meta` | GPL-3.0-only |

- PassWall2 不含 sing-box 及可选的 Shadowsocks/Hysteria/Haproxy 组件。两个扩展的 `world` 除应用外，还含上游 Kconfig 在 firewall4 下默认选中的包（`kmod-nft-socket`、`kmod-nft-tproxy`、`luci-compat`、`kmod-inet-diag` 等），因为应用 APK 自己的依赖里没有它们。
- 各镜像的软件包集合不同（U30 Pro、F50 Pro 由各自的打包工具组装），所以闭包要在每个平台的镜像上验证。B1 时只按 mu300 镜像构建，PassWall2 在 Pro 镜像上缺 `coreutils` 和 `resolveip`（交接文档 B1 的问题 2）；Pro 清单随后补了空的 `coreutils` 基础包和 WireGuard。PassWall2 build 2 的重建原因：默认镜像加入 WireGuard 后自带 `resolveip`，build 1 的闭包里那份 `resolveip` 会替换系统已有的包，`mu300-ext` 的模拟按规则拒绝；build 2 按新默认镜像重新收集闭包。
- 内核模块包（`kmod-*`）来自官方源里与基础镜像内核记录一致的版本；运行内核是否内置对应功能不在构建时验证（两套内核配置里 TUN、NFT_TPROXY、NFT_SOCKET 为内置；U30 Air 已在 B1 实机上创建 `socket transparent` 与 `tproxy` 规则，Pro 未实测）。
