# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build or verify the R416 WCN7850 replacement for the D94AP 24A446 fileset."""
import argparse
from pathlib import Path, PurePosixPath
import hashlib
import json
import subprocess as sp
import tempfile

HERE = Path(__file__).resolve().parent
BOARD = HERE.parents[1]
PRIOR = '/mnt/c/AsulTop/UniXNU-NX769J-Prelink'
ARCHIVE = 'libNX769JBluetooth.a'
WIFI = 'libNX769JWifi.a'
BASE = 'bab0592fc282a2e42bbaf8baa8a6151ef4b48049fae6e6ececa45bafda93e350'
WCN = 'c0a2c3be543ea041b1079accda905e9239eba01653f81c87786c85fc34d3fcfb'
NETWORK = '28be8310599bc7c77413484eec77bba8aa6644bf6a5e5922989e959b2856cbdd'
LOCK = '64331b5b5566d8a0b368b51cf44f8ecb6735ec1a2b9d466f52525245e56450a0'
QCA = 'f61266ce4e54bafd0986f967201b0fcc77406f6f'
ATH = 'aa9a1b024ffb5ca782fda6a4f43c23e32f5383af'
COEX = {'_qbt_set_wifi_coex', '_qbt_coex_clamp_le_scan_cmd'}
FREQ = '__ZN7nx_wifi3net13associatedMHzE'
PROFILE = 'ios-27.0.1-24A446'
TARGET = 'arm64e-apple-ios27.0'
LAYOUTS = {'active': [68, 56, 64], 'catalog': [72, 64, 64]}
# Reproduced from the same source inputs in two separate output directories.
BT_LIB = 'be7b5c9a513622d25f512f90a156d27ce9558968922a3f0e327a402d2e7ac40d'
WIFI_LIB = '2fff488567516d86783e3c9b91461a89be032d5495e6be50c0e393792ba3b295'
INPUT = '3f051f049b695d178f23add9784df98e1db64250fcbcabe1faaf112b3c07cc1e'
PATCH = '73ef9a06e3f8e01563cf385fe28fe602f60f07bd000df82bb39bbe96c40e1b33'
TARGETS = {
    'BluetoothPrelinkFirmware.h':'18b3580c35834412e9c9150f75b20ac9f259053a37a659de4d44d06b4b19f800',
    'BluetoothPrelinkFirmware.c':'d73b5c1d2f05d73b4cdb54178c4415d50d2b2725aad18a1a2292482b3781e159',
    'BluetoothRuntime.cpp':'37afa501dfb2e785d7564270c6aff437f7fb4370ac50b654406531f5d64258f2',
    'WifiNet.cpp':'206a22afcb30d360bda56f341de32d020d452e40ffa6a3d0b8d04bdfa17a86ab'
}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def blob(f):
    data = f.read_bytes()
    return hashlib.sha1(b'blob %d\0'%len(data)+data).hexdigest()


def read(f):
    return json.loads(f.read_bytes())


def catalog_sources(catalog, core):
    import tomllib
    pins = {row['id']:row['revision'] for row in tomllib.loads((core/'components.toml').read_text())['component']
            if row['id'] in {'QcaBluetooth', 'Ath12kWifi'}}
    need(pins == {'QcaBluetooth':QCA, 'Ath12kWifi':ATH}, 'Different radio catalog')
    need(sha(HERE/'radio-lock.json') == LOCK, 'Radio lock changed')
    lock = read(HERE/'radio-lock.json')
    need(lock['revision']==QCA and lock['wifi_revision']==ATH and
         len(lock['bluetooth'])==23, 'Different component lock')
    qca = catalog/'QcaBluetooth'
    need(all(blob(qca/f)==h for f,h in lock['bluetooth'].items()), 'Incorrect upstream files')
    newer = catalog/'Ath12kWifi/include'
    need(blob(newer/'nw_abi.h')==lock['wifi']['include/nw_abi.h'], 'Unexpected Ath12kWifi ABI')
    for name, folder in [('active', BOARD/'drivers/Ath12kWifi/include'), ('catalog', newer)]:
        code = '#include "nw_abi.h"\n'
        for kind, size in zip(('nw_wifi_status','nw_wifi_events','nw_board'), LAYOUTS[name]):
            code += f'_Static_assert(sizeof(struct {kind})=={size},"{kind}");\n'
        sp.run(['/opt/unixnu-linux/llvm/bin/clang-24','-target',TARGET,'-ffreestanding','-std=c11',
                '-fsyntax-only','-I',folder,'-x','c','-'],input=code,text=True,check=True)
    return qca


def prepare(out, qca, old, wifi):
    original = old.parent
    need(sha(original/'bluetooth.json')==INPUT, 'Unknown Bluetooth receipt')
    report = read(original/'bluetooth.json')
    need(sha(original/'compile.json')==report['compile_sha256'] and
         sha(old)==report['archive_sha256'], 'Unpaired controller')
    recipes = read(original/'compile.json')
    linux = original/'linux'
    need(read(qca/'tools/source-lock.json')['files']==report['linux'] and
         all(sha(linux/Path(n).name)==h for n,h in report['linux'].items()), 'Different Linux snapshot')
    work = out/'bluetooth'
    work.mkdir()
    for name, digest in report['sources'].items():
        if name.startswith('drivers/QcaBluetooth/') or name.endswith('/BluetoothPrelinkRequest.h'):
            continue
        path = BOARD/name
        need(sha(path)==digest, 'Changed phone source '+name)
        if path.name in TARGETS:
            (work/path.name).write_text(path.read_text())
    need(sha(wifi/'wifi-archive.json')==NETWORK, 'Different WCN transport')
    net = read(wifi/'wifi-archive.json')
    need(sha(BOARD/'package/WifiNet.cpp')==net['sources']['package/WifiNet.cpp'], 'Changed Wi-Fi owner')
    (work/'WifiNet.cpp').write_text((BOARD/'package/WifiNet.cpp').read_text())
    patch = HERE/'radio-owner.patch'
    need(sha(patch)==PATCH, 'Firmware patch changed')
    sp.run(['git','apply','--whitespace=error',str(patch)],cwd=work,check=True)
    need(all(sha(work/f)==h for f,h in TARGETS.items()), 'Wrong firmware policy')
    members = sp.check_output(['llvm-ar','t',old],text=True).splitlines()
    need(members==list(report['members']) and len(members)==7,'Unexpected Bluetooth members')
    rebuilt = []
    deps = set()
    commands = {}
    for member in members:
        if member=='Sm8650GeniUart.o':
            need(sha(original/member)==report['members'][member], 'UART14 ownership changed')
            (work/member).write_bytes((original/member).read_bytes())
            continue
        recipe = recipes[member]
        cmd = recipe['command'][:]
        if member=='btqca.o':
            idx = cmd.index(PRIOR+'/package/BluetoothPrelinkRequest.h')
            need(cmd[idx-1]=='-include','Unexpected request override')
            del cmd[idx-1:idx+1]
        cmd = [arg.replace(PRIOR+'/drivers/QcaBluetooth',str(qca)).replace(PRIOR,str(BOARD)) for arg in cmd]
        need(cmd[3:5]==['-o',str(original/member)] and cmd.count('-o')==cmd.count('-MF')==1 and
             '--target=arm64e-apple-ios27.0' in cmd and '-DNX769J_PRELINK_BT=1' in cmd and
             not any(k.startswith(('-serialize','-save-temps','-MJ')) for k in cmd),'Wrong radio recipe')
        if Path(cmd[2]).name in TARGETS:
            cmd[2] = str(work/Path(cmd[2]).name)
            cmd.append('-I'+str(BOARD/'package'))
        dep = work/Path(member).with_suffix('.d')
        cmd[4], cmd[cmd.index('-MF')+1] = str(work/member), str(dep)
        cmd.extend(prefix_maps(work))
        commands[member] = dict(command=cmd, cwd=recipe['cwd'])
        sp.run(cmd,cwd=recipe['cwd'],check=True)
        text = dep.read_text()
        need('BluetoothPrelinkRequest.h' not in text and PRIOR not in text and
             str(BOARD/'drivers/QcaBluetooth') not in text, 'Mixed controller headers')
        if member in ('BluetoothRuntime.o','BluetoothPrelinkFirmware.o'):
            need(str(work/'BluetoothPrelinkFirmware.h') in text,'Wrong firmware transaction layout')
        deps.update(t for t in text.split() if t.startswith(str(qca)+'/'))
        rebuilt.append(member)
    need(all(str(qca/k) in deps for k in ['include/qbt.h','src/qbt_internal.h','src/qbt_core.c']),
         'Unused official source')
    target = work/ARCHIVE
    sp.run(['llvm-ar','--format=darwin','rcsD',target,*members],cwd=work,check=True)
    hashes = {name:hashlib.sha256(sp.check_output(['llvm-ar','p',target,name])).hexdigest() for name in members}
    need(all(sha(work/n)==v for n,v in hashes.items()), 'Wrong Bluetooth object')
    exports = set(sp.check_output(['llvm-nm','-jgU',target],text=True).splitlines())
    before = set(sp.check_output(['llvm-nm','-jgU',old],text=True).splitlines())
    need(exports==before | COEX, 'Missing platform or radio API')
    refs = set(sp.check_output(['llvm-nm','-ju',work/'BluetoothRuntime.o'],text=True).splitlines())
    need({FREQ, '_qbt_set_wifi_coex', '_nx_bt_firmware_get', '_qbt_boot'} <= refs,
         'Missing UART owner call to official coexistence policy')
    requests = sp.check_output(['llvm-nm','-ju',work/'btqca.o'],text=True).splitlines()
    need(requests.count('_qbt_lx_request_firmware')==1, 'Missing Linux firmware request')
    wireless = recompile_wifi(wifi,work,recipes['BluetoothRuntime.o']['cwd'],net,commands)
    (out/'compile.json').write_text(json.dumps(commands,indent=2)+'\n')
    return dict(archive=sha(target),members=hashes,replaced=rebuilt), wireless


def prefix_maps(work):
    return [f'-f{kind}-prefix-map={work}=NX769J-WCN417' for kind in ('debug','macro')]


def recompile_wifi(original, work, cwd, meta, commands):
    # Keep all 125 Linux stack objects and their matching nw_abi.h.
    # The catalog status and event structures do not match this generation.
    source = original/'libNX769JWifi.a'
    need(sha(source)==meta['archive_sha256'] and len(meta['members'])==133 and
         meta['component_objects']==125, 'Wrong Wi-Fi generation')
    for name, digest in meta['sources'].items():
        if name.startswith('drivers/Ath12kWifi/') or name.startswith('package/WifiNet'):
            need(sha(BOARD/name)==digest, 'Wi-Fi dependency mismatch '+name)
    folder = work/'network'
    folder.mkdir()
    names = sp.check_output(['llvm-ar','t',source],text=True).splitlines()
    need(names==list(meta['members']) and all(Path(n).name==n and n.endswith('.o') for n in names),
         'Wi-Fi archive order')
    sp.run(['llvm-ar','x',source],cwd=folder,check=True)
    for name in names:
        raw = (folder/name).read_bytes()
        need(any(raw[len(raw)-i:]==b'\n'*i and
             hashlib.sha256(raw[:len(raw)-i]).hexdigest()==meta['members'][name]
             for i in range(8)), 'Unverified Wi-Fi object '+name)
    cmd = [k.replace(PRIOR,str(BOARD)) for k in meta['commands']['WifiNet.o']]
    need(cmd[3:5]==['-o',str(original/'WifiNet.o')] and cmd.count('-MF')==cmd.count('-o')==1 and
         not any(k.startswith(('-serialize','-save-temps','-MJ')) for k in cmd), 'Bad Wi-Fi compile')
    cmd[2],cmd[4] = str(work/'WifiNet.cpp'),str(folder/'WifiNet.o')
    cmd[cmd.index('-MF')+1] = str(folder/'WifiNet.d')
    cmd.extend(prefix_maps(work))
    commands['WifiNet.o'] = dict(command=cmd,cwd=cwd)
    sp.run(cmd,cwd=cwd,check=True)
    need(str(BOARD/'drivers/Ath12kWifi/include/nw_abi.h') in (folder/'WifiNet.d').read_text(),
         'Wrong Wi-Fi ABI')
    archive = folder/source.name
    sp.run(['llvm-ar','--format=darwin','rcsD',archive,*names],cwd=folder,check=True)
    need(sp.check_output(['llvm-ar','t',archive],text=True).splitlines()==names and
         sp.check_output(['llvm-ar','p',archive])==b''.join((folder/n).read_bytes() for n in names),
         'Wrong order or content in rebuilt Wi-Fi archive')
    cmd = ['/opt/unixnu-linux/CommandLineTools/usr/bin/ld','-r','-arch','arm64e',
           '-platform_version','ios','27.0','27.0','-all_load']
    for seg,sections,dest in [('__TEXT',('__cstring','__const'),'__NXWIFI_RO'),
                              ('__DATA',('__data','__bss','__common'),'__NXWIFI_RW')]:
        for section in sections:
            cmd.extend(['-rename_section',seg,section,dest,section])
    target = folder/'wireless.o'
    sp.run([*cmd,'-o',target,archive],check=True,cwd=folder)
    def symbols(p, flag):
        return set(sp.check_output(['llvm-nm',flag,p],text=True).splitlines())
    old = original/'wireless.o'
    need(sha(old)==meta['combined_sha256'] and
         symbols(target,'-jgU')==symbols(old,'-jgU')|{FREQ} and
         symbols(target,'-ju')==symbols(old,'-ju'), 'Unexpected Wi-Fi ABI change')
    return dict(combined=sha(target),changed=['WifiNet.o'],net=sha(folder/'WifiNet.o'),
                retained=132,component_objects=125,archive=sha(archive))


def models(out, qca):
    # The host process uses synthetic NVM and the same Linux sources as the kernel.
    work = out/'bluetooth'
    flags = ['/usr/bin/gcc','-B/usr/bin/','-std=c11','-O1','-g','-Wall','-Wextra','-Werror',
             '-Wno-unused-parameter','-Wno-sign-compare','-Wno-misleading-indentation',
             '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
             '-Iinclude','-Isrc','-Ishim','-Iout/linux','-I'+str(work),'-I'+str(BOARD/'package')]
    runtime = ['src/qbt_core.c','src/qbt_linux.c','out/linux/btqca.c']
    linux = read(qca/'tools/source-lock.json')['files']
    need(all(sha(qca/'out/linux'/Path(f).name)==d for f,d in linux.items()),'Unpaired Linux tests')
    with tempfile.TemporaryDirectory(prefix='models-',dir=out) as temp:
        for name, units in [('runtime', [*runtime,'tests/runtime.c']), ('geni',['src/qbt_geni.c','tests/geni.c']),
                            ('owner',[*runtime,HERE/'radio-test.c',work/'BluetoothPrelinkFirmware.c','-lcrypto'])]:
            obj = Path(temp)/name
            sp.run([*flags,*units,'-o',obj],cwd=qca,check=True)
            sp.run([obj],check=True,timeout=30)


def original(meta, resolve):
    """Check the original three receipts before selecting the two replacement libraries."""
    need(meta and all(k in meta for k in ('bluetooth','wifi','kiwi')), 'Missing WCN preflight')
    bt, wifi, kiwi = (meta[k] for k in ('bluetooth','wifi','kiwi'))
    for name,digest in ((bt+'/bluetooth.json',INPUT), (wifi+'/wifi-archive.json',NETWORK),
                        (kiwi+'/kiwi.json',WCN)):
        need(meta['receipts'].get(name)==sha(resolve(name))==digest,'Unpaired radio receipt '+name)
    b,w,k = (read(resolve(f)) for f in (bt+'/bluetooth.json',wifi+'/wifi-archive.json',kiwi+'/kiwi.json'))
    need(not k['grant'] and not b['authority'] and w['handoff'] and
         k['wifi']==NETWORK and k['bluetooth']==INPUT and
         k['object_sha256']==sha(resolve(kiwi+'/Nx769jWcnKiwi.o')) and
         b['blob_sha256']==sha(resolve(bt+'/Nx769jBluetoothBlobs.o')) and
         b['archive_sha256']==sha(resolve(bt+'/'+ARCHIVE)) and
         w['archive_sha256']==sha(resolve(wifi+'/'+WIFI)) and
         w['combined_sha256']==sha(resolve(wifi+'/wireless.o')),
         'Radio grant, firmware or R416 inputs changed')
    return b,w


def verify(meta, directory, resolve):
    b,w = original(meta,resolve)
    prefix = directory+'/bluetooth'
    bt, wifi = prefix+'/'+ARCHIVE, prefix+'/network/'+WIFI
    report = read(resolve(directory+'/radio.json'))
    need(sha(HERE/'radio-lock.json')==report['lock']==LOCK and
         sha(HERE/'radio-owner.patch')==report['patch']==PATCH and
         report['base']==BASE and report['profile']==PROFILE and report['target']==TARGET and
         report['qca']==QCA and report['abi_check_only']==ATH and report['layouts']==LAYOUTS and
         report['authority'] is False and report['request_macro'] is False and
         report['compile']==sha(resolve(directory+'/compile.json')),
         'Unrecognized R417 radio receipt')
    need(all(sha(resolve(prefix+'/'+name))==h for name,h in TARGETS.items()),
         'Wrong radio ownership source')
    controller, net = report['controller'],report['wifi']
    changed = [n for n in b['members'] if n!='Sm8650GeniUart.o']
    need(controller['archive']==sha(resolve(bt))==BT_LIB and
         list(controller['members'])==list(b['members']) and controller['replaced']==changed and
         all(sha(resolve(prefix+'/'+n))==h for n,h in controller['members'].items()) and
         [n for n,h in b['members'].items() if controller['members'][n]!=h]==changed,
         'Unexpected QcaBluetooth or UART14 member')
    need(net['archive']==sha(resolve(wifi))==WIFI_LIB and net['changed']==['WifiNet.o'] and
         net['component_objects']==w['component_objects']==125 and net['retained']==132 and
         net['net']==sha(resolve(prefix+'/network/WifiNet.o'))!=w['members']['WifiNet.o'] and
         net['combined']==sha(resolve(prefix+'/network/wireless.o'))!=w['combined_sha256'],
         'Unexpected wireless replacement')
    return bt, wifi, net['combined']


def select(meta, directory):
    """Select the paired archives only after the original UART, display and Kiwi checks."""
    directory = str(directory.resolve())
    need('radio417' not in meta, 'Duplicate WCN replacement')
    bt, wifi, combined = verify(meta,directory,Path)
    stamp = directory+'/radio.json'
    meta['radio417'] = directory
    meta['wireless'] = combined
    meta['receipts'][stamp] = sha(Path(stamp))
    return Path(bt), Path(wifi), COEX|{FREQ}


def audit(meta, link, resolve, pins):
    """Recheck the effective link inputs during native linking and image packaging."""
    directory = meta['radio417']
    need(PurePosixPath(directory).is_absolute() and '..' not in PurePosixPath(directory).parts,
         'Expected an absolute WSL radio path')
    bt, _, combined = verify(meta,directory,resolve)
    stamp = directory+'/radio.json'
    need(meta['receipts'].get(stamp)==sha(resolve(stamp)) and
         pins[ARCHIVE]==link['archives'][bt]==BT_LIB and
         link['command'].count('-Wl,-force_load,'+bt)==1 and
         meta['bluetooth']+'/'+ARCHIVE not in link['archives'] and
         link['wifi']==WIFI_LIB and meta['wireless']==combined==sha(resolve(link['command'][-1])) and
         COEX|{FREQ}<=set(link['required']), 'Incomplete R417 radio link')
    return True


def main(core, catalog, base, out, check):
    need(sha(base/'native.json')==BASE,'Expected R416 link37')
    link = read(base/'native.json')
    meta = link['peripherals']
    b,w = original(meta, Path)
    old = Path(meta['bluetooth'])/ARCHIVE
    wifi = Path(meta['wifi'])
    need(sha(base/'adapters.native')==link['native'] and not link['unresolved'] and
         link['archives'][str(old)]==b['archive_sha256'] and
         link['wifi']==w['archive_sha256'] and
         sha(base/'wireless.o')==meta['wireless']==w['combined_sha256'], 'Different R416 inputs')
    qca = catalog_sources(catalog,core)
    if not check:
        need(not any(out.is_relative_to(p) for p in (BOARD,core,base,catalog,wifi,old.parent)) and
             not any((out/f).exists() for f in ('radio.json','bluetooth','compile.json')),
             'Use a fresh external radio directory')
        out.mkdir(parents=True,exist_ok=True)
        controller, net = prepare(out,qca,old,wifi)
        need(controller['archive']==BT_LIB and net['archive']==WIFI_LIB,
             'Reproduction differs from the R417 archives')
        models(out,qca)
        report = dict(profile=PROFILE,target=TARGET,base=BASE,patch=PATCH,lock=LOCK,
                      qca=QCA,abi_check_only=ATH,layouts=LAYOUTS,authority=False,request_macro=False,
                      compile=sha(out/'compile.json'),controller=controller,wifi=net)
        (out/'radio.json').write_text(json.dumps(report,indent=2)+'\n')
    select(meta,out)
    if check:
        models(out,qca)
    print('PASS R416 inputs, 23 QcaBluetooth sources, 6 of 7 Bluetooth and 1 of 133 Wi-Fi objects rebuilt')
    print('Bluetooth',BT_LIB,'Wi-Fi',WIFI_LIB,'wireless.o',meta['wireless'])


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('core','catalog','base','out'):
        parser.add_argument('--'+arg,type=lambda x: Path(x).resolve(),required=True)
    parser.add_argument('--check', action='store_true')
    main(**vars(parser.parse_args()))
