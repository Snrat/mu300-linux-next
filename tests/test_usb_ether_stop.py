"""The USB network port's interface goes down and up while the host is connected: its endpoints must not.

eth_stop() in u_ether.c disabled and enabled the bulk endpoints of a port the host was reading. The host takes the gap
for a broken endpoint, and Windows' NCM driver never reads it again: an M3 then received and could not send until its
cable was pulled. The MU300 kernel gets upstream/patches/<series>/0046, the Pro kernel the same edit from its
apply_overlay.py. Both are applied here to the functions as 6.18.71 has them and must give the same text; those
functions then run against a model of a host that behaves so. The model is no USB controller: what a real host does is
a hardware check.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
NAME = 'drivers/usb/gadget/function/u_ether.c'
PATCHES = TOP / 'upstream/patches'
PATCH = '0046-usb-gadget-u_ether-endpoints-outlive-the-interface.patch'
OVERLAY = TOP / 'platforms/ums9632/devices/u30pro/native/kernel/ums9632/apply_overlay.py'
SOURCE = (TOP / 'tests/fixtures/u_ether-6.18.71.c').read_text(encoding='utf-8')

MODEL = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned gfp_t; typedef int netdev_tx_t;
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define list_first_entry(h,t,m) container_of((h)->next,t,m)
#define max_t(t,a,b) ((t)(a)>(t)(b)?(t)(a):(t)(b))
#define likely(x) (x)
#define fallthrough __attribute__((fallthrough))
#define netdev_dbg(...) ((void)0)
#define netdev_vdbg(...) ((void)0)
#define spin_lock_irqsave(l,f) (assert(!*(l)),*(l)=1,(f)=0)
#define spin_unlock_irqrestore(l,f) (assert(*(l)),*(l)=0,(void)(f))
#define spin_lock_irq(l) (assert(!*(l)),*(l)=1)
#define spin_unlock_irq(l) (assert(*(l)),*(l)=0)
#define spin_lock(l) spin_lock_irq(l)
#define spin_unlock(l) spin_unlock_irq(l)
enum {GFP_ATOMIC, GFP_KERNEL, NETDEV_TX_OK=0, NETDEV_TX_BUSY=16, NET_IP_ALIGN=2, RX_EXTRA=20, ETH_HLEN=14,
      GETHER_MAX_ETH_FRAME_LEN=15000, WORK_RX_MEMORY=0, USB_CDC_PACKET_TYPE_PROMISCUOUS=1,
      USB_CDC_PACKET_TYPE_BROADCAST=2, USB_CDC_PACKET_TYPE_ALL_MULTICAST=4};
struct list_head {struct list_head *next,*prev;};
static void init_list(struct list_head *h){h->next=h->prev=h;}
static int list_empty(struct list_head *h){return h->next==h;}
static void list_add(struct list_head *e,struct list_head *h){e->next=h->next;e->prev=h;h->next->prev=e;h->next=e;}
static void list_add_tail(struct list_head *e,struct list_head *h){list_add(e,h->prev);}
static void list_del(struct list_head *e){e->prev->next=e->next;e->next->prev=e->prev;e->next=e->prev=NULL;}
#define list_del_init(e) list_del(e)
static int length_of(struct list_head *h){int n=0;for(struct list_head *e=h->next;e!=h;e=e->next)n++;return n;}
struct ethhdr {u8 raw[14];};
struct net_device; struct usb_ep; struct gether;
struct sk_buff {struct sk_buff *next; u8 *data; int len,protocol; u8 room[128];};
static int buffers;                                            /* alive: a leak or a second free shows */
static struct sk_buff *skb_new(void){struct sk_buff *s=calloc(1,sizeof(*s));s->data=s->room;buffers++;return s;}
static void dev_kfree_skb_any(struct sk_buff *s){assert(s);buffers--;free(s);}
#define dev_consume_skb_any(s) dev_kfree_skb_any(s)
#define __netdev_alloc_skb(net,size,flags) ((void)(size),(void)(flags),skb_new())
static void skb_reserve(struct sk_buff *s,int n){s->data+=n;}
static void skb_put(struct sk_buff *s,int n){s->len+=n;}
struct sk_buff_head {struct sk_buff *first;};
static void skb_queue_tail(struct sk_buff_head *h,struct sk_buff *s){struct sk_buff **p=&h->first;while(*p)p=&(*p)->next;*p=s;s->next=NULL;}
static struct sk_buff *skb_dequeue(struct sk_buff_head *h){struct sk_buff *s=h->first;if(s)h->first=s->next;return s;}
struct usb_endpoint_descriptor {int unused;};
struct usb_request {struct list_head list;void *buf,*context;void (*complete)(struct usb_ep *,struct usb_request *);
                    int zero,length,status,actual;};
struct usb_ep {const char *name;int maxpacket;void *driver_data;const struct usb_endpoint_descriptor *desc;
               bool enabled,given_up;struct list_head queued;};
struct usb_gadget {bool quirk_ep_out_aligned_size;};
struct gether {struct usb_ep *in_ep,*out_ep;u16 cdc_filter;bool is_suspend,supports_multi_frame,is_fixed;
               int fixed_in_len,fixed_out_len,header_len;void (*open)(struct gether *),(*close)(struct gether *);};
struct net_device {void *priv;int mtu;bool running,carrier,stopped;
    struct {long tx_errors,tx_bytes,tx_packets,tx_dropped,rx_errors,rx_length_errors,rx_over_errors,rx_packets,rx_bytes;} stats;};
struct eth_dev {int lock,req_lock,tx_qlen;struct gether *port_usb;struct net_device *net;struct usb_gadget *gadget;
    struct list_head tx_reqs,rx_reqs;struct sk_buff_head rx_frames;bool zlp,no_skb_reserve;
    struct sk_buff *(*wrap)(struct gether *,struct sk_buff *);
    int (*unwrap)(struct gether *,struct sk_buff *,struct sk_buff_head *);};
static void *netdev_priv(struct net_device *n){return n->priv;}
static bool netif_running(struct net_device *n){return n->running;}
static bool netif_carrier_ok(struct net_device *n){return n->carrier;}
static void netif_stop_queue(struct net_device *n){n->stopped=true;}
static void netif_start_queue(struct net_device *n){n->stopped=false;}
static void netif_wake_queue(struct net_device *n){n->stopped=false;}
static void netif_trans_update(struct net_device *n){(void)n;}
static void atomic_inc(int *p){++*p;} static void atomic_dec(int *p){--*p;}
static __attribute__((unused)) void atomic_set(int *p,int n){*p=n;}
static bool is_multicast_ether_addr(u8 *p){return *p&1;} static bool is_broadcast_ether_addr(u8 *p){return *p==255;}
static int ether_wakeup_host(struct gether *p){(void)p;return 0;}
static int eth_type_trans(struct sk_buff *s,struct net_device *n){(void)s;(void)n;return 8;}
static int received,retries;
static int netif_rx(struct sk_buff *s);
static void defer_kevent(struct eth_dev *d,int w){(void)d;(void)w;retries++;}
/* The controller, and a host that always has a read pending and gives up an endpoint that does not answer. */
static int usb_ep_queue(struct usb_ep *ep,struct usb_request *r,gfp_t f){(void)f;if(!ep->enabled)return -ESHUTDOWN;
    r->status=-EINPROGRESS;list_add_tail(&r->list,&ep->queued);return 0;}
static bool finish(struct usb_ep *ep,int status,int actual){if(list_empty(&ep->queued))return false;
    struct usb_request *r=list_first_entry(&ep->queued,struct usb_request,list);list_del(&r->list);
    r->status=status;r->actual=actual;r->complete(ep,r);return true;}
static __attribute__((unused)) int usb_ep_disable(struct usb_ep *ep){ep->enabled=false;ep->desc=NULL;ep->given_up=true;while(finish(ep,-ESHUTDOWN,0)){}return 0;}
static __attribute__((unused)) int usb_ep_enable(struct usb_ep *ep){assert(ep->desc);ep->enabled=true;return 0;}
static bool host_reads(struct usb_ep *in){return !in->given_up && finish(in,0,60);}
static bool host_sends(struct usb_ep *out){return finish(out,0,60);}
'''

SCENES = r'''
static struct net_device net; static struct usb_gadget gadget; static struct eth_dev dev;
static const struct usb_endpoint_descriptor descriptor; static struct usb_ep in,out; static struct gether port;
static struct usb_request requests[2*N]; static int told_up,told_down;
static int netif_rx(struct sk_buff *s){if(net.running)received++;dev_kfree_skb_any(s);return 0;}
static void link_up(struct gether *p){(void)p;told_up++;} static void link_down(struct gether *p){(void)p;told_down++;}
static void setup(void){
    memset(&net,0,sizeof net);memset(&dev,0,sizeof dev);memset(&port,0,sizeof port);received=retries=told_up=told_down=0;
    in=(struct usb_ep){.name="in",.maxpacket=512,.driver_data=&dev,.desc=&descriptor,.enabled=true};out=in;out.name="out";
    init_list(&in.queued);init_list(&out.queued);init_list(&dev.tx_reqs);init_list(&dev.rx_reqs);
    port=(struct gether){.in_ep=&in,.out_ep=&out,.cdc_filter=USB_CDC_PACKET_TYPE_PROMISCUOUS,.open=link_up,.close=link_down};
    net.priv=&dev;net.mtu=1500;net.carrier=true;net.stopped=true;dev.net=&net;dev.gadget=&gadget;dev.port_usb=&port;dev.zlp=true;
    for(int i=0;i<2*N;i++)list_add_tail(&requests[i].list,i<N?&dev.tx_reqs:&dev.rx_reqs);
}
static void up(void){net.running=true;assert(!eth_open(&net));}             /* as __dev_open() and __dev_close() */
static void down(void){net.running=false;assert(!eth_stop(&net));}
static bool sends(void){if(net.stopped)return false;                        /* the stack leaves a stopped queue alone */
    struct sk_buff *s=skb_new();skb_put(s,60);int r=eth_start_xmit(s,&net);
    assert(r==NETDEV_TX_OK&&"called with no request left");return true;}
static void whole(void){                                                    /* no request lost or listed twice */
    assert(length_of(&dev.tx_reqs)+length_of(&in.queued)==N && length_of(&dev.rx_reqs)+length_of(&out.queued)==N);
    assert(buffers==length_of(&in.queued)+length_of(&out.queued));}
int main(int argc,char **argv){
    char scene=argc>1?*argv[1]:0;setup();up();
    assert(!net.stopped&&length_of(&out.queued)==N&&told_up==1);
    if(scene=='h'){                     /* the host goes on reading and writing across a stop and a start */
        assert(sends()&&host_reads(&in)&&host_sends(&out)&&received==1);
        down();whole();up();whole();
        assert(told_down==1&&told_up==2);
        assert(host_sends(&out)&&received==2);
        assert(sends());assert(host_reads(&in)&&"the host no longer reads");
    }else if(scene=='d'){               /* down: what was sent arrives, what comes in is dropped, then nothing is taken */
        assert(sends());down();
        assert(host_reads(&in)&&net.stats.tx_errors==0);
        for(int i=0;i<N;i++)assert(host_sends(&out));
        assert(!host_sends(&out)&&!received&&length_of(&dev.rx_reqs)==N);whole();
        up();assert(length_of(&out.queued)==N&&host_sends(&out)&&received==1&&sends()&&host_reads(&in));
    }else if(scene=='f'){               /* every request is on its way to a host that does not read */
        for(int i=0;i<N;i++)assert(sends());
        assert(net.stopped&&!sends());down();up();
        assert(net.stopped&&"opened with no request left");
        assert(host_reads(&in)&&!net.stopped&&sends());
        while(host_reads(&in)){}
        assert(dev.tx_qlen==0&&net.stats.tx_packets==N+1);
    }else if(scene=='u'){               /* unplugged while down: nothing stays with the controller */
        assert(sends());down();dev.port_usb=NULL;net.carrier=false;usb_ep_disable(&in);usb_ep_disable(&out);
        assert(length_of(&dev.tx_reqs)==N&&length_of(&dev.rx_reqs)==N&&dev.tx_qlen==0);whole();
        up();assert(list_empty(&out.queued)&&retries==0);down();whole();
    }else{                              /* any order of all of it */
        unsigned x=7;
        for(int i=0;i<200000;i++){x=x*1103515245+12345;
            switch(x>>16&7){case 0:if(net.running)down();else up();break;
            case 1:case 2:case 3:if(net.running)sends();break;case 4:case 5:host_reads(&in);break;default:host_sends(&out);}
            whole();assert(dev.tx_qlen==length_of(&in.queued));}
        if(!net.running)up();
        while(host_reads(&in)){}
        assert(sends()&&host_reads(&in)&&!in.given_up&&net.stats.tx_errors==0);
    }
    whole();return 0;
}
'''


def function(text, start):
    a = text.index(start)
    return text[a:text.index('\n}\n', a) + 3]


class EtherStop(unittest.TestCase):
    def patched(self, folder, series='6.18', source=SOURCE):
        path = Path(folder) / NAME
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding='utf-8', newline='\n')
        subprocess.run(['patch', '-p1', '--fuzz=0', '-s', '-i', str(PATCHES / series / PATCH)], cwd=folder, check=True)
        return path.read_text(encoding='utf-8')

    def overlay(self, tree):
        """the Pro's own helper and its lines for this file"""
        text = OVERLAY.read_text(encoding='utf-8')
        begin = text.index("n='" + NAME + "'\n")
        exec(re.search(r'(?ms)^def edit_once\(.*?\n(?=\S)', text)[0] + text[begin:text.index("print('PORT_OVERLAY_APPLIED'", begin)],
             {'TREE': Path(tree)})

    @unittest.skipUnless(shutil.which('patch'), 'needs patch')
    def test_both_kernels_get_the_same_edit_once(self):
        with tempfile.TemporaryDirectory() as t:
            a, b = Path(t) / 'mu300', Path(t) / 'pro'
            want = self.patched(a)
            (b / NAME).parent.mkdir(parents=True)
            (b / NAME).write_text(SOURCE, encoding='utf-8', newline='\n')
            for _ in range(2):                                  # a prepared tree is edited again at every build
                self.overlay(b)
                self.assertEqual((b / NAME).read_text(encoding='utf-8'), want)
            self.assertNotIn('usb_ep_', function(want, 'static int eth_stop('))

    @unittest.skipUnless(shutil.which('patch'), 'needs patch')
    def test_the_7_3_copy_makes_the_same_edit(self):
        old = SOURCE.replace('netdev_vdbg(dev->net, "%s\\n"', 'VDBG(dev, "%s\\n"').replace('netdev_dbg(dev->net, "%s\\n"', 'DBG(dev, "%s\\n"')
        old = re.sub(r'\tnetdev_dbg\(dev->net, "stop stats.*?\);\n', lambda _: (
            '\tDBG(dev, "stop stats: rx/tx %ld/%ld, errs %ld/%ld\\n",\n'
            '\t\tdev->net->stats.rx_packets, dev->net->stats.tx_packets,\n'
            '\t\tdev->net->stats.rx_errors, dev->net->stats.tx_errors\n\t\t);\n'), old, flags=re.S)
        old = old.replace('netdev_dbg(dev->net, "host still', 'DBG(dev, "host still')
        with tempfile.TemporaryDirectory() as t:
            new, want = self.patched(Path(t) / '7.3', '7.3', old), self.patched(Path(t) / '6.18')
        for name in ('static void eth_start(', 'static int eth_stop('):
            code = [re.sub(r'\t(netdev_v?dbg|V?DBG)\(.*?\);\n', '', function(text, name), flags=re.S) for text in (new, want)]
            self.assertEqual(*code)

    @unittest.skipUnless(shutil.which('patch') and shutil.which('cc'), 'needs patch and a C compiler')
    def test_the_host_keeps_reading(self):
        with tempfile.TemporaryDirectory() as t:
            for label, text in (('new', self.patched(Path(t) / 'tree')), ('old', SOURCE)):
                code = MODEL + '#define N 4\nstatic void rx_complete(struct usb_ep *ep, struct usb_request *req);\n' + text + SCENES
                (Path(t) / f'{label}.c').write_text(code, encoding='utf-8')
                subprocess.run(['cc', '-std=gnu11', '-O1', '-g', '-Wall', '-Werror', '-Wno-unused-function', '-fsanitize=address,undefined',
                                '-fno-sanitize-recover=undefined', f'{t}/{label}.c', '-o', f'{t}/{label}'], check=True)
            for scene in ('host', 'down', 'full', 'unplugged', 'random'):
                r = subprocess.run([f'{t}/new', scene], capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, scene + ': ' + r.stderr[-1500:])
            # 6.18.71 as it is: the port that could only receive
            r = subprocess.run([f'{t}/old', 'host'], capture_output=True, text=True, timeout=60)
            self.assertIn('the host no longer reads', r.stderr)


if __name__ == '__main__':
    unittest.main()
