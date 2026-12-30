#!/usr/bin/env python3
"""Read-only 24A446 V3 inventory. A bad capture always has a nonzero exit code.

Use with the unmodified nx769j_gop_preview.py and nx769j_gop_live.py on
PYTHONPATH. Never replace a row or publish pixels from a rejected frame.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import zlib

sys.dont_write_bytecode = True
from nx769j_cdc_boot import BOOT_LEASE, ObserverText
import nx769j_gop_preview as gop
from nx769j_gop_live import Mini

GAP = re.compile(rb'\r\nNX769J EARLY dropped=0x([0-9a-f]{16})\r\n')
PREFIX = b'\r\nNX769J EARLY dropped=0x'


def gap_markers(raw):
    valid, count, fragments = 0, 0, []
    for match in re.finditer(rb'\r\nNX769J EARLY d', raw):
        at = match.start()
        if raw.startswith((b'\r\nNX769J EARLY default ROP key ready\r\n',
                           b'\r\nNX769J EARLY default JOP key ready\r\n'), at):
            continue
        packet = GAP.match(raw, at)
        if packet:
            valid += 1
            count += int(packet[1], 16)
        elif raw.startswith(PREFIX[:16], at):
            n = 16
            while n < len(PREFIX) and raw[at+n:at+n+1] == PREFIX[n:n+1]:
                n += 1
            if n == len(PREFIX):
                n += len(re.match(rb'[0-9a-f]{0,16}', raw[at+n:at+n+16])[0])
            fragments.append(dict(raw_offset=at, prefix_bytes=n))
    return dict(complete=valid, declared_loss_bytes=count, possible_fragments=fragments)


def inventory(raw, chunk=65533):
    if raw.count(BOOT_LEASE) != 1 or chunk <= 0:
        raise ValueError("one lease and positive chunk required")
    offset = raw.index(BOOT_LEASE) + len(BOOT_LEASE)
    decoder = ObserverText()
    text = b''.join(decoder.console(raw[i:i+chunk]) for i in range(offset, len(raw), chunk)) + decoder.pending
    marks = gap_markers(raw)
    frames, failures, meta, coverage, order = {}, [], {}, {}, []
    by_row = {}
    mini_count = 0
    def observe(_frame):
        nonlocal mini_count
        mini_count += 1
    mini = Mini(observe)
    for line in text.split(b'\n'):
        if line.startswith(b'NX769J MINI '):
            mini.row(line)
            continue
        if not line.startswith(b'NX769J FB '):
            continue
        match = gop.TIMED_ROW.fullmatch(line)
        if not match or not line.startswith(b'NX769J FB V3 '):
            head = re.match(rb'NX769J FB V3 ([1-9]|1[0-2]) ', line)
            failures.append(dict(seq=int(head[1]) if head else None, kind="malformed_or_other_version"))
            continue
        seq, copy, stamp, y, n = map(int, match.group(1,2,3,4,5))
        if seq not in frames:
            frames[seq] = []
            meta[seq] = copy, stamp
            coverage[seq] = set()
            order.append(seq)
        frames[seq].append(line)
        if by_row.setdefault((seq,y),line) != line:
            failures.append(dict(seq=seq,row=y,kind="conflicting_duplicate"))
            continue
        if seq != order[-1] or meta[seq] != (copy,stamp) or copy > 0xffffffff or stamp > 0xffffffffffffffff or y+n > 2480:
            failures.append(dict(seq=seq,row=y,kind="metadata"))
            continue
        coverage[seq].update(range(y,y+n))
        if len(match[7]) % 2:
            failures.append(dict(seq=seq,row=y,kind="odd_hex",digits=len(match[7])))
            continue
        header = struct.pack('<IIQIIII',seq,copy,stamp,y,n,1116,2480)
        encoded = bytes.fromhex(match[7].decode('ascii'))
        expected = int(match[6],16)
        actual = zlib.crc32(header+encoded)
        unpack = None
        try:
            gop._unpack_row(encoded,1116)
        except ValueError as exc:
            unpack = str(exc)
        if actual != expected or unpack:
            failures.append(dict(seq=seq,row=y,kind="crc" if actual!=expected else "encoding",
                                 announced=f"{expected:08x}", computed=f"{actual:08x}", rle_error=unpack,
                                 encoded_bytes=len(encoded), line_bytes=len(line),
                                 raw_offset=raw.find(line), _match=match, _header=header))
    mini.discard()
    for i,seq in enumerate(order):
        if i and (seq <= order[i-1] or meta[seq][0] <= meta[order[i-1]][0] or
                  meta[seq][1] < meta[order[i-1]][1]):
            failures.append(dict(seq=seq,kind="nonmonotonic"))
        if len(coverage[seq]) != 2480:
            failures.append(dict(seq=seq,kind="row_gaps",absent=2480-len(coverage[seq])))
    verified = []
    for seq, lines in frames.items():
        if any(e['seq'] in (None,seq) for e in failures):
            continue
        try:
            block = list(gop.console_captures(b'\n'.join(lines), on_incomplete=lambda _: None))
            if len(block)!=1 or block[0].sequence!=seq:
                raise ValueError("incomplete")
            verified.append(seq)
        except ValueError:
            failures.append(dict(seq=seq,kind="strict_frame_reject"))
    # Compare only with independently verified frames. This is evidence
    # about lengths and placement, never replacement data for the decoder.
    for f in failures:
        if '_match' not in f:
            continue
        bad,header=f.pop('_match'),f.pop('_header')
        observed=bad[7]
        matches=[]
        for seq in verified:
            for line in frames[seq]:
                m=gop.TIMED_ROW.fullmatch(line)
                if m.group(4,5)!=bad.group(4,5):
                    continue
                data=bytes.fromhex(m[7].decode('ascii'))
                if zlib.crc32(header+data)!=int(bad[6],16):
                    continue
                ref=m[7]
                prefix=next((i for i,(a,b) in enumerate(zip(ref,observed)) if a!=b),len(observed))
                suffix=next((i for i,(a,b) in enumerate(zip(ref[::-1],observed[::-1])) if a!=b),len(observed))
                length=len(ref)-len(observed)
                if length>0 and prefix+suffix>=len(observed):
                    matches.append(dict(seq=seq, missing_hex_bytes=length,
                                        first_possible_offset=len(observed)-suffix,
                                        last_possible_offset=prefix))
        f['matching_peer_rows']=matches
    missing=sorted(set(range(1,max(order,default=0)+1))-set(order))
    ok=bool(verified and not failures and not missing and not marks['possible_fragments']
            and not marks['complete'] and not mini.bad_rows and not mini.dropped)
    return dict(ok=ok,sha256=hashlib.sha256(raw).hexdigest(),length=len(raw),
                strictly_valid_frames=verified,missing_sequences=missing,
                rejected_frames=sorted(set(order)-set(verified)),errors=failures,
                gaps=marks,mini_count=mini_count,mini_bad_rows=mini.bad_rows,
                mini_incomplete=mini.dropped)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument('raw',type=Path)
    cli.add_argument('--chunk',type=int,default=65533)
    args=cli.parse_args()
    if not args.raw.is_file():
        raise SystemExit("regular local capture required")
    try:
        report=inventory(args.raw.read_bytes(),args.chunk)
    except (OSError,ValueError,OverflowError) as exc:
        print(json.dumps({"ok":False,"reason":type(exc).__name__}))
        sys.exit(1)
    print(json.dumps(report,indent=2))
    sys.exit(0 if report['ok'] else 2)
