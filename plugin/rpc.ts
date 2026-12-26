import type { Rpc } from "@opencode/plugin/rpc"
import type { BackendStatus } from "./backend.js"
import type { DownloadState } from "./references.js"
import type { Progress, SyncReport } from "./library.js"
import type { Settings } from "./settings.js"

const output = {} as const
/** A handler that throws answers with its message (shown to the user), not the server's generic "RPC call failed". */
const errors = { failed: { type: "object" } } as const
const object = (properties: Record<string, unknown>, required: string[] = []) => ({ type: "object", properties, required, additionalProperties: false }) as const

export const KnowhowRpc = {
  id: "oc-knowhow.admin",
  methods: {
    state: { input: object({}), output, errors },
    update: { input: object({ ml: { type: "boolean" }, datascience: { type: "boolean" }, figures: { type: "boolean" }, odin: { type: "boolean" }, robotics: { type: "boolean" }, clibs: { type: "boolean" }, jai: { type: "boolean" }, compilers: { type: "boolean" }, sel4: { type: "boolean" }, jaiRoot: { type: ["string", "null"], maxLength: 4000 }, library: { type: "boolean" }, autoDownload: { type: "boolean" } }), output, errors },
    addFolder: { input: object({ path: { type: "string", minLength: 1, maxLength: 4000 }, name: { type: "string", maxLength: 80 } }, ["path"]), output, errors },
    removeFolder: { input: object({ path: { type: "string", minLength: 1, maxLength: 4000 } }, ["path"]), output, errors },
    downloadReferences: { input: object({}), output, errors },
    reindex: { input: object({}), output, errors },
    installSearch: { input: object({}), output, errors },
  },
  events: {},
} as const satisfies Rpc.PortableDefinition

export interface StateView {
  readonly version: string
  readonly settings: Settings
  readonly dataDirectory: string
  readonly references: readonly DownloadState[]
  readonly sources: { readonly library: string; readonly id: string; readonly title: string; readonly status: string; readonly sections: number; readonly error?: string }[]
  readonly progress?: Progress
  readonly lastSync?: SyncReport & { readonly at: string }
  readonly search: BackendStatus & { readonly shared?: string }
  /** The Jai compiler found on this computer (its bundle is indexed locally), and the version the skills were validated with. */
  readonly jai: { readonly validated: string; readonly found?: { readonly version: string; readonly path: string; readonly date?: string; readonly compiler?: string; readonly newer: boolean } }
  /** The last automatic update of downloaded references (new references and new pinned versions). */
  readonly lastDownload?: { readonly at: string; readonly downloaded: number; readonly failed: number }
  /** Recent problems of this version on this computer (also in <data>/warnings.log), newest last. */
  readonly problems: readonly string[]
}
