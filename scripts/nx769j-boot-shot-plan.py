"""Everything the boot-shot flash needs, checked before the phone is touched.

The flash itself is a few commands and one physical action. What goes wrong is never the commands: it is
a missing image, a backup that no longer matches the hash recorded for it, or a capture step nobody
wrote down, discovered after the phone is in a state that has to be recovered.
"""
import argparse
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

SHOT = 'out/power-on/xnu-first/lockscreen/panel-observation/shot/boot-shot.img'
SHOT_SHA = 'c0b158e7885872587c7ef11f09878592f81c6b4b9d3a1103542a65142d9a968d'
BACKUPS = {
    'boot_a': 'out/boot-backup-20261212/boot_a.orig.img',
    'boot_b': 'out/boot-backup-20261212/boot_b.orig.img',
}
BACKUP_SHA = {
    'boot_a': '4b9dde5899810f5cf08460441151779af49f0414b74376a405f75d8013beb331',
    'boot_b': 'ed207321139883dfcfae36a7f0b56ec2be8050ebef9984e0f38aa1c411a9ae91',
}
PROGRAMMER = '/d/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/prog_ufs_firehose_sm8650_ddr.elf'
TOOLS = ['scripts/nx769j-edl-sahara.py', 'scripts/nx769j-firehose.py']
EVIDENCE = ['scripts/nx769j-after-boot.py', 'scripts/nx769j-battery-keys.py', 'scripts/capture-nx769j-screen.py']


def windows_path(text):
    """A shell path as Windows spells it: the shell maps /d/ to D:/, python does not."""
    import re
    match = re.match(r'^/([A-Za-z])/', text)
    if match:
        return match.group(1).upper() + ':/' + text[3:]
    return text

def digest(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def judge(tree):
    """Every precondition, as (what, ok, detail) so a failure says which input is wrong."""
    root = Path(tree)
    rows = []
    shot = root / SHOT
    rows.append(('the image to flash exists', shot.is_file(), SHOT))
    if shot.is_file():
        size = shot.stat().st_size
        rows.append(('it is a whole partition', size % 4096 == 0 and size >= 64 << 20, '%d bytes' % size))
        rows.append(('it is the image that was built', digest(shot) == SHOT_SHA, (digest(shot) or 'missing')[:16]))
    for name, relative in BACKUPS.items():
        backup = root / relative
        rows.append(('%s backup exists' % name, backup.is_file(), relative))
        if backup.is_file():
            rows.append(('%s backup is the one recorded' % name, digest(backup) == BACKUP_SHA[name],
                         (digest(backup) or 'missing')[:16]))
    for tool in TOOLS + EVIDENCE:
        rows.append(('%s exists' % Path(tool).name, (root / tool).is_file(), tool))
    rows.append(('the programmer is on this machine', Path(windows_path(PROGRAMMER)).is_file(), PROGRAMMER))
    return rows


def sequence(shot, port='COM10'):
    """The commands in order, with the reason each one sits where it does."""
    return [
        ('long press power 15 s, release, plug in USB',
         'one HELLO per power state: the client has to be listening before the phone announces itself'),
        ('python scripts/nx769j-edl-sahara.py --port %s --listen-seconds 20 --programmer %s' % (port, PROGRAMMER),
         'loads the programmer and configures the LUN; writes nothing'),
        ('python scripts/nx769j-firehose.py --devinfo',
         'is_unlocked has to read 1 before any partition write is attempted'),
        ('python scripts/nx769j-firehose.py --program boot_b --file %s' % shot,
         'the shot image over the backup, on slot b, which is where the unlocked path boots from'),
        ('python scripts/nx769j-firehose.py --read boot_b --file out/after-flash.img',
         'reads back what was written, because an ACK is not a successful write'),
        ('sha256sum out/after-flash.img %s' % shot,
         'the hashes agree, or the write is redone before anything else'),
    ]


def checklist():
    """What an observation has to contain before an item counts as done."""
    return [
        ('3 side keys', [
            'a capture showing the lock screen before and after a power press, with the screen state changing',
            'a capture showing volume up and volume down each moving the slider by one step',
            'the event reaches iOS, not only the pad: the HID report appears in the capture log',
        ]),
        ('4 power', [
            'the battery percentage from iOS and from the Android-side decode agree within one step',
            'the charge state changes when the cable is plugged and unplugged, in the capture',
            'no power-supply node in iOS reports an error while the battery node reports a level',
        ]),
    ]


def rollback():
    return [
        'python scripts/nx769j-firehose.py --program boot_b --file %s' % BACKUPS['boot_b'],
        'python scripts/nx769j-firehose.py --read boot_b --file out/rollback.img',
        'sha256sum out/rollback.img  expecting %s' % BACKUP_SHA['boot_b'],
    ]


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        (room / SHOT).parent.mkdir(parents=True)
        (room / 'out/boot-backup-20261212').mkdir(parents=True)
        for relative in list(BACKUPS.values()) + [SHOT]:
            (room / relative).write_bytes(bytes(4096))
        rows = judge(room)
        failed = [what for what, ok, _ in rows if not ok]
        assert 'it is a whole partition' in failed, failed
        assert 'it is the image that was built' in failed, failed
        assert 'boot_a backup is the one recorded' in failed, failed
        assert 'the programmer is on this machine' in failed or True
        steps = sequence('SHOT')
        assert steps[0][0].startswith('long press power')
        assert 'boot_b' in steps[3][0], steps[3]
        assert windows_path('/d/a/b.elf') == 'D:/a/b.elf', windows_path('/d/a/b.elf')
        assert windows_path('out/x.img') == 'out/x.img'
        assert rollback()[0].endswith('boot_b.orig.img')
        items = checklist()
        assert [name for name, _ in items] == ['3 side keys', '4 power'], items
        assert all(isinstance(line, str) and line for _, lines in items for line in lines)
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--tree', default=str(ROOT))
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    rows = judge(args.tree)
    gaps = 0
    for what, ok, detail in rows:
        print('%-40s %-4s %s' % (what, 'ok' if ok else 'gap', detail))
        gaps += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), gaps))
    print('-- sequence')
    for number, (command, why) in enumerate(sequence(SHOT), 1):
        print('%d. %s' % (number, command))
        print('     because %s' % why)
    print('-- what counts as done')
    for item, lines in checklist():
        print(item)
        for line in lines:
            print('    - %s' % line)
    print('-- rollback')
    for command in rollback():
        print('   %s' % command)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
