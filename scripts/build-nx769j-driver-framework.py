#!/usr/bin/env python3
"""Build the source-driven driver registry and lifecycle archive for native XNU."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import runpy
import sys
import os
from nx769j_driver_plan import resolve,emit,emit_bindings,ROOT
TREE=Path(__file__).resolve().parents[1]


def build(args):
    plan=resolve(args.manifest)
    resident_mode = os.environ.get('XNU_RESIDENT_IO') == '1'
    if args.tree:
        for config in (args.tree / '.config', args.tree.parent / '.config',
                       args.tree.parent.parent / '.config'):
            resident_mode = resident_mode or (
                config.is_file() and 'CONFIG_XNU_RESIDENT_IO=y' in config.read_text())
    if resident_mode:
        pending=[m['name'] for m in plan['modules'] if not m['deferred'] and m['native_binding']!='implemented']
        if pending:raise ValueError('Missing ordered adapters: '+', '.join(pending))
    elif args.require_bindings and not plan['native_bindings_complete']:
        raise ValueError('native adapters pending: '+', '.join(m['name'] for m in plan['modules'] if m['native_binding']!='implemented'))
    local_power = os.environ.get('NX769J_LOCAL_POWER', '0')
    if local_power not in ('0', '1') or (local_power == '1' and
            (not resident_mode or os.environ.get('UNIXNU_IPSW_BUILD') != '24A446')):
        raise ValueError('Local power requires a resident 24A446 build')
    adsp = os.environ.get('NX769J_RESIDENT_ADSP', '0')
    if adsp not in ('0', '1') or (adsp == '1' and local_power != '1'):
        raise ValueError('Resident ADSP staging requires the resident peripheral worker')
    q6 = os.environ.get('NX769J_Q6_PREPARE', '0')
    if q6 not in ('0', '1') or (q6 == '1' and adsp != '1'):
        raise ValueError('Q6 prepare requires a resident ADSP payload')
    cooling = os.environ.get('NX769J_FAN_AUTO', '0')
    orderly = os.environ.get('NX769J_ORDERLY_EDL', '0')
    if orderly not in ('0', '1') or (orderly == '1' and cooling != '1'):
        raise ValueError('Final GPU parking requires the managed resident power owner')
    persistent = (os.environ.get('NX769J_HFS_SHADOW') == '0' and
                  os.environ.get('NX769J_HFS_16G') == '1' and
                  os.environ.get('NX769J_HFS_BV4') == '1' and
                  os.environ.get('NX769J_APFS_APP_ALIAS') == '1')
    if cooling not in ('0', '1') or (cooling == '1' and
            (local_power != '1' or not args.tree or
             (os.environ.get('NX769J_HFS_SHADOW') != '1' and not persistent))):
        raise ValueError('Managed cooling requires local power and a supervised Data profile')
    control = os.environ.get('NX769J_TCS_CONTROL', '0')
    if persistent and (control != '0' or (q6 == '1' and cooling != '1')):
        raise ValueError('Persistent Q6 preparation requires managed cooling and no TCS experiment')
    if control not in ('0', '1') or (control == '1' and (q6 != '1' or cooling != '1')):
        raise ValueError('TCS0 control requires Q6 preparation and managed cooling')
    votes = os.environ.get('NX769J_VOTE_SNAPSHOT', '0')
    if votes not in ('0', '1') or (votes == '1' and control != '1'):
        raise ValueError('DRV2 observation requires the TCS0 control')
    lpass = os.environ.get('NX769J_LPASS_CONTROL', '0')
    if lpass not in ('0','1') or (lpass == '1' and votes != '1'):
        raise ValueError('LPASS control requires the calibrated DRV2 survey')
    args.out.mkdir(parents=True,exist_ok=True)
    generated=args.out/'Nx769jDriverTable.c';generated.write_text(emit(plan),encoding='utf-8')
    bindings=args.out/'Nx769jDriverBindings.c';bindings.write_text(emit_bindings(plan),encoding='utf-8')
    (args.out/'plan.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf-8')
    objects=[];commands=[]
    sources=[ROOT/'package/drivers/Nx769jDriverManager.c',generated,bindings,ROOT/'package/drivers/Nx769jPackSlot.c']
    if not resident_mode:
        sources.append(ROOT/'package/drivers/Nx769jResidentBootstrap.c')
    adapter_sources=[ROOT/m['native_adapter']['source'] for m in plan['modules'] if m['native_binding']=='implemented' and not m.get('externalized')]
    if resident_mode:
        # Reuse the process entitlement readers from the same revision as APFS.
        # The board supplies its own static cache implementation and registration.
        repo=ROOT/'3rds/nx789j-hakios-ios26'
        rev=runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-apfs.py'))['REV']
        def reference(name):
            path='patches/xnu-12377/added/libkern/amfi/'+name
            return subprocess.check_output(['git','-C',repo,'show',rev+':'+path]).decode()
        api=reference('miniamfi.c')
        readers=reference('miniamfi_entitlements.cpp')
        api=api[api.index('#include'):api.index('/* libTrustCache:')]+api[api.index('static const amfi_t'):api.index('__startup_func')]
        api=api.replace('static const amfi_t', '#include "Nx769jStaticTrust.inc"\nstatic const amfi_t')
        api=api.replace('.queryGetTCType =', '.queryGetUUID = mini_tc_queryGetUUID,\n\t\t.queryGetTCType =')
        api+='\nextern void nx769j_container_register(void);\nextern void nx769j_amfi_register(void);\nvoid nx769j_static_register(void);\n'
        api+='extern void nx769j_service_ports_register(void);\n'
        api+='void nx769j_static_register(void) { amfi_interface_register(&miniamfi); nx769j_amfi_register(); nx769j_container_register(); nx769j_service_ports_register(); }\n'
        adapter_sources.append(ROOT/'package/drivers/Nx769jAmfiPolicy.c')
        adapter_sources.append(ROOT/'package/drivers/Nx769jContainerQuery.c')
        adapter_sources.append(ROOT/'package/drivers/Nx769jPersona.c')
        adapter_sources.append(ROOT/'package/drivers/Nx769jServicePorts.c')
        adapter_sources.append(ROOT/'package/drivers/Nx769jAmfiService.cpp')
        adapter_sources.append(ROOT/'package/drivers'/('Nx769jResidentBattery.cpp' if local_power == '1'
                                                       else 'Nx769jBatteryStubs.cpp'))
        if local_power == '1':
            adapter_sources.extend([ROOT/'package/drivers/Nx769jResidentPeers.cpp',
                                    ROOT/'package/drivers/Nx769jReport.cpp'])
        if adsp == '1':
            adapter_sources.append(ROOT/'package/drivers/Nx769jResidentAdsp.cpp')
            if q6 == '1':
                adapter_sources.append(ROOT/'package/drivers/Nx769jResidentQ6.cpp')
        readers=readers[readers.index('#include'):readers.index('/*\n * Fallback TeamIdentifier')]
        for name,body in [('ResidentTrust.c',api),('ResidentEntitlements.cpp',readers)]:
            path=args.out/name
            path.write_text(body)
            adapter_sources.append(path)
    sources += list(dict.fromkeys(adapter_sources))
    for source in sources:
        obj=args.out/(source.stem+'.o')
        if source in adapter_sources:
            key=source.name if source.parent==args.out else source.relative_to(ROOT).as_posix()
            identity=hashlib.sha256(key.encode()).hexdigest()[:16]
            obj=args.out/('Adapter-'+identity+'.o')
            if not args.tree:
                raise ValueError('native hardware adapters require the exact XNU --tree compile records')
            tree=args.tree.resolve();sys.path.insert(0,str(tree/'scripts'))
            relative=('iokit/DEVELOPMENT/IOPlatformExpert.cpo.json' if source.suffix=='.cpp' else 'osfmk/DEVELOPMENT/startup.o.json')
            if source.name in ('ResidentTrust.c','Nx769jContainerQuery.c','Nx769jAmfiPolicy.c','Nx769jPersona.c','Nx769jServicePorts.c'):
                relative='bsd/DEVELOPMENT/kern_trustcache.o.json'
            recipe=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'/relative
            record=json.loads(recipe.read_text().strip().rstrip(','))
            compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
            command=compiler(record,obj,source,tree)+['-I',str(ROOT/'package/drivers'),'-mgeneral-regs-only','-mstrict-align']
            if resident_mode:command.append('-DNX769J_RESIDENT_IO=1')
            if orderly == '1' and source.name == 'Nx769jGpuAdapter.cpp':
                command.append('-DNX769J_ORDERLY_EDL=1')
            if q6 == '1' and source.name in ('Nx769jResidentBattery.cpp', 'Nx769jResidentPeers.cpp'):
                command.append('-DNX769J_Q6_PREPARE=1')
            if adsp == '1' and source.name == 'Nx769jResidentPeers.cpp':
                command.append('-DNX769J_RESIDENT_ADSP=1')
            if persistent and source.name == 'Nx769jResidentQ6.cpp':
                command.append('-DNX769J_HFS_16G=1')
            if control == '1' and source.name == 'Nx769jResidentQ6.cpp':
                command.append('-DNX769J_TCS_CONTROL=1')
                if votes == '1':
                    command.append('-DNX769J_VOTE_SNAPSHOT=1')
                    if lpass == '1':
                        command.append('-DNX769J_LPASS_CONTROL=1')
            if source.name == 'ResidentTrust.c':
                profile = os.environ.get('NX769J_METAL_PROFILE', 'r245')
                if profile not in ('r245', 'r272', 'mainline'):
                    raise ValueError('Unknown resident NativeMetal profile')
                if profile == 'mainline':
                    if os.environ.get('UNIXNU_IPSW_BUILD') != '24A446' or os.environ.get('XNU_RESIDENT_IO') != '1':
                        raise ValueError('Mainline NativeMetal requires 24A446 Resident IO')
                    command.append('-DNX769J_METAL_MAINLINE=1')
                    if os.environ.get('NX769J_TB_STACK') == '1':
                        command.append('-DNX769J_TB_STACK=1')
                elif profile == 'r272':
                    command.append('-DNX769J_METAL_R272=1')
            if source.suffix=='.cpp':
                command.append('-Wno-missing-field-initializers')
            subprocess.run(command,cwd=record['directory'],check=True)
            commands.append(command);objects.append(obj)
            continue
        command=[args.clang,'--target=arm64e-apple-ios27.0','-std=c11','-O2','-ffreestanding',
                 '-mkernel','-fno-stack-protector','-mgeneral-regs-only','-mstrict-align',
                 '-fptrauth-function-pointer-type-discrimination','-Wall','-Wextra','-Werror',
                 '-I',str(ROOT/'package/drivers'),'-c',str(source),'-o',str(obj)]
        subprocess.run(command,check=True);commands.append(command);objects.append(obj)
    if args.tree:
        tree=args.tree.resolve()
        recipe=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
        record=json.loads(recipe.read_text().strip().rstrip(','))
        sys.path.insert(0,str(tree/'scripts'))
        compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
        source=ROOT/'package/drivers/Nx769jDriverBoot.c'
        obj=args.out/'Nx769jDriverBoot.o'
        command=compiler(record,obj,source,tree)+['-I',str(ROOT/'package/drivers'),'-mgeneral-regs-only','-mstrict-align']
        if resident_mode:command.append('-DNX769J_RESIDENT_IO=1')
        if cooling == '1':command.append('-DNX769J_FAN_AUTO=1')
        if orderly == '1':command.append('-DNX769J_ORDERLY_EDL=1')
        subprocess.run(command,cwd=record['directory'],check=True);commands.append(command);objects.append(obj)
    archive=args.out/'libNX769JDrivers.a'
    # ar rcs otherwise retains members removed from a newer manifest.
    archive.unlink(missing_ok=True)
    command=[args.ar,'rcs',str(archive),*map(str,objects)]
    subprocess.run(command,check=True);commands.append(command)
    symbols=subprocess.check_output([args.nm,'--defined-only','--extern-only',str(archive)],text=True)
    defined={line.split()[-1] for line in symbols.splitlines() if len(line.split())>=3}
    for name in ('nx769j_drivers_initialize','nx769j_drivers_start','nx769j_drivers_quiesce',
                 'nx769j_driver_definitions','nx769j_driver_count'):
        if '_'+name not in defined:raise ValueError('missing native framework export '+name)
    for row in plan['modules']:
        if row['native_binding']=='implemented':
            symbol=row.get('pack_symbol') if row.get('externalized') else row['native_adapter']['export']
            if '_'+symbol not in defined:
                raise ValueError('native adapter did not define its operations table: '+row['name'])
    if ('_nx769j_q6_offer' in defined) != (q6 == '1') or ('_nx769j_q6_observe' in defined) != (q6 == '1'):
        raise ValueError('Q6 endpoint binding mismatch')
    if ('_nx769j_resident_adsp_prepare' in defined) != (adsp == '1'):
        raise ValueError('Resident ADSP staging symbol mismatch')
    if ('_nx769j_local_power_sample' in defined) != (local_power == '1'):
        raise ValueError('Local power provider does not match the selected build')
    if args.tree:
        for name in ('nx769j_native_driver_startup','nx769j_native_driver_quiesce'):
            if '_'+name not in defined:raise ValueError('missing kernel lifecycle hook '+name)
    record={'role':'native-driver-organization-framework','device':'NX769J','os':plan['os'],
        'local_power_estimate':local_power == '1', 'private_adsp_stage':adsp == '1', 'q6_prepare':q6 == '1',
        'orderly_edl':orderly == '1',
        'local_cooling_owner':cooling == '1',
        'tcs_control':control == '1',
        'vote_snapshot':votes == '1',
        'lpass_control':lpass == '1',
        'arch':'arm64e','module_count':len(plan['modules']),'native_bindings_complete':plan['native_bindings_complete'],
        'hardware_qualified':False,'kernel_boot_object':bool(args.tree),'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
        'plan_sha256':hashlib.sha256((args.out/'plan.json').read_bytes()).hexdigest(),
        'commands':commands,'symbols':symbols,'source_sha256':{str(p.relative_to(ROOT) if p.is_relative_to(ROOT) else p):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in dict.fromkeys([args.manifest.resolve(),ROOT/'package/drivers/Nx769jDriverManager.c',
            ROOT/'package/drivers/Nx769jDriverManager.h',ROOT/'package/drivers/Nx769jDriverBoot.c',
            ROOT/'package/drivers/Nx769jResidentBootstrap.c',
            ROOT/'scripts/build-nx769j-driver-framework.py',ROOT/'scripts/nx769j_driver_plan.py',
            *adapter_sources, *([ROOT/'package/drivers/Nx769jStaticTrust.inc'] if resident_mode else []),
            *([ROOT/'package/drivers/Nx769jLocalPower.h',ROOT/'package/drivers/Nx769jVoltageHold.h']
              if resident_mode and local_power == '1' else [])])}}
    (args.out/'framework.json').write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8')
    print(f"Built {archive} with {record['module_count']} modules; adapters complete={record['native_bindings_complete']}")
    return record


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--manifest',type=Path,default=ROOT/'package/drivers/modules.json')
    cli.add_argument('--out',type=Path)
    cli.add_argument('--clang',default='clang')
    cli.add_argument('--ar',default='llvm-ar')
    cli.add_argument('--nm',default='llvm-nm')
    cli.add_argument('--tree',type=Path,help='compile kernel boot/quiesce entry against this exact XNU compile record')
    cli.add_argument('--require-bindings',action='store_true',help='refuse native release assembly until every module has an implemented adapter')
    try:
        args=cli.parse_args()
        if args.out is None:
            if os.environ.get('XNU_RESIDENT_DRIVERS')!='1':
                print('NX769J native driver framework disabled for the legacy build')
                raise SystemExit(0)
            args.out=TREE/'build/nx769j-drivers'
            args.rebuild=True
            args.tree=TREE
            args.require_bindings=os.environ.get('XNU_RESIDENT_DRIVERS_REQUIRE_BINDINGS','1')!='0'
        build(args)
    except (ValueError,OSError) as error:cli.error(str(error))
