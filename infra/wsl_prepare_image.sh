#!/usr/bin/env bash
# Convert the verified Ubuntu 24.04 cloud image to a dynamic VHDX and resize it.
# Run inside the WSL admin distro (as root), after enabling Hyper-V/WSL:
#   wsl -d ctf-admin -u root -- bash /mnt/c/.../ctf-arena/infra/wsl_prepare_image.sh /mnt/c/.../ctf-arena
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "usage: wsl_prepare_image.sh <ctf-arena-root>" >&2
  exit 2
fi

ROOT="${1%/}"
INPUT="$ROOT/artifacts/images/ubuntu-24.04-server-cloudimg-amd64.img"
OUTPUT="$ROOT/artifacts/images/ubuntu-24.04-arena-base.vhdx"

if [ ! -f "$INPUT" ]; then
  echo "missing input image: $INPUT" >&2
  exit 1
fi

if ! command -v qemu-img >/dev/null 2>&1; then
  echo "[..] Installing qemu-utils in WSL"
  apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y qemu-utils
fi

if [ ! -f "$OUTPUT" ]; then
  echo "[..] Converting qcow2 -> VHDX (dynamic): $OUTPUT"
  qemu-img convert -p -O vhdx -o subformat=dynamic "$INPUT" "$OUTPUT"
else
  echo "[ok] Base VHDX already exists: $OUTPUT"
fi

echo "[..] Ensuring virtual size is 8 GiB (cloud-init growpart expands the root filesystem on first boot)"
qemu-img resize "$OUTPUT" 8G
qemu-img info "$OUTPUT"
echo "[ok] Ready: $OUTPUT"
