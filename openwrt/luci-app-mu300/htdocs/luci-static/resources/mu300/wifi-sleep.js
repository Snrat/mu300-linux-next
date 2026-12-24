'use strict';
'require baseclass';
'require rpc';
'require mu300.common as M';
var get=rpc.declare({object:'mu300dash',method:'wifi_sleep_get',nobatch:true,expect:{'':{}}});
var set=rpc.declare({object:'mu300dash',method:'wifi_sleep_set',params:['minutes','poweroff','low'],nobatch:true,expect:{'':{}}});
var words={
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
 var title=node('h3','待机自动关机');title.style.marginTop='22px';low.style.marginBottom='12px';
 card.append(node('h3','Wi-Fi 自动休眠'),node('p','使用电池且没有设备连接时，自动关闭热点。按任意实体按键唤醒；手动关闭的热点不会自动开启。','mud-note'),field,state,
  title,node('p','热点休眠后一直没有人使用，设备会自动关机，避免把电量耗尽。需要用时按电源键开机。','mud-note'),off,offField,low,why,last,actions);
 actions.append(save,refresh);root.append(card);
 function enable(){
  var free=writable&&!busy&&read,sleeps=select.value!=='0';
  save.disabled=!free;select.disabled=!free;refresh.disabled=busy;
  off.input.disabled=low.input.disabled=!free||!sleeps;offTime.disabled=!free||!sleeps||!off.input.checked;
  var text=!sleeps?'Wi-Fi 自动休眠设为“不休眠”时，设备不会进入待机，也不会自动关机。':!off.input.checked&&!low.input.checked?'':
   kept==='forward'?'短信转发已开启，待机时不会自动关机。':kept==='bluetooth'?'蓝牙网关已开启，待机时不会自动关机。':'';
  why.textContent=text?t(text):'';why.hidden=!text;
 }
 function paint(r){
  if(r.supported===false){card.hidden=true;return;}
  card.hidden=false;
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
  state.textContent=t(r.sleeping?'已休眠，按任意实体按键唤醒':r.state==='power'?'已接外部电源，暂停自动休眠':r.state==='relay'?'Wi-Fi 中继已启用，暂停自动休眠':r.state==='off'?'热点未开启':!r.minutes?'已设为不休眠':r.state==='clients'?'有设备连接，不休眠':r.state==='idle'?'无人连接，正在等待休眠':'正在确认无线状态');
 }
 function update(writing){
  if(busy||disposed)return;
  busy=true;var ticket=++epoch;enable();
  return (writing?set(select.value,off.input.checked?offTime.value:'0',low.input.checked?'1':'0'):get()).then(function(r){
   if(disposed||ticket!==epoch)return;
   paint(r);if(writing)M.toast('设置已保存',{type:'success'});
  }).catch(function(){if(!disposed){card.hidden=false;state.textContent=t(writing?'休眠设置保存失败':'读取休眠设置失败，请重试');}}).finally(function(){
   if(!disposed&&ticket===epoch){busy=false;enable();}
  });
 }
 [select,off.input,low.input].forEach(function(i){i.addEventListener('change',enable);});
 save.addEventListener('click',function(){if(writable)update(true);});refresh.addEventListener('click',function(){update(false);});
 update(false);
 return {dispose:function(){disposed=true;++epoch;card.remove();}};
}});
