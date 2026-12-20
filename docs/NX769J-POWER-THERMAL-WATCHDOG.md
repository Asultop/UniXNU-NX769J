# NX769J power, charger and thermal audit

This audit targets iOS 27.0.1 build 24A446 and the XNU 12377.121.6 profile. It
separates source and host validation from device observations.

## Implemented behavior

| Area | Current behavior | Evidence |
| --- | --- | --- |
| SPMI | The board DTS enables the SM8650 PMIC arbiter and describes PMK8550, PM8550, PM8550VS, PM8550B, PM8550VE, PMR735D and PM8010 SIDs. | dts/nx769j.dts lines 114-180 |
| SMEM and SMP2P | The ADSP survey validates SMEM, item 429 and the AP endpoint before the GLINK adapter can bind. The SPMI GPIO window remains read-only. | package/battery/adsp/Survey.cpp |
| PMIC GLINK | Battmgr requests capacity, present, status, USB online and the optional battery and USB fields through owner 0x800a. | package/battery/adsp/Battmgr.h |
| Battery percentage | Capacity is received as hundredths of a percent, rounded to whole percent and clamped to 0 through 100. | Battmgr::Supply |
| AC and USB | USB online plus present establishes external power. The publisher sets ExternalConnected, ExternalChargeCapable, IsCharging, adapter details and the PM root domain AC state. | Nx769jBatteryTransport.h and Nx769jBattery.cpp |
| Current sign | NX769J Android captures show positive current while charging. The board adapter preserves the signed Android value. | Nx769jBatteryTransport.h |
| Charger detection | Status 1 reports charging. USB real, adapter and basic types choose the advertised protocol and family. Suspended or absent USB clears the external adapter state. | Battmgr::Sample::charger |
| Thermal policy | EPSS starts limiting above 70 C. The warning band at 85 C suppresses boosts. Repeated high samples step down. Missing groups select minimum frequency. | package/cpu/Tsens.h and package/cpu/ObserverEpss.cpp |
| Early boot watchdog | With nx769j-kick=1, XNU writes the liveness heartbeat. DarwinBoot consumes only a new kernel value and the host collector does not feed the watchdog. | package/usb/Nx769jPanel.c and firmware/early-cdc/Observer.c |
| Gunyah watchdog | The SM8650 SMC contract has a host fixture but remains disarmed. | package/power/README.md |

## R59 thermal and watchdog evidence

The HyperOS4 vendor image contains a mixture of houji and NX769J properties.
Its `/vendor/etc/thermal-engine.conf` has SHA-256
`8a4f6f9c3a1788e3ef39212d1c27654b75b03c6fa49cb2ea6cffa7b54b5b8d1b`.
It samples skin-msm-therm every second. CPU steps start at 45 C with
2 C hysteresis, GPU cooling at 47 C and charging mitigation at 46 C.
The board uses on-die TSENS readings. These cannot substitute for skin
or cell temperature. The reference DTB 2 and overlay 15 specify CPU pause
at 108 or 110 C and GPU cooling at 110 C. These emergency actions do not
define a continuous operating limit.

R59 uses a board-specific 100 ms SoC sampler. It permits one isolated
85 C sample without forcing the minimum row, suppresses boosts until below
83 C and steps down under sustained heat. A single 90 C reading or a full
second at or above 85 C triggers the thermal stop. Stale or incomplete
readings during a warning also stop the device. Supply protection remains
independent. These are experimental limits. The Android skin and charger
policies are separate and have not been ported here.

CPU1 reports the last heartbeat, remaining lease in milliseconds, fault,
maximum current group temperature in tenths of a degree and thermal flags
as hexadecimal values every two seconds. Thermal flag bits 0 through 3
mean thermal stop, supply trip, invalid sample and late sample. Before EDL
it attempts to transmit a WD RESET record for at most 5 ms. USB failure
can still lose this record. The 45 s boot and 15 s running deadlines and
XNU ownership are unchanged. Keep armcpu-diagnostics=1 for the sampler.

## Reference comparison

The 3rds/UniXNU-caihong-breezeczz port provides the strongest patterns for
power-source publication and a real Gunyah watchdog service. Its OnePlus
firmware reports current into the cell as negative, so its sign inversion is
device specific. It does not apply to the NX769J captures.

The 3rds/nx789j-hakios-ios26 port establishes the IOPMPowerSource ABI and
adapter dictionary shape reused here. Its parent transport and firmware differ
from NX769J.

The Ubuntu NX769J tree describes qcom,sm8650-pmic-glink, the PMIC population,
thermal zones and fan controls. It is source evidence, not a tested iOS runtime.

The Android 14 kernel and live captures establish the vendor property IDs,
units and current polarity. They do not prove the XNU BSP handler, SMP2P
transition or status-bar behavior on this build.

## Hardware verification still required

- Capture a fresh 24A446 PMIC GLINK sample with a live generation and confirm
  percentage, voltage, current, temperature and USB type.
- Transition between no cable, SDP, a PD or PPS charger and verify the iOS AC
  and USB state, charging label and current sign.
- Replay isolated, repeated, missing and delayed TSENS readings in the host
  harness. Check 85 C warning, 83 C release and 90 C immediate stop.
- Disconnect the PC console on a kernel-fed image and verify that the device
  keeps running without host watchdog traffic.
- Test the Gunyah watchdog separately only after an explicit hardware reset
  budget. It is not armed by this audit.
