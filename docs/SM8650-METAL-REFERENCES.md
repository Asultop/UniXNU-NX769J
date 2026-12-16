# SM8650 Metal source review

Reviewed on December 16, 2026 for NX769J, Adreno 750 `0x43051401`,
iOS 27.0.1 `24A446`, D94AP and XNU `12377.121.6`.

## Existing implementations

| Repository | Reviewed revision | Reusable implementation | Integration boundary |
| --- | --- | --- | --- |
| `UniXNU/NativeMetal` | `aaaa1f9b3eea57bfb38d30433fcd37c8b524a5e9` | Native Metal frontend, AIR to NIR to IR3 compiler, A750 PM4, GMEM and NativeAdrenoABI v2 transport | The selected source already recognizes A750. Its Rust production gates originally selected IOKit only on macOS. |
| `breezeczz/UniXNU-caihong` | `cc0a82ec2bb4796e007ac712348a45fdab13546a` | `drivers/PadNativeMetal`, `scripts/build_pad_native_metal_r3.py`, `package/PadA750*` | SM8650/A750 macOS integration. Keep NX769J rails, firmware, display geometry and iOS ABI bindings. |
| `limingerf/UniXNU-tb710fu` | `2ce678dbdbb8f03245ecf314974767bce957d94c` | `scripts/build-tb710fu-native-metal-v2.py` and fourteen `patches/native-metal/` patches | Its builder pins the same Caihong revision and Mesa `85fda3b36405bcaea8bffc64aa4f2651dc90770d`. Review each patch against the newer selected NativeMetal source before applying it. |
| `gdsjzh/SnapMetal`, branch `adreno750` | `d181bb6957f6918f802ef61dfc66a107d37178bb` | iOS 27 A750 Metal frontend, AIR compiler, PM4, native KMD transport and device probes | Its Houji ABI document specifies `IOAcceleratorES`, open type `0x4147` and NativeAdrenoABI v2. Xiaomi display hooks are board-specific. |
| `VeloXNU/metal2adreno` | `3060954be3ac012cf36ae99281feca6af5db629e` | iOS A750 frontend, C11 AIR/NIR/IR3 compiler, PM4, ABI v2 transport and tests | Review its selected ABI mode, tunnel carrier, note extensions and plugin identifiers before integration. Its Qvanise display and HWSCHED code has separate board dependencies. |
| `Orange381/UniXNU-nx769j` | `14dd5a6f7b7f839eee6a053000c5987e9aca08c0` | Existing NX769J firmware, GPU power and command integration | iOS 16.5 reference. Read `docs/GPU-STATUS.md` for its recorded submit limitations. |

The first four new reference snapshots are under `3rds/` as
`UniXNU-caihong-breezeczz`, `UniXNU-tb710fu-limingerf`,
`SnapMetal-gdsjzh` and `metal2adreno-VeloXNU`.
Each `_REFERENCE_SOURCE.json` records the official GitHub repository, commit,
archive URL and archive SHA-256. HTTPS Git clones failed with connection resets.
Official GitHub source archives supplied the snapshots. The two board snapshots
contain the relevant source directories and omit unrelated assets.

The repository addresses follow `https://github.com/<owner>/<repository>` using
the names in the table. These snapshots remain ignored reference inputs.

## Reuse decision

Continue the existing pinned NativeMetal integration. Reuse its A750 compiler,
PM4, descriptor and GMEM implementations. Use Caihong and TB710FU for established
build, PAC, shader and resource-lifetime fixes. Keep SnapMetal and metal2adreno
available as independent iOS 27 implementations with explicit ABI boundaries.
There is no need to write another shader compiler or A750 command emitter.

Do not select the catalog's legacy `NativeMetal` alias to obtain this repository.
In the reviewed UniXNU catalog that alias resolves to `AdrenoMetal`, whose
frontend uses metal2vulkan and Turnip. The standalone source is pinned separately
in `scripts/data/nx769j-nativemetal.json`.

The selected official source has A750 chip recognition in
`schema/rust/src/resource.rs`, device-specific compiler selection in
`cpp/air-to-nir/src/ir3_pipeline.cpp`, and A750 command and GMEM paths in
`cpp/pm4-a740/src/{emitter,gmem_a740,ib_writer}.cpp`. Preserve those paths.

## Findings and remaining work

1. The previous complete image `19a629175fc70cfb96a3d198a1ee5e35a838a18d61becb98d0c4501e3b9a96bb`
   panicked in `OSMetaClass::OSMetaClass` during the GPU archive's static
   initialization. The corrected build keeps GPU state and vtables in permanent
   `__DATA`, with the constant section named `__gpu_const`.
   Changing a user-space Metal plugin cannot resolve that earlier kernel fault.
   The selected XNU `osfmk/arm64/arm_vm_init.c` explicitly makes `__KLDDATA`
   read-only. The raw GPU archive places accelerator `gMetaClass` objects in
   `__DATA,__common`, which the workaround moves there. The recorded exception
   is a write permission fault at the relocated metadata address. The corrected
   image has now booted through that point on the handset and reached the lock
   screen. XNU also reclaims `__KLDDATA`, so GPU vtables must stay outside it.
2. The previous iOS NativeMetal build selected `MockXnuTransport` and the mock
   PM4 path because its Rust gates recognized only macOS. Ordered patch
   `0003-ios-xnu-backend.patch` enables the existing IOKit transport and PM4
   implementation on iOS while retaining explicit host-mock and unit-test paths.
3. The final user-space stack uses Rust target `arm64e-apple-ios` and Clang
   target `arm64e-apple-ios26.5`. The nine Mesa archives also use arm64e.
   The earlier arm64 link experiment is historical.
4. The installed Rust LLVM 22 produces ThinLTO bitcode that Xcode LLVM 21 cannot
   inspect reliably. Native Rust objects with release LTO disabled successfully
   linked into the iOS plugin with the existing PM4, AIR and Mesa archives.

The source-only review was followed by a
[complete hardware cycle](NATIVEMETAL-IOS27-HARDWARE.md). The corrected image
matched its full 96 MiB boot_a readback, reached GMU/HFI, CP_INIT and the GPU
scratch write, and returned through explicit CDC-EDL to COM10 `05c6:9008` on
USB `1-2.2`. The new capture is under `out/sm8650-loop/hw-nmv2-3/round-01/`.
The earlier failed boot and bootable backup remain under
`out/sm8650-loop/hw-nmv2-2/final/`.

## Validation boundaries

The unmodified SnapMetal snapshot built in WSL with Clang 18 and
`SNAPMETAL_BUILD_COMPILER=OFF`. All six available CTest suites passed,
including its mock transport probe. This configuration omits the optional
LLVM 23 compiler CLI and its two suites. GCC 13 failed on the same sources,
including an internal compiler error. The successful Clang result is the
portable host baseline.

The unmodified metal2adreno snapshot built with Clang 18,
`M2A_ENABLE_COMPILER=OFF` and `M2A_PROFILE=release`. Five of six CTest entries
passed. `tier1_fast_unit` failed with framebuffer-barrier and other unit
assertions. Compiler-dependent checks also cannot establish shader behavior
when the compiler is disabled. Preserve this as a negative reference result.
The default ASan profile initially failed because Clang's sanitizer headers
were absent. Selecting its supported release profile completed the build.
Logs for these attempts are under `out/nativemetal-reference-review/`.

The revised NativeMetal iOS builder completed all compilation, linking, binary
checks and strict signing in an independent macOS build directory. Eleven
repository regression tests passed. The repository structure check and both
porting-record checks passed with thirteen structured areas. See
`NATIVEMETAL-IOS27.md` and the local `full-build-manifest.json` for exact output
identity. Existing deprecation and dead-code warnings remain in the build log.

The repository README files and reports describe results on their authors'
devices. Those results do not establish NX769J acceleration or composition.
The review validates source identity, host behavior and iOS linking. The
subsequent handset cycle establishes kernel boot, GMU/HFI and CP execution.
The later [user-space record](NATIVEMETAL-IOS27-USERLAND.md) supersedes the
early vktest PAC failure. It records repeated correct readback, seven passing
render scenarios, guarded compute and actual backboardd submissions on NX769J.
Home Screen evidence and the remaining Weather and Settings checkpoints are
recorded separately. The selected upstream NativeMetal HEAD was rechecked
with `git ls-remote` on December 16 and remains `aaaa1f9b`.
