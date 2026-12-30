"""Synthetic archive tests for the closed HFSX replay audit."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

if __package__:
    from . import nx769j_hfs_replay_audit as audit
    from . import test_nx769j_hfs_pending as fixtures
else:
    import nx769j_hfs_replay_audit as audit
    import test_nx769j_hfs_pending as fixtures

P = audit.PAGE
LOG = audit.pending.JOURNAL
PLAN = dict(start=LOG-P, end=2*P)
TOKEN = '0123456789abcdef'


def row(second, text):
    return f'[{second}.000001]: {text}\r\n{text}\r\n'.encode()


def data_boot(plan=None):
    lines = [f'NX769J HFSX JIB=25 journal=26 blocks=2048 sector=4096 dirty={int(bool(plan))}',
             'NX769J HFSX 16GiB admitted first=119807744 end=124002048 aligned=1',
             'NX769J HFSX LUN0 first=119807744 blocks=4194304 FUA=1']
    if plan:
        lines += [f"jnl: nxvar: replay_journal: from: {plan['start']} to: {plan['end']} (joffset 0x1a000)",
                  'jnl: nxvar: journal replay done.', 'hfs: Removed 3 orphaned / unlinked files and 2 directories ']
    lines += ['NX769J HFSX mounted dev=16777218 flags=0x14809000 journal=1',
              'NX769J HFSX statfs bsize=4096 blocks=4194304 free=3694567 avail=3694567',
              'NX769J HFSX Data path=/private/var stage=4 status=0']
    return b''.join(row(n+1,s) for n,s in enumerate(lines))


FAULT = data_boot() + b'panic(cpu 0 caller 0x1000): Interrupts held disabled timed out: 674 us >= 625 us\n'
PREEMPT = (b'panic(cpu 2 caller 0x1000): preemption disable timeout exceeded: '
           b'gross 7.91 ms, net 7.76 ms >= 6.250 ms (start: 2475068438, '
           b'\r\nNX769J EARLY panic\r\nend: 2475204598)\n')
TIMED = (b'panic(cpu 2 caller 0x1000): preemption disable timeout exceeded: '
         b'gross 7091 us, net 7076 us >= 6250 us nx_preempt=42,135860 '
         b'enter[1]=10,0,0 exit[2]=11,12,0,0,0,0,0,0 (start: 2475068438, end: 2475204598)\n')
BOOT = data_boot(PLAN)
STOP = (f'\r\nNX769J EDL READY {TOKEN}\r\nNX769J EDL STOPPING {TOKEN}\r\n'.encode() +
        row(20,'hfs: unmount initiated on NX769JData on device nxvar') +
        row(21,'vfs_unmountall(nonsystem) end') + row(22,'vfs_unmountall(system) end') +
        row(23,'NX769J GPU resident vote stopped level=1 restored=1 changes=1') +
        row(24,'NX769J GPU drain parked=1 result=1 issued=521 hardware=521 elapsed_ms=0') +
        row(25,'NX769J UFS FINAL fence=1 sync_ok=1 sync_error=0') +
        row(26,'NX769J UFS STOP state=0x1e5b drain=1 idle=1 transfer_error=0 sync_ok=1 sync_error=0 hw_error=0 persist_eligible=1') +
        f'NX769J EDL QUIESCED {TOKEN} 0000000000091e5b\r\nNX769J EDL REQUESTED\r\n'.encode())


class Timeline(unittest.TestCase):
    def test_echoed_success(self):
        result = audit.timeline(FAULT, BOOT, STOP, PLAN, 3694567)
        self.assertEqual(result['fault_us'], 674)
        self.assertEqual(result['removed_files_and_directories'], [3,2])
        self.assertEqual(result['shutdown']['gpu_jobs'],521)

    def test_preemption_clocks_and_legacy_marker(self):
        for line, legacy in ((PREEMPT, True), (TIMED, False)):
            incident = data_boot() + line
            result = audit.timeline(incident, BOOT, STOP, PLAN, 3694567)
            self.assertEqual(result['fault_kind'], 'preemption-disable')
            self.assertEqual((result['fault_cpu'], result['fault_caller']), (2, '0x1000'))
            self.assertEqual(result['fault_us'], 7076)
            detail = result['preemption']
            self.assertEqual(detail['sha256'], audit.sha(incident))
            self.assertEqual((detail['gross_us'], detail['net_us'], detail['gross_ticks']),
                             (7091, 7076, 136160))
            self.assertIs(detail['legacy'], legacy)
            if legacy:
                self.assertNotIn('tid', detail)
            else:
                self.assertEqual((detail['tid'], detail['enter'], detail['exit']), (42, ['10'], ['11', '12']))

    def test_invalid_preemption_or_ambiguous_fault(self):
        for damaged in (PREEMPT.replace(b'gross 7.91', b'gross 7.910'),
                        PREEMPT.replace(b'net 7.76', b'net 6.249'),
                        PREEMPT.replace(b'net 7.76', b'net 7.92'),
                        PREEMPT.replace(b'6.250', b'6.251'),
                        PREEMPT.replace(b'end: 2475204598', b'end: 2475068438'),
                        PREEMPT.replace(b'cpu 2', b'cpu 8'),
                        PREEMPT.replace(b'0x1000', b'0x0'),
                        PREEMPT.replace(b': preemption', b': other error\npreemption'),
                        PREEMPT.rstrip() + b' extra\n', PREEMPT[:-4], PREEMPT * 2,
                        PREEMPT + b'\r\nNX769J EARLY panic\r\n',
                        TIMED.replace(b'135860', b'125000'), TIMED.replace(b'exit[2]', b'exit[1]')):
            with self.subTest(damaged=damaged), self.assertRaises(ValueError):
                audit.timeline(data_boot() + damaged, BOOT, STOP, PLAN, 3694567)
        for raw in (PREEMPT + data_boot(), FAULT + PREEMPT, FAULT + b'panic(cpu 2',
                    FAULT + b'preemption disable timeout exceeded:'):
            with self.subTest(raw=raw[-96:]), self.assertRaises(ValueError):
                audit.timeline(raw, BOOT, STOP, PLAN, 3694567)

    def test_wrong_or_misattributed_panic(self):
        for corrupted in (data_boot(), FAULT.replace(b'674 us',b'100 us'), FAULT.replace(b'dirty=0',b'dirty=1'),
                          FAULT[FAULT.index(b'panic'):]+data_boot()):
            with self.assertRaises(ValueError):
                audit.timeline(corrupted, BOOT, STOP, PLAN, 3694567)

    def test_replay_order_scope_and_corruption(self):
        for a,b in ((b'from: 8384512',b'from: 8192'), (b'to: 8192',b'to: 512'), (b'dirty=1',b'dirty=0'),
                    (b'jnl: nxvar:',b'jnl: other:'), (b'[5.',b'[2.'), (b'[7.',b'[3.'), (b'FUA=1',b'FUA=0'),
                    (b'journal=1',b'journal=0'),(b'stage=4',b'stage=2'),(b'journal replay done.', b'echo')):
            with self.subTest(a=a), self.assertRaises(ValueError):
                audit.timeline(FAULT, BOOT.replace(a,b), STOP, PLAN, 3694567)
        for extra in (BOOT,b'FSK!',b'restarting journal replay',b'resetting end',b'panic(cpu 0',
                      b'NX769J EARLY panic', b'preemption disable timeout exceeded:'):
            with self.assertRaises(ValueError):
                audit.timeline(FAULT,BOOT+extra,STOP,PLAN,3694567)

    def test_shutdown_order_and_tokens(self):
        for a,b in ((b'hardware=521',b'hardware=520'), (b'restored=1',b'restored=0'),
                    (b'parked=1',b'parked=0'),(b'sync_error=0',b'sync_error=2'), (b'fence=1',b'fence=0'),
                    (b'[25.',b'[28.'), (b'QUIESCED 0',b'QUIESCED 1'), (b'91e5b',b'11e5b'),
                    (b'persist_eligible=1',b'persist_eligible=0'), (b'unmount initiated',b'unknown')):
            with self.subTest(a=a), self.assertRaises(ValueError):
                audit.timeline(FAULT,BOOT,STOP.replace(a,b),PLAN,3694567)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = value if isinstance(value,bytes) else json.dumps(value).encode()
    path.write_bytes(raw)
    return audit.sha(raw)


def transfer(path, lba, raw):
    n = len(raw)//P
    attrs = dict(SECTOR_SIZE_IN_BYTES=str(P),physical_partition_number='0',label='nxvar',
                 start_sector=str(lba),num_partition_sectors=str(n),filename='data.bin',sparse='false')
    request = ET.Element('data')
    ET.SubElement(request,'program',attrs)
    save(path/'request.xml',ET.tostring(request))
    trace = (ET.tostring(ET.Element('read',attrs)) + b'\n</data>ta>\n'
             b'<response value="ACK" rawmode="true" /></data>\n<response value="ACK" rawmode="false" /></data>\n')
    return dict(at=lba,sectors=n,sha256=save(path/'data.bin',raw),
                trace=save(path/'port_trace.txt',trace),writes=[])


def save_checkpoint(path, raw):
    cursor, rows = 0, []
    for offset,n in audit.usage.RANGES:
        receipt = transfer(path/str(offset),audit.pending.FIRST+offset,raw[cursor:cursor+n*P])
        rows.append(dict(lba=receipt['at'],sectors=n,sha256=receipt['sha256'],trace_sha256=receipt['trace']))
        cursor += n*P
    save(path/'reads.json',dict(lun=0,bytes=len(raw),reads=rows,writes=[],sha256=audit.sha(raw)))


class Provenance(unittest.TestCase):
    def test_reused_build_must_match_kernel_and_storage(self):
        bound = dict(image_source='r370-clean', kernel='kernel')
        link = dict(kernel='kernel', mode=audit.VOLUME, shadow=False, hfs_blocks=audit.pending.BLOCKS,
                    archives={'ufs/libShengUfs.a': 'archive'}, sheng_ufs_revision='revision')
        ufs = dict(kernel_sha256='kernel', sheng_ufs_revision='revision',
                   sheng_ufs_archive_sha256='archive', device_access=False)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for update, linked, storage in ((bound, link, ufs),
                    (dict(bound, image_source='r369-other'), link, ufs),
                    (bound, dict(link, shadow=True), ufs),
                    (bound, dict(link, kernel='other'), ufs),
                    (bound, link, dict(ufs, sheng_ufs_archive_sha256='other')),
                    (bound, link, dict(ufs, sheng_ufs_revision='other')),
                    (bound, link, dict(ufs, device_access=True))):
                save(root/'logs/update.json', update)
                save(root/'logs/link.json', linked)
                save(root/'logs/ufs-linked.json', storage)
                if (update, linked, storage) == (bound, link, ufs):
                    audit.reused_build(root, bound)
                else:
                    with self.assertRaises(ValueError):
                        audit.reused_build(root, bound)

    def setUp(self):
        plan = dict(checkpoint_sha256='new', journal_sha256='journal', start=100, end=50)
        instance = dict(ident='session2', arrival=120, attach='usb')
        old = dict(first=dict(time_ns=1,volume='old'), binding='fault', identity='session1',
                   bound=dict(arrival=100,target='pair',gpt='gpt'),install=dict(readback='raw'))
        bound = dict(previous='pair',gpt='gpt',arrival=120,preimage_pin='pin',
                     native_replay_required=True,previous_receipt='fault')
        new = dict(first=dict(time_ns=2,volume='new'),bound=bound,identity='session2',
                   install=dict(edl='usb',backup='raw'))
        volume = dict(blocks=audit.pending.BLOCKS,clean=False,dirty=True,sector=P,
                      sha256='new',journal='journal',preimages='pin',native_replay_required=True,
                      resized=False,first=100,end=50)
        self.args = old,new,plan,instance,'pin',volume

    def test_same_session_only(self):
        audit.chain(*self.args)
        old,new,plan,instance,pin,volume = self.args
        for bad in (dict(arrival=121), dict(arrival=100), dict(ident='session1'),dict(attach='different')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                audit.chain(old,new,plan,dict(instance,**bad),pin,volume)

    def test_reject_wrong_checkpoint_and_previous_receipt(self):
        old,new,plan,instance,pin,volume = self.args
        for key, val in [('clean',True),('dirty',False),('resized',True),('first',50),('preimages','stale')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.chain(old,new,plan,instance,pin,dict(volume,**{key:val}))
        del new['bound']['previous_receipt']
        with self.assertRaises(ValueError):
            audit.chain(*self.args)

    def test_seal_requires_all_entries_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'seal'
            line = b'a'*64 + b'  /archive/handset-cdc/cdc.raw\n'
            expected = {'handset-cdc/cdc.raw':'a'*64}
            save(path,line)
            audit.seals(path,expected)
            for invalid in (line*2,line.replace(b'cdc.raw',b'other.raw'),line.replace(b'a',b'b',1)):
                save(path,invalid)
                with self.assertRaises(ValueError):
                    audit.seals(path,expected)


class Reads(unittest.TestCase):
    def test_post_stop_has_only_the_seven_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save(root/'configure/port_trace.txt', b'<configure MemoryName="ufs" />\n<response value="ACK" />\n')
            paths = {root / name for name in ('head', 'tail', 'manifest')}
            paths.update(root/'metadata'/str(n) for n, _ in audit.usage.RANGES)
            for path in paths:
                transfer(path, 99, bytes(P))
            audit.transfer_inventory(root, paths)
            for extra in ('attach/request.xml', 'metadata/data.bin', 'metadata/0/extra/port_trace.txt'):
                file = root/extra
                save(file, b'extra')
                with self.assertRaisesRegex(ValueError, 'Unexpected transfer'):
                    audit.transfer_inventory(root, paths)
                file.unlink()
            (root/'metadata/0/extra').rmdir()
            (root/'head/request.xml').unlink()
            with self.assertRaisesRegex(ValueError, 'Missing preservation'):
                audit.transfer_inventory(root, paths)
            save(root/'configure/port_trace.txt', b'<configure MemoryName="ufs" />\n<response value="NAK" />\n')
            with self.assertRaisesRegex(ValueError, 'configuration trace'):
                audit.transfer_inventory(root, paths)

    def test_automatic_return_is_not_a_shutdown_receipt(self):
        failure = dict(orderly_attempted=False, orderly_receipt=False, reason='boot fault')
        raw = b'NX769J EARLY panic\r\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            capture = root/'handset-cdc'
            capture.mkdir()
            (root/'capture.log').write_bytes(
                b'No forced reset. Keep the physical generation for inspection. boot fault\n')
            self.assertTrue(audit.direct_return(capture, failure, raw, False))
            for record, data, replay in ((failure, raw, True), (failure, b'', False),
                    (failure, raw+b'NX769J EDL REQUESTED', False),
                    (dict(failure, orderly_attempted=True), raw, False)):
                with self.assertRaises(ValueError):
                    audit.direct_return(capture, record, data, replay)
            (capture/'shutdown.raw').touch()
            with self.assertRaises(ValueError):
                audit.direct_return(capture, failure, raw, False)
            (capture/'edl.log').write_bytes(b'COM10 05c6:9008 appeared at USB 1-3\n')
            with self.assertRaises(ValueError):
                audit.direct_return(capture, failure, raw, False)

    def test_read_and_ack_both_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            r = transfer(path,99,bytes(P))
            self.assertEqual(audit.transfer(path,99,1,r['sha256'],r['trace']),bytes(P))
            trace = (path/'port_trace.txt').read_bytes()
            for bad in (trace.replace(b'<read ',b'<program '), trace.replace(b'ACK',b'NAK'), trace*2):
                with self.assertRaises(ValueError):
                    audit.transfer(path,99,1,r['sha256'],save(path/'port_trace.txt',bad))

    def test_no_duplicate_or_existing_ranges(self):
        for pages in ([1],[25],[26],[2050],[4858],[4194303],[4096,4096]):
            reads = [dict(offset=n,lba=n+audit.pending.FIRST,sectors=1) for n in pages]
            plan = dict(reads=reads,journal_sha256='j',checkpoint_sha256='c',preimage_bytes=len(pages)*P,
                        target_pages=len(pages),preimage_pages=len(pages),covered_pages=[])
            pre = dict(plan=audit.sha(audit.pending.render(plan)),arrival=2,checkpoint='c',journal='j',
                       read_bytes=len(pages)*P,target_pages=len(pages),covered=[],writes=[],
                       reads=[dict(x,folder=f"{i:02d}-{x['offset']}",sha256='a',trace='b') for i,x in enumerate(reads)])
            with patch.object(audit,'transfer'),patch.object(audit,'doc',return_value=pre['reads'][0]):
                with self.subTest(pages=pages), self.assertRaisesRegex(ValueError,'already preserved'):
                    audit.originals(Path('/unused'),plan,dict(arrival=2),pre)


@unittest.skipUnless(fixtures.CXX,'C++17 required')
class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = audit.admission_checker()
        cls.checker = compiler.__enter__()
        cls.addClassCleanup(compiler.__exit__,None,None,None)

    def example(self, *, wrapped=True):
        cp,log = fixtures.media(fixtures.record((3000,b'p'*P),seq=99),start=LOG-P if wrapped else P)
        cp = bytearray(cp)
        struct.pack_into('>I',cp,1028,0x2000)
        cp = bytes(cp)
        return cp, log[P:], audit.pending.analyze(cp,log,self.checker)

    def test_wrapped_and_linear(self):
        for wrapped in (False,True):
            cp,tail,plan = self.example(wrapped=wrapped)
            got = audit.journal_plan(cp,tail,self.checker,audit.pending.render(plan))
            self.assertEqual(got['start']>got['end'],wrapped)
            self.assertEqual(got['committed_bytes'],2*P)
            with self.assertRaises(ValueError):
                audit.journal_plan(cp,tail,self.checker,audit.pending.render(dict(plan,unchecked=1)))

    def test_altered_image_and_journal(self):
        cp,tail,plan = self.example()
        corrupt = bytearray(cp)
        corrupt[1024] ^= 1
        for blob, log in ((bytes(corrupt),tail), (cp,tail[:-1]), (cp,b'!'+tail[1:])):
            with self.assertRaises(ValueError):
                audit.journal_plan(blob,log,self.checker,audit.pending.render(plan))

    def test_preservation_capsule(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            d = root/'panic-preserve'
            cp,tail,plan = self.example()
            pin = save(root/'logs/pending-plan.json',audit.pending.render(plan))
            save(d/'configure/port_trace.txt',b'<configure MemoryName="ufs" />\n<response value="ACK" />\n')
            save(d/'instance.json',dict(arrival=2))
            save(d/'checkpoint.bin',cp)
            save_checkpoint(d/'metadata',cp)
            for name,lba,data in [('head',1,bytes(2*P)),('tail',124002299,bytes(5*P)),
                                  ('manifest',115613440,bytes(P)),('log-rest',audit.pending.FIRST+27,tail)]:
                save(d/name/'receipt.json',transfer(d/name,lba,data))
            save(d/'capture.json',dict(attrs='0x2000',checkpoint=audit.sha(cp),data_bytes=len(cp)+len(tail),
                 start=plan['start'],end=plan['end'],free=plan['free'],journal=plan['journal_sha256'],
                 remaining=audit.sha(tail),reset=False,sector=P,sequence=99,size=LOG,writes=[]))
            folder = d/'preimages/00-3000'
            tr = transfer(folder,audit.pending.FIRST+3000,bytes(P))
            row = dict(plan['reads'][0],folder=folder.name,sha256=tr['sha256'],trace=tr['trace'])
            save(folder/'read.json',row)
            pre = dict(arrival=2,plan=pin,checkpoint=audit.sha(cp),covered=[],target_pages=1,
                       journal=plan['journal_sha256'],read_bytes=P,reads=[row],writes=[])
            save(d/'preimages.json',pre)
            with patch.object(audit,'GPT_PAIR',audit.sha(bytes(7*P))),patch.object(audit,'MANIFEST',audit.sha(bytes(P))):
                self.assertEqual(audit.preservation(root,self.checker)[0],plan)
                save(d/'preimages.json',dict(pre,writes=[{}]))
                with self.assertRaisesRegex(ValueError,'preservation'):
                    audit.preservation(root,self.checker)
                save(d/'preimages.json',pre)
                save(folder/'data.bin',b'x'*P)
                with self.assertRaisesRegex(ValueError,'digest'):
                    audit.preservation(root,self.checker)


if __name__ == '__main__':
    unittest.main()
