# SPDX-License-Identifier: BSD-2-Clause-Patent
"""The installed D94AP SDR pair on the stock PExpert profile."""
from pathlib import Path
import json
import hashlib
import runpy
import subprocess as sp

ROOT=Path(__file__).resolve().parents[1]
CORE='58fd80fd6f5561f0a1e7397f4828f250f798989c'
METAL='2ff51c48d99817a3ae586108388e8a3af4cd219b'
GOP='9c23b508716d5aef18e2cbc319fcb7c8c1e00444'
ADRENO='9bf9160945029173f2c64a688f8caed8d74927c5'
PAIR='e69c22adf4658d9d480fbeac6215066a1ecd303d9423f46c97590d4149b82882'
APP='2e32cd3c4c302103e6c2ade11c865adf145c0a3de6017577ea0448fa43f984b2'
PLUGIN='9a0f9295ab308d5950927ce736d69aa40f46f4ff62afe03f17be69a920923331'
DISPLAY='63f0dda0ddc4d047cccaebe4f2161bfb9c8d878e80a34e3a5ab7bd0eab6a5170'
GPU='9456ee6d955efa0033935de0843abca0ffcc0090d3866f59dc75d4cc9161b1e5'
BOOT='fff01533f2e505062b0d1a692295b7c175eb9603e77759f836aea4ee5decff2e'
DRIVER='libNX769JGpu.a'
FB='libNativeLegacyDisplay.late.a'
OLD=(b'_nx769j_gpu_spi_',b'_nx769j_tb_latch',b'NX769J CP REASSERT ',
     b'NX769J CP IRQ state=',b'NX769J CP phases',b'NX769J CP official irq=',
     b'NX769J VB monitor frame=',b'_nx769j_joint_',b'_nx769j_gc_',b'_nx_pl_ub_',b'_nx769j_tb710_',b'_nx769j_surface_ticket',
     b'NX769J UBRETRY ',b'NX769J UBMAP ',b'NX769J JOINT seq=',b'_nx769j_sr_receipt',
     b'NX769J GC worker ready',b'NX769J UBSTABLE ',b'nx-j\0',b'nx-writer\0',b'nx-ub\0')
DONOR=('_tb710fu_a750_prepare_firmware','_tb710fu_a750_start')
REQUIRED={*DONOR,'_armcpu_spi_attach','_armcpu_spi_mask','_houji_dpu10_boot_parked',
          '_nx769j_interaction_generation','_sheng_gpu_note_display_wait','_native_dpu_active_backend','_native_dpu_register_backend','_native_dpu_unregister_backend',
          '_native_adreno_scanout_busy','_native_dpu_scanout_busy','_native_gop_handoff_call',
          '_native_gop_handoff_memory','_native_gop_gpu_offer','_native_gop_gpu_withdraw',
          '_native_gop_presenter_create','_houji_dpu10_backend_probe','_houji_dpu10_latched',
          '_houji_dpu10_restore_boot','_nx769j_prelink_scanout_stop','_nx769j_display_dpu_map',
          '_nx769j_display_dpu_leaves','_nx769j_display_dpu_live','_nx769j_sustained_flush',
          '_nx769j_sustained_init','_nx769j_sustained_active','_gop31_observe',
          '_sheng_dpu_vblank_register','_sheng_dpu_vblank_arm','_sheng_dpu_vblank_last_abs',
          '_native_adreno_surface_fences','_native_adreno_surface_fence','_native_dpu_ubwc_ready'}


def need(value,reason):
    if not value:raise ValueError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def api(name):
    return runpy.run_path(str(ROOT/name))


def check_display(meta,gpu,folder,apps,base,tree,core):
    need(sha(folder/'official.json')==DISPLAY and sha(gpu/'upstream.json')==GPU and
         sha(apps/'source.json')==APP,'Unmatched upstream input')
    g=api('direct_gpu/build.py')['check_gpu'](gpu)
    app=api('sdr_apps/build.py')['check'](apps)
    need(g['irq_provider']=='ArmCpu' and not g['private_spi'] and not g['tb_bridge'] and
         g['upstream'] and not g['joint'] and app['reuse_only'] is True and
         app['injected_environment'] is False and 'sdr37' in app and app['pair_sha256']==PAIR and
         app['metal']['receipt']['plugin_sha256']==PLUGIN and
         g['native_metal_revision']==METAL and g['kernel_abi_sha256']==app['metal']['receipt']['kernel_abi_sha256'],
         'Wrong Metal client or ABI')
    proof=read(folder/'official.json')
    upstream=read(gpu/'upstream.json')
    need(proof['native_mdss'] and proof['a2d_mini'] and proof['linear_control'] is False and proof['core']==CORE and proof['gop']==GOP and proof['adreno']==ADRENO and
         proof['apple_slots']==379 and proof['gpu']==sha(gpu/DRIVER)==upstream['gpu_sha256'] and
         proof['provider']==sha(folder/'NativeGOPPresenter.late.o')==upstream['presenter_sha256'] and
         proof['archive']==sha(folder/FB) and proof['members']['ObserverEpss.o']==sha(base/'ObserverEpss.o'),
         'Unpaired display archive')
    source=folder.parent/'display-c'
    need(sha(source/'official.json')==proof['scan_policy']['original'] and
         sha(folder/'ObserverEpss.o')==proof['scan_policy']['object'] and
         read(folder/'epss.json')['scan_floor'],'Not the archived scan floor')
    for rec,root in [('members',folder),('sources',ROOT.parents[2]),('generated',source)]:
        for k,h in proof[rec].items():
            need(sha(root/k)==h,'Changed display input '+k)
    for src,h in proof['dependencies'].items():
        need(sha(Path(src))==h,'Stale include '+src)
    need(sha(core/'drivers/GopFramebuffer/NativeLegacyDisplay.cpp')==proof['source'] and
         sha(core/'drivers/GopFramebuffer/NativeGOPPresenter.cpp')==sha(gpu/'official/NativeGOPPresenter.cpp'),
         'Official GOP source drift')
    eps=read(base/'epss.json')
    need(eps['scan_hint'] and eps['cap_khz']==1400000 and eps['object_sha256']==sha(folder/'ObserverEpss.o'),
         'Changed boot and thermal pairing')
    manifest={'gpu':str(gpu),'display':str(folder),'apps':str(apps),'pair':PAIR,'core':CORE,
              'hardware':str(base),'client':METAL,'plugin':PLUGIN,'native_ubwc':True,'a2d_mini':False,'stock_pexpert':True,
              'installed_only':True,'selector':'fb-bgra=1'}
    # ubwc at the top level denotes the historical board producer only.
    meta.update(upstream_gop=manifest,display=str(folder),ubwc=False,board_smmu=True)
    for path in paths(manifest):
        meta['receipts'][path]=sha(Path(path))
    return REQUIRED|set(upstream['display_required'])


def paths(m):
    return {m['gpu']+'/gpu-build.json',m['gpu']+'/upstream.json',m['display']+'/official.json',
            m['apps']+'/source.json',m['hardware']+'/epss.json'}


def audit(meta,link,resolve,pins):
    m=meta['upstream_gop']
    need([m[k] for k in ('core','pair','client','plugin')]==[CORE,PAIR,METAL,PLUGIN] and
         'joint' not in meta and not meta['ubwc'] and meta['board_smmu'],'Mixed display flow')
    need(m.get('installed_only') is True and m.get('selector')=='fb-bgra=1','Other installer or format')
    for k,name,pin in [('display','official.json',DISPLAY),('gpu','upstream.json',GPU),('apps','source.json',APP)]:
        need(sha(resolve(m[k]+'/'+name))==pin,'Wrong '+k+' receipt')
    d=read(resolve(m['display']+'/official.json'))
    g=read(resolve(m['gpu']+'/upstream.json'))
    need(m.get('native_ubwc') is True and m.get('a2d_mini') is False and m.get('stock_pexpert') is True and d['linear_control'] is False,'Missing upstream compression')
    need((REQUIRED|set(g['display_required']))<=set(link['required']) and
         pins[FB]==d['archive']==link['archives'][m['display']+'/'+FB] and
         pins[DRIVER]==g['gpu_sha256']==link['archives'][m['gpu']+'/'+DRIVER] and
         d['provider']==g['presenter_sha256'] and len(d['members'])==25 and
         g['gpu_build_sha256']==sha(resolve(m['gpu']+'/gpu-build.json')),
         'Unexpected upstream archive set')
    return paths(m)


def check_link(image):
    need(all(k in image for k in (b'NX769J GOP31 active=',b'NX769J GOP31 latch=',b'NX769J SR1 ',
         b'NX769J PLGPU rev=2ff51c48 ',b'/private/var/ngpu/p-'+PLUGIN[:24].encode(),
         b'NX769J A750 ArmCpu intid=',b'NX769J A750 IRQ valid=',b'HOUJI-DPU10 native MDSS intid=',b'HOUJI-DPU10 IRQ intid=',
         b'NX769J GOP parked blank=1 keys=0',
         b'NX769J GOP31 A2D n=',b'nx769j-a2d-mini\0',b'_armcpu_spi_attach\0',b'_armcpu_spi_mask\0')),'Missing upstream driver markers')
    need(b'NX769J service exit name=' in image and b'NX769J PLPAIR files=' in image,
         'No service exit or signed generation support')
    need(not any(tag in image for tag in (
         b'NX769J backboardd SDR environment requested',b'CA_DISABLE_FRAMEBUFFER_COMPRESSION=',
         b'CA_DISPLAY_EDR_HEADROOM=', b'CA_FRAMEBUFFER_EDR_HEADROOM=', b'CA_FP16_MIN_HEADROOM=',
         b'CA_ALLOW_EDR_MIRRORING=', b'CA_USE_IOMFB_EDRFACTOR=', b'CA_FORCE_FP16_FRAMEBUFFER=',
         b'CI_ENABLE_METAL_GPU=',b'FORCE_SOFTWARE_RENDERER=',b'CI_ENABLE_MPS=',
         b'nx769j_prelink_display_default',b'nx_generation_create',b'/private/var/ngpu/p-1a3da7c1b8930d9a57e45ff9')),
         'Injected environment, private PExpert or prior installer present')
    need(b'HOUJI-DPU10: linear control' not in image,'Unexpected linear-only build')
    for name in DONOR:
        marker=name.encode()+bytes(1)
        need(marker in image,'Missing A750 entry '+name)
        image=image.replace(marker,b'')
    need(b'_tb710fu_' not in image,'Unknown donor dependency')
    need(not [k for k in OLD if k in image],'Old paths in official link '+str([k for k in OLD if k in image]))


def pair(folder):
    need(sha(folder/'pair.json')==PAIR,'Wrong signed addon')
    owner=api('upstream_client/pair.py')
    report=owner['verify_pair'](folder.parents[1]/'compositor25/pair',folder.parent,folder)
    addon=(folder/'gpuaddon').read_bytes()
    trust=(folder/'trustcache').read_bytes()
    entries=owner['decode_addon'](addon)
    clients=sorted(entries['addons/NativeAdrenoMetal.clients'][1].decode('ascii').splitlines())
    need(report['plugin_sha256']==PLUGIN and report['backend']=='NativeMetalV2' and
         report['architecture']=='arm64e' and report['core_revision']==CORE and
         report['nativemetal_revision']==METAL and report['adreno740_revision']==ADRENO and
         report['gop_revision']==GOP and len(set(clients))==len(clients)==15 and len(entries)==18,
         'Unmatched application profile')
    return addon,trust,dict(pair=report,pages=dict(plugin=report['plugin_pages'],vktest=report['vktest_pages']),
                            contract=dict(entries=len(entries),native_metal=True,ui_clients=clients))
