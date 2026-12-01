// Drive mu300.extensions (the Extensions page backend) against a fixture root given as ARGV[0], with the uci
// configuration directory ARGV[1]; prints one JSON object of results for test_fusion_extensions_page.py.
'use strict';
import { make, valid_source, DEFAULT_SOURCE, UPLOAD } from 'mu300.extensions';
import * as fs from 'fs';

let root = ARGV[0], confdir = ARGV[1], started = [];
let state = root + '/mnt/mu300-disk/.fusion-update';
let page = make({ root: root, confdir: confdir, bin: '/opt/mu300/bin/fusion-update',
                  start: function(argv) { push(started, argv); return true; } });
let out = {};

function write_status(name, object) { fs.writefile(state + '/' + name, sprintf('%J', object)); }

out.first = page.status();
out.check = page.check();
out.install = [page.install('beta'), page.install('alpha'), page.install('gamma'), page.install('../x'), page.install(null)];
out.remove = [page.remove('alpha'), page.remove('beta'), page.remove('Bad')];
out.upload_missing = page.install_upload();
fs.writefile(root + UPLOAD, 'package');
out.upload = page.install_upload();
out.started = started;

// an extension download in progress: commands are refused and the progress is reported
write_status('extensions-status.json', { operation: 'extension-install', stage: 'downloading', result: 'running',
	pid: 4242, total: 1000, file: state + '/extensions/download/beta-1.0-1.fusion-ext.zip.part' });
out.running = page.status();
out.busy = [page.check(), page.install('beta'), page.remove('alpha'), page.install_upload()];
fs.unlink(root + '/proc/4242/cmdline');
out.gone = page.status();
// a system update running blocks extension commands too
write_status('extensions-status.json', { operation: 'extensions', stage: 'checked', result: 'done', pid: 1 });
write_status('status.json', { operation: 'apply', stage: 'migrating', result: 'running', pid: 4343 });
out.system_busy = page.check();
fs.unlink(state + '/status.json');

out.sources = [page.set_source('https://mirror.example.test/ext/fusion-extensions.json')];
out.stored = page.status().source;
out.invalid = [page.set_source('javascript:alert(1)'), page.set_source('https://a b/x')];
out.reset = page.set_source('');
out.default = DEFAULT_SOURCE;
out.valid = [valid_source(DEFAULT_SOURCE), valid_source(null)];
print(sprintf('%J\n', out));
