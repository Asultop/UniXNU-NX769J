import hashlib
import json
import re
import zlib
from pathlib import Path

out = Path('/home/alivn/unixnu-out/r195-inputs')
fresh = Path('/home/alivn/unixnu-out/r194-final/inputs/ramdisk').read_bytes()
(out / 'ramdisk').write_bytes(fresh)
names = {'ramdisk', 'trustcache', 'devicetree', 'gpuaddon', 'kernel', 'cmdline', 'driver-pack'}
items = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file() and p.name in names}
header = (out / 'ResidentBinding.h').read_text()
header = re.sub(
    r'(\{"ramdisk",)\d+u,0x[0-9a-f]+u\},',
    lambda m: m.group(1) + f'{len(items["ramdisk"])}u,0x{zlib.crc32(items["ramdisk"]) & 0xffffffff:08x}u}},',
    header,
)
(out / 'ResidentBinding.h').write_text(header)
record = json.loads((out / 'inputs.json').read_text())
record['members'] = {name: hashlib.sha256(value).hexdigest() for name, value in items.items()}
record['binding'] = hashlib.sha256(header.encode()).hexdigest()
(out / 'inputs.json').write_text(json.dumps(record, indent=2) + '\n')
print('updated fresh RAMFS seed', len(fresh), record['members']['ramdisk'], record['binding'])
