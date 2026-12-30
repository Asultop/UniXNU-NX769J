#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Rebind only the graphics inventory in the verified 24A446 boot sources."""
import argparse
import json
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent
OLD=runpy.run_path(str(HERE.parent/'runtime421/profile.py'))
BASE=OLD['api']('upstream_apps/build.py')
WCN=runpy.run_path(str(HERE.parents[2]/'wcn418/build.py'))
need,sha,read=(OLD[key] for key in ('need','sha','read'))
STAGE=Path.home()/'unixnu-out/prelink-revival'
ROOT=Path('/mnt/d/Unixnu-build/out/prelink-revival')
PAIR='2c06e6ee96d1b1ca1f16f9cef6f3e2eb20cbbb86bd0f53b80ca0a7262bfb221d'
PLUGIN='0efe7e2f94bab952c1074ed7ca091605f881cbfe1b897ff7e2d8707b9e51284d'
COMPOSITOR='compositor43'
BYTES=16295021


def pair(folder, *, generation=COMPOSITOR, pin=PAIR, plugin=PLUGIN):
    owner=BASE['CLIENT']
    need(folder.parent.name==generation and sha(folder/'pair.json')==pin,'Wrong signed source')
    report=owner['verify_pair'](folder.parents[1]/'compositor25/pair',folder.parent,folder)
    addon=(folder/'gpuaddon').read_bytes()
    trust=(folder/'trustcache').read_bytes()
    entries=owner['decode_addon'](addon)
    clients=sorted(entries['addons/NativeAdrenoMetal.clients'][1].decode('ascii').splitlines())
    need(report['plugin_sha256']==plugin and report['backend']=='NativeMetalV2' and
         report['architecture']=='arm64e' and report['core_revision']==OLD['CORE'] and
         report['nativemetal_revision']==OLD['METAL'] and report['adreno740_revision']==OLD['ADRENO'] and
         report['gop_revision']==OLD['GOP'] and len(set(clients))==len(clients)==15 and len(entries)==18 and
         report['generation_bytes']==BYTES and report['page_size']==4096 and
         (report['plugin_pages'],report['vktest_pages'])==(3890,48),'D94AP client ABI mismatch')
    return addon,trust,dict(pair=report,pages=dict(plugin=3890,vktest=48),
                            contract=dict(entries=len(entries),native_metal=True,ui_clients=clients))


def origin(folder, *, runtime='runtime422'):
    need(folder==STAGE/runtime/'boot' and folder.resolve()==folder,'Wrong application directory')
    return STAGE/'wcn418'


def build(check, *, runtime='runtime422', view='native43', generation=COMPOSITOR, pin=PAIR, plugin=PLUGIN):
    target=STAGE/runtime/'boot'
    source=origin(target,runtime=runtime)/'boot'
    need(sha(source/'source.json')==OLD['APP'],'Different radio boot input')
    app=read(source/'source.json')
    pins=WCN['app_inputs'](source,app)
    need(app['pair_sha256']==OLD['PAIR'] and not app['injected_environment'] and
         not app['reuse_only'] and not app['wcn418']['grant'],'Wrong application policy')
    addon,_,bundle=pair(ROOT/generation/'pair',generation=generation,pin=pin,plugin=plugin)
    report=bundle['pair']
    original=ROOT/'apps/composition25'
    key=BASE['HEADER']
    name=BASE['KERN']+key
    need(sha(original/'source.json')==BASE['PARENT'] and
         sha(original/name)==read(original/'source.json')['headers'][key],'Different original inventory')
    header,order,info=BASE['emit']((original/name).read_bytes(),report,addon)
    prior=app.pop('native39')
    need(order==app['metal']['order'] and info['generation']==prior['generation'] and
         info['original_inventory_sha256']==prior['original_inventory_sha256'] and
         info['directory']=='/private/var/ngpu/p-'+plugin[:24] and
         prior['directory'].encode() not in header and info['directory'].encode() not in (source/name).read_bytes(),
         'Different installation scope')
    info.update(previous_directory=prior['directory'],parent=OLD['APP'])
    app[view]=info
    app.update(pair_sha256=pin,metal=dict(order=order,receipt=report,pages=bundle['pages']))
    app['headers'][key]=BASE['digest'](header)
    if not check:
        target.mkdir(parents=True)
        for rel in pins:
            file=target/rel
            file.parent.mkdir(parents=True,exist_ok=True)
            with file.open('xb') as f:
                f.write(header if rel==name else (source/rel).read_bytes())
        with (target/'source.json').open('xb') as f:
            f.write((json.dumps(app,indent=2)+'\n').encode())
    need(read(target/'source.json')==app and
         [n for n,h in WCN['app_inputs'](target,app).items() if pins[n]!=h]==[name],
         'Changes outside graphics inventory')
    print('PASS 15 inputs, 1 graphics header, 9 versioned files',info['directory'],sha(target/'source.json'))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--check',action='store_true')
    build(cli.parse_args().check)
