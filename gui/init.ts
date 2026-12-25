// oc-knowhow in OpenCode Desktop: the Know-how settings page (skill groups, the Jai folder, the reference library).
import plugin from "@opencode/plugin"
import ui from "@opencode/ui"

const ADMIN = "oc-knowhow.admin"

type Group = "datascience" | "figures" | "ml" | "compilers" | "sel4" | "odin" | "robotics" | "jai" | "clibs" | "library"
interface StateView {
  version: string
  settings: Record<Group, boolean> & { autoDownload: boolean; jaiRoot?: string | null; folders: { name: string; path: string }[] }
  dataDirectory: string
  references: { title: string; state: "downloaded" | "missing" | "link" | string; error?: string }[]
  sources: { sections: number }[]
  progress?: { step: string; done: number; total: number }
  lastSync?: { at: string; failed: unknown[] }
  search: { supported: boolean; installed: boolean; installing?: { step: string }; shared?: string }
  jai: { validated: string; found?: { version: string; path: string; date?: string; compiler?: string; newer: boolean } }
  lastDownload?: { at: string; downloaded: number; failed: number }
  problems: string[]
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error)).replace(/^.*?Error: /, "")

const GROUPS: [Group, string, string][] = [
  ["datascience", "Data science", "Skills: stats-inference (choosing and running tests, effect sizes and intervals, multiple comparisons, Bayesian options, what is outdated), experiment-design (ablations, whether model A really beats B, seeds and budgets, reporting standards) and datasets (collection, labeling, leakage, splits, documentation, versioning); arrow (columnar memory, Parquet, IPC, Flight, the C Data Interface from C and Odin) and polars (lazy queries, time-series joins, streaming, GPU engine)."],
  ["figures", "Figures and diagrams", "Skills: gnuplot (2D/3D, interactive and animated plots, more than three dimensions, publication output, worked examples) and diagrams (D2, Graphviz, Mermaid, TikZ). Agents render and look at the result before showing you."],
  ["ml", "Machine learning", "Skills: ml-training (CUDA/ROCm Pixi environments, MLflow), ml-data (formats and loaders that keep GPUs busy), ml-tuning (Smith's LR range test and 1cycle, batch size, optimizers incl. Muon, normalization, regularization, EMA), ml-qat (quantization-aware training), ml-metrics (COCO AP/AR, TIDE, and metrics for every task), ml-deploy (TensorRT 11 and Jetson) and gpu-kernels (Triton, CUDA/HIP)."],
  ["compilers", "Tensor compilers and tensor networks", "Skills: tensor-compilers (how TVM, tinygrad, XLA and IREE work and compare, and which to use), tvm, tvm-tensorir, tvm-relax, tvm-tirx and tvm-backends (Apache TVM 0.27 from tvm-ffi to code generation and the runtime), tinygrad and tinygrad-backends, stablehlo, xla and iree, tensor-compiler-research (recent papers and what today's compilers already do), tensor-networks and itensor. With tested examples in Python and Julia; the library holds their source to search."],
  ["sel4", "seL4", "Skills: sel4 (the kernel API at expert level, up to 17.0.0), sel4-microkit (Microkit 2.4 systems), sel4-sddf (drivers with sDDF 0.7, LionsOS, libvmm), sel4-userland (CMake builds, sel4test, capDL, CAmkES, rust-sel4) and sel4-verification (what is proved for which configuration). Tested examples build with clang and run in QEMU on aarch64, riscv64 and x86_64. The library holds the kernel, manual, proofs, Microkit, sDDF and LionsOS sources and the papers."],
  ["odin", "Odin", "Skills: odin (language, core and vendor packages, the compiler at expert level, C interop, testing), odin-performance (allocators and memory strategies, data-oriented design, SIMD, profiling) and odin-targets (embedded/freestanding and WebAssembly). The library holds the Odin core and vendor source to search."],
  ["robotics", "Robotics", "Skills: zenoh, zenoh-ros2, mcap, rerun, robot-serialization (FlatBuffers, Protobuf over Zenoh and MCAP), dora, robot-math (Eigen, Lie groups, GTSAM, Ceres, ICP), mcu-tooling (probe-rs, Renode, pico-sdk, ESP-IDF), the simulators mujoco, genesis and isaac-sim, and opencv."],
  ["jai", "Jai", "Skills: jai (the language and compiler, habits from C, C++ and Odin that are wrong in Jai), jai-metaprogramming, jai-systems and jai-modules, with tested examples. The Jai beta is not redistributable: the library indexes your installed compiler's lessons, module source and changelog on this computer only."],
  ["clibs", "C libraries", "Skills: c-platform (SDL3, sokol, clay), c-networking (ENet, librg, zpl), c-crypto (Monocypher, libsodium), c-data (yyjson, xxHash, zstd, lz4), c-gamedev (flecs, Jolt, meshoptimizer, ufbx, cgltf) and c-perf (Tracy, mimalloc, rpmalloc), from C and from Odin. The library holds their source to search."],
]

export default plugin.defineWindow(ctx => {
  const Server = ctx.GetService("Server")
  const Toast = ctx.GetService("Toast")
  const Dialog = ctx.GetService("Dialog")
  const Workspace = ctx.GetService("Workspace")
  let alive = true
  ctx.Disposing.Connect(() => { alive = false })

  /** Calls the server part; throws with its message when it fails. */
  async function rpc<T>(method: string, input: object): Promise<T> {
    const res = await Server.RpcAsync(ADMIN, method, input)
    if (!res.ok) throw new Error(res.json?.message ?? res.json?.error?.message ?? res.error ?? `HTTP ${res.status}`)
    const json = res.json as { output?: unknown } | undefined
    return (json && typeof json === "object" && "output" in json ? json.output : json) as T
  }

  const changed = ctx.CreateSignal()
  let state: StateView | undefined
  let stateError: string | undefined
  let loading = false
  async function refresh() {
    if (loading) return
    loading = true
    try { state = await rpc<StateView>("state", {}); stateError = undefined }
    catch (cause) { stateError = message(cause) }
    finally { loading = false; changed.Fire() }
  }
  async function act(method: string, input: object, success?: string) {
    try { const next = await rpc<StateView>(method, input); if (next?.settings) state = next; if (success) Toast.Success(success) }
    catch (cause) { Toast.Error("Know-how", message(cause)) }
    changed.Fire()
  }
  // While downloads, indexing or the search engine download run, keep their progress current.
  task.spawn(async () => { while (alive) { await task.wait(1.5); if (state?.progress || state?.search.installing) await refresh() } })

  /** A folder from the system picker, or typed (for a server on another computer, or when the picker is cancelled). */
  async function chooseFolder(title: string, typed = false): Promise<string | undefined> {
    const picked = typed ? null : await Workspace.PickDirectoryAsync({ title }).catch(() => null)
    if (picked) return picked
    if (!typed) return undefined
    const text = await Dialog.PromptAsync({ title, body: "The folder's full path on the computer OpenCode's server runs on.", placeholder: "~/Documents/library" })
    return text?.trim() || undefined
  }
  async function setJaiFolder(typed: boolean) {
    const path = await chooseFolder("Jai folder", typed)
    if (path) await act("update", { jaiRoot: path }, "Jai folder set; indexing in the background")
  }
  async function addFolder(typed: boolean) {
    const path = await chooseFolder("Add a folder to the reference library", typed)
    if (path) await act("addFolder", { path }, "Folder added; indexing in the background")
  }
  async function removeFolder(item: { name: string; path: string }) {
    if (!(await Dialog.ConfirmAsync({ title: `Remove ${item.name} from the library?`, body: "Its index is deleted; the folder and its files stay as they are." }))) return
    await act("removeFolder", { path: item.path }, "Folder removed from the library")
  }

  const note = (text: string, color: Color = "text-weak") => ui.text(text, { size: 12, color, wrap: true })
  const button = (text: string, onPress: () => void, variant: "ghost" | "contrast" = "ghost", icon?: IconName) =>
    ui.button({ text, size: "small", variant, ...(icon && { icon }), onPress: () => onPress() })
  const extra = (...children: UiNode[]) => ui.col({ gap: 6, pl: 4, pb: 4 }, children)
  const toggle = (key: Group | "autoDownload") => ui.switch({
    checked: !!state?.settings[key], label: key,
    onChange: event => void act("update", { [key]: event.checked ?? !state?.settings[key] }),
  })

  function jaiExtra(s: StateView): UiNode {
    const found = s.jai.found
    return extra(
      note(`Validated with ${s.jai.validated}.`),
      found
        ? note(`Installed: Jai ${found.version}${found.date ? ` (${found.date})` : ""} at ${found.path}${found.compiler ? "" : " (no compiler for this OS in bin/)"}.${found.newer ? ` Newer than the validated ${s.jai.validated}: agents are told to check the changelog and re-run the examples.` : ""}`)
        : note("No Jai compiler found (looked in ~/jai/current and ~/jai). Unpack the beta there, or choose its folder.", "status-warning"),
      ui.row({ gap: 8, align: "center" }, [
        note(`Folder: ${s.settings.jaiRoot ?? "~/jai/current (default)"}`), ui.spacer(),
        ...(s.settings.jaiRoot ? [button("Reset", () => void act("update", { jaiRoot: null }, "Using ~/jai/current"))] : []),
        button("Type path…", () => void setJaiFolder(true)),
        button("Choose…", () => void setJaiFolder(false)),
      ]),
    )
  }

  function libraryRows(s: StateView): UiNode[] {
    const refs = s.references
    const downloaded = refs.filter(item => item.state === "downloaded").length
    const missing = refs.filter(item => item.state === "missing").length
    const links = refs.filter(item => item.state === "link").length
    const failed = refs.filter(item => item.error)
    const sections = s.sources.reduce((sum, item) => sum + item.sections, 0)
    const rows: UiNode[] = [
      ui.settingsRow({ id: "library", title: "Reference library", description: "Agents search books, papers, manuals and standards for ground truth, with page citations. Everything stays on this computer: free references are downloaded here, and your own folders are indexed here, never shared or exported." }, toggle("library")),
    ]
    if (!s.settings.library) return rows
    rows.push(extra(
      ui.row({ gap: 8, align: "center" }, [
        note(`Free references: ${downloaded} downloaded, ${missing} not yet, ${links} read online.`), ui.spacer(),
        ...(missing ? [button("Download free references", () => void act("downloadReferences", {}, "Downloading in the background"), "contrast", "download")] : []),
      ]),
      ...(failed.length ? [note(`Could not download: ${failed.map(item => item.title).join(", ")}`, "status-danger")] : []),
    ))
    if (downloaded) rows.push(ui.settingsRow({
      id: "autoDownload", title: "Keep downloaded references up to date",
      description: `New references and new versions of pinned sources are downloaded in the background when OpenCode starts and then hourly.${s.lastDownload ? ` Last update ${new Date(s.lastDownload.at).toLocaleString()}: ${s.lastDownload.downloaded} downloaded${s.lastDownload.failed ? `, ${s.lastDownload.failed} failed (retried later)` : ""}.` : ""}`,
    }, toggle("autoDownload")))
    return rows
  }

  function folderRows(s: StateView): UiNode[] {
    const rows: UiNode[] = s.settings.folders.map(item => ui.settingsRow({ id: `folder-${item.path}`, title: item.name, description: item.path },
      ui.iconButton({ icon: "trash", label: `Remove ${item.name}`, size: "small", variant: "ghost", onPress: () => void removeFolder(item) })))
    if (!rows.length) rows.push(note("No folders yet. PDFs, web pages, Markdown, notebooks, Office files and source code; an optional catalog.json describes each file, or turns a sub-folder such as a cloned repository into one source."))
    rows.push(ui.row({ gap: 8, align: "center" }, [
      note(`${s.sources.length} sources, ${s.sources.reduce((sum, item) => sum + item.sections, 0)} sections indexed.${s.lastSync ? ` Last update ${new Date(s.lastSync.at).toLocaleTimeString()}${s.lastSync.failed.length ? `; ${s.lastSync.failed.length} unreadable` : ""}.` : ""}`),
      ui.spacer(),
      button("Update index", () => void act("reindex", {}, "Updating the index"), "ghost", "refresh"),
      button("Type path…", () => void addFolder(true)),
      button("Add folder…", () => void addFolder(false), "contrast", "plus"),
    ]))
    if (s.progress) rows.push(ui.row({ gap: 8, align: "center" }, [ui.loader({}), note(`${s.progress.step} (${Math.min(s.progress.done + 1, s.progress.total)}/${s.progress.total})…`)]))
    if (s.search.supported && !s.search.installed) rows.push(ui.row({ gap: 8, align: "center" }, s.search.installing
      ? [ui.loader({}), note(`${s.search.installing.step}…`)]
      : [note("Meaning-based search is not installed (keyword search works). Download about 290 MB once."), ui.spacer(), button("Download", () => void act("installSearch", {}), "contrast", "download")]))
    if (s.search.shared) rows.push(note(`Meaning-based search: ${s.search.shared}.`))
    return rows
  }

  ctx.AddSettingsPage({
    id: "knowhow", title: "Know-how", icon: "graduation-cap",
    description: "Expert know-how agents load when a task needs it, and a private reference library they can cite.",
    entries: [{ id: "knowhow", title: "Know-how", description: "Skills and the reference library for data science, figures, machine learning, tensor compilers, tensor networks, seL4, Odin, Jai, robotics and C libraries", keywords: "oc-knowhow sel4 microkit sddf odin jai zenoh ros2 mcap sdl3 sokol enet statistics data science experiment datasets gnuplot diagrams library references tensorrt tvm tinygrad stablehlo xla iree mlir compiler tensor network itensor dmrg" }],
    render: view => {
      if (!state && !stateError && !loading) task.defer(() => void refresh())
      return view.Memo("knowhow", `${changed.Version()}:${view.dark}`, () => {
        if (!state) return stateError
          ? note(`oc-knowhow is not answering: ${stateError}. Is it installed on this server?`, "status-danger")
          : ui.loader({})
        const s = state
        const skillRows: UiNode[] = []
        for (const [key, title, description] of GROUPS) {
          skillRows.push(ui.settingsRow({ id: key, title, description }, toggle(key)))
          if (key === "jai" && s.settings.jai) skillRows.push(jaiExtra(s))
        }
        return ui.col({ gap: 12, w: "full" }, [
          ui.settingsList({ title: "Skills" }, skillRows),
          ui.settingsList({ title: "Library" }, libraryRows(s)),
          ...(s.settings.library ? [ui.settingsList({ title: "Your folders (private)" }, folderRows(s))] : []),
          ...(s.problems.length ? [ui.settingsList({ title: `Recent problems (also in ${s.dataDirectory}/warnings.log)` },
            s.problems.slice(-5).map(line => ui.text(line, { size: 12, color: "text-weak", mono: true, wrap: true, selectable: true })))] : []),
          note(`oc-knowhow ${s.version} · data in ${s.dataDirectory}`),
        ])
      })
    },
  })
})
