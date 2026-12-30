#!/usr/bin/env python3
"""Check the 24A446 QuartzCore option and the selected NativeMetal caller offline."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from nx769j_nativemetal_mainline import require


OPTION = b'CA_FORCE_TRIPLE_BUFFERED_LATENCY'
PLUGIN = '1332ac5cded4ba90c1c03e5f0cc17b187b4c12013f3c5e136a48ff04578a0b74'
EXPORTS = {
    'CAGetDebugOptionEnvVariableName': 0x184786868,
    'CAGetDebugOption': 0x1847868a8,
    'CASetDebugOption': 0x18478691c,
}


def read_part(cache, suffix, offset, size):
    with (cache / ('dyld_shared_cache_arm64e.' + suffix)).open('rb') as f:
        require(f.read(16) == b'dyld_v1  arm64e\0', 'Expected arm64e subcache')
        f.seek(offset)
        data = f.read(size)
    require(len(data) == size, 'Truncated subcache ' + suffix)
    return data


def export_offset(trie, symbol):
    """Find a regular export by following only its path through LC_DYLD_EXPORTS_TRIE."""
    def uleb(pos):
        value = 0
        for shift in range(0, 64, 7):
            byte = trie[pos]
            pos += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value, pos
        raise ValueError('Invalid export offset')

    target = b'_' + symbol.encode('ascii')
    node = 0
    while True:
        size, pos = uleb(node)
        if not target:
            flags, start = uleb(pos)
            address, end = uleb(start)
            require(flags == 0 and end == pos + size, 'Expected regular export ' + symbol)
            return address
        pos += size
        count = trie[pos]
        pos += 1
        for _ in range(count):
            end = trie.index(0, pos)
            label = trie[pos:end]
            child, pos = uleb(end + 1)
            if label and target.startswith(label):
                target = target[len(label):]
                node = child
                break
        else:
            raise ValueError('Missing QuartzCore export ' + symbol)


def quartzcore(cache):
    # Fixed offsets apply only to this exact 24A446 QuartzCore Mach-O header.
    text = read_part(cache, '01', 0x3fe7000, 0x472320)
    require(sha256(text[:7536]).hexdigest() ==
            'ce93abaa0c735343702963e67cc0043584b5a7ec6636944829ac5b08d2fcd866',
            'Expected 24A446 QuartzCore load commands')
    base, = struct.unpack_from('<Q', text, 0x20 + 24)
    offset, size = struct.unpack_from('<II', text, 0x1030 + 8)
    trie = read_part(cache, '77.dyldlinkedit', offset, size)
    for name, address in EXPORTS.items():
        require(base + export_offset(trie, name) == address, 'Changed export ' + name)

    # Reviewed name lookup, bounds check, low-bit read and matching byte store.
    start = EXPORTS['CAGetDebugOptionEnvVariableName'] - base
    require(sha256(text[start:start + 0xf8]).hexdigest() ==
            '95d24bf0899c43cae27f24820262491b393d6264525b5e760f02e6951b6cb499',
            'Changed QuartzCore option access')
    vm, _, fileoff = struct.unpack_from('<QQQ', text, 0x478 + 24)
    table = read_part(cache, '25.dylddata', fileoff + 0x1e05cfed0 - vm, 293 * 8)
    matches = []
    for index, (slot,) in enumerate(struct.iter_unpack('<Q', table)):
        if slot == 0:  # The constructor also stops at the first null.
            break
        location = 0x180000000 + (slot & 0xffffffff) - base
        require(0 <= location < len(text), 'Invalid option name pointer')
        if text.startswith(OPTION + b'\0', location):
            matches.append(index)
    require(matches == [200], 'Changed or unreachable triple buffering option')
    return dict(uuid=text[0x10c0:0x10d0].hex(), option=OPTION.decode(), index=matches[0],
                exports={key: hex(value) for key, value in EXPORTS.items()})


def caller(inputs, image):
    require(inputs['target'] == 'ios-27.0.1-24A446' and inputs['metal_profile'] == 'mainline',
            'Expected a mainline 24A446 input record')
    actual = sha256(image).hexdigest()
    receipt = ('nx769j-tb710fu-pair.json' if inputs['metal_mainline'].get('nativemetal_revision') ==
               '7b8620cbd28a257d87d67d1ce3298dd4ad7f8911' else 'nx769j-mainline-pair.json')
    signed = json.loads((Path(__file__).with_name('data')/receipt).read_bytes())
    getter = actual == signed['plugin_sha256'] and signed.get('ca_note') is True
    require(actual == inputs['metal_mainline']['plugin_sha256'] and (getter or actual == PLUGIN),
            'Expected a reviewed mainline plugin')
    require(inputs['metal_mainline'].get('ca_note', False) is getter, 'Plugin variant differs from input')
    for name in (OPTION, b'CAGetDebugOptionEnvVariableName', b'CASetDebugOption',
                 b'ca-triple-buffer=0', b'ca-free-wakeup=1', b'/tmp/nm_disable_triple_buf'):
        require(name + b'\0' in image, 'Missing caller string ' + name.decode())
    require((b'CAGetDebugOption\0' in image) is getter, 'Getter differs from source receipt')
    command = inputs['command'].encode('ascii')
    require(sha256(command + b'\0').hexdigest() == inputs['members']['cmdline'],
            'Command digest mismatch')
    flags = command.split()
    return dict(plugin_sha256=actual, command_bytes=len(command),
                skip_setter=b'ca-triple-buffer=0' in flags,
                free_wakeup_requested=b'ca-free-wakeup=1' in flags,
                getter_requested=getter, runtime_value=None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path, help='24A446 owner-symbols/cache directory')
    parser.add_argument('inputs', type=Path, help='candidate inputs/inputs.json')
    parser.add_argument('plugin', type=Path, help='Signed NativeAdrenoMetal executable')
    args = parser.parse_args()
    try:
        print(json.dumps(dict(quartzcore=quartzcore(args.cache),
                              caller=caller(json.loads(args.inputs.read_bytes()), args.plugin.read_bytes())),
                         indent=2))
    except (OSError, ValueError, IndexError, KeyError, TypeError, struct.error) as exc:
        parser.error(str(exc))
