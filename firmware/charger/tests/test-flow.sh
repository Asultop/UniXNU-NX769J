#!/usr/bin/env bash
# From the device checkout in WSL. No vendor firmware or hardware required.
set -euo pipefail
mu=${NX769J_MU:-"$(cat out/r24-uefi/wsl-path.txt)/Mu_Basecore"}
inc="$mu/MdePkg/Include"
src=firmware/charger
work=$(mktemp -d)
trap 'rm -f "$work"/Nx769j*.obj "$work/test-flow"; rmdir "$work"' EXIT
opts=(-std=c11 -Wall -Wextra -Werror -Wno-unknown-pragmas -fshort-wchar -I"$inc")
for unit in Nx769jChargerFlow Nx769jUfsTransfer Nx769jChargerEvidence Nx769jChargerPil; do
  clang "${opts[@]}" -I"$inc/AArch64" -I"$mu/CryptoPkg/Include" -ffreestanding \
    --target=aarch64-pc-windows-msvc -c "$src/$unit.c" -o "$work/$unit.obj"
done
clang "${opts[@]}" -I"$inc/X64" "$src/Nx769jChargerFlow.c" "$src/Nx769jUfsTransfer.c" \
  "$src/tests/flow.c" -o "$work/test-flow"
"$work/test-flow"
