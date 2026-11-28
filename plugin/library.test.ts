import { after, test } from "node:test"
import assert from "node:assert/strict"
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { Backend } from "./backend.js"
import { changelogUnits, chunk, cleanPages, codeUnits, excerpt, folderSources, gnuplotDocUnits, htmlToText, jaiDeclarationName, jaiUnits, Library, markdownUnits, pdfUnits, sourceTreeUnits } from "./library.js"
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
  assert.equal((await library.search("stepwise", { mode: "keyword", fields: ["biology"] })).hits.length, 0)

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

test("after the 1.7.8 upgrade only Jai source trees are read again (their splitting was fixed)", async () => {
  const root = await scratch()
  await writeFile(join(root, "module.jai"), "report :: () {\n    log_error(#string END\ntext\nEND, 1);\n}\nlater :: 2;\n")
  await writeFile(join(root, "a.odin"), "package a\n\nPool :: struct { x: int }\n")
  const data = await scratch()
  const sources = [
    { id: "jai-tree", title: "Jai tree", kind: "source-tree", path: root, version: "abc", paths: ["module.jai"], extensions: [".jai"] },
    { id: "odin-tree", title: "Odin tree", kind: "source-tree", path: root, version: "abc", paths: ["a.odin"], extensions: [".odin"] },
  ] as const
  const library = new Library(data, async () => undefined)
  assert.equal((await library.sync([{ id: "references", name: "Free", sources }])).added, 2)
  // What 1.7.7 stored: the same fingerprints with the old tree token.
  const { readFile: read, writeFile: write } = await import("node:fs/promises")
  for (const id of ["jai-tree", "odin-tree"]) {
    const file = join(data, "library", "sources", `references--${id}.jsonl`)
    const [first, ...rest] = (await read(file, "utf8")).split("\n")
    const item = JSON.parse(first!) as { fingerprint: string }
    item.fingerprint = item.fingerprint.replace(/:v4$/, ":v3")
    await write(file, [JSON.stringify(item), ...rest].join("\n"))
    await rm(join(data, "library", "info", `references--${id}.json`), { force: true })
  }
  const report = await new Library(data, async () => undefined).sync([{ id: "references", name: "Free", sources }])
  assert.deepEqual({ updated: report.updated, unchanged: report.unchanged }, { updated: 1, unchanged: 1 })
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
  const folder = await scratch()
  for (let i = 0; i < 6; i++) await writeFile(join(folder, `part${i}.md`), `# Allocators ${i}\n\n${"Temporary storage is reset every frame by the allocator. ".repeat(3)}`)
  await writeFile(join(folder, "catalog.json"), JSON.stringify({ sources: [] }))
  const one = await scratch()
  await writeFile(join(one, "book.md"), Array.from({ length: 6 }, (_, i) => `# Chapter ${i}\n\n${"Temporary storage is reset every frame by the allocator. ".repeat(3)}`).join("\n\n"))
  const library = new Library(await scratch(), async () => undefined)
  await library.sync([{ id: "a", name: "A", sources: await folderSources(one) }])
  assert.equal((await library.search("temporary storage allocator", { mode: "keyword" })).hits.length, 2, "two per source by default")
  assert.equal((await library.search("temporary storage allocator", { mode: "keyword", sources: ["book"], limit: 5 })).hits.length, 5, "all requested depth from a named source")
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
