"""Offline CPU1 framing and stage arithmetic tests for nx769j_loader_timing.py."""
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT/'scripts/nx769j_loader_timing.py'
TIMING = runpy.run_path(str(TOOL))
decode = TIMING['decode']
HEADER = ('\r\n'+TIMING['START']+'\r\nNX769J WD owner=XNU\r\n').encode()
LOADER = b'NX769J resident loader 24A446\r\n'
PERF = (b'NX769J EFI PERF start_us=34000000 pre_cpu1_us=36000000 total_us=2000000 '
        b'gop_us=90000 draws=24 rows=7990\r\n')
WORK = (b'NX769J EFI WORK crc_us=100000 snapshot_us=200000 parse_us=1000 members_us=120000 '
        b'alloc_us=300000 identity_us=91000 stage_us=871000 map_us=12000 service_us=120000\r\n')
KERNEL = (b'\r\nNX769J WD CPU1 seen=0x0000000000000001\r\nNX769J EARLY start_first_cpu\r\n'
          b'NX769J EARLY arm_init\r\n[   36.574285]:  vm_cache_geometry_colors: 256\n'
          b'[   38.200000]: NX769J UFS XNU owner starting\nNX769J UFS XNU owner starting\n')
RAW = HEADER+LOADER+PERF+WORK+KERNEL
PRE = (b'NX769J EFI PRE dxe_ticks=384000000 fv_ticks=652800000 hz=19200000 '
       b'dxe_us=20000000 dxe_to_fv_us=14000000\r\n')
CURRENT = HEADER+LOADER+PERF+WORK+PRE+KERNEL
ENTRY = (b'NX769J EFI ENTRY entry_ticks=192000000 validated_ticks=211200000 '
         b'handoff_ticks=249600000 shift=524288 packed=112332800\r\n')
WITH_ENTRY = HEADER+LOADER+PERF+WORK+PRE+ENTRY+KERNEL


class Timing(unittest.TestCase):
    def test_timeline(self):
        result = decode(RAW)
        self.assertEqual(result['capture_sha256'],hashlib.sha256(RAW).hexdigest())
        self.assertEqual(result['first_xnu_us'],36_574_285)
        self.assertEqual(result['counter_to_loader_us'],34_000_000)
        self.assertEqual(result['pre_cpu1_to_first_xnu_us'],574_285)
        self.assertEqual(result['loader_total_us'],2_000_000)
        self.assertEqual(result['perf']['gop_us'],90_000)
        self.assertEqual(result['work']['members_us'],120_000)
        self.assertEqual(result['unclassified_loader_us'],95_000)
        self.assertEqual(result['first_xnu_to_end_us'],0)
        self.assertEqual(result['markers']['start_offset'],2)
        self.assertEqual(result['pre_status'],'not_recorded')
        self.assertIsNone(result['counter_to_dxe_us'])
        with self.assertRaisesRegex(ValueError,'PRE is absent'):
            decode(RAW,require_pre=True)

    def test_dxe_to_menu(self):
        result = decode(CURRENT,require_pre=True)
        self.assertEqual(result['pre_status'],'measured')
        self.assertEqual(result['counter_to_dxe_us'],20_000_000)
        self.assertEqual(result['dxe_to_fv_us'],14_000_000)
        self.assertEqual(result['counter_to_loader_us'],34_000_000)
        self.assertEqual(result['pre_cpu1_to_first_xnu_us'],574_285)
        rounded = CURRENT.replace(b'384000000',b'384000001').replace(b'14000000',b'13999999')
        self.assertEqual(decode(rounded)['dxe_to_fv_us'],13_999_999)

    def test_early_entry(self):
        report = decode(WITH_ENTRY,require_entry=True)
        self.assertEqual(report['entry_status'],'measured')
        self.assertEqual(report['counter_to_entry_us'],10_000_000)
        self.assertEqual(report['entry_validation_us'],1_000_000)
        self.assertEqual(report['post_validation_us'],2_000_000)
        self.assertEqual(report['handoff_to_dxe_us'],7_000_000)
        self.assertEqual(report['relocated_bytes'],112332800)
        self.assertEqual(decode(WITH_ENTRY.replace(b'shift=524288',b'shift=0'))['relocated_bytes'],0)
        self.assertEqual(decode(CURRENT)['entry_status'],'not_recorded')
        with self.assertRaisesRegex(ValueError,'ENTRY is absent'):
            decode(CURRENT,require_entry=True)
        for invalid in (WITH_ENTRY+ENTRY,WITH_ENTRY.replace(PRE,b''),WITH_ENTRY.replace(b'524288',b'1'),
                        WITH_ENTRY.replace(b'112332800',b'179441664'),WITH_ENTRY.replace(b'211200000',b'1'),
                        WITH_ENTRY.replace(b'249600000',b'384000001')):
            with self.assertRaises(ValueError):
                decode(invalid,allow_legacy=True)

    def test_reject_corrupt_pre(self):
        for invalid in (CURRENT+PRE, HEADER+LOADER+PRE+PERF+WORK+KERNEL, HEADER+LOADER+PRE+KERNEL,
                        CURRENT.replace(PRE, b'NX769J EFI P\r\n'), CURRENT.replace(b'dxe_us=20000000',b'dxe_us=1'),
                        CURRENT.replace(b'fv_ticks=652800000',b'fv_ticks=111'),
                        CURRENT.replace(b'hz=19200000',b'hz=0'),
                        CURRENT.replace(b'dxe_to_fv_us=14000000',b'dxe_to_fv_us=14000001')):
            with self.subTest(raw=invalid[320:420]), self.assertRaises(ValueError):
                decode(invalid,allow_legacy=True)

    def test_r328_without_pre(self):
        rows = (b'NX769J EFI PERF start_us=35318791 pre_cpu1_us=36184058 total_us=865266 '
                b'gop_us=7017 draws=31 rows=6680\r\n'
                b'NX769J EFI WORK crc_us=303528 snapshot_us=21624 parse_us=160 members_us=303514 '
                b'alloc_us=59 identity_us=201363 stage_us=8702 map_us=13552 service_us=5735\r\n')
        report = decode(HEADER+LOADER+rows+KERNEL.replace(b'36.574285',b'36.218865'))
        self.assertEqual(report['pre_status'],'not_recorded')
        self.assertEqual(report['loader_total_us'],865266)
        self.assertEqual(report['unclassified_loader_us'],12)
        self.assertEqual(report['pre_cpu1_to_first_xnu_us'],34807)
        with self.assertRaisesRegex(ValueError,'missing NX769J DARWINBOOT'):
            decode(rows+KERNEL,allow_legacy=True)

    def test_explicit_bounds_and_echo(self):
        for separator in (b'\n',b'\r\n'):
            raw = RAW.replace(b'\r\n',b'\n').replace(b'\n',separator)
            info = decode(raw,'NX769J EFI PERF','NX769J UFS XNU owner starting')
            self.assertEqual(info['first_xnu_us'],36_574_285)
            self.assertEqual(info['end_us'],38_200_000)
            self.assertEqual(info['first_xnu_to_end_us'],1_625_715)
            self.assertEqual(info['markers']['start_offset'],raw.index(b'NX769J EFI PERF'))

    def test_rounding(self):
        rounded = RAW.replace(b'pre_cpu1_us=36000000',b'pre_cpu1_us=36000001')
        self.assertEqual(decode(rounded)['pre_cpu1_to_first_xnu_us'],574_284)

    def test_refuse_ambiguous_generation_even_outside_bounds(self):
        for change in (RAW,HEADER,LOADER,PERF,WORK,KERNEL,b'NX769J DARWINBOOT 24A446'):
            with self.subTest(extra=change[:20]), self.assertRaises(ValueError):
                decode(RAW+change,'NX769J EFI PERF','vm_cache_geometry_colors:')
        with self.assertRaises(ValueError):
            decode(b'[    9.999999]: old data\n'+RAW)
        with self.assertRaises(ValueError):
            decode(RAW+b'[   39.000000]:  vm_cache_geometry_colors: 256\n')

    def test_truncation_and_reordering(self):
        for raw in (RAW.replace(PERF,b''), RAW.replace(WORK,b''), RAW.replace(PERF+WORK,WORK+PERF),
                    RAW.replace(LOADER,b''), RAW.replace(b'start_first_cpu', b'other'),
                    RAW.replace(PERF+WORK,b'NX769J EFI P\r\n'), RAW.replace(b'24A446',b'20F66'),
                    RAW.replace(b'NX769J EARLY arm_init',b'NX769J EARLY dropped=0x3'),
                    RAW.replace(b'NX769J EFI WORK',b'NX769J EFI WORK dummy=0'),
                    RAW.replace(b'\r\nNX769J EFI WORK',b'NX769J EFI WORK'),
                    RAW[:RAW.index(b'vm_cache_geometry_colors:')+26]):
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                decode(raw,allow_legacy=True)

    def test_invalid_intervals(self):
        for old,new in [(b'rows=7990',b'rows=1'),(b'rows=7990',b'rows=0x1234'),
                        (b'draws=24',b'draws=4294967296'),(b'total_us=2000000',b'total_us=1999998'),
                        (b'crc_us=100000',b'crc_us=2000001'),(b'36.574285',b'35.999999'),
                        (b'map_us=12000',b'alloc_us=12'), (b'gop_us=90000',b'gop_us=-2'),
                        (b'parse_us=1000',b'parse_us=18446744073709551616')]:
            with self.subTest(value=new), self.assertRaises(ValueError):
                decode(RAW.replace(old,new))

    def test_legacy(self):
        raw = HEADER+LOADER+KERNEL
        with self.assertRaisesRegex(ValueError,'no loader timing'):
            decode(raw)
        info = decode(raw,allow_legacy=True)
        self.assertEqual(info['timing'],'unavailable')
        self.assertEqual(info['pre_status'],'unavailable')
        self.assertEqual(info['first_xnu_us'],36_574_285)
        for key in ('perf','work','loader_total_us','pre_cpu1_to_first_xnu_us','counter_to_loader_us'):
            self.assertIsNone(info[key])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/'cdc.raw'
            f.write_bytes(RAW)
            command = [sys.executable,'-B',str(TOOL),str(f),'--start','NX769J resident loader',
                       '--end','NX769J UFS XNU owner starting']
            run = subprocess.run(command,capture_output=True,check=True)
            self.assertEqual(json.loads(run.stdout)['end_us'],38_200_000)
            self.assertEqual(subprocess.run(command+['--require-pre'],capture_output=True).returncode,2)
            f.write_bytes(CURRENT)
            report = subprocess.run(command+['--require-pre'],capture_output=True,check=True)
            self.assertEqual(json.loads(report.stdout)['pre_status'],'measured')
            f.write_bytes(RAW+RAW)
            run = subprocess.run(command,capture_output=True)
            self.assertEqual(run.returncode,2)
            self.assertFalse(run.stdout)

    def test_observer_transport_room(self):
        handoff = (ROOT/'firmware/early-cdc/Handoff.h').read_text()
        observer = (ROOT/'firmware/early-cdc/Observer.c').read_text()
        dwc = (ROOT/'package/usb/Dwc3.h').read_text()
        self.assertIn('char log[3072]',handoff)
        self.assertIn('DWC3_TX_BYTES - dwc3_queued(dev) >= sizeof(h->log) + 128',observer)
        self.assertIn('emit(h->log)',observer)
        self.assertIn('#define DWC3_TX_BYTES 16384u',dwc)
        self.assertLessEqual(len(HEADER),128)
        fields = TIMING['COUNTERS']+TIMING['STAGES']+TIMING['EARLIER']+TIMING['ENTRY_FIELDS']
        headers = b'NX769J EFI PERF\r\nNX769J EFI WORK\r\nNX769J EFI PRE\r\nNX769J EFI ENTRY\r\n'
        maximum = len(headers) + sum(len(key)+22 for key in fields)
        self.assertLessEqual(maximum,1024)
        self.assertLess(len(LOADER)+maximum,3072)

    @unittest.skipUnless(shutil.which('gcc') or shutil.which('cc'), 'host C compiler required')
    def test_actual_loader_encoder(self):
        code = r"""
#include <stdio.h>
#include <assert.h>
#define NX_RESIDENT_FULLSCREEN 1
#include "Nx769jBootLog.h"
#include "Nx769jLoaderProgress.h"
int main(void) {
    char log[3072]="NX769J resident loader 24A446\r\n";
    struct nx_loader_progress p={.first=19200000,.paint_ticks=19200,.draws=20,.rows=5000,
                                 .dxe_ticks=4800000,.dxe_hz=19200000};
    struct nx_entry_time wire = { NX_ENTRY_TIME_TAG, 0, 480000, 960000, 1920000, 19200000,
                                  NX_ABL_GZIP_OFFSET, NX_FAT+NX_FAT_LEGACY };
    wire.check=wire.tag^wire.start^wire.validated^wire.handoff^wire.hz^wire.shift^wire.packed;
    nx_loader_entry_time(&p,&wire,0,wire.packed);
    assert(!p.entry.tag); // An old entry cannot reuse a stale marker.
    for (unsigned i=0;i<8;++i) {
        struct nx_entry_time torn = wire;
        ((unsigned char *)&torn)[8*i] ^= 1;
        nx_loader_entry_time(&p,&torn,wire.tag,wire.packed);
        assert(!p.entry.tag);
    }
    p.dxe_ticks=wire.handoff-1;
    nx_loader_entry_time(&p,&wire,wire.tag,wire.packed);
    assert(!p.entry.tag);
    p.dxe_ticks=4800000;
    nx_loader_entry_time(&p,&wire,wire.tag,wire.packed);
    assert(p.entry.tag);
    for (unsigned i=1;i<16;++i) p.work[i]=i*19200;
    nx_loader_report(log,sizeof(log),&p,19584000,19200000);
    fputs(log,stdout);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/'encoder.c'
            exe=Path(tmp)/'encoder.exe'
            src.write_text(code)
            subprocess.run([shutil.which('gcc') or shutil.which('cc'),'-std=c11','-O2','-Wall','-Werror',
                            '-I',str(ROOT/'firmware/xnup'),'-I',str(ROOT/'package/usb'),str(src),
                            '-o',str(exe)],check=True)
            encoded = subprocess.check_output([str(exe)]).replace(b'\r\r\n',b'\r\n')
            report = decode(HEADER+encoded+KERNEL)
            self.assertEqual(report['counter_to_dxe_us'],250_000)
            self.assertEqual(report['counter_to_entry_us'],25_000)
            self.assertEqual(report['handoff_to_dxe_us'],150_000)
            self.assertEqual(report['dxe_to_fv_us'],750_000)
            self.assertEqual(report['loader_total_us'],20_000)
            self.assertEqual(report['work']['service_us'],4_000)
            self.assertEqual(report['unclassified_loader_us'],7_000)


if __name__ == '__main__':
    unittest.main()
