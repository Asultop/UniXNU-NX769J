"""Whether this host can produce the object the plugin needs, and the library it has to be.

The recipe compiles arm64e and then asserts the linked dylib is arm64e. Those are two different claims, and
measuring them apart is what tells a missing input from a wrong tool.
"""
import argparse
import json
import struct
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
import json, os, re, struct, subprocess, tempfile
CLT = %r
out = tempfile.mkdtemp()
# A body with a live frame and a call, so the compiler has a return address to sign.
open(os.path.join(out, "d.c"), "w").write(
    "int leaf(int n){volatile int b[16];for(int i=0;i<16;i++)b[i]=n+i;return b[n&15];}"
    "int probe(int n){char s[64];for(int i=0;i<64;i++)s[i]=(char)n;return s[0]+leaf(n);}")
def run(args):
    return subprocess.run(args, capture_output=True, text=True, cwd=out)
# Signing is not implied by the triple on this toolchain; pac-ret is the flag that turns it on.
run([CLT + "/clang", "-target", "arm64e-apple-ios16.5", "-mbranch-protection=pac-ret", "-O1", "-fPIC",
     "-c", "d.c", "-o", "d.o"])
run([CLT + "/ld64", "-arch", "arm64e", "-dylib", "-undefined", "dynamic_lookup",
     "-platform_version", "ios", "16.5", "16.5", "-o", "l.dylib", "d.o"])
help_text = run([CLT + "/ld64", "--help"]).stdout
# arm64e Darwin signs frames with the A key, so paciasp/autiasp are the mnemonics to count.
# No \b anchors: this probe string is a plain literal, so a backslash-b would arrive as a backspace.
PAC = re.compile(r"(paciasp|autiasp|pacibsp|autibsp|paciza|autiza|pacib|autib|pacia|autia|retab)")
def pacts(path):
    if not os.path.isfile(path):
        return 0
    for tool in ("llvm-objdump-18", "llvm-objdump"):
        done = run([tool, "-d", path])
        if done.returncode == 0:
            return len(PAC.findall(done.stdout))
    return -1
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
    return {"cputype": cputype, "cpusubtype": cpusub, "ftype": ftype, "build": build,
            "pac": pacts(path)}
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
    # Signing is a property of the code, not of the header word: arm64e Darwin uses the A key on frames.
    obj_pac = obj.get('pac') or 0
    dyl_pac = dyl.get('pac') or 0
    rows.append(('and the object signs a frame', obj_pac > 0, '%d signing instruction(s)' % obj_pac))
    rows.append(('and the link keeps them', dyl_pac > 0, '%d in the dylib' % dyl_pac))
    rows.append(('lld even names arm64e', measured['help_names_arm64e'] > 0,
                 '%d mention(s) in ld64 --help' % measured['help_names_arm64e']))
    return rows



def relabel(src, dst):
    """Copy a dylib with its subtype word set to arm64e, since only that word is wrong here."""
    data = bytearray(Path(src).read_bytes())
    magic, cputype, cpusub = struct.unpack('<Iii', data[:12])
    if magic != 0xFEEDFACF or cputype != CPU_TYPE_ARM64:
        raise SystemExit('%s is not an arm64 Mach-O image' % src)
    before = cpusub
    data[8:12] = struct.pack('<I', CPU_SUBTYPE_ARM64E)
    Path(dst).write_bytes(data)
    after = struct.unpack('<I', Path(dst).read_bytes()[8:12])[0]
    return before, after, len(data)

def selftest187():
    good = {'object': {'cputype': CPU_TYPE_ARM64, 'cpusubtype': 2, 'ftype': MH_OBJECT,
                       'build': (2, 0x00100500, 0x00100500), 'pac': 6},
            'dylib': {'cputype': CPU_TYPE_ARM64, 'cpusubtype': 0, 'ftype': MH_DYLIB,
                      'build': (2, 0x00100500, 0x00100500), 'pac': 6},
            'help_names_arm64e': 0}
    rows = dict((what, ok) for what, ok, _ in assess(good))
    assert rows['clang emits an arm64e object'], rows
    assert rows['and names iOS 16.5 as its target'], rows
    assert rows['ld64 links a dylib at all'], rows
    assert not rows['and keeps the arm64e subtype'], rows
    assert not rows['lld even names arm64e'], rows
    # The code half can be right while the header word is wrong, which is the shape this host has.
    assert rows['and the object signs a frame'] and rows['and the link keeps them'], rows
    unsigned = json.loads(json.dumps(good))
    unsigned['object']['pac'] = unsigned['dylib']['pac'] = 0
    rows = dict((what, ok) for what, ok, _ in assess(unsigned))
    assert not rows['and the object signs a frame'] and not rows['and the link keeps them'], rows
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
    relabel_fixture()
    print('selftest ok')


def relabel_fixture():
    """The subtype word is at offset 8 of a thin 64-bit image, and nothing else moves."""
    import tempfile
    head = struct.pack('<IiiIIII', 0xFEEDFACF, CPU_TYPE_ARM64, 0, MH_DYLIB, 0, 0, 0)
    body = bytes(range(32))
    made = Path(tempfile.mkdtemp()) / 'l.dylib'
    made.write_bytes(head + body)
    before, after, size = relabel(str(made), str(made) + '.arm64e')
    assert (before, after, size) == (0, 2, len(head) + len(body)), (before, after, size)
    fixed = Path(str(made) + '.arm64e').read_bytes()
    assert fixed[12:] == head[12:] + body, 'only the subtype word may change'
    assert fixed[:8] == head[:8], 'the magic and cputype must not move'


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
    ap.add_argument('--relabel', metavar='DYLIB', help='write DYLIB.arm64e with the subtype word set')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest187()
        return 0
    if args.relabel:
        before, after, size = relabel(args.relabel, args.relabel + '.arm64e')
        print('%s: subtype %d -> %d, %d bytes, written to %s.arm64e'
              % (args.relabel, before, after, size, args.relabel))
        return 0 if after == CPU_SUBTYPE_ARM64E else 1
    rows = assess(measure187())
    for what, ok, said in rows:
        print('%-38s %-4s %s' % (what, 'ok' if ok else 'gap', said))
    print('%d check(s), %d gap(s)' % (len(rows), sum(1 for _, ok, _ in rows if not ok)))
    return 0


if __name__ == '__main__':
    sys.exit(main187(sys.argv[1:]))