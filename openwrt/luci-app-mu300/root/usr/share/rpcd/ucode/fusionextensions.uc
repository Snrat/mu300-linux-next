// fusion-update's extension commands for the "Extensions" page: status (read) and fixed commands (write). An id
// is checked against the installed or offered extensions; no caller-chosen command or path reaches a shell;
// set_source only stores a checked http(s) URL in uci.
'use strict';
import { make } from 'mu300.extensions';
const extensions = make();
return {
	fusionextensions: {
		status: { call: function() { return extensions.status(); } },
		check: { call: function() { return extensions.check(); } },
		install: { args: { id: '' }, call: function(request) { return extensions.install(request.args.id); } },
		remove: { args: { id: '' }, call: function(request) { return extensions.remove(request.args.id); } },
		install_upload: { call: function() { return extensions.install_upload(); } },
		set_source: { args: { url: '' }, call: function(request) { return extensions.set_source(request.args.url); } }
	}
};
