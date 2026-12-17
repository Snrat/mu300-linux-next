import * as fs from 'fs';
import { cursor } from 'uci';
import * as native from 'mu300.wifi-native';
const directory='/tmp/u30pro-wifi-native-fixture';
let passed=0,calls=[],online=false,associated=true;
function check(ok,message) {if(!ok)die(message);passed++;}
function fails(fn) {try{fn();}catch(e){passed++;return;}die('Expected rejection');}
fs.mkdir(directory,448);
fs.writefile(directory+'/wireless',"config wifi-device 'radio0'\noption type 'mac80211'\nconfig wifi-iface 'ap0'\noption mode 'ap'\noption device 'radio0'\noption ssid 'Preserve AP'\noption key 'unchanged-key'\n");
fs.writefile(directory+'/firewall',"config zone 'wan'\noption name 'wan'\nlist network 'wan'\n");
fs.writefile(directory+'/network',"config interface 'wwan'\noption proto 'dhcp'\n");
fs.writefile(directory+'/unisoc_modem',"config modem 'main'\n");
let bus={call:function(object,method,p){
    push(calls,[object,method]);
    if(object=='network.wireless')return {radio0:{interfaces:[{section:'wwan',ifname:'wlan1'}]}};
    if(object=='network.interface.wwan')return {up:online,'ipv4-address':online?[{address:'192.0.2.3'}]:[]};
    if(object=='iwinfo' && method=='info')return associated?{ssid:cursor(directory).get('wireless','wwan','ssid'),bssid:'02:00:00:00:00:01'}:{};
    if(object=='iwinfo')return {results:[{ssid:'Visible AP',signal:-42}]};
    if(object=='network' && method=='reload')return null;
    return {};
}};
// mu300.relay-share's fw4 and nft, as far as the backend needs them (its own test: u30pro_relay_share.uc); the STA's
// device never exists here, so its rules come from the net hotplug
let relay=null;
let env={bus:{call:function(o,m,a){if(o=='service' && m=='set')relay=a;if(o=='service' && m=='delete')relay=null;return bus.call(o,m,a);}},
    cursor:()=>cursor(directory),exists:()=>false,
    run:function(cmd){
        if(cmd=='nft list table inet fw4')return {code:0,out:join('\n',map(filter(relay?.data?.firewall || [],e=>e.type=='rule'),e=>'ubus:u30pro-relay'))};
        return {code:0,out:''};
    }};
function run(action,args) {return native.dispatch(cursor(directory),bus,action,args || [],env);}
check(!run('status').configured,'empty STA state');
check(length(run('scan').results)==1,'scan through iwinfo');
check(run('connect',["Quoted ' AP",'saved-key']).pending,'accept valid native STA');
let c=cursor(directory);
check(c.get('wireless','wwan','mode')=='sta','STA mode saved');
check(c.get('wireless','wwan','encryption')=='sae-mixed','SAE/WPA2 native capability');
check(c.get('wireless','ap0','ssid')=='Preserve AP' && c.get('wireless','ap0','key')=='unchanged-key','AP credentials preserved');
check(c.get('wireless','ap0','disabled')==null,'connecting does not disable the enabled AP');
check(run('status').state==1,'unassociated STA is pending');
online=true;check(run('status').state==2,'associated netifd link');
associated=false;check(run('status').state==1,'stale DHCP address is not connected');associated=true;
c=cursor(directory);c.set('wireless','radio0','disabled','1');c.commit('wireless');check(!run('status').enabled,'disabled radio');c.set('wireless','radio0','disabled','0');c.commit('wireless');
run('disconnect');check(!run('status').enabled,'disconnect disables only STA');
check(cursor(directory).get('wireless','ap0','disabled')==null,'disconnect preserves the enabled AP');
run('up');check(run('status').enabled,'restore saved STA');
fails(()=>run('connect',['Bad\nSSID','saved-key']));
fails(()=>run('connect',['Bad\x00SSID','saved-key']));
fails(()=>run('connect',['Good','short']));
c=cursor(directory);c.set('wireless','ap0','ssid','unsaved');
fails(()=>native.dispatch(c,bus,'disconnect',[]));c.revert('wireless');
run('forget');check(!run('status').configured,'forget removes only STA');
c=cursor(directory);check(c.get('wireless','ap0','ssid')=='Preserve AP','AP kept after forget');
run('connect',['Open AP']);c=cursor(directory);
check(c.get('wireless','wwan','encryption')=='none' && c.get('wireless','wwan','key')==null,'open network does not retain a key');
run('connect',['Raw PSK',sprintf('%064d',1)]);c=cursor(directory);
check(c.get('wireless','wwan','encryption')=='psk2','64 hex PSK is not an SAE passphrase');
fails(()=>run('connect',['Bad security','valid-key','wpa-enterprise']));
fails(()=>run('connect',['Raw SAE',sprintf('%064d',1),'sae']));
c=cursor(directory);c.set('network','wwan','metric','17');c.commit('network');
run('connect',['Explicit WPA2','valid-key','psk2']);
c=cursor(directory);check(c.get('network','wwan','metric')=='17','preserve user routing priority');
check(c.get('wireless','wwan','encryption')=='psk2','respect selected security');
c.set('wireless','ap0','disabled','1');c.commit('wireless');
run('disconnect');run('up');
check(cursor(directory).get('wireless','ap0','disabled')=='1','STA resume respects an explicitly disabled AP');
c=cursor(directory);c.delete('wireless','ap0','disabled');c.commit('wireless');
c.set('firewall','wan','forward','REJECT');
fails(()=>native.dispatch(c,bus,'disconnect',[]));c.revert('firewall');
run('forget');c=cursor(directory);c.delete('network','wwan');c.commit('network');
run('connect',['Recreated uplink','valid-key','psk2']);c=cursor(directory);
check(c.get('network','wwan','proto')=='dhcp','create missing uplink');
check(c.get('network','wwan','metric')=='40','default uplink priority');
check(index(c.get('firewall','wan','network'),'wan')>=0 && index(c.get('firewall','wan','network'),'wwan')>=0,'WAN zone preserves existing networks');
c.set('wireless','second','wifi-iface');c.set('wireless','second','mode','sta');c.commit('wireless');
check(run('status').section=='wwan','several STAs: the one netifd has made a device for');
c=cursor(directory);c.rename('wireless','wwan','first');c.commit('wireless');
fails(()=>run('status'));check(length(run('scan').results)==1,'scan does not require a selected STA');
for(let name in ['wireless','network','firewall','unisoc_modem','nets','lan6','grace'])fs.unlink(directory+'/'+name);
fs.rmdir(directory);
printf('Native netifd Wi-Fi: %d assertions passed; mock ubus, no hardware or AT access\n',passed);
