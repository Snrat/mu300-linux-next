# 扩展包设计

本文定义安装器的「扩展包」机制。第一批扩展包是 PassWall2 和 OpenClash；2026-12-02 加入 Nikki 和 HomeProxy（见文末「Nikki 与 HomeProxy」），2026-12-23 加入上网认证（见文末「上网认证」），它是第一个不属于互斥组、源码在本仓库里的扩展。

## 已定的要求（2026-11-29）

1. **默认镜像不带代理软件**：发行版里没有 PassWall2、OpenClash 或它们的内核程序。原生 WireGuard 不受此限，直接放进默认镜像，见下文「WireGuard」一节。
2. **扩展包是独立的文件**：不随通用安装包分发。用户需要时单独获取，可以在安装时导入，也可以在 OpenWrt 运行后自行安装。
3. **默认完全看不到扩展**：没有导入扩展包时，安装器的界面、命令行帮助、提示、日志和翻译文本里，都不出现 PassWall2、OpenClash 或任何具体扩展的名字。安装器里只有一个中性的入口，叫「导入扩展包…」。
4. **导入后才显示选项**：导入的扩展包通过校验后，安装器才按它清单里写的名称显示对应选项。
5. **同组的扩展只能选一个**：PassWall2 和 OpenClash 都会接管 DNS 和透明代理规则，同时启用会互相冲突。所以它们属于同一个互斥组 `proxy`：可以都不选，也可以选其中一个，但不能两个都选。只导入了一个时，显示为一个复选框；同组导入了两个时，显示为单选：「不安装 / A / B」。后来加入的 Nikki 和 HomeProxy 同样接管 DNS 和透明代理，也属于 `proxy`；同组导入多个时单选项随之增加。
6. **安装只在 OpenWrt 里进行**（2026-11-29 用户决定）：Android 侧不运行 apk，也不执行任何软件包脚本。安装器最多只把用户选中的扩展包文件原样放进镜像，由 OpenWrt 自己安装。

2026-12-02 追加（阶段 F，R2 之前完成）：

7. **在 OpenWrt 里选装和更新**：扩展包发布在本仓库 GitHub Releases 的固定发布 `extensions`，附发布密钥签名的扩展索引。设备网页“系统 → 扩展包”列出适合本机的扩展，选中后下载、验签、安装；已装的扩展可以单独更新。要求 3 只约束安装器；OpenWrt 的扩展包页面按用户决定显示可装扩展的名字。
8. **扩展有自己的更新节奏**：可以随时发布新版本，不跟系统版本走。系统整包更新时自动保留并重新安装已装的扩展。
9. **扩展包签名**：扩展包和扩展索引都用发布密钥签名。未签名的扩展包默认拒绝，只有命令行明确允许时才装。

2026-12-03/04 追加（阶段 G，R3 fusion-1.2.0）：

10. **四个代理扩展同属互斥组 `proxy`**：PassWall2、OpenClash、Nikki、HomeProxy 都接管 DNS 和透明代理，同时只能装一个。
11. **扩展合集**：除了照常发布的单个扩展包，另发一个签名的合集文件，里面是这几个单独签名的扩展包和签名的扩展索引，安装时从中选一个。格式见下文「扩展合集」。合集放在发布 `extensions` 里，每个版本发布也附一份当时的合集（用户 2026-12-06 决定，`fusion-release.py check` 要求有它）。
12. **切换要确认，并删除旧扩展的配置**：同组已装另一个扩展时，确认后先卸载它、删除它的配置（不留备份），再装新的；失败时恢复旧扩展和它的配置。设备网页和电脑安装器都提供选择。设备部分见下文「切换互斥组中的扩展」；电脑安装器的合集导入和选择见下文「安装时导入」（G8，2026-12-06）。电脑安装器只往新装或重装的镜像里放扩展，镜像里还没有已装的扩展，所以那里没有切换。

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
- `min_system`（可选，如 `"fusion-1.4.0"`）：能运行这个扩展的最早的 Fusion 版本。只在扩展确实用不了旧系统时才写，平时不写；在配方 `recipe.json` 里写，构建时带进清单，扩展索引从清单抄过去。比较规则与系统更新相同（`fusion-1.4.0-rc1` 早于 `fusion-1.4.0`）。系统较旧或读不出自己的版本时，`mu300-ext`、`fusion-update` 和桌面安装器都拒绝安装，并说明先升级系统。fusion-1.3.3 及以前的系统不认识这个字段，会照常安装，所以需要它们也遵守时，光写这个字段不够。
- **签名**：包里可以有 `extension.json.sig`，是对 `extension.json` 原始字节的 SSH 签名（`ssh-keygen -Y sign`，命名空间 `mu300-fusion-extension`，不超过 64 KiB）。清单列着每个 APK 的 SHA-256，所以签名覆盖整个包，离线拿到的包也能确认来源。校验用发布密钥和 `fusion-signers`，见 [FUSION-SIGNING.zh-CN.md](FUSION-SIGNING.zh-CN.md)。设备上由 `mu300-ext` 解出清单和签名，交给更新器的辅助程序（`/opt/mu300/lib/fusion-update/fusion_update.py verify-extension`）用镜像里的 `fusion_signature.py` 和 `fusion-signers` 校验；电脑上由 `installer/backend/extension.py` 的 `check_origin` 校验。签名不对一律拒绝；没有签名时默认拒绝，只有命令行加 `--allow-unsigned`（设备）或 `--allow-unsigned-extension`（桌面安装器）才装。R1 时构建的两个包没有签名，签名后重新发布。

## 扩展合集

扩展合集是给离线安装用的一个文件，名为 `fusion-extensions-bundle.zip`，由 `tools/fusion-release.py extensions-bundle` 从签好名的发布目录生成。格式和 Python 读写在 `installer/backend/fusion_extensions.py`（`write_bundle`、`read_bundle`），设备上由 `mu300-ext` 读取：

- ZIP 文件，根目录依次是 `fusion-extensions.json`（扩展索引的原样字节）、`fusion-extensions.json.sig`（索引签名，命名空间 `mu300-fusion-extensions`）和索引列出的每个扩展包（`<id>-<版本>.fusion-ext.zip`，按文件名排序）。
- 只有这些成员：没有目录、子路径、符号链接或设备文件，名字不分大小写也不能重复；索引没列出的文件、索引列出却缺少的扩展包，都使整个合集被拒绝。
- 成员都不压缩（stored），日期是索引的发布日期，所以同一份发布写出的合集逐字节相同。设备用 busybox `unzip` 读，所以只接受 stored 和 deflate，也不用 ZIP64（合集小于 4 GiB）。
- 合集自身不另外签名，也没有新的命名空间：索引签名覆盖每个扩展包的大小和 SHA-256，扩展包里还有它自己的签名（`extension.json.sig`）。读取方先验索引签名，再核对每个扩展包的大小和 SHA-256；装哪一个时，这个包再按单个扩展包的规则完整校验（清单、每个 APK 的摘要、包签名、是否适合本机），并核对它的 id 和清单 SHA-256 与索引一致。
- 索引里可以有多个 OpenWrt 版本、架构和平台的条目；设备只列出适合本机的，其余的只说明还有几个适合其他系统。
- 合集里的索引就是发布目录里的那一份：`extensions-check` 发现目录里的合集装着另一份索引（例如索引重新生成过）时报错，要删掉旧合集重新生成。

## 构建

- 由 `tools/build-extension.py` 构建，复用现有的 OpenWrt SDK 容器流水线（编 LPAC 和 hostapd 用的就是它）。所有上游源码都锁定提交，下载的内核程序锁定 SHA-256，和其他构建输入一样受校验。
- PassWall2：`luci-app-passwall2`，加上它默认需要的依赖，以及 OpenWrt 25.12.6 官方源的 Xray 和 sing-box 签名包（sing-box 从 26.11.23-3 起；Xray 从 26.12.1-1 起取官方包，之前自己编）。
- OpenClash：`luci-app-openclash`，加上 mihomo 内核。
- Nikki：`luci-app-nikki` 和 `nikki`，加上与 OpenClash 同一个 mihomo 内核文件。
- 内核共用（2026-12-02 定）：四个代理扩展一次只装一个，内核在构建和发布层面共用，每个内核只有一个版本、一个二进制、一处钉哈希。mihomo 由 OpenClash 和 Nikki 共用同一个上游发行二进制；sing-box 由 PassWall2 和 HomeProxy 共用官方源的签名包；Xray 只有 PassWall2 用，同样取官方源的签名包。`tools/tests/test-extension-build.py` 的 `test_shared_cores_are_one_version_one_binary_one_pin` 检查所有配方里的 mihomo 下载完全一致、没有配方自己编 mihomo、sing-box 或 Xray，升级内核时漏改一处会被拦下。
- HomeProxy：`luci-app-homeproxy`，加上 OpenWrt 25.12.6 官方源的 sing-box 签名包。
- 上网认证：只有本仓库的 `luci-app-fusion-portal` 一个软件包；它用到的程序都在默认镜像里。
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
- **扩展索引** `fusion-extensions.json`（`installer/backend/fusion_extensions.py`，只用标准库，发布工具和设备共用）：每个扩展、OpenWrt 版本和架构一条，写 id、名称、互斥组、版本、平台、文件名（`<id>-<版本>.fusion-ext.zip`）、大小、SHA-256、清单 SHA-256、APK 总量、中英文说明（`openwrt/extensions/catalog-descriptions.json`）和各组件的许可与源码地址；清单写了 `min_system` 的，索引也写上。同一个扩展可以有多条，分别对应不同的 OpenWrt 版本；它们的版本号要不同，因为文件名由 id 和版本组成。索引用命名空间 `mu300-fusion-extensions` 签名。
- **发布位置**：本仓库 GitHub Releases 的固定发布 `extensions`，不标记为最新，`releases/latest` 仍指向系统版本。设备默认从 `https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json` 取索引，扩展包和索引签名从索引发布所在的目录取（跟随重定向时取最后一个仍以 `fusion-extensions.json` 命名的地址，即发布 `extensions` 的目录，见[设备端全量更新](FUSION-UPDATE.zh-CN.md)），可以在网页或 uci `fusion_update.main.extensions_source` 改成镜像。
- **发布步骤**：签好名的包放进一个目录，然后
  ```sh
  python3 tools/fusion-release.py extensions-index DIR            # 写 DIR/fusion-extensions.json
  ssh-keygen -Y sign -f KEY -n mu300-fusion-extensions DIR/fusion-extensions.json
  python3 tools/fusion-release.py extensions-check DIR            # 索引签名、每个包的大小、摘要、签名和清单
  python3 tools/fusion-release.py extensions-bundle DIR           # 写 DIR/fusion-extensions-bundle.zip，无需另签名
  python3 tools/fusion-release.py extensions-bundle-check DIR/fusion-extensions-bundle.zip
  python3 tools/fusion-release.py extensions-publish DIR [--yes]
  ```
  `extensions-bundle` 先做 `extensions-check`，再把签名的索引和它列出的全部扩展包写成合集，写完按设备的规则检查一遍；已有的合集不覆盖。`extensions-bundle-check` 单独检查一个合集：索引签名、每个包的大小和摘要、没有多余的文件，再逐个解出扩展包，核对它自己的签名和清单与索引一致。
  `extensions-publish` 先上传新的扩展包（发布 `extensions` 不存在时用 `--latest=false` 新建），再用 `--clobber` 替换索引、签名和合集（目录里有合集时），所以设备不会看到指向缺失文件的索引。已发布的同名文件只能是同样大小，已发布的扩展包从不替换；新构建要换版本号。不加 `--yes` 只打印命令。每次发布前都先问用户。

## 安装方式

扩展包只由 OpenWrt 里的扩展管理工具 `mu300-ext` 安装。它是固件自带的 ucode 程序，几种来源走同一条路径：

- **设备网页“系统 → 扩展包”**：打开页面或点“检查扩展”时，`fusion-update extensions` 取扩展索引并验签，列出适合本机（OpenWrt 版本、架构、平台）的扩展。已装的写版本、签名者、索引里有没有新构建，带“更新”“卸载”；可装的写大小、互斥组、说明、许可和源码出处，带“安装”。与已装扩展同属一个互斥组的显示为“切换”，并写明会卸载哪个扩展、删除它的配置。安装、更新、切换、卸载各确认一次（切换的确认框写明被卸载的扩展名、版本和要删除的配置，不留备份），下载有进度；后台不轮询，只在操作进行中查询状态。也可以上传签名的扩展包或扩展合集离线安装：文件只能写到 Linux 分区上固定的一个位置，上传后先由 `fusion-update extension-inspect-file` 校验（扩展包：完整校验和签名；合集：索引签名和每个包的大小、摘要），不是签名的、适合本机的包或合集就拒绝并删除，原因写在状态里；通过后页面列出其中适合本机的扩展，每个带“安装”“更新”或“切换”，选中一个后 `fusion-update extension-install-file` 再校验一次并安装，之后删除上传的文件。页面还显示等待首次启动安装的包、首次启动安装失败的包和没能恢复的切换。中英土三种语言。
  - **先升级系统，再更新扩展**：检查扩展时顺带看一次系统的版本索引，有更新的系统就在页面顶部和更新确认框里建议先升级系统，并给出“系统更新”的链接；这只是建议，扩展照样可以更新。只有清单写了 `min_system` 而本机系统较旧的扩展，按钮不可用，旁边写明需要哪个系统版本。反过来，系统整包更新通常装回原来版本的扩展，所以“系统更新”页在没有更新的系统时，会列出已装扩展中有新版本的，并给出本页的链接。
- **命令行**：`fusion-update extensions` 取索引，`fusion-update extension-install ID [--switch]` 按索引下载（断点续传，核对大小和 SHA-256，再校验包的签名和是否适合本机）后交给 `mu300-ext install`；`fusion-update extension-remove ID` 卸载。也可以直接 `mu300-ext install [--switch] FILE`，或从合集装一个：`mu300-ext install [--switch] fusion-extensions-bundle.zip ID`；`mu300-ext inspect FILE` 只看包或合集能给本机装什么。这些操作与系统更新共用一把锁，状态写在 `extensions-status.json`。
- **安装时导入**：安装器命令行 `--extension FILE`（可给多个），默认文本中都不提任何具体扩展。导入时按格式、各文件 SHA-256、签名、OpenWrt 版本、架构、平台、互斥组校验，通过后在安装计划里显示扩展选项和占用空间。默认不选，导入了也不自动勾选。选中的扩展包文件原样放进镜像的 `/etc/mu300/extensions/pending/`，安装器在 Android 侧不解包、不运行 apk。事务记录写明选中扩展的 id、版本和清单 SHA-256。
  - **合集**（G8，2026-12-06，契约 D66）：`--extension` 也可以给扩展合集，图形界面的「导入」同样接受。安装器按设备的规则检查合集（只有顶层的普通文件、索引签名、每个包的大小和 SHA-256、没有多余或缺少的文件，两边不同时取更严的一条），再把适合当前载荷（OpenWrt 版本、架构、平台）的每个包取到临时目录，按单个扩展包完整校验，并核对 id、版本和清单 SHA-256 与索引一致。合集里的包必须有自己的签名，`--allow-unsigned-extension` 对它们不适用。这些包和单独导入的包一起列出（来自合集的注明合集文件名），照常由用户选，同组只能选一个，默认不选。
  - 计划选项里，`extensions` 列出选中的扩展包文件和合集文件，`extension_ids` 是从合集里选的 id。给了合集却一个都没选、选了合集里没有（或不适合当前载荷）的 id、合集里没有适合当前载荷的扩展，都在计划时拒绝，设备不做改动。
  - 记录里，来自合集的包 `file` 是合集，`member` 是包在合集里的名字，`sha256` 是包本身的。上传前再从合集里取出这个包，SHA-256 与记录一致才原样上传，镜像里与单独的包没有区别。
  - 经 SSH 的 `--update` 不收合集，在连接设备之前就说明原因：设备只要已装扩展的包，缺的从扩展索引下载。

`mu300-ext install` 依次执行：

1. 校验清单和每个文件的 SHA-256；校验签名；检查 OpenWrt 版本、架构、平台；与设备上已安装扩展的记录比较互斥组，同组已有另一个扩展时拒绝，并说明先卸载哪一个，或加 `--switch` 替换它（见下文「切换互斥组中的扩展」）。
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
- 失败时，先把 `/etc/apk/world` 写回更新前的内容，用副本里旧版本的 APK 把改过版本的软件包装回去，再删掉新加的软件包；仍有残留时事务记录改名为 `.transaction-failed.json` 并报告。更新前就装着的软件包不删除，即使没能恢复到旧版本。失败的更新新留下的 `*.apk-new`，以及扩展脚本在 `/tmp` 里留的设置副本（OpenClash 的 `openclash.bak` 等，下次更新会拿它覆盖现有设置）也删掉；扩展的软件包没能恢复、已经不在时保留副本。先写回 `world` 是因为 apk 在软件包安装失败（例如磁盘满）时也会写入新的 `world`：fusion-1.3.2 及以前据此把原来就装着的包当作新加的删掉，OpenClash 被删时它的卸载脚本还会删除 `/etc/openclash` 和设置。
- 中途断电时，下一次运行按事务记录回滚；但 apk 最后才写软件包数据库，断电前已经换上的文件可能仍是新版本，`mu300-ext` 会提示把更新重新做一次（开机时写进系统日志，手动运行时显示在终端）。
- 配置：apk 遇到与软件包默认内容不同的 `/etc` 文件（用户改过的，或系统更新时带回来的）会保留现有文件，把新默认内容写成 `*.apk-new`。`mu300-ext` 删除这些扩展软件包留下的 `*.apk-new`，配置保持原样，并在输出里列出；别的软件包的 `*.apk-new` 不动。
- 更新后重启服务：更新前，`mu300-ext` 记下这个扩展自己的软件包带的启动脚本（软件包数据库里的 `/etc/init.d/*`）中哪些正在运行；更新完成、扩展记录写好以后，只重启这些。原因是 OpenWrt 的 post-upgrade 步骤只执行 `start`：Nikki 和 HomeProxy 的启动命令没变，procd 不动正在运行的旧内核；OpenClash 的脚本发现已在运行就退出；PassWall2 会自己重启，但那时 Xray 的软件包还没换上。
  - 判断是否在运行：用 procd 的脚本看 `ubus call service list` 里有没有运行中的实例。PassWall2 不用 procd，它的 `running` 只打印帮助并返回 0，所以改看有没有从 `/tmp`（或 `/var`）下以脚本名命名的目录启动的程序，例如 `/tmp/etc/passwall2/bin/xray`。
  - 更新前没在运行的不重启；首次安装（包括新系统首次启动时安装 `pending/` 里的包）、重装同一版本、没有改动任何软件包的更新、切换、卸载和失败后的回滚都不重启。
  - 重启失败，或更新前在运行的实例重启后没有稳定运行（同一进程连续运行 5 秒，最多等约 15 秒；PassWall2 不用 procd，只看每次检查时是否都有从它的目录启动的程序），不影响更新结果，只报告：标准错误、系统日志、`last-install.json` 的 `message`（经 `pending/` 安装时）和网页的状态信息里都写明是哪个服务，请手动执行 `/etc/init.d/<名称> restart`。
  - apk 的 post-upgrade 步骤仍会对扩展的启动脚本执行 `start`：用户手动停掉、但扩展自己的设置里仍然启用的服务，会被它启动，这是 OpenWrt 软件包升级的固有行为。
  - apk 和启动脚本运行时不继承 `mu300-ext` 与 `fusion-update` 的锁，锁由等待它们结束的 shell 持有。这样由软件包脚本启动的服务不会占着锁：以前在 PassWall2 运行时更新它，xray 进程会一直占着 `mu300-ext` 的锁，之后安装、更新和卸载扩展都报“另一个 mu300-ext 正在运行”，直到 PassWall2 停止或重启；它的服务端（`passwall2_server`）开着时，连 `fusion-update` 的锁也占着，检查更新和系统更新都被拒绝，要停止或重启这个服务。另一方面，`mu300-ext` 自己被强行结束而 apk 还在运行时，下一次操作仍会被拒绝，等 apk 结束后才回滚中断的安装。

## 切换互斥组中的扩展

`mu300-ext install --switch FILE`（合集：`install --switch 合集 ID`）在同组已装另一个扩展（下称旧扩展）时替换它；不加 `--switch` 时照旧拒绝。`fusion-update extension-install` 和 `extension-install-file` 把 `--switch` 原样传下去，网页只在用户确认切换后才带上它。同 id 的新版本照常原地更新，与 `--switch` 无关。

先检查，什么都不改（`mu300-ext check --switch` 到此为止，并列出要删除的配置）：

1. 新包按单个扩展包完整校验。
2. 旧扩展保留的安装包：要有，且清单 SHA-256 与记录一致（完整校验一遍）。它是失败时恢复旧扩展的唯一来源，没有就不切换：fusion-1.0.0 装的扩展先用同一版本再装一次补上副本，或先卸载。
3. 旧扩展的卸载模拟：只能删它自己的软件包，默认镜像里的保留，同 `remove`。
4. 新包的依赖模拟：旧扩展还在，允许改动旧扩展的软件包。卸载之后安装时，再按新装的规则（只允许新增）重新模拟。
5. 要删除的配置，在卸载之前从软件包数据库算出：
   - 旧扩展要被卸载的软件包在 `/etc/config` 下的文件，以及 apk 留下的 `*.apk-new`：包括软件包自带的，也包括它们的配置文件清单
     （软件包自带的 `/lib/apk/packages/<包名>.conffiles`）声明、但由软件包自己生成的，例如 PassWall2 的 uci-defaults 从默认配置复制出的
     `/etc/config/passwall2`。还装着的别的软件包自带或声明的同名文件不删（例如 base-files 声明、系统生成的 `/etc/config/network`）；
   - 只属于这些软件包的 `/etc` 目录或文件，例如 `/etc/openclash`：别的已装软件包在里面有文件的目录不算，`/etc/config`、`/etc/init.d`、`/etc/mu300`、`/etc/uci-defaults` 等系统目录永远不算；目录里用户自己加的文件（订阅、规则、内核）一并删除；
   - 系统整包更新挪到 `/etc/mu300/orphaned-config/etc/config/` 的同名设置，以及 `/etc/mu300/user-packages/files` 记在这些软件包名下的设置。

   卸载模拟里留下的软件包（仍被别的软件包需要、或属于默认镜像），它们的配置不删。扩展写进共用配置文件（如 `firewall`、`dhcp`）里的设置由它自己的卸载脚本处理，这里不改：

   - `firewall`：PassWall2（26.12.1-1 起，补丁 0001）、OpenClash 和 Nikki 卸载时删除自己的那一段；HomeProxy 的三段
     （`homeproxy_forward`、`homeproxy_input`、`homeproxy_post`）没有卸载脚本，会留下。它们指向的文件不在了，fw4 只警告并跳过，不影响防火墙。
   - `uhttpd` 的 `max_requests`（PassWall2、OpenClash 设为 50）、`script_timeout`（OpenClash 设为 3600）和 `dhcp` 的 `localuse`（PassWall2 设为 1）
     卸载后保留：原来的值没有记录，也可能是用户自己设的，写回默认值会改掉用户的选择；留着只是允许更多并发请求和更长的脚本运行时间，
     `localuse` 在使用系统默认的 resolv 文件时本来就是 1。

然后切换，事务记录是 `/etc/mu300/extensions/.switch.json`，阶段依次为 saving、removing、installing：

1. 新包复制为保留副本的 `.part`，空间不够时在任何改动之前停下；
2. 把要删除的配置 `cp -a` 到 `/etc/mu300/extensions/.switch/saved/`，旧扩展的保留安装包挪进 `.switch/`；
3. `apk del` 旧扩展的软件包，删除它的记录、保留副本和上面的配置；卸载脚本在内存盘 `/tmp` 里新留下的东西也删除
   （卸载前记下 `/tmp` 顶层已有的条目，之后新出现的文件、目录和链接都删，隐藏条目如 `.uci` 和管道、套接字不动）。
   例如 OpenClash 的卸载前脚本把配置、`/etc/openclash` 和网页界面复制到 `/tmp/openclash.bak`、`/tmp/openclash`、
   `/tmp/openclash_ui`、`/tmp/pac`，供升级后恢复，卸载后脚本却不删它们：会占约 75 MB 内存到重启，而重启前再装回时会把已删除的设置
   恢复回来（G5 第二次上机）。`mu300-ext remove` 同样处理；
4. 按新装的规则安装新扩展（它自己的 `.transaction.json`、模拟、一次 `apk add`）；
5. 成功后删除 `.switch/` 和 `.switch.json`，旧扩展的配置不留备份。

卸载失败或新扩展安装失败时：新扩展照常整体回滚，再用 `.switch/` 里的安装包重新安装旧扩展（它当初已被接受过，未签名的也接受；签名的仍要校验通过），旧记录里因被依赖而留下的软件包重新记回它名下，最后把保存的配置原样放回（替换重装时写出的默认配置）。中途断电或进程被终止时，下一次加锁的 `mu300-ext` 命令先处理（开机的 `mu300-extensions` 服务看到 `.switch.json` 也会运行）：新扩展的记录已经写好，就只删除保存的配置；否则同样恢复旧扩展和它的配置；还在保存阶段时只把旧安装包放回、丢弃不完整的副本。恢复不了时，记录改名为 `.switch-failed.json`，`.switch/` 里的安装包和配置原样保留，网页显示提示；处理掉之前不再接受新的切换。

系统整包更新遇到未完成的切换或安装（运行中的系统里有 `.switch.json`、`.transaction.json`）时，在改动任何东西之前停下；`.switch-failed.json` 和 `.switch/` 留在旧系统，不带进新系统。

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
- 复制只属于扩展软件包的 `/etc` 目录，例如 `/etc/openclash` 里的配置和订阅；`/etc/config`、`/etc/init.d` 这类别的软件包也用的目录不复制。扩展软件包自带、而且没有改过的文件不带过去，由新系统里安装的包提供：按旧系统 apk 数据库里的校验和（`Z:` 行）比较，规则与 apk 相同，只看内容，链接看目标。用户加的文件、改过的文件、不属于任何软件包的文件，以及数据库里没有可用校验和的文件照常带过去，目录也照常。`/etc/config` 里扩展自带、没改过的默认设置同样留给新包。`/etc/sysupgrade.conf` 列出了这些目录里的路径时，`mu300-update` 已经先把列出的部分带过去：其余文件照样补齐，带过去的未改文件再删掉（fusion-1.3.2 及以前见目录已存在就整个跳过，没列出的配置会丢）。

  原因：apk 遇到数据库里没有记录的文件时保留现有文件，把新文件写成 `*.apk-new`，随后被 `mu300-ext` 删除。以前整个目录都带过去，新系统装更新的扩展版本时，没改过的旧脚本和旧内核会顶掉新的：Nikki 1.27.0 的后端要用 `/etc/nikki/ucode/include.uc` 里的新函数，旧文件里没有；OpenClash 会继续用旧的 `core/clash_meta`。重装同一版本时，文件和原来一样。这个处理由执行更新的那一份 `fusion-update` 完成：从 fusion-1.3.2 或更早版本在网页上更新时用的还是旧做法（优先重装保留的同一版本，不会混用）；用电脑安装器更新时用的是随新版本上传的程序。

回退到上一版本时，旧系统里的扩展记录、副本和软件包原样都在。

### 实现细节（2026-11-29）

上面没定的细节，实现时这样定：

- **工具位置**：`/opt/mu300/bin/mu300-ext`，源码在 `openwrt/overlay/opt/mu300/bin/mu300-ext`（两套树各一份，内容相同）。MU300 镜像由 `openwrt/build-rootfs.sh` 放入并在 `/usr/bin/mu300-ext` 建链接；U30 Pro / F50 Pro 镜像由 `tools/u30pro-package.py` 放入，命令行靠 `/etc/profile.d/mu300.sh` 的 PATH 找到它。另有 `mu300-ext check FILE`：只做校验和模拟，什么都不改。
- **解包工具**：用镜像里已有的完整 busybox（`/opt/mu300/bin/busybox`，发行构建的必需输入，NTP 启动也依赖它）的 `unzip` 小程序，没有往默认镜像加任何软件包。ZIP 的中央目录由 `mu300-ext` 自己读，并与每个本地文件头核对；文件用 `unzip -p` 逐个输出到工作目录里由程序决定的文件名，压缩包里的路径不会落到设备上。busybox 缺 `unzip` 时，两套镜像的构建都直接失败。所以扩展包里的文件只能用存储或 deflate 压缩（`tools/build-extension.py` 就是这样写的），安装器导入时也按这一点拒绝。
- **Go 安装器的读取**（2026-12-05，G6d-4，D50）：安装器 `installer/engine/internal/extension` 按 `mu300-ext` 的规则检查压缩包，两边不同时取更严的一条，保证安装器收下、放进镜像的包，设备上也能装：结束记录必须在文件末尾，不分卷，不用 ZIP64，中央目录紧挨结束记录且里面没有多余字节，每个成员的本地文件头重复同一个名字，存储方式的成员压缩前后大小一致，成员数据互不重叠。成员名只收可打印 ASCII（不再按 CP437 解码，也不在 NUL 处截断），清单里同一对象有重复的键就拒绝（不再取最后一个值）。报错里的成员名用 Go 的引号写法，清单里的值用 JSON 写法。成员数据由 Go 的 `archive/zip` 解压，CRC 或大小不符时报“无法从扩展包解出”。设备上整包更新时 `fusion-update` 重装保留的扩展、发布工具和主机侧 Python 安装器都还用 `installer/backend/extension.py`，规则不变；它比这里宽（收 ZIP64、CP437 名字、重复的键），这里收下的包它也都收。为此清单字段的“空白”也照它把 U+001C–U+001F 算作空白。
- **平台**：`/etc/mu300/platform` 内容为 `u30pro` 时是 `ums9632`；没有这个文件是 MU300 镜像，即 `ums9620`；其他内容一律拒绝。安装器读安装包里 OpenWrt 载荷的同一组文件（`etc/openwrt_release`、`etc/apk/arch`、`etc/mu300/platform`）。
- **apk 的用法**：所有 apk 调用都带 `--no-network --repositories-file /dev/null`，不读设备上配置的软件源。模拟和安装都是 `apk add --allow-untrusted <world> <包内 APK 文件>`；设备上已装着同一版本的包不再传给 apk，也不记作这个扩展的包。apk 把按文件安装的包以哈希固定在 world 里，卸载时按名字 `apk del`，仍被别的包依赖的会留下并说明。
- **事务和回滚**：真正安装前，把当时的 world 和已安装软件包列表写进 `/etc/mu300/extensions/.transaction.json`，扩展记录写好后才删除它。apk 失败、结果与模拟不符，或上次在安装中途断电，都按这份记录回滚（做法见上文“更新”）；回滚仍有残留时记录改名为 `.transaction-failed.json` 并报告。同时只能运行一个 `mu300-ext`（`/var/lock/mu300-ext.lock`）。
- **扩展记录**：`/etc/mu300/extensions/<id>.json` 写 id、名称、版本、互斥组、清单 SHA-256、签名者（未签名为 null）、这个扩展装上的软件包、`world` 和时间。记录读不出来时拒绝再安装扩展（否则互斥组检查不可靠），`list` 照常显示其余记录。`last-install` 不能用作扩展 id。
- **保留副本**：安装前先把扩展包复制成 `packages/<id>.fusion-ext.zip.part`，空间不够时在动 apk 之前就停下；扩展记录写好以后才改名为正式副本。所以中途断电时，记录还是旧的就按旧副本回滚，记录已是新的就只把副本放到位。
- **启动脚本**：procd 服务 `/etc/init.d/mu300-extensions`，`START=99`，在其余服务之后、在后台启动一次 `mu300-ext install-pending`，没有待装文件、没有未完成的事务或切换（`.transaction.json`、`.switch.json`）时什么都不做。正在处理的文件先改名为 `pending/.installing-<文件名>`；成功后删除，失败移到 `pending/failed/`，上次被中断的也移过去，都不会自动再试。手动重试：`mu300-ext install /etc/mu300/extensions/pending/failed/<文件>`。
- **`mu300-ext inspect [--allow-unsigned] [--json] FILE`**（2026-12-04）：只读，说明一个扩展包或合集能给本机装什么。扩展包完整校验（含签名，未签名的要 `--allow-unsigned`）并检查是否适合本机；合集校验索引签名、每个包的大小和 SHA-256（用 `unzip -p` 流式计算，不落盘），只列适合本机的条目。每条写已装版本、是否就是已装的同一构建（`present`）、会替换的同组扩展（`conflict`），以及文件的大小和修改时间（网页据此判断上传的文件是不是校验过的那一个）。`--json` 时标准输出只有 JSON，进度写到标准错误。网页上传和 `fusion-update extension-install-file` 都先用它检查。
- **合集的读取**：`mu300-ext` 用读扩展包的同一套代码读合集的中央目录并核对本地文件头，再用 busybox `unzip -p` 取出索引和签名，交给更新器的辅助程序 `extensions-catalog`（验签、按本机挑条目、读已装记录）。选中的扩展包解到 `/tmp` 下的工作目录，核对索引里的大小和 SHA-256 后按单个扩展包安装。有 `extension.json` 的文件一律按扩展包处理，只有 `fusion-extensions.json` 而没有清单的才是合集；合集里不允许任何目录。
- **安装器**：桌面安装器（两套树的 `desktop/installer.py`，以及打包后经 `openwrt-backend --cli` 调用的同一入口）接受 `--extension FILE`，可给多次；只用于新装和重装，与 `--update`、`--boot-openwrt`、各项检查一起给出时报错。只有一个可选时问「是 / 否」，同组两个时问「0 不安装 / 1 / 2」，直接回车都是不安装。选中的文件原样上传，在镜像里命名为 `<id>-<版本>.fusion-ext.zip`，由 `android-image.sh`（TF 卡为 `configure.sh`）复制进 `pending/` 并逐个核对 SHA-256。选择记在 `transaction.json`（需要重置再续装的方式，续装时沿用）或这次安装的备份目录里的 `extensions.json`；TF 卡和 userdata 镜像方式没有记录目录，只在输出里列出。导入时校验签名（安装包里随附 `fusion_signature.py` 和 `fusion-signers`），未签名的包要加 `--allow-unsigned-extension`。图形界面的「导入扩展包…」按钮还没有做。（这一条是 R2 Python 安装器的情况；Go 安装器的命令行和图形界面见上文「安装时导入」。）

## WireGuard

- 默认镜像加入 `wireguard-tools` 和 `luci-proto-wireguard`。两套内核都已内置 `CONFIG_WIREGUARD=y`。
- `openwrt/no-vpn-payload.py` 的排除名单放行 `wg`，其余条目不变，对应的测试一起更新。

## 验证

- 离线：扩展包构建、清单校验、签名、拒绝不匹配的包、互斥组、默认文本里不出现扩展名（用测试扫描安装器的界面、帮助和翻译）、离线安装到假根目录；原地更新、回滚和断电恢复；扩展索引的生成、校验和发布命令；系统整包更新时的保留（给定文件、副本、索引三种来源，缺包时不改动）；网页的后端和浏览器测试。
- 真实 apk 3.0.5（B20 的 MU300 根文件系统做容器，离线）：两个 R1 扩展包按系统整包更新的方式重装（软件包不经脚本删除，配置和 `/etc/openclash` 从旧系统带回后再装），改过的 UCI 设置、`/etc/openclash` 里改过和新加的文件都保留，不留 `*.apk-new`；用 SDK 的 `apk mkpkg` 造的两个版本验证原地升级、降级、删除旧版本独有的包和配置保留。
- 实机：只有 U30 Air / M3。分别验证不选、只选 PassWall2、只选 OpenClash 三种情况；验证系统整包更新之后扩展仍在，以及网页上的安装、更新、卸载和互斥组提示。Pro 只做离线测试。Nikki 和 HomeProxy 至今只有离线结果，见文末。
- 合集与切换（2026-12-04，只有离线测试，尚未在实机上验证）：`tests/test_fusion_extensions.py` 的 `Bundle`（合集的生成、逐字节可重现、单独检查、过期合集阻止发布、发布命令，以及设备读不了或与索引不符的合集被拒绝）；`tests/test_mu300_ext.py` 的 `Switch`（不加参数时拒绝、`check --switch` 不改动、切换后旧扩展的配置删除而别的配置不动、新扩展安装失败或旧扩展卸载失败时恢复旧扩展和它的配置、没有保留安装包时不切换、三个阶段断电后的恢复、新记录已写好时只清理、损坏的切换记录）和 `Bundle`（合集的 `inspect`、按 id 安装、在合集里切换、篡改的包、多余或缺少的文件、子路径、目录、未签名、别的密钥或命名空间签的索引），在目标 rootfs 容器里运行真实的 `mu300-ext` 和 busybox `unzip`，apk 换成 `tests/fixtures/fake-apk`（新增 `<模式>-once`：只让第一次真正的 `apk add` 失败）；`tests/test_fusion_update.py`（上传的包和合集、`--switch` 的传递、未完成的切换阻止整包更新、`.switch-failed.json` 不带进新系统）；`tests/test_fusion_extensions_page.py`（网页后端和界面）。实机待做：U30 Air 上传合集安装，PassWall2 与 OpenClash 互相切换，以及切换失败时的恢复。
- 安装器导入合集（2026-12-06，G8，只有离线测试）：Go 测试 `internal/extension/bundle_test.go`（合集的读取、按载荷挑选、取出包，以及没有签名、别的密钥或命名空间、改过的索引、多余或缺少的文件、改过或变长的包、目录、子路径、重名、不安全的名字、设备读不了的压缩方式、索引字段各种错误的拒绝）、`internal/service/extensions_test.go`（`extension_ids` 的选择规则）、`internal/txn/choices_test.go`、`internal/update/update_test.go`（`--update` 拒绝合集，不连接设备）、`internal/gui/model_test.go`（图形界面导入合集后按 id 选）。对照工具新增 3 个 Go 专有场景（合集用 `installer/backend/fusion_extensions.py` 生成，由对照用的测试密钥签名）：`cli-tf-extension-bundle`（TF 安装从合集选一个，镜像里是合集里的那份字节）、`plan-extension-bundle`（计划的拒绝和成功）、`cli-update-extension-bundle`。
- 更新后重启服务与整包更新不带未改文件（2026-12-15，只有离线测试，尚未在实机上验证）：`tests/test_mu300_ext.py` 的 `Services` 在目标 rootfs 容器里用真实的 `rc.common` 和 `procd.sh`（ubus 的 `service` 对象用模型代替）检查：更新后运行的是新内核、停着的不重启、重启失败只报告、首次安装/重装/切换/卸载/回滚不重启、锁不留给服务；`Install` 检查 `mu300-ext` 被强行结束而 apk 还在运行时，下一次操作被拒绝，apk 结束后整体回滚（另用真实 apk 和 HomeProxy 扩展包核对过，软件包数据库和 `world` 恢复到逐字节相同）；`RealReinstall` 用真实 apk 和四个已发布的扩展包，按 `extensions_carry` 的结果重装，三份镜像上扩展自己的 `/etc` 目录与原来逐文件相同；`tests/test_fusion_update.py` 的 `Extensions` 检查新版本不与旧文件混用。另用重新打包的“下一版本”和四个扩展真实的启动脚本离线核对过：旧的 `mu300-ext` 更新后四个扩展都停留在旧内核，现在都换成新内核。实机待做：四个扩展分别在运行中原地更新，看运行的内核版本、断网时间，以及防火墙和 DNS 是否恢复。

## 构建方法与锁定版本（2026-11-29）

```sh
python3 tools/build-extension.py passwall2 --workspace WS --output release/extensions --default-rootfs MU300_ROOTFS \
    --check-rootfs U30PRO_ROOTFS --check-rootfs F50PRO_ROOTFS
python3 tools/build-extension.py openclash --workspace WS --output release/extensions --default-rootfs MU300_ROOTFS \
    --check-rootfs U30PRO_ROOTFS --check-rootfs F50PRO_ROOTFS
```

`nikki` 和 `homeproxy` 用同样的参数构建。

- 各 `*_ROOTFS` 是同一版发行的默认镜像：`mu300-openwrt.tar.gz`、含 `payload/mu300-openwrt.tar.gz` 的内层 ZIP，或已解开的目录。`--default-rootfs` 的镜像决定闭包：依赖模拟用它的 apk 数据库、密钥和软件源列表。每个镜像按 `etc/mu300/release.json` 的 profile 对应平台（mu300 为 ums9620，u30pro、f50pro 为 ums9632）；配方声明的每个平台都要有镜像，否则在取源码和编译之前就停止。
- 配方在 `openwrt/extensions/<id>/recipe.json`。容器引擎用 `--container-engine`（默认 `docker`；Linux 主机上可用 `tools/fusion-podman/docker` 并设置 `FUSION_PODMAN`）。SDK 放在新的命名卷 `fusion-ext-sdk-25.12.6`，不改动已有的构建卷。依赖模拟在 aarch64 容器 `u30pro-rootfs:25.12.6` 里跑（x86-64 主机经 qemu binfmt）。
- 输出：`release/extensions/<id>-<版本>.fusion-ext.zip`。构建中间文件、下载和 apk 索引缓存在 `WS/extensions/`；首次之后加 `--offline` 可只用缓存。
- 配方的软件包可以列出 `patches`（文件在 `openwrt/extensions/<id>/patches/`）。SDK 构建在核对 Makefile 之后，按顺序用 `patch -p1 --fuzz=0` 打到复制出的包目录上，先试打一遍，任何一处对不上就停止。补丁计入配方指纹，并随包发出（见上文“扩展包格式”）。改了内容的软件包要同时提高 `release`，否则已装旧版的设备升级时，apk 会把同版本号的包当作没变。
- 构建依次：按提交取源码 → 在 SDK 里编译 → 对默认镜像 + 官方 25.12.6 源 + 新编译的 APK 模拟 `apk add <world>`（任何对默认镜像已有软件包的升级、降级、替换、删除，以及缺依赖，都使构建失败）→ 收集闭包 → 写 `extension.json` 和 `LICENSES/`（与某个上游同名的包，版本必须等于配方里该上游的 tag，否则停止；官方源的包会随源更新，Xray 就靠这一条保证清单写的来源与包里的程序一致）→ 在每个给出的镜像上只用包内 APK 再模拟一次（不联网、不连软件源，即 `mu300-ext` 的安装方式）→ 用 `installer/backend/extension.py` 校验。
- 官方源的 APK 由 apk 按已签名索引校验下载；这些单个 APK 本身不带签名，所以构建只记录下载时的 SHA-256，复用缓存时核对。自己编译的 APK 未签名，apk 安装时用 `--allow-untrusted`；来源由扩展包的清单签名保证（见上文“扩展包格式”）。构建出的包本身未签名，发布前按“签名与发布”签名。
- 离线测试：`python3 tools/tests/test-extension-build.py`、`python3 installer/tests/test_extension.py`、`python3 -m unittest tests.test_fusion_extensions tests.test_mu300_ext`。`test_mu300_ext` 在目标 rootfs 容器里运行真实的 `mu300-ext` 和 busybox `unzip`，apk 换成 `tests/fixtures/fake-apk`（它也模拟升级、`*.apk-new` 和软件包的 post-install/post-upgrade 脚本）；需要 `MU300_TEST_RUNTIME_IMAGE=localhost/u30pro-rootfs:25.12.6` 和 `MU300_TEST_BUSYBOX`（发行输入里的完整 busybox）。签名扩展包的用例要调用更新器的 python3 辅助程序，只在带 python3 的镜像里运行（例如用 `podman import --arch arm64` 导入一份发行的 `mu300-openwrt.tar.gz`），主机还要有 `ssh-keygen`。再给 `MU300_TEST_EXTENSIONS`（构建好的扩展包目录）和 `MU300_TEST_DEFAULT_ROOTFS`（默认镜像的 `mu300-openwrt.tar.gz`）时，还会用真实 apk 对默认镜像的软件包数据库模拟每个扩展包，并按系统整包更新的方式真实重装一遍（`RealReinstall`）；对三个镜像各运行一次。扩展索引和发布命令见 `tests/test_fusion_extensions.py`，设备端见 `tests/test_fusion_update.py` 的 `Extensions`，网页见 `tests/test_fusion_extensions_page.py` 和 `openwrt/tests/fusion-extensions-browser.py`。

下表是配方现在锁定的版本（2027-01-02）。

| 扩展 | 版本 | 上游（锁定提交） | 许可 |
| --- | --- | --- | --- |
| PassWall2 | 26.12.1-2（`luci-app-passwall2` 26.12.1-r3，带补丁 0001–0005） | Openwrt-Passwall/openwrt-passwall2 `73964c0c`（tag 26.12.1-1） | GPL-3.0-only |
| 包配方 | | Openwrt-Passwall/openwrt-passwall-packages `1ad22706` | 无许可文件，按组件 |
| Xray-core | 26.11.9-r2（OpenWrt 25.12.6 官方源的签名包，未重编，Go 1.27.5） | XTLS/Xray-core `676eaf66`，openwrt/packages `net/xray-core` | MPL-2.0 |
| geoview | 0.2.9（源码编译，SDK 的 Go 1.27.1） | snowie2000/geoview `eab57dff` | Apache-2.0（配方声明，上游无许可文件） |
| tcping | 0.3（源码编译） | Lienol/tcping `db910183` | GPL-2.0-only |
| chinadns-ng | 2025.08.09（上游预编译二进制，未重编） | zfl9/chinadns-ng `23af4b1b`，SHA-256 `42ddd494…` | AGPL-3.0-only |
| sing-box | 1.13.21-r2（OpenWrt 25.12.6 官方源的签名包，未重编，Go 1.26.12；PassWall2 和 HomeProxy 用同一个） | SagerNet/sing-box，openwrt/packages `net/sing-box` | GPL-3.0-or-later |
| OpenClash | 0.48.002-4（`luci-app-openclash` 0.48.002-r3，带补丁 0001–0006） | vernesong/OpenClash `e553e82e`（tag v0.48.002） | GPL-3.0-only |
| mihomo | 1.19.36（上游发行二进制，未重编，Go 1.26.12；OpenClash 和 Nikki 用同一个文件） | MetaCubeX/mihomo `d3dadabf`，`mihomo-linux-arm64-v1.19.36.gz`（22,864,950 字节）SHA-256 `8ded8c05…`；OpenClash 装到 `/etc/openclash/core/clash_meta`（`openclash-core-mihomo`），Nikki 装到 `/usr/bin/mihomo`（`nikki-core-mihomo`） | GPL-3.0-only |
| Nikki | 1.27.0-2（`luci-app-nikki` 1.27.0-r1，带补丁 0001–0003；`nikki` 2026.12.12-r1） | nikkinikki-org/OpenWrt-nikki `2f47af55`（tag v1.27.0） | GPL-3.0-or-later（仓库许可为 GPL-3.0 文本，包配方写 GPL3.0+） |
| HomeProxy | 26.275.28698-3（`luci-app-homeproxy` 26.275.28698~fadaa67） | immortalwrt/homeproxy `fadaa676`（master，上游没有 tag） | GPL-2.0-only |
| 上网认证（Fusion Portal） | 1.0.0-6（`luci-app-fusion-portal` 1.0.0-r6，noarch，不带其他软件包） | 本仓库 `openwrt/luci-app-fusion-portal`（提交见配方） | MIT |

- PassWall2 从 26.11.23-3 起带 sing-box 核心，用官方签名包 1.13.21。它的编译标签是 quic、utls、wireguard、gvisor、clash_api、tailscale；PassWall2 按这些标签提供 sing-box 节点类型，没有 grpc（标准 gRPC）、shadowsocksr 和 naive 出站。可选的 Shadowsocks/Hysteria/Haproxy 组件仍不包含。两个扩展的 `world` 除应用外，还含上游 Kconfig 在 firewall4 下默认选中的包（`kmod-nft-socket`、`kmod-nft-tproxy`、`luci-compat`、`kmod-inet-diag` 等），因为应用 APK 自己的依赖里没有它们。
- 各镜像的软件包集合不同（U30 Pro、F50 Pro 由各自的打包工具组装），所以闭包要在每个平台的镜像上验证。B1 时只按 mu300 镜像构建，PassWall2 在 Pro 镜像上缺 `coreutils` 和 `resolveip`（交接文档 B1 的问题 2）；Pro 清单随后补了空的 `coreutils` 基础包和 WireGuard。PassWall2 build 2 的重建原因：默认镜像加入 WireGuard 后自带 `resolveip`，build 1 的闭包里那份 `resolveip` 会替换系统已有的包，`mu300-ext` 的模拟按规则拒绝；build 2 按新默认镜像重新收集闭包。build 3（2026-12-02）加入 sing-box 和当时的补丁 0001（26.12.1-1 起不再需要，见下）：PassWall2 页面原先只看 `lsmod` 里有没有 `nft_redir` 和 `nft_tproxy`，而两套内核把它们编进了内核，`lsmod` 里看不到。页面因此在 U30 Air 上报“缺少组件，透明代理不可用”，并藏起“本机代理”“客户端代理”和“TCP 代理方式”，其实规则能正常加载。补丁让它同时读取运行内核的 `modules.builtin`。
- PassWall2 26.12.1-1（2026-12-15）：
  - 去掉检查内置内核模块的旧补丁。上游 `c8c1c67d` 自己处理了：`get_transparent_proxy_support()` 先看 `/proc/modules`，再读 `/proc/config.gz`，要求 `CONFIG_NFT_REDIR=y` 和 `CONFIG_NFT_TPROXY=y`；“IPv6 透明代理”选项另看 `CONFIG_NF_TPROXY_IPV6=y`。两套内核都满足，而且都有 `CONFIG_IKCONFIG_PROC=y`：MU300 写在 `upstream/mu300-mainline.config`（`kernel/linux.config` 是原厂 5.4 内核的，与此无关），两款 Pro 写在 UMS9632 的配置片段里；`NF_TPROXY_IPV6` 不单独写，由 `NFT_TPROXY` 在 `NF_TABLES_IPV6` 时自动选中。用两套 6.18.67 内核编译后的 `.config` 运行上游这段函数，两项都得到“可用”。`test_both_kernels_have_what_passwall2_looks_for` 防止以后的内核配置丢掉它们。
  - Xray 改取官方签名包 26.11.9-r2，同一份源码。原来自己编的 26.11.9-r100 用的是 SDK 锁定的 packages 源里的 Go 1.27.1，缺 1.27.2 到 1.27.5 的安全修正。官方包另带 `/etc/init.d/xray`、`/etc/config/xray`（默认关闭）和 `/etc/xray/config.json.example`，PassWall2 不用它们。从旧构建更新时，apk 显示 `Downgrading xray-core (26.11.9-r100 -> 26.11.9-r2)`，只是包的发布号变小。
  - 补丁 0001（`patches/0001-luci-app-passwall2-remove-its-firewall-section.patch`）给软件包加卸载脚本，只删自己的 `firewall.passwall2` 段和 `/var/etc/passwall2.include`。OpenWrt 打包 apk 时只把 `postrm` 作为 `post-deinstall` 脚本，更新运行的是 `pre-upgrade`、`post-upgrade`，所以更新时不会删；在镜像构建里（设了 `IPKG_INSTROOT`）什么都不做。
- OpenClash 0.48.002-3（2026-12-15）：上游最新发行版仍是 v0.48.002，dev 分支改动太大，只取两处修正：
  - 补丁 0001（上游 `ac3c7bf1`）：OpenClash 按语法节点名单检查自定义覆写命令，Ruby 3.4 把整数报告为 `INTEGER`，名单里没有，带数字的命令（例如 `'interval'=>3600`）都被当作不安全跳过。补丁补上数字、正则和不带参数的方法名几种节点；方法名仍按允许名单检查。用扩展包自带的 Ruby 3.4.13（aarch64）核对：带整数、小数、数组下标的命令能执行，`system`、反引号、`File`、`eval`、`exit` 等仍被拒绝。
  - 补丁 0002（上游 `4cf0b328`，按 `255b45c0` 更正）：TUN 和混合模式下，核心自行重启会重建 `utun`，路由表 354 里的默认路由随之消失，而守护脚本只在整张表为空时才修复；表里总有 `throw` 条目，所以它从不修复，流量不经代理直接从 WAN 出去。补丁改为按模式检查 `utun` 的默认路由（只有 IPv6 用 TUN 时只查 IPv6），缺了就重载规则；守护脚本每分钟检查一次，所以核心重启后约一分钟内恢复。用真实的 `ip` 在独立的网络命名空间里重建 `utun` 核对过两种模式；没有在设备上验证。
  - 补丁 0003 加 `PKG_RELEASE:=2`：上游 Makefile 没有发布号，不加的话 apk 会把打过补丁的包当作已装的 0.48.002，不替换文件。
  - 这是 `luci-app-openclash` 第一次真正原地升级（build 1、2 同版本号）。它的升级前脚本把 `/etc/openclash`（含内核）和网页界面复制到 `/tmp`，装完再放回；在 MU300 根文件系统的容器里用真实 apk 从 build 2 升级，`/tmp` 峰值约 103 MB（含解开的扩展包），装完即清，设置、自己加的文件都保留，内核换成 1.19.35。用户从 OpenClash 页面自己换过内核时，apk 保留用户的那一份。
- 2027-01-02 的更新（只有离线测试，没有上机；还没有发布）：
  - PassWall2 留在 26.12.1。上游 27.1.1（2027-01-01）写出的配置要求 Xray 26.12.22 以上，官方 25.12 源现在只有 26.11.9，它会拒绝启动；降低这个要求也不行，新写法里的拦截规则旧内核不认识。官方源更新 Xray 后再升，最好等 27.1.1 之后的版本：发布次日上游就修了几处分流规则的问题。
  - PassWall2 补丁 0002（上游 `6c11926`）、0003（本仓库）：IPv6 的 DNS 劫持只对 `psw2_direct6` 里的来源网段生效，原来只在启动时读一次 LAN 接口的地址。运营商只给一个 /64，由 LAN 和 WAN 共用：客户端的地址在这个网段里，路由器自己在 `br-lan` 上只有一个 /128，网段是 `ndp-learn` 加的路由。所以客户端不在名单里，它直接问运营商 IPv6 DNS 时绕过 PassWall2 的 DNS 规则，被屏蔽或要走代理的域名照样解析出真实地址。上游的修正改成每次接口变化都重新读取地址，在我们的系统上读到的仍是 /128；0003 把 LAN 接口上没有网关的路由也算进去，只取 /48 到 /64：LAN 区域里的隧道可能带 `2000::/3`，而名单里的地址是不走代理的。用真实的 `ip` 和 `nft` 在网络命名空间里核对过：补丁前、只用 0002、两个都用，客户端地址分别是不在、不在、在。
  - PassWall2 补丁 0004（上游 `5485629`）：订阅或规则更新时也能关掉它。0005（上游 `23ee45b`）：日志里不再出现订阅链接，链接里常带账号令牌。
  - OpenClash 补丁 0004：`fw4` 每次重载都会清空规则，OpenClash 随后补回，但五分钟内超过十次就跳过，以后也没有人补；守护脚本只检查规则的顺序。现在每分钟也检查规则在不在，不在就补回。
  - OpenClash 补丁 0005：它把流量交给代理的规则不分来自哪个接口，而且在 WAN 区域的规则之前就放行。连着别人的 Wi-Fi 上网时，同一网络里的邻居把流量送到路由器，就能用上用户的代理。现在这些规则（TCP、UDP、TUN、DNS，IPv4 和 IPv6）都不含 WAN 区域的接口；同时也属于别的区域的接口照旧。用真实的 `nft` 和数据包核对过重定向、TUN 和 IPv6：补丁前邻居能用，补丁后不能，局域网客户端不变。
  - OpenClash 补丁 0006：订阅配了 AGE 密钥时，每次更新都把私钥放在 `X-Age-Public-Key` 头里发给订阅服务器。现在发公钥，没有保存公钥就由 mihomo 从私钥算出来。用过这个功能的用户应该换一对密钥。
  - mihomo 1.19.36（OpenClash 和 Nikki 共用）：UID、进程名规则能匹配路由器自己程序的 IPv4 流量，h2mux 的填充不再带出未初始化的内存。超出范围的数字现在会报错，例如 `DST-PORT,65537` 以前被当成端口 1。程序解开后多约 5.8 MB，OpenClash 升级时 `/tmp` 的峰值也相应增加。
- 内核模块包（`kmod-*`）来自官方源里与基础镜像内核记录一致的版本；运行内核是否内置对应功能不在构建时验证（两套内核配置里 TUN、NFT_TPROXY、NFT_SOCKET 为内置；U30 Air 已在 B1 实机上创建 `socket transparent` 与 `tproxy` 规则，Pro 未实测）。

## Nikki 与 HomeProxy（2026-12-02）

两个扩展都属于互斥组 `proxy`，与 PassWall2、OpenClash 只能装一个。构建用 R2 的 B24 发行包（`MU300-fusion-1.1.0-universal-portable.zip`，提交 `2751b2ed`）里按分片还原的三份默认镜像：MU300（SHA-256 `9105309d…`，默认镜像，决定闭包）、U30 Pro（`35d2f98c…`）、F50 Pro（`0d379f4e…`）。三份镜像上都只用包内 APK 离线解析通过，并通过 `installer/backend/extension.py` 校验；不改动镜像已有的任何软件包。

下表是 2026-12-02 首次构建（build 1）的记录；现在锁定的版本见上一节的表，各次发布的大小和 SHA-256 见发布页和 [G5 回归记录](G5-REGRESSION.zh-CN.md)。

| 扩展包 | 大小（字节） | SHA-256 | 清单 SHA-256 | 包内 APK |
| --- | --- | --- | --- | --- |
| `nikki-1.26.2-1.fusion-ext.zip` | 25,646,196 | `880f2d35…` | `85cc5c52…` | 14 个：`luci-app-nikki` 1.26.2-r1，三种翻译 1.26.2，`nikki` 2026.10.10-r1，`nikki-core-mihomo` 1.19.34-r1（mihomo，20,546,057），`yq` 4.54.1-r1（4,934,206），armsr `kmod-dummy`、`kmod-inet-diag`、`kmod-nf-socket`、`kmod-nf-tproxy`、`kmod-nft-socket`、`kmod-nft-tproxy`、`kmod-tun`（6.12.112-r1） |
| `homeproxy-26.275.28698-1.fusion-ext.zip` | 16,244,633 | `38e2d0ad…` | `d00265b4…` | 7 个：`luci-app-homeproxy` 与简体中文翻译 26.275.28698~fadaa67，`sing-box` 1.13.21-r1（15,603,700），armsr `kmod-inet-diag`、`kmod-nf-tproxy`、`kmod-nft-tproxy`、`kmod-tun`（6.12.112-r1） |

`yq`、`sing-box` 和 `kmod-*` 是官方 25.12.6 源按签名索引下载的包；其余由配方在 SDK 里构建。两个包都未签名，`LICENSES/` 里有各上游的许可文件，Nikki 另带两个补丁的原文（`LICENSES/patches/`）。构建结果在构建机 `/srv/fusion/ext-ws/release/extensions-proxy/`，不在仓库里。

### Nikki

- 源码钉在 OpenWrt-nikki 的 tag v1.27.0（`2f47af55`，2026-12-15 起；之前是 main 的 `aaf46bf0`，1.26.2）。1.27.0 修正了核心重建 TUN 设备后路由表 81 丢失默认路由（新的 net 热插拔脚本），并给 LuCI 后端的 curl 参数加了引号。`world` 是 `luci-app-nikki`、三种翻译和 `nikki-core-mihomo`：`nikki` 的 APK 依赖里已有 ca-bundle、curl、yq、firewall4、ip-full、kmod-inet-diag、kmod-nft-socket、kmod-nft-tproxy、kmod-tun、kmod-dummy 和虚拟包 `mihomo`。上游 Kconfig 用从源码编译的 `mihomo-meta` 满足它；这里由本地包 `nikki-core-mihomo`（`packages/nikki-core-mihomo/Makefile`，`PROVIDES:=mihomo`，依赖照抄上游 `mihomo-meta`）提供，所以写进 `world`。
- mihomo 是上游发行二进制 `mihomo-linux-arm64-v1.19.36.gz`，未重编，与 OpenClash 扩展的下载条目完全相同（版本、文件、地址、SHA-256 `8ded8c05…`），装到 `nikki.init` 运行它的 `/usr/bin/mihomo`。SDK 打包时会再 strip 一遍（去掉节头），所以包里的文件不是下载文件解压后的字节（1.19.34 解压后 SHA-256 `022da41e…`，打包后 `4606e164…`；1.19.35 解压后 57,344,126 字节、`482a2c24…`，打包后 57,329,026 字节、`27238fa4…`；1.19.36 解压后 63,111,294 字节、`12cbf5bb…`，打包后 63,091,617 字节、`30551d50…`）；OpenClash 包里的 `clash_meta` 经同样处理，两者逐字节相同。在 aarch64 容器里运行输出 `Mihomo Meta v1.19.36 linux arm64 with go1.26.12`，标签 `with_gvisor`。曾试过用上游 `mihomo-meta` 包配方从源码编译（当时构建机暂时连不上 `proxy.golang.org`，没编成）。按项目决定共用 OpenClash 的二进制，理由是同一个内核只留一份，与网络无关，见上文「内核共用」；Nikki 也因此不需要下载 Go 模块。
- 补丁 0001（`patches/0001-luci-app-nikki-keep-luci-base-a-runtime-dependency.patch`）：上游 `LUCI_DEPENDS:=+luci-base` 让 SDK 先编译 luci-base 的目标包及其 C 程序（lucihttp、rpcd-mod-luci、ucode-mod-html、cgi-io），它们要 base 源里的 ucode、libubox、libnl-tiny，扩展 SDK 没有，构建停止。补丁改用 `LUCI_EXTRA_DEPENDS:=luci-base (>=0)`：APK 仍依赖 luci-base（OpenWrt 要求额外依赖带版本约束，`>=0` 接受任何版本），SDK 不再编译它。`luci-app-nikki` 只装 JavaScript、JSON 和 ucode 文件。
- 补丁 0002（`patches/0002-luci-app-nikki-version-the-translations-with-the-app.patch`）：luci.mk 用 `PKG_PO_VERSION` 给翻译包定版本，默认取最后改动 po 的 git 提交时间；扩展 SDK 复制的是没有 `.git` 的子目录，于是取 po 文件的修改时间，也就是取源码的时刻（第一次构建得到 `0.261202.41400`），每次重新取源码都会变。补丁照 `luci-app-passwall2` 上游的写法设 `PKG_PO_VERSION:=$(PKG_VERSION)`，翻译包版本随应用，现在是 1.27.0。
- 补丁 0003（`patches/0003-luci-app-nikki-keep-showing-the-stored-subscription-name.patch`）：1.27.0 起订阅是有名字的 UCI 段，页面只显示段名，“订阅名称”一栏没有了；上游有意不迁移旧订阅。旧页面加的订阅是匿名段，仍能使用，但列表、配置选择和编辑器里只剩 `cfg…` 编号。补丁让这三处先显示存着的 `name`，没有时才显示段名；存进配置的值不变。新加的订阅名只能用字母、数字和下划线。
- 源码编译那次还发现一个构建器问题（未修，与本配方已无关）：`go_version` 写 25.12.6 packages 源的默认值 1.26 时报 `go: command not found`。共享卷 `fusion-ext-sdk-25.12.6` 里 `golang` 包装包的依赖信息停在上一次 PassWall2 用的 1.27，`golang1.26/host` 没有被编译。以后有配方用与 PassWall2 不同的 Go 版本时，`build-inner.py` 要先处理这一点。

### HomeProxy

- 上游没有 tag，钉在 master 的 `fadaa676`。Makefile 不写 `PKG_VERSION`，版本由 luci.mk 从提交时间推出：`26.275.28698~fadaa67`，扩展版本取其中的 `26.275.28698`。所以配方的 `path` 是 `.`：SDK 复制整个检出（含 `.git`），luci.mk 才能读到提交；否则它会改用文件时间，版本随取源码的时刻变化。取源码是 `--depth 1`，翻译包的版本因此也是 `~fadaa67`（完整历史下是最后改翻译的 `~a2b2338`），内容相同。
- `world` 是 `luci-app-homeproxy`、简体中文翻译和 `sing-box`。`luci-app-homeproxy` 的 APK 已依赖 sing-box、firewall4、kmod-nft-tproxy、ucode-mod-digest；写明 `sing-box` 是为了装 full 变体（`sing-box-tiny` 也提供 `sing-box`，但没有 `with_wireguard`）。firewall4、ucode-mod-digest 和 HomeProxy 页面要的 ip-full 都已在三份默认镜像里。
- sing-box 用 OpenWrt 25.12.6 官方源的签名包 1.13.21-r2，与 PassWall2 共用，不重编；build 3（2026-12-15）只为带上它，HomeProxy 本身没有变化。从 APK 里程序的构建信息核对：标签为 `with_clash_api,with_gvisor,with_quic,with_tailscale,with_utls,with_wireguard`（Go 1.26.12；与 r1 相同，r1 是 Go 1.26.11）；`sing-box-tiny` 只有 `with_gvisor,with_quic,with_utls,with_clash_api`。HomeProxy 页面按 `sing-box version` 的标签决定选项，用到 `with_quic`（Hysteria、Hysteria2、TUIC、QUIC）、`with_utls`、`with_gvisor`（gVisor/混合栈）、`with_wireguard`（需同时有 gVisor）、`with_grpc` 和 `with_acme`。后两个官方包没有（ImmortalWrt 自己的 sing-box 默认也不带）：gRPC 传输仍可用（sing-box 内置的 gun-lite），只少了“gRPC permit without stream”一项；服务端没有 ACME 证书申请。
- HomeProxy master 已按 sing-box 1.14 调整（例如去掉 `independent_cache`），是否还能被 1.13.21 接受做了离线核对：在 aarch64 容器里装上构建出的 `luci-app-homeproxy` 和官方 sing-box，用 HomeProxy 自己的 `generate_client.uc` 生成四种模式的配置（大陆白名单 + Redirect/TProxy、GFWList + TUN、代理大陆 + Redirect、自定义路由 + Redirect/TUN 混合栈），节点覆盖 VLESS Reality/uTLS、Hysteria2、TUIC、WireGuard 端点、Shadowsocks 2022 多路复用、Trojan gRPC、VMess WebSocket、AnyTLS 和 urltest，DNS 覆盖 udp、https、tls、h3。四份配置 `sing-box check` 全部通过。服务端配置未核对。

### 页面和脚本里的内核能力检查

三份镜像的 `modules.builtin`（MU300 为 `/lib/modules/6.18.54/`，两款 Pro 为 `/lib/modules/6.18.54-u30pro-p1/`）都列出 tun、nft_tproxy、nft_socket、nft_redir、nft_queue、inet_diag、tcp_diag、nf_tproxy_ipv4/6、nf_socket_ipv4/6、bridge；Pro 另有 dummy 和 udp_diag。`br_netfilter.ko` 三者都是本机内核的可加载模块，MU300 的 `dummy.ko` 也是。三份镜像都没有 `nft_tproxy.ko`、`tun.ko`、`brutal.ko` 文件，也没有 `/etc/modules.d/30-tun`、`/etc/modules.d/nft-tproxy`。扩展带的 armsr `kmod-*` 装在 `/lib/modules/6.12.112/`，6.18.54 内核不会加载，也不应强行加载；它们的 `/etc/modules.d` 文件会让开机的 kmodloader 按名字在运行内核的目录里找同名模块（内置的跳过）。

| 扩展 | 位置（锁定提交） | 判断方式 | 三份镜像上的结果 | 结论 |
| --- | --- | --- | --- | --- |
| HomeProxy | `root/usr/share/rpcd/ucode/luci.homeproxy:17-19,227`，用于 `view/homeproxy/client.js:286` | `nft_tproxy.ko` 在 `/lib/modules/$(uname -r)/`，或有 `/etc/modules.d/nft-tproxy` | 前者不成立（内置）；后者由扩展装的 armsr `kmod-nft-tproxy` 提供，成立 | 不误报。结果对，但依据是 armsr 包的文件，不是内核 |
| HomeProxy | `luci.homeproxy:228`，用于 `client.js:288-293` | `tun.ko` 或 `/etc/modules.d/30-tun` | 同上，`30-tun` 来自 sing-box 依赖的 armsr `kmod-tun` | 不误报，依据同上 |
| HomeProxy | `luci.homeproxy:225` | `/usr/libexec/ip-full` 存在 | 三份默认镜像都有 ip-full 6.18.0-r2 | 正确 |
| HomeProxy | `luci.homeproxy:226`，用于 `view/homeproxy/server.js:511` | `brutal.ko` | 不成立，内核没有 TCP Brutal（树外模块） | 正确，隐藏 TCP Brutal 选项 |
| HomeProxy | `root/etc/init.d/homeproxy:153,197` | `uname -r` 以 6.6 开头时关 QUIC GSO | 6.18.54 不匹配 | 正确，只针对 6.6 内核 |
| Nikki | `nikki/files/nikki.init:388` | `lsmod \| grep br_netfilter`，加载时把 `bridge-nf-call-ip(6)tables` 置 0 | `br_netfilter` 在三份镜像都是可加载模块，加载后 `lsmod` 能看到 | 正确，没有同类误判 |
| Nikki | `luci-app-nikki` 的页面和 `luci.nikki` | 无内核检查（只查版本：`apk list -I`、`mihomo -v`） | — | 无 |

已确认：上表的文件和行号、`modules.builtin` 与模块文件的内容（三份镜像实物）、armsr kmod APK 里的 `/etc/modules.d` 文件名（`30-tun`、`nft-tproxy`、`nft-socket`、`34-dummy`、`31-inet-diag`）。推测、未在实机验证：HomeProxy 页面在设备上显示 TProxy/TUN 选项；Nikki 的 fake-ip IPv6 路由用 `ip link add … type dummy`（`nikki.init:427`），MU300 靠按需加载本机 `dummy.ko`（`34-dummy` 也会让 kmodloader 在开机时加载它并出现 `dummy0`），Pro 内置；MU300 没有 `udp_diag`，mihomo、sing-box 按进程匹配 UDP 连接时可能查不到进程。

### 离线验证与未做的事

- 构建：`tools/build-extension.py`，默认镜像为 B24 的 MU300 镜像，`--check-rootfs` 为 U30 Pro、F50 Pro 镜像。三份镜像上都只用包内 APK、不联网、不连软件源模拟 `apk add <world>`，全部只有 `Installing`，没有升级、降级、替换或删除；构建末尾用 `installer/backend/extension.py` 加载并检查两个平台。HomeProxy 先后两次构建得到逐字节相同的包。
- 真实 apk：`tests.test_mu300_ext` 的 `RealPackages` 和 `RealReinstall`（`MU300_TEST_RUNTIME_IMAGE=localhost/u30pro-rootfs:25.12.6`、发行输入里的完整 busybox、`MU300_TEST_EXTENSIONS` 为这两个包），对三份镜像各跑一次，全部通过：每个包都能只靠包内 APK 对默认镜像的软件包数据库解析；真装（运行软件包脚本）后改 UCI 设置、改和新加 `/etc/nikki`、`/etc/homeproxy`、`/etc/sing-box` 里的文件，按系统整包更新的方式不经脚本删掉软件包、带回配置再装，改动都保留，不留 `*.apk-new`。
- 内核程序：mihomo 和官方 sing-box 在 aarch64 容器（qemu）里能运行，版本和标签与上文一致；HomeProxy 的配置用官方 sing-box 核对，见上文。
- 离线单元测试：`tools/tests/test-extension-build.py`（配方、补丁、内核共用）、`tests.test_fusion_extensions`（每个配方都有中英文说明）、`tests.test_desktop_extensions`（安装器的界面和翻译里不出现扩展名，名单由配方生成，已含 nikki、homeproxy；该模块后来在 `52b20abe` 随 Python 版安装器一起移除）、`installer/tests/test_extension.py`。
- 构建 Nikki 时 SDK 容器里的僵尸进程会累积（容器 PID 1 不回收孤儿进程），第三遍打包内核模块包时碰到 2048 个进程的上限；`16852458` 给扩展构建的容器加了 `--init` 后正常。

- 未签名、未发布；没有在任何设备上安装。实机至少要看：两个页面的 TProxy/TUN 选项、TProxy 与 TUN 两种模式实际转发、`/etc/nikki`、`/etc/homeproxy` 在系统整包更新后保留，以及与其他代理扩展的互斥提示。

## 上网认证（2026-12-23）

扩展 `fusion-portal`（页面上叫“上网认证”，1.0.0-5 于 2026-12-24 发布，1.0.0-6 于 2026-12-26 发布）让热点上的设备先登录再上网，功能、接口、限制和测试见[上网认证扩展](PORTAL-EXTENSION.zh-CN.md)。
它和前四个扩展不同的地方：

- **没有互斥组**：清单里不写 `group`，设备网页、`mu300-ext` 和电脑安装器都把它当作可以和任何扩展同时安装。它的规则在 `bridge` 表里，
  先于其他扩展的 DNS 和透明代理规则；没登录的设备除了域名查询以外到不了那些规则，登录后照常经过。
- **源码在本仓库**：配方的 `sources` 指向本仓库的一个提交。先提交源码，再用下一个提交更新配方；这个提交要能从 GitHub 取到，合并时不能压缩或变基。
  `sdk.feeds` 是空的，不更新任何软件源，也不编译依赖：`Makefile` 用 `package.mk`，依赖写成“任意版本”的 `EXTRA_DEPENDS`。
- **要求系统版本**：`min_system` 是 fusion-1.3.5，只在这个版本的系统上测试过。更早的系统会列出它，并提示先更新系统。
- **关闭状态安装**：安装后不改变任何设备的上网。卸载时闸门立即撤掉，账号和设置保留，开关改为关闭。
- **随系统更新**：`/etc/fusion-portal` 只属于这个软件包，所以会话和记录按上文「系统整包更新时保留扩展」随扩展带到新系统。首次启动到扩展重新装好之前，热点是开放的。
