#!/usr/bin/env python3
"""List USB serial ports or capture one attachment of a board debug console."""
import argparse
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import serial
from serial.tools import list_ports

from nx769j_cdc_boot import BOOT_LEASE, EARLY_MARKER, ObserverText
from nx769j_cdc_panic import PanicDetector
from nx769j_cdc_watchdog import HostWatchdog
from nx769j_console_port import BUILDS, CDC, EdlHandshake, console_build, is_console, dual_interface, paired_ports

EDL = (0x05C6, 0x9008)
RETURN_BUDGET = 25  # Capture reserve for the lease, independent of EDL observation.
EDL_OBSERVATION_WINDOW = 60  # Allow Windows to enumerate after a lost CDC attachment.
XNU_MARKERS = {build: f'NX769J XNU {build} kernel_bootstrap_thread irqs on'.encode('ascii') for build in BUILDS}
XNU_MARKER = XNU_MARKERS['20F66']


def report(message):
    print(f'{datetime.now(timezone.utc).isoformat(timespec="milliseconds")} {message}', flush=True)


def usb_ports():
    return [p for p in paired_ports(list_ports.comports()) if p.vid is not None and p.pid is not None]


def usb_path(port):
    return (port.location or '').split(':', 1)[0]


def observation_times(*, last_ack=None, link_loss=None, go=None, fresh_edl=None):
    def stamp(value):
        return 'unknown' if value is None else f'{value:.6f}'
    return ' '.join(f'{name}_monotonic={stamp(value)}' for name, value in
                    (('last_ack', last_ack), ('link_loss', link_loss), ('go', go), ('fresh_edl', fresh_edl)))


def watchdog_return(cable, started, deadline, *, unfed=False, requested=None,
                    link_loss=None, timing_known=True, absent_at=None, reboot_output=None):
    # Same-path recovery and lease timing are separate evidence. Serial-open
    # admission establishes an EDL-absent baseline on this physical USB path.
    # First observation is an upper bound on arrival, never the reset instant.
    lease, event, minimum = (45, 'CDC open without FEED', 40) if unfed else (15, 'last ACK', 14)
    last_ack = None if unfed else started
    report('EDL observation started ' + observation_times(last_ack=last_ack, link_loss=link_loss,
                                                         go=requested) + f' deadline_monotonic={deadline:.6f}')
    vacant = False
    new_cdc = None
    while time.monotonic() < deadline:
        try:
            plugs = [p for p in usb_ports() if usb_path(p) == cable and dual_interface(p) != 2]
        except OSError as error:
            report(f'USB enumeration unavailable: {error}')
            time.sleep(0.1)
            continue
        # A reset can start a new 24A446 boot instead of entering EDL.
        # Wait once for the new boot lease. Optional passive capture sends no FEED.
        # A stale COM name (no observed gap) is not a new attachment.
        if not plugs:
            vacant = True
        elif vacant and new_cdc is None and len(plugs) == 1 and is_console(plugs[0]):
            if console_build(plugs[0]) == '24A446':
                new_cdc = time.monotonic()
                deadline = max(deadline, new_cdc + 55)
                report(f'New 24A446 CDC on USB {cable} at monotonic={new_cdc:.6f}; '
                       f'not EDL. Observing without FEED until monotonic={deadline:.6f}.')
                if reboot_output is not None:
                    # The first handle is closed. Recheck identity and location in
                    # capture. The short read has no watchdog, GO or return waiter.
                    try:
                        result = capture(CDC, plugs[0].device, reboot_output, 12,
                                         build='24A446', early=True, location=cable)
                        report(f'Separate unfed reboot capture exit {result}.')
                    except (ValueError, OSError) as error:
                        report(f'Reboot capture unavailable: {error}')
                    continue
        if len(plugs) == 1 and (plugs[0].vid, plugs[0].pid) == EDL:
            now = time.monotonic()
            report('EDL observation ' + observation_times(last_ack=last_ack, link_loss=link_loss,
                                                         go=requested, fresh_edl=now))
            if absent_at is None or now < absent_at:
                report(f'{plugs[0].device} 05c6:9008 on USB {cable}; freshness is unverified.')
                return False
            report(f'Physical same-path recovery observed: {plugs[0].device} 05c6:9008 on USB {cable} '
                   f'after CDC loss; EDL absent at monotonic={absent_at:.6f}.')
            if new_cdc is not None:
                report(f'EDL appeared {now - new_cdc:.3f}s after another CDC attachment. '
                       'Not a direct return from the captured boot.')
                return False
            if not timing_known or started is None:
                report('Lease timing unknown. Physical recovery does not verify watchdog causality.')
                return False
            # GO deliberately returns *before* the feeding lease expires.
            # Only apply the lease window when no GO could have been sent.
            if requested is not None:
                after_go = now - requested
                report(f'{plugs[0].device} 05c6:9008 on USB {cable}, {after_go:.3f}s after CDC-EDL GO.')
                if (started <= requested <= now and after_go <= RETURN_BUDGET and
                        (link_loss is None or requested <= link_loss <= now)):
                    report('CDC-EDL requested return observed; watchdog causality is unproven.')
                    return True
                report('CDC-EDL causal timing is unverified.')
                return False
            elapsed = now - started
            if link_loss is not None and not minimum <= link_loss - started <= elapsed:
                report('CDC link-loss timing is outside the watchdog lease window; causal timing is unknown.')
                return False
            report(f'{plugs[0].device} 05c6:9008 on USB {cable}, {elapsed:.3f}s after {event}.')
            if minimum <= elapsed <= lease + 10:
                report('Lease-timed same-path EDL return verified. USB enumeration cannot independently identify reset cause.')
                return True
            report(f'Outside the expected {lease} s lease and USB enumeration interval. '
                   'Physical recovery alone cannot verify watchdog return.')
            return False
        time.sleep(0.1)
    report('EDL observation timed out ' + observation_times(last_ack=last_ack, link_loss=link_loss, go=requested))
    report(f'No fresh 05c6:9008 at USB {cable} before timeout.')
    return False


def capture(identity, port_name, output, seconds, require_xnu_marker=False, watchdog=False, build=None,
            *, early=False, verify_return=False, location=None, verify_unfed=False, watchdog_acks=None,
            until_fault=False, edl_on_fault=False, edl_on_ui_loop=False, edl_at_end=False, thermal_stop_c=None,
            reboot_output=None, max_bytes=None):
    if max_bytes is not None and max_bytes <= 0:
        raise ValueError('--max-bytes must be positive')
    if reboot_output is not None:
        if not until_fault or not location:
            raise ValueError('--reboot-out requires --watchdog-until-fault and --location')
        if reboot_output.resolve() == output.resolve() or reboot_output.exists():
            raise ValueError('--reboot-out requires a separate new file')
    if thermal_stop_c is not None and (not edl_at_end or not 1 <= thermal_stop_c <= 90):
        raise ValueError('--thermal-stop-c requires --edl-at-end and a test limit of 1 to 90 C')
    if edl_at_end and (not until_fault or not location):
        raise ValueError('--edl-at-end requires --watchdog-until-fault and --location')
    if edl_on_ui_loop and not edl_on_fault:
        raise ValueError('--edl-on-ui-loop requires --edl-on-fault')
    if edl_on_fault and (not until_fault or not location):
        raise ValueError('--edl-on-fault requires --watchdog-until-fault and --location')
    if until_fault:
        if not early or not watchdog or watchdog_acks is not None or seconds <= RETURN_BUDGET:
            raise ValueError('--watchdog-until-fault requires --early --watchdog, more than '
                             f'{RETURN_BUDGET} seconds and no --watchdog-acks')
        verify_return = True
    if early and (build != '24A446' or require_xnu_marker):
        raise ValueError('--early requires --build 24A446 and excludes --require-xnu-marker')
    if verify_unfed and (not early or watchdog or verify_return):
        raise ValueError('--verify-unfed-return requires --early and excludes --watchdog and --verify-watchdog-return')
    if verify_return and not watchdog:
        raise ValueError('--verify-watchdog-return requires --watchdog')
    if watchdog_acks is not None and (not verify_return or watchdog_acks < 1):
        raise ValueError('--watchdog-acks requires --verify-watchdog-return and a positive count')
    stop_after = None if until_fault else (watchdog_acks or 4)
    if build is not None:
        if build not in BUILDS or identity != CDC:
            raise ValueError('Select a supported NX769J CDC build')
        require_xnu_marker = True
    if identity == EDL:
        raise ValueError('The Qualcomm 9008 port belongs to EDL. Select the XNU debug function.')
    if watchdog and identity != CDC:
        raise ValueError('Watchdog requires an NX769J console (1209:316d)')
    if output.exists():
        raise FileExistsError(output)
    deadline = time.monotonic() + seconds
    report('Waiting for USB serial function %04x:%04x' % identity)
    open_error = None
    edl_absent_at = None
    # Reserve the return interval even if Windows enumerates CDC late.
    feed_until = deadline - RETURN_BUDGET if until_fault else deadline
    while time.monotonic() < feed_until:
        ports = usb_ports()
        matches = [p for p in ports if ((p.vid, p.pid) == identity or
                   (identity == CDC and build == '24A446' and dual_interface(p) == 0))
                   and (not location or usb_path(p) == location)
                   and (not watchdog or is_console(p))
                   and (not build or console_build(p) == build)
                   and (port_name is None or p.device.casefold() == port_name.casefold())]
        if len(matches) > 1:
            raise ValueError('Multiple ports match. Select the console interface with --port.')
        if matches:
            if verify_return or verify_unfed:
                cable = usb_path(matches[0])
                if not cable or any(usb_path(p) == cable and (p.vid, p.pid) == EDL for p in ports):
                    raise ValueError('Expected one identifiable CDC path without an existing EDL function')
                edl_absent_at = time.monotonic()
            port = matches[0].device
            # serialwin32 applies the initial DTR state before purging RX.
            # Keep the board's bulk IN queue gated until open() has finished.
            reader = serial.Serial(baudrate=115200, timeout=0.2, write_timeout=1)
            reader.port = port
            reader.dtr = False
            try:
                reader.open()
                reader.dtr = True
                opened_at = time.monotonic()
                break
            except serial.SerialException as error:
                reader.close()
                open_error = error
        time.sleep(0.1)
    else:
        if open_error is None:
            report('No matching USB serial function appeared.')
        else:
            report(f'Could not open the matching port: {open_error}')
        return 1

    count = 0
    tail = b''
    markers = [XNU_MARKERS[build]] if build else list(XNU_MARKERS.values())
    handoff = BOOT_LEASE if verify_unfed or until_fault else EARLY_MARKER
    handoff_tail = b''
    observer = ObserverText(report) if build == '24A446' else None
    stopped = verify_unfed
    request = None
    normal_return = False
    ui_failure = safety_stop = None
    temperature_sequence = 0
    temperature_deadline = opened_at + 35
    last_rx = None
    link_failed = False
    link_loss_at = go_at = None
    go_uncertain = False
    keep = max(map(len, markers)) - 1
    found_marker = False
    found_handoff = False
    panic = PanicDetector()
    wd = HostWatchdog(reader, report) if watchdog else None
    with reader, output.open('xb') as log:
        report(f'Opened {port}. Saving bytes to {output}')
        if verify_unfed:
            deadline = min(deadline, opened_at + 55)
            report('Keeping DTR high without sending FEED. Checking the first 45 s lease.')
        while time.monotonic() < deadline:
            try:
                if wd and not stopped and not safety_stop and (not wd.count or time.monotonic() + 1 < feed_until):
                    wd.tick()
                data = reader.read(min(max(reader.in_waiting, 1), 16384))
            except OSError as error:
                link_loss_at = time.monotonic()
                report(f'CDC observation ended: {error}. ' + observation_times(
                    last_ack=wd.last_ack if wd else None, link_loss=link_loss_at, go=go_at))
                if stopped:
                    report(f'{port} stopped responding. Checking for 9008.')
                    break
                if wd and (wd.write_uncertain or wd.pending):
                    report(f'Unconfirmed FEED attempt_monotonic={wd.last_feed_attempt:.6f} '
                           f'write_uncertain={int(wd.write_uncertain)}. Not retrying.')
                report(f'{port} read/write failed: {error}')
                link_failed = bool(wd)
                break
            if data:
                last_rx = time.monotonic()
                if max_bytes is not None and count + len(data) > max_bytes:
                    remaining = max_bytes - count
                    data = data[:remaining]
                    report(f'Capture byte limit {max_bytes} reached. Stopping observation.')
                if data:
                    log.write(data)
                    log.flush()
                if max_bytes is not None and count + len(data) >= max_bytes:
                    count += len(data)
                    safety_stop = 'capture-byte-limit'
                    break
                if not count:
                    report('Received first bytes.')
                count += len(data)
                if early and not found_handoff:
                    block = handoff_tail + data
                    found_handoff = handoff in block
                    handoff_tail = block[-(len(handoff) - 1):]
                    if found_handoff:
                        report('Received ' + handoff.decode('ascii').strip())
                console = observer.console(data) if observer else data
                if panic.observe(console):
                    report('XNU panic detected. Continuing raw capture.')
                if edl_on_ui_loop:
                    ui_failure = observer.progress.ui_loop
                if until_fault and not stopped and stop_after is None and (observer.failure or panic.context or ui_failure):
                    # The reply in this read may be for a FEED sent before
                    # the fault. Check a token issued after we noticed it.
                    stop_after = wd.count + int(bool(wd.pending)) + 1
                    cause = 'Kernel fault' if panic.context or observer.failure else 'UI restart loop'
                    report(cause + ' observed. Waiting for a new watchdog exchange.')
                if require_xnu_marker and not found_marker:
                    block = tail + console
                    found_marker = next((m for m in markers if m in block), None)
                    tail = block[-keep:]
                    if found_marker:
                        report('Received ' + found_marker.decode('ascii'))
            if edl_at_end and not stopped and not safety_stop:
                if observer.progress.supply_trip:
                    sid, levels = observer.progress.supply_trip
                    safety_stop = f'BCL SID{sid} level bits {levels:#x}'
                elif observer.progress.supply_low:
                    safety_stop = f'BCL SID7 sustained low reading {observer.progress.supply_low} mV'
                if safety_stop:
                    report('Power stop requested: ' + safety_stop)
            if thermal_stop_c is not None and not stopped and not safety_stop:
                progress = observer.progress
                if progress.temperature_sequence > temperature_sequence:
                    temperature_sequence = progress.temperature_sequence
                    temperature_deadline = time.monotonic() + 35
                    peak, sequence = progress.temperature_peak
                    if progress.temperature_incomplete:
                        safety_stop = 'incomplete temperature group'
                    elif peak >= thermal_stop_c * 10:
                        safety_stop = f'TSENS sample {sequence} reached {peak / 10:.1f} C'
                    else:
                        report(f'TSENS sample {temperature_sequence}, session peak {peak / 10:.1f} C.')
                elif time.monotonic() >= temperature_deadline:
                    safety_stop = 'no new TSENS sample for 35 s'
                if safety_stop:
                    report('Thermal stop requested: ' + safety_stop)
            if request and request.sent is None:
                # Drain the panic tail before PREPARE. Keep both directions on
                # this handle so reopening CDC cannot purge queued log bytes.
                now = time.monotonic()
                if now - wd.last_ack >= 7:
                    report('CDC-EDL handshake expired. Waiting for the watchdog.')
                    request = None
                # A running system can keep logging without a quiet gap.
                elif (safety_stop or request.next_query is not None or now - last_rx >= 0.6 or
                      ((ui_failure or normal_return) and now - wd.last_ack >= 2.0)):
                    try:
                        if request.poll(data):
                            go_at = request.sent
                            report('CDC-EDL GO sent. Waiting for fresh 9008. ' + observation_times(
                                last_ack=wd.last_ack, go=go_at))
                    except OSError as error:
                        go_at = request.go_attempt
                        report(f'CDC-EDL failed: {error}. Waiting for the watchdog. ' +
                               observation_times(last_ack=wd.last_ack, link_loss=link_loss_at, go=go_at))
                        # A short/failed GO can have reached the device. Do not
                        # retry writes or claim a watchdog-only reset afterward.
                        go_uncertain = go_at is not None
                        request = None
            if wd:
                try:
                    wd.observe(data)
                except TimeoutError as error:
                    link_loss_at = time.monotonic()
                    report(str(error) + ' ' + observation_times(last_ack=wd.last_ack,
                                                               link_loss=link_loss_at, go=go_at))
                    link_failed = True
                    break
                if verify_return and not stopped and wd.count and not wd.pending:
                    reached = stop_after is not None and wd.count >= stop_after
                    if not safety_stop and not reached and (not until_fault or time.monotonic() < feed_until):
                        continue
                    if until_fault and not safety_stop:
                        report('Fresh post-fault watchdog ACK verified.' if reached else
                               'Capture budget reached. Reserving time for 9008.')
                    # Never treat an unconfirmed fault or a pending FEED as a normal end.
                    # Use the live handle only, after both the lease and IRQ marker.
                    normal_return = (edl_at_end and stop_after is None and bool(found_marker) and
                                     time.monotonic() - wd.last_ack < HostWatchdog.INTERVAL + 1)
                    if found_handoff and ((reached and edl_on_fault) or normal_return):
                        request = EdlHandshake(reader)
                    stopped = True
                    deadline = min(deadline, wd.last_ack + RETURN_BUDGET)
                    report(f'Stopped FEED after {wd.count} ACKs. Keeping DTR high until disconnect.')
    report(f'Captured {count} bytes from one attachment.')
    # Observer checkpoints may precede the detailed panic by several packets.
    # Keep the boot diagnosis even if the link or the subsequent reset fails.
    failure = panic.reason() or (observer and observer.failure) or ui_failure
    if failure:
        report('Boot failed: ' + failure)
    # Observe recovery once, even when capture or the last exchange failed.
    # Windows can enumerate 9008 after the capture deadline. This read-only
    # window never extends feeding or retries a failed write.
    return_verified = False
    if verify_unfed or verify_return:
        observation_deadline = time.monotonic() + EDL_OBSERVATION_WINDOW
        timing_known = (not link_failed and not go_uncertain and
                        (not wd or (not wd.pending and not wd.write_uncertain)))
        return_verified = watchdog_return(
            cable, opened_at if verify_unfed else wd.last_ack, observation_deadline,
            unfed=verify_unfed, requested=go_at, link_loss=link_loss_at,
            timing_known=timing_known, absent_at=edl_absent_at, reboot_output=reboot_output)
    if verify_unfed and (not found_handoff or not return_verified):
        report('Unfed boot lease was not verified.')
        return 1
    if verify_return and (not stopped or not return_verified):
        report('Watchdog return was not verified.')
        return 1
    if failure or link_failed or safety_stop:
        return 1
    if wd and (not wd.count or wd.pending):
        report('Incomplete watchdog exchange.')
        return 1
    if require_xnu_marker and not (found_handoff if early else found_marker):
        report('Missing DarwinBoot handoff marker.' if early else 'Missing XNU bootstrap marker.')
        return 1
    return 0 if count else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--usb-id', metavar='VID:PID', help='capture from this USB serial function in hexadecimal')
    parser.add_argument('--reboot-out', type=Path,
                        help='save up to 12 s from a fresh same-path 24A446 CDC without FEED or GO')
    parser.add_argument('--port', help='also match this port name on composite devices')
    parser.add_argument('--out', type=Path, help='new raw log file')
    parser.add_argument('--max-bytes', type=int, help='stop after retaining this many console bytes')
    parser.add_argument('--seconds', type=int,
                        help='total time including enumeration (145 until fault, 120 with 24A446 watchdog, '
                             'otherwise 90)')
    parser.add_argument('--watchdog', action='store_true',
                        help='feed a watchdog build until capture ends; stopping feeds requests EDL after 15 s')
    parser.add_argument('--early', action='store_true',
                        help='require the 24A446 DarwinBoot handoff marker instead of the XNU IRQ marker')
    parser.add_argument('--location', help='match the physical USB path, e.g. 1-2.2')
    parser.add_argument('--verify-watchdog-return', action='store_true',
                        help='stop feeding and verify automatic 9008 on the same USB path')
    parser.add_argument('--watchdog-acks', type=int, metavar='N',
                        help='with --verify-watchdog-return, stop after N acknowledged feeds (default 4)')
    parser.add_argument('--watchdog-until-fault', action='store_true',
                        help='with --build 24A446 --early --watchdog, stop after a fresh post-fault ACK '
                             'or when 25 s remain, then verify 9008 on the same USB path')
    parser.add_argument('--edl-on-fault', action='store_true',
                        help='after a fresh post-fault ACK and quiet capture, request CDC-EDL on the open port. '
                             'Requires --watchdog-until-fault and --location. Retains timeout recovery.')
    parser.add_argument('--edl-at-end', action='store_true',
                        help='after XNU IRQs, use CDC-EDL on a BCL trip, sustained low SID7 or normal expiry. '
                             'Requires --watchdog-until-fault and --location. Keep the lease as fallback.')
    parser.add_argument('--thermal-stop-c', type=int, metavar='C',
                        help='with --edl-at-end, stop on a TSENS group at C (1..90), invalid data or 35 s without samples')
    parser.add_argument('--edl-on-ui-loop', action='store_true',
                        help='with --edl-on-fault, also stop on three matching nonzero exits of distinct '
                             'SpringBoard or backboardd PIDs. A single exit never triggers this policy.')
    parser.add_argument('--verify-unfed-return', action='store_true',
                        help='with --early, send no FEED and check the first 45 s lease on the same USB path')
    parser.add_argument('--require-xnu-marker', action='store_true',
                        help='require the NX769J XNU bootstrap marker for a successful capture')
    parser.add_argument('--build', choices=BUILDS,
                        help='require both the USB serial and XNU bootstrap marker for this build')
    args = parser.parse_args()
    if args.usb_id is None:
        if (args.out or args.port or args.require_xnu_marker or args.watchdog or args.build
                or args.location or args.early or args.verify_watchdog_return or args.verify_unfed_return
                or args.watchdog_acks is not None or args.watchdog_until_fault or args.edl_on_fault
                or args.edl_on_ui_loop or args.edl_at_end or args.thermal_stop_c is not None or args.reboot_out
                or args.max_bytes is not None):
            parser.error('capture options require --usb-id')
        for p in usb_ports():
            role = ' (EDL)' if (p.vid, p.pid) == EDL else ''
            print(f'{p.device} {p.vid:04x}:{p.pid:04x} {p.description}{role}')
        return 0
    if args.seconds is None:
        # This handset takes about 35 seconds to enumerate. XNU waits another
        # 60 seconds for root media before the first useful failure message.
        args.seconds = 120 if args.build == '24A446' and args.watchdog else 90
        if args.watchdog_until_fault:
            args.seconds += RETURN_BUDGET
    if not re.fullmatch(r'[0-9a-fA-F]{4}:[0-9a-fA-F]{4}', args.usb_id) or not args.out or args.seconds <= 0:
        parser.error('capture requires a four-digit VID:PID, --out and a positive --seconds')
    try:
        return capture(tuple(int(v, 16) for v in args.usb_id.split(':')), args.port, args.out,
                       args.seconds, args.require_xnu_marker, args.watchdog, args.build,
                       early=args.early, verify_return=args.verify_watchdog_return, location=args.location,
                       verify_unfed=args.verify_unfed_return, watchdog_acks=args.watchdog_acks,
                       until_fault=args.watchdog_until_fault, edl_on_fault=args.edl_on_fault,
                       edl_on_ui_loop=args.edl_on_ui_loop, edl_at_end=args.edl_at_end,
                       thermal_stop_c=args.thermal_stop_c, reboot_output=args.reboot_out,
                       max_bytes=args.max_bytes)
    except (ValueError, OSError) as error:
        parser.exit(2, f'{error}\n')


if __name__ == '__main__':
    sys.exit(main())
