# NX769J NativeMetal V2 graphics

The resident build targets iPhone17,2 D94AP, iOS 27.0.1 24A446 and
4 KiB CPU pages. It retains the NX789J split boot design, the NX769J
power owner, Adreno 750 firmware, watchdog, physical HFSX boundary,
native shutdown and linear three-page display.

## Sources and board differences

The pinned [TB710FU A750 driver](https://github.com/JerkGPF/UniXNU-tb710fu-ipados/blob/bf1f2570c52d35c55e71b088f0ab0604bdd43ba5/package/Tb710fuA750/Tb710fuA750Driver.cpp)
provides the status checks, interrupt handling and generation handshake.
The [builder](https://github.com/JerkGPF/UniXNU-tb710fu-ipados/blob/bf1f2570c52d35c55e71b088f0ab0604bdd43ba5/scripts/build-tb710fu-a750.py)
selects the HIGH, ONCE completion call and single-ring retirement.
The NX hook in [Nx769jTb710Irq.inc](../package/gpu/Nx769jTb710Irq.inc)
retains the origin and license. The private route remains disabled until
ArmCpu proves ownership. The enabled tablet readback has low bits 3.
The NX masked claim requires a001. Priority a0 and the route readback
are independent. Never use the CPU1 observer or an any-CPU target.

The hard handler masks the line. A permanent thread call checks GX,
HFI, the AHB fence, command processor status and the ring sequence
under the submission lock. It only acknowledges a sole CP bit 20.
Posted clears get bounded reads and one write. Failure masks the line
and wakes the registered waiters. Generation checks bracket each timed
wait on its own stack record. Recheck the software prefix after the
cache acquisition and before the user-visible wake. Preserve short
polling for unqualified, missing and late interrupts. Require both
nonzero TBIRQ deliveries and CP IRQ completions to report working IRQ.
An initial acknowledge alone is insufficient.

The iPadOS build lacks an active compressed display backend. The slot,
write and retirement paths derive from the BSD-2-Clause-Patent Q8 code
in [GopDisplaySupport.cpp](https://github.com/limingerf/UniXNU-tb710fu/blob/bf0838d06cd6aa7c33d939f428a0bd99aa9b775c/package/GopDisplaySupport.cpp).
The [display builder](https://github.com/limingerf/UniXNU-tb710fu/blob/bf0838d06cd6aa7c33d939f428a0bd99aa9b775c/scripts/build-tb710fu-gop-display.py)
and the [copy-on-promotion patch](https://github.com/limingerf/UniXNU-tb710fu/blob/bf0838d06cd6aa7c33d939f428a0bd99aa9b775c/patches/native-metal/0055-tb710fu-ubwc4-scanout-copy-on-promote.patch)
describe the tablet path. The device-specific implementation keeps a
complete linear copy on every frame. The private protocol replaces
macOS WindowServer promotion and the four-pipe tablet register sequence.
No macOS driver, display dimensions or donor addresses are carried over.

| Object | Layout | Ownership |
| --- | --- | --- |
| Compositor input | 1116 × 2480 RGhA, row 8960 | Held until the copy completes |
| Linear output | BGRA8, row 4464 | Three fixed NX splash pages |
| UBWC4 companion | 16 × 4 blocks, flag pitch 128, pixel offset 81920, pixel pitch 4608 | 2,810 pinned WC pages per slot in DPU slots 4–6 |

The 24-byte linear lease and the 16-byte format-5 retirement report
remain unchanged. The registered client requests a companion through
0x7001, with 16 bytes in and 40 bytes out. Its second command buffer
aligns the linear rows, writes UBWC4, inserts a barrier and decodes it
to a separate destination. All visible bytes must match. A 24-byte
receipt and an 8-byte sequence acknowledgement bind the linear ticket
and the compressed ticket to the same owner, slot and generation.
Only validated completion 0x4e580200 plus slot can select compression.
Keep both anchors until the last in-flight DPU address and counter
are confirmed. A missing completion cannot authorize page reuse.

The qualification path measures the added work. When the extra six
conversions alone total at least 50 ms, later offers resume linear
presentation. This full readback tests correctness and costs bandwidth.
Track pair grants, seals, hardware flips, error state and fallbacks
separately. CPU-side samples of the linear copy cannot prove a UBWC flip.

## Build and verification

Use the mainline Resident workflow with `NX769J_GPU_IRQ=1`,
`NX769J_GPU_WRITER=1`, `NX769J_TB_UBWC=1`, `NX769J_GOP_CLIENT_CLOSE=1`
and `NX769J_RESIDENT_DIRECT=1`. Keep both candidate-private CPU and GPU
archives. The board image takes `--display-delta --display-writer
--cp-irq --tb-ubwc`. Omit `--linear-store`. The optional CIVAC32
experiment requires `NX769J_GPU_LINES8=1`. Its default is off.

The source checks compare the staged NativeMetal sources and the
actual signed pair to the unchanged Adreno740 wire ABI. Run
`python3 -B package/gpu/tests/test_cp_irq.py "$OUT"`,
`python3 -B scripts/test_nx769j_dpu_smmu.py` and
`python3 -B scripts/test_nx769j_tb710_dpu.py` before a new hardware
path. Compile `package/tests/Nx769jTb710Pair.cpp` with C++17 and
address and undefined-behavior sanitizers to test the production
handoff. The [device audit](NX769J-DISPLAY-DIRECT-AUDIT.md#r378-and-r379)
records actual output. A host fixture does not exercise the GIC or panel.
