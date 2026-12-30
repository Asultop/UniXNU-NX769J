#!/usr/bin/env python3
"""Verify the source graph, generated registry and shared lifecycle implementation."""
from pathlib import Path
import copy
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
TOOL=runpy.run_path(str(ROOT/'scripts/nx769j_driver_plan.py'))
SANITIZERS=(['-fsanitize=address,undefined','-fno-omit-frame-pointer','-fno-sanitize-recover=all']
    if os.environ.get('NX769J_DRIVER_SANITIZERS')=='1' else [])

class DriverFrameworkTests(unittest.TestCase):
    def test_power_adapter_ownership(self):
        cc = shutil.which('gcc') or shutil.which('clang')
        cxx = shutil.which('g++') or shutil.which('clang++')
        if not cc or not cxx:
            self.skipTest('C and C++ compilers required')
        with tempfile.TemporaryDirectory() as work:
            for compiler, std, source in [(cc, 'c11', 'Nx769jMemoryPowerContracts.c'),
                                          (cxx, 'c++17', 'Nx769jPowerAdapter.cpp')]:
                exe = Path(work) / (source + '.exe')
                subprocess.run([compiler, *SANITIZERS, '-std=' + std, '-O2', '-Wall', '-Wextra',
                                '-Werror', '-Wno-missing-field-initializers', '-UNDEBUG',
                                ROOT / 'package/tests' / source, '-o', exe], check=True)
                subprocess.run([exe], check=True, timeout=10)

    def test_complete_inventory_and_dependency_masks(self):
        plan=TOOL['resolve'](ROOT/'package/drivers/modules.json')
        self.assertEqual({m['name'] for m in plan['modules']},TOOL['REQUIRED'])
        self.assertFalse(plan['native_bindings_complete'])
        self.assertEqual(plan['migration_order'],['usb','touch','display','memory','storage','gpu','power'])
        usb=next(m for m in plan['modules'] if m['name']=='usb')
        self.assertEqual(usb['depends'],['platform'])
        for module in plan['modules']:
            if module['migration']=='fresh_implementation':
                self.assertTrue(module['deferred'])
                self.assertEqual(module['sources'],[])
                self.assertEqual(module['legacy_archives'],[])
        for m in plan['modules']:self.assertEqual(m['dependency_mask']>>m['index'],0)
        self.assertIn('nx769j_driver_definitions',TOOL['emit'](plan))

    def test_invalid_graphs_refuse_before_build(self):
        good=json.loads((ROOT/'package/drivers/modules.json').read_text())
        cases=[]
        bad=copy.deepcopy(good);bad['modules'][0]['depends']=['battery'];cases.append(bad)
        bad=copy.deepcopy(good);bad['modules'][0]['depends']=['unknown'];cases.append(bad)
        bad=copy.deepcopy(good);bad['modules'].pop();cases.append(bad)
        bad=copy.deepcopy(good);bad['modules'][0]['sources']=['../escape.c'];cases.append(bad)
        bad=copy.deepcopy(good);bad['arch']='arm64';cases.append(bad)
        bad=copy.deepcopy(good);bad['modules'][0]['components']=['InventedComponent'];cases.append(bad)
        bad=copy.deepcopy(good);bad['modules'][0]['native_binding']='implemented';bad['modules'][0].pop('native_adapter');cases.append(bad)
        bad=copy.deepcopy(good);bad['migration_order'][0]='memory';cases.append(bad)
        bad=copy.deepcopy(good)
        next(m for m in bad['modules'] if m['name']=='wifi')['sources']=['package/WifiWorker.cpp'];cases.append(bad)
        bad=copy.deepcopy(good)
        next(m for m in bad['modules'] if m['name']=='wifi')['deferred']=False;cases.append(bad)
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'manifest.json'
            for index,data in enumerate(cases):
                path.write_text(json.dumps(data))
                with self.subTest(index=index),self.assertRaises(ValueError):TOOL['resolve'](path)

    def test_release_admission_and_legacy_noop(self):
        builder=ROOT/'scripts/build-nx769j-driver-framework.py'
        with tempfile.TemporaryDirectory() as name:
            out=Path(name)/'release'
            result=subprocess.run([sys.executable,'-B',str(builder),'--require-bindings','--out',str(out)],
                capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('native adapters pending: adsp, battery',result.stderr)
            self.assertIn('camera',result.stderr)
            self.assertFalse(out.exists())
            env={**os.environ,'XNU_RESIDENT_DRIVERS':'0'}
            result=subprocess.run([sys.executable,'-B',str(builder)],env=env,capture_output=True,text=True,check=True)
            self.assertIn('disabled for the legacy build',result.stdout)

    def test_resident_service_port_identity(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc:self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name)
            for header in ('sys/param.h','sys/systm.h','kern/kalloc.h','kern/task.h',
                           'kern/mach_filter.h','os/refcnt.h'):
                path=work/header
                path.parent.mkdir(exist_ok=True)
                path.touch()
            exe=work/'services.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                '-I',str(work),'-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/tests/Nx769jServicePorts.c'),'-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)

    def test_actual_platform_adapter(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc:self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name);header=work/'pexpert/device_tree.h';header.parent.mkdir()
            header.write_text('typedef const void *DTEntry;\n#define kSuccess 0\nint SecureDTLookupEntry(DTEntry,const char *,DTEntry *);\nint SecureDTGetProperty(DTEntry,const char *,const void **,unsigned *);\n')
            exe=work/'platform.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',str(work),'-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/drivers/Nx769jPlatformAdapter.c'),str(ROOT/'package/tests/Nx769jPlatformAdapter.c'),
                '-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)


            plan=TOOL['resolve'](ROOT/'package/drivers/modules.json')
            # This fixture supplies only platform services. The USB provider
            # and adapter are exercised separately with their production code.
            for module in plan['modules']:
                if module['name']!='platform':module['native_binding']='pending'
            table=work/'table.c';table.write_text(TOOL['emit'](plan))
            bindings=work/'bindings.c';bindings.write_text(TOOL['emit_bindings'](plan,use_pack=False))
            harness=work/'binding.c'
            harness.write_text('''#include "Nx769jDriverManager.h"
#include <assert.h>
static uint64_t now(void *context){(void)context;return 0;}
int main(void){
    struct nx_driver_manager bad={0},good={0};
    struct nx_driver_ops a[32]={0},b[32]={0};
    struct nx_driver_environment env={now,0,0};
    assert(nx769j_drivers_initialize_native(&bad,a,env)==NX_DRIVER_OK);
    assert(nx769j_drivers_start(&bad,nx769j_drivers_profile("all"),100)==NX_DRIVER_UNBOUND);
    assert(bad.active==0 && bad.ready==0);
    assert(nx769j_drivers_initialize_native(&good,b,env)==NX_DRIVER_OK);
    b[1].context=&good;
    assert(nx769j_drivers_initialize_native(&good,b,env)==NX_DRIVER_INVALID);
    assert(b[1].context==&good);
    assert(nx769j_drivers_start(&good,nx769j_drivers_profile("platform"),100)==NX_DRIVER_OK);
    assert(good.ready==1);
    assert(nx769j_drivers_quiesce(&good,100)==NX_DRIVER_OK && !good.active);
    return 0;
}
''')
            linked=work/'native-binding.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror','-DNX_DRIVER_PLATFORM_SERVICES_ONLY',
                '-I',str(work),'-I',str(ROOT/'package/drivers'),str(ROOT/'package/drivers/Nx769jPlatformAdapter.c'),
                str(ROOT/'package/tests/Nx769jPlatformAdapter.c'),str(ROOT/'package/drivers/Nx769jDriverManager.c'),
                str(table),str(bindings),str(harness),'-o',str(linked)],check=True)
            subprocess.run([str(linked)],check=True)

    def test_production_boot_lifecycle(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc:self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name)
            headers={
                'pexpert/pexpert.h':'int PE_parse_boot_argn(const char *,void *,int);\n',
                'kern/clock.h':'#include <stdint.h>\nvoid absolutetime_to_nanoseconds(uint64_t,uint64_t *);\n',
                'mach/mach_time.h':'#include <stdint.h>\nuint64_t mach_absolute_time(void);\n',
                'kern/misc_protos.h':'#include <stdio.h>\n'}
            for path,content in headers.items():
                target=work/path;target.parent.mkdir(exist_ok=True,parents=True);target.write_text(content)
            table=work/'table.c';table.write_text(TOOL['emit'](TOOL['resolve'](ROOT/'package/drivers/modules.json')))
            exe=work/'boot.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',str(work),'-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/drivers/Nx769jDriverBoot.c'),str(ROOT/'package/drivers/Nx769jDriverManager.c'),
                str(table),str(ROOT/'package/tests/Nx769jDriverBoot.c'),'-o',str(exe)],check=True)
            for profile,mode in [('platform','success'),('usb','success'),('all','success'),('default','success'),
                    ('pack','success'),('pack-missing','success'),
                    ('gpu','failure'),('all','dirty'),('unknown','success'),('power','timeout'),('all','stop-timeout')]:
                with self.subTest(profile=profile,mode=mode):
                    result=subprocess.run([str(exe),profile,mode],capture_output=True,text=True,check=True)
                    self.assertIn('done result=',result.stdout)
                    self.assertIn('boot coordinator: admission',result.stdout)
                    if profile=='platform':self.assertIn('outcome=SKIPPED ok=0',result.stdout)
            final=work/'final.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                '-DNX769J_RESIDENT_IO=1','-DNX769J_ORDERLY_EDL=1','-DNX769J_FAN_AUTO=1',
                '-include','stdbool.h','-I',str(work),'-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/drivers/Nx769jDriverBoot.c'),str(ROOT/'package/drivers/Nx769jDriverManager.c'),
                str(table),str(ROOT/'package/tests/Nx769jDriverFinal.c'),'-o',str(final)],check=True)
            for mode in ('reset','normal','dirty','timeout','foreign','disk','lost-vote'):
                with self.subTest(final=mode):
                    report=subprocess.run([str(final),mode],capture_output=True,text=True)
                    self.assertEqual(report.returncode,0,report.stderr)
                    if mode=='reset':
                        self.assertRegex(report.stdout,r'code=0 active=0x0 dirty=0x0 parked=0x[1-9a-f]')

            retry = work/'retry.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror','-pthread',
                '-DNX769J_RESIDENT_IO=1','-DNX769J_ORDERLY_EDL=1','-DNX769J_FAN_AUTO=1',
                '-include','stdbool.h','-I',str(work),'-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/drivers/Nx769jDriverBoot.c'),str(ROOT/'package/drivers/Nx769jDriverManager.c'),
                str(table),str(ROOT/'package/tests/Nx769jCoolingRetry.c'),'-o',str(retry)], check=True)
            for mode in ('ready','permanent','claim','again','bind','stop','join','unstable','late'):
                with self.subTest(reprobe=mode):
                    r = subprocess.run([str(retry), mode], capture_output=True, text=True, timeout=8)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout.count('COOLING retry n='), int(mode not in ('permanent','stop')))

    def test_observer_usb_and_native_adapter(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc:self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name)
            header=work/'kern/misc_protos.h';header.parent.mkdir()
            header.write_text('#include <stdio.h>\n')
            for enabled in (0,1):
                exe=work/f'observer-{enabled}.exe'
                flags=['-DNX769J_OBSERVER_USB_STATUS=1'] if enabled else []
                subprocess.run([cc,*SANITIZERS,*flags,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                    '-I',str(ROOT/'package/usb'),str(ROOT/'package/tests/Nx769jObserverUsb.c'),'-o',str(exe)],check=True)
                subprocess.run([str(exe)],check=True)
            exe=work/'adapter.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                '-I',str(work),'-I',str(ROOT/'package/usb'),'-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/drivers/Nx769jUsbAdapter.c'),str(ROOT/'package/tests/Nx769jUsbAdapter.c'),
                '-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)

            header=work/'pexpert/device_tree.h';header.parent.mkdir()
            header.write_text('typedef const void *DTEntry;\n#define kSuccess 0\nint SecureDTLookupEntry(DTEntry,const char *,DTEntry *);\nint SecureDTGetProperty(DTEntry,const char *,const void **,unsigned *);\n')
            plan=TOOL['resolve'](ROOT/'package/drivers/modules.json')
            # Exercise the platform+USB graph independently; touch is tested
            # by its own C++ adapter fixture below.
            for name in ('touch','display','memory','storage','gpu','power'):
                next(module for module in plan['modules'] if module['name']==name)['native_binding']='pending'
            table=work/'table.c';table.write_text(TOOL['emit'](plan))
            bindings=work/'bindings.c';bindings.write_text(TOOL['emit_bindings'](plan,use_pack=False))
            graph=work/'usb-graph.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                '-DNX_USB_DRIVER_GRAPH','-DNX_DRIVER_PLATFORM_SERVICES_ONLY',
                '-I',str(work),'-I',str(ROOT/'package/usb'),'-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/drivers/Nx769jDriverManager.c'),str(ROOT/'package/drivers/Nx769jPlatformAdapter.c'),
                str(ROOT/'package/drivers/Nx769jUsbAdapter.c'),str(ROOT/'package/tests/Nx769jPlatformAdapter.c'),
                str(ROOT/'package/tests/Nx769jUsbAdapter.c'),str(table),str(bindings),'-o',str(graph)],check=True)
            subprocess.run([str(graph)],check=True)

    def test_gt9916_touch_adapter_contract(self):
        cxx=shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name);fixture=work/'fixture.cpp'
            fixture.write_text('''#include "Nx769jDriverManager.h"
#include <assert.h>
#include <stdio.h>
extern const struct nx_driver_ops nx769j_driver_ops_touch;
static unsigned started,stopped,ready,polls;
extern "C" void nx769j_touch_start(void){++started;ready=1;polls=7;}
extern "C" int nx769j_touch_ready(void){return ready;}
extern "C" unsigned nx769j_touch_polls(void){return polls;}
extern "C" void nx769j_touch_stop(void){++stopped;ready=0;}
int main(){const struct nx_driver_ops *o=&nx769j_driver_ops_touch;
assert(o->advance(0,NX_DRIVER_PROBE,100)==1); assert(o->advance(0,NX_DRIVER_PROBE,100)==0);
assert(o->advance(0,NX_DRIVER_POWER,100)==0); assert(o->advance(0,NX_DRIVER_CONTROLLER,100)==1 && started==1);
assert(o->advance(0,NX_DRIVER_PROTOCOL,100)==1); assert(o->advance(0,NX_DRIVER_SERVICE,100)==1);
assert(o->advance(0,NX_DRIVER_READY,100)==1); assert(o->quiesce(0,NX_DRIVER_READY,100)==1 && stopped==1);
puts("GT9916R touch adapter contract passed");}
''')
            exe=work/'touch.exe'
            subprocess.run([cxx,*SANITIZERS,'-std=c++17','-O2','-Wall','-Wextra','-Werror',
                '-Wno-missing-field-initializers',
                '-I',str(ROOT/'package/drivers'),'-I',str(ROOT/'package/touch'),
                str(ROOT/'package/drivers/Nx769jTouchAdapter.cpp'),str(fixture),'-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)

    def test_dpu_display_adapter_contract(self):
        cxx=shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name);fixture=work/'fixture.cpp'
            fixture.write_text('''#include "Nx769jDriverManager.h"
#include <assert.h>
#include <stdio.h>
extern const struct nx_driver_ops nx769j_driver_ops_display;
extern "C" volatile uint32_t nx769j_display_dpu_state;
static unsigned qualified,started,retired;
extern "C" bool nx769j_dpu_qualify_probe(void){++qualified;return true;}
extern "C" unsigned nx769j_dpu_pipe_mask(void){return 1;}
extern "C" void nx769j_display_dpu_start(void){++started;nx769j_display_dpu_state=1u<<31;}
extern "C" void nx769j_display_dpu_retire(void){++retired;nx769j_display_dpu_state=0;}
extern "C" { volatile uint32_t nx769j_display_dpu_state=0; }
int main(){const struct nx_driver_ops *o=&nx769j_driver_ops_display;
assert(o->advance(0,NX_DRIVER_PROBE,100)==1); assert(o->advance(0,NX_DRIVER_CONTROLLER,100)==1 && qualified==1);
assert(o->advance(0,NX_DRIVER_PROTOCOL,100)==1); assert(o->advance(0,NX_DRIVER_SERVICE,100)==1 && started==1);
assert(o->advance(0,NX_DRIVER_READY,100)==1); assert(o->quiesce(0,NX_DRIVER_READY,100)==1 && retired==1);
puts("DPU display adapter contract passed");}
''')
            exe=work/'display.exe'
            subprocess.run([cxx,*SANITIZERS,'-std=c++17','-O2','-Wall','-Wextra','-Werror',
                '-Wno-missing-field-initializers','-I',str(ROOT/'package/drivers'),str(ROOT/'package/drivers/Nx769jDisplayAdapter.cpp'),str(fixture),'-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)

    def test_real_lifecycle_and_generated_table_link(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc:self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name);exe=work/'lifecycle.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/tests/Nx769jDriverManager.c'),'-o',str(exe)],check=True)
            result=subprocess.run([str(exe)],capture_output=True,check=True)
            self.assertIn(b'21 stage failures',result.stdout)
            generated=work/'table.c';generated.write_text(TOOL['emit'](TOOL['resolve'](ROOT/'package/drivers/modules.json')))
            bindings=work/'bindings.c'
            pending=TOOL['resolve'](ROOT/'package/drivers/modules.json')
            for module in pending['modules']:module['native_binding']='pending'
            bindings.write_text(TOOL['emit_bindings'](pending,use_pack=False))
            harness=work/'binding.c';harness.write_text('#include "Nx769jDriverManager.h"\n#include <assert.h>\nstatic uint64_t now(void *p){(void)p;return 0;}\nint main(void){struct nx_driver_manager m={0};struct nx_driver_ops ops[32]={0};struct nx_driver_environment e={now,0,0};assert(nx769j_drivers_initialize(&m,ops,e)==NX_DRIVER_OK);assert(nx769j_drivers_profile(\"ufs\")!=0);assert(nx769j_drivers_profile(\"unknown\")==0);assert(nx769j_drivers_profile(\"all\")==65535);assert(nx769j_drivers_start(&m,1,100)==NX_DRIVER_UNBOUND);return 0;}\n')
            linked=work/'linked.exe'
            subprocess.run([cc,*SANITIZERS,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',str(ROOT/'package/drivers'),
                str(ROOT/'package/drivers/Nx769jDriverManager.c'),str(generated),str(bindings),str(harness),'-o',str(linked)],check=True)
            subprocess.run([str(linked)],check=True)
            print(result.stdout.decode().strip())

    def test_pack_slots_and_bindings(self):
        plan=TOOL['resolve'](ROOT/'package/drivers/modules.json')
        bindings=TOOL['emit_bindings'](plan,use_pack=True)
        self.assertIn('&nx769j_pack_data_slot[0x0]',bindings)
        self.assertIn('&nx769j_pack_data_slot[0x20]',bindings)
        self.assertIn('&nx769j_pack_data_slot[0x40]',bindings)
        self.assertIn('&nx769j_pack_data_slot[0x60]',bindings)
        self.assertIn('{0u, 4096u, 512u, 512u}',bindings)
        self.assertIn('{4096u, 4096u, 1024u, 512u}',bindings)
        self.assertIn('{8192u, 4096u, 1536u, 512u}',bindings)
        self.assertIn('{12288u, 4096u, 2048u, 512u}',bindings)
        for name in ('platform','usb','touch','display'):
            self.assertNotIn('nx769j_driver_ops_'+name,bindings)
        manifest=json.loads((ROOT/'package/drivers/modules.json').read_text())
        usb=next(m for m in manifest['modules'] if m['name']=='usb')
        usb['pack_slot']['data_offset']=0
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'modules.json';path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):TOOL['resolve'](path)
        manifest=json.loads((ROOT/'package/drivers/modules.json').read_text())
        next(m for m in manifest['modules'] if m['name']=='usb').pop('pack_slot')
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'modules.json';path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):TOOL['resolve'](path)

if __name__=='__main__':unittest.main()
