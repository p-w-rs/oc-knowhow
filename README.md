# oc-knowhow

Expert know-how for OpenCode agents, plus a reference library they can search and cite. Skills load only when a
task needs them; nothing changes how OpenCode itself works. macOS and Linux; the current OpenCode (2.4.5) and Pixi.

| Area | Skills | What agents get |
|---|---|---|
| Data science | `stats-inference`, `experiment-design`, `datasets`, `field-methods`, `arrow`, `polars` | Choosing and running analyses the current way (effect sizes with intervals, p-values as evidence not verdicts, resampling, mixed models, multiple comparisons, Bayesian options, what is outdated); ablations and whether model A really beats B (seeds, budgets, paired comparisons, aggregate metrics); building, splitting, auditing and documenting datasets; what differs between fields and their reporting standards. Apache Arrow (columnar memory, Parquet, IPC, Flight, the C Data Interface from C and Odin) and Polars (lazy queries, as-of joins for sensor data, streaming, GPU engine). Python through Pixi. |
| Figures and diagrams | `gnuplot`, `diagrams` | gnuplot 6 for 2D/3D, interactive and animated plots and more than three dimensions, with 12 tested example scripts; D2, Graphviz, Mermaid and TikZ for diagrams, with examples. Agents render and look at the result before showing it. |
| Machine learning | `ml-training`, `ml-data`, `ml-tuning`, `ml-qat`, `ml-deploy`, `gpu-kernels` | CUDA/ROCm environments and MLflow; data formats and loaders that keep GPUs busy (CPU-only, GPU, CPU+GPU); Leslie Smith's LR range test, 1cycle and regularization balance, batch size, optimizers (AdamW, SGD, Muon, SOAP; what fair benchmarks show), normalization, regularization, EMA/SWA, self-normalizing nets and implicit self-regularization; quantization-aware training (torchao, ModelOpt); evaluation metrics (COCO AP/AR by IoU, size and maxDets, TIDE error analysis, segmentation, tracking, calibration, ranking, generation); TensorRT 11 and Jetson deployment; Triton and CUDA/HIP kernels. |
| Tensor compilers and tensor networks | `tensor-compilers`, `tvm`, `tvm-tensorir`, `tvm-relax`, `tvm-tirx`, `tvm-backends`, `tinygrad`, `tinygrad-backends`, `stablehlo`, `xla`, `iree`, `tensor-compiler-research`, `tensor-networks`, `itensor` | How deep-learning compilers work inside, at the level of their source code, and why they are built that way: Apache TVM 0.27 (tvm-ffi, IR and passes, TVMScript, schedulable TensorIR with schedule primitives, MetaSchedule and dlight, Relax and its VM, TIRx and the tile language, code generation for CPU, CUDA, Metal, ROCm, Vulkan and WebGPU, the runtime), tinygrad as it is today (UOps and rewrite rules, scheduling and fusion, kernel optimization and BEAM search, renderers, HCQ runtimes), and StableHLO (the spec, VHLO compatibility, the dialect, the interpreter) with the compilers that consume it, XLA and IREE. The research frontier (12 papers from 2023–2026 on tile IRs and layout algebras, fusion, low precision, sparsity, compute–communication overlap and CUDA graphs, and what today's compilers already implement). Tensor networks from first principles (decompositions, canonical forms, DMRG, contraction planning, symmetries, differentiation, machine-learning uses, what a successor system needs) and the ITensor library (Julia and C++, its internals and its rewrite). Tested examples in Python and Julia in a Pixi workspace (`examples/compilers`); the pinned source trees are in the library. |
| seL4 | `sel4`, `sel4-microkit`, `sel4-sddf`, `sel4-userland`, `sel4-verification` | The seL4 microkernel 17.0.0 at the level of its source, with the reasons behind its design: capabilities and CSpaces, Untyped_Retype, IPC and notifications, faults, MCS scheduling contexts and domains, interrupts, virtual memory, boot, configuration and the API changes since 13.0. Microkit 2.4 systems (protection domains, channels, the system description and the tool's checks, the monitor, Rust protection domains); drivers and systems with sDDF 0.7, LionsOS 0.4 and libvmm 0.2; the CMake build, sel4runtime, seL4_libs, sel4test, capDL, CAmkES and rust-sel4; and what the proofs cover, for which configuration and under which assumptions. Tested examples build with clang and lld from conda-forge and boot in QEMU on aarch64, riscv64 and x86_64 (`examples/sel4`); the kernel, its manual and proofs, Microkit, sDDF and LionsOS sources and the papers are in the library. |
| Odin | `odin`, `odin-performance`, `odin-targets` | The language and compiler at expert level, core and vendor packages, C interop and testing; allocators and memory strategies, data-oriented design, SIMD and profiling; embedded (freestanding) and WebAssembly targets. The library holds the Odin core and vendor source, searchable by procedure and type. |
| Jai | `jai`, `jai-metaprogramming`, `jai-systems`, `jai-modules` | Jai (closed beta) as written today, validated with beta 0.2.032: the language and compiler, the C, C++ and Odin habits that are wrong in Jai, how to recognize and update older Jai code, and how to probe the language to learn it; compile-time execution, polymorphism, `#insert`, macros and `for_expansion`, type info, build metaprograms and the Compiler module; the context, memory by lifetime and size (arenas, slot pools with generational handles, heaps), allocators, temporary storage, caches measured on three machines (false sharing and padding, locality, struct-of-arrays, alignment, allocator speed), performance, profiling, threads and debugging; the bundled modules, writing modules, C interop and bindings, platforms. 174 tested examples, run with your installed compiler (`pixi run jai-examples`), plus a cache and allocator benchmark suite. Your installed compiler's lessons, module source and changelog are indexed on your computer only (see below). |
| Robotics | `zenoh`, `zenoh-ros2`, `mcap`, `rerun`, `robot-serialization`, `dora`, `robot-math`, `mcu-tooling`, `mujoco`, `genesis`, `isaac-sim`, `opencv` | Zenoh pub/sub, queries, routers, security, shared memory and zenoh-pico (incl. serial); bridging Zenoh and ROS 2 (rmw_zenoh, zenoh-bridge-ros2dds); recording and reading MCAP logs; visualizing with Rerun; FlatBuffers and Protobuf messages over Zenoh and in MCAP; dora-rs dataflows; robot math (Eigen, Sophus/manif, GTSAM, Ceres, KISS-ICP, small_gicp); microcontroller tooling (probe-rs, Renode, pico-sdk, ESP-IDF) with ready-to-flash zenoh-pico firmware; simulation with MuJoCo (MJCF, MjSpec, MJX/Warp), Genesis and Isaac Sim/Isaac Lab; OpenCV for calibration, multi-view geometry, features, tracking, video and DNN. |
| C libraries | `c-platform`, `c-networking`, `c-crypto`, `c-data`, `c-gamedev`, `c-perf` | SDL3, sokol and clay; ENet, librg and zpl; Monocypher and libsodium (incl. encrypting ENet); yyjson, xxHash, zstd and lz4; flecs, Jolt Physics, meshoptimizer, ufbx and cgltf; Tracy, mimalloc and rpmalloc. From C and from Odin, with their source in the library. |
| Reference library | tools `library_catalog`, `library_search`, `library_read` | Ground truth from books, papers, manuals, standards and library source code, with page, section or file:line citations and each source's status (current, dated, superseded). |

## The reference library

Everything stays on your computer; nothing is included in the plugin, its releases or exports.

- **Free references**: the plugin lists about 400 freely available sources (statistics, causal inference, ML training,
  optimizers, quantization and evaluation, dataset documentation, reporting guidelines, measurement uncertainty,
  visualization, the gnuplot 6 manual and its official demo scripts, TikZ, the source code of the libraries and tools
  the skills cover, including TVM, tinygrad, StableHLO, XLA, IREE and JAX at the versions the tensor-compiler skills
  were validated with, ITensor, TensorKit and the contraction planners, the seL4 kernel, its manual and Isabelle proofs,
  Microkit, sDDF and LionsOS, and the papers and MLIR documentation behind them). **Settings → Know-how → Download free
  references** fetches them to your computer and indexes them; sources a publisher only offers online are listed as
  links. See `references.json`. After that first download, new references and new pinned versions (when a release
  updates `references.json`) are downloaded in the background at startup and hourly; a failed one is retried after 1
  hour, 4 hours, then daily. Turn this off with **Keep downloaded references up to date**. Problems are listed on the
  settings page and in `~/.local/share/oc-knowhow/warnings.log`.
- **Your own folders**: add folders of PDFs, web pages, Markdown, notebooks or Office files (Settings, or
  `pixi run library add ~/Documents/my-library`). An optional `catalog.json` in the folder describes each file for
  agents:
  ```json
  { "sources": [ { "file": "books/old-stats.pdf", "title": "Old Statistics Text", "year": 1998,
                   "status": "dated", "note": "stepwise selection is outdated", "fields": ["statistics"],
                   "useFor": "classic tests", "skip": false } ] }
  ```
- Sources are converted for agents, not people: running headers and page numbers removed, sections following the
  bookmarks or headings with page ranges, gnuplot's manual split per topic and every demo indexed by what it draws.
  Search combines keywords with meaning-based ranking (the same one-time ~290 MB engine as oc-enhance; shared if
  oc-enhance already downloaded it). Its ONNX Runtime comes from Microsoft's own Python wheel on PyPI, since Microsoft
  removed the ONNX Runtime repository and its release downloads from GitHub in November 2026.
- A catalog entry can also turn a sub-folder (for example a cloned repository) into one source indexed like source
  code: `{ "file": "the-way-to-jai", "kind": "source-tree", "paths": ["book", "examples"], "extensions": [".jai"],
  "status": "dated" }`. Changes anywhere inside it are noticed. `paths` entries may be `*` patterns (`docs/*.md`,
  `**/ROOT`). Proof, specification and build files (`.thy`, `.lhs`, `.hs`, `.xml`, `.S`, `.ld`, `.mk`, `.toml`, `.yml`,
  `.json` and a few more) are indexed only when `extensions` lists them; an entry without a dot names whole files
  (`ROOT`, `Makefile`).
- **Jai (closed beta)**: the Jai beta may not be redistributed, so oc-knowhow ships none of it. If the compiler is
  unpacked at `~/jai/current` (or a folder set in Settings → Know-how → Jai, or `$OC_KNOWHOW_JAI`), its `how_to`
  lessons, module source, examples and CHANGELOG are indexed on this computer as `jai-how-to`, `jai-modules-src`,
  `jai-examples-src` and `jai-changelog`, labelled with the installed version. The Jai skills say which version they
  were validated with and tell agents to check the changelog when yours is newer. Agents may copy and adapt bundle
  code freely in your private work, but never into anything public. Community projects whose source is published
  (The Way to Jai, Jails, rluba's modules, Smári McCarthy's modules, Focus, forbear, …) are free references like the
  others; forbear is source-available (free to use, with a royalty above USD 100k revenue a year; see its LICENSE).
- OpenCode's read permissions apply to your folders and to the Jai folder.
- Agents get a one-line reminder to check the library before quoting or citing anything (exact wording, numbers,
  syntax), instead of relying on memory.

## In the terminal

The OpenCode TUI has the same view: type `/knowhow` (or pick it in the command palette,
Ctrl-P). It shows which skills agents get, the Jai compiler's folder, the reference library (downloading the free references, your folders, the index, meaning-based search) and recent problems. Secrets are typed into a masked field and go straight to the plugin,
as in the desktop app; the agent only learns that they are set. The desktop app is unchanged.

## Install

Requires the current [OpenCode](https://opencode.ai) (2.4.5; CLI or Desktop) and [Pixi](https://pixi.sh); macOS or Linux.

```sh
pixi exec git clone https://github.com/p-w-rs/oc-knowhow.git && cd oc-knowhow   # git from conda-forge
pixi run --locked install          # runs the tests, sets up its own tools, then installs a verified snapshot
```

OpenCode picks up the change by itself (or use `/reload`). Open **Settings → Know-how**, and click **Download free
references**; add your own folders there too. Agents use the skills when relevant; you can also ask, e.g. "use the
stats-inference skill".

```sh
pixi run --locked install-status   # what is installed, and whether its files are intact
pixi run --locked rollback         # back to the previous snapshot
pixi run --locked uninstall        # removes only this plugin's entry; settings and the library index stay
pixi run library status            # the library from a terminal (add, remove, download, sync, search)
```

Updating: `pixi exec git pull && pixi run --locked install`. Settings and the library index live in `~/.local/share/oc-knowhow`.

Its own tools: `bsdtar` (libarchive) unpacks downloaded archives, and `curl` is the second try for the few sites that
refuse Node's built-in download. Both are conda-forge packages installed with Pixi into
`~/.local/share/oc-knowhow/tools` (about 95 MB, once per version), so no system `tar`, `xz` or `curl` is needed. The
installer sets them up, and the plugin repairs them when OpenCode loads it; older versions are removed automatically.
Nothing is installed system-wide.

### Jai

Unpack the beta so that `~/jai/current` points to it (for example `~/jai/beta-0.2.032` and
`ln -sfn beta-0.2.032 ~/jai/current`; on macOS run the bundle's `macos_de-quarantine.sh` once, and answer the
Gatekeeper prompt with Open Anyway). Then:

```sh
pixi run jai-examples                              # compile and run every Jai example with your compiler
pixi run jai-examples -- --skill jai-systems       # one skill; --filter <name>, --list
pixi run jai-examples -- --remote <ssh-host>       # on another machine with ~/jai/current (Linux x86-64)
pixi run jails-build                               # build the Jails language server into ~/jai/tools/jails
pixi run jails-query -- def main.jai print         # go to definition (also symbols, sig, complete, wsym, diag)
pixi run versions                                  # pins with newer releases, and the installed Jai vs the validated one
```

With `--remote`, the examples are copied to `~/oc-validate/jai/<kit>` on that machine (`--kit <name>`; default `kit`)
and run there; the results stay there, in `<kit>/run` (`--work <dir>` also keeps a copy of the output on this computer).

OpenCode 2 does not run language servers, so Jails is used from the shell (`jails-query`); agents learn this in the
`jai` skill. `jai -version` and `jai -help` print only to a terminal.
Examples that open a window (marked `NEEDS-DISPLAY`) use the macOS session; on Linux they are built and run inside a
Pixi environment with a private headless X server (Xvfb with Mesa), so they need no desktop and no `-dev` packages.

### Tensor compilers and tensor networks

The tensor-compiler and tensor-network examples run in one Pixi workspace (`examples/compilers`) with five
environments: `tvm` (Apache TVM 0.27.0.post1 with apache-tvm-ffi 0.1.14.post0, the build TVM was compiled against:
newer tvm-ffi releases break IR serialization), `tinygrad` (tinygrad at a pinned master commit), `openxla` (JAX 0.12.1
and IREE 3.14), `tn` (numpy, scipy, opt_einsum and cotengra for the tensor-network and research-paper examples) and
`julia` (juliaup, for the ITensor examples: each Julia project in the examples pins its packages and records its Julia
version, which juliaup installs). They run from a copy in `~/.local/share/oc-knowhow/compiler-examples`, so an
installed snapshot stays unchanged; the first run installs the environments there (several GB), and Julia's and
juliaup's own files stay inside that copy too (never in `~/.julia`).

```sh
pixi run compiler-examples                                      # every example on this computer
pixi run compiler-examples -- --skill tvm-tensorir              # one skill; --filter <name>, --list
pixi run compiler-examples -- --remote <ssh-host>               # on another machine (for example one with an NVIDIA GPU)
```

With `--remote`, the examples are copied to `~/oc-validate/compilers/<kit>` on that machine (`--kit <name>`; default
`kit`) and run there with its Pixi; the results stay there, in `<kit>/run` (`--work <dir>` also keeps a copy of the
output on this computer).

Examples that need a Metal GPU, an NVIDIA GPU or clang say so in their first lines and are skipped elsewhere. They are
tested on an Apple silicon Mac (CPU and Metal) and on Linux x86-64 and aarch64 with NVIDIA GPUs from sm_87 to sm_120;
GPU code for AMD is only compiled so far.

### seL4

The seL4 examples run in one Pixi workspace (`examples/sel4`) with four environments: the default one (clang, lld and
the LLVM tools 23, GCC's runtime libraries for each Linux target, CMake, Ninja, and the Python modules seL4's build
scripts import), `qemu` (builds QEMU 11.1.3 from its release tarball, with user networking), `rust` (stable Rust 1.100
for rust-sel4 protection domains) and `sddf` (sdfgen, sDDF's system-description generator; on macOS it needs macOS 14 or
newer). They run from a copy in `~/.local/share/oc-knowhow/sel4-examples`; the first run installs the environments there
(about 4 GB), builds QEMU, downloads the Microkit 2.4.0 SDK and fetches the seL4 sources at the commits of the 17.0.0
release and sDDF 0.7.0 (another 0.5-1 GB), so nothing is installed on the system. Each example is a Makefile that builds
a system and boots it in QEMU once for every configuration it names (classic and MCS kernels on aarch64, riscv64 and
x86_64; Microkit's `qemu_virt_aarch64`, `qemu_virt_riscv64` and `x86_64_generic` boards) and passes when the console
shows what it expects. Your own systems go in `sel4-examples/mine/<name>/`, which runs never touch.

```sh
pixi run sel4-examples                                   # every example on this computer
pixi run sel4-examples -- --skill sel4-microkit          # one skill; --filter <name>, --config <configuration>, --list
pixi run sel4-examples -- --remote <ssh-host>            # on another machine
```

With `--remote`, the examples are copied to `~/oc-validate/sel4/<kit>` on that machine (`--kit <name>`; default `kit`)
and run there with its Pixi; the results stay there, in `<kit>/run` (`--work <dir>` also keeps a copy of the output on
this computer).

They are tested on an Apple silicon Mac (macOS), an x86-64 PC (Linux) and a Jetson AGX Orin (Linux aarch64): all 79 runs
pass on the x86-64 PC, 76 on the Mac and 75 on the Jetson. The others are skipped, with the reason shown, because QEMU
cannot run them on that computer: it gives an x86-64 MCS kernel no timer interrupts on Arm computers, and on aarch64
Linux it loses the riscv64 echo server's network traffic. A full run takes about 6 minutes on the PC, 15 on the Mac and
21 on the Jetson after the first setup.

## Development

```sh
pixi run --locked test             # type check, unit tests, installer test; installs the plugin's own tools
                                   # once into .local/test-tools
pixi run --locked examples         # render every gnuplot and diagram example into .local/examples (then look at them)
pixi run --locked smoke-host       # end to end on the real OpenCode CLI with a scripted model
pixi run --locked smoke-locations  # a real OpenCode server: the plugin in several project locations and across live updates
                                   # (OC_KNOWHOW_SMOKE_OPENCODE=<version> tries a newer OpenCode before the pin moves)
pixi run --locked setup-search     # meaning-based search engine into .local/search (enables its tests)
```

Skills are written for this plugin (they cite sources rather than copying them). Version facts in the ML skills were
checked against official documentation in November 2026; the skills tell agents to verify versions on the machine.
