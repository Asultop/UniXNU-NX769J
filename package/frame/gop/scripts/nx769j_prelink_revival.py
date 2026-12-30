#!/usr/bin/env python3
"""Bind the R136 24A446 inputs and construct a strict fileset outside the source tree."""
import argparse
from collections.abc import Mapping
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import tomllib

BOARD = Path(__file__).resolve().parents[1]
PROFILE = 'ios-27.0.1-24A446'
CORE = '71222d64edd2abc26488368adf49898a08c5b0ed'
PINS = {
    'kits/XnuPrelink': '0ac4483f0ae82dda136c6fb831e43ddeb7924c30',
    'drivers/NativeMetal': '19d7e705ad716b3659908a7bc2eb7536de0b65e0',
    'drivers/Adreno740': '9bf9160945029173f2c64a688f8caed8d74927c5',
    'drivers/GopFramebuffer': '9c23b508716d5aef18e2cbc319fcb7c8c1e00444',
    'drivers/ArmCpu': '3c8744fc103254033712706f8c45d31d4e386a72',
    'drivers/DarwinBoot': 'e27fa7b0708023282b7bc9850e2b913efe96b51c',
}
# The kernel build and R407 recovery archive remain on their reviewed core.
# The new companion uses the official user stack. Pin both inputs separately.
METAL_CORE = '8d507acef18c003e276199af3a72edecf27fa881'
METAL_COMMIT = '46e522aa14d1ee44737b507b442fb0204e431352'
METAL_PAIR = '6366f2fcbc2165ee54bf5c3076e57b85a1b56696ad9e44c27876e2a217d68d03'
METAL_PLUGIN = 'f2adec931ef27e93d6d1d1dc034b6a3bea4183e3bc89a5e3c813cce9f6c9c8f9'
ACTIVE_PINS = {**PINS, 'drivers/NativeMetal': METAL_COMMIT}
GOP_ROOT = BOARD / 'package/display/gopv2'
CATALOG = GOP_ROOT / 'runtime433'


def graphics_index():
    records = json.loads((CATALOG/'history.json').read_bytes())
    release = CATALOG/'release.json'
    if release.is_file():
        records[CATALOG.name] = json.loads(release.read_bytes())
    by_source, by_payload, clients = {}, {}, {}
    for name, spec in records.items():
        if not name.startswith('runtime') or not name[7:].isdigit():
            raise ValueError('Invalid graphics module name')
        for index, key in ((by_source, (spec['scan'], spec['pair'])),
                           (by_payload, (spec['archive'], spec['plugin']))):
            if key in index or any(len(x) != 64 or len(bytes.fromhex(x)) != 32 for x in key):
                raise ValueError('Invalid or ambiguous graphics pair')
            index[key] = name
        first = clients.setdefault(spec['pair'], name)
        if records[first]['plugin'] != spec['plugin']:
            raise ValueError('Pair resolves to two signed plugins')
    return records, by_source, by_payload, clients


RELEASES, BY_SOURCE, BY_PAYLOAD, BY_CLIENT = graphics_index()


@lru_cache(maxsize=None)
def load_graphics(name):
    # A recipe contains executable build logic. Load only the module
    # bound to the actual inputs, never a path from candidate metadata.
    spec = RELEASES[name]
    mod = runpy.run_path(str(GOP_ROOT/name/'profile.py'))
    for key, field in (('DISPLAY','scan'), ('PAIR','pair'), ('PLUGIN','plugin'), ('BOOT','boot')):
        if mod[key] != spec[field]:
            raise ValueError('Changed graphics recipe '+name+' '+key)
    return mod


class GraphicsClients(Mapping):
    def __iter__(self):
        return iter(BY_CLIENT)

    def __len__(self):
        return len(BY_CLIENT)

    def __getitem__(self, pair):
        return load_graphics(BY_CLIENT[pair])


CLIENTS = GraphicsClients()
GOP31 = load_graphics('runtime418')


def display_profile(scan, pair):
    try:
        return load_graphics(BY_SOURCE[scan,pair])
    except KeyError as exc:
        raise ValueError('Unknown D94AP display and graphics pair') from exc


def linked_group(owner, archives):
    """Bind the signed display group to the actual A750 force load."""
    base = owner['release']
    key = 'libNX769JGpu.a'
    variants = CATALOG / 'providers.json'
    records = read(variants) if variants.is_file() else []
    if not isinstance(records, list):
        raise ValueError('Expected a provider list')
    gpu = base['libraries'][key]
    groups = {}
    graphs = set()
    for item in [dict(gpu=gpu, providers=base['providers']), *records]:
        if not isinstance(item, dict) or set(item) != {'gpu', 'providers'}:
            raise ValueError('Invalid provider record')
        if any(not isinstance(v, str) or len(v) != 64 or bytes.fromhex(v).hex() != v
               for v in item.values()):
            raise ValueError('Invalid provider digest')
        pin, graph = item['gpu'], item['providers']
        if pin in groups or graph in graphs:
            raise ValueError('Ambiguous GPU archive or component graph')
        groups[pin] = graph
        graphs.add(graph)
    # Missing keys must not match an empty value in a receipt.
    actual = archives.get(key)
    if not isinstance(actual, str) or actual not in groups:
        raise ValueError('Unregistered GPU archive')
    expected = {**base['libraries'], key: actual}
    if any(n not in archives or archives[n] != h for n, h in expected.items()):
        raise ValueError('Unregistered provider set')
    return dict(base, libraries=expected, providers=groups[actual])


def payload_profile(report):
    # The signed plugin may be shared by several different display builds.
    # Select on the archive which was actually force-loaded as well.
    try:
        archive = report['native_link']['archives']['libNativeLegacyDisplay.late.a']
        plugin = report['graphics']['pair']['plugin_sha256']
        return load_graphics(BY_PAYLOAD[archive,plugin])
    except KeyError as exc:
        raise ValueError('Unknown D94AP payload or display archive') from exc


GOP_PINS={**PINS,'drivers/NativeMetal':GOP31['METAL']}
ORIGINAL = {
    'adapters.json': 'e1765847546be1f5563b8b9d3177b93f438faaf3b0b4801d78471c25e76cf399',
    'adapters.native': 'a0a994d446febc0ad16f80f4f3f2f1aed9c370dd1404554b40bf636f549527df',
    'adapters.macho': '162fd269360bd679c401b41deffcc2d18b9bf1a1d7a053c7ceebe42066980ea9',
    'compile.json': '40dd1a5e41f4f0cf81ffe91e62e0ffe93b3ba909efd975ffc6d3a1c83ad160de',
    'seed.json': '38fadfe91816e9e72e1d13316032e30875719ec46cde645b8750b9676a57110d',
    'adapters.map.json': '413e0027dc8108fc5fc244ad53139ee9691cf9959f66b71f66d63ae02ed52b30',
}
STORAGE = '4e3da1956ab7d7b0cf30fbc58a746aa7023be908f904720b3ccc0f45627fa697'
WIFI = '31062795753a3ecbdcb5ea69fd3c7234ca1f1784cffbeae071328be4cb6d1884'
OBJ = Path('build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837')


def need(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def rev(path, name='HEAD'):
    return subprocess.check_output(['git', '-C', path, 'rev-parse', name], text=True).strip()


def verify_core(core):
    current=rev(core)
    need(current in {CORE,GOP31['CORE']}, 'Unexpected mainline checkout')
    pins = tomllib.loads((BOARD/'unixnu.lock').read_text())['source']
    for key, commit in (GOP_PINS if current==GOP31['CORE'] else PINS).items():
        need(rev(core, 'HEAD:' + key) == rev(core/key) == commit and
             pins[Path(key).name]['commit'] == GOP_PINS[key], 'Wrong component version ' + key)


def client_inputs(native, metal_core):
    # Legacy replay has no signed overlay. A new pair requires its own
    # revision proof and the exact archive selected by the native linker.
    stamp = native.parent/'native.json'
    info = read(stamp) if stamp.is_file() else {}
    location = info.get('peripherals', {}).get('joint')
    if not location:
        need(metal_core is None, 'Missing link receipt for selected client')
        return {}
    root = Path(location)
    j = read(root/'joint.json')
    if 'main25' not in j:
        need(metal_core is None and j['pair_sha256'] != METAL_PAIR,
             'Legacy link cannot select a newer plugin')
        return {}
    need(metal_core is not None and rev(metal_core)==METAL_CORE,
         'Explicit paired user checkout required')
    for key,pin in ACTIVE_PINS.items():
        need(rev(metal_core, 'HEAD:'+key)==pin, 'Unexpected user checkout pin '+key)
    metal=metal_core/'drivers/NativeMetal'
    unit=metal/'objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm'
    need(rev(metal)==METAL_COMMIT and
         sha(unit)=='d79b210c854b43606db4147be80ecae4d1d6e58f323b903f170ecc6c744eee61',
         'Unexpected NativeMetal source')
    receipt=read(root/'pair.json')
    need(info['native']==sha(native) and
         info['archives'][str(root/'libNX769JGpu.a')]==j['gpu_sha256']==sha(root/'libNX769JGpu.a') and
         sha(root/'pair.json')==j['pair_sha256']==METAL_PAIR and
         j['plugin_sha256']==receipt['plugin_sha256']==METAL_PLUGIN and
         receipt['core_revision']==METAL_CORE and receipt['nativemetal_revision']==METAL_COMMIT and
         receipt['adreno740_revision']==PINS['drivers/Adreno740'] and
         receipt['kernel_abi_sha256']==j['kernel_abi_sha256'],'Missing paired GPU evidence')
    return dict(components=ACTIVE_PINS, kernel_components=PINS, client_core=METAL_CORE,
                client_pair=METAL_PAIR, client_joint=sha(root/'joint.json'))


def verify_baseline(tree, history):
    root = history/'kernel'
    for name, expected in ORIGINAL.items():
        need(sha(root/name) == expected, 'Wrong R136 input ' + name)
    native = read(root/'compile.json')
    old = read(root/'adapters.json')
    closure = old['closure']
    need(native['native'] == old['inputs']['native_sha256'] == ORIGINAL['adapters.native'] and
         old['format'] == 'MH_FILESET' and old['candidate_written'] and not old['allow_missing'] and
         not old['missing'] and not old['stubbed'] and len(set(closure)) == len(closure) == 55 and
         old['candidate_sha256'] == ORIGINAL['adapters.macho'] and len(native['compiled']) == 181,
         'R136 strict receipt mismatch')
    need(native['wifi_archive'] == sha(history.parent/'r93-rail/wifi/libNX769JWifi.a') == WIFI and
         sha(history/'libShengUfs.a') == sha(tree/'build/sheng-ufs/libShengUfs.a') == STORAGE,
         'R136 UFS or radio lineage mismatch')
    need(sha(tree/OBJ/'link.filelist') == 'bbb7dcd5788f6cd21889f5d8bed7ab9b6220f14a344c2ac7d85ac5e58b54d96f',
         'Wrong base XNU link list')
    cfg = tomllib.loads((BOARD/'os-profiles'/PROFILE/'profile.toml').read_text())['kernel']['prelink']
    need(sha(Path(old['kernelcache'])) == old['inputs']['kernelcache_sha256'] == cfg['kernelcache_sha256']
         and sha(tree/cfg['extra_args'][1]) == old['reference_sha256'], 'D94AP or reference changed')
    return old, cfg


def emit(core, tree, history, native, out, metal_core=None):
    verify_core(core)
    if rev(core)==GOP31['CORE']:
        link=read(native.parent/'native.json')
        refs=link['peripherals']['upstream_gop']
        scan=Path(refs['display'])/'official.json'
        owner=display_profile(sha(scan),refs['pair'])
        need(sha(native)==link['native'] and not metal_core and refs['pair']==owner['PAIR'] and
             refs['plugin']==owner['PLUGIN'] and sha(Path(refs['apps'])/'source.json')==owner['APP'] and
             refs['core']==GOP31['CORE'] and refs['client']==GOP31['METAL'],
             'Native link and official user stack must match')
        client=dict(core=GOP31['CORE'],components=GOP_PINS,client_core=GOP31['CORE'],
                    client_pair=owner['PAIR'],upstream_gop=refs)
    else:
        client=client_inputs(native,metal_core)
    old, cfg = verify_baseline(tree, history)
    need(not out.exists() and not any(out.is_relative_to(p) for p in (history, tree, core, BOARD)),
         'Use a fresh private output')
    out.mkdir(parents=True)
    dest = out/'kernel.macho'
    mapper = runpy.run_path(str(BOARD/cfg['tool']))
    with tempfile.TemporaryDirectory(dir=out) as scratch:
        root = Path(scratch)
        (root/'build').mkdir()
        (root/'kits').symlink_to(core/'kits')
        (root/'patches').symlink_to(BOARD/'patches')
        roots = list(dict.fromkeys([*cfg['roots'], 'com.apple.iokit.IOUSBHostFamily']))
        args = ['--kernel', str(native), '--prelinked', old['kernelcache'], '--output', str(dest),
                '--slide=' + cfg['slide'], '--early-security-init', cfg['early_security_init'],
                '--fileset-reference', str(tree/cfg['extra_args'][1]),
                '--seed-map', str(history/'kernel/seed.json')]
        for resource in roots:
            args += ['--root', resource]
        need(mapper['run'](root, args, board_hid=True) == 0, 'Strict prelink failed')
    report = read(out/'kernel.json')
    need(report['format'] == 'MH_FILESET' and report['inputs']['native_sha256'] == sha(native) and
         report['candidate_sha256'] == sha(dest) and report['candidate_written'] and
         report['collection_slide'] == '0x0' and report['early_security_init'] == old['early_security_init']
         and sorted(report['closure']) == sorted(old['closure']) and not report['missing'] and
         not report['stubbed'] and not report['allow_missing'], 'Incomplete R136 closure or output')
    identity = dict(core=CORE, components=PINS, original=ORIGINAL, native=sha(native), output=sha(dest),
                    hardware_tested=False, replay_only=sha(native) == ORIGINAL['adapters.native'])
    identity.update(client)
    (out/'lineage.json').write_text(json.dumps(identity, indent=2)+'\n')
    print('D94AP strict fileset', sha(dest), dest.stat().st_size)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('core','tree','history','native','out'):
        parser.add_argument('--'+field, type=Path, required=True)
    parser.add_argument('--metal-core',type=Path,help='Paired checkout for the signed 46e522aa user stack')
    emit(**{key:path.resolve() for key,path in vars(parser.parse_args()).items() if path is not None})
