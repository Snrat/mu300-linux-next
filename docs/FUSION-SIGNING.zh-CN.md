# 通用安装包的签名

每个安装包（`MU300-fusion-…-windows-x64.zip`、`-macos-arm64.zip`、`-linux-x64.zip` 和设备升级用的 `-device-update.zip`）里的 `fusion-bundle.json` 记录了每个组件的 SHA-256，四个包各自签名。维护者用 Ed25519 密钥对这个文件做 SSH 签名，签名文件是 `fusion-bundle.json.sig`，命名空间为 `mu300-fusion-bundle`。签名覆盖整个包：任何组件被改动，它的哈希就对不上目录；目录被改动，签名就对不上。

允许签名的公钥列在 `installer/backend/fusion-signers`，格式同 `ssh-keygen` 的 ALLOWED SIGNERS。私钥只在维护者的构建机上，不进仓库，不进 CI。

## 谁在什么时候校验

| 入口 | 行为 |
|---|---|
| 包里的 Go 安装器（`Fusion-Installer*`、`fusion-install*`，G4 起） | 用内置的允许签名者列表校验。签名正确时显示签名者。未签名的包默认拒绝，命令行加 `--allow-unsigned` 才继续，并提示“来源未经验证”。签名不符一律拒绝，加了这个参数也一样 |
| 设备上 OpenWrt 的 `apk` 软件包 | 不受影响 |
| 扩展包（`*.fusion-ext.zip`）和扩展索引 | 同一把发布密钥，另用两个命名空间，见下面“扩展包和扩展索引” |

Android 应用（OpenWrt-Tools.apk）、Diff Studio 差异包和系统内差分 OTA 已在阶段 F 删除。全量更新沿用这里的包签名；版本索引 `fusion-index.json` 由同一把发布密钥另用命名空间 `mu300-fusion-index` 签名，见下面“版本索引”。

签名检查的是 `fusion-bundle.json` 的原始字节，校验通过后才解析它，再逐个校验组件。电脑端的校验器在 Go 引擎里（`installer/engine/internal/sig`），设备上的更新器用纯 Python 实现（`installer/backend/fusion_signature.py`），都按 RFC 8032 校验 Ed25519，不依赖系统里 OpenSSH 的版本。签名者列表是同一份：引擎内嵌的 `installer/engine/internal/sig/fusion-signers` 由测试保证与 `installer/backend/fusion-signers` 相同，通用包顶层另附一份，供 `tools/fusion-sign.py` 核对。

## 能防什么、不能防什么

- 包里的安装器和它内置的允许签名者列表都在同一个 ZIP 里，所以它能发现下载损坏、被改动的组件和非官方的重新打包，但防不住连同安装器一起被替换的包。签名目录还列出了每个主机程序和 ADB 的 SHA-256（`host` 字段），可以对照着手动验证。
- 来源要可信，校验器必须来自包外：
  - 之前已经装好的电脑端安装器，内置了允许签名者列表；
  - 阶段 F 起，设备上的更新器 `fusion-update`（用镜像里自带的签名者列表）；
  - 用户自己手动验证（见下）。
- 手动验证：从仓库（不要用下载的 ZIP 里的）取 `installer/backend/fusion-signers`，解压通用包后运行：

  ```sh
  ssh-keygen -Y verify -f fusion-signers -I mu300-fusion -n mu300-fusion-bundle \
    -s fusion-bundle.json.sig < fusion-bundle.json
  ```

## 维护者：生成密钥（只做一次）

在 WSL 构建机上，由维护者本人执行，口令也由本人输入：

```sh
mkdir -p ~/.config/mu300-fusion && chmod 700 ~/.config/mu300-fusion
ssh-keygen -t ed25519 -C "mu300-fusion release" -f ~/.config/mu300-fusion/release-signing
cat ~/.config/mu300-fusion/release-signing.pub
```

把公钥加进 `installer/backend/fusion-signers` 并提交，例如：

```
mu300-fusion namespaces="mu300-fusion-bundle,mu300-fusion-index,mu300-fusion-extension,mu300-fusion-extensions",valid-after="20261201" ssh-ed25519 AAAA…
```

私钥和口令要另外备份（离线介质或密码管理器）。丢失私钥只能换钥，不能补签。

## 当前的发布密钥

`mu300-fusion`，Ed25519，指纹 `SHA256:79gukGbuioOEqn35Bnpe27ucoHB8PGwoVdDZn3UvvHY`，2026-12-01 起生效。
私钥由维护者保管在 Windows 上（从 Xshell 导出为 OpenSSH 格式），按下面“在 Windows 上签名”的步骤使用。

## 维护者：在 Windows 上签名

私钥不在构建机上时，先在 WSL 里照常构建出未签名的通用包，再在 Windows 上签名。`tools/fusion-sign.py`
只处理目录文件和签名，不接触私钥：

```powershell
python tools\fusion-sign.py extract <未签名的通用包.zip> --out $env:USERPROFILE\fusion-sign
ssh-keygen -Y sign -f <私钥文件> -n mu300-fusion-bundle $env:USERPROFILE\fusion-sign\fusion-bundle.json
python tools\fusion-sign.py attach <未签名的通用包.zip> $env:USERPROFILE\fusion-sign\fusion-bundle.json.sig <签名版.zip>
```

第二步由密钥持有人在自己的 PowerShell 里运行，口令也由本人输入。`attach` 会检查签名属于仓库
`fusion-signers` 里的公钥，并且包里自带的列表也有这把公钥（列入公钥之前构建的包要重新构建），
然后写出签名版和它的 `.sha256`，原来的包和已有文件都不覆盖。

## 维护者：在构建机上签名

签名经 ssh-agent 进行，构建脚本只拿公钥文件，不接触私钥和口令：

```sh
ssh-agent -a ~/.ssh/mu300-signing.agent -t 8h
SSH_AUTH_SOCK=~/.ssh/mu300-signing.agent ssh-add ~/.config/mu300-fusion/release-signing
SSH_AUTH_SOCK=~/.ssh/mu300-signing.agent python3 tools/fusion-bundle.py \
  --mu300-zip … --u30pro-zip … --f50pro-zip … --host-set <主机程序集> \
  --sign ~/.config/mu300-fusion/release-signing.pub
```

`fusion-bundle.py` 写出四个包，各签一次，每次签名后立即用仓库里的 `fusion-signers` 校验。公钥没有列入就停止，不会发布。不加 `--sign` 时产出未签名的开发构建。

## 版本索引（阶段 F）

设备的“检查更新”读取 `fusion-index.json`：版本、发布日期、设备升级包（`-device-update.zip`，不带电脑端程序，G4 起）的文件名、大小和 SHA-256、各机型的镜像版本，以及中英文更新说明。索引不写下载地址，设备从索引所在的目录取同名的包，所以换镜像或本地测试服务时不用改索引；包的完整性由索引里的大小和 SHA-256 保证。格式和校验在 `installer/backend/fusion_index.py`，设备端更新器用同一个文件。

```powershell
python tools\fusion-release.py index <签名版 MU300-…-device-update.zip> --notes-zh 说明.zh.md --notes-en notes.en.md --out <发布目录>
ssh-keygen -Y sign -f <私钥文件> -n mu300-fusion-index <发布目录>\fusion-index.json
python tools\fusion-release.py check <发布目录>
python tools\fusion-release.py publish <发布目录>
```

- `index` 只接受签名正确的设备升级包（电脑用的包会被拒绝：设备会整个下载索引指向的包），已有文件不覆盖。
- 第二步由密钥持有人运行。命名空间必须是 `mu300-fusion-index`：通用包的签名不能拿来当索引签名，反过来也不行。
- `check` 要求发布目录里有四个包和各自的 `.sha256`、索引和索引签名，以及一份扩展合集 `fusion-extensions-bundle.zip`（从发布 `extensions` 复制；发布说明里叫“功能拓展包”，是发布提供的唯一一个扩展文件），不能有单独的扩展包，并核对所有签名、设备升级包的大小和 SHA-256、版本和各机型镜像、四个包的固件相同，以及合集的索引签名和每个扩展包。单独的扩展包只在发布 `extensions` 里，设备按扩展索引从那里下载。
- `publish` 先做同样的检查，再用 `gh release create --verify-tag` 在 `Snrat/mu300-linux-next` 上为已有标签创建 Release，上传上面这些文件。不加 `--yes` 只打印命令；仓库是公开的，发布前要确认内容。

手动验证索引：

```sh
ssh-keygen -Y verify -f fusion-signers -I mu300-fusion -n mu300-fusion-index \
  -s fusion-index.json.sig < fusion-index.json
```

## 扩展包和扩展索引

同一把发布密钥还签两样东西，各用自己的命名空间，彼此和通用包、版本索引都不能互相顶替：

| 签什么 | 命名空间 | 签名放在 |
|---|---|---|
| 扩展包的 `extension.json`（列着每个 APK 的 SHA-256） | `mu300-fusion-extension` | 包内的 `extension.json.sig` |
| 扩展索引 `fusion-extensions.json` | `mu300-fusion-extensions` | 同目录的 `fusion-extensions.json.sig` |

```powershell
python tools\fusion-sign.py extension-extract <扩展包.fusion-ext.zip> --out $env:USERPROFILE\ext-sign
ssh-keygen -Y sign -f <私钥文件> -n mu300-fusion-extension $env:USERPROFILE\ext-sign\extension.json
python tools\fusion-sign.py extension-attach <扩展包.fusion-ext.zip> $env:USERPROFILE\ext-sign\extension.json.sig <输出目录>\<同名>.fusion-ext.zip

python tools\fusion-release.py extensions-index <发布目录>
ssh-keygen -Y sign -f <私钥文件> -n mu300-fusion-extensions <发布目录>\fusion-extensions.json
python tools\fusion-release.py extensions-check <发布目录>
python tools\fusion-release.py extensions-bundle <发布目录>
python tools\fusion-release.py extensions-publish <发布目录>
```

- `extension-attach` 先用仓库的 `fusion-signers` 校验签名，再写出带签名的新包；已签名的包和已存在的输出都拒绝。
- `extensions-index` 只收录签名正确的扩展包；`extensions-check` 核对索引签名，以及每个包的大小、SHA-256、自身签名和清单。
- 扩展合集（`fusion-release.py extensions-bundle <发布目录>` 写出 `fusion-extensions-bundle.zip`）不需要再签名，也没有新的命名空间：它装的就是签好名的 `fusion-extensions.json` 和 `fusion-extensions.json.sig`，加上索引列出的、各自签了名的扩展包。读取方先用 `mu300-fusion-extensions` 验索引签名，再核对每个包的大小和 SHA-256。格式见 [扩展包设计](EXTENSIONS.zh-CN.md) 的「扩展合集」。
- `extensions-publish` 上传到固定发布 `extensions`（不标记为最新），已发布的扩展包从不替换。不加 `--yes` 只打印命令，发布前要确认内容。
- 设备上 `mu300-ext` 交给更新器的辅助程序校验扩展包签名，`fusion-update` 校验扩展索引签名，都用镜像里的 `fusion-signers`；桌面安装器用安装包里随附的同一份文件。细节见 [扩展包设计](EXTENSIONS.zh-CN.md)。

手动验证：

```sh
unzip -p 扩展包.fusion-ext.zip extension.json > extension.json
unzip -p 扩展包.fusion-ext.zip extension.json.sig > extension.json.sig
ssh-keygen -Y verify -f fusion-signers -I mu300-fusion -n mu300-fusion-extension -s extension.json.sig < extension.json
ssh-keygen -Y verify -f fusion-signers -I mu300-fusion -n mu300-fusion-extensions \
  -s fusion-extensions.json.sig < fusion-extensions.json
```

扩展合集里的索引同样验证：先 `unzip -p fusion-extensions-bundle.zip fusion-extensions.json > fusion-extensions.json`（签名文件同理），再用上面最后一条命令；索引里每个扩展包的 SHA-256 再和 `unzip -p fusion-extensions-bundle.zip <包名> | sha256sum` 对一下。

## 换钥

在旧密钥那一行的选项末尾加 `,valid-before="YYYYMMDD"`，再加新密钥一行。一行里的所有选项写成一个字段，用逗号连接，中间不能有空格，否则 `ssh-keygen` 读不了这一行，安装入口也会拒绝。签过发布的旧行不要删除，否则已经发出的旧包无法再验证。改动 `fusion-signers` 后，电脑端原生安装器要重新构建、设备镜像要发新版，才能带上新的列表。
