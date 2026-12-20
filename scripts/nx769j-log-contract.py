#!/usr/bin/env python3
"""Check console prefixes against the kernel and the packaged GPU probes.

The capture side and the analysis side share nothing but text, so a renamed log line
breaks a verdict silently: the report prints "no NX769J GPU exec line", the milestone
says PARTIAL, and nothing fails loudly. This walks the regular expressions of the
analysis scripts, reduces each to the literal prefix a log line must start with, and
requires that prefix to appear in the producer sources. An unmatched prefix means the analysis
is waiting for a line nothing produces.

Usage: nx769j-log-contract.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ANALYSIS = ["nx769j-capture-report.py", "nx769j-milestone.py", "nx769j-spmi-scan.py"]
PROBES = {
    'MTLBLIT: ': 'package/gpu/metal/mtlblit.m',
    'MTLQC: ': 'package/gpu/metal/mtlblit.m',
    'MTLAIR: ': 'package/gpu/metal/mtlair.m',
    'MTLXPROC: ': 'package/gpu/metal/mtlshare.m',
    'MTLSTREAM: ': 'package/gpu/metal/mtlshare.m',
}
PATTERN = re.compile(r're\.compile\(\s*r?[\'"](.+?)[\'"]\s*\)')
# Prefixes that are fixture-only or generic; they are not a contract with the kernel.
SKIP_PREFIX = ("", " ", "\\s")


def literal_prefix(pattern):
    """The leading run of characters that any match must start with."""
    out, escaped = [], False
    for index, char in enumerate(pattern):
        if escaped:
            out.append(char)
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char in "^.[]()*+?{}|$":
            break
        out.append(char)
    prefix = "".join(out)
    # A trailing partial word is not a contract: "NX769J BATT sca" would match
    # "scan" and "scale" alike, so drop back to the last whole word.
    if prefix and pattern[len(prefix):len(prefix) + 1] not in ("", " ", "\\"):
        cut = max(prefix.rfind(" "), prefix.rfind(":"))
        if cut > 0:
            prefix = prefix[:cut + 1]
    return prefix


def sources():
    paths = [ROOT / path for path in PROBES.values()]
    paths.extend(path for path in (ROOT / 'package').rglob('*') if path.suffix in ('.c', '.cpp', '.h'))
    return [(path, path.read_text(errors='replace')) for path in paths if path.is_file()]


def patterns():
    found = []
    for name in ANALYSIS:
        path = HERE / name
        if not path.exists():
            continue
        for match in PATTERN.finditer(path.read_text(errors="replace")):
            # VK_CLEAR is retained only to replay historical standalone Vulkan logs.
            if name == 'nx769j-capture-report.py' and match.group(1).startswith('part 3: pixels '):
                continue
            found.append((name, match.group(1)))
    return found


# say() in package/gpu prints with this prefix, so the literal inside the source is
# the tail of the line the capture shows. Both forms are a contract; only the
# stripped form is searchable.
SAY_PREFIXES = ("NX769J GPU ", "NX769J ")


def audit(prefixes, bodies):
    rows = []
    for origin, prefix in prefixes:
        if prefix in SKIP_PREFIX or len(prefix) < 4:
            continue
        forms = [(prefix, "")]
        for say in SAY_PREFIXES:
            if prefix.startswith(say) and len(prefix) > len(say) + 3:
                forms.append((prefix[len(say):], " via say() prefix"))
        for form, note in forms:
            where = [path.name for path, text in bodies if form in text]
            if where:
                rows.append((origin, prefix, [name + note for name in where]))
                break
        else:
            rows.append((origin, prefix, []))
    return rows


def selftest():
    bodies = [(Path("a.cpp"), "NX769J BATT scan: xx"), (Path("b.cpp"), "NX769J GPU exec: yy")]
    prefixes = [("x.py", "NX769J BATT scan:"), ("x.py", "NX769J MISSING thing:"), ("x.py", " '")]
    rows = audit(prefixes, bodies)
    assert rows[0][2] == ["a.cpp"], rows
    assert rows[1][2] == [], rows
    assert audit([("x.py", "NX769J GPU pm4 header ")], [(Path("c.cpp"), "pm4 header %08x")])[0][2] \
        == ["c.cpp via say() prefix"], "say prefix form"
    assert len(rows) == 2, rows
    assert literal_prefix("NX769J SHOT1 ") == "NX769J SHOT1 ", literal_prefix("NX769J SHOT1 ")
    assert literal_prefix("NX769J BATT sca(n)?") == "NX769J BATT ", literal_prefix("NX769J BATT sca(n)?")
    assert audit([('report', 'part 3: pixels ')], [(Path('vktest.c'), 'VKTEST: part 3: pixels %08x')])[0][2] == ['vktest.c']
    print("selftest ok")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    found = patterns()
    bodies = sources()
    if not found:
        print("no analysis patterns found")
        return 1
    rows = audit([(name, literal_prefix(pattern)) for name, pattern in found], bodies)
    # The Metal parser has a prefix alternation, not a single literal prefix.
    for tag, source in PROBES.items():
        rows.extend(audit([('GPU probe', tag)], [(p, text) for p, text in bodies if p == ROOT / source]))
    missing = [row for row in rows if not row[2]]
    for origin, prefix, where in rows:
        state = where[0] if where else "NO PRODUCER"
        print("  %-22s %-34r %s" % (origin, prefix, state))
    print("patterns %d, prefixes checked %d, not produced %d" % (len(found), len(rows), len(missing)))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
