#!/usr/bin/env python3
"""Resolve NX769J source ownership, build dependencies and runtime driver order."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tomllib
import os
ROOT=Path(os.environ.get('UNIXNU_DEVICE') or Path(__file__).resolve().parents[1]).resolve()
STAGES=['probe','power','controller','firmware','protocol','service','ready']
REQUIRED={'platform','memory','usb','power','storage','display','touch','gpu','adsp','battery',
          'wifi','bluetooth','baseband','audio','sensors','camera'}
MIGRATION_ORDER=['usb','touch','display','memory','storage','gpu','power']


def resolve(manifest, root=ROOT):
    data=json.loads(Path(manifest).read_text(encoding='utf-8'))
    if (data.get('schema'),data.get('device'),data.get('os'),data.get('arch'),data.get('xnu'))!=(
        1,'NX769J','ios-27.0.1-24A446','arm64e','12377.121.6') or data.get('stages')!=STAGES:
        raise ValueError('unsupported board, OS ABI or stage contract')
    rows=data.get('modules',[])
    if data.get('migration_order')!=MIGRATION_ORDER:raise ValueError('board migration order must match the user priority')
    if not rows or len(rows)>32:raise ValueError('invalid module count')
    modules={}
    catalog=root/'out/ios27/core/components.toml'
    if not catalog.is_file():
        catalog=Path('/home/alivn/unixnu/UniXNU/components.toml')
    if not catalog.is_file():raise ValueError('component catalog required for driver organization')
    canonical={r['id'] for r in tomllib.loads(catalog.read_text(encoding='utf-8'))['component']}
    for row in rows:
        name=row['name']
        if not re.fullmatch('[a-z][a-z0-9_]*',name) or name in modules:raise ValueError('duplicate/invalid module')
        if row['native_binding'] not in ('pending','implemented'):raise ValueError('invalid binding state')
        migration='foundation' if name=='platform' else 'priority_migration' if name in MIGRATION_ORDER else 'fresh_implementation'
        if row.get('migration')!=migration:raise ValueError('invalid migration provenance for '+name)
        if migration=='fresh_implementation' and row.get('deferred') is not True:
            raise ValueError('fresh implementation waits for the ordered migration: '+name)
        if row.get('deferred') and (row['native_binding']!='pending' or row['sources'] or
            row.get('legacy_builder') or row.get('legacy_archives') or row.get('native_adapter')):
            raise ValueError('deferred module cannot import a current implementation: '+name)
        if set(row['components'])-canonical:raise ValueError('unknown canonical component in '+name)
        if len(set(row['depends']))!=len(row['depends']):raise ValueError('duplicate module dependency')
        stages=row.get('applicable_stages',STAGES)
        if not stages or set(stages)-set(STAGES) or len(stages)!=len(set(stages)) or not {'probe','ready'}<=set(stages):
            raise ValueError('invalid applicable driver stages')
        if row['native_binding']=='implemented':
            adapter=row.get('native_adapter')
            if not isinstance(adapter,dict) or not adapter.get('source'):
                raise ValueError('native binding requires a real adapter source')
            path=(root/adapter['source']).resolve()
            if not path.is_relative_to(root.resolve()) or not path.is_file():
                raise ValueError('native adapter source escapes the board or is missing')
            if adapter.get('export')!='nx769j_driver_ops_'+name:
                raise ValueError('native adapter requires its exact exported operations table')
        if row.get('externalized'):
            if row['native_binding']!='implemented' or not row.get('pack_symbol'):
                raise ValueError('externalized module requires an implemented pack binding: '+name)
            slot=row.get('pack_slot')
            if not isinstance(slot,dict) or set(slot)!={'text_offset','text_bytes','data_offset','data_bytes'}:
                raise ValueError('externalized module requires a complete pack slot: '+name)
            if any(not isinstance(slot[k],int) or slot[k]<0 for k in slot):
                raise ValueError('invalid pack slot field: '+name)
            if slot['text_offset']%16 or slot['data_offset']%16 or not slot['text_bytes'] or not slot['data_bytes']:
                raise ValueError('invalid pack slot alignment or size: '+name)
            if slot['data_offset'] < 512:
                raise ValueError('pack data slot overlaps the ops table area: '+name)
        modules[name]=row
        for source in row['sources']:
            path=(root/source).resolve()
            if not path.is_relative_to(root.resolve()) or not path.is_file():raise ValueError('invalid source '+source)
    if set(modules)!=REQUIRED:raise ValueError('driver inventory must cover every hardware area')
    ordered=[]; visiting=set(); done=set()
    def visit(name):
        if name not in modules:raise ValueError('unknown dependency '+name)
        if name in visiting:raise ValueError('driver dependency cycle '+name)
        if name in done:return
        visiting.add(name)
        for dep in modules[name]['depends']:visit(dep)
        visiting.remove(name);done.add(name);ordered.append(name)
    for name in modules:visit(name)
    indices={name:i for i,name in enumerate(ordered)}
    resolved=[]
    for name in ordered:
        row=modules[name]
        resolved.append({**row,'index':indices[name],
            'dependency_mask':sum(1<<indices[dep] for dep in set(row['depends'])),
            'stage_mask':sum(1<<STAGES.index(stage) for stage in row.get('applicable_stages',STAGES)),
            'source_sha256':{p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in
                dict.fromkeys(row['sources']+([row['native_adapter']['source']] if row['native_binding']=='implemented' else []))}})
    for label,key,limit in (('text','text',64*1024),('data','data',16*1024)):
        spans=[]
        for row in resolved:
            slot=row.get('pack_slot')
            if slot: spans.append((slot[key+'_offset'],slot[key+'_offset']+slot[key+'_bytes'],row['name']))
        end=0
        for start,stop,name in sorted(spans):
            if start<end or stop>limit:
                raise ValueError('overlapping or out-of-range pack '+label+' slot: '+name)
            end=stop
    return {'schema':1,'device':'NX769J','os':data['os'],'arch':data['arch'],'stages':STAGES,
            'migration_order':MIGRATION_ORDER,'deferred_policy':data['deferred_policy'],
            'modules':resolved,'native_bindings_complete':all(r['native_binding']=='implemented' for r in rows),
            'catalog_sha256':hashlib.sha256(catalog.read_bytes()).hexdigest(),
            'hardware_qualified':False}


def emit(plan):
    text='#include "Nx769jDriverManager.h"\n'
    text+='const struct nx_driver_definition nx769j_driver_definitions[] = {\n'
    for row in plan['modules']:text+='    {"'+row['name']+'", '+hex(row['dependency_mask'])+'u, '+hex(row['stage_mask'])+'u},\n'
    text+='};\nconst unsigned nx769j_driver_count = '+str(len(plan['modules']))+';\n'
    return text


def emit_bindings(plan, use_pack=True):
    text='#include "Nx769jDriverManager.h"\n'
    for row in plan['modules']:
        if row['native_binding']=='implemented' and (not row.get('externalized') or not use_pack):
            text+='extern const struct nx_driver_ops '+row['native_adapter']['export']+';\n'
        elif row['native_binding']=='implemented' and use_pack:
            text+='extern const unsigned char '+row['pack_symbol']+'[];\n'
    text+='const struct nx_driver_ops *const nx769j_native_driver_adapters[] = {\n'
    for row in plan['modules']:
        if row['native_binding']!='implemented':
            value='0'
        elif row.get('externalized') and use_pack:
            offset=row['index']*32
            value='((const struct nx_driver_ops *)&'+row['pack_symbol']+'['+hex(offset)+'])'
        else:
            value='&'+row['native_adapter']['export']
        text+='    '+value+',\n'
    text+='};\n'
    text+='const struct nx769j_pack_slot nx769j_pack_slots[] = {\n'
    for row in plan['modules']:
        slot=row.get('pack_slot') if row.get('externalized') and use_pack else None
        if slot:
            text+='    {%du, %du, %du, %du},\n' % (slot['text_offset'],slot['text_bytes'],slot['data_offset'],slot['data_bytes'])
        else:
            text+='    {0, 0, 0, 0},\n'
    text+='};\n'
    return text


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--manifest',type=Path,default=ROOT/'package/drivers/modules.json')
    cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args()
    try:
        plan=resolve(args.manifest)
        args.out.mkdir(parents=True,exist_ok=False)
        (args.out/'plan.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf-8')
        (args.out/'Nx769jDriverTable.c').write_text(emit(plan),encoding='utf-8')
        print(f"Resolved {len(plan['modules'])} driver modules; native bindings complete={plan['native_bindings_complete']}")
    except (ValueError,OSError,KeyError) as error:cli.error(str(error))
