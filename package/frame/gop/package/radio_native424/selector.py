# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Verified passive radio assembly. The R420 path stays separately selectable."""
from pathlib import Path, PurePosixPath
import runpy

HERE=Path(__file__).resolve().parent
BOARD=HERE.parents[1]
P=runpy.run_path(str(BOARD/'package/radio_owner419/build.py'))
PAIR=P['PAIR']
need,read,sha=(P[n] for n in ('need','read','sha'))
# These are the producer paths stored in the link, independent of the OS
# auditing it. Only linked_path converts a producer name to a local file.
S=PurePosixPath('/home/alivn/unixnu-out/prelink-revival')
TARGET=S/'radio_native424'
STAMP='radio424.json'
PIN='b34e6fe34530cc0f4c9d6dbd7eb42f68aba3d189bfb46a8f99c1b3b92e470408'
OLD_PIN='92c512acf8956955082b64de9186dc66f8538aef61ce67dc4e3636b5e5a0b725'
UNIT='Wcn424.o'
UFS='libShengUfs.a'
CDC='libNX769JCdc.a'
WIFI='libNX769JWifi.a'
FORCE='-Wl,-force_load,'

def ancestry(meta,parent,resolve):
    # Preserve R420's product and ancestry checks when the host home is a
    # Windows path. Its original validator resolves Path.home() at import.
    for key,filename,pin in [('wcn418','wcn418.json',P['APPS_PIN']),('radio417','radio.json',P['PAIR_PIN'])]:
        name=str(S/key/filename)
        need(meta[key]==str(S/key) and meta['receipts'].get(name)==pin==sha(resolve(name)),
             'Wrong '+key+' ancestry')
    P['BASE']['check_receipt'](str(S/'wcn418'),resolve)
    bt,initial,combined=PAIR['verify'](meta,str(S/'radio417'),resolve)
    lock=read(P['LOCK'])
    stamp=resolve(parent+'/'+P['STAMP'])
    need(sha(stamp)==lock['receipt'],'Changed R420 input receipt')
    r=read(stamp)
    need(r['products']==lock['products'] and r['profile']==PAIR['PROFILE'] and
         r['target']==PAIR['TARGET'] and r['baseline']==P['LINK_PIN'] and
         r['owner_parent']==P['APPS_PIN'] and r['radio_parent']==P['PAIR_PIN'] and
         all(r[k] is False for k in ('grant','efi_producer','device')) and
         set(r['exports'])==P['API'] and P['BASE']['BIND']<=set(r['imports']) and
         r['retained']==132 and r['changed']==['WifiWorker.o'] and r['ath12k']==125 and
         sha(resolve(initial))==PAIR['WIFI_LIB']!=r['products'][WIFI] and
         combined!=r['products']['wireless.o'] and r['products'][P['UNIT']]!=P['BASE']['WORKER'],
         'Mismatched radio420 parent')
    for name,digest in r['sources'].items():
        f=(BOARD/name).resolve()
        need(f.is_relative_to(BOARD) and sha(f)==digest,'R420 source drift '+name)
    for name,digest in r['products'].items():
        need(sha(resolve(parent+'/'+name))==digest,'Changed R420 artifact '+name)
    return r['products'],bt

def group(meta,folder,resolve):
    need(str(folder)==str(TARGET) and meta.get('radio420')==str(S/'radio420'),
         'Wrong R424 source or radio ancestry')
    path=str(folder)
    stamp=resolve(path+'/'+STAMP)
    need(sha(stamp)==PIN,'Unrecognized R424 receipt')
    data=read(stamp)
    parent=meta['radio420']
    old,bt=ancestry(meta,parent,resolve)
    old_stamp=parent+'/'+P['STAMP']
    staged=str(S/'radio_native422/native422.json')
    need(sha(resolve(old_stamp))==data['radio420']==meta['receipts'].get(old_stamp) and
         sha(resolve(staged))==data['radio422']==OLD_PIN and data['profile']==PAIR['PROFILE'] and
         data['target']==PAIR['TARGET'] and data['parents'][WIFI]==old[WIFI] and
         all(data[k] is False for k in ('shared_writes','grant','device','signed')),
         'Mismatched R424 native client profile')
    for name,h in data['sources'].items():
        f=(BOARD/name).resolve()
        need(f.is_relative_to(BOARD) and sha(f)==h,'R424 source drift '+name)
    for name,h in data['products'].items():
        need(sha(resolve(path+'/'+name))==h,'R424 product drift '+name)
    for archive,member,count in [(WIFI,'Nx769jWcnPower.o',133),(UFS,'Nx769jSourceStorage.o',13),
                                 (CDC,'Nx769jCdc.o',6)]:
        members=data['members'][archive]
        need(len(members)==count and members[member]==data['products'][member],
             'Wrong client archive '+archive)
    return data,old,bt

def select(meta,folder,unit,wifi,libs):
    need('radio424' not in meta and 'radio420' in meta,'R424 requires one R420 parent')
    folder=folder.resolve()
    data,old,_=group(meta,folder,Path)
    parent=Path(meta['radio420'])
    need(unit==parent/P['UNIT'] and wifi==parent/WIFI and meta['wireless']==old['wireless.o'],
         'Select the R420 Wi-Fi and WCN pair first')
    changed=list(libs)
    for name in (UFS,CDC):
        selected=[i for i,s in enumerate(changed) if s.startswith(FORCE) and Path(s[len(FORCE):]).name==name]
        need(len(selected)==1,'Missing or duplicate R424 input '+name)
        index=selected[0]
        f=Path(changed[index][len(FORCE):])
        need(sha(f)==data['parents'][name] and (name!=UFS or f==Path(meta['modem'])/name),
             'Unverified R424 parent archive '+name)
        changed[index]=FORCE+str(folder/name)
    meta.update(radio424=str(folder),wireless=data['products']['wireless.o'])
    meta['receipts'][str(folder/STAMP)]=PIN
    return folder/UNIT,folder/WIFI,set(data['exports']),changed

def storage(meta,link,resolve,pins,modem):
    # The MPSS recipe still proves its own one-member change from cadence21.
    # R424 changes only SourceStorage in that exact MPSS result.
    folder=meta['radio424']
    need(folder==str(TARGET) and sha(resolve(folder+'/'+STAMP))==PIN,'Wrong storage group')
    data=read(resolve(folder+'/'+STAMP))
    before=modem['members']
    after=data['members'][UFS]
    return (sha(resolve(meta['modem']+'/'+UFS))==modem['archive']==data['parents'][UFS] and
            before.keys()==after.keys() and
            [n for n in before if before[n]!=after[n]]==['Nx769jSourceStorage.o'] and
            after['NativeUfs.late.o']=='ec60e99c9a7153ae5bfa46619b8a7c1e84fad8c321f8ac43bfb70f2a10429b9d' and
            pins[UFS]==link['archives'][folder+'/'+UFS]==data['products'][UFS])

def audit(meta,link,resolve,pins):
    path=meta['radio424']
    data,_,bt=group(meta,path,resolve)
    cmd=link['command']
    stamp=path+'/'+STAMP
    products=data['products']
    bad={'WcnOwner.o','WcnEvidence.o','WcnHistory.o','Drv2Capture.o','EarlyWcn.o','EarlyWcn.obj',
         'Wcn418.o','Wcn420.o','Wcn422.o','Nx769jWcnPower.o','Nx769jCdc.o','Nx769jSourceStorage.o'}
    expected=path+'/'+UNIT
    need(meta['receipts'].get(stamp)==PIN and cmd[-5]==expected and
         [z for z in cmd if PurePosixPath(z).name==UNIT]==[expected] and
         not any(PurePosixPath(z).name in bad for z in cmd) and
         P['API']|PAIR['COEX']|{PAIR['FREQ']}|set(data['exports'])<=set(link['required']) and
         pins[PAIR['ARCHIVE']]==link['archives'][bt]==PAIR['BT_LIB'] and
         cmd.count(FORCE+bt)==1 and meta['bluetooth']+'/'+PAIR['ARCHIVE'] not in link['archives'] and
         link['wifi']==products[WIFI] and meta['wireless']==products['wireless.o']==sha(resolve(cmd[-1])),
         'Mixed WCN owner, Wi-Fi or Bluetooth in the R424 link')
    for name in (UFS,CDC):
        archive=path+'/'+name
        need(link['archives'].get(archive)==pins[name]==products[name] and cmd.count(FORCE+archive)==1,
             'Missing R424 archive '+name)
    return {stamp,meta['radio420']+'/'+P['STAMP']}
