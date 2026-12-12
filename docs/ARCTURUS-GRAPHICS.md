# Arcturus graphics on NX769J

Arcturus provides a Metal frontend, an AIR compiler path and a userspace Adreno command encoder. NX769J has adopted its guarded readback method in `vktest`. Running the engine on the board would require both a NativeAdreno transport and an A750 backend. This review pins `hakios-xnu-kernel` branch `common` at [`f6255b626910bede2f147b91f763af359119fd9f`][tree].

## Implemented path

| Stage | What the pinned code does |
| --- | --- |
| Metal and CoreAnimation | The bundle names `ArcturusDevice`. Its `_MTLDevice` subclass opens the core in `initWithAcceleratorPort:` and returns `nil` on failure. Render and compute encoders forward work to the C API. `presentDrawable:` calls the drawable's `present` from a completion handler. The timed variants ignore the requested time. [Bundle][plist], [Device open][device], [Draw][draw], [Dispatch][dispatch], [Present][present] |
| Shader input and compilation | The reader selects AIR64 from a universal metallib, validates `MTLB` entries and extracts function bitcode. With Mesa linked, the compiler lowers AIR to NIR, compiles and assembles ir3, and caches specialized stages. The linker pairs vertex outputs with fragment inputs. Builds without Mesa return a compiler error. [Reader][reader], [AIR frontend][air], [ir3][ir3], [Stage cache][cache], [Linker][linker], [Compiler-disabled build][no-compiler] |
| Encoding and memory | The core emits type 4 register writes and type 7 commands, records buffer copies and fills, binds compute resources and encodes dispatches. Render passes can target system memory or replay draws over GMEM tiles. Texture code wraps IOSurfaces and the blit path refreshes compressed copies before sampling. [PM4][pm4], [Buffer operations][buffers], [Compute][compute], [Render pass][render], [Surface wrapping][surface], [Blits][blit] |
| Kernel submission | The transport opens `HakiosGPU` with type 0, passes MSM request numbers to `IOConnectCallStructMethod` and maps memory by buffer handle. `Gpu::submit` sends buffer and command lists and returns a fence. `Gpu::wait` passes the queue, fence and deadline to the driver. [IOKit transport][transport], [Request layouts][requests], [Submit and wait][submit], [Kernel dispatch][kernel] |

## What the tests establish

- **Host tests.** `FakeGpu` interprets packets, checks addresses, descriptors and draw state, and models selected memory operations. It executes no ir3 instructions and rasterizes no pixels. The macOS plug-in check builds `ArcturusEngine.m` and sets `ARCTURUS_ENGINE_FAKE=1` for its GPU variant. That test frontend includes empty pipeline and fence objects. The bundle recipe builds `ArcturusEngineCA.m`, which filters callers by process and substitutes a copy shader for selected CoreAnimation effects. A local Linux build of the host suite stopped in Clang 18 on the `fui()` constant-expression assertions, before any tests ran. [Model][fake], [Plug-in test][plugin-test], [Test stubs][stubs], [Bundle build][bundle], [Process filter][filter], [Shader substitutions][stand-ins], [Assertions][assertions]
- **Device probe.** `probe.cpp` opens the kernel transport directly. It exercises copy, fill, completion order, compute, textures and triangle readback. The triangle checks compare interior pixels and exterior canaries after completion. The optional system-metallib check detects writes but lacks expected output values. Bisection and recovery are separate diagnostics. These are test implementations. This review has no upstream device capture for them. [Probe entry][probe], [Copy and ordering][copy-probe], [Compute][probe-compute], [Textures][probe-texture], [Pixel checks][pixels], [Metallib check][probe-library], [Recovery][recovery]

## NX769J applicability

**Hardware.** The upstream redwood product selects SM7325 / Adreno 642L. The engine's register tables and ir3 compiler target the A635-family chip ID `0x06030500` with 512 KiB GMEM. The C API accepts that ID and `0` (unknown). It rejects the A750's reported `0x43051401`. NX769J configures 3 MiB GMEM at `0x01000000`. The standalone probe opens the transport below the C API chip check and still emits the same A6xx commands. Its readback comparisons are reusable independently of its register programming and shader binaries. [Product configuration][redwood], [Chip parameters][chip], [GMEM][gmem], [Compiler target][target], [Chip check][guard], [Open path][open], [Probe entry][probe], [Board parameters][board-gpu]

**ABI.** NX769J targets iPhone X, iOS 16.5 build 20F66, Darwin 22.5.0 and XNU 8796.101.5. Upstream `make ios` defaults to arm64 and builds a library and probe. Its separate iOS 26/27 bundle script selects arm64e. NX769J's accelerator advertises `NativeAdrenoMetal` / `NativeAdrenoMetalDevice`. Its direct Vulkan probe opens `NativeAdrenoGpuPublished` with type 0. NativeAdreno ABI v2 uses submit/wait selectors `5`/`6` and its own records. Hakios uses `0x46`/`0x47` and imports IOSurfaces with `0x7e`. A port must translate buffer mapping, surface import, submissions and fences, and validate Metal discovery under 20F66. [OS profile][os], [Build targets][make], [Bundle recipe][bundle], [Board publication][publish], [Direct probe][direct], [NativeAdreno ABI][native], [Hakios ABI][requests]

**Board evidence.** The recorded mode 11 boot completed `CP_INIT`, wrote `0x05e9a750` to scratch, retired fences and registered `AGXAccelerator`. The 20F66 direct Vulkan capture reached stage `fc` with zero client opens and no `VKTEST` output. These captures establish kernel execution and publication. Userspace pixel readback and Metal presentation remain unverified on this build. [GPU evidence][record]

**Readback adopted in `vktest`.** Upstream counts expected words, untouched canaries and other wrong values, and checks the guard beyond the output. The board probe applies this to transfer (part 2, 4,100 expected words) and compute (part 4, 4,096). After a successful fence wait and cache invalidation it reports `correct`, `untouched`, `wrong`, `guard_changed` and the first mismatch. The local arm64 Mach-O at `out/arcturus-vktest-20f66/vktest` contains that diagnostic and matches the adjacent manifest's SHA-256, `7cc118a0cb5fa99ca4c55e16336295d6a6fa85be9eeb7462fca05655b6c0dc37`. Device counts for that binary are pending. [Upstream comparison][readback], [Board classifier][classifier], [Transfer check][transfer], [Compute check][compute-check]

[tree]: https://github.com/oosexgang/hakios-xnu-kernel/tree/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus
[plist]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngine.plist#L20-L23
[device]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngineCA.m#L3217-L3241
[draw]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngineCA.m#L11764-L11778
[dispatch]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngineCA.m#L9754-L9765
[present]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngineCA.m#L8949-L8977
[reader]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/metallib.cpp#L32-L146
[air]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/compiler.cpp#L623-L650
[ir3]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/compiler.cpp#L1159-L1174
[cache]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/compiler.cpp#L2005-L2057
[linker]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/link.cpp#L97-L132
[no-compiler]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/compiler.cpp#L77-L112
[pm4]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/pm4.cpp#L47-L107
[buffers]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/command.cpp#L663-L731
[compute]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/compute.cpp#L661-L730
[render]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/render.cpp#L4415-L4558
[surface]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/texture.cpp#L1029-L1064
[blit]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/render.cpp#L4252-L4297
[transport]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/iokit_transport.cpp#L19-L81
[requests]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/include/arcturus-engine/gpu.hpp#L25-L71
[submit]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/gpu.cpp#L245-L305
[kernel]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/drivers/iokit/BoardGPU.cpp#L2156-L2218
[fake]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/include/arcturus-engine/fake_gpu.hpp#L1-L45
[plugin-test]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/validation/arcturus-plugin-test.sh#L10-L28
[bundle]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/darwin/userland/arcturus.sh#L2-L25
[assertions]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/validation/a6xx_test.cpp#L581-L583
[stubs]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngine.m#L260-L279
[filter]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngineCA.m#L3146-L3162
[stand-ins]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/runtime/ArcturusEngineCA.m#L2773-L2798
[copy-probe]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L677-L758
[probe]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L634-L650
[probe-compute]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L772-L822
[probe-texture]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L1258-L1306
[pixels]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L2148-L2183
[probe-library]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L6614-L6629
[recovery]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L6818-L6906
[redwood]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/device/xiaomi/redwood/product.json#L2-L9
[chip]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/include/arcturus-engine/a6xx.hpp#L27-L41
[gmem]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/include/arcturus-engine/a6xx.hpp#L1414-L1422
[target]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/compiler.cpp#L129-L144
[guard]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/c_api.cpp#L273-L276
[open]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/src/c_api.cpp#L334-L361
[board-gpu]: ../package/gpu/GpuPublish.cpp#L72-L76
[os]: ../os-profiles/ios-16.5-20F66/profile.toml#L21-L40
[make]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/Makefile#L38-L99
[publish]: ../package/gpu/GpuPublish.cpp#L106-L122
[direct]: ../scripts/build-nx769j-vktest.sh#L27-L38
[native]: https://github.com/UniXNU/Adreno740/blob/c6cb924f630e3ce5e173192e29b132400fe9f828/NativeAdrenoABI.h#L6-L36
[record]: ../porting.toml
[readback]: https://github.com/oosexgang/hakios-xnu-kernel/blob/f6255b626910bede2f147b91f763af359119fd9f/graphics/arcturus/tools/probe.cpp#L141-L180
[classifier]: ../third_party/data-a-live/vktest/vktest.c#L62-L116
[transfer]: ../third_party/data-a-live/vktest/vktest.c#L301-L315
[compute-check]: ../third_party/data-a-live/vktest/vktest.c#L419-L437
