#!/usr/bin/env python3
"""Upload the firehose programmer over Sahara and keep the session open.

The device answers every packet with END_OF_IMAGE for image thirteen and status
one while an earlier transfer is marked failed, and it emits a real HELLO only
once per power state. Consuming that HELLO without replying silences it until the
next power cycle, so the default mode listens for the HELLO the device sends on
its own after enumeration and never writes before it arrives. --reset is kept for
the case where the device is known to sit on a failed transfer.

Once DONE_RESP arrives the same port speaks firehose XML, so the run finishes by
configuring the session and printing whatever the device answers.
"""
import argparse
import struct
import sys
import time

HELLO = 1
HELLO_RESP = 2
READ_DATA = 3
END_OF_IMAGE = 4
DONE = 5
DONE_RESP = 6
RESET = 7
RESET_RESP = 8

PROGRAMMER_IMAGE_ID = 13

CONFIGURE = (
    '<?xml version="1.0" ?><data><configure MemoryName="ufs" Verbose="0" '
    'AlwaysValidate="0" MaxDigestTableSizeInBytes="8192" '
    'MaxPayloadSizeToTargetInBytes="1048576" ZlpAwareHost="1" '
    'SkipStorageInit="0" /></data>'
)


def packet(cmd, body=b""):
    return struct.pack("<II", cmd, 8 + len(body)) + body


def read_exact(link, count):
    out = b""
    while len(out) < count:
        chunk = link.read(count - len(out))
        if not chunk:
            break
        out += chunk
    return out


def read_packet(link):
    head = read_exact(link, 8)
    if len(head) < 8:
        return None, b""
    cmd, length = struct.unpack("<II", head)
    body = read_exact(link, length - 8) if length > 8 else b""
    return cmd, body


def serve(link, image, hello_body, log=print):
    """Echo the HELLO, serve READ_DATA, finish with DONE. True when accepted."""
    link.write(packet(HELLO_RESP, hello_body[:40]))
    sent = 0
    while True:
        cmd, body = read_packet(link)
        if cmd is None:
            log("silence after %d byte(s)" % sent)
            return False
        if cmd == READ_DATA:
            image_id, offset, length = struct.unpack("<III", body[:12])
            if image_id != PROGRAMMER_IMAGE_ID:
                log("device asked for image %d" % image_id)
            chunk = image[offset:offset + length]
            if len(chunk) != length:
                log("short read at %d: wanted %d, have %d" % (offset, length, len(chunk)))
                return False
            link.write(chunk)
            sent += len(chunk)
            log("served %d byte(s) at %d" % (length, offset))
        elif cmd == END_OF_IMAGE:
            image_id = struct.unpack("<I", body[:4])[0] if body else PROGRAMMER_IMAGE_ID
            link.write(packet(DONE, struct.pack("<II", image_id, 0)))
            log("end of image %d" % image_id)
        elif cmd == DONE_RESP:
            status = struct.unpack("<I", body[4:8])[0] if len(body) >= 8 else 0
            log("done response, status %d, %d byte(s) served" % (status, sent))
            return status == 0
        else:
            log("unexpected packet %d, %d byte(s)" % (cmd, len(body)))
            return False


def configure(link, log=print):
    link.write(CONFIGURE.encode())
    deadline = time.time() + 5
    out = b""
    while time.time() < deadline and b"</response>" not in out:
        chunk = link.read(256)
        if not chunk:
            continue
        out += chunk
    if out:
        log("firehose: " + out.decode("utf-8", "replace")[:200])
    else:
        log("firehose: silence")
    return out


def open_link(port):
    import serial
    return serial.Serial(port, 115200, timeout=1.5, write_timeout=15)


def selftest():
    class Fake:
        """Scripted device: hello, two read requests, end of image, done."""

        def __init__(self, image):
            self.image = image
            self.packets = [
                packet(READ_DATA, struct.pack("<III", PROGRAMMER_IMAGE_ID, 0, 4)),
                packet(READ_DATA, struct.pack("<III", PROGRAMMER_IMAGE_ID, 4, 4)),
                packet(END_OF_IMAGE, struct.pack("<I", PROGRAMMER_IMAGE_ID)),
                packet(DONE_RESP, struct.pack("<II", PROGRAMMER_IMAGE_ID, 0)),
            ]
            self.written = b""

        def write(self, data):
            self.written += data

        def read(self, count):
            if not self.packets:
                return b""
            head = self.packets[0]
            take, rest = head[:count], head[count:]
            if rest:
                self.packets[0] = rest
            else:
                self.packets.pop(0)
            return take

    hello = struct.pack("<IIIIII", HELLO, 48, 3, 1, 0x400, 0)
    body = hello[8:] + b"\x00" * 16
    fake = Fake(bytes(range(8)))
    lines = []
    ok = serve(fake, fake.image, body, log=lines.append)
    assert ok, lines
    echo = packet(HELLO_RESP, body[:40])
    assert fake.written.startswith(echo), "hello echo missing"
    assert bytes(range(4)) in fake.written, "first chunk not served"
    assert fake.written.endswith(packet(DONE, struct.pack("<II", PROGRAMMER_IMAGE_ID, 0))), "done missing"

    # A device that never asks for anything must not be reported as accepted.
    class Quiet(Fake):
        def __init__(self):
            Fake.__init__(self, b"")
            self.packets = []

    assert serve(Quiet(), b"", body, log=lines.append) is False, "silence accepted"

    # The configure step has to survive a device that answers nothing.
    assert configure(Quiet(), log=lines.append) == b""
    print("selftest ok")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM10")
    ap.add_argument("--programmer", default=None)
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--listen-seconds", type=float, default=20.0)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if not args.programmer:
        print("need --programmer")
        return 2
    image = open(args.programmer, "rb").read()
    link = open_link(args.port)
    if args.reset:
        link.write(packet(RESET))
        print("sent reset")
    deadline = time.time() + args.listen_seconds
    cmd, body = None, b""
    while time.time() < deadline:
        cmd, body = read_packet(link)
        if cmd == HELLO:
            break
        if cmd is not None:
            print("  skipping packet %d before hello" % cmd)
    if cmd != HELLO:
        print("no hello within %.0f second(s)" % args.listen_seconds)
        link.close()
        return 1
    version, low, maxlen, mode = struct.unpack("<IIII", body[:16])
    print("hello: version %d, min %d, max command %d, mode %d" % (version, low, maxlen, mode))
    ok = serve(link, image, body, log=lambda line: print(" " + line))
    if ok:
        configure(link, log=lambda line: print(" " + line))
    link.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
