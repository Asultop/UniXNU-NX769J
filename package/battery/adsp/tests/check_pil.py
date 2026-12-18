#!/usr/bin/env python3
"""Compare a candidate FD with the NX769J stock FULL_ADSP loader, offline.

Usage: python -B package/battery/adsp/tests/check_pil.py STOCK_DIR [--fd FILE]
STOCK_DIR contains uefi.img and xbl_config.img from one firmware release.
The inventory cannot prove DXE dispatch, modem slot selection or PAS success.
"""
import argparse
import configparser
import hashlib
from pathlib import Path
import runpy
import struct
import sys
from uuid import UUID

SCRIPTS = Path(__file__).resolve().parents[4] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import fdt
from nx769j_adsp import REGIONS, require

ffs = runpy.run_path(str(SCRIPTS / "extract-uefi-drivers.py"))
STOCK = {
    "a22f44633ce6e861e650fdc745fead1b2e50120c12e889d506d022f6ce84bd53":
        ("Official", "a86d639cf83a08c69f9723838faac279b2d91a3f1285b0b42f0ffe5e69184e24"),
    "862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804":
        ("HyperOS4", "777270a7d6f4bb3f22abf139ba6e8ddbb2629e76f7a227bf4ed7cdf7a150a9a4"),
}
PIL = UUID("1f4f1da3-4d8d-4894-ba2a-13d3207f9739")
PROXY = UUID("36fe27e1-33e9-45ad-98da-c88438ca8816")
# This is the board's full APRIORI.inc path, not a minimal DEPEX closure.
VENDOR = ("DALSys", "CmdDbDxe", "PwrUtilsDxe", "NpaDxe", "RpmhDxe", "VcsDxe",
          "ClockDxe", "ICBDxe", "ShmBridgeDxeLA", "ScmDxeCompat", "UFSDxe",
          "TzDxeLA", "PILProxyDxe", "PILDxe", "uefipil.cfg")
FILESYSTEM = ("DiskIoDxe", "PartitionDxe", "Fat")


def inventory(blob):
    rows = {}
    for row in ffs["flatten"](ffs["collect"](blob)):
        name = row["name"]
        if name in VENDOR + FILESYSTEM:
            require(name not in rows, f"Duplicate {name}")
            rows[name] = row
    return rows


def check_pil(rows):
    for name in VENDOR + FILESYSTEM:
        require(name in rows and rows[name]["payload"], f"Missing stock {name}")
    require(PIL.bytes_le in rows["PILDxe"]["payload"], "Missing PIL protocol GUID")
    require(PROXY.bytes_le in rows["PILProxyDxe"]["payload"], "Missing ADSP proxy GUID")
    cfg = configparser.ConfigParser(allow_no_value=True, interpolation=None)
    cfg.read_string(rows["uefipil.cfg"]["payload"].decode("ascii"))
    for section, region, pas in (("FULL_ADSP_DTB", "adsp_dtb", 36), ("FULL_ADSP", "adsp", 1)):
        entry = cfg[section]
        require(section in cfg["RETAIL"] and entry["Type"] == "elf_split" and
                entry["ImagePath"] == "\\image\\" + region and entry.getint("SubsysID") == pas and
                (int(entry["ResvMemoryStart"], 0), int(entry["ResvMemorySize"], 0)) == REGIONS[region][1:],
                f"Wrong {section} split image or reservation")
    require(cfg["FULL_ADSP"]["PreImage"] == '"FULL_ADSP_DTB"' and
            UUID(cfg["FULL_ADSP"]["ProxyGuid"].strip('"').replace(" ", "-")) == PROXY and
            "ProxyGuid" not in cfg["FULL_ADSP_DTB"], "Wrong PIL preimage or proxy")


def check_proxy(xbl):
    tree = xbl[0x1353c:]
    require(tree[:4] == struct.pack(">I", fdt.DTB_MAGIC), "Missing stock XBL FDT")
    node = dict(fdt.walk(tree))["/soc/pil/pil_proxy_vote/pil_proxy_vote_1"]
    require(node["client_name"] == b"PIL_ADSP\0" and node["subsys_id"] == struct.pack(">I", 1) and
            node["rail_names"] == b"/vcs/vdd_lpi_mx\0/vcs/vdd_lpi_cx\0" and
            node["rail_voltage_levels"] == struct.pack(">II", 0x100, 0x100) and
            node["icb_name"] == b"/icb/arbiter\0" and
            node["icb_arb_master_slave"] == struct.pack(">II", 25, 0) and
            node["icb_arb_request_type"] == struct.pack(">I", 4) and
            node["icb_arb_request_data"] == struct.pack(">QQ", 100000000, 100000000) and
            node["flag"] == struct.pack(">II", 3, 3), "Unexpected ADSP VCS or ICB proxy")


def differences(stock, candidate):
    for name in VENDOR + FILESYSTEM:
        row = candidate.get(name)
        if not row or not row["payload"]:
            yield f"missing {name}"
        elif row["type"] != stock[name]["type"]:
            yield f"wrong FFS type {name}"
        elif name in VENDOR:
            # The extractor generates new module GUIDs for the INF wrappers.
            # RAW.inc keeps the stock configuration GUID.
            if name == "uefipil.cfg" and row["guid"] != stock[name]["guid"]:
                yield "wrong uefipil.cfg GUID"
            for field in ("payload", "depex"):
                if row[field] != stock[name][field]:
                    yield f"changed {name} {field}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock_dir", type=Path)
    parser.add_argument("--fd", type=Path)
    args = parser.parse_args()
    uefi = (args.stock_dir / "uefi.img").read_bytes()
    xbl = (args.stock_dir / "xbl_config.img").read_bytes()
    digest = hashlib.sha256(uefi).hexdigest()
    require(digest in STOCK, f"Unknown stock uefi.img {digest}")
    release, xbl_hash = STOCK[digest]
    require(hashlib.sha256(xbl).hexdigest() == xbl_hash, f"Expected {release} xbl_config.img")
    stock = inventory(uefi)
    check_pil(stock)
    check_proxy(xbl)
    print(f"{release} FULL_ADSP_DTB (36) -> FULL_ADSP (1), VCS MX/CX 0x100, ICB 25 -> 0")
    for name in ("PILDxe", "PILProxyDxe", "ICBDxe", "uefipil.cfg"):
        row = stock[name]
        print(name, UUID(bytes_le=bytes.fromhex(row["guid"])),
              hashlib.sha256(row["payload"]).hexdigest(), "DEPEX", row["depex"].hex() or "-")
    print("Static inventory only. Active modem slot, DXE dispatch and PAS handoff remain unverified.")
    if args.fd:
        blob = args.fd.read_bytes()
        errors = list(differences(stock, inventory(blob)))
        print(args.fd, hashlib.sha256(blob).hexdigest(), f"{len(errors)} discrepancies")
        for error in errors:
            print(error)
        return int(bool(errors))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, OSError, configparser.Error, struct.error) as exc:
        sys.exit(f"check_pil: {exc}")
