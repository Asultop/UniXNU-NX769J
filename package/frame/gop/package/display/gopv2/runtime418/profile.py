# SPDX-License-Identifier: BSD-2-Clause-Patent
"""D94AP fileset with the native A750 retirement and DSI backlight owners."""
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
PREVIOUS = runpy.run_path(str(HERE.parent/'pacing417/profile.py'))
need, sha, read, api, paths = (PREVIOUS[n] for n in ('need','sha','read','api','paths'))
CORE, METAL, ADRENO, GOP, DRIVER, FB = (PREVIOUS[n] for n in ('CORE','METAL','ADRENO','GOP','DRIVER','FB'))
CLIENT = api('native_apps/build.py')
PAIR, PLUGIN = CLIENT['MAPPED']
COMPOSITOR = 'compositor39'
ORIGINAL_APP = '3f7fa5d13f6b45b9ef9e85eb4d92a943c215d94ca3ba896ab54ecf0f2fe6e9a1'
APP = '842307f7fbb208451f1a38a139b48ebb129c1fe1cae664218e57bda3dd4f5304'
BOOT = 'cb85b63578e5d7d1203dd8cd754fef179ff2e48f220cfc348521c19f14f0e7f0'
DISPLAY = '69369c2b973082f63be90c9a27a983bc8b16530196dd279b1a1b5fc3dc039625'
GPU = '9071e5ab969071b04e4876e5859c8b359932f9224f0b4630c162881f5599b476'
LIGHT = {'_qcom_dsi_backlight_set_level','_nx769j_backlight_open','_nx769j_backlight_close'}
REQUIRED = PREVIOUS['REQUIRED'] | LIGHT
VFS = '7762787ccc29dfff9efa6e6a735b80c764344e0c2ff62f4aa3e0d26f28f2fbd1'


def pair(folder):
    need(sha(folder/'pair.json')==PAIR and folder.parent.name==COMPOSITOR,'Wrong NativeMetal payload')
    owner=api('upstream_client/pair.py')
    report=owner['verify_pair'](folder.parents[1]/'compositor25/pair',folder.parent,folder)
    addon=(folder/'gpuaddon').read_bytes()
    trust=(folder/'trustcache').read_bytes()
    entries=owner['decode_addon'](addon)
    clients=sorted(entries['addons/NativeAdrenoMetal.clients'][1].decode('ascii').splitlines())
    need(report['plugin_sha256']==PLUGIN and report['backend']=='NativeMetalV2' and
         report['architecture']=='arm64e' and report['core_revision']==CORE and
         report['nativemetal_revision']==METAL and report['adreno740_revision']==ADRENO and
         report['gop_revision']==GOP and len(set(clients))==len(clients)==15 and len(entries)==18 and
         report['generation_bytes']==16294829 and report['page_size']==4096,'Client ABI mismatch')
    return addon,trust,dict(pair=report,pages=dict(plugin=report['plugin_pages'],vktest=report['vktest_pages']),
                            contract=dict(entries=len(entries),native_metal=True,ui_clients=clients))


def check_display(meta,gpu,folder,apps,base,tree,core):
    need(gpu.parent==folder.parent and folder.name=='scan-c' and base==folder and
         sha(folder/'official.json')==DISPLAY and sha(gpu/'upstream.json')==GPU and
         sha(apps/'source.json')==APP, 'Mixed driver generations')
    g=api('perf418/build.py')['check_gpu'](gpu)
    d=api('brightness418/build.py')['check_display'](folder)
    u=read(gpu/'upstream.json')
    app=read(apps/'source.json')
    need(app['reuse_only'] is False and not app['injected_environment'] and
         app['native39']['directory']=='/private/var/ngpu/p-'+PLUGIN[:24] and
         app['pair_sha256']==PAIR and app['metal']['receipt']['plugin_sha256']==PLUGIN and
         g['kernel_abi_sha256']==app['metal']['receipt']['kernel_abi_sha256'] and
         g['native_metal_revision']==METAL and g['upstream'] and not g['joint'] and
         g['irq_provider']=='ArmCpu' and not g['private_spi'] and not g['tb_bridge'],
         'Wrong A750 provider or Metal application')
    need(d['apple_slots']==379 and d['core']==CORE and d['gop']==GOP and d['adreno']==ADRENO and
         d['native_mdss'] and d['a2d_mini'] and not d['linear_control'] and d['inherited_stop'] and
         d['brightness'] and d['dbv_slot']==44 and d['gpu_receipt']==GPU and
         d['unlock_events'] and g['unlock_events'] and u['unlock_events'] and
         g['cached_writer_retire'] and u['cached_writer_retire'] and
         d['gpu']==sha(gpu/DRIVER)==u['gpu_sha256'] and d['provider']==u['presenter_sha256'] and
         d['source']==sha(core/'drivers/GopFramebuffer/NativeLegacyDisplay.cpp') and
         sha(gpu/'official/NativeGOPPresenter.cpp')==sha(core/'drivers/GopFramebuffer/NativeGOPPresenter.cpp'),
         'Wrong display owner or scanout source')
    profile=dict(gpu=str(gpu),display=str(folder),apps=str(apps),hardware=str(base),
                 pair=PAIR,core=CORE,client=METAL,plugin=PLUGIN,native_ubwc=True,
                 a2d_mini=False,stock_pexpert=True,installed_only=False,selector='fb-bgra=1',
                 unlock_events=True,inherited_stop=True,brightness=True,cached_writer_retire=True)
    meta.update(upstream_gop=profile,display=str(folder),ubwc=False,board_smmu=True)
    meta['receipts'].update({p:sha(Path(p)) for p in paths(profile)})
    return REQUIRED|set(u['display_required'])


def audit(meta,link,resolve,pins):
    m=meta['upstream_gop']
    need([m[k] for k in ('core','pair','client','plugin')]==[CORE,PAIR,METAL,PLUGIN] and
         'joint' not in meta and not meta['ubwc'] and meta['board_smmu'] and
         m['installed_only'] is False and m['selector']=='fb-bgra=1' and m['hardware']==m['display'] and
         m['unlock_events'] and m['inherited_stop'] and m['native_ubwc'] and not m['a2d_mini'] and
         m['stock_pexpert'] and m['brightness'] and m['cached_writer_retire'], 'Mixed display profile')
    for k,name,pin in [('display','official.json',DISPLAY),('gpu','upstream.json',GPU),('apps','source.json',APP)]:
        need(sha(resolve(m[k]+'/'+name))==pin, 'Changed '+k+' receipt')
    d=read(resolve(m['display']+'/official.json'))
    g=read(resolve(m['gpu']+'/upstream.json'))
    need(d['brightness'] and d['dbv_slot']==44 and d['gpu_receipt']==GPU and
         g['cached_writer_retire'] and d['inherited_stop'] and not d['linear_control'] and
         (REQUIRED|set(g['display_required']))<=set(link['required']) and
         pins[FB]==d['archive']==link['archives'][m['display']+'/'+FB] and
         pins[DRIVER]==g['gpu_sha256']==d['gpu']==link['archives'][m['gpu']+'/'+DRIVER] and
         d['provider']==g['presenter_sha256'] and len(d['members'])==25 and
         g['gpu_build_sha256']==sha(resolve(m['gpu']+'/gpu-build.json')), 'Unexpected driver combination')
    return paths(m)


def check_link(image):
    policy=api('sdr_boot/build.py')
    policy['check_kernel_consumers'](image)
    expected=(b'NX769J SVCBT name=',b'NX769J SVCDIR id=',b'NX769J GOP unlock event=',
              b'NX769J GOP parked inherited=1',b'NX769J DBV ready=1',b'NX769J SR1 ',
              b'NX769J PLGPU rev=2ff51c48 ',b'/private/var/ngpu/p-'+PLUGIN[:24].encode(),
              b'NX769J A750 IRQ valid=',b'HOUJI-DPU10 IRQ intid=',b'NX769J GOP31 A2D n=',
              b'nx769j-a2d-mini\0',b'_armcpu_spi_attach\0',b'_armcpu_spi_mask\0',
              b'NX769J service exit name=',b'NX769J PLPAIR files=')
    need(all(v in image for v in expected),'Missing active D94AP components')
    need(not any(v in image for v in (*PREVIOUS['SDR']['OLD'],b'HOUJI-DPU10: linear control',
             b'/private/var/ngpu/p-1a3da7c1b8930d9a57e45ff9',b'/private/var/ngpu/p-9a0f9295ab308d5950927ce7')),
         'Legacy compositor or installer selected')
    for name in PREVIOUS['SDR']['DONOR']:
        token=name.encode()+bytes(1)
        need(token in image,'Missing A750 export '+name)
        image=image.replace(token,b'')
    need(b'_tb710fu_' not in image,'Unknown donor dependency')


def check_consumers(kernel,plugin):
    policy=api('sdr_boot/build.py')
    policy['CLIENT']['check_plugin'](plugin,PLUGIN)
    policy['NATIVE']['PREVIOUS']['check_consumers'](kernel,plugin)
    check_link(kernel)
