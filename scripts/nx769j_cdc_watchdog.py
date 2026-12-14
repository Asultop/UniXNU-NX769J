"""One outstanding heartbeat on the existing NX769J developer console."""
import secrets
import time


class HostWatchdog:
    INTERVAL = 3.0
    ACK_TIMEOUT = 6.0

    def __init__(self, link, report=print):
        self.link = link
        self.report = report
        self.pending = self.last_ack = None
        self.last_feed_attempt = self.last_feed = self.last_ack_feed = None
        self.write_uncertain = False
        self.next_feed = 0
        self.tail = b''
        self.count = 0

    def check(self):
        if self.pending and time.monotonic() >= self.expires:
            raise TimeoutError('NX769J WD ACK timed out; stopped feeding')

    def tick(self):
        self.check()
        now = time.monotonic()
        if self.pending or now < self.next_feed:
            return
        token = secrets.token_hex(4).encode('ascii')
        line = b'NX769J WD FEED ' + token + b'\n'
        # A failing write may still have reached the board. Never retry it or
        # attribute a later reset to the previous acknowledged lease.
        self.last_feed_attempt = now
        self.write_uncertain = True
        if self.link.write(line) != len(line):
            raise OSError('Incomplete NX769J watchdog feed')
        self.last_feed = now
        self.write_uncertain = False
        self.pending = b'\r\nNX769J WD ACK ' + token + b'\r\n'
        self.next_feed = now + self.INTERVAL
        self.expires = now + self.ACK_TIMEOUT

    def observe(self, text):
        """Pass only console bytes, never binary screenshot payloads."""
        self.check()
        if not self.pending:
            return
        block = self.tail + text
        if self.pending not in block:
            self.tail = block[-(len(self.pending) - 1):]
            return
        self.last_ack = time.monotonic()
        self.last_ack_feed = self.last_feed
        self.count += 1
        self.report(f'NX769J WD ACK {self.pending[-10:-2].decode()} #{self.count} '
                    f'last_ack_monotonic={self.last_ack:.6f} '
                    f'feed_monotonic={self.last_ack_feed:.6f}')
        self.pending = None
        self.tail = b''
