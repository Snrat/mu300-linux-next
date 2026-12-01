"""The battery page has one shared module and one fixed entry per history owner."""
import json
import re
import shutil
import subprocess
import unittest
from helpers import TOP

PLUGIN = TOP/'openwrt/luci-app-mu300'
JS = PLUGIN/'htdocs/luci-static/resources'
# Menu node -> (view, ubus object, marker written by that owner).
OWNERS = {
    'admin/modem/battery': ('mu300/battery', 'unisoc-battery-history', '/run/unisoc-battery-history/present'),
    'admin/modem/battery-u30pro': ('mu300/battery-u30pro', 'u30pro.battery', '/run/u30pro-battery/present'),
}
DRIVER = r'''
const fs=require('fs');const [view,entry]=process.argv.slice(1);const calls=[];
const rpc={declare:o=>(...a)=>{calls.push([o.object,o.method,a]);return Promise.resolve({present:true,now:1,first:null,current:{}});}};
const M={translate:s=>s,uiLanguage:()=>'en'};
const BatteryView=new Function('baseclass','view','rpc','poll','M','Charge',fs.readFileSync(view,'utf8'))({extend:x=>x},{extend:x=>x},rpc,{add(){},remove(){}},M,{mount(){}});
const app=new Function('BatteryView',fs.readFileSync(entry,'utf8'))(BatteryView);
Object.assign(app,{_generation:0,_range:'24h',notice:{setAttribute(){},textContent:''},chart:{replaceChildren(){}},paint(){}});
app.refresh().then(()=>console.log(JSON.stringify(calls)));
'''


class BatteryEntries(unittest.TestCase):
    def test_each_menu_node_depends_only_on_its_own_owner(self):
        menu = json.loads((PLUGIN/'root/usr/share/luci/menu.d/luci-app-mu300.json').read_text(encoding='utf-8'))
        views = {node: spec['action']['path'] for node, spec in menu.items() if spec.get('action', {}).get('type') == 'view'}
        for node, (view, _, marker) in OWNERS.items():
            self.assertEqual(views[node], view)
            self.assertEqual(menu[node]['depends']['fs'], {marker: 'file'})
            self.assertEqual(list(views.values()).count(view), 1)
        titles = {(menu[node]['title'], menu[node]['order']) for node in OWNERS}
        self.assertEqual(len(titles), 1, 'both owners show the same page entry')

    def test_entries_fix_one_object_and_the_module_names_none(self):
        shared = (JS/'mu300/battery-view.js').read_text(encoding='utf-8')
        self.assertIn('object: object', shared)
        for _, (view, owner, _) in OWNERS.items():
            self.assertNotIn(owner, shared)
            entry = (JS/'view'/(view + '.js')).read_text(encoding='utf-8')
            self.assertEqual(re.findall(r"BatteryView\.view\('([^']+)'\)", entry), [owner])
            for _, (_, other, _) in OWNERS.items():
                if other != owner:
                    self.assertNotIn(other, entry)

    def test_acl_reads_history_from_both_owners_only(self):
        acl = json.loads((PLUGIN/'root/usr/share/rpcd/acl.d/luci-app-mu300.json').read_text(encoding='utf-8'))
        read = acl['luci-app-mu300']['read']['ubus']
        for _, (_, owner, _) in OWNERS.items():
            self.assertEqual(read[owner], ['history'])

    @unittest.skipUnless(shutil.which('node'), 'Node.js runs the LuCI module')
    def test_refresh_calls_only_the_fixed_owner(self):
        for _, (view, owner, _) in OWNERS.items():
            result = subprocess.run(['node', '-e', DRIVER, str(JS/'mu300/battery-view.js'), str(JS/'view'/(view + '.js'))],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), [[owner, 'history', ['24h', 240]]])


if __name__ == '__main__':
    unittest.main()
