#!/usr/bin/env python3
"""Add the GMU kit, firmware planner, Adreno 740 driver objects, and NX769J firmware to libAdreno740.a."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path.cwd().resolve()
DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or Path(__file__).resolve().parents[1]).resolve()
sys.path.insert(0, str(ROOT / 'scripts'))
from kernel_target import TRIPLE

from nx769j_soc import soc_root

platform = soc_root(DEVICE) / 'kits/Sm8650Platform'

c_recipe = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json').read_text().strip().rstrip(','))
cxx_recipe = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json').read_text().strip().rstrip(','))
out = ROOT / 'build/adreno740'
out.mkdir(parents=True, exist_ok=True)

sources = [platform / name for name in ('ShengGmu.c', 'ShengGmuCommandDb.c')]
sources += [DEVICE / 'package/gpu/ShengGmuVotes.c', ROOT / 'build/sheng-gmu/NX769JGpuFirmware.c']
sources += [ROOT / 'kits/AdrenoFirmware' / name for name in
            ('AdrenoHfi.c', 'AdrenoHfiStartup.c', 'AdrenoHfiVotes.c', 'AdrenoFirmware.c')]
sources += sorted(p for p in (ROOT / 'kits/ArmSmmu4K').glob('ArmSmmu4K*.c'))
sources += [ROOT / 'kits/AdrenoPM4/AdrenoPM4.c']

objects = []
driver = ROOT / 'drivers/Adreno740'
staged = out / 'nx769j-src'
if staged.exists():
    shutil.rmtree(staged)
shutil.copytree(driver, staged, ignore=shutil.ignore_patterns('.git'))
# Gen70900 uses a larger SQE than A740. Map the payload without the
# four-byte file header, using 4 KiB GPU pages regardless of CPU granule.
header = staged / 'NativeAdrenoGpuContext.h'
context = header.read_text()
firmware = (ROOT / 'build/sheng-gmu/NX769JGpuFirmware.c').read_text()
sizes = re.findall(r'const uint64_t native_adreno_sqe_firmware_image_size=(\d+);', firmware)
if sizes != ['85364'] or 'native_adreno_sqe_firmware_image[85364]' not in firmware:
    raise SystemExit('Unexpected NX769J gen70900 SQE image size')
sqe_bytes = (int(sizes[0]) - 4 + 4095) & ~4095
if context.count('GpuSqeBytes=0x13000,') != 1 or sqe_bytes != 0x15000:
    raise SystemExit('Unknown Adreno SQE geometry')
header.write_text(context.replace('GpuSqeBytes=0x13000,', f'GpuSqeBytes={sqe_bytes:#x},') +
                  '\nstatic_assert(uint64_t(GpuSqeIova) + uint64_t(GpuSqeBytes) <= GpuRingIova, "SQE overlaps ring");\n')
# Keep the issuer lock and private submit state inside the staged driver TU.
pub = staged / 'NativeAdrenoPublish.cpp'
present = DEVICE / 'package/gpu/Nx769jZ60uPresent.inc'
compositor = DEVICE / 'package/gpu/Nx769jCompositor.inc'
code = pub.read_text()
for marker, before in (
    ('static NativeAdrenoClientRecord *clientRecord(const char *name)\n{', compositor.read_text() + '\n'),
    ('    char name_[20]{};', '    unsigned nxRole_=~0u;\n'),
    ('    proc_selfname(name_,sizeof name_);',
     '    char nxName[33]{};\n'
     '    if(!kernel) {\n'
     '        proc_selfname(nxName,sizeof nxName);\n'
     '        if(!nxRoleAllowed(nxName))return false;\n'
     '    }\n'),
    ('            ++g.opened;',
     '            if(!kernel) { if(auto *row=nxCompositor(nxName)) {\n'
     '                nxRole_=unsigned(row-nxRender);\n'
     '                ++row->opens;\n'
     '            } }\n'),
    ('        if(is_submit || method==NativeAdrenoMethodWaitFence)\n            publishSharedStatus();',
     '        if(is_submit && !connection->kernel_) {\n'
     '            if(connection->nxRole_<nxRoleCount)\n'
     '                nxRender[connection->nxRole_].submitted(status,output,output_size,g.submit->recoveryEpoch());\n'
     '        }\n'),
):
    if code.count(marker) != 1:
        raise SystemExit('Review NativeAdreno compositor instrumentation: ' + marker)
    code = code.replace(marker, before + marker)
pub.write_text(code + '\n' + present.read_text() + '\n')
trace_hash = hashlib.sha256()
for path in sorted(driver.glob('Native*')):
    if path.is_file():
        trace_hash.update(path.name.encode())
        trace_hash.update((staged / path.name).read_bytes())
trace_id = trace_hash.hexdigest()[:16]
(out / 'gpu-trace-build.json').write_text(json.dumps({
    'source_sha256': trace_hash.hexdigest(),
    'trace_source_id': trace_id,
    'target': TRIPLE,
}, indent=2) + '\n')

sources += [staged / path.name for path in sorted(driver.glob('NativeAdreno*.cpp'))
            if path.name not in ('NativeAdrenoClient.cpp', 'NativeAdrenoService.cpp', 'NativeAdrenoAccelerator.cpp')]

sources.append(DEVICE / 'package/gpu/ShengScm.c')
sources.append(DEVICE / 'package/gpu/GpuPowerProbe.cpp')
for source in sources:
    recipe = c_recipe if source.suffix == '.c' else cxx_recipe
    obj = out / (source.stem + ('.kit.o' if source.suffix == '.c' else '.o'))
    command, i = [], 0
    while i < len(recipe['arguments']):
        value = recipe['arguments'][i]
        if value == recipe['file']:
            command.append(str(source))
        elif value == '-o':
            command += ['-o', str(obj)]
            i += 1
        elif value in ('-MF', '-MJ'):
            i += 1
        elif value == '-Xclang' and recipe['arguments'][i + 1].startswith('-W'):
            i += 1
        elif not value.startswith('-W') and value not in ('-MD', '-MP'):
            command.append(value)
        i += 1
    command += [
        '-I', str(DEVICE / 'package/gpu'),
        '-I', str(platform),
        '-I', str(ROOT / 'kits/AdrenoFirmware'),
        '-I', str(ROOT / 'build/sheng-gmu'),
        '-I', str(ROOT / 'build/sheng-gpu-smmu'),
        '-I', str(ROOT / 'kits/AdrenoPM4'),
        '-I', str(ROOT / 'kits/ArmSmmu4K'),
        '-I', str(ROOT / '.cache/xnu-work/osfmk'),
        '-DNATIVE_GPU_BUILD_ID=0x' + trace_id + 'ULL',
        '-I', str(staged),
        '-I', str(ROOT / 'build/adreno740/include'),
        '-Oz',
        '-Wall', '-Wextra', '-Werror',
        '-Wno-unused-parameter', '-Wno-incompatible-sysroot', '-Wno-c99-designator',
        '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
        '-Wno-unnecessary-virtual-specifier',
    ]
    result = subprocess.run(command, cwd=recipe['directory'], capture_output=True, text=True)
    if result.returncode:
        sys.exit(str(source) + ':\n' + result.stderr[-2500:])
    objects.append(obj)

archive = out / 'libAdreno740.a'
tools = ['xcrun'] if sys.platform == 'darwin' else []
subprocess.run([*tools, 'ar' if tools else 'llvm-ar', 'rcs', archive, *objects], check=True)
defined = subprocess.run([*tools, 'nm' if tools else 'llvm-nm', '-g', archive], capture_output=True, text=True).stdout
missing = [s for s in (
    '_ShengGmuColdStart', '_ShengGmuBuildStartup',
    '_ShengGmuCommandDbInputs', '_AdrenoFirmwarePlanGmu',
    '_ArmSmmu4KAttachStreams', '_ArmSmmu4KBindMmio', '_AdrenoPM4Type7',
    '_NativeAdrenoGmuContextBringup', '_sheng_gpu_power_probe', '_sheng_gpu_note_display_wait',
    '_sheng_scm_lock', '_sheng_scm_unlock', '_sheng_sched_note_gpu_client_thread',
) if (' T ' + s) not in defined and (' S ' + s) not in defined]
if missing:
    sys.exit('Required kit definitions absent: ' + ', '.join(missing))
print('PASS: %d NX769J Adreno kit objects archived and all required symbols present'
      % len(objects))
