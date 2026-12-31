/* Loading the AIC8800's firmware, and its power: production functions of aic_bsp_driver.c and aicsdio.c. */
#include "aic_kernel.h"
#define AICWF_SDIO_SUPPORT
#define CONFIG_AIC_POWER_RESET
#define CONFIG_POWER_ZTE
#define rwnx_cmd_e2amsg ipc_e2a_msg
#define rwnx_cmd_a2emsg lmac_msg
#define RWNX_CMD_E2AMSG_LEN_MAX 1024
#define RWNX_80211_CMD_TIMEOUT_MS 2000
#define CMDS 16
typedef u16 lmac_msg_id_t; struct lmac_msg { u16 id, dest_id, src_id, param_len; u32 param[]; }; struct ipc_e2a_msg { u16 id, param_len; u32 param[256]; };
enum { AIC_BLUETOOTH, AIC_WIFI, AIC_PWR_OFF = 0, AIC_PWR_ON = 1 };
struct completion { int done; }; static void init_completion(struct completion *c) { c->done = 0; } static void complete(struct completion *c) { c->done++; }
struct workqueue_struct { int x; }; struct sdio_func { void *irq_handler; }; struct mutex { int held; };
static void mutex_lock(struct mutex *m) { if (m->held++) DIE("taken twice"); } static void mutex_unlock(struct mutex *m) { if (!m->held--) DIE("not held"); }
/* PRODUCTION: command types */
struct aicwf_bus { int state; }; struct aic_sdio_dev { struct aicwf_bus *bus_if; struct sdio_func *func; struct rwnx_cmd_mgr cmd_mgr; };
static struct aicwf_bus bus; static struct sdio_func func = { &func }; static struct aic_sdio_dev sdio = { .bus_if = &bus, .func = &func }, *aicbsp_sdiodev = &sdio;
#define sdio_dbg(...) quiet(__VA_ARGS__)
static void sdio_claim_host(struct sdio_func *f) { (void)f; } static void sdio_release_host(struct sdio_func *f) { (void)f; } static void sdio_release_irq(struct sdio_func *f) { f->irq_handler = NULL; }
static void cmd_dump(const struct rwnx_cmd *c) { (void)c; } static int events; static int bsp_exception_event(struct rwnx_cmd_mgr *m) { (void)m; return events++; }
static int sent, power; static long ends_with = 1; static struct lmac_msg last; static void rwnx_set_cmd_tx(void *d, struct lmac_msg *m, uint n) { (void)d; (void)n; last = *m; sent++; }
static int cmd_mgr_msgind(struct rwnx_cmd_mgr *cmd_mgr, struct rwnx_cmd_e2amsg *msg, msg_cb_fct cb);
static long wait_for_completion_killable_timeout(struct completion *c, unsigned long t) { struct ipc_e2a_msg e = { .id = last.id + 1, .param_len = 4, .param = { 77 } }; (void)t; if (ends_with <= 0) return ends_with; cmd_mgr_msgind(&sdio.cmd_mgr, &e, NULL); return c->done ? ends_with : 0; }
static void rwnx_msg_free(struct lmac_msg *m, const void *p) { (void)p; kfree(m); }
/* PRODUCTION: sending */
static int load(void) { struct lmac_msg *m = kzalloc(sizeof(*m) + 4, GFP_KERNEL); u32 cfm = 0; int r; m->id = 10; r = rwnx_send_msg(&sdio, m->param, 1, 11, &cfm); if (!r && bus.state == BUS_UP_ST) IS(cfm, 77, "the answer"); return r; }
static struct mutex aicbsp_power_lock; static bool aicbsp_load_fw_in_fdrv, bsp_sdio_ready = true, fw_bt_power_on, fw_wifi_power_on;
static const char *aicbsp_subsys_name(int s) { return s ? "wifi" : "bt"; } static int aicbsp_platform_power_on(void) { power = 1; return 0; } static void aicbsp_platform_power_off(void) { power = 0; } static int aicbsp_sdio_init(void) { return 0; } static void aic_pwrkey_ctrl(int v) { power = v; }
#define mdelay(n) do { } while (0)
static void do_bsp_sdio_recovery(void) { bus.state = BUS_UP_ST; } static int aicbsp_driver_fw_init(struct aic_sdio_dev *s) { (void)s; for (int i = 0; i < 3; i++) if (load()) return -1; return 0; }
/* PRODUCTION: power */
static struct mutex bt_lock; static bool bt_enabled;
/* PRODUCTION: the rfkill of Bluetooth */
static void none_left(void) { IS(sdio.cmd_mgr.queue_sz, 0, "commands in the queue"); IS(list_empty(&sdio.cmd_mgr.cmds), 1, "nor on its list"); IS(live, 0, "memory left over"); IS(aicbsp_power_lock.held, 0, "the lock"); }
int main(void)
{
	INIT_LIST_HEAD(&sdio.cmd_mgr.cmds); sdio.cmd_mgr.state = RWNX_CMD_MGR_STATE_INITED; sdio.cmd_mgr.max_queue_sz = CMDS; sdio.cmd_mgr.queue = cmd_mgr_queue; sdio.cmd_mgr.sdiodev = &sdio;
	IS(aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON), 1, "on"); IS(fw_wifi_power_on, 1, "marked"); IS(sent, 3, "all of the firmware"); IS(bus.state, BUS_HOLD_ST, "handed over"); none_left(); IS(aicbsp_set_subsys(AIC_WIFI, AIC_PWR_OFF), 0, "off");
	for (int way = 0; way < 2; way++) {
		sent = events = 0; ends_with = way ? 0 : -512; IS(aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON), -1, way ? "no answer" : "killed: a part of the firmware is missing"); IS(sent, 1, "no more of it"); IS(events, way, "said of a silent chip only"); IS(fw_wifi_power_on, 0, "not marked as on"); IS(power, 0, "no power"); IS(bus.state, BUS_HOLD_ST, "and the bus thread leaves it alone"); none_left();
		ends_with = 1; IS(aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON), 1, "the next try"); none_left(); aicbsp_set_subsys(AIC_WIFI, AIC_PWR_OFF);
	}
	/* Bluetooth has the same chip: whoever goes last takes the power, and the next one loads everything again */
	for (int bt_first = 0; bt_first < 2; bt_first++) {
		sent = 0; IS(bt_first ? aic_bt_block(NULL, false) : aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON) - 1, 0, "the first one"); IS(sent, 3, "all of the firmware"); IS(bus.state, BUS_HOLD_ST, "handed over");
		IS(bt_first ? aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON) - 1 : aic_bt_block(NULL, false), 0, "the second one"); IS(sent, 3, "finds it running");
		IS(bt_first ? aic_bt_block(NULL, true) : aicbsp_set_subsys(AIC_WIFI, AIC_PWR_OFF) - 1, 0, "one goes"); IS(power, 1, "and the other keeps the chip");
		IS(bt_first ? aicbsp_set_subsys(AIC_WIFI, AIC_PWR_OFF) : aic_bt_block(NULL, true), 0, "the last one"); IS(power, 0, "takes the power"); IS(fw_bt_power_on + fw_wifi_power_on, 0, "nobody is on");
		IS(aic_bt_block(NULL, true), 0, "blocked again"); IS(power, 0, "nothing happens"); none_left();
	}
	/* a silent chip: Bluetooth is told, stays off, and can try again */
	ends_with = 0; IS(aic_bt_block(NULL, false), -EIO, "no answer"); IS(bt_enabled, 0, "not on"); IS(power, 0, "no power"); ends_with = 1; IS(aic_bt_block(NULL, false), 0, "the next try"); IS(aic_bt_block(NULL, true), 0, "off"); IS(power, 0, "for good"); none_left();
	return 0;
}
