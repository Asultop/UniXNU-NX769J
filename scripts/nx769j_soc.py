"""Resolve the SM8650 checkout for official builds and standalone host tests."""
import os
from pathlib import Path
import subprocess
import tomllib


def soc_root(device):
    device = Path(device).resolve()
    spec = next(s for s in tomllib.loads((device / 'feeds.toml').read_text())['source']
                if s['kind'] == 'soc' and s['name'] == 'sm8650')
    local = device / 'local.toml'
    if local.is_file():
        for source in tomllib.loads(local.read_text()).get('source', []):
            if source.get('name') == 'sm8650' and source.get('local'):
                return (device / Path(os.path.expandvars(source['local'])).expanduser()).resolve(strict=True)
    # The assembled tree links each kit to its feed. Host-only tests can use
    # the same checkout as a sibling without changing the release feed.
    link = Path.cwd() / 'kits/Sm8550Platform'
    if link.is_symlink():
        root = link.resolve(strict=True).parents[1]
    else:
        root = device.parent / 'UniXNU-sm8650-common'
    head = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    if head != spec['commit'] or not (root / 'kits/Sm8650Platform').is_dir():
        raise ValueError(f'SM8650 checkout differs from feeds.toml: {root}')
    return root
