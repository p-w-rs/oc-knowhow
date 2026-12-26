import { coalesced, SettingsStore } from "./settings.js"
import { after, before, test } from "node:test"
import assert from "node:assert/strict"
import { createServer, type Server } from "node:http"
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile, utimes } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import type { Plugin } from "@opencode/plugin"
import plugin, { createPlugin, parseOptions, PLUGIN_ID } from "./index.js"
import { compareJai, jaiSkillNote, VALIDATED_JAI } from "./jai.js"
import { Library } from "./library.js"
import { pdf } from "./testdocs.js"
import { ToolEnv } from "./toolenv.js"

const dirs: string[] = []
let server: Server, base = ""
/** The plugin's own bsdtar and curl, installed once per tools version and shared by the test runs. */
const TOOLS_DIR = fileURLToPath(new URL("../.local/test-tools/", import.meta.url))
before(async () => {
  // Tests never use a search engine oc-enhance downloaded on the machine running them (keyword ranking only).
  process.env.XDG_DATA_HOME = await mkdtemp(join(tmpdir(), "ockh-xdg-"))
  dirs.push(process.env.XDG_DATA_HOME)
  await new ToolEnv({ plugin: "oc-knowhow", manifestDir: fileURLToPath(new URL("../tools/", import.meta.url)), dir: TOOLS_DIR }).ensure(line => console.log(line))
  server = createServer((req, res) => {
    if (req.url === "/stats.pdf") { res.writeHead(200, { "content-type": "application/pdf" }); res.end(Buffer.from(pdf(["Effect sizes with confidence intervals should be reported instead of significance verdicts."]))); return }
    if (req.url === "/page.html") { res.writeHead(200, { "content-type": "text/html" }); res.end("<h1>Colour maps</h1><p>Perceptually uniform colour maps avoid distorting data; rainbow maps mislead readers.</p>"); return }
    res.writeHead(404); res.end()
  })
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve))
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
})
after(async () => { server.close(); await Promise.all(dirs.map(dir => rm(dir, { recursive: true, force: true }))) })
const scratch = async () => { const dir = await mkdtemp(join(tmpdir(), "ockh-")); dirs.push(dir); return dir }

async function host(options: { deny?: (path: string) => boolean; jaiRoot?: string; data?: string; references?: string; startupDelayMs?: number; factory?: () => Plugin.Plugin } = {}) {
  const data = options.data ?? await scratch()
  const referencesFile = join(data, "refs.json")
  await writeFile(referencesFile, options.references ?? JSON.stringify({ sources: [
    { id: "stats-guide", title: "Stats Guide", kind: "pdf", url: `${base}/stats.pdf`, status: "current", fields: ["statistics"], useFor: "reporting effects" },
    { id: "colour", title: "Colour Paper", kind: "html", url: `${base}/page.html`, status: "current", fields: ["visualization"] },
    { id: "online-book", title: "Online Book", kind: "link", url: "https://example.org/book", status: "current", fields: ["causal"] },
    { id: "broken", title: "Broken Link", kind: "pdf", url: `${base}/missing.pdf`, status: "current" },
  ] }))
  const tools = new Map<string, { execute: (input: unknown, context: unknown) => Promise<{ content: string }> }>()
  const skills: { id: string; content: string }[] = []
  const transforms: ((editor: any) => void)[] = [], skillTransforms: ((editor: any) => void)[] = []
  let rpc: any
  const sessionHooks: Record<string, (input: unknown) => Promise<void>> = {}
  const rebuild = () => { tools.clear(); for (const t of transforms) t({ add: (tool: any) => tools.set(tool.name, tool) }) }
  const rebuildSkills = () => { skills.length = 0; for (const t of skillTransforms) t({ add: (skill: any) => skills.push(skill) }) }
  const ctx = {
    // Tests never pick up a Jai compiler installed on the machine running them. The first background update waits an
    // hour unless a test asks for it, so tests that drive the library themselves are not raced by it.
    options: { dataDirectory: data, toolsDirectory: TOOLS_DIR, referencesFile, jaiRoot: options.jaiRoot ?? join(data, "no-jai"), startupDelayMs: options.startupDelayMs ?? 3_600_000 },
    permission: { assert: async (input: { resources: string[] }) => { if (options.deny?.(input.resources[0]!)) throw Object.assign(new Error("denied"), { name: "Permission.BlockedError" }) } },
    tool: { transform: async (cb: any) => { transforms.push(cb); rebuild(); return { dispose: async () => {} } }, reload: async () => rebuild() },
    skill: { transform: async (cb: any) => { skillTransforms.push(cb); rebuildSkills(); return { dispose: async () => {} } }, reload: async () => rebuildSkills() },
    rpc: { register: async (_: unknown, handlers: any) => { rpc = handlers; return { dispose: async () => {} } } },
    session: { hook: async (name: string, cb: any) => { sessionHooks[name] = cb; return { dispose: async () => {} } } },
  }
  const cleanup = await (options.factory ?? createPlugin)().setup(ctx as unknown as Plugin.Context) as () => Promise<void>
  const call = async (name: string, input: unknown) => (await tools.get(name)!.execute(input, { sessionID: "s", agent: "build", messageID: "m", id: "c", signal: new AbortController().signal })).content
  const until = async (check: () => Promise<boolean>) => { for (let i = 0; i < 400 && !(await check()); i++) await new Promise(r => setTimeout(r, 50)) }
  const system = async (tools?: Record<string, unknown>, kind = "context") => { const input = { sessionID: "s", system: [] as { text: string }[], tools }; await sessionHooks[kind]?.(input); return input.system.map(item => item.text).join("\n") }
  return { data, tools, skills, call, until, cleanup, system, rpc: () => rpc }
}

test("identity, tools, skills grouped by setting, example path filled in", async () => {
  assert.equal(plugin.id, PLUGIN_ID)
  assert.throws(() => parseOptions({ dataDirectory: "rel" }), /absolute/)
  assert.throws(() => parseOptions({ toolsDirectory: "rel" }), /toolsDirectory must be an absolute path/)
  assert.deepEqual(parseOptions({ toolsDirectory: "/x/tools" }), { toolsDirectory: "/x/tools" })
  const h = await host()
  assert.deepEqual([...h.tools.keys()].sort(), ["library_catalog", "library_read", "library_search"])
  const ids = h.skills.map(s => s.id)
  for (const id of ["datasets", "diagrams", "experiment-design", "field-methods", "gnuplot", "gpu-kernels", "ml-data", "ml-deploy", "ml-metrics", "ml-qat", "ml-training", "ml-tuning", "odin", "odin-performance", "odin-targets", "zenoh", "zenoh-ros2", "mcap", "c-platform", "c-networking", "stats-inference", "arrow", "polars", "rerun", "robot-serialization", "dora", "robot-math", "mcu-tooling", "c-crypto", "c-data", "c-gamedev", "c-perf", "mujoco", "genesis", "isaac-sim", "opencv"]) assert.ok(ids.includes(id), `skill ${id} registered`)
  assert.match(h.skills.find(s => s.id === "gnuplot")!.content, /examples are in: .*examples\/gnuplot/)
  const compilers = ["tensor-compilers", "tvm", "tvm-tensorir", "tvm-relax", "tvm-tirx", "tvm-backends", "tinygrad", "tinygrad-backends", "stablehlo", "xla", "iree", "tensor-compiler-research", "tensor-networks", "itensor"]
  for (const id of compilers) {
    const skill = h.skills.find(s => s.id === id)
    assert.ok(skill, `skill ${id} registered`)
    assert.match(skill.content, /Pinned source trees: library_search/, `${id} gets the compilers note`)
    assert.match(skill.content, /pixi run --manifest-path .*compiler-examples.*pixi\.toml/, `${id} names the shared environments`)
  }
  assert.match(h.skills.find(s => s.id === "tvm-tensorir")!.content, /Tested examples for this skill: .*examples\/compilers\/tvm-tensorir.* --skill tvm-tensorir/)
  // The Julia skill says how to run Julia in the examples' juliaup, with the depots of the runner's copy.
  const itensor = h.skills.find(s => s.id === "itensor")!.content
  assert.match(itensor, /JULIA_DEPOT_PATH=.*compiler-examples\/\.julia\/depot: .*-e julia julia \+\d+\.\d+\.\d+ --project=.*compiler-examples\/itensor/)
  assert.doesNotMatch(h.skills.find(s => s.id === "tvm")!.content, /JULIA_DEPOT_PATH/, "only skills with Julia examples get the Julia line")
  assert.match(h.skills.find(s => s.id === "tensor-compilers")!.content, /Tested examples for the tensor-compiler skills: .*examples\/compilers\/<skill>/, "the hub has no folder of its own")
  assert.doesNotMatch(h.skills.find(s => s.id === "gnuplot")!.content, /compiler-examples/)
  // seL4: each skill names its examples, the runner, where to put your own system, and the pinned sources.
  const sel4 = ["sel4", "sel4-microkit", "sel4-sddf", "sel4-userland", "sel4-verification"]
  for (const id of sel4) {
    const skill = h.skills.find(s => s.id === id)
    assert.ok(skill, `skill ${id} registered`)
    assert.match(skill.content, /Pinned source trees and papers: library_search/, `${id} gets the seL4 note`)
    assert.match(skill.content, /sel4-examples\/mine\/<name>\/ .*pixi run --manifest-path .*sel4-examples\/pixi\.toml/, `${id} says where your own system goes`)
    assert.doesNotMatch(skill.content, /compiler-examples/)
  }
  assert.match(h.skills.find(s => s.id === "sel4-microkit")!.content, /Tested examples for this skill: .*examples\/sel4\/sel4-microkit .* --skill sel4-microkit/)
  assert.match(h.skills.find(s => s.id === "sel4-verification")!.content, /Tested examples for the seL4 skills: .*examples\/sel4\/<skill>/, "no examples folder of its own")
  await h.rpc().update({ sel4: false })
  assert.ok(!h.skills.some(s => sel4.includes(s.id)), "the seL4 group can be turned off")
  assert.ok(h.skills.some(s => s.id === "tvm"))
  await h.rpc().update({ sel4: true })
  await h.rpc().update({ compilers: false })
  assert.ok(!h.skills.some(s => compilers.includes(s.id)), "the compilers group can be turned off")
  assert.ok(h.skills.some(s => s.id === "gnuplot"))
  await h.rpc().update({ compilers: true })
  assert.match(await h.system(), /library_search/)
  for (const kind of ["generate", "compaction"]) assert.equal(await h.system(undefined, kind), await h.system(), `${kind}: the same system prompt as the agent's requests, so the provider's cache is reused`)
  assert.equal(await h.system({ read: {} }), "", "no hint for agents without the library tools")
  assert.equal(await h.system({ read: {} }, "generate"), "")
  await h.rpc().update({ ml: false, library: false })
  assert.equal(h.tools.size, 0)
  assert.equal(await h.system(), "")
  assert.ok(!h.skills.some(s => s.id === "ml-deploy"))
  await h.cleanup()
})

test("download free references, index them, search with citations; links are listed; a failed download is reported", async () => {
  const h = await host()
  await h.rpc().downloadReferences({})
  await h.until(async () => { const state = await h.rpc().state({}); return !state.progress && state.sources.length >= 3 })
  const state = await h.rpc().state({})
  assert.deepEqual(state.references.map((r: { id: string; state: string }) => [r.id, r.state]), [["stats-guide", "downloaded"], ["colour", "downloaded"], ["online-book", "link"], ["broken", "missing"]])
  assert.ok(state.references.find((r: { id: string }) => r.id === "broken").error)
  const catalog = await h.call("library_catalog", {})
  assert.match(catalog, /stats-guide \[free; current; 1 sections\] Stats Guide/)
  assert.match(catalog, /read online: https:\/\/example.org\/book/)
  assert.match(await h.call("library_catalog", { field: "visualization" }), /Colour Paper/)
  const found = await h.call("library_search", { query: "confidence intervals effect sizes", mode: "keyword" })
  assert.match(found, /1\. Stats Guide — \(start\), p\. 1/)
  const ref = /\[ref (\S+);/.exec(found)![1]!
  assert.match(await h.call("library_read", { ref }), /Cite: Stats Guide, \(start\), p\. 1/)
  await h.cleanup()
})

test("a private folder is indexed; read permission on the folder is respected", async () => {
  const folder = await scratch()
  await writeFile(join(folder, "private-notes.md"), `# Ablations\n\n${"Remove one component at a time with the same seeds and budget. ".repeat(4)}`)
  const h = await host({ deny: path => path === folder })
  try {
    await h.rpc().addFolder({ path: folder, name: "My books" })
    await h.until(async () => { const state = await h.rpc().state({}); return !state.progress && state.sources.some((s: { id: string }) => s.id === "private-notes") })
    const found = await h.call("library_search", { query: "ablation same seeds", mode: "keyword" })
    assert.match(found, /0 result\(s\).*1 hidden by read permissions/)
    await assert.rejects(h.call("library_read", { ref: "x" }), /Not a section reference|No section/)
    await assert.rejects(h.call("library_read", { ref: "private-notes#0" }), /denied/, "a ref naming only the source id is checked too")
    await assert.rejects(h.call("library_catalog", { source: "private-notes" }), /denied/)
  } finally { await h.cleanup() }
})

test("Jai: four skills with a live version note; the installed bundle becomes a local library, guarded by read permission", async () => {
  const bundle = await scratch()
  await mkdir(join(bundle, "modules", "Basic"), { recursive: true })
  await mkdir(join(bundle, "modules", "d3d12"), { recursive: true })
  await mkdir(join(bundle, "how_to"), { recursive: true })
  await mkdir(join(bundle, "examples", "demo"), { recursive: true })
  await mkdir(join(bundle, "bin"), { recursive: true })
  await writeFile(join(bundle, "CHANGELOG.txt"), "Version: beta 0.3.010, 1 March 2027\n---------------------\nRenamed set_temporary_storage_mark to set_temporary_mark (example entry).\n\nVersion: beta 0.3.003, 13 December 2026\n---------------------\nOlder notes about array literals.\n")
  await writeFile(join(bundle, "modules", "Basic", "module.jai"), "// Frees everything allocated with the temporary allocator since the program started or the last reset.\nreset_temporary_storage :: () {\n}\n")
  await writeFile(join(bundle, "modules", "d3d12", "bindings.jai"), "ID3D12Device :: struct { unique_windows_marker: int; }\n")
  await writeFile(join(bundle, "how_to", "012_temporary_storage.jai"), "// Temporary storage is a per-frame arena that you reset once per frame.\nmain :: () {\n}\n")
  await writeFile(join(bundle, "examples", "demo", "first.jai"), "// Builds the demo with a metaprogram.\nbuild :: () {\n}\n")
  const real = await realpath(bundle)
  let denyJai = false
  const h = await host({ jaiRoot: bundle, deny: path => denyJai && path === real })
  try {
    const ids = h.skills.map(s => s.id)
    for (const id of ["jai", "jai-metaprogramming", "jai-systems", "jai-modules"]) assert.ok(ids.includes(id), `skill ${id} registered`)
    const note = h.skills.find(s => s.id === "jai-systems")!.content
    assert.match(note, /Validated with Jai beta 0\.3\.003/)
    assert.match(note, /Installed here: Jai beta 0\.3\.010 \(1 March 2027\)/)
    assert.match(note, /NEWER than the one this skill was validated with/)
    assert.match(note, /examples\/jai\/jai-systems/)
    // The bundle is indexed as four local sources (Windows-only bindings left out).
    await h.rpc().reindex({})
    await h.until(async () => { const state = await h.rpc().state({}); return !state.progress && state.sources.filter((s: { id: string }) => s.id.startsWith("jai-")).length === 4 })
    const state = await h.rpc().state({})
    assert.equal(state.jai.found.version, "beta 0.3.010")
    assert.equal(state.jai.found.newer, true)
    assert.deepEqual(state.sources.filter((s: { id: string }) => s.id.startsWith("jai-")).map((s: { id: string }) => s.id).sort(), ["jai-changelog", "jai-examples-src", "jai-how-to", "jai-modules-src"])
    const found = await h.call("library_search", { query: "reset temporary storage", sources: ["jai-modules-src"], mode: "keyword" })
    assert.match(found, /modules\/Basic\/module\.jai/)
    assert.match(found, /reset_temporary_storage/)
    assert.match(await h.call("library_search", { query: "set_temporary_mark renamed", mode: "keyword" }), /Jai CHANGELOG \(beta 0\.3\.010\) — Version: beta 0\.3\.010, 1 March 2027/)
    assert.match(await h.call("library_search", { query: "unique_windows_marker", mode: "keyword" }), /0 result/)
    assert.match(await h.call("library_catalog", { field: "jai" }), /jai-how-to \[Jai, local; current; \d+ sections\]/)
    // Read permission on the Jai folder applies like on the user's own folders.
    denyJai = true
    assert.match(await h.call("library_search", { query: "reset temporary storage", mode: "keyword" }), /hidden by read permissions/)
    await assert.rejects(h.call("library_read", { ref: "jai-how-to#0" }), /denied/)
    denyJai = false
    // Turning Jai off removes the skills and the local sources.
    await h.rpc().update({ jai: false })
    assert.ok(!h.skills.some(s => s.id.startsWith("jai")))
    await h.until(async () => { const s = await h.rpc().state({}); return !s.progress && !s.sources.some((x: { id: string }) => x.id.startsWith("jai-")) })
  } finally { await h.cleanup() }
})

test("Jai: an installed compiler older than the validated one gets the OLDER note, the same one gets neither", () => {
  assert.ok(compareJai("beta 0.2.032", VALIDATED_JAI) < 0)
  assert.ok(compareJai("beta 0.3.010", VALIDATED_JAI) > 0)
  const places = { examples: "/x/examples", runner: "/x/scripts/jai-examples.mjs", libraryOn: true }
  const older = jaiSkillNote("jai", { root: "/home/u/jai/current", path: "/home/u/jai/beta-0.2.032", version: "beta 0.2.032", date: "26 November 2026" }, places)
  assert.match(older, /Installed here: Jai beta 0\.2\.032 \(26 November 2026\)/)
  assert.match(older, new RegExp(`OLDER than ${VALIDATED_JAI.replace(/\./g, "\\.")}`))
  assert.doesNotMatch(older, /NEWER/)
  const same = jaiSkillNote("jai", { root: "/home/u/jai/current", path: "/home/u/jai/beta-0.3.003", version: VALIDATED_JAI }, places)
  assert.doesNotMatch(same, /OLDER|NEWER/)
})

test("every project location gets the plugin: copies of the module side by side share one data folder", async () => {
  // OpenCode evaluates the plugin once per project location. 1.7.0-1.7.2 worked only in the first one per process: the
  // others failed on the shared library and registered nothing.
  const data = await scratch()
  const copy = await import(`./index.ts?location=${Date.now()}`) as { createPlugin: typeof createPlugin }
  const first = await host({ data })
  const second = await host({ data, factory: copy.createPlugin })
  try {
    for (const h of [first, second]) {
      assert.deepEqual([...h.tools.keys()].sort(), ["library_catalog", "library_read", "library_search"])
      assert.ok(h.skills.some(s => s.id === "stats-inference"), "skills registered")
      assert.deepEqual((await h.rpc().state({})).problems, [])
    }
    await second.rpc().downloadReferences({})
    // Listed is not yet searchable: the update writes the index after the sources, so wait for it to finish.
    await second.until(async () => { const s = await first.rpc().state({}); return !s.progress && s.sources.some((x: { id: string }) => x.id === "stats-guide") })
    assert.match(await first.call("library_search", { query: "confidence intervals effect sizes", mode: "keyword" }), /Stats Guide/, "one library: what one location indexed, the other finds")
  } finally { await second.cleanup(); await first.cleanup() }
})

test("while the library is being updated, library_search says that results may be incomplete", async () => {
  // A meaning-based engine that is still starting keeps the update running after the keyword index is written.
  const data = await scratch()
  let engineReady = () => {}
  const engine = new Promise<undefined>(resolve => { engineReady = () => resolve(undefined) })
  Library.shared(data, () => engine)
  const h = await host({ data })
  try {
    await h.rpc().downloadReferences({})
    const indexed = () => readFile(join(data, "library", "index-v3.json"), "utf8").then(() => true, () => false)
    await h.until(async () => (await h.rpc().state({})).progress?.step === "Building the index" && await indexed())
    const during = await h.call("library_search", { query: "confidence intervals effect sizes", mode: "keyword" })
    assert.match(during, /^1 result\(s\), keyword ranking\. The library is being updated \(Building the index\); results may be incomplete until it finishes\.\n/)
    engineReady()
    await h.until(async () => !(await h.rpc().state({})).progress)
    const after = await h.call("library_search", { query: "confidence intervals effect sizes", mode: "keyword" })
    assert.match(after, /^1 result\(s\), keyword ranking\.\n/)
    assert.match(after, /Stats Guide/)
  } finally { engineReady(); await h.cleanup() }
})

test("an update asked for while another runs syncs what is on disk when its turn comes", async () => {
  // 1.7.7: a second project location's request kept the references it saw when it asked, so a reference that
  // finished downloading meanwhile stayed out of the library until the next hourly check.
  const data = await scratch()
  let engineReady = () => {}
  const engine = new Promise<undefined>(resolve => { engineReady = () => resolve(undefined) })
  Library.shared(data, () => engine)
  const a = await host({ data })
  const b = await host({ data })
  try {
    await a.rpc().reindex({})
    await a.until(async () => (await a.rpc().state({})).progress?.step === "Building the index")
    await b.rpc().reindex({})
    await new Promise(r => setTimeout(r, 300))
    // Another window or the terminal finishes downloading a reference now.
    await mkdir(join(data, "references"), { recursive: true })
    await writeFile(join(data, "references", "colour.html"), "<h1>Colour maps</h1><p>Perceptually uniform colour maps avoid distorting data; rainbow maps mislead readers.</p>")
    engineReady()
    await a.until(async () => !(await a.rpc().state({})).progress)
    assert.ok((await a.rpc().state({})).sources.some((s: { id: string }) => s.id === "colour"), "the waiting update read the references when it started")
    assert.match(await b.call("library_search", { query: "perceptually uniform colour maps", mode: "keyword" }), /Colour Paper/)
  } finally { engineReady(); await b.cleanup(); await a.cleanup() }
})

test("a failed background download leaves no download step behind on the settings page", async () => {
  // 1.7.7: when every retried download failed and nothing else had changed, no update followed and the page kept
  // showing "Downloading …" until the next one.
  const data = await scratch()
  await mkdir(join(data, "references"), { recursive: true })
  await writeFile(join(data, "references", "stats-guide.pdf"), Buffer.from(pdf(["Effect sizes with confidence intervals should be reported instead of significance verdicts."])))
  const kept = [
    { id: "stats-guide", title: "Stats Guide", kind: "pdf", url: `${base}/stats.pdf`, status: "current", fields: ["statistics"] },
    { id: "online-book", title: "Online Book", kind: "link", url: "https://example.org/book", status: "current", fields: ["causal"] },
  ]
  // This process synced these references a moment ago (another project location).
  const first = await host({ data, references: JSON.stringify({ sources: kept }) })
  try {
    await first.rpc().reindex({})
    await first.until(async () => { const s = await first.rpc().state({}); return !s.progress && !!s.lastSync && s.sources.some((x: { id: string }) => x.id === "stats-guide") })
  } finally { await first.cleanup() }
  // A new reference that cannot be downloaded: the background update tries it, fails, and has nothing new to index.
  const h = await host({ data, startupDelayMs: 0, references: JSON.stringify({ sources: [...kept, { id: "broken2", title: "Broken Two", kind: "pdf", url: `${base}/missing2.pdf`, status: "current" }] }) })
  try {
    await h.until(async () => !!(await h.rpc().state({})).lastDownload)
    const state = await h.rpc().state({})
    assert.deepEqual(state.lastDownload && { downloaded: state.lastDownload.downloaded, failed: state.lastDownload.failed }, { downloaded: 0, failed: 1 })
    assert.equal(state.lastSync, undefined, "nothing new to index: no update ran")
    assert.equal(state.progress, undefined, "no download step left behind")
    await new Promise(r => setTimeout(r, 200))
    assert.equal((await h.rpc().state({})).progress, undefined)
  } finally { await h.cleanup() }
})

test("a part that cannot start does not take the others down; the problem is reported", async () => {
  const h = await host({ references: "{ not json" })
  try {
    assert.ok(h.skills.some(s => s.id === "gnuplot"), "skills still registered")
    assert.equal(h.tools.size, 0, "no library tools")
    const state = await h.rpc().state({})
    assert.deepEqual(state.sources, [])
    assert.match(state.problems.join("\n"), /reference library disabled/)
    assert.match(await readFile(join(h.data, "warnings.log"), "utf8"), /reference library disabled/)
    await assert.rejects(h.rpc().reindex({}), /could not start/)
    await h.rpc().update({ ml: false })
    assert.ok(!h.skills.some(s => s.id === "ml-deploy"), "settings still work")
  } finally { await h.cleanup() }
})

test("downloaded references are kept up to date in the background (only for users who downloaded before)", async () => {
  // Opted in: one reference is already downloaded; the others are new to this computer.
  const data = await scratch()
  await mkdir(join(data, "references"), { recursive: true })
  await writeFile(join(data, "references", "stats-guide.pdf"), Buffer.from(pdf(["Effect sizes with confidence intervals should be reported instead of significance verdicts."])))
  const h = await host({ data, startupDelayMs: 0 })
  try {
    await h.until(async () => !!(await h.rpc().state({})).lastDownload)
    await h.until(async () => { const s = await h.rpc().state({}); return !s.progress && s.sources.some((x: { id: string }) => x.id === "colour") })
    const state = await h.rpc().state({})
    assert.deepEqual(state.lastDownload && { downloaded: state.lastDownload.downloaded, failed: state.lastDownload.failed }, { downloaded: 1, failed: 1 })
    assert.deepEqual(state.references.map((r: { id: string; state: string }) => [r.id, r.state]), [["stats-guide", "downloaded"], ["colour", "downloaded"], ["online-book", "link"], ["broken", "missing"]])
    assert.match(state.problems.join("\n"), /could not download broken/)
    assert.match(await h.call("library_search", { query: "perceptually uniform colour maps", mode: "keyword" }), /Colour Paper/)
    const tries = JSON.parse(await readFile(join(data, "references", "auto-download.json"), "utf8"))
    assert.deepEqual(Object.keys(tries), ["broken"], "the failed one waits for a retry")
  } finally { await h.cleanup() }
  // Never downloaded anything: nothing is fetched behind the user's back.
  const fresh = await host({ startupDelayMs: 0 })
  try {
    await new Promise(r => setTimeout(r, 1500))
    const state = await fresh.rpc().state({})
    assert.equal(state.lastDownload, undefined)
    assert.ok(state.references.every((r: { state: string }) => r.state !== "downloaded"))
  } finally { await fresh.cleanup() }
})

test("a settings change during a reload is applied by another run, never missed", async () => {
  let value = 1, runs = 0
  const seen: number[] = [], failures: unknown[] = []
  let release = () => {}
  const reload = coalesced(async () => { seen.push(value); if (++runs === 1) await new Promise<void>(resolve => { release = resolve }); if (runs === 3) throw new Error("x") }, error => failures.push(error))
  const first = reload()
  value = 2
  const second = reload(), third = reload()
  release()
  await Promise.all([first, second, third])
  assert.deepEqual(seen, [1, 2], "two calls during a run need only one more")
  await reload()
  assert.equal(failures.length, 1)
  await reload()
  assert.equal(runs, 4, "it works again after a failure")
})

test("a settings change is seen even when the file keeps the same modification time", async () => {
  const directory = await mkdtemp(join(tmpdir(), "oc-settings-"))
  try {
    const store = await SettingsStore.open(directory), other = await SettingsStore.open(directory)
    const time = new Date("2026-01-01T00:00:00Z")
    for (const library of [false, true, false, true]) {
      await store.update({ library })
      await utimes(store.path, time, time)
      assert.equal(other.current().library, library)
      assert.equal(store.current().library, library)
    }
  } finally { await rm(directory, { recursive: true, force: true }) }
})
