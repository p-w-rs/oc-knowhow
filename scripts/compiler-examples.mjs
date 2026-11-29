// Runs the tensor-compiler examples (examples/compilers/<skill>/<name>.py) in their Pixi environments and checks what
// each example's header says. An installed snapshot must stay unchanged, so the examples run from a copy: by default
// <data>/compiler-examples (data = $XDG_DATA_HOME/oc-knowhow, or ~/.local/share/oc-knowhow), where Pixi keeps the
// environments between runs (the first run installs them: several GB).
//   pixi run compiler-examples                                   every example on this computer
//   pixi run compiler-examples -- --skill tvm-relax --filter metal
//   pixi run compiler-examples -- --remote <ssh-host> --ssh-config "$OCM_SSH_CONFIG" [--kit name]   (remote dir ~/oc-validate/compilers/<kit>)
//   pixi run compiler-examples -- --list
//   pixi exec --spec nodejs=24 node scripts/compiler-examples.mjs …   (the same without this repository's Pixi task)
// Header directives: comment lines at the top of the example (before its first line of code), one per line:
//   # env: <environment>        the Pixi environment that runs it: tvm, tinygrad or openxla (required)
//   # platforms: macos linux    where it applies (default: both)
//   # needs: metal|cuda|clang   skipped when missing (metal: macOS; cuda: nvidia-smi lists a GPU; clang: clang in the example's Pixi environment)
//   # expect-contains: <text>   the output must contain this (repeatable); exit status 0 is always required
//   # timeout: <seconds>        default 600
//   # run-env: KEY=VALUE …      extra environment variables for the run
import { spawnSync } from "node:child_process"
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const argv = process.argv.slice(2)
const option = name => { const i = argv.indexOf(`--${name}`); return i >= 0 ? argv[i + 1] : undefined }
const flag = name => argv.includes(`--${name}`)
const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(option("root") ?? join(here, "..", "examples", "compilers"))
const data = process.env.OC_KNOWHOW_DATA_DIR ?? join(process.env.XDG_DATA_HOME || join(homedir(), ".local", "share"), "oc-knowhow")
const work = resolve(option("work") ?? join(data, "compiler-examples"))
const skillFilter = option("skill")
const nameFilter = option("filter")
const platform = process.platform === "darwin" ? "macos" : "linux"
const tail = (text, n = 1500) => { const t = text.trim(); return t.length > n ? `…${t.slice(-n)}` : t }

function examples() {
  const found = []
  if (!existsSync(root)) return found
  for (const skill of readdirSync(root).sort()) {
    const dir = join(root, skill)
    if (skill.startsWith(".") || !statSync(dir).isDirectory() || (skillFilter && skill !== skillFilter)) continue
    for (const name of readdirSync(dir).sort()) {
      if (!name.endsWith(".py") || name.startsWith("_") || name.startsWith(".")) continue
      if (nameFilter && !`${skill}/${name}`.includes(nameFilter)) continue
      found.push({ skill, name, path: join(dir, name) })
    }
  }
  return found
}

function directives(text) {
  const d = { env: undefined, platforms: ["macos", "linux"], needs: [], contains: [], timeout: 600, runEnv: {} }
  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (!line.trim()) continue
    if (!line.startsWith("#")) break
    const m = /^#\s*([A-Za-z][A-Za-z-]*):\s?(.*)$/.exec(line)
    if (!m) continue
    const [, key, value = ""] = m
    switch (key.toLowerCase()) {
      case "env": d.env = value.trim().split(/\s+/)[0]; break
      case "platforms": d.platforms = value.trim().split(/[\s,]+/).filter(Boolean); break
      case "needs": d.needs.push(...value.trim().split(/[\s,]+/).filter(Boolean)); break
      case "expect-contains": d.contains.push(value.trim()); break
      case "timeout": d.timeout = Number(value.trim()) || d.timeout; break
      case "run-env": for (const pair of value.trim().split(/\s+/).filter(Boolean)) { const at = pair.indexOf("="); if (at > 0) d.runEnv[pair.slice(0, at)] = pair.slice(at + 1) } break
    }
  }
  return d
}

function findPixi() {
  const candidates = [process.env.PIXI_EXE, ...(process.env.PATH ?? "").split(":").filter(Boolean).map(dir => join(dir, "pixi")),
    join(homedir(), ".pixi", "bin", "pixi"), join(homedir(), ".local", "bin", "pixi"), "/usr/local/bin/pixi", "/usr/bin/pixi", "/opt/homebrew/bin/pixi"]
  return candidates.find(path => path && existsSync(path))
}

/** This process's environment without the activation of an outer Pixi environment (e.g. `pixi run compiler-examples`). */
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

const available = new Map()
/** Hardware needs are checked before installing anything; tool needs (clang) inside the example's environment. */
function has(need, env) {
  const key = need === "clang" ? `${need}@${env}` : need
  if (available.has(key)) return available.get(key)
  let ok = false
  if (need === "metal") ok = platform === "macos"
  else if (need === "cuda") { const r = spawnSync("nvidia-smi", ["-L"], { encoding: "utf8", timeout: 30_000 }); ok = r.status === 0 && /GPU \d/.test(r.stdout ?? "") }
  else if (need === "clang") ok = spawnSync(pixi, ["run", "-q", "--locked", "--manifest-path", manifest, "-e", env, "clang", "--version"], { cwd: work, env: cleanEnv(), encoding: "utf8", timeout: 120_000 }).status === 0
  available.set(key, ok)
  return ok
}

/** The examples folder (Pixi manifest, lock and one folder per skill) copied into the work folder, keeping its .pixi. */
function syncWork(skills) {
  mkdirSync(work, { recursive: true })
  for (const file of ["pixi.toml", "pixi.lock"]) cpSync(join(root, file), join(work, file))
  for (const skill of skills) {
    rmSync(join(work, skill), { recursive: true, force: true })
    cpSync(join(root, skill), join(work, skill), { recursive: true })
  }
}

// ---- remote: copy the examples and this script, run there with the remote's Pixi
const remote = option("remote")
if (remote) {
  const config = option("ssh-config")
  const ssh = config ? ["-F", config] : []
  const kit = `oc-validate/compilers/${option("kit") ?? "kit"}`
  const forwarded = []
  for (let i = 0; i < argv.length; i++) {
    if (["--remote", "--ssh-config", "--root", "--work", "--kit"].includes(argv[i])) { i++; continue }
    forwarded.push(argv[i])
  }
  const step = (command, args) => { const r = spawnSync(command, args, { stdio: "inherit" }); if (r.status !== 0) { console.error(`${command} failed (exit ${r.status})`); process.exit(1) } }
  // -x: no X11 forwarding (a machine set to forward X11 would otherwise get this computer's display)
  step("ssh", [...ssh, "-x", remote, `mkdir -p ${kit}/examples`])
  const rsh = config ? `ssh -x -F '${config}'` : "ssh -x"
  step("rsync", ["-a", "--delete", "--exclude", ".pixi", "-e", rsh, `${root}/`, `${remote}:${kit}/examples/`])
  step("rsync", ["-a", "-e", rsh, fileURLToPath(import.meta.url), `${remote}:${kit}/compiler-examples.mjs`])
  const command = `cd ~/${kit} && PIXI=$(command -v pixi || echo ~/.pixi/bin/pixi) && PIXI_EXE="$PIXI" "$PIXI" exec --spec nodejs=24 node compiler-examples.mjs --root examples --work ~/${kit}/run ${forwarded.map(a => `'${a.replace(/'/g, "'\\''")}'`).join(" ")}`
  const result = spawnSync("ssh", [...ssh, "-x", remote, command], { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 })
  process.stdout.write(result.stdout ?? ""); process.stderr.write(result.stderr ?? "")
  mkdirSync(work, { recursive: true })
  writeFileSync(join(work, `results-${remote}${skillFilter ? `-${skillFilter}` : ""}.txt`), result.stdout ?? "")
  process.exit(result.status ?? 1)
}

// ---- local
const found = examples()
if (flag("list")) { for (const e of found) console.log(`${e.skill}/${e.name}\t${directives(readFileSync(e.path, "utf8")).env ?? "(no env)"}`); process.exit(0) }
const pixi = findPixi()
if (!pixi) { console.error("Pixi is needed (https://pixi.sh)"); process.exit(2) }
if (!found.length) { console.error(`No examples matched in ${root}`); process.exit(2) }
syncWork([...new Set(found.map(e => e.skill))])
const manifest = join(work, "pixi.toml")
console.log(`${found.length} example(s) from ${root}, run in ${work} on ${platform}`)

const planned = found.map(example => {
  const d = directives(readFileSync(example.path, "utf8"))
  if (!d.env) return { ...example, d, status: "FAIL", detail: "no '# env: <environment>' line in the header" }
  if (!d.platforms.includes(platform)) return { ...example, d, status: "skip", detail: `only ${d.platforms.join(", ")}` }
  const missing = d.needs.filter(need => need !== "clang" && !has(need))
  if (missing.length) return { ...example, d, status: "skip", detail: `needs ${missing.join(", ")}` }
  return { ...example, d }
})

// Each environment once, before any example runs, so that an example's timeout never includes an installation.
const installed = new Map()
for (const env of new Set(planned.filter(p => !p.status).map(p => p.d.env))) {
  const t0 = Date.now()
  process.stdout.write(`installing environment ${env} … `)
  const r = spawnSync(pixi, ["install", "--locked", "--manifest-path", manifest, "-e", env], { cwd: work, env: cleanEnv(), encoding: "utf8", timeout: 3_600_000, maxBuffer: 64 * 1024 * 1024 })
  const ok = r.status === 0
  installed.set(env, ok ? undefined : `pixi install -e ${env} failed: ${r.error?.message ?? ""}\n${tail(`${r.stdout ?? ""}${r.stderr ?? ""}`)}`)
  console.log(ok ? `done (${((Date.now() - t0) / 1000).toFixed(0)} s)` : "FAILED")
}

const results = []
for (const p of planned) {
  let { status, detail } = p
  if (!status && installed.get(p.d.env)) { status = "FAIL"; detail = installed.get(p.d.env) }
  if (!status && p.d.needs.includes("clang") && !has("clang", p.d.env)) { status = "skip"; detail = `needs clang (not in the ${p.d.env} environment)` }
  if (!status) {
    const t0 = Date.now()
    // -q: no Pixi notices (e.g. manifest deprecation warnings of newer Pixi versions) mixed into the example's output
    const r = spawnSync(pixi, ["run", "-q", "--locked", "--manifest-path", manifest, "-e", p.d.env, "python", join(p.skill, p.name)],
      { cwd: work, env: cleanEnv(p.d.runEnv), encoding: "utf8", timeout: p.d.timeout * 1000, maxBuffer: 128 * 1024 * 1024 })
    const seconds = (Date.now() - t0) / 1000
    const both = `${r.stdout ?? ""}${r.stderr ?? ""}`
    const missing = p.d.contains.filter(text => !both.includes(text))
    if (r.error) { status = "FAIL"; detail = `did not finish: ${r.error.message}\n${tail(both)}` }
    else if (r.status !== 0) { status = "FAIL"; detail = `exit ${r.status ?? r.signal}\n${tail(both)}` }
    else if (missing.length) { status = "FAIL"; detail = `output lacks: ${missing.map(m => JSON.stringify(m)).join(", ")}\n${tail(both)}` }
    else { status = "ok"; detail = `${seconds.toFixed(1)} s, env ${p.d.env}` }
    writeFileSync(join(work, p.skill, `${p.name.replace(/\.py$/, "")}.out`), both)
  }
  results.push({ ...p, status, detail })
  console.log(`${status === "ok" ? "ok  " : status === "skip" ? "skip" : "FAIL"} ${p.skill}/${p.name}${status === "FAIL" ? `\n     ${detail.replace(/\n/g, "\n     ")}` : ` (${detail})`}`)
}
const failed = results.filter(r => r.status === "FAIL")
const summary = `${results.filter(r => r.status === "ok").length} ok, ${failed.length} failed, ${results.filter(r => r.status === "skip").length} skipped (${platform}; outputs in ${work}/<skill>/<name>.out)`
console.log(summary)
writeFileSync(join(work, `results-${platform}${skillFilter ? `-${skillFilter}` : ""}.txt`), [summary, ...results.map(r => `${r.status}\t${r.skill}/${r.name}\t${r.detail.split("\n")[0]}`)].join("\n") + "\n")
process.exit(failed.length ? 1 : 0)
