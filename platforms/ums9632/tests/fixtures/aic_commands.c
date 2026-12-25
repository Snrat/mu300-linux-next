/* What the AIC8800 driver does with a firmware that answers late or not at all, and what it tells about its clients:
 * production functions of rwnx_cmds.c, rwnx_msg_tx.c and rwnx_main.c around a firmware of a few lines. */
#include "aic_kernel.h"
#define AICWF_SDIO_SUPPORT
#define AICWF_RX_REORDER
#define CONFIG_AIC_POWER_RESET
#define CONFIG_COEX
#define CONFIG_RWNX_FULLMAC
#define NX_VIRT_DEV_MAX 4
#define NX_REMOTE_STA_MAX 32
#define NX_NB_TXQ_PER_STA 9
#define RWNX_CMD_MAX_QUEUED 16
#define IPC_E2A_MSG_PARAM_SIZE 256
#define RWNX_CMD_E2AMSG_LEN_MAX (IPC_E2A_MSG_PARAM_SIZE * 4)
#define rwnx_cmd_e2amsg ipc_e2a_msg
#define rwnx_cmd_a2emsg lmac_msg
typedef u16 lmac_msg_id_t; typedef u16 lmac_task_id_t;
enum nl80211_iftype { NL80211_IFTYPE_ADHOC = 1, NL80211_IFTYPE_STATION, NL80211_IFTYPE_AP, NL80211_IFTYPE_AP_VLAN, NL80211_IFTYPE_MONITOR = 6, NL80211_IFTYPE_MESH_POINT, NL80211_IFTYPE_P2P_CLIENT, NL80211_IFTYPE_P2P_GO };
enum { BUS_DOWN_ST, BUS_UP_ST, BUS_HOLD_ST }; enum { TASK_MM, TASK_APM, TASK_SCANU, DRV_TASK_ID = 100 }; enum { AIC_BLUETOOTH, AIC_WIFI, AIC_PWR_OFF = 0, AIC_PWR_ON = 1 };
enum { NL80211_IFTYPE_P2P_DEVICE = 10 }; enum { ARPHRD_ETHER = 1, ARPHRD_IEEE80211_RADIOTAP = 803, IFF_UP = 1 };
enum { MM_RESET_REQ = 1, MM_RESET_CFM, MM_START_REQ, MM_START_CFM, MM_ADD_IF_REQ, MM_ADD_IF_CFM, MM_REMOVE_IF_REQ, MM_REMOVE_IF_CFM, APM_START_REQ, APM_START_CFM, ME_STA_ADD_REQ, ME_STA_ADD_CFM, ME_STA_DEL_REQ, ME_STA_DEL_CFM, MM_GET_STA_INFO_REQ, MM_GET_STA_INFO_CFM, COEX_REQ, COEX_CFM, SCANU_START_REQ, SCANU_START_CFM_ADDTIONAL, SCANU_VENDOR_IE_REQ, SCANU_VENDOR_IE_CFM,
	ME_TRAFFIC_IND_REQ = 900, MM_SET_ARPOFFLOAD_REQ };
enum { MM_STA, MM_IBSS, MM_AP, MM_MESH_POINT, MM_MONITOR }; enum { CO_OK, CO_FAIL, CO_BUSY = 9, CO_OP_IN_PROGRESS };
enum { RWNX_DRV_STATUS_DISCONNECTED, RWNX_DRV_STATUS_DISCONNECTING, RWNX_DRV_STATUS_CONNECTING, RWNX_DRV_STATUS_CONNECTED }; enum { RWNX_DEV_STARTED };
enum { PRODUCT_ID_AIC8801, PRODUCT_ID_AIC8800DC, PRODUCT_ID_AIC8800DW, PRODUCT_ID_AIC8800D80, PRODUCT_ID_AIC8800D80X2 };
struct mac_addr { u8 array[6]; };
struct lmac_msg { u16 id, dest_id, src_id, param_len; u32 param[]; };
struct ipc_e2a_msg { u16 id, param_len; u32 param[IPC_E2A_MSG_PARAM_SIZE]; };
struct mm_start_req { u8 phy_cfg[8]; u32 uapsd_timeout; u16 lp_clk_accuracy; }; struct mm_add_if_req { u8 type; struct mac_addr addr; bool p2p; }; struct mm_add_if_cfm { u8 status, inst_nbr; }; struct mm_remove_if_req { u8 inst_nbr; };
struct apm_start_cfm { u8 status, vif_idx, ch_idx, bcmc_idx; }; struct me_sta_add_cfm { u8 sta_idx, status, pm_state; };
struct mm_get_sta_info_cfm { u32 rate_info, txfailed; u8 rssi; };
struct mac_ssid { u8 length, array[32]; };
#define SCAN_SSID_MAX 3
#define SCAN_CHANNEL_MAX 42
#define P2P_WILDCARD_SSID "DIRECT-"
#define P2P_WILDCARD_SSID_LEN (sizeof(P2P_WILDCARD_SSID) - 1)
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define ieee80211_frequency_to_channel(f) (f)
static const struct mac_addr mac_addr_bcst = { { 255, 255, 255, 255, 255, 255 } };
struct completion { int done; }; static void init_completion(struct completion *c) { c->done = 0; } static void complete(struct completion *c) { c->done++; }
struct workqueue_struct { int x; };
#define queue_work(q, w) schedule_work(w)
struct wakeup_source { int held; };
/* PRODUCTION: command types */
struct aicwf_bus { int state; union { struct aic_sdio_dev *sdio; } bus_priv; };
struct aic_sdio_dev { struct aicwf_bus *bus_if; struct rwnx_hw *rwnx_hw; void *dev; int chipid; struct { int wakeup_reg; } sdio_reg; void *rx_priv; struct rwnx_cmd_mgr cmd_mgr; };
struct net_device { int up, carrier, queues, type, flags; const void *netdev_ops; unsigned char dev_addr[6]; void *priv; }; struct sockaddr { u16 sa_family; char sa_data[14]; }; struct vif_params { int use_4addr; }; struct wireless_dev { int iftype; u8 address[6]; };
struct rx_vector_1 { u8 format_mod, ch_bw, leg_rate; struct { u8 mcs, short_gi, num_extn_ss; } ht; struct { u8 mcs, short_gi, nss; } vht; struct { u8 mcs, gi_type, dcm, nss, ru_size; } he; }; struct hw_vect { struct rx_vector_1 rx_vect1; };
struct rwnx_rx_rate_stats { int size; };
/* PRODUCTION: rwnx_sta_stats */
struct rwnx_txq; struct rwnx_sta { struct list_head list; u16 aid; u8 sta_idx, vif_idx, vlan_idx, ch_idx, mac_addr[6], uapsd_tids, acm; bool valid, qos, ht, vht; int mesh_pm; struct { bool active; } ps; struct { int hw_idx; } key; struct { bool active; } tdls; struct rwnx_sta_stats stats; };
struct ieee80211_channel; struct cfg80211_scan_request { struct wireless_dev *wdev; int n_channels, n_ssids, duration_mandatory; bool no_cck; struct { u8 ssid[32], ssid_len; } ssids[1]; const u8 *ie; size_t ie_len; struct ieee80211_channel *channels[1]; }; struct rwnx_roc_elem { struct wireless_dev *wdev; struct ieee80211_channel *chan; unsigned duration; bool mgmt_roc, on_chan; }; struct mm_remain_on_channel_cfm { u8 op_code, status, chan_ctxt_index; };
struct rwnx_vif { struct list_head list; struct net_device *ndev; struct wireless_dev wdev; struct rwnx_hw *rwnx_hw; u8 vif_index, drv_vif_index, ch_index; bool up, use_4addr, is_p2p_vif; unsigned long drv_flags; atomic_t drv_conn_state;
	struct { unsigned long rx_bytes, tx_bytes, rx_packets, tx_packets; } net_stats; struct { struct work_struct apmprobestaWork; struct workqueue_struct *apmprobesta_wq; } sta_probe;
	union { struct { struct rwnx_sta *ap, *tdls_sta; bool external_auth; } sta; struct { struct list_head sta_list, mpath_list, proxy_list; u8 bcmc_index, generation; u32 flags; void *csa; int next_mesh_pm; bool create_path; struct { int x; } bcn; } ap; struct { struct rwnx_sta *sta_4a; } ap_vlan; }; };
#define RWNX_VIF_TYPE(v) ((v)->wdev.iftype)
struct rwnx_hw { void *dev; struct aic_sdio_dev *sdiodev; struct rwnx_cmd_mgr *cmd_mgr; struct wakeup_source *ws_tx; struct { struct { int x[2]; } cfg; } phy; struct { int uapsd_timeout, lp_clk_ppm; } *mod_params; struct list_head vifs; struct rwnx_vif *vif_table[NX_VIRT_DEV_MAX + NX_REMOTE_STA_MAX]; struct rwnx_sta sta_table[NX_REMOTE_STA_MAX + NX_VIRT_DEV_MAX];
	u8 vif_started; u64 roc_cookie_cnt; u8 monitor_vif, cur_chanctx, apm_vif_idx, sta_mac_addr[6]; bool adding_sta; int is_p2p_alive, is_p2p_connected; struct rwnx_vif *p2p_dev_vif; struct timer_list p2p_alive_timer; atomic_t p2p_alive_timer_count; struct { struct cfg80211_chan_def *chan_def; } chanctx_table[3]; struct { int x; } radar;
	struct cfg80211_scan_request *scan_request; struct rwnx_roc_elem *roc_elem; spinlock_t cb_lock, tx_lock; struct { unsigned long last_tx; } stats; struct work_struct apmStalossWork; };
#define rwnx_ipc_elem_var ipc_elem
struct ipc_elem { int x; }; struct wiphy { struct rwnx_hw *hw; }; struct cfg80211_scan_info { bool aborted; };
struct ieee80211_channel { int center_freq, band, flags, max_reg_power; }; struct cfg80211_chan_def { struct ieee80211_channel *chan; int width; }; struct cfg80211_ap_settings { struct cfg80211_chan_def chandef; };
struct station_del_parameters { const u8 *mac; }; struct station_parameters { u32 sta_flags_set; u16 aid; int local_pm; u8 uapsd_queues; struct { void *ht_capa, *vht_capa; } link_sta_params; };
struct rate_info { u32 flags; u16 legacy; u8 mcs, nss, bw, he_gi, he_dcm, he_ru_alloc; };
struct station_info { u64 filled, rx_bytes, tx_bytes; u32 rx_packets, tx_packets, tx_failed, inactive_time; s8 signal; struct rate_info txrate, rxrate; const u8 *assoc_req_ies; size_t assoc_req_ies_len; };
enum { NL80211_STA_INFO_INACTIVE_TIME = 1, NL80211_STA_INFO_SIGNAL = 7, NL80211_STA_INFO_TX_BITRATE, NL80211_STA_INFO_RX_PACKETS, NL80211_STA_INFO_TX_PACKETS, NL80211_STA_INFO_TX_FAILED = 12, NL80211_STA_INFO_RX_BITRATE = 14, NL80211_STA_INFO_RX_BYTES64 = 23, NL80211_STA_INFO_TX_BYTES64 };
enum { RATE_INFO_FLAGS_MCS = 1, RATE_INFO_FLAGS_VHT_MCS = 2, RATE_INFO_FLAGS_SHORT_GI = 4, RATE_INFO_FLAGS_HE_MCS = 16 }; enum { RATE_INFO_BW_20, RATE_INFO_BW_40, RATE_INFO_BW_80, RATE_INFO_BW_160, RATE_INFO_BW_HE_RU }; enum { PHY_CHNL_BW_20, PHY_CHNL_BW_40, PHY_CHNL_BW_80, PHY_CHNL_BW_160 };
enum { FORMATMOD_NON_HT, FORMATMOD_NON_HT_DUP_OFDM, FORMATMOD_HT_MF, FORMATMOD_HT_GF, FORMATMOD_VHT, FORMATMOD_HE_SU, FORMATMOD_HE_MU, FORMATMOD_HE_ER };
enum { NL80211_STA_FLAG_AUTHORIZED = 1, NL80211_STA_FLAG_SHORT_PREAMBLE, NL80211_STA_FLAG_WME, NL80211_STA_FLAG_MFP, NL80211_STA_FLAG_AUTHENTICATED, NL80211_STA_FLAG_TDLS_PEER, NL80211_STA_FLAG_ASSOCIATED }; enum { NL80211_MESH_POWER_UNKNOWN };
enum { RWNX_TXQ_STOP_CHAN = 1, RWNX_CH_NOT_SET = 0xff, RWNX_INVALID_VIF = 0xff, WLAN_REASON_DEAUTH_LEAVING = 3 };
typedef bool bool_l;
static u16 tx_legrates_lut_rate[] = { 10, 20, 55, 110, 60, 90, 120, 180, 240, 360, 480, 540 }; static struct { int idx; u16 rate; } legrates_lut[16] = { { 0, 10 } };
static const int rwnx_tid2hwq[9], rwnx_hwq2uapsd[5];
#define cpu_to_be16 htons
#define in_softirq() 0
#define in_irq() 0
#define in_atomic() 0
#define mdelay(n) do { } while (0)
#define udelay(n) do { } while (0)
#define sdio_err(...) quiet(__VA_ARGS__)
#define txrx_err(...) quiet(__VA_ARGS__)
#define RWNX_ID2STR(x) ""
#define RWNX_PRINT_CFM_ERR(x) quiet("")
#define netdev_warn(d, ...) quiet(__VA_ARGS__)
#define netdev_priv(d) ((d)->priv)
#define wiphy_priv(w) ((w)->hw)
#define wiphy_err(...) quiet("")
static struct aicwf_bus bus; static void *dev_get_drvdata(void *d) { (void)d; return &bus; }
static bool test_bit(int n, unsigned long *p) { return *p >> n & 1; } static void set_bit(int n, unsigned long *p) { *p |= 1UL << n; } static void clear_bit(int n, unsigned long *p) { *p &= ~(1UL << n); }
static void netif_carrier_off(struct net_device *d) { d->carrier = 0; } static void netif_carrier_on(struct net_device *d) { d->carrier = 1; } static int netif_carrier_ok(struct net_device *d) { return d->carrier; }
static void netif_tx_stop_all_queues(struct net_device *d) { d->queues = 0; } static void netif_tx_start_all_queues(struct net_device *d) { d->queues = 1; } static void netif_start_queue(struct net_device *d) { d->queues = 1; }
static void rwnx_wakeup_lock(struct wakeup_source *w) { w->held++; } static void rwnx_wakeup_unlock(struct wakeup_source *w) { w->held--; }
static int slept; static void msleep(int n) { (void)n; if (++slept > 2000) DIE("waits for ever"); }
static bool testmode_off; static int testmode, scanning; static char country_code[4]; static bool fdrv_sdio_ready = true;

/* ---- the firmware and the chip's power ---- */
static int sent, silent_after = -1, late, waits, power, irqs, crashes, wqs; static bool fw_wifi_power_on; static struct lmac_msg *mail[64]; static int mails; static void (*while_waiting)(void); static u8 next_vif; static struct apm_start_cfm apm_cfm = { .bcmc_idx = 33 }; static struct me_sta_add_cfm add_cfm;
static struct mm_get_sta_info_cfm info_cfm; static u8 add_status;
static int cmd_mgr_msgind(struct rwnx_cmd_mgr *cmd_mgr, struct rwnx_cmd_e2amsg *msg, msg_cb_fct cb);
static struct rwnx_hw hw; static struct aic_sdio_dev sdio;
static void aicwf_set_cmd_tx(void *dev, struct lmac_msg *msg, uint len) { struct lmac_msg *m; (void)dev; if (!power) DIE("a command for a chip without power"); if (silent_after < 0 || sent < silent_after) { m = malloc(len); memcpy(m, msg, len); if (mails == 64) DIE("mailbox full"); mail[mails++] = m; } sent++; }
static void answer(void)
{
	while (mails) {
		struct lmac_msg *m = mail[0]; struct ipc_e2a_msg e = { .id = m->id + 1 }; const void *c = NULL; struct mm_add_if_cfm add = { add_status, 0 };
		memmove(mail, mail + 1, --mails * sizeof(mail[0]));
		if (m->id == MM_ADD_IF_REQ) { add.inst_nbr = next_vif++; c = &add; e.param_len = sizeof(add); } else if (m->id == APM_START_REQ) { c = &apm_cfm; e.param_len = sizeof(apm_cfm); } else if (m->id == ME_STA_ADD_REQ) { c = &add_cfm; e.param_len = sizeof(add_cfm); } else if (m->id == MM_GET_STA_INFO_REQ) { c = &info_cfm; e.param_len = sizeof(info_cfm); }
		if (c) memcpy(e.param, c, e.param_len);
		free(m); cmd_mgr_msgind(&sdio.cmd_mgr, &e, NULL);
	}
}
static unsigned long wait_for_completion_timeout(struct completion *c, unsigned long t)
{
	void (*f)(void) = while_waiting; (void)t; waits++; if (locks) DIE("waits with a lock held"); while_waiting = NULL; if (f) f();
	if (late) { late = 0; answer(); return 0; }
	answer(); return c->done ? 1 : 0;
}
static int told_to_sleep; static int aicwf_sdio_writeb(struct aic_sdio_dev *s, uint r, u8 v) { (void)s; (void)r; if (!power) DIE("a register of a chip without power"); if (locks) DIE("sleeps with a lock held"); told_to_sleep += v == 2; return 0; }
static int rwnx_exception_event(struct rwnx_cmd_mgr *m) { (void)m; crashes++; return 0; }
static void cmd_dump(const struct rwnx_cmd *c) { (void)c; }
static int aicbsp_set_subsys(int s, int on) { IS(s, AIC_WIFI, "only its own half of the chip"); power = on; fw_wifi_power_on = on; next_vif = 0; return on; }
static void do_fdrv_sdio_recovery(void) { bus.state = BUS_UP_ST; }
static int rwnx_register_hostwake_irq(void *d) { (void)d; if (irqs++) DIE("the interrupt is taken twice"); return 0; } static int rwnx_unregister_hostwake_irq(void *d) { (void)d; if (!irqs--) DIE("the interrupt is given back twice"); return 0; }
static struct workqueue_struct *create_singlethread_workqueue(const char *n) { (void)n; wqs++; return calloc(1, 4); } static void destroy_workqueue(struct workqueue_struct *w) { if (!w) DIE("no such queue"); wqs--; free(w); }

/* PRODUCTION: sending */

#define NOTHING(name, args) static void name args { }
NOTHING(rwnx_txq_vif_init, (struct rwnx_hw *h, struct rwnx_vif *v, u8 s)) NOTHING(rwnx_radar_detection_enable_on_cur_channel, (struct rwnx_hw *h)) NOTHING(rwnx_txq_sta_init, (struct rwnx_hw *h, struct rwnx_sta *s, u8 t)) NOTHING(rwnx_ps_bh_enable, (struct rwnx_hw *h, struct rwnx_sta *s, bool b)) NOTHING(rwnx_update_mesh_power_mode, (struct rwnx_vif *v)) NOTHING(rwnx_chanctx_unlink, (struct rwnx_vif *v)) NOTHING(rwnx_txq_unk_vif_init, (struct rwnx_vif *v))
static int scans_ended, scan_aborted; static void cfg80211_scan_done(struct cfg80211_scan_request *r, struct cfg80211_scan_info *i) { if (!hw.cb_lock.held) DIE("the other side can end or free this scan at the same time"); scans_ended++; scan_aborted = i->aborted; kfree(r); }
NOTHING(cfg80211_disconnected, (struct net_device *d, u16 r, const u8 *i, size_t l, bool b, gfp_t g)) NOTHING(rwnx_set_conn_state, (atomic_t *a, int s)) NOTHING(rwnx_send_filter, (void))
#define rwnx_radar_cancel_cac(r) do { } while (0)
#define rwnx_mu_group_sta_init(...) do { } while (0)
static int rwnx_txq_vif_get_status(struct rwnx_vif *v) { (void)v; return 0; } static void rwnx_chanctx_link(struct rwnx_vif *v, u8 i, struct cfg80211_chan_def *c) { (void)c; v->ch_index = i; }
static int rwnx_send_dbg_mem_mask_write_req(struct rwnx_hw *h, u32 a, u32 m, u32 d) { (void)h; (void)a; (void)m; (void)d; return 0; } static int rwnx_send_config_monitor_req(struct rwnx_hw *h, void *c, void *f) { (void)h; (void)c; (void)f; return 0; } static int cancel_fails; static int rwnx_send_scanu_cancel_req(struct rwnx_hw *h, void *f) { (void)h; (void)f; return cancel_fails; }
static int plain(struct rwnx_hw *h, int id, void *cfm) { void *p = rwnx_msg_zalloc(id, TASK_MM, DRV_TASK_ID, 4); return p ? rwnx_send_msg(h, p, 1, id + 1, cfm) : -ENOMEM; }
static int rwnx_send_coex_req(struct rwnx_hw *h, u8 a, u8 b) { void *p = rwnx_msg_zalloc(COEX_REQ, TASK_MM, DRV_TASK_ID, 4); (void)a; (void)b; return p ? rwnx_send_msg(h, p, 0, 0, NULL) : -ENOMEM; }
static int rwnx_send_sm_disconnect_req(struct rwnx_hw *h, struct rwnx_vif *v, u16 r) { (void)v; (void)r; return plain(h, MM_RESET_REQ, NULL); } static int rwnx_send_me_config_req(struct rwnx_hw *h) { return plain(h, MM_RESET_REQ, NULL); } static int rwnx_send_me_chan_config_req(struct rwnx_hw *h, char *c) { (void)c; return plain(h, MM_RESET_REQ, NULL); }
static int rwnx_send_apm_start_req(struct rwnx_hw *h, struct rwnx_vif *v, struct cfg80211_ap_settings *s, struct apm_start_cfm *c, struct ipc_elem *e) { (void)v; (void)s; (void)e; return plain(h, APM_START_REQ, c); }
static int rwnx_send_me_sta_add(struct rwnx_hw *h, struct station_parameters *p, const u8 *m, u8 i, struct me_sta_add_cfm *c) { (void)p; (void)m; (void)i; return plain(h, ME_STA_ADD_REQ, c); }
static void (*asked)(void); static u8 asked_for; static int rwnx_send_get_sta_info_req(struct rwnx_hw *h, u8 i, struct mm_get_sta_info_cfm *c) { void (*f)(void) = asked; asked = NULL; asked_for = i; if (f) f(); return plain(h, MM_GET_STA_INFO_REQ, c); }
static int rwnx_cfg80211_reinit(struct rwnx_hw *h) { h->cmd_mgr->state = RWNX_CMD_MGR_STATE_INITED; rwnx_send_reset(h); return rwnx_send_reset(h); }
static struct { int n; u8 mac[6]; struct station_info i; } left, came; static int dropped, dropped_vif;
static void cfg80211_del_sta(struct net_device *d, const u8 *m, gfp_t g) { (void)d; (void)g; left.n++; memcpy(left.mac, m, 6); memset(&left.i, 0, sizeof(left.i)); } static void cfg80211_del_sta_sinfo(struct net_device *d, const u8 *m, struct station_info *i, gfp_t g) { cfg80211_del_sta(d, m, g); left.i = *i; } static void cfg80211_new_sta(struct net_device *d, const u8 *m, struct station_info *i, gfp_t g) { (void)d; (void)i; (void)g; came.n++; memcpy(came.mac, m, 6); }
struct aicwf_rx_priv; static void reord_remove_sta(void *r, const u8 *m) { (void)r; (void)m; dropped++; } static void reord_remove_vif(void *r, struct rwnx_vif *v) { (void)r; (void)v; if (v->up) DIE("while frames still come in for it"); dropped_vif++; } NOTHING(rwnx_txq_sta_deinit, (struct rwnx_hw *h, struct rwnx_sta *s))
static void apm_probe_sta_work_process(struct work_struct *w) { (void)w; }
static int sends_dropped, all_sends_dropped; static void aicwf_sdio_drop_tx(struct aic_sdio_dev *s, struct rwnx_vif *v) { (void)s; if (locks) DIE("sleeps with a lock held"); if (v) { if (v->up) DIE("while frames are still sent for it"); sends_dropped++; } else { if (bus.state == BUS_UP_ST || !power) DIE("the send thread is not held up"); all_sends_dropped++; } }
static const int rwnx_netdev_ops, rwnx_netdev_monitor_ops; static void eth_hw_addr_set(struct net_device *d, const void *a) { memcpy(d->dev_addr, a, 6); } static int eth_mac_addr(struct net_device *d, void *a) { memcpy(d->dev_addr, ((struct sockaddr *)a)->sa_data, 6); return 0; } NOTHING(rwnx_txq_offchan_init, (struct rwnx_vif *v)) NOTHING(rwnx_txq_offchan_deinit, (struct rwnx_vif *v))
static int rwnx_send_roc(struct rwnx_hw *h, struct rwnx_vif *v, struct ieee80211_channel *c, unsigned d, void *f) { (void)v; (void)c; (void)d; return plain(h, MM_RESET_REQ, f); }
static int fail_del; static int rwnx_send_me_sta_del(struct rwnx_hw *h, u8 i, bool t) { (void)i; (void)t; return fail_del ? -EIO : plain(h, ME_STA_DEL_REQ, NULL); }
/* PRODUCTION: main */

/* ---- the world ---- */
static struct net_device wlan0 = { .priv = NULL }, wlan1; static struct rwnx_vif v0, v1; static struct wakeup_source ws; static struct wiphy wiphy = { &hw }; static struct { int uapsd_timeout, lp_clk_ppm; } params;
static const u8 A[6] = { 2, 0, 0, 0, 0, 0xa }, B[6] = { 2, 0, 0, 0, 0, 0xb }, C[6] = { 2, 0, 0, 0, 0, 0xc };
static void setup(void)
{
	bus.state = BUS_HOLD_ST; bus.bus_priv.sdio = &sdio; sdio.bus_if = &bus; sdio.rwnx_hw = &hw; sdio.chipid = PRODUCT_ID_AIC8800D80X2; hw.sdiodev = &sdio; hw.cmd_mgr = &sdio.cmd_mgr; hw.ws_tx = &ws; hw.mod_params = (void *)&params; hw.monitor_vif = RWNX_INVALID_VIF; INIT_LIST_HEAD(&hw.vifs);
	INIT_LIST_HEAD(&sdio.cmd_mgr.cmds); sdio.cmd_mgr.state = RWNX_CMD_MGR_STATE_INITED; sdio.cmd_mgr.max_queue_sz = RWNX_CMD_MAX_QUEUED; sdio.cmd_mgr.queue = cmd_mgr_queue; sdio.cmd_mgr.drain = cmd_mgr_drain; sdio.cmd_mgr.print = cmd_mgr_print; sdio.cmd_mgr.cmdWork.func = cmd_mgr_task_process;
	wlan0.priv = &v0; wlan1.priv = &v1; v0.ndev = &wlan0; v1.ndev = &wlan1; v0.rwnx_hw = v1.rwnx_hw = &hw; v0.wdev.iftype = v1.wdev.iftype = NL80211_IFTYPE_AP; INIT_LIST_HEAD(&v0.ap.sta_list); INIT_LIST_HEAD(&v1.ap.sta_list);
}
static void worker(void) { while (sdio.cmd_mgr.cmdWork.pending) { sdio.cmd_mgr.cmdWork.pending = false; cmd_mgr_task_process(&sdio.cmd_mgr.cmdWork); } }
static void on(void) { power = 1; bus.state = BUS_UP_ST; fw_wifi_power_on = true; irqs = 1; }
static void idle(void) { IS(sdio.cmd_mgr.queue_sz, 0, "commands in the queue"); IS(list_empty(&sdio.cmd_mgr.cmds), 1, "nor on its list"); IS(rwnx_check_cmd_array_empty(), 1, "every slot is free"); IS(live, 0, "messages left over"); IS(ws.held, 0, "the wake lock"); IS(locks, 0, "a lock"); }
static void give_up(void) { cmd_mgr_drain(&sdio.cmd_mgr); }

#define CASE(name) static void name(void)
CASE(answered) { on(); IS(rwnx_send_start(&hw), 0, "sent"); IS(sdio.cmd_mgr.state, RWNX_CMD_MGR_STATE_INITED, "alive"); IS(rwnx_send_coex_req(&hw, 0, 0), 0, "without an answer to wait for"); mails = 0; idle(); }
CASE(never_answered) { on(); silent_after = 0; rwnx_send_start(&hw); IS(sdio.cmd_mgr.state, RWNX_CMD_MGR_STATE_CRASHED, "dead"); IS(bus.state, BUS_HOLD_ST, "nothing more goes there"); IS(crashes, 1, "said once"); IS(told_to_sleep, 1, "the chip rests"); idle(); sent = 0; rwnx_send_start(&hw); IS(sent, 0, "not sent"); idle(); }
CASE(answered_at_the_last_moment) { on(); late = 1; rwnx_send_start(&hw); IS(sdio.cmd_mgr.state, RWNX_CMD_MGR_STATE_INITED, "still counts"); IS(crashes, 0, "no crash"); IS(told_to_sleep, 0, "nor put to sleep: the driver takes it for awake"); idle(); }
CASE(given_up_while_somebody_waits) { on(); silent_after = 0; for (int i = 0; i < 3; i++) rwnx_send_remove_if(&hw, i, true); while_waiting = give_up; worker(); IS(sent, 1, "one was sent"); idle(); while_waiting = give_up; rwnx_send_start(&hw); idle(); }
CASE(no_more_commands_for_a_dead_firmware) { on(); silent_after = 0; for (int i = 0; i < 5; i++) rwnx_send_remove_if(&hw, i, true); worker(); IS(sent, 1, "the others stay"); IS(waits, 1, "and nobody waits for each"); IS(sdio.cmd_mgr.queue_sz, 4, "in the queue"); give_up(); idle(); }
CASE(queued_ones_are_sent) { on(); for (int i = 0; i < 5; i++) rwnx_send_remove_if(&hw, i, true); worker(); IS(sent, 5, "all"); idle(); }
CASE(refused)
{
	struct rwnx_cmd *c[RWNX_CMD_ARRAY_SIZE]; int n; on(); for (n = 0; n < RWNX_CMD_ARRAY_SIZE; n++) c[n] = rwnx_cmd_malloc(); IS(rwnx_send_start(&hw) < 0, 1, "no slot"); IS(rwnx_send_remove_if(&hw, 0, true) < 0, 1, "nor for a deferred one"); for (n = 0; n < RWNX_CMD_ARRAY_SIZE; n++) rwnx_cmd_free(c[n]); idle();
	sdio.cmd_mgr.state = RWNX_CMD_MGR_STATE_CRASHED; rwnx_send_start(&hw); rwnx_send_remove_if(&hw, 0, true); idle();
}
static void started(int r, const char *what) { IS(r, 0, what); IS(v0.up, 1, "up"); IS(hw.vif_table[v0.vif_index] == &v0, 1, "known by its number"); IS(irqs, 1, "its interrupt"); IS(power, 1, "power"); }
CASE(starts) { started(rwnx_open(&wlan0), "started"); IS(sent > 3, 1, "with a few commands"); mails = 0; idle(); IS(rwnx_open(&wlan1), 0, "a second one"); IS(hw.vif_started, 2, "both"); mails = 0; rwnx_close(&wlan1); IS(power, 1, "the first one goes on"); rwnx_close(&wlan0); IS(power, 0, "the last one switches off"); IS(irqs, 0, "the interrupt too"); IS(dropped_vif, 2, "no frame waits for them"); IS(sends_dropped, 2, "nor is one still to be sent"); IS(all_sends_dropped, 1, "and the next firmware gets nothing old"); mails = 0; idle(); }
CASE(start_fails)	/* a firmware that falls silent at any of the commands; the next start is clean */
{
	int all; rwnx_open(&wlan0); all = sent; mails = 0; rwnx_close(&wlan0); mails = 0;
	for (int n = 0; n < all; n++) {
		if (n == all - 2) continue;	/* the one that nobody waits for */
		sent = 0; silent_after = n; if (rwnx_open(&wlan0) >= 0) DIE("silent after %d of %d commands, and it says that it has started", n, all);
		IS(power, 0, "power off"); IS(irqs, 0, "interrupt given back"); IS(bus.state, BUS_HOLD_ST, "the bus rests"); IS(v0.up, 0, "not up"); IS(hw.vif_started, 0, "none started"); IS(test_bit(RWNX_DEV_STARTED, &v0.drv_flags), 0, "nor marked so"); mails = 0; idle();
		silent_after = -1; started(rwnx_open(&wlan0), "the next one works"); mails = 0; rwnx_close(&wlan0); mails = 0; idle();
	}
}
CASE(second_interface_fails) { rwnx_open(&wlan0); mails = 0; sent = 0; silent_after = 0; IS(rwnx_open(&wlan1) < 0, 1, "it says so"); IS(power, 1, "the first one is still open, its own close switches off"); IS(v1.up, 0, "not up"); mails = 0; rwnx_close(&wlan0); IS(power, 0, "as here"); idle(); }
CASE(ends_with_a_dead_firmware) { rwnx_open(&wlan0); mails = 0; sent = 0; silent_after = 0; for (int i = 0; i < 4; i++) rwnx_send_remove_if(&hw, i, true); worker(); rwnx_close(&wlan0); IS(power, 0, "off"); IS(irqs, 0, "interrupt"); idle(); }
static struct ieee80211_channel channel; static struct cfg80211_ap_settings settings = { { &channel, 0 } };
CASE(hotspot) { rwnx_open(&wlan0); mails = 0; IS(rwnx_cfg80211_start_ap(&wiphy, &wlan0, &settings), 0, "started"); IS(wlan0.carrier, 1, "on the air"); IS(wqs, 1, "its queue"); destroy_workqueue(v0.sta_probe.apmprobesta_wq); idle(); }
CASE(hotspot_fails)
{
	rwnx_open(&wlan0); mails = 0; apm_cfm.status = CO_BUSY; IS(rwnx_cfg80211_start_ap(&wiphy, &wlan0, &settings), -EINPROGRESS, "refused"); IS(wqs, 0, "its queue is gone"); apm_cfm.status = 0;
	sent = 0; silent_after = 0; IS(rwnx_cfg80211_start_ap(&wiphy, &wlan0, &settings) < 0, 1, "a dead firmware sends nothing"); IS(wlan0.carrier, 0, "not on the air"); IS(wqs, 0, "its queue is gone"); idle();
}
/* as cfg80211 does it: a request that is refused is freed at once, any other one when the driver says that it has ended */
static int scan(struct rwnx_vif *v, const u8 *ie)
{
	struct cfg80211_scan_request *r = kzalloc(sizeof(*r), 0); int e; r->wdev = &v->wdev; r->n_channels = 1; r->channels[0] = &channel; r->ie = ie; r->ie_len = ie ? 4 : 0; if (v == hw.p2p_dev_vif) { r->n_ssids = 1; memcpy(r->ssids[0].ssid, "DIRECT-", r->ssids[0].ssid_len = 7); } e = rwnx_cfg80211_scan(&wiphy, r); if (e) kfree(r); return e;
}
enum { NO_MEMORY, NO_MEMORY_FOR_THE_IE, NO_SLOT, NO_SLOT_FOR_THE_SCAN, REFUSALS };
static void refused_scan(int why)
{
	struct rwnx_cmd *c[RWNX_CMD_ARRAY_SIZE]; int n; bool full = why == NO_SLOT || why == NO_SLOT_FOR_THE_SCAN; rwnx_open(&wlan0); mails = 0;
	if (why <= NO_MEMORY_FOR_THE_IE) fail_alloc = 2 + why;
	for (n = 0; full && n < RWNX_CMD_ARRAY_SIZE; n++) c[n] = rwnx_cmd_malloc();
	IS(scan(&v0, why == NO_SLOT_FOR_THE_SCAN ? NULL : A) < 0, 1, "refused"); for (n = 0; full && n < RWNX_CMD_ARRAY_SIZE; n++) rwnx_cmd_free(c[n]); idle();
}
CASE(scan_refused_and_closed) { for (int why = 0; why < REFUSALS; why++) { refused_scan(why); rwnx_close(&wlan0); IS(scans_ended, 0, "cfg80211 has ended it itself"); mails = 0; idle(); } }
CASE(scan_refused_and_asked_again) { for (int why = 0; why < REFUSALS; why++) { refused_scan(why); IS(scanning, 0, "none runs"); IS(scan(&v0, A), 0, "the next one"); IS(scanning, 1, "runs"); IS(scan(&v0, A), -EBUSY, "one at a time"); rwnx_close(&wlan0); IS(scans_ended, why + 1, "ended with the interface"); IS(scan_aborted, 1, "given up"); IS(scanning, 0, "none runs"); mails = 0; idle(); } }
static void scan_ends(void) { rwnx_rx_scanu_start_cfm(&hw, NULL, NULL); }
CASE(scans) { rwnx_open(&wlan0); mails = 0; for (int n = 1; n < 4; n++) { IS(scan(&v0, A), 0, "started"); scan_ends(); IS(scans_ended, n, "ended"); IS(scan_aborted, 0, "with its results"); IS(scanning, 0, "none runs"); idle(); } rwnx_close(&wlan0); IS(scans_ended, 3, "nothing to give up"); mails = 0; idle(); }
CASE(scan_of_a_dead_firmware)	/* that falls silent at the first or the second command, and stays so */
{
	for (int n = 0; n < 2; n++) {
		rwnx_open(&wlan0); mails = 0; sent = 0; silent_after = n; IS(scan(&v0, A), -EIO, "it says so"); IS(scanning, 0, "none runs"); idle(); waits = 0; IS(scan(&v0, A), -EIO, "again"); IS(waits, 0, "at once"); rwnx_close(&wlan0); IS(scans_ended, 0, "cfg80211 has ended it itself"); mails = 0; idle(); silent_after = -1;
		rwnx_open(&wlan0); mails = 0; IS(scan(&v0, A), 0, "a firmware that is loaded anew scans"); scan_ends(); IS(scans_ended, 1, "to the end"); scans_ended = 0; rwnx_close(&wlan0); mails = 0; idle();
	}
}
CASE(scan_ends_before_the_firmware_dies) { rwnx_open(&wlan0); mails = 0; sent = 0; silent_after = 0; while_waiting = scan_ends; IS(scan(&v0, NULL), 0, "cfg80211 has its results"); IS(scans_ended, 1, "once"); rwnx_close(&wlan0); IS(scans_ended, 1, "only"); mails = 0; idle(); }
CASE(scan_of_the_p2p_device)	/* which gets its interface for it */
{
	rwnx_open(&wlan0); mails = 0; v1.wdev.iftype = NL80211_IFTYPE_P2P_CLIENT; hw.p2p_dev_vif = &v1; add_status = 1; IS(scan(&v1, A), -EIO, "no interface"); IS(v1.up, 0, "not up"); idle(); add_status = 0; IS(scan(&v1, A), 0, "started"); IS(v1.up, 1, "up"); IS(hw.vif_started, 2, "both"); scan_ends(); mails = 0; idle();
	v1.up = false; hw.vif_started--; sent = 0; silent_after = 0; IS(scan(&v1, A), -EIO, "no answer"); IS(v1.up, 0, "not up"); IS(hw.vif_started, 1, "nor counted"); idle();
}
CASE(closed_without_memory_for_the_cancel) { rwnx_open(&wlan0); mails = 0; IS(scan(&v0, A), 0, "started"); cancel_fails = -ENOMEM; IS(rwnx_close(&wlan0), 0, "closed all the same"); IS(hw.vif_started, 0, "none is left"); IS(power, 0, "power off"); IS(scans_ended, 1, "the scan is given up"); mails = 0; idle(); started(rwnx_open(&wlan0), "the next one works"); }
CASE(another_one_closes_during_a_scan) { rwnx_open(&wlan0); rwnx_open(&wlan1); mails = 0; IS(scan(&v0, A), 0, "started"); rwnx_close(&wlan1); IS(scanning, 1, "it still runs: the chip has to stay awake"); IS(scans_ended, 0, "not given up"); scan_ends(); IS(scanning, 0, "now it has ended"); rwnx_close(&wlan0); mails = 0; idle(); }
CASE(p2p_device_stops_during_its_scan) { rwnx_open(&wlan0); mails = 0; v1.wdev.iftype = NL80211_IFTYPE_P2P_DEVICE; hw.p2p_dev_vif = &v1; IS(scan(&v1, A), 0, "started"); rwnx_cfgp2p_stop_p2p_device(&wiphy, &v1.wdev); IS(scans_ended, 1, "given up"); IS(sends_dropped, 1, "nothing is to be sent for it"); IS(hw.vif_started, 1, "gone"); worker(); mails = 0; IS(scan(&v0, A), 0, "the next scan is not kept out"); scan_ends(); rwnx_close(&wlan0); mails = 0; idle(); }
CASE(p2p_device_listens)	/* it gets its interface for this, too */
{
	u64 cookie; rwnx_open(&wlan0); mails = 0; v1.wdev.iftype = NL80211_IFTYPE_P2P_DEVICE; hw.p2p_dev_vif = &v1; IS(rwnx_cfg80211_remain_on_channel_(&wiphy, &v1.wdev, &channel, 100, &cookie, false), 0, "listens"); IS(v1.up, 1, "up"); IS(hw.vif_started, 2, "counted"); kfree(hw.roc_elem); hw.roc_elem = NULL; rwnx_cfgp2p_stop_p2p_device(&wiphy, &v1.wdev); worker(); mails = 0; IS(hw.vif_started, 1, "gone");
	sent = 0; silent_after = 0; IS(rwnx_cfg80211_remain_on_channel_(&wiphy, &v1.wdev, &channel, 100, &cookie, false), -EIO, "a dead firmware gives none"); IS(v1.up, 0, "not up"); IS(hw.vif_started, 1, "nor counted"); IS(hw.vif_table[v0.vif_index] == &v0, 1, "and takes nobody's place"); rwnx_close(&wlan0); IS(power, 0, "off with the last one"); mails = 0; idle();
}
static int address(void) { struct sockaddr a = { 0 }; memcpy(a.sa_data, B, 6); wlan0.flags = IFF_UP; return rwnx_set_mac_address(&wlan0, &a); }
CASE(another_address)	/* taken away and added again: refused, not answered, accepted. The interface stays up for the kernel, whose close comes once. */
{
	for (int n = 0; n < 3; n++) {
		rwnx_open(&wlan0); mails = 0; sent = 0; add_status = n == 0; silent_after = n == 1 ? 0 : -1; IS(address(), n == 2 ? 0 : -EIO, "says so"); IS(!memcmp(wlan0.dev_addr, B, 6) && !memcmp(v0.wdev.address, B, 6), 1, "the kernel and the driver have the same one"); IS(hw.vif_started, 1, "one is open"); add_status = 0; rwnx_close(&wlan0); IS(hw.vif_started, 0, "closed"); IS(power, 0, "off"); mails = 0; silent_after = -1; idle(); started(rwnx_open(&wlan0), "the next one works"); mails = 0; rwnx_close(&wlan0); mails = 0;
	}
}
CASE(another_type_on_a_dead_firmware) { struct vif_params p = { -1 }; rwnx_open(&wlan0); rwnx_open(&wlan1); mails = 0; IS(rwnx_cfg80211_change_iface(&wiphy, &wlan1, NL80211_IFTYPE_STATION, &p), 0, "changed"); IS(hw.vif_table[v1.vif_index] == &v1, 1, "known by its number"); mails = 0; sent = 0; silent_after = 0; IS(rwnx_cfg80211_change_iface(&wiphy, &wlan1, NL80211_IFTYPE_AP, &p), -EIO, "it says so"); IS(hw.vif_table[v0.vif_index] == &v0, 1, "and takes nobody's place"); rwnx_close(&wlan1); rwnx_close(&wlan0); IS(power, 0, "off"); mails = 0; idle(); }
static struct station_parameters how = { .aid = 1 };
static int join(struct rwnx_vif *v, const u8 *mac, u8 idx) { add_cfm.sta_idx = idx; return rwnx_cfg80211_add_station(&wiphy, v->ndev, mac, &how); }
static void go(struct rwnx_vif *v, const u8 *mac) { struct station_del_parameters p = { mac }; rwnx_cfg80211_del_station_compat(&wiphy, v->ndev, &p); }
CASE(client_of_a_dead_firmware) { rwnx_open(&wlan0); mails = 0; sent = 0; silent_after = 0; IS(join(&v0, A, 1) < 0, 1, "not taken"); IS(hw.adding_sta, 0, "done with it"); IS(list_empty(&v0.ap.sta_list), 1, "nor listed"); IS(came.n, 0, "nor announced"); idle(); }
#ifdef COUNTERS
static void counts(struct rwnx_sta *s, unsigned n) { s->stats.rx_bytes = n; s->stats.rx_packets = n / 10; s->stats.tx_bytes = 2 * n; s->stats.tx_packets = n / 5; }
static void says(struct station_info *i, unsigned n, const char *what) { u64 want = BIT(NL80211_STA_INFO_RX_BYTES64) | BIT(NL80211_STA_INFO_TX_BYTES64) | BIT(NL80211_STA_INFO_RX_PACKETS) | BIT(NL80211_STA_INFO_TX_PACKETS); IS(i->filled & want, want, "its counters"); IS(i->rx_bytes, n, what); IS(i->tx_bytes, 2 * n, what); IS(i->rx_packets, n / 10, what); IS(i->tx_packets, n / 5, what); }
static int ask(struct rwnx_vif *v, const u8 *mac, struct station_info *i) { memset(i, 0, sizeof(*i)); return rwnx_cfg80211_get_station(&wiphy, v->ndev, mac, i); }
static int list(struct rwnx_vif *v, int n, u8 *mac, struct station_info *i) { memset(i, 0, sizeof(*i)); return rwnx_cfg80211_dump_station(&wiphy, v->ndev, n, mac, i); }
static void three(void) { rwnx_open(&wlan0); mails = 0; join(&v0, A, 1); join(&v0, B, 2); join(&v0, C, 3); counts(&hw.sta_table[1], 1000); counts(&hw.sta_table[2], 5000); counts(&hw.sta_table[3], 70); v0.net_stats.rx_bytes = v0.net_stats.tx_bytes = 99999; info_cfm.rssi = (u8)-40; }
CASE(each_client_its_own)
{
	struct station_info i; u8 mac[6]; three(); IS(ask(&v0, A, &i), 0, "asked for one"); says(&i, 1000, "the first"); IS(i.signal, -40, "signal"); IS(ask(&v0, B, &i), 0, "another"); says(&i, 5000, "the second");
	for (int n = 0; n < 3; n++) { IS(list(&v0, n, mac, &i), 0, "listed"); IS(mac[5], 0xa + n, "each one"); says(&i, n == 0 ? 1000 : n == 1 ? 5000 : 70, "with its own"); } IS(list(&v0, 3, mac, &i), -ENOENT, "the end of the list");
	memcpy(mac, A, 6); mac[5] = 0x77; IS(ask(&v0, mac, &i), -ENOENT, "nobody"); hw.sta_table[1].valid = false; IS(list(&v0, 0, mac, &i), 0, "one that is leaving"); IS(mac[5], 0xb, "is left out"); idle();
}
CASE(a_rate_that_nobody_knows)	/* does not hide the client, nor those after it */
{
	struct station_info i; u8 mac[6]; three(); hw.sta_table[1].stats.last_rx.rx_vect1.format_mod = 8; IS(list(&v0, 0, mac, &i), 0, "listed"); says(&i, 1000, "with its counters"); IS(i.filled >> NL80211_STA_INFO_RX_BITRATE & 1, 0, "without the rate"); IS(i.filled >> NL80211_STA_INFO_TX_BITRATE & 1, 1, "the other one is there");
	info_cfm.rate_info = 100; IS(list(&v0, 1, mac, &i), 0, "a number outside of the table"); IS(i.filled >> NL80211_STA_INFO_TX_BITRATE & 1, 0, "without the rate"); idle();
}
CASE(client_mode) { struct station_info i; u8 mac[6]; rwnx_open(&wlan0); mails = 0; v0.wdev.iftype = NL80211_IFTYPE_STATION; memset(&v0.sta, 0, sizeof(v0.sta)); IS(list(&v0, 0, mac, &i), -ENOENT, "not connected"); v0.sta.ap = &hw.sta_table[5]; hw.sta_table[5] = (struct rwnx_sta){ .sta_idx = 5, .valid = true }; memcpy(hw.sta_table[5].mac_addr, C, 6); counts(&hw.sta_table[5], 300); IS(list(&v0, 0, mac, &i), 0, "the access point"); IS(mac[5], 0xc, "its address"); says(&i, 300, "its counters"); IS(list(&v0, 1, mac, &i), -ENOENT, "only one"); IS(ask(&v0, C, &i), 0, "asked by address"); idle(); }
static void swapped(void) { go(&v0, A); join(&v0, A, 7); counts(&hw.sta_table[7], 30); join(&v0, B, 1); }
CASE(another_client_got_its_place_meanwhile) { struct station_info i; rwnx_open(&wlan0); mails = 0; join(&v0, A, 1); counts(&hw.sta_table[1], 1000); asked = swapped; IS(ask(&v0, A, &i), 0, "asked"); says(&i, 30, "the one that has this address now"); IS(asked_for, 7, "and the firmware was asked for that one"); idle(); }
CASE(joins_and_leaves)
{
	struct station_info i; three(); go(&v0, B); IS(left.n, 1, "announced"); IS(left.mac[5], 0xb, "the right one"); says(&left.i, 5000, "with what it had"); IS(dropped >= 2, 1, "no frame of it waits, also none that came until the firmware knew"); join(&v0, B, 2); ask(&v0, B, &i); says(&i, 0, "it starts anew");
	go(&v0, NULL); IS(left.n, 4, "everybody"); IS(list_empty(&v0.ap.sta_list), 1, "gone"); idle();
}
CASE(lost_by_the_firmware) { three(); hw.apm_vif_idx = v0.vif_index; v0.wdev.iftype = NL80211_IFTYPE_AP; list_add(&v0.list, &hw.vifs); memcpy(hw.sta_mac_addr, A, 6); apm_staloss_work_process(&hw.apmStalossWork); IS(left.n, 1, "announced"); IS(left.mac[5], 0xa, "the right one"); says(&left.i, 1000, "with what it had"); IS(dropped >= 2, 1, "no frame of it waits"); IS(hw.sta_table[1].valid, 0, "gone"); idle(); }
#endif
#define ONE(n) { #n, n }
static const struct { const char *name; void (*run)(void); } cases[] = { ONE(answered), ONE(never_answered), ONE(answered_at_the_last_moment), ONE(given_up_while_somebody_waits), ONE(no_more_commands_for_a_dead_firmware), ONE(queued_ones_are_sent), ONE(refused), ONE(starts), ONE(start_fails), ONE(second_interface_fails), ONE(ends_with_a_dead_firmware), ONE(hotspot), ONE(hotspot_fails), ONE(scan_refused_and_closed), ONE(scan_refused_and_asked_again), ONE(scans), ONE(scan_of_a_dead_firmware), ONE(scan_ends_before_the_firmware_dies), ONE(scan_of_the_p2p_device), ONE(closed_without_memory_for_the_cancel), ONE(another_one_closes_during_a_scan), ONE(p2p_device_stops_during_its_scan), ONE(p2p_device_listens), ONE(another_address), ONE(another_type_on_a_dead_firmware), ONE(client_of_a_dead_firmware),
#ifdef COUNTERS
	ONE(each_client_its_own), ONE(a_rate_that_nobody_knows), ONE(client_mode), ONE(another_client_got_its_place_meanwhile), ONE(joins_and_leaves), ONE(lost_by_the_firmware),
#endif
};
int main(int c, char **v)
{
	if (c != 2) return 2;
	setup();
	for (unsigned i = 0; i < ARRAY_SIZE(cases); i++) if (!strcmp(cases[i].name, v[1])) { cases[i].run(); return 0; }
	return 2;
}
