#!/usr/bin/env python3
"""Run the GopV2 menu fixture for reviewed Frame derivatives of runtime429."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import sys

GOP = Path(__file__).resolve().parents[2] / "UniXNU-NX769J-GopV2"
# Boot digest to display archive digest. The generic catalog only lists
# the original GopV2 archives, which predate the board recovery changes.
DISPLAYS = {
    "9f858c2126e961572e81407b9deab6970e59c2e9dad9ec7d4f510591aa957c83":
        "e3c0c838198c1ad516408b70934c47dbbcc4ba5d7b599bde2158be38e7335081",
    "851838aa0b82fc767186c994a565c5cdda502adacb73b1250345836165af0c90":
        "9083324e836114987a1cb3441bb1f7434605ae62fb84a4e1d178d1535ef67c51",
    "4061cb6d9bc5cf9a97c8bf39d1f21b19f9a152e1a0c3a318b882a288ad0dc707":
        "e4f0f4214f7de49a48dc2fe586bc1b9aaf998089265748f4e56352a56a555253",
}


def main():
    cli = argparse.ArgumentParser(add_help=False)
    cli.add_argument("--boot", required=True, type=Path)
    cli.add_argument("--report", required=True, type=Path)
    args, _ = cli.parse_known_args()
    sys.path[:0] = [str(GOP / "scripts"), str(GOP / "tools")]
    import nx769j_prelink_revival as lineage
    spec = lineage.RELEASES["runtime429"]
    report = json.loads(args.report.read_bytes())
    digest = hashlib.sha256(args.boot.read_bytes()).hexdigest()
    display = report["native_link"]["archives"]["libNativeLegacyDisplay.late.a"]
    plugin = report["graphics"]["pair"]["plugin_sha256"]
    if (report["output_sha256"] != digest or DISPLAYS.get(digest) != display
            or plugin != spec["plugin"]):
        raise ValueError("Unregistered Frame image, display or compositor")
    # Extend only this test process. The fixture still validates the extracted
    # files, payload, trust cache, consumers and boot arguments.
    if lineage.BY_PAYLOAD.setdefault((display, plugin), "runtime429") != "runtime429":
        raise ValueError("Conflicting display owner")
    runpy.run_path(str(GOP / "scripts/test_nx769j_power_menu.py"), run_name="__main__")


if __name__ == "__main__":
    main()
