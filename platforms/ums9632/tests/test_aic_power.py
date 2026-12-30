"""The Pro models' Wi-Fi driver (AIC8800) and a chip that does not always wake when it is asked, run on the host with
fixtures/aic_sdio_power.c: what the driver takes for awake, what it sends then, and when it lets the chip sleep. With
fixtures/aic_sdio_queue.c: what becomes of the frames that were not sent, and with aic_sdio_threads.c the same while the
send thread is at work."""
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
        self.assertEqual(len(self.names), 11)
        for name in self.names:
            with self.subTest(name):
                self.assertEqual(aic.run(self.program, name), '')

    def test_the_standby_report_can_read_whether_the_chip_confirms(self):
        self.assertIn('static int wake_confirmed;\nmodule_param(wake_confirmed, int, 0444);\n', aic.read('aic8800_fdrv/aicwf_sdio.c'))
        self.assertRegex(aic.read('aic8800_fdrv/Makefile'), r'(?m)^MODULE_NAME *[:?]?= *aic8800_fdrv\s*$')
        report = aic.TOP.parents[1] / 'openwrt/luci-app-mu300/root/usr/libexec/unisoc-modem/standby-test.uc'
        self.assertIn("read('/sys/module/aic8800_fdrv/parameters/wake_confirmed')", report.read_text(encoding='utf-8'))

    def test_frames_that_wait_go_with_their_interface(self):
        sdio, queue, header = (aic.read('aic8800_fdrv/' + n) for n in ('aicwf_sdio.c', 'aicwf_txrxif.c', 'aicwf_txrxif.h'))
        types = '#define SDIO_TXDESC_CNT 64\n' + aic.struct(header, 'frame_queue')
        functions = ''.join(aic.function(queue, n) for n in ('aicwf_frame_queue_penq', 'aicwf_frame_queue_init', 'aicwf_is_framequeue_empty', 'aicwf_frame_dequeue', 'aicwf_frame_enq'))
        code = (aic.FIXTURES / 'aic_sdio_queue.c').read_text().replace('/* PRODUCTION: types */', types)
        code = code.replace('/* PRODUCTION: queue */', functions + ''.join(aic.function(sdio, n) for n in ('aicwf_sdio_drop_tx', 'aicwf_sdio_bus_txdata')))
        with tempfile.TemporaryDirectory(prefix='aic-queue-') as folder:
            self.assertEqual(aic.run(aic.build(folder, 'queue', code)), '')

    def test_with_the_send_thread_running(self):
        sdio, queue, header, pipe = (aic.read('aic8800_fdrv/' + n) for n in ('aicwf_sdio.c', 'aicwf_txrxif.c', 'aicwf_txrxif.h', 'aicwf_txpipe.h'))
        functions = [aic.function(queue, n) for n in ('aicwf_frame_queue_penq', 'aicwf_frame_queue_init', 'aicwf_is_framequeue_empty', 'aicwf_frame_dequeue', 'aicwf_frame_enq')]
        functions += [aic.function(sdio, n) for n in ('aicwf_txpipe_send', 'aicwf_sdio_flow_ctrl_msg', 'aicwf_sdio_flow_ctrl', 'aicwf_sdio_txpkt', 'aicwf_sdio_aggrbuf_reset', 'aicwf_sdio_aggr_send', 'aicwf_sdio_aggr',
                                                      'aicwf_sdio_send', 'aicwf_sdio_tx_msg', 'aicwf_sdio_tx_process', 'aicwf_sdio_drop_tx', 'aicwf_sdio_bus_txdata', 'aicwf_sdio_bus_txmsg', 'sdio_bustx_thread')]
        code = (aic.FIXTURES / 'aic_sdio_threads.c').read_text()
        for mark, text in (('types', aic.struct(header, 'frame_queue')), ('pipe', re.sub(r'(?m)^#include <linux/[^>]+>\n', '', pipe)), ('functions', ''.join(functions))):
            code = code.replace(f'/* PRODUCTION: {mark} */', text)
        names = re.findall(r'ONE\((\w+)\)', code.split('} cases[] = {')[1])
        self.assertEqual(len(names), 4)
        with tempfile.TemporaryDirectory(prefix='aic-threads-') as folder:
            program = aic.build(folder, 'threads', code, '-pthread')
            for name in names:
                with self.subTest(name):
                    self.assertEqual(aic.run(program, name), '')


if __name__ == '__main__':
    unittest.main()
