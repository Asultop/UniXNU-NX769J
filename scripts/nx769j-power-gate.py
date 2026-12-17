#!/usr/bin/env python3
"""Run every power-side check that does not need the handset.

The scripts below decide whether a capture means anything: the report ranks the
gauge and checks the sweep coverage, the scanner ranks what the sweep found, the
decoder owns the register rule, the boot driver owns the console order and the
milestone checker turns one capture into a verdict per porting step.
running them together is the gate before a hardware round, because a capture read
through a broken checker produces a confident wrong answer.

Usage: nx769j-power-gate.py
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKS = [
    ('dpu qualify', ['test_nx769j_dpu_qualify.py']),
    ('capture report', ['nx769j-capture-report.py', '--selftest']),
    ('gpu registers', ['nx769j-gpu-regs.py', '--selftest']),
    ('bus scan', ['nx769j-spmi-scan.py', '--selftest']),
    ('decoder', ['nx769j-batt-decode.py', '--selftest']),
    ('rule agreement', ['nx769j-batt-rule-agree.py']),
    ('boot capture', ['nx769j-boot-capture.py', '--selftest']),
    ('milestones', ['nx769j-milestone.py', '--selftest']),
    ('iogpu abi', ['nx769j-iogpu-abi.py', '--selftest']),
    ('adrenometal abi', ['nx769j-adrenometal-abi.py', '--selftest']),
    ('cpint bits', ['nx769j-cpint-bits.py', '--selftest']),
    ('cp protect', ['nx769j-cp-protect.py', '--selftest']),
    ('keys baseline', ['nx769j-keys-baseline.py', '--selftest']),
    ('keys pins', ['nx769j-keys-pins.py', '--selftest']),
    ('image markers', ['nx769j-image-markers.py', '--selftest']),
    ('console read', ['nx769j-console-read.py', '--selftest']),
    ('console send', ['nx769j-console-send.py', '--selftest']),
    ('shot probe', ['nx769j-shot-probe.py', '--selftest']),
    ('status table', ['nx769j-status.py', '--selftest']),
    ('plugin audit', ['nx769j-metal-plugin-audit.py', '--selftest']),
    ('bundle plan', ['nx769j-metal-bundle-plan.py', '--selftest']),
    ('metal contract', ['nx769j-metal-contract.py', '--selftest']),
    ('aperture scope', ['nx769j-aperture-scope.py', '--selftest']),
    ('cp start', ['nx769j-cp-start.py', '--selftest']),
    ('cp crossing', ['nx769j-cp-crossing.py', '--selftest']),
    ('boot runbook', ['nx769j-boot-runbook.py', '--selftest']),
    ('after boot', ['nx769j-after-boot.py', '--selftest']),
    ('cp fault', ['nx769j-cp-fault.py', '--selftest']),
    ('buffer mapping', ['nx769j-buffer-mapping.py', '--selftest']),
    ('metalfront plan', ['nx769j-metalfront-plan.py', '--selftest']),
    ('cpinit words', ['nx769j-cpinit-words.py', '--selftest']),
    ('aperture', ['nx769j-aperture.py', '--selftest']),
    ('gate mutations', ['nx769j-gate-mutations.py']),
    ('doc claims', ['nx769j-doc-claims.py', '--selftest']),
    ('amfi latch', ['patch-amfi-no-pmgr.py', 'out/cdc-shot-host/trace.macho', 'out/cdc-shot-host/trace.amfi-check.macho']),
    ('evidence ledger', ['nx769j-evidence-ledger.py']),
    ('objective evidence', ['nx769j-objective-evidence.py', '--selftest']),
    ('pmic diff', ['nx769j-pmic-diff.py', '--selftest']),
    ('battery keys', ['nx769j-battery-keys.py', '--selftest']),
    ('battery ui', ['test_nx769j_battery_ui.py']),
    ('battery model', ['test_nx769j_battery.py']),
    ('hid events', ['nx769j-hid-events.py', '--selftest']),
    ('gpu constants', ['nx769j-gpu-const.py']),
    ('iogpu measure', ['nx769j-iogpu-measure.py', '--selftest']),
    ('rehearse', ['nx769j-rehearse.py', '--selftest']),
    ('capture', ['nx769j-capture.py', '--selftest']),
    ('log contract', ['nx769j-log-contract.py', '--selftest']),
    ('ubwc values', ['nx769j-ubwc-check.py']),
    ('register map', ['nx769j-reg-map-check.py']),
    ('key facts', ['nx769j-keys-agree.py']),
]


def main():
    failed = []
    for name, args in CHECKS:
        done = subprocess.run([sys.executable, str(HERE / args[0])] + args[1:],
                              capture_output=True, text=True)
        first = (done.stdout.strip().splitlines() or [''])[0]
        print('%-16s %s' % (name, first if done.returncode == 0 else 'FAILED (exit %d)' % done.returncode))
        if done.returncode:
            failed.append((name, done.stdout + done.stderr))
    for name, output in failed:
        print('\n-- %s --\n%s' % (name, output.strip()))
    print('gate: %d checks, %d failed' % (len(CHECKS), len(failed)))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
