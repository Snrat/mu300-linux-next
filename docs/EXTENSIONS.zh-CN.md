# 扩展包设计

本文定义安装器的「扩展包」机制。第一批扩展包是 PassWall2 和 OpenClash。

## 已定的要求（2026-11-29）

1. **默认镜像不带代理软件**：发行版里没有 PassWall2、OpenClash 或它们的内核程序。原生 WireGuard 不受此限，直接放进默认镜像，见下文「WireGuard」一节。
2. **扩展包是独立的文件**：不随通用安装包分发。用户需要时单独获取，再在安装器里手动选择这个文件导入。
3. **默认完全看不到扩展**：没有导入扩展包时，安装器的界面、命令行帮助、提示、日志和翻译文本里，都不出现 PassWall2、OpenClash 或任何具体扩展的名字。安装器里只有一个中性的入口，叫「导入扩展包…」。
4. **导入后才显示选项**：导入的扩展包通过校验后，安装器才按它清单里写的名称显示对应选项。
5. **同组的扩展只能选一个**：PassWall2 和 OpenClash 都会接管 DNS 和透明代理规则，同时启用会互相冲突。所以它们属于同一个互斥组 `proxy`：可以都不选，也可以选其中一个，但不能两个都选。只导入了一个时，显示为一个复选框；同组导入了两个时，显示为单选：「不安装 / A / B」。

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
- 清单签名：等阶段 D 定下载荷签名方案后补上。在那之前只校验完整性，不校验来源，安装器要如实向用户说明这一点。

## 构建

- 由 `tools/build-extension.py` 构建，复用现有的 OpenWrt SDK 容器流水线（编 LPAC 和 hostapd 用的就是它）。所有上游源码都锁定提交，下载的内核程序锁定 SHA-256，和其他构建输入一样受校验。
- PassWall2：`luci-app-passwall2`，加上它默认需要的 Xray 核心和依赖。
- OpenClash：`luci-app-openclash`，加上 mihomo 内核。
- 构建时离线模拟一遍完整的 apk 依赖解析。缺依赖、版本不兼容或与默认镜像冲突时，构建失败。这部分可以复用 dikeckaan 快照里扩展构建器已有的逻辑。
- 扩展包不进入 `release/` 下的通用安装包，单独输出到 `release/extensions/`。

## 安装器行为

- 命令行：`--extension FILE`，可以给多个。图形界面：一个「导入扩展包…」按钮。默认文本中都不提任何具体扩展。
- 导入时依次核对：格式、各文件的 SHA-256、OpenWrt 版本、架构、平台、互斥组。通过后，在安装计划里显示扩展选项和占用空间。
- 安装时，在写入 OpenWrt 根文件系统的阶段，用 apk 离线安装选中扩展的软件包。安装前再做一次依赖模拟，失败就停止，不会留下装了一半的扩展。
- 事务记录里写明选中扩展的 id、版本和清单的 SHA-256。设备上在 `/etc/mu300/extensions/<id>.json` 留下记录，保留配置的更新和后续的 OTA 都依据它保留这个扩展。
- 默认不选任何扩展。用户导入了扩展包，也不会被自动勾选。

## WireGuard

- 默认镜像加入 `wireguard-tools` 和 `luci-proto-wireguard`。两套内核都已内置 `CONFIG_WIREGUARD=y`。
- `openwrt/no-vpn-payload.py` 的排除名单放行 `wg`，其余条目不变，对应的测试一起更新。

## 验证

- 离线：扩展包构建、清单校验、拒绝不匹配的包、互斥组、默认文本里不出现扩展名（用测试扫描安装器的界面、帮助和翻译）、离线安装到假根目录。
- 实机：只有 U30 Air / M3。分别验证不选、只选 PassWall2、只选 OpenClash 三种情况；验证保留配置的更新之后扩展仍在。Pro 只做离线测试。
