# leak.py STOPFILE: asks two internet servers for an echo 50 times a second, IPv4 and IPv6, until STOPFILE is there; says
# how many answers came
import os
import select
import socket
import sys
import time

s4, s6 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
got = sent = lost = 0
first, last, start = None, None, time.time()
while not os.path.exists(sys.argv[1]):
    for s, address in ((s4, '203.0.113.10'), (s6, '2001:db8:100::10')):
        try:
            s.sendto(b'x', (address, 5000))
            sent += 1
        except OSError:
            lost += 1
    end = time.time() + 0.02
    while (wait := end - time.time()) > 0:
        for s in select.select([s4, s6], [], [], wait)[0]:
            try:
                s.recv(100)
                got += 1
                last = time.time() - start
                first = first or last
            except OSError:
                pass
print('%d answers, sent %d, not sent %d, %.0f s%s' % (got, sent, lost, time.time() - start,
                                                      ', from %.1f to %.1f s' % (first, last) if first else ''))
