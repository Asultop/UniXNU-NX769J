#!/usr/bin/env python3
"""What it takes to produce the driver the plugin loads, and what of it is here.

The plugin refuses to open the device without libvulkan_freedreno.dylib beside its image. The sibling port
builds that driver in WSL from a Mesa tree with its own patches. This lists the recipe's inputs and checks
each one on this host, because a build that cannot start is a different gap from a build that fails.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = ROOT / '3rds/nx789j-hakios-ios26/scripts/gpu2'
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
# What the plugin asks for at runtime, from the lookup that is fatal when it misses.
RUNTIME_NAME = 'libvulkan_freedreno.dylib'


def newest_builder(folder):
    """The highest-numbered turnip builder, since each one builds on the last."""
    found = []
    for path in Path(folder).glob('apply_build_turnip_g*.py'):
        digits = re.search(r'_g(\d+)\.py$', path.name)
        if digits:
            found.append((int(digits.group(1)), path))
    return max(found)[1] if found else None


def recipe(script):
    """The paths and names the builder works with, read from its own constants."""
    text = Path(script).read_text(encoding='utf-8', errors='replace')
    # ROOT may be written as a bare string or wrapped in Path(...), and the rest hang off it.
    root = (re.search(r'^ROOT\s*=\s*(?:Path\()?["\']([^"\']+)["\']', text, re.M) or [None, None])[1]
    def value(name):
        found = re.search(r'^%s\s*=\s*["\']([^"\']+)["\']' % name, text, re.M)
        if found:
            return found.group(1)
        # Most of them are written relative to the tree root, so the root is prepended.
        relative = re.search(r'^%s\s*=\s*ROOT\s*/\s*["\']([^"\']+)["\']' % name, text, re.M)
        if relative and root:
            return root.rstrip('/') + '/' + relative.group(1)
        return None
    return {'root': value('ROOT'), 'mesa': value('MESA'), 'out': value('OUT'),
            'meson': value('MESON'), 'out_name': value('OUT_NAME'), 'patch': value('PATCH_NAME')}


def toolchain(script):
    """The binaries the builder shells out to, read from its own constants."""
    text = Path(script).read_text(encoding='utf-8', errors='replace')
    found = {}
    for name in ('CLT_BIN', 'INT', 'STRIP', 'NM', 'CODESIGN', 'MESON'):
        value = (re.search(r'^%s\s*=\s*f?["\']([^"\']+)["\']' % name, text, re.M) or [None, None])[1]
        if value:
            found[name] = value
    # CLT_BIN is a directory the other three are joined onto with an f-string.
    base = found.get('CLT_BIN')
    for name in ('INT', 'STRIP', 'NM'):
        value = found.get(name)
        if base and value and value.startswith('{'):
            tail = value.split('}', 1)[1].lstrip('/')
            found[name] = base.rstrip('/') + '/' + tail
    return found

def probe(path, distro, sudo=False):
    """One existence question asked inside WSL, as the user or as root."""
    args = ['wsl.exe', '-d', distro, '-e']
    args += ['sudo', '-n'] if sudo else []
    try:
        done = subprocess.run(args + ['test', '-e', path], capture_output=True, timeout=60)
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def in_wsl(path, distro):
    """'present', 'root-only' or 'absent' for an absolute Linux path, asked of WSL.

    The venv and the build tree live under /root, which the login user cannot traverse, so a plain test
    says absent for a file that is there. Those are different findings and are reported apart."""
    if probe(path, distro):
        return 'present'
    if probe(path, distro, sudo=True):
        return 'root-only'
    return 'absent'


def judge(rec, distro='Ubuntu-24.04'):
    """One row per input: what it is, whether it is here, and what it is worth."""
    rows = []
    patch = Path(PATCHES) / rec['patch'] if rec['patch'] else None
    rows.append(('the Mesa patch this build applies', bool(patch and patch.is_file()),
                 rec['patch'] or 'unnamed'))
    for key, what in (('mesa', 'the Mesa source tree'), ('meson', 'the meson from its venv'),
                      ('out', 'the build directory')):
        state = in_wsl(rec[key], distro) if rec[key] else 'absent'
        detail = (rec[key] or 'unnamed') + (' (root only)' if state == 'root-only' else '')
        rows.append((what, state != 'absent', detail))
    # The loader asks for the bare name, so the suffixed output has to be renamed on the way in.
    rows.append(('the output name matches what the plugin opens',
                 rec['out_name'] == RUNTIME_NAME,
                 '%s vs %s' % (rec['out_name'], RUNTIME_NAME)))
    # The toolchain is not a package: the builder calls Apple's CommandLineTools installed inside WSL.
    # Compare bare paths, since the row detail carries a note that is not part of the path.
    seen = {rec[key] for key in ('mesa', 'meson', 'out') if rec[key]}
    for name, path in sorted(toolchain(newest_builder(SCRIPTS)).items()):
        # meson is already an input row; naming it twice would double the count without adding a fact.
        if path in seen:
            continue
        state = in_wsl(path, distro)
        rows.append(('the %s the build calls' % name, state != 'absent',
                     path + (' (root only)' if state == 'root-only' else '')))
    return rows


def selftest():
    assert newest_builder(SCRIPTS) is not None
    import tempfile
    with tempfile.TemporaryDirectory() as room:
        for name in ('apply_build_turnip_g9.py', 'apply_build_turnip_g23.py', 'apply_build_turnip_g17.py'):
            (Path(room) / name).write_text('ROOT = "/root/tree"\nOUT_NAME = "libvulkan_freedreno_gpu23.dylib"\n', encoding='utf-8')
        assert newest_builder(room).name == 'apply_build_turnip_g23.py', newest_builder(room)
        assert recipe(newest_builder(room))['out_name'] == 'libvulkan_freedreno_gpu23.dylib'
    # The real builder names its tree in a Path(...) call, which the root reader has to unwrap.
    real = recipe(newest_builder(SCRIPTS))
    assert real['out_name'] and real['out_name'].startswith('libvulkan_freedreno'), real
    assert real['mesa'] and real['mesa'].startswith('/'), real
    # A builder that names no toolchain must produce no toolchain rows, rather than an empty path.
    with tempfile.TemporaryDirectory() as bare:
        (Path(bare) / 'apply_build_turnip_g1.py').write_text('ROOT = "/root/t"\n', encoding='utf-8')
        assert toolchain(newest_builder(bare)) == {}, toolchain(newest_builder(bare))
    tool = toolchain(newest_builder(SCRIPTS))
    assert tool['CLT_BIN'].endswith('/usr/bin'), tool
    assert tool['NM'] == tool['CLT_BIN'] + '/nm', tool
    rec = real
    rows = judge(rec, 'no-such-distro')
    assert len(rows) == 10, rows
    assert any(what.endswith('CLT_BIN the build calls') for what, _, _ in rows), rows
    assert rows[2][1] is False, rows
    assert rows[-1][1] is False, rows
    # Three states, because a path under /root exists for the builder and not for the login user.
    assert probe('/definitely/not/here', 'no-such-distro') is False
    assert in_wsl('/definitely/not/here', 'no-such-distro') == 'absent'
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--distro', default='Ubuntu-24.04')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    script = newest_builder(SCRIPTS)
    if not script:
        print('no turnip builder in the sibling port')
        return 2
    rec = recipe(script)
    rows = judge(rec, args.distro)
    for what, ok, detail in rows:
        print('%-46s %-4s %s' % (what, 'ok' if ok else 'gap', detail))
    here = sum(1 for _, ok, _ in rows if ok)
    print('%d of %d input(s) present; recipe from %s' % (here, len(rows), Path(script).name))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))