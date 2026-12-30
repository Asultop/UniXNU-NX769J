#!/usr/bin/env python3
"""Build and audit a standalone NX769J kernel for loader-entry qualification.

This produces no boot image and does not qualify resident drivers or rootfs.
The entry-only archive permits deferred bindings; runtime bring-up must select
platform explicitly. Full resident release assembly keeps its binding gate.
"""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def build(args):
    config=ROOT/'configs/nx769j_ios27_entry_defconfig'
    if 'CONFIG_XNU_KERNEL_CHAINED_FIXUPS=n' not in config.read_text():
        raise ValueError('entry kernel requires XNU-owned threaded starts')
    core=args.core.resolve(); out=args.out.resolve()
    if not (core/'unixnu').is_file():raise ValueError('UniXNU checkout required')
    env=dict(os.environ,XNU_RESIDENT_DRIVERS_REQUIRE_BINDINGS='0')
    if args.header_fallback:env['UNIXNU_XNU_HEADER_FALLBACK']=str(args.header_fallback.resolve())
    common=['-D',str(ROOT),'--out',str(out)]
    commands=[['./unixnu','defconfig','nx769j_ios27_entry_defconfig',*common],
              ['./unixnu','build','kernel',*common,'--skip-prelink','-j',str(args.jobs)]]
    for command in commands:subprocess.run(command,cwd=core,env=env,check=True)
    kernel=out/'nx769j/ios-27.0.1-24A446/nx769j_ios27_entry/kernel/kernel.macho'
    report=runpy.run_path(str(ROOT/'scripts/audit-nx769j-native-kernel.py'))['audit'](kernel)
    report.update(device='NX769J',os_profile='ios-27.0.1-24A446',entry_qualification_only=True,
                  commands=commands,required_bringup_profile='platform',
                  resident_driver_qualification=False,device_write=False)
    receipt=kernel.with_suffix('.entry.json')
    temporary=receipt.with_suffix('.tmp');temporary.write_text(json.dumps(report,indent=2)+'\n')
    temporary.replace(receipt)
    print(f'Standalone entry kernel: {kernel}\nsha256={report["sha256"]}\nreceipt={receipt}')
    return report


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--core',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True,help='separate output root for this standalone configuration')
    cli.add_argument('--jobs',type=int,default=8)
    cli.add_argument('--header-fallback',type=Path,help='same-profile source tree containing verified cached public headers')
    try:
        args=cli.parse_args()
        if args.jobs<1:raise ValueError('jobs must be positive')
        build(args)
    except (ValueError,OSError,subprocess.CalledProcessError) as error:cli.error(str(error))
