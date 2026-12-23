# flood.py serve ADDR PORT | flood.py both ADDR PORT SECONDS: UDP both ways, about 1000 packets a second each
import socket
import sys
import threading
import time

mode, host, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
s = socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET, socket.SOCK_DGRAM)


def send(address, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            s.sendto(b'u' * 1000, address)
        except OSError:
            pass
        time.sleep(0.001)


if mode == 'serve':
    s.bind((host, port))
    address, seconds = s.recvfrom(2000)[1], 90
else:
    address, seconds = (host, port), float(sys.argv[4])
threading.Thread(target=send, args=(address, seconds), daemon=True).start()
end = time.time() + seconds
s.settimeout(1)
while time.time() < end:
    try:
        s.recv(2000)
    except OSError:
        pass
