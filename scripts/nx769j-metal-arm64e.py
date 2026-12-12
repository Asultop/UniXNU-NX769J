"""Whether this host can produce the object the plugin needs, and the library it has to be.

The recipe compiles arm64e and then asserts the linked dylib is arm64e. Those are two different claims, and
measuring them apart is what tells a missing input from a wrong tool.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRATCH = ROOT / 'out/cdc-shot-host/arm64e-probe.py'
MOUNT = '/mnt/c/AsulTop/UniXNU-NX769J-DPSK/out/cdc-shot-host/arm64e-probe.py'
CLT = '/opt/unixnu-linux/CommandLineTools/usr/bin'

CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 2
MH_OBJECT, MH_DYLIB = 1, 6
PLATFORMS = {1: 'macos', 2: 'ios', 3: 'tvos', 4: 'watchos', 7: 'ios-sim'}

PROBE = '''
import json, struct, subprocess, tempfile, os
CLT = %r
out = tempfile.mkdtemp()
open(os.path.join(out, "d.c"), "w").write("int probe(void){return 42;}")
def run(args):
    return subprocess.run(args, capture_output=True, text=True, cwd=out)
run([CLT + "/clang", "-target", "arm64e-apple-ios16.5", "-c", "d.c", "-o", "d.o"])
run([CLT + "/ld64", "-arch", "arm64e", "-dylib", "-platform_version", "ios", "16.5", "16.5", "-o", "l.dylib", "d.o"])
help_text = run([CLT + "/ld64", "--help"]).stdout
def headers(path):
    if not os.path.isfile(path):
        return None
    data = open(path, "rb").read()
    magic, cputype, cpusub, ftype, ncmds, sizeofcmds, flags = struct.unpack("<IiiIIII", data[:28])
    at = 32
    build = None
    for _ in range(ncmds):
        cmd, size = struct.unpack("<II", data[at:at + 8])
        if cmd == 0x32:
            platform, minos, sdk = struct.unpack("<III", data[at + 8:at + 20])
            build = (platform, minos, sdk)
        at += size
    return {"cputype": cputype, "cpusubtype": cpusub, "ftype": ftype, "build": build}
print(json.dumps({"object": headers(os.path.join(out, "d.o")),
                  "dylib": headers(os.path.join(out, "l.dylib")),
                  "help_names_arm64e": help_text.lower().count("arm64e")}))
'''


def version(word):
    """A packed Mach-O version as major.minor.patch, the way otool prints it."""
    return '%d.%d.%d' % ((word >> 16) & 0xFFFF, (word >> 8) & 0xFF, word & 0xFF)


def assess(measured):
    rows = []
    obj = measured['object'] or {}
    dyl = measured['dylib'] or {}
    obj_ok = obj.get('cputype') == CPU_TYPE_ARM64 and obj.get('cpusubtype') == CPU_SUBTYPE_ARM64E
    rows.append(('clang emits an arm64e object', obj_ok, 'cpusubtype %s' % obj.get('cpusubtype')))
    build = obj.get('build')
    platform = PLATFORMS.get(build[0], 'platform %d' % build[0]) if build else 'no LC_BUILD_VERSION'
    rows.append(('and names iOS 16.5 as its target',
                 bool(build) and build[0] == 2 and version(build[1]) == '16.5.0',
                 '%s %s' % (platform, version(build[1]) if build else '')))
    rows.append(('ld64 links a dylib at all', dyl.get('ftype') == MH_DYLIB, 'ftype %s' % dyl.get('ftype')))
    rows.append(('and keeps the arm64e subtype', dyl.get('cpusubtype') == CPU_SUBTYPE_ARM64E,
                 'object 2, linked dylib %s' % dyl.get('cpusubtype')))
    rows.append(('lld even names arm64e', measured['help_names_arm64e'] > 0,
                 '%d mention(s) in ld64 --help' % measured['help_names_arm64e']))
    return rows


def selftest187():
    good = {'object': {'cputype': CPU_TYPE_ARM64, 'cpusubtype': 2, 'ftype': MH_OBJECT,
                       'build': (2, 0x00100500, 0x00100500)},
            'dylib': {'cputype': CPU_TYPE_ARM64, 'cpusubtype': 0, 'ftype': MH_DYLIB,
                      'build': (2, 0x00100500, 0x00100500)},
            'help_names_arm64e': 0}
    rows = dict((what, ok) for what, ok, _ in assess(good))
    assert rows['clang emits an arm64e object'], rows
    assert rows['and names iOS 16.5 as its target'], rows
    assert rows['ld64 links a dylib at all'], rows
    assert not rows['and keeps the arm64e subtype'], rows
    assert not rows['lld even names arm64e'], rows
    better = json.loads(json.dumps(good))
    better['dylib']['cpusubtype'] = 2
    better['help_names_arm64e'] = 4
    rows = dict((what, ok) for what, ok, _ in assess(better))
    assert rows['and keeps the arm64e subtype'] and rows['lld even names arm64e'], rows
    wrong = json.loads(json.dumps(good))
    wrong['object']['build'] = (1, 0x00100500, 0x00100500)
    rows = dict((what, ok) for what, ok, _ in assess(wrong))
    assert not rows['and names iOS 16.5 as its target'], rows
    assert version(0x00100500) == '16.5.0', version(0x00100500)
    print('selftest ok')


def measure187():
    SCRATCH.parent.mkdir(parents=True, exist_ok=True)
    SCRATCH.write_text(PROBE % CLT, encoding='utf-8')
    done = subprocess.run(['wsl.exe', '--', 'python3', MOUNT], capture_output=True, text=True, timeout=600)
    text = (done.stdout or '').strip().splitlines()
    if not text:
        raise SystemExit('the probe said nothing: %s' % (done.stderr or '')[:200])
    return json.loads(text[-1])


def main187(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest187()
        return 0
    rows = assess(measure187())
    for what, ok, said in rows:
        print('%-38s %-4s %s' % (what, 'ok' if ok else 'gap', said))
    print('%d check(s), %d gap(s)' % (len(rows), sum(1 for _, ok, _ in rows if not ok)))
    return 0


if __name__ == '__main__':
    sys.exit(main187(sys.argv[1:]))