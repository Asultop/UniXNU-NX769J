"""The partition contract: only validated boot slots and unixnu are writable."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHECKER = REPO / 'scripts' / 'check-partition-safety.py'

BOARD_OK = """[userdata]
first_lba = 115613440
last_lba = 124002047
lba_bytes = 4096
data_bytes = 8589934592

[[userdata.windows]]
name = "OS"

[[userdata.windows]]
name = "SystemOS"

[[userdata.windows]]
name = "Data"
writable = true
"""

DOC_OK = "LBA 115613440 through 124002047 with backup LBA 124002303 data_bytes 8589934592\n"

LOOP_OK = '''"""A loop.
It never writes userdata.
"""
def write_partition():
    target = 'boot_' + slot
    start, count = validate_boot_extent(gpt4, slot)
    build_transfer_xml([(slot, 4, start, count, staged.name)])

raise ValueError(f'{name} overlaps protected partition {other_name}')
'''

LOOP_BAD = '''"""A loop without the promise."""
def write_partition():
    target = 'boot_' + slot
    start, count = validate_boot_extent(gpt4, slot)
    build_transfer_xml([(slot, 4, start, count, staged.name)])
'''

READ_ONLY = '''def read_partitions(parts):
    build_transfer_xml([('PrimaryGPT', 4, 0, 6, 'gpt.bin')])
'''

WRITE_CONTROL = '''def bad_write():
    build_transfer_xml([('PrimaryGPT', 4, 0, 6, 'gpt.bin')])
'''

WRITE_UNKNOWN = '''def bad_write():
    build_transfer_xml([('boot_x', 4, 0, 6, 'boot.img')])
'''


def run(checker, cwd):
    return subprocess.run([sys.executable, str(checker)], cwd=cwd,
                          capture_output=True, text=True, timeout=60)


class PartitionSafetyTests(unittest.TestCase):
    def test_repository_passes(self):
        done = run(CHECKER, REPO)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('PASS partition contract', done.stdout)

    def build(self, board, doc, loop, extra):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / 'scripts').mkdir()
        (root / 'docs').mkdir()
        (root / 'board.toml').write_text(board, encoding='utf-8')
        (root / 'docs' / 'IOS-ROOT-STORAGE.md').write_text(doc, encoding='utf-8')
        (root / 'scripts' / 'nx769j-9008-loop.py').write_text(loop, encoding='utf-8')
        (root / 'scripts' / 'flash-something.py').write_text(extra, encoding='utf-8')
        checker = root / 'scripts' / 'check-partition-safety.py'
        shutil.copyfile(CHECKER, checker)
        return root, checker

    def test_rejects_android_target(self):
        extra = ("import xml.etree.ElementTree as ET\n"
                 "def build():\n"
                 "    return ET.Element('data', physical_partition_number='4',\n"
                 "                      label='userdata')\n")
        root, checker = self.build(BOARD_OK, DOC_OK, LOOP_OK, extra)
        done = run(checker, root)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("writes Android partition 'userdata'", done.stdout)

    def test_rejects_wrong_span(self):
        board = BOARD_OK.replace('last_lba = 124002047', 'last_lba = 124002046')
        doc = DOC_OK.replace('124002047', '124002046')
        extra = "x = 1\n"
        root, checker = self.build(board, doc, LOOP_OK, extra)
        done = run(checker, root)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('expected the 32 GiB unixnu partition', done.stdout)

    def test_rejects_lost_promise(self):
        extra = "x = 1\n"
        root, checker = self.build(BOARD_OK, DOC_OK, LOOP_BAD, extra)
        done = run(checker, root)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("missing safety marker 'It never'", done.stdout)

    def test_rejects_control_partition_write(self):
        root, checker = self.build(BOARD_OK, DOC_OK, LOOP_OK, WRITE_CONTROL)
        done = run(checker, root)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("writes unapproved partition 'PrimaryGPT'", done.stdout)

    def test_rejects_unknown_partition_write(self):
        root, checker = self.build(BOARD_OK, DOC_OK, LOOP_OK, WRITE_UNKNOWN)
        done = run(checker, root)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("writes unapproved partition 'boot_x'", done.stdout)

    def test_allows_control_partition_read(self):
        root, checker = self.build(BOARD_OK, DOC_OK, LOOP_OK, READ_ONLY)
        done = run(checker, root)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('PASS read-only control targets: PrimaryGPT', done.stdout)


if __name__ == '__main__':
    unittest.main()
