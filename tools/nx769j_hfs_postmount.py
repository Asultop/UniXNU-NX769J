#!/usr/bin/env python3
"""Review the NX769J 24A446 post-mount recovery evidence offline.

Read only small local receipts. Check payload file types and lengths without
opening them. Rehearse a separate return to the old layout using synthetic
file records and the previously recorded chunk and boot image identifiers.
No device, output file, migration ledger or restore operation is available.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

import nx769j_hfs_growth_pair as pair
from nx769j_owner_snapshot import require

g = pair.g
MAX_RECEIPT = 512 * 1024
PROFILE = 'ios-27.0.1-24A446'


def directory(path):
    path = Path(path)
    require(path.is_absolute() and '..' not in path.parts and
            not str(path).startswith(('\\\\', '//')) and
            path.parts[1:2] not in (('dev',), ('proc',), ('sys',)), 'local archive path required')
    return pair.edl._directory(path)


def receipt(path):
    path = pair._file(path)
    require(0 < path.stat().st_size <= MAX_RECEIPT, 'unexpected receipt length')
    with path.open('rb') as f:
        raw = f.read(MAX_RECEIPT + 1)
    require(len(raw) <= MAX_RECEIPT, 'oversized receipt')
    return raw


def read_layout(rollback, plan):
    raw = receipt(rollback/'survey.json')
    require(g.sha(raw) == g.SURVEY, 'R295 survey mismatch')
    snapshot = json.loads(raw)
    delta = json.loads(receipt(plan/'delta.json'))
    require(g.sha(pair._bytes(delta)) == g.PLAN and delta['survey'] == g.SURVEY and
            delta['source_hfs'] == snapshot['hfs'] == g.SOURCE and delta['target'] == g.TARGET and
            delta['manifest'] == snapshot['manifest'] == g.survey.hfs.MANIFEST and
            delta['gpt'] == snapshot['gpt'] == g.survey.GPT and
            snapshot['owner'] == g.survey.OWNER and snapshot['writes'] == [] and
            snapshot['reuse_authorized'] is False, 'inconsistent migration baseline')
    g.bound_rows(delta['rows'])
    scan, duplicate, backup = snapshot['passes']
    require(scan == duplicate and len(scan) == 18 and len(backup) == 14,
            'incomplete R295 passes')
    chunks = {}
    for group, rows in (('scan', scan), ('backup', backup)):
        for row in rows:
            i = row['index']
            require(0 <= i < 32 and i not in chunks and row['sectors'] == g.CHUNK and
                    row['lba'] == g.FIRST + i*g.CHUNK and
                    (group == 'backup') == (i < 6 or 8 <= i < 16), 'wrong R295 chunk geometry')
            pair._file(rollback/f'{group}-{i:02d}'/'data.bin', g.CHUNK*g.PAGE)
            chunks[i] = row['sha256']
    require(len(chunks) == 32 and g.FIRST + len(chunks)*g.CHUNK == g.END, 'incomplete layout')
    return delta, tuple(chunks[i] for i in range(32))


def read_pair(previous, candidate, binding):
    """Use the pinned inspect_pair receipt without running the live coordinator."""
    logs = candidate/'logs'
    info = json.loads(receipt(logs/'pair-binding.json'))
    recorded = info.pop('binding')
    require(re.fullmatch('[0-9a-f]{64}', binding) and
            recorded == binding == g.sha(pair._bytes(info)) and info['plan'] == g.PLAN,
            'pair binding mismatch')
    for root, kind, mode, kernel in (
            (previous, 'previous', 'shadow', 'previous_kernel'),
            (candidate, 'target', 'persistent-16g', 'kernel')):
        path = root/'candidate'
        manifest = json.loads(receipt(path/'manifest.json'))
        inputs = manifest['inputs']
        images = {'boot_a': manifest['output_sha256'],
                  'vendor_boot_a': manifest['vendor_boot_a']['output_sha256']}
        require(inputs['target'] == PROFILE and inputs['app_namespace'] == 'alias' and
                inputs['hfs_mode'] == mode and inputs['members']['kernel'] == info[kernel] and
                inputs['kernel']['sha256'] == info[kernel] and images == info[kind],
                'wrong image identity or geometry')
        for part in pair.ORDER:
            pair._file(path/pair.FILES[part], pair.EXTENTS[part][1]*g.PAGE)

    handset = previous/'handset'
    old = json.loads(receipt(handset/'install-record.json'))
    require(old['verified'] is True and old['reset'] is False and
            old['candidate'] == info['previous'] and
            old['readback'] == dict(info['previous'], recovery_a=info['recovery']) and
            old['gpt-before'] == old['gpt-after'] == info['gpt'] and
            old['backup']['recovery_a'] == info['recovery'], 'missing verified old pair')
    if old['partition_write'] == ['boot_a']:
        require(old.get('unchanged') == ['vendor_boot_a'] and
                old['backup']['vendor_boot_a'] == info['previous']['vendor_boot_a'],
                'inherited vendor image mismatch')
    else:
        require(old['partition_write'] == list(pair.ORDER) and not old.get('unchanged'),
                'unexpected previous write set')
    for part in (*pair.ORDER, 'recovery_a'):
        pair._file(handset/'readback'/pair.FILES[part], pair.EXTENTS[part][1]*g.PAGE)
    gpt = receipt(handset/'gpt-after'/pair.FILES['PrimaryGPT'])
    require(len(gpt) == pair.EXTENTS['PrimaryGPT'][1]*g.PAGE and g.sha(gpt) == info['gpt'],
            'old GPT receipt mismatch')
    preflight = receipt(candidate/'preflight.log').decode('utf-8-sig').replace('\r\n', '\n').strip()
    require(g.sha(preflight.encode()) == info['host_report'] and
            g.sha(receipt(logs/'source.sha')) == info['source_list'], 'stale host evidence')
    return info


# These opaque tokens model a later generation. They contain no paths, user
# bytes or instructions for a transfer. A deletion must survive as a decision.
EXAMPLE = {
    'new': ('new-content', 'new-attributes'),
    'modified': ('revised-content', 'changed-protection'),
    'removed': ('intentional-deletion',),
    'database': ('checkpoint-7', 'group-8'),
    'wal': ('changes-8', 'group-8'),
    'sidecars': ('metadata-8', 'group-8'),
}


def simulate(chunks, old_pair, saved, staged, images):
    """Compare independent in-memory witnesses. Never merge into either generation."""
    require(saved == EXAMPLE and saved is not EXAMPLE, 'later generation not preserved')
    require(len(chunks) == 32 and tuple(staged) == chunks, 'old layout incomplete or reordered')
    require(set(old_pair) == set(pair.ORDER) and images == old_pair, 'old boot pair incomplete')
    return dict(preserved_records=len(saved), source_chunks=len(staged),
                retained_for_manual_review=sorted(saved), automatic_merge=False)


def rehearse(delta, chunks, old_pair):
    # Project the coverage of the old plan onto 32 chunk labels. A change
    # after mount can affect each class independently, including a chunk
    # that had no migration writes at all.
    coverage = [0]*len(chunks)
    for row in delta['rows']:
        begin = row['lba'] - g.FIRST
        end = begin + row['sectors']
        for i in range(begin//g.CHUNK, (end-1)//g.CHUNK + 1):
            coverage[i] += min(end, (i+1)*g.CHUNK) - max(begin, i*g.CHUNK)
    require(sum(coverage)*g.PAGE == delta['changed_extent_bytes'] and
            (len(chunks)*g.CHUNK-sum(coverage))*g.PAGE == delta['unchanged_bytes'],
            'coverage mismatch')
    classes = Counter('outside' if n == 0 else 'inside' if n == g.CHUNK else 'partial'
                      for n in coverage)
    require(classes['outside'] and classes['partial'], 'expected both types of post-mount risk')

    # Use one synthetic sector token inside a changed interval and another
    # outside all intervals. A partial chunk never means the whole chunk changed.
    inside = delta['rows'][0]['lba']
    outside = g.FIRST + coverage.index(0)*g.CHUNK
    later = {inside: 'edited-after-mount', outside: 'new-after-mount'}
    retained = later.copy()
    for row in delta['rows']:
        for sector in later:
            if row['lba'] <= sector < row['lba']+row['sectors']:
                later[sector] = 'original'
    require(later[inside] != retained[inside] and later[outside] == retained[outside],
            'invalid stale inverse example')

    saved = EXAMPLE.copy()
    staged = list(chunks)
    images = dict(old_pair)
    result = simulate(chunks, old_pair, saved, staged, images)
    require(retained == {inside: 'edited-after-mount', outside: 'new-after-mount'} and
            saved == EXAMPLE, 'simulation altered preserved evidence')
    return dict(synthetic=True, coverage_chunks=dict(classes),
                inverse_would_overwrite_later_change=True,
                inverse_would_leave_later_bytes=True, **result)


def review(rollback, plan, previous, candidate, binding):
    roots = [directory(p) for p in (rollback, plan, previous, candidate)]
    require(len(set(roots)) == 4, 'expected four distinct archive roots')
    delta, chunks = read_layout(*roots[:2])
    info = read_pair(*roots[2:], binding)
    return dict(
        profile=PROFILE, scope='offline receipt review and synthetic post-mount rehearsal',
        device_access=False, data_written=False, payloads_rehashed=False,
        live_backup_verified=False, restore_authorized=False, boot_authorized=False,
        inverse_delta_allowed=False, ready_to_restore=False,
        evidence=dict(survey=g.SURVEY, plan=g.PLAN, source_hfs=g.SOURCE,
                      source_upper=delta['source_upper'], grown_before_mount=g.TARGET,
                      binding=binding, previous=info['previous'], previous_kernel=info['previous_kernel'],
                      candidate=info['target'], candidate_kernel=info['kernel']),
        previous_layout_bytes=dict(hfsx=3<<30, guard=1<<30, owner_data=4<<30, legacy_tail=8<<30),
        rehearsal=rehearse(delta, chunks, info['previous']),
        outstanding=[
            'Preserve new files, changed files, metadata, deletion history and consistent database groups.',
            'Verify an independent recovery copy of the later generation and review conflicts with the owner.',
            'Revalidate current hardware, rollback payloads, the original layout and matching boot pair.',
            'Obtain separate approval and a tested post-mount recovery procedure before any changes.',
        ])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('rollback', 'plan', 'previous', 'candidate'):
        cli.add_argument('--'+name, type=Path, required=True, help='absolute local archive directory')
    cli.add_argument('--binding', required=True, help='independently retained pairing digest')
    try:
        print(json.dumps(review(**vars(cli.parse_args())), indent=2))
    except (OSError, KeyError, IndexError, TypeError, ValueError) as error:
        cli.error(str(error))
