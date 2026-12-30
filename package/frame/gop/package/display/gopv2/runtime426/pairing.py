#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Rebuild the three R426 scanout units against the R425 panel and A750 pair."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PREV = runpy.run_path(str(HERE.parent/'runtime425/profile.py'))
P = PREV['P']
S = P['CLIENT']['BASE']['STAGE']
sha, read, need = (P[k] for k in ('sha','read','need'))
GPU = PREV['GPU']
G = S/'perf426/gpu-c'
PARENT = S/'runtime425-panel'
OUT = S/'runtime426'
SCAN = OUT/'scan-c'
UNIT = OUT/'display-c'
BOOT = OUT/'boot47'
LEGACY = 'NativeLegacyDisplay'
DPU = 'HoujiDpu10Backend'
SMMU = 'Nx769jDpuSmmu'
TARGETS = (LEGACY, DPU, SMMU)
FEATURES = dict(vsync_count=True, bounded_retry=True, park_recheck=True, pipe_status=True)
PINS = {
    'pipe426/build.py':'6db85ca4f81a38a41c4f224e140cff7d9023bf8c3f9c0aa7b6c04b1e45d462b1',
    'pipe426/status.patch':'265c06b18f0fe532b2028ae965fb14a8f00471c27a1421c5d50c5edaa1ce82e6',
    'vsync426/abi.py':'ed81a5d1fcedf745e05caa5a8299865b69c0357e18f494c82425d430596384a4',
    'vsync426/count.patch':'a99a039487a664dc02ed4d74ab7f94cde6bf87ee5fc99149405a78a0ac3f783a',
    'retry426/retry.patch':'53c7351d9409d73a132951a87af8a2dd2f610e7c582d3bede8d4abbec79aa472',
    'park426/Nx769jDpuSmmu.cpp.patch':'002f6298216dbd6a46fb24cce60f47fccf6a9df935a8e34fff29ba85dad839d9',
}
EXTRA = ('runtime426/pairing.py','runtime425/profile.py')


def emit(dst, data, checking):
    if checking:
        need(dst.is_file() and not dst.is_symlink() and dst.read_bytes()==data, 'Different '+dst.name)
    else:
        with dst.open('xb') as stream:
            stream.write(data)


def package(data):
    return (json.dumps(data, indent=2, sort_keys=True)+'\n').encode()


def exact(data, name, change, before, after):
    need(sha256(data[name]).hexdigest()==before, 'Unexpected parent '+name)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        source=Path(tmp)/name
        source.write_bytes(data[name])
        subprocess.run(['patch','--batch','--silent','--fuzz=0','--forward','-p1','-i',HERE.parent/change],
                       cwd=tmp,check=True)
        need(sha(source)==after, 'Unexpected patched '+name)
        data[name]=source.read_bytes()


def stage(d, driver):
    for files,base in [('sources',driver['ROOT']), ('generated',PARENT/'display-c'), ('dependencies',Path('/'))]:
        for path,value in d[files].items():
            need(sha(base/path)==value, 'Changed parent '+path)
    for path,value in PINS.items():
        need(sha(HERE.parent/path)==value, 'Changed correction '+path)
    original={name:(PARENT/'display-c'/name).read_bytes() for name in d['generated']}
    data=P['api']('vsync426/abi.py')['apply'](dict(original))
    exact(data,LEGACY+'.cpp','retry426/retry.patch',
          '87ca2dfd55a607ea4dc9c68b00d5c2883bc6329bcb11f2d7ae508d5ad85beadc',
          '67ae66a4c8c2647e4ce7e22eb7a10ea68307cc97f0b21da533ab58d6c7c22a3f')
    exact(data,SMMU+'.cpp','park426/Nx769jDpuSmmu.cpp.patch',
          'feb8e46f294f0ee0521cdc926e6af2addb580b0c38c62f33fd0a4f5dc7da3757',
          '4195ad9752d23ce0eda9ee9add20c4bea07072e16e17d1b7181504fb1fd6b78b')
    result=runpy.run_path(str(HERE.parent/'pipe426/build.py'))['apply'](dict(data))
    need(result.keys()==original.keys() and {n for n in data if data[n]!=result[n]}=={DPU+'.cpp'} and
         {n for n in result if result[n]!=original[n]}=={k+'.cpp' for k in TARGETS},
         'Unexpected display inputs')
    return result


def compile_units(d, driver, checking):
    cwd=Path(read(S/'display26/ubwc.json')['sustained']['paths']['cwd'])
    scripts=cwd.parents[5]/'scripts'
    deps=driver['B']['dependencies']
    units=[]
    env=dict(UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0', UNIXNU_IPSW_BUILD='24A446',
             XNU_TOOLCHAIN_BIN='/opt/unixnu-linux/CommandLineTools/usr/bin')
    with patch.dict(os.environ,env):
        target=runpy.run_path(str(scripts/'kernel_target.py'))['check_object']
    for name in TARGETS:
        cmd=d['commands'][name]
        source=name+'.cpp'
        obj=name+'.o'
        origin=Path(cmd[2]).parent
        member=driver['LATE'] if name==LEGACY else obj
        need(sha(origin/source)==d['generated'][source] and
             sha(origin/member)==d['members'][member], 'Changed command input '+source)
        cmd=[a.replace(str(origin),str(UNIT)) for a in cmd]
        need(cmd[2:6]==[str(UNIT/source),'-o',str(UNIT/obj),'--target=arm64e-apple-ios27.0'] and
             '-fptrauth-function-pointer-type-discrimination' in cmd and
             cmd[-3:]==['-MD','-MF',str(UNIT/(name+'.d'))], 'Unexpected target '+name)
        if not checking:
            subprocess.run(cmd,cwd=cwd,env=dict(os.environ,TMPDIR=str(UNIT),**env),check=True)
            if name==LEGACY:
                subprocess.run([sys.executable,'-B',scripts/'macho-object-edit.py',
                    '--empty-section=__DATA,__mod_init_func','--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp',
                    UNIT/obj,UNIT/member],cwd=cwd,check=True)
        with patch.dict(os.environ,env):
            target((UNIT/member).read_bytes(),member)
        old=deps(origin,name,cwd)
        actual=deps(UNIT,name,cwd)
        expected={UNIT/p.relative_to(origin) if p.is_relative_to(origin) else p for p in old}
        need(actual==expected and UNIT/source in actual, 'Changed dependencies '+str(expected^actual))
        for p in old:
            need(d['dependencies'].get(str(p))==sha(p), 'Unverified dependency '+str(p))
        for p in old-actual:
            d['dependencies'].pop(str(p))
        d['dependencies'].update(driver['B']['GPU']['hash_files'](actual))
        d['commands'][name]=cmd
        units.append(member)
    late=UNIT/driver['LATE']
    table=runpy.run_path(str(driver['ROOT']/'scripts/build-nx769j-prelink-display.py'))['vtable']
    need(len(table(late))==379 and table(late)==table(PARENT/'scan-c'/late.name),'Wrong display ABI')
    abi=driver['ABI']
    abi['compiled'](late)
    driver['B']['branches'](late,{*abi['METHODS'],'_native_adreno_display_unlock_pending'})
    return units


def archive(d, driver, units, checking):
    src=PARENT/'scan-c'
    name=P['FB']
    order=subprocess.check_output(['llvm-ar','t',src/name],text=True).splitlines()
    need(len(order)==len(d['members'])==27 and set(order)==set(d['members']), 'Parent member order')
    for member in order:
        need(sha(src/member)==d['members'][member], 'Parent member '+member)
        emit(SCAN/member,((UNIT if member in units else src)/member).read_bytes(),checking)
    members={k:sha(SCAN/k) for k in order}
    need({k for k in order if members[k]!=d['members'][k]}==set(units),'Unexpected object change')
    if not checking:
        subprocess.run(['llvm-ar','--format=darwin','rcsD',name,*order],cwd=SCAN,check=True)
    dest=SCAN/name
    need(subprocess.check_output(['llvm-ar','t',dest],text=True).splitlines()==order, 'Wrong archive order')
    for member in order:
        need(subprocess.check_output(['llvm-ar','p',dest,member])==(SCAN/member).read_bytes(),member)
    # Recompute the complete lists. The older receipt predates the panel child.
    syms=driver['symbols']
    for member in units:
        for flag in ('-ju','-jgU'):
            before=syms(src/member,flag)
            after=syms(SCAN/member,flag)
            need(before==after,'Unexpected symbols in '+member+' '+str(sorted(before^after)))
    exports=set().union(*(syms(SCAN/k) for k in order))
    imports=set().union(*(syms(SCAN/k,'-ju') for k in order))-exports
    d.update(exports=sorted(exports),imports=sorted(imports),archive=sha(dest),members=members,
             recompiled=units,hardware_tested=False,parent_scan=PREV['DISPLAY'],**FEATURES)
    d['sources'].update({str(f.relative_to(driver['ROOT'])):sha(f) for f in
                         (HERE.parent/n for n in (*PINS,*EXTRA))})
    d['generated']={n:sha(UNIT/n) for n in d['generated']}
    emit(SCAN/'official.json',package(d),checking)
    epss=read(src/'epss.json')
    need(epss['object_sha256']==members['ObserverEpss.o']==d['scan_policy']['object'] and
         epss['archive_sha256']==sha(src/name), 'Different EPSS input')
    epss['archive_sha256']=d['archive']
    emit(SCAN/'epss.json',package(epss),checking)


def boot(checking):
    src=PARENT/'boot46'
    need(sha(src/'bootargs.json')==PREV['BOOT'], 'Wrong R425 boot manifest')
    receipt=read(src/'bootargs.json')
    group=receipt['upstream_gop']
    need(group['scan']==PREV['DISPLAY'] and group['gpu']==GPU and group['pair']==P['PAIR']
         and group['plugin']==P['PLUGIN'] and group['backlight_slots']==169 and
         group['single_fence_pass'] and receipt['stock_pexpert'] and
         sha(src/'bootargs.o')==receipt['object_sha256']==receipt['stock_sha256'], 'Mixed stock arguments')
    P['api']('sdr_boot/build.py')['verify']((src/'bootargs.txt').read_text('ascii'))
    group.update(scan=sha(SCAN/'official.json'),parent=PREV['BOOT'],profile_source=sha(HERE/'pairing.py'),**FEATURES)
    for name in ('bootargs.txt','bootargs.o'):
        emit(BOOT/name,(src/name).read_bytes(),checking)
    emit(BOOT/'bootargs.json',package(receipt),checking)


def prepare(checking=False):
    src=PARENT/'scan-c'
    need(sha(src/'official.json')==PREV['DISPLAY'] and sha(G/'upstream.json')==GPU and
         sha(src/'epss.json')=='604c2b221e1fe81558ede2b72ff51e7af52611cdfe80cb8232dfbb62a24af3b4',
         'Unmatched R425 receipts')
    d=read(src/'official.json')
    g=read(G/'upstream.json')
    need(g['single_fence_pass'] and g['owned_civac'] and g['prior_files']['upstream.json']==P['GPU'] and
         g['compiled']==['NativeAdrenoPublish.o'] and len(g['unchanged_objects'])==38 and
         g['presenter_sha256']==d['provider'] and d['gpu_receipt']==GPU and
         sha(G/P['DRIVER'])==g['gpu_sha256']==d['gpu'] and d['archive']==sha(src/P['FB']) and
         d['original_scan']==P['DISPLAY'] and d['display_properties']['nominal_limits'] and
         d['apple_slots']==379 and d['backlight_slots']==169, 'Wrong GPU or display parent')
    driver=P['api']('runtime424/display.py')
    for folder in (OUT,UNIT,SCAN,BOOT):
        need(folder.resolve()==folder, 'Unexpected output path '+str(folder))
        if not checking:
            folder.mkdir()
        need(folder.is_dir(), 'Missing output path '+str(folder))
    inputs=stage(d,driver)
    for k,data in inputs.items():
        emit(UNIT/k,data,checking)
    units=compile_units(d,driver,checking)
    archive(d,driver,units,checking)
    boot(checking)
    return d


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--check',action='store_true')
    prepare(cli.parse_args().check)
    print(sha(SCAN/'official.json'),sha(BOOT/'bootargs.json'))
