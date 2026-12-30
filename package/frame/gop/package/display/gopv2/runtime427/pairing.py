#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Bind the D94AP panel slider and the signed V2 queue to the R426 scanout."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PREV = runpy.run_path(str(HERE.parent/'runtime426/profile.py'))
CLIENT = runpy.run_path(str(HERE/'client.py'))
APP = '0d330306b048ade198aaadfda711cbde12c5b6a3a144fa00c3971783ccc5a84e'
P = PREV['P']
S = P['CLIENT']['BASE']['STAGE']
sha, read, need = (P[k] for k in ('sha','read','need'))
GPU = PREV['GPU']
G = S/'perf426/gpu-c'
PARENT = S/'runtime426'
OUT = S/'runtime427'
SCAN = OUT/'scan-c'
UNIT = OUT/'display-c'
BOOT = OUT/'boot48'
LEGACY = 'NativeLegacyDisplay'
TARGETS = (LEGACY,)
FEATURES = dict(PREV['stage']['FEATURES'], slider_position=True, submit_handoff=True)
PINS = {
    'light427/apply.py':'3fc480a412310dcd9f8bf7ee1668b3b47d27c9cdf71fca7f0a310d72f7888c4c',
    'light427/slider.patch':'0c271d81f4e5c0556ccba4d0e147110911f450fb24f0daf509ecfb2a1ffc51a7',
    'submit427/stage.py':'440dcc99f2220214882b09be2b6e1c48c16c9a2cb76a393fe7f9719eeec98631',
    'submit427/0001-submit-handoff.patch':'8f857095523c8fd62289329516c1c0a61cd53d02934cd4471ba53a8e53ac28cb',
}
EXTRA = ('runtime427/pairing.py','runtime427/client.py','runtime426/profile.py')
emit, package = (PREV['stage'][k] for k in ('emit','package'))


def stage(d, driver):
    for files,base in [('sources',driver['ROOT']), ('generated',PARENT/'display-c'), ('dependencies',Path('/'))]:
        for path,value in d[files].items():
            need(sha(base/path)==value, 'Changed parent '+path)
    for path,value in PINS.items():
        need(sha(HERE.parent/path)==value, 'Changed correction '+path)
    original={name:(PARENT/'display-c'/name).read_bytes() for name in d['generated']}
    result=runpy.run_path(str(HERE.parent/'light427/apply.py'))['apply'](dict(original))
    need(result.keys()==original.keys() and
         {k for k in original if original[k]!=result[k]}=={'PanelService.inc','Brightness.inc','Level.inc'},
         'Unexpected panel inputs')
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
    src=PARENT/'boot47'
    need(sha(src/'bootargs.json')==PREV['BOOT'], 'Wrong R426 boot manifest')
    receipt=read(src/'bootargs.json')
    group=receipt['upstream_gop']
    need(group['scan']==PREV['DISPLAY'] and group['gpu']==GPU and group['pair']==P['PAIR']
         and group['plugin']==P['PLUGIN'] and group['backlight_slots']==169 and
         group['single_fence_pass'] and receipt['stock_pexpert'] and
         sha(src/'bootargs.o')==receipt['object_sha256']==receipt['stock_sha256'], 'Mixed stock arguments')
    P['api']('sdr_boot/build.py')['verify']((src/'bootargs.txt').read_text('ascii'))
    need(sha(OUT/'boot/source.json')==APP and
         read(OUT/'boot/source.json')['pair_sha256']==CLIENT['PAIR'] and
         CLIENT['PAIR']!=PREV['PAIR'] and CLIENT['PLUGIN']!=PREV['PLUGIN'], 'Different signed source')
    group.update(scan=sha(SCAN/'official.json'),parent=PREV['BOOT'],profile_source=sha(HERE/'pairing.py'),
                 plugin=CLIENT['PLUGIN'],pair=CLIENT['PAIR'],**FEATURES)
    for name in ('bootargs.txt','bootargs.o'):
        emit(BOOT/name,(src/name).read_bytes(),checking)
    emit(BOOT/'bootargs.json',package(receipt),checking)


def prepare(checking=False):
    src=PARENT/'scan-c'
    need(sha(src/'official.json')==PREV['DISPLAY'] and sha(G/'upstream.json')==GPU and
         sha(src/'epss.json')=='e0d2efbbbc617a2959d5c0e58bdd5da1436e8e1b3dd1111b685c3b716613a53e',
         'Unmatched R426 receipts')
    d=read(src/'official.json')
    g=read(G/'upstream.json')
    need(g['single_fence_pass'] and g['owned_civac'] and g['prior_files']['upstream.json']==P['GPU'] and
         g['compiled']==['NativeAdrenoPublish.o'] and len(g['unchanged_objects'])==38 and
         g['presenter_sha256']==d['provider'] and d['gpu_receipt']==GPU and
         sha(G/P['DRIVER'])==g['gpu_sha256']==d['gpu'] and d['archive']==sha(src/P['FB']) and
         d['original_scan']==P['DISPLAY'] and d['display_properties']['nominal_limits'] and
         d['apple_slots']==379 and d['backlight_slots']==169, 'Wrong GPU or display parent')
    driver=P['api']('runtime424/display.py')
    need(OUT.resolve()==OUT and sha(OUT/'boot/source.json')==APP, 'Unpaired output')
    for folder in (UNIT,SCAN,BOOT):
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
