---
name: odin-performance
description: High-performance Odin and memory management — the Allocator interface, arenas, stacks, pools, free lists, buddy and TLSF, leak tracking, virtual memory, handles, data-oriented design, SIMD, profiling and benchmarking. Load before optimizing Odin code or designing its memory strategy.
keywords: mem.Allocator, Allocator_Mode, writing, own, proc, context.allocator, temp_allocator, free_all, DEFAULT_TEMP_ALLOCATOR_TEMP_GUARD, gingerbill's, memory-allocation, series, arena, linear, stack, pool, list, mapped, real, core, implementations, mem.Arena, mem, virtual.Arena, growing, static, buffer, mem.Stack, Small_Stack, Scratch, Dynamic_Arena, Rollback_Stack, Buddy_Allocator, container, handle_map, double-free, detection, Tracking_Allocator, nil, panic, allocators, reserve, commit, frame, request, per-thread, slab, size-class, instead, pointers, soa, simd, enable_target_feature, intrinsics, hidden, allocations, bounds-check, inlining, control, spall, instrumentation, perf, Instruments, Tracy, basics, skill
---

# Odin performance and memory

Validated with Odin **dev-2026-12a** (25 Dec 2026) on macOS arm64 (M2 Max) and Linux x86_64 (Core Ultra 9 285K),
side by side with dev-2026-12 (on a Jetson AGX Orin, 26 Dec, only the arena and call timings): every allocator
below was compiled and run (`-vet -strict-style`, `-o:speed`). Names and signatures move
between monthly releases: before writing code, check the exact proc in `$(odin root)/core/mem/allocators.odin`,
`core/mem/virtual/arena.odin`, `base/runtime/core.odin` (or `library_search` the pinned core sources). Verify; don't
trust these. The odin skill covers the toolchain; odin-targets covers freestanding/WASM memory.

## The allocator interface

```odin
Allocator      :: struct { procedure: Allocator_Proc, data: rawptr }
Allocator_Proc :: #type proc(allocator_data: rawptr, mode: Allocator_Mode, size, alignment: int,
                             old_memory: rawptr, old_size: int, loc := #caller_location) -> ([]byte, Allocator_Error)
Allocator_Mode :: enum byte { Alloc, Free, Free_All, Resize, Query_Features, Query_Info, Alloc_Non_Zeroed, Resize_Non_Zeroed }
Allocator_Error :: enum byte { None, Out_Of_Memory, Invalid_Pointer, Invalid_Argument, Mode_Not_Implemented }
```
- Every allocating proc in core takes `allocator := context.allocator` (or `context.temp_allocator`): `make`, `new`,
  `append` (uses the array's own allocator), `strings.clone`, `fmt.aprintf`, `os.read_entire_file(path, allocator)`.
  Free with the same allocator: `delete(x, a)`, `free(p, a)`, `free_all(a)`. `mem.free_with_size` /
  `mem.free_bytes` pass the size for allocators that need it (size classes, buddy).
- Write your own by switching on `mode`; answer `.Query_Features` with the `Allocator_Mode_Set` you support (callers
  such as Tracking_Allocator use it to decide e.g. clear-on-free_all) and return `.Mode_Not_Implemented` otherwise;
  implement `.Resize` with `mem.default_resize_bytes_align(old, size, alignment, self, loc)` if you have nothing better.
  Validated: a counting wrapper (forwards to `backing.procedure`) and a size-class slab (below).
- `context.allocator` defaults to the heap (`runtime.heap_allocator`, malloc-based; on WASM the wasm page allocator),
  `context.temp_allocator` to a growing arena (`runtime.Default_Temp_Allocator`, 4 MiB blocks,
  `-define:DEFAULT_TEMP_ALLOCATOR_BACKING_SIZE=…`) which is **`@thread_local`**: each thread has its own; free it in
  threads you create with `runtime.default_temp_allocator_destroy(&runtime.global_default_temp_allocator_data)`
  (runtime docs say so for `thread.create`/`run` with `init_context`).
- Override per scope: `context.allocator = mem.arena_allocator(&a)` — everything called below (including core
  procs) now allocates from the arena. Context is restored at scope exit.

## Temp allocator discipline

- One `free_all(context.temp_allocator)` per frame / request / loop iteration. Anything from `fmt.tprintf`,
  `fmt.ctprintf`, `strings.*(…, context.temp_allocator)` dies then: never store it.
- Nested scratch inside a long-lived frame: `runtime.DEFAULT_TEMP_ALLOCATOR_TEMP_GUARD()` at the top of a block
  (begin/end temp via `@(deferred_out)`; rolls the default temp arena back at block exit). It only acts when
  `context.temp_allocator` is the default one; for your own virtual arenas use `vmem.arena_temp_begin/arena_temp_end`,
  for `mem.Arena` `mem.begin_arena_temp_memory/end_arena_temp_memory`.
- `-default-to-nil-allocator` and **every freestanding target** (forced by the compiler, incl. `freestanding_wasm32`):
  `context.allocator` and `temp_allocator` are nil allocators — `make` returns `.Out_Of_Memory`. Supply an arena or
  `runtime.default_wasm_allocator()` yourself (odin-targets).

## Strategies → core implementations (gingerbill.org "Memory Allocation Strategies" 001–006)

| Strategy (article) | Core type and init | Free one? | Notes (validated) |
|---|---|---|---|
| Linear / arena (002) over a buffer | `mem.Arena` + `mem.arena_init(&a, buf[:])`, `mem.arena_allocator(&a)` | no | `free_all`; temp marks `mem.begin_arena_temp_memory`; tracks `peak_used` |
| Arena on virtual memory | `vmem.Arena` (`import vmem "core:mem/virtual"`): `arena_init_growing(&a)` (chained blocks, 1 MiB min, 8 MiB commit), `arena_init_static(&a, reserved = 1*mem.Gigabyte)` (one reservation, commits on demand; default reserve 1 GiB on 64-bit), `arena_init_buffer(&a, buf[:])` | no | `vmem.arena_allocator`, `vmem.arena_free_all`, `vmem.arena_destroy`, `vmem.new/make(&a, …)` return `(v, err)`; buffer kind returns `.Out_Of_Memory` when full; **default choice for arenas**. dev-2026-12: lock-free bump path (`a.flags = {.Single_Thread}` skips the atomics), `a.total_used` lags (validated: field 8 vs 8000 bytes): read `vmem.arena_total_used(&a)`; `vmem.arena_trim(&a, keep)` decommits the current block's committed pages past `max(keep, used)` (validated on macOS: 4 MiB used, `arena_free_all`, `arena_trim(&a, 0)` → 4.0 MiB returned (static), 4.2 MiB (growing, 64 MiB block); 0 when only the first page was committed); also works on wasm |
| Stack (003) | `mem.Stack` + `mem.stack_init(&s, buf[:])` | LIFO only | header per allocation; out-of-order free is an error |
| Small stack | `mem.Small_Stack` + `mem.small_stack_init` | LIFO | smaller headers, no strict ordering checks |
| Stack with rollback, growing | `mem.Rollback_Stack` + `mem.rollback_stack_init(&s)` (dynamic, 4 MiB blocks) or `(&s, buf[:])` | LIFO/last | used by the test runner per thread |
| Scratch / ring | `mem.Scratch` + `mem.scratch_init(&s, size)` | last only | wraps around: old allocations silently invalidated; oversize → backup allocator + warning |
| Pool (004), fixed-size objects | `core:container/pool`: `pool.Pool(T)`, `pool.init(&p, "link")` (T has an intrusive `link: ^T`), `pool.get/put` | yes | stable pointers, thread-safe, backed by a virtual growing arena; validated reuse of freed element |
| Block pool / "dynamic pool" | `mem.Dynamic_Arena` + `mem.dynamic_arena_init(&a)` (64 KiB blocks, out-of-band > 6554 B) | no (reset/free_all) | what older docs call `Dynamic_Pool` |
| Free list (005), general purpose | `core:mem/tlsf`: `tlsf.init(&t, backing, initial_pool_size)` or `tlsf.init(&t, buf[:])`, `tlsf.allocator(&t)`, `tlsf.destroy` | yes, O(1) | Two-Level Segregated Fit; good real-time general allocator |
| Buddy (006) | `mem.Buddy_Allocator` + `mem.buddy_allocator_init(&b, buf, alignment)` (power-of-two buffer, aligned) | yes | **Limitation (dev-2026-11a, still in dev-2026-12)**: after small alloc/free pairs the halves don't merge back into the root block (64 KiB buffer: alloc 100 + 3000, free both → 60000-byte alloc = `.Out_Of_Memory`; `free_all` restores). Size for ≤ half the buffer or use tlsf |
| Thread-safe wrapper | `mem.Mutex_Allocator` + `mem.mutex_allocator_init(&m, backing)` | — | one lock around any allocator |
| No-size-info adapter | `mem.Compat_Allocator` | — | stores sizes so allocators needing `old_size` work with code that doesn't pass it |
| Nothing / trap | `mem.nil_allocator()` (returns nil, no error), `mem.panic_allocator()`; program-wide `-default-to-nil-allocator`, `-default-to-panic-allocator` | — | catch hidden allocations in hot paths or freestanding code |

- Handles instead of pointers: `core:container/handle_map` — `hm.Dynamic_Handle_Map(Entity, hm.Handle32)` (T needs a
  `handle` field; generational `idx`/`gen`), `hm.add/get/remove/is_valid`, static variant for fixed capacity; stale
  handles are detected (validated). Also `core:container/xar` (exponential array: stable addresses while growing).
- Choosing: lifetime-grouped data → arena (per frame, per request, per level, per job); same-size objects with
  individual lifetimes → pool / handle map; truly general → heap or tlsf; scoped scratch → temp allocator + guard.

## Leak and misuse detection (Tracking_Allocator)

```odin
track: mem.Tracking_Allocator
mem.tracking_allocator_init(&track, context.allocator)
track.bad_free_callback = mem.tracking_allocator_bad_free_callback_add_to_array // default: panic on bad free
context.allocator = mem.tracking_allocator(&track)
defer {
	for _, e in track.allocation_map { fmt.eprintfln("LEAK %v bytes @ %v", e.size, e.location) }
	for e in track.bad_free_array   { fmt.eprintfln("BAD FREE %p @ %v", e.memory, e.location) }
	mem.tracking_allocator_destroy(&track)
}
```
- Wrap it `when ODIN_DEBUG { … }` in `main`. Output (validated): `LEAK 24 bytes @ …/main.odin(233:12)`,
  `BAD FREE 0x16B396448 @ …(236:2)`. Also `total_memory_allocated`, `peak_memory_allocated`, `total_allocation_count`,
  `current_memory_allocated`; `tracking_allocator_reset/clear`. Thread-safe (has a mutex).
- `odin test` wraps every test in one automatically; add `-define:ODIN_TEST_FAIL_ON_BAD_MEMORY=true` so leaks fail CI.
- Complement with `-sanitize:address` (use-after-free, overflow; see odin skill for platform caveats) and `-debug`.

## Virtual memory

- `vmem.reserve(size)`, `vmem.commit(ptr, size)`, `vmem.decommit`, `vmem.release`, `vmem.protect(ptr, size, {.Read, .Write})`
  (`Protect_Flags`), `vmem.reserve_and_commit`. Reserve huge (GiBs) address ranges up front, commit as you grow:
  pointers stay stable, no copying (what `arena_init_static` does). Guard pages via `protect(…, {})`.
- Memory-mapped files: `vmem.map_file(path_or_file, flags) -> (data, err)` / `vmem.unmap_file(data)`
  (`core/mem/virtual/file.odin`).
- Bootstrap a struct that owns its arena: `vmem.arena_growing_bootstrap_new(T, "arena_field")`.

## Patterns beyond the series (validated in tests/patterns)

- **Double-buffered frame arenas**: two `vmem.Arena`s; each frame flip and `arena_free_all` the one used two frames
  ago, so data from the previous frame (last frame's UI, render lists) stays valid one more frame.
- **Per-request/per-job arena**: create a growing arena per request/thread, set `context.allocator`, `arena_destroy`
  once at the end — no frees, no leaks, no locks. Per-thread arenas with 8 threads × 100k appends: 0.4 ms (M2 Max),
  0.6–1.4 ms (285K), best of 5, same in dev-2026-11a and dev-2026-12 (the 13 Nov harness reported ~1.7 ms).
- **Size-class slab**: power-of-two classes (16…512 B), a free list per class threaded through the freed blocks,
  blocks carved from a virtual arena, `Free_All` resets everything. Needs the size on free (`mem.free_with_size`,
  `delete` of slices passes it); `free(ptr)` alone can't find the class.
- Lock-free-ish allocation across threads = don't share: per-thread arenas or per-thread pools, hand results back
  by value/handle; `mem.Mutex_Allocator` only for rarely-hit shared allocators. A shared `vmem.Arena` no longer
  takes a mutex per allocation in dev-2026-12: 8 threads, 1 M allocations 228–286 → 91 ms on the 285K, unchanged
  (~63 ms) on the M2 Max. Single-thread `vmem` bump allocation into a fresh arena (page faults included) 11 → 7–9.5 ns
  (M2 Max; 6 ns with `.Single_Thread`), 31 → 23 ns (285K; 19 ns), vs `mem.Arena` over a pre-touched buffer 4–5 / 9 ns.
  dev-2026-12a (25 Dec): 285K `vmem` 22 → 20 ns, `.Single_Thread` 19 → 14 ns, `mem.Arena` 9 → 3 ns; M2 Max unchanged;
  Jetson AGX Orin (26 Dec) 25 → 23, 16 → 15 and 11 → 10 ns;
  the shared-arena and per-thread timings overlap or are too noisy to rank.

## Avoiding hidden allocations

- Allocate: `fmt.aprint*` (heap), `fmt.tprint*` (temp), `strings.clone/concatenate/split/join`, `append` growth,
  map insertion/growth, `make`, `os.read_entire_file`, `json.marshal/unmarshal`, `strings.to_lower`…
  Don't: `fmt.println/printf` (stack buffer), `fmt.bprintf(buf[:], …)` (your buffer), `fmt.sbprintf(&builder, …)`
  (builder's allocator), slicing, `for in`.
- Pre-size: `make([dynamic]T, 0, n)`, `reserve(&d, n)`, `make(map[K]V, n)`; `core:container/small_array` for
  bounded inline storage; fixed arrays `[N]T` on the stack.
- Prove it: run the hot path with `context.allocator = mem.panic_allocator()` (and temp) or a counting allocator, or
  build with `-default-to-panic-allocator`.
- `-dynamic-map-calls` trades map speed for code size.

## Data-oriented layout

- `#soa[N]T`, `#soa[]T`, `#soa[dynamic]T`: struct-of-arrays with array-of-structs syntax (`ps[i].x`, `for &p in ps`);
  `ps.x` is the column (validated: `&ps.x[0] == &ps[0].x`). Iterate one hot field for cache/SIMD wins.
  **dev-2026-12**: columns of `#soa[]`/`#soa[dynamic]` are slices (`[]f32`, with `len`; dev-2026-11a: `[^]f32`),
  `#soa[N]` columns stay `[N]f32`. New (validated): `#soa[dynamic; N]T` (fixed capacity, inline), `#soa_split` on a
  field (`#soa_split pos: [3]f32` gets its own columns; `ps.pos` is then `#soa[][3]f32`), `copy` between `#soa`
  slices and slices, `intrinsics.type_soa_field_sizes(T)`; from the source: `reflect.soa_field_count/soa_field_value`.
- `#no_alias` on `[]T`, `string`, `[dynamic]T`, `#soa[]T` parameters (dev-2026-12) promises no overlap, like C's
  `restrict`; range loops over them skip the overlap check (`sum_into :: proc(#no_alias out: []f32, a: []f32)` ran).
- dev-2026-12a passes parameters over 16 bytes (by-value `#soa[]` slices too) by a `noalias` pointer, so loops stop
  reloading their columns: a two-column `#soa[]` update over 1 Mi elements 0.61 → 0.21 ms (M2 Max), 0.43 → 0.16 ms
  (285K), 1.07 → 0.57 ms (Jetson AGX Orin). The caller copies a large argument when something could
  change it during the call.
- Hot/cold splitting, indices (`u32`) instead of pointers, `bit_set` flags instead of bools, `#packed`/`bit_field`
  for wire formats, `#align(64)` on per-thread structs to avoid false sharing; `@(align=N)` works on variables since
  dev-2026-11.
- Process in batches; sort by key before processing; keep arrays contiguous (`[dynamic]T`, not linked lists).

## SIMD and intrinsics

```odin
acc: #simd[8]f32                                         // or simd.f32x8; arithmetic operators work lane-wise
v := intrinsics.unaligned_load((^#simd[8]f32)(&xs[i]))   // load from a slice
acc += v; s := simd.reduce_add_bisect(acc)
@(enable_target_feature = "avx2,fma")                    // per-proc ISA; dispatch at runtime yourself (core:sys/info)
saxpy :: proc(a: f32, x, y: []f32) #no_bounds_check { … simd.fused_mul_add(simd.f32x8(a), xv, yv) … }
```
- `core:simd`: types `u8x16 … f32x8 … f64x8`, `add/sub/mul/div`, `min/max/clamp/abs`, `lanes_eq/lt/…` (masks are
  all-ones ints), `select`, `shuffle`, `swizzle`, `gather/scatter`, `masked_load/store`, `reduce_add_bisect/_ordered/
  _pairs`, `reduce_min/max/and/or/any/all`, `extract/replace`, `fused_mul_add`, `sqrt/floor/ceil`, `to_array`,
  `from_array`, `from_slice`, `simd.HAS_HARDWARE_SIMD`; dev-2026-12 adds `lanes_shift_left/right` (lanes move, zeros
  fill: `{1,2,3,4}` → `{0,1,2,3}`) and `scan_add` (in-register prefix sum → `{1,3,6,10}`), both validated, and
  `simd_shuffle` may take more indices than lanes (widening). Platform specifics: `core:simd/x86` (SSE…AVX-512;
  dev-2026-12 adds the AVX-512F set, F16C, GFNI, VAES…), `core:simd/arm` (NEON, AES, SHA, CRC32, PMULL).
- Measured (4 Mi f32 sum, `-o:speed`, 8 lanes, best of 30, same with dev-2026-11a and dev-2026-12): M2 Max
  3.40 ms → 0.43 ms; Core Ultra 9 1.5 ms → 0.27–0.31 ms (0.26–0.29 with `-microarch:native`); Orin (13 Nov, single
  run) 3.8 ms → 1.1 ms. Scalar float sums don't auto-vectorize (ordering), so explicit `#simd` pays off. Before
  dev-2026-12, `-microarch:native` on Apple arm64 left `HAS_HARDWARE_SIMD` false, so code that checks it took
  scalar paths.
- `#unroll(N) for x, i, lane in xs` unrolls by N with a tail loop (`tail=.Loop`, `.Unrolled` or `.None`), `#unroll(1)`
  stops LLVM unrolling (dev-2026-12a, release note; the forms ran, their speed was not measured).
  `simd.NATIVE_SIMD_BIT_WIDTH` (new) is 512, 256 or 128 for the compile target.
- `base:intrinsics` worth knowing: `prefetch_read_data(ptr, locality)`, `expect(v, expected)` (branch hints),
  `@(cold)` on error paths, `unaligned_load/store`, `non_temporal_store`, `mem_copy_non_overlapping`, `count_ones/
  count_leading_zeros/trailing`, `overflow_add` etc., `read_cycle_counter`, `cpu_relax`, `atomic_*_explicit`,
  `volatile_load/store`, `type_*` predicates for `where` clauses.
- Global: `-microarch:native` only for the machine you run on; ship with an explicit `-microarch:x86-64-v3` (or
  similar) + runtime dispatch for hot procs.

## Code generation control

- `-o:speed` for release (`-o:aggressive` = more LLVM passes, measure it), `-o:size` for small binaries,
  `-lto:thin` (Linux, lld), `-no-bounds-check`/`-disable-assert` program-wide only after profiling; prefer
  `#no_bounds_check` on a proc or block and `#bounds_check` to re-enable.
- `#force_inline` / `#force_no_inline` on procs and at call sites (`#force_inline f(x)`); `@(cold)`; `proc
  "contextless"` drops the context pointer for tiny leaf procs; `-lifetime-markers` (with `-o:size+`) lets disjoint
  locals share stack.
- **dev-2026-12a's calling convention** (context in a fixed register, more results in registers), against dev-2026-12,
  4 interleaved rounds, best of 15 each: at `-o:speed`, 1 M calls returning `matrix[4,4]f32` 8.3 → 6.4 ms (M2 Max),
  4.8 → 3.6 ms (285K); `json.parse`, `fmt.bprintf`, string sort and `fib` within 1–6%. At `-o:none`, `json.parse`
  74 → 60 / 46 → 40 ms and string sort 70 → 48 / 21 → 18 ms, but the matrix calls got slower on the M2 Max (11 → 17
  ms). The release note's 12% at `-o:speed` was measured on Windows; these programs gained less on macOS and Linux.
  Jetson AGX Orin (26 Dec), same pattern: matrix calls 13.1 → 10.0 ms, the others within 3%; at `-o:none` `json.parse`
  184 → 157, string sort 185 → 139, matrix calls 19.3 → 20.8 ms.
- Inspect output: `-build-mode:asm` (`.S`) or `-build-mode:llvm-ir -out:dir/`, or objdump the binary.

## Profiling and benchmarking

- **Spall** (`core:prof/spall`, viewer: gravitymoth.com/spall): manual scopes
  `spall.SCOPED_EVENT(&ctx, &buf, #procedure)`, or automatic whole-program instrumentation by defining
  `@(instrumentation_enter)` / `@(instrumentation_exit)` procs (signature `proc "contextless" (proc_address,
  call_site_return_address: rawptr, loc: runtime.Source_Code_Location)`) calling `spall._buffer_begin/_buffer_end`
  — there is no compiler flag: defining them instruments every proc with a body, except files with
  `#+no-instrumentation` and procs with `@(no_instrumentation)`. Example in `core/prof/spall/doc.odin`; validated
  manual scopes write a `.spall` file. Use a `@(thread_local)` `spall.Buffer` per thread.
- Sampling profilers on `-o:speed -debug` builds: Linux `perf record -g ./app` + `perf report`, macOS Instruments
  (`xcrun xctrace record --template 'Time Profiler' --launch -- ./app`), Windows Superluminal/VTune; Tracy through
  community bindings (odin-tracy).
- Microbenchmarks: `core:time` `tick_now/tick_since/tick_diff`, `time.Stopwatch`, `time.benchmark(&options)`
  (setup/bench/teardown callbacks; reports `rounds_per_second`, `megabytes_per_second`). Warm up, repeat, report
  medians, keep inputs live (write results somewhere) so LLVM doesn't delete the work. Compare A/B at the same
  `-o:` and `-microarch:` (experiment-design for stats).
