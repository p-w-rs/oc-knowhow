---
name: c-data
description: Fast data handling in C and Odin — JSON with yyjson (reading, writing, in-situ parsing, JSON pointer, mutable documents), hashing with xxHash (XXH3, seeds, streaming), compression with zstd (levels, streaming, multithreading, trained dictionaries) and lz4 (fast, HC, frames), measured ratios and speeds on JSON and sensor logs, preprocessing that compresses better, Odin's core and vendor equivalents and foreign imports. Load before parsing JSON, hashing or compressing data in C or Odin.
keywords: read, write, iteration, JSON5, flags, write_buf, XXH3_64bits, XXH3_128bits, state, XXH_INLINE_ALL, simple, advanced, API, negative, ZSTD_compressStream2, pledged, size, checksums, ZSTD_c_nbWorkers, jobSize, ZDICT_trainFromBuffer, train, frame, format, LZ4_compress_default, LZ4_compress_HC, lz4frame, ratio, speed, real, binary, log, lz4hc, SoA, delta, byte-shuffle, GB, relation, MCAP, chunk, conda-forge, packages, encoding, hash, compress, import, shim
---

# C data: yyjson, xxHash, zstd, lz4

## Ground truth first

- Versions as of 27 Nov 2026 (verify with `git ls-remote --tags`): **yyjson 0.13.0** (2026-09-08), **xxHash v0.8.4**,
  **zstd v1.6.0** (2026-11-23, a security release: CVE-2026-124851 plus many memory-safety fixes in streaming, MT,
  dictionary and legacy code — **update from 1.5.x**; ignore the odd `vxyz` and `zstd-0.x` tags), **lz4 v1.12.0**
  (2026-12-25, checked that day: fixes two corruption bugs, see lz4 below; upstream announces security advisories for
  ≤ 1.11.1. Older fixes: 1.11.0 ring-buffer decoding, 1.11.1 an out-of-bounds write in `LZ4_resetStreamHC`).
- conda-forge (`pixi add zstd lz4-c xxhash`, `pkg-config --cflags --libs libzstd liblz4 libxxhash`): zstd 1.6.0,
  lz4-c **1.11.1** (25 Dec; the 1.12.0 update is an open feedstock PR: until it lands, build `lib/*.c` from the tag),
  xxhash **0.8.3** (one behind). `lz4` and `zstandard` on conda-forge are the Python bindings; there is no
  yyjson package (`r-yyjsonr` is R): vendor `src/yyjson.{c,h}` (two files). xxHash is header-only with
  `#define XXH_INLINE_ALL` before `#include "xxhash.h"` (no library to link, best speed for small inputs).
- Library references: `yyjson-source` (`src/yyjson.h` doc comments, `doc/API.md`, `doc/DataStructure.md`,
  `CHANGELOG.md`), `xxhash-source` (`xxhash.h`, `README.md`, `doc/xxhash_spec.md`), `zstd-source` (`lib/zstd.h`,
  `lib/zdict.h`, `doc/zstd_compression_format.md`, `programs/zstd.1.md`, `README.md`), `lz4-source` (`lib/lz4.h`,
  `lib/lz4hc.h`, `lib/lz4frame.h`, `doc/lz4_Block_format.md`, `doc/lz4_Frame_format.md`). `library_search` them for exact
  signatures, flags and parameter ranges.

## yyjson (validated)

```c
#include "yyjson.h"                                   /* cc -O3 app.c yyjson.c */
yyjson_read_err err;
yyjson_doc *doc = yyjson_read_opts(buf, len, 0 /*flags*/, NULL /*alc*/, &err);   /* NULL on error: err.msg, err.pos */
yyjson_val *root = yyjson_doc_get_root(doc);
yyjson_val *v = yyjson_obj_get(root, "packages");     /* linear scan of keys; fine for small objects */
yyjson_val *lic = yyjson_ptr_get(root, "/packages/zstd/license");      /* RFC 6901 JSON pointer */
size_t i, n; yyjson_val *k, *x;
yyjson_obj_foreach(v, i, n, k, x) { if (yyjson_is_str(x)) use(yyjson_get_str(x)); }   /* also yyjson_arr_foreach */
char *out = yyjson_write_opts(doc, YYJSON_WRITE_PRETTY, NULL, &out_len, NULL); free(out);
size_t w = yyjson_write_buf(dst, cap, doc, 0, NULL);  /* 0.13: no allocation; returns 0 if cap too small */
yyjson_doc_free(doc);                                 /* frees every value at once (arena) */
yyjson_mut_doc *md = yyjson_mut_doc_new(NULL); yyjson_mut_val *o = yyjson_mut_obj(md); yyjson_mut_doc_set_root(md, o);
yyjson_mut_obj_add_str(md, o, "frame", "imu");        /* key/value NOT copied: must outlive md */
yyjson_mut_obj_add_strcpy(md, o, "id", tmp);          /* copied into md's pool */
yyjson_mut_obj_add_int(md, o, "seq", 42); yyjson_mut_val *a = yyjson_mut_obj_add_arr(md, o, "acc");
yyjson_mut_arr_add_real(md, a, 9.81); char *s = yyjson_mut_write(md, 0, NULL); yyjson_mut_doc_free(md);
```
- Flags: `YYJSON_READ_INSITU` (parses inside your buffer: it must stay alive, be writable and have
  `YYJSON_PADDING_SIZE` (4) zero bytes after the data), `YYJSON_READ_JSON5` (0.12+: comments, trailing commas,
  unquoted keys, single quotes, hex, Inf/NaN; individual `ALLOW_*` flags too), `YYJSON_READ_NUMBER_AS_RAW`,
  `BIGNUM_AS_RAW`, `STOP_WHEN_DONE` (concatenated/NDJSON); write: `PRETTY`, `PRETTY_TWO_SPACES`, `ESCAPE_UNICODE`,
  `NEWLINE_AT_END`, `ALLOW_INF_AND_NAN`. Strict read rejected a JSON5 sample; `YYJSON_READ_JSON5` read it (validated).
- Also: `yyjson_val_write` (one subtree), `yyjson_doc_mut_copy`, `yyjson_equals`, JSON Patch / Merge Patch,
  `yyjson_incr_read` (incremental), custom allocators (`yyjson_alc_pool_init` on a fixed buffer, `yyjson_alc_dyn_new`).
- Speed (23.8 MB conda-forge `channeldata.json`, 1.42 M values): parse **2.07 GB/s** Mac M2 Max / 1.35 GB/s
  Core Ultra 9 285K; INSITU +5–15%; minified write 3.8 / 4.4 GB/s; write → read roundtrip `yyjson_equals` true.
- Version notes: 0.13 changed `set_int()` to take `int64_t` and made read-only parameters `const`; 0.12 removed
  non-standard JSON from `yyjson_incr_read`. Most accessors are `static inline` (matters for FFI, below).

## xxHash (validated)

- `XXH3_64bits(p, n)`, `XXH3_64bits_withSeed(p, n, seed)`, `XXH3_128bits(p, n)` (`XXH128_hash_t {low64, high64}`;
  `XXH128_canonicalFromHash` for a byte-order-stable form), `XXH64(p, n, seed)`, `XXH32`. Streaming:
  `XXH3_state_t *st = XXH3_createState(); XXH3_64bits_reset(st)` (or `_reset_withSeed`), `XXH3_64bits_update(st, p, n)`…,
  `XXH3_64bits_digest(st)`, `XXH3_freeState`. Streaming with 64 KiB updates == one-shot; `XXH3_64bits("", 0)` =
  `2D06800538D394C2`.
- Not cryptographic: fine for checksums, dedup, hash tables, cache keys; use BLAKE2b/SHA-256 (c-crypto) when an
  attacker controls the input (hash flooding, forged content). Seeds don't make it secure.
- Speed (in cache): XXH3_64 **40 GB/s** Mac, 37 GB/s 285K (XXH3_128 the same, XXH64 15.6 / 23.5); 16-byte keys
  2.2 ns / 0.85 ns per hash. CLI: `xxhsum -H3 file` (from the conda-forge package).
- Benchmark pitfall seen: a pure hash of an unchanged buffer in a loop got hoisted (`XXH64 inf GB/s`); vary the seed and
  accumulate into a `volatile` sink.

## zstd (validated)

```c
#include <zstd.h>                                      /* -lzstd; zdict.h for dictionaries */
size_t cap = ZSTD_compressBound(n), c = ZSTD_compress(dst, cap, src, n, 3);     /* levels ZSTD_minCLevel()..22, default 3 */
if (ZSTD_isError(c)) puts(ZSTD_getErrorName(c));
unsigned long long sz = ZSTD_getFrameContentSize(dst, c);   /* ZSTD_CONTENTSIZE_UNKNOWN / _ERROR */
size_t d = ZSTD_decompress(out, sz, dst, c);           /* reuse ZSTD_CCtx/ZSTD_DCtx (…CCtx/…DCtx variants) in loops */
ZSTD_CCtx *cc = ZSTD_createCCtx();                     /* advanced API */
ZSTD_CCtx_setParameter(cc, ZSTD_c_compressionLevel, 3);
ZSTD_CCtx_setParameter(cc, ZSTD_c_checksumFlag, 1);    /* 32-bit content checksum at frame end */
ZSTD_CCtx_setParameter(cc, ZSTD_c_nbWorkers, 8);       /* returns an error if the lib was built without threads */
ZSTD_CCtx_setPledgedSrcSize(cc, total);                /* optional: puts content size in the streamed frame */
/* streaming: */ ZSTD_inBuffer in = {p, len, 0}; ZSTD_outBuffer ob = {dst, cap, 0};
size_t rem = ZSTD_compressStream2(cc, &ob, &in, last ? ZSTD_e_end : ZSTD_e_continue);   /* loop until in consumed; with e_end until rem == 0 */
ZSTD_decompressStream(dctx, &ob, &in);                 /* loop while in.pos < in.size */
```
- Measured (24.0 MB conda-forge `channeldata.json` of 27 Nov 2026, single thread, conda-forge zstd 1.6.0 / lz4-c
  1.11.1, median of 3 runs; ratio · compress MB/s · decompress MB/s on the Mac M2 Max, then the Core Ultra 9 285K):

| codec | ratio | comp | dec | 285K comp/dec |
|---|---|---|---|---|
| zstd -5 (fast) | 3.73 | 958 | 2817 | 1173 / 4057 |
| zstd 1 | 5.37 | 788 | 2228 | 961 / 3373 |
| **zstd 3 (default)** | **5.93** | 552 | 2109 | 679 / 3264 |
| zstd 9 | 7.02 | 124 | 2453 | 157 / 3679 |
| zstd 19 | 8.10 | 4 | 2520 | 5 / 3574 |
| lz4 (block) | 3.82 | 955 | 5554 | 1189 / 6992 |
| lz4hc 9 / 12 | 5.08 / 5.12 | 88 / 36 | 5998 | 116 / 7751 |
| lz4 frame, 4 MB blocks, checksum | 3.82 | 810 | 2668 | 880 / 2824 |

- **lz4 1.12.0 vs 1.11.1** (25 Dec, both built from source with `-O3`, 3 interleaved runs, newer 24.2 MB file; the
  table is 1.11.1): same ratios; block and HC speeds within ~9% (noise). **Frames with a content checksum got faster**:
  decompression 2557 → 3153 MB/s (Mac), 2799 → 3817 (285K); compression 782 → 861 and 885 → 997. On the sensor log
  below, frame decompression rose 27–42% on the Mac and about 2× on the 285K.
  Jetson AGX Orin (26 Dec): JSON frames 1187 → 1858 MB/s, sensor log about 1.8×; block and HC decompression unchanged.
- **zstd 1.6.0 vs 1.5.7** (3 interleaved runs each): ratios identical; conda-forge builds ±3% on the Mac, decompression
  +2–3% on the 285K. Built from source with one compiler (clang 21 or 23, make or CMake), 1.6.0 **decompressed 10–16%
  slower on the M2 Max** (JSON level 3 ≈ 2400 → 2050 MB/s, also `zstd -b3 -T1`); disabling only its new AArch64
  `ZSTD_decodeSequence` path restored 1.5.7's speed. The "faster on AArch64" note didn't hold on M2: measure your target.
- Binary sensor log (200 k × 60 B IMU/encoder records, 12 MB, packed AoS): zstd 3 only **1.61×**, zstd 19 2.36×,
  lz4 1.20×. The same data as **struct-of-arrays + delta-coded integers + byte-shuffled floats** (all byte 0s of a column,
  then byte 1s…; reversible, like Blosc/Parquet filters): zstd 3 **4.27×** at 1.3 GB/s, lz4 3.39× at 3.7 GB/s, zstd 19
  4.71×. Preprocessing beats any level change for numeric logs.
- Multithreading: `nbWorkers=8` at level 3 on the 24 MB JSON: 1.5 GB/s (Mac) / 1.4 GB/s (285K) with the default job
  size, **3.7 GB/s** (Mac) / 1.7 GB/s (285K) with `ZSTD_c_jobSize` 1 MB (ratio 5.92 → 5.84). The default job is several
  MB, so small inputs get few jobs. Level 19 barely gained (4 → 6 MB/s): high levels use huge jobs; MT pays off on large
  streams. CLI: `zstd -T0` (all cores), `--long` for large-window dedup, `--ultra -20..-22`.
- **Dictionaries** for many small messages (the conda-forge per-package JSON objects, 616 B average): zstd 3 gives 1.75×,
  lz4 1.37×, **zstd 3 + a 110 KB dictionary 4.04×**. `ZDICT_trainFromBuffer(dict, 112640, samples, sizes, n)` (concatenated
  samples + size array; 28 k samples in 0.5 s), `ZSTD_createCDict(dict, sz, level)` + `ZSTD_compress_usingCDict`,
  `ZSTD_createDDict` + `ZSTD_decompress_usingDDict`. CLI: `zstd --train samples/* -o dict`, `zstd -D dict`. The frame
  stores the dict ID; decompressing without it fails with "Dictionary mismatch" (validated). Version the dictionary with
  your protocol and retrain when the data changes.
- Frame facts: magic `28 B5 2F FD`; frames concatenate (decoders read them in sequence); streaming without
  `setPledgedSrcSize` leaves the content size **unknown** in the header (validated), so decoders must stream or grow
  the buffer. With the checksum on, a flipped byte gave "Data corruption detected" (Mac) / "Restored data doesn't match
  checksum" (Linux) — either way an error, never silent garbage. Spec: `doc/zstd_compression_format.md`.
- **1.6.0 changes** (checked against 1.5.7, Mac and Linux): legacy formats are **off by default** in all build systems
  (conda-forge's lib has no `ZSTDv0*` symbols); a v0.7 frame fails with "Unknown frame descriptor". For pre-v0.8 data
  build with `ZSTD_LEGACY_SUPPORT=N` (make: formats ≥ v0.N; CMake `-DZSTD_LEGACY_SUPPORT=ON` = 5; meson `legacy_level`).
  Stable now (no `ZSTD_STATIC_LINKING_ONLY`): `ZSTD_getFrameHeader()`/`ZSTD_FrameHeader`, `ZSTD_createDDict_byReference()`,
  `ZSTD_CCtx_/DCtx_loadDictionary_advanced()` + `ZSTD_dlm_*`/`ZSTD_dct_*`. Removed: `ZSTD_copyCCtx/DCtx` (compile
  error). One-shot `ZSTD_decompressDCtx()`/`_usingDict`/`_usingDDict` reset an unfinished streaming session. CLI:
  `--jobsize=#` (= `-B#`), bench `--split=#` (old hidden name `--block-size`), `G`/`GB`/`GiB` sizes, `--patch-apply=old`,
  and `-b` uses 1 thread unless `-T#` (1.5.7: cores/4, max 4 — mind this when comparing CLI benchmarks).

## lz4 (validated)

```c
#include <lz4.h>   /* -llz4; lz4hc.h, lz4frame.h in the same lib */
int c = LZ4_compress_default(src, dst, n, LZ4_compressBound(n));    /* ints: max input LZ4_MAX_INPUT_SIZE ≈ 2 GB */
int c2 = LZ4_compress_fast(src, dst, n, cap, 8);                    /* acceleration > 1: faster, worse */
int c3 = LZ4_compress_HC(src, dst, n, cap, 9);                      /* LZ4HC_CLEVEL_DEFAULT 9, MAX 12 */
int d = LZ4_decompress_safe(dst, out, c, out_cap);                  /* < 0 on malformed input; the block has NO size header */
LZ4F_preferences_t p = {0}; p.frameInfo.contentChecksumFlag = LZ4F_contentChecksumEnabled;
p.frameInfo.contentSize = n; p.frameInfo.blockSizeID = LZ4F_max4MB; p.compressionLevel = 0;   /* >= LZ4HC_CLEVEL_MIN (2) uses HC */
size_t fc = LZ4F_compressFrame(fdst, LZ4F_compressFrameBound(n, &p), src, n, &p);           /* LZ4F_isError(fc) */
LZ4F_dctx *dx; LZ4F_createDecompressionContext(&dx, LZ4F_VERSION);
size_t o = out_cap, i = fc; LZ4F_decompress(dx, out, &o, fdst, &i, NULL);   /* loop: returns hint of next src size, 0 = done */
```
- Block format = raw; store the original size yourself. Frame format (`.lz4` files, magic `04 22 4D 18`) adds sizes,
  optional checksums, linked/independent blocks; it is what MCAP's `lz4` chunk compression uses.
- When: lz4 decompresses 2–3× faster than zstd and compresses ~as fast as zstd at negative levels; zstd 1–3 gives a much
  better ratio for similar compress speed. lz4hc is for write-once/read-many (slow compress, fastest decompress).
- **1.12.0 fixes** (both reproduced with 1.11.1 and gone in 1.12.0; Mac, Linux x86_64, Jetson):
  - `LZ4_DECOMPRESS_INPLACE_MARGIN` was too small since 1.11.0 (`+32`, now `+65`): 3176 of 196 945 small random blocks
    failed to decode in place. It is a macro, so **recompile** code that decompresses in place.
  - `LZ4F_decompress` lost history of **linked** blocks when the output buffer directly follows the context's internal
    buffer: 1211 of 2000 frames built to hit it decoded wrong (caught only by the content checksum: keep it on).
- **1.12.0 changes** (tested against 1.11.1):
  - After an error a `LZ4F_dctx` needs `LZ4F_resetDecompressionContext()`; without it every call returns
    `ERROR_decompressionState_needsReset` (1.11.1 also failed on the next good frame, with a misleading error).
  - `LZ4F_decompressOptions_t.skipChecksums`: 0 verify, 1 skip all, 2 skip the content checksum, 3 skip block checksums;
    other values are errors. 1.11.1 treats any non-zero value as "skip all".
  - `LZ4F_getBlockSize()` is stable (no `LZ4F_STATIC_LINKING_ONLY`). Decompression contexts allocate lazily: decoding a
    1 MiB frame of known size in one call took 376 B instead of 2 MB (4 MB block size).
  - CLI: the default is now 256 KB linked blocks (`-B5 -BD`, was `-B7 -BI`): 6 353 231 → 6 347 005 B here, and both
    versions read both files. Pass `-BI` for readers that need independent blocks. Symlink inputs are refused without
    `-f`; `--no-frame-crc` skips only the frame checksum when decompressing (`--no-crc` skips all; read, not run).

## Choosing, and MCAP

- Default: **zstd 3** (or 1) for storage and network; **lz4** when decompression CPU is the bottleneck (many readers,
  Jetson playback) or for in-memory caches; **zstd 19 / lz4hc** only for archives written once; dictionaries for
  small-message streams (telemetry, RPC); preprocess numeric data (SoA, delta, shuffle) before any codec.
- MCAP chunks (see mcap) are compressed with `lz4` (frame) or `zstd`; the numbers above apply per chunk. Chunks
  are 1 MiB by default: big enough for full ratio (zstd uses no dictionary across chunks). Raw IMU/encoder CDR messages
  compress poorly (≈1.2–1.6× like the AoS log above); images should be compressed by an image codec, not the chunk.
- Checksums: zstd/lz4 frame checksums catch corruption, not tampering; authenticate with an AEAD/signature
  (c-crypto) if it matters. Compress before encrypting (ciphertext doesn't compress), and beware of compressing secrets
  together with attacker-controlled data (CRIME/BREACH-style length leaks).

## From Odin

- Odin core has **`core:encoding/json`** (parse, marshal/unmarshal, JSON5/SJSON specs), **`core:hash/xxhash`**
  (XXH32/64/XXH3, pure Odin), **`core:compress/lz4`** (clean-room block + frame, compress levels 1–12, dictionaries),
  `core:compress/zlib`/`gzip`/`deflate`/`shoco` (dev-2026-12 adds `bzip2`, `lzma`, `xz`, `ppmd`), and
  **`vendor:compress/lz4`** (dev-2026-12 binds lz4 **1.11.1**: block + HC + the frame API `LZ4F_*` in `lz4frame.odin`;
  dev-2026-11a bound 1.10 block + HC; `system:lz4`, buffers are `[^]u8`) and `vendor:zlib`. **No zstd or yyjson
  bindings**: use `foreign import`.
- Validated with dev-2026-12 and dev-2026-11a side by side (4 Dec 2026, Mac and Linux; same results unless noted);
  re-run 25 Dec with dev-2026-12a (Linux: everything below, same results; Mac: only the core and vendor lz4 test):
  - `xxhash.XXH3_64(data)`, `XXH3_128(data)` (`u128` = `high64 << 64 | low64` of the C struct), seeded variants ==
    libxxhash. One pass over the 24 MB file: core 12–13 GB/s vs libxxhash 0.8.3 28–38 GB/s (M2 Max), 22 vs 16 GB/s
    (285K). **Streaming XXH3 (`XXH3_64_update`/`_digest`) is fixed in dev-2026-12**: 0 of 90 (length, chunk)
    combinations wrong; dev-2026-11a got 7 of 90 wrong (e.g. 65 537 bytes in 1000-byte chunks) on arm64 and x86_64,
    so on older releases use the one-shot functions or libxxhash for streaming.
  - `lz4.compress_frame(&out, data)` (core) is read by liblz4 `LZ4F_decompress`, and `lz4.decompress_frame(&out,
    frame)` reads liblz4 frames with content checksums; ratio 3.79 vs 3.81, 675–860 MB/s (≈ liblz4 frame speed).
    `vendor:compress/lz4.compress_default(raw_data(src), raw_data(dst), n, cap)` → `core:compress/lz4.decompress_block`;
    dev-2026-12's `vlz4.compressFrame` / `createDecompressionContext(&dctx, vlz4.FRAME_VERSION)` / `vlz4.decompress`
    round-trip, and core reads that frame. dev-2026-12 makes `expected_output_size` exact: any mismatch is
    `.Size_Mismatch` (11a: a smaller value gave `.Output_Too_Short`, a larger one was accepted); one-shots take
    `options: compress.Options` (`max_output_size`, `max_memory`, `progress`), and `compress.which(data)` names the
    format (`.LZ4_Frame`).
  - zstd: `foreign import zstd "system:zstd"` + `@(default_calling_convention="c", link_prefix="ZSTD_") foreign zstd {
    compress :: proc(dst: rawptr, cap: c.size_t, src: rawptr, size: c.size_t, level: c.int) -> c.size_t --- … }`
    (also `decompress`, `compressBound`, `getFrameContentSize`, `isError`, `getErrorName`); same ratio and speed as C.
  - yyjson: accessors are `static inline`, so compile a tiny C shim exporting what you need (`yy_read`, `yy_root`,
    `yy_ptr`, `yy_str`, …) into `libyyjson_shim.a` with `yyjson.c` and `foreign import yy "libyyjson_shim.a"`.
    1.74 GB/s vs `json.parse` 0.26 GB/s (Mac; 1.03 vs 0.18 on the 285K, 4 Dec, unchanged by dev-2026-12), and
    `json.destroy_value` alone took 48–52 ms: parse into an arena (`context.allocator = virtual.arena_allocator(&a)`,
    see odin-performance) and free it at once. dev-2026-12's `json.parse(data, .JSON)` is strict (trailing comma,
    `//` comment, `01`, trailing data → error); the default spec is still `.JSON5`.
- Linking pitfall (macOS): Odin passes `-L/usr/local/lib -L/opt/local/lib` **before** `-extra-linker-flags`, so
  `system:lz4`/`system:zstd` pick a MacPorts copy over Pixi's (`otool -L`; 27 Nov that was lz4 1.10.0 / zstd 1.5.7;
  4 Dec MacPorts had caught up, but `vendor:compress/lz4`'s `system:lz4` still loaded the MacPorts `liblz4` next to
  Pixi's copy linked through a collection, both releases). Check with `-print-linker-flags` and `otool -L`/`ldd`.
  Absolute `foreign import` paths are rejected ("Invalid import path", also in dev-2026-12); use a collection:
  `foreign import zstd "pixi:libzstd.dylib"` + `-collection:pixi=$CONDA_PREFIX/lib` (and the rpath flag) linked
  Pixi's 1.6.0. On Linux `system:` used the Pixi libraries
  (`-extra-linker-flags:"-L$CONDA_PREFIX/lib -Wl,-rpath,$CONDA_PREFIX/lib"`).

## Pitfalls

- yyjson: `yyjson_mut_obj_add_str` keeps your pointer (use `_strcpy` for temporaries); INSITU needs padding and a
  writable buffer that outlives the doc; `yyjson_get_str` on a non-string returns NULL; free docs, not values.
- zstd: check every return with `ZSTD_isError`; `ZSTD_decompress` needs the exact content size or a big enough buffer
  (else "Destination buffer is too small", validated) — for unknown sizes use streaming; reuse contexts (creating one per
  message costs more than compressing small messages); `nbWorkers` needs a threaded build (conda-forge's is).
- lz4: block decompression needs the size from somewhere else; never call `LZ4_decompress_fast` (deprecated since 1.9;
  not safe on untrusted input); `LZ4_compressBound` for the destination.
- Benchmarks: report best-of-N, the CPU, and the data; compression ratios depend entirely on the data (JSON 5.9× vs raw
  sensor data 1.6× at the same level). Use stats-inference for comparisons across runs.
