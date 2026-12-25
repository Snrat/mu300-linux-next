'use strict';
'require view';
'require poll';
'require mu300.common as M';
'require mu300.traffic-csv as TrafficCsv';
'require mu300.traffic-controls as TrafficControls';

function formatUsage(n) { return M.fmtTrafficBytes(n); }
function trafficSlot() { return String(M.selectedSlot()); }
// the settings and the counters of a card; a timeout gives {}, a service that is down {error:'traffic_unavailable'}
function answered(d) { return !!(d && !d.error && d.config && d.status); }
var ERRORS = { invalid_config: '配置无效', traffic_unavailable: '流量统计服务暂不可用',
	storage_failed: '统计数据保存失败', clock_unsynced: '系统时间尚未同步', confirmation_required: '请先确认操作',
	invalid_backup: '备份文件无效或已损坏', backup_too_large: '备份文件过大', invalid_sim: 'SIM 卡槽不可用' };

return view.extend({
	load: function() { return L.resolveDefault(M.resolveSelectedSlot().then(function(slot) { return M.callTrafficGet(slot); }), {}); },
	render: function(data) {
		if (!answered(data)) data = {};
		M.injectCss(); M.localizeMenu();
		this._disposed = false; this._epoch = 0; this._mutating = false; this._confirming = false;
		this._slot = data.config ? String(data.status.slot != null ? data.status.slot : trafficSlot()) : null; this._dirty = false;
		this._failed = data.config ? null : trafficSlot();   // the card whose last read got no answer
		var root = document.createElement('div'); root.className = 'mud';
		root.innerHTML = `
<style>
.mud-tr-title{margin:0 0 16px;font-size:1.3rem}.mud-tr-toggle{display:flex;align-items:center;gap:10px;margin:12px 0}.mud-tr-toggle input{margin:0;flex:none}
.mud-tr-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:14px}
.mud-tr-summary .mud-card{min-width:0}.mud-tr-period{display:flex;gap:4px;margin-top:6px}.mud-tr-period[hidden]{display:none}.mud-tr-period .mud-btn{padding:2px 10px;font-size:.72rem;min-height:0}.mud-tr-summary b{display:block;font-size:1.3rem;overflow-wrap:anywhere;margin:7px 0}
.mud-tr-label{font-size:.8rem;color:var(--text-muted,#777)}.mud-tr-sub{font-size:.75rem;color:var(--text-subtle,var(--text-muted,#777));overflow-wrap:anywhere}
.mud-tr-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;margin-top:14px}.mud-tr-grid>.mud-card{min-width:0}
.mud-tr-field{display:flex;flex-direction:column;gap:6px;margin:12px 0;min-width:0}
.mud-tr-field label{font-size:.8rem;overflow-wrap:anywhere}
.mud .mud-tr-field input,.mud .mud-tr-field select{box-sizing:border-box;width:100%;min-width:0;max-width:100%;margin:0;padding:8px 10px;border:1px solid var(--hairline,var(--border,#ccc));border-radius:var(--radius-base,.5rem);background:var(--surface,var(--background,#fff));color:var(--text,#222);font:inherit}
.mud-tr-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 12px}
.mud-tr-line{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;margin:10px 0}.mud-tr-line>span{overflow-wrap:anywhere}
.mud-tr-warn{color:var(--warning,#b76d00)}.mud-tr-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
.mud-tr-scroll{overflow-x:auto}.mud-tr-table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:.8rem}
.mud-tr-days-card{align-self:start}.mud-tr-days-scroll{max-height:32rem;overflow-y:auto;overscroll-behavior-y:contain;scrollbar-gutter:stable}
.mud-tr-days-scroll thead th{position:sticky;top:0;z-index:1;background:var(--surface,var(--background-alt,var(--background,#fff)))}
.mud-tr-table th,.mud-tr-table td{padding:8px 4px;text-align:right;overflow-wrap:anywhere;border-bottom:1px solid var(--hairline,var(--border,#ddd))}.mud-tr-table th:first-child,.mud-tr-table td:first-child{text-align:left;width:30%}
@media(max-width:1000px){.mud-tr-title{margin:0 0 16px;font-size:1.3rem}.mud-tr-toggle{display:flex;align-items:center;gap:10px;margin:12px 0}.mud-tr-toggle input{margin:0;flex:none}
.mud-tr-summary{grid-template-columns:repeat(2,minmax(0,1fr))}.mud-tr-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:480px){.mud-tr-form{grid-template-columns:minmax(0,1fr)}.mud-tr-summary b{font-size:1.1rem}}
</style>
<h2 class="mud-tr-title">流量管理</h2>
<div class="mud-tr-summary">
 <section class="mud-card"><span class="mud-tr-label" id="mud-tr-remaining-label">套餐剩余</span><b id="mud-tr-remaining">--</b><span class="mud-tr-sub" id="mud-tr-plan-name"></span>
  <span class="mud-tr-period" id="mud-tr-period" hidden><button class="mud-btn" id="mud-tr-period-cycle" type="button">本周期</button><button class="mud-btn" id="mud-tr-period-year" type="button">本年</button></span></section>
 <section class="mud-card"><span class="mud-tr-label" id="mud-tr-cycle-label">套餐周期已用</span><b id="mud-tr-cycle">--</b><span class="mud-tr-sub" id="mud-tr-cycle-date"></span></section>
 <section class="mud-card"><span class="mud-tr-label">今日流量</span><b id="mud-tr-today">--</b><span class="mud-tr-sub" id="mud-tr-today-detail"></span></section>
 <section class="mud-card"><span class="mud-tr-label">当月流量</span><b id="mud-tr-month">--</b><span class="mud-tr-sub">自然月统计</span></section>
</div>
<section class="mud-card">
 <div class="mud-tr-line"><span id="mud-tr-quota"></span><span id="mud-tr-reset"></span></div>
 <div class="mud-meter"><i id="mud-tr-meter" style="width:0;background:var(--brand,#2f7bf6)"></i></div>
 <div class="mud-tr-line mud-tr-sub"><span id="mud-tr-daily"></span><span id="mud-tr-updated"></span></div>
 <div class="mud-tr-sub" id="mud-tr-other"></div>
 <div class="mud-note" id="mud-tr-since" hidden></div>
 <div class="mud-tr-warn" id="mud-tr-warning"></div>
</section>
<div class="mud-tr-grid">
 <section class="mud-card">
  <h3>套餐设置</h3>
  <div class="mud-tr-field"><label for="mud-tr-plan_name">套餐名称</label><input id="mud-tr-plan_name" maxlength="128"></div>
  <div class="mud-tr-form">
   <div class="mud-tr-field"><label for="mud-tr-monthly_gb">每周期额度（GB）</label><input id="mud-tr-monthly_gb" type="number" min="0" max="100000" step="0.001"></div>
   <div class="mud-tr-field"><label for="mud-tr-daily_gb">每日参考额度（GB）</label><input id="mud-tr-daily_gb" type="number" min="0" max="100000" step="0.001"></div>
   <div class="mud-tr-field"><label for="mud-tr-reset_day">每月重置日（1–31）</label><input id="mud-tr-reset_day" type="number" min="1" max="31" step="1"></div>
   <div class="mud-tr-field"><label for="mud-tr-count_mode">套餐计量方式</label><select id="mud-tr-count_mode"><option value="total">上下行合计</option><option value="rx">仅下行</option><option value="tx">仅上行</option></select></div>
   <div class="mud-tr-field"><label for="mud-tr-yearly_gb">年度额度（GB）</label><input id="mud-tr-yearly_gb" type="number" min="0" max="1200000" step="0.001"></div>
   <div class="mud-tr-field"><label for="mud-tr-yearly_start">计费年起始日（月-日）</label><input id="mud-tr-yearly_start" placeholder="01-01" maxlength="5"></div>
  </div>
  <div class="mud-note">额度为 0 表示不限量；1 GB = 1000 MB。重置日在设备当地时间零点生效，短月份使用当月最后一天。</div>
  <div class="mud-note">年度额度为 0 表示没有年度套餐。计费年从起始日零点开始，2 月 29 日在平年按 2 月 28 日；年度用量按每日记录累计。</div>
  <div class="mud-tr-field"><label for="mud-tr-device">统计网卡</label><input id="mud-tr-device" placeholder="自动使用蜂窝 WAN 网卡" maxlength="15"></div>
  <div class="mud-tr-form">
   <div class="mud-tr-field"><label for="mud-tr-used_kind">校准本周期（可选）</label><select id="mud-tr-used_kind"><option value="used">按已用</option><option value="remaining">按剩余</option></select></div>
   <div class="mud-tr-field"><label for="mud-tr-used_gb">本周期流量（GB）</label><input id="mud-tr-used_gb" type="number" min="0" max="100000" step="0.001" placeholder="留空保持现有统计"></div>
   <div class="mud-tr-field"><label for="mud-tr-yearly_used_kind">校准本计费年（可选）</label><select id="mud-tr-yearly_used_kind"><option value="used">按已用</option><option value="remaining">按剩余</option></select></div>
   <div class="mud-tr-field"><label for="mud-tr-yearly_used_gb">本计费年流量（GB）</label><input id="mud-tr-yearly_used_gb" type="number" min="0" max="1200000" step="0.001" placeholder="留空保持现有统计"></div>
  </div>
  <div class="mud-note">校准只调整当前套餐周期或计费年，不修改每日和自然月历史；下个周期或计费年自动恢复实际统计。按剩余校准时，已用 = 额度 − 剩余，需要先设置对应额度。</div>
  <div class="mud-tr-actions"><button class="mud-btn on" id="mud-tr-save">保存设置</button><button class="mud-btn" id="mud-tr-refresh">刷新状态</button></div>
 </section>
 <section class="mud-card mud-tr-days-card">
  <h3>最近每日用量</h3>
  <div class="mud-tr-scroll mud-tr-days-scroll"><table class="mud-tr-table"><thead><tr><th>日期</th><th>下行</th><th>上行</th><th>合计</th></tr></thead><tbody id="mud-tr-days"></tbody></table></div>
 </section>
</div>
<section class="mud-card" style="margin-top:14px">
 <h3>每月用量历史</h3>
 <div class="mud-tr-scroll"><table class="mud-tr-table"><thead><tr><th>月份</th><th>下行</th><th>上行</th><th>合计</th></tr></thead><tbody id="mud-tr-months"></tbody></table></div>
 <div class="mud-note" style="margin-top:12px">从启用统计时开始记录；统计约每 10 秒更新、每 60 秒保存。突然断电可能损失最近未保存的记录。</div>
 <div class="mud-note">本地网卡统计供参考，计费以运营商为准。达量断网需单独启用保护。</div>
 <div class="mud-tr-actions"><button class="mud-btn" id="mud-tr-export">导出流量池备份</button><button class="mud-btn" id="mud-tr-import">导入流量池备份</button><input id="mud-tr-backup-file" type="file" accept="application/json,.json" hidden></div>
 <div class="mud-note">备份包含当前查看 SIM 的套餐设置、本地用量历史和校准值。</div>
 <div class="mud-tr-actions"><button class="mud-btn warn" id="mud-tr-clear">清空流量记录</button></div>
 <div class="mud-note">仅清除本地统计，不会重置运营商账单，也不会断开网络。</div>
</section>
<section class="mud-card" style="margin-top:14px" id="mud-tr-csv"></section>
<div id="mud-tr-controls"></div>`;
		M.localize(root); this.root = root; this.data = data;
		this.fill(this.data.config || {}); this._csv = TrafficCsv.attach(this, M, trafficSlot, function(slot) { return M.slotName(slot); }); this._controls = TrafficControls.attach(this, M, trafficSlot); this.paint(); this.wire();
		var self = this; this._poll = function() { return self.refresh(); }; poll.add(this._poll, 10);
		M.simSelector(root);
		return root;
	},
	unload: function() {
		this._disposed = true; this._epoch++; if (this._controls) this._controls.dispose();
		if (this._poll) poll.remove(this._poll);
		if (this._toast) this._toast.close();
	},
	q: function(k) { return this.root.querySelector('#mud-tr-' + k); },
	fill: function(c) {
		var self = this;
		['plan_name','device'].forEach(function(k) { self.q(k).value = c[k] || ''; });
		['monthly_gb','daily_gb','yearly_gb'].forEach(function(k) { self.q(k).value = c[k] || 0; });
		this.q('reset_day').value = c.reset_day || 1; this.q('count_mode').value = c.count_mode || 'total';
		this.q('yearly_start').value = c.yearly_start || '01-01';
		this.clearCorrections();
	},
	clearCorrections: function() {
		this.q('used_gb').value = ''; this.q('yearly_used_gb').value = '';
		this.q('used_kind').value = 'used'; this.q('yearly_used_kind').value = 'used';
	},
	accept: function(d, slot) {
		if (slot !== trafficSlot()) return;
		// No answer does not mean "no plan": what this card last showed stays, with the warning that it is old.
		if (!answered(d)) { this._failed = slot; this.paint(); return; }
		var actual = d.slot != null ? d.slot : d.status.slot;
		if (actual != null && String(actual) !== slot) return;
		var changed = this._slot !== slot;
		this.data = d; this._slot = slot; this._failed = null;
		if (changed || !this._dirty) { this.fill(d.config); this._dirty = false; }
		this.paint();
	},
	// Save and Clear act on the card whose settings the form shows; without them there is nothing to save or clear.
	gate: function() {
		this.q('save').disabled = this.q('clear').disabled = this._mutating || this._slot !== trafficSlot();
	},
	paint: function() {
		var d = this.data, s = d.status || {}, c = d.config || {}, known = !!d.status, failed = this._failed === trafficSlot(), self = this;
		this._csv.update(d); this._controls.update(d, failed); this.gate();
		this.q('today').textContent = formatUsage(s.today_used); this.q('month').textContent = formatUsage(s.month_used);
		// The period shown first (#519): the one picked with the switch while this page is open, else the one closer to
		// its cap. Only with both caps set is there a switch; the other period keeps a line of its own.
		var both = s.monthly_limit > 0 && s.yearly_limit > 0;
		var year = (both && this._period ? this._period : M.trafficPeriod(s)) === 'year';
		var limit = year ? s.yearly_limit : s.monthly_limit, used = year ? s.yearly_used : s.cycle_used;
		var left = year ? s.yearly_remaining : s.remaining;
		this.q('remaining-label').textContent = M.translate(year ? '年度剩余' : '套餐剩余');
		this.q('remaining').textContent = !known ? '--' : left == null ? M.translate('不限量') : formatUsage(left);
		this.q('cycle-label').textContent = M.translate(year ? '本计费年已用' : '套餐周期已用');
		this.q('cycle').textContent = formatUsage(used);
		this.q('period').hidden = !both;
		this.q('period-cycle').classList.toggle('on', !year); this.q('period-year').classList.toggle('on', year);
		this.q('today-detail').textContent = M.translate('下行') + ' ' + formatUsage(s.today && s.today.rx) + ' / ' + M.translate('上行') + ' ' + formatUsage(s.today && s.today.tx);
		this.q('cycle-date').textContent = year ? (s.year_start || '--') + ' – ' + (s.year_end || '--') : s.cycle_start || '--';
		this.q('plan-name').textContent = !known ? '--' : c.plan_name || M.translate('未设置套餐名称');
		this.q('quota').textContent = M.translate(year ? '年度额度：' : '每周期额度：') + (!known ? '--' : limit ? formatUsage(limit) : M.translate('不限量'));
		this.q('reset').textContent = M.translate('下次重置：') + ((year ? s.year_end : s.cycle_end) || '--');
		this.q('daily').textContent = M.translate('每日参考额度：') + (!known ? '--' : s.daily_limit ? formatUsage(s.daily_limit) : M.translate('不限量'));
		this.q('updated').textContent = (s.device || '--') + ' · ' + M.translate('更新于：') + (s.updated_at ? new Date(s.updated_at * 1000).toLocaleTimeString() : '--');
		this.q('meter').style.width = (limit ? Math.min(100, 100 * used / limit) : 0) + '%';
		this.q('meter').style.background = (year ? s.yearly_over_limit : s.over_limit) ? 'var(--danger,#d45)' : 'var(--brand,#2f7bf6)';
		this.q('other').textContent = !both ? '' : year ?
			M.translate('套餐剩余') + ' ' + formatUsage(s.remaining) + ' · ' + M.translate('已用') + ' ' + Math.round(100 * s.cycle_used / s.monthly_limit) + '%' :
			M.translate('年度剩余') + ' ' + formatUsage(s.yearly_remaining) + ' · ' + M.translate('已用') + ' ' + Math.round(100 * s.yearly_used / s.yearly_limit) + '%';
		// a count that began after the year did: the operator's number corrects it below
		var since = s.yearly_limit > 0 && s.year_since && s.year_start && s.year_since > s.year_start;
		this.q('since').hidden = !since;
		this.q('since').textContent = since ? M.translate('本计费年的用量从 %s 起统计，可以在下方按运营商的数据校准。').replace('%s', s.year_since) : '';
		var warnings = [];
		if (failed) warnings.push(known ? '流量统计服务暂不可用，显示的是上次读到的数据' : '流量统计服务暂不可用');
		if (known) {
			if (!s.available) warnings.push('统计网卡暂不可用');
			if (!s.clock_ok) warnings.push('系统时间尚未同步');
			if (s.storage_error) warnings.push('统计数据保存失败');
			if (s.mapping_error) warnings.push('两张 SIM 映射到同一网卡，已暂停第二卡统计以避免重复计费');
			if (s.over_limit) warnings.push('已达到套餐额度');
			if (s.daily_over_limit) warnings.push('已达到每日参考额度');
			if (s.yearly_over_limit) warnings.push('已达到年度额度');
		}
		this.q('warning').textContent = warnings.map(function(x) { return M.translate(x); }).join(' · ');
		['days','months'].forEach(function(k) {
			self.q(k).innerHTML = (d[k] || []).map(function(row) {
				return '<tr><td>' + M.esc(row.date) + '</td><td>' + formatUsage(row.rx) + '</td><td>' + formatUsage(row.tx) + '</td><td>' + formatUsage(row.rx + row.tx) + '</td></tr>';
			}).join('') || '<tr><td colspan="4">' + (known ? M.esc(M.translate('暂无统计记录')) : '--') + '</td></tr>';
		});
	},
	refresh: function() {
		if (this._disposed || this._mutating) return Promise.resolve();
		var self = this, slot = trafficSlot();
		if (this._refresh && this._refresh.epoch === this._epoch && this._refresh.slot === slot) return this._refresh.promise;
		if (this._slot !== slot) { this._slot = null; this._dirty = false; this.data = {}; this.fill({}); this.paint(); }
		var epoch = ++this._epoch, request = { epoch: epoch, slot: slot }; this._refresh = request;
		request.promise = L.resolveDefault(M.callTrafficGet(slot), {}).then(function(d) {
			if (self._disposed || self._epoch !== epoch) return;
			self.accept(d, slot);
		}).finally(function() { if (self._refresh === request) self._refresh = null; });
		return request.promise;
	},
	mutate: function(button, invoke, action, slot) {
		if (this._disposed || this._mutating) return Promise.resolve();
		var self = this;
		this._mutating = true; this._epoch++;
		['save','clear','export','import','refresh'].forEach(function(key) { self.q(key).disabled = true; });
		M.busy(button, true);
		if (this._toast) this._toast.close();
		var messages = {
			clear: ['正在清空流量记录…', '清空失败', '流量记录已清空'],
			save: ['正在保存流量池设置…', '保存失败', '已保存'],
			import: ['正在导入流量池备份…', '导入失败', '流量池备份已导入'],
			export: ['正在导出流量池备份…', '导出失败', '流量池备份已导出']
		}[action];
		var toast = this._toast = M.toast(messages[0], {type:'busy', timeout:0});
		return Promise.resolve().then(invoke).then(function(r) {
			if (self._disposed) return;
			if (!r || !r.ok) toast.update(ERRORS[r && r.error] || messages[1], 'error');
			else if (action === 'export' && !self.downloadBackup(r.payload)) toast.update(ERRORS.invalid_backup, 'error');
			else {
				if (slot === trafficSlot()) {
					if (action === 'import' && r.data) {
						self.fill(r.data.config || {}); self._dirty = false;
					}
					else if (action === 'clear' || action === 'save') {
						self.clearCorrections();
						if (action === 'save') self._dirty = false;
					}
					if (r.data) self.accept(r.data, slot);
				}
				toast.update(messages[2], 'success');
			}
		}, function() {
			if (!self._disposed) toast.update(messages[1], 'error');
		}).finally(function() {
			self._mutating = false; M.busy(button, false);
			if (!self._disposed) {
				['export','import','refresh'].forEach(function(key) { self.q(key).disabled = false; });
				self.gate(); self.refresh();
				setTimeout(function() { toast.close(); }, 3000);
			}
		});
	},
	downloadBackup: function(payload) {
		var backup;
		try { backup = JSON.parse(payload); } catch (e) { return false; }
		if (!backup || backup.format !== 'mu300-traffic-pool' || (backup.version !== 1 && backup.version !== 2) ||
			(backup.source_slot !== 0 && backup.source_slot !== 1)) return false;
		var url = URL.createObjectURL(new Blob([payload, '\n'], {type:'application/json;charset=utf-8'}));
		var link = document.createElement('a');
		link.href = url;
		link.download = 'mu300-traffic-sim-' + (backup.source_slot + 1) + '-' + new Date().toISOString().replace(/[:.]/g, '-') + '.json';
		link.style.display = 'none'; document.body.appendChild(link); link.click(); link.remove();
		setTimeout(function() { URL.revokeObjectURL(url); }, 1000);
		return true;
	},
	wire: function() {
		var self = this;
		this.root.querySelectorAll('input,select').forEach(function(input) { if (!input.closest('#mud-tr-csv') && !input.closest('#mud-tr-controls')) input.addEventListener('input', function() { self._dirty = true; }); });
		this.q('refresh').onclick = function() { self.refresh(); };
		['cycle','year'].forEach(function(period) {
			self.q('period-' + period).onclick = function() { self._period = period; self.paint(); };
		});
		this.q('export').onclick = function() {
			if (self._csv.busy || self._mutating || self._confirming) return;
			var slot = self._slot || trafficSlot();
			if (slot !== trafficSlot()) { self.refresh(); return; }
			self.mutate(self.q('export'), function() { return M.callTrafficBackupExport(slot); }, 'export', slot);
		};
		this.q('import').onclick = function() {
			if (!self._csv.busy && !self._mutating && !self._confirming) self.q('backup-file').click();
		};
		this.q('backup-file').onchange = function() {
			if (self._csv.busy || self._confirming || self._mutating) { this.value = ''; return; }
			var file = this.files && this.files[0], slot = self._slot || trafficSlot(); this.value = '';
			if (!file) return;
			if (slot !== trafficSlot()) { self.refresh(); return; }
			if (file.size > 65536) { M.toast('备份文件过大（最大 64 KiB）', {type:'error'}); return; }
			self._confirming = true;
			var reader = new FileReader();
			reader.onerror = function() {
				self._confirming = false;
				if (!self._disposed) M.toast('无法读取备份文件', {type:'error'});
			};
			reader.onload = function() {
				if (self._disposed) { self._confirming = false; return; }
				var payload = String(reader.result || ''), backup;
				try { backup = JSON.parse(payload); } catch (e) { self._confirming = false; M.toast('备份文件无效或已损坏', {type:'error'}); return; }
				if (!backup || backup.format !== 'mu300-traffic-pool' || (backup.version !== 1 && backup.version !== 2) ||
					(backup.source_slot !== 0 && backup.source_slot !== 1)) {
					self._confirming = false; M.toast('备份文件无效或已损坏', {type:'error'}); return;
				}
				var sourceName = 'SIM ' + (backup.source_slot + 1), targetName = M.slotName ? M.slotName(slot) : 'SIM ' + (Number(slot) + 1);
				var explanation = sourceName === targetName ?
					'将替换目标 ' + targetName + ' 的套餐设置、用量历史和本周期校准值。此操作不可撤销。' :
					'备份来自 ' + sourceName + '，将替换目标 ' + targetName + ' 的套餐设置、用量历史和本周期校准值。此操作不可撤销。';
				M.confirmBox('确认导入流量池备份？', explanation, {danger:true, okText:'导入'}).then(function(yes) {
					if (!yes || self._disposed) return;
					if (slot !== trafficSlot()) { self.refresh(); return; }
					return self.mutate(self.q('import'), function() {
						return M.callTrafficBackupImport(payload, true, slot);
					}, 'import', slot);
				}).finally(function() { self._confirming = false; });
			};
			try { reader.readAsText(file, 'utf-8'); }
			catch (e) { self._confirming = false; M.toast('无法读取备份文件', {type:'error'}); }
		};
		this.q('clear').onclick = function() {
			if (self._csv.busy) return;
			if (self._mutating || self._confirming) return;
			var slot = self._slot;
			if (slot !== trafficSlot()) { self.refresh(); return; }
			self._confirming = true;
			M.confirmBox(M.translate('清空流量记录') + ' · ' + M.slotName(slot),
				'将清空今日、每月历史和套餐周期校准，并从当前网卡计数重新开始。已保存的套餐额度、结算日、计量方式和统计网卡保持不变。此操作不可撤销。',
				{danger:true, okText:'清空'}).then(function(yes) {
				if (yes && !self._disposed) return self.mutate(self.q('clear'), function() { return M.callTrafficClear(true, slot); }, 'clear', slot);
			}).finally(function() { self._confirming = false; });
		};
		this.q('save').onclick = function() {
			if (self._csv.busy) return;
			if (self._mutating || self._confirming) return;
			var slot = self._slot;
			if (slot !== trafficSlot()) { self.refresh(); return; }
			var p = { plan_name:self.q('plan_name').value.trim(), device:self.q('device').value.trim(), count_mode:self.q('count_mode').value,
				monthly_gb:Number(self.q('monthly_gb').value), daily_gb:Number(self.q('daily_gb').value), reset_day:Number(self.q('reset_day').value),
				yearly_gb:Number(self.q('yearly_gb').value), yearly_start:self.q('yearly_start').value.trim() };
			// a correction is what the operator shows, as used or as left of the cap entered above
			var cycleKey = self.q('used_kind').value === 'remaining' ? 'remaining_gb' : 'used_gb';
			var yearKey = self.q('yearly_used_kind').value === 'remaining' ? 'yearly_remaining_gb' : 'yearly_used_gb';
			if (self.q('used_gb').value.trim() !== '') p[cycleKey] = Number(self.q('used_gb').value);
			if (self.q('yearly_used_gb').value.trim() !== '') p[yearKey] = Number(self.q('yearly_used_gb').value);
			var start = /^(\d\d)-(\d\d)$/.exec(p.yearly_start), monthDays = [31,29,31,30,31,30,31,31,30,31,30,31];
			if (!Number.isInteger(p.reset_day) || p.reset_day < 1 || p.reset_day > 31 ||
				['monthly_gb','daily_gb','used_gb','remaining_gb'].some(function(k) { return p[k] != null && (!Number.isFinite(p[k]) || p[k] < 0 || p[k] > 100000); }) ||
				['yearly_gb','yearly_used_gb','yearly_remaining_gb'].some(function(k) { return p[k] != null && (!Number.isFinite(p[k]) || p[k] < 0 || p[k] > 1200000); }) ||
				!start || +start[1] < 1 || +start[1] > 12 || +start[2] < 1 || +start[2] > monthDays[+start[1] - 1] ||
				p.remaining_gb != null && !(p.monthly_gb > 0 && p.remaining_gb <= p.monthly_gb) ||
				p.yearly_remaining_gb != null && !(p.yearly_gb > 0 && p.yearly_remaining_gb <= p.yearly_gb)) {
				M.toast('配置无效', {type:'error'}); return;
			}
			self._confirming = true;
			var corrections = ['used_gb','remaining_gb','yearly_used_gb','yearly_remaining_gb'].filter(function(k) { return p[k] != null; });
			var confirmed = !corrections.length ? Promise.resolve(true) :
				M.confirmBox('校准流量统计？', '这会按输入值调整当前套餐周期或计费年的已用流量，每日和自然月记录不变。', {okText:'保存'});
			confirmed.then(function(yes) {
				if (yes && !self._disposed) return self.mutate(self.q('save'), function() { return M.callTrafficSet(JSON.stringify(p), slot); }, 'save', slot);
			}).finally(function() { self._confirming = false; });
		};
	}
});
