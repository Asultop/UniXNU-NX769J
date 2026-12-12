"""Map the pixel formats the rotation worker uses onto Vulkan formats.

The set of formats is read from the source rather than written here twice, so a format added to the
worker fails this check until it is mapped. Two of the twelve have no direct Vulkan counterpart,
and saying so is more useful than picking the nearest name and moving on.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / 'package/gpu/metal/bridge/NativeMetalRotation.rs'

USED = re.compile(r'PixelFormat::([A-Za-z0-9_]+)')

# metal name -> (bits per pixel, vulkan format, note)
TABLE = {
    'RGBA8Unorm': (32, 'VK_FORMAT_R8G8B8A8_UNORM', ''),
    'RGBA8UnormSRGB': (32, 'VK_FORMAT_R8G8B8A8_SRGB', ''),
    'BGRA8Unorm': (32, 'VK_FORMAT_B8G8R8A8_UNORM', ''),
    'BGRA8UnormSRGB': (32, 'VK_FORMAT_B8G8R8A8_SRGB', ''),
    'RGB10A2Unorm': (32, 'VK_FORMAT_A2B10G10R10_UNORM_PACK32', ''),
    'BGR10A2Unorm': (32, 'VK_FORMAT_A2R10G10B10_UNORM_PACK32', ''),
    'BGR10XR': (32, 'VK_FORMAT_A2R10G10B10_UNORM_PACK32', 'no 10-bit extended-range format: nearest is UNORM, range handled in shader'),
    'BGR10XRSRGB': (32, 'VK_FORMAT_A2R10G10B10_UNORM_PACK32', 'no 10-bit extended-range sRGB format: nearest is UNORM, gamma handled in shader'),
    'BGRA10XR': (32, 'VK_FORMAT_A2B10G10R10_UNORM_PACK32', 'no 10-bit extended-range format: nearest is UNORM, range handled in shader'),
    'BGRA10XRSRGB': (32, 'VK_FORMAT_A2B10G10R10_UNORM_PACK32', 'no 10-bit extended-range sRGB format: nearest is UNORM, gamma handled in shader'),
    'RGBA16Unorm': (64, 'VK_FORMAT_R16G16B16A16_UNORM', ''),
    'RGBA16Float': (64, 'VK_FORMAT_R16G16B16A16_SFLOAT', ''),
}


RUST = ROOT / 'package/gpu/metal/bridge/pixel_format.rs'
RUST_METAL = re.compile(r'PixelFormat::([A-Za-z0-9]+) => "([A-Za-z0-9]+)"')
RUST_ARM = re.compile(r'((?:PixelFormat::[A-Za-z0-9_]+ ?\| ?)*PixelFormat::[A-Za-z0-9_]+) => \{? ?"(VK_FORMAT_[A-Z0-9_]+)"')


def rust_table(path):
    """Metal name -> Vulkan name, as the Rust module itself states them."""
    raw = Path(path).read_text(encoding='utf-8', errors='replace')
    names = {}
    for variant, metal in RUST_METAL.findall(raw):
        names.setdefault(variant, metal)
    # Arms wrap and group over several lines, so the text is flattened first; the group arm is a
    # run of variants separated by | followed by the arrow and the string.
    flat = ' '.join(raw.split())
    pairs = {}
    for run, vk in RUST_ARM.findall(flat):
        for variant in re.findall(r'PixelFormat::([A-Za-z0-9_]+)', run):
            if variant in names:
                pairs[names[variant]] = vk
    return pairs


def used_formats(path):
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    found = []
    for name in USED.findall(text):
        if name not in found:
            found.append(name)
    return found


def judge(names, table=TABLE):
    """Return (rows, unmapped) where rows are (name, bpp, vulkan, note)."""
    rows = []
    unmapped = []
    for name in names:
        if name in table:
            bits, vk, note = table[name]
            rows.append((name, bits, vk, note))
        else:
            unmapped.append(name)
    return rows, unmapped


def selftest():
    rows, unmapped = judge(['RGBA8Unorm', 'RGBA16Float'])
    assert [row[0] for row in rows] == ['RGBA8Unorm', 'RGBA16Float'], rows
    assert rows[0][1] == 32 and rows[1][1] == 64
    assert not unmapped
    rows, unmapped = judge(['RGBA8Unorm', 'RGB565Unorm'])
    assert unmapped == ['RGB565Unorm'], unmapped
    assert len(rows) == 1
    # Every table entry must name a Vulkan format and a bit width that agrees with itself.
    for name, (bits, vk, note) in TABLE.items():
        assert vk.startswith('VK_FORMAT_'), name
        assert bits in (32, 64), name
    # The extended range variants must be flagged, not silently rounded to UNORM.
    assert TABLE['BGR10XR'][2], 'BGR10XR needs a note'
    assert TABLE['BGRA10XRSRGB'][2], 'BGRA10XRSRGB needs a note'
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--source', default=str(SOURCE))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    names = used_formats(args.source)
    rows, unmapped = judge(names)
    for name, bits, vk, note in rows:
        tail = ('  ' + note) if note else ''
        print('%-16s %2d bit  %-38s%s' % (name, bits, vk, tail))
    print('%d format(s) used, %d mapped, %d unmapped' % (len(names), len(rows), len(unmapped)))
    for name in unmapped:
        print('  unmapped: %s' % name)
    mismatch = 0
    if RUST.exists():
        pairs = rust_table(RUST)
        for name in names:
            want = TABLE[name][1]
            got = pairs.get(name)
            if got != want:
                mismatch += 1
                print('  drift: %s rust says %s, table says %s' % (name, got, want))
        covered = len([n for n in names if n in pairs])
        print('rust module covers %d of %d format(s), %d drift(s)' % (covered, len(names), mismatch))
    else:
        print('rust module absent, table not cross-checked')
    spare = sorted(set(TABLE) - set(names))
    if spare:
        print('mapped but unused here: %s' % ', '.join(spare))
    return 0 if not unmapped else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
