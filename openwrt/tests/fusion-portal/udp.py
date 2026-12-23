# udp.py ADDR TEXT: what the echo of the internet answers
import socket
import sys

host, text = sys.argv[1:3]
s = socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(1.5)
s.sendto(text.encode(), (host, 5000))
try:
    print(s.recv(2000).decode())
except OSError:
    print('nothing')
