#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cd "$1"
R24=$(cat ../r24-uefi/wsl-path.txt)
export WORKSPACE="$PWD" PACKAGES_PATH="$R24/Mu_Basecore"
export EDK_TOOLS_PATH="$PACKAGES_PATH/BaseTools" CONF_PATH="$PWD/Conf"
export PATH="$EDK_TOOLS_PATH/BinWrappers/PosixLike:$EDK_TOOLS_PATH/Source/C/bin:$PATH"
export CLANG_BIN=/usr/bin/ PYTHON_COMMAND=python3 PYTHONDONTWRITEBYTECODE=1 SOURCE_DATE_EPOCH=1700000000
python3 -B "$here/stage_pil_partition.py" "$R24"
mkdir -p Conf
for f in target tools_def build_rule; do cp "$EDK_TOOLS_PATH/Conf/$f.template" "Conf/$f.txt"; done
build -p Offline.dsc -a AARCH64 -b RELEASE -t CLANGPDB -n 6 >build.log 2>&1 || { tail -25 build.log; exit 1; }
cp Build/UniXNU/RELEASE_CLANGPDB/AARCH64/PartitionDxe.efi .
sha256sum PartitionDxe.efi
