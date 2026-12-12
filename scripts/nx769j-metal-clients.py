"""Work out who gets a GPU device, from the client allow-list the plugin reads.

The plugin hands a device to a process only when the allow-list names it, and an absent list allows
everyone. Whether SpringBoard reaches the GPU therefore depends on a text file that ships next to the
bundle, and a list built for the test programs silently leaves the compositor on the software renderer.
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
ADDON = ROOT / '3rd/UniXNU-NX769J/scripts/make-nx769j-gpu-addon.py'
CLIENTS = re.compile(r'addons/(NativeAdrenoMetal\.clients)')
DEFAULT = re.compile(r"clients\s*=\s*'([^']*)'")


def device_for(process, lines):
    """The plugin's decision: no list at all allows everyone, a list allows only its members."""
    if lines is None:
        return True
    names = {line.strip() for line in lines if line.strip() and not line.strip().startswith('#')}
    return process in names


def recovered_plugin():
    spec = importlib.util.spec_from_file_location('imp', HERE / 'nx769j-metal-import.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = module.build(PATCHES)
    entry = files.get('NativeAdrenoMetalPlugin.mm')
    return entry[0] if entry else ''


def addon_defaults():
    """The list the packaging script writes when nobody overrides it."""
    text = Path(ADDON).read_text(encoding='utf-8', errors='replace') if Path(ADDON).exists() else ''
    match = DEFAULT.search(text)
    return [part.strip() for part in match.group(1).split(',') if part.strip()] if match else []


def selftest():
    assert device_for('backboardd', None) is True, 'an absent list allows everyone'
    assert device_for('backboardd', ['vktest', 'mtltest']) is False, 'a list excludes by default'
    assert device_for('mtltest', ['vktest', 'mtltest']) is True
    assert device_for('backboardd', ['# comment', 'backboardd', '']) is True
    assert device_for('SpringBoard', []) is False, 'an empty file is a list that names nobody'
    assert device_for('x', ['  x  ']) is True, 'surrounding space is not part of a name'
    assert CLIENTS.search('addons/NativeAdrenoMetal.clients') is not None
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    plugin = recovered_plugin()
    reads = 'listedClient' in plugin
    print('recovered plugin reads an allow-list: %s' % ('yes' if reads else 'no'))
    defaults = addon_defaults()
    print('packaging default list: %s' % (', '.join(defaults) if defaults else 'none found'))
    print('')
    for label, lines in (
            ('no file', None),
            ('default list', defaults),
            ('plus the compositor', defaults + ['backboardd', 'SpringBoard']),
            ('compositor only', defaults + ['backboardd'])):
        verdicts = []
        for process in ('vktest', 'mtltest', 'backboardd', 'SpringBoard'):
            verdicts.append('%s %s' % (process, 'device' if device_for(process, lines) else 'nil'))
        print('%-20s %s' % (label, '  '.join(verdicts)))
    print('')
    setups = (None, defaults, defaults + ['backboardd', 'SpringBoard'], defaults + ['backboardd'])
    print('SpringBoard reaches the GPU in %d of %d setups.' % (
        sum(1 for lines in setups if device_for('SpringBoard', lines)), len(setups)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
