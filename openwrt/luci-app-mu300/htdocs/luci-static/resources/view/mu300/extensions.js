'use strict';
'require view';
'require rpc';
'require mu300.common as M';

/* Extensions: signed extension packages through fusion-update and mu300-ext. The page checks the extension catalog
 * when it is opened or when asked, never in the background; it only asks for the state while an operation runs. */
var callStatus = rpc.declare({object: 'fusionextensions', method: 'status', expect: {'': {}}});
var callCheck = rpc.declare({object: 'fusionextensions', method: 'check', expect: {'': {}}});
var callInstall = rpc.declare({object: 'fusionextensions', method: 'install', params: ['id'], expect: {'': {}}});
var callRemove = rpc.declare({object: 'fusionextensions', method: 'remove', params: ['id'], expect: {'': {}}});
var callInstallUpload = rpc.declare({object: 'fusionextensions', method: 'install_upload', expect: {'': {}}});
var callSetSource = rpc.declare({object: 'fusionextensions', method: 'set_source', params: ['url'], expect: {'': {}}});
var UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip';

var words = {
	'扩展包': ['Extensions', 'Eklentiler'],
	'扩展包来自本项目发布的签名扩展索引，安装前校验签名。同一互斥组的扩展只能装一个。系统整包更新时会保留并重新安装已装的扩展。':
		['Extensions come from this project’s signed extension catalog; every package’s signature is checked before it is installed. Only one extension of a mutually exclusive group can be installed. A full system update keeps the installed extensions and installs them again.',
		 'Eklentiler projenin imzalı eklenti kataloğundan gelir; her paketin imzası kurulmadan önce denetlenir. Birbirini dışlayan bir gruptan yalnızca bir eklenti kurulabilir. Tam sistem güncellemesi kurulu eklentileri korur ve yeniden kurar.'],
	'已安装': ['Installed', 'Kurulu'],
	'可安装': ['Available', 'Kurulabilir'],
	'未安装扩展包': ['No extensions installed', 'Kurulu eklenti yok'],
	'没有适合本机的扩展包': ['No extensions for this system', 'Bu sistem için eklenti yok'],
	'尚未检查扩展索引': ['The extension catalog has not been checked yet', 'Eklenti kataloğu henüz denetlenmedi'],
	'版本': ['Version', 'Sürüm'],
	'可更新到 ': ['Update available: ', 'Güncelleme var: '],
	'已是索引中的版本': ['As in the catalog', 'Katalogdakiyle aynı'],
	'不在索引中': ['Not in the catalog', 'Katalogda yok'],
	'签名者': ['Signed by', 'İmzalayan'],
	'未签名': ['Not signed', 'İmzasız'],
	'大小': ['Size', 'Boyut'],
	'互斥组': ['Group', 'Grup'],
	'许可和源码': ['Licences and sources', 'Lisanslar ve kaynaklar'],
	'与已安装的 ': ['In the same group as the installed ', 'Kurulu olanla aynı grupta: '],
	' 同属互斥组，需先卸载它': ['; remove it first', '; önce onu kaldırın'],
	'检查扩展': ['Check for extensions', 'Eklentileri denetle'],
	'安装': ['Install', 'Kur'],
	'更新': ['Update', 'Güncelle'],
	'卸载': ['Remove', 'Kaldır'],
	'上传扩展包': ['Upload an extension package', 'Eklenti paketi yükle'],
	'可以上传签名的扩展包（.fusion-ext.zip）离线安装，同样校验签名并检查是否适合本机。':
		['A signed extension package (.fusion-ext.zip) can be uploaded and installed offline; its signature and its fit for this system are checked the same way.',
		 'İmzalı bir eklenti paketi (.fusion-ext.zip) yüklenip çevrimdışı kurulabilir; imzası ve bu sisteme uygunluğu aynı şekilde denetlenir.'],
	'选择文件': ['Choose a file', 'Dosya seç'],
	'正在上传': ['Uploading', 'Yükleniyor'],
	'文件名必须以 .fusion-ext.zip 结尾': ['The file name must end in .fusion-ext.zip', 'Dosya adı .fusion-ext.zip ile bitmelidir'],
	'上传失败': ['The upload failed', 'Yükleme başarısız'],
	'安装 ': ['Install ', 'Kurulsun mu: '],
	'更新 ': ['Update ', 'Güncellensin mi: '],
	'卸载 ': ['Remove ', 'Kaldırılsın mı: '],
	'？': ['?', '?'],
	'将下载约 ': ['About ', 'Yaklaşık '],
	' 并校验签名后安装。': [' will be downloaded and its signature checked, then it is installed.', ' indirilip imzası denetlendikten sonra kurulacak.'],
	' 并校验签名后更新，配置会保留；更新失败时退回当前版本。':
		[' will be downloaded and its signature checked, then the extension is updated; its settings are kept, and a failed update goes back to the installed version.',
		 ' indirilip imzası denetlendikten sonra eklenti güncellenecek; ayarları korunur, başarısız bir güncelleme kurulu sürüme döner.'],
	'将卸载它安装的软件包；修改过的配置文件会保留。': ['The packages it installed are removed; edited settings files stay.',
		'Kurduğu paketler kaldırılır; değiştirilmiş ayar dosyaları kalır.'],
	'安装上传的扩展包？': ['Install the uploaded package?', 'Yüklenen paket kurulsun mu?'],
	'校验签名并检查是否适合本机后安装。': ['Its signature and its fit for this system are checked, then it is installed.',
		'İmzası ve bu sisteme uygunluğu denetlenir, sonra kurulur.'],
	'继续': ['Continue', 'Devam'],
	'等待首次启动安装：': ['Waiting for the first boot to install: ', 'İlk açılışta kurulmayı bekliyor: '],
	'首次启动安装失败：': ['Not installed at the first boot: ', 'İlk açılışta kurulamadı: '],
	'扩展索引地址': ['Extension catalog source', 'Eklenti kataloğu kaynağı'],
	'默认：本项目 GitHub Releases 的 extensions 发布。可以改成镜像地址，镜像需同时提供索引、签名和扩展包。':
		['Default: the release “extensions” of this project’s GitHub Releases. A mirror must serve the catalog, its signature and the packages.',
		 'Varsayılan: projenin GitHub Releases sayfasındaki “extensions” sürümü. Bir yansı kataloğu, imzasını ve paketleri birlikte sunmalıdır.'],
	'保存': ['Save', 'Kaydet'],
	'恢复默认': ['Use the default', 'Varsayılanı kullan'],
	'扩展索引地址已保存': ['Catalog source saved', 'Katalog kaynağı kaydedildi'],
	'地址必须以 http:// 或 https:// 开头': ['The address must start with http:// or https://', 'Adres http:// veya https:// ile başlamalıdır'],
	'另一个更新操作正在进行': ['Another update operation is running', 'Başka bir güncelleme işlemi sürüyor'],
	'索引中没有这个扩展': ['The catalog does not offer this extension', 'Katalog bu eklentiyi sunmuyor'],
	'没有安装这个扩展': ['This extension is not installed', 'Bu eklenti kurulu değil'],
	'没有上传的扩展包': ['No uploaded package', 'Yüklenmiş paket yok'],
	'操作失败：': ['Failed: ', 'Başarısız: '],
	'运行记录': ['Log', 'Günlük'],
	'空闲': ['Idle', 'Boşta'],
	'正在获取扩展索引': ['Fetching the extension catalog', 'Eklenti kataloğu alınıyor'],
	'正在校验': ['Verifying', 'Doğrulanıyor'],
	'检查完成': ['Check finished', 'Denetim tamamlandı'],
	'正在下载': ['Downloading', 'İndiriliyor'],
	'正在安装': ['Installing', 'Kuruluyor'],
	'安装完成': ['Installed', 'Kuruldu'],
	'正在卸载': ['Removing', 'Kaldırılıyor'],
	'已卸载': ['Removed', 'Kaldırıldı'],
	'失败': ['Failed', 'Başarısız'],
	'已中断': ['Stopped', 'Durdu']
};
var STAGES = {idle: '空闲', fetching: '正在获取扩展索引', verifying: '正在校验', checked: '检查完成', downloading: '正在下载',
	installing: '正在安装', installed: '安装完成', removing: '正在卸载', removed: '已卸载'};
var ERRORS = {busy: '另一个更新操作正在进行', not_offered: '索引中没有这个扩展', not_installed: '没有安装这个扩展',
	no_upload: '没有上传的扩展包', invalid_source: '地址必须以 http:// 或 https:// 开头'};

// The device's last state record: an operation started from the page writes a new one (its own pid and time) a moment
// after the call returns, once its shell and Python are up.
function record(s) {
	return JSON.stringify((s && s.status) || {});
}
function t(text) {
	var lang = M.uiLanguage();
	return lang === 'zh' ? text : (words[text] || [text, text])[lang === 'tr' ? 1 : 0];
}
function el(tag, text, cls) {
	var node = document.createElement(tag);
	if (text != null) node.textContent = t(text);
	if (cls) node.className = cls;
	return node;
}
function raw(tag, text, cls) {
	var node = document.createElement(tag);
	node.textContent = text == null ? '' : String(text);
	if (cls) node.className = cls;
	return node;
}
function size(bytes) {
	return (M.fmtBytes ? M.fmtBytes(bytes) : Math.round(bytes / 1048576) + ' MB');
}
function described(entry) {
	var d = entry.description || {};
	return M.uiLanguage() === 'zh' ? (d.zh || d.en || '') : (d.en || d.zh || '');
}
var CSS = '.fx-list{display:grid;gap:.8em}.fx-item{border:1px solid rgba(127,127,127,.3);border-radius:.4em;padding:.7em .9em}' +
	'.fx-head{display:flex;gap:.6em;flex-wrap:wrap;align-items:baseline;justify-content:space-between}' +
	'.fx-head b{font-size:1.05em}.fx-meta{display:flex;gap:.3em 1.2em;flex-wrap:wrap;margin:.35em 0;font-size:.92em}' +
	'.fx-sources{font-size:.85em;overflow-wrap:anywhere}.fx-actions{display:flex;gap:.6em;flex-wrap:wrap;margin-top:.5em}' +
	'.fx-warn{color:#b45309}.fx-progress{width:100%;height:.6em}.fx-source{display:flex;gap:.6em;flex-wrap:wrap}' +
	'.fx-source input{flex:1 1 24em;min-width:0}.fx-log{white-space:pre-wrap;font-family:monospace;font-size:.85em;max-height:18em;overflow:auto}' +
	'.fx-upload{display:flex;gap:.6em;flex-wrap:wrap;align-items:center}';

return view.extend({
	load: function() {
		return callStatus().catch(function() { return {}; });
	},
	render: function(state) {
		var self = this;
		M.injectCss(); M.localizeMenu();
		self.disposed = false;
		self.root = el('div', null, 'mud mud-extensions');
		var style = document.createElement('style'); style.textContent = CSS;
		var heading = el('div');
		heading.append(el('h2', '扩展包'), el('p',
			'扩展包来自本项目发布的签名扩展索引，安装前校验签名。同一互斥组的扩展只能装一个。系统整包更新时会保留并重新安装已装的扩展。', 'mud-note'));
		var top = el('section', null, 'mud-card');
		self.state = el('div', null, 'mud-note fx-state');
		self.state.setAttribute('role', 'status'); self.state.setAttribute('aria-live', 'polite');
		self.progress = document.createElement('progress'); self.progress.className = 'fx-progress'; self.progress.hidden = true;
		self.notice = el('div', null, 'mud-note fx-notice');
		var actions = el('div', null, 'fx-actions');
		self.checkButton = el('button', '检查扩展', 'mud-btn');
		self.checkButton.onclick = function() { self.start(callCheck); };
		actions.append(self.checkButton);
		top.append(actions, self.state, self.progress, self.notice);
		self.installedCard = el('section', null, 'mud-card fx-installed');
		self.offeredCard = el('section', null, 'mud-card fx-offered');
		var upload = el('section', null, 'mud-card');
		upload.append(el('h3', '上传扩展包'), el('p', '可以上传签名的扩展包（.fusion-ext.zip）离线安装，同样校验签名并检查是否适合本机。', 'mud-note'));
		var uploadRow = el('div', null, 'fx-upload');
		self.fileInput = document.createElement('input'); self.fileInput.type = 'file'; self.fileInput.accept = '.zip';
		self.fileInput.setAttribute('aria-label', t('选择文件'));
		self.uploadButton = el('button', '上传扩展包', 'mud-btn');
		self.uploadButton.onclick = function() { self.upload(); };
		uploadRow.append(self.fileInput, self.uploadButton); upload.append(uploadRow);
		var source = el('section', null, 'mud-card');
		source.append(el('h3', '扩展索引地址'), el('p', '默认：本项目 GitHub Releases 的 extensions 发布。可以改成镜像地址，镜像需同时提供索引、签名和扩展包。', 'mud-note'));
		var row = el('div', null, 'fx-source');
		self.sourceInput = document.createElement('input'); self.sourceInput.type = 'url'; self.sourceInput.maxLength = 512;
		self.sourceInput.setAttribute('aria-label', t('扩展索引地址'));
		var save = el('button', '保存', 'mud-btn'), reset = el('button', '恢复默认', 'mud-btn');
		save.onclick = function() { self.saveSource(self.sourceInput.value.trim()); };
		reset.onclick = function() { self.saveSource(''); };
		row.append(self.sourceInput, save, reset); source.append(row);
		self.logBox = document.createElement('details'); self.logBox.className = 'mud-card';
		self.logBox.append(el('summary', '运行记录')); self.logText = raw('div', '', 'fx-log'); self.logBox.append(self.logText);
		self.root.append(style, heading, top, self.installedCard, self.offeredCard, upload, source, self.logBox);
		self.paint(state || {});
		// The catalog is checked when the page is opened (and on request), never in the background.
		if (!state || !state.running) setTimeout(function() { if (!self.disposed && self.root.isConnected) self.start(callCheck, true); }, 0);
		else self.watch();
		return self.root;
	},
	paint: function(s) {
		var self = this;
		self.data = s;
		var status = s.status || {}, running = !!s.running || !!self.started;
		var stage = STAGES[status.stage] || status.stage || '空闲';
		var text = t(stage);
		if (status.result === 'failed') text = t('失败') + ' · ' + t(stage) + (status.message === 'stopped' ? ' · ' + t('已中断') : status.message ? ' · ' + status.message : '');
		else if (status.result === 'done' && status.message) text = t(stage) + ' · ' + status.message;
		self.state.textContent = text;
		if (s.progress && s.progress.total > 0) {
			self.progress.hidden = false; self.progress.max = s.progress.total; self.progress.value = Math.min(s.progress.done, s.progress.total);
		} else self.progress.hidden = true;
		self.notice.replaceChildren();
		if (s.pending && s.pending.length) self.notice.append(raw('div', t('等待首次启动安装：') + s.pending.join(', ')));
		var failed = ((s.last || {}).results || []).filter(function(r) { return r.status === 'failed' || r.status === 'interrupted'; });
		failed.forEach(function(r) { self.notice.append(raw('div', t('首次启动安装失败：') + r.file + (r.message ? ' · ' + r.message : ''), 'fx-warn')); });
		self.checkButton.disabled = running;
		var installed = s.installed || [], groups = {};
		installed.forEach(function(r) { if (r.group) groups[r.group] = r; });
		self.installedCard.replaceChildren(el('h3', '已安装'));
		var list = el('div', null, 'fx-list');
		if (!installed.length) list.append(el('div', '未安装扩展包', 'mud-note'));
		installed.forEach(function(r) {
			var item = el('div', null, 'fx-item'), head = el('div', null, 'fx-head');
			head.append(raw('b', r.name), raw('span', r.version));
			var meta = el('div', null, 'fx-meta');
			meta.append(raw('span', t('签名者') + ': ' + (r.signer || t('未签名'))));
			if (r.group) meta.append(raw('span', t('互斥组') + ': ' + r.group));
			if (s.catalog) meta.append(raw('span', r.update ? t('可更新到 ') + r.update : r.offered ? t('已是索引中的版本') : t('不在索引中')));
			var actions = el('div', null, 'fx-actions');
			if (r.update) {
				var update = el('button', '更新', 'mud-btn primary');
				update.disabled = running;
				update.onclick = function() { self.confirmInstall(self.offeredEntry(r.id), true); };
				actions.append(update);
			}
			var remove = el('button', '卸载', 'mud-btn warn');
			remove.disabled = running;
			remove.onclick = function() { self.confirmRemove(r); };
			actions.append(remove);
			item.append(head, meta, actions); list.append(item);
		});
		self.installedCard.append(list);
		self.offeredCard.replaceChildren(el('h3', '可安装'));
		var offered = (s.offered || []).filter(function(e) { return !e.installed; });
		var grid = el('div', null, 'fx-list');
		if (!s.catalog) grid.append(el('div', '尚未检查扩展索引', 'mud-note'));
		else if (!offered.length) grid.append(el('div', '没有适合本机的扩展包', 'mud-note'));
		offered.forEach(function(e) {
			var item = el('div', null, 'fx-item'), head = el('div', null, 'fx-head');
			head.append(raw('b', e.name), raw('span', e.version));
			var meta = el('div', null, 'fx-meta');
			meta.append(raw('span', t('大小') + ': ' + size(e.bytes)));
			if (e.group) meta.append(raw('span', t('互斥组') + ': ' + e.group));
			var about = raw('p', described(e));
			var sources = el('div', null, 'fx-sources');
			sources.append(raw('span', t('许可和源码') + ': ' + (e.sources || []).map(function(x) {
				return x.name + ' (' + x.license + ') ' + x.url; }).join(' · ')));
			var actions = el('div', null, 'fx-actions');
			var install = el('button', '安装', 'mud-btn primary');
			var other = e.group && groups[e.group];
			install.disabled = running || !!other;
			install.onclick = function() { self.confirmInstall(e, false); };
			actions.append(install);
			if (other) actions.append(raw('span', t('与已安装的 ') + other.name + t(' 同属互斥组，需先卸载它'), 'fx-warn'));
			item.append(head, meta, about, sources, actions); grid.append(item);
		});
		self.offeredCard.append(grid);
		self.uploadButton.disabled = running;
		if (document.activeElement !== self.sourceInput) self.sourceInput.value = s.source || '';
		self.sourceInput.placeholder = s.default_source || '';
		self.logText.textContent = (s.log || []).join('\n');
	},
	offeredEntry: function(id) {
		return ((this.data || {}).offered || []).filter(function(e) { return e.id === id; })[0];
	},
	refresh: function() {
		var self = this;
		return callStatus().then(function(s) { if (!self.disposed) self.paint(s || {}); return s || {}; });
	},
	// Ask for the state only while an operation runs, and after starting one until its first state record appears
	// (at most 30 s): an operation that started late or ended quickly must not leave the page showing the old state
	// (found on the U30 Air: an extension update took 2 s and the page kept the old version).
	watch: function() {
		var self = this;
		clearTimeout(self.timer);
		callStatus().then(function(s) {
			s = s || {};
			if (self.disposed) return;
			var started = self.started;
			if (s.running || !started || record(s) !== started.record || ++started.tries >= 30) self.started = null;
			self.paint(s);
			if (!self.root.isConnected) return;
			if (s.running) self.timer = setTimeout(function() { self.watch(); }, 2000);
			else if (self.started) self.timer = setTimeout(function() { self.watch(); }, 1000);
		}, function() {
			if (!self.disposed) self.timer = setTimeout(function() { self.watch(); }, 4000);
		});
	},
	start: function(call, quiet, arg) {
		var self = this;
		self.checkButton.disabled = true;
		return (arg === undefined ? call() : call(arg)).then(function(reply) {
			if (reply && reply.ok) {
				self.started = {record: record(self.data), tries: 0};
				self.timer = setTimeout(function() { self.watch(); }, 500);
			} else {
				var reason = reply && ERRORS[reply.error] ? t(ERRORS[reply.error]) : (reply && reply.error) || '';
				if (!quiet || (reply && reply.error !== 'busy')) M.toast(t('操作失败：') + reason, {type: 'error'});
				self.watch();
			}
		}, function(error) {
			M.toast(t('操作失败：') + (error && error.message || error), {type: 'error'});
			self.watch();
		});
	},
	confirmInstall: function(entry, update) {
		var self = this;
		if (!entry) return;
		M.confirmBox(t(update ? '更新 ' : '安装 ') + entry.name + ' ' + entry.version + t('？'),
			t('将下载约 ') + size(entry.bytes) + t(update ? ' 并校验签名后更新，配置会保留；更新失败时退回当前版本。' : ' 并校验签名后安装。'),
			{okText: t(update ? '更新' : '安装')}).then(function(ok) { if (ok) self.start(callInstall, false, entry.id); });
	},
	confirmRemove: function(record) {
		var self = this;
		M.confirmBox(t('卸载 ') + record.name + ' ' + record.version + t('？'), t('将卸载它安装的软件包；修改过的配置文件会保留。'),
			{okText: t('卸载'), danger: true}).then(function(ok) { if (ok) self.start(callRemove, false, record.id); });
	},
	// The file goes to the one path the ACL allows (cgi-io), then fusion-update checks and installs it.
	upload: function() {
		var self = this, file = self.fileInput.files && self.fileInput.files[0];
		if (!file) return;
		if (!/\.fusion-ext\.zip$/.test(file.name)) { M.toast(t('文件名必须以 .fusion-ext.zip 结尾'), {type: 'error'}); return; }
		var form = new FormData();
		form.append('sessionid', L.env.sessionid);
		form.append('filename', UPLOAD);
		form.append('filedata', file);
		self.uploadButton.disabled = true;
		self.state.textContent = t('正在上传') + ' · ' + file.name;
		self.progress.hidden = false; self.progress.max = file.size; self.progress.value = 0;
		var request = new XMLHttpRequest();
		request.open('POST', L.env.cgi_base + '/cgi-upload');
		request.upload.onprogress = function(event) { if (event.lengthComputable) self.progress.value = event.loaded; };
		request.onload = function() {
			self.progress.hidden = true;
			if (request.status !== 200) { M.toast(t('上传失败'), {type: 'error'}); self.watch(); return; }
			M.confirmBox(t('安装上传的扩展包？'), file.name + ' · ' + t('校验签名并检查是否适合本机后安装。'),
				{okText: t('安装')}).then(function(ok) { if (ok) self.start(callInstallUpload); else self.watch(); });
		};
		request.onerror = function() { self.progress.hidden = true; M.toast(t('上传失败'), {type: 'error'}); self.watch(); };
		request.send(form);
	},
	saveSource: function(url) {
		var self = this;
		if (url && !/^https?:\/\/[^\s"'<>\\]+$/.test(url)) { M.toast(t('地址必须以 http:// 或 https:// 开头'), {type: 'error'}); return; }
		callSetSource(url).then(function(reply) {
			if (reply && reply.ok) { M.toast(t('扩展索引地址已保存'), {type: 'success'}); self.refresh(); }
			else M.toast(t('操作失败：') + (reply && ERRORS[reply.error] ? t(ERRORS[reply.error]) : (reply && reply.error) || ''), {type: 'error'});
		});
	},
	handleSaveApply: null, handleSave: null, handleReset: null,
	remove: function() { this.disposed = true; clearTimeout(this.timer); }
});
