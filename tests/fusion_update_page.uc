// Drive mu300.update (the System update page backend) against a fixture root given as ARGV[0], with the
// uci configuration directory ARGV[1]; prints one JSON object of results for test_fusion_update_page.py.
'use strict';
import { make, valid_source, DEFAULT_SOURCE } from 'mu300.update';
import * as fs from 'fs';

let root = ARGV[0], confdir = ARGV[1], started = [];
let state = root + '/mnt/mu300-disk/.fusion-update';
let page = make({ root: root, confdir: confdir, bin: '/opt/mu300/bin/fusion-update',
                  start: function(argv) { push(started, argv); return true; } });
let out = {};

function write_status(object) { fs.writefile(state + '/status.json', sprintf('%J', object)); }

out.first = page.status();
out.check = page.check();
out.upgrade = page.upgrade();
out.rollback = page.rollback();
out.started = started;

// an operation in progress: commands are refused and the download progress is reported
write_status({ operation: 'apply', stage: 'downloading', result: 'running', pid: 4242, total: 1000,
               file: state + '/download/MU300-fusion-1.1.0-universal-portable.zip.part' });
out.running = page.status();
out.busy = [page.check(), page.upgrade(), page.rollback()];
// an extension operation holds the same lock (its page was open, or leads here): nothing is started next to it
write_status({ operation: 'check', stage: 'checked', result: 'done', pid: 1 });
fs.writefile(state + '/extensions-status.json', '{"operation": "extensions", "stage": "verifying", "result": "running", "pid": 4242}');
out.extensions_busy = [page.check(), page.upgrade(), page.rollback(), page.status().running];
fs.unlink(state + '/extensions-status.json');
write_status({ operation: 'apply', stage: 'downloading', result: 'running', pid: 4242 });
// the process is gone: the state says it stopped instead of running for ever
fs.unlink(root + '/proc/4242/cmdline');
out.gone = page.status();
// an update or rollback that asked for a reboot: after it the record is from before this boot (booted 100 s ago)
fs.writefile(root + '/proc/uptime', '100.00 50.00\n');
let now = time();
let done = { operation: 'apply', stage: 'installed', result: 'done', pid: 1, version: 'fusion-1.0.0', time: now - 3600,
             message: 'fusion-1.0.0 is installed; reboot to start it', message_zh: 'fusion-1.0.0 已安装，重启后生效' };
write_status(done);
out.rebooted = page.status().status;
// the same record written in this boot: still waiting for the reboot
done.time = now - 10;
write_status(done);
out.not_yet = page.status().status;
// a rollback records the image version it went back to
write_status({ operation: 'rollback', stage: 'rolled-back', result: 'done', pid: 1, time: now - 3600,
               version: 'mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7' });
out.rolled_back = page.status().status;
// another version than the running one (that update never started): no claim
write_status({ operation: 'apply', stage: 'installed', result: 'done', pid: 1, version: 'fusion-1.1.0', time: now - 3600 });
out.other_version = page.status().status;
// an uploaded release: nothing to install until inspect-file has checked this very file
let upload = root + '/mnt/mu300-disk/.fusion-update/upload-system.zip';
out.no_upload = [page.inspect_upload(), page.apply_upload()];
fs.writefile(upload, 'zip');
let before = length(started);
out.unchecked = { status: page.status(), apply: page.apply_upload() };
out.inspect = page.inspect_upload();
let st = fs.stat(upload);
fs.writefile(state + '/upload.json', sprintf('%J', { version: 'fusion-1.1.0', installed: 'fusion-1.0.0', signer: 'mu300-fusion',
	image_version: 'mu300-fusion-1.1.0-r20261210.000000-gcccccccc-sdddddddd',
	file: { name: 'upload-system.zip', bytes: st.size, mtime: st.mtime } }));
out.checked = { status: page.status(), apply: page.apply_upload() };
// another upload over it (another size): checked again before it can be installed
fs.writefile(upload, 'another zip');
out.replaced = { status: page.status(), apply: page.apply_upload() };
out.upload_started = slice(started, before);
write_status({ operation: 'check', stage: 'checked', result: 'done', pid: 1, message: 'up to date' });

out.sources = [];
for (let url in ['https://mirror.example.test/fusion/fusion-index.json', 'http://192.168.77.2:8000/fusion-index.json']) {
	push(out.sources, page.set_source(url));
}
out.stored = page.status().source;
out.invalid = [];
let long = 'https://';
for (let i = 0; i < 520; i++) long += 'a';
for (let url in ['javascript:alert(1)', 'https://a b/x', 'https://x/"y', 'ftp://x/y', long])
	push(out.invalid, page.set_source(url));
out.after_invalid = page.status().source;
out.reset = page.set_source('');
out.default = DEFAULT_SOURCE;
out.valid = [valid_source(DEFAULT_SOURCE), valid_source(null), valid_source(42)];

// after a rollback another release runs: the last check (made for fusion-1.0.0) is not shown and cannot start an
// update, until a new check (G5 observation 14); a check without "installed" counts for no release
write_status({ stage: 'idle', result: '' });
fs.writefile(root + '/etc/mu300/release.json', sprintf('%J', { profile: 'mu300',
	image_version: 'mu300-fusion-0.9.0-r20261101.000000-gaaaaaaaa-sbbbbbbbb',
	private_version: 'fusion-0.9.0-r20261101.000000-gaaaaaaaa-sbbbbbbbb' }));
let started_before_rollback = length(started);
out.other_release = { status: page.status(), upgrade: page.upgrade() };
let old_check = json(fs.readfile(state + '/index/check.json'));
delete old_check.installed;
fs.writefile(state + '/index/check.json', sprintf('%J', old_check));
fs.writefile(root + '/etc/mu300/release.json', sprintf('%J', { profile: 'mu300',
	image_version: 'mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7',
	private_version: 'fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7' }));
out.no_installed = { status: page.status(), upgrade: page.upgrade(), started: length(started) - started_before_rollback };
print(sprintf('%J\n', out));
