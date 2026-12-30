"""Offline fixtures for the join of clock samples and a physical HFSX checkpoint."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_rtc_checkpoint as rtc
    from .test_nx769j_display_widget_archive import Fixture, checksum
else:
    import nx769j_rtc_checkpoint as rtc
    from test_nx769j_display_widget_archive import Fixture, checksum

PAGE = rtc.hfs.PAGE
UTC = 1798407034
ANCHOR = dict(board='nx769j', version=1, raw=258628, utc=1798387803)
FIRST = (UTC - 33) * rtc.NS
HEADER = dict(previous_modify_utc=UTC - 1607, free=730)


def stream():
    rows = []
    log = [f'[ 32.000000]: NX769J CLOCK apid=51 status=0 raw=277859 efi=4 zone=0 source=pmic-offset utc={UTC}']
    for n in range(1, 4):
        elapsed = 5*(n-1)
        t = 32 + elapsed
        ticks = (t*100+2)*192000
        rows.append(dict(index=n, apid=51, raw=277859+elapsed, ticks=ticks, hz=19200000,
                         monotonic_ns=t*rtc.NS, utc_ns=(UTC+elapsed)*rtc.NS+20000000))
        log.extend([f'[{t}.020000]: NX769J RTC n={n} apid=51 status=0 raw={277859+elapsed} ticks={ticks} hz=19200000',
                    f'[{t}.020001]: NX769J WALL n={n} seconds={UTC+elapsed} usec=20000'])
        if n == 1:
            log.extend(['[33.845989]: NX769J HFSX JIB=25 journal=26 blocks=2048 sector=4096 dirty=0',
                        '[33.845992]: NX769J HFSX 16GiB admitted first=119807744 end=124002048 aligned=1',
                        '[34.062247]: NX769J HFSX mounted dev=16777218 flags=0x14809000 journal=1',
                        '[34.062548]: NX769J HFSX statfs bsize=4096 blocks=4194304 free=730 avail=730',
                        '[34.470767]: NX769J HFSX Data path=/private/var stage=4 status=0'])
    return ('\n'.join(log)+'\n').encode(), rows


def node(name, props=(), children=()):
    pairs = [(b'name', name+b'\0'), *props]
    return (struct.pack('<II', len(pairs), len(children)) +
            b''.join(struct.pack('<32sI', k, len(v))+v+bytes(-len(v) % 4) for k, v in pairs) +
            b''.join(children))


def pack():
    slot = node(b'chosen', [(b'nx769j-clock', rtc.clock.wire(ANCHOR))])
    tree = node(b'device-tree', children=[slot])
    kernel = rtc.clock.MARKER + b'_armdt_platform_clock_register\0'
    cmd = 'nx769j-pmic-ro=1 nx-hfs-16=1'
    entries = b''.join(struct.pack('<16sQ', name, len(data)) + data + bytes(-len(data) % 16)
                       for name, data in ((b'devicetree', tree), (b'kernel', kernel), (b'cmdline', cmd.encode()+b'\0')))
    blob = struct.pack('<4sI', b'XNUP', len(entries)) + entries
    image = struct.pack('<8sII', b'VNDRBOOT', 4, PAGE).ljust(PAGE,b'\0') + blob
    image = image.ljust(rtc.IMAGE, b'\0')
    target = 'ios-27.0.1-24A446'
    manifest = dict(inputs=dict(target=target, hfs_mode='persistent-16g', local_power_estimate=True,
                                kernel=dict(sha256=rtc.digest(kernel)), clock_reference=ANCHOR, command=cmd),
                    carrier='vendor_boot_a', loader=dict(device='NX769J', target=target, sources={'Nx769jClock.h':'fixture'}),
                    output_sha256=rtc.digest(bytes(rtc.IMAGE)), xnup_sha256=rtc.digest(blob),
                    vendor_boot_a=dict(carrier='vendor_boot_a', xnup_bytes=len(blob), xnup_sha256=rtc.digest(blob),
                                       output_sha256=rtc.digest(image)))
    return image, manifest


class ClockEvidence(unittest.TestCase):
    def setUp(self):
        self.data, self.rows = stream()

    def test_mount_bracket_and_echo(self):
        report = rtc.compare(self.data+b'NX769J RTC n=1 echo\n', self.rows, ANCHOR, FIRST, HEADER)
        self.assertEqual(report['boot_minus_previous_modify_s'], 1607)
        self.assertEqual(report['mount_wall_bracket_us'], [UTC*10**6+20000, (UTC+5)*10**6+20000])

    def test_older_date_does_not_set_time(self):
        for delta in (33, 34, 9999, 99999):
            report = rtc.compare(self.data, self.rows, ANCHOR, FIRST, dict(HEADER, previous_modify_utc=UTC-delta))
            self.assertEqual(report['boot_utc'], UTC)

    def test_counter_reaches_old_reference_after_loss(self):
        # All observed samples can agree with the offset, yet contradict the previous clean boot.
        with self.assertRaisesRegex(ValueError, 'predates the previous'):
            rtc.compare(self.data, self.rows, ANCHOR, FIRST, dict(HEADER, previous_modify_utc=UTC+1))

    def test_stale_calibration_or_wrong_host(self):
        for anchor in (None, dict(ANCHOR, utc=ANCHOR['utc']-3), dict(ANCHOR, raw=277860)):
            with self.assertRaises(ValueError):
                rtc.compare(self.data, self.rows, anchor, FIRST, HEADER)
        with self.assertRaises(ValueError):
            rtc.compare(self.data, self.rows, ANCHOR, (UTC+5)*rtc.NS, HEADER)

    def test_all_clock_rows_must_match(self):
        for old, new in ((b'status=0 raw=277864', b'status=1 raw=277864'),
                         (b'raw=277859 efi', b'raw=277858 efi'), (b'WALL n=2', b'WALL n=1'),
                         (b'usec=20000', b'usec=1200000'), (b'pmic-offset', b'saved-floor'),
                         (b'WALL n=3', b'wall n=3'), (b'37.020000', b'37.090000')):
            with self.subTest(old=old), self.assertRaises(ValueError):
                rtc.compare(self.data.replace(old,new), self.rows, ANCHOR, FIRST, HEADER)
        for change in (dict(ticks=self.rows[1]['ticks']+1), dict(raw=self.rows[1]['raw']+1)):
            with self.assertRaises(ValueError):
                rtc.compare(self.data, [self.rows[0],dict(self.rows[1],**change),self.rows[2]], ANCHOR, FIRST, HEADER)

    def test_mount_must_be_clean_and_bracketed(self):
        for old, new in ((b'dirty=0', b'dirty=1'), (b'free=730', b'free=729'), (b'journal=1', b'journal=0'),
                         (b'34.062247', b'38.062247'), (b'stage=4', b'stage=3')):
            with self.subTest(old=old), self.assertRaises(ValueError):
                rtc.compare(self.data.replace(old, new), self.rows, ANCHOR, FIRST, HEADER)
        with self.assertRaises(ValueError):
            rtc.compare(self.data*2, self.rows, ANCHOR, FIRST, HEADER)


class InstalledCheckpoint(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.run_dir = Path(temp.name)
        scaling = patch.object(rtc, 'IMAGE', 2*PAGE)
        scaling.start()
        self.addCleanup(scaling.stop)

    def save(self, name, data):
        path = self.run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        blob = data if isinstance(data,bytes) else json.dumps(data).encode()
        path.write_bytes(blob)
        return rtc.digest(blob)

    def fixture(self, expanded=False, mismatched=False, unclean=False, pending=False, modified=None):
        f = Fixture()
        if modified is None:
            modified = HEADER['previous_modify_utc'] + (0 if expanded else rtc.MAC_EPOCH)
        struct.pack_into('>I', f.header, 4, (0x2000 if unclean else 0x2100) | (rtc.EXPANDED if expanded else 0))
        struct.pack_into('>I', f.alternate, 4, 0x2000 | (rtc.EXPANDED if expanded != mismatched else 0))
        struct.pack_into('>I', f.header, 20, modified)
        struct.pack_into('>I', f.header, 48, 730)
        struct.pack_into('<I', f.log, 40, PAGE)
        if pending:
            struct.pack_into('<Q', f.log, 16, 8192)
        checksum(f.log)
        chunks = [f.read(0,1)+f.bitmap[:PAGE], f.info+f.log, f.bitmap[-PAGE:], f.read(rtc.hfs.BLOCKS-1,1)]
        rows = []
        for (off,n), data in zip(rtc.hfs.RANGES, chunks):
            sha = self.save(f'handset/metadata/{off}/data.bin', bytes(data))
            rows.append(dict(lba=rtc.hfs.FIRST+off, sectors=n, sha256=sha))
        digest = rtc.digest(b''.join(chunks))
        self.save('handset/metadata/reads.json',dict(lun=0,bytes=6*PAGE,writes=[],reads=rows,sha256=digest))
        self.save('handset/volume.json',dict(clean=True,free=730,files=0,folders=0,blocks=rtc.hfs.BLOCKS,
            sector=PAGE,write_count=0,modified_hfs=modified,journal_sequence=0,bytes=6*PAGE,sha256=digest))
        image, manifest = pack()
        self.save('candidate/manifest.json',manifest)
        pair = dict(boot_a=self.save('handset/readback/boot.img',bytes(rtc.IMAGE)),
                    vendor_boot_a=self.save('handset/readback/vendor_boot.img',image))
        source = self.save('logs/source.sha',b'fixture\n')
        b = self.save('handset/bound.json',dict(profile=manifest['inputs']['target'],storage='persistent-16g',
                      target=pair,recovery='a'*64,gpt='b'*64,kernel=manifest['inputs']['kernel']['sha256'],source_list=source))
        install = dict(verified=True,physical16=True,checkpoint=digest,binding=b,candidate=pair,
                       readback=dict(pair,recovery_a='a'*64),backup=dict(recovery_a='a'*64),storage_writes=[],
                       partition_write=['vendor_boot_a','boot_a'],reset=False,**{'gpt-before':'b'*64,'gpt-after':'b'*64})
        data, observations = stream()
        rec = dict(reason='complete',continuous=True,bytes=len(data),binding=b,physical16=True,
                   normal_physical=True,data_mounted=True,orderly_receipt=True,rx=dict(bytes_read=len(data)))
        seals = [(self.save(name,value),name) for name,value in [('handset-cdc/cdc.raw',data),
                 ('handset-cdc/record.json',rec),('handset/install-record.json',install)]]
        self.save('logs/closed.sha',''.join(f'{sha}  /archive/{path}\n' for sha,path in seals).encode())
        self.save('handset-cdc/first-normal.json',dict(volume=digest,time_ns=FIRST,physical16=True,binding=b))
        self.save('handset-cdc/rtc.jsonl',b'\n'.join(json.dumps(v).encode() for v in observations))
        return digest

    def test_installed_both_epochs(self):
        for expanded in (False, True):
            digest = self.fixture(expanded=expanded)
            report = rtc.analyze(self.run_dir)
            self.assertEqual(report['checkpoint']['sha256'], digest)
            self.assertEqual(report['checkpoint']['expanded'], expanded)
            self.assertEqual(report['boot_minus_previous_modify_s'], 1607)

    def test_dirty_journal_wrong_epoch_missing_date(self):
        for opts in (dict(unclean=True),dict(pending=True),dict(mismatched=True),dict(modified=0),
                     dict(expanded=True,modified=rtc.clock.END)):
            self.fixture(**opts)
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                rtc.analyze(self.run_dir)

    def test_faulted_or_restarted_boot(self):
        self.fixture()
        record = rtc.hfs.document(self.run_dir/'handset-cdc/record.json')
        for change in (dict(reason='boot fault'), dict(continuous=False), dict(restart=True),
                       dict(orderly_receipt=False)):
            self.save('handset-cdc/record.json', dict(record, **change))
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'uninterrupted'):
                rtc.analyze(self.run_dir)

    def test_adt_duplicate_or_misplaced_slot(self):
        slot = node(b'chosen', [(b'nx769j-clock', rtc.clock.wire(ANCHOR))])
        for children in ([slot, slot], [node(b'other', children=[slot])], []):
            with self.assertRaises(ValueError):
                rtc.clock_slot(node(b'device-tree', children=children))

    def test_installed_reference_must_match_manifest(self):
        self.fixture()
        manifest = rtc.hfs.document(self.run_dir/'candidate/manifest.json')
        manifest['inputs']['clock_reference'] = dict(ANCHOR,raw=ANCHOR['raw']+1,utc=ANCHOR['utc']+1)
        self.save('candidate/manifest.json',manifest)
        with self.assertRaisesRegex(ValueError,'clock binding'):
            rtc.analyze(self.run_dir)

    def test_changed_capture_or_install(self):
        for name in ('handset/metadata/0/data.bin','handset/bound.json','handset/install-record.json',
                     'handset-cdc/record.json','handset-cdc/cdc.raw','handset/readback/boot.img',
                     'handset/readback/vendor_boot.img','logs/source.sha','logs/closed.sha'):
            self.fixture()
            p = self.run_dir/name
            self.save(name,b'!'+p.read_bytes()[1:])
            with self.subTest(name=name), self.assertRaises(ValueError):
                rtc.analyze(self.run_dir)

    def test_mixed_preboot_or_host_rows(self):
        self.fixture()
        first = rtc.hfs.document(self.run_dir/'handset-cdc/first-normal.json')
        self.save('handset-cdc/first-normal.json',dict(first,volume='0'*64))
        with self.assertRaises(ValueError):
            rtc.analyze(self.run_dir)
        self.fixture()
        rows = (self.run_dir/'handset-cdc/rtc.jsonl').read_bytes().splitlines()
        self.save('handset-cdc/rtc.jsonl',b'\n'.join(rows[1:]))
        with self.assertRaises(ValueError):
            rtc.analyze(self.run_dir)


if __name__ == '__main__':
    unittest.main()
