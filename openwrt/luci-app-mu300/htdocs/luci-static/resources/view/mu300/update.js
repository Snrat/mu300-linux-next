'use strict';
'require view';
'require rpc';
'require mu300.common as M';

/* System update: signed full releases through fusion-update. The page checks for a release when it is
 * opened or when asked, never in the background; it only asks for the state while an operation runs. A system update
 * puts the installed extensions back as they were: once no newer system is out, the page names those with an update. */
var callStatus = rpc.declare({object: 'fusionupdate', method: 'status', expect: {'': {}}});
var callCheck = rpc.declare({object: 'fusionupdate', method: 'check', expect: {'': {}}});
var callUpgrade = rpc.declare({object: 'fusionupdate', method: 'upgrade', expect: {'': {}}});
var callRollback = rpc.declare({object: 'fusionupdate', method: 'rollback', expect: {'': {}}});
var callSetSource = rpc.declare({object: 'fusionupdate', method: 'set_source', params: ['url'], expect: {'': {}}});
var callInspectUpload = rpc.declare({object: 'fusionupdate', method: 'inspect_upload', expect: {'': {}}});
var callApplyUpload = rpc.declare({object: 'fusionupdate', method: 'apply_upload', expect: {'': {}}});
var callExtensions = rpc.declare({object: 'fusionextensions', method: 'status', expect: {'': {}}});
// where an uploaded release goes (the ACL allows the page to write this one file); fusion-update checks it before
// the page offers to install it, and deletes it once it is installed or refused
var UPLOAD = '/mnt/mu300-disk/.fusion-update/upload-system.zip';

var words = {
	'系统更新': ['System update', 'Sistem güncellemesi'],
	'当前版本': ['Installed version', 'Yüklü sürüm'],
	'最新版本': ['Newest release', 'En yeni sürüm'],
	'尚未检查': ['Not checked yet', 'Henüz denetlenmedi'],
	'已是最新版本': ['Up to date', 'Güncel'],
	'有新版本': ['A newer release is available', 'Daha yeni bir sürüm var'],
	'发布日期': ['Published', 'Yayın tarihi'],
	'下载大小': ['Download size', 'İndirme boyutu'],
	'更新说明': ['Release notes', 'Sürüm notları'],
	'检查更新': ['Check for updates', 'Güncellemeleri denetle'],
	'下载并升级': ['Download and update', 'İndir ve güncelle'],
	'回退到上一版本': ['Roll back to the previous version', 'Önceki sürüme dön'],
	'可回退到': ['Can roll back to', 'Geri dönülebilecek sürüm'],
	'更新源': ['Update source', 'Güncelleme kaynağı'],
	'默认：本项目的 GitHub Releases。可以改成镜像地址，镜像需同时提供版本索引、签名和安装包。':
		['Default: this project’s GitHub Releases. A mirror must serve the index, its signature and the bundle.',
		 'Varsayılan: projenin GitHub Releases sayfası. Bir yansı dizini, imzasını ve paketi birlikte sunmalıdır.'],
	'保存': ['Save', 'Kaydet'],
	'恢复默认': ['Use the default', 'Varsayılanı kullan'],
	'更新源已保存': ['Update source saved', 'Güncelleme kaynağı kaydedildi'],
	'地址必须以 http:// 或 https:// 开头': ['The address must start with http:// or https://', 'Adres http:// veya https:// ile başlamalıdır'],
	'只安装签名正确、比当前版本新的完整发行包。设置、账号和自装软件包会保留，旧系统保留为可回退的上一版本。':
		['Only signed full releases newer than the installed one are installed. Settings, accounts and your packages are kept; the old system stays as the previous version you can roll back to.',
		 'Yalnızca imzalı ve yüklü olandan yeni tam sürümler kurulur. Ayarlar, hesaplar ve paketleriniz korunur; eski sistem geri dönülebilecek önceki sürüm olarak kalır.'],
	'升级到 ': ['Update to ', 'Şu sürüme güncelle: '],
	'？': ['?', '?'],
	'将下载约 ': ['About ', 'Yaklaşık '],
	' 并校验签名，然后安装新系统和启动镜像。设置、账号和自装软件包会保留。':
		[' will be downloaded and its signature checked, then the new system and boot image are installed. Settings, accounts and your packages are kept.',
		 ' indirilip imzası denetlenecek, sonra yeni sistem ve önyükleme görüntüsü kurulacak. Ayarlar, hesaplar ve paketleriniz korunur.'],
	'继续': ['Continue', 'Devam'],
	'确认开始升级': ['Start the update', 'Güncellemeyi başlat'],
	'升级完成后设备会自动重启，期间网络会断开。请保持供电，不要拔电或重复操作。':
		['The device restarts by itself when the update is installed, and the network drops meanwhile. Keep it powered and do not start anything else.',
		 'Güncelleme kurulunca cihaz kendiliğinden yeniden başlar ve ağ bu sırada kesilir. Güç bağlı kalsın, başka işlem başlatmayın.'],
	'开始升级': ['Update now', 'Şimdi güncelle'],
	'回退到上一版本？': ['Roll back to the previous version?', 'Önceki sürüme dönülsün mü?'],
	'将恢复上一版本的系统和启动镜像，然后自动重启。': ['The previous system and boot image are restored, then the device restarts.',
		'Önceki sistem ve önyükleme görüntüsü geri yüklenir, ardından cihaz yeniden başlar.'],
	'回退': ['Roll back', 'Geri dön'],
	'设备正在重启，稍后刷新本页面。': ['The device is restarting. Reload this page in a moment.', 'Cihaz yeniden başlıyor. Birazdan bu sayfayı yenileyin.'],
	'另一个更新操作正在进行': ['Another update operation is running', 'Başka bir güncelleme işlemi sürüyor'],
	'没有可安装的新版本': ['No newer release to install', 'Kurulacak daha yeni sürüm yok'],
	'没有可回退的上一版本': ['No previous version is kept', 'Saklanan önceki sürüm yok'],
	'操作失败：': ['Failed: ', 'Başarısız: '],
	'运行记录': ['Log', 'Günlük'],
	'空闲': ['Idle', 'Boşta'],
	'正在获取版本信息': ['Fetching the release index', 'Sürüm dizini alınıyor'],
	'正在校验': ['Verifying', 'Doğrulanıyor'],
	'检查完成': ['Check finished', 'Denetim tamamlandı'],
	'正在下载': ['Downloading', 'İndiriliyor'],
	'下载完成': ['Downloaded', 'İndirildi'],
	'正在准备新系统': ['Preparing the new system', 'Yeni sistem hazırlanıyor'],
	'正在生成启动镜像': ['Building the boot image', 'Önyükleme görüntüsü oluşturuluyor'],
	'正在安装新系统并迁移设置': ['Installing the new system and carrying the settings over', 'Yeni sistem kuruluyor, ayarlar aktarılıyor'],
	'正在准备扩展包': ['Preparing the extensions', 'Eklentiler hazırlanıyor'],
	'正在写入启动分区': ['Writing the boot partition', 'Önyükleme bölümü yazılıyor'],
	'安装完成，正在重启': ['Installed; restarting', 'Kuruldu; yeniden başlatılıyor'],
	'正在切换系统': ['Switching systems', 'Sistemler değiştiriliyor'],
	'已回退，正在重启': ['Rolled back; restarting', 'Geri dönüldü; yeniden başlatılıyor'],
	'已清理': ['Cleaned up', 'Temizlendi'],
	'失败': ['Failed', 'Başarısız'],
	'已中断': ['Stopped', 'Durdu'],
	'上传系统包': ['Upload a release', 'Sürüm yükle'],
	'可以上传签名的 Fusion 发行包（例如 MU300-fusion-版本-device-update.zip）离线升级。上传后先校验签名、机型和版本，再确认安装；只装比当前版本新的发行包。':
		['A signed Fusion release (such as MU300-fusion-version-device-update.zip) can be uploaded to update offline. It is checked first (signature, model, version), then installed once you confirm; only a release newer than the installed one is accepted.',
		 'İmzalı bir Fusion sürümü (ör. MU300-fusion-sürüm-device-update.zip) çevrimdışı güncelleme için yüklenebilir. Önce denetlenir (imza, model, sürüm), onaylayınca kurulur; yalnızca yüklü olandan yeni bir sürüm kabul edilir.'],
	'正在上传': ['Uploading', 'Yükleniyor'],
	'上传失败': ['The upload failed', 'Yükleme başarısız'],
	'文件名必须以 .zip 结尾': ['The file name must end in .zip', 'Dosya adı .zip ile bitmelidir'],
	'上传的系统包': ['Uploaded release', 'Yüklenen sürüm'],
	'签名者': ['Signer', 'İmzalayan'],
	'大小': ['Size', 'Boyut'],
	'安装上传的系统包': ['Install the uploaded release', 'Yüklenen sürümü kur'],
	'上传的文件尚未校验': ['The uploaded file has not been checked yet', 'Yüklenen dosya henüz denetlenmedi'],
	'校验上传的文件': ['Check the uploaded file', 'Yüklenen dosyayı denetle'],
	'没有上传的系统包': ['No uploaded release', 'Yüklenmiş sürüm yok'],
	'上传的文件已校验': ['Uploaded file checked', 'Yüklenen dosya denetlendi'],
	'安装上传的 ': ['Install the uploaded ', 'Yüklenen sürümü kur: '],
	'将校验上传文件的签名，然后安装新系统和启动镜像。设置、账号和自装软件包会保留；装完后上传的文件会删除。':
		['The upload’s signature is checked again, then the new system and boot image are installed. Settings, accounts and your packages are kept; the uploaded file is deleted afterwards.',
		 'Yüklenen dosyanın imzası yeniden denetlenir, ardından yeni sistem ve önyükleme görüntüsü kurulur. Ayarlar, hesaplar ve paketleriniz korunur; yüklenen dosya sonra silinir.'],
	'已装的扩展有新版本：': ['Installed extensions have updates: ', 'Kurulu eklentilerin güncellemesi var: '],
	'去更新扩展': ['Go to the extensions', 'Eklentilere git'],
	'已安装并重启': ['Installed and restarted', 'Kuruldu ve yeniden başladı'],
	'已回退并重启': ['Rolled back and restarted', 'Geri dönüldü ve yeniden başladı'],
	'正在运行 ': ['Running ', 'Çalışan: ']
};
var STAGES = {idle: '空闲', fetching: '正在获取版本信息', verifying: '正在校验', checked: '检查完成', downloading: '正在下载',
	downloaded: '下载完成', preparing: '正在准备新系统', boot: '正在生成启动镜像', extensions: '正在准备扩展包', migrating: '正在安装新系统并迁移设置',
	writing: '正在写入启动分区', installed: '安装完成，正在重启', switching: '正在切换系统', 'rolled-back': '已回退，正在重启',
	cleaned: '已清理', inspected: '上传的文件已校验'};
var ERRORS = {busy: '另一个更新操作正在进行', no_update: '没有可安装的新版本', no_rollback: '没有可回退的上一版本',
	invalid_source: '地址必须以 http:// 或 https:// 开头', no_upload: '没有上传的系统包', not_inspected: '上传的文件尚未校验'};

// The device's last state record: an operation started from the page writes a new one (its own pid and time) a moment
// after the call returns, once its shell and Python are up.
function record(s) {
	return JSON.stringify((s && s.status) || {});
}
function t(text) {
	var lang = M.uiLanguage();
	return lang === 'zh' ? text : (words[text] || [text, text])[lang === 'tr' ? 1 : 0];
}
// fusion-update's message of a finished or failed operation: its Chinese text on a Chinese page, else the English one
function message(status) {
	if (M.uiLanguage() === 'zh' && status.message_zh) return status.message_zh;
	if (/^stopped( during |$)/.test(status.message || '')) return t('已中断');
	return status.message || '';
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
// whether extension version a is later than b: by their numbers and words in turn (1.10.0-1 after 1.9.2-3)
function later(a, b) {
	var parts = function(v) { return String(v || '').match(/[0-9]+|[A-Za-z]+/g) || []; }, x = parts(a), y = parts(b);
	for (var i = 0; i < Math.max(x.length, y.length); i++) {
		if (x[i] === undefined || y[i] === undefined) return y[i] === undefined;
		var m = /^[0-9]/.test(x[i]) ? +x[i] : x[i], n = /^[0-9]/.test(y[i]) ? +y[i] : y[i];
		if (m !== n) return typeof m === typeof n ? m > n : typeof m === 'number';
	}
	return false;
}
function size(bytes) {
	return (M.fmtBytes ? M.fmtBytes(bytes) : Math.round(bytes / 1048576) + ' MB');
}
var CSS = '.fu-row{display:flex;gap:1em;flex-wrap:wrap;align-items:baseline;margin:.3em 0}' +
	'.fu-row b{min-width:8em}.fu-notes{white-space:pre-wrap;margin:.5em 0}' +
	'.fu-actions{display:flex;gap:.6em;flex-wrap:wrap;margin-top:.8em}' +
	'.fu-progress{width:100%;height:.6em}.fu-source{display:flex;gap:.6em;flex-wrap:wrap}' +
	'.fu-source input{flex:1 1 24em;min-width:0}.fu-log{white-space:pre-wrap;font-family:monospace;font-size:.85em;max-height:18em;overflow:auto}' +
	'.fu-upload{display:flex;gap:.6em;flex-wrap:wrap;align-items:center}.fu-uploaded{margin-top:.8em}';

return view.extend({
	load: function() {
		return callStatus().catch(function() { return {}; });
	},
	render: function(state) {
		var self = this;
		M.injectCss(); M.localizeMenu();
		self.disposed = false; self.checked = false; self.waited = 0;
		self.root = el('div', null, 'mud mud-update');
		var style = document.createElement('style'); style.textContent = CSS;
		var heading = el('div');
		heading.append(el('h2', '系统更新'), el('p',
			'只安装签名正确、比当前版本新的完整发行包。设置、账号和自装软件包会保留，旧系统保留为可回退的上一版本。', 'mud-note'));
		self.versions = el('section', null, 'mud-card fu-versions');
		self.state = el('div', null, 'mud-note fu-state');
		self.state.setAttribute('role', 'status'); self.state.setAttribute('aria-live', 'polite');
		self.progress = document.createElement('progress'); self.progress.className = 'fu-progress'; self.progress.hidden = true;
		var actions = el('div', null, 'fu-actions');
		self.checkButton = el('button', '检查更新', 'mud-btn');
		self.upgradeButton = el('button', '下载并升级', 'mud-btn primary');
		self.rollbackButton = el('button', '回退到上一版本', 'mud-btn warn');
		self.checkButton.onclick = function() { self.start(callCheck); };
		self.upgradeButton.onclick = function() { self.confirmUpgrade(); };
		self.rollbackButton.onclick = function() { self.confirmRollback(); };
		actions.append(self.checkButton, self.upgradeButton, self.rollbackButton);
		self.extensionsNote = el('div', null, 'mud-note fu-extensions'); self.extensionsNote.hidden = true;
		self.versions.append(actions, self.state, self.progress, self.extensionsNote);
		self.notes = el('section', null, 'mud-card fu-notes-card');
		var upload = el('section', null, 'mud-card fu-upload-card');
		upload.append(el('h3', '上传系统包'), el('p',
			'可以上传签名的 Fusion 发行包（例如 MU300-fusion-版本-device-update.zip）离线升级。上传后先校验签名、机型和版本，再确认安装；只装比当前版本新的发行包。', 'mud-note'));
		var uploadRow = el('div', null, 'fu-upload');
		self.fileInput = document.createElement('input'); self.fileInput.type = 'file'; self.fileInput.accept = '.zip';
		self.fileInput.setAttribute('aria-label', t('上传系统包'));
		self.uploadButton = el('button', '上传系统包', 'mud-btn');
		self.uploadButton.onclick = function() { self.upload(); };
		uploadRow.append(self.fileInput, self.uploadButton);
		self.uploadedBox = el('div', null, 'fu-uploaded');
		upload.append(uploadRow, self.uploadedBox);
		var source = el('section', null, 'mud-card');
		source.append(el('h3', '更新源'), el('p', '默认：本项目的 GitHub Releases。可以改成镜像地址，镜像需同时提供版本索引、签名和安装包。', 'mud-note'));
		var row = el('div', null, 'fu-source');
		self.sourceInput = document.createElement('input'); self.sourceInput.type = 'url'; self.sourceInput.maxLength = 512;
		self.sourceInput.setAttribute('aria-label', t('更新源'));
		var save = el('button', '保存', 'mud-btn'), reset = el('button', '恢复默认', 'mud-btn');
		save.onclick = function() { self.saveSource(self.sourceInput.value.trim()); };
		reset.onclick = function() { self.saveSource(''); };
		row.append(self.sourceInput, save, reset); source.append(row);
		self.logBox = document.createElement('details'); self.logBox.className = 'mud-card';
		self.logBox.append(el('summary', '运行记录')); self.logText = raw('div', '', 'fu-log'); self.logBox.append(self.logText);
		self.root.append(style, heading, self.versions, self.notes, upload, source, self.logBox);
		self.paint(state || {});
		// Checking happens when the page is opened (and on request), never in the background.
		if (!state || !state.running) setTimeout(function() { if (!self.disposed && self.root.isConnected) self.start(callCheck, true); }, 0);
		else self.watch();
		return self.root;
	},
	paint: function(s) {
		var self = this;
		self.data = s;
		var status = s.status || {}, check = s.check, running = !!s.running || !!self.started;
		var rows = [];
		var installed = s.installed || s.image_version || '—';
		rows.push(['当前版本', installed]);
		if (check) {
			rows.push(['最新版本', check.version + (check.newer ? '' : ' · ' + t('已是最新版本'))]);
			if (check.newer) {
				rows.push(['发布日期', check.published || '']);
				if (check.bundle) rows.push(['下载大小', size(check.bundle.bytes)]);
			}
		} else rows.push(['最新版本', t('尚未检查')]);
		if (s.rollback) rows.push(['可回退到', s.rollback.version || '—']);
		var table = el('div');
		rows.forEach(function(r) { var line = el('div', null, 'fu-row'); line.append(el('b', r[0]), raw('span', r[1])); table.append(line); });
		var old = self.versions.querySelector('.fu-table'); if (old) old.remove();
		table.className = 'fu-table'; self.versions.prepend(table);
		var stage = STAGES[status.stage] || status.stage || '空闲';
		var text = t(stage), detail = message(status);
		// an update or rollback that asked for a reboot, from before this boot: what runs now
		if (status.rebooted) text = t(status.stage === 'rolled-back' ? '已回退并重启' : '已安装并重启') + ' · ' + t('正在运行 ') + (s.installed || status.version);
		else if (status.result === 'failed') text = t('失败') + ' · ' + t(stage) + (detail ? ' · ' + detail : '');
		else if (status.result === 'done' && detail) text = t(stage) + ' · ' + detail;
		self.state.textContent = text;
		if (s.progress && s.progress.total > 0) {
			self.progress.hidden = false; self.progress.max = s.progress.total; self.progress.value = Math.min(s.progress.done, s.progress.total);
		} else self.progress.hidden = true;
		self.checkButton.disabled = running;
		self.upgradeButton.hidden = !(check && check.newer);
		self.upgradeButton.disabled = running;
		self.rollbackButton.hidden = !s.rollback;
		self.rollbackButton.disabled = running;
		self.notes.replaceChildren();
		if (check && check.newer && check.notes) {
			var lang = M.uiLanguage();
			self.notes.append(el('h3', '更新说明'), raw('div', lang === 'zh' ? check.notes.zh : check.notes.en, 'fu-notes'));
			self.notes.hidden = false;
		} else self.notes.hidden = true;
		if (document.activeElement !== self.sourceInput) self.sourceInput.value = s.source || '';
		self.sourceInput.placeholder = s.default_source || '';
		self.paintUpload(s, running);
		self.paintExtensions();
		self.logText.textContent = (s.log || []).join('\n');
	},
	// the installed extensions with an update this system can take; not while a newer system is out or waits for its
	// restart (that goes first), nor when the catalog has an older build than the installed one
	paintExtensions: function() {
		var self = this, s = self.data || {}, status = s.status || {};
		var waiting = (status.stage === 'installed' || status.stage === 'rolled-back') && !status.rebooted;
		var rows = s.running || waiting || (s.check && s.check.newer) ? [] : ((self.extensions || {}).installed || []).filter(function(r) {
			return r.update && !r.needs_system && later(r.update, r.version); });
		self.extensionsNote.replaceChildren();
		self.extensionsNote.hidden = !rows.length;
		if (!rows.length) return;
		var link = el('a', '去更新扩展');
		link.href = L.url('admin', 'system', 'fusion-extensions');
		self.extensionsNote.append(raw('span', t('已装的扩展有新版本：') + rows.map(function(r) {
			return r.name + ' ' + r.version + ' → ' + r.update; }).join(', ') + ' '), link);
	},
	refreshExtensions: function() {
		var self = this;
		return callExtensions().then(function(e) {
			if (self.disposed) return;
			self.extensions = e || {};
			self.paintExtensions();
		}, function() {});
	},
	// the uploaded release: what the check found and its install button, or the button to check it
	paintUpload: function(s, running) {
		var self = this, box = self.uploadedBox, up = s.upload;
		self.uploadButton.disabled = running;
		box.replaceChildren();
		if (up) {
			var rows = [['上传的系统包', up.version], ['签名者', up.signer || ''], ['大小', size(up.bytes)]];
			rows.forEach(function(r) { var line = el('div', null, 'fu-row'); line.append(el('b', r[0]), raw('span', r[1])); box.append(line); });
			var install = el('button', '安装上传的系统包', 'mud-btn primary');
			install.disabled = running;
			install.onclick = function() { self.confirmApplyUpload(up); };
			box.append(install);
		} else if (s.uploaded) {
			var check = el('button', '校验上传的文件', 'mud-btn');
			check.disabled = running;
			check.onclick = function() { self.start(callInspectUpload); };
			box.append(el('p', '上传的文件尚未校验', 'mud-note'), check);
		}
	},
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
	confirmApplyUpload: function(up) {
		var self = this;
		M.confirmBox(t('安装上传的 ') + up.version + t('？'),
			t('将校验上传文件的签名，然后安装新系统和启动镜像。设置、账号和自装软件包会保留；装完后上传的文件会删除。'),
			{okText: t('继续')}).then(function(first) {
			if (!first) return;
			return M.confirmBox(t('确认开始升级'), t('升级完成后设备会自动重启，期间网络会断开。请保持供电，不要拔电或重复操作。'),
				{okText: t('开始升级'), danger: true}).then(function(second) {
				if (second) self.start(callApplyUpload);
			});
		});
	},
	refresh: function() {
		var self = this;
		return callStatus().then(function(s) { if (!self.disposed) self.paint(s || {}); return s || {}; });
	},
	// Ask for the state only while an operation runs, and after starting one until its first state record appears
	// (at most 30 s), so that an operation that started late or ended quickly never leaves the old state on the page;
	// an update or rollback ends in a restart.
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
			else self.refreshExtensions();   // a check looks at the extensions' catalog too
		}, function() {
			if (self.disposed) return;
			if (self.restarting) { self.state.textContent = t('设备正在重启，稍后刷新本页面。'); return; }
			self.timer = setTimeout(function() { self.watch(); }, 4000);
		});
	},
	start: function(call, quiet) {
		var self = this;
		self.checkButton.disabled = self.upgradeButton.disabled = self.rollbackButton.disabled = true;
		self.uploadButton.disabled = true;
		self.uploadedBox.querySelectorAll('button').forEach(function(button) { button.disabled = true; });
		return call().then(function(reply) {
			if (reply && reply.ok) {
				if (call === callUpgrade || call === callRollback || call === callApplyUpload) self.restarting = true;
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
	confirmUpgrade: function() {
		var self = this, check = (self.data || {}).check;
		if (!check || !check.newer) return;
		var amount = check.bundle ? size(check.bundle.bytes) : '';
		M.confirmBox(t('升级到 ') + check.version + t('？'),
			t('将下载约 ') + amount + t(' 并校验签名，然后安装新系统和启动镜像。设置、账号和自装软件包会保留。'),
			{okText: t('继续')}).then(function(first) {
			if (!first) return;
			return M.confirmBox(t('确认开始升级'), t('升级完成后设备会自动重启，期间网络会断开。请保持供电，不要拔电或重复操作。'),
				{okText: t('开始升级'), danger: true}).then(function(second) {
				if (second) self.start(callUpgrade);
			});
		});
	},
	confirmRollback: function() {
		var self = this;
		M.confirmBox(t('回退到上一版本？'), t('将恢复上一版本的系统和启动镜像，然后自动重启。'),
			{okText: t('回退'), danger: true}).then(function(ok) { if (ok) self.start(callRollback); });
	},
	saveSource: function(url) {
		var self = this;
		if (url && !/^https?:\/\/[^\s"'<>\\]+$/.test(url)) { M.toast(t('地址必须以 http:// 或 https:// 开头'), {type: 'error'}); return; }
		callSetSource(url).then(function(reply) {
			if (reply && reply.ok) { M.toast(t('更新源已保存'), {type: 'success'}); self.refresh(); }
			else M.toast(t('操作失败：') + (reply && ERRORS[reply.error] ? t(ERRORS[reply.error]) : (reply && reply.error) || ''), {type: 'error'});
		});
	},
	handleSaveApply: null, handleSave: null, handleReset: null,
	remove: function() { this.disposed = true; clearTimeout(this.timer); }
});
