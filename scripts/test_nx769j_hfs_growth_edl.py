"""Exercise the LUN0 callbacks and recovery journal without USB or vendor tools."""
from dataclasses import replace
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import nx769j_hfs_growth_edl as edl

g = edl.growth
tables = runpy.run_path(str(Path(__file__).with_name('test_nx769j_owner_snapshot.py')))['tables']


class PnP:
    """Windows CM calls with a fixed USB instance and synthetic FILETIME."""
    names = 'USB\\VID_05C6&PID_9008\\TEST\0\0'
    arrival = 12345
    kind = 16

    def CM_Get_Device_ID_List_SizeW(self, size, name, flags):
        assert name.value == 'USB' and flags == 0x101
        size._obj.value = len(self.names)
        return 0

    def CM_Get_Device_ID_ListW(self, name, buf, size, flags):
        buf[:] = self.names
        return 0

    def CM_Locate_DevNodeW(self, node, instance, flags):
        assert instance.value == self.names.split('\0')[0]
        node._obj.value = 47
        return 0

    def CM_Get_DevNode_PropertyW(self, node, prop, kind, arrival, size, flags):
        assert node.value == 47 and prop.raw[16:20] == b'f\0\0\0' and size._obj.value == 8
        kind._obj.value = self.kind
        arrival._obj.value = self.arrival
        return 0


class MockBus:
    def __init__(self):
        self.cm = PnP()
        self.port = edl.vendor.EdlIdentity('COM10', 0x5c6, 0x9008, '1-2.2', 'fixture')
        self.uploads = 0
        self.operations = []
        self.writes = []
        self.failure = None
        self.mode = 'sahara-upload'
        self.media = dict(zip((edl.PRIMARY, edl.disk.BACKUP), map(bytes, tables())))
        self.media[edl.MANIFEST] = b'M'*g.PAGE
        self.media.update({guard: bytes(g.PAGE) for guard in edl.GUARDS})
        # Use only the pure XML encoder from the board workflow.
        self.encode = edl.vendor.load_workflow()['build_transfer_xml']

    def loop(self):
        return dict(attach_and_configure=self.attach, run_tool=self.run,
                    build_transfer_xml=self.encode, ACK=b'All Finished Successfully')

    def probe(self):
        return self.port, edl._arrival(self.cm)

    def attach(self, kit, port, prog, root):
        self.uploads += 1
        (root/'attach').mkdir()
        (root/'configure').mkdir()
        (root/'attach/session.log').write_bytes(b'Successfully uploaded all images\nSahara protocol completed\n')
        (root/'configure/port_trace.txt').write_bytes(
            b'<response value="ACK" MemoryName="UFS" />\nGot the ACK for the <configure>\n')
        return dict(mode=self.mode, device=port.device, location=port.location, ufs_ack=True,
                    uploaded_programmer_sha256=edl.vendor.PROGRAMMER_SHA256)

    def run(self, kit, port, folder, exe, args, ack, timeout, xml, create):
        assert not create and port == self.port and timeout == 180 and exe == 'fh_loader.exe'
        assert ack == b'All Finished Successfully' and args[0] == '--skip_config'
        assert len(xml) == 1 and xml[0].tag == 'program'
        attrs = dict(xml[0].attrib)
        assert attrs['physical_partition_number'] == '0' and attrs['SECTOR_SIZE_IN_BYTES'] == '4096'
        assert attrs['filename'] == 'data.bin' and attrs['sparse'] == 'false'
        path = folder/'data.bin'
        key = int(attrs['start_sector']), int(attrs['num_partition_sectors'])
        read = args[1] == '--convertprogram2read'
        self.operations.append((read, key))
        ET.ElementTree(xml).write(folder/'request.xml')
        if read:
            assert not path.exists() and key in self.media
            blob = self.media[key]
            if self.failure == ('short', key):
                blob = blob[:-1]
            path.write_bytes(blob)
        else:
            assert args[1] == '--search_path='+str(folder)
            assert key not in (edl.PRIMARY, edl.disk.BACKUP, edl.MANIFEST, *edl.GUARDS)
            assert g.FIRST <= key[0] < g.END and key[0]+key[1] <= g.END
            self.writes.append(key)
            blob = path.read_bytes()
            assert len(blob) == key[1]*g.PAGE
            if self.failure == ('raw-timeout', key):
                raise OSError('interrupted before final ACK')
            if self.failure == ('torn', key):
                self.media[key] = blob[:117] + self.media[key][117:]
            else:
                self.media[key] = blob
            if self.failure == ('guard-changed', key):
                self.media[edl.GUARDS[-1]] = b'G'*g.PAGE
            if self.failure == ('reconnect', key):
                self.cm.arrival += 1
            if self.failure == ('corrupt', key):
                self.media[key] = b'X'+blob[1:]
        verb = 'read' if read else 'program'
        if self.failure == ('wrong-lun', key):
            attrs['physical_partition_number'] = '4'
        response = b'<response value="ACK" rawmode="false" /></data>\n'
        if self.failure == ('nak', key):
            response = response.replace(b'ACK', b'NAK')
        if self.failure == ('extra', key):
            response += b'<power value="reset" />\n'
        trace = (b'<data>\n'+ET.tostring(ET.Element(verb, attrs)) +
                 (b'\n</data>ta>\n' if read else b'\n</data>\n') +
                 b'<response value="ACK" rawmode="true" /></data>\n'+response)
        (folder/'port_trace.txt').write_bytes(trace)


class EDL(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source = root/'plan'
        self.work = root/'work'
        self.source.mkdir()
        self.work.mkdir()
        self.bus = MockBus()
        self.parts = [(g.FIRST+1, 2), (edl.disk.FIRST, 1), (g.END-1, 1), (g.FIRST, 1)]
        self.rows = []
        old, new = bytearray(), bytearray()
        for i, (lba, count) in enumerate(self.parts):
            a, b = bytes([i])*(count*g.PAGE), bytes([i+32])*(count*g.PAGE)
            self.rows.append(dict(lba=lba, sectors=count, offset=len(old), old=g.sha(a), new=g.sha(b)))
            self.bus.media[lba, count] = a
            old.extend(a)
            new.extend(b)
        self.original = self.bus.media.copy()
        (self.source/'before.bin').write_bytes(old)
        (self.source/'after.bin').write_bytes(new)
        digest = g.sha(json.dumps(self.rows, sort_keys=True, separators=(',', ':')).encode())
        self.use(patch.object(g, 'EXPECTED_ROWS', (len(self.rows), digest)))
        self.use(patch.object(edl.survey, 'GPT', g.sha(self.bus.media[edl.PRIMARY] +
                                                      self.bus.media[edl.disk.BACKUP])))
        self.use(patch.object(edl.survey.hfs, 'MANIFEST', g.sha(self.bus.media[edl.MANIFEST])))
        self.use(patch.object(edl.vendor, 'resolve_programmer', return_value=(root/'mock', None)))

    def use(self, mocked):
        mocked.start()
        self.addCleanup(mocked.stop)

    def session(self, resume=False):
        link = edl._Link(self.work, self.bus.loop(), self.work, self.bus.probe, self.rows, resume=resume)
        return edl.Session(link, self.source)

    def test_default_never_discovers_a_device(self):
        with patch.object(edl.vendor, 'require_exact_edl', side_effect=AssertionError('device access')):
            for permission in (None, 1, False, 'yes'):
                with self.assertRaisesRegex(ValueError, 'authorization'):
                    with edl.open_session(None, None, None, authorized=permission):
                        self.fail('unexpected session')

    def test_one_upload_exact_reads_and_round_trip(self):
        session = self.session()
        result = session.grow()
        self.assertTrue(result['primary_last'])
        self.assertEqual(result['readback_bytes'], 5*g.PAGE)
        self.assertFalse(result['full_readback'])
        self.assertEqual(self.bus.writes, self.parts)
        self.assertEqual([x for read,x in self.bus.operations if read and x in self.parts],
                         self.parts * 2)
        session.reverse()
        self.assertEqual(self.bus.uploads, 1)
        self.assertEqual(self.bus.writes, self.parts * 2)
        self.assertEqual(self.bus.media, self.original)
        self.assertFalse(list(self.work.glob('io-*/data.bin')))
        self.assertEqual(len(list(self.work.glob('io-*/receipt.json'))), len(self.bus.operations))

    def test_wrong_old_value_in_last_extent_prevents_all_writes(self):
        self.bus.media[self.parts[-1]] = b'X'*g.PAGE
        with self.assertRaisesRegex(ValueError, 'changed source'):
            self.session().grow()
        self.assertFalse(self.bus.writes)

    def test_wrong_port_or_arrival(self):
        good = self.bus.port
        for name, value in [('pid', 0x900e), ('device', 'COM18'), ('location', '1-1.2')]:
            self.bus.port = replace(good, **{name:value})
            with self.assertRaisesRegex(ValueError, 'identity'):
                self.session()
        self.bus.port = good
        self.bus.cm.arrival = 0
        with self.assertRaisesRegex(ValueError, 'arrival'):
            self.session()
        self.bus.cm.arrival = 342
        self.bus.cm.kind = 18
        with self.assertRaisesRegex(ValueError, 'arrival'):
            self.session()
        self.bus.cm.names += self.bus.cm.names
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.session()
        self.assertFalse(self.bus.uploads)

    def test_no_resident_programmer_adoption(self):
        self.bus.mode = 'firehose-direct'
        with self.assertRaisesRegex(ValueError, 'Sahara upload'):
            self.session()
        self.assertFalse(self.bus.operations)

    def test_boundary_and_unarmed_writes(self):
        link = self.session()._link
        cb = edl._Callbacks(link, link.rows, 'grow')
        for loc in [edl.PRIMARY, edl.disk.BACKUP, edl.MANIFEST, *edl.GUARDS,
                    (g.FIRST-1,1), (g.END,1), (g.END-1,2), (g.FIRST+1,1), (g.FIRST+7,1)]:
            with self.assertRaises(ValueError):
                link.transfer('grow', *loc, b'x'*g.PAGE)
        with self.assertRaises(ValueError):
            cb.program(0, *self.parts[0], bytes(2*g.PAGE))
        with self.assertRaises(ValueError):
            cb.compare('source', 1, *self.parts[0])
        self.assertFalse(self.bus.operations)

    def test_gpt_manifest_and_guard_precede_writes(self):
        for i, key in enumerate((edl.PRIMARY, edl.disk.BACKUP, edl.MANIFEST, *edl.GUARDS)):
            self.work = self.work.parent/f'bad{i}'
            self.work.mkdir()
            self.bus.media = self.original.copy()
            self.bus.media[key] = b'X'*len(self.bus.media[key])
            with self.assertRaises(ValueError):
                self.session().grow()
            self.assertFalse(self.bus.writes)

    def test_wrong_xml_precedes_runner(self):
        encoder = self.bus.encode
        def bad(parts):
            xml = encoder(parts)
            xml[0].set('physical_partition_number', '4')
            return xml
        self.bus.encode = bad
        with self.assertRaisesRegex(ValueError, 'Firehose request'):
            self.session().grow()
        self.assertFalse(self.bus.operations)

    def test_short_or_contradictory_trace_stops_preflight(self):
        for kind in ('short','nak','wrong-lun','extra'):
            self.work = self.work.parent/kind
            self.work.mkdir()
            self.bus.failure = (kind, self.parts[1])
            with self.assertRaises(ValueError):
                self.session().grow()
            self.assertFalse(self.bus.writes)

    def test_reused_port_has_different_arrival_and_is_retired(self):
        self.bus.failure = ('reconnect', self.parts[0])
        session = self.session()
        with self.assertRaisesRegex(ValueError, 'generation changed'):
            session.grow()
        self.bus.cm.arrival -= 1
        with self.assertRaisesRegex(ValueError, 'retired'):
            self.session(resume=True)
        with self.assertRaisesRegex(ValueError, 'closed'):
            session.recover()
        self.assertEqual(self.bus.writes, self.parts[:1])

    def test_interruption_while_recovering_uses_original_session(self):
        self.bus.failure = ('torn', self.parts[2])
        with self.assertRaisesRegex(ValueError, 'readback mismatch'):
            self.session().grow()
        self.bus.failure = ('torn', self.parts[0])
        with self.assertRaisesRegex(ValueError, 'readback mismatch'):
            self.session(resume=True).recover()
        self.bus.failure = None
        self.assertEqual(self.session(resume=True).recover(), [0,1,2])
        self.assertEqual(self.bus.media, self.original)
        self.assertEqual(self.bus.uploads, 1)

    def test_interrupted_reverse_and_wrong_generation(self):
        session = self.session()
        session.grow()
        self.bus.failure = ('torn', self.parts[1])
        with self.assertRaisesRegex(ValueError, 'readback mismatch'):
            session.reverse()
        self.bus.cm.arrival += 1
        with self.assertRaisesRegex(ValueError, 'different EDL generation'):
            self.session(resume=True)
        self.assertEqual(self.bus.writes, self.parts+self.parts[:2])
        self.assertEqual(self.bus.uploads, 1)

    def test_recover_reverse_avoids_restored_prefix(self):
        session = self.session()
        session.grow()
        self.bus.failure = ('torn', self.parts[1])
        with self.assertRaisesRegex(ValueError, 'readback mismatch'):
            session.reverse()
        self.bus.failure = None
        self.assertEqual(self.session(resume=True).recover(), [1,2,3])
        self.assertEqual(self.bus.media, self.original)

    def test_corrupt_write_cannot_commit_primary_or_be_hidden(self):
        self.bus.failure = ('corrupt', self.parts[0])
        session = self.session()
        with self.assertRaisesRegex(ValueError, 'readback mismatch'):
            session.grow()
        with self.assertRaisesRegex(ValueError, 'foreign bytes'):
            session.recover()
        self.assertEqual(self.bus.writes, self.parts[:1])

    def test_guard_rechecked_before_primary(self):
        self.bus.failure = ('guard-changed', self.parts[-2])
        with self.assertRaisesRegex(ValueError, 'reserved guard'):
            self.session().grow()
        self.assertEqual(self.bus.writes, self.parts[:-1])
        self.assertEqual(self.bus.media[self.parts[-1]], self.original[self.parts[-1]])

    def test_raw_timeout_blocks_every_further_command(self):
        self.bus.failure = ('raw-timeout', self.parts[0])
        session = self.session()
        with self.assertRaisesRegex(OSError, 'interrupted'):
            session.grow()
        count = len(self.bus.operations)
        for fn in (session.recover, lambda: self.session(resume=True)):
            with self.assertRaisesRegex(ValueError, 'raw mode unresolved'):
                fn()
        self.assertEqual(len(self.bus.operations), count)
        self.assertEqual(self.bus.uploads, 1)

    def test_sealed_growth_cannot_be_undone_or_adopted(self):
        session = self.session()
        session.grow()
        session.seal()
        count = len(self.bus.operations)
        for fn in (session.reverse, session.recover, lambda: self.session(resume=True)):
            with self.assertRaisesRegex(ValueError, 'mounted'):
                fn()
        self.assertEqual(len(self.bus.operations), count)
        self.assertEqual(self.bus.uploads, 1)


if __name__ == '__main__':
    unittest.main()
