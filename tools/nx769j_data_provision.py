#!/usr/bin/env python3
"""Provision the NX769J APFS Data window through the validated EDL workflow.

The default mode is a host-only dry run. It validates the DBRDISK1 image,
checks its APFS Data UUID, reconstructs the logical SHA-256, and writes the
Firehose XML. Device access requires --execute. A real transaction accepts only
one 05c6:9008 interface on COM10 at USB location 1-2.2, backs up the existing
first and last Data sectors unless an explicit backup waiver is selected,
programs the four-GiB logical stream, and hashes a fresh full readback. It never
sends a reset request.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import tomllib
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

REPO = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = REPO / 'scripts' / 'nx769j-9008-loop.py'
BOARD_PATH = REPO / 'board.toml'

DEFAULT_DBR = Path(r'D:\Unixnu-build\out\r38-data\data.dbr')
DEFAULT_DBR_SHA256 = '630404bf839e01bbebd280a646e667194e57783cecd1cba2f38750d558e92cd9'
DEFAULT_VOLUME_UUID = '8B08A137-2902-40D5-8DC1-44B8F570ABB8'
DEFAULT_TOOLKIT = Path(r'D:\FastBOOT\NX769J\中兴家族工具箱1.2.4-beta3\bin\tool\Win')
DEFAULT_PROGRAMMER = Path(r'D:\FastBOOT\NX769J\HyperOS4\Firmware\Firmware\prog_ufs_firehose_sm8650_ddr.elf')
PROGRAMMER_SHA256 = '01e4f38fd9ffff2056baffde8123ebe966feb6279f2be71bf831729ba66954d9'

DBR_MAGIC = b'DBRDISK1'
DBR_VERSION = 1
SECTOR_BYTES = 4096
LOGICAL_BYTES = 4 << 30
LUN = 0
START_LBA = 120856320
SECTOR_COUNT = LOGICAL_BYTES // SECTOR_BYTES
UUID_OFFSET = 0xf0
APFS_ROLE_OFFSET = 0x3c4
APFS_ROLE_DATA = 1 << 6
MAX_EXTENTS = 65536
HASH_CHUNK = 1 << 20

EDL_DEVICE = 'COM10'
EDL_VID_PID = (0x05C6, 0x9008)
EDL_LOCATION = '1-2.2'
BACKUP_MODES = ('required', 'skip')
PROGRAM_TIMEOUT = 7200
READBACK_TIMEOUT = 7200


class ProvisionError(RuntimeError):
    """A transaction error that must stop before the next state change."""


class ValidationError(ProvisionError):
    """Input or geometry validation failed."""


class DeviceIdentityError(ProvisionError):
    """The requested EDL interface is absent or is not the exact target."""


class ReadbackError(ProvisionError):
    """A readback is missing, stale, incomplete, or does not match."""


@dataclass(frozen=True)
class Extent:
    logical_offset: int
    length: int
    payload_offset: int

    @property
    def logical_end(self) -> int:
        return self.logical_offset + self.length

    @property
    def payload_end(self) -> int:
        return self.payload_offset + self.length


@dataclass(frozen=True)
class ApfsCopy:
    logical_offset: int
    role: int
    checksum: int


@dataclass(frozen=True)
class DbrImage:
    path: Path
    file_sha256: str
    raw: bytes
    page_size: int
    logical_size: int
    extents: tuple[Extent, ...]
    apfs_copies: tuple[ApfsCopy, ...]
    volume_uuid: str

    @property
    def resident_bytes(self) -> int:
        return sum(item.length for item in self.extents)

    @property
    def zero_bytes(self) -> int:
        return self.logical_size - self.resident_bytes


@dataclass(frozen=True)
class BoardGeometry:
    board_path: Path
    first_lba: int
    last_lba: int
    data_bytes: int
    sector_bytes: int
    data_start_lba: int
    target_lba: int
    target_count: int
    target_bytes: int

    def as_dict(self) -> dict[str, Any]:
        return {
            'board': str(self.board_path),
            'unixnu': {
                'first_lba': self.first_lba,
                'last_lba': self.last_lba,
                'sector_bytes': self.sector_bytes,
                'data_bytes': self.data_bytes,
                'data_start_lba': self.data_start_lba,
            },
            'target': {
                'lun': LUN,
                'start_lba': self.target_lba,
                'sector_count': self.target_count,
                'sector_bytes': self.sector_bytes,
                'bytes': self.target_bytes,
                'last_lba': self.target_lba + self.target_count - 1,
            },
        }


@dataclass(frozen=True)
class EdlIdentity:
    device: str
    vid: int
    pid: int
    location: str
    hwid: str

    def as_dict(self) -> dict[str, Any]:
        return {
            'device': self.device,
            'vid_pid': f'{self.vid:04x}:{self.pid:04x}',
            'location': self.location,
            'hwid': self.hwid,
        }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(HASH_CHUNK), b''):
            digest.update(block)
    return digest.hexdigest()


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, indent=2, sort_keys=True) + '\n'
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def fold(value: int) -> int:
    mask = 0xffffffff
    value = (value & mask) + (value >> 32)
    value = (value & mask) + (value >> 32)
    if value >= mask:
        value -= mask
    return value


def fletcher64(data: bytes | bytearray | memoryview) -> int:
    """Return the APFS Fletcher-64 value, excluding the checksum field."""
    mask = 0xffffffff
    sum1 = 0
    sum2 = 0
    words = len(data) // 4
    for index in range(words):
        offset = index * 4
        sum1 += int.from_bytes(data[offset:offset + 4], 'little')
        sum2 += sum1
        if (index + 1) % 512 == 0:
            sum1 = fold(sum1)
            sum2 = fold(sum2)
    sum1 = fold(sum1)
    sum2 = fold(sum2)
    check1 = mask - fold(sum1 + sum2)
    check2 = mask - fold(sum1 + check1)
    return (check2 << 32) | check1


def uuid_bytes(value: str) -> bytes:
    try:
        return uuid.UUID(value).bytes
    except (ValueError, AttributeError) as error:
        raise ValidationError(f'invalid APFS volume UUID: {value!r}') from error


def parse_dbr(path: Path, *, expected_file_sha256: str | None = DEFAULT_DBR_SHA256,
              expected_volume_uuid: str = DEFAULT_VOLUME_UUID,
              expected_logical_size: int = LOGICAL_BYTES) -> DbrImage:
    path = path.resolve()
    if not path.is_file():
        raise ValidationError(f'DBR input is absent: {path}')
    raw = path.read_bytes()
    if len(raw) < 32:
        raise ValidationError('DBR is shorter than its 32-byte header')
    digest = hashlib.sha256(raw).hexdigest()
    if expected_file_sha256 is not None and digest != expected_file_sha256.lower():
        raise ValidationError(f'DBR SHA-256 is {digest}, expected {expected_file_sha256.lower()}')
    magic, version, page_size, logical_size, count = struct.unpack_from('<8sIIQQ', raw, 0)
    if magic != DBR_MAGIC or version != DBR_VERSION:
        raise ValidationError(f'unsupported DBR header {magic!r} version {version}')
    if page_size != SECTOR_BYTES:
        raise ValidationError(f'DBR page size is {page_size}, expected {SECTOR_BYTES}')
    if logical_size != expected_logical_size:
        raise ValidationError(f'DBR logical size is {logical_size}, expected {expected_logical_size}')
    if count == 0 or count > MAX_EXTENTS:
        raise ValidationError(f'DBR extent count {count} is outside 1..{MAX_EXTENTS}')
    table_end = 32 + count * 16
    if table_end > len(raw):
        raise ValidationError('DBR extent table exceeds the input')
    cursor = table_end
    previous_end = 0
    extents: list[Extent] = []
    for index in range(count):
        logical_offset, length = struct.unpack_from('<QQ', raw, 32 + index * 16)
        if length == 0:
            raise ValidationError(f'DBR extent {index} is empty')
        if logical_offset < previous_end:
            raise ValidationError(f'DBR extent {index} overlaps or reorders logical data')
        if (logical_offset % SECTOR_BYTES) or (length % SECTOR_BYTES):
            raise ValidationError(f'DBR extent {index} is not 4096-byte aligned')
        if logical_offset > logical_size or length > logical_size - logical_offset:
            raise ValidationError(f'DBR extent {index} escapes the logical stream')
        if length > len(raw) - cursor:
            raise ValidationError(f'DBR extent {index} payload escapes the input')
        extent = Extent(logical_offset, length, cursor)
        extents.append(extent)
        previous_end = extent.logical_end
        cursor = extent.payload_end
    if cursor != len(raw):
        raise ValidationError('DBR has trailing bytes after its extent payloads')

    wanted = uuid_bytes(expected_volume_uuid)
    copies: list[ApfsCopy] = []
    view = memoryview(raw)
    for extent in extents:
        for within in range(0, extent.length, SECTOR_BYTES):
            block = view[extent.payload_offset + within:
                         extent.payload_offset + within + SECTOR_BYTES]
            if len(block) != SECTOR_BYTES or block[32:36] != b'APSB':
                continue
            if bytes(block[UUID_OFFSET:UUID_OFFSET + 16]) != wanted:
                continue
            stored = struct.unpack_from('<Q', block, 0)[0]
            actual = fletcher64(block[8:])
            if stored != actual:
                raise ValidationError(
                    f'APFS volume checksum mismatch at logical offset '
                    f'{extent.logical_offset + within}: {stored:#x} != {actual:#x}')
            role = struct.unpack_from('<H', block, APFS_ROLE_OFFSET)[0]
            if role != APFS_ROLE_DATA:
                raise ValidationError(
                    f'APFS UUID copy at logical offset {extent.logical_offset + within} '
                    f'has role {role:#x}, expected Data role {APFS_ROLE_DATA:#x}')
            copies.append(ApfsCopy(extent.logical_offset + within, role, stored))
    if not copies:
        raise ValidationError(f'no resident APSB block carries APFS volume UUID {expected_volume_uuid}')
    return DbrImage(path, digest, raw, page_size, logical_size, tuple(extents), tuple(copies),
                    str(uuid.UUID(expected_volume_uuid)).upper())

def validate_board_geometry(board_path: Path = BOARD_PATH, *, target_lba: int = START_LBA,
                            target_count: int = SECTOR_COUNT) -> BoardGeometry:
    with board_path.open('rb') as stream:
        board = tomllib.load(stream)
    table = board.get('userdata')
    if not isinstance(table, dict):
        raise ValidationError('board.toml has no [userdata] geometry table')
    values = (table.get('first_lba'), table.get('last_lba'), table.get('lba_bytes'),
              table.get('data_bytes'))
    if not all(isinstance(value, int) and value > 0 for value in values):
        raise ValidationError('[userdata] needs positive first_lba, last_lba, lba_bytes and data_bytes')
    first_lba, last_lba, sector_bytes, data_bytes = values
    if sector_bytes != SECTOR_BYTES:
        raise ValidationError(f'unixnu sector size is {sector_bytes}, expected {SECTOR_BYTES}')
    if first_lba >= last_lba:
        raise ValidationError('unixnu GPT range is empty')
    capacity_bytes = (last_lba - first_lba + 1) * sector_bytes
    if data_bytes >= capacity_bytes:
        raise ValidationError('Data reservation does not leave an OS/SystemOS prefix')
    if (capacity_bytes - data_bytes) % sector_bytes:
        raise ValidationError('Data reservation is not sector aligned')
    data_start = first_lba + (capacity_bytes - data_bytes) // sector_bytes
    if target_lba != data_start:
        raise ValidationError(f'Data target starts at {target_lba}, board reserves {data_start}')
    if target_count <= 0:
        raise ValidationError('Data target sector count must be positive')
    target_end = target_lba + target_count - 1
    if target_lba < first_lba or target_end > last_lba:
        raise ValidationError('Data target escapes the unixnu GPT range')
    target_bytes = target_count * sector_bytes
    if target_bytes > data_bytes:
        raise ValidationError('Data target is larger than the board Data reservation')
    if target_bytes != LOGICAL_BYTES:
        raise ValidationError(f'Data target is {target_bytes} bytes, expected {LOGICAL_BYTES}')
    return BoardGeometry(board_path.resolve(), first_lba, last_lba, data_bytes, sector_bytes,
                         data_start, target_lba, target_count, target_bytes)


def logical_sha256(image: DbrImage, chunk_size: int = HASH_CHUNK) -> str:
    if chunk_size <= 0:
        raise ValueError('hash chunk size must be positive')
    digest = hashlib.sha256()
    zero = bytes(min(chunk_size, HASH_CHUNK))
    cursor = 0
    view = memoryview(image.raw)
    for extent in image.extents:
        gap = extent.logical_offset - cursor
        while gap:
            amount = min(gap, len(zero))
            digest.update(zero[:amount])
            gap -= amount
        digest.update(view[extent.payload_offset:extent.payload_end])
        cursor = extent.logical_end
    gap = image.logical_size - cursor
    while gap:
        amount = min(gap, len(zero))
        digest.update(zero[:amount])
        gap -= amount
    return digest.hexdigest()


def materialize_logical_stream(image: DbrImage, output: Path) -> dict[str, Any]:
    output = output.resolve()
    if output.exists():
        raise ValidationError(f'logical stream output already exists: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    view = memoryview(image.raw)
    try:
        with output.open('xb') as stream:
            stream.truncate(image.logical_size)
            for extent in image.extents:
                stream.seek(extent.logical_offset)
                stream.write(view[extent.payload_offset:extent.payload_end])
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        try:
            output.unlink()
        except FileNotFoundError:
            pass
        raise
    size = output.stat().st_size
    if size != image.logical_size:
        raise ValidationError(f'logical stream is {size} bytes, expected {image.logical_size}')
    digest = sha256_file(output)
    return {'path': str(output), 'bytes': size, 'sha256': digest}


def transfer_xml(*, start_lba: int, sector_count: int, filename: str,
                 label: str = 'Data') -> ET.ElementTree:
    root = ET.Element('data')
    ET.SubElement(
        root,
        'program',
        SECTOR_SIZE_IN_BYTES=str(SECTOR_BYTES),
        num_partition_sectors=str(sector_count),
        physical_partition_number=str(LUN),
        start_sector=str(start_lba),
        filename=filename,
        label=label,
        sparse='false',
    )
    return ET.ElementTree(root)


def write_xml(path: Path, tree: ET.ElementTree) -> str:
    if path.exists():
        raise ValidationError(f'XML output already exists: {path}')
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space='  ')
    tree.write(path, encoding='utf-8', xml_declaration=True, short_empty_elements=True)
    with path.open('ab') as stream:
        stream.write(b'\n')
    return sha256_file(path)


def normalize_device(value: str) -> str:
    text = str(value).strip().upper()
    if text.startswith('\\\\.\\'):
        text = text[4:]
    return text


def require_exact_edl(ports: Iterable[Any] | None = None, *, timeout: float = 0.0
                      ) -> EdlIdentity:
    """Return the one target EDL interface or fail without opening it."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if ports is None:
            try:
                from serial.tools import list_ports
            except ImportError as error:
                raise DeviceIdentityError('pyserial is required for an execute transaction') from error
            available = list(list_ports.comports())
        else:
            available = list(ports)
        matches = [port for port in available
                   if (getattr(port, 'vid', None), getattr(port, 'pid', None)) == EDL_VID_PID]
        seen = [(str(getattr(port, 'device', '?')), getattr(port, 'location', None))
                for port in matches]
        if len(matches) != 1:
            if time.monotonic() >= deadline:
                raise DeviceIdentityError(
                    f'expected exactly one 05c6:9008 interface, saw {seen!r}')
            time.sleep(0.25)
            continue
        port = matches[0]
        device = normalize_device(getattr(port, 'device', ''))
        location = str(getattr(port, 'location', ''))
        if device != EDL_DEVICE or location != EDL_LOCATION:
            raise DeviceIdentityError(
                f'EDL identity is {device} at {location}, expected {EDL_DEVICE} at {EDL_LOCATION}')
        return EdlIdentity(device, port.vid, port.pid, location, str(getattr(port, 'hwid', '')))


def resolve_toolkit(path: Path | None) -> Path:
    candidates = [path] if path else []
    if not path and os.environ.get('NX769J_TOOLKIT_DIR'):
        candidates.append(Path(os.environ['NX769J_TOOLKIT_DIR']))
    if not path:
        candidates.append(DEFAULT_TOOLKIT)
    for candidate in candidates:
        if candidate is None:
            continue
        candidate = candidate.resolve()
        if (candidate / 'QSaharaServer.exe').is_file() and (candidate / 'fh_loader.exe').is_file():
            return candidate
    raise ValidationError(f'Qualcomm QSahara/fh_loader toolkit was not found: {[str(c) for c in candidates]}')


def resolve_programmer(path: Path | None) -> tuple[Path, str]:
    candidate = (path or DEFAULT_PROGRAMMER).resolve()
    if not candidate.is_file():
        raise ValidationError(f'Firehose programmer is absent: {candidate}')
    digest = sha256_file(candidate)
    if digest != PROGRAMMER_SHA256:
        raise ValidationError(f'Firehose programmer SHA-256 is {digest}, expected {PROGRAMMER_SHA256}')
    return candidate, digest


def load_workflow() -> dict[str, Any]:
    spec = importlib.util.spec_from_file_location('nx769j_validated_9008_workflow', WORKFLOW_PATH)
    if spec is None or spec.loader is None:
        raise ProvisionError(f'cannot load validated workflow: {WORKFLOW_PATH}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {
        'attach_and_configure': module.attach_and_configure,
        'read_partitions': module.read_partitions,
        'run_tool': module.run_tool,
        'build_transfer_xml': module.build_transfer_xml,
        'ACK': module.ACK,
    }


def validate_readback_artifact(path: Path, *, expected_size: int, started_ns: int) -> dict[str, Any]:
    path = path.resolve()
    if path.is_symlink() or not path.is_file():
        raise ReadbackError(f'readback file is absent: {path}')
    stat = path.stat()
    if stat.st_size != expected_size:
        raise ReadbackError(f'readback is {stat.st_size} bytes, expected {expected_size}')
    if stat.st_mtime_ns < started_ns:
        raise ReadbackError('readback predates this transaction and is stale')
    return {'path': str(path), 'bytes': stat.st_size, 'mtime_ns': stat.st_mtime_ns}


def compare_readback(path: Path, expected_sha256: str) -> dict[str, Any]:
    actual = sha256_file(path)
    if actual != expected_sha256.lower():
        raise ReadbackError(f'readback SHA-256 is {actual}, expected {expected_sha256.lower()}')
    return {'path': str(path), 'sha256': actual, 'matched': True}


def metadata_record(directory: Path) -> dict[str, Any]:
    first = directory / 'data-first.bin'
    last = directory / 'data-last.bin'
    for path in (first, last):
        if not path.is_file() or path.stat().st_size != SECTOR_BYTES:
            raise ReadbackError(f'metadata backup is incomplete: {path}')
    first_bytes = first.read_bytes()
    last_bytes = last.read_bytes()
    return {
        'status': 'saved',
        'first': {'path': str(first), 'sha256': hashlib.sha256(first_bytes).hexdigest()},
        'last': {'path': str(last), 'sha256': hashlib.sha256(last_bytes).hexdigest()},
        'combined_sha256': hashlib.sha256(first_bytes + last_bytes).hexdigest(),
    }


def command_plan(toolkit: Path, programmer: Path, logical: Path, backup_mode: str) -> dict[str, Any]:
    port = r'\\.\COM10'
    backup = None
    if backup_mode == 'required':
        backup = [
            str(toolkit / 'fh_loader.exe'),
            f'--port={port}', '--memoryname=ufs', '--noprompt', '--skip_config',
            '--convertprogram2read', '--sendxml=backup.xml',
        ]
    return {
        'device_gate': {'device': EDL_DEVICE, 'vid_pid': '05c6:9008', 'location': EDL_LOCATION},
        'sahara': [
            str(toolkit / 'QSaharaServer.exe'), '-p', port, '-t', '8',
            '-s', f'13:{programmer}',
        ],
        'configure': [
            str(toolkit / 'fh_loader.exe'), f'--port={port}', '--memoryname=ufs',
            '--noprompt', '--configure',
        ],
        'backup_first_last': backup,
        'program': [
            str(toolkit / 'fh_loader.exe'), f'--port={port}', '--memoryname=ufs',
            '--noprompt', '--skip_config', f'--search_path={logical.parent}',
            '--sendxml=program.xml',
        ],
        'readback': [
            str(toolkit / 'fh_loader.exe'), f'--port={port}', '--memoryname=ufs',
            '--noprompt', '--skip_config', '--convertprogram2read',
            '--sendxml=readback.xml',
        ],
        'automatic_reset': False,
    }


def make_plan(args: argparse.Namespace, geometry: BoardGeometry, image: DbrImage,
              logical_sha256: str, output: Path) -> dict[str, Any]:
    toolkit = args.toolkit.resolve() if args.toolkit else DEFAULT_TOOLKIT
    programmer = args.programmer.resolve() if args.programmer else DEFAULT_PROGRAMMER
    return {
        'schema_version': 1,
        'created_at': utc_now(),
        'mode': 'execute' if args.execute else 'dry-run',
        'input': {
            'path': str(image.path),
            'file_sha256': image.file_sha256,
            'logical_sha256': logical_sha256,
            'logical_bytes': image.logical_size,
            'encoded_bytes': len(image.raw),
            'resident_bytes': image.resident_bytes,
            'zero_bytes': image.zero_bytes,
            'extent_count': len(image.extents),
            'volume_uuid': image.volume_uuid,
            'apfs_data_copies': [
                {'logical_offset': copy.logical_offset, 'role': copy.role,
                 'fletcher64': f'{copy.checksum:016x}'}
                for copy in image.apfs_copies
            ],
        },
        'geometry': geometry.as_dict(),
        'output': str(output),
        'backup_mode': args.backup_mode,
        'commands': command_plan(toolkit, programmer, output / 'logical.img', args.backup_mode),
        'safety': {
            'default_mode': 'dry-run',
            'device_opened': False,
            'automatic_reset': False,
            'readback_required': True,
            'exact_edl_identity_required_for_write': True,
        },
    }


def append_transaction(transaction: dict[str, Any], phase: str, status: str,
                       details: dict[str, Any] | None = None) -> None:
    transaction['phase'] = phase
    transaction['status'] = status
    transaction['updated_at'] = utc_now()
    transaction.setdefault('phases', []).append({
        'phase': phase,
        'status': status,
        'at': transaction['updated_at'],
        'details': details or {},
    })

def execute_transaction(*, args: argparse.Namespace, image: DbrImage, geometry: BoardGeometry,
                        logical_sha256: str, output: Path, program_xml: Path,
                        readback_xml: Path, transaction: dict[str, Any]) -> dict[str, Any]:
    if os.name != 'nt':
        raise ProvisionError('execute mode requires Windows')
    toolkit = resolve_toolkit(args.toolkit)
    programmer, programmer_sha = resolve_programmer(args.programmer)
    workflow = load_workflow()

    logical_path = output / 'logical.img'
    materialized = materialize_logical_stream(image, logical_path)
    if materialized['sha256'] != logical_sha256:
        raise ValidationError(
            f'materialized logical stream SHA-256 is {materialized["sha256"]}, '
            f'expected {logical_sha256}')
    transaction['logical_stream'] = materialized
    append_transaction(transaction, 'prepare', 'ok', materialized)
    atomic_write_json(output / 'transaction.json', transaction)

    identity = require_exact_edl(timeout=args.edl_wait)
    transaction['edl_identity'] = identity.as_dict()
    transaction['tools'] = {
        'toolkit': str(toolkit),
        'programmer': str(programmer),
        'programmer_sha256': programmer_sha,
    }
    append_transaction(transaction, 'identity', 'ok', identity.as_dict())
    atomic_write_json(output / 'transaction.json', transaction)

    workflow['attach_and_configure'](toolkit, identity, programmer, output / 'edl')
    append_transaction(transaction, 'attach_configure', 'ok')
    atomic_write_json(output / 'transaction.json', transaction)

    if args.backup_mode == 'required':
        parts = [
            ('DataFirst', LUN, geometry.target_lba, 1, 'data-first.bin'),
            ('DataLast', LUN, geometry.target_lba + geometry.target_count - 1, 1,
             'data-last.bin'),
        ]
        backup_dir = workflow['read_partitions'](
            toolkit, identity, output / 'edl', 'backup', parts)
        backup = metadata_record(backup_dir)
        atomic_write_json(output / 'metadata-backup.json', backup)
        transaction['backup'] = backup
        append_transaction(transaction, 'backup_metadata', 'ok', backup)
    else:
        backup = {'status': 'skipped_by_explicit_mode', 'mode': 'skip'}
        transaction['backup'] = backup
        append_transaction(transaction, 'backup_metadata', 'skipped_by_explicit_mode')
    atomic_write_json(output / 'transaction.json', transaction)

    # A port move or replacement after configure is a new device state and must stop the write.
    confirmed = require_exact_edl(timeout=0)
    if confirmed != identity:
        raise DeviceIdentityError('EDL identity changed after configure')
    append_transaction(transaction, 'identity_confirmed', 'ok', confirmed.as_dict())
    atomic_write_json(output / 'transaction.json', transaction)

    run_tool = workflow['run_tool']
    ack = workflow['ACK']
    program_tree = ET.parse(program_xml)
    program_dir = output / 'edl' / 'program'
    run_tool(toolkit, confirmed, program_dir, 'fh_loader.exe',
             ['--skip_config', f'--search_path={output}'], ack, PROGRAM_TIMEOUT,
             program_tree.getroot(), create=True)
    append_transaction(transaction, 'program', 'ok', {'image': str(logical_path),
                                                       'sha256': logical_sha256})
    atomic_write_json(output / 'transaction.json', transaction)

    readback_dir = output / 'edl' / 'readback'
    readback_dir.mkdir(parents=True, exist_ok=False)
    readback_path = readback_dir / 'data-readback.img'
    if readback_path.exists():
        raise ReadbackError(f'readback path already exists: {readback_path}')
    readback_tree = ET.parse(readback_xml)
    readback_started_ns = time.time_ns()
    transaction['readback_started_utc'] = datetime.fromtimestamp(
        readback_started_ns / 1_000_000_000, timezone.utc).isoformat(timespec='seconds')
    append_transaction(transaction, 'readback', 'running')
    atomic_write_json(output / 'transaction.json', transaction)
    run_tool(toolkit, confirmed, readback_dir, 'fh_loader.exe',
             ['--skip_config', '--convertprogram2read'], ack, READBACK_TIMEOUT,
             readback_tree.getroot(), create=False)
    fresh = validate_readback_artifact(readback_path, expected_size=geometry.target_bytes,
                                       started_ns=readback_started_ns)
    matched = compare_readback(readback_path, logical_sha256)
    transaction['readback'] = fresh | matched
    append_transaction(transaction, 'readback', 'ok', transaction['readback'])
    atomic_write_json(output / 'transaction.json', transaction)
    return transaction


def new_output_path(args: argparse.Namespace) -> Path:
    if args.output:
        return args.output.resolve()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    return args.dbr.resolve().parent / f'data-provision-{stamp}'


def selftest() -> None:
    assert SECTOR_COUNT == 1048576
    assert START_LBA + SECTOR_COUNT - 1 == 121904895
    assert str(uuid.UUID(DEFAULT_VOLUME_UUID)).upper() == DEFAULT_VOLUME_UUID
    assert '--reset' not in json.dumps(command_plan(
        DEFAULT_TOOLKIT, DEFAULT_PROGRAMMER, Path('logical.img'), 'required'))
    print('selftest ok')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dbr', type=Path, default=DEFAULT_DBR, help='DBRDISK1 input')
    parser.add_argument('--input-sha256', default=DEFAULT_DBR_SHA256,
                        help='required SHA-256 of the encoded DBR file')
    parser.add_argument('--volume-uuid', default=DEFAULT_VOLUME_UUID,
                        help='required APFS Data volume UUID')
    parser.add_argument('--expected-logical-sha256',
                        help='optional SHA-256 pin for the reconstructed 4 GiB stream')
    parser.add_argument('--output', type=Path,
                        help='new transaction directory; defaults beside the DBR')
    parser.add_argument('--toolkit', type=Path,
                        help='directory containing QSaharaServer.exe and fh_loader.exe')
    parser.add_argument('--programmer', type=Path,
                        help='prog_ufs_firehose_sm8650_ddr.elf path')
    parser.add_argument('--backup-mode', choices=BACKUP_MODES, default='required',
                        help='required backs up first/last sectors; skip records an explicit waiver')
    parser.add_argument('--edl-wait', type=float, default=0,
                        help='seconds to wait for the exact EDL identity in execute mode')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true',
                      help='validate, hash and write XML without device access (default)')
    mode.add_argument('--execute', action='store_true',
                      help='perform the guarded write and full readback')
    parser.add_argument('--selftest', action='store_true')
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    output: Path | None = None
    transaction: dict[str, Any] | None = None
    try:
        geometry = validate_board_geometry()
        image = parse_dbr(args.dbr, expected_file_sha256=args.input_sha256,
                          expected_volume_uuid=args.volume_uuid)
        logical_digest = logical_sha256(image)
        if args.expected_logical_sha256 and logical_digest != args.expected_logical_sha256.lower():
            raise ValidationError(
                f'logical stream SHA-256 is {logical_digest}, '
                f'expected {args.expected_logical_sha256.lower()}')
        output = new_output_path(args)
        if output.exists():
            raise ValidationError(f'transaction output already exists: {output}')
        output.mkdir(parents=True, exist_ok=False)
        firehose = output / 'firehose'
        program_xml = firehose / 'program.xml'
        readback_xml = firehose / 'readback.xml'
        logical_path = output / 'logical.img'
        readback_path = output / 'edl' / 'readback' / 'data-readback.img'
        program_sha = write_xml(program_xml, transfer_xml(
            start_lba=geometry.target_lba, sector_count=geometry.target_count,
            filename=str(logical_path), label='DataProgram'))
        readback_sha = write_xml(readback_xml, transfer_xml(
            start_lba=geometry.target_lba, sector_count=geometry.target_count,
            filename=readback_path.name, label='DataReadback'))

        plan = make_plan(args, geometry, image, logical_digest, output)
        plan['firehose_xml'] = {
            'program': {'path': str(program_xml), 'sha256': program_sha},
            'readback': {'path': str(readback_xml), 'sha256': readback_sha},
        }
        atomic_write_json(output / 'plan.json', plan)
        transaction = {
            'schema_version': 1,
            'transaction_id': str(uuid.uuid4()),
            'created_at': utc_now(),
            'updated_at': utc_now(),
            'mode': plan['mode'],
            'status': 'planned',
            'phase': 'preflight',
            'input': plan['input'],
            'geometry': plan['geometry'],
            'firehose_xml': plan['firehose_xml'],
            'backup_mode': args.backup_mode,
            'automatic_reset': False,
            'phases': [],
        }
        append_transaction(transaction, 'preflight', 'ok')
        atomic_write_json(output / 'transaction.json', transaction)

        if args.execute:
            result = execute_transaction(
                args=args, image=image, geometry=geometry, logical_sha256=logical_digest,
                output=output, program_xml=program_xml, readback_xml=readback_xml,
                transaction=transaction)
            result['status'] = 'committed'
            result['phase'] = 'committed'
            result['completed_at'] = utc_now()
            atomic_write_json(output / 'transaction.json', result)
            atomic_write_json(output / 'record.json', result)
            exit_code = 0
        else:
            transaction['status'] = 'dry-run'
            transaction['phase'] = 'prepared'
            transaction['device_opened'] = False
            transaction['completed_at'] = utc_now()
            atomic_write_json(output / 'transaction.json', transaction)
            atomic_write_json(output / 'record.json', transaction)
            exit_code = 0
        print(json.dumps({
            'status': transaction['status'],
            'mode': transaction['mode'],
            'output': str(output),
            'record': str(output / 'record.json'),
            'input_sha256': image.file_sha256,
            'logical_sha256': logical_digest,
            'volume_uuid': image.volume_uuid,
            'target': geometry.as_dict()['target'],
            'device_opened': bool(args.execute),
            'automatic_reset': False,
        }, indent=2))
        return exit_code
    except Exception as error:
        if output is not None and output.is_dir():
            if transaction is None:
                transaction = {
                    'schema_version': 1,
                    'created_at': utc_now(),
                    'mode': 'execute' if args.execute else 'dry-run',
                    'automatic_reset': False,
                    'phases': [],
                }
            transaction['status'] = 'failed'
            transaction['error_type'] = type(error).__name__
            transaction['error'] = str(error)
            transaction['failed_at'] = utc_now()
            append_transaction(transaction, transaction.get('phase', 'failed'), 'failed',
                               {'error': str(error)})
            try:
                atomic_write_json(output / 'transaction.json', transaction)
                atomic_write_json(output / 'record.json', transaction)
            except OSError:
                pass
        print(f'error: {error}', file=sys.stderr)
        return 2 if isinstance(error, ValidationError) else 1


if __name__ == '__main__':
    raise SystemExit(main())
