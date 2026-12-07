// fusion-update for the "System update" page: status (read) and fixed commands (write). No caller-chosen
// command, path or argument reaches a shell; set_source only stores a checked http(s) URL in uci.
'use strict';
import { make } from 'mu300.update';
const updater = make();
return {
	fusionupdate: {
		status: { call: function() { return updater.status(); } },
		check: { call: function() { return updater.check(); } },
		upgrade: { call: function() { return updater.upgrade(); } },
		rollback: { call: function() { return updater.rollback(); } },
		inspect_upload: { call: function() { return updater.inspect_upload(); } },
		apply_upload: { call: function() { return updater.apply_upload(); } },
		set_source: { args: { url: '' }, call: function(request) { return updater.set_source(request.args.url); } }
	}
};
