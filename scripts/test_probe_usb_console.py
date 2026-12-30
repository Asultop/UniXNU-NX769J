import importlib.util
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nx769j_cdc_boot import BOOT_LEASE, ObserverText
from nx769j_cdc_panic import PanicDetector
from nx769j_cdc_watchdog import HostWatchdog


class PanicTest(unittest.TestCase):
    def test_split_headers_and_bounded_context(self):
        native = 'panic(cpu 7 caller 0xffff): "AMFI: No PMGR?"'
        doubled = ''.join(c * 2 for c in native)
        for line in (native, doubled, doubled.replace('00xx', '00xxother cpu\r\n'),
                     'NX769J panic: cdc=921\r\nAMFI: No PMGR?'):
            detector = PanicDetector()
            self.assertFalse(detector.observe(b'panic log ' * 10000))
            self.assertEqual(sum(detector.observe(bytes([c])) for c in line.encode()), 1)
            self.assertFalse(detector.observe(b'x' * 100000))
            self.assertLessEqual(len(detector.context), 1024)
            self.assertIn('No PMGR?', detector.reason())

    def test_only_decode_complete_pairs(self):
        line = 'panic(cpu 0 caller 0xffff): address 0x11223344'
        detector = PanicDetector()
        detector.observe(''.join(c * 2 for c in line).encode() + b'\r\n')
        self.assertEqual(detector.reason(), line)


class HeartbeatTest(unittest.TestCase):
    def test_one_outstanding_fragmented_ack_and_timeout(self):
        sent = []
        def write(data):
            sent.append(data)
            return len(data)
        wd = HostWatchdog(SimpleNamespace(write=write), lambda _: None)
        with patch('nx769j_cdc_watchdog.time.monotonic', return_value=10) as clock:
            wd.tick()
            self.assertRegex(sent[0], rb'^NX769J WD FEED [a-f0-9]{8}\n$')
            clock.return_value = 13
            wd.tick()
            self.assertEqual(len(sent), 1)
            wd.observe(b'\r\nNX769J WD ACK stale000\r\n')
            self.assertIsNone(wd.last_ack)
            for byte in wd.pending:
                wd.observe(bytes([byte]))
            self.assertEqual((wd.last_ack, wd.count), (13, 1))
            wd.tick()
            clock.return_value = 19
            with self.assertRaises(TimeoutError):
                wd.observe(wd.pending)
            self.assertEqual(len(sent), 2)

    def test_short_write(self):
        with self.assertRaises(OSError):
            HostWatchdog(SimpleNamespace(write=lambda _: 0)).tick()


class BootProgressTest(unittest.TestCase):
    def test_kernel_feed_preserves_handoff_and_filters_interleaved_copies(self):
        messages = []
        stream = ObserverText(messages.append)
        owner = b'NX769J WD owner=XNU'
        sample = b'NX769J WD kernel beat=100 trip=0 limit_dC=850'
        io = b'NX769J UFS direct=10 staged=0 busy=0 win=8/1M/0ms vtc=0/123968'
        rows = (owner, b'DARWINBOOT: kernel va 0xABCD', b'video base 0x1234', b'args -v',
                b'[   11.325600]: ' + sample, sample, io, b'[   11.325601]: ' + io,
                sample[:-9], b'NX769J UFS direct=8 staged=0 busy=0 [other cpu]', owner)
        for byte in BOOT_LEASE + b'\r\n'.join(rows) + b'\r\n':
            stream.console(bytes([byte]))
        self.assertTrue(stream.progress.kernel_watchdog)
        self.assertEqual(messages, ['DarwinBoot: ' + owner.decode(), 'DarwinBoot: kernel va 0xABCD',
                                    'DarwinBoot: video base 0x1234', 'XNU: ' + sample.decode(),
                                    'XNU: ' + io.decode()])
        self.assertIsNone(stream.progress.last)

    def test_handoff_registers_are_visible_without_counting_as_kernel_progress(self):
        fields = ['kernel va 0xFFFFFFF007004000 pa 0x8C0004000 entry pa 0x8C3D85488 args pa 0x8C5958000 window 0x80000000',
                  'video base 0xE3940000 1116x2480 row 4464 bytes 32 bpp',
                  'entry words 140006F5 00000000 00000000 00000000',
                  'CurrentEL 1 SCTLR_EL1 0x30D0198D TCR_EL1 0x280803518',
                  'observer 0xD61A3000 mailbox 0x8C46D7EC0']
        raw = BOOT_LEASE + b'DARWINBOOT: ' + '\r\n'.join(fields).encode() + b'\r\nargs -v\r\n'
        raw = raw.replace(b'1116', b'11\r\nNX769J WD ACK 1234abcd\r\n16')
        messages = []
        stream = ObserverText(messages.append)
        for byte in raw * 2:
            stream.console(bytes([byte]))
        self.assertEqual(messages, ['DarwinBoot: ' + line for line in fields])
        self.assertIsNone(stream.progress.last)
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']
        rows = verdicts(raw.decode())
        self.assertEqual(rows[0][1], 'PARTIAL')
        self.assertEqual([row[2] for row in rows if row[0] == 'DarwinBoot'], fields)

    def test_ui_helper_failures_are_distinct_from_the_edl_trigger(self):
        messages = []
        stream = ObserverText(messages.append)
        stream.console(b'NX769J RAM events status=0x0\nNX769J AKS: first open\n')
        for pid in (125, 125, 129, 142, 142):
            stream.console(b'liveactivitiesd[' + str(pid).encode() + b'] Cor\r\nNX769J WD ACK 01234567\r\npse allowed 2 of 5\n')
        stream.console(b'chronod[107] Corpse failure, too many 6\nchronod[108] running\n')
        self.assertEqual(stream.progress.helper_pids, {b'liveactivitiesd': {b'125', b'129', b'142'}, b'chronod': {b'107'}})
        self.assertEqual(messages.count('XNU: liveactivitiesd corpse PIDs: 3'), 1)
        self.assertIn('XNU: RAM state client opened', messages)
        self.assertIn('XNU: RAM event provider status 0x0', messages)
        self.assertFalse(stream.failure or stream.progress.ui_loop)

    def test_gop_and_key_samples_are_separate_from_swap_and_hid_delivery(self):
        lines = [b'NX769J GOP mapping=1 1116x2480 row=4464 bytes=11070720 scale=3',
                 b'NX769J GOP registered=1', b'NX769J GOP disp0 match=1 attach=1 start=1',
                 b'NX769J panel start=0 mapped=1', b'NX769J panel readback=0 lines=2',
                 b'NX769J panel logo copy=1', b'NX769J panel readback=1 lines=170', b'NX769J panel handoff copy=3',
                 b'NX769J KEYS polls 125 events 0 faults 0 worst 44 ms down 0 pon 00 gpio 01',
                 b'NX769J KEYS volume up down ts 42 callback no',
                 b'NX769J HID family=0x0 size=0xd0 resource=1', b'NX769J HID meta=0x0 init=1 attach=1 start=1',
                 b'NX769J HID digitizer init=1 attach=1 start=1', b'NX769J TOUCH chip BERLIN patch 9916R',
                 b'NX769J HID touch interface=1 driver=1 registered=1 active=1',
                 b'NX769J HID report=3 contacts=1 status=0x0 accepted=1 refused=0',
                 b'NX769J HID interface=1 driver=0 registered=0 active=1',
                 b'NX769J HID interface=1 driver=1 registered=1 active=1',
                 b'NX769J HID report=2 mask=0x4 status=0x0', b'NX769J HID report=2 mask=0x0 status=0x0']
        messages = []
        stream = ObserverText(messages.append)
        raw = b''.join(b'[   4.020]: ' + line + b'\r\n' for line in lines) * 2
        for byte in raw.replace(b'volu', b'vo\r\nNX769J WD ACK 0123abcd\r\nlu'):
            stream.console(bytes([byte]))
        self.assertEqual(messages, ['XNU: ' + line.decode() for line in lines])
        stream.console(b'NX769J GOP swap valid=0 reason=4\nNX769J GOP swap valid=1 reason=0\n'
                       b'NX769J GOP cpu-copy=1 bytes=11070720\nNX769J GOP cpu-copy=2 bytes=11070720\n'
                       b'NX769J GOP retired=1 copies=1 blanks=0 errors=0\n')
        self.assertEqual(len(messages), len(lines) + 4)
        self.assertIn('retired=1', stream.progress.last)
        self.assertFalse(stream.failure or stream.progress.ui_loop)

    def test_gop_first_and_latest_samples_survive_split_ack_and_echoes(self):
        zero = 'NX769J GOP totals swaps=0 refused=0 copies=0 retired=0 blanks=0 errors=0'
        four = 'NX769J GOP totals swaps=4 refused=0 copies=4 retired=4 blanks=0 errors=0'
        five = 'NX769J GOP totals swaps=5 refused=0 copies=5 retired=5 blanks=0 errors=0'
        clients = [f'NX769J GOP client pid={pid} status=0x0 open=1' for pid in (59, 61, 115)]
        pm = [f'NX769J GOP pm={stage} status=0x0 state={int(stage > 1)}' for stage in range(1, 5)]
        copy = 'NX769J GOP time=copy n=1 avg_us=1771 max_us=1771 over16=0 over33=0 over100=0'
        probe = 'NX769J GOP time=probe n=1 avg_us=8597 max_us=8597 over16=0 over33=0 over100=0'
        gap = 'NX769J GOP time=gap n=1 avg_us=64247 max_us=64247 over16=1 over33=1 over100=0'
        latest = 'NX769J GOP time=copy n=3 avg_us=4019 max_us=7612 over16=0 over33=0 over100=0'
        rows = [*pm, zero, *clients, copy, probe, gap, latest, four, five]
        raw = b''.join(f'[  143.103032]: {row}\r\n{row}\n'.encode() for row in rows)
        raw = raw.replace(b'pid=61', b'pid=6\r\nNX769J WD ACK 1234abcd\r\n1')
        for size in (1, 17, 1024, len(raw)):
            with self.subTest(size=size):
                messages = []
                stream = ObserverText(messages.append)
                for i in range(0, len(raw), size):
                    stream.console(raw[i:i + size])
                self.assertEqual(messages, ['XNU: ' + row for row in rows])
                self.assertEqual(list(stream.progress.events.values()), [row for row in rows if row != four])
                self.assertEqual(stream.progress.last, five)
                self.assertFalse(stream.failure or stream.progress.ui_loop or stream.progress.supply_low)

    def test_gop_snapshots_are_bounded_and_independent_of_boot_decisions(self):
        stream = ObserverText()
        for n in range(1, 201):
            stream.console(f'NX769J GOP client pid={n} status=0x0 open=1\n'
                           f'NX769J GOP retired={n} copies={n} blanks=0 errors=0\n'
                           f'NX769J GOP time=probe n={n} avg_us=4 max_us=8 over16=0 over33=0 over100=0\n'.encode())
        events = list(stream.progress.events.values())
        self.assertEqual(sum('GOP client ' in row for row in events), 16)
        self.assertEqual(len(events), 16 + 2 + 2)
        self.assertIn('NX769J GOP retired=200 copies=200 blanks=0 errors=0', events)
        self.assertIn('time=probe n=200 ', stream.progress.last)
        self.assertFalse(any('GOP totals' in row for row in events))
        stream.console(b'NX769J GOP client pid=1 status=0xe00002bc open=0\n')
        self.assertIn('status=0xe00002bc open=0', stream.progress.last)
        stream.console(b'NX769J BCL trip sid=7 levels=2\n'
                       b'NX769J GOP totals swaps=1 refused=0 copies=1 retired=1 blanks=0 errors=0\n')
        self.assertEqual(stream.progress.supply_trip, (7, 2))
        self.assertFalse(stream.failure or stream.progress.ui_loop)

    def test_first_timestamps_survive_stale_rows_and_split_cadence(self):
        stream = ObserverText()
        idle = 'NX769J GOP cadence armed=0 sent=0 idle=0 late=0 start=1 attrs=0 opens=0 prepares=0'
        waiting = idle.replace('opens=0', 'opens=4')
        empty = 'NX769J GOP first_us enter=0 open=0 valid=0 prepare=0 copy=0 retire=0'
        opened = empty.replace('enter=0 open=0', 'enter=112348826 open=112348881')
        sent = opened.replace('valid=0', 'valid=143005427')
        vsync = 'NX769J GOP vsync event=5 hz=60'
        plan = 'NX769J GPU GMU plan=0 ext=77808 tcm=540 queues=17 first=60002350 last=60012350 mapped=0'
        rows = [idle, empty, vsync, plan, waiting, opened, idle, empty, sent, sent[:-1],
                sent.replace('112348826', '112348828'), waiting.replace('opens=4', 'opens=3')]
        data = ''.join('[  1.002000]: ' + row + '\r\n' + row + '\n' for row in rows).encode()
        for i in range(0, len(data), 7):
            stream.console(data[i:i+7])
        self.assertEqual(list(stream.progress.events.values()), [idle, empty, vsync, plan, waiting, sent])
        self.assertFalse(stream.progress.ui_loop or stream.failure)

    def test_gop_partial_and_stale_rows_do_not_replace_complete_samples(self):
        messages = []
        stream = ObserverText(messages.append)
        totals = b'NX769J GOP totals swaps=5 refused=0 copies=5 retired=4 blanks=0 errors=0'
        timing = b'NX769J GOP time=copy n=3 avg_us=4019 max_us=7612 over16=0 over33=0 over100=0'
        stream.console(totals + b'\n' + timing + b'\n')
        retired = totals.replace(b'retired=4', b'retired=5')
        stream.console(retired + b'\n')
        stream.console(totals + b'\n' + timing.replace(b'n=3', b'n=1') + b'\n')
        stream.console(totals[:-1] + b'\n' + timing[:-1] + b'\n' + timing.replace(b'copy', b'unknown') + b'\n')
        pending = retired.replace(b'swaps=5', b'swaps=6')
        stream.console(b'NX769J GOP client pid=99 status=0x0 open=\n' + pending)
        self.assertEqual(messages, ['XNU: ' + row.decode() for row in (totals, timing, retired)])
        self.assertEqual(stream.progress.last, retired.decode())
        stream.console(b'\n')
        self.assertEqual(stream.progress.last, pending.decode())
        self.assertEqual(list(stream.progress.events.values()), [row.decode() for row in (totals, timing, pending)])

    def test_ram_desktop_distinguishes_mount_probes_from_asset_opens(self):
        messages = []
        stream = ObserverText(messages.append)
        lines = [b'NX769J apps union=5 status=0', b'NX769J OwnerData class D (unencrypted RAM)',
                 b'NX769J apps root_id=0 bundle_id=0',
                 b'NX769J apps prefs=0 phone=0 weather_id=0 photos_id=0 safari_id=0',
                 b'NX769J wallpaper 440w-956h Floating stage=2 status=22',
                 b'NX769J wallpaper layers=0x3fd expected=0x3ff']
        data = b''.join(b'[ 36.701]: ' + line + b'\r\n' + line + b'\n' for line in lines)
        data = data.replace(b'bundle_id', b'bund\r\nNX769J WD ACK 01234567\r\nle_id')
        for i in range(0, len(data), 7):
            stream.console(data[i:i+7])
        stream.console(b'NX769J wallpaper open=png.tmp\n')
        self.assertEqual(messages, ['XNU: ' + row.decode() for row in lines])
        stream.console(b'NX769J wallpaper open=caml\nNX769J wallpaper open=png\n' * 2)
        self.assertEqual(messages[len(lines):], ['XNU: NX769J wallpaper open=caml',
                                                 'XNU: NX769J wallpaper open=png'])
        self.assertFalse(stream.failure or stream.progress.ui_loop)

    def test_direct_owner_data_checkpoints(self):
        messages = []
        stream = ObserverText(messages.append)
        lines = [b'NX769J OwnerData UFS first=120856320 blocks=1048576 fua=1 xid=9',
                 b'NX769J UFS Data started bytes=4294967296 internal=1 fua=1',
                 b'NX769J storage Data blocks=1048576 size=4096 available=869271 clones=0',
                 b'NX769J storage Data stat-error=45 clones=-1',
                 b'NX769J storage cache stage=6 status=0',
                 b'NX769J storage cache stage=0 status=22',
                 b'NX769J storage path=/private/var status=0 same_data=1 clones=1',
                 b'NX769J storage path=/private/var/mobile status=2 same_data=-1 clones=-1',
                 b'NX769J storage addon files=16 failed=1 error=5 pair=3',
                 b'NX769J storage cache stage=6 status=0 step=verified',
                 b'NX769J storage cache stage=0 status=22 step=pair',
                 b'NX769J storage cache stage=5 status=5 step=view-signature',
                 b'NX769J storage exec pid=1840 name=spaceattributiond time=5400000000',
                 b'NX769J storage exit pid=1840 name=spaceattributiond status=0x0 reason=0/0x0 time=6000000000',
                 b'NX769J OwnerData class D (unencrypted APFS)',
                 b'NX769J OwnerData first durable write bytes=16834560',
                 b'NX769J OwnerData I/O failed write=1 block=17 count=2']
        for line in lines:
            stream.console((line + b'\r\n') * 2)
        stream.console(b'NX769J storage cache stage=6 status=0 step=unverified\r\n')
        stream.console(b'NX769J storage path=/private/var/mobile2 status=0 same_data=1 clones=1\r\n')
        self.assertEqual(messages, ['XNU: ' + row.decode() for row in lines])
        self.assertFalse(stream.progress.ui_loop)

    def test_scanout_and_power_observations(self):
        messages = []
        stream = ObserverText(messages.append)
        lines = [b'NX769J PANEL refresh target=120 result=ok measured=120 frames=14 packets=38',
                 b'NX769J DPU qualify=ok reads=24 ahb=0x1 gdscr=0x10000',
                 b'NX769J DISPLAY SMMU start=ok stream=1c00 slot=4 bank=7',
                 b'NX769J camera: probe stage=2 err=-13 drv=0x30200 rpmh=0x27f front=0 rear=0 capture=0',
                 b'NX769J DPU latch slow slot=1 flush=0x1 mismatch=0',
                 b'NX769J DPU latch confirmed=1 slot=1',
                 b'NX769J BATT adsp start gen=1',
                 b'NX769J BATT PIL launch unavailable state=0 vacant=1',
                 b'NX769J BATT PIL bound gen=7 version=1',
                 b'NX769J BATT PIL launch valid=1 started=1',
                 b'NX769J BATT PIL incomplete cycles=1',
                 b'NX769J BATT PIL retired gen=7 reason=link',
                 b'NX769J BATT adsp: sample=1 ms=2000 pct=35 uV=7850000 uA=4500000 uAh=1134000 external=1 status=1 charging=1',
                 b'NX769J BATT adsp: 75%, 8360 mV, external 1, status 1, 1 report(s)',
                 b'NX769J GOP time=half n=120 avg_us=12345 max_us=24000 over16=1 over33=0 over100=0']
        for line in lines:
            stream.console((line + b'\r\n') * 2)
        self.assertEqual(messages, ['XNU: ' + row.decode() for row in lines])
        self.assertFalse(stream.progress.ui_loop)

    def test_firmware_observation_and_modem_lifecycle(self):
        messages = []
        stream = ObserverText(messages.append)
        lines = ['NX769J RAIL cache result=4 count=22 valid=1 status=0x0 gen=141']
        lines += [f'NX769J RAIL word={i} addr=0x41600 state=0 cached=0/0 active=0/0 dirty=0 flight=0'
                  for i in range(22)]
        lines += ['NX769J MPSS smem n=0 valid=1 slave=0x0 edge=0 rings=1 ipcrtr=0',
                  'NX769J MPSS smem n=1 valid=1 slave=0x2 edge=1 rings=1 ipcrtr=1',
                  'NX769J MPSS media mount=1 phase=4 commands=7',
                  'NX769J MPSS stage status=0 family=2 loads=49 blocks=37691 commands=2882 ms=2405 sealed=1',
                  'NX769J MPSS plan ok=1 dtb=1 modem=45 mask=0x7f metadata=1 gen=141',
                  'NX769J camera: grant=0 gccBusy=0x0 pinsBusy=0x0 supplies=0x3 mv=1800,1104,0,0 ife=0x0',
                  'NX769J WIFI cmd-db count=13 valid=1 ldob15=40800 ldoc3=40100 writes=0',
                  'NX769J MPSS launch owner=1 started=1',
                  'NX769J MPSS link rc=0 ready=1 channel=0 dms=0 mode_valid=0 power_valid=0',
                  'NX769J MPSS link rc=0 ready=1 channel=1 dms=1 mode_valid=1 power_valid=1']
        for row in lines:
            stream.console(((row + '\r\n') * 2).encode())
        stream.console(b'NX769J RAIL word=22 addr=0x40000 state=0\r\n')
        self.assertEqual(messages, ['XNU: ' + row for row in lines])
        self.assertFalse(stream.progress.ui_loop or stream.failure)

    def test_fileset_progress_separates_module_wait_and_root_selection(self):
        uuid = b'E3F4AED0-4454-4D5B-833C-E27E99C4F67B'
        media = (b'Waiting on <dict ID="0"><key>IOProviderClass</key><string ID="1">IOMedia</string>'
                 b'<key>IOPropertyMatch</key><dict ID="2"><key>UUID</key><string ID="3">' + uuid +
                 b'</string></dict></dict>\r\n')
        raw = (b'apfs_module_start:3381: load: com.apple.filesystems.apfs, v3288.2.1\n' +
               media.replace(b'IOProviderClass', b'IONameMatch') +
               media.replace(b'IOMedia', b'IOService') + media.replace(uuid, b'invalid') +
               media.replace(b'4454', b'44\r\nNX769J WD ACK 0123abc4\r\n54') + media)
        for size in (1, 17, 512, len(raw)):
            messages = []
            with self.subTest(size=size):
                stream = ObserverText(messages.append)
                for i in range(0, len(raw), size):
                    stream.console(raw[i:i+size])
                self.assertEqual(messages, ['XNU: APFS module loaded', 'XNU: waiting for IOMedia UUID ' + uuid.decode()])
                stream.console(b'BSD root: disk3s1, major 1, minor 2\nBSD root: disk3s1\n')
                self.assertEqual(messages[2:], ['XNU: BSD root disk3s1'])
                stream.console(b'X' * 20000)
                self.assertLessEqual(len(stream.progress.tail), 1024)

    def test_read_only_ufs_samples_are_not_publication(self):
        samples = ['begin', 'HC cap=12', 'SMMU slot=106 bank=69', 'LUN0 last=124002303 bytes=4096 power=11',
                   'unixnu first=115613440 last=124002047', 'manifest lba=115613440 sha256=' + '1' * 64,
                   'SHNGROOT status=0 windows=2 objects=2 bytes=8423211008',
                   'OS lba=115634373 sha256=' + '2' * 64, 'SystemOS lba=116991705 sha256=' + '3' * 64,
                   'complete commands=9', 'policy OS header=0 blocks=2496000', 'verified OS status=0 table=79872000',
                   'policy SystemOS header=0 blocks=1470464', 'verified SystemOS status=0 table=47054848']
        records = ['NX769J UFS RO ' + entry for entry in samples]
        raw = ''.join(f'[ 34.1] {line}\r\n{line}\n' for line in records).encode()
        raw = raw.replace(b'sha256=', b'sha25\r\nNX769J WD ACK 1234abcd\r\n6=')
        for size in (1, 51, len(raw)):
            stream = ObserverText()
            for i in range(0, len(raw), size):
                stream.console(raw[i:i+size])
            self.assertEqual(list(stream.progress.events.values()), records)
            self.assertFalse(stream.progress.ready)
            self.assertIsNone(stream.progress.requested_uuid)

    def test_ufs_publication_and_mount_are_separate_checkpoints(self):
        system = '556915A0-5005-4DE5-B3E4-6B489DBB4C1A'
        os = '97A3EB1A-5218-4936-BC85-9574EC2C8CC9'
        records = [f'SourceStorage: startup {step}' for step in
                   ('storage-family', 'root-policies', 'apfs-family', 'storage-classes', 'platform-provider', 'ufs-start')]
        records += ['SourceStorage: UFS started through public IOStorageFamily interface',
                    'NativeUfs: published SystemOS', f'NativeUfs: SystemOS volume {system} ready',
                    'NativeUfs: published OS', 'Got boot device = IOService:/NativeUfs/NativeUfsBlock',
                    'BSD root: disk5s1BSD root: disk5s1, major 1, minor 9',
                    'apfs_vfsop_mountroot:2740: apfs: mountroot called!', f'NativeUfs: OS volume {os} ready']
        raw = ''.join(f'[ 35.0]: {line}\r\n{line}\n' for line in records).encode()
        raw = raw.replace(b'root-policies', b'root-po\r\nNX769J WD ACK 1234abcd\r\nlicies')
        for size in (1, 17, 1024, len(raw)):
            with self.subTest(size=size):
                stream = ObserverText()
                for i in range(0, len(raw), size):
                    stream.console(raw[i:i+size])
                self.assertEqual(len(stream.progress.events), len(records))
                self.assertEqual(stream.progress.ready, {'SystemOS': system, 'OS': os})
                self.assertIn('APFS mountroot called', stream.progress.events.values())
                self.assertNotIn('root mounted, authentication pending', stream.progress.events.values())
                stream.console(b'vfs_mountroot mounted; authentication pending\n')
                self.assertEqual(stream.progress.last, 'root mounted, authentication pending')
                stream.console(b'root authentication decision recorded\nprocess: launchd:1 so_qlimit: 0\n')
                self.assertEqual(stream.progress.last, 'launchd PID 1 observed')

    def test_userspace_requires_pid_one_not_an_exec_attempt(self):
        stream = ObserverText()
        stream.console(b'load_init_program: attempting to load /sbin/launchd\n[11(launchd)] check_np(\n')
        self.assertIsNone(stream.progress.last)
        stream.console(b'shared_region: [1(laun\r\nNX769J WD ACK cafebeef\r\nchd)] check_np(0x1)\n')
        self.assertEqual(stream.progress.last, 'launchd PID 1 observed')
        stream.console(b'tzinit: Last resort force_system_dataset() failed: Read-only file system\n')
        self.assertEqual(stream.progress.last, 'tzinit: read-only Data')

    def test_boot_exits_are_bounded_and_distinct_from_task_announcements(self):
        lines = [b'Cache sent to launchd successfully',
                 b'NX769J exit pid=25 name=init_exclavekit status=0x0 reason=0/0x0',
                 b'NX769J exit pid=1 name=launchd status=0x6 reason=2/0x6',
                 b'NX769J init images err=0 main=0x1234 dyld=0x5678 cache=0x9abc slide=0x0 frames=1 bt_err=0',
                 b'NX769J init frame 0 pc=0xabcd']
        raw = b'\r\n'.join(lines * 2) + b'\r\n'
        raw = raw.replace(b'exclavekit', b'exclave\r\nNX769J WD ACK eeee0000\r\nkit')
        for size in (1, 15, len(raw)):
            messages = []
            stream = ObserverText(messages.append)
            stream.console(b'NX769J exit pid=1 name=init status=0x0 reason=0/0x0\n')
            stream.console(b'[Event: init-exclavekit] Doing boot task\n' +
                           lines[1].replace(b'pid=25', b'pid=65') + b'\nNX769J init frame 16 pc=0x1\n')
            self.assertFalse(messages)
            for pos in range(0, len(raw), size):
                stream.console(raw[pos:pos+size])
            self.assertEqual(messages, ['XNU: cache sent to launchd'] + ['XNU: ' + x.decode() for x in lines[1:]])
            stream.console(b'Early boot complete. Continuing system boot.\n')
            self.assertEqual(stream.progress.last, 'launchd early boot complete')

    def test_settings_milestone_separates_activation_warning_and_failure(self):
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']

        def rows(log):
            return [(state, detail) for name, state, detail in verdicts(BOOT_LEASE + log) if name == 'Settings']

        activation = b'[  280.000001]: NX769J Preferences activation pid=488\n'
        warning = b'[  296.033849]: process Preferences[488] caught waking the CPU 45076 times over ~13 seconds.\n'
        crash = b'[  315.354955]: Process[488] crashed: Preferences. Too many corpses being created.\n'
        exit_row = b'[  315.400001]: NX769J exit pid=488 name=Preferences status=0x9 reason=15/0x1\n'
        self.assertFalse(rows(b'/Library/Preferences\n' + activation.replace(b'488', b'1025')))
        self.assertEqual(rows(activation + warning)[0][0], 'PARTIAL')
        self.assertEqual(rows(warning + crash + crash), [('FAIL', 'PID 488: wakeups, crash')])
        self.assertEqual(rows(activation + warning + crash + exit_row), [
            ('FAIL', 'PID 488: activation, wakeups, crash, exit status=0x9 reason=15/0x1; activation to exit 35400000 us')])
        self.assertEqual(rows(activation + exit_row.replace(b'488', b'489')), [
            ('PARTIAL', 'PID 488: activation'), ('FAIL', 'PID 489: exit status=0x9 reason=15/0x1')])
        self.assertEqual(rows(activation + exit_row.replace(b'0x9 reason=15/0x1', b'0x0 reason=0/0x0'))[0][0], 'PARTIAL')
        self.assertNotIn(' us', rows(activation + exit_row.replace(b'315.', b'270.'))[0][1])
        self.assertNotIn(' us', rows(activation + exit_row.replace(b'315.400001', b'315.1000011'))[0][1])

    def test_settings_springboard_timeout_recovers_timestamped_duplicates(self):
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']
        activation = b'NX769J Preferences activation pid=559\n'
        exited = b'NX769J exit pid=559 name=Preferences status=0x9 reason=10/0x8badf00d\n'
        raw = (BOOT_LEASE + activation + b'[  352.311404]: ' + activation + exited +
               b'[  376.988193]: ' + exited + b'[  377.988193]: ' + exited)
        rows = [r for r in verdicts(raw) if r[0] == 'Settings']
        self.assertEqual(rows, [('Settings', 'FAIL', 'PID 559: activation, exit status=0x9 reason=10/0x8badf00d'
                                 ' (SpringBoard watchdog); activation to exit 24676789 us')])
        for other in (b'15/0x8badf00d', b'10/0x1'):
            self.assertNotIn('SpringBoard watchdog', str(verdicts(raw.replace(b'10/0x8badf00d', other))))

    def test_settings_exit_does_not_trigger_ui_recovery(self):
        rows = [b'NX769J Preferences activation pid=488',
                b'process Preferences[488] caught waking the CPU 45076 times over ~13 seconds, averaging 3309 wakes / second and violating a limit of 45000 wakes over 300 seconds.',
                b'Process[488] crashed: Preferences. Too many corpses being created.',
                b'NX769J exit pid=488 name=Preferences status=0x9 reason=15/0x1',
                b'NX769J Preferences frame 0 pc=0x1234']
        for size in (1, 37, 4096):
            stream = ObserverText()
            data = b''.join(b'[  315.354955]: ' + row + b'\r\n' + row + b'\n' for row in rows)
            data = data.replace(b'Prefer', b'Pre\r\nNX769J WD ACK 12341234\r\nfer')
            for i in range(0, len(data), size):
                stream.console(data[i:i+size])
            self.assertEqual(list(stream.progress.events.values()), [r.decode() for r in rows])
            for pid in (489, 490, 491, 1024, 1025):
                stream.console(rows[3].replace(b'488', str(pid).encode()) + b'\n')
            self.assertEqual(len(stream.progress.events), len(rows) + 4)
            self.assertIsNone(stream.progress.ui_loop)
            self.assertFalse(stream.progress.ui_pids)
            self.assertIsNone(stream.failure)

    def test_lsd_exit_and_frames_are_diagnostic_only(self):
        rows = [b'NX769J exit pid=103 name=lsd status=0x5 reason=2/0x5',
                b'NX769J lsd images err=0 main=0x1 dyld=0x2 cache=0x3 slide=0x4 frames=16 bt_err=0',
                b'NX769J lsd frame 0 pc=0x1000', b'NX769J lsd frame 15 pc=0x100f']
        data = b''.join(b'[  100.123456]: ' + row + b'\r\n' + row + b'\n' for row in rows)
        data = data.replace(b'lsd', b'ls\r\nNX769J WD ACK 12341234\r\nd')
        for width in (1, 37, 4096):
            stream = ObserverText()
            for i in range(0, len(data), width):
                stream.console(data[i:i+width])
            self.assertEqual(list(stream.progress.events.values()), [row.decode() for row in rows])
            for name in (b'ls', b'lsd2', b'xlsd', b'LSD'):
                stream.console(rows[0].replace(b'103', b'110').replace(b'lsd', name) + b'\n')
                stream.console(rows[2].replace(b'lsd', name) + b'\n')
            stream.console(b'NX769J lsd frame 16 pc=0x1010\n')
            for pid in (104, 1024, 1025):
                stream.console(rows[0].replace(b'103', str(pid).encode()) + b'\n')
            self.assertEqual(len(stream.progress.events), len(rows) + 2)
            self.assertFalse(stream.progress.ui_pids)
            self.assertIsNone(stream.progress.ui_loop)
            self.assertFalse(stream.progress.settings_events)
            self.assertIsNone(stream.failure)

    def test_ui_exits_require_distinct_pids_and_matching_service_status_and_reason(self):
        def exited(pid, name='SpringBoard', status=5, reason='2/0x5'):
            return f'NX769J exit pid={pid} name={name} status=0x{status:x} reason={reason}\n'.encode()

        for size in (1, 29, 4096):
            messages = []
            stream = ObserverText(messages.append)
            trace = (b'NX769J SpringBoard frame 0 pc=0x1111\nNX769J backboardd frame 0 pc=0x2222\n'
                     b'NX769J init frame 0 pc=0x3333\n')
            data = (exited(30) * 3 + exited(65, 'backboardd') + exited(71, status=0) + exited(81, reason='2/0x9') +
                    exited(91, status=9) + exited(1025) + b'untrusted prefix ' + exited(140) +
                    b'[  160.123]: ' + exited(220) + trace * 2)
            data = data.replace(b'SpringBoard', b'Spring\r\nNX769J WD ACK 0123abcd\r\nBoard')
            for offset in range(0, len(data), size):
                stream.console(data[offset:offset + size])
            self.assertIsNone(stream.progress.ui_loop)
            self.assertEqual(sum('frame 0 pc=' in line for line in messages), 3)
            stream.console(exited(1024) * 2)
            self.assertEqual(stream.progress.ui_loop, 'SpringBoard exited three times with status=0x5 reason=2/0x5')
            self.assertIsNone(stream.failure)  # A user process failure is not a CPU fault.
            self.assertEqual(sum('exited three times' in line for line in messages), 1)

    def test_local_link_requires_six_attributes_and_one_consistent_result(self):
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_ufs_link']
        row = 'NX769J UFS RO link rc=0 count=6 code=0 lanes=2,2 gear=5,5 series=2 mode=11\n'
        self.assertEqual(list(parse('old capture')), [])
        self.assertEqual(list(parse(row + '[  1.234]: ' + row)),
                         [('UFS link', 'INFO', 'TX G5 x2, RX G5 x2, Rate B, PA_PWRMode 0x11')])
        for bad in (row.replace('count=6', 'count=5'), row.replace('code=0', 'code=1'), row.replace('gear=5', 'gear=0'),
                    row.replace('mode=11', 'mode=ff'), row + row.replace('series=2', 'series=1')):
            self.assertEqual(list(parse(bad))[0][1], 'PARTIAL')
        for rc in (3, 4, 5):
            self.assertEqual(list(parse(row.replace('rc=0', f'rc={rc}')))[0][1], 'FAIL')

    def test_root_read_samples_are_cumulative_not_mount_or_wakeup_proof(self):
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']
        media = (b'NX769J UFS RO medium SystemOS solid-state=1\n'
                 b'NX769J UFS RO medium OS solid-state=1\n')
        first = b'NX769J UFS RO reads=16384 blocks=454519 read_us=1519440 pauses=43942\n'
        last = b'NX769J UFS RO reads=32768 blocks=921973 read_us=3050444 pauses=88832\n'
        raw = BOOT_LEASE + media * 2 + first * 2 + last + first
        rows = [(state, text) for name, state, text in verdicts(raw) if name == 'UFS reads']
        self.assertEqual(rows, [('INFO', '32768 reads, 921973 blocks, 3050444 us, 88832 poll pauses; '
                                '93.1 us/read, 2.71 pauses/read')])
        stream = ObserverText()
        stream.console(raw)
        self.assertEqual(sum('UFS RO medium' in e for e in stream.progress.events.values()), 2)
        fast = first.rstrip() + b' spins=43000\n'
        self.assertIn('43000 yields, 942 paced', str(verdicts(BOOT_LEASE + fast)))
        for bad in (first.rstrip() + b' spins=43943\n', b'garbage ' + first, first.replace(b'454519', b'524289'), first.replace(b'16384', b'0')):
            self.assertNotIn('UFS reads', [name for name, _, _ in verdicts(BOOT_LEASE + bad)])

    def test_root_shadow_validates_deltas_and_ignores_stale_echoes(self):
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_ufs_reuse']
        prefix = 'NX769J UFS RO shadow slots=4096 '
        a = prefix + 'reads=16384 blocks=24576 full=4096 hits=8192 singles=8192\r\n'
        b = prefix + 'reads=32768 blocks=49152 full=8192 hits=16384 singles=16384\n'
        want = [('UFS shadow', 'INFO', '4096 tags; full 8192/32768 (25.00%), blocks 16384/49152 (33.33%), '
                 'single 16384/32768 (50.00%); no reads skipped')]
        self.assertEqual(list(parse(a + a + '[  41.53]: ' + b + a)), want)
        for bad in ('garbage ' + b, b.replace('4096', '4095'), b.replace('32768', '32767'),
                    b.replace('49152', '49151'), b.replace('49152', '18446744073709551616'),
                    b.replace('full=8192', 'full=32769'), b.replace('hits=16384', 'hits=8191'),
                    b.replace('hits=16384', 'hits=24577'), b.replace('singles=16384', 'singles=32768')):
            self.assertEqual(list(parse(bad)), [], bad)
        for bad in (b.replace('hits=16384', 'hits=8192'), b.replace('full=8192', 'full=4095'),
                    b.replace('49152', '40960')):
            self.assertEqual(list(parse(a + bad)), list(parse(a)))

    def test_root_cache_reports_verified_single_block_hits(self):
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_ufs_cache']
        prefix = 'NX769J UFS RO cache '
        size = prefix + 'bytes=16777216\n'
        a = prefix + 'slots=4096 physical=16384 singles=18000 hits=2000 rejected=0\n'
        b = prefix + 'slots=4096 physical=32768 singles=36500 hits=4500 rejected=0\n'
        want = [('UFS cache', 'INFO', '16 MiB; physical 32768, hits 4500/37268 (12.07%), '
                 'verified singles 4500/36500 (12.33%), rejected 0')]
        self.assertEqual(list(parse(size + size + a + '[  41.53]: ' + b + a + b)), want)
        self.assertEqual(list(parse(prefix + 'bytes=0\n')),
                         [('UFS cache', 'INFO', 'allocation unavailable; physical-read fallback')])
        self.assertEqual(list(parse('')), [])
        for bad in (size, b, size + prefix + 'bytes=0\n', prefix + 'bytes=0\n' + b):
            self.assertEqual(list(parse(bad))[-1][1], 'PARTIAL', bad)
        for bad in (b.replace('physical=32768', 'physical=32769'), b.replace('hits=4500', 'hits=1999'),
                    b.replace('hits=4500', 'hits=36501'), b.replace('singles=36500', 'singles=37000'),
                    b.replace('singles=36500', 'singles=20000'), b.replace('slots=4096', 'slots=2048'),
                    b.replace('hits=4500', 'hits=18446744073709551616')):
            self.assertEqual(list(parse(size + a + bad))[-1][1], 'PARTIAL', bad)
        self.assertEqual(list(parse(size + a + b.replace('rejected=0', 'rejected=1')))[-1][1], 'FAIL')
        err = 'NX769J UFS RO failure OS read=123 status=9\n'
        failures = list(parse(size + a + err + '[  53.0]: ' + err))
        self.assertEqual([state for _, state, _ in failures], ['FAIL', 'FAIL'])

    def test_root_read_ahead_pairs_and_bounds(self):
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_ufs_ahead']
        prefix = 'NX769J UFS RO '
        a = prefix + 'cache slots=4096 physical=16384 singles=16000 hits=200 rejected=0\n'
        b = prefix + 'ahead physical=16384 bursts=100 fetched=270 consumed=180\n'
        c = prefix + 'cache slots=4096 physical=32768 singles=32100 hits=400 rejected=0\n'
        d = prefix + 'ahead physical=32768 bursts=110 fetched=300 consumed=280\n'
        self.assertFalse(list(parse(a)))
        self.assertEqual(list(parse(c + d + a + b + '[  12.7]: ' + b)),
                         [('UFS read-ahead', 'INFO', 'physical 32768, bursts 110, consumed 280/300 extra blocks')])
        for bad in (b, a + b + c, a + b + b.replace('180', '170'), a + b.replace('270', '301'),
                    a + b.replace('180', '201'), a + b + c + d.replace('280', '310'),
                    a + b + c + d.replace('300', '299').replace('110', '105'), a + b.replace('180', '')):
            self.assertEqual(list(parse(bad))[0][1], 'PARTIAL', bad)

    def test_interleaved_bursts_require_consistent_deltas(self):
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_ufs_ahead']
        def sample(i, extra):
            return (f'NX769J UFS RO cache slots=4096 physical={i*16384} singles={i*16000} hits={i*200} rejected=0\n'
                    f'NX769J UFS RO ahead physical={i*16384} bursts={i*100} fetched={i*270} consumed={i*180}{extra}\n')
        a, b = sample(1, ' resumed=5'), sample(2, ' resumed=15')
        row, = parse(b + a + a)
        self.assertEqual(row[1], 'INFO')
        self.assertIn('resumed 15', row[2])
        for suffix in ('', ' resumed=4', ' resumed=106', ' resumed=oops'):
            self.assertEqual(list(parse(a + sample(2, suffix)))[0][1], 'PARTIAL')

    def test_touch_delivery_needs_balanced_accepted_transitions(self):
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_touch_delivery']
        up = 'NX769J TOUCH delivery presses=2 lifts=2 active=0 pending=0 refused=0 retries=0\n'
        down = up.replace('lifts=2 active=0', 'lifts=1 active=1')
        self.assertEqual(list(parse(down + '[  99.7]: ' + up + up))[0][1], 'PASS')
        self.assertEqual(list(parse(up.replace('=2', '=0')))[0][1], 'INFO')
        for text in (down, up + down, up.replace('pending=0', 'pending=1'), up.replace('lifts=2', 'lifts=3'),
                     up.replace('refused=0 retries=0', 'refused=1 retries=1'), up.replace('active=0', 'active=?')):
            self.assertEqual(list(parse(text))[0][1], 'PARTIAL', text)

    def test_read_ahead_requires_matching_cache_history(self):
        parse = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['observer_ufs_ahead']
        prefix = 'NX769J UFS RO '
        def pair(n):
            return (prefix + f'cache slots=4096 physical={16384*n} singles={100*n} hits={10*n} rejected=0\n',
                    prefix + f'ahead physical={16384*n} bursts={5*n} fetched={10*n} consumed={8*n}\n')
        a, b = pair(1)
        c, d = pair(2)
        e, f = pair(3)
        for bad in (a + b + c + e + f, a + b + e + f, a + b + c + d + c.replace('hits=20', 'hits=8'),
                    a + b + c + d + 'NX769J UFS RO cache slots=4096 physi\n'):
            self.assertEqual(list(parse(bad))[0][1], 'PARTIAL', bad)
        for failed in (a.replace('rejected=0', 'rejected=1') + b,
                       a + b + 'NX769J UFS RO failure OS read=123 status=9\n'):
            self.assertEqual(list(parse(failed))[0][1], 'FAIL', failed)
        self.assertEqual(list(parse(e + f + a + b + c + d + a + b))[0][1], 'INFO')

    def test_apfs_mount_and_binding_do_not_imply_launch(self):
        first = 'apfs_log_op_with_proc:3279: disk3s1 mount-complete volume Rave24A446.D94OS, requested by: kernel_task'
        events = ['NX769J root binding OS dev=1000005 valid=1', 'NX769J root device SystemOS /dev/disk1s1',
                  'NX769J root binding SystemOS dev=1000001 valid=0', 'NX769J root manifest OS valid=1',
                  'NX769J root manifest SystemOS valid=1']
        raw = ''.join(f'[ 34.9]: {line}\n{line}\r\n' for line in [first, *events]).encode()
        raw = raw.replace(b'mount-complete', b'mount-\r\nNX769J WD ACK 1234abcd\r\ncomplete')
        for size in (1, 31, len(raw)):
            stream = ObserverText()
            for i in range(0, len(raw), size):
                stream.console(raw[i:i + size])
            self.assertEqual(list(stream.progress.events.values()), ['APFS mounted disk3s1 Rave24A446.D94OS', *events])

    def test_only_ready_os_can_conflict_with_requested_media(self):
        os = b'97A3EB1A-5218-4936-BC85-9574EC2C8CC9'
        target = b'E3F4AED0-4454-4D5B-833C-E27E99C4F67B'
        wait = (b'Waiting on <dict><key>IOProviderClass</key><string>IOMedia</string>'
                b'<key>IOPropertyMatch</key><dict><key>UUID</key><string>' + target + b'</string></dict></dict>\n')
        volume = b'NativeUfs: OS volume ' + os + b' '
        for first in (True, False):
            stream = ObserverText()
            if first:
                stream.console(wait)
            stream.console(volume.replace(b' OS ', b' SystemOS ') + b'ready\n')
            stream.console(volume + b'still missing after 5 s, window busy 0\n' +
                           volume + b'still missing after 10 s, window busy 1\n' + volume + b'not ready\n')
            self.assertNotIn('OS', stream.progress.ready)
            self.assertNotIn('mismatch', stream.progress.events)
            self.assertEqual(sum('still missing' in msg for msg in stream.progress.events.values()), 1)
            stream.console(volume + b're\r\nNX769J WD ACK 1234abcd\r\nady\n')
            if not first:
                stream.console(wait)
            self.assertEqual(stream.progress.last, f'OS UUID mismatch, requested {target.decode()}, ready {os.decode()}')
        stream = ObserverText()
        stream.console(wait + volume.replace(os, target.lower()) + b'ready\n')
        self.assertNotIn('mismatch', stream.progress.events)

    def test_ufs_failures_keep_the_stage_and_reason(self):
        for failure in ('root bring-up failed: LUN 0 not ready', 'root layout failed: GPT CRC',
                        'no valid root manifest in unixnu (status 2, magic 12345678 90abcdef)',
                        'root preparation failed phase=1 window=2; nothing published',
                        'root publisher stopped at window 0; published=1'):
            stream = ObserverText()
            stream.console(b'NativeUfs: ' + failure.encode() + b'\n')
            self.assertEqual(stream.progress.last, 'NativeUfs ' + failure)
            self.assertFalse(stream.progress.ready)
        stream.console(b'stage=unrelated result=00000000\nUFS ROOT FAILURE: signed root window volume not found\n'
                       b'stage=media publication result=e00002d6\n')
        self.assertEqual(stream.progress.last, 'UFS ROOT FAILURE stage=media publication result=e00002d6')
        stream.console(b'cannot mount root, errno = 5\n')
        self.assertEqual(stream.progress.last, 'root mount failed, errno 5')

    def test_root_panic_retains_uuid_with_interleaved_doubled_text(self):
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']
        uuid = 'E3F4AED0-4454-4D5B-833C-E27E99C4F67B'
        wait = ('Waiting on <dict ID="0"><key>IOProviderClass</key><string ID="1">IOMedia</string>'
                '<key>IOPropertyMatch</key><dict ID="2"><key>UUID</key><string ID="3">' + uuid +
                '</string></dict></dict>\nStill waiting for root device\n')
        panic = 'panic(cpu 0 caller 0x1): Failed to mount root device @IOKitBSDInit.cpp:1001'
        doubled = ''.join(c * 2 for c in panic)
        for cut in (1, 15, 66, len(doubled) - 1):
            raw = BOOT_LEASE.decode() + wait + doubled[:cut] + '\r\nNX769J EARLY panic\r\n' + doubled[cut:] + '\n'
            first, stages = verdicts(raw)[:2]
            self.assertEqual(first[1], 'FAIL')
            self.assertIn(panic, first[2])
            self.assertIn('waiting for IOMedia UUID ' + uuid + ' -> still waiting for root device', stages[2])

    def test_security_milestones_require_success_and_survive_split_ack(self):
        lines = (b'FIPSPOST_KEXT fipspost_post:174: PASSED: one test\n'
                 b'corecrypto_kext_start completed successfully\n'
                 b'attempting to load 2 external trust cache modules\n')
        messages = []
        stream = ObserverText(messages.append)
        stream.console(lines)
        self.assertEqual(messages, [])
        data = (b'FIPSPOST_KEXT fipspost_post:229: all tests PASSED (57 ms)\n'
                b'Security policy loaded: AppleImage4 hooks\n'
                b'Security policy loaded: Apple Mobile File Inte\r\nNX769J WD ACK deadbeef\r\ngrity (AMFI)\n'
                b'completed loading external trust cache modules\n')
        for byte in data * 2:
            stream.console(bytes([byte]))
        self.assertEqual(messages, ['XNU: corecrypto POST passed', 'XNU: AppleImage4 policy loaded',
                                    'XNU: AMFI policy loaded', 'XNU: external trust caches loaded'])
        stream.console(b'BSD root: di\r\nNX769J EARLY dropped=0x0000000000000100\r\nsk3s1\n')
        self.assertEqual(stream.progress.last, 'external trust caches loaded')

    def test_offline_first_light_preserves_faults_and_root_wait(self):
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']

        def first(raw):
            return verdicts((BOOT_LEASE + raw).decode())[0][1:]

        log = (b'NX769J EARLY start_first_cpu\r\nDarwin Kernel Version 25.5.0\n'
               b'/System/Library/Extensions\nStill waiting for ro\r\nNX769J WD ACK 01aa45ff\r\not device\n')
        self.assertEqual(first(log), ('PARTIAL', 'still waiting for root device, no user space confirmed'))
        self.assertEqual(first(log + b'BSD root: disk3s1\n'),
                         ('PARTIAL', 'BSD root disk3s1, no user space confirmed'))
        self.assertEqual(first(log + b'\r\nNX769J EARLY early exception ESR=1\r\n'),
                         ('FAIL', 'early exception ESR=1'))
        self.assertEqual(first(log + b'\r\nNX769J EARLY panic\r\nNX769J WCN pins status=0\n'),
                         ('FAIL', 'panic'))
        state, error = first(log + b'panic(c\r\nNX769J EARLY panic\r\npu 0 caller 0x1): fault\n')
        self.assertEqual(state, 'FAIL')
        self.assertIn('panic(cpu 0 caller 0x1): fault', error)


@unittest.skipUnless(importlib.util.find_spec('serial'), 'pyserial is required for CDC capture')
class MarkerCaptureTest(unittest.TestCase):
    ui_loop = b''.join(f'NX769J exit pid={pid} name=SpringBoard status=0x5 reason=2/0x5\n'.encode()
                       for pid in (30, 199, 225))

    def test_watchdog_time_includes_enumeration_and_root_timeout(self):
        main = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['main']
        for build, options, seconds in [('24A446', ['--watchdog'], 120), ('24A446', [], 90),
                                        ('24A446', ['--early', '--watchdog', '--watchdog-until-fault'], 145),
                                        ('20F66', ['--watchdog'], 90),
                                        ('24A446', ['--watchdog', '--seconds', '30'], 30)]:
            argv = ['probe', '--usb-id', '1209:316d', '--build', build, '--out', 'unused', *options]
            capture = Mock(return_value=0)
            with self.subTest(argv=argv), patch.object(sys, 'argv', argv), patch.dict(main.__globals__, capture=capture):
                self.assertEqual(main(), 0)
                self.assertEqual(capture.call_args.args[3], seconds)

    def test_phone_profile_needs_matching_serial_and_split_marker(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM12', serial_number='NX769J-24A446')
        with patch.dict(capture.__globals__, usb_ports=lambda: [port]), patch.object(serial, 'Serial') as opened:
            opened.return_value.in_waiting = 128
            for build, expected in [('24A446', 0), ('20F66', 1)]:
                with self.subTest(build=build), tempfile.TemporaryDirectory() as tmp:
                    marker = f'NX769J XNU {build} kernel_bootstrap_thread irqs on'.encode('ascii')
                    opened.return_value.read.side_effect = [marker[:13], marker[13:], serial.SerialException('end')]
                    self.assertEqual(capture((port.vid, port.pid), None, Path(tmp) / 'log', 1, build='24A446'), expected)
            port.serial_number = 'NX769J-20F66'
            opened.reset_mock()
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(capture((port.vid, port.pid), None, Path(tmp) / 'log', .01, build='24A446'), 1)
                opened.assert_not_called()

    def test_capture_byte_limit_is_enforced(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        g = capture.__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446')
        with tempfile.TemporaryDirectory() as tmp,             patch.dict(g, usb_ports=lambda: [port]),             patch.object(g['serial'], 'Serial') as opened:
            opened.return_value.in_waiting = 128
            opened.return_value.read.side_effect = [b'abcdefgh']
            destination = Path(tmp) / 'limited'
            self.assertEqual(capture(g['CDC'], None, destination, 2, max_bytes=5), 1)
            self.assertEqual(destination.read_bytes(), b'abcde')
        with self.assertRaises(ValueError):
            capture(g['CDC'], None, Path('unused'), 1, max_bytes=0)

    def test_early_handoff_does_not_satisfy_bootstrap(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        g = capture.__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446')
        marker = g['EARLY_MARKER']
        with patch.dict(g, usb_ports=lambda: [port]), patch.object(g['serial'], 'Serial') as opened:
            opened.return_value.in_waiting = 128
            for early, text, expected in [(True, marker, 0), (False, marker, 1), (True, marker[:-1], 1),
                                          (True, marker + b'\r\nNX769J EARLY early exception ESR=0x1\r\n', 1)]:
                with self.subTest(early=early, text=text), tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'capture'
                    opened.return_value.read.side_effect = [*(bytes([b]) for b in text), OSError('end')]
                    self.assertEqual(capture(g['CDC'], None, path, 2, build='24A446', early=early), expected)
                    self.assertEqual(path.read_bytes(), text)
            for options in [dict(early=True), dict(early=True, build='20F66'), dict(verify_return=True),
                            dict(watchdog=True, watchdog_acks=20),
                            dict(watchdog=True, verify_return=True, watchdog_acks=0),
                            dict(early=True, build='24A446', require_xnu_marker=True)]:
                with self.assertRaises(ValueError):
                    capture(g['CDC'], None, Path('unused'), 1, **options)

    def test_early_failure_prefers_panic_text_even_on_lost_link(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                               location='1-2.2')
        panic = 'panic(cpu 0 caller 0xfffffff007c20478): image4 interface not available @kern_trustcache.c:592'
        pairs = ''.join(c * 2 for c in panic).encode() + b'\n\n'
        for stage, text, expected in [('panic', pairs, panic), ('panic', b'', 'panic'),
                                      ('early exception ESR=0x1', b'', 'early exception ESR=0x1')]:
            messages = []
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [port], report=messages.append, EDL_OBSERVATION_WINDOW=0), \
                    patch.object(g['serial'], 'Serial') as opened:
                data = g['EARLY_MARKER'] + b'\r\nNX769J EARLY ' + stage.encode() + b'\r\n' + text
                opened.return_value.write.side_effect = len
                opened.return_value.in_waiting = 17
                opened.return_value.read.side_effect = [*(data[i:i+17] for i in range(0, len(data), 17)),
                                                        OSError('end')]
                path = Path(tmp) / 'capture'
                self.assertEqual(g['capture'](g['CDC'], None, path, 2, build='24A446', early=True,
                                              watchdog=True, verify_return=True), 1)
                self.assertIn('Boot failed: ' + expected, messages)
                self.assertIn('Watchdog return was not verified.', messages)
                self.assertEqual(path.read_bytes(), data)

    def test_cpu1_frames_may_split_the_irq_marker_and_panic(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        marker = g['XNU_MARKERS']['24A446']
        split = marker.index(b' irqs')
        panic = b'panic(cpu 0 caller 0xffff): fault'
        notice = b'\r\nNX769J EARLY panic\r\n'
        ack = b'\r\nNX769J WD ACK abcdef01\r\n'
        data = marker[:split] + notice + marker[split:] + b'\r\n' + panic[:4] + ack + panic[4:] + b'\n'
        for chunk in (1, 2, 7, 64, len(data)):
            stream = g['ObserverText']()
            text = b''.join(stream.console(data[i:i+chunk]) for i in range(0, len(data), chunk))
            self.assertEqual(text, marker + b'\r\n' + panic + b'\n')
        stream = g['ObserverText']()
        self.assertEqual(stream.console(b'\r\nNX769J WD ACK invalid\r\nmore'), b'\r\nNX769J WD ACK invalid\r\nmore')
        self.assertTrue(stream.console(b'\r\nNX769J EARLY ' + b'A' * 5000).endswith(b'A' * 5000))

        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446')
        messages = []
        with tempfile.TemporaryDirectory() as tmp, patch.dict(g, usb_ports=lambda: [port], report=messages.append), \
                patch.object(g['serial'], 'Serial') as opened:
            raw = g['BOOT_LEASE'] + data
            opened.return_value.in_waiting = 7
            opened.return_value.read.side_effect = [*(raw[i:i+7] for i in range(0, len(raw), 7)), OSError('end')]
            path = Path(tmp) / 'capture'
            self.assertEqual(g['capture'](g['CDC'], None, path, 2, build='24A446', early=True), 1)
            self.assertIn('Received ' + marker.decode(), messages)
            self.assertIn('Boot failed: ' + panic.decode(), messages)
            self.assertEqual(path.read_bytes(), raw)

    def test_unfed_boot_lease_never_writes_to_cdc(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                               location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        for elapsed, marker, expected in [(45.1, g['BOOT_LEASE'], 0), (15.1, g['BOOT_LEASE'], 1),
                                          (45.1, g['EARLY_MARKER'], 1)]:
            now = [10.0]
            packets = [marker[:12], marker[12:]]

            def read(_size):
                if packets:
                    return packets.pop(0)
                now[0] += elapsed
                raise OSError('reset')

            with self.subTest(elapsed=elapsed, marker=marker), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [port] if packets else [edl]), \
                    patch.object(g['serial'], 'Serial') as opened, \
                    patch('time.monotonic', side_effect=lambda: now[0]):
                opened.return_value.in_waiting = 128
                opened.return_value.read.side_effect = read
                path = Path(tmp) / 'capture'
                self.assertEqual(g['capture'](g['CDC'], None, path, 80, build='24A446', early=True,
                                              verify_unfed=True, location='1-2.2'), expected)
                opened.return_value.write.assert_not_called()
                self.assertEqual(path.read_bytes(), marker)
                with self.assertRaises(ValueError):
                    g['capture'](g['CDC'], None, path, 80, watchdog=True, build='24A446', early=True,
                                 verify_unfed=True)

    def test_watchdog_must_return_at_same_usb_location_after_last_ack(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        g = capture.__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                               location='1-2.2:1.0')
        for path, elapsed, acks, result in [('1-2.2', 15.3, None, 0), ('1-2.1', 15.3, None, 1),
                                            ('1-2.2', 2, None, 1), ('1-2.2', 15.5, 20, 0)]:
            goal = acks or 4
            edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location=path)
            now = [10.0]
            packets = []

            def write(data):
                packets.append(data)
                return len(data)

            def read(_size):
                if len(packets) == goal and now[0] == 10 + 3 * goal:
                    now[0] += elapsed
                    raise OSError('ClearCommError')
                now[0] += 3
                return g['EARLY_MARKER'] + b'\r\nNX769J WD ACK ' + packets[-1][-9:-1] + b'\r\n'

            with self.subTest(path=path, elapsed=elapsed, acks=acks), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [edl] if packets else [port]), \
                    patch.object(g['serial'], 'Serial') as opened, \
                    patch('time.monotonic', side_effect=lambda: now[0]), \
                    patch('time.sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
                opened.return_value.in_waiting = 128
                opened.return_value.write.side_effect = write
                opened.return_value.read.side_effect = read
                self.assertEqual(capture(g['CDC'], None, Path(tmp) / 'log', 80, watchdog=True,
                                         build='24A446', early=True, verify_return=True,
                                         watchdog_acks=acks, location='1-2.2'), result)
                self.assertEqual(len(packets), goal)
                self.assertTrue(all(packet.startswith(b'NX769J WD FEED ') for packet in packets))

    def test_until_fault_verifies_a_new_feed_then_keeps_the_panic_tail(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        cdc = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                              location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        cases = [(b'\r\nNX769J EARLY panic\r\n', b'panic(cpu 0 caller 0x1): root failed\n', 'root failed'),
                 (b'panic(cpu 0 caller 0x1): ', b'bad root\n', 'bad root'),
                 (b'\r\nNX769J EARLY early exception ESR=1\r\n', b'', 'early exception ESR=1'),
                 (self.ui_loop, b'', None),  # The UI stop policy is opt-in.
                 (b'Still waiting for root device\n', b'', None)]
        for notice, tail, fault in cases:
            sent, received, messages = [], [], []
            now = [0.0]
            goal = 2 if fault else 5

            def write(data):
                sent.append(data)
                return len(data)

            def read(_size):
                if len(received) == goal:
                    received.append(tail)
                    return tail
                if len(received) > goal:
                    now[0] += 15.4
                    raise OSError('watchdog')
                now[0] += 3
                body = g['BOOT_LEASE'] + notice if not received else b''
                received.append(body + b'\r\nNX769J WD ACK ' + sent[-1][-9:-1] + b'\r\n')
                return received[-1]

            with self.subTest(notice=notice), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [edl] if now[0] > 20 else [cdc], report=messages.append), \
                    patch.object(g['serial'], 'Serial') as opened, patch('time.monotonic', side_effect=lambda: now[0]), \
                    patch('time.sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
                opened.return_value.in_waiting = 1024
                opened.return_value.write.side_effect = write
                opened.return_value.read.side_effect = read
                output = Path(tmp) / 'log'
                rc = g['capture'](g['CDC'], None, output, 40, watchdog=True, build='24A446', early=True,
                                  until_fault=True, location='1-2.2')
                self.assertEqual(rc, int(bool(fault)))
                self.assertEqual(len(sent), goal)
                self.assertEqual(output.read_bytes(), b''.join(received))
                self.assertEqual('Fresh post-fault watchdog ACK verified.' in messages, bool(fault))
                self.assertTrue(any('05c6:9008 on USB 1-2.2' in msg for msg in messages))
                if fault:
                    self.assertTrue(any(msg.startswith('Boot failed: ') and fault in msg for msg in messages))
                else:
                    self.assertIn('Capture budget reached. Reserving time for 9008.', messages)

    def test_edl_on_fault_drains_the_panic_and_keeps_the_watchdog_fallback(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        cdc = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                              location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        for mode in ('ready', 'silent', 'short', 'short-go', 'missing-header', 'busy-ui'):
            ui = mode == 'busy-ui'
            sent, received, messages, now = [], [], [], [0.0]
            prepare = b'NX769J EDL PREPARE\n'
            go = b'NX769J EDL GO 0123456789abcdef\n'

            def write(data):
                sent.append(data)
                if data == go and mode == 'short-go':
                    return len(data) - 1
                if data == prepare:
                    self.assertGreaterEqual(now[0], 7.0)
                    if mode == 'short':
                        return 1
                return len(data)

            def read(_size):
                if len(received) < 2:
                    now[0] += 3
                    data = b'\r\nNX769J WD ACK ' + sent[-1][-9:-1] + b'\r\n'
                    if not received:
                        marker = b'' if mode == 'missing-header' else BOOT_LEASE
                        data = marker + (self.ui_loop if ui else b'\r\nNX769J EARLY panic\r\n') + data
                elif len(received) == 2:
                    now[0] += 0.4
                    data = (b'busy\n' if ui else b'panic(cpu 0 caller 0x1): bad root\n')
                    data += b'NX769J EDL READY 1111111111111111\r\n'
                elif go in sent or now[0] >= 21.3:
                    raise OSError('detached')
                else:
                    now[0] += 0.2
                    data = b'busy\n' if ui else b''
                    if (ui or mode in ('ready', 'short-go')) and prepare in sent:
                        data = b'56789abcdef\r\n' if received[-1].endswith(b'01234') else b'\r\nNX769J EDL READY 01234'
                received.append(data)
                return data

            def ports():
                return [edl] if go in sent or now[0] >= 21.3 else [cdc]

            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=ports, report=messages.append), \
                    patch.object(g['serial'], 'Serial') as opened, patch('time.monotonic', side_effect=lambda: now[0]):
                opened.return_value.in_waiting = 1024
                opened.return_value.write.side_effect = write
                opened.return_value.read.side_effect = read
                output = Path(tmp) / 'log'
                rc = g['capture'](g['CDC'], None, output, 55, watchdog=True, build='24A446', early=True,
                                  until_fault=True, location='1-2.2', edl_on_fault=True, edl_on_ui_loop=ui)
                self.assertEqual(rc, 1)  # Recovery never changes the fault result.
                if ui:
                    self.assertIn('UI restart loop observed. Waiting for a new watchdog exchange.', messages)
                    self.assertIn('Fresh post-fault watchdog ACK verified.', messages)
                    self.assertTrue(any(line.startswith('Boot failed: SpringBoard exited') for line in messages))
                opened.assert_called_once()
                self.assertEqual(output.read_bytes(), b''.join(received))
                self.assertEqual(sum(w.startswith(b'NX769J WD FEED ') for w in sent), 2)
                self.assertEqual(prepare in sent, mode != 'missing-header')
                self.assertEqual([w for w in sent if b' GO ' in w], [go] if ui or mode in ('ready', 'short-go') else [])
                self.assertTrue(any('05c6:9008 on USB 1-2.2' in line for line in messages))
                self.assertEqual(any('after CDC-EDL GO' in msg for msg in messages), ui or mode == 'ready')
                self.assertEqual('Watchdog return was not verified.' in messages, mode == 'short-go')
                self.assertEqual(any('Lease-timed' in msg for msg in messages), mode in ('silent', 'short', 'missing-header'))

    def test_recovery_requires_ordered_events_and_unambiguous_writes(self):
        verify = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['watchdog_return']
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        for go, loss, arrival, known, expected in [
                (11, 11.1, 11.5, True, True), (11, 10.9, 11.5, True, False),
                (11, 11.1, 11.5, False, False), (None, 12, 25, True, False),
                (None, 25, 25.4, True, True), (None, 25, 25.4, False, False)]:
            with self.subTest(go=go, loss=loss, known=known), patch('time.monotonic', return_value=arrival), \
                    patch.dict(verify.__globals__, usb_ports=lambda: [edl], report=Mock()):
                self.assertEqual(verify('1-2.2', 10, 64, absent_at=1, link_loss=loss,
                                        requested=go, timing_known=known), expected)

    def test_reboot_capture_is_separate_unfed_and_cannot_turn_failure_into_success(self):
        verify = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['watchdog_return']
        cdc = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                              location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        capture = Mock(return_value=0)
        ports = Mock(side_effect=[[cdc], [], [cdc], [cdc], [edl]])
        with patch.dict(verify.__globals__, usb_ports=ports, report=Mock(), capture=capture), \
                patch('time.monotonic', return_value=1), patch('time.sleep'):
            self.assertFalse(verify('1-2.2', 0, 60, link_loss=0.2, absent_at=0, reboot_output=Path('next.cdc')))
            capture.assert_called_once_with((0x1209, 0x316d), 'COM20', Path('next.cdc'), 12,
                                            build='24A446', early=True, location='1-2.2')

    def test_reboot_via_new_cdc_extends_only_passive_observation(self):
        verify = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['watchdog_return']
        cdc = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                              location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        for mode in ('reboot', 'stale', 'other-path', 'two-boots', 'quick'):
            messages, now = [], [0.0]

            def ports():
                if mode == 'stale':
                    return [cdc]
                if mode == 'quick':
                    return [] if now[0] < 1 else [cdc] if now[0] < 2 else [edl]
                if now[0] < 45 or (mode == 'two-boots' and 70 <= now[0] < 80):
                    return []
                return [edl] if mode == 'reboot' and now[0] >= 90 else [cdc]

            cdc.location = '1-2.1' if mode == 'other-path' else '1-2.2:1.0'
            with self.subTest(mode=mode), patch.dict(verify.__globals__, usb_ports=ports, report=messages.append), \
                    patch('time.monotonic', side_effect=lambda: now[0]), \
                    patch('time.sleep', side_effect=lambda dt: now.__setitem__(0, now[0] + dt)), \
                    patch.object(verify.__globals__['serial'], 'Serial') as serial:
                self.assertFalse(verify('1-2.2', 0, 60, requested=0.1, link_loss=0.2, absent_at=0))
                serial.assert_not_called()
                self.assertEqual(sum('New 24A446 CDC' in m for m in messages),
                                 int(mode in ('reboot', 'two-boots', 'quick')))
                self.assertEqual(any('Not a direct return' in m for m in messages), mode in ('reboot', 'quick'))
                self.assertAlmostEqual(now[0], {'quick': 2, 'reboot': 90, 'two-boots': 100}.get(mode, 60), delta=.3)

    def test_bcl_low_requires_distinct_consistent_readings(self):
        stream = ObserverText()
        row = b'NX769J BCL sid=7 state=valid rev=4 param=47 en=80 irq=10 raw=41 mv=3238 errors=0\n'
        def sample(sec, data=row):
            stream.console(f'[  {sec}.001234]: '.encode() + data + data)
        sample(5)
        sample(5)
        sample(10, row.replace(b'3238', b'3012'))
        sample(15)
        sample(20, row.replace(b'41 mv=3238', b'47 mv=3537'))
        sample(25)
        self.assertIsNone(stream.progress.supply_low)
        sample(30)
        self.assertEqual(stream.progress.supply_low, 3238)
        self.assertEqual(stream.progress.supply_min, 3238)
        self.assertIsNone(stream.progress.supply_trip)

    def test_bcl_clock_legacy_wrap_and_explicit_microseconds(self):
        row = b'NX769J BCL sid=7 state=valid rev=4 param=47 en=80 irq=10 raw=41 mv=3238 errors=0'
        def sample(stream, stamp, suffix=b''):
            data = b'[  ' + stamp + b']: ' + row + suffix + b'\r\n' + row + suffix + b'\n'
            for i in range(0, len(data), 13):
                stream.console(data[i:i + 13])
            return stream.progress.supply_last_us
        old = ObserverText()
        self.assertEqual(sample(old, b'158.1002880'), 158_000_000 + 1002880 * 19 * 10 // 192)
        self.assertEqual(sample(old, b'158.1010526'), 158_999_999)
        self.assertEqual(sample(old, b'159.000000'), 159_000_000)
        self.assertEqual(sample(old, b'162.999999'), 162_989_582)
        self.assertIsNone(old.progress.supply_low)
        self.assertEqual(sample(old, b'162.1002880'), 162_992_433)
        self.assertEqual(old.progress.supply_low, 3238)
        new = ObserverText()
        for stamp in (b'158.1010527', b'158.0000000', b'158.99999', b'158.9999999'):
            self.assertIsNone(sample(new, stamp))
        self.assertIsNone(sample(new, b'158.1002880', b' clock=us'))
        self.assertEqual(sample(new, b'158.999999', b' clock=us'), 158_999_999)
        self.assertEqual(sample(new, b'159.000000', b' clock=us'), 159_000_000)
        self.assertEqual(sample(new, b'158.999999', b' clock=us'), 159_000_000)
        self.assertIsNone(new.progress.supply_low)

    def test_only_current_bcl_trip_stops_a_supervised_run(self):
        stream = ObserverText()
        stream.console(b'NX769J PON i=33 state=6 event=10 data=0440\nNX769J BCL sid=1 state=no-adc rev=4\n')
        for row in (b'NX769J BCL trip sid=1 levels=0', b'NX769J BCL trip sid=5 levels=2',
                    b'NX769J BCL trip sid=7 levels=8', b'ignored NX769J BCL trip sid=1 levels=4'):
            stream.console(row + b'\n')
        self.assertIsNone(stream.progress.supply_trip)
        for byte in (b'[   35.123456]: NX769J BCL trip sid=7 lev\r\nNX769J WD ACK 01234567\r\nels=2\n'
                     b'NX769J BCL trip sid=1 levels=4\nNX769J BCL sid=7 state=valid rev=4\n'):
            stream.console(bytes([byte]))
        self.assertEqual(stream.progress.supply_trip, (7, 2))

    def test_thermal_rows_survive_fragmentation_and_a_cooler_sample(self):
        stream = ObserverText()
        raw = (b'[   31.222111]: NX769J THERM n=1 deciC=500,60\r\nNX769J WD ACK 01234567\r\n0,400,853 gpu=500 retry=0\n'
               b'NX769J THERM n=1 deciC=500,600,400,853 gpu=500 retry=0\n'
               b'ignored NX769J THERM n=2 deciC=500,600,400,991 gpu=500 retry=0\n'
               b'NX769J THERM n=2 deciC=500,600,400,471 gpu=500 retry=0\n')
        for byte in raw:
            stream.console(bytes([byte]))
        self.assertEqual(stream.progress.temperature_peak, (853, 1))
        self.assertEqual(stream.progress.temperature_sequence, 2)
        self.assertFalse(stream.progress.temperature_incomplete)
        stream.console(b'NX769J THERM n=3 deciC=500,600,-401,401 gpu=500 retry=2\n')
        self.assertTrue(stream.progress.temperature_incomplete)

    def test_normal_end_requires_both_markers_and_an_explicit_request(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        cdc = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                              location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        prepare = b'NX769J EDL PREPARE\n'
        go = b'NX769J EDL GO 0123456789abcdef\n'
        for mode in ('busy', 'default', 'no-irq', 'no-lease', 'late-fault', 'no-ready', 'thermal', 'bcl', 'low'):
            sent, received, messages, now = [], [], [], [0.0]

            def read(_size):
                if len(received) < 2:
                    now[0] += 3
                    data = b'\r\nNX769J WD ACK ' + sent[-1][-9:-1] + b'\r\n'
                    if not received:
                        data = (b'' if mode == 'no-lease' else BOOT_LEASE) + (
                            b'' if mode == 'no-irq' else g['XNU_MARKERS']['24A446'] + b'\n') + data
                    elif mode == 'low':
                        data += b'NX769J BCL low sid=7 mv=3238 samples=4\n'
                    elif mode == 'bcl':
                        data += b'NX769J BCL trip sid=1 levels=5\n'
                    elif mode == 'thermal':
                        data += b'NX769J THERM n=1 deciC=500,600,400,810 gpu=850 retry=0\n'
                    elif mode == 'late-fault':
                        data += b'\r\nNX769J EARLY panic\r\n'
                elif go in sent or now[0] >= 21.4:
                    raise OSError('detached')
                else:
                    now[0] += .2
                    data = b'busy\n'
                    if prepare in sent and mode in ('busy', 'thermal', 'bcl', 'low'):
                        data = b'\r\nNX769J EDL READY 0123456789abcdef\r\n'
                received.append(data)
                return data

            def ports():
                return [edl] if go in sent or now[0] >= 21.4 else [cdc]

            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=ports, report=messages.append), \
                    patch.object(g['serial'], 'Serial') as opened, patch('time.monotonic', side_effect=lambda: now[0]):
                opened.return_value.in_waiting = 1024
                opened.return_value.write.side_effect = lambda data: sent.append(data) or len(data)
                opened.return_value.read.side_effect = read
                output = Path(tmp) / 'log'
                rc = g['capture'](g['CDC'], None, output, 90 if mode in ('thermal', 'bcl', 'low') else 31,
                                  watchdog=True, build='24A446', early=True, until_fault=True, location='1-2.2',
                                  edl_at_end=mode != 'default', edl_on_fault=True,
                                  thermal_stop_c=85 if mode == 'thermal' else None)
                self.assertEqual(rc, int(mode in ('no-lease', 'late-fault', 'thermal', 'bcl', 'low')))
                if mode == 'low':
                    self.assertIn('Power stop requested: BCL SID7 sustained low reading 3238 mV', messages)
                if mode == 'bcl':
                    self.assertIn('Power stop requested: BCL SID1 level bits 0x5', messages)
                    self.assertEqual(len([w for w in sent if b' FEED ' in w]), 2)
                if mode == 'thermal':
                    self.assertIn('Thermal stop requested: TSENS sample 1 reached 85.0 C', messages)
                    self.assertEqual(len([w for w in sent if b' FEED ' in w]), 2)
                self.assertEqual(output.read_bytes(), b''.join(received))
                opened.assert_called_once()
                self.assertEqual(prepare in sent, mode in ('busy', 'no-ready', 'thermal', 'bcl', 'low'))
                self.assertEqual([w for w in sent if b' GO ' in w], [go] if mode in ('busy', 'thermal', 'bcl', 'low') else [])
                self.assertEqual(any('after CDC-EDL GO' in line for line in messages), mode in ('busy', 'thermal', 'bcl', 'low'))
                self.assertTrue(any('05c6:9008 on USB 1-2.2' in line for line in messages))

    def test_until_fault_reports_disconnect_without_claiming_a_timed_reset(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        cdc = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                              location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        messages = []
        with tempfile.TemporaryDirectory() as tmp, patch.dict(g, report=messages.append, EDL_OBSERVATION_WINDOW=0.1,
                usb_ports=Mock(side_effect=[[cdc], [edl]])), patch.object(g['serial'], 'Serial') as opened:
            opened.return_value.in_waiting = 128
            opened.return_value.write.side_effect = len
            opened.return_value.read.side_effect = [g['BOOT_LEASE'], OSError('disconnected')]
            output = Path(tmp) / 'log'
            self.assertEqual(g['capture'](g['CDC'], None, output, 145, watchdog=True, build='24A446',
                                          early=True, until_fault=True), 1)
            self.assertTrue(any('05c6:9008 on USB 1-2.2 after CDC loss' in msg for msg in messages))
            self.assertIn('Watchdog return was not verified.', messages)
            self.assertEqual(output.read_bytes(), g['BOOT_LEASE'])

    def test_until_fault_requires_early_console_and_its_own_stop_policy(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        default = dict(build='24A446', early=True, watchdog=True, seconds=145, until_fault=True)
        with patch.dict(g, usb_ports=Mock(side_effect=AssertionError('unexpected USB access'))):
            for change in (dict(early=False), dict(watchdog=False), dict(verify_unfed=True),
                           dict(build='20F66'), dict(seconds=25), dict(watchdog_acks=1),
                           dict(edl_at_end=True), dict(edl_at_end=True, until_fault=False, location='1-2.2'),
                           dict(edl_on_ui_loop=True, location='1-2.2'),
                           dict(edl_on_fault=True), dict(edl_on_fault=True, until_fault=False, location='1-2.2')):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    g['capture'](g['CDC'], None, Path('unused'), **(default | change))

    def test_never_feed_edl_or_unknown_serial(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        port = SimpleNamespace(device='COM1', vid=0x1209, pid=0x316d, serial_number='other')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(capture.__globals__, usb_ports=lambda: [port]), \
                patch.object(capture.__globals__['serial'], 'Serial') as opened:
            path = Path(tmp) / 'capture.bin'
            for identity in [(0x05c6, 0x9008), (1, 2)]:
                with self.assertRaises(ValueError):
                    capture(identity, 'COM1', path, 1, watchdog=True)
            self.assertEqual(capture((port.vid, port.pid), None, path, 0.02, watchdog=True), 1)
            opened.assert_not_called()
            self.assertFalse(path.exists())

    def test_disconnect_fails_even_with_marker_and_ack(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(device='COM3', vid=0x1209, pid=0x316d, serial_number='NX769J-20F66')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(capture.__globals__, usb_ports=lambda: [port]), \
                patch.object(serial, 'Serial') as opened, patch('secrets.token_hex', return_value='abc12345'):
            path = Path(tmp) / 'capture.bin'
            data = capture.__globals__['XNU_MARKER'] + b'\r\nNX769J WD ACK abc12345\r\n'
            opened.return_value.write.side_effect = len
            opened.return_value.in_waiting = 100
            opened.return_value.read.side_effect = [data, serial.SerialException('disconnected')]
            self.assertEqual(capture((port.vid, port.pid), None, path, 1, True, True), 1)
            self.assertEqual(path.read_bytes(), data)
            opened.return_value.write.assert_called_once_with(b'NX769J WD FEED abc12345\n')

    def test_windows_open_purge_precedes_first_transmit(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM12')
        marker = capture.__globals__['XNU_MARKER']

        class WinPort:
            def __init__(self, port=None, **kwargs):
                self.port = port
                self.buffer = bytearray()
                self.is_open = False
                self._dtr = True
                if port is not None:
                    self.open()

            def open(self):
                self.is_open = True
                self.dtr = self._dtr
                self.buffer.clear()  # serialwin32 purges RX after applying its DCB

            @property
            def dtr(self):
                return self._dtr

            @dtr.setter
            def dtr(self, value):
                self._dtr = value
                if value and self.is_open:
                    self.buffer.extend(marker)

            @property
            def in_waiting(self):
                return len(self.buffer)

            def read(self, size):
                if not self.buffer:
                    raise serial.SerialException('disconnected')
                data = bytes(self.buffer[:size])
                del self.buffer[:size]
                return data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.is_open = False

        with patch.dict(capture.__globals__, usb_ports=lambda: [port]), patch.object(serial, 'Serial', WinPort):
            with tempfile.TemporaryDirectory() as tmp:
                destination = Path(tmp) / 'capture.bin'
                self.assertEqual(capture((port.vid, port.pid), None, destination, 2, True), 0)
                self.assertEqual(destination.read_bytes(), marker)

    def test_only_the_full_marker_qualifies_a_capture(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM12')
        marker = b'NX769J XNU 20F66 kernel_bootstrap_thread irqs on'
        cases = [([b'noise\x00', marker[:8], marker[8:18], marker[18:], b'\r\npanic'], 0),
                 ([marker, b'panic(c', b'pu 7 caller ', b'more data'], 1),
                 ([marker, b'ppaan', b'niicc((ccppuu  77', b'after panic'], 1),
                 ([b'NX769J pani', b'c: test', marker], 1),
                 ([marker[:-1]], 1), ([b'other device output'], 1), ([], 1)]
        with patch.dict(capture.__globals__, usb_ports=lambda: [port]), patch.object(serial, 'Serial') as opened:
            opened.return_value.in_waiting = 1024
            for chunks, expected in cases:
                with self.subTest(chunks=chunks), tempfile.TemporaryDirectory() as tmp:
                    destination = Path(tmp) / 'capture.bin'
                    opened.return_value.read.side_effect = [*chunks, serial.SerialException('disconnected')]
                    self.assertEqual(capture((port.vid, port.pid), None, destination, 2, True), expected)
                    self.assertEqual(destination.read_bytes(), b''.join(chunks))


if __name__ == '__main__':
    unittest.main()
