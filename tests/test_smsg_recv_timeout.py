"""smsg_recv() with a finite timeout reports success as 0, like its other modes.

wait_event_interruptible_timeout() returns the jiffies left when the message
came in time; smsg_recv() passed that on, and smsg_ch_open() takes any non-zero
value as an error, so every channel opened with a finite timeout failed even
when pm_sys answered. The DDR DVFS module opens SMSG_CH_PM_CTRL that way.
From liuwang97/mu300-linux c01b4e70.
"""
import re
import unittest
from pathlib import Path

SMSG = Path(__file__).resolve().parents[1] / 'upstream/modules/sprd_modem/sipc/smsg.c'


class SmsgRecvTimeout(unittest.TestCase):
    def test_finite_wait_success_is_zero(self):
        source = SMSG.read_text(encoding='utf-8')
        body = source[source.index('int smsg_recv(u8 dst, struct smsg *msg, int timeout)'):]
        body = body[:body.index('\n}\n')]
        finite = body[body.index('wait_event_interruptible_timeout'):body.index('/* read smsg from cache */')]
        # every failure of the finite wait leaves through recv_failed; what remains is success, reported as 0
        self.assertRegex(finite, r'goto recv_failed;\s*}\s*/\*[^*]*\*/\s*rval = 0;\s*}\s*$')

    def test_ch_open_still_treats_non_zero_as_failure(self):
        source = SMSG.read_text(encoding='utf-8')
        self.assertIn('rval = smsg_recv(dst, &mrecv, timeout);\n\t\tif (rval != 0) {', source)


if __name__ == '__main__':
    unittest.main()
