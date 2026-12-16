// The "System update" page's backend: what fusion-update reports, and its commands started in the background.
// Nothing runs unless the page asks; only fixed commands are started. The one value from the page, the
// release index source, is checked and kept in uci (fusion_update.main.source), where fusion-update reads it.
// A release can also be uploaded (to UPLOAD, the one file the ACL lets the page write): fusion-update inspect-file
// checks it, and apply-file installs it while it is still the file that was checked.
'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';
// Whole-subject match. From libucode 2026.07.09 a pattern without the s flag is multi-line: ^ and $ also
// anchor at line breaks, so a match must cover the entire value for the value to be valid.
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }

const DEFAULT_SOURCE = 'https://github.com/Snrat/mu300-linux-next/releases/latest/download/fusion-index.json';
// where the page uploads a release (cgi-io; the ACL allows writing this one file)
const UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-system.zip';
const VERSION = /^(fusion-[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9][a-z0-9.]*)?)-r[0-9]{8}\.[0-9]{6}/;

function read_json(path) {
	let text = fs.readfile(path);
	if (text == null)
		return null;
	try { return json(text); } catch (e) { return null; }
}

function trim_text(path) {
	let text = fs.readfile(path);
	return text == null ? null : trim(text);
}

function release_version(record) {
	let build = record?.private_version ?? replace(record?.image_version ?? '', /^[a-z0-9]+-/, '');
	let m = match(build, VERSION);
	return m ? m[1] : null;
}

// the last check, only when it was made for the release that runs now (its "installed"): after a rollback or an
// update the record is about another system, and "newer" with it (G5 observation 14: after a rollback the page
// kept "fusion-1.2.0 · up to date" while the older rc3-pre ran; with the source out of reach it stayed so)
function last_check(state, record) {
	let check = read_json(state + '/index/check.json');
	let installed = release_version(record);
	return check && installed != null && check.installed === installed ? check : null;
}

// POSIX bracket expressions: [:space:], not \s (inside brackets a backslash is taken literally)
function valid_source(url) {
	return type(url) == 'string' && length(url) <= 512 && whole(url, /^https?:\/\/[^[:space:]"'<>\\]+$/) != null;
}

// make({root, confdir, start}): root prefixes every device path (tests), start(argv) runs a detached command
function make(options) {
	let root = options?.root ?? '';
	let disk = root + '/mnt/mu300-disk';
	let state = disk + '/.fusion-update';
	let log = state + '/web.log';
	let bin = options?.bin ?? '/opt/mu300/bin/fusion-update';
	let confdir = options?.confdir ?? null;
	let start = options?.start ?? function(argv) {
		fs.mkdir(state);
		// the shell only redirects and detaches; every word it runs is fixed here
		return system(['/bin/sh', '-c', 'exec </dev/null >>"$0" 2>&1; setsid "$@" &', log, ...argv]) == 0;
	};

	function uci() { return confdir ? cursor(confdir) : cursor(); }

	function running(status) {
		if (status?.result != 'running' || type(status?.pid) != 'int')
			return false;
		let cmdline = fs.readfile(root + '/proc/' + status.pid + '/cmdline');
		return cmdline != null && index(cmdline, 'fusion-update') >= 0;
	}

	function source() {
		let value = uci().get('fusion_update', 'main', 'source');
		return valid_source(value) ? value : DEFAULT_SOURCE;
	}

	// when this boot started (seconds since the epoch), from /proc/uptime
	function booted() {
		let up = split(trim_text(root + '/proc/uptime') ?? '', ' ')[0];
		return up ? time() - int(+up) : null;
	}

	// the uploaded release as inspect-file found it: only while that file is still the one it checked (same size and
	// time; a new upload must be checked again)
	function upload_info() {
		let st = fs.stat(root + UPLOAD);
		if (st?.type != 'file')
			return null;
		let info = read_json(state + '/upload.json');
		if (type(info?.version) != 'string' || info?.file?.bytes != st.size || info?.file?.mtime != st.mtime)
			return null;
		return info;
	}

	function status() {
		let record = read_json(root + '/etc/mu300/release.json');
		let current = read_json(state + '/status.json') ?? { stage: 'idle', result: '' };
		let active = running(current);
		if (current.result == 'running' && !active) {
			current.result = 'failed';
			current.message = 'stopped';
			current.message_zh = '已中断';
		}
		// An update or a rollback says "reboot to start it"; after that reboot it is the running system, and the page
		// shows so rather than the old request (G5: the line kept "reboot to start it" after the restart). An update
		// records the release (fusion-1.2.0), a rollback the image version of the system it went back to.
		let since = booted(), version = current.version;
		if (current.result == 'done' && current.operation in ['apply', 'apply-file', 'rollback'] && type(current.time) == 'int'
		    && since != null && current.time < since && type(version) == 'string' && version != ''
		    && (version == record?.image_version || version == release_version(record)))
			current.rebooted = true;
		let check = last_check(state, record);
		let progress = null;
		if (active && current.stage == 'downloading' && type(current.total) == 'int' && type(current.file) == 'string'
		    && index(current.file, state + '/download/') == 0 && index(current.file, '/../') < 0)
			progress = { done: fs.stat(current.file)?.size ?? 0, total: current.total };
		let previous = fs.stat(disk + '/openwrt.old')?.type == 'directory' && fs.access(state + '/rollback/plan.json');
		let upload = upload_info();
		let tail = fs.readfile(log);
		let lines = tail ? split(trim(tail), '\n') : [];
		return {
			installed: release_version(record), image_version: record?.image_version, profile: record?.profile,
			status: current, running: active, progress: progress,
			check: check ? { version: check.version, newer: check.newer, published: check.published,
			                 bundle: check.bundle, notes: check.notes } : null,
			rollback: previous ? { version: trim_text(disk + '/openwrt.old/etc/mu300/image-version') } : null,
			uploaded: fs.stat(root + UPLOAD)?.type == 'file',
			upload: upload ? { version: upload.version, installed: upload.installed, signer: upload.signer,
			                   image_version: upload.image_version, bytes: upload.file.bytes } : null,
			source: source(), default_source: DEFAULT_SOURCE,
			log: slice(lines, length(lines) > 30 ? length(lines) - 30 : 0)
		};
	}

	// extension operations hold the same lock: a command started now would only be refused
	function busy() { return running(read_json(state + '/status.json')) || running(read_json(state + '/extensions-status.json')); }

	return {
		status: status,
		check: function() {
			if (busy()) return { ok: false, error: 'busy' };
			return { ok: start([bin, 'check']) };
		},
		upgrade: function() {
			if (busy()) return { ok: false, error: 'busy' };
			let check = last_check(state, read_json(root + '/etc/mu300/release.json'));
			if (check?.newer !== true) return { ok: false, error: 'no_update' };
			return { ok: start(['/bin/sh', '-c', '"$0" download && "$0" apply --reboot', bin]) };
		},
		rollback: function() {
			if (busy()) return { ok: false, error: 'busy' };
			if (status().rollback == null) return { ok: false, error: 'no_rollback' };
			return { ok: start([bin, 'rollback', '--reboot']) };
		},
		inspect_upload: function() {
			if (busy()) return { ok: false, error: 'busy' };
			if (fs.stat(root + UPLOAD)?.type != 'file') return { ok: false, error: 'no_upload' };
			return { ok: start([bin, 'inspect-file', UPLOAD]) };
		},
		apply_upload: function() {
			if (busy()) return { ok: false, error: 'busy' };
			if (fs.stat(root + UPLOAD)?.type != 'file') return { ok: false, error: 'no_upload' };
			if (upload_info() == null) return { ok: false, error: 'not_inspected' };
			return { ok: start([bin, 'apply-file', UPLOAD, '--reboot']) };
		},
		set_source: function(url) {
			let c = uci();
			if (url == null || url == '' || url == DEFAULT_SOURCE)
				c.delete('fusion_update', 'main', 'source');
			else if (!valid_source(url))
				return { ok: false, error: 'invalid_source' };
			else if (!c.set('fusion_update', 'main', 'source', url))
				return { ok: false, error: 'config' };
			if (!c.commit('fusion_update'))
				return { ok: false, error: 'config' };
			return { ok: true, source: source() };
		}
	};
}

// a plain export list: this ucode wants a semicolon after "export function ... {}"
export { DEFAULT_SOURCE, UPLOAD, valid_source, release_version, last_check, make };
