# U30 Pro、M3 Pro 低电量关机（2026-12-17）

有电池的 UMS9632 机型（U30 Pro，以及同板无屏的 M3 Pro）启用公共的 `unisoc-battery`。F50 Pro 没有电池，不启用。
判断规则和原厂依据见 [低电量原厂对照](../../../docs/LOW-BATTERY-STOCK-20261018.zh-CN.md)，这里只写 Pro 的差异。

**没有 Pro 实机，以下都是源码核对和离线测试，不是实机验收。**

## 改之前

- fusion-1.3.3 的 Pro 镜像带着 `unisoc-battery` 的文件，但没有启动链接，脚本、hotplug 入口和适配也都只认 `u30air`。
  从第一版 Pro 打包脚本（`09d920f3d`）起就是这样，没有文档说明是有意的，按遗漏处理。
- Pro 内核没有 charger-manager，充电和电量计驱动也没有关机调用；温控只在 SoC 115 °C 时关机。
  所以电量耗尽时系统会一直运行到硬件断电。由谁断电、断电电压和对文件系统的影响没有实测。

## 没有采用 `u30pro-safety`

参考项目 33333s 的 `safety.uc` 保留在 `native/` 里作来源记录，不进镜像：

- 3%、3.35 V 和一组 55～95 °C 的阈值是它自定的，不是原厂的判断；
- 它另开每 10 秒一次的轮询；
- 它用 `charge_behaviour` 暂停和恢复充电，和已有的限充、手动暂停（`mu300-charge`）是同一个开关，恢复时会覆盖用户的设置。

## Pro 的适配

| 项目 | 做法 |
| --- | --- |
| 机型 | 平台标记 `u30pro` 且 `/etc/mu300/model` 为 `u30pro`；F50 Pro 平台标记相同，靠产品名排除 |
| 临界状态 | 不用驱动的 `capacity_level`：`u30pro-ump965x-fgu.c` 在低于 5% 时就报 Critical，不看是否在充电，不是原厂 HAL 的关机决定。改用 Android 对没有该状态的电池的规则：0% 且不在充电 |
| 充电状态 | 电量计没有 `status`，读 `u30pro-charger-master` |
| 接着外部电源 | 充电芯片有输入，或 Type-C 受电端接着时，只认“充电中”，其他状态按“未定”处理，等下一次事件。开始充电的瞬间会报“已满”，PD 硬复位时输入会丢失约 2 秒，用户暂停充电时报“未充电”，都不等于拔线。电源太弱、电压撑不住时仍由欠压规则关机 |
| 持续欠压 | 门槛电压取自本机原厂设备树的 `cm-shutdown-voltage`，其余沿用公共规则（+120 mV、5 次、800 ms、低于 3.40 V 才复查）。设备树里没有该值时写一条日志，只保留 0% 规则，不自定电压。这条规则和 U30 Air 一样不看是否在充电 |
| 事件来源 | 电量计不发电量或电压变化的内核事件。`u30pro-battlog` 本来就每 10 秒读一次，读数时顺带发 `unisoc.battery`；在写记录之前发，磁盘写满也不影响。拔插和充电状态变化仍由内核事件触发。没有新增轮询，没有改内核 |

关机仍是正常的 `/sbin/poweroff`。更新时新镜像的服务链接会保留，已安装的设备更新后就会启用。

## 还没有证实的

- Pro 原厂设备树里 `cm-shutdown-voltage` 的实际值；已知该设备树有 `charger-manager` 节点。
- Pro 原厂 `sprd-charger-manager` 的欠压参数和 CRITICAL 条件。+120 mV、5 次、800 ms、3.40 V 来自 U30 Air 的原厂模块。

旁证（2026-12-18，来自 kanoqwq/u30pro_openwrt `7a971dc6` 的同名文档，不是我们测的）：@kanoqwq 从自己的一台 U30 Pro 只读核实，原厂模块的参数就是 +120 mV、5 次、800 ms、低于 3.40 V 复查，与我们用的一致；那台的 `cm-shutdown-voltage` 是 3.10 V。只有一台设备，所以上面两项仍要在上机时记录；我们的代码本来就从每台设备自己的设备树读电压，不受影响。
- 电量计的 0% 只是从开机时估计的起点累计出来的，没有用电压校正，可能来得偏早。U30 Air 的驱动在停在 0% 之前会核对电压。
- 真实放电到关机、低电量时带充电器开机、PD 硬复位时的行为。

## 测试

- `platforms/ums9632/tests/test_u30pro_battery_guard.py`：真实 ucode 的判断、三种机型的启动和 hotplug 门槛、
  真实 ubus 上由电量历史唤醒保护并只关机一次、启动和停止链接。
- `platforms/ums9632/tools/test-u30pro-root.py`：准备好的根文件系统里文件与源码一致，有电池的产品有启动链接，F50 Pro 没有。

## 有实机时要看的

1. `ls /etc/rc.d | grep unisoc-battery`，`logread | grep battery-guard`：服务在运行，没有“no cm-shutdown-voltage”。
2. `hexdump -C /sys/firmware/devicetree/base/charger-manager/cm-shutdown-voltage`：记录实际值。
3. 先试低电量插着充电器开机：不应关机。0% 附近充电时重新协商 PD、暂停充电后仍接着电源，也不应关机。
4. 拔掉充电器放电到 0%：日志出现 `requesting orderly poweroff`，设备关机并保持关机。记下关机时的 `voltage_now` 和 `voltage_ocv`，
   如果明显高于 3.4 V，说明 0% 来早了。
