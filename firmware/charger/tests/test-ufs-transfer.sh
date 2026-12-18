#!/usr/bin/env bash
# From the device checkout in WSL. No vendor firmware or hardware required.
set -euo pipefail
mu=${NX769J_MU:-"$(cat out/r24-uefi/wsl-path.txt)/Mu_Basecore"}
inc="$mu/MdePkg/Include"
work=$(mktemp -d)
trap 'rm -f "$work/transfer.obj" "$work/test"; rmdir "$work"' EXIT
src=firmware/charger/Nx769jUfsTransfer.c
args=(-std=c11 -Wall -Wextra -Werror -Wno-unknown-pragmas -fshort-wchar -I"$inc")
clang "${args[@]}" -I"$inc/AArch64" -ffreestanding --target=aarch64-pc-windows-msvc -c "$src" -o "$work/transfer.obj"
clang "${args[@]}" -I"$inc/X64" "$src" firmware/charger/tests/UfsTransfer.c -o "$work/test"
"$work/test"
