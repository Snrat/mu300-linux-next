// SPDX-License-Identifier: GPL-2.0-only
/* Native U30 Pro master SGM41513. Identify the real fixed 0x1a device behind
 * the original ti,bq2560x_chg DT node. Use the selected stock battery profile;
 * report measured status and programmed limits through power_supply.
 * OTG operations use the real hardware bit and reject sourcing onto live VBUS.
 * Charging policy (source tables, JEITA, bypass) is in sgm_policy() below; it only
 * changes input/charge current, lowers the charge voltage in the hot band and restores
 * the selected profile voltage afterwards. It does not invent battery measurements.
 */
#include <linux/bitops.h>
#include <linux/i2c.h>
#include <linux/gpio/consumer.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/power/u30pro-pd9.h>
#include <linux/regulator/driver.h>
#include <linux/regulator/machine.h>
#include <linux/regulator/of_regulator.h>
#include <linux/regmap.h>
#include <linux/workqueue.h>
#include <linux/slab.h>
#include <linux/usb/phy.h>
#include "u30pro-sgm41513-values.h"
#include "u30pro-battery-profile.h"

#define SGM_CONTROL 0x01
#define SGM_TIMER 0x05
#define SGM_STATUS 0x08
#define SGM_VBUS_STATUS 0x0a
#define SGM_ID 0x0b
#define SGM_OTG BIT(5)
#define SGM_WD_RESET BIT(6)

static bool battery_present = true;
module_param(battery_present, bool, 0444);
MODULE_PARM_DESC(battery_present, "Physical battery fitted; preserve USB/OTG without battery policy when false");

struct sgm_jeita {
 int t_up, t_rec;	/* 0.1 degC (stock value minus the 1000 offset) */
 u32 ichg, cv;		/* uA, uV */
};

/* The current charging policy uses the master only. Keep the unused stock
 * parallel charger in its complete disabled state: CHG_CONFIG=0 alone leaves
 * its input converter connected and caused +38 mA on the inspected MU5358.
 */
struct u30_sgm_slave {
 struct i2c_client *hw;
 struct regmap *pmic;
 struct gpio_desc *disable;
 u32 pd_reg;
 int last_error;
};

struct u30_sgm {
 struct device *dev;
 struct i2c_client *hw;
 struct u30_sgm_slave *slave;
 struct mutex lock;
 struct power_supply *psy;
 struct power_supply_desc psy_desc;
 struct regulator_desc vbus_desc;
 struct delayed_work poll;
 struct usb_phy *usb_phy;
 struct notifier_block usb_nb;
 struct notifier_block pd_nb;
 struct work_struct source_work;
 bool stopping;
 int legacy_id_result;
 int last_error;
 u8 last_status;
 unsigned long data_writes;
 unsigned long watchdog_pings;
 unsigned long poll_errors;
 /* charging policy */
 bool policy_on;
 u8 boot_vreg;			/* diagnostic only; may contain an earlier JEITA reduction */
 u32 cv_max_uv;
 int battery_index, battery_id_mv;
 u32 tbl_ichg[4], tbl_iin[4];	/* 0 SDP, 1 DCP, 2 CDP, 3 other */
 struct sgm_jeita jeita[8];
 struct sgm_jeita fchg_jeita[8];
 int fchg_jeita_n;
 int jeita_n, jeita_idx;
 int behaviour;			/* POWER_SUPPLY_CHARGE_BEHAVIOUR_* */
 u32 user_iin, user_ichg;	/* uA, 0 = automatic */
 int pol_type, pol_temp, pol_pd_ma;
 u32 pol_iin, pol_ichg, pol_cv;
 bool pol_charge;
 bool pd_ovp_ready;
 bool pd_ovp_touched;
 u8 pd_saved_ovp;
 u32 fchg_iin, fchg_ichg;
 u32 fchg_ocv_max;
 int pd_ocv, pd_vbat, pd_ibat, pd_vbus;
 bool pd_measurements_valid, pd_wanted, pd_fast_active, pd_transition;
 unsigned int pd_enable_count, pd_disable_count;
 unsigned int pd_poll_ms;
 unsigned long pd_next_check;
};

/* All callers hold lock; no read of clear-on-read REG09/REG0E here. */
static int sgm_read(struct u30_sgm *s, u8 reg)
{
 return i2c_smbus_read_byte_data(s->hw, reg);
}
static int sgm_write_control(struct u30_sgm *s, u8 value)
{
 int ret = i2c_smbus_write_byte_data(s->hw, SGM_CONTROL, value);
 if (!ret) s->data_writes++;
 return ret;
}

static int sgm_ichg_code(u32 ua)
{
 int code, best = 0;
 /* codes above 60 decode to more than 3 A (the shared helper clamps them): never select those */
 for (code = 0; code <= 60; code++)
  if (sgm41513_ichg_ua(code) <= ua)
   best = code;
 return best;
}

static int sgm_cv_code(u32 uv)
{
 int code, best = 0;
 /* Code 15 is exactly 4.35 V, not the linear sequence's 4.336 V. */
 for (code = 0; code <= 24; code++)
  if (sgm41513_cv_uv(code << 3) <= uv)
   best = code;
 return best;
}

static int sgm_update_reg(struct u30_sgm *s, u8 reg, u8 mask, u8 value)
{
 int cur = sgm_read(s, reg), ret;
 if (cur < 0) return cur;
 if ((cur & mask) == value) return 0;
 ret = i2c_smbus_write_byte_data(s->hw, reg, (cur & ~mask) | value);
 if (!ret) s->data_writes++;
 return ret;
}

static int sgm_slave_update(struct u30_sgm_slave *slave, u8 reg, u8 mask, u8 value)
{
 int old = i2c_smbus_read_byte_data(slave->hw, reg);
 if (old < 0) return old;
 if ((old & mask) == value) return 0;
 return i2c_smbus_write_byte_data(slave->hw, reg, (old & ~mask) | value);
}

/* Actual LTY B04 sqc_bq2560x role-slave stop sequence. Preserve the master,
 * BATFET, current/voltage limits, input detection and Type-C power role.
 * Attempt the remaining disable steps even if one I2C transaction fails.
 */
static int sgm_slave_stop(struct u30_sgm *s)
{
 struct u30_sgm_slave *slave = s->slave;
 int ret, error = 0;
 if (!slave) return 0;
 ret = sgm_slave_update(slave, SGM_CONTROL, BIT(4), 0);
 if (ret) error = ret;
 ret = sgm_slave_update(slave, SGM_TIMER, GENMASK(5, 4), 0);
 if (ret && !error) error = ret;
 ret = sgm_slave_update(slave, 0x00, BIT(7), BIT(7));
 if (ret && !error) error = ret;
 if (slave->disable) {
  gpiod_set_value_cansleep(slave->disable, 1);
 } else {
  ret = regmap_update_bits(slave->pmic, slave->pd_reg, BIT(0), BIT(0));
  if (ret && !error) error = ret;
 }
 slave->last_error = error;
 return error;
}

static void sgm_put_device(void *data)
{
 put_device(data);
}

static int sgm_slave_prepare(struct u30_sgm *s)
{
 struct device_node *node;
 struct i2c_client *legacy;
 struct platform_device *provider;
 struct u30_sgm_slave *slave;
 int id, again, ret;

 if (!battery_present) return 0; /* F50 Pro has no battery charging policy. */
 node = of_find_compatible_node(NULL, NULL, "ti,bq2560x_chg2");
 if (!node) return 0;
 if (!of_device_is_available(node)) { of_node_put(node); return 0; }
 if (!of_property_read_bool(node, "role-slave")) {
  of_node_put(node); return -EINVAL;
 }
 legacy = of_find_i2c_device_by_node(node);
 if (!legacy) { of_node_put(node); return -EPROBE_DEFER; }
 ret = devm_add_action_or_reset(s->dev, sgm_put_device, &legacy->dev);
 if (ret) { of_node_put(node); return ret; }
 if (legacy->dev.driver) { of_node_put(node); return -EBUSY; }
 slave = devm_kzalloc(s->dev, sizeof(*slave), GFP_KERNEL);
 if (!slave) { of_node_put(node); return -ENOMEM; }
 slave->hw = devm_i2c_new_dummy_device(s->dev, legacy->adapter, 0x1a);
 if (IS_ERR(slave->hw)) { of_node_put(node); return PTR_ERR(slave->hw); }
 id = i2c_smbus_read_byte_data(slave->hw, SGM_ID);
 again = i2c_smbus_read_byte_data(slave->hw, SGM_ID);
 if (id < 0 || again < 0 || (id & 0x7c) || (id & 0x7f) != (again & 0x7f)) {
  of_node_put(node); return id < 0 ? id : again < 0 ? again : -ENODEV;
 }
 if (of_find_property(node, "enable-gpios", NULL) ||
     of_find_property(node, "enable-gpio", NULL)) {
  slave->disable = devm_fwnode_gpiod_get_index(s->dev, of_fwnode_handle(node),
                    "enable", 0, GPIOD_OUT_HIGH_OPEN_DRAIN, "u30pro-slave-disable");
  of_node_put(node);
  if (IS_ERR(slave->disable)) return PTR_ERR(slave->disable);
 } else {
  of_node_put(node);
  node = of_find_compatible_node(NULL, NULL, "sprd,ump9651-syscon");
  if (!node) return -ENODEV;
  /* Original UMP9651 binding: reg[5] is SLAVE_CHG_PD, mask bit0. */
  ret = of_property_read_u32_index(node, "reg", 5, &slave->pd_reg);
  provider = of_find_device_by_node(node);
  of_node_put(node);
  if (!provider) return ret ? ret : -EPROBE_DEFER;
  if (ret) { put_device(&provider->dev); return ret; }
  ret = devm_add_action_or_reset(s->dev, sgm_put_device, &provider->dev);
  if (ret) return ret;
  slave->pmic = dev_get_regmap(provider->dev.parent, NULL);
  if (!slave->pmic) return -EPROBE_DEFER;
 }
 s->slave = slave;
 ret = sgm_slave_stop(s);
 if (!ret) dev_info(s->dev, "stock unused slave i2c%d:1a isolated\n", legacy->adapter->nr);
 return ret;
}

static int sgm_load_tables(struct u30_sgm *s)
{
 static const char * const names[4] = {
  "charge-sdp-current-microamp", "charge-dcp-current-microamp",
  "charge-cdp-current-microamp", "charge-unknown-current-microamp" };
 struct device_node *bat;
 u32 pair[2], row[4];
 int i, n, ret;
 bat = u30pro_battery_profile(s->dev->of_node, &s->battery_index, &s->battery_id_mv);
 if (IS_ERR(bat)) return PTR_ERR(bat);
 ret = of_property_read_u32(bat, "constant-charge-voltage-max-microvolt", &s->cv_max_uv);
 if (ret) goto out;
 if (s->cv_max_uv < 3856000 || s->cv_max_uv > 4624000) { ret = -EINVAL; goto out; }
 s->fchg_ocv_max = 4200000; /* stock CM default, selected battery may override */
 of_property_read_u32(bat, "fast-charge-threshold-microvolt", &s->fchg_ocv_max);
 if (s->fchg_ocv_max < 3520000 || s->fchg_ocv_max > 4624000)
  s->fchg_ocv_max = 0;
 {
  u32 fchg[2];
  if (s->fchg_ocv_max &&
      !of_property_read_u32_array(bat, "charge-fchg-current-microamp", fchg, 2) &&
      fchg[0] >= 100000 && fchg[0] <= 3500000 &&
      fchg[1] >= 100000 && fchg[1] <= 3500000) {
   /* Stock sprd_battery_info: pair[0] is cell current, pair[1] input. */
   s->fchg_iin = min_t(u32, fchg[1], 3200000);
   s->fchg_ichg = min_t(u32, fchg[0], 3000000);
  }
 }
 for (i = 0; i < 4; i++) {
  ret = of_property_read_u32_array(bat, names[i], pair, 2);
  if (ret) goto out;
  s->tbl_ichg[i] = pair[0]; s->tbl_iin[i] = pair[1];
 }
 n = of_property_count_u32_elems(bat, "dcp-jeita-temp-table");
 if (n < 8 || n % 4 || n / 4 > ARRAY_SIZE(s->jeita)) { ret = -EINVAL; goto out; }
 for (i = 0; i < n / 4; i++) {
  if (of_property_read_u32_index(bat, "dcp-jeita-temp-table", i * 4 + 0, &row[0]) ||
      of_property_read_u32_index(bat, "dcp-jeita-temp-table", i * 4 + 1, &row[1]) ||
      of_property_read_u32_index(bat, "dcp-jeita-temp-table", i * 4 + 2, &row[2]) ||
      of_property_read_u32_index(bat, "dcp-jeita-temp-table", i * 4 + 3, &row[3])) {
   ret = -EINVAL; goto out;
  }
  if (row[0] > 2000 || row[1] > 2000) { ret = -EINVAL; goto out; }
  s->jeita[i].t_up = (int)row[0] - 1000;
  s->jeita[i].t_rec = (int)row[1] - 1000;
  s->jeita[i].ichg = row[2];
  s->jeita[i].cv = row[3];
  if ((i && s->jeita[i].t_up <= s->jeita[i - 1].t_up) ||
      (row[2] && (row[3] < 3856000 || row[3] > 4624000))) {
   ret = -EINVAL; goto out;
  }
 }
 s->jeita_n = n / 4;
 /* Fast charging uses its selected battery's own JEITA table, not an
  * assumption that it is identical to DCP (it is on the inspected unit). */
 n = of_property_count_u32_elems(bat, "fchg-jeita-temp-table");
 if (n >= 8 && !(n % 4) && n / 4 <= ARRAY_SIZE(s->fchg_jeita)) {
  for (i = 0; i < n / 4; i++) {
   int k;
   for (k = 0; k < 4; k++)
    if (of_property_read_u32_index(bat, "fchg-jeita-temp-table", i * 4 + k, &row[k])) break;
   if (k != 4 || row[0] > 2000 || row[1] > 2000 ||
       (i && (int)row[0] - 1000 <= s->fchg_jeita[i - 1].t_up) ||
       (row[2] && (row[3] < 3856000 || row[3] > 4624000))) break;
   s->fchg_jeita[i] = (struct sgm_jeita){(int)row[0] - 1000,
                      (int)row[1] - 1000, row[2], row[3]};
  }
  if (i == n / 4) s->fchg_jeita_n = n / 4;
 }
 if (!s->fchg_jeita_n) s->fchg_iin = s->fchg_ichg = 0;
 s->policy_on = true;
 ret = 0;
out:
 of_node_put(bat);
 return ret;
}

/* index of the JEITA band for a temperature: band i covers [t_up[i-1], t_up[i]); i == n means too hot */
static int sgm_band(struct u30_sgm *s, int t)
{
 int i;
 const struct sgm_jeita *table = s->pd_fast_active ? s->fchg_jeita : s->jeita;
 int count = s->pd_fast_active ? s->fchg_jeita_n : s->jeita_n;
 for (i = 0; i < count; i++)
  if (t < table[i].t_up) return i;
 return count;
}

/* Each boundary has its own stock recovery point. Walk crossed boundaries so
 * cooling out of the stop band can enter the warm band before normal charging.
 */
static int sgm_jeita_band(struct u30_sgm *s, int t)
{
 int target = sgm_band(s, t), band = s->jeita_idx;
 struct sgm_jeita *table = s->pd_fast_active ? s->fchg_jeita : s->jeita;
 int count = s->pd_fast_active ? s->fchg_jeita_n : s->jeita_n;
 if (band < 0 || band > count) return target;
 while (band < target) {
  struct sgm_jeita *edge = &table[band];
  if (edge->t_rec > edge->t_up && t < edge->t_rec) break;
  band++;
 }
 while (band > target) {
  struct sgm_jeita *edge = &table[band - 1];
  if (edge->t_rec < edge->t_up && t > edge->t_rec) break;
  band--;
 }
 return band;
}

/* SGM41513 PN0's PSEL indication is not a BC1.2 DCP/CDP result. The stock
 * Unisoc PHY/PMIC already owns D+/D- detection and notifies its final type. */
static int sgm_source_type(struct u30_sgm *s)
{
 if (READ_ONCE(s->usb_phy->chg_state) != USB_CHARGER_PRESENT) return 3;
 switch (READ_ONCE(s->usb_phy->chg_type)) {
 case SDP_TYPE: return 0;
 case DCP_TYPE: return 1;
 case CDP_TYPE: return 2;
 default: return 3;
 }
}

static int sgm_usb_type(struct u30_sgm *s)
{
 switch (sgm_source_type(s)) {
 case 0: return POWER_SUPPLY_USB_TYPE_SDP;
 case 1: return POWER_SUPPLY_USB_TYPE_DCP;
 case 2: return POWER_SUPPLY_USB_TYPE_CDP;
 default: return POWER_SUPPLY_USB_TYPE_UNKNOWN;
 }
}

/* Called with s->lock held, from the 5 s poll and after any user change. */
static void sgm_policy(struct u30_sgm *s)
{
 struct power_supply *bat, *pd;
 union power_supply_propval v;
 int status, control, type, band, temp = INT_MIN;
 u32 iin, ichg, cv;
 bool charge;

 s->pd_measurements_valid = false;
 if (!s->policy_on) return;
 status = sgm_read(s, SGM_STATUS);
 control = sgm_read(s, SGM_CONTROL);
 if (status < 0 || control < 0) return;
 if ((control & SGM_OTG) || !(status & BIT(2))) return;	/* OTG source mode, or no valid input */

 type = sgm_source_type(s);
 iin = s->tbl_iin[type];
 ichg = s->tbl_ichg[type];

 s->pol_pd_ma = 0;
 pd = power_supply_get_by_name("sprd-tcpm-source-psy-sc27xx-pd");
 if (pd) {
  int online = 0, volt = 0, cur = 0, usb = POWER_SUPPLY_USB_TYPE_UNKNOWN;
  if (!power_supply_get_property(pd, POWER_SUPPLY_PROP_ONLINE, &v)) online = v.intval;
  if (!power_supply_get_property(pd, POWER_SUPPLY_PROP_VOLTAGE_NOW, &v)) volt = v.intval;
  if (!power_supply_get_property(pd, POWER_SUPPLY_PROP_CURRENT_MAX, &v)) cur = v.intval;
  if (!power_supply_get_property(pd, POWER_SUPPLY_PROP_USB_TYPE, &v)) usb = v.intval;
  power_supply_put(pd);
  if (online && volt > 0 && volt <= (s->pd_ovp_ready ? 9500000 : 6000000) && cur > 0) {
   s->pol_pd_ma = cur / 1000;
   /* A-C DCP may expose a default Type-C 500 mA alongside real BC1.2.
    * Only an explicit PD contract replaces BC1.2's allowance downward. */
   if (usb == POWER_SUPPLY_USB_TYPE_PD || usb == POWER_SUPPLY_USB_TYPE_PD_PPS)
    iin = min_t(u32, cur, 3200000);
   else if ((u32)cur > iin) iin = min_t(u32, cur, 3200000);
   if (ichg < 3000000) ichg = 3000000;
   if (volt > 6000000) {
    s->pd_fast_active = true;
    iin = min_t(u32, iin, s->fchg_iin);
    ichg = min_t(u32, ichg, s->fchg_ichg);
   }
  }
 }
 if (s->user_iin && s->user_iin < iin) iin = s->user_iin;
 if (s->user_ichg && s->user_ichg < ichg) ichg = s->user_ichg;
 if (iin < 100000) iin = 100000;
 if (iin > 3200000) iin = 3200000;
 if (ichg > 3000000) ichg = 3000000;

 /* JEITA */
 cv = s->cv_max_uv;
 bat = power_supply_get_by_name("u30pro-battery");
 if (bat) {
  if (!power_supply_get_property(bat, POWER_SUPPLY_PROP_TEMP, &v)) temp = v.intval;
  if (!power_supply_get_property(bat, POWER_SUPPLY_PROP_VOLTAGE_OCV, &v)) {
   s->pd_ocv = v.intval;
   if (!power_supply_get_property(bat, POWER_SUPPLY_PROP_VOLTAGE_NOW, &v)) {
    s->pd_vbat = v.intval;
    if (!power_supply_get_property(bat, POWER_SUPPLY_PROP_CURRENT_NOW, &v)) {
     s->pd_ibat = v.intval;
     if (!power_supply_get_property(bat, POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE, &v)) {
      s->pd_vbus = v.intval;
      s->pd_measurements_valid = v.intval >= 3900000 && v.intval <= 10500000;
     }
    }
   }
  }
  power_supply_put(bat);
 }
 if (temp == INT_MIN) {
  if (ichg > 1000000) ichg = 1000000;	/* no temperature: stay gentle */
 } else {
  struct sgm_jeita *table;
  int count;
  if (!s->pd_wanted && s->pd_measurements_valid && s->pd_vbus < 6500000)
   s->pd_fast_active = false;
  table = s->pd_fast_active ? s->fchg_jeita : s->jeita;
  count = s->pd_fast_active ? s->fchg_jeita_n : s->jeita_n;
  band = sgm_jeita_band(s, temp);
  s->jeita_idx = band;
  if (band >= count) {
   ichg = 0;
  } else {
   if (table[band].ichg < ichg) ichg = table[band].ichg;
   if (table[band].cv < cv) cv = table[band].cv;
  }
 }
 charge = ichg > 0 && s->behaviour != POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE;

 if (s->pd_transition && s->pd_fast_active && s->pd_measurements_valid &&
     s->pd_vbus >= 6500000 && s->pd_wanted)
  s->pd_transition = false;
 if (s->pd_transition && iin > 1500000) iin = 1500000;

 sgm_update_reg(s, 0x00, 0x1f, (iin / 1000 - 100) / 100);
 if (ichg > 0) sgm_update_reg(s, 0x02, 0x3f, sgm_ichg_code(ichg));
 sgm_update_reg(s, 0x04, 0xf8, sgm_cv_code(cv) << 3);
 sgm_update_reg(s, 0x01, BIT(4), charge ? BIT(4) : 0);
 s->pol_type = type; s->pol_temp = temp == INT_MIN ? -9999 : temp;
 s->pol_iin = iin; s->pol_ichg = ichg; s->pol_cv = cv; s->pol_charge = charge;
}

static int sgm_apply_policy(struct u30_sgm *s)
{
 int ret, master;
 /* A slave I2C fault must not stop the master adapting to a weaker source. */
 sgm_policy(s);
 ret = sgm_slave_stop(s);
 if (s->policy_on && s->behaviour == POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE) {
  s->pol_charge = false;
  /* Report a real main/slave disable failure to the caller, rather than
   * acknowledging pause solely because the requested software flag changed. */
  master = sgm_update_reg(s, SGM_CONTROL, BIT(4), 0);
  if (!ret) ret = master;
 }
 return ret;
}

static bool sgm_pd9_allowed(struct u30_sgm *s)
{
 return battery_present && s->policy_on && s->pd_poll_ms && s->pd_measurements_valid &&
        s->fchg_iin && s->fchg_ichg &&
        s->pol_charge && s->pol_temp != -9999 &&
        s->behaviour == POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO && s->pd_wanted;
}

static bool sgm_pd_can_start(struct u30_sgm *s)
{
 return battery_present && s->policy_on && s->pd_poll_ms && s->pd_measurements_valid &&
        s->fchg_iin && s->fchg_ichg && s->pol_charge &&
        s->pol_temp != -9999 &&
        s->behaviour == POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO &&
        u30pro_pd9_start_eligible(s->pd_ocv, s->pd_ibat, s->pol_ichg,
          s->user_ichg ? s->user_ichg : 1000000, s->fchg_ocv_max);
}

/* Advance at the stock maintenance cadence, never once per notification.
 * Startup: three 500 ms checks. Normal monitoring follows cm-poll-interval;
 * a low-cell/current/VBUS result schedules the second confirmation after 5 s.
 * JEITA/user pause is immediate and remains authoritative. */
static void sgm_pd_check(struct u30_sgm *s)
{
 if (!s->pd_measurements_valid || !s->pol_charge ||
     s->pol_temp == -9999 ||
     s->behaviour != POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO) {
  s->pd_wanted = false;
  s->pd_enable_count = s->pd_disable_count = 0;
  return;
 }
 if (s->pd_wanted) {
  if (s->pd_ovp_ready && s->pd_vbus >= 6500000) s->pd_fast_active = true;
  if (s->pd_fast_active) {
   if (time_before(jiffies, s->pd_next_check)) return;
   if (u30pro_pd9_stop_eligible(s->pd_vbat, s->pd_ibat, s->pd_vbus))
    s->pd_disable_count++;
   else s->pd_disable_count = 0;
   s->pd_next_check = jiffies + msecs_to_jiffies(s->pd_disable_count ? 5000 : s->pd_poll_ms);
   if (s->pd_disable_count >= 2) {
    s->pd_wanted = false;
    s->pd_enable_count = s->pd_disable_count = 0;
   }
  }
 } else if (sgm_pd_can_start(s)) {
  if (++s->pd_enable_count >= 3) {
   s->pd_wanted = true;
   s->pd_next_check = jiffies + msecs_to_jiffies(s->pd_poll_ms);
  }
 } else s->pd_enable_count = 0;
 if (!s->pd_wanted && s->pd_vbus < 6500000) s->pd_fast_active = false;
}

/* Process context only, outside the charger mutex: TCPM can synchronously
 * call back into this charger's OVP preparation before queuing its request. */
static void sgm_request_pd_voltage(struct u30_sgm *s)
{
 struct power_supply *pd;
 struct power_supply *bat;
 union power_supply_propval value, online, voltage, maximum;
 int measured_vbus = -1;

 if (!battery_present || READ_ONCE(s->stopping)) return;
 mutex_lock(&s->lock);
 value.intval = sgm_pd9_allowed(s) ? 9000000 : 5000000;
 if (value.intval == 5000000 && s->pd_ovp_ready) {
  int control = sgm_read(s, SGM_CONTROL);
  if (control >= 0 && !(control & SGM_OTG)) {
   u32 initial = s->user_iin ? min_t(u32, s->user_iin, 1500000) : 1500000;
   if (s->pol_iin && s->pol_iin < initial) initial = s->pol_iin;
   if (initial < 100000) initial = 100000;
   if (!sgm_update_reg(s, 0x00, 0x1f, (initial / 1000 - 100) / 100))
    s->pd_transition = true;
  }
 }
 mutex_unlock(&s->lock);
 pd = power_supply_get_by_name("sprd-tcpm-source-psy-sc27xx-pd");
 if (!pd) return;
 /* EAGAIN means the initial contract/role swap is not settled. Its normal
  * power_supply event will re-run this worker; no negotiation polling. */
 power_supply_set_property(pd, POWER_SUPPLY_PROP_VOLTAGE_MAX, &value);
 bat = power_supply_get_by_name("u30pro-battery");
 if (bat) {
  if (!power_supply_get_property(bat, POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE, &value))
   measured_vbus = value.intval;
  power_supply_put(bat);
 }
 /* Never lower OVP while a 9 V transition/contract is still live. Restore
  * the stock normal threshold only after 5 V is confirmed, or after detach. */
 if (!power_supply_get_property(pd, POWER_SUPPLY_PROP_ONLINE, &online) &&
     (!online.intval ||
      (!power_supply_get_property(pd, POWER_SUPPLY_PROP_VOLTAGE_NOW, &voltage) &&
       !power_supply_get_property(pd, POWER_SUPPLY_PROP_VOLTAGE_MAX, &maximum) &&
       voltage.intval <= 5500000 && maximum.intval <= 6000000))) {
  mutex_lock(&s->lock);
  if (s->pd_ovp_touched && measured_vbus >= 0 && measured_vbus <= 6500000 &&
      !sgm_update_reg(s, 0x06, 0xc0, s->pd_saved_ovp)) {
   int readback = sgm_read(s, 0x06);
   if (readback >= 0 && (readback & 0xc0) == s->pd_saved_ovp)
    s->pd_ovp_touched = s->pd_ovp_ready = s->pd_transition = false;
  }
  mutex_unlock(&s->lock);
 }
 power_supply_put(pd);
}

/* PPS requires a request within 10 seconds even at unchanged voltage. Reuse
 * the already-required 5 s IC watchdog worker; ordinary PD/BC1.2 has no
 * keepalive. A normal source event must never create a request/event loop. */
static void sgm_pd_keepalive(struct u30_sgm *s)
{
 struct power_supply *pd;
 union power_supply_propval online, voltage;
 bool allow;

 if (!battery_present || READ_ONCE(s->stopping)) return;
 sgm_request_pd_voltage(s);
 mutex_lock(&s->lock);
 allow = sgm_pd9_allowed(s) && s->pd_ovp_ready;
 mutex_unlock(&s->lock);
 if (!allow) return;
 pd = power_supply_get_by_name("sprd-tcpm-source-psy-sc27xx-pd");
 if (!pd) return;
 if (!power_supply_get_property(pd, POWER_SUPPLY_PROP_ONLINE, &online) &&
     online.intval == 2 &&
     !power_supply_get_property(pd, POWER_SUPPLY_PROP_VOLTAGE_NOW, &voltage) &&
     voltage.intval == 9000000)
  power_supply_set_property(pd, POWER_SUPPLY_PROP_VOLTAGE_NOW, &voltage);
 power_supply_put(pd);
}

static void sgm_source_work(struct work_struct *work)
{
 struct u30_sgm *s = container_of(work, struct u30_sgm, source_work);

 if (READ_ONCE(s->stopping)) return;
 mutex_lock(&s->lock);
 if (!s->stopping) s->last_error = sgm_apply_policy(s);
 if (sgm_pd_can_start(s) && !s->pd_wanted && s->pd_enable_count < 3)
  mod_delayed_work(system_wq, &s->poll, msecs_to_jiffies(500));
 if (!s->pol_charge || s->behaviour != POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO ||
     !s->pd_measurements_valid) {
  s->pd_wanted = false;
  s->pd_enable_count = s->pd_disable_count = 0;
 }
 mutex_unlock(&s->lock);
 sgm_request_pd_voltage(s);
 power_supply_changed(s->psy);
}

static int sgm_pd_notify(struct notifier_block *nb, unsigned long event, void *data)
{
 struct u30_sgm *s = container_of(nb, struct u30_sgm, pd_nb);
 struct power_supply *psy = data;

 if (event != PSY_EVENT_PROP_CHANGED || !psy || !psy->desc ||
     strcmp(psy->desc->name, "sprd-tcpm-source-psy-sc27xx-pd") ||
     READ_ONCE(s->stopping)) return NOTIFY_DONE;
 schedule_work(&s->source_work);
 return NOTIFY_OK;
}

/* USB PHY uses an atomic notifier. Never do I2C, lock a mutex or run a new
 * charger detection from it; defer policy to normal process context. */
static int sgm_source_notify(struct notifier_block *nb, unsigned long event, void *data)
{
 struct u30_sgm *s = container_of(nb, struct u30_sgm, usb_nb);

 (void)event;
 if (data != s->usb_phy || READ_ONCE(s->stopping)) return NOTIFY_DONE;
 schedule_work(&s->source_work);
 return NOTIFY_OK;
}

static void sgm_unregister_source(void *data)
{
 struct u30_sgm *s = data;

 usb_unregister_notifier(s->usb_phy, &s->usb_nb);
 if (battery_present) power_supply_unreg_notifier(&s->pd_nb);
}

static int sgm_set_property(struct power_supply *psy, enum power_supply_property property,
                            const union power_supply_propval *value)
{
 struct u30_sgm *s = power_supply_get_drvdata(psy);
 int ret = 0;
 mutex_lock(&s->lock);
 switch (property) {
 case POWER_SUPPLY_PROP_VOLTAGE_MAX:
  if (value->intval != 9000000 || !sgm_pd9_allowed(s)) { ret = -EPERM; break; }
  ret = sgm_read(s, SGM_CONTROL);
  if (ret < 0) break;
  if (ret & SGM_OTG) { ret = -EBUSY; break; }
  /* Stock CM_FAST_CHARGE_OVP_ENABLE_CMD: REG06 OVP=10.5 V.
   * Reduce demand before changing the adapter, preserving boost/VINDPM. */
  if (!s->pd_ovp_ready) {
   ret = sgm_read(s, 0x06);
   if (ret < 0) break;
   s->pd_saved_ovp = 0x40; /* stock master's normal 6.5 V OVP */
  }
  {
   u32 initial = s->user_iin ? min_t(u32, s->user_iin, 1500000) : 1500000;
   if (s->pol_iin && s->pol_iin < initial) initial = s->pol_iin;
   if (initial < 100000) initial = 100000;
   ret = sgm_update_reg(s, 0x00, 0x1f, (initial / 1000 - 100) / 100);
  }
  if (!ret) {
   s->pd_ovp_touched = true;
   ret = sgm_update_reg(s, 0x06, 0xc0, 0x80);
  }
  if (!ret) {
   ret = sgm_read(s, 0x06);
   if (ret >= 0) ret = (ret & 0xc0) == 0x80 ? 0 : -EIO;
  }
  if (!ret) s->pd_ovp_ready = s->pd_transition = true;
  mutex_unlock(&s->lock);
  return ret;
 case POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR:
  if (value->intval != POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO &&
      value->intval != POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE) { ret = -EINVAL; break; }
  s->behaviour = value->intval;
  break;
 case POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT:
  if (value->intval < 0 || value->intval > 3200000) { ret = -EINVAL; break; }
  s->user_iin = value->intval;		/* 0 = automatic */
  break;
 case POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT:
  if (value->intval < 0 || value->intval > 3000000) { ret = -EINVAL; break; }
  s->user_ichg = value->intval;		/* 0 = automatic */
  break;
 default: ret = -EINVAL;
 }
 if (!ret) ret = sgm_apply_policy(s);
 s->last_error = ret;
 mutex_unlock(&s->lock);
 if (!ret) schedule_work(&s->source_work);
 return ret;
}

static int sgm_property_is_writeable(struct power_supply *psy, enum power_supply_property property)
{
 return property == POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR ||
        property == POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT ||
        property == POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT;
}

static enum power_supply_property sgm_properties[] = {
 POWER_SUPPLY_PROP_MANUFACTURER, POWER_SUPPLY_PROP_MODEL_NAME,
 POWER_SUPPLY_PROP_ONLINE, POWER_SUPPLY_PROP_STATUS,
 POWER_SUPPLY_PROP_CHARGE_TYPE, POWER_SUPPLY_PROP_USB_TYPE,
 POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT,
 POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT,
 POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE,
 POWER_SUPPLY_PROP_PRECHARGE_CURRENT, POWER_SUPPLY_PROP_CHARGE_TERM_CURRENT,
 POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR,
};

static int sgm_get_property(struct power_supply *psy,
                           enum power_supply_property property,
                           union power_supply_propval *value)
{
 struct u30_sgm *s = power_supply_get_drvdata(psy);
 int reg, ret = 0, control;

 if (property == POWER_SUPPLY_PROP_MANUFACTURER) {
  value->strval = "SG Micro"; return 0;
 }
 if (property == POWER_SUPPLY_PROP_MODEL_NAME) {
  value->strval = "SGM41513"; return 0;
 }
 mutex_lock(&s->lock);
 switch (property) {
 case POWER_SUPPLY_PROP_ONLINE:
 case POWER_SUPPLY_PROP_STATUS:
 case POWER_SUPPLY_PROP_CHARGE_TYPE:
 case POWER_SUPPLY_PROP_USB_TYPE:
  reg = sgm_read(s, SGM_STATUS);
  if (reg < 0) { ret = reg; break; }
  control = sgm_read(s, SGM_CONTROL);
  if (control < 0) { ret = control; break; }
  if (property == POWER_SUPPLY_PROP_ONLINE)
   value->intval = !!(reg & BIT(2)) && !(control & SGM_OTG);
  else if (property == POWER_SUPPLY_PROP_USB_TYPE)
   value->intval = (reg & BIT(2)) && !(control & SGM_OTG) ?
       sgm_usb_type(s) : POWER_SUPPLY_USB_TYPE_UNKNOWN;
  else if (!(reg & BIT(2)) || control & SGM_OTG)
   value->intval = property == POWER_SUPPLY_PROP_STATUS ?
       POWER_SUPPLY_STATUS_NOT_CHARGING : POWER_SUPPLY_CHARGE_TYPE_NONE;
  else if (property == POWER_SUPPLY_PROP_STATUS) {
   static const int status[] = {POWER_SUPPLY_STATUS_NOT_CHARGING,
       POWER_SUPPLY_STATUS_CHARGING, POWER_SUPPLY_STATUS_CHARGING,
       POWER_SUPPLY_STATUS_FULL};
   value->intval = status[(reg >> 3) & 3];
  } else {
   static const int type[] = {POWER_SUPPLY_CHARGE_TYPE_NONE,
       POWER_SUPPLY_CHARGE_TYPE_TRICKLE, POWER_SUPPLY_CHARGE_TYPE_FAST,
       POWER_SUPPLY_CHARGE_TYPE_NONE};
   value->intval = type[(reg >> 3) & 3];
  }
  break;
 case POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT:
  reg = sgm_read(s, 0x00);
  if (reg < 0) ret = reg; else value->intval = sgm41513_iin_ua(reg);
  break;
 case POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT:
  reg = sgm_read(s, 0x02);
  if (reg < 0) ret = reg; else value->intval = sgm41513_ichg_ua(reg);
  break;
 case POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE:
  reg = sgm_read(s, 0x04);
  if (reg < 0) ret = reg; else value->intval = sgm41513_cv_uv(reg);
  break;
 case POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR:
  value->intval = s->behaviour;
  break;
 case POWER_SUPPLY_PROP_PRECHARGE_CURRENT:
 case POWER_SUPPLY_PROP_CHARGE_TERM_CURRENT:
  reg = sgm_read(s, 0x03);
  if (reg < 0) ret = reg;
  else value->intval = sgm41513_small_current_ua(
       property == POWER_SUPPLY_PROP_PRECHARGE_CURRENT ? reg >> 4 : reg);
  break;
 default: ret = -EINVAL; break;
 }
 s->last_error = ret;
 mutex_unlock(&s->lock);
 return ret;
}

static int sgm_vbus_is_enabled(struct regulator_dev *rdev)
{
 struct u30_sgm *s = rdev_get_drvdata(rdev);
 int ret;
 mutex_lock(&s->lock);ret = sgm_read(s, SGM_CONTROL);mutex_unlock(&s->lock);
 return ret < 0 ? ret : !!(ret & SGM_OTG);
}
static int sgm_vbus_enable(struct regulator_dev *rdev)
{
 struct u30_sgm *s = rdev_get_drvdata(rdev);
 int control, status, ret = 0;
 mutex_lock(&s->lock);
 control = sgm_read(s, SGM_CONTROL);
 if (control < 0) { ret = control; goto out; }
 if (control & SGM_OTG) goto out;
 status = sgm_read(s, SGM_VBUS_STATUS);
 if (status < 0) { ret = status; goto out; }
 if (status & BIT(7)) { ret = -EBUSY; goto out; }
 ret = sgm_write_control(s, (control & ~SGM_WD_RESET) | SGM_OTG);
out:
 s->last_error = ret;mutex_unlock(&s->lock);return ret;
}
static int sgm_vbus_disable(struct regulator_dev *rdev)
{
 struct u30_sgm *s = rdev_get_drvdata(rdev);
 int control, ret = 0;
 mutex_lock(&s->lock);
 control = sgm_read(s, SGM_CONTROL);
 if (control < 0) ret = control;
 else if (control & SGM_OTG)
  ret = sgm_write_control(s, control & ~(SGM_OTG | SGM_WD_RESET));
 s->last_error = ret;mutex_unlock(&s->lock);return ret;
}
static int sgm_vbus_voltage_sel(struct regulator_dev *rdev)
{
 struct u30_sgm *s = rdev_get_drvdata(rdev);
 int value;
 mutex_lock(&s->lock);value = sgm_read(s, 0x06);mutex_unlock(&s->lock);
 return value < 0 ? value : (value >> 4) & 3;
}
static const unsigned int sgm_boost_uv[] = {4850000,5000000,5150000,5300000};
static const struct regulator_ops sgm_vbus_ops = {
 .enable = sgm_vbus_enable, .disable = sgm_vbus_disable,
 .is_enabled = sgm_vbus_is_enabled,
 .get_voltage_sel = sgm_vbus_voltage_sel,
 .list_voltage = regulator_list_voltage_table,
};

static void sgm_poll(struct work_struct *work)
{
 struct u30_sgm *s = container_of(to_delayed_work(work), struct u30_sgm, poll);
 int status, timer, control, ret = 0;
 bool changed = false;
 if (READ_ONCE(s->stopping)) return;
 mutex_lock(&s->lock);
 status = sgm_read(s, SGM_STATUS);timer = sgm_read(s, SGM_TIMER);
 if (status < 0 || timer < 0) ret = status < 0 ? status : timer;
 else {
  changed = status != s->last_status;s->last_status = status;
  /* Service an already-armed IC watchdog. Do not change its timeout,
   * charge enable, voltage/current limits, safety timer, or NTC policy. */
  if (timer & GENMASK(5,4)) {
   control = sgm_read(s, SGM_CONTROL);
   ret = control < 0 ? control : sgm_write_control(s, control | SGM_WD_RESET);
   if (!ret) s->watchdog_pings++;
  }
 }
 if (!ret) ret = sgm_apply_policy(s);
 if (!ret) sgm_pd_check(s);
 s->last_error = ret;
 if (ret) s->poll_errors++;
 mutex_unlock(&s->lock);
 if (changed) power_supply_changed(s->psy);
 if (!ret) sgm_pd_keepalive(s);
 if (ret) dev_warn_ratelimited(s->dev, "status/watchdog/charge-path error %d\n", ret);
 if (!READ_ONCE(s->stopping))
  schedule_delayed_work(&s->poll, !s->pd_wanted && s->pd_enable_count > 0 &&
                        s->pd_enable_count < 3 ? msecs_to_jiffies(500) : 5 * HZ);
}
static void sgm_cancel_poll(void *data)
{
 struct u30_sgm *s = data;
 WRITE_ONCE(s->stopping, true);cancel_delayed_work_sync(&s->poll);
 cancel_work_sync(&s->source_work);
}

static ssize_t register_snapshot_show(struct device *dev,
                                     struct device_attribute *attr, char *buf)
{
 static const u8 regs[] = {0,1,2,3,4,5,6,7,8,10,11};
 struct u30_sgm *s = dev_get_drvdata(dev);
 int len = 0, value, i;
 mutex_lock(&s->lock);
 for (i = 0; i < ARRAY_SIZE(regs); i++) {
  value = sgm_read(s, regs[i]);
  if (value < 0) { len = value; break; }
  len += sysfs_emit_at(buf, len, "%02x=%02x\n", regs[i], value);
 }
 mutex_unlock(&s->lock);return len;
}
static ssize_t native_state_show(struct device *dev,
                                struct device_attribute *attr, char *buf)
{
 struct u30_sgm *s = dev_get_drvdata(dev);
 int len;
 mutex_lock(&s->lock);
 len = sysfs_emit(buf, "hw_address=%02x legacy_id_result=%d data_writes=%lu watchdog_pings=%lu poll_errors=%lu last_error=%d "
                  "policy=%d type=%d temp_dC=%d band=%d pd_mA=%d iin_uA=%u ichg_uA=%u cv_uV=%u charge=%d behaviour=%d user_iin=%u user_ichg=%u phy_present=%d phy_type=%d profile=%d battery_id_mV=%d cv_max_uV=%u boot_vreg=%02x\n",
                  s->hw->addr, s->legacy_id_result, s->data_writes,
                  s->watchdog_pings, s->poll_errors, s->last_error,
                  s->policy_on, s->pol_type, s->pol_temp, s->jeita_idx, s->pol_pd_ma,
                  s->pol_iin, s->pol_ichg, s->pol_cv, s->pol_charge, s->behaviour,
                  s->user_iin, s->user_ichg,
                  READ_ONCE(s->usb_phy->chg_state), READ_ONCE(s->usb_phy->chg_type),
                  s->battery_index, s->battery_id_mv, s->cv_max_uv, s->boot_vreg);
 mutex_unlock(&s->lock);return len;
}
static ssize_t slave_register_snapshot_show(struct device *dev,
                                          struct device_attribute *attr, char *buf)
{
 static const u8 regs[] = {0, 1, 5, 8};
 struct u30_sgm *s = dev_get_drvdata(dev);
 unsigned int pd;
 int i, value, len = 0, ret;
 mutex_lock(&s->lock);
 if (!s->slave) { len = sysfs_emit(buf, "not fitted\n"); goto out; }
 for (i = 0; i < ARRAY_SIZE(regs); i++) {
  value = i2c_smbus_read_byte_data(s->slave->hw, regs[i]);
  if (value < 0) { len = value; goto out; }
  len += sysfs_emit_at(buf, len, "%02x=%02x\n", regs[i], value);
 }
 if (s->slave->disable) {
  value = gpiod_get_value_cansleep(s->slave->disable);
  if (value < 0) { len = value; goto out; }
  len += sysfs_emit_at(buf, len, "disable_gpio=%d\n", value);
 } else {
  ret = regmap_read(s->slave->pmic, s->slave->pd_reg, &pd);
  if (ret) { len = ret; goto out; }
  len += sysfs_emit_at(buf, len, "pmic%04x=%04x\n", s->slave->pd_reg, pd);
 }
 len += sysfs_emit_at(buf, len, "last_error=%d\n", s->slave->last_error);
out:
 mutex_unlock(&s->lock);return len;
}
static DEVICE_ATTR(register_snapshot, 0400, register_snapshot_show, NULL);
static DEVICE_ATTR(native_state, 0400, native_state_show, NULL);
static DEVICE_ATTR(slave_register_snapshot, 0400, slave_register_snapshot_show, NULL);
static struct attribute *sgm_attrs[] = {
 &dev_attr_register_snapshot.attr, &dev_attr_native_state.attr,
 &dev_attr_slave_register_snapshot.attr, NULL,
};
ATTRIBUTE_GROUPS(sgm);

static int sgm_probe(struct i2c_client *client)
{
 struct device *dev = &client->dev;
 struct power_supply_config psy_cfg = { };
 struct regulator_config reg_cfg = { };
 struct regulator_init_data *init;
 struct regulator_dev *vbus;
 struct device_node *node;
 struct u30_sgm *s;
 int id, again, ret;

 if (!of_machine_is_compatible("sprd,ums9632") || client->addr != 0x6b ||
     of_alias_get_id(client->adapter->dev.of_node, "i2c") != 6)
  return -ENODEV;
 if (!i2c_check_functionality(client->adapter, I2C_FUNC_SMBUS_BYTE_DATA))
  return -EOPNOTSUPP;
 s = devm_kzalloc(dev, sizeof(*s), GFP_KERNEL);
 if (!s) return -ENOMEM;
 s->dev = dev;mutex_init(&s->lock);INIT_DELAYED_WORK(&s->poll, sgm_poll);
 INIT_WORK(&s->source_work, sgm_source_work);
 s->usb_phy = devm_usb_get_phy(dev, USB_PHY_TYPE_USB2);
 if (IS_ERR(s->usb_phy)) {
  ret = PTR_ERR(s->usb_phy);
  return dev_err_probe(dev, ret == -ENODEV ? -EPROBE_DEFER : ret,
                       "USB2 BC1.2 provider is not ready\n");
 }
 /* Fixed legacy DT ID read is also an observable negative-address control.
  * It does not select the eventual hardware backend or write any data. */
 s->legacy_id_result = i2c_smbus_read_byte_data(client, SGM_ID);
 s->hw = devm_i2c_new_dummy_device(dev, client->adapter, 0x1a);
 if (IS_ERR(s->hw)) return dev_err_probe(dev, PTR_ERR(s->hw), "cannot reserve real SGM address\n");
 id = sgm_read(s, SGM_ID);again = sgm_read(s, SGM_ID);
 if (id < 0 || again < 0) return dev_err_probe(dev, id < 0 ? id : again, "cannot read real SGM ID\n");
 if ((id & 0x7c) || (id & 0x7f) != (again & 0x7f))
  return dev_err_probe(dev, -ENODEV, "unexpected SGM part/revision\n");
 ret = sgm_read(s, SGM_STATUS);if (ret < 0) return ret;s->last_status = ret;
 i2c_set_clientdata(client, s);

 s->psy_desc.name = "u30pro-charger-master";
 s->psy_desc.type = POWER_SUPPLY_TYPE_USB;
 s->psy_desc.usb_types = BIT(POWER_SUPPLY_USB_TYPE_UNKNOWN) |
                       BIT(POWER_SUPPLY_USB_TYPE_SDP) | BIT(POWER_SUPPLY_USB_TYPE_DCP) |
                       BIT(POWER_SUPPLY_USB_TYPE_CDP);
 s->psy_desc.properties = sgm_properties;
 s->psy_desc.num_properties = ARRAY_SIZE(sgm_properties);
 s->psy_desc.get_property = sgm_get_property;
 s->psy_desc.set_property = sgm_set_property;
 s->psy_desc.property_is_writeable = sgm_property_is_writeable;
 s->psy_desc.charge_behaviours = BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO) |
                                 BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE);
 s->behaviour = POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO;
 s->jeita_idx = -1;
 ret = sgm_read(s, 0x04);
 if (ret < 0) return ret;
 s->boot_vreg = ret;
 if (battery_present) {
  ret = sgm_load_tables(s);
  if (ret) return dev_err_probe(dev, ret, "selected stock battery charge profile is invalid\n");
  ret = sgm_slave_prepare(s);
  if (ret) return dev_err_probe(dev, ret, "stock parallel charger isolation failed\n");
  node = of_find_node_by_path("/charger-manager");
  if (node) {
   u32 interval;
   if (of_property_read_bool(node, "sprd,support-fchg") &&
       !of_property_read_u32(node, "cm-poll-interval", &interval) &&
       interval >= 500 && interval <= 3600000)
    s->pd_poll_ms = interval;
   of_node_put(node);
  }
 }
 psy_cfg.drv_data = s;psy_cfg.fwnode = of_fwnode_handle(dev->of_node);
 s->psy = devm_power_supply_register(dev, &s->psy_desc, &psy_cfg);
 if (IS_ERR(s->psy)) return dev_err_probe(dev, PTR_ERR(s->psy), "power_supply registration failed\n");

 node = of_get_child_by_name(dev->of_node, "otg-vbus");
 if (!node) return dev_err_probe(dev, -EINVAL, "missing original OTG regulator child\n");
 s->vbus_desc.name = "u30pro-sgm41513-otg";
 s->vbus_desc.owner = THIS_MODULE;s->vbus_desc.type = REGULATOR_VOLTAGE;
 s->vbus_desc.ops = &sgm_vbus_ops;s->vbus_desc.n_voltages = ARRAY_SIZE(sgm_boost_uv);
 s->vbus_desc.volt_table = sgm_boost_uv;
 init = of_get_regulator_init_data(dev, node, &s->vbus_desc);
 if (!init) { of_node_put(node);return -EINVAL; }
 init->constraints.valid_ops_mask |= REGULATOR_CHANGE_STATUS;
 reg_cfg.dev = dev;reg_cfg.driver_data = s;reg_cfg.of_node = node;reg_cfg.init_data = init;
 vbus = devm_regulator_register(dev, &s->vbus_desc, &reg_cfg);
 of_node_put(node);
 if (IS_ERR(vbus)) return dev_err_probe(dev, PTR_ERR(vbus), "real OTG regulator registration failed\n");
 ret = devm_add_action_or_reset(dev, sgm_cancel_poll, s);
 if (ret) return ret;
 s->usb_nb.notifier_call = sgm_source_notify;
 s->pd_nb.notifier_call = sgm_pd_notify;
 if (battery_present) {
  ret = power_supply_reg_notifier(&s->pd_nb);
  if (ret) return ret;
 }
 ret = usb_register_notifier(s->usb_phy, &s->usb_nb);
 if (ret) {
  if (battery_present) power_supply_unreg_notifier(&s->pd_nb);
  return ret;
 }
 /* LIFO devres: unregister first, cancel both workers before psy/PHY release. */
 ret = devm_add_action_or_reset(dev, sgm_unregister_source, s);
 if (ret) return ret;
 schedule_work(&s->source_work);
 schedule_delayed_work(&s->poll, 5 * HZ);
 dev_info(dev, "native SGM41513 hw=1a id=%02x legacy6b=%d; charge policy %s (boot VREG %02x)\n",
          id, s->legacy_id_result, s->policy_on ? "active" : "OFF (no battery tables)", s->boot_vreg);
 return 0;
}
static void sgm_shutdown(struct i2c_client *client)
{
 struct u30_sgm *s = i2c_get_clientdata(client);
 if (s) sgm_cancel_poll(s);
}
static const struct of_device_id sgm_match[] = {
 { .compatible = "ti,bq2560x_chg" }, { }
};
MODULE_DEVICE_TABLE(of, sgm_match);
static struct i2c_driver sgm_driver = {
 .driver = { .name = "u30pro-sgm41513", .of_match_table = sgm_match,
             .dev_groups = sgm_groups },
 .probe = sgm_probe, .shutdown = sgm_shutdown,
};
module_i2c_driver(sgm_driver);
MODULE_DESCRIPTION("U30 Pro native master SGM41513 power supply and hardware OTG regulator");
MODULE_LICENSE("GPL");
