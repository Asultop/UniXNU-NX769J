"""Validate the ordered and bounded NX769J Settings timing patch."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
patch = (ROOT / 'patches/nativemetal/ios27/0014-ios27-settings-timing.patch').read_text()

def main():
    markers = [
        'ui-stage=sbs-return', 'ui-stage=fbs-request', 'ui-stage=fbs-callback',
        'ui-stage=fbs-pid', 'ui-monitor second=', 'nxProcessAlive(pid)',
    ]
    for marker in markers:
        assert marker in patch, marker
    assert patch.index('ui-stage=sbs-return') < patch.index('ui-stage=fbs-request')
    assert 'for (int second=0; second<30; ++second)' in patch
    assert 'sleep(20)' in patch

if __name__ == '__main__':
    main()
