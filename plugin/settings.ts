import { readFileSync, statSync } from "node:fs"
import { mkdir, rename, writeFile } from "node:fs/promises"
import { homedir } from "node:os"
import { isAbsolute, join } from "node:path"

export const PLUGIN_ID = "oc-knowhow"
export const VERSION = "1.16.2"

export const dataDirectory = (configured?: string) => configured ?? join(process.env.XDG_DATA_HOME || join(homedir(), ".local", "share"), PLUGIN_ID)

/** Skill groups the user can turn off. */
export const GROUPS = {
  ml: ["ml-training", "ml-data", "ml-tuning", "ml-qat", "ml-metrics", "ml-deploy", "gpu-kernels"],
  datascience: ["stats-inference", "experiment-design", "datasets", "field-methods", "arrow", "polars"],
  figures: ["gnuplot", "diagrams"],
  odin: ["odin", "odin-performance", "odin-targets"],
  robotics: ["zenoh", "zenoh-ros2", "mcap", "rerun", "robot-serialization", "dora", "robot-math", "mcu-tooling", "mujoco", "genesis", "isaac-sim", "opencv"],
  clibs: ["c-platform", "c-networking", "c-crypto", "c-data", "c-gamedev", "c-perf"],
  jai: ["jai", "jai-metaprogramming", "jai-systems", "jai-modules"],
  compilers: ["tensor-compilers", "tvm", "tvm-tensorir", "tvm-relax", "tvm-tirx", "tvm-backends", "tinygrad", "tinygrad-backends", "stablehlo", "xla", "iree", "tensor-compiler-research", "tensor-networks", "itensor"],
  sel4: ["sel4", "sel4-microkit", "sel4-sddf", "sel4-userland", "sel4-verification"],
} as const
export type Group = keyof typeof GROUPS

/** Runs `work` once at a time. A call during a run makes it run again, so a change made meanwhile is never missed. */
export function coalesced(work: () => Promise<unknown>, failed: (error: unknown) => void): () => Promise<void> {
  let running: Promise<void> | undefined
  let again = false
  return () => {
    again = true
    return running ??= (async () => {
      while (again) {
        again = false
        try { await work() } catch (error) { failed(error) }
      }
      running = undefined
    })()
  }
}

export interface LibraryFolder { readonly path: string; readonly name: string }
export interface Settings {
  readonly ml: boolean
  readonly datascience: boolean
  readonly figures: boolean
  readonly odin: boolean
  readonly robotics: boolean
  readonly clibs: boolean
  /** Jai skills, and the local library built from the installed Jai compiler. */
  readonly jai: boolean
  /** The Jai compiler folder, when it is not at ~/jai/current. */
  readonly jaiRoot?: string
  /** Tensor compilers (Apache TVM, tinygrad, StableHLO, XLA, IREE, recent research) and tensor networks (ITensor). */
  readonly compilers: boolean
  /** seL4: the kernel and its API, Microkit, sDDF and LionsOS, userland and build tooling, what the proofs cover. */
  readonly sel4: boolean
  /** Library tools (search your folders and the downloaded free references). */
  readonly library: boolean
  /** Once free references were downloaded, fetch new ones and new pinned versions automatically. */
  readonly autoDownload: boolean
  readonly folders: readonly LibraryFolder[]
}

export const DEFAULTS: Settings = { ml: true, datascience: true, figures: true, odin: true, robotics: true, clibs: true, jai: true, compilers: true, sel4: true, library: true, autoDownload: true, folders: [] }

export function normalizeSettings(raw: unknown, base: Settings = DEFAULTS): Settings {
  const value = raw && typeof raw === "object" && !Array.isArray(raw) ? raw as Record<string, unknown> : {}
  const result: Record<string, unknown> = { ...DEFAULTS, ...base }
  for (const key of ["ml", "datascience", "figures", "odin", "robotics", "clibs", "jai", "compilers", "sel4", "library", "autoDownload"] as const) if (typeof value[key] === "boolean") result[key] = value[key]
  if (value.jaiRoot === null || value.jaiRoot === "") delete result.jaiRoot
  else if (typeof value.jaiRoot === "string") { const path = value.jaiRoot.trim().replace(/^~(?=\/|$)/, homedir()); if (isAbsolute(path)) result.jaiRoot = path }
  if (Array.isArray(value.folders)) {
    result.folders = value.folders.flatMap(item => {
      const folder = item as Record<string, unknown>
      const path = typeof folder?.path === "string" ? folder.path.replace(/^~(?=\/|$)/, homedir()) : ""
      if (!path || !isAbsolute(path)) return []
      return [{ path, name: typeof folder.name === "string" && folder.name.trim() ? folder.name.trim().slice(0, 80) : path.split("/").filter(Boolean).pop() ?? path }]
    }).slice(0, 20)
  }
  return result as unknown as Settings
}

/**
 * Changes with every write; "" without the file. The time alone is not enough: on Linux two writes a few milliseconds
 * apart can carry the same one, but each write is a new file (temporary, then renamed), so its number differs.
 */
const fileVersion = (path: string) => { try { const { mtimeMs, ino, size } = statSync(path); return `${mtimeMs}:${ino}:${size}` } catch { return "" } }

/** `<data>/settings.json`, shared by every OpenCode server on this computer. */
export class SettingsStore {
  #value: Settings = DEFAULTS
  #version = "unread"
  private constructor(readonly path: string) {}

  static async open(directory: string): Promise<SettingsStore> {
    await mkdir(directory, { recursive: true, mode: 0o700 })
    const store = new SettingsStore(join(directory, "settings.json"))
    store.current()
    return store
  }

  current(): Settings {
    const version = fileVersion(this.path)
    if (version !== this.#version) {
      this.#version = version
      try { this.#value = version ? normalizeSettings(JSON.parse(readFileSync(this.path, "utf8"))) : DEFAULTS } catch { this.#value = DEFAULTS }
    }
    return this.#value
  }

  async update(patch: unknown): Promise<Settings> {
    const next = normalizeSettings(patch, this.current())
    const temporary = `${this.path}.${process.pid}.tmp`
    await writeFile(temporary, JSON.stringify(next, null, 2) + "\n", { mode: 0o600 })
    await rename(temporary, this.path)
    return this.current()
  }

  watch(listener: (settings: Settings) => void, intervalMs = 3000): () => void {
    let last = JSON.stringify(this.current())
    const timer = setInterval(() => { const now = JSON.stringify(this.current()); if (now !== last) { last = now; listener(this.current()) } }, intervalMs)
    timer.unref?.()
    return () => clearInterval(timer)
  }
}
