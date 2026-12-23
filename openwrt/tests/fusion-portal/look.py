"""For the scenario look. `forward` runs on the computer on the USB cable and leads the ports 80 and 81 of the outside to the
router's web server and to `scripts`, which runs on the router: it executes a posted script with lib.sh at hand and answers
with what it printed (`exit` ends the machine)."""
import http.server
import socket
import subprocess
import sys
import threading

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


def forward(outside, inside):
    door = socket.create_server(('10.0.2.15', outside))
    while True:
        caller = door.accept()[0]
        try:
            router = socket.create_connection((ROUTER, inside), 10)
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


if sys.argv[1] == 'forward':
    threading.Thread(target=forward, args=(80, 80), daemon=True).start()
    forward(81, SCRIPTS)
else:
    http.server.ThreadingHTTPServer((ROUTER, SCRIPTS), Runner).serve_forever()
