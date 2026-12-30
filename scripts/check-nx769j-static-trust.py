#!/usr/bin/env python3
"""Exercise the standalone D94AP provider with the real XNU wire types on Linux."""
import argparse
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def check(xnu, bundle, profile='r245'):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        # The host supplies SHA-256 and has no kernel lockdown or Image4 runtime.
        headers = {
            "corecrypto/ccsha1.h": "#define CCSHA1_OUTPUT_SIZE 20",
            "img4/firmware.h": "typedef struct img4_runtime img4_runtime_t;",
            "libkern/crypto/sha2.h": "#include <openssl/sha.h>",
            "libkern/section_keywords.h": "#define SECURITY_READ_ONLY_LATE(t) t",
            "TrustCache/API.h": "#include <TrustCache/Types.h>\n#include <TrustCache/Return.h>",
        }
        for name, body in headers.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body + "\n")
        for header in ("Types.h", "RawTypes.h", "Return.h"):
            (work / "TrustCache" / header).symlink_to(xnu.resolve() / "EXTERNAL_HEADERS/TrustCache" / header)
        binary = work / "static-trust"
        if profile not in ('r245', 'r272'):
            raise ValueError('Unknown resident NativeMetal profile')
        extra = ['-DNX769J_METAL_R272=1'] if profile == 'r272' else []
        subprocess.run(["cc", *extra, "-std=c11", "-Werror", "-Wno-deprecated-declarations",
                        "-I", work, ROOT / "package/tests/Nx769jStaticTrust.c",
                        "-lcrypto", "-o", binary], check=True)
        subprocess.run([binary, bundle], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xnu", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument('--metal-profile', choices=('r245', 'r272'), default='r245')
    args = parser.parse_args()
    check(args.xnu, args.bundle, args.metal_profile)
