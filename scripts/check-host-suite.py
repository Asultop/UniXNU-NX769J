#!/usr/bin/env python3
"""Run the NX769J host-only checks used before image assembly and flashing.

The aggregate selftest covers scripts named ``nx769j-*.py``. This runner adds
repository, partition, SM8650 platform, GPR and package tests. Tests that need
a built boot image, QEMU, a device tree or a phone are intentionally separate.

``--matrix`` reports whether every hardware domain has at least one test.
``--strict-domains`` makes missing domain coverage fail before acceptance.
"""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_MARKERS = ('package/', 'package\\')
EXTRA_TESTS = (
    'test_nx769j_driver_framework.py',
    'test_partition_safety.py',
    'test_power_on_capacity.py',
    'test_nx769j_dpu_smmu.py',
    'test_nx769j_legacy_direct.py',
    'test_nx769j_bgra_env.py',
    'test_nx769j_nativemetal.py',
    'test_nx769j_native_image.py',
    'test_nx769j_edl_session.py',
    'test_nx769j_panel_modes.py',
    'test_nx769j_panel_refresh.py',
    'test_nx769j_storage_data_role.py',
    'test_nx769j_storage_addon.py',
    'test_nx769j_wcn_power.py',
    'test_nx769j_wifi_payload.py',
    'test_nx769j_wifi_icc.py',
    'test_nx769j_wifi_crm.py',
    'test_nx769j_wifi_worker.py',
    'test_nx769j_mpss_storage.py',
    'test_nx769j_mpss_plan.py',
    'test_nx769j_mpss_target.py',
    'test_nx769j_mpss_worker.py',
    'test_nx769j_mpss_edge.py',
    'test_nx769j_mpss_dsm.py',
    'test_nx769j_mpss_tcs.py',
    'test_nx769j_wifi_net.py',
    'test_nx769j_wifi_platform.py',
    'test_nx769j_charger_pil.py',
    'test_nx769j_charger_watchdog.py',
    'test_probe_usb_console.py',
    'test_nx769j_data_adt.py',
    'test_nx769j_data_policy.py',
    'test_nx769j_data_provision.py',
    'test_macho_object_edit.py',
    'test_patch_macho_kernel_subtype.py',
    'test_linux_xnu_build_patch.py',
    'test_nx769j_kernel_abi.py',
    'test_nx769j_keystore.py',
    'test_patch_linux_ptrauth.py',
    'test_nx769j_recovery_initrd.py',
    'test_nx769j_menu_source.py',
    'test_nx769j_menu_fd.py',
    'test_repack_nx769j_menu_args.py',
    'test_nx769j_camera.py',
    'test_nx769j_camera_stream.py',
)

DOMAIN_TESTS = {
    'storage': (
        'test_nx769j_owner_disk.py',
        'test_nx769j_storage_data_role.py',
        'test_nx769j_data_adt.py',
        'test_nx769j_data_policy.py',
        'test_nx769j_data_provision.py',
        'test_nx769j_storage_services.py',
        'test_nx769j_storage_addon.py',
        'test_nx769j_mpss_storage.py',
        'test_nx769j_ufs.py',
        'test_nx769j_keystore.py',
    ),
    'gpu': (
        'test_nx769j_gmu_cache.py',
        'test_nx769j_gmu_layout.py',
        'test_nx769j_gmu_tcm.py',
        'test_nx769j_gpu_handoff.py',
        'test_nx769j_nativemetal.py',
        'test_nx769j_native_image.py',
        'test_nx769j_gpu_job_owners.py',
        'test_nx769j_gpu_layout.py',
        'test_nx769j_gpu_observer.py',
        'test_nx769j_gpu_runtime.py',
    ),
    'display': (
        'test_capture_nx769j_screen.py',
        'test_nx769j_dpu_qualify.py',
        'test_nx769j_dpu_smmu.py',
        'test_nx769j_legacy_direct.py',
        'test_nx769j_bgra_env.py',
        'test_nx769j_display_gpu_handoff.py',
        'test_nx769j_panel_modes.py',
        'test_nx769j_panel_refresh.py',
        'test_nx769j_gop_preview.py',
        'test_nx769j_panel.py',
        'test_nx769j_render_worker.py',
    ),
    'power': (
        'test_nx769j_charger_pil.py',
        'test_armcpu_observer.py',
        'test_nx769j_battery.py',
        'test_nx769j_battery_ui.py',
        'test_nx769j_battmgr.py',
        'test_nx769j_pmgr.py',
        'test_nx769j_pon.py',
        'test_nx769j_qbg.py',
    ),
    'network': (
        'test_nx769j_baseband.py',
        'test_nx769j_mpss_worker.py',
        'test_nx769j_mpss_edge.py',
        'test_nx769j_mpss_dsm.py',
        'test_nx769j_mpss_tcs.py',
        'test_nx769j_mpss_plan.py',
        'test_nx769j_mpss_target.py',
        'test_nx769j_bluetooth.py',
        'test_nx769j_connectivity.py',
        'test_nx769j_modem.py',
        'test_nx769j_transport.py',
        'test_nx769j_wifi.py',
        'test_nx769j_wifi_payload.py',
        'test_nx769j_wifi_icc.py',
        'test_nx769j_wifi_crm.py',
        'test_nx769j_wifi_worker.py',
        'test_nx769j_wifi_net.py',
        'test_nx769j_wifi_platform.py',
        'test_nx769j_wcn_power.py',
    ),
    'recovery': (
        'test_nx769j_edl_request.py',
        'test_nx769j_edl_session.py',
        'test_nx769j_power_menu.py',
        'test_nx769j_recovery_initrd.py',
        'test_nx769j_menu_source.py',
        'test_nx769j_menu_fd.py',
    ),
    'camera': (
        'test_nx769j_camera.py',
        'test_nx769j_camera_stream.py',
    ),
}


def core_tree() -> Path | None:
    candidates = []
    if os.environ.get('UNIXNU_TREE'):
        candidates.append(Path(os.environ['UNIXNU_TREE']))
    candidates.extend((ROOT.parent / 'UniXNU', ROOT / 'out/ios27/core', ROOT / 'plan/refs/core'))
    for candidate in candidates:
        if (candidate / 'kits/ArmSmmu4K/ArmSmmu4K.c').is_file():
            return candidate.resolve()
    return None


def package_tests() -> list[Path]:
    tests = []
    for path in sorted((ROOT / 'scripts').glob('test_*.py')):
        text = path.read_text(encoding='utf-8', errors='ignore')
        if any(marker in text for marker in PACKAGE_MARKERS):
            tests.append(path)
    for name in EXTRA_TESTS:
        path = ROOT / 'scripts' / name
        if path.is_file() and path not in tests:
            tests.append(path)
    return sorted(tests, key=lambda path: path.name)


def domain_matrix() -> dict[str, dict[str, object]]:
    names = {path.name for path in (ROOT / 'scripts').glob('test_*.py')}
    matrix = {}
    for domain, expected in DOMAIN_TESTS.items():
        present = [name for name in expected if name in names]
        matrix[domain] = {
            'present': present,
            'missing': [name for name in expected if name not in names],
        }
    return matrix


def validate() -> None:
    tests = package_tests()
    names = [path.name for path in tests]
    assert names == sorted(set(names)), names
    assert tests, 'no package tests discovered'
    assert set(DOMAIN_TESTS) == {'storage', 'gpu', 'display', 'power', 'network', 'recovery', 'camera'}
    for path in tests:
        assert path.is_file(), path
    assert 'test_nx769j_power_menu.py' not in names
    assert 'test_power_on_image.py' not in names
    assert 'test_nx769j_render_worker.py' in names
    assert {'test_nx769j_nativemetal.py', 'test_nx769j_native_image.py', 'test_nx769j_edl_session.py'} <= set(names)
    menu = ROOT / 'firmware/menu'
    for required in ('README.md', 'bootstrap.toml', 'power-on.toml', 'recovery.toml',
                     'ram-probe.toml', 'ram-progress.toml', 'ram-cdc.toml', 'lockscreen.toml'):
        assert (menu / required).is_file(), required
    historical = (ROOT / 'package/unixnu.toml').read_text(encoding='utf-8')
    assert 'Historical board menu sketch' in historical


def commands() -> list[tuple[str, list[str]]]:
    compiler = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('c++') or shutil.which('g++')
    if compiler is None:
        raise RuntimeError('a C++ compiler is required for generated camera tables')
    result = [
        ('camera generated-table ABI', [
            compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-fsyntax-only',
            str(ROOT / 'package/camera/tests/CameraTablesCompile.cpp'),
        ]),
        ('repository selftests', [sys.executable, str(ROOT / 'scripts/nx769j-sweep.py'), '--quiet']),
        ('repository structure', [sys.executable, str(ROOT / 'scripts/check-repository.py'), str(ROOT)]),
        ('partition contract', [sys.executable, str(ROOT / 'scripts/check-partition-safety.py')]),
        ('GPR host checks', [sys.executable, str(ROOT / 'scripts/check-gpr-host.py')]),
        ('SM8650 platform checks', [sys.executable, str(ROOT / 'scripts/check-sm8650-platform.py')]),
    ]
    for path in package_tests():
        # A module containing only TestCase definitions exits successfully
        # without running any tests when invoked as a script.
        if '__main__' in path.read_text(encoding='utf-8'):
            command = [sys.executable, str(path)]
        else:
            command = [sys.executable, '-m', 'unittest', 'discover', '-s', str(path.parent), '-p', path.name]
        result.append((path.name, command))
    return result


def print_matrix() -> None:
    for domain, status in domain_matrix().items():
        present = ', '.join(status['present']) or '(none)'
        missing = ', '.join(status['missing']) or '(none)'
        print(f'{domain}: present={present}; missing={missing}')


def selftest() -> None:
    validate()
    matrix = domain_matrix()
    assert set(matrix) == set(DOMAIN_TESTS)
    for status in matrix.values():
        assert set(status) == {'present', 'missing'}
    print('selftest ok')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--quiet', action='store_true')
    parser.add_argument('--selftest', action='store_true')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--matrix', action='store_true')
    parser.add_argument('--strict-domains', action='store_true')
    args = parser.parse_args()
    if args.selftest:
        selftest()
        return 0
    validate()
    if args.matrix:
        print_matrix()
        return 0
    if args.strict_domains:
        matrix = domain_matrix()
        missing = {domain: status['missing'] for domain, status in matrix.items() if status['missing']}
        if missing:
            for domain, names in missing.items():
                print(f'MISSING {domain}: {", ".join(names)}', file=sys.stderr)
            return 1
        print('strict domain coverage ok')
        return 0
    selected = commands()
    if args.list:
        for name, command in selected:
            print(f'{name}: {" ".join(command)}')
        return 0
    tree = core_tree()
    env = dict(os.environ)
    if tree is not None:
        env['UNIXNU_TREE'] = str(tree)
    failures = []
    for index, (name, command) in enumerate(selected, 1):
        if not args.quiet:
            print(f'[{index}/{len(selected)}] {name}', flush=True)
        done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
        if done.returncode:
            failures.append((name, done))
            if not args.quiet:
                sys.stdout.write(done.stdout)
                sys.stderr.write(done.stderr)
        elif not args.quiet:
            detail = (done.stdout + done.stderr).strip().splitlines()
            if detail:
                print(f'    {detail[-1]}')
    print(f'{len(selected) - len(failures)} host checks passed, {len(failures)} failed')
    for name, done in failures:
        footer = (done.stdout + done.stderr).strip().splitlines()[-8:]
        print(f'FAILED {name}', file=sys.stderr)
        for line in footer:
            print(line, file=sys.stderr)
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
