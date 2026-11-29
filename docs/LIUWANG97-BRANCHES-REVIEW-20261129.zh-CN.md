# liuwang97/mu300-linux 未合入分支复审

复审日期：2026-11-29。范围：https://github.com/liuwang97/mu300-linux 中 Fusion `main` 尚未包含的 8 个分支。
方法：只读 `git fetch` 到 `refs/remotes/liuwang97/*`，用 `git merge-base`、`git log main..<分支>`、`git cherry main <分支>`
（按补丁内容比对，不看哈希）和 `git merge-tree`（只写对象库，不动工作区）核对。没有访问设备，没有构建，没有提交或推送。

约定：“已确认”指能由提交、代码、`git cherry`/`merge-tree` 结果直接核对的内容；“作者声称”指分支自己的 FINDINGS 里的实测，
本次没有复现；“假设”是我读代码推出、没有运行证据的判断。作者的实测机型是 U30 Air，但内核是 7.3.0（不是 Fusion 现在发布的 6.18.54）。

已有的相关复审：`docs/FUSION-PR-REVIEW.zh-CN.md`（dikeckaan#454 DDR 调频＋电源域，3.3 节）、
`docs/LIUWANG97-BACKPORT-AUDIT-20261023.zh-CN.md`、`docs/LIUWANG97-POWER-COMPARISON-20261024.zh-CN.md`（cpu-load、b7474ed2）。

## 一、汇总表

“独有提交”指 `git cherry` 标 `+`（补丁不在 main 中）的提交数。各分支的共同基线都远落后于 main（落后 948-2149 个提交），
所以不能把 main 与分支之间的整段差异当作待选集合。

| 分支 | 最新提交 | 与 main 的关系 | 内容 | 建议 |
|---|---|---|---|---|
| boot-speed | 1fb42beb（10-22 日志，提交 10-23） | 领先 9，其中 7 个补丁已在 main（`-`）；独有 2 个：FINDINGS 207 文档、`mainline.config` 的 UCLAMP/THERMAL_NETLINK | 启动提速（PCIe 链路等待、initramfs、kmodloader 预取等）与 gadget os_desc 双重释放修复 | 跳过：代码已在 main（含 `pr/boot-speed`、`pr/gadget-os-desc-double-free`）；配置项 main 已有；仅 FINDINGS 207 可作参考 |
| cpu-load | b7474ed2（10-23） | 领先 6，独有 5；`aca08bd6` 已在 main | 常驻服务降 CPU：rpcd 面板、modemd、sysd 事件化、early-recorder、modemd 锁忙修复（FINDINGS 205-209） | 跳过整分支；`b7474ed2` 的思路 main 已有对应处理，只对照 `home.js` 的“快层已应答则优先”一项（见下） |
| fix/install-ps1-resume-function-order | ee1c4d50（10-22） | 领先 1，补丁已在 main | install.ps1 函数定义顺序 | 跳过（重复） |
| kano-tip-build | 4e30d23e（11-27） | 基线正是 main 里的 `57a5590a`（kanoqwq 11-27）；领先 3，独有 3 | 1 个 `boot/init` 修复＋2 个仅供作者自己 CI 的构建 workflow | 部分采纳：只取 `b7d69051`（需实机）；两个 workflow 不采纳 |
| kernel-7.2-merged | 75295203（10-23） | 领先 12，独有 9；其中 8 个与 `pr/cpu-load` 相同，另有 1 个 7.2 的 PCI 补丁 | `pr/cpu-load` 内容＋7.2 的 PCI link-wait 补丁 0028＋合并提交 | 推迟/跳过：Fusion 只发 6.18.54；7.2 补丁无处可用 |
| power-ddr-dfs-pd | 3477b46d（10-29） | 领先 4，独有 3；`f10c629c`（未用电源域）已在 main | 根树 `upstream/modules/sprd_ddr_dfs`（DDR 调频）＋ fork CI＋FINDINGS 237 | 部分采纳/等实机：见第三节。要点是它没有 CP DVFS，且只在 7.3.0 上实测 |
| power-wifi-modem | 9515860f（10-29） | 领先 1，独有 1 | 纯测量：FINDINGS 239 与 `tools/power/` 四个脚本，不改系统行为 | 采纳测量方法作参考（可选）；不是运行时变更 |
| pr/cpu-load | f5528dd8（10-23） | 领先 8，独有 8 | 整理后的 cpu-load PR（含测试修正） | 跳过（同 cpu-load） |

## 二、已在 main 的补丁（`git cherry` 为 `-`）

- boot-speed：`ed5063e7`、`c3566b8e`、`cd36c245`、`95c3f641`、`bc83e4ee`、`8ec04d68`、`1fb42beb`。
- cpu-load：`aca08bd6`。
- fix/install-ps1-resume-function-order：`ee1c4d50`。
- power-ddr-dfs-pd：`f10c629c`（未用电源域，对应 main 的 `6b153a36`）。

main 的 `git log` 中也有 liuwang97 的 `b7ab6968`（DDR 调频）、`6b153a36`、`83fe7f12`（FINDINGS 238）、`0e31c9eb`、`d7f3a65b`，
但随后 `877eaf9c`（dikeckaan 10-30，“Mainline: DDR and modem DVFS …”）把 DDR 部分换成了 `upstream/dikeckaan/upstream/modules/sprd_dvfs`。
这就是为什么 `power-ddr-dfs-pd` 的 `c01b4e70`（带 `smsg.c` 修改）仍显示为 `+`。

## 三、power-ddr-dfs-pd（重点）

已确认：

- 独有提交：`c01b4e70` 新增根树模块 `upstream/modules/sprd_ddr_dfs/`（`sprd_ddr_dfs.c` 388 行、`ddr_dfs.h`）、
  `module-order.txt` 一行、`build-modules.sh`、`parity` 文件和 `tests/test_sprd_ddr_dfs.py`，并改 `sprd_modem/sipc/smsg.c`
  （`smsg_recv()` 有限超时下把剩余 jiffies 改成返回 0）。`9e020d6e` 是作者 fork 的 CI（“not for upstream”）。`3477b46d` 是 FINDINGS 237 与 `upstream/README.md`。
- 它只做 DDR（SIPC 通道 22 到 pm_sys，注册 devfreq `scene-frequency`，governor `sprd_ddr_auto`）。**没有 `sprd_cp_dvfs`（SIPC 通道 41，modem 的 DVFS）**。
- 对 Fusion 6.18 的意义：Fusion 根树 `upstream/build-modules.sh` 的模块列表是 `wcn_bsp sprd_wlan_combo sprdbt_tty sprd_modem sprd_pmic_wdt mali mu300_thermal ums9620_lpintc`，
  没有任何 DVFS 模块；`sprd_ddr_dvfs`/`sprd_cp_dvfs` 的源码只在 `upstream/dikeckaan/upstream/modules/sprd_dvfs/`，没有被根树构建。
  这与设备上 extra-modules “failed to find a module” 一致（`extra-modules` 第 65 行按名字 modprobe 这两个模块）。
  所以该分支确实补上了“根树构建出一个 DDR 调频模块”，但**不是** `sprd_ddr_dvfs`/`sprd_cp_dvfs` 这两个名字。
- 内核线：作者实测在 **7.3.0**；6.18 和 7.2 只是“编译检查”（`9e020d6e` 的 workflow）。代码用 `__has_include(<linux/devfreq-governor.h>)` 区分 6.18 与 7.x 的 governor 头。
- 证据：厂商 5.4 的 `sprd_ddr_dvfs` 行为、`/scene-frequency`（`sprd,ddr-dvfs`）节点、pm_sys 通道号和协议（`ddr_dfs.h` 为实测所得）。
  它自己写明移植自 mu300-wrt，没有引用实机的原厂二进制逆向。
- 作者声称的实测（FINDINGS 237/238，U30 Air，7.3.0）：启动 5.3 s 时 `384-1866 MHz (7 steps)`，空闲 533/1536 MHz，负载升到 1866；
  Wi-Fi AP、移动数据、USB 正常。功耗：FINDINGS 238 记 8-9 mA（30-40 mW），且只在 5 GHz AP 开启时可见，关闭时无差异；237 自己写“power not measured”。
- 与 `877eaf9c`（dikeckaan，已在 main 的上游树）重叠：同一个 `/scene-frequency`、同一条 SIPC 通道 22；后者还带 CP DVFS、DMC 驱动和 passive governor，
  但实测机型是 F50-B（7.3），“untested on U30 Air”，并明确写过 pm_sys 只应答一次 open、模块不能卸载。
  两者都不是 6.18 上实测的。已有 `FUSION-PR-REVIEW` 3.3 节的结论仍成立：不要并行引入两份 DDR 调频。

假设（未验证）：

- 在 6.18.54 上两者都能编译、绑定、不挂死。没有人在 6.18 上跑过。
- 单独把 `smsg.c` 的两行改动合入是安全的：root 树的 `smsg_recv()` 没有这个修复，且 `877eaf9c` 的说明说“只有 sprd_ddr_dvfs 以有限超时 open”。这一点我只读了代码。
- `sprd_ddr_dfs` 的 `sprd_ddr_auto` governor 与 dikeckaan 的 `sprd-governor` 设计不同，哪个对 U30 Air 的挂起/唤醒和 NR 数据更稳，需要实机。

合并预检（`git merge-tree`，只写对象库）：`c01b4e70` 对 main 有冲突：`upstream/build-modules.sh`、`upstream/dikeckaan/upstream/parity-5.4.txt`、
`smsg.c` 的合并，以及 main 已删除的 `upstream/parity/mainline.list`。不能直接 cherry-pick。

建议：部分采纳，等 U30 Air 实机。路径二选一，不并存：

1. 要在 Fusion 根树启用 DDR 调频，优先把 dikeckaan 的 `sprd_dvfs`（含 CP DVFS）接进根树 `build-modules.sh`/`module-order.txt`，这样 extra-modules 的名字与现有预期一致；
   再用 liuwang97 的 U30 Air 实测（空闲 533/1536、负载 1866、5 GHz AP 下的功耗）当对照基准。
2. 如果选 `sprd_ddr_dfs`，要改写而非 cherry-pick，并且同步修改 extra-modules 的模块名与 parity 表；CP DVFS 仍然缺。
3. 无论选哪个，`smsg_recv` 两行可单独合入。
4. 验证（U30 Air、6.18.54）：模块加载顺序在 SIPC 之后、挂起/唤醒、5G 数据下 DDR 档位、冷启动 20 次、`dmesg` 无 Oops；功耗对照在 5 GHz AP 开/关两种条件下各一组。

## 四、kano-tip-build

已确认：该分支的基线是 `57a5590a`（kanoqwq 11-27“follow active SIM across shortcuts…”），已在 Fusion main；其上只有 liuwang97 的 3 个提交。

- `b7d69051` `boot/init`：两处改动。(a) 根位于 eMMC 隐藏区（desktop root mode `legacy`）时跳过 8 轮 TF 扫描（作者称每次启动省 7.5 s，switch-root 9.0 s→1.4 s）；
  (b) 去掉 `losetup -S`，只按 offset 挂载，原因是启动 ramdisk 的 BusyBox 1.36.1 没有 `-S`（日志 `rootfs-unavailable losetup: invalid option -- 'S'`，设备回到 Android）。
  `git merge-tree` 对 main 无冲突，main 的 `boot/init` 仍有这两处原样代码（第 497-503、558-559 行附近）。
- `3e136bcf`、`4e30d23e`：`.github/workflows/kano-device-build.yml`，作者自己的设备构建（6.18 bundle，之后换成 7.2.8），标明“not for upstream”。与 Fusion 的 `tools/build-release.py` 路径无关，不采纳。

风险与假设：

- (b) 在 Fusion 里是否会触发取决于 Fusion 的 ramdisk BusyBox 是否带 `-S`；这个需要确认 Fusion 的 boot ramdisk 来源（本次未核实）。若带 `-S`，(b) 只会去掉大小限制，影响很小；若不带，则这是一个真实的启动失败。
- 去掉 `-S` 后环回设备不再限制长度；`root_region_valid` 已校验区域，ext4 自身有大小，风险低，但应保留该校验。
- (a) 改变启动语义：legacy 模式下插着 TF 卡也不再扫描。是否有人用“隐藏区根＋TF 卡数据”的组合，需确认。
- 作者的实测是 U30 Air，2026-11-27，未复现。

建议：部分采纳，只取 `b7d69051`，按 Fusion 的 `boot/init` 手工移植并过 `tests/`，必须 U30 Air 实机（eMMC 隐藏区根、有/无 TF 卡各一轮、断电 N 次、回 Android 路径）。

## 五、kernel-7.2-merged

已确认：领先 12，独有 9。其中 8 个与 `pr/cpu-load` 相同（`d9413c5c`…`f5528dd8`），另有 `75295203`：
`upstream/patches/7.2/0028-pci-dwc-host-may-skip-the-link-wait.patch`（+40 行）和 `pcie-sprd.c` 一行，让 7.2 的 `dw_pcie_host_init()` 也能跳过链路等待。其余是合并 PR #372/#373 的提交。
相对其基线共 71 个文件、+10899/-1406。

对 Fusion：main 只发 6.18.54，`upstream/patches/6.18/0024-pci-dwc-host-may-skip-the-link-wait.patch` 已覆盖 6.18，`upstream/patches/7.2/` 只有 `0026`。
7.2 补丁在 6.18 构建里不会被应用。dikeckaan 的上游树里已有 `7.2/0028`（`upstream/dikeckaan/upstream/patches/`）。
风险：整合并分支会把 cpu-load 的一大批 Python/shell 变更和 7.2 内核变更混在一起，违反 AGENTS 的“ucode 优先”与逐项回归要求。

建议：跳过。若将来 Fusion 发 7.2，再单独取 `75295203`（需 7.2 构建＋U30 Air PCIe/Wi-Fi 冷启动）。

## 六、cpu-load 与 pr/cpu-load

已确认：`pr/cpu-load` 的 8 个提交是 `cpu-load` 的整理版（`d9413c5c`…`f5528dd8`，FINDINGS 编号改为 215-217），
`cpu-load` 比它多 `b7474ed2`（FINDINGS 209）。`LIUWANG97-BACKPORT-AUDIT` 已记录：cpu-load 涉及 59 个文件，无法干净应用；
Fusion 采用的是按组件改写（ucode AT 调度、`sms-events.sh`、`ndp-events.sh`、`data-events.sh`），保留 300 s 兜底与既有 AT owner。
`main` 的 `mainline.config` 已有 `UCLAMP_TASK(_GROUP)` 与 `THERMAL_NETLINK`，即 `91c70ea8`/`d9413c5c` 已落实。

相对 `LIUWANG97-POWER-COMPARISON-20261024`：本次没有新内容。该文已列 `b7474ed2` 为“新增且尚未覆盖”。
本次核对：main 的 `mu300-modemd` 里已有“锁被占用是 busy，不是模块无声”的处理（`A lock denial is busy …`、`R.busy`，约 957 行），
所以 modemd 一半的思路已在 main；`home.js` “已应答的快层优先”这一半我没有逐行核对，仍列为待单独核对项。

建议：跳过两个分支；把 `b7474ed2` 的 `home.js` 部分与 main 对照，按需改写（附测试）。

## 七、boot-speed 与 fix/install-ps1-resume-function-order

已确认：boot-speed 的启动提速与 gadget 修复补丁（`1fb42beb`）都已在 main，分别对应 `pr/boot-speed`、`pr/gadget-os-desc-double-free`
和 main 中的 `upstream/patches/0025-usb-gadget-ncm-rndis-os-desc-table-double-free.patch`。独有的 `7f6864a4` 只是 FINDINGS 207 文档
（U30 Air 移动数据 34 s→14.5 s 的作者实测），`91c70ea8` 的配置项 main 已有。install.ps1 修复的补丁已在 main。
建议：跳过，不需要任何动作。

## 八、power-wifi-modem

已确认：单个提交 `9515860f`，新增 FINDINGS 239 和 `tools/power/{pm-run.sh,pm-batch.sh,pm-rrc-diag.sh,pm-summary.py}`，“Nothing in the system is changed”。
作者声称（U30 Air，26 次 120-300 s，通过 SGM41513 的 `REG00` bit7 HIZ 让电池承担全部负载，每 2 s 采样并读库仑计）：
5 GHz 热点空闲约 90-100 mA（2.4 GHz HT20 少 10-14 mA）；NR SA 承载约 380 mA，LTE 约 240 mA；EasyTier 使承载一直保持连接（+220-230 mA）；
DDR DFS、cpu0 簇电源域、cpu4-7 下线各 4-9 mA。没有测手机接入热点、吞吐、LED、原厂 Android 对照。

对 Fusion：它是测量，没有运行时变更，也没有引入对 AT 的访问。注意它让充电芯片进 HIZ，会改动充电状态，只能在受控的 U30 Air 上用；
`tools/power/` 是 Python/shell，按 AGENTS 只适合作为离线诊断，不应进入固件运行时。其结论（NR 与 EasyTier 的代价、DDR DFS 的小收益）与 power-ddr-dfs-pd 的判断一致。
建议：可选采纳——把脚本放到 `work/` 或 `dumps/` 作为 U30 Air 功耗对照工具，不进入发布包；FINDINGS 239 作为参考，不据此改变任何默认值。
