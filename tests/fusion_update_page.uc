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

// rollback is offered with the last update's kept boot, or with the boot an update staged before it stopped after
// swapping the systems; with neither the button goes and the command is refused
fs.rename(state + '/rollback', state + '/boot');
out.staged = page.status().rollback;
fs.rename(state + '/boot', state + '/boot.away');
out.no_plan = [page.status().rollback, page.rollback()];
fs.rename(state + '/boot.away', state + '/rollback');

// an operation in progress: commands are refused and the download progress is reported
write_status({ operation: 'apply', stage: 'downloading', result: 'running', pid: 4242, total: 1000,
               file: state + '/download/MU300-fusion-1.1.0-universal-portable.zip.part' });
out.running = page.status();
out.busy = [page.check(), page.upgrade(), page.rollback()];
// the process is gone: the state says it stopped instead of running for ever
fs.unlink(root + '/proc/4242/cmdline');
out.gone = page.status();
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
print(sprintf('%J\n', out));
