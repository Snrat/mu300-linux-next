'use strict';
'require view';
'require rpc';
'require ui';
'require mu300.common as M';

/* Extensions: signed extension packages through fusion-update and mu300-ext. The page checks the extension catalog
 * when it is opened or when asked, never in the background; it only asks for the state while an operation runs.
 * An uploaded file (a package or an extension bundle) is checked first; the page then lists what it offers this
 * system. Installing an extension of an installed one's group is a switch: it asks once, naming the extension that is
 * removed with its configuration. When a newer system is out the page says so and suggests updating it first; only an
 * extension that names a newer system as its oldest (needs_system) has to wait for it. */
var callStatus = rpc.declare({object: 'fusionextensions', method: 'status', expect: {'': {}}});
var callCheck = rpc.declare({object: 'fusionextensions', method: 'check', expect: {'': {}}});
var callInstall = rpc.declare({object: 'fusionextensions', method: 'install', params: ['id', 'confirm_switch'], expect: {'': {}}});
var callRemove = rpc.declare({object: 'fusionextensions', method: 'remove', params: ['id'], expect: {'': {}}});
var callInspectUpload = rpc.declare({object: 'fusionextensions', method: 'inspect_upload', expect: {'': {}}});
var callInstallUpload = rpc.declare({object: 'fusionextensions', method: 'install_upload', params: ['id', 'confirm_switch'], expect: {'': {}}});
var callSetSource = rpc.declare({object: 'fusionextensions', method: 'set_source', params: ['url'], expect: {'': {}}});
var UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-extension.fusion-ext.zip';
// LuCI keeps the menu in the browser session, so an extension's pages stayed out of the navigation until the next
// login (found on the U30 Air with Nikki). Like LuCI's own package manager, drop that copy: the next page asks for
// the menu again.
function freshMenu() {
	if (ui.menu && ui.menu.flushCache) ui.menu.flushCache();
}
function installedKey(s) {
	return (s.installed || []).map(function(r) { return r.id + ' ' + r.version; }).sort().join(',');
}

var words = {
	'扩展包': ['Extensions', 'Eklentiler'],
	'扩展包来自本项目发布的签名扩展索引，安装前校验签名。同一互斥组的扩展只能装一个，切换时卸载已装的那个并删除它的配置。系统整包更新时会保留并重新安装已装的扩展。':
		['Extensions come from this project’s signed extension catalog; every package’s signature is checked before it is installed. Only one extension of a mutually exclusive group can be installed; switching removes the installed one and deletes its configuration. A full system update keeps the installed extensions and installs them again.',
		 'Eklentiler projenin imzalı eklenti kataloğundan gelir; her paketin imzası kurulmadan önce denetlenir. Birbirini dışlayan bir gruptan yalnızca bir eklenti kurulabilir; geçiş kurulu olanı kaldırır ve yapılandırmasını siler. Tam sistem güncellemesi kurulu eklentileri korur ve yeniden kurar.'],
	'已安装': ['Installed', 'Kurulu'],
	'扩展的菜单入口已更新，打开其他页面后显示': ['The extensions’ menu entries are updated; they show once another page is opened', 'Eklentilerin menü girişleri güncellendi; başka bir sayfa açılınca görünür'],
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
	'与已安装的 {from} 同属互斥组；切换会卸载 {from} 并删除它的配置':
		['In the same group as the installed {from}; switching removes {from} and deletes its configuration',
		 'Kurulu {from} ile aynı grupta; geçiş {from} eklentisini kaldırır ve yapılandırmasını siler'],
	'检查扩展': ['Check for extensions', 'Eklentileri denetle'],
	'安装': ['Install', 'Kur'],
	'更新': ['Update', 'Güncelle'],
	'切换': ['Switch', 'Geç'],
	'卸载': ['Remove', 'Kaldır'],
	'系统有新版本 {version}，建议先升级系统，再更新扩展。':
		['System {version} is out; update the system first, then the extensions.',
		 'Sistem {version} yayımlandı; önce sistemi, sonra eklentileri güncelleyin.'],
	'去升级系统': ['Go to the system update', 'Sistem güncellemesine git'],
	'需要系统 {version} 或更新的版本，请先升级系统': ['Needs system {version} or newer; update the system first',
		'Sistem {version} veya daha yenisi gerekir; önce sistemi güncelleyin'],
	'这个扩展需要更新的系统，请先升级系统': ['This extension needs a newer system; update the system first',
		'Bu eklenti daha yeni bir sistem gerektiriyor; önce sistemi güncelleyin'],
	'已安装此版本': ['This version is installed', 'Bu sürüm kurulu'],
	'上传扩展包': ['Upload an extension package', 'Eklenti paketi yükle'],
	'可以上传签名的扩展包（.fusion-ext.zip）或扩展合集（fusion-extensions-bundle.zip）离线安装。上传后先校验签名和是否适合本机，再选择要安装的扩展。':
		['A signed extension package (.fusion-ext.zip) or extension bundle (fusion-extensions-bundle.zip) can be uploaded and installed offline. It is checked first (signature, fit for this system); then choose the extension to install.',
		 'İmzalı bir eklenti paketi (.fusion-ext.zip) ya da eklenti derlemesi (fusion-extensions-bundle.zip) yüklenip çevrimdışı kurulabilir. Önce denetlenir (imza, bu sisteme uygunluk); sonra kurulacak eklenti seçilir.'],
	'选择文件': ['Choose a file', 'Dosya seç'],
	'正在上传': ['Uploading', 'Yükleniyor'],
	'文件名必须以 .zip 结尾': ['The file name must end in .zip', 'Dosya adı .zip ile bitmelidir'],
	'上传失败': ['The upload failed', 'Yükleme başarısız'],
	'上传的扩展合集': ['Uploaded extension bundle', 'Yüklenen eklenti derlemesi'],
	'上传的扩展包': ['Uploaded extension package', 'Yüklenen eklenti paketi'],
	'发布于 ': ['Published ', 'Yayın: '],
	'合集里没有适合本机的扩展': ['The bundle has no extension for this system', 'Derlemede bu sisteme uygun eklenti yok'],
	'另有 {n} 个扩展适合其他系统': ['{n} more for other systems', 'Diğer sistemler için {n} tane daha'],
	'上传的文件尚未校验': ['The uploaded file has not been checked yet', 'Yüklenen dosya henüz denetlenmedi'],
	'校验上传的文件': ['Check the uploaded file', 'Yüklenen dosyayı denetle'],
	'安装 ': ['Install ', 'Kurulsun mu: '],
	'更新 ': ['Update ', 'Güncellensin mi: '],
	'卸载 ': ['Remove ', 'Kaldırılsın mı: '],
	'？': ['?', '?'],
	'切换到 {name} {version}？': ['Switch to {name} {version}?', '{name} {version} sürümüne geçilsin mi?'],
	'将下载约 ': ['About ', 'Yaklaşık '],
	' 并校验签名后安装。': [' will be downloaded and its signature checked, then it is installed.', ' indirilip imzası denetlendikten sonra kurulacak.'],
	' 并校验签名后更新，配置会保留；更新失败时退回当前版本。':
		[' will be downloaded and its signature checked, then the extension is updated; its settings are kept, and a failed update goes back to the installed version.',
		 ' indirilip imzası denetlendikten sonra eklenti güncellenecek; ayarları korunur, başarısız bir güncelleme kurulu sürüme döner.'],
	'校验签名并检查是否适合本机后安装。': ['Its signature and its fit for this system are checked, then it is installed.',
		'İmzası ve bu sisteme uygunluğu denetlenir, sonra kurulur.'],
	'校验签名后更新，配置会保留；更新失败时退回当前版本。':
		['Its signature is checked, then the extension is updated; its settings are kept, and a failed update goes back to the installed version.',
		 'İmzası denetlenir, sonra eklenti güncellenir; ayarları korunur, başarısız bir güncelleme kurulu sürüme döner.'],
	'将卸载 {from} {from_version} 并删除它的配置：/etc/config 中它的设置、只属于它的 /etc 目录和 /etc/mu300/orphaned-config 中保存的设置，不保留备份。然后下载约 {size}，校验签名后安装 {name}。安装失败时恢复 {from} 和它的配置。':
		['{from} {from_version} is removed and its configuration deleted: its settings in /etc/config, the /etc directories only it uses and its settings kept in /etc/mu300/orphaned-config; no copy is kept. Then about {size} is downloaded and {name} is installed once its signature is checked. If that fails, {from} and its configuration are put back.',
		 '{from} {from_version} kaldırılır ve yapılandırması silinir: /etc/config içindeki ayarları, yalnızca onun kullandığı /etc dizinleri ve /etc/mu300/orphaned-config içinde saklanan ayarları; kopya tutulmaz. Ardından yaklaşık {size} indirilir ve imzası denetlenince {name} kurulur. Başarısız olursa {from} ve yapılandırması geri yüklenir.'],
	'将卸载 {from} {from_version} 并删除它的配置：/etc/config 中它的设置、只属于它的 /etc 目录和 /etc/mu300/orphaned-config 中保存的设置，不保留备份。然后校验签名和是否适合本机，再安装 {name}。安装失败时恢复 {from} 和它的配置。':
		['{from} {from_version} is removed and its configuration deleted: its settings in /etc/config, the /etc directories only it uses and its settings kept in /etc/mu300/orphaned-config; no copy is kept. Then {name} is installed once its signature and its fit for this system are checked. If that fails, {from} and its configuration are put back.',
		 '{from} {from_version} kaldırılır ve yapılandırması silinir: /etc/config içindeki ayarları, yalnızca onun kullandığı /etc dizinleri ve /etc/mu300/orphaned-config içinde saklanan ayarları; kopya tutulmaz. Ardından imzası ve bu sisteme uygunluğu denetlenince {name} kurulur. Başarısız olursa {from} ve yapılandırması geri yüklenir.'],
	'将卸载它安装的软件包；修改过的配置文件会保留。': ['The packages it installed are removed; edited settings files stay.',
		'Kurduğu paketler kaldırılır; değiştirilmiş ayar dosyaları kalır.'],
	'等待首次启动安装：': ['Waiting for the first boot to install: ', 'İlk açılışta kurulmayı bekliyor: '],
	'首次启动安装失败：': ['Not installed at the first boot: ', 'İlk açılışta kurulamadı: '],
	'上次切换未能恢复原来的扩展：它的安装包和配置保存在 /etc/mu300/extensions/.switch（见 .switch-failed.json）':
		['An earlier switch could not put the previous extension back: its package and configuration are kept in /etc/mu300/extensions/.switch (see .switch-failed.json)',
		 'Önceki bir geçiş eski eklentiyi geri yükleyemedi: paketi ve yapılandırması /etc/mu300/extensions/.switch içinde saklanıyor (.switch-failed.json dosyasına bakın)'],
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
	'扩展 id 无效': ['Not an extension id', 'Geçersiz eklenti kimliği'],
	'操作失败：': ['Failed: ', 'Başarısız: '],
	'运行记录': ['Log', 'Günlük'],
	'空闲': ['Idle', 'Boşta'],
	'正在获取扩展索引': ['Fetching the extension catalog', 'Eklenti kataloğu alınıyor'],
	'正在校验': ['Verifying', 'Doğrulanıyor'],
	'检查完成': ['Check finished', 'Denetim tamamlandı'],
	'上传的文件已校验': ['Uploaded file checked', 'Yüklenen dosya denetlendi'],
	'正在下载': ['Downloading', 'İndiriliyor'],
	'正在安装': ['Installing', 'Kuruluyor'],
	'安装完成': ['Installed', 'Kuruldu'],
	'正在卸载': ['Removing', 'Kaldırılıyor'],
	'已卸载': ['Removed', 'Kaldırıldı'],
	'失败': ['Failed', 'Başarısız'],
	'已中断': ['Stopped', 'Durdu']
};
var STAGES = {idle: '空闲', fetching: '正在获取扩展索引', verifying: '正在校验', checked: '检查完成', inspected: '上传的文件已校验',
	downloading: '正在下载', installing: '正在安装', installed: '安装完成', removing: '正在卸载', removed: '已卸载'};
var ERRORS = {busy: '另一个更新操作正在进行', not_offered: '索引中没有这个扩展', not_installed: '没有安装这个扩展',
	no_upload: '没有上传的扩展包', not_inspected: '上传的文件尚未校验', invalid_id: '扩展 id 无效',
	needs_system: '这个扩展需要更新的系统，请先升级系统',
	invalid_source: '地址必须以 http:// 或 https:// 开头'};

// The device's last state record: an operation started from the page writes a new one (its own pid and time) a moment
// after the call returns, once its shell and Python are up.
function record(s) {
	return JSON.stringify((s && s.status) || {});
}
function t(text) {
	var lang = M.uiLanguage();
	return lang === 'zh' ? text : (words[text] || [text, text])[lang === 'tr' ? 1 : 0];
}
// a translated text with its {name} slots filled in
function fill(text, vars) {
	return text.replace(/\{(\w+)\}/g, function(slot, name) { return vars[name] != null ? String(vars[name]) : slot; });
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
function licences(entry) {
	var box = el('div', null, 'fx-sources');
	box.append(raw('span', t('许可和源码') + ': ' + (entry.sources || []).map(function(x) {
		return x.name + ' (' + x.license + ') ' + x.url; }).join(' · ')));
	return box;
}
var CSS = '.fx-list{display:grid;gap:.8em}.fx-item{border:1px solid rgba(127,127,127,.3);border-radius:.4em;padding:.7em .9em}' +
	'.fx-head{display:flex;gap:.6em;flex-wrap:wrap;align-items:baseline;justify-content:space-between}' +
	'.fx-head b{font-size:1.05em}.fx-meta{display:flex;gap:.3em 1.2em;flex-wrap:wrap;margin:.35em 0;font-size:.92em}' +
	'.fx-sources{font-size:.85em;overflow-wrap:anywhere}.fx-actions{display:flex;gap:.6em;flex-wrap:wrap;align-items:center;margin-top:.5em}' +
	'.fx-warn{color:#b45309}.fx-progress{width:100%;height:.6em}.fx-source{display:flex;gap:.6em;flex-wrap:wrap}' +
	'.fx-source input{flex:1 1 24em;min-width:0}.fx-log{white-space:pre-wrap;font-family:monospace;font-size:.85em;max-height:18em;overflow:auto}' +
	'.fx-upload{display:flex;gap:.6em;flex-wrap:wrap;align-items:center}.fx-uploaded{margin-top:.8em}';

return view.extend({
	load: function() {
		return callStatus().catch(function() { return {}; });
	},
	render: function(state) {
		var self = this;
		M.injectCss(); M.localizeMenu();
		self.disposed = false; self.waited = 0;
		// extensions installed elsewhere (another tab, the first boot) may not be in the menu this session keeps
		freshMenu(); self.installedKey = null; self.menuChanged = false;
		self.root = el('div', null, 'mud mud-extensions');
		var style = document.createElement('style'); style.textContent = CSS;
		var heading = el('div');
		heading.append(el('h2', '扩展包'), el('p',
			'扩展包来自本项目发布的签名扩展索引，安装前校验签名。同一互斥组的扩展只能装一个，切换时卸载已装的那个并删除它的配置。系统整包更新时会保留并重新安装已装的扩展。', 'mud-note'));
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
		var upload = el('section', null, 'mud-card fx-upload-card');
		upload.append(el('h3', '上传扩展包'), el('p', '可以上传签名的扩展包（.fusion-ext.zip）或扩展合集（fusion-extensions-bundle.zip）离线安装。上传后先校验签名和是否适合本机，再选择要安装的扩展。', 'mud-note'));
		var uploadRow = el('div', null, 'fx-upload');
		self.fileInput = document.createElement('input'); self.fileInput.type = 'file'; self.fileInput.accept = '.zip';
		self.fileInput.setAttribute('aria-label', t('选择文件'));
		self.uploadButton = el('button', '上传扩展包', 'mud-btn');
		self.uploadButton.onclick = function() { self.upload(); };
		uploadRow.append(self.fileInput, self.uploadButton);
		self.uploadedBox = el('div', null, 'fx-uploaded');
		upload.append(uploadRow, self.uploadedBox);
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
	// the suggestion to update the system first, while the last look at the release index found a newer one
	systemNote: function() {
		var newer = ((this.data || {}).system || {}).newer;
		return newer ? fill(t('系统有新版本 {version}，建议先升级系统，再更新扩展。'), {version: newer}) : '';
	},
	// why a package cannot be installed on this system yet
	needsNote: function(version) {
		return raw('span', fill(t('需要系统 {version} 或更新的版本，请先升级系统'), {version: version}), 'fx-warn fx-needs');
	},
	// the button of an extension the page offers (from the catalog or an uploaded file): install, update, or switch
	// when another extension of its group is installed
	offerButton: function(entry, other, running, upload) {
		var self = this;
		var mode = entry.installed ? 'update' : other ? 'switch' : 'install';
		var button = el('button', mode === 'update' ? '更新' : mode === 'switch' ? '切换' : '安装',
			'mud-btn ' + (mode === 'switch' ? 'warn' : 'primary'));
		button.disabled = running || !!entry.needs_system;
		button.onclick = function() { self.confirmInstall(entry, {mode: mode, from: other, upload: upload}); };
		return button;
	},
	switchNote: function(other) {
		return raw('span', fill(t('与已安装的 {from} 同属互斥组；切换会卸载 {from} 并删除它的配置'), {from: other.name}), 'fx-warn');
	},
	paint: function(s) {
		var self = this;
		self.data = s;
		var status = s.status || {}, running = !!s.running || !!self.started;
		// only a state that lists the installed extensions counts (a failed status call has no list)
		var key = Array.isArray(s.installed) ? installedKey(s) : null;
		if (key != null && self.installedKey != null && key !== self.installedKey) { freshMenu(); self.menuChanged = true; }
		if (key != null) self.installedKey = key;
		var stage = STAGES[status.stage] || status.stage || '空闲';
		var text = t(stage);
		// fusion-update's message: its Chinese text on a Chinese page, else the English one
		var detail = M.uiLanguage() === 'zh' && status.message_zh ? status.message_zh
			: /^stopped( during |$)/.test(status.message || '') ? t('已中断') : status.message || '';
		if (status.result === 'failed') text = t('失败') + ' · ' + t(stage) + (detail ? ' · ' + detail : '');
		else if (status.result === 'done' && detail) text = t(stage) + ' · ' + detail;
		self.state.textContent = text;
		if (s.progress && s.progress.total > 0) {
			self.progress.hidden = false; self.progress.max = s.progress.total; self.progress.value = Math.min(s.progress.done, s.progress.total);
		} else self.progress.hidden = true;
		self.notice.replaceChildren();
		if (self.systemNote()) {
			var first = raw('div', self.systemNote() + ' ', 'fx-system'), link = el('a', '去升级系统');
			link.href = L.url('admin', 'system', 'fusion-update');
			first.append(link); self.notice.append(first);
		}
		if (self.menuChanged) self.notice.append(el('div', '扩展的菜单入口已更新，打开其他页面后显示', 'mud-note'));
		if (s.switch_failed) self.notice.append(el('div', '上次切换未能恢复原来的扩展：它的安装包和配置保存在 /etc/mu300/extensions/.switch（见 .switch-failed.json）', 'fx-warn'));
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
				update.disabled = running || !!r.needs_system;
				update.onclick = function() { self.confirmInstall(self.offeredEntry(r.id), {mode: 'update'}); };
				actions.append(update);
			}
			var remove = el('button', '卸载', 'mud-btn warn');
			remove.disabled = running;
			remove.onclick = function() { self.confirmRemove(r); };
			actions.append(remove);
			if (r.update && r.needs_system) actions.append(self.needsNote(r.needs_system));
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
			var other = e.group && groups[e.group];
			var actions = el('div', null, 'fx-actions');
			actions.append(self.offerButton(e, other || null, running, false));
			if (e.needs_system) actions.append(self.needsNote(e.needs_system));
			if (other) actions.append(self.switchNote(other));
			item.append(head, meta, raw('p', described(e)), licences(e), actions); grid.append(item);
		});
		self.offeredCard.append(grid);
		self.paintUpload(s, running);
		self.uploadButton.disabled = running;
		if (document.activeElement !== self.sourceInput) self.sourceInput.value = s.source || '';
		self.sourceInput.placeholder = s.default_source || '';
		self.logText.textContent = (s.log || []).join('\n');
	},
	// what the uploaded file offers (after its check): one row per extension, each with its own button
	paintUpload: function(s, running) {
		var self = this, up = s.upload;
		self.uploadedBox.replaceChildren();
		if (!up) {
			if (s.uploaded && !running) {
				var again = el('button', '校验上传的文件', 'mud-btn');
				again.onclick = function() { self.start(callInspectUpload); };
				self.uploadedBox.append(el('p', '上传的文件尚未校验', 'mud-note'), again);
			}
			return;
		}
		var meta = el('div', null, 'fx-meta');
		meta.append(el('b', up.kind === 'bundle' ? '上传的扩展合集' : '上传的扩展包'));
		if (up.published) meta.append(raw('span', t('发布于 ') + up.published));
		meta.append(raw('span', t('签名者') + ': ' + (up.signer || t('未签名'))));
		var grid = el('div', null, 'fx-list');
		var rows = up.extensions || [];
		if (!rows.length) grid.append(el('div', '合集里没有适合本机的扩展', 'mud-note'));
		rows.forEach(function(e) {
			var item = el('div', null, 'fx-item'), head = el('div', null, 'fx-head');
			head.append(raw('b', e.name), raw('span', e.version));
			var info = el('div', null, 'fx-meta');
			info.append(raw('span', t('大小') + ': ' + size(e.bytes)));
			if (e.group) info.append(raw('span', t('互斥组') + ': ' + e.group));
			var actions = el('div', null, 'fx-actions');
			if (e.present) actions.append(el('span', '已安装此版本', 'mud-note'));
			else {
				actions.append(self.offerButton(e, e.installed ? null : e.conflict, running, true));
				if (e.needs_system) actions.append(self.needsNote(e.needs_system));
				if (!e.installed && e.conflict) actions.append(self.switchNote(e.conflict));
			}
			item.append(head, info, raw('p', described(e)));
			if (e.sources) item.append(licences(e));
			item.append(actions); grid.append(item);
		});
		self.uploadedBox.append(meta, grid);
		if (up.other) self.uploadedBox.append(raw('p', fill(t('另有 {n} 个扩展适合其他系统'), {n: up.other}), 'mud-note'));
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
	start: function(call, quiet, args) {
		var self = this;
		self.checkButton.disabled = true;
		return call.apply(null, args || []).then(function(reply) {
			if (reply && reply.ok) {
				self.started = {record: record(self.data), tries: 0};
				self.timer = setTimeout(function() { self.watch(); }, 500);
			} else if (quiet && reply && reply.error === 'busy' && ++self.waited <= 20) {
				// the other page's check still runs (it holds the same lock): this page's own check follows it
				self.refresh();
				self.timer = setTimeout(function() { if (!self.disposed && self.root.isConnected) self.start(call, true); }, 3000);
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
	// One confirmation for every way to install: how.mode install, update or switch (how.from: the installed extension
	// that is removed with its configuration), how.upload for the uploaded file instead of the catalog.
	confirmInstall: function(entry, how) {
		var self = this;
		if (!entry || entry.needs_system) return;
		var mode = how.mode, from = how.from, upload = !!how.upload, title, body;
		if (mode === 'switch') {
			title = fill(t('切换到 {name} {version}？'), {name: entry.name, version: entry.version});
			body = fill(t(upload ? '将卸载 {from} {from_version} 并删除它的配置：/etc/config 中它的设置、只属于它的 /etc 目录和 /etc/mu300/orphaned-config 中保存的设置，不保留备份。然后校验签名和是否适合本机，再安装 {name}。安装失败时恢复 {from} 和它的配置。'
				: '将卸载 {from} {from_version} 并删除它的配置：/etc/config 中它的设置、只属于它的 /etc 目录和 /etc/mu300/orphaned-config 中保存的设置，不保留备份。然后下载约 {size}，校验签名后安装 {name}。安装失败时恢复 {from} 和它的配置。'),
				{from: from.name, from_version: from.version, name: entry.name, size: size(entry.bytes)});
		} else {
			title = t(mode === 'update' ? '更新 ' : '安装 ') + entry.name + ' ' + entry.version + t('？');
			body = upload ? t(mode === 'update' ? '校验签名后更新，配置会保留；更新失败时退回当前版本。' : '校验签名并检查是否适合本机后安装。')
				: t('将下载约 ') + size(entry.bytes) + t(mode === 'update' ? ' 并校验签名后更新，配置会保留；更新失败时退回当前版本。' : ' 并校验签名后安装。');
			if (mode === 'update' && self.systemNote()) body += ' ' + self.systemNote();
		}
		M.confirmBox(title, body, {okText: t(mode === 'switch' ? '切换' : mode === 'update' ? '更新' : '安装'), danger: mode === 'switch'})
			.then(function(ok) {
				if (ok) self.start(upload ? callInstallUpload : callInstall, false, [entry.id, mode === 'switch']);
			});
	},
	confirmRemove: function(record) {
		var self = this;
		M.confirmBox(t('卸载 ') + record.name + ' ' + record.version + t('？'), t('将卸载它安装的软件包；修改过的配置文件会保留。'),
			{okText: t('卸载'), danger: true}).then(function(ok) { if (ok) self.start(callRemove, false, [record.id]); });
	},
	// The file goes to the one path the ACL allows (cgi-io); fusion-update then checks what it offers this system.
	upload: function() {
		var self = this, file = self.fileInput.files && self.fileInput.files[0];
		if (!file) return;
		if (!/\.zip$/i.test(file.name)) { M.toast(t('文件名必须以 .zip 结尾'), {type: 'error'}); return; }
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
			self.start(callInspectUpload);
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
