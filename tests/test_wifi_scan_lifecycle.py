"""Run the actual SC2355 scan callback through accepted/rejected/racing replies."""
from pathlib import Path
import re
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import TOP

WLAN = TOP / 'upstream/modules/sprd_wlan_combo'


def function(text, name):
    start = re.search(r'(?m)^(?:static )?(?:int|void|bool) ' + name + r'\(', text).start()
    return text[start:text.index('\n}', start) + 2]


HEAD = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;
#define ETH_ALEN 6
#define IEEE80211_MAX_SSID_LEN 32
#define SPRD_TOTAL_SSID_NR 9U
#define SPRD_MAX_SCAN_REQ_IE_LEN 512
#define SPRD_HW_SC2355_PCIE 1
#define SPRD_MODE_AP 2
#define SPRD_MODE_STATION 3
#define SPRD_MODE_STATION_SECOND 4
#define SPRD_MODE_P2P_GO 5
#define SPRD_MODE_P2P_DEVICE 6
#define MAX_LUT_NUM 32
#define READ_ONCE(x) (x)
#define SPRD_ENABLE_SCAN_RANDOM_ADDR 1
#define SPRD_DISABLE_SCAN_RANDOM_ADDR 0
#define NL80211_SCAN_FLAG_RANDOM_ADDR 1
#define CMD_SCAN 0
#define SPRD_SCAN_TIMEOUT_MS 9000
#define HZ 100
#define jiffies 100
#define GFP_KERNEL 0
#define min(a,b) ((a)<(b)?(a):(b))
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define container_of(p,t,f) ((t *)((char *)(p)-offsetof(t,f)))
#define netdev_info(...) ((void)0)
#define netdev_err(...) ((void)0)
static int refusals;
#define netdev_warn(...) (++refusals)
static int net_ratelimit(void) { return refusals < 2; }
#define wiphy_err(...) ((void)0)
#define pr_info(...) ((void)0)
#define kmalloc(n,f) malloc(n)
#define kzalloc(n,f) calloc(1,n)
#define kfree(p) free(p)
#define cpu_to_le16(v) (v)
struct list_head { int empty; };
#define INIT_LIST_HEAD(l) ((l)->empty=1)
static int list_empty(struct list_head *l) { return l->empty; }
static void list_add_tail(struct list_head *a, struct list_head *b) { b->empty=0; }
struct cfg80211_ssid { u8 ssid[32]; unsigned int ssid_len; };
struct ieee80211_channel { unsigned int hw_value; };
struct cfg80211_scan_request;
struct sprd_priv;
struct net_device { u8 dev_addr[6]; };
static bool is_valid_ether_addr(const u8 *a) { return !(a[0] & 1) && (a[0] | a[1] | a[2] | a[3] | a[4] | a[5]); }
static bool ether_addr_equal(const u8 *a, const u8 *b) { return !memcmp(a, b, 6); }
struct sprd_hif { int hw_type; struct { u8 ctx_id; struct { u8 da[6]; } tx; } peer_entry[MAX_LUT_NUM]; };
struct sprd_vif {
    struct sprd_priv *priv;
    struct { struct { struct { int beacon_interval; } ap; } links[1]; } wdev;
    struct net_device *ndev; int mode; u8 ctx_id;
    struct list_head scan_head_ptr, survey_info_list;
};
struct sprd_api_version_t { u8 fw_version, drv_version; };
struct sprd_priv {
    struct cfg80211_scan_request *scan_request;
    struct sprd_vif *scan_vif;
    int scan_lock, scan_timer, rand_mac_flag;
    struct sprd_hif hif;
    struct { struct sprd_api_version_t api_array[1]; } sync_api;
};
struct wiphy { struct sprd_priv *priv; };
#define wiphy_priv(w) ((w)->priv)
struct cfg80211_scan_request {
    void *wdev; struct cfg80211_ssid *ssids;
    unsigned int n_ssids, n_channels, flags;
    const u8 *ie; size_t ie_len;
    struct ieee80211_channel **channels;
};
struct cfg80211_scan_info { bool aborted; uint64_t scan_start_tsf; u8 tsf_bssid[6]; };
struct sprd_scan_ssid { u8 len; char ssid[32]; };
struct survey_info_node {
    struct list_head bssid_list, survey_list;
    unsigned int chan, beacon_num; void *channel;
};
static unsigned int completions, submissions, random_calls, timers;
static int command_result, completion_race;
static void spin_lock_bh(int *p) { assert(!*p); *p=1; }
static void spin_unlock_bh(int *p) { assert(*p); *p=0; }
static int timer_pending(int *p) { return *p; }
static void del_timer_sync(int *p) { *p=0; }
static void mod_timer(int *p, int deadline) { *p=1; ++timers; }
static void scan_clean_list(struct sprd_vif *v) { v->scan_head_ptr.empty=1; }
static void scan_init_list(struct sprd_vif *v) { assert(v->scan_head_ptr.empty); }
static void transfer_survey_info(struct sprd_vif *v) { }
static void clean_survey_info_list(struct sprd_vif *v) { v->survey_info_list.empty=1; }
static void sc2355_random_mac_addr(u8 *a) { memset(a,0,6); }
static int sprd_set_random_mac(struct sprd_priv *p, struct sprd_vif *v, int flag, u8 *a) {
    ++random_calls; return 0;
}
static int sprd_set_probereq_ie(struct sprd_priv *p, struct sprd_vif *v, const u8 *s, size_t n) { return 0; }
static void cfg80211_scan_done(struct cfg80211_scan_request *r, struct cfg80211_scan_info *i) {
    assert(r); ++completions;
}
static int sc2355_cmd_scan(struct sprd_priv *p, struct sprd_vif *v,
                        u32 channels, int n, const u8 *ssids, u16 count, const u16 *cs) {
    ++submissions;
    assert(p->scan_request && p->scan_vif==v && p->scan_timer);
    if (completion_race) {
        struct cfg80211_scan_info info={0};
        cfg80211_scan_done(p->scan_request,&info);
        p->scan_request=NULL; p->scan_vif=NULL; p->scan_timer=0;
    }
    return command_result;
}
'''

CASES = r'''
int main(void) {
    for (int mode=SPRD_MODE_AP;mode<=SPRD_MODE_STATION_SECOND;++mode)
    for (int result=0;result<3;++result) {
        struct sprd_priv p={0};
        struct sprd_vif v={.priv=&p,.mode=mode,.scan_head_ptr={1},.survey_info_list={1}};
        struct wiphy w={.priv=&p};
        struct ieee80211_channel channel={.hw_value=1},*channels[]={&channel};
        struct cfg80211_scan_request r={.wdev=&v.wdev,.n_channels=1,.channels=channels};
        p.sync_api.api_array[0]=(struct sprd_api_version_t){2,2};
        completions=submissions=random_calls=timers=0;
        command_result=result ? -EIO : 0; completion_race=result==2;
        int ret=sc2355_scan(&w,&r);
        assert(submissions==1);
        if (!result) {
            assert(ret==0 && p.scan_request==&r && p.scan_vif==&v && !completions);
        } else if (result==1) {
            /* Rejection: cfg80211 reclaims it, with no completion queued. */
            assert(ret==-EIO && !p.scan_request && !p.scan_vif && !p.scan_timer && !completions);
        } else {
            /* An early completion owns it: never ask cfg80211 to free twice. */
            assert(ret==0 && completions==1 && !p.scan_request && !p.scan_vif);
        }
        /* New attempts must leave an in-flight owner's state untouched. */
        p.scan_request=&r; p.scan_vif=&v; p.scan_timer=1;
        struct cfg80211_scan_request other=r;
        unsigned int old_submits=submissions,old_random=random_calls,old_timers=timers;
        assert(sc2355_scan(&w,&other)==-EBUSY);
        assert(p.scan_request==&r && p.scan_vif==&v && p.scan_timer==1);
        assert(submissions==old_submits && random_calls==old_random && timers==old_timers);
        assert(!p.scan_lock);
    }
    return 0;
}
'''

# An access point that is up, with what the firmware's station table holds: itself, its group entry, clients.
AP_SCAN_CASES = r'''
static const u8 self[6]={2,0,0,0,0,1}, group[6]={0xff,0xff,0xff,0xff,0xff,0xff}, client[6]={2,0,0,0,0,9};
static struct sprd_priv p;
static struct net_device wlan0;
static int scan(int mode, int beacons, bool netdev) {
    struct sprd_vif v={.priv=&p,.mode=mode,.ctx_id=1,.ndev=netdev?&wlan0:NULL,.scan_head_ptr={1},.survey_info_list={1}};
    struct wiphy w={.priv=&p};
    struct ieee80211_channel channel={.hw_value=1},*channels[]={&channel};
    struct cfg80211_scan_request r={.wdev=&v.wdev,.n_channels=1,.channels=channels};
    v.wdev.links[0].ap.beacon_interval=beacons;
    p.scan_request=NULL; p.scan_vif=NULL; p.scan_timer=0;
    p.sync_api.api_array[0]=(struct sprd_api_version_t){2,2};
    submissions=random_calls=timers=0;
    int ret=sc2355_scan(&w,&r);
    assert(!completions && !p.scan_lock);
    if (ret) /* refused before anything was touched: cfg80211 takes its request back */
        assert(ret==-EBUSY && !submissions && !random_calls && !timers && !p.scan_request && v.survey_info_list.empty);
    else
        assert(submissions==1 && p.scan_request==&r);
    return ret;
}
static void entry(int i, int ctx, const u8 *da) { p.hif.peer_entry[i].ctx_id=ctx; memcpy(p.hif.peer_entry[i].tx.da,da,6); }
int main(void) {
    memcpy(wlan0.dev_addr,self,6);
    for (int i=0;i<MAX_LUT_NUM;++i) p.hif.peer_entry[i].ctx_id=0xff;
    entry(0,1,self); entry(1,1,group); entry(5,2,client);             /* the client of another interface */
    assert(!scan(SPRD_MODE_AP,100,true) && !scan(SPRD_MODE_P2P_GO,100,true));
    entry(MAX_LUT_NUM-1,1,client);
    for (int i=0;i<5;++i) assert(scan(SPRD_MODE_AP,100,true)==-EBUSY && scan(SPRD_MODE_P2P_GO,100,true)==-EBUSY);
    assert(refusals==2);                                              /* said, but not every time */
    /* hostapd scans before the access point starts; a chip that was reset leaves its clients in the table */
    assert(!scan(SPRD_MODE_AP,0,true));
    /* the images' own way, and a station's */
    assert(!scan(SPRD_MODE_P2P_DEVICE,0,false) && !scan(SPRD_MODE_STATION,0,true) && !scan(SPRD_MODE_STATION_SECOND,0,true));
    entry(MAX_LUT_NUM-1,0xff,(const u8[6]){0});                       /* it left */
    assert(!scan(SPRD_MODE_AP,100,true));
    return 0;
}
'''


P2P_HEAD = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <errno.h>
#define container_of(p,t,f) ((t *)((char *)(p)-offsetof(t,f)))
#define netdev_info(...) ((void)0)
#define wiphy_info(...) ((void)0)
enum { SPRD_MODE_NONE, SPRD_MODE_STATION, SPRD_MODE_AP, SPRD_MODE_P2P_DEVICE };
struct wiphy { int unused; };
struct wireless_dev { int unused; };
struct sprd_hif { int power_cnt; };
struct sprd_vif;
struct sprd_priv { struct sprd_hif hif; int list_lock; struct sprd_vif *vif_list; };
struct sprd_vif { struct wireless_dev wdev; struct sprd_priv *priv; void *ndev; int mode; struct sprd_vif *vif_node; };
static int locked, power_error, open_error, opened;
#define list_for_each_entry(pos, head, member) for (assert(locked), pos = *(head); pos; pos = pos->member)
static void spin_lock_bh(int *l) { assert(!locked); locked = 1; }
static void spin_unlock_bh(int *l) { assert(locked); locked = 0; }
static int sprd_iface_set_power(struct sprd_hif *hif, int on) {
    assert(!locked);                       /* it sleeps */
    if (on && power_error) return power_error;
    hif->power_cnt += on ? 1 : -1; return 0;
}
static int sprd_init_fw(struct sprd_vif *vif) {
    if (open_error) return open_error;
    vif->mode = SPRD_MODE_P2P_DEVICE; ++opened; return 0;
}
'''
P2P_CASES = r'''
int main(void) {
    struct sprd_priv priv = { .hif = { 1 } };                           /* the AP holds one power reference */
    struct sprd_vif second = { .priv = &priv }, first = { .priv = &priv, .vif_node = &second };
    struct sprd_vif ap = { .priv = &priv, .mode = SPRD_MODE_AP, .vif_node = &first };
    struct wiphy wiphy; priv.vif_list = &ap;
    power_error = -ENODEV; assert(sprd_cfg80211_start_p2p_device(&wiphy, &first.wdev) == -ENODEV && priv.hif.power_cnt == 1); power_error = 0;
    /* a start that fails gives its power back: cfg80211 does not stop the device */
    open_error = -EIO; assert(sprd_cfg80211_start_p2p_device(&wiphy, &first.wdev) == -EIO && priv.hif.power_cnt == 1 && !opened); open_error = 0;
    assert(!sprd_cfg80211_start_p2p_device(&wiphy, &first.wdev) && priv.hif.power_cnt == 2 && opened == 1);
    /* one firmware context: another device is refused while it is open, before anything is touched */
    assert(sprd_cfg80211_start_p2p_device(&wiphy, &second.wdev) == -EBUSY && priv.hif.power_cnt == 2 && opened == 1 && second.mode == SPRD_MODE_NONE);
    first.mode = SPRD_MODE_NONE; --priv.hif.power_cnt;                  /* stopped */
    assert(!sprd_cfg80211_start_p2p_device(&wiphy, &second.wdev) && priv.hif.power_cnt == 2 && opened == 2 && !locked);
    return 0;
}
'''


RX_HEAD = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#define ETH_ALEN 6
#define ETH_P_IP 0x0800
#define ETH_P_IPV6 0x86DD
#define GFP_ATOMIC 0
#define SPRD_HW_SC2355_PCIE 1
#define unlikely(x) (x)
#define likely(x) (x)
#define READ_ONCE(x) (x)
#define pr_err(...) ((void)0)
#define pr_err_ratelimited(...) ((void)0)
#define BUG_ON(x) assert(!(x))
static uint16_t htons(uint16_t v) { return v >> 8 | v << 8; }
enum { SPRD_MODE_AP = 2, SPRD_MODE_P2P_GO, SPRD_MODE_P2P_DEVICE };
struct ethhdr { uint8_t h_dest[6], h_source[6]; uint16_t h_proto; };
struct net_device { int received; };
struct sk_buff { uint8_t *data; int len; long tstamp; };
struct rx_msdu_desc { int ctx_id, msdu_offset, msdu_len, uc_w2w_flag, bc_mc_w2w_flag; };
struct sprd_hif { int hw_type, tdls_flow_count_enable; };
struct sprd_priv { struct sprd_hif hif; };
struct sprd_vif { struct net_device *ndev; int mode, ref; };
static bool mu300_rx_probe;
static struct sprd_vif *vifs[3];
static int freed, attack;
static struct sprd_vif *sc2355_ctxid_to_vif(struct sprd_priv *p, int id) { if (vifs[id]) ++vifs[id]->ref; return vifs[id]; }
static void sprd_put_vif(struct sprd_vif *v) { if (v) --v->ref; }
static void dev_kfree_skb(struct sk_buff *s) { ++freed; }
static void skb_reserve(struct sk_buff *s, int n) { s->data += n; }
static void skb_put(struct sk_buff *s, int n) { s->len += n; }
static int sprd_rx_defragment_attack_check(struct sprd_priv *p, struct sk_buff *s) { return attack; }
static bool ether_addr_equal(const uint8_t *a, const uint8_t *b) { return !memcmp(a, b, 6); }
static void mu300_rx_probe_icmp(struct sk_buff *s) {}
static void sc2355_tdls_count_flow(struct sprd_vif *v, uint8_t *d, int n) {}
static void sc2355_sdio_rx_throughput_statistic(int n) {}
static void rx_skb_forward(struct net_device *d, struct sk_buff *s) {}
static struct sk_buff *pskb_copy(struct sk_buff *s, int f) { return NULL; }
static void sc2355_tcp_ack_filter_rx(struct sprd_priv *p, uint8_t *d, int n) {}
static void sc2355_count_rx_tp(struct sprd_hif *h, int n) {}
static void sprd_netif_rx(struct net_device *d, struct sk_buff *s) { ++d->received; }
'''
RX_CASES = r'''
static _Alignas(8) uint8_t frame[256];
static void receive(struct sprd_priv *priv, int ctx, bool loop) {
    struct rx_msdu_desc desc = { .ctx_id = ctx, .msdu_offset = 64, .msdu_len = 60 };
    struct ethhdr eth = { { 1 }, { 2 }, htons(ETH_P_IPV6) };
    struct sk_buff skb = { .data = frame };
    if (loop) memcpy(eth.h_source, eth.h_dest, 6);
    memcpy(frame, &desc, sizeof(desc)); memcpy(frame + 64, &eth, sizeof(eth)); freed = 0; rx_skb_process(priv, &skb);
}
int main(void) {
    struct sprd_priv priv = { { SPRD_HW_SC2355_PCIE, 0 } };
    struct net_device wlan0 = { 0 };
    struct sprd_vif ap = { &wlan0, SPRD_MODE_AP, 0 }, scan = { NULL, SPRD_MODE_P2P_DEVICE, 0 };
    vifs[1] = &ap; vifs[2] = &scan;
    receive(&priv, 1, false); assert(wlan0.received == 1 && !freed && !ap.ref);
    receive(&priv, 2, false); assert(wlan0.received == 1 && freed == 1 && !scan.ref);      /* no netdev: dropped */
    receive(&priv, 0, false); assert(wlan0.received == 1 && freed == 1);
    receive(&priv, 1, true); assert(wlan0.received == 1 && freed == 1 && !ap.ref);         /* a dropped frame keeps no reference */
    attack = -1; receive(&priv, 1, false); assert(freed == 1 && !ap.ref);
    return 0;
}
'''


@unittest.skipUnless(os.name == 'posix' and shutil.which('cc'), 'Requires Linux and a native C compiler')
class ScanLifecycle(unittest.TestCase):
    def test_data_for_an_interface_without_a_netdev_is_dropped(self):
        """A scan beside the access point runs from a P2P device: a frame for it stopped the kernel."""
        source = function((WLAN / 'sc2355/rx.c').read_text(encoding='utf-8'), 'rx_skb_process')
        put = 'err:\n\tsprd_put_vif(vif);\n'
        self.assertEqual(source.count(put), 1)
        drop = source[source.index('\tif (!vif->ndev) {'):]
        drop = drop[:drop.index('\n\t}\n') + 4]
        with tempfile.TemporaryDirectory() as d:
            for name, body, passes in (('fixed', source, True), ('stops', source.replace(drop, '\tBUG_ON(!vif->ndev);\n'), False),
                                       ('reference-kept', source.replace(put, 'err:\n'), False)):
                c, exe = Path(d) / (name + '.c'), Path(d) / name
                c.write_text(RX_HEAD + body + RX_CASES, encoding='utf-8')
                subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', str(c), '-o', str(exe)], check=True)
                self.assertEqual(subprocess.run([str(exe)], capture_output=True).returncode == 0, passes, name)

    def test_one_p2p_device_at_a_time(self):
        """Scans beside the access point run from a P2P device (openwrt/patch-iwinfo-ap-scan.py)."""
        source = function((WLAN / 'common/cfg80211.c').read_text(encoding='utf-8'), 'sprd_cfg80211_start_p2p_device')
        guard = '\tif (busy)\n\t\treturn -EBUSY;\n'
        give_back = '\tif (ret)\n\t\tsprd_iface_set_power(hif, false);\n'
        for text in (guard, give_back):
            self.assertEqual(source.count(text), 1)
        with tempfile.TemporaryDirectory() as d:
            for name, body, passes in (('fixed', source, True), ('second-opens', source.replace(guard, '\t(void)busy;\n'), False),
                                       ('power-kept', source.replace(give_back, ''), False)):
                c, exe = Path(d) / (name + '.c'), Path(d) / name
                c.write_text(P2P_HEAD + body + P2P_CASES, encoding='utf-8')
                subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', str(c), '-o', str(exe)], check=True)
                self.assertEqual(subprocess.run([str(exe)], capture_output=True).returncode == 0, passes, name)

    def test_actual_scan_callback_and_old_double_completion(self):
        path = WLAN / 'sc2355/scan.c'
        fixed = path.read_text()
        callback = function(fixed, 'sc2355_scan')
        # Replay the pre-fix rejected-start completion contract as a negative
        # control, independent of Git availability or the current HEAD.
        reject = '''\t\tif (!sc2355_cancel_scan(vif, request))
\t\t\treturn 0; /* Completion or timeout won the reply race. */'''
        assert callback.count(reject) == 1
        old = callback.replace(reject, '''\t\tstruct cfg80211_scan_info info = { 0 };
\t\tcfg80211_scan_done(request, &info);
\t\tsc2355_cancel_scan(vif, request);''')
        def no_core():
            import resource
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        with tempfile.TemporaryDirectory() as d:
            for name, source in [('fixed',callback), ('old',old)]:
                code = HEAD + '\n'.join(function(fixed,n) for n in ('sc2355_cancel_scan','sc2355_scan_cuts_clients_off')) + '\n' + source + CASES
                c = Path(d)/(name+'.c'); c.write_text(code)
                exe = Path(d)/name
                subprocess.run(['cc','-std=gnu11','-Wall','-Wextra','-Werror',
                    '-Wno-unused-parameter','-Wno-unused-function','-Wno-pointer-sign',str(c),'-o',str(exe)],check=True)
                run = subprocess.run([str(exe)],capture_output=True,preexec_fn=no_core)
                if name=='fixed':
                    self.assertEqual(run.returncode,0,run.stderr.decode())
                else:
                    self.assertNotEqual(run.returncode,0,'Old failure path must reproduce duplicate ownership')

    def test_no_scan_from_an_access_point_that_has_clients(self):
        """It finds nothing, and the clients stay associated without data until they join again."""
        text = (WLAN / 'sc2355/scan.c').read_text(encoding='utf-8')
        guard, scan, cancel = (function(text, n) for n in ('sc2355_scan_cuts_clients_off', 'sc2355_scan', 'sc2355_cancel_scan'))
        broken = {'fixed': (None, ''), 'unguarded': ('if (sc2355_scan_cuts_clients_off(vif)) {', 'if (0 && sc2355_scan_cuts_clients_off(vif)) {'),
                  'before-the-start': (' ||\n\t    !vif->wdev.links[0].ap.beacon_interval)', ')'),
                  'itself': (' &&\n\t\t    !ether_addr_equal(da, vif->ndev->dev_addr))', ')'),
                  'another-interface': ('READ_ONCE(hif->peer_entry[i].ctx_id) == vif->ctx_id && ', ''),
                  'group-owner': (' && vif->mode != SPRD_MODE_P2P_GO)', ')')}
        with tempfile.TemporaryDirectory() as d:
            for name, (old, new) in broken.items():
                source = '\n'.join((cancel, guard, scan))
                if old:
                    self.assertEqual(source.count(old), 1, name)
                    source = source.replace(old, new)
                c, exe = Path(d) / (name + '.c'), Path(d) / name
                c.write_text(HEAD + source + AP_SCAN_CASES, encoding='utf-8')
                subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unused-function',
                                '-Wno-pointer-sign', str(c), '-o', str(exe)], check=True)
                self.assertEqual(subprocess.run([str(exe)], capture_output=True).returncode == 0, not old, name)

    def test_scan_metadata_is_initialized_for_all_completion_paths(self):
        for path in (WLAN/'sc2355/scan.c',WLAN/'common/report.c'):
            text=path.read_text()
            self.assertNotIn('struct cfg80211_scan_info info;',text)
            self.assertIn('struct cfg80211_scan_info info = { 0 };',text)


if __name__=='__main__':
    unittest.main()
