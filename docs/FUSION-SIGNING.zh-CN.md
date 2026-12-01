# 通用安装包的签名

通用安装包（`MU300-fusion-…-universal*.zip`）里的 `fusion-bundle.json` 记录了每个组件的 SHA-256。维护者用 Ed25519 密钥对这个文件做 SSH 签名，签名文件是 `fusion-bundle.json.sig`，命名空间为 `mu300-fusion-bundle`。签名覆盖整个包：任何组件被改动，它的哈希就对不上目录；目录被改动，签名就对不上。

允许签名的公钥列在 `installer/backend/fusion-signers`，格式同 `ssh-keygen` 的 ALLOWED SIGNERS。私钥只在维护者的构建机上，不进仓库，不进 CI。

## 谁在什么时候校验

| 入口 | 行为 |
|---|---|
| `Fusion-Install.py`（便携版） | 签名正确时显示签名者。未签名的包默认拒绝，加 `--allow-unsigned` 才继续，并提示“来源未经验证”。签名不符一律拒绝，加了这个参数也一样 |
| 电脑端图形安装器导入通用 ZIP（后端 `universal.py`） | 同样校验。协议的 `package` 命令只有带 `allow_unsigned: true` 才接受未签名的包；目前界面不提供这个选项，所以只能导入签名正确的包。原生安装器要用新后端重新构建后才有这项校验 |
| 设备上 OpenWrt 的 `apk` 软件包 | 不受影响 |

Android 应用（OpenWrt-Tools.apk）、Diff Studio 差异包和系统内差分 OTA 已在阶段 F 删除。阶段 F 计划让全量更新沿用这里的包签名，并为版本索引另设命名空间 `mu300-fusion-index`（F3 步骤）。

签名检查的是 `fusion-bundle.json` 的原始字节，校验通过后才解析它，再逐个校验组件。校验器用纯 Python 实现（`installer/backend/fusion_signature.py`），按 RFC 8032 校验 Ed25519，不依赖系统里 OpenSSH 的版本。

## 能防什么、不能防什么

- 便携版的校验器 `Fusion-Install.py` 和允许签名者列表 `fusion-signers` 都在同一个 ZIP 里，所以它能发现下载损坏、被改动的组件和非官方的重新打包，但防不住连同校验器一起被替换的包。
- 来源要可信，校验器必须来自包外：
  - 之前已经装好的 OpenWrt-Tools 或电脑端安装器，内置了允许签名者列表；
  - 阶段 F 起，设备上的 OTA；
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
mu300-fusion namespaces="mu300-fusion-bundle",valid-after="20261201" ssh-ed25519 AAAA…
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
SSH_AUTH_SOCK=~/.ssh/mu300-signing.agent python3 tools/fusion-bundle.py --portable \
  --mu300-zip … --u30pro-zip … --f50pro-zip … \
  --sign ~/.config/mu300-fusion/release-signing.pub
```

`fusion-bundle.py` 签名后立即用仓库里的 `fusion-signers` 校验。公钥没有列入就停止，不会发布。不加 `--sign` 时产出未签名的开发构建。

## 换钥

在旧密钥那一行的选项末尾加 `,valid-before="YYYYMMDD"`，再加新密钥一行。一行里的所有选项写成一个字段，用逗号连接，中间不能有空格，否则 `ssh-keygen` 读不了这一行，安装入口也会拒绝。签过发布的旧行不要删除，否则已经发出的旧包无法再验证。改动 `fusion-signers` 后，电脑端原生安装器和 OpenWrt-Tools 要重新构建，才能带上新的列表。
