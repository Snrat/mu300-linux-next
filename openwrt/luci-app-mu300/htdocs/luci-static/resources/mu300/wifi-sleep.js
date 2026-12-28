'use strict';
'require baseclass';
'require rpc';
'require mu300.common as M';
var get=rpc.declare({object:'mu300dash',method:'wifi_sleep_get',nobatch:true,expect:{'':{}}});
var set=rpc.declare({object:'mu300dash',method:'wifi_sleep_set',params:['minutes','poweroff','low'],nobatch:true,expect:{'':{}}});
var test=rpc.declare({object:'mu300dash',method:'wifi_sleep_test',params:['enabled'],nobatch:true,expect:{'':{}}});
var report=rpc.declare({object:'mu300dash',method:'wifi_sleep_report',nobatch:true,expect:{'':{}}});
var clear=rpc.declare({object:'mu300dash',method:'wifi_sleep_clear',nobatch:true,expect:{'':{}}});
var words={
 'Wi-Fi 自动休眠（测试功能）':['Wi-Fi auto sleep (test)','Wi-Fi otomatik uyku (deneme)'],
 '没人用时关闭热点来省电，按键、解锁屏幕或插电后恢复。这项功能还没有在本机型上实测过，热点可能恢复得慢，或者要重启设备才能恢复，所以默认关闭。':
  ['Turns the hotspot off to save power when nobody uses it; a button, unlocking the screen or a charger brings it back. This has not been tried on this model yet: the hotspot may take long to come back, or need a restart, so it is off by default.','Kimse kullanmadığında güç tasarrufu için erişim noktasını kapatır; bir tuş, ekran kilidini açmak veya şarj cihazı geri getirir. Bu modelde henüz denenmedi: erişim noktası geç dönebilir veya yeniden başlatma gerekebilir, bu yüzden varsayılan olarak kapalıdır.'],
 '打开后，设备会记录休眠、恢复、电量和无线驱动的报错。记录只保存在设备上，不会自动上传，也不含热点名称、密码、地址和号码。遇到问题时，可以下载测试报告发给开发者。':
  ['While it is on, the device records sleeping, coming back, the battery and errors of the wireless driver. The record stays on the device, is never uploaded, and holds no network name, password, address or number. If something goes wrong, download the report and send it to the developers.','Açıkken cihaz uykuyu, geri dönüşü, pili ve kablosuz sürücü hatalarını kaydeder. Kayıt cihazda kalır, hiçbir zaman yüklenmez; ağ adı, parola, adres veya numara içermez. Sorun olursa raporu indirip geliştiricilere gönderin.'],
 '开启测试':['Start the test','Denemeyi başlat'],'关闭测试':['End the test','Denemeyi bitir'],
 '下载测试报告':['Download the report','Raporu indir'],'清除记录':['Clear the record','Kaydı temizle'],
 '测试已开启':['Test started','Deneme başladı'],'测试已关闭，热点保持开启':['Test ended; the hotspot stays on','Deneme bitti; erişim noktası açık kalır'],
 '记录已清除':['Record cleared','Kayıt temizlendi'],'操作失败，请重试':['That did not work; try again','İşlem başarısız; tekrar deneyin'],
 '请按一下设备上的任意按键：收到按键后才会开始休眠':['Press any button on the device: it sleeps only after a button has been received','Cihazdaki herhangi bir tuşa basın: yalnızca bir tuş algılandıktan sonra uyur'],
 '热点休眠未完成，请重试':['Hotspot sleep did not complete; retry','Erişim noktası uykuya geçemedi; tekrar deneyin'],
 '热点唤醒失败，请按键重试':['Unable to wake the hotspot; press a button to retry','Erişim noktası uyanamadı; tekrar denemek için tuşa basın'],
 '无法记录休眠状态，热点保持开启':['Unable to record sleep state; hotspot stays on','Uyku durumu kaydedilemedi; erişim noktası açık kalır'],
 'Wi-Fi 自动休眠':['Wi-Fi auto sleep','Wi-Fi otomatik uyku'],
 '使用电池且没有设备连接时，自动关闭热点。按任意实体按键唤醒；手动关闭的热点不会自动开启。':['Turns off the hotspot on battery power when no clients are connected. Press any physical button to wake it. Manually disabled hotspots stay off.','Pil kullanırken istemci bağlı değilse erişim noktasını kapatır. Uyandırmak için bir fiziksel tuşa basın. Elle kapatılan erişim noktası kapalı kalır.'],
 '5 分钟':['5 minutes','5 dakika'],'10 分钟（默认）':['10 minutes (default)','10 dakika (varsayılan)'],
 '30 分钟':['30 minutes','30 dakika'],'1 小时':['1 hour','1 saat'],'2 小时':['2 hours','2 saat'],'不休眠':['Never','Asla'],
 '已休眠，按任意实体按键唤醒':['Sleeping; press a physical button to wake','Uykuda; uyandırmak için fiziksel tuşa basın'],
 '已接外部电源，暂停自动休眠':['External power connected; auto sleep paused','Harici güç bağlı; otomatik uyku duraklatıldı'],
 'Wi-Fi 中继已启用，暂停自动休眠':['Wi-Fi relay enabled; auto sleep paused','Wi-Fi tekrarlayıcı açık; otomatik uyku duraklatıldı'],
 '热点未开启':['Hotspot is off','Erişim noktası kapalı'],'有设备连接，不休眠':['Clients connected; staying awake','Bağlı istemciler var; uyumaz'],
 '无人连接，正在等待休眠':['No clients; waiting to sleep','İstemci yok; uyku bekleniyor'],
 '正在确认无线状态':['Checking wireless state','Kablosuz durumu kontrol ediliyor'],
 '已设为不休眠':['Auto sleep disabled','Otomatik uyku kapalı'],
 '待机自动关机':['Power off in standby','Beklemede otomatik kapanma'],
 '热点休眠后一直没有人使用，设备会自动关机，避免把电量耗尽。需要用时按电源键开机。':['When nobody comes back after the hotspot has gone to sleep, the device switches itself off instead of draining the battery. Press the power button to start it again.','Erişim noktası uykuya geçtikten sonra kimse kullanmazsa cihaz pili bitirmek yerine kendini kapatır. Yeniden açmak için güç tuşuna basın.'],
 '休眠多久后关机':['Power off after sleeping for','Şu kadar uykudan sonra kapat'],
 '2 小时（默认）':['2 hours (default)','2 saat (varsayılan)'],'4 小时':['4 hours','4 saat'],'8 小时':['8 hours','8 saat'],
 '待机时电量低于 15% 就提前关机':['In standby, power off early below 15% battery','Beklemede pil %15 altındaysa erken kapat'],
 'Wi-Fi 自动休眠设为“不休眠”时，设备不会进入待机，也不会自动关机。':['With Wi-Fi auto sleep set to Never, the device never goes into standby and does not power off.','Wi-Fi otomatik uyku “Asla” iken cihaz beklemeye geçmez ve kapanmaz.'],
 '短信转发已开启，待机时不会自动关机。':['SMS forwarding is on: the device does not power off in standby.','SMS yönlendirme açık: cihaz beklemede kapanmaz.'],
 '蓝牙网关已开启，待机时不会自动关机。':['The Bluetooth gateway is on: the device does not power off in standby.','Bluetooth ağ geçidi açık: cihaz beklemede kapanmaz.'],
 '上次自动关机':['Last automatic power-off','Son otomatik kapanma'],'待机时间到':['standby time reached','bekleme süresi doldu'],
 '电量低':['low battery','düşük pil'],'电量':['battery','pil'],
 '自动关机未完成，设备仍在运行':['Automatic power-off did not complete; the device is still running','Otomatik kapanma tamamlanamadı; cihaz hâlâ çalışıyor'],
 '保存设置':['Save settings','Ayarları kaydet'],'刷新状态':['Refresh status','Durumu yenile'],
 '设置已保存':['Settings saved','Ayarlar kaydedildi'],'读取休眠设置失败，请重试':['Unable to read sleep settings; retry','Uyku ayarları okunamadı; tekrar deneyin'],
 '休眠设置保存失败':['Unable to save sleep settings','Uyku ayarları kaydedilemedi']
};
function t(s){var l=M.uiLanguage();return l==='zh'?s:(words[s]||[s,s])[l==='tr'?1:0];}
function toggle(text){var l=node('label',null,'mud-device-toggle'),i=document.createElement('input');i.type='checkbox';l.append(i,node('span',text));l.input=i;return l;}
function node(tag,text,cls){var n=document.createElement(tag);if(text)n.textContent=t(text);if(cls)n.className=cls;return n;}
return baseclass.extend({mount:function(root){
 var card=node('section',null,'mud-card mud-wifi-sleep');card.hidden=true;card.style.marginTop='14px';
 var select=node('select'),label=node('label','Wi-Fi 自动休眠'),field=node('div',null,'mud-device-field');
 select.id='mud-wifi-sleep-time';label.htmlFor=select.id;
 [[5,'5 分钟'],[10,'10 分钟（默认）'],[30,'30 分钟'],[60,'1 小时'],[120,'2 小时'],[0,'不休眠']].forEach(function(o){var opt=node('option',o[1]);opt.value=o[0];select.append(opt);});
 field.append(label,select);
 // Standby: 0 minutes is the switch turned off
 var off=toggle('待机自动关机'),offField=node('div',null,'mud-device-field'),offLabel=node('label','休眠多久后关机'),offTime=node('select'),low=toggle('待机时电量低于 15% 就提前关机');
 offTime.id='mud-standby-off-time';offLabel.htmlFor=offTime.id;offField.append(offLabel,offTime);
 [[30,'30 分钟'],[60,'1 小时'],[120,'2 小时（默认）'],[240,'4 小时'],[480,'8 小时']].forEach(function(o){var opt=node('option',o[1]);opt.value=o[0];offTime.append(opt);});offTime.value='120';
 var why=node('p',null,'mud-note'),last=node('p',null,'mud-note'),kept=null;
 var state=node('p',null,'mud-note'),actions=node('div',null,'mud-device-actions'),save=node('button','保存设置','mud-btn'),refresh=node('button','刷新状态','mud-btn');
 var disposed=false,busy=false,read=false,epoch=0,writable=typeof L.hasViewPermission!=='function'||L.hasViewPermission();
 // The Pro models: a test to be switched on, with a record for the developers
 var trial=node('div'),start=node('button','开启测试','mud-btn'),stop=node('button','关闭测试','mud-btn'),fetch=node('button','下载测试报告','mud-btn'),wipe=node('button','清除记录','mud-btn'),trialActions=node('div',null,'mud-device-actions');
 trial.hidden=true;trial.style.marginTop='22px';trialActions.append(start,fetch,wipe,stop);
 trial.append(node('p','没人用时关闭热点来省电，按键、解锁屏幕或插电后恢复。这项功能还没有在本机型上实测过，热点可能恢复得慢，或者要重启设备才能恢复，所以默认关闭。','mud-note'),
  node('p','打开后，设备会记录休眠、恢复、电量和无线驱动的报错。记录只保存在设备上，不会自动上传，也不含热点名称、密码、地址和号码。遇到问题时，可以下载测试报告发给开发者。','mud-note'),trialActions);
 var title=node('h3','待机自动关机');title.style.marginTop='22px';low.style.marginBottom='12px';
 var heading=node('h3','Wi-Fi 自动休眠');
 card.append(heading,node('p','使用电池且没有设备连接时，自动关闭热点。按任意实体按键唤醒；手动关闭的热点不会自动开启。','mud-note'),field,state,
  title,node('p','热点休眠后一直没有人使用，设备会自动关机，避免把电量耗尽。需要用时按电源键开机。','mud-note'),off,offField,low,why,last,actions,trial);
 actions.append(save,refresh);root.append(card);
 function show(n,on){n.style.display=on?'':'none';}   // the buttons' own style outweighs hidden
 function enable(){
  var free=writable&&!busy&&read,sleeps=select.value!=='0';
  save.disabled=!free;select.disabled=!free;refresh.disabled=busy;
  start.disabled=stop.disabled=wipe.disabled=!writable||busy;fetch.disabled=busy;
  off.input.disabled=low.input.disabled=!free||!sleeps;offTime.disabled=!free||!sleeps||!off.input.checked;
  var text=!sleeps?'Wi-Fi 自动休眠设为“不休眠”时，设备不会进入待机，也不会自动关机。':!off.input.checked&&!low.input.checked?'':
   kept==='forward'?'短信转发已开启，待机时不会自动关机。':kept==='bluetooth'?'蓝牙网关已开启，待机时不会自动关机。':'';
  why.textContent=text?t(text):'';why.hidden=!text;
 }
 function paint(r){
  var offered=r.supported===false&&r.test===false,tried=r.test===true;
  if(r.supported===false&&!offered){card.hidden=true;return;}
  card.hidden=false;trial.hidden=!offered&&!tried;heading.textContent=t(offered||tried?'Wi-Fi 自动休眠（测试功能）':'Wi-Fi 自动休眠');
  // offered: the test and nothing else
  Array.prototype.forEach.call(card.children,function(n){if(n!==heading&&n!==trial)show(n,!offered);});
  trial.style.marginTop=offered?'':'22px';show(start,offered);show(stop,tried);show(fetch,tried||r.records);show(wipe,tried||r.records);show(trial.firstChild,offered);
  if(offered){read=false;return;}
  // a call that failed is answered with an empty object: never take that for settings, a save would write them
  if(r.ok!==true||typeof r.poweroff!=='number')throw Error(t('读取休眠设置失败，请重试'));
  select.value=String(r.minutes);
  off.input.checked=r.poweroff>0;if(r.poweroff>0)offTime.value=String(r.poweroff);
  read=true;low.input.checked=r.low===true;kept=r.kept||null;
  last.hidden=!r.last;
  last.textContent=!r.last?'':t('上次自动关机')+': '+new Date(r.last.time*1000).toLocaleString(M.uiLanguage()==='zh'?'zh-CN':M.uiLanguage())+' · '+
   t(r.last.reason==='low_battery'?'电量低':'待机时间到')+(r.last.capacity==null?'':' · '+t('电量')+' '+r.last.capacity+'%');
  var errors={poweroff_failed:'自动关机未完成，设备仍在运行',sleep_failed:'热点休眠未完成，请重试',wake_failed:'热点唤醒失败，请按键重试',state_write_failed:'无法记录休眠状态，热点保持开启'};
  if(errors[r.error]){state.textContent=t(errors[r.error]);return;}
  state.textContent=t(r.sleeping?'已休眠，按任意实体按键唤醒':r.state==='power'?'已接外部电源，暂停自动休眠':r.state==='relay'?'Wi-Fi 中继已启用，暂停自动休眠':r.state==='off'?'热点未开启':!r.minutes?'已设为不休眠':r.state==='clients'?'有设备连接，不休眠':r.state==='idle'?'无人连接，正在等待休眠':r.state==='key'?'请按一下设备上的任意按键：收到按键后才会开始休眠':'正在确认无线状态');
 }
 function update(writing){
  if(busy||disposed)return;
  busy=true;var ticket=++epoch;enable();
  return (writing?set(select.value,off.input.checked?offTime.value:'0',low.input.checked?'1':'0'):get()).then(function(r){
   if(disposed||ticket!==epoch)return;
   paint(r);
   // without the service nothing was saved: the test was ended elsewhere
   if(writing)M.toast(t(r.supported===true?'设置已保存':'休眠设置保存失败'),{type:r.supported===true?'success':'error'});
  }).catch(function(){if(!disposed){card.hidden=false;state.textContent=t(writing?'休眠设置保存失败':'读取休眠设置失败，请重试');}}).finally(function(){
   if(!disposed&&ticket===epoch){busy=false;enable();}
  });
 }
 // One call of the test's own; done(answer) says what to show then. The settings are read again only where they have
 // changed: that would undo what was chosen and not saved yet.
 function act(call,done,reread){
  if(busy||disposed)return;
  busy=true;var ticket=++epoch;enable();
  return call.then(function(r){
   if(disposed||ticket!==epoch)return;
   if(!r||r.ok!==true)throw Error(t('操作失败，请重试'));
   done(r);
  }).catch(function(){if(!disposed)M.toast(t('操作失败，请重试'),{type:'error'});}).finally(function(){
   if(!disposed&&ticket===epoch){busy=false;enable();if(reread||!read)update(false);}
  });
 }
 start.addEventListener('click',function(){act(test('1'),function(){M.toast(t('测试已开启'),{type:'success'});},true);});
 stop.addEventListener('click',function(){act(test('0'),function(){M.toast(t('测试已关闭，热点保持开启'),{type:'success'});},true);});
 wipe.addEventListener('click',function(){act(clear(),function(){M.toast(t('记录已清除'),{type:'success'});});});
 fetch.addEventListener('click',function(){act(report(),function(r){
  var url=URL.createObjectURL(new Blob([r.text],{type:'text/plain;charset=utf-8'})),link=document.createElement('a'),d=new Date();
  link.href=url;link.download='mu300-standby-'+d.getFullYear()+('0'+(d.getMonth()+1)).slice(-2)+('0'+d.getDate()).slice(-2)+'.txt';
  document.body.append(link);link.click();link.remove();setTimeout(function(){URL.revokeObjectURL(url);},1000);
 });});
 [select,off.input,low.input].forEach(function(i){i.addEventListener('change',enable);});
 save.addEventListener('click',function(){if(writable)update(true);});refresh.addEventListener('click',function(){update(false);});
 update(false);
 return {dispose:function(){disposed=true;++epoch;card.remove();}};
}});
