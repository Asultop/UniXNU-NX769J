# Z60U RAM32 scanout sources

The Z60U reference at revision `aa70465` supplies
`ios26/NX721JDpuRoute26.h`, `ios26/NX721JScanout26.h` and the pitch
predicate from `ios26/NX721JQseed26.h`. See `LICENSE.z60u`. The original
route and queue headers have SHA-256 digests
`7845dae45f01a26e5c6e3b1951a7c0744b67f17cc77a5359f699d6a20cbb2642`
and `3b8218cea78a3579f006b8607df3465f0abbaee8accb04e9f958585c4a098957`.

The Z60U runtime generator `ios26/native_display28.py` adapts the K80
`ZornDpuSmmu26::tryPresent` implementation. Its latch and page checks are
copied unchanged from `patches/gpu/ios26-perf-dvfs/ZornDpuLatch26.h` and
`ZornDpuPages26.h` in zorn revision `87a1a27`. See `LICENSE.k80`.

NX769J adapts the queue to four leased GOP slots, an asynchronous return
to the inherited framebuffer, the 1116 by 2480 panel and DPU10's
post-flush counter baseline. It retains the original panel setup and
MMIO writer. The inherited SMMU inspection selects the exact or paired
non-secure route before the Z60U double census. Cold GOP mappings are
checked against all GOP slots, splash pages and table pages. The existing
Adreno fence query supplies producer progress under the staged writer
gate. The board uses its own display admission and logging infrastructure.

Run `python -B scripts/test_nx769j_dpu_z60u.py` from the device repository
to exercise the backend with mock registers, fences and mapping tables.
