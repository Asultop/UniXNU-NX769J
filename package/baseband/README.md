# NX769J modem control

This package targets iOS 27.0.1 (24A446), iPhone17,2 / D94AP.
It provides private firmware staging, read-only SMEM observation and an
owner-driven GLINK IPCRTR endpoint with a QRTR v1 router, DMS client,
PD mapper and optional read-only RMTFS server.
The 24A446 RAM Data configuration links the board worker. Without
an independent PAS and SMEM owner the worker can read and check the
images, but it cannot start the modem or publish any messages.

## Resource sources

The saved NX769J vendor FDT places MPSS on the SMEM GLINK edge named
`mpss` with channel `IPCRTR`. IPCC client 2 uses signal 0 for GLINK and
signal 2 for SMP2P. The MHI reservation at `0x81f00000` belongs to ADSP.
The zero RMTFS base describes an unassigned region. The board contract
checks structure and adjacency only. It grants no memory or device access.

The MPSS PAS, DTB PAS and SSCTL identifiers follow
[the SM8650 MPSS resource in Linux](https://github.com/torvalds/linux/blob/master/drivers/remoteproc/qcom_q6v5_pas.c).
QRTR node 1 for AP and node 0 for MPSS are initial protocol assumptions.
The router learns its peer from HELLO or a valid service announcement.
Neither these defaults nor the stage order establish device progress.

## Firmware and SMEM

`Nx769jMpss.h` exposes two separate operations. The placement checks follow
caihong's MDT loader at d176569. NX789J at 9432f60 provides the secondary
reference for separating split image loading from the AP/MPSS SMEM survey.
Addresses, program tables and digests come from NX769J.

Pass a mounted read-only FAT16 volume, `fat_open`, `fat_read_run` and a
SHA-384 callback to `nx769j_mpss_stage`. Allocate the workspace off stack.
The destination must be private RAM of exactly 0x0f49a000 bytes. The loader
checks that all three complete MDT hashes belong to one firmware release,
compares split header and hash files, verifies each populated SHA-384 slot
and clears BSS and gaps. It preserves the MDTs in the workspace. Consume
the result only on `NxMpssOk`. No signature or rollback check occurs here.

| FAT stem | Destination relative to private RAM | Reservation size | PT_LOAD count |
| --- | --- | --- | --- |
| modem | 0 | 0x0f400000 | 45 |
| modem_dtb | 0x0f400000 | 0x80000 | 1 |
| ipa_fws | 0x0f490000 | 0xa000 | 3 |

The vendor IPA node links `ipa_fws` to `ipa_gsi_region@9b090000`. The
64 KiB `ipa_fw_region@9b080000` remains a gap in this private layout.
Never copy the whole span to physical memory. The existing ADSP read grant
cannot cover this transfer. The MPSS reader checks both LUN 4 GPT headers
and compares all 96 entries before mounting modem_a. It accepts up to
40960 sectors in 8192 commands, with at most 16 sectors per command.
It has no write callback. Normal root or Data I/O uses a different path.
The worker uses a private allocation, verifies all 49 loads and seals the
pages read-only before any handoff. It frees those pages after the
synchronous consumer returns. The consumer must verify ownership and
authenticate each image through PAS before use.

Call `nx769j_mpss_observe` with a zeroed sample and retain it across polls.
The callback reads one aligned 32-bit SMEM word at a time. A successful poll
means the AP/MPSS partition and slave state were readable. Only a clean
low-to-high transition in item 435 sets `ready_edge`. A missing descriptor
or FIFO leaves `rings_valid` clear. A complete pending IPCRTR OPEN at the
RX tail sets `ipcrtr_open_pending`. The observer never acknowledges an
interrupt, consumes a frame or publishes an endpoint.

## MPSS worker

### R36 power and memory

`nx_mpss::install(PowerGrant)` selects the board power controller.
Its inputs include the current AP vote history, exclusive DRV2 and
AOSS access, a coherent SCM page at metadata + 0x4000 and a separate
initial HLOS ownership check. No live grant is configured by default.
The unowned path reads the command database twice and checks three
ARC and seven BCM resources. It never writes those resources.

The controller holds crypto bandwidth for PAS. It assigns DSM1,
DSM2 and QLink, votes for the modem DDR path, sends a 64-byte modem
load-state message, then raises XO, CX and MSS as needed. Ready releases
crypto bandwidth. A separate handover releases the proxy votes. Shutdown
requires a new stop acknowledgement and crypto bandwidth. Confirm both
PAS shutdowns and quiescence before releasing the mappings and returning
the three regions. Uncertain transfers retain the reservation.

Run the MPSS worker, DSM, TCS and edge tests on the host. The register
models and signed image fixtures cannot establish live VMID ownership.

### R35 AP endpoint

`nx_mpss::install(Platform)` lets a power and memory owner delegate
SMEM transport to the board. The platform must pin the AP/MPSS partition,
IPCC client 2 and TCSR mutex 3 and expose a nonblocking ownership check.
Registration requires a matching final EFI generation. Only a sealed
firmware pair of the selected family can open writable mappings.

The endpoint publishes AP items 428, 478 and 479 after checking the
partition twice. It never creates peer items 435 and 480. The AP gate
serializes token 1 with both ADSP paths. Cold checks bracket the platform
reserve and power callbacks. An active stop needs a fresh acknowledgement
before the AP clears its request and submits a PAS shutdown. A failed
stop pins the resources. The maximum polling budget is 5,000 one-ms waits.

Without a platform, `MPSS smem n=0` and `n=1` include `cold` from the
same parser on a read-only mapping. Cold layout, service discovery in the
host replay and an EFI reservation cannot grant power or VMID ownership.
Run `scripts/test_nx769j_mpss_edge.py` and
`scripts/test_nx769j_mpss_worker.py` for the transport and worker fixtures.

### R34 placement and secure loading

The verified Android and ABL trees both list three `mpss_dsm_mem_reg`
targets. They are DSM1 at 0x86b00000, DSM2 at 0x8b400000 and QLink
logging at 0x84800000. The HyperOS4 `FULL_MODEM` configuration would
override the ELF address with 0x8a200000 inside DSM1. The XNU loader
instead uses the board's two MDT layouts. PAS 38 uses a 0x4000 span at
0x9b000000. PAS 4 uses a 0x0e200000 span at 0x8bc00000. The transfers
cover just 46 PT_LOAD segments with the validated zero-fill bytes.
IPA has a separate owner and its three segments are excluded.

The running Android installation on 2026-12-18 reported
`4080000.remoteproc-mss` running `modem.mdt`. All 56 files selected
from the mounted modem, modem DTB, IPA split images and two service
descriptions matched HyperOS4 by SHA-256. Only 20 matched the Official
9008 image. The R34 host replays cover each family independently. Do
not mix their metadata or segments.

Before registration, the platform must own the AP endpoint and supply
the same generation as the [EFI reservation record](../../firmware/charger/README.md).
The `Reserve` callback holds both image windows, SCM, crypto bandwidth and
the two 8 KiB metadata slots. The `Power` callback is responsible for all
three memory assignments, the modem interconnect, AOP and clock and
regulator votes. The driver uses normal signed PAS authentication for the
DTB and then the modem. `Stop` confirms a remote stop before shutdown in
reverse image order. An indeterminate secure reply retains the grant.
There is no live board implementation of these power and VMID callbacks
yet. A valid transfer plan or an EFI reservation does not start the radio.

Run `python -B -m unittest scripts.test_nx769j_mpss_plan scripts.test_nx769j_mpss_target`
with both private firmware families present. Host tests replace SMC and
hardware mappings. They verify placement and command order only.

### Startup and messaging

The four-byte `/defaults/nx769j-mpss-stage` property selects the worker.
It starts after both signed roots are published and the battery firmware
survey returns. It waits up to 120 seconds for Data addon installation
before staging. Reads yield between bursts. Without a registered owner,
the worker checks the GPT pair and hashes the IPA, DTB and modem MDT files.
It logs `MPSS inventory`, releases the workspace and reports `owner=0 started=0`.
This path skips the 0x0f49a000-byte staging allocation. With an owner, the
worker always repeats the metadata checks and verifies every split segment
before mapping it. Check `MPSS stage`, `plan` and `launch` separately.

Set `NX769J_FIRMWARE` to the folder containing `Official/9008` and
`NX769J_OFFICIAL_ONLY=1` for single-family replay in the ADSP, baseband
and MPSS storage tests. The default two-family run also tests mixed inputs.

Use a single worker that can sleep. The endpoint reserves the singleton QRTR router. It binds
the DMS handle directly and leaves the default QMI transport unchanged.

1. Provide `nx769j_mpss_io` for one boot generation. The platform owner
   must independently validate the AP/MPSS partition, item ranges and
   exclusive IPCC client 2 signal 0. A null rings argument checks the
   generation before the survey. Enforce ownership in every write and
   doorbell callback, including revocation during a poll. Pin mappings
   until the worker returns.
2. Call `nx769j_mpss_link_start` before Ready rises. A cold, unpopulated
   item 435 is accepted only in a stable owned partition. The owner path
   permits a new Ready-high item appended after that baseline. A high item
   at startup fails. The platform must provision the ring items. The endpoint neither
   allocates them nor resets cursors. Poll through a fresh Ready edge
   using `nx769j_mpss_link_poll` with monotonic milliseconds. Continue
   polling on a timer and after an IPCC notification. Each poll processes
   up to 32 incoming commands. Supply a platform deadline for bring-up.
3. The endpoint negotiates GLINK v1 with optional intent reuse, opens
   IPCRTR in both directions, advertises two 8224-byte receive buffers
   and reserves one more for a peer request. Within SMEM, only the TX ring,
   TX head and RX tail may be written. The peer must retain the same layout and
   advance its cursors within available space. The TX FIFO needs at least
   96 bytes and RX needs 80. TX keeps 24 bytes free. The endpoint handles
   64 remote intents, eight queued packets of up to 120 bytes each and
   fragments in both directions. Unserved channel advertisements receive no OPEN_ACK.
4. A QRTR NEW_SERVER for service 2 version 1 selects the first DMS peer.
   The only QMI queries are [Get Operating Mode and Get Power State](https://github.com/linux-mobile-broadband/libqmi/blob/main/data/qmi-service-dms.json).
   Both have empty requests. The client checks reply identity, mandatory
   TLVs and the operation result. Read fields only with their validity
   flags. Queries have two-second deadlines and cycles repeat after ten
   seconds. Samples expire at 15 seconds or on peer removal. Modem power
   flags and battery level do not replace PMIC telemetry.
5. A transport failure clears the returned status and tears down local
   state. On shutdown call `nx769j_mpss_link_stop` before releasing the
   mappings. The platform owns remote reset and any subsequent generation.

The GLINK receive slots, outgoing queue and QRTR transmit packet are allocated at
connection time. Stop releases them after the final callback. The
Ready, channel and DMS deadlines are 30, 45 and 60 seconds respectively.
The owner must clean up a failed launch and remain pinned on uncertain
shutdown. The current board supplies no such physical owner.
This package grants no PAS, RF, EFS or SIM authority.

The GLINK framing and FIFO reserves follow caihong's `QcomGlink.c` at
6c50d12 and the NX769J MSM kernel's native SMEM transport. The NX789J
Redwood helpers provide the secondary QMI reference. The live owner,
modem boot and handset transaction evidence remain outstanding.

## AP services on IPCRTR

The router announces local services on HELLO or the first valid remote
NEW_SERVER. A repeated HELLO replays the announcements. The flags
`pd_mapper` and `rmtfs` indicate local registration. The counters
`pd_queries`, `rmtfs_requests` and `service_errors` track incoming
requests and failures. Check received traffic separately from registration.

The PD mapper provides service 64 version 1 instance 1. Its GET_DOMAIN_LIST
handler follows caihong `QcomQrtr.c` at 6c50d12 and the NX769J MSM kernel's
`drivers/soc/qcom/pdr_internal.h`. The immutable revision 1 table covers the
two MPSS domains present in the verified Official and HyperOS4 images.
Both use instance 180, list `tms/servreg` and carry no valid service data.

| Firmware path | Domain | Additional service |
| --- | --- | --- |
| `image/modemr.jsn` | `msm/modem/root_pd` | `gps/gps_service` |
| `image/modem_oem/modemuo.jsn` | `msm/modem/oem_pd` | `oempd/srv1` |

The host replay pins both JSN hashes. The endpoint uses these constants
without a runtime JSON parser. A query for an unknown service reports
zero matches. A 32-bit offset can skip entries without changing the total.
Other locator operations return QMI error 94.

RMTFS service 14 version 1 instance 0 stays disabled when `io.rmtfs` is
null. The [QMI layout](https://github.com/linux-msm/rmtfs/blob/master/qmi_rmtfs.c)
and NX789J `hakios_nx789j_modem.c` at 9432f60 supply the message reference.
An owner must provide a single immutable RAM image, an exclusive coherent
4 MiB exchange window and a generation-bound `live` check. Validate mapping
provenance, physical isolation and peer permissions in that check. Pin
the data through shutdown. A rejected grant stops the link.

OPEN accepts only the configured `/boot/modem_fs1`, `/boot/modem_fs2`,
`/boot/modem_fsg` or `/boot/modem_fsc` name. ALLOC_BUFF returns the
owner's address below 4 GiB. RW_IOVEC validates up to 255 entries against
the allocation and source before copying any 512-byte sectors. Addresses
are absolute. The total transfer cannot exceed the allocation. Writes,
force sync, missing sectors and unimplemented operations fail. CLOSE,
DEL_CLIENT and BYE invalidate the caller. No board provider supplies this
grant today. The endpoint never opens storage or generates fallback bytes.

## Standalone router integration

1. Serialize all router operations on the GLINK owner thread. Once IPCRTR
   is ready, pass a synchronous transmit callback and the local node to
   `redwood_qrtr_router_start`. The callback must consume or copy the frame
   before returning zero or a positive errno. Start sends HELLO.
2. Install `redwood_qrtr_router_transport()` with `redwood_qmi_set_transport`.
   Open handles with `qmi_handle_init` and subscribe via `qmi_add_lookup`.
   Lookups replay cached servers and track changes locally. The packed
   instance word uses the low byte for version and the upper 24 bits for
   instance. An all-zero word matches all versions and instances.
3. Deliver one complete aligned frame per `redwood_qrtr_router_receive`
   call. Receive returns zero or negative errno. A failed RESUME_TX leaves
   the data undelivered for retry. The transport relies on the endpoint
   for outbound backpressure. It never asks the peer for transmit credit.
4. Callbacks may connect and send. Keep the owner thread available to
   deliver replies. Wait on a separate thread or consume completed
   transactions after delivery. Removing a discovered server disconnects
   its peer and wakes matching requests with `-ENOTCONN`.
5. Cancel or finish requests, release handles, clear the QMI transport and
   stop the router before dropping the endpoint. DEL_CLIENT on close is
   best effort. Check `redwood_qrtr_router_statistics()` for transmit errors.

The router holds 16 ports, 64 lookups and 64 remote services. The payload
limit is 8192 bytes including the QMI header. To expose a local service,
call the transport's `publish` on its receive port before discovery.
Modem boot, persistent storage, IPA data, Apple ABM and CommCenter remain
outside this implementation.

## Host checks

Run `python -B -m unittest -v scripts.test_nx769j_baseband scripts.test_nx769j_mpss_storage scripts.test_nx769j_mpss_worker` from the device
repository with a C11 compiler and pthreads. The FDT test uses
`out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb` when present.
The standalone router test supplies a scripted byte endpoint. The MPSS
link test exercises the actual SMEM walker, GLINK, router and QMI client
with a synthetic peer. It checks both GET packets byte for byte, split
replies, ring wrap, credit ordering, service churn, missing TLVs, stale
samples, backpressure and grant loss. It checks the locator list and
pagination, a fragmented reply on a 128-byte FIFO, read-only RMTFS
vectors, client removal and rejection of an unassigned window.
Neither test needs a modem.

For both real firmware replays, install OpenSSL development headers on the
host and set `NX769J_FIRMWARE` to the directory containing
`Official/9008/modem.img` and `HyperOS4/Firmware/Firmware/modem.img`.
The optional test compares the entire private buffer with independent
SHA-256 values and injects five faults. The storage replay requires
the primary and backup GPT captures under `out/r25/android-charge`.
The SMEM test uses a synthetic
partition, including a wrapped IPCRTR OPEN and unstable cursor reads.

## Isolated XNU archive

Run from the device repository in WSL with Python 3.11+, LLVM tools and
a completed 24A446 build. Give each configuration a separate output directory.

```sh
python3 -B scripts/build-nx769j-baseband.py \
  --tree ~/unixnu-out/r23-data/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram/tree \
  --out out/r33/linked
```

The script checks the XNU source revision, reuses the BSD C compile record
and validates the arm64e iOS 27.0 deployment of each object. It checks the
public API and matches imports against the unstripped kernel. For symbols
localized by the kernel link it also requires an external definition in
an object listed by `link.filelist`. The default output contains four objects,
`libNX769JBaseband.a` and a `baseband-build.json` report with SHA-256 hashes.
The archive is for built-in integration only. The checks leave the kernel
unchanged and do not exercise a live GLINK endpoint or Apple cellular ABI.
The RAM build uses the same compile helper when assembling the board's
ShengUfs archive. Do not link the isolated archive a second time.
