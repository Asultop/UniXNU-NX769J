#!/usr/bin/env python3

"""Talk the Sahara protocol on a 9008 port, and upload a device programmer.



The vendor tool waits for the phone without a timeout, so a target that never answers hangs it

and there is nothing to read afterwards. This client reads one packet at a time with a deadline

and prints what it saw, so a silent target is a fact rather than a hang.



Usage:

  nx769j-sahara.py --probe              read the hello packet and stop

  nx769j-sahara.py --upload PROG.elf    answer the read requests and upload the programmer

"""

import argparse

import struct

import sys

import time



HELLO, HELLO_RESP, READ_DATA, DATA, END_TRANSFER, DONE, DONE_RESP = 1, 2, 3, 4, 5, 6, 7

NAMES = {1: 'hello', 2: 'hello-response', 3: 'read-data', 4: 'data', 5: 'end-transfer',

         6: 'done', 7: 'done-response', 8: 'reset', 9: 'error', 0x0e: 'memory-debug'}





class Link:

    def __init__(self, port, baud=115200, timeout=3.0):

        import serial

        self.s = serial.Serial(port, baud, timeout=timeout, write_timeout=timeout)



    def close(self):

        try:

            self.s.close()

        except Exception:

            pass



    def read_exact(self, count):

        out = b''

        while len(out) < count:

            chunk = self.s.read(count - len(out))

            if not chunk:

                break

            out += chunk

        return out



    def packet(self):

        head = self.read_exact(8)

        if len(head) < 8:

            return None, b''

        command, length = struct.unpack('<II', head)

        body = self.read_exact(length) if length else b''

        return command, body



    def send(self, command, body=b''):

        self.s.write(struct.pack('<II', command, len(body)) + body)

        self.s.flush()





def probe(link):

    command, body = link.packet()

    if command is None:

        return 'silent', 'no packet within the deadline'

    name = NAMES.get(command, hex(command))

    if command != HELLO or len(body) < 20:

        return 'unexpected', '%s with %d byte(s)' % (name, len(body))

    version, version_min, max_packet, mode = struct.unpack('<IIII', body[:16])

    return ('hello', 'version %x min %x max packet %d mode %d (%s)'

            % (version, version_min, max_packet, mode,

               {0: 'image transfer', 1: 'command'}.get(mode, 'unknown')))





def upload(link, path, assume_hello=False):

    with open(path, 'rb') as handle:

        image = handle.read()

    if assume_hello:

        link.send(HELLO_RESP, struct.pack('<IIIII', 2, 1, 16384, 0, 0))

        hello, body = HELLO, struct.pack('<IIIII', 2, 1, 16384, 0, 0)

    else:

        hello, body = link.packet()

    if hello != HELLO:

        return 'no hello, cannot upload'

    version = struct.unpack('<I', body[:4])[0] if len(body) >= 4 else 2

    if not assume_hello:

        link.send(HELLO_RESP, struct.pack('<IIIII', version, 1, 4096, 0, 0))

    sent = 0

    deadline = time.time() + 180

    while time.time() < deadline:

        command, body = link.packet()

        if command is None:

            return 'silent after %d byte(s)' % sent

        if command == READ_DATA and len(body) >= 12:

            _image_id, offset, length = struct.unpack('<III', body[:12])

            chunk = image[offset:offset + length]

            link.send(DATA, struct.pack('<II', 13, offset) + chunk)

            sent += len(chunk)

            continue

        if command == END_TRANSFER:

            link.send(DONE)

            command, body = link.packet()

            if command == DONE_RESP:

                return 'uploaded %d of %d byte(s)' % (sent, len(image))

            return 'uploaded %d byte(s), then %s' % (sent, NAMES.get(command, command))

        if command == DONE_RESP:

            return 'uploaded %d of %d byte(s)' % (sent, len(image))

        return 'unexpected %s after %d byte(s)' % (NAMES.get(command, command), sent)

    return 'deadline passed after %d byte(s)' % sent





def selftest():

    class Fake:

        def __init__(self, packets):

            self.packets = list(packets)

            self.written = []

        def packet(self):

            return self.packets.pop(0) if self.packets else (None, b'')

        def send(self, command, body=b''):

            self.written.append((command, body))

    hello = struct.pack('<IIII', 2, 1, 4096, 0) + b'\0' * 4

    state, detail = probe(Fake([(HELLO, hello)]))

    assert state == 'hello' and 'max packet 4096' in detail, detail

    assert probe(Fake([])) == ('silent', 'no packet within the deadline')

    class FakeLink(Fake):

        pass

    link = FakeLink([(HELLO, hello),

                     (READ_DATA, struct.pack('<III', 13, 0, 4)),

                     (READ_DATA, struct.pack('<III', 13, 4, 2)),

                     (END_TRANSFER, b''),

                     (DONE_RESP, b'')])

    import tempfile, os

    with tempfile.NamedTemporaryFile(delete=False, suffix='.bin') as handle:

        handle.write(b'abcdef')

        name = handle.name

    said = upload(link, name)

    os.unlink(name)

    assert said == 'uploaded 6 of 6 byte(s)', said

    assert [c for c, _b in link.written] == [HELLO_RESP, DATA, DATA, DONE], link.written

    print('selftest ok')





def main():

    cli = argparse.ArgumentParser(description=__doc__)

    cli.add_argument('--port', default='COM10')

    cli.add_argument('--probe', action='store_true')

    cli.add_argument('--upload')

    cli.add_argument('--assume-hello', action='store_true')

    cli.add_argument('--selftest', action='store_true')

    args = cli.parse_args()

    if args.selftest:

        selftest()

        return 0

    link = Link(args.port)

    try:

        if args.upload:

            print(upload(link, args.upload, args.assume_hello))

        else:

            print('%s: %s' % probe(link))

    finally:

        link.close()

    return 0





if __name__ == '__main__':

    sys.exit(main())