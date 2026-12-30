#!/usr/bin/env python3
"""Run the shared VerifiedRoot builder with the resident OS profile's policies."""
from functools import partial
import importlib.util
import os
from pathlib import Path


def main():
    tree = Path.cwd()
    source = tree / 'scripts/build-verified-root.py'
    spec = importlib.util.spec_from_file_location('verified_root_builder', source)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    if os.environ.get('XNU_RESIDENT_IO') == '1':
        policies = Path(os.environ['UNIXNU_DEVICE']) / '.cache/verified-root/policies/ios-27.0.1-24A446'
        if sorted(p.name for p in policies.glob('*.policy.bin')) != ['OS.policy.bin', 'SystemOS.policy.bin']:
            raise ValueError('Expected the D94AP OS and SystemOS policies')
        # The shared CLI calls policy_source() without an argument. Its
        # directory default is bound at import time and predates this profile.
        builder.policy_source = partial(builder.policy_source, policies)
    return builder.main()


if __name__ == '__main__':
    raise SystemExit(main())
