MU300 Fusion 1.1.0

- 系统更新改用签名的完整发行包。差分 OTA（系统补丁插件、Diff Studio）和 Android 应用已删除。
- 新增设备网页“系统 → 系统更新”：打开页面或点击“检查更新”时检查本项目 GitHub Releases 上的新版本，确认两次后下载并升级。设置、账号、厂商文件和自装软件包会保留，旧系统保留为可回退的上一版本。更新源可以改成镜像地址。
- 设备上的命令 fusion-update：check、download、apply、rollback、status、clean。
- 便携入口 Fusion-Install.py 新增“升级”和“回退”（--update、--rollback）：在电脑上经 SSH 升级已安装的设备，1.0.0 的设备也可以这样升级。
- 版本索引 fusion-index.json 和安装包都用发布密钥签名，设备和电脑都会校验，未签名或签名不符的包不会安装。
- 新增设备网页“系统 → 扩展包”：从本项目 GitHub Releases 的签名扩展索引中选装扩展包，已装的扩展可以单独更新和卸载，也可以上传签名的扩展包离线安装。同一互斥组的扩展只能装一个。扩展有自己的发布节奏，不跟系统版本走。
- 系统整包更新会保留已装的扩展：新系统首次启动时重新安装，扩展的配置一并保留。1.0.0 的设备升级时，从扩展索引取适合新系统的扩展包；便携入口也可以用 --extension 提供。
- 扩展包和扩展索引都用发布密钥签名，未签名的扩展包默认拒绝。设备命令 fusion-update 增加 extensions、extension-install、extension-remove；mu300-ext 支持原地更新扩展，失败时退回原版本。
- 修正：在 Windows 上生成的安装器压缩包把普通文件记成所有人可写。

U30 Air 已实机验证；V50、U30 Pro、F50 Pro 只有离线验证。
