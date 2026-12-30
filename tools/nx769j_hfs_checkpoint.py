"""Read a bounded HFSX shutdown checkpoint on an already attached NX769J.

No attach, reset, partition write or migration entry point. The caller owns
the device lease, image pairing, identity check and GPT verification.
"""
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree as ET

import nx769j_hfs_growth_edl as edl
from nx769j_owner_snapshot import require

g = edl.growth
RANGES = ((0, 2), (25, 2), (4858, 1), (4194303, 1))
SIZE = 6 * 4096


def inspect(blob, checker):
    """Run the same admission code as the physical kernel, plus clean shutdown."""
    require(type(blob) is bytes and len(blob) == SIZE, 'checkpoint size')
    result = subprocess.run([str(checker)], input=blob, capture_output=True,
                            timeout=10, check=False)
    require(result.returncode == 0, 'checkpoint failed: ' + result.stderr.decode(errors='replace')[:160])
    info = json.loads(result.stdout)
    require(info['clean'] is True and info['blocks'] == 4194304 and
            0 <= info['free'] <= info['blocks'], 'invalid checkpoint')
    return dict(info, sha256=g.sha(blob), bytes=len(blob))


def before_mount(plan_dir):
    """Extract only the four relevant pre-mount extents from the local R315 delta."""
    plan = json.loads(edl._local(plan_dir/'delta.json').read_bytes())
    require(g.sha(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()) == g.PLAN,
            'wrong R315 delta')
    rows, size = g.bound_rows(plan['rows'])
    data, cache = [], {}
    with edl._local(plan_dir/'after.bin', size).open('rb') as f:
        for offset, count in RANGES:
            start = g.FIRST + offset
            # The primary header was deliberately written separately and last.
            for block in range(start, start + count):
                matches = [r for r in rows if r['lba'] <= block < r['lba'] + r['sectors']]
                require(len(matches) == 1, 'missing checkpoint data')
                row = matches[0]
                if row['lba'] not in cache:
                    f.seek(row['offset'])
                    extent = f.read(row['sectors'] * g.PAGE)
                    require(g.sha(extent) == row['new'], 'unexpected R315 range')
                    cache[row['lba']] = extent
                index = (block - row['lba']) * g.PAGE
                data.append(cache[row['lba']][index:index + g.PAGE])
    return b''.join(data)


def capture(work, loop, toolkit, guard):
    """Read exactly 24 KiB. Never follow an address from the medium."""
    require((g.FIRST, g.END, g.PAGE) == (119807744, 124002048, 4096), 'wrong physical layout')
    work = Path(work)
    edl._directory(work.parent)
    work.mkdir(exist_ok=False)
    evidence, pages = [], []
    for offset, count in RANGES:
        port = guard()
        lba = g.FIRST + offset
        label = 'nxvar'
        name = 'data.bin'
        path = work/str(offset)
        attrs = dict(SECTOR_SIZE_IN_BYTES='4096', physical_partition_number='0',
                     label=label, start_sector=str(lba), num_partition_sectors=str(count),
                     filename=name, sparse='false')
        xml = loop['build_transfer_xml']([(label, 0, lba, count, name)])
        edl._request(xml, attrs)
        loop['run_tool'](toolkit, port, path, 'fh_loader.exe',
                         ['--skip_config', '--convertprogram2read'], loop['ACK'], 60, xml)
        guard()
        edl._request(ET.parse(edl._local(path/'request.xml')).getroot(), attrs)
        trace = edl._records(path, False, attrs)
        blob = edl._local(path/name, count * g.PAGE).read_bytes()
        require(len(blob) == count * g.PAGE, 'short read')
        evidence.append(dict(lba=lba, sectors=count, sha256=g.sha(blob), trace_sha256=trace))
        pages.append(blob)
    data = b''.join(pages)
    require(len(data) == SIZE, 'unexpected read size')
    record = dict(lun=0, bytes=len(data), writes=[], reads=evidence, sha256=g.sha(data))
    g.commit(work/'reads.json', json.dumps(record, indent=2).encode())
    return data
