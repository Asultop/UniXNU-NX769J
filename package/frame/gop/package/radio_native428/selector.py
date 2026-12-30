# SPDX-License-Identifier: BSD-2-Clause-Patent
"""A read-only Kiwi preflight paired with the original R425 radio group."""
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
BOARD = HERE.parents[1]
S = PurePosixPath('/home/alivn/unixnu-out/prelink-revival')
TARGET = S/'radio_native428'
KIWI = S/'wcn-kiwi'
PARENT = S/'radio_native425'
STAMP = 'radio428.json'
UNIT = 'Nx769jWcnKiwi.o'
WIFI = 'libNX769JWifi.a'
PIN = '9d50908e428b1eae535d608db3500154bb6c681bb7988638c2fd00455593a818'

def need(ok,why):
    if not ok:
        raise ValueError(why)

def sha(path):
    return sha256(path.read_bytes()).hexdigest()

def group(meta, folder, resolve):
    gpu = meta.get('upstream_gop',{})
    producer=gpu.get('producer_preflight') is True
    need(not producer or all(gpu.get(k) is True for k in
         ('recurrence_guard','writer_generation','dsi_retire','cdp_rt')), 'Incomplete R430 graphics')
    drain=gpu.get('dbv_drain') is True
    need(not drain or (producer and gpu.get('dbv_latest') is True and
         gpu.get('handoff_ack') is True and gpu.get('dbv_ceiling') is True),
         'Unpaired R432 DSI0 and VIG handoff')
    need(str(folder)==str(TARGET) and gpu.get('decoder_replacement') is True and
         gpu.get('submit_handoff') is True and gpu.get('display')==str(S/(
             'runtime433/scan-c' if drain and gpu.get('radio433') else
             'runtime432/scan-c' if drain else
             'runtime431/scan-c' if producer and gpu.get('dbv_latest') is True else
             'runtime430/scan-c' if producer else 'runtime429/scan-c' if gpu.get('recurrence_guard') is True else 'runtime428/scan-c')) and
         gpu.get('apps')==str(S/('runtime430/boot' if producer else 'runtime427/boot')) and
         meta.get('radio425')==str(PARENT) and meta.get('kiwi')==str(KIWI),
         'R428 needs the decoder replacement and the R427 application and radio group')
    stamp = resolve(str(TARGET/STAMP))
    need(sha(stamp)==PIN,'Unrecognized R428 read-only clock receipt')
    r = json.loads(stamp.read_bytes())
    for name, key in ((KIWI/'kiwi.json','kiwi'),(PARENT/'radio425.json','radio425')):
        need(meta['receipts'].get(str(name))==r[key]==sha(resolve(str(name))),
             'Changed R428 predecessor '+key)
    old = json.loads(resolve(str(KIWI/'kiwi.json')).read_bytes())
    need(r['profile']==old['profile']=='ios-27.0.1-24A446' and
         r['target']==old['target']=='arm64e-apple-ios27.0' and
         r['parent']==old['object_sha256']==sha(resolve(str(KIWI/UNIT))) and
         r['exports']==old['exports'] and r['imports']==old['imports'] and
         r['writes']==0 and r['reads']==[0x58,0x5c] and r['passes']==2 and
         old['grant'] is False and all(r[key] is False for key in ('grant','device','signed')) and
         r['wifi']==sha(resolve(str(PARENT/WIFI))) and
         r['wireless']==meta['wireless']==sha(resolve(str(PARENT/'wireless.o'))),
         'Unexpected R428 protocol, registration or WLAN change')
    for name,h in {**old['sources'],**r['inputs']}.items():
        f=(BOARD/name).resolve()
        need(f.is_relative_to(BOARD) and sha(f)==h,'R428 input drift '+name)
    for name,h in r['products'].items():
        need(sha(resolve(str(TARGET/name)))==h,'R428 output drift '+name)
    return r

def select(meta,folder,wcn,wifi):
    need('radio428' not in meta and str(wcn)==str(KIWI) and str(wifi)==str(PARENT/WIFI),
         'Select the R425 worker and original Kiwi inputs before R428')
    group(meta,folder.resolve(),Path)
    meta['radio428']=str(TARGET)
    meta['receipts'][str(TARGET/STAMP)]=PIN
    return folder/UNIT

def audit(meta,link,resolve):
    r=group(meta,meta['radio428'],resolve)
    cmd=link['command']
    where=str(TARGET/UNIT)
    forbidden={'WifiPlatform.o','WifiWorker.o',WIFI,'WcnOwner.o'}
    need(meta['receipts'].get(str(TARGET/STAMP))==PIN and cmd[-4]==where and
         [arg for arg in cmd if PurePosixPath(arg).name==UNIT]==[where] and
         not any(PurePosixPath(arg).name in forbidden for arg in cmd) and
         link['wifi']==r['wifi'] and set(r['exports'])<=set(link['required']) and
         sha(resolve(cmd[-4]))==r['products'][UNIT], 'Mixed R428 survey or radio objects')
    return str(TARGET/STAMP)
