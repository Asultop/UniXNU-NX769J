#!/usr/bin/env python3
"""Grow a private 3 GiB R256 image on a Mac. Never attach the input.

sudo -n python3 -B scripts/resize-nx769j-hfs-clone.py \
    --source snapshot.raw --sha256 HEX --out grow16 --size-gib 16

The new directory receives data.raw and report.json only after validation.
An interrupted run can leave private staging files. Never reuse its directory.

The optional decmpfs check uses libcompression on macOS. Portable checks
use python-lz4 (lz4.block) or the system liblz4 on Linux.
"""
import argparse
from contextlib import contextmanager
import ctypes
import errno
import functools
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import struct
import subprocess
import sys


BASE = 3 << 30
BLOCK = 4096
VOLUME = '57E11ACD-7290-3C5C-8B23-97B152E3CDA1'
FINDER_ID = bytes.fromhex('145e162485db3cbd')
CREATED = 3881100154
STAMP = b'NX769J 24A446 R255\n616df8f8079277cdac6b1784a6e6d949afeb7838f1f1fb6f6146f57a25aae8fe\n'
HDI = '/usr/bin/hdiutil'
# Darwin hfs_fsctl.h. Both commands require the mounted HFS root vnode.
RESIZE_VOLUME = 0x80086802          # _IOW('h', 2, uint64_t), bytes
CHANGE_NEXT_ALLOCATION = 0xc0046803  # _IOWR('h', 3, uint32_t), allocation blocks
HOST_ENTRIES = {'.fseventsd', '.Spotlight-V100', '.Trashes', '.TemporaryItems',
                '.DocumentRevisions-V100', '.journal', '.journal_info_block'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def file_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(path, size, private=False):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size == size and
            (not private or info.st_nlink == 1), 'Invalid image type, size or link count')
    return info.st_dev, info.st_ino, info.st_mtime_ns


def validate(source, expected, out, gib):
    require(16 <= gib <= 32 and re.fullmatch('[0-9a-f]{64}', expected), 'Invalid capacity or SHA-256')
    require(not os.path.lexists(out), 'Output must be a new directory')
    parent = out.parent.resolve(strict=True)
    require(parent != Path('/dev') and Path('/dev') not in parent.parents, 'Device output forbidden')
    return identity(source, BASE)


def _clonefile(source, dest):
    """Use Darwin's same-filesystem COW primitive. A full copy may not fit."""
    require(sys.platform == 'darwin', 'A private macOS APFS workspace is required')
    lib = ctypes.CDLL(None, use_errno=True)
    statfs = getattr(lib, 'statfs$INODE64', None) or lib.statfs
    statfs.argtypes = (ctypes.c_char_p, ctypes.c_void_p)
    statfs.restype = ctypes.c_int
    fs = ctypes.create_string_buffer(4096)
    require(statfs(os.fsencode(source), fs) == 0 and
            fs.raw[72:88].split(b'\0', 1)[0] == b'apfs', 'Source must reside on APFS')
    clone = lib.clonefile
    clone.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int)
    clone.restype = ctypes.c_int
    if clone(os.fsencode(source), os.fsencode(dest), 1):  # CLONE_NOFOLLOW
        raise OSError(ctypes.get_errno(), 'APFS clone failed')


def copy_new(source, dest, size):
    original = identity(source, size)
    require(not os.path.lexists(dest), 'Staging file exists')
    require(dest.parent.stat().st_dev == original[0], 'Clone must stay on the same filesystem')
    _clonefile(source, dest)
    dev, ino, _ = identity(dest, size, True)
    require(dev == original[0] and ino != original[1] and identity(source, size) == original,
            'Clone aliases the source or source changed')


def check_header(data, size):
    require(len(data) == 512 and data[:4] == b'HX\x00\x05' and
            data[104:112] == FINDER_ID and struct.unpack_from('>I', data, 16)[0] == CREATED and
            struct.unpack_from('>II', data, 40) == (BLOCK, size // BLOCK), 'R256 volume identity or geometry')
    flags, _, jib = struct.unpack_from('>I4sI', data, 4)
    require(flags & 0x2000 and 0 < jib < size // BLOCK, 'Expected internal HFS journal')
    return flags, jib


def inspect(image, size, clean):
    identity(image, size, True)
    with image.open('rb') as stream:
        stream.seek(1024)
        primary = stream.read(512)
        flags, jib = check_header(primary, size)
        stream.seek(size - 1024)
        check_header(stream.read(512), size)
        stream.seek(jib * BLOCK)
        internal, position, length = struct.unpack('>I32xQQ', stream.read(52))
        require(internal & 1 and BLOCK <= position and length > 512 and
                position + length <= size, 'Invalid internal journal location')
        stream.seek(position)
        magic, endian, start, end, total = struct.unpack('<IIQQQ', stream.read(32))
    require((magic, endian, total) == (0x4a4e4c78, 0x12345678, length) and
            0 < start <= total and 0 < end <= total, 'Unexpected journal header')
    ready = bool(flags & 0x100) and not (flags & 0x800) and start == end
    require(not clean or ready, 'Journal not clean')
    bitmap, = struct.unpack_from('>Q', primary, 112)
    require(bitmap * 8 >= size // BLOCK, 'Short allocation bitmap')
    return dict(bytes=size, journal_bytes=length, start=start, end=end, clean=ready, bitmap_bytes=bitmap)


@contextmanager
def attached(image, size, mount=None, *, writable=False):
    identity(image, size, True)
    args = [HDI, 'attach', '-plist', '-nobrowse', '-noautoopen', '-imagekey', 'diskimage-class=CRawDiskImage']
    if not writable:
        args.append('-readonly')
    if mount is None:
        require(not writable, 'Unbound writable mapping')
        args.append('-nomount')
    else:
        require(not mount.is_mount() and not any(mount.iterdir()), 'Mount point in use')
        args.extend(['-owners', 'on', '-mountpoint', mount])
    entities = plistlib.loads(subprocess.check_output([*args, image], timeout=120))['system-entities']
    node = entities[0]['dev-entry']
    require(re.fullmatch(r'/dev/disk[0-9]+', node), 'Unexpected image mapping')
    try:
        if mount is None:
            require(all(not entity.get('mount-point') for entity in entities), 'Unexpected automount')
        else:
            info = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'info', '-plist', mount], timeout=30))
            require(mount.is_mount() and info['DeviceNode'] == node and info['MountPoint'] == str(mount)
                    and any(e.get('mount-point') == str(mount) and e['dev-entry'] == node for e in entities)
                    and info['GlobalPermissionsEnabled'] and info['Writable'] == writable
                    and info['FilesystemType'] == 'hfs' and info['VolumeUUID'].upper() == VOLUME
                    and info['VolumeName'] == 'NX769JData', 'Wrong mount or volume UUID')
            marker = mount / '.nx769j-hfs-seed'
            info = marker.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_size == len(STAMP) and marker.read_bytes() == STAMP,
                    'Seed stamp mismatch')
        yield node
    finally:
        subprocess.run([HDI, 'detach', '-quiet', node], timeout=120, check=True)


def fsck(image, size):
    with attached(image, size) as node:
        # Only the read-only disk image mapping returned for our private file.
        result = subprocess.run(['/sbin/fsck_hfs', '-fn', node.replace('/dev/disk', '/dev/rdisk')],
                                timeout=180, capture_output=True)
        require(result.returncode == 0, f'fsck_hfs -fn returned {result.returncode}')


def hfs_control(mount, command, value):
    # Keep the operation scoped to the mounted root. No partition or raw
    # device path is accepted by the resize interface.
    require(mount.is_mount() and mount != Path('/'), 'Missing private mount')
    if command == RESIZE_VOLUME:
        require(16 << 30 <= value <= 32 << 30 and value % (1 << 30) == 0, 'Unsafe grow size')
        arg = ctypes.c_uint64(value)
    else:
        require(command == CHANGE_NEXT_ALLOCATION and BASE // BLOCK < value < (32 << 30) // BLOCK,
                'Invalid probe location')
        arg = ctypes.c_uint32(value)
    fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        require(os.fstat(fd).st_dev == mount.stat().st_dev != mount.parent.stat().st_dev,
                'Mount changed before HFS control')
        ffsctl = ctypes.CDLL(None, use_errno=True).ffsctl
        ffsctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_uint]
        ffsctl.restype = ctypes.c_int
        if ffsctl(fd, command, ctypes.byref(arg), 0) != 0:
            error = ctypes.get_errno()
            raise OSError(error, f'HFS control {command:#x} failed')
    finally:
        os.close(fd)


@functools.lru_cache(maxsize=1)
def metadata_api():
    libc = ctypes.CDLL(None, use_errno=True)
    string, ptr = ctypes.c_char_p, ctypes.c_void_p
    size, count = ctypes.c_size_t, ctypes.c_ssize_t
    for name, result, args in (
            ('listxattr', count, [string, ptr, size, ctypes.c_int]),
            ('getxattr', count, [string, string, ptr, size, ctypes.c_uint32, ctypes.c_int]),
            ('acl_get_link_np', ptr, [string, ctypes.c_int]),
            ('acl_size', count, [ptr]),
            ('acl_copy_ext', count, [ptr, ptr, count]),
            ('acl_free', ctypes.c_int, [ptr])):
        fn = getattr(libc, name)
        fn.argtypes, fn.restype = args, result
    return libc


def read_acl(path):
    lib = metadata_api()
    acl = lib.acl_get_link_np(path, 0x100)  # ACL_TYPE_EXTENDED, no symlink traversal
    if not acl:
        code = ctypes.get_errno()
        if code == errno.ENOENT:  # Darwin reports an absent extended ACL.
            return 'none'
        raise OSError(code, 'acl_get_link_np')
    try:
        size = lib.acl_size(acl)
        require(0 < size <= 1 << 20, 'Invalid ACL size')
        data = ctypes.create_string_buffer(size)
        used = lib.acl_copy_ext(data, acl, size)
        if used < 0:
            raise OSError(ctypes.get_errno(), 'acl_copy_ext')
        return hashlib.sha256(data.raw).hexdigest()
    finally:
        lib.acl_free(acl)


def read_xattrs(path):
    lib = metadata_api()
    nofollow = 1  # XATTR_NOFOLLOW
    size = lib.listxattr(path, None, 0, nofollow)
    if size < 0:
        raise OSError(ctypes.get_errno(), 'listxattr')
    if size == 0:
        return 'none'
    require(size <= 1 << 20, 'Oversized attribute list')
    data = ctypes.create_string_buffer(size)
    require(lib.listxattr(path, data, size, nofollow) == size, 'Attribute list changed')
    h = hashlib.sha256()
    for name in sorted(data.raw.rstrip(b'\0').split(b'\0')):
        length = lib.getxattr(path, name, None, 0, 0, nofollow)
        if length < 0:
            raise OSError(ctypes.get_errno(), 'getxattr')
        require(length <= 128 << 20, 'Oversized attribute')
        payload = ctypes.create_string_buffer(length)
        require(lib.getxattr(path, name, payload, length, 0, nofollow) == length, 'Attribute changed')
        h.update(name + b'\0' + struct.pack('>Q', length))
        h.update(payload)
    return h.hexdigest()


def attributes(path, mode):
    special = not (stat.S_ISDIR(mode) or stat.S_ISREG(mode) or stat.S_ISLNK(mode))
    for reader in (read_acl, read_xattrs):
        try:
            yield reader(os.fsencode(path))
        except OSError as exc:
            if not special or exc.errno not in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL,
                                               errno.ENXIO, errno.EPERM}:
                raise
            yield 'unsupported:' + errno.errorcode[exc.errno]


@functools.lru_cache(maxsize=1)
def _lz4_decoder():
    """Decode a raw LZ4 block after independently checking the bv41 framing."""
    if sys.platform == 'darwin':
        decode = ctypes.CDLL('/usr/lib/libcompression.dylib').compression_decode_buffer
        decode.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t,
                           ctypes.c_void_p, ctypes.c_int]
        decode.restype = ctypes.c_size_t

        def apple(data, capacity):
            out = ctypes.create_string_buffer(capacity)
            # compression.h COMPRESSION_LZ4_RAW. Remove neither flags nor attributes on disk.
            n = decode(out, capacity, data, len(data), None, 0x101)
            require(0 < n < capacity, 'Invalid LZ4 output')
            return out.raw[:n]

        return apple
    try:
        import lz4.block
    except ImportError:
        require(sys.platform.startswith('linux'), 'Install python-lz4 for portable verification')
        decode = ctypes.CDLL('liblz4.so.1').LZ4_decompress_safe
        decode.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        decode.restype = ctypes.c_int

        def linux(data, capacity):
            out = ctypes.create_string_buffer(capacity)
            n = decode(data, out, len(data), capacity)
            require(0 < n < capacity, 'Invalid LZ4 output')
            return out.raw[:n]

        return linux

    def portable(data, capacity):
        try:
            return lz4.block.decompress(data, uncompressed_size=capacity)
        except lz4.block.LZ4BlockError as exc:
            raise ValueError('Invalid LZ4 payload') from exc

    return portable


def decode_bv41(frame, expected):
    """One complete Apple LZ4 block per observed type 15/16 piece."""
    require(0 < expected <= 65536 and 16 < len(frame) <= 65537,
            'Invalid compressed frame length')
    signature, logical, packed = struct.unpack_from('<4sII', frame)
    require(signature == b'bv41' and frame[-4:] == b'bv4$' and logical == expected and
            packed == len(frame) - 16, 'Unsupported or malformed bv41 frame')
    # One extra byte detects a decoder returning a truncated, full output buffer.
    data = _lz4_decoder()(frame[12:-4], expected + 1)
    require(len(data) == expected, 'Decoded length mismatch')
    return data


def compressed_record(attr, fork, size):
    """Verify stored bytes and logical content independently before and after growth."""
    require(len(attr) >= 16 and 0 < size <= 128 << 20, 'Invalid compressed size')
    magic, kind, logical = struct.unpack_from('<IIQ', attr)
    require(magic == 0x636d7066 and logical == size and kind in (15, 16),
            'Unsupported compression metadata')
    logical_digest = hashlib.sha256()
    if kind == 15:
        require(len(attr) > 16 and fork is None, 'Invalid inline data')
        logical_digest.update(decode_bv41(attr[16:], size))
    else:
        count = (size + 65535) // 65536 + 1
        require(len(attr) == 16 and fork and len(fork) > count * 4, 'Missing resource data')
        offsets = struct.unpack_from(f'<{count}I', fork)
        require(offsets[0] == count * 4 and offsets[-1] == len(fork)
                and all(0 < b - a <= 65537 for a, b in zip(offsets, offsets[1:])),
                'Invalid resource offsets')
        for i, (a, b) in enumerate(zip(offsets, offsets[1:])):
            logical_digest.update(decode_bv41(fork[a:b], min(65536, size - 65536 * i)))
    return ('raw-decmpfs', kind, size, hashlib.sha256(attr).hexdigest(),
            hashlib.sha256(fork).hexdigest() if fork else None, logical_digest.hexdigest())


def compressed_content(path, size):
    lib = metadata_api()
    flags = 0x21  # XATTR_NOFOLLOW | XATTR_SHOWCOMPRESSION

    def read(name, optional=False):
        length = lib.getxattr(os.fsencode(path), name, None, 0, 0, flags)
        if length < 0:
            code = ctypes.get_errno()
            if optional and code == errno.ENOATTR:
                return None
            raise OSError(code, 'Compressed attribute unavailable')
        require(0 < length <= 128 << 20, 'Invalid compressed attribute length')
        data = ctypes.create_string_buffer(length)
        require(lib.getxattr(os.fsencode(path), name, data, length, 0, flags) == length,
                'Short compressed attribute')
        return data.raw

    return compressed_record(read(b'com.apple.decmpfs'),
                             read(b'com.apple.ResourceFork', optional=True), size)


def content(path, info, preserve_compressed):
    try:
        return file_digest(path)
    except OSError as exc:
        if not preserve_compressed or exc.errno != errno.EIO or not (info.st_flags & 0x20):
            raise
    return compressed_content(path, info.st_size)


def inventory(root, *, preserve_compressed=False):
    records = {}
    dirs = [root]
    while dirs:
        parent = dirs.pop()
        for path in parent.iterdir():
            if parent == root and path.name in HOST_ENTRIES:
                continue
            info = path.lstat()
            key = path.relative_to(root).as_posix()
            data = None
            if stat.S_ISDIR(info.st_mode):
                dirs.append(path)
            elif stat.S_ISREG(info.st_mode):
                data = content(path, info, preserve_compressed)
            elif stat.S_ISLNK(info.st_mode):
                data = os.readlink(path)
            records[key] = (info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_nlink,
                            info.st_flags, info.st_birthtime, info.st_mtime_ns, info.st_ctime_ns,
                            info.st_atime_ns, data, *attributes(path, info.st_mode))
    return records


def compare(before, after):
    require(before.keys() == after.keys(), 'File inventory changed')
    fields = ('inode', 'mode', 'uid', 'gid', 'links', 'flags', 'birth', 'mtime', 'ctime', 'atime',
              'content', 'acl', 'xattrs')
    for path, record in before.items():
        for field, old, new in zip(fields, record, after[path], strict=True):
            require(old == new, f'Changed {field} at path digest {hashlib.sha256(os.fsencode(path)).hexdigest()}')
    unsupported = {}
    for record in before.values():
        for field, value in zip(('acl', 'xattrs'), record[-2:]):
            if str(value).startswith('unsupported:'):
                label = field + ':' + value.split(':')[1]
                unsupported[label] = unsupported.get(label, 0) + 1
    stored = [r[10] for r in before.values() if isinstance(r[10], tuple) and r[10][0] == 'raw-decmpfs']
    decoded = sum(len(v) == 6 and isinstance(v[5], str) and bool(re.fullmatch('[0-9a-f]{64}', v[5]))
                  for v in stored)
    return dict(entries=len(before), wal_files=sum(name.endswith('-wal') for name in before),
                stored_compressed_files=len(stored), decoded_compressed_files=decoded,
                all_regular_files_decoded=decoded == len(stored),
                stored_compressed_types={str(k): sum(v[1] == k for v in stored) for k in (15, 16)},
                special_node_errors=unsupported, verified_fields=list(fields))


def probe_windows(size):
    require(16 << 30 <= size <= 32 << 30 and not size % (1 << 30), 'Bad probe geometry')
    width = 64 << 20
    return [(start, start + width) for start in (BASE, 4 << 30, 8 << 30, size - width)]


def find_high_page(image, page, size, lower=None, upper=None):
    lower = BASE if lower is None else lower
    upper = size if upper is None else upper
    require(len(page) == BLOCK and BASE <= lower < upper <= size and
            not (lower | upper) % BLOCK, 'Bad probe size')
    with image.open('rb') as stream:
        stream.seek(lower)
        while stream.tell() < upper:
            start = stream.tell()
            chunk = stream.read(min(4 << 20, upper - start))
            require(chunk, 'Short probe file')
            index = chunk.find(page)
            if index >= 0 and index % BLOCK == 0:
                return start + index
    raise ValueError('Probe page was not found beyond the old boundary')


def probe_high(image, size, mount):
    # Probe a second private clone. The output image never gains the test
    # file, its allocated blocks, ACL, timestamps or journal transactions.
    probe = image.parent / 'probe.raw'
    copy_new(image, probe, size)
    windows = probe_windows(size)
    probes = []
    with attached(probe, size, mount, writable=True):
        for i, (lower, upper) in enumerate(windows):
            page = os.urandom(BLOCK)
            path = mount / f'.nx769j-hfs-high-check-{i}'
            target = lower + (16 << 20)
            require(target + (4 << 20) <= upper, 'Probe would escape its window')
            hfs_control(mount, CHANGE_NEXT_ALLOCATION, target // BLOCK)
            with path.open('xb') as stream:
                require(stream.write(page * 1024) == BLOCK * 1024, 'Short probe write')
                stream.flush()
                os.fsync(stream.fileno())
            probes.append((path, page, lower, upper))
    results = []
    for _, page, lower, upper in probes:
        offset = find_high_page(probe, page, size, lower, upper)
        results.append(dict(lower=lower, upper=upper, physical_offset=offset, readback_bytes=BLOCK * 1024))
    with attached(probe, size, mount):
        for path, page, _, _ in probes:
            require(stat.S_ISREG(path.lstat().st_mode) and path.read_bytes() == page * 1024,
                    'High probe readback')
    inspect(probe, size, True)
    fsck(probe, size)
    probe.unlink()
    return dict(physical_offset=results[0]['physical_offset'], readback_bytes=BLOCK * 1024,
                verified=True, windows=results)


def grow(source, expected, out, gib, *, preserve_compressed=False):
    original = validate(source, expected, out, gib)
    require(sys.platform == 'darwin' and os.geteuid() == 0, 'Run as root on macOS')
    size = gib << 30
    out.mkdir(mode=0o700)
    out = out.resolve()
    mount, image = out / 'mnt', out / 'staging.raw'
    mount.mkdir()
    print('Checking source and private clone', flush=True)
    require(file_digest(source) == expected, 'Source SHA-256 mismatch')
    copy_new(source, image, BASE)
    require(file_digest(image) == expected, 'Clone SHA-256 mismatch')
    before = inspect(image, BASE, False)
    print('Recovering journal on clone', before, flush=True)
    with attached(image, BASE, mount, writable=True):
        pass
    recovered = inspect(image, BASE, True)
    fsck(image, BASE)
    print('Reading recovered inventory', recovered, flush=True)
    with attached(image, BASE, mount):
        records = inventory(mount, preserve_compressed=preserve_compressed)
    print('Growing HFSX from 3 GiB to', gib, 'GiB, entries', len(records), flush=True)
    with image.open('r+b') as stream:
        stream.truncate(size)
        stream.flush()
        os.fsync(stream.fileno())
    with attached(image, size, mount, writable=True):
        hfs_control(mount, RESIZE_VOLUME, size)
    grown = inspect(image, size, True)
    fsck(image, size)
    print('Checking expanded inventory', grown, flush=True)
    with attached(image, size, mount):
        inventory_result = compare(records, inventory(mount, preserve_compressed=preserve_compressed))
    print('Probing new allocation range on second clone', inventory_result, flush=True)
    high = probe_high(image, size, mount)
    print('Hashing final image', high, flush=True)
    result = dict(source_sha256=expected, sha256=file_digest(image), bytes=size, volume_uuid=VOLUME,
                  finder_id=FINDER_ID.hex(), created=CREATED, before=before, recovered=recovered,
                  grown=grown, inventory=inventory_result, high_probe=high, fsck_hfs='-fn passed',
                  device_tested=False)
    require(identity(source, BASE) == original and file_digest(source) == expected, 'Input changed')
    mount.rmdir()
    os.link(image, out / 'data.raw')
    image.unlink()
    with (out / 'report.json').open('x') as stream:
        json.dump(result, stream, indent=2)
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source', type=Path, required=True)
    cli.add_argument('--sha256', type=str.lower, required=True)
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('--size-gib', type=int, default=16)
    cli.add_argument('--preserve-compressed', action='store_true',
                     help='On EIO for compressed files, require identical type 15/16 stored and decoded bytes')
    args = cli.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(grow(args.source.absolute(), args.sha256, args.out.absolute(), args.size_gib,
                              preserve_compressed=args.preserve_compressed), indent=2))
    except Exception as exc:
        # Exclude private paths, command arguments and raw OS error strings.
        tb = exc.__traceback__
        while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
            tb = tb.tb_next
        detail = str(exc) if type(exc) is ValueError else ''
        print('Resize stopped', type(exc).__name__, 'line', tb.tb_lineno, detail,
              'errno', getattr(exc, 'errno', None), 'status', getattr(exc, 'returncode', None),
              file=sys.stderr)
        sys.exit(1)
