"""For the scenario look. `forward` runs on the computer on the USB cable and leads the ports 80, 81 and 82 of the outside to
the router's web server, to `scripts` and to `proxy`. `scripts` runs on the router: it executes a posted script with lib.sh at
hand and answers with what it printed (`exit` ends the machine). `proxy` runs on a station: plain HTTP for a browser that has
to be on the hotspot."""
import http.server
import socket
import subprocess
import sys
import threading
import urllib.parse

ROUTER, SCRIPTS = '192.168.77.1', 8181


def pump(a, b):
    try:
        while data := a.recv(65536):
            b.sendall(data)
    except OSError:
        pass
    for s in (a, b):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def forward(outside, inside, host=ROUTER):
    door = socket.create_server(('10.0.2.15', outside))
    while True:
        caller = door.accept()[0]
        try:
            router = socket.create_connection((host, inside), 10)
        except OSError:
            caller.close()
            continue
        router.settimeout(None)
        for pair in ((caller, router), (router, caller)):
            threading.Thread(target=pump, args=pair, daemon=True).start()


class Runner(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        script, said = self.rfile.read(int(self.headers['Content-Length'])).decode(), b''
        if script.strip() == 'exit':
            threading.Thread(target=self.server.shutdown).start()
        else:
            said = subprocess.run(['sh', '-c', '. /t/lib.sh; ' + script], stdin=subprocess.DEVNULL, capture_output=True).stdout
        self.send_response(200)
        self.send_header('Content-Length', str(len(said)))
        self.end_headers()
        self.wfile.write(said)


class Proxy(http.server.BaseHTTPRequestHandler):
    def pass_on(self):
        url, body = urllib.parse.urlsplit(self.path), self.rfile.read(int(self.headers['Content-Length'] or 0))
        self.close_connection = True
        try:
            with socket.create_connection((url.hostname, url.port or 80), 10) as s:
                lines = [f'{self.command} {url.path or "/"}{"?" + url.query if url.query else ""} HTTP/1.1']
                lines += [f'{k}: {v}' for k, v in self.headers.items() if k.lower() not in ('proxy-connection', 'connection')] + ['Connection: close', '', '']
                s.sendall('\r\n'.join(lines).encode('latin-1') + body)
                s.settimeout(60)
                while data := s.recv(65536):
                    self.wfile.write(data)
        except OSError:
            pass            # as on a phone: no answer

    do_GET = do_POST = do_HEAD = pass_on

    def log_message(self, *_):
        pass


if sys.argv[1] == 'forward':
    threading.Thread(target=forward, args=(80, 80), daemon=True).start()
    threading.Thread(target=forward, args=(82, 3128, '10.99.0.2'), daemon=True).start()
    forward(81, SCRIPTS)
elif sys.argv[1] == 'proxy':
    http.server.ThreadingHTTPServer(('10.99.0.2', 3128), Proxy).serve_forever()
else:
    http.server.ThreadingHTTPServer((ROUTER, SCRIPTS), Runner).serve_forever()
