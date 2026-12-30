"""Explicitly coordinated A-slot pair and R315 migration. No CLI or reset operation."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import runpy
import tempfile
import threading
from xml.etree import ElementTree as ET

import nx769j_hfs_growth_edl as edl
from nx769j_owner_snapshot import require

g = edl.growth
PAGE = g.PAGE
ORDER = ('vendor_boot_a', 'boot_a')
SOURCES = {'package/storage/Nx769jHfsWindow.h', 'package/storage/Nx769jResidentUfs.h',
           'package/storage/Nx769jResidentDirect.inc', 'scripts/build-nx769j-sheng-ufs.py'}
EXTENTS = {'PrimaryGPT': (0, 6), 'vendor_boot_a': (281670, 24576),
           'boot_a': (112006, 24576), 'recovery_a': (313990, 25600)}
FILES = {'PrimaryGPT': 'gpt.bin', 'vendor_boot_a': 'vendor_boot.img',
         'boot_a': 'boot.img', 'recovery_a': 'recovery.img'}
PASS = 'PASS candidate-specific host checks only. No Data state or device operation was tested.'

# scripts/verify-nx769j-ufs-linked.py --require-final-fence runs these
# cases against the physical kernel. Keep this check usable on the EDL
# host without loading an emulator or executing anything from the archive.
FINAL_STOP = {
    'no_writes': '0xe0b', 'already_synced': '0x1e5b', 'unsynced': '0x1e5b',
    'late_write': '0x1e5b', 'failed_write': '0x2e3b', 'fatal': '0x2f9b',
    'outstanding': '0x229b', 'doorbell': '0x229b',
}
SHUTDOWN = {
    'healthy': '0x1e5b', 'doorbell': '0x228b', 'fatal': '0x2f8b',
    'pending': '0x228b', 'write_failure': '0x2ebb',
}


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def _file(path, size=None):
    edl._directory(path.parent)
    return edl._local(path, size)


def _checked(path, expected, size=None):
    path = _file(path, size)
    require(edl.survey.hfs.digest(path) == expected, f'digest mismatch for {path.name}')
    return path


def _read(path):
    return json.loads(_file(path).read_bytes())


def _gpt(blob):
    loop = runpy.run_path(str(edl.vendor.WORKFLOW_PATH))
    table = loop['parse_gpt4'](blob)
    require(loop['resolve_active_slot'](table)[0] == 'a' and
            loop['validate_boot_extent'](table, 'a') == EXTENTS['boot_a'], 'unexpected active slot')
    for part in (*ORDER, 'recovery_a'):
        first, count = EXTENTS[part]
        item = table['entries'][part]
        require((item['first_lba'], item['sectors']) == (first, count) and
                table['first_usable_lba'] <= first and first+count-1 <= table['last_usable_lba'] and
                all(name == part or e['last_lba'] < first or first+count <= e['first_lba']
                    for name, e in table['entries'].items()), 'unsafe LUN4 layout')


def _image_set(root, mode):
    folder = edl._directory(root/'candidate')
    data = _read(folder/'manifest.json')
    inputs, loader = data['inputs'], data['loader']
    cmd = inputs['command'].split()
    expected = ['nx-hfs-16=1'] if mode == 'persistent-16g' else []
    require(data['device_write'] is False and data['runtime_qualified'] is False and
            data['carrier'] == loader['payload_source'] == 'vendor_boot_a' and
            inputs['target'] == loader['target'] == 'ios-27.0.1-24A446' and
            loader['device'] == 'NX769J' and loader['qemu_test'] is False and
            loader['diagnostic'] is False and inputs['binding'] == loader['binding_sha256'] and
            loader['sha256'] == data['loader_sha256'] and
            inputs['members']['kernel'] == inputs['kernel']['sha256'] and
            inputs['hfs_mode'] == mode and inputs['app_namespace'] == 'alias' and
            [a for a in cmd if a.partition('=')[0] == 'nx-hfs-16'] == expected, 'wrong image profile')
    for arg in ('nx-hfs=1', 'nx-owner-disk=1', 'nx-hfs-hi=0x145e1624', 'nx-hfs-lo=0x85db3cbd',
                'data-persist=0', 'sheng-data-persist=0', 'nx769j-ufs-ro=1'):
        require([a for a in cmd if a.partition('=')[0] == arg.partition('=')[0]] == [arg],
                'unexpected storage argument')
    images = {'boot_a': data['output_sha256'], 'vendor_boot_a': data['vendor_boot_a']['output_sha256']}
    for part in ORDER:
        _checked(folder/FILES[part], images[part], EXTENTS[part][1]*PAGE)
    kernel = inputs['kernel']['sha256']
    raw = _checked(folder/'kernel.macho', kernel).read_bytes()
    _checked(folder/'loader.efi', data['loader_sha256'])
    payload = _checked(folder/'NX769J.XNUP', data['xnup_sha256']).read_bytes()
    with (folder/'vendor_boot.img').open('rb') as image:
        image.seek(PAGE)
        require(image.read(len(payload)) == payload and payload.count(raw) == 1 and
                (inputs['command'].encode()+b'\0') in payload, 'payload and kernel mismatch')
    require((b'NX769J HFSX shadow base=read-only' in raw) == (mode == 'shadow') and
            (b'physical_writes=disabled' in raw) == (mode == 'shadow') and
            (b'NX769J HFSX LUN0 first=' in raw) == (mode == 'persistent-16g') and
            (b'NX769J HFSX 16GiB admitted' in raw) == (mode == 'persistent-16g') and
            (mode == 'shadow' or b'journal writer' in raw), 'transport mismatch')
    return images, kernel


def _check_link(logs, kernel):
    linked = _read(logs/'link.json')
    require(linked['mode'] == 'persistent-16g' and linked['shadow'] is False and
            linked['hfs_blocks'] == 4194304 and linked['kernel'] == kernel, 'wrong linked geometry')


def _require_production(candidate, kernel):
    """Check the bound image itself and its saved linked-instruction replay."""
    raw = _file(candidate/'candidate/kernel.macho').read_bytes()
    require(g.sha(raw) == kernel, 'physical kernel changed since pairing')
    require(b'NX769J SystemOS system mount=1\n\0' in raw, 'missing SystemOS system mount')
    require(b'NX769J UFS FINAL fence=1 ' in raw, 'missing final UFS fence')
    logs = edl._directory(candidate/'logs')
    _check_link(logs, kernel)

    def unique(items):
        obj = dict(items)
        require(len(obj) == len(items), 'duplicate linked UFS evidence field')
        return obj

    try:
        path = _file(logs/'ufs-linked.json')
        require(path.stat().st_size <= 65536, 'oversized linked UFS evidence')
        replay = json.loads(path.read_bytes(), object_pairs_hook=unique)
    except FileNotFoundError as exc:
        raise ValueError('missing linked UFS evidence') from exc
    require(type(replay) is dict and replay.get('kernel_sha256') == kernel and
            replay.get('scope') == 'linked instructions with simulated SCSI' and
            replay.get('device_access') is False and replay.get('scsi_boundary') in ('combined', 'issue-await'),
            'wrong linked UFS kernel or replay scope')
    boundaries = []
    for gib in (4, 8, 12, 16):
        first = g.FIRST + (gib << 30)//PAGE - 1
        writes = [[first, 32], [first+32, 1]] if gib < 16 else [[first, 1]]
        boundaries.append(dict(gib=gib, writes=writes))
    require(replay.get('write_fua') is True and type(replay.get('rejected')) is int and
            replay['rejected'] == 8 and _bytes(replay.get('boundaries')) == _bytes(boundaries) and
            replay.get('shutdown') == SHUTDOWN and replay.get('final_stop') == FINAL_STOP,
            'incomplete linked UFS boundary or final_stop evidence')


def inspect_pair(previous, candidate, *, production=False):
    """Keep historical bindings readable. Use production=True before a new migration."""
    require(type(production) is bool, 'invalid production selection')
    previous, candidate = map(edl._directory, (previous, candidate))
    prior, old_kernel = _image_set(previous, 'shadow')
    target, kernel = _image_set(candidate, 'persistent-16g')
    handset = edl._directory(previous/'handset')
    record = _read(handset/'install-record.json')
    recovery = record['readback']['recovery_a']
    gpt = record['gpt-after']
    writes = record['partition_write']
    if writes == ['boot_a']:
        # An EFI-only update still backs up and re-reads both images. The
        # inherited vendor image must be byte-identical to the candidate.
        name = 'vendor_boot_a'
        require(record.get('unchanged') == [name] and
                record['backup'].get(name) == prior[name], 'unproven inherited vendor pair')
        _checked(handset/'backup'/FILES[name], prior[name], EXTENTS[name][1]*PAGE)
    else:
        require(writes == list(ORDER) and not record.get('unchanged'), 'invalid pair write set')
    require(record['verified'] is True and record['reset'] is False and
            record['candidate'] == prior and
            record['readback'] == dict(prior, recovery_a=recovery) and
            record['backup']['recovery_a'] == recovery and record['gpt-before'] == gpt and
            record['edl'] == dict(mode='sahara-upload', device='COM10', location='1-2.2',
                                  ufs_ack=True, uploaded_programmer_sha256=edl.vendor.PROGRAMMER_SHA256),
            'missing verified previous pair')
    for name, pin in record['readback'].items():
        _checked(handset/'readback'/FILES[name], pin, EXTENTS[name][1]*PAGE)
    _gpt(_checked(handset/'gpt-after'/'gpt.bin', gpt, 6*PAGE).read_bytes())
    text = _file(candidate/'preflight.log').read_text(encoding='utf-8-sig').strip()
    require(text.endswith('\n'+PASS), 'missing host-only preflight')
    host = json.loads(text.removesuffix(PASS))
    qemu = _read(candidate/'qemu-data'/'result.json')
    require(host['host_only'] is True and host['hardware_qualified'] is False and
            host['device_write'] is False and host['storage'] == 'persistent-16g' and
            host['images'] == target and host['kernel'] == kernel and
            host['qemu_entry_samples'] >= 64 and host['rejections'] == 12 and
            qemu['device_write'] is False and qemu['runtime_qualified'] is False and
            [c['name'] for c in qemu['cases']] == ['cpu-contract', 'native-xnu'] and
            all(c['passed'] is True for c in qemu['cases']) and
            qemu['cases'][1]['kernel_sha256'] == kernel, 'unverified host candidate')
    logs = edl._directory(candidate/'logs')
    _check_link(logs, kernel)
    if production:
        _require_production(candidate, kernel)
    sources = _file(logs/'source.sha').read_bytes()
    seen = {}
    for line in sources.decode().splitlines():
        pin, name = line.split('  ', 1)
        require(re.fullmatch('[a-zA-Z0-9._/-]+', name) and not name.startswith('/') and
                '..' not in name.split('/') and seen.setdefault(name, pin) == pin, 'invalid linked source path')
        _checked(logs/'linked-source'/name, pin)
    require(SOURCES <= seen.keys(), 'incomplete linked storage sources')
    evidence = dict(plan=g.PLAN, previous=prior, previous_kernel=old_kernel,
                    target=target, kernel=kernel, recovery=recovery, gpt=gpt,
                    source_list=g.sha(sources), host_report=g.sha(text.encode()))
    return dict(evidence, binding=g.sha(_bytes(evidence)))


def _verify_rollback(root):
    # Hash the retained local chunks. This never rereads the handset.
    info = g.pinned(root/'survey.json', g.SURVEY)
    scan, duplicate, backup = info['passes']
    require(scan == duplicate and info['writes'] == [], 'invalid local rollback')
    for group, rows in [('scan', scan), ('backup', backup)]:
        for row in rows:
            _checked(root/f"{group}-{row['index']:02d}"/'data.bin', row['sha256'], row['sectors']*PAGE)
    require(sorted(row['index'] for row in scan+backup) == list(range(32)), 'missing local rollback')


class _Pair:
    """Own the two fixed LUN4 write targets. The Data adapter retains its LUN0 allowlist."""

    def __init__(self, session, candidate, evidence, resume):
        self._data, self._link = session, session._link
        self._source, self._evidence = candidate/'candidate', evidence
        self._root = self._link.work/'pair'
        self._receipt = _bytes(dict(evidence, session=self._link.token))
        self._arm = None
        self._gate = threading.Lock()
        self._state = 'new'
        if resume:
            self._ready()
            complete, reversing, *_ = g.history(self._link.ledger)
            self._state = 'grown' if complete and not reversing else 'interrupted'

    def _begin(self, *allowed):
        with self._gate:
            require(self._state in allowed, 'invalid pairing phase')
            self._state = 'halted'  # Every exception leaves this handle unusable.
        self._link.guard()

    def _expected(self, old):
        e = self._evidence
        return dict(e['previous' if old else 'target'], PrimaryGPT=e['gpt'], recovery_a=e['recovery'])

    def _backup(self):
        require(_file(self._root/'bound').read_bytes() == self._receipt, 'wrong pair binding')
        for part, pin in self._expected(True).items():
            _checked(self._root/'backup'/FILES[part], pin, EXTENTS[part][1]*PAGE)

    def _ready(self):
        self._backup()
        require(_file(self._root/'installed').read_bytes() == self._receipt, 'unconfirmed pair')
        for part in ORDER:
            for event in ('intent', 'verified'):
                require(_file(self._root/f'install-{part}-{event}').read_bytes() == self._receipt,
                        'missing pair evidence')
        require(not list(self._root.glob('restore-*')), 'pair restoration already started')

    def _exchange(self, part, old, *, write=False, save=False):
        link = self._link
        require(part in EXTENTS and (not write or part in ORDER) and not (write and save),
                'outside paired partitions')
        pin, (at, n) = self._expected(old)[part], EXTENTS[part]
        link.guard()
        folder = Path(tempfile.mkdtemp(prefix='lun4-', dir=link.work))
        path = folder/'image.img'
        attrs = dict(SECTOR_SIZE_IN_BYTES='4096', physical_partition_number='4', label=part,
                     start_sector=str(at), num_partition_sectors=str(n), filename=path.name, sparse='false')
        xml = link.loop['build_transfer_xml']([(part, 4, at, n, path.name)])
        edl._request(xml, attrs)
        args = ['--skip_config']
        if write:
            require(self._arm == (part, old), 'unarmed pair write')
            self._arm = None
            action = 'restore' if old else 'install'
            marker = self._root/f'{action}-{part}-intent'
            require(_file(marker).read_bytes() == self._receipt, 'missing pair intent')
            source = self._root/'backup' if old else self._source
            g.commit(path, _checked(source/FILES[part], pin, n*PAGE).read_bytes())
            _checked(path, pin, n*PAGE)
            args.append('--search_path='+str(folder))
        else:
            args.append('--convertprogram2read')
        port = link.guard()
        g.commit(link.in_flight, (folder.name+'\n').encode())
        try:
            link.loop['run_tool'](link.toolkit, port, folder, 'fh_loader.exe', args,
                                  link.loop['ACK'], 180, xml, create=False)
        finally:
            link.guard(finishing=True)
        edl._request(ET.parse(_file(folder/'request.xml')).getroot(), attrs)
        trace = edl._records(folder, write, attrs)
        _checked(path, pin, n*PAGE)
        if part == 'PrimaryGPT':
            _gpt(path.read_bytes())
        if save:
            g.commit(self._root/'backup'/FILES[part], path.read_bytes())
        g.commit(folder/'receipt.json', _bytes(dict(lun=4, part=part, lba=at, sectors=n,
                 sha256=pin, write=write, session=link.token, trace_sha256=trace)))
        path.unlink()
        link.in_flight.unlink()
        g.sync_directory(link.work)

    def _check(self, old=False, *, save=False):
        for part in ('PrimaryGPT', 'recovery_a', *ORDER):
            self._exchange(part, old, save=save)

    def _replace(self, old):
        action = 'restore' if old else 'install'
        source = self._root/'backup' if old else self._source
        for part in ORDER:
            _checked(source/FILES[part], self._expected(old)[part], EXTENTS[part][1]*PAGE)
        for part in ORDER:
            g.commit(self._root/f'{action}-{part}-intent', self._receipt)
            self._arm = part, old
            self._exchange(part, old, write=True)
            self._exchange(part, old)
            g.commit(self._root/f'{action}-{part}-verified', self._receipt)
        # boot_a was just read back. Recheck the vendor image after that
        # final write as well, then confirm the GPT and recovery partition.
        for part in ('vendor_boot_a', 'PrimaryGPT', 'recovery_a'):
            self._exchange(part, old)

    def prepare_pair(self):
        self._begin('new')
        self._root.mkdir()
        (self._root/'backup').mkdir()
        g.commit(self._root/'bound', self._receipt)
        self._check(True, save=True)
        self._backup()
        self._state = 'prepared'

    def grow(self):
        self._begin('prepared')
        self._backup()

        def install():
            # Only fresh growth may enter here, inside its locked ledger.
            require(not list(self._root.glob('install*')), 'duplicate or out-of-order install')
            self._backup()
            self._check(True)
            # Recheck after the potentially long preimage scan, before
            # committing any intent to install the new boot pair.
            _require_production(self._source.parent, self._evidence['kernel'])
            self._replace(False)
            g.commit(self._root/'installed', self._receipt)
            return True

        result = self._data._run('grow', before_first=install, before_primary=self._check)
        self._state = 'grown'
        return result

    def _undo(self, mode, allowed):
        self._begin(allowed)
        self._ready()
        self._check()
        with g.exclusive(self._link.ledger):
            self._rollback_limit = g.history(self._link.ledger)[3]
        result = self._data._run(mode, before_primary=self._check)
        self._state = 'restored-data'
        return result

    def reverse(self):
        return self._undo('reverse', 'grown')

    def recover(self):
        return self._undo('recover', 'interrupted')

    def restore_pair(self):
        self._begin('restored-data')
        n = self._rollback_limit
        require(_file(self._link.ledger/f'{n:03d}-rolled-back').read_bytes() ==
                f'{g.PLAN} rolled-back {n}\n'.encode(), 'missing Data rollback evidence')
        self._ready()
        self._check()
        self._replace(True)
        g.commit(self._root/'restored', self._receipt)
        self._state = 'closed'

    def seal(self):
        self._begin('grown')
        self._ready()
        self._check()
        # A resumed transaction may undo an older migration, but may
        # only commit to a boot after meeting today's production checks.
        _require_production(self._source.parent, self._evidence['kernel'])
        self._data.seal()
        self._state = 'closed'


@contextmanager
def open_pair(plan_dir, rollback, work, previous, candidate, *, binding=None,
              authorized=False, pair_authorized=False, resume=False):
    """Only explicitly authorized callers may acquire the single board lease."""
    require(authorized is True and pair_authorized is True, 'Data and boot pair authorization required')
    require(type(resume) is bool, 'invalid resume selection')
    evidence = inspect_pair(previous, candidate, production=not resume)
    require(type(binding) is str and binding == evidence['binding'], 'wrong approved pairing')
    _verify_rollback(edl._directory(rollback))
    with edl._bound_session(plan_dir, rollback, work, authorized=authorized, resume=resume,
                            binding=binding) as session:
        yield _Pair(session, edl._directory(candidate), evidence, resume)
