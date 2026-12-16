// The "Extensions" page's backend: the installed extensions, the signed catalog fusion-update checked, and its
// extension commands started in the background. Nothing runs unless the page asks; only fixed commands are started,
// with an extension id that is checked against what is installed or offered. The one value from the page, the
// catalog source, is checked and kept in uci (fusion_update.main.extensions_source), where fusion-update reads it.
// An uploaded file (an extension package or an extension bundle) is checked first (extension-inspect-file); what it
// offers this system is then installed by id. A switch to another extension of an installed one's group passes
// --switch: the installed one is removed and its configuration deleted.
// The status also says whether the last look at the release index found a newer system (the page then suggests
// updating it first), and which packages need one (needs_system: those are not started).
'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';
import { release_version, last_check } from 'mu300.update';
// Whole-subject match. From libucode 2026.07.09 a pattern without the s flag is multi-line: ^ and $ also
// anchor at line breaks, so a match must cover the entire value for the value to be valid.
function whole(s, re) { let m = match(s, re); return m && m[0] === '' + s ? m : null; }

const DEFAULT_SOURCE = 'https://github.com/Snrat/mu300-linux-next/releases/download/extensions/fusion-extensions.json';
// where the page uploads a package or a bundle (cgi-io, the ACL allows writing this one file)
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
	return type(url) == 'string' && length(url) <= 512 && whole(url, /^https?:\/\/[^[:space:]"'<>\\]+$/) != null;
}

function valid_id(id) {
	return type(id) == 'string' && whole(id, RE_ID) != null;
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
			let m = whole(n, /^([a-z][a-z0-9_-]{0,31})\.json$/);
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

	function release() { return read_json(root + '/etc/mu300/release.json'); }

	// the newer system the catalog's package of `id` needs, or null. The list outlives a system update, so what it
	// says counts only for the system it was made for; opening the page makes a new one.
	function needs_system(list, id, system) {
		return system != null && list?.target?.system === system ? list.extensions[id]?.needs_system : null;
	}

	// what the uploaded file offers, as extension-inspect-file found it: only while that file is still the one it
	// checked (same size and time; a new upload must be checked again) and for the system it was checked on (the file
	// outlives a system update or a rollback)
	function upload_info() {
		let st = fs.stat(root + UPLOAD);
		if (st?.type != 'file')
			return null;
		let info = read_json(state + '/extensions-upload.json');
		if (type(info?.extensions) != 'object' || info?.file?.bytes != st.size || info?.file?.mtime != st.mtime
		    || (info?.target?.system ?? null) !== release_version(release()))
			return null;
		return info;
	}

	function upload_rows(info) {
		let rows = [];
		for (let id in sort(keys(info.extensions))) {
			let e = info.extensions[id];
			push(rows, { id: id, name: e.name, group: e.group, version: e.version, bytes: e.bytes,
				description: e.description, sources: e.sources, installed: e.installed, present: e.present,
				conflict: e.conflict, needs_system: e.needs_system });
		}
		return rows;
	}

	function status() {
		let current = read_json(state + '/extensions-status.json') ?? { stage: 'idle', result: '' };
		let active = running(current);
		if (current.result == 'running' && !active) {
			current.result = 'failed';
			current.message = 'stopped';
			current.message_zh = '已中断';
		}
		let progress = null;
		if (active && current.stage == 'downloading' && type(current.total) == 'int' && type(current.file) == 'string'
		    && index(current.file, state + '/extensions/download/') == 0 && index(current.file, '/../') < 0)
			progress = { done: fs.stat(current.file)?.size ?? 0, total: current.total };
		let list = catalog(), mine = installed(), offered = [];
		let record = release(), system = release_version(record), found = last_check(state, record);
		for (let id in sort(keys(list?.extensions ?? {}))) {
			let e = list.extensions[id];
			push(offered, { id: id, name: e.name, group: e.group, version: e.version, bytes: e.bytes,
				payload_bytes: e.payload_bytes, description: e.description, sources: e.sources,
				installed: mine[id] ? mine[id].version : null, update: mine[id] != null && mine[id].manifest_sha256 != e.manifest_sha256,
				needs_system: needs_system(list, id, system) });
		}
		let rows = [];
		for (let id in sort(keys(mine))) {
			let r = mine[id];
			r.offered = (list?.extensions ?? {})[id] != null;
			r.update = r.offered && list.extensions[id].manifest_sha256 != r.manifest_sha256 ? list.extensions[id].version : null;
			r.needs_system = r.update ? needs_system(list, id, system) : null;
			delete r.manifest_sha256;
			push(rows, r);
		}
		// packages waiting for the first boot (a full update or the installer put them there), and what it did
		let pending = filter(fs.lsdir(records + '/pending') ?? [], n => n != 'failed' && substr(n, 0, 1) != '.');
		let last = read_json(records + '/last-install.json');
		let tail = fs.readfile(log);
		let lines = tail ? split(trim(tail), '\n') : [];
		let info = upload_info();
		return {
			status: current, running: active, progress: progress,
			installed: rows, offered: offered, pending: sort(pending),
			last: type(last?.results) == 'array' ? last : null,
			system: { installed: system, newer: found?.newer === true ? found.version : null },
			catalog: list ? { published: list.published, signer: list.signer, target: list.target } : null,
			uploaded: fs.stat(root + UPLOAD)?.type == 'file',
			upload: info ? { kind: info.kind, published: info.published, signer: info.signer, other: info.other,
				extensions: upload_rows(info) } : null,
			// a switch that could not be undone keeps the old extension's package and configuration for repair
			switch_failed: fs.lstat(records + '/.switch-failed.json') != null,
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
		// sw === true: replace the installed extension of its group (deleting that one's configuration)
		install: function(id, sw) {
			if (!valid_id(id)) return { ok: false, error: 'invalid_id' };
			if (busy()) return { ok: false, error: 'busy' };
			let list = catalog();
			if ((list?.extensions ?? {})[id] == null) return { ok: false, error: 'not_offered' };
			if (needs_system(list, id, release_version(release()))) return { ok: false, error: 'needs_system' };
			return { ok: start([bin, 'extension-install', id, ...(sw === true ? ['--switch'] : [])]) };
		},
		remove: function(id) {
			if (!valid_id(id)) return { ok: false, error: 'invalid_id' };
			if (busy()) return { ok: false, error: 'busy' };
			if (installed()[id] == null) return { ok: false, error: 'not_installed' };
			return { ok: start([bin, 'extension-remove', id]) };
		},
		inspect_upload: function() {
			if (busy()) return { ok: false, error: 'busy' };
			if (fs.stat(root + UPLOAD)?.type != 'file') return { ok: false, error: 'no_upload' };
			return { ok: start([bin, 'extension-inspect-file', UPLOAD]) };
		},
		install_upload: function(id, sw) {
			if (!valid_id(id)) return { ok: false, error: 'invalid_id' };
			if (busy()) return { ok: false, error: 'busy' };
			if (fs.stat(root + UPLOAD)?.type != 'file') return { ok: false, error: 'no_upload' };
			let info = upload_info();
			if (info == null) return { ok: false, error: 'not_inspected' };
			if (info.extensions[id] == null) return { ok: false, error: 'not_offered' };
			if (info.extensions[id].needs_system) return { ok: false, error: 'needs_system' };
			return { ok: start([bin, 'extension-install-file', UPLOAD, id, ...(sw === true ? ['--switch'] : [])]) };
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
