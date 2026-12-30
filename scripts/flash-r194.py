import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

spec = importlib.util.spec_from_file_location('loop', r'C:\AsulTop\UniXNU-NX769J-DPSK\scripts\nx769j-9008-loop.py')
loop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loop)

root = Path(r'D:\Unixnu-build\out\r197-final')
candidate = root / 'candidate'
work = root / 'handset-r197'
work.mkdir(parents=True, exist_ok=False)
expected = {
    'boot_a': 'e3b8b80ade44e62336322616f77e74afc89829c984a287b8c4ade380468a829e',
    'vendor_boot_a': '7b9e61d5ea58a481f47ef0fad8b28c4b15a987e4b03bccc6d5d6d88bd3d78c7c',
}
assert loop.sha256(candidate / 'boot.img') == expected['boot_a']
assert loop.sha256(candidate / 'vendor_boot.img') == expected['vendor_boot_a']
port = loop.require_edl('1-2.1', timeout=60)
kit = loop.find_toolkit(None)
prog = loop.find_programmer(None)
record = {'started_at': loop.utc_now(), 'candidate': expected,
          'partition_write': ['vendor_boot_a', 'boot_a']}
record['edl_session'] = loop.attach_and_configure(kit, port, prog, work)
g = loop.read_partitions(kit, port, work, 'geometry',
                         [('PrimaryGPT', 4, 0, 6, 'gpt4.bin')]) / 'gpt4.bin'
gpt = loop.parse_gpt4(g.read_bytes())
assert loop.resolve_active_slot(gpt)[0] == 'a'
bs, bc = loop.validate_boot_extent(gpt, 'a')
v = gpt['entries']['vendor_boot_a']
vs, vc = v['first_lba'], v['sectors']
assert (bs, bc, vs, vc) == (112006, 24576, 281670, 24576)
print('GPT verified; only boot_a and vendor_boot_a are in scope', flush=True)
loop.write_partition(kit, port, work, 'install-vendor_boot_a', candidate / 'vendor_boot.img',
                     'vendor_boot_a', vs, vc)
loop.write_partition(kit, port, work, 'install-boot_a', candidate / 'boot.img',
                     'boot_a', bs, bc)
got = {}
for name, start, count, file_name in [('boot_a', bs, bc, 'boot.img'),
                                      ('vendor_boot_a', vs, vc, 'vendor_boot.img')]:
    got[name] = loop.sha256(loop.read_partitions(
        kit, port, work, 'readback-' + name, [(name, 4, start, count, file_name)]) / file_name)
if got != expected:
    raise RuntimeError('readback mismatch: ' + repr(got))
record['readback'] = got
raw = work / 'cdc-long.raw'
log = work / 'probe.log'
with log.open('xb') as out:
    proc = subprocess.Popen([sys.executable, '-B', '-u',
                             r'C:\AsulTop\UniXNU-NX769J-DPSK\scripts\probe-usb-console.py',
                             '--usb-id', '1209:316e', '--port', 'COM31', '--seconds', '210',
                             '--out', str(raw)], stdout=out, stderr=subprocess.STDOUT)
    time.sleep(3)
    loop.reset_device(kit, port, work / 'reset')
    rc = proc.wait(timeout=360)
record.update({'finished_at': loop.utc_now(), 'reset': True, 'verified': True,
               'collector_rc': rc, 'cdc_bytes': raw.stat().st_size if raw.exists() else 0})
loop.write_json(work / 'install-record.json', record)
print(json.dumps(record, indent=2))
