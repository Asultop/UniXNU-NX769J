"""Check the allow-list the addon packaging step will ship.

The packaging script defaults to the two test programs and leaves the compositor out on purpose. For
the port that is the wrong default: the boot looks healthy and every window is composed on the software
renderer. This judge reads the default out of the packaging script, applies the plugin decision to it,
and names the command that fixes it.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ADDON = ROOT / 'scripts/make-nx769j-gpu-addon.py'
DEFAULT = re.compile(r"clients = '([^']*)'")
ENTRY = re.compile(r"'addons/([^']+)', 0o([0-7]+), \(clients\.replace")
COMPOSITOR = ('backboardd', 'SpringBoard')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def defaults(text):
    match = DEFAULT.search(text)
    return [part.strip() for part in match.group(1).split(',') if part.strip()] if match else []


def entry_name(text):
    match = ENTRY.search(text)
    return match.group(1) if match else None


def gaps(names, device_for):
    """Processes the compositor needs that the list does not name."""
    return [process for process in COMPOSITOR if not device_for(process, names)]


def selftest():
    device_for = load('clients', HERE / 'nx769j-metal-clients.py').device_for
    text = ADDON.read_text(encoding='utf-8', errors='replace')
    names = defaults(text)
    assert names == ['vktest', 'mtltest'], names
    assert entry_name(text) == 'NativeAdrenoMetal.clients', entry_name(text)
    assert gaps(names, device_for) == ['backboardd', 'SpringBoard'], gaps(names, device_for)
    assert gaps(names + ['backboardd'], device_for) == ['SpringBoard']
    assert gaps(names + ['backboardd', 'SpringBoard'], device_for) == []
    # A list that already names everything must not be reported as a gap.
    assert gaps(['SpringBoard'], device_for) == ['backboardd']
    assert DEFAULT.search('clients = "x"') is None, 'the default is read with single quotes only'
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    device_for = load('clients', HERE / 'nx769j-metal-clients.py').device_for
    text = ADDON.read_text(encoding='utf-8', errors='replace')
    names = defaults(text)
    entry = entry_name(text)
    missing = gaps(names, device_for)
    print('addon entry:   addons/%s' % entry)
    print('default list:  %s' % ', '.join(names))
    print('composer gap:  %s' % (', '.join(missing) if missing else 'none'))
    if missing:
        print('')
        print('the packaging step ships a list that gives the compositor no device, and that failure',
              'is silent: the system boots, every window is composed on the software renderer.')
        print('fix: --clients %s' % ','.join(names + missing))
    print('')
    print('%d of %d compositor processes reach the GPU with the shipped list.' % (
        len(COMPOSITOR) - len(missing), len(COMPOSITOR)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
