"""TX-pressure logging must not change credits, ownership, or error returns."""
import shutil
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import TOP

WLAN = TOP / 'upstream/modules/sprd_wlan_combo/sc2355'
WCN = TOP / 'upstream/modules/wcn_bsp/pcie/edma_engine.c'


def function(text, name):
    # the definition: a declaration ahead of it ends in ';'
    start = re.search(r'(?m)^(?:static )?(?:inline )?(?:int|void|bool) ' + re.escape(name) + r'\([^;{]*\)\s*\{', text).start()
    return text[start:text.index('\n}', start) + 2]


def structure(text, name):
    start = text.index(f'\nstruct {name} {{')
    return text[start:text.index('\n};', start) + 3] + '\n'


def tx_state():
    """What pcie_tx_state() needs of the driver and the kernel."""
    states = [line for line in (WLAN / 'cmdevt.h').read_text().splitlines() if re.match(r'#define (HANG_RECOVERY|THERMAL)_', line)]
    return structure((WLAN.parent / 'common/hif.h').read_text(), 'sprd_tx_state') + '\n'.join(states) + r'''
typedef struct { int v; } atomic_t;
#define atomic_read(p) ((p)->v)
#define READ_ONCE(x) (x)
#define smp_load_acquire(p) (*(p))
static int rcu;
static void rcu_read_lock(void) { ++rcu; }
static void rcu_read_unlock(void) { assert(rcu-->0); }
struct tx_mgmt { unsigned long tx_num,txc_num; int hang_recovery_status,thermal_status;
    struct { atomic_t ref; } tx_list_qos_pool; struct { atomic_t free_num; } xmit_msg_list; };
'''


class TxPressureLogging(unittest.TestCase):
    def test_stale_peer_logging_keeps_pcie_and_sdio_rejection(self):
        for backend in ('pcie', 'sdio'):
            text = (WLAN / (backend + '.c')).read_text()
            start = text.index('\tif (lut_index < 6 && (!sc2355_is_group(hif->skb_da))) {')
            branch = text[start:text.index('\n\t}', start) + 3]
            self.assertIn('pr_debug_ratelimited(', branch)
            self.assertNotIn('pr_err(', branch)
            self.run_c(r'''
#include <assert.h>
#include <errno.h>
#define pr_debug_ratelimited(...) ((void)0)
struct sprd_hif { unsigned char skb_da[6]; };
static int sc2355_is_group(unsigned char *addr) { return addr[0] & 1; }
static int check(int lut_index, struct sprd_hif *hif) {
''' + branch + r'''
    return 0;
}
int main(void) {
    struct sprd_hif h = {0};
    for (int group = 0; group < 2; group++) {
        h.skb_da[0] = group;
        for (int lut = 0; lut < 8; lut++)
            assert(check(lut, &h) == ((lut < 6 && !group) ? -EPERM : 0));
    }
    return 0;
}
''')

    def test_tx_failure_frees_each_packet_even_when_logging_is_limited(self):
        text = (WLAN.parent / 'common/iface.c').read_text()
        start = text.index('\tif (ret) {', text.index('\tret = sprd_send_data(vif->priv, vif, msg, skb,'))
        branch = text[start:text.index('\n\t}', start) + 3]
        self.run_c(r'''
#include <assert.h>
#define NETDEV_TX_OK 0
static int logs, checks, freed, messages;
static int net_ratelimit(void) { return checks++ < 10; }
#define netdev_err(...) (++logs)
static void dev_kfree_skb(void *p) { ++freed; }
static void sprd_chip_free_msg(void *p, void *msg) { ++messages; }
struct priv { int chip; };
struct vif { struct priv *priv; };
static int check(int ret, struct vif *vif) {
    void *skb = vif, *msg = vif;
''' + branch + r'''
    return 99;
}
int main(void) {
    struct priv p = {0}; struct vif v = {&p};
    assert(check(0, &v) == 99 && !freed && !messages && !checks);
    for (int i = 0; i < 50000; i++) assert(check(-1, &v) == NETDEV_TX_OK);
    assert(freed == 50000 && messages == 50000 && logs == 10 && checks == 50000);
    return 0;
}
''')

    def run_c(self, code):
        cc = shutil.which('cc')
        if not cc:
            self.skipTest('requires a host C compiler')
        with tempfile.TemporaryDirectory(prefix='mu300-tx-pressure-') as tmp:
            source, binary = Path(tmp) / 'check.c', Path(tmp) / 'check'
            source.write_text(code)
            subprocess.run([cc, '-std=gnu11', '-Wall', '-Werror', str(source), '-o', str(binary)], check=True, capture_output=True)
            subprocess.run([str(binary)], check=True, timeout=5)

    def test_production_credit_functions_keep_limits_and_count_pressure(self):
        text = (WLAN / 'pcie.c').read_text()
        funcs = '\n'.join(function(text, name) for name in (
            'sc2355_pcie_note_credit_limit', 'sc2355_pcie_fc_get_send_num', 'sc2355_pcie_fc_test_send_num'))
        self.assertNotIn('pr_err(', funcs)
        self.run_c(r'''
#include <assert.h>
typedef long long atomic64_t;
static atomic64_t tx_credit_limited, tx_zero_credit;
#define atomic64_inc(p) (++*(p))
#define atomic_read(p) (*(p))
#define pr_debug_ratelimited(...) ((void)0)
enum sprd_mode { SPRD_MODE_NONE, SPRD_MODE_AP };
struct tx_mgmt { struct { int free_num; } xmit_msg_list; };
struct sprd_hif { struct tx_mgmt *tx_mgmt; };
static unsigned int get_max_fw_tx_dscr(void) { return 1024; }
static unsigned int pcie_get_tx_buf_num(void) { return 1024; }
''' + funcs + r'''
int main(void) {
    struct tx_mgmt tx = {0}; struct sprd_hif hif = {&tx};
    long long limited = 0, zero = 0;
    for (int queued = 0; queued <= 1024; queued += 16) {
        tx.xmit_msg_list.free_num = queued;
        for (int wanted = -1; wanted <= 1200; wanted++) {
            int expected = wanted <= 0 ? 0 : (wanted < 1024-queued ? wanted : 1024-queued);
            if (wanted > 0 && queued+wanted >= 1024) {
                limited += 2;
                if (queued == 1024) zero += 2;
            }
            assert(sc2355_pcie_fc_get_send_num(&hif, SPRD_MODE_AP, wanted) == expected);
            assert(sc2355_pcie_fc_test_send_num(&hif, SPRD_MODE_AP, wanted) == expected);
            assert(tx.xmit_msg_list.free_num == queued);
            assert(sc2355_pcie_fc_get_send_num(&hif, SPRD_MODE_NONE, wanted) == 0);
            assert(sc2355_pcie_fc_test_send_num(&hif, SPRD_MODE_NONE, wanted) == 0);
        }
    }
    assert(tx_credit_limited == limited && tx_zero_credit == zero);
    return 0;
}
''')

    def test_counters_say_where_tx_stands_while_wifi_is_on(self):
        text = (WLAN / 'pcie.c').read_text()
        self.run_c(r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#define PAGE_SIZE 4096
#define scnprintf snprintf
#define pr_info(...) ((void)0)
#define pr_err(...) ((void)0)
#define WRITE_ONCE(x,v) ((x)=(v))
#define smp_store_release(p,v) (*(p)=(v))
#define atomic64_read(p) (*(p))
#define MAX_CHN_NUM 32
''' + tx_state() + r'''
struct kernel_param { int unused; };
struct mchn_ops_t { int channel; };
struct sprd_hif { struct tx_mgmt *tx_mgmt; int fw_awake,fw_power_down; };
static long long tx_credit_limited=5,tx_zero_credit=3,tx_push_failures=7;
static struct { unsigned int max_num; void *hif; struct mchn_ops_t *mchn_ops; } sc2355_hif;
static struct mchn_ops_t sc2355_pcie_hif_ops[5];
static int fail_at=-1,channels;
static int sprdwcn_bus_chn_init(struct mchn_ops_t *ops) { ++channels; return ops-sc2355_pcie_hif_ops==fail_at?-1:0; }
static void sprdwcn_bus_chn_deinit(struct mchn_ops_t *ops) { assert(sc2355_hif.hif); --channels; }
static struct sprd_hif *sc2355_pcie_get_hif(void) { assert(rcu); return sc2355_hif.hif; }
''' + '\n'.join(function(text, n) for n in ('pcie_tx_state', 'mu300_tx_fc_stats_get', 'pcie_post_init', 'pcie_post_deinit')) + r'''
static const char old[]="credit_limited_checks=5 zero_credit_checks=3 push_failures=7";
static char line[PAGE_SIZE];
static bool reads(const char *rest) {
    char want[PAGE_SIZE];
    int n=mu300_tx_fc_stats_get(line,NULL);
    assert(n==(int)strlen(line) && !rcu);
    snprintf(want,sizeof(want),"%s%s\n",old,rest);
    return !strcmp(line,want);
}
int main(void) {
    struct tx_mgmt tx={.tx_num=900,.txc_num=700,.hang_recovery_status=HANG_RECOVERY_END,.thermal_status=THERMAL_TX_RESUME,
                       .tx_list_qos_pool={{230}},.xmit_msg_list={{200}}};
    struct sprd_hif hif={0};
    assert(reads(""));                                       /* Wi-Fi never came up */
    assert(!pcie_post_init(&hif) && channels==5 && reads("")); /* no TX side yet */
    hif.tx_mgmt=&tx;
    assert(reads(" sent=900 returned=700 held=200 waiting=30 hang=1 thermal=0"));
    tx.hang_recovery_status=HANG_RECOVERY_BEGIN; tx.thermal_status=THERMAL_WIFI_DOWN;
    assert(reads(" sent=900 returned=700 held=200 waiting=30 hang=0 thermal=2"));
    pcie_post_deinit(&hif); assert(!channels && reads(""));    /* switched off */
    fail_at=2; assert(pcie_post_init(&hif)<0 && !channels);  /* a probe that fails here frees hif */
    assert(!sc2355_hif.hif && reads(""));
    return 0;
}
''')

    def test_full_queue_refuses_ownership_and_recovers_without_wait(self):
        text = WCN.read_text()
        body = function(text, 'edma_pending_q_buffer')
        self.assertNotIn('sleep', body)
        self.run_c(r'''
#include <assert.h>
#include <string.h>
#include <errno.h>
typedef long long atomic64_t;
static atomic64_t edma_pending_full[32];
#define atomic64_inc(p) (++*(p))
#define atomic64_read(p) (*(p))
#define DEFAULT_RATELIMIT_INTERVAL 5
#define HZ 100
#define DEFINE_RATELIMIT_STATE(name, interval, burst) int name = 0
static int warnings;
#define pr_warn(...) (warnings++)
#define pr_info(...) (warnings++)
static int __ratelimit(int *state) { return !(*state)++; }
#define ERROR (-1)
#define OK 0
#define INCR_RING_BUFF_INDX(i,n) (((i)+1)%(n))
struct entry { void *head, *tail; int num; };
struct edma_pending_q { int wt, rd, max; struct entry ring[4]; };
struct edma_info { struct { struct edma_pending_q pending_q; } chn_sw[32]; };
static struct edma_info edma;
static struct edma_info *edma_info(void) { return &edma; }
''' + body + r'''
int main(void) {
    struct edma_pending_q *q = &edma.chn_sw[10].pending_q;
    q->max = 4; q->wt = 3; q->rd = 0;
    struct edma_pending_q before = *q;
    int head = 1, tail = 2;
    for (int i = 0; i < 50000; i++)
        assert(edma_pending_q_buffer(10, &head, &tail, 2) == -EAGAIN);
    assert(!memcmp(&before, q, sizeof(before)));
    assert(edma_pending_full[10] == 50000 && warnings == 1);
    for (int i = 0; i < 32; i++) if (i != 10) assert(edma_pending_full[i] == 0);
    q->rd = 1;  /* completion frees capacity; same caller-owned list retries */
    assert(edma_pending_q_buffer(10, &head, &tail, 2) == OK);
    assert(q->wt == 0 && q->rd == 1);
    assert(q->ring[3].head == &head && q->ring[3].tail == &tail && q->ring[3].num == 2);
    assert(edma_pending_full[10] == 50000);
    return 0;
}
''')

    def test_frames_that_waited_too_long_are_dropped_with_one_line(self):
        """Half the queue goes, as before; the log had two lines for each frame."""
        self.run_c(r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
typedef unsigned char u8;
typedef struct { int v; } atomic_t;
typedef int spinlock_t;
#define atomic_read(p) ((p)->v)
#define atomic_dec(p) (--(p)->v)
#define atomic_sub(n,p) ((p)->v-=(n))
#define time_after(a,b) ((long)((b)-(a))<0)
#define TX_TIMEOUT_DROP_RATE 50
enum { SPRD_AC_VO, SPRD_AC_VI, SPRD_AC_BE, SPRD_AC_BK, SPRD_AC_MAX };
enum sprd_mode { SPRD_MODE_NONE, SPRD_MODE_STATION, SPRD_MODE_AP, SPRD_MODE_P2P_GO };
static unsigned long jiffies=1000;
static int lines,limited,held,stopped;
static char line[200];
#define pr_err(...) (++lines)
#define pr_info(...) (++lines)
#define pr_err_ratelimited(...) (limited++<10?(++lines,snprintf(line,sizeof(line),__VA_ARGS__)):0)
struct list_head { struct list_head *next,*prev; };
struct sprd_msg { struct list_head list; unsigned long timeout; u8 mode; };
struct sprd_msg_list { int unused; };
struct sprd_qos_peer_list { struct list_head head_list; spinlock_t p_lock; atomic_t l_num; };
struct qos_tx_t { atomic_t mode_list_num; };
struct sprd_priv { int unused; };
struct sprd_hif { struct sprd_priv *priv; };
struct tx_mgmt { struct sprd_hif *hif; struct { struct list_head to_send_list; } xmit_msg_list; struct qos_tx_t *tx_list[4];
    unsigned long drop_data1_cnt,drop_data2_cnt; };
#define list_first_entry(head,type,member) ((type *)((head)->next))
#define list_for_each_entry_safe(pos,n,head,member) for (pos=(void *)(head)->next,n=(void *)pos->list.next; &pos->list!=(head); pos=n,n=(void *)n->list.next)
static int list_empty(struct list_head *l) { return l->next==l; }
static void spin_lock_bh(spinlock_t *l) { assert(!held++); }
static void spin_unlock_bh(spinlock_t *l) { assert(!--held); }
static void sprd_net_flowcontrl(struct sprd_priv *p, int mode, int on) { ++stopped; }
static void tx_dequeue_data_msg(struct sprd_hif *h, struct sprd_msg *m, int ac) { m->list.prev->next=m->list.next; m->list.next->prev=m->list.prev; }
''' + function((WLAN / 'tx.c').read_text(), 'tx_handle_timeout') + r'''
static struct sprd_msg frames[64];
static void queue(struct sprd_qos_peer_list *q, struct qos_tx_t *all, int n, u8 mode, unsigned long timeout) {
    q->head_list.next=q->head_list.prev=&q->head_list; q->l_num.v=all->mode_list_num.v=n;
    for (int i=0;i<n;++i) {
        frames[i]=(struct sprd_msg){{&q->head_list,q->head_list.prev},timeout,mode};
        q->head_list.prev->next=&frames[i].list; q->head_list.prev=&frames[i].list;
    }
}
int main(void) {
    struct sprd_priv priv; struct sprd_hif hif={&priv}; struct qos_tx_t all; struct sprd_qos_peer_list q={.p_lock=0};
    struct tx_mgmt tx={.hif=&hif,.tx_list={&all,&all,&all,&all}}; struct sprd_msg_list unused;
    queue(&q,&all,0,SPRD_MODE_AP,0); assert(!tx_handle_timeout(&tx,&unused,&q,SPRD_AC_BE,9) && !lines);
    queue(&q,&all,40,SPRD_MODE_AP,1000); assert(!tx_handle_timeout(&tx,&unused,&q,SPRD_AC_BE,9) && !lines && q.l_num.v==40);
    queue(&q,&all,40,SPRD_MODE_AP,999);
    assert(tx_handle_timeout(&tx,&unused,&q,SPRD_AC_BE,9)==-ENOMEM && q.l_num.v==20 && all.mode_list_num.v==20);
    assert(q.head_list.next==&frames[20].list);                  /* the oldest went */
    assert(tx.drop_data1_cnt==20 && !tx.drop_data2_cnt && stopped==1 && lines==1);
    assert(!strcmp(line,"tx timeout drop num:20, l_num:40, mode:2, TID=BE, lut=9, dropped so far:20\n"));
    queue(&q,&all,21,SPRD_MODE_P2P_GO,999);
    assert(tx_handle_timeout(&tx,&unused,&q,SPRD_AC_BE,9)==-ENOMEM && q.l_num.v==11 && tx.drop_data2_cnt==10 && lines==2);
    assert(strstr(line,"num:10, l_num:21, mode:3, TID=BE, lut=9, dropped so far:30\n"));
    for (int i=0;i<1000;++i) { queue(&q,&all,1,SPRD_MODE_AP,999); assert(tx_handle_timeout(&tx,&unused,&q,SPRD_AC_BE,9)==-ENOMEM && q.l_num.v==1); }
    assert(lines==10 && !held);                                  /* one frame stays; not a line on every pass */
    return 0;
}
''')
        caller = function((WLAN / 'tx.c').read_text(), 'tx_eachmode_data')
        self.assertIn('\t\t\t\ttx_handle_timeout(tx_mgmt, list, p_list, i, j);\n', caller)
        self.assertNotIn('pr_err', caller)

    def test_a_client_that_refuses_aggregation_does_not_fill_the_log(self):
        """It is asked again every three seconds, as before."""
        pcie = (WLAN / 'pcie.c').read_text()
        self.run_c(r'''
#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned char u8; typedef unsigned short u16;
#define GFP_KERNEL 0
#define L_INFO 3
#define kzalloc(n,f) calloc(1,n)
#define kfree free
enum { CMD_ADDBA_REQ=40, CMD_DELBA_REQ };
enum { ADDBA_REQ_RESULT_SUCCESS, ADDBA_REQ_RESULT_FAIL, ADDBA_REQ_RESULT_TIMEOUT, ADDBA_REQ_RESULT_DECLINE };
static int lines,answer;
static unsigned int last;
static void pr_err(const char *fmt, ...) { ++lines; }
static bool is_power_of_2(unsigned long n) { last=n; return n && !(n&(n-1)); }
static bool test_and_clear_bit(int bit, unsigned long *map) { bool was=*map>>bit&1; *map&=~(1UL<<bit); return was; }
struct host_addba_param { u8 lut_index; struct { u16 tid; } addba_param; };
struct sprd_peer_entry { unsigned long ba_tx_done_map; unsigned int ba_tx_refused; };
struct sprd_hif { struct sprd_peer_entry peer_entry[32]; };
struct sprd_priv { int unused; }; struct sprd_vif { int unused; };
struct sprd_msg { u8 data[64]; };
static struct sprd_hif hif; static struct sprd_msg message;
static struct sprd_hif *sc2355_pcie_get_hif(void) { return &hif; }
static struct sprd_msg *get_cmdbuf(struct sprd_priv *p, struct sprd_vif *v, int len, u8 id) { return &message; }
static int sprd_get_debug_level(void) { return 0; }
static void sc2355_hex_dump(const char *n, u8 *p, int len) {}
static int send_cmd_recv_rsp(struct sprd_priv *p, struct sprd_msg *m, u8 *r, u16 *len) {
    if (answer<0) return answer;
    r[0]=answer; memcpy(r+1,m->data,sizeof(struct host_addba_param)); return 0;
}
''' + function(pcie, 'pcie_tx_ba_mgmt') + r'''
static void ask(int lut, int tid) {
    struct host_addba_param a={lut,{tid}};
    hif.peer_entry[lut].ba_tx_done_map|=1UL<<tid;                    /* tx_prepare_addba() */
    pcie_tx_ba_mgmt(NULL,NULL,&a,sizeof(a),CMD_ADDBA_REQ);
}
int main(void) {
    answer=ADDBA_REQ_RESULT_DECLINE;
    for (int i=1;i<=1200;++i) { ask(9,0); assert(!hif.peer_entry[9].ba_tx_done_map && last==(unsigned)i); }  /* an hour; free to ask again */
    assert(lines==11);                                               /* 1, 2, 4 ... 1024 */
    ask(3,5); assert(lines==12 && hif.peer_entry[3].ba_tx_refused==1);   /* another client's first */
    answer=ADDBA_REQ_RESULT_SUCCESS; ask(9,0);
    assert(lines==12 && hif.peer_entry[9].ba_tx_done_map==1);
    return 0;
}
''')
        setup = pcie[pcie.index('\tcase ADD_LUT_INDEX:'):]
        self.assertIn('ba_tx_refused = 0;', setup[:setup.index('break;')])
        answers = (WLAN / 'cmdevt.c').read_text()
        self.assertIn('if (cmd_id != CMD_ADDBA_REQ)\n\t\t\t\tpr_warn("ctx_id:%d cmd_id:%d [%s]rsp received', answers)
        ask = function((WLAN / 'tx.c').read_text(), 'tx_prepare_addba')
        self.assertNotIn('pr_info(', ask + function(pcie, 'sc2355_pcie_tx_addba'))

    def test_diagnostics_read_only_and_legacy_build_wired(self):
        wlan, wcn = (WLAN / 'pcie.c').read_text(), WCN.read_text()
        self.assertIn('module_param_cb(mu300_tx_fc_stats, &mu300_tx_fc_stats_ops, NULL, 0444)', wlan)
        self.assertIn('module_param_cb(mu300_edma_stats, &mu300_edma_stats_ops, NULL, 0444)', wcn)
        push = function(wlan, 'sc2355_pcie_push_link')
        self.assertIn('pr_err_ratelimited', push)
        self.assertIn('return ret;', push)
        self.assertIn('sprdwl_list_cut_to_send_list(tx_head,', wlan)
        self.assertIn('if (!ret) {\n\t\t\trx_mgmt->addr_trans_head = NULL;', wlan)
        self.assertNotIn('pr_err("%s, %d: _fc_ no credit!', (WLAN / 'tx.c').read_text())
        self.assertIn('sprdwcn-edma-pressure-stats', (TOP / 'kernel/build-all.sh').read_text())
        for name in ('sprdwcn-edma-pressure-stats', 'wlan_combo-tx-pressure-logging'):
            self.assertTrue((TOP / f'kernel/patches/{name}.patch').is_file())
        for path in ('tools/build-openwrt-tf-magisk.sh', 'upstream/make-bundle.sh'):
            packaging = (TOP / path).read_text()
            self.assertIn('for wireless_driver in sprd_wlan_combo wcn_bsp mu300_thermal; do', packaging)
            self.assertIn('-newer "$wireless_module"', packaging)
