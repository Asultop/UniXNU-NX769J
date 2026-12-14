# NX769J SM8650 power and CPU firmware

**The CPUCP firmware and its DTB have identical ELF load segments in both
packages.** HyperOS4 changes the always-on processor (AOP) firmware and two
regulator records. Its `vrm_tcs` table adds `smpc1` to both command groups.
The AOP `clock` table stays byte-identical. Keep the existing UniXNU CPU
limits and check the live EPSS lookup table before relying on a row number.

This offline comparison uses a local Python parser on eight files.

* **O** is `D:/FastBOOT/NX769J/Official/9008/`.
* **H** is `D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/`, the supplied
  copy of the installed package.

No firmware ran and no device or guest was contacted. This analysis adds no
boot, storage, display, input or GPU observations. Active slot, loaded build
and selected speed bin remain unknown. Offsets refer to the original files
unless marked as addresses or relative fields.

| Image | File bytes O / H | `PT_LOAD` entries | File-backed load bytes O / H | Result |
| --- | ---: | ---: | ---: | --- |
| `aop.img` | 335872 / 524288 | 9 | 307022 / 307110 | Six segments differ |
| `aop_config.img` | 24576 / 524288 | 2 | 9518 / 9518 | Three bytes differ in the first segment |
| `cpucp_dtb.img` | 16384 / 65536 | 1 | 4156 / 4156 | Same layout and bytes |
| `cpucp.img` | 253952 / 1048576 | 12 | 221286 / 221286 | Same layout and bytes |

H has a zero tail beyond O's length in every pair. Within the common length,
`cpucp.img` differs at 1463 bytes in `0x3c22d..0x3c956` and `cpucp_dtb.img`
at 1476 bytes in `0x21b1..0x28dd`. Both spans fall outside `PT_LOAD`.
Whole-file hashes alone would miss the CPUCP equivalence.

## AOP commands and regulator changes

`aop.img` at `0x1606e` identifies `AOP.HO.5.0-00557-LANAI_E-1.46586.5`
in O and `AOP.HO.5.0-00557-LANAI_E-1.46586.6` in H. The 23 directory entries
start at `0x12acc` and `0x12ae4` respectively. Each holds a name pointer,
a **count of 32-bit words** and a data pointer. Multiplying the count by
four lands exactly on the next table in every case and on the load segment
end for the last one. Compare tables by name because later data moves.

* `vrm_tcs` starts at `0x1f250` in both. It grows from `0x4c` to `0x60`
  words (304 to 384 bytes). O has two groups of three 40-byte records named
  `vrm.aoss`, `smpc3` and `ldob15`. H preserves all six records and appends
  `smpc1` to each group at `0x1f2c8` and `0x1f368`. The new records hold
  `3` and `7` at `+0x1c`. Two words in the 64-byte trailer change from
  `0x7` to `0xf`, consistent with a fourth slot. The phase and mode meanings
  remain unresolved. Both builds already contain `smpc1` in `pdc_tcs`.
* The other 22 tables match, including `vrm`, `arc`, `arc_therm`, the CPR
  tables, `limits`, `ddraux`, the PDC and BCM tables and `clock`. This
  comparison covers the directory only. The segment at `0x1e000` grows by
  80 bytes, the one at `0x31000` by eight, and executable segments also differ.

In `aop_config.img`, all 22 CRC32 keys at `0x1108` match `PM_PROP_*` names
in the paired AOP. The rail arrays hold 53 LDO, 32 SMPS and two BOB records.
The parent pointers and child lists independently recover the same 48 edges
in both packages. The two fields below account for all three changed bytes.

| Resource | Record start | Field | O | H | Interpretation |
| --- | --- | --- | --- | --- | --- |
| `ldom7` | `0x1830` | Two LE16 values at `+4`, `+6` | 2960, 2960 | 2800, 2960 | Only `0x1834..0x1835` change. The lower value drops by 160. |
| `smpc1` | `0x1950` | LE32 at `+0` | `0xe1` | `0x1e1` | Only bit 8 changes at `0x1951`. The following pair remains 1224, 1348. |

The first LE16 value is at most the second in all 87 records.
`ldob14` has 3200, 3200 at `0x13b4`. The [Goodix driver](../package/touch/GoodixBus.cpp)
uses 3200 mV for that rail. This supports reading the pairs as possible
voltage limits. The units, bit 8 semantics and applied voltages remain open.

* `ldom7` shares parent `bobb1` with `ldob14` and ten other rails. The
  Goodix record is unchanged. No consumer of `ldom7` is identified here.
* `smpc1` has nine children, `ldob11`, `ldoc1` through `ldoc3`, `ldog2`,
  `ldom1`, `ldom2`, `ldon1` and `ldon2`. A change to `smpc1` sequencing
  could affect multiple consumers. No recovered edge ties `smpc1` to
  `ldom7` or directly to a CPU supply group.

Keep AOP and its configuration together by build. Neither change establishes
a CPU voltage adjustment or supports replacing firmware to address resets.

## Clock and RPMh evidence

`clock` at O `0x2d1c4` and H `0x2d214` spans `0x17d0` bytes. SHA-256 is
`6dda2663bd59a1b5bc0b715daa906cf3bd0d8b948bc6c7f27fac35db377f30b2`.
Each 40-byte header gives the following word count at `+0x18`. The four
blocks contain 335, 36, 335 and 36 address/value pairs. The last two repeat
the first two payloads with different header fields. Address ranges are
`0x6011f078..0x6019c01c` and `0x94320140..0x94322028` in the table's own
address space. Neither the selected block nor actual rates follow from it.

`PM_PROP_CLK_RSRC` names `clka1` through `clka9` and `clka11`. The first
four have `rfclka1` through `rfclka4` aliases. `clka6` aliases `vrm.xob`.
Other aliases include `smpd4` for `vrm.lcx`, `ldod2` for `vrm.lmx`, `smpi8`
for `vrm.cx` and `smpi3` for `vrm.mx`. Keep these VRM names separate from
ARC level requests and from CPU frequency multipliers.

Both AOP images contain two apparent command database templates at
`0x1e000` and `0x1e5d0`. Each contains 14 level arrays and 14 pairs of
`.lvl` and `.tmr` records. The three entries used by the [read-only survey](../package/battery/adsp/Survey.cpp)
match in all four copies. The `nsp.lvl` and `mxc.lvl` arrays vary between
templates within each build, so template selection matters.

| ARC name | Encoded resource address | LE16 levels through the last nonzero value |
| --- | --- | --- |
| `lcx.lvl` | `0x30030` | 0, 16, 56, 64, 128, 192, 256, 384 |
| `lmx.lvl` | `0x30040` | 0, 16, 192, 256, 384 |
| `xo.lvl` | `0x300d0` | 0, 32, 80, 128 |

Treat these as resource IDs and level codes. Keep the `no-map` reservation
in [nx769j.dts](../dts/nx769j.dts) for the command database at
`[0x81c60000, 0x81c80000)`. The adjacent AOP segment ends at
`0x81c60000` and the configuration starts at `0x81c80000`. Resolve names and slave IDs with the [bounded reader](../package/battery/adsp/CmdDb.h).
The images do not establish the live database, current votes or AP ownership.
Avoid replaying clock tables, changing PLLs, or adding PMIC, RPMh or GPU votes.

## CPUCP and EPSS

`cpucp.img` identifies `CPUCP.FW.1.0-00070-LANAI.EXT-1.46586.4` at `0xd06c`.
In `cpucp_dtb.img`, the `CFGL` segment at `0xe8` names `cpucp_cfg.dtb`.
The 457-byte FDT at `0x124` has SHA-256
`ba10b21d0ceab1fd7cce164e5a8074c6550c0d7e256d49a5f7972b93d85fcbe2`.
Its only node has `chip-id = "sm8650"`.
All eleven remaining properties contain one big-endian cell with value `1`.

* `acd_enable`, `acd_margin_enable`, `aging_enable`, `aging_margin_enable`,
  `avg_enable`, `apm_auto_enable`, `per_core_dcvs_enable`
* `enable_7w_limit`, `temp_threshold_7w`, `gold_frequency_7w`, `goldp_frequency_7w`

CPUCP's eleven name pointers at `0x108dc` match in order. The parser loop at
`0x23b3e..0x23bfa` checks the name and four-byte length and converts the
cell. These values do not establish an active 7 W cap, a temperature in
degrees, a frequency in Hz or per-core EPSS request slots.

Five 24-byte descriptors at `0xd164` pair CPUCP names and APC labels with
bases. The same bases occur at `0xcba8`. The CPU assignments below come from
[the board DTS](../dts/nx769j.dts). `aop_config.img` names `vrm.apc0`,
`vrm.apc1`, `vrm.apc2` among eight target resources at `0x1f18`. The AOP
`limits` table also contains all three names.

| CPUCP label | APC | Base | EPSS domain | NX769J physical cores |
| --- | --- | --- | --- | --- |
| `L3` | APC0 | `0x17d90000` | Separate | None |
| `Silver` | APC0 | `0x17d91000` | d0 | 0-1 Cortex-A520 |
| `Gold` | APC1 | `0x17d92000` | d1 | 5-6 Cortex-A720 |
| `Gold_Plus` | APC1 | `0x17d93000` | d2 | 7 Cortex-X4 |
| `Apc2_Gold` | APC2 | `0x17d94000` | d3 | 2-4 Cortex-A720 |

Preserve all four `0x1000` windows and the split between the A720 groups.
`Gold` and `Gold_Plus` share APC1. Treat their supply as potentially coupled
until the physical regulator mapping is known.

### Candidate frequency tables

CPUCP selects paired pointers from `0x27000` and `0x27140`. The selector
uses two sets of five groups of eight in the order `Silver`, `L3`, `Gold`,
`Gold_Plus`, `Apc2_Gold`. Of 80 positions, 75 are populated. They reference
21 distinct pointer pairs with 573 rows and 13 distinct frequency sequences.

Each pair points to parallel 72-byte and 52-byte rows. Their first two
words agree up to the `0x7fffffff` terminator. In every 52-byte row the
frequency at `+4` equals the low byte at `+8` times 19200 kHz.
The low byte at `+0xc` is 2 on Silver, 3 on regular Gold-family rows
and 1 on candidate boost rows. This classification follows the board's LUT
inventory. The firmware record format differs from the EPSS register format.

The following candidates match the counts, endpoints and final boost value
in [ObserverPolicy.h](../package/cpu/ObserverPolicy.h). Slots are zero-based
positions in CPUCP's arrays. The final column rounds 75% of each regular
maximum down to an available row, before thermal limits.

| Domain | Matching slots | Regular rows | Regular MHz | Boost MHz | D94AP ceiling MHz |
| --- | --- | ---: | --- | --- | ---: |
| d0 | 40-47 | 18 | 364.8-2265.6 | None | Read-only |
| d1 | 56-63 | 29 | 499.2-2956.8 | None | 2188.8 |
| d2 | 70 | 31 | 480-3052.8 | 3110.4, 3187.2, 3244.8, 3302.4, 3340.8, 3398.4 | 2246.4 |
| d3 | 74-79 | 32 | 499.2-3148.8 | None | 2323.2 |

The d2 candidates in slots 64-71 all have the same 31 regular frequencies.
Only slot 70 reaches the policy's boost endpoint. At `0x2ff84`, slot 70 row
36 has tag `0x2401` and 3398400 kHz. Slot 71 ends at row 34 (`0x2cd58`)
with the same tag and 3302400 kHz. Its last four tags encode 33-36 for
rows 31-34. Neither a row's position nor its tag alone establishes what
EPSS accepted.

[RAM run 17](EARLY-CDC.md#d94ap-ram-run-17) recorded d2 request 36 with
several different state samples. [RAM run 23](EARLY-CDC.md#d94ap-ram-run-23)
recorded 26% busy and request 36 on the X4. CDC dropped 0.123 s after the
last ACK. The reset history included SID1 UVLO and PMIC_RB, then SMPL.
The prior captures document an undervoltage event. They leave the actual
clock, the affected rail, battery charge and the cause of the reset open.
The request alone cannot link the event to either firmware change.

## UniXNU constraints

1. Keep CPUCP, its DTB and AOP memory out of general allocation. Use the
   platform handoff and check `p_paddr` and `p_memsz`. CPUCP has a zero-file
   segment of `0x140000` bytes at `0xd8060000` and maps VA `0x17d20000`
   to PA `0xd81c0000`. The DTB segment starts at PA `0xd81f0000`.
   File sizes alone cannot define reservations.
2. Use the [D94AP read-only baseline](../package/cpu/README.md#d94ap-frequency-and-temperature-control)
   (`nx769j-opp-ro=1`) for an unfamiliar build or bin. Physical CPU1 runs
   CDC. Logical CPUs map to `0,3,3,3,1,1,2`. Preserve the
   [SMP checks](../package/cpu/ObserverSmp.h)
   for seven available CPUs, six secondaries, matching MPIDRs and cumulative
   timer and IPI coverage of `0x7f` before the first EPSS mapping.
3. Keep d0 read-only and L3 outside CPU control. The existing [observer](../package/cpu/ObserverEpss.cpp)
   limits control to d1-d3 with a matching live inventory and one request
   slot per domain. Check the live layout at `+0xb0` even when the DTB
   says `per_core_dcvs_enable`. Keep the raw EPSS indices of non-boost XO
   rows at `+0x100`. Recheck the source and the request at `+0x320`, then
   verify readback. Stop on topology loss, a layout mismatch, a failed
   readback or an external request. Keep the [thermal limits](../package/cpu/Tsens.h)
   and the fallback to the lowest regular row on a missing group, a delay
   over 300 ms or a sample of at least 85 C.
4. Keep the XO multiplier separate from the architectural timer frequency.
   Skip alternate-clock rows. Compare requests, the state at `+0x20`, load
   and temperature over the same interval. Measure rate and power
   independently before attributing a reset or claiming a power saving.

## Reproduction

Use the eight whole-file SHA-256 values to identify these builds before
applying the fixed offsets. The comparison uses little-endian ELF32 for
AOP, its configuration and CPUCP, and ELF64 for the CPUCP DTB. It includes
zero-file entries in the layout check. The load hash covers exactly
`p_filesz` bytes per `PT_LOAD` in program header order, excluding gaps and
memory-only tails.

| Image | Set | Whole-file SHA-256 |
| --- | --- | --- |
| `aop.img` | O | `d9a127d02516dd697bd34c61fb51ad6971e6ec0797e0c8baecf505674240b93f` |
| `aop.img` | H | `c1b3912a0caa351da62b22f355baa159c0782f3ed1abef6d0cc05b0499a0afdf` |
| `aop_config.img` | O | `614b129fa5070425be769bbb9eefbe10f874596b5d08f411b9363c2060277d15` |
| `aop_config.img` | H | `851af8f59a90b905171648e947290c0f28208bb2bc8e265d491da41aff0212ec` |
| `cpucp.img` | O | `2352a9c04956b8777eb7eec3e70d77c9e31f38ac473f4801144b367a27626682` |
| `cpucp.img` | H | `b33eb43e623f2de1b37b6ecf00324aeff7e79d51d18cfd85eb3b74dc164d5998` |
| `cpucp_dtb.img` | O | `2c7257f1806a7f9d650cb399e3d85c379f7701e0bdbf1e8caf186477e3db663e` |
| `cpucp_dtb.img` | H | `3fe7effda48fab8b1c1c2441f3dd5817fe11bec41bb3e37711d9279a48a99bc7` |

The common CPUCP load hash is
`da9be175c9b6046e5341300ffb24edcd558ed7f73a9d7b68c995e17496f25430`.
The common CPUCP DTB load hash is
`666311e1f78a94723a44605cb529fe570e1a04c618f6258f883ba76eec2b992e`.

<details>
<summary>Read-only Python check for these eight files</summary>

Run the block with Python 3.13 and its standard library. To keep a local
copy, save it under `out/ios27/ram24/power-re/check.py` and run
`python -B out/ios27/ram24/power-re/check.py` from the board root.
The address translations are specific to these images. For example, AOP
name pointer `0x082114ac` resolves to `vrm_tcs` at O `0x124ac` using the
observed string alias. The first ELF load address alone would not resolve it.

```python
from pathlib import Path
from hashlib import sha256
from struct import unpack_from as get
import re, zlib

root = Path('D:/FastBOOT/NX769J')
paths = ('Official/9008', 'HyperOS4/Firmware/Firmware')
def sha(b): return sha256(b).hexdigest()
def u(b, p): return get('<I', b, p)[0]
def text(b, p): return b[p:b.index(b'\0', p)].decode('ascii')

def loads(b):
    assert b[:4] == b'\x7fELF' and b[5] == 1
    wide = b[4] == 2
    pos, step, count = get('<Q14xHH', b, 32) if wide else get('<I10xHH', b, 28)
    for i in range(count):
        p = pos + i * step
        if u(b, p) != 1: continue
        if wide: _, flags, off, va, pa, n, mem, align = get('<II6Q', b, p)
        else: _, off, va, pa, n, mem, flags, align = get('<8I', b, p)
        assert n <= mem and off + n <= len(b)
        yield (off, va, pa, n, mem, flags, align), b[off:off+n]

def pair(name):
    a, b = [(root / d / (name + '.img')).read_bytes() for d in paths]
    x, y = list(loads(a)), list(loads(b))
    assert len(x) == len(y)
    for data, segments in ((a, x), (b, y)):
        body = b''.join(payload for _, payload in segments)
        print(name, len(data), sha(data), len(segments), len(body), sha(body))
        for hdr, _ in segments: print('load', *map(hex, hdr))
    diff = [i for i, (v, w) in enumerate(zip(a, b)) if v != w]
    assert len(b) > len(a) and not any(b[len(a):])
    print('common span', len(diff), hex(min(diff)), hex(max(diff)), 'equal loads', x == y)
    if name.startswith('cpucp'): assert x == y
    if name == 'aop': assert sum(l != r for l, r in zip(x, y)) == 6
    if name == 'aop_config':
        assert [h for h, _ in x] == [h for h, _ in y]
        assert [h[0]+i for (h, l), (_, r) in zip(x, y)
                for i in range(len(l)) if l[i] != r[i]] == [0x1834, 0x1835, 0x1951]
    return a, b

a, b = pair('aop')
c, d = pair('aop_config')
f, _ = pair('cpucp_dtb')
p, _ = pair('cpucp')
print(text(a, 0x1606e), text(b, 0x1606e), text(p, 0xd06c))

def directory(img, start):
    end = 0x1ef80
    result = {}
    for i in range(23):
        k, words, addr = get('<3I', img, start + i*12)
        key, off = text(img, k - 0x08200000 + 0x1000), addr - 0x81c00000 + 0x1e000
        assert off == end and key not in result
        end = off + 4*words
        result[key] = img[off:end]
        print(key, hex(off), hex(words), sha(result[key]))
    assert end == 0x1e000 + list(loads(img))[2][0][3]
    return result

x, y = directory(a, 0x12acc), directory(b, 0x12ae4)
assert x.keys() == y.keys() and [k for k in x if x[k] != y[k]] == ['vrm_tcs']
assert all(k in x['limits'] for k in (b'vrm.apc0', b'vrm.apc1', b'vrm.apc2'))
assert b'smpc1' in x['pdc_tcs']
o, h = x['vrm_tcs'], y['vrm_tcs']
assert o[:240] == h[:120]+h[160:280]
assert [i for i in range(64) if o[-64+i] != h[-64+i]] == [36, 60]
for z in (o, h):
    print('vrm_tcs', len(z), [(z[i+12:i+20].rstrip(b'\0'), u(z, i+28))
                              for i in range(0, len(z)-64, 40)], get('<8I', z, len(z)-32))
clock, pos, blocks = x['clock'], 0, []
while pos < len(clock):
    words = u(clock, pos+24)
    addrs = get(f'<{words}I', clock, pos+40)[::2]
    print('clock', hex(pos), len(addrs), hex(min(addrs)), hex(max(addrs)))
    blocks.append(clock[pos+40:pos+40+4*words])
    pos += 40 + 4*words
assert pos == len(clock) and blocks[:2] == blocks[2:]
print('clock SHA-256', sha(clock))
assert len(clock) == 0x17d0 and [len(r)//8 for r in blocks] == [335, 36, 335, 36]
assert a[0x1e000:0x1f250] == b[0x1e000:0x1f250]
for base in (0x1e000, 0x1e5d0):
    for i in range(14):
        off = base + 0x1c0 + 48*i
        addr, size, rel = get('<IHH', a, off+16)
        levels = get('<16H', a, base+rel)
        print(a[off:off+8].rstrip(b'\0'), hex(addr), levels)
        assert size == 32 and rel == 32*i

def config(img, cfg):
    delta = 0x81c80000 - 0x1000
    def ptr(off): return u(cfg, off) - delta if u(cfg, off) else 0
    names = {zlib.crc32(k): k.decode()[8:] for k in re.findall(rb'PM_PROP_[A-Z_0-9]+', img)}
    count = u(cfg, 0x10dc)
    props = {names[u(cfg, i)]: ptr(i+4) for i in range(ptr(0x10e0), ptr(0x10e0)+8*count, 8)}
    assert len(props) == len(names) == count == 22
    print('targets', [text(cfg, ptr(props['TARGET_RSRC_INFO']+36*i))
                      for i in range(u(cfg, props['TARGET_RSRC_NUM']))])
    table = ptr(props['CLK_RSRC'])
    print('clocks', [(text(cfg, ptr(i)), text(cfg, ptr(i+4)) if ptr(i+4) else '')
                     for i in range(table, table+16*8, 8) if ptr(i)])
    resources, parents, children = {}, set(), set()
    # The resource and dependency lists each have a slot zero. Rail rows start at zero.
    def resource(addr): return text(cfg, ptr(addr))
    for kind in ('LDO_', 'SMPS_', 'BOB_'):
        for slot in range(14):
            rail, nameset, dep = (ptr(props[kind+k]+4*slot) for k in ('RAIL','RSRC','DEP'))
            if not rail: continue
            for j in range(1, u(cfg, props[kind+'NUM']+4*slot)+1):
                nameptr = nameset + 8*j
                name = resource(nameptr)
                off = rail + 36*(j-1)
                assert name == kind[:3].lower()+chr(97+slot)+str(j)
                lo, hi = get('<2H', cfg, off+4)
                assert lo <= hi
                resources[name] = (hex(off), hex(u(cfg, off)), (lo, hi))
                if ptr(nameptr+4): print('alias', name, text(cfg, ptr(nameptr+4)))
                t = dep + j*16
                if ptr(t): parents.add((resource(ptr(t)), name))
                for m in range(u(cfg, t+8)):
                    children.add((name, resource(ptr(ptr(t+4)+4*m))))
    assert len(resources) == 87 and parents == children and len(parents) == 48
    print('dependencies', sorted(parents))
    assert [sum(n.startswith(k) for n in resources) for k in ('ldo','smp','bob')] == [53,32,2]
    print('ldob14', resources['ldob14'])
    return resources, parents

r, edges = config(a, c)
s, other = config(b, d)
assert edges == other and r.keys() == s.keys()
print('rail differences', [(k, r[k], s[k]) for k in r if r[k] != s[k]])

assert f[0xe8:0xec] == b'CFGL' and text(f, 0x114) == 'cpucp_cfg.dtb'
start = f.index(bytes.fromhex('d00dfeed'))
size, tree, strings = get('>3I', f, start+4)
assert get('>2I', f, start+tree) == (1, 0)
print('FDT', hex(start), size, sha(f[start:start+size]))
pos, props = start+tree+8, {}
while get('>I', f, pos)[0] == 3:
    n, k = get('>II', f, pos+4)
    props[text(f, start+strings+k)] = f[pos+12:pos+12+n]
    pos += 12 + ((n+3) & ~3)
assert get('>2I', f, pos) == (2, 9) and props.pop('chip-id') == b'sm8650\0'
assert list(props) == [text(p, v-0xd81b8000+0xd000) for v in get('<11I', p, 0x108dc)]
assert set(props.values()) == {b'\0\0\0\1'}
print('all one', list(props))
for i in range(5):
    label, apc, idx, _, _, reg = get('<6I', p, 0xd164+i*24)
    assert u(p, 0xcba8+4*i) == reg and idx == i
    print(text(p, label-0x17d02000), text(p, apc-0x17d02000), hex(reg))

slots = {}
for i in range(80):
    left, right = u(p, 0x27000+4*i), u(p, 0x27140+4*i)
    assert bool(left) == bool(right)
    if left:
        # The final segment maps 0xd81dc000 to file offset 0x27000.
        slots.setdefault((left-0xd81b5000, right-0xd81b5000), []).append(i)
total, sequences, gaps = 0, set(), []
for (x, y), indices in slots.items():
    rows = []
    for j in range(40):
        h, khz = get('<II', p, x+72*j)
        q, rate, mult, tag = get('<4I', p, y+52*j)
        if h == 0x7fffffff:
            assert q == h
            break
        assert (h, khz) == (q, rate) and khz == (mult & 255)*19200
        if tag >> 8 != j: gaps.append((indices[0], j, tag >> 8))
        assert tag & 255 in (1, 2, 3)
        if tag >> 8 == 36: print('tag 36', indices, j, hex(y+52*j), hex(tag), khz)
        rows.append((khz, tag & 255))
    else: raise ValueError('no terminator')
    regular = [k for k, t in rows if t != 1]
    boost = [k for k, t in rows if t == 1]
    ceiling = max(k for k in regular if k <= regular[-1]*3//4)
    group = (indices[0] // 8) % 5
    assert len({(i // 8) % 5 for i in indices}) == 1
    if group == 0: assert {t for _, t in rows} == {2}
    if group >= 2: assert all(t in (1, 3) for _, t in rows)
    if group == 3 and indices[0] >= 64:
        if indices[0] == 64: regular_d2 = regular
        assert regular == regular_d2
    print('slots', indices, hex(x), hex(y), len(regular), regular[0], regular[-1],
          ceiling if group >= 2 else '-', boost)
    total += len(rows)
    sequences.add(tuple(k for k, t in rows))
assert (sum(map(len, slots.values())), len(slots), total, len(sequences)) == (75, 21, 573, 13)
assert gaps == [(71, j, j+2) for j in range(31, 35)]
print('index exceptions', gaps)
```

</details>

For an optional static cross-check, use the same `p` bytes and a local
Capstone 5.0.7 installation. The first range compares names and loads paired
pointers. Look for a shift by three for the group, a shift by two for the
pointer size and loads separated by `0x140`. The second range loads the
row strides `0x48` and `0x34`. The third walks the DTB properties.
Only the Python decoder runs.

```python
from capstone import Cs, CS_ARCH_RISCV, CS_MODE_RISCV32, CS_MODE_RISCVC
rv = Cs(CS_ARCH_RISCV, CS_MODE_RISCV32 | CS_MODE_RISCVC)
for lo, hi in [(0x20842, 0x20958), (0x20990, 0x20998), (0x23b3e, 0x23bfc)]:
    for ins in rv.disasm(p[lo:hi], lo):
        print(hex(ins.address), ins.mnemonic, ins.op_str)
```
