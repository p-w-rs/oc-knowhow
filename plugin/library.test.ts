import { after, test } from "node:test"
import assert from "node:assert/strict"
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { Backend } from "./backend.js"
import { changelogUnits, chunk, cleanPages, codeUnits, excerpt, folderSources, gnuplotDocUnits, haskellUnits, htmlToText, isabelleUnits, isGalleryScript, jaiDeclarationName, jaiUnits, juliaDeclaration, juliaUnits, Library, markdownUnits, OPT_IN_FILES, pdfUnits, pythonDeclaration, pythonUnits, rstUnits, sourceTreeFiles, sourceTreeUnits, tablegenUnits, trimBoilerplate, xmlUnits } from "./library.js"
import { pdf } from "./testdocs.js"

const dirs: string[] = []
after(async () => { await Promise.all(dirs.map(dir => rm(dir, { recursive: true, force: true }))) })
const scratch = async () => { const dir = await mkdtemp(join(tmpdir(), "ockh-lib-")); dirs.push(dir); return dir }

test("running headers, footers and page numbers are removed; hyphenation is joined", () => {
  const pages = Array.from({ length: 6 }, (_, i) => `Journal of Things 2024\nSection ${String.fromCharCode(65 + i)} starts here.\nBody text about regres-\nsion models, case ${i * 7}.\nMore discussion of item ${i}.\nClosing remark ${i * 3}.\n${i + 1}`)
  const cleaned = cleanPages(pages)
  assert.doesNotMatch(cleaned[2]!, /Journal of Things/)
  assert.doesNotMatch(cleaned[2]!, /\n3$/)
  assert.match(cleaned[2]!, /regression models/)
})

test("PDF sections follow the bookmarks with page ranges; without bookmarks pages are grouped", () => {
  const sections = Array.from({ length: 6 }, (_, i) => ({ label: `page ${i + 1}`, text: `Text of page ${i + 1}. `.repeat(10) }))
  const outline = [{ title: "1 Introduction", level: 1, page: 1 }, { title: "2 Methods", level: 1, page: 3 }, { title: "2.1 Tests", level: 2, page: 4 }, { title: "3 Results", level: 1, page: 6 }]
  const units = pdfUnits({ summary: "", sections, outline })
  assert.deepEqual(units.map(u => [u.heading.join(" > "), u.pages]), [["1 Introduction", [1, 2]], ["2 Methods", [3, 3]], ["2 Methods > 2.1 Tests", [4, 5]], ["3 Results", [6, 6]]])
  assert.equal(pdfUnits({ summary: "", sections }).length, 1)
})

test("HTML becomes headed text without navigation and scripts; Markdown splits at headings", () => {
  const text = htmlToText("<html><nav>Home | About</nav><script>x()</script><h1>Title</h1><p>Alpha &amp; beta.</p><h2>Part</h2><pre>code\n  here</pre></html>")
  assert.doesNotMatch(text, /Home|x\(\)/)
  assert.match(text, /# Title\n\nAlpha & beta\./)
  const units = markdownUnits(`# A\n\n${"word ".repeat(20)}\n\n## B\n\n${"more ".repeat(20)}\n\`\`\`\n# not a heading\n\`\`\``)
  assert.deepEqual(units.map(u => u.heading), [["A"], ["A", "B"]])
  assert.equal(chunk("x".repeat(20000)).length, 4)
  assert.match(excerpt(`${"a ".repeat(2000)} needle here ${"b ".repeat(2000)}`, "needle"), /needle/)
})

test("gnuplot's documentation source becomes one section per topic with help keywords", () => {
  const doc = "C comment\n1 Gnuplot\n?gnuplot\n^<html>\n Intro text that is long enough to keep as a section here.\n2 parallelaxes\n?parallelaxes\n Parallel axis plots show many columns, one vertical axis per column of data.\n"
  const units = gnuplotDocUnits(doc)
  assert.deepEqual(units.map(u => u.heading), [["gnuplot manual", "Gnuplot"], ["gnuplot manual", "Gnuplot", "parallelaxes"]])
  assert.match(units[1]!.text, /^help keywords: parallelaxes/)
  assert.doesNotMatch(units[0]!.text, /<html>|comment/)
})

async function libraryFolder() {
  const folder = await scratch()
  await mkdir(join(folder, "papers"))
  await writeFile(join(folder, "papers", "welch.md"), `# Comparing two groups\n\n${"Welch's t-test does not assume equal variances and is the default for two independent groups. ".repeat(3)}\n\n# Paired designs\n\n${"Analyze the differences of paired observations, e.g. the same seeds for both models. ".repeat(3)}`)
  await writeFile(join(folder, "old-book.pdf"), pdf(["Stepwise regression selects variables by p-values. This is a classic procedure described in old textbooks."]))
  await writeFile(join(folder, "notes.txt"), "ignored? no, text files are indexed. Bootstrap confidence intervals resample the data many times to estimate uncertainty.")
  await writeFile(join(folder, "image.png"), new Uint8Array([1, 2, 3]))
  await writeFile(join(folder, "catalog.json"), JSON.stringify({ sources: [
    { file: "old-book.pdf", id: "old-stats", title: "Old Statistics Book", year: 1998, status: "dated", note: "stepwise selection is outdated", fields: ["statistics"] },
    { file: "papers/welch.md", title: "Welch notes", status: "current", fields: ["statistics"] },
  ] }))
  return folder
}

test("a folder becomes sources described by its catalog; search cites, flags dated sources, and reads by ref", async () => {
  const folder = await libraryFolder()
  const sources = await folderSources(folder)
  assert.deepEqual(sources.map(s => [s.id, s.title, s.status]), [["notes", "notes", "unknown"], ["old-stats", "Old Statistics Book", "dated"], ["welch", "Welch notes", "current"]])
  const library = new Library(await scratch(), async () => undefined)
  const report = await library.sync([{ id: "mine", name: "Mine", sources }])
  assert.deepEqual([report.added, report.failed.length], [3, 0])

  const welch = await library.search("unequal variances two independent groups", { mode: "keyword" })
  assert.equal(welch.hits[0]!.title, "Welch notes")
  assert.equal(welch.hits[0]!.where, "Comparing two groups")
  const old = await library.search("stepwise regression", { mode: "keyword" })
  assert.equal(old.hits[0]!.status, "dated")
  assert.match(old.hits[0]!.note!, /stepwise selection is outdated/)
  assert.match(old.hits[0]!.where, /p\. 1/)
  // A field ranks its sources first; it hides nothing (a wrong field used to hide the answer).
  assert.equal((await library.search("stepwise", { mode: "keyword", fields: ["biology"] })).hits[0]?.title, "Old Statistics Book")

  const section = await library.read(welch.hits[0]!.ref, { neighbors: 1 })
  assert.match(section!.text, /Paired designs/)
  assert.equal((await library.outline("welch")).length, 2)

  // Unchanged files are not re-read; removed ones leave the index.
  assert.equal((await library.sync([{ id: "mine", name: "Mine", sources }])).unchanged, 3)
  assert.equal((await library.sync([{ id: "mine", name: "Mine", sources: sources.slice(1) }])).removed, 1)
  assert.equal((await library.search("bootstrap resample", { mode: "keyword" })).hits.length, 0)
})

test("a bare id shared by a link in the references and the user's own copy in a folder finds the copy", async () => {
  const folder = await libraryFolder()
  const sources = await folderSources(folder)
  // The same two library names with their roles swapped: whatever order the folder lists them in, one run has the link first.
  for (const [links, copy] of [["references", "mine"], ["mine", "references"]] as const) {
    const library = new Library(await scratch(), async () => undefined)
    await library.sync([
      { id: links, name: "Links", sources: [{ id: "welch", title: "Welch notes (link)", kind: "link", url: "https://example.org/welch" }] },
      { id: copy, name: "Copy", sources },
    ])
    assert.equal((await library.stored()).filter(entry => entry.meta.id === "welch").length, 2)
    const found = await library.find("welch")
    assert.equal(found?.library, copy)
    assert.ok(found!.sections > 0)
    assert.equal((await library.outline("welch")).length, 2)
    assert.equal((await library.find(`${links}--welch`))?.sections, 0, "a full key still finds the link")
  }
})

test("a sync by another process (CLI, other window) is seen by a running library without a restart", async () => {
  const folder = await libraryFolder()
  const sources = await folderSources(folder)
  const data = await scratch()
  const running = new Library(data, async () => undefined)
  await running.sync([{ id: "mine", name: "Mine", sources: sources.slice(1) }])
  assert.equal((await running.search("bootstrap resample", { mode: "keyword" })).hits.length, 0)
  await new Promise(r => setTimeout(r, 20))
  await new Library(data, async () => undefined).sync([{ id: "mine", name: "Mine", sources }])
  const hits = (await running.search("bootstrap resample", { mode: "keyword" })).hits
  assert.equal(hits[0]?.source, "notes")
  assert.equal((await running.stored()).length, 3)
})

test("meaning-based search with the real engine (when downloaded via pixi run setup-search)", async t => {
  const runtime = await new Backend(join(import.meta.dirname, "..", ".local", "search")).runtime()
  if (!runtime) return t.skip("search engine not downloaded (pixi run setup-search)")
  const library = new Library(await scratch(), async () => runtime)
  await library.sync([{ id: "mine", name: "Mine", sources: await folderSources(await libraryFolder()) }])
  const result = await library.search("how should I compare two models trained with the same random seeds")
  assert.notEqual(result.mode, "keyword")
  assert.equal(result.hits[0]!.title, "Welch notes")
})

test("source code splits into declarations with their comments (Odin and C)", () => {
  const odin = `package mem

import "base:runtime"

// Arena is a linear allocator.
// Free individual allocations is not possible.
Arena :: struct {
\tdata:   []byte,
\toffset: int,
}

@(require_results)
arena_init :: proc(a: ^Arena, data: []byte) {
\ta.data = data
\tif true { a.offset = 0 }
}

DEFAULT_ALIGNMENT :: 2*align_of(rawptr)
`
  const units = codeUnits("core/mem/allocators.odin", odin, 160)
  const all = units.map(u => u.text).join("\n")
  assert.match(units[0]!.heading[0]!, /core\/mem\/allocators\.odin/)
  const arena = units.find(u => /Arena \(line/.test(u.heading[1]!) || /^Arena/.test(u.heading[1]!))!
  assert.ok(arena, JSON.stringify(units.map(u => u.heading)))
  assert.match(arena.text, /linear allocator/)
  assert.match(all, /arena_init :: proc/)
  assert.ok(units.some(u => /arena_init/.test(u.heading[1]!)))
  assert.ok(units.some(u => /DEFAULT_ALIGNMENT/.test(u.heading[1]!)))

  const c = `#include <stdint.h>
/* Creates a host. */
ENetHost * enet_host_create (const ENetAddress * address, size_t peerCount)
{
    if (peerCount > 4095) return NULL;
    for (int i = 0; i < 2; i++) { }
    return host;
}

typedef struct _ENetPeer {
    int state;
} ENetPeer;

#define ENET_VERSION 0x10305
static int counter = 0;
`
  const cu = codeUnits("enet.h", c, 100)
  const names = cu.map(u => u.heading[1]).join(" | ")
  assert.match(names, /enet_host_create/)
  assert.match(names, /_ENetPeer/)
  assert.match(names, /ENET_VERSION/)
  assert.match(cu.find(u => /enet_host_create/.test(u.heading[1]!))!.text, /Creates a host/)
  assert.doesNotMatch(names, /\bif\b|\bfor\b/)
})

test("Python splits into module-level declarations and Class.method entries; strings and comments don't confuse it", () => {
  const python = `# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.
"""The schedule module."""
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .state import ScheduleState

_LIMIT, _SEED = 10, 0
TEMPLATE = """
def not_a_function(x):
    return x
"""

# Raised when a primitive cannot be applied.
class ScheduleError(Exception):
    pass

@register_object("s_tir.Schedule")
class Schedule(Object):
    """The user-facing schedule."""
    mode = "traced"

    def __init__(self, mod,
                 seed=None):
        self.mod = mod

    @property
    def trace(self):
        def helper_inside():
            return '''
class AlsoNotAClass:
'''
        return helper_inside()

    if os.name == "nt":
        def windows_only(self):
            pass

async def tune(task):
    return await task

def split(sch, loop, factors=(  # tuple of ints
    4, 8)):
    return sch.split(loop, factors)

if __name__ == "__main__":
    tune(None)
`
  const units = pythonUnits("tvm/s_tir/schedule.py", python, 200)
  const names = units.flatMap(u => u.text.split("\n")[0]!.replace(/^[^—]*— /, "").split(", "))
  for (const name of ["_LIMIT", "_SEED", "TEMPLATE", "ScheduleError", "Schedule", "Schedule.__init__", "Schedule.trace", "Schedule.windows_only", "tune", "split", "__main__"]) assert.ok(names.includes(name), `${name} in ${names.join(" | ")}`)
  for (const name of ["not_a_function", "AlsoNotAClass", "mode", "self.mod"]) assert.ok(!names.includes(name), `${name} is not a declaration`)
  assert.ok(names.includes("helper_inside"), "nested functions are listed as members")
  const schedule = units.find(u => /^tvm\/s_tir\/schedule\.py:\d+ — .*\bSchedule\b/.test(u.text) && /@register_object/.test(u.text))
  assert.ok(schedule, "a decorator belongs to its class")
  assert.match(units.find(u => /ScheduleError/.test(u.heading[1]!))!.text, /Raised when a primitive/, "comments above belong to the declaration")
  assert.match(units[0]!.text, /# \(license header, lines 1–4\)/)
  assert.doesNotMatch(units.map(u => u.text).join("\n"), /contributor license agreements/)
  assert.ok(units.every(u => /\(line \d+\)/.test(u.heading[1]!)))
  assert.match(units.find(u => /\btune\b/.test(u.heading[1]!))!.heading[1]!, new RegExp(`\\(line ${python.split("\n").findIndex(l => l.startsWith("async def tune")) + 1}\\)|tune`))
  // Cython (tvm-ffi's .pyx/.pxi files).
  const cython = `cdef extern from "tvm/ffi/c_api.h":
    ctypedef struct TVMFFIAny:
        int32_t type_index

cdef class Function(Object):
    cdef object _handle
    cpdef call(self, args):
        return 1

cdef inline object make_ret(TVMFFIAny result):
    return None

ctypedef int (*TVMFFISafeCallType)(void* handle)
cdef int _RELEASE_GIL = 1
`
  const cy = pythonUnits("cython/function.pxi", cython, 120).flatMap(u => u.text.split("\n")[0]!.replace(/^[^—]*— /, "").split(", "))
  for (const name of ['extern from "tvm/ffi/c_api.h"', "Function", "Function.call", "make_ret", "TVMFFISafeCallType", "_RELEASE_GIL"]) assert.ok(cy.includes(name), `${name} in ${cy.join(" | ")}`)
  assert.deepEqual(["def f(x):", "class A(B):", "cpdef int g(int x):", "x: int = 3", "a, b = 1, 2", "if x == 1:", "return y", "self.x = 2"].map(line => pythonDeclaration(line)?.name), ["f", "A", "g", "x", "a, b", undefined, undefined, undefined])
  // Python goes through codeUnits too (source trees, single files).
  assert.ok(codeUnits("x.py", "def foo():\n    pass\n").some(u => /foo/.test(u.heading[1]!)))
})

test("reStructuredText and sphinx-gallery tutorials split at their titles", () => {
  const rst = `..  Licensed to the Apache Software Foundation (ASF) under one
    or more contributor license agreements.

.. _tir-abstraction:

=================
 TensorIR Guide
=================

Intro text that is long enough to be kept as a section of its own in the index.

Tensor Program Abstraction
--------------------------
A primitive tensor function is a single unit of computation, such as a fused convolution and relu.

.. code:: python

    @T.prim_func(s_tir=True)
    def main(): ...

Key Elements
~~~~~~~~~~~~
Multi-dimensional buffers, loop nests and compute statements make up a tensor program.

Another Top Section
-------------------
Sections of the same adornment style are at the same level, whatever the order they appear in.
`
  const units = rstUnits(rst)
  assert.deepEqual(units.map(u => u.heading.join(" › ")), ["TensorIR Guide", "TensorIR Guide › Tensor Program Abstraction", "TensorIR Guide › Tensor Program Abstraction › Key Elements", "TensorIR Guide › Another Top Section"])
  const all = units.map(u => u.text).join("\n")
  assert.doesNotMatch(all, /Licensed to the Apache/, "comments are dropped")
  assert.match(all, /\.\. code:: python/, "directives stay")
  assert.match(all, /@T\.prim_func\(s_tir=True\)/)
  const gallery = `"""
.. _optimize_model:

End-to-End Optimize Model
=========================
This tutorial shows how to optimize a model end to end with the Relax pipeline and a tuned database.
"""

######################################################################
# Preparation
# -----------
# First, we prepare the model and input information for the import step below.

import torch
model = torch.nn.Linear(4, 4)

######################################################################
# Build and Deploy
# ----------------
# Finally, we build the optimized model and run it on the virtual machine to check the result.

ex = tvm.compile(mod, target="llvm")
`
  assert.ok(isGalleryScript(gallery))
  assert.ok(!isGalleryScript("def f():\n    pass\n"))
  const parts = codeUnits("docs/how_to/tutorials/e2e_opt_model.py", gallery)
  assert.deepEqual(parts.map(u => u.heading.slice(1).join(" › ")), ["End-to-End Optimize Model", "End-to-End Optimize Model › Preparation", "End-to-End Optimize Model › Build and Deploy"])
  assert.match(parts[1]!.text, /```python\nimport torch/)
  assert.match(parts[2]!.text, /tvm\.compile\(mod, target="llvm"\)/)
})

test("TableGen splits into records labelled with an operation's mnemonic or a pass's flag", () => {
  const td = `//===- Ops.td - StableHLO dialect ops -===//
// Copyright 2022 The StableHLO Authors.
// Licensed under the Apache License, Version 2.0.
//===----------------------------------===//

#ifndef STABLEHLO_OPS
include "mlir/IR/OpBase.td"

class StableHLO_Op<string mnemonic, list<Trait> traits = []> :
    Op<StableHLO_Dialect, mnemonic, traits>;

// Element-wise absolute value.
def StableHLO_AbsOp: StableHLO_UnaryElementwiseOp<"abs",
    [Pure]> {
  let summary = "Abs operation";
  let description = [{
    def NotARecord : Fake<"x">;
    Example: %r = stablehlo.abs %x : tensor<3xi32>
  }];
}

let hasVerifier = 1 in {
  def StableHLO_DotOp : StableHLO_Op<"dot", [Pure]> {
    let summary = "Dot operation";
  }
}

let cppNamespace = "::mlir::stablehlo",
    hasFolder = 1 in {
  def StableHLO_AddOp : StableHLO_Op<"add"> {}
}

def StablehloRefineShapesPass : Pass<"stablehlo-refine-shapes", "ModuleOp"> {
  let summary = "Refines shapes across a StableHLO program.";
}

multiclass Binary<string name> {
  def _I : Op<name>;
}
defm Sub : Binary<"subtract">;
#endif
`
  const units = tablegenUnits("stablehlo/dialect/StablehloOps.td", td, 220)
  const names = units.flatMap(u => u.text.split("\n")[0]!.replace(/^[^—]*— /, "").split(", "))
  for (const name of ["class StableHLO_Op", "StableHLO_AbsOp \"abs\"", "StableHLO_DotOp \"dot\"", "StableHLO_AddOp \"add\"", "StablehloRefineShapesPass \"stablehlo-refine-shapes\"", "multiclass Binary", "defm Sub \"subtract\""]) assert.ok(names.includes(name), `${name} in ${names.join(" | ")}`)
  assert.ok(!names.includes("NotARecord"), "text in code blocks is not a record")
  assert.ok(!units.some(u => /\b_I\b/.test(u.heading[1]!.split(":")[0]!)), "records inside a multiclass are members, not top-level records")
  assert.match(units.find(u => /StableHLO_AbsOp/.test(u.heading[1]!))!.text, /Element-wise absolute value/)
  assert.ok(codeUnits("Passes.td", "def P : Pass<\"p-flag\"> {}\n").some(u => /P "p-flag"/.test(u.heading[1]!)))
})

test("license headers and long #include runs shrink, and line numbers stay right", () => {
  const lines = ["/* Copyright 2017 The OpenXLA Authors.", "", "Licensed under the Apache License, Version 2.0.", "==============*/", "", ...Array.from({ length: 30 }, (_, k) => `#include "xla/h${k}.h"`), "", "namespace xla {", "", "int Answer() {", "  return 42;", "}", "", "}  // namespace xla"]
  const trimmed = trimBoilerplate(lines, "c")
  assert.equal(trimmed.length, lines.length)
  assert.equal(trimmed[0], "// (license header, lines 1–4)")
  assert.equal(trimmed.filter(line => line.startsWith("#include")).length, 12)
  assert.match(trimmed.join("\n"), /\/\/ … 18 more #include lines \(lines 18–35\)/)
  // Small units, so that Answer gets one of its own and shows its own line.
  const unit = codeUnits("xla/service/answer.cc", lines.join("\n"), 80).find(u => /Answer/.test(u.heading[1]!))!
  assert.match(unit.heading[1]!, new RegExp(`^Answer \\(line ${lines.indexOf("int Answer() {") + 1}\\)`))
  assert.deepEqual(trimBoilerplate(["// Not a license, just a note.", "// Second line.", "// Third.", "// Fourth.", "int x;"], "c")[0], "// Not a license, just a note.", "only license comments shrink")
})

test("a source tree keeps only the listed paths and indexes code and READMEs", async () => {
  const root = await scratch()
  await mkdir(join(root, "core", "mem"), { recursive: true })
  await mkdir(join(root, "tests"), { recursive: true })
  await writeFile(join(root, "README.md"), "# Odin\n\nA language for high performance, built for the joy of programming and data-oriented design.\n")
  await writeFile(join(root, "core", "mem", "a.odin"), "package mem\n\n// Pool allocator.\nPool :: struct { x: int }\n")
  await writeFile(join(root, "core", "mem", "image.png"), "x")
  await writeFile(join(root, "tests", "t.odin"), "package t\nnot_wanted :: proc() {}\n")
  const units = await sourceTreeUnits(root, { paths: ["core", "README.md"] })
  const text = units.map(u => `${u.heading.join(" > ")}\n${u.text}`).join("\n")
  assert.match(text, /core\/mem\/a\.odin/)
  assert.match(text, /Pool allocator/)
  assert.match(text, /README\.md/)
  assert.doesNotMatch(text, /not_wanted|image\.png/)
  const lib = new Library(await scratch(), async () => undefined)
  await lib.sync([{ id: "references", name: "Free", sources: [{ id: "odin-src", title: "Odin source", kind: "source-tree", path: root, version: "dev-2026-11", paths: ["core"] }] }])
  const hit = (await lib.search("pool allocator", { mode: "keyword" })).hits[0]!
  assert.equal(hit.source, "odin-src")
  assert.match(hit.where, /core\/mem\/a\.odin/)
  assert.equal((await lib.stored())[0]!.meta.edition, "dev-2026-11")
})

test("an upgrade that changes how files are read re-reads only the trees that contain such files", async () => {
  const root = await scratch()
  await writeFile(join(root, "module.jai"), "report :: () {\n    log_error(#string END\ntext\nEND, 1);\n}\nlater :: 2;\n")
  await writeFile(join(root, "a.odin"), "package a\n\nPool :: struct { x: int }\n")
  await writeFile(join(root, "ops.py"), "def add(a, b):\n    return a + b\n")
  await writeFile(join(root, "Ops.td"), "def AddOp : Base_Op<\"add\"> {}\n")
  await writeFile(join(root, "mps.jl"), "\"\"\"An MPS.\"\"\"\nstruct MPS\n    data::Vector{Any}\nend\n\nlength(m::MPS) = length(m.data)\n")
  await writeFile(join(root, "Ipc_A.thy"), "theory Ipc_A\nimports Main\nbegin\n\ndefinition\n  send :: \"nat\"\nwhere\n  \"send = 1\"\n\nend\n")
  const data = await scratch()
  const tree = (id: string, file: string, ext: string) => ({ id, title: id, kind: "source-tree" as const, path: root, version: "abc", paths: [file], extensions: [ext] })
  const sources = [tree("jai-v3", "module.jai", ".jai"), tree("jai-v4", "module.jai", ".jai"), tree("odin-v3", "a.odin", ".odin"), tree("py-v4", "ops.py", ".py"), tree("td-v3", "Ops.td", ".td"), tree("odin-v1", "a.odin", ".odin"), tree("jl-v5", "mps.jl", ".jl"), tree("py-v5", "ops.py", ".py"), tree("thy-v6", "Ipc_A.thy", ".thy"), tree("py-v6", "ops.py", ".py")]
  const library = new Library(data, async () => undefined)
  assert.equal((await library.sync([{ id: "references", name: "Free", sources }])).added, 10)
  // What older releases stored: the same fingerprints with an older format token (v3 before 1.7.8, v4 before 1.8.0,
  // v5 before 1.9.0, v6 before 1.10.0; "v1" never existed, so it is read again to be safe).
  const { readFile: read, writeFile: write } = await import("node:fs/promises")
  const stored = async (id: string) => JSON.parse((await read(join(data, "library", "sources", `references--${id}.jsonl`), "utf8")).split("\n")[0]!) as { fingerprint: string; indexedAt: string }
  for (const [id, token] of [["jai-v3", "v3"], ["jai-v4", "v4"], ["odin-v3", "v3"], ["py-v4", "v4"], ["td-v3", "v3"], ["odin-v1", "v1"], ["jl-v5", "v5"], ["py-v5", "v5"], ["thy-v6", "v6"], ["py-v6", "v6"]]) {
    const file = join(data, "library", "sources", `references--${id}.jsonl`)
    const [first, ...rest] = (await read(file, "utf8")).split("\n")
    const item = JSON.parse(first!) as { fingerprint: string; indexedAt: string }
    assert.match(item.fingerprint, /:v7$/)
    item.fingerprint = item.fingerprint.replace(/:v7$/, `:${token}`)
    item.indexedAt = "2026-01-01T00:00:00.000Z"
    await write(file, [JSON.stringify(item), ...rest].join("\n"))
    await rm(join(data, "library", "info", `references--${id}.json`), { force: true })
  }
  const report = await new Library(data, async () => undefined).sync([{ id: "references", name: "Free", sources }])
  assert.deepEqual({ updated: report.updated, unchanged: report.unchanged }, { updated: 6, unchanged: 4 })
  const reread = [] as string[]
  for (const source of sources) {
    const item = await stored(source.id)
    assert.match(item.fingerprint, /:v7$/, `${source.id} has the current format afterwards`)
    if (item.indexedAt !== "2026-01-01T00:00:00.000Z") reread.push(source.id)
  }
  assert.deepEqual(reread, ["jai-v3", "py-v4", "td-v3", "odin-v1", "jl-v5", "thy-v6"], "Jai (since v3), Python and TableGen (since v4), Julia (since v5), Isabelle (since v6) and an unknown format are read again; Odin, current Jai and Python since v5 keep their sections")
  const again = await new Library(data, async () => undefined).sync([{ id: "references", name: "Free", sources }])
  assert.deepEqual({ updated: again.updated, unchanged: again.unchanged }, { updated: 0, unchanged: 10 })
})

test("Julia splits into top-level definitions with their docstrings; strings, comments and blocks don't confuse it", () => {
  const julia = `module Nets
using LinearAlgebra

#= A block comment #= nested =# that hides
function hidden(x) end
=#

"""
    contract(A, B)

Contracts shared indices; the string has an "end" and a (.
"""
function contract(A::ITensor, B::ITensor)
    s = "begin end function"
    for i in 1:3
        A[end] = B[begin]  # end and begin inside brackets are indices
    end
    function helper(x)
        return x'  # adjoint, not a character
    end
    return helper(A)
end

Base.:*(A::ITensor, B::ITensor) = contract(A, B)
dim(i::Index) = i.space
const IDType = UInt64
mutable struct Box{T} <: AbstractBox
    x::T
end
abstract type AbstractMPS end
@inline function fast(x) x end
macro ts_str(s)
    return :(TagSet($s))
end
c = 'a'
@doc "documented later" later
later(x) = x
end
`
  const units = juliaUnits("src/Nets.jl", julia, 140)
  const headings = units.map(u => u.heading[1]!).join(" | ")
  for (const name of ["module Nets", "contract", "Base.:*", "dim", "IDType", "Box", "AbstractMPS", "fast", "@ts_str", "later"]) assert.ok(headings.includes(name), `${name} in: ${headings}`)
  for (const name of ["hidden", "s", "c", "helper"]) assert.ok(!units.some(u => u.heading[1]!.split(/[,:(]/)[0]!.trim() === name), `${name} must not be a declaration: ${headings}`)
  // A long definition is split into parts; together they hold its docstring and its nested function.
  const contract = units.filter(u => u.heading[1]!.startsWith("contract")).map(u => u.text).join("\n")
  assert.match(contract, /Contracts shared indices/, "the docstring belongs to the function after it")
  assert.ok(units.some(u => u.heading[1]!.startsWith("contract: helper")), `a nested function is a searchable member: ${headings}`)
  assert.equal(units.find(u => u.heading[1]!.startsWith("contract"))!.heading[1], "contract (line 8)", "the unit starts at the docstring")
  assert.equal(juliaDeclaration("f(x)::Int where {T} = 1"), "f")
  assert.equal(juliaDeclaration("(obj::Callable)(x) = obj.f(x)"), "(obj::Callable)")
  assert.equal(juliaDeclaration(`@testset "" begin`, "index semantics"), `@testset "index semantics"`)
  assert.equal(juliaDeclaration("x = 3"), undefined)
  assert.equal(juliaDeclaration("if x == 3"), undefined)
  assert.equal(juliaDeclaration("using LinearAlgebra"), undefined)
  // .jl goes through codeUnits too (source trees, single files).
  assert.ok(codeUnits("x.jl", "foo(x) = x\nbar = 3\n").some(u => /foo/.test(u.heading[1]!)))
})

test("opt-in file types are indexed only when a reference lists them; entries without a dot name whole files", async () => {
  const root = await scratch()
  for (const rel of ["a.c", "Ipc.thy", "api.xml", "ROOT", "Makefile", "docs/x.md", "notes.txt", "deep/ROOT"]) {
    await mkdir(join(root, rel, ".."), { recursive: true })
    await writeFile(join(root, rel), "x\n")
  }
  const rels = async (extensions?: string[]) => (await sourceTreeFiles(root, { ...(extensions && { extensions }) })).map(file => file.rel).sort()
  assert.deepEqual(await rels(), ["a.c", "docs/x.md"], "without a list: code files and Markdown, no proofs, XML or named files")
  assert.deepEqual(await rels(["ROOT"]), ["ROOT", "a.c", "deep/ROOT", "docs/x.md"], "a file name adds those files and keeps every code type")
  assert.deepEqual(await rels([".thy", ".XML", "ROOT"]), ["Ipc.thy", "ROOT", "api.xml", "deep/ROOT", "docs/x.md"], "listed types (any case) replace the code types")
  assert.ok(OPT_IN_FILES.has(".thy") && OPT_IN_FILES.has(".s") && !OPT_IN_FILES.has(".c"))
})

test("paths take * patterns: a pattern stays at its depth unless it has **; overlapping paths list a file once", async () => {
  const root = await scratch()
  for (const rel of ["spec/A.thy", "spec/sub/B.thy", "docs/one.md", "docs/sub/two.md", "top.xml", "deep/x/ROOT", "src/a.c"]) {
    await mkdir(join(root, rel, ".."), { recursive: true })
    await writeFile(join(root, rel), "x\n")
  }
  const files = await sourceTreeFiles(root, { paths: ["spec/*.thy", "docs/*.md", "*.xml", "**/ROOT", "spec/", "spec/A.thy"], extensions: [".thy", ".xml", "ROOT"] })
  assert.deepEqual(files.map(file => file.rel).sort(), ["deep/x/ROOT", "docs/one.md", "spec/A.thy", "spec/sub/B.thy", "top.xml"])
  const deep = await sourceTreeFiles(root, { paths: ["spec/**/*.thy"], extensions: [".thy"] })
  assert.deepEqual(deep.map(file => file.rel).sort(), ["spec/A.thy", "spec/sub/B.thy"])
  assert.deepEqual(await sourceTreeFiles(root, { paths: ["nothing/*.thy"], extensions: [".thy"] }), [], "a pattern under a missing folder")
  await mkdir(join(root, "crates/one/src"), { recursive: true })
  await writeFile(join(root, "crates/one/src/lib.rs"), "pub fn one() {}\n")
  assert.deepEqual((await sourceTreeFiles(root, { paths: ["crates/*"] })).map(file => file.rel), ["crates/one/src/lib.rs"], "a pattern that matches a folder takes all of it")
})

test("Isabelle theories split at top-level commands; text, quotes and comments never start one", () => {
  const thy = [
    "(*", " * Copyright 2014, General Dynamics C4 Systems", " *", " * SPDX-License-Identifier: GPL-2.0-only", " *)", "",
    "chapter \"IPC\"", "", "theory Ipc_A", "imports Tcb_A", "begin", "",
    "section \\<open>Getting the message info\\<close>", "",
    "definition", "  get_message_info :: \"obj_ref \\<Rightarrow> nat\"", "where", "  \"get_message_info t \\<equiv>", "lemma_like_word t\"", "",
    "text \\<open>Capabilities can be transferred.", "lemma inside_text: the margin does not matter here", "\\<close>", "",
    "(* lemma commented_out: \"x\" *)", "lemma send_ipc_valid[wp]:", "  \"\\<lbrace>P\\<rbrace> send \\<lbrace>P\\<rbrace>\"", "  by simp", "",
    "crunch getMessageInfo, setExtraBadge", "  for inv[wp]: P", "", "crunch typ_at[wp]: setExtraBadge \"P\"", "", "end",
  ].join("\n")
  const units = isabelleUnits("spec/abstract/Ipc_A.thy", thy, 40)
  const names = units.map(unit => unit.heading[1]!).join("\n")
  for (const name of ["chapter IPC", "theory Ipc_A", "section Getting the message info", "definition get_message_info", "text Capabilities can be transferred.", "lemma send_ipc_valid", "crunch getMessageInfo, setExtraBadge for inv", "crunch typ_at: setExtraBadge"]) assert.match(names, new RegExp(name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")), name)
  assert.doesNotMatch(names, /inside_text|commented_out|lemma_like_word/)
  assert.match(units[0]!.text, /\(\* license header, lines 1–5 \*\)/)
  assert.doesNotMatch(units.map(unit => unit.text).join("\n"), /General Dynamics/)
  // Session files (ROOT) go the same way.
  assert.ok(codeUnits("proof/ROOT", "chapter \"Proofs\"\n\nsession Refine = BaseRefine +\n  theories \"Refine\"\n", 20).some(unit => /session Refine/.test(unit.heading[1]!)))
})

test("literate Haskell keeps a signature, its equations and the prose before it in one unit", () => {
  const lhs = [
    "%", "% Copyright 2014, General Dynamics C4 Systems", "%", "% SPDX-License-Identifier: GPL-2.0-only", "%", "",
    "This module specifies endpoints.", "", "> module SEL4.Object.Endpoint (sendIPC) where", "", "> import SEL4.Machine", "",
    "This function performs an IPC send operation.", "",
    "> sendIPC :: Bool -> PPtr TCB -> Kernel ()", "", "The blocking case queues the thread.", "",
    "> sendIPC True thread = queue thread", "> sendIPC False _ = return ()", "",
    "An endpoint is idle when no thread waits.", "", "> data Endpoint = IdleEP | SendEP [PPtr TCB]", "",
    "> isIdle :: Endpoint -> Bool", "> isIdle IdleEP = True", "> isIdle _ = False",
  ].join("\n")
  const units = haskellUnits("src/SEL4/Object/Endpoint.lhs", lhs, 200)
  const names = units.map(unit => unit.heading[1]!)
  assert.equal(names.filter(name => /sendIPC/.test(name)).length, 1, names.join(" | "))
  assert.ok(names.some(name => /data Endpoint/.test(name)) && names.some(name => /isIdle/.test(name)), names.join(" | "))
  const send = units.find(unit => /sendIPC/.test(unit.heading[1]!))!
  assert.match(send.text, /This function performs an IPC send operation\.[\s\S]*sendIPC ::[\s\S]*sendIPC False/)
  assert.doesNotMatch(units.find(unit => /^\(file header\)/.test(unit.heading[1]!))!.text, /IPC send operation/)
  assert.doesNotMatch(units.map(unit => unit.text).join("\n"), /General Dynamics/)
  assert.ok(codeUnits("Main.hs", "module Main where\n\n-- | The answer.\nanswer :: Int\nanswer = 42\n").some(unit => /answer/.test(unit.heading[1]!)))
})

test("XML descriptions, bitfield specs, assembly and makefiles are split at their own markers", () => {
  const xml = "<?xml version=\"1.0\" ?>\n<!--\n     Copyright 2020, Data61, CSIRO\n     SPDX-License-Identifier: BSD-2-Clause\n-->\n<api name=\"ObjectApi\">\n    <interface name=\"seL4_TCB\" manual_name=\"TCB\">\n        <method id=\"TCBConfigure\" name=\"Configure\">\n            <brief>Set the parameters of a TCB</brief>\n        </method>\n    </interface>\n</api>\n"
  const names = xmlUnits("libsel4/include/interfaces/object-api.xml", xml, 40).map(unit => unit.heading[1]!).join("\n")
  assert.match(names, /interface seL4_TCB/)
  assert.match(names, /method TCBConfigure/)
  assert.ok(codeUnits("hello.system", "<system>\n  <protection_domain name=\"hello\" priority=\"1\">\n  </protection_domain>\n</system>\n").some(unit => /protection_domain hello/.test(unit.heading[1]!)))
  const bf = codeUnits("structures_64.bf", "--\n-- Copyright 2020, Data61\n--\n-- SPDX-License-Identifier: GPL-2.0-only\n--\nblock null_cap {\n    padding 64\n    field capType 5\n}\n\n-- an endpoint\nblock endpoint_cap {\n    field capEPBadge 64\n}\ntagged_union cap capType {\n    tag null_cap 0\n}\n", 30).map(unit => unit.heading[1]!).join("\n")
  for (const name of ["block null_cap", "block endpoint_cap", "tagged_union cap"]) assert.match(bf, new RegExp(name))
  const asm = codeUnits("traps.S", "#include <config.h>\n\nBEGIN_FUNC(arm_vector_table)\n    b invalid\nEND_FUNC(arm_vector_table)\n\ncur_el_da:\n    b handle\n", 20).map(unit => unit.heading[1]!).join("\n")
  assert.match(asm, /arm_vector_table/)
  assert.match(asm, /cur_el_da/)
  const mk = codeUnits("serial.mk", "IMAGES := a.elf b.elf\nCFLAGS += -Wall\n\n${IMAGES}: libsddf.a\n\tcc -o $@\n\n$(SYSTEM_FILE): meta.py\n\tpython meta.py\n\nqemu: loader.img\n\tqemu-system-aarch64\n", 20).map(unit => unit.heading[1]!).join("\n")
  for (const name of ["${IMAGES}", "$(SYSTEM_FILE)", "qemu"]) assert.match(mk, new RegExp(name.replace(/[$(){}]/g, "\\$&")))
  assert.doesNotMatch(mk, /IMAGES :=|CFLAGS/)
})

test("exclude patterns: ** spans any number of folders, * stays within one name", async () => {
  const root = await scratch()
  for (const rel of ["a/x.c", "a/b/c/y.c", "a/b/keep.h", "a/b/Passes.td", "mods/one/examples/e.py", "mods/one/deep/examples/f.py", "z/license.txt", "z/q/r/LICENSE.txt"]) {
    await mkdir(join(root, rel, ".."), { recursive: true })
    await writeFile(join(root, rel), "x = 1\n")
  }
  const files = await sourceTreeFiles(root, { exclude: ["a/**/*.c", "mods/*/examples", "**/license.txt", "**/LICENSE.txt"], extensions: [".c", ".h", ".td", ".py", ".txt"] })
  assert.deepEqual(files.map(file => file.rel).sort(), ["a/b/Passes.td", "a/b/keep.h", "mods/one/deep/examples/f.py"])
})

test("source trees skip unit tests unless the reference keeps a test folder on purpose", async () => {
  const root = await scratch()
  await mkdir(join(root, "pkg", "tests"), { recursive: true })
  await mkdir(join(root, "keep", "tests"), { recursive: true })
  await writeFile(join(root, "pkg", "api.py"), "def put_model(m):\n    \"\"\"Copies a model to the GPU.\"\"\"\n    return m\n")
  await writeFile(join(root, "pkg", "api_test.py"), "def test_put_model():\n    put_model(1)\n")
  await writeFile(join(root, "pkg", "tests", "t.py"), "def helper_in_tests():\n    pass\n")
  await writeFile(join(root, "keep", "tests", "keywords.py"), "def wanted_keyword():\n    pass\n")
  const text = (await sourceTreeUnits(root, { paths: ["pkg", "keep/tests"] })).map(u => u.text).join("\n")
  assert.match(text, /Copies a model/)
  assert.match(text, /wanted_keyword/)
  assert.doesNotMatch(text, /test_put_model|helper_in_tests/)
})

test("Jai source splits into top-level declarations; comments, strings and here-strings don't confuse it", () => {
  const jai = `#import "Basic";
#load "other.jai";

/* A block comment /* with a nested one */ that hides this := 1; */

// Vector2 is a pair of floats.
Vector2 :: struct {
    x: float;
    y: float = 1;
}

operator + :: (a: Vector2, b: Vector2) -> Vector2 { return .{a.x + b.x, a.y + b.y}; }

HELP :: #string DONE
not_a_declaration :: 42;
  inner :: () {
DONE

// Counts things; the string below contains a brace "{" that must not open a block.
count :: (items: [] int) -> int {
    s := "{";
    for items { if it > 0 then continue; }
    return items.count;
}

#if OS == .WINDOWS {
    windows_only :: () {}
} else {
    elsewhere :: () {}
}

macro_like :: () #expand { \`defer print("x"); }
global_counter: int;
Mode :: enum u8 { FAST; SLOW; }
#scope_file
private_helper :: () {}
`
  const units = jaiUnits("modules/Example/module.jai", jai, 120)
  const headings = units.map(u => u.heading[1]!).join(" | ")
  for (const name of ["#import \"Basic\"", "#load \"other.jai\"", "Vector2", "operator +", "HELP", "count", "windows_only", "elsewhere", "macro_like", "global_counter", "Mode", "#scope_file", "private_helper"]) assert.ok(headings.includes(name), `${name} in: ${headings}`)
  for (const name of ["not_a_declaration", "inner", "this", "s", "x"]) assert.ok(!units.some(u => u.heading[1]!.split(/[,:(]/)[0]!.trim() === name), `${name} must not be a declaration: ${headings}`)
  const vector = units.find(u => u.heading[1]!.startsWith("Vector2"))!
  assert.match(vector.text, /Vector2 is a pair of floats/)
  assert.match(vector.text, /^modules\/Example\/module\.jai:\d+ — Vector2, x, y/)
  assert.match(units.find(u => u.heading[1]!.startsWith("count"))!.text, /Counts things/)
  assert.equal(jaiDeclarationName("    x := 5;"), "x")
  assert.equal(jaiDeclarationName("a, b :: 1, 2;"), "a,b")
  assert.equal(jaiDeclarationName("if x == 3 { print(\"a: b\"); }"), undefined)
  assert.equal(jaiDeclarationName("#run main();"), "#run main")
  // The generic splitter is used for .jai through codeUnits too.
  assert.ok(codeUnits("x.jai", "foo :: () {}\nbar :: 3;\n").some(u => /foo/.test(u.heading[1]!)))
  // Code after a here-string's terminator on the same line still counts: here it closes the call. 1.7.7 skipped the
  // whole line, so every later declaration of the file became part of `report` (seen in forbear.jai).
  const after = jaiUnits("after.jai", `report :: (n: int) {
    log_error(#string END
Too many (%), keep it under %.
END, n, LIMIT);
}

LIMIT :: 8;

next_proc :: () {
    print(#string X
one
    X);
}

last :: 3;
`, 120)
  // Small neighbours share a section ("report, LIMIT (line 1)"): every declaration must be named in some heading.
  const names = after.flatMap(u => u.heading[1]!.replace(/\s*\(line \d+\).*$/, "").split(/,\s*/))
  assert.deepEqual(names, ["report", "LIMIT", "next_proc", "last"])
})

test("a changelog becomes one section per version", () => {
  const text = `Version: beta 0.2.032, 26 November 2026
---------------------

modules/Basic:
    Renamed the 'initialized' parameter of New to 'initialize'.

Version: beta 0.2.031, 25 November 2026
---------------------
Array literals no longer need the dot: values: [] int = [1, 4, 9];
`
  const units = changelogUnits(text)
  assert.deepEqual(units.map(u => u.heading), [["Version: beta 0.2.032, 26 November 2026"], ["Version: beta 0.2.031, 25 November 2026"]])
  assert.match(units[0]!.text, /initialize/)
  assert.match(units[1]!.text, /Array literals/)
  assert.deepEqual(changelogUnits("## 1.2.0 - 2026-01-02\n\n- Faster things here.\n\n## 1.1.0\n\n- Older notes go here.\n").map(u => u.heading[0]), ["1.2.0 - 2026-01-02", "1.1.0"])
})

test("one library per data folder per process; info without texts; no rebuild when nothing changed; old temp files go", async () => {
  const data = await scratch()
  const runtime = async () => undefined
  assert.equal(Library.shared(data, runtime), Library.shared(join(data, "."), runtime), "the same data folder gives the same library")
  assert.notEqual(Library.shared(data, runtime), Library.shared(await scratch(), runtime))
  const library = new Library(data, runtime)
  const folder = await libraryFolder()
  const sources = await folderSources(folder)
  await library.sync([{ id: "mine", name: "Mine", sources }])
  const info = await library.stored()
  assert.equal(info.length, 3)
  assert.ok(info.every(item => typeof item.sections === "number" && !("units" in item)), "stored() returns no section texts")
  assert.equal(info.find(item => item.meta.id === "welch")!.sections, 2)
  // Unchanged: the index files are not rewritten.
  const { readdir, stat: statFile, utimes } = await import("node:fs/promises")
  const indexFile = join(data, "library", "index-v3.json")
  const before = (await statFile(indexFile)).mtimeMs
  await new Promise(r => setTimeout(r, 30))
  assert.equal((await library.sync([{ id: "mine", name: "Mine", sources }])).unchanged, 3)
  assert.equal((await statFile(indexFile)).mtimeMs, before, "no rebuild when nothing changed")
  // A new library instance (another process) reads the same index.
  assert.equal((await new Library(data, runtime).search("bootstrap resample", { mode: "keyword" })).hits[0]?.source, "notes")
  // Leftovers of interrupted writes older than 10 minutes are removed on the next sync.
  const old = join(data, "library", "index-v3.json.12345.abcd.tmp")
  await writeFile(old, "x")
  const past = new Date(Date.now() - 3600_000)
  await utimes(old, past, past)
  const fresh = join(data, "library", "index-v3.json.99999.abcd.tmp")
  await writeFile(fresh, "x")
  await library.sync([{ id: "mine", name: "Mine", sources }])
  const names = await readdir(join(data, "library"))
  assert.ok(!names.includes("index-v3.json.12345.abcd.tmp"), names.join(", "))
  assert.ok(names.includes("index-v3.json.99999.abcd.tmp"), "a recent temp file may belong to a running write")
})

test("copies of this module side by side (OpenCode loads one per project location) share one library safely", async () => {
  const data = await scratch()
  const runtime = async () => undefined
  const copy = await import(`./library.ts?copy=${Date.now()}`) as { Library: typeof Library }
  assert.notEqual(copy.Library, Library, "a separate copy of the module")
  // 1.7.0-1.7.2: the second copy threw "Cannot access invalid private field" here and the plugin disabled itself.
  const first = Library.acquire(data, runtime)
  const second = copy.Library.acquire(data, runtime)
  assert.equal(second, first, "both copies use the same library")
  const folder = await libraryFolder()
  await second.sync([{ id: "mine", name: "Mine", sources: await folderSources(folder) }])
  assert.equal((await first.search("bootstrap resample", { mode: "keyword" })).hits[0]?.source, "notes")
  second.release()
  assert.equal(Library.shared(data, runtime), first, "still shared while one copy uses it")
  first.release()
  assert.notEqual(Library.shared(data, runtime), first, "let go after the last release")
})

test("updates run one at a time; a waiting update reads its libraries when it starts, and later requests join it", async () => {
  // 1.7.7: a request queued behind a running update kept the libraries from when it was made, so an older request
  // could run last and drop what a newer one added (until the next hourly check).
  const folder = await libraryFolder()
  const sources = await folderSources(folder)
  let engineReady = () => {}
  const engine = new Promise<undefined>(resolve => { engineReady = () => resolve(undefined) })
  const library = new Library(await scratch(), () => engine)
  const first = library.sync([{ id: "mine", name: "Mine", sources: sources.slice(1) }])
  for (let i = 0; i < 400 && library.progress?.step !== "Building the index"; i++) await new Promise(r => setTimeout(r, 25))
  assert.equal(library.progress?.step, "Building the index", "the first update waits for the search engine")
  const reads: string[] = []
  const older = library.reconcile(async () => { reads.push("older"); return [{ id: "mine", name: "Mine", sources: sources.slice(1) }] })
  const newer = library.reconcile(async () => { reads.push("newer"); return [{ id: "mine", name: "Mine", sources }] })
  assert.equal(newer, older, "a request made while another waits joins it")
  await new Promise(r => setTimeout(r, 50))
  assert.deepEqual(reads, [], "a waiting update has not read its libraries yet")
  assert.ok(library.updating)
  engineReady()
  assert.equal((await first).added, 2)
  const result = await newer
  assert.deepEqual(reads, ["newer"], "only the latest request's libraries are read, when the update starts")
  assert.equal(result.libraries[0]!.sources.length, 3, "the libraries it synced")
  assert.equal(result.report.added, 1)
  assert.equal((await library.stored()).length, 3)
  assert.equal((await library.search("bootstrap resample", { mode: "keyword" })).hits[0]?.source, "notes")
  assert.ok(!library.updating)
  assert.equal(library.progress, undefined)
  // Asked again while an update with the same libraries runs: the waiting request reuses its result.
  const again = library.reconcile([{ id: "mine", name: "Mine", sources }])
  const same = library.reconcile(async () => [{ id: "mine", name: "Mine", sources }])
  assert.equal(await same, await again, "same libraries as the update before it: its result")
})

test("search spreads results over sources, but goes deep when sources are named", async () => {
  const chapters = Array.from({ length: 6 }, (_, i) => `# Chapter ${i}\n\n${"Temporary storage is reset every frame by the allocator. ".repeat(3)}`).join("\n\n")
  const one = await scratch(), two = await scratch()
  await writeFile(join(one, "book.md"), chapters)
  await writeFile(join(one, "catalog.json"), JSON.stringify({ sources: [{ file: "book.md", fields: ["games"] }] }))
  await writeFile(join(two, "guide.md"), chapters)
  await writeFile(join(two, "catalog.json"), JSON.stringify({ sources: [{ file: "guide.md", fields: ["engines"] }] }))
  const library = new Library(await scratch(), async () => undefined)
  await library.sync([{ id: "a", name: "A", sources: [...await folderSources(one), ...await folderSources(two)] }])
  const perSource = (hits: { source: string }[]) => hits.reduce((map, hit) => map.set(hit.source, (map.get(hit.source) ?? 0) + 1), new Map<string, number>())
  const plain = (await library.search("temporary storage allocator", { mode: "keyword" })).hits
  assert.deepEqual([...perSource(plain).values()].sort(), [2, 4], "the best-matching source gives up to 4 sections, the others 2")
  assert.equal((await library.search("temporary storage allocator", { mode: "keyword", sources: ["book"], limit: 5 })).hits.length, 5, "all requested depth from a named source")
  // A field ranks its sources first and makes them the best source; the others still come.
  for (const [field, first] of [["engines", "guide"], ["games", "book"]] as const) {
    const hits = (await library.search("temporary storage allocator", { mode: "keyword", fields: [field] })).hits
    assert.equal(hits[0]!.source, first, `field ${field}`)
    assert.deepEqual(Object.fromEntries(perSource(hits)), { [first]: 4, [first === "book" ? "guide" : "book"]: 2 }, `field ${field}`)
  }
})

test("a catalog entry can make a sub-folder one source-tree source; edits inside it are noticed", async () => {
  const folder = await scratch()
  await mkdir(join(folder, "way-to-jai", "book"), { recursive: true })
  await mkdir(join(folder, "way-to-jai", "examples"), { recursive: true })
  await mkdir(join(folder, "junk"), { recursive: true })
  await writeFile(join(folder, "way-to-jai", "book", "ch1.md"), `# Polymorphic procedures\n\n${"Use $T to make a procedure polymorphic over a type. ".repeat(3)}`)
  await writeFile(join(folder, "way-to-jai", "examples", "poly.jai"), "// Squares anything with a * operator.\nsquare :: (x: $T) -> T { return x * x; }\n")
  await writeFile(join(folder, "junk", "notes.md"), "# Junk\n\nShould not be indexed because the folder is skipped.\n")
  await writeFile(join(folder, "blog.md"), `# Advent of code in Jai\n\n${"Notes from solving puzzles in Jai. ".repeat(4)}`)
  await writeFile(join(folder, "catalog.json"), JSON.stringify({ sources: [
    { file: "way-to-jai", kind: "source-tree", id: "the-way-to-jai", title: "The Way to Jai", paths: ["book", "examples"], extensions: [".jai"], status: "dated", note: "parts predate beta 0.2" },
    { file: "junk", skip: true },
  ] }))
  const sources = await folderSources(folder)
  assert.deepEqual(sources.map(s => [s.id, s.kind]), [["the-way-to-jai", "source-tree"], ["blog", "file"]])
  const library = new Library(await scratch(), async () => undefined)
  await library.sync([{ id: "mine", name: "Mine", sources }])
  const hit = (await library.search("square polymorphic $T", { mode: "keyword", sources: ["the-way-to-jai"] })).hits
  assert.ok(hit.some(h => /examples\/poly\.jai/.test(h.where)), JSON.stringify(hit))
  assert.match(hit[0]!.note ?? "", /dated: parts predate beta 0\.2/)
  // A change deep inside the tree (the folder's own mtime may not change) re-indexes it.
  await new Promise(r => setTimeout(r, 20))
  await writeFile(join(folder, "way-to-jai", "examples", "poly.jai"), "// Cubes anything.\ncube :: (x: $T) -> T { return x * x * x; }\n")
  const report = await library.sync([{ id: "mine", name: "Mine", sources: await folderSources(folder) }])
  assert.equal(report.updated, 1)
  assert.equal((await library.search("cube", { mode: "keyword" })).hits[0]?.source, "the-way-to-jai")
})
