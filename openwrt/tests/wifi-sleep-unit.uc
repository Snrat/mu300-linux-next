import * as p from '/policy/wifi-sleep.uc';
import * as input from '/policy/wifi-sleep-input.uc';
import * as left from '/policy/left-behind.uc';
function check(ok,message){if(!ok)die(message+'\n');}
check(p.minutes(null)==10 && p.minutes('')==10,'upgrade default');
for(let n in [0,5,10,30,60,120])check(p.minutes(''+n)==n,'supported choice');
for(let n in [-1,1,7,'5;reboot','abc',' 5',true,[],{}])check(p.minutes(n)==null,'reject invalid input');
let r=[{name:'radio0'}],aps=[{name:'ap',device:'radio0',mode:'ap'}];
let runtime={radio0:{up:true,pending:false,interfaces:[{section:'ap',ifname:'wlan0'}]}};
function inspect(counts){return p.inspect(r,aps,runtime,counts);}
check(inspect({wlan0:0}).reason=='idle','known zero');
check(inspect({wlan0:1}).reason=='clients','connected idle client stays awake');
check(inspect({}).reason=='unknown','unknown is not zero');
push(aps,{name:'guest',device:'radio0',mode:'ap'});
push(runtime.radio0.interfaces,{section:'guest',ifname:'wlan0-1'});
check(inspect({wlan0:0,'wlan0-1':1}).reason=='clients','guest client protects entire radio');
check(inspect({wlan0:0}).reason=='unknown','all BSS must be known');
push(aps,{name:'sta',device:'radio0',mode:'sta'});
check(inspect({wlan0:0,'wlan0-1':0}).reason=='relay','unassociated uplink protects radio');
aps[2].disabled='1';check(inspect({wlan0:0,'wlan0-1':0}).reason=='idle','disabled relay does not block');
runtime.radio0.pending=true;check(inspect({wlan0:0,'wlan0-1':0}).reason=='pending','netifd apply blocks sleep');
r[0].disabled='1';check(inspect({wlan0:0}).reason=='off','manual radio-off');
let idle={reason:'idle'},client={reason:'clients'};
check(p.deadline(null,idle,1000,10)==1600,'monotonic initial deadline');
check(p.deadline(1600,idle,1100,10)==1600,'unrelated events do not prolong idle');
check(p.deadline(1600,client,1100,10)==null,'client clears deadline');
check(p.deadline(1600,idle,1100,0)==null,'never sleeps when disabled');
check(p.off_minutes(null)==120 && p.off_minutes('')==120,'two hours, also for kept configurations');
for(let n in p.off_choices)check(p.off_minutes(''+n)==n && p.off_minutes(n)==n,'supported power-off time');
check(sprintf('%J',p.off_choices)=='[ 30, 60, 120, 240, 480, 0 ]','the times offered');
for(let n in [-1,1,10,45,'60;reboot','x',' 60',true,[],{}])check(p.off_minutes(n)==null,'reject invalid power-off time');
function off(delay,low,capacity){let o=p.power_off(1000,delay,low,capacity);return o && o.at-1000+' '+o.reason;}
check(p.percent('0')===0 && p.percent('14')==14 && p.percent('100')==100,'battery level');
for(let v in ['','-1','101','7 %','5\n80','unknown',null])check(p.percent(v)===null,'an unreadable level is unknown, not empty');
check(off(120,true,80)=='7200 standby','after two hours');
check(off(120,true,15)=='7200 standby' && off(120,true,14)=='600 low_battery' && off(120,true,0)=='600 low_battery','early below 15 %');
check(off(120,false,3)=='7200 standby' && off(120,true,null)=='7200 standby','not without its switch or a known battery');
check(off(0,true,80)==null && off(0,false,3)==null && off(0,true,3)=='600 low_battery','each switch by itself');
for(let status in ['Charging','Full','Not charging'])
    check(p.external_power([{type:'USB',online:'1',status}],false),'external input stays awake at '+status);
check(!p.external_power([{type:'USB',online:'0',status:'Charging'}],false),'stale charging text is not input power');
check(!p.external_power([{type:'Battery',online:'1'}],false),'battery is not a charger');
check(!p.external_power([{type:'USB',online:'1',usb_type:'[ACA]'}],false),'OTG supply is not external input');
check(!p.external_power([{type:'USB',online:'1'}],true),'Type-C source is not a charger');
check(p.deadline(1600,{reason:'power'},1100,10)==null,'power cancels idle deadline');
for(let n=0;n<50000;n++) {
    let s=n%3?client:idle;
    check(p.deadline(null,s,n,5)==(s==idle?n+300:null),'sustained independent client transitions');
    check(p.external_power([{type:'Mains',online:n%2?'1':'0'}],false)==!!(n%2),'sustained charging transitions');
}
// All devices have a 64-bit input_event ABI. E5 accepts only a real power press.
let header='';for(let i=0;i<16;i++)header+='\x00';
check(input.key_press(header+'\x01\x00\x74\x00\x01\x00\x00\x00'),'power press');
check(!input.key_press(header+'\x01\x00\x72\x00\x01\x00\x00\x00'),'volume does not wake E5');
check(!input.key_press(header+'\x01\x00\x74\x00\x00\x00\x00\x00'),'release');
check(!input.key_press(header+'\x01\x00\x74\x00\x02\x00\x00\x00'),'repeat');
// Connections left behind: which ways lead to the Internet, and rules that name nothing but those and the clients' side.
function ways(...list){return join(' ',left.uplinks(map(list,r=>({table:254,type:1,...r}))));}
check(ways({oif:'sipa_eth8'},{oif:'sipa_eth8',dst:'::/0',src:'2001:db8::/64'},{oif:'br-lan',dst:'192.168.77.0/24'})=='sipa_eth8','one device, both families');
check(ways({oif:'wg0'},{oif:'wlan0',dst:'0.0.0.0/0'},{oif:'nikki',table:81})=='wg0 wlan0','a VPN and Wi-Fi as an uplink, not a proxy\'s own table');
check(ways({oif:'lo',type:7},{oif:'tun0',dst:'0.0.0.0/1'},{oif:'x"; drop'},{oif:'a\nb'},{})=='','unreachable, no default route, not a device name');
check(!length(left.uplinks(null)) && !length(left.clients(['lan'],null)),'nothing is known');
let dump={interface:[{interface:'lan',l3_device:'br-lan'},{interface:'guest',l3_device:'br-guest'},{interface:'wan',l3_device:'sipa_eth8'},{interface:'off'}]};
check(join(' ',left.clients(['guest','lan','lan','off'],dump))=='br-guest br-lan','the networks of the access points');
let text=left.close(['sipa_eth8','wg0'],['br-lan'],true);
check(index(text,'elements = { "sipa_eth8", "wg0" }')>0 && index(text,'elements = { "sipa_eth8" timeout 60s, "wg0" timeout 60s }')>0 && index(text,'iifname != { "br-lan" }')>0,'all of them named');
check(index(left.close(['a'],['b'],false),'timeout 60s')<0 && index(left.close(['a'],[],true),'hook forward')<0,'UDP left alone; no clients\' side');
check(index(left.watch,left.remove)==0 && index(left.watch,'reject')<0 && index(text,'delete')<0,'watching replaces what is there and closes nothing; closing keeps what was noted');
check(index(text,'ct direction reply accept\n\t\ttcp sport < 32768 accept\n\t\tmeta l4proto tcp reject')>0,'services that answer outside are left alone');
check(index(left.watch,'timeout 5m')>0 && index(left.watch,'ip length . tcp doff { 40 . 5,')>0 && index(left.watch,'ip6 length . tcp doff { 20 . 5,')>0 && index(left.watch,'80 . 15 }')>0,'bare keep-alives do not count as use');
check(!match(left.watch+text,/mihomo|nikki|sing-box|xray|clash|passwall|mark/),'no program is known by name, no mark is used');
print('PASS pure Wi-Fi sleep choices, all BSS / relay / manual-off rules, 50000 transitions and power-only decoding\n');
