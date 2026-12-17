#!/usr/bin/env python3
"""Validate the boot-local static IOKit driver patch and its historical menu."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "patches/xnu-12377/nx769j-static-drivers.patch"

START = r'''#include <IOKit/IOInterruptAccountingPrivate.h>
#include <IOKit/assert.h>
#include <sys/conf.h>

#include "IOKitKernelInternal.h"

void
StartIOKitMatching(void)
{
	bool ok = gRootNub->startIOServiceMatching();
	if (!ok) {
		panic("Failed to start IOService matching");
	}

#if !NO_KEXTD
	if (OSKext::iokitDaemonAvailable()) {
		/* Add a busy count to keep the registry busy until the IOKit daemon has
		 * completely finished launching. This is decremented when the IOKit daemon
		 * messages the kernel after the in-kernel linker has been
		 * removed and personalities have been sent.
		 */
		IOService::getServiceRoot()->adjustBusy(1);
	}
#endif
}
'''

SERVICE = r'''#include <mach/sync_policy.h>
#include <mach/thread_info.h>
#include <machine/atomic.h>
#include <IOKit/assert.h>
#include <sys/errno.h>
#include <sys/kdebug.h>
#include <string.h>

void
IOService::iokitDaemonLaunched(void)
{
#if !NO_KEXTD
	if (!OSKext::iokitDaemonAvailable()) {
		panic("IOKit daemon is unavailable");
	}
	IOServiceTrace(IOSERVICE_KEXTD_READY, 0, 0, 0, 0);
	startDeferredMatches();
	getServiceRoot()->adjustBusy(-1);
	IOService::publishUserResource(gIOResourceIOKitKey);
#endif /* !NO_KEXTD */
}
'''


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def busy_delta(static_boot, daemon_arrives):
    busy = 0
    if not static_boot:
        busy += 1
    if daemon_arrives and not static_boot:
        busy -= 1
    return busy


def main():
    text = PATCH.read_text(encoding="utf-8")
    require(text.count('PE_parse_boot_argn("nx769j-static"') == 2,
            "one boot-argument gate is required in each IOKit source")
    require(text.count('const bool staticBoot = !configured || staticDrivers == 1;') == 2,
            "an omitted boot argument must select the NX769J static prelinked mode")
    require("OSKext::iokitDaemonAvailable() && !staticBoot" in text,
            "normal daemon startup must retain the root busy reference")
    require("if (!staticBoot)" in text and "getServiceRoot()->adjustBusy(-1)" in text,
            "daemon completion must not decrement the static-boot reference")

    with tempfile.TemporaryDirectory(prefix="nx769j-static-drivers-") as tmp:
        root = Path(tmp)
        start = root / "iokit/Kernel/IOStartIOKit.cpp"
        service = root / "iokit/Kernel/IOService.cpp"
        start.parent.mkdir(parents=True)
        start.write_text(START, encoding="utf-8", newline="\n")
        service.write_text(SERVICE, encoding="utf-8", newline="\n")
        check = subprocess.run(["git", "apply", "--check", str(PATCH)],
                               cwd=root, capture_output=True, text=True)
        require(check.returncode == 0, check.stdout + check.stderr)
        applied = subprocess.run(["git", "apply", str(PATCH)],
                                 cwd=root, capture_output=True, text=True)
        require(applied.returncode == 0, applied.stdout + applied.stderr)
        start_text = start.read_text(encoding="utf-8")
        service_text = service.read_text(encoding="utf-8")
        require("#include <pexpert/pexpert.h>" in start_text and
                "#include <pexpert/pexpert.h>" in service_text,
                "PE_parse_boot_argn requires an explicit pexpert declaration")
        require('OSKext::iokitDaemonAvailable() && !staticBoot' in start_text,
                "static boot must not acquire the IOKit daemon busy reference")
        require('if (!staticBoot)' in service_text and
                'getServiceRoot()->adjustBusy(-1)' in service_text,
                "non-static daemon completion must release its busy reference")
        reverse = subprocess.run(["git", "apply", "--check", "--reverse", str(PATCH)],
                                 cwd=root, capture_output=True, text=True)
        require(reverse.returncode == 0, reverse.stdout + reverse.stderr)

    require(busy_delta(False, True) == 0, "normal daemon lifecycle must balance")
    require(busy_delta(True, False) == 0, "static boot must not leak a busy count")
    require(busy_delta(True, True) == 0, "late daemon callback must not underflow")

    menu = (ROOT / "package/unixnu.toml").read_text(encoding="utf-8")
    require("Historical board menu sketch" in menu, "historical menu marker changed")
    require("edl.patch" not in menu and 'id = "edl"' not in menu,
            "historical menu must not reference the retired raw EDL patch")
    print("PASS NX769J static IOKit matching gates and historical menu")


if __name__ == "__main__":
    main()
