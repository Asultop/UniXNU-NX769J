#!/usr/bin/env python3
"""What the 16.5 kernelcache does and does not say about the IOGPU class.

The Metal frontend needs the runtime IOGPU extent to match the 736 bytes it
compiles against, and the runtime IOGPU is Apple's kext from the same kernelcache
the port prelinks. This measures what the cache gives up statically and, just as
importantly, states where the static route stops.

Measured on the 20F66 iPhone10,3 kernelcache:

  50888704 bytes, thin arm64 Mach-O (0xfeedfacf), 25 load commands
  segment table starts at __TEXT 0xfffffff007004000, prelinked text at
     __PRELINK_TEXT 0xfffffff004dd0000 (file 0x978000) and
     __PLK_TEXT_EXEC 0xfffffff005594000 (file 0x113c000)
  the only NUL-terminated "IOGPU" strings sit inside the bundle identifier
     com.apple.iokit.IOGPUFamily, not on their own
  absolute 8-byte pointers to those strings: 0

The last line is the limit: prelinked arm64e text reaches a string with an
adrp/add pair, so a byte scan finds no reference to follow. Reading the class
metaclass therefore needs a disassembler, and the port does not carry one. The
extent stays a runtime question until a capture can ask the kernel.

Usage: nx769j-iogpu-measure.py --kernelcache PATH   |   --selftest
"""
import argparse
import struct
import sys

LC_SEGMENT_64 = 0x19


def parse_segments(mach):
    """(name, vmaddr, vmsize, fileoff, filesize) for every LC_SEGMENT_64."""
    if len(mach) < 32 or struct.unpack_from("<I", mach, 0)[0] != 0xfeedfacf:
        raise ValueError("not a thin 64-bit Mach-O")
    ncmds = struct.unpack_from("<I", mach, 16)[0]
    out, off = [], 32
    for _ in range(ncmds):
        if off + 8 > len(mach):
            raise ValueError("load command table runs past the file")
        cmd, cmdsize = struct.unpack_from("<II", mach, off)
        if cmd == LC_SEGMENT_64 and off + 72 <= len(mach):
            name = mach[off + 8:off + 24].rstrip(b"\x00").decode(errors="replace")
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", mach, off + 24)
            out.append((name, vmaddr, vmsize, fileoff, filesize))
        if cmdsize == 0:
            raise ValueError("zero-sized load command")
        off += cmdsize
    return out


def find_strings(mach, needle):
    """Every offset where needle occurs, as a NUL-terminated string start."""
    hits, at = [], mach.find(needle)
    while at >= 0:
        end = at + len(needle) - 1
        if needle.endswith(b"\x00") and end < len(mach):
            starts_word = at == 0 or mach[at - 1] == 0
            if starts_word:
                hits.append(at)
        at = mach.find(needle, at + 1)
    return hits


def count_refs(mach, vmaddr):
    """How many 8-byte little-endian pointers in the image equal vmaddr."""
    pattern = struct.pack("<Q", vmaddr)
    count, at = 0, mach.find(pattern)
    while at >= 0:
        count += 1
        at = mach.find(pattern, at + 1)
    return count


def to_vm(segments, file_offset):
    for _name, vmaddr, _vmsize, fileoff, filesize in segments:
        if fileoff <= file_offset < fileoff + filesize:
            return vmaddr + (file_offset - fileoff)
    return None


def report(mach, needle=b"IOGPU\x00"):
    segments = parse_segments(mach)
    lines = ["image %d bytes, %d segment(s)" % (len(mach), len(segments))]
    for name, vmaddr, vmsize, fileoff, filesize in segments:
        lines.append("  %-16s vm %#012x size %#08x file %#08x" % (name, vmaddr, vmsize, fileoff))
    hits = find_strings(mach, needle)
    lines.append("standalone %r strings: %d" % (needle, len(hits)))
    for file_offset in hits:
        va = to_vm(segments, file_offset)
        refs = count_refs(mach, va) if va is not None else -1
        lines.append("  file %#x vm %s refs %d" % (file_offset, hex(va) if va else "?", refs))
    if hits and all(to_vm(segments, h) is not None and count_refs(mach, to_vm(segments, h)) == 0
                    for h in hits):
        lines.append("no absolute reference: prelinked arm64e reaches strings through "
                     "adrp/add, so the metaclass is not reachable by a byte scan")
    return lines


def selftest():
    # One LC_SEGMENT_64 covering the whole file, a NUL-terminated string at 0x90 and
    # one absolute pointer to it at 0x10.
    buf = bytearray(0x200)
    struct.pack_into("<I", buf, 0, 0xfeedfacf)
    struct.pack_into("<I", buf, 16, 1)
    struct.pack_into("<II", buf, 32, LC_SEGMENT_64, 72)
    buf[40:48] = b"__TEXT" + b"\x00" * 2
    struct.pack_into("<QQQQ", buf, 56, 0x1000, 0x200, 0, 0x200)
    buf[0x90:0x95] = b"ABCD" + b"\x00"
    struct.pack_into("<Q", buf, 0x100, 0x1090)   # not 0x10: that is ncmds
    data = bytes(buf)
    segments = parse_segments(data)
    assert segments[0][0] == "__TEXT" and segments[0][1] == 0x1000, segments
    assert find_strings(data, b"ABCD" + b"\x00") == [0x90], find_strings(data, b"ABCD" + b"\x00")
    assert count_refs(data, 0x1090) == 1, count_refs(data, 0x1090)
    assert to_vm(segments, 0x90) == 0x1090, to_vm(segments, 0x90)
    print("selftest ok")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--kernelcache", help="path to the decompressed arm64e kernelcache")
    cli.add_argument("--selftest", action="store_true")
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.kernelcache:
        cli.error("--kernelcache or --selftest is required")
    with open(args.kernelcache, "rb") as handle:
        mach = handle.read()
    print("\n".join(report(mach)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
