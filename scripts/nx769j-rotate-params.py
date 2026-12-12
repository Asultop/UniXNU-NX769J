"""Check the Rust call site against the kernel's parameter words.

The kernel reads eight words with fixed meanings, and the module cannot be compiled here, so the
only way to know the call site agrees with the spec is to read the order and the units out of the
source. A swapped pair of words still builds and still runs; it just rotates garbage.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / 'package/gpu/metal/bridge/NativeMetalRotation.rs'

EXPECTED = (
    ('logical_width', 'pixels across the logical image'),
    ('logical_height', 'pixels down the logical image'),
    ('logical_stride', 'words per logical row'),
    ('stored_stride', 'words per stored row'),
    ('rotation', '1..4'),
    ('dir', '0 store, 1 load'),
    ('wpt', 'words per texel'),
    ('plane_off', 'words to the start of the plane'),
)

ARRAY = re.compile(r'let params:\s*\[u32;\s*8\]\s*=\s*\[([^\]]+)\]', re.S)
LET = re.compile(r'let (\w+)\s*=\s*(.*?);', re.S)


def entries(text):
    match = ARRAY.search(text)
    if not match:
        return []
    return [part.strip() for part in match.group(1).split(',') if part.strip()]


def definitions(text):
    found = {}
    for name, body in LET.findall(text):
        found.setdefault(name, ' '.join(body.split()))
    return found


def judge(text):
    """Return a list of (check, ok, detail)."""
    rows = []
    words = entries(text)
    rows.append(('eight parameter words', len(words) == 8, str(len(words))))
    for index, (want, meaning) in enumerate(EXPECTED):
        got = words[index] if index < len(words) else ''
        ok = want in got
        rows.append(('word %d is %s' % (index, want), ok, got or 'missing'))
    defs = definitions(text)
    scaled = re.search(r'(?:checked_mul|\*)\s*\(?wpt', defs.get('logical_stride', ''))
    rows.append(('logical stride is in words', bool(scaled),
                 defs.get('logical_stride', 'missing')))
    rows.append(('stored stride divides by four',
                 '/ 4' in defs.get('stored_stride', ''),
                 defs.get('stored_stride', 'missing')))
    rows.append(('plane offset divides by four',
                 '/ 4' in defs.get('plane_off', ''),
                 defs.get('plane_off', 'missing')))
    rows.append(('words per texel divides by four',
                 '/ 4' in defs.get('wpt', ''),
                 defs.get('wpt', 'missing')))
    store_branch = 'if dir == 0' in text and 'staging_buffer), 0, 0' in text
    rows.append(('store binds staging as source', store_branch, 'dir == 0 -> staging at 0'))
    return rows


def selftest():
    good = '\n'.join([
        'let wpt = (self.plan.bytes_per_pixel / 4) as u32;',
        'let logical_stride = self.plan.logical_width.checked_mul(wpt);',
        'let stored_stride = u32::try_from(self.plan.bytes_per_row / 4);',
        'let plane_off = u32::try_from(self.plan.offset / 4);',
        'let params: [u32; 8] = [',
        '    self.plan.logical_width,',
        '    self.plan.logical_height,',
        '    logical_stride,',
        '    stored_stride,',
        '    u32::from(self.plan.rotation),',
        '    dir,',
        '    wpt,',
        '    plane_off,',
        '];',
        'if dir == 0 { enc.set_buffer(Some(&self.staging_buffer), 0, 0) }',
    ])
    rows = judge(good)
    assert all(ok for _, ok, _ in rows), [row for row in rows if not row[1]]

    # Swapping two words keeps the array valid and the rotation wrong, which is the case a
    # compile would never catch.
    swapped = good.replace('    wpt,' + chr(10) + '    plane_off,', '    plane_off,' + chr(10) + '    wpt,')
    rows = judge(swapped)
    failed = [name for name, ok, _ in rows if not ok]
    assert failed == ['word 6 is wpt', 'word 7 is plane_off'], failed

    # A stride left in bytes is the quiet one: the array looks right and every row is wrong.
    bytes_stride = good.replace('self.plan.bytes_per_row / 4', 'self.plan.bytes_per_row')
    rows = judge(bytes_stride)
    failed = [name for name, ok, _ in rows if not ok]
    assert failed == ['stored stride divides by four'], failed

    rows = judge('')
    assert not rows[0][1], rows[0]
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--source', default=str(SOURCE))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    text = Path(args.source).read_text(encoding='utf-8', errors='replace')
    rows = judge(text)
    failed = 0
    for name, ok, detail in rows:
        print('%-38s %-6s %s' % (name, 'ok' if ok else 'failed', detail))
        failed += 0 if ok else 1
    print('%d check(s), %d failed' % (len(rows), failed))
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
