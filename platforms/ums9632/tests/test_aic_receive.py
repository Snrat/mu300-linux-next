"""The receive path of the Pro models' Wi-Fi driver (AIC8800), run on the host with fixtures/aic_reorder.c: clients that
leave while their frames are being put in order, fragments, aggregates and numbers that a client or the firmware gets
wrong, and what each client has sent."""
import os
import re
import tempfile
import unittest

import aic_source as aic


@unittest.skipUnless(os.name == 'posix', 'C fixture')
class Receive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix='aic-receive-')
        cls.addClassCleanup(folder.cleanup)
        rx, header, defs, types = (aic.read('aic8800_fdrv/' + n) for n in ('rwnx_rx.c', 'rwnx_rx.h', 'rwnx_defs.h', 'aicwf_txrxif.h'))
        functions = [aic.between(rx, 'static inline\nstruct rwnx_vif *rwnx_rx_get_vif', '\n}\n') + '\n}\n',
                     aic.between(rx, 'void rwnx_rx_data_skb_resend(', '#ifdef CONFIG_HE_FOR_OLD_KERNEL'),
                     rx[rx.index('#ifdef AICWF_RX_REORDER\nvoid reord_rxframe_free('):]]
        prototypes = aic.between(header, '#ifdef AICWF_RX_REORDER\nstruct recv_msdu *reord_rxframe_alloc', '#ifdef CONFIG_HE_FOR_OLD_KERNEL') + '\n'.join(
            f'{line};' for line in re.findall(r'(?m)^(?:bool|void) reord_rxframes_(?:process|ind)\([^{]*\)', rx))
        for name, args in (('reord_remove_vif', 'struct aicwf_rx_priv *a, struct rwnx_vif *b'), ('rwnx_defrag_flush', 'struct rwnx_hw *a')):
            if name not in rx:
                functions.append(f'void {name}({args}) {{ }}\n')
        stats = 'struct rwnx_rx_rate_stats { int size; };\n' + aic.struct(defs, 'rwnx_sta_stats')
        code = (aic.FIXTURES / 'aic_reorder.c').read_text()
        for mark, text in (('rwnx_sta_stats', stats), ('defrag_ctrl_info', aic.struct(defs, 'defrag_ctrl_info')),
                           ('rx types', aic.between(types, '#define DEFRAG_MAX_WAIT', 'static inline int aicwf_bus_start(')),
                           ('prototypes', prototypes), ('functions', '\n'.join(functions))):
            code = code.replace(f'/* PRODUCTION: {mark} */', text)
        cls.program = aic.build(folder.name, 'receive', code, *(['-DCOUNTERS'] if 'rx_bytes' in stats else []))
        cls.names = re.findall(r'ONE\((\w+)\)', code.split('} cases[] = {')[1])

    def test_every_case(self):
        self.assertEqual(len(self.names), 20)
        for name in self.names:
            with self.subTest(name):
                self.assertEqual(aic.run(self.program, name), '')


if __name__ == '__main__':
    unittest.main()
