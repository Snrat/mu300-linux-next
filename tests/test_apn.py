"""APN list/UI/package contract and isolated dialer configuration tests."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from helpers import TOP, ShellTest, ucode

APP=TOP/'openwrt/luci-app-mu300'
LIB=APP/'root/usr/libexec/unisoc-modem'

class APN(ShellTest):
    def test_alphanumeric_identity_adapter_preserves_key(self):
        import json
        source=(LIB/'apn-identity').read_text().replace('/run/unisoc-apn-sim',str(self.tmp/'sim'))
        path=self.tmp/'identity';path.write_text(source)
        adapter=self.tmp/'adapter';adapter.mkdir()
        at=adapter/'at'
        at.write_text('#!/bin/sh\nprintf \'%s\\r\\n\' "${TEST_REPLY}"\n')
        at.chmod(0o755)
        for shell in self.each_shell():
            for value in ('898604E112345678901F','898604Z11234567890af'):
                for reply in ('+CCID: '+value, '+CCID: "'+value+'"'):
                    r=self.script(shell,path,'1',MU300_DASH_BIN=adapter,TEST_REPLY=reply)
                    self.assertEqual(r.returncode,0,r.stderr)
                    self.assertEqual(json.loads(r.stdout)['iccid'],value)
                    self.assertEqual(json.loads((self.tmp/'sim1.json').read_text())['iccid'],value)
            for value in ('short','898604/112345678901F','x'*23,'卡'*20):
                r=self.script(shell,path,'1',MU300_DASH_BIN=adapter,TEST_REPLY='+CCID: '+value)
                self.assertNotEqual(r.returncode,0)
                self.assertEqual(r.stdout,'')

    def test_dialer_reads_letter_identity_without_losing_characters(self):
        source=(TOP/'rootfs/overlay/opt/mu300/bin/mobile-data').read_text()
        function=source[source.index('resolve_apn_selection() {'):source.index('\nconfigure_initial_apn() {')]
        helper=self.tmp/'apn'
        helper.write_text('''#!/bin/sh
if [ "$1" = needs-identity ]; then echo 1; exit; fi
cat > "$STUBLOG/resolved-identity"
echo '{"ok":1,"source":"sim","settings":{"apn":"letter.apn","pdptype":"IP","auth":"none","username":"","password":"","roaming":"IP","attach":"0"}}'
''')
        helper.chmod(0o755)
        filter_path=self.stubs/'jsonfilter'
        filter_path.write_text('''#!/usr/bin/env python3
import json,sys
value=json.load(sys.stdin)
for key in sys.argv[2].split('.')[1:]: value=value[key]
print(value)
''')
        filter_path.chmod(0o755)
        path=self.tmp/'dialer.sh'
        path.write_text('set -eu\n'+function.replace('/usr/libexec/unisoc-modem/apn',str(helper)).replace('/run/unisoc-apn-sim',str(self.tmp/'sim'))+'''
at() { printf '%s\\n' '+CCID: "898604Z11234567890af"'; }
resolve_apn_selection
[ "$RESOLVED_APN:$MU300_PDP_TYPE" = 'letter.apn:IP' ]
''')
        r=self.script(['bash'],path,MU300_SIM_SLOT='1')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads((self.tmp/'resolved-identity').read_text())['iccid'],'898604Z11234567890af')

    def test_hot_global_settings_without_identity_queries(self):
        source=(TOP/'rootfs/overlay/opt/mu300/bin/mobile-data').read_text()
        function=source[source.index('resolve_apn_selection() {'):source.index('\nconfigure_initial_apn() {')]
        helper=self.tmp/'apn'
        helper.write_text('#!/bin/sh\nif [ "$1" = needs-identity ]; then echo 0; else cat <<\'JSON\'\n'+json.dumps({'ok':1,'source':'network','settings':{'apn':'carrier.test','pdptype':'IPV4V6','auth':'chap','username':'fixture','password':'secret','roaming':'IP','attach':'0'}})+'\nJSON\nfi\n')
        helper.chmod(0o755)
        filter_path=self.stubs/'jsonfilter'
        filter_path.write_text('''#!/usr/bin/env python3
import json, sys
value=json.load(sys.stdin)
for key in sys.argv[2].split('.')[1:]: value=value[key]
print(value)
''')
        filter_path.chmod(0o755)
        path=self.tmp/'resolve.sh'
        path.write_text('set -eu\n'+function.replace('/usr/libexec/unisoc-modem/apn',str(helper))+'''
at() { echo UNEXPECTED-AT >&2; return 1; }
resolve_apn_selection
[ "$RESOLVED_APN:$MU300_PDP_TYPE:$MU300_AUTH:$MU300_USERNAME:$MU300_PASSWORD" = 'carrier.test:IPV4V6:chap:fixture:secret' ]
''')
        r=self.script(['bash'],path)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertNotIn('secret',r.stdout+r.stderr)
        self.assertNotIn('UNEXPECTED-AT',r.stderr)

    def test_authentication_and_attach_order(self):
        source=(TOP/'rootfs/overlay/opt/mu300/bin/mobile-data').read_text()
        functions=source[source.index('configure_pdp_context() {'):source.index('\nup_locked() {')]
        path=self.tmp/'order.sh'
        path.write_text('set -u\n'+functions+'''\nat() { printf '%s\\n' "$1" >> "$STUBLOG/at-calls"; printf '%s\\n' "${REPLY:-OK}"; }
configure_initial_apn internet && configure_pdp_context internet
''')
        r=self.script(['bash'],path,CID='1',MU300_NETIFD='1',MU300_AUTH='papchap',MU300_USERNAME='fixture',MU300_PASSWORD='fixture-secret',MU300_PDP_TYPE='IPV4V6',MU300_ROAMING_PDP_TYPE='IP',MU300_INITIAL_ATTACH='1')
        self.assertEqual(r.returncode,0,r.stderr)
        calls=(self.tmp/'at-calls').read_text().splitlines()
        self.assertEqual(calls,['AT+SPCGAPNCFG=1,"internet","IPV4V6","IP",0,"fixture","fixture-secret",3','AT+CGDCONT=1,"IPV4V6","internet"','AT+CGPCO=0,"fixture","fixture-secret",1,3'])
        self.assertNotIn('fixture-secret',r.stdout+r.stderr)
        (self.tmp/'at-calls').unlink()
        r=self.script(['bash'],path,CID='1',MU300_NETIFD='1',REPLY='ERROR',MU300_INITIAL_ATTACH='1')
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(len((self.tmp/'at-calls').read_text().splitlines()),1)

    def test_pdp_context(self):
        source=(TOP/'rootfs/overlay/opt/mu300/bin/mobile-data').read_text()
        function=source[source.index('configure_pdp_context() {'):source.index('\nup_locked() {')]
        harness=function+'''\nat() { printf '%s\\n' "$1" >&2; printf '%s\\n' "${REPLY:-OK}"; }
configure_pdp_context "$@"
'''
        path=self.tmp/'pdp.sh';path.write_text(harness)
        r=self.script(['bash'],path,'',MU300_NETIFD='1',MU300_APN='stale.apn',CID='1',MU300_PDP_TYPE='IPV4V6')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('AT+CGDCONT=1,"IPV4V6",""',r.stderr)
        r=self.script(['bash'],path,'internet',CID='1',REPLY='ERROR')
        self.assertNotEqual(r.returncode,0)
        for apn in ('bad"AT','a b','a..b','a\nAT'):
            r=self.script(['bash'],path,apn,CID='1')
            self.assertNotEqual(r.returncode,0)
            self.assertNotIn('AT+CGDCONT',r.stderr)
        r=self.script(['bash'],path,CID='1')
        self.assertEqual(r.returncode,0);self.assertNotIn('AT+CGDCONT',r.stderr)
        r=self.script(['bash','-u'],path,'internet',CID='1',MU300_NETIFD='1',MU300_AUTH='chap',MU300_USERNAME='testuser',MU300_PASSWORD='testpass')
        self.assertEqual(r.returncode,0,r.stderr)
        # Authentication command is deliberately suppressed from stderr.
        self.assertNotIn('testpass',r.stderr)
        for value in ('bad"command','bad\\command','bad\ncommand','非ASCII'):
            r=self.script(['bash','-u'],path,'internet',CID='1',MU300_NETIFD='1',MU300_PASSWORD=value)
            self.assertNotEqual(r.returncode,0)
        r=self.script(['bash','-u'],path,'internet',CID='1',MU300_NETIFD='1')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('mobile-data up "$apn"',(TOP/'openwrt/overlay/lib/netifd/proto/mu300cell.sh').read_text())

    def test_integration(self):
        menu=json.loads((APP/'root/usr/share/luci/menu.d/luci-app-mu300.json').read_text())
        self.assertEqual(menu['admin/modem/apn']['action']['path'],'mu300/apn')
        acl=json.loads((APP/'root/usr/share/rpcd/acl.d/luci-app-mu300.json').read_text())
        self.assertIn('apn_get',acl['luci-app-mu300']['read']['ubus']['mu300dash'])
        self.assertIn('/etc/config/unisoc_apn',(APP/'Makefile').read_text())
        for build in ('build-openwrt-tf-magisk.sh','make-release.sh'):
            text=(TOP/'tools'/build).read_text()
            for path in ('usr/libexec/unisoc-modem/apn','usr/libexec/unisoc-modem/apn.uc','etc/config/unisoc_apn','www/luci-static/resources/view/mu300/apn.js'):
                self.assertIn('./'+path+' ',text)
        text=(LIB/'apn').read_text()
        self.assertNotIn('fs.system',text)
        self.assertNotIn('wifi reload',text)

    def test_a_remembered_card_can_be_switched_back_to_the_global_apn(self):
        # The browser test (test_apn_ui) is opt-in: this keeps the page's half of the fix in the default run. The box
        # used to be disabled for a remembered card, so it could never send remember:false.
        ui=(APP/'htdocs/luci-static/resources/view/mu300/apn.js').read_text()
        self.assertNotIn('remember.disabled',ui)
        self.assertIn("{id:p.id,remember:remember.checked}",ui)

    def test_errors_have_ui_labels(self):
        ui=(APP/'htdocs/luci-static/resources/view/mu300/apn.js').read_text()
        for name in ('apn','apn.uc'):
            for error in re.findall(r"'(apn_[a-z_]+)'",(LIB/name).read_text()):
                self.assertIn(error+':',ui)


@unittest.skipUnless(ucode(), 'ucode required')
class Backend(unittest.TestCase):
    def test_profile_selection_and_scope_checks(self):
        # tests/apn.uc drives apn.uc on a private libuci tree (it creates and removes its own /tmp directory).
        p=subprocess.run(ucode()+['-L',str(LIB/'*.uc'),str(TOP/'tests/apn.uc')],capture_output=True,text=True,timeout=60)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('APN scope toggle:',p.stdout)


@unittest.skipUnless(ucode(), 'ucode required')
class ApplyRpc(unittest.TestCase):
    """The apn RPC on a private UCI tree: which card a global apply unbinds, and when it reads the card."""
    CARD_A='89860012345678901234'
    CARD_B='89860112345678901234'

    def setUp(self):
        self.tmp=Path(tempfile.mkdtemp(prefix='apn-rpc-'));self.addCleanup(shutil.rmtree,self.tmp,True)
        self.conf=self.tmp/'config'
        for d in ('config','delta','run'):(self.tmp/d).mkdir()
        (self.conf/'unisoc_modem').write_text("config modem 'main'\n option data_interface 'wan'\n option data_sim '0'\n")
        (self.conf/'network').write_text("config interface 'wan'\n option proto 'mu300cell'\n option apn 'old.apn'\n option pdptype 'IPV4V6'\n"
                                         "config interface 'lan'\n option proto 'static'\n option ipaddr '192.168.77.1'\n")
        self.write_apn()
        self.log=self.tmp/'identity.log'
        identity=self.tmp/'apn-identity'
        identity.write_text('#!/bin/sh\necho "$1" >> '+str(self.log)+'\n[ -n "$TEST_ICCID" ] || exit 1\nprintf \'{"iccid":"%s"}\\n\' "$TEST_ICCID"\n')
        identity.chmod(0o755)
        source=(LIB/'apn').read_text()
        for old,new in (("import { connect, error } from 'ubus';","function connect() { return {call:()=>null}; } function error() { return null; }"),
                        ('c=cursor()',f"c=cursor('{self.conf}','{self.tmp}/delta')"),
                        ('/usr/libexec/unisoc-modem/apn-identity',str(identity)),
                        ("'/run/",f"'{self.tmp}/run/"),("'/etc/config/",f"'{self.conf}/")):
            self.assertIn(old,source);source=source.replace(old,new)
        self.assertNotIn("'/run/",source)
        self.rpc_path=self.tmp/'apn';self.rpc_path.write_text(source)
        shutil.copyfile(LIB/'apn.uc',self.tmp/'apn.uc')

    def write_apn(self,*bound):
        text=("config profile 'automatic'\n option name 'SIM default'\n option apn ''\n option pdptype 'IPV4V6'\n"
              "config profile 'carrier'\n option name 'Carrier'\n option apn 'carrier.apn'\n option pdptype 'IP'\n")
        for iccid in bound:text+=f"config selection\n option iccid '{iccid}'\n option mode 'manual'\n option profile 'carrier'\n"
        (self.conf/'unisoc_apn').write_text(text)

    def rpc(self,action,payload,card='',cached=None):
        if cached:(self.tmp/'run/unisoc-apn-sim0.json').write_text(json.dumps({'iccid':cached}))
        p=subprocess.run(ucode()+[str(self.rpc_path),action],input=json.dumps(payload),capture_output=True,text=True,
                         timeout=30,env=dict(os.environ,TEST_ICCID=card))
        self.assertEqual(p.returncode,0,p.stderr)
        return json.loads(p.stdout)

    def uci(self,config):
        return (self.conf/config).read_text()

    def reads(self):
        return self.log.read_text().split() if self.log.exists() else []

    def test_global_apply_unbinds_the_card_in_the_slot(self):
        # kanoqwq/mu300-linux b7711366: a remembered SIM could never go back to the global WAN APN
        self.write_apn(self.CARD_A,self.CARD_B)
        self.assertEqual(self.rpc('apply',{'id':'automatic','remember':False},card=self.CARD_A),{'ok':1,'id':'automatic','pending':True})
        self.assertEqual(self.reads(),['0'])
        self.assertNotIn(self.CARD_A,self.uci('unisoc_apn'))
        self.assertIn(self.CARD_B,self.uci('unisoc_apn'),'another SIM keeps its remembered choice')
        self.assertNotIn('old.apn',self.uci('network'))
        self.assertIn("192.168.77.1",self.uci('network'))
        self.assertEqual(self.rpc('get',{},cached=self.CARD_A)['remembered'],False)

    def test_a_stale_cached_identity_is_not_unbound(self):
        # The cache still names card A, which has a remembered choice; card B is in the slot now.
        self.write_apn(self.CARD_A)
        self.assertEqual(self.rpc('apply',{'id':'carrier','remember':False},card=self.CARD_B,cached=self.CARD_A)['ok'],1)
        self.assertIn(self.CARD_A,self.uci('unisoc_apn'))
        self.assertIn("'carrier.apn'",self.uci('network'))

    def test_unreadable_card_with_a_remembered_choice_is_refused(self):
        self.write_apn(self.CARD_A)
        before=(self.uci('network'),self.uci('unisoc_apn'))
        self.assertEqual(self.rpc('apply',{'id':'carrier','remember':False}),{'ok':0,'error':'apn_identity'})
        self.assertEqual(self.reads(),['0'])
        self.assertEqual((self.uci('network'),self.uci('unisoc_apn')),before)

    def test_no_remembered_choice_reads_no_card_for_a_global_apply(self):
        # The AT+CCID read stays limited to remembering and to unbinding.
        self.assertEqual(self.rpc('apply',{'id':'carrier','remember':False},card=self.CARD_A)['ok'],1)
        self.assertEqual(self.reads(),[])
        self.assertIn("'carrier.apn'",self.uci('network'))
        self.assertEqual(self.rpc('apply',{'id':'carrier','remember':True},card=self.CARD_A)['ok'],1)
        self.assertEqual(self.reads(),['0'])
        self.assertIn(self.CARD_A,self.uci('unisoc_apn'))
