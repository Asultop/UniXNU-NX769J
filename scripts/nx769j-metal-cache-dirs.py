"""Read the shader cache directory choice out of the plugin, since the plugin cannot be imported.

Four candidate directories, each decorated differently, each probed for write access, and a fallback that
opens the device anyway. The difference between them is where a device comes from and where it silently
does not.
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCH = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2/adrenometal-cc0a4e8-nx789j.patch'


def keep(text):
    """The file a patch would produce: context and added lines, without the removed ones."""
    out = []
    for line in text.splitlines():
        if line.startswith(('---', '+++', '@@', 'diff ', 'index ')):
            continue
        if line.startswith('-'):
            continue
        out.append(line[1:] if line.startswith('+') else line)
    return chr(10).join(out)


def body(text, name='static id clientDevice(unsigned port)'):
    at = text.find(name)
    if at < 0:
        return ''
    depth = 0
    started = False
    for index in range(at, len(text)):
        if text[index] == '{':
            depth += 1
            started = True
        elif text[index] == '}':
            depth -= 1
            if started and depth == 0:
                return text[at:index + 1]
    return text[at:]


def layout(source):
    """What each candidate directory is made of, in the order the loop tries them."""
    count = re.search(r'char candidates\[(\d+)\]\[', source)
    if not count:
        return []
    plain = re.search(r'if \(i != (\d+)\) strlcat\(candidates\[i\], "m2v"', source)
    bare = int(plain.group(1)) if plain else None
    rows = []
    for index in range(int(count.group(1))):
        parts = []
        if re.search(r'if \(i == %d\)\s*\{[^}]*com\.apple\.metal' % index, source, re.S):
            parts.append('com.apple.metal')
        if index != bare:
            parts.append('m2v')
        rows.append((index, '/'.join(parts) or 'as given'))
    return rows


def facts(source):
    """The decisions that decide whether a device is created at all."""
    return {
        'pack': (re.search(r'requestedPath\("([A-Za-z0-9_.-]+)", pack', source) or [None, None])[1],
        'import_once': '/imported' in source and 'O_CREAT | O_EXCL' in source,
        'import_when_big': 'bool importNow = big;' in source,
        'fallback_optional': re.search(r'setenv\("METAL2VULKAN_SHADER_CACHE_OPTIONAL", "([01])"', source),
        'fallback_paths': re.findall(r'path = (candidates\[\d\][^;]+);', source),
        'no_cachedir': 'no-cachedir' in source,
        'no_device': '"no-device"' in source,
    }


def selftest():
    sample = (
        'static id clientDevice(unsigned port) {' + chr(10) +
        '    char candidates[4][512] = {};' + chr(10) +
        '    for (unsigned i = 0; i < 4; ++i) {' + chr(10) +
        '        if (i == 2) { strlcat(candidates[i], "com.apple.metal", 512); }' + chr(10) +
        '        if (i != 1) strlcat(candidates[i], "m2v", 512);' + chr(10) +
        '        bool importNow = big;' + chr(10) +
        '        if (i == 0) { const std::string mark = c + "/imported";' + chr(10) +
        '            const int fd = open(mark.c_str(), O_CREAT | O_EXCL | O_WRONLY, 0600); }' + chr(10) +
        '    }' + chr(10) +
        '    if (!device && !usable) { setenv("METAL2VULKAN_SHADER_CACHE_OPTIONAL", "1", 1);' + chr(10) +
        '        const char *path = candidates[2][0] ? candidates[2] : "x";' + chr(10) +
        '    }' + chr(10) +
        '    clientFailure(port, usable ? "no-device" : "no-cachedir", lastError);' + chr(10) +
        '}' + chr(10))
    rows = layout(sample)
    shapes = dict(rows)
    assert shapes == {0: 'm2v', 1: 'as given', 2: 'com.apple.metal/m2v', 3: 'm2v'}, shapes
    found = facts(sample)
    assert found['import_once'] and found['import_when_big'], found
    assert found['no_cachedir'] and found['no_device'], found
    assert found['fallback_optional'][1] == '1', found
    assert body('nothing') == ''
    # A removed line is not part of the file, and the two revisions disagree about which index.
    gone = keep('-  if (i == 0) { com.apple.metal }' + chr(10) + '+  if (i == 2) { com.apple.metal }' + chr(10))
    assert 'i == 0' not in gone and 'i == 2' in gone, gone
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    source = body(keep(PATCH.read_text(encoding='utf-8', errors='replace')))
    gaps = 0
    for index, shape in layout(source):
        print('candidate %d  %s' % (index, shape))
    found = facts(source)
    print('pack                       %s' % found['pack'])
    print('imported once per cache    %s' % found['import_once'])
    print('imported by the compositor %s' % found['import_when_big'])
    print('fallback sets optional     %s'
          % (found['fallback_optional'][1] if found['fallback_optional'] else 'missing'))
    for path in found['fallback_paths']:
        print('fallback path              %s' % ' '.join(path.split())[:56])
    print('names why it is nil        %s'
          % ', '.join(name for name, ok in (('no-cachedir', found['no_cachedir']),
                                           ('no-device', found['no_device'])) if ok))
    for name in ('pack', 'fallback_optional'):
        gaps += 0 if found[name] else 1
    print('%d decision(s) read, %d missing' % (7, gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
