#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Bind the extracted official input, both signed products, and link map."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import struct

ROOT=Path(__file__).resolve().parent
BUNDLE='signed/NativeAdrenoMetal.bundle/'
ARTIFACTS=(BUNDLE+'NativeAdrenoMetal',BUNDLE+'Info.plist',BUNDLE+'gpu-build.json',
           BUNDLE+'_CodeSignature/CodeResources','signed/vktest','signed/bundle-receipt.json',
           'work/NativeAdrenoMetal.map','host-audit.log')


def need(ok,message):
    if not ok:
        raise ValueError(message)


def sha(path):
    need(path.is_file() and not path.is_symlink(),str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(root):
    spec=json.loads((root/'source-inputs.json').read_bytes())
    for rel,expected in spec['files'].items():
        need(sha(root/rel)==expected,'Source changed '+rel)
    files={p.relative_to(root).as_posix() for d in ('drivers','scripts') for p in (root/d).rglob('*')
           if p.is_file() and '__pycache__' not in p.parts}
    need(files=={k for k in spec['files'] if k.startswith(('drivers/','scripts/'))},'Unlisted source')
    return spec


def report(root):
    spec=inputs(root)
    build=root/'build'
    outputs={key:sha(build/key) for key in ARTIFACTS}
    files={p.relative_to(build).as_posix() for p in (build/'signed').rglob('*') if p.is_file()}
    need(files==set(ARTIFACTS[:6]),'Unexpected signed layout')
    info=plistlib.loads((build/(BUNDLE+'Info.plist')).read_bytes())
    need(info['NSPrincipalClass']=='NativeAdrenoMetalDevice' and
         info['CFBundleExecutable']=='NativeAdrenoMetal','Plugin identity')
    receipt=json.loads((build/'signed/bundle-receipt.json').read_bytes())
    metadata=json.loads((build/(BUNDLE+'gpu-build.json')).read_bytes())
    need(receipt['driver_rev']==spec['gitlinks']['NativeMetal'] and receipt['target']=='ios27'
         and receipt['driver']=='NativeAdrenoMetalV2' and receipt['page_size']==4096
         and not receipt['air_cache_entries'] and receipt['air_cache_tar_sha256'] is None
         and not receipt['turnip_runtime'] and not receipt['m2v_runtime']
         and receipt['signed_executable_sha256']==outputs[ARTIFACTS[0]]
         and metadata=={k:v for k,v in receipt.items() if k not in ('signed_executable_sha256','cdhash')},
         'Bundle receipt mismatch')
    for key,kind in [(ARTIFACTS[0],8),('signed/vktest',2)]:
        raw=(build/key).read_bytes()
        magic,cpu,subtype,filetype=struct.unpack_from('<IIII',raw)
        need((magic,cpu,subtype&0xffffff,filetype)==(0xfeedfacf,0x100000c,2,kind),'Wrong arm64e object')
        need(all(s not in raw for s in (b'NX769J.NativeMetal.',b'NX769J NATIVEPRESENT',
             b'NX769J JOINT',b'nx_present_joint',b'nx_ub_stage',b'NativeGopScanout.h')), 'Legacy presenter in '+key)
    log=(build/'host-audit.log').read_text(errors='replace')
    need(log.count('valid on disk')==2 and log.count('Page size=4096')==2 and
         log.count('Signature=adhoc')==2 and 'AUDIT PASS:' in log and
         'CDHash='+receipt['cdhash'] in log,'Missing signature or PAC audit')
    hashes=re.findall(r'^CDHash=([0-9a-f]{40})$',log,re.M)
    need(len(set(hashes))==2 and hashes[0]==receipt['cdhash'],'Unexpected signing identities')
    mapping=(build/'work/NativeAdrenoMetal.map').read_text(errors='replace')
    need(all(k in mapping for k in ('RustPacBoundary.o','libnative_metal_v2_ffi_pac.a',
         'libpm4_a740.a','libair_to_nir.a','libfreedreno_ir3.a')), 'Source link map incomplete')
    return dict(input_sha256=sha(root/'source-inputs.json'),files=outputs,plugin_cdhash=hashes[0],
                vktest_cdhash=hashes[1],target='ios27',architecture='arm64e',page_size=4096,
                mesa_archives=spec['mesa_archives'],mesa_checkout_verified=False,
                gitlinks=spec['gitlinks'],core=spec['core'],seed_entries=0,hardware_tested=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-only',action='store_true')
    if parser.parse_args().source_only:
        print('PASS',len(inputs(ROOT)['files']),'pinned input files')
    else:
        result=report(ROOT)
        with (ROOT/'build/host-audit.json').open('x') as f:json.dump(result,f,indent=2)
        print('PASS signed NativeMetal V2 and vktest',result['plugin_cdhash'],result['vktest_cdhash'])
