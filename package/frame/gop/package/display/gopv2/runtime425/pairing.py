#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Bind native panel limits and the new completion publisher to the R423 client."""
from pathlib import Path
import argparse
import json
import runpy
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
P = runpy.run_path(str(HERE.parent/'runtime424/profile.py'))
S = P['CLIENT']['BASE']['STAGE']
sha, read, need = (P[k] for k in ('sha','read','need'))
GPU = '859301528407134a5810eb2cce7c7f2210cf97807fedac11fc2ca3bc5cc2febe'
G = S/'perf426/gpu-c'
OUT = S/'runtime425-panel'
SCAN = OUT/'scan-c'


def emit(dst, data, checking):
    if checking:
        need(dst.is_file() and not dst.is_symlink() and dst.read_bytes()==data, 'Different '+dst.name)
    else:
        with dst.open('xb') as stream:
            stream.write(data)


def package(data):
    return (json.dumps(data, indent=2, sort_keys=True)+'\n').encode()


def prepare(checking=False):
    parent = S/'runtime424/scan-c'
    need(sha(parent/'official.json')==P['DISPLAY'] and sha(G/'upstream.json')==GPU,
         'Wrong scanout or fence producer')
    driver = P['api']('runtime424/display.py')
    old = read(parent/'official.json')
    g = read(G/'upstream.json')
    need(g['single_fence_pass'] and g['owned_civac'] and g['prior_files']['upstream.json']==P['GPU']
         and g['compiled']==['NativeAdrenoPublish.o'] and len(g['unchanged_objects'])==38
         and g['presenter_sha256']==old['provider'] and old['gpu_receipt']==P['GPU']
         and sha(G/P['DRIVER'])==g['gpu_sha256'] and g['gpu_sha256']!=old['gpu']
         and old['archive']==sha(parent/P['FB']) and len(old['members'])==27, 'Unmatched producer')
    if not checking:
        SCAN.mkdir(parents=True)
    need(SCAN.resolve()==SCAN, 'Invalid scanout destination')
    src=driver['PARENT']/'display-c'
    need(sha(src/'official.json')==driver['PINS']['display-c/official.json'], 'Changed display tree')
    d=read(src/'official.json')
    inputs=driver['stage'](src,d)
    patch=HERE.parent/'light425/nominal.patch'
    name='DisplayProperties.inc'
    need(sha(patch)=='e65863a46177568556dad1f455758ab42599e47a08c83d5fba6f584ea1556b4f', 'Different panel patch')
    unit=OUT/'display-c'
    if not checking:
        unit.mkdir()
    need(unit.resolve()==unit,'Display output path')
    with tempfile.TemporaryDirectory() as tmp:
        local=Path(tmp)/name
        local.write_bytes(inputs[name])
        need(sha(local)=='e2b6951d3610807a1aeb535283daf9c263a11c8a0ea7e80715024ff09febe07f',
             'Expected R424 property source')
        subprocess.run(['patch','--batch','--silent','--fuzz=0','--forward','-i',patch,local],
                       cwd=tmp,check=True)
        need(sha(local)=='ca76921e05877dbf28c21c7a0349a1cdeb86e7857d4c592258eee57e14f6121e',
             'Panel request endpoints differ')
        inputs[name]=local.read_bytes()
    for key,value in inputs.items():
        emit(unit/key,value,checking)
    new=driver['compile_display'](unit,src,d,checking)
    names=subprocess.check_output(['llvm-ar','t',parent/P['FB']],text=True).splitlines()
    need(set(names)==set(old['members']) and len(names)==27,'Changed display archive')
    for obj in names:
        need(sha(parent/obj)==old['members'][obj], 'Changed display member '+obj)
        emit(SCAN/obj, ((unit if obj in new else parent)/obj).read_bytes(),checking)
    members={k:sha(SCAN/k) for k in names}
    need([k for k in names if members[k]!=old['members'][k]]==[driver['LATE']],
         'Only the backlight service implementation should change')
    if not checking:
        subprocess.run(['llvm-ar','--format=darwin','rcsD',P['FB'],*names],cwd=SCAN,check=True)
    archive=SCAN/P['FB']
    need(subprocess.check_output(['llvm-ar','t',archive],text=True).splitlines()==names,'Wrong archive order')
    for obj in names:
        need(subprocess.check_output(['llvm-ar','p',archive,obj])==(SCAN/obj).read_bytes(),obj)
    root=driver['ROOT']
    d['sources'].update({str(path.relative_to(root)):sha(path) for path in
        [*(driver['HERE']/n for n in driver['SOURCES']),patch,HERE/'pairing.py']})
    d.update(gpu=g['gpu_sha256'],gpu_receipt=GPU,single_fence_pass=True,
             generated={k:sha(unit/k) for k in inputs},owned_civac=True,backlight_slots=169,
             parent_receipts=driver['PINS'],scan_policy=old['scan_policy'],original_scan=P['DISPLAY'],
             hardware_tested=False,recompiled=new,members=members,archive=sha(archive))
    d['display_properties']=dict(old['display_properties'],nominal_limits=True)
    emit(SCAN/'official.json',package(d),checking)
    epss=read(parent/'epss.json')
    need(epss['object_sha256']==members['ObserverEpss.o'] and epss['archive_sha256']==old['archive'],
         'Unverified EPSS')
    epss['archive_sha256']=d['archive']
    emit(SCAN/'epss.json',package(epss),checking)
    src = parent.parent/'boot45'
    need(sha(src/'bootargs.json')==P['BOOT'], 'Different boot source')
    boot = read(src/'bootargs.json')
    group = boot['upstream_gop']
    need(group['scan']==P['DISPLAY'] and group['gpu']==P['GPU'] and group['pair']==P['PAIR']
         and group['backlight_slots']==169 and boot['stock_pexpert'] and
         sha(src/'bootargs.o')==boot['object_sha256']==boot['stock_sha256'], 'Different stock arguments')
    P['api']('sdr_boot/build.py')['verify']((src/'bootargs.txt').read_text('ascii'))
    dest=OUT/'boot46'
    if not checking:
        dest.mkdir()
    need(dest.resolve()==dest, 'Invalid boot destination')
    group.update(scan=sha(SCAN/'official.json'),gpu=GPU,parent=P['BOOT'],
                 profile_source=sha(HERE/'pairing.py'),single_fence_pass=True)
    for name in ('bootargs.txt','bootargs.o'):
        emit(dest/name,(src/name).read_bytes(),checking)
    emit(dest/'bootargs.json',package(boot),checking)
    return d


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('--check',action='store_true')
    prepare(args.parse_args().check)
    print(sha(SCAN/'official.json'),sha(OUT/'boot46/bootargs.json'))
