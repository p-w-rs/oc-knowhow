#!/usr/bin/env bash
# Builds QEMU's system emulators for the seL4 architectures from the release tarball, inside the Pixi environment
# `qemu` (pixi run -e qemu bash tools/build-qemu.sh <prefix>). Installs into <prefix>/bin and skips the build when a
# build of the same version and options is already there. QEMU_TARBALL=<file> uses a tarball downloaded before
# (checked the same way).
set -euo pipefail
version=11.1.3
sha256=5a8289c7940dc77d3873c81a6c29ba3afe1446fc9d36e77fa1658cdbecb84b22
prefix=${1:?usage: build-qemu.sh <prefix>}
mkdir -p "$prefix" && prefix=$(cd "$prefix" && pwd)
targets=aarch64-softmmu,arm-softmmu,riscv64-softmmu,x86_64-softmmu
# --without-default-features: only what is asked for (no system C++ compiler or libraries mixed in, no GUI, no
# audio). The virt boards need libfdt (from the environment's dtc package: the tarball does not bundle dtc, and
# "internal" would download it); slirp gives the networking examples -netdev user.
options="--target-list=$targets --without-default-features --disable-docs --disable-plugins --enable-fdt=system --enable-slirp"
stamp="QEMU $version $options"
if [ "$(cat "$prefix/.build" 2>/dev/null)" = "$stamp" ] && [ -x "$prefix/bin/qemu-system-aarch64" ]; then
  echo "QEMU $version already in $prefix"; exit 0
fi
work=$(mktemp -d "${TMPDIR:-/tmp}/qemu-build.XXXXXX")
trap 'rm -rf "$work"' EXIT
tarball=${QEMU_TARBALL:-$work/qemu.tar.xz}
[ -f "$tarball" ] || curl -fsSL -o "$tarball" "https://download.qemu.org/qemu-$version.tar.xz"
got=$(python -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$tarball")
if [ "$got" != "$sha256" ]; then echo "qemu-$version.tar.xz: sha256 $got, expected $sha256" >&2; exit 1; fi
tar -C "$work" -xf "$tarball"
cd "$work/qemu-$version"
# shellcheck disable=SC2086
./configure --prefix="$prefix" $options > "$work/configure.log" 2>&1 || { tail -40 "$work/configure.log"; exit 1; }
jobs=$(python -c "import os; print(os.cpu_count())")
ninja -C build -j "$jobs" > "$work/build.log" 2>&1 || { tail -40 "$work/build.log"; exit 1; }
rm -rf "$prefix" && mkdir -p "$prefix"
ninja -C build install > /dev/null
# The UEFI firmware images (edk2-*.fd, about 300 MB) are not used to boot seL4: the virt boards load the image
# directly, RISC-V uses the bundled OpenSBI and x86 SeaBIOS with QEMU's multiboot loader.
rm -f "$prefix"/share/qemu/edk2-*
echo "$stamp" > "$prefix/.build"
"$prefix/bin/qemu-system-aarch64" --version | head -1
