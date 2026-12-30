#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Keep the verified display, parser object and real command line. Bind only the V2 inventory."""
import json
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'runtime422/profile.py'))
CLIENT = runpy.run_path(str(HERE/'client.py'))
need, sha, read = (BASE[k] for k in ('need', 'sha', 'read'))
APP = 'a646b77f1f40709eb802a4508bc19c94178dcd852b3cbc43ebbfd6e971e8dfc2'


def prepare():
    stage = CLIENT['BASE']['STAGE']
    prior = stage/'runtime422/boot43'
    out = stage/HERE.name/'boot44'
    need(sha(prior/'bootargs.json') == BASE['BOOT'] and not out.exists(), 'Boot generation mismatch')
    args = read(prior/'bootargs.json')
    device = args['upstream_gop']
    policy = BASE['api']('sdr_boot/build.py')
    need(args['stock_pexpert'] and args['slot'] == 1030 and args['bytes'] == 988 and
         sha(prior/'bootargs.o') == args['stock_sha256'] == args['object_sha256'] == policy['PE']['STOCK'] and
         sha(prior/'bootargs.txt') == policy['LINE'], 'Different PExpert policy')
    policy['verify']((prior/'bootargs.txt').read_text('ascii'))
    app = out.parent/'boot/source.json'
    need(sha(app) == APP and read(app)['pair_sha256'] == CLIENT['PAIR'] and
         device['pair'] == BASE['PAIR'] and device['plugin'] == BASE['PLUGIN'] and
         device['scan'] == BASE['DISPLAY'] and device['gpu'] == BASE['GPU'] and
         device['d94_nits'] and device['first_absolute'] and device['completed_prefix'],
         'Different display or firmware')
    device.update(pair=CLIENT['PAIR'], plugin=CLIENT['PLUGIN'], parent=BASE['BOOT'],
                  profile_source=sha(HERE/'boot.py'), empty_imports=True)
    args['hardware_tested'] = False
    out.mkdir()
    for name in ('bootargs.o','bootargs.txt'):
        (out/name).write_bytes((prior/name).read_bytes())
    (out/'bootargs.json').write_bytes((json.dumps(args, indent=2, sort_keys=True)+'\n').encode())
    print(sha(out/'bootargs.json'))


if __name__ == '__main__':
    prepare()
