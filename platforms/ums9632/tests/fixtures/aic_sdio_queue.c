/* Frames that wait in the AIC8800 driver for a firmware that does not take them any more: the production queue of
 * aicwf_txrxif.c, the entry aicwf_sdio_bus_txdata() and what empties it, aicwf_sdio_drop_tx(). Each frame points to its
 * interface, and an interface that is deleted is freed memory here, as in the kernel. See aic_kernel.h. */
#include "aic_kernel.h"
enum { BUS_DOWN_ST, BUS_UP_ST, BUS_HOLD_ST };
#define SDIO_TXQUEUE_CNT 1
#define sdio_err(...) quiet(__VA_ARGS__)
struct semaphore { int held; };
static void down(struct semaphore *s) { if (locks) DIE("sleeps with a lock held"); if (s->held) DIE("waits for itself"); s->held = 1; } static void up(struct semaphore *s) { if (!s->held) DIE("given back twice"); s->held = 0; }
struct completion { int done; }; static void complete(struct completion *c) { c->done++; }
struct kmem_cache { int out; };
static void *kmem_cache_alloc(struct kmem_cache *c, gfp_t f) { (void)f; c->out++; return calloc(1, 256); } static void kmem_cache_free(struct kmem_cache *c, void *p) { c->out--; free(p); }
#define consume_skb dev_kfree_skb
struct aic_sdio_dev;
struct aicwf_bus { int state; struct completion bustx_trgg; union { struct aic_sdio_dev *sdio; } bus_priv; };
static struct aicwf_bus bus = { .state = BUS_UP_ST }; static void *dev_get_drvdata(void *d) { (void)d; return &bus; } struct device { int x; };
/* PRODUCTION: types */
struct rwnx_hw { struct kmem_cache *sw_txhdr_cache; struct { uint64_t tx_host_id[SDIO_TXQUEUE_CNT][SDIO_TXDESC_CNT]; } sdio_env; };
struct rwnx_vif { struct rwnx_hw *rwnx_hw; };
struct rwnx_sw_txhdr { struct rwnx_vif *rwnx_vif; u32 need_cfm; int headroom; struct { struct { u32 hostid; } host; } desc; }; struct rwnx_txhdr { struct rwnx_sw_txhdr *sw_hdr; };
struct aicwf_tx_priv { atomic_t tx_pktcnt, aggr_count, txctl_wanted; bool cmd_txstate; struct semaphore txctl_sema, cmd_txsema; struct frame_queue txq; spinlock_t txqlock; };
struct aic_sdio_dev { struct aicwf_bus *bus_if; struct rwnx_hw *rwnx_hw; void *dev; struct aicwf_tx_priv *tx_priv; };
static void aicwf_sdio_aggrbuf_reset(struct aicwf_tx_priv *t) { if (!t->txctl_sema.held) DIE("the send thread may be filling it"); t->aggr_count.counter = 0; }
/* PRODUCTION: queue */

static struct kmem_cache cache; static struct rwnx_hw hw = { .sw_txhdr_cache = &cache }; static struct aicwf_tx_priv tx; static struct aic_sdio_dev dev = { .bus_if = &bus, .rwnx_hw = &hw, .tx_priv = &tx }; static int confirms = SDIO_TXDESC_CNT - 2;
static struct rwnx_vif *add(void) { struct rwnx_vif *v = malloc(sizeof(*v)); v->rwnx_hw = &hw; return v; }
static struct sk_buff *frame(struct rwnx_vif *v, int prio, bool confirmed)	/* as rwnx_tx_push() leaves it */
{
	struct sk_buff *s = __dev_alloc_skb(64, 0); struct rwnx_sw_txhdr *h = kmem_cache_alloc(&cache, 0); struct rwnx_txhdr t = { h }; h->rwnx_vif = v; h->headroom = sizeof(t); s->priority = prio; skb_put_data(s, &t, sizeof(t)); skb_put(s, 20);
	if (confirmed) { h->need_cfm = 1; h->desc.host.hostid = 1U << 31 | confirms; hw.sdio_env.tx_host_id[0][confirms++ % SDIO_TXDESC_CNT] = (unsigned long)s; }
	return s;
}
static void queue(struct rwnx_vif *v, int prio, bool confirmed) { IS(aicwf_sdio_bus_txdata((void *)&dev, frame(v, prio, confirmed)), 0, "taken"); }
static void waiting(int n, const char *what) { IS(tx.txq.qcnt, n, what); IS(tx.tx_pktcnt.counter, n, "counted: 0 lets the chip sleep"); IS(cache.out, n, "headers"); IS(skbs, n, "packets"); IS(aicwf_is_framequeue_empty(&tx.txq), !n, "what the send thread sees"); IS(locks, 0, "a lock"); IS(tx.txctl_sema.held, 0, "the send thread's"); }
static int slots(void) { int n = 0; for (int i = 0; i < SDIO_TXDESC_CNT; i++) n += hw.sdio_env.tx_host_id[0][i] != 0; return n; }
int main(void)
{
	struct rwnx_vif *hotspot = add(), *relay = add(); struct sk_buff *s; int n = 0; bus.bus_priv.sdio = &dev; aicwf_frame_queue_init(&tx.txq, 8, 128);
	for (int p = 0; p < 8; p++) { queue(hotspot, p, p & 1); queue(relay, p, false); queue(hotspot, p, false); } waiting(24, "both interfaces"); IS(slots(), 4, "frames that the firmware is to confirm");
	/* one is closed and deleted, the other one goes on */
	tx.cmd_txstate = true; bus.bustx_trgg.done = 0; aicwf_sdio_drop_tx(&dev, hotspot); free(hotspot); waiting(8, "the other one's stay"); IS(bus.bustx_trgg.done, 1, "and go on"); IS(slots(), 0, "nothing points to a packet that is gone"); IS(tx.cmd_txstate, 1, "nor is a command lost");
	for (int p = 7; (s = aicwf_frame_dequeue(&tx.txq)); p--, n++) { struct rwnx_sw_txhdr *h = ((struct rwnx_txhdr *)s->data)->sw_hdr; IS(s->priority, p, "in their order"); IS(h->rwnx_vif == relay, 1, "of an interface that is there"); kmem_cache_free(h->rwnx_vif->rwnx_hw->sw_txhdr_cache, h); dev_kfree_skb(s); tx.tx_pktcnt.counter--; } IS(n, 8, "all of them"); waiting(0, "sent");
	/* the chip is switched off: whatever is left, of an interface that is gone, too */
	queue(relay, 0, true); queue(relay, 5, false); free(relay); bus.state = BUS_HOLD_ST; tx.aggr_count.counter = 3; aicwf_sdio_drop_tx(&dev, NULL); waiting(0, "nothing for the next firmware"); IS(tx.aggr_count.counter, 0, "also what was already packed"); IS(tx.txctl_wanted.counter, 0, "the send thread need not make way any more"); IS(tx.cmd_txstate, 0, "no command either"); IS(slots(), 0, "nor a confirmation");
	relay = add(); bus.state = BUS_UP_ST; queue(relay, 3, false); waiting(1, "and the queue goes on"); aicwf_sdio_drop_tx(&dev, relay); free(relay); waiting(0, "empty"); aicwf_sdio_drop_tx(&dev, NULL); return 0;
}
