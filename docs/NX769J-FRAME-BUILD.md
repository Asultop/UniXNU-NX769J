# Build Frame 09 and Frame 10 for NX769J

This is the iOS 27.0.1 (24A446) D94AP Prelink build. It produces a 96 MiB
Android v4 `candidate/boot.img`. Frame 10 is the default. Frame 09 is the
previous device-tested configuration. Both use the Frame 07 line.

**A checkout needs the private 24A446 input kit.** The repository contains
the board code, overlays, host tools, recipes and input manifest. Keep the
kit local. It contains firmware, source trees, signed components and a
toolchain. A public clone and an IPSW alone cannot supply all these inputs.

## Build from a clean checkout

Use Ubuntu 24.04 x86-64 or WSL 2 with Linux user and mount namespaces.
Use a Linux filesystem for the kit. The build host needs Python 3.12,
Git, util-linux, GNU patch, tar, zstd, make, a native C/C++ toolchain,
Clang, LLVM, LLD and the host dependencies used by Mu BaseTools.
The tested host uses LLVM 18 for the native utilities. Keep the executable
bits and the seven detached Git checkouts inside the kit.

```sh
git clone --recurse-submodules https://github.com/Asultop/UniXNU-NX769J.git
cd UniXNU-NX769J
private=/path/to/private/transfer
kit="$HOME/.cache/unixnu/nx769j-frame-24A446"
mkdir -p "$(dirname "$kit")"
(cd "$private" && sha256sum -c nx769j-frame-24A446.tar.zst.sha256)
tar --zstd -xf "$private/nx769j-frame-24A446.tar.zst" -C "$(dirname "$kit")"
python3 -B scripts/nx769j-frame.py check --kit "$kit"
python3 -B scripts/nx769j-frame.py build --kit "$kit" --out out/frame-10 -j 8
python3 -B scripts/nx769j-frame.py build --kit "$kit" --variant 09 --out out/frame-09 -j 8
```

Choose a fresh output directory for each invocation. The private bundle used
for this check has SHA-256
`44d90e5b138ad5d5c69a5458fddb2a782d6bc53b1173cbf1b69ff2f275b45fc7`.
Archive metadata can vary across exports. The individual file digests in the
[manifest](../package/frame/inputs.json) define the build inputs.

The [entry point](../scripts/nx769j-frame.py) validates the kit before
starting a private mount namespace. It stages the board and dependencies
under a temporary root and mounts private copies over `/home`, `/mnt` and
`/opt` in the child only. Absolute paths in old compiler records resolve
there. The caller can keep the kit, checkout and output in separate locations.
No phone connection, network access or write to the original worktrees is
required during the build. A namespace error stops the build. Check
`unshare -Urm --propagation private true` on the host.

## What gets rebuilt

| Step | Local build | Reviewed inputs |
| --- | --- | --- |
| XNU | Compile all 1,067 selected link slots plus `version.o` and `lastkerneldataconst.o` | Prepared 24A446 source, generated headers, Clang commands, IIG overlays, board overrides and link order |
| Drivers | Rebuild the observer, DPU backend, GPU VM, GPU power, publisher and native UFS. Replace the selected archive members and relink | Baseline driver archives, supporting objects and transport headers. Frame 10 uses the paired DSI and brightness objects from the R432 archive |
| Prelink | Validate symbols and construct a strict 55-entry MH_FILESET | Pinned UniXNU and six components, reference kernelcache, prelink seeds and historical baseline records |
| Firmware | Build the early observer and DarwinBoot, bind the new kernel and update the firmware volume | Mu BaseTools, base FD, menu EFI, boot arguments and reference carrier |
| Packaging | Construct the sparse kernel, update the FAT payload, verify the v4 image and run a separate verify-only pass | Original boot carrier, matching Metal plugin, trust cache, provider and root policy inputs |

The kit includes 26 archives and nine standalone object inputs. Some are
reference inputs for ABI checks. The build does not regenerate all external
libraries, proprietary firmware, the signed Metal pair or the original
carrier. No Frame 09 or Frame 10 kernel or boot image is a build input.
The UBC partial link preserves its input timestamp for the historical Mach-O
N_OSO receipt. Final image hashes are recorded per run. Acceptance uses the
profile, link and archive contracts, strict closure, sparse copy, payload
checks, AVB and the menu test.

Inspect `build.log`, `logs/xnu.json`, `release/frame-link.json`,
`release/kernel.json`, `release/uefi/build.log` and `candidate/repack.json`.
On a failed build, see `build.log` and the exported `uefi.log` when available.
The linker may warn about absent macOS framework search directories, a
platform library directory and an unused incompatible `libcc_kext.a`.
The native symbol check still requires zero unresolved imports.

## Verify the exact output

The Linux build performs offline checks. Run the independent Windows menu
test on the corresponding output directory. Use Python with `pyfatfs`,
`fs`, `setuptools<81` and `uefi-firmware`, and a Windows QEMU installation
with the AArch64 UEFI files under `share`. Provide a Windows-readable kit
directory. The menu tool reads `core/scripts/unixnu`, `data/ios27/volume/Test.efi`
and `data/prelink-revival` from it.

```powershell
python -B scripts/verify-nx769j-frame-menu.py --kit D:/private/nx769j-frame-24A446 --build out/frame-10 --qemu "C:/Program Files/qemu" --out out/qemu-10
```

Use a fresh QEMU output directory. The [verifier](../scripts/verify-nx769j-frame-menu.py)
checks the boot, fileset, native link, 15 archives and compositor against the
release records. The fixture exercises Android, TWRP, EDL, XNU and three
rejection paths. These are virtual menu tests. Physical storage, display,
input and GPU behavior require separate handset evidence. The image contains
no `vendor_boot`, userdata or recovery image. Check the required vendor boot
digest in the report before considering a device operation.

## Verified host builds

The test used board base `ac7a2c3` plus the Frame source changes in this
revision and SM8650 `c85bc243c472`. The two variants ran in separate
namespaces with empty outputs, the same extracted kit and eight jobs each.
The build, menu and dependency manifests in the export matched the Git
blobs used for the build. These SHA-256 values identify this run.

| Frame | boot.img | kernel.macho |
| --- | --- | --- |
| 09 | 8795c66cbc77d481e9fee8c2eaab77dfeeb13320e1c74b72e9ca7b62a70491eb | 65cd401b6317cbf1d9e61877cad34b18c388b1e6fb394719682e807a62ad503a |
| 10 | c37fab92adceec253e4237198281d8e39889d6fc008ed253a04c0f18621aee8d | e8b9abddb509217e370f80bfb139505c1daadfb63d73a1b06e3817268e063529 |

Both runs compiled 1,069 objects for the XNU link and passed 55-entry
closure, sparse-copy and v4 checks. Frame 09 recorded 666 compiler
dependencies for the six driver units and Frame 10 recorded 668.
Each exact image passed all seven QEMU cases, including `xnu-reject`,
`xnu-providers-reject` and `xnu-kernel-reject`. Neither of these new
images was installed on a handset. The [earlier device observations](NX769J-FRAME-09.md)
apply to the earlier image digests.

## Export from the original development host

The `prepare` subcommand is for the original source custodian. It requires
the previous source and firmware directories named in `ROOTS`. Only this
export step reads the historical workspace. It copies the listed private
inputs and checks out the exact seven source revisions locally. Keep the
result and its transfer archive outside Git. A recipient can start with
the transferred kit and skip this export.

```sh
kit="$HOME/.cache/unixnu/nx769j-frame-24A446"
python3 -B scripts/nx769j-frame.py prepare --kit "$kit"
python3 -B scripts/nx769j-frame.py check --kit "$kit"
tar --zstd -C "$(dirname "$kit")" -cf "$private/nx769j-frame-24A446.tar.zst" "$(basename "$kit")"
(cd "$private" && sha256sum nx769j-frame-24A446.tar.zst > nx769j-frame-24A446.tar.zst.sha256)
```

Run `python3 -B scripts/test_nx769j_frame_kit.py` without a kit to check
the manifest, path containment and rejection of changed inputs, kernel,
archive set and boot image.
