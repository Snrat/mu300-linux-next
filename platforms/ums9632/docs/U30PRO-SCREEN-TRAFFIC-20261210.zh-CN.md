# U30 Pro 信息屏流量页（2026-12-10）

## 来源

采用 kanoqwq/u30pro_openwrt `f1992984`（kano，2026-12-07）的屏幕部分。本仓库的以下文件与该提交的父版本逐字节相同，
补丁直接适用：

- `devices/u30pro/native/tools/u30pro_ui.c`、`ui/bus.h`、`ui/common.h`、`ui/data.h`、`ui/menu.h`、`ui/pages.h`
- `devices/u30pro/overlay/usr/sbin/u30pro-panel-control`、`u30pro-ui-feed`
- 新文件 `devices/u30pro/overlay/usr/share/ucode/u30pro/traffic-screen.uc`

`u30pro-ui-feed` 保留本仓库已有的 `whole()` 整串匹配。kano 的设计说明见他仓库的
`docs/U30PRO-SCREEN-TRAFFIC.zh-CN.md` 和 `docs/U30PRO-SCREEN-DATA.zh-CN.md`。

## 屏幕上增加的内容

- 主屏流量卡：今日用量、套餐剩余和进度条。功能菜单在 Wi-Fi 之后新增“流量”详情页。
- 全屏流量提醒：区分“仅提醒”“达到断网线、正在暂停”“已暂停上网”三种情况，亮屏时复查一次。
- 下拉菜单的“数据”开关：已触发达量断网时先确认，确认后只关闭当前卡生效的断网开关，再恢复 WAN；确认期间切卡会被拒绝。
- “认证信息”页、实时局域网地址、Wi-Fi 休眠时间菜单（2026-12-25 起只在休眠服务支持时显示入口；U30 Pro 从 2026-12-28 起启用，见 [Wi-Fi 自动休眠](../../../docs/WIFI-AUTO-SLEEP.zh-CN.md)）。

数据来自原有的统计服务和策略事件，没有新的轮询、AT 查询或 NR0 读取。

同批的屏幕小游戏（kano `69248491`）不采用。`626f1aa9` 中“亮屏时唤醒休眠的 Wi-Fi”这次没有带上，2026-12-28 随 Wi-Fi 自动休眠一起移植。

## 本仓库的改写

- 计费年（dikeckaan/mu300-linux#519）：
  - 投影按网页的同一规则选出离额度更近的周期，打平时取计费年。
  - 卡片、详情和提醒的标签随之显示“年度剩余”“本年剩余”“本年”。
  - 周期和每日提醒的键与之前相同，已确认过的提醒不会再弹。
- 年度断网：数据开关的确认只关闭正在生效的断网开关，可能是周期断网线、年度额度，或两者都关；没有生效的保持原样。
  统计暂时不可用、而断网由本机持有时，两个开关都会关闭。
- `traffic-screen.uc` 的日期用 `whole()` 整串匹配，与 kano `626f1aa9` 的修复相同。

`adaptations.json` 中六个原生文件的 sha256 与 kano 的 `f1992984` 一致。
`common.h`、`data.h`、`pages.h` 再加上本仓库的计费年改动，记录了新的 sha256 和原因。字体不需要重新生成：
12/14/16 px 字号自带 GB2312 一级字，新增标签用到的“年”“度”“本”都在其中。

## 测试（离线）

- `platforms/ums9632/tests/u30pro_screen_traffic.py`（已列入 `tools/test-u30pro-native.sh`）：
  - 在 OpenWrt 容器中运行真实的 `traffic-screen.uc` 投影，覆盖周期、计费年、打平、提醒键、年度断网以及断网是否已生效。
  - 在主机上编译原生界面，对比卡片、详情和提醒标签区域的像素，确认标签随周期变化。
- `openwrt/tests/traffic-policy*.{uc,sh}`：
  - kano 的数据开关单元、worker 和故障测试，以及一万次开关压力测试。
  - 另加年度断网的确认用例，通过 `tests/test_traffic_core.py` 运行。

以上都是离线结果。本仓库的测试机是 U30 Air，没有在 U30 Pro 实机上验证屏幕和 WAN 行为。
