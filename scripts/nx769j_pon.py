"""Compare two complete PMK8550 histories from consecutive D94AP CDC captures."""
import argparse
import json
from pathlib import Path
import re

from nx769j_cdc_boot import BOOT_LEASE, ObserverText, pon_label


HEADER = re.compile(rb'history banks=([12]) end=(\d{1,3}) entries=(29|58)')
ROW = re.compile(rb'i=(\d{1,2}) state=(\d{1,3}) event=([0-9a-f]{2}) data=([0-9a-f]{4})')


def history(raw):
    if raw.count(BOOT_LEASE) != 1:
        raise ValueError('Expected one 24A446 boot lease per attachment')
    text = ObserverText().console(raw)
    records = re.findall(rb'(?m)^(?:\[ *\d+\.\d+\]: )?NX769J PON ([^\r\n]+)\r?\n', text)
    header = None
    rows = []
    for record in records:
        if m := HEADER.fullmatch(record):
            if header not in (None, record) or rows:
                raise ValueError('Conflicting PON histories')
            header = record
            banks, end, count = map(int, m.groups())
            if count != 29 * banks or end >= 117 * banks:
                raise ValueError('Invalid PON geometry')
            continue
        m = ROW.fullmatch(record)
        if not header or not m:
            raise ValueError('No usable PON header or row')
        index, state = int(m[1]), int(m[2])
        row = (state, int(m[3], 16), int(m[4], 16))
        if rows and index == len(rows) - 1 and row == rows[-1]:
            continue  # console echo
        if state > 255 or index != len(rows):
            raise ValueError('Missing, conflicting or unordered PON rows')
        rows.append(row)
    if not header or len(rows) != count:
        raise ValueError('Need all complete entries, including the oldest and newest')
    return banks, end, rows


def compare(before, after):
    """Refuse to infer a delta from a pointer alone or from repeated events."""
    banks, start, old = history(before)
    banks2, end, current = history(after)
    if banks != banks2:
        raise ValueError('PON geometry changed')
    # A complete ring holds 117 or 234 bytes, not a multiple of four.
    # Only consider advances with surviving entries. A longer gap cannot
    # be distinguished reliably without a time source or sequence counter.
    steps = [n for n in range(1, len(old)) if (start + n * 4) % (117 * banks) == end
             and old[n:] == current[:-n]]
    if len(steps) != 1:
        raise ValueError('No unambiguous PON pointer advance with matching overlap')
    overlap = len(old) - steps[0]
    events = [f'i={i} state={s} event={e:02x} data={v:04x} {pon_label(e, v)}'.rstrip()
              for i, (s, e, v) in enumerate(current) if i >= overlap]
    return dict(banks=banks, start=start, end=end, overlap=overlap, new=events)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.before.read_bytes(), args.after.read_bytes()), indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
