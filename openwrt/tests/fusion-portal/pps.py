"""What one forwarded packet of 1200 bytes costs the whole machine, in instructions, the sender's part included.

    pps.py serve ADDR PORT | pps.py ask ADDR PORT down|up COUNT

The machine's clock counts instructions, 2 ns each (cost.sh). Nobody reads the packets, so that the receiver adds no
scheduling."""
import os
import socket
import sys
import time

RESULT = '/tmp/pps'
mode, host, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
family = socket.AF_INET6 if ':' in host else socket.AF_INET


def cost(s, address, count):
    for _ in range(500):
        s.sendto(b'u' * 1200, address)
    data, start = b'u' * 1200, time.monotonic_ns()
    for _ in range(count):
        s.sendto(data, address)
    return (time.monotonic_ns() - start) / 2 / count


s = socket.socket(family, socket.SOCK_DGRAM)
if mode == 'serve':
    s.bind((host, port))
    while True:
        data, asker = s.recvfrom(2000)
        if not data.startswith(b'go'):
            continue
        _, way, count = data.split()
        for _ in range(20):
            s.sendto(b'warm', asker)      # both directions seen: the flow is offloaded
        found = cost(s, asker, int(count)) if way == b'down' else 0
        time.sleep(0.05)
        with open(RESULT, 'w') as f:
            f.write('%.0f' % found)
way, count = sys.argv[4], int(sys.argv[5])
if os.path.exists(RESULT):
    os.unlink(RESULT)
s.settimeout(5)
s.sendto(b'go %s %d' % (way.encode(), count), (host, port))
s.recv(2000)
while not os.path.exists(RESULT):
    time.sleep(0.05)
time.sleep(0.05)
print(open(RESULT).read() if way == 'down' else '%.0f' % cost(s, (host, port), count), end=' ')
