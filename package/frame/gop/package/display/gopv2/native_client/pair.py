#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Validate signed iOS 27 products locally. Keep all unrelated R409 records intact."""
import argparse
from hashlib import sha1, sha256
import json
from pathlib import Path
import plistlib
import runpy
import struct
import zlib

HERE=Path(__file__).resolve().parent
BOARD=HERE.parents[3]
A=runpy.run_path(str(HERE/'audit.py'))
CARRIER=runpy.run_path(str(BOARD/'scripts/nx769j_metal_pair.py'))
need=CARRIER['require']
read=CARRIER['read_file']
sha=CARRIER['sha']
PLUGIN=CARRIER['PLUGIN']
INFO=CARRIER['INFO']
SEAL=CARRIER['SEAL']
META='NativeAdrenoMetal.bundle/gpu-build.json'
BASE='6366f2fcbc2165ee54bf5c3076e57b85a1b56696ad9e44c27876e2a217d68d03'
STAGE='07c07e37387a0a06432d5b38555f771db31e9ccb9c6f48012cb2a110c8f49464'
PLUGIN_ID='org.blu-sharky.NativeAdrenoMetal'
PROBE_ID='org.unixnu.nmgpubench'
SIGNED_MAP={'addons/'+p:p for p in (PLUGIN,INFO,SEAL,META)}
SIGNED_MAP['bin/vktest']='vktest'
TRANSFER=('source.tar.gz','build.result','build.log','build/host-audit.json',*('build/'+k for k in A['ARTIFACTS']))
MAC_SHA='70424d17cef9a552a0ec41d1c8b2b973ab936e3da35cf7227db4400e5473457c'


def decode(raw):
    return json.loads(raw,object_pairs_hook=CARRIER['unique_object'])


def decode_addon(raw):
    """The pre-existing 17 records retain their positional contract."""
    need(len(raw)>=24 and struct.unpack_from('<8sIIQ',raw)==(b'NGPUADD2',18,0,len(raw)),
         'Expected exactly 18 NGPUADD2 records')
    records={}
    cursor=24
    for i in range(18):
        start=cursor
        need(cursor+24<=len(raw),'Truncated member')
        n,mode,size,packed=struct.unpack_from('<IIQQ',raw,cursor)
        cursor+=24
        need(2<=n<=160 and mode in (0o644,0o755) and 0<size<=64<<20 and 0<packed<=len(raw),
             'Invalid member shape')
        name=raw[cursor:cursor+n]
        cursor+=(n+7)&~7
        need(name.endswith(b'\0') and b'\0' not in name[:-1] and not any(raw[start+24+n:cursor]),
             'Invalid name or padding')
        key=name[:-1].decode('ascii')
        need(key not in records and all(part not in ('','.','..') for part in key.split('/'))
             and '\\' not in key and (key=='addons/'+META)==(i==17),'Unexpected member path')
        end=cursor+packed
        cursor=(end+7)&~7
        need(cursor<=len(raw) and not any(raw[end:cursor]),'Invalid member extent')
        inflater=zlib.decompressobj()
        data=inflater.decompress(raw[end-packed:end],size+1)
        need(inflater.eof and not inflater.unused_data and len(data)==size,'Corrupt member '+key)
        records[key]=(mode,data,raw[start:cursor])
    need(cursor==len(raw),'Unexpected trailing bytes')
    return records


def _signature_api():
    # Reuse all bounds and SHA-256 page checks. Only the exact platform
    # tuple and the two official signing identifiers change from R409.
    text=(BOARD/'scripts/nx769j_metal_pair.py').read_bytes()
    need(sha(text)=='9c479db653b1777e246ba2bed15701847c1f682ad929040e22b950489eacd180',
         'Changed local CodeDirectory verifier')
    source=text.decode().split('def macho(',1)[1].split('def validate(',1)[0]
    for old,new in (
        ('(2, 0x1a0500, 0x1a0500)', '(2, 0x1b0000, 0x1a0500)'),
        ('Expected iPhoneOS 26.5','Expected iOS 27.0 and iPhoneOS 26.5 SDK'),
        ('com.unixnu.nx769j.NativeAdrenoMetal',PLUGIN_ID),
        ('identifier.startswith(b"nm-gpubench-")', 'identifier == b"'+PROBE_ID+'\\0"')):
        need(source.count(old)==1,'Unexpected original signature contract')
        source=source.replace(old,new)
    api=dict(CARRIER)
    exec(compile('def macho('+source,'<D94AP:CodeDirectory>','exec'),api)
    return api


signature=_signature_api()['signature']


def dependency_set(records):
    names=set()
    for item in records:
        cmd,length,offset=struct.unpack_from('<III',item)
        need(cmd==12 and length==len(item) and 24<=offset<len(item),'Unexpected loader path or dylib type')
        name=item[offset:].split(b'\0',1)[0].decode('ascii')
        need(name.startswith(('/System/Library/','/usr/lib/')) and name not in names,'Non-system or duplicate library')
        names.add(name)
    return names


def signed_content(entries,plugin,current=True):
    external={1:entries['addons/'+INFO][1],3:entries['addons/'+SEAL][1]} if plugin else {}
    key='addons/'+PLUGIN if plugin else 'bin/vktest'
    check=signature if current else CARRIER['signature']
    return check(entries[key][1],plugin,external)


def validate_bundle(entries,host):
    need(SIGNED_MAP.keys() <= entries.keys(), 'Missing signed plugin, probe or metadata')
    need(entries['addons/'+PLUGIN][0]==entries['bin/vktest'][0]==0o755 and
         all(entries['addons/'+key][0]==0o644 for key in (INFO,SEAL,META)),'Incorrect Mach-O or resource mode')
    info=plistlib.loads(entries['addons/'+INFO][1])
    need(info['CFBundleIdentifier']==PLUGIN_ID and info['NSPrincipalClass']=='NativeAdrenoMetalDevice' and
         info['CFBundleExecutable']=='NativeAdrenoMetal' and info['MinimumOSVersion']=='27.0' and
         info['CFBundlePackageType']=='BNDL','Unexpected iOS bundle identity')
    meta=entries['addons/'+META][1]
    sealed=plistlib.loads(entries['addons/'+SEAL][1])
    files=sealed['files']
    strong=sealed['files2']
    need(set(strong)=={'gpu-build.json'} and set(files)=={'Info.plist','gpu-build.json'} and
         strong['gpu-build.json']['hash2']==sha256(meta).digest(),'Missing sealed GPU receipt')
    need(files['gpu-build.json']==sha1(meta).digest() and files['Info.plist']==sha1(entries['addons/'+INFO][1]).digest(),
         'Legacy seal differs')
    for name in SIGNED_MAP:
        need(host['files']['signed/'+SIGNED_MAP[name]]==sha(entries[name][1]),'Signed file mismatch '+name)
    gpu=decode(meta)
    need(gpu['driver_rev']==host['gitlinks']['NativeMetal'] and gpu['page_size']==4096 and
         gpu['target']=='ios27' and gpu['air_cache_entries']==0 and gpu['air_cache_tar_sha256'] is None and
         not gpu['m2v_runtime'] and not gpu['turnip_runtime'],'Unapproved bundle metadata')
    binary=entries['addons/'+PLUGIN][1]
    need(not any(t in binary for t in (b'fb-bgra=1',b'CA_FORCE_FP16_FRAMEBUFFER',
                                      b'CA_FP16_MIN_HEADROOM')), 'Injected CA format selection')
    for name in (b'ca-free-wakeup=1',b'NativeAdrenoMetal.publish',
                 b'd16@0:8',b'v28@0:8^v16B24',b'B36@0:8^v16I24Q28'):
        need(name in binary,'Missing display contract '+name.decode())
    return gpu


def verify_transport(folder):
    inventory=folder/'mac-sha256.txt'
    need(sha(read(folder,inventory.name,65536))==MAC_SHA,'Changed Mac transfer inventory')
    entries={}
    for line in read(folder,inventory.name,65536).decode().splitlines():
        h,n=line.split()
        need(n in TRANSFER and n not in entries and sha(read(folder,n,128<<20))==h,
             'Unknown transfer path or digest '+n)
        entries[n]=h
    need(set(entries)==set(TRANSFER) and read(folder,'build.result',16).strip()==b'0',
         'Missing transfer files or failed Mac compilation')
    return entries


def check_layout(old,new):
    need(len(old)==17 and list(new)==list(old)+['addons/'+META],'Unapproved addon order')
    for key,(mode,blob,raw) in old.items():
        need(new[key][0]==mode,'Changed permissions '+key)
        if key in SIGNED_MAP:
            need(blob!=new[key][1],'Stale signed resource '+key)
        else:
            need(new[key][2]==raw,'Unrelated addon changed '+key)
    need(new['addons/NativeAdrenoMetal.publish'][:2]==(0o644,b'1\n') and
         b'backend NativeMetalV2\nabi 2\n' in new['addons/NativeAdrenoMetal.manifest'][1] and
         {b'backboardd',b'SpringBoard',b'Preferences'}<=set(new['addons/NativeAdrenoMetal.clients'][1].splitlines()),
         'Missing publisher contract')


def assemble(base, build_root):
    base,root=Path(base),Path(build_root)
    raw=read(base,'pair.json',65536)
    need(sha(raw)==BASE,'Wrong R409 control')
    previous=decode(raw)
    src=read(base,'gpuaddon')
    tc=read(base,'trustcache')
    need((sha(src),sha(tc))==(previous['gpuaddon_sha256'],previous['trustcache_sha256']),
         'Wrong R409 payloads')
    old=CARRIER['decode_addon'](src)
    release=read(root,'stage.json',65536)
    need(sha(release)==STAGE,'Wrong build staging identity')
    stage=decode(release)
    need(stage.get('framebuffer_policy')=='upstream' and stage['display_adapter'] is None,
         'Wrong framebuffer policy')
    need(sha(read(root,'source.tar.gz'))==stage['archive_sha256'] and
         sha(read(root,'tree.json'))==stage['tree_sha256'] and
         sha(read(root/'final-source','source-inputs.json'))==stage['inputs_sha256'],
         'Unverified source archive')
    identity=A['inputs'](root/'final-source')
    checks=verify_transport(root)
    build=root/'build'
    host=decode(read(build,'host-audit.json',1<<20))
    need(host['gitlinks']==stage['gitlinks'] and host['core']==stage['core'] and
         host['input_sha256']==stage['inputs_sha256'] and host['mesa_archives']==identity['mesa_archives'] and
         not host['mesa_checkout_verified'] and host['hardware_tested'] is False and host['seed_entries']==0 and
         host['page_size']==4096 and host['target']=='ios27' and host['architecture']=='arm64e' and
         host['files']=={n:checks['build/'+n] for n in A['ARTIFACTS']},'Wrong local collection')
    need(stage['gitlinks']['Adreno740']==previous['adreno740_revision'] and
         identity['files']['drivers/Adreno740/NativeAdrenoABI.h']==previous['kernel_abi_sha256'],
         'A750 ABI changed')
    fresh={name:read(build,'signed/'+file) for name,file in SIGNED_MAP.items()}
    body=b''.join(CARRIER['INLINE'](k,mode,fresh[k]) if k in fresh else raw_record
                  for k,(mode,_,raw_record) in old.items())
    meta='addons/'+META
    body+=CARRIER['INLINE'](meta,0o644,fresh[meta])
    addon=struct.pack('<8sIIQ',b'NGPUADD2',18,0,len(body)+24)+body
    new=decode_addon(addon)
    check_layout(old,new)
    gpu=validate_bundle(new,host)
    log=read(build,'host-audit.log').decode(errors='replace')
    need(log.count('valid on disk')==2 and log.count('Signature=adhoc')==2 and
         log.count('Page size=4096')==2 and 'AUDIT PASS:' in log,'Incomplete host verification')
    mapping=read(build,'work/NativeAdrenoMetal.map',128<<20)
    need(all(x in mapping for x in (b'RustPacBoundary.o',b'libnative_metal_v2_ffi_pac.a',
         b'libpm4_a740.a',b'libair_to_nir.a',b'libfreedreno_ir3.a')),'Incomplete link map')
    receipt=decode(read(build,'signed/bundle-receipt.json'))
    need(dict(gpu,cdhash=host['plugin_cdhash'],signed_executable_sha256=sha(fresh['addons/'+PLUGIN]))==receipt,
         'Code receipt mismatch')
    signatures={}
    dependencies={}
    for key,plugin in (('plugin',True),('vktest',False)):
        prior=signed_content(old,plugin,False)
        current=signed_content(new,plugin)
        need(current[0]==host[key+'_cdhash'] and current[0]!=prior[0] and
             'CDHash='+current[0] in log,'Stale or conflicting '+key+' identity')
        need(current[2][1]==prior[2][1],'Changed requirements or entitlements '+key)
        original=dependency_set(prior[2][0])
        actual=dependency_set(current[2][0])
        need(actual<=original and {'/usr/lib/libSystem.B.dylib','/usr/lib/libobjc.A.dylib',
             '/System/Library/Frameworks/Metal.framework/Metal'}<=actual,'Unexpected dependencies '+key)
        signatures[key]=current[:2]
        dependencies[key]=sorted(actual)
    lo,hi=CARRIER['OFFSETS'][2:4]
    need(len(tc)==CARRIER['OFFSETS'][-1] and struct.unpack_from('<5I',tc)==(4,*CARRIER['OFFSETS'][:-1]) and
         tc[lo:hi]==CARRIER['gpu_module'](previous['plugin_cdhash'],previous['vktest_cdhash']),
         'Wrong installed GPU trust module')
    module=CARRIER['gpu_module'](signatures['plugin'][0],signatures['vktest'][0])
    trust=tc[:lo]+module+tc[hi:]
    need(len(trust)==len(tc) and trust[:lo]==tc[:lo] and trust[hi:]==tc[hi:] and
         all(trust.count(bytes.fromhex(signatures[k][0]))==1 and
             bytes.fromhex(previous[k+'_cdhash']) not in trust for k in signatures),'Trust inventory drift')
    sizes=sum(len(blob)for k,(_,blob,_)in new.items() if k.startswith('addons/') or k=='bin/vktest')
    need(sizes<=20*1024*1024,'Generation exceeds the HFSX limit')
    report=dict(build='24A446',target='ios-27.0.1-24A446',backend='NativeMetalV2',architecture='arm64e',
                core_revision=stage['core'],nativemetal_revision=stage['revision'],
                adreno740_revision=stage['gitlinks']['Adreno740'],gop_revision=stage['gitlinks']['GopFramebuffer'],
                kernel_abi_sha256=previous['kernel_abi_sha256'],base_pair_sha256=BASE,
                source_archive_sha256=stage['archive_sha256'],build_manifest_sha256=checks['build/host-audit.json'],
                gpuaddon_sha256=sha(addon),trustcache_sha256=sha(trust),
                plugin_sha256=sha(fresh['addons/'+PLUGIN]),plugin_cdhash=signatures['plugin'][0],
                plugin_pages=signatures['plugin'][1],vktest_sha256=sha(fresh['bin/vktest']),
                vktest_cdhash=signatures['vktest'][0],vktest_pages=signatures['vktest'][1],
                entries=len(new),gpuaddon_bytes=len(addon),trustcache_bytes=len(trust),
                generation_bytes=sizes,page_size=4096,ca_note=False,seed_entries=0,hardware_tested=False,
                signed_files={k:sha(v)for k,v in fresh.items()},dependencies=dependencies)
    return addon,trust,report


def verify_pair(base,build_root,out):
    addon,trust,report=assemble(base,build_root)
    need(read(out,'gpuaddon')==addon and read(out,'trustcache')==trust and
         decode(read(out,'pair.json',65536))==report,'Mismatched NativeMetal V2 payloads')
    return report


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--base',type=Path,required=True,help='Approved R409 pair directory')
    cli.add_argument('--root',type=Path,required=True,help='Verified official build root')
    cli.add_argument('--check',action='store_true',help='Read an existing pair')
    a=cli.parse_args()
    out=a.root/'pair'
    if not a.check:
        need(not out.exists() and not out.is_symlink() and not out.resolve().is_relative_to(a.base.resolve()),
             'Expected a new output directory')
        addon,trust,report=assemble(a.base,a.root)
        out.mkdir()
        for name,data in (('gpuaddon',addon),('trustcache',trust),
                          ('pair.json',(json.dumps(report,indent=2)+'\n').encode())):
            with (out/name).open('xb') as stream:stream.write(data)
    validated=verify_pair(a.base,a.root,out)
    print('PAIR',sha(read(out,'pair.json',65536)),json.dumps(validated,indent=2))


if __name__=='__main__':
    main()
