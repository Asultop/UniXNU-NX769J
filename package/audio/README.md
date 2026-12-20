# Audio

The audio DSP's graph manager (APM) commands for both the older TDM reference path and the
NX789J-compatible I2S speaker path, as GPR packets, plus a read-only AW88261 identity probe. The host
fixtures do not touch a device: the packet builders turn a board configuration into the bytes one
GLINK intent carries, and the probe is advanced by the caller through the existing `GeniI2c` state
machine. Houji's iOS 27 24A446 `ShengAudioAbi.h` and HAL mount remain the primary userland contract;
this module only supplies the board-facing DSP graph and read-only amplifier identity checks.

## What it is

`PadAudioReach.h` / `PadAudioReach.c` are a port of the device-verified SM8650 macOS port at
`3rds/UniXNU-caihong-breezeczz/package/PadAudioReach.c` and `.h` (OPD2404 tablet). File names,
opcodes, parameter ids, module ids and instance ids are the reference's. The reference includes
`../sources/UniXNU-sheng/package/ShengGpr.h`, a path that does not exist in that checkout; the port
includes this repository's `package/ShengGpr.h`.

| Part | Contents |
| --- | --- |
| opcodes | APM `0x01001000`-`0x0100100C`, `0x02001001`, `0x0400100A`, `0x05001004` and the module and instance ids (reference header lines 19-42) |
| builders | graph open, TDM and I2S speaker endpoints, playback formats, the shared memory endpoint, graph start/stop, map, unmap and write |
| property pair | `PARAM_ID_FRAME_SIZE_FACTOR` `0x08001018` = 1 and `PARAM_ID_HW_EP_DMA_DATA_ALIGN` `0x0800106A` = 2, MSB aligned (reference `.c` lines 202-209 and header lines 9-10) |
| parser | `pad_ar_parse` classifies a basic result, the framework state, a map completion and a write completion, and refuses a short payload |

A packet is a 24-byte GPR header (`GPR_HEADER_BYTES`, version and header size, packet size, ADSP
destination from the APPS domain, the client port, the APM instance, the token and the opcode), then the
16-byte APM command header whose last word is the size of everything after it, then parameter blocks of
16 bytes of header plus a body padded to eight bytes. `MEM_MAP`, `MEM_UNMAP` and `WRITE` carry a bare
command body instead and pad to a command header.

## Board facts, not constants

The original reference hardcodes the OPD2404 acdb values for its TDM interface. Those values remain
available through `PadArTdmIntf`, but NX769J's saved vendor FDT describes an MI2S card instead:
`qcom,mi2s-audio-intf = <1>`, `qcom,tdm-audio-intf = <0>`, with `qcom,sec-mi2s-gpios`. The newer
`PadArI2sIntf` path therefore emits `MOD_I2S_SINK` and parameter `0x08001019`. The host fixture uses
the NX789J-compatible primary-MI2S fields `lpaif=0`, `i2s_interface=0`, `data_line=2`,
`ws_source=1`, and the factory AW88261 ACF direction of 48 kHz, 32-bit, stereo. The stock
`pri_mi2s_rx` DAI links both AW88261 amplifiers. Exact ACDB lane selection remains a device
checkpoint.

After a successful memory map, `pad_ar_nx769j_speaker_step` encodes the
NX789J graph order. Open and configure the sink, open the stream, set its
decoder and converter formats, then configure shared input. Prepare both
graphs before starting either. The shared input and decoder use 16-bit
interleaved PCM. The converter outputs 32-bit unpacked PCM for MI2S.
The owner must wait for each matching successful reply before advancing.
The packet tests cannot establish DSP readiness or amplifier routing.

R83 observed the descriptor and AP transmit FIFO only. With no ADSP
slave or receive FIFO, the board cannot open the GPR channel.

What a device run has to measure before that argument can be filled in:

- the TDM interface the speaker endpoint uses (the LPAIF index and which of the SoC's TDM instances),
  and whether the sync is short or long, internal or external;
- the slot mask and slot width the codec and the amplifiers expect, and the sync delay and inversion if
  the bus needs them;
- the amplifier count, part number and I2C bus and address for each amplifier, which decides the graph
  module count and the power sequence around it;
- the acdb calibration for this handset, because the reference values belong to the tablet's own acdb and
  nothing on the host can derive another board's.

None of these can be derived on the host: the acdb is a per-device calibration blob, and the slot
assignment is wiring. The port keeps them as arguments so the first device measurement is the only thing
that has to change.

## Shared gap

`drivers/Unixnu-sm8650-common/kits/Sm8650Platform/` has no AudioReach header. The APM opcodes, the
parameter and property ids and the module and port ids are SM8650 ADSP protocol contracts, not board
policy, so they belong in the shared SoC repository next to `Sm8650VideoCc.h` and `Sm8650GeniUart.h`.
This package keeps the only copy so the port is testable today; when the shared header exists,
`PadAudioReach.h` should include it and keep only the board-facing names, the way
`package/power/WatchdogCore.h` includes `Sm8650Watchdog.h`.

## AW88261 identity probe

`Nx769jAw88261.{c,h}` only reads the chip-ID register `0x00`. It accepts the factory addresses `0x35`
(bottom/left) and `0x34` (top/right), recognizes PIDs `0x2113` and `0x2013`, and uses the existing
`GeniI2c` read state machine. It never sends a soft reset, writes an ACF profile, changes volume or
touches a PMIC/SPMI register. The probe also refuses the NX789J `0x6a` address.

## Host check

```sh
mkdir -p out/AudioReachPack
gcc -std=c11 -Wall -Wextra -Werror -c package/ShengGpr.c -o out/AudioReachPack/sheng-gpr.o
c++ -std=c++17 -Wall -Wextra -Werror package/tests/AudioReachPack.cpp package/audio/PadAudioReach.c \
    out/AudioReachPack/sheng-gpr.o -o out/AudioReachPack/AudioReachPack
out/AudioReachPack/AudioReachPack
c++ -std=c++17 -Wall -Wextra -Werror package/tests/Nx769jAw88261.cpp \
    package/audio/Nx769jAw88261.c package/usb/GeniI2c.c \
    -o out/AudioReachPack/Nx769jAw88261
out/AudioReachPack/Nx769jAw88261
```

`ShengGpr.c` is compiled as C because it uses C designated initializers; `PadAudioReach.c` compiles as
either C11 or C++17. The fixture's expected bytes are not typed from the port. They are what the
reference implementation itself emitted when compiled unmodified as C11 against this repository's
`ShengGpr.h`, with every builder called once with one fixed argument set: port 1, token `0x1234`,
format 48000 Hz / 32 bits / 8 channels, map address `0x00000000a0001000` with `0x2801` bytes, handle
`0x42` and a `0x1000`-byte write. A mismatch is a port defect, not an updated expectation.

The fixture covers nine packets byte for byte (296, 168, 408, 152, 96, 64, 60, 44 and 68 bytes), the
GPR header and command size of each, the generic opener reproducing the reference's one-module speaker
graph, the frame-size and DMA-align property block as two 24-byte images, a capacity one byte short of
every packet, an empty and a header-sized capacity, a null buffer and null arguments, the write canary
that proves a refused call never writes past the offered capacity, a topology whose encoding exceeds one
GLINK intent, out-of-range formats and TDM blocks, the map length whose page rounding would wrap, the
slot mask helper and the answer parser.

A host pass proves the byte layout and the refusal paths. It does not prove that the DSP accepts the
packets, that the TDM interface described by a board's arguments matches its wiring, or that the
amplifiers are powered and unmuted. Those need a device run with the measured acdb values.
