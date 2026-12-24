"""The Pro models' mobile data path (SIPA): its threads leave the hardware alone until the first resume and do their work
after it, a suspend cannot come between a received packet and the note that its buffer is missing, and two checks of the
queue pointers check the pointer. Production functions on the host. SIPA_TEST_SOURCE: sipa_v3 of another tree."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
DRIVERS = TOP / 'devices/u30pro/native/kernel/ums9632/overlay/drivers'
BASE = Path(os.environ.get('SIPA_TEST_SOURCE', DRIVERS / 'unisoc_platform/net/sipa_v3'))
UMS9620 = TOP.parents[1] / 'upstream/modules/sprd_modem/sipa_v3'

PRELUDE = r'''
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
#define DIE(...) do { printf("%d: ", __LINE__); printf(__VA_ARGS__); puts(""); exit(1); } while (0)
#define __iomem
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define unlikely(x) (x)
#define SIPA_RECV_QUEUES_MAX 1
#define dev_err(...) ((void)0)
#define dev_warn(...) ((void)0)
#define rmb() ((void)0)
#define wmb() ((void)0)
#define container_of(p, t, m) ((t *)((char *)(p) - __builtin_offsetof(t, m)))
typedef struct { int n; } atomic_t;
#define atomic_read(a) ((a)->n)
#define atomic_set(a, v) ((a)->n = (v))
struct queue { int x; }; struct task { int x; }; struct sched_param { int sched_priority; };
#define current 0
#define SCHED_RR 2
#define sched_setscheduler(...) ((void)0)
struct endpoint { int id; struct { int idx; } send_fifo, recv_fifo; };
struct list_head { struct list_head *next; }; static int list_empty(struct list_head *l) { (void)l; return 1; }
struct sipa_skb_sender { void *dev; struct endpoint *ep; atomic_t check_suspend, check_flag; bool init_flag; struct queue free_waitq; struct task *free_thread; struct list_head sending_list; };
struct sipa_skb_receiver { void *dev; struct endpoint *ep; atomic_t check_suspend, check_flag; bool init_flag; struct queue fill_recv_waitq; struct task *fill_recv_thread; };
struct sipa_plat_drv_cfg { struct queue set_rps_waitq; bool rps_started, hrtimer_eb, cp_transfer_quick; int set_rps, cpu_num, cpu_num_ano, sipa_cpu_type; };
enum { core3 = 3, core5 = 5 };
static struct endpoint ep; static struct sipa_skb_sender s = { .ep = &ep, .init_flag = true }; static struct sipa_skb_receiver r = { .ep = &ep, .init_flag = true }; static struct sipa_plat_drv_cfg ipa;
'''

THREADS = r'''
static int step, work, stopping, resumed, woken; static bool pending; static int which;
static void hardware(void) { if (!resumed) DIE("the hardware is used before the first resume"); }
static void did(void) { hardware(); work++; pending = false; ipa.set_rps = 0; }
static void wake_up(struct queue *q) { (void)q; woken++; } static void wake_up_process(struct task *t) { (void)t; }
#define kthread_should_stop() stopping
static bool sipa_sender_ck_unfree(struct sipa_skb_sender *x) { (void)x; hardware(); return !pending; } static bool sipa_check_need_fill_cnt(void) { hardware(); return pending; }
static void sipa_free_sent_items(void) { did(); } static int sipa_fill_all_free_fifo(void) { did(); return 0; }
static void sipa_dummy_set_rps_mode(int m) { (void)m; did(); } static void sipa_dummy_set_rps_cpus(int m) { (void)m; did(); }
#define usleep_range(a, b) ((void)0)
static int sipa_hal_cmn_fifo_stop_recv(void *d, int i, bool b) { (void)d; (void)i; (void)b; return 0; }
static void resume(void);
static void next(void)
{
	switch (step++) {
	case 0: if (work) DIE("work before the first resume"); pending = true; ipa.set_rps = 1; break;	/* something is to be done already */
	case 1: resumed = 1; woken = 0; resume(); if (!woken) DIE("the thread is not woken"); break;
	case 2: if (work != 1) DIE("what waited for the first resume: done %d times", work); pending = true; ipa.set_rps = 1; break;
	case 3: if (work != 2) DIE("work: done %d times", work); stopping = 1; break;
	default: DIE("does not stop");
	}
}
#define wait_event_interruptible(q, condition) ({ while (!(condition)) next(); 0; })
/* PRODUCTION */
static void resume(void) { if (which == 0) sipa_sender_prepare_resume(&s); else if (which == 1) sipa_receiver_prepare_resume(&r); else { ipa.rps_started = true; wake_up(&ipa.set_rps_waitq); } }
int main(int c, char **v)
{
	if (c != 2) return 2;
	which = atoi(v[1]);
	if (which == 0) sipa_free_thread(&s); else if (which == 1) sipa_fill_recv_thread(&r); else sipa_set_rps_thread(&ipa);
	if (work != 2) DIE("work: done %d times when it was told to stop", work);
	return 0;
}
'''

POLL = r'''
struct napi_struct { int x; }; struct net_device { void *priv; }; struct sipa_dummy { int x; }; struct sipa_dummy_ring { struct napi_struct napi; int fifoid; struct net_device *ndev; };
#define netdev_priv(d) ((d)->priv)
enum { SIPA_DUMMY_TS_NAPI_COMPLETE, SIPA_DUMMY_TS_NAPI_RESCHEDULE };
static int queue = 5, with_the_stack, missing, suspended, at, moment;
static void wake_up(struct queue *q) { (void)q; }
static bool sipa_hal_get_tx_fifo_empty_status(void *d, int i) { (void)d; (void)i; return !queue; } static bool sipa_check_need_fill_cnt(void) { return missing; } static bool sipa_check_need_remaining_cnt(void) { return false; } static int sipa_fill_all_remaining_node(void) { return 0; }
/* PRODUCTION: suspend */
/* the other CPU tries to suspend: at every point of the poll, one for each run */
static void other(void) { if (moment++ != at) return; if (!sipa_receiver_prepare_suspend(&r)) { suspended = 1; if (with_the_stack != missing) DIE("asleep with %d buffers away and %d on record", with_the_stack, missing); } }
static void sipa_nic_switch_core(int f) { (void)f; other(); } static int sipa_nic_sync_recv_pkts(int b, int f) { (void)f; other(); return queue < b ? queue : b; }
static int sipa_dummy_rx_clean(struct sipa_dummy *d, int n, struct napi_struct *na, int f) { (void)d; (void)na; (void)f; with_the_stack += n; other(); return n; }
static int sipa_nic_add_tx_fifo_rptr(u32 n, int f) { (void)f; other(); queue -= n; other(); return 0; } static void sipa_nic_update_need_fill_cnt(u32 n, int f) { (void)f; other(); missing += n; other(); }
static void sipa_recv_wake_up(void) { other(); } static void sipa_dummy_set_bootts(struct sipa_dummy *d, int t) { (void)d; (void)t; } static void napi_complete(struct napi_struct *n) { (void)n; } static void napi_schedule(struct napi_struct *n) { (void)n; } static bool sipa_nic_check_recv_queue_empty(int f) { (void)f; return !queue; }
/* PRODUCTION: poll */
int main(void)
{
	struct sipa_dummy d; struct net_device n = { &d }; struct sipa_dummy_ring ring = { .ndev = &n };
	for (at = 0; at < 12; at++) { queue = 5; with_the_stack = missing = moment = 0; if (sipa_dummy_rx_poll(&ring.napi, 64) != 5) DIE("packets"); if (queue || missing != 5) DIE("not all on record"); if (moment < 8) DIE("the poll has other steps now"); }
	missing = with_the_stack = 0; if (sipa_receiver_prepare_suspend(&r)) DIE("with nothing to do it sleeps");
	return 0;
}
'''

POINTERS = r'''
enum { IPA_COMMON_TX_FIFO_WR_INIT = 0, IPA_COMMON_TX_FIFO_RD = 4 }; typedef uint8_t u8;
#define BIT(n) (1U << (n))
static u32 regs[4]; static int writes; static u32 readl_relaxed(void *p) { return *(u32 *)p; } static void writel_relaxed(u32 v, void *p) { *(u32 *)p = v; writes++; }
/* PRODUCTION */
int main(void)
{
	if (!ipa_phy_update_tx_fifo_wptr(regs, 0x10000) || !ipa_phy_update_tx_fifo_rptr(regs, 0x10000) || writes) DIE("a pointer outside of the register is written");
	ipa_phy_update_tx_fifo_wptr(regs, 0xffff); ipa_phy_update_tx_fifo_rptr(regs, 0x1234); if (regs[0] >> 16 != 0xffff || regs[1] >> 16 != 0x1234) DIE("a good one is not");
	return 0;
}
'''


def function(text, name):
    at = re.search(r'(?m)^(?:static )?(?:int|bool|void) ' + name + r'\([^;{]*\)\s*\{', text).start()
    return text[at:text.index('\n}', at) + 3]


@unittest.skipUnless(os.name == 'posix', 'C fixture')
class Sipa(unittest.TestCase):
    def run_host(self, code, *runs):
        with tempfile.TemporaryDirectory(prefix='sipa-workers-') as folder:
            source = Path(folder) / 'test.c'
            source.write_text(PRELUDE + code)
            built = subprocess.run(['cc', '-std=gnu11', '-O1', '-Wall', '-Werror', '-Wno-unused-function', '-Wno-unused-variable', '-fsanitize=address,undefined', str(source), '-o', folder + '/test'],
                                   capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            for args in runs or ((),):
                with self.subTest(args):
                    result = subprocess.run([folder + '/test', *args], capture_output=True, text=True, timeout=10)
                    self.assertEqual((result.returncode, result.stdout), (0, ''), result.stderr[:2000])

    def test_threads_wait_for_the_first_resume(self):
        send, recv, core = ((BASE / n).read_text() for n in ('sipa_skb_send.c', 'sipa_skb_recv.c', 'sipa_core.c'))
        self.run_host(THREADS.replace('/* PRODUCTION */', '\n'.join([function(send, 'sipa_free_thread'), function(send, 'sipa_sender_prepare_resume'), function(recv, 'sipa_fill_recv_thread'),
                                                                     function(recv, 'sipa_receiver_prepare_resume'), function(core, 'sipa_set_rps_thread')])), ('0',), ('1',), ('2',))
        for text in (send, recv, core):
            self.assertNotIn('kthread_create(', text)  # a thread that is created and not started counts as load
        self.assertRegex(core, r'WRITE_ONCE\(ipa->rps_started, true\);\s*wake_up\(&ipa->set_rps_waitq\);')
        for text, stop in ((send, 'sipa_stop_sender_thread'), (recv, 'sipa_stop_receiver_thread')):
            self.assertRegex(text, r'devm_add_action_or_reset\(ipa->dev, ' + stop)

    def test_no_suspend_between_a_packet_and_its_missing_buffer(self):
        self.run_host(POLL.replace('/* PRODUCTION: suspend */', function((BASE / 'sipa_skb_recv.c').read_text(), 'sipa_receiver_prepare_suspend'))
                      .replace('/* PRODUCTION: poll */', function((BASE / 'sipa_dummy.c').read_text(), 'sipa_dummy_rx_poll')))

    def test_queue_pointers_are_checked(self):
        for base in (BASE, UMS9620):
            text = (base / 'sipa_phy_r3p0/sipa_cmn_fifo_phy.c').read_text()
            self.run_host(POINTERS.replace('/* PRODUCTION */', function(text, 'ipa_phy_update_tx_fifo_wptr') + function(text, 'ipa_phy_update_tx_fifo_rptr')))

    def test_calibration_behind_the_counted_blocks_stays_readable(self):
        # Linux 6.18.71 refuses a cell that ends behind the size of its device: the whole window counts, within the mapping
        text = (DRIVERS / 'nvmem/sprd-shadow-efuse.c').read_text()
        self.assertIn('econfig.size = resource_size(res) - HEAD_LEN;', text)
        self.assertIn('readb(efuse->base + HEAD_LEN + offset + i)', text)
        self.assertIn('blk_num > (resource_size(res) - HEAD_LEN) / blk_width', text)


if __name__ == '__main__':
    unittest.main()
