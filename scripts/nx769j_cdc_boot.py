"""Decode the NX769J 24A446 observer and XNU streams without opening a port."""
from collections import deque
import re

EARLY_MARKER = b'NX769J DARWINBOOT 24A446 ExitBootServices OK'
BOOT_LEASE = EARLY_MARKER + b' cpu=1 WD armed boot=45 feed=15\r\n'
UUID = rb'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'


def pon_label(event, data):
    """Decode individual PMK8550 records. Several boots can share one FIFO."""
    if event == 1:
        return {0x84: 'PS_HOLD', 0x85: 'HARD_RESET', 0x86: 'RESIN_N', 0x87: 'KPDPWR_N',
                0x621: 'RTC_ALARM', 0x640: 'SMPL', 0x71C2: 'USB_CHARGER'}.get(data, 'PON_TRIGGER')
    if event == 6:
        return {0x80: 'KPDPWR_N_S2', 0x81: 'RESIN_N_S2', 0x82: 'KPDPWR_N_AND_RESIN_N_S2',
                0x83: 'PMIC_WATCHDOG_S2', 0x84: 'PS_HOLD', 0x85: 'SW_RESET',
                0x86: 'RESIN_N_DEBOUNCE', 0x87: 'KPDPWR_N_DEBOUNCE',
                0x21E3: 'SID2_BCL_ALARM', 0x31F5: 'SID3_BCL_ALARM'}.get(data, 'RESET_TRIGGER')
    if event == 7:
        return {1: 'WARM_RESET', 4: 'SHUTDOWN', 7: 'HARD_RESET'}.get(data & 255, 'RESET_TYPE')
    if event == 9 or 0x10 <= event <= 0x1c:
        flags = {5: 'OVLO', 6: 'UVLO', 7: 'AVDD_RB', 10: 'PMIC_RB', 11: 'FAULT_N',
                 12: 'FAULT_WATCHDOG', 13: 'PBS_NACK', 14: 'RESTART_PON', 15: 'OVERTEMP_STAGE3'}
        sid = 0 if event == 9 else event - 0x0f
        return f'SID{sid} FAULT ' + ' '.join(label for bit, label in flags.items() if data & (1 << bit))
    if event == 0x0c:
        flags = {4: 'FAULT_N', 5: 'FAULT_WATCHDOG', 6: 'PBS_NACK', 7: 'KPDPWR_OR_RESIN',
                 14: 'XVDD', 15: 'DVDD'}
        return 'FUNDAMENTAL_RESET ' + ' '.join(label for bit, label in flags.items() if data & (1 << bit))
    return {8: 'WARM_RESET_COUNT', 0x0d: 'PON_START', 0x0e: 'PON_SUCCESS', 0x0f: 'WAIT_PS_HOLD'}.get(event, '')


class KernelProgress:
    """Report each complete XNU milestone once, despite duplicate console output."""
    # Launch.h sends this block immediately after the observer banner. Keep
    # loader state separate from CPU0 milestones and the full raw command line.
    header = (b'DARWINBOOT: kernel va 0x', b'video base 0x', b'entry words ', b'CurrentEL ', b'observer 0x')
    periodic = re.compile(
        rb'(?:\[ *\d{1,10}\.\d{6}\]: )?NX769J (?:'
        rb'(?P<beat>WD kernel beat=\d+ trip=[01] limit_dC=850)|'
        rb'(?P<sample>UFS sample_us=\d+ copies=\d+ slots=\d+ peak=\d+ waits=\d+ irq=\d+ list=\d+ '
        rb'read_us=\d+ verify_us=\d+ failures=\d+ integrity=\d+)|'
        rb'(?P<io>UFS direct=\d+ staged=\d+ busy=\d+ [a-zA-Z0-9= /_.+-]{1,840} vtc=\d+/\d+))\r?')
    request = re.compile(
        rb'Waiting on <dict[^>]*><key>IOProviderClass</key><string[^>]*>IOMedia</string>'
        rb'<key>IOPropertyMatch</key><dict[^>]*><key>UUID</key><string[^>]*>(' + UUID + rb')</string>')
    startup = re.compile(
        rb'SourceStorage: startup (storage-family|root-policies|apfs-family|storage-classes|'
        rb'platform-provider|ufs-start|data-start|log-start|log-check|storage-benchmark|storage-return)\s*$')
    probe = re.compile(rb'NX769J UFS RO (begin|HC|SMMU|LUN0|unixnu|manifest|SHNGROOT|OS|SystemOS|medium (?:SystemOS|OS)|complete|failure)'
                       rb'(?: [ -~]{1,200})?\r?$')
    integrity = re.compile(rb'NX769J UFS RO (policy|verified) (OS|SystemOS) ([ -~]{1,128})\r?$')
    mount = re.compile(rb'apfs_log_op_with_proc:\d+: (disk\d+(?:s\d+)*) mount-complete volume ([^,\r\n]{1,100}),')
    binding = re.compile(rb'NX769J root (?:binding (?:SystemOS|OS) dev=[\da-f]+ valid=[01]|'
                         rb'device (?:SystemOS|OS) /dev/disk\d+(?:s\d+)*|manifest (?:SystemOS|OS) valid=[01])\r?$')
    published = re.compile(rb'NativeUfs: published (SystemOS|OS)\s*$')
    volume = re.compile(rb'NativeUfs: (SystemOS|OS) volume (' + UUID + rb') '
                        rb'(ready|not ready|still missing after \d+ s, window busy \d+)\s*$')
    fault = re.compile(rb'NativeUfs: ((?:root bring-up failed|root layout failed|no valid root manifest|'
                       rb'root preparation failed|root publisher stopped at window)\b[ -~]{0,220})')
    diagnostic = re.compile(rb'(UFS ROOT FAILURE|UFS CACHED SNAPSHOT): ([ -~]{1,220})')
    snapshot = re.compile(rb'(stage=[ -~]{1,96} result=[0-9a-fA-F]{8})\s*$')
    bcl_trip = re.compile(rb'(?:\[ *\d+\.\d+\]: )?NX769J BCL trip sid=([17]) levels=([1-7])\r?')
    bcl_low = re.compile(rb'(?:\[ *\d+\.\d+\]: )?NX769J BCL low sid=7 mv=([1-9]\d{1,3}) samples=4\r?')
    # Run 27 has no low-voltage latch. Count only timestamped readings. XNU
    # also emits an unprefixed copy which cannot count as another sample.
    voltage = re.compile(
        rb'\[ *(\d{1,10})\.(\d{6,7})\]: NX769J BCL sid=7 state=valid rev=4 param=47 en=80 irq=([0-9a-f]{2}) '
        rb'raw=([0-9a-f]{2}) mv=(\d{1,4}) errors=\d{1,10}( clock=us)?\r?')
    thermal = re.compile(
        rb'(?:\[ *\d+\.\d+\]: )?NX769J THERM n=([1-9]\d{0,9}) deciC=(-?\d{1,4}),(-?\d{1,4}),'
        rb'(-?\d{1,4}),(-?\d{1,4}) gpu=(-?\d{1,4}) retry=\d{1,2}\r?')
    # Preserve the wire text. Each timing series has its own cumulative sample count.
    gop_timing = re.compile(
        rb'NX769J GOP time=(copy|half|gap|probe) n=([1-9]\d{0,9}) avg_us=\d{1,20} max_us=\d{1,20} '
        rb'over16=\d{1,10} over33=\d{1,10} over100=\d{1,10}\r?$')
    gop_totals = re.compile(
        rb'NX769J GOP totals swaps=(\d{1,10}) refused=(\d{1,10}) copies=(\d{1,10}) '
        rb'retired=(\d{1,10}) blanks=(\d{1,10}) errors=(\d{1,10})\r?$')
    gop_cadence = re.compile(
        rb'NX769J GOP cadence armed=(\d{1,10}) sent=(\d{1,10}) idle=(\d{1,10}) late=(\d{1,10}) '
        rb'start=(\d{1,10}) attrs=(\d{1,10}) opens=(\d{1,10}) prepares=(\d{1,10})\r?$')
    gop_first = re.compile(
        rb'NX769J GOP first_us enter=(\d{1,20}) open=(\d{1,20}) valid=(\d{1,20}) '
        rb'prepare=(\d{1,20}) copy=(\d{1,20}) retire=(\d{1,20})\r?$')
    gop_retired = re.compile(
        rb'NX769J GOP retired=(\d{1,10}) copies=(\d{1,10}) blanks=(\d{1,10}) errors=(\d{1,10})\r?$')
    gop_client = re.compile(rb'NX769J GOP client pid=(\d{1,10}) status=0x[\da-fA-F]{1,8} open=([01])\r?$')
    battery_start = re.compile(rb'(?:PIL bound gen=([1-9]\d{0,19}) version=1|adsp start gen=([1-9]\d{0,19}))')
    battery_sample = re.compile(
        rb'adsp: sample=([1-9]\d{0,9}) ms=(\d{1,20}) pct=(\d{1,3}) uV=(\d{1,8}) '
        rb'uA=(-?\d{1,8}) uAh=(\d{1,8}) external=([01]) status=([1-4]) charging=([01])')
    # Keep one example per hardware stage. Raw captures retain every sample.
    # Do not turn a mapping, key sample or UI process into a presentation claim.
    hardware = re.compile(
        rb'NX769J (PANEL refresh|DPU qualify|DPU latch (?:confirmed|slow)|DISPLAY SMMU (?:start|slot)|'
        rb'RAIL (?:cache|word=(?:2[01]|1\d|\d))|'
        rb'MPSS (?:resources|media|stage|plan|smem n=[01]|smem|launch|thread|retired|link)|'
        rb'camera: (?:probe|grant)|WIFI cmd-db|BATT PIL (?:launch (?:valid|unavailable)|bound|channel|first GET|retired|incomplete)|BATT adsp (?:start|reset)|'
        rb'BATT adsp: sample|BATT adsp:|GOP (?:refused surface|refused|invalid|no metaclass|meta|graphics|IOSurface|disp0|mapping|'
        rb'default surface|registered|preview|phase=(?:logo|other)|(?:bar|band)=[01] copy=\d{1,10}|'
        rb'span=(?:bar|band) first=\d{1,10}|blank=\d{1,2}|'
        rb'sample=([1-9]|1[0-2])|incomplete|source|pm=[1-4]|'
        rb'swap valid=[01]|vsync event=[0-5]|cpu-copy|transfer failure)|'
        rb'WIFI (?:gcc|worker)|BT gcc|WCN (?:rails|pins|smmu)|ADSP (?:survey|smem|sizes|cmd-db|modem|plan|split|stage|proxy|aoss|qmp|smp2p|master|binding step=[1-8]|grant (?:valid|accepted|revoked|expired)|votes|bcm id=[0-7]|bcm|support|calls|load on=[01]|rail-check|L14B|rails|fifo|link n=(?:1[0-2]|[1-9]))|GPU (?:ARC|DCVS plan|PERF plan|BW plan|ACD plan|HFI plan|CTRL plan|gates|clocks|dispatch|skipped|RO skipped|CX deferred reason=(?:smp|control|opp)|CX deferred|CX skipped|CX blocked|CX|GR0|GMU plan|GMU tcm|GMU tables|GMU clean|GMU released|SMMU scan|SMMU retained|SMMU controls first=(?:10|14|18|2|6))|'
        rb'Cryptex path|WebKit path=/System(?:/Cryptexes/OS/System)?/Library/ExtensionKit/Extensions/'
        rb'WebContentExtension\.appex/Info\.plist|LS (?:roots|hits|close)|D94 runtime skipped:|'
        rb'FAN (?:lpg|unavailable)|BAT boot|QBG (?:unavailable|n=(?:[1-9]|[1-3]\d|40))|SCPQ (?:routes|(?:input |usbin )?n=(?:[1-9]|[1-3]\d|40))|'
        rb'BCL (?:routes|window|current|mirror|sid=[17] state=[a-z-]+)|'
        rb'SMP count|SMP cpus|OPP (?:read-only|mapped|governor)|DVFS stop d=[0-3]|LUT d=[0-3]|THERM n=1|'
        rb'panel (?:start|readback=0|readback=[1-9]\d*|logo|handoff)|'
        rb'HID (?:family|meta|keys|digitizer|no metaclass|(?:touch )?interface=[01] driver=[01] registered=[01]|'
        rb'report=3 contacts=\d{1,2} status=0x[0-9a-f]{1,8}|report=2 mask=0x[02468ace])|'
        rb'TOUCH (?:rpmh:|cmddb:|rsc:|bus|handshake|chip|ic info|running:|unexpected|unverified|worker|polls|delivery)|'
        rb'KEYS (?:start|baseline|polls|fault|parked|recovered|no|PON|(?:recovery )?(?:power|volume up|volume down) (?:down|up)))'
        rb'[ =][ -~]{1,320}\r?$')
    power = re.compile(
        rb'NX769J (?:PON (?:history banks=[12] end=\d{1,3} entries=(?:29|58)|unavailable status=[123]|'
        rb'i=\d{1,2} state=\d{1,3} event=([a-f0-9]{2}) data=([a-f0-9]{4}))|'
        rb'reboot pid=\d{1,8} name=[\w.+-]{1,31} flags=0x[a-f0-9]{1,8}|halt type=\d{1,10})\r?$')
    # Thermal sampling can precede EPSS. Keep the first row per domain.
    opp = re.compile(rb'NX769J (OPP|DVFS) n=[1-9]\d{0,9} d=([0-3]) [ -~]{1,120}\r?$')
    desktop = re.compile(
        rb'NX769J (?:apps (?:union=\d+ status=-?\d+|root_id=\d+ bundle_id=\d+|'
        rb'prefs=\d+ phone=\d+ weather_id=\d+ photos_id=\d+ safari_id=\d+)|'
        rb'OwnerData (?:class D \(unencrypted (?:RAM|APFS)\)|UFS first=\d{1,10} blocks=\d{1,10} fua=1 xid=\d{1,20}|'
        rb'first durable write bytes=\d{1,20}|I/O failed write=[01] block=\d{1,20} count=\d{1,20})|'
        rb'storage (?:Data (?:blocks=\d{1,20} size=\d{1,10} available=\d{1,20}|stat-error=\d{1,5}) '
        rb'clones=(?:-1|[01])|cache stage=[0-6] status=-?\d{1,5}'
        rb'(?: step=(?:addon|pair|stock|directory|metadata|cache|signature|mount|view-cache|view-signature|verified))?|'
        rb'path=/private/var(?:/mobile)? status=-?\d{1,5} same_data=(?:-1|[01]) clones=(?:-1|[01])|'
        rb'addon files=-?\d{1,5} failed=\d{1,5} error=-?\d{1,5} pair=[0-3]|'
        rb'exec pid=[1-9]\d{0,8} name=spaceattributiond time=\d{1,20}|'
        rb'exit pid=[1-9]\d{0,8} name=spaceattributiond status=0x[\da-fA-F]{1,8} '
        rb'reason=\d{1,10}/0x[\da-fA-F]{1,16} time=\d{1,20})|'
        rb'UFS Data started bytes=\d{1,20} internal=1 fua=1|wallpaper (?:layers=0x[0-9a-f]+ expected=0x3ff|'
        rb'open=(?:caml|png)|\d{3}w-\d{3}h (?:Background|Floating) stage=\d+ status=-?\d+))\r?$')
    # These events explain stalled presentation, not a terminal UI fault.
    # Never trigger EDL from a helper crash or from service diagnostics.
    ui_helper = re.compile(rb'(liveactivitiesd|chronod)\[([1-9]\d{0,5})\] Corpse (?:allowed|failure)\b')
    ui_services = (b'SpringBoard', b'backboardd')
    diagnostic_services = (
        b'Preferences', b'analyticsd', b'biomed', b'powerd', b'lsd', b'spotlightknowledged.updater',
        b'MauiAUSP', b'MacinTalkAUSP', b'KonaSynthesizer', b'SiriAUSP')
    # A Settings exit is diagnostic only. Never count it toward UI-loop recovery.
    settings = re.compile(
        rb'(NX769J Preferences activation pid=([1-9]\d{0,3})|'
        rb'process Preferences\[([1-9]\d{0,3})\] caught waking the CPU [ -~]{1,160}|'
        rb'Process\[([1-9]\d{0,3})\] crashed: Preferences\.[ -~]{0,96})\r?$')
    boot_exit = re.compile(rb'NX769J exit pid=([1-9]\d{0,3}) name=([\w.+-]{1,31}) '
                           rb'status=0x([0-9a-f]{1,8}) reason=(\d{1,10}/0x[0-9a-f]{1,16})\r?$')
    task_trace = re.compile(
        rb'NX769J (init|' + b'|'.join(map(re.escape, ui_services + diagnostic_services)) +
        rb') (images|frame (?:1[0-5]|\d)) ([ -~]{1,180})\r?$')
    milestones = (
        (rb'NX769J RAM events status=(0x[0-9a-f]{1,8})\b', 'RAM event provider status '),
        (rb'NX769J AKS: first open\b', 'RAM state client opened'),
        (rb'failed to find AppleKeyStore service', 'launchd missing AppleKeyStore service'),
        (rb'FIPSPOST_KEXT .*: all tests PASSED', 'corecrypto POST passed'),
        (rb'Security policy loaded: AppleImage4 hooks', 'AppleImage4 policy loaded'),
        (rb'Security policy loaded: Apple Mobile File Integrity', 'AMFI policy loaded'),
        (rb'completed loading external trust cache modules', 'external trust caches loaded'),
        (rb'apfs_module_start:.*load: com\.apple\.filesystems\.apfs,', 'APFS module loaded'),
        (rb'SourceStorage: UFS started through public IOStorageFamily interface', 'SourceStorage UFS started'),
        (rb'Got boot device = IOService:/NativeUfs/', 'NativeUfs boot device selected'),
        (rb'Still waiting for root device', 'still waiting for root device'),
        (rb'BSD root: (disk[0-9]+(?:s[0-9]+)*)\b', 'BSD root '),
        (rb'apfs_vfsop_mountroot:\d+: apfs: mountroot called!', 'APFS mountroot called'),
        (rb'cannot mount root, errno = (\d+)\b', 'root mount failed, errno '),
        (rb'vfs_mountroot mounted; authentication pending', 'root mounted, authentication pending'),
        (rb'root authentication decision recorded', 'root authentication decision recorded'),
        (rb'(?:process: launchd:1 |\[1\(launchd\)\] check_np\(|process launchd\[1\] caught )',
         'launchd PID 1 observed'),
        (rb'tzinit: Last resort force_system_dataset\(\) failed: Read-only file system', 'tzinit: read-only Data'),
        (rb'Cache sent to launchd successfully', 'cache sent to launchd'),
        (rb'Early boot complete\. Continuing system boot\.', 'launchd early boot complete'),
        (rb'/SpringBoard\.app/SpringBoard\[(\d+)\] ==>', 'SpringBoard PID '),
        (rb'/usr/libexec/backboardd\[(\d+)\] ==>', 'backboardd PID '),
        (rb'process (\w+\[\d+\]) caught allocating too many kqworkloops\.', 'kqworkloop limit reported by '),
    )

    def __init__(self, report=None):
        self.tail = b''
        self.events = {}
        self.battery_events = deque(maxlen=64)
        self.wifi_events = deque(maxlen=16)
        self.modem_events = deque(maxlen=16)
        self.reset_battery()
        self.last_periodic = {}
        self.kernel_watchdog = False
        self.handoff = []
        self.in_header = False
        self.requested_uuid = None
        self.ready = {}
        self.helper_pids = {}
        self.settings_events = {}
        self.gop_clients = set()
        self.gop_counts = {}
        self.ui_failures = {}
        self.ui_pids = set()
        self.ui_loop = None
        self.supply_trip = self.supply_low = None
        self.supply_min = self.supply_last_us = None
        self.low_since_us = None
        self.temperature_sequence = 0
        self.temperature_peak = None
        self.temperature_incomplete = False
        self.diagnostic_title = None
        self.report = report

    @property
    def last(self):
        return next(reversed(self.events.values()), None)

    def _record(self, key, message):
        if key in self.events:
            return
        self.events[key] = message
        if self.report:
            self.report('XNU: ' + message)

    def _recent(self, history, key, message):
        if key in self.events:
            return
        if len(history) == history.maxlen:
            del self.events[history.popleft()]
        history.append(key)
        self._record(key, message)

    def reset_battery(self):
        self.battery_generation = self.battery_previous = self.battery_base = None

    def _battery(self, line):
        prefix, _, row = line.rstrip(b'\r').partition(b'NX769J BATT ')
        trusted = re.fullmatch(rb'(?:\[ *\d{1,10}\.\d{6,7}\]: )?', prefix)
        if row.startswith((b'PIL ', b'adsp start', b'adsp reset')):
            if row == b'PIL launch valid=1 started=1':
                return
            phase = re.fullmatch(rb'PIL (?:channel gen=(\d+) open_ms|first GET gen=(\d+) wait_ms)=\d{1,20}', row)
            if trusted and phase and self.battery_generation and (phase[1] or phase[2]) == self.battery_generation[0]:
                return
            self.battery_previous = self.battery_base = None
            if not row.startswith(b'PIL incomplete'):
                self.battery_generation = None
            start = self.battery_start.fullmatch(row)
            if trusted and start and int(start[1] or start[2]) < 1 << 64:
                self.battery_generation = start.groups()
            return
        if not row.startswith(b'adsp:'):
            return
        match = self.battery_sample.fullmatch(row)
        if not trusted or not match:
            self.battery_previous = self.battery_base = None
            return
        n, ms, pct, uv, ua, uah, external, status, charging = map(int, match.groups())
        key = ('battery', self.battery_generation, n, ms)
        message = 'NX769J BATT ' + row.decode('ascii')
        if key in self.events:
            if self.events[key].partition(' net_uAh=')[0] != message:
                self.battery_previous = self.battery_base = None
            return
        valid = (self.battery_generation and n < 1 << 32 and 0 < ms < 1 << 64 and
                 pct <= 100 and 0 < uv <= 12000000 and 0 < ua <= 20000000 and
                 uah <= 20000000 and external == status == charging == 1)
        if self.battery_previous:
            prev, prev_ms = self.battery_previous
            # Nx769jBattery.cpp prints 1, 2, 3 and every fifteenth sample.
            expected = prev + 1 if prev < 3 else (prev // 15 + 1) * 15
            if n != expected:
                self.battery_base = None
            if n <= prev or ms <= prev_ms:
                valid = False
        if not valid:
            self.battery_base = None
        else:
            if self.battery_base:
                first, counter = self.battery_base
                message += f' net_uAh={uah - counter:+d} since_sample={first}'
            else:
                self.battery_base = (n, uah)
            self.battery_previous = (n, ms)
        self._recent(self.battery_events, key, message)

    def _gop(self, line):
        if match := self.gop_client.search(line):
            pid, opened = match.groups()
            if pid in self.gop_clients or len(self.gop_clients) < 16:
                self.gop_clients.add(pid)
                self._record(('gop-client', pid, opened), match[0].rstrip().decode('ascii'))
            return
        if match := self.gop_totals.search(line):
            stage, counts = b'GOP totals', tuple(map(int, match.groups()))
        elif match := self.gop_cadence.search(line):
            stage, counts = b'GOP cadence', tuple(map(int, match.groups()))
        elif match := self.gop_first.search(line):
            stage, counts = b'GOP first_us', tuple(map(int, match.groups()))
            # A first timestamp can only transition from missing to present.
            if any(a and a != b for a, b in zip(self.gop_counts.get(stage, ()), counts)):
                return
        elif match := self.gop_retired.search(line):
            # Older boots only report retirement. Keep this separate from periodic totals.
            stage, counts = b'GOP retired', tuple(map(int, match.groups()))
        elif match := self.gop_timing.search(line):
            stage, counts = b'GOP time=' + match[1], (int(match[2]),)
        else:
            return

        # Ignore echoes and stale rows. Any counter can advance between polls.
        previous = self.gop_counts.get(stage)
        if previous is not None and (counts == previous or any(a < b for a, b in zip(counts, previous))):
            return
        self.gop_counts[stage] = counts
        # Report each change live, but retain only the first and latest per series.
        # Reinsert the latest in arrival order for progress.last and offline checkpoints.
        key = ('hardware' if previous is None else 'gop-latest', stage)
        self.events.pop(key, None)
        self._record(key, match[0].rstrip().decode('ascii'))

    def _compare_root(self):
        # NativeUfs can finish asynchronous publication before or after the
        # IOKit matching request. Only a ready OS identifies the root media.
        actual = self.ready.get('OS')
        if self.requested_uuid and actual and actual != self.requested_uuid:
            self._record('mismatch', f'OS UUID mismatch, requested {self.requested_uuid}, ready {actual}')

    def _storage(self, line):
        if match := self.request.search(line):
            self.requested_uuid = match[1].decode('ascii').upper()
            self._record('requested', 'waiting for IOMedia UUID ' + self.requested_uuid)
            self._compare_root()
        if match := self.probe.search(line):
            self._record(('ufs-ro', match[1]), match[0].rstrip().decode('ascii'))
        if match := self.integrity.search(line):
            self._record(('root-integrity', match[1], match[2]), match[0].rstrip().decode('ascii'))
        if match := self.mount.search(line):
            self._record(('mounted', match[1], match[2]), 'APFS mounted ' + match[1].decode('ascii') +
                         ' ' + match[2].decode('utf-8', errors='replace'))
        if match := self.binding.search(line):
            self._record(('owner', match[0].rstrip()), match[0].rstrip().decode('ascii'))
        if match := self.startup.search(line):
            self._record(match[1], 'SourceStorage startup ' + match[1].decode('ascii'))
        if match := self.published.search(line):
            self._record(('published', match[1]), 'NativeUfs published ' + match[1].decode('ascii'))
        if match := self.volume.search(line):
            name, uuid, state = (v.decode('ascii') for v in match.groups())
            uuid = uuid.upper()
            # Collapse periodic missing-media reports but retain transitions.
            status = 'missing' if state.startswith('still missing') else state
            self._record((name, status), f'NativeUfs {name} volume {uuid} {state}')
            if state == 'ready':
                self.ready[name] = uuid
                self._compare_root()
        if match := self.fault.search(line):
            self._record('ufs-failure', 'NativeUfs ' + match[1].decode('ascii'))
        if match := self.diagnostic.search(line):
            self.diagnostic_title = match[1].decode('ascii')
            self._record(self.diagnostic_title, match[0].decode('ascii'))
        elif self.diagnostic_title:
            if match := self.snapshot.search(line):
                self._record(('stage', self.diagnostic_title), self.diagnostic_title + ' ' + match[1].decode('ascii'))
            self.diagnostic_title = None

    def _userspace(self, line):
        if match := self.ui_helper.search(line):
            name, pid = match.groups()
            seen = self.helper_pids.setdefault(name, set())
            if len(seen) < 64:
                seen.add(pid)
                if len(seen) in (1, 3):
                    self._record(('helper', name, len(seen)), f'{name.decode()} corpse PIDs: {len(seen)}')
        if match := self.settings.search(line):
            pid = match[2] or match[3] or match[4]
            if int(pid) <= 1024:
                stage = 'activation' if match[2] else 'wakeups' if match[3] else 'crash'
                self._settings_event(pid, line, match, stage, stage, stage == 'crash')
                self._record(('settings', stage, pid), match[1].decode('ascii'))
        if match := self.boot_exit.search(line):
            pid, name, status, reason = match.groups()
            if int(pid) > (1024 if name in self.ui_services or name in self.diagnostic_services else 64):
                return
            # Older builds reported exec shadow teardown under the same PID.
            if (pid, name, status, reason) == (b'1', b'init', b'0', b'0/0x0'):
                return
            if name == b'Preferences':
                detail = f'exit status=0x{status.decode()} reason={reason.decode()}'
                if int(status, 16) == 9 and reason == b'10/0x8badf00d':
                    detail += ' (SpringBoard watchdog)'
                self._settings_event(pid, line, match, 'exit', detail, bool(int(status, 16)))
            self._record(('exit', pid), match[0].rstrip().decode('ascii'))
            # Only explicit, repeated failures qualify. Kernel messages can be
            # duplicated and a new process name in the log is not an exit.
            if (name in self.ui_services and int(status, 16) and not self.ui_loop and pid not in self.ui_pids and
                    re.fullmatch(rb'(?:\[ *\d+\.\d+\]: )?', line[:match.start()])):
                self.ui_pids.add(pid)
                key = (name, status, reason)
                self.ui_failures[key] = self.ui_failures.get(key, 0) + 1
                if self.ui_failures[key] == 3:
                    self.ui_loop = (f'{name.decode()} exited three times with status=0x{status.decode()} '
                                    f'reason={reason.decode()}')
                    self._record('ui-loop', self.ui_loop)
        if match := self.task_trace.search(line):
            self._record(('trace', match[1], match[2]), match[0].rstrip().decode('ascii'))

    def _settings_event(self, pid, line, match, stage, detail, failed=False):
        # Only trust the kernel timestamp directly adjacent to this record.
        prefix = re.fullmatch(rb'\[ *(\d{1,10})\.(\d{6})\]: ', line[:match.start()])
        us = int(prefix[1]) * 1_000_000 + int(prefix[2]) if prefix else None
        events = self.settings_events.setdefault(int(pid), {})
        # The raw and timestamped console copies can arrive in either order.
        prior = events.get(stage)
        if prior is None or (prior[0] == detail and prior[1] is None and us is not None):
            events[stage] = (detail, us, failed)

    def _supply(self, line):
        if match := self.bcl_low.fullmatch(line):
            mv = int(match[1])
            if mv <= 3300 and self.supply_low is None:
                self.supply_low = mv
                self._record('bcl-low', f'NX769J BCL low sid=7 mv={mv} samples=4')
        if not (match := self.voltage.fullmatch(line)):
            return
        field = int(match[2])
        if match[6]:
            if len(match[2]) != 6:
                return
        else:
            # Through RAM39, XNU printed floor(subsecond ticks / 19).
            # Recover the lower bound of that bucket on the 19.2 MHz timer.
            ticks = field * 19
            if ticks >= 19_200_000 or (field < 1_000_000 and len(match[2]) != 6):
                return
            field = ticks * 1_000_000 // 19_200_000
        us = int(match[1]) * 1_000_000 + field
        raw, mv = int(match[4], 16), int(match[5])
        if int(match[3], 16) & 7 or not 0 < raw < 127 or raw * 49827 // 1000 != mv:
            return
        if self.supply_last_us is not None and us <= self.supply_last_us:
            return
        self.supply_last_us = us
        if self.supply_min is None or mv < self.supply_min:
            self.supply_min = mv
            if self.report:
                self.report(f'BCL SID7 session minimum {mv} mV at {us} device us.')
        if mv > 3300:
            self.low_since_us = None
        elif self.low_since_us is None or us - self.low_since_us > 8000000:
            self.low_since_us = us
        elif us - self.low_since_us >= 4000000 and self.supply_low is None:
            self.supply_low = mv

    def observe(self, data):
        lines = (self.tail + data).split(b'\n')
        self.tail = lines.pop()[-1024:]
        for line in lines:
            if line == BOOT_LEASE[:-1]:
                self.reset_battery()
                self.in_header = not self.handoff
                continue
            if line.rstrip(b'\r') == b'NX769J WD owner=XNU':
                if not self.kernel_watchdog and self.report:
                    self.report('DarwinBoot: NX769J WD owner=XNU')
                self.kernel_watchdog = True
                continue
            if match := self.periodic.fullmatch(line):
                # Keep one sample per family. XNU also prints an untimed echo.
                key, sample = match.lastgroup, match[match.lastgroup]
                if self.last_periodic.get(key) != sample:
                    self.last_periodic[key] = sample
                    if self.report:
                        self.report('XNU: NX769J ' + sample.decode('ascii'))
                continue
            if self.in_header:
                field = line.rstrip(b'\r')
                if field.startswith(self.header[len(self.handoff)]) and re.fullmatch(rb'[ -~]{1,256}', field):
                    detail = field.removeprefix(b'DARWINBOOT: ').decode('ascii')
                    self.handoff.append(detail)
                    if self.report:
                        self.report('DarwinBoot: ' + detail)
                    self.in_header = len(self.handoff) < len(self.header)
                    continue
                self.in_header = False
            self._storage(line)
            self._userspace(line)
            if b'NX769J BCL ' in line:
                self._supply(line)
            if match := self.bcl_trip.fullmatch(line):
                sid, levels = map(int, match.groups())
                if self.supply_trip is None:
                    self.supply_trip = (sid, levels)
                self._record(('bcl', sid, levels), f'NX769J BCL trip sid={sid} levels={levels}')
            if match := self.thermal.fullmatch(line):
                sequence, *values = map(int, match.groups())
                if sequence > self.temperature_sequence:
                    self.temperature_sequence = sequence
                    if min(values) < -400 or max(values) > 1500:
                        self.temperature_incomplete = True
                    # A later, cooler sample in the same USB read cannot hide a trip.
                    if self.temperature_peak is None or max(values) > self.temperature_peak[0]:
                        self.temperature_peak = (max(values), sequence)
            if match := self.power.search(line):
                detail = match[0].rstrip().decode('ascii')
                label = pon_label(int(match[1], 16), int(match[2], 16)) if match[1] else ''
                self._record(('power', detail), (detail + ' ' + label).rstrip())
            if match := self.opp.search(line):
                self._record(('opp', match[1], match[2]), match[0].rstrip().decode('ascii'))
            if match := self.desktop.search(line):
                detail = match[0].rstrip()
                self._record(('desktop', detail), detail.decode('ascii'))
            if b'NX769J GOP ' in line:
                self._gop(line)
            if b'NX769J BATT ' in line:
                self._battery(line)
            if match := self.hardware.search(line):
                detail = match[0].rstrip().decode('ascii')
                if match[1] == b'MPSS link':
                    self._recent(self.modem_events, ('mpss-link', detail), detail)
                elif match[1] == b'WIFI worker':
                    self._recent(self.wifi_events, ('wifi-worker', detail), detail)
                elif match[1] != b'BATT adsp: sample':
                    self._record(('hardware', match[1]), detail)
            for pattern, label in self.milestones:
                if pattern in self.events:
                    continue
                match = re.search(pattern, line)
                if match:
                    self._record(pattern, label + (match[1].decode('ascii') if match.lastindex else ''))


class ObserverText:
    """Separate CPU1 frames inserted between arbitrary bytes of CPU0 output."""
    prefixes = (b'\r\nNX769J EARLY ', b'\r\nNX769J WD ACK ',
                b'\r\nNX769J WD CPU1 ', b'\r\nNX769J WD RESET ')
    frame = re.compile(
        rb'\r\nNX769J (?:EARLY ([^\r\n]{1,256})|WD ACK [0-9a-f]{8}|'
        rb'WD (CPU1 seen=0x[0-9a-f]{16} left_ms=0x[0-9a-f]{16}|'
        rb'RESET (?:boot|trip|host|stale|fault) seen=0x[0-9a-f]{16})'
        rb' fault=0x[0-9a-f]{16} peak_dC=0x[0-9a-f]{16} thermal=0x[0-9a-f]{16})\r\n')

    def __init__(self, report=None):
        self.pending = b''
        self.stage = self.failure = None
        self.report = report
        self.progress = KernelProgress(report)

    def _observer(self, match):
        if match[2] is not None:
            if self.report:
                self.report(match[0].strip().decode('ascii'))
            return b''
        if match[1] is None:
            return b''
        stage = match[1].decode('ascii', errors='replace')
        if self.report:
            self.report('Early boot: ' + stage)
        if stage.startswith('dropped='):
            # Do not join two fragments across a gap in the console ring.
            return b'\n'
        self.stage = stage
        if stage.startswith(('early exception', 'panic', 'bootstrap tables exhausted')):
            self.failure = stage
        return b''

    def console(self, data):
        # Keep ordinary XNU line breaks. Hold a possible split record for at
        # most one observer line. Only remove complete, framed records.
        data = self.pending + data
        self.pending = b''
        if b'NX769J EARLY dropped=' in data:
            parts = []
            start = 0
            for match in self.frame.finditer(data):
                if match[1] and match[1].startswith(b'dropped='):
                    part = self.frame.sub(self._observer, data[start:match.start()]) + self._observer(match)
                    parts.append(part)
                    self.progress.observe(part)
                    self.progress.reset_battery()
                    start = match.end()
            return b''.join(parts) + self._console_chunk(data[start:])
        return self._console_chunk(data)

    def _console_chunk(self, data):
        text = self.frame.sub(self._observer, data)
        pos = text.rfind(b'\r\n', max(0, len(text) - 280))
        if pos >= 0:
            last = text[pos:]
            if last.startswith(self.prefixes) or any(prefix.startswith(last) for prefix in self.prefixes):
                self.pending = last
                text = text[:pos]
        if not self.pending and text.endswith(b'\r'):
            self.pending = b'\r'
            text = text[:-1]
        self.progress.observe(text)
        return text
