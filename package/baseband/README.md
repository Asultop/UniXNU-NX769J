# NX769J modem control

This package targets iOS 27.0.1 (24A446), iPhone17,2 / D94AP.
It provides private firmware staging, read-only SMEM observation, a single-peer
QRTR v1 router and the Redwood QMI client helpers. The board build does not
start a modem or install a GLINK endpoint through this package.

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
cannot cover this transfer. Hardware integration needs a separate bounded
LUN 4 modem_a grant after GPT validation, private allocation, independent
ownership checks for each reservation and a PAS owner with shutdown support.

Call `nx769j_mpss_observe` with a zeroed sample and retain it across polls.
The callback reads one aligned 32-bit SMEM word at a time. A successful poll
means the AP/MPSS partition and slave state were readable. Only a clean
low-to-high transition in item 435 sets `ready_edge`. A missing descriptor
or FIFO leaves `rings_valid` clear. A complete pending IPCRTR OPEN at the
RX tail sets `ipcrtr_open_pending`. The observer never acknowledges an
interrupt, consumes a frame or publishes an endpoint. The owner must still
negotiate GLINK channels and intents before attaching QRTR.

## Integration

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
limit is 8192 bytes including the QMI header. It supplies client routing
only. Modem boot, RMTFS service, IPA data, Apple ABM and CommCenter remain
outside this implementation.

## Host checks

Run `python -B -m unittest -v scripts.test_nx769j_baseband` from the device
repository with a C11 compiler and pthreads. The FDT test uses
`out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb` when present.
The integration test supplies a scripted byte endpoint and links the C
router, board contract and QMI helpers. It checks the DMS Get Operating
Mode request against fixed bytes and injects independent reply frames.
Its operating mode is synthetic. No modem firmware or device is needed.

For both real firmware replays, install OpenSSL development headers on the
host and set `NX769J_FIRMWARE` to the directory containing
`Official/9008/modem.img` and `HyperOS4/Firmware/Firmware/modem.img`.
The optional test compares the entire private buffer with independent
SHA-256 values and injects five faults. The SMEM test uses a synthetic
partition, including a wrapped IPCRTR OPEN and unstable cursor reads.

## Isolated XNU archive

Run from the device repository in WSL with Python 3.11+, LLVM tools and
a completed 24A446 build. Give each configuration a separate output directory.

```sh
python3 -B scripts/build-nx769j-baseband.py \
  --tree ~/unixnu-out/r23-data/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram/tree \
  --out out/r25-baseband
```

The script checks the XNU source revision, reuses the BSD C compile record
and validates the arm64e iOS 27.0 deployment of each object. It checks the
public API and matches imports against the unstripped kernel. For symbols
localized by the kernel link it also requires an external definition in
an object listed by `link.filelist`. The output contains three objects,
`libNX769JBaseband.a` and a `baseband-build.json` report with SHA-256 hashes.
The archive is for built-in integration only. The checks leave the kernel
unchanged and do not exercise a live GLINK endpoint or Apple cellular ABI.
