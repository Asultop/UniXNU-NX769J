# PM8550 battery current limit monitoring

The D94AP diagnostic profile uses the existing SPMI observer and the 50 ms
EPSS worker. `nx769j-bcl=1` selects only observer reads. It requires
`nx769j-keys=1`, `nx769j-epss=1` and `nx769j-gpu-ro=1` in the supervised RAM
image. Removing the BCL flag restores the older TSENS-only governor. Keep
USB supervision and the read-only root in either case.

## Firmware evidence

The [stock DTBO](official-board-hardware.md) entry 16 puts `bcl@4700` under
`qcom,pm8550@1` in fragment 2 and `qcom,pm8550b@7` in fragment 4. The saved
Android ABL tree agrees under `/soc/qcom,spmi@c42d000`. Both nodes say
`qcom,bcl-v5`, `reg = <0x4700 0x100>` and name three interrupt levels. The
board resolves PPIDs `0x147` and `0x747` in the live v7 arbiter table.

Use the [legacy LZ4 and newc procedure](official-gmu-smmu.md) to read
`lib/modules/bcl_pmic5.ko` from each local `vendor_boot.img`. Both modules
are 34,888 bytes. SHA-256 values follow.

| Input | Digest |
| --- | --- |
| `D:/FastBOOT/NX769J/Official/9008` | `f9d869f1a7fe29ee7402b20c1fcbd3bd8d16451c2f95e327c02d1415d13757cc` |
| `D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware` | `096613d0af45a175b591856d84a6a710a81224954e13f7411dfd2ffe11730e5c` |
| Both `.text` at file `0x1350`, 5600 bytes | `14838cba87b730bf0d4db0f5d57297a2e5d1d6f86ddf4d56cdbc0aa110d97aea` |
| Both `.rela.text` at `0x4008`, 8304 bytes | `691d44bb68ed36638929c8788989511bd884525b0fa55157b8675a1c74a6f05d` |

These are local ELF section and LLVM `llvm-objdump -dr` results. REA's
pwntools provider was unavailable on the Windows host. The instruction
offsets below are relative to `.text`.

| Peripheral offset | Android module | XNU reader |
| --- | --- | --- |
| `01`, `0e` | `bcl_probe` at `1f8`, `240`, `2b0-2c4` checks digital major and bit 0 of parameter 1 | Require major 4. Cache identity only. |
| `46` | `450-460` writes `80` to enable the monitor | Check bit 7. Leave disabled monitors untouched. |
| `08` | `bcl_read_lbat` at `12ec-1338` selects masks `1,2,4` | Sample enabled comparators even without an ADC. Latch the low three bits. |
| `76` | `bcl_read_vbat_tz` at `890-8e8` handles sentinel `7f` before multiplying by 49827 and dividing by 1000 | Read only with ADC capability. Reject zero, `7f` and higher. Never reuse the Android driver's last value. |

The [reader](../package/keys/Nx769jKeys.cpp) shares the key driver's lock for
one transaction at a time. No PMIC write, IRQ acknowledgement, conversion
request or charger command is issued. A disabled bank or a bad transaction
backs off independently for 19 intervening ticks. The status `no-adc`,
`disabled`, `error`, `no-sample` or `unsupported` gives no voltage. The raw
value is a local channel reading. Its relation to pack voltage, battery
percentage, current direction and charger status remains unknown.

## Run 27 policy and reproduction

Run 27 needs eight successive valid readings above 3600 mV from both banks
to lift its half-frequency ceiling. An active level on either bank latches
the lowest non-boost row for d1 through d3. The TSENS limit still applies.
Domain 0 stays read-only. The test limits are engineering choices.

`probe-usb-console.py --edl-at-end` honors a complete `NX769J BCL trip`
record on a supervised connection. The host stops feeding, uses the current
port for PREPARE and GO when the boot lease, IRQ marker and ACK are present,
and checks a fresh same-path 9008. It reports the interrupted trial as a
failure even after successful recovery. A previous boot's PON record alone
cannot trigger this path. Preserve both raw captures when comparing resets.

```powershell
python -B -m unittest discover -s scripts -p test_armcpu_observer.py
python -B -m unittest discover -s scripts -p test_probe_usb_console.py
python -B -m unittest discover -s scripts -p test_power_on_capacity.py
$base = 'D:/UniXNU-NX769J/24A446'
python -B scripts/nx769j_pon.py "$base/hw-ram26/reboot.cdc" "$base/hw-ram27/boot.cdc"
```

## Run 27 observations

The live arbiter resolved SID1 to APID 555 and SID7 to APID 588. Resolve
these again on each boot. Both reported major 4, enable `80` and IRQ `10`.
SID1 parameter `30` lacks an ADC. SID7 parameter `47` permits a reading.
The 53 reports showed no read failures and no comparator trip. SID7 went
from 3537 to 3089 mV. The two-ADC condition in run 27 therefore held the
half-frequency cap for the whole run. The last limits on d1/d2/d3 were
1401600, 1478400 and 1497600 kHz.

Comparing the run 26 reboot FIFO with the next boot retained 41 events and
added 17. None of those 17 was a UVLO. The old SID1 entry cannot identify
a new reset. See [the capture summary](EARLY-CDC.md#d94ap-ram-run-27).

## Run 28 policy

The 50 ms worker now accepts SID1 `30` with an enabled comparator and
no ADC, and SID7 `47` with a valid ADC. Eight consecutive samples above
3600 mV restore the normal TSENS ceiling. A missing channel, changed
identity or lower reading keeps at most half the highest frequency. A
valid SID7 reading at or below 3300 mV immediately requests the lowest
non-boost row. Four such consecutive samples latch the limit and emit
`NX769J BCL low sid=7`. A gap over 300 ms resets the sample streaks.
Comparator levels still latch independently. These limits are conservative
trial settings. No pack scale or factory cutoff has been established.

With `--edl-at-end` the host treats the latched message as a power stop.
For older kernels it also accepts two valid low readings 4 to 8 seconds
apart in device time. It checks the raw conversion and ignores untimed
echoes. Replaying run 27 in 113-byte chunks requested a stop at 150671316
device us and 3238 mV. The full log reached 3089 mV. A live automatic
return still needs a GO and a fresh same-path 9008. Compare SMEM item 81
only as a [boot snapshot](official-battery-sources.md#passive-boot-record).

## RAM39 supply policy

The stock BCL and CPU modules come from the two `vendor_boot.img` files
listed above. The stock image has SHA-256
`c479245c1623d8ed1f41697c44c71a42251b6b1350d5d9a59d2fe0f45f60b1b4`.
Compare the current, voltage and USBIN records from the same boot.

| Band | Entry | Recovery | Maximum CPU request |
| --- | --- | --- | --- |
| 0 | Missing pair, alert, late tick or SID7 at most 3400 mV | Eight readings above 3450 mV | First non-boost row |
| 1 | SID7 at most 3500 mV | Eight readings above 3550 mV | One third of the highest non-boost frequency |
| 2 | SID7 at most 3600 mV | Eight readings above 3600 mV | Half the highest non-boost frequency |
| 3 | Eight readings above 3600 mV | Drop immediately on a lower reading | Normal thermal controller |

The lowest applicable ceiling wins. Recovery counters run together. A gap
above 300 ms clears streaks but preserves latched trips. These trial settings
follow the [RAM38 voltage trace](EARLY-CDC.md#d94ap-ram-run-38) and the ADC
step of about 50 mV. The 3300 mV stop and both hardware comparators retain
their original behavior. Touch and frame hints cannot override the cap.

`BCL window` summarizes the prior five seconds of worker ticks. The first
report contains one tick. `min_mv` ignores invalid SID7 samples and uses
zero for an empty interval. `invalid` counts missing pairs. `floor` counts
band 0 ticks. The host still uses the original timestamped voltage and trip
rows to decide when to return to EDL.

### Current channel

`bcl_pmic5.ko` reads `base + 0x86` and sign extends the byte at `.text`
`0xb7c..0xba8`. The captured ABL tree has neither `qcom,ibat-use-qg-adc-5a`
nor `qcom,ibat-ccm-hw-support` on either BCL node. Both lack
`nvmem-cell-names`. Probe selects the default factor 10 at `0xcc..0x160`
and `0x1e4`. The normal revision 4 branch at `0xbfc..0xc2c` and
`0xc88..0xc98` computes `signed_byte * 10 * 93753 / 10000` mA with signed
truncation. The packer rejects overrides. `BCL current` samples only the
identified, enabled SID7 bank with a valid voltage and parameter `0x47`.
Zero would reuse a previous sample in Android. The observer treats zero,
`0xff` and transport errors as unknown. Polarity and freshness need live
correlation. No current sample affects a vote or stop decision.

### CPU register check

The captured ABL and stock vendor tree at `0x8b5cac` select
`qcom,cpufreq-epss` and physical domains `0,0,3,3,3,1,1,2`. The stock
`qcom-cpufreq-hw.ko` SHA-256 is
`2e37ac82d0d6669c88a8ec1d95ee229aa5381f6d55507b577b8c802dd3f33f0e`.
Its `.text` and `.rela.text` match HyperOS4. The relocation at `.rodata+0x190`
selects `epss_soc_data` at `+0x350`. `qcom_cpufreq_hw_target_index` loads
field `+0x1c` at `0x1388` and writes the index at `0x1390` to domain offset
`0x320`. The LMH poll at `0x195c..0x1998` selects `+0x20` and masks the low
byte. These agree with the existing EPSS windows. Domain 0 stays read-only.

`out/ios27/ram39/rea/` contains the ELF section and relocation analysis.
REA `inspect-pe-resources` identified the stock `ClockDxe` payload as
`ev_205d6f79e41465b62914396e9882756fe9fa66c6057057771aba8632b667d381`.
The register evidence comes from the Android module and device trees.
