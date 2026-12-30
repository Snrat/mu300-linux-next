# 设备端全量更新：fusion-update

阶段 F 起，MU300 Fusion 只用全量包更新，差分 OTA 已删除。设备上的 `fusion-update` 负责检查、下载、安装和回退；之后的设备网页“系统更新”和电脑端安装器的 `--update` 都调用它。

## 命令

| 命令 | 作用 |
|---|---|
| `fusion-update check [--source URL]` | 下载并校验签名的版本索引 `fusion-index.json`，比较已装版本 |
| `fusion-update download` | 下载上次检查到的设备升级包（`-device-update.zip`，不带电脑端程序），可断点续传；核对大小、SHA-256 和包签名，不对就删掉 |
| `fusion-update apply [--bundle 文件] [--extension 文件]... [--reboot]` | 安装已下载的包，或电脑传上来的包；已装扩展在新系统首次启动时重新安装 |
| `fusion-update rollback [--reboot]` | 回到保留的上一版本和它的 boot |
| `fusion-update status` | 当前或上一次操作的状态（JSON，给网页用） |
| `fusion-update clean` | 删除保留的旧版本、下载和残留 |
| `fusion-update extensions [--source URL]` | 下载并校验签名的扩展索引，列出适合本机的扩展、已装版本和可更新的版本 |
| `fusion-update extension-install ID [--switch]` | 按扩展索引下载 ID 的包（可断点续传），核对后交给 `mu300-ext install` 安装或更新；`--switch` 替换同一互斥组里已装的扩展并删除它的配置。更新已装的扩展后，更新前正在运行的服务由 `mu300-ext` 重启；没能重启的服务写在状态信息里，更新本身仍算完成 |
| `fusion-update extension-inspect-file 文件` | 网页上传的扩展包或扩展合集：`mu300-ext inspect` 校验后，把其中适合本机的扩展写进 `extensions-upload.json`；不是签名的、适合本机的包或合集就删除 |
| `fusion-update extension-install-file 文件 [ID] [--switch]` | 网页上传的扩展包，或上传的扩展合集里的扩展 ID：同样校验后交给 `mu300-ext install`，之后删除上传的文件 |
| `fusion-update extension-remove ID` | `mu300-ext remove ID` |
| `fusion-update extension-status` | 当前或上一次扩展操作的状态（JSON） |

只有执行 `check` 和 `extensions` 时才联网取索引，后台不轮询。两个命令各自还会顺带刷新对方的索引（`also_refresh`）：`extensions` 取一次版本索引，让“扩展包”页能建议先升级系统；`check` 在装有扩展时取一次扩展索引，让“系统更新”页能提醒扩展有新版本。顺带的这次总共最多 15 秒，不重试；失败、签名不对都不影响命令本身的结果，原来保存的内容也保留。用 `--source` 指定地址取来的索引不会被顺带刷新换掉，直到下一次不带 `--source` 的检查。扩展操作与系统更新共用一把锁，状态写在 `extensions-status.json`，不覆盖系统更新的 `status.json`。扩展的细节见 [扩展包设计](EXTENSIONS.zh-CN.md)。索引地址默认是 `https://github.com/Snrat/mu300-linux-next/releases/latest/download/fusion-index.json`，可以用 uci 选项 `fusion_update.main.source` 改成镜像。设备升级包和索引签名都从索引发布所在的目录下载：`fetch` 逐次跟随跳转，取最后一个仍以 `fusion-index.json` 命名的跳转地址（去掉它的查询参数）；没有这样的跳转时用源地址本身，原样使用，和以前一样（用 `?url=` 之类查询参数选文件的代理照常可用）。GitHub 上就是 `releases/download/版本标签/`，不是之后跳到的 `release-assets.githubusercontent.com` 签名地址；签名也就和索引出自同一个版本，不会在两次请求之间换成更新的 latest。所以镜像只要在同一目录同时放索引、签名和这个包即可。这个目录记在 `index/published`（扩展索引的记在 `extensions/published`）。fusion-1.3.1 及以前取的是跳转结束时的地址，记作 `base`，在 GitHub 上是 release-assets 下什么都没有的目录，网页“下载并升级”和按索引安装扩展都会失败；新版本不读 `base`，没有 `published` 时要求先重新检查（两个页面打开时都会自动检查）。这些旧版本可以在同一页面“上传系统包”（fusion-1.2.0 起），或用电脑端 `--update` 升级到修好的版本。扩展索引默认是 `https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json`（固定发布 `extensions`），uci 选项是 `fusion_update.main.extensions_source`。

原项目的 `mu300-update` 仍是函数库（`mu300-user-packages`、构建脚本和账号迁移服务会加载它）。在 Fusion 镜像上，它的 `check` 转给 `fusion-update`，`apply`、`boot`、`rollback`、`rollback-boot`、`clean` 拒绝执行并提示改用 `fusion-update`，不会再装上原项目的系统。

## 电脑上的便携入口

`Fusion-Install.py --update [--host 地址]`（菜单 3）用解压后的签名通用包升级已安装 Fusion 的设备，默认地址 `192.168.77.1`，用户 root，密码在运行时询问（输错可重试三次）：

1. 在电脑上校验包签名（未签名的包不提供升级），读取设备的机型和版本，确认包里的版本更新；
2. 只把本机型用到的组件和目录、签名打成一个小 ZIP，连同包里自带的 `fusion-update`（及其所需的 `mu300-update` 函数库和校验模块）上传到设备 Linux 分区的 `.fusion-update/upload/`，核对上传后的 SHA-256；
3. 显示计划，输入 yes 后在设备后台运行 `fusion-update apply --bundle … --reboot`，跟随设备的状态文件显示进度；判断状态时用设备自己的时钟。`--extension 文件`（可给多个）把扩展包一起上传，作为新系统的扩展包优先使用（离线时或扩展索引里没有的扩展）；
4. 设备重启后用同一密码重新连接，确认运行的是新版本，再删除上传的文件。

设备端失败时保留 `status.json` 和上传目录里的 `remote.log`，便于查看原因。`--rollback`（菜单 4）同样经 SSH 调用 `fusion-update rollback --reboot`。R1 设备还没有 `fusion-update`，也能这样升级到 R2。

测试：`tests/test_fusion_remote.py` 用脚本化的设备覆盖成功、取消、密码错误重试、设备端失败、版本不新、空间不足、未签名包、随附扩展包和回退。

## 设备网页“系统更新”

LuCI 的“系统 → 系统更新”（`luci-app-mu300` 的 `view/mu300/update.js`）：

- 打开页面时检查一次，也可以点“检查更新”；后台不轮询，只有操作进行时才每 2 秒读一次状态；
- 显示当前版本、最新版本、发布日期、下载大小和更新说明（中文界面显示中文说明，其他语言显示英文说明，按纯文本显示）；
- “下载并升级”要确认两次，之后依次执行 `fusion-update download` 和 `apply --reboot`，下载时显示进度；
- 有保留的上一版本时显示“回退到上一版本”，确认一次后执行 `rollback --reboot`；
- 可以把更新源改成镜像地址，或恢复默认。

后端是 rpcd 的 ucode 插件 `fusionupdate`（`usr/share/rpcd/ucode/fusionupdate.uc`，逻辑在 `usr/share/ucode/mu300/update.uc`）。读取权限只有 `status`，写入权限只有 `check`、`upgrade`、`rollback`、`set_source`；后台启动的命令都是固定的，`set_source` 只接受 http(s) 地址并写进 uci。

“系统 → 扩展包”（`view/mu300/extensions.js`，rpcd 插件 `fusionextensions`，逻辑在 `usr/share/ucode/mu300/extensions.uc`）按同样的规则调用上面的扩展命令，见 [扩展包设计](EXTENSIONS.zh-CN.md)。写入权限是 `check`、`install`、`remove`、`inspect_upload`、`install_upload`、`set_source`，扩展 id 要在已装、索引提供或上传文件校验后提供的范围内；`install` 和 `install_upload` 的 `confirm_switch` 只有为 `true` 时才加 `--switch`；上传只允许写 Linux 分区上固定的一个文件（扩展包或扩展合集都写这个位置）。

## 信任

- 索引：发布密钥对 `mu300-fusion-index` 命名空间的签名；包：对 `mu300-fusion-bundle` 的签名。两者不能互相顶替。
- 设备用镜像自带的 `fusion_signature.py`、`fusion_index.py` 和 `fusion-signers` 校验（构建时由 `tools/stage-fusion-update.py` 从 `installer/backend` 复制，和安装器用的是同一份）。
- 未签名、签名不符、版本不比已装的新、没有本机型镜像的包，一律拒绝。更旧的版本只能通过 `rollback` 回去。

## 安装过程

1. 校验包，按本机型（`/etc/mu300/release.json` 的 profile）从通用包拼出发行目录。
2. **先算好新 boot，再动系统**：
   - 读 Android 槽的原厂 boot 作模板，必须是 64 MiB 的 v4 镜像，且不是 Linux boot；
   - 从当前 Linux boot 的 ramdisk 里找出 Android 运行库段：所有条目都在 `android/` 下的那一个 LZ4 段，原样复用，不重新压缩。找不到或不止一个就停止；
   - 本机安装信息（存储模式、安装身份、四个 boot-control 记录）从当前 boot 原样带过去。存储模式是 `install-part`、`prepare` 这类未完成状态时停止，交给电脑端安装器；
   - 桌面段用新版本的 `desktop/boot_image.py` 和 `desktop/files/boot` 生成。设备上没有 LZ4 压缩工具，所以这一段用只含字面量的 LZ4 帧（`build-boot-image.py` 的 `lz4_literal`），比压缩版大约多 3 MB，仍在 48 MiB 之前结束；
   - 生成后先用编解码器读回核对：内核、init、带过来的文件和 Android 运行库都在。当前 boot 留作备份。
3. **已装扩展**：为每个已装扩展找一个适合新系统的包，依次取 `--extension` 给的包、保留的副本、扩展索引里的包（下载后核对大小、SHA-256、签名和是否适合新系统）。有扩展找不到包时在这里停止，系统不变。扩展的安装或切换中途中断、还没被 `mu300-ext` 收尾或撤销（运行中的系统里有 `/etc/mu300/extensions/.transaction.json` 或 `.switch.json`）时也在这里停止：这时扩展记录说不清装了哪些扩展，先运行 `mu300-ext install-pending`（或重启）。
4. 用 `mu300-update` 的 `apply_one` 把新系统解到 `openwrt.new`，带过设置（`etc/config`、`etc/mu300`、蜂窝、蓝牙、dropbear、crontab、`root/` 等）、账号、厂商文件和启用的服务，记录用户自装的软件包。另外按原生 `sysupgrade` 的规则保留：已装软件包里设备改过的配置文件（新镜像也有这个包、并且新镜像的文件就是软件包原样时）、`/etc/sysupgrade.conf` 列出的路径、设备上另加的软件源（如 Aurora 设置程序加的 `customfeeds.list`）；保留了软件源时，`/etc/apk/keys` 里新镜像没有的公钥一起保留，否则源会验签失败。`/lib/apk/packages/*.conffiles` 和 `/lib/upgrade/keep.d/*` 登记的其他文件和目录见下面的“清单登记的文件和目录”，HTTPS 证书和私钥就在其中。证书由 `92-mu300-uhttpd-key` 在首次启动、uhttpd 启动之前再检查一次，名单里的共用私钥（上游旧版镜像自带）仍会删掉，由设备另做一对。设备自己做的证书有效 397 天，uhttpd 不会自动续期（原生 OpenWrt 也一样）；要换新的，删掉这两个文件再重启 uhttpd。切换之前，`apply_one` 调用 `fusion-update` 的 `new_system_hook`：扩展包放进新系统的 `/etc/mu300/extensions/pending/`（首次启动重新安装），去掉带过去的扩展记录和副本，把扩展的软件包从用户自装包名单里去掉，把挪开的扩展配置放回原处，复制只属于扩展的 `/etc` 目录（如 `/etc/openclash`），其中扩展软件包自带、没有改过的文件（按旧系统 apk 数据库的校验和判断）不复制，由新系统里安装的包提供。然后交换目录：`openwrt` → `openwrt.old`，`openwrt.new` → `openwrt`。旧的 OTA 插件和 `/etc/unisoc-ota` 不在保留清单里，不会带进新系统。
5. 写入新 boot 并回读。写入失败时换回旧系统，恢复旧 boot。
6. 用 `mu300-next-boot --trial` 安排一次 OpenWrt 试启动，不改默认启动选择；连续启动失败会回到 Android。

**清单登记的文件和目录**：新旧两个系统的同名清单都登记的路径（目录则是其中的每个文件），按下面的规则处理，复制时保留属主和权限：

| 旧系统里的文件 | 处理 |
|---|---|
| 不属于任何软件包，新镜像里没有 | 带过去：设备或用户自己建的 |
| 软件包自带、设备上改过，新镜像的文件就是软件包原样 | 带过去，用户的改动优先（如 `/etc/nftables.d/10-custom-filter-chains.nft`） |
| 软件包自带、没有改过 | 用新镜像的 |
| 新镜像里有同名文件，但不属于软件包，或本项目改过 | 用新镜像的 |
| 软件包自带，新镜像没有这个包 | 不带，由重新安装的软件包提供 |

有没有改过按 apk 数据库里的校验和判断。链接不带：它指向的文件可能没有带过来，而 `nftables.d` 里只要有一个读不了的文件，整套防火墙规则都加载不了。`*.apk-new` 和镜像自己的 `/etc/profile.d/mu300*.sh` 也不带。现有镜像里，这条规则保留的是：

- HTTPS 证书和私钥 `/etc/uhttpd.crt`、`/etc/uhttpd.key`；
- 网页里保存的 CPU 核心、CPU 空闲和网络性能设置：`/etc/unisoc-cpu-cores.json`、`/etc/unisoc-cpu-idle.json`、`/etc/unisoc-network-performance.json`；
- `/etc/nftables.d`、`/etc/dnsmasq.d`、`/etc/udhcpc.user.d`、`/etc/odhcp6c.user.d`、`/etc/profile.d`、`/etc/luci-uploads` 里用户建的或改过的文件；
- 用户建的 `/etc/ppp/ip-up`、`ip-down`、`ipv6-up`、`ipv6-down` 和 `/etc/bash.bash_logout`。

其他文件不会自动保留，包括自装软件包（扩展包除外）在 `/etc/config` 以外的配置；要保留，把路径写进 `/etc/sysupgrade.conf`。

带过设置的是执行更新的那份 `mu300-update`，不是新镜像里的那份：电脑端 `--update` 上传新包自带的更新程序，从哪个旧版本开始都按新包的规则保留；在设备网页或设备命令行里更新，用的是已装旧系统的更新程序。所以 fusion-1.3.3 及以前的设备经网页升级时，上面“清单登记的文件和目录”还会再丢一次（HTTPS 证书会换一次），从那以后才保留；要在这一次就保留，用电脑端 `--update`，或先把要留的路径写进 `/etc/sysupgrade.conf`（fusion-1.2.0 起有效）。

内核模块（`/lib/modules/<内核版本>/`）：新系统用镜像自带的模块，设备上为同一内核版本另加的 `.ko` 带过去。更新时正在运行的内核，它的模块（含自己加的）也整套带过去：更新在切换目录和写入新 boot 之间断电，或回退在写回旧 boot 和换回旧系统之间断电时，启动的是旧内核加新系统，没有这套模块就没有 Wi-Fi 和蜂窝。更早内核的模块不再带过去，日志里有一行 `modules of earlier kernels not copied`；它们不会再被加载，回退也用不到，因为 `openwrt.old` 里有自己的模块。所以系统里最多有两套模块，内核版本没变的下一次更新后只剩一套；`/lib/modules` 下名字不是内核版本（`6.18.71`、`6.18.71-u30pro-p1` 这种形式）的目录、链接和文件照旧保留。以前每次更新都把所有旧内核的模块再抄一遍，MU300 系列每套约 25 MB，Pro 约 16 MB，已经积下的在下一次更新时清掉（在网页里更新时要再晚一次，原因见上一段）。有拿不准的情况时仍全部保留：正在运行的不是要更新的那个系统（例如回退后还没重启）、旧系统里没有正在运行的内核的模块、新镜像不带模块。

新系统首次启动时，镜像的 uci-defaults 会再运行一次（OpenWrt 的 sysupgrade 保留设置时也是这样）。`90-mu300` 只给从未配置过的配置写首次默认值；带过去的配置有它当初建的 `system.mu300_leds` 节，主机名、时区、语言、主题、指示灯、LAN、WAN、DHCP 和防火墙的设置都保持原样，只补镜像自带的 USB 控制台行，以及旧配置缺少的 `earlyusb` 防火墙区（已有的这个区缺 `rndis0` 时补上，RNDIS 模式下开机早期电脑才连得上）、USB 主机的 DHCP 固定地址（同一台电脑在 NCM 和 RNDIS 下的两个 MAC 都记上，旧的只有一个时补另一个；按配置里的 LAN 地址；用户自己的静态租约已经占用这个地址或这台主机的 MAC 时不补，`dmesg` 里有一行 `no DHCP pin`，否则 dnsmasq 会因地址重复而退出）和 `wan` 的路由跃点（没有设过时为 100，Wi-Fi 上行优先，见 [蜂窝默认路由](CELLULAR-ROUTE-METRIC.zh-CN.md)）。U30 Pro、F50 Pro 的 `99-u30pro` 只写调制解调器接线（AT 端口、两个卡槽），并给以前配好、还没有 IPv6 伴随接口的 Wi-Fi 中继补上一个（`u30pro-relay-share migrate`，用户自己的不动，见 [Pro Wi-Fi 中继](../platforms/ums9632/docs/WIFI-RELAY.zh-CN.md)）。以前这两个脚本每次更新后都会把这些设置改回默认值：U30 Air 从 `fusion-1.0.0` 升级到 `fusion-1.1.0` 后，用户改过的主机名变回了机型名。

记录下来的自装软件包由 `mu300-user-packages` 在首次启动联网后装回：先一次装全部，失败再逐个装；设置放回原处，服务按更新前的状态启用或停用。全部装完后，回来的软件包里更新前启用的服务按开机顺序（`/etc/rc.d` 记录里的 `S` 序号）各重启一次：apk 装包时 OpenWrt 的 `default_postinst` 就启动了它的服务，那时排在后面的包（比如插件包）还没装，放回的设置也还没用上，启动失败的服务要等下次开机。镜像自己的服务（如 dbus）不重启。`apk update` 只要有一个源没响应就整体失败：发行版自己的源（`distfeeds.list`）都响应、只是其他源（用户加的、Aurora 源、Pro 的 ImmortalWrt 源）没响应时算已联网，照常装回，没响应的源写进日志、`mu300-user-packages status` 和登录提示，这时装不上的包可能就在那个源里，留到下次启动再试，第 5 次启动仍装不上才记为失败；发行版的源没响应时仍按离线等待（每 5 分钟试一次，约一小时，然后下次启动再试，最多 5 次启动）。

状态和备份在 Linux 分区的 `.fusion-update/` 里：`status.json`、`index/`、`download/`、`rollback/`（上一版本的 boot 备份和计划）。所有机型的 Linux boot 从 48 MiB 起是持久启动日志，开机头 7 分钟里 `early-recorder` 一直在写，所以判断分区有没有被改过时只看 48 MiB 以内和尾部 64 字节。MU300 的 boot 也只写这两段；Pro 的四个分区整块写入，计划里记的是整个镜像的校验值，判断 `boot` 时改用保留的两份镜像重新计算，旧版本留下的计划同样适用。fusion-1.3.5 及以前的 Pro 拿整个分区比较，新系统启动记过日志后就回退不了（`boot_b changed since the boot was prepared`），开机头几分钟里更新也可能被拒；都只是拒绝，没有写坏过。

## 测试

`tests/test_fusion_update.py` 在临时目录里模拟一台由电脑端安装器装好的设备（Android 槽原厂模板、Linux 槽三段 ramdisk、旧系统和用户数据），用 `ssh-keygen` 生成的测试密钥签名，覆盖：

- 新 boot 复用 Android 运行库段、带过安装信息、换上新内核和 init；
- 运行库段不明确、安装未完成、模板不是原厂 boot 时不写入；
- 回读和分区被改动后拒绝写入；
- 签名、版本和索引命名空间；
- 经本地 HTTP 服务检查、断点续传下载、安装；被篡改的下载被删除；
- 按 GitHub 的跳转方式（`releases/latest/download` → `releases/download/标签` → 路径里不再有文件名的签名地址）检查和断点续传下载，升级包和签名取自版本目录；扩展索引和扩展包同样取自发布 `extensions`；旧版本留下的 `base` 不被采用；`fetch` 对镜像自己的跳转（含带查询参数的跳转地址）、按查询参数选文件的源地址、跳转循环、跳到本地文件和错误码的处理；
- 安装后回退，写 boot 失败时恢复旧系统和旧 boot；
- 更早内核的模块不带过去，回退后都还在；更新和回退中途断电时，新系统里有会启动的那个内核的模块；
- 原差分 OTA 交付测试保护的用户状态：Wi-Fi（含关闭的射频）、流量账本、蓝牙配对、NFC 和按键设置、账号、用户软件包；
- 已装扩展：副本、扩展索引（经本地 HTTP 服务）、给定文件三种来源交给新系统，配置和扩展自己的 `/etc` 目录带过去，回退后旧系统的扩展原样；换成更新的版本时，没改过的旧文件不带过去，用户改过和新加的文件保留；同一版本重装后文件与原来相同；签名不对的给定文件、找不到适合新系统的包、取不到扩展索引时不改动；
- 扩展命令：列出、按索引安装、上传的包、卸载，被篡改的下载不安装。

以上都是离线验证。U30 Air 的实机验收在 F7。

## U30 Pro、F50 Pro

这两款的 Linux 槽是原生的三个容器。`fusion-update` 按电脑端安装器的做法生成：

- 以 Android 槽的 boot 为模板合成规范 boot（新内核和通用段，加上带过来的安装信息，包括 `etc/mu300-android-slot`）；
- 用编解码器的 `native_images` 按 Android 槽的 boot、vendor_boot、init_boot 生成 Linux 槽的三个容器，vendor_boot 保留本机的 DTB 和 bootconfig；dtbo 取 Android 槽的；
- 每个容器大小必须与 Linux 槽的分区一致；写入前确认四个分区都还是计划时的内容，逐个整块写入并回读；Android 槽和 misc 不写。

这部分只有离线测试（`tests/test_fusion_update.py` 的 `NativeBoot`），没有实机验证。

## 实现语言

AGENTS.md 要求设备端新功能用 ucode。这里的签名校验（Ed25519）、通用包拼装和 boot 镜像的字节处理用镜像已带的 python3，复用安装器里已经测试过的同一份代码；用 ucode 重写这些字节处理风险更大。流程控制用 shell 并复用 `mu300-update` 的迁移函数。设备网页的后端（F4、扩展包页面）用 ucode；扩展包的安装和事务（`mu300-ext`）也是 ucode，只有签名校验交给同一个 python3 辅助程序。
