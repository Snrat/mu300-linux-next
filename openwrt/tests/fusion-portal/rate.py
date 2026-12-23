# rate.py serve PORT | rate.py down|up ADDR PORT SECONDS: the speed of one TCP connection in Mbit/s
import socket
import sys
import threading
import time


def answer(c):
    try:
        if c.recv(1) == b'd':
            while True:
                c.sendall(bytes(65536))
        while c.recv(65536):
            pass
    except OSError:
        pass
    c.close()


if sys.argv[1] == 'serve':
    s = socket.create_server(('::', int(sys.argv[2])), family=socket.AF_INET6, dualstack_ipv6=True)
    while True:
        threading.Thread(target=answer, args=(s.accept()[0],), daemon=True).start()
way, seconds, n = sys.argv[1], float(sys.argv[4]), 0
s = socket.create_connection((sys.argv[2], int(sys.argv[3])), 5)
s.sendall(way[:1].encode())
start = time.time()
while time.time() - start < seconds:
    n += len(s.recv(65536)) if way == 'down' else s.send(bytes(65536))
print('%.1f Mbit/s' % (n * 8 / 1e6 / (time.time() - start)))
