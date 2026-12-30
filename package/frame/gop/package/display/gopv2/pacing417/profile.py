# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Validate the event-driven GOP, unmodified SDR client, and the WCN pair."""
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
SDR = runpy.run_path(str(HERE.parent/'sdr_profile/pipeline.py'))
need, sha, read, api, pair, paths = (SDR[n] for n in ('need','sha','read','api','pair','paths'))
need(sha(HERE.parent/'sdr_profile/pipeline.py')=='d4c1b6667d03acd7718fb333de026dc5428fd13d59d2bc9978cb3216467d67c9',
     'SDR contract changed')
CORE, METAL, ADRENO, GOP, PAIR, APP, PLUGIN, BOOT, DRIVER, FB = (
    SDR[n] for n in ('CORE','METAL','ADRENO','GOP','PAIR','APP','PLUGIN','BOOT','DRIVER','FB'))
GPU = 'afe33086381822b7cc66b2ff4988dded6a90fbb036e324fe114fabfb66e3074f'
DISPLAY = '4790c5fe728141324135fa9a343524e4dc23c37aaed0c087cad731d244b7f5c0'
REQUIRED = SDR['REQUIRED'] | {'_native_adreno_arm_display_unlock','_native_adreno_cancel_display_unlock',
    '_native_adreno_notify_display_unlock','_houji_dpu10_sample_inherited','_houji_dpu10_vblank_quiet',
    '_houji_dpu10_unposted','_nx769j_service_backtrace'}


def check_display(meta,gpu,folder,apps,base,tree,core):
    need(gpu.parent==folder.parent and folder.name=='scan-c' and base==folder and
         sha(folder/'official.json')==DISPLAY and sha(gpu/'upstream.json')==GPU and
         sha(apps/'source.json')==APP, 'Unpaired build inputs')
    builder=api('pacing417/build.py')
    g,d=builder['build'](builder['BASE'],gpu.parent,True)
    u=read(gpu/'upstream.json')
    app=api('sdr_apps/build.py')['check'](apps)
    need(app['reuse_only'] and not app['injected_environment'] and 'sdr37' in app and
         app['pair_sha256']==PAIR and app['metal']['receipt']['plugin_sha256']==PLUGIN and
         g['kernel_abi_sha256']==app['metal']['receipt']['kernel_abi_sha256'] and
         g['native_metal_revision']==METAL and g['upstream'] and not g['joint'] and
         g['irq_provider']=='ArmCpu' and not g['private_spi'] and not g['tb_bridge'],
         'Unmatched D94AP Metal client or interrupt owner')
    need(d['apple_slots']==379 and d['core']==CORE and d['gop']==GOP and d['adreno']==ADRENO and
         d['native_mdss'] and d['a2d_mini'] and not d['linear_control'] and d['inherited_stop'] and
         d['unlock_events'] and g['unlock_events'] and u['unlock_events'] and
         d['gpu']==sha(gpu/DRIVER)==u['gpu_sha256'] and d['provider']==u['presenter_sha256'] and
         d['source']==sha(core/'drivers/GopFramebuffer/NativeLegacyDisplay.cpp') and
         sha(gpu/'official/NativeGOPPresenter.cpp')==sha(core/'drivers/GopFramebuffer/NativeGOPPresenter.cpp'),
         'Modified GOP source or incompatible hardware profile')
    profile=dict(gpu=str(gpu), display=str(folder), apps=str(apps), hardware=str(base),
                 pair=PAIR, core=CORE, client=METAL, plugin=PLUGIN, native_ubwc=True,
                 a2d_mini=False, stock_pexpert=True, installed_only=True, selector='fb-bgra=1',
                 unlock_events=True, inherited_stop=True)
    meta.update(upstream_gop=profile,display=str(folder),ubwc=False,board_smmu=True)
    meta['receipts'].update({p:sha(Path(p)) for p in paths(profile)})
    return REQUIRED | set(u['display_required'])


def audit(meta,link,resolve,pins):
    m=meta['upstream_gop']
    need([m[k] for k in ('core','pair','client','plugin')]==[CORE,PAIR,METAL,PLUGIN] and
         'joint' not in meta and not meta['ubwc'] and meta['board_smmu'] and
         m['installed_only'] and m['selector']=='fb-bgra=1' and m['hardware']==m['display'] and
         m['unlock_events'] and m['inherited_stop'] and m['native_ubwc'] and not m['a2d_mini'] and
         m['stock_pexpert'], 'Mixed display or installer configuration')
    for k,name,pin in [('display','official.json',DISPLAY),('gpu','upstream.json',GPU),('apps','source.json',APP)]:
        need(sha(resolve(m[k]+'/'+name))==pin, 'Changed '+k+' receipt')
    d=read(resolve(m['display']+'/official.json'))
    g=read(resolve(m['gpu']+'/upstream.json'))
    need(d['inherited_stop'] and not d['linear_control'] and d['unlock_events'] and g['unlock_events'] and
         (REQUIRED|set(g['display_required']))<=set(link['required']) and
         pins[FB]==d['archive']==link['archives'][m['display']+'/'+FB] and
         pins[DRIVER]==g['gpu_sha256']==d['gpu']==link['archives'][m['gpu']+'/'+DRIVER] and
         d['provider']==g['presenter_sha256'] and len(d['members'])==25 and
         g['gpu_build_sha256']==sha(resolve(m['gpu']+'/gpu-build.json')),
         'Unexpected upstream archive set')
    return paths(m)


def check_link(image):
    SDR['check_link'](image)
    need(all(v in image for v in (b'NX769J SVCBT name=', b'NX769J GOP unlock event=',
                                  b'NX769J GOP parked inherited=1')), 'Missing R417 paths')
