// Runs the seL4 examples (examples/sel4/<skill>/<example>/Makefile): builds each one in the examples' Pixi environment
// and boots it in QEMU, once for every configuration its Makefile names, checking the console (tools/qemu_run.py).
// An installed snapshot must stay unchanged, so the examples run from a copy: by default <data>/sel4-examples
// (data = $XDG_DATA_HOME/oc-knowhow, or ~/.local/share/oc-knowhow). The first run installs the four Pixi environments
// there (about 4 GB), builds QEMU, downloads the Microkit SDK and fetches the pinned seL4 sources into that copy
// (.tools/, another 0.5-1 GB, a few minutes); later runs reuse them.
//   pixi exec --spec nodejs=24 node scripts/sel4-examples.mjs                    every example on this computer
//   … --skill sel4-microkit --filter hello --config qemu_virt_aarch64,qemu_virt_riscv64
//   … --remote <ssh-host> --ssh-config "$OCM_SSH_CONFIG" [--kit name]           (remote dir ~/oc-validate/sel4/<kit>)
//     the results stay there, in <kit>/run; --work <dir> also keeps a copy of the output on this computer
//   … --list
//   pixi run sel4-examples -- …                                                  (in this repository)
// Your own systems belong in <copy>/mine/<name>/: each run replaces the copy's example folders, never mine/.
// Makefile header (comment lines at the top, before the first other line), one directive per line:
//   # runs: <configuration> …     the CONFIG values to build and boot (required): aarch64, aarch64-mcs, riscv64,
//                                 riscv64-mcs, x86_64, x86_64-mcs for seL4 CMake projects; Microkit board names for
//                                 Microkit ones
//   # platforms: macos linux      where it applies (default: both)
//   # timeout: <seconds>          for build plus QEMU run, per configuration (default 600)
//   # environment: <name>         the Pixi environment to build in (default: default), e.g. rust
// Each run is `make -s -C <skill>/<example> run CONFIG=<configuration>` and passes when it exits 0 after a
// "qemu_run: OK" line (or "sdf_check: OK" for examples that only run the Microkit tool); its output goes to
// <work>/<skill>/<example>/<configuration>.out. A run that prints
// "not run here: <reason>" (an example's UNSUPPORTED, e.g. a configuration that needs an x86-64 computer) is skipped.
import { spawn, spawnSync } from "node:child_process"
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { basename, dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const argv = process.argv.slice(2)
const option = name => { const i = argv.indexOf(`--${name}`); return i >= 0 ? argv[i + 1] : undefined }
const flag = name => argv.includes(`--${name}`)
const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(option("root") ?? join(here, "..", "examples", "sel4"))
const data = process.env.OC_KNOWHOW_DATA_DIR ?? join(process.env.XDG_DATA_HOME || join(homedir(), ".local", "share"), "oc-knowhow")
const work = resolve(option("work") ?? join(data, "sel4-examples"))
const skillFilter = option("skill")
const nameFilter = option("filter")
const configFilter = option("config")?.split(",").filter(Boolean)
const platform = process.platform === "darwin" ? "macos" : "linux"
/** Folders next to the skill folders that every example uses. */
const SHARED = ["tools", "common"]
const tail = (text, n = 2000) => { const t = text.trim(); return t.length > n ? `…${t.slice(-n)}` : t }

function examples() {
  const found = []
  if (!existsSync(root)) return found
  for (const skill of readdirSync(root).sort()) {
    const dir = join(root, skill)
    if (skill.startsWith(".") || SHARED.includes(skill) || !statSync(dir).isDirectory() || (skillFilter && skill !== skillFilter)) continue
    for (const name of readdirSync(dir).sort()) {
      const makefile = join(dir, name, "Makefile")
      if (name.startsWith(".") || name.startsWith("_") || !existsSync(makefile)) continue
      if (nameFilter && !`${skill}/${name}`.includes(nameFilter)) continue
      found.push({ skill, name, makefile })
    }
  }
  return found
}

function directives(text) {
  const d = { runs: [], platforms: ["macos", "linux"], timeout: 600, environment: "default" }
  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (!line.trim()) continue
    if (!line.startsWith("#")) break
    const m = /^#\s*([A-Za-z][A-Za-z-]*):\s?(.*)$/.exec(line)
    if (!m) continue
    const [, key, value = ""] = m
    switch (key.toLowerCase()) {
      case "runs": d.runs.push(...value.trim().split(/[\s,]+/).filter(Boolean)); break
      case "platforms": d.platforms = value.trim().split(/[\s,]+/).filter(Boolean); break
      case "timeout": d.timeout = Number(value.trim()) || d.timeout; break
      case "environment": d.environment = value.trim() || d.environment; break
    }
  }
  return d
}

function findPixi() {
  const candidates = [process.env.PIXI_EXE, ...(process.env.PATH ?? "").split(":").filter(Boolean).map(dir => join(dir, "pixi")),
    join(homedir(), ".pixi", "bin", "pixi"), join(homedir(), ".local", "bin", "pixi"), "/usr/local/bin/pixi", "/usr/bin/pixi", "/opt/homebrew/bin/pixi"]
  return candidates.find(path => path && existsSync(path))
}

/** This process's environment without the activation of an outer Pixi environment (e.g. `pixi run sel4-examples`). */
function cleanEnv(extra = {}) {
  const env = {}
  const outer = process.env.CONDA_PREFIX
  for (const [key, value] of Object.entries(process.env)) {
    if (value === undefined || (key.startsWith("PIXI_") && !["PIXI_HOME", "PIXI_CACHE_DIR"].includes(key)) || key.startsWith("CONDA_") || key === "PYTHONPATH" || key === "PYTHONHOME") continue
    env[key] = value
  }
  if (outer) env.PATH = (env.PATH ?? "").split(":").filter(dir => dir && !dir.startsWith(outer)).join(":")
  return { ...env, PYTHONUNBUFFERED: "1", ...extra }
}

/** The examples folder (Pixi manifest and lock, shared folders, the skills' folders) copied into the work folder,
 *  keeping its .pixi and .tools; build folders are left out, so every run builds from scratch. */
function syncWork(skills) {
  mkdirSync(work, { recursive: true })
  for (const file of ["pixi.toml", "pixi.lock"]) cpSync(join(root, file), join(work, file))
  const wanted = source => !/(^|\/)(build|\.pixi|\.tools)(\/|$)/.test(source.slice(root.length))
  for (const dir of [...SHARED, ...skills]) {
    rmSync(join(work, dir), { recursive: true, force: true })
    cpSync(join(root, dir), join(work, dir), { recursive: true, filter: wanted })
  }
}

// A command in its own process group, so that a timeout stops everything it started (make, ninja, qemu_run.py; on
// SIGTERM qemu_run.py stops its QEMU, which runs in a session of its own).
let current
function run(command, args, { timeout, echo = false }) {
  return new Promise(done => {
    const child = spawn(command, args, { cwd: work, env: cleanEnv(), detached: true, stdio: ["ignore", "pipe", "pipe"] })
    current = child
    const chunks = []
    const add = chunk => { chunks.push(chunk); if (echo) process.stdout.write(chunk) }
    child.stdout.on("data", add)
    child.stderr.on("data", add)
    let timedOut = false
    const kill = signal => { try { process.kill(-child.pid, signal) } catch { /* already gone */ } }
    const timer = setTimeout(() => { timedOut = true; kill("SIGTERM"); setTimeout(() => kill("SIGKILL"), 5000).unref() }, timeout * 1000)
    const finish = result => { clearTimeout(timer); current = undefined; done({ ...result, timedOut, output: Buffer.concat(chunks).toString("utf8") }) }
    child.on("error", error => finish({ code: null, error }))
    child.on("close", (code, signal) => finish({ code, signal }))
  })
}
/** Last resort after a timeout or an interruption: QEMU processes started from this work folder's QEMU. */
const stopStrayQemu = () => spawnSync("pkill", ["-f", `${basename(work)}/.tools/qemu/bin/qemu-system`], { stdio: "ignore" })
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.on(signal, () => { if (current) { try { process.kill(-current.pid, "SIGTERM") } catch { /* gone */ } } stopStrayQemu(); process.exit(130) })
}

// ---- remote: copy the examples and this script, run there with the remote's Pixi
const remote = option("remote")
if (remote) {
  const config = option("ssh-config")
  const ssh = config ? ["-F", config] : []
  const kit = `oc-validate/sel4/${option("kit") ?? "kit"}`
  const forwarded = []
  for (let i = 0; i < argv.length; i++) {
    if (["--remote", "--ssh-config", "--root", "--work", "--kit"].includes(argv[i])) { i++; continue }
    forwarded.push(argv[i])
  }
  const step = (command, args) => { const r = spawnSync(command, args, { stdio: "inherit" }); if (r.status !== 0) { console.error(`${command} failed (exit ${r.status})`); process.exit(1) } }
  // -x: no X11 forwarding (a machine set to forward X11 would otherwise get this computer's display)
  step("ssh", [...ssh, "-x", remote, `mkdir -p ${kit}/examples`])
  const rsh = config ? `ssh -x -F '${config}'` : "ssh -x"
  step("rsync", ["-a", "--delete", "--exclude", ".pixi", "--exclude", ".tools", "--exclude", "build", "-e", rsh, `${root}/`, `${remote}:${kit}/examples/`])
  step("rsync", ["-a", "-e", rsh, fileURLToPath(import.meta.url), `${remote}:${kit}/sel4-examples.mjs`])
  const command = `cd ~/${kit} && PIXI=$(command -v pixi || echo ~/.pixi/bin/pixi) && PIXI_EXE="$PIXI" "$PIXI" exec --spec nodejs=24 node sel4-examples.mjs --root examples --work ~/${kit}/run ${forwarded.map(a => `'${a.replace(/'/g, "'\\''")}'`).join(" ")}`
  const result = spawnSync("ssh", [...ssh, "-x", remote, command], { stdio: ["ignore", "pipe", "inherit"], encoding: "utf8", maxBuffer: 64 * 1024 * 1024 })
  process.stdout.write(result.stdout ?? "")
  // The results stay with the kit on the remote machine; only --work keeps a copy of this output on this computer.
  if (/\d+ ok, \d+ failed, \d+ skipped/.test(result.stdout ?? "")) console.log(`Results are kept on ${remote} in ~/${kit}/run.`)
  if (option("work") && !flag("list")) {
    const copy = join(work, `results-${remote}${skillFilter ? `-${skillFilter}` : ""}.txt`)
    mkdirSync(work, { recursive: true })
    writeFileSync(copy, result.stdout ?? "")
    console.log(`A copy of this output: ${copy}`)
  }
  process.exit(result.status ?? 1)
}

// ---- local
const found = examples()
if (flag("list")) {
  for (const e of found) {
    const d = directives(readFileSync(e.makefile, "utf8"))
    console.log(`${e.skill}/${e.name}\t${d.runs.join(" ") || "(no '# runs:' line)"}${d.platforms.length < 2 ? `\t(${d.platforms.join(", ")} only)` : ""}${d.environment !== "default" ? `\t(environment ${d.environment})` : ""}`)
  }
  process.exit(0)
}
const pixi = findPixi()
if (!pixi) { console.error("Pixi is needed (https://pixi.sh)"); process.exit(2) }
if (!found.length) { console.error(`No examples matched in ${root}`); process.exit(2) }
syncWork([...new Set(found.map(e => e.skill))])
const manifest = join(work, "pixi.toml")

const planned = []
for (const e of found) {
  const d = directives(readFileSync(e.makefile, "utf8"))
  if (!d.runs.length) { planned.push({ ...e, config: "-", status: "FAIL", detail: "no '# runs: <configurations>' line in the Makefile header" }); continue }
  if (!d.platforms.includes(platform)) { planned.push({ ...e, config: d.runs.join(","), status: "skip", detail: `only ${d.platforms.join(", ")}` }); continue }
  for (const config of d.runs.filter(c => !configFilter || configFilter.includes(c))) planned.push({ ...e, config, d })
}
if (!planned.length) { console.error("No example has a matching configuration"); process.exit(2) }
console.log(`${planned.length} run(s) of ${found.length} example(s) from ${root}, in ${work} on ${platform}`)

// The environments and the tools once, before any example runs, so that no example's timeout includes them.
let setupProblem
if (planned.some(p => !p.status)) {
  for (const env of new Set(["default", "qemu", ...planned.filter(p => !p.status).map(p => p.d.environment)])) {
    const t0 = Date.now()
    process.stdout.write(`installing environment ${env} … `)
    const r = await run(pixi, ["install", "--locked", "--manifest-path", manifest, "-e", env], { timeout: 3600 })
    if (r.code !== 0) { setupProblem = `pixi install -e ${env} failed: ${r.error?.message ?? ""}\n${tail(r.output)}`; console.log("FAILED"); break }
    console.log(`done (${((Date.now() - t0) / 1000).toFixed(0)} s)`)
  }
  if (!setupProblem) {
    const t0 = Date.now()
    process.stdout.write("tools: QEMU, Microkit SDK, seL4 sources … ")
    const r = await run(pixi, ["run", "-q", "--locked", "--manifest-path", manifest, "setup"], { timeout: 3600 })
    if (r.code !== 0) { setupProblem = `pixi run setup failed${r.timedOut ? " (timed out)" : ""}:\n${tail(r.output)}`; console.log("FAILED") }
    else console.log(`done (${((Date.now() - t0) / 1000).toFixed(0)} s)`)
  }
}

const results = []
for (const p of planned) {
  let { status, detail } = p
  if (!status && setupProblem) { status = "FAIL"; detail = setupProblem }
  if (!status) {
    const t0 = Date.now()
    const r = await run(pixi, ["run", "-q", "--locked", "--manifest-path", manifest, "-e", p.d.environment, "make", "-s", "-C", join(p.skill, p.name), "run", `CONFIG=${p.config}`], { timeout: p.d.timeout })
    const seconds = (Date.now() - t0) / 1000
    const passed = /^(qemu_run|sdf_check): OK \(([^)]*)\)/m.exec(r.output)
    const notRun = /^not run here: (.*)$/m.exec(r.output)
    if (r.timedOut) { stopStrayQemu(); status = "FAIL"; detail = `did not finish within ${p.d.timeout} s\n${tail(r.output)}` }
    else if (r.error) { status = "FAIL"; detail = `${r.error.message}\n${tail(r.output)}` }
    else if (notRun) { status = "skip"; detail = notRun[1] }
    else if (r.code !== 0) { status = "FAIL"; detail = `exit ${r.code ?? r.signal}\n${tail(r.output)}` }
    else if (!passed) { status = "FAIL"; detail = `no "qemu_run: OK" or "sdf_check: OK" line\n${tail(r.output)}` }
    else { status = "ok"; detail = `${seconds.toFixed(1)} s with the build; ${passed[1] === "qemu_run" ? "QEMU" : "tool checks"}: ${passed[2]}` }
    writeFileSync(join(work, p.skill, p.name, `${p.config}.out`), r.output)
  }
  results.push({ ...p, status, detail })
  const label = `${p.skill}/${p.name} [${p.config}]`
  console.log(`${status === "ok" ? "ok  " : status === "skip" ? "skip" : "FAIL"} ${label}${status === "FAIL" ? `\n     ${detail.replace(/\n/g, "\n     ")}` : ` (${detail})`}`)
}
const failed = results.filter(r => r.status === "FAIL")
const summary = `${results.filter(r => r.status === "ok").length} ok, ${failed.length} failed, ${results.filter(r => r.status === "skip").length} skipped (${platform}; outputs in ${work}/<skill>/<example>/<configuration>.out)`
console.log(summary)
writeFileSync(join(work, `results-${platform}${skillFilter ? `-${skillFilter}` : ""}.txt`), [summary, ...results.map(r => `${r.status}\t${r.skill}/${r.name}\t${r.config}\t${r.detail.split("\n")[0]}`)].join("\n") + "\n")
process.exit(failed.length ? 1 : 0)
