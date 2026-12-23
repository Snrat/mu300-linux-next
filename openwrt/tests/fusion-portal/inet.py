"""The internet of the scenarios: a name server that knows every name, web servers, a UDP echo that also streams."""
import http.server
import socket
import socketserver
import struct
import threading
import time

V4, V6 = '203.0.113.10', '2001:db8:100::10'
FIXED = {'/hotspot-detect.html': b'<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>',
         '/connecttest.txt': b'Microsoft Connect Test'}


class Dual(socketserver.ThreadingTCPServer):
    address_family = socket.AF_INET6
    allow_reuse_address = True
    daemon_threads = True


class Web(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def answer(self, status, size):
        self.send_response(status)
        self.send_header('Content-Length', str(size))
        self.end_headers()

    def do_GET(self):
        if self.path == '/generate_204':
            return self.answer(204, 0)
        if self.path.startswith('/big'):
            left, block = int(self.path.split('=')[1]), b'x' * 65536
            self.answer(200, left)
            try:
                while left > 0:
                    self.wfile.write(block[:min(left, 65536)])
                    left -= 65536
            except OSError:
                pass
            return
        body = FIXED.get(self.path, b'the internet, you are ' + self.client_address[0].encode())
        self.answer(200, len(body))
        self.wfile.write(body)


def names():
    s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    s.bind(('::', 53))
    answers = {1: socket.inet_aton(V4), 28: socket.inet_pton(socket.AF_INET6, V6)}
    while True:
        query, asker = s.recvfrom(1500)
        i = 12
        while query[i]:
            i += query[i] + 1
        kind, end = struct.unpack('>H', query[i + 1:i + 3])[0], i + 5
        data = answers.get(kind)
        head = query[:2] + b'\x81\x80\0\1' + (b'\0\1' if data else b'\0\0') + b'\0\0\0\0' + query[12:end]
        s.sendto(head + (b'\xc0\x0c' + struct.pack('>HHIH', kind, 1, 30, len(data)) + data if data else b''), asker)


def echo(host):
    # bound to the address that was asked for: an answer from another one belongs to no connection
    s = socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((host, 5000))

    def stream(asker):
        for i in range(400):
            s.sendto(b's%d' % i, asker)
            time.sleep(0.05)
    while True:
        data, asker = s.recvfrom(2000)
        if data == b'stream':
            threading.Thread(target=stream, args=(asker,), daemon=True).start()
        else:
            s.sendto(b'echo ' + data, asker)


for port in (80, 443, 8080, 8880):
    threading.Thread(target=Dual(('::', port), Web).serve_forever, daemon=True).start()
threading.Thread(target=names, daemon=True).start()
for address in (V4, V6):
    threading.Thread(target=echo, args=(address,), daemon=True).start()
print('internet up', flush=True)
while True:
    time.sleep(1000)
