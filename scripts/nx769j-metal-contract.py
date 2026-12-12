#!/usr/bin/env python3
"""Report what the Metal plugin has to provide, and how much of the sibling is Rust.

The kernel names a plugin and a class and expects a device back. The sibling frontend shows
what sits behind that name: an Objective-C++ bundle in front of a Rust bridge. Separating the
two matters because the Objective-C++ half is portable by reading it and the Rust half is a
Vulkan driver, so the port's cost is the second number and not the first.

Usage: nx769j-metal-contract.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCH = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2/g1-adrenometal-nx789j.patch'
KERNEL = (ROOT / 'package/gpu/GpuPublish.cpp', ROOT / 'package/gpu/GpuCommand.cpp')

ADDED = re.compile(r'^\+\+\+ b/(.+)$', re.M)
SETPROP = re.compile(r'setProperty\("([^"]+)",\s*"([^"]+)"\)')


def files_in(patch_text):
    """[path] for every file the patch adds."""
    return ADDED.findall(patch_text)


def language(path):
    if path.endswith('.rs'):
        return 'rust'
    if path.endswith('.ll'):
        return 'llvm-ir'
    if path.endswith(('.mm', '.cpp', '.h')) and 'shaders/' not in path:
        return 'objc++'
    return 'other'


def sizing(paths):
    """{language: count} for the file list."""
    counts = {}
    for path in paths:
        counts[language(path)] = counts.get(language(path), 0) + 1
    return counts


def added_lines(patch_text, path):
    """Added lines in the patch for one file."""
    body = patch_text.split('+++ b/' + path, 1)[1]
    end = body.find('+++ b/')
    body = body if end < 0 else body[:end]
    return len([line for line in body.splitlines() if line.startswith('+')])


def kernel_expectations(texts):
    """{name the kernel asks for: [where]} from each setProperty call."""
    wanted = {}
    for name, text in texts:
        for key, value in SETPROP.findall(text):
            wanted.setdefault(value, []).append('%s:%s' % (name, key))
    return wanted


def selftest():
    patch = '+++ b/A.mm' + chr(10) + '+++ b/bridge/B.rs' + chr(10) + '+++ b/shaders/c.ll' + chr(10) + '+++ b/D.h' + chr(10)
    paths = files_in(patch)
    assert paths == ['A.mm', 'bridge/B.rs', 'shaders/c.ll', 'D.h'], paths
    assert sizing(paths) == {'objc++': 2, 'rust': 1, 'llvm-ir': 1}, sizing(paths)
    assert language('shaders/c.ll') == 'llvm-ir'
    wanted = kernel_expectations([('GpuPublish.cpp', 'x->setProperty("MetalPluginName", "NativeAdrenoMetal");')])
    assert wanted == {'NativeAdrenoMetal': ['GpuPublish.cpp:MetalPluginName']}, wanted
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    text = PATCH.read_text(errors='replace')
    paths = files_in(text)
    for name, count in sorted(sizing(paths).items()):
        print('%-10s %d file(s)' % (name, count))
    for path in paths:
        print('  %-42s %s' % (path, language(path)))
    texts = [(p.name, p.read_text(errors='replace')) for p in KERNEL if p.exists()]
    for name, where in sorted(kernel_expectations(texts).items()):
        print('kernel asks for %-24s at %s' % (name, ', '.join(where)))
    rust = len([p for p in paths if language(p) == 'rust'])
    by_language = {}
    for path in paths:
        by_language[language(path)] = by_language.get(language(path), 0) + added_lines(text, path)
    for name, count in sorted(by_language.items()):
        print('%-10s %d added line(s)' % (name, count))
    print('%d of %d file(s) are Rust: the bridge is the cost, not the bundle' % (rust, len(paths)))
    return 0


if __name__ == '__main__':
    sys.exit(main())