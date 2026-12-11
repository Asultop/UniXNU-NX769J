# Capture the NX769J panel over CDC

The device owner reported reaching the iOS Home Screen on December 12, 2026. The successful boot image and its CDC trace have not been identified. That observation is separate from testing the screenshot command below. It does not establish lock-screen input, GPU acceleration or repeatability.

## Use

1. Keep the successful image. Build both the board display and CDC archives into a separate diagnostic kernel. Add `nx769j-shot=1` alongside `nx769j-cdc=1` **only to its XNU entry**. Stock menus leave capture disabled. This command cannot be added to a running kernel from the PC. That kernel arms capture only when the panel geometry, row stride and scanout extent match, and allocates the 8,303,040-byte RGB buffer on the first request: an allocation of that size at display start returned NULL on the handset, so the first request pays for it. A boot whose panel does not match arms nothing and answers every request with `NOTREADY`.
2. Boot that diagnostic kernel when ready and leave a recognizable, non-sensitive screen visible. Close any serial monitor that owns the CDC port. Use a trusted USB host: the boot flag grants the connected host access to visible pixels for this boot. The request token identifies the transfer; it does not authenticate the host.
3. On the PC, from the board checkout, run:

   ```powershell
   py -m pip install pyserial
   py scripts/capture-nx769j-screen.py --out desktop.png
   ```

   The receiver selects `1209:316d` with identity `NX769J-20F66`; `--port COMx` further restricts that selection. It never opens `05c6:9008`, sends EDL, reads a partition or writes an image to the phone. A complete capture replaces the named **host** PNG. A timeout, bad CRC or missing chunk leaves an existing file intact.

## Wire format, version 1

| Direction | Record |
| --- | --- |
| Host to normal XNU worker | `NX769J SHOT1 <token>\n`; the token is eight lowercase hex digits |
| Device to host | `\r\nNXSHOT1 <token> <offset> <crc>\r\n`, immediately followed by `min(3072, remaining)` raw RGB bytes |
| Unsupported geometry or no capture memory | `\r\nNXSHOT1 <token> NOTREADY\r\n` |

Offset (from byte zero) and IEEE CRC-32 of the chunk are eight lowercase hex digits. V1 is fixed at 1116 x 2480, RGB888, top row first, with no alpha or row padding. Completion requires exactly 8,303,040 validated bytes at consecutive offsets. The panel copy runs under the display copy workloop gate, including when the desktop is idle, and it reads the scanout directly, so a panel that still shows the firmware console is captured as it appears. The USB worker sends the resulting immutable RAM snapshot without holding the display gate. Console text may appear **between** records. Session records do not enter the replayable log ring. Disconnect, bus reset or DTR drop invalidates the request. An idle transfer releases its snapshot after 15 seconds without progress. One request per second is accepted, and a request that arrives while a snapshot is still copying, or whose snapshot was released mid-copy, answers `NOTREADY` instead of being queued; repeat it. Panic still uses its own EDL interpreter; a panic or interrupted capture is not a PNG.

## Acceptance

Host tests exercise the board RGB conversion and wire encoder against the Python decoder, and exercise session cancellation against the DWC3 event simulator. For hardware acceptance, compare the PNG with the visible panel (orientation, colors and top/bottom edges); then change pages and request another frame. Record the tested boot-image SHA-256 and which UI action was visible. Do not commit personal screenshots.
