# NX769J release pipeline

`tools/nx769j_pipeline.py` records repeatable release work on disk. The main
thread reads the release state, manifest and last failed gate instead of
rescanning build trees and raw captures.

## Layout

Mutable release data defaults to `D:/Unixnu-build`.

```text
out/releases/<release>/state.json
out/releases/<release>/manifest.json
out/releases/<release>/logs/
out/releases/<release>/logs/archive/
out/releases/<release>/summary.md
candidates/<release>/
```

Release and candidate names must be single path components. The resolved
release or candidate must remain a direct child of its configured root. Existing
links or junctions that escape either root are rejected.

The source checkout remains under `C:/AsulTop/UniXNU-NX769J-DPSK`. Build
outputs remain under `D:/Unixnu-build/out`. The macOS build channel is the local
QEMU forward at `127.0.0.1:5555`.

## Commands

```powershell
python tools/nx769j_pipeline.py doctor --release r38
python tools/nx769j_pipeline.py source --release r38
python tools/nx769j_pipeline.py test --profile host
python tools/nx769j_pipeline.py build --profile r38
python tools/nx769j_pipeline.py package --profile r38
python tools/nx769j_pipeline.py device-status
python tools/nx769j_pipeline.py edl --release r38
python tools/nx769j_pipeline.py preflight --candidate r38 --release r38
python tools/nx769j_pipeline.py flash --candidate r38 --slot boot_a
python tools/nx769j_pipeline.py capture --release r38 --seconds 180
python tools/nx769j_pipeline.py capture --release r38 --import D:/Unixnu-build/candidates/r38/raw/cdc.raw
python tools/nx769j_pipeline.py evidence --release r38 --group gpu --lines 20
python tools/nx769j_pipeline.py handoff --release r38 --dir D:/Unixnu-build/handoffs
python tools/nx769j_pipeline.py report --last
python tools/nx769j_pipeline.py iterate --profile r38
python tools/nx769j_pipeline.py iterate --profile r38 --flash --to-edl
```

`iterate` without `--flash` runs source, tests, build and package. It does not
enter EDL or start a CDC capture. EDL requires `--flash` or an explicit
`--to-edl`. Commands do not substitute device proof for host evidence. Host,
QEMU and device runs remain separate records.

## State and manifests

`state.json` is authoritative. Every state change is written while holding the
release's `.pipeline.lock`. Before a new state is published, `manifest.json` is
marked with `committed: false` and a non-success status. The state is then
written and the manifest is committed from that same state. A failed final
manifest write leaves the manifest pending, so it cannot claim a success absent
from the state.

Source snapshots record the branch, HEAD, submodules, input hashes and up to 512
dirty paths. A package profile can declare checked artifacts with expected byte
counts, SHA-256 values and dependency names. The pipeline rejects missing,
changed, disconnected or cyclic artifact graphs and publishes the accepted graph
in both `state.json` and `manifest.json`. Every stage records `running` before launch. Normal completion
records the return code and end time. A timeout records `failed`, a null return
code and `ended_utc`, sets the top-level failure gate and exits nonzero. A
command with no applicable stage also fails.

The R38 profile contains the RAM-defconfig configure and kernel build commands.
Both use `kernel_out_wsl`, scoped to `/home/alivn/unixnu-out/<release>`. Further
profile stages are added only after their complete input and output contracts
exist.

## Device locations

`device.expected_location` is the fixed USB location for the NX769J test cable.
CDC capture, EDL entry, an existing EDL attachment and flash all require one
matching device at that location. EDL, live capture and flash hold the same
cross-process `.device.lock` lease. A second pipeline owner fails with
`device lease busy` instead of opening the handset concurrently. Offline,
unauthorized and multiple ADB devices are not classified as a usable online
device. EDL acceptance requires `05c6:9008` at the
same location after the CDC attachment disappears. `device-status` reports
serial CDC, EDL, ADB and Fastboot separately.

`device.adb_reboot_edl` remains disabled by default. When enabled, an ADB reboot
is accepted only after a fresh `05c6:9008` attachment is observed at the fixed
location.

## CDC capture

A capture writes a unique staging file. Any existing `logs/cdc.raw` is moved to
`logs/archive/` before the attempt. Only a zero-exit capture with nonempty output
is promoted to `logs/cdc.raw`. A failed attempt leaves the previous capture in
the archive, preserves a partial failure file separately and records
`capture.current: false`.

A live capture is bounded by `device.capture_max_seconds` and
`device.capture_max_bytes`, passed to the probe as `--max-bytes`. Log extraction
streams the file on disk, splits concatenated CDC fragments, normalizes changing
timestamps and counters, and keeps only the requested number of unique
signatures. Repeated records include an occurrence count. The accepted
signature map is cached in `state.json`, so later `evidence` queries do not scan a
large raw file again. When a newer capture is adopted, the state records count
changes for each repeated signature relative to the previous capture. `evidence --group` provides fixed queries for boot, failure,
display/GOP, UFS, GPU, battery, camera, Wi-Fi and storage. Raw multi-megabyte CDC
captures are never copied into the state or chat report.

## Flash gate

`preflight` runs before any EDL request. It verifies the candidate path, image
hash, installer hash, exact 96 MiB size, Android v4 header, header size and AVB
footer without opening the USB device. `iterate --flash` runs this gate before
EDL. A failed preflight never queries the device.

`flash` accepts only `boot_a`. The candidate is a direct child of
`D:/Unixnu-build/candidates` and must contain `boot.img` plus one installer,
either `install.py` or one uniquely named `install-*.py`. The device must be EDL
at the fixed USB location before the installer starts. The state records both
the image and installer SHA-256.

A zero installer return code is necessary but insufficient. The pipeline
requires a newly written `handset-1/record.json` and verifies:

- `verified: true` and no failed marker.
- The installer location matches `device.expected_location`.
- `candidate_expected` matches the current `boot.img` SHA-256.
- `install_readback` matches that same SHA-256.
- Backup, recovery and GPT proof hashes match their expected values.

A missing, stale, unreadable or mismatched report fails the flash state even when
the installer exited zero. The pipeline independently hashes the recorded boot
backup, install readback, recovery before/after, and GPT before/after proof
files. A report string that does not match those files is rejected.

A successful write advances `last_flashed`, not `last_good_release`. The release
becomes `last_good_release` only after a current capture contains a launchd,
SpringBoard or backboardd boot marker and remains bound to the candidate SHA-256.

## Profiles

`configs/pipeline.toml` defines host tests and release stages. A stage names one
of three runners.

- `windows` executes an argv array directly.
- `wsl` quotes each argv element and runs it inside `Ubuntu-24.04`.
- `mac` quotes each argv element and runs it over the local macOS SSH forward.

Every stage and test command must be an argv array. Raw shell strings are
rejected before launch. Stage names must be one safe path component, so they
cannot escape the release log directory.

Path placeholders include `{repo}`, `{repo_wsl}`, `{core_wsl}`,
`{kernel_out_wsl}`, `{build_root}`, `{release_root}` and `{candidate_root}`.

Add stages only after the command and all required artifacts exist. Profiles
without an applicable stage fail instead of reporting an empty success.

## Handoff

Each implementation agent writes one compact JSON record. The public fields are:

```json
{
  "module": "gpu",
  "status": "host_verified",
  "files": [],
  "tests": [],
  "builds": [],
  "risks": [],
  "suggested_finding": "",
  "suggested_evidence": "",
  "next_device_check": []
}
```

`schema_version: 1` is accepted when present. `status` is one of `planned`,
`in_progress`, `implemented`, `blocked`, `failed`, `reviewed`, `host_verified`,
`device_verified`, `superseded` or `not_applicable`. `suggested_evidence` may be
one string or a list. A record is limited to 256 KiB, each list to 256 items and
each item to 4 KiB.

Handoff collection requires explicit `--path` or `--dir` inputs. It never scans
historical reports implicitly. The state stores validation results and file
hashes, not the original long report text into chat. Detailed build logs and CDC
captures remain on disk.

## Verification

Run these host checks after changing the pipeline:

```powershell
python -B -X utf8 -m unittest scripts.test_nx769j_pipeline -v
python scripts/check-host-suite.py --quiet
```

The pipeline tests mock device discovery and installers. Passing them proves host
state handling only. Device boot, storage, display, input and GPU checkpoints
still require a separately authorized hardware run.
