"""Single-session Firehose adapter for the pinned NX769J R315 delta.

Importing or running this module performs no I/O. Only an independently
authorized operator may open a session. No boot, reset, slot or GPT writes.
"""
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import re
import runpy
import struct
import tempfile
from uuid import UUID
from xml.etree import ElementTree as ET

import nx769j_hfs_growth as growth
import nx769j_pipeline as pipeline
from nx769j_owner_snapshot import require

survey = growth.survey
disk = survey.disk
vendor = disk.provision
PAGE = growth.PAGE
TOOLS = {
    'QSaharaServer.exe': 'f1274519d963995bb67bbf6394583b42c2b9182572fcb33b450bb818dc838dbd',
    'fh_loader.exe': 'b89c090a5935cf8bb10ea63f328c4d890fc457d58342c1fb1f3e4b5d47ef8b61',
}
PRIMARY = (1, 2)
MANIFEST = (disk.UNIXNU[0], 1)
GUARDS = ((growth.FIRST + survey.hfs.BLOCKS, 1), (disk.FIRST - 1, 1))


def windows_arrival():
    """Bind the live USB instance to its PnP arrival, even if COM10 is reused."""
    require(os.name == 'nt', 'the board toolkit requires a Windows host')
    return _arrival(ctypes.WinDLL('cfgmgr32.dll'))


def _arrival(cm):
    size, node, kind = ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_uint32()
    ref = ctypes.byref
    usb = ctypes.c_wchar_p('USB')
    flags = 0x101  # CM_GETIDLIST_FILTER_ENUMERATOR | CM_GETIDLIST_FILTER_PRESENT
    require(cm.CM_Get_Device_ID_List_SizeW(ref(size), usb, flags) == 0 and
            1 < size.value <= 1 << 20, 'USB device list unavailable')
    names = ctypes.create_unicode_buffer(size.value)
    require(cm.CM_Get_Device_ID_ListW(usb, names, size.value, flags) == 0, 'USB topology changed')
    matches = [v for v in names[:].split('\0') if v.upper().startswith('USB\\VID_05C6&PID_9008\\')]
    require(len(matches) == 1, 'missing or ambiguous USB device instance')
    instance = ctypes.create_unicode_buffer(matches[0])
    require(cm.CM_Locate_DevNodeW(ref(node), instance, 0) == 0, 'EDL instance is absent')
    # Windows SDK devpkey.h, DEVPKEY_Device_LastArrivalDate, DEVPROP_TYPE_FILETIME.
    key = UUID('83da6326-97a6-4088-9453-a1923f573b29').bytes_le + struct.pack('<I', 102)
    arrival = ctypes.c_uint64()
    size.value = 8
    require(cm.CM_Get_DevNode_PropertyW(node, ctypes.create_string_buffer(key), ref(kind),
                                       ref(arrival), ref(size), 0) == 0 and
            kind.value == 0x10 and size.value == 8 and arrival.value > 0,
            'missing EDL arrival timestamp')
    return matches[0], arrival.value


def _directory(path):
    path = Path(path).absolute()
    for item in (path, *path.parents):
        require(item.is_dir() and not item.is_symlink() and
                not getattr(item, 'is_junction', lambda: False)(), 'linked or missing directory')
    return path


def _local(path, size=None):
    f = survey.local_file(path, size)
    require(f.stat().st_nlink == 1, 'aliased transfer file')
    return f


def _records(directory, write, attrs):
    """Verify the command actually logged by fh_loader and both raw-mode ACKs."""
    trace = _local(directory/'port_trace.txt').read_bytes()
    events = []
    for raw in trace.splitlines():
        line = raw.strip()
        if not line.startswith(b'<') or line.startswith((b'<?xml', b'<log ')):
            continue
        # R295's convertprogram2read log leaves the replaced tag's last
        # three characters on the closing wrapper. No payload is in it.
        if line in (b'<data>', b'</data>', b'</data>ta>'):
            continue
        node = ET.fromstring(line.removesuffix(b'</data>'))
        events.append((node.tag, node.attrib))
    require(events == [('program' if write else 'read', attrs),
                       ('response', {'value': 'ACK', 'rawmode': 'true'}),
                       ('response', {'value': 'ACK', 'rawmode': 'false'})],
            'unexpected Firehose command or ACK sequence')
    return growth.sha(trace)


def _request(xml, attrs):
    require(xml.tag == 'data' and not xml.attrib and len(xml) == 1 and
            xml[0].tag == 'program' and not len(xml[0]) and xml[0].attrib == attrs and
            not any((part or '').strip() for part in (xml.text, xml.tail, xml[0].text, xml[0].tail)),
            'invalid Firehose request')


class _Link:
    """One configured programmer. A lost generation permanently retires it."""

    def __init__(self, work, loop, toolkit, probe, rows, *, resume, binding=None):
        require(binding is None or (type(binding) is str and re.fullmatch('[a-f0-9]{64}', binding)),
                'invalid coordinator binding')
        self.work, self.loop, self.toolkit, self.probe = work, loop, toolkit, probe
        self.rows, _ = growth.bound_rows(rows)
        self.ranges = {(r['lba'], r['sectors']): i for i, r in enumerate(self.rows)}
        self.ledger = work/'ledger'
        self.in_flight = work/'firehose-in-flight'
        self.closed = False
        require(not (work/'retired').exists(), 'retired Firehose session')
        require(not self.in_flight.exists(), 'Firehose raw mode unresolved')
        if resume:
            with growth.exclusive(self.ledger):
                growth.history(self.ledger)
        port, token = probe()
        self.identity = self._identity(port, token)
        if not resume:
            programmer, _ = vendor.resolve_programmer(None)
            result = loop['attach_and_configure'](toolkit, port, programmer, work)
            require(result == {'mode': 'sahara-upload', 'device': 'COM10', 'location': '1-2.2',
                               'ufs_ack': True, 'uploaded_programmer_sha256': vendor.PROGRAMMER_SHA256},
                    'a fresh pinned Sahara upload is required')
        # A resumed host process must use the original configured programmer.
        # Never run another Sahara or configure command during recovery.
        attach = _local(_directory(work/'attach')/'session.log').read_bytes()
        config = _local(_directory(work/'configure')/'port_trace.txt').read_bytes()
        require(b'Successfully uploaded all images' in attach and b'Sahara protocol completed' in attach
                and b'[portstatus]firehose' not in attach, 'unproven Sahara upload')
        runpy.run_path(str(vendor.WORKFLOW_PATH.with_name('nx769j_edl_session.py')))['verify_ufs'](config)
        self.token = growth.sha((growth.PLAN + self.identity + growth.sha(attach) +
                                 growth.sha(config) + (binding or '')).encode())
        if resume:
            require(_local(work/'session', 64).read_bytes() == self.token.encode(),
                    'cannot resume a different EDL generation')
            with growth.exclusive(self.ledger):
                growth.check_session(self.ledger, self.state, 'resume')
        else:
            growth.commit(work/'session', self.token.encode())
        self.guard()

    @staticmethod
    def _identity(port, token):
        require((port.vid, port.pid, port.device, port.location) ==
                (0x05c6, 0x9008, 'COM10', '1-2.2') and type(token) is tuple and
                len(token) == 2 and type(token[0]) is str and bool(token[0]) and
                type(token[1]) is int and token[1] > 0, 'wrong EDL identity or arrival')
        return growth.sha(json.dumps((port.hwid, token)).encode())

    def guard(self, *, finishing=False):
        require(not self.closed and not (self.work/'retired').exists() and
                not (self.ledger/'000-mounted').exists(), 'closed or mounted session')
        require(finishing or not self.in_flight.exists(), 'Firehose raw mode unresolved')
        try:
            port, token = self.probe()
            require(self._identity(port, token) == self.identity, 'EDL generation changed')
        except Exception:
            self.closed = True
            growth.commit(self.work/'retired', b'USB identity lost\n')
            raise
        return port

    def state(self, _phase):
        self.guard()
        return {'session': self.token, 'never_mounted': True}

    def transfer(self, phase, at, count, data=None):
        """Check scope and durable intent independently at the tool boundary."""
        write = data is not None
        metadata = (at, count) in (PRIMARY, disk.BACKUP, MANIFEST, *GUARDS)
        require(type(at) is int and type(count) is int and
                ((not write and metadata) or
                 (not metadata and (at, count) in self.ranges and growth.FIRST <= at < growth.END and
                  0 < count <= min(growth.BATCH, growth.END-at))), 'invalid LUN0 range')
        if write:
            index = self.ranges[at, count]
            restore = phase in ('reverse', 'recover')
            action = 'undo-intent' if restore else 'intent'
            done = 'restored' if restore else 'verified'
            digest = self.rows[index]['old' if restore else 'new']
            require((restore or phase == 'grow') and type(data) is bytes and
                    len(data) == count*PAGE and growth.sha(data) == digest and
                    not (self.ledger/f'{index:03d}-{done}').exists() and
                    _local(self.ledger/f'{index:03d}-{action}').read_bytes() ==
                    f'{growth.PLAN} {action} {index}\n'.encode(), 'uncommitted or altered extent')
        self.guard()
        directory = Path(tempfile.mkdtemp(prefix='io-', dir=self.work))
        path = directory/'data.bin'
        attrs = dict(SECTOR_SIZE_IN_BYTES='4096', physical_partition_number='0',
                     label='nxvar', start_sector=str(at), num_partition_sectors=str(count),
                     filename='data.bin', sparse='false')
        xml = self.loop['build_transfer_xml']([('nxvar', 0, at, count, path.name)])
        _request(xml, attrs)
        args = ['--skip_config']
        if write:
            with path.open('xb') as f:
                require(f.write(data) == len(data), 'short staging write')
                f.flush()
                os.fsync(f.fileno())
            require(survey.hfs.digest(_local(path, len(data))) == digest, 'staged range changed')
            args.append('--search_path=' + str(directory))
        else:
            require(not path.exists() and not path.is_symlink(), 'stale read destination')
            args.append('--convertprogram2read')
        port = self.guard()
        # A lost writer may leave the controller consuming raw payload bytes.
        # Do not send even a read XML until the previous exchange is complete.
        growth.commit(self.in_flight, (directory.name + '\n').encode())
        try:
            self.loop['run_tool'](self.toolkit, port, directory, 'fh_loader.exe',
                                  args, self.loop['ACK'], 180, xml, create=False)
        finally:
            self.guard(finishing=True)
        _request(ET.parse(_local(directory/'request.xml')).getroot(), attrs)
        trace = _records(directory, write, attrs)
        self.in_flight.unlink()
        growth.sync_directory(self.work)
        raw = _local(path, count*PAGE)
        if not write:
            data = raw.read_bytes()
            require(len(data) == count*PAGE, 'short readback')
            digest = growth.sha(data)
        record = dict(phase=phase, write=write, lun=0, lba=at, sectors=count,
                      sha256=digest, trace_sha256=trace, session=self.token)
        growth.commit(directory/'receipt.json', json.dumps(record).encode())
        raw.unlink()  # Only the private, generated transfer file. Both rollback archives stay intact.
        return data


class _Callbacks:
    def __init__(self, link, rows, mode):
        self.link, self.rows, self.mode = link, rows, mode
        self.next_read = 0
        self.last_write = -1
        self.pending = self.permit = None
        self.ready = False

    def _row(self, index, at, count):
        require(type(index) is int and 0 <= index < len(self.rows) and
                type(at) is int and type(count) is int, 'invalid delta index')
        row = self.rows[index]
        require((at, count) == (row['lba'], row['sectors']), 'range outside pinned delta')
        return row

    def compare(self, phase, index, at, count):
        self._row(index, at, count)
        recover = self.mode == 'recover'
        if not self.ready:
            require(phase == ('recover' if recover else 'source') and index == self.next_read,
                    'unexpected preimage order')
            self.next_read += 1
        else:
            require(phase == ('restored' if recover else 'verify') and self.pending == index,
                    'unexpected readback order')
            self.pending = None
        return self.link.transfer(phase, at, count)

    def program(self, index, at, count, data):
        self._row(index, at, count)
        expected = 'precommit' if index == len(self.rows)-1 else 'program'
        require(self.ready and self.permit == expected and self.pending is None and
                index > self.last_write, 'unarmed or altered extent')
        self.permit = None
        self.pending = self.last_write = index
        self.link.transfer(self.mode, at, count, data)

    def checkpoint(self, phase):
        tag = phase.removeprefix('recover-')
        require((phase != tag) == (self.mode == 'recover') and
                tag in ('before', 'ready', 'program', 'precommit', 'after') and
                self.pending is None and self.permit is None, 'invalid migration checkpoint')
        if tag != 'program':
            a = self.link.transfer(phase, *PRIMARY)
            b = self.link.transfer(phase, *disk.BACKUP)
            disk.validate_tables(a, b)
            require(growth.sha(a+b) == survey.GPT, 'changed LUN0 GPT')
            require(growth.sha(self.link.transfer(phase, *MANIFEST)) == survey.hfs.MANIFEST,
                    'changed signed root manifest')
            for guard in GUARDS:
                require(self.link.transfer(phase, *guard) == bytes(PAGE), 'changed reserved guard')
        if tag == 'ready':
            require(self.next_read == len(self.rows), 'incomplete preflight')
            self.ready = True
        if tag in ('program', 'precommit'):
            self.permit = tag
        return self.link.state(phase)


class Session:
    """Use one acquired link and a single journal for all directions."""

    def __init__(self, link, source):
        self._link, self._source = link, source
        self._rows, self._size = growth.bound_rows(link.rows)

    def _run(self, mode, *, before_first=None, before_primary=None):
        require(before_first is None or (mode == 'grow' and callable(before_first)),
                'first-write checkpoint requires fresh growth')
        self._link.guard()
        callbacks = _Callbacks(self._link, self._rows, mode)
        ledger = self._link.ledger
        started = before_first is None

        def checkpoint(phase):
            nonlocal started
            state = callbacks.checkpoint(phase)
            if not started and phase == 'program':
                # apply_delta has compared every old extent and published
                # 000-grow. write_rows has checked the first payload but
                # has not issued the first Data write intent.
                require(callbacks.ready and callbacks.next_read == len(self._rows) and
                        callbacks.last_write == -1 and
                        growth.history(ledger) == (False, False, 0, 0, 0, False, None),
                        'invalid first-write checkpoint')
                growth.check_session(ledger, self._link.state, 'handoff')
                require(before_first() is True, 'handoff not confirmed')
                state = self._link.state(phase)
                started = True
            if before_primary and phase in ('precommit', 'recover-precommit'):
                before_primary()
                self._link.guard()
            return state

        def program(*args):
            require(started, 'first-write checkpoint missing')
            callbacks.program(*args)

        ops = (callbacks.compare, program, checkpoint)
        with _local(self._source/'before.bin', self._size).open('rb') as before, \
                _local(self._source/'after.bin', self._size).open('rb') as after:
            if mode == 'recover':
                return growth.undo_interrupted(self._rows, before, *ops, ledger, grown=after)
            reverse = mode == 'reverse'
            return growth.apply_delta(self._rows, before if reverse else after, *ops,
                                      ledger=ledger, reverse=reverse)

    def grow(self):
        return self._run('grow')

    def reverse(self):
        return self._run('reverse')

    def recover(self):
        return self._run('recover')

    def seal(self):
        self._link.guard()
        growth.mark_mounted(self._link.ledger)
        self._link.closed = True


def open_session(plan_dir, rollback, work, *, authorized=False, resume=False):
    """Windows only. Caller must already hold explicit permission for the migration."""
    return _bound_session(plan_dir, rollback, work, authorized=authorized, resume=resume, binding=None)


@contextmanager
def _bound_session(plan_dir, rollback, work, *, authorized, resume, binding):
    require(authorized is True, 'separate migration authorization required')
    require(os.name == 'nt' and type(resume) is bool, 'Windows Firehose session required')
    source = _directory(plan_dir)
    original = _directory(rollback)
    work = Path(work).absolute()
    _directory(work.parent)
    plan = growth.read_plan(source)
    growth.bound_rows(plan['rows'])
    receipt = growth.pinned(original/'survey.json', growth.SURVEY)
    require(receipt['gpt'] == survey.GPT and receipt['hfs'] == growth.SOURCE and
            receipt['manifest'] == survey.hfs.MANIFEST and receipt['owner'] == survey.OWNER,
            'incorrect rollback receipt')
    for i, (_, count) in enumerate(survey.geometry()):
        label = 'backup' if i < 6 or 8 <= i < 16 else 'scan'
        _local(_directory(original/f'{label}-{i:02d}')/'data.bin', count*PAGE)
    toolkit = vendor.resolve_toolkit(None)
    for name, expected in TOOLS.items():
        require(survey.hfs.digest(_local(toolkit/name)) == expected, 'unexpected vendor tool')
    with pipeline.device_operation_lock(pipeline.load_config(), 'nx769j-hfs-growth'):
        if not resume:
            work.mkdir(exist_ok=False)
        link = _Link(_directory(work), vendor.load_workflow(), toolkit,
                     lambda: (vendor.require_exact_edl(), windows_arrival()),
                     plan['rows'], resume=resume, binding=binding)
        try:
            yield Session(link, source)
        finally:
            link.closed = True
