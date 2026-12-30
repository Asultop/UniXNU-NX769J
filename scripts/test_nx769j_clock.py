"""Exercise the board clock wire format, read-only PMK8550 sampling and calibration."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLOCK = runpy.run_path(str(ROOT / 'scripts/nx769j_clock.py'))


class Clock(unittest.TestCase):
    def test_clock_arithmetic(self):
        cxx = os.environ.get('CXX') or shutil.which('c++')
        if not cxx:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            test = Path(tmp) / 'test.cpp'
            exe = Path(tmp) / 'test'
            test.write_text(r"""
#include <cassert>
#include <cstddef>
#include <cstring>
#include <initializer_list>
#include "firmware/xnup/Nx769jClock.h"
#include "package/keys/Nx769jRtc.h"
int main() {
    static_assert(sizeof(nx_boot_clock)==40 && offsetof(nx_boot_clock,utc_at_sample)==24);
    assert(nx_boot_epoch(2024,1,1,0,0,0,0)==1704067200);
    assert(nx_boot_epoch(2024,2,29,0,0,0,2047)==1709164800);
    assert(nx_boot_epoch(2024,3,1,0,0,0,0)==1709251200);
    assert(nx_boot_epoch(2099,12,31,23,59,59,0)==4102444799ULL);
    assert(nx_boot_epoch(2024,1,1,8,0,0,-480)==1704067200);
    assert(nx_boot_epoch(2024,1,1,0,0,0,60)==1704070800);
    assert(!nx_boot_epoch(2019,1,1,0,0,0,0));
    assert(!nx_boot_epoch(2025,2,29,0,0,0,0));
    assert(!nx_boot_epoch(2025,4,31,0,0,0,0));
    assert(!nx_boot_epoch(2025,0,1,0,0,0,0));
    assert(!nx_boot_epoch(2025,1,0,0,0,0,0));
    assert(!nx_boot_epoch(2025,1,1,0,0,60,0));
    assert(!nx_boot_epoch(2025,1,1,0,0,0,1441));
    nx_boot_clock c{1704067200,123,19200000,2047,NX_TIME_OK,0,0,1};
    uint64_t out=0;
    assert(nx_boot_clock_read(&c,123+38400000,19200000,&out) && out==1704067202);
    assert(!nx_boot_clock_read(&c,122,19200000,&out));
    assert(!nx_boot_clock_read(&c,124,24000000,&out));
    assert(!nx_boot_clock_read(&c,123+301ULL*19200000,19200000,&out));
    assert(!nx_boot_clock_pmic(&c,932,&out));
    assert(nx_boot_clock_pmic(&c,1704067300,&out) && out==1704067300);
    c.rtc_at_sample=900; c.utc_at_sample=1704067200;
    assert(!nx_boot_clock_pmic(&c,899,&out));
    assert(nx_boot_clock_pmic(&c,940,&out) && out==1704067240);
    assert(!nx_boot_clock_pmic(&c,UINT32_MAX,&out));
    c.utc_at_sample=UINT64_MAX;
    assert(!nx_boot_clock_pmic(&c,940,&out));
    using namespace nx769j_rtc;
    const uint32_t seq[]={102,104,105,101,107};
    uint32_t sec=0;
    unsigned n=0,control_reads=0;
    bool fail=false;
    unsigned ctl=0x80;
    auto read=[&](int id,unsigned off,auto *p) {
        assert(id==37);
        if(fail)return false;
        if(off==control) { assert(sizeof(*p)==1);++control_reads;*p=ctl; }
        else { assert(off==counter && sizeof(*p)==4); *p=seq[n++]; }
        return true;
    };
    assert(sample(37,read,sec)==Valid && sec==105 && n==3 && control_reads==2);
    assert(sample(-1,read,sec)==NoRoute && sec==0);
    fail=true;assert(sample(37,read,sec)==Bus);
    fail=false;ctl=0;assert(sample(37,read,sec)==Disabled);
    ctl=0xff;assert(sample(37,read,sec)==Disabled);
    unsigned bad=0;
    assert(sample(37,[&](int,unsigned off,auto *p) {
        *p=off==control?0x80:(bad+=2);return true;
    },sec)==Unstable && bad==10);
    n=0;
    assert(sample(37,[&](int,unsigned off,auto *p) {
        *p=off==control?0x80:(!n++?900:3);return true;
    },sec)==Reset && !sec && n==2);
    assert(sample(37,[&](int,unsigned off,auto *p) {
        *p=off==control?0x80:0;return true;
    },sec)==Invalid && !sec);

    // R296 handset anchor, R313 warm counter and an invalid EFI null date.
    c={0,123,19200000,0,NX_TIME_INVALID,1798301975,172795,1};
    auto expect=[&](Result status,uint32_t raw,const char *source,uint64_t utc,bool valid) {
        auto result=choose(c,status,raw,123+38400000,19200000);
        assert(!strcmp(result.source,source) && result.seconds==utc && result.calibrated==valid);
    };
    expect(Valid,197393,"pmic-offset",1798326573,true);
    expect(Valid,3,"saved-floor",1798301975,false);
    expect(Valid,1798326573,"saved-floor",1798301975,false);
    for (auto result:{NoRoute,Bus,Disabled,Unstable,Invalid,Reset})
        expect(result,0,"saved-floor",1798301975,false);
    c.status=NX_TIME_OK;c.seconds=1798326600;
    expect(Valid,3,"efi",1798326602,true);
    expect(Valid,197393,"efi",1798326602,true);
    c.seconds=1798301900;
    expect(Valid,3,"saved-floor",1798301975,false);
    c.seconds=4102444799;
    c.utc_at_sample=0;c.rtc_at_sample=0;
    expect(Valid,3,"floor",0,false);
    expect(Valid,1798326573,"pmic",1798326573,true);
    c.version=2;
    expect(Valid,1798326573,"floor",0,false);
}
""")
            subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-I', ROOT, test, '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_host_reference(self):
        def row(n):
            s = f'[  45.010]: NX769J RTC n={n} apid=35 status=0 raw={111+n*5} ticks={n*96000000} hz=19200000'
            return CLOCK['sample'](s.encode(), (1799000000+n*5)*10**9, n*5*10**9)
        a, b = row(1), row(2)
        self.assertEqual(CLOCK['reference']([a,b])['raw'],121)
        for field, bad in [('utc_ns',1),('index',1),('apid',32),('raw',115),('ticks',0),
                           ('hz',0),('monotonic_ns',9000000000),('raw',True)]:
            with self.assertRaises(ValueError):
                CLOCK['reference']([a,{**b,field:bad}])
        self.assertIsNone(CLOCK['sample'](b'NX769J RTC invalid',1,1))
        with self.assertRaises(ValueError):
            CLOCK['reference']([a])

        c = row(3)
        self.assertEqual(CLOCK['reference']([a,b,c])['raw'],126)
        self.assertEqual(CLOCK['continuity']([b,c], CLOCK['reference']([a,b]))['samples'],2)
        for field, bad in [('raw', 3), ('apid', 41), ('index', 2), ('ticks', 7),
                           ('monotonic_ns', 0), ('utc_ns', c['utc_ns']+2000000000)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                CLOCK['reference']([a,b,{**c,field:bad}])
        anchor = CLOCK['reference']([a,b])
        for stale in (None, {**anchor,'raw':130}, {**anchor,'utc':anchor['utc']-3}):
            with self.assertRaises(ValueError):
                CLOCK['continuity']([b,c], stale)
        # The post-reset pair can be used for recalibration on its own.
        restart = [{**b,'raw':3}, {**c,'raw':8}]
        with self.assertRaisesRegex(ValueError, 'reset'):
            CLOCK['continuity'](restart,anchor)
        self.assertEqual(CLOCK['reference'](restart)['raw'],8)

    def test_second_boundary_keeps_an_observed_pair(self):
        # A counter tick just before the final sample makes the latest
        # whole-second UTC pair one second worse than the first three.
        def row(index, millis, raw):
            return dict(index=index, apid=51, raw=raw, ticks=millis*19200,
                        hz=19200000, utc_ns=1798000000*10**9+millis*10**6,
                        monotonic_ns=millis*10**6)
        rows = [row(1, 10250, 100), row(2, 15450, 105),
                row(3, 20750, 110), row(4, 25900, 116)]
        anchor = CLOCK['reference'](rows)
        self.assertEqual((anchor['raw'],anchor['utc']), (110,1798000020))
        self.assertEqual(CLOCK['continuity'](rows[2:],anchor)['max_abs_host_minus_rtc_ms'],750)
        with self.assertRaisesRegex(ValueError,'reset'):
            CLOCK['continuity'](rows,anchor)
        # Even a locally plausible step must not cross counter domains.
        domain = CLOCK['START']
        with self.assertRaisesRegex(ValueError,'domain'):
            CLOCK['reference']([row(1,10000,domain-2),row(2,15000,domain+3)])
        with self.assertRaisesRegex(ValueError,'no RTC reference'):
            CLOCK['reference']([row(i,5000*i,100+4*i) for i in range(1,7)])

    def test_host_step_does_not_clear_stale_reference(self):
        def row(n, seconds, delta=0):
            return dict(index=n, apid=51, raw=seconds, ticks=n*96000000,
                        hz=19200000, utc_ns=(1798000000+seconds)*10**9+delta,
                        monotonic_ns=seconds*10**9)
        old = [row(1,100),row(2,105)]
        live = [row(1,1520,-1397080000),row(2,1525,-1397080000)]
        check = CLOCK['compare_boots']
        self.assertEqual(check(old,live),dict(raw_seconds=1415,elapsed_ms=1415000.0,
            host_utc_step_ms=-1397.08,monotonic_minus_raw_ms=0.0))
        with self.assertRaisesRegex(ValueError, 'stale'):
            CLOCK['continuity'](live,dict(CLOCK['reference'](old),utc=1798000106))
        for changes in (dict(apid=52),dict(raw=1),dict(monotonic_ns=0)):
            bad = [{**r, **{k:v+i*(5*10**9 if k=='monotonic_ns' else 5 if k=='raw' else 0)
                             for k,v in changes.items()}} for i,r in enumerate(live)]
            with self.assertRaises(ValueError):
                check(old,bad)

    def test_paired_adt(self):
        build = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-image.py'))
        tree = runpy.run_path(str(ROOT/'scripts/test_nx769j_adt.py'))['fixture']()
        kernel = CLOCK['MARKER'] + b'_armdt_platform_clock_register\0'
        ref = {'board':'nx769j','version':1,'raw':5,'utc':1799000000}
        self.assertEqual(build['add_clock_slot'](tree,b'',None),tree)
        with self.assertRaises(ValueError):
            build['add_clock_slot'](tree,b'',ref)
        for bad in ({**ref,'utc':0},{**ref,'board':'nx789j'},{**ref,'raw':True}):
            with self.assertRaises(ValueError):
                CLOCK['wire'](bad)
        image=build['add_clock_slot'](tree,kernel,ref)
        end,node=build['parse_node'](image,0)
        self.assertEqual(end,len(image))
        props=node['children'][0]['props']
        receipt={'sources':{'Nx769jClock.h':'fixture'}}
        CLOCK['check'](kernel,props,{'clock_reference':ref},receipt)
        for k,r,m in [(kernel,receipt,{}),(kernel,{}, {'clock_reference':ref}),(b'',receipt,{})]:
            with self.assertRaises(ValueError):
                CLOCK['check'](k,props,m,r)
        with self.assertRaises(ValueError):
            build['add_clock_slot'](image,kernel,ref)


if __name__ == '__main__':
    unittest.main()
