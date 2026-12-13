"""Recognize XNU panic headers without altering the raw CDC stream."""
import re


def _double(data):
    return b''.join(bytes((c, c)) for c in data)


_XNU = b'panic(cpu '
_BOARD = b'NX769J panic:'
_HEADERS = (_BOARD, _XNU, _double(_XNU), _double(_BOARD))
_HEADER = re.compile(b'|'.join(map(re.escape, _HEADERS)))
_OVERLAP = max(map(len, _HEADERS)) - 1
_CONTEXT = 1024


class PanicDetector:
    """Keep only a split header or the first panic's bounded context."""

    def __init__(self):
        self._tail = b''
        self.context = b''

    def observe(self, data):
        if self.context:
            self.context += data[:_CONTEXT - len(self.context)]
            return False
        block = self._tail + data
        match = _HEADER.search(block)
        if not match:
            self._tail = block[-_OVERLAP:]
            return False
        self.context = block[match.start():match.start() + _CONTEXT]
        return True

    def reason(self):
        if not self.context:
            return None
        # Another CPU can interleave ordinary text, even inside the caller PC.
        # Recognize a complete reason separately; never decimate unrelated text.
        if b'No PMGR?' in self.context or _double(b'No PMGR?') in self.context:
            return 'AMFI: No PMGR? (PMGR latch at ConfigurationSettings.cpp:152)'
        line = self.context.splitlines()[0]
        if line.startswith((_double(_XNU), _double(_BOARD))) and line[::2] == line[1::2]:
            line = line[::2]
        return line[:240].decode('ascii', errors='replace').strip()
