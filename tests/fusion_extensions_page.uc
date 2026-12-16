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

// what extension-inspect-file found in the upload (mu300-ext inspect --json), for the file as it is now
function inspected(file) {
	let st = fs.stat(file);
	write_status('extensions-upload.json', { kind: 'bundle', published: '2026-12-10', signer: 'mu300-fusion', other: 1,
		file: { bytes: st.size, mtime: st.mtime }, target: { openwrt: '25.12.6', arch: 'aarch64_generic', platform: 'ums9620' },
		extensions: {
			beta: { id: 'beta', name: 'Beta', version: '1.0-1', group: 'proxy', bytes: 3000, description: { zh: '乙', en: 'B' },
				sources: [], manifest_sha256: 'e', installed: null, present: false,
				conflict: { id: 'alpha', name: 'Alpha', version: '1.0-1' }, needs_system: null },
			gamma: { id: 'gamma', name: 'Gamma', version: '3.0-1', group: null, bytes: 1000, description: { zh: '丙', en: 'C' },
				sources: [], manifest_sha256: 'f', installed: null, present: false, conflict: null, needs_system: 'fusion-1.4.0' },
			alpha: { id: 'alpha', name: 'Alpha', version: '1.0-1', group: 'proxy', bytes: 2000, description: { zh: '甲', en: 'A' },
				sources: [], manifest_sha256: 'b', installed: '1.0-1', present: true, conflict: null }
		} });
}

out.first = page.status();

// the release index and what a package needs: a record of the running system, the catalog's list made for it, and the
// last check of the index made for it
function write_list(system, needed) {
	let list = json(fs.readfile(state + '/extensions/list.json'));
	list.target.system = system;
	list.extensions.alpha.needs_system = needed;
	write_status('extensions/list.json', list);
}
function newer(version, installed) {
	fs.mkdir(state + '/index');
	write_status('index/check.json', { version: version, installed: installed, newer: true });
}
fs.writefile(root + '/etc/mu300/release.json', '{"private_version": "fusion-1.3.4-r20261220.120000-gabc"}');
let seen = function() {
	let s = page.status();
	return [s.system, s.installed[0].update, s.installed[0].needs_system, s.offered[0].needs_system, s.offered[1].needs_system];
};
out.system = { unchecked: seen() };
newer('fusion-1.4.0', 'fusion-1.3.4');
write_list('fusion-1.3.4', 'fusion-1.4.0');
out.system.needed = seen();
out.system.refused = [page.install('alpha'), page.install('alpha', true), length(started)];
// both records are about another system (after an update or a rollback): neither counts until the next check
newer('fusion-1.4.0', 'fusion-1.3.3');
write_list('fusion-1.3.3', 'fusion-1.4.0');
out.system.other = seen();
out.system.allowed = [page.install('alpha'), length(started)];
fs.unlink(root + '/etc/mu300/release.json');
out.system.unknown = seen();
write_list(null, 'fusion-1.4.0');
out.system.unknown_both = seen();
write_list(null, null);
fs.unlink(state + '/index/check.json');
started = [];
out.check = page.check();
out.install = [page.install('beta'), page.install('alpha'), page.install('gamma'), page.install('../x'), page.install(null),
	page.install('beta', true), page.install('beta', 'yes')];
out.remove = [page.remove('alpha'), page.remove('beta'), page.remove('Bad')];
out.upload_missing = [page.inspect_upload(), page.install_upload('beta')];
fs.writefile(root + UPLOAD, 'package');
out.uploaded = page.status();
out.not_inspected = page.install_upload('beta');
out.inspect = page.inspect_upload();
inspected(root + UPLOAD);
out.inspected = page.status();
out.upload = [page.install_upload('beta', true), page.install_upload('alpha'), page.install_upload('zeta'),
	page.install_upload('../x'), page.install_upload(null), page.install_upload('gamma')];
// the same file after a system update or a rollback: what it offers was found on another system
fs.writefile(root + '/etc/mu300/release.json', '{"private_version": "fusion-1.4.0-r20261220.120000-gabc"}');
out.other_system = [page.status().uploaded, page.status().upload, page.install_upload('gamma'), page.install_upload('alpha')];
fs.unlink(root + '/etc/mu300/release.json');
// another file uploaded since the check: it must be checked again
fs.writefile(root + UPLOAD, 'another, longer package');
out.stale = [page.status().upload, page.install_upload('beta', true)];
out.started = started;

// an extension download in progress: commands are refused and the progress is reported
write_status('extensions-status.json', { operation: 'extension-install', stage: 'downloading', result: 'running',
	pid: 4242, total: 1000, file: state + '/extensions/download/beta-1.0-1.fusion-ext.zip.part' });
out.running = page.status();
out.busy = [page.check(), page.install('beta'), page.remove('alpha'), page.inspect_upload(), page.install_upload('beta')];
fs.unlink(root + '/proc/4242/cmdline');
out.gone = page.status();
// a system update running blocks extension commands too
write_status('extensions-status.json', { operation: 'extensions', stage: 'checked', result: 'done', pid: 1 });
write_status('status.json', { operation: 'apply', stage: 'migrating', result: 'running', pid: 4343 });
out.system_busy = page.check();
fs.unlink(state + '/status.json');

// a switch that could not be undone is reported
fs.writefile(root + '/etc/mu300/extensions/.switch-failed.json', '{}');
out.switch_failed = page.status().switch_failed;

out.sources = [page.set_source('https://mirror.example.test/ext/fusion-extensions.json')];
out.stored = page.status().source;
out.invalid = [page.set_source('javascript:alert(1)'), page.set_source('https://a b/x')];
out.reset = page.set_source('');
out.default = DEFAULT_SOURCE;
out.valid = [valid_source(DEFAULT_SOURCE), valid_source(null)];
print(sprintf('%J\n', out));
