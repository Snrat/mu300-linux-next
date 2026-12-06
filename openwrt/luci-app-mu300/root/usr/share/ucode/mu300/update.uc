// The "System update" page's backend: what fusion-update reports, and its commands started in the background.
// Nothing runs unless the page asks; only fixed commands are started. The one value from the page, the
// release index source, is checked and kept in uci (fusion_update.main.source), where fusion-update reads it.
'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';
// Whole-subject match. From libucode 2026.07.09 a pattern without the s flag is multi-line: ^ and $ also
// anchor at line breaks, so a match must cover the entire value for the value to be valid.
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }

const DEFAULT_SOURCE = 'https://github.com/Snrat/mu300-linux-next/releases/latest/download/fusion-index.json';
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

	function status() {
		let record = read_json(root + '/etc/mu300/release.json');
		let current = read_json(state + '/status.json') ?? { stage: 'idle', result: '' };
		let active = running(current);
		if (current.result == 'running' && !active) {
			current.result = 'failed';
			current.message = 'stopped';
		}
		let check = read_json(state + '/index/check.json');
		let progress = null;
		if (active && current.stage == 'downloading' && type(current.total) == 'int' && type(current.file) == 'string'
		    && index(current.file, state + '/download/') == 0 && index(current.file, '/../') < 0)
			progress = { done: fs.stat(current.file)?.size ?? 0, total: current.total };
		let previous = fs.stat(disk + '/openwrt.old')?.type == 'directory' && fs.access(state + '/rollback/plan.json');
		let tail = fs.readfile(log);
		let lines = tail ? split(trim(tail), '\n') : [];
		return {
			installed: release_version(record), image_version: record?.image_version, profile: record?.profile,
			status: current, running: active, progress: progress,
			check: check ? { version: check.version, newer: check.newer, published: check.published,
			                 bundle: check.bundle, notes: check.notes } : null,
			rollback: previous ? { version: trim_text(disk + '/openwrt.old/etc/mu300/image-version') } : null,
			source: source(), default_source: DEFAULT_SOURCE,
			log: slice(lines, length(lines) > 30 ? length(lines) - 30 : 0)
		};
	}

	function busy() { return running(read_json(state + '/status.json')); }

	return {
		status: status,
		check: function() {
			if (busy()) return { ok: false, error: 'busy' };
			return { ok: start([bin, 'check']) };
		},
		upgrade: function() {
			if (busy()) return { ok: false, error: 'busy' };
			let check = read_json(state + '/index/check.json');
			if (check?.newer !== true) return { ok: false, error: 'no_update' };
			return { ok: start(['/bin/sh', '-c', '"$0" download && "$0" apply --reboot', bin]) };
		},
		rollback: function() {
			if (busy()) return { ok: false, error: 'busy' };
			if (status().rollback == null) return { ok: false, error: 'no_rollback' };
			return { ok: start([bin, 'rollback', '--reboot']) };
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
export { DEFAULT_SOURCE, valid_source, make };
