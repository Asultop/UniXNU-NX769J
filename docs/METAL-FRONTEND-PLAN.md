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

## What the bundle is made of, by language

The kernel asks for two names and nothing else: MetalPluginName NativeAdrenoMetal and
MetalPluginClassName NativeAdrenoMetalDevice, both set on the accelerator in GpuPublish.cpp.
Everything behind those two strings comes from the sibling frontend, and reading its
introducing patch separates the part that can be ported by reading it from the part that
cannot.

```
objc++     7 file(s)   405 added line(s)
rust       7 file(s)   751 added line(s)
llvm-ir    1 file(s)   116 added line(s)
other      2 file(s)    36 added line(s)
```

The two halves are the same size in files and the Rust half is larger in lines, which
inverts the usual expectation: the bundle is the smaller half of its own implementation.
The Rust files are the bridge to a Vulkan driver, and the Objective-C++ files are the IOKit
surface that names it.

These counts cover the introducing patch only. The remaining frontend patches add the rest
of the work, so the skeleton is about thirteen hundred lines and the accumulation is not.
That distinction is what a plan needs: the first milestone is reachable, the finished
frontend is a Vulkan driver port.

## The bundle the loader has to find, and the recipe that builds it

A bundle that exists but is named wrong fails the same way as one that is absent: the
accelerator asks for a plugin, finds nothing it can load, and the screen stays black. Four
names have to line up - the directory NativeAdrenoMetal.bundle, the executable inside it,
the class NativeAdrenoMetalDevice the kernel asks for, and the signature identifier.
Scripts/nx769j-metal-bundle-check.py reads all four from a built bundle and reports each
one separately, so a mismatch does not hide behind the same symptom as a missing file.

The sibling builds its bundle from four Rust packages and links them into it:

```
cargo +nightly build --release --offline -Zbuild-std=std,panic_unwind \
  --target arm64e-apple-ios-pauth -p metal2vulkan-air -p metal2vulkan -p metal2vulkan-runtime
cargo ... --lib                      -> libnative_metal_bridge.a
clang++ -bundle pl.o fe.o pm4.o libnative_metal_bridge.a \
  -framework Foundation -framework Metal -framework IOSurface -framework CoreFoundation \
  -o RedwoodMetal.bundle/RedwoodMetal
strip -x; codesign -s - -f --identifier com.apple.RedwoodMetal
```

The executable that comes out is a Vulkan client: the sibling rewrites its plugin path to
libvulkan_freedreno.dylib and also looks for the bundle under the name NativeAdrenoMetal,
which is why the metal2vulkan crates are linked in rather than called out to.

So the first milestone is a bundle carrying these four names, and the work behind it is a
freedreno Vulkan build for arm64e iOS. Neither half is a wrapper around the other.

## What the Vulkan half needs, measured on the two machines that could build it

The frontend is thin; the Vulkan half is not. Measuring both build machines turns that
statement into a list of things that are missing rather than a worry about scale.

Present on the Mac that builds kernels:

```
cargo 1.98.0            stable only; rustup lists one toolchain and it is not nightly
clang++ 21.0.0          Apple clang, x86_64 host
iPhoneOS26.5.sdk        the SDK the target triple needs
```

Missing, and each one stops the build before it starts:

```
nightly toolchain       -Zbuild-std and -Zjson-target-spec are nightly-only flags
rust-src                build-std compiles std from source
metal2vulkan sources    pinned 87a869f7 upstream; not on either machine
a Turnip tree           the device backend the bridge calls into
```

Network is the second wall. The repository page answers 200 through the harness fetch, so
the sources exist and the pinned revision is known, but neither machine can clone it: git
times out on port 443 from Windows and gets a connection reset from the Mac.

So the Vulkan half cannot be finished in this environment. What can be finished here is
everything that does not need it: the bundle naming contract, the deployment layout, the
kernel-side publication path, and the checks that will say whether a bundle somebody else
builds is the one this kernel asks for.
