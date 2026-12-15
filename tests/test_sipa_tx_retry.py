"""Execute the SIPA ndo_start_xmit path under repeated qdisc retries, and the 5G uplink tail (dikeckaan#577)."""
import os
import subprocess
from pathlib import Path
import unittest

from helpers import TOP
import test_wifi_tx_retry as retry


class SipaRetry(unittest.TestCase):
    run_c = retry.TxRetry.run_c

    def source(self):
        src = Path(os.environ.get('SIPA_TEST_SOURCE', TOP / 'upstream/modules/sprd_modem/sipa_v3')) / 'sipa_eth.c'
        text = src.read_text()
        start = text.index('static netdev_tx_t sipa_eth_start_xmit(')
        body = text[start:text.index('\n}', start) + 2]
        tail_start = text.index('static bool tx_tail')
        tail_end = text.index('\n}\n', text.index('static int sipa_eth_tail(')) + 3
        return text[tail_start:tail_end], body

    def test_busy_retains_packet_and_checksum_until_accepted(self):
        tail, body = self.source()
        code = PRELUDE + tail + body + RETRY_MAIN
        self.run_c(code)
        old_body = body.replace(
            'if (unlikely(skb_cow_head(skb, skb->mac_header == skb->network_header ?\n\t\t\t   ETH_HLEN : 0)))',
            'if (skb->mac_header == skb->network_header && unlikely(skb_cow_head(skb, ETH_HLEN)))')
        self.assertNotEqual(old_body, body)
        with self.assertRaises(subprocess.CalledProcessError) as old:
            self.run_c(code.replace(body, old_body))
        # The first cloned packet with an Ethernet header gets its checksum cleared
        # through the shared head, before the COW-failure step is reached.
        self.assertEqual(old.exception.returncode, 3)

    def test_uplink_tail_for_lengths_8_mod_16(self):
        tail, body = self.source()
        code = PRELUDE + tail + body + TAIL_MAIN
        self.run_c(code)
        # Each rule the matrix holds the driver to, taken out on its own, must fail it.
        mutations = {
            'tail switched the wrong way': (body, 'if (tx_tail) {', 'if (!tx_tail) {'),
            'tail kept on a retry': (body, '__skb_trim(skb, skb->len - tail);', ';'),
            'tail not counted': (body, 'if (tail)\n\t\ttx_tail_count++;', ''),
            'header past the data': (tail, 'noff < 0 || ', ''),
            'tail counted as traffic': (body, 'len = skb->len - tail;', 'len = skb->len;'),
            'tail on every residue': (tail, '(iplen & 15) != 8 ||', ''),
            'tail after padding': (tail, ' || noff + iplen != skb->len', ''),
            'shared tail': (tail, '(skb_cloned(skb) || skb_tailroom(skb) < 4)', '(skb_tailroom(skb) < 4)'),
        }
        for name, (part, old, new) in mutations.items():
            with self.subTest(name):
                self.assertIn(old, part)
                with self.assertRaises(subprocess.CalledProcessError):
                    self.run_c(code.replace(part, part.replace(old, new)))


PRELUDE = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <arpa/inet.h>
typedef uint16_t __sum16;
typedef int netdev_tx_t;
#define DEV_ON 1
#define NETDEV_TX_OK 0
#define NETDEV_TX_BUSY 16
#define CHECKSUM_PARTIAL 1
#define ETH_P_IP 0x800
#define ETH_P_IPV6 0x86dd
#define ETH_HLEN 14
#define NEXTHDR_TCP IPPROTO_TCP
#define NEXTHDR_UDP IPPROTO_UDP
#define likely(x) (x)
#define unlikely(x) (x)
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)
#define pr_err_ratelimited(...) ((void)0)
#define module_param(name, type, perm)
#define MODULE_PARM_DESC(name, text)
#define GFP_ATOMIC 0
#define spin_lock_irqsave(lock, flags) ((void)(lock), (flags)=0x55)
#define spin_unlock_irqrestore(lock, flags) ((void)(lock), assert((flags)==0x55))
static int queue_lock;
/* Allows the same harness to demonstrate failure of the original function. */
static unsigned long queue_lock_flags __attribute__((unused));
/* The real header layouts: the tail reads the IP lengths. */
struct iphdr { uint8_t ihl_version, tos; uint16_t tot_len, id, frag_off; uint8_t ttl, protocol; uint16_t check; uint32_t saddr, daddr; };
struct ipv6hdr { uint32_t flow; uint16_t payload_len; uint8_t nexthdr, hop_limit, saddr[16], daddr[16]; };
struct tcphdr { __sum16 check; };
struct udphdr { __sum16 check; };
struct sk_buff {
    unsigned char storage[256], *head, *data;
    unsigned int len, mac_header, network_header, transport_header;
    unsigned short protocol;
    int ip_summed, cloned;
    unsigned int size; /* of the buffer at head; 0 is the 256 bytes of storage or the sibling's copy */
};
#define ip_hdr(s) ((struct iphdr *)((s)->head+(s)->network_header))
#define ipv6_hdr(s) ((struct ipv6hdr *)((s)->head+(s)->network_header))
#define tcp_hdr(s) ((struct tcphdr *)((s)->head+(s)->transport_header))
#define udp_hdr(s) ((struct udphdr *)((s)->head+(s)->transport_header))
struct net_device_stats {
    unsigned long tx_dropped,tx_errors,tx_packets,tx_bytes;
};
struct sipa_eth_init_data { int src_id,netid; };
struct sipa_eth {
    struct sipa_eth_init_data *pdata;
    struct net_device_stats *stats;
    int state,nic_id;
};
struct net_device { struct sipa_eth *priv; };
static void *netdev_priv(struct net_device *d) { return d->priv; }
static int linear_fail, cow_fail, frees, result, pushed, flow_requests, queue_stops;
static unsigned char *original_data;
static unsigned int original_len;
static __sum16 *check_to_zero;
static unsigned char *sibling;
static unsigned char sibling_original[256];
static int skb_linearize(struct sk_buff *s) { return linear_fail; }
static void dev_kfree_skb_any(struct sk_buff *s) { ++frees; }
static unsigned int skb_headroom(struct sk_buff *s) { return s->data-s->head; }
static int skb_cow_head(struct sk_buff *s,unsigned int n) {
    if(cow_fail)return cow_fail;
    if(s->cloned) {
        unsigned data_offset=s->data-s->head;
        unsigned checksum_offset=check_to_zero?(unsigned char *)check_to_zero-s->head:0;
        memcpy(s->storage,s->head,sizeof(s->storage));s->head=s->storage;s->data=s->head+data_offset;
        original_data=s->data;
        if(check_to_zero)check_to_zero=(__sum16 *)(s->head+checksum_offset);
        s->cloned=0;
    }
    unsigned room=skb_headroom(s);
    if(room<n) {
        unsigned delta=n-room;memmove(s->data+delta,s->data,s->len);
        s->data+=delta;s->mac_header+=delta;s->network_header+=delta;s->transport_header+=delta;
    }
    return 0;
}
static void skb_push(struct sk_buff *s,unsigned int n) {
    assert(skb_headroom(s)>=n);s->data-=n;s->len+=n;
}
static __attribute__((unused)) void skb_pull_inline(struct sk_buff *s,unsigned int n) {
    assert(s->len>=n);s->data+=n;s->len-=n;
}
static int expand_fail, expands;
static unsigned char expanded[512];
static unsigned int skb_size(struct sk_buff *s) { return s->size?s->size:256; }
static __attribute__((unused)) int skb_network_offset(struct sk_buff *s) { return (int)s->network_header-(int)(s->data-s->head); }
static __attribute__((unused)) int skb_cloned(struct sk_buff *s) { return s->cloned; }
static __attribute__((unused)) unsigned int skb_tailroom(struct sk_buff *s) { return skb_size(s)-(s->data-s->head)-s->len; }
/* Marked unused: the mutation checks take single call sites out. */
/* A private copy of the head with at least ntail bytes after the data; offsets are kept. */
static __attribute__((unused)) int pskb_expand_head(struct sk_buff *s,int nhead,int ntail,int gfp) {
    if(expand_fail)return expand_fail;
    assert(nhead==0 && ntail>0);
    unsigned data_offset=s->data-s->head,used=data_offset+s->len;
    unsigned char *to=used+ntail<=sizeof(s->storage)?s->storage:expanded;
    if(to!=s->head)memmove(to,s->head,used);
    s->head=to;s->data=to+data_offset;s->size=to==expanded?sizeof(expanded):0;s->cloned=0;++expands;
    return 0;
}
static __attribute__((unused)) unsigned char *skb_put(struct sk_buff *s,unsigned int n) {
    assert(!s->cloned && skb_tailroom(s)>=n);unsigned char *p=s->data+s->len;s->len+=n;return p;
}
static __attribute__((unused)) void __skb_trim(struct sk_buff *s,unsigned int len) { assert(len<=s->len);s->len=len; }
/* The tail matrix looks at the buffer the IPA gets instead of the retry assertions below. */
static int (*nic_hook)(struct sk_buff *s);
static int sipa_nic_tx(int nic,int src,int netid,struct sk_buff *s) {
    if (nic_hook) return nic_hook(s);
    assert(s->data==original_data-(pushed?ETH_HLEN:0));
    assert(s->len==original_len+(pushed?ETH_HLEN:0));
    if (check_to_zero) assert(*check_to_zero==0);
    /* Exit 3 names a write through the head shared with the clone's sibling. */
    if (sibling && memcmp(sibling,sibling_original,256)) _exit(3);
    return result;
}
static int sipa_nic_check_flow_ctrl(int nic) { return 1; }
static void netif_stop_queue(struct net_device *d) { ++queue_stops; }
static void sipa_nic_trigger_flow_ctrl_work(int nic,int error) {
    assert(error<0);++flow_requests;
}
'''

RETRY_MAIN = r'''
int main(void) {
    for (int clone=1;clone>=0;clone--)
    for (int raw=1;raw>=0;raw--)
    for (int v6=0;v6<2;v6++)
    for (int udp=0;udp<2;udp++)
    for (int partial=1;partial>=0;partial--) {
        struct net_device_stats stats={0};
        struct sipa_eth_init_data pdata={6,0};
        struct sipa_eth eth={&pdata,&stats,DEV_ON,0};
        struct net_device dev={&eth};
        struct sk_buff skb;
        memset(&skb,0,sizeof(skb));memset(skb.storage,0xa5,sizeof(skb.storage));
        skb.head=skb.storage;skb.data=skb.storage+(raw?64:50);
        skb.len=raw?64:78;skb.mac_header=raw?64:50;skb.network_header=64;
        skb.transport_header=v6?104:84;
        skb.protocol=htons(v6?ETH_P_IPV6:ETH_P_IP);
        skb.ip_summed=partial;
        if(v6)ipv6_hdr(&skb)->nexthdr=udp?IPPROTO_UDP:IPPROTO_TCP;
        else ip_hdr(&skb)->protocol=udp?IPPROTO_UDP:IPPROTO_TCP;
        tcp_hdr(&skb)->check=0x1234;
        unsigned char shared[256];sibling=NULL;
        if(clone) {
            memcpy(shared,skb.storage,256);memcpy(sibling_original,shared,256);sibling=shared;
            skb.head=shared;skb.data=shared+(raw?64:50);skb.cloned=1;
        }
        original_data=skb.data;original_len=skb.len;pushed=raw;
        check_to_zero=partial?&tcp_hdr(&skb)->check:NULL;
        unsigned char original[256];memcpy(original,skb.storage,sizeof(original));
        int free_before=frees;
        for (int retry=0;retry<50;retry++) {
            result=retry%2 ? -EAGAIN:-EINPROGRESS;
            assert(sipa_eth_start_xmit(&skb,&dev)==NETDEV_TX_BUSY);
            assert(skb.data==original_data && skb.len==original_len);
            assert(!memcmp(original,skb.storage,sizeof(original)));
            assert(frees==free_before && stats.tx_packets==0);
        }
        result=0;
        assert(sipa_eth_start_xmit(&skb,&dev)==NETDEV_TX_OK);
        assert(stats.tx_packets==1 && stats.tx_bytes==original_len);
        assert(stats.tx_errors==0 && frees==free_before);
        assert(skb.data==original_data-(raw?ETH_HLEN:0));

        /* A consumed skb must not be offered to qdisc again. */
        linear_fail=-ENOMEM;
        assert(sipa_eth_start_xmit(&skb,&dev)==NETDEV_TX_OK);
        assert(frees==free_before+1 && stats.tx_dropped==1);
        linear_fail=0;cow_fail=-ENOMEM;
        assert(sipa_eth_start_xmit(&skb,&dev)==NETDEV_TX_OK);
        assert(frees==free_before+2 && stats.tx_dropped==2);
        cow_fail=0;eth.state=0;
        assert(sipa_eth_start_xmit(&skb,&dev)==NETDEV_TX_OK);
        assert(frees==free_before+3 && stats.tx_dropped==3);
    }
    assert(flow_requests==32*50 && queue_stops==32*50);
    sibling=NULL;
    for(unsigned room=0;room<64;room++) {
        struct net_device_stats stats={0};struct sipa_eth_init_data pd={0};
        struct sipa_eth eth={&pd,&stats,DEV_ON,0};struct net_device dev={&eth};
        struct sk_buff s={0};s.head=s.storage;s.data=s.head+room;s.len=64;
        s.mac_header=s.network_header=room;s.transport_header=room+20;
        memset(s.data,0x5a,64);check_to_zero=NULL;pushed=1;
        original_data=s.head+(room<14?14:room);original_len=64;
        for(int retry=0;retry<16;retry++) {
            result=retry&1?-EAGAIN:-EINPROGRESS;
            assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_BUSY);
            assert(s.data==original_data && s.len==64);
            for(unsigned i=0;i<64;i++)assert(s.data[i]==0x5a);
        }
        int before=frees;result=-EIO;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK);
        assert(frees==before+1 && stats.tx_dropped==1 && stats.tx_errors==1);
        cow_fail=-ENOMEM;before=frees;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK && frees==before+1);
        cow_fail=0;
    }
    return 0;
}
'''

TAIL_MAIN = r'''
static unsigned int seen_len, seen_calls;
static unsigned char seen_tail[4];
static int nic_result;
static int record(struct sk_buff *s) {
    seen_len=s->len;memcpy(seen_tail,s->data+s->len-4,4);++seen_calls;
    return nic_result;
}
/* raw: the IP packet alone (data at the network header, 64 bytes in); otherwise behind a 14-byte Ethernet header. */
static void build(struct sk_buff *s,int raw,int v6,unsigned iplen,unsigned padding,unsigned short protocol) {
    memset(s,0,sizeof(*s));memset(s->storage,0x5a,sizeof(s->storage));
    s->head=s->storage;s->data=s->storage+(raw?64:50);
    s->mac_header=raw?64:50;s->network_header=64;s->transport_header=64+(v6?40:20);
    s->protocol=htons(protocol);
    if(v6) { ipv6_hdr(s)->payload_len=htons(iplen-40);ipv6_hdr(s)->nexthdr=IPPROTO_UDP; }
    else { ip_hdr(s)->tot_len=htons(iplen);ip_hdr(s)->protocol=IPPROTO_UDP; }
    s->len=(raw?0:ETH_HLEN)+iplen+padding;
}
int main(void) {
    nic_hook=record;
    struct net_device_stats stats;struct sipa_eth_init_data pdata={6,0};
    struct sipa_eth eth={&pdata,&stats,DEV_ON,0};struct net_device dev={&eth};
    struct sk_buff s;unsigned char shared[256],shared_copy[256];
    for (int on=1;on>=0;on--)
    for (int raw=1;raw>=0;raw--)
    for (int v6=0;v6<2;v6++)
    for (unsigned iplen=v6?40:20;iplen<=160;iplen++)
    for (unsigned padding=0;padding<=2;padding+=2)
    for (int room=0;room<3;room++) { /* 0: tailroom, 1: cloned head, 2: no tailroom */
        tx_tail=on;memset(&stats,0,sizeof(stats));
        build(&s,raw,v6,iplen,padding,v6?ETH_P_IPV6:ETH_P_IP);
        if(room==1) { memcpy(shared,s.storage,256);memcpy(shared_copy,shared,256);
            s.head=shared;s.data=shared+(raw?64:50);s.cloned=1; }
        if(room==2) s.size=(s.data-s.head)+s.len+2;
        unsigned frame=(raw?0:ETH_HLEN)+iplen+padding;
        int want=on && !padding && (iplen&15)==8;
        unsigned long count=tx_tail_count;int expanded_before=expands;
        nic_result=0;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK);
        assert(seen_len==ETH_HLEN+iplen+padding+(want?4:0));
        if(want) assert(!memcmp(seen_tail,"\0\0\0\0",4));
        assert(tx_tail_count==count+want);
        /* The IP header, and so the length the far end sees, is untouched. */
        if(v6) assert(ntohs(ipv6_hdr(&s)->payload_len)==iplen-40);
        else assert(ntohs(ip_hdr(&s)->tot_len)==iplen);
        assert(stats.tx_packets==1 && stats.tx_bytes==frame && stats.tx_dropped==0);
        if(room==1) assert(!memcmp(shared,shared_copy,256));
        if(room==2) assert(expands==expanded_before+want);
    }
    /* Neither another protocol nor a header shorter than IP gets a tail. */
    tx_tail=1;
    for (unsigned iplen=20;iplen<=160;iplen++) {
        unsigned long count=tx_tail_count;
        build(&s,0,0,iplen,0,0x0806);
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK && seen_len==ETH_HLEN+iplen && tx_tail_count==count);
    }
    build(&s,1,0,24,0,ETH_P_IP);s.len=8;
    assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK && seen_len==ETH_HLEN+8);
    /* A BUSY retry gets the same packet back, decides again and sends exactly one tail. */
    for (int raw=1;raw>=0;raw--) {
        memset(&stats,0,sizeof(stats));build(&s,raw,0,120,0,ETH_P_IP);
        unsigned char *data=s.data;unsigned len=s.len;unsigned long count=tx_tail_count;
        for (int retry=0;retry<6;retry++) {
            nic_result=retry&1?-EAGAIN:-EINPROGRESS;
            assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_BUSY);
            assert(seen_len==ETH_HLEN+124 && !memcmp(seen_tail,"\0\0\0\0",4));
            assert(s.data==data && s.len==len && tx_tail_count==count);
        }
        nic_result=0;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK && seen_len==ETH_HLEN+124);
        assert(tx_tail_count==count+1 && stats.tx_packets==1 && stats.tx_bytes==len);
        /* A packet the IPA refuses for good is dropped and was never sent with a tail. */
        build(&s,raw,0,120,0,ETH_P_IP);count=tx_tail_count;int before=frees;nic_result=-EIO;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK);
        assert(frees==before+1 && stats.tx_errors==1 && tx_tail_count==count);
    }
    /* A tail on a packet that is then dropped is not counted. */
    build(&s,1,0,120,0,ETH_P_IP);
    {
        unsigned long count=tx_tail_count;int before=frees;unsigned calls=seen_calls;cow_fail=-ENOMEM;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK);
        assert(frees==before+1 && tx_tail_count==count && seen_calls==calls);
        cow_fail=0;
    }
    /* A cloned packet is made private once; its retries reuse that copy and the sibling stays untouched. */
    build(&s,0,0,120,0,ETH_P_IP);memcpy(shared,s.storage,256);memcpy(shared_copy,shared,256);
    s.head=shared;s.data=shared+50;s.cloned=1;
    {
        unsigned long count=tx_tail_count;unsigned len=s.len;
        for (int retry=0;retry<4;retry++) {
            nic_result=-EAGAIN;
            assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_BUSY);
            assert(s.len==len && s.head==s.storage && seen_len==ETH_HLEN+124 && !memcmp(seen_tail,"\0\0\0\0",4));
        }
        nic_result=0;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK && tx_tail_count==count+1);
        assert(!memcmp(shared,shared_copy,256));
    }
    /* Data past the network header (not seen in ndo_start_xmit) is left alone. */
    build(&s,1,0,120,0,ETH_P_IP);s.data=s.head+70;s.len=114;
    {
        unsigned long count=tx_tail_count;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK && seen_len==ETH_HLEN+114 && tx_tail_count==count);
    }
    /* No memory for a private tail: the packet is dropped, the clone's sibling untouched. */
    build(&s,0,0,120,0,ETH_P_IP);memcpy(shared,s.storage,256);memcpy(shared_copy,shared,256);
    s.head=shared;s.data=shared+50;s.cloned=1;
    memset(&stats,0,sizeof(stats));
    {
        unsigned long count=tx_tail_count;int before=frees;unsigned calls=seen_calls;expand_fail=-ENOMEM;
        assert(sipa_eth_start_xmit(&s,&dev)==NETDEV_TX_OK);
        assert(frees==before+1 && stats.tx_dropped==1 && tx_tail_count==count && seen_calls==calls);
        assert(!memcmp(shared,shared_copy,256));
        expand_fail=0;
    }
    return 0;
}
'''
