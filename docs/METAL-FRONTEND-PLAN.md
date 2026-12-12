# The Metal frontend, from the sibling's record

The last milestone is SpringBoard compositing through the GPU. The nx789j port
reached that with a different shape than this board's GPU package: an ObjC++ IOKit
frontend ([object Object]NativeBridgeMetalFrontend.mm[object Object], [object Object]NativeAdrenoMetalPlugin.mm[object Object]) over a Rust
bridge ([object Object]bridge/*.rs[object Object], [object Object]metal2vulkan[object Object]). Its [object Object]gpu2[object Object] series is the record of what
had to change after the first boots, so it is the shortest honest description of what
this board's frontend still owes.

## What the series says

Measured by [object Object]scripts/nx769j-metalfront-plan.py[object Object] over the 18 [object Object]*adrenometal*.patch[object Object] files
(11,665 changed lines, 22 distinct files):

| layer | touched files |
| --- | --- |
| Rust bridge | 31 |
| ObjC++ frontend | 19 |
| header | 15 |
| shader | 3 |
| docs, other | 3 |

Counts exceed 22 because a file touched by four patches counts four times. The
concentration is the point: [object Object]NativeBridgeMetalFrontend.mm[object Object] was changed by **17 of 18**
patches, then [object Object]bridge/NativeMetalArchive.rs[object Object] (8), [object Object]bridge/NativeMetalObjects.rs[object Object] (5),
and [object Object]NativeBridgeMetalFrontend.h[object Object], [object Object]NativeTurnipSmoke.h[object Object], [object Object]bridge/NativeMetalObjects.h[object Object] (4
each). A frontend file that 17 of 18 patches had to reopen is where the port's cost
sits, and it is the file to read first rather than the last.

## The kernel boundary

The patches name 50 IOKit identifiers, which sound like they all have to exist in the
kernel. Sorted by which side of the boundary they live on:

| category | references |
| --- | --- |
| userland surface (IOSurface*) | 43 |
| accelerator (AGX*) | 4 |
| userland Metal driver (IOGPUMetal*) | 3 |
| kernel ABI (IOGPU*, IOGPUDevice*) | 0 not in the 16.5 record |

The frontend binds to **no** kernel name that the 20F66 ABI record lacks. IOSurface
is CoreSurface in userland and IOGPUMetalCommandBuffer is Apple's userland Metal
driver, so neither is a kernel question; the first reading of "50 unknown" was a
comparison against the wrong side of the boundary.

That is the useful part for this board: the frontend work is a userland build against
a kernel ABI 16.5 already provides, not a kernel port. Whatever blocks compositing is
inside the frontend and the bridge.

## Order this board should take

1. The kernel side has to stop before anything else: a CP that never consumes its
   ring cannot complete a command buffer, and the frontend would report it as a
   backpressure failure several layers away from the cause.
2. Then the frontend's own bring-up, against Apple's IOGPU user client, reading
   [object Object]NativeBridgeMetalFrontend.mm[object Object] at the 17 places the sibling had to reopen.
3. The Rust bridge last, because its failures are the ones that look like Metal API
   bugs rather than board bugs.

Step 1 is where this port is: the CP readback, the microcode base and the ring are
now all printed, and the next capture decides which of the three it is.