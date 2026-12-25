/* The receive path of the AIC8800 driver: production functions of rwnx_rx.c between a firmware that delivers frames and a
 * network stack that notes them. See aic_kernel.h for what ends the program. */
#include "aic_kernel.h"
#define AICWF_RX_REORDER
#define AICWF_SDIO_SUPPORT
#define CONFIG_RX_NETIF_RECV_SKB
#define MAC_ADDR_LEN 6
#define NX_VIRT_DEV_MAX 4
#define NX_REMOTE_STA_MAX 32
#define RWNX_INVALID_STA 0xFF
#define RWNX_INVALID_VIF 0xFF
#define RWNX_AP_ISOLATE 1
#define NL80211_IFTYPE_STATION 2
#define NL80211_IFTYPE_AP 3
#define NL80211_IFTYPE_AP_VLAN 4
#define NL80211_IFTYPE_MESH_POINT 7
#define NL80211_IFTYPE_P2P_CLIENT 8
#define NL80211_IFTYPE_P2P_GO 9
enum { RX_STAT_FORWARD = 1, RX_STAT_DELETE = 4, RX_STAT_LEN_UPDATE = 8, RX_STAT_ETH_LEN_UPDATE = 16, RX_STAT_SPURIOUS = 64, RX_STAT_MONITOR = 128 };
enum { RWNX_RX_HD_DECR_UNENC, RWNX_RX_HD_DECR_WEP, RWNX_RX_HD_DECR_TKIP, RWNX_RX_HD_DECR_CCMP128, RWNX_RX_HD_DECR_WAPI = 7 };
enum { BUS_DOWN_ST, BUS_UP_ST, BUS_HOLD_ST };
struct net_device { int open; char name[8]; };
struct wireless_dev { int iftype; };
struct rwnx_vif { struct net_device *ndev; struct wireless_dev wdev; struct rwnx_hw *rwnx_hw; u8 vif_index; bool up, use_4addr, is_resending;
	struct { unsigned long rx_packets, rx_bytes, rx_dropped, tx_dropped, tx_errors; } net_stats; struct { u32 flags; struct list_head sta_list; } ap; };
#define RWNX_VIF_TYPE(v) ((v)->wdev.iftype)
struct rx_vector_1 { int x; };
struct hw_vect { u32 len; u32 decr_status, ga_frame; struct rx_vector_1 rx_vect1, rx_vect2; };
struct hw_rxhdr { struct hw_vect hwvect;
	u32 flags_is_amsdu:1, flags_is_80211_mpdu:1, flags_is_4addr:1, flags_new_peer:1, flags_user_prio:1, flags_need_reord:1, flags_upload:1, is_monitor_vif:1,
	flags_vif_idx:8, flags_sta_idx:8, flags_dst_idx:8; u32 pattern; };
struct rxdesc_tag { u32 frame_len; };
struct aic_sdio_dev; struct aicwf_bus { int state; }; struct frame_queue { int x; };
#define module_param(...)
/* PRODUCTION: rwnx_sta_stats */
struct rwnx_sta { struct list_head list; u8 sta_idx, vif_idx, vlan_idx, mac_addr[6]; bool valid; struct rwnx_sta_stats stats; };
/* PRODUCTION: defrag_ctrl_info */
struct rwnx_hw { void *dev; struct rwnx_vif *vif_table[NX_VIRT_DEV_MAX]; struct rwnx_sta sta_table[NX_REMOTE_STA_MAX + NX_VIRT_DEV_MAX]; u8 monitor_vif;
	struct { unsigned long last_rx; int amsdus_rx[8]; } stats; spinlock_t cb_lock, tx_lock; struct list_head defrag_list; spinlock_t defrag_lock; };
struct aic_sdio_dev { struct aicwf_bus *bus_if; struct rwnx_hw *rwnx_hw; };
/* PRODUCTION: rx types */
#define txrx_err(...) quiet(__VA_ARGS__)
#define REG_SW_SET_PROFILING(...) do { } while (0)
#define REG_SW_CLEAR_PROFILING(...) do { } while (0)

/* ---- the network stack: notes what arrives ---- */
static struct { struct net_device *dev; unsigned len; u8 mark, last; u8 src[6]; } got[64];
static int ngot;
static u16 eth_type_trans(struct sk_buff *s, struct net_device *d) { if (!d->open) DIE("a frame for an interface that is gone"); s->dev = d; return 0; }
static void netif_receive_skb(struct sk_buff *s)
{
	if (locks > 1) DIE("frames go up with more than the reorder lock held");
	if (ngot < (int)ARRAY_SIZE(got)) { got[ngot].dev = s->dev; got[ngot].len = s->len; got[ngot].mark = s->len > 14 ? s->data[14] : 0; got[ngot].last = s->data[s->len - 1]; memcpy(got[ngot].src, s->data + 6, 6); }
	ngot++; dev_kfree_skb(s);
}
static int relayed;
struct rwnx_txhdr { int x; };
#define RWNX_SWTXHDR_ALIGN_SZ 4
#define NET_XMIT_SUCCESS 0
#define NET_XMIT_DROP 1
static struct sk_buff *skb_copy_expand(const struct sk_buff *s, int h, int t, gfp_t f) { struct sk_buff *n = __dev_alloc_skb(s->len + t, f); (void)h; if (n) skb_put_data(n, s->data, s->len); return n; }
static int dev_queue_xmit(struct sk_buff *s) { relayed++; dev_kfree_skb(s); return NET_XMIT_SUCCESS; }
static void rwnx_rx_vector_convert(struct rwnx_hw *h, struct rx_vector_1 *a, struct rx_vector_1 *b) { (void)h; (void)a; (void)b; }
static int rwnx_rx_rtap_hdrlen(struct rx_vector_1 *v, bool b) { (void)v; (void)b; return 0; }
static int rwnx_rx_monitor(struct rwnx_hw *h, struct rwnx_vif *v, struct sk_buff *s, struct hw_rxhdr *r, u8 l) { (void)h; (void)v; (void)s; (void)r; (void)l; return 0; }
static void rwnx_rx_statistic(struct rwnx_hw *h, struct hw_rxhdr *r, struct rwnx_sta *s) { (void)h; (void)r; (void)s; }
static void rwnx_rx_mgmt_any(struct rwnx_hw *h, struct sk_buff *s, struct hw_rxhdr *r) { (void)h; (void)r; dev_kfree_skb(s); }
#define cfg80211_rx_spurious_frame(...) do { } while (0)
#define cfg80211_rx_unexpected_4addr_frame(...) do { } while (0)
/* PRODUCTION: prototypes */
/* PRODUCTION: functions */

/* ---- the world ---- */
static struct rwnx_hw hw; static struct aicwf_rx_priv rx; static struct aic_sdio_dev sdio; static struct aicwf_bus bus = { BUS_UP_ST };
static struct net_device ap = { 1, "wlan0" }, wan = { 1, "wlan1" }; static struct rwnx_vif vap, vsta; static struct recv_msdu frames[8];
static const u8 A[6] = { 2, 0, 0, 0, 0, 0xa }, B[6] = { 2, 0, 0, 0, 0, 0xb }, OWN[6] = { 2, 0, 0, 0, 0, 1 }, FAR[6] = { 2, 0, 0, 0, 0, 9 };
enum { QOS = 1, REORD = 2, AMSDU = 4, MORE = 8, FROMDS = 16, HTC = 32 };
static struct { u8 sta, dst, vif, enc, frag; } with = { 0, 0xff, 0, RWNX_RX_HD_DECR_CCMP128, 0 };
static struct reord_ctrl_info *record(const u8 *mac) { struct reord_ctrl_info *i; list_for_each_entry(i, &rx.stas_reord_list, list) if (!memcmp(i->mac_addr, mac, 6)) return i; return NULL; }
static int records(void) { int n = 0; struct reord_ctrl_info *i; list_for_each_entry(i, &rx.stas_reord_list, list) n++; return n; }
static int spare(void) { int n = 0; struct recv_msdu *i; list_for_each_entry(i, &rx.rxframes_freequeue, rxframe_list) n++; return n; }
static const int sec[8] = { 0, 4, 8, 8, 0, 0, 0, 18 };
/* one data frame as the firmware hands it over: receive header, 802.11 header, cipher header, LLC/SNAP (first part), body */
static struct sk_buff *frame(const u8 *from, const u8 *to, u16 seq, int what, const void *body, unsigned n)
{
	struct sk_buff *s = __dev_alloc_skb(4096 + n, 0); struct hw_rxhdr *h; u8 *p; unsigned hdr = 24 + (what & QOS ? 2 : 0) + (what & HTC ? 4 : 0);
	h = skb_put(s, sizeof(*h)); memset(h, 0, sizeof(*h)); h->flags_upload = 1; h->flags_need_reord = !!(what & REORD);
	h->flags_vif_idx = with.vif; h->flags_sta_idx = with.sta; h->flags_dst_idx = with.dst; h->hwvect.decr_status = with.enc;
	memset(skb_put(s, 4), 0, 4); p = skb_put(s, hdr + sec[with.enc]); memset(p, 0, hdr + sec[with.enc]);
	p[0] = what & QOS ? 0x88 : 0x08; p[1] = (what & FROMDS ? 2 : 1) | (what & MORE ? 4 : 0) | (what & HTC ? 0x80 : 0) | 0x40;
	memcpy(p + 4, what & FROMDS ? to : OWN, 6); memcpy(p + 10, what & FROMDS ? OWN : from, 6); memcpy(p + 16, what & FROMDS ? from : to, 6);
	p[22] = with.frag | (seq & 15) << 4; p[23] = seq >> 4; if (what & QOS) p[24] = what & AMSDU ? 0x80 : 0;
	if (!with.frag && !(what & AMSDU)) skb_put_data(s, "\xaa\xaa\x03\0\0\0\x08\0", 8);
	skb_put_data(s, body, n);
	return s;
}
static void rx_in(struct sk_buff *s) { rwnx_rxdataind_aicwf(&hw, s, &rx); if (locks) DIE("a lock is still held"); }
static void data(const u8 *from, u16 seq, int what, u8 mark) { u8 b[100]; memset(b, mark, sizeof(b)); rx_in(frame(from, FAR, seq, what, b, sizeof(b))); }
static void setup(void)
{
	unsigned i; static bool was; if (was) DIE("one world for each program"); was = true;
	INIT_LIST_HEAD(&hw.defrag_list); hw.monitor_vif = RWNX_INVALID_VIF; sdio.bus_if = &bus; sdio.rwnx_hw = &hw; rx.sdiodev = &sdio;
	INIT_LIST_HEAD(&rx.rxframes_freequeue); INIT_LIST_HEAD(&rx.stas_reord_list);
	for (i = 0; i < ARRAY_SIZE(frames); i++) { INIT_LIST_HEAD(&frames[i].rxframe_list); list_add(&frames[i].rxframe_list, &rx.rxframes_freequeue); }
	vap = (struct rwnx_vif){ .ndev = &ap, .wdev = { NL80211_IFTYPE_AP }, .rwnx_hw = &hw, .vif_index = 0, .up = true }; vsta = (struct rwnx_vif){ .ndev = &wan, .wdev = { NL80211_IFTYPE_STATION }, .rwnx_hw = &hw, .vif_index = 1, .up = true };
	hw.vif_table[0] = &vap; hw.vif_table[1] = &vsta;
	for (i = 0; i < ARRAY_SIZE(hw.sta_table); i++) hw.sta_table[i].vlan_idx = 0xfe;
	hw.sta_table[0] = (struct rwnx_sta){ .sta_idx = 0, .valid = true }; memcpy(hw.sta_table[0].mac_addr, A, 6);
	hw.sta_table[1] = (struct rwnx_sta){ .sta_idx = 1, .valid = true }; memcpy(hw.sta_table[1].mac_addr, B, 6);
	hw.sta_table[2] = (struct rwnx_sta){ .sta_idx = 2, .vif_idx = 1, .vlan_idx = 1, .valid = true }; memcpy(hw.sta_table[2].mac_addr, OWN, 6);
}
/* the client leaves, as every place in the driver does it; the first form is there in the old driver, too */
static void leave_A(void) { struct reord_ctrl_info *i = record(A); if (i) reord_deinit_sta(&rx, i); }
static void end(void) { struct reord_ctrl_info *i; while (!list_empty(&rx.stas_reord_list)) { i = list_first_entry(&rx.stas_reord_list, struct reord_ctrl_info, list); reord_deinit_sta(&rx, i); }
	IS(skbs, 0, "packets left over"); IS(spare(), ARRAY_SIZE(frames), "receive slots back"); IS(live, 0, "memory left over"); }
static struct reord_ctrl *tid0(void) { return &record(A)->preorder_ctrl[0]; }


#define CASE(name) static void name(void)
CASE(in_order)
{
	for (int n = 1; n <= 5; n++) data(A, n, QOS | REORD, n);
	IS(ngot, 5, "delivered at once"); for (int n = 0; n < 5; n++) { IS(got[n].mark, n + 1, "in order"); IS(got[n].len, 114, "length"); }
	data(A, 6, 0, 6); IS(ngot, 6, "without QoS"); end();
}
CASE(a_gap)
{
	data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); data(A, 4, QOS | REORD, 4); IS(ngot, 1, "what comes after a gap waits"); IS(tid0()->reord_timer.pending, 1, "for a limited time");
	data(A, 2, QOS | REORD, 2); IS(ngot, 4, "the missing one frees it"); for (int n = 0; n < 4; n++) IS(got[n].mark, n + 1, "in order");
	data(A, 6, QOS | REORD, 6); data(A, 8, QOS | REORD, 8); timer_begin(&tid0()->reord_timer); timer_finish(&tid0()->reord_timer); work_begin(&tid0()->reord_timer_work); work_finish(&tid0()->reord_timer_work);
	IS(ngot, 5, "the time is over: up to the next gap"); IS(tid0()->reord_timer.pending, 1, "which gets its own time");
	data(A, 6, QOS, 9); IS(ngot, 7, "a frame outside the aggregation: everything goes up"); IS(tid0()->reord_timer.pending, 0, "nothing to wait for");
	data(A, 100, QOS | REORD, 1); IS(ngot, 8, "and a new start"); end();
}
CASE(leaves_while_receiving)	/* at every point where the receive thread holds no lock */
{
	for (int at = 0; at < 14; at++) for (int last = 2; last <= 5; last++) for (int what = QOS; what <= (QOS | REORD); what += REORD) {
		ngot = 0; data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); hook = leave_A; hook_after = at; data(A, last, what, 5); hook = NULL; end();
		IS(armed, 0, "a timer is still set for a record that is gone");
	}
}
CASE(leaves_while_the_timer_runs)
{
	data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); timer_begin(&tid0()->reord_timer); leave_A(); IS(in_flight, 0, "the timer's callback goes on with a record that is gone"); end();
}
CASE(leaves_after_the_flush_while_the_timer_runs)
{
	data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); timer_begin(&tid0()->reord_timer); data(A, 3, QOS, 9); leave_A(); IS(in_flight, 0, "the timer's callback goes on with a record that is gone"); end();
}
CASE(leaves_while_the_work_runs)	/* the work sets the timer again */
{
	data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); data(A, 5, QOS | REORD, 5); timer_begin(&tid0()->reord_timer); timer_finish(&tid0()->reord_timer); work_begin(&tid0()->reord_timer_work);
	leave_A(); IS(armed, 0, "a timer is still set for a record that is gone"); end();
}
CASE(two_interfaces)	/* a frame that waited goes up where it came in, not where the latest frame came in */
{
	data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); with.vif = 1; with.sta = 2; data(FAR, 1, QOS | REORD | FROMDS, 7); IS(got[1].dev == &wan, 1, "the client mode's own");
	timer_begin(&tid0()->reord_timer); timer_finish(&tid0()->reord_timer); work_begin(&tid0()->reord_timer_work); work_finish(&tid0()->reord_timer_work);
	IS(ngot, 3, "the time is over"); IS(got[2].dev == &ap, 1, "on the hotspot"); end();
}
CASE(interface_goes)	/* with a frame of a client that nobody has on a list any more */
{
	data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); with.vif = 1; with.sta = 2; data(FAR, 1, QOS | REORD | FROMDS, 7); IS(records(), 2, "one record for each");
	vap.up = false; reord_remove_vif(&rx, &vap); ap.open = 0; IS(records(), 1, "only the other interface's stays"); IS(armed, 0, "a timer is still set for an interface that is gone");
	data(FAR, 2, QOS | REORD | FROMDS, 8); IS(ngot, 3, "which goes on"); with.vif = 0; with.sta = 0; data(A, 9, QOS | REORD, 1); IS(records(), 1, "no new record for one that is down"); end();
}
CASE(nothing_is_lost)	/* no slot, no memory, twice the same */
{
	data(A, 1, QOS | REORD, 1); for (int n = 3; n < 23; n += 2) data(A, n, QOS | REORD, n); IS(spare(), 0, "all slots wait"); data(A, 2, QOS | REORD, 2); leave_A(); IS(spare(), 8, "back");
	data(A, 1, QOS | REORD, 1); data(A, 3, QOS | REORD, 3); data(A, 3, QOS | REORD, 3); IS(spare(), 7, "the same frame again"); leave_A();
	for (int n = 0; n < 12; n++) { fail_alloc = 2; data(A, 1, QOS | REORD, 1); fail_alloc = 0; IS(records(), 0, "no memory for a record"); IS(spare(), 8, "but its slot is back"); }
	end();
}
static void part(int n, int more, u16 seq, const char *text, unsigned len) { char b[4096]; memset(b, *text, len); with.frag = n; rx_in(frame(A, FAR, seq, QOS | (more ? MORE : 0), b, len)); with.frag = 0; }
static struct defrag_ctrl_info *parts(void) { return list_empty(&hw.defrag_list) ? NULL : list_first_entry(&hw.defrag_list, struct defrag_ctrl_info, list); }
CASE(fragments)
{
	part(0, 1, 7, "a", 700); part(1, 1, 7, "b", 600); IS(ngot, 0, "not complete"); part(2, 0, 7, "c", 50); IS(ngot, 1, "one frame"); IS(got[0].len, 1364, "of all parts"); IS(got[0].mark, 'a', "its start"); IS(got[0].last, 'c', "its end"); IS(armed, 0, "no timer left");
	part(0, 1, 8, "a", 700); part(2, 0, 8, "c", 50); IS(ngot, 1, "one is missing"); timer_begin(&parts()->defrag_timer); timer_finish(&parts()->defrag_timer); IS(parts() == NULL, 1, "given up"); end();
}
CASE(fragments_and_their_timer)
{
	part(0, 1, 7, "a", 700); timer_begin(&parts()->defrag_timer); part(1, 0, 7, "b", 100); IS(in_flight, 0, "the timer's callback goes on with a record that is gone"); IS(ngot, 1, "the frame was first"); end();
}
CASE(fragments_too_large)
{
	part(0, 1, 7, "a", 900); part(1, 1, 7, "b", 900); part(2, 1, 7, "c", 900); part(2, 0, 7, "c", 900); IS(ngot, 0, "more than fits"); IS(parts() != NULL, 1, "waits for its timer"); timer_begin(&parts()->defrag_timer); timer_finish(&parts()->defrag_timer);
	part(0, 1, 8, "a", 3000); IS(parts() == NULL, 1, "nor a first one"); end();
}
CASE(fragment_shorter_than_its_headers)
{
	struct sk_buff *s; part(0, 1, 7, "a", 100); with.frag = 1; s = frame(A, FAR, 7, QOS, "", 0); s->len -= 12; s->tail -= 12; rx_in(s); with.frag = 0; IS(ngot, 0, "dropped"); IS(parts()->skb->len, 114, "and nothing added"); timer_begin(&parts()->defrag_timer); timer_finish(&parts()->defrag_timer); end();
}
CASE(driver_ends_with_fragments)
{
	part(0, 1, 7, "a", 100); part(0, 1, 8, "a", 100); timer_begin(&parts()->defrag_timer); rwnx_defrag_flush(&hw); IS(in_flight, 0, "a timer's callback goes on with a record that is gone"); IS(armed, 0, "a timer is still set"); end();
}
static unsigned sub(u8 *b, unsigned at, unsigned len, unsigned claim, u8 mark, int pad) { memcpy(b + at, FAR, 6); memcpy(b + at + 6, A, 6); b[at + 12] = claim >> 8; b[at + 13] = claim; memset(b + at + 14, mark, len); if (len >= 8) memcpy(b + at + 14, "\xaa\xaa\x03\0\0\0\x08\0", 8); return at + (pad ? ALIGN(14 + len, 4) : 14 + len); }
CASE(aggregated)
{
	u8 b[2048]; unsigned n;
	n = sub(b, 0, 101, 101, 1, 1); n = sub(b, n, 60, 60, 2, 0); rx_in(frame(A, FAR, 1, QOS | REORD | AMSDU, b, n)); IS(ngot, 2, "two in one"); IS(got[0].len, 107, "the first"); IS(got[1].len, 66, "the second"); IS(got[1].mark, 2, "its content");
	n = sub(b, 0, 101, 101, 3, 0) + 2; memset(b + n - 2, 0, 2); rx_in(frame(A, FAR, 2, QOS | REORD | AMSDU, b, n)); IS(ngot, 3, "the last part with more than its padding: once");
	for (int pad = 1; pad < 3; pad++) { n = sub(b, 0, 99, 99, 3, 0) + pad; memset(b + n - pad, 0, pad); rx_in(frame(A, FAR, 2 + pad, QOS | REORD | AMSDU, b, n)); IS(ngot, 3 + pad, "the last part with less than its padding: once"); IS(got[2 + pad].len, 105, "all of it"); }
	n = sub(b, 0, 40, 0, 4, 1); rx_in(frame(A, FAR, 5, QOS | REORD | AMSDU, b, n)); IS(ngot, 5, "a part that says it is empty");
	n = sub(b, 0, 40, 5, 4, 1); rx_in(frame(A, FAR, 6, QOS | REORD | AMSDU, b, n)); IS(ngot, 5, "or shorter than its own header");
	n = sub(b, 0, 40, 4000, 4, 1); rx_in(frame(A, FAR, 7, QOS | REORD | AMSDU, b, n)); IS(ngot, 5, "or longer than the frame"); end();
}
CASE(aggregated_fragments)	/* which cannot be: from a client that wants to break something */
{
	u8 b[200]; unsigned n = sub(b, 0, 60, 60, 1, 1);
	for (int f = 0; f < 3; f++) { with.frag = f; rx_in(frame(A, FAR, 7, QOS | AMSDU | (f < 2 ? MORE : 0), b, n)); } with.frag = 0; IS(ngot, 0, "dropped"); IS(parts() == NULL, 1, "all of them");
	part(0, 1, 8, "a", 100); with.frag = 1; rx_in(frame(A, FAR, 8, QOS | AMSDU, b, 4)); with.frag = 0; IS(ngot, 0, "also as the last one of others"); timer_begin(&parts()->defrag_timer); timer_finish(&parts()->defrag_timer); end();
}
CASE(numbers_from_the_firmware)	/* outside of the driver's table */
{
	for (int n = 36; n < 256; n++) { with.dst = n; with.sta = n; data(A, 1, QOS, 1); data(A, 1, 0, 1); } IS(ngot, 440, "delivered"); end();
}
CASE(between_two_clients)
{
	with.dst = 1; for (int n = 1; n < 4; n++) { rx_in(frame(A, B, n, 0, "xxxxxxxxxxxxxxxxxxxx", 20)); rx_in(frame(A, B, n, QOS, "xxxxxxxxxxxxxxxxxxxx", 20)); rx_in(frame(A, B, n, QOS | REORD, "xxxxxxxxxxxxxxxxxxxx", 20)); }
	IS(relayed, 9, "sent on"); IS(ngot, 0, "not up"); end();
}
#ifdef COUNTERS
CASE(counted_as_the_interface_does)
{
	static const u8 ways[] = { RWNX_RX_HD_DECR_UNENC, RWNX_RX_HD_DECR_WEP, RWNX_RX_HD_DECR_TKIP, RWNX_RX_HD_DECR_CCMP128, RWNX_RX_HD_DECR_WAPI }; u8 b[2048]; unsigned n; u16 seq = 1;
	for (unsigned w = 0; w < sizeof(ways); w++) for (int what = 0; what < 2; what++) for (int htc = 0; htc < 2; htc++) for (int mode = 0; mode < 2; mode++) {
		struct rwnx_vif *vif = mode ? &vsta : &vap; struct rwnx_sta_stats *st = &hw.sta_table[mode ? 2 : 0].stats; int more = what | (htc ? HTC : 0) | (mode ? FROMDS : 0);
		with.enc = ways[w]; with.vif = mode; with.sta = mode ? 2 : 0; memset(b, 1, sizeof(b)); rx_in(frame(mode ? FAR : A, mode ? OWN : FAR, seq++, more, b, 333));
		IS(st->rx_bytes, vif->net_stats.rx_bytes, "bytes"); IS(st->rx_packets, vif->net_stats.rx_packets, "frames");
		if (what && !mode) { with.frag = 0; rx_in(frame(A, FAR, seq, more | MORE, b, 300)); with.frag = 1; rx_in(frame(A, FAR, seq, more | MORE, b, 200)); with.frag = 2; rx_in(frame(A, FAR, seq++, more, b, 77)); with.frag = 0; IS(st->rx_bytes, vif->net_stats.rx_bytes, "bytes in fragments"); IS(st->rx_packets, vif->net_stats.rx_packets, "one frame in fragments"); }
		if (what) { n = sub(b, 0, 101, 101, 1, 1); n = sub(b, n, 60, 60, 2, 1); rx_in(frame(mode ? FAR : A, mode ? OWN : FAR, seq++, more | AMSDU, b, n)); IS(st->rx_bytes, vif->net_stats.rx_bytes, "bytes in an aggregate"); IS(st->rx_packets, vif->net_stats.rx_packets, "frames in an aggregate"); }
	}
	IS(hw.sta_table[1].stats.rx_bytes, 0, "nothing for the other client"); end();
}
CASE(counted_for_the_right_one)
{
	with.dst = 1; rx_in(frame(A, B, 1, QOS, "xxxxxxxxxxxxxxxxxxxx", 20)); IS(hw.sta_table[0].stats.rx_bytes, 34, "also what goes on to another client only"); with.dst = 0xff;
	rx_in(frame(B, FAR, 1, QOS, "xxxxxxxxxxxxxxxxxxxx", 20)); IS(hw.sta_table[0].stats.rx_bytes, 34, "not a frame with another address"); IS(hw.sta_table[1].stats.rx_bytes, 0, "nor by the address alone");
	hw.sta_table[0].valid = false; data(A, 2, QOS, 1); hw.sta_table[0].valid = true; with.vif = 1; data(A, 3, QOS, 1); with.vif = 0; for (int n = 36; n < 256; n++) { with.sta = n; data(A, 4, QOS, 1); } IS(hw.sta_table[0].stats.rx_bytes, 34, "nor one that left, on another interface or with a number that nobody has"); end();
}
#endif
#define ONE(n) { #n, n }
static const struct { const char *name; void (*run)(void); } cases[] = { ONE(in_order), ONE(a_gap), ONE(leaves_while_receiving), ONE(leaves_while_the_timer_runs), ONE(leaves_after_the_flush_while_the_timer_runs), ONE(leaves_while_the_work_runs),
	ONE(two_interfaces), ONE(interface_goes), ONE(nothing_is_lost), ONE(fragments), ONE(fragments_and_their_timer), ONE(fragments_too_large), ONE(fragment_shorter_than_its_headers), ONE(driver_ends_with_fragments), ONE(aggregated), ONE(aggregated_fragments),
	ONE(numbers_from_the_firmware), ONE(between_two_clients),
#ifdef COUNTERS
	ONE(counted_as_the_interface_does), ONE(counted_for_the_right_one),
#endif
};

int main(int c, char **v)
{
	if (c != 2) return 2;
	setup();
	for (unsigned i = 0; i < ARRAY_SIZE(cases); i++) if (!strcmp(cases[i].name, v[1])) { cases[i].run(); return 0; }
	return 2;
}
