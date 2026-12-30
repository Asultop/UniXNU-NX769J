#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the graphics inventory against the unchanged R420 system and radio sources."""
import argparse
from functools import partial
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'runtime422/apps.py'))
COMPOSITOR = 'compositor44'
PLUGIN = 'bab3a09ffec249ab02a219346eb7543b19c4b257238c877a42637f28bf91ad96'
PAIR = 'e178103842c1c718ad5fbede477e4716c33e30c0e2ac2e188e3c9d95ec10c753'
VIEW = 'native44'
BYTES = BASE['BYTES']
WCN = BASE['WCN']
origin = partial(BASE['origin'], runtime=HERE.name)
pair = partial(BASE['pair'], generation=COMPOSITOR, pin=PAIR, plugin=PLUGIN)

if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--check', action='store_true')
    BASE['build'](cli.parse_args().check, generation=COMPOSITOR, pin=PAIR, plugin=PLUGIN,
                  runtime=HERE.name, view=VIEW)
