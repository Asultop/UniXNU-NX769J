"""Qualify the NX769J Wi-Fi, Bluetooth, USB and modem port inputs.

This is a host-side gate. It validates stock device-tree bindings and pinned
firmware inventories, compares the cihong/NX789J references, and records what
is still missing before an active network driver is enabled. It never opens a
controller, writes firmware, or changes a device.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterator
import hashlib
import json
from os import stat_result
from pathlib import Path, PureWindowsPath
import stat

if __package__:
    from . import nx769j_bluetooth as bluetooth
    from . import nx769j_connectivity as connectivity
    from . import nx769j_wifi as wifi
else:
    import nx769j_bluetooth as bluetooth
    import nx769j_connectivity as connectivity
    import nx769j_wifi as wifi

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    "wifi": {
        "chip": "WCN7850",
        "pci_id": "17cb:1107",
        "rc": 0,
        "wlan_en_gpio": 16,
        "bt_en_gpio": 17,
        "sw_ctrl_gpio": 18,
        "wlan_sw_ctrl_gpio": 19,
        "perst_gpio": 94,
        "clkreq_gpio": 95,
        "wake_gpio": 96,
        "cmd_db_base": 0x81C60000,
    },
    "usb": {
        "dwc3_base": 0x0A600000,
        "hs_phy_base": 0x88E3000,
        "ss_phy_base": 0x88E8000,
        "sid": 0x40,
    },
    "modem": {
        "mss_base": 0x4080000,
        "ipa_base": 0x3E00000,
        "ipa_hw_version": 0x18,
    },
}
IMPLEMENTATION = {
    "wifi": {
        "reference": "caihong PadWifiRuntime/PadWifiPower/PadWifiPcie/PadWifiDma",
        "stages": ["shared-rail-votes", "pcie0-link", "smmu-dma-window", "mhi-firmware", "ath12k", "apple80211"],
        "blocked_by": ["locked Linux/FreeBSD/wpa_supplicant inputs", "MSI/DMA owner", "target compile"],
    },
    "bluetooth": {
        "reference": "caihong PadBluetooth + UniXNU QcaBluetooth",
        "stages": ["wcn-power", "qup2-uart14", "firmware", "hci", "discovery"],
        "blocked_by": ["QcaBluetooth source", "UART14 DMA owner", "SPI 461 owner", "WCN shared-rail power backend"],
    },
    "usb": {
        "reference": "UniXNU QcomDwc3 + NX789J USB CDC host checks",
        "stages": ["dwc3-clock-reset", "hs-ss-phy", "role", "enumeration", "data-transfer"],
        "blocked_by": ["XNU target compile record", "DWC3 ownership", "device enumeration and transfer"],
    },
    "baseband": {
        "reference": "NX789J HakiosBaseband/redwood_qmi/hakios_nx789j_modem/hakios_ipa_v55",
        "stages": ["mpss-pas", "modem-dtb", "smp2p-glink-qrtr", "rmtfs", "ipa-v5", "qmi", "commcenter"],
        "blocked_by": ["MPSS power and PAS owner", "RMTFS", "IPA v5 DMA and clocks", "CommCenter bridge"],
        "nonportable": ["SM8750 PAS identifiers", "Mav25 ABI", "IPA v5.5 policy"],
    },
}

SOURCE_PINS = {
    "ath12k": {
        "path": "drivers/Ath12kWifi",
        "commit": "61c3fac122ccfdc54c4adc70eae93c545918928c",
        "tree_sha256": "f9f6be47acd540eff209fb86b3e5bbe78e7369329adca20857d13e25def810b1",
    },
    "qca_bluetooth": {
        "path": "drivers/QcaBluetooth",
        "commit": "a47409377c4f150fa8a92e5c6199a1c9bb376e2b",
        # Board Git tree 753c80ac3facdc8273fad8f9f31ebaf131bbe06f, 46 files.
        "tree_sha256": "eabd96ee22b53e5c3ed2cc08aa99cbc0a5cd020806076f45e47083ce9df50ae9",
    },
    "qcom_dwc3": {
        "path": "drivers/QcomDwc3",
        "commit": "d4e96f322ed9cbf32845d08db6da24e09bb77ca8",
        "tree_sha256": "3bf9b7b31d76a10a3cb6819d07090d5e59e02fe9321f8b8f5e68a17adf50bb61",
    },
}

REFERENCE = {
    "caihong": (
        "3rds/UniXNU-caihong-breezeczz/package/PadWifiRuntime.cpp",
        "3rds/UniXNU-caihong-breezeczz/package/PadWifiPower.inc",
        "3rds/UniXNU-caihong-breezeczz/package/PadBluetooth.cpp",
    ),
    "nx789j": (
        "3rds/nx789j-hakios-ios26/patches/xnu-12377/added/bsd/dev/hakios_nx789j_modem.c",
        "3rds/nx789j-hakios-ios26/docs/baseband_upstream_notes.md",
    ),
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_reference() -> dict:
    result = {}
    for name, relative in REFERENCE.items():
        rows = []
        for item in relative:
            path = ROOT / item
            rows.append({
                "path": item,
                "present": path.is_file(),
                "bytes": path.stat().st_size if path.is_file() else 0,
                "sha256": sha256(path) if path.is_file() else None,
            })
        result[name] = rows
    return result


def check_dtbs(paths: list[Path]) -> list[dict]:
    reports = []
    for path in paths:
        blob = path.read_bytes()
        nodes = connectivity.tree(blob)
        row = {"path": str(path), "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(), "checks": {}}
        for label, check in (("wifi", wifi.check_radio), ("usb", connectivity.check_usb), ("modem", connectivity.check_modem)):
            try:
                check(nodes)
            except Exception as exc:  # preserve the exact host failure in the report
                row["checks"][label] = {"ok": False, "error": str(exc)}
            else:
                row["checks"][label] = {"ok": True}
        reports.append(row)
    return reports


def check_bluetooth(paths: list[Path]) -> list[dict]:
    reports = []
    for path in paths:
        row = {"path": str(path), "bytes": path.stat().st_size, "sha256": sha256(path)}
        try:
            detail, _ = bluetooth.inspect_image(path)
        except Exception as exc:
            row.update(ok=False, error=str(exc))
        else:
            row.update(ok=True, family=detail["family"], requests=len(detail["requests"]),
                       hardware_verified=detail["hardware_verified"])
        reports.append(row)
    return reports


_GENERATED_DIRS = {"out", "build", "__pycache__", ".cache", ".pytest_cache", ".mypy_cache", ".ruff_cache"}


def _linked(info: stat_result) -> bool:
    # Windows junctions can report a directory even with follow_symlinks=False.
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _source_files(path: Path) -> Iterator[Path]:
    for item in path.iterdir():
        if item.name == ".git":
            continue
        info = item.lstat()
        if _linked(info):
            continue
        if stat.S_ISDIR(info.st_mode):
            if item.name not in _GENERATED_DIRS and not (path.name == "Ath12kWifi" and item.name == "deps"):
                yield from _source_files(item)
        elif stat.S_ISREG(info.st_mode) and item.suffix not in {".pyc", ".pyo"}:
            yield item


def _source_tree(path: Path) -> tuple[int, int, str] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if _linked(info) or not stat.S_ISDIR(info.st_mode):
        return None
    # Match build-nx769j-wifi.py on every host. Keep the original case and
    # bytes in the digest, using the spelling to break case-insensitive ties.
    names = [p.relative_to(path).as_posix() for p in _source_files(path)]
    names.sort(key=lambda name: (PureWindowsPath(name), name))
    digest = hashlib.sha256()
    size = 0
    for name in names:
        relative = name.encode("utf8")
        data = (path / name).read_bytes()
        size += len(data)
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return len(names), size, digest.hexdigest()


def tree_identity(path: Path) -> str:
    tree = _source_tree(path)
    if tree is None:
        raise ValueError(f"Expected a local source directory: {path}")
    return tree[2]


def source_inventory() -> dict:
    result = {}
    for name, pin in SOURCE_PINS.items():
        path = ROOT / pin["path"]
        tree = _source_tree(path)
        files, size, actual = tree if tree is not None else (0, 0, None)
        result[name] = {
            "path": pin["path"],
            "present": tree is not None,
            "files": files,
            "bytes": size,
            "commit": pin["commit"],
            "tree_sha256": actual,
            "identity_ok": actual == pin["tree_sha256"],
        }
    return result


def build_report(dtbs: list[Path], bluetooth_images: list[Path]) -> dict:
    source = source_inventory()
    report = {
        "schema": "nx769j-network-port-v1",
        "expected": EXPECTED,
        "device_trees": check_dtbs(dtbs),
        "bluetooth_images": check_bluetooth(bluetooth_images),
        "references": check_reference(),
        "sources": source,
    }
    dt_ok = bool(report["device_trees"]) and all(
        all(item["ok"] for item in row["checks"].values()) for row in report["device_trees"]
    )
    fw_ok = bool(report["bluetooth_images"]) and all(row.get("ok") for row in report["bluetooth_images"])
    ath_ok = source["ath12k"]["files"] > 0
    ath_deps = all((ROOT / "drivers/Ath12kWifi/deps" / name).is_dir()
                   for name in ("linux", "freebsd")) and \
        (ROOT / "drivers/Ath12kWifi/deps/wpa_supplicant-2.12.tar.gz").is_file()
    usb_adapter = (ROOT / "package/usb/QcomDwc3.cpp").is_file() and \
        (ROOT / "package/usb/Nx769jUsbPhyTables.h").is_file()
    report["status"] = {
        "device_tree": "verified" if dt_ok else "failed",
        "bluetooth_firmware": "verified" if fw_ok else "failed",
        "wifi_driver": ("ready-for-target-compile" if ath_ok and ath_deps
                        else "source-restored-deps-missing" if ath_ok else "missing-source"),
        "bluetooth_driver": "ready-for-target-compile" if source["qca_bluetooth"]["files"] else "missing-source",
        "usb_driver": "adapter-ready-for-target-compile" if source["qcom_dwc3"]["files"] and usb_adapter
                      else "ready-for-abi-review" if source["qcom_dwc3"]["files"] else "missing-source",
        "baseband": ("private-firmware-staging-glink-dms-owner-pending"
                     if all((ROOT / "package/baseband" / name).is_file() for name in
                            ("redwood_qmi.c", "redwood_qrtr.c", "Nx769jBaseband.c", "Nx769jMpssLink.c"))
                     and (ROOT / "package/storage/Nx769jMpssWorker.cpp").is_file()
                     else "planned-sm8650-port"),
    }
    report["implementation"] = IMPLEMENTATION
    report["hardware_verified"] = False
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dtb", type=Path, action="append", default=[], required=True)
    parser.add_argument("--bluetooth", type=Path, action="append", default=[])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = build_report(args.dtb, args.bluetooth)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out:
        if args.out.exists():
            parser.error("--out must name a new file")
        args.out.write_text(text, encoding="utf8")
    print(text, end="")
    return 0 if report["status"]["device_tree"] == "verified" and report["status"]["bluetooth_firmware"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
