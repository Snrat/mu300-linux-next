// Stand-in for the Bluetooth service's control socket: answers a status request with the power state in a file,
// and "silent" with nothing.
//   ucode wifi-sleep-bluetooth.uc SOCKET STATE_FILE
import * as socket from 'socket';
import * as uloop from 'uloop';
import * as fs from 'fs';

const PATH = ARGV[0], STATE = ARGV[1];
uloop.init();
fs.unlink(PATH);
const server = socket.create(socket.AF_UNIX, socket.SOCK_STREAM);
if (!server || !server.bind({family: socket.AF_UNIX, path: PATH}) || !server.listen(8))
    die('bluetooth: cannot listen on ' + PATH + ': ' + socket.error() + '\n');
let held = [];
const handle = uloop.handle(server, function() {
    let client = server.accept();
    if (!client) return;
    let request = json(client.recv(4096)), state = trim(fs.readfile(STATE));
    if (request.action != 'status') die('bluetooth: unexpected request\n');
    if (state == 'silent') { push(held, client); return; }
    // longer than one read, as with a list of devices
    client.send(sprintf('%J\n', {ok: true, devices: map(split(sprintf('%2000s', ''), ''), () => 'x'), power_state: state}));
    client.close();
}, uloop.ULOOP_READ);
uloop.run();
