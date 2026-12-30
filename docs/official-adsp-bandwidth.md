# NX769J ADSP bandwidth and inherited votes

**RAM36 leaves all eight HLOS bandwidth requests unknown.** Both NX769J
firmware sets route `rproc_ddr` and `crypto_ddr` through the Apps DRV2 BCM
voter. `LP0` distinguishes the LPASS branch and `CE0` the crypto branch.
The paths share `SH0`, `MC0` and `ACV`. A DDR reading alone cannot establish
that either branch has a vote. No evidence here establishes a bandwidth
failure or a safe value to write at handover.

## What would verify inheritance

`hw-ram36/console.log` lines 471-474 show the ARC lookup, DRV ID `0x30200`,
idle mask `0x7` and pending mask `0`. Lines 773-774 show Goodix using TCS0
later. None contains a BCM response. Completion clears slot controls in
`qcom_rpmh.ko` at `0x4234..0x4284`. Idle slots and retained command words
cannot recover the current requests.

The best candidate is a **fresh active RPMh read of each of the eight
resources** under a single DRV2 owner. The [rail readback evidence](official-adsp-rails.md#what-the-ap-can-read)
identifies the expected result as the HLOS request. The existing
[rail adapter](../package/battery/adsp/AdspRails.h) covers CX, MX and XO.
BCM response encoding and access still need validation on NX769J.

1. Check the live CMD-DB at `0x81c60000` against the slave 5 entries below,
   including the eight auxiliary bytes per entry. [CmdDb.h](../package/battery/adsp/CmdDb.h)
   checks these fields in the RAM38 reader. A match identifies the
   resources but gives no current value.
2. Capture the first set before any local bandwidth change. Exclude other
   DRV2 writers and IRQ consumers, including Goodix. Record each address,
   raw response, status and fresh completion before releasing its slot.
   Repeat under the same ownership to detect changing values. Keep missing,
   unstable or unvalidated results unknown. RPMh reads program and trigger
   TCS control registers. They are outside a passive survey.
3. Compare with a second set at a known handover. A sample at XNU entry
   establishes only the state visible then. Matching samples on both sides
   of the loader handoff would support persistence. Even a valid HLOS vote
   cannot identify the client, other DRVs, sleep votes or achieved bandwidth.
   Preserve shared requests. A zero baseline or a blanket release is unsafe
   to assume.

## Pineapple routes

All four `vendor_boot.img` trees per release and the saved `android-abl.dtb`
agree. `/soc/remoteproc-adsp@03000000` has four endpoint specifiers with
one argument each. The raw pairs in hex are `<ae 2b> <40 200>` and
`<3f 29> <40 200>`. The providers are `lpass_lpicx_noc` at `7430000`,
`aggre2_noc` at `1700000` and `mc_virt` at `1`. Every provider along both
routes resolves voter index 0, `hlos`, via phandle `0x27` to
`/soc/rsc@17a00000/drv@2/bcm_voter`. This node has no `qcom,no-amc`,
`qcom,tcs-wait` or `qcom,crm-name`. `icc-bcm-voter.ko` at `0x338..0x390`
and `0x126c..0x12e8` selects the voter, enables active commands and defaults
the wait mask to 3. Apps DRV2 starts at `0x17a20000` with TCS offset `0xd00`.

The node IDs below are hexadecimal. Brackets mark actual BCM memberships
in `qnoc-pineapple.ko`. Both branches continue through the common tail.

```text
rproc_ddr   2b qxm_lpinoc_dsp_axim -> 234 qns_lpi_aon_noc
            13 qnm_lpass_lpinoc [LP0] -> 233 qns_lpass_aggnoc [LP0]
            14 qnm_lpiaon_noc -> 232 qns_lpass_ag_noc_gemnoc
            12 qnm_lpass_gemnoc
crypto_ddr  29 qxm_crypto [CE0] -> 22e qns_a2noc_snoc
            0a qnm_aggre2_noc [SN3] -> 230 qns_gemnoc_sf [SN0]
            1c qnm_snoc_sf [SH1]
common     231 qns_llcc [SH0] -> 04 llcc_mc -> 200 ebi [MC0, ACV]
```

Count `LP0` once. `qnm_lpass_gemnoc` has no `SH1` membership. The LPASS
SMMU QTB uses the same LPASS endpoints. QCE, SPSS, MSS and CDSP share the
crypto endpoints. `/firmware/qcom_scm` lacks `interconnects` in all nine
trees. The unnamed optional path in `qcom-scm.ko` at `0x6fcc` supplies no
third route here.

## BCM resources and vote semantics

The addresses are RPMh command addresses. The two offset columns locate the
BCM object in `qnoc-pineapple.ko` and the resource record in `aop.img`.
Unit, width and virtual clock domain (VCD) are raw CMD-DB values.

| BCM | Route | `.data` | AOP file | Address | Unit | Width | VCD | Policy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| LP0 | LPASS | `0x2f3e0` | `0x1ef38` | `0x50050` | 2400000 | 64 | 10 | Numeric |
| CE0 | Crypto | `0x43d0` | `0x1ee90` | `0x50034` | 7935 | 8 | 6 | Numeric |
| SN3 | Crypto | `0x5d330` | `0x1ede8` | `0x5001c` | 530000 | 8 | 3 | Numeric |
| SN0 | Crypto | `0x5d1c0` | `0x1eda0` | `0x50010` | 530000 | 16 | 3 | Keepalive |
| SH1 | Crypto | `0x2bfb0` | `0x1ed28` | `0x50008` | 4200000 | 64 | 1 | Enable 1 |
| SH0 | Both | `0x2bef8` | `0x1ed10` | `0x50004` | 4200000 | 64 | 1 | Keepalive |
| MC0 | Both | `0x3eeb8` | `0x1ec98` | `0x50000` | 4200000 | 16 | 0 | Keepalive |
| ACV | Both | `0x3ee00` | `0x1ef68` | `0x50068` | 1 | 0 | 12 | Enable 1, performance 2 |

`icc-rpmh.ko` at `0x3e0..0x4dc` reads CMD-DB, substitutes 1 for a zero
unit or width, defaults the scale to 1000 and attaches BCMs to their nodes.
At `0xb8..0x188` an untagged request selects mask 7. Each node sums average
requests and takes the maximum peak. `icc-bcm-voter.ko` at `0x620..0x7a4`
takes the largest normalized average and peak among each BCM's members.
Average divides by channels times bus width. Peak divides by bus width.
Both use the BCM width and scale divided by unit. Small nonzero results
round up to one. Keepalive members use 16000 during initialization and
have an idle floor of one in active and wake after synchronization.

For an isolated, untagged Android maximum request after synchronization,
the calculated active X and Y each saturate at `0x3fff` for numeric BCMs,
including keepalives. `SH1` and `ACV` instead give `(0,1)`. The performance
bit needs a separate tag. These are modeled requests. At `0x8a8..0xa68`
the voter groups pending commands by VCD, packs X in bits 27-14 and Y in
13-0, sets valid bit 29 for nonzero demand and commits on bit 30 of the
last command in each group. `SH0/SH1` and `SN0/SN3` can share groups.
Other consumers and pending commands affect the batch.

**An Android success code cannot verify the vote.** `icc-rpmh.ko` discards
the BCM commit result at `0x2b4..0x2cc`. Its `qcom_icc_get_bw_stub` writes
zero to both outputs at `0x350..0x35c`. Neither result observes hardware.

## Android and firmware lifetimes

In the [Android cold start](official-adsp-startup.md#android-cold-start),
`qcom_q6v5_pas.ko` obtains shared `crypto_ddr` at `0xfd4` and per-instance
`rproc_ddr` at `0xff0`. Both request `UINT32_MAX` average and peak.

- The DTB load takes a crypto reference at `0x22a4` and drops it on return
  (`0x2388` on the last reference). Start takes another after XO, CX and MX
  at `0x1530` through PAS 36 and PAS 1 authentication and the ready wait.
  Release is at `0x17e4/0x2bdc`. Shutdown uses crypto again at `0x1afc..0x1ba0`.
  The helper logs a failed vote and requests zero at `0x2834` without
  propagating the error.
- Q6 preparation at `0x13fc` precedes `rproc_ddr` at `0x148c` and AOP
  `load_state` at `0x14cc`. A negative bandwidth return unwinds before
  the message. Handover drops this request at `0x121c`, with a separate
  failure path at `0x18b4`.

Both `xbl_config.img` trees at file offset `0x1353c` contain
`/soc/pil/pil_proxy_vote/pil_proxy_vote_1`. `PIL_ADSP` selects `/icb/arbiter`,
master/slave `<0x19 0>`, type 4, two 64-bit values of 100000000 and flags
`<3 3>`. `PILProxyDxe` reads the properties at `0x1df4..0x1e58`, requests
ICB at `0x23a8..0x2424` and can withdraw it at `0x258c..0x25c4`. Both
`DALSys` images map this pair at `0x50678` to all ten LPASS nodes above.
The separate `<0x17 0>` route at `0x50970` matches all eight crypto nodes.
The ADSP proxy specifies only the first pair. No PAS 36 proxy entry was found.

The RAM36 readback matches its candidate. The decompressed payload contains
`dual.fd` at `0x28200c0`. Its 43 entries include no `ICBDxe`, `PILProxyDxe`
or `RpmhDxe`. The local RAM37 FD matches byte for byte. Earlier firmware may
have changed votes. The stock configuration cannot establish which survived.

## Limits of alternative observations

- **DDR statistics.** `qcom_stats.ko` at `0x6a8..0x7b8` sends a 64-byte QMP
  message `{class: ddr, res: drvs_ddr_votes}` before reading 28 words from
  `0x0c3f0000 + 0xb8 + 8 + 16 * count`. Both AOPs initialize magic
  `0xa1157a75` and count 19. Their identical handler at `0x9f80..0xa03a`
  fills only rows 0-22, leaving sentinels `0xdeaddead` or `0xffffdead` for
  skipped rows. Rows 23-27 have no freshness guarantee. Each sampled row
  supplies only column zero, masked to 28 bits. CMD-DB suggests `MC0`.
  `sys_pm_vx.ko` names row 2 HLOS and row 5 AUDIO at `.rodata+0x658` and
  `+0x670`. With count 19 the HLOS word is at `0x0c3f01f8`. An old SRAM
  word may be stale. Even a fresh sample misses both distinguishing BCMs.
- **Vote table.** `DALSys` at `0x40cc0` gives AOSS base `0x0b000000`.
  The table at `0x37088` has offset `0xa00000` and length `0x1e0000`.
  AOP's `0x10000` row stride suggests HLOS column zero at `0x0ba20000`.
  AP read permission and the other columns remain unverified. Do not probe
  this inferred address. AOP-local `0xa00000` aliases GPI DMA on the AP.
- **BCM status.** `DALSys` at `0x37118` and the camera `cam_rpmh` DT range
  agree on `0x0bbf0000/0x1f00`. Official `camera.ko` parses `rpmh-bcm-info`
  at `0x51ecc..0x51fe4`. `cam_cpas_log_vote` at `0x5d194..0x5d250` reads
  FE and BE values at offsets `4 + 4*i` and `0x800 + 4*i` for selected
  indices below 13. It selects no DRV row. These values cannot isolate HLOS.

## Offline checks

Inputs were `Official/9008` and `HyperOS4/Firmware/Firmware` under
`D:/FastBOOT/NX769J`, the saved `out/menu-hardware-20261211-175320/android-abl.dtb`
and `D:/UniXNU-NX769J/24A446` artifacts. Module offsets refer to `.text`
unless marked otherwise. PE and AOP offsets are file offsets.

`out/ios27/ram37-startup/bandwidth.py` walked 188 nodes per module using
relocations, checked all nine trees and matched both paths and memberships
against fresh UEFI extracts and `ram37-rails` copies. The two modules share
`.data` SHA-256 `a0d4931c02dc070c14534e115e2f3d00f5b0fb6615e54544c0e7777606c7c100`.
Both AOPs have 31 slave 5 records at `0x1ec98` with auxiliary base `0x1eba0`.
The combined range `[0x1eba0,0x1ef80)` has SHA-256
`04ee0653e7491c2c2be4f0ef5b6e713f7039b5079612cf9420e09b1903096000`.

## D94AP paired reader

The image gate requires `nx769j-bcm-ro=1` with `nx769j-adsp-proxy=1`.
[AdspBandwidth](../package/battery/adsp/AdspBandwidth.h) matches the
stock name, address, unit, width, VCD and reserved byte on each route.
The [DRV2 adapter](../package/battery/adsp/AdspRails.h) then issues two
passes of eight read requests in one exclusive reservation. It leaves
`CMD_DATA` untouched. A timeout preserves the pending slot and ownership.
A changed pair stops the proxy exercise. No response can grant power.

The summary reports matched resource count, completed read count, changed
mask, reservation state, last command and response. Each numbered row
reports a resource, path mask (1 LPASS, 2 crypto, 3 shared) and two raw
words. Only `paired=1` makes the second word meaningful. Compare all eight
rows with the summary. A stable zero has no calibrated bandwidth meaning.

`test_nx769j_adsp` verifies the two AOP table digests, the eight vendor
trees and rejection of swapped endpoints and a different intermediate
voter. The C++ test varies every returned pair and stalls each transaction
in turn. REA PE records `ev_7c0a2a1c353b` and `ev_9514aff84570` identify
the Official and HyperOS4 ICBDxe extracts. The two `.text` ranges have
SHA-256 `c4a3e73ae9a0206ed061dd57ba491d5b2bbe2018e9db86889d0b6a8f53e0c11a`.
The route assignments come from the device trees and QNoC relocations.

## R311 resident DRV2 observations

The supervised 24A446 build with `NX769J_VOTE_SNAPSHOT=1` uses the
[calibrated TCS0 control](official-adsp-rails.md#resident-pmic-controls)
and the paired `--vote-snapshot` option. It resolves the independent ARC,
BCM and Kiwi resource sets twice and keeps the Q6 reservation. Each raw
observation pairs the first pending IRQ with the final response before
retirement. The reader stores both passes. R311 observed these values at
75.63 s in `r311-votes/handset-cdc/cdc.raw` with SHA-256
`a775326fbd7d33f6cc006a98e7df7c63f6a554a0281fcb9c67af08d24ebb78d0`.

| Requests | Raw response on both passes |
| --- | --- |
| lcx.lvl, lmx.lvl, xo.lvl | 0, 0, 3 |
| LP0, CE0, SN3 | 0, 0, 0 |
| SN0 | 0x20004001 |
| SH1 | 0x20000001 |
| SH0, MC0 | 0x2113e6ac each |
| ACV | 0x20000008 |
| Eight WCN voltage and enable pairs | All 16 words zero |

The MC0 and SH0 payloads have X=1103 and Y=9900. NX789J revision
`27f726f` also retains the ACV AP memory bit in `redwood_cpufreq.c`.
R312 preserves bit 3 across both local paths and validates the separate
Pineapple enable and performance bits. The host fixture covers all 256
low-byte combinations and six exact withdrawal sequences. Keep the
observations separate from the confirmed command ledger. The full shared
BCM path still requires ownership through the last withdrawal.

## R312 LP0 test

The R312 option requires `NX769J_LPASS_CONTROL=1` and `--lpass-control`
in addition to the paired survey and both earlier controls. It checks
the confirmed R311 state during the same generation. The dedicated
LPASS resource 0x50050 has no keepalive and uses VCD 10. TCS1 can
request exactly one average and peak unit and withdraw that request.
TCS0 reads back each change. Pending commands or an uncertain rollback
retain the AP reservation. The two command payloads are 0x60004001
and 0x40000000. R312 read 0x20004001 and zero respectively. The commit
bit was absent on readback. This result applies only to LP0.

## RAM39 active bandwidth transactions

**Production BCM writes remain disabled.** The saved RAM38 console at
`hw-ram38/console.log` lines 1164-1181 reports eight matches, 16 completions,
no changes and `raw=0,0` for every resource. The samples establish repeatable
responses. They give no calibration for the active command format or proof of
exclusive ownership. The paired reader stays independent of the
[transaction](../package/battery/adsp/AdspBandwidthTransaction.h).

`AdspBandwidthTransaction<Owner>` models the two post-sync active requests.
Use one instance on a serialized worker. Check `AdspBcm::Result` after every
operation. Only `Ok` permits the next step.

| Boundary | Operation |
| --- | --- |
| Before DTB loading | `begin(db)` checks all eight records and reserves the owner. `request(AdspBandwidth::Crypto)` takes the first SCM reference. |
| DTB placed | `withdraw(AdspBandwidth::Crypto)` drops that reference. |
| Q6 prepared, before `load_state` | `request(AdspBandwidth::Lpass)` |
| XO, CX and MX enabled | `request(AdspBandwidth::Crypto)` for authentication and startup. |
| SCM work finished | `withdraw(AdspBandwidth::Crypto)` on the normal ready path. Shutdown needs its own crypto reference. |
| Confirmed handover | `withdraw(AdspBandwidth::Lpass)` independently of the crypto reference. |
| All uses finished or a confirmed safe abort | `rollback()` restores remaining changes and closes the reservation. |

Crypto is reference counted. LPASS has one owner. A path withdrawal leaves
shared votes intact while the other path needs them. The transaction keeps
the exact previous valid bit and X/Y, including an existing ACV performance
request. It skips unchanged entries and rebuilds commit and wait on the last
changed command per VCD. Numeric votes reach `0x3fff` in both fields. SH1
and ACV request enable only. The voter appends BCMs at `0x49c..0x4c0`,
sorts by ascending VCD at `0x8a8..0x8b8` and `0x108c..0x1098`, and sets
active wait on the tail at `0x910..0x94c`. The adapter covers active state
only. It leaves wake and sleep programming untouched.

### Production owner contract

```cpp
uint64_t acquire();
bool owned(uint64_t generation) const;
bool snapshot(uint64_t generation, AdspBcm::State &state);
AdspBcm::Reply submit(uint64_t generation, const AdspBcm::Batch &batch);
AdspBcm::Reply retire(uint64_t generation, const AdspBcm::Batch &batch);
bool release(uint64_t generation);
```

A nonzero generation must cover the entire HLOS command history, DRV2 slots
and IRQ handling. `snapshot` supplies eight address-matched `OwnedActive`
records from the exclusive writer's confirmed commands in diagnostic ID
order. It runs at acquisition, before changes and after a definitive reply.
READ responses, external records, unknown bits, inconsistent valid bits,
unsupported masks and zero post-sync keepalives block the transaction.

`Complete` requires fresh completion of the entire batch and slot retirement.
`NotIssued` requires proof of no effects. Partial execution or timeout returns
`Uncertain`. Keep the owner, mapping and batch alive while `held()` is true.
`resume()` may only retire the pending batch under its original grant. It
never reissues the request. A mismatch or lost grant blocks all further
access, including rollback. `paths()` reports only confirmed references.

The board now implements the batch and readback adapters. A live owner
still needs to transfer its confirmed HLOS history. A production integration
must coordinate rails and Goodix under the same reservation, retain supply
and launch gates and propagate withdrawal errors.
`AdspBoot` now checks every `dropScm()` in launch, abort and stop. The
[RAM38 read pairs](EARLY-CDC.md#d94ap-ram-run-38) were all zero and do
not establish an owned active command history.
The [host tests](../package/battery/adsp/tests/AdspBandwidthTest.h) exercise
1,536 overlap and restoration cases plus invalid records, partial execution,
late completions and ownership changes through the existing ADSP test runner.

### Board transport and boot replay

The 24A446 port uses the DRV2 v3 offsets and the write and response
sequence in the [rail reference](official-adsp-rails.md#drv2-layout).
The NX789J reference serializes raw RPMh submissions and rearms the
active slot in `redwood_adsp.c`. The SM8650 board uses separate read and
write slots and retains every shared AP request through shutdown.

- [Nx769jBcmPort.h](../package/battery/adsp/Nx769jBcmPort.h) borrows an
  existing ADSP reservation. The prior writer must provide an exclusive
  generation, confirmed commands, batch approval and release callbacks.
  The completed Goodix vote at 0x41600 is an additional prerequisite.
  Missing authority stops the operation before the first register access.
- [AdspBcmOwner.h](../package/battery/adsp/AdspBcmOwner.h) compares two
  complete TCS0 passes with that history. It compares the pending IRQ
  response and the final response for every command. The local history
  advances only after a completed TCS1 batch. The next snapshot must
  confirm the result before the launch can proceed.
- [AdspBcmSlot.h](../package/battery/adsp/AdspBcmSlot.h) validates the
  VCD order, masks and group boundaries. It saves and restores all used
  TCS1 words and the original interrupt enable bit. An incomplete command
  retains the original slot. A retry only retires the same batch under
  the same generation. Lost ownership or a foreign command quarantines
  the operation.
- [AdspBusPlatform.h](../package/battery/adsp/AdspBusPlatform.h) ties the
  crypto and LPASS references to the signed peripheral boot sequence.
  It keeps crypto through authentication, withdraws LPASS after confirmed
  handover and reacquires crypto for shutdown. An uncertain shutdown,
  unacknowledged stop or failed restoration retains the reservation.

The isolated arm64e compile used the R328 Q6 control port and 24A446
compile record. It passed the 2 KiB stack-frame warning limit. The
register model exercises 32 write boundaries, 16 response mismatches,
late completion, conflicting generations and exact restoration. The
private 402-block payload supplied all 56 segments to 18 simulated
boot and stop scenarios. The firmware input, controller model and
physical peripheral are separate evidence. No active shared DDR vote,
PAS start or live battery reading is claimed. The resident image still
performs passive staging and the supervised Q6 preparation.

```sh
PYTHONPATH=scripts python3 -B -m unittest scripts.test_nx769j_adsp.AdspTests.test_sparse_readers
NX769J_ADSP_MEMBER="$RUN/inputs/adsp-pair" PYTHONPATH=scripts python3 -B -m unittest scripts.test_nx769j_adsp_payload.AdspPayload.test_kernel_format
NX769J_ADSP_TREE="$TREE" PYTHONPATH=scripts python3 -B -m unittest scripts.test_nx769j_adsp.AdspTests.test_bcm_xnu_object
```

## RAM40 DRV2 reads and vote ownership

**The three saved runs establish repeatable completion on the expected
DRV2 path. A zero response cannot establish an unused vote or an exact
withdrawal value.** Each `console.log` below has eight `raw=0,0 paired=1`
rows and three zero ARC results. Counting the timestamped and plain copies
once gives 48 BCM samples. The last read status and all three Goodix L14B
write statuses are `0x10101`. Status alone cannot distinguish the operations.

| Run | L14B writes | ARC and BCM | Log SHA-256 prefix |
| --- | --- | --- | --- |
| `hw-ram38` | 776-777 | 1162-1181 | `5e1afbe0712943e6` |
| `hw-ram38-supply-long` | 767-768 | 1155-1174 | `4b0a8e112afbf7e1` |
| `hw-ram39` | 770-771 | 1172-1191 | `95f5ee41b1837e41` |

**DRV selection.** The sole `RpmhDxe` HAL mapping at `0xe268` is
`(map 2, base 0x17a00000, hardware DRV 2)`. The count and pointer are at
`0xe278` and `0xe280`. Code at `0x6734..0x6774` installs the mapping.
Both the command builder and response accessor add `0x20000` for DRV2.
All nine trees agree. Android `qcom_rpmh.ko` reads `qcom,drv-id` and maps
resource 2 at `0x3718..0x379c`. It uses bits 23-16 of `0x30200` to select
the v3 layout at `0x3824..0x3854`. That check grants no ownership.

**Active READ versus WRITE.** `RpmhDxe` sets length 8 and skips the cached
vote lookup for type 2 at `0x5e18..0x5ea8`. The DRV2 branch at
`0x7bd8..0x7bfc` calls `0x7964`. At `0x79dc..0x7a3c` message bit 16 is
`type < 2` and bit 8 is `type != 0`. Types 0 and 1 produce writes `0x10008`
and `0x10108`. Type 2 produces read `0x108`. The common store at
`0x7a40..0x7a54` copies the zero-initialized data field even for type 2.
This supplies no evidence that a read requires a `CMD_DATA` write.

On completion only type 2 takes `0x49d0..0x4a04` through `0x5af8` to the
raw response load at `0x76b4..0x76d4`. It stores the word at request `+4`
and sets a separate flag at `+8` (`0x3f54..0x3f8c`). There is no BCM decode
there. The traced `rpmh_issue_command_set` call at `0x3018` can only queue
type 0 or 1 (`0x45fc..0x4620`). Android's `icc-bcm-voter.ko` passes active
**state** 2 to `rpmh_write_batch` at `0xa64..0xa68`. `qcom_rpmh.ko` sends
that batch at `0x4c78..0x4ce0` and always sets the write bit at
`0x1834..0x1880`. Neither module provides a BCM readback control.

**Blocker.** UEFI tracks per-resource, per-DRV requests in software
(`0x2a3c..0x2aa4`, `0x4a94..0x4b08`). It records data and presence separately
at `0x4d1c..0x4d38` and compares both against its cache at `0x4bfc..0x4c2c`.
Even an explicit zero can have a present record. A raw word cannot recover
that history or the contributing clients. Look for a stock trace pairing an
independently confirmed, nonzero active DRV2 BCM command with a read of the
same address under continuous ownership. That would test response encoding.
Exact withdrawal still requires the owner's complete command history. Keep
`OwnedActive` unavailable from these samples and leave BCM writes disabled.

Fresh Official and HyperOS4 extracts match the [REA identities](official-adsp-loading.md#stock-evidence).
Both `RpmhDxe` configuration ranges `[0xe210,0xe288)` have SHA-256
`fe82bfad85ca410f7b6da750a29bb30c7dd6147e44d72c4a3c706e94ddfef0de`.
The two releases match in `.text` and `.rela.text` for both Android modules.
The `.text` SHA-256 digests are `fdf25c2ad58a721a0f88a81f53e58cd2687fdea2325ec406248ff09819544e12`
for `qcom_rpmh.ko` and `84e78a16c7142c99b896eb9f763f8ba6aec2bad36ef27632d4ec819cb26d43b9`
for `icc-bcm-voter.ko`.
