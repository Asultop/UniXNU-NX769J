"""Attach one NX769J 9008 session using the board's vendor tool runner.

The caller holds the device lease and verifies the GPT and full backups after
this step. A fresh CDC handover normally needs Sahara. An interrupted installer
can leave the same USB identity running Firehose until reset.
"""
from pathlib import Path
import re
import xml.etree.ElementTree as ET


def _check_port(loop, port, location):
    """Never carry a previous protocol decision across a USB identity change."""
    def identity(p):
        return p.vid, p.pid, p.device, (p.location or '').split(':', 1)[0]

    expected = (0x05c6, 0x9008, port.device, location)
    if not location or not port.device or identity(port) != expected:
        raise RuntimeError('Expected a single NX769J EDL port on the configured USB path')
    if [identity(p) for p in loop.edl_ports()] != [expected]:
        raise RuntimeError('EDL port disappeared, changed or became ambiguous')


def resident_firehose(log: bytes) -> bool:
    """Recognize the pre-upload response from the pinned QSaharaServer toolkit."""
    status = re.findall(rb'(?m)^\[portstatus\](\w+)\s*$', log)
    if status != [b'firehose'] or any(marker in log for marker in (
            b'SAHARA_HELLO', b'SAHARA_READ_DATA', b'SAHARA_WAIT_DONE',
            b'Successfully uploaded all images', b'Sahara protocol completed')):
        return False
    return bool(re.search(
        rb'SAHARA_WAIT_HELLO.*?\[portstatus\]firehose.*?is_firehose:\d+ FIREHOSE MODE DETECTED\.'
        rb'.*?sahara_main:\d+ Sahara protocol error', log, re.DOTALL))


def verify_ufs(trace: bytes) -> None:
    """The storage type log precedes the configure response and can outlive a NAK."""
    responses = re.findall(rb'(?m)^\s*(<response\b[^>]*?/>)', trace)
    if len(responses) == 1 and b'Got the ACK for the <configure>' in trace:
        response = ET.fromstring(responses[0])
        if response.get('value') == 'ACK' and response.get('MemoryName') == 'UFS':
            return
    raise RuntimeError('Expected one acknowledged UFS Firehose configuration')


def attach_and_configure(loop, toolkit, port, programmer, round_dir, *, location):
    """Run Sahara once, then require UFS configuration on the same port.

    Pass the imported nx769j-9008-loop module as loop. Use a fresh round
    directory for each attempt. No partition or reset commands are issued.
    """
    programmer = Path(programmer).resolve(strict=True)
    digest = loop.sha256(programmer)
    if digest != loop.PROGRAMMER_SHA256:
        raise RuntimeError('Unexpected Firehose programmer SHA-256')
    work = Path(round_dir).resolve()
    attach, configure = work / 'attach', work / 'configure'
    if attach.exists() or configure.exists():
        raise FileExistsError('Use a fresh attach and configure directory')
    _check_port(loop, port, location)
    try:
        loop.run_tool(toolkit, port, attach, 'QSaharaServer.exe',
                      ['-t', '8', '-s', '13:' + str(programmer)],
                      b'Successfully uploaded all images', 30)
    except RuntimeError as error:
        # Never turn a timeout, a partial upload, or a generic Sahara error
        # into permission to continue. Only this invocation's log counts.
        if not str(error).startswith('attach: QSaharaServer.exe failed rc='):
            raise
        if not resident_firehose((attach / 'session.log').read_bytes()):
            raise
        mode = 'firehose-direct'
    else:
        log = (attach / 'session.log').read_bytes()
        if b'Sahara protocol completed' not in log or b'[portstatus]firehose' in log:
            raise RuntimeError('Incomplete or ambiguous Sahara upload')
        mode = 'sahara-upload'
    _check_port(loop, port, location)
    loop.run_tool(toolkit, port, configure, 'fh_loader.exe',
                  ['--configure'], b'Storage type set to value UFS', 20)
    verify_ufs((configure / 'port_trace.txt').read_bytes())
    _check_port(loop, port, location)
    return {'mode': mode, 'device': port.device, 'location': location, 'ufs_ack': True,
            'uploaded_programmer_sha256': digest if mode == 'sahara-upload' else None}
