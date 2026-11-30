---
name: sel4-userland
description: seL4 systems without Microkit (seL4 17.0.0) — the seL4_tools CMake build of kernel + root task (manifest layout, init-build.sh vs plain cmake with a -C settings preload, the -D-before-C rule, PLATFORM/MCS/SIMULATION/RELEASE, why printing vanishes), a hermetic clang/lld 23 toolchain from conda-forge for macOS and Linux, the elfloader, images and the simulate script on QEMU (RISC-V without an OpenSBI build, x86 multiboot), the smallest root task (sel4runtime, musllibc, the __sysinfo printf crash), seL4_libs and util_libs, sel4test (structure, filtering, expected counts), capDL (language, tools, loaders, Microkit's use), CAmkES status, rust-sel4 root tasks and kernel loader, and updating old setups. Load before building or debugging a seL4 root task, sel4test, capDL or CAmkES system; the kernel API is in sel4, Microkit in sel4-microkit, drivers in sel4-sddf, proofs in sel4-verification.
---

# seL4 userland: kernel + root task builds, sel4test, capDL, CAmkES and Rust without Microkit

Pinned and validated (30 Nov 2026): the seL4 **17.0.0** release manifest (`sel4test-manifest` tag 17.0.0) — kernel
62e345c, seL4_tools 6493e0c, sel4runtime 86489cf, musllibc b0005f8, seL4_libs 262a34d, util_libs ef49a39,
sel4_projects_libs b9137c0, sel4test f27e4f4, nanopb cad3c18 — plus sel4bench 18f9d5f, rust-sel4 **v6.0.0** (c819c27b),
capDL **0.6.1**, CAmkES **3.13.1**, clang/lld **23** from conda-forge and QEMU **11.1.3** built from source (conda-forge
has no system emulators). "(verified)" = reproduced by this skill's example or a recorded build probe, in QEMU, on an
Apple silicon Mac (macOS); the sel4 skill's root tasks (six kernel configurations) and sel4test (four) also passed on an
x86-64 PC (Linux) and a Jetson AGX Orin (Linux aarch64), sel4test with the same counts. The rest is read from the pinned
sources, cited as (`repo: path:lines`). Library ids: `sel4-tools-source`, `sel4-runtime-source`, `sel4-libs-source`,
`sel4-util-libs-source`, `sel4-sel4test-source`, `sel4-capdl-source`, `sel4-camkes-tool-source`, `sel4-rust-source`,
`sel4-docs-source` (build system, host dependencies, tutorials), `sel4-source` (kernel CMake, libsel4),
`sel4-manual-17-0-0`, `sel4-icfem13-boyton` (the capDL initialiser proof). Related: **sel4** (kernel API, boot info,
configuration options), **sel4-microkit**, **sel4-sddf**, **sel4-verification**, **pixi**.

## Project layout

- Upstream uses Google's `repo`: `repo init -u https://github.com/seL4/sel4test-manifest.git -b refs/tags/17.0.0`
  and `repo sync` (`docs: projects/sel4test/index.md:29-50`; camkes-, sel4bench-, sel4-tutorials-manifest alike) give
  `kernel/`, `tools/seL4/` (seL4_tools: `cmake-tool/`, `elfloader-tool/`), `tools/nanopb`, `tools/opensbi`,
  `projects/<repo>` (musllibc, sel4runtime, seL4_libs, util_libs, sel4_projects_libs, the app), a root
  `CMakeLists.txt` and `init-build.sh`. sel4test finds everything relative to it (`sel4test: settings.cmake:9-15`).
- `repo` is not on conda-forge: fetching each repository at the manifest's commit into those folders works (verified,
  ~10 s: `git init --bare`, `git fetch --depth 1 <url> <sha>`, check out). No `.git` in `projects/musllibc`: its build
  copies itself with `cp -a`, then `rm -f src/.git` fails on a directory (`musllibc: CMakeLists.txt:146-154`).
- A project = a `settings.cmake` cache preload (next section) + a `CMakeLists.txt`. The smallest (verified: the
  examples' `root-task.cmake` and `CMakeLists.txt`, merged; `SEL4_TREE` = the source tree, set by the preload):

```cmake
cmake_minimum_required(VERSION 3.16.0)
include(${CMAKE_CURRENT_LIST_DIR}/settings.cmake)  # again: -C leaves only cache entries behind
project(hello C ASM)
find_package(seL4 REQUIRED)
find_package(elfloader-tool REQUIRED)
find_package(musllibc REQUIRED)
find_package(sel4runtime REQUIRED)
sel4_import_kernel()
if(KernelArchARM OR KernelArchRiscV)
  ApplyData61ElfLoaderSettings(${KernelPlatform} ${KernelSel4Arch})  # image format, load address
  add_subdirectory(${SEL4_TREE}/projects/util_libs/libcpio libcpio)   # the ELF loader needs <cpio/cpio.h>
endif()
elfloader_import_project()
musllibc_setup_build_environment_with_sel4runtime()
sel4_import_libsel4()
add_executable(hello main.c)
target_link_libraries(hello sel4runtime sel4 muslc sel4_autoconf)
include(rootserver)
DeclareRootserver(hello)   # entry _sel4_start, TLS linker script, images/
include(simulation)
GenerateSimulateScript()   # ./simulate, ./launch_gdb
```

`find_package(seL4)` only defines `sel4_import_kernel()`, `sel4_import_libsel4()` and
`sel4_configure_platform_settings()` (`seL4: FindseL4.cmake:8-27`); seL4_libs and util_libs need
`find_package(seL4_libs)`, `find_package(util_libs)`, `sel4_libs_import_libraries()` and `util_libs_import_libraries()`
(`sel4-tutorials: tutorials/hello-world/hello-world.md:139-166`). The project includes its settings again, as sel4test
does (`sel4test: CMakeLists.txt:9`): a `-C` preload only seeds the cache; its module path and functions are gone.

## Configuring

- `init-build.sh` (in an empty build folder) runs `cmake -G Ninja "$@" -C <settings.cmake> <source>`; when the root
  has a `CMakeLists.txt` (a sel4test checkout: `docs: projects/sel4test/index.md:35`) it puts
  `-DCMAKE_TOOLCHAIN_FILE=<root>/kernel/gcc.cmake` first (`seL4_tools: cmake-tool/init-build.sh:18-55`), so `-DTRIPLE`
  alone gives no clang there (source reading; add `-DCMAKE_TOOLCHAIN_FILE=<root>/kernel/llvm.cmake`). `griddle`
  (`--compiler={gcc|llvm}`) needs util-linux `getopt` and a `.repo` (`seL4_tools: cmake-tool/griddle:210-242,491-495`).
- Plain cmake works everywhere (verified): `cmake -G Ninja <all -D options> -C <project>/settings.cmake <project>`,
  then `ninja`. **Every `-D` before `-C`**: arguments apply in order, and the preload already runs
  `find_package(seL4)` + `sel4_configure_platform_settings()`, which takes `llvm.cmake` if `TRIPLE` is set, else
  `gcc.cmake`; a later `-DTRIPLE` silently keeps gcc.cmake (verified). Switching files afterwards is fatal ("Config
  changes have resulted in a different toolchain file": `seL4: configs/seL4Config.cmake:242-266`): new build folder.
- The verified preload is sel4test's `settings.cmake` minus its meta options: module path from `-DSEL4_TREE=<tree>`,
  `include(application_settings)`, `PLATFORM` → `correct_platform_strings()`, `find_package(seL4)`,
  `sel4_configure_platform_settings()`, then (`CACHE … FORCE`) `SIMULATION ON`, `ApplyCommonSimulationSettings`,
  `ApplyCommonReleaseVerificationSettings(FALSE FALSE)`, `KernelArmTLSReg tpidru` (AArch64), `KernelIsMCS ${MCS}`.

| Variable | Effect | Source |
|---|---|---|
| `PLATFORM` | board or alias → `KernelPlatform` (`x86_64`/`ia32` → pc99, `rpi4` → bcm2711, `sabre` → imx6, `zcu102` → zynqmp) | `seL4_tools: cmake-tool/helpers/application_settings.cmake:156-238` |
| `AARCH64`, `RISCV64`, `RISCV32`, `ARM`, `ARM_HYP` | choose `KernelSel4Arch` where a platform has several (else its first) | same file `:257-276`; `seL4: configs/seL4Config.cmake:29-34` |
| `MCS` → `KernelIsMCS` | MCS kernel; default OFF, "which is not verified" says its help | `seL4: config.cmake:7-8` |
| `SIMULATION`, `RELEASE`, `VERIFICATION` | project options: QEMU-safe settings and `./simulate`; release or verification kernel (sel4test forces SIMULATION on QEMU virt and spike) | `sel4test: settings.cmake:52-88` |
| `KernelVerificationBuild` | default **ON**; excludes debug build, printing, benchmarks …; "does NOT imply you are using a verified kernel" | `seL4: config.cmake:216-222` |
| `KernelDebugBuild`, `KernelPrinting` | assertions and debug syscalls; the kernel console and `seL4_DebugPutChar` | `seL4: config.cmake:233-248` |
| `KernelRootCNodeSizeBits` | root CNode of 2^12 slots (sel4test 13, sel4-tutorials 16) | `seL4: config.cmake:143-151` |

**Why output silently disappears:** `KernelVerificationBuild` defaults to ON and forces `KernelDebugBuild` and
`KernelPrinting` OFF (`seL4: config.cmake:216-248`); `RELEASE` turns printing off too
(`…/application_settings.cmake:93-115`). Unless a project turns VerificationBuild off (sel4test and the examples do,
with `ApplyCommonReleaseVerificationSettings(FALSE FALSE)`), the kernel is silent (the ELF loader still prints),
libsel4 lacks `seL4_DebugPutChar` (`#ifdef CONFIG_PRINTING`: `seL4: libsel4/include/sel4/syscalls.h:32-61`) and
seL4_libs' console writes compile to nothing (`seL4_libs: libsel4muslcsys/src/vsyscall.c:103-105`); nothing fails.

## Toolchains: GCC prefixes, or clang with TRIPLE and a hermetic recipe

- Without `TRIPLE`, `gcc.cmake` probes `<prefix>gcc` (`aarch64-linux-gnu-`, `riscv64-unknown-elf-`, …) or takes
  `CROSS_COMPILER_PREFIX` (`seL4: gcc.cmake:14-104`); with it, `llvm.cmake` uses `clang`/`clang++` with
  `CMAKE_<LANG>_COMPILER_TARGET=${TRIPLE}`, `CROSS_COMPILER_PREFIX=${TRIPLE}-` and no linker or binutils
  (`seL4: llvm.cmake:9-44`). TRIPLE = the GCC prefix minus its `-` (`docs: projects/buildsystem/using.md:252-254`).
- conda-forge has no GNU bare-metal cross compilers (none at all for macOS hosts), but clang/lld cover every seL4
  architecture. This recipe works on macOS arm64, Linux x86-64 and Linux aarch64 (verified). Pixi: `clang clangxx lld
  llvm-tools` 23, `libgcc-devel_linux-aarch64`/`-64`/`-riscv64` 16.2, `cmake ninja make dtc cpio git`, Python 3.13 with
  `jinja2 pyyaml ply pyelftools lxml python-libarchive-c typing_extensions jsonschema protobuf libprotobuf`, PyPI
  `pyfdt==0.3`:

```sh
T=aarch64-linux-gnu                                     # riscv64-linux-gnu, x86_64-linux-gnu
G=$CONDA_PREFIX/lib/gcc/aarch64-conda-linux-gnu/16.2.0  # riscv64-…, x86_64-…: crtbegin.o, libgcc.a, libgcc_eh.a
mkdir -p toolbin
for t in ar ranlib objcopy readelf nm strip objdump; do ln -sf "$CONDA_PREFIX/bin/llvm-$t" "toolbin/$T-$t"; done
export PATH="$PWD/toolbin:<qemu>/bin:$PATH" AR=llvm-ar RANLIB=llvm-ranlib
cmake -G Ninja -DTRIPLE=$T -DPLATFORM=qemu-arm-virt -DAARCH64=ON -DMCS=OFF -DSIMULATION=ON \
  -DCMAKE_C_FLAGS=--gcc-install-dir=$G -DCMAKE_CXX_FLAGS=--gcc-install-dir=$G \
  -DCMAKE_EXE_LINKER_FLAGS=-fuse-ld=lld -DCCACHE= -C <project>/settings.cmake <project>
ninja
```

1. `clangxx`: sel4test also compiles C++ (`sel4test: CMakeLists.txt:11`); otherwise CMake takes the system clang++,
   and Apple's fails for RISC-V: "No available targets are compatible with triple riscv64-unknown-linux-gnu" (verified).
2. `--gcc-install-dir` (C and C++ flags): musllibc links every program with `-lgcc` (`-lgcc_eh` if found) between
   `crtbegin.o` and `crtend.o`, found by `<cc> $CMAKE_C_FLAGS -print-file-name=` (`musllibc: Findmusllibc.cmake:16-40`;
   `…/environment_flags.cmake:82-116`); the noarch `libgcc-devel_linux-<arch>` packages have them (verified).
3. `-fuse-ld=lld` (`llvm.cmake` sets no linker), llvm tools under `<triple>-` names, `AR`, `RANLIB`: tools are looked
   up by prefix (`…/rootserver.cmake:161`), and musl's configure gets `CROSS_COMPILE=${TRIPLE}-` and defaults `AR` to
   `$(CROSS_COMPILE)ar` (`musllibc: CMakeLists.txt:115-120`, `configure:805-806`).
4. `-DCCACHE=` (empty): both toolchain files make any `ccache` on `PATH` the compiler launcher
   (`seL4: llvm.cmake:39-43`); `find_program` searches again while the value ends in `-NOTFOUND`, so
   `-DCCACHE=CCACHE-NOTFOUND` changes nothing. Check: no `ccache` in `CMakeFiles/rules.ninja` (verified).
5. QEMU on `PATH` (or `-DQEMU_BINARY=`) while configuring the QEMU virt platforms: the build dumps their DTB with it
   (QEMU ≥ 3.1.0 Arm, ≥ 5.1.0 RISC-V) and runs `dtc` (`seL4: src/plat/qemu-arm-virt/config.cmake:82-206`,
   `…/qemu-riscv-virt/config.cmake:16-153`) (verified); the kernel's RAM regions are generated from that DTB
   (`seL4: tools/hardware/outputs/c_header.py:151-160`), so a larger `-m` later adds nothing (source reading).
6. RISC-V `-DUseRiscVOpenSBI=OFF`: by default the image is an OpenSBI payload built with `${CROSS_COMPILER_PREFIX}gcc`
   even in clang builds ("OpenSBI is (currently)always built with gcc": `…/rootserver.cmake:27,63-134`).

- The build imports jinja2, ply, pyyaml, pyfdt and lxml (generators in `seL4: tools/`), pyelftools and libarchive-c
  (`elf_sift.py`, `shoehorn.py`), runs `xmllint` (`seL4: CMakeLists.txt:40`), `dtc` and `cpio`; sel4test adds nanopb's
  generator (protobuf) for libsel4rpc (`sel4_projects_libs: libsel4rpc/CMakeLists.txt:11-30`).
- Expected noise (verified): lld ".rodata/.bss address not a multiple of alignment", `-Wdeprecated-non-prototype` in
  sel4runtime, "argument unused during compilation: '-c'". Builds from scratch: a root task 14-16 s on the Mac (5 s on
  the x86-64 PC, 17-20 s on the Jetson), sel4test 16-27 s (5 s, 21-24 s).

## Images, `simulate` and QEMU

- `DeclareRootserver(t)` links with `-u _sel4_start -e _sel4_start` and `tls_rootserver.lds`
  (`seL4_tools: cmake-tool/helpers/rootserver.cmake:13-37`). On Arm/RISC-V the ELF loader holds the stripped kernel,
  the DTB and the stripped root task in a CPIO archive (`seL4_tools: elfloader-tool/CMakeLists.txt:210-224`), sets up
  boot page tables, starts secondary cores and enters seL4 (`elfloader-tool/README.md:8-31`). The image is
  `images/<t>-image-<arch>-<platform>`: ELF on the QEMU boards, binary, EFI or uImage where a board's boot loader
  wants that (`…/application_settings.cmake:12-26`; `…/rootserver.cmake:137-177`).
- x86 has no ELF loader: seL4 is a multiboot kernel with the root task as first module (`-initrd`), and
  `images/kernel-x86_64-pc99` is `kernel.elf` as elf32-i386 for QEMU's multiboot loader (`…/rootserver.cmake:38-57`).
- `GenerateSimulateScript()` writes `./simulate` and `./launch_gdb` (`…/simulation.cmake:43-233`): `-n`/`--dry-run`
  prints "QEMU command: …" on stderr, `-d` waits for gdb on port 1234, plus `-m`, `--extra-qemu-args`,
  `--extra-cpu-opts` (`seL4_tools: cmake-tool/simulate_scripts/simulate.py:14-48,87-90`). sel4test sets 2G
  (qemu-arm-virt) and 3G (x86_64) (`sel4test: CMakeLists.txt:31-39`).

| Target | Command from `./simulate` (verified with QEMU 11.1.3) |
|---|---|
| aarch64 | `qemu-system-aarch64 -machine virt,gic-version=2 -cpu cortex-a53 -nographic -m size=1024 -kernel images/hello-image-arm-qemu-arm-virt` |
| riscv64 | `qemu-system-riscv64 -machine virt -cpu rv64 -nographic -m size=3072 -kernel images/hello-image-riscv-qemu-riscv-virt` (generated `-bios none` removed) |
| x86_64 | `qemu-system-x86_64 -cpu Nehalem,-vme,+pdpe1gb,-xsave,-xsaveopt,-xsavec,-fsgsbase,-invpcid,+syscall,+lm,enforce -nographic -serial mon:stdio -m size=512M -kernel images/kernel-x86_64-pc99 -initrd images/hello-image-x86_64-pc99` |

- RISC-V: `./simulate` always passes `-bios none` for qemu-riscv-virt, expecting the OpenSBI payload
  (`…/simulation.cmake:172-182`). With `UseRiscVOpenSBI=OFF` drop it: QEMU's own OpenSBI (v1.8.1 in 11.1.3) starts the
  ELF loader at 0x80200000, "ELF-loader started on (HART 0)" (verified; the examples' QEMU supervisor does this).
- x86 `-cpu` flags mirror the configuration (`…/simulation.cmake:60-99`); `ApplyCommonSimulationSettings` already
  switched off what TCG lacks: PCID, FSGSBASE instructions, IOMMU, XSAVE (`…/application_settings.cmake:79-91`).
- A debug kernel prints "ELF-loader started on …", "Bootstrapping kernel", "Booting all finished, dropped to user
  space", then the root task's lines (verified). Nothing powers QEMU off: stop it on the success text (Ctrl-a x).

## The smallest root task

- The kernel enters the root task at its ELF entry with no stack and `seL4_BootInfo *` in the first argument
  register, no System V start-up state (`sel4runtime: src/start_root.c:27-37`); boot info and initial caps: **sel4**.
- sel4runtime's `_sel4_start` switches to a static 16 KiB stack (`Sel4RuntimeRootStack`) and calls `__sel4_start_root`
  (`sel4runtime: crt/sel4_arch/aarch64/sel4_crt0.S:8-22`; `CMakeLists.txt:20-35`), which builds argv `{"rootserver"}`,
  envp `{"seL4=1"}` and an aux vector (PT_TLS header from `_tdata`/`_tbss`, `AT_SYSINFO` = `sel4_vsyscall`, boot
  info, TCB: `src/start_root.c:37-113`). It then sets up static TLS, points libsel4's thread-local
  `__sel4_ipc_buffer` at the boot IPC buffer, names the thread (debug) and runs constructors before `main`
  (`src/env.c:162-190,246-267`), working around lld's address-0 empty `.tdata` (`src/start_root.c:44-57`).
- `main` must not return: `sel4runtime_exit` calls an exit callback that is NULL unless set (`src/env.c:206-219`).
  End with `seL4_TCB_Suspend(seL4_CapInitThreadTCB)`; `sel4runtime_bootinfo()` returns the boot info.
- **printf jumps to address 0** with plain sel4runtime + musllibc (verified): musl makes system calls through the
  pointer `__sysinfo`, which only `__init_libc` would fill from `AT_SYSINFO`, and nothing calls it. Console: "vm fault
  on code at address 0", then "Caught cap fault in send phase at address 0 while trying to handle:". libsel4muslcsys
  sets `__sysinfo` in a constructor and calls `__init_libc` (`seL4_libs: libsel4muslcsys/src/vsyscall.c:295-336`);
  without seL4_libs, override sel4runtime's weak `sel4_vsyscall` (returns -1: `sel4runtime: src/vsyscall.c:7-13`).
  Condensed from the verified example (which also handles `SYS_write`):

```c
/* with <stdarg.h>, <sys/syscall.h>, <sys/uio.h> and <sel4/sel4.h> */
long sel4_vsyscall(long sysnum, ...)
{
    va_list ap;
    va_start(ap, sysnum);
    long r = -38;                                   /* -ENOSYS */
    if (sysnum == SYS_writev) {                     /* musl's stdio writes with writev */
        (void)va_arg(ap, int);
        const struct iovec *iov = va_arg(ap, const struct iovec *);
        int count = va_arg(ap, int);
        r = 0;
        for (int i = 0; i < count; i++) {
            for (size_t j = 0; j < iov[i].iov_len; j++) seL4_DebugPutChar(((const char *)iov[i].iov_base)[j]);
            r += (long)iov[i].iov_len;
        }
    } else if (sysnum == SYS_ioctl) {
        r = 0;                                      /* "is a terminal": stdout stays line-buffered */
    }
    va_end(ap);
    return r;
}
extern void *__sysinfo;
static void __attribute__((constructor)) route_musl_syscalls(void) { __sysinfo = (void *)sel4_vsyscall; }
```

- `seL4_DebugPutChar` needs a printing kernel. libsel4 has `LIBSEL4_BIT` (`seL4: libsel4/include/sel4/macros.h:73`),
  not `BIT` (util_libs' libutils has that); `seL4_MappingFailedLookupLevel()` needs `<sel4/sel4_arch/mapping.h>`,
  which `<sel4/sel4.h>` does not include on AArch64 (verified).
- Without sel4runtime: your own stack, TLS (or `LibSel4UseThreadLocals=OFF`: `seL4: libsel4/CMakeLists.txt:47-54`)
  and `seL4_SetIPCBuffer(bi->ipcBuffer)` before any invocation (not built here).
- Built with clang/lld 23 (verified): aarch64 image 478 KB, boot to "root task: OK" in 0.07 s (MCS 0.08 s); riscv64
  280 KB, 0.23 s; x86_64 2.85 MB kernel (elf32-i386) + 83 KB root task, 0.35 s.

## seL4_libs, util_libs, sel4_projects_libs

Convenience libraries for dynamic systems, used by sel4test and CAmkES; unverified, and the docs call them "not meant
for production code, but for experimenting with the seL4 API" (`docs: Tutorials/index.md:35-38`).

| Library | Role | Entry points (`seL4_libs: <lib>/include/…`) |
|---|---|---|
| libsel4simple(-default) | the boot environment behind an interface | `simple_default_init_bootinfo(&simple, bi)` (`simple-default/simple-default.h:13`) |
| libsel4vka, libsel4allocman | object-allocation interface; its usual implementation (CSpace slots, untypeds, a static malloc pool) | `vka_alloc_endpoint/notification/tcb…`, `vka_cspace_alloc_path`; `bootstrap_use_current_simple(&simple, size, pool)` (`allocman/bootstrap.h:185`), `allocman_make_vka` (`allocman/vka.h:19`) |
| libsel4vspace, libsel4utils | VSpace interface; its implementation, threads, processes, ELF loading | `sel4utils_bootstrap_vspace_with_bootinfo_leaky` (`sel4utils/vspace.h:253`), `sel4utils_configure_thread` (`thread.h:73`), `sel4utils_configure_process_custom`, `sel4utils_spawn_process_v` (`process.h:144,187`) |
| libsel4platsupport | glue for util_libs' drivers: IO ops, timers, serial | `sel4platsupport_new_io_ops` (`sel4platsupport/io.h:71`), `platsupport_serial_setup_simple` (`platsupport.h:24`) |
| libsel4muslcsys | musl system calls: brk/mmap from a static pool, console writes | sets `__sysinfo`, calls `__init_libc` (`libsel4muslcsys/src/vsyscall.c:295-336`) |
| libsel4debug, -sync, -bench, -test, -serialserver | fault decoding and register dumps; notification locks; cycle counters and PMU; the test framework; a serial server | |
| util_libs | OS-independent: libutils (`BIT`, `MIN`, `ROUND_UP`, zf_log), libplatsupport (`ps_io_ops_t`, ltimer, serial, clocks per platform), libcpio, libelf, libfdt, libethdrivers, libpci, libvirtio | `util_libs: README.md` |
| sel4_projects_libs | libsel4vm + libsel4vmmplatsupport (CAmkES VMM), libsel4rpc + libsel4nanopb (sel4test), libsel4dma | |

Bootstrap chain (sel4test's driver, the `libraries-*` tutorials; not built here): `simple_default_init_bootinfo` →
`bootstrap_use_current_simple` → `allocman_make_vka` → `sel4utils_bootstrap_vspace_with_bootinfo_leaky` → threads or
processes. sel4bench's driver prints its results as JSON between `JSON OUTPUT` and `END JSON OUTPUT`, then "All is
well in the universe." and "Fin" (`sel4bench: apps/sel4bench/src/main.c:318-324`).

## sel4test

- `sel4test-driver` (the root task) bootstraps the libraries above and a timer, then runs the tests; `sel4test-tests`
  is a separate ELF in the driver's CPIO archive (`sel4test: apps/sel4test-driver/CMakeLists.txt:82-85`), started as
  a new process per BASIC test (BOOTSTRAP tests run in the driver). `DEFINE_TEST(NAME, "description", fn,
  enabled_expr)` and `DEFINE_TEST_BOOTSTRAP` put a `testcase_t` in section `_test_case`
  (`seL4_libs: libsel4test/include/sel4test/test.h:143-164`); the driver collects both ELFs' sections, sorts them by
  name and rejects duplicates (`sel4test: apps/sel4test-driver/src/main.c:315-345`).
- Choosing tests: `-DLibSel4TestPrinterRegex='^IPC'` (POSIX extended regex on names, default `.*`); matching tests
  whose `enabled` expression is false count as disabled, the others are not counted (`main.c:279-296,325`).
  `-DLibSel4TestPrinterHaltOnTestFailure=ON` stops at the first failure. `enabled` reads the configuration
  (`config_set(CONFIG_KERNEL_MCS)`, `CONFIG_HAVE_TIMER`, `!config_set(CONFIG_SIMULATION)` for timing tests).
- Options (`sel4test: easy-settings.cmake:22-35`): `PLATFORM` (default x86_64), `SIMULATION`, `RELEASE`,
  `VERIFICATION`, `BAMBOO` (JUnit-like XML), `DOMAINS`, `SMP` (+ `NUM_NODES`), `ARM_HYP`, `MCS`; they force kernel
  settings unless `-DSel4testAllowSettingsOverride=ON` (`settings.cmake:37-118`). Configure with
  `-C <tree>/projects/sel4test/settings.cmake <tree>/projects/sel4test` (verified).
- Output (`main.c:199-274`): "Starting test suite sel4test", "Starting test N: NAME", a last pseudo-test "Test all
  tests ran" (counted in N), "Test suite passed. N tests passed. M tests disabled." and "All is well in the universe"
  (no period; sel4bench's has one). Failure: "Test suite failed. p/N tests passed.", "*** FAILURES DETECTED ***".
  Kernel error messages from negative tests are normal in debug builds.

| Configuration | cmake extras | Passed | Disabled | Build: Mac / x86-64 PC / Jetson AGX Orin | QEMU run: Mac / PC / Jetson |
|---|---|---|---|---|---|
| aarch64 qemu-arm-virt | `-DPLATFORM=qemu-arm-virt -DAARCH64=ON` | 124 | 59 | 27 / 5 / 24 s | 18.8 / 14.4 / 52.0 s |
| aarch64 MCS | + `-DMCS=ON` | 149 | 53 | 17 / 5 / 24 s | 23.4 / 17.8 / 62.9 s |
| riscv64 qemu-riscv-virt | `-DPLATFORM=qemu-riscv-virt -DRISCV64=ON -DUseRiscVOpenSBI=OFF` | 116 | 51 | 17 / 5 / 22 s | 46.0 / 31.7 / 106.2 s |
| x86_64 pc99 | `-DPLATFORM=x86_64` | 124 | 59 | 16 / 5 / 21 s | 27.3 / 18.8 / 80.1 s |

(verified: the same counts on all three hosts; N includes the pseudo-test: `main.c:257-266`.)

## capDL

- A capDL spec describes a static system completely (objects, every capability slot, IRQs, derivation tree, domain
  schedule); an initialiser root task creates it at boot and starts the threads. Algorithm and proof: Boyton et al.,
  ICFEM '13 (`sel4-icfem13-boyton`) and l4v's `sys-init` (`l4v: sys-init/README.md:10-18`), "model-level functional
  correctness", not a proof of the C loader (`docs: projects/sel4/verified-configurations.md:103`).
- capDL 0.6.1 ("binary compatible": `capdl: CHANGES.md:21-33`): `capDL-tool` (Haskell, `parse-capDL`),
  `python-capdl-tool` (module `capdl`, imported by CAmkES: `camkes-tool: camkes/runner/__main__.py`),
  `capdl-loader-app` (the C initialiser, spec compiled in).
- Language (`capdl: capDL-tool/doc/capDL.md:95-168`; `capDL-tool/example-aarch64.cdl`): `arch aarch64`, then `objects
  { rm_tcb = tcb (init: [10], dom: 5, fault_ep: 0xF) … }` (declarations nested in a `ut { … }` are carved from it),
  `caps { rm_cn { 002: rm_cn (guard: 0, guard_size: 0) 0x12e: control (badge: 10) } rm_tcb { vspace: rm_pd cspace:
  rm_cn } }` (rights `R W G X`, `badge`, `asid`, `- child_of`), `irq_maps`, `cdt`, `domains { schedule: [(d, n us)] }`.
- `parse-capDL`: `-c/--code` (C for capdl-loader-app), `--json` (rust-sel4's initializer; "largely untested and will
  not work for all input specifications": `capdl: CHANGES.md:44-46`), `-i/--isabelle` (static allocation), `-d`, `-x`,
  `-t`, `-a/--analysis`, `--object-sizes FILE` (`capdl: capDL-tool/Main.hs:72-114`). It builds with Stack lts-20.25 =
  GHC 9.2.8 (`capDL-tool/stack.yaml`, `capDL-tool.cabal:21`); conda-forge has only GHC 8.10.7 (not built here).
- Loaders: `capdl-loader-app` (CAmkES) or rust-sel4's `sel4-capdl-initializer`, built once without a spec, then
  `sel4-capdl-initializer-add-spec -e <initializer.elf> -f spec.json -d <fill dir> -o app.elf`
  (`rust-sel4: crates/sel4-capdl-initializer/README.md:40-51`); it allocates objects differently from the C loader
  (`…/src/initialize.rs:114-117`).
- Microkit 2.x writes no `.cdl` and needs no Haskell: its tool builds the spec as Rust data, serialises it with rkyv
  and appends it to the initializer ELF as a `PT_SEL4_CAPDL_SPEC` (0x64c34003) segment, with the deflated frame data
  in `PT_SEL4_CAPDL_FRAME_DATA` (0x64c34004) (`microkit: tool/microkit/src/capdl/initialiser.rs:21-22,62-90`).

## CAmkES (brief)

- ADL components (`provides`/`uses` procedures, `emits`/`consumes` events, dataports) are wired in an `assembly {
  composition { … connection seL4RPCCall c(from a.x, to b.y); } }` with connectors (seL4RPCCall, seL4Notification,
  seL4SharedData, seL4HardwareMMIO, … in `camkes-tool: include/builtin/std_connector.camkes`). The Python tool renders
  glue code and a capDL spec; parse-capDL and capdl-loader-app make the root task, so builds need `camkes-deps` and
  Stack (`camkes-tool: tools/check_deps.py:170`). camkes-manifest: `../init-build.sh -DPLATFORM=sabre -DAARCH32=1
  -DCAMKES_APP=adder -DSIMULATION=1`, `ninja`, `./simulate` (`docs: projects/camkes/index.md:54-67`; not built).
- 3.13.1 (2026-10-30, seL4 17.0.0): "No changes in the CAmkES tool itself" (`camkes-tool: CHANGES.md:21-44`). Docs:
  "CAmkES is being superseded by Microkit and we recommend starting with the Microkit tutorial instead if you are
  starting a new project" (`docs: Tutorials/index.md:24-29`). It still tracks every seL4 release and runs on non-MCS
  kernels, which Microkit (always MCS) does not.
- Proofs: `CAmkESCapDLVerification` (needs `CAmkESCapDLStaticAlloc`; AArch32 and basic connectors only) generates
  Isabelle proofs that the capability distribution follows the assembly's policy (`camkes-tool: camkes.cmake:244-270`,
  `cdl-refine-tests/README.md:12-16`). l4v at seL4-17.0.0 still has CamkesAdlSpec, CamkesCdlRefine, CamkesGlueSpec and
  CamkesGlueProofs (`l4v: camkes/ROOT:13-83`); l4v master removed the glue-code proofs on 2026-11-27, after this pin:
  "not been maintained for many years" (https://github.com/seL4/l4v/commit/ed98dc5). See **sel4-verification**.

## Rust root tasks (rust-sel4 v6.0.0)

- v6.0.0 (c819c27b) works with seL4 17.0.0 and Microkit 2.4.0 (`rust-sel4: README.md:31-38`); git or path deps,
  not on crates.io (`README.md:89-90`); the repository pins `nightly-2026-08-21` and tests with Nix.
- Crates: `sel4` (typed capabilities and invocations, `IpcBuffer`, `BootInfoPtr`, `debug_println!`, `sel4_cfg!` from
  the kernel configuration), `sel4-sys` (generated from libsel4's XML and bitfield specs, bindgen over its headers),
  `sel4-root-task` (`#[root_task]` with optional `stack_size`/`heap_size`; default stack 64 KiB, 128 KiB with unwinding
  and debug assertions: `crates/sel4-root-task/src/lib.rs:70-125`), `sel4-microkit`, `sel4-capdl-initializer`,
  `sel4-kernel-loader`, drivers. The whole hello root task (`crates/examples/root-task/hello/src/main.rs`) is
  `#[root_task] fn main(_bootinfo: &sel4::BootInfoPtr) -> ! { sel4::debug_println!("Hello, World!");
  sel4::init_thread::suspend_self() }` in a `#![no_std]`, `#![no_main]` crate.
- Inputs (`README.md:92-105`): `SEL4_INCLUDE_DIRS` (libsel4 include folders) or `SEL4_PREFIX` (→ `libsel4/include`),
  `SEL4_PLATFORM_INFO` (→ `support/platform_gen.yaml`), `SEL4_KERNEL` (→ `bin/kernel.elf`): what `cmake --install` of
  a kernel-only build writes (`seL4: CMakeLists.txt:587-648`; `docs: projects/buildsystem/standalone.md:123-124`).
- 66 target specs in `support/targets`: `{aarch64, armv7a, riscv32imac, riscv32imafc, riscv64gc, riscv64imac,
  x86_64}-sel4[-roottask][-minimal|-musl|-unwind…]`; `-roottask` adds lld `-z max-page-size=4096 --no-rosegment`.
  Pass `RUST_TARGET_PATH` + the name and `-Z build-std=core,alloc,compiler_builtins` with
  `-Z build-std-features=compiler-builtins-mem`; cargo 1.100 refuses `--target <file>.json` without
  `-Zjson-target-spec`; stable Rust works with `RUSTC_BOOTSTRAP=1`, `RUSTFLAGS=-Zunstable-options` and `LIBCLANG_PATH`
  for bindgen (verified for Microkit PDs on the same crates: **sel4-microkit**).
- `sel4-kernel-loader` replaces the ELF loader: built once without a payload (`-p sel4-kernel-loader --target
  aarch64-unknown-none`, `SEL4_PREFIX`, `CC` = a C cross compiler), then `sel4-kernel-loader-add-payload --sel4-prefix
  P --loader <loader> --app <root task> -o image.elf`; the kernel may change later if its physical start stays and
  its end does not grow (`rust-sel4: crates/sel4-kernel-loader/README.md`).
- Not probed: no Rust root task or kernel loader was built for this skill (Microkit PDs on these crates were).

## Pitfalls (verified unless marked)

- `-D` options after `-C settings.cmake` come too late: the build silently uses gcc.cmake.
- `-DCCACHE=CCACHE-NOTFOUND` still uses a ccache from `PATH`; pass `-DCCACHE=` and check `CMakeFiles/rules.ninja`.
- Without conda-forge's `clangxx` the system clang++ is used; Apple's fails for riscv64.
- printf in a bare sel4runtime + musl root task jumps to address 0 until `__sysinfo` is set; `BIT()` is not in libsel4.
- `UseRiscVOpenSBI=OFF` images must run without the generated `-bios none`.
- No kernel output: printing is off in verification builds (the kernel default) and release builds (source).
- From the sources: returning from `main` faults; `init-build.sh` in a manifest root ignores `-DTRIPLE`.

## Old setups → new

| Old (docs, blog posts, model memory) | Now (seL4 17.0.0) |
|---|---|
| `repo` checkout + `../init-build.sh` + a GNU cross gcc (`-DCROSS_COMPILER_PREFIX=aarch64-linux-gnu-`) | still works; on any host: pinned commits in the manifest layout + `cmake -DTRIPLE=… -C settings.cmake` with clang/lld (verified) |
| `-DTRIPLE` passed to `init-build.sh` in a manifest root | add `-DCMAKE_TOOLCHAIN_FILE=<root>/kernel/llvm.cmake` or use `griddle --compiler=llvm` (source reading) |
| `KernelX86Sel4Arch=x86_64`, `KernelArmSel4Arch`, `KernelRiscVSel4Arch` | `-DPLATFORM=x86_64` (deprecation message); the Arm and RISC-V ones are fatal errors (`…/application_settings.cmake:129-153`) |
| `-DCCACHE=CCACHE-NOTFOUND` | `-DCCACHE=` (verified) |
| bbl on RISC-V | OpenSBI payload (`seL4_tools: elfloader-tool/README.md:70-72`) or `UseRiscVOpenSBI=OFF` + QEMU's OpenSBI (verified) |
| a custom `domain_schedule.c` | set up from user space since 15.0.0 (`seL4: CHANGES.md:500-502`): capDL `domains`, CAmkES `schedule`, Microkit |
| sel4-tutorials (`--plat pc99` or `zynq7000` only: `sel4-tutorials: common.py:14-17`) | for AArch64 and RISC-V use the root-task pattern above |
| CAmkES, `parse-capDL -c` and capdl-loader-app for a new system | Microkit and rust-sel4's capDL initializer (`docs: Tutorials/index.md:24-29`) |
| rust-sel4 before v6 (Microkit 2.4.0's `example/rust` pins cf43f5d0: `microkit: example/rust/Cargo.toml:18`) | tag v6.0.0; seL4 17 removed `seL4_VCPUReg_ACTLR` (`seL4: CHANGES.md:258`) |

## Examples (each ends with OK)

`01_sel4test` (aarch64, aarch64-mcs, riscv64, x86_64) builds sel4test from the 17.0.0 manifest commits with the hermetic
clang/lld 23 recipe and boots it with its generated `simulate` script's command. It passes when the console shows
"Starting test suite sel4test", "Test suite passed." and "All is well in the universe" in that order and no "FAILED",
kernel assertion or unhandled fault (QEMU timeout 600 s). Per configuration, build and QEMU together: 40-63 s on the
Mac, 20-37 s on the x86-64 PC and 76-128 s on the Jetson, after a one-time setup (QEMU build, SDK, sources) of two to
three minutes. The **sel4** examples use this skill's root-task pattern.
