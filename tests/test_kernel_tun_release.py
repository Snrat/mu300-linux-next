"""Closing a tun or tap file on 6.18.68 to 6.18.70: the socket's file pointer is cleared under sk_callback_lock.

netfilter's readers test the pointer and load it again under that lock. The MU300 kernel gets the stable queue's patch
(upstream/patches/6.18/0045), the Pro kernel the same edit from its apply_overlay.py: both are applied here to the two
functions as 6.18.70 has them, and must give the same text, once, also on a tree that has the fix already.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
PATCH = TOP / 'upstream/patches/6.18/0045-net-tun-tap-clear-socket-file-under-callback-lock.patch'
OVERLAY = TOP / 'platforms/ums9632/devices/u30pro/native/kernel/ums9632/apply_overlay.py'
SOURCE = {'tap': '''{
\tstruct tap_queue *q = file->private_data;

\tWRITE_ONCE(q->sock.file, NULL);
\ttap_put_queue(q);
\treturn 0;
}
''', 'tun': '''{
\tstruct tun_file *tfile = file->private_data;

\tWRITE_ONCE(tfile->socket.file, NULL);
\ttun_detach(tfile, true);

\treturn 0;
'''}
START = {'tap': 518, 'tun': 3540}


class TunRelease(unittest.TestCase):
    def tree(self, d):
        (d / 'drivers/net').mkdir(parents=True)
        for name, text in SOURCE.items():
            (d / f'drivers/net/{name}.c').write_text('\n' * (START[name] - 1) + text, newline='\n')

    def read(self, d):
        return {n: (d / f'drivers/net/{n}.c').read_text() for n in SOURCE}

    def overlay(self, d):
        """the Pro's own helper and its lines for these files"""
        text = OVERLAY.read_text(encoding='utf-8')
        code = re.search(r'(?ms)^def edit_once\(.*?\n(?=\S)', text)[0] + re.search(r"(?ms)^for n,sk,clear in .*?\n(?=\S)", text)[0]
        exec(code, {'TREE': d})

    @unittest.skipUnless(shutil.which('patch'), 'needs patch')
    def test_both_images_clear_it_under_the_lock(self):
        with tempfile.TemporaryDirectory() as t:
            a, b = Path(t) / 'mu300', Path(t) / 'pro'
            self.tree(a), self.tree(b)
            subprocess.run(['patch', '-p1', '--fuzz=0', '-s', '-i', str(PATCH)], cwd=a, check=True)
            self.overlay(b)
            got = self.read(a)
            self.assertEqual(got, self.read(b))
            for name, sk in (('tun', 'tfile->sk'), ('tap', 'q->sk')):
                self.assertRegex(got[name], rf'\twrite_lock_bh\(&{sk}\.sk_callback_lock\);\n\tWRITE_ONCE\([^\n]*, NULL\);\n\twrite_unlock_bh\(&{sk}\.sk_callback_lock\);\n')
            self.overlay(a)                     # a kernel that has it already
            self.assertEqual(got, self.read(a))


if __name__ == '__main__':
    unittest.main()
