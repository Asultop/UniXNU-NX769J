"""Whether the six tools the driver recipe calls exist, and under the names it calls them.

The builder wants Apple's CommandLineTools at /opt/unixnu-linux/CommandLineTools/usr/bin. What it
actually needs is a Mach-O assembler, linker, strip, nm and install_name_tool; LLVM ships all of
those under llvm- prefixes and can target arm64-apple-ios. This maps one name to the other rather
than pretending the Apple download is the only way to satisfy the recipe.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

WSL = 'wsl.exe'
CLT = '/opt/unixnu-linux/CommandLineTools/usr/bin'

# Recipe name to the binaries that can serve it, in order of preference.
TOOLS = {
    'clang': ['clang', 'clang-18', 'clang-17'],
    'install_name_tool': ['llvm-install-name-tool', 'llvm-install-name-tool-18',
                          'llvm-install-name-tool-17', 'install_name_tool'],
    'nm': ['llvm-nm', 'nm'],
    'strip': ['llvm-strip', 'strip'],
    'codesign': ['ldid', 'codesign'],
    # GNU ld cannot emit Mach-O, so it is never an answer for this one.
    'ld64': ['ld64.lld', 'ld64.lld-18', 'ld64.lld-17', 'ld64'],
}


def to_wsl(path):
    """A Windows path as the mount point the distro sees, since quoting a script through wsl.exe eats it."""
    text = str(path).replace('\\', '/')
    return '/mnt/' + text[0].lower() + text[2:]


def wsl(script, timeout=120):
    """Run one shell script inside the default distro, through a file rather than through quotes."""
    scratch = Path(__file__).resolve().parent.parent / 'out' / 'clt-probe.sh'
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_text(script + '\n', encoding='utf-8', newline='\n')
    command = [WSL, '--', 'bash', to_wsl(scratch)] if os.name == 'nt' else ['bash', str(scratch)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    return (done.stdout or '') + (done.stderr or '')


def locate(name, candidates):
    """The first candidate that answers, with the first line of its version."""
    for candidate in candidates:
        path = wsl('command -v %s 2>/dev/null || true' % candidate).strip().splitlines()
        path = path[0].strip() if path else ''
        if path:
            version = wsl('%s --version 2>&1 | head -1' % candidate).strip()
            return path, version
    return '', ''


def provision(names):
    """Symlink the rewrite names into the directory the recipe reads, so the recipe runs unedited."""
    script = ['sudo -n mkdir -p %s' % CLT]
    # First answer wins, so the recipe gets llvm-nm rather than whatever nm happens to be last.
    for name, candidates in names.items():
        for candidate in candidates:
            script.append('if command -v %s >/dev/null 2>&1 && [ ! -e %s/%s ]; then '
                          'sudo -n ln -sf "$(command -v %s)" %s/%s; fi'
                          % (candidate, CLT, name, candidate, CLT, name))
    return wsl('; '.join(script))


def judge(names, locate_fn):
    rows = []
    for name, candidates in names.items():
        path, version = locate_fn(name, candidates)
        rows.append((name, bool(path), (path + ' ' + version).strip()))
    return rows


def selftest():
    # The fixture must exercise the substitution: a script with an unformatted name answers for nothing.
    assert wsl('command -v %s || true' % 'bash').strip().endswith('bash'), 'the probe script is not formatted'
    known = {'clang': '/usr/bin/clang clang version 18', 'nm': '/usr/bin/llvm-nm LLVM 18'}
    rows = judge(TOOLS, lambda name, _: (known[name].split()[0], ' '.join(known[name].split()[1:]))
                 if name in known else ('', ''))
    verdict = dict((name, ok) for name, ok, _ in rows)
    assert verdict['clang'] is True, rows
    assert verdict['nm'] is True, rows
    assert verdict['strip'] is False, rows
    # A missing tool must say so rather than report an empty path as a version.
    assert all(text.strip() for _, ok, text in rows if ok), rows
    assert all(not text.strip() for _, ok, text in rows if not ok), rows
    # A GNU linker is not an answer for ld64; the mapping must not fall back to whatever links.
    assert 'ld' not in TOOLS['ld64'], TOOLS['ld64']
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--provision', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if args.provision:
        provision(TOOLS)
    rows = judge(TOOLS, locate)
    for name, ok, text in rows:
        print('%-18s %-4s %s' % (name, 'ok' if ok else 'gap', text))
    present = sum(1 for _, ok, _ in rows if ok)
    print('%d of %d tool(s) answer; the recipe reads them from %s' % (present, len(rows), CLT))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
