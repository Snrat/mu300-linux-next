# 扩展包设计

本文定义安装器的「扩展包」机制。第一批扩展包是 PassWall2 和 OpenClash。

## 已定的要求（2026-11-29）

1. **默认镜像不带代理软件**：发行版里没有 PassWall2、OpenClash 或它们的内核程序。原生 WireGuard 不受此限，直接放进默认镜像，见下文「WireGuard」一节。
2. **扩展包是独立的文件**：不随通用安装包分发。用户需要时单独获取，可以在安装时导入，也可以在 OpenWrt 运行后自行安装。
3. **默认完全看不到扩展**：没有导入扩展包时，安装器的界面、命令行帮助、提示、日志和翻译文本里，都不出现 PassWall2、OpenClash 或任何具体扩展的名字。安装器里只有一个中性的入口，叫「导入扩展包…」。
4. **导入后才显示选项**：导入的扩展包通过校验后，安装器才按它清单里写的名称显示对应选项。
5. **同组的扩展只能选一个**：PassWall2 和 OpenClash 都会接管 DNS 和透明代理规则，同时启用会互相冲突。所以它们属于同一个互斥组 `proxy`：可以都不选，也可以选其中一个，但不能两个都选。只导入了一个时，显示为一个复选框；同组导入了两个时，显示为单选：「不安装 / A / B」。
6. **安装只在 OpenWrt 里进行**（2026-11-29 用户决定）：Android 侧不运行 apk，也不执行任何软件包脚本。安装器最多只把用户选中的扩展包文件原样放进镜像，由 OpenWrt 自己安装。

2026-12-02 追加（阶段 F，R2 之前完成）：

7. **在 OpenWrt 里选装和更新**：扩展包发布在本仓库 GitHub Releases 的固定发布 `extensions`，附发布密钥签名的扩展索引。设备网页“系统 → 扩展包”列出适合本机的扩展，选中后下载、验签、安装；已装的扩展可以单独更新。要求 3 只约束安装器；OpenWrt 的扩展包页面按用户决定显示可装扩展的名字。
8. **扩展有自己的更新节奏**：可以随时发布新版本，不跟系统版本走。系统整包更新时自动保留并重新安装已装的扩展。
9. **扩展包签名**：扩展包和扩展索引都用发布密钥签名。未签名的扩展包默认拒绝，只有命令行明确允许时才装。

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
- `patches`（可选）：构建时对上游源码做的修改，每项记录软件包、来源、包内文件和 SHA-256。补丁原文放在包内 `LICENSES/patches/`，作为 GPL 要求的修改说明。格式 1 的读取方（`installer/backend/extension.py`、`mu300-ext`）只接受 `LICENSES/` 下的额外文件，且忽略不认识的清单字段，所以已装好的设备也能安装带补丁的包。
- `openwrt`、`arch`、`platforms` 和当前载荷不一致时，安装器拒绝导入，并说明原因。
- **签名**：包里可以有 `extension.json.sig`，是对 `extension.json` 原始字节的 SSH 签名（`ssh-keygen -Y sign`，命名空间 `mu300-fusion-extension`，不超过 64 KiB）。清单列着每个 APK 的 SHA-256，所以签名覆盖整个包，离线拿到的包也能确认来源。校验用发布密钥和 `fusion-signers`，见 [FUSION-SIGNING.zh-CN.md](FUSION-SIGNING.zh-CN.md)。设备上由 `mu300-ext` 解出清单和签名，交给更新器的辅助程序（`/opt/mu300/lib/fusion-update/fusion_update.py verify-extension`）用镜像里的 `fusion_signature.py` 和 `fusion-signers` 校验；电脑上由 `installer/backend/extension.py` 的 `check_origin` 校验。签名不对一律拒绝；没有签名时默认拒绝，只有命令行加 `--allow-unsigned`（设备）或 `--allow-unsigned-extension`（桌面安装器）才装。R1 时构建的两个包没有签名，签名后重新发布。

## 构建

- 由 `tools/build-extension.py` 构建，复用现有的 OpenWrt SDK 容器流水线（编 LPAC 和 hostapd 用的就是它）。所有上游源码都锁定提交，下载的内核程序锁定 SHA-256，和其他构建输入一样受校验。
- PassWall2：`luci-app-passwall2`，加上它默认需要的 Xray 核心和依赖，以及 sing-box 核心（build 3 起）。
- OpenClash：`luci-app-openclash`，加上 mihomo 内核。
- 构建时离线模拟一遍完整的 apk 依赖解析。缺依赖、版本不兼容或与默认镜像冲突时，构建失败。这部分可以复用 dikeckaan 快照里扩展构建器已有的逻辑。
- 扩展包不进入 `release/` 下的通用安装包，单独输出到 `release/extensions/`。

## 签名与发布

- **签名扩展包**：与通用包同一流程，在密钥所在的电脑上做：
  ```sh
  python3 tools/fusion-sign.py extension-extract PACKAGE --out DIR      # 写出 DIR/extension.json
  ssh-keygen -Y sign -f KEY -n mu300-fusion-extension DIR/extension.json
  python3 tools/fusion-sign.py extension-attach PACKAGE DIR/extension.json.sig OUTPUT
  ```
  `extension-attach` 先用仓库的 `fusion-signers` 校验签名，再把 `extension.json.sig` 放在清单后面写出新包，其余成员的字节和压缩方式不变；已签名的包和已存在的输出都拒绝。
- **扩展索引** `fusion-extensions.json`（`installer/backend/fusion_extensions.py`，只用标准库，发布工具和设备共用）：每个扩展、OpenWrt 版本和架构一条，写 id、名称、互斥组、版本、平台、文件名（`<id>-<版本>.fusion-ext.zip`）、大小、SHA-256、清单 SHA-256、APK 总量、中英文说明（`openwrt/extensions/catalog-descriptions.json`）和各组件的许可与源码地址。同一个扩展可以有多条，分别对应不同的 OpenWrt 版本；它们的版本号要不同，因为文件名由 id 和版本组成。索引用命名空间 `mu300-fusion-extensions` 签名。
- **发布位置**：本仓库 GitHub Releases 的固定发布 `extensions`，不标记为最新，`releases/latest` 仍指向系统版本。设备默认从 `https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json` 取索引，扩展包从索引所在的目录取（跟随重定向之后），可以在网页或 uci `fusion_update.main.extensions_source` 改成镜像。
- **发布步骤**：签好名的包放进一个目录，然后
  ```sh
  python3 tools/fusion-release.py extensions-index DIR            # 写 DIR/fusion-extensions.json
  ssh-keygen -Y sign -f KEY -n mu300-fusion-extensions DIR/fusion-extensions.json
  python3 tools/fusion-release.py extensions-check DIR            # 索引签名、每个包的大小、摘要、签名和清单
  python3 tools/fusion-release.py extensions-publish DIR [--yes]
  ```
  `extensions-publish` 先上传新的扩展包（发布 `extensions` 不存在时用 `--latest=false` 新建），再用 `--clobber` 替换索引和签名，所以设备不会看到指向缺失文件的索引。已发布的同名文件只能是同样大小，已发布的扩展包从不替换；新构建要换版本号。不加 `--yes` 只打印命令。每次发布前都先问用户。

## 安装方式

扩展包只由 OpenWrt 里的扩展管理工具 `mu300-ext` 安装。它是固件自带的 ucode 程序，几种来源走同一条路径：

- **设备网页“系统 → 扩展包”**：打开页面或点“检查扩展”时，`fusion-update extensions` 取扩展索引并验签，列出适合本机（OpenWrt 版本、架构、平台）的扩展。已装的写版本、签名者、索引里有没有新构建，带“更新”“卸载”；可装的写大小、互斥组、说明、许可和源码出处，带“安装”。与已装扩展同属一个互斥组的不能装，页面说明要先卸载哪一个。安装、更新、卸载各确认一次，下载有进度；后台不轮询，只在操作进行中查询状态。也可以上传签名的扩展包离线安装：文件只能写到 Linux 分区上固定的一个位置，`fusion-update extension-install-file` 校验签名和是否适合本机，未签名的拒绝并删除。页面还显示等待首次启动安装的包和首次启动安装失败的包。中英土三种语言。
- **命令行**：`fusion-update extensions` 取索引，`fusion-update extension-install ID` 按索引下载（断点续传，核对大小和 SHA-256，再校验包的签名和是否适合本机）后交给 `mu300-ext install`；`fusion-update extension-remove ID` 卸载。也可以直接 `mu300-ext install FILE`。这些操作与系统更新共用一把锁，状态写在 `extensions-status.json`。
- **安装时导入**：安装器命令行 `--extension FILE`（可给多个），默认文本中都不提任何具体扩展。导入时按格式、各文件 SHA-256、签名、OpenWrt 版本、架构、平台、互斥组校验，通过后在安装计划里显示扩展选项和占用空间。默认不选，导入了也不自动勾选。选中的扩展包文件原样放进镜像的 `/etc/mu300/extensions/pending/`，安装器在 Android 侧不解包、不运行 apk。事务记录写明选中扩展的 id、版本和清单 SHA-256。

`mu300-ext install` 依次执行：

1. 校验清单和每个文件的 SHA-256；校验签名；检查 OpenWrt 版本、架构、平台；与设备上已安装扩展的记录比较互斥组，同组已有另一个扩展时拒绝，并说明先卸载哪一个。
2. 只用包内 APK 做一次依赖模拟（`apk add --simulate --no-network`）。新装时会升级、降级、替换或删除已有软件包的，一律拒绝；更新时只允许改动这个扩展自己记录里的软件包。
3. 一次 `apk add --no-network` 安装 `world` 中的全部软件包。apk 失败时整体回滚，不留下装了一半的扩展；更新失败时用保留的旧版本副本装回去。
4. 写 `/etc/mu300/extensions/<id>.json`（id、版本、清单 SHA-256、签名者、安装的软件包），把这个扩展包本身保留为 `/etc/mu300/extensions/packages/<id>.fusion-ext.zip`。系统整包更新和以后的更新都靠这份副本。

首次启动时，一个只运行一次的启动脚本对 `pending/` 里的每个文件调用同一个 `mu300-ext install`，完成后删除待装文件，结果写系统日志和 `/etc/mu300/extensions/last-install.json`，网页上显示。安装失败不影响系统启动，也不会重复尝试到卡住启动。放进 `pending/` 的一方（桌面安装器或系统更新）已经替用户决定过来源，所以这里接受未签名的包；带签名的仍要校验通过。

`mu300-ext list` 列出已安装扩展（`--json` 还写签名者和有没有保留副本），`mu300-ext remove ID` 按记录卸载该扩展自己安装的软件包（`apk del`，同样先模拟，不删除默认镜像原有的软件包），同时删除保留的副本。

## 更新

同一个扩展的新版本直接 `install`，不必先卸载（网页的“更新”就是这样）：

- 模拟可以新增软件包，也可以升级、降级或替换这个扩展记录里的软件包；改动别的软件包仍然拒绝。
- 装好后，旧版本有、新版本不再需要的软件包用 `apk del` 删除（先模拟；仍被别的包依赖的会留下，并记在扩展记录里）。
- 会改动已装软件包的更新，需要保留的旧版本副本作为退路。fusion-1.0.0 装的扩展没有副本，先用同一版本的包再 `install` 一次即可补上副本，不改动软件包。只新增软件包的更新不需要副本。
- 失败或中途断电时，用副本里旧版本的 APK 把改过版本的软件包装回去，再删掉新加的软件包；仍有残留时事务记录改名为 `.transaction-failed.json` 并报告。
- 配置：apk 遇到与软件包默认内容不同的 `/etc` 文件（用户改过的，或系统更新时带回来的）会保留现有文件，把新默认内容写成 `*.apk-new`。`mu300-ext` 删除这些扩展软件包留下的 `*.apk-new`，配置保持原样，并在输出里列出；别的软件包的 `*.apk-new` 不动。

## 系统整包更新时保留扩展

`fusion-update apply`（网页“系统更新”和便携入口 `--update` 都走它）在改动任何东西之前，为每个已装扩展找一个适合新系统（新根文件系统里的 OpenWrt 版本、架构、平台）的包，依次取：

1. 便携入口用 `--extension FILE` 给的包（随更新包一起上传；未签名的算用户的选择，签名不对的拒绝）；
2. 保留的副本；
3. 扩展索引里适合新系统的那一条，下载后核对大小、SHA-256、签名和是否适合。

有任何一个扩展找不到包时停下，列出缺哪些扩展，系统不变；用户可以先卸载它们，或用 `--extension` 提供。R1 设备没有副本，从扩展索引取。

新系统解包、设置迁移完成、切换之前（`mu300-update` 的 `apply_one` 调用 `new_system_hook`），在新系统里：

- 把这些包放进 `/etc/mu300/extensions/pending/`，首次启动由 `mu300-ext install-pending` 离线重新安装；
- 删掉带过去的扩展记录、副本和未完成的事务记录（新系统的软件包数据库里还没有这些扩展）；
- 把扩展的软件包从“用户自装包”名单（`/etc/mu300/user-packages/wanted` 和 `files`）里去掉，首次启动不会去官方软件源找它们；
- 把被挪到 `/etc/mu300/orphaned-config` 的扩展配置放回 `/etc/config`；
- 复制只属于扩展软件包的 `/etc` 目录，例如 `/etc/openclash` 里的配置、订阅和内核；`/etc/config`、`/etc/init.d` 这类别的软件包也用的目录不复制。

回退到上一版本时，旧系统里的扩展记录、副本和软件包原样都在。

### 实现细节（2026-11-29）

上面没定的细节，实现时这样定：

- **工具位置**：`/opt/mu300/bin/mu300-ext`，源码在 `openwrt/overlay/opt/mu300/bin/mu300-ext`（两套树各一份，内容相同）。MU300 镜像由 `openwrt/build-rootfs.sh` 放入并在 `/usr/bin/mu300-ext` 建链接；U30 Pro / F50 Pro 镜像由 `tools/u30pro-package.py` 放入，命令行靠 `/etc/profile.d/mu300.sh` 的 PATH 找到它。另有 `mu300-ext check FILE`：只做校验和模拟，什么都不改。
- **解包工具**：用镜像里已有的完整 busybox（`/opt/mu300/bin/busybox`，发行构建的必需输入，NTP 启动也依赖它）的 `unzip` 小程序，没有往默认镜像加任何软件包。ZIP 的中央目录由 `mu300-ext` 自己读，并与每个本地文件头核对；文件用 `unzip -p` 逐个输出到工作目录里由程序决定的文件名，压缩包里的路径不会落到设备上。busybox 缺 `unzip` 时，两套镜像的构建都直接失败。所以扩展包里的文件只能用存储或 deflate 压缩（`tools/build-extension.py` 就是这样写的），安装器导入时也按这一点拒绝。
- **平台**：`/etc/mu300/platform` 内容为 `u30pro` 时是 `ums9632`；没有这个文件是 MU300 镜像，即 `ums9620`；其他内容一律拒绝。安装器读安装包里 OpenWrt 载荷的同一组文件（`etc/openwrt_release`、`etc/apk/arch`、`etc/mu300/platform`）。
- **apk 的用法**：所有 apk 调用都带 `--no-network --repositories-file /dev/null`，不读设备上配置的软件源。模拟和安装都是 `apk add --allow-untrusted <world> <包内 APK 文件>`；设备上已装着同一版本的包不再传给 apk，也不记作这个扩展的包。apk 把按文件安装的包以哈希固定在 world 里，卸载时按名字 `apk del`，仍被别的包依赖的会留下并说明。
- **事务和回滚**：真正安装前，把当时的 world 和已安装软件包列表写进 `/etc/mu300/extensions/.transaction.json`，扩展记录写好后才删除它。apk 失败、结果与模拟不符，或上次在安装中途断电，都按这份记录 `apk del` 掉多出来的包；回滚仍有残留时记录改名为 `.transaction-failed.json` 并报告。同时只能运行一个 `mu300-ext`（`/var/lock/mu300-ext.lock`）。
- **扩展记录**：`/etc/mu300/extensions/<id>.json` 写 id、名称、版本、互斥组、清单 SHA-256、签名者（未签名为 null）、这个扩展装上的软件包、`world` 和时间。记录读不出来时拒绝再安装扩展（否则互斥组检查不可靠），`list` 照常显示其余记录。`last-install` 不能用作扩展 id。
- **保留副本**：安装前先把扩展包复制成 `packages/<id>.fusion-ext.zip.part`，空间不够时在动 apk 之前就停下；扩展记录写好以后才改名为正式副本。所以中途断电时，记录还是旧的就按旧副本回滚，记录已是新的就只把副本放到位。
- **启动脚本**：procd 服务 `/etc/init.d/mu300-extensions`，`START=99`，在其余服务之后、在后台启动一次 `mu300-ext install-pending`，没有待装文件也没有未完成的事务时什么都不做。正在处理的文件先改名为 `pending/.installing-<文件名>`；成功后删除，失败移到 `pending/failed/`，上次被中断的也移过去，都不会自动再试。手动重试：`mu300-ext install /etc/mu300/extensions/pending/failed/<文件>`。
- **安装器**：桌面安装器（两套树的 `desktop/installer.py`，以及打包后经 `openwrt-backend --cli` 调用的同一入口）接受 `--extension FILE`，可给多次；只用于新装和重装，与 `--update`、`--boot-openwrt`、各项检查一起给出时报错。只有一个可选时问「是 / 否」，同组两个时问「0 不安装 / 1 / 2」，直接回车都是不安装。选中的文件原样上传，在镜像里命名为 `<id>-<版本>.fusion-ext.zip`，由 `android-image.sh`（TF 卡为 `configure.sh`）复制进 `pending/` 并逐个核对 SHA-256。选择记在 `transaction.json`（需要重置再续装的方式，续装时沿用）或这次安装的备份目录里的 `extensions.json`；TF 卡和 userdata 镜像方式没有记录目录，只在输出里列出。导入时校验签名（安装包里随附 `fusion_signature.py` 和 `fusion-signers`），未签名的包要加 `--allow-unsigned-extension`。图形界面的「导入扩展包…」按钮还没有做。

## WireGuard

- 默认镜像加入 `wireguard-tools` 和 `luci-proto-wireguard`。两套内核都已内置 `CONFIG_WIREGUARD=y`。
- `openwrt/no-vpn-payload.py` 的排除名单放行 `wg`，其余条目不变，对应的测试一起更新。

## 验证

- 离线：扩展包构建、清单校验、签名、拒绝不匹配的包、互斥组、默认文本里不出现扩展名（用测试扫描安装器的界面、帮助和翻译）、离线安装到假根目录；原地更新、回滚和断电恢复；扩展索引的生成、校验和发布命令；系统整包更新时的保留（给定文件、副本、索引三种来源，缺包时不改动）；网页的后端和浏览器测试。
- 真实 apk 3.0.5（B20 的 MU300 根文件系统做容器，离线）：两个 R1 扩展包按系统整包更新的方式重装（软件包不经脚本删除，配置和 `/etc/openclash` 从旧系统带回后再装），改过的 UCI 设置、`/etc/openclash` 里改过和新加的文件都保留，不留 `*.apk-new`；用 SDK 的 `apk mkpkg` 造的两个版本验证原地升级、降级、删除旧版本独有的包和配置保留。
- 实机：只有 U30 Air / M3。分别验证不选、只选 PassWall2、只选 OpenClash 三种情况；验证系统整包更新之后扩展仍在，以及网页上的安装、更新、卸载和互斥组提示。Pro 只做离线测试。

## 构建方法与锁定版本（2026-11-29）

```sh
python3 tools/build-extension.py passwall2 --workspace WS --output release/extensions --default-rootfs MU300_ROOTFS \n    --check-rootfs U30PRO_ROOTFS --check-rootfs F50PRO_ROOTFS
python3 tools/build-extension.py openclash --workspace WS --output release/extensions --default-rootfs MU300_ROOTFS \n    --check-rootfs U30PRO_ROOTFS --check-rootfs F50PRO_ROOTFS
```

- 各 `*_ROOTFS` 是同一版发行的默认镜像：`mu300-openwrt.tar.gz`、含 `payload/mu300-openwrt.tar.gz` 的内层 ZIP，或已解开的目录。`--default-rootfs` 的镜像决定闭包：依赖模拟用它的 apk 数据库、密钥和软件源列表。每个镜像按 `etc/mu300/release.json` 的 profile 对应平台（mu300 为 ums9620，u30pro、f50pro 为 ums9632）；配方声明的每个平台都要有镜像，否则在取源码和编译之前就停止。
- 配方在 `openwrt/extensions/<id>/recipe.json`。容器引擎用 `--container-engine`（默认 `docker`；Linux 主机上可用 `tools/fusion-podman/docker` 并设置 `FUSION_PODMAN`）。SDK 放在新的命名卷 `fusion-ext-sdk-25.12.6`，不改动已有的构建卷。依赖模拟在 aarch64 容器 `u30pro-rootfs:25.12.6` 里跑（x86-64 主机经 qemu binfmt）。
- 输出：`release/extensions/<id>-<版本>.fusion-ext.zip`。构建中间文件、下载和 apk 索引缓存在 `WS/extensions/`；首次之后加 `--offline` 可只用缓存。
- 配方的软件包可以列出 `patches`（文件在 `openwrt/extensions/<id>/patches/`）。SDK 构建在核对 Makefile 之后，按顺序用 `patch -p1 --fuzz=0` 打到复制出的包目录上，先试打一遍，任何一处对不上就停止。补丁计入配方指纹，并随包发出（见上文“扩展包格式”）。改了内容的软件包要同时提高 `release`，否则已装旧版的设备升级时，apk 会把同版本号的包当作没变。
- 构建依次：按提交取源码 → 在 SDK 里编译 → 对默认镜像 + 官方 25.12.6 源 + 新编译的 APK 模拟 `apk add <world>`（任何对默认镜像已有软件包的升级、降级、替换、删除，以及缺依赖，都使构建失败）→ 收集闭包 → 写 `extension.json` 和 `LICENSES/` → 在每个给出的镜像上只用包内 APK 再模拟一次（不联网、不连软件源，即 `mu300-ext` 的安装方式）→ 用 `installer/backend/extension.py` 校验。
- 官方源的 APK 由 apk 按已签名索引校验下载；这些单个 APK 本身不带签名，所以构建只记录下载时的 SHA-256，复用缓存时核对。自己编译的 APK 未签名，apk 安装时用 `--allow-untrusted`；来源由扩展包的清单签名保证（见上文“扩展包格式”）。构建出的包本身未签名，发布前按“签名与发布”签名。
- 离线测试：`python3 tools/tests/test-extension-build.py`、`python3 installer/tests/test_extension.py`、`python3 -m unittest tests.test_desktop_extensions tests.test_mu300_ext`。`test_mu300_ext` 在目标 rootfs 容器里运行真实的 `mu300-ext` 和 busybox `unzip`，apk 换成 `tests/fixtures/fake-apk`（它也模拟升级和 `*.apk-new`）；需要 `MU300_TEST_RUNTIME_IMAGE=localhost/u30pro-rootfs:25.12.6` 和 `MU300_TEST_BUSYBOX`（发行输入里的完整 busybox）。签名扩展包的用例要调用更新器的 python3 辅助程序，只在带 python3 的镜像里运行（例如用 `podman import --arch arm64` 导入一份发行的 `mu300-openwrt.tar.gz`），主机还要有 `ssh-keygen`。再给 `MU300_TEST_EXTENSIONS`（构建好的扩展包目录）和 `MU300_TEST_DEFAULT_ROOTFS`（默认镜像的 `mu300-openwrt.tar.gz`）时，还会用真实 apk 对默认镜像的软件包数据库模拟每个扩展包，并按系统整包更新的方式真实重装一遍（`RealReinstall`）；对三个镜像各运行一次。扩展索引和发布命令见 `tests/test_fusion_extensions.py`，设备端见 `tests/test_fusion_update.py` 的 `Extensions`，网页见 `tests/test_fusion_extensions_page.py` 和 `openwrt/tests/fusion-extensions-browser.py`。

| 扩展 | 版本 | 上游（锁定提交） | 许可 |
| --- | --- | --- | --- |
| PassWall2 | 26.11.23-3（`luci-app-passwall2` 26.11.23-r2，带补丁 0001） | Openwrt-Passwall/openwrt-passwall2 `8900ebcb` | GPL-3.0-only |
| 包配方 | | Openwrt-Passwall/openwrt-passwall-packages `1ad22706` | 无许可文件，按组件 |
| Xray-core | 26.11.9（源码编译，Go 1.27） | XTLS/Xray-core `676eaf66` | MPL-2.0 |
| geoview | 0.2.9（源码编译） | snowie2000/geoview `eab57dff` | Apache-2.0（配方声明，上游无许可文件） |
| tcping | 0.3（源码编译） | Lienol/tcping `db910183` | GPL-2.0-only |
| chinadns-ng | 2025.08.09（上游预编译二进制，未重编） | zfl9/chinadns-ng `23af4b1b`，SHA-256 `42ddd494…` | AGPL-3.0-only |
| sing-box | 1.13.21-r1（OpenWrt 25.12.6 官方源的签名包，未重编） | SagerNet/sing-box，openwrt/packages `net/sing-box` | GPL-3.0-or-later |
| OpenClash | 0.48.002-1 | vernesong/OpenClash `e553e82e` | GPL-3.0-only |
| mihomo | 1.19.34（上游发行二进制，未重编） | MetaCubeX/mihomo `0455d0d2`，SHA-256 `daaf78a6…`，装到 `/etc/openclash/core/clash_meta` | GPL-3.0-only |

- PassWall2 从 build 3 起带 sing-box 核心，用官方签名包 1.13.21。它的编译标签是 quic、utls、wireguard、gvisor、clash_api、tailscale；PassWall2 按这些标签提供 sing-box 节点类型，没有 grpc（标准 gRPC）、shadowsocksr 和 naive 出站。可选的 Shadowsocks/Hysteria/Haproxy 组件仍不包含。两个扩展的 `world` 除应用外，还含上游 Kconfig 在 firewall4 下默认选中的包（`kmod-nft-socket`、`kmod-nft-tproxy`、`luci-compat`、`kmod-inet-diag` 等），因为应用 APK 自己的依赖里没有它们。
- 各镜像的软件包集合不同（U30 Pro、F50 Pro 由各自的打包工具组装），所以闭包要在每个平台的镜像上验证。B1 时只按 mu300 镜像构建，PassWall2 在 Pro 镜像上缺 `coreutils` 和 `resolveip`（交接文档 B1 的问题 2）；Pro 清单随后补了空的 `coreutils` 基础包和 WireGuard。PassWall2 build 2 的重建原因：默认镜像加入 WireGuard 后自带 `resolveip`，build 1 的闭包里那份 `resolveip` 会替换系统已有的包，`mu300-ext` 的模拟按规则拒绝；build 2 按新默认镜像重新收集闭包。build 3（2026-12-02）加入 sing-box 和补丁 0001：PassWall2 页面原先只看 `lsmod` 里有没有 `nft_redir` 和 `nft_tproxy`，而两套内核把它们编进了内核，`lsmod` 里看不到。页面因此在 U30 Air 上报“缺少组件，透明代理不可用”，并藏起“本机代理”“客户端代理”和“TCP 代理方式”，其实规则能正常加载。补丁让它同时读取运行内核的 `modules.builtin`。
- 内核模块包（`kmod-*`）来自官方源里与基础镜像内核记录一致的版本；运行内核是否内置对应功能不在构建时验证（两套内核配置里 TUN、NFT_TPROXY、NFT_SOCKET 为内置；U30 Air 已在 B1 实机上创建 `socket transparent` 与 `tproxy` 规则，Pro 未实测）。
