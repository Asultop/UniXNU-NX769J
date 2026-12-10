# NX769J one-shot UEFI menu for the iOS 16.5 kernel probe

This design keeps the installed HyperOS 4 boot path as the phone's ordinary power-on path. The menu is available during a deliberately requested, RAM-only test session. Showing this menu on every cold boot would require an existing firmware feature that runs it, or a change to the boot path. The test may use host storage and disposable firmware variables. On the phone this design requires a read-only test path through handback to ABL. Normal HyperOS writes after handback fall outside that interval. A return to a working Android home screen checks bootability but cannot by itself detect metadata writes.

## Entry and return

1. A one-shot launcher must start the board's BootShim and UEFI in RAM and deliver the FAT payload as an initrd. It must leave the normal slot, boot-control metadata, boot/recovery images, GPT and Android data intact. Persistent firmware variables or slot retry changes also need accounting. Audit variable services, boot-control updates and writes issued by UFS drivers before handback. Require a volatile variable store or a verified write guard covering those paths. Verify the initrd base and end passed through the firmware device tree and prove that a subsequent ordinary reset goes to the original ABL and HyperOS boot chain.
2. **HyperOS 4** is the default after eight seconds, including the no-input timeout. In a confirmed one-shot context, a normal reset lets ABL load the installed Android images. The menu's `reset` action has no slot-selection or Android-loading logic. Installing this prototype in the active boot chain would send reset back to the menu. Keep the prototype host-only until the one-shot entry and return are qualified.
3. **UniXNU** requires manual selection and confirmation. Load the 20F66 kernel, board ADT and pinned trust bundle. Stop the hardware probe at a distinct XNU entry marker, before storage initialization. Carry the existing packed Data seed as a file for parity with the tested loader. Keep the root image, installer, persistent Data and reset-Data options out of this probe. A device candidate needs an instrumented kernel that halts at entry before any persistent storage driver can run.

The reference author's phone ran a paired v4 boot image and a repacked `vendor_boot_a`. This establishes the order of BootShim, UEFI, initrd, UniXNU and DarwinBoot. Reproducing that provisioning writes Android boot partitions. The owner observed `unknown command` from `fastboot boot`. The available TWRP image uses the installed kernel, and the working kernel lacks kexec. The checkout has no demonstrated zero-write physical launch path. See the [reference boot sequence](../../../3rd/UniXNU-NX769J/docs/DEVICE-EVIDENCE.md) and [reference packaging record](../../../3rd/UniXNU-NX769J/porting.toml).

## 64 MiB FAT and loader inputs

The corrected 208 MiB host volume holds 56,697,827 file bytes. The 55,644,160-byte kernel dominates the budget. Generate a fresh 67,108,864-byte FAT volume, copy the files, replace the menu and independently read all files back. Preserve the kernel, ADT, trust bundle and seed bytes for the host comparison. Budget the actual serialized filesystem after changing the menu or instrumenting the kernel. The FAT image is the initrd. A v4 `vendor_boot.img` also carries a header, DTB, ramdisk table and bootconfig. Never deploy the FAT image as a vendor boot image.

The reference early run used a 64 MiB payload and moved its load address away from a 15 MiB stock ramdisk-to-DTB interval. A future RAM launcher must supply non-overlapping addresses for the initrd, firmware, DTB and XNU-owned memory using the unit's memory map. The current board ADT requests a 2 GiB owned window. The reference reported handoff with a 512 MiB window on its own firmware map. The reference made its Kernel memory region conventional before the successful run. For a device candidate compare the live free ranges after initrd placement to the requested ADT window and the firmware allocation map. See [reference memory and ramdisk observations](../../../3rd/UniXNU-NX769J/docs/DEVICE-EVIDENCE.md#memory).

## Acceptance

| Check | Required observation |
| --- | --- |
| Host container | Exact FAT size and byte-for-byte readback of every file. Record a digest of the final image and its menu. |
| Host menu | QEMU with a read-only, actual 64 MiB block image, disposable UEFI variables and a virtual keyboard shows exactly two entries. Timeout selects `android` and requests reset. Keyboard selection with confirmation takes `xnu` to DarwinBoot. |
| Phone entry and input | Identify a temporary launcher satisfying the write constraint, then observe the UniXNU menu on the panel. Verify an actual phone key or attached keyboard can select and confirm. Test no-input fallback separately. |
| HyperOS return | Verify the same slot and kernel, Android `sys.boot_completed=1`, and access to existing user data after both explicit selection and timeout. On a subsequent cold boot, the stock chain starts normally. |
| XNU entry | Read the instrumented kernel back from the FAT image and verify the entry marker branches to a halt loop before normal startup. Observe the corresponding marker on the panel and return to Android on reset. A DarwinBoot handoff alone establishes a loader checkpoint. |

The hardware sequence starts with entry and Android return. The XNU test follows only after both work. The 64 MiB payload and a working menu by themselves cannot supply the missing temporary launcher.

## Graphical selector and host verification

The stock UniXNU app loads `EFI/UniXNU/unixnu.toml`. This lab config starts `Nx769jSelector.efi` from the FAT volume. The selector uses `selector.toml` and the loader protocol already installed by DarwinBoot. The normal board build retains its original packaging. The selector draws a phone and terminal icon with GOP, highlights the current row, and reports the resolution, loader protocol version, last key and selected boot arguments. Firmware and loader messages also go to the serial log.

Volume Up and Volume Down move the highlight. Power selects the entry. Selecting UniXNU opens a confirmation prompt. Power confirms and a volume key cancels. The selector accepts EFI Up/Down or Volume Up/Down scan codes. Enter and the EFI Suspend scan code confirm. Actual button events from the phone's DXE input driver require hardware observation. Holding a key or sending it during the confirmation debounce does not substitute for a second press.

Build on the macOS builder from the pinned UniXNU checkout and its Mu Basecore feed. Set `UNIXNU_EDK2` to the absolute path of the prepared feed and put LLVM and LLD on `PATH`.

```sh
bash firmware/menu/build-selector.sh /path/to/UniXNU /path/to/output
```

Copy `Nx769jSelector.efi` to `out/qemu/menu64-lab/` on the Windows host or pass `--selector PATH` to the verifier. It uses the corrected FAT volume and board firmware from the [previous QEMU investigation](../../HOST-VERIFY.md). Windows QEMU and 7-Zip supply the emulator and unpacking tools.

```powershell
uv run --no-project --with pyfatfs==1.1.0 --with 'setuptools<81' python scripts/verify-menu64-payload.py
uv run --no-project --with pyfatfs==1.1.0 --with 'setuptools<81' python scripts/verify-menu64-payload.py --preview
```

The verifier writes the 64 MiB FAT initrd `payload64-lab.img` and a separate bootable QEMU ESP `qemu64-esp.img`. The VM sees a read-only ESP, a private variable store and a virtual USB keyboard. The preview uses the arrow keys and Enter. Reset closes the session. No phone connection is involved.

On 2026-12-11 the 800 by 600 GOP reported loader v2. An eight-second timeout and a manual selection after navigating down and up both selected HyperOS 4 and requested reset. Selecting UniXNU and pressing Enter twice reached `inputs validated; exiting boot services`. The verifier captured `android.png` and `xnu.png` from the GOP framebuffer and produced `default.log`, `android.log` and `xnu.log`. The board's early XNU entry marker, physical buttons and return to stock ABL remain hardware checkpoints.

| File in the verified run | SHA-256 |
| --- | --- |
| `payload64-lab.img` | `6256b9fb4adf7a5b6fabc80f6b43b73b0ca35802837e12958dab0a161eac2a93` |
| `qemu64-esp.img` | `b3b2aabceb1dd2e58a1cc5ef494ab53d9b51ed20d4983fde128e9b0b338ae7b8` |
| `Nx769jSelector.efi` | `660ab18357d6662b1bd7c4f67ed069ec615305704b483086a168f68383ec3c02` |

FAT timestamps can change between runs. The verifier compares file contents after repacking.
