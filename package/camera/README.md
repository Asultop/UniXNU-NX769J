# NX769J camera

This directory ports the caihong pure-kernel camera and Virtual UVC flow to the
NX769J `tiro` board. The source filenames and UVC runtime class names are kept
from the reference implementation so the IOUSBHost ABI remains stable.

## Board topology

| Slot | Role | Sensor | CCI | CSIPHY | MCLK | Reset |
| --- | --- | --- | --- | --- | --- | --- |
| `cam-sensor0` | rear main | S5KGN5SP03 | CCI0 M1 | CSIPHY2, 3-lane C-PHY | MCLK2 | GPIO 3 |
| `cam-sensor1` | front | OV16A1Q | CCI1 M0 | CSIPHY3, 4-lane D-PHY | MCLK4 | GPIO 7 |
| `cam-sensor2` | rear ultrawide | S5KJN1SQ03 | CCI0 M0 | CSIPHY1 | MCLK1 | GPIO 15 |
| `cam-sensor3` | rear aux | GC02M1 | CCI0 M0 | CSIPHY0 | MCLK0 | GPIO 13 |

`PadCamera.cpp` provides rear and front stream entry points for the
caihong UVC 1.1 path. The base 24A446 kernel omits IOUSBHostFamily.
The combined link adds it explicitly and verifies all USB branch targets.
The additional two slots are retained in the inventory and
generated table tooling for later multi-camera work.

## Generated data

`Nx769jCameraTables.h` is generated from the stock
`com.zte.sensormodule.*_tiro.bin` files. The parser checks the QTI Chromatix
header, declared length, CRC32, V3.6.2 section table, resolution records, and
every register setting's address/data/delay tuple. The selected tables are:

- `S5KGN5SP03` uses 1213 initialization writes and 772 writes for mode 4
  at 1920x1080 RAW10.
- `OV16A1Q` uses 554 initialization writes and 650 writes for mode 1
  at 2304x1728 RAW10.

The generated header includes both source SHA-256 values, sensor IDs, power
steps and the stock stream controls. See the [sensor bring-up notes](../../docs/NX769J-CAMERA.md#sensor-bring-up)
for clock rates, shared rails and CCI addresses.

## Host checks

From the repository root:

```text
python -m py_compile scripts/nx769j_camera.py scripts/test_nx769j_camera.py
python -m unittest scripts.test_nx769j_camera
python scripts/nx769j_camera.py --camera-dir <stock-camera-dir> inventory --json
python scripts/nx769j_camera.py --camera-dir <stock-camera-dir> tables --output package/camera/Nx769jCameraTables.h
python scripts/nx769j_camera.py --camera-dir <stock-camera-dir> verify --header package/camera/Nx769jCameraTables.h
```

The test module uses `NX769J_CAMERA_DIR` when the stock module directory is not
at the default path.

## Isolated 24A446 link

Use WSL with the UniXNU toolchain on PATH. Set `TREE` to a completed
`nx769j_ios27_ram/tree`, `KC` to its decompressed D94AP kernelcache and
`NX769J_CAMERA_DIR` to the stock camera modules. The workspace contains
separate driver, UVC, binding and kernel outputs. It must sit outside
the staged build tree.

```sh
export UNIXNU_XNU_ARCH=arm64e UNIXNU_IOS_VERSION=27.0 UNIXNU_IPSW_BUILD=24A446
export NX769J_CAMERA_WORKSPACE="$PWD/out/r27-camera"
python3 -B scripts/build-nx769j-camera.py --driver-only --tree "$TREE" \
    --camera-dir "$NX769J_CAMERA_DIR" --out "$NX769J_CAMERA_WORKSPACE/r24-camera"
python3 -B package/camera/tests/CheckUvcLayout.py --tree "$TREE" --kernel "$KC"
python3 -B package/camera/tests/BindUvcArchive.py --tree "$TREE" --kernel "$KC" --pack
python3 -B package/camera/tests/TestUvcArchive.py -v
python3 -B package/camera/tests/CheckUvcKernel.py --tree "$TREE"
```

The last command replays the native link from the staged XNU file list
and archives. It places the camera state in `__DATA,__cam_state` to avoid
moving the aligned per-CPU area. Camera constants use `__DATA_CONST,__cam_tables`.
Read-only assertion descriptors move to `__TEXT,__assert` to make room for
AppleA7IOP. The checker compares descriptor bytes, fixups and referenced strings
with the original native image. These placements apply only to this experiment.

The private prelink adds IOUSBHostFamily to the profile roots and keeps all
dependencies. `kernel/link-audit.json` records the linked image hash, USB
branch checks and unresolved reference counts by bundle. `kernel/camera.json`
contains the individual addresses. The strict check exits nonzero on any
unresolved reference. The first run verified 215 branch destinations and three
class addresses. Eight transitive dependencies still needed 61 mappings.
The experiment neither registers a boot callback nor installs an image.

Use the same private workspace to run the import checks.

~~~sh
python3 -B package/camera/tests/RecoverUvcImports.py --tree "$TREE"
python3 -B package/camera/tests/RecoverUvcImports.py --tree "$TREE" --verify-only
~~~

R27 verifies 46 function names and one data name across 55 import sites.
The strict run keeps all 55 closure identifiers and stops with six missing
references. See `recovery/recovery-audit.json` for the two RTBuddy and
four IOSkywalkFamily addresses. The verification-only command rechecks
the mappings and log wrapper distinction. It cannot qualify the kernel.

## R28 adapter link

Use WSL Python with Unicorn 2.1.4, LLVM and the same R27 tree. Keep
the original strict failure reports for the two preceding checks. The
following commands use them as inputs and build in a private directory.

~~~sh
testdir=package/camera/tests
work="$NX769J_CAMERA_WORKSPACE"
python3 -B "$testdir/CheckSkywalk.py" --tree "$TREE" --out "$work/final/CheckSkywalk"
python3 -B "$testdir/LogCoprocessor.py" --tree "$TREE" --out "$work/final/LogCoprocessor"
python3 -B "$testdir/Metric.py" --tree "$TREE" --out "$work/final/Metric"
python3 -B "$testdir/LinkUvcAdapters.py" --tree "$TREE" --out "$work/adapters3" -j 10
python3 -B "$testdir/LinkUvcAdapters.py" --tree "$TREE" --out "$work/adapters3" --verify-only
~~~

The adapter link uses a Clang overlay. It leaves the active XNU checkout,
patch series and root set unchanged. D94AP packet metadata at offsets
0xd0 and 0xd4 overlaps buflet counts in the open kernel. Skywalk.patch
adds the private fields and clears them when packets are reused. The linker
recompiles every object whose dependency record names packet_var.h, plus
the interface and logging sources. Replacing just packet_kern.o would mix
two layouts. The interface adapter checks native fields and sets bit 29
independently of bit 28.

The RTBuddy adapters preserve the original seven-argument log ABI.
The eight-argument log and metric paths use the subsystem and the native
firehose queue. The differential tests model queue delivery and global
policy state. The metric source adds two Clang unsafe buffer access
diagnostics for the checked append and descriptor index.

The link compares assertion descriptors to a control with identical
objects before relocation. It checks the 215 USB branches, three class
addresses and all 61 new chained targets, including authentication fields.
R28 keeps all 55 closure entries with no missing or stubbed functions.
Use the resulting adapters.macho as the explicit payload kernel in a
separate output root and pass adapters.json as the kernel report.
The candidate includes the driver but has no camera startup hook.
Probe power and SMMU ownership must be established before activation.

## R29 late probe

The camera archive supplies an authenticated callback to the late display
probe. The display-only build leaves the pointer empty. The worker waits
five seconds and checks DRV2 and the command database before requesting
power. A missing platform grant produces stage 2 and error -13 after a
successful preflight. Check the CDC line beginning with NX769J camera.

The platform must retain clock, TLMM, CCI and shared ARC/BCM ownership
and report the prior AP requests on ldom5, ldom1 and ldoi2. The camera
takes the platform lock followed by the DRV2 reservation. It uses TCS2
and retains the reservation on an indeterminate command. The probe no
longer assigns IFE streams or changes the AON mux. Streaming requires
the platform to have established the matching 0x800 and 0x820 routes.
The R29b image has the worker but lacks a live platform grant.

## R34 camera ownership

The late worker checks the current command database, GCC, TLMM, Apps SMMU,
PMIC and DRV2 before enabling clocks. It reads the four PMIC peripherals
through the key driver's serialized `nx769j_spmi_window` observer. This
requires the key driver in the native link. No camera power command runs
without a separate platform owner. The R33 late firmware cache cannot
establish that owner or supply the earlier AP requests.

Collect the `NX769J camera: grant=` line along with the existing probe line.

| Field | Meaning |
| --- | --- |
| `grant` | A provider registered before the worker. Its callbacks must still accept the current resources. |
| `gccBusy` | Rejected branches in AHB, XO, QMIP N, QMIP R, HF AXI and SF AXI order, starting at bit 0. |
| `pinsBusy` | Rejected pins in GPIO 115, 116, 117, 118, 102, 3, 110, 111, 104, 7, 97 and 99 order. |
| `supplies` | Bits 0 and 1 require the sensor rails off. Capture also requires bit 2 for the PHY rail off and bit 3 for the shared 1.2 V supply on. |
| `mv` | Two matching programmed-voltage samples in PPID c44, c40, 8c2 and 8c3 order. Zero also covers an unreadable or changing peripheral. |
| `ife` | Mask 3 covers both IFE stream IDs. 0x10000 rejects the SMMU layout and 0x20000 marks a missing mapping or lock. |

The PPIDs follow the saved Android OCP notifier. Check the LDO type,
status bit 7, little-endian mV field at 0x40 and enable at 0x46 on this
hardware. These readings describe PMIC state and cannot recover AP votes.
The diagnostic masks are meaningful after the corresponding checks run.
A failed early check can leave later fields at zero.

On 2026-12-18 in Android, the idle ldom1 and ldom5 regulator views
reported disabled with zero users and fixed bounds of 1104 and 1800 mV.
The ldoi2 view was disabled with 880 to 912 mV bounds. The shared
ldoi3 regulator had three views at 1200 mV. The normal and active-only
views were enabled and the sleep-only view was disabled. Never infer a
single AP vote from one view. Camera resource addresses must identify
distinct 16-byte VRM bases. Reject enable and mode offsets as bases.

Before the late callback, the power owner must call `nx769j_camera_grant`
once and keep its grant valid. The `owned` callback must hold the ARC and
BCM floors, camera clocks, TLMM and both CCI controllers. For capture it
must also retain the shared ldoi3 supply, CSIPHY and IFE resources,
including both SMMU routes. The camera checks cold CAM_CC branches after
the GCC clocks are live, then checks CPAS selection and both CCI queues
on each master before reset. Capture checks the IFE and routes before
starting UVC and checks the PHY lane enables once the 0.9 V rail is up.

Supply exact disabled AP requests in `prior`. A permanent handoff of
**all** AP camera and EEPROM clients on ldom5 and ldom1 can instead set
`exclusiveFixed` and leave the first two prior entries empty. In that
case the camera retains the board's 1800 and 1104 mV requests with enable
cleared at shutdown. This choice requires explicit authority to replace
the previous voltage votes. Capture always requires the exact prior
ldoi2 request. The driver checks the PMIC again on each acknowledged
transition and unwinds an enable that fails to reach ready state.

All six Tiro CSIPHY clients permit 880 to 912 mV on ldoi2. R36 requests
the higher of the stable disabled PMIC setpoint and the authorized prior
AP voltage. The PMIC check verifies that exact target on enable. Shutdown
disables the rail before restoring the prior AP request. The setpoint
cannot establish that prior request.

The driver validates the PLL0 post-dividers for the 600 and 400 MHz
sources and the fractional divider for front MCLK4. Initial and recovery
resets both restore and verify the selected master's 37.5 MHz CCI fast
timings. Since both IFE streams bypass translation, the two 10 MiB
buffers use unmapped physical segments. Each full segment must be
16 KiB aligned, fit the 36-bit aperture and avoid the other slot.

Both saved `qnoc-pineapple.ko` files have HLOS MM1 at `.data+0x4bb68`
with enable mask 1 and eight members. MM0 at `.data+0x4bab0` uses a numeric
vote. The two AOP images agree on 0x5002c and 0x50028, unit 2350000,
width 64 and VCD 4. The shared owner receives MM1 (0, 1) and MM0
(851, 1702) as minimum requests. The latter uses the Android VFE
default real-time request of 2 GB/s with two 32-byte channels. Actual
bandwidth, PMIC readback, sensor IDs and frame delivery need device tests.

## Runtime boundary

R32 requires the VFE Lite88x RDI0 write master completion bit in group 1.
The stream rejects a missing DMA page, an unchanged sequence and a slot
that changed during conversion. A missing frame returns an error. There is
no synthetic grey fallback. Each virtual port keeps its own frame, offset,
timestamp and frame ID. The shared IFE can switch when a port needs its
next capture. A short header or pixel write fails the request without
advancing the port. Stage 96 means no devices were created.

Run `python -B -m unittest scripts.test_nx769j_camera_stream scripts.test_nx769j_camera`.
Test the sensor streams separately on hardware before alternating clients.

The host tests execute the power and CCI program against simulated callbacks.
They also compare the board routes with the captured Android FDT when present.
Physical sensor probe, CCI acknowledgement, CSIPHY lock, VFE RDI frames, UVC enumeration and
the iOS camera application remain device evidence and are not claimed by the
host tests. `OriginalUsbUvcABI.h` is generated by the matching kernel ABI
fixture during the UVC build; it is intentionally not a checked-in generic
header.

Only detected sensors receive ports. The single-sensor route always uses
port one. In `opd2404_uvc_report`, stage 93 means no sensor responded,
94 means AppleUSBCommon did not load, and 95 means IOUSBHostFamily did
not load. The `load` field gives the OSReturn value. A deferred or failed
load stops startup before the late C++ initializer can access USB classes.
