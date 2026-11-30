---
name: sel4-verification
description: seL4's formal proofs as of Nov 2026 (l4v tag seL4-17.0.0, Isabelle2025-2) — what is proved per architecture and configuration (C functional correctness, fastpath, integrity, confidentiality, binary translation validation, capDL initialisation, MCS on RISC-V only), the refinement chain (abstract spec, Haskell-derived design spec, C via the C parser and AutoCorres, binary via graph-refine), assumptions and gaps (boot code, assembly, caches/TLB, DMA, timing channels, SMP, VT-x, SMMU, debug builds), configs/*_verified.cmake and building a kernel the proofs cover, Microkit SDK kernels, the l4v layout and running the proofs, and proofs around the kernel (capDL, CAmkES, Microkit/Viper, Pancake, LionsOS, time protection). Load before claiming a system is "verified", choosing a kernel configuration for assurance, reading or extending the proofs, or comparing seL4's guarantees with other kernels.
---

# seL4 verification: what is proved, for which build, under which assumptions

Pinned (checked 30 Nov 2026): l4v tag **seL4-17.0.0** (commit 12c300e) with seL4 **17.0.0** (62e345c), as recorded
in `verification-manifest: 17.0.0.xml` (repository at 76f01ba). That manifest pins Isabelle as the `seL4/isabelle`
tag **Isabelle2025-2** (l4v's CI uses its branch `ts-2025-2`), HOL4 ab03cec and graph-refine 33d94bb.
Words: **proved** = a machine-checked theorem exists at these pins (Isabelle/HOL; binary correctness also rests on
HOL4 and SMT solvers). **(checked: …)** = we read that file, theorem or CI log ourselves: a source check, not a proof.
**Verified configuration** = seL4's name for a `configs/*_verified.cmake` build recipe; the file is not a theorem.
No Isabelle session was run for this skill; run times are quoted from l4v's CI logs and marked "CI". Citations:
`l4v:`, `seL4:`, `docs:` (docs.sel4.systems sources), `microkit:`, `graph-refine:` paths, or library ids:
`sel4-l4v-proofs`, `sel4-source`, `sel4-docs-source`, `sel4-graph-refine-source`, `sel4-verification-manifest`,
`sel4-microkit-source`, `sel4-capdl-source`, `sel4-camkes-tool-source` and the papers in the last section.
Related: **sel4** (kernel API and configuration options), **sel4-userland**, **sel4-microkit**, **sel4-sddf**.

## What is proved at 17.0.0

| `L4V_ARCH` (kernel) | C functional correctness | fastpath covered | integrity | confidentiality | binary | capDL / sys-init |
|---|---|---|---|---|---|---|
| `ARM`: Armv7-A, EL1, no FPU | proved | yes | proved | proved | proved | proved (model level) |
| `ARM_HYP`: Armv7-A, EL2 | proved | yes | — | — | — | not linked (no `DRefine`) |
| `AARCH64`: Armv8-A, EL2, FPU, VCPUs | proved | yes | proved | proved (Aug 2026) | — | — |
| `RISCV64`: Sv39, no FPU | proved | **no** | proved | proved | proved | — |
| `X64`: no VT-x/VT-d, FPU | proved | **no** | — | — | — | — |
| `RISCV64` + MCS (`hifive`) | proved, l4v branch `rt` | **no** | — | — | — | — |
| `ARM` / `AARCH64` + MCS | in progress | — | — | — | — | — |

- Sources: `l4v: run_tests:36-82` (sessions removed per arch, with dependants); per-arch proof directories (checked);
  the theorems below; `seL4: CAVEATS.md`; `docs: projects/sel4/verified-configurations.md`.
- Fastpath: `seL4_fastpath_refinement` exists for ARM, ARM_HYP, AARCH64; for RISCV64 and X64 it is commented out and
  `refinement2_both` assumes `fp = False` ("FIXME: fastpath", `l4v: proof/crefine/RISCV64/Refine_C.thy:908,999-1014`,
  same in X64); "the fastpath is not verified for MCS" (`seL4: CHANGES.md:117`). The C-level confidentiality automaton
  has no fastpath entry (`kernelEntry_C_if` ignores `fp`: `l4v: proof/infoflow/refine/ADT_IF_Refine_C.thy:161`).
- AArch64 confidentiality: `InfoFlowC` exists and passes for AARCH64 (checked: tag; CI log of 28 Nov 2026), the docs
  page lists it, sel4.systems news of 24 Aug 2026 announces it. Stale: `seL4: CAVEATS.md` ("Confidentiality and
  non-interference proofs for AArch64 … are in progress") and the website FAQ ("For 64-bit Arm v8 and x86 there are
  functional-correctness proofs to C code").
- RISCV64 binary: `SimplExportAndRefine` is kept, the config sets `KernelBinaryVerificationBuild`, CAVEATS names "the
  binary verification tool chain for seL4 for AArch32 or RISC-V"; the docs page's RISCV64 list omits it.
- capDL: only ARM links the capDL spec to the kernel (`DRefine`); ARM_HYP's `DSpec`/`SysInit` runs (CI log) do not.
- MCS: CAVEATS lists "RISC-V MCS: 64-bit only, no FPU, no fast path … Platforms: `hifive`" (16.0.0:
  `seL4: CHANGES.md:351`). The proof lives on l4v branch `rt`, pinned by `verification-manifest: mcs.xml` with its own
  seL4 commit (c98d70a on 30 Nov 2026), not by the release manifest. ARM/AARCH64 MCS "are in progress" (docs page,
  lines 80-82); the sel4.systems roadmap (read 30 Nov 2026) gives AArch64 "Q3/27".
- Proved for nobody: SMP, SMMU/IOMMU, x86 VT-x, AArch64 at EL1, AArch32 with FPU, debug or benchmark kernels.

## What the main theorems say

- **Functional correctness**, `seL4_refinement: ADT_C uop ⊑ ADT_A uop` (`l4v: proof/crefine/<ARCH>/Refine_C.thy`):
  every behaviour of the C kernel (Simpl semantics of `kernel_all.c_pp`) is one the abstract spec allows, which rules
  out "standard C implementation defects such as buffer overruns or NULL pointer dereferences" (`seL4: CAVEATS.md`).
  `ADT_FP_C` enters through the fastpath (`kernel_call_C True`, `l4v: proof/crefine/ARM/ADT_C.thy:1533-1542`).
- **Integrity and authority confinement** (`Access`, top theory `Syscall_AC`): relative to an access policy that the
  capability state refines (`pas_refined`), nothing is written without write authority and authority spreads only as
  caps allow (`l4v: proof/access-control/README.md`; sel4-itp11-sewell).
- **Confidentiality** (`InfoFlow`, then `InfoFlowC`): intransitive noninterference between partitions (scheduling
  domains), proved on the abstract spec and carried to C by refinement (`xnonleakage_C`,
  `l4v: proof/infoflow/refine/Noninterference_Refinement.thy:404`). It uses the deterministic instance
  `Deterministic_A` (`l4v: spec/abstract/README.md:55-60`) because "In order to be preserved by refinement, our
  information flow security formulation tolerates no user-visible nondeterminism" (sel4-sp13-murray, PDF p.11).
  The locale (`l4v: proof/infoflow/ADT_IF.thy:1639-1685`) assumes a well-formed policy with distinct domains and
  `domain_sep_inv False`: no domain cap, no IRQControl or IRQHandler caps, "non-timer IRQs are off permanently"
  (`l4v: proof/access-control/DomainSepInv.thy:13-34`). Drivers that take interrupts are outside it as stated.
- **Binary correctness** (ARM, RISCV64): a compiled `kernel.elf` refines the C semantics, established per binary by
  translation validation (sel4-pldi13-sewell). Compiler and linker leave the trusted base only for a binary that went
  through the check, built "with the correct compiler settings" (sel4.systems assumptions page).
- Also: `RefineOrphanage` ("the kernel does not orphan threads", all arches) and `Bisim` (a static seL4 with 1-level
  CSpaces and only notifications is bisimilar to a separation kernel) (`l4v: proof/ROOT`, `proof/bisim/README.md`).

## The refinement chain, and why it is built this way

1. **Abstract spec** `ASpec` (`l4v: spec/abstract`): nondeterministic monadic HOL saying what each system call does,
   not how. Integrity and confidentiality are proved at this level and reach C through refinement
   (`l4v: proof/infoflow/README.md`), far cheaper than proving them on C.
2. **Executable design spec** `ExecSpec` (`l4v: spec/design`, top `callKernel` in `API_H`), generated from "the
   Haskell prototype of seL4" (`l4v: README.md:107-109`) by `tools/haskell-translator` (python3 and
   `cpp -traditional-cpp`). Today the model is "only useful as documentation and as intermediate artefact in the seL4
   correctness proof" (`l4v: spec/haskell/README.md:27-30`); dropping it is a listed plan
   (`l4v: docs/plans/the-matrix.md:96`). `Refine` proves abstract ⇐ design.
3. **C** (`CKernel`, `CSpec`): l4v configures seL4 from the `_verified.cmake` file with gcc (`gcc.cmake`), runs
   `ninja kernel_all_pp_wrapper` and copies the preprocessed file to `kernel_all.c_pp`
   (`l4v: spec/cspec/c/kernel.mk:29,94-95,120`). The StrictC parser turns it into Simpl with Tuch's byte-level memory
   model (sel4-popl07-tuch). It rejects address-of locals, floats, side effects in expressions, `goto`, switch
   fall-through, varargs, `static` locals, most function pointers (`l4v: tools/c-parser/README.md:124-137`).
4. **C refinement** `CRefine`: design ⇐ C in the `ccorres` framework with `ctac` automation; AutoCorres 1
   (sel4-pldi14-greenaway; its README points new work to AutoCorres2 on the AFP) bridges some parts
   (`l4v: proof/crefine/lib/AutoCorres_C.thy`, `proof/crefine/<ARCH>/VSpace_C.thy`). The `AutoCorresSEL4` session is
   only a test "to see if we can parse all of seL4" (`l4v: tools/autocorres/test-seL4/TestSEL4.thy`).
5. **Binary**: `SimplExport` writes the C semantics as SydTV-GL graphs, `SimplExportAndRefine` proves the export
   refines them, a HOL4 decompiler lifts `kernel.elf` into the same language, and graph-refine checks the refinement
   with SMT solvers (`l4v: proof/asmrefine/README.md`). In `graph-refine: seL4-example/` (checked): `-O1` by default
   (configs: `-O2`); on ARM the decompiler ignores `restore_user_context` and both `c_handle_fastpath_*`; a run
   "typically takes around 10 hours"; the full report is "disabled for now, too expensive". l4v CI runs only the
   Isabelle half; the `-O` level behind the 17.0.0 binary claim and per-release SMT runs are (unconfirmed).

The price of layering: any change to the verified C input needs re-proof. seL4 CI preprocesses every push for each
architecture's verified configuration (and RISCV64 MCS) and deploys a new verification manifest only when that input
is unchanged; otherwise the proofs are updated first (`seL4: .github/workflows/preprocess-deploy.yml`).

## Assumptions and gaps

"This proof covers the functional behaviour of the C code of the kernel. It does not cover machine code, compiler,
linker, boot code, cache or TLB management." (`seL4: CAVEATS.md`). The sel4.systems page "What the Proofs Assume"
(https://sel4.systems/Verification/assumptions.html, read 30 Nov 2026) and the sources add:

- **Boot code** ("about 1,200 lines") is an axiom at every level: `akernel_init_invs` (`KernelInit_AI.thy`),
  `init_refinement` and `ckernel_init_*` (`KernelInit_R.thy`), `init_refinement_C`: "Currently, we assume correctness
  of the init code." (`l4v: proof/crefine/<ARCH>/Init_C.thy`).
- **Assembly** ("about 340 lines of ARM assembly … similar amount for other architectures"), the **hardware**, and
  the **machine interface**: caches, cache colouring, TLB maintenance and register switching are abstracted, most
  operations "left non-deterministic" (`l4v: spec/machine/README.md`); the hardware must not contain "more registers
  than are captured by the formal model" (`seL4: CAVEATS.md`, Register Sets).
- **The kernel's own memory accesses** rest on proved conditions whose completeness is not machine-checked: "there
  is potential for human error" (assumptions page).
- **DMA**: no device may write memory the kernel uses; drivers of DMA devices must be trusted or verified;
  "IOMMU/SMMU is not supported by verified configurations in seL4 yet" (`seL4: CAVEATS.md`).
- **Timing**: confidentiality "covers all in-kernel storage channels but does not cover timing channels".
- **SMP**: "currently without formal verification", and "not expected to satisfy strong intransitive
  non-interference" (`seL4: CAVEATS.md`); static multikernel verification is on the roadmap for "Q3/28".
- **Never in a verified configuration**: "address translation for devices (System MMU or IOMMU),
  debug/profiling/printing interfaces, or the kernel startup at boot" (`docs: …/verified-configurations.md:76-78`).
- **Trusted tools**: HOL's consistency and Isabelle's checker; for the binary step also SONOLAR, Z3 and HOL4, and
  "Z3 and SONOLAR do not provide the same level of assurance as Isabelle/HOL and HOL4" (assumptions page).

Real bugs live here: 17.0.0 fixed issues that "affect verified configurations", "outside the scope of what the proofs
guarantee" (`seL4: CHANGES.md:39-41`): Arm hyp registers, x86 entry flags, I-cache flushes, stale TLB, ASID reuse.

## Verified configurations: building a kernel the proofs cover

41 files in `seL4: configs/` (checked): `ARM_verified` (imx6, Sabre Lite) + 9 platforms + `ARM_MCS`;
`ARM_HYP_verified` (tk1) + `exynos5`, `exynos5410`; `AARCH64_verified` (tx2) + 14 platforms + `AARCH64_MCS`;
`RISCV64_verified` (hifive) + 8 platforms + `RISCV64_MCS`; `X64_verified` (pc99). l4v loads
`configs/${L4V_ARCH}[_${L4V_FEATURES}][_${L4V_PLAT}]_verified.cmake` (`l4v: spec/cspec/c/kernel.mk:29`;
`l4v: docs/platform-branches.md` shows platform before features, wrongly). All set `KernelVerificationBuild ON`,
`KernelMaxNumNodes 1`, `-O2`, `KernelPrinting OFF`, `KernelBenchmarks none`, `KernelDangerousCodeInjection OFF`,
`KernelFastpath ON`, `KernelNumDomains 16`; RISCV64 and X64 a 19-bit root CNode (`seL4: configs/include/`). Also:

| | ARM / ARM_HYP | AARCH64 | RISCV64 | X64 |
|---|---|---|---|---|
| mode | `aarch32` / `arm_hyp` | `aarch64`, `KernelArmHypervisorSupport ON` | `riscv64`, `KernelPTLevels 3` | `x86_64` |
| FPU | `KernelAArch32FPUEnableContextSwitch OFF` | on | `KernelRiscvExtF`, `KernelRiscvExtD` OFF | on |
| binary-verification build | ON, `KernelOptimisationCloneFunctions OFF` | — | ON, clone functions OFF | — |
| other | `IPCBufferLocation threadID_register` | `ArmSMMU OFF`, `AllowSMCCalls ON` | `Clz`/`CtzNoBuiltin ON` | `FSGSBase inst` |

MCS variants add `KernelIsMCS ON` and `KernelStaticMaxPeriodUs` of one hour. Build one (code read, not run):

```sh
mkdir build && cd build
cmake -P ../seL4/configs/RISCV64_verified.cmake   # cmake -G Ninja -C <file>, ninja kernel.elf, kernel_all_pp_wrapper
```

(`seL4: tools/helpers.cmake:668-689`; the docs page's `cmake -P ../config/ARM_verified.cmake` has a typo.) Rules:

1. Use the file for your architecture and platform unchanged. "The proofs are generally sensitive to changes in
   configuration parameters"; robust ones include "the number of domains `NUM_DOMAINS`, and the domain schedule"; "If
   in doubt, edit the corresponding `_verified` config files and re-run the proofs" (`seL4: CAVEATS.md`).
2. `KernelVerificationBuild ON` is necessary, not sufficient: "Enabling this option does NOT imply you are using a
   verified kernel" (`seL4: config.cmake:216-222`). It rules out `KernelDebugBuild`, benchmarks and similar options.
3. Fastpath on RISCV64, X64 and MCS: the files enable it, the theorems exclude it. 17.0.0 lists a RISC-V/x86 fastpath
   ASID bug as affecting builds "with fastpath enabled, but not verified configurations (the fastpath is not verified
   on RISC-V and x64)" (`seL4: CHANGES.md:155-159`), yet `RISCV64_verified.cmake` compiles that fastpath in. For full
   coverage build with `-DKernelFastpath=OFF` and re-run the proofs (our inference).
4. Compiler: l4v preprocesses with gcc cross compilers (`l4v: spec/cspec/c/kernel.mk:44-60`). Ship a gcc build, and
   diff its `kernel_all_pp.c` with l4v's `kernel_all.c_pp` ignoring `#` lines as graph-refine does
   (`graph-refine: seL4-example/Makefile:106-107`). Whether a clang build gives the same input is (unconfirmed).
5. Memory-map changes go to l4v as `spec/cspec/c/overlays/<ARCH>/overlay.dts` (`l4v: …/overlays/README.md`; no X64).
6. Not in l4v's weekly CI (checked: `l4v: .github/workflows/weekly-clean.yml`): `ARM_imx8mm` (it forces FPU context
   switching ON although AArch32 proofs are no-FPU; `platform-branches.md` calls that branch "currently broken"),
   `AARCH64_bcm2712`, `AARCH64_stm32mp2`, `AARCH64_ultra96v2`, `RISCV64_rocketchip`: run them with `L4V_PLAT` first.
7. Kernel theorems say nothing about root task, initialiser, drivers or VMMs; integrity and confidentiality hold for a
   system only if its capability distribution meets the policy assumptions.

## Microkit and MCS kernels

- Microkit 2.4.0 builds every SDK kernel with `KernelIsMCS` (`microkit: build_sdk.py:46-47`); `release` adds nothing.
  The SDK's `board/hifive_p550/release/include/kernel/gen_config.h` (checked) has MCS, F and D extensions, fastpath, no
  binary-verification build; there is no `hifive` board. No SDK kernel matches a proved configuration.
- The manual: "making a *release* build of a Microkit system does not imply that the seL4 kernel being used is
  verified"; MCS is "scheduled to complete for RISC-V in 2026 and AArch64 in 2027"
  (`microkit: docs/manual.md:466-478`). At 17.0.0 the RISC-V part is done, for `RISCV64_MCS_verified` only.
- `KernelSignalFastpath` (MCS) requires `NOT KernelVerificationBuild` (`seL4: config.cmake:189-192`); Microkit's
  `benchmark` configuration turns it on.
- sel4.systems/tools (read 30 Nov 2026): Microkit is "For mixed-criticality scheduling (MCS) kernel configurations
  only"; use CAmkES when "verification requirements are not met by the kernel configurations supported by Microkit".

## The l4v repository at the tag

1,886 `.thy` files, 1.10 M lines; no `sorry` outside `tools/autocorres/experiments` and the Simpl user guide
(checked). `l4v: ROOTS` lists the `ROOT` files that define the sessions; arch-specific theories live in `$L4V_ARCH/`.

| path | sessions | content |
|---|---|---|
| `spec/abstract` | `ASpec` | abstract spec: read this to learn what the kernel does |
| `spec/haskell` → `spec/design` | `HaskellKernel` (test), `ExecSpec` | Haskell model (GHC 9.2.8, stack); generated spec |
| `spec/machine`, `spec/cspec` | `CKernel`, `CSpec` | machine interface; C semantics of `kernel_all.c_pp` |
| `spec/capDL`, `sep-abstract`, `take-grant` | `DSpec`, `ASepSpec`, `TakeGrant` | capDL; separation kernel; take-grant (unlinked) |
| `proof/invariant-abstract` | `AInvs` | invariants of the abstract spec |
| `proof/refine`, `proof/crefine` | `Refine`, `RefineOrphanage`, `CRefine` | abstract ⇐ design ⇐ C; top theorems in `Refine_C` |
| `proof/access-control`, `proof/infoflow` | `Access`, `InfoFlow`, `InfoFlowC` | integrity; noninterference, then for C |
| `proof/asmrefine` | `SimplExport`, `SimplExportAndRefine` | Isabelle half of binary verification |
| `proof/drefine`, `dpolicy`, `sep-capDL`, `capDL-api` | `DRefine`, `DPolicy`, `SepDSpec`, `DSpecProofs` | capDL links |
| `proof/bisim`, `sys-init`, `camkes` | `Bisim`, `SysInit`, `Camkes*` | separation-kernel bisimulation; initialiser; CAmkES |
| `lib`, `tools` | `Lib`, `Monads`, `CParser`, `AutoCorres`, `AsmRefine` | monads, `wp`, `crunch`, `corres`; tools |

## Running the proofs

```sh
repo init -u https://github.com/seL4/verification-manifest.git -m 17.0.0.xml && repo sync
cd l4v && mkdir -p ~/.isabelle/etc && cp -i misc/etc/settings ~/.isabelle/etc/settings
./isabelle/bin/isabelle components -a && ./isabelle/bin/isabelle build -bv HOL   # Poly/ML, JDK, Scala; sanity
L4V_ARCH=RISCV64 ./run_tests ASpec            # smallest session with generated input
L4V_ARCH=ARM ./run_tests                      # every ARM session (ARM excludes nothing)
./isabelle/bin/isabelle jedit -d . -R AInvs   # browse the proofs above ASpec
```

(`l4v: docs/setup.md:144-191`, `l4v: README.md:134-189`; read, not run, for this skill.)

- Use the release manifest: `default.xml` is the latest proof-checked combination and moves with CI, `devel.xml`
  follows branches, `mcs.xml` is the `rt` branch. Isabelle changes between releases (14.0.0–16.0.0 pin
  `Isabelle2025`); `l4v: docs/setup.md:211-212` still suggests "the official Isabelle2022 release bundle" (stale).
- `ASpec`, `ExecSpec`, `CKernel` and everything above them need generated inputs: use `run_tests` or `make <session>`,
  not bare `isabelle build` (`l4v: README.md:149-165`). `ASpec` runs `git rev-parse` (`l4v: spec/Makefile:46-54`).
- `run_tests` passes the arch's exclusions as `-r`; add `-x T` (T only) or `-r T` (T and dependants)
  (`l4v: misc/regression/run_tests.py:477-480`). Environment: `L4V_FEATURES=MCS` (branch `rt`), `L4V_PLAT` (a config
  suffix such as `exynos5`, `tqma`), `INPUT_NUM_DOMAINS`. `QUICK_AND_DIRTY=1` runs AInvs, Refine and CRefine in
  `quick_and_dirty` mode: a smoke test, never a check (`l4v: run_tests:27-31`).
- Tools: python3 with the seL4 build deps, cmake, ninja, dtc, `cpp`, git, perl; C sessions add a gcc cross compiler
  (host gcc for X64) and MLton (`l4v: tools/c-parser/globalmakevars:18`); stack only for `HaskellKernel`. "The proofs
  work well on Intel and Apple Silicon Macs" (`l4v: docs/setup.md:60`).
- Memory, quoted: "Almost all proofs … should work within 4GB of RAM. Proofs involving the C refinement, will usually
  need the 64bit mode of polyml and about 16GB of RAM"; "up to about 8 cores are useful" (`l4v: README.md:124-132`).
  The settings cap the ML heap at 10 GB and the build JVM at `-Xmx6096m` (`l4v: misc/etc/settings:25,30`).

CI: l4v weekly from-scratch run of 28 Nov 2026 (master ed98dc5, the tag plus a few commits; Isabelle `ts-2025-2`;
arm64 Linux runners; `--scale-timeouts 1.5`). Wall / CPU / peak PSS of the process tree incl. the JVM
(`l4v: misc/regression/memusage.py`); ARM_HYP's job took 2 h 50 min for 45 tests. Nothing was measured elsewhere:

| session | ARM | AARCH64 | RISCV64 | X64 |
|---|---|---|---|---|
| `isabelle` (HOL, Word_Lib) | 3:45 / 15:08 / 11.1 GB | 3:42 / 14:46 / 11.7 GB | 3:45 / 15:09 / 10.3 GB | 3:48 / 15:13 / 10.1 GB |
| `ASpec` | 1:34 / 3:15 / 8.1 GB | 2:03 / 4:05 / 9.6 GB | 1:29 / 3:07 / 7.5 GB | 1:54 / 3:41 / 8.3 GB |
| `AInvs` | 7:09 / 37:07 / 23.6 GB | 8:00 / 43:47 / 29.3 GB | 5:49 / 32:36 / 17.7 GB | 7:29 / 39:53 / 22.1 GB |
| `Refine` | 14:02 / 1:10:29 / 29.2 GB | 17:05 / 1:24:52 / 29.1 GB | 13:28 / 1:07:00 / 29.8 GB | 17:35 / 1:25:23 / 27.3 GB |
| `CRefine` | 24:43 / 2:21:32 / 29.5 GB | 46:19 / 4:05:51 / 29.2 GB | 24:54 / 2:18:25 / 29.5 GB | 44:37 / 3:45:16 / 30.8 GB |
| `InfoFlowC` | 6:52 / 18:54 / 12.8 GB | 10:03 / 33:08 / 20.9 GB | 7:55 / 28:29 / 11.5 GB | — |
| `SimplExportAndRefine` | 24:45 / 2:21:17 / 18.6 GB | — | 19:50 / 1:55:28 / 16.0 GB | — |
| whole job (log span, tests) | 3 h 17 min, 55 | 2 h 47 min, 37 | 2 h 18 min, 43 | 2 h 20 min, 37 |

Peaks show what Isabelle takes when memory is plentiful; the README's 16 GB is the documented need. Laptop times are
not known (expect several times the CI wall time; unconfirmed).

## Proof work around the kernel

- **capDL and system initialisation** (ARM): `DRefine` shows the capDL spec (protection state only) abstracts the
  abstract spec, `DPolicy` links it to access policies, and `SysInit` proves that an initialiser algorithm reaches the
  state a capDL spec describes (`l4v: sys-init/README.md`; sel4-icfem13-boyton). This is "model-level functional
  correctness" (docs page, line 103): neither the C `capdl-loader-app` nor Microkit 2.x's Rust initialiser is proved.
- **CAmkES**: `CamkesAdlSpec` gives the ADL a semantics over `Access`; `CamkesCdlRefine` relates assemblies to capDL.
  camkes-tool's `CAmkESCapDLVerification` (OFF by default, needs `CAmkESCapDLStaticAlloc`) generates per-system proofs
  that the capDL "conforms to the expected integrity policy of the component assembly": AArch32, basic features and
  connectors only (`camkes-tool: camkes.cmake`, `cdl-refine-tests/README.md`). `CamkesGlueProofs` are
  `quick_and_dirty` at the tag (`l4v: camkes/ROOT:83-84`); l4v master deleted them on 27 Nov 2026 (ed98dc5).
- **Microkit**: `--viper-output DIR` writes `DIR/<pd>.vpr`, Viper macros describing one PD's capabilities by slot
  (`pansel4_has_endpoint_cap`, …), channels (`mk_is_ppcall_target`, …) and mappings (`mem_readable`, …);
  experimental, "the exact format may change" (`microkit: docs/manual.md:546-549`, `tool/microkit/src/viper.rs`).
  sel4-microkit-verification24-weibel (verified libmicrokit, capDL mapping) is about Microkit 1.x.
- **Pancake**: "Low-level, imperative language with a verified compiler, designed for implementing verifiable device
  drivers and other OS code" (sel4.systems/tools); sel4-pancake-plos23-pohjola, sel4-pancake-drivers25-zhao,
  sel4-pancake-viper-plos26-tyler (the Viper route the `pansel4_` names suggest; our inference). The sDDF design
  report sets "the context for the *Pancake* project" and model-checks the signalling protocol
  (`sddf: docs/design/design.tex`). sDDF 0.7.0 and LionsOS 0.4.0 contain no Pancake sources (checked).
- **LionsOS** is "designed to be formally verifiable"; "LionsOS and its verification story are under active research
  and development" (`lionsos: README.md`). No system-level proof exists; it runs on the Microkit MCS kernel.
- **Time protection** (sel4-eurosys19-ge, sel4-hotos19-heiser; status 2026: sel4-isabelle26-sison) is research on
  l4v branch `experimental-timeprot` (`verification-manifest: timeprot.xml`, Isabelle `ts-2021-1`), not in 17.0.0.

## Saying it right

True, with its conditions: "seL4 17.0.0 built from `configs/AARCH64_verified.cmake` is proved to implement its
abstract specification and to enforce integrity and confidentiality, under the documented assumptions; AArch64 has no
binary-level proof." Claims to correct:

| claim | correction |
|---|---|
| "Microkit systems are verified" | SDK kernels are MCS builds matching no proved config; monitor, initialiser, PDs unproved |
| "MCS is verified on Arm" | RISC-V only (functional correctness, `hifive`, no FPU, no fastpath); AArch64 due Q3/27 |
| "the debug kernel is verified" | `KernelDebugBuild` needs `KernelVerificationBuild OFF`; verified configs print nothing |
| "SMP / multicore seL4 is verified" | nothing proved; CAVEATS does not even expect SMP noninterference |
| "hypervisor mode is unverified" | AArch64 proofs are for EL2 with VCPUs and FPU; ARM_HYP: functional correctness only |
| "verified, so no side channels" | storage channels only; timing channels are explicitly excluded |
| "the confidentiality proof covers my system" | it assumes domain partitioning and no user-level interrupts |
| "CAmkES / LionsOS systems are verified" | only generated capDL policy proofs for basic AArch32 CAmkES; LionsOS has none |
| "certified like other kernels" | CC or DO-178 certificates are evaluation evidence, not code proofs; L4Re is not seL4 |

## Pitfalls

- Trusting CAVEATS.md or the website FAQ for AArch64, or the Microkit manual for RISC-V MCS: all lag the proofs.
- Taking `QUICK_AND_DIRTY`/`skip_proofs` runs or the `quick_and_dirty` CAmkES glue proofs as evidence.
- Assuming one platform's result covers another: rerun with `L4V_PLAT` for platforms CI does not run.
- Claiming binary verification for a kernel nobody ran graph-refine on, or at another `-O` level than checked.
- Reading CI peak memory (about 30 GB PSS) as a minimum, or CI wall times as laptop times.

## Where to look in the library

| question | ids (status from the references list) |
|---|---|
| short, current overview | sel4-whitepaper-heiser (rev. 1.4.1, 2026), sel4-ieee-reliability26-heiser, sel4-cacm18-klein |
| the full proof stack, method, cost | sel4-tocs14-klein (current; 2014 numbers, ARMv7 only); sel4-sosp09-klein (dated) |
| integrity; confidentiality | sel4-itp11-sewell; sel4-sp13-murray (current; since ported to RISC-V and AArch64) |
| C memory model; AutoCorres | sel4-popl07-tuch; sel4-pldi14-greenaway (dated: AutoCorres 1) |
| binary verification | sel4-pldi13-sewell (method current); sel4-graph-refine-source (README advice dated) |
| capDL initialiser; MCS design | sel4-icfem13-boyton (model level); sel4-eurosys18-lyons (current), sel4-lyons-phd18 (dated) |
| time protection | sel4-eurosys19-ge, sel4-hotos19-heiser, sel4-isabelle26-sison |
| Microkit, LionsOS, Pancake | sel4-microkit-verification24-weibel (dated), sel4-lionsos25-heiser, sel4-pancake-* |
| WCET; L4 lineage | sel4-rtas16-sewell (dated); sel4-tocs16-heiser (supersedes sel4-sosp13-elphinstone) |
| exact theorems, sessions, configs, CI | sel4-l4v-proofs, sel4-source, sel4-docs-source, sel4-verification-manifest |
