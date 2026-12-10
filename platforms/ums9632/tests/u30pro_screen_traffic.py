"""The U30 Pro screen's traffic page (kanoqwq/u30pro_openwrt f1992984) with the billing year of
dikeckaan/mu300-linux#519: the feeder's projection (traffic-screen.uc) in OpenWrt's ucode, and the native page, detail
and alert rendered on the host. All data is synthetic."""
import json, os, shutil, subprocess, tempfile, unittest
from pathlib import Path
TOP = Path(__file__).resolve().parents[1]
REPO = TOP.parents[1]
NATIVE = TOP / 'devices/u30pro/native/tools'
SCREEN = TOP / 'devices/u30pro/overlay/usr/share/ucode/u30pro'
IMAGE = os.environ.get('MU300_TEST_OPENWRT_IMAGE') or os.environ.get('U30PRO_ROOTFS_IMAGE')

PROJECTION = r'''
import { project } from 'traffic-screen';
let count=0;
function check(v,label) { if (!v) die('FAIL '+label+'\n'); count++; }
let base={slot:0,clock_ok:true,cycle_used:2e9,monthly_limit:10e9,daily_limit:0,today_used:1e8,month_used:2e9,
    cycle_start:'2026-12-01',cycle_end:'2027-01-01',plan_name:'Plan'};
function snap(extra) { let s=json(sprintf('%J',base)); for (let k,v in extra) s[k]=v; return {status:s}; }
let wan_down={autostart:false,up:false,pending:false}, blocked={active_slot:0,blocked:true};
// a snapshot from before the year: the cycle, as before
let p=project(snap({}),{},{},{},'0','SIM 1');
check(p.traffic_ready==1 && p.traffic_used==2e9 && p.traffic_limit==10e9 && p.traffic_end=='2027-01-01' &&
    p.traffic_yearly==0 && p.traffic_alert==0 && p.traffic_alert_yearly==0,'cycle only');
check(project(snap({clock_ok:false}),{},{},{},'0').traffic_ready==0,'no clock, no numbers');
check(project(snap({cycle_start:'2026-12-01\nx'}),{},{},{},'0').traffic_ready==0,'a whole date only');
let year={yearly_limit:100e9,yearly_used:60e9,year_start:'2026-03-15',year_end:'2027-03-15'};
// the year is closer to its cap (60 % against 20 %): its numbers on the card
p=project(snap(year),{},{},{},'0');
check(p.traffic_yearly==1 && p.traffic_used==60e9 && p.traffic_limit==100e9 && p.traffic_end=='2027-03-15','year first');
year.yearly_used=10e9;
p=project(snap(year),{},{},{},'0');
check(p.traffic_yearly==0 && p.traffic_used==2e9,'the cycle when it is closer');
year.yearly_used=20e9;
check(project(snap(year),{},{},{},'0').traffic_yearly==1,'a tie goes to the year');
// alerts: the cycle's keeps its key; the year's after it, before the day's
let cycle_key=project(snap({cycle_used:11e9}),{},{},{},'0').traffic_key;
year.yearly_used=100e9;
p=project(snap(year),{},{},{},'0');
check(p.traffic_alert==1 && p.traffic_alert_yearly==1 && p.traffic_daily==0 && p.traffic_alert_used==100e9 &&
    index(p.traffic_key,':year:2026-03-15:')>0,'yearly notice');
let both=json(sprintf('%J',year)); both.cycle_used=11e9;
p=project(snap(both),{},{},{},'0');
check(p.traffic_alert_yearly==0 && p.traffic_key==cycle_key,'the cycle notice first, with its old key');
// the cut: the cycle's line or, asked for, the yearly cap
p=project(snap(year),{enabled:false,limit_gb:0,yearly_cut:true},blocked,wan_down,'0');
check(p.traffic_alert==3 && p.traffic_alert_yearly==1 && index(p.traffic_key,':year-cutoff:')>0,'yearly cut, stopped');
p=project(snap(year),{enabled:false,limit_gb:0,yearly_cut:true},{},{},'0');
check(p.traffic_alert==2,'yearly cut, not stopped yet');
p=project(snap(both),{enabled:true,limit_gb:10,yearly_cut:true},blocked,wan_down,'0');
check(p.traffic_alert==3 && p.traffic_alert_yearly==0 && index(p.traffic_key,':cutoff:')>0,'the cycle line first');
p=project(snap(year),{enabled:false,limit_gb:0},{},{},'0');
check(p.traffic_alert==1,'no yearly cut asked: a notice');
// the day after the cycle and the year
p=project(snap({daily_limit:1e8}),{},{},{},'0');
check(p.traffic_alert==1 && p.traffic_daily==1 && p.traffic_alert_yearly==0,'daily notice');
printf('PASS %d screen traffic projections\n',count);
'''

HOST = r'''#define UI_HOST
#define UI_RUN "TEST_RUN"
#define UI_SYSFS "TEST_RUN"
#define main simulator_main
#include "u30pro_ui.c"
#undef main
#include <assert.h>
static uint32_t *a, *b;
static size_t bytes;
static int differs(int x0, int y0, int x1, int y1) {
 for (int y = y0; y <= y1; y++) for (int x = x0; x <= x1; x++) if (a[y * scr.w + x] != b[y * scr.w + x]) return 1;
 return 0;
}
typedef void (*Draw)(Cv *);
static void shot(Draw draw, uint32_t *into) { memset(scr.p, 0, bytes); nhits = 0; draw(&scr); memcpy(into, scr.p, bytes); }
int main(void) {
 ui_init_canvases(); g_ms = vclock = 10000;
 assert(gx_has_all(FN12, "年度剩余套餐剩余今日用量"));
 assert(gx_has_all(FN14, "本年剩余本周期剩余本周期已用年度套餐今日本年本周期流量统计暂不可用"));
 bytes = (size_t)scr.w * scr.h * sizeof(uint32_t); a = malloc(bytes); b = malloc(bytes); assert(a && b);
 const char *feed[][2] = {{"traffic_ready","1"},{"traffic_slot","0"},{"traffic_label","SIM 1"},{"traffic_plan",""},
  {"traffic_used","60000000000"},{"traffic_limit","100000000000"},{"traffic_today","100000000"},{"traffic_month","2000000000"},
  {"traffic_end","2027-03-15"},{"traffic_alert","1"},{"traffic_alert_used","100000000000"},{"traffic_daily","0"},
  {"traffic_key","0:year:2026-03-15:100000000000:1"}};
 for (unsigned i = 0; i < sizeof feed / sizeof *feed; i++) feed_set(feed[i][0], feed[i][1]);
 assert(D.traffic.ready == 1 && D.traffic.yearly == 0 && D.traffic.alert_yearly == 0); /* a feeder from before */
 /* the card: only its right-hand label changes with the period */
 shot(page_traffic, a); feed_set("traffic_yearly", "1"); assert(D.traffic.yearly == 1); shot(page_traffic, b);
 assert(differs(122, 120, 204, 138)); assert(!differs(36, 120, 118, 138));
 /* the detail: the period's label, and the plan line when the plan has no name */
 feed_set("traffic_yearly", "0"); shot(page_traffic_detail, a); feed_set("traffic_yearly", "1"); shot(page_traffic_detail, b);
 assert(differs(40, 128, 200, 147)); assert(differs(40, 80, 200, 98));
 /* the alert: today, this cycle or this year */
 feed_set("traffic_alert_yearly", "0"); shot(draw_traffic_alert, a); feed_set("traffic_alert_yearly", "1"); shot(draw_traffic_alert, b);
 assert(differs(30, 94, 210, 113)); assert(!differs(30, 120, 210, 160));
 feed_set("traffic_daily", "1"); shot(draw_traffic_alert, b); memcpy(a, b, bytes);
 feed_set("traffic_alert_yearly", "0"); shot(draw_traffic_alert, b); assert(!differs(0, 0, scr.w - 1, scr.h - 1)); /* today wins */
 feed_set("traffic_ready", "0"); shot(page_traffic, a); shot(page_traffic_detail, a);
 puts("PASS native traffic card, detail and alert follow the period");
 return 0;
}
'''


class ScreenTraffic(unittest.TestCase):
    @unittest.skipUnless(IMAGE and shutil.which('docker'), 'Set MU300_TEST_OPENWRT_IMAGE to run ucode in OpenWrt')
    def test_projection(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'projection.uc').write_text(PROJECTION)
            r = subprocess.run(['docker', 'run', '--rm', '--pull=never', '--network', 'none', '--platform', 'linux/arm64',
                                '-e', 'TZ=UTC0', '--mount', f'type=bind,src={SCREEN},dst=/screen,readonly',
                                '--mount', f'type=bind,src={folder},dst=/t,readonly',
                                '--entrypoint', 'ucode', IMAGE, '-L', '/screen', '/t/projection.uc'],
                               capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn('screen traffic projections', r.stdout)

    @unittest.skipUnless(os.name == 'posix' and shutil.which('gcc'), 'POSIX host compiler')
    def test_native_labels_follow_the_period(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / 'test.c').write_text(HOST.replace('TEST_RUN', str(base)))
            r = subprocess.run(['gcc', '-std=gnu11', '-O1', '-I', str(NATIVE), str(base / 'test.c'), '-lm', '-o', str(base / 'test')],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(base / 'test')], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn('PASS native traffic card', r.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
