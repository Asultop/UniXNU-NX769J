# NX769J GMU SID 5 and disabled context handoff

The GMU takes an exact SID 5 match. The ordinary stock stage-1 ASID equals
its allocated bank number. **Neither the bank nor the stream slot is fixed.**
The [RAM34 capture](official-gmu-runtime.md#d94ap-ram34) has 51 rejected
supply checks and no stream inventory. It establishes no ownership.

## Evidence from both releases

I checked DTB 2 from `Official/9008` and `HyperOS4/Firmware/Firmware` under
`D:/FastBOOT/NX769J`. Both GMU nodes have `iommus = <0xfc 5 0>` and
`qcom,iommu-dma = "disabled"`. Neither requests `qcom,iommu-group` or
`qcom,iommu-defer-smr-config`. User, LPAC and secure have IDs 0, 1 and 2.
Both providers have the three-level option and `qcom,actlr = <0 0x3ff 0x32b>`.

Use the [ELF and ramdisk reader](official-gmu-smmu.md#offline-reproduction)
and the [KGSL comparison](official-gmu-runtime.md#offline-comparison).
`K` and `S` below are hex `.text` offsets in `msm_kgsl.ko` and `arm_smmu.ko`.
Both KGSL pairs of `.text` and `.rela.text` match. The 224,432-byte SMMU
modules start at decoded `newc` offsets `0x1d9d0` and `0x1db08` respectively.
Their `.text`, `.rela.text`, `.rodata`, `.rela.rodata` and `.rela.data`
match, including the implementation and domain callback tables. SMMU `.text`
SHA-256 is `686827157f0e208678f21d100130c9b7425188b8976d0dc741a1fde707a8ba71`.
This is offline ELF64 relocation and AArch64 disassembly evidence.

## Stock allocation and release

1. **Stream reservation.** `S+4eb0-4f14` packs the mask above the ID.
   Device probe calls `arm_smmu_master_alloc_smes` at `S+4778`. Under the
   provider mutex at `+0x78`, it remembers the first free slot but continues
   looking for a covering entry. With old and new masks `a` and `b`, and ID
   difference `d = old ^ new`, reuse requires `(b & ~a) == 0` and
   `(d & ~a) == 0`. Other overlaps where `(d & ~(a | b)) == 0` fail with
   `-22`. The 8-byte SMR record has separate valid and allocated bytes at
   `+4` and `+6`. The 24-byte S2CR record holds a group pointer, reference
   count at `+8` and bank at `+0x14` (`S+6b6c-6cc4`). Initial programming
   orders S2CR before SMR (`S+6dd4-6e1c`). A masked match can already cover
   SID 5. An invalid SMR can still have a software owner.
2. **Group and domain.** `S+4bc0-4da8` checks group consistency, reuses a
   group or creates one, calls the provider and stores the group in each
   S2CR record. `S+c020-c0dc` rejects conflicting ACTLR values within a
   group. `K+3b4d0-3b51c` allocates a platform domain, requests fault model
   4, attaches the GMU device and registers the handler. `S+4208-4228`
   accepts the model only before association. The caller ignores that return.
   Attach failure frees and clears the domain (`K+3b74c-3b770`).
3. **Bank.** `S+5054-505c` serializes first domain initialization. The
   Adreno v500 callback at `.rodata+e18` runs through `S+5654-5698` before
   the generic fallback. `S+c250-c314` searches `[0,2)` if any ID matches
   `SID & 0xfffe == 0`. Otherwise it searches `[2,NUMCB)` in the shared
   bitmap at provider `+0x40`. The atomic test and set retries a lost race
   and returns `-28` on exhaustion. Secure SID 2 can claim CB2 before GMU.
4. **ASID.** ID0 `0x4c017e18` has stage 1 and lacks stage 2. Follow
   `S+288c-28cc`, `547c-54d8` and `5538-5584` to stage enum 0 and CBAR
   type 1. At `S+57ac-5814` the driver stores the bank byte, compares the
   **stage enum** with 1 and conditionally increments the bank for that
   other stage. It stores the unchanged stage-1 value in the halfword at
   domain base `+0x32`. The getters at `S+40b4-4154` read `+0x30` and
   `+0x32` under the domain mutex and reject an unassociated domain.
   `S+70c0-70f4` shifts the halfword left 48 into both TTBRs. SID 5 skips
   the graphics upper-region quirk at `S+b100-b1fc`, so only TTBR0 gets
   the root. No separate ASID allocator appears on this path.
5. **Attachment.** `S+59d0-5a74` builds the context, calls the group ACTLR
   hook (`S+b234-b2a4`), writes the bank and requests its IRQ. IRQ failure
   records `0xff` and rejoins the attach path at `S+5a90-5ab0`. A successful
   attach alone cannot prove IRQ service. The same-provider check and route
   update at `S+5364-53fc` run under a separate stream lock for the update.
   Decode the bank from the low byte. `S+6a34-6a9c` also sets `0x300` and
   handles extended IDs. The group SID switch (`S+3e84-3ea4`, `6844-6950`)
   can toggle validity without releasing the slot.
6. **Release.** `K+3b1e4-3b208` detaches, frees and clears the domain.
   `S+597c-59a4` unwinds a failed context setup. Normal domain free clears
   the bank configuration pointer, writes disabled SCTLR via `S+14e4-1504`,
   releases the IRQ if present and frees the page tables. It keeps the bank
   bit if any matching S2CR record has its `+0x15` flag set, otherwise it
   clears the bit atomically (`S+62ac-6368`, `6410-6428`). There is no
   separate stage-1 ASID release here. Device release decrements the stream
   reference count and resets the entry on the last reference, preserving
   flagged reservations (`S+4944-4a1c`). Domain free and device release
   are distinct. No MMIO snapshot reconstructs those references.

## RAM35 contract

[Survey.cpp](../package/gpu/observer/Survey.cpp) holds the cleaned allocation
in one [Handoff](../package/gpu/observer/GmuHandoff.h). A staged CX dispatch
[rederives the binding](../package/gpu/observer/GmuRuntime.h) before the
first CX change. It rechecks the pinned image, payloads, cold headers, tables,
149 translations and retained runtime words without repairing mismatches.
The existing worker can release only private storage. Its SMMU mappings
remain read-only. There is no platform lease issuer, writable adapter or
new boot option. The existing supply, thermal, SMP and supervision gates apply.

A future owner can call `install()` after a successful supervised cold CX
request. It must serialize the complete transaction, pin the clean image and
reserve the exact SID including possible aliases, stream slot, CB and shared
ASID. The lease generation must stay valid through retirement. `exclusive`
must check these reservations against the owner's records. `ready` supplies
fresh supervision, OPP, CX, fabric and GR0 evidence. `stopped` must prove the
master is stopped and drained. The owner must hold power and exclusion across
each access and keep the callback cookie alive. An idle scan cannot supply
these guarantees.

The disabled installer checks all 24 stream pairs and 22 SCTLRs twice,
requires zero SMRs, fault routes, zero controls and clear selected FSR and
TLB status. It accepts only zero or matching configuration fields and empty
TTBRs. Before each store it rechecks ownership, gates and the full expected
state. It sets ACTLR, CBA2R, CBAR, TCR2, TCR and MAIR, then the ASID-only
TTBR1 and tagged TTBR0 last. Exact readback is deliberate. No SCTLR, route,
SMR, reset or firmware writes occur. The non-global leaves use a bank-local
ASID invalidation at `+0x610` and sync at `+0x7f0`, polling `+0x7f4`
up to 100 times with 10 us between reads. Compare `S+80a8-80f8`,
`831c-8328` and `83cc-8448`. The polling budget is board policy.

`Installed` pins the allocation with translation disabled. `retire()` clears
TTBR0 then TTBR1, synchronizes and verifies the inactive state. A failed
store with confirmed old or intended readback allows the same withdrawal.
A failure before either tag landed needs no invalidation. `RolledBack`
leaves any verified disabled configuration fields in place. This avoids
replaying an uninitialized CBAR, a fault reported by houji-lonzzi
`99beb109d66d` in `GpuSmmuContext.h`. Lost ownership, changed state, failed
readback or uncertain synchronization after a store yields `Retained`.
The worker cannot free or retry that allocation. Preserve its reservations
until an independent platform recovery proves retirement. A live route,
DMA attributes, bidirectional cache maintenance and firmware start remain
outside this transaction.

## Host verification

```sh
python -B scripts/test_nx769j_gpu_handoff.py -v
python -B -m unittest discover -s scripts -p 'test_nx769j_gpu_*.py' -v
python -B -m unittest discover -s scripts -p 'test_nx769j_gmu_*.py' -v
```

The [RAM fixture](../package/gpu/observer/tests/GmuHandoff.cpp) checks
CB2, CB7 and CB21, a non-first slot, exact wide accesses, masked aliases,
stale frames, 24 rollback cases and 42 injected store-boundary failures.
Set `NX769J_GMU_IMAGE` to the pinned local binary for the full replay.
These checks provide no evidence of live SMMU writes or GMU execution.
