"""Read a packed GPU addon back and check it against its own manifest.

The addon is a binary the build produced; the build log is not shipped with it. Everything here is read
from the artifact: the magic, the declared count and byte total, the file names, and the contents of the
clients file and the manifest. A package that disagrees with itself is found here rather than on a phone.
"""
import argparse
import plistlib
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PACKER = ROOT / 'scripts/make-nx769j-gpu-addon.py'
MAGIC = b'NGPUADD2'


def align8(data):
    return data + bytes(-len(data) % 8)


def parse(blob):
    """Return (declared count, declared total, files) or raise ValueError."""
    if blob[:8] != MAGIC:
        raise ValueError('magic is %r' % blob[:8])
    count, zero, total = struct.unpack_from('<IIQ', blob, 8)
    if total != len(blob):
        raise ValueError(f'wrong addon size: declared {total}, got {len(blob)}')
    files = []
    at = 24
    while at < len(blob):
        name_len, mode, size, packed = struct.unpack_from('<IIQQ', blob, at)
        at += 24
        raw_name = blob[at:at + name_len]
        if len(raw_name) != name_len or not raw_name.endswith(b'\0') or b'\0' in raw_name[:-1]:
            raise ValueError('invalid addon path')
        name = raw_name[:-1].decode()
        at += (name_len + 7) // 8 * 8
        data = zlib.decompress(blob[at:at + packed])
        at += (packed + 7) // 8 * 8
        if at > total or len(data) != size:
            raise ValueError(f'invalid entry size for {name}')
        files.append((name, mode, size, data))
    return (count, zero, total), files


def pack(entries):
    """Fixture-side writer with the same layout, so the parser is tested against something."""
    body = b''
    for name, mode, data in entries:
        encoded = name.encode() + b'\0'
        packed = zlib.compress(data, 9)
        body += struct.pack('<IIQQ', len(encoded), mode, len(data), len(packed))
        body += align8(encoded) + align8(packed)
    return MAGIC + struct.pack('<IIQ', len(entries), 0, 24 + len(body)) + body


def manifest_fields(data):
    fields = {}
    for line in data.decode().splitlines():
        if ' ' in line:
            key, value = line.split(' ', 1)
            if key.strip() in fields:
                raise ValueError(f'duplicate manifest key {key.strip()}')
            fields[key.strip()] = value.strip()
    return fields


def judge(header, files, *, require_compositor=False):
    count, zero, total = header
    names = [name for name, *_ in files]
    by_name = {name: data for name, _, _, data in files}
    rows = [('declared count matches the files', count == len(files), '%d vs %d' % (count, len(files)))]
    rows.append(('entry names are unique', len(by_name) == len(names), str(len(by_name))))
    rows.append(('the format has one reserved word', zero == 0, str(zero)))
    bundle = [name for name in names if name.startswith('addons/NativeAdrenoMetal.bundle/')]
    rows.append(('the bundle travels in the addon', len(bundle) >= 2, ', '.join(bundle) or 'none'))
    rows.append(('the signed resource manifest is included',
                 'addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources' in names,
                 'present' if 'addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources' in names else 'missing'))
    clients = by_name.get('addons/NativeAdrenoMetal.clients')
    rows.append(('the clients file is present', clients is not None, 'present' if clients else 'missing'))
    manifest = by_name.get('addons/NativeAdrenoMetal.manifest')
    rows.append(('the manifest is present', manifest is not None, 'present' if manifest else 'missing'))
    if clients is None or manifest is None:
        return rows
    listed = [line.strip() for line in clients.decode().splitlines() if line.strip()]
    fields = manifest_fields(manifest)
    rows.append(('the manifest names the same clients',
                 fields.get('clients', '').split(',') == listed,
                 '%r vs %r' % (fields.get('clients'), ','.join(listed))))
    composer = 'present' if {'backboardd', 'SpringBoard'} <= set(listed) else 'missing'
    m2v = fields.get('backend') == 'AdrenoMetal+metal2vulkan+Turnip'
    native = fields.get('backend') == 'NativeMetalV2'
    if m2v or native:
        rows.append(('Metal client policy',
                     'vktest' in listed and '*' not in listed and len(set(listed)) == len(listed)
                     and len(clients) <= 1024 and fields.get('compositor', composer) == composer,
                     f'{listed!r}, compositor {composer}'))
    else:
        rows.append(('the manifest agrees about the compositor',
                     fields.get('compositor') == composer,
                     '%r vs %r' % (fields.get('compositor'), composer)))
    if require_compositor:
        rows.append(('both system clients are listed', composer == 'present', composer))
    try:
        info = plistlib.loads(by_name.get('addons/NativeAdrenoMetal.bundle/Info.plist', b''))
    except plistlib.InvalidFileException:
        info = {}
    if m2v or native:
        plugin = by_name.get('addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal', b'')
        program = by_name.get('bin/vktest', b'')
        rows.append(('AdrenoMetal identity and factory',
                     fields.get('format') == MAGIC.decode() and fields.get('abi') == '2'
                     and fields.get('bundle') == 'NativeAdrenoMetal'
                     and isinstance(info, dict) and info.get('CFBundleExecutable') == 'NativeAdrenoMetal'
                     and info.get('MetalPluginClassName') == info.get('NSPrincipalClass') == 'NativeAdrenoMetalDevice',
                     f"ABI {fields.get('abi')}, bundle {fields.get('bundle')}"))
        if native:
            rows.append(('NativeMetal V2 transport and PM4 in the plugin',
                         all(marker in plugin for marker in (b'_IOServiceOpen', b'_IOConnectCallStructMethod',
                             b'_nm_pm4_a740_emit_batch_inprocess_borrowed', b'NativeAdrenoMetal.clients'))
                         and not any(name.endswith('libvulkan_freedreno.dylib') for name in names)
                         and not any(token in plugin for token in (b'libvulkan_freedreno', b'nx769j-m2v:',
                                                                    b'_vkGetInstanceProcAddr', b'libvulkan.')),
                         'IOKit, PM4 and client list'))
        else:
            turnip = by_name.get('addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib', b'')
            rows.append(('AdrenoMetal loads Turnip through NativeAdreno ABI 2',
                         all(marker in plugin for marker in (b'nx769j-m2v:', b'libvulkan_freedreno.dylib',
                                                            b'NativeAdrenoMetal.clients'))
                         and all(marker in turnip for marker in (b'_IOServiceOpen', b'_vkGetInstanceProcAddr',
                                                                 b'IOAcceleratorES')),
                         'frontend, client list, Vulkan loader and IOKit service'))
        rows.append(('AdrenoMetal validation probe',
                     fields.get('probe') == 'nm-gpubench' and all(marker in program for marker in (
                         b'nm-gpubench', b'MTLCreateSystemDefaultDevice', b'result=%s pixels=256 wrong=%u',
                         b'pass_fusion_plain_1k', b'fetch_blend_order')),
                     fields.get('probe') or 'missing'))
        return rows
    declared = info.get('NX769JProbe') if isinstance(info, dict) else None
    markers = {b'MTLBLIT:', b'MTLAIR:', b'MTLXPROC:', b'MTLSTREAM:', b'MTLQC:', b'MTLTEST:'}
    found = {tag for tag in markers if tag in by_name.get('bin/mtltest', b'')}
    probe = fields.get('probe')
    expected = {'blit': {b'MTLBLIT:'}, 'air': {b'MTLBLIT:', b'MTLAIR:'},
                'stream': {b'MTLBLIT:', b'MTLAIR:', b'MTLXPROC:', b'MTLSTREAM:'},
                'xproc': {b'MTLBLIT:', b'MTLAIR:', b'MTLXPROC:'}, 'full': {b'MTLTEST:'}}
    expected['quartz'] = expected['stream'] | {b'MTLQC:'}
    rows.append(('manifest, bundle and client agree on the Metal probe',
                 probe == declared and expected.get(probe) == found,
                 f'manifest {probe}, bundle {declared}, client {sorted(found)}'))
    rows.append(('the manifest names the format it is in',
                 fields.get('format') == MAGIC.decode(), fields.get('format') or 'missing'))
    return rows


def packer_writes_manifest(path):
    """A source-level stand-in for running the packer, tied to the call that emits the entry."""
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    # Assembled from parts so this function does not match its own source.
    emits = ('inline(' + "'addons/NativeAdrenoMetal.manifest'") in text
    counted = ('count = len(files) + ' + '2') in text
    return emits and counted


def selftest():
    entries = [
        ('addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal', 0o755, b'\xca\xfe'),
        ('addons/NativeAdrenoMetal.bundle/Info.plist', 0o644, plistlib.dumps({'NX769JProbe': 'blit'})),
        ('bin/mtltest', 0o755, b'MTLBLIT: '),
        ('addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources', 0o644, b'valid seal'),
        ('addons/NativeAdrenoMetal.clients', 0o644, b'vktest\nmtltest\n'),
        ('addons/NativeAdrenoMetal.manifest', 0o644,
         b'format NGPUADD2\nbundle NativeAdrenoMetal\nprobe blit\nclients vktest,mtltest\ncompositor missing\n'),
    ]
    blob = pack(entries)
    header, files = parse(blob)
    rows = judge(header, files)
    assert all(ok for _, ok, _ in rows), [row for row in rows if not row[1]]
    assert header[2] == len(blob), (header[2], len(blob))
    assert not all(ok for _, ok, _ in judge(header, files, require_compositor=True))
    system = list(entries)
    system[-2] = (*entries[-2][:2], b'vktest\nmtltest\nbackboardd\nSpringBoard\n')
    system[-1] = (*entries[-1][:2], entries[-1][2].replace(b'mtltest', b'mtltest,backboardd,SpringBoard')
                   .replace(b'missing', b'present'))
    assert all(ok for _, ok, _ in judge(*parse(pack(system)), require_compositor=True))
    assert not all(ok for _, ok, _ in judge(*parse(pack(system + [system[-2]])), require_compositor=True))
    for offset in (16, 32):  # total length, first uncompressed length
        broken = bytearray(blob)
        broken[offset] ^= 1
        try:
            parse(broken)
        except ValueError:
            continue
        raise AssertionError('incorrect size was accepted')

    for kind, binary in [('air', b'MTLBLIT: MTLAIR:'), ('xproc', b'MTLBLIT: MTLAIR: MTLXPROC:'),
                         ('stream', b'MTLBLIT: MTLAIR: MTLXPROC: MTLSTREAM:'),
                         ('quartz', b'MTLBLIT: MTLAIR: MTLXPROC: MTLSTREAM: MTLQC:'), ('full', b'MTLTEST:')]:
        test = [(name, mode, data.replace(b'probe blit', ('probe ' + kind).encode()))
                for name, mode, data in entries]
        test[1] = (*entries[1][:2], plistlib.dumps({'NX769JProbe': kind}))
        assert not all(ok for _, ok, _ in judge(*parse(pack(test))))  # stale blit client
        test[2] = (*entries[2][:2], binary)
        assert all(ok for _, ok, _ in judge(*parse(pack(test))))
        test[1] = entries[1]
        assert not all(ok for _, ok, _ in judge(*parse(pack(test))))  # stale plist

    # A manifest that disagrees with the list it describes is the failure this exists for.
    lying = list(entries)
    lying[-1] = (lying[-1][0], 0o644, b'format NGPUADD2\nbundle NativeAdrenoMetal\nprobe blit\nclients vktest,mtltest,backboardd\ncompositor present\n')
    rows = judge(*parse(pack(lying)))
    failed = [row[0] for row in rows if not row[1]]
    assert failed == ['the manifest names the same clients', 'the manifest agrees about the compositor'], failed

    unsealed = [entry for entry in entries if not entry[0].endswith('/CodeResources')]
    rows = judge(*parse(pack(unsealed)))
    assert not dict((name, ok) for name, ok, _ in rows)['the signed resource manifest is included'], rows

    # A count that does not match the body means the writer lost track of a file.
    wrong = bytearray(pack(entries))
    struct.pack_into('<I', wrong, 8, len(entries) + 1)
    rows = judge(*parse(bytes(wrong)))
    assert not dict((name, ok) for name, ok, _ in rows)['declared count matches the files'], rows

    # And a body that is not this format at all is refused rather than half-read.
    try:
        parse(b'NGPUADD1' + blob[8:])
        raise AssertionError('a wrong magic was accepted')
    except ValueError:
        pass
    assert not packer_writes_manifest(Path(__file__))
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--addon', default=None)
    ap.add_argument('--require-compositor', action='store_true',
                    help='fail unless the packed list includes backboardd and SpringBoard')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if args.require_compositor and not args.addon:
        ap.error('--require-compositor requires --addon')
    packed = packer_writes_manifest(PACKER)
    print('%-46s %-6s %s' % ('the packer writes a manifest', 'ok' if packed else 'gap',
                             'manifest entry and count both present' if packed else 'missing'))
    if not args.addon:
        print('no addon given, so nothing was read back')
        print('1 check(s), %d gap(s)' % (0 if packed else 1))
        return int(not packed)
    addon = Path(args.addon)
    if not addon.is_file():
        print('%-46s %-6s %s' % ('the addon was built', 'gap', 'missing %s' % addon))
        print('1 check(s), 1 gap(s)')
        return 1
    try:
        header, files = parse(addon.read_bytes())
        rows = judge(header, files, require_compositor=args.require_compositor)
    except (OSError, ValueError, struct.error, zlib.error) as exc:
        print(f'invalid addon: {exc}', file=sys.stderr)
        return 1
    for check, ok, detail in rows:
        print('%-46s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
    failed = sum(0 if ok else 1 for _, ok, _ in rows)
    print('%d check(s), %d gap(s)' % (len(rows), failed))
    return int(failed != 0 or not packed)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
