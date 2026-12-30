"""Two simulated LUNs and the real R315 controller policy. No USB access."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import runpy
import struct
import sys
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import nx769j_hfs_growth_pair as pair

edl, g = pair.edl, pair.g
MOCKS = runpy.run_path(str(Path(__file__).with_name('test_nx769j_hfs_growth_edl.py')))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if type(data) is bytes else pair._bytes(data))


class Paired(unittest.TestCase):
    use = MOCKS['EDL'].use

    def setUp(self):
        MOCKS['EDL'].setUp(self)
        self.use(patch.object(edl.vendor, 'require_exact_edl', side_effect=AssertionError('USB access')))
        self.use(patch.object(pair, 'EXTENTS', {k: (lba, 6 if k == 'PrimaryGPT' else 2)
                                                for k, (lba, _) in pair.EXTENTS.items()}))
        self.use(patch.object(pair, '_gpt', side_effect=lambda blob: self.assertEqual(blob, b'G'*(6*g.PAGE))))
        self.previous, self.candidate = self.work.parent/'old', self.work.parent/'new'
        self.old = self.images(self.previous, True)
        self.target = self.images(self.candidate, False)
        self.live = self.old.copy()
        self.loop = self.bus.loop()
        self.loop['run_tool'] = self.run_tool
        self.ops = []
        self.fail = None
        self.info = pair.inspect_pair(self.previous, self.candidate)

    def images(self, root, old, *, system_mount=True, final_fence=True):
        mode = 'shadow' if old else 'persistent-16g'
        cmd = ('nx-hfs=1 nx-owner-disk=1 nx-hfs-hi=0x145e1624 nx-hfs-lo=0x85db3cbd '
               'data-persist=0 sheng-data-persist=0 nx769j-ufs-ro=1')
        if not old:
            cmd += ' nx-hfs-16=1'
        kernel = (b'NX769J HFSX shadow base=read-only physical_writes=disabled' if old else
                  b'NX769J HFSX 16GiB admitted NX769J HFSX LUN0 first= journal writer')
        if not old and system_mount:
            kernel += b'\0NX769J SystemOS system mount=1\n\0'
        if not old and final_fence:
            kernel += b'NX769J UFS FINAL fence=1 sync_ok=%u sync_error=%u\n\0'
        payload = kernel + cmd.encode() + b'\0'
        images = {'boot_a': bytes([1 if old else 2])*(2*g.PAGE),
                  'vendor_boot_a': bytes(g.PAGE)+payload.ljust(g.PAGE, b'\0')}
        folder = root/'candidate'
        for name, data in images.items():
            save(folder/pair.FILES[name], data)
        hashes = {k: g.sha(v) for k, v in images.items()}
        loader = dict(target='ios-27.0.1-24A446', device='NX769J', payload_source='vendor_boot_a', sha256=g.sha(b'loader'),
                      binding_sha256='binding', qemu_test=False, diagnostic=False)
        inputs = dict(target=loader['target'], command=cmd, hfs_mode=mode, app_namespace='alias',
                      binding='binding', kernel=dict(sha256=g.sha(kernel)), members=dict(kernel=g.sha(kernel)))
        manifest = dict(device_write=False, runtime_qualified=False, carrier='vendor_boot_a',
                        inputs=inputs, loader=loader, output_sha256=hashes['boot_a'],
                        vendor_boot_a=dict(output_sha256=hashes['vendor_boot_a']),
                        loader_sha256=g.sha(b'loader'), xnup_sha256=g.sha(payload))
        save(folder/'manifest.json', manifest)
        save(folder/'kernel.macho', kernel)
        save(folder/'loader.efi', b'loader')
        save(folder/'NX769J.XNUP', payload)
        if old:
            images.update(PrimaryGPT=b'G'*(6*g.PAGE), recovery_a=b'R'*(2*g.PAGE))
            handset = root/'handset'
            prior = dict(verified=True, reset=False, partition_write=list(pair.ORDER), candidate=hashes,
                         readback=dict(hashes, recovery_a=g.sha(images['recovery_a'])),
                         backup=dict(recovery_a=g.sha(images['recovery_a'])),
                         edl=dict(mode='sahara-upload', device='COM10', location='1-2.2', ufs_ack=True,
                                  uploaded_programmer_sha256=edl.vendor.PROGRAMMER_SHA256))
            prior['gpt-before'] = prior['gpt-after'] = g.sha(images['PrimaryGPT'])
            save(handset/'install-record.json', prior)
            for name, data in images.items():
                save(handset/('gpt-after' if name == 'PrimaryGPT' else 'readback')/pair.FILES[name], data)
        else:
            host = dict(host_only=True, device_write=False, hardware_qualified=False, storage=mode,
                        images=hashes, kernel=g.sha(kernel), qemu_entry_samples=64, rejections=12)
            save(root/'preflight.log', pair._bytes(host)+b'\n'+pair.PASS.encode())
            save(root/'qemu-data/result.json', dict(device_write=False, runtime_qualified=False,
                 cases=[dict(name='cpu-contract', passed=True),
                        dict(name='native-xnu', passed=True, kernel_sha256=g.sha(kernel))]))
            save(root/'logs/link.json',dict(mode=mode, shadow=False, hfs_blocks=4194304, kernel=g.sha(kernel)))
            save(root/'logs/ufs-linked.json', dict(
                kernel_sha256=g.sha(kernel), device_access=False,
                scope='linked instructions with simulated SCSI', scsi_boundary='issue-await',
                write_fua=True, rejected=8,
                boundaries=[dict(gib=4, writes=[[120856319, 32], [120856351, 1]]),
                            dict(gib=8, writes=[[121904895, 32], [121904927, 1]]),
                            dict(gib=12, writes=[[122953471, 32], [122953503, 1]]),
                            dict(gib=16, writes=[[124002047, 1]])],
                shutdown=dict(healthy='0x1e5b', doorbell='0x228b', fatal='0x2f8b',
                              pending='0x228b', write_failure='0x2ebb'),
                final_stop=dict(no_writes='0xe0b', already_synced='0x1e5b', unsynced='0x1e5b',
                                late_write='0x1e5b', failed_write='0x2e3b', fatal='0x2f9b',
                                outstanding='0x229b', doorbell='0x229b')))
            save(root/'logs/source.sha', ''.join(g.sha(b'source')+'  '+s+'\n' for s in sorted(pair.SOURCES)).encode())
            for name in pair.SOURCES:
                save(root/'logs/linked-source'/name, b'source')
        return images

    def run_tool(self, kit, port, folder, exe, args, ack, timeout, xml, create):
        attrs = dict(xml[0].attrib)
        read = args[1] == '--convertprogram2read'
        if attrs['physical_partition_number'] == '0':
            key = int(attrs['start_sector']), int(attrs['num_partition_sectors'])
            if not read:
                self.assertTrue((self.work/'pair/installed').is_file())
                self.ops.append(('data', key))
                if self.fail == 'before-primary' and key == self.parts[-2]:
                    self.live['boot_a'] = self.old['boot_a']
            return self.bus.run(kit, port, folder, exe, args, ack, timeout, xml, create)
        name = attrs['label']
        self.assertEqual(attrs['physical_partition_number'], '4')
        self.assertEqual((int(attrs['start_sector']), int(attrs['num_partition_sectors'])), pair.EXTENTS[name])
        self.assertEqual((exe, args[0], timeout, create), ('fh_loader.exe', '--skip_config', 180, False))
        self.assertTrue((self.work/'firehose-in-flight').is_file())
        self.assertEqual(len(xml), 1)
        self.assertEqual(attrs['filename'], 'image.img')
        self.ops.append(('read' if read else 'write', name))
        ET.ElementTree(xml).write(folder/'request.xml')
        f = folder/'image.img'
        if read:
            self.assertFalse(f.exists())
            f.write_bytes(self.live[name])
        else:
            self.assertIn(name, pair.ORDER)
            if not (self.work/'pair/installed').exists():
                self.assertTrue((self.work/'ledger/000-grow').is_file())
                self.assertFalse((self.work/'ledger/000-intent').exists())
                self.assertEqual([key for is_read,key in self.bus.operations
                                  if is_read and key in self.parts], self.parts)
            self.assertEqual(args[1], '--search_path='+str(folder))
            blob = f.read_bytes()
            self.assertIn(blob, (self.old[name], self.target[name]))
            if self.fail == ('timeout', name):
                raise TimeoutError('raw timeout')
            if self.fail == ('reconnect', name):
                self.bus.cm.arrival += 1
            self.live[name] = blob if self.fail != ('torn', name) else blob[:73]+self.live[name][73:]
            if self.fail == 'second-write-disturbs-first' and name == 'boot_a':
                self.live['vendor_boot_a'] = self.old['vendor_boot_a']
            if self.fail == ('wrong-lun', name):
                attrs['physical_partition_number'] = '0'
        trace = (ET.tostring(ET.Element('read' if read else 'program', attrs)) +
                 b'\n<response value="ACK" rawmode="true" /></data>\n'
                 b'<response value="ACK" rawmode="false" /></data>\n')
        (folder/'port_trace.txt').write_bytes(trace)

    def session(self, resume=False, binding=None):
        link = edl._Link(self.work, self.loop, self.work, self.bus.probe, self.rows, resume=resume,
                         binding=binding or self.info['binding'])
        return pair._Pair(edl.Session(link, self.source), self.candidate, self.info, resume)

    def test_authentication_and_no_automatic_io(self):
        def attempt(a, b, binding):
            return pair.open_pair(self.source, self.source, self.work, self.previous, self.candidate,
                                  authorized=a, pair_authorized=b, binding=binding)
        with patch.object(edl, '_bound_session', side_effect=AssertionError('attachment')):
            for a, b in [(False, True), (True, False), (1, True), (True, 'yes')]:
                with self.assertRaisesRegex(ValueError, 'authorization'), attempt(a,b,self.info['binding']):
                    self.fail()
            with self.assertRaisesRegex(ValueError, 'approved pairing'), attempt(True,True,'0'*64):
                self.fail()
        @contextmanager
        def simulated(plan, rollback, work, *, binding, authorized, resume):
            self.assertTrue(authorized and binding == self.info['binding'] and not resume)
            yield self.session()._data
        with patch.object(edl, '_bound_session', simulated), patch.object(pair, '_verify_rollback'):
            with attempt(True,True,self.info['binding']) as p:
                self.assertFalse(self.ops or self.bus.operations)
                for op in (p.grow,p.reverse,p.seal,p.restore_pair,p.recover):
                    with self.assertRaisesRegex(ValueError, 'phase'):
                        op()
                self.assertFalse(self.ops)
        self.assertEqual(self.bus.uploads, 1)

    def production(self):
        return pair.inspect_pair(self.previous, self.candidate, production=True)

    def open(self, *, resume=False):
        return pair.open_pair(self.source, self.source, self.work, self.previous, self.candidate,
                              authorized=True, pair_authorized=True, binding=self.info['binding'], resume=resume)

    def test_old_images_remain_inspectable_but_cannot_start_growth(self):
        self.assertEqual(self.production(), self.info)
        for missing, reason in [('system_mount', 'SystemOS'), ('final_fence', 'final UFS fence')]:
            with self.subTest(missing=missing):
                self.images(self.candidate, False, **{missing: False})
                self.info = pair.inspect_pair(self.previous, self.candidate)
                with self.assertRaisesRegex(ValueError, reason):
                    self.production()
                with patch.object(pair, '_verify_rollback', side_effect=AssertionError('too late')), \
                        patch.object(edl, '_bound_session', side_effect=AssertionError('attachment')), \
                        self.assertRaisesRegex(ValueError, reason), self.open():
                    self.fail()
        self.assertFalse(self.bus.uploads or self.ops)

    def test_production_requires_same_kernel_and_all_final_stop_cases(self):
        path = self.candidate/'logs/ufs-linked.json'
        proof = pair._read(path)
        variants = [dict(proof, kernel_sha256=self.info['previous_kernel']),
                    dict(proof, final_stop=None), dict(proof, device_access=0),
                    dict(proof, write_fua=1), dict(proof, rejected=7),
                    dict(proof, scsi_boundary='unknown'), dict(proof, scope='hardware'),
                    dict(proof, boundaries=proof['boundaries'][:-1]),
                    dict(proof, shutdown=dict(proof['shutdown'], pending='0x1e5b'))]
        for field in proof['final_stop']:
            incomplete = proof['final_stop'].copy()
            del incomplete[field]
            variants.append(dict(proof, final_stop=incomplete))
            variants.append(dict(proof, final_stop=dict(proof['final_stop'], **{field: '0x0'})))
        for i, bad in enumerate(variants):
            with self.subTest(i=i), self.assertRaisesRegex(ValueError, 'linked UFS'):
                save(path, bad)
                self.production()
        save(path, b'{"final_stop":null,'+pair._bytes(proof)[1:])
        with self.assertRaisesRegex(ValueError, 'duplicate linked UFS'):
            self.production()
        save(path, dict(proof, scsi_boundary='combined'))
        self.assertEqual(self.production(), self.info)
        path.unlink()
        self.assertEqual(pair.inspect_pair(self.previous, self.candidate), self.info)
        with patch.object(edl, '_bound_session', side_effect=AssertionError('attachment')), \
                self.assertRaisesRegex(ValueError, 'missing linked UFS'), self.open():
            self.fail()
        self.assertFalse(self.bus.uploads or self.ops)

    def test_proof_changes_during_preflight_stop_before_either_lun_write(self):
        path = self.candidate/'logs/ufs-linked.json'
        p = self.session()
        p.prepare_pair()
        journal = g.journal

        def changed(ledger, phase, index):
            journal(ledger, phase, index)
            if phase == 'grow':
                save(path, dict(pair._read(path), kernel_sha256=self.info['previous_kernel']))

        with patch.object(g, 'journal', changed), self.assertRaisesRegex(ValueError, 'linked UFS kernel'):
            p.grow()
        self.assertFalse(self.bus.writes or any(op == 'write' for op, _ in self.ops))
        self.assertFalse(list((self.work/'pair').glob('install*')))

    def test_kernel_bytes_changed_after_pair_review(self):
        p = self.session()
        p.prepare_pair()
        path = self.candidate/'candidate/kernel.macho'
        save(path, path.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError, 'physical kernel changed'):
            p.grow()
        self.assertFalse(self.bus.writes or any(op == 'write' for op, _ in self.ops))

    def test_resume_without_proof_can_reverse_but_cannot_seal(self):
        p = self.session()
        p.prepare_pair()
        p.grow()
        (self.candidate/'logs/ufs-linked.json').unlink()

        @contextmanager
        def resumed(plan, rollback, work, *, binding, authorized, resume):
            self.assertTrue(resume and authorized and binding == self.info['binding'])
            yield self.session(True)._data

        with patch.object(edl, '_bound_session', resumed), patch.object(pair, '_verify_rollback'):
            with self.open(resume=True) as blocked, self.assertRaisesRegex(ValueError, 'missing linked UFS'):
                blocked.seal()
            self.assertFalse((self.work/'ledger/000-mounted').exists())
            with self.open(resume=True) as recovery:
                recovery.reverse()
                recovery.restore_pair()
        self.assertEqual(self.live, self.old)
        self.assertEqual(self.bus.media, self.original)
        self.assertEqual(self.bus.uploads, 1)

    def test_efi_only_still_requires_two_vendor_copies(self):
        handset = self.previous/'handset'
        record = handset/'install-record.json'
        info = json.loads(record.read_bytes())
        info['partition_write'] = ['boot_a']
        save(record,info)
        with self.assertRaisesRegex(ValueError,'unproven inherited vendor'):
            pair.inspect_pair(self.previous,self.candidate)
        info['unchanged'] = ['vendor_boot_a']
        info['backup']['vendor_boot_a'] = info['candidate']['vendor_boot_a']
        save(record,info)
        path = handset/'backup/vendor_boot.img'
        save(path,self.old['vendor_boot_a'])
        self.assertEqual(pair.inspect_pair(self.previous,self.candidate),self.info)
        for location in (path,handset/'readback/vendor_boot.img'):
            save(location,self.target['vendor_boot_a'])
            with self.assertRaises(ValueError):
                pair.inspect_pair(self.previous,self.candidate)
            save(location,self.old['vendor_boot_a'])
        for wrong in ([], ['boot_b'], ['vendor_boot_a'], list(pair.ORDER)):
            save(record,dict(info,partition_write=wrong))
            with self.assertRaises(ValueError):
                pair.inspect_pair(self.previous,self.candidate)

    def test_round_trip(self):
        p = self.session()
        p.prepare_pair()
        self.assertFalse(self.bus.operations or any(op=='write' for op,_ in self.ops))
        self.assertEqual(self.live, self.old)
        for part in self.old:
            self.assertEqual((self.work/'pair/backup'/pair.FILES[part]).read_bytes(), self.old[part])
        self.assertEqual(p.grow()['verified_extents'], len(self.parts))
        self.assertEqual(self.live, dict(self.old, **self.target))
        self.assertEqual([row for row in self.ops if row[0]=='write'],
                         [('write', 'vendor_boot_a'), ('write', 'boot_a')])
        with self.assertRaisesRegex(ValueError, 'phase'):
            p.restore_pair()
        p.reverse()
        self.assertEqual(self.bus.media, self.original)
        p.restore_pair()
        self.assertEqual(self.live, self.old)
        self.assertEqual(self.bus.uploads, 1)
        changes = [v for op,v in self.ops if op!='read']
        self.assertEqual(changes, [*pair.ORDER, *self.parts, *self.parts, *pair.ORDER])
        with self.assertRaisesRegex(ValueError,'phase'):
            p.seal()

    def test_seal_and_no_generic_resume(self):
        p = self.session()
        p.prepare_pair()
        p.grow()
        with self.assertRaisesRegex(ValueError, 'different EDL'):
            edl._Link(self.work,self.loop,self.work,self.bus.probe,self.rows,resume=True)
        with self.assertRaisesRegex(ValueError, 'different EDL'):
            self.session(True,'f'*64)
        resumed = self.session(True)
        resumed.seal()
        self.assertTrue((self.work/'ledger/000-mounted').is_file())
        with self.assertRaises(ValueError):
            resumed.reverse()
        with self.assertRaises(ValueError):
            self.session(True)
        self.assertEqual(self.bus.uploads, 1)

    def test_interrupted_data_first(self):
        p = self.session()
        p.prepare_pair()
        self.bus.failure = ('torn', self.parts[1])
        with self.assertRaisesRegex(ValueError, 'readback'):
            p.grow()
        self.bus.failure = None
        # An interrupted write predating the new proof remains recoverable.
        (self.candidate/'logs/ufs-linked.json').unlink()
        with self.assertRaisesRegex(ValueError,'phase'):
            p.restore_pair()
        q = self.session(True)
        q.recover()
        self.assertEqual(self.bus.media, self.original)
        q.restore_pair()
        self.assertEqual(self.live, self.old)
        self.assertEqual(self.bus.uploads, 1)

    def test_reverse_interruption(self):
        p = self.session()
        p.prepare_pair()
        p.grow()
        self.bus.failure = ('torn', self.parts[1])
        with self.assertRaisesRegex(ValueError, 'readback'):
            p.reverse()
        self.bus.failure = None
        resumed = self.session(True)
        resumed.recover()
        self.assertEqual(self.bus.media, self.original)
        resumed.restore_pair()
        self.assertEqual(self.live, self.old)
        self.assertEqual(self.bus.uploads, 1)

    def test_absent_rollback_receipt_blocks_old_pair(self):
        p = self.session()
        p.prepare_pair()
        p.grow()
        p.reverse()
        (self.work/'ledger/004-rolled-back').write_bytes(b'partial')
        with self.assertRaisesRegex(ValueError, 'rollback evidence'):
            p.restore_pair()
        self.assertEqual(self.live, dict(self.old, **self.target))

    def test_changed_data_header_blocks_boot_writes(self):
        self.bus.media[self.parts[-1]] = b'Z'*g.PAGE
        p = self.session()
        p.prepare_pair()
        with self.assertRaisesRegex(ValueError, 'changed source extent'):
            p.grow()
        self.assertFalse(self.bus.writes or any(op=='write' for op,_ in self.ops))

    def make_92_rows(self):
        # Preserve the production ordering and row count. Use a single
        # synthetic page per extent so no personal data is needed.
        self.parts = [(g.FIRST+i, 1) for i in range(1,91)] + [(g.END-1,1),(g.FIRST,1)]
        self.rows = []
        before, after = bytearray(), bytearray()
        for i, key in enumerate(self.parts):
            a, b = bytes([i])*g.PAGE, bytes([100+i])*g.PAGE
            self.rows.append(dict(lba=key[0], sectors=1, offset=len(before), old=g.sha(a), new=g.sha(b)))
            self.bus.media[key] = a
            before.extend(a)
            after.extend(b)
        (self.source/'before.bin').write_bytes(before)
        (self.source/'after.bin').write_bytes(after)
        self.use(patch.object(g, 'EXPECTED_ROWS', (92,g.sha(pair._bytes(self.rows)))))

    def test_one_preimage_scan_for_92_rows(self):
        self.make_92_rows()
        p = self.session()
        p.prepare_pair()
        self.assertFalse(self.bus.operations)
        self.assertEqual(p.grow()['verified_extents'], 92)
        self.assertEqual(self.bus.writes, self.parts)
        self.assertEqual([key for read,key in self.bus.operations if read and key in self.parts],
                         self.parts+self.parts)  # One preimage and one readback.
        self.assertEqual(self.bus.uploads, 1)

    def test_every_source_mismatch_stops_both_luns(self):
        self.make_92_rows()
        # Use the real ledger and ordering with in-memory reads for this
        # 4278-extent fault matrix. The positive case also tests the XML path.
        for bad, broken in enumerate(self.parts):
            with self.subTest(bad=bad):
                self.work = self.work.parent/f'delta-{bad:03}'
                self.work.mkdir()
                p = self.session()
                seen = []
                def read(phase, at, count, data=None):
                    self.assertIsNone(data, 'unexpected Data write')
                    key = at,count
                    if key in self.parts:
                        self.assertEqual(phase, 'source')
                        seen.append(key)
                    return bytes([255])*g.PAGE if key == broken else self.bus.media[key]
                def backup(part, old, *, write=False, save=False):
                    self.assertTrue(old and save and not write, 'unexpected LUN4 handoff')
                    (self.work/'pair/backup'/pair.FILES[part]).write_bytes(self.old[part])
                with patch.object(p,'_exchange',backup), patch.object(p._link,'transfer',read):
                    p.prepare_pair()
                    with self.assertRaisesRegex(ValueError, f'changed source extent {bad}$'):
                        p.grow()
                self.assertEqual(seen, self.parts[:bad+1])
                self.assertFalse((self.work/'ledger/000-grow').exists())
                self.assertFalse(list((self.work/'pair').glob('install*')))
        self.assertFalse(self.bus.writes or self.ops)

    def test_boot_recheck_after_second_write(self):
        p = self.session()
        p.prepare_pair()
        self.fail = 'second-write-disturbs-first'
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            p.grow()
        self.assertFalse(self.bus.writes)
        self.assertFalse((self.work/'ledger/000-intent').exists())
        self.assertFalse((self.work/'pair/installed').exists())

    def test_handoff_rejects_changed_session_or_premature_intent(self):
        original = g.journal
        for failure in ('arrival','intent','binding','payload'):
            with self.subTest(failure=failure):
                self.work = self.work.parent/('handoff-'+failure)
                self.work.mkdir()
                self.bus.operations.clear()
                p = self.session()
                p.prepare_pair()
                def change(ledger, phase, index):
                    original(ledger,phase,index)
                    if phase == 'grow':
                        if failure == 'arrival':
                            self.bus.cm.arrival += 1
                        elif failure == 'intent':
                            original(ledger,'intent',0)
                        elif failure == 'binding':
                            (ledger/'session').write_bytes(b'f'*64)
                        else:
                            with (self.source/'after.bin').open('r+b') as stream:
                                stream.write(b'Z')
                with patch.object(g,'journal',change), self.assertRaises(ValueError):
                    p.grow()
                self.assertFalse(self.bus.writes or any(op=='write' for op,_ in self.ops))
                self.assertEqual(self.live, self.old)
                self.assertFalse(list((self.work/'pair').glob('install*')))

    def test_existing_pair_changes_after_backup(self):
        p = self.session()
        p.prepare_pair()
        self.live['boot_a'] = self.target['boot_a']
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            p.grow()
        self.assertFalse(self.bus.writes or any(op=='write' for op,_ in self.ops))

    def test_interruption_after_install_before_data(self):
        p = self.session()
        p.prepare_pair()
        original = g.journal
        def stop(ledger, phase, index):
            if phase == 'intent' and index == 0:
                raise OSError('before first intent')
            original(ledger,phase,index)
        with patch.object(g, 'journal', stop), self.assertRaisesRegex(OSError, 'before first intent'):
            p.grow()
        self.assertFalse(self.bus.writes)
        self.assertTrue((self.work/'pair/installed').is_file())
        q = self.session(True)
        self.assertEqual(q.recover(), [])
        q.restore_pair()
        self.assertFalse(self.bus.writes)
        self.assertEqual(self.live, self.old)
        self.assertEqual(self.bus.uploads, 1)

    def test_unconfirmed_data_write_prevents_all_recovery_io(self):
        p = self.session()
        p.prepare_pair()
        self.bus.failure = ('raw-timeout', self.parts[0])
        with self.assertRaises(OSError):
            p.grow()
        prior = list(self.ops)
        with self.assertRaisesRegex(ValueError, 'raw mode'):
            self.session(True)
        self.assertEqual(prior, self.ops)
        self.assertEqual(self.bus.uploads, 1)

    def test_changed_boot_identity_requires_new_binding(self):
        changed = b'B'*(2*g.PAGE)
        saved = self.previous/'handset/install-record.json'
        manifest = self.previous/'candidate/manifest.json'
        ticket, data = pair._read(saved), pair._read(manifest)
        data['output_sha256'] = ticket['candidate']['boot_a'] = ticket['readback']['boot_a'] = g.sha(changed)
        save(saved, ticket)
        save(manifest, data)
        save(self.previous/'candidate/boot.img', changed)
        save(self.previous/'handset/readback/boot.img', changed)
        self.assertNotEqual(pair.inspect_pair(self.previous,self.candidate)['binding'], self.info['binding'])
        with self.assertRaisesRegex(ValueError, 'approved pairing'):
            with pair.open_pair(None,None,None,self.previous,self.candidate,binding=self.info['binding'],
                                authorized=True,pair_authorized=True):
                self.fail()
        self.assertFalse(self.bus.uploads)

    def test_pair_change_prevents_primary(self):
        p = self.session()
        p.prepare_pair()
        self.fail = 'before-primary'
        with self.assertRaisesRegex(ValueError,'digest mismatch'):
            p.grow()
        self.assertEqual(self.bus.writes, self.parts[:-1])
        self.assertTrue((self.work/'firehose-in-flight').exists())
        with self.assertRaisesRegex(ValueError,'raw mode'):
            self.session(True)

    def test_pair_change_prevents_seal(self):
        p = self.session()
        p.prepare_pair()
        p.grow()
        self.live['recovery_a'] = bytes(2*g.PAGE)
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            p.seal()
        self.assertFalse((self.work/'ledger/000-mounted').exists())

    def test_backup_corruption_stops_data(self):
        p = self.session()
        p.prepare_pair()
        (self.work/'pair/backup/boot.img').write_bytes(bytes(2*g.PAGE))
        with self.assertRaisesRegex(ValueError,'digest mismatch'):
            p.grow()
        self.assertFalse(self.bus.writes)

    def test_foreign_current_pair_or_gpt(self):
        for name in self.old:
            with self.subTest(name=name):
                self.work = self.work.parent/('wrong-'+name)
                self.work.mkdir()
                self.live = self.old.copy()
                self.live[name] = bytes(len(self.old[name]))
                with self.assertRaisesRegex(ValueError,'digest mismatch'):
                    self.session().prepare_pair()
                self.assertFalse(self.bus.writes or any(op=='write' for op,_ in self.ops))

    def test_pair_interruptions_stop_all_writes(self):
        for mode in ('timeout','torn','wrong-lun','reconnect'):
            with self.subTest(mode=mode):
                self.work = self.work.parent/mode
                self.work.mkdir()
                self.live = self.old.copy()
                self.ops = []
                self.bus.operations.clear()
                self.fail = (mode, 'boot_a')
                p = self.session()
                p.prepare_pair()
                with self.assertRaises((ValueError,TimeoutError)):
                    p.grow()
                prior = list(self.ops)
                for op in (p.grow,p.reverse,p.seal,p.restore_pair,p.recover,p.prepare_pair):
                    with self.assertRaisesRegex(ValueError,'phase'):
                        op()
                self.assertFalse(self.bus.writes)
                self.assertTrue((self.work/'firehose-in-flight').exists())
                self.assertEqual(prior, self.ops)

    def test_target_changed_before_first_write(self):
        p = self.session()
        p.prepare_pair()
        (self.candidate/'candidate/boot.img').write_bytes(bytes(2*g.PAGE))
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            p.grow()
        self.assertFalse(self.bus.writes or any(op=='write' for op,_ in self.ops))

    def test_scope(self):
        p = self.session()
        for name in ('boot_b','recovery_a','PrimaryGPT','vendor_boot_a','boot_a','nxvar'):
            with self.assertRaises(ValueError):
                p._exchange(name,False,write=True)
        self.assertFalse(self.ops or self.bus.operations)

    def test_missing_or_changed_host_evidence(self):
        for root, name in [(self.previous, 'handset/install-record.json'),
                           (self.previous, 'handset/readback/recovery.img'),
                           (self.candidate,'preflight.log'), (self.candidate, 'qemu-data/result.json'),
                           (self.candidate,'logs/linked-source/package/storage/Nx769jHfsWindow.h')]:
            f = root/name
            data = f.read_bytes()
            f.write_bytes(b'{}')
            with self.assertRaises((KeyError,ValueError)):
                pair.inspect_pair(self.previous,self.candidate)
            f.write_bytes(data)
        self.assertFalse(self.bus.uploads)

    def test_local_rollback_content(self):
        root = self.work/'local'
        rows = [dict(index=i,sha256=g.sha(bytes([i])*g.PAGE),sectors=1) for i in range(32)]
        for row in rows:
            label = 'scan' if row['index']<16 else 'backup'
            save(root/f"{label}-{row['index']:02d}"/'data.bin',bytes([row['index']])*g.PAGE)
        report = dict(writes=[],passes=[rows[:16],rows[:16],rows[16:]])
        save(root/'survey.json',report)
        with patch.object(g,'SURVEY',g.sha(pair._bytes(report))):
            pair._verify_rollback(root)
            save(root/'backup-30/data.bin',bytes(g.PAGE))
            with self.assertRaisesRegex(ValueError,'digest mismatch'):
                pair._verify_rollback(root)


class Layout(unittest.TestCase):
    def test_gpt4_fixed_bounds_and_slot(self):
        def block(shift=0, active=True):
            buf = bytearray(6*g.PAGE)
            flags = sum(1<<i for i in (48,49,52,53))
            for i,name in enumerate((*pair.ORDER,'recovery_a')):
                first,n = pair.EXTENTS[name]
                if name=='vendor_boot_a':
                    first += shift
                struct.pack_into('<16s16xQQQ72s',buf,8192+i*128,b'partition',first,first+n-1,
                                 flags if name=='boot_a' and active else 0,name.encode('utf-16le'))
            struct.pack_into('<8sIIIIQQQQ16xQIII',buf,4096,b'EFI PART',0x10000,92,0,0,
                             1,400000,6,399999,2,32,128,zlib.crc32(buf[8192:12288]))
            struct.pack_into('<I',buf,4112,zlib.crc32(buf[4096:4188]))
            return bytes(buf)
        pair._gpt(block())
        for blob in (block(shift=1),block(active=False),bytes(6*g.PAGE)):
            with self.assertRaises(ValueError):
                pair._gpt(blob)

    @unittest.skipUnless(os.getenv('NX769J_PAIR_PREVIOUS') and os.getenv('NX769J_PAIR_TARGET'),
                         'optional archived handset and host receipts')
    def test_saved_receipts(self):
        with patch.object(edl.vendor,'require_exact_edl',side_effect=AssertionError('USB access')):
            e = pair.inspect_pair(Path(os.environ['NX769J_PAIR_PREVIOUS']),Path(os.environ['NX769J_PAIR_TARGET']))
            self.assertNotEqual(e['target'],e['previous'])
            self.assertEqual(len(e['binding']),64)


if __name__ == '__main__':
    unittest.main()
