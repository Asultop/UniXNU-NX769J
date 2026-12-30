#!/usr/bin/env python3
"""Offline normal-boot format tests. No handset, IPSW or real firmware required."""
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
import struct
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent


def load(script):
    spec = importlib.util.spec_from_file_location(script, HERE / (script + '.py'))
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, 'path', [str(HERE), *sys.path]):
        spec.loader.exec_module(module)
    return module


boot = load('build-power-on-image')
flash = load('nx769j-flash-boot')
profile = tomllib.loads((HERE.parent / 'os-profiles' / boot.PROFILE / 'profile.toml').read_text(encoding='utf-8'))
payload = tomllib.loads((HERE.parent / 'board.toml').read_text(encoding='utf-8'))['payload']


class CapacityTests(unittest.TestCase):
    def test_direct_data_requires_a_single_board_window(self):
        image = (b'NX769J OwnerData UFS first=120856320 blocks=1048576 fua=1\0'
                 b'NX769J UFS Data started bytes=\0'
                 b'NX769J OwnerData first durable write')
        args = ['native-ufs-root=1', 'data-persist=0', 'sheng-data-persist=0', 'nx-data=1']
        boot.check_desktop_services(image, args)
        for bad in (args[1:], args + ['nx-data=1'], args + ['data-persist=2'], args[:-1] + ['nx-data=2']):
            with self.assertRaises(ValueError):
                boot.check_desktop_services(image, bad)
        with self.assertRaises(ValueError):
            boot.check_desktop_services(image.replace(b'120856320', b'120856321'), args)
        with self.assertRaises(ValueError):
            boot.check_desktop_services(image.replace(b'UFS Data started', b'RAM Data started'), args)

    def test_combined_desktop_services(self):
        args = [a for a in payload['kernel_args'] if not a.startswith('nx-data=')] + ['nx769j-static=1']
        image = (b'NX769J IOKit static drivers root_busy=\0NX769J media pass=\0nx769j-power-ro\0'
                 b'NX769J QBG n=\0NX769J SCPQ routes\0NX769J SCPQ n=\0'
                 b'NX769J SCPQ input n=\0NX769J SCPQ usbin n=')
        boot.check_desktop_services(image, args)
        for bad in (args + ['nx769j-static=1'], args + ['nx769j-qbg-ro=1'],
                    [a for a in args if a != 'nx769j-keys=1'], args + ['nx769j-power-ro=0']):
            with self.assertRaises(ValueError):
                boot.check_desktop_services(image, bad)
        for marker in image.split(b'\0'):
            with self.assertRaises(ValueError):
                boot.check_desktop_services(image.replace(marker, b''), args)

    def test_payload_and_darwinboot_argument_budgets(self):
        arguments = ' '.join(payload['kernel_args']).encode('ascii')
        self.assertLessEqual(len(arguments), 1000)
        self.assertLessEqual(len(arguments + b' nx769j-fw=0x11\0'), 1024)

    def test_bcl_requires_both_enabled_stock_peripherals(self):
        bus = '/soc/qcom,spmi@c42d000'
        nodes = {bus: {}}
        for name, sid in (('qcom,pm8550@1', 1), ('qcom,pm8550b@7', 7)):
            path = bus + '/' + name
            nodes[path] = {'reg': struct.pack('>II', sid, 0)}
            nodes[path + '/bcl@4700'] = {'compatible': b'qcom,bcl-v5\0', 'reg': struct.pack('>II', 0x4700, 0x100)}
        with patch.object(boot.fdt, 'walk', return_value=nodes):
            boot.check_bcl_handoff(b'')
            for node, field, bad in ((path, 'reg', struct.pack('>II', 1, 0)), (bus, 'status', b'disabled\0'),
                                     (path + '/bcl@4700', 'compatible', b'qcom,bcl-v4\0')):
                with patch.dict(nodes[node], {field: bad}), self.assertRaisesRegex(ValueError, 'BCL'):
                    boot.check_bcl_handoff(b'')

            for node in (key for key in nodes if key.endswith('/bcl@4700')):
                for prop in ('qcom,ibat-use-qg-adc-5a', 'qcom,ibat-ccm-hw-support', 'nvmem-cell-names'):
                    with patch.dict(nodes[node], {prop: b''}), self.assertRaisesRegex(ValueError, 'current scale'):
                        boot.check_bcl_handoff(b'')

    def test_gmu_route_tracks_the_provider_and_rejects_a_shared_stream(self):
        def cells(*values):
            return struct.pack('>' + 'I' * len(values), *values)
        smmu = {'reg': cells(0x3da0000, 0x40000), 'phandle': cells(678), '#iommu-cells': cells(2),
                'qcom,actlr': cells(0, 0x3ff, 0x32b), 'qcom,use-3-lvl-tables': b'', 'dma-coherent': b''}
        gmu = {'reg': cells(0x3d68000, 0x37000, 0xb280000, 0x10000, 0x3d40000, 0x10000),
               'iommus': cells(678, 5, 0), 'compatible': b'qcom,gen7-gmu\0',
               'qcom,gmu-freq-table': cells(260000000, 64, 625000000, 128)}
        nodes = {'/soc/clock-controller@100000': {'reg': cells(0x100000, 0x1f4200)},
                 '/soc/clock-controller@3d90000': {'reg': cells(0x3d90000, 0x9800)},
                 '/soc/kgsl-smmu@3da0000': smmu, '/soc/qcom,gmu@3d69000': gmu,
                 '/soc/qcom,kgsl-3d0@3d00000': {'qcom,chipid': cells(0x43051401)}}
        for i, name in enumerate(('user', 'lpac', 'secure')):
            nodes['/soc/qcom,kgsl-iommu@3da0000/gfx3d_' + name] = {'iommus': cells(678, i, 0)}
        with patch.object(boot.fdt, 'walk', return_value=nodes):
            boot.check_gpu_handoff(b'')
            for node, key, bad in ((gmu, 'iommus', cells(678, 1, 0)), (gmu, 'iommus', cells(678, 5, 1)),
                                   (smmu, 'phandle', cells(679)), (smmu, 'status', b'disabled\0'),
                                   (smmu, 'qcom,actlr', cells(0, 0x3ff, 0x301)), (gmu, 'reg', b'')):
                with patch.dict(node, {key: bad}), self.assertRaises(ValueError):
                    boot.check_gpu_handoff(b'')

    def test_page_rounding_and_footer(self):
        limit = 100593664
        self.assertEqual(boot.check_capacity(24447844, limit), 76140544)
        self.assertEqual(boot.check_capacity(limit - 4096, limit), 0)
        for length, cap in [(limit - 4095, limit), (0, limit), (4096, 128 << 20)]:
            with self.subTest(length=length, cap=cap), self.assertRaises(ValueError):
                boot.check_capacity(length, cap)

    def test_sector_counts_and_signature(self):
        for size in (64 << 20, 128 << 20):
            sector = bytearray(512)
            struct.pack_into('<H', sector, 11, 512)
            struct.pack_into('<I', sector, 32, size // 512)
            sector[510:] = b'\x55\xaa'
            boot.check_geometry(sector, size)
            for offset in (11, 19, 32, 510):
                bad = sector.copy()
                bad[offset] ^= 1
                with self.subTest(size=size, offset=offset), self.assertRaises(ValueError):
                    boot.check_geometry(bad, size)
            other_size = boot.LEGACY_SIZE if size == boot.LARGE_SIZE else boot.LARGE_SIZE
            with self.assertRaises(ValueError):
                boot.check_geometry(sector, other_size)
        with self.assertRaises(ValueError):
            boot.check_geometry(sector, 208 << 20)

    def test_large_volume_requires_both_new_binaries(self):
        boot.check_large_firmware(boot.FAT_TAG, boot.FAT_TAG)
        for entry, driver in ((b'', boot.FAT_TAG), (boot.FAT_TAG, b'')):
            with self.assertRaises(ValueError):
                boot.check_large_firmware(entry, driver)

    def test_recovery_is_an_explicit_action(self):
        first = dict(id='xnu', type='xnu', title=payload['title'], args=' '.join(payload['kernel_args']))
        for diagnostic, default in ((False, 'xnu'), (True, 'edl')):
            config = tomllib.loads(boot.power_menu(first, 8, edl_test=diagnostic))
            self.assertEqual(config['boot'], dict(default=default, timeout=8, fallback_timeout=8))
            self.assertEqual(config['entry'][0], first)
            self.assertEqual(config['entry'][1:], [
                dict(id='android', title='Android', type='action', action='boot-android'),
                dict(id='twrp', title='TWRP (Recovery)', type='action', action='boot-recovery'),
                dict(id='edl', title='EDL (9008)', type='action', action='edl')])

    def test_16g_sku_window_and_split_high_ram(self):
        boot.check_memory_window(payload)
        self.assertEqual((boot.HIGH_BASE, boot.HIGH_SIZE), (0x880000000, 0x380000000))
        self.assertEqual(boot.HIGH_RAM[-1][1] + boot.HIGH_RAM[-1][2] - boot.HIGH_RAM[0][1],
                         boot.option_int(payload['adt']['owned_memory_size']))
        fd = b''.join(boot.high_ram_descriptor(name, address, length)
                      for name, address, length in boot.HIGH_RAM)
        boot.check_high_ram_descriptors(fd)
        with self.assertRaisesRegex(ValueError, 'High_RAM0'):
            boot.check_high_ram_descriptors(fd + boot.high_ram_descriptor(*boot.HIGH_RAM[0]))
        with self.assertRaisesRegex(ValueError, 'obsolete'):
            boot.check_high_ram_descriptors(fd + boot.high_ram_descriptor('High_RAM', 0x8c0000000, 4 << 30))
        for name, address, length in boot.HIGH_RAM:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                boot.check_high_ram_descriptors(fd.replace(
                    boot.high_ram_descriptor(name, address, length), b''))
        for key, value in (('dram_size', '0x380000000'), ('owned_memory_size', '0xC0000000'),
                           ('owned_memory_excluded_ranges', 63), ('owned_memory_outside_ranges', 63)):
            bad = dict(payload, adt=dict(payload['adt']))
            if key == 'dram_size':
                bad[key] = value
            else:
                bad['adt'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                boot.check_memory_window(bad)

    def test_reject_unsafe_memory_arguments(self):
        args = payload['kernel_args']
        for bad in ([s for s in args if not s.startswith('vm_compression_limit=')],
                    args + ['vm_compression_limit=0'], args + ['outside-bs=1'],
                    args + ['window-auto=1'], args + ['maxmem=2048'],
                    args + ['outside-unused-pil=1']):
            with self.subTest(args=bad), self.assertRaises(ValueError):
                boot.check_memory_window(dict(payload, kernel_args=bad))

    def test_gzip_offset_and_reserved_ranges(self):
        blob = bytearray(128)
        struct.pack_into('>5I', blob, 0, boot.fdt.DTB_MAGIC, len(blob), 0, 0, 40)
        cells = {'#address-cells': b'\0\0\0\2', '#size-cells': b'\0\0\0\2'}
        high = [value for _, address, length in boot.HIGH_RAM for value in (address, length)]
        nodes = {'/': cells, '/reserved-memory': dict(cells, ranges=b''),
                 '/chosen': {'linux,initrd-start': struct.pack('>Q', 0xb7591000),
                             'linux,initrd-end': struct.pack('>Q', 0xb7ffe780)},
                 '/memory': {'reg': struct.pack('>10Q', 0xa0000000, 0x20000000, *high)}}
        end = boot.BASE + boot.GZIP_LOAD_OFFSET + boot.FAT + boot.LARGE_SIZE
        with patch.object(boot.fdt, 'walk', return_value=nodes.items()):
            boot.verify_layout(blob, end, True, boot.LARGE_SIZE)
            split = nodes['/memory']['reg']
            nodes['/memory']['reg'] = split[:-16]
            with self.assertRaisesRegex(ValueError, 'High_RAM3'):
                boot.verify_layout(blob, end, True, boot.LARGE_SIZE)
            nodes['/memory']['reg'] = split
            with self.assertRaisesRegex(ValueError, 'load bounds'):
                boot.verify_layout(blob, end - 8, True, boot.LARGE_SIZE)
            struct.pack_into('>QQ', blob, 40, end - 8, 8)
            boot.verify_layout(blob, end, True, boot.LEGACY_SIZE)
            with self.assertRaisesRegex(ValueError, 'FDT header'):
                boot.verify_layout(blob, end, True, boot.LARGE_SIZE)
            struct.pack_into('>QQ', blob, 40, 0, 0)
            nodes['/reserved-memory/test'] = {'reg': struct.pack('>4Q', 1, 8, end - 8, 8)}
            with self.assertRaisesRegex(ValueError, 'reserved-memory/test'):
                boot.verify_layout(blob, end, True, boot.LARGE_SIZE)

    def test_reject_raw_or_partial_boot_before_usb(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'test.img'
            for size in (64 << 20, 96 << 20, 128 << 20):
                with image.open('wb') as stream:
                    stream.truncate(size)
                with patch('sys.argv', ['flash', '--image', str(image), '--dry-run']), patch('builtins.print'), \
                        patch.object(flash, 'port_9008', side_effect=AssertionError('USB accessed')):
                    self.assertEqual(flash.main(), 2)
            with image.open('wb') as stream:
                stream.write(struct.pack('<8s4I16xI', b'ANDROID!', 4096, 0, 0, 1584, 4))
                stream.truncate(flash.BOOT_BYTES)
            with self.assertRaises(ValueError):
                flash.check_boot_image(image)
            with image.open('r+b') as stream:
                stream.seek(-64, 2)
                stream.write(b'AVBf')
            flash.check_boot_image(image)


def sample_kernel(kind):
    data = struct.pack('<4I16x', 0xfeedfacf, 0x100000c, 0xc0000002, kind) + b'24A446'
    return data, {'candidate_sha256': hashlib.sha256(data).hexdigest(), 'candidate_bytes': len(data)}


def node(props, *children):
    result = struct.pack('<II', len(props), len(children))
    for name, data in props.items():
        result += struct.pack('<32sI', name.encode(), len(data)) + data + bytes(-len(data) % 4)
    return result + b''.join(children)


class DiagnosticTests(unittest.TestCase):
    def test_ufs_adt_uses_armcpu_irq_and_exported_smmu(self):
        handle = struct.pack('<I', 3)
        stream = handle + struct.pack('<II', 0x60, 0)
        host = {'name': 'ufshc', 'props': {'iommus': stream}}
        smmu = {'name': 'apps-smmu', 'props': {'phandle': handle, '#iommu-cells': struct.pack('<I', 2)}}
        root = {'children': [{'name': 'arm-io', 'children': [host, smmu]}]}
        boot.check_ufs_handoff(root)
        for props in ({'interrupts': struct.pack('<4I', 0, 265, 4, 0), 'interrupt-parent': struct.pack('<I', 1)},
                      {'interrupt-parent': handle}, {'iommus': bytes(12)}, {'iommus': stream[:-4]}):
            with self.subTest(props=props), patch.dict(host['props'], props), self.assertRaises(ValueError):
                boot.check_ufs_handoff(root)
        with patch.dict(smmu['props'], {'phandle': bytes(4)}), self.assertRaises(ValueError):
            boot.check_ufs_handoff(root)

    def test_native_record(self):
        kernel, report = sample_kernel(2)
        report.update(mode='native-only', format='MH_EXECUTE', prelink_skipped=True,
                      kernelcache_kexts_added=False, native_sha256=report['candidate_sha256'])
        boot.check_kernel(kernel, report, profile)
        for key, value in [('format', 'MH_FILESET'), ('candidate_sha256', ''), ('native_sha256', ''),
                           ('prelink_skipped', False), ('kernelcache_kexts_added', True)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                boot.check_kernel(kernel, {**report, key: value}, profile)

    @unittest.skipUnless(shutil.which('g++') or shutil.which('clang++'), 'Need a C++ compiler')
    def test_darwinboot_observer_topologies(self):
        # The QEMU GOP address skips the handset-only observer branch.
        header = (HERE.parent / 'firmware/early-cdc/Launch.h').read_text(encoding='utf8')
        validator = header[header.index('STATIC\nBOOLEAN\nNxObserverCpuArgs'):header.index('STATIC CONST UINT8 NxObserverCode')]
        source = r"""
#include <cstring>
#define STATIC static
#define CONST const
#define BOOLEAN bool
#define CHAR8 char
#define UINTN size_t
#define FALSE false
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define AsciiStrnCmp strncmp
#define AsciiStrLen strlen
#define CompareMem memcmp
""" + validator + 'int main(int, char **argv) { return !NxObserverCpuArgs(argv[1]); }'
        flags = 'nx769j-cdc=1 nx769j-cdc-wd=1 nx769j-cdc-early=1 '
        smp = flags + ' '.join(boot.OBSERVER_SMP)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'loader.cpp'
            exe = Path(tmp) / 'loader.exe'
            src.write_text(source, encoding='ascii')
            subprocess.run([shutil.which('g++') or shutil.which('clang++'), '-std=c++17', src, '-o', exe], check=True)
            for args in [flags + 'cpus=1', smp, smp + ' nx769j-kick=1', '-v\t' + smp + ' nx769j-fw=0x11 ']:
                self.assertEqual(subprocess.run([exe, args]).returncode, 0)
            for args in [flags, flags + 'cpus=7', flags + 'cpus=1 smp=1', smp.replace('0xfd', '0xff'),
                         smp + ' cpus=1', smp + ' smp=1', smp + ' cpumask', smp + ' nx769j-cdc-wd=0',
                         flags + 'cpus=1 nx769j-kick=1', smp + ' nx769j-kick=1 nx769j-kick=1',
                         smp + ' nx769j-kick=0']:
                self.assertEqual(subprocess.run([exe, args]).returncode, 1)

    def test_early_console_requires_standalone_fixups_and_a_paired_loader(self):
        loader = b'NX769J-24A446\0NX769J DARWINBOOT 24A446 ExitBootServices OK'
        args = ['cpus=1', 'nx769j-cdc=1', 'nx769j-cdc-wd=1', 'nx769j-cdc-early=1']
        image = bytearray(0x10500)
        struct.pack_into('<III', image, 12, 2, 2, 384)
        struct.pack_into('<II16s4Q3I', image, 32, 0x19, 312, b'__TEXT', 0, 512, 0, 512, 5, 5, 3)
        struct.pack_into('<16s16sQQI', image, 104, b'__thread_starts', b'__TEXT', 416, 8, 416)
        struct.pack_into('<16s16sQQI', image, 184, b'__text', b'__TEXT', 424, 32, 424)
        struct.pack_into('<16s16sQQI', image, 264, b'__fips_hmacs', b'__TEXT', 456, 32, 456)
        image[456:488] = hmac.digest(b'\0', image[424:456], 'sha256')
        struct.pack_into('<II16s4Q3I', image, 344, 0x19, 72, b'__DATA', 512, 0x10100, 512, 0x10100, 3, 3, 0)
        image[512:520] = b'NX27LOG1'
        boot.check_early_console(image, loader, args)
        smp = args[1:] + list(boot.OBSERVER_SMP)
        paired = loader + b'\0' + b''.join(a.encode() + b'\0' for a in boot.OBSERVER_SMP)
        nodes = [dict(name=f'cpu{i}', props=dict(device_type=b'cpu\0', reg=struct.pack('<I', i << 8),
                                                state=b'waiting\0' if i else b'running\0')) for i in range(8)]
        root = dict(children=[dict(name='cpus', children=nodes), dict(name='psci', props=dict(method=b'smc\0'))])
        boot.check_early_console(image, paired, smp, root)
        flags = ['nx769j-opp-ro=1', 'nx769j-fb=1', 'offline-legacy-cpu-present=1']
        probe = image + b'NX769J OPP n=\0NX769J THERM n=\0'
        boot.check_early_console(probe, paired, smp + flags, root)
        with self.assertRaisesRegex(ValueError, 'Missing read-only OPP'):
            boot.check_early_console(image, paired, smp + flags, root)
        governor = smp + flags[1:] + ['nx769j-epss=1', 'data-persist=0', 'sheng-data-persist=0', 'nx769j-ufs-ro=1']
        bounded = probe + b'NX769J DVFS n=\0NX769J DVFS stop\0'
        boot.check_early_console(bounded, paired, governor, root)
        kick = governor + ['nx769j-kick=1']
        live = bounded + b'NX769J WD kernel beat=%u trip=%u limit_dC=850\0'
        observer = paired + b'NX769J WD owner=XNU\0nx769j-kick=1\0'
        boot.check_early_console(live, observer, kick, root)
        for image_arg, loader_arg, args_arg in [(bounded, observer, kick), (live, paired, kick),
                                                 (live, observer, kick + ['nx769j-kick=1'])]:
            with self.assertRaisesRegex(ValueError, 'Kernel watchdog'):
                boot.check_early_console(image_arg, loader_arg, args_arg, root)
        survey = governor + ['nx769j-adsp-ro=1']
        power = bounded + b'NX769J ADSP smem rc=\0NX769J ADSP cmd-db ok=\0'
        boot.check_early_console(power, paired, survey, root)
        cold = survey + ['nx769j-adsp-stage=1', 'nx769j-adsp-cold=1']
        cold_kernel = (power + b'nx769j-adsp-stage\0NX769J ADSP stage alloc=\0NX769J ADSP proxy \0'
                              b'NX769J ADSP aoss \0nx769j-adsp-cold\0NX769J ADSP cold ready=\0'
                              b' ready=%u layout=%u pas=%u\0')
        boot.check_early_console(cold_kernel, paired, cold, root)
        for bad in (survey + ['nx769j-adsp-cold=1'], cold + ['nx769j-adsp-cold=1'],
                    cold + ['nx769j-adsp-proxy=1']):
            with self.subTest(cold=bad), self.assertRaisesRegex(ValueError, 'ADSP cold'):
                boot.check_early_console(cold_kernel, paired, bad, root)
        with self.assertRaisesRegex(ValueError, 'ADSP cold'):
            boot.check_early_console(cold_kernel.replace(b'NX769J ADSP cold ready=', b'blocked'),
                                     paired, cold, root)
        gpu = survey + ['nx769j-gpu-ro=1']
        observed = power + b'NX769J GPU gates stage=\0NX769J GPU ARC match=\0'
        boot.check_early_console(observed, paired, gpu, root)
        bcl = gpu + ['nx769j-keys=1', 'nx769j-bcl=1']
        monitored = observed + b'NX769J BCL routes sid1=\0NX769J BCL trip sid=\0NX769J BCL sid=\0nx769j-bcl\0'
        markers = (b'NX769J BCL low sid=7', b'NX769J BAT boot rc=')
        monitored += b'\0'.join(markers) + b'\0'
        boot.check_early_console(monitored, paired, bcl, root)
        planned = monitored + b'NX769J GPU GMU plan=\0nx769j-gmu-plan\0'
        plan = ['nx769j-gmu-plan=1']
        boot.check_early_console(planned, paired, bcl + plan, root)
        for img, invalid in ((monitored, bcl + plan), (planned, gpu + plan), (planned, bcl + plan * 2)):
            with self.assertRaisesRegex(ValueError, 'GMU'):
                boot.check_early_console(img, paired, invalid, root)
        for marker in markers:
            with self.subTest(missing=marker), self.assertRaisesRegex(ValueError, 'BCL'):
                boot.check_early_console(monitored.replace(marker, b''), paired, bcl, root)
        with self.assertRaisesRegex(ValueError, 'BCL'):
            boot.check_early_console(observed, paired, bcl, root)
        for bad in (bcl + ['nx769j-bcl=1'], bcl + ['nx769j-keys=0'], bcl + ['nx769j-gpu-cx=1'],
                    [a for a in bcl if a != 'nx769j-epss=1']):
            with self.assertRaisesRegex(ValueError, 'BCL'):
                boot.check_early_console(monitored, paired, bad, root)
        cx = survey + ['nx769j-root=1', 'native-ufs-root=1', 'nx769j-gpu-cx=1']
        guarded = observed + b'NX769J GPU CX status=\0nx769j-gpu-cx\0'
        with self.assertRaisesRegex(ValueError, 'GPU CX'):
            boot.check_early_console(guarded, paired, cx, root)
        inventory = cx + plan + ['nx769j-keys=1', 'nx769j-bcl=1']
        stages = (b'NX769J GPU SMMU scan=', b'NX769J GPU SMMU controls first=', b'NX769J GPU CX deferred',
                  b'NX769J GPU GMU tcm=', b'NX769J GPU GMU tables=',
                  b'NX769J GPU PERF plan=', b'NX769J GPU DCVS plan=', b'NX769J GPU BW plan=1', b'NX769J GPU HFI plan=1', b'NX769J GPU ACD plan=1',
                  b'NX769J GPU CTRL plan=1',
                  b'NX769J GPU GMU clean=', b'NX769J GPU GMU released')
        kernel = planned + b'NX769J GPU CX status=\0nx769j-gpu-cx\0' + b'\0'.join(stages)
        boot.check_early_console(kernel, paired, inventory, root)
        qbg = ['nx769j-qbg-ro=1']
        gauge = kernel + b'NX769J QBG n=\0NX769J QBG unavailable\0nx769j-qbg-ro\0ibat_raw='
        boot.check_early_console(gauge, paired, inventory + qbg, root)
        wifi = ['nx769j-wifi-ro=1']
        handoff = gauge + b'\0nx769j-wifi-ro\0NX769J WIFI gcc status='
        boot.check_early_console(handoff, paired, inventory + qbg + wifi, root)
        for img, invalid in ((gauge, inventory + qbg + wifi), (handoff, inventory + wifi * 2),
                             (handoff, inventory + ['nx769j-wifi-ro=0']), (handoff, survey + wifi),
                             (handoff, inventory + wifi + ['wifi=2'])):
            with self.assertRaisesRegex(ValueError, 'Wi-Fi'):
                boot.check_early_console(img, paired, invalid, root)
        bt = ['nx769j-bt-ro=1']
        radio = handoff + b'\0nx769j-bt-ro\0NX769J BT gcc status=\0NX769J WCN rails valid='
        with self.assertRaisesRegex(ValueError, 'Bluetooth'):
            boot.check_early_console(radio, paired, inventory + wifi + bt, root)
        radio += b'\0NX769J WCN pins status='
        boot.check_early_console(radio, paired, inventory + wifi + bt, root)
        for img, radio_flags in ((handoff, wifi + bt), (radio, bt), (radio, wifi + bt * 2),
                           (radio, wifi + bt + ['bluetooth=1']), (radio, wifi + ['nx769j-bt-ro=0'])):
            with self.assertRaisesRegex(ValueError, 'Bluetooth'):
                boot.check_early_console(img, paired, inventory + radio_flags, root)
        for switch in ['usb=1', 'usb-host=10', 'usb-back=20']:
            with self.assertRaisesRegex(ValueError, 'USB'):
                boot.check_early_console(image, paired, smp + [switch], root)
        fan = ['nx769j-fan-ro=1']
        lpg = gauge + b'\0nx769j-fan-ro\0NX769J FAN lpg\0NX769J FAN unavailable'
        boot.check_early_console(lpg, paired, inventory + qbg + fan, root)
        for img, invalid in ((gauge, inventory + qbg + fan), (lpg, inventory + fan),
                             (lpg, inventory + qbg + fan * 2), (lpg, inventory + qbg + ['nx769j-fan-ro=0'])):
            with self.assertRaisesRegex(ValueError, 'Fan LPG'):
                boot.check_early_console(img, paired, invalid, root)
        scpq = ['nx769j-scpq-ro=1']
        charger = gauge + b'nx769j-scpq-ro\0NX769J SCPQ routes\0NX769J SCPQ n=\0path=%s state=%s check='
        with self.assertRaisesRegex(ValueError, 'SCPQ'):
            boot.check_early_console(charger, paired, inventory + qbg + scpq, root)
        charger += b'\0sts4=%d wcfg=\0ibat2=%04x present2='
        boot.check_early_console(charger, paired, inventory + qbg + scpq, root)
        for img, invalid in ((gauge, inventory + qbg + scpq), (charger, inventory + scpq),
                             (charger, inventory + qbg + scpq * 2), (charger, inventory + qbg + ['nx769j-scpq-ro=0'])):
            with self.assertRaisesRegex(ValueError, 'SCPQ'):
                boot.check_early_console(img, paired, invalid, root)
        for img, invalid in ((kernel, inventory + qbg), (gauge, inventory + qbg * 2),
                             (gauge, gpu + qbg), (gauge, inventory + ['nx769j-qbg-ro=2'])):
            with self.assertRaisesRegex(ValueError, 'QBG'):
                boot.check_early_console(img, paired, invalid, root)
        for marker in stages:
            with self.subTest(missing=marker), self.assertRaisesRegex(ValueError, 'GMU'):
                boot.check_early_console(kernel.replace(marker, b''), paired, inventory, root)
        for bad in (inventory + ['nx769j-gpu-ro=1'], inventory + plan,
                    [v for v in inventory if v not in plan], inventory[:-1], inventory + ['nx769j-bcl=0']):
            with self.assertRaisesRegex(ValueError, 'GMU|BCL'):
                boot.check_early_console(kernel, paired, bad, root)
        for bad in (cx + ['nx769j-gpu-ro=1'], cx + ['nx769j-gpu-cx=1'], cx + ['gpu-addon=1'],
                    cx + ['nx769j-gpu=3'], survey + ['nx769j-gpu-cx=1'],
                    [a for a in cx if a != 'nx769j-epss=1']):
            with self.assertRaisesRegex(ValueError, 'GPU'):
                boot.check_early_console(guarded, paired, bad, root)
        with self.assertRaisesRegex(ValueError, 'GPU CX'):
            boot.check_early_console(observed, paired, cx, root)
        modem = gpu + ['nx769j-root=1', 'native-ufs-root=1', 'nx769j-modem-ro=1']
        reader = observed + b'NX769J ADSP modem ok=\0image/adsp.mdt\0image/adsp_dtb.mdt\0image/battmgr.jsn\0'
        boot.check_early_console(reader, paired, modem, root)
        split = modem + ['nx769j-split-ro=1']
        audited = reader + b'nx769j-split-ro\0NX769J ADSP split status=\0NX769J ADSP plan status=\0NX769J ADSP link n=\0'
        boot.check_early_console(audited, paired, split, root)
        stage = ['nx769j-adsp-stage=1']
        staged = audited + b'nx769j-adsp-stage\0NX769J ADSP stage alloc=\0NX769J ADSP proxy \0NX769J ADSP aoss \0'
        boot.check_early_console(staged, paired, split + stage, root)
        link = ['nx769j-aop-link=1']
        owner = staged + b'nx769j-aop-link\0NX769J ADSP qmp result=\0NX769J ADSP qmp blocked\0'
        boot.check_early_console(owner, paired, split + stage + link, root)
        master = ['nx769j-smp2p=1']
        smem = owner + b'nx769j-smp2p\0NX769J ADSP smp2p \0NX769J ADSP master rc=\0NX769J ADSP master blocked\0'
        boot.check_early_console(smem, paired, split + stage + link + master, root)
        pil_args = split + stage + link + master + ['nx769j-batt=2']
        markers = (b'nx769j-batt\0NX769J BATT adsp start gen=\0NX769J BATT adsp reset reason=\0'
                   b'NX769J BATT PIL launch valid=\0NX769J BATT PIL bound gen=\0'
                   b'NX769J BATT PIL retired gen=\0NX769J BATT adsp: sample=\0')
        slot = 512 + 0x10100
        pil = bytearray(smem + markers)
        pil[slot:slot + 8] = b'NX9CHRG1'
        struct.pack_into('<QQQ', pil, 344 + 32, 0x10300, 512, 0x10300)
        boot.check_early_console(pil, paired, pil_args, root)
        rail_loader = paired + 'NX769J rail report vacant bytes=736'.encode('utf-16le')
        report = slot + 512
        rail = pil[:report] + bytearray(1536) + pil[report:]
        rail[report:report + 8] = b'NX9RAIL1'
        struct.pack_into('<QQQ', rail, 344 + 32, 0x10900, 512, 0x10900)
        boot.check_early_console(rail, rail_loader, pil_args, root)
        mpss_loader = rail_loader + 'NX769J MPSS record vacant bytes=32'.encode('utf-16le')
        mpss = bytearray(rail)
        mpss[report+768:report+776] = b'NX9MPSS1'
        boot.check_early_console(mpss, mpss_loader, pil_args, root)
        v2 = bytearray(mpss)
        v2[report+768:report+776] = b'NX9MPSS2'
        loader2 = mpss_loader + ' scratch=20480'.encode('utf-16le')
        boot.check_early_console(v2, loader2, pil_args, root)
        for wrong, other in ((v2, mpss_loader), (mpss, loader2), (v2 + b'NX9MPSS1', loader2),
                             (v2 + b'NX9MPSS2', loader2), (v2, loader2 + mpss_loader)):
            with self.assertRaisesRegex(ValueError, 'MPSS record'):
                boot.check_early_console(wrong, other, pil_args, root)
        for bad_kernel, bad_loader in ((rail, mpss_loader), (mpss, rail_loader)):
            with self.assertRaisesRegex(ValueError, 'MPSS record'):
                boot.check_early_console(bad_kernel, bad_loader, pil_args, root)
        for off, replacement in ((776, b'\x01'), (799, b'\x01'), (832, b'NX9MPSS1')):
            bad = bytearray(mpss)
            bad[report+off:report+off+len(replacement)] = replacement
            with self.assertRaisesRegex(ValueError, 'MPSS record'):
                boot.check_early_console(bad, mpss_loader, pil_args, root)
        for bad_kernel, bad_loader in ((rail, paired), (pil, rail_loader)):
            with self.assertRaisesRegex(ValueError, 'rail report'):
                boot.check_early_console(bad_kernel, bad_loader, pil_args, root)
        for offset, value in ((report + 8, b'\x01'), (report + 735, b'\x01'),
                              (report + 768, b'NX9RAIL1'), (report + 1472, b'NX9RAIL1')):
            bad = bytearray(rail)
            bad[offset:offset + len(value)] = value
            with self.subTest(rail=offset), self.assertRaisesRegex(ValueError, 'rail report'):
                boot.check_early_console(bad, rail_loader, pil_args, root)
        for offset, value in [(slot, b'bad'), (slot + 8, b'\x02'), (slot + 391, b'\x01'),
                              (slot + 448, b'NX9CHRG1'), (pil.index(b'PIL bound'), b'xxx')]:
            bad = bytearray(pil)
            bad[offset:offset + len(value)] = value
            with self.subTest(pil=offset), self.assertRaisesRegex(ValueError, 'PIL battery'):
                boot.check_early_console(bad, paired, pil_args, root)
        power_chain = split + stage + link + master + ['nx769j-keys=1', 'nx769j-bcl=1']
        proxy = ['nx769j-adsp-proxy=1']
        ready = (smem + monitored + b'nx769j-adsp-proxy\0NX769J ADSP grant valid=\0NX769J ADSP votes rc=\0'
                 b'NX769J ADSP grant revoked=\0NX769J ADSP grant accepted=\0'
                 b'NX769J ADSP support api=\0NX769J ADSP L14B rc=\0NX769J ADSP rails inhibited=arc-unverified')
        for unsafe in (ready + b'NX769J ADSP load on=', ready + b'NX769J ADSP rail-check before=',
                       ready.replace(b'NX769J ADSP L14B rc=', b'')):
            with self.assertRaisesRegex(ValueError, 'ADSP proxy'):
                boot.check_early_console(unsafe, paired, power_chain + proxy, root)
        boot.check_early_console(ready, paired, power_chain + proxy, root)
        bcm = ['nx769j-bcm-ro=1']
        routed = ready + b'nx769j-bcm-ro\0NX769J ADSP bcm rc=\0NX769J ADSP bcm id=\0'
        boot.check_early_console(routed, paired, power_chain + proxy + bcm, root)
        for img, switches in ((ready, proxy + bcm), (routed, bcm), (routed, proxy + bcm * 2),
                              (routed, proxy + ['nx769j-bcm-ro=0'])):
            with self.assertRaisesRegex(ValueError, 'BCM'):
                boot.check_early_console(img, paired, power_chain + switches, root)
        for img, switches in ((smem + monitored, power_chain), (ready, power_chain + proxy),
                          (ready.replace(b'grant revoked=', b''), power_chain),
                          (ready.replace(b'grant accepted=', b''), power_chain),
                          (ready, power_chain[:-1]), (ready, power_chain + ['outside-unused-pil=1']),
                          (ready, [a for a in power_chain if a not in master])):
            with self.assertRaisesRegex(ValueError, 'ADSP proxy'):
                boot.check_early_console(img, paired, switches + proxy, root)
        for img, switches in ((owner, link + master), (smem, master), (smem, link + master * 2)):
            with self.assertRaisesRegex(ValueError, 'SMP2P'):
                boot.check_early_console(img, paired, split + stage + switches, root)
        for img, invalid in ((staged, split + stage + link), (owner, split + link), (owner, split + stage + link * 2)):
            with self.assertRaisesRegex(ValueError, 'AOP channel'):
                boot.check_early_console(img, paired, invalid, root)
        # The stage flag alone enables split verification and staging.
        boot.check_early_console(staged, paired, modem + stage, root)
        for img, invalid in ((staged, split + stage * 2), (audited, split + stage),
                          (staged, split + ['nx769j-adsp-stage=0'])):
            with self.assertRaisesRegex(ValueError, 'ADSP staging'):
                boot.check_early_console(img, paired, invalid, root)
        for bad in (split + ['nx769j-split-ro=1'], gpu + ['nx769j-split-ro=1'], modem + ['nx769j-split-ro=2']):
            with self.assertRaisesRegex(ValueError, 'ADSP split'):
                boot.check_early_console(audited, paired, bad, root)
        with self.assertRaisesRegex(ValueError, 'ADSP split'):
            boot.check_early_console(reader, paired, split, root)
        for bad in (modem + ['nx769j-modem-ro=1'], modem + ['nx769j-root=0'], gpu + ['nx769j-modem-ro=1']):
            with self.assertRaisesRegex(ValueError, 'Modem survey'):
                boot.check_early_console(reader, paired, bad, root)
        with self.assertRaisesRegex(ValueError, 'Modem survey'):
            boot.check_early_console(observed, paired, modem, root)
        for bad in (gpu + ['nx769j-gpu-ro=1'], gpu + ['nx769j-gpu=1'], gpu + ['gpu-addon=1'],
                    governor + ['nx769j-gpu-ro=1']):
            with self.assertRaisesRegex(ValueError, 'GPU survey'):
                boot.check_early_console(observed, paired, bad, root)
        with self.assertRaisesRegex(ValueError, 'GPU survey'):
            boot.check_early_console(power, paired, gpu, root)
        for bad in (survey + ['nx769j-adsp-ro=1'], survey + ['data-persist=1'], survey[:-2] + survey[-1:]):
            with self.assertRaisesRegex(ValueError, 'ADSP survey'):
                boot.check_early_console(power, paired, bad, root)
        with self.assertRaisesRegex(ValueError, 'ADSP survey'):
            boot.check_early_console(bounded, paired, survey, root)
        with self.assertRaisesRegex(ValueError, 'Missing bounded EPSS'):
            boot.check_early_console(probe, paired, governor, root)
        for bad in (governor[:-1], governor + flags[:1], governor + ['nx769j-epss=1'],
                    governor + ['data-persist=1'], governor + ['nx769j-dvfs=1']):
            with self.assertRaisesRegex(ValueError, 'Bounded EPSS'):
                boot.check_early_console(bounded, paired, bad, root)
        for bad in (args + flags, smp + flags[:-1], smp + flags * 2, smp + flags + ['nx769j-dvfs=1'],
                    smp + flags + ['sheng-cpufreq=3'], smp + ['nx769j-opp-ro=2']):
            with self.assertRaisesRegex(ValueError, 'Read-only OPP'):
                boot.check_early_console(probe, paired, bad, root)
        for bad in (smp[:-1], smp + ['cpus=1'], smp + ['smp=1'], smp + ['cpumask=0xfd'],
                    smp + ['cpumask'], [a.replace('0xfd', '0xff') for a in smp]):
            with self.subTest(args=bad), self.assertRaises(ValueError):
                boot.check_early_console(image, paired, bad, root)
        with self.assertRaises(ValueError):
            boot.check_early_console(image, loader, smp, root)
        nodes[1], nodes[2] = nodes[2], nodes[1]
        with self.assertRaises(ValueError):
            boot.check_early_console(image, paired, smp, root)
        nodes[1], nodes[2] = nodes[2], nodes[1]
        nodes[7]['props']['reg'] = nodes[1]['props']['reg']
        with self.assertRaises(ValueError):
            boot.check_early_console(image, paired, smp, root)
        boot.check_early_console(b'', b'', [])
        with self.assertRaisesRegex(ValueError, 'DarwinBoot'):
            boot.check_early_console(image, b'', args)
        for extra in ('cpus=8', 'cpumask=3', 'smp=1', 'nx769j-cdc-wd=0'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                boot.check_early_console(image, loader, args + [extra])
        for at, value in [(32, 0x80000034), (36, 0), (144, 0), (344 + 60, 7),
                          (424, 1), (456, 0), (264 + 40, 31), (184 + 48, 512), (512, 0), (520, 1)]:
            bad = image.copy()
            struct.pack_into('<I', bad, at, value)
            with self.subTest(at=at), self.assertRaises(ValueError):
                boot.check_early_console(bad, loader, args)

    def test_strict_fileset(self):
        kernel, report = sample_kernel(12)
        spec = profile['kernel']['prelink']
        name, addr = spec['early_security_init'].split('=')
        report.update(format='MH_FILESET', candidate_written=True, mapping_complete=True,
                      missing={}, stubbed={}, allow_missing=False, early_security_init={name: addr},
                      closure=spec['roots'], inputs={'kernelcache_sha256': spec['kernelcache_sha256'],
                                                     'entry': 'com.apple.kernel'})
        boot.check_kernel(kernel, report, profile)
        for key, value in [('candidate_written', False), ('mapping_complete', False), ('inputs', {}),
                           ('stubbed', {'driver': 1}), ('missing', {'driver': 1}), ('allow_missing', True),
                           ('early_security_init', {}), ('closure', []), ('candidate_sha256', '')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                boot.check_kernel(kernel, {**report, key: value}, profile)
        other, record = sample_kernel(6)
        with self.assertRaises(ValueError):
            boot.check_kernel(other, {**report, **record}, profile)

    def test_ram_data_requires_one_matching_volatile_volume(self):
        args = ['data-persist=0', 'sheng-data-persist=0']
        uid = boot.uuid.uuid4()
        kernel = str(uid).upper().encode() + b'\0'
        disk = bytearray(3 * 4096)
        struct.pack_into('<4sIQ', disk, 32, b'NXSB', 4096, 262144)
        for pos in (4096, 8192):
            struct.pack_into('<I4x4s', disk, pos + 24, 13, b'APSB')
            disk[pos+240:pos+256] = uid.bytes
        head = struct.pack('<8sIIQQQQQQ', b'DBRDISK1', 1, 4096, 1 << 30, 2, 0, 4096, 16384, 8192)
        blob = head + disk
        boot.check_ram_data(blob, kernel, args)
        grown = bytearray(blob)
        struct.pack_into('<Q', grown, 16, 4 << 30)
        struct.pack_into('<Q', grown, len(head) + 40, 1 << 20)
        with self.assertRaisesRegex(ValueError, '4 GiB'):
            boot.check_ram_data(bytes(grown), kernel, args)
        boot.check_ram_data(bytes(grown), kernel + b'NX769J RAM Data max_gib=4', args)
        struct.pack_into('<Q', grown, 16, 5 << 30)
        struct.pack_into('<Q', grown, len(head) + 40, 5 << 18)
        with self.assertRaises(ValueError):
            boot.check_ram_data(bytes(grown), kernel + b'NX769J RAM Data max_gib=4', args)
        for damaged in (blob[:30], blob[:-1], blob + b'x', blob[:16] + struct.pack('<Q', 4 << 30) + blob[24:],
                        blob[:48] + bytes(8) + blob[56:], blob.replace(b'NXSB', b'XXXX'),
                        blob.replace(uid.bytes, bytes(16), 1)):
            with self.assertRaises(ValueError):
                boot.check_ram_data(damaged, kernel, args)
        for wrong, flags in ((b'', args), (kernel, args[:1]), (kernel, args + ['data-persist=2'])):
            with self.assertRaises(ValueError):
                boot.check_ram_data(blob, wrong, flags)

    def test_d94ap_gop_needs_one_nub_and_original_surface_bindings(self):
        fixture = json.loads((HERE / 'legacy-display-24A446-d94ap.json').read_bytes())
        args = [arg for arg in payload['kernel_args']
                if arg.partition('=')[0] not in ('sheng-fb-gpu', 'fb-gpu')]
        chosen = {'name': 'chosen', 'props': {'display-scale': struct.pack('<I', 3), 'display-rotation': bytes(4)}}
        display = {'name': 'disp0', 'props': {'device_type': b'display-subsystem\0', 'compatible': b'nx769j,display\0'}}
        buttons = {'name': 'buttons', 'props': {'device_type': b'buttons\0', 'compatible': b'buttons\0',
                   'button-names': b'hold\0voldown\0volup\0', 'home-button-type': struct.pack('<I', 2)}}

        def tree(*displays):
            return {'children': [chosen, {'name': 'arm-io', 'children': displays}, buttons]}
        branches = [{'symbol': key, 'target': target, 'owner': 'com.apple.iokit.' +
                     ('IOSurface' if key.startswith('_native_legacy_surface_') else 'IOMobileGraphicsFamily')}
                    for key, target in fixture['bindings'].items() if not key.endswith(('10gMetaClassE', 'Legacy'))]
        hid = json.loads((HERE / 'hid-device-24A446-d94ap.json').read_bytes())
        branches.extend({'symbol': key, 'target': target, 'owner': 'com.apple.iokit.IOHIDFamily'}
                        for key, target in hid['bindings'].items() if not key.endswith(('10gMetaClassE', '11IOHIDDevice')))
        record = {'collection_slide': '0x0', 'native_original_branches': branches,
                  'inputs': {'kernelcache_sha256': profile['kernel']['prelink']['kernelcache_sha256']}}
        boot.check_gop_display(tree(display), record, args)
        with self.assertRaisesRegex(ValueError, 'vsync=120'):
            boot.check_gop_display(tree(display), record, ['vsync=60' if x == 'vsync=120' else x for x in args])
        bad_buttons = [[], [buttons, buttons]]
        for key, value in (('compatible', b'other\0'), ('device_type', b'other\0'),
                           ('button-names', b'hold\0voldown\0volup\0menu\0'), ('button-names', b'hold\0'),
                           ('home-button-type', bytes(4)), ('home-button-type', struct.pack('>I', 2))):
            bad_buttons.append([dict(buttons, props={**buttons['props'], key: value})])
        for replacement in bad_buttons:
            invalid = tree(display)
            invalid['children'][-1:] = replacement
            with self.assertRaisesRegex(ValueError, 'buttons'):
                boot.check_gop_display(invalid, record, args)
        for dt in (tree(), tree(display, display), tree(display, dict(display, name='gop-display'))):
            with self.assertRaisesRegex(ValueError, 'provider'):
                boot.check_gop_display(dt, record, args)
        gpu_pair = ['sheng-fb-gpu=1', 'fb-gpu=1']
        boot.check_gop_display(tree(display), record, args + gpu_pair)
        without_gpu_addon = [arg for arg in args if arg.partition('=')[0] not in ('sheng-gpu-addon', 'nx769j-gpu')]
        with self.assertRaisesRegex(ValueError, 'GPU GOP handoff'):
            boot.check_gop_display(tree(display), record, without_gpu_addon + gpu_pair)
        for partial in ('fb-gpu=1', 'sheng-fb-gpu=1'):
            with self.assertRaisesRegex(ValueError, 'GPU GOP handoff'):
                boot.check_gop_display(tree(display), record, args + [partial])
        for flag in ('nx769j-keyinject=2', 'fb-diff=1', 'fb-gpu=0', 'fb-gpu=2', 'sheng-fb-gpu=0',
                     'sheng-fb-gpu=2', 'dpu-scanout=1', 'dpu-scanout=2', 'dpu-scanout=3', 'vsync=120',
                     'nx769j-hid=0', 'offline-hid-home=1', 'offline-hid-auto-home=30', 'nx769j-fb=1',
                     'nx769j-touch=0', 'offline-key-events=0', 'sheng-aks=0', 'offline-keystore=1',
                     'sheng-aks-sls=1'):
            with self.assertRaises(ValueError):
                boot.check_gop_display(tree(display), record, args + [flag])
        for bad in (dict(record, collection_slide='-0x1000000'), dict(record, native_original_branches=branches[:-1]),
                    dict(record, native_original_branches=branches[1:]),
                    dict(record, native_original_branches=branches + [branches[-1]]),
                    dict(record, native_original_branches=[*branches[:-1], dict(branches[-1], owner='com.apple.kernel')]),
                    dict(record, native_original_branches=[*branches[:-1], dict(branches[-1], target='0x0')])):
            with self.assertRaises(ValueError):
                boot.check_gop_display(tree(display), bad, args)
        chosen['props']['display-scale'] = bytes(4)
        with self.assertRaisesRegex(ValueError, 'portrait'):
            boot.check_gop_display(tree(display), record, args)

    def test_adt_structure_and_sidecars(self):
        root = {'model': b'iPhone17,2\0', 'compatible': b'D94AP\0nubia,nx769j\0'}
        # Derive the window from board.toml: check_adt() sizes the vnode cache
        # from the owned memory, so a hardcoded 2 GiB fixture would drift.
        owned = boot.option_int(payload['adt']['owned_memory_size'])
        excluded = payload['adt']['owned_memory_excluded_ranges']
        outside = payload['adt']['owned_memory_outside_ranges']
        chosen = {'name': b'chosen\0', 'chip-id': struct.pack('<I', 0x8140), 'board-id': struct.pack('<I', 14),
                  'dram-base': struct.pack('<Q', 0x80000000), 'dram-size': struct.pack('<Q', 0xb80000000),
                  'random-seed': bytes(256), 'unique-chip-id': struct.pack('<Q', 1),
                  'darwinboot-memory-size': struct.pack('<Q', owned),
                  'darwinboot-memory-excluded': bytes(16 * excluded),
                  'darwinboot-memory-outside': bytes(16 * outside)}
        memory = {'name': b'memory-map\0', 'TrustCache': bytes(16)}
        defaults = node({'name': b'defaults\0', 'kern.maxvnodes': struct.pack('<I', owned // 65536 + 1024)})

        def tree(mem, data=False, selected=chosen):
            children = [defaults, node(selected, node(mem))]
            if data:
                children.append(node({'name': b'filesystems\0', 'DoNotUseSEP': struct.pack('<I', 1)}))
            return node(root, *children)

        data = tree(memory)
        boot.check_adt(data, profile, payload, False)
        packed = tree(dict(memory, PackedRAMDisk=bytes(16)), data=True)
        boot.check_adt(packed, profile, payload, False, True)
        ram = dict(memory, PackedRAMDisk=bytes(16))
        updated = boot.startup_adt(packed, profile, payload)
        addr = boot.adt_node(updated, 0)[1]['children'][1]['props']['mac-address-wifi0']
        self.assertEqual((len(addr), addr[0] & 3), (6, 2))
        self.assertEqual(boot.startup_adt(updated, profile, payload), updated)
        self.assertEqual(boot.startup_adt(packed, profile, payload), updated)
        self.assertEqual(updated, node(root, defaults, node({**chosen, 'mac-address-wifi0': addr}, node(ram)),
                                         node({'name': b'filesystems\0', 'DoNotUseSEP': struct.pack('<I', 1)})))
        different = dict(chosen, **{'unique-chip-id': struct.pack('<Q', 2)})
        self.assertNotIn(addr, boot.startup_adt(tree(ram, data=True, selected=different), profile, payload))
        for bad in (bytes(6), b'abc', b'\xff' * 6):
            with self.assertRaisesRegex(ValueError, 'Wi-Fi identity'):
                boot.startup_adt(tree(ram, data=True, selected={**chosen, 'mac-address-wifi0': bad}),
                                 profile, payload)
        with self.assertRaisesRegex(ValueError, 'sidecar'):
            boot.startup_adt(tree(memory, data=True), profile, payload)
        for blob, expected in ((data, True), (packed, False)):
            with self.assertRaises(ValueError):
                boot.check_adt(blob, profile, payload, False, expected)
        addon = tree(dict(memory, GpuAddon=bytes(16)))
        boot.check_adt(addon, profile, payload, True)
        combined = tree(dict(ram, GpuAddon=bytes(16)), data=True)
        updated = boot.startup_adt(combined, profile, payload, has_addon=True)
        boot.check_adt(updated, profile, payload, True, True)
        self.assertEqual(boot.startup_adt(updated, profile, payload, has_addon=True), updated)
        wrong = node({'name': b'defaults\0', 'kern.maxvnodes': struct.pack('<I', 1024)})
        for bad in [data[:-1], data + b'\0', addon, tree(dict(memory, RAMDisk=bytes(16))),
                    node(root, defaults, node(dict(chosen, **{'dram-size': struct.pack('<Q', owned)}), node(memory))),
                    node(root, defaults, node(dict(chosen, **{'darwinboot-memory-outside': bytes(1008)}), node(memory))),
                    node(root, node({'name': b'defaults\0', 'hw.memsize': struct.pack('<Q', 2 << 30),
                                     'kern.maxvnodes': struct.pack('<I', 230400)}), node(chosen, node(memory))),
                    node(root, defaults, node(dict(chosen, **{'darwinboot-memory-excluded': bytes(1008)}), node(memory))),
                    node(root, defaults, node({**chosen, 'board-id': bytes(4)}, node(memory))),
                    node(dict(root, compatible=b'other\0D94AP\0'), defaults, node(chosen, node(memory))),
                    node(root, defaults, node(chosen, node(memory)), node(chosen, node(memory))),
                    node(root, defaults, defaults, node(chosen, node(memory))),
                    node(root, node(chosen, node(memory))), node(root, wrong, node(chosen, node(memory)))]:
            with self.assertRaises(ValueError):
                boot.check_adt(bad, profile, payload, False)


if __name__ == '__main__':
    unittest.main()
