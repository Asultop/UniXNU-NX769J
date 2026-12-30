#!/usr/bin/env python3
"""Exercise the menu and DarwinBoot extracted from an NX769J 24A446 boot image."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import struct
import subprocess
import tempfile
import time
import tomllib
import zlib

import nx769j_bds as bds

HERE = Path(__file__).resolve().parent
FIXTURE = 'b29e5892488cc0924bcdcd8a7e65d6e29f9d850edc4fa3303c66b02b2c3f998e'
KERNEL = '/EFI/UniXNU/Payloads/kernel.macho'
# R86 through R91 retain the signed native bundle and the extra Namer plist.
NATIVE_ADDON = '4b735670a6acda92bcd454cf67281e56a6b2fc5180a5af39f671aa65bb7833e9'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_generation(kernel, header, signed, tokens):
    """Match the validated FAT pair to the inventory compiled into kern_exec."""
    versioned = b'#define NX_PAIR_VERSIONED 1' in header
    require(versioned == ('nx-j=1' in tokens), 'Signed pair and joint boot option disagree')
    if not versioned:
        return
    require({'nx-writer=1', 'nx-ub=1', 'nx-irq=1', 'nx-dpu=2'} <= set(tokens),
            'Missing joint display or IRQ option')
    record = signed['receipt']
    directory = '/private/var/ngpu/p-' + record['plugin_sha256'][:24]
    require(directory.encode() + b'\0' in kernel, 'Wrong generation directory in fileset')
    for field in ('gpuaddon_sha256', 'plugin_sha256', 'vktest_sha256', 'plugin_cdhash', 'vktest_cdhash'):
        require(bytes.fromhex(record[field]) in kernel, 'Fileset lacks the paired ' + field)


def prepare(image, fat, fixture, report, diagnostic, kit):
    from pyfatfs.PyFatFS import PyFatFS
    ffs = runpy.run_path(str(HERE / 'extract-uefi-drivers.py'))
    with image.open('rb') as stream:
        header = stream.read(4096)
        length = struct.unpack_from('<I', header, 8)[0]
        raw = zlib.decompress(stream.read(length), 31)
    end = 0x2b21000 + (128 << 20)
    require(len(raw) == end, 'wrong bundle size')
    recovery = True
    # The board's pinned 192-byte BootShim precedes the 3 MiB FD.
    start = 0x2820000 + 192
    fd = raw[start:start + 0x300000]
    drivers = {f['name']: f['payload'] for f in ffs['flatten'](ffs['collect'](fd))}
    require(b'action: nx769j-edl smccc-v1' in drivers['UniXNU'], 'missing recovery action')
    prelink = hashlib.sha256(drivers['UniXNU']).hexdigest() == bds.MENU_SHA
    if prelink:
        require(not diagnostic and b'06 CHECK MH_FILESET' in drivers['DarwinBoot'] and
                b'18 DARWINENTER' in drivers['DarwinBoot'], 'Missing full-screen DarwinBoot handoff')
    builder = runpy.run_path(str(HERE / 'build-power-on-image.py'))
    builder['check_recovery_protocols'](drivers['UniXNU'], drivers['Nx769jPowerOnFatDxe'])
    test = fixture.read_bytes()
    require(hashlib.sha256(test).hexdigest() == FIXTURE, 'unexpected FAT/Android test driver')
    fat.write_bytes(raw[0x2b21000:end])
    del raw
    menu = '/EFI/UniXNU/unixnu.toml'
    mpss = 'NX769J MPSS record vacant bytes=32'.encode('utf-16le') in drivers['DarwinBoot']
    with PyFatFS(str(fat)) as vol:
        import nx769j_adsp_ram as adsp_ram
        import nx769j_wifi_payload as wifi
        with vol.openbin(KERNEL) as fp:
            sparse = fp.read(8) == b'DBRDISK1'
        require(sparse == (wifi.MARKER in drivers['DarwinBoot']), 'Sparse loader mismatch')
        posters = False
        if sparse:
            kernel = wifi.expand(vol.readbytes(KERNEL))
            pin = hashlib.sha256(kernel).digest()
            if prelink:
                require(struct.unpack_from('<I',kernel,12)[0] == 12 and
                        drivers['DarwinBoot'].count(pin) == 1, 'Expected the paired MH_FILESET')
            require(pin.hex() == report['payload_kernel_sha256'] and pin in drivers['DarwinBoot'],
                    'Wrong expanded kernel or loader digest')
            addon = vol.readbytes(KERNEL + '.gpuaddon')
            if prelink and b'NX769J PRELINK STOP NST1 10180\0' in kernel:
                # Validate the files actually extracted from the candidate.
                # The paired recipe checks both CodeDirectories, every page,
                # the signed source marker, trust cache and client allowlist.
                import nx769j_prelink_apps as apps
                import nx769j_metal_pair as pair
                if b'NX769J GOP31 active=1' in kernel:
                    import nx769j_prelink_revival as lineage
                    official=lineage.payload_profile(report)
                    reader=b'_houji_dpu10_preview_check\0' in kernel
                    completed=b'_nx769j_preview_sent\0' in kernel
                    require(not completed or reader,'Unpaired preview sender')
                    prefix=b'NX769J A750 prefix valid=' in kernel
                    require(prefix==(b'NX769J DBV first_absolute=1' in kernel) and
                            prefix==(b'_native_adreno_display_unlock_pending\0' in kernel) and
                            (not prefix or completed),'Mixed retirement or display generation')
                    nits=b'NX769J DBV D94 nits=1 mirror=1' in kernel
                    require(not nits or prefix,'Unpaired panel contract')
                    current=report['graphics']['pair']['plugin_sha256']
                    panel=b'NX769J DBV controller=PanelBacklight' in kernel
                    cpu_worker=official.get('UPSTREAM_WORKER',False)
                    require(not panel or (nits and
                            (b'NX769J A750 civac valid=' in kernel) != cpu_worker and
                            current==official['PLUGIN']), 'Unpaired panel and GPU owner')
                    fence=b'NX769J SVCSTAT id=' in kernel
                    require(not fence or panel, 'Unpaired service observation')
                    bounded=b'NX769J GOP admission retries spent, head retained' in kernel
                    require(bounded==(b'HOUJI-DPU10 ack pipe=' in kernel) and (not bounded or fence),
                            'Mixed display failure handling')
                    producer=b'HOUJI-DPU10 writer fc=' in kernel
                    require(all((token in kernel)==producer for token in
                                (b'HOUJI-DPU10 writer fc=',b'HOUJI-DPU10 cdp boot=',b'NX769J DSI0 incomplete ack_sent=')),
                            'Mixed producer preflight and panel retirement')
                    handoff=b'DisplayBrightnessSliderPosition' in kernel
                    require(not handoff or bounded, 'Missing scanout admission owner')
                    replace=b'HOUJI-DPU10 replace old=' in kernel
                    require(replace==(b'_nx769j_backlight_poll\0' in kernel) and (not replace or handoff),
                            'Mixed DSI0 and VIG recovery objects')
                    recurrence=b'HOUJI-DPU10 recurrence fc=' in kernel
                    require(not recurrence or replace,'Unpaired VIG1 decoder handling')
                    require(not producer or recurrence,'Incomplete producer stack')
                    latest=b'NX769J DBV range echo=' in kernel
                    require(not latest or producer,'Unexpected panel replacement')
                    drain=b'NX769J DBV slider valid=' in kernel
                    require(drain==(b'HOUJI-DPU10 handoff fc=' in kernel) and (not drain or latest),
                            'Unpaired DPU handoff and display drain')
                    require(not producer or handoff,'Missing signed handoff')
                    if cpu_worker:
                        linked=report['native_link']
                        verified=lineage.linked_group(official,linked['archives'])
                        require(drain and not (b'NX769J A750 civac valid=' in kernel) and
                                linked.get('providers')==verified['providers'] and
                                linked.get('wireless')==verified['wireless'] and
                                all(linked['archives'].get(k)==h for k,h in verified['libraries'].items()),
                                'Incomplete direct scanout, radio or audio provider')
                    require((b'nx769j-a2d-mini\0' in kernel) != reader,'Mixed preview owners')
                    root=kit/'data/prelink-revival'/official['COMPOSITOR']/'pair'
                    reference,trust,metadata=official['pair'](root)
                    require(reference==addon and trust==vol.readbytes(KERNEL+'.trustcache') and
                            report['graphics']==metadata, 'Official plugin, trust or metadata differs')
                    entries=official['api']('upstream_client/pair.py')['decode_addon'](addon)
                    clients=entries['addons/NativeAdrenoMetal.clients'][1].splitlines()
                    policy=official['api']('sdr_boot/build.py')
                    policy['PROFILE']['verify'](report['kernel_args'])
                    official['check_consumers'](
                        kernel,entries['addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal'][1])
                    for field in ('gpuaddon_sha256','plugin_sha256','vktest_sha256','plugin_cdhash','vktest_cdhash'):
                        require(kernel.count(bytes.fromhex(metadata['pair'][field]))==1,'Wrong upstream '+field)
                else:
                    with tempfile.TemporaryDirectory(dir=fat.parent) as tmp:
                        root = Path(tmp)
                        tokens = report['kernel_args'].split()
                        if 'nx-j=1' in tokens:
                            # Both signed generations use the same key order. The exact
                            # receipt digest in metal_inputs selects the allowed pair.
                            original=json.loads((HERE/'data/nx769j-mainline-pair.json').read_bytes())
                            record=report['graphics']['pair']
                            require(set(record)==set(original), 'Changed pair metadata fields')
                            receipt=(json.dumps({name:record[name] for name in original},indent=2)+'\n').encode()
                        else:
                            receipt=(HERE/'data/nx769j-mainline-pair.json').read_bytes().replace(b'\r\n', b'\n')
                        (root/'pair.json').write_bytes(receipt)
                        (root/'gpuaddon').write_bytes(addon)
                        (root/'trustcache').write_bytes(vol.readbytes(KERNEL+'.trustcache'))
                        inventory, signed = apps.metal_inputs(root)
                        verify_generation(kernel, inventory, signed, tokens)
                    clients = pair.decode_addon(addon)['addons/NativeAdrenoMetal.clients'][1].splitlines()
                posters = all(name in clients for name in wifi.POSTERS)
                require(b'nx769j-clock' in drivers['DarwinBoot'] and
                        b'NX769J EDL QUIESCED ' in drivers['DarwinBoot'] and
                        b'NX769J FAN observer cutoff=1' in drivers['DarwinBoot'],
                        'Missing RTC, orderly shutdown or supervised cooling')
            elif hashlib.sha256(addon).hexdigest() == NATIVE_ADDON:
                native = runpy.run_path(str(HERE / 'build-nx769j-native-image.py'))
                files = native['entries'](addon)
                require(len(files) == 17 and 'nx769j-namer-24A446/Info.plist' in files,
                        'Wrong native addon layout')
                for name, size in wifi.SIZES.items():
                    mode, blob = files[wifi.PREFIX + name]
                    require(mode == 0o644 and len(blob) == size and
                            hashlib.sha256(blob).hexdigest() == wifi.PINS[name], 'Wrong ' + name)
                clients = files['addons/NativeAdrenoMetal.clients'][1].splitlines()
                posters = all(name in clients for name in wifi.POSTERS)
            else:
                posters = wifi.verify_addon(addon)
            require(bool(builder['mpss_record_tag'](kernel, drivers['DarwinBoot'])) == mpss,
                    'Mismatched MPSS record loader')
            require((b'NX9RAIL1' in kernel) ==
                    ('NX769J rail report vacant bytes=736'.encode('utf-16le') in drivers['DarwinBoot']),
                    'Mismatched rail report loader')
            del kernel
        if vol.exists(adsp_ram.DEST):
            adsp_ram.verify(vol.readbytes(adsp_ram.DEST))
            require('NX769J ADSP RAM verified'.encode('utf-16le') in drivers['DarwinBoot'],
                    'unpaired RAM media loader')
        if vol.exists(adsp_ram.PROVIDERS):
            require(vol.exists(adsp_ram.DEST), 'provider archive without ADSP firmware')
            adsp_ram.verify_providers(vol.readbytes(adsp_ram.PROVIDERS), drivers, fd)
        config = vol.readbytes(menu)
        spec = tomllib.loads(config.decode())
        default = 'edl' if diagnostic else 'xnu'
        require(spec['boot']['default'] == default and spec['boot']['timeout'] == 8, 'wrong default')
        entries = spec['entry']
        extra = ['fastboot', 'shutdown'] if prelink else []
        require([e['id'] for e in entries] == ['xnu', 'android', 'twrp', 'edl'] + extra and
                [e['action'] for e in entries[1:]] == ['boot-android', 'boot-recovery', 'edl'] + extra,
                'wrong actions')
        if prelink:
            recipe = runpy.run_path(str(HERE/'build-nx769j-prelink-uefi.py'))
            require(sparse and config == recipe['configuration'](report['kernel_args']),
                    'Unexpected fileset menu or arguments')
        if recovery:
            require(entries[2]['title'] == 'TWRP (Recovery)', 'wrong TWRP label')
        require(entries[0]['args'] == report['kernel_args'], 'XNU arguments changed')
        vol.makedirs('/EFI/BOOT', recreate=True)
        vol.writebytes('/EFI/BOOT/BOOTAA64.EFI', drivers['UniXNU'])
        for name, binary in [('Test', test), ('DarwinBoot', drivers['DarwinBoot'])]:
            vol.writebytes('/EFI/UniXNU/Payloads/' + name + '.efi', binary)
            config += f'\n[[driver]]\npath="Payloads/{name}.efi"\n'.encode()
        vol.remove(menu)
        vol.writebytes(menu, config)
    rails = 'NX769J rail report vacant bytes=736'.encode('utf-16le') in drivers['DarwinBoot']
    return {name: hashlib.sha256(drivers[name]).hexdigest()
            for name in ('DarwinBoot', 'UniXNU', 'Nx769jPowerOnFatDxe')}, recovery, posters, rails, mpss


def exercise(args, fat, work, mode, command):
    from pyfatfs.PyFatFS import PyFatFS
    import nx769j_adsp_ram as adsp_ram
    with PyFatFS(str(fat), read_only=True) as volume:
        check_ram = volume.exists(adsp_ram.DEST)
        providers = volume.exists(adsp_ram.PROVIDERS)
        with volume.openbin(KERNEL) as fp:
            sparse = fp.read(8) == b'DBRDISK1'
    log = args.out / (mode + '.log')
    err = log.with_suffix('.stderr')
    cmd = command(fat, args.qemu, work / (mode + '.vars'))
    if mode.startswith('xnu'):
        cmd[cmd.index('-m') + 1] = f'{max(8, args.gib + 3)}G'
    cmd += ['-display', 'none', '-serial', f'file:{log}', '-monitor', 'stdio',
            '-semihosting-config', 'enable=on,target=native']
    count = 6 if args.prelink else 4 if args.recovery else 3
    edl_index = 3 if args.recovery else 2
    start = (f"menu: shown {count} entries, default " +
             (f"{edl_index} 'edl'" if args.edl_menu_test else "0 'xnu'")).encode()
    keys = []
    if mode == 'android':
        keys = [(start, 'up' if args.edl_menu_test else 'down'), (b'menu: focus android', 'ret')]
        if args.edl_menu_test and args.recovery:
            keys.insert(1, (b'menu: focus twrp', 'up'))
    if mode == 'twrp':
        keys = [(start, 'down'), (b'menu: focus android', 'down'), (b'menu: focus twrp', 'ret')]
    if mode == 'edl':
        # The six-entry menu wraps from XNU to shutdown and Fastboot.
        # Exercise focus only on these two reset actions in the emulator.
        keys = [(start, 'up')]
        if args.prelink:
            keys += [(b'menu: focus shutdown', 'up'), (b'menu: focus fastboot', 'up')]
        keys.append((b'menu: focus edl', 'ret'))
    with err.open('wb') as sink, subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                                stderr=sink) as vm:
        try:
            end = time.monotonic() + 90
            while time.monotonic() < end:
                data = log.read_bytes() if log.exists() else b''
                if not mode.startswith('xnu'):
                    require(b'NX769J ADSP ' not in data, 'ADSP media accessed outside the XNU route')
                    require(b'NX769J sparse kernel' not in data, 'Kernel loaded outside the XNU route')
                    require(b'NX769J MPSS record' not in data, 'MPSS report used outside the XNU route')
                require(b'NX769J ADSP FULL_ADSP' not in data and b'NX769J ADSP start ' not in data,
                        'Vendor execution attempted on the emulator')
                require(b'NX769J rail cache result=' not in data, 'Physical rail cache inspected on emulator')
                if keys and keys[0][0] in data:
                    vm.stdin.write(f'sendkey {keys.pop(0)[1]}\n'.encode())
                    vm.stdin.flush()
                ready = start in data and b'PASS NX769J FAT 128 MiB read-only LBA 262143' in data
                if ready and not keys:
                    if mode in ('xnu-reject', 'xnu-providers-reject', 'xnu-kernel-reject'):
                        require(b'NX769J ADSP RAM verified' not in data and
                                b'inputs validated; exiting boot services' not in data,
                                'Corrupt ADSP archive reached the handoff')
                        # UniXNU changes the default to the configured fallback
                        # after an XNU error. Stop at the redisplayed menu.
                        label = b'providers' if mode == 'xnu-providers-reject' else b'RAM'
                        rejection = b'NX769J ADSP ' + label + b' rejected Security Violation'
                        if mode == 'xnu-kernel-reject':
                            rejection = b'NX769J sparse kernel rejected Security Violation'
                            require(b'NX769J sparse kernel verified' not in data, 'Corrupt kernel accepted')
                        if rejection in data:
                            after = data.split(rejection, 1)[1]
                            refused = b'menu: entry 0 returned Security Violation'
                            if refused in after and f'menu: shown {count} entries,'.encode() in after.split(refused, 1)[1]:
                                return
                    if mode == 'android' and vm.poll() is not None:
                        require(b'PASS restored header' in err.read_bytes() and
                                b'action: boot-android: Success' in data, 'Android handoff failed')
                        return
                    edl = (b'action: nx769j-edl smccc-v1' in data and
                           f'menu: entry {edl_index} returned Unsupported'.encode() in data)
                    if mode == 'twrp' and b'menu: entry 2 returned Not Found' in data:
                        # The stock QEMU fixture provides neither recovery protocol.
                        events = [start, b'menu: focus twrp', b'menu: enter, booting 2',
                                  b"boot: entry 'twrp' (TWRP (Recovery))",
                                  b'action: boot-recovery: ramdisk Not Found',
                                  b'action: boot-recovery: request Not Found',
                                  b'action: boot-recovery: Not Found', b'menu: entry 2 returned Not Found']
                        positions = [data.find(event) for event in events]
                        require(min(positions) >= 0 and positions == sorted(positions),
                                'TWRP must run only after explicit selection, ramdisk before request')
                        require(b'action: boot-android:' not in data, 'unexpected Android dispatch')
                        require(b'NX769J: booting TWRP from ABL recovery ramdisk' not in data,
                                'TWRP started before the menu')
                        if start in data[positions[-1]:]:
                            return
                    if mode == 'edl' and edl:
                        if args.prelink:
                            visits = [data.find(b'menu: focus ' + x) for x in (b'shutdown', b'fastboot', b'edl')]
                            require(0 <= visits[0] < visits[1] < visits[2] and
                                    b'menu: enter, booting 3' in data, 'Unexpected six-entry traversal')
                        return
                    if mode == 'xnu' and b'inputs validated; exiting boot services' in data:
                        if args.mpss:
                            require(data.count(b'NX769J MPSS record vacant bytes=32') == 1,
                                    'Missing or ineligible MPSS record')
                        if args.rails:
                            require(data.count(b'NX769J rail report vacant bytes=736') == 1,
                                    'Missing or ineligible rail report')
                        if sparse:
                            require(data.count(b'NX769J sparse kernel verified bytes=') == 1,
                                    'Missing verified kernel expansion')
                        if check_ram:
                            require(data.count(b'NX769J ADSP RAM verified files=60 released=1 submitted=0') == 1,
                                    'DarwinBoot did not verify and disconnect the RAM disk')
                        if providers:
                            require(data.count(b'NX769J ADSP providers verified count=18 started=0') == 1,
                                    'Provider package did not pass inert EFI validation')
                            require(data.count(b'NX769J ADSP mailbox vacant bytes=392') == 1,
                                    'Missing or ineligible kernel mailbox')
                        if args.edl_menu_test:
                            require(edl, 'missing diagnostic EDL dispatch or A72 guard')
                        match = re.search(rb'ARM64 va=\S+ pa=\S+ args=(0x[0-9a-fA-F]+)', data)
                        require(match and f'owned=0x{args.gib << 30:x}'.encode() in data.lower(), 'wrong memory handoff')
                        dump = work / 'args.bin'
                        vm.stdin.write(f'stop\npmemsave {match[1].decode()} 4096 "{dump.as_posix()}"\n'.encode())
                        vm.stdin.flush()
                        for _ in range(80):
                            if dump.exists() and dump.stat().st_size == 4096:
                                break
                            time.sleep(.05)
                        page = dump.read_bytes()
                        expected = json.loads(args.report.read_bytes())['kernel_args'].encode()
                        require(len(page) == 4096 and page.count(expected) == 1 and
                                page.split(expected)[1].startswith((b' nx769j-fw=', bytes(1))), 'boot_args truncated')
                        return
                if vm.poll() is not None:
                    break
                time.sleep(.12)
            raise RuntimeError(f'{mode}: {data[-600:]!r}, {err.read_bytes()[-150:]!r}')
        finally:
            if vm.poll() is None:
                vm.terminate()
                vm.wait(timeout=10)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('boot', 'report', 'fixture', 'qemu', 'out', 'kit'):
        cli.add_argument('--' + name, type=Path, required=True)
    cli.add_argument('--edl-menu-test', action='store_true')
    cli.add_argument('--require-posters', action='store_true', help='require the exact Metal poster client list')
    cli.add_argument('--gib', type=int, default=2)
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    before = hashlib.sha256(args.boot.read_bytes()).hexdigest()
    command = runpy.run_path(str(HERE / 'verify-menu64-payload.py'))['vm_command']
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        work = Path(tmp).resolve()
        fat = work / 'test.fat'
        pins, args.recovery, posters, args.rails, args.mpss = prepare(
            args.boot, fat, args.fixture, json.loads(args.report.read_bytes()), args.edl_menu_test, args.kit)
        args.prelink = pins['UniXNU'] == bds.MENU_SHA
        require(posters or not args.require_posters, 'Missing Metal poster clients')
        for mode in (['android', 'xnu'] if args.edl_menu_test else ['android'] + (['twrp'] if args.recovery else []) + ['edl', 'xnu']):
            exercise(args, fat, work, mode, command)
            print('PASS QEMU', mode, flush=True)
        # Corrupt one byte in the disposable emulator copy after the positive
        # routes. Force DarwinBoot itself to reject the archive before mounting.
        from pyfatfs.PyFatFS import PyFatFS
        import nx769j_adsp_ram as adsp_ram
        with PyFatFS(str(fat), read_only=True) as volume:
            ram = volume.exists(adsp_ram.DEST)
            providers = volume.exists(adsp_ram.PROVIDERS)
            with volume.openbin(KERNEL) as fp:
                sparse = fp.read(8) == b'DBRDISK1'
        for present, path, mode in ((ram, adsp_ram.DEST, 'xnu-reject'),
                                    (providers, adsp_ram.PROVIDERS, 'xnu-providers-reject'),
                                    (sparse, KERNEL, 'xnu-kernel-reject')):
            if not present:
                continue
            with PyFatFS(str(fat)) as volume:
                with volume.openbin(path, 'r+') as blob:
                    # Damage extent content rather than the sparse header.
                    position = volume.getsize(path) - 1 if path == KERNEL else 13
                    blob.seek(position)
                    value = blob.read(1)[0]
                    blob.seek(position)
                    blob.write(bytes([value ^ 1]))
            exercise(args, fat, work, mode, command)
            print('PASS QEMU', mode, flush=True)
            with PyFatFS(str(fat)) as volume:
                with volume.openbin(path, 'r+') as blob:
                    blob.seek(position)
                    blob.write(bytes([value]))
    require(before == hashlib.sha256(args.boot.read_bytes()).hexdigest(), 'image changed during QEMU')
    (args.out / 'verified.json').write_text(json.dumps(dict(boot_sha256=before, drivers=pins,
        edl_default=args.edl_menu_test, gib=args.gib, fixture=FIXTURE, recovery=args.recovery,
        sparse_kernel=sparse, metal_posters=posters, rail_report=args.rails,
        mpss_record=args.mpss, prelink_menu=args.prelink, menu_entries=6 if args.prelink else 4,
        adsp_ram_sha256=adsp_ram.PACKED_SHA if ram else None,
        providers_sha256=adsp_ram.PROVIDER_SHA if providers else None), indent=2))


if __name__ == '__main__':
    main()
