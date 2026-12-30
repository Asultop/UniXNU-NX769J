#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage the exact R409 PExpert object with the R410 free-wakeup option."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import tomllib

HERE=Path(__file__).resolve().parent
BOARD=HERE.parents[3]
BOOT=runpy.run_path(str(BOARD/'scripts/build-nx769j-prelink-bootargs.py'))
need,read,args,diff=[BOOT[k] for k in ('require','read','args','difference')]
REMOVED='nx769j-aop-link=1'
ADDED='ca-free-wakeup=1'
PARENT='cca7b460661f9faad5cf2fc3735ec4fa00fcf627478d8f3e6382ec659e66c4f2'
LINE='a22a8dac89e2c8bf52cb4122dfa8d24b1c9c3490a381e6a3dea945ab0e83aa37'
PAIR='6366f2fcbc2165ee54bf5c3076e57b85a1b56696ad9e44c27876e2a217d68d03'
OBJ='0bc587823815699c2270ad9d14ff72388a318d87379266a5e28cce180c124620'


def generate(original):
    parent=BOOT['generate'](original,True,True,True,True)
    need(sha256(parent.encode()).hexdigest()==LINE and parent.split().count(REMOVED)==1,
         'Unexpected R409 command')
    return parent.replace(' '+REMOVED+' ',' '+ADDED+' ')


def check_line(line,original,bcl=False,ubwc=False,board_smmu=False,joint=False):
    need(all(v is True for v in (bcl,ubwc,board_smmu,joint)), 'Expected the D94AP joint profile')
    need(line==generate(original), 'Unexpected R410 command')
    parent=line.replace(ADDED,REMOVED)
    effective=BOOT['check_line'](parent,original,bcl,ubwc,board_smmu,joint)
    del effective['nx769j-aop-link']
    effective['ca-free-wakeup']='1'
    need(len(line)==999 and len(line.encode('ascii'))+len(BOOT['SUFFIX'])<=BOOT['CAPACITY'] and
         args(line)|args(' '.join(BOOT['DEFAULTS']))==effective, 'Inconsistent PExpert defaults')
    menu=BOOT['LOADER']['configuration'](line)
    need(tomllib.loads(menu.decode('ascii'))['entry'][0]['args']==line,'Changed EFI handoff')
    return effective


def no_aop(data,label):
    key=REMOVED.partition('=')[0]
    need(all(key.encode(enc) not in data for enc in ('ascii','utf-16le')),
         'Review live AOP option before removal in '+label)


def check_consumers(kernel,plugin):
    for data,name in ((kernel,'kernel'),(plugin,'plugin')):
        no_aop(data,name)
    need(b'nx769j-adsp-stage\0' in kernel and b'NX769J ADSP qmp result=' not in kernel and
         b'NX769J ADSP qmp blocked' not in kernel,'Wrong ADSP profile')
    need(all(t in plugin for t in (b'ca-free-wakeup=1\0',b'nextWakeupTime\0',
             b'beginExternalUpdate:usingSoftwareRenderer:\0',b'kern.bootargs\0',
             b'backboardd\0')), 'Missing signed CA pacing hooks')


def build(base,stage,out,check=False):
    need(not out.is_relative_to(BOARD) and not out.is_relative_to(base) and
         out.parent==stage and (out.is_dir() if check else not out.exists()),
         'Use a new private output')
    run=base/'r409-prelink'
    root=run/'release'
    prev=base/'prelink-revival'
    metadata=json.loads(read(root/'bootargs.json',PARENT))
    original=tomllib.loads(read(prev/'uefi/menu136.toml',BOOT['MENU']).decode())['entry'][0]['args']
    resident=read(base/'r385-dpu/inputs/cmdline',BOOT['R385'])[:-1].decode()
    parent=read(root/'bootargs.txt',LINE).decode()
    line=generate(original)
    effective=check_line(line,original,True,True,True,True)
    obj=read(root/'bootargs.o',OBJ)
    boot=prev/'release'
    need(obj==read(boot/'bootargs.o',metadata['object_sha256']),'PExpert object changed')
    source=read(boot/'bootargs.c',metadata['source_sha256'])
    header=read(boot/BOOT['INCLUDE'],metadata['header_sha256'])
    replay=BOOT['replay'](source.decode(),header.decode(),line,effective)
    need(replay==metadata['parser_replay'],'PExpert coverage changed')
    rep=json.loads(read(run/'candidate/repack.json','a56b6897d99d11198704cbad27752412139e0fc6b62ead63c32d97d37443b501'))
    link=json.loads(read(run/'logs/native.json','08740cf8aaed53f3404ff7d016cf2ffd238fd433b1a43d2f40efbe34a855329e'))
    power=json.loads(read(run/'logs/battery.json','7a88f8c5fbe03181f051a55de0de8e11f81be4e158d6be94c3189bb7c551e2a3'))
    unit=stage/'power21/Survey.o'
    lib=unit.parent/'libNX769JBattery.a'
    need(rep['kernel_args']==parent and rep['native_link']['archives'][lib.name]==
         link['archives'][str(lib)]==power['archive'] and '-DNX769J_PRELINK_ADSP=1' in
         power['commands']['Survey.o'] and read(stage/'link29/link.filelist',link['filelist']).decode().splitlines()[
            metadata['slot']]==str(boot/'bootargs.o'),'Wrong R409 ADSP or PExpert selection')
    survey=read(unit,power['members']['Survey.o'])
    need(subprocess.check_output(['llvm-ar','p',lib,unit.name])==survey,'Unmatched Survey member')
    loader=json.loads(read(root/'uefi/uefi.json','ec1883dd809ec43995a441d4d516c83a673753b292b631a75c3515d7b9f65df6'))
    kernel=read(root/'kernel.macho',rep['payload_kernel_sha256'])
    checks={'Survey.o':survey,'libNX769JBattery.a':read(lib,power['archive']),
            'DarwinBoot.efi':read(root/'uefi/DarwinBoot.efi',loader['loader_sha256']),
            'expanded.bin':read(root/'uefi/expanded.bin','891a00a2b9d15c3c7516106707ca37e6a73ed19baeface6681b00089aa96323e'),
            'bootargs.o':obj,'kernel.macho':kernel,
            'adapters.native':read(stage/'link29/adapters.native',link['native'])}
    pair=prev/'compositor25/pair'
    signed=json.loads(read(pair/'pair.json',PAIR))
    need(signed==rep['graphics']['pair'],'Wrong R409 plugin')
    addon=read(pair/'gpuaddon',signed['gpuaddon_sha256'])
    tools=runpy.run_path(str(BOARD/'scripts/nx769j_metal_pair.py'))
    entries=tools['decode_addon'](addon)
    plugin=entries[tools['ADDON_PATH']][1]
    need(len(entries)==17 and sha256(plugin).hexdigest()==signed['plugin_sha256'],'Unpaired plugin')
    check_consumers(kernel,plugin)
    for path,(_,data,_) in entries.items():
        checks[path]=data
    for label,data in checks.items():
        no_aop(data,label)
    change=diff(args(parent),args(line))
    need(change==dict(added=[ADDED],omitted=[REMOVED],changed={}), 'Unexpected argument delta')
    metadata.update(bytes=len(line),free=BOOT['CAPACITY']-len(line)-len(BOOT['SUFFIX']),
        line_sha256=sha256(line.encode()).hexdigest(),parser_replay=replay,
        r136_wire_diff=diff(args(original),args(line)),r136_effective_diff=diff(args(original),effective),
        r385_effective_diff=diff(args(resident),effective),
        free_wakeup=dict(parent=PARENT,prior_command=LINE,prior_pair=PAIR,
                         prior_inputs={k:sha256(v).hexdigest() for k,v in checks.items()},
                         delta=change,requires_signed_consumer=True))
    metadata['decisions'].append('Replace the unused R409 AOP survey argument with the signed CA wakeup option.')
    if not check:
        out.mkdir(parents=True)
    for name,data in [('bootargs.o',obj),('bootargs.txt',line.encode('ascii')),
                      ('bootargs.json',(json.dumps(metadata,indent=2)+'\n').encode())]:
        if not check:
            with (out/name).open('xb') as f:
                f.write(data)
        need(read(out/name)==data,'Binding mismatch '+name)
    print('PASS',metadata['line_sha256'],metadata['bytes'],metadata['free'],replay,sha256((out/'bootargs.json').read_bytes()).hexdigest())


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('base','stage','out'):
        cli.add_argument('--'+name,required=True,type=lambda s:Path(s).resolve())
    cli.add_argument('--check',action='store_true')
    build(**vars(cli.parse_args()))
