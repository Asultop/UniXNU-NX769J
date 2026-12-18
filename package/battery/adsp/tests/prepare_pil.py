#!/usr/bin/env python3
"""Prepare a JSON-only NX769J HyperOS4 PIL inventory. Never build or dispatch an FD."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
from uuid import UUID
import xml.etree.ElementTree as ET

import check_pil as pil
from nx769j_adsp import inspect, require

STOCK = "862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804"
MODEM = "a3f18b690502a04df075116c495524714e40ea2dd3dbf74b725020d5783c149a"
R24 = "2b292c520b07782a6d2b9737b02732cc7488193335af1dfbe7b2c064d1143459"
R25 = "80d2860f5d613a7e1cf5d9faa9710a756250088838c909985601c230d07e3717"
PARTITION = "6f56ee80add51afb5aa36f6fb9a8c5059be33b22500c3d96c76d262002b421cb"
APRIORI = UUID("fc510ee7-ffdc-11d4-bd41-0080c73c8881").bytes_le.hex()
ADDITIONS = """SmemDxe DALSys HWIODxeDriver ChipInfo PlatformInfoDxeDriver ULogDxe
IPCCDxe CmdDbDxe PwrUtilsDxe NpaDxe RpmhDxe VcsDxe ClockDxe ICBDxe ShmBridgeDxeLA
ScmDxeCompat DALTLMM I2C PartitionDxe UFSDxe TzDxeLA DDRInfoDxe PILProxyDxe
PILDxe RscDxe uefipil.cfg""".split()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, digest):
    data = path.read_bytes()
    require(sha(data) == digest, f"Unexpected {path}")
    return data


def slots(xml, entries):
    result = {}
    for name, start in (("modem_a", 4614), ("modem_b", 355418)):
        records = xml.findall(f"program[@label='{name}']")
        expected = dict(physical_partition_number="4", SECTOR_SIZE_IN_BYTES="4096",
                        start_sector=str(start), num_partition_sectors="89600",
                        filename="modem.img", file_sector_offset="0", sparse="false")
        require(len(records) == 1 and expected.items() <= records[0].attrib.items(),
                f"Wrong LUN 4 mapping for {name}")
        matches = [e for e in entries if e[56:] == name.encode("utf-16le").ljust(72, b"\0")]
        require(len(matches) == 1 and struct.unpack_from("<QQ", matches[0], 32) ==
                (start, start + 89599), f"Wrong GPT extent for {name}")
        entry = matches[0]
        result[name] = dict(first_lba=start, blocks=89600, type=str(UUID(bytes_le=entry[:16])),
                            guid=str(UUID(bytes_le=entry[16:32])))
    return result


def package(path):
    primary = pinned(path / "gpt_main4.bin",
                     "853d52316283b0bee35792c5e2a3a4830e323a6e25b7465f4887c745aa5d0fe9")
    backup = pinned(path / "gpt_backup4.bin",
                    "72a0223cb010c10cd6bbdf090128cb05ca89a4cf9f0f023d04b4ef5439d91b5d")
    require(primary[8192:] == backup[:-4096], "LUN 4 GPT entries differ")
    entries = [primary[i:i + 128] for i in range(8192, len(primary), 128)]
    mapping = slots(ET.parse(path / "rawprogram4.xml"), entries)
    modem = inspect(path / "modem.img")
    require(modem["modem_sha256"] == MODEM, "Unexpected HyperOS4 modem.img")
    return dict(lun4=mapping, block_bytes=4096, uefi_slot=None, **modem)


def android_capture(directory, stock, firmware):
    from pyfatfs.PyFatFS import PyFatFS

    def lines(name):
        return [s.strip() for s in (directory / name).read_text().splitlines() if s.strip()]

    identity = lines("id.txt")
    require([s for s in identity if s.startswith("_")] == ["_a"] and identity[-1:] == ["_a"], "Expected Android slot A")
    prefix = "/vendor/firmware_mnt/image/"
    expected = {"/dev/block/by-name/modem_a": MODEM, "/dev/block/by-name/uefi_a": STOCK,
                "/dev/block/by-name/xbl_config_a": pil.STOCK[STOCK][1]}
    for stem in ("adsp", "adsp_dtb"):
        expected[prefix + stem + ".mdt"] = firmware[stem]["mdt_sha256"]
    for path, digest in expected.items():
        require([s.split() for s in identity if s.endswith(path)] == [[digest, path]],
                f"Android capture mismatch for {path}")
    state = lines("state.txt")
    slot = firmware["lun4"]["modem_a"]
    extents = [str(slot[key] * 8) for key in ("first_lba", "blocks")]
    matches = [i for i, s in enumerate(state)
               if s.startswith("/dev/block/sde6 /vendor/firmware_mnt vfat ro,")]
    require(len(matches) == 1 and state[matches[0] - 2:matches[0]] == extents,
            "Expected the read-only Android modem_a extent in 512-byte sectors")
    with PyFatFS(str(stock / "modem.img"), read_only=True) as fs:
        files = {name.lower() for name in fs.listdir("/image")
                 if re.fullmatch(r"adsp(_dtb)?\.(b\d\d|mdt)", name, re.I)}
        count = len(files)
        for line in lines("adsp-images.txt"):
            digest, path = line.split()
            name = path.removeprefix(prefix)
            require(path.startswith(prefix) and name in files and
                    sha(fs.readbytes("/image/" + name)) == digest, f"Android mismatch for {path}")
            files.remove(name)
        require(not files and count == 60, "Incomplete Android split hashes")
    return dict(slot="a", read_only_mount="/dev/block/sde6", matched_files=count)


def apriori(rows):
    """Resolve only files in the containing FV. Stock repeats a list across two FVs."""
    for row in rows:
        if row["guid"] == APRIORI:
            data = row["payload"]
            require(data and len(data) % 16 == 0, "Invalid DXE APRIORI size")
            ids = [data[i:i + 16].hex() for i in range(0, len(data), 16)]
            require(len(set(ids)) == len(ids), "Duplicate DXE APRIORI GUID")
            names = {item["guid"]: item["name"] for item in rows}
            yield dict(sha256=sha(data), entries=len(ids),
                       local=[names[key] for key in ids if key in names],
                       absent_here=sum(key not in names for key in ids))
        yield from apriori(row["nested"])


def inventory(blob, limit=None):
    tree = pil.ffs["collect"](blob)
    names = {}
    for row in pil.ffs["flatten"](tree):
        name = row["name"]
        if name and (limit is None or name in limit):
            require(name not in names, f"Duplicate {name}")
            names[name] = row
    return names, list(apriori(tree))


def audit(base, candidate, stock, *, partition_sha256=PARTITION):
    original, order = inventory(base)
    current, after = inventory(candidate)
    require(len(order) == 1 and order[0]["entries"] == 13 and order == after and
            not order[0]["absent_here"], "Changed or unresolved R24 APRIORI")
    require(set(current) == set(original).union(ADDITIONS) and
            not set(original).intersection(ADDITIONS), "Unexpected module set")
    for name, row in original.items():
        require(current[name] == row, f"Changed R24 record {name}")
    for name in ADDITIONS:
        row = current[name]
        if name == "PartitionDxe":
            require(sha(row["payload"]) == partition_sha256 and not row["depex"] and
                    row["guid"] == stock[name]["guid"], "Wrong offline PartitionDxe")
        else:
            for field in ("type", "payload", "depex"):
                require(row[field] == stock[name][field], f"Changed {name} {field}")
    pil.check_pil(current)
    errors = list(pil.differences(stock, current))
    require(not errors, str(errors))
    return dict(sha256=sha(candidate), base_sha256=sha(base), apriori=after[0],
                base_discrepancies=list(pil.differences(stock, original)),
                candidate_discrepancies=errors, original_records=len(original),
                additions=len(ADDITIONS))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--fd", type=Path)
    parser.add_argument("--android", type=Path, help="saved R25 Android evidence directory")
    args = parser.parse_args()
    if bool(args.base) != bool(args.fd):
        parser.error("provide both --base and --fd for local R24/R25 comparison")
    stock, order = inventory(pinned(args.stock / "uefi.img", STOCK),
                             set(ADDITIONS).union(pil.FILESYSTEM))
    pil.check_pil(stock)
    pil.check_proxy(pinned(args.stock / "xbl_config.img", pil.STOCK[STOCK][1]))
    plan = {name: dict(payload_sha256=sha(stock[name]["payload"]),
                       depex_hex=stock[name]["depex"].hex())
            for name in ADDITIONS if name != "PartitionDxe"}
    report = dict(scope="Offline inventory only", profile="ios-27.0.1-24A446",
                  uefi_sha256=STOCK, xbl_sha256=pil.STOCK[STOCK][1],
                  firmware=package(args.stock), stock_apriori=order,
                  stock_inputs=plan, isolated_partition_sha256=PARTITION)
    if args.fd:
        report["comparison"] = audit(pinned(args.base, R24), pinned(args.fd, R25), stock)
    if args.android:
        report["android_capture"] = android_capture(args.android, args.stock, report["firmware"])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
