"""The LTE Timing Advance on the dashboard (dikeckaan/mu300-linux#547, from DeeJayMX/mu300-linux@330b4f9d by Eliott PXL).

The collector asks AT+CCED=0,1 once per full round, only while an LTE serving cell is read, and publishes the eighth
field as lte_ta; the home page shows it as a rough distance. Fusion also drops the placeholder answer this U30 Air gives
on SA (EARFCN 0, RSRP index 99), and the page keeps the last value through a round's earlier, partial stages.
"""
import json
import shutil
import subprocess

from helpers import ShellTest, TOP, requires

CELL = TOP / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/cell'
HOME = TOP / 'openwrt/luci-app-mu300/htdocs/luci-static/resources/view/mu300/home.js'
COMMON = TOP / 'openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/common.js'


def function(text, start):
    i = text.index(start)
    return text[i:text.index('\n}\n', i) + 3]


class Collector(ShellTest):
    def test_cced_answers(self):
        fn = function(CELL.read_text(encoding='utf-8'), 'cced_ta() {')
        cases = [('+CCED: 286,03,43417,88103723,0,1279,37,18\r\nOK\r\n', '18'),   # an F50 on LTE (upstream)
                 ('AT+CCED=0,1\n+CCED: 208,01,792,26228230,0,6400,81,27\nOK\n', '27'),
                 ('+CCED: 208,01,790,25478145,0,3000,24,0\nOK\n', '0'),
                 ('+CCED: 208,01,790,25478145,0,3000,24,1282\n', '1282'),
                 ('+CCED: 208,01,790,25478145,0,3000,24,65535\nOK\n', ''),
                 ('+CCED: 208,01,790,25478145,0,3000,24,-1\n', ''),
                 ('+CCED: 460,00,0,82767875,0,0,99,99\r\nOK\r\n', ''),           # this U30 Air on SA, 2026-12-10
                 ('+CCED: 460,00,1,82767875,0,1300,99,12\n', ''),                # RSRP index unknown
                 ('+CCED: 81,27\nOK\n', ''), ('ERROR\n', ''), ('', '')]
        for shell in self.each_shell():
            for reply, want in cases:
                r = self.sh(shell, fn + 'printf "%s" "$R" | cced_ta', R=reply)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.strip(), want, reply)
        # mu300-modemd's own collection parses with cellparse.uc: the same answers, the same TA
        from helpers import ucode, ucode_paths
        if ucode():
            for reply, want in cases:
                code = "import * as cp from 'mu300.cellparse'; print(sprintf('%J', cp.cced_ta(" + json.dumps(reply) + ")));"
                p = subprocess.run(ucode() + ucode_paths()[2:] + ['-e', code], capture_output=True, text=True, timeout=10)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(json.loads(p.stdout), int(want) if want else None, reply)

    def test_asked_on_full_rounds_with_an_lte_serving_cell_only(self):
        s = CELL.read_text(encoding='utf-8')
        ask = s.index("TA=$(at 'AT+CCED=0,1' 2 | cced_ta)")
        self.assertIn('if [ "$QUERY_SERVING" = 1 ] && [ "$LTE" != null ]; then TA=', s)
        self.assertLess(s.index('[ "$MODE" = fast ] && exit 0'), ask)
        self.assertLess(s.index('if [ "$MODE" = full ]; then'), ask)
        self.assertIn('"lte_ta":%s}', s)
        self.assertIn('"$(n_or_null "$TA")"', s)

    @requires('/proc/sys/kernel/random/boot_id', why='the cell script keys its cache to the boot id')
    def test_no_lte_cell_no_question_and_a_null_field(self):
        self.stub('uci', 'exit 1')
        self.stub('fake-at', r"""printf '%s\n' "$*" >> "$STUBLOG/at-commands"
case "$*" in
  *AT+CFUN?*) printf '+CFUN: 1\nOK\n' ;;
  *AT+CCED*)  printf '+CCED: 460,00,0,82767875,0,0,99,99\nOK\n' ;;
  *)          printf 'OK\n' ;;
esac""")
        for i, shell in enumerate(self.each_shell()):
            run = self.tmp / f'run-{i}'
            r = self.script(shell, CELL, 'full', MU300_AT=self.stubs / 'fake-at', MU300_DASH_DIR=run,
                            MU300_DASH_IDENT_DIR=self.tmp / f'ident-{i}', MU300_DASH_POOL_DIR=self.tmp / f'pool-{i}')
            self.assertEqual(r.returncode, 0, r.stderr)
            cell = json.loads((run / 'cell.json').read_text())
            self.assertIsNone(cell['lte'])
            self.assertIn('lte_ta', cell)
            self.assertIsNone(cell['lte_ta'])
            self.assertNotIn('AT+CCED', (self.tmp / 'at-commands').read_text())


class Page(ShellTest):
    def setUp(self):
        super().setUp()
        self.node = shutil.which('node')
        if not self.node:
            self.skipTest('node unavailable')

    def run_js(self, code):
        r = subprocess.run([self.node, '-e', code], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_distance_text(self):
        body = function(HOME.read_text(encoding='utf-8'), 'function ltaText(')
        self.run_js(body + '''
const want = [[18, ' · TA 18 (~1.4 km)'], [0, ' · TA 0 (~0 m)'], [12, ' · TA 12 (~938 m)'], [1282, ' · TA 1282 (~100.2 km)'],
              [null, ''], [undefined, ''], [1283, ''], [-1, ''], ['18', '']];
for (const [ta, w] of want) if (ltaText(ta) !== w) throw Error(String(ta) + ': ' + ltaText(ta));
''')
        self.assertIn("+ ltaText(c.lte_ta) + '</span></div>'", HOME.read_text(encoding='utf-8'))

    def test_partial_stages_keep_the_last_value(self):
        body = function(COMMON.read_text(encoding='utf-8'), 'function mergeCell(')
        self.run_js(body + '''
const full = {card: 1, lte_ta: 16, ident: {a: 1}, qos: 2, neigh: [1]};
let m = mergeCell(full, {card: 1, partial: 1, neigh_pending: 1, lte_ta: null});
if (m.lte_ta !== 16) throw Error('partial dropped the TA: ' + m.lte_ta);
m = mergeCell(m, {card: 1, partial: 0, lte_ta: null});
if (m.lte_ta !== null) throw Error('a finished round without a reading must clear it: ' + m.lte_ta);
m = mergeCell(full, {card: 0, partial: 1, lte_ta: null});
if (m.lte_ta !== null) throw Error('another card must not inherit it');
''')
