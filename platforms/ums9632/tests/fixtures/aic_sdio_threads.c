/* The AIC8800 driver's send thread, its pipeline's writer and somebody who closes an interface or switches the chip off,
 * each in a thread of its own: production functions of aicwf_sdio.c, aicwf_txrxif.c and aicwf_txpipe.h around a chip that
 * takes 100 us for an aggregate. What one thread alone cannot show: who waits for whom, and for how long. */
#include <errno.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#define DIE(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); _exit(1); } while (0)
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef uint64_t u64; typedef unsigned int uint;
#define BIT(n) (1UL << (n))
#define GFP_KERNEL 0
#define READ_ONCE(x) __atomic_load_n(&(x), __ATOMIC_ACQUIRE)
#define WRITE_ONCE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define min_t(t, a, b) min((t)(a), (t)(b))
#define round_down(x, a) ((x) / (a) * (a))
#define roundup(x, a) (((x) + (a) - 1) / (a) * (a))
#define TXPKT_BLOCKSIZE 512
#define SDIOWIFI_FUNC_BLOCKSIZE 512
#define TAIL_LEN 4
#define TX_ALIGNMENT 4
#define BUFFER_SIZE 1536
#define DATA_FLOW_CTRL_THRESH 2
#define FLOW_CTRL_RETRY_COUNT 50
#define SDIOWIFI_FLOWCTRL_MASK_REG 0x7f
#define SDIO_TXDESC_CNT 64
#define CMD_TX_TIMEOUT 5000
#define CONFIG_SDIO_PWRCTRL
#define SDIO_SLEEP_ST 0
#define SDIO_ACTIVE_ST 1
#define ERR_PTR(e) ((void *)(intptr_t)(e))
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define kmalloc(n, f) malloc(n)
#define kzalloc(n, f) calloc(1, n)
#define kfree(p) free(p)
static int quiet(const char *f, ...) { (void)f; return 0; }
#define printk(...) quiet(__VA_ARGS__)
#define sdio_err(...) quiet(__VA_ARGS__)
#define sdio_dbg(...) quiet(__VA_ARGS__)
#define sdio_info(...) quiet(__VA_ARGS__)
#define txrx_err(...) quiet(__VA_ARGS__)
#define AICWFDBG(...) do { } while (0)
#define dev_err(d, ...) quiet(__VA_ARGS__)
#define dev_err_ratelimited(d, ...) quiet(__VA_ARGS__)
typedef pthread_mutex_t spinlock_t;
#define spin_lock_init(p) pthread_mutex_init(p, NULL)
#define spin_lock_bh(p) pthread_mutex_lock(p)
#define spin_unlock_bh(p) pthread_mutex_unlock(p)
#define spin_lock_irqsave(p, f) do { (f) = 0; pthread_mutex_lock(p); } while (0)
#define spin_unlock_irqrestore(p, f) do { (void)(f); pthread_mutex_unlock(p); } while (0)
typedef struct { pthread_mutex_t lock; pthread_cond_t cond; } wait_queue_head_t;
static void init_waitqueue_head(wait_queue_head_t *q) { pthread_mutex_init(&q->lock, NULL); pthread_cond_init(&q->cond, NULL); }
static void wake_up_all(wait_queue_head_t *q) { pthread_mutex_lock(&q->lock); pthread_cond_broadcast(&q->cond); pthread_mutex_unlock(&q->lock); }
#define waitqueue_active(q) 0
#define wake_up(q) do { } while (0)
#define msecs_to_jiffies(ms) (ms)
#define wait_event_timeout(q, condition, ms) ({ struct timespec ts; long ready; clock_gettime(CLOCK_REALTIME, &ts); ts.tv_sec += (ms) / 1000; pthread_mutex_lock(&(q).lock); \
	while (!(condition)) if (pthread_cond_timedwait(&(q).cond, &(q).lock, &ts) == ETIMEDOUT) break; ready = (condition) ? 1 : 0; pthread_mutex_unlock(&(q).lock); ready; })
#define wait_event_interruptible(q, condition) ({ pthread_mutex_lock(&(q).lock); while (!(condition)) pthread_cond_wait(&(q).cond, &(q).lock); pthread_mutex_unlock(&(q).lock); 0; })
/* as kernel/locking/semaphore.c: up() hands it to the one who has waited longest */
struct waiter { struct waiter *next; bool up; }; struct semaphore { pthread_mutex_t m; pthread_cond_t c; int count; struct waiter *first; };
static void sema_init(struct semaphore *s, int n) { pthread_mutex_init(&s->m, NULL); pthread_cond_init(&s->c, NULL); s->count = n; }
static void down(struct semaphore *s) { pthread_mutex_lock(&s->m); if (s->count > 0) s->count--; else { struct waiter w = { 0 }, **p = &s->first; while (*p) p = &(*p)->next; *p = &w; while (!w.up) pthread_cond_wait(&s->c, &s->m); } pthread_mutex_unlock(&s->m); }
static int down_interruptible(struct semaphore *s) { down(s); return 0; }
static void up(struct semaphore *s) { pthread_mutex_lock(&s->m); if (!s->first) s->count++; else { struct waiter *w = s->first; s->first = w->next; w->up = true; pthread_cond_broadcast(&s->c); } pthread_mutex_unlock(&s->m); }
struct completion { pthread_mutex_t m; pthread_cond_t c; unsigned done; };
static void init_completion(struct completion *x) { pthread_mutex_init(&x->m, NULL); pthread_cond_init(&x->c, NULL); }
static void complete(struct completion *x) { pthread_mutex_lock(&x->m); x->done++; pthread_cond_signal(&x->c); pthread_mutex_unlock(&x->m); }
static int wait_for_completion_interruptible(struct completion *x) { pthread_mutex_lock(&x->m); while (!x->done) pthread_cond_wait(&x->c, &x->m); x->done--; pthread_mutex_unlock(&x->m); return 0; }
struct task_struct { pthread_t id; int (*fn)(void *); void *arg; };
static void *entry(void *a) { struct task_struct *t = a; t->fn(t->arg); return NULL; }
static struct task_struct *kthread_run(int (*fn)(void *), void *arg, const char *n) { struct task_struct *t = calloc(1, sizeof(*t)); (void)n; t->fn = fn; t->arg = arg; pthread_create(&t->id, NULL, entry, t); return t; }
#define kthread_should_stop() false
#define get_task_struct(t) do { } while (0)
#define put_task_struct(t) do { } while (0)
#define kthread_stop(t) do { } while (0)
static u64 ktime_get_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000000000ULL + t.tv_nsec; }
#define udelay(n) usleep(n)
#define msleep(n) usleep((n) * 1000)
typedef atomic_int atomic_t;
#define atomic_read(a) atomic_load(a)
#define atomic_set(a, v) atomic_store(a, v)
#define atomic_inc(a) ((void)atomic_fetch_add(a, 1))
#define atomic_dec(a) ((void)atomic_fetch_sub(a, 1))
static atomic_long st_aggr, st_pkts, st_bounds, st_fc, st_fc_ns, st_fc_err, st_fc_wait;
#define atomic64_inc(a) ((void)atomic_fetch_add(a, 1))
#define atomic64_add(v, a) ((void)atomic_fetch_add(a, v))
struct skb_buff_pool { unsigned int size; u8 *data, *head, *tail, *end; unsigned int len; };
struct sk_buff { struct sk_buff *next, *prev; u8 *data; unsigned len; void *dev; u32 priority; u8 buf[1600]; }; struct sk_buff_head { struct sk_buff *next, *prev; u32 qlen; };
static void skb_queue_head_init(struct sk_buff_head *q) { q->next = q->prev = (void *)q; WRITE_ONCE(q->qlen, 0); }
static void __skb_queue_tail(struct sk_buff_head *q, struct sk_buff *s) { s->prev = q->prev; s->next = (void *)q; q->prev->next = s; q->prev = s; WRITE_ONCE(q->qlen, q->qlen + 1); }
static void __skb_unlink(struct sk_buff *s, struct sk_buff_head *q) { s->prev->next = s->next; s->next->prev = s->prev; WRITE_ONCE(q->qlen, q->qlen - 1); }
static bool skb_queue_empty(struct sk_buff_head *q) { return q->next == (void *)q; } static struct sk_buff *__skb_dequeue(struct sk_buff_head *q) { struct sk_buff *s = q->next; if (skb_queue_empty(q)) return NULL; __skb_unlink(s, q); return s; }
#define skb_queue_walk_safe(q, s, n) for (s = (q)->next, n = s->next; s != (void *)(q); s = n, n = s->next)
static void skb_pull(struct sk_buff *p, unsigned n) { p->data += n; p->len -= n; }
#define consume_skb(p) free(p)
#define kmem_cache_free(c, p) free(p)
struct txdesc_api { struct { u32 hostid; u8 x[20]; } host; };
struct rwnx_hw { void *sw_txhdr_cache, *ws_tx; struct { uint64_t tx_host_id[1][SDIO_TXDESC_CNT]; } sdio_env; }; struct rwnx_vif { struct rwnx_hw *rwnx_hw; };
struct rwnx_sw_txhdr { unsigned headroom; struct txdesc_api desc; struct rwnx_vif *rwnx_vif; u32 need_cfm; }; struct rwnx_txhdr { struct rwnx_sw_txhdr *sw_hdr; };
#define rwnx_wakeup_lock(w) do { } while (0)
#define rwnx_wakeup_unlock(w) do { } while (0)
enum { BUS_DOWN_ST, BUS_UP_ST, BUS_HOLD_ST }; enum { PRODUCT_ID_AIC8801, PRODUCT_ID_AIC8800DC, PRODUCT_ID_AIC8800DW, PRODUCT_ID_AIC8800D80, PRODUCT_ID_AIC8800D80X2 };
struct device; struct aic_sdio_dev; struct aicwf_txpipe; struct aicwf_bus { union { struct aic_sdio_dev *sdio; } bus_priv; int state; struct completion bustx_trgg; };
/* PRODUCTION: types */
struct aicwf_tx_priv { struct aic_sdio_dev *sdiodev; int fw_avail_bufcnt; u8 *cmd_buf; uint cmd_len; bool cmd_txstate, cmd_tx_succ; struct semaphore cmd_txsema, txctl_sema; wait_queue_head_t cmd_txdone_wait;
	atomic_t aggr_count, tx_pktcnt, txctl_wanted; struct frame_queue txq; spinlock_t txqlock; u8 *head, *tail; struct skb_buff_pool *kmal_buf; struct aicwf_txpipe *tx_pipe; void *dev; };
struct aic_sdio_dev { struct aicwf_bus *bus_if; struct aicwf_tx_priv *tx_priv; struct rwnx_hw *rwnx_hw; void *dev; int chipid, state; struct { int flow_ctrl_reg; } sdio_reg; };
static struct aicwf_bus bus; static void *dev_get_drvdata(void *d) { (void)d; return &bus; }
static int tx_aggr_counter = 32; static u8 crc8_ponl_107(u8 *p, int len) { (void)p; (void)len; return 0; } static u8 adjust_str[4];
static int aicwf_sdio_pwr_stctl(struct aic_sdio_dev *s, uint t) { (void)t; return READ_ONCE(s->bus_if->state) == BUS_UP_ST ? 0 : -1; }
static atomic_bool send_thread_ended; static void aic_thread_wait_stop(void) { atomic_store(&send_thread_ended, true); }

/* ---- the chip ---- */
static atomic_int credits = 40; static atomic_long aggregates, commands;
static int aicwf_sdio_readb(struct aic_sdio_dev *s, int r, u8 *v) { (void)s; (void)r; *v = atomic_load(&credits); return 0; }
static int aicwf_sdio_send_pkt(struct aic_sdio_dev *s, u8 *b, uint n) { (void)s; (void)n; if (b[2] == 0x11) atomic_fetch_add(&commands, 1); else { atomic_fetch_add(&aggregates, 1); usleep(100); } return READ_ONCE(s->bus_if->state) == BUS_HOLD_ST ? -EIO : 0; }
void aicwf_sdio_aggrbuf_reset(struct aicwf_tx_priv *tx_priv); int aicwf_sdio_txpkt(struct aic_sdio_dev *sdiodev, struct skb_buff_pool *buf_pool);
/* PRODUCTION: pipe */
/* PRODUCTION: functions */

static struct rwnx_hw hw; static struct rwnx_vif relay = { &hw }, hotspot = { &hw }; static struct aicwf_tx_priv tx; static struct aic_sdio_dev dev = { .bus_if = &bus, .tx_priv = &tx, .rwnx_hw = &hw, .chipid = PRODUCT_ID_AIC8800D80X2, .state = SDIO_ACTIVE_ST };
static void frame(struct rwnx_vif *v) { struct sk_buff *s = calloc(1, sizeof(*s)); struct rwnx_sw_txhdr *h = calloc(1, sizeof(*h)); s->data = s->buf; s->len = 1500 + sizeof(struct rwnx_txhdr); h->headroom = sizeof(struct rwnx_txhdr); h->rwnx_vif = v; ((struct rwnx_txhdr *)s->data)->sw_hdr = h; aicwf_sdio_bus_txdata((void *)&dev, s); }
static atomic_bool traffic; static void *download(void *a) { (void)a; while (atomic_load(&traffic)) if (atomic_read(&tx.tx_pktcnt) < 500) frame(&hotspot); else usleep(50); return NULL; }
static pthread_t loader; static void load(void) { atomic_store(&traffic, true); pthread_create(&loader, NULL, download, NULL); usleep(100000); } static void quiet_again(void) { atomic_store(&traffic, false); pthread_join(loader, NULL); }
static void setup(void)
{
	static struct skb_buff_pool pool; pool.size = 1600 * 32; pool.data = pool.head = pool.tail = malloc(pool.size); pool.end = pool.data + pool.size; bus.bus_priv.sdio = &dev; bus.state = BUS_UP_ST; init_completion(&bus.bustx_trgg);
	tx.sdiodev = &dev; tx.kmal_buf = &pool; tx.head = tx.tail = pool.data; aicwf_frame_queue_init(&tx.txq, 8, 8192); spin_lock_init(&tx.txqlock); sema_init(&tx.txctl_sema, 1); sema_init(&tx.cmd_txsema, 1); tx.tx_pipe = aicwf_txpipe_create(&pool, &dev, aicwf_txpipe_send); kthread_run(sdio_bustx_thread, &bus, "tx");
}
static void too_long(int s) { (void)s; DIE("closing an interface waits for the traffic of another one"); }
static void command(void) { static u8 c[2048]; long was = atomic_load(&commands); c[2] = 0x11; aicwf_sdio_bus_txmsg((void *)&dev, c, 64); for (int n = 0; atomic_load(&commands) == was; n++) { if (n > 1000) DIE("a command does not reach the chip: bus %d, pipeline %d, send thread %s", READ_ONCE(bus.state), aicwf_txpipe_error(tx.tx_pipe), atomic_load(&send_thread_ended) ? "ended" : "runs"); usleep(1000); } }

#define CASE(name) static void name(void)
CASE(closing_beside_a_download)	/* the caller holds the kernel's network lock: everything that configures a network waits for it */
{
	load(); for (int n = 0; n < 20; n++) { u64 t = ktime_get_ns(); for (int i = 0; i < 5; i++) frame(&relay); aicwf_sdio_drop_tx(&dev, &relay); if (ktime_get_ns() - t > 1000000000ULL) too_long(0); usleep(5000); }
	long was = atomic_load(&aggregates); usleep(100000); if (atomic_load(&aggregates) - was < 10) DIE("the download does not go on"); quiet_again(); command();
}
CASE(closing_without_credits)	/* the chip has no buffer free and says so for ever, a command is not on its way */
{
	atomic_store(&credits, 0); for (int n = 0; n < 50; n++) frame(&hotspot); usleep(50000); u64 t = ktime_get_ns(); aicwf_sdio_drop_tx(&dev, &relay); if (ktime_get_ns() - t > 1000000000ULL) too_long(0); if (atomic_read(&tx.tx_pktcnt) != 50) DIE("the other interface has lost frames");
	atomic_store(&credits, 40); for (int n = 0; atomic_read(&tx.tx_pktcnt); n++) { if (n > 1000) DIE("they are not sent any more"); usleep(1000); }
}
CASE(given_up_during_a_download)	/* a command without an answer, at any moment; Wi-Fi off, and on again */
{
	for (int n = 0; n < 25; n++) { load(); usleep(n * 137 % 1000); WRITE_ONCE(bus.state, BUS_HOLD_ST); usleep(2000); quiet_again(); aicwf_sdio_drop_tx(&dev, NULL); if (atomic_read(&tx.tx_pktcnt) || atomic_read(&tx.aggr_count)) DIE("something is left for the next firmware"); usleep(2000); long was = atomic_load(&aggregates); WRITE_ONCE(bus.state, BUS_UP_ST); command(); if (atomic_load(&aggregates) != was) DIE("the next firmware gets old frames"); }
}
static void *buffers_again(void *a) { (void)a; usleep(2000000); atomic_store(&credits, 40); return NULL; }
CASE(a_command_that_finds_no_buffer)	/* for longer than it is tried in one go, and with nothing else to be sent */
{
	pthread_t t; static u8 c[2048]; c[2] = 0x11; atomic_store(&credits, 0); pthread_create(&t, NULL, buffers_again, NULL); aicwf_sdio_bus_txmsg((void *)&dev, c, 64); pthread_join(t, NULL); for (int n = 0; !atomic_load(&commands); n++) { if (n > 1000) DIE("it is forgotten: its firmware would count as dead"); usleep(1000); }
}
#define ONE(n) { #n, n }
static const struct { const char *name; void (*run)(void); } cases[] = { ONE(closing_beside_a_download), ONE(closing_without_credits), ONE(given_up_during_a_download), ONE(a_command_that_finds_no_buffer) };
int main(int c, char **v)
{
	if (c != 2) return 2;
	setup(); signal(SIGALRM, too_long); alarm(8);
	for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) if (!strcmp(cases[i].name, v[1])) { cases[i].run(); _exit(0); }
	return 2;
}
