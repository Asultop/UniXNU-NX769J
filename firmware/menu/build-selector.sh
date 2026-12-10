#!/usr/bin/env bash
# Build the board selector from a clean copy of the pinned UniXNU package.
set -euo pipefail
if [[ $# != 2 || -z ${UNIXNU_EDK2:-} ]]; then
  echo 'Usage: UNIXNU_EDK2=/absolute/path/to/Mu_Basecore build-selector.sh UNIXNU_CHECKOUT OUTPUT_DIRECTORY' >&2
  exit 2
fi
board_menu=$(cd "$(dirname "$0")" && pwd)
revision=0ae5817064e64896e2bdb1b73ec5bbce6d7d68ff
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
git -C "$1" archive "$revision" package | tar -x -C "$stage"
(
  cd "$stage/package"
  git apply "$board_menu/selector.patch"
  cp "$board_menu/Nx769jMenu.inc" UniXNUPkg/Library/UniXNULib/
  UNIXNU_BUILD_DIR="$PWD" bash build.sh -b DEBUG -t CLANGPDB
)
mkdir -p "$2"
cp "$stage/package/Build/Out/AARCH64-DEBUG/UniXNU.efi" "$2/Nx769jSelector.efi"
