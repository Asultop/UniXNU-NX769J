#!/usr/bin/env python3
"""Create a new 3 GiB HFSX Data image from the pinned R255 test ramdisk on macOS.

sudo python3 -B scripts/build-nx769j-hfs-seed.py --source ramdisk --output seed.raw
Use --inspect with just --source to check the packed input on any host.
"""
import argparse
import ast
from contextlib import contextmanager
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
import tempfile


BOARD = Path(__file__).resolve().parents[1]
R255 = '616df8f8079277cdac6b1784a6e6d949afeb7838f1f1fb6f6146f57a25aae8fe'
SEED_UUID = '61E37492-ABB3-49D7-B941-3ACF1D384784'
SIZE = 3 << 30
NAME = 'NX769JData'
MARKER = '.nx769j-hfs-seed'
STAMP = f'NX769J 24A446 R255\n{R255}\n'.encode('ascii')
HDI = '/usr/bin/hdiutil'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unpack(source):
    info = source.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size == 23611968, 'Expected R255 packed file')
    blob = source.read_bytes()
    require(hashlib.sha256(blob).hexdigest() == R255, 'R255 ramdisk digest mismatch')
    require(struct.unpack_from('<8sIIQQ', blob) == (b'DBRDISK1', 1, 4096, 4 << 30, 5),
            'Unexpected R255 seed geometry')
    cursor, end, runs = 32 + 5 * 16, 0, []
    for index in range(5):
        start, size = struct.unpack_from('<QQ', blob, 32 + index * 16)
        require(start >= end and size and not (start | size) & 4095 and
                start + size <= 4 << 30 and cursor + size <= len(blob), 'Invalid DBRDISK1 extent')
        runs.append((start, blob[cursor:cursor + size]))
        end = start + size
        cursor += size
    require(struct.unpack_from('<8sIII', blob, cursor) == (b'NXWALL1\0', 1, 100, 34),
            'Unexpected R255 wallpaper inventory')
    cursor += 20
    blobs, files = {}, {}
    for _ in range(34):
        digest, size = struct.unpack_from('<32sI', blob, cursor)
        cursor += 36
        data = blob[cursor:cursor + size]
        require(size and len(data) == size and digest not in blobs and
                hashlib.sha256(data).digest() == digest, 'Invalid NXWALL1 blob')
        blobs[digest] = data
        cursor += size
    for _ in range(100):
        length, = struct.unpack_from('<H', blob, cursor)
        cursor += 2
        relative = blob[cursor:cursor + length].decode('ascii')
        cursor += length
        digest = blob[cursor:cursor + 32]
        cursor += 32
        require(0 < length <= 240 and relative not in files and digest in blobs and
                not any(part in ('', '.', '..') for part in relative.split('/')) and
                not set('\\:\0').intersection(relative), 'Invalid NXWALL1 path or digest')
        files[relative] = blobs[digest]
    require(cursor == len(blob) and len(set(files.values())) == 34, 'Incomplete NXWALL1')
    return runs, files


def policy():
    # Read the two existing board inputs without executing scripts as root.
    tree = ast.parse((BOARD / 'scripts/build-nx769j-root.py').read_text(encoding='utf-8'))
    names, = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
              and getattr(node.targets[0], 'id', '') == 'USERLAND_SYSTEM_GROUP_NAMES']
    header = (BOARD / 'package/storage/Nx769jSkipSetup.h').read_text(encoding='utf-8')
    prefs = {}
    for key, values in re.findall(r'uint8_t (nx_skip_\w+)\[\] = \{([^}]+)\};', header):
        filename, = re.findall(r'char ' + key + r'_name\[\] = "(com\.apple\.[\w.]+\.plist)";', header)
        payload = bytes(int(x, 16) for x in values.split(','))
        require(isinstance(plistlib.loads(payload), dict), 'Invalid resident preference')
        prefs[filename] = payload
    require(len(set(names)) == 26 and all(re.fullmatch(r'[\w.]+', name) for name in names) and
            len(prefs) == 4 and
            plistlib.loads(prefs['com.apple.migration.plist'])['LastSystemVersion'] == '24A446',
            'Check the D94AP group and preference policy')
    return names, prefs


def skeleton(names):
    # Same creation order and numeric owners as nx_seed_groups(). Preserve
    # metadata on all directories already supplied by the immutable APFS seed.
    paths = {}

    def add(owner, *entries):
        for entry in entries:
            for parent in reversed((Path(entry), *Path(entry).parents)):
                if parent.parts:
                    paths.setdefault(parent.as_posix(), owner)

    base = 'containers/Shared/SystemGroup'
    add(0, base, 'containers/Bundle/Application', 'containers/Temp', 'containers/Staging',
        'containers/Data/System', 'containers/Data/ProtectedSystem', 'containers/Data/InternalDaemon',
        'keybags/backup', 'PersonaVolumes', 'db/timezone', 'hardware/MobileActivation',
        'hardware/dcrt', 'hardware/sdcrt', 'hardware/factory')
    for name in ('users', 'groups', 'config'):
        add(0, 'db/dslocal/nodes/Default/' + name)
    add(272, 'db/diagnostics/timesync', 'db/uuidtext')
    add(501, 'mobile/Containers/Shared/AppGroup', 'mobile/Containers/Temp', 'mobile/Containers/Staging',
        'mobile/Containers/Bundle/Application', 'mobile/Library/Preferences/com.apple.MobileCoreServices',
        'mobile/Library/mad', 'mobile/Library/terminus')
    for name in ('Application', 'PluginKitPlugin', 'InternalDaemon', 'TempDir', 'XPCService', 'VPNPlugin'):
        add(501, 'mobile/Containers/Data/' + name)
    for name in names:
        add(501, f'{base}/systemgroup.com.apple.{name}/Library/Caches')
    for name in ('Library/ucrt', 'Library/dcrt', 'Library/internal', 'tmp'):
        add(0, f'{base}/systemgroup.com.apple.mobileactivationd/{name}')
    return paths


def directory(root, relative, owner):
    current = root
    for part in relative.split('/'):
        require(part not in ('', '.', '..'), 'Unsafe directory')
        current /= part
        if not os.path.lexists(current):
            current.mkdir()
            os.chown(current, owner, owner)
            current.chmod(0o755)
        require(stat.S_ISDIR(current.lstat().st_mode), f'Invalid seed directory {current}')
    return current


def create(path, data, owner):
    with path.open('xb') as stream:
        stream.write(data)
        os.fchown(stream.fileno(), owner, owner)
        os.fchmod(stream.fileno(), 0o644)


def populate(target, names, prefs, files):
    for relative, owner in skeleton(names).items():
        directory(target, relative, owner)
    for relative in ('db/diagnostics', 'db/diagnostics/timesync', 'db/uuidtext'):
        path = target / relative / '.migrated'
        if not os.path.lexists(path):
            create(path, b'', 272)
        require(stat.S_ISREG(path.lstat().st_mode), f'Unexpected marker at {path}')
    for name, data in prefs.items():
        path = target / 'mobile/Library/Preferences' / name
        if not os.path.lexists(path):
            create(path, data, 501)
        require(stat.S_ISREG(path.lstat().st_mode) and path.read_bytes() == data,
                f'Unexpected preexisting preference {name}')
    first = {}
    for name, data in files.items():
        parent, leaf = ('nx769j-wallpaper/' + name).rsplit('/', 1)
        path = directory(target, parent, 0) / leaf
        if data in first:
            os.link(first[data], path)
        else:
            create(path, data, 0)
            first[data] = path
    create(target / MARKER, STAMP, 0)


def transient(relative):
    return (relative.startswith(('db/diagnostics/', 'db/uuidtext/')) or
            any(key in relative for key in ('LaunchServices', 'applicationState', 'FrontBoard', 'iconservices')))


def entries(root):
    # macOS maintains these entries on each volume independently.
    private = {'.fseventsd', '.Spotlight-V100', '.Trashes', '.TemporaryItems', '.DocumentRevisions-V100',
               '.journal', '.journal_info_block'}
    for parent, folders, files in os.walk(root, onerror=raise_walk_error):
        if Path(parent) == root:
            folders[:] = [n for n in folders if n not in private]
            files = [n for n in files if n not in private]
        for name in folders + files:
            yield (Path(parent) / name).relative_to(root).as_posix()


def raise_walk_error(error):
    raise error


def attributes(path):
    # ls emits ACL entries after its first line. xattr -s inspects a link
    # itself, even when its destination is absolute or outside the image.
    acl = subprocess.check_output(['/bin/ls', '-ledn', path]).splitlines()[1:]
    xattrs = subprocess.check_output(['/usr/bin/xattr', '-slx', path])
    return acl, xattrs


def inventory(root):
    records, links = {}, {}
    for relative in sorted(entries(root)):
        path = root / relative
        info = path.lstat()
        ref = None
        if stat.S_ISREG(info.st_mode):
            ref = links.setdefault(info.st_ino, relative)
            value = hashlib.sha256(path.read_bytes()).digest()
        elif stat.S_ISLNK(info.st_mode):
            value = os.readlink(path)
        else:
            require(stat.S_ISDIR(info.st_mode), f'Unexpected node type at {relative}')
            value = None
        records[relative] = (info.st_mode, info.st_uid, info.st_gid, ref, value, *attributes(path))
    return records


def compare(expected, actual):
    for name, value in expected.items():
        require(name in actual, f'Missing {name}')
        for field, a, b in zip(('mode', 'uid', 'gid', 'hardlink', 'contents', 'ACL', 'xattrs'),
                               value, actual[name]):
            require(a == b, f'{field} mismatch at {name}')


@contextmanager
def attach(image, mount, filesystem, readonly):
    args = [HDI, 'attach', '-nobrowse', '-noautoopen', '-owners', 'on', '-plist', '-mountpoint', mount]
    if readonly:
        args.append('-readonly')
    if image.suffix == '.raw':
        args.extend(['-imagekey', 'diskimage-class=CRawDiskImage'])
    entities = plistlib.loads(subprocess.check_output([*args, image]))['system-entities']
    try:
        info = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'info', '-plist', mount]))
        require(info['MountPoint'] == str(mount) and info['GlobalPermissionsEnabled'] and
                info['Writable'] == (not readonly) and info['FilesystemType'] == filesystem and
                any(e.get('mount-point') == str(mount) for e in entities), f'Wrong mount at {mount}')
        if filesystem == 'apfs':
            require(readonly and info['VolumeUUID'].upper() == SEED_UUID, 'Unexpected APFS seed UUID')
        else:
            require(info['VolumeName'] == NAME and info['TotalSize'] == SIZE, 'Wrong HFSX volume')
        yield info['VolumeUUID']
    finally:
        subprocess.run([HDI, 'detach', '-quiet', entities[0]['dev-entry']], check=True)


def check_header(header):
    require(len(header) == 512 and header[:4] == b'HX\x00\x05' and
            struct.unpack_from('>I', header, 4)[0] & 0x2000 and
            0 < struct.unpack_from('>I', header, 12)[0] < SIZE // 4096 and
            struct.unpack_from('>II', header, 40) == (4096, SIZE // 4096),
            'Expected a 3 GiB journaled HFSX v5 volume with 4 KiB blocks')


def export_raw(dmg, raw):
    # UDRW with layout NONE begins at sector zero. Exclude the UDIF trailer.
    digest = hashlib.sha256()
    zero = bytes(1 << 20)
    with dmg.open('rb') as source, raw.open('xb') as output:
        for offset in (1024, SIZE - 1024):
            source.seek(offset)
            check_header(source.read(512))
        source.seek(0)
        for _ in range(SIZE // len(zero)):
            data = source.read(len(zero))
            require(len(data) == len(zero), 'Short HFSX image')
            digest.update(data)
            if data == zero:
                output.seek(len(data), os.SEEK_CUR)
            else:
                output.write(data)
        output.truncate(SIZE)
        output.flush()
        os.fsync(output.fileno())
    return digest.hexdigest()


def build(source, output):
    require(output.suffix == '.raw' and not os.path.lexists(output), 'Provide a new .raw file')
    parent = output.parent.resolve(strict=True)
    require(parent != Path('/dev') and Path('/dev') not in parent.parents, 'Device output forbidden')
    require(sys.platform == 'darwin' and os.geteuid() == 0, 'Run as root on macOS')
    runs, files = unpack(source)
    names, prefs = policy()
    # Never recursively delete a mount point. A failed detach leaves the
    # private work directory intact and the requested output unpublished.
    work = Path(tempfile.mkdtemp(prefix='.nx769j-hfs-', dir=str(parent)))
    print(f'Staging in {work}', file=sys.stderr, flush=True)
    seed, dmg, raw = work / 'seed.raw', work / 'data.dmg', work / 'data.raw'
    original, target = work / 'source', work / 'target'
    original.mkdir()
    target.mkdir()
    with seed.open('xb') as stream:
        stream.truncate(4 << 30)
        for offset, data in runs:
            stream.seek(offset)
            stream.write(data)
    subprocess.check_call([HDI, 'create', '-quiet', '-size', '3g', '-layout', 'NONE',
                           '-fs', 'Case-sensitive Journaled HFS+', '-volname', NAME, dmg])
    with attach(seed, original, 'apfs', True), attach(dmg, target, 'hfs', False) as volume:
        base = inventory(original)
        require('mobile/Library/Preferences' in base and MARKER not in base, 'Wrong base tree')
        subprocess.check_call(['/usr/bin/ditto', '--rsrc', '--extattr', '--acl', original, target])
        # The resident importer starts legacy service stores empty. Only
        # truncate known regular files in the newly created private copy.
        empty = hashlib.sha256(b'').digest()
        reset = 0
        for relative, record in base.items():
            if stat.S_ISREG(record[0]) and transient(relative) and record[4] != empty:
                path = target / relative
                require(path.resolve() == path and path.lstat().st_nlink == 1, 'Unsafe transient entry')
                with path.open('r+b') as stream:
                    stream.truncate()
                base[relative] = (*record[:4], empty, *record[5:])
                reset += 1
        populate(target, names, prefs, files)
        expected = inventory(target)
        compare(base, expected)
    digest = export_raw(dmg, raw)
    with attach(raw, target, 'hfs', True) as remounted:
        require(remounted == volume, 'HFSX UUID changed')
        actual = inventory(target)
        compare(expected, actual)
        require(expected.keys() == actual.keys(), 'Unexpected files on remount')
    os.link(raw, parent / output.name)
    for path in (seed, dmg, raw):
        path.unlink()
    original.rmdir()
    target.rmdir()
    work.rmdir()
    return dict(build='24A446', source_sha256=R255, seed_uuid=SEED_UUID, hfs_uuid=volume,
                bytes=SIZE, sha256=digest, entries=len(actual), base_entries=len(base),
                acl_entries=sum(bool(item[5]) for item in actual.values()),
                xattr_entries=sum(bool(item[6]) for item in actual.values()),
                reset_legacy_files=reset, system_groups=len(names), preferences=len(prefs),
                wallpaper_files=len(files), wallpaper_unique=len(set(files.values())),
                marker=MARKER, readonly_remount=True, device_tested=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--output', type=Path)
    mode.add_argument('--inspect', action='store_true')
    args = parser.parse_args()
    if args.inspect:
        extents, wallpaper = unpack(args.source)
        groups, preferences = policy()
        result = dict(source_sha256=R255, extents=len(extents), groups=len(groups),
                      preferences=sorted(preferences), wallpaper_files=len(wallpaper),
                      wallpaper_unique=len(set(wallpaper.values())))
    else:
        result = build(args.source, args.output)
    print(json.dumps(result, indent=2))
