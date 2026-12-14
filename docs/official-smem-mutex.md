# NX769J SMEM TCSR mutex 3 for RAM36

SMEM uses a 32-bit register at **`0x01f43000`**. The AP claims it with
**`1`** and releases it with **`0`**. An existing `1` cannot identify the
calling CPU, thread or boot generation. Treat it as busy on entry.

## Evidence and address

The [RAM29 inputs](official-uefi-comparison.md#inputs-and-method) in
`out/ios27/ram29/{O,H}SmemDxe` match the respective `uefi.img` payloads
from `Official/9008` and `HyperOS4/Firmware/Firmware` under `D:/FastBOOT/NX769J`.
Their `.text` sections match byte for byte. Capstone offsets below are PE
RVAs for EFI and `.text` offsets for the Android modules. This is static
analysis. Live access, ownership and handoff state remain unverified.

- In all four Pineapple DTBs per `vendor_boot.img` and the saved ABL tree,
  `/reserved-memory/smem_region@81d00000` has `hwlocks = <2 3>`. Phandle 2
  selects `/soc/hwlock` (`qcom,tcsr-mutex`). Its `syscon = <0xa5 0 0x1000>`
  resolves to `/soc/syscon@1f40000`, giving `0x01f40000 + 0 + 3 * 0x1000`.
  SMEM is the only listed consumer of slot 3. `/soc/ipclite` uses slot 11.
- Independently, `SmemDxe` at `0x3574-0x35a4` builds the pointer table at
  `0x85f8`. The base word at `0x7330` plus slot 3 at `0x7334 + 3 * 4` gives
  `0x01f00000 + 0x43000 = 0x01f43000` in both images.

## SmemDxe critical section

The v12 allocator takes lock 3 at `0x2c90-0x2c94` and calls lookup at
`0x2c9c`. Lookup takes lock 3 again at `0x2e50-0x2e54`, reads both partition
free pointers, walks item headers and unlocks on hit or miss at `0x2f88-0x2f9c`.
The outer allocation publishes the uncached or cached free pointer at `0x2d14`
or `0x2de0`, executes `dmb sy` via `0x2df0 -> 0x5488`, then unlocks at `0x2df8`.

- `0x3668` initializes `SMEMLOCK`. The wrapper at `0x3720` takes this local
  lock and increments the counter at `0x8650 + 4 * slot` before hardware
  acquisition. At `0x3798` only the transition from depth one to zero calls
  hardware release. The wrapper then drops the local lock.
- `0x34a4-0x34c8` accepts an existing `1` immediately. Otherwise it writes
  `1` and reads back the full word until it equals `1`, with no visible
  retry bound. This supports the nested lookup above.
- `0x3500-0x350c` reads the owner and stores zero only for an exact `1`.
  A mismatch branches to the diagnostic and assertion at `0x3538` without
  clearing the register. The helper has no post-clear readback.

## Android reservation and release

Both stock `vendor_boot.img` ramdisks contain `lib/modules/smem.ko` and
`qcom_hwspinlock.ko`. Each module's `.text` and `.rela.text` match across
builds. `smem.ko` resolves `hwlocks` entry zero and requests that specific
lock at `0xa20-0xa30`. This reserves it locally. Probe, allocation and lookup
separately call `__hwspin_lock_timeout` with argument `1000` and pair it with
`__hwspin_unlock` at `0xa48/0xa78`, `0x6c/0xc0` and `0x324/0x384` respectively.

`qcom_hwspinlock_trylock` requests `1` and checks for exact readback at
`0x260-0x280`. On unlock a read error skips the clear. **An owner mismatch
still requests a clear** after logging (`0x2f4 -> 0x34c -> 0x360 -> 0x2f8`,
zero update at `0x310`). Do not copy that mismatch path into the adapter.

## RAM36 owner precautions

Follow the [endpoint contract](official-smp2p.md#owner-integration). Reserve
slot 3 across all local SMEM users and exclude reentry. Without an exclusive
AP handoff, stay read-only. Bound acquisition, claim only from an observed
zero and require exact `1` readback. Never adopt or force-clear a prior claim.

Keep the SMEM publication barriers. Release once per successful claim, only
while local ownership is recorded and the register still reads `1`. Verify
release before notification. A peer can acquire immediately after the clear,
so never repeat a zero write to chase a zero readback. On ambiguous acquisition
or release, stop further transactions and suppress the doorbell. The mutex
alone grants no item access, generation, ADSP startup or power authorization.
