// fusion-update's extension commands for the "Extensions" page: status (read) and fixed commands (write). An id
// is checked against the installed, offered or uploaded extensions; no caller-chosen command or path reaches a shell;
// confirm_switch only adds --switch when it is exactly true; set_source only stores a checked http(s) URL in uci.
'use strict';
import { make } from 'mu300.extensions';
const extensions = make();
return {
	fusionextensions: {
		status: { call: function() { return extensions.status(); } },
		check: { call: function() { return extensions.check(); } },
		install: { args: { id: '', confirm_switch: false }, call: function(request) {
			return extensions.install(request.args.id, request.args.confirm_switch); } },
		remove: { args: { id: '' }, call: function(request) { return extensions.remove(request.args.id); } },
		inspect_upload: { call: function() { return extensions.inspect_upload(); } },
		install_upload: { args: { id: '', confirm_switch: false }, call: function(request) {
			return extensions.install_upload(request.args.id, request.args.confirm_switch); } },
		set_source: { args: { url: '' }, call: function(request) { return extensions.set_source(request.args.url); } }
	}
};
