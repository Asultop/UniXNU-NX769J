#!/usr/bin/env python3
"""Audit a closed 24A446 fault, its saved HFSX journal and the next native boot.

All inputs are regular files. The only executable built here is the existing
six-page admission checker, in a temporary directory. No device operations.
"""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET

if __package__:
    from . import nx769j_hfs_usage as usage
    from . import nx769j_turnstile_timing as timing
else:
    import nx769j_hfs_usage as usage
    import nx769j_turnstile_timing as timing

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
try:
    import nx769j_hfs_pending as pending
finally:
    del sys.path[0]

require = pending.require
PAGE = pending.PAGE
PROFILE = 'ios-27.0.1-24A446'
VOLUME = 'persistent-16g'
GPT_BOOT = '29e76dcb0ee2ba8b4735bbc2682148d6c9e2537072ffcf92d9ade89e92636716'
GPT_PAIR = 'd9f0797ee22c8f4351ea75b6fd7d27398eca71fa14ef2c5b1644609ce4480cf0'
MANIFEST = '9e7d341d9ecac1b5b93629d78ce923111df46030b0411da86f601bcfa3e74977'
RECOVERY = 'cbd81f25fa8b6746e26eb2eaf5deec9a13ab1e08965b18fda867cc601030df6b'
PROGRAMMER = '01e4f38fd9ffff2056baffde8123ebe966feb6279f2be71bf831729ba66954d9'
# R354 predates closed.sha. Accept its exact five digests in SEAL_ORDER only.
R354 = 'fd48dc718eed7d7618a0554be74ed852758395bdeb1aac392f3f83d627ddf426'
R353 = '75e69b67d42166695487e2e8858c55eba9a9174f3839f2b7fea44cdcda56850f'
SEAL_ORDER = ('handset-cdc/cdc.raw', 'handset-cdc/shutdown.raw', 'handset-cdc/record.json',
              'handset-cdc/edl.log', 'handset/install-record.json')
PARTS = {'boot_a': ('boot.img', 96 << 20), 'vendor_boot_a': ('vendor_boot.img', 96 << 20),
         'recovery_a': ('recovery.img', 100 << 20)}
STAMP = re.compile(rb'^\[ *(\d{1,10})\.(\d{6})\]: ([^\r\n]*)\r?$', re.M)


def sha(data):
    return sha256(data).hexdigest()


def read(path, limit=1 << 20):
    usage.hfs.local(path)
    return usage.read(path, limit)


def doc(path):
    return json.loads(read(path))


def same(a, b):
    """Do not allow bool or floating point fields in place of integer evidence."""
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


@contextmanager
def admission_checker():
    compiler = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
    require(compiler, 'A C++17 compiler is required for the production HFSX admission check')
    with tempfile.TemporaryDirectory() as tmp:
        checker = Path(tmp) / 'pending.exe'
        subprocess.run([compiler, '-std=c++17', '-O2', str(TOOLS / 'nx769j_hfs_pending.cpp'),
                        '-o', str(checker)], cwd=tmp, check=True, timeout=90)
        yield checker


def seals(path, expected):
    """Compare only fixed relative suffixes. Never open a path supplied by a seal."""
    values = {}
    for line in read(path).decode().splitlines():
        token, filename = line.split(maxsplit=1)
        parts = filename.replace('\\', '/').split('/')
        name = '/'.join(parts[-2:])
        require(name in expected and name not in values and re.fullmatch('[0-9a-f]{64}', token), 'Unexpected or duplicate seal entry')
        values[name] = token
    require(values == expected, 'Missing or mismatched evidence seal')


def trace_events(trace):
    events = []
    for item in trace.splitlines():
        line = item.strip()
        if not line.startswith(b'<') or line.startswith((b'<?xml', b'<log ')):
            continue
        # Some saved traces retain the final bytes of the replaced program tag.
        if line in (b'<data>', b'</data>', b'</data>ta>'):
            continue
        node = ET.fromstring(line.removesuffix(b'</data>'))
        require(not len(node) and not (node.text or '').strip(), 'Nested transfer event')
        events.append((node.tag, node.attrib))
    return events


def transfer(folder, at, count, data_hash, trace_hash):
    """Verify the saved conversion request and the actual read plus both ACKs."""
    # This is an exact comparison against the archived read receipt. No
    # XML request is constructed or dispatched by this offline auditor.
    expected_read = {
        'SECTOR_SIZE_IN_BYTES': str(PAGE), 'physical_partition_number': '0',
        'label': 'nxvar', 'start_sector': str(at), 'num_partition_sectors': str(count),
        'filename': 'data.bin', 'sparse': 'false',
    }
    xml = ET.fromstring(read(folder / 'request.xml', 4096))
    require(xml.tag == 'data' and not xml.attrib and len(xml) == 1 and xml[0].tag == 'program'
            and not len(xml[0]) and xml[0].attrib == expected_read and not ''.join(xml.itertext()).strip(),
            'Wrong saved request')
    trace = read(folder / 'port_trace.txt', 4 << 20)
    require(sha(trace) == trace_hash, 'Wrong transfer trace')
    events = trace_events(trace)
    require(events == [('read', expected_read), ('response', dict(value='ACK', rawmode='true')),
                       ('response', dict(value='ACK', rawmode='false'))], 'Not one acknowledged read')
    data = read(folder / 'data.bin', count * PAGE)
    require(len(data) == count * PAGE and sha(data) == data_hash, 'Wrong saved read length or digest')
    return data


def saved(folder, at, count):
    row = doc(folder / 'receipt.json')
    require((row['at'], row['sectors'], row['writes']) == (at, count, []), 'Wrong fixed read')
    return transfer(folder, at, count, row['sha256'], row['trace'])


def journal_plan(checkpoint, tail, checker, serialized):
    """Rebuild the entire ring plan, including the probe past its advertised end."""
    require(len(tail) == pending.TAIL, 'Expected the 2047 remaining journal pages')
    plan = pending.analyze(checkpoint, tail, checker)
    require(pending.render(plan) == serialized, 'Stored plan differs from the reconstructed journal')
    require(plan['dirty'] and not plan['clean'] and plan['attributes'] & 0x2900 == 0x2000
            and plan['writer'] == 0x4846534a and plan['sector'] == PAGE and
            plan['start'] != plan['end'] == plan['effective_end'] and
            plan['scanned_bytes'] == plan['committed_bytes'] and
            plan['lists'] == plan['transactions'] > 0 and plan['entries'] > 0 and
            plan['last_sequence'] == plan['journal_sequence'] and
            plan['first_sequence'] + plan['transactions'] - 1 == plan['last_sequence'] and
            not any(plan[k] for k in ('extra_lists', 'killed', 'unchecked', 'writes',
                                       'authorizes_write', 'replayed')), 'Ambiguous native replay plan')
    return plan


def originals(folder, plan, instance, pre):
    """Only the exact missing pages from the regenerated plan can be read here."""
    require(pre['plan'] == sha(pending.render(plan)) and pre['arrival'] == instance['arrival']
            and pre['journal'] == plan['journal_sha256'] and pre['checkpoint'] == plan['checkpoint_sha256']
            and pre['writes'] == [] and pre['target_pages'] == plan['target_pages']
            and same(pre['covered'], plan['covered_pages']) and pre['read_bytes'] == plan['preimage_bytes']
            and len(pre['reads']) == len(plan['reads']), 'Mismatched preservation receipt')
    paths, seen = set(), set()
    for i, (row, extent) in enumerate(zip(pre['reads'], plan['reads'], strict=True)):
        offset, count = extent['offset'], extent['sectors']
        require(type(offset) is type(count) is int and 0 <= offset < pending.BLOCKS and
                0 < count <= min(pending.BLOCKS - offset, pending.JOURNAL // PAGE)
                and extent['lba'] == pending.FIRST + offset, 'Invalid target range')
        pages = set(range(offset, offset + count))
        require(not (seen & pages or pages.intersection(pending.OFFSETS) or
                     pages.intersection(range(pending.JOURNAL_FIRST, pending.JOURNAL_END))),
                'Repeated or already preserved page')
        seen.update(pages)
        name = f'{i:02d}-{offset}'
        paths.add(name)
        require(row['folder'] == name and same({k:row[k] for k in extent}, extent), 'Wrong target or folder')
        path = folder / name
        require(same(doc(path / 'read.json'), row), 'Inconsistent individual read receipt')
        transfer(path, extent['lba'], count, row['sha256'], row['trace'])
    require({p.name for p in folder.iterdir()} == paths and len(seen) == plan['preimage_pages']
            and len(seen) + len(pre['covered']) == plan['target_pages'], 'Incomplete or extra replay target')


def preservation(run, checker):
    folder = run / 'panic-preserve'
    instance, capture, pre = (doc(folder / name) for name in ('instance.json', 'capture.json', 'preimages.json'))
    primary = saved(folder / 'head', 1, 2)
    backup = saved(folder / 'tail', 124002299, 5)
    require(sha(primary + backup) == GPT_PAIR
            and sha(saved(folder / 'manifest', 115613440, 1)) == MANIFEST, 'Unexpected disk identity')
    meta = folder / 'metadata'
    receipt = doc(meta / 'reads.json')
    require(receipt['lun'] == 0 and receipt['bytes'] == pending.SIZE and receipt['writes'] == []
            and len(receipt['reads']) == len(usage.RANGES), 'Invalid checkpoint receipt')
    chunks = []
    for row, (offset, count) in zip(receipt['reads'], usage.RANGES, strict=True):
        at = pending.FIRST + offset
        require(row['lba'] == at and row['sectors'] == count, 'Wrong checkpoint range')
        chunks.append(transfer(meta / str(offset), at, count, row['sha256'], row['trace_sha256']))
    checkpoint = b''.join(chunks)
    require(sha(checkpoint) == receipt['sha256'] and checkpoint == read(folder / 'checkpoint.bin'),
            'Checkpoint differs from its original pages')
    tail = saved(folder / 'log-rest', pending.FIRST + pending.JOURNAL_FIRST + 1, pending.TAIL // PAGE)
    plan = journal_plan(checkpoint, tail, checker, read(run / 'logs/pending-plan.json'))
    require(same(capture, dict(attrs=hex(plan['attributes']), checkpoint=sha(checkpoint),
            data_bytes=len(checkpoint)+len(tail), start=plan['start'], end=plan['end'],
            free=plan['free'], journal=plan['journal_sha256'], remaining=sha(tail), reset=False,
            sector=PAGE, sequence=plan['journal_sequence'], size=pending.JOURNAL, writes=[])),
            'Journal capture disagrees with the header')
    if (folder / 'inspection.json').exists():
        require(same(doc(folder / 'inspection.json'), pending.inspect(checkpoint, checker)), 'Inspection mismatch')
    originals(folder / 'preimages', plan, instance, pre)
    expected = {folder / name for name in ('head', 'tail', 'manifest', 'log-rest')}
    expected.update(meta / str(n) for n,_ in usage.RANGES)
    expected.update(folder / 'preimages' / row['folder'] for row in pre['reads'])
    transfer_inventory(folder, expected)
    return plan, instance, sha(read(folder / 'preimages.json'))


def transfer_inventory(folder, expected):
    """Reject unaccounted requests, data, traces or linked transfer directories."""
    config = trace_events(read(folder / 'configure/port_trace.txt', 4 << 20))
    require([k for k,_ in config] == ['configure', 'response'] and config[0][1].get('MemoryName') == 'ufs'
            and config[1][1].get('value') == 'ACK', 'Unexpected configuration trace')
    names = ('request.xml', 'port_trace.txt', 'data.bin')
    wanted = {path / name for path in expected for name in names}
    wanted.add(folder / 'configure/port_trace.txt')
    directories = expected | {folder / 'configure', folder / 'attach'} | {p.parent for p in expected}
    pending_dirs = [folder]
    while pending_dirs:
        for path in pending_dirs.pop().iterdir():
            info = path.lstat()
            require(not getattr(info, 'st_reparse_tag', 0) and not stat.S_ISLNK(info.st_mode),
                    'Linked transfer entry')
            if stat.S_ISDIR(info.st_mode):
                require(path in directories, 'Unexpected transfer directory')
                pending_dirs.append(path)
            elif path.name in names:
                require(path in wanted and stat.S_ISREG(info.st_mode), 'Unexpected transfer file')
                wanted.remove(path)
    require(not wanted, 'Missing preservation transfer')


def direct_return(capture, record, raw, replay):
    """An automatic panic return has no host reset exchange.

    Accept that format only with the independent incident and preservation
    seals. The new USB generation is checked against the recovery readback
    in chain(). A successful recovery always requires the normal stop log.
    """
    log = capture / 'edl.log'
    if log.exists() or log.is_symlink():
        require(b'COM10 05c6:9008 appeared at USB 1-2.2' in read(log), 'Wrong USB path')
        return False
    stop = capture / 'shutdown.raw'
    require(not replay and record['orderly_attempted'] is False and
            record['orderly_receipt'] is False and record['reason'] == 'boot fault' and
            not stop.exists() and not stop.is_symlink() and b'NX769J EARLY panic' in raw and
            b'NX769J EDL QUIESCED' not in raw and b'NX769J EDL REQUESTED' not in raw and
            b'No forced reset. Keep the physical generation for inspection. boot fault'
            in read(capture.parent/'capture.log', 16 << 20), 'Unverified automatic return')
    return True


def reused_build(run, bound):
    """Check local copies of a replay build. Never follow image_source as a path."""
    link = doc(run / 'logs/link.json')
    ufs = doc(run / 'logs/ufs-linked.json')
    require(isinstance(bound['image_source'], str) and re.fullmatch(r'r\d+-[a-z0-9-]+', bound['image_source'])
            and same(doc(run / 'logs/update.json'), bound)
            and link['kernel'] == ufs['kernel_sha256'] == bound['kernel']
            and link['mode'] == VOLUME and link['shadow'] is False and same(link['hfs_blocks'], pending.BLOCKS)
            and link['sheng_ufs_revision'] == ufs['sheng_ufs_revision']
            and link['archives']['ufs/libShengUfs.a'] == ufs['sheng_ufs_archive_sha256']
            and ufs['device_access'] is False, 'Mismatched reused image or UFS link evidence')


def installation(run, *, replay):
    handset = run / 'handset'
    capture = run / 'handset-cdc'
    bound_bytes = read(handset / 'bound.json')
    bound = json.loads(bound_bytes)
    install = doc(handset / 'install-record.json')
    manifest = doc(run / 'candidate/manifest.json')
    record = doc(capture / 'record.json')
    first = doc(capture / ('first-native-replay.json' if replay else 'first-normal.json'))
    identity = read(handset / 'identity', 64).decode()
    images = dict(boot_a=manifest['output_sha256'], vendor_boot_a=manifest['vendor_boot_a']['output_sha256'])
    require(manifest['inputs']['target'] == bound['profile'] == PROFILE and
            manifest['inputs']['hfs_mode'] == bound['storage'] == VOLUME and
            manifest['inputs']['kernel']['sha256'] == bound['kernel'] and
            sha(read(run / 'logs/source.sha')) == bound['source_list'] and
            sha(bound_bytes) == first['binding'] == install['binding'] == record['binding'] and
            first['volume'] == install['checkpoint'] and type(first['time_ns']) is int and
            type(bound['arrival']) is int and re.fullmatch('[0-9a-f]{64}', identity),
            'Wrong installation binding')
    if 'image_source' in bound:
        reused_build(run, bound)
    require(install['verified'] is True and install['reset'] is False and install['storage_writes'] == []
            and install['partition_write'] == ['vendor_boot_a', 'boot_a']
            and install['candidate'] == bound['target'] == images and bound['recovery'] == RECOVERY
            and install['readback'] == dict(images, recovery_a=RECOVERY)
            and install['backup'] == dict(bound['previous'], recovery_a=RECOVERY)
            and install['gpt-before'] == install['gpt-after'] == bound['gpt'] == GPT_BOOT, 'Wrong A-slot receipt')
    for stage in ('gpt-before', 'gpt-after'):
        data = read(handset / stage / 'gpt.bin', 6 * PAGE)
        require(len(data) == 6 * PAGE and sha(data) == bound['gpt'], 'Wrong boot LUN GPT')
    for stage in ('backup', 'readback'):
        for partition, (filename, size) in PARTS.items():
            image = read(handset / stage / filename, size)
            require(len(image) == size and sha(image) == install[stage][partition], 'Wrong ' + stage + ' image')
            del image
    require(all(item['physical16'] is True for item in (install, record, first))
            and record['normal_physical'] is True and record['data_mounted'] is True
            and record['reason'] == ('complete' if replay else 'boot fault')
            and record.get('restart', False) is False and record.get('journal_replayed', False) is replay
            and record.get('journaled', replay) is replay and record['continuous'] is replay
            and record['orderly_attempted'] is replay and record['orderly_receipt'] is replay,
            'Wrong incident or recovery state')
    attachment = dict(mode='sahara-upload', device='COM10', location='1-2.2', ufs_ack=True,
                      uploaded_programmer_sha256=PROGRAMMER)
    require(install['edl'] == attachment and record['location'] == attachment['location']
            and record['returned'] == attachment['device'], 'Wrong USB path')
    raw = read(capture / 'cdc.raw', 256 << 20)
    require(len(raw) == record['bytes'] == record['rx']['bytes_read'], 'Capture length mismatch')
    return dict(binding=sha(bound_bytes), bound=bound, install=install, first=first, identity=identity,
                automatic=direct_return(capture, record, raw, replay),
                cdc=raw, shutdown=read(capture / 'shutdown.raw', 8 << 20) if replay else None)


def chain(old, new, plan, instance, pin, volume):
    a, b = old['bound'], new['bound']
    if plan['checkpoint_sha256'] != R353:
        require(b.get('previous_receipt') == old['binding'] and b.get('native_replay_required') is True,
                'Missing incident binding or replay requirement')
    require(old['first']['time_ns'] < new['first']['time_ns'] and
            a['arrival'] < instance['arrival'] == b['arrival'] and
            old['identity'] != instance['ident'] == new['identity'] and
            instance['attach'] == new['install']['edl'] and b['preimage_pin'] == pin and
            b.get('native_replay_required', True) is True and
            b.get('previous_receipt', old['binding']) == old['binding'] and
            b['previous'] == a['target'] and a['gpt'] == b['gpt'] and
            old['install']['readback'] == new['install']['backup'], 'Broken recovery handoff')
    require(new['first']['volume'] == plan['checkpoint_sha256'] != old['first']['volume']
            and same(volume, dict(blocks=pending.BLOCKS, clean=False, dirty=True, sector=PAGE,
                     sha256=plan['checkpoint_sha256'], journal=plan['journal_sha256'],
                     preimages=pin, native_replay_required=True, resized=False,
                     first=plan['start'], end=plan['end'])), 'Wrong native replay checkpoint')


def verify_seals(fault, recovered, old, new, plan):
    def hashes(run, session):
        hashes = {'handset-cdc/cdc.raw':sha(session['cdc'])}
        if session['shutdown'] is not None:
            hashes['handset-cdc/shutdown.raw'] = sha(session['shutdown'])
        for name in SEAL_ORDER[2:]:
            if session.get('automatic') and name == 'handset-cdc/edl.log':
                continue
            hashes[name] = sha(read(run / name))
        return hashes

    original, closed = hashes(fault, old), hashes(recovered, new)
    auto = old.get('automatic', False)
    if auto:
        require(plan['checkpoint_sha256'] != R353 and not new.get('automatic'),
                'Expected an independent recovery stop')
        for name in ('logs/link.json', 'logs/source.sha', 'handset-cdc/rtc.jsonl'):
            original[name] = sha(read(fault / name))
        gestures = fault / 'handset-cdc/gestures.jsonl'
        usage.hfs.local(gestures)
        require(gestures.is_file() and not gestures.is_symlink() and gestures.stat().st_size == 0,
                'Expected a pre-gesture failure')
        original['handset-cdc/gestures.jsonl'] = sha(b'')
        seals(fault / 'logs/incident.sha', original)
        original = {'logs/incident.sha': sha(read(fault / 'logs/incident.sha')),
                    'capture.log': sha(read(fault / 'capture.log', 16 << 20))}
    if plan['checkpoint_sha256'] == R353:
        seals(fault / 'logs/fault.sha', original)
        require(sha(''.join(closed[k] for k in SEAL_ORDER).encode()) == R354, 'Wrong historical recovery seal')
        return 'historical'
    for name in ('instance.json', 'capture.json', 'inspection.json', 'checkpoint.bin', 'preimages.json'):
        key = 'panic-preserve/' + name
        original[key] = sha(read(fault / key))
    original['logs/pending-plan.json'] = sha(read(fault / 'logs/pending-plan.json'))
    seals(fault / ('logs/preservation.sha' if auto else 'logs/incident.sha'), original)
    seals(recovered / 'logs/closed.sha', closed)
    return 'automatic-preserved-and-closed' if auto else 'incident-and-closed'


def sequence(raw, rules):
    """Require each stamped event exactly once, in both byte and trace order."""
    events = {}
    for match in STAMP.finditer(raw):
        body = match[3].rstrip()
        for key, prefix, pattern in rules:
            if body.startswith(prefix):
                parsed = re.fullmatch(pattern, body)
                require(parsed and key not in events, 'Invalid or duplicate ' + key)
                events[key] = (match.start(), int(match[1])*10**6 + int(match[2]), parsed.groups())
                break
    require(list(events) == [key for key,_,_ in rules], 'Missing or unordered console evidence')
    times = [v[1] for v in events.values()]
    require(all(left < right for left, right in zip(times, times[1:])), 'Non-increasing trace timestamps')
    return events


def mounted(raw, plan=None):
    dirty = int(plan is not None)
    rules = [
        ('journal', b'NX769J HFSX JIB=', rb'NX769J HFSX JIB=25 journal=26 blocks=2048 sector=4096 dirty=%d' % dirty),
        ('admitted', b'NX769J HFSX 16GiB ', rb'NX769J HFSX 16GiB admitted first=119807744 end=124002048(?: aligned=1)?'),
        ('fua', b'NX769J HFSX LUN0 ', rb'NX769J HFSX LUN0 first=119807744 blocks=4194304 FUA=1')]
    if plan is not None:
        rules.extend([
            ('replay', b'jnl: nxvar: replay_journal:', rb'jnl: nxvar: replay_journal: from: %d to: %d \(joffset 0x1a000\)' %
             (plan['start'], plan['end'])),
            ('done', b'jnl: nxvar: journal replay', rb'jnl: nxvar: journal replay done\.')])
    else:
        require(b'jnl: nxvar: replay_journal:' not in raw and b'jnl: nxvar: journal replay done' not in raw,
                'Incident started with a pending journal')
    rules.extend([
        ('mount', b'NX769J HFSX mounted ', rb'NX769J HFSX mounted dev=16777218 flags=0x14809000 journal=1'),
        ('free', b'NX769J HFSX statfs ', rb'NX769J HFSX statfs bsize=4096 blocks=4194304 free=(\d+) avail=(\d+)'),
        ('data', b'NX769J HFSX Data path=', rb'NX769J HFSX Data path=/private/var stage=4 status=0')])
    require(not any(s in raw for s in (b'restarting journal replay', b'resetting end', b'Journal replay fail',
                b'FSK!', b'HFSX admission refused', b'HFSX shadow base=', b'journal replay failed')),
            'Unsupported journal or mount fallback')
    events = sequence(raw, rules)
    free, avail = map(int, events['free'][2])
    require(0 <= free == avail <= pending.BLOCKS, 'Inconsistent mounted free blocks')
    return events, free


def shutdown(data, after):
    rules = [
        ('unmount', b'hfs: unmount initiated on NX769JData', rb'hfs: unmount initiated on NX769JData on device nxvar'),
        ('nonsystem', b'vfs_unmountall(nonsystem) end', rb'vfs_unmountall\(nonsystem\) end'),
        ('system', b'vfs_unmountall(system) end', rb'vfs_unmountall\(system\) end'),
        ('vote', b'NX769J GPU resident vote stopped ', rb'NX769J GPU resident vote stopped level=\d+ restored=1 changes=\d+'),
        ('drain', b'NX769J GPU drain ', rb'NX769J GPU drain parked=1 result=1 issued=(\d+) hardware=(\d+) elapsed_ms=\d+'),
        ('fence', b'NX769J UFS FINAL ', rb'NX769J UFS FINAL fence=1 sync_ok=1 sync_error=0'),
        ('stop', b'NX769J UFS STOP ', rb'NX769J UFS STOP state=0x1e5b drain=1 idle=1 transfer_error=0 '
                                    rb'sync_ok=1 sync_error=0 hw_error=0 persist_eligible=1')]
    event = sequence(data, rules)
    issued, hardware = map(int, event['drain'][2])
    require(issued == hardware and event['unmount'][1] > after, 'Wrong shutdown or outstanding GPU work')
    frames = list(re.finditer(rb'^NX769J EDL (READY|STOPPING|QUIESCED|REQUESTED)\b([^\r\n]*)\r?$', data, re.M))
    require([f[1] for f in frames] == [b'READY', b'STOPPING', b'QUIESCED', b'REQUESTED'],
            'Incomplete shutdown exchange')
    token = frames[0][2]
    require(re.fullmatch(rb' [0-9a-f]{16}', token) and frames[1][2] == token and
            frames[2][2] == token+b' 0000000000091e5b' and not frames[3][2]
            and frames[1].end() < event['unmount'][0] < event['stop'][0] < frames[2].start(),
            'Mismatched shutdown token or order')
    return dict(gpu_jobs=issued, unmount_us=event['unmount'][1], ufs_stop_us=event['stop'][1])


def post_mount_timeout(raw, stage4):
    """Accept one complete panic header and its own timeout after Data mounted."""
    # The observer can interrupt a word or timestamp in the console line.
    marker = b'\r\nNX769J EARLY panic\r\n'
    require(raw.count(b'NX769J EARLY panic') <= 1, 'Duplicate panic marker')
    data = raw.replace(marker, b'')
    irq = b'Interrupts held disabled timed out:'
    preempt = b'preemption disable timeout exceeded:'
    require(data.count(b'panic(cpu') == 1 and data.count(irq) + data.count(preempt) == 1,
            'Expected one timeout panic')
    panic = re.search(rb'^panic\(cpu ([0-7]) caller (0x[0-9a-f]{1,16})\): ([^\r\n]+)\r?$',
                      raw[stage4:].replace(marker, b''), re.M)
    require(panic and int(panic[2], 16), 'Expected a post-mount panic')
    detail = panic[3]
    if detail.startswith(preempt):
        require(timing.LEGACY.fullmatch(detail) or timing.PREEMPT.fullmatch(detail),
                'Incomplete preemption panic line')
        decoded = timing.decode_preemption(raw)
        # XNU compares net time with the threshold. Legacy millisecond
        # remainders are unpadded microseconds, handled by the shared decoder.
        return dict(fault_kind='preemption-disable', fault_us=decoded['net_us'],
                    fault_cpu=int(panic[1]), fault_caller=panic[2].decode(), preemption=decoded)
    # Preserve the original IRQ result schema for archived audits.
    match = re.fullmatch(rb'Interrupts held disabled timed out: (\d{1,15}) us >= 625 us(?: nx_\S+.*)?',
                         detail)
    require(match and int(match[1]) >= 625, 'Expected a post-mount IRQ timeout')
    return dict(fault_us=int(match[1]))


def timeline(incident, replay, stop, plan, old_free):
    old, before = mounted(incident)
    require(b'NX769J EDL QUIESCED' not in incident and b'NX769J UFS STOP' not in incident,
            'Incident unexpectedly contains a completed shutdown')
    require(before == old_free, 'Incident mount disagrees with its physical checkpoint')
    fault = post_mount_timeout(incident, old['data'][0])
    require(not any(token in stream for stream in (replay, stop) for token in
                    (b'panic(cpu', b'NX769J EARLY panic', b'preemption disable timeout exceeded:',
                     b'Interrupts held disabled timed out:', b'NX769J WD RESET', b'NX769J UFS error',
                     b'NX769J GPU wait error', b'Journal replay fail', b'FSK!')),
            'Recovery boot fault')
    events, free = mounted(replay, plan)
    cleaned = [(int(m[1])*10**6+int(m[2]), row.groups()) for m in STAMP.finditer(replay)
               if (row := re.fullmatch(rb'hfs: Removed (\d+) orphaned / unlinked files and (\d+) directories', m[3].rstrip()))]
    require(len(cleaned) <= 1 and all(events['done'][1] < t < events['mount'][1] for t,_ in cleaned),
            'Unexpected orphan cleanup')
    return dict(**fault, replay_us=events['replay'][1], replay_done_us=events['done'][1],
                mount_us=events['mount'][1], stage4_us=events['data'][1], mounted_free=free,
                removed_files_and_directories=list(map(int, cleaned[0][1])) if cleaned else None,
                shutdown=shutdown(stop, events['data'][1]))


def post_stop(folder, new, plan, checker):
    """Verify an optional, separately attached six-page read after native replay."""
    instance = doc(folder / 'instance.json')
    require(type(instance['arrival']) is int and instance['arrival'] > new['bound']['arrival'] and
            re.fullmatch('[0-9a-f]{64}', instance['ident']) and instance['ident'] != new['identity']
            and instance['attach'] == new['install']['edl'], 'Unexpected post-stop session')
    require(sha(saved(folder/'head', 1, 2) + saved(folder/'tail', 124002299, 5)) == GPT_PAIR
            and sha(saved(folder/'manifest', 115613440, 1)) == MANIFEST, 'Wrong post-stop disk')
    meta = folder/'metadata'
    transfer_inventory(folder, {folder / n for n in ('head', 'tail', 'manifest')} |
                       {meta / str(n) for n, _ in usage.RANGES})
    receipt = doc(meta/'reads.json')
    require(same(receipt['lun'], 0) and receipt['bytes'] == 6*PAGE and receipt['writes'] == [] and
            len(receipt['reads']) == len(usage.RANGES), 'Wrong post-stop layout')
    data = []
    for (offset, size), row in zip(usage.RANGES, receipt['reads'], strict=True):
        require(row['lba'] == pending.FIRST + offset and row['sectors'] == size, 'Unexpected checkpoint extent')
        data.append(transfer(meta/str(offset), row['lba'], size, row['sha256'], row['trace_sha256']))
    blob = b''.join(data)
    require(sha(blob) == receipt['sha256'] and blob == read(folder/'checkpoint.bin'),
            'Post-stop checkpoint changed')
    inspected = pending.inspect(blob, checker)
    require(same(doc(folder/'inspection.json'), inspected) and inspected['clean'] and not inspected['dirty']
            and inspected['start'] == inspected['end'] and inspected['write_count'] > plan['write_count']
            and inspected['journal_sequence'] > plan['journal_sequence'], 'Unclean or stale post-stop checkpoint')
    volume = doc(folder/'volume.json')
    usage.decode(blob, volume)
    return dict(digest=sha(blob), read_bytes=len(blob), identity_read_bytes=8*PAGE,
                free=volume['free'], write_count=volume['write_count'], sequence=volume['journal_sequence'],
                start=inspected['start'], end=inspected['end'], clean=True)


def audit(fault, recovered, checker):
    old, new = installation(fault, replay=False), installation(recovered, replay=True)
    initial, _ = usage.metadata(fault)
    plan, instance, pin = preservation(fault, checker)
    require(plan['write_count'] > initial['write_count'] and
            plan['journal_sequence'] > initial['journal_sequence'], 'Stale incident snapshot')
    chain(old, new, plan, instance, pin, doc(recovered / 'handset/volume.json'))
    source = verify_seals(fault, recovered, old, new, plan)
    events = timeline(old['cdc'], new['cdc'], new['shutdown'], plan, initial['free'])
    after = recovered/'stop-preserve'
    require(not after.is_symlink(), 'Linked post-stop checkpoint')
    checked = post_stop(after, new, plan, checker) if after.exists() else None
    require(not old['automatic'] or checked, 'Automatic incident requires a post-stop checkpoint')
    return dict(status='verified', profile=PROFILE, incident=fault.name, recovered=recovered.name, seals=source,
                incident_cdc=sha(old['cdc']), recovery_cdc=sha(new['cdc']), shutdown_sha256=sha(new['shutdown']),
                incident_binding=old['binding'], recovery_binding=new['binding'], preimages_sha256=pin,
                plan_sha256=sha(pending.render(plan)), checkpoint_sha256=plan['checkpoint_sha256'],
                journal_sha256=plan['journal_sha256'], wrapped=plan['start'] > plan['end'],
                journal={k:plan[k] for k in ('start','end','committed_bytes','transactions','entries',
                        'first_sequence','last_sequence','scan_stop','target_pages','covered_pages','preimage_pages')},
                data_read_bytes=pending.SIZE + pending.TAIL + plan['preimage_bytes'],
                extra_ranges=len(plan['reads']), identity_read_bytes=8*PAGE, host_data_writes=0,
                native=events, post_stop=checked,
                coverage='Selected metadata, native mount and orderly stop. No full-volume or application consistency claim.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('incident', type=Path)
    parser.add_argument('recovered', type=Path)
    args = parser.parse_args()
    try:
        with admission_checker() as check:
            print(json.dumps(audit(args.incident, args.recovered, check), indent=2))
    except (OSError, KeyError, IndexError, ValueError, TypeError, struct.error, ET.ParseError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Replay audit rejected ({error})\n')
