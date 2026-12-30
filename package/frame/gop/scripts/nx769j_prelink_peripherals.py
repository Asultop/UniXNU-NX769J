# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Bind the WCN replacement and D94AP LPASS clients to one native fileset."""
from pathlib import Path
import subprocess
import runpy
import json
import shutil
import sys
from nx769j_prelink_revival import (BOARD, CORE, WIFI, GOP31, display_profile, METAL_COMMIT, METAL_CORE,
                                      METAL_PAIR, METAL_PLUGIN, need, read, sha, rev)

RADIO417 = runpy.run_path(str(BOARD/'package/radio417/radio.py'))
WCN418 = runpy.run_path(str(BOARD/'package/wcn418/build.py'))
RADIO420 = runpy.run_path(str(BOARD/'package/radio_owner419/build.py'))
RADIO424 = runpy.run_path(str(BOARD/'package/radio_native424/selector.py'))
RADIO425 = runpy.run_path(str(BOARD/'package/radio_native425/selector.py'))
ADRENO433 = runpy.run_path(str(BOARD/'package/display/gopv2/adreno433/selector.py'))
TIMING430 = runpy.run_path(str(BOARD/'package/display/gopv2/timing430/selector.py'))
EPSS430 = runpy.run_path(str(BOARD/'package/display/gopv2/epss430/selector.py'))
RADIO428 = runpy.run_path(str(BOARD/'package/radio_native428/selector.py'))
AUDIO = 'libNx769jPrelinkAudio.a'
SSC = 'libNX769JSsc.a'
LATE = 'NativeIOA2Audio.late.o'
D94 = 'fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95'
IOA2 = '7811db0fe7c533d1b0bffa2031682211769430c5'
SENSOR_REV = '2399474bf91ca7bde0b535b628e609440dfd3cf6'
BASE = {'libArmDTPlatform.a','libArmCpu.a','libNativeLegacyDisplay.late.a',
        'libpthread_kernel.a','libNX769JCdc.a','libShengUfs.a','libNX769JKeys.a',
        'libNX769JBattery.a','libNX769JGpu.a','libNX769JHfs.a','libNX769JCamera.a'}
REQUIRED = {'_native_ioa2_audio_publish_into','_native_ioa2_on_output_dma','_pad_ar_write',
            '_nx769j_aw88261_probe_begin','__ZN8nx_audio14PrelinkSpeaker7receiveEyyPKhjy',
            '__ZN6nx_ssc10QrtrClient6listenENS_4KindERKNS_7ChannelEy',
            '__ZN6nx_ssc10QrtrClient7receiveEytPKhmyRNS_5BatchE',
            '__ZN7nx_wifi8provider9bindOwnerEyRKNS_8platform9ProvidersE',
            '_nx769j_wifi_late','_nx769j_wifi_start','__ZN12nx769j_power8appsDrv2E'}
FORCE = '-Wl,-force_load,'
BT = 'libNX769JBluetooth.a'
ACTUATOR = 'libNX769JHaptics.a'
UFS = 'libShengUfs.a'
MODEM = 'Nx769jMpssWorker.o'
KIWI = 'Nx769jWcnKiwi.o'
WCN_API = {'_nx769j_wcn_preflight','_nx769j_wcn_pdc_prepare','_nx769j_wcn_pdc_stop'}
UBWC = {'_nx769j_prelink_scanout_stop','_nx_pl_ub_start','_nx_pl_ub_online','_nx_pl_ub_take',
        '_nx_pl_ub_latched','_nx_pl_ub_qualify','_nx_pl_ub_close','_nx_pl_ub_disable','_nx_pl_ub_live'}
GOP_UNITS = {'NativeLegacyDisplay.late.o','NativeGOPPresenter.late.o'}
EPSS='ObserverEpss.o'
MODE='Nx769jScanoutMode.o'
PRESENTER='NativeGOPPresenter.late.o'
JOINT_PAIR='d37a9497bcef9bba55eac06f80e926f1b86c7582c3f161472366cf0fd035cbfd'
COMPOSITOR_PAIR='3909c60dfd3bc0dc98fa5527bf5a3204b35132c4430b76bb2ee8842fbf576d6d'
COMPOSITOR_PLUGIN='9cc6194c5a4cbe885e084184173bb8dedd9548ec3d61dfe87f88556fda925adf'
COMPOSITOR_PLUGINS={COMPOSITOR_PAIR:COMPOSITOR_PLUGIN, METAL_PAIR:METAL_PLUGIN}
VERSIONED_PAIRS={JOINT_PAIR,*COMPOSITOR_PLUGINS}
METAL_FILES={'main25.json':'manifest_sha256','pair.json':'pair','verified-build.json':'verified_build',
             'independent-audit.json':'audit','signed-stage.json':'signed_stage'}
MAIN25_JOINT='9c816600415af4f16b972f7adf5d473e82ae74a046fdfe51d2be344c6eb98b94'
JOINT_HOOKS={'_nx769j_joint_note','_nx769j_joint_sequence','_nx769j_joint_ready'}
PREVIOUS_UFS = '743d8645a408fe2d1919f877a7a30b42de4d292c4d0abacd7928b7ffc7e198e2'
ACTUATOR_FW = '8286947193372ba10dc2c67ba5ac963f28da9e8d5f432625e9b014b797db4472'
HANDOFF = {'_nx769j_prelink_wifi_storage_ready', '_nx769j_prelink_wifi_stop',
           '_nx769j_prelink_mpss_stop', '__ZN7nx_mpss5startEv', '_geni_i2c_poll',
           '_native_ioa2_audio_publish_actuator_ops', '_nx769j_haptic_resources',
           '_nx769j_haptic_probe','_nx769j_haptic_start','_nx769j_haptic_service','_nx769j_haptic_stop'}
BT_DATA = 'Nx769jBluetoothBlobs.o'
CAMERA = 'libNX769JCamera.a'
DISPLAY = 'libNativeLegacyDisplay.late.a'
RADIO_SOURCE = '61aa30dbf187a6236f271c5769bd3c3cf736ab0ad9fbb27f5e754ee2addcc1af'
ADVANCED = {'_nx769j_camera_quiesce','_nx769j_camera_late','_opd2404_camera_start',
            '_opd2404_camera_stream_grab_yuy2','_opd2404_uvc_start',
            '__Z19nx769j_camera_grantRKN6nx769j11CameraGrantE',
            '__ZN8nx_audio14PrelinkSpeaker11beginMappedERKNS_10SpeakerDma5GrantEj',
            '_nx769j_prelink_speaker_offer','_nx769j_prelink_audio_prompt',
            '_nx769j_prelink_edge_held','_nx769j_pil_measurements_allowed',
            '_nx769j_bluetooth_start','_nx769j_prelink_bluetooth_bind',
            '_nx769j_prelink_bluetooth_stop'}



def members(directory, archive, pins):
    names = subprocess.check_output(['llvm-ar','t',directory/archive],text=True).splitlines()
    need(names == list(pins), 'Unexpected members in '+archive)
    for name in names:
        obj = directory/name
        need(Path(name).name == name and not obj.is_symlink() and sha(obj)==pins[name],
             'Stale board object '+name)
        raw = obj.read_bytes()
        data = subprocess.check_output(['llvm-ar','p',directory/archive,name])
        need(data in (raw, raw + b'\n'*(-len(raw)%8)), 'Stale member '+name)


def retained_recipe(name):
    # Source paths in .d and command records refer to the original build
    # tree. Replay only unchanged non-graphics checkers at that location.
    path=BOARD/'scripts'/name
    base=BOARD.parent/'UniXNU-NX769J-Prelink'/'scripts'/name
    need(name in ('build-nx769j-prelink-wifi.py','build-nx769j-prelink-battery.py',
                  'build-nx769j-prelink-startup.py') and sha(path)==sha(base),
         'Changed source for retained archive '+name)
    return base


def inputs(core, tree, history, wifi, audio, sensors, previous, out):
    # The old Wi-Fi archive remains the input to the component-preserving refresh.
    subprocess.run([sys.executable,'-B',retained_recipe('build-nx769j-prelink-wifi.py'),
                    '--tree',tree,'--base',history.parent/'r93-rail/wifi',
                    '--kernel',previous,'--out',wifi,'--check'],cwd=out,check=True)
    radio = read(wifi/'wifi-archive.json')
    a, s = read(audio/'audio.json'), read(sensors/'sensors.json')
    need(a['core']==CORE and a['component']==rev(core/'drivers/NativeIOA2Audio')==IOA2 and
         a['abi']=='ios27-24A446' and a['target']=='arm64e-apple-ios27.0' and
         a['donor']==D94 and '197/197 PAC vtable slots exact' in a['audit'] and
         a['archive']==sha(audio/AUDIO) and a['late']==sha(audio/LATE) and
         a['recipe']==sha(tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'),
         'IOAudio2 donor, late bindings or recipe changed')
    for k,h in a['sources'].items():
        p=Path(k).resolve()
        prior=BOARD.parent/'UniXNU-NX769J-Prelink'/'package'
        alt=Path.home()/'unixnu/UniXNU'
        mirror=(BOARD/'package'/p.relative_to(prior) if p.is_relative_to(prior) else
                core/p.relative_to(alt) if p.is_relative_to(alt) else p)
        need((mirror.is_relative_to(BOARD/'package') or mirror.is_relative_to(core)) and sha(mirror)==sha(p)==h,
             'Audio source drift '+k)
    need(len(a['members'])==7 and {'NativeIOA2Core.o','IOAudio2Bindings.o',
          'Nx769jPrelinkSpeaker.o','Nx769jAw88261.o'} <= a['members'].keys(), 'Wrong speaker units')
    members(audio,AUDIO,a['members'])
    need(s['reference']==SENSOR_REV and s['inventory']==dict(remote='adsp',channel='IPCRTR',
         network=2,no_wake_service=400,sensors=dict(accelerometer='lsm6dso', gyroscope='lsm6dso',
         magnetic_field='ak0991x',light='stk_stk3a7x',proximity='stk_stk3a7x')),
         'Wrong SSC route or inventory')
    need(set(s['sha256'])=={SSC,'Nx769jSsc.cpp','Nx769jSsc.h','Nx769jSscEdge.h','Nx769jQrtrPacket.h','redwood_sensors.h','redwood_sensors.c',
                           'redwood_sensors.o','Nx769jSsc.o'}, 'Unexpected sensor archive')
    for k,h in s['sha256'].items():
        path = (BOARD/'package/sensors' if k in ('Nx769jSsc.cpp','Nx769jSsc.h','Nx769jSscEdge.h','Nx769jQrtrPacket.h') else sensors)/k
        need(sha(path)==h, 'Sensor drift '+k)
    members(sensors,SSC,{k:s['sha256'][k] for k in ('redwood_sensors.o','Nx769jSsc.o')})
    return dict(audio=str(audio),sensors=str(sensors),wifi=str(wifi),late=a['late'],
                wireless=radio['combined_sha256'],receipts={str(p):sha(p) for p in
                (audio/'audio.json', sensors/'sensors.json', wifi/'wifi-archive.json')})


def extend(meta, display, bt, camera, original):
    need(meta and bt/'display' == display, 'Bluetooth requires the single matched GCC provider')
    b = read(bt/'bluetooth.json')
    e = read(display/'epss.json')
    base = read(original/'display-mini-hint-bcl/inputs.json')
    revised = read(display/'inputs.json')
    need(b['profile']=='ios-27.0.1-24A446' and b['target']=='arm64e-apple-ios27.0' and
         len(b['members'])==7 and b['bytes']==884969 and b['firmware']['image']['sha256']==RADIO_SOURCE and
         not b['missing'] and b['authority'] is False and b['retained']==23 and
         b['archive_sha256']==sha(bt/BT) and b['blob_sha256']==sha(bt/BT_DATA) and
         b['compile_sha256']==sha(bt/'compile.json') and b['original_display']==base['archive'] and
         b['display_sha256']==sha(display/DISPLAY)==e['archive_sha256']==revised['archive'] and
         e['prelink_bcl'] and e['uart14']==b['uart14'] and
         base['members'].keys()==revised['members'].keys() and
         [n for n,h in base['members'].items() if revised['members'][n]!=h]==['Sm8650Gcc.o'],
         'Unexpected WCN, UART or display replacement')
    for name, pin in b['sources'].items():
        need((BOARD/name).resolve().is_relative_to(BOARD) and sha(BOARD/name)==pin, 'Bluetooth source changed '+name)
    members(bt,BT,b['members'])
    members(display,DISPLAY,revised['members'])
    c = read(camera/'binding-audit.json')
    prior = read(original/'camera/binding-audit.json')
    need(c['packed'] and c['archive_sha256']==sha(camera/CAMERA) and
         c['kernelcache_sha256']==D94 and c['branch_stubs']==215 and c['usb_relocations']==269 and
         all(c[k]==prior[k] for k in ('targets','class_data','pac_slots','remaining','target','baseline_closure')),
         'Camera UVC or D94AP binding mismatch')
    cm = read(camera/'r24-camera/camera-build.json')['source_sha256']
    need('Nx769jCameraLifecycle.h' in cm and all(Path(n).name==n and sha(BOARD/'package/camera'/n)==v
             for n,v in cm.items()), 'Camera input drift')
    meta.update(camera=str(camera),bluetooth=str(bt))
    meta['receipts'].update({str(p):sha(p) for p in
        (bt/'bluetooth.json',display/'epss.json',camera/'binding-audit.json',camera/'r24-camera/camera-build.json')})
    return set(b['required'])|ADVANCED


def mpss_worker(tree, original, out):
    """Rebuild one worker in the validated storage archive, retaining member order."""
    root_stamp=original.parent/'root-read.json'
    root=read(root_stamp)
    need(sha(original)==root['archive'] and (root['archive']==PREVIOUS_UFS or
         ('pair' in root and root['changed']=='NativeUfs.late.o' and
          root['baseline']=='d235d68f909a43ad7730df0f50fc0c46c9453c26b2dc3842121b4103362c44d2')),
         'Unexpected prelink root policy')
    lib = runpy.run_path(str(BOARD/'scripts/build-nx769j-prelink-ufs.py'))
    helper = runpy.run_path(str(tree/'scripts/build-sheng-source-drivers.py'))
    power = runpy.run_path(str(BOARD/'scripts/build-nx769j-prelink-battery.py'))
    recipe = tree/power['RECIPE']
    need(sha(recipe)==power['RECIPE_SHA'], 'Unexpected MPSS C++ recipe')
    record=json.loads(recipe.read_text().strip().rstrip(','))
    storage=BOARD/'package/storage'
    source=storage/'Nx769jMpssWorker.cpp'
    work=out/'modem'
    work.mkdir()
    before=read(original.with_suffix('.json'))['members']
    objs=lib['extract'](original,work/'previous')
    need(list(objs)==list(before) and len(objs)==13 and MODEM in before and
         all(sha(o)==before[name] for name,o in objs.items()),'Changed R395 storage member')
    obj=work/MODEM
    args=['-I',str(tree/'.cache/xnu-work/osfmk'),'-I',str(BOARD/'package/baseband/include')]
    cmd=helper['compile_command'](record,source,obj,args,
        ['-DNATIVE_UFS_SOURCE_API=1','-DNX769J_RAM_DATA=1','-Wno-missing-designated-field-initializers'])
    subprocess.run(cmd,cwd=record['directory'],check=True)
    sources=dict(power['board_sources'](obj.with_suffix('.d'),Path(record['directory'])))
    need({'package/storage/Nx769jMpssWorker.cpp','firmware/charger/owner/NxMpssRecord.h',
          'package/storage/Nx769jMpssTarget.h'}<=sources.keys() and
          b'NX769J MPSS exit mask=' in obj.read_bytes() and b'NX9MPSS2' in obj.read_bytes(),
          'Unpaired MPSS worker')
    objs[MODEM]=obj
    sys.path.insert(0,str(tree/'scripts'))
    lib['archive_result'](work,original,objs)
    report=read(work/'libShengUfs.json')
    need([n for n,h in report['members'].items() if before[n]!=h]==[MODEM],
         'Unexpected storage change outside the worker')
    report.update(command=cmd,sources=sources,baseline=str(original),previous=before,
                  root_stamp=str(root_stamp),root_receipt=sha(root_stamp))
    (work/'modem.json').write_text(json.dumps(report,indent=2)+'\n')
    return work/UFS


def attach(meta, haptics, storage):
    h=read(haptics/'haptics.json')
    need(h['profile']=='ios-27.0.1-24A446' and h['target']=='arm64e-apple-ios27.0' and
         h['firmware']==ACTUATOR_FW and h['audio']==sha(Path(meta['audio'])/AUDIO) and
         sha(haptics/ACTUATOR)==h['archive_sha256'] and
         h['members']['Nx769jHaptic.o']==h['object_sha256'] and
         '_nx769j_haptic_resources' in h['required'], 'Wrong haptic publisher or board inputs')
    if 'Nx769jHapticGeniOwner.o' in h['members']:
        need({'_nx769j_haptic_se4_read','_nx769j_haptic_se4_stop','_nx769j_haptic_se4_inspect'}<=set(h['required']),
             'SE4 ownership interface changed')
    for name,pin in h['sources'].items():
        need((BOARD/name).resolve().is_relative_to(BOARD) and sha(BOARD/name)==pin, 'Actuator input drift '+name)
    members(haptics,ACTUATOR,h['members'])
    meta.update(haptics=str(haptics),modem=str(storage.parent))
    meta['receipts'].update({str(p):sha(p) for p in (haptics/'haptics.json',storage.parent/'modem.json')})
    return HANDOFF|set(h['required'])


def check_root_cadence(folder, root):
    """Match both the staged headers and the archive before MPSS replacement."""
    work=folder/'work'
    pair=root['pair']
    policy=runpy.run_path(str(BOARD/'package/storage/nx769j_root_cadence.py'))
    expected=policy['check_pair'](work,pair)
    original=read(folder/'libShengUfs.json')
    unit='NativeUfs.late.o'
    compiled=(work/unit).read_bytes()
    need(root['changed']==unit and root['archive']==original['archive']==sha(folder/UFS) and
         root['baseline']==original['original']=='d235d68f909a43ad7730df0f50fc0c46c9453c26b2dc3842121b4103362c44d2' and
         root['sha_provider']['slot']==698 and sha(work/unit)==original['members'][unit] and
         root['sources']['Nx769jPrelinkRootRead.h']==pair['inputs']['Nx769jPrelinkRootRead.h'] and
         root['sources']['Nx769jPrelinkUfs.inc']==pair['original_fence'] and
         all(root['sources'][n]==sha(work/n) for n in ('NativeUfs.cpp','RootCommands.h','RootWindowRead.h')) and
         b'dma2=%llu/%llu/%llu/%llu paced=%llu' in compiled and
         (folder/UFS).read_bytes().count(compiled)==1,
         'Changed signed-root cadence archive')
    return expected


def audit_handoff(meta,link,resolve,pins):
    folder=meta['haptics']
    hs=folder+'/haptics.json'
    ms=meta['modem']+'/modem.json'
    h=read(resolve(hs))
    m=read(resolve(ms))
    stamp=resolve(m['root_stamp'])
    root=read(stamp)
    need(sha(stamp)==m['root_receipt'] and root['archive']==m['original'],
         'Reader source or pairing changed')
    pair=root.get('pair',{})
    expected={'NativeUfs.cpp','RootWindowRead.h','Nx769jPrelinkRootPair.h','Nx769jPrelinkUfs.inc'}
    if 'cadence' in pair:
        expected=check_root_cadence(stamp.parent,root)
    elif 'executor' in pair:
        expected.add('Nx769jRootExecutor.h')
    need((root['archive']==PREVIOUS_UFS or ('pair' in root and
          set(pair['generated'])==expected and
          all(sha(stamp.parent/'work'/n)==v for n,v in root['pair']['generated'].items()))),
         'Reader source or pairing changed')
    need(h['firmware']==ACTUATOR_FW and h['audio']==pins[AUDIO] and
         h['archive_sha256']==pins[ACTUATOR]==link['archives'][folder+'/'+ACTUATOR] and
         (HANDOFF|set(h['required']))<=set(link['required']) and
         sha(resolve(m['baseline']))==m['original'] and
         (RADIO424['storage'](meta,link,resolve,pins,m) if 'radio424' in meta else
          m['archive']==pins[UFS]==link['archives'][meta['modem']+'/'+UFS]) and
         list(m['members'])==list(m['previous']) and len(m['members'])==13 and
         [n for n,hsh in m['members'].items() if m['previous'][n]!=hsh]==[MODEM],
         'Missing R396 peripheral inputs')
    return {hs,ms}


def kiwi(meta, directory):
    stamp=directory/'kiwi.json'
    k=read(stamp)
    need(k['profile']=='ios-27.0.1-24A446' and k['target']=='arm64e-apple-ios27.0' and
         k['exports'] and set(k['exports'])==WCN_API and not k['grant'] and
         k['native']=='4d31e6664689785032b977a2bb4921efdef1c009ace5c80521a9d0597a6a3f58' and
         k['wifi']==meta['receipts'][meta['wifi']+'/wifi-archive.json'] and
         k['bluetooth']==meta['receipts'][meta['bluetooth']+'/bluetooth.json'] and
         k['object_sha256']==sha(directory/KIWI), 'Unexpected WCN platform inputs')
    for name,pin in k['sources'].items():
        need((BOARD/name).resolve().is_relative_to(BOARD) and sha(BOARD/name)==pin,'WCN input drift '+name)
    meta['kiwi']=str(directory)
    meta['receipts'][str(stamp)]=sha(stamp)
    return WCN_API


WAKE='LegacyDisplayProbe.o'
CONTINUITY_PARENT='cd55d0e034e694813436dc867e1f5b8b8893c89d1586caf8cef673cd12822053'


CONTINUITY_21='5935145e329992b375b91dfe0f6fe84221fdadb243e922b067fb95fcd5bb325e'
CONTINUITY_22='45d13a3bd5c04a07b56d03f2dc70a8417b49b45b57fcedd3a89a7558edf5bb16'


CONTINUITY_23='d3c144b5f5caffb14fa86469a555f869c5aac5f52c349c816a4cb279d80559d3'
RETRY_JOINT='ec3969556ad7db2bd3724eade4d9359986b666409215d1c84dba1ca4cc46466a'
LINEAR_EDGE='_nx_pl_ub_linear'
CONTINUITY_24='ca568b9a1ee9711a967e50daa8b88ab994535cb01216f03ae51b9d6a5126f88e'
SUSTAIN_JOINT='44407aa1ab23bf42506c9179b88ebda20bb4af7d22fae4e806baae3e580158af'
SUSTAIN_HOOKS={'_nx769j_sustained_'+n for n in ('active','start_us','end_us','status','init','flush')} | {
    '_nx769j_sr_receipt','_nx769j_producer_snapshot'}
SUSTAIN_UNITS={'GopPreview.o','GoodixTouch.o'}
CONTINUITY_25='536be98993013113727c45b2398a51e0f688e95888307100dec0565108fcf17f'
CONTINUITY_26='a9f720933f5fa29da87d32bb658579bc297eaf893ae6b97e68253c2820872680'
LIVE_STATUS='_nx769j_display_dpu_live_status'
LIVE_JOINT='98846081acff3a9395082f942d28357fefc89ebca3967d72b56e174d3b217418'
SUSTAINED={CONTINUITY_24,CONTINUITY_25,CONTINUITY_26}


FRESH_JOINT='ed66aebcaf46e1ae64665e5b94ee824cc19b8f88e90bad9a5ef4d99cd47006fe'
FRESH_HOOK='_thread_call_isactive'
SETTLED_JOINT='0e0d520e2a4a5b9137a3bac6293b4b881b45d4fde74c4c3572af41f52f162f53'
REUSED_APPS='aac9f3aa19286cb200e57224a14fadc316dcf3f7cfe91a902c7842a770220d5a'
REUSED_HEADER='b5e45fdc74419249ce7e7d938df94990956e8298db7000f5adb75f1135128f58'


def joint_pin(display_id,record):
    if 'main25' in record:
        meta=record['main25']
        need(display_id==CONTINUITY_26 and 'fresh' in record and
             record['fresh']['parent']==LIVE_JOINT and record['fresh']['recheck']==FRESH_HOOK and
             meta['parent']==FRESH_JOINT and meta['display']==display_id and
             meta['kernel_core']==CORE and meta['user_core']==METAL_CORE and
             meta['native_metal_revision']==METAL_COMMIT and meta['retained']==42 and
             meta['plugin']==record['plugin_sha256']==METAL_PLUGIN and
             meta['pair']==record['pair_sha256']==METAL_PAIR, 'Wrong main25 composition stack')
        if 'settled' in record:
            run=record['settled']
            need(run==meta['settled'] and run['parent']==MAIN25_JOINT and
                 run['generation']==REUSED_HEADER and run['minimum_ns']==30000000000 and
                 run['minimum_periods']==3600 and run['maximum_retries']==2,
                 'Changed stable run or installed client')
            return SETTLED_JOINT
        return MAIN25_JOINT
    if 'fresh' in record:
        need(display_id==CONTINUITY_26 and record['fresh']['parent']==LIVE_JOINT and
             record['fresh']['recheck']==FRESH_HOOK,'Wrong recovery generation')
        return FRESH_JOINT
    return LIVE_JOINT if display_id==CONTINUITY_26 else SUSTAIN_JOINT


MODERN={CONTINUITY_22,CONTINUITY_23}|SUSTAINED


def sustain_units(proof):
    if 'sustained' not in proof:
        return set()
    item=proof['sustained']
    need(item['parent']==CONTINUITY_23 and item['requires']=='_nx769j_sr_receipt' and
         set(item['changed'])==SUSTAIN_UNITS|{'NativeLegacyDisplay.late.o'} and
         all(proof['generated'][k]==h for k,h in item['changed'].items()),
         'Mismatched sustained members')
    if 'live' in proof:
        live=proof['live']
        smmu='Nx769jDpuSmmu.o'
        need(live['parent']==CONTINUITY_25 and live['original']==proof['original'][smmu] and
             live['changed']=={smmu:proof['generated'][smmu]} and live['status']==LIVE_STATUS and
             [live[k] for k in ('invalid','valid','busy','attempts','retained')]==[0,1,2,1,23],
             'Unpaired DPU map generation')
        return SUSTAIN_UNITS|{smmu}
    return SUSTAIN_UNITS


def display_parent(path):
    # Preserve the exact original presenter and the matching GPU ABI.
    # The signed overlay identifies all changed work-loop and measurement units.
    proof=read(path)
    if 'continuity' not in proof:
        return sha(path)
    c=proof['continuity']
    need(sha(path) in MODERN|{CONTINUITY_21} and
         c['parent']==CONTINUITY_PARENT and
         c['original']=='711e6e76490fce16e8e4b25808f500a88e00081193f2bb40e0928ddc482c84b4' and
         c['unlock']=='090fb5e166929819d227149cd6fc32867f71f3e9eaa82e2aea71f2ebae56da6e' and
         c['probe']==proof['generated'][WAKE]=='a789a7eec5403a12f281a90550b178c576ae9be94f5d1264dae929e880b081b4' and
         c['legacy']==proof['generated']['NativeLegacyDisplay.late.o'] and
         proof['mode_sha256']=='4b220070aecc4a5302ca15dd189005c28d1cb5caf93a5e7122c6fc7128639301' and
         proof['generated'][PRESENTER]=='975d2890a551c1f16b1f3bbe04ea61175325ad03b5187dc7760c4dc21e6eb8a2',
         'Unexpected parent or component in the display continuity build')
    return c['parent']


def check_joint(folder, display, application):
    modern=application.get('pair_sha256') in COMPOSITOR_PLUGINS
    display_id=sha(display/'ubwc.json')
    need(modern==(display_id in MODERN),'Cross-generation display pairing')
    if display_id in SUSTAINED:
        pin=joint_pin(display_id,read(folder/'joint.json'))
        need(sha(folder/'joint.json')==pin,'Unpaired sustained observer')
        if pin in (MAIN25_JOINT,SETTLED_JOINT):
            need(application['pair_sha256']==METAL_PAIR and
                 application['metal']['receipt']['nativemetal_revision']==METAL_COMMIT,
                 'New kernel requires the matching signed client')
            need((pin==SETTLED_JOINT)==bool(application.get('reuse_only')),'Wrong installation policy')
            module=('package/display/sustained/settled/build.py' if pin==SETTLED_JOINT else
                    'package/gpu/composition_kernel/main25/pair.py')
            api=runpy.run_path(str(BOARD/module))
            return api['check_joint'](folder,display,application,display_parent)
        need(application['pair_sha256']==COMPOSITOR_PAIR,'New client on historical display')
        if pin==FRESH_JOINT:
            api=runpy.run_path(str(BOARD/'package/gpu/composition_kernel/irq_requalify/pair.py'))
            return api['check_joint'](folder,display,application,display_parent)
        adapter='build_live.py' if display_id==CONTINUITY_26 else 'presenter.py'
        api=runpy.run_path(str(BOARD/'package/display/sustained'/adapter))
        return api['check_joint'](folder,display,application,display_parent)
    need(application.get('pair_sha256')!=METAL_PAIR,'Missing 46e522aa GPU bridge')
    if display_id==CONTINUITY_23:
        need(sha(folder/'joint.json')==RETRY_JOINT, 'Unpaired linear confirmation callback')
        api=runpy.run_path(str(BOARD/'package/gpu/composition_kernel/build_recovery.py'))
        return api['check_joint'](folder,display,application,display_parent)
    if modern:
        api=runpy.run_path(str(BOARD/'package/gpu/composition_kernel/bind_pair.py'))
        return api['check_joint'](folder,display,application,display_parent)
    record=read(folder/'joint.json')
    pair=application['metal']['receipt']
    build=read(folder/'gpu-build.json')
    header,=[k for k in build['adreno_inputs'] if k.endswith('/NativeAdrenoABI.h')]
    retained=40
    if 'retirement_delta' in record:
        delta=record['retirement_delta']
        irq=record['irq_delta']
        need(sha(folder/'joint.json')=='5f4f7afbfba8253d79b0d4cd1025f0673277002427b44656abab6fd04e36fb3f' and
             delta['boot_logical']==0 and delta['intid']==332 and delta['observer']==256 and
             delta['retained']==40 and irq['retained']==41 and irq['advance_us']==12 and
             delta['joint_sha256']=='205c98f2e7b016708b8b9a5a52cd863735e5e6e6f008fd1e5b44bd0cbd3d5bad' and
             set(delta['changed'])=={'NativeAdrenoVm.o','NativeAdrenoPublish.o'} and
             delta['parts_sha256']==sha(folder/'libNX769JGpu.parts.a') and
             all(sha(folder/k)==v for k,v in {**delta['changed'], **irq['inputs']}.items()),
             'Unexpected retirement or IRQ generation')
        retained=38
    need(application['versioned'] and application['pair_sha256']==record['pair_sha256']==JOINT_PAIR and
         pair['plugin_sha256']==record['plugin_sha256']==build['joint_metal_sha256'] and
         pair['gpuaddon_sha256']==record['addon_sha256'] and
         record['kernel_abi_sha256']==pair['kernel_abi_sha256']==sha(Path(header))==build['adreno_inputs'][header] and
         record['display']==display_parent(display/'ubwc.json') and record['prior_presenter']==sha(display/PRESENTER) and
         record['presenter_sha256']==build['joint_presenter_sha256']==sha(folder/PRESENTER) and
         record['gpu_build_sha256']==sha(folder/'gpu-build.json') and
         record['gpu_sha256']==sha(folder/'libNX769JGpu.a')==build['cp_irq_archive_sha256'] and
         record['retained']==retained and set(record['imports'])==JOINT_HOOKS and build['joint'] and
         record['compiled_sha256']==sha(folder/'compiled.json') and
         record['stage_sha256']==sha(folder/'joint-stage.json') and
         set(record['required'])=={'nx-j=1','nx-ub=1','nx-writer=1','nx-irq=1'},'Mixed joint graphics generation')
    for name,h in record['sources'].items():
        need((BOARD/name).resolve().is_relative_to(BOARD) and sha(BOARD/name)==h,'Changed joint source '+name)
    return record


def compose(meta, base, floor, ubwc, out, joint=None):
    """Combine the reviewed UART14 owner, CPU policy and optional paired DPU objects."""
    orig=read(base/'inputs.json')
    prior=read(base/'epss.json')
    e=read(floor/'epss.json')
    policy=runpy.run_path(str(BOARD/'scripts/build-nx769j-prelink-epss.py'))
    unit=floor/EPSS
    need(e['scan_floor'] and e['scan_hint'] and e['prelink_bcl'] and
         e['scan_original']==policy['BCL_WITH_SCAN'] and
         e['object_sha256']==sha(unit) and e['source_sha256']==sha(floor/'ObserverEpss.cpp') and
         policy['boot_floor'](policy['bcl_source'](True))==(floor/'ObserverEpss.cpp').read_bytes() and
         all(prior[q]==e[q] for q in ('cpu_domain0','cap_khz','factory_ceiling_khz','controls',
             'scan_max_deciC_exclusive','headers','bcl_recovery_samples','bcl_min_mv_exclusive')),
         'Unqualified change to the CPU policy')
    policy['verify_object'](unit,base/EPSS,True,True)
    dest=out/'display'
    dest.mkdir()
    providers={EPSS:floor}
    manifests=[base/'inputs.json',floor/'epss.json']
    if ubwc:
        gpu=read(ubwc/'inputs.json')
        helpers=runpy.run_path(str(BOARD/'package/display/build_prelink_ubwc.py'))
        proof=read(ubwc/'ubwc.json')
        board=(ubwc/'mode.json').is_file()
        overlay=GOP_UNITS|({MODE} if board else set())
        if 'continuity' in proof:
            c=proof['continuity']
            source=ubwc/'NativeLegacyDisplay.cpp'
            need(board and joint and display_parent(ubwc/'ubwc.json')==CONTINUITY_PARENT and
                 sha(ubwc/'unlock.json')==c['unlock'] and sha(source)==c['source'] and
                 sha(ubwc/WAKE)==c['probe'] and sha(ubwc/'NativeLegacyDisplay.late.o')==c['legacy'] and
                 b'posted=%llu change=%u' in (ubwc/'NativeLegacyDisplay.late.o').read_bytes() and
                 '_nx769j_display_idle' in helpers['symbols'](ubwc/WAKE,'-ju') and
                 '_nx769j_display_idle' in helpers['symbols'](joint/'NX769JGpu.combined.o','-jgU'),
                 'Unmatched unlock or scanout implementation')
            overlay=overlay|{WAKE}|sustain_units(proof)
            manifests.extend([ubwc/'unlock.json',source])
            if 'sustained' in proof:
                report=proof['sustained']
                stamp=Path(report['paths']['touch'])/'sustained.json'
                need(sha(stamp)==report['touch_receipt'] and
                     sha(ubwc/'GopPreview.cpp')==report['preview_source'] and
                     sha(BOARD/'package/display/sustained/Session.h')==report['session_abi'] and
                     sha(joint/'joint.json')==joint_pin(sha(ubwc/'ubwc.json'),read(joint/'joint.json')),'Stale input or export adapter')
                manifests.extend([stamp,ubwc/'GopPreview.cpp'])
                if 'live' in proof:
                    live=proof['live']
                    paired=read(joint/'joint.json')
                    need(sha(ubwc/'ubwc.json')==CONTINUITY_26 and
                         live['source']==sha(ubwc/'Nx769jDpuSmmu.cpp') and
                         live['dependencies']==sha(ubwc/'Nx769jDpuSmmu.d') and
                         live['header']==sha(ubwc/'LiveMap.h') and
                         LIVE_STATUS in helpers['symbols'](joint/PRESENTER,'-ju') and
                         LIVE_STATUS in helpers['symbols'](ubwc/'Nx769jDpuSmmu.o','-jgU') and
                         sha(joint/'irq-review.json')==paired.get('fresh',paired['live'])['irq'],
                         'DPU read status or IRQ review is unbound')
                    manifests.extend([ubwc/'Nx769jDpuSmmu.cpp',ubwc/'Nx769jDpuSmmu.d',
                                      ubwc/'LiveMap.h',joint/'irq-review.json'])
                if 'admission' in proof:
                    edge=proof['admission']
                    need(sha(ubwc/'ubwc.json') in {CONTINUITY_25,CONTINUITY_26} and edge['parent']==CONTINUITY_24 and
                         edge['joint']==SUSTAIN_JOINT and edge['max_observations']==2 and
                         edge['source']==sha(source) and edge['header']==sha(ubwc/'Nx769jTb710Dpu.h') and
                         edge['dependencies']==sha(ubwc/'NativeLegacyDisplay.d') and
                         edge['patch']==sha(ubwc/'admission.patch') and
                         all(sha(ubwc/name)==h for name,h in edge['views'].items()) and
                         proof['linear_stability']==dict(steady_us=1000000,count=6,limit_us=50000) and
                         b'NX769J PLUB admission edges=' in (ubwc/'NativeLegacyDisplay.late.o').read_bytes(),
                         'Incomplete final DPU proof')
                    manifests.extend([ubwc/'admission.patch',ubwc/'NativeLegacyDisplay.d',
                                      *(ubwc/name for name in edge['views'])])
        if board:
            mode=(ubwc/MODE).read_bytes()
            need(mode.count(b'nx-dpu'+bytes(1))==1 and
                 b'nx-pl'+bytes(1) in mode and b'outside-splash-tail'+bytes(1) in mode and
                 b'dpu-scanout'+bytes(1) in mode, 'Expected the guarded board scanout selector')
            sel=read(ubwc/'mode.json')
            storage=read(Path(meta['modem'])/'modem.json')
            need(proof['mode_sha256']==sha(ubwc/'mode.json') and
                 sel['object_sha256']==gpu['members'][MODE] and
                 sel['smmu_sha256']==orig['members']['Nx769jDpuSmmu.o'] and
                 sel['panel_sha256']==orig['members']['Nx769jPanelRefresh.o'] and
                 sel['ufs_archive_sha256']==storage['original'] and
                 sel['ufs_object_sha256']==storage['members']['NativeUfs.late.o'] and
                 sel['ufs_sha256']==sha(Path(storage['baseline']).parent/'work/NativeUfs.cpp') and
                 sel['required']==['nx-dpu=2','nx-pl=1','outside-splash-tail=0'] and
                 sel['forbidden']==['dpu-scanout'], 'SMMU owner proof changed')
            manifests.append(ubwc/'mode.json')
        need(proof['profile']=='ios-27.0.1-24A446' and proof['target']=='arm64e-apple-ios27.0' and
             proof['core']==CORE and proof['tb']==helpers['TB'] and proof['base']==orig['archive'] and
             proof['original']==orig['members'] and proof['generated']==gpu['members'] and
             proof['archive_sha256']==gpu['archive']==sha(ubwc/DISPLAY) and
             proof['gpu_sha256']==helpers['GPU'] and proof['addon_sha256']==helpers['ADDON'] and
             proof['compile_sha256']==sha(ubwc/'compile.json') and proof['retained']==24-len(overlay) and
             proof['apple_slots']==379 and set(proof['required'])==UBWC,'Wrong compression inputs')
        for path,pin in proof['sources'].items():
            need((BOARD/path).resolve().is_relative_to(BOARD) and sha(BOARD/path)==pin,'Changed GPU source '+path)
        need(list(gpu['members'])==list(orig['members']) and
             {name for name,pin in gpu['members'].items() if orig['members'][name]!=pin}==overlay,
             'Unexpected changes outside the matched GOP client and dual-pipe owner')
        members(ubwc,DISPLAY,gpu['members'])
        manifests.extend([ubwc/'inputs.json',ubwc/'ubwc.json'])
        providers.update({obj:ubwc for obj in overlay})
    if joint:
        need(ubwc and MODE in providers,'Joint jobs require exclusive display ownership')
        providers[PRESENTER]=joint
        manifests.extend([joint/'joint.json',joint/'gpu-build.json',joint/'compiled.json',joint/'joint-stage.json'])
        binding=read(joint/'joint.json')
        if 'main25' in binding:
            for n,k in METAL_FILES.items():
                need(sha(joint/n)==binding['main25'][k], 'Unverified graphics receipt '+n)
                manifests.append(joint/n)
        meta['joint']=str(joint)
    outputs={}
    for name in orig['members']:
        src=providers.get(name,base)/name
        need(src.name==name and not src.is_symlink() and src.is_file(), 'Invalid input '+name)
        outputs[name]=sha(src)
        shutil.copyfile(src,dest/name)
    need(outputs['Sm8650Gcc.o']==orig['members']['Sm8650Gcc.o'],'UART14 has a second owner')
    subprocess.run(['llvm-ar','--format=darwin','rcsD',dest/DISPLAY,*[dest/k for k in outputs]],check=True)
    members(dest,DISPLAY,outputs)
    digest=sha(dest/DISPLAY)
    recipe=dict(profile=e['profile'],members=outputs,original=orig['archive'],archive=digest,
                supervised=str(floor),ubwc=str(ubwc) if ubwc else None,
                base=str(base),manifests={str(p):sha(p) for p in manifests})
    e.update(uart14=prior['uart14'],archive_sha256=digest)
    for path, data in [(dest/'composed.json',recipe),(dest/'epss.json',e)]:
        path.write_text(json.dumps(data,indent=2)+'\n')
        meta['receipts'][str(path)]=sha(path)
    meta['display']=str(dest)
    meta['ubwc']=bool(ubwc)
    meta['board_smmu']=MODE in providers
    return dest


def audit_display(meta,link,resolve,pins,bt):
    folder=meta['display']
    recipe=read(resolve(folder+'/composed.json'))
    original=read(resolve(bt+'/display/inputs.json'))
    effective=read(resolve(folder+'/epss.json'))
    board=meta.get('board_smmu',False)
    overlay=GOP_UNITS|({MODE} if board else set())
    if meta['ubwc']:
        proof=read(resolve(recipe['ubwc']+'/ubwc.json'))
        if 'continuity' in proof:
            c=proof['continuity']
            need('joint' in meta and board and recipe['manifests'].get(recipe['ubwc']+'/unlock.json')==c['unlock']
                 and recipe['manifests'].get(recipe['ubwc']+'/NativeLegacyDisplay.cpp')==c['source'],
                 'Missing display continuity inputs')
            overlay=overlay|{WAKE}|sustain_units(proof)
    changed=overlay|{EPSS} if meta['ubwc'] else {EPSS}
    need(not board or meta['ubwc'] and recipe['ubwc']+'/mode.json' in recipe['manifests'],
         'Missing board selector receipt')
    need(recipe['base']==bt+'/display' and
         recipe['original']==original['archive']==read(resolve(bt+'/bluetooth.json'))['display_sha256'] and
         all(sha(resolve(k))==v for k,v in recipe['manifests'].items()) and
         list(recipe['members'])==list(original['members']) and
         {n for n,h in recipe['members'].items() if original['members'][n]!=h}==changed and
         effective['scan_floor'] and effective['object_sha256']==recipe['members'][EPSS] and
         effective['archive_sha256']==recipe['archive']==pins[DISPLAY]==link['archives'][folder+'/'+DISPLAY] and
         bool(recipe['ubwc']) is meta['ubwc'] and (not meta['ubwc'] or UBWC<=set(link['required'])),
         'Unexpected display composition or missing scanout binding')
    if meta['ubwc']:
        gpu=read(resolve(recipe['ubwc']+'/inputs.json'))
        report=read(resolve(recipe['ubwc']+'/ubwc.json'))
        active=report['gpu_sha256']
        if 'joint' in meta:
            kernel=meta['joint']
            j=read(resolve(kernel+'/joint.json'))
            display_id=sha(resolve(recipe['ubwc']+'/ubwc.json'))
            sustained=display_id in SUSTAINED
            recovery=display_id==CONTINUITY_23 or sustained
            need((display_id==CONTINUITY_26)==('live' in j)==('live' in proof)==(LIVE_STATUS in link['required'])
                 and (display_id!=CONTINUITY_26 or (j['live']['display']==display_id and
                  j['live']['callback']==LIVE_STATUS and j['live']['parent']==SUSTAIN_JOINT and
                  j.get('fresh',j['live'])['irq']==recipe['manifests'][kernel+'/irq-review.json'] and
                  ('fresh' in j)==(FRESH_HOOK in link['required']))),
                 'Mismatched DPU map reader')
            need((display_id in {CONTINUITY_25,CONTINUITY_26})==('admission' in proof), 'Incorrect DPU observation mode')
            need(sustained==('sustained' in j)==('_nx769j_sr_receipt' in link['required']) and
                 (not sustained or (SUSTAIN_HOOKS<=set(link['required']) and
                  j['sustained']['callback']=='_nx769j_sr_receipt' and
                  j['sustained']['parent']==RETRY_JOINT and
                  recipe['manifests'].get(recipe['ubwc']+'/GopPreview.cpp')==proof['sustained']['preview_source'])),
                 'Mismatched trace inputs')
            need(recovery==('ubwc_recovery' in j)==(LINEAR_EDGE in link['required']) and
                 (not recovery or (j['ubwc_recovery']['callback']==LINEAR_EDGE and
                  sha(resolve(kernel+'/joint.json'))==(joint_pin(display_id,j) if sustained else RETRY_JOINT))), 'Mismatched recovery bridge')
            expected=COMPOSITOR_PAIR if display_id in MODERN else JOINT_PAIR
            if 'main25' in j:
                expected=METAL_PAIR
                need(all(recipe['manifests'][kernel+'/'+n]==j['main25'][k] for n,k in METAL_FILES.items())
                     and j['main25']['presenter']==recipe['members'][PRESENTER] and
                     j['main25']['gpu']==j['gpu_sha256'] and j['main25']['irq']==j['fresh']['irq'],
                     'Incomplete 46e522aa bridge receipts')
            need(kernel+'/joint.json' in recipe['manifests'] and
                 j['pair_sha256']==expected and j['base']['libNX769JGpu.a']==active and
                 j['gpu_sha256']==link['archives'][kernel+'/libNX769JGpu.a'] and
                 j['display']==display_parent(resolve(recipe['ubwc']+'/ubwc.json')) and
                 j['prior_presenter']==gpu['members'][PRESENTER] and
                 j['presenter_sha256']==recipe['members'][PRESENTER]==sha(resolve(kernel+'/'+PRESENTER)) and
                 JOINT_HOOKS<=set(link['required']),'Wrong single-submit binding')
            active=j['gpu_sha256']
            overlay=overlay-{PRESENTER}
        need(active==pins['libNX769JGpu.a'] and report['base']==original['archive'] and
             report['generated']==gpu['members'] and report['archive_sha256']==gpu['archive'],
             'GOP and CP archive mismatch')
        need(all(gpu['members'][k]==recipe['members'][k] for k in overlay), 'Stale display path')
    return {folder+'/composed.json',folder+'/epss.json'}


def audit_extra(meta,link,resolve,pins,paired):
    bt,cam=meta['bluetooth'],meta['camera']
    b=read(resolve(bt+'/bluetooth.json'))
    c=read(resolve(cam+'/binding-audit.json'))
    cmd=link['command']
    extra=set()
    if 'kiwi' in meta:
        path=meta['kiwi']
        k=read(resolve(path+'/kiwi.json'))
        if 'radio428' in meta:
            if 'radio433' not in meta:
                extra.add(RADIO428['audit'](meta,link,resolve))
        else:
            need(cmd[-4]==path+'/'+KIWI and cmd.count(cmd[-4])==1 and
                 sha(resolve(cmd[-4]))==k['object_sha256'], 'WCN object binding failed')
        need(WCN_API<=set(link['required']), 'WCN API binding failed')
        extra.add(path+'/kiwi.json')
        if 'wcn418' in meta:
            if 'radio420' in meta:
                extra.add(meta['wcn418']+'/wcn418.json')
            else:
                extra.add(WCN418['audit'](meta,link,resolve))
    if 'display' in meta:
        if 'upstream_gop' in meta:
            scan=resolve(meta['upstream_gop']['display']+'/official.json')
            profile=display_profile(sha(scan),meta['upstream_gop']['pair'])
            need(bool(meta['upstream_gop'].get('preview419')) == (profile is not GOP31),
                 'Inconsistent preview and display receipts')
            extra.update(profile['audit'](meta,link,resolve,pins))
        else:
            extra.update(audit_display(meta,link,resolve,pins,bt))
    else:
        need(b['display_sha256']==pins[DISPLAY]==link['archives'][bt+'/display/'+DISPLAY],
             'Unexpected base display replacement')
    need(not b['missing'] and not b['authority'] and b['firmware']['image']['sha256']==RADIO_SOURCE and
         (paired or b['archive_sha256']==pins[BT]==link['archives'][bt+'/'+BT]) and
         c['kernelcache_sha256']==D94 and c['archive_sha256']==pins[CAMERA]==link['archives'][cam+'/'+CAMERA] and
         cmd[-3]==bt+'/'+BT_DATA and cmd.count(cmd[-3])==1 and sha(resolve(cmd[-3]))==b['blob_sha256'] and
         (set(b['required'])|ADVANCED)<=set(link['required']), 'Invalid fileset peripheral selection')
    return extra|{bt+'/bluetooth.json',bt+'/display/epss.json',cam+'/binding-audit.json',
            cam+'/r24-camera/camera-build.json'}


def adreno434():
    return runpy.run_path(str(BOARD/'package/display/gopv2/adreno434/selector.py'))


def radio433():
    return runpy.run_path(str(BOARD/'package/radio_native433/selector.py'))


def audit(link, root, resolve, pins):
    """Check exactly the selected archive profile."""
    meta = link.get('peripherals')
    cmd = link['command']
    actual = [arg for arg in cmd if arg.startswith(FORCE)]
    need(sorted(actual)==sorted(FORCE+p for p in link['archives']), 'Force-load list changed')
    extended = meta and 'bluetooth' in meta
    handoff=meta and 'haptics' in meta
    need(not handoff or extended, 'Actuator requires the matched speaker and shutdown profile')
    need(set(pins) == (BASE | ({AUDIO,SSC} if meta else set()) | ({BT} if extended else set()) |
                      ({ACTUATOR} if handoff else set())), 'Unexpected prelink archive set')
    if not meta:
        need(link['wifi']==WIFI and not any(s.endswith('/'+LATE) for s in cmd), 'Unexpected old radio or late object')
        return
    ad,sd,wd = (meta[k] for k in ('audio','sensors','wifi'))
    names = {ad+'/audio.json',sd+'/sensors.json',wd+'/wifi-archive.json'}
    paired = 'radio417' in meta
    direct=meta.get('upstream_gop',{}).get('adreno433',False)
    need(('adreno433' in meta)==('radio433' in meta)==direct and ('adreno434' not in meta or direct), 'Partial upstream selection')
    if direct:
        need({'timing430','epss430','radio428','radio425','radio424','radio420'}<=meta.keys(),
             'Incomplete parent receipts')
        provider=adreno434() if 'adreno434' in meta else ADRENO433
        names.update(provider['audit'](meta,link,resolve,pins))
    elif 'timing430' in meta:
        names.update(TIMING430['audit'](meta,link,resolve,pins))
    elif 'epss430' in meta:
        names.update(EPSS430['audit'](meta,link,resolve,pins))
    if 'radio428' in meta:
        need('radio425' in meta and 'kiwi' in meta, 'Incomplete R428 clock survey group')
    if 'radio425' in meta:
        need(paired and extended and handoff and 'radio424' in meta and 'radio420' in meta and
             'wcn418' in meta and 'kiwi' in meta,'Incomplete R425 radio inputs')
        radio=radio433() if direct else RADIO425
        names.update(radio['audit'](meta,link,resolve,pins))
    elif 'radio424' in meta:
        need(paired and extended and handoff and 'radio420' in meta and 'wcn418' in meta and 'kiwi' in meta,
             'Incomplete R424 radio inputs')
        names.update(RADIO424['audit'](meta,link,resolve,pins))
    elif 'radio420' in meta:
        need(paired and extended and handoff and 'kiwi' in meta and 'wcn418' in meta,
             'Incomplete R420 radio inputs')
        names.add(RADIO420['audit'](meta,link,resolve,pins))
    elif paired:
        need(extended and handoff and 'kiwi' in meta and
             RADIO417['audit'](meta,link,resolve,pins) is True, 'Incomplete radio pair')
    if paired:
        names.add(meta['radio417']+'/radio.json')
    if extended:
        names.update(audit_extra(meta,link,resolve,pins,paired))
    if handoff:
        names.update(audit_handoff(meta,link,resolve,pins))
    need(names==meta['receipts'].keys() and all(sha(resolve(p))==h for p,h in meta['receipts'].items()),
         'Peripheral receipts changed')
    a,s,w = (read(resolve(p)) for p in (ad+'/audio.json',sd+'/sensors.json',wd+'/wifi-archive.json'))
    need(w.get('handoff',False) is handoff, 'WCN consumer and storage receipt differ')
    need(a['donor']==D94 and a['component']==IOA2 and s['reference']==SENSOR_REV and
         a['archive']==pins[AUDIO]==link['archives'][ad+'/'+AUDIO] and
         s['sha256'][SSC]==pins[SSC]==link['archives'][sd+'/'+SSC], 'Changed IOA2 or SSC inputs')
    need(cmd[-2]==ad+'/'+LATE and cmd.count(cmd[-2])==1 and
         a['late']==meta['late']==sha(resolve(cmd[-2])) and resolve(cmd[-1])==root/'wireless.o' and
         w['baseline']==WIFI and (paired or
             (link['wifi']==w['archive_sha256']==sha(resolve(wd+'/libNX769JWifi.a')) and
              w['combined_sha256']==meta['wireless'])) and meta['wireless']==sha(root/'wireless.o'), 'Missing late IOA2 or WCN replacement')
    need(REQUIRED<=set(link['required']), 'Missing peripheral exports')
