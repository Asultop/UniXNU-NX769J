"""What has to be true before the GPU work can start, and what to watch when it does.

The five stages below are ordered by what they can prove. A missing bundle stops the last three, not the
first, so the plan reports which stages are reachable now instead of asking for all of it at once.
"""
import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BOOT = ROOT / 'out/power-on/xnu-first/lockscreen/panel-observation/shot/boot-shot.img'
BUNDLE = ROOT / 'out/gpu-bundle/NativeAdrenoMetal.bundle'
SERIES = ROOT / 'patches/xnu/series'
GPU2 = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(script, *extra):
    """A judge's verdict as its last line, since the plan depends on their answers rather than its own."""
    done = subprocess.run([sys.executable, str(HERE / script)] + list(extra),
                          capture_output=True, text=True, timeout=600, cwd=str(ROOT))
    tail = [line for line in (done.stdout or '').splitlines() if line.strip()]
    return done.returncode, (tail[-1] if tail else ''), (done.stdout or '')


def preconditions():
    rows = []
    rows.append(('the 3/4 image exists and is 96 MiB', BOOT.is_file() and BOOT.stat().st_size == 100663296,
                 sha256(BOOT)[:16] if BOOT.is_file() else 'missing'))
    files = sorted(p.name for p in BUNDLE.iterdir()) if BUNDLE.is_dir() else []
    rows.append(('the bundle carries its Info.plist', 'Info.plist' in files, ', '.join(files) or 'missing'))
    rows.append(('the bundle carries its executable', 'NativeAdrenoMetal' in files,
                 'absent: the plugin cannot be installed yet' if 'NativeAdrenoMetal' not in files else 'present'))
    entries = [line.strip() for line in SERIES.read_text(encoding='utf-8').splitlines() if line.strip()] if SERIES.is_file() else []
    # A count drifts the moment the order grows; what has to hold is that every entry resolves to its patch.
    base = SERIES.parent
    missing = [name for name in entries if not (base / name).is_file()]
    rows.append(('every entry in the kernel series resolves', bool(entries) and not missing,
                 '%d entries, %d missing%s' % (len(entries), len(missing),
                                                (': ' + ', '.join(missing[:2])) if missing else '')))
    patches = sorted(GPU2.glob('*.patch')) if GPU2.is_dir() else []
    rows.append(('the GPU patch set is here', len(patches) > 0, '%d patches' % len(patches)))
    code, verdict, out = run('nx769j-metal-providers.py', '--top', '0')
    owned = re.search(r'(\d+) appear in patch context', out)
    unseen = re.search(r'(\d+) appear in no vendored text', out)
    split = owned and unseen
    rows.append(('the symbol split is measured, not assumed', bool(split),
                 'base %s / unseeable %s' % (owned.group(1), unseen.group(1)) if split else verdict))
    code, verdict, out = run('nx769j-metal-air-target.py')
    counts = re.search(r'(\d+) declaration\(s\): (\d+) editable in place, (\d+) need a recompile', out)
    rows.append(('every AIR target is text, so none is frozen', bool(counts) and counts.group(3) == '0',
                 '%s editable / %s frozen' % (counts.group(2), counts.group(3)) if counts else verdict))
    code, verdict, out = run('nx769j-shader-toolchain.py')
    gaps = re.search(r'(\d+) gap\(s\)', out)
    rows.append(('the shader toolchain is absent, so the retarget waits', bool(gaps) and int(gaps.group(1)) > 0,
                 '%s gap(s) recorded by its own judge' % (gaps.group(1) if gaps else '?')))
    return rows


def stages(bundle_ready):
    """Each stage names what it proves, how it is run, and what a failure looks like."""
    rows = []
    rows.append(('S0 the device reaches iOS with this image',
                 'python scripts/nx769j-boot-capture.py --image out/power-on/xnu-first/lockscreen/panel-observation/shot/boot-shot.img',
                 'a screenshot of SpringBoard, not the Apple logo',
                 'a panic string or a stall before the UI: 1 and 2 regressed, stop here'))
    rows.append(('S1 the Metal stack is present in the log',
                 'grep -cE "AGXAccelerator|IOGPU|MetalPlugin|AGXG" <captured console text>',
                 'a non-zero count with no \'failed to load\' beside it',
                 'zero matches: the plugin never entered the image, so S2 cannot be read'))
    # Measured, not assumed: the software composited build already moves 14 percent of the pixels between
    # consecutive captures, so a pixel difference alone cannot attest the GPU path.
    rows.append(('S2 the frames advance under the Metal renderer, both halves measured',
                 'capture twice, run scripts/nx769j-frame-delta.py A.png B.png, and grep the console for the renderer',
                 'pixels moved above the threshold and the log names Metal as the compositor renderer',
                 'pixels still: nothing redrew; pixels moving but no renderer line: the software path is still'
                 ' the one drawing, which is what the baseline measures for this image'))
    rows.append(('S3 rotation lands on the stored surface',
                 'rotate to landscape, capture, look for stripes at the plane offset',
                 'one continuous image',
                 'stripes or a one-plane shift: the plane offset is applied to the wrong index'))
    rows.append(('S4 the tunables took effect',
                 'grep "Command line:" <captured console text> | grep -o "gpu-[a-z-]*"',
                 'the eight boot arguments named in the tunables judge',
                 'missing arguments: the kernel saw the default, so a broken stage above was not the tunable'))
    return rows


def verdict(rows, bundle_ready):
    met = sum(1 for _, ok, _ in rows if ok)
    if not bundle_ready:
        return met, 'stages S0 and S1 are reachable; S2 to S4 need the plugin executable'
    return met, 'all five stages are reachable'


def selftest():
    rows = [('a', True, ''), ('b', False, '')]
    met, note = verdict(rows, False)
    assert met == 1 and 'S2 to S4' in note, (met, note)
    met, note = verdict(rows, True)
    assert 'all five' in note, note
    # A stage without an expectation cannot be read after the fact, so every stage must have one.
    for name, command, expect, failure in stages(True):
        assert expect and failure and command, name
    assert len(stages(True)) == 5
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = preconditions()
    for what, ok, detail in rows:
        print('%-46s %s  %s' % (what, 'ok  ' if ok else 'gap ', detail))
    bundle_ready = any(what.startswith('the bundle carries its executable') and ok for what, ok, _ in rows)
    met, note = verdict(rows, bundle_ready)
    print('%d of %d precondition(s) met; %s' % (met, len(rows), note))
    for name, command, expect, failure in stages(bundle_ready):
        print('  %s' % name)
        print('    run:   %s' % command)
        print('    see:   %s' % expect)
        print('    wrong: %s' % failure)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
