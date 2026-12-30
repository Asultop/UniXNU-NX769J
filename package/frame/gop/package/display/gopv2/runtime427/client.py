#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the graphics inventory against the unchanged R420 system and radio sources."""
import argparse
from functools import partial
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'runtime422/apps.py'))
COMPOSITOR = 'compositor48'
PLUGIN = 'a0d442c951865fb6fd4e8ea674ceac08c7c839233cacdd1ee455cc80c1687ae2'
PAIR = '2b6288e5f57dc911c81383d40062aa5b64fcf2cc285757b2aecde82e82c8f0c4'
VIEW = 'native48'
BYTES = BASE['BYTES']
WCN = BASE['WCN']
origin = partial(BASE['origin'], runtime=HERE.name)
pair = partial(BASE['pair'], generation=COMPOSITOR, pin=PAIR, plugin=PLUGIN)

if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--check', action='store_true')
    BASE['build'](cli.parse_args().check, generation=COMPOSITOR, pin=PAIR, plugin=PLUGIN,
                  runtime=HERE.name, view=VIEW)
