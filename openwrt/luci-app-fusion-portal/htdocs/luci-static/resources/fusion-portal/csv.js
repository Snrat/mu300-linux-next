'use strict';
'require baseclass';

/* CSV for the account list and the log. A cell that a spreadsheet would run as a formula (it starts with = + - @, a tab
 * or a carriage return) is written with a leading apostrophe, which parse() takes off again; names come from people. */
// a text that already starts with apostrophes before such a character gets one more, so that nothing is lost on the way back
var RISKY = /^'*[=+\-@\t\r]/, GUARDED = /^'+[=+\-@\t\r]/;

function cell(value) {
	var text = value == null ? '' : String(value);
	if (typeof value !== 'number' && RISKY.test(text)) text = "'" + text;
	return /[",;\r\n]/.test(text) || /^\s|\s$/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
}
// with a byte order mark, or Excel reads Chinese and Turkish names wrongly
function write(header, rows) {
	return '\ufeff' + [header].concat(rows).map(function(row) { return row.map(cell).join(','); }).join('\r\n') + '\r\n';
}
// rows of cells, or null when a quoted cell never ends; the first line decides between comma and semicolon (Excel in
// Turkish and other European settings saves semicolons)
function parse(text) {
	text = String(text).replace(/^\ufeff/, '');
	var first = text.split(/\r?\n/, 1)[0];
	var mark = first.indexOf(';') >= 0 && first.indexOf(',') < 0 ? ';' : ',';
	var rows = [], row = [], value = '', quoted = false, started = false;
	function end() { row.push(GUARDED.test(value) ? value.slice(1) : value); value = ''; started = false; }
	function line() { end(); if (row.length > 1 || row[0] !== '') rows.push(row); row = []; }
	for (var i = 0; i < text.length; i++) {
		var c = text[i];
		if (quoted) {
			if (c !== '"') value += c;
			else if (text[i + 1] === '"') { value += '"'; i++; }
			else quoted = false;
		}
		else if (c === '"' && !started) { quoted = started = true; }
		else if (c === mark) end();
		else if (c === '\n') line();
		else if (c === '\r' && (text[i + 1] === '\n' || i + 1 === text.length)) continue;
		else { value += c; started = true; }
	}
	if (quoted) return null;
	if (value !== '' || started || row.length) line();
	return rows;
}
return baseclass.extend({write: write, parse: parse});
