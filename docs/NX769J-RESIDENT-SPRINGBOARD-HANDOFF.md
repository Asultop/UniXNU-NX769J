# NX769J resident SpringBoard handoff

Updated 2026-12-29 Asia/Shanghai. Branch `asultop/nx789j-resident-handoff`
at `f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` with local changes.

## Start here, 2026-12-29

**R379 is installed on A. Data is a physical 16 GiB HFSX.**
Do not boot R347, R345, R291b or any other 3 GiB or RAM-growth kernel.
Do not use the R315 inverse delta. The paired migration is sealed and
the new generation has been mounted. Retain both generations, the
original GPT, B slot, recovery, Android data and all R295 rollback files.

The active image is `r379-tb710` under `D:/Unixnu-build/out`.
The matching physical fallback is `r346-data16`, also preserved by
the complete A backups in `r348-repair/handset/backup`. The
separate R347 shadow ran first. Its name has a higher number because
R346 and R347 were developed together. Only R346 is compatible
with the current physical layout among those two. The 206-patch R379
uses D94AP / 24A446, seven XNU CPUs, a separate CPU1 CDC observer, the
mainline NativeMetal pair, two-stage root unmount and direct scanout.
The [progress index](NX769J-24A446-PROGRESS.md) and
[Data procedure](NX769J-DATA-PROVISION.md) cover the remaining work.
For recovery after a possible mount follow [the preservation procedure](NX769J-HFS-POSTMOUNT.md).
Private paths below are relative to `D:/Unixnu-build/out`.
The private recovery handoff and its evidence manifest are in
`D:/Unixnu-build/handoffs/20261229-r375-replay`.

### R379 NativeMetal V2 and TB710FU

R379 used the same D94AP 24A446 profiles as R378. It backed up R378
and verified both complete A partitions and the unchanged recovery and
GPT samples. It read six 4 KiB pages for the live Data checkpoint.
The preboot HFSX sequence was 1,579,879, write count 38,870,040 and
free count 2,811,969 blocks. This checkpoint is historical after mount.

The 23 private XNU objects occupied a 1,067-entry link with 11 selected
archives, seven runtime modules and 60 resolved addresses. The signed
NativeMetal V2 plugin has 4,505 code pages and SHA-256
`b1f17c987aca603b6d34d148912bbce7807bb7b5d1990b4ed55ac9c5a7ab9c8b`.
The kernel and plugin use Adreno740 9bf91609 and ABI c080c225.
Both entry checks, the packed gzip entry, 19 negative cases and linked
UFS tests passed. The native instruction trace stops at its sample limit.

| R379 artifact | SHA-256 |
| --- | --- |
| candidate/boot.img | `f7fdb338d9fff83a87aa192422a3b4bc4dc50cc1e3c284e6d6060b17f41d4e94` |
| candidate/vendor_boot.img | `dc2110f992a5674771ee5c26e24a9f65743cf0397c16467c8f42e3daa6c3d196` |
| kernel.macho | `372a35bf0c7e2f309f6600d744189be628ab2c2383a087f00d171177ef8dae22` |
| handset-cdc/cdc.raw | `a7fc0059f0720499a6f5154dec0cffcd486777fe7c5fff002dd79ffb75203bfb` |
| handset-cdc/shutdown.raw | `9c0570a3e7203c2c9fa1359e9478bc5a6ade07d7c63d333b38d315426ca9629d` |

Data mounted at 31.553 s. SpringBoard activated at 45.065 s. First
DIRECT confirmation arrived at 65.588 s. The [motion comparison](NX769J-DISPLAY-DIRECT-AUDIT.md#r378-and-r379)
includes sampled RGB and the full contact period. At shutdown the GPU
drained 3,514 jobs and UFS returned 0x1e5b. The CPU1 receipt was
`00000000f52704ff 0000000000091e5b`. CDC disconnected and COM10 returned
on USB 1-2.2. The installer and capture are spent. Do not reuse them.

IRQ returned check 11 with a001 while masked, before clearing the
source. The appointment of an interrupt handler alone delivered no
completions. The SMMU probe rejected its initial context with IDs
4c017e6b / 60000047 / 5111. No compressed buffer was granted or shown.
Keep the independent R378 fallback. Resolve both gates before crediting
either feature. See [the board implementation](NX769J-TB710-GRAPHICS.md).

### R378 motion and timing control

`r378-graphics` is preserved with its private signed pair. R379 also
keeps complete R378 images in its backup directory. R378's preboot
Data journal sequence was 1,579,582. Its 3,523 submitted jobs drained
and physical shutdown returned 0x91e5b. The R378 kernel was
`448c73bd0dade5e2d20b3c2a45422106dd7f0f3113a94a148636f3aead95cfc5`.
Handoff to SpringBoard took 44.805 s and first DIRECT took 65.094 s.
IRQ setup exited at Prime. All 56 sampled pixels checks passed on
linear output. The writer reused an exact successful synchronous wait.
No PM4 interior clear qualified. The timer and IPC analysis retained
the complete timestamped rows and discarded only exact short copies.

### R377 selected graphics and startup

The R377 four-contact test finished with a clean shutdown receipt.
CPU1 returned 0x91e5b with token `00000000f535781d` after 3,538
GPU completions, level 1 restoration and a successful UFS final fence.
COM10 returned on USB 1-2.2. This is a new arrival. The retained
R375 session ended at the R376 boot. All prior installers are spent.
R377 backed up R376 and fully verified both A images. Its preboot
six-page checkpoint was clean with 2,873,143 free blocks, write count
37,715,499 and sequence 1,579,285. The next checkpoint must come from
the live generation. There is no post-R377 free count.

| Artifact under r377-merge | SHA-256 |
| --- | --- |
| candidate/boot.img | `6441c1af67e7002219339d957a2e9f353d5605cfd6240bff24767465fe9012f6` |
| candidate/vendor_boot.img | `84ad66b6213fcba71fe203e6d0c503df6c43f413cc89828cc65fb5393263580e` |
| kernel.macho | `052bfeec0680e87698e22497727e947e34c063a31f1a39a3cb7e32a31772974e` |
| driver-pack.bin | `0ed1cbd6931df0b888b305d244d7352584d47df8ebb3383d3320ba2a52d2081f` |
| logs/source.sha | `07c1e4b304f2437d245acc032e2c5ee81da89d141a6af145b320cb6a9f880813` |
| logs/link.json | `4a013050b704f6402609fd77d6dc0ada773eefca2349b2053e88ea5ae42e7f49` |
| handset/bound.json | `a72f64b41ed88bec448a9f857bfefc387a00734aaa9f6a47482ddb426db12746` |
| handset/install-record.json | `03b5e495ebc924d1514fd74fa1065eca4021ffa9511641be8f141e566cff20c3` |
| handset-cdc/cdc.raw | `efab2e4bf0bd991cd4d1eaafc04ff9e571022ca2f1b057e5874451c47c41e66b` |
| handset-cdc/shutdown.raw | `39cdab775822b32cfdcdff009cdde25f8ba4c2f82e5046e03255991753181e91` |

R377 keeps the R370 signed frontend, CPU ceiling and all 51 GPU and
display object instruction streams. It includes the short BDS wait,
the early battery worker, the revised PMIC offset and the optional
priority inheritance timing pair. Both links used 21 private objects,
1,067 XNU slots and ten archives. The pack resolved 60 addresses for
seven modules. Two QEMU entries, 15 rejection cases, a packaged gzip
entry and the linked UFS boundary checks passed.

The first DIRECT confirmation took 64.863346 s against 67.918865 s
on R370. The largest RTC residual was 338.2 ms. R377 confirmed 93
new enqueues across 1.602130 s of contact. The [motion table](NX769J-DISPLAY-DIRECT-AUDIT.md#r376-and-r377)
retains R370 as the best motion control. All 12 R377 long intervals
already exceeded one period before the next Begin. No continuous
120 fps claim is supported. Work on GPU and the Home render path
precedes further peripheral integration.

### R376 submission trial

The R376 installer required the exact R375 stop checkpoint, full
readback and an unchanged Recovery and GPT sample. The kernel included
the [scoped alias comparison](NX769J-GPU-BO.md#r376-scoped-physical-comparisons),
a frozen-target retry, tagged jobs and IPC timing. The high-volume
message probe exceeded its capacity in all four swipes. Its counters
remain useful. No message timing was recovered. All 86 producer jobs
matched their intervals. The whole-contact count fell to 90. R377
restored the R370 GPU and display code. Keep the optional R376 inputs
and the original signed R357 pair for attribution.

### R375 recovery

**Historical recovery using the R375 record and R370 build.** The restored
images are the original R370 pair listed below. R375 is the recovery
operation. Its backup contains the failed R374 pair. The latest boot
ran R370's original 1,400,000 kHz cap, five NativeMetal patches, 15
Adreno overlays and original BDS. Keep the R346 physical recovery pair.
The current working tree includes later optional diagnostics, power
changes and an optional BDS selection. Rebuilding it can change the image.

The phone returned to COM10 on USB 1-2.2 after a successful native
[journal replay and shutdown](NX769J-HFS-POSTMOUNT.md#r374-and-r375).
The final metadata read started a fresh 9008 programmer session, recorded
in `r375-replay/stop-preserve/instance.json`. No reset followed. Recheck
the physical instance and charge before future work. A live retained
programmer and a new Sahara arrival need different attachment procedures.
All R370–R375 installers, captures and preservation programs are spent.
Do not run them again or restore the saved pending journal.

| Artifact under r375-replay | SHA-256 |
| --- | --- |
| handset/bound.json | `36914e9c1cc869152f5c37b334ced13ab465983e7f03a9fd8f38dada792663be` |
| handset/install-record.json | `5b9e5662bd8becfb80da703413cf5a4bc3c17feebc5f77bb3a016785585f80dd` |
| handset-cdc/cdc.raw | `9824e4473e56e45f0a7130f4862e26cb37c1dd8bb7db7fd7e5ccbc607ae09a7a` |
| handset-cdc/shutdown.raw | `e078b082e5742b4d9a99e4696225ddd4edbebbc40f35e2e3322e89b16e7af842` |
| logs/audit.json | `32d5099f2836ac1b5ab81f2b1b98381ab0960914b8bf8e14eaec2c4194a1b6f0` |
| stop-preserve/checkpoint.bin | `6e858cbc6a95dd51cdeaf0e11978c769baa31615266042a6b2262251151f394d` |

SpringBoard activated at 47.748150 s. The first positive PRESENT was at
53.791478 s. DPU slots 0, 1 and 2 were confirmed at 68.229420, 68.477858
and 68.492738 s. The clock was visible in the lock-screen previews.
All three pixel samples matched. No gestures were sent during recovery.
There are no paired motion timings in this capture. Use the separate
R370 measurement below for the original desktop control.

After the host reboot the installed PMIC offset failed its two-second
UTC check. The largest R375 raw residual was 4,222.795 ms. The R374
and R375 samples independently gave the same revised whole-second offset,
with a 222.795 ms maximum residual when predicting the later four samples
from the earlier three. See `logs/rtc-assessment.json`. The proposed
`logs/rtc-refreshed.json` starts with SHA-256 `26b027f49c42`. It is
not installed. The host reboot prevents a continuous monotonic comparison
back to R372. No full power-loss retention test was performed.

### R374 startup fault

`r374-start` used R370-equivalent GPU instructions, the earlier local
battery publication, a [single-menu BDS option](NX769J-BOOT-PIPELINE.md#r374-first-stages)
and an EPSS cap of 1,401,600 kHz. Both A720 domains selected 1,401,600
kHz. The X4 stayed at 1,363,200 kHz. The signed pair and 16 GiB layout
were unchanged. The phone reached positive PRESENT but failed before
the first DIRECT confirmation. No motion score exists for R374.

At 64.088079 s CPU3 reported interrupts masked for 15,413 ticks, or
802.760 µs. The eight return addresses place the outer interrupt restore
in `turnstile_update_inheritor_priority_chain` during a blocked Mach send.
The queue was full. The port lock had been released and `thread_block`
had yet to run. Several code paths share this return site. The capture
cannot name a lock owner or assign the stall to the timing changes.
Preserve the 12,000-tick threshold, inheritance protocol and ticket order.
The R363 clutch incident had a different stack. The optional
[priority inheritance timing build](NX769J-PSET-HANDOFF.md#r374-ipc-priority-inheritance)
is a host diagnostic.

### R371 to R373

R371 tested tagged imported-writer scheduling. R372 used the signed
[NativeMetal experiment](NATIVEMETAL-IOS27.md#r372-frontend-comparison),
restored the R370 writer policy and allowed a bounded retry after a busy
query. The [motion comparison](NX769J-DISPLAY-DIRECT-AUDIT.md#r371-and-r372)
favored R370. R373 restored it with complete readback. No boot occurred
between that restoration and the R374 update. The R373 and R374 six-page
checkpoints were identical. R375 subsequently returned to R370 again.

### R370 clean

The original physical control is `r370-clean`. Its backup contains the
R369 images. The installer verified the retained R369 USB identity
and the independent clean checkpoint before backing up A. Its second
six-page read matched the saved bytes exactly. The GPT sample and
Recovery were unchanged. Full readback matched both new A images.
There was no host Data write or journal replay. Keep the original
R346 physical fallback. This update and every previous installer are
spent. Use the latest shutdown above. Any future update needs its own candidate, a matching live
USB session and a fresh 24 KiB checkpoint.

| R370 artifact | SHA-256 |
| --- | --- |
| candidate/boot.img | `6bb5aa7ed51d81f522e510e35b457e0a52ca13906bfc355954886aeeed4b3cab` |
| candidate/vendor_boot.img | `fd4b01e9440fbaa8eca7d09304cc9752162e5f61177cf0fe4cdf2d0e23ddf4b0` |
| kernel.macho | `8dcf9e183b82a0ae37a17f031f2f9957628c43a5131b895a5d4d5ab01dd88f3c` |
| driver-pack.bin | `e7b6ffae59d94349771e017173f341e0e4df11a9dbd5f2d18cc2722c1256fb9d` |
| loader.efi | `e83b21cd2317bd517f66ab875338966de997fb9f48dab9d35d5b75fa527fa70d` |
| logs/source.sha | `7bb290d7b7622856f03ef571d2c1c6cac1188f3cba43556d9566714eddfa4736` |
| logs/link.json | `2f792c615d5e03dd27d17acb274d3baad3869964b9000fcf9dffecf27ade041c` |
| handset/install-record.json | `e860ae5b626734fa758375b7def988f93f9776316d39d3a2a468de73751bf98d` |
| handset-cdc/cdc.raw | `1cfdf96ebc652c1d3bb9cf2c6aad9af29a96031ac59714d83d071df5274bfe8d` |
| handset-cdc/shutdown.raw | `1553947db906e20afa30514cf7363634212d4c989a4404f68b854d104ad3a77f` |
| handset-cdc/record.json | `02afb766a4195d7bbe8b8b3f29015794b163ca052af52f31a8cf0eca7bba469f` |

The 348-input ledger and 15 applied overlays bind the 39-object GPU
archive `006e6255187e`. The changed objects are NativeAdrenoCpu and
NativeAdrenoPublish plus the new Nx769jGpuRunnable unit. All 20
private XNU objects had the same instructions and relocations as R369.
Both QEMU entry checks, the merged gzip BootShim test, 15 invalid
packaging cases and the simulated SCSI final-fence check passed.

R370 retained the R369 1,400,000 kHz cap, UFS and APFS archives,
clock reference and R357 signed plugin. See the [cache and callback
measurements](NX769J-DISPLAY-DIRECT-AUDIT.md#r370-cache-and-callback-results).
The [boot timings](NX769J-BOOT-PIPELINE.md) include positive PRESENT.
The large lock clock and 28 matching Calendar previews were visible.
The native stop restored level 1, parked all 3,639 GPU jobs, returned
UFS 0x1e5b and confirmed token `00000000f8b0ac99` with 0x91e5b.
The host received REQUESTED and a new COM10 at USB 1-2.2. All 70,565
shutdown bytes are covered by host read timings including 35 idle reads.

### R369 edges

R369 returned to 9008 without a verified shutdown receipt. The
[post-stop checkpoint](NX769J-HFS-POSTMOUNT.md#r369-missing-shutdown-tail)
was clean. R370 used the same retained programmer session. That
session is now closed. Keep the historical failed receipt unchanged.

| R369 artifact | SHA-256 |
| --- | --- |
| candidate/boot.img | `c995a1425aa0f5cb321a2dabe23f3e39bde3b23e2c97eb1a397aa2e52af5034a` |
| candidate/vendor_boot.img | `dfb72316f1dfb9a27d6920b4a9dcffeb148a19305b1f389718268702bf1871ee` |
| kernel.macho | `0afb33d188c75bc4678d4e463e95c1eb2b4c02d932c275bf5f6edd3c5a022eab` |
| driver-pack.bin | `b4fac0e42e74afea09982373e10c2e2e014ba3fb5aef742f010ff95a4dde8a2e` |
| logs/source.sha | `8621ac2a2c8eb1e9ec7f8fd5f682b71e4f7d11c48722e611e723dedaadf1fabd` |
| logs/link.json | `e9ff9ec2b65aee894402744d3d6d387072a08498eb5d58795652496817b4dc6b` |
| handset/install-record.json | `a6f0dc24e4634e19f18bbf483936602b5c56456c34a37a08c3706ae5d9616b5c` |
| handset-cdc/cdc.raw | `d3f261b463efb951c4ab9fd7f40ad2cccda1652cd1d5c372077190cc04aa1b05` |
| handset-cdc/shutdown.raw | `bf6b9433ca5255cf2210248f7cf92fe842c798f1d47811d6ad1464dfb8e08232` |
| handset-cdc/record.json | `7b90c7c17fe9a1616c00df62486e167a42198af7273ecf58c5f37331a4a1c0e4` |

The [GPU walk](NX769J-GPU-BO.md#r369-gpu-page-table-lookups) and
the matched callback statistics changed two of the 58 compared objects.
Both A-slot images passed full readback. The GPT sample and Recovery
matched before and after. All seven module entries, 60 kernel addresses,
two entry tests and 15 negative package cases passed. The shifted
75,507,608-byte XNUP reached BootShim with an intact Android suffix.

The handset reached XNU at 31.701 s, Data at 34.580 s, SpringBoard at
48.073 s, first GOP copy at 52.011 s and positive PRESENT at 53.802 s.
The large clock was visible. The icon and widget both showed Monday 28
in 29 samples at the assumed UTC−08:00 offset. Six raw clock readings
were within 509.508 ms of UTC. The [motion study](NX769J-DISPLAY-DIRECT-AUDIT.md#first-movement-and-callback-timing)
separates desktop progress from the 120 Hz panel mode. No ADSP launch,
live fuel gauge or additional radio service was enabled.

### R368 table

The GPU-only candidate was `r368-table`. The mixed storage candidate
`r368-pairs` stayed offline. The paired backup in `r369-edges/handset`
preserves R368. The [single-table comparison](NX769J-GPU-BO.md#r368-single-table-decision)
favored keeping R367 for desktop motion. R368 finished 3,510 GPU jobs
and reported physical stop 0x91e5b. Its original RTC offset failed at
2,049.409 ms. The replacement offset selected from R367 matched the
independent R368 observations within 955.531 ms.

| R368 artifact | SHA-256 |
| --- | --- |
| candidate/boot.img | `82e0f89ccc3350efcd60b29add7e28a855abd774f73180e801d5918e0a12feb9` |
| candidate/vendor_boot.img | `3a2cfd87a48c1799c17df6ce1c12171e01dec24b1a74fd121c472bc85db01e39` |
| kernel.macho | `f63ceccf4b1762751b7da482e2ae507545530289e1f8ec636021c8d01381aa34` |
| driver-pack.bin | `8aa76df59e00ee2e67b5a70ac1354d44260c50b65dae6b631f8263db74b2f975` |
| logs/source.sha | `e8b2fbcb49dc4b1be92da27c94bc070f0410969258fb34592e619a6bfc0b3e7e` |
| logs/link.json | `51dfd0c7499db8290c74fcfc12dd40e060563a157cb52c2141476831d1896585` |
| handset/install-record.json | `55e43906964e25cf3991864ce94a79cd5462d29fcb73b31325cf933e8514206b` |
| handset-cdc/cdc.raw | `d5d6c9c97f355130e2985a0fb96d62ab3b5847b076b61ffb88e9f7a653e2d3d7` |
| handset-cdc/shutdown.raw | `f54e87bc17fb3af775204889ae0055ed7f95480ae76ac76dfcc99fed07bf898f` |
| handset-cdc/record.json | `6d6c714c4da9b4f480c03c14242569c71e0dd5182a32c1fdc914f953fb3d5643` |

### R367 fork

R367 booted, mounted Data and returned to COM10 with all 3,508 GPU
jobs drained, UFS 0x1e5b and a matching CPU1 receipt. Its complete
A backup is in `r368-table/handset/backup`. The physical checkpoint
before R368 had 3,084,155 free blocks and write count 33,955,958.
R367 reached SpringBoard at 47.663 s and positive PRESENT at 53.802 s.
It confirmed 65.000 fps in the four matched Home swipes.

The baseline `r367-fork` includes the changes in the
intermediate `r366-spans` build. UniXNU advanced to `44ed3bf2` by
fast-forward. The two new commits left the 23 submodules, iOS patches,
catalog and PAC tool unchanged. The signed R357 pair still identifies
`fed8ee0a`. The separate core and plugin identities are checked in the
link record. The new build uses 14 Adreno740 overlays, 20 private XNU
objects, 1,067 link inputs, ten archives and the existing seven-module
pack. The 206 ordered XNU patches and the 16 GiB layout are unchanged.

| R367 artifact | SHA-256 |
| --- | --- |
| candidate/boot.img | `dfccc49a3b1ce598936f7ff7da365c7018fd79841c9e6c7aac2a5f14e8d1bd68` |
| candidate/vendor_boot.img | `b3f1eb4124fff2208ad1d869738c86502b84a7bb87853a51e4bc820c2bf3f57b` |
| kernel.macho | `8d174938642c450b39e9ce8ca99cff6d230219c94874a35ed98944da2be8feaa` |
| driver-pack.bin | `3235993b7db31a6200605b4e92b9254a08662bf6e8d50ec507956a870ddb000c` |
| loader.efi | `7f07ec98258aa62aaa0d53a71cfc5c82467245d5c2cedb6eacba7e3b7607168c` |
| logs/source.sha | `2175812eff6a9d5b4148c31ba9e6369fbb5a12f334c5458e05a79083f92ccd7e` |
| logs/link.json | `cb8c6bcde2fb483f70c046f3e5760ca349268c6fdebb5278a92869a7766827c7` |

The candidate passed the CPU handoff and native entry checks. The
native trace reached 64 samples before its configured timeout. The
assembled gzip carrier also reached BootShim in the separate entry
fixture with a 524,288-byte shift. The 75,491,224-byte XNUP and
8,815,839-byte Android suffix passed the boundary and CRC checks.
The 15 invalid packages were refused. The simulated SCSI run retained
the full 4,194,304-block range, eight refusals, FUA and final fencing.
These checks establish no panel, battery, I/O latency or boot result.

* [Boot and storage](NX769J-BOOT-PIPELINE.md#r367-compressed-cache-reads)
  cover the entry loop and LZBITMAP change. Only the APFS archive changed
  in the storage path. Keep `libShengUfs.a` at `c884c6858902`.
* [GPU allocation](NX769J-GPU-BO.md#r366-and-r367-prepared-spans)
  moves a checked walk outside the global lock. The R367 startup code
  rejects missing, stale and faulted GX acknowledgements. Review
  [GCPU and M2](NX769J-DISPLAY-DIRECT-AUDIT.md#r367-producer-timing)
  in the closed R367 and R368 captures.
* [UART14](NX769J-WIFI.md#r367-shared-clock-lifetime) is present once.
  The full Bluetooth link was a separate host experiment. The
  [cold PMIC client](../package/battery/adsp/BatteryReadiness.md#pas-and-the-first-peer-sample)
  also runs separately. Neither client starts in this image.

The later tests used new USB generations, independent clean checkpoints,
full A-pair backups and complete boot image readbacks. Do not reapply
growth or the one-time R348 cache change.

### R365 ranges

Use the private handoff `D:/Unixnu-build/handoffs/20261228-r365-ranges`.
The board checkout contains local changes. UniXNU is at `fed8ee0a`,
with Adreno740 `9bf91609`, GopFramebuffer `526b52c1`, NativeMetal
`6e484f52`, ShengUfs `31f953f4` and XNU `ac9718fb`. The active kernel
uses 20 private objects in 1,067 file-list entries, ten archives, 13
Adreno overlays and the R357 signed plugin. The GPU kit is a private
copy of `caa70b01` with a board patch. The final source ledger also
includes the observer ABI header in the loader receipt.

| R365 artifact | SHA-256 |
| --- | --- |
| candidate/boot.img | `de3a22d61cbe6fd744b21f709317691d4cfa1f77822cac4c5d1179e2cd5f7b68` |
| candidate/vendor_boot.img | `4c6d371ecb56f838e4242a11fcf42a09def150fcfc626b44f9468b0075c7dfdb` |
| kernel.macho | `57ca822b0cb0b98268ebb4c2871f2e34662e851a276b0eccf24250a45464d329` |
| driver-pack.bin | `98fffb03026732b37ab0d21aebbaea662551dde4048a1cf092c59998bf4a928a` |
| logs/source.sha | `b792d2b62db56849d32ff01634dda73857911d82a5c73ba0b930e0492349c49b` |
| logs/link.json | `dfcb6575de3b3b51cd21923ba40e443727f1bb0637c41995b85a8f90b1717046` |
| handset/install-record.json | `a56438918d726c60678ada6484412acad429770c5c42cc4cd4866ccad08a6ed4` |
| handset-cdc/cdc.raw | `7daec3509396e202780c19b0a059a3b975d9dfabd49b566486f6c5d297031dd9` |
| handset-cdc/shutdown.raw | `6ab3b5297d17d52a74959e725e2a96a62e0416b1984f58858bf8c9f217014c4b` |
| handset-cdc/record.json | `b3c319b3df848bbfc71ab6697ec4e84d0075be3ea9d916df514da40ec0990698` |

The installer verified the primary GPT sample, Recovery and both complete
A images, retained R364 as a pair and issued no Data writes. The clean
24 KiB checkpoint matched the R365 native mount with 3,149,427 free
4 KiB blocks. The [wrapped R363 journal](NX769J-HFS-POSTMOUNT.md) was
already replayed. Never reuse its saved preimages for a later mount.

R365 activated SpringBoard at 47.909190 s. The first GOP copy was at
51.783091 s. Four matched contacts produced [63.815 fps](NX769J-DISPLAY-DIRECT-AUDIT.md#r362-to-r365)
at 120 Hz. The 82 MiB GPU page-table interval decreased to 7,919 µs.
The largest sampled clutch section took 1,373 ticks. All 3,450 submitted
GPU fences completed. UFS returned 0x1e5b and CPU1 acknowledged 0x91e5b
with token `00000000f89eee2b`. COM10 returned on 1-2.2. Capture data
is private. Use a fresh checkpoint only before another necessary update.

The large clock and calendar were visible. The first PMIC-based clock
was 2026-12-27 22:43:55 UTC. The preview showed Sunday, December 27 at
2:44, consistent with UTC−08:00. At UTC+08:00 the host had already
reached December 28. The configured zone and rollover were not tested.
Physical power loss remains untested. Battery capacity is still
estimated. The charger state was
disabled in 35 of 36 polls. AOSS preparation is local. No ADSP submission,
Battmgr channel, radio attachment, camera or audio stream was observed.

### R362 to R364

R362 confirmed selector 72 rejection for event 9, the DCP reset request.
It traced an 82 MiB BoFree during both right swipes. R363 reached the
physical mount, then stopped before any scripted gesture on a CPU0
[clutch timeout](NX769J-PSET-HANDOFF.md#r363-clutch-maintenance).
Its `logs/incident.sha` replaces the normal closed-run seal. The UFS layout
remained unchanged. The recovery installer used a single preserved
attachment and updated the two A images only. R364 replayed 17 committed
transactions and booted SpringBoard. It completed 3,731 GPU fences,
synchronized UFS and returned to the original port. R365 confirmed the
next clean header. Keep all incident files, the R346 fallback and both
original storage generations intact.

### R361 scratch

The installed A pair has full 96 MiB readbacks. The installer backed up
R360 and wrote only vendor_boot_a and boot_a. The primary GPT sample
and Recovery matched. The clean 24 KiB preboot sample reported 3,245,443
free 4 KiB blocks, matching the new mount. R346 remains the designated
physical fallback. The R361 handoff is in
`D:/Unixnu-build/handoffs/20261228-r361-scratch`.

| R361 artifact | SHA-256 |
| --- | --- |
| candidate/boot.img | `3ab28fd1579f5fd3e14f13a03dda12c71fcc91d8c64ea09cb73a33bd0c079c9a` |
| candidate/vendor_boot.img | `8e5d22eb4873c59dad4d699203a99e437f6e1450727a3f409d6e25cb15d33fcd` |
| kernel.macho | `433ce6bcd206b1abf897ef8cee8ad5ef901bc8715cf576535ad8006b551c3d16` |
| driver-pack.bin | `1bc185945198699ae80516dd1a871857d4556e1e44dc17dbc21c99cf546ce28f` |
| logs/source.sha | `d5c020faab253642a7015071045a8999cce8c5e67452d32fdfe186862b689ba7` |
| logs/link.json | `e03f721155bb3165a3be9f616aebe2f14b60e3cee1850c074b259d77a91fb6c8` |
| handset/install-record.json | `3ab99801ddbe1af86b733804015bbb5fa7c3e98e8a023ce3fa95f923517f2eda` |
| handset-cdc/cdc.raw | `3472a91f7c36df13061ed2b681a4c787e130c695d687687034803839a49a402d` |
| handset-cdc/shutdown.raw | `2481b760776b9c8fd9f3ca5ca48d25dd184bfedb28c5eb81a2827743dc0c7fa7` |

R361 links 1,067 XNU entries with 19 private objects and ten archives.
The 328-entry source snapshot selects 11 Adreno overlays, the R357
signed plugin and the R361 verified read workspace. See the [boot
comparison](NX769J-BOOT-PIPELINE.md) and [GPU timing](NX769J-DISPLAY-DIRECT-AUDIT.md#r361-lock-wait).
The first GOP copy was at 51.488180 s. Four Home gestures matched R358.
The display observed 58.994 fps and at least 1,674 direct confirmations.
CPU1 returned 0x91e5b after a 3,460-fence drain and a full UFS STOP
record. COM10 returned on the same physical port. The R362 preboot
checkpoint was clean.

### R360 poster failure

The initial SpringBoard PID 30 aborted at 70.971820 s. PID 303 started
at 71.307696 s. The collector suppressed all gestures. The 16 frames
in `r360-packet/logs/springboard-funcs.json` use the original D94AP
image and slide 0x17b0c000. The return site at 0x1b3b50e14 releases
the snapshot assertion in PosterUIFoundation. RunningBoardServices
reached its deallocation assertion at 0x18c332324 with state 1.
The code can return an error future before the cleanup callback. The
first destination existed. Its later validity and the in-process
temporary directory result remain unknown. Neither the process error
nor its absence on R361 identifies the failing operation.

R361 enables `NX769J_POSTER_IO=1` with the pinned syscall and exit units.
On the first SpringBoard abort, `POSTIO` reports at most 12 prior
filesystem operations for that same process generation and thread, newest
first. No paths, user pointers or register contents are retained. Empty
results cannot exclude a failure on a different thread. Do not change
storage permissions, clear poster data or suppress the assertion.

The offline `poster-r366-study` checked the same 24A446 binaries. The
two-argument snapshot wrapper sets x4 to zero, excluding candidate reuse.
The sandbox destination passed its first reachability check. During
the second check a signalled object can fail with a framework error.
The filesystem branch can call faccessat (466) and falls back to
lstat64 (340) on EINVAL. These two results are distinct from a
framework error code of 2. The scene and the actual second decision
remain unknown. R360 and R365 both had 23 successful PosterBoard mkdirat
operations and one ENOENT. Counts of 22 and 23 EEXIST results do not
single out the failing SpringBoard call.

### R359 rate

The table verifier took 57.865 ms and both manifests took 107.717 ms.
R359 captured 59 qualified CP0 jobs near 834 MHz. Three fully matched
swipes moved from 61/133 to 61/132 panel periods against R358. A
missing point on 359010, one damaged timed COST row and a missing QBG
timestamp remain in the source evidence. The normal R360 formatter
then grouped the timestamp and body under the existing BSD log lock.
Use `NX769J_CDC_LOG_PACKET=1` on the selected 24A446 Resident profile.
The original pulse, unbuffered console and terminal paths are unchanged.

### R358 queue and release

Use the closed `r358-queue` session. The R358 installation verified
both 96 MiB images against full readback. Original R357 images remain
in `handset/backup`. Recovery and the primary GPT sample were unchanged.
Data had 3,372,399 free 4 KiB blocks both at the 24 KiB checkpoint
and after native mount. The installer issued no Data writes.

| R358 artifact | SHA-256 |
| --- | --- |
| boot.img | `34ca4bc972b91fe346921e5628b57d3a38a082acee3c138aa4dbf624a1d32192` |
| vendor_boot.img | `24d777bd632ce5e6249166d4f1a2a628dafa7fee40680f503a626b3511e109fc` |
| kernel.macho | `314c90f973e3de4b41ebc79d3178d3ac1897b8a39689d3d47f0b2b24a275a949` |
| driver-pack.bin | `d6384d9d366925f3c46b1633b90812c9ffb1fb4970feda662bb52ea2f8dad278` |
| logs/source.sha | `514b75f1905be5bb8d4df05734cd0a9ad40e8a6ee26669b4a0204aa3de3c86f1` |
| logs/link.json | `0c003fda27b5f2303138e199fea4328e95810a77ed7949c010e0e32e42528826` |
| handset/install-record.json | `cf38af971a3b91155cbe2b24e81051c38f7f4f8a48cec27484fb188c67c6783b` |
| handset-cdc/cdc.raw | `505f2d0dcd6824f2efb63684cd99e24949718b69719c02b46bdad2421308e22e` |
| handset-cdc/shutdown.raw | `62fbaf2e62a6132c3db0013619decaafc8a19333ebb6ded9f818379de3ce0f96` |

The kernel included the nine Adreno overlays and R357 plugin. It used
18 private objects in 1,067 link entries. The extra object balances one
[deferred reclaim reference](NX769J-SERVICE-MEMORY.md). Two later
validator edits retain the same compile commands. Preserve the original
source snapshot with `logs/reclaim-validator.sha`.

[Root table loading](NX769J-BOOT-PIPELINE.md) paired 483 requests and
kept three single commands. Both SHA-384 checks used the accelerator
on logical CPU0. They took 916.762 ms together. Data reached stage 4
at 35.644792 s, SpringBoard activated at 50.193585 s, first GOP copy
was 54.048345 s and the positive PRESENT counter appeared at 63.986392 s.
[Q6](NX769J-ADSP-RESIDENT.md#q6-session-lifetime-after-r357) closed cleanly
with both acknowledgements, zero pending words and no DSP submission.

The [display audit](NX769J-DISPLAY-DIRECT-AUDIT.md#r358-closed-attachment)
verified 56 sampled frames and 559 timing pairs. The four swipes reached
58.324 fps at 120 Hz. The peak was 54.4 C. CPU1 acknowledged `0x91e5b`
and COM10 returned on 1-2.2. No complete trailing GPU or UFS count row
survived. Keep both original and revised display reports. The shutdown
acknowledgement and fresh volume checkpoint are distinct evidence.

### R357 physical checkpoint

The 24A446 kernel uses UniXNU `fed8ee0a`, Adreno740 `9bf91609` with
eight board patches, GopFramebuffer `526b52c1` and the newly signed
[NativeMetal build](NATIVEMETAL-IOS27.md#r357-coreanimation-observation)
at `6e484f52`. The GPU ABI is unchanged. The A update preserved R356,
the original recovery image and the sampled primary GPT. The 24 KiB
Data checkpoint and the mounted volume agreed on 3,401,846 free blocks.
The R358 update used this pair's verified readback and shutdown,
a fresh same-path arrival and a new volume checkpoint.

| R357 artifact | SHA-256 |
| --- | --- |
| boot.img | `bd3f1ea6617712b98f17b28901e3322c00603556d4ec434adc4be3d66316ad48` |
| vendor_boot.img | `e9db52d3752934d9a9e7947aa69a78316573ccbf8c9c2104e4902f4f4b2f6d32` |
| kernel.macho | `ed61e055d4a29bf9bff7dc380a6dab212475520cbcbe3891833b375b4570dc49` |
| driver-pack.bin | `5f6875c17d20be719723f4bff735c866c6d63d5a93eaafea0c615fb1dec8998b` |
| logs/source.sha | `41b77911ec60d480f7bf7f5c96a1cf34c97553e3853e7f51e9997e9fa6e29f61` |
| logs/link.json | `98e5c9bbf3f05e9febf8375cbd548056e3845102ac6e4ab640e4fa303b685889` |
| handset/install-record.json | `93d76b645d02e514085c9731817494b7e01dd4e347f050a8faf07ae7c8dae239` |
| handset-cdc/cdc.raw | `28d0b2c09703da523b4a140aa5244061b1b2fb09120e6e12b1b81f3428968dd4` |
| handset-cdc/shutdown.raw | `30313a5c23243858ab597d57978ef6d76c91c4e3985d666c1c57eacf607f5313` |

One vendor boot backup read was interrupted before either write. Its
prefix and passive tail have a 128 KiB gap. The tail ended with a
read completion ACK. The same USB generation then supplied a new full
96 MiB read in `02b-backup-vendor_boot_a`. Use the hash-checked image in
`handset/backup`. Never concatenate the interrupted fragments. Both
new boot images passed full readback. There were no host Data writes.

R357 completed [both manifest checks](NX769J-BOOT-PIPELINE.md) in
107.708 ms, reached Data at 34.790431 s, activated SpringBoard at
49.227627 s, copied the first GOP frame at 53.101886 s and issued a
positive PRESENT report at 54.045546 s. The [display comparison](NX769J-DISPLAY-DIRECT-AUDIT.md#r356-and-r357-motion)
covers the four 52-point swipes and 55 pixel checks. The panel measured
120 Hz and confirmed motion averaged 61.754 fps. All 28 Home previews
from MINI 7 through 34 matched the weekday, date and two label regions.
The first new swap began 70.538 ms after the first contact. There were
eight movement points before it began. Source rotation alone cannot
authorize early retirement.

The peak was 53.2 C. All 3,449 issued GPU jobs completed, the final
storage sync succeeded and the observer reported `0x91e5b` before COM10
returned on 1-2.2. The active display and power vote paths remain
independent of the deferred radios, remote battery, audio and cameras.
Read `logs/{startup,depth,overlap,direct-audit,gpu-window,battery,spotlight}.json`
before planning another capture.

### R356 physical comparison

R356 used boot `3b9c93101a49`, vendor boot `5819b2c44cda` and kernel
`25275a2477ca`. The install retained R355. Its clean physical volume
mounted with 3,433,674 free blocks and the aligned copy path active.
The shifted entry now checks and moves 37,089,152 bytes in one pass.
Entry work fell to 3.249779 s. SystemOS to the HFSX request took
1.155907 s. Motion reached 54.171 fps. Three partial COST records
outside the contacts limited the combined display audit. Keep
`r356-private/logs/contact-only.json` separate from the full result.
The shutdown retired 3,271 jobs and returned `0x91e5b`.

### R355 merged mainline and restart

The local UniXNU checkout advanced from `0ae58170` to
`fed8ee0afac76b60b02ef549c244bc39ec4dc63c`. Preserve the local Linux
build changes and the original snapshot under
`~/unixnu-out/upstream-fed8ee0a/premerge`. The 23 gitlinks matched the
new checkout. The resolved sources, archive receipts and linked imports
identify the build. A component catalog entry alone cannot identify it.

| Input | Revision or digest |
| --- | --- |
| XNU / SM8650 / ShengUfs | `ac9718fb` / `c99896dd` / `31f953f4` |
| ArmCpu / ArmDTPlatform / AppleKeyStoreState | `3c8744fc` / `8491e986` / `2051df32` |
| Adreno740 / GopFramebuffer / NativeMetal | `9bf91609` / `526b52c1` / `6e484f52` |
| GPU ABI | `c080c225f3b4de38016eac8742573af1e257bedc7428e8d9fcd0f8e6cb963899` |
| gpuaddon | `4af3160e87d5079986c34f6a9836dd30680c9cd648606f980cf854a84a7addb0` |
| trustcache | `0c19494d8facc0d05c9593de745b51c2d77d5ab7d22a691c93e9ef2b3615d513` |
| boot.img | `eb5138ac33715b5c3d0e692838808735a241c1708efbd1c29dce3f0892153be6` |
| vendor_boot.img | `40ccb86d42ee8548f284371d9835fbdb97bef6c465a7b9b0414f336a0786a4aa` |
| kernel.macho | `d055a9dfeb54ff95a18beb3419ae648ccfe647441da976ffe0f06844af11603c` |
| driver-pack.bin | `07a01344e249cb557c65751aea61780038a4e7b3faaf7ab4546cf18d36de698f` |
| install binding | `109f52ec6e2eb01ef8e69781682395857f7c9507562fe152fbe70a5635432013` |

The new tree built 1,067 XNU objects and selected 17 private objects.
The four ordered series have 100, 2, 5 and 99 patches. The shared
rootvnode change supplies the reference formerly taken twice. The
[arm64e plugin and probe](NATIVEMETAL-IOS27.md#signed-host-result)
were rebuilt and signed. The loader used the new UniXNUPkg headers.
The boot template, power-on menu and Android entry remain separate
inputs. Both QEMU entries ran, the native trace reached all 64 samples
before timeout and 15 mismatched configurations were rejected.

The install preserved R354 under `r355-main/handset/backup` and verified
both entire A images, unchanged GPT and recovery. The second session
booted the same pair without programming. The R356 update paired
`r355-main/handset/install-record.json` with the shutdown under
`r355-cadence/handset-cdc` and a fresh arrival check. Never reuse an
earlier USB generation or the R348 cache rebuild. Both boots reported
a successful [storage stop](NX769J-ORDERLY-EDL.md) on USB 1-2.2.

| Capture | SHA-256 | Peak | Initial free blocks |
| --- | --- | ---: | ---: |
| `r355-main` | `e918101daa93c9201ec9a7b234d57d613dc74ef2abf098b8a25e76f58a75dbc6` | 56.3 C | 3,490,867 |
| `r355-cadence` | `e57ec80581cb12a92046da8646153003ca977a3f67dc9fd01476d303edc665c3` | 57.5 C | 3,460,350 |

Use the restart for the [motion comparison](NX769J-DISPLAY-DIRECT-AUDIT.md).
Its four matching contacts measured 52.000 fps against R352 at 58.324.
The full audit remains partial due to a split SCAN line before motion.
The lock clock advanced on both boots. The restart retained the current
[calendar masks and labels](NX769J-WIDGET-LSFS.md#r355-mainline-previews).
[biomed](NX769J-BIOMED.md) still crossed its soft limit. The [boot
measurements](NX769J-BOOT-PIPELINE.md) include signing work and menu time.

### R354 native recovery and local assertion delivery

R354 retains the eight R353 device archives and the R352 clock pair.
It adds `thread_act.o` to the private set of 19 XNU objects. Select
`NX769J_AST_LOCAL=1` with the existing 24A446 Resident settings.
[Local assertion publication](NX769J-PSET-HANDOFF.md#r353-and-r354-assertion-delivery)
keeps the 625 µs timeout. The paired install backed up the complete R353
images, wrote vendor_boot_a and boot_a, read both back and verified GPT
and recovery. Do not reuse the R353 incident session. The preceding
ordinary R352 pair is in `r353-stream/handset/backup`.

| R354 artifact | SHA-256 |
| --- | --- |
| boot.img | `7ce016e0422b80a4ae10c450330302309fd552aacdd668b1212fa54f83e48fe5` |
| vendor_boot.img | `c0bb5a1298a5434a79409f2d61ddfc1c4b281818c2e5d38afc40847d359bd644` |
| kernel.macho | `16ae03b41d32d5c33e7ae0541dfe501ee966459130db6d9548be7854ba445da6` |
| driver-pack.bin | `76eac2d81b8c32c56ae19ba9a4ee9095b10e6299228689e1c510385d9984f754` |
| logs/source.sha | `9fe741e001b0938ce554bd91fca9ddd08eb433bac7f72b5e0649949a12c995f5` |
| logs/ufs-linked.json | `f1741946ae4e215929debd0a906dc96baaa2137df65472fe49e0606896d38ee5` |
| logs/ast-linked.json | `58a61293e1c4cc211c430cd5cbe0d2bb93b7e0fc11731bcc32a00d57c675aa90` |

The kernel passed both QEMU entries, 64 native address samples before
the timed trace ended, 14 configuration rejections, and the linked
storage, BO and AST replays. The [pending journal](NX769J-HFS-POSTMOUNT.md)
contained 17 committed transactions and 151 checked entries. The fixed
checkpoint, log and all affected pages took 8,732,672 bytes in LUN0
Data reads. The host did not replay or overwrite any part of that volume.
Native HFSX reported replay from 7,024,640 to 8,134,656 at 34.847197 s
and completion at 34.865962 s. It removed 40 orphaned or unlinked files
and 119 directories before mount. The mounted volume reported 3,529,125
free blocks and reached stage 4 at 35.236489 s. Preserve the incident
capture and all original migration records.

### R353 startup and cache maintenance

R353 reuses the R352 physical transport, HFS, driver framework, two
display archives and CDC. It rebuilds the pinned APFS archive, all
37 GPU objects, 18 private XNU objects and the keys. The [signature
scan](NX769J-BOOT-PIPELINE.md) can read an eligible full 1 MiB chunk
into private kernel scratch. GPU maintenance uses the [range loop](NX769J-DISPLAY-DIRECT-AUDIT.md)
and [VM attribute check](NX769J-GPU-BO.md). Both warm and hot
release conditions now need a live observer. The trip points, fan,
voltage constraints and original GPU request are unchanged.

| R353 artifact | SHA-256 |
| --- | --- |
| boot.img | `cf9ed59b1ca5a1558e974e5b8149fd3a7d57ab56859b914bdec9b1e5e72f3991` |
| vendor_boot.img | `ee98743796bb7a373312c29cbe96d86e0beba49ce7a75f7a2fcf51ffb9f9dd92` |
| kernel.macho | `0fcee7fceef45a9ead9e8d05357448254ace81c26ed969854b4a8f7d9a50ae63` |
| driver-pack.bin | `76eac2d81b8c32c56ae19ba9a4ee9095b10e6299228689e1c510385d9984f754` |
| logs/source.sha | `85cd9c8896e0e91dd90a511708fb4afe26214600cf5ce45e54d2b15ad9d60359` |
| logs/ufs-linked.json | `8212c6c2ae8f0a50927b34e9be055b29f8905e817581c9ab0f6d2716cd84ea9a` |

The two QEMU entry cases passed. The native trace reached its time
limit after 64 address samples. Fourteen invalid profiles were rejected.
The linked replay covered four UFS boundaries, eight out-of-range
requests, eight final-stop states and 34 BO, VM and IOKit cases with
simulated peers. Full backups matched R352. Both A readbacks matched
R353 and GPT and Recovery remained unchanged. Only the six fixed
Data checkpoint sectors were read by the updater.

R353 reached SpringBoard activation at 49.931014 s and a positive
PRESENT at 54.071039 s. It completed 5,671 signature jobs and at least
4,096 direct reads. The three pre-fault XNU clock samples were within
441.506 ms of the host. After three direct buffer confirmations CPU0
panicked before any scripted gesture. The 828,783-byte main capture
has SHA-256 `5f323863f30d85c48ba849f198883bac19ab733f13844ddb33198373df2c596e`.
COM10 returned without an orderly receipt. Keep this run classified
as a fault. Do not use R353 as a known good recovery pair.

### R351 and R352 service repair

`r351-service` added exact presenter task and PID checks and retained
front and pending pages during a verified terminal cancellation.
The [direct audit](NX769J-DISPLAY-DIRECT-AUDIT.md) recorded 2,647
confirmed posts, 561 timeline pairs, 86 matching pixel checks and zero
timeouts. The terminal branch was covered by host tests. It did not
run on this handset session. Data reached stage 4 at 35.299900 s,
SpringBoard activated at 50.181922 s, positive PRESENT appeared at
54.180173 s and the first direct confirmation at 71.528511 s.
Four matched contacts yielded 90 intervals over 176 periods at 120 Hz,
or 61.364 fps. The peak thermal sample was 55.6 C. The clean physical
stop restored the GPU request and parked all 5,441 issued jobs.

The [CoreSymbolication lifecycle](NX769J-BIOMED.md#r351-and-r352-on-the-same-physical-volume)
exposed a directory error in 24 consecutive service starts. R352
allowed XNU to find the covered `private` directory during mkdir on
the verified read-only union. It retained the two physical system
volumes and the R348 repaired Data. The daemon created its own
directory and archive, stayed alive until shutdown and stopped the
ten-second retry cycle. Both the biomed and linkd reports succeeded.
The [memory limits and Spotlight evidence](NX769J-SERVICE-MEMORY.md)
remain separate from report delivery.

| Artifact | R351 SHA-256 | R352 SHA-256 |
| --- | --- | --- |
| boot.img | `cc0e51762c26742e3541a65fca0a8f6d6e25e95d97bc4ec942347035a6c79f6d` | `6175621e093ca62ba9459a221b70159c6999f1e042f3c775804aa1cc00d7923d` |
| vendor_boot.img | `86487749162832b3588b45634a0049deb79da3e840f2982752217baf5ea92e22` | `04585aa3f330e7caf959bc88e6360cb7657ac3f8ac1fdf8d740958ac38aae089` |
| kernel | `37a3b0cade10aee33beafa29019107b6e3a37636ee6dfe51728461342c3fadf4` | `cacbe3c0624d2d731d4831f53efb5eaab8b86b5b95e76fc157e41c041c9fd619` |
| cdc.raw | `737546fe3ccad4016ec08059e976cb3fbe75cf763c2f65e6c4ae3ad93ed18dff` | `7b814ec7498241b97f51f87b4503dc3aabed757e9b404dce4d08cbc8237a2f68` |
| shutdown.raw | `49069fb0269d51dea7441542e03d674d89163aa51846ce5fd2a35f4412dde2e4` | `4d3d0810729375059bed2a243135582f278f4a04405f4459a6fbda4e561e0b5d` |

`r352-union` mounted the same 3,560,955 free blocks as the checkpoint.
SpringBoard activated at 51.559875 s. The first GOP copy and first
positive PRESENT report occurred at 55.357530 and 64.253086 s.
The paired output recorded 2,821 confirmations, 580 timeline pairs and
91 matching pixel samples. All 265 interactive samples acknowledged
their requested levels. The four contacts yielded 87 moving intervals
over 179 panel periods, or 58.324 fps. All 11 intervals of at least three
periods had a gap over one period before the next SwapBegin. The last
preview lacked 1,538 rows. Exclude this frame. Nine full and 60 small
previews were complete. Both runs retained the [date and labels](NX769J-WIDGET-LSFS.md).
The physical shutdown parked 5,751 jobs, synchronized UFS and returned
COM10 on the original path. See `logs/closed.sha` and `logs/service-stop.json`.

The host restarted between R351 and R352. The PMK8550 counter advanced
1,382 s across the two nearest readings. Host UTC advanced 1,379.587 s.
The host monotonic epoch changed, so a same-uptime comparison cannot
attribute this discrepancy. R352 exceeded the old two-second bound.
`logs/clock-diagnostic.json` preserves the failed observation. R353 uses
a real R352 pair from index 36, selected to minimize the largest
integer-second difference across seven readings. The limit is unchanged.
The PMIC is read-only. Complete power loss is still untested.

### R350b allocation and cooling

The original `r350-wire` was built and checked offline. The keys object
still used delivery time for a fan reading. R350b uses acquisition time
in all readers. Both new A images passed complete readback. GPT and
Recovery matched. The preboot and mounted free counts agreed at
3,623,381 blocks.

| R350b artifact | SHA-256 |
| --- | --- |
| boot.img | `828ac60344dbfd76b69b5fbf15e46f7352ef443c0ddd81097003097dc855eaa3` |
| vendor_boot.img | `a57c86158b6e1bd08aa24260fd9d08c7f04bd1cd0fc0de3daf17c9d3541cfbdb` |
| kernel.macho | `da588fa7beb8ae8c16a449de5fbbd6c6294827fd16ec9c4624a3cadc21ca3cc1` |
| driver-pack.bin | `edd538b6d51b451448f9c42a86f8997a6d84feca765509dac527adaa05b95560` |
| logs/ufs-linked.json | `e971b06ac4c6eedf24f3ede120592d573b181fe186c20f8639260ed109263434` |
| cdc.raw | `b4ce82e2baebcd08b2c33c73403ba57380b680fb96880703e8d34e11c49b139f` |
| shutdown.raw | `6635b65de60c22dd158f8ec666e2e44878c9cb965c766667e49989ac3e4810ea` |

R350b cleared the [input recheck](NX769J-COOLING-RECHECK.md) through
a 19 ms late attachment at 45.130756 s. Data reached stage 4 at
35.532264 s, SpringBoard activated at 50.382196 s, positive PRESENT
arrived at 64.209825 s and slot 2 latched at 71.910522 s. The main
capture had 62,026,412 bytes with no transport drop marker. Its maximum
thermal sample was 50.5 C. All 59 complete Home previews retained the
correct Calendar day and both labels.

The two observed 82 MiB peaks used the empty prefix and batch clean.
They took 63.206 and 29.977 ms. Four strict 52-point contacts recorded
85 confirmed intervals across 162 panel periods, 62.963 fps. They
waited 99.346, 40.198, 10.653 and 33.320 ms for the first new latch.
The four windows had 264 high-level acknowledgements with no supply
veto. There was no cold compile in the final sample. Sustained
120 fps remains open.

The main capture had 86 matching pixel samples and zero queue timeouts.
The combined [direct audit](NX769J-DISPLAY-DIRECT-AUDIT.md) failed
in the shutdown segment. After backboardd exited and an offer was
retired, DIRECT treated its verified cancellation as a failed reply.
GOP restored after a hardware edge. The observer accepted the physical
stop at `0x91e5b`. The separate final GPU and UFS lines were unavailable.
COM10 returned at 1-2.2. Preserve the failed audit and successful
shutdown receipt separately.

The ReportCrashService watchdog identified the throttled
`com.apple.coresymbolicationd` endpoint held by launchd. This was an
ordinary transfer of a receive right. The code did not observe the
server's internal startup failure. Keep the service enabled and use
the scoped [report investigation](NX769J-BIOMED.md).

### R349 ordinary physical image

R349 omits the R348 repair switches and moves no stores. The new
[cooling path](NX769J-COOLING-RECHECK.md) can retry an early input
recheck. The report worker has a [bounded destination check](NX769J-BIOMED.md).
R349 uses the same six verified UFS, APFS, display, GPU and CDC archives
as R348, with freshly linked drivers, keys, kernel and driver pack.
The two QEMU entries, 64 address samples and 14 invalid profile checks
passed. The raw instruction trace reached its time bound. The separate
linked SCSI replay confirmed FUA and the final shutdown fence.

| R349 artifact | SHA-256 |
| --- | --- |
| boot.img | `4276e925853f643d2b8593bec5737380fed82154323b239d2ce1a5ecbf3b1644` |
| vendor_boot.img | `de33b57f4d3baab0ac4f99805b033563ea93903400f052085b638d342a28478f` |
| kernel.macho | `be7608a94509de1689d17f0ac864eb0962093e39a00ca31ad15315fe882fd073` |
| driver-pack.bin | `933fd180f4601046c58d70ca1f2abfb4a978195e969403647ad3625ea2ccb75f` |
| logs/ufs-linked.json | `2d8335e735358e725dd552cb00b2d333dabaa82e024b166d305c9e272745dd7b` |

The clean R348 restart checkpoint and the first R349 mount both had
3,655,683 free blocks. Both A images were saved, replaced and read in
full. GPT and Recovery matched. The readback is bound to the session in
`r349-cooling/handset/install-record.json`. The cooling owner reached
READY on its first attempt. Data reached stage 4 at 35.719454 s.
SpringBoard activated at 50.558015 s, the first poster lookup followed
at 53.895827 s and positive PRESENT arrived at 54.472922 s.

The ordinary kernel retained the rebuilt Calendar day and both widget
labels. Five consecutive early Home previews matched the successful
reference. Slot 2 latched at 72.030946 s. All 13 pre-gap pixel samples
matched. The first segment contains 20 distinct successful GMU request
records at 231, 578 and 834 MHz with bandwidth levels 1, 3 and 6.
The 82 MiB scripted and physical allocation peaks used the validated
span path, with 4.035 and 4.192 ms of cache cleaning. The synchronous
writer wait is still present in the signed R272 addon.

The first scripted close completed. A physical contact followed.
The hardware refused the next scripted swipe before any point and the
collector stopped all automation. The last touch counter recorded
43 presses and 43 lifts across sources. No comparable four-swipe
R349 frame rate is available.

The Windows overlapped read aborted with error 995. The first file
ends at 108.617064 s. The next file begins at 189.616813 s. Keep all
three streams separate. The CPU1 observer replays its EFI block on
each DTR session. All three sets of PERF, WORK, PRE and ENTRY rows
match. The resumed stream and shutdown stream each contain an explicit
drop notice. Preserve the failed first EDL attempt and empty first
shutdown file. The usable logs are `edl-resumed.log` and
`shutdown-resumed.raw`. See `logs/split-audit.json` and
`logs/resume-replay.json`. Never treat this as a continuous run.

| R349 file under `handset-cdc` | SHA-256 |
| --- | --- |
| cdc.raw | `8fd0acc90ea30fa041dec09a5e29ca9690b670593548305b9e1db854a0c53497` |
| resume.raw | `917cabfdd7a0265e5bca9b1634302ad04bc57e901346712717a9df8d4234ff0b` |
| shutdown-resumed.raw | `225aff4c631e4fdb0e217f7745d2e1035e4dbaf997c4060e581bd5332de9b08c` |

The final status reported 3,592 direct posts and 3,592 confirmations.
The vote worker restored level 1. The GPU retired 7,841 submissions and
parked. UFS synchronized and stopped at `0x1e5b`. The host accepted
`0x91e5b` before COM10 reappeared at USB 1-2.2. Do not flash R348
solely to repeat an archive or reapply any migration.

The R349 destination sample located a queued receive-right transfer
to a port owned by launchd. No known service label matched. The
[report analysis](NX769J-BIOMED.md) describes both possible transfer
paths. Keep the watchdog, service limits and application policy intact.

### R348 widget repair and graphics

The R346 restart preserved two stale LaunchServices stores and an
expired Calendar timeline. Both stores had 308 app-hosted records
with no parent. The main store and one cache file had changed IDs.
The approved repair is bound to the five exact pre-launch files from
`r346-restart/widget-backup`. The previous 3 GiB snapshot is insufficient.
Keep the backup, the four archived names on disk, and both boot pairs.
Never clone the stored names over replacements created by the OS.

The R348 private build combined the physical repair, BO span walk 1,
producer wake, bounded cooling sample completion and the watchdog
reply-link check. The two QEMU entries passed. Native tracing reached
64 address samples before the time limit. Fourteen invalid choices
were rejected. The linked physical transport passed the simulated
4, 8, 12 and 16 GiB boundaries, eight invalid requests and eight
final-stop cases. The USB instance from the second R346 shutdown
was retained for the read-only backup and subsequent A update.
The operator saved both images, Recovery and GPT before programming
vendor boot and boot. Both full readbacks matched and Recovery and GPT
were unchanged. No EDL operation wrote Data during this update.

| R348 artifact | SHA-256 |
| --- | --- |
| boot.img | `5180f2a3befca78db66b8fce52be2b2bab256df7f036ca98049a1e7c20c9fa9c` |
| vendor_boot.img | `3227447817b4001ae92e34257656b990363aeca8a18919ea9af7eed7f79bfde3` |
| kernel.macho | `453733ba9f763128076da5e160849fade3394b9959f4089410463d713454506f` |
| driver-pack.bin | `7e3f2206e83f82590327214293a98bf254103f3ebae9bd35007e974e0ece36bd` |
| logs/ufs-linked.json | `f8710cb38479c8b99af196fbfcae5313e577ed0a167a07ed1d38ad04cd072e60` |

HFSX mounted with a clean 4096-byte journal sector, FUA and 3,726,385
available blocks. That count matched the preceding shutdown checkpoint.
At 35.730131 s both cache directories were archived. Both registration
stores had already been preserved. Both status codes were zero. Data
reached stage 4 at 35.946360 s.

The first R348 session preserved the four originals before registration.
The first poster lookup followed SpringBoard activation by 50.630702 s.
A system dialog kept the automation on the lock screen. The large clock
advanced through four minutes. The host received `0x91e5b` after both
unmount passes. The individual GPU and UFS stop lines were unavailable.

### R348 ordinary restart with archives present

Before the next reset the private `r348-restart/logs/rebuilt.json`
identified two replacement stores, 63748 and 63744, with archived
59917 and 43754. The three original cache members remained in their
saved directories. The native timeline directory existed again. The
native snapshot directory had not yet reappeared. No replacement file
contents were read. The clean checkpoint had 3,685,157 free blocks.

The second mount matched that count. Both archive operations returned
`moved=0 status=37` (EALREADY). The first Home frame displayed Sunday 27
and both labels. The [widget review](NX769J-WIDGET-LSFS.md) covers 53
reduced Home samples and the full captures. No midnight change was tested.
Data was ready at 29.725320 s, SpringBoard activated at 44.940855 s, and
positive PRESENT arrived at 48.386973 s. The first poster lookup followed
activation by 3.319349 s. The 5.404550 s DXE-to-FV interval was shorter
than the previous 11.313741 s. This accounts for a separate timing change.

The four 52-point contacts yielded 69 intervals in 174 periods, 47.586 fps.
All 2,548 reported posts were confirmed, all 83 pixel samples matched and
the queue reported no timeouts. A split COST row limits the full audit.
Physical shutdown retired 5,231 of 5,231 submissions and reported a clean
UFS fence, `0x1e5b` and `0x91e5b` on the same path.

The local cooling probe had failed with code 4 at 28.896864 s. The
firmware reported SCPQ recheck on the first six samples, then two healthy
samples at 60.019882 and 65.200746 s. The original coordinator never
started the GPU vote worker after the failure. GV, GM and BO windows
therefore cannot establish vote or allocation behavior for these swipes.
The earlier code did not identify the exact probe branch. Keep the input
recheck explanation distinct from the observed failure.

| R348 stream | SHA-256 |
| --- | --- |
| First boot | `b1ed1c2047798c1dc6b19c775d8da56ea9d24cca47952897525fca634767e059` |
| First shutdown | `457ac03e0754531c1e85a35ff757bf2b3a21366aa1b207ac77302b64f879677b` |
| Restart | `5e01f819ce8dd4e8409a8d63de9e7c4870038b1c3d15764fb4050abef3e5d88d` |
| Restart shutdown | `9c24c209435887da7171fd964614e4b4576aa97c7282be88d0a3a6dd79d4f395` |

### R346 physical installation

| R346 artifact | SHA-256 |
| --- | --- |
| boot.img | `e6f2fcfcdefceddaa015329f80a452d56747a6fe0a40af13f25f9ee020748f37` |
| vendor_boot.img | `0c542fd009f8164f6d1fd08e00768fb857747f122031e9b118e7e2b1c5ac0b29` |
| kernel.macho | `0337dc8aa5941ac5318883f92368c4144fd07247f336abb4474c1560d8a64f32` |
| driver-pack.bin | `788def22ea6f09f74ab7c2289113fc578fe559e863b8e1b894a11c087815f6d1` |
| logs/ufs-linked.json | `f44d8fdc2342eeb5b200b0244c4f7bb7f30f6d4f31bda57d5eef482bf24583cb` |

The migration finished on 2026-12-27 at 19:57:57 Asia/Shanghai. The
sealed receipt in `r346-data16/migration/migration.json` covers the
transfer. The false boot flag in that file describes the instant of
sealing. The later first boot has its own record in `handset-cdc`.
The two original boot images, Recovery and GPT were backed up under
`migration/pair/backup`. The production checks bound the firmware to the
verified R347 readbacks and the R315 plan. All 92 old ranges matched
before programming. All 92 changed ranges matched after programming.
The Data readback covered 2,653,945,856 bytes. The primary header was
written last. The two boot images were independently read in full.
The checks included both GPTs on LUN0, the root manifest, guard sectors
and the primary GPT and Recovery on LUN4. No slot switch was requested.

The first boot admitted 4,194,304 blocks starting at LBA 119807744
with FUA at 34.864346 s. HFSX mounted at 36.143583 s. The first
statfs result was 3,800,383 available 4 KiB blocks. The native reader
reported `shadow=0`. Data reached stage 4 at 36.645453 s. SpringBoard
activated at 51.598102 s, first poster class lookup at 54.945675 s
and the third direct confirmation at 78.479339 s. The system preserved
its original LaunchServices stores. The shadow-only widget migration,
AIR recording, shader seeding and RAM packing are absent.

The first run confirmed all 223 direct posts across three pages and
matched all nine sampled pixel checks. No queue timeout appeared.
The plain lock clock crossed the hour. Five physical presses and lifts
prevented scripted interaction, so this run has no matched swipe rate.
GPU requests at 231, 578 and 834 MHz received acknowledgements. Their
bandwidth levels were 1, 3 and 6. These are requests. The peak sensor
reading was 52.9 C. The first local battery estimate was 83% at 4035 mV.
All seven RTC samples were within 805 ms of host receipt.

The [shutdown](NX769J-ORDERLY-EDL.md) retired 550 of 550 GPU submissions
and completed the physical UFS fence. The host received `0x91e5b`
and COM10 returned on USB 1-2.2. See `r346-data16/logs/physical-result.json`.

| First physical capture | SHA-256 |
| --- | --- |
| cdc.raw | `33a1529234c0c25abc5ffb2502e7f72bfdc1cca6a999dcb6924c036e4b6afb8b` |
| shutdown.raw | `73ae3728c1fcf83a7add271af4109968509061ed362ee96906ef5c4e84a87b91` |

### R346 second mount

`r346-restart` reused the installed pair with no flashing. The
[24 KiB checkpoint](NX769J-DATA-PROVISION.md) before reset and the
subsequent mount both reported 3,763,313 available blocks. The journal
was empty with a 4096-byte sector. Data reached stage 4 at 36.361053 s,
SpringBoard activated at 51.490003 s and slot 2 latched at 79.046889 s.
The two R346 directories are different capture sessions for one kernel.

All four 52-point scripted Home contacts had valid latches. The aggregate
was 56.629 fps over 84 intervals in 178 panel periods. The 95th percentile
was 41.667 ms. All 43 pixel samples matched. The latest confirmed
sequence was 1,279. Two malformed display records preclude a complete
audit. The original BO walk was selected, so an audit requesting
`--walk 1` has no eligible R346 data. There were 75 floor and 190 high
request polls. Cooling explicitly held 47 of the 75. Sensor voltage alone
cannot explain the floor requests. The GPU parked at 2,654 of 2,654
and the second physical receipt was `0x91e5b`.

| Second physical capture | SHA-256 |
| --- | --- |
| cdc.raw | `f8029765aa57693549f08e16df2e8902e6082fe40b8ca1544d31850575cf244b` |
| shutdown.raw | `92d69f266335c0bfe2065e03d265d8c32a561887eca1ff5b2754ff542d93797c` |

### R347, final shadow before migration

The 31 R272 seeds loaded into the temporary Data view. SpringBoard
activated at 51.864 s and the first class lookup arrived 49.807 s later.
All 745 direct posts were confirmed on three pages. The 26 sampled
pixel comparisons matched. The last complete queue status was 749/749.
The [R345 ticket failure](NX769J-PSET-HANDOFF.md) did not recur.
There was no successful deadline-handoff counter in this run.

The two middle Home contacts gave 27 intervals in 62 panel periods.
The outer two had no fresh in-contact latch. All 263 GPU polls were
limited to the 231 MHz request. The battery reached 3587 mV under load.
Eight compiler calls accumulated 3.154 s. The session ended with
1,615 GPU retirements, UFS `0xe57` and receipt `0x90e57`. Both roots
survived the first sweep. The final sweep removed the upper, devfs and
the lower. R347 is now an archived reference only.

### R345, seed admission and ticket timeout

The 31 new shaders loaded into the 16 GiB volatile view in 19.3 ms
after the Calendar step. The system reached three direct slots. A
processor set lock timeout at 112.254 s stopped acquisition before
the desktop test. The [ticket handoff](NX769J-PSET-HANDOFF.md)
describes the terminal observation and replay. R345 did not qualify
shutdown or sustained motion.

### R344, unmount order and first shader export

The R344 pair reached the handset, but failed to shut down cleanly.
Keep the private capture in `r344-air`. The HFSX base was read-only.
The handset returned to COM10 on 1-2.2 by watchdog. Do not select this
build as a persistence or rollback candidate.

| R344 artifact | SHA-256 |
| --- | --- |
| boot.img | `3ac1ec72a6701b178723dc7c9a86d014d0d9a7d4bcd8e5d7010333e946acf390` |
| vendor_boot.img | `b2cf695a60ef7b41085e3f9854d4da58238fd7378ba3e3c0a1d24afde6c5f360` |
| kernel.macho | `4a83f8929cfb07273fa7f4b67e9ea2308ddef85aad6ef774a39d533b5bd3ab85` |
| driver-pack.bin | `15e9cd79479efdf72c4e03138f3a4230016441f7857428b52a67b5b1addb446c` |
| cdc.raw | `b13e51c6e4e662b41d863f508f3180d50154cdc34b1f58b9f4af8c2ecef67d7c` |
| shutdown.raw | `b2804584b1b3c45c6e25ac0a342623f63992f3dfd2c78771554e4fbb4370a56d` |

R344 used the R272 plugin and the new AGX open cleanup. It received
25,806,802 bytes and peaked at 52.5 C. At 49.932 s the PID 1 check had
used an APFS helper on 4,664 out of 6,078 eligible root reads. All
6,078 verified without errors. The 5,633 full chunks took 10.477 s
to read. SpringBoard activated at 51.791 s. The first positive PRESENT
report was at 64.415 s, and the third direct latch was at 111.512 s.
The lock screen showed a system dialog. There was physical input near
the end and no automatic gesture. The final complete direct summary
in shutdown counted 189 confirmations with zero pending. No swipe
performance comparison is possible.

A separate [cache audit](NX769J-GPU-AIR-CACHE.md) identified 31 new
compositor entries in the 205,743-byte payload. The starting snapshot
counted 29. Two async writes completed during transmission. All 31
were verified before the reboot marker. The independent private script
pins the exact four run records. It preserves the negative shutdown
result and the normal parser still requires an orderly receipt.

At 318.628632 s PID 1 called reboot during the kernel worker's shutdown.
XNU began removing the upper SystemOS mount at 322.298238 s, before
suspending PID 1. Its next worker thread faulted on instruction fetch at
`_start_wqthread` at 323.631692 s. No UFS final fence or GPU drain was
observed. See [the repair and checks](NX769J-ORDERLY-EDL.md).
The older R340 physical image shares this mount order and is withheld.

### R343, widget refresh and service waits

The previous image in `r343-widget` verified both boot readbacks.
It reported 37.389 s to Data, 52.684 s to SpringBoard and 64.366 s
to a positive PRESENT record. The last direct summary was 1,457
confirmations with no pending work. The timeline reached 1,501.
All three pages and 51 paired pixel samples matched. An incomplete
display record limits this observation.

The [Calendar trial](NX769J-WIDGET-LSFS.md) preserved both saved stores
and both expired directories. The initial card was blank. The first
observed current date was Sunday 27 at 212.217 s. The plain lock clock
advanced by a minute. The first two of four Home contacts had no latch
before release. The [service trace](NX769J-BIOMED.md) distinguishes
a long synchronous receive from the second watchdog during shutdown.

| R343 artifact | SHA-256 |
| --- | --- |
| boot.img | `369a40bd7b93d8dbbc055ae302108cb26a274e3ca787a44977967448c6fe01cd` |
| vendor_boot.img | `68db9e4ffd7693a55c4f80fe0a338753100a1d2a152000d7ee98d11c48a20c3f` |
| kernel.macho | `913f52453d2a387d791088488297cdd59bd49d7b73dd767469bd9f872eff3521` |
| driver-pack.bin | `a4ac46c1ab509c7141478dac9f414be419e8d173ce1d68a69184302c1e12fd01` |
| cdc.raw | `43ac4c1017d6a9d27bdb65f31ff3961e9748c7d7ba62104ad102cdeba50452c1` |
| shutdown.raw | `68acc4a87f898e1df9e8d9392d4393818400aaeb0a74834d5d5717ad52c2305f` |

R341 and R342 had 1,598 and 1,540 direct confirmations respectively.
R341 reused the verified descriptor's page spans. R342 batched cache
maintenance, reducing median 82 MiB clean time from 15.287 to 4.032 ms.
Wiring still dominated. See the [BO audit](NX769J-GPU-BO.md).
R342 enabled compression for complete pairs of shadow pages. The last
sample saved 225.48 MiB before metadata. The [RAM limit](NX769J-DATA-PROVISION.md)
remains 1 GiB.

### R339 historical pair

The image under `r339-pair` uses D94AP / 24A446, the R272 Metal pair,
seven XNU CPUs and a separate CPU1 observer. Its `handset/install-record.json`
verifies the R338 backups, both full A image readbacks, GPT and recovery.
The normal v4 carrier and six-entry menu remain. Preserve the local
sources in `logs/linked-source` and the WSL output under
`~/unixnu-out/r339-pair`. The base commit alone predates these changes.

| R339 artifact | SHA-256 |
| --- | --- |
| boot.img | `ee094d573b98365a4893fbeb80e87815cdf02dc553948cc8366d0a05519560b7` |
| vendor_boot.img | `5c6f7831236080331f375ec36bb9765b743f42618185f15200ec4f4d1065d27e` |
| kernel.macho | `de9de951c9a638a73e84b24845a61a90b66ff113e78e1442341ad1d7fbbecfb4` |
| driver-pack.bin | `1d199fe20c3ac3d66fea41a2e1df16d5cd23c590490fccfb1472c6ceb5923b92` |
| cdc.raw | `2e19635b73305d20a8071745dd4f98c594f60561c410fd9d20f732b3054df63f` |
| shutdown.raw | `342820f80eabdaa4a85d82e5185c036fc5cd49ee1594007ee778a573d267fb3e` |

R339 passed both QEMU entries and 64 native address samples. The host
rejected eight mismatched configurations. The 171-patch build includes
the private root read pair, the measured WFI path and two separate
process observers. Only the shadow has the two-store registration
trial. A cold restart reverts its effects. Production root projection
uses mode 3 and leaves the stores alone.

The 41,519,599-byte main capture and its separate shutdown record
ended with a confirmed return to COM10 at USB 1-2.2. Both unmount passes
finished. UFS reported the final fence, stop 0xe57 and no physical write
eligibility. GPU parked at 2924 of 2924. The observer returned 0x90e57.
The final available shadow estimate fell to 33,452 blocks. Preserve the
allocation cap. A long-running session can exhaust RAM.

R339 completed 5671 of 5671 PID 1 tasks. Its 5633 full chunks took
10.826 s to read, compared with 12.618 s on R338. SpringBoard activated
at 51.377 s. All three verified Home previews showed Sunday 27 in the
configured Pacific time zone. This followed the temporary rebuild.
It does not establish midnight rollover or persistence. The four Home
contacts yielded 65 intervals over 169 panel periods. All 263 polls
acknowledged render level 6. Contact 339010 had a fragment at byte
15996322. The strict comparison fails. All 47 sampled pixel pairs matched,
but both streams contained malformed display records. Inspect
`logs/touch-compare.json`, `logs/direct-audit.json` and `logs/inventory.json`.

### R340 historical physical candidate

The offline build in `r340-data16` excludes volatile growth, store moves
and LSFS tracing. It enables production root projection, paired system
reads, WFI retention and the final fence. It can only boot a separately
grown physical HFSX. The saved old registration data can still yield the
stale widget. Keep the two [independent archive checks](NX769J-WIDGET-LSFS.md).

| Artifact | SHA-256 |
| --- | --- |
| boot.img | `da30323a1f19047702fdf18debfc81618907291269c0d5cfc85301c1677d11a4` |
| vendor_boot.img | `7f81dbdbfc244f3014bdc244c5279f0bba64642b98493510d6d59398e0283fd5` |
| kernel.macho | `83689ccc03cad19741d57d6a59a75520d7e579f0e73b3f6cb7f58c084f205874` |
| logs/ufs-linked.json | `8577bdc63cb83d6e75359522d51e3121ea153a308d795f74ba19aaed32621a93` |

Both QEMU entries passed. The native trace timed out after sampling
64 addresses. Twelve invalid profiles were rejected. Linked checks
used a simulated SCSI target and covered the 4, 8, 12 and 16 GiB edges,
eight rejected requests and eight final-stop cases. All bindings through
`logs/pair-binding-r343.json` have expired. R340 predates the system mount
fix. The later R346 operation used its own binding.

### R331 to R338 decisions

* R331 reduced PID 1 time by using the kernel-safe SHA2 implementation.
  R334 added a bounded scratch pool. Keep all original signature checks.
* R332 panicked during shutdown. R333 imported NX789J's checkdirs fix.
  R334 completed both unmount passes. R335 added a final synchronization
  under the disk lock. See [orderly EDL](NX769J-ORDERLY-EDL.md).
* R336 hit a 12003-tick pset timeout before the gestures. R337 retained
  cache state on ordinary online WFI. Its seven-bit mask was complete.
  The longest reported hold was 3914 ticks in thread_setrun. The trace
  does not establish the identity of the earlier lock holder.
* R337 displayed the correct Saturday 26 and both widget labels after
  isolating two old stores. R338 used the corrected device number with
  the old stores left in place. It showed Monday 21 and two Waiting
  labels. See [local observations](NX769J-WIDGET-LSFS.md).
* R338 expanded the live HFSX in memory, completed a 58.022 fps Home
  comparison and reached 1381 confirmed direct posts. Its 116.410 fps
  window was a separate short animation. The last full summary showed
  1380 of 1380 posts and 1384 of 1384 retired swaps. A truncated COST
  row keeps the [direct audit](NX769J-DISPLAY-DIRECT-AUDIT.md) partial.
* R338 observed all three CP rates over qualified command intervals.
  The old R296 RTC calibration failed after a host UTC step. R338 used
  the R337 calibration and the seven XNU calendar checks stayed within
  859.168 ms of host receipt. A full power loss remains untested.

### Historical R329 and R330

On `r329-efi` the device returned to 05c6:9008
on COM10 at USB 1-2.2. The installer confirmed the R328 pair and saved
its full boot, vendor boot and recovery images. The new EFI carrier was
the only changed image. The full vendor backup already matched R329,
so the installer wrote boot_a only. Both full boot readbacks, GPT and
recovery matched. This is an earlier installation receipt.

| Artifact | SHA-256 |
| --- | --- |
| R329 boot.img | `be268f08677631a6a74f0735522e0f4f86cdf5daad3404d24450308957ff579b` |
| R328 and R329 vendor_boot.img | `df1685ec5e46458b6c7e90e25feffba543dffc0208e5dd5a4615f992b1a6034b` |
| R328 and R329 kernel.macho | `09838c89c3dec9607c01167b6608c5cf929dc445508a862fbd605f46a73efa0b` |
| R329 loader.efi | `f443b35ec7a9ea892353cfa13327b0e53c27292a57eda5d9c4c3fb361eed07ee` |
| R329 CDC | `e92fbc91a2e9c2ead28cc1d796d01baf3264f41e074a7abdfbd542ae2ecb61cd` |
| R330 boot.img | `8202bfd73a0a1841219d46592a179da0bda79df35e986b01b5499466e832470e` |
| R330 vendor_boot.img | `0a0849c063c69eb2fde907aa27f9c43bfe905116f91b1f6acfd7848ad5cd697e` |
| R330 kernel.macho | `4b8aa36c3b6860e3395d629a39d2ec9db79eca026a754d8d93149e546f880611` |
| Offline R329 to R330 binding | `6a606d4f7858796ba3b656b5c6e31e85b81a701363aaf407ddeb8dcb4932a298` |

The 136 second R329 capture did not inject contacts. It reached Data
at 40.292 s, activated SpringBoard at 86.123 s and reported a positive
PRESENT at 98.215 s. The last complete direct status was 30 of 30
posts, with no pending page. The peak was 52.1 C. The 7,338,323 bytes
contained no panic, watchdog reset or reported observer loss. Windows
accepted the 1 MiB queue hint and reported 16 KiB. There were no driver
overrun flags in 14,236 status reads. The stream ended with 2,707 queued
bytes. Exclude the third full preview. One matched full and reduced
pair had zero differing pixels. Five RTC observations stayed within
709.065 ms of the host receipt time on the XNU calendar. The largest
absolute difference for the raw whole-second estimate was 1,070.364 ms.
This does not qualify complete power removal.

The loader recorded DXE entry at 24.161222 s, then 11.311557 s to the
resident call. Its own work took 297,999 us on R329 and 865,266 us on
R328. The whole CRC and member stages together fell from 607,042 to
39,002 us. Both independent integrity checks remain. The 3-second BDS
selection interval and 8-second menu remain available. The initial
24.161222 seconds are measured from the counter epoch. The trace does
not divide them among earlier firmware, storage and physical startup.
Use each run's `logs/loader-timing.json` and `logs/startup.json`.

R330 was superseded by R335. It includes the
resident loader changes, the journal writer check, the PID 1 pipeline
and the bounded GPU aperture walk. The host verified both QEMU entries
and 64 native addresses before the trace timeout. Twelve invalid
configurations were rejected. Its archived binding is `r330-data16/logs/pair-binding.json`.
The earlier R326 to R327 pairing does not describe this device.
The [EDL procedure](NX769J-HFS-GROWTH-EDL.md) requires a separate
decision before replacing the old APFS and historical ranges. No
physical migration or new Data readback occurred in these runs.

### R328 motion and power

R328 boot was `b10fa57d89e61b0fb95d9cdbf11dff3497fce2fb001032dab70a42c18d7e2155`.
The 337 second capture had SHA-256
`d325d6626cc064f91aacdef34665be4cc3126e191cd124af8809692f78abc81e`.
The temperature peaked at 50.5 C. SpringBoard activated at 85.924 s.
All 64 timestamped latch checks matched. There were at least 1,921
confirmed direct posts, eight full previews and 47 reduced previews.
Five pairs matched. An interrupted record affected GOP 8 and MINI 30.
The strict contiguous preview export failed. The independent inventory
excluded these two frames. No separate recording was made to fill them.

R328 used the same four Home trajectories as R326. It measured 75
moving intervals over 179 hardware periods, or 50.279 fps. The 264
policy samples split into 52 floor, 163 render and 49 interactive.
Two fresh readings at 3,637 mV capped interactive requests. The fan
passed its Hall check and later stopped with restoration confirmed.
The paired report flags the different power and request conditions.
The normalized global maintenance costs were 32.366 and 32.178 us/MiB.
There is no reliable throughput gain from this comparison.

```sh
python3 -B scripts/nx769j_loader_timing.py "$R329/handset-cdc/cdc.raw" --require-pre
python3 -B scripts/nx769j_gpu_window.py "$R326/handset-cdc/cdc.raw" --ids 326008 326009 326010 326011 --compare "$R328/handset-cdc/cdc.raw" --compare-ids 328008 328009 328010 328011
```

The biomed soft crossing recurred on R328 and R329. The current
kernel still stages the ADSP pair without submitting PAS. The new
[bandwidth transport](official-adsp-bandwidth.md#board-transport-and-boot-replay)
was exercised with a register model and a separate arm64e compile.
It requires a confirmed predecessor and a live exclusive reservation.

### R326 touch cooling and R327 host candidate

`r326-demand` returned to COM10, USB 1-2.2 at 05c6:9008. Both complete
boot readbacks matched, as did the boot GPT and recovery. No partition
other than boot_a and vendor_boot_a was written. Keep the R324 backup
and the R291b recovery pair. The phone still uses the original HFSX base.

| Artifact | R326 SHA-256 |
| --- | --- |
| boot.img | `13537ad3200ee49fc253adf533079673fb5fbc3128aba5f19c9b581c1749bb8d` |
| vendor_boot.img | `91a94e4dc7a5a0f6940bdaeb9d6f2e39e6e17ac059e71d6ce05b16b7863cc414` |
| kernel.macho | `5e494a243af6eb0ae0c22d1eccf81b52f587ef4c378403065ca15a4eac1cfc26` |
| driver-pack.bin | `6cc8d4e9cb0087beeae419b508aa6c86ffe9f2df93b34a021845d0e0014385b1` |
| CDC | `030c06f914198807a7e11fd356b6b7ff11ba003de776136a1c33397032361f59` |

The 337 second capture contains 54,816,896 bytes. No observer loss,
panic, watchdog reset or corpse admission was seen. The peak was 50.2 C.
The maximum scheduler interval was 2,908 ticks (151.46 us). R326
activated SpringBoard at 86.403 s and reported a positive PRESENT at
98.987 s. All 39 pipeline scans passed. They overlapped 25.263 s of
reading and hashing. The first PID 1 check to map interval was 41.598
to 41.806 s. The last ROOTIO report had no failure.

The large plain clock changed between two lock samples with identical
wallpaper. The Home widget region still matched the old R318 content.
No foreground Calendar visit was recorded. The Spotlight updater made
regular-file queries without the previous Swift trap. The biomed monitor
reported a warning at 10,082,048 bytes, below 12 MiB. There was no
observed crossing in this run. No new speech extension exit report was
available. Preserve the original budgets and treat recurrence as open.

All seven scripted contacts completed. At least 2,101 direct posts
were confirmed across all three slots. The timestamped records gave
68 valid pixel checks and 67 matching latch hashes. Sequence 4 also
has a matching unprefixed latch row. There were eight full previews
and 49 reduced previews. Four paired images matched. Exclude the
incomplete ninth full preview.

| Gesture | Floor / render / interactive polls | Moving intervals / panel periods | Confirmed fps |
| --- | ---: | ---: | ---: |
| 326008 | 39 / 0 / 27 | 14 / 34 | 49.412 |
| 326009 | 47 / 0 / 20 | 19 / 47 | 48.511 |
| 326010 | 0 / 0 / 67 | 25 / 47 | 63.830 |
| 326011 | 0 / 0 / 67 | 24 / 47 | 61.277 |

The extra power pairs at 216.681 and 218.286 s both read 3,687 mV.
The fan passed Hall qualification at 219.403 s and restored the idle
state at 241.413 s. All four swipes gave 56.229 fps. The last two
gave 62.553 fps. The short sample and different workloads do not
establish a sustained gain. The 16 ticket checks ended before these
swipes. Every query found zero active writers at query time. A writer
could have retired during the query. No wait or buffer hold was removed.

The earlier `r327-data16` build used a matching kernel that
contains the journal writer guard, scheduler, PID 1 pipeline, touch
cooling and speech exit probes. It omits the ticket audit. Both QEMU
entries passed with 64 address samples before the native trace timed
out. Twelve bad configurations were rejected. No volume was migrated.

| Artifact | R327 SHA-256 |
| --- | --- |
| boot.img | `fac5a0514f04c22313151c81f7920f571a1e0a56d0383da38810efe2d8fe011b` |
| vendor_boot.img | `34aa74925cb14cb716540e0ce16b3face4c1ddc5aa81ae04dcc5105a41ba31ed` |
| kernel.macho | `848f3956ac0e657aefbaa4034cf1ee60d23c3a4eedef4de7b75b85071a21cedd` |
| R326 to R327 offline binding | `6adbbad76ea24b531af15ae04584cac4bded1d9290be080f6f9560e14416fcce` |

The offline binding does not grant authority to replace the other
stores. The [migration procedure](NX769J-HFS-GROWTH-EDL.md) requires
a separate decision for that operation. Do not start a grown kernel
against the original stores or an old kernel after the layout changes.

### R324 pipelined boot and R325 physical candidate

R324 activated SpringBoard at 85.309 s. The first positive PRESENT
report was at 99.035 s. R323 reached these milestones at 111.621 and
119.126 s. The [cache scan](NX769J-BOOT-PIPELINE.md) overlapped 25.057 s
of reads and hashing while keeping all 5,671 chunks. The initial
HFSX available count dropped to 254,715 blocks after the new RAM budget.
Original volume geometry and free blocks stayed unchanged.

`r324-pipe` ended after 337 s at COM10 with a 50.2 C peak. All 59
sampled latches matched and the trace confirmed at least 1,741 flips.
Gestures 324008 through 324011 delivered 79 moving intervals over 170
beats, or 55.765 fps. Supply checks denied 113 of the 265 interactive
samples. The first version of the window counter could not separate
fan state from the other vetoes. See `logs/desktop-pacing.json`,
`logs/startup-pipeline.json` and `handset/install-record.json`.

R324 kernel SHA-256 is
`883b572777f3f7b9d70fadf36e0029e3e4ac72bfa12838585501c63ee3d546ba`.
The CDC digest is
`c9cce1c9433f1fe87fc09e63b55d0ca9678b7db9692d0b038bf569897e60d826`.
The speech services MauiAUSP, MacinTalkAUSP and KonaSynthesizer each
produced a corpse admission. Their causes were unavailable. Only
biomed had an identified active soft crossing, 1,984 bytes above 12 MiB.

`r325-data16` contains the 4,194,304-block FUA transport with the new
primary journal writer check. R324 used the known HFSJ base before
this change. R325 has kernel
`2cfa6236318959277c2a3c7fa9adecee7752aab74c32bc0802cb03348d531aec`,
boot `0e217c7c16bc879494ead02287004aeaa9b3e02cbce63a3faf7545c7c626b5d2`
and vendor boot
`dd51b1d78ab3f45675874b61c5b950a7958b581183d27d6a0322dc9d20540206`.
Use its linked source snapshots for the display inputs. The working
tree gained an optional ticket diagnostic after those sources were
compiled. The offline preflight matched the original input digests,
the 12 negative checks and both QEMU entries. R325 has no ticket,
speech exit or fast fan sampling build option. It has never been
installed. Follow the [migration session](NX769J-HFS-GROWTH-EDL.md)
for boundaries, authorization and recovery restrictions.

### R322 and R323 desktop tests

Both runs used the R320 scheduler, R272 NativeMetal V2 pair, plain
SpringBoard clock and supervised cooling. The read-only HFSX base
still has 786,432 blocks of 4 KiB. Each run returned through CDC to
COM10 in 337 seconds. Neither recorded a panic or watchdog reset.

| Measurement | r322-fresh | r323-runs |
| --- | ---: | ---: |
| SpringBoard activation, seconds | 111.233 | 111.621 |
| Highest temperature, C | 50.5 | 49.8 |
| Peak scheduler slice, microseconds | 162.55 | 178.125 |
| Minimum confirmed direct posts | 1928 | 1741 |
| Matched latch samples | 63 of 63 | 58 of 58 |
| Desktop gesture IDs | 322008 to 322011 | 323008 to 323011 |
| Moving intervals / panel periods | 90 / 177 | 81 / 174 |
| Confirmed frames per second | 61.017 | 55.862 |
| Median first latch, ms | 45.030 | 40.968 |
| Mean swap duration, ms | 9.164 | 10.861 |
| Mean conversion, ms | 2.831 | 3.026 |
| Extra checks armed / signals / resumes | 412 / 327 / 2 | 369 / 323 / 1 |

Use `logs/desktop-pacing.json`, `logs/desktop-latches.json` and
`logs/interaction.json` for the interval boundaries. Every measured
desktop enqueue interval in both runs exceeded 8.33 ms. A 120 Hz mode
and a correct latch do not guarantee 120 unique frames per second.
R323 tried `NX769J_GPU_PREPARED_RUNS=1` for precleaned system buffers.
The host measured fewer descriptor lookups. The handset gave no
evidence of higher throughput. Keep that selection off by default.
The two runs used different calendar cache selections. Their sparse
HFI reports also cannot establish equal clock residency during the swipes.

R322 moved both stale Calendar cache directories in RAM. The widget
became a placeholder. R323 removed the option and matched the R320
command line. See [Calendar refresh](NX769J-CALENDAR-REFRESH.md).
The former Spotlight updater trap did not recur during observed file
queries. The [biomed ledger](NX769J-BIOMED.md) still shows a nonfatal
12 MiB active soft crossing in each run. R323 logged seven complete
scripted contacts. R313 remains the independent physical input record.
Three simultaneous full and reduced previews matched pixel for pixel
in R323. Eight full and 41 reduced frames were complete. One reduced
frame was dropped. The clock receipt has eight valid RTC samples.

Both complete boot images, the recovery digest and the boot GPT were
verified at installation. Refer to each `handset/install-record.json`
for the complete image and backup hashes. Do not reuse an earlier
install script with a new current pair.

| Run | Kernel SHA-256 | CDC SHA-256 |
| --- | --- | --- |
| R322 | `245bfb303aff14c38bafd49e425032a09255813167905b5ad2738b02e3cb676f` | `f25544d1fb0cb4147a716737730a2a5144c65248d9e343eec77c453404cc0dfa` |
| R323 | `f797f9893230905f1338b839529c3e1fd9dade4e39c2ef806a11c04f7d2d79a9` | `6384d447ebc388470f35a50671b1c6ff1e38b79d81ff8b1825cf440149f65f81` |

### Incremental resident link

Use the selected 24A446 arm64e tree, all four ordered patch series and
a separate output directory for each transport. The incremental builder
expects a previously qualified resident baseline with the same object
names and order. It keeps the other entries, including the existing XNU
IPC, persona, bindfs and memory descriptor overrides. It does not supply
those dependencies or replace the full UniXNU build.

```sh
export UNIXNU_IPSW_BUILD=24A446 UNIXNU_XNU_ARCH=arm64e UNIXNU_IOS_VERSION=27.0
export XNU_RESIDENT_DRIVERS=1 XNU_RESIDENT_IO=1 NX769J_APFS_APP_ALIAS=1
export NX769J_HFS_BV4=1 NX769J_HFS_SHADOW=1 NX769J_HFS_16G=0
export NX769J_CS_POOL=1 NX769J_APFS_BOOT_QUARTERS=1 NX769J_RESIDENT_DIRECT=1
export NX769J_FAN_AUTO=1 NX769J_LOCAL_POWER=1 NX769J_CALENDAR_CACHE=0
python3 -B scripts/build-nx769j-resident-objects.py --tree "$TREE" --xnu "$REPLAY" --baseline "$BASELINE" --out "$OUT"
python3 -B scripts/relink-nx769j-resident.py --tree "$TREE" --candidate "$OUT" --out "$OUT/relink-pass1"
```

Before linking, supply the candidate's four storage and framework
archives under `ufs`, plus the archives in `keys`, `gpu`,
`nx769j-keystore`, `nx769j-display` and `cdc`. Build the two presenters
together. Resolve the HID slide from the first pass, rebuild keys with
that slide and run the same link with `--out "$OUT/relink"`. Then embed
HID, build the seven modules and package the pair. Preserve the object
receipt and both link records. R323 used this procedure for ten XNU
objects and ten archive substitutions. The original CLI without
`--candidate` still uses the tree's original object list.

### R318b interrupt timeout and R320 scheduler recovery

The first additional R318 motion run saw COM31 before Windows could
open it. The handshake returned the phone to COM10. The next run
reused the installed pair without writing. At 141.885 s, before input,
CPU6 panicked after 17,342 ticks with interrupts masked. The 903.23 us
interval exceeded the 625 us limit. CPU1 completed the watchdog reset.
The return PC `0xfffffff0073bcb3c` in the R318 kernel belongs to
`sched_clutch_thread_update_scan+0x100`. The interval covers waiting
for the processor set lock, both queues and unlock. The evidence does
not separate the original costs. The last GPU submission preceded the
start of the interval by 4.57 ms.

R320 splits the second pass into five QoS bands, restarts the same band
after draining a full candidate batch and releases the interrupt mask
between bounded ticket try-lock attempts. An existing outer mask goes
through the original ticket queue. No queue pointer crosses the unlock.
The original fatal timeout and thermal cutoff remain enabled. The R320
peak was 3,029 ticks (157.76 us) across 15,163 recorded slices. Scanning
accounted for 2,988 ticks in the peak sample. There were 1,403 retries,
343 batch restarts and no fair-lock fallback. This one completed run
cannot exclude future stalls.

`r320-clutch` returned to COM10 after 375 s at a 52.5 C peak. Kernel
`8271bddd5e49dffb61415e3f2928b6b83a06ff71ee957f3e6e2a4339dbb7e926`
activated SpringBoard at 111.530 s. The monitor recorded at least 2,643
confirmed flips and one successful return to GOP with direct mode still
enabled. All 85 complete post-latch hashes matched. The observed 25
GMU responses included all three levels. On a verified desktop,
gestures 320008 through 320011 delivered 89 moving intervals over 171
panel beats (62.456 fps). The longest interval was 83.33 ms. The next
frame entered the display queue 70.704 ms after the preceding latch.
Use `logs/desktop-latches.json` and `logs/interaction.json`. No
physical input was required. The previous R318 and R319 pair must not
be promoted over this scheduler fix.

R321 is the updated physical build at `r321-data16`. Its kernel is
`64d5ccf99f22be412e67c6fea745b5619888a6b028329fed8fd5e2ca3a798bde`.
Its link receipt lists 4,194,304 blocks and no shadow transport.
The host verified the physical pair, 12 rejection cases and 64 native
entry trace addresses. Native tracing ended at its timeout. No Data
write, high-block I/O or persistent restart was performed.

### R318 interactive shadow and R319 physical candidate

R318 restored the Mercury wallpaper with the large native clock moving
from 4:30 to 4:32. It presented a populated desktop. Calendar still
showed 21 on the widget and 26 on the icon. R317 had already restored
the effective unencrypted class for file descriptor queries. R318 also
supplies that value for the two poster store clients on successful
queries missing regular-file metadata on this unprotected mount.
The updater received native attribute support masks. No Swift trap
appeared during the 365 second capture. The only corpse admission was
biomed after a nonfatal active soft event. Its measured footprint was
12,585,408 bytes. No limit changed.

The R318 kernel is `3d1fe3de915973c0a856e109ffeb743e4c00888d776c30dabee9dceb468f1a76`.
The driver pack is `bea4a8186dadee7fa42d421973f956044971e869b8180541179709d78f42ebad`.
Use `r318-poster/handset/install-record.json` for both full boot readbacks,
`logs/startup.json` for timing, `logs/verified-windows.json` for frame
integrity and `logs/footprint.json` for the ledger. The capture SHA-256
is `705cf287dbe89d2953077e943715fbdf9450db80c3efac3af728d82074c408b0`.
The phone returned to COM10 on the original USB path with a peak of
51.7 C. No panic, watchdog reset or reported CDC loss was observed.
Exclude the unfinished ninth full image.

The eligible PID 1 APFS reads used four 256 KiB ranges in the existing
pool. The first check to shared cache mapping took 67.071 to 67.339 s,
versus 82.255 to 82.313 s with paired reads in R317. All 5,671 chunks
completed. The limits on hardware transfers and integrity checks stayed
in place. XNU activated SpringBoard at 110.564 s. Both poster extensions
ran, and SpringBoard opened AGX at 137.651 s. The first three pages
latched in order. At least 1,321 flips were confirmed without a reported
fallback. A 120 Hz mode does not establish continuous 120 fps production.

R319 uses the same display, clock, managed power and startup changes.
The `r319-data16` host recipe built both images for persistent 16 GiB,
checked 64 addresses and rejected twelve invalid combinations. Its
native QEMU trace timed out after recording entry evidence. The entry
verifier passed. It did not boot iOS or test physical storage. See
`preflight.log` and the Data procedure before any layout transition.

### R316 startup, display and file attributes

The R316 A pair passed the two QEMU entry cases, full paired readback
and the independent GPT and recovery comparison. The handset returned
from COM31 to COM10 on USB 1-2.2 after 337 s. The 3,074,623 byte capture
had no panic or watchdog reset and peaked at 51.7 C. The kernel SHA-256
is `caf2372c5fe0ce16667518913d67f2cce15a016108a773a77cb4237b0fcc7b83`.
Use `r316-flow/logs` and the corresponding handset receipts.

The PID 1 read path now borrows the NX789J APFS pool after each full
read. Eight work items process disjoint signed ranges. Up to four threads
join before the next read. The existing checks and failure order remain.
The host compared 50 inputs on each of four configurations. On the device
all 5,671 chunks completed and the 39 preparations covered 5,928,321,024
bytes. The mapping interval from the first check was 81.969 to 82.205 s
versus 114.198 to 114.307 s in R313. First SpringBoard evidence moved
from 158.061 to 125.612–126.215 s. Several changes shipped together.

The display staged three frames and then confirmed all 97 posts.
Slots 0, 1 and 2 each had a matching sample at latch. Five paired GOP
and MINI comparisons matched. Only the vertical contact supplied a
motion sample. The 20 moving intervals occupied 20 panel beats, followed
by 57 release intervals over 63 beats. The whole animation spanned
78 intervals over 84 beats. This is a lock interaction, not a desktop
benchmark. Both interactive requests at 834 MHz and bandwidth level 6
and all 19 other logged requests had matching GMU acknowledgements.
The last acknowledgement was 231 MHz and level 1. No physical clock
measurement was available.

The HFSX experiment removed the unencrypted class fallback from regular
files. Spotlight logged unsupported file attributes and did not repeat
the earlier trap. The clock advanced from 3:59 to 4:01 on black.
Neither Poster extension appeared. The combined wall and desktop
checker stopped at the missing SpringBoard AGX open. Eight independent
RTC samples were within 496 ms of host receipt. Battery values are
estimates. All 65 SCPQ samples had charging disabled.

Seven active soft events included biomed at 12,584,896 bytes, 1,984
bytes over its original budget. Its hardware, task and kernel page sizes
were all 4096. Liveactivitiesd and softposreaderd hit fatal inactive
limits. R317 restores effective unencrypted fd queries on this mount
and leaves unsupported file metadata absent on path queries. Its
optional `--plain-clock` selects the native non-glass SpringBoard clock
for that process launch. It does not edit user preferences.

### R313 real touch, managed cooling and EFI exclusions

`r313-map` recorded physical contacts. It omitted TCS0 control,
the vote survey and the LP0 transaction. The power owner joined the
required pack at 39.159 s with ready 0xff and dirty zero. XNU mounted
the HFSX shadow at 40.004 s and enumerated 52 app entries. The last
SMP record had ready, timer and IPI masks of 0x7f and EPSS 0xe.
ROOTIO reported no failures.

| Artifact | SHA-256 |
| --- | --- |
| boot.img | `2574d029bf8286c942d43c1970741ed9b7d31be85190ad3a6671b9753829d1b1` |
| vendor_boot.img | `3b9c0bc7f5e9bcdca4fab32fde62a5d63501852a11011140d4564d03152235ef` |
| kernel.macho | `d7a2d980ac0d64a268ff47a0a71e10d7c0b71ff24223f98af4d1ee08080948be` |
| cdc.raw | `72772c5f9ec84875bb43278ee0374498a7e894112ba6002ad47f7b71121fe416` |

At 49.580 s the kernel consumed the EFI record from 73 descriptors.
The present, complete, reserved and uncached masks were all 0xffff.
Both XNU allocation intervals matched, with no overlaps or duplicate
fragments. This proves allocation exclusion for all 16 regions.
It grants no VMID, secure-world, DMA or firmware ownership.

The user confirmed operating the phone and normal touch response.
The collector suppressed the queued gestures. Its gesture log is empty
and there are no SWIPE commands in the trace. The final delivery report
showed 62 presses, 62 lifts and zero active, pending, refused or retried
reports. Goodix reported 5376 frames with no malformed frame or reset.
The UI reached Settings and the app switcher. Retain captures privately.

The controller started at 45.1 C, stopped at 41.3 C with all state
restored and restarted at 48.2 C. The first cycle had four Hall windows
and the second had twenty. Estimates ranged from 9734 to 11924 RPM.
CPU1 confirmed supply cutoff at EDL return. Peak temperature was 52.1 C.

The last display report had 3121 completions. Ten GOP and 60 MINI
frames parsed. Four samples matched without a differing pixel. One latch
restored the original scanout. The trace ended in a one-byte fragment.
There was no panic or watchdog reset. The Spotlight updater and biomed
events remain. R314 corrects PAS status handling on the host only.

### R312 LPASS interconnect

The `r312-owner` kernel used the paired DRV2 snapshot and a temporary
request on the dedicated LP0 resource. It verified all 57 responses,
submitted two commands on TCS1 and read the corresponding active words
on TCS0. At 75.425 s the LP0 value went from zero to 0x20004001 and
back to zero. Both slots retired, the Q6 endpoint passed its check and
the reservation was released. No shared memory, ARC, VRM or DSP request
was sent. This does not establish audio playback.

| Artifact | SHA-256 |
| --- | --- |
| boot.img | `136271df07177cc184fd35584a666daae11551ebe7d725a6e29492c1b4c241ac` |
| vendor_boot.img | `691d71825cbe9ab92b398c2009016993cd5d4422d88adafdbaad7d123bd73a26` |
| kernel.macho | `8a91721c8e38074eab0f022dd024abdc1b8c756da137a8c5d756fa906eef2bc2` |
| cdc.raw | `437ba7aa4069adefb416c63c4cd48d1ff19b761d3f44aff2225c2cd2b20018e4` |

The 103 second early trial peaked at 47.5 C and returned to the same
EDL path. The handset evidence is in `handset-cdc/cdc.raw` and
`logs/early-audit.json`. Do not rerun the LP0 control for an ordinary
desktop check. Omit all three experimental TCS options.

### R310 and R311 DRV2 responses

These short trials stopped before the desktop. Each used the ordinary
shadow, the same menu, a separately linked kernel and a full 96 MiB
readback of each A-slot image. See `logs/early-audit.json`,
`handset/install-record.json` and `handset-cdc/edl.log` in each directory.
R310 returned at 51.7 C peak after 116 seconds. R311 returned at 49.0 C
peak after 101 seconds. Both retained the local owner and the 0xff mask.

| Directory | Artifact | SHA-256 |
| --- | --- | --- |
| r310-rails | boot.img | `dcb20788af16613fb99e2570d391ecb60a4a86c44795a8ce19b14fb32bad0ded` |
| r310-rails | vendor_boot.img | `a11e7027c30cbc55aa1903d9bb8a0f14446bc2ad81d21c2a7716d56075511685` |
| r310-rails | kernel.macho | `11268b7d15e10078a61d9730e15a33e90b94c17b5accd37abb2ed3a2ec8dcdff` |
| r311-votes | boot.img | `2140c29c24b0f5df59fe94f0def08d24ef45cb9b14d4d80dfbb4acc10ca9ad35` |
| r311-votes | vendor_boot.img | `9e5dbbe089a1f0d223b7e847c2b16ece9a090f748667d377857682fc6ec42ef7` |
| r311-votes | kernel.macho | `05980db28c9aecef37a55f78448805cbc4cf3b2f5136340e1e1ba7191396b6fb` |

The [TCS0 control](official-adsp-rails.md#resident-pmic-controls) used the
same slot as Goodix and retained the raw response words. R311 accepted
all three and then completed two passes over 27 addresses. All 57 early
and final responses matched. Q6 revalidated the AP endpoint and released
the DRV2 reservation. No DSP submission occurred. The 27 rows are in
`r311-votes/logs/votes.json`. The enable mask for the aggregate PMIC
controls was 0x677. The radio VRM responses were all zero.

### R309 managed cooling and regulator controls

`r309-managed` used the same seven external modules and attached the
local cooling owner after GPU readiness. All five applicable power stages
passed. At 39.159 s the combined ready mask was 0xff and the dirty mask
was zero. The charger owner remains absent. Seven CPUs reported ready,
timer and IPI masks of 0x7f. HFSX reached stage 4 at 40.826 s.

| Artifact | SHA-256 |
| --- | --- |
| boot.img | `e993a07a7a11c73c15d30791b20f5058716b41187c01ae693c3ab21691288e1e` |
| vendor_boot.img | `efc527656b23e6153c3e15a22f566faa5f4038d016a19a939003a27d338ecf68` |
| kernel.macho | `c69eb957e0c5fc07a6944e8b1256f3f4d480c3548cd0562a430abd3741d95ed5` |
| cdc.raw | `4e551df9632765d427ca49061a87da7a36fea880c234e74898c56550f1bfb880` |

The automatic controller started level 3 at 170.218 s with 45.1 C and
3737 mV. Five windows measured 10480 to 11502 RPM. At 215.765 s TSENS
fell to 41.7 C. The controller stopped with restored=1, expired=0 and
failure=0. This is one complete cycle. A second start after cooldown and
a physical power transition remain open.

At 75.579 s all eleven PMIC settings had a unique in-range match. The
six SMPS controls use peripheral 0x9b plus three times the zero-based
index and type word 0x111c. The two other columns failed the type or
range checks. The R310 source pins only the successful PPIDs and types.
The R309 enable mask reconstructed from the controls is 0x677.

The 265 second CDC record had four complete GOP and nine MINI frames.
All three comparable copies matched. It ended with a one-byte fragment
and recorded no panic or watchdog reset. The Spotlight updater, MacinTalkAUSP
and biomed produced corpse events. Only biomed had the observed nonfatal
12 MiB threshold message. Do not infer the MacinTalk cause from adjacency.

### R308 regulator observations and emergency cutoff

`r308-power` used the R307 cooling controller and a rebuilt resident driver
archive with the PMIC observer. The host ownership test exercises the new
claim, verify and release API. The power adapter still lacks a complete
physical rail backend. The seven-module driver pack remained at mask 0x7f.

| Artifact | SHA-256 |
| --- | --- |
| boot.img | `d1b204a37c5e8ae33dc467e8645fc880becbb95ef3ef965f81bdcce2316a3c8c` |
| vendor_boot.img | `70c127e7b1eee21d8a8a9a0cf43026dca6c3a5e0657b6a28dd2b75e14c6f559f` |
| kernel.macho | `cb3ba388bd0aabb4c22d5ce62199bdefc77e7bf53c2e1da21d78dc726c8d28dd` |
| cdc.raw | `d10ee3fc7583d93c3d20fb19afea0b587702c79825b8f2da6fbd4994873284ce` |

The startup observer ran for 233 seconds. HFSX reached stage 4 at 40.010 s.
The private ADSP stage succeeded and the Q6 endpoint passed revalidation
after the VREG reads. All nine Hall windows measured 9955 to 11579 RPM.
The host retained the CPU1 GPIO173 cutoff acknowledgement before the
same-path COM10 return. This verifies the emergency supply cut only.
The host decoded three GOP and seven MINI images. GOP 4 was incomplete.

At 75.525 s the PM8550 L14B control returned 0x0c80 and 0x8007. These
match the retained Goodix request. L15B returned 0x0708 and 0x8007,
L3C returned 0x04b0 and 0x8003, L6K returned 0x06f0 and 0x0007, and
L2D returned 0x0338 and 0x8003. The candidate SMPS addresses returned
an invalid identity or 0x161c with two zero words. The stable mask 0x7ef
reports repeated values only. See `logs/rail-inputs.log` for both AOP
tables. Do not infer missing votes or safe restoration values.

### R307 supervised fan and home screen

`r307-cooling` retained the R302 Q6 preparation and the R306 raw counter
wait. The controller can make one fresh snapshot after a concurrent
CPU1 publication. Invalid data, owner loss, a stale timestamp, thermal
trip and a changed USB generation still stop the fan. No collision was
counted in this run. The R306 failure remains unattributed.

| Artifact | SHA-256 |
| --- | --- |
| boot.img | `7226cb2caf12bfafb99450d74898d8746b55ed57084bfc0fcddb1be6a532d3da` |
| vendor_boot.img | `505464983c0a73d94f39a46450c33c2a6919ea781e1ec16e87c2b9f276452d0e` |
| kernel.macho | `35eb1cc4bfef2ede8c871985046af43596b595dbceee57b6a24bb06b9ab0cde3` |
| cdc.raw | `bf2c51346d543dd5f9c12cf3c6befbdb2dbeba24882d82b9756a3680863c6837` |

The 403 second trial started cooling at 47.5 C and 3737 mV. All 26
windows between 170.177 and 428.835 s measured 10468 to 11765 RPM.
The maximum gap was 123 us. The shortest accepted coverage was 496839 us.
See `logs/fan-check.json`. TSENS stayed at or above 43.2 C after start.
Natural stop at 42 C was not observed. The old EDL tool discarded
cutoff lines. Its log confirms the USB return only.

SpringBoard activated with PID 30. HFSX reached stage 4 at 39.848 s and
all 52 app entries passed. The three HID gestures ended at zero pending
and zero refused reports. GOP 6 at copy 695 shows the home screen.
Six GOP and 28 MINI frames passed, three matching samples had no differing
pixels and GOP 7 was incomplete. No panic or watchdog reset was recorded.

### R305 and R306 Hall sampling

Both automatic trials used the ordinary shadow with the same seven
resident modules, USB watchdog and CPU1 cutoff. Each has a separate
`handset/install-record.json`, `handset-cdc/record.json` and
`logs/verified-windows.json`. R305 retained five GOP and ten MINI frames.
R306 retained six and twelve. All seven paired samples matched.

* `r305-cooling` used kernel
  `a9b7a59430a442c821fa7c5a2c08beb7ffc7c1dddac13e7990fbe9eaac673f54`.
  Stage 6 ended at 175.144 s with 25 gaps and 51456 skipped us in 59339 us.
  XNU can block a thread on each 100 us IODelay.
* `r306-cooling` used kernel
  `579bb673e90db9fc094a7bb02433fcf21028db84818988e7ca4c5a0dc6c1b2e3`.
  A preemptible kernel worker waited on the 19.2 MHz physical counter.
  Automatic start occurred at 170.230 s with 47.1 C and 3737 mV. The
  four complete windows measured 10469, 11452, 11553 and 11582 RPM.
  The fifth ended at point 3960 with a maximum gap of 111 us. Supply
  and pin restoration succeeded. That point coincides with a supervision
  check. The record does not identify the cause.

### R301b to R304 peripheral and cooling runs

These builds use the R300 volatile overlay, normal menu and R272 Metal
addon. R301 was a host build. R301b, R302, R303 and R304 each have their
own QEMU result, paired readback and CDC record. The exact identities are
in `logs/pins.json` and `handset/install-record.json` under each directory.
The two 96 MiB images had full readback. The LUN4 primary GPT and
recovery_a matched before and after each install.

| Directory | Kernel SHA-256 | Result |
| --- | --- | --- |
| `r301b-adsp` | `86f4b093374c98cde64a4fc5d4f26f44ebb12194873efa4d2c4c974184f4532a` | Both metadata digests, 402 blocks and 56 loads verified. Private staging was sealed and released. |
| `r302-q6` | `ebd8bfbd1767edeb6be7037420073183f64b36db411be4f5a43723bd112cd849` | The AOSS channel acknowledged one kick after two polls. The SMP2P master passed a new check under mutex 3. |
| `r303-fan` | `9e9d6985d3f930c3d3327c22125710e22cf7c0500dbc5838fde144bab0e87cbf` | GPIO173 supplied the level 3 pulse. GPIO174 recorded 243 falling and 244 rising edges in 500115 us. Cold PMIC and pin state recovered. |
| `r304-cooling` | `d4ac3df500d60b43e8f18c616849bf648b6180fc9b9dfdfa3adffbd137d3d115` | Automatic start at 45.5 C failed. The controller restored state without timeout or register error. No rejected-window counters were recorded. |

R304 boot and vendor_boot hashes are
`1be0b1b6c841e667ebc8e66540986f8a5914915013c9173611613625e7c0fdc7`
and `0efb0f9c023a56c175025da135761075cc3b8b850e3bd1483c7d52701793dbfc`.
Its 412 second capture ended at 47.8 C peak with no panic or watchdog
reset. Seven GOP and 38 MINI frames passed. Four matching copies had
zero sampled differences. GOP 8 was incomplete. Copy 23 showed wallpaper
and the date without a large clock. Copies 467 and 768 showed the home
screen. Calendar still showed 21 in the widget and 26 on the icon.
Spotlight trapped and biomed exceeded its nonfatal 12 MiB limit.

The resident build resolves all eight ADSP bandwidth resources. DRV2
was idle and PAS advertised support. The DSP has no load request or
submitted firmware. A successful QMP handshake alone cannot qualify
Battmgr, GPR or charging. Preserve the prior
[DRV2 readback findings](official-adsp-rails.md) and the separate
[bandwidth history](official-adsp-bandwidth.md#ram40-drv2-reads-and-vote-ownership).

### R300 system services and battery display

The candidate in `r300-report/candidate` uses the ordered 152-patch source
replay with the revised exit hook at position 93. R300 incrementally
reused Resident objects and the R272 NativeMetalV2 bundle. It skipped
prelink. A clean IPSW-only build has not been demonstrated.

| Item | SHA-256 |
| --- | --- |
| boot.img | `f0b7bc3c981aa8906afca60cd348ce62faf579b0a101bc52fcb64bf8db3f360e` |
| vendor_boot.img | `850c0c97c54a69341a5dc667ece48b5fc2977b5e5cb117f724e9f4c25dac15cd` |
| kernel.macho | `8476f0d879c2afa9f33c8e53a97138459c092184003e5dc2ae9116a625f9e48c` |
| driver pack | `34a35f9909e14485a4c35eb8e3062bee13cd8a0a49310fcc82d4b19014ffe6ca` |

Both 96 MiB images passed complete readback. GPT and recovery matched.
CPU1 remained the observer. COM31 returned 50,878,654 bytes in 411 s.
Peak temperature was 50.9 C. The console ended with a one-byte fragment.
All eight GOP frames passed strict checks. Seven paired MINI comparisons
matched. Inspect `handset-cdc/gop/gop-3-copy-23.png` for the lock screen
and `gop-8-copy-873.png` for the home screen. These are software captures.
The single DIRECT trial confirmed and restored on frames 26325 and 26326.
No sustained direct scanout, panel frame rate or physical gesture is claimed.

R299 recorded three analyticsd corpse admissions. The first exit was
SIGSEGV. Frame 0 resolved to CoreFoundation at 0x1805fff94 and frame 1
to the executable at +0xb2ac4, following CFDictionaryGetValue for
IOReportChannelGroups. A missing subscription can leave the sample or
delta dictionary empty. R300 adds three real local power counters to a
public legend. Its read-only user mapping accepts only that provider and
those channels. At 177.426 s analyticsd performed operations 0, 2, 3 and
5 successfully. Addaily performed 0, 2 and 3. No analyticsd exit appeared.
Biomed had an ActiveSoft 12 MiB event. Spotlight still exited with status
0x5. Keep the R290 file-protection analysis separate.

R298 registered AppleSmartBattery but displayed Charging at phase 7.
R299 added capability signaling and filtered a one-code BCL fluctuation.
The raw Apple property still advertised the plug. R300 keeps the physical
plug under NX769JUSBPresent and publishes effective power separately. The
white icon agrees with the disabled charger on this run. Charge state on
a real charging supply still needs measurement. The capacity curve is a
local estimate. Never use it to drive charging or claim a calibrated gauge.

R298 through R300 found AP/ADSP mask 0xc, no inbound slave, a unique
cold layout at 0x19f000 and AP/MPSS mask 6 at 0xe7000. Both uncached
lengths were 0x4060. Command DB returned CX 0x30030, MX 0x30040 and XO
0x300d0. WCN resource mask was 0xff. The paired GCC and pin samples had
PCIe off mask 0x3f, UART SE 0x80004000, GPIO mux and OE zero, inputs 0x60
and output latches zero. These are initial conditions, not ownership.

### R296 and R297 time

The R295 lock date was the kernel version floor of December 21. The
NX769J live FDT identifies a PMK8550 RTC at SID0 offset 0x6100. The Mu
null clock returns 2019. R296 found APID 51 and a live seconds counter.
Its host collector disconnected after 22,198 bytes and resumed the same
boot. The semicolon after ISB suppressed MRS in Darwin assembly. Exclude
the R296 ticks and the backlog. For samples 12, 24 and 36 the XNU trace
and host intervals agreed within 2 ms. See `r296-clock/logs/trace-reference.json`.
Use this handset's private calibration only while its counter is continuous.

R297 corrected both instructions and verifies the key object. The raw
counter advanced from 172795 at calibration to 173461 at boot. All six
calendar differences against host receipt were below 460 ms. The lock
date matched UTC on December 26. Local collection crossed midnight in
Asia/Shanghai. A counter reset or another handset needs new calibration.

### R295 ordinary shadow and R295b file reader

The control used kernel `59db467f3345ae18130bf51385ef0ab8ce4d6a1e17a740b035d6c7b05c985e06`.
R295b used `20633210ac5f5e088b5b540d22a6d8fe863fdbe2bd3020abfd32fa6b466435d6`.
The intermediate `r295-reader` image was host-only. The two handset
runs used the same shadow, app aliases, CPU cap, addon, gestures and
disabled display voting. Neither used explicit D. Both showed wallpaper
and populated icons, with 11 presses and 11 lifts each. The first
horizontal post-contact stores were 97.372 and 24.805 ms. In-contact
stores were 13/19/20/19 and 19/19/19/20 on the control and 14/18/22/18
and 20/18/21/18 on R295b. These individual samples do not isolate a speedup.

R295b validated two normal HFS opens, 44 fetches and 2,810,448 bytes
against logical SHA-256 values. Both reads beyond EOF returned no data.
The test used PID 1. No ordinary desktop request reached those callbacks.
Do not attribute wallpaper recovery to the decoder. The R295b GOP 12
transfer was incomplete. Both runs returned to EDL with no panic or
watchdog record. All six Data chunks matched R291b afterward. The new
rollback and guarded host rehearsal are documented in the Data procedure.

## Historical stop on 2026-12-26

R293 regressed on a volatile shadow. The R291b restore verified both
readbacks without a reset. R294 remained a host study.

### Recovery boundary

Keep the current pair in `D:/Unixnu-build/out/r291b-event/candidate`.
Its installation record after the failed comparison is
`r293-attributes/restore-r291b/install-record.json` under the same output root.
The physical HFSX and both previously archived registries are in use.
All three one-time moves have run. Do not rerun a migration, reformat a
volume, alter GPT, or write the guard, APFS OwnerData, tail or Android data.
R292 stopped before the volume backup pass. Only the later R295
survey completed all three passes.

The subsequent host rotation retained R291b and R293 boot records and
the two distinct Data states from R290 and R291b/R293. Older per-run
backup and readback binaries were retired. The [progress index](NX769J-24A446-PROGRESS.md)
documents the independent recovery materials. Earlier readback claims
describe the tests performed at the time.

### R293 negative result

The shadow kernel was
`b1832c924499f527c701487b9b5ef0a8f7162ecd30e278710ffed94a5cede06f`.
It used the alias application view, a read-only HFSX base, a 1 GiB volatile
overlay and the explicit D experiment. R291b used ordinary writable HFSX.
Both used the same R272 NativeMetalV2 addon. This comparison changed both
mount mode and attribute handling. It cannot isolate one cause.

The 610 s COM31 run returned to COM10 on 1-2.2 with 26,806,050 bytes and a
57.1 C peak. The trace had 817 staging rows and 3,452 final PRESENT
completions. Twelve GOP and 72 MINI images were complete. One MINI was
dropped. All five paired comparisons matched. The desktop had a black
background and a blank calendar widget. No panic, watchdog reset or type 76
was observed. The audit counted six corpse admissions and two failures.
The exit of lsd at 167.633 s followed an InactiveHard 12 MiB event.
Deviceaccessd reached InactiveHard 6 MiB at 408.726 s.

R291b logged CollectionsPoster at 176.991 s, PNG open at 177.326 s and
ClockPosterExtension at 177.922 s. R293 logged PosterBoard activity but
neither extension execution marker. Its first recorded unregistered
decmpfs type 16 and 15 accesses and error 45 began at 172.199 s, after the
lsd exit. The filenames and callers were private. No trace ties these
accesses to the missing wallpaper or proves a fix for the Spotlight trap.
Treat R293 as a failed experiment. Keep its attribute option disabled.

### R294 host investigation

The isolated callback test exercised ten compressed files, 346 pieces and
1,280 randomized vector slices in normal, ASan/UBSan and TSan runs. Two
object builds and a C decoder harness do not establish the behavior of the
linked kernel, the arm64 decoder, real vnode locking or page-in. The study
used R293 build recipes. Rebuild on an ordinary shadow without the R293
attribute option before any comparison. Review the mount pointer, error
mapping at the HFS page-in boundary, retry after registration rollback,
EOF handling before the UBC copy and the no-conversion rule. Exercise
failure paths before preparing an image.

For the next controlled comparison keep the same shadow base, namespace,
addon and gesture sequence on both sides. Change only the tested reader.
Correlate file identity, compression type, caller, read result and first
visible Poster frame. Preserve the full physical HFSX digest. Require
candidate-specific module tests, image checks, recovery copies and readback,
then a same-path CDC run and direct panel observation. Keep CPU copy and
the existing one-shot probe until sustained synchronization is proven.

## Active plan and acceptance

Follow NX789J's source port plan, PROJECT checks, issue tracker T43 to
T63 and T106 to T121, storage audit and T121 scanout notes. Use R89 for
the NX769J implementation comparison. Keep the R89 fileset build separate.
Use the 24A446 D94AP ABI and NativeMetalV2 throughout.

| Stage | Work and exit evidence |
| --- | --- |
| 0 | Retain the last readback pair, Android action, early CDC and crash recovery. Compare ordered source replay, objects and link manifests. Close remaining cache differences in an isolated build. |
| 1 | Reconcile EFI donations, holes, reserved ranges, boot arguments, pmap, outside pages and stress. Validate CPU0 storage isolation and CPU1 observation before seven-core XNU and gated EPSS. Retest read-only ROOTIO, DPU, USB and thermal stops. |
| 2b, active | Preserve the verified 3 GiB HFSX volume and both main-store archives. Verify native journal replay, settings, cold restart consistency and all SQLite sidecars. Keep R255 independent. |
| 2b, growth | Recover the original upper 16 GiB offline. Qualify the current desktop on HFSX before migrating the old stores. Require capacity, high block write and readback, clean and interrupted restarts, SQLite, preferences and an intact signed root before accepting growth. |
| 2 and 2a, current | Time UEFI, XNU, launchd, SpringBoard and interactive desktop separately. Diagnose service exits, VA pressure, Poster, glass, input and pacing. Verify producer retirement and scanout ownership during matched motion before sustained DIRECT and display voting. |
| 3 | Qualify connectivity, audio, vibration and baseband before camera and video. |
| 4 | Rebuild from the original 24A446 IPSW and pinned sources, record hashes and repeat the device tests without cached payload dependencies. |

## R291b ordinary restart and R292 offline recovery, 2026-12-26

R291b used kernel `7640fa09c5d608bef02d0150d1b239477a50c1ca9392334f8865d7c6c6bc877f`.
Both A images matched readback. The 610 s COM31 capture on USB 1-2.2
returned to COM10 with 77,973,195 bytes and a 60.6 C peak. The first PID 1
check to the 39th preparation took 113.501 s. All 5,671 tasks completed.
The 188.107 s MINI showed wallpaper and the date but no large clock.
The ordinary HFSX restart retained both archives, all 52 staged paths
and the layout. The recovered store was inode 53739. The companion
retained its R288 identity and hash. SQLite passed 244 of 246 checks.
The two unavailable tokenizers affected 2 of 117 nonempty WAL checks.

The event client returned success for selectors 40, 36, 38 and 41.
No delivery or threshold wait was demonstrated. Backboardd used selectors
43 and 58. The 24A446 transaction list is still incomplete. The one-shot
probe latched and restored across frames 24934 and 24935. Contact stores
were 12/19/20/18 and 21/18/20/18. The first post-contact swap reached
staging at 93.069 ms. The 698 paired samples lacked TL w rows. The last
report had 3,661 completions. Eleven GOP and 81 MINI frames were complete.
GOP 12 was incomplete. Both matched comparisons had zero differing pixels.
The updater stack matched R290 at all 16 unslid addresses. No type 76,
panic or watchdog reset appeared.

R292 was an offline legacy recovery study. The reconstructed APFS container
and volume passed `fsck_apfs -n` at checkpoint 14. A separate read-only
mount found 49 regular files, 170 directories, one symbolic link and one
entry with an ACL. Source SHA-256 was unchanged after both operations.
The current live tail, the separate 20 GiB OwnerData start and the 19 GiB
guard remain reserved. No expanded write grant was installed.

## R289 ordinary restart and R290 startup comparison, 2026-12-26

R289 used kernel `a115b774fa6a1b76832b3e53e609f02a0ab0990feb4ffe2124cb878e87f98cee`.
R290 used `a9668b683f86fadde0c906f715bbc7926f5e9bdb6a629126adfa938ef294dd6c`.
Both kept the ordinary physical HFSX profile. Neither contains the one-time
rename or its source digest. Each had independent A-pair backup and full
readback. Both returned from COM31 to COM10 on USB 1-2.2 after 610 s.

| Observation | R289 | R290 |
| --- | ---: | ---: |
| Data stage 4 (s) | 39.301 | 39.190 |
| First PID 1 check to preparation 38 (s) | 123.988 | 100.957 |
| Compressed tail (s) | 12.105 | 11.850 |
| First check to preparation 39 (s) | 136.093 | 112.806 |
| Untimed mapping line bracket (s) | 175.422 to 175.704 | 152.020 to 152.072 |
| First observed SpringBoard bracket (s) | 179.008 to 179.456 | 155.514 to 156.152 |
| First logo copy (s) | 183.746 | 160.392 |
| First retained wallpaper MINI (s) | 209.488 | 187.571 |
| Populated main screen after scripted unlock (s) | 348.647 | 353.632 |
| Staging stores in four 400 ms contacts | 14/19/23/18 | 15/18/20/18 |
| Staging stores in four repeated contacts | 19/18/21/19 | 18/20/22/17 |
| Paired c/s samples | 803 | 710 |
| Peak temperature (C) | 57.1 | 59.4 |
| CDC bytes | 83,697,565 | 83,421,546 |

Each mapping interval had 39 ordered preparations covering 5,928,321,024
bytes with 5,671 completed tasks. R290 split eligible PID 1 plain APFS
reads using the existing pool. It also corrected the root device capability
queries. The three spec_open SSD fields in mount order changed from 0/0/1
to 1/1/1. The measured 23.287 s difference applies to this combined
comparison. Unlock depends on the host action time. Neither the logo nor
an idle PRESENT sample measures the first interactive frame.

Both single probes confirmed and restored. R289 produced 12 GOP and 80
MINI frames. Three MINI transfers were incomplete. R290 rejected GOP 12
at row 2037 for a CRC mismatch. The strict decoder failed and the separate
replay excluded that entire frame. Eleven GOP and 80 MINI frames survived.
Four R289 and five R290 matched samples had zero differing pixels. R290
ended in a one-byte fragment. No full panel capture was available.

Both runs observed one Spotlight updater corpse. The R290 diagnostic
captured 16 frames at 190.602 s. With cache slide 0x27d8000, the call
at 0x20910a494 leads to the Swift assertion at UpdaterDaemon.swift line
924 about the DocumentProcessing directory's protection class. The
unmarked probe requested no explicit protection. The code compares its
nonempty result to CompleteUntilFirstUserAuthentication. The exact returned
string was not logged. The HFS build disables CONFIG_PROTECT. The mount
has no MNT_CPROTECT flag and the existing VFS fallback can return D.
Do not advertise class C without real key and data protection support.
Track this separately from the later corpse notification error.

## R288 physical registry migration, 2026-12-26

The one-time kernel was
`a0c41b78ce68d5932197b37a4fb9308783f5939e624477d1cb2e749cff163309`.
Do not reinstall it. The R289 ordinary candidate omits the recovery input
and the archive entry point. Both use the same R272 NativeMetal V2 pair,
same-volume app aliases, seven XNU CPUs and CPU 1 for the observer.
The R287 read experiment stayed outside this comparison.

The R288 install receipt records full A-pair backups and matching readback
with unchanged GPT and recovery. The 610 s CDC capture contained 91,575,698
bytes on COM31 and returned to COM10 on USB 1-2.2. The peak was 58.3 C.
The parser found a one-byte trailing fragment and no drop markers, panic
or watchdog reset. HFSX mounted at 39.033 s. APPNS accepted 219 plus 52
applications and APPDIR checked Safari. The exclusive archive reported
success at 39.339 s. Data reached stage 4 at 39.831 s. Personal 1000
registered at 179.406 s. From the first PID 1 shared-region check the
first 38 preparations took 125.487 s and the compressed tail 12.051 s.
The untimed dyld mapping line falls between 177.396 and 177.663 s.

The first observed calls for IOSurface operations 9, 10, 54, 8 and 11 all
returned success. At 244.829 s the single slot probe latched and restored
on frames 26153 and 26154. CPU copy remained the normal path. The first
retained wallpaper preceded the observed extension launches. The large
time digits were absent. MINI 31 at 351.344 s showed a populated desktop
after the scripted unlock. The two horizontal sets had 11/16/18/17 and
16/16/17/19 staging stores per 400 ms contact. The first contact waited
110,686 us for its first store despite zero reported cold compiles.
The 982 paired samples had no TL w records. Twelve GOP and 99 MINI images
survived. Two MINI transfers were incomplete and both matched GOP checks
had zero differing pixels. These are staging observations. No physical
panel capture was available.

The last report had 12,721 completions. The Spotlight updater and linkd
each produced one corpse and one later notification failure. Only linkd
had a reported nonfatal ActiveSoft limit of 14 MB. The HFSX readback
`6b6f9e0e6fa5f9d8de92c1834093ea06c6573b50c149905ae8295599b6b679c2`
had a pending journal. Replayed copies of R288 and R289 passed filesystem
checks. Both original archives, the 52 staged paths in the independent
main store and the icon layout survived the ordinary restart. See
`NX769J-DATA-PROVISION.md` for the control image discrepancy and remaining
database checks.

## R285 and R286 display review, 2026-12-26

R285 used kernel `3a034769796ee91a83da92cac7bb225023ea6e6738890af32862ec26a7fb50f6`
and the R272 NativeMetal V2 pair. Both A images passed full readback.
The 610 s capture at `r285-latch/handset-cdc` recorded 96,937,102 bytes
on COM31, peaked at 57.9 C and returned to COM10 on USB 1-2.2. The six
Data chunks, journal and volume hash matched R281. Physical Data stayed
read-only. The 219 native and 52 staged applications passed the directory
check and the shadow recovery returned zero. First nonzero PRESENT was
at 189.105 s. Wallpaper PNG and CAML reads were at 246.285 and 246.475 s.
The lock screen still lacked large time digits after wallpaper composition.

The staging preview reached a populated desktop. Four 400 ms horizontal
contacts had 18, 19, 19 and 19 stores. The largest within-contact gaps
were 74,162, 60,913, 64,081 and 59,334 us. There was no repeat set.
The last cost report showed 75 queries and zero cold compiles. All 646
sampled retirements paired. No TL w samples were available. The final
PRESENT row had 19,958 completions. The 120 Hz panel field does not
measure dynamic frame rate. Twelve GOP frames and 99 MINI frames survived
with two incomplete MINI transfers. One matched comparison had zero
pixel differences. The two corpses concerned linkd and the Spotlight
knowledge updater. There was no observed panic, watchdog reset or type 76.

R285 declined the single probe before posting. The old message could
represent several conditions. R286 removed a duplicate one-shot check
and kept all preconditions inside the bounded post loop. Host tests
exercise transient failures, persistent rejection and late restore.
R286 was a build and handoff check only. The next pair also corrects the
explicit bridged-key removal case and recompiles both IOSurface users.

## R284 shadow replay milestone, 2026-12-26

R284 is a pure shadow-isolated replay against the R281 physical baseline. Its
record reports 91,462,658 captured bytes and a peak temperature of 56.0 C.
The final readback reports a full Data readback and a shadow base unchanged
versus R281. This is an offline memory archive success. Physical persistence
remains unresolved.

The run recorded 12 complete GOP images and 98 MINI images. MINI sequence 21
is absent from the retained staging sequence. The archive compare found one
zero-difference match. MINI 33 showed a populated desktop at 366.930 s.
The lock-screen captures lack the large time digits. No physical display
window was captured.

R284 mounted HFSX at 39.630343 s, checked the full APFS ID
`0x0fffffff000874fd` at 39.631584 s, reused preboot at 39.651372 s and
reported `APPDIR bundles=52 info=1 pages=9 status=0` at 39.654566 s. LS
shadow became ready with apps 0 at 39.797771 s. Data stage 4 reported status 0
at 40.204917 s, persona became native-ready at 40.240536 s, and the first
PREG row was at 180.779330 s. The first non-zero PRESENT row was at
189.039524 s. Wallpaper PNG and CAML reads occurred at 248.862482 s and
249.142137 s.

The home, unlock, close, desktop and repeat actions ended at 281.458 s,
303.846 s, 328.782 s, 444.044 s and 496.775 s. These are staged gesture and
copy observations. They do not establish physical panel output or a clean
interactive desktop. R284 remains a shadow replay record.

## R282 and R283 read-only namespace milestones, 2026-12-26

R282 and R283 read the R281 physical Data baseline without changing the LS
policy. R282 completed a 64,313,150-byte capture with a 58.3 C peak. It
recorded nine complete GOP images, 52 MINI images and one zero-difference
match. The captured desktop evidence shows only two visible icons. No
physical display window was captured. R282's home, unlock, close, desktop and
repeat actions ended at 271.479 s, 324.325 s, 351.142 s, 442.604 s and
512.944 s respectively. These are staging observations and do not identify a
device, USB or host error source. The retained full-frame index begins with
`09-378974ms.png`, which is a lock-screen wallpaper sample. Retained two-icon
MINI evidence includes `51-389849ms.png` and the latest `53-549362ms.png`.

R283 completed a 63,897,538-byte read-only capture with a 57.1 C peak. It
also shows only two visible icons in the captured desktop evidence. It has
nine GOP images, 52 MINI images and two matched zero-difference windows.
Neither run changes the LS policy or qualifies a physical display result.
Its retained full-frame index begins with `09-379232ms.png`, and its retained
two-icon MINI evidence includes `50-379848ms.png` and the latest
`52-540547ms.png`. These retained indices are staging snapshots, not proof of
the first interactive desktop.

The first R283 Data snapshot is under
`C:/Users/Alivn/AppData/Local/UniXNU/NX769J-24A446/r283-namespace/var-read`.
It differs from the R281 snapshot by seven pages and 17 bytes. Its full
snapshot hash is
`fb8ed1d269fd798420e4c8bf6418222855084eca6b41de23806e72fbca7a9321`.
The compare report identifies page indexes 58375, 65277, 74289, 74293, 95968,
98321 and 159764. The differing byte offsets within those pages are
96,100,104,108 at page 58375, 64,120 at 65277, 192 at 74289, 96,100 at
74293, 2588 at 95968, 536,540,544,548,640,660 at 98321 and 100 at 159764.
This is a snapshot comparison result. It does not identify the writer or
attribute the bytes to a device, USB or host fault.
The independent `verify-var` read has hash
`2288ec2b60bff8eddce5c1826feb5aa32286a04ef224e08ed215d3c26a880342`,
which matches R281's complete six-chunk snapshot, GPT and root header. The
verify-var checker reports a full readback pass. The finalized `confirm-var`
read has the same hash and chunk digests as R281, R282 and `verify-var`, and
its full six-chunk checker also passes. The first `fb8e...` read remains the
different snapshot. It is not a rollback source and must not be called the
first successful snapshot.

R282 and R283 remain read-only namespace and regression evidence. They do not
locate a device, USB or host fault source and do not establish ordinary
restart persistence.

## R280 and R281 LS milestones, 2026-12-26

R280 was the one-time physical LS archive and rebuild run. Its offline review
found the original archive exact with file ID and digest verified at
10,080,256 bytes. The rebuilt main store contained all 52 staged paths with
new content and a new file identity. The SystemDataOnly companion also
contained 52 paths, but its digest and file identity differed from the
original. The IconState layout stayed at two pages, eight items and four dock
items. The offline review recovered 52 paths and verified the archive, but the
overall sample remained unverified because the live session inode differed
and the live Personal count was one while the archive count was zero.

R280's SQLite review had 243 successful checks out of 245, with two missing
tokenizer cases. WAL review had 116 eligible nonempty cases and 114 successful
checks. The R280 device run mounted HFSX at 38.690401 s, reached Data stage 4
at 39.126069 s, reached persona ready at 39.143007 s, and reached the first
PREG row at 179.300629 s. Its first non-zero PRESENT row was at 188.884211 s.
The first complete home-screen image in the 390 to 500 second window was
MINI 42 at about 397.044 s. The run recorded 12 GOP images, 98 MINI images,
three zero-difference matches and eight horizontal contacts. No physical
display window was captured.

R281 is the ordinary-reboot regression of that state. Its offline review still
found the original archive exact and verified. The new main store had zero
staged paths and a changed digest and file identity. The SystemDataOnly
companion retained all 52 staged paths, with its digest and file identity
different from the archive. The two-page, eight-item, four-dock IconState
layout was unchanged. The review therefore shows the 52 paths in the
companion but does not show them registered in the main store.

R281 had 241 successful SQLite checks out of 243, with two missing tokenizer
cases. Its WAL review had 114 eligible nonempty cases and 112 successful
checks. The live session remained distinct with one Personal entry and did
not match the archive session. The overall offline review remains
unverified.

R281 ordinary-boot timing reached HFSX mount at 38.697641 s, Data stage 4 at
39.034892 s, persona ready at 39.051828 s, launchd unnest at 174.676665 s and
the first PREG row at 176.572666 s. The first non-zero PRESENT row was at
189.052572 s. It produced nine GOP images and 52 MINI images with one matched
zero-difference window. The first desktop contact had two copies and a
315.814 ms first-copy delay. The other three contacts in that set ranged from
22.45 to 29.95 copies per second. The repeat set ranged from 14.98 to 29.94
copies per second. These are staging observations only. R281 is not an
ordinary-reboot pass and does not establish physical panel output or a
persisted registered app view.

R281 data is complete for this comparison. No later R281 conclusion should be
inferred from the R280 archive rebuild alone.

## R271 to R276 resident desktop, 2026-12-26

**R273 is the last captured home screen with the staged apps present.
R274 retained the wallpaper and shader cache but lost the staged app
registrations. R275 stayed on the host. R276 tests cold file-ID lookup
against a volatile view of the R274 Data volume.**

All paths below are relative to `D:/Unixnu-build/out/`. These incremental
24A446 builds use the working tree identified above. R272 through R276
retain the R272 NativeMetalV2 addon. Each installed pair has a
`handset/install-record.json`. The two 96 MiB images in `handset/backup/`
and `handset/readback/` match the recorded hashes. Both readbacks match
the candidates. Primary GPT and `recovery_a` matched before and after each
installation. Preserve each pair with its own `candidate/manifest.json`.

### R271 to R274 handset captures

Each `handset-cdc/record.json` records a complete interval on COM31 and
return to COM10 at USB location `1-2.2`. The hashes cover
`handset-cdc/cdc.raw`. Completion describes collection only.

| Directory | Bytes | Peak °C | CDC SHA-256 |
| --- | ---: | ---: | --- |
| `r271-flow` | 79,827,475 | 52.1 | `c8ba02f91f6a69efdee4cf9073ac19b2c71585a861ed36a1d5b4b09d5ad0f250` |
| `r272-cost` | 80,265,493 | 52.5 | `9c023d77c231df4ef223daf92e7ae03ec07f4384e82578a13218abe2fe3c512c` |
| `r273-archive` | 79,798,843 | 53.2 | `91c538500dcf1177ab0a49f906e22996e49935c54335c29845182d8768df2035` |
| `r274-native` | 63,685,234 | 54.8 | `ee539697b46855c791078fe6855d4db205e2981427796c46fc297bc7f2a8785e` |

Times are seconds on the kernel log clock. `SpringBoard activation pid=29`
identifies a process. Only R272 has a separate timestamp on that line.
Ranges below give the adjacent timestamped records in the byte stream.
The launchd columns mark the exec attempt and the first logged shared
region unnest. They do not time a single service call. MINI samples show
staging pixels. First interactive desktop time remains unmeasured.

| Run | /sbin/launchd | launchd[1] unnest | SpringBoard activation | First GOP logo | First MINI clock | First MINI wallpaper |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R271 | 30.682822 | 235.385701 | 237.364950–237.947951 | 240.278 | 305.074 | 313.167 |
| R272 | 39.020316 | 236.554381 | 239.045321 | 241.161 | 307.378 | 315.992 |
| R273 | 39.047447 | 244.295139 | 246.493004–247.117229 | 249.428 | 316.133 | 324.268 |
| R274 | 39.092538 | 245.398571 | 247.737922–248.121696 | 250.480 | No separate clock-only sample | 269.949 |

R272 and R273 spent 197.534 and 205.248 seconds between the launchd
markers. The preceding ROOTIO samples at 233.751 and 243.832 seconds
reported 1,333,375 and 1,337,004 blocks. Cumulative reads took 4.462
and 4.495 seconds, and block verification took 57.890 and 60.213 seconds.
Parallel workers overlap. The signature scan also reads through this path
before checking 16 KiB blocks and deriving 4 KiB digests. Its separate
cost was unavailable on these runs. No observed wait establishes the
NX789J 240-second configd timeout here.

The later gap between consecutive COST samples lasted 53.643 seconds
on R272 (241.468275 to 295.111064) and 53.921 seconds on R273
(249.426410 to 303.347574). Both endpoints had `q=7 cold=0 compile=0`.
The first cold samples appeared at 301.230898 and 309.634215 seconds.
R272 logged CollectionsPoster at 306.539442, the floating asset read at
306.871458, the CAML read at 306.986485 and ClockPosterExtension at
306.990865. The cumulative compilation time spans other work. On R274
the first two COST samples were 8.981 seconds apart. The app set changed
and CDC lost records, so this difference cannot qualify a speedup.

### Presentation, motion and service health

R271 to R273 have `logs/final-review.out`, `logs/verified-windows.json`
and `handset-cdc/gop/index.json`. The live full frames and their staging
thumbnails are in `handset-cdc/live/` and `handset-cdc/live/mini/` respectively.
Every matched copy below had zero pixel differences on the sampled grid.

| Run | Complete GOP | Incomplete GOP | Decoded MINI | Bad rows | Dropped MINI | Matched copies |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R271 | 11 | 1 | 74 | 0 | 1 | 5 |
| R272 | 12 | 0 | 78 | 0 | 0 | 5 |
| R273 | 12 | 0 | 77 | 0 | 0 | 4 |

R271 ends at MINI sequence 75 with 74 PNGs. R272 MINI 1, 2 and 3 all
show the logo. On R272 the first horizontal contact delivered two staging
copies. A 612,496 µs selector gap overlapped 590,718 µs of cold compilation
in a 703,715 µs sample. R273 delivered 14 copies during the corresponding
contact. See `logs/frame-cost.json`, `logs/motion.json` and `logs/swaps.json` in
R272 and R273. Each of the four runs logged one DIRECT latch and restore.
Sustained direct scanout, physical panel cadence and tear-free motion
remain open. The reported 120 Hz panel setting is separate from delivery.

R274 logged 41 `NX769J EARLY dropped=` records. Preview 3 failed CRC at
row 1634 and stopped the normal comparison. See `logs/compare.log` and
`logs/final-review.err`. The live decoder saved two full frames.
The separate `handset-cdc/verified-live/` pass recovered eight complete
full frames through sequence 9 and 49 MINI images through sequence 50,
with one incomplete full frame, one bad MINI row and one dropped MINI.
The last staging thumbnail at 481.523 seconds shows Settings and Phone
on the wallpaper. CDC continued to 646.098 seconds. Later screen content
and a matched motion comparison remain unverified.

The last ROOTIO reports for R271 through R274 recorded 66,989, 66,830,
67,071 and 41,440 requests respectively, all with zero recorded failures.
The `logs/audit_r*_final.json` reports count zero explicit process-crash
messages. Each run allowed a linkd corpse. R274 also allowed one for
spotlightknowledged.updater. Each later logged an `EXC_CORPSE_NOTIFY`
delivery error 5. Service stability remains open.

### Persistent Data and app registration

Preserve the six chunks and `var-read/snapshot.json` for each 3 GiB HFSX
image. R271 and R272 used volatile shadow writes. Both matched R260.
The next two physical snapshots had pending journals. On private macOS
work copies, replay and filesystem checks completed with clean journals
and unchanged source hashes.

| Frozen Data | SHA-256 |
| --- | --- |
| R260, R271 and R272 | `7cecdb3916d610edcd5a0d97e6f3c8b801d3121931ee1dc5337bd52614e2789c` |
| R273 | `80bb569c1c332c7f03e5869aa4eee874b23f0e6d8a443d1d25e5bd797eff3866` |
| R274 | `41bc06f5d1c63146e3a174abf7d101baafa04eb7f24912d1e0af92cffd9ff494` |

R273 `persistent-archive` saved the original manifest as
`keybags/.nx769j-persona.kb` and logged `archive state=await-native status=0`.
R274 `persistent` omitted the archive hook and replayed nxvar from 2,883,584
to 5,505,024. Both reviews found the original archive intact with zero
Personal entries and a distinct live `persona.kb` with one foreground
Personal entry. The `usersession.kb` bytes matched the pin. Only its inode
changed among the compared fields. The strict session check and overall
`verified` flag remain false.

- `r273-archive/logs/mac-review.json` and `logs/r273-recheck.json` report
  240 of 243 SQLite checks successful initially. The one `cannot_open`
  case passed on retry. Two `missing_tokenizer` cases remained unresolved.
- `r274-native/logs/mac-review.json` reports 239 of 241 SQLite checks
  successful, including 122 of 124 nonempty WAL cases. Two checks still
  need the missing tokenizer. The 12 successful WAL samples in
  `logs/mac-apps.json` cover only a subset.
- Valid NMIR3 records grew from 7 to 131 to 165. R273 preserved all
  seven earlier keys and contents and added 124. R274 preserved 131
  identical keys and contents and added 34. Compositor records grew from
  76 to 110 across the two physical boots.
- `r274-native/logs/mac-apps.json` compares the replayed copies against
  the 52 staged bundles on the sealed 24A446 root. The main LaunchServices
  store lost all 52 length-prefixed application paths. The SystemDataOnly
  copy retained 52 of 52 on both runs. Spotlight's InstalledApps list
  shrank from 46 to 4. The two-page, four-dock-item IconState file remained
  byte-identical. The path inventory measures stored strings. The exact
  cause of the registration loss still needs a cold lookup test.

### R275 and R276 host checks and rollback

`r275-start` is an unflashed physical-transport build. It adds ROOTVOL
and CS4K samples to the five-second ROOTIO reporting window and honors
kernel-space `IO_NOCACHE` reads on the read-only APFS provider. This keeps
ordinary UBC reads, page-in and all signature and root checks intact.
CS4K read time includes nested root I/O. Compare adjacent deltas without
adding these counters. See `normal-audit.log`.

`r276-cold` uses a volatile HFSX shadow over the frozen R274 state.
It rebuilds APFS, ShengUfs, bindfs and exec, retaining the audited GPU and
display objects. A cold VGET validates the parent entry for directories
and single-link regular files. The sealed bindfs union retries a missing
cached parent through read-only APFS. COLDAPP transmits the low 32-bit probe
value 554237 before resolving its name. The complete APFS file ID is
`0x0fffffff000874fd`. Earlier app checks looked up names first. The shadow
transport audit excludes physical write entry points.
See `shadow-audit.log`, `logs/path.s` and `logs/transport.list`.

| Run | Discovery passed / skipped | WSL passed / skipped | Windows passed / skipped | Sanitizer tests passed |
| --- | ---: | ---: | ---: | ---: |
| R275 | 972 / 62 | 293 / 1 | 217 / 8 | 81 |
| R276 | 974 / 62 | 295 / 1 | 219 / 8 | 83 |

See `logs/discovery-full.log`, `host.log`, `win-retest.log` and
`sanitizer.log`. Both candidates passed `pair.log` and the candidate-specific
`cpu-contract` and `native-xnu` EL1 cases in `qemu-data/result.json`.
R276 has matching A-slot readbacks. Handset acceptance requires a cold
ID/name match, a populated home screen, complete capture and a new
six-chunk comparison against R274. A shadow boot cannot qualify persistent
writes or repair the physical app registry.

Keep R274 as the last ordinary persistent pair with a known registration
defect. Restoring boot images alone leaves Data unchanged. Do not rerun
R273's one-time archive or restore an older Data snapshot as a routine
rollback. Keep R272's original shadow comparison, R270, R268b and the
independent R255 and R89 recovery paths. R269b remains a failed comparison.

## R277, R277b and R277c milestones, 2026-12-26

R277 and R277b are host-only iterations. Each completed the 309-test host
suite and the 1049-test discovery suite with 62 skips. Both reported `SHADOW
OK`. Neither has a `handset-cdc` capture, so they do not establish device
startup, display, corpse, or persistence behavior.

R277c is the first handset run in this series. Its verified install record
contains matching A-slot readbacks and unchanged GPT before and after the
boot-slot writes. The six readback chunks match the R274 Data snapshot
`41bc06f5d1c63146e3a174abf7d101baafa04eb7f24912d1e0af92cffd9ff494`.
The snapshot has no writes and a pending HFSX journal. The final review says
the shadow base is unchanged versus R274. This revalidates the same 3 GiB
Data state. It does not qualify physical Data persistence.

The R277c startup markers are as follows.

| Event | Device time or value |
| --- | --- |
| HFSX mounted | 38.687811 s |
| COLDAPP full APFS DREC ID match | 38.689618 s, `0x0fffffff000874fd` |
| HFSX preboot reuse | 38.704065 s, status 0 |
| LS shadow ready | 38.825296 s, apps 0, status 0 |
| Data stage 4 | 39.052154 s, status 0 |
| Persona ready | 39.064000 s |
| First dyld `check_np` rows | 39.075452 s and 39.089226 s |
| Launchd DYLD unnest | 175.701592 s |
| First PREG row | 177.432508 s |
| Last uid 501 PREG row | 177.439053 s |

The dyld `errno 12` line after the two `check_np` rows is un-timestamped.
The raw console also contains an un-timestamped launchd notice that the
`/private/preboot` roots-installed cookie is absent. These records do not
prove that the later shared-region mapping completed at the first check.

The first rendered wallpaper sample is MINI 4 at 246.099 s. The first actual
home-screen frame in the 390 to 500 second window is MINI 38 at 414.923 s.
It shows the full wallpaper with the staged home icons and dock, rather than
the two-icon frame seen in R276. The archive contains 12 complete GOP images
and 91 MINI images. Two matched GOP windows have `diff=0`. There are 990
staging rows and 990 matched swaps. No physical display window or latch row
was captured, so panel output and measured refresh remain unqualified.

The first desktop contact set, 277008 through 277011, recorded 44.91 to
49.87 copies per second with first copies at 35.957 to 55.291 ms. The repeat
set, 277013 through 277016, recorded 42.45 to 49.99 copies per second with
first copies at 39.137 to 78.171 ms. These are staging and swap observations.
They do not establish physical panel cadence or tear-free scanout.

R277c recorded two allowed corpse events. `spotlightknowledged.updater[268]`
was allowed at 234.456547 s and `linkd[279]` was allowed at 334.442850 s.
The linkd corpse was tied to a non-fatal `ActiveSoft 14 MB` limit. Both
corpse records were later released. The audit reports 28 process exits, zero
explicit process-crashed records, zero status `0x5` exits, zero corpse
failures, zero panic lines and zero watchdog resets.

## R279 shadow-only milestone, 2026-12-26

R279 is a completed shadow-only capture with a verified boot pair. The
candidate binding is `0d533f8b08d469300305f933ba163f23576223579998f654ee7b50c01a90cb6f`.
The Data mount used HFSX flags `0x14809000` with the journal enabled. The
capture reported `APPDIR bundles=52 info=1 pages=4 status=0` at 38.828365 s.
The cold full-ID check matched `0x0fffffff000874fd` at 38.779505 s. Preboot
reuse returned status 0 at 38.798715 s. LS shadow became ready with apps 0 at
38.941413 s. These are shadow and directory checks, not proof of a populated
LaunchServices registry.

The HFSX mount was at 38.777587 s, Data stage 4 was 39.441391 s, and native
persona readiness was 39.453293 s. The two dyld `check_np` rows were
39.464283 s and 39.480494 s, followed by an un-timestamped `errno 12` line.
Launchd first triggered a shared-region unnest at 178.283812 s. PREG rows ran
from 180.063822 s through 180.071815 s. The first CSPAR row at 41.950971 s
had 126 submitted and completed requests with zero cancellations and errors.
The last row at 178.076455 s had 646 submitted and completed requests with
zero cancellations and errors.

The scripted home, unlock and close actions ran at 328.238 to 389.975 s.
The first desktop set ran from 461.666 to 467.063 s and the repeat set ran
from 520.510 to 525.925 s. The capture returned to COM10 at location `1-2.2`
with 93,683,940 bytes and a peak temperature of 59.4 C. The raw CDC SHA-256
is `166278f16d57c41b1d5434e38e3c23401e857a807dd42bee910e7627d15e7933`.

This run is not a complete presentation pass. Global CDC output contains 74
`NX769J EARLY dropped=` records. The normal compare stopped at preview 4 row
2137 because of a bad CRC. An independent remaining-frame pass recovered 11
complete GOP images and 100 MINI staging images. The independent pass still
records the fourth-frame CRC drop. The 11 GOP and approximately 100 MINI
results must not be presented as a clean full archive.

R279 recorded two allowed corpses. `spotlightknowledged.updater[269]` was
allowed at 236.026399 s and `linkd[276]` at 337.154611 s. Linkd reached the
non-fatal `ActiveSoft 14 MB` limit at 337.713370 s. The corpse records were
released at 364.793272 s and 466.261261 s. The audit reports 28 process exits,
zero explicit process-crashed records, zero status `0x5` exits, zero corpse
failures, zero panic lines and zero watchdog resets.

## R278 preview milestone, 2026-12-26

R278 has a complete capture record. COM31 returned to COM10 at USB location
`1-2.2`, with 74,312,807 captured bytes and a peak temperature of 61.0 C.
The CDC runtime spans 35.788274 to 644.967985 s. This is a warm-start and
desktop follow-up record. It is not a physical persistence qualification.

### Warm-start timing

HFSX mounted at 38.766522 s and reported a 4096-byte volume with 786432
blocks, 303488 free blocks and 303488 available blocks. Data stage 4 reported
status 0 at 39.172904 s. Persona became native-ready at 39.189542 s. The two
timestamped dyld `check_np` rows were at 39.201139 s and 39.214261 s. The
following `errno 12` line was un-timestamped. Launchd triggered the first
shared-region unnest at 172.554625 s. PREG rows ran from 174.288912 s through
174.296842 s. The first primary MCM row was at 177.705801 s. COST first
appeared at 180.736397 s with zero cold, compile, lock, drain, scheduled,
shadow and timeout work. Later COST rows reported cold compilation at
198.426480 s with a 667715 us compile counter. This is a cumulative internal
counter and is not a standalone wall-clock duration.

The first CSPAR row at 41.472671 s had 126 submitted and completed requests
with zero cancellations and errors. The last row at 172.281192 s had 646
submitted and completed requests with zero cancellations and errors. Final
cumulative rows reported ROOTIO `n=61196 blocks=1890239 failed=0` and CS4K
`bytes=5942558720 full_blocks=362705 ready_blobs=78`. These counters overlap
and are not unique file sizes.

### Application registration limitation

The kernel reports `apps union=5 status=0` at 38.699283 s, but the following
application probe has `root_id=0`, `bundle_id=0`, and zero values for
Preferences, Phone, Weather, Photos and Safari. The UI addon row reports
`lsd=0`. The raw log later shows lsd file operations and SpringBoard activity,
but it does not provide a populated application registry. Wallpaper PNG and
CAML reads succeeded at 202.145817 s and 202.235173 s. These records establish
asset access only. They do not establish LaunchServices registration or a
complete app home screen.

### Motion and archive evidence

The capture contains 10 complete GOP images and 62 MINI images. One MINI was
dropped and one GOP to MINI pair matched with `diff=0`. There are 717 staging
rows, no latch rows and no physical display windows. The first home gesture
278002 produced zero copies. Desktop contacts 278008 through 278011 recorded
7.497 to 29.963 copies per second, with first copies at 99.207 to 286.985 ms.
The repeat contacts 278013 through 278016 recorded 12.491 to 29.985 copies
per second, with first copies at 88.314 to 254.342 ms. The copy streams are
timestamped staging evidence and do not establish panel cadence or tear-free
scanout.

One allowed corpse was recorded for `spotlightknowledged.updater[289]` at
205.463851 s. Its corpse was released at 334.115086 s. The audit reports 28
process exits, zero explicit process-crashed records, zero status `0x5` exits,
zero corpse failures, zero panic lines and zero watchdog resets.

## R276 cold handset result and remaining desktop limits, 2026-12-26

**R276 completed a cold capture with the HFSX Data stage 4 path mounted.** The
journal initialized at 36.060579 s, HFSX mounted at 39.629800 s, Data stage 4
reported status 0 at 39.876391 s, and the first non-zero PRESENT row arrived at
239.499160 s. The dyld shared-region map and SpringBoard activation lines were
untimed. The first GOP logo sample was at 237.954792 s.

| Sample | Device time or value |
| --- | --- |
| First rendered wallpaper sample, MINI 4 | 258.533692 s |
| First sampled home-screen frame, MINI 40 | 439.805004 s |
| Home-screen content in that frame | Settings and Phone only |
| Last bracketed CDC timestamp | 645.204753 s |

The first home-screen frame shows the wallpaper and only two visible icons.
This is not a populated desktop result. CSPAR was not installed or tested on
the handset. The HFSX volume reports a 4096-byte block size, 786432 total
blocks, 303488 free blocks, 303488 available blocks, and an active journal.
The final ROOTIO summary reports 61887 requests, 1893251 blocks, and zero read
failures. This R276 run uses a volatile HFSX shadow and does not qualify
physical Data persistence.

The COLDAPP probe transmitted only the low 32-bit value `554237`. The complete
APFS DREC file ID is `0x0fffffff000874fd`. The actual DREC evidence and the WSL
record at `~/unixnu-out/r275-start/tests/apfs-cold-safari-id-green.log` show a
successful full-ID VGET and an expected failure for the truncated value.

The CDC archive reconstructed nine GOP samples and forty MINI samples. Four
matched GOP windows had zero pixel differences. No physical display window,
panel CRC, or `TL w` wait record was captured. The archive therefore does not
establish panel output, measured panel refresh, or sustained hardware scanout.

## R270 handset result and next defect, 2026-12-26

**R270 reached the home screen with wallpaper and completed a 610 second
capture. First-use horizontal motion still stalls.** Keep the active work
on the existing desktop, poster and scheduler paths before further ports.
No new physical Data migration was performed. R270 uses a 1 GiB volatile
overlay above the existing journaled HFSX volume. It regenerates the
manifest only inside that view. R268b is the independent prior complete
pair. R269b is a failed comparison. Preserve the separate R255 and R89
paths.

Local artifacts are under `D:/Unixnu-build/out/r270-wake`. The source
revision is the working tree named above. This is an incremental build.
Both new objects, waitq.o and timeout.o, replace the cached link inputs
alongside the seven previously selected units. Patch 134 was reformatted
after compilation. Replaying all 140 patches a second time produced
byte-identical sources for both affected units. See
`logs/replay-equivalence.log`. The other 139 patches match R269b.
The VSync policy, board-specific APFS fix, seven cores, thermal protection,
CPU copy, disabled display vote and NativeMetalV2 addon are retained.

| Item | SHA256 |
| --- | --- |
| Kernel | `785367002436693f8379cc49a174246c7d1f500136e9f982b2bd930ffa17568d` |
| Driver pack | `79671f554981f0fdef54a344236ba7724fb7c618df08476873161902a9b99a75` |
| boot_a | `a6de746df3c49f9969ec9a87c223dfc847fde93ba385348011dc81d19281fe3f` |
| vendor_boot_a | `369e4fbd77981f8c19716506d670b5d66718605e763a13b11982899d518e2a25` |
| NativeAdrenoMetal | `b32014d07bce681cb8066c435b43a7e4c5844c27bb45b4c0f469f9887ba72ce4` |

The discovery suite ran 999 tests, skipping 62. Focused WSL and Windows
runs covered 247 and 195 tests with 1 and 8 skips. All 34 sanitizer
checks, four invalid mode checks, both EL1 cases and the two-image menu
check passed. The Clang 18 analysis model reported no new diagnostics in
waitq or timeout. The other 21 earlier warnings remain open. A full
clean kernel rebuild and system-wide static review are still pending.

Both full boot backups matched R269b. The independent 96 MiB readbacks
matched R270. LUN4 GPT and recovery_a stayed unchanged. COM31 captured
80046884 bytes at 52.9 C peak and returned to COM10 on 1-2.2. The
post-run snapshot passed both guard checks, volume and journal checks,
full SHA256 and six decompressed 512 MiB chunk comparisons against R260.
The desktop session changed no physical Data sectors. Preserve the
readbacks, raw CDC and images locally. Do not commit them.

### Service and wallpaper timing

R270 reported Personal 1000 at 242.119656 s. SpringBoard contacted
AppleKeyStore at 245.656527 s. The first route 1 ClockPosterExtension
launch at 311.951372 s reported the correct link ID 1152921500312194724.
Look for this marker inside the entire console line because a route log
can precede it. No ClockPosterExtension, PosterBoard, lsd, backboardd
or SpringBoard exit was observed. The only allowed corpse was linkd,
with a nonfatal 14 MB soft-limit event. No corpse allocation failed.
No MCM error 76, watchdog reset or kernel panic was found.

The UI clock appeared before the background. The staging feed showed
a black background at 312.381 and 316.390 s. The first logged image
read was at 314.279590 s. CAML followed at 314.362197 s and all 16 span
records reported success. The staging feed showed wallpaper by 320.721 s
and the home page by 461.704 s. This separates a successful file read
from the first composite. The remaining delay is unresolved.
All twelve GOP images passed CRC. The independent staging feed completed
75 thumbnails, dropped one incomplete sample and had no bad rows. The
two matching copy numbers gave 92160 identical sample points. Check
`logs/r270-timeline.png` and the original `handset-cdc/gop` images.

### Scheduling and motion

The unchanged 12000-tick protection did not fire on R270. The seven
reported logical CPU counters contained 27 wakes at or above 100 us.
The highest sample was 5079 ticks (264.53 us) on logical CPU 2, with
5073 ticks in thread_go. CPU 0 peaked at 4689 ticks (244.22 us).
These peaks are separate observations from the R269b timeout. A single
complete boot cannot close the earlier failure.

The final queue sample had 14611 swaps and retirements with zero full
waits, timeouts or missed timer ticks. There were 549 idle dispatches.
The last periodic PRESENT window reached 14641 GPU completions and
10.001 FPS at idle. The DIRECT probe latched and restored once. This
does not qualify continuous scanout or physical frame rate.

All eleven scripted contacts closed. There was no independent physical
motion sample on R270. Each horizontal contact had 52 points in about
400 ms. The counts and rates below include only stores during contact.

| Contact | First left | First right | Second left | Second right |
| --- | ---: | ---: | ---: | ---: |
| Initial stores | 3 | 3 | 21 | 16 |
| Initial stores/s | 7.50 | 7.48 | 52.37 | 39.94 |
| Repeat stores | 19 | 18 | 20 | 18 |
| Repeat stores/s | 47.45 | 44.87 | 49.87 | 44.91 |

The first left swipe had consecutive enqueue times of 490288174 and
490911756 us, a 623582 us gap. The later frame began 35 us after
enqueue. The preceding store was complete by 490293241 us. The linkd
corpse at 491.448505 s occurred later. The next test must distinguish
cold compositor work, Metal submission, service waits and scheduling
before SwapEnd. Keep the IRQ limit, retirement checks and original
CPU fallback intact. Compare identical scenes and distinguish the
initial pass from repeated gestures. Capture a second physical-motion
window before assigning a user-facing frame rate.

## R269b wakeup timeout, 2026-12-26

**R269b failed the long run.** The verified pair on slot A reported
ClockPosterExtension route 1 at 311.543671 s. Its link ID was
1152921500312194724 and its file ID stayed 1152921500312058551.
The two IDs had been equal in R268b. The ExtensionKit line 88 trap
and PosterBoard exit did not recur before the reset. CollectionsPoster
read the first floating asset at 311.720980 s and CAML at 311.854525 s.
The staging feed still showed the clock over black at 313.150 s. The
wallpaper was visible by 317.200 s. This leaves a separate delay even
with the correct link identity. Four full images passed CRC, the fifth
was interrupted, and 17 staging previews completed. No contact was sent.

The last 60-frame report reached 3961 GPU completions. The last
timestamped record was at 370.417123 s. Raw CDC contained a CPU0 panic
and a WD RESET fault without normal console timestamps. Always scan the
whole stream. The later host ClearCommError describes the disconnect.
COM31 returned to COM10 on 1-2.2. The 17054510 byte capture peaked at
54.0 C. The subsequent 3 GiB read-only snapshot and decompressed chunks
matched R260, including the pending journal. Preserve R268b for rollback.

The 19.2 MHz timebase advanced 13079 ticks while interrupts were masked,
from 7112057041 to 7112070120. The existing limit is 12000 ticks.
The exact kernel put the check at the outer splx in the normal successful
message delivery path. The observed stack includes the following calls.

```text
mach_syscall + 0x1a0
mach_msg2_trap + 0x3c4
ipc_kmsg_send + 0x388
ipc_mqueue_send_locked + 0x3e8
waitq_resume_identified_thread + 0x8c
ml_set_interrupts_enabled_with_debug + 0x194
__ml_trigger_interrupts_disabled_handle + 0x168
kern_timeout_try_panic + 0x30c
```

The stack alone cannot separate receiver lock contention, priority
adjustment, timer cancellation or scheduling. R248 had an earlier
692 us event without this call chain. Keep both watchdog and IRQ
thresholds unchanged. R270 instruments the outer wakeup and reads its
summary from the existing status worker. These timing probes also cost
time. Treat a clean boot as one measurement, without inferring a fix
for a rare panic.

## R268b idle VSync dispatch and R269b APFS, 2026-12-26

R268 and R269 were build-only checks. R268b ran on the phone. The user
confirmed the R267 color change on the physical panel. Preserve that
default. Keep existing service and motion defects ahead of expansion and
new hardware work. Leave the archive policy disconnected from startup.

R268b kernel `f838c854730cbd9e09f6ed9060204a7384c2aa74041c5aa3fbdcc1d49c4fd089`
passed both EL1 cases. The 995-test discovery skipped 62 and all 31
sanitizer checks passed. A user-space live viewer had created an empty
capture directory before preflight. Preflight correctly stopped before
opening EDL. After preserving the empty folder, repeating the original
checks allowed both A-slot writes. Full readback, recovery_a and GPT
matched. The viewer now waits for cdc.raw before creating any folders.

R268b collected 80366552 bytes in 610 seconds at 51.7 C peak, returned
from COM31 to COM10 at 1-2.2 and retained the same six Data chunks. The
last periodic sample reached 13141 completions. The last queue sample
showed 13091 swaps and retirements, zero full waits, timeouts and missed
ticks. One idle opportunity per VSync dispatched 341 frames. All twelve
full GOP frames passed CRC. The staging channel completed 72 thumbnails
and dropped two. Three pairs with matching copy numbers had identical
RGB565 values at all 138240 sampled positions.

Seven scripted contacts completed, with no physical contact window.
The four 400 ms horizontal contacts delivered 52 samples each. Only
1, 3, 18 and 19 stores completed during contact. Median enqueue-to-worker
delays were 26, 28, 28 and 34 us respectively. The first two enqueue
timestamps on the first swipe differed by 665568 us. The preceding
store completed 660515 us before the next enqueue. A fast worker wake
cannot repair that upstream gap. Compare like-for-like contacts on the
same scene and keep this separate from R267 physical swipes.

PosterBoard survived this run. Its temporary-directory and attribute
logs contain no hard write error. Routine result buckets reached their
limits. Sixteen wallpaper reads succeeded. CollectionsPoster used the
ExtensionKit path at 313.245317 s. ClockPosterExtension used route 1
at 314.555278 and 318.490012 s. Both exited with signal 5. Only the
first supplied a stack and line 88. The shared Swift assertion call
also serves a different branch at line 147. Use the captured line.

The ClockPoster executable and Info.plist each have two hard links.
On R268b, the executable reported file ID and link ID 1152921500312058551.
The read-only 24A446 system image instead maps that inode to distinct
sibling IDs. R269b validates each directory record and the two reverse
records, keeps a shared vnode and uses the requested link for name,
parent and link ID. Four per-vnode origin slots bound memory use. An
evicted thread falls back to the canonical origin. This does not promise
per-descriptor identity for every concurrent path.

| Route | Parent ID | Executable link ID |
| --- | --- | --- |
| 1, ExtensionKit | 1152921500312058550 | 1152921500312194724 |
| 2, ClockPoster framework | 1152921500312194723 | 1152921500312194725 |

A read-only scan of the sealed OS image validated 5559 multiply linked
regular files and 36296 sibling round trips. No parent or sibling ID
overlapped the synthetic namespace. Reproduce on WSL with
`CC=gcc python3 -B scripts/test_nx769j_apfs_links.py --volume-check OS.dmg`.
The R269b kernel is
`34673fc7418e2e727988bf7100d1863287763c218b92c717005dd4081f3acfba`.
The 140 XNU patches, NativeMetalV2 plugin, display scheduling, UFS
policy and isolated Data mode match R268b. The only intended functional
change is read-only APFS hard-link identity. Both EL1 cases, 32 sanitizer
checks and 935 of 997 discovery tests passed. The other 62 were skipped.

## Current defect review, 2026-12-26

The user confirmed normal panel colors on R267 and continued stutter.
Fix the existing display, lock screen and extension startup paths before
adding other hardware support or changing the physical Data manifest.
Preserve R267 and R265 separately. Keep the display vote disabled.

Both 96 MiB R267 A-slot readbacks matched the candidate. LUN4 GPT and
recovery_a were unchanged. The 610 second COM31 capture delivered
15796439 bytes and returned to COM10 at 1-2.2. Peak temperature was
56.3 C. The full post-boot HFSX read and all six decompressed chunks
still match R260. Mounting /dev/nxvar in the isolated overlay succeeded
at 30.753206 s. The physical image remains unchanged. XNU reported
14971551744 bytes. EPSS waited for ready, timer and IPI masks of 7f.
Native Personal registration at 229.473343 s preceded 32 successful
MCM set replies. There were no error 76 replies or lsd exits.

### Why the background appears later

| Device seconds | Evidence |
| --- | --- |
| 298.035 | ClockPosterExtension hit the same ExtensionKit line 88 trap as R265. The branch rejects an absent or mistyped LaunchServices extension record. |
| 302.922 | PosterBoard trapped on a null versionsURL while constructing a new poster. The caller obtains contentsURL from a temporary path for the selected role. |
| 306.750 to 306.867 | CollectionsPoster opened and read the floating assets and CAML. The observed reads succeeded. |
| 310.267 | GOP 4 showed a dark lock screen with the date and unlock prompt. |
| 315.767 | Staging thumbnail 8 showed the lock wallpaper. |
| 331.575 | Staging thumbnail 11 showed the home screen with wallpaper. |

These samples bound the observed transition. The exact first panel frame
and the underlying reason for the temporary path failure remain unknown.
Six corpse allocations included four ClockPosterExtension traps and
one PosterBoard trap. The two ClockPoster executables share a file ID
and their Info.plists also share a file ID. This alone does not identify
the launch route. The two paths and the working CollectionsPoster route
receive separate R268 exec markers. The independent PosterBoard syscall
quotas count directory operations, attribute updates and other failures.
They contain no paths, user memory or attribute values.

### Interaction and recovery

The observer recorded 91 paired physical presses and lifts with no
rejections or retries. The final queue showed 2506 swaps and retirements,
zero full waits, timeouts or missed timer ticks. PRESENT reached 2504 GPU
completions. The single DIRECT latch restored both VIG sources. Seven
V3 frames passed CRC. The independent staging feed completed 21 images
with zero corrupt rows and two incomplete frames. A static UI may leave
an old thumbnail in place. Check the recorded sample age.

Between 496.895005 and 501.962839 s the producer count increased from
2464 to 2592. All 128 jobs had valid GPU timestamps. Their cumulative
CP span increased by 2715468 us, about 21.21 ms per job. This measurement
can overlap host waits. It excludes the conversion jobs. The 30 frames
starting at 496.516113 s took 1.215200 s from first to last store
(23.86 staging FPS). Mean queue delay was 4.14 ms, conversion 6.62 ms,
copy 1.16 ms and retirement 0.009 ms. Max gap was 72.815 ms.
Use `python -B scripts/nx769j_copy_timing.py RUN/handset-cdc/cdc.raw`
for separate physical and scripted windows. No panel FPS follows from
these samples. R268 allows one unused VSync tick to service an interactive
compositor submission. It leaves GPU retirement, FIFO ownership, scanout
format, display votes and physical storage policy in place.

## R265 and R266 manifest comparison, 2026-12-26

Both 610 second runs held the physical HFSX volume read-only, replayed
the journal into a volatile overlay and kept the native spawn bindings.
The privileged agent and lsd both retained session 200. System services
retained 199. R265 renamed the manifest inside the overlay before native
registration. R266 left it in place. The results isolate a second
condition beyond kernel binding.

| Device observation | R265 trial | R266 control |
| --- | --- | --- |
| Personal registration | 1000, type 5 | absent |
| MCM error 76 / set replies | 0 / 32 | 19 / 0 |
| lsd exits / explicit crash reports | 0 / 0 | 19 / 52 |
| Corpse allowed / allocation failures | 4 / 0 | 13 / 52 |
| Last reported PRESENT completions | 7981 | 2 |
| Touch presses / lifts | 41 / 41 | 0 / 0 |
| Verified GOP samples | 12 | 2 |
| Peak observer temperature | 57.1 C | 56.3 C |

R265 showed a home wallpaper at 418.521174 seconds. The user reported
washed-out rendering and stutter. The last cumulative counters show
498 waits, 438 deferrals, one CPU conversion and 8864471 us of staging
copies. The idle desktop repeatedly delivered about ten copies per second.
ClockPosterExtension exited twice with status 0x5. linkd and mediaplaybackd
also received corpse slots. R266 first recorded error 76 at 245.859389 s
and lsd exited at 245.860148 s. Its two A-slot readbacks matched the
candidate. GPT and recovery_a were unchanged.

R265 and R266 independently read back the six 512 MiB chunks of Data.
Both have SHA256 `7cecdb3916d610edcd5a0d97e6f3c8b801d3121931ee1dc5337bd52614e2789c`.
The offline restore check verified the entire temporary destination, both
guards, volume ID and the pending journal. It has no device writer.
Preserve both snapshots and R265 as the current desktop fallback.
Persistent rename, restart recovery and growth remain open.

## R267 display trial, 2026-12-26

Keep the isolated R265 manifest trial and NativeMetalV2. The actual
kernel at `4023394ce6e4b087b1f02fb81d89fcc175985c3bb34b65882f37d5e99b043459`
defaults to encoded RGhA. Only `fb-half=1` selects linear input. A half
value of 0.5 maps to 128 by default and 188 in linear mode. Confirm the
output using the same scene and user observation. The producer accepts
a wake only as a hint to query retirement. The bounded timer remains.
Full GOP reads pause during interaction. See [CDC previews](CDC-SCREENSHOT.md)
for the independent staging preview and its timestamps.

MOTION aggregates at most 30 physical-interaction staging copies. Compute
the within-window rate as (n - 1) times 1000000 divided by last_us minus
start_us for n greater than one. The stage durations are sums. gap_us is
the maximum consecutive gap. An idle retirement flushes the tail. Without
that retirement a tail can be missing or can span a later interaction.
Never interpret this rate as panel Hz.

## R263 to R265 native bindings and Data review, 2026-12-26

R263 and R264 are host-only builds. The installed comparison is R262.
R265 keeps the native XNU identity for **every** HFSX child, including
the initial boot task. The verified R255 RAMFS fallback remains separate.
It now checks the type, UID and login on the retained object when adopting
an ID after bootstrap. R263 also removes the cached syscall recorder and
stack strings, samples both container services independently and excludes
unrelated small replies from the lsd budget.

The journal code preserves the first error from page push, sparse range
zeroing, metadata update and synchronization. The disk lock protects both
availability and I/O checks. A stopped, draining or failed shadow device
cannot accept a new operation. The 1 GiB volatile overlay is the only
write target in this test. See [Data modes](NX769J-DATA-PROVISION.md).

The R264 directory test failed on both old overlay checks in both compile
modes. The recovered macOS clone has root-owned 0755 directories with
exactly two cache entries and one InterfaceNamer entry. Both pinned
filesystems provide the child count. Restore exact counts, ownership and
mode checks on both paths. R265 additionally returns ENOMEM on failure
of the initial spawn allocation, before any cleanup requiring an image.
The allocation failure test failed on R264 and passed on R265.

| Artifact under D:/Unixnu-build/out/r265-spawn | SHA-256 |
| --- | --- |
| boot_a | `b76f628a71d5bb353aa33274c21e0aa6a203058b95b74c5472450050894acdc2` |
| vendor_boot_a | `f129530c165c88d6eb3488de834711da1bdf1eb824c2133d2d105d9e984dc98b` |
| kernel | `7b9e04b4dd1ec6cfdc05491d8a6bf095d793bcb030311a1ca107422e8ef28edf` |
| Seven-module pack | `99f9061d71926494e9a748e42b2cd2645cc52a4de8ffae1f36d8e06aabdb35d1` |

The source inventory contains 1659 files. WSL discovery ran 968 tests
with 62 skips, the focused suite ran 211 with one skip, Windows ran
159 with six skips and the ASan/UBSan suite ran 20 with no skips. The
sets overlap. Missing fixtures and platform-specific tools are itemized
in logs/discovery.log and win-retest.log. Both EL1 cases passed. The
wrong-mode prepare, package and two extracted-pair checks all failed as
expected. The 17-entry addon still contains NativeMetalV2 plugin SHA-256
`b32014d07bce681cb8066c435b43a7e4c5844c27bb45b4c0f469f9887ba72ce4`.

The clean replay starts at XNU `ac9718fb1af618d5ce8678d0dc6e8a58f252216f`.
The R130 resolved list supplies 75 arch, two SoC and four OS patches.
The current board series adds 58. See logs/patches.txt. Seven kernel
objects, board, display and storage archives were rebuilt. Other objects
and headers still use the resident cache. Clang 18 analyzed nine units
using analysis-only substitutes for missing XNU builtins. The spawn
workspace warning disappeared. The other 21 reports require separate
triage. The shipped binaries use the original target compiler.

The local network inventory now hashes only source files. The old
QcaBluetooth value `ac4840d024af1b46222b808857ae5ab46f04d543b18cac2464fbcfdc3b38cd83`
included host output. The 46 files in this checkout match the device
commit byte for byte and give
`eabd96ee22b53e5c3ed2cc08aa99cbc0a5cd020806076f45e47083ce9df50ae9`
on both hosts. The upstream Bluetooth commit was unavailable locally.

Both 96 MiB A-slot backups matched R262. Both full readbacks matched
R265. LUN4 GPT and recovery_a were unchanged. The physical manifest
remains protected. Keep R255 as a separate desktop rollback.

## R262 process lookup and task bank, 2026-12-26

The R261 binary could adopt once before task_bank_init and again at the
spawn NOTE_EXEC hook. A later adoption could leave the process and bank
with different identities. R262 retains a persona already validated by
spawn and runs the fallback only before bank initialization. The linked
kernel has exactly two fallback calls, one in spawn and one in execve.
The R89 reference has no board fallback. R262 retains the isolated Data
trial and the R261 command line, ADT and NativeMetalV2 plugin.

PSPAWN records the explicit attribute flag, prior and resulting process
IDs for the persona. PLOOK records the input and the delivered fields.
Roles 1 through 4 mean usermanagerd, lsd, containermanagerd (fixed user
agent) and containermanagerd_system (privileged service). Operation 6
takes a PID. Operation 5 takes a persona ID, with zero selecting the
current persona. V1 omits the UID. A failed lookup has no usable result.
PQUERY still groups both container services under role 3. Its current
field is the calling thread's identity. MCM rx=1 is the fixed agent and
rx=2 denotes a suffixed receiver. Samples have no transaction identifier.

| Artifact under D:/Unixnu-build/out/r262-lookup | SHA-256 |
| --- | --- |
| boot_a | `a71a4d4c4519611524f206c320076733872906113b359f3a21c1c5e0d7c8ad7e` |
| vendor_boot_a | `bc8929107a5419039ccb8856266fbc55bd0a260ecf43f10714e68ad5063e8449` |
| kernel | `71ceacf1e1678ff3da82691451da7d24ec510dc6aedde91b69b0e4aab4e27dea` |
| Seven-module pack | `acb167d50253cca1cde8ec061a9acc3402b3c83d6ac0fb003b79c8477ff1113e` |

Windows ran 139 tests and WSL ran 207 with one skip each. All 13
sanitizer tests and both EL1 cases passed. The link reused the resident
tree, replacing three kernel objects and rebuilding the board and storage
archives. This is an incremental build. Both full A backups matched R261.
Readback matched R262. LUN4 GPT and recovery_a stayed unchanged. The
read-only base appeared at 22.712362 s. Journal replay matched R260 and
the isolated trial returned zero at 23.131657 s. Stage 4 ran at 23.557 s.

At 233.792098 s the fixed UID 0 agent changed from 200 to 99. The
privileged service and usermanagerd changed from 199 to 99 and lsd from
200 to 1000. All four had explicit=0. The 24 usermanagerd lookups of
the fixed agent returned 99/4 with no UID. The agent could look up
1000/5 with UID 501. The first primary class 10 request at 233.933953 s
preceded error 76 at 233.945399 s and an lsd abort at 233.947955 s.
This identifies a board override of a native binding. The current
thread field alone cannot explain the service decision.

The 610 s capture contained 794261 bytes, 19 lsd exits, 53 crashes,
12/53 corpse allowed/failure records and 22 memorystatus rows. CPU1
peaked at 52.9 C and TSENS at 46.3 C. Both GOP frames showed the same
logo at 235.169606 and 235.502553 s. No gesture window. COM10 returned
on 1-2.2. All six chunks, journal and full physical Data digest matched
R260 and R261. The independently decompressed copy was verified again
before R265.

## R261 isolated native regeneration, 2026-12-26

| Artifact under D:/Unixnu-build/out/r261-shadow | SHA-256 |
| --- | --- |
| boot_a | `01612c28cb1953ef9ea0633b8ac2d6387607bacd9919b250bcd87403ae82a616` |
| vendor_boot_a | `07ee94484e373b0b1764ff21f3465f2f35029b6fd25a5f3dcb070d81b48bb781` |
| kernel | `ef0c1e2c5aaf2ca694bc9119584b8a021faffdd5e003185d3a9aa177ad536a39` |
| Seven-module pack | `680a153f43f2fd1f8e4d43f48aa064006af2fb2e850994408ae9a6d2a16ea452` |

R261 left all IDs to native registration on HFSX. The physical device
served only reads. The 1 GiB volatile overlay replayed the R260 journal
and archived persona.kb only inside the overlay at 24.351993 s. The
original usersession.kb stayed in place. The native boot task registered
unbound 99/4 and 199/6 plus 1000/5, 100/4 and 200/6 for UID 501.
It exited successfully at 229.934633 s. lsd PID 102 had current 1000.
The first class 10 request at 232.747036 s carried session 1000 and
primary=1. Two successful agent INFO calls preceded error 76 at
232.759937 s and abort at 232.762438 s.

The 610 s capture had 769864 bytes. lsd exited 19 times and securityd
16 times. It logged 54 crashes, 12/54 corpse allowed/failure entries and
23 memorystatus rows. CPU1 peaked at 55.6 C and TSENS at 47.5 C. Two
CRC-checked GOP frames at 233.922 and 234.303 s showed the same Apple
logo as R260. No FPS window or gestures. The same USB path returned to
COM10. The full post-run HFSX digest, all six chunks and journal matched
R260. Regeneration alone failed the desktop test. Keep the physical
manifest unchanged. R255 remains the independent RAMFS desktop fallback.

## R260 session type correction, 2026-12-26

24A446 UserManagement Default (5) became kernel SYSTEM_PROXY (6) on
R259. Personal (0) maps to kernel DEFAULT (5). R260 selects exactly one
registered type 6 with UID 501 on persistent Data. The trace now includes
failed registration numbers and numeric fields from class 10 messages.
The launch path, entitlement checks and task bank checks are unchanged.

| Artifact under D:/Unixnu-build/out/r260-session | SHA-256 |
| --- | --- |
| boot_a | `ed1b44741109a81303c80c051da8950cd9e8ea53b2fb18ce579e78c546e9da1f` |
| vendor_boot_a | `52d4f909830842e186deb95a1eadec377065cd7aa37712b887042c8ce241c045` |
| kernel | `3dca7054c805d5dfcfc2e1f3ccdb383376fc087eec58c99278282ff5817919d5` |
| Seven-module pack | `edd33dfa94965763eb15822a7acecfad45f00c84b2c0298cf2ad18da3241b9c9` |

Windows ran 138 tests and WSL ran 205 with one skip each. The 11
sanitizer tests and both EL1 cases passed. The linked archive, three
rebuilt objects and selector instructions were checked. ADT, command
line and the 17-entry NativeMetalV2 addon matched R259. Both backups
matched R259 and both full readbacks matched R260. Recovery and LUN4 GPT
were unchanged. Replay ran from 1839104 to 4771840. At 23.111 s the
volume had 504087 available blocks of 4096 bytes. Stage 4 followed at
23.485 s.

Both duplicate registrations were system ID 99. lsd PID 103 reported
current 200. Class 10 carried session 200 at 233.508428 s. Error 76
followed at 233.512620 s and lsd aborted at 233.515253 s. Over 610 s
(746736 bytes) there were 19 lsd exits, 15 securityd exits, 53 crashes,
12/53 corpse allowed/failure entries and 27 memorystatus rows. CPU1
peaked at 55.2 C and TSENS at 45.9 C. The only completed frame was the
logo at 235.241 s. There was no measured FPS window.

The post-run HFSX SHA-256 was
`7cecdb3916d610edcd5a0d97e6f3c8b801d3121931ee1dc5337bd52614e2789c`.
Journal positions were 1990656 to 4849664. The private macOS replay
passed fsck. Of 165 database candidates, 145 passed immediately and nine
passed on isolated retry. Two required missing tokenizers and nine lacked
SQLite headers. Of 65 nonempty WAL pairs, 62 passed. Preserve the original
files and sidecars for the unresolved cases.

## R259 persistent persona selection, 2026-12-26

The R255, R256 and R258 binaries all adopt before task bank creation.
Each retains the R215 service callbacks and logged successful registration.
During spawn, current=99 describes the spawning thread. R207 already showed
the same child later reporting 1000 and successful GET and PIDINFO.

R255 skipped user management initialization on its ephemeral volume. R256
through R258 ran the native boot task. All three recovered copies had
the same association between the foreground UID 501 session and default
persona 200. A separate record held 199. The RAM bootstrap created 1000
with a different login string. The container service uses the persona
string to look up the user identity. An ID difference alone cannot
distinguish the possible failure branches.

R259 leaves the mobile default to usermanagerd on nx-hfs boots. It searched
for one kernel type 5 entry for UID 501. The system and proxy bootstrap
remain in place. PREG reports completed allocations. PQUERY role 1 is
usermanagerd, 2 is lsd and 3 covers both container services. Operations
4, 5 and 6 are GET, INFO and PIDINFO. Each operation has separate bounded
success and failure counts. The traces contain no persona strings.

| Artifact under D:/Unixnu-build/out/r259-persona | SHA-256 |
| --- | --- |
| boot_a | `d24aa37b39b294e4c415187efb1b0abb7dd1cd36e87d138dc20110f4909eeec4` |
| vendor_boot_a | `662e5d0c2843b4b4105077247404f1cdc451e91395cf2bed257719a7bcd209fe` |
| kernel | `ead4501bd5c434936c1e78ac8e1503e1cf5093b4342b3c13bafe79142af73446` |
| Seven-module pack | `f113fc917363d91c412e68e499f3b950d863465170876d8ef8a09f1a1dcab745` |

Windows ran 138 tests and WSL ran 205 with one skip each. All 11
sanitizer tests passed. Both EL1 cases passed. Boot arguments, ADT and
NativeMetalV2 matched R258. The backups matched R258, the full readbacks
matched R259 and recovery and LUN4 GPT remained unchanged. The same
1-2.2 console returned on COM31. Journal replay started at 23.180 s.
The offsets 6594560 and 1073152 match the pending R258 ring. At 23.230 s
statfs reported 545063 available blocks out of 786432. At 25.565 s
the timer mask was 0x3f with EPSS off. At 30.618 s ready, timer and
IPI were all 0x7f with EPSS 0xe.

The type 5 search returned ESRCH. At 225.892 s and 225.895 s usermanagerd
registered type 6 entries for the unbound and mobile sessions. The first
lsd (102) reported 99 from its own thread. GET, INFO and PIDINFO succeeded.
The first error 76 at 228.125190 s preceded SIGABRT at 228.127574 s.
The bounded sample contained six such replies and no ReplyContainerSet.
The 610 s capture contained 730952 bytes including the lease. The observer
peak was 54.4 C and the timestamped TSENS peak was 46.7 C. There were
19 lsd exits, 53 process crash messages, 13 allowed and 53 failed corpse
decisions and 27 memorystatus idle demotion messages. Two frames completed
without an FPS window. No gestures were sent. COM10 returned at 1-2.2.

## R258 Data capacity and service diagnostics, 2026-12-26

Both EL1 cases passed on the new pair. The Windows suite ran 138 tests
and WSL ran 203 with one macOS-only skip on each. Nine tests passed with
the sanitizer wrappers. The NativeMetalV2 plugin is unchanged. The 96 MiB
backups matched R257 and both new readbacks matched. LUN4 GPT and recovery
were unchanged. The only programmed partitions were the two A carriers.

| Artifact under D:/Unixnu-build/out/r258-mcm | SHA-256 |
| --- | --- |
| boot_a | `535b64293cb6a7750d772a9fcc380661d58a6efcf17395ee0b1cc3eaad105e5a` |
| vendor_boot_a | `dba83421b6d182bb8b97dd3e8f6f623e970bd61b90d3f7aff0929fa2638ac4e4` |
| kernel | `9a9e9d85d1efd82deb0a94cf83135db93b60de55df78d5b307704270069233a0` |
| Seven-module pack | `5ed9beaea8d232a40989401cdb45719f105d8f6d9c56898e02887db49349442c` |

The 1-2.2 console enumerated as COM31. XNU replayed offsets 3928064
through 6877184 at 38.716 to 38.758 s. These match the R257 snapshot.
The journaled HFSX mount reported 786432 blocks of 4096 bytes with
589610 available. Data reached stage 4 at 39.002 s. Seven CPUs reported
ready, timer and IPI masks of 0x7f at 41.098 s, with EPSS 0xe and no
failed votes. Only the hosted test build can use the larger geometry.

CDC captured 757347 bytes over 610 s including a 79-byte lease prefix.
The collector returned to COM10 at 1-2.2. Peak temperature was 54.4 C.
The first system class 10 command 39 arrived at 246.081388 s. At
246.086380 s lsd received error type 76. The first abort followed at
246.089635 s. The 24A446 libsystem_containermanager table at
0x268344fd0 maps index 76 to INVALID_PERSONA. Six such replies and
no ReplyContainerSet appeared within the bounded sample. Message
timestamps do not pair individual calls. The capture included 53 process
crash rows and 65 corpse decisions (12 allowed and 53 failed). The two
CRC-checked GOP frames were identical. There was no FPS window.

The six-chunk HFSX snapshot SHA-256 was
`1dbe94dcb892277a19158d42c3eced1c7bf8465d66296d6e4adad6cc7cde0ce3`.
The recovered macOS copy passed read-only fsck. R257 and R258 shared
1701 newly created files and 122 preference files, with 108 identical
preference digests. Of 161 database candidates 144 passed initially.
Six more passed using writable throwaway copies with query-only SQLite.
Two required unavailable tokenizers and nine lacked SQLite headers.
See review3.json, sql3.json and retry.log. The first handset HFSX boot
and both following snapshots had an empty mobile InternalDaemon directory
owned by 501:501 with mode 0755. The seed report recorded 238 original
entries, no ACL or xattr entries and no reset of legacy files.

## R257 frozen partition survey and host recovery

All offsets refer to LUN0 on this handset. The lower 16 GiB was read
from LBA 115613440 in 32 chunks. Both OS windows, both verification
objects and the complete signed image matched the local 24A446 policy.
The unused end of this half was zero. The upper 16 GiB was reconstructed
from independent reads and completely read back on the host.

| Private R257 record | SHA-256 |
| --- | --- |
| root-backup/snapshot.json, lower 16 GiB | `bfbfb9f607bfb60e2a5cc260ef1b21dc5b77880809ede1fb1875cd2a87651097` |
| recovery-check.json, original upper 16 GiB | `0a796f793fdbfc42024af82341b6e63c660ce9322b1127af7bf1e7bade13be21` |
| var-read/snapshot.json, HFSX before replay | `1191bf669fe4403ee9adb8f18cd6d5f10076f6907f68f7829f988912b3362a7b` |
| overlay.json, historical SHNGDATA window | `5f4e7b4a5b9d87fa77ede1ffe4c57b9c28cc077c3041d9c2683b831b3bfddbe4` |
| growexport/report.json, expanded host clone only | `6689c3050e1353ac0396e27d80071bd1dbacba966d3c3369ac76a306fe91c22a` |

The guard was all zero. Both tail reads found a valid v1 overlay with
generation 1, 52 present pages and a valid APFS NXSB with XID 14. It
depends on 1048524 other pages from the original seed. The 4 GiB
OwnerData copy at 20 GiB has 11707 regular files and 353 WALs.
Read-only fsck_apfs exited zero with 32 warnings. File reads returned
EIO for 16 entries. The Duet database passed integrity checking with
its WAL. Of the paths in both stores, 684 had different contents or link
targets. Do not merge database families by pathname. See ownercheck2.log.

The macOS grow preserved 3282 entries including 143 WALs and their
metadata. A second clone wrote 4 MiB at a verified high allocation
starting 16 MiB beyond the old limit and read it after remount. The
expanded host volume had 3997399 free 4 KiB blocks. Writing it to the
device directly would replace the two older stores. Preserve the original
layout and refresh all mutable snapshots after another handset boot.

## R257 native journal replay, 2026-12-26

The R257 kernel checks the internal journal location against both HFSX
headers, their inline metadata extents, the JIB and the two ends of the
volume. It checks the JNLx header and allows pending transactions across
the ring boundary. Diagnostics record bounded syscall numbers, operation
flags and errors for container setup. The boot arguments and device tree
match R256. Both QEMU cases passed. Both 96 MiB readbacks matched, with
unchanged recovery_a and LUN4 GPT. The backup pair matched R256.

| Artifact under D:/Unixnu-build/out/r257-var | SHA-256 |
| --- | --- |
| boot_a | `944daa520340382c8cf8fe669ca91ce38cdc4cb5569e2a7171a1ed46c44d1918` |
| vendor_boot_a | `42972ec2aa42def31518846d91fc50378fdfae27debc3f29f115add23c703ae4` |
| kernel | `6a921f75238000c2076dd17cd895561c3022b70f1e3ec00d3ae52f2a19e0bf6b` |
| Seven-module pack | `e0f165c831e6c03c5c9da26a60f2e8b5b85fef47b9a01f82d2bbd3edee08d07d` |

The device detected the existing dirty journal at 38.256 s. XNU replayed
7659520 through 958464 at offset 0x1a000 between 38.637 and 38.661 s.
Both offsets match the independent R256 snapshot. HFS removed 27 orphaned
files and 92 directories. The mount passed at 38.669 s and preserved
`disabled.plist` at 39.046 s. This is a CDC-EDL reset recovery test.
Cold power loss and a clean VFS shutdown remain separate checks.

The full 610 s capture had 715655 bytes and SHA-256
`6b961dca76037f9f95405ef5933d1d33b54c59cae24df0ae42ee0cb0467f5e7a`.
The first lsd abort at 245.521 s matched R256 and R214 after removing
the shared cache slide. The only verified GOP frame arrived at 247.237 s.
There were no PRESENT FPS windows. Logs show 53 process crash records,
65 corpse decisions (12 allowed, 53 failures), 22 memorystatus records
and a peak of 57.9 C. Count the crash and quota records separately.

After recovery on private copies, 1578 post-seed files survived between
R256 and R257. Of 106 shared preferences, 88 retained the same content.
Among 147 common database candidates, 145 kept the inode and 110 had
matching logical content digests. The R257 scan reported 144 integrity
passes, 3 read-only open failures, 2 missing tokenizers and 9 files
without a SQLite header. All three open failures passed on writable
throwaway copies. The target Duet database was absent from this HFSX
volume. These are offline checks of handset readbacks.

## R256 native HFSX first boot, 2026-12-26

The component reference is NX789J at 2399474bf91ca7bde0b535b628e609440dfd3cf6.
The 65 HFS source files match the local NX789J checkout based on 27f726f5.
Both local Redwood UFS drivers have modified LBA constants. Neither their
offsets nor their automatic formatter are used here. The initial 14 GiB
offset would overlap NX769J SystemOS. Keep the separate R89 fileset path.

The signed root ends before 16 GiB. Two reads of the entire 16 to 20 GiB
growth region on LUN0 returned zeros. R256 assigns 16 to 19 GiB to HFSX
and keeps 19 to 20 GiB unused. Two identical 4 GiB APFS reads selected
checkpoint 27751 with NXSB0 XID 27567. The clone contains a 3675-byte
SpringBoard plist, the wallpaper directory and a 4096-byte widget database
with a 943512-byte WAL. The new HFSX seed uses only the clean R255 ramdisk.
Do not transfer the old database without its WAL. See
`D:/Unixnu-build/out/r255-ramfs/owner-snapshot-v2/snapshot.json`.

The 35-object HFS archive built twice with the same digest. R256 links
three updated BSD objects, the UFS and HFS archive and the R255 graphics
stack. The ADT marks storage persistent. The two legacy persistence flags
remain off. The separate nx-hfs flag and both HFS volume ID words select
the new path. A missing device, wrong root, read-only mount, missing
journal or invalid seed marker fails boot explicitly. The volatile fallback
is the R255 pair. Never reinstall the seed on a mounted or nonempty window.

| Artifact under D:/Unixnu-build/out/r256-hfs | SHA-256 |
| --- | --- |
| boot_a | `fac442178735cf630f7e09b9dc9ace1cec88ebaed6c169c84f1ad2236d8204b8` |
| vendor_boot_a | `fb85c238b76f97243ba38e3e54684d31187762a7bfac9807d9e02b86f2fc5249` |
| kernel | `a520ce127b520d465db3ec55e2a3a01cc1d13c863f82732c154302b72d223dec` |
| Seven-module pack | `6f37dbcbc73a2d23f55c57ec9ca66ec3262dc2686a1fd22f1e9a7485988afeac` |

The 3 GiB macOS seed has SHA-256
`3e924e1093704c039ae6fa673225ab02219249946e53e7a8ef5fb1fda855c4cc`.
It has 479 entries, including 100 wallpaper paths backed by 34 blobs.
The host copy passed two remounts with synthetic ACLs and extended attributes.
An unclean journal replay recovered 2048 committed SQLite records and
discarded the uncommitted row. Both QEMU entry checks passed.

The installer backed up and verified all 3 GiB as blank before programming
eleven 4 MiB extents. The full readback matched the seed. Both GPTs, both
adjacent sectors, the root manifest and APFS primary header matched before
and after installation. See `hfs-install/verified.json`. Do not run the
installer again. Both A carriers matched their installed images and both
backups matched R255. The R256 device mounted nxvar with FUA, journal=1
and stage=4 status=0. Launchd adopted PID 1 at 39.139 s and SpringBoard
started at 246.503 s. At 253.169 s lsd aborted with signal 6. One GOP
frame at 254.884 s passed CRC. There were no FPS windows or interactive
desktop. The 610 s run recorded 98 per-process corpse decisions versus
21 on R255, zero ROOTIO failures, no watchdog reset and a 55.6 C peak.
COM31 returned to COM10 at 1-2.2. The 697742-byte CDC SHA-256 is
`2c7086c55e8804e5343bc6e44ca5d3584e799673f18817539340dbb4528a7835`.

The raw HFSX snapshot after CDC-EDL has SHA-256
`aee3ffa859c2a36d639e485ff642c7f1eae1b36d970f7a97b21b4bd1f1a22ff0`.
The primary header reported 1872 files and an unclean journal. A private
macOS working copy replayed it and passed a read-only fsck. It contained
1692 added files and 106 preference files. The Duet target was absent.
Do not publish raw snapshots or private application data.

## R255 volatile Data isolation, 2026-12-26

The two 96 MiB A-slot readbacks matched the candidate at
`D:/Unixnu-build/out/r255-ramfs`. Both backups matched R254. The LUN4
primary GPT and recovery_a retained their hashes. Use R254 to isolate
the RAMFS change and R253 for the previous confirmed home screen.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `626fe74669576cab61d72c8d498f154df4fe57a752074bf420a25c88dbd9df86` |
| vendor_boot_a | `5d0cf997bf07f22fd79831978c9c48582163988f251544aa4f225bd74dd4042f` |
| kernel | `a5cd968263d507961d6222a127ca1cf34affb82d5868875722220abd9ee8ec58` |
| Seven-module pack | `8c0d86de7f1599db7406084a34628943d6c6b2c69797fec93a6e5ac1b32a95d0` |

The R254 link list, 917-byte command line, read-only OwnerData, seed,
device tree and R245 NativeMetalV2 addon are unchanged. RAMFS now uses
a dedicated virtual submap with per-page allocation. It returns overflow
pages to their original map. Initial statfs accounts for the imported seed.
Write reports use cause 1 for slot growth, 2 for quota and 3 for a missing
page. Database IDs 1 through 4 identify the main file, WAL, shared memory
and rollback journal. No other filename is logged.

The device initialized the submap at 20.914 s. It filled at 243.423 s
with 81920 pages. At 309.301 s PID 29 successfully wrote the journal,
database and WAL headers at 135232 to 135241 pages out of 913791.
The kernel reported 14971551744 usable bytes, 16384 outside pages and
zero refused. At 25.911 s timer 0x3f held EPSS at zero. All three masks
reached 0x7f at 36.009 s with EPSS 0xe. Launchd started at 25.138 s and
SpringBoard at 226.810 s. GOP 7 showed Home at 416.650 s and GOP 8
showed the next page at 461.033 s. Both backgrounds were black.

CDC captured 4119746 bytes over 610 s with SHA-256
`859353849cc301f7597a3a5f2225644f8ad6ae14e2c62013e68f1052145ce1b5`.
Peak temperature was 51.3 C. COM31 returned to COM10 at USB 1-2.2.
All eight GOP CRCs matched. The 135 PRESENT windows had median 99.705
and peak 114.382. The last FPS row was at 470.637 s. Sixteen later
heartbeats do not establish continued motion. Physical input suppressed
injection. No SpringBoard exit, private allocation failure, panic or
watchdog reset was observed. ROOTIO reported 67077 requests and no errors.
There were 47 memorystatus lines and 21 process corpse decisions, including
16 securityd, two ClockPosterExtension, and one each for logd, linkd and
IntelligencePlatformComputeServi. R254 and R255 had different gestures.

## R254 copy timing and notification ownership, 2026-12-26

The two A-slot backups matched R253. Both 96 MiB readbacks matched
R254. LUN4 primary GPT and recovery_a were unchanged. See
`D:/Unixnu-build/out/r254-timing/handset/install-record.json`.
Keep the R253 pair together for rollback.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `7a6e6150e9f95f8ba40c288c85b547b248414b990dad85fbc61e90b2678f30c5` |
| vendor_boot_a | `d395fcb9659334265c13e4dbef456101e3b5ed20f3f4488dad610a867f39fe58` |
| kernel | `c91ec2b39f9bf579edd70f73c02829027e62628ce98e0abeada595792c85ab5a` |
| Seven-module pack | `54491b38d13fa6c31d09047918974aceff252c5e9f6bfea0300dece23e6554e7` |

The 24A446 IOMobileFramebuffer framework selects hotplug at
0x22ac3ad58 and VSync at 0x22ac3a920. The client keeps one port per
type and releases each accepted send right once. A type 5 callback
gets a count, timestamp and period in Mach ticks. R253 registered
only type 0. QuartzCore also has a CADisplayTimer path. See
`package/display/README.md` for staging timing and trace limits.

The 24A446 Swift deadline function converts absolute nanoseconds
using 3/125 at 0x181c1fd80 and 0x181c1fcb0. The device tree specifies
19.2 MHz. R253 ping intervals measured 68.369 s on the host and
68.370 s on the device. Check Swift deadlines in isolation before
attributing animation delay to this mismatch. Global timekeeping
and the NativeMetalV2 plugin are unchanged.

The verified root reader tries seven pages after an allocation above
eight pages fails. It retains the one-page fallback and stops on a
transport or digest error. The R252 request fixture needed 26 reads
for 135 verified blocks. The 24A446 seed check verified 34 contents,
13 PNGs and ten CAML files. The new bindfs trace groups transfer
positions by size for these 23 distinct assets. A tail read alone
cannot establish full coverage. See `out/r253-apfs/next-poster`.

The XNU file list changed only at bind_vnops.o. The storage and
display archives, HID link, driver pack, loader and images were rebuilt.
The directory lookup test and notification test are included in the
116 WSL and 84 Windows checks. Five display sanitizer cases passed.
The isolated root and wallpaper harnesses passed ASan and UBSan.
cpu-contract and native-xnu passed using the kernel-entry fixture.

COM31 recorded 4165307 bytes over 610 seconds with a 51.7 C peak.
CDC returned to COM10 at 1-2.2. All twelve GOP previews passed CRC.
The CDC SHA-256 is `371d73817f7836b9c22f15528a4cdc9cfda3e860ae880f5383cf2cd77334c62c`.
There were 477 PRESENT windows with a median of 119.968 and peak of
120.885. The last preview remained on the lock screen. The three
contacts completed 23, zero and 40 staging copies before lift. Only
the probe confirmed a hardware latch. The root reader completed
64712 requests with zero failures. The first 4096-byte private VA
failure occurred at 408.528 s. There were 47 memorystatus rows and 21
corpse decisions, nine allowed and twelve refused. These included 15
securityd, two ClockPosterExtension, and one each for logd, assetsd,
maild and IntelligencePlatformComputeServi.

At 466.462455 s PID 30 exited with status 0x100. PID 596 started at
466.596495 s. All 16 frames resolved against 24A446. The widget
engagement insert reached ProactiveSupport's SQLITE_FULL handler and
_exit(1). This was a separate process exit. A RAMFS allocation failure
can produce ENOSPC but the exact underlying error was not captured.
See `exit-review/README.md` and `logs/copy-timing.json`. Eleven floating
PNGs and the 307980-byte floating CAML reached their tails. No
background transfer was observed.

## R253 directory lookup and surface metadata, 2026-12-26

The installed pair is in `D:/Unixnu-build/out/r253-apfs/candidate`.
The two A-slot backups matched R252. Both 96 MiB readbacks matched
R253. LUN4 primary GPT and recovery_a were unchanged. Roll back using
the R252 pair together. See `handset/install-record.json`.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `c556a59e2f1df627a2af0b3fc8273623031091ca51a145eaea4675c57c0fc132` |
| vendor_boot_a | `50597cc0bd65f92ea74dc875e9edfb58a698a6e81634739fd1ab7858f550cb2f` |
| kernel | `9da2f530d73eec5daec5c450cfa0c6cf34da22c856a49ff02385931f55fd7dbc` |
| Resident APFS | `2b15c42de4da26d8fab78059bf919d6016b091817655c71cb6e8f2baa560f58b` |
| Seven-module pack | `dff8b38f1c9f63f149a296607188b36bfa8ced415d6219677a350f8a3461de5c` |
| CDC, 9844300 bytes | `5c8ea733e8172ad9911e0f2ba1d7f5f6907556a557844f665727a44172e4196d` |

Resident APFS recovers a cold directory component from the inode NAME
xfield after checking the parent lookup, object ID and directory type.
The read-only 24A446 fixture uses XNU path reconstruction with simulated
vnode services. Both extension directories previously exhausted 16 cold
attempts. All four cold and warm cases now succeeded on the first try
with 58 disk reads. The multiply linked file retained its original
identity. See `path-review/case.log`. The separate directory test passed
on Windows and under ASan and UBSan on WSL.

The 24A446 IOSurface implementation now handles bulk selector 27, 22
mask bits, matrix and clear operations, and shared client state. The
build used the same 17-entry NativeMetalV2 addon and 917-byte command
line as R252. Windows ran 82 tests and WSL ran 113 with overlap. Four
display sanitizer checks, cpu-contract and native-xnu passed. The QEMU
checks exercised kernel entry with the matching inputs.

GOP 5 at 371.709 s showed the lock screen. The 27-sample Home swipe
ended at 394.410 s. GOP 6 still showed the lock screen. A longer
34-sample swipe ended at 424.199 s and GOP 7 showed the home screen at
427.941 s. The four 400 ms swipes in `handset-cdc/gestures.jsonl`
each delivered 52 samples. GOP 8 at 470.524 s showed populated Weather
and Calendar widgets. The background remained black. Both floating PNG
and CAML reads returned 4096 bytes. ClockPosterExtension still exited
twice. Neither liquid glass nor continuous panel integrity is qualified.

The 60-completion windows ending at 465.424, 466.993 and 468.741 s
reported 23.913, 38.231 and 34.333 FPS. They include inter-gesture
gaps. The settled desktop produced about ten copies per second.
Resident recorded touch points but lacked per-frame latch records.
Preserve the copy versus hardware latch distinction in future traces.

COM31 captured 610 seconds at a peak of 55.2 C and returned to COM10
at 1-2.2. All 12 previews passed CRC. XNU first logged at 35.628 s,
launchd at 38.912 s and SpringBoard at 240.553 s. Console handoff
followed at 247.350 s. The last preview showed the home screen at
630.823 s. Zero panic, watchdog reset or backboardd exit was recorded.
The 143 rate windows had a median of 80.936 FPS and a peak of 114.298.
PRESENT reached 8581 completions. The last queue sample showed 8497
swaps and 8496 retirements with no full waits, timeouts or missed wakes.
The 22 corpse records comprised 16 securityd, two ClockPosterExtension,
one each for linkd, logd, findmydeviced and IntelligencePlatformComputeServi.
There were 43 memorystatus rows. The first private VA failure requested
4096 bytes at 476.031 s. A 15-block root read used a single-page fallback
at 497.296 s. ROOTIO reported 64233 requests and zero failures.

## R252 display ownership, 2026-12-26

R252 was installed from `out/r252-surface/candidate`. The two A-slot
backups matched R251. Both 96 MiB readbacks matched and the LUN4
primary GPT and recovery_a were unchanged. See `handset/install-record.json`.
Use the R251 pair as the rollback. The early fence experiment in
`early-sample-unflashed` did not run on the handset.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `e11dfe01aff6609bf0f3a94c6166d9644b8d274c672eee612529b63b9e4ca87d` |
| vendor_boot_a | `11d22100ecf1241104d8304fb26f4cbb67348e4e22fadc4c7501773687e99259` |
| kernel | `71457461c8e69f1024fd59826f0dbe614a1780ba762fd1e41a6015937ceeedd0` |
| CDC, 3931731 bytes | `ae79dfeb1abee3ee57840a1c1db98c32fe30cbe53f38d28436f7018492a658e5` |

R252 retains the R251 copy-time fence. Each retained layer now holds
one category-zero IOSurface use until copy retirement. The 24A446
framework reads two 32-bit categories at shared offset 0x18. Failed
pushes release their temporary holds. Timeouts keep the accepted frame.
BGRA reads now wait for the producer and acquire cached rows. A mapping
failure completes the matching offer after unlocking. The arm64e
waitSwap object branches to completeSwap at offset 0x1730. Queue
samples include swaps, retirements, full waits, timeouts and wakeups.

Both display archives, the two-pass HID link, seven pack modules, EFI
and paired images were rebuilt. The native XNU file list still uses
R251 and older objects. Windows ran 70 tests and WSL ran 112 with some
overlap. Three display fixtures passed ASan and UBSan. The menu and
pair checks passed. The QEMU cpu-contract and native-xnu checks used
the final inputs with a separate kernel-entry fixture.

COM31 captured 610 seconds with peak temperature 51.3 C and returned
to COM10 at 1-2.2. No panic or watchdog reset was recorded. XNU first
logged at 35.744 s, launchd at 39.862 s and SpringBoard at 247.247 s.
The console handed off at 256.020 s. All 12 GOP samples passed CRC.
The lock screen appeared at 345.313 s. A 27-sample Home swipe ended
at 364.529 s with one press and lift. The final image at 630.625 s
still showed the lock screen against black. The collector misclassified
the injected press as physical and skipped the remaining swipes.

The last queue sample had 26906 swaps, 26905 retired and 27297 wakes.
Full waits, timeouts and missed wakes were zero. PRESENT reached 27121
completions over the capture. The 452 rate windows had a median of
116.132 FPS and a peak of 120.625. Only the DIRECT probe latched and
restored. Staging copies continued with display voting disabled.

There were 46 memorystatus rows and 19 corpse records. securityd had
15, ClockPosterExtension had two and linkd and IntelligencePlatformComputeServi
had one each. backboardd reached a wake limit with no recorded exit.
At 516.587 s a 45056-byte private allocation failed with 836736 free
pages. The 16 MiB linear gap counter does not account for guarded slots
or alignment. All 12 sampled tag 3 failures had matching successful
root read fallbacks. Five tag 29 failures have no verified caller.
ROOTIO ended at 63755 requests with zero failures.

## R251 service diagnostics and producer wait, 2026-12-26

See `out/r251-abi/handset/install-record.json`, `handset-cdc/record.json`,
`handset-cdc/gop/index.json`, `logs/final.md` and `audit-cache/README.md`.
R251 backed up R250 and verified the replacement A-slot pair by full
readback. Primary GPT and recovery_a hashes stayed constant. COM31
captured 610 seconds at a peak of 56.0 C without panic or watchdog reset.
The phone returned to COM10 at 1-2.2. USB was present with charging off.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `436c3902d6e013960e663157b6820055a45779be2b57649726dcc4aba7f96524` |
| vendor_boot_a | `02134206c5c803c05945f20c3557d3eb77b24fbc21104e814946d9597257050a` |
| kernel | `14d6ca49fe8533ee83eac3b9eed715ff1e5073983f2882d37fd5c207d7e6f75f` |
| CDC, 2835970 bytes | `aeeed5a1360bc934a8b4653f0a74ad776e378658b480b660608068033b1efe08` |
| R251 and R252 NGPUADD2 | `6afc595ac12d0431b587cfe29843fddf00ec348c5b9c9f531533b1d388667cf6` |
| NativeAdrenoMetal, NativeMetalV2 | `b32014d07bce681cb8066c435b43a7e4c5844c27bb45b4c0f469f9887ba72ce4` |

The 17-entry addon and 917-byte command line stayed unchanged. Check
the decompressed plugin and manifest in `preflight.py`. R251 rebuilt
kern_exit, kern_proc and bind_vnops from ordered replay. Of 1067 file
list entries, 901 have primary-source checksums. Three VM pager and
shared-region objects still select the staged sources. Review both
internal headers and their consumers together in an isolated rebuild.
Keep bounded VA pressure observations during the transition.

XNU first logged at 35.799 s and launchd at 39.874 s. SpringBoard
adopted PID 30 at 244.632 s. Console handoff followed at 256.874 s.
PID 30 exited with status zero and PID 283 adopted at 306.767 s.
backboardd PID 61 exited on signal 6 at 252.103 s. PID 166 recorded
a separate 45008-wake limit at 352.881 s. Six GOP samples passed CRC.
Frame 4 showed the lock screen at 336.699 s. Frame 6 showed App Library
at 391.739 s with a black background. Floating and CAML each transferred
4096 bytes. The background transfer remains unconfirmed. There were
32 touch presses and lifts with no refusals. The counters stopped at
3232 offers and 3231 staging copies. Sleep and a stalled queue could
not be distinguished. The single DIRECT probe retained CPU fallback.

The first securityd assertion identified Session.CommonImplementation.swift
line 124. Its own op 16 retried after ERANGE and returned 3925 bytes.
ClockPosterExtension received 1019 bytes and reached EXRunningExtension.swift
line 88, the invalid extension record path. The 20 corpse rows comprised
securityd 15, ClockPosterExtension 2, backboardd, linkd and
IntelligencePlatformComputeServi one each. There were 45 memorystatus rows.
The private VA failure at 496 s and eight large allocation failures
coincided with the first successful small scratch fallback for 11 blocks.
ROOTIO ended at 64519 requests with zero failures. See porting.toml
for pmap, outside memory and the seven-core EPSS transition.

## R250 verified root read and desktop, 2026-12-25

R250 was built from the working tree at
`f3f61cde9fcc6c4dbfc935ad17e4ef37f261367d` with local changes. It retains
the R245 arm64e NativeMetal addon, skip-prelink, read-only OwnerData,
volatile RAMFS and the Android menu. The R89 fileset path is separate.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `31d35715afa8f13207fe1ad7babfcfe91308904ab1c520469bc38a314306a386` |
| vendor_boot_a | `f6b2fd9ed92e3d5384f482f3c7128bd105bdfc79b279e5566aa97d0ef110c0af` |
| kernel | `4ff0995dbae9451c54ec6f49817f7741315d8fe3168451bfa800ac0caf71ecf7` |
| CDC, 12253509 bytes | `f87b64d79fd100884ede4c1a26952f58fb9e59854b19ce8af4f0653ba2335688` |

The R249 backup matched before writing the two A-slot images. Full
readback matched both images. The LUN4 primary GPT and recovery_a hashes
were unchanged. See `out/r250-root/handset/install-record.json`. COM31
ran for 610 seconds with a peak of 52.9 C and no panic or WD reset.
The console returned to COM10, 05c6:9008, at USB 1-2.2. SCPQ still
reported USB present and charging disabled.

XNU reported a 15032385536-byte span with 127942656 excluded bytes.
pmap_startup reported 3582242 page entries, 31236 excluded and one
unused. The managed count was 14904442880 bytes. All 16384 outside
pages were adopted and hw.memsize was 14971551744. This run did not
repeat the loader donation audit or the memory stress test. CPU1
remained the observer. The first seven-CPU sample at 40.906 s had
ready, timer and IPI masks of 0x7f and EPSS mask 0xe.

SpringBoard adopted its persona at 246.942 s. Boot console stage 20
handed off at 253.497 s after 201 paints and 2658 lines. The first
verified lock screen was GOP 4 at 331.611 s. GOP 5 at 361.617 s showed
the home screen with icons, a dock and populated widgets. GOP 12 at
616.925 s still showed the desktop. The background remained black
despite the PNG and CAML opens. Liquid Glass and motion artifacts
remain unqualified. All twelve GOP samples passed row CRC checks.
Use `nx769j_gop_preview.captures(raw)` on the original capture. CPU1
heartbeats interrupted pixel rows in frames 6, 8 and 12. Splitting
the raw bytes into lines before separating the observer stream caused
false errors. The nine previously decoded frames matched pixel for pixel.
See `out/r250-root/handset-cdc/gop/index.json`. These are GOP samples
without a panel camera.

One DIRECT latch and restore succeeded at 329.453 s. Ordinary presentation
still uses CPU copies and the GPU display vote remains off. The last
counter was 4838 completions. The 80 fps_milli windows had a median
of 10.002 FPS and a peak of 120.695. The desktop settled near 10 FPS.
Panel mode was 120 Hz. No matched gesture test was performed.

R249 recorded one failed root request. R250 retries a failed large
scratch allocation once at 4096 bytes. Transport and digest failures
stop the read. ROOT_EVENT distinguishes all three failures and logs
successful fallback. The last ROOTIO sample reported 66808 requests
and zero failures. No fallback occurred. The fallback was exercised
by host fault injection only. At 244.507 s the read and lock total was
4485 ms and verification totaled 60171 ms for 1337077 blocks. These
are accumulated worker times. They do not explain all startup latency.

There were no kalloc failure lines. A 4096-byte private VA request
failed at 641.226 s with 1276162048 of 1809616896 bytes occupied.
The 47 memorystatus records comprised 44 idle demotions and three
nonfatal soft-limit warnings. The 20 corpse records comprised securityd
(15), ClockPosterExtension (2), logd, IntelligencePlatformComputeServi
and linkd (one each). The first two processes still share the normalized
top PC 0x181edaf54. The securityd main image frame is +0x8de84.
The R251 assertion records above separate the two Swift failure sites.

### Comparable CDC counts

Count timestamped XNU messages once. Rate windows require fps_milli.
Use all PRESENT messages for completion totals. The comparison below
uses kernel time 300 s inclusive through 384 s exclusive. UI activity
and first-frame timing differed between runs.

| Run | Rate windows | Median FPS | Corpse allowed / failed | memorystatus |
| --- | ---: | ---: | ---: | ---: |
| R225 | 19 | 104.766 | 2 / 14 | 37 |
| R247 | 16 | 54.906 | 0 / 8 | 15 |
| R249 | 58 | 119.956 | 0 / 8 | 16 |
| R250 | 37 | 115.948 | 0 / 8 | 15 |
| R251 | 49 | 75.738 | 0 / 9 | 17 |
| R252 | 59 | 117.416 | 0 / 8 | 14 |
| R253 | 57 | 83.679 | 0 / 8 | 13 |

### R248 and R249 comparisons

R247 completed 610 seconds at a peak of 54.8 C. SpringBoard started
at 247.378 s. GOP 5 showed a desktop at 374.320 s. ROOTIO reported
zero failures. R248 changed APFS to one worker with no helpers.
SpringBoard started at 253.078 s. CPU2 reported a 692 us interrupt
mask interval against a 625 us limit at 352.743 s and the watchdog
reset the device. Peak temperature was 58.3 C. This run ended early.
The APFS trial showed no speed gain and remains opt-in.

R249 restored the R247 command line. It records up to eight callers
after a fatal interrupt timeout decision without changing the threshold.
The framebuffer logs the first success and first error per selector.
Selector 82 printed once compared with 1129 times on R247. R249
completed 610 seconds at a peak of 53.2 C. SpringBoard started at
249.119 s and the console handed off at 257.764 s. GOP 6 at 402.330 s
showed the desktop. All twelve previews passed, including frame 10
with an interleaved heartbeat. See `out/r249-irq/logs/gop/index.json`.
There were 7216 completions, 120 rate windows, 10 allowed corpses
and 11 refusals. ROOTIO ended at 59107 requests with one cumulative
failure. Three reports repeated that count. No timeout recurred on
R249 or R250. The original interrupt stall remains unexplained.

| Run | boot_a SHA-256 | vendor_boot_a SHA-256 |
| --- | --- | --- |
| R248 | `2e311a4617e94d3d149c63774d27c976c8c532a1f4133bc4572bbc4e09f08011` | `9f2fe8b7b2f38b35f5f8c74a43bf499ea11eae3e4888195849e97f7ba3cd7f9f` |
| R249 | `8fce8b828ef350edf83479fad5c30e938d1f9bf163cf8a91090940f339f5ae67` | `5010df385f7b109dbc1b9bdff47e40ed0f01354e3fc4f3675253ea8b4456d906` |

### Rebuild checks

An isolated export of XNU 12377.121.6 at ac9718f accepted 134 patches
in arch, SoC, OS and device order after repairing the CDC, Resident
desktop, csops and persona diffs. The ABI test parses all 53 device
patches and round-trips the five overlapping UBC and exec patches.
The active WSL cache still contains local source and diagnostic changes.
Clean replay is not proof of a byte-identical rebuild. R250 used the
staged objects and rebuilt storage, the two-pass HID link, the seven
driver modules, EFI and the paired images. The menu and 56642336-byte
XNUP passed verification. Full QEMU was omitted for this series.

R250 passed 25 Linux storage and panel tests, 14 ABI, HID, watchdog
and root tests, and a separate ASan and UBSan root test. Windows ran
109 pack, preview, UI and storage tests, including a native preview
with a heartbeat between hex digits and a separate loss case.
The host Data generator now
uses the same 26 SystemGroup names as the Resident importer. The 79
paths, modes and owners were identical before and after that host change.

The host swipe recorder now separates complete CPU1 messages before
reading acknowledgements, timestamps and console faults. An inserted
watchdog ACK could truncate a sample count from 32 to 3 or hide a DIRECT
quarantine. Replay rejects loss and reset records in a measured interval.
These fixes passed 31 timeline and recorder tests within the 109 tests
above. No R250 TL records exist for a retrospective gesture measurement.

## R247 audit and handset test, 2026-12-25

The handset was charged before the R247 test. USB 1-2.2 matched the
previous R246 image pair, GPT, recovery and slot A extents. The flash
wrote only vendor_boot_a and boot_a. Both images matched full readback
with GPT and recovery unchanged. See `out/r247-audit/handset/install-record.json`.

| Artifact | SHA-256 |
| --- | --- |
| boot_a | `8f91c3c960b6a660d615b70769c963f9c8089ca34fd1753569889ab9c0c0cc94` |
| vendor_boot_a | `2bb8c7d33ff513d77e6feb0407171d85db54665285bbcbbdb59a108782984c0a` |
| kernel | `3bee9ad56c2dd72fdbbfa39bd33362089258b67ef9a9964ef1abc18c8e21096f` |

The pack adds `--pmic-ro` to the capped SMP profile. It samples SCPQ
and QBG up to 128 times on the five-second key monitor cadence without
enabling BCL voting or writing charger registers. Do not interpret the
two power-on OCV values as a live fuel gauge. A changed sample retries
on the next tick. A failed transport or peripheral identity check
parks the reader. The inactive battery publisher is still present.

ROOTIO counts requests and 4 KiB blocks. read_ms includes disk lock
waits, verify_ms measures block verification and total_ms includes
allocation, copying and release. These are overlapping worker totals.
The 32-block limit is unchanged. Aligned one-page requests now allocate
4 KiB. Capture early boot separately from post-launchd service churn.

R232 took about 78 s from launchd adoption to logging, R233 about 124 s
and R234 about 212 s. The first shared region lookup also failed on
the faster R225. A failed initial lookup alone cannot explain the change.
R247 uses a 1400000 kHz request limit. The observed domain rates were
1286400, 1363200 and 1286400 kHz. All three CPU masks reached 0x7f.
The 70 C stop remains in force. The timing comparison changes multiple
variables and is not an isolated CPU frequency benchmark.

Windows ran 21 prerequisite and driver pack tests. Linux ran 31 panel,
AKS, QBG, battery, SMP and UFS tests. The sanitizer pass ran the new
root read loop test and repeated 13 QBG suite tests. The paired carrier
and six menu entries passed verification. Full QEMU was omitted.

## R246 device run, 2026-12-25

R246 keeps the R245 NativeMetal addon. On R245 the exit and descriptor
diagnostics were linked into XNU. The handset reached SpringBoard at
248.148 s, then panicked at 318.207 s on CPU5 after three completions.
The unwired write stack was IOMemoryDescriptor::writeBytes +0x11c,
writeOutput +0xf0 and AppleKeyStoreUserClient::externalMethod +0x114.
R246 bounds the output and prepares and completes the descriptor for input.
The securityd exits on R245 preceded this panic and need separate diagnosis.

The EFI console and the XNU worker share a 68-row layout and 20 milestones.
The worker polls every 125 ms and paints only changed logs until the first
display claim. The stage count indicates boot events, not elapsed time.
The host preview in out/r246-boot-console uses captured CDC and the XNU
font. It cannot verify physical panel color or flicker.

R245 passed CPU contract and native XNU QEMU checks. R246 used focused
AKS and panel tests (6 passed) and pair validation without a full QEMU run.
Both installs matched slot A readback at USB 1-2.2 with GPT and recovery
unchanged. The hashes below are boot_a followed by vendor_boot_a.

| Build | SHA-256 |
| --- | --- |
| R245 | `28af9f1906fa1a7ebd444cf396dd059bd6347804b790d4228612bc077a36bc55` |
| R245 | `984b1e9102a861d6f0c8fded4f9754a80d505ab17934e8135788c0c307c7f627` |
| R246 | `27cec3dac8b41ebd01400f9e0882228ab9a6fb3952bdc9d67dc44a5a9bb02e2d` |
| R246 | `a5cc0dc8f0ef9ae7efe91d41296d6ce2d0f0158ddb4c2d9e842fd891fe757fe2` |

### First R246 capture

The first trace under `out/r246-boot-console/handset-cdc` reports
14904442880 managed bytes after 127942656 excluded bytes, 3582242 pmap
entries and 16384 adopted outside pages. The VM reports 14971551744
bytes. Seven CPUs reported ready, timer and IPI masks of 0x7f. This is
boot evidence only. The stress checkpoint remains open.

SpringBoard PID 29 appeared at 245.036 s. The boot console handed off at
252.783 s at stage 20 with 164 paints and 2259 lines. GOP copies 1 and 2
show the Apple logo. Copy 6 at 328.045 s shows a clock on black with
the swipe prompt. The single DIRECT probe confirmed latch and restore
at 329.313 s. It does not establish continuous direct presentation.

ClockPosterExtension exited at 332.581 s before wallpaper PNG and CAML
opens at 332.866 and 333.064 s. USB disconnected immediately afterwards.
The same handset re-enumerated with a new XNU time base. There was no
panic line and the last available watchdog fault field was zero. The
reset cause is unknown. The first capture has 10 securityd corpses, one
ClockPosterExtension corpse, 13 memorystatus lines, 8 PRESENT windows
and a median of 112.928 FPS over those active windows only. R225 had
26 corpses, 97 memorystatus lines and 30 windows at a median of 103.639
FPS over 384.23 s. Durations and input differ. Neither trace establishes
a sustained motion rate or a flicker fix.

The first securityd stack in R245 and R246 has the same normalized
frame 0 (0x181edaf54 after slide removal) and frame 3 (main +0x8de84).
Identify the 24A446 caller before changing service behavior. Do not
infer visible wallpaper from successful opens. The expanded panel and
AKS fixtures also passed with AddressSanitizer and UndefinedBehaviorSanitizer.

### R246 reconnect and power audit

The new boot in `out/r246-boot-console/handset-reconnect` reached
SpringBoard at 244.986 s. Stage 20 handed off at 252.184 s after 166
paints and 2264 lines. CDC disconnected at 296.345 s before any wallpaper
open, with one completion, six securityd corpses and no panic text. The
operator reported an empty battery. Retest on a charged handset.

The NX789J snapshot in `~/nx789j-source-repo-lf` wires AKS descriptors in
MiniAppleKeyStore.cpp. RedwoodBattery.cpp publishes ADSP readings through
IOPMPowerSource. The R246 framework selects Nx769jBatteryStubs.cpp.
In kernel.unstripped Nx769jBatteryReport at 0xfffffff007c73d58 is a
single ret. The ADSP predicate returns false. The key monitor checks
for a non-null callback, which the stub satisfies. R246 also omits
nx769j-batt=2 and the read-only gauge selection. Flags alone cannot
publish data. Check the linked provider, fresh readings and power source
publication on cable transitions. USB presence does not prove charging.

## R245 NativeMetal build

The R89 NativeMetal base is 24d15979. Apply all eight patches in series order.
The staged source is `out/r245-metal-shadow/NativeMetal`. Patch 0008 uses an
RGBA shadow for the proposed R8 plus RG8 format 542 layout. The 420F hardware
descriptor subsamples plane one. Validate color order, alpha, CPU blits and
pacing on the device. Packed CPU blits currently reject split surfaces.
Keep the existing DIRECT probe and CPU fallback during this comparison.

The macOS QEMU build in `~/unixnu/r245-metal.oOkGgm` completed with Xcode
iPhoneOS 26.5 and the nine existing arm64e Mesa archives. The archived Mesa
worktree points to a missing Git directory. The earlier build manifest
records 85fda3b3. The archive hashes are recorded in `mesa-archives.json`.
The builder accepts the split IOSurfaceRef and IOSurfaceObjC SDK headers.

The plugin, nm-gpubench and vktest passed strict ad hoc signature verification
with 4096-byte pages. The arm64e plugin contains the RGB444 layout guard.
Its SHA-256 is `b32014d07bce681cb8066c435b43a7e4c5844c27bb45b4c0f469f9887ba72ce4`.
The host copy in `out/r245-metal-shadow/mac-build/build/signed` matches all
five manifest entries. The resident addon replaced the plugin and retained
the other 16 entries. The GPU module and static trust hashes were updated.

## Current memory stage, 2026-12-24

The handset was found running R227, with CDC at USB 1-2.1. Its first
capture reports 14904442880 usable bytes, 127942656 excluded bytes,
3582306 pmap page entries, and zero outside adoption. The supplied R227
flash helper has no final install-record.json. A later flash must compare
full backups with the R227 candidate hashes before writing.

A fresh 180-second CDC capture is saved as
D:/Unixnu-build/out/r227-dram/cdc-resume-0007.raw. It contains 34
PRESENT windows, zero corpse lines and zero panics. Peak TSENS was
61.7 C. The capture has 560324 bytes, SHA-256
f8811f835708973f3699431c690fc53de57e4454d8651d0c26e1da04fabcb1c6.
The R225 reference had 30 PRESENT windows, six corpse lines, 44
memorystatus lines and peak TSENS 64.1 C in a longer boot capture.
The periods differ, so these counts do not establish a rate improvement.

R229 keeps the R225 kernel and the R227 RAMFS input. It changes the
loader and memory pack module to claim and publish a 64 MiB allocation
outside the high span. Adoption must match the allocated ADT run, zero
refused pages and XNU max_mem_actual. The host ownership and driver
framework suites passed 12 tests. Device validation is pending.
The R227 panel screenshot request timed out at 90 seconds. Its partial
sidecar is panel-before-outside.bin. No validated PNG was produced.
R228 was superseded before installation after correcting the labels for
hw.memsize and max_mem_actual against kern_mib.c. R229 passed both
EL1 entry cases and the split carrier check before the next phone test.

The active goal remains seven XNU cores, large DRAM and GPU direct
presentation at measured 120 FPS with valid panel pixels. Complete the
memory evidence before expanding the XNU CPU mask. CPU1 remains the
observer. Establish exclusive XNU UFS ownership before admitting CPU0.
Enable EPSS votes after the seven-core timer and IPI masks agree. Resolve
Resident GPU submission before DIRECT and GPU display votes. Keep the
R89 fileset and prelink fallback separate.

### R229 outside adoption device result

The phone adopted all 16384 outside pages and refused none. Both
hw.memsize and max_mem_actual were 14971551744 bytes. The memory
module checked these against the EFI allocation published in the ADT
and the high-span boot arguments. The high usable total stayed
14904442880 bytes, with 127942656 excluded bytes. The pmap startup
reported 3582267 entries and 31236 excluded entries.

Both startup entry cases and the pair verifier passed. Full boot and
vendor readback matched the candidate. Recovery and GPT hashes stayed
unchanged. See D:/Unixnu-build/out/r229-outside/handset/install-record.json.
The capture has 17 PRESENT windows and five corpse lines. At about
395 seconds launchd requested a userspace panic for unexpected exec of
non-platform /usr/libexec/corerepaird. The watchdog returned to same-path
9008. The collector ended on disconnect before its planned 420 seconds.
This run establishes adoption and size accounting. It does not establish
long-term stability, pressure recovery, pixel correctness or 120 FPS.

R230 uses the same donations and adds the opt-in allocation check. Its
thread was scheduled successfully at 31.382 seconds. The first pass allocated 402653184 bytes, below its 512 MiB ceiling,
checked 98304 high physical pages with zero errors and released them all.
Allocation stopped the test after this pass. No low physical pages were
selected by this allocation test. Long capture is pending.
The checker holds up to 512 MiB, with one 64-bit check word per
4 KiB page, and releases every allocated chunk on every pass. It does
not fill every byte. Its pack and loader were rebuilt and both EL1 cases
and the split carrier verifier passed before flashing.

### Multicore reference review, implementation pending

The clean C:/AsulTop/UniXNU-NX769J-r89 worktree is at main 2ca7066.
Its board.toml selects cpumask=0xfd, smp=1, SPI/self IPI diagnostics and
CPU1 observer. The local NX789J reference tree is at
2399474bf91ca7bde0b535b628e609440dfd3cf6.

The current resident loader has NX_LOADER_XNU_UFS, so it skips its EFI
read loop and marks the page online=2 before CPU2 starts. CPU0 still
runs the EFI screen/service loop and has not been released through PSCI.

XNU assigns logical IDs in enabled ADT order. With 0xfd and physical
CPU2 as boot CPU, physical CPU0 becomes logical 0 and the boot CPU
becomes logical 1. The selected ArmCpu::drainPending starts at logical
1, so it would omit physical CPU0. ObserverSmp.h assumes boot physical
CPU0 at logical 0. Both need topology-aware changes before seven-core
acceptance. A command-line-only change cannot establish this state.
The memory stage is still under device validation. No multicore change
has been installed in this stage.

### R230 completed capture and R232 CPU0 isolation

R230 finished its 360-second capture with 1446904 bytes, SHA-256
c172bb2830b3e8112ad0170ed9c95547406763c98fbfe442e0ee7421e0cdafef.
There were 94 timestamped PRESENT windows, five corpse lines and zero
panics. Window rates ranged from 0.806 to 120.235 FPS. Peak TSENS was
61.7 C. These windows include startup, animation and idle intervals.
They do not establish sustained 120 FPS or validated panel pixels.

R232 used --release-cpu0 and nx769j-epss=0 with the single-core mask.
The loader admitted release only after native UFS ownership and observer
acknowledgement. The memory module reported release_requested=1,
AFFINITY_INFO=1 and storage_owner=2. CPU0 was OFF while CPU1 continued
CDC and CPU2 booted XNU. All seven driver modules reached ready.
The 240-second capture has 240217 bytes, SHA-256
54d0843bb101abee379dae2b5334cdd5d00cd87859d668c21b337b5076ef058d.
It has four corpse lines, zero presents, zero panics and peak TSENS
62.1 C. CPU0 isolation passed; UI behavior still needs validation.
The original kernel and all firmware allocations remain reserved.

R233 stages the seven-core mask with EPSS and GPU display votes disabled.
It also rebuilds the current CDC archive to satisfy the display preview
interface that is absent from the frozen R225 archive.
ArmCpu staging preserves the selected component source checkout and
uses its recorded compiler flags and the IOPlatformExpert compile
working directory. The board inserts the adapter build immediately after
component:ArmCpu. The pending queue now admits logical CPU0 while
skipping the actual boot CPU. ResidentSmp verifies the physical targets,
startup results, processor counts and timer/IPI progress separately.
Device measurement is pending.

### R233 thermal stop, R234 EPSS requests and R235 panel handoff

R233 reported seven available CPUs and reached ready=0x7f, timer=0x7f
and ipi=0x7f by 71.123 seconds. User space subsequently reached
backboardd. At 172.137 seconds TSENS reported 88.8 C, following 39.0 C
five seconds earlier. The host immediately requested EDL under the
70 C stop condition. This run did not complete its 360-second capture.
It establishes CPU startup and interrupt progress, not desktop stability.

R234 added an explicit 1200000 kHz request ceiling after all seven-core
masks were complete. The R89 LUT and single-request-slot checks passed.
Domains 1, 2 and 3 changed requests 28, 36 and 31 to row 6, with matching
readbacks. The steady state registers reported 1190400, 1248000 and
1190400 kHz. Domain 0 was not written. The native thermal worker now
trips at 700 dC and reports individual hot groups.

R234 completed 360 seconds with peak TSENS 51.3 C, five corpse lines and
zero panics. The 370479-byte log SHA-256 is
0876eead8644ff6b2578d65d8c79f047fdbd73b31c3e07823ab2aa03e6338a32.
The periodic PRESENT status rows had zero offers and zero completions.
They do not count as frame windows.

The CPU0 release change omitted the panel acknowledgement. The native
frame path retained its first frame while waiting for display_ack from
the EFI loop, which no longer ran. R235 publishes display_ack after the
last EFI paint and before CPU2_ON, then powers CPU0 off. It retains the
R234 kernel and driver pack. Its loader metadata records the transfer.
The retained EFI mode keeps the original request/ack loop. R235 restored presentation on the device. DIRECT and GPU display votes remain disabled.

### R235 lock screen and R236 allocation handling

R235 kept seven available CPUs with timer and IPI masks at 0x7f, and
reported 14971551744 bytes in hw.memsize. The late attachment has
643295 bytes and SHA-256 23764dc10a16a819cbe335ded7215c67bd625195fc3f38b68294778eb0d16e5c.
There are four CRC-validated 1116x2480 previews under
D:/Unixnu-build/out/r235-panelack/previews. Copy 384 at 346.857 seconds
shows the iOS lock screen. The replay checks every row and does not
synthesize an early boot marker. The preview samples the CPU-copy
presenter. It does not qualify a DIRECT latch or motion.

The measured windows span 0.771 to 119.969 FPS. The last recorded
completion count was 541. Subsequent bindfs reads returned ENOMEM and
ubc_cs_blob_allocate panicked at the null allocation assertion. The
watchdog returned the handset to same-path 9008 before 600 seconds.

R236 propagates KERN_RESOURCE_SHORTAGE from the Resident UBC allocation.
Mach-O load and fcntl retain their original failure handling and
signature validation. A local kalloc diagnostic reports the first 16
failures and subsequent powers of two with the VM return, tag, free
pages and live large allocation bytes. Its source and prior objects
are saved with the trial artifacts. This diagnostic is outside the
ordered repository series.

### R236 kernel VA failure and next comparison

R236 continued past the R235 panic time. At 375.517 seconds the first
large allocation failure was 131072 bytes with KERN_NO_SPACE and
1005889 free 4 KiB physical pages. The private data VA range was
1341 MiB and live large kalloc totaled about 251 MiB at that instant.
A later 49152-byte allocation returned the same error. A free-page
count does not describe the available space inside a VA range.

The R236 600-second capture completed with no panic. Its 2179737 bytes
have SHA-256 48e8849ea1e241b0c037453b07329d5b7e1ca6d1366c5c2264caa1af79a893a9.
It recorded 6421 presentations in 107 rate windows from 0.767 to
120.262 FPS, 12 allowed corpses, 67 refusals and a peak of 44.0 C.
Eleven complete GOP previews show the lock screen prompt at copy 269
and a black screen with a spinner from copy 4288 through copy 6229
at 589.662 seconds.

R237 is a built candidate for a single opt-in lease submission. It
tests one offscreen splash allocation after 120 staging completions,
requires both VIGs to retain the original source and returns the
frame through CPU conversion. It keeps GPU display votes off.
The image has passed the split carrier and both EL1 entry cases.

R238 tests a 262144-page compressor budget and records the private
data VA range size, occupancy and largest gap if the error recurs.
It keeps the lease probe off to isolate the VA change. Both trial
kernels preserve the four high-bank donations and the 64 MiB outside
allocation.

R238's handset reported 3582241 pmap page entries, 31236 excluded
entries, 14904442880 managed bytes and 14971551744 usable bytes. All
16384 outside pages were adopted. The data-private VA range rose from
1341 MiB to 1598 MiB. The first periodic sample with ready, timer and
IPI masks all at 0x7f was at 42.573 seconds, with EPSS domains 1–3 active.

In the 300–384 second kernel interval, R225 recorded 19 PRESENT windows,
2 allowed corpses, 14 corpse refusals and 18 memorystatus messages.
R238 recorded 78 windows, zero allowed corpses, 41 refusals and one
memorystatus message. R236 had 20 timestamped allocation failure
diagnostics in that interval. R238 had zero. The runs are independent
boot captures with no matched UI gestures. R238 previews at 362.088,
387.094 and 457.104 seconds show the iOS lock screen.

The R238 baseline finished at 600 seconds with 6281937 CDC bytes,
SHA-256 f0f46db4593219e295882043f0becfd3e14634ff192ecbdf66e80c4e8ad7c655,
24541 completions, 407 rate windows, 11 allowed corpses and 56
refusals. The peak was 45.9 C. The capture has zero panic or large
allocation failure diagnostics. A separate CDC home gesture received
an end acknowledgement with 27 samples. The 617.150-second GOP
preview still showed the lock screen. The digitizer edge wrapper
reported one edge contact and no skipped children after the gesture.
R89 main at 2ca7066 uses the same Goodix coordinate path. Resident
publishes the IOHIDFamily catalogue from its embedded family, so the
HID report acknowledgement alone does not establish UI handling.

R239 packages the same kernel and driver pack with the three-pass
memory diagnostic enabled. The split carrier and both EL1 cases
passed before handset testing. Both active-slot images matched full
readback. The handset reported 14971551744 usable bytes and 16384
outside pages adopted. The three passes each allocated and released
536870912 bytes. By 244.263 seconds, the cumulative check count was
393216 high pages with zero pattern errors. The allocation selected
zero low pages. These counts describe page checks across passes and
may include physical pages reused between passes.
In the same 300–384 second interval, R239 recorded 51 PRESENT
windows, zero allowed corpses, 15 refusals and one memorystatus
message. The 600-second recording has 6049952 bytes, SHA-256
a50470922457c9d75a3146ea90a2a82ce679ce4da8e93bf4aab8f0aff6cb02fd.
It has 23521 CPU-copy completions in 392 windows, 10 allowed corpses,
26 refusals, five timestamped memorystatus messages and a peak of 44.8 C.
There are no panic or large allocation failure diagnostics. The last
complete GOP preview at 562.547 seconds shows the lock screen.

R240 is the isolated lease follow-up with the R238 compressor budget.
The split carrier and both EL1 cases passed. The handset capture is
6139805 bytes, SHA-256
cb0c55b425191c389526d3f6c3f6197a99e0a642697559780afdc3511bef04c7.
At 341.577 seconds the probe reserved slot 0 after 120 staging
completions, mapped 11071488 bytes, imported the splash span and
returned Method 19 success. PIXEL seq=121 reported 2790 samples and
zero mismatches. The later GOP preview at copy 312 still showed the
lock screen, so the offscreen lease did not blank the panel. The
600-second capture recorded 23821 CPU-copy completions, no panic and
no KERN_NO_SPACE. Eleven complete previews from copy 312 through
copy 22609 show the lock screen with an advancing clock. DIRECT
scanout is still unproven: the probe restored CPU conversion and
left both VIGs on 0xe3940000.

R241 keeps the R240 command line and rebuilds the resident presenter.
After the same successful lease it maps slot 0, writes both VIG
addresses to 0xe43d0000, waits for a paired latch and a frame
advance, then restores 0xe3940000 before the CPU copy. Host tests
cover the latch helper. The rebuilt kernel is
f0e08b374ca8cca35d1cbf954cc4e12394d0641187b1f12f96d403765aa18200,
the driver pack is
637def26a3c6e73d4c131875c1edc13af1a77b3efb00b5cb9c747129fe36ed8e,
the loader is
224fa80c74f2ceee701c422377fe8ddfe7f836520f1a14d3008fbf34b7d4fb56,
boot_a is
e7ec20c5cf22c2be68e54a47877611c04d551b53d378c1bcc2ab555f33f2dff2
and vendor_boot_a is
641a8a3ed9e20468ceec3dd8080e42547a28e469ee2b755773324b9793e01e0a.
Pair check and both QEMU EL1 cases passed. Device latch evidence is
pending.

R242 keeps the same command line and retries a failed splash restore
once before the CPU copy resumes. The rebuilt kernel is
e008ce8f7c2e79cc8ddbe325b134b28cca6a7d1955a9f430c56b5704b8809d99,
the driver pack is
83f00c621f6679f2fdc7728f91a70f3983a67a889418308de1741d1b6e08f253,
the loader is
d3c6e6f986a0bf0a815bc172b6e360c455afef00e0ccec30cfc38279449d9a43,
boot_a is
d05f77fce281accdef8ae3351b7457bf59caca4c6694a473e5c51ccaa3b46a74
and vendor_boot_a is
84b736fb1c7ff4362a600a59e1a02f9d27a8e5d96507ade26e0004f1f511ac22.
Pair check and both QEMU EL1 cases passed. The phone is still on the
HyperOS charging pair. Device latch evidence is pending.

After the R240 capture the phone stayed on the EFI banner
`STARTING XNU ON CPU2` with no later console. That banner is the last
EFI paint: the loader then starts CPU2 and powers CPU0 off, so later
XNU logs appear only on CDC. A read-only A-slot check still matched
the R240 pair. The phone then returned to 9008. On 2026-12-24 the
host restored HyperOS4 boot_a
33509cf0fdaea23a18c204fd79a837a365eee7bcbe1bbbbaee9129981f0ba087
and vendor_boot_a
8bb1336cf6da36a8e8105ee11465747ac191ed9c018ba76e267e12f73b576906
so the handset can boot Android and charge. Full readback matched.
GPT and recovery_a stayed unchanged. userdata, unixnu and UEFI were
not written.

## Follow-up on bdf28e4 with local changes

### R215 service identity and first SpringBoard abort

`package/drivers/Nx769jServicePorts.c` supplies the resident Mach v1
callbacks. Each service owns a distinct reference-counted identity.
Forward connections inherit that identity and only match the issuing
service. The callbacks preserve the default message policy for a labelled
port. This is not a full sandbox implementation. The nonresident build
does not install this provider.

The R215 phone printed the registration marker at 26.032 s. At 117.925 s
the peer check returned a 44-byte response. The server then read class 10
command 39, and lsd received a ReplyContainerSet under mobile/Containers.
It queried classes 12 and 13 and replied to other clients. There were no
lsd aborts. backboardd opened AppleCLCD and submitted a 1116x2480 RGhA
swap. The conversion worker returned two replies. No PRESENT line or
decoded Home Screen was captured.

SpringBoard exited with signal 6 at 146.106, 146.768 and 151.847 s.
launchd began shutdown at 152.939 s. The lsd and backboardd exits were
SIGTERM during shutdown. At root unmount, vnode_rele_internal detected
a negative count on a VT_OTHER directory. The watchdog returned the phone
to 05c6:9008 on 1-2.1. CDC ended on disconnect before 240 s.
The last normal temperature sample peak was 58.7 C across the capture.

R215 files are in `D:\Unixnu-build\out\r215-service`. Both QEMU cases,
the pair test, GPT comparison and boot/recovery readbacks passed.
The 355238-byte CDC log SHA-256 is
`68763fb545e907532829cea6e3a2427378387c1a57a4ee595c3a69ab07a2642d`.
The verification record lacks a finished timestamp due to the reset.

### R212 to R214 XPC check-in

R212 showed seven command 39 attempts from the first lsd. The client
received port-destroyed and send-once notifications without a container
reply. Changing the mobile persona ID to 501 on R213 reproduced the same
sequence. R214 restored ID 1000. Both R212 and R213 recorded 16 lsd exits.

On R214 the server received the XPC check-in (0x77303074) and sent MIG
request 3240 (0xca8). The generated mach_port_server.h maps 3240 to
mach_port_is_connection_for_service. Each reply was 36 bytes and the
connection closed before the server read command 39. With no v1 message
filter provider the source returns KERN_NOT_SUPPORTED at this check.
The trace captured the message size and ID, not the return code.
R214 recorded 15 lsd exits in 165 seconds and zero presents.

Local rounds are r212-reply, r213-mobile and r214-peer under
`D:\Unixnu-build\out`. Each passed both EL1 cases, the split carrier
test and full pair readback. The three local XNU diagnostic translation
units are temporary and are outside the board patch series.

### R210 and R211 container requests

R210 added `/private/var/containers/Data/ProtectedSystem` after three
failed opens on R209. Seven requests from the first lsd carried class 10,
ID 1000 and the primary persona identifier before the abort. R211 confirmed
command 39, flags 3 and explicit 18. The experimental
`-apfs_shared_datavolume` reached launchd but did not stop the aborts.
The build default was restored after this trial. The user manager's
ephemeral-volume skip message is also present on the older R136 UI path.

Both kernels passed the two EL1 tests. Each phone capture showed 16
timestamped lsd exits, no SpringBoard or backboardd exit and no PRESENT
line. See `r210-query` and `r211-shared` under the same output root.

### R209 primary persona query

The RAM mount created 116 directories after adding the user manager
skeleton, up from 108. Both QEMU cases passed. The phone ran the new
kernel `b2506982d38f510f0f1aa8d2dc2726b6eb361457b5941826da59c0317c5ccebb`.
The collector counted 16 lsd exits in 180 seconds. No present was logged.

The first lsd abort returned into the function that looks up a user
container. Its identifier was `com.apple.containermanager.primary-persona`.
The call immediately before abort refers to the string
`Could not get user container URL! Must abort.` in 24A446. Other LSERR
strings in the dump describe adjacent branches. They are not proof that
each individual branch executed. In particular the lsd.iconscache rename
and the missing preference files do not identify the failing user query.
Use `D:\Unixnu-build\out\r209-user\handset\cdc.raw` and the corresponding
`install-record.json` for the pair and rollback hashes.

### R208 path capture

The first lsd abort now includes the full paths. Both openat failures
refer to `/Library/Preferences/Logging/com.apple.diagnosticd.filter.plist`.
The two missing files under the mobile MobileCoreServices preference
directory are `com.apple.launchservices.secure.plist` and
`com.apple.LaunchServices.plist`. The call order was openat, sem_open,
stat64, successful persona calls and then abort. ENOENT alone does not
establish which operation caused the abort.

The container manager opened `systemgroup.com.apple.lsd.iconscache`, failed
to open its metadata plist, created a temporary deletion directory and
renamed the original group. A bare directory at seed import does not
establish a usable container. R208 captured 17 timestamped lsd exits in
205 seconds and no PRESENT marker.

Local files are under `D:\Unixnu-build\out\r208-path`. The live XNU
diagnostic source is saved in `~/unixnu-out/r208-path/systemcalls.c`.
Use `handset/install-record.json` for hashes and `handset/cdc.raw` for
timing. The split carrier passed the pair check and full readback.
The native QEMU entry check matched 64 linked blocks at slide zero.

For the QEMU entry test pass `--resident-inputs <round>/inputs` with
`--adt <round>/inputs/devicetree` and `--kernel <round>/candidate/kernel.macho`.
Use the separate EFI build with `--xnu-entry --qemu-test`. It maps the three
payloads declared by the ADT. The phone FV performs the driver pack handoff.
The entry-only test does not boot iOS.

## Historical R207 baseline

- The handset ran r207. CDC `1209:316e` serial `NX769J24A446` is
  on COM30/COM31 at USB `1-2.1`. The last capture ended with the watchdog
  still fed and no panic.
- Pack bring-up passed. Personas 99, 1000 and 1001 exist. launchd adopted 99.
  SpringBoard pid 29 and backboardd pid 64 adopted 1000 and stayed alive
  through the 240 s capture.
- lsd still aborts in a loop: 34 exits, status `0x6`. The abort stack is the
  same LaunchServices path as r204, with `STK_ASC` still `com.apple.Laun`.
- r207 proved the persona syscalls now succeed. First lsd pid 117 dumped
  `proc=1000 current=1000`. `persona` PIDINFO (`c=494 a0=0x6`) and GET
  (`c=494 a0=0x4`) both returned `e=0`. r203 had the same calls returning
  ESRCH (`e=3`).
- SpringBoard UI was not reached. The capture has no `NX769J PRESENT` line
  and no decoded Home Screen frame.
- Remaining lsd failures after persona success: two `stat64` ENOENT calls,
  `sem_open` ENOENT for `com.apple.lsd.firstboot`, two `openat` ENOENT
  calls, then `__pthread_kill` signal 6. The r207 ring did not copy the
  `stat64` paths; r203 recorded those paths under
  `/private/var/mobile/Library/Preferences/com.apple.MobileCoreServices/`.

## R207 hardware state at capture

| Item | Value |
| --- | --- |
| Target | iOS 27.0.1 24A446, Darwin 25.5.0, XNU 12377.121.6, iPhone17,2 / D94AP, 4K resident |
| Installed pair | r207 `boot_a` + `vendor_boot_a` |
| USB after capture | CDC COM30/COM31, not 9008 |
| Flash window | 2026-12-23 18:49:30 to 18:53:43 Asia/Shanghai |
| Writes | LUN4 `vendor_boot_a` LBA 281670/24576, then `boot_a` LBA 112006/24576 |
| Readback | both hashes matched |
| Untouched | userdata, unixnu, UEFI, slot B, recovery, GPT |

r207 hashes:

- kernel `50766edb3f2371ff415224bf4dd2bcc6211b44690b4524ce11074403b4dcc82e` (23836944 bytes)
- pack `d3955f0287c5878b2a4bcfe8137e7d9f0e609bf84fe9534eaadbc0a8094d82b7`
- loader `d0252f8b603e92729132c1a5072df85cbd8def5e701b2b2a0e88943dd344ddf3`
- `boot_a` `6d44c67e6e2cbde06962f28c88555b1402401d4b367dc3f1a98439c2c95085dd`
- `vendor_boot_a` `d22316f4acf68bd3011c0a08b1dedc9ec8e088a6ee5fab929fb7cf45e5759b89`

Local artifacts, not in Git:

- Windows candidate: `D:\Unixnu-build\out\r207-bank\`
- CDC: `D:\Unixnu-build\out\r207-bank\handset-r207-flash\cdc-r207.raw` (241579 bytes)
- install record: `D:\Unixnu-build\out\r207-bank\handset-r207-flash\install-record.json`
- WSL kernel: `/home/alivn/unixnu-out/r207-bank/relink/`
- WSL pack: `/home/alivn/unixnu-out/r207-bank/pack/`

## Flash and recovery rules

Write only the active A-slot `vendor_boot_a` and `boot_a`. Verify GPT first.
Require SHA-256 readback of both partitions. Never write `userdata`,
`unixnu`, UEFI, slot B or recovery.

CDC to EDL: drain COM30/COM31, then
`python scripts/request-nx769j-edl.py --port COM31`. Match `05c6:9008` at
USB `1-2.1`. COM numbers change.

The r207 flash helper is `D:\Unixnu-build\out\r207-bank\flash-r207.py`. It
follows the r194/r206 pattern: EDL, write vendor_boot_a, write boot_a,
readback, reset, 240 s CDC on COM31.

Rollback images still on disk:

- r206 `boot_a` `fe5a6d4da821caff1369375c1950d68e8628c0cbf10f8c0e43b20c226c4ff1ac`
- r206 `vendor_boot_a` `e054d2b99343f5c0cde97466d7c2ca863bab1b65cd44eb15b8a5ed0b2af6697f`
- R93b `boot_a` `2c907cca7f3280ea22015241096ca90567e7557393f2dd037bd9a9ee6f419bff`

r206 is the last image before the spawn bank-order change. R93b is the older
bootable rollback named by the XNUP migration notes.

## What r204 through r207 established

### r204 diagnosis

Resident boot reached SpringBoard activation and AppleCLCD 1116x2480, then
lsd aborted. r201/r203 syscall dumps showed persona PIDINFO/GET ESRCH,
LaunchServices prefs ENOENT, getuid 501, then abort. Leading theory: missing
personas and missing container directories.

### r205 persona and seed

`package/drivers/Nx769jPersona.c` creates persona 99 (`system`, uid 0),
1000 (`FEEDEEEE-DDDD-CCCC-BBBB-0000000001F5`, uid 501) and 1001
(`systemproxy`). `nx769j-resident-persona.patch` adopts after spawn and
execve. The seed gained mobile
`Containers/Data/{InternalDaemon,TempDir,XPCService,VPNPlugin}`,
`Containers/{Temp,Staging,Bundle/Application}`,
`Library/Preferences/com.apple.MobileCoreServices`, and the matching system
container roots.

r205 panicked immediately after `DRIVERPACK definitions=pack`. The reused
r204 pack still called r204 `SecureDTLookupEntry` `0xfffffff007c071a0`.
r205 moved that symbol to `0xfffffff007c071c0`. The packed call landed in
`SecureDTFindNodeWithStringProperty`. Any kernel relink that moves pack
symbols requires rebuilding all seven pack modules.

r205 also omitted `--owner-disk ro`, so `nx-owner-disk=1` disappeared from
the command line. Later prepares restored it.

### r206 pack rebuild

r206 rebuilt the pack against the r205 kernel and restored `--owner-disk ro`.
Handset CDC: pack PASS, `SystemGroup directories added=108` (r204 was 96),
`persona ready system=99 mobile=1000 proxy=1001`, launchd adopted 99,
SpringBoard/backboardd/lsd adopted 1000. lsd still aborted on the same
unslid frames. The r206 kernel no longer printed the lsd syscall ring.

r206 hashes: kernel `9d575c732173659329308a9ef9a0c4c6b9e2ce688dfacc109f8b0d30f9d40b3f`,
pack `5db8e1578c2c5b1dd1c2ec7f2c1906d71cd28a556d4f468caa7ea68a7a88300f`,
boot_a `fe5a6d4da821caff1369375c1950d68e8628c0cbf10f8c0e43b20c226c4ff1ac`,
vendor_boot_a `e054d2b99343f5c0cde97466d7c2ca863bab1b65cd44eb15b8a5ed0b2af6697f`.

### r207 spawn bank order

`posix_spawn` calls `task_bank_init` before `NOTE_EXEC`. Persona GET reads
the bank snapshot, then falls back to the proc persona only when no voucher
is present. r206 adopted after that snapshot, so GET could still see the
parent persona.

r207 adopts on the spawn path immediately before `task_bank_init`. execve
already adopted before its bank init. The later NOTE_EXEC call remains and
logs `persona keep` for lsd.

Handset result: at abort, lsd persona is 1000 and GET/PIDINFO succeed.
Adopt-time logs still print `current=99` because the spawn bank is not
initialized yet, and the later keep log can still observe 99. The abort
dump is the userspace value: `current=1000`.

r207 moved `_SecureDTLookupEntry` to `0xfffffff007c07360`. The pack was
rebuilt and the platform module bound that address. `NX_KERNEL_SPAN` became
`0x17f0000`. Pack slots stayed at `NX_PACK_TEXT_OFFSET=0xcf8000` and
`NX_PACK_DATA_OFFSET=0xd90000`.

## Source that the next boot depends on

Uncommitted repository files for this wall:

- `package/drivers/Nx769jPersona.c`
- `package/drivers/Nx769jResidentBootstrap.c` weak `nx769j_persona_ensure`
- `patches/xnu-12377/nx769j-resident-persona.patch`
- `patches/xnu-12377/series` ends with that patch
- `package/storage/Nx769jResidentSeed.inc` container and prefs directories
- `scripts/build-nx769j-driver-framework.py` compiles `Nx769jPersona.c` in
  resident mode
- `scripts/test_nx769j_resident_prereqs.py`

Live XNU tree, not the Git repository:

`/home/alivn/unixnu-out/r130-resident-4k/nx769j/ios-27.0.1-24A446/nx769j_ios27_resident/tree/.cache/xnu-work`

Temporary diagnostic edits live only there:

- `bsd/kern/kern_exec.c` spawn/execve persona hooks; backups `*.r205.bak`
  and `*.r207.bak`
- `bsd/dev/arm/systemcalls.c` lsd abort stack plus a 64-entry syscall ring;
  backup `systemcalls.c.r207.bak`
- `bsd/kern/kern_exit.c` dumps the ring on lsd exit

A clean patch apply from Git will not restore those diagnostic dumps. The
persona adopt order is in the repository patch and must be reapplied to a
fresh tree.

## Rebuild sequence used for r207

WSL Ubuntu-24.04, tree above, toolchain
`/opt/unixnu-linux/CommandLineTools/usr/bin` and `/opt/unixnu-linux/llvm/bin`.
`llvm-nm` is `/usr/bin/llvm-nm`.

1. Compile `kern_exec.o` and `systemcalls.o` from the XNU compile records.
   Strip the trailing comma from the JSON first.
2. Rebuild `libNX769JDrivers.a` with
   `scripts/build-nx769j-driver-framework.py` and `XNU_RESIDENT_IO=1`.
3. Relink with `scripts/relink-nx769j-resident.py --ufs-build`. `--out`
   must not already exist. r207 reused the r205 UFS, display and APFS
   archives and rebuilt only the driver archive.
4. Rebuild all seven pack modules against the new unstripped kernel.
   Confirm platform `SecureDTLookupEntry` matches the new kernel.
5. Copy kernel, `kernel.json` and pack to Windows.
6. Prepare with `--bringup pack --owner-disk ro` and the r190 seed
   `D:\Unixnu-build\out\r190-resident-seed\data.dbr`.
7. Rebuild the resident loader against the new inputs. Kernel span or
   binding changes require a new loader.
8. Package with the r93b base, stock `vendor_boot_a` backup, r197 menu,
   r198 entry, UniXNU FV core and avbtool.

Packaging uses
`uv run --no-project --with pyfatfs==1.1.0 --with "setuptools<81"`.

Helper scripts from this round, untracked under repo `out/`:
`r207-apply.py`, `r207-rebuild.py`, `r207-pack.sh`, `r207-loader.sh`.

## Original R207 investigation plan (superseded)

Persona allocation and GET/PIDINFO are no longer the lsd abort cause.
Continue from the r207 dump:

1. Restore path copies for `stat64` (`c=338`) and `openat` (`c=463`) in the
   live syscall ring. Confirm whether the two ENOENT stats are still
   `/private/var/mobile/Library/Preferences/com.apple.MobileCoreServices/com.apple.launchservices.s`
   and `com.apple.LaunchServices.p`.
2. If those files are absent, seed empty or first-boot LaunchServices
   preference files, or create the semaphore behind
   `com.apple.lsd.firstboot`.
3. Keep SpringBoard/backboardd lifetime and `NX769J PRESENT` as the UI
   acceptance checks. An activation line alone is not a Home Screen.
4. After any kernel relink, rebuild the pack and loader. Confirm
   `--owner-disk ro`.
5. Flash only `vendor_boot_a` and `boot_a`, read back both hashes, then
   capture CDC.

Do not treat r207 as a SpringBoard success. Do not drop the persona work:
lsd now has persona 1000, and later daemons still depend on that adopt.

## R207 host checks

- `scripts.test_nx769j_resident_prereqs` persona and seed cases passed after
  the spawn bank-order patch.
- r207 pack platform bind matched `SecureDTLookupEntry` `0xfffffff007c07360`.
- r207 pair readback matched the candidate hashes.

`scripts/check-repository.py` previously failed on missing historical
evidence files. That failure is older than r207.

## R207 device observation boundary

The r207 capture proves pack bring-up, persona bootstrap, persona adopt,
successful lsd persona syscalls, AppleCLCD 1116x2480, SpringBoard and
backboardd remaining alive, and a continuing lsd abort loop. It does not
prove a visible lock screen, Home Screen, touch unlock or persistent Data.
