"""The Pro models' Wi-Fi driver (AIC8800) and a chip that does not always wake when it is asked, run on the host with
fixtures/aic_sdio_power.c: what the driver takes for awake, what it sends then, and when it lets the chip sleep."""
import os
import re
import tempfile
import unittest

import aic_source as aic


@unittest.skipUnless(os.name == 'posix', 'C fixture')
class Power(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix='aic-power-')
        cls.addClassCleanup(folder.cleanup)
        sdio = aic.read('aic8800_fdrv/aicwf_sdio.c')
        power = '\n'.join(aic.function(sdio, n) for n in ('aicwf_sdio_pwrctl_timer', 'aicwf_sdio_wakeup', 'aicwf_sdio_sleep_allow', 'aicwf_sdio_pwr_stctl', 'aicwf_sdio_tx_process'))
        code = (aic.FIXTURES / 'aic_sdio_power.c').read_text().replace('/* PRODUCTION: power */', power)
        cls.program = aic.build(folder.name, 'power', code)
        cls.names = re.findall(r'ONE\((\w+)\)', code.split('} cases[] = {')[1])

    def test_every_case(self):
        self.assertEqual(len(self.names), 8)
        for name in self.names:
            with self.subTest(name):
                self.assertEqual(aic.run(self.program, name), '')


if __name__ == '__main__':
    unittest.main()
