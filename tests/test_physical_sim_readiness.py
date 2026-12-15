"""Physical SIM switch: a transient AT non-answer is one readiness attempt; a rollback verifies what was ready.

Ported from kanoqwq/mu300-linux 1c7e47ea and kanoqwq/u30pro_openwrt beef1e1b (tests/test_physical_sim_readiness.py)
onto our CardsFixture. Rollback of a peer stack (not the original data stack) differs by owner:
- V50 (mu300-v50-sim, kano's rule): always --pair-route, so a peer card that never answers is tolerated.
- U30 Pro/F50 Pro (mu300-physical-sim, adapted): --pair-route only when the peer stack had no radio before the
  switch (an empty slot); a peer card that was on the radio keeps the full route, and a failure keeps the mark.
"""
import json
import sys
import unittest
from pathlib import Path
import test_v50_sim as v50
from helpers import requires

# Wraps the fixture's mu300-at. READINESS_FAULT=pin|rf answers "no reply" (exit 1, as mu300-at does for busy,
# no answer or no final response) READINESS_GAPS times to CPIN? or, once RF-on was requested, to CFUN?.
# READINESS_RESTORE_ONLY delays the fault until the injected logical failure started the rollback;
# READINESS_RESTORE_EMPTY makes every card answer CME 10 (no card) from then on.
# READINESS_RF_GARBAGE answers one non-empty reply without a CFUN state after RF-on.
FAULT = r'''exec python3 - "$@" <<'PY'
import os,sys,subprocess
from pathlib import Path
root=Path(os.environ['STUBLOG']);cmd=sys.argv[-1]
if os.environ.get('READINESS_RESTORE_EMPTY') and (root/'failed-logical-once').exists() and 'CPIN?' in cmd:
 print('+CME ERROR: 10');sys.exit(0)
if os.environ.get('READINESS_RF_GARBAGE') and 'CFUN?' in cmd and (root/'rf-on-seen').exists() and not (root/'rf-garbage').exists():
 (root/'rf-garbage').touch();print('+CME ERROR: 100');sys.exit(0)
phase='pin' if 'CPIN?' in cmd else 'rf' if 'CFUN?' in cmd and (root/'rf-on-seen').exists() else None
if os.environ.get('READINESS_RESTORE_ONLY') and not (root/'failed-logical-once').exists():phase=None
if phase and os.environ.get('READINESS_FAULT')==phase:
 p=root/(phase+'-transport-gaps');n=int(p.read_text()) if p.exists() else 0
 if n<int(os.environ.get('READINESS_GAPS','2')):
  p.write_text(str(n+1));print('mu300-at: no answer from the daemon',file=sys.stderr);sys.exit(1)
rc=subprocess.call([str(Path(os.environ['MU300_BIN'])/'mu300-at-original'),*sys.argv[1:]])
if '+SFUN=4' in cmd and rc==0:(root/'rf-on-seen').touch()
sys.exit(rc)
PY'''


def stack_of(model, target):
    # V50 board 1, U30 Pro board 0 and F50 Pro board 4 (the fixture defaults): 3 is on stack 0, 2 and 4 on stack 1.
    return 0 if target == 3 else 1


@requires('/proc/uptime', why='the card owners time SIM switching with /proc/uptime')
class Readiness(unittest.TestCase):
    def fixtures(self):
        # (fixture, model, target, peer rollback always tolerates a silent card)
        result = [(v50.V50Cards, 'v50', 3, True), (v50.V50Cards, 'v50', 2, True)]
        top = Path(__file__).resolve().parents[1]
        pro = (top.parents[1] if top.parent.name == 'platforms' else top)/'platforms/ums9632'
        if (pro/'devices/u30pro').is_dir():
            if str(pro/'tests') not in sys.path:
                sys.path.append(str(pro/'tests'))
            import test_u30pro_cards as u30pro
            import test_f50pro_cards as f50pro
            result += [(u30pro.U30ProCards, 'u30pro', 3, False), (u30pro.U30ProCards, 'u30pro', 2, False),
                       (f50pro.F50ProCards, 'f50pro', 3, False), (f50pro.F50ProCards, 'f50pro', 4, False)]
        return result

    def install_fault(self, f):
        original = f.stubs/'mu300-at-original'
        original.write_bytes((f.stubs/'mu300-at').read_bytes())
        original.chmod(0o755)
        f.stub('mu300-at', FAULT)

    def exercise(self, check, peer_only=False, cfun=(1, 1), marked=False, **env):
        for cls, model, target, lenient in self.fixtures():
            active = stack_of(model, target) == 0
            if peer_only and active:
                continue
            f = cls()
            f.setUp()
            try:
                self.install_fault(f)
                for shell in f.shells:
                    with self.subTest(model=model, target=target, shell=' '.join(shell)):
                        f.state.write_text(json.dumps(dict(f.initial, cfun=list(cfun))))
                        for name in ('chip_select', 'psim_select'):
                            (f.hw/name).write_text('1\n' if model == 'f50pro' else '0\n')
                        for name in ('pin-transport-gaps', 'rf-transport-gaps', 'rf-on-seen', 'rf-garbage',
                                     'commands', 'failed-logical-once'):
                            (f.tmp/name).unlink(missing_ok=True)
                        for pending in (f.run/'mu300').glob('*-route-pending-*'):
                            pending.unlink()
                        marker = f.run/'mu300'/f'{model}-switch-incomplete'
                        marker.unlink(missing_ok=True)
                        if marked:
                            marker.touch()
                        result = f.call(shell, 'apply', str(target), **env)
                        state = json.loads(f.state.read_text())
                        status = json.loads(f.call(shell, 'status').stdout)
                        check(f, model, target, active, lenient, result, state, status, marker)
                        self.assertFalse((f.run/'unisoc-data-sim-switch').exists())
                        self.assertFalse((f.run/'mu300/sim-sequence').exists())
            finally:
                f.tearDown()

    def gaps(self, f, phase):
        path = f.tmp/(phase+'-transport-gaps')
        return int(path.read_text()) if path.exists() else 0

    def succeeded(self, f, model, target, result, state, status, marker):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(state[model+'_card'], target)
        self.assertTrue(state['up'])
        self.assertEqual(state['cfun'][stack_of(model, target)], 1)
        self.assertFalse(marker.exists())
        self.assertTrue(status['ready'])
        self.assertEqual(status['active_card'], target)

    def restored(self, f, model, result, state, status, marker):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('sim_switch_failed_restored', result.stderr)
        self.assertNotIn('sim_rollback_failed', result.stderr)
        self.assertFalse(marker.exists())
        self.assertTrue(state['up'])
        self.assertTrue(status['ready'])
        self.assertEqual(state[model+'_card'], f.initial[model+'_card'])

    def test_sim_transport_gaps_do_not_poison_recovery_state(self):
        def check(f, model, target, active, lenient, result, state, status, marker):
            self.succeeded(f, model, target, result, state, status, marker)
            self.assertEqual(self.gaps(f, 'pin'), 2)
        self.exercise(check, READINESS_FAULT='pin', READINESS_GAPS='2')

    def test_rf_transport_gaps_do_not_poison_recovery_state(self):
        def check(f, model, target, active, lenient, result, state, status, marker):
            self.succeeded(f, model, target, result, state, status, marker)
            self.assertEqual(self.gaps(f, 'rf'), 2)
        self.exercise(check, READINESS_FAULT='rf', READINESS_GAPS='2')

    def test_a_reply_without_cfun_state_still_fails_at_once(self):
        # Only "no reply" is retried. A second CFUN? would read +CFUN: 1 and wrongly complete the switch.
        def check(f, model, target, active, lenient, result, state, status, marker):
            self.assertTrue((f.tmp/'rf-garbage').exists())
            self.restored(f, model, result, state, status, marker)
            self.assertIn('card_power_failed', result.stderr)
            self.assertEqual(state['cfun'], [1, 1])
        self.exercise(check, READINESS_RF_GARBAGE='1')

    def test_persistent_failure_remains_bounded_and_does_not_fake_readiness(self):
        def check(f, model, target, active, lenient, result, state, status, marker):
            self.assertNotEqual(result.returncode, 0)
            # The original budget: eight SIM checks on the target, then eight while routing the old source back.
            self.assertEqual(self.gaps(f, 'pin'), 16)
            self.assertEqual(state.get(model+'_card'), f.initial[model+'_card'])
            stack = stack_of(model, target)
            self.assertEqual(state['cfun'][1-stack], 1, 'the other stack is never touched')
            if not active and lenient:
                # V50 keeps kano's rule: the peer card that never answered stays off the radio (cfun[1]=0)
                # while the rollback reports it restored; the U30 Pro/F50 Pro engine reports it below.
                self.restored(f, model, result, state, status, marker)
                self.assertEqual(state['cfun'], [1, 0])
                return
            # The original data stack, and on the Pro engine a peer card that was on the radio, need the full
            # CPIN/RF route: the rollback fails, keeps the mark and the old choice, and never claims readiness.
            self.assertIn('sim_rollback_failed', result.stderr)
            self.assertTrue(marker.exists())
            self.assertFalse(status['ready'])
            self.assertFalse(state['up'])
            self.assertEqual(state['cfun'][stack], 0)
            if model != 'v50':
                self.assertTrue(status['incomplete'])
        self.exercise(check, READINESS_FAULT='pin', READINESS_GAPS='999')

    def test_rollback_waits_through_transport_gaps_before_releasing_readiness(self):
        def check(f, model, target, active, lenient, result, state, status, marker):
            self.restored(f, model, result, state, status, marker)
            self.assertEqual(self.gaps(f, 'pin'), 2)
            # Both stacks are back on the radio, the peer card included (cfun[1]).
            self.assertEqual(state['cfun'], [1, 1])
        self.exercise(check, READINESS_FAULT='pin', READINESS_GAPS='2', FAIL_LOGICAL='1', READINESS_RESTORE_ONLY='1')

    def test_rollback_allows_original_empty_peer_without_disabling_old_data_stack(self):
        # The peer stack had no card (and so no radio) before the switch; its rollback finds no card again.
        def check(f, model, target, active, lenient, result, state, status, marker):
            self.restored(f, model, result, state, status, marker)
            self.assertEqual(state['cfun'], [1, 0])
            calls = (f.tmp/'commands').read_text()
            self.assertNotIn('AT+SPACTCARD=0;+SFUN', calls)
            if model != 'v50':
                # The peer's radio state is read once, before the WAN goes down.
                self.assertLess(calls.index('AT+SPACTCARD=1;+CFUN?'), calls.index('ifdown'))
        self.exercise(check, peer_only=True, cfun=(1, 0), FAIL_LOGICAL='1', READINESS_RESTORE_ONLY='1',
                      READINESS_RESTORE_EMPTY='1')

    def test_pro_rollback_does_not_tolerate_a_silent_peer_card_that_was_on_the_radio(self):
        # The same empty-card answer during the rollback, but the peer card was on the radio before the switch.
        def check(f, model, target, active, lenient, result, state, status, marker):
            if lenient:
                self.restored(f, model, result, state, status, marker)  # V50: kano's rule, see above
                return
            self.assertIn('sim_rollback_failed', result.stderr)
            self.assertTrue(marker.exists())
            self.assertEqual((status['ready'], status['incomplete']), (False, True))
            self.assertEqual(state['cfun'], [1, 0])
        self.exercise(check, peer_only=True, FAIL_LOGICAL='1', READINESS_RESTORE_ONLY='1', READINESS_RESTORE_EMPTY='1')

    def test_pro_repair_switch_keeps_the_full_route_for_the_peer(self):
        # With the mark of an earlier failed switch the state before this one is unknown: no tolerance.
        def check(f, model, target, active, lenient, result, state, status, marker):
            if model == 'v50':
                self.assertIn('dual_boot_required', result.stderr)  # V50 refuses until reboot
                return
            self.assertIn('sim_rollback_failed', result.stderr)
            self.assertTrue(marker.exists())
            calls = (f.tmp/'commands').read_text()
            self.assertNotIn('+CFUN?', calls[:calls.index('ifdown')], 'no peer radio read for a repair switch')
        self.exercise(check, peer_only=True, cfun=(1, 0), marked=True, FAIL_LOGICAL='1', READINESS_RESTORE_ONLY='1',
                      READINESS_RESTORE_EMPTY='1')


if __name__ == '__main__':
    unittest.main(verbosity=2)
