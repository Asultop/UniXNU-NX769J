#!/usr/bin/env bash
# Build the board selector from a clean copy of the pinned UniXNU package.
set -euo pipefail
mode=selector
if [[ ${1:-} == --recovery || ${1:-} == --power-on ]]; then
  mode=${1#--}
  shift
fi
if [[ $# != 2 || -z ${UNIXNU_EDK2:-} ]]; then
  echo 'Usage: UNIXNU_EDK2=/absolute/path/to/Mu_Basecore build-selector.sh [--recovery|--power-on] UNIXNU_CHECKOUT OUTPUT_DIRECTORY' >&2
  exit 2
fi
board_menu=$(cd "$(dirname "$0")" && pwd)
revision=0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
git -C "$1" archive "$revision" package | tar -x -C "$stage"
(
  cd "$stage/package"
  if [[ $mode != selector ]]; then
    # The primary FV app reads unixnu.toml directly.
    git apply --exclude=UniXNUPkg/UniXNUPkg.dec "$board_menu/selector.patch"
  else
    git apply "$board_menu/selector.patch"
  fi
  cp "$board_menu/Nx769jMenu.inc" UniXNUPkg/Library/UniXNULib/
  if [[ $mode == power-on ]]; then
    git apply "$board_menu/power-on.patch"
    cp "$board_menu/../Platforms/ZTE/nx769jPkg/Include/Nx769jAndroidBoot.h" UniXNUPkg/Library/UniXNULib/
    # A menu entry that enters download mode, so recovery never depends on the
    # key combination or on the panel answering. Anchored edits rather than a
    # context patch, because the two patches above move this code.
    python3 "$board_menu/edl.py"
  fi
  UNIXNU_BUILD_DIR="$PWD" bash build.sh -b DEBUG -t CLANGPDB
)
mkdir -p "$2"
name=Nx769jSelector.efi
[[ $mode != recovery ]] || name=Nx769jRecoveryMenu.efi
[[ $mode != power-on ]] || name=Nx769jPowerOnMenu.efi
cp "$stage/package/Build/Out/AARCH64-DEBUG/UniXNU.efi" "$2/$name"
