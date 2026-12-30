# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Select only the R425 worker on the exact R424 passive stack."""
from pathlib import Path, PurePosixPath
import runpy

HERE=Path(__file__).resolve().parent
BOARD=HERE.parents[1]
P=runpy.run_path(str(BOARD/'package/radio_native424/selector.py'))
need,read,sha=(P[k] for k in ('need','read','sha'))
PAIR=P['PAIR']
WIFI=P['WIFI']
FORCE=P['FORCE']
TARGET=P['S']/'radio_native425'
STAMP='radio425.json'
PIN='b5589c43f91d67576770bdd2bc91a25bd20e14b5e7070020900e2f71f7b7c304'

def group(meta,folder,resolve):
    path=str(folder)
    need(path==str(TARGET) and meta.get('radio424')==str(P['TARGET']),'Expected the passive R424 group')
    parent,_,bt=P['group'](meta,meta['radio424'],resolve)
    stamp=resolve(path+'/'+STAMP)
    need(sha(stamp)==PIN,'Unrecognized R425 worker receipt')
    r=read(stamp)
    need(meta['receipts'].get(meta['radio424']+'/'+P['STAMP'])==r['radio424']==P['PIN'] and
         r['profile']==parent['profile'] and r['target']==parent['target'] and
         r['inventory']==18 and r['changed']=='WifiWorker.o' and
         all(r[k] is False for k in ('grant','device','signed','shared_writes')),
         'Changed R425 authorization, parent or firmware inventory')
    for name,h in r['sources'].items():
        local=(BOARD/name).resolve()
        need(local.is_relative_to(BOARD) and sha(local)==h,'R425 source drift '+name)
    for name,h in r['products'].items():
        need(sha(resolve(path+'/'+name))==h,'R425 product drift '+name)
    before=parent['members'][WIFI]
    after=r['members']
    need(len(before)==133 and before.keys()==after.keys() and
         [n for n in before if before[n]!=after[n]]==['WifiWorker.o'] and
         after['WifiWorker.o']==r['products']['WifiWorker.o'] and
         sha(resolve(meta['wifi']+'/Nx769jWifiFiles.inc'))==r['firmware'],'Mismatched driver or files')
    # Validate the actual app view. A different count requires a new worker.
    # The graphics profile continues to own the complete source receipt.
    app=meta['upstream_gop']['apps']
    src=read(resolve(app+'/source.json'))
    need(len(src['metal']['order'])==r['inventory'],'Worker and addon counts disagree')
    headers=dict(r['headers'])
    if meta['upstream_gop'].get('submit_handoff'):
        # Only the signed graphics inventory changed. Re-parse the four
        # WLAN payloads against the actual worker before accepting the pair.
        manifest=resolve(app+'/source.json')
        if meta['upstream_gop'].get('producer_preflight') is True:
            need(app==str(P['S']/'runtime430/boot') and
                 sha(manifest)=='e87d012792803606b0cd7bf3d4f6c6bcad579f48aa2f31feffaaffa9a16b9dea'
                 and src['pair_sha256']==meta['upstream_gop']['pair']==
                 '1c0bbae35fcdede90747d69753b694dd59310a6216444178c265e780e24dd3f5',
                 'Unpaired R430 graphics manifest')
            headers['Nx769jPrelinkPair.inc']='9749d6207d6a8dc6e3d3a4a441969bfa95a5af40785398cd46c6f31381dc953a'
        else:
            need(sha(manifest)=='0d330306b048ade198aaadfda711cbde12c5b6a3a144fa00c3971783ccc5a84e'
                 and src['pair_sha256']==meta['upstream_gop']['pair']==
                 '2b6288e5f57dc911c81383d40062aa5b64fcf2cc285757b2aecde82e82c8f0c4',
                 'Unpaired R427 graphics manifest')
            headers['Nx769jPrelinkPair.inc']='638df056888ebd3fc41f708831cf7d136b6715e3019f57bd1e373f20d1e2818a'
        inventory=runpy.run_path(str(HERE/'build.py'))['inventory']
        need(inventory(manifest.parent,resolve(meta['wifi']+'/Nx769jWifiFiles.inc').read_text())==
             r['inventory'], 'Wireless inventory mismatch')
    for name in ('Nx769jPrelinkPair.inc','Nx769jPrelinkAirWarm.inc','Nx769jPrelinkAddon.inc'):
        need(sha(resolve(app+'/bsd/kern/'+name))==src['headers'][name]==headers[name],
             'Mismatched R425 firmware or launch contract '+name)
    return parent,r,bt

def select(meta,folder,wifi,apps):
    folder=folder.resolve()
    need('radio425' not in meta and str(apps.resolve())==meta['upstream_gop']['apps'],
         'Expected actual paired application directory')
    parent,r,_=group(meta,folder,Path)
    need(str(wifi)==str(P['TARGET']/WIFI) and sha(wifi)==parent['products'][WIFI] and
         meta['wireless']==parent['products']['wireless.o'],'Select R424 first')
    meta.update(radio425=str(folder),wireless=r['products']['wireless.o'])
    meta['receipts'][str(folder/STAMP)]=PIN
    return folder/WIFI,set(r['required'])

def audit(meta,link,resolve,pins):
    # Apply the R424 identity rules to the real final command. The sole
    # override is the approved worker member and its measured partial link.
    path=meta['radio425']
    parent,r,bt=group(meta,path,resolve)
    cmd=link['command']
    stamp=path+'/'+STAMP
    owner=meta['radio424']+'/'+P['UNIT']
    banned={'WcnOwner.o','WcnEvidence.o','WcnHistory.o','Drv2Capture.o','EarlyWcn.o','EarlyWcn.obj',
            'Wcn418.o','Wcn420.o','Wcn422.o','Nx769jWcnPower.o','Nx769jCdc.o','Nx769jSourceStorage.o',
            'WifiWorker.o',WIFI}
    required=set(parent['exports'])|set(r['required'])|PAIR['COEX']|{PAIR['FREQ']}
    need(meta['receipts'].get(stamp)==PIN and cmd[-5]==owner and
         [x for x in cmd if PurePosixPath(x).name==P['UNIT']]==[owner] and
         not any(PurePosixPath(x).name in banned for x in cmd) and required<=set(link['required']) and
         pins[PAIR['ARCHIVE']]==link['archives'][bt]==PAIR['BT_LIB'] and cmd.count(FORCE+bt)==1 and
         meta['bluetooth']+'/'+PAIR['ARCHIVE'] not in link['archives'] and
         link['wifi']==r['products'][WIFI] and
         meta['wireless']==r['products']['wireless.o']==sha(resolve(cmd[-1])),
         'Mixed wireless provider or executor in R425')
    for name in (P['UFS'],P['CDC']):
        if name==P['CDC'] and 'epss430' in meta:
            runpy.run_path(str(BOARD/'package/display/gopv2/epss430/selector.py'))['audit_cdc'](
                meta,link,resolve,pins,parent)
            continue
        archive=meta['radio424']+'/'+name
        need(link['archives'].get(archive)==pins[name]==parent['products'][name] and
             cmd.count(FORCE+archive)==1,'Changed passive client archive '+name)
    return {stamp,meta['radio424']+'/'+P['STAMP'],meta['radio420']+'/'+P['P']['STAMP']}
