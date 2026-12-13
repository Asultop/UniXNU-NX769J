#!/usr/bin/env python3
"""Legacy 9008 helper for full NX769J boot_a images.

The input check only validates the local container. This helper uses a fixed
offset and does not check the handset GPT, back up boot_a or verify readback.

Usage: nx769j-flash-boot.py --image IMG [--wait 240] [--dry-run]
"""
import argparse
import hashlib
import struct
import subprocess
import sys
import time
from pathlib import Path

TOOLS = Path('D:/FastBOOT/NX769J/HyperOS4/Firmware/FlashTool')
PROGRAMMER = TOOLS / 'res' / 'firehose.elf'
SECTOR = 112006
LUN = 4
SECTOR_BYTES = 4096
BOOT_BYTES = 24576 * SECTOR_BYTES


def check_boot_image(image):
    """Reject a raw RAM volume or a partial image before contacting the phone."""
    if not image.is_file() or image.stat().st_size != BOOT_BYTES:
        raise ValueError('Expected a complete 96 MiB boot_a image. Never write payload.img directly.')
    with image.open('rb') as stream:
        header = stream.read(44)
        stream.seek(-64, 2)
        footer = stream.read(4)
    kernel, ramdisk, _, header_size = struct.unpack_from('<4I', header, 8)
    if (header[:8] != b'ANDROID!' or header[40:44] != b'\x04\0\0\0' or header_size != 1584 or
            ramdisk or not 0 < kernel <= BOOT_BYTES - 2 * SECTOR_BYTES or footer != b'AVBf'):
        raise ValueError('Expected an NX769J Android v4 boot image with an AVB footer')


def port_arg(name):
    """The name the vendor tools can actually open.

    Both take a bare COM name and pass it to CreateFile, which resolves a single-digit name
    and fails for two digits: COM10 needs the extended form. The tools report that as a
    port that could not be opened, which reads like a vanished device."""
    return "\\\\.\\" + name

def port_9008():
    from serial.tools import list_ports
    for probe in list_ports.comports():
        if '05C6:9008' in probe.hwid.upper():
            return probe.device
    return None


def hwid_9008():
    from serial.tools import list_ports
    for probe in list_ports.comports():
        if '05C6:9008' in probe.hwid.upper():
            return probe.hwid
    return None


def wait(kernel, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if kernel():
            return True
        time.sleep(1)
    return False


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(args, label):
    print('$ %s' % ' '.join(args), flush=True)
    done = subprocess.run(args, capture_output=True, text=True, timeout=180)
    for stream in (done.stdout, done.stderr):
        for line in stream.splitlines()[-6:]:
            print('  %s' % line, flush=True)
    print('  %s exit %d' % (label, done.returncode), flush=True)
    return done.returncode == 0


def run_capture(args, label):

    print('$ %s' % ' '.join(args), flush=True)

    done = subprocess.run(args, capture_output=True, text=True, timeout=180)

    text = (done.stdout or '') + (done.stderr or '')

    for line in text.splitlines()[-6:]:

        print('  %s' % line, flush=True)

    print('  %s exit %d' % (label, done.returncode), flush=True)

    return done.returncode == 0, text





def selftest():
    assert port_9008() is None or port_9008().startswith('COM')
    assert SECTOR * SECTOR_BYTES == 112006 * 4096
    assert hashlib.sha256(b'abc').hexdigest().startswith('ba7816bf')
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--image', required=False)
    cli.add_argument('--wait', type=int, default=240)
    cli.add_argument('--dry-run', action='store_true')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    image = Path(args.image) if args.image else None
    if image:
        image = image.resolve()
        try:
            check_boot_image(image)
        except (ValueError, OSError) as error:
            print(error)
            return 2
    print('waiting for a 9008 port for up to %d s' % args.wait, flush=True)
    # The port has come and gone between detection and use, so the programmer is retried
    # against whatever port is current rather than the one that was seen first. A programmer
    # that cannot open the handle reports the same error whether the port moved, vanished or
    # was taken, and only a retry tells those apart.
    deadline = time.time() + args.wait
    port = None

    while True:

        port = port_9008()

        if not port:

            if time.time() >= deadline:

                print('no 9008 port appeared')

                return 3

            time.sleep(0.3)

            continue

        print('9008 on %s (%s)' % (port, hwid_9008()), flush=True)

        time.sleep(0.1)

        if port_9008() != port:

            print('  the port went away before the programmer could use it', flush=True)

            time.sleep(0.5)

            continue

        if args.dry_run:

            print('dry run: would upload %s and write %s' % (PROGRAMMER.name, image.name if image else 'no image'))

            return 0

        ok, said = run_capture([str(TOOLS / 'QSaharaServer.exe'), '-v', '3', '-t', '25', '-p', port_arg(port), '-s',
                                 '13:%s' % PROGRAMMER], 'sahara')

        if not ok and ('port_connect' in said or 'Could not connect' in said):
            # A local open failure never reached the device, so the hello it sent is
            # still waiting: retry at once instead of asking for a replug.
            print('  the port could not be opened; retrying at once', flush=True)
            time.sleep(0.5)
            continue
        if not ok:

            # The device sends one hello, at enumeration. A second attempt against the same

            # enumeration can only race a hello that is already gone, so wait for the port to

            # disappear - which is what a replug looks like - before trying again.

            print('  no hello: waiting for the device to be replugged', flush=True)

            while port_9008() is not None:

                if time.time() >= deadline:

                    print('the device stayed enumerated; no fresh hello')

                    return 4

                time.sleep(0.5)

            continue

        subprocess.run(['taskkill', '/F', '/IM', 'QSaharaServer.exe'], capture_output=True)

        time.sleep(1.0)

        print('  programmer stopped, port released', flush=True)

        break

    if not image:
        return 0
    try:
        check_boot_image(image)
    except (ValueError, OSError) as error:
        print(error)
        return 5
    sectors = image.stat().st_size // SECTOR_BYTES
    if not run([str(TOOLS / 'fh_loader.exe'), '--port=%s' % port_arg(port), '--memoryname=ufs', '--sendimage=%s' % image,
                '--start_sector=%d' % SECTOR, '--lun=%d' % LUN, '--noprompt', '--zlpawarehost=1'],
               'sendimage'):
        return 6
    print('%s written: %d sector(s) at %d, sha256 %s' % (image.name, sectors, SECTOR, digest(image)), flush=True)
    run([str(TOOLS / 'fh_loader.exe'), '--port=%s' % port_arg(port), '--reset', '--noprompt'], 'reset')
    return 0


if __name__ == '__main__':
    sys.exit(main())
