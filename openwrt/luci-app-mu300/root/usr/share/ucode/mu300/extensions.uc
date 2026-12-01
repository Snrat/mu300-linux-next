// The "Extensions" page's backend: the installed extensions, the signed catalog fusion-update checked, and its
// extension commands started in the background. Nothing runs unless the page asks; only fixed commands are started,
// with an extension id that is checked against what is installed or offered. The one value from the page, the
// catalog source, is checked and kept in uci (fusion_update.main.extensions_source), where fusion-update reads it.
'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';

const DEFAULT_SOURCE = 'https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json';
// where the page uploads a package (cgi-io, the ACL allows writing this one file)
const UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip';
const RE_ID = /^[a-z][a-z0-9_-]{0,31}$/;

function read_json(path) {
	let text = fs.readfile(path);
	if (text == null)
		return null;
	try { return json(text); } catch (e) { return null; }
}

// POSIX bracket expressions: [:space:], not \s (inside brackets a backslash is taken literally)
function valid_source(url) {
	return type(url) == 'string' && length(url) <= 512 && match(url, /^https?:\/\/[^[:space:]"'<>\\]+$/) != null;
}

function valid_id(id) {
	return type(id) == 'string' && match(id, RE_ID) != null;
}

// make({root, confdir, bin, start}): root prefixes every device path (tests), start(argv) runs a detached command
function make(options) {
	let root = options?.root ?? '';
	let state = root + '/mnt/mu300-disk/.fusion-update';
	let records = root + '/etc/mu300/extensions';
	let log = state + '/extensions-web.log';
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
		let value = uci().get('fusion_update', 'main', 'extensions_source');
		return valid_source(value) ? value : DEFAULT_SOURCE;
	}

	function installed() {
		let found = {};
		for (let n in sort(fs.lsdir(records) ?? [])) {
			let m = match(n, /^([a-z][a-z0-9_-]{0,31})\.json$/);
			if (!m || m[1] == 'last-install')
				continue;
			let r = read_json(records + '/' + n);
			if (type(r) != 'object' || r.id != m[1])
				continue;
			found[r.id] = { id: r.id, name: r.name ?? r.id, version: r.version, group: r.group, signer: r.signer,
				manifest_sha256: r.manifest_sha256,
				kept: fs.stat(records + '/packages/' + r.id + '.fusion-ext.zip')?.type == 'file' };
		}
		return found;
	}

	function catalog() {
		let list = read_json(state + '/extensions/list.json');
		return type(list?.extensions) == 'object' ? list : null;
	}

	function status() {
		let current = read_json(state + '/extensions-status.json') ?? { stage: 'idle', result: '' };
		let active = running(current);
		if (current.result == 'running' && !active) {
			current.result = 'failed';
			current.message = 'stopped';
		}
		let progress = null;
		if (active && current.stage == 'downloading' && type(current.total) == 'int' && type(current.file) == 'string'
		    && index(current.file, state + '/extensions/download/') == 0 && index(current.file, '/../') < 0)
			progress = { done: fs.stat(current.file)?.size ?? 0, total: current.total };
		let list = catalog(), mine = installed(), offered = [];
		for (let id in sort(keys(list?.extensions ?? {}))) {
			let e = list.extensions[id];
			push(offered, { id: id, name: e.name, group: e.group, version: e.version, bytes: e.bytes,
				payload_bytes: e.payload_bytes, description: e.description, sources: e.sources,
				installed: mine[id] ? mine[id].version : null, update: mine[id] != null && mine[id].manifest_sha256 != e.manifest_sha256 });
		}
		let rows = [];
		for (let id in sort(keys(mine))) {
			let r = mine[id];
			r.offered = (list?.extensions ?? {})[id] != null;
			r.update = r.offered && list.extensions[id].manifest_sha256 != r.manifest_sha256 ? list.extensions[id].version : null;
			delete r.manifest_sha256;
			push(rows, r);
		}
		// packages waiting for the first boot (a full update or the installer put them there), and what it did
		let pending = filter(fs.lsdir(records + '/pending') ?? [], n => n != 'failed' && substr(n, 0, 1) != '.');
		let last = read_json(records + '/last-install.json');
		let tail = fs.readfile(log);
		let lines = tail ? split(trim(tail), '\n') : [];
		return {
			status: current, running: active, progress: progress,
			installed: rows, offered: offered, pending: sort(pending),
			last: type(last?.results) == 'array' ? last : null,
			catalog: list ? { published: list.published, signer: list.signer, target: list.target } : null,
			source: source(), default_source: DEFAULT_SOURCE,
			log: slice(lines, length(lines) > 30 ? length(lines) - 30 : 0)
		};
	}

	function busy() {
		return running(read_json(state + '/extensions-status.json')) || running(read_json(state + '/status.json'));
	}

	return {
		status: status,
		check: function() {
			if (busy()) return { ok: false, error: 'busy' };
			return { ok: start([bin, 'extensions']) };
		},
		install: function(id) {
			if (!valid_id(id)) return { ok: false, error: 'invalid_id' };
			if (busy()) return { ok: false, error: 'busy' };
			if ((catalog()?.extensions ?? {})[id] == null) return { ok: false, error: 'not_offered' };
			return { ok: start([bin, 'extension-install', id]) };
		},
		remove: function(id) {
			if (!valid_id(id)) return { ok: false, error: 'invalid_id' };
			if (busy()) return { ok: false, error: 'busy' };
			if (installed()[id] == null) return { ok: false, error: 'not_installed' };
			return { ok: start([bin, 'extension-remove', id]) };
		},
		install_upload: function() {
			if (busy()) return { ok: false, error: 'busy' };
			if (fs.stat(root + UPLOAD)?.type != 'file') return { ok: false, error: 'no_upload' };
			return { ok: start([bin, 'extension-install-file', UPLOAD]) };
		},
		set_source: function(url) {
			let c = uci();
			if (url == null || url == '' || url == DEFAULT_SOURCE)
				c.delete('fusion_update', 'main', 'extensions_source');
			else if (!valid_source(url))
				return { ok: false, error: 'invalid_source' };
			else if (!c.set('fusion_update', 'main', 'extensions_source', url))
				return { ok: false, error: 'config' };
			if (!c.commit('fusion_update'))
				return { ok: false, error: 'config' };
			return { ok: true, source: source() };
		}
	};
}

// a plain export list: this ucode wants a semicolon after "export function ... {}"
export { DEFAULT_SOURCE, UPLOAD, valid_source, make };
