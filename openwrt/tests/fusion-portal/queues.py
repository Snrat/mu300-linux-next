# queues.py PORT: the queues for limited downloads (shaper.uc) as the kernel has them, one line for each: number, bytes a
# second, what is in it, packets it has sent and dropped. The class of everything else is left out. "none" without any.
# The images have no tc
import socket
import struct
import sys

index, found, inner = socket.if_nametoindex(sys.argv[1]), {}, {}


def attributes(data):
    while len(data) >= 4:
        n, kind = struct.unpack('HH', data[:4])
        yield kind & 0x3fff, data[4:n]
        data = data[(n + 3) & ~3:]


def dump(kind):
    s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0)
    s.send(struct.pack('IHHII', 36, kind, 0x301, 1, 0) + struct.pack('BxxxiIII', 0, index, 0, 0, 0))
    while True:
        data = s.recv(65536)
        while len(data) >= 16:
            n, what = struct.unpack('IH', data[:6])
            if what in (2, 3):
                return
            family, port, handle, parent, more = struct.unpack('BxxxiIII', data[16:36])
            if port == index:
                yield handle, parent, dict(attributes(data[36:n]))
            data = data[(n + 3) & ~3:]


for handle, parent, a in dump(38):
    if parent >> 16 == 0x7719:
        basic = dict(attributes(a.get(7, b''))) if 7 in a else {}
        queue = basic.get(3, bytes(20))
        inner[parent & 0xffff] = (a[1].rstrip(b'\0').decode(), struct.unpack('I', basic[1][8:12])[0] if len(basic.get(1, b'')) >= 12 else 0, struct.unpack('I', queue[8:12])[0])
for handle, parent, a in dump(42):
    if handle >> 16 == 0x7719 and 0 < handle & 0xffff < 0xffff:
        found[handle & 0xffff] = struct.unpack('I', dict(attributes(a[2]))[1][8:12])[0]
for number in sorted(found):
    print(number, found[number], *inner.get(number, ('empty', 0, 0)))
if not found:
    print('none')
