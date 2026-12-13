"""Decode the NX769J 24A446 observer and XNU streams without opening a port."""
import re

EARLY_MARKER = b'NX769J DARWINBOOT 24A446 ExitBootServices OK'
BOOT_LEASE = EARLY_MARKER + b' cpu=1 WD armed boot=45 feed=15\r\n'


class KernelProgress:
    """Report each complete XNU milestone once, despite duplicate console output."""
    milestones = (
        (rb'FIPSPOST_KEXT .*: all tests PASSED', 'corecrypto POST passed'),
        (rb'Security policy loaded: AppleImage4 hooks', 'AppleImage4 policy loaded'),
        (rb'Security policy loaded: Apple Mobile File Integrity', 'AMFI policy loaded'),
        (rb'completed loading external trust cache modules', 'external trust caches loaded'),
        (rb'apfs_module_start:.*load: com\.apple\.filesystems\.apfs,', 'APFS module loaded'),
        (rb'Waiting on <dict[^>]*><key>IOProviderClass</key><string[^>]*>IOMedia</string>'
         rb'<key>IOPropertyMatch</key><dict[^>]*><key>UUID</key><string[^>]*>'
         rb'([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})</string>', 'waiting for IOMedia UUID '),
        (rb'Still waiting for root device', 'still waiting for root device'),
        (rb'BSD root: (disk[0-9]+(?:s[0-9]+)*)\b', 'BSD root '),
    )

    def __init__(self, report=None):
        self.tail = b''
        self.events = {}
        self.report = report

    @property
    def last(self):
        return next(reversed(self.events.values()), None)

    def observe(self, data):
        lines = (self.tail + data).split(b'\n')
        self.tail = lines.pop()[-1024:]
        for line in lines:
            for pattern, label in self.milestones:
                if pattern in self.events:
                    continue
                match = re.search(pattern, line)
                if match:
                    self.events[pattern] = label + (match[1].decode('ascii') if match.lastindex else '')
                    if self.report:
                        self.report('XNU: ' + self.last)


class ObserverText:
    """Separate CPU1 frames inserted between arbitrary bytes of CPU0 output."""
    prefixes = (b'\r\nNX769J EARLY ', b'\r\nNX769J WD ACK ')
    frame = re.compile(rb'\r\nNX769J (?:EARLY ([^\r\n]{1,256})|WD ACK [0-9a-f]{8})\r\n')

    def __init__(self, report=None):
        self.pending = b''
        self.stage = self.failure = None
        self.report = report
        self.progress = KernelProgress(report)

    def _observer(self, match):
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
        text = self.frame.sub(self._observer, self.pending + data)
        self.pending = b''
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
