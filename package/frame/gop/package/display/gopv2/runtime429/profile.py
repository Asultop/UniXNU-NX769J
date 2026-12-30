# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pair the signed queue handoff with the native panel position owner."""
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent
stage=runpy.run_path(str(HERE/'pairing.py'))
P=stage['P']
for key in ('CORE','METAL','ADRENO','GOP','DRIVER','FB','VFS','paths','need','sha','read',
            'api','PREVIEW','PENDING','POWER','POWER_RECEIPT','REQUIRED','PRIOR'):
    globals()[key]=P[key]
BASE=P['BASE']
CLIENT,APP=stage['CLIENT'],stage['APP']
VIEW,COMPOSITOR,PLUGIN,PAIR,pair=(CLIENT[key] for key in ('VIEW','COMPOSITOR','PLUGIN','PAIR','pair'))


def validate_origin(apps):
    # Keep the controller and its shutdown hooks paired with the original
    # worker. The D94AP generation only changes the signed inventory header.
    original=CLIENT['origin'](apps)
    prior=original/'boot'
    need(sha(prior/'source.json')==PRIOR['APP'] and sha(apps/'source.json')==APP,
         'Unpaired radio inputs')
    inventory=CLIENT['WCN']['app_inputs']
    a,b=(inventory(p,read(p/'source.json')) for p in (prior,apps))
    need(set(a)==set(b) and [name for name in a if a[name]!=b[name]]==
         ['bsd/kern/Nx769jPrelinkPair.inc'], 'Unexpected recompiled application input')
    return original


SINGLE_PASS=True
GPU=stage['GPU']
DISPLAY='cd1c6580d78be34aa503f10ff52d85fd5ad13c0872d6e1001376b52ed61a262d'
BOOT='0c88018320823bc816dbe152613dfb2eb431c39ddc88765e5552c3ee89eda79b'


def check_display(meta,gpu,folder,apps,base,tree,core):
    need(folder.parent.name=='runtime429' and folder.name=='scan-c' and base==folder and
         gpu==folder.parents[1]/'perf426/gpu-c' and
         sha(folder/'official.json')==DISPLAY and sha(gpu/'upstream.json')==GPU and
         sha(apps/'source.json')==APP, 'Mixed driver generations')
    g=api('perf426/build.py')['check_gpu'](gpu)
    d=stage['prepare'](True)
    need(all(d.get(k) is True for k in stage['FEATURES']) and
         d['parent_scan']==stage['PREV']['DISPLAY'], 'Different display recovery policy')
    need(folder==stage['SCAN'] and g['single_fence_pass'] and d['single_fence_pass'],
         'Mismatched completion and scanout group')
    need(d['counter_first'] and d['owned_civac'] and d['backlight_slots']==169 and
         d['display_properties']['base']=='AppleARMBacklight' and g['owned_civac'],
         'DPU, panel or CIVAC mismatch')
    u=read(gpu/'upstream.json')
    need(d['completed_prefix'] and d['first_absolute'] and g['completed_prefix'] and u['completed_prefix'] and
         u['display_unlock_pending']==d['display_unlock_pending']==g['display_unlock_pending']==PENDING,
         'Different unlock or retirement generation')
    need(g['private_owned_writers'] and g['private_inflight_guard'] and
         u['private_owned_writers'] and u['private_inflight_guard'] and
         d['completed_preview'] and d['light420'] and
         d['display_properties']['owner']=='PanelBacklight' and
         not d['display_properties']['optical_readback'],'Missing lifecycle proof')
    need(d.get('d94_nits') is True and d['display_properties']['iomfb']=='D94AP-Q16-nits' and
         d['display_properties']['fade_echo'] and apps==folder.parents[1]/'runtime427/boot',
         'Wrong D94AP panel or boot generation')
    app=read(apps/'source.json')
    validate_origin(apps)
    need(app['reuse_only'] is False and not app['injected_environment'] and
         app[VIEW]['directory']=='/private/var/ngpu/p-'+PLUGIN[:24] and
         app['pair_sha256']==PAIR and app['metal']['receipt']['plugin_sha256']==PLUGIN and
         g['kernel_abi_sha256']==app['metal']['receipt']['kernel_abi_sha256'] and
         g['native_metal_revision']==METAL and g['upstream'] and not g['joint'] and
         g['irq_provider']=='ArmCpu' and not g['private_spi'] and not g['tb_bridge'],
         'Wrong A750 provider or Metal application')
    need(d['apple_slots']==379 and d['core']==CORE and d['gop']==GOP and d['adreno']==ADRENO and
         d['native_mdss'] and d['preview419'] and d['preview_gate']=='nx769j-shot=1' and d['a2d_mini'] and not d['linear_control'] and d['inherited_stop'] and
         d['brightness'] and d['dbv_slot']==44 and d['gpu_receipt']==GPU and
         d['unlock_events'] and g['unlock_events'] and u['unlock_events'] and
         g['cached_writer_retire'] and u['cached_writer_retire'] and
         d['gpu']==sha(gpu/DRIVER)==u['gpu_sha256'] and d['provider']==u['presenter_sha256'] and
         d['source']==sha(core/'drivers/GopFramebuffer/NativeLegacyDisplay.cpp') and
         sha(gpu/'official/NativeGOPPresenter.cpp')==sha(core/'drivers/GopFramebuffer/NativeGOPPresenter.cpp'),
         'Wrong display owner or scanout source')
    profile=dict(gpu=str(gpu),display=str(folder),apps=str(apps),hardware=str(base),
                 pair=PAIR,core=CORE,client=METAL,plugin=PLUGIN,native_ubwc=True,empty_imports=True,
                 single_fence_pass=True,counter_first=True,owned_civac=True,backlight_slots=169,
                 d94_nits=True,completed_prefix=True,first_absolute=True,a2d_mini=True,preview419=True,private_inflight_guard=True,completed_preview=True,stock_pexpert=True,installed_only=False,selector='fb-bgra=1',
                 unlock_events=True,inherited_stop=True,brightness=True,cached_writer_retire=True)
    profile.update(stage['FEATURES'])
    meta.update(upstream_gop=profile,display=str(folder),ubwc=False,board_smmu=True)
    meta['receipts'].update({p:sha(Path(p)) for p in paths(profile)})
    return REQUIRED|set(u['display_required'])


def audit(meta,link,resolve,pins):
    m=meta['upstream_gop']
    need([m[k] for k in ('core','pair','client','plugin')]==[CORE,PAIR,METAL,PLUGIN] and
         'joint' not in meta and not meta['ubwc'] and meta['board_smmu'] and
         m['installed_only'] is False and m['selector']=='fb-bgra=1' and m['hardware']==m['display'] and
         m['unlock_events'] and m['inherited_stop'] and m['native_ubwc'] and m['a2d_mini'] and m['preview419'] and
         m['stock_pexpert'] and m['brightness'] and m['cached_writer_retire'], 'Mixed display profile')
    need(m.get('empty_imports') is True and Path(m['apps'])==Path(m['display']).parents[1]/'runtime427/boot',
         'Missing submit contract')
    need(m['private_inflight_guard'] and m['completed_preview'] and
         all(key in meta for key in ('radio420','radio424','radio425')),
         'Missing guarded submitter, row completion or radio owner')
    for k,name,pin in [('display','official.json',DISPLAY),('gpu','upstream.json',GPU),('apps','source.json',APP)]:
        need(sha(resolve(m[k]+'/'+name))==pin, 'Changed '+k+' receipt')
    d=read(resolve(m['display']+'/official.json'))
    g=read(resolve(m['gpu']+'/upstream.json'))
    need(all(d.get(k) is True and m.get(k) is True for k in stage['FEATURES']) and
         d['parent_scan']==stage['PREV']['DISPLAY'] and set(d['recompiled'])==
         {'HoujiDpu10Backend.o'},
         'Missing D94AP presentation or mapping hooks')
    need(d['display_properties']['nominal_limits'] and
         g['single_fence_pass'] and m['single_fence_pass'] and d['single_fence_pass'] and
         d['original_scan']==P['DISPLAY'] and g['prior_files']['upstream.json']==P['GPU'] and
         g['compiled']==['NativeAdrenoPublish.o'] and len(g['unchanged_objects'])==38,
         'Different A750 publisher')
    need(m['d94_nits'] and d['d94_nits'] and d['display_properties']['fade_echo'] and
         m['completed_prefix'] and m['first_absolute'] and d['completed_prefix'] and d['first_absolute'] and
         g['completed_prefix'] and g['display_unlock_pending']==d['display_unlock_pending']==PENDING and
         pins['libNX769JBattery.a']==POWER,'Unpaired prefix, display queue or audio owner')
    need(d['preview419'] and d['preview_gate']=='nx769j-shot=1' and d['a2d_mini'] and
         Path(m['display']).parent.name=='runtime429' and
         Path(m['gpu'])==Path(m['display']).parents[1]/'perf426/gpu-c' and
         d['brightness'] and d['dbv_slot']==44 and d['gpu_receipt']==GPU and
         g['cached_writer_retire'] and d['inherited_stop'] and not d['linear_control'] and
         (REQUIRED|set(g['display_required']))<=set(link['required']) and
         pins[FB]==d['archive']==link['archives'][m['display']+'/'+FB] and
         pins[DRIVER]==g['gpu_sha256']==d['gpu']==link['archives'][m['gpu']+'/'+DRIVER] and
         d['provider']==g['presenter_sha256'] and len(d['members'])==27 and
         m['counter_first'] and d['counter_first'] and g['owned_civac'] and m['owned_civac'] and
         d['backlight_slots']==m['backlight_slots']==169 and
         d['display_properties']['owner']=='PanelBacklight' and
         {'PanelBindings.o','PanelAddresses.o'}<=set(d['members']) and
         g['gpu_build_sha256']==sha(resolve(m['gpu']+'/gpu-build.json')), 'Unexpected driver combination')
    return paths(m)


def check_link(image):
    need(b'HOUJI-DPU10 recurrence fc=' in image,'Missing VIG1 recurrence guard')
    policy=api('sdr_boot/build.py')
    PREVIOUS=api('pacing417/profile.py')
    policy['check_kernel_consumers'](image)
    need(all(b'/private/var/ngpu/p-'+other['PLUGIN'][:24].encode() not in image
             for other in (PRIOR,BASE,P)), 'Stale installation target')
    expected=(b'NX769J DBV D94 nits=1 mirror=1',PENDING.encode(),b'NX769J A750 prefix valid=',
              b'NX769J DBV first_absolute=1',b'retained=%u',
              b'NX769J A750 private valid=',b'NX769J A750 locked valid=',b'NX769J DBV controller=PanelBacklight',
              b'NX769J A750 civac valid=',b'PanelBacklight',
              b'backlight-marketing-table',b'brightness-nits',b'_nx769j_preview_sent',
              b'_nx769j_prelink_speaker_source',
              b'NX769J SVCBT name=',b'NX769J SVCDIR id=',b'NX769J GOP unlock event=',
              b'NX769J GOP parked inherited=1',b'NX769J DBV ready=1',b'NX769J SR1 ',
              b'NX769J PLGPU rev=2ff51c48 ',b'/private/var/ngpu/p-'+PLUGIN[:24].encode(),
              b'NX769J A750 IRQ valid=',b'HOUJI-DPU10 IRQ intid=',b'NX769J GOP31 A2D n=',
              b'nx769j-shot\0',b'nx769j-fb-timing\0',b'NX769J GOP31 source n=',
              b'NX769J MINI V1 ',b'_armcpu_spi_attach\0',b'_armcpu_spi_mask\0',
              b'NX769J service exit name=',b'NX769J PLPAIR files=')
    need(b'nx769j-a2d-mini\0' not in image and
         all(name.encode()+b'\0' in image for name in PREVIEW),'Wrong R419 preview implementation')
    need(all(v in image for v in expected) and b'DBV publication=%u owner=GOP' not in image,
         'Missing or duplicate D94AP service')
    need(not any(v in image for v in (*PREVIOUS['SDR']['OLD'],b'HOUJI-DPU10: linear control',
             b'/private/var/ngpu/p-1a3da7c1b8930d9a57e45ff9',b'/private/var/ngpu/p-9a0f9295ab308d5950927ce7')),
         'Legacy compositor or installer selected')
    for name in PREVIOUS['SDR']['DONOR']:
        token=name.encode()+bytes(1)
        need(token in image,'Missing A750 export '+name)
        image=image.replace(token,b'')
    need(b'_tb710fu_' not in image,'Unknown donor dependency')


    need(all((phase+scope).encode()+bytes(1) in image for phase in ('lMin','lMid','lMax')
             for scope in ('Panel','Product')), 'Missing D94AP request endpoints')
    need(b'NX769J SVCSTAT id=' in image, 'Missing service stage accounting')
    need(all(s in image for s in (b'NX769J GOP admission retries spent, head retained',
         b'HOUJI-DPU10 sample reason=',b'HOUJI-DPU10 ack pipe=',b'HOUJI-DPU10 recovered fc=')),
         'Missing native retry and decoder ownership paths')
    need(all(s in image for s in (b'DisplayBrightnessSliderPosition',b'HOUJI-DPU10 replace old=',
         b'_nx769j_backlight_poll\0')), 'Missing D94AP DSI transaction or VIG recovery')


def check_consumers(kernel,plugin):
    policy=api('sdr_boot/build.py')
    policy['CLIENT']['check_plugin'](plugin,PLUGIN)
    policy['NATIVE']['PREVIOUS']['check_consumers'](kernel,plugin)
    need(all(x in plugin for x in (b'_wsDrainSlot',b'initBLControl:',b'physical brightness control selected')),
         'Unpaired Metal client or display selector')
    check_link(kernel)
