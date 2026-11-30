#!/usr/bin/env bash
# Configures and builds a seL4 CMake project (a root task, sel4test, …) for one of the examples' QEMU configurations,
# with this workspace's clang/lld and the pinned sources in .tools/sel4-tree. Run in the workspace environment:
#   pixi run bash tools/sel4-cmake.sh <config> <project dir> <build dir> [-C <settings.cmake>] [extra cmake args…]
# Configurations: aarch64 (qemu-arm-virt, Cortex-A53), riscv64 (qemu-riscv-virt), x86_64 (pc99), and the same with
# the MCS kernel: aarch64-mcs, riscv64-mcs, x86_64-mcs. The cache preload defaults to <project dir>/settings.cmake.
set -euo pipefail
config=${1:?usage: sel4-cmake.sh <config> <project dir> <build dir> [-C settings.cmake] [cmake args…]}
src=$(cd "${2:?project dir}" && pwd)
build=${3:?build dir}
shift 3
here=$(cd "$(dirname "$0")/.." && pwd)
tree=${SEL4_TREE:-$here/.tools/sel4-tree}
qemu=${QEMU_DIR:-$here/.tools/qemu/bin}
[ -d "$tree/kernel" ] || { echo "sel4-cmake: no seL4 sources in $tree (pixi run sources)" >&2; exit 1; }
[ -x "$qemu/qemu-system-aarch64" ] || { echo "sel4-cmake: no QEMU in $qemu (pixi run setup)" >&2; exit 1; }
settings=$src/settings.cmake
if [ "${1:-}" = "-C" ]; then settings=$(cd "$(dirname "$2")" && pwd)/$(basename "$2"); shift 2; fi
case "$config" in
  aarch64|aarch64-mcs) triple=aarch64-linux-gnu; arch=aarch64; platform=(-DPLATFORM=qemu-arm-virt -DAARCH64=ON) ;;
  riscv64|riscv64-mcs) triple=riscv64-linux-gnu; arch=riscv64
    # The bare ELF loader: QEMU's bundled OpenSBI starts it (seL4_tools would build OpenSBI with a GCC cross compiler).
    platform=(-DPLATFORM=qemu-riscv-virt -DRISCV64=ON -DUseRiscVOpenSBI=OFF) ;;
  x86_64|x86_64-mcs) triple=x86_64-linux-gnu; arch=x86_64; platform=(-DPLATFORM=x86_64) ;;
  *) echo "sel4-cmake: unknown configuration $config (aarch64, riscv64, x86_64, aarch64-mcs, riscv64-mcs, x86_64-mcs)" >&2
     exit 1 ;;
esac
mcs=OFF; [[ "$config" == *-mcs ]] && mcs=ON
gcc_dir=$(ls -d "$CONDA_PREFIX/lib/gcc/$arch-conda-linux-gnu/"*/ | head -1)
gcc_dir=${gcc_dir%/}
mkdir -p "$build/toolbin"
build=$(cd "$build" && pwd)
# seL4_tools and musl call binutils by the target's prefix (aarch64-linux-gnu-objcopy …): LLVM's tools do the same work.
for t in ar ranlib objcopy readelf nm strip objdump; do ln -sf "$CONDA_PREFIX/bin/llvm-$t" "$build/toolbin/$triple-$t"; done
# The QEMU virt platforms ask QEMU for their device tree while configuring.
export PATH="$build/toolbin:$qemu:$PATH" AR=llvm-ar RANLIB=llvm-ranlib
cd "$build"
if [ ! -f build.ninja ]; then
  # -D options before -C: the cache preload must see TRIPLE (llvm.cmake rather than gcc.cmake) and the platform.
  cmake -G Ninja -DTRIPLE="$triple" "${platform[@]}" -DMCS="$mcs" -DSIMULATION=ON -DSEL4_TREE="$tree" \
    -DCMAKE_C_FLAGS="--gcc-install-dir=$gcc_dir" -DCMAKE_CXX_FLAGS="--gcc-install-dir=$gcc_dir" \
    -DCMAKE_EXE_LINKER_FLAGS=-fuse-ld=lld -DCCACHE= "$@" -C "$settings" "$src" > configure.log 2>&1 \
    || { grep -E -A8 "CMake Error" configure.log | head -40 >&2; echo "sel4-cmake: configure failed ($build/configure.log)" >&2; exit 1; }
fi
ninja > build.log 2>&1 || { grep -E -B2 -A10 "FAILED|error:" build.log | head -60 >&2; echo "sel4-cmake: build failed ($build/build.log)" >&2; exit 1; }
ls images
