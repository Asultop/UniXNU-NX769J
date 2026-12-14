# NX769J stock panel transport for iOS 27

**Keep the inherited scanout.** The selected Magic9 OLED uses DSI0 command mode. The normal Android brightness request is a low-power (LP) DCS long write, virtual channel 0, type `39`, payload **`51 high low`**. For example, display brightness value (DBV) 3515 gives `51 0d bb`. It is not a PWM, WLED or I2C update. A GOP copy does not send this command. Replaying panel initialization can turn a working display black.

This is offline evidence for the supervised 24A446 RAM port, not a bus capture, live register dump or verified iOS backlight driver. See [panel selection](official-board-hardware.md#display-and-panel-selection) for the ABL and Goodix evidence and [input hashes](official-board-hardware.md#inputs-and-identification) for the DT sources. The [display record](../porting.toml) credits `GopFramebuffer`, not native DSI.

## How to read the evidence

Inputs are under `D:/FastBOOT/NX769J/Official/9008/` unless noted. Offsets and packet bytes are hex. Counts, levels and times are decimal. SHA-256 prefixes identify the exact inputs; the recipe prints full payload hashes.

| Key | Byte offset origin | SHA-256 prefix |
| --- | --- | --- |
| A | `out/menu-hardware-20261211-175320/android-abl.dtb`, property data or command header. For an empty flag, the position just past its 12-byte property header. | `48eb7ad00072dc28` |
| K | `super.img` → `vendor_dlkm_a` → `lib/modules/msm_drm.ko`, inode 129, 4,721,104 bytes. Instructions relative to ELF `.text` (add `338b0` for file bytes). Data references name their section. | `955ab7775d1f2ec2` |
| B | Absolute `boot.img` offset, including `1000` bytes before the uncompressed 6.1.68 kernel. Hash covers the `2117a00` kernel bytes only. | `576391f52031baa6` |
| D, X | `uefi.img` outer FFS `18d540`. In its decompressed buffer, FFS `96b28` is `DisplayDxe`, `2f35b0` is the Magic9 XML. D and X start at the respective payloads, not FFS headers. | D `444331244d97d4c5`, X `ca017f28cb749ac0` |
| L | `abl.img` outer FFS `1048`, nested FFS `80`, `LinuxLoader` PE. Both L and D have image base zero and matching raw offsets and RVAs in the cited sections. | `33ab9f00dc3aaa50` |

The [stock image set](official-vendor-drivers.md#image-and-scope) is from July 16, 2024 (`uefi.img:39b98`). `out/stock-firmware-20261213/extract_modules.py` used HyperOS4. Its `uefi-modules` Magic9 XML is byte-identical, but `DisplayDxe.efi` (`ac19d4d8`) and `abl-modules/LinuxLoader.efi` (`cc6f7f17`) differ. Do not transfer their code offsets. Separately, `out/power-on/trial5/before-abl.log:257-276,301-310` records a March 31, 2025 UEFI choosing Magic9, powering up, resetting high-low-high and rendering a 1116 x 2480 splash BMP successfully. That corroborates the sequence, not a DBV, packet trace or firmware revision match.

## Android brightness, end to end

1. **Binding.** `modules.load:374` names `msm_drm.ko`. `/vendor/etc/init/hw/init.qcom.rc:343-346` names `/sys/class/backlight/panel0-backlight/{brightness,max_brightness}` and panel1 (`super.img:1e734a1b5` starts the first path). K `977c0-977d0,ab398-ab42c` registers `panel%u-backlight` with a zero-based counter and the panel's logical maximum. This predicts panel0 for the first registration, not two active panels or a live sysfs reading.
2. **Two scales.** A `86a98` sets `qcom,mdss-brightness-max-level` to 2047. A `86c0c/86c24/86c34` select `bl_ctrl_dcs`, max 3515, min 15. K `.rodata+7ae8` → `sde_backlight_device_update_status` (`ae684`): blank/power state can force zero. After caps, `ae714-ae744` computes `floor(request * 3515 / 2047)` with a nonzero floor of one. K `.rodata+6de8` → `dsi_display_set_backlight` (`137cb0-137dc4`) locks the initialized panel, caches the input, applies scaling and an optional lookup, then clamps nonzero to 15–3515. Zero stays separate. ZTE limit and HDR conversions follow (`147fa4/147fb0`). A `86ac8` lists HDR thresholds 3515, 3808, 3951, 4095. These are not nits or a measured slider curve.
3. **Branch and state.** K `14ad4c-14adf4` maps PWM, WLED and DCS to types 0, 1 and 2. The dispatch at `147fb4-147fd8` uses `.rodata+ec58[2] = 31` to reach `14801c`. With ZTE feature data (`1538cc-1538dc`) it calls `zte_dsi_panel_update_backlight` at `148030`, otherwise the generic path at `148038`. ZTE saves the unswapped level at panel `+854` and can return success without transmitting during HBM, AOD or an unchanged-level FPS transition (`157be4-157c30,157d94-157dd4`).
4. **Byte order.** A `86a8c` has `qcom,mdss-dsi-bl-inverted-dbv`. Both `qcom,bl-dsc-cmd-state` and `qcom,bl-dcs-cmd-state` are `dsi_lp_mode` (`86b64/86b7c`); K `14af98-14b0dc` reads the **dsc** spelling. ZTE swaps the two bytes, temporarily sets mode bit `800`, then restores it (`157c34-157c6c,157dd8-157de4,157d14`). Both K `157c5c` and `148090` relocate to `mipi_dsi_dcs_set_display_brightness`. B `893a44-893abc` builds type `39`, length 3, stores `51` then the swapped argument with a little-endian `sturh`, and maps the mode bit to message flag 2. **Inverted means byte swap, not reversed luminance.** A raw payload needs no second swap, page change or extra `53` on the ordinary page-zero path.
5. **No proven readback.** K `13b72c-13b95c` coordinates runtime power, clocks and interrupts for continuous splash. `dsi_panel_bl_handoff` (`1482f8-148360`) seeds type 2's cache at `+570` with `3515 >> 1 = 1757`. Only type 1 (WLED) can call its provider's getter. Separately, `sde_backlight_device_get_brightness` (K `ae920`) returns zero. Neither reads the OLED DBV. A `86a28` specifies LP status reads `0a` and `fa`, one byte each, expecting `9c` and `01` (`869e8/869fc`). K `1386bc-1386e0,138788` can even force a successful BF068 status on a state mismatch. This does not validate `52` or a boot level.

## Mode tables and DSI scheduling

For the selected panel and its three timing nodes only, add `2cb282` to A to get absolute `dtbo.img` offsets in entry 16, fragment 31. All 192 timing properties match byte for byte. Of 64 panel properties, only `phandle`, reset GPIO reference and supply reference differ before fixups.

A `86dcc-86e00` says stream 0, VC 0, OLED, `dsi_cmd_mode` despite `burst_mode` at `86d48`. Controller and PHY are both 0, four lanes `0123`, LP11 init, EoT append, ULPS enabled in DT. Preserve DSC (10 bpc, 10 compressed bpp, two 558 x 20 slices per packet, topology `2 2 1`), not the CPU pixel layout. Vertical front/back/pulse are 56/8/8 throughout.

| `timing@` / Hz | H front/back/pulse | A PHY (14 bytes) | A ON / bytes / records | A switch / bytes / records | Page `40` register `bd` | A transfer time |
| --- | --- | --- | --- | --- | --- | --- |
| 0 / 60 | 248/336/8 | `86eb8` | `87608` / 1898 / 211 | `87288` / 397 / 36 | `00` | `87d80` |
| 1 / 90 | 248/336/8 | `87ebc` | `885fc` / 1898 / 211 | `8828c` / 383 / 34 | `06` | `88d74` |
| 2 / 120 | 26/76/8 | `88eb0` | `89614` / 2291 / 246 | `89280` / 420 / 38 | `05` | `89f14` |

`qcom,mdss-mdp-transfer-time-us` is **6235 us** for all three. K `14cbb4,14cd24-14cd4c,14c640-14c6b4` checks it against frame time and can further limit it. It is neither a refresh period nor a GOP copy deadline. The PHY blobs differ. The 60/90 ON tables differ only at `bd`, but switches span multiple pages, start `fe 40`, end `fe 00`, and use type `39` with flags `40` except the final `00`. Do not switch rates with `bd` alone. A `86b10` has `zte,fps_need_blank`; that literal is absent from K. It does not explain an iOS clear.

**Commands are stateful.** Each timing has 19 LP command sets. K `148448-148490,147ebc-147ed8` decodes a seven-byte header and waits after a transfer. The fields are type, skipped byte, VC, flags, wait (ms) and big-endian 16-bit payload length. Flag `40` affects batching. Track `fe` page changes: A `8790e` is `51 ab` on page `d2`, not brightness. Below, `type:payload` separates the packet type from DCS data. Offsets use 60 Hz; the same control sequences occur at all three rates.

| A | Stock sequence or consequence |
| --- | --- |
| `87cec/87cf5/87cfe`, `87d62/87d6a` | Page 00: `15:35 00` (TE), `15:53 20`, `39:51 00 00`. Page 60 tuning, back to 00, `05:11` sleep out, wait 100 ms, `05:29` display on, wait 20 ms. ON explicitly sets DBV zero. |
| `8747c/8743c/874cc` | LP1: `fe 00`, `05:39`, wait 20 ms. NOLP: `fe 00`, `39:51 00 00`, `05:38`. OFF: page 76 data, `fe 00` wait 20 ms, `28` wait 147 ms, `10` wait 20 ms. None is a harmless refresh. |
| `87084/87134`, `87154/87174/87194` | Dim-on `53 28`; restore `51 03 ff`; AOD high/mid/low `51 0f fe`, `51 06 dd`, `51 00 05`. K `157c70-157cc8,1589c4-158a34` can defer dimming work by about two frame periods. |
| `871b4/871dc` | HBM off/on: `fe 00`, `39:53 20`, `39:51 03 22` / `39:51 0f ff`. K `157ff4-158104,1583e8-158418,1586fc-158720` patches the final `51` for HBM-off and restore. These are templates, not safe fallback values. |

**TE and command DMA are different.** A `86c44-86c6c,a7dcc/a7ddc` enables dedicated tear checking, TE DCS 1, pin-select 1, primary TE source 0 on GPIO 86. A `86ca0/86cb4` requests MDP `none`, DMA `trigger_sw`, not `trigger_sw_te`. K `1494b8-1496f0` parses enums 0 and 3; `.rodata+d8b0` maps them to 0 and 4. K `129200-129244,12c00c-12c040` places pin selection at DSI `+84` bit 31, MDP at bits 6:4 and DMA in the low nibble. Scheduling can change `+84/+100/+104` (`12c450,12c63c,12c6f0`). These are fields, not a register value to replay. `zte,te-high-width = 8500` (A `86ab8`, K `153d18`) is used in microseconds in the **HBM** event/TE phase guard below 120 Hz (`a8118-a8264`), not a delay for every DBV.

**Host path.** A `8a15c/8a1b8` gives DSI0 v2.8 at `0xae94000` and its MDP interface at `0xae36000`. K `1464a4,139198-1392ec,12f52c-12f790,12fb80` traces host transfer through power, clocks, locking, command engine and `dsi_message_tx`. K `1383cc-138418` selects embedded DMA (`20`) for three bytes when controller `+700` is clear, FIFO (`10`) when set. Probe clears it; the address-space callback can change it (`133930,143664`). Both paths exist. No capture identifies the inherited one.

- B `89256c-892628` and K `1301f4,130468-1305a4,130888-1308e4` give this **derived host-buffer example** for a standalone VC0 DBV 3515: `03 00 39 c0 51 0d bb ff` (last long packet, `ff` padding). Only the three payload bytes are DCS data. LP flag 2 reaches `+3c` bit 26 (`130820,12a51c` or `130598,12a6a8`).
- K `12a4c8/12a5f8` uses a DMA address at `+48` or TPG/FIFO at `+15c/+17c`, length `+4c`, `dsb st`, then `+90` if not deferred. Controller/command enables are `+4` bits 0/2 (`12a3cc,12a460`); `+8` bit 2 is checked for MDP idle (`12bd20`). `+110` bit 0 is DMA completion (`12ab8c`), **not** a panel latch. Do not acknowledge another owner's interrupts.

## Firmware handoff

- **Cold start.** X `90d` contains all 211 Android 60 Hz ON payloads in order, excluding `ff` waits. In 77 cases XML uses `15` where DT uses `39`. X `1003-1015,107b` also sets DBV zero, then waits 160 ms after `11` and 20 ms after `29`. Termination (`10a6`) waits 120 ms each after `28` and `10`. Do not combine these sequences with Android's.
- **Brightness after init.** X `3f3,110c,112d` declares 50%, type 3, 12 bits. D `2830-2880,14598-14604` passes default sentinel 101 and resolves the percentage; a charger branch can instead request zero (`299c-29b0`). D `5e20-5e44,5ee0` looks up the Magic9 entry `42a50`, with XML at `+40` and selector at `+80`. Its `+c8` points to `42c40`; slot `+28` selects **`5794`**, not the opposite-order `55d0` (`5d80-5d8c,4edc-4f1c`). D `57d8-5860` sends type `39`, `51` then high/low of `(percent * 4095 + 50) // 100`. Thus 50% would send `51 08 00`. Neither 2048 nor Android's cached 1757 proves the handoff level.
- **Cadence.** X `55b-61b,689-71e` declares `0x3c0000` (60 Hz), `DSICmdUsingTrigger=False`, auto-refresh enabled, frame divisor 2, dedicated TE with start/init 2480. D `46436/46464` maps divisor/enable to `+2c0/+2bc`; `180ac,18144-18194,2c3a4-2c404` passes and packs enable bit 31 and a 16-bit count at interface `+2b4`. K `ec294-ec34c` independently names and decodes `INTF_TEAR_AUTOREFRESH_CONFIG`. Every second TE is a **hypothesis if retained**, not evidence of a 30 Hz screen or a recommendation to change the divisor.
- **Keep the exact boot DT node.** D `1a7f8-1a840` publishes 12-byte `DisplaySplashBufferInfo` (version 1, address, size). After a successful read, L `4b680,4cd84-4cdb0,4cf44-4cf5c` looks for `/reserved-memory/splash_region`. A missing node branches to a display-power-off attempt (`4cffc,4d01c,50920,50a38-50a44`); missing or wrong-sized `reg` takes separate errors (`4d118,4d1f4`). L `4d490-4d4c4,4d5b8-4d60c` updates the low address and size cells of the 16-byte `reg`. Preserve `cont_splash_region` and all 43 MiB at `0xe3940000 + 0x02b00000` (A `2228`, [boot DT](../board.toml), [reservation](../dts/nx769j.dts), [UEFI map](../firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c)). Do not shrink it to one frame or substitute the XNU node name in the boot DT.

## What slow or black UI means on this port

The [board DSC](../firmware/Platforms/ZTE/nx769jPkg/nx769j.dsc) sets `USE_CUSTOM_DISPLAY_DRIVER=0`. [DXE](../firmware/Platforms/ZTE/nx769jPkg/Include/DXE.inc) selects `SimpleFbDxe`, not a second stock `DisplayDxe`. [LegacyDisplayProbe.cpp](../package/display/LegacyDisplayProbe.cpp) checks the one `/arm-io/disp0` owner, phase 4, scale 3, no rotation, 1116 x 2480 x 32 at `0xe3940000`, row 4464, 11,070,720 bytes. Direct DPU and GPU presentation are off. `vsync=60` is a work-loop timer, not TE. The pinned `out/ios27/ram20/NativeLegacyDisplay.cpp:1297-1345,1552-1576,1701-1734,1790-1795` retires after CPU stores and `dsb sy`. A blank fills `ff000000`, not `51 00 00`.

Preserve `native_legacy_prepare_scanout` → [row writer drain](../package/usb/Nx769jPanel.c) → copy/clear → barrier → [preview](../package/display/GopPreview.cpp) and completion. Only a recognized logo lets boot text resume. A non-logo, blank or error ends it. The [staged callback](../scripts/build-gop-legacy-display-27.py) borrows checked BGRA source pixels only until return, with their own stride (4608 observed); fallback uses finished GOP memory. `cached=1` and `panel readback` describe memory, not panel output. Never retain the source, sleep, poll DSI or gate retirement on brightness here.

| Existing evidence under `out/ios27/` | Interpretation |
| --- | --- |
| `ram19/trial.log:266-273,303` and [run 19](EARLY-CDC.md): handoff copy 7, clear after 8, clock/swipe on black at 65, Settings at 448. Slow interaction reported. 920 copies, one clear, 921 retires, zero errors. | Black content and a deliberate clear both occurred. Missing wallpaper or icons in the sampled pixels calls for checking composition, assets and app registration first. DBV cannot restore absent pixels. Five diagnostic captures cost 27,632–214,724 us each on this path. |
| `ram20/trial.log:285`: copies 19–118, device timestamps 244897659–247507148 us. [Run 20](EARLY-CDC.md#d94ap-ram-runs-20-to-22) reports CPU copy mean 6194 us, peak 9410 us at 600 copies. | 26.36 ms per gap over 99 intervals, not a panel FPS measurement. Compare gaps, copy time, probe time, missed timer ticks and input timestamps with sampling off. The proximity to 6235 us does not link those independent clocks. |
| `ram25/hw.log:172-181,320-326,410-416`: cached source, handoff 5, clear after 9, bar match at 13 about 264 ms later. | The overlay stopped and later source pixels changed. A bar match does not prove unlock, a panel refresh or optical output. |

**Next integration boundary, not tested here:**

1. Keep GOP unchanged. Compare source, finished GOP and independent visible frames on the same timeline. If GOP changes brightly but the panel stays black or stale, check inherited power, scanout and refresh before blaming DBV. Only with known-safe powered mappings and ownership, compare passive interface `+2b4`, status `+26c` bit 0, line `+b0` low 16 and frame deltas against TE. K `ebbd0-ebc78,ec194-ec26c` selects `+ac` or `+a4` by capability and bit 31 of `(+4 OR +2b4)`. A static sample cannot establish cadence.
2. Observe iOS requests first. Under `3rds/`, `UniXNU-houji-ios27-hannana26/package/HoujiBacklight.cpp` and `UniXNU-sheng/package/AppleARMBacklight.cpp` show `AppleARMBacklight` matching, `backlight-control`, `BrightnessMilliNits` and signed 16.16 `brightness-nits`. Do not copy calibration, houji's 25–2866 square curve, `52`/307 fallback or FIFO masks, or sheng's two KTZ8866 I2C engines and dual-interface `DisplayTimingProbe.cpp` writes. `UniXNU-houji-Kizashi3/vendor/drivers/HoujiHID/HoujiPanelPower.cpp` illustrates holding boot brightness through UI and wake transitions, not NX769J policy.
3. A future opt-in brightness worker should coalesce to one pending request, retain the inherited level until a verified visible frame, and require exclusive command ownership, powered clocks, idle engines and known page-zero normal mode. Start with bounded nonzero DBV only. On uncertainty or timeout stop, preserve GOP and restore only owned state. No speculative zero, reset, rail, ULPS, sleep, HBM, DSC, PLL, trigger, CTL or auto-refresh changes. Record request, host completion and visible response separately.

## Read-only reproduction

From the board root in PowerShell, use the saved DT, not a device. Expect base [2] of 6 at `8b5cac`, overlay [16] of 26 at `310c8a` and a pass for 5,543 focused properties. The log command only reads saved text.

```powershell
$r = 'D:/FastBOOT/NX769J/Official/9008'
python -B scripts/nx769j_stock_fdt.py --vendor-boot "$r/vendor_boot.img" --dtbo "$r/dtbo.img" --live-dtb out/menu-hardware-20261211-175320/android-abl.dtb
rg -n 'choose zte|high2low|RenderBGRT|handoff copy=|GOP (blank|sample|source|span=band|bar=)' out/power-on/trial5/before-abl.log out/ios27/ram19/trial.log out/ios27/ram20/trial.log out/ios27/ram25/hw.log
```

Paste the three Python blocks in order into one PowerShell here-string. Start with `@'` on its own line and end with `'@ | python -B -` on a new line. Only the last disassembly step needs an existing Capstone installation. The board parser unwraps firmware in memory, without invoking its extraction CLI. No vendor code runs.

```python
from pathlib import Path
from hashlib import sha256
from struct import unpack_from as u, iter_unpack
from scripts.fdt import walk
import runpy
root = Path('D:/FastBOOT/NX769J/Official/9008')
def read(name, pos, size):
    with (root/name).open('rb') as f:
        f.seek(pos); data = f.read(size)
    assert len(data) == size
    return data
A = Path('out/menu-hardware-20261211-175320/android-abl.dtb').read_bytes()
a = dict(walk(A)); o = dict(walk(read('dtbo.img', 0x310c8a, 549771)))
p, = [s for s in a if s.endswith('magic9_dsc_cmd')]
q = '/fragment@31/__overlay__' + p[4:]
assert {k for k in a[p] if a[p][k] != o[q][k]} == {'phandle','qcom,platform-reset-gpio','qcom,panel-supply-entries'}
for k,v in a[p].items():
    if any(x in k for x in ('bl-', 'brightness-max', 'trigger', 'te-pin', 'te-dcs', 'panel-type')):
        print(k, int.from_bytes(v,'big') if len(v)==4 else v or 'present')
assert a['/reserved-memory/splash_region']['reg'] == bytes.fromhex('00000000 e3940000 00000000 02b00000')
def packets(v):
    i = 0; page = None
    while i < len(v):
        ty, b1, vc, flags, wait, n = u('>5BH', v, i)
        d = v[i+7:i+7+n]; assert n and len(d) == n and vc == 0
        if d[0] == 0xfe: page = d[1]
        yield i, page, ty, flags, wait, d
        i += 7+n
on = []; total = 0
for j, (start, switch) in enumerate([(0x87608,0x87288),(0x885fc,0x8828c),(0x89614,0x89280)]):
    s = '/qcom,mdss-dsi-display-timings/timing@' + str(j)
    t = a[p+s]; assert t == o[q+s] and len(t) == 64
    assert [v for k,v in t.items() if k.endswith('-state')] == [b'dsi_lp_mode\0']*19
    sets = {k:list(packets(v)) for k,v in t.items() if k.endswith(('-command','-commands'))}
    count = sum(map(len, sets.values())); total += count
    assert len(sets) == 19 and count == (318,316,355)[j]
    print(j, count, u('>I',t['qcom,mdss-dsi-panel-framerate'])[0],
          u('>I',t['qcom,mdss-mdp-transfer-time-us'])[0], t['qcom,mdss-dsi-panel-phy-timings'].hex())
    if not j:
        for k, rows in sets.items():
            if len(rows) <= 4: print(k, [(hex(r[2]),r[-1].hex(),r[4]) for r in rows])
    for key, at in [('on',start),('timing-switch',switch)]:
        k = 'qcom,mdss-dsi-'+key+'-command'; v = t[k]; rows = sets[k]
        assert A[at:at+len(v)] == v == read('dtbo.img',at+0x2cb282,len(v))
        print(j,key,len(v),len(rows),[(hex(at+i),hex(pg),d.hex(),w) for i,pg,ty,f,w,d in rows if d[0] in (0x51,0xbd) or w])
        if key == 'on': on.append([bytes([r[2]])+r[-1] for r in rows])
assert total == 989
fw = runpy.run_path('scripts/extract-uefi-drivers.py')
def payloads(name):
    return {e['name']:e['payload'] for e in fw['flatten'](fw['collect']((root/name).read_bytes()))}
pe = payloads('uefi.img'); D = pe['DisplayDxe']; L = payloads('abl.img')['LinuxLoader']
X = pe['Panel_zte_bf068_rm692h0_6p8_magic9_dsc_cmd.xml']
seq = X.split(b'<DSIInitSequence>')[1].split(b'</DSIInitSequence>')[0].splitlines()
x = [bytes.fromhex(s.decode()) for s in seq if s.strip() and not s.lower().strip().startswith(b'ff')]
assert len(x) == len(on[0]) == 211 and [r[1:] for r in x] == [r[1:] for r in on[0]]
diff = [(r[0],t[0]) for r,t in zip(x,on[0]) if r != t]
assert diff == [(0x15,0x39)]*77
assert u('<Q',D,u('<Q',D,0x42a50+0xc8)[0]+0x28)[0] == 0x5794
assert L[0x9959c:].startswith(b'/reserved-memory/splash_region\0')
```

These are the three extents of inode 129 in this image only. Leave both holes zero. To derive them independently, use the [ext4 inode recipe](official-vendor-drivers.md#offline-reproduction) with `member(0x22b100000, 129)`. Resolve ELF calls through `.rela.text`, not the unrelocated branch immediate. In B, each signed PREL32 displacement is relative to its own field.

```python
K = bytearray(4721104)
for dst, src, blocks in [(0,0x22caaa000,8),(0x9000,0x22cab2000,498),(0x1fc000,0x22cca4000,645)]:
    n = min(blocks*4096, len(K)-dst); K[dst:dst+n] = read('super.img',src,n)
assert sha256(K).hexdigest() == '955ab7775d1f2ec2f9f4c6acdb72fac88b2a66263ffc04404b32bbce573882ad'
assert read('super.img',0x22c9b1000,6847).splitlines()[373] == b'msm_drm.ko'
assert read('super.img',0x1e734a1b5,48).startswith(b'/sys/class/backlight/panel0-backlight/brightness')
assert u('<I',read('boot.img',8,4))[0] == 0x2117a00
B = read('boot.img',0,0x2118a00)
for tag,data in [('A',A),('K',K),('B kernel',memoryview(B)[4096:]),('D',D),('X',X),('L',L)]:
    print(tag,sha256(data).hexdigest())
name = b'mipi_dsi_dcs_set_display_brightness\0'
def prel(i): return i + u('<i',B,i)[0]
assert prel(0x1586a74) == 0x893a30 and B.startswith(name,prel(0x1586a78))
assert K.startswith(name,0x21d588) and u('<I',K,0x21d580) == u('<I',B,0x1598af8) == (0x76f63b56,)
calls = {off:info for off,info,add in iter_unpack('<QQq',K[0x220008:0x220008+0x194190]) if off in (0x148090,0x157c5c)}
assert len(calls) == 2
for info in calls.values():
    sym = 0x3faab0 + 24*(info >> 32)
    assert info & 0xffffffff == 283 and K.startswith(name,0x45f664+u('<I',K,sym)[0])
```

```python
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
arm = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
def show(data, start, end):
    base = 0x338b0 if data is K else 0
    for pc, size, op, args in arm.disasm_lite(data[base+start:base+end],start):
        print(hex(pc),op,args)
show(K,0x157dd8,0x157de8); show(K,0x157c34,0x157c70); show(B,0x893a44,0x893ac0)
show(D,0x57d8,0x5864); show(L,0x4cf44,0x4cf60)
```
