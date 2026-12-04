// oc-knowhow in the OpenCode TUI: /knowhow opens what Settings > Know-how shows in OpenCode
// Desktop: which skills agents get, the Jai compiler's folder, the reference library (free
// references, your folders, the index, meaning-based search).
import { define, settingItems, type Admin, type Item } from "./tui-admin.js"
import { KnowhowRpc, type StateView } from "./rpc.js"

const FIELDS = Object.keys((KnowhowRpc.methods.update.input as { properties: Record<string, unknown> }).properties)
// The setting items of these fields only.
const only = (...names: string[]) => FIELDS.filter(name => !names.includes(name))
const LABELS: Record<string, string> = {
  datascience: "Data science", figures: "Figures and diagrams", ml: "Machine learning",
  compilers: "Tensor compilers and tensor networks", sel4: "seL4", odin: "Odin", robotics: "Robotics",
  jai: "Jai", clibs: "C libraries", library: "Reference library", autoDownload: "Keep downloaded references up to date",
}

export default define<StateView>({
  id: "oc-knowhow.tui",
  title: "Know-how",
  slash: "knowhow",
  description: "Expert skills and the reference library: settings",
  rpc: KnowhowRpc,
  menu: (state, admin) => {
    const counts = {
      downloaded: state.references.filter(item => item.state === "downloaded").length,
      missing: state.references.filter(item => item.state === "missing").length,
    }
    const items: Item[] = [
      ...settingItems(admin, state.settings, LABELS, ["jaiRoot", "library", "autoDownload"]).map(item => ({ ...item, category: "Skills" })),
    ]
    if (state.settings.jai) {
      items.push({
        title: `Jai folder: ${state.settings.jaiRoot ?? "~/jai/current"}`, category: "Skills",
        description: state.jai.found ? `Jai ${state.jai.found.version} at ${state.jai.found.path}` : "no Jai compiler found there",
        run: async (a: Admin) => {
          const folder = await a.prompt("The Jai bundle's folder", { description: "Empty: ~/jai/current", value: state.settings.jaiRoot ?? "" })
          if (folder !== undefined) await a.try("update", { jaiRoot: folder.trim() || null }, "Jai folder saved; indexing in the background")
        },
      })
    }
    items.push(...settingItems(admin, state.settings, LABELS, only("library")).map(item => ({ ...item, category: "Reference library" })))
    if (state.settings.library) {
      if (counts.missing) items.push({ title: `Download the free references (${counts.missing} not yet)`, category: "Reference library", run: (a: Admin) => a.try("downloadReferences", {}, "Downloading in the background") })
      if (counts.downloaded) items.push(...settingItems(admin, state.settings, LABELS, only("autoDownload")).map(item => ({ ...item, category: "Reference library" })))
      for (const folder of state.settings.folders) {
        items.push({
          title: `Remove ${folder.name}`, description: folder.path, category: "Your folders",
          run: async (a: Admin) => { if (await a.confirm("Remove", `Remove ${folder.name} from the library (the folder stays)?`, "Remove")) await a.try("removeFolder", { path: folder.path }, "Folder removed") },
        })
      }
      items.push({
        title: "Add a folder…", category: "Your folders", description: "PDFs, web pages, Markdown, notebooks, Office files, source code",
        run: async (a: Admin) => {
          const path = await a.prompt("Folder to add", { placeholder: "/Users/you/Documents/library" })
          if (path?.trim()) await a.try("addFolder", { path: path.trim() }, "Folder added; indexing in the background")
        },
      })
      items.push({
        title: "Update the index", category: "Your folders",
        description: `${state.sources.length} sources, ${state.sources.reduce((sum, item) => sum + item.sections, 0)} sections${state.progress ? ` · ${state.progress.step}…` : ""}`,
        run: (a: Admin) => a.try("reindex", {}, "Updating the index"),
      })
      if (state.search.supported && !state.search.installed) {
        items.push(state.search.installing
          ? { title: `${state.search.installing.step}…`, category: "Your folders", disabled: true, run: () => undefined }
          : { title: "Download meaning-based search", category: "Your folders", description: "about 290 MB once; keyword search works without it", run: (a: Admin) => a.try("installSearch", {}, "Downloading in the background") })
      }
    }
    for (const problem of state.problems.slice(-3)) items.push({ title: problem, category: "Recent problems", disabled: true, run: () => undefined })
    return items
  },
})
