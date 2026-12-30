#!/usr/bin/env python3
"""Bound backboardd callback CPU time using a closed DIRECT capture.

Run after gpu-window, direct-audit and overlap. GREADY covers Begin to
Begin and GEND covers End to End at the same peak. Their runnable delays
include preemption. No sample identifies a lock, another thread or a waker.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

import nx769j_gpu_window as window
from nx769j_display_overlap import _client_records
from nx769j_display_widget_trace import closed_raw
from nx769j_ui_fps import timeline_console, U32, U64

ROW = re.compile(rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?NX769J GROLE id=(\d{1,10}) v=1 p=([01]) us=(\d{1,20}) '
                 rb'n=(\d+)/(\d+)/(\d+)/(\d+)/(\d+)/(\d+) t=(\d+)/(\d+)/(\d+) '
                 rb'x=(\d+)/(\d+)/([0-5])/(\d+)/(\d+) g=(\d+) drop=(\d+)(?=\r?\n)')


def rows(data):
    out = {}
    remaining = data.count(b'NX769J GROLE ')
    for m in ROW.finditer(data):
        if any(len(v) > 10 for v in m.groups()[3:]):
            raise ValueError('Oversized GROLE field')
        key, role, start, *v = map(int, m.groups())
        if not 0 < key <= U32 or not 0 < start <= U64 or max(v) > U32:
            raise ValueError('Out of range GROLE field')
        if out.setdefault((key,role),(start,*v)) != (start,*v):
            raise ValueError('Conflicting GROLE rows')
        remaining -= 1
    if remaining:
        raise ValueError('Malformed GROLE row')
    return out


def part(dt, lo, hi, lower, upper):
    """Conservative floors in a contained subinterval. All arguments in us."""
    if not 0 <= lower <= upper <= dt or not 0 <= lo <= hi <= dt:
        raise ValueError('Invalid subinterval or CPU bounds')
    return dict(wall=[lower,upper], cpu=[max(0,lo-dt-1+lower),min(hi,upper)],
                off_cpu=[max(0,lower-hi-1),min(upper,dt-lo)])


def pair(group, roles, clients, late):
    key = group['id']
    records = [roles.get((key,i)) for i in (0,1)]
    if not any(records):
        return None
    if not all(records):
        raise ValueError('Incomplete GROLE pair')
    method = group['methods']
    edge = group['edge_runtime']
    if not method or not edge or not all(k in edge for k in ('gap','in_swap')):
        raise ValueError('Missing GM or GCPU records')
    start = method['start_us']
    stop = start + (method['duration_ms']+1)*1000
    swap, gap = records[0][10], records[0][-2]
    count = sum(records[0][1:7])
    if (not 0 < count <= min(edge['gap']['samples'],edge['in_swap']['samples']-1)
            or gap > edge['gap']['peak']['wall_us']
            or any(e['dropped_edges'] for e in edge.values())):
        raise ValueError('GROLE is inconsistent with GCPU or has dropped edges')
    indices = [i for i,c in enumerate(clients) if c[:2]==(key,swap)]
    if len(indices)!=1 or indices[0]==0:
        raise ValueError('Missing GROLE peak swap')
    j=indices[0]
    a,b=clients[j-1],clients[j]
    if (a[0] != key or (a[1]+1) & U32 != swap
            or not start <= a[2] <= a[3] <= a[4] <= b[2]-gap <= b[2] <= b[3] <= b[4] < stop
            or b[2]-a[2]-records[0][11] not in (0,1)
            or not b[4]-1 <= b[2]-gap+records[1][11] <= stop+1):
        raise ValueError('GROLE peak bracket disagrees with adjacent TL b records')
    released = late.get((key,swap))
    bounds = None
    if (released and released['retirement_status']=='ok' and released['previous_swap']==a[1]
            and released['previous_enqueue_us']==a[4] and released['begin_us']==b[2]
            and b[2]-gap < released['previous_post_us'] <= released['previous_retirement_log_us'] <= b[2]):
        bounds=max(0,released['after_retirement_log_us']-1),released['after_post_us']
    answer=dict(id=key, swap=swap, gap_floor_us=gap, pairs=count, dropped_methods=method['dropped'])
    for name, r in zip(('begin','end'),records):
        counts=r[1:7]
        total, low, high, idx, dt, why, lo, hi, g, lost = r[7:]
        valid=sum(counts[:2])
        if ((r[0],idx,g,lost,sum(counts)) != (start,swap,gap,0,count)
                or not counts[why] or not 0 <= low <= high <= total < stop-start
                or not gap <= dt < stop-start or not 0 <= lo <= hi <= dt
                or (not valid and total) or (why>=2 and hi) or (why==1 and hi != dt)
                or (why<2 and (dt>total or lo>low or hi>high or hi-lo>high-low+1))
                or (why<2 and valid==1 and (dt,lo,hi)!=(total,low,high))):
            raise ValueError('Inconsistent role statistics')
        item=dict(counts=dict(zip(window.CPU_RESULTS,counts)), result=window.CPU_RESULTS[why],
                  totals=window._runtime_bounds(total,low,high) if valid else None,
                  peak=window._runtime_bounds(dt,lo,hi) if why<2 else None)
        if why<2:
            item['gap_floor_us']=part(dt,lo,hi,gap,gap)
            item['previous_swap_floor_us' if name=='begin' else 'current_swap_floor_us']=part(
                    dt,lo,hi,max(0,dt-gap-1),dt-gap)
            item['release_to_begin_floor_us']=part(dt,lo,hi,*bounds) if bounds else None
        answer[name]=item
    return answer


READY = re.compile(rb'(?m)^(?:\[ *\d{1,14}\.\d{6}\]: )?NX769J GREADY id=(\d{1,10}) v=1 us=(\d{1,20}) '
                 rb'swap=(\d{1,10}) b=(\d{1,10})/(\d{1,10}) q=(\d{1,10})/(\d{1,10}) '
                 rb'sw=(\d{1,10})/(\d{1,10}) wake=([01])/(\d{1,10})(?=\r?\n)')

END_READY = re.compile(READY.pattern.replace(b'GREADY',b'GEND'))

def ready_records(data, *, end=False):
    marker='GEND' if end else 'GREADY'
    remaining=data.count(f'NX769J {marker} '.encode())
    result={}
    for m in (END_READY if end else READY).finditer(data):
        ident,start,*v=map(int,m.groups())
        if not 0<ident<=U32 or not 0<start<=U64 or max(v)>U32:
            raise ValueError(f'Invalid {marker} field')
        if result.setdefault(ident,(start,*v))!=(start,*v):
            raise ValueError(f'Conflicting {marker} rows')
        remaining-=1
    if remaining:
        raise ValueError(f'Malformed {marker} row')
    return result

def ready_bound(row, role, expected_start, *, end=False):
    if not row:
        return None
    name='end' if end else 'begin'
    if not role or not role[name]['peak']:
        raise ValueError(f'Missing bounded {name} pair')
    start,swap,bl,bh,ql,qh,sw,moves,woke,age=row
    sample=role[name]
    dt=sample['peak']['wall_us']
    cl,ch=sample['peak']['cpu_floor_bounds_us']
    if (start!=expected_start or swap!=role['swap'] or not bl<=bh<=dt or not ql<=qh<=dt
            or cl+bl+ql>dt or ch+bh+qh+2<dt or moves>sw or not sw and (bl or ql or woke)
            or not woke and age or age>dt):
        raise ValueError(f'Inconsistent {name} scheduling peak')
    data=dict(swap=swap,wall_floor_us=dt,cpu_floor_us=[cl,ch],blocked_floor_us=[bl,bh],
              runnable_off_cpu_floor_us=[ql,qh],switches=sw,migrations=moves)
    data[f'last_unblock_to_{name}_floor_us']=age if woke else None
    if end:
        # (E2 - E1) - (B2 - E1) - (E2 - wake). Three independently
        # floored durations. Negative values lie before B2.
        diff=dt-role['gap_floor_us']-age
        data['last_unblock_relative_to_begin_floor_us']=[diff-2,diff] if woke else None
    for field in ('gap_floor_us','release_to_begin_floor_us','current_swap_floor_us'):
        if sample.get(field):
            left,right=sample[field]['wall']
            data[field]=dict(wall=[left,right],cpu=sample[field]['cpu'],
                blocked=part(dt,bl,bh,left,right)['cpu'],
                runnable_off_cpu=part(dt,ql,qh,left,right)['cpu'])
    return data


def report(run):
    raw=closed_raw(run/'handset-cdc/cdc.raw')
    digest=sha256(raw).hexdigest()
    gpu=json.loads((run/'logs/gpu-window.json').read_bytes())
    gpu=gpu.get('candidate',gpu)
    overlap=json.loads((run/'logs/overlap.json').read_bytes())
    audit=json.loads((run/'logs/direct-audit.json').read_bytes())['files']['cdc']
    if (gpu['ids'] != [v['id'] for v in gpu['gestures']]
            or len(set(gpu['ids'])) != len(gpu['ids'])
            or not digest==gpu['sha256']==overlap['sha256']==audit['sha256']
            or len(raw)!=audit['bytes'] or audit['faults'] or audit['incomplete']
            or not audit['receipt_checked'] or not gpu['clocks']['panel_verified']
            or gpu['ids'] != [v['id'] for v in overlap['gestures']]):
        raise ValueError('Saved analysis and closed capture differ')
    data=timeline_console(raw)
    roles=rows(data)
    ready=ready_records(data)
    end_ready=ready_records(data,end=True)
    clients=list(_client_records(data)[0].values())
    late={(e['id'],e['swap']):e for e in overlap['long_prebegin']['intervals']}
    diag=Counter()
    raw_cpu=window._cpu_records(data,diag)
    if diag['gcpu_malformed'] or diag['gcpu_conflicts']:
        raise ValueError('Malformed or conflicting GCPU')
    counts=[Counter(),Counter()]
    results=[]
    excluded=[]
    for group in gpu['gestures']:
        key = group['id']
        for i,phase in enumerate(('gap','in_swap')):
            observed = group['edge_runtime'][phase]
            vals = observed['counts']
            sample = raw_cpu[key, i]
            if (tuple(vals[k] for k in window.CPU_RESULTS) != sample[1:7]
                    or observed['dropped_edges'] != sample[-1]):
                raise ValueError('Saved GCPU counts differ')
            counts[i].update(vals)
        lost = raw_cpu[key, 0][-1]
        if lost:
            # The worker suppresses both rows for this entire window. Do not
            # estimate its peak or discard independent, intact gestures.
            if (key in ready or key in end_ready or raw_cpu[key, 1][-1] != lost
                    or any((key, k) in roles and roles[key, k][-1] != lost for k in (0, 1))):
                raise ValueError('Inconsistent dropped edge report')
            excluded.append(dict(id=key, dropped_edges=lost))
            results.append(None)
            continue
        result = pair(group, roles, clients, late)
        detail = ready_bound(ready.get(key), result, roles.get((key, 0), (None,))[0])
        end_detail = ready_bound(end_ready.get(key), result, roles.get((key, 1), (None,))[0], end=True)
        if result:
            result['scheduler'] = detail
            if end_detail:
                result['end_scheduler'] = end_detail
        results.append(result)
    return dict(run=run.name,sha256=digest,ids=gpu['ids'],gap=counts[0],in_swap=counts[1],
                release_bracket_us=[sum(e[k] for e in late.values()) for k in
                    ('after_retirement_log_us','after_post_us')] if late and all(
                    e['retirement_status']=='ok' for e in late.values()) else None,
                late_intervals=len(late),matched_roles=results,excluded=excluded)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('run',type=Path,nargs='+')
    try:
        print(json.dumps([report(run) for run in p.parse_args().run], indent=2))
    except (OSError, KeyError, IndexError, TypeError, ValueError) as exc:
        p.error(str(exc))
