// Fake unisoc-bluetooth control socket for the event bridge test: answers every long poll at once, except the
// second, which it holds open without an answer (the bridge's poll deadline has to end that one).
//   ucode bluetooth-feed.uc SOCKET REQUEST_LOG
import * as socket from 'socket';
import * as uloop from 'uloop';
import * as fs from 'fs';

const PATH = ARGV[0], LOG = ARGV[1];
uloop.init();
fs.unlink(PATH);
const server = socket.create(socket.AF_UNIX, socket.SOCK_STREAM);
if (!server || !server.bind({family: socket.AF_UNIX, path: PATH}) || !server.listen(8))
    die('feed: cannot listen on ' + PATH + ': ' + socket.error() + '\n');
let n = 0, held = [];
const handle = uloop.handle(server, function() {
    let client = server.accept();
    if (!client) return;
    let line = client.recv(4096);
    n++;
    let log = fs.open(LOG, 'a');
    log.write(sprintf('%d %s', n, line));
    log.close();
    if (n == 2) { push(held, client); return; }
    client.send(sprintf('%J\n', {ok: true, sequence: n, event_id: 'fixture', events: [{seq: n, type: 'status', data: {}}]}));
    client.close();
}, uloop.ULOOP_READ);
uloop.run();
