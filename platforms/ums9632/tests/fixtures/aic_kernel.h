/* What the functions of the AIC8800 driver use of the kernel, for tests on the host: one thread, and "the other CPU" is
 * a hook that runs at a chosen point. Everything that would be an oops or a silent corruption ends the program: a list
 * entry removed twice, a lock taken twice or released unheld, a buffer written past its end, a wait for a timer or a work
 * while a lock is held that it needs. The rest is for AddressSanitizer: freed memory really is freed. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define DIE(...) do { fprintf(stderr, "%s:%d: ", __func__, __LINE__); fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); exit(1); } while (0)
#define IS(got, want, what) do { long long g_ = (long long)(got), w_ = (long long)(want); if (g_ != w_) DIE("%s: %lld, not %lld", what, g_, w_); } while (0)
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef uint64_t u64; typedef int8_t s8;
typedef u8 u8_l; typedef u16 u16_l; typedef u32 u32_l; typedef s8 s8_l; typedef unsigned int uint; typedef unsigned long ulong;
typedef unsigned gfp_t; typedef u16 __le16; typedef u16 __be16;
#define KERNEL_VERSION(a, b, c) (((a) << 16) + ((b) << 8) + (c))
#define LINUX_VERSION_CODE KERNEL_VERSION(6, 18, 0)
#define HIGH_KERNEL_VERSION KERNEL_VERSION(6, 0, 0)
#define BIT(n) (1ULL << (n))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define container_of(p, t, m) ((t *)((char *)(p) - offsetof(t, m)))
#define ALIGN(x, a) (((x) + (a) - 1) / (a) * (a))
#define roundup(x, a) ALIGN(x, a)
#define unlikely(x) (x)
#define __iomem
#define KERN_CRIT ""
#define GFP_ATOMIC 1U
#define GFP_KERNEL 2U
#define ETH_ALEN 6
#define ETH_HLEN 14
#define IS_ERR_OR_NULL(p) (!(p))
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
static inline bool warned(bool x) { return x; }
#define WARN_ON(x) warned(x)
#define WARN(x, ...) warned(x)
#define BUG() DIE("BUG")
static int logged;
static inline int quiet(const char *f, ...) { (void)f; logged++; return 0; }
#define printk(...) quiet(__VA_ARGS__)
#define printk_ratelimited(...) quiet(__VA_ARGS__)
#define dev_err(d, ...) quiet(__VA_ARGS__)
#define netdev_err(d, ...) quiet(__VA_ARGS__)
#define netdev_info(d, ...) quiet(__VA_ARGS__)
#define AICWFDBG(l, ...) quiet(__VA_ARGS__)
#define RWNX_DBG(...) do { } while (0)
#define RWNX_FN_ENTRY_STR ""

/* ---- memory: what is still there at the end is a leak ---- */
static long live;
static int fail_alloc;		/* the n-th allocation from now fails */
static inline void *kzalloc(size_t n, gfp_t f) { (void)f; if (fail_alloc && !--fail_alloc) return NULL; live++; return calloc(1, n); }
static inline void *kmalloc(size_t n, gfp_t f) { void *p = kzalloc(n, f); if (p) memset(p, 0xa5, n); return p; }
static inline void kfree(const void *p) { if (p) { live--; free((void *)p); } }

/* ---- lists ---- */
struct list_head { struct list_head *next, *prev; };
#define LIST_HEAD(n) struct list_head n = { &n, &n }
static inline void INIT_LIST_HEAD(struct list_head *l) { l->next = l->prev = l; }
static inline int list_empty(const struct list_head *l) { return l->next == l; }
static inline void list_add(struct list_head *n, struct list_head *h) { n->next = h->next; n->prev = h; h->next->prev = n; h->next = n; }
static inline void list_add_tail(struct list_head *n, struct list_head *h) { list_add(n, h->prev); }
static inline void list_del(struct list_head *e) { if (!e->next || !e->prev) DIE("a list entry is removed a second time"); e->prev->next = e->next; e->next->prev = e->prev; e->next = e->prev = NULL; }
static inline void list_del_init(struct list_head *e) { list_del(e); INIT_LIST_HEAD(e); }
static inline void list_move(struct list_head *e, struct list_head *h) { list_del(e); list_add(e, h); }
#define list_entry(p, t, m) container_of(p, t, m)
#define list_first_entry(p, t, m) list_entry((p)->next, t, m)
#define list_for_each_entry(p, h, m) for (p = list_entry((h)->next, __typeof__(*p), m); &p->m != (h); p = list_entry(p->m.next, __typeof__(*p), m))
#define list_for_each_entry_safe(p, n, h, m) for (p = list_entry((h)->next, __typeof__(*p), m), n = list_entry(p->m.next, __typeof__(*p), m); &p->m != (h); p = n, n = list_entry(n->m.next, __typeof__(*n), m))

/* ---- locks; hook runs whenever none is held any more, once ---- */
typedef struct { int held; } spinlock_t;
static int locks;
static void (*hook)(void);
static int hook_after;		/* locks to be released before it */
static inline void run_hook(void) { if (hook && !locks && !hook_after--) { void (*f)(void) = hook; hook = NULL; f(); } }
static inline void spin_lock_init(spinlock_t *l) { l->held = 0; }
static inline void spin_lock(spinlock_t *l) { if (l->held) DIE("a lock is taken twice"); l->held = 1; locks++; }
static inline void spin_unlock(spinlock_t *l) { if (!l->held) DIE("a lock is released that is not held"); l->held = 0; locks--; run_hook(); }
#define spin_lock_bh spin_lock
#define spin_unlock_bh spin_unlock
#define spin_lock_irqsave(l, f) ((void)((f) = 0), spin_lock(l))
#define spin_unlock_irqrestore(l, f) ((void)(f), spin_unlock(l))
#define lockdep_assert_held(l) do { if (!(l)->held) DIE("called without its lock"); } while (0)
#define local_bh_disable() do { } while (0)
#define local_bh_enable() do { } while (0)
typedef struct { int n; } refcount_t;
static inline void refcount_set(refcount_t *r, int n) { r->n = n; }
static inline void refcount_inc(refcount_t *r) { if (r->n <= 0) DIE("a reference to something already given up"); r->n++; }
static inline bool refcount_dec_and_test(refcount_t *r) { if (r->n <= 0) DIE("one reference too many given up"); return !--r->n; }
typedef struct { int counter; } atomic_t;
#define atomic_read(a) ((a)->counter)
#define atomic_set(a, v) ((a)->counter = (v))
#define atomic_inc(a) ((void)(a)->counter++)
#define atomic_dec(a) ((void)(a)->counter--)

/* ---- timers and work: they run when the test says so. `running`: the callback has begun on the other CPU, so the timer
 * is no longer pending, and has not done anything yet. ---- */
static unsigned long jiffies = 1000;
static int armed, in_flight;	/* timers that are set, callbacks of timers that have begun */
#define msecs_to_jiffies(n) (n)
#define jiffies_to_msecs(n) (n)
struct timer_list { void (*function)(struct timer_list *); bool pending, running; unsigned long expires; };
#define timer_container_of(v, t, m) container_of(t, __typeof__(*v), m)
static inline void timer_setup(struct timer_list *t, void (*f)(struct timer_list *), unsigned fl) { (void)fl; memset(t, 0, sizeof(*t)); t->function = f; }
static inline bool timer_pending(struct timer_list *t) { return t->pending; }
static inline int mod_timer(struct timer_list *t, unsigned long e) { int was = t->pending; if (!t->function) return 0; armed += !was; t->pending = true; t->expires = e; return was; }
static inline int timer_delete(struct timer_list *t) { int was = t->pending; armed -= was; t->pending = false; return was; }
static inline void timer_begin(struct timer_list *t) { if (!t->pending) DIE("this timer is not set"); armed--; in_flight++; t->pending = false; t->running = true; }
static inline void timer_finish(struct timer_list *t) { t->running = false; in_flight--; t->function(t); }
static inline int timer_delete_sync(struct timer_list *t) { if (t->running) { if (locks) DIE("waits for a timer with a lock held"); timer_finish(t); } return timer_delete(t); }
static inline int timer_shutdown_sync(struct timer_list *t) { int was = timer_delete_sync(t); t->function = NULL; return was; }
struct work_struct { void (*func)(struct work_struct *); bool pending, running; };
#define INIT_WORK(w, f) (*(w) = (struct work_struct){ .func = (f) })
static inline bool work_pending(struct work_struct *w) { return w->pending; }
static inline bool schedule_work(struct work_struct *w) { bool was = w->pending; w->pending = true; return !was; }
static inline void work_begin(struct work_struct *w) { if (!w->pending) DIE("this work is not queued"); w->pending = false; w->running = true; }
static inline void work_finish(struct work_struct *w) { w->running = false; w->func(w); }
static inline bool cancel_work_sync(struct work_struct *w) { bool was = w->pending; w->pending = false; if (w->running) { if (locks) DIE("waits for a work with a lock held"); work_finish(w); } return was; }

/* ---- packets ---- */
struct sk_buff { struct sk_buff *next, *prev; u8 *head, *data, *tail, *end; unsigned len; void *dev; u16 protocol; u32 priority; char cb[48]; };
struct sk_buff_head { struct sk_buff *next, *prev; u32 qlen; };
static long skbs;		/* also the end of a loop that never ends by itself, before the memory does */
static inline struct sk_buff *__dev_alloc_skb(unsigned n, gfp_t f)
{
	struct sk_buff *s; (void)f;
	if (fail_alloc && !--fail_alloc) return NULL;
	s = calloc(1, sizeof(*s)); s->head = malloc(n + 64); s->data = s->tail = s->head + 64; s->end = s->head + n + 64; if (++skbs > 100000) DIE("packets without end");
	return s;
}
static inline void dev_kfree_skb(struct sk_buff *s) { skbs--; free(s->head); free(s); }
static inline int skb_tailroom(const struct sk_buff *s) { return (int)(s->end - s->tail); }
static inline int skb_headroom(const struct sk_buff *s) { return (int)(s->data - s->head); }
static inline void *skb_put(struct sk_buff *s, unsigned n) { u8 *t = s->tail; if (n > (unsigned)skb_tailroom(s)) DIE("a packet buffer is written past its end"); s->tail += n; s->len += n; return t; }
static inline void skb_put_data(struct sk_buff *s, const void *d, unsigned n) { memcpy(skb_put(s, n), d, n); }
static inline void *skb_pull(struct sk_buff *s, unsigned n) { if (n > s->len) return NULL; s->len -= n; return s->data += n; }
static inline void *skb_push(struct sk_buff *s, unsigned n) { if (n > (unsigned)skb_headroom(s)) DIE("a packet buffer is written before its start"); s->len += n; return s->data -= n; }
#define skb_reset_mac_header(s) ((void)(s))
#define skb_reset_network_header(s) ((void)(s))
#define skb_reset_tail_pointer(s) ((s)->tail = (s)->data)
static inline void __skb_queue_head_init(struct sk_buff_head *q) { q->next = q->prev = (struct sk_buff *)q; q->qlen = 0; }
#define skb_queue_head_init __skb_queue_head_init
static inline int skb_queue_empty(struct sk_buff_head *q) { return q->next == (struct sk_buff *)q; }
static inline void __skb_queue_tail(struct sk_buff_head *q, struct sk_buff *s) { s->prev = q->prev; s->next = (struct sk_buff *)q; ((struct sk_buff_head *)q->prev)->next = s; q->prev = s; q->qlen++; }
#define __skb_queue_head __skb_queue_tail	/* only on empty queues here */
static inline struct sk_buff *__skb_dequeue(struct sk_buff_head *q) { struct sk_buff *s = q->next; if (skb_queue_empty(q)) return NULL; q->next = s->next; ((struct sk_buff_head *)s->next)->prev = (struct sk_buff *)q; s->next = s->prev = NULL; q->qlen--; return s; }
static inline void __skb_unlink(struct sk_buff *s, struct sk_buff_head *q) { if (!s->next || !s->prev) DIE("a packet is removed a second time"); ((struct sk_buff_head *)s->prev)->next = s->next; ((struct sk_buff_head *)s->next)->prev = s->prev; s->next = s->prev = NULL; q->qlen--; }
#define skb_queue_walk_safe(q, s, n) for (s = (q)->next, n = s->next; s != (struct sk_buff *)(q); s = n, n = s->next)
static inline struct sk_buff *skb_peek(struct sk_buff_head *q) { return skb_queue_empty(q) ? NULL : q->next; }
struct ethhdr { u8 h_dest[6], h_source[6]; __be16 h_proto; } __attribute__((packed));
#define eth_hdr(s) ((struct ethhdr *)(s)->data)
#define ntohs(x) __builtin_bswap16(x)
#define htons(x) __builtin_bswap16(x)
#define le16_to_cpu(x) (x)
#define le32_to_cpu(x) (x)
#define cpu_to_le16(x) (x)
#define is_multicast_ether_addr(a) ((a)[0] & 1)
#define ether_addr_equal(a, b) (!memcmp(a, b, ETH_ALEN))
#define ETH_P_PAE 0x888e
#define ETH_P_802_3 1
struct ieee80211_hdr { __le16 frame_control, duration_id; u8 addr1[6], addr2[6], addr3[6]; __le16 seq_ctrl; u8 addr4[6]; } __attribute__((packed));
#define IEEE80211_SCTL_FRAG 0x000f
#define ieee80211_has_morefrags(fc) (((fc) & 0x0400) != 0)
#define ieee80211_is_data_present(fc) (((fc) & 0x004c) == 0x0008)
