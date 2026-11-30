// Free references on disk: updates to new pinned versions, retries after failures, one download at a time.
import { after, before, test } from "node:test"
import assert from "node:assert/strict"
import { execFile } from "node:child_process"
import { createServer, type Server } from "node:http"
import { mkdir, mkdtemp, readdir, readFile, rm, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"
import { downloadReferences, downloadRunning, lockDownloads, readDownloadErrors, referenceStates, refreshReferences, type DownloadTools, type Reference } from "./references.js"
import { ToolEnv } from "./toolenv.js"

const run = promisify(execFile)
/** The plugin's own bsdtar and curl (shared with the other tests): archives are made and unpacked with them, not the system's. */
const toolEnv = new ToolEnv({ plugin: "oc-knowhow", manifestDir: fileURLToPath(new URL("../tools/", import.meta.url)), dir: fileURLToPath(new URL("../.local/test-tools/", import.meta.url)) })
const tools: DownloadTools = { tar: () => toolEnv.bin("bsdtar"), curl: () => toolEnv.bin("curl") }
const dirs: string[] = []
const scratch = async () => { const dir = await mkdtemp(join(tmpdir(), "ockh-refs-")); dirs.push(dir); return dir }
let server: Server, base = ""
const archives = new Map<string, Buffer>()
let requests: string[] = []

/** A source archive like GitHub's: one top folder holding the files. */
async function archive(files: Record<string, string>): Promise<Buffer> {
  const dir = await scratch()
  for (const [path, text] of Object.entries(files)) {
    await mkdir(join(dir, "repo-1.0", path, ".."), { recursive: true })
    await writeFile(join(dir, "repo-1.0", path), text)
  }
  await run((await toolEnv.bin("bsdtar"))!, ["-czf", join(dir, "out.tar.gz"), "-C", dir, "repo-1.0"])
  return readFile(join(dir, "out.tar.gz"))
}

before(async () => {
  await toolEnv.ensure(line => console.log(line))
  archives.set("/v1.tar.gz", await archive({ "README.md": "# Version one\n", "src/a.c": "int one(void) { return 1; }\n", "extra/skip.c": "int skip;\n" }))
  archives.set("/v2.tar.gz", await archive({ "README.md": "# Version two\n", "src/a.c": "int two(void) { return 2; }\n", "src/b.c": "int b;\n" }))
  archives.set("/globs.tar.gz", await archive({ "README.md": "# Globs\n", "docs/a.md": "a\n", "docs/sub/b.md": "b\n", "tools/x.py": "x = 1\n", "tools/sub/y.py": "y = 1\n", "spec/A.thy": "theory A\n", "top.xml": "<api/>\n", "deep/x/ROOT": "session X\n", "crates/one/src/lib.rs": "pub fn one() {}\n", "crates/one/logo.png": "png\n", "other/c.c": "int c;\n" }))
  server = createServer((req, res) => {
    requests.push(req.url ?? "")
    const body = archives.get(req.url ?? "")
    if (body) { res.writeHead(200, { "content-type": "application/gzip" }); res.end(body); return }
    if (req.url === "/doc.html") { res.writeHead(200, { "content-type": "text/html" }); res.end("<h1>Doc</h1>"); return }
    // Like some publishers: a real PDF whose first byte is a line break, and a web page that only mentions %PDF-.
    if (req.url === "/lead.pdf") { res.writeHead(200, { "content-type": "application/pdf" }); res.end("\n%PDF-1.4\n1 0 obj\n<< >>\nendobj\n%%EOF\n"); return }
    if (req.url === "/login.pdf") { res.writeHead(200, { "content-type": "text/html" }); res.end("<!DOCTYPE html>\n<html><body>Sign in to read %PDF-1.7 files</body></html>\n"); return }
    // Like some sites: refuses Node's fetch (it sends sec-fetch-mode), serves curl.
    if (req.url === "/picky.html") {
      if (req.headers["sec-fetch-mode"]) { res.writeHead(403); res.end(); return }
      res.writeHead(200, { "content-type": "text/html" }); res.end("<h1>Picky</h1>"); return
    }
    res.writeHead(404); res.end()
  })
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve))
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`
  page = { id: "doc", title: "Doc", kind: "html", url: `${base}/doc.html`, status: "current" }
  broken = { id: "broken", title: "Broken", kind: "pdf", url: `${base}/missing.pdf`, status: "current" }
})
after(async () => { server.close(); await Promise.all(dirs.map(dir => rm(dir, { recursive: true, force: true }))) })

const tree = (version: string, paths = ["README.md", "src"]): Reference => ({ id: "lib-source", title: "Lib source", kind: "source-tree", url: `${base}/${version}.tar.gz`, version, paths, status: "current" })
// Built once the server runs (it picks a free port).
let page: Reference, broken: Reference
/** Requests the server got since the last call. */
const served = () => { const list = requests; requests = []; return list }

test("a new pinned version replaces the downloaded tree in one step, without leftovers (also when every pin moved)", async () => {
  const dir = await scratch()
  assert.deepEqual(await downloadReferences(dir, [tree("v1")], { tools }), {})
  assert.equal(await readFile(join(dir, "lib-source", "README.md"), "utf8"), "# Version one\n")
  assert.deepEqual((await readdir(join(dir, "lib-source"))).sort(), [".oc-knowhow-version", "README.md", "src"], "only the listed paths are kept")
  // The pin moves: the tree counts as missing until the new version is in place.
  assert.equal((await referenceStates(dir, [tree("v2")]))[0]!.state, "missing")
  const result = await refreshReferences(dir, [tree("v2")], { tools })
  assert.deepEqual(result, { attempted: ["lib-source"], errors: {} })
  assert.equal(await readFile(join(dir, "lib-source", "README.md"), "utf8"), "# Version two\n")
  assert.deepEqual((await readdir(join(dir, "lib-source", "src"))).sort(), ["a.c", "b.c"])
  assert.equal((await referenceStates(dir, [tree("v2")]))[0]!.state, "downloaded")
  assert.deepEqual((await readdir(dir)).sort(), ["auto-download.json", "errors.json", "lib-source"], "no archives, staging or old trees left")
})

test("listed paths may be * patterns: the download keeps what they match, as the library reads them", async () => {
  const dir = await scratch()
  const globs: Reference = { ...tree("globs"), paths: ["README.md", "docs/*.md", "tools/*.py", "*.xml", "**/ROOT", "crates/*"] }
  assert.deepEqual(await downloadReferences(dir, [globs], { tools }), {})
  const files: string[] = []
  const list = async (folder: string, rel: string): Promise<void> => {
    for (const entry of await readdir(folder, { withFileTypes: true })) {
      const child = rel ? `${rel}/${entry.name}` : entry.name
      if (entry.isDirectory()) await list(join(folder, entry.name), child); else files.push(child)
    }
  }
  await list(join(dir, "lib-source"), "")
  assert.deepEqual(files.sort(), [".oc-knowhow-version", "README.md", "crates/one/src/lib.rs", "deep/x/ROOT", "docs/a.md", "tools/x.py", "top.xml"], "a pattern stays at its depth unless it has **; a matching folder is kept whole (without binaries)")
})

test("a PDF counts when %PDF- is in its first 1024 bytes (some start with a line break); a web page never does", async () => {
  const dir = await scratch()
  const lead: Reference = { id: "lead", title: "Lead", kind: "pdf", url: `${base}/lead.pdf`, status: "current" }
  const login: Reference = { id: "login", title: "Login", kind: "pdf", url: `${base}/login.pdf`, status: "current" }
  const errors = await downloadReferences(dir, [lead, login], { tools })
  assert.deepEqual(Object.keys(errors), ["login"])
  assert.match(errors.login!, /web page instead of the file/)
  assert.deepEqual((await referenceStates(dir, [lead, login])).map(state => state.state), ["downloaded", "missing"])
})

test("automatic updates: only for users who downloaded before; failures wait 1 h, 4 h, then a day; a new URL retries at once", async () => {
  const dir = await scratch()
  assert.deepEqual(await refreshReferences(dir, [page, broken]), { attempted: [], errors: {}, skipped: "not-opted-in" }, "never downloaded: nothing happens")
  await downloadReferences(dir, [page])
  const hour = 3600_000, start = Date.UTC(2026, 10, 28, 12)
  const first = await refreshReferences(dir, [page, broken], { now: start })
  assert.deepEqual(first.attempted, ["broken"])
  assert.match(first.errors.broken!, /failed/)
  assert.equal((await readDownloadErrors(dir)).broken, first.errors.broken)
  served()
  const check = async (at: number, due: boolean, label: string) => {
    const result = await refreshReferences(dir, [page, broken], { now: at })
    const hits = served()
    if (due) { assert.deepEqual(result.attempted, ["broken"], label); assert.ok(hits.length && hits.every(url => url === "/missing.pdf"), label) }
    else { assert.equal(result.skipped, "nothing-due", label); assert.deepEqual(hits, [], `${label}: nothing reached the server`) }
  }
  await check(start + 59 * 60_000, false, "waits an hour after the first failure")
  await check(start + hour, true, "retried after 1 h")
  await check(start + hour + 3 * hour, false, "then waits 4 h")
  await check(start + 5 * hour, true, "retried after 4 h")
  await check(start + 5 * hour + 23 * hour, false, "then a day")
  await check(start + 29 * hour, true, "retried after a day")
  await check(start + 29 * hour + 23 * hour, false, "and daily from then on")
  // The pin changes (a fixed URL): tried at once, and the error goes away when it works.
  const fixed = { ...broken, kind: "html" as const, url: `${base}/doc.html` }
  assert.deepEqual(await refreshReferences(dir, [page, fixed], { now: start + 29 * hour + 1 }), { attempted: ["broken"], errors: {} })
  assert.deepEqual(await readDownloadErrors(dir), {})
  assert.deepEqual(JSON.parse(await readFile(join(dir, "auto-download.json"), "utf8")), {})
})

test("one download at a time across processes: a live lock skips, a dead one is taken over", async () => {
  const dir = await scratch()
  await downloadReferences(dir, [page])
  const lock = await lockDownloads(dir)
  assert.ok(lock)
  assert.equal(await lockDownloads(dir), undefined, "held: a second taker gets nothing")
  assert.equal(await downloadRunning(dir), true)
  assert.equal((await refreshReferences(dir, [page, tree("v1")])).skipped, "locked")
  await lock!.release()
  assert.equal(await downloadRunning(dir), false)
  // A lock left by a process that no longer exists (a crash) does not block downloads.
  await writeFile(join(dir, ".download.lock"), JSON.stringify({ pid: 999_999_999, token: "gone", at: new Date().toISOString() }))
  assert.equal(await downloadRunning(dir), false)
  assert.deepEqual((await refreshReferences(dir, [page, tree("v1")])).attempted, ["lib-source"])
  assert.ok(!(await readdir(dir)).includes(".download.lock"), "released after the download")
  // A waiting taker gets the lock once it is released.
  const held = await lockDownloads(dir)
  const waiting = lockDownloads(dir, { wait: true })
  setTimeout(() => void held!.release(), 300)
  const next = await waiting
  assert.ok(next)
  await next!.release()
})

test("a site that refuses Node's fetch is tried again with the plugin's own curl, never the system's", async () => {
  const dir = await scratch()
  const picky: Reference = { id: "picky", title: "Picky", kind: "html", url: `${base}/picky.html`, status: "current" }
  served()
  const without = await downloadReferences(dir, [picky])
  assert.match(without.picky!, /download failed \(403\)/, "no own curl yet: the fetch error, and a retry later")
  assert.deepEqual(served(), ["/picky.html"], "the system's curl was not used")
  assert.deepEqual(await downloadReferences(dir, [picky], { tools }), {})
  assert.equal(await readFile(join(dir, "picky.html"), "utf8"), "<h1>Picky</h1>")
  assert.deepEqual(served(), ["/picky.html", "/picky.html"], "fetch first, then the own curl")
})

test("download problems stay listed until that reference works or is no longer wanted", async () => {
  const dir = await scratch()
  const errors = await downloadReferences(dir, [page, broken])
  assert.deepEqual(Object.keys(errors), ["broken"])
  // Downloading something else keeps the earlier problem.
  await downloadReferences(dir, [page, broken, tree("v1")], { only: ["lib-source"] })
  assert.deepEqual(Object.keys(await readDownloadErrors(dir)), ["broken"])
  // Removed from the list: the problem goes too.
  await downloadReferences(dir, [page, tree("v1")])
  assert.deepEqual(await readDownloadErrors(dir), {})
})
