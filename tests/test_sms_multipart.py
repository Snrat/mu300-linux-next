"""Real shell/PDU importer regression; never sends AT or accesses a real pool.

Every test runs under bash and, as on the device, under BusyBox ash with BusyBox's awk, sed, grep and sort."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from helpers import requires

TOP=Path(__file__).resolve().parents[1]
SMS=TOP/'rootfs/overlay/opt/mu300/bin/mu300-sms'
PDU=TOP/'rootfs/overlay/opt/mu300/lib/sms-pdu.awk'
BASH='C:/Program Files/Git/bin/bash.exe' if os.name=='nt' else '/bin/bash'


def pdu(text, ref=42, part=1, total=2, wide=False, stamp='62017021436500', smsc='00'):
    header=('060804'+f'{ref:04X}' if wide else '050003'+f'{ref:02X}')+f'{total:02X}{part:02X}'
    payload=header+text.encode('utf-16-be').hex().upper()
    return smsc+'44048121430008'+stamp+f'{len(payload)//2:02X}'+payload


def pdu7(text, part, tables='', smsc='00', ref=42, total=2):
    """A part in the GSM 7-bit alphabet, text as septet values, with the header elements TABLES (hex) of its own."""
    header=bytes.fromhex(f'0003{ref:02X}{total:02X}{part:02X}'+tables)
    header=bytes([len(header)])+header
    septets=[0]*((len(header)*8+6)//7)+list(text)
    packed=sum(v<<(7*n) for n,v in enumerate(septets)).to_bytes((len(septets)*7+7)//8,'little')
    return smsc+'44048121430000'+'62017021436500'+f'{len(septets):02X}'+(header+packed[len(header):]).hex().upper()


def md5(text):
    return hashlib.md5(text.encode()).hexdigest()


def old_group(pool, *parts, scts='2026-10-07 12:34:56+00:00', epoch='1791376496', source='stored-live', ref=42, total=2,
              wide=False, lang='0:0'):
    """A group as every version up to fusion-1.3.6 saved it: PARTS are (number, text, pdu) in the order they came. Its
    name stands for the sender, the reference and the scheme width:dcs:pid:language tables:service centre."""
    first=parts[0][2];smsc=first[:2*(int(first[:2],16)+1)]
    dcs=int(first[len(smsc)+12:len(smsc)+14],16)
    scheme=f'{16 if wide else 8}:{dcs}:0:{lang}:{smsc}'
    group=pool/'multipart'/(md5(f'1234|{ref}|{total}|{scheme}')+'.'+md5(first))
    group.mkdir(parents=True)
    (group/'epoch').write_text(epoch+'\n')
    for number,text,raw in parts:
        (group/str(number)).write_text(f'fingerprint: {md5(raw)}\nscts: {scts}\nsource: {source}\npdu: {raw}\n\n{text}\n',
                                       encoding='utf-8',newline='\n')
    return group


@requires('linux', why='mu300-sms reads /proc/uptime and decodes PDUs with BusyBox or GNU awk')
class Multipart(unittest.TestCase):
    SHELL=[BASH]

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.pool=self.root/'pool'
        self.env=dict(os.environ,MU300_SMS_POOL=self.pool.as_posix(),MU300_SMS_PDU_AWK=PDU.as_posix(),LC_ALL='C')

    def command(self,*args):
        return subprocess.run([*self.SHELL,'-c','sync() { :; }; script="$1"; shift; . "$script"','isolated-test',SMS.as_posix(),*args],env=self.env,capture_output=True,text=True,encoding='utf-8',timeout=15)

    def receive(self,text,ref=42,part=1,total=2,wide=False,stamp='62017021436500',source='direct',smsc='00'):
        self.receive_raw(pdu(text,ref,part,total,wide,stamp,smsc),source)

    def receive_raw(self,raw_pdu,source='direct'):
        raw=self.root/'input.pdu';raw.write_text(raw_pdu+'\n',newline='\n')
        result=self.command('import-pdu',raw.as_posix(),source)
        self.assertEqual(result.returncode,0,result.stderr+result.stdout)
        return result

    def messages(self):
        return sorted((self.pool/'msg').glob('[0-9]*'))

    def body(self,file):
        with file.open(encoding='utf-8',newline='') as f:return f.read().split('\n\n',1)[1].rstrip('\n')

    def bodies(self):
        return [self.body(f) for f in self.messages()]

    def pending(self):
        """What lies in the pending groups, per group: {part number: text}."""
        return sorted(({int(f.name):self.body(f) for f in sorted(g.iterdir()) if f.name.isdigit()}
                       for g in (self.pool/'multipart').iterdir()),key=str)

    def test_reverse_order_complete_only(self):
        self.receive('后半',part=2)
        self.assertEqual(self.messages(),[])
        self.assertEqual((self.pool/'next_id').read_text().strip(),'0')
        self.receive('前半',part=1)
        self.assertEqual([self.body(f) for f in self.messages()],['前半后半'])
        self.assertEqual(list((self.pool/'multipart').iterdir()),[])

    def test_stored_live_parts_via_different_smscs(self):
        # Two messages from one sender in the same second, routed via two SMSCs (kanoqwq/u30pro_openwrt#28).
        a, b = '03911111', '03912222'
        self.receive('A2', ref=1, part=2, smsc=b, source='stored-live')
        self.receive('B1', ref=2, part=1, smsc=b, source='stored-live')
        self.assertEqual(self.messages(), [])
        self.receive('A1', ref=1, part=1, smsc=a, source='stored-live')
        self.receive('B2', ref=2, part=2, smsc=a, source='stored-live')
        self.receive('A2', ref=1, part=2, smsc=b, source='stored-live')
        self.assertEqual([self.body(f) for f in self.messages()], ['A1A2', 'B1B2'])
        for message in self.messages():
            self.assertIn('source: stored-live\n', message.read_text())
        self.assertEqual(list((self.pool/'multipart').iterdir()), [])

    def test_service_centre_decides_between_messages_with_one_reference(self):
        # one sender, one reference, one minute: only the service centre says which part 2 is whose
        a, b = '03911111', '03912222'
        self.receive('A1', smsc=a);self.receive('B1', smsc=b)
        self.receive('B2', part=2, smsc=b);self.receive('A2', part=2, smsc=a)
        self.assertEqual(self.bodies(), ['B1B2', 'A1A2'])
        # a third centre, which neither message has used, decides nothing: nothing is guessed
        self.receive('C1', ref=7, smsc=a);self.receive('D1', ref=7, smsc=b)
        raw=self.root/'input.pdu';raw.write_text(pdu('?2', ref=7, part=2, smsc='03913333')+'\n', newline='\n')
        result=self.command('import-pdu', raw.as_posix())
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn('safely assemble', result.stderr)
        self.assertEqual(self.pending(), [{1:'C1'}, {1:'D1'}])

    def test_part_repeated_through_another_service_centre(self):
        a, b = '03911111', '03912222'
        self.receive('A1', smsc=a);self.receive('A1', smsc=b)
        self.assertEqual(self.pending(), [{1:'A1'}])
        self.receive('A2', part=2, smsc=a)
        self.assertEqual(self.bodies(), ['A1A2'])
        # the finished message is known too, and stays deleted once the user deleted it
        self.receive('A2', part=2, smsc=b);self.receive('A1', smsc=b)
        self.assertEqual((self.bodies(), self.pending()), (['A1A2'], []))
        result=self.command('delete', '000001');self.assertEqual(result.returncode, 0, result.stderr)
        self.receive('A1', smsc=b);self.receive('A2', part=2, smsc=b)
        self.assertEqual((self.bodies(), self.pending()), ([], []))

    def test_language_table_in_one_part_only(self):
        # the first part names the Turkish table (septet 12 is a g with breve there), the second needs none
        self.receive_raw(pdu7(b'g'+bytes([12])+b'un ', 1, tables='250101'))
        self.receive_raw(pdu7(b'plain', 2))
        self.assertEqual(self.bodies(), ['gğun plain'])
        self.assertEqual(self.pending(), [])

    def test_control_characters_do_not_cut_the_text(self):
        for n, (one, two) in enumerate([('a\x01b', 'c'), ('a\x1fb', 'c'), ('\x1fa\x1f', '\x1f'), ('x\x01', '\x01y\x1f')]):
            self.receive(one, ref=n);self.receive(two, ref=n, part=2)
            self.assertEqual(self.bodies()[-1], one+two)
            single=one+'!'+str(n)+two
            ud=single.encode('utf-16-be').hex().upper()
            self.receive_raw('0004048121430008'+'62017021436500'+f'{len(ud)//2:02X}'+ud)
            self.assertEqual(self.bodies()[-1], single)
        self.assertEqual((len(self.messages()), self.pending()), (8, []))

    def test_half_saved_by_an_older_version_is_completed_and_new(self):
        a, b = '03911111', '03912222'
        for ref, smsc in ((1, a), (2, b)):   # through the same service centre and through another one
            old_group(self.pool, (1, 'A1', pdu('A1', ref=ref, smsc=a)), ref=ref)
            self.receive('A2', ref=ref, part=2, smsc=smsc, source='stored-live')
        self.assertEqual(self.bodies(), ['A1A2', 'A1A2'])
        for message in self.messages():
            self.assertIn('source: stored-live\n', message.read_text())
        self.assertEqual(self.pending(), [])

    def test_split_by_an_older_version_is_recovered_once(self):
        a, b = '03911111', '03912222'
        parts=[(n, t, pdu(t, part=n, total=3, smsc=c)) for n, t, c in ((1, '一', a), (2, '二', b), (3, '三', a))]
        def split():
            old_group(self.pool, parts[2], parts[0], total=3)
            old_group(self.pool, parts[1], total=3, epoch='1791376497')
        split()
        # half of another message, whose other half never came
        old_group(self.pool, (2, 'half', pdu('half', ref=9, part=2, smsc=b)), ref=9)
        result=self.receive_raw('00040481214300006201702143650005E8329BFD06', 'stored-live')
        self.assertIn('recovered multipart SMS: 000001', result.stdout)
        self.assertEqual(self.bodies(), ['一二三', 'hello'])
        record=self.messages()[0].read_text(encoding='utf-8')
        for line in ('source: recovered', 'status: unread', 'scts: 2026-10-07 12:34:56+00:00', 'multipart_total: 3'):
            self.assertIn(line+'\n', record)
        for _, _, raw in parts:
            self.assertIn(md5(raw), record)
        self.assertEqual(self.pending(), [{2:'half'}])
        # stopped before the old groups were removed: they are recognised, and there is no second message
        split()
        self.receive('X', ref=8)
        self.assertEqual(self.bodies(), ['一二三', 'hello'])
        self.assertEqual(self.pending(), [{1:'X'}, {2:'half'}])

    def test_older_groups_are_sorted_in_whole_and_by_age(self):
        a, b = '03911111', '03912222'
        def part(text, n, smsc, **kw):return (n, text, pdu(text, part=n, smsc=smsc, **kw))
        # one reference used twice within minutes, every message split: the older pair belongs together
        late=dict(stamp='62017021836500')
        old_group(self.pool, part('B2', 2, b, **late), epoch='1791376736', scts='2026-10-07 12:38:56+00:00')
        old_group(self.pool, part('B1', 1, a, **late), epoch='1791376736', scts='2026-10-07 12:38:56+00:00')
        old_group(self.pool, part('A1', 1, a))
        old_group(self.pool, part('A2', 2, b))
        # parts 2 and 3 belong together, and part 3 clashes with the other group's: they are not divided
        old_group(self.pool, part('X1', 1, a, ref=5, total=3), part('X3', 3, a, ref=5, total=3), ref=5, total=3)
        old_group(self.pool, part('Y2', 2, b, ref=5, total=3), part('Y3', 3, b, ref=5, total=3), ref=5, total=3)
        self.receive('other', ref=99)
        self.assertEqual(self.bodies(), ['A1A2', 'B1B2'])
        self.assertEqual(self.pending(), [{1:'X1', 3:'X3'}, {1:'other'}, {2:'Y2', 3:'Y3'}])
        self.receive('X2', ref=5, part=2, total=3, smsc=a)
        self.assertEqual(self.bodies()[-1], 'X1X2X3')

    def test_older_groups_that_fit_several_messages_stay_apart(self):
        # C2 came through a centre neither first part used: it is not given to one of them by guess
        old_group(self.pool, (1, 'A1', pdu('A1', smsc='03911111')))
        old_group(self.pool, (1, 'B1', pdu('B1', smsc='03912222')))
        old_group(self.pool, (2, 'C2', pdu('C2', part=2, smsc='03913333')), epoch='1791376500')
        for _ in range(2):
            self.receive('other', ref=99)
            self.assertEqual(self.bodies(), [])
            self.assertEqual(self.pending(), [{1:'A1'}, {1:'B1'}, {1:'other'}, {2:'C2'}])
        self.receive('B2', part=2, smsc='03912222', source='stored-live')
        self.assertEqual(self.bodies(), ['B1B2'])

    def test_older_text_cut_at_a_control_character_is_whole_again(self):
        # the old importer ended the text at U+0001 and named the group after the rest of it
        old_group(self.pool, (1, 'a', pdu('a\x01b')), lang='cut')
        old_group(self.pool, (2, 'c', pdu('c', part=2)))
        self.receive('other', ref=99)
        self.assertEqual(self.bodies(), ['a\x01bc'])

    def test_damaged_older_group_is_left_alone(self):
        group=old_group(self.pool, (1, 'A1', pdu('A1')))
        (group/'1').write_text('fingerprint: x\npdu: 00zz\n')
        old_group(self.pool, (1, 'B1', pdu('B1', ref=3)), ref=3)
        for n in range(2):
            result=self.receive_raw(pdu('B2', ref=3, part=2), 'stored-live')
            self.assertEqual(result.stderr, '')
        self.assertEqual(self.bodies(), ['B1B2'])
        self.assertTrue((group/'1').exists())
        self.assertEqual(sorted(f.name for f in (self.pool/'multipart').iterdir()), [group.name])

    def test_part_file_emptied_by_a_power_cut_is_saved_again(self):
        # the SIM still has the part, whichever of the two had opened the group and whichever comes first now
        for ref, opener, again in ((1, 1, (1, 2)), (2, 1, (2, 1)), (3, 2, (1, 2)), (4, 2, (2, 1))):
            texts={1:f'{ref}A', 2:f'{ref}B'}
            self.receive(texts[opener], ref=ref, part=opener, source='stored-live')
            next((self.pool/'multipart').glob(f'*/{opener}')).write_text('')
            for part in again:
                self.receive(texts[part], ref=ref, part=part, source='stored-live')
            self.assertEqual(self.bodies()[-1], f'{ref}A{ref}B')
            self.assertIn('source: stored-live\n', self.messages()[-1].read_text())
            self.assertEqual((len(self.messages()), self.pending()), (ref, []))

    def test_power_cut_while_an_older_group_is_sorted_in(self):
        # the old group is still there, the file moved out of the working directory is empty
        old_group(self.pool, (1, 'A1', pdu('A1')))
        self.receive('other', ref=99)
        moved=next(g for g in (self.pool/'multipart').glob('2-*/1') if self.body(g) == 'A1')
        moved.write_text('')
        old_group(self.pool, (1, 'A1', pdu('A1')))
        self.receive('A2', part=2)
        self.assertEqual(self.bodies(), ['A1A2'])
        # an older version left the empty file itself: its other part is kept, the SIM brings this one again
        group=old_group(self.pool, (1, 'B1', pdu('B1', ref=3)), (2, 'B2', pdu('B2', ref=3, part=2)), ref=3)
        (group/'1').write_text('')
        self.receive('B1', ref=3)
        self.assertEqual(self.bodies(), ['A1A2', 'B1B2'])
        self.assertEqual(self.pending(), [{1:'other'}])

    def test_working_directory_of_another_process_is_not_touched(self):
        dead=subprocess.Popen(['true']);dead.wait()
        for pid in (os.getpid(), dead.pid):
            (self.pool/f'multipart/.taken.{pid}').mkdir(parents=True)
        old_group(self.pool, (1, 'A1', pdu('A1')))
        self.receive('A2', part=2)
        self.assertEqual(self.bodies(), ['A1A2'])
        self.assertEqual([g.name for g in (self.pool/'multipart').iterdir()], [f'.taken.{os.getpid()}'])

    def test_many_older_groups_and_a_full_inbox_take_seconds(self):
        # every saved part is looked up in the inbox: one search each, not one per message
        message=(self.pool/'msg');message.mkdir(parents=True)
        for n in range(1, 301):
            (message/f'{n:06d}').write_text(f'id: {n:06d}\nfingerprint: {md5(str(n))}\n\ntext {n}\n')
        (self.pool/'next_id').write_text('300\n')
        for ref in range(1, 6):
            for part, smsc in ((1, '03911111'), (2, '03912222')):
                old_group(self.pool, (part, f'{ref}.{part} ', pdu(f'{ref}.{part} ', ref=ref, part=part, smsc=smsc)), ref=ref)
        calls=self.root/'calls'
        script='sync() { :; }; hdr() { echo x >> "$CALLS"; sed -n "1,/^$/s/^$2: //p" "$1" 2>/dev/null | head -1; }; '
        source=SMS.read_text(encoding='utf-8').replace('\nhdr() {', '\nold_hdr() {', 1)
        copy=self.root/'mu300-sms';copy.write_text(source, encoding='utf-8', newline='\n')
        raw=self.root/'input.pdu';raw.write_text(pdu('other', ref=99)+'\n', newline='\n')
        result=subprocess.run([*self.SHELL, '-c', script+'script="$1"; shift; . "$script"', 'counted', copy.as_posix(), 'import-pdu', raw.as_posix()],
                              env=dict(self.env, CALLS=calls.as_posix()), capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.messages()), 305)
        self.assertLess(len(calls.read_text().split()), 600)   # 6000 and more when every message is read

    def test_interleaved_three_messages_same_sender_same_second(self):
        for text,ref,part in [('B2',2,2),('A3',1,3),('C1',3,1),('A1',1,1),('B1',2,1),('C3',3,3),('A2',1,2),('B3',2,3),('C2',3,2)]:
            self.receive(text,ref,part,3)
        self.assertEqual(sorted(self.body(f) for f in self.messages()),['A1A2A3','B1B2B3','C1C2C3'])

    def test_duplicate_pending_and_completed(self):
        self.receive('B',part=2);self.receive('B',part=2)
        self.receive('A',part=1);self.receive('A',part=1);self.receive('B',part=2)
        self.assertEqual(len(self.messages()),1)
        self.assertEqual(self.body(self.messages()[0]),'AB')

    def test_reference_widths_do_not_collide(self):
        self.receive('eight1');self.receive('sixteen2',part=2,wide=True)
        self.receive('eight2',part=2);self.receive('sixteen1',wide=True)
        self.assertEqual(sorted(self.body(f) for f in self.messages()),['eight1eight2','sixteen1sixteen2'])

    def test_timestamps_can_differ_and_cross_minute(self):
        self.receive('B',part=2,stamp='62017022530000')
        self.receive('A',part=1,stamp='62017022439500')
        self.assertEqual([self.body(f) for f in self.messages()],['AB'])

    def test_reference_reused_on_another_day(self):
        self.receive('old1',stamp='62017021436500')
        self.receive('new2',part=2,stamp='62018021436500')
        self.receive('old2',part=2,stamp='62017021436500')
        self.receive('new1',stamp='62018021436500')
        self.assertEqual(sorted(self.body(f) for f in self.messages()),['new1new2','old1old2'])

    def test_missing_part_never_visible_or_forwardable(self):
        self.receive('one',part=1,total=3);self.receive('three',part=3,total=3)
        self.assertEqual(self.messages(),[])
        self.assertEqual((self.pool/'next_id').read_text().strip(),'0')

    def test_archive_and_direct_parts_do_not_forward_history(self):
        self.receive('A',source='sim');self.receive('B',part=2)
        self.assertIn('source: sim\n',self.messages()[0].read_text())

    def test_stored_live_multipart_and_mixed_history(self):
        # Arrival order must not promote any historical part to a live event.
        for first, second, expected in [('stored-live','stored-live','stored-live'),
                                        ('direct','stored-live','stored-live'),
                                        ('sim','stored-live','sim'),
                                        ('stored-live','sim','sim')]:
            ref=50+len(self.messages())
            self.receive('head',ref=ref,source=first)
            self.receive('tail',ref=ref,part=2,source=second)
            self.assertIn('source: '+expected+'\n',self.messages()[-1].read_text())

    def test_deleted_message_retry_does_not_resurrect(self):
        self.receive('A');self.receive('B',part=2)
        result=self.command('delete','000001');self.assertEqual(result.returncode,0,result.stderr)
        self.receive('B',part=2);self.receive('A')
        self.assertEqual(self.messages(),[])

    def test_legacy_sync_no_timestamp_heuristic(self):
        source=SMS.read_text()
        block=source[source.index('cmd_sync() {'):source.index('sms_timestamp() {')]
        self.assertNotIn('key = $3 "|" $4',block)

    def test_ambiguous_reference_collision_keeps_original(self):
        self.receive('first A');self.receive('first B')
        raw=self.root/'input.pdu';raw.write_text(pdu('ambiguous tail',part=2)+'\n',newline='\n')
        result=self.command('import-pdu',raw.as_posix())
        self.assertEqual(result.returncode,3)   # archive-sim: keep the slot, go on with the others
        self.assertIn('safely assemble',result.stderr)
        self.assertTrue(raw.is_file())
        self.assertEqual(self.messages(),[])
        self.assertFalse((self.pool/'.lock').exists())

    def test_restart_resumes_missing_part(self):
        # Every receive is a new process; persistent state alone must suffice.
        self.receive('tail',part=2)
        self.assertIn('pdu:',next((self.pool/'multipart').glob('*/2')).read_text())
        # versions up to fusion-1.3.6 look for <key>.*: after going back to one, this group is none of theirs
        self.assertRegex(next((self.pool/'multipart').iterdir()).name,r'^2-[0-9a-f]{32}\.[0-9a-f]{32}$')
        self.receive('head',part=1)
        self.assertEqual([self.body(f) for f in self.messages()],['headtail'])

    def test_single_part_unchanged(self):
        raw=self.root/'input.pdu';raw.write_text('00040481214300006201702143650005E8329BFD06\n',newline='\n')
        for _ in range(2):
            result=self.command('import-pdu',raw.as_posix())
            self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual([self.body(f) for f in self.messages()],['hello'])


@requires('linux','busybox',why='runs the importer as the device does, under BusyBox ash with BusyBox tools')
class MultipartAsh(Multipart):
    SHELL=['busybox','sh']

    def setUp(self):
        super().setUp()
        tools=self.root/'tools';tools.mkdir()
        for name in ('awk','sed','grep','sort','cut','tr','head','md5sum'):
            tool=tools/name;tool.write_text(f'#!/bin/sh\nexec {shutil.which("busybox")} {name} "$@"\n');tool.chmod(0o755)
        self.env['PATH']=f'{tools}:{os.environ["PATH"]}'


if __name__=='__main__':unittest.main()
