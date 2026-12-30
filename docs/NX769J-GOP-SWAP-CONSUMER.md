# NX769J GOP swap consumer

Patch `patches/nativemetal/ios27/0016-ios27-gop-swap-consumer.patch`
adds the userland half of the existing NativeGOP display handoff.

## Connection and lifetime

- NativeMetal opens a dedicated AGX handoff connection with type `0x4148`.
- The writable firmware framebuffer is mapped once as memory type `0x5343`.
- `WAIT_SWAP` blocks only on the dedicated connection. It never holds the
  compositor's main `0x4147` transport or its Rust device lock.
- A frame is completed only after `MTLCommandBuffer.waitUntilCompleted`.
  `COMPLETE_SWAP` is sent even when GPU presentation fails, so the display
  driver can fall back instead of waiting forever.
- The worker starts once, from the first `backboardd` or `WindowServer` device
  creation. `NATIVE_METAL_GOP_PRESENTER=0` disables it and
  `NATIVE_METAL_GOP_PRESENTER=1` admits it in another process for diagnostics.

## Pixel path

The presenter accepts the three formats advertised by the kernel:

| Format | Value | Path |
| --- | ---: | --- |
| `NGP_BGRX8888` | 1 | BGRA8 linear texture |
| `NGP_RGBA16F_LINEAR` | 2 | exact linear-light threshold lookup followed by BGRA8 output |
| `NGP_RGBA16F_ENCODED` | 3 | exact encoded threshold lookup followed by BGRA8 output |

The shader carries the same 510 half-bit thresholds as `NativeHalfCodes.h`.
It follows the current CPU conversion contract: source alpha is not composited
and scanout alpha is opaque. Source row stride and the scanout row
stride are passed unchanged. Four recent import IDs are cached to avoid mapping
the same compositor surface again every frame.

## IOSurface ownership boundary

`NativeGOPPresenter::waitSwap()` retains the offered `IOMemoryDescriptor` and
keeps its mapping in the caller task until `COMPLETE_SWAP`. That protects the
physical pages, but it does not increment the IOSurface object's kernel-use
count and does not by itself stop a producer from writing the same surface
after an early swap retirement.

The authoritative insertion point is the display-side offer path:

1. `NativeLegacyDisplay` resolves the request's `IOSurface` before offering it.
2. Before early retirement, call `MiniIOSurfaceSetKernelUse(surface, +1)`.
3. Carry the same surface reference or an equivalent token through
   `native_legacy_gpu_offer()` and `NativeGOPPresenter`.
4. Release it exactly once from `NativeLegacyDisplay::finishGpuSwap()` on
   success, failure, client disconnect or stop.

The current offer ABI only supplies `IOMemoryDescriptor`, so a kernel-use patch
must extend that ABI rather than infer an IOSurface from pages. Until that patch
is present, the first hardware trial must keep `early-retire=0`. This is a
correctness prerequisite, not a performance tuning choice.

## Expected CDC evidence

```text
NXNM GOP presenter ready format=3 1116x2480 stride=4464 scanout_bytes=...
NXNM GOP frame=1 failures=0 result=0 sequence=1 import_ms=... submit_ms=...
NX769J GOP gpu offers=... completions=...
```

The old fallback signature disappears only when the kernel side is actually
fed by this consumer:

```text
GOP cpu-copy=... half=1 staged=0
```

A ready line without frame/completion growth means the display side did not
offer work. Repeated `result=1` means the swap record failed geometry or format
validation. A `wait` or `complete` IOReturn identifies a protocol failure.

## Host verification

```sh
python -m unittest scripts.test_nx769j_gop_swap_consumer -v
python -m unittest scripts.test_nx769j_nativemetal -v
cargo test -p backend-xnu-adreno
cargo test -p native-metal-v2-ffi
cargo check -p native-metal-v2-ffi --target aarch64-apple-ios
```

The macOS build host additionally compiles the embedded MSL and performs an
arm64e iOS Objective-C++ syntax check. Host checks do not prove GPU execution,
scanout visibility or AMFI admission.

