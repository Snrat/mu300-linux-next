MU300 Fusion 1.1.0

- 系统更新改用签名的完整发行包。差分 OTA（系统补丁插件、Diff Studio）和 Android 应用已删除。
- 新增设备网页“系统 → 系统更新”：打开页面或点击“检查更新”时检查本项目 GitHub Releases 上的新版本，确认两次后下载并升级。设置、账号、厂商文件和自装软件包会保留，旧系统保留为可回退的上一版本。更新源可以改成镜像地址。
- 设备上的命令 fusion-update：check、download、apply、rollback、status、clean。
- 便携入口 Fusion-Install.py 新增“升级”和“回退”（--update、--rollback）：在电脑上经 SSH 升级已安装的设备，1.0.0 的设备也可以这样升级。
- 版本索引 fusion-index.json 和安装包都用发布密钥签名，设备和电脑都会校验，未签名或签名不符的包不会安装。
- 修正：在 Windows 上生成的安装器压缩包把普通文件记成所有人可写。

U30 Air 已实机验证；V50、U30 Pro、F50 Pro 只有离线验证。
