#!/usr/bin/env python3
"""Repeat the NX769J 9008 -> flash -> UEFI/UniXNU/CDC -> EDL loop.

The helper resolves the active boot slot from the live GPT, saves a full
backup, writes only that boot slot, verifies a full readback, and then uses
probe-usb-console.py for the CDC observation and CDC-EDL return. It never
writes userdata, unixnu, UEFI, or a partition other than boot_a/boot_b.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import queue
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

try:
    from serial.tools import list_ports
except ImportError:  # selftest can run on a host without pyserial
    list_ports = None

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SECTOR = 4096
BOOT_SECTORS = 24576
BOOT_BYTES = BOOT_SECTORS * SECTOR
PROGRAMMER_SHA256 = '01e4f38fd9ffff2056baffde8123ebe966feb6279f2be71bf831729ba66954d9'
VID_EDL = (0x05c6, 0x9008)
VID_CDC = (0x1209, 0x316d)
SLOT_ATTR_MASK = (1 << 48) | (1 << 49) | (1 << 52) | (1 << 53)
ACK = b'All Finished Successfully'
DEFAULT_TOOLKIT = Path('D:/FastBOOT/NX769J/中兴家族工具箱1.2.4-beta3/bin/tool/Win')
DEFAULT_PROGRAMMER = Path('D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/prog_ufs_firehose_sm8650_ddr.elf')
PROBE = HERE / 'probe-usb-console.py'


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def parse_gpt4(blob: bytes):
    """Parse the six-sector LUN4 PrimaryGPT read used by the vendor tools."""
    if len(blob) != 6 * SECTOR:
        raise ValueError(f'GPT4 read has {len(blob)} bytes, expected {6 * SECTOR}')
    header = bytearray(blob[4096:4096 + 92])
    if header[:8] != b'EFI PART':
        raise ValueError('LUN4 sector 1 does not contain an EFI PART header')
    saved_crc = struct.unpack_from('<I', header, 16)[0]
    header[16:20] = b'\0\0\0\0'
    if zlib.crc32(header) != saved_crc:
        raise ValueError('LUN4 GPT header CRC mismatch')
    entries_lba, entry_count, entry_size, entries_crc = struct.unpack_from('<QIII', header, 72)
    if entry_size < 128 or entry_size % 8 or entry_count == 0 or entry_count > 4096:
        raise ValueError(f'Unsupported GPT entry table: count={entry_count} size={entry_size}')
    start = entries_lba * SECTOR
    end = start + entry_count * entry_size
    if start < 0 or end > len(blob):
        raise ValueError('GPT entry table lies outside the six-sector read')
    table = blob[start:end]
    if zlib.crc32(table) != entries_crc:
        raise ValueError('LUN4 GPT entry array CRC mismatch')
    first_usable, last_usable = struct.unpack_from('<QQ', header, 40)
    entries = {}
    for index in range(entry_count):
        row = table[index * entry_size:(index + 1) * entry_size]
        if not any(row[:16]):
            continue
        name = row[56:128].decode('utf-16le', errors='strict').split('\0', 1)[0]
        first, last = struct.unpack_from('<QQ', row, 32)
        attributes = struct.unpack_from('<Q', row, 48)[0]
        if not name or name in entries:
            raise ValueError(f'Invalid or duplicate GPT partition name: {name!r}')
        entries[name] = {
            'first_lba': first,
            'last_lba': last,
            'sectors': last - first + 1,
            'attributes': attributes,
        }
    return {
        'entry_count': entry_count,
        'entry_size': entry_size,
        'first_usable_lba': first_usable,
        'last_usable_lba': last_usable,
        'entries': entries,
    }


def resolve_active_slot(gpt4):
    """The active boot entry carries the loader attribute bits at 48/49/52/53."""
    entries = gpt4['entries']
    chosen = []
    details = {}
    for slot in ('a', 'b'):
        entry = entries.get('boot_' + slot)
        active = bool(entry and (entry['attributes'] & SLOT_ATTR_MASK) == SLOT_ATTR_MASK)
        details[slot] = {'present': entry is not None, 'active_bits': active,
                         'attributes': int(entry['attributes']) if entry else None}
        if active:
            chosen.append(slot)
    if len(chosen) != 1:
        raise ValueError(f'Active boot slot is not unique from GPT attributes: {details}')
    return chosen[0], details


def validate_boot_extent(gpt4, slot):
    entries = gpt4['entries']
    name = 'boot_' + slot
    entry = entries.get(name)
    if not entry:
        raise ValueError(f'Active partition {name} is absent')
    if entry['sectors'] != BOOT_SECTORS:
        raise ValueError(f'{name} has {entry["sectors"]} sectors, expected {BOOT_SECTORS}')
    first, last = entry['first_lba'], entry['last_lba']
    if first < gpt4['first_usable_lba'] or last > gpt4['last_usable_lba']:
        raise ValueError(f'{name} extent is outside the GPT usable range')
    for other_name, other in entries.items():
        if other_name == name:
            continue
        if first <= other['last_lba'] and other['first_lba'] <= last:
            raise ValueError(f'{name} overlaps protected partition {other_name}')
    return first, entry['sectors']


def build_transfer_xml(parts):
    tree = ET.Element('data')
    for label, lun, start, count, filename in parts:
        ET.SubElement(tree, 'program', SECTOR_SIZE_IN_BYTES=str(SECTOR),
                      physical_partition_number=str(lun), label=label,
                      start_sector=str(start), num_partition_sectors=str(count),
                      filename=filename, sparse='false')
    return tree


def build_power_xml():
    tree = ET.Element('data')
    ET.SubElement(tree, 'power', DelayInSeconds='0', value='reset')
    return tree


def edl_ports():
    if list_ports is None:
        raise RuntimeError('pyserial is required for hardware operations')
    return list(p for p in list_ports.comports() if (p.vid, p.pid) == VID_EDL)


def cdc_ports():
    if list_ports is None:
        raise RuntimeError('pyserial is required for hardware operations')
    return list(p for p in list_ports.comports() if (p.vid, p.pid) == VID_CDC)


def require_edl(location=None, timeout=0):
    deadline = time.monotonic() + timeout
    while True:
        ports = edl_ports()
        if len(ports) == 1 and (location is None or ports[0].location == location):
            return ports[0]
        if time.monotonic() >= deadline:
            seen = [(p.device, p.location) for p in ports]
            raise RuntimeError(f'Expected one 05c6:9008 on location {location!r}, saw {seen!r}')
        time.sleep(1)


def find_programmer(given):
    candidates = [Path(given)] if given else [DEFAULT_PROGRAMMER,
                  Path('D:/FastBOOT/NX769J/Official/9008/prog_ufs_firehose_sm8650_ddr.elf')]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f'Firehose programmer not found; tried {[str(c) for c in candidates]}')


def find_toolkit(given):
    candidates = [Path(given)] if given else []
    env = os.environ.get('NX769J_TOOLKIT_DIR')
    if env:
        candidates.append(Path(env))
    candidates.append(DEFAULT_TOOLKIT)
    if not given and not env:
        candidates.extend(sorted(Path('D:/FastBOOT/NX769J').glob('*/bin/tool/Win')))
    for candidate in candidates:
        if (candidate / 'QSaharaServer.exe').is_file() and (candidate / 'fh_loader.exe').is_file():
            return candidate
    raise FileNotFoundError(f'Qualcomm toolkit not found; tried {[str(c) for c in candidates]}')


def port_path(port) -> str:
    device = str(port.device)
    return device if device.startswith('\\\\.\\') else '\\\\.\\' + device


def run_tool(toolkit, port, directory, exe, args, marker, timeout, xml=None, create=True):
    directory.mkdir(parents=True, exist_ok=not create)
    log = directory / 'session.log'
    if log.exists():
        raise RuntimeError(f'Refusing to overwrite tool session log: {log}')
    if exe == 'fh_loader.exe':
        argv = ['--port=' + port_path(port), '--memoryname=ufs', '--noprompt',
                '--mainoutputdir=' + str(directory), *args]
    else:
        argv = ['-p', port_path(port), *args]
    if xml is not None:
        request = directory / 'request.xml'
        ET.ElementTree(xml).write(request, encoding='utf-8', xml_declaration=True)
        argv += ['--sendxml=' + str(request)]
    started = time.monotonic()
    print(f'{directory.name}: {exe} ...', flush=True)
    with log.open('xb') as output:
        try:
            result = subprocess.run([str(toolkit / exe), *argv], cwd=directory,
                                    stdout=output, stderr=subprocess.STDOUT,
                                    timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f'{directory.name}: {exe} timed out after {timeout}s; see {log}') from exc
    content = log.read_bytes()
    if result.returncode != 0 or marker not in content:
        tail = content[-1000:].decode('utf-8', errors='replace')
        raise RuntimeError(f'{directory.name}: {exe} failed rc={result.returncode}; see {log}; tail={tail!r}')
    print(f'{directory.name}: OK ({time.monotonic() - started:.1f}s)', flush=True)
    return directory


def attach_and_configure(toolkit, port, programmer, round_dir, *, expected=PROGRAMMER_SHA256):
    # Installers also load this file with spec_from_file_location outside sys.path.
    session = runpy.run_path(str(HERE / 'nx769j_edl_session.py'))
    tools = SimpleNamespace(PROGRAMMER_SHA256=expected, sha256=sha256,
                            edl_ports=edl_ports, run_tool=run_tool)
    return session['attach_and_configure'](tools, toolkit, port, programmer, round_dir,
                                           location=port.location)


def read_partitions(toolkit, port, round_dir, name, parts):
    directory = round_dir / name
    run_tool(toolkit, port, directory, 'fh_loader.exe',
             ['--skip_config', '--convertprogram2read'], ACK, 120,
             build_transfer_xml(parts))
    for label, _, _, count, filename in parts:
        path = directory / filename
        if not path.is_file() or path.stat().st_size != count * SECTOR:
            raise RuntimeError(f'{directory.name}: short read for {label}: {path}')
    return directory


def write_partition(toolkit, port, round_dir, name, image, slot, start, count):
    directory = round_dir / name
    directory.mkdir(parents=True, exist_ok=False)
    staged = directory / 'image.img'
    shutil.copyfile(image, staged)
    if staged.stat().st_size != count * SECTOR:
        raise ValueError('Staged flash image size changed')
    run_tool(toolkit, port, directory, 'fh_loader.exe',
             ['--skip_config', '--search_path=' + str(directory)], ACK, 180,
             build_transfer_xml([(slot, 4, start, count, staged.name)]), create=False)
    return directory


def reset_device(toolkit, port, directory):
    return run_tool(toolkit, port, directory, 'fh_loader.exe',
                    ['--skip_config'], ACK, 20, build_power_xml())


def load_boot_checker():
    path = HERE / 'nx769j-flash-boot.py'
    spec = importlib.util.spec_from_file_location('nx769j_flash_boot', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check_boot_image


def validate_candidate(image: Path, expected_sha=None):
    image = image.resolve()
    if not image.is_file():
        raise FileNotFoundError(str(image))
    if image.stat().st_size != BOOT_BYTES:
        raise ValueError(f'Candidate has {image.stat().st_size} bytes, expected {BOOT_BYTES}')
    load_boot_checker()(image)
    digest = sha256(image)
    if expected_sha and digest != expected_sha.lower():
        raise ValueError(f'Candidate SHA-256 is {digest}, expected {expected_sha.lower()}')
    return digest


def kernel_watchdog(image):
    """Select the collector from the actual XNU menu entry, including older images."""
    from pyfatfs.PyFatFS import PyFatFS
    with image.open('rb') as stream:
        header = stream.read(4096)
        length = struct.unpack_from('<I', header, 8)[0]
        bundle = zlib.decompressobj(31)
        start = 0x2b21000
        limit = start + (128 << 20)
        data = bundle.decompress(stream.read(length), limit + 1)
    if not bundle.eof or len(data) not in (limit, start + (64 << 20)):
        raise ValueError('Unexpected normal boot bundle geometry')
    with tempfile.TemporaryDirectory() as work:
        fat = Path(work) / 'payload.img'
        fat.write_bytes(data[start:])
        with PyFatFS(str(fat), read_only=True) as volume:
            menu = tomllib.loads(volume.readtext('/EFI/UniXNU/unixnu.toml'))
    entry, = [item for item in menu['entry'] if item.get('id') == 'xnu']
    options = [arg for arg in entry['args'].split() if arg.partition('=')[0] == 'nx769j-kick']
    if options and options != ['nx769j-kick=1']:
        raise ValueError('Invalid kernel watchdog selection')
    return bool(options)


def parse_cdc(raw: bytes):
    sys.path.insert(0, str(HERE))
    from nx769j_cdc_boot import BOOT_LEASE, EARLY_MARKER, ObserverText
    from nx769j_cdc_panic import PanicDetector
    parser = ObserverText()
    text = parser.console(raw) + parser.pending
    detector = PanicDetector()
    detector.observe(text)
    fault = detector.reason() or parser.failure
    milestones = list(parser.progress.events.values())
    return {
        'handoff': bool(raw and BOOT_LEASE in raw and EARLY_MARKER in raw),
        'xnu_irq': bool(b'NX769J XNU 24A446 kernel_bootstrap_thread irqs on' in text),
        'springboard': any('SpringBoard PID' in item for item in milestones),
        'backboardd': any('backboardd PID' in item for item in milestones),
        'fault': fault,
        'ui_loop': parser.progress.ui_loop,
        'stage': parser.stage,
        'last': parser.progress.last,
        'ack_count': raw.count(b'NX769J WD ACK '),
        'kernel_watchdog': b'NX769J WD owner=XNU' in text and
                           bool(re.search(rb'NX769J WD kernel beat=[1-9]\d* trip=0 limit_dC=850', text)),
        'milestones': milestones[:80],
        'text': text,
    }


def probe_command(location, raw_path, reboot_path, seconds, thermal_stop_c, final=False, kernel_feed=False):
    cmd = [sys.executable, '-X', 'utf8', '-u', str(PROBE), '--usb-id', '1209:316d',
           '--location', location, '--build', '24A446', '--early', '--seconds', str(seconds)]
    if kernel_feed:
        if not final or reboot_path is not None:
            raise ValueError('A kernel-owned lease requires passive final capture')
        return cmd + ['--out', str(raw_path)]
    cmd += ['--watchdog', '--watchdog-until-fault']
    if not final:
        cmd += ['--edl-on-fault', '--edl-on-ui-loop', '--edl-at-end',
                '--thermal-stop-c', str(thermal_stop_c)]
    if reboot_path is not None:
        cmd += ['--reboot-out', str(reboot_path)]
    cmd += ['--out', str(raw_path)]
    return cmd


def run_probe_loop(toolkit, port, round_dir, capture_seconds, thermal_stop_c):
    location = str(port.location)
    raw_path = round_dir / 'cdc.raw'
    reboot_path = round_dir / 'reboot.cdc'
    probe_log = round_dir / 'probe.log'
    cmd = probe_command(location, raw_path, reboot_path, capture_seconds, thermal_stop_c)
    print('probe: ' + ' '.join(cmd), flush=True)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding='utf-8', errors='replace', bufsize=1)
    lines = queue.Queue()
    collected = []

    def pump():
        with probe_log.open('x', encoding='utf-8') as output:
            for line in proc.stdout:
                output.write(line)
                output.flush()
                collected.append(line)
                lines.put(line)
        lines.put(None)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        banner = lines.get(timeout=30)
    except queue.Empty:
        proc.kill()
        raise RuntimeError(f'Probe did not print its startup banner; see {probe_log}')
    if banner is None:
        proc.wait()
        raise RuntimeError(f'Probe exited before its startup banner; see {probe_log}')
    print(banner, end='', flush=True)
    if 'Waiting for USB serial function 1209:316d' not in banner:
        proc.kill()
        raise RuntimeError(f'Unexpected probe startup banner: {banner!r}')
    try:
        reset_device(toolkit, port, round_dir / 'reset')
        try:
            proc.wait(timeout=capture_seconds + 120)
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            raise RuntimeError(f'Probe exceeded its {capture_seconds + 120}s budget') from exc
        reader.join(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join(timeout=5)
    raw = raw_path.read_bytes() if raw_path.is_file() else b''
    info = parse_cdc(raw)
    standalone_digest = sha256(raw_path) if raw_path.is_file() else None
    standalone = {k: v for k, v in info.items() if k != 'text'}
    standalone.update({
        'raw': str(raw_path),
        'raw_bytes': len(raw),
        'raw_sha256': standalone_digest,
        'probe_exit': proc.returncode,
        'probe_log': str(probe_log),
        'probe_log_lines': [line.rstrip('\n') for line in collected if line.strip()][-40:],
    })
    if raw:
        (round_dir / 'console.log').write_bytes(info['text'])
    write_json(round_dir / 'info.json', standalone)
    return standalone, collected


def wait_for_edl_return(location, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cdc_ports():
            time.sleep(1)
            continue
        ports = edl_ports()
        if len(ports) == 1 and ports[0].location == location:
            return ports[0]
        time.sleep(1)
    seen = [(p.device, p.location) for p in edl_ports()]
    raise RuntimeError(f'Fresh 9008 did not return on {location}; saw {seen}')


def do_round(args, toolkit, programmer, round_dir):
    start_port = require_edl(timeout=args.edl_wait)
    location = str(start_port.location)
    round_dir.mkdir(parents=True, exist_ok=False)
    record = {
        'round': round_dir.name,
        'started_at': utc_now(),
        'usb_location': location,
        'start_port': start_port.device,
        'programmer': str(programmer),
        'programmer_sha256': sha256(programmer),
    }
    record['edl_session'] = attach_and_configure(toolkit, start_port, programmer, round_dir,
                                                 expected=args.programmer_sha256.lower())

    gpt_dir = read_partitions(toolkit, start_port, round_dir, 'geometry',
                              [('PrimaryGPT', 4, 0, 6, 'gpt4.bin')])
    gpt_blob = (gpt_dir / 'gpt4.bin').read_bytes()
    gpt4 = parse_gpt4(gpt_blob)
    slot, slot_details = resolve_active_slot(gpt4)
    start, count = validate_boot_extent(gpt4, slot)
    target = 'boot_' + slot
    record.update({'gpt4_sha256': hashlib.sha256(gpt_blob).hexdigest(),
                   'slot': slot, 'slot_details': slot_details,
                   'partition': target, 'lun': 4, 'start_sector': start,
                   'sectors': count})
    print(f'GPT4 slot={slot} partition={target} start={start} sectors={count}', flush=True)

    misc = gpt4['entries'].get('misc')
    if misc and misc['sectors'] >= 1:
        misc_dir = read_partitions(toolkit, start_port, round_dir, 'misc',
                                   [('misc', 4, misc['first_lba'], 1, 'misc.lba0.bin')])
        record['misc_lba0_sha256'] = sha256(misc_dir / 'misc.lba0.bin')

    backup_dir = read_partitions(toolkit, start_port, round_dir, 'backup',
                                 [(target, 4, start, count, 'boot-before.img')])
    backup = backup_dir / 'boot-before.img'
    backup_sha = sha256(backup)
    record['backup_sha256'] = backup_sha
    print(f'backup {target} sha256={backup_sha}', flush=True)

    candidate_sha = validate_candidate(args.image, args.expected_sha256)
    record['candidate'] = str(args.image.resolve())
    record['candidate_sha256'] = candidate_sha
    try:
        write_partition(toolkit, start_port, round_dir, 'install', args.image,
                        target, start, count)
        readback_dir = read_partitions(toolkit, start_port, round_dir, 'readback',
                                       [(target, 4, start, count, 'boot-after.img')])
        readback_sha = sha256(readback_dir / 'boot-after.img')
        record['readback_sha256'] = readback_sha
        if readback_sha != candidate_sha:
            raise RuntimeError(f'Readback mismatch: {readback_sha} != {candidate_sha}')
    except Exception as error:
        record['error'] = str(error)
        try:
            restore_dir = write_partition(toolkit, start_port, round_dir, 'rollback',
                                          backup, target, start, count)
            restored_dir = read_partitions(toolkit, start_port, round_dir, 'rollback-read',
                                           [(target, 4, start, count, 'boot-restored.img')])
            restored_sha = sha256(restored_dir / 'boot-restored.img')
            record['rollback_sha256'] = restored_sha
            record['rollback_ok'] = restored_sha == backup_sha
        except Exception as rollback_error:
            record['rollback_ok'] = False
            record['rollback_error'] = str(rollback_error)
        record['finished_at'] = utc_now()
        write_json(round_dir / 'round.json', record)
        raise RuntimeError(f'Flash verification failed; rollback_ok={record.get("rollback_ok")}; see {round_dir}') from error
    print(f'readback {target} sha256={readback_sha} matches candidate', flush=True)

    info, probe_lines = run_probe_loop(toolkit, start_port, round_dir,
                                       args.capture_seconds, args.thermal_stop_c)
    returned = wait_for_edl_return(location, args.edl_wait)
    record['returned_port'] = returned.device
    record['returned_location'] = returned.location
    record['returned_evidence'] = [line.strip() for line in probe_lines
                                   if '05c6:9008 on USB' in line or 'Fresh EDL' in line]
    record['info'] = info
    record['passed'] = bool(info['handoff'] and info['xnu_irq'] and not info['fault']
                            and not info['ui_loop'] and info['probe_exit'] == 0
                            and returned.location == location)
    record['finished_at'] = utc_now()
    write_json(round_dir / 'round.json', record)
    if not record['passed']:
        raise RuntimeError(f'Round {round_dir.name} did not pass; see {round_dir / "round.json"}')
    print(f'{round_dir.name}: PASS handoff=1 xnu_irq=1 springboard={int(info["springboard"])} returned_9008=1', flush=True)
    return record


def run_final_boot(args, toolkit, programmer, round_dir):
    """Flash the verified image and leave one detached CDC collector running."""
    start_port = require_edl(timeout=args.edl_wait)
    location = str(start_port.location)
    round_dir.mkdir(parents=True, exist_ok=False)
    session = attach_and_configure(toolkit, start_port, programmer, round_dir,
                                   expected=args.programmer_sha256.lower())
    gpt_dir = read_partitions(toolkit, start_port, round_dir, 'geometry',
                              [('PrimaryGPT', 4, 0, 6, 'gpt4.bin')])
    gpt4 = parse_gpt4((gpt_dir / 'gpt4.bin').read_bytes())
    slot, _ = resolve_active_slot(gpt4)
    start, count = validate_boot_extent(gpt4, slot)
    target = 'boot_' + slot
    backup_dir = read_partitions(toolkit, start_port, round_dir, 'backup',
                                 [(target, 4, start, count, 'boot-before.img')])
    backup = backup_dir / 'boot-before.img'
    backup_sha = sha256(backup)
    candidate_sha = validate_candidate(args.image, args.expected_sha256)
    try:
        write_partition(toolkit, start_port, round_dir, 'install', args.image, target, start, count)
        readback_dir = read_partitions(toolkit, start_port, round_dir, 'readback',
                                       [(target, 4, start, count, 'boot-after.img')])
        readback_sha = sha256(readback_dir / 'boot-after.img')
        if readback_sha != candidate_sha:
            raise RuntimeError(f'Readback mismatch: {readback_sha} != {candidate_sha}')
    except Exception as error:
        record = {'slot': slot, 'partition': target, 'backup_sha256': backup_sha,
                  'candidate_sha256': candidate_sha, 'error': str(error)}
        try:
            write_partition(toolkit, start_port, round_dir, 'rollback', backup, target, start, count)
            restored_dir = read_partitions(toolkit, start_port, round_dir, 'rollback-read',
                                           [(target, 4, start, count, 'boot-restored.img')])
            restored_sha = sha256(restored_dir / 'boot-restored.img')
            record['rollback_sha256'] = restored_sha
            record['rollback_ok'] = restored_sha == backup_sha
        except Exception as rollback_error:
            record['rollback_ok'] = False
            record['rollback_error'] = str(rollback_error)
        write_json(round_dir / 'final.json', record)
        raise RuntimeError('Final readback failed; no reset was sent') from error
    raw_path = round_dir / 'cdc.raw'
    probe_log = round_dir / 'probe.log'
    cmd = probe_command(location, raw_path, None, args.final_seconds,
                        args.thermal_stop_c, final=True, kernel_feed=args.kernel_feed)
    print('final probe: ' + ' '.join(cmd), flush=True)
    creation = 0
    if os.name == 'nt':
        creation = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    output = probe_log.open('xb')
    def read_probe_log():
        try:
            return probe_log.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return ''
    proc = subprocess.Popen(cmd, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=creation) if creation else subprocess.Popen(
                                cmd, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    output.close()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if 'Waiting for USB serial function 1209:316d' in read_probe_log():
            break
        if proc.poll() is not None:
            raise RuntimeError(f'Final probe exited before its banner; see {probe_log}')
        time.sleep(0.5)
    else:
        proc.kill()
        raise RuntimeError(f'Final probe did not announce its wait; see {probe_log}')
    reset_device(toolkit, start_port, round_dir / 'reset')
    deadline = time.monotonic() + args.final_wait_seconds
    info = None
    while time.monotonic() < deadline:
        raw = raw_path.read_bytes() if raw_path.is_file() else b''
        if raw:
            info = parse_cdc(raw)
            if info['fault'] or info['ui_loop']:
                break
            if (info['handoff'] and info['xnu_irq'] and info['springboard']
                    and (not args.kernel_feed or info['kernel_watchdog'])):
                break
        if proc.poll() is not None:
            raise RuntimeError(f'Final probe exited early rc={proc.returncode}; see {probe_log}')
        time.sleep(2)
    if info is None:
        info = parse_cdc(raw_path.read_bytes() if raw_path.is_file() else b'')
    record = {
        'partition': target, 'slot': slot, 'backup_sha256': backup_sha, 'edl_session': session,
        'candidate_sha256': candidate_sha, 'readback_sha256': readback_sha,
        'usb_location': location, 'probe_pid': proc.pid, 'probe_log': str(probe_log),
        'raw': str(raw_path), 'cdc_edl_sent': False,
        'kernel_watchdog': info['kernel_watchdog'], 'host_feed': not args.kernel_feed,
        'handoff': info['handoff'], 'xnu_irq': info['xnu_irq'],
        'springboard': info['springboard'], 'backboardd': info['backboardd'],
        'fault': info['fault'], 'ui_loop': info['ui_loop'],
        'last': info['last'], 'milestones': info['milestones'][:80],
        'probe_alive': proc.poll() is None, 'finished_at': utc_now(),
    }
    write_json(round_dir / 'final.json', record)
    if not (record['handoff'] and record['xnu_irq'] and record['springboard'] and not record['fault'] and not record['ui_loop']
            and (not args.kernel_feed or record['kernel_watchdog'])):
        raise RuntimeError(f'Final boot did not reach iOS27 UI; see {round_dir / "final.json"}')
    print(f'final: PASS pid={proc.pid} handoff=1 xnu_irq=1 springboard=1 no EDL sent', flush=True)
    return record


def selftest():
    # Synthetic six-sector LUN4 GPT with distinct boot_a/boot_b attributes.
    def make_gpt(boot_a_attrs, boot_b_attrs):
        blob = bytearray(6 * SECTOR)
        header = bytearray(92)
        header[:8] = b'EFI PART'
        first_usable, last_usable = 34, 1_000_000
        struct.pack_into('<QQQQ', header, 24, 1, 0, first_usable, last_usable)
        table = bytearray(128 * 128)
        def row(index, name, first, last, attrs):
            base = index * 128
            table[base:base + 16] = bytes([index + 1]) * 16
            struct.pack_into('<QQQ', table, base + 32, first, last, attrs)
            encoded = name.encode('utf-16le')
            table[base + 56:base + 56 + len(encoded)] = encoded
        row(0, 'boot_a', 112006, 136581, boot_a_attrs)
        row(1, 'boot_b', 462810, 487385, boot_b_attrs)
        row(2, 'misc', 100, 107, 0)
        entries_crc = zlib.crc32(table)
        struct.pack_into('<QIII', header, 72, 2, 128, 128, entries_crc)
        header[16:20] = b'\0\0\0\0'
        struct.pack_into('<I', header, 16, zlib.crc32(header))
        blob[4096:4096 + 92] = header
        blob[8192:8192 + len(table)] = table
        return bytes(blob)
    a_attrs = ((1 << 48) | (1 << 49) | (1 << 50) | (1 << 52) | (1 << 53) | (1 << 54) | (1 << 60))
    b_attrs = (1 << 60)
    gpt = parse_gpt4(make_gpt(a_attrs, b_attrs))
    assert resolve_active_slot(gpt)[0] == 'a'
    assert validate_boot_extent(gpt, 'a') == (112006, BOOT_SECTORS)
    swapped = parse_gpt4(make_gpt(b_attrs, a_attrs))
    assert resolve_active_slot(swapped)[0] == 'b'
    try:
        resolve_active_slot(parse_gpt4(make_gpt(b_attrs, b_attrs)))
    except ValueError:
        pass
    else:
        raise AssertionError('ambiguous GPT did not fail closed')
    tree = build_transfer_xml([('boot_a', 4, 112006, BOOT_SECTORS, 'boot.img')])
    program = tree.find('program')
    assert program is not None and program.get('label') == 'boot_a' and program.get('start_sector') == '112006'
    assert build_power_xml().find('power').get('value') == 'reset'
    sample = (b'NX769J DARWINBOOT 24A446 ExitBootServices OK cpu=1\n'
              b'NX769J XNU 24A446 kernel_bootstrap_thread irqs on\n')
    # Keep the selftest independent of the larger CDC modules.
    assert b'NX769J DARWINBOOT 24A446' in sample and b'kernel_bootstrap_thread irqs on' in sample
    final_cmd = probe_command('1-2.2', Path('raw'), None, 86400, 70, final=True)
    assert '--thermal-stop-c' not in final_cmd and '--edl-at-end' not in final_cmd
    passive = probe_command('1-2.2', Path('raw'), None, 86400, 85, final=True, kernel_feed=True)
    assert '--early' in passive and '--out' in passive
    assert not any(a.startswith(('--watchdog', '--edl-', '--thermal-stop')) for a in passive)
    round_cmd = probe_command('1-2.2', Path('raw'), None, 415, 70)
    assert '--edl-at-end' in round_cmd and '--thermal-stop-c' in round_cmd
    print('selftest ok')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, help='96 MiB complete boot_a/boot_b Android v4 image')
    parser.add_argument('--rounds', type=int, default=1)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--programmer', type=Path)
    parser.add_argument('--programmer-sha256', default=PROGRAMMER_SHA256)
    parser.add_argument('--toolkit', type=Path)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--capture-seconds', type=int, default=415)
    parser.add_argument('--final-seconds', type=int, default=86400)
    parser.add_argument('--final-wait-seconds', type=int, default=480)
    parser.add_argument('--thermal-stop-c', type=int, default=85, help='stop temperature for host-supervised rounds')
    parser.add_argument('--edl-wait', type=int, default=20)
    parser.add_argument('--final-boot', action='store_true',
                        help='leave iOS running with a detached CDC collector')
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if args.selftest:
        selftest()
        return
    if not args.image:
        parser.error('--image is required unless --selftest is used')
    if args.rounds < 1:
        parser.error('--rounds must be positive')
    validate_candidate(args.image, args.expected_sha256)
    args.kernel_feed = kernel_watchdog(args.image)
    if args.kernel_feed:
        if args.rounds != 1:
            parser.error('A kernel-fed image stays in iOS after a single boot')
        args.final_boot = True
    programmer = find_programmer(args.programmer)
    programmer_sha = sha256(programmer)
    if programmer_sha != args.programmer_sha256.lower():
        raise SystemExit(f'Unexpected Firehose programmer SHA-256: {programmer_sha}')
    toolkit = find_toolkit(args.toolkit)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    out = (args.out or (REPO / 'out' / 'sm8650-loop' / f'hw-{stamp}')).resolve()
    out.mkdir(parents=True, exist_ok=True)
    print(f'programmer={programmer} sha256={programmer_sha}', flush=True)
    print(f'toolkit={toolkit}', flush=True)
    print(f'output={out}', flush=True)
    summary = {'started_at': utc_now(), 'programmer_sha256': programmer_sha,
               'image': str(args.image.resolve()), 'rounds': [], 'final_boot': args.final_boot}
    try:
        if args.final_boot:
            summary['final'] = run_final_boot(args, toolkit, programmer, out / 'final')
        else:
            for index in range(1, args.rounds + 1):
                record = do_round(args, toolkit, programmer, out / f'round-{index:02d}')
                summary['rounds'].append(record)
        summary['passed'] = True
    except Exception as error:
        summary['passed'] = False
        summary['error'] = str(error)
        raise
    finally:
        summary['finished_at'] = utc_now()
        write_json(out / 'summary.json', summary)


if __name__ == '__main__':
    main()
