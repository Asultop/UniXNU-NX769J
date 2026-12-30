#!/usr/bin/env python3
"""Compile and run the fail-closed NX769J Wi-Fi provider baseline checks."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def source_contract():
    worker = (ROOT / "package/WifiWorker.cpp").read_text(encoding="utf-8")
    provider = (ROOT / "package/Nx769jWifiProvider.cpp").read_text(encoding="utf-8")
    build = (ROOT / "scripts/build-nx769j-wifi.py").read_text(encoding="utf-8")
    link = (ROOT / "package/camera/tests/LinkUvcAdapters.py").read_text(encoding="utf-8")
    commit = (ROOT / "firmware/charger/CommitAdsp.inc").read_text(encoding="utf-8")
    loader = (ROOT / "firmware/charger/build-ram-loader.py").read_text(encoding="utf-8")
    rails = (ROOT / "package/battery/adsp/AdspRails.h").read_text(encoding="utf-8")
    assert worker.index("provider::install") < worker.index("kernel_thread_start")
    assert worker.index("reportRails();") < worker.index("provider::install")
    assert "providers.polling = true" in provider
    assert "providers.coldCrm = true" in provider
    assert "baseline.source == Source::Report ? \"provider-report\" : \"provider-read-only\"" in provider
    assert "readOnlyValues(addresses, first, 16, second)" in provider
    assert provider.index("wcn-baseline-unstable") < provider.index("return fromValues(")
    assert "smmu_pass" not in provider
    assert "bool grantOwned(" in provider and "bool platformOwned(" in provider
    assert "providers.wcn.owned = grantOwned" in provider
    assert "providers.owned = platformOwned" in provider
    assert "Nx769jWifiProvider" in build
    assert "Nx769jWifiProvider.o" in link
    assert "LoadStatus == EFI_ACCESS_DENIED ? NX_RAIL_PROVIDER_DENIED" in commit
    assert "RailBox->Status = LoadStatus" in commit
    assert "StartedProviders = NxAdspProvidersStarted ()" in commit
    assert "StartedProviders == 0" in commit
    assert "EfiGetCurrentTpl () == TPL_APPLICATION" in commit
    assert commit.index("gBS->RaiseTPL (TPL_HIGH_LEVEL)") < commit.index("nx_edl_reset (edl_smc_quiet)")
    assert "Unqualified late FV full start is blocked" in commit
    assert "--provider-start-limit" in loader
    assert "Unqualified late FV full start is blocked" in loader
    assert "readOnlyValues" in rails


def main():
    source_contract()
    compiler = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        raise SystemExit("C++17 compiler required")
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / "wifi-provider"
        subprocess.run([
            compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2",
            "-I", str(ROOT / "package"),
            str(ROOT / "package/tests/Nx769jWifiProvider.cpp"), "-o", str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True, timeout=10)


if __name__ == "__main__":
    main()
