// Reference libraries for agents: sources (PDF, web pages, Markdown, notebooks, Office files, gnuplot's demos and docs)
// are converted into clean sections with heading paths and page numbers, indexed for keyword (BM25) and meaning-based
// search, and read back by id with citations. Everything lives in the plugin's data folder; nothing is shipped.
import { execFile } from "node:child_process"
import { createHash, randomBytes } from "node:crypto"
import { readFileSync } from "node:fs"
import { mkdir, open, readdir, readFile, rename, rm, stat, unlink, writeFile } from "node:fs/promises"
import { basename, extname, join, relative, resolve, sep } from "node:path"
import { fileURLToPath } from "node:url"
import { promisify } from "node:util"
import { colgrep, type Runtime } from "./backend.js"
import { documentKind, extractDocument, readBounded, type Extracted } from "./documents.js"
import { VERSION } from "./settings.js"

const run = promisify(execFile)

export type Status = "current" | "dated" | "superseded" | "unknown"
export interface SourceMeta {
  readonly id: string
  readonly title: string
  readonly authors?: string
  readonly year?: number
  readonly edition?: string
  readonly fields?: readonly string[]
  readonly status?: Status
  readonly supersededBy?: string
  readonly useFor?: string
  readonly note?: string
  readonly license?: string
  readonly url?: string
}
/**
 * A source to index: a file on disk, a source tree (code + READMEs), a changelog, gnuplot's sources, or a link that is
 * only listed. `deep`: a source tree that can change in place (the user's folders, an installed compiler), so its
 * fingerprint looks at every kept file, not only the folder.
 */
export interface SourceInput extends SourceMeta { readonly kind: "file" | "link" | "gnuplot-source" | "source-tree" | "changelog"; readonly path?: string; readonly version?: string; readonly paths?: readonly string[]; readonly exclude?: readonly string[]; readonly extensions?: readonly string[]; readonly deep?: boolean }
export interface Unit { readonly id: number; readonly heading: readonly string[]; readonly pages?: readonly [number, number]; readonly text: string }
/** What the library knows about a stored source, without its section texts (those are loaded on demand). */
export interface StoredInfo { version: 1; library: string; meta: SourceMeta; kind: string; path?: string; fingerprint: string; sections: number; error?: string; indexedAt: string }
interface Stored extends Omit<StoredInfo, "sections"> { units: Unit[] }

export interface LibrarySpec { readonly id: string; readonly name: string; readonly sources: readonly SourceInput[] }
export interface SearchHit {
  readonly ref: string
  readonly source: string
  readonly title: string
  readonly status: Status
  readonly where: string
  readonly excerpt: string
  readonly score: number
  readonly note?: string
}
export interface Progress { step: string; done: number; total: number }
/** The libraries to sync, or a function that gives them when the update starts (it may wait for an earlier one). */
export type Libraries = readonly LibrarySpec[] | (() => Promise<readonly LibrarySpec[]>)
export interface SyncResult { readonly report: SyncReport; readonly libraries: readonly LibrarySpec[] }
interface SyncRun { libraries: Libraries; signal?: AbortSignal; done: Promise<SyncResult> }

const UNIT_CHARS = 6000
/**
 * File types a source tree indexes only when its reference lists them in `extensions`: proof and specification
 * languages (Isabelle theories, literate Haskell, Haskell, SPIN models), interface and system descriptions (XML,
 * Microkit .system, seL4 bitfield specs, capDL, CAmkES), assembly, linker scripts, makefiles, configuration and JSON.
 * Most trees do not want them, and trees indexed before keep their sections.
 */
export const OPT_IN_FILES: ReadonlySet<string> = new Set([".thy", ".lhs", ".hs", ".xml", ".system", ".bf", ".pbf", ".s", ".ld", ".lds", ".mk", ".toml", ".yml", ".json", ".cabal", ".cdl", ".camkes", ".pml", ".promela"])
/**
 * The formats source trees were read in, each with the file types whose reading it changed. A stored tree in an
 * older format is read again only if it contains such a file; otherwise it keeps its sections. v4 (1.7.8): Jai
 * here-strings. v5 (1.8.0): Python and Cython declarations, sphinx-gallery tutorials, reStructuredText titles,
 * TableGen records, and CUDA, Objective-C++ and TableGen files indexed for the first time. v6 (1.9.0): Julia files
 * indexed for the first time. v7 (1.10.0): the opt-in types (Isabelle, Haskell, XML, bitfield specs, assembly, linker
 * scripts, makefiles, configuration, JSON, SPIN models), which trees index only when their reference lists them.
 */
const READ_CHANGES: readonly (readonly [token: string, extensions: readonly string[]])[] = [
  ["v4", [".jai"]],
  ["v5", [".py", ".pyi", ".pyx", ".pxd", ".pxi", ".td", ".rst", ".cu", ".cuh", ".mm"]],
  ["v6", [".jl"]],
  ["v7", [...OPT_IN_FILES]],
]
const TREE_FORMAT = READ_CHANGES.at(-1)![0]
/** File types changed since `token`, or undefined when the token is not a known older format (read again). */
function changedSince(token: string): Set<string> | undefined {
  if (token === "v3") return new Set(READ_CHANGES.flatMap(([, extensions]) => extensions))
  const at = READ_CHANGES.findIndex(([known]) => known === token)
  return at < 0 ? undefined : new Set(READ_CHANGES.slice(at + 1).flatMap(([, extensions]) => extensions))
}
/** Single files whose reading changed in 1.8.0 (their format token went from v2 to v3). */
const FILE_RESPLIT = new Set([".py", ".rst"])
const TEXT_FILES = new Set([".md", ".markdown", ".txt", ".rst", ".tex", ".gp", ".gnu", ".plt", ".dem", ".py", ".d2", ".dot", ".mmd"])
export const LIBRARY_FILES = new Set([...TEXT_FILES, ".pdf", ".html", ".htm", ".ipynb", ".docx", ".pptx", ".xlsx", ".jai", ".odin", ".jl"])

export const slug = (text: string) => text.toLowerCase().normalize("NFKD").replace(/[^\w\s-]/g, "").trim().replace(/[\s_]+/g, "-").replace(/-+/g, "-").slice(0, 60) || "source"
const hash = (data: string | Uint8Array) => createHash("sha256").update(data).digest("hex")
export const terms = (text: string) => text.replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []

// ------------------------------------------------------------------ cleaning and sectioning

/** Removes running headers/footers (lines repeated at the top or bottom of many pages) and joins hyphenated words. */
export function cleanPages(pages: readonly string[]): string[] {
  const split = pages.map(page => page.split(/\r?\n/).map(line => line.trimEnd()))
  const norm = (line: string) => line.trim().toLowerCase().replace(/\d+/g, "#").replace(/\s+/g, " ")
  const counts = new Map<string, number>()
  for (const lines of split) {
    if (lines.length < 6) continue
    const edge = new Set([...lines.slice(0, 2), ...lines.slice(-2)].map(norm).filter(line => line.length > 0 && line.length < 120))
    for (const line of edge) counts.set(line, (counts.get(line) ?? 0) + 1)
  }
  const threshold = Math.max(3, pages.length * 0.3)
  const repeated = new Set([...counts].filter(([line, n]) => n >= threshold || (/^#+$|^page #+( of #+)?$/.test(line) && n >= 3)).map(([line]) => line))
  return split.map(lines => {
    const kept = lines.length < 6 ? lines : lines.filter((line, index) => !((index < 2 || index >= lines.length - 2) && repeated.has(norm(line))))
    return kept.join("\n").replace(/(\p{L})-\n(\p{Ll})/gu, "$1$2").replace(/[ \t]+/g, " ").replace(/\n{3,}/g, "\n\n").trim()
  })
}

/** Splits long text into chunks of about UNIT_CHARS at paragraph boundaries. */
export function chunk(text: string, size = UNIT_CHARS): string[] {
  if (text.length <= size * 1.3) return text.trim() ? [text.trim()] : []
  const parts: string[] = []
  let current = ""
  for (const paragraph of text.split(/\n\s*\n/)) {
    if (current && current.length + paragraph.length > size) { parts.push(current.trim()); current = "" }
    if (paragraph.length > size * 1.5) { for (let i = 0; i < paragraph.length; i += size) parts.push(paragraph.slice(i, i + size)); continue }
    current += `${paragraph}\n\n`
  }
  if (current.trim()) parts.push(current.trim())
  return parts
}

/** PDF pages → sections following the bookmarks (chapter/section paths with page ranges), else groups of pages. */
export function pdfUnits(extracted: Extracted): Omit<Unit, "id">[] {
  const pages = cleanPages(extracted.sections.map(section => section.text.startsWith("(no text") ? "" : section.text))
  const total = pages.length
  const marks = (extracted.outline ?? []).filter(mark => mark.page >= 1 && mark.page <= total && mark.level <= 3)
  const units: Omit<Unit, "id">[] = []
  const pushRange = (heading: string[], from: number, to: number) => {
    // Split by pages so citations stay accurate.
    let start = from, buffer = ""
    for (let page = from; page <= to; page++) {
      const text = pages[page - 1] ?? ""
      if (buffer && buffer.length + text.length > UNIT_CHARS) { units.push({ heading, pages: [start, page - 1], text: buffer.trim() }); buffer = ""; start = page }
      buffer += `${text}\n\n`
    }
    if (buffer.trim()) units.push({ heading, pages: [start, to], text: buffer.trim() })
  }
  if (marks.length >= 3) {
    const sorted = [...marks].sort((a, b) => a.page - b.page || a.level - b.level)
    const path: string[] = []
    if (sorted[0]!.page > 1) pushRange(["Front matter"], 1, sorted[0]!.page - 1)
    for (const [index, mark] of sorted.entries()) {
      path.length = mark.level - 1
      path[mark.level - 1] = mark.title
      const next = sorted.slice(index + 1).find(other => other.page > mark.page)
      // A heading whose children start on the same page owns no pages of its own.
      if (sorted[index + 1] && sorted[index + 1]!.page === mark.page) continue
      pushRange([...path].filter(Boolean), mark.page, next ? Math.max(mark.page, next.page - 1) : total)
    }
  } else pushRange([], 1, total)
  return units.filter(unit => unit.text.length > 40)
}

const ENTITIES: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: "\"", apos: "'", nbsp: " ", ndash: "–", mdash: "—", hellip: "…", rsquo: "’", lsquo: "‘", rdquo: "”", ldquo: "“" }
const decodeHtml = (text: string) => text.replace(/&(#x[0-9a-f]+|#\d+|\w+);/gi, (match, name: string) => name[0] === "#"
  ? String.fromCodePoint(name[1] === "x" || name[1] === "X" ? Number.parseInt(name.slice(2), 16) : Number.parseInt(name.slice(1), 10))
  : ENTITIES[name.toLowerCase()] ?? match)

/** HTML → Markdown-ish text with headings, without navigation, scripts and styles. */
export function htmlToText(html: string): string {
  let body = html.replace(/<!--[\s\S]*?-->/g, "").replace(/<(script|style|noscript|svg|nav|header|footer|form|aside|iframe)\b[\s\S]*?<\/\1>/gi, "")
  const main = /<(main|article)\b[\s\S]*?<\/\1>/i.exec(body)
  if (main && main[0].length > 2000) body = main[0]
  body = body
    // Headings lose permalink markers ("¶", "#") that documentation sites append.
    .replace(/<h([1-6])\b[^>]*>([\s\S]*?)<\/h\1>/gi, (_, level: string, inner: string) => `\n\n${"#".repeat(Number(level))} ${inner.replace(/<[^>]+>/g, "").replace(/\s*(?:¶|&para;|&#182;|#)\s*$/, "").trim()}\n\n`)
    .replace(/<pre\b[^>]*>([\s\S]*?)<\/pre>/gi, (_, inner: string) => `\n\n\`\`\`\n${inner.replace(/<[^>]+>/g, "")}\n\`\`\`\n\n`)
    .replace(/<li\b[^>]*>/gi, "\n- ").replace(/<br\s*\/?>/gi, "\n").replace(/<\/(p|div|tr|table|ul|ol|blockquote|section)>/gi, "\n\n")
    .replace(/<t[dh]\b[^>]*>/gi, " | ").replace(/<[^>]+>/g, "")
  return decodeHtml(body).replace(/[ \t]+/g, " ").replace(/\n[ \t]+/g, "\n").replace(/\n{3,}/g, "\n\n").trim()
}

/** Markdown/plain text → units following its headings. */
export function markdownUnits(text: string): Omit<Unit, "id">[] {
  const units: Omit<Unit, "id">[] = []
  const path: string[] = []
  let buffer = ""
  const flush = () => { for (const part of chunk(buffer)) units.push({ heading: [...path].filter(Boolean), text: part }); buffer = "" }
  let fence = false
  for (const line of text.split(/\r?\n/)) {
    if (/^```/.test(line)) fence = !fence
    const heading = !fence && /^(#{1,4})\s+(.+?)\s*#*$/.exec(line)
    if (heading) {
      flush()
      const level = heading[1]!.length
      path.length = level - 1
      path[level - 1] = heading[2]!
      continue
    }
    buffer += `${line}\n`
  }
  flush()
  return units.filter(unit => unit.text.length > 40)
}

/** gnuplot's docs/gnuplot.doc: "<level> Title" lines start topics, "?" lines are keywords, "^" lines are HTML only. */
export function gnuplotDocUnits(doc: string): Omit<Unit, "id">[] {
  const units: Omit<Unit, "id">[] = []
  const path: string[] = []
  let keywords: string[] = []
  let buffer = ""
  const flush = () => {
    const text = buffer.replace(/\n{3,}/g, "\n\n").trim()
    if (text.length > 40) for (const part of chunk(text)) units.push({ heading: ["gnuplot manual", ...path.filter(Boolean)], text: keywords.length ? `help keywords: ${keywords.join(", ")}\n\n${part}` : part })
    buffer = ""; keywords = []
  }
  for (const line of doc.split(/\r?\n/)) {
    if (/^C/.test(line) || /^\^/.test(line) || /^[=@<%]/.test(line)) continue
    const topic = /^(\d) (.+)$/.exec(line)
    if (topic) { flush(); const level = Number(topic[1]); path.length = level - 1; path[level - 1] = topic[2]!.trim(); continue }
    if (line.startsWith("?")) { if (line.length > 1) keywords.push(line.slice(1)); continue }
    buffer += `${line.replace(/^ /, "")}\n`
  }
  flush()
  return units
}

/** A gnuplot demo script: its leading comments say what it shows. */
export function demoUnit(name: string, script: string): Omit<Unit, "id"> {
  return { heading: ["gnuplot demo", name], text: `gnuplot demo script ${name}\n\n${script.slice(0, UNIT_CHARS * 2)}` }
}

// ------------------------------------------------------------------ source code (Odin, C, C++ headers)

export const CODE_FILES = new Set([".odin", ".jai", ".c", ".h", ".cc", ".cpp", ".hpp", ".inl", ".cu", ".cuh", ".mm", ".rs", ".zig", ".py", ".pyi", ".pyx", ".pxd", ".pxi", ".td", ".jl", ".js", ".ts", ".json5", ".fbs", ".proto", ".cmake", ".repl", ".resc", ".robot", ".yaml"])
/** Python and Cython sources: split by their own rules (indentation, decorators, docstrings). */
export const PYTHON_FILES = new Set([".py", ".pyi", ".pyx", ".pxd", ".pxi"])
const CODE_UNIT_CHARS = 2500

interface Declaration { readonly line: number; readonly name: string }

/**
 * Groups declarations into units of about `size` characters. Each declaration owns the comment lines just above it;
 * `inner` adds the names of members (struct fields, foreign procedures) to the unit's label.
 */
function groupDeclarations(relpath: string, source: string, lines: readonly string[], starts: readonly Declaration[], ownsAbove: (line: number) => boolean, size: number, inner: (part: string) => string[]): Omit<Unit, "id">[] {
  const begin = (line: number) => { let j = line; while (j > 0 && ownsAbove(j - 1)) j--; return j }
  const decls = starts.map((start, k) => ({ name: start.name, line: start.line, from: begin(start.line), to: k + 1 < starts.length ? begin(starts[k + 1]!.line) : lines.length }))
  if (!decls.length) return chunk(source, size).map(text => ({ heading: [relpath], text: `${relpath}\n\n${text}` }))
  if (decls[0]!.from > 0) decls.unshift({ name: "(file header)", line: 0, from: 0, to: decls[0]!.from })
  const units: Omit<Unit, "id">[] = []
  let group: typeof decls = []
  let length = 0
  const flush = () => {
    if (!group.length) return
    const first = group[0]!, last = group.at(-1)!
    const body = lines.slice(first.from, last.to).join("\n").replace(/\n{3,}/g, "\n\n").trim()
    const names = group.map(d => d.name)
    const label = names.length <= 4 ? names.join(", ") : `${names.slice(0, 3).join(", ")} … ${names.at(-1)}`
    for (const [index, part] of chunk(body, size).entries()) {
      // Members already named as "Class.member" are not repeated.
      const members = [...new Set(inner(part))].filter(name => !names.includes(name) && !names.some(other => other.endsWith(`.${name}`)))
      const shown = members.length ? `${label}: ${members.slice(0, 3).join(", ")}${members.length > 3 ? " …" : ""}` : label
      units.push({ heading: [relpath, `${shown} (line ${first.line + 1})${index ? ` part ${index + 1}` : ""}`], text: `${relpath}:${first.line + 1} — ${[...names, ...members].join(", ")}\n\n${part}` })
    }
    group = []; length = 0
  }
  for (const decl of decls) {
    const span = lines.slice(decl.from, decl.to).join("\n").length
    if (length && length + span > size) flush()
    group.push(decl); length += span
    if (length > size) flush()
  }
  flush()
  return units
}

/** Wording that marks a comment block as a license or copyright notice (not just any comment mentioning a license). */
const LICENSE_TEXT = /\bcopyright\b|\(c\)\s*(?:19|20)\d\d|\blicensed\s+(?:under|to)\b|\bSPDX-License-Identifier\b|permission is hereby granted|all rights reserved|\b(?:apache|mit|bsd|gnu|mozilla)\b[^\n]{0,40}\blicen[cs]e\b|\blicen[cs]e,?\s+version\s+\d/i

/**
 * Boilerplate that would fill the sections of large code bases with the same text: a leading license comment becomes
 * one line, and a long run of `#include` lines (XLA's files start with hundreds) keeps its first lines and a count.
 * Removed lines are blanked, not deleted, so line numbers stay right. Not a format change (see READ_CHANGES): sources
 * already indexed keep their sections until they are read again.
 */
export function trimBoilerplate(lines: readonly string[], style: "c" | "python", keepIncludes = 12): string[] {
  const out = [...lines]
  const marker = style === "c" ? "//" : "#"
  let start = 0
  while (start < out.length && (!out[start]!.trim() || /^#!/.test(out[start]!))) start++
  let end = -1
  if (style === "c" && /^\s*\/\*/.test(out[start] ?? "")) {
    let j = start
    while (j < out.length && !out[j]!.includes("*/")) j++
    if (j < out.length && !out[j]!.slice(out[j]!.indexOf("*/") + 2).trim()) end = j
  } else if ((style === "c" ? /^\s*\/\// : /^\s*#/).test(out[start] ?? "")) {
    end = start
    while (end + 1 < out.length && (style === "c" ? /^\s*\/\// : /^\s*#(?!!)/).test(out[end + 1]!)) end++
  }
  if (end >= start + 3 && LICENSE_TEXT.test(out.slice(start, end + 1).join("\n"))) {
    out[start] = `${marker} (license header, lines ${start + 1}–${end + 1})`
    for (let k = start + 1; k <= end; k++) out[k] = ""
  }
  if (style !== "c") return out
  let kept = 0, dropped = 0, first = -1, last = -1, region = false
  const close = () => {
    if (dropped) out[first] = `// … ${dropped} more #include lines (lines ${first + 1}–${last + 1})`
    kept = dropped = 0; first = last = -1; region = false
  }
  for (let k = 0; k < out.length; k++) {
    const line = out[k]!
    if (/^\s*#\s*(?:include|import)\b/.test(line)) {
      region = true
      if (kept < keepIncludes) { kept++; continue }
      if (first < 0) first = k
      last = k; dropped++; out[k] = ""
      continue
    }
    if (region && (!line.trim() || /^\s*\/\//.test(line))) { if (first >= 0) out[k] = ""; continue }
    if (region) close()
  }
  if (region) close()
  return out
}

// ------------------------------------------------------------------ opt-in file types (proofs, specs, descriptions)

/**
 * A license comment at the top of a file (`(* … *)`, `/* … *\/`, `{- … -}`, `<!-- … -->`, or a run of `%`, `--` or
 * `#` lines) becomes one line, like trimBoilerplate does for C and Python: a complete comment of the same kind. Lines
 * are blanked, not deleted, so line numbers stay right.
 */
function foldLicense(lines: readonly string[]): string[] {
  const out = [...lines]
  let start = 0
  while (start < out.length && (!out[start]!.trim() || /^<\?xml/.test(out[start]!.trim()))) start++
  const blocks: [RegExp, string, string][] = [[/^\s*\(\*/, "(*", "*)"], [/^\s*\/\*/, "/*", "*/"], [/^\s*\{-/, "{-", "-}"], [/^\s*<!--/, "<!--", "-->"]]
  let end = -1
  let folded = ""
  const block = blocks.find(([open]) => open.test(out[start] ?? ""))
  if (block) {
    let j = start
    while (j < out.length && !out[j]!.includes(block[2], j === start ? out[j]!.indexOf(block[1]) + block[1].length : 0)) j++
    if (j < out.length && !out[j]!.slice(out[j]!.indexOf(block[2]) + block[2].length).trim()) end = j
    folded = `${block[1]} license header, lines ${start + 1}–${end + 1} ${block[2]}`
  } else {
    const line = /^\s*(%|--|#)/.exec(out[start] ?? "")
    if (line) { end = start; while (end + 1 < out.length && out[end + 1]!.trimStart().startsWith(line[1]!)) end++ }
    folded = `${line?.[1] ?? "#"} (license header, lines ${start + 1}–${end + 1})`
  }
  if (end >= start + 2 && LICENSE_TEXT.test(out.slice(start, end + 1).join("\n"))) {
    out[start] = folded
    for (let k = start + 1; k <= end; k++) out[k] = ""
  }
  return out
}

/** Isabelle outer-syntax commands that start a unit when they begin a line at the margin. */
const ISABELLE_COMMANDS = new Set(["chapter", "section", "subsection", "subsubsection", "text", "txt", "lemma", "lemmas", "theorem", "corollary", "proposition", "schematic_goal", "definition", "abbreviation", "fun", "function", "primrec", "datatype", "record", "type_synonym", "typedecl", "consts", "locale", "context", "interpretation", "global_interpretation", "sublocale", "axiomatization", "inductive", "inductive_set", "crunch", "crunches", "crunch_ignore", "requalify_consts", "requalify_facts", "requalify_types", "arch_requalify_consts", "arch_requalify_facts", "arch_requalify_types", "instantiation", "instance", "class", "termination", "method", "ML", "named_theorems", "declare", "notation", "session", "theory"])

/**
 * Isabelle theories (.thy) and session files (ROOT, ROOTS): a unit starts at a top-level command at the margin
 * (`lemma`, `definition`, `crunch`, `section`, …), named by the command and its name (`lemma send_ipc_valid`,
 * `definition get_message_info`, `crunch inv: set_extra_badge`, `section Getting and setting …`). Comments `(* … *)`
 * nest; lines inside a quoted term or a cartouche (`text \<open>…\<close>`, `ML \<open>…\<close>`) never start a unit.
 */
export function isabelleUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  const lines = foldLicense(source.replace(/\r\n?/g, "\n").split("\n"))
  source = lines.join("\n")
  const starts: Declaration[] = []
  const commentOnly: boolean[] = []
  let comment = 0, cartouche = 0, quote = false
  const codeOf = (raw: string): string => {
    let code = ""
    for (let j = 0; j < raw.length; j++) {
      const ch = raw[j]!
      if (quote) {
        if (ch === "\\" && j + 1 < raw.length) { code += raw.slice(j, j + 2); j++; continue }
        if (ch === "\"") quote = false
        code += ch
        continue
      }
      if (cartouche) {
        if (raw.startsWith("\\<open>", j)) { cartouche++; code += "\\<open>"; j += 6; continue }
        if (raw.startsWith("\\<close>", j)) { cartouche--; code += "\\<close>"; j += 7; continue }
        code += ch
        continue
      }
      if (raw.startsWith("(*", j)) { comment++; j++; continue }
      if (comment) { if (raw.startsWith("*)", j)) { comment--; j++ } continue }
      if (ch === "\"") quote = true
      else if (raw.startsWith("\\<open>", j)) { cartouche++; code += "\\<open>"; j += 6; continue }
      code += ch
    }
    return code
  }
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    const free = !comment && !cartouche && !quote
    const code = codeOf(raw)
    if (!code.trim()) { if (raw.trim()) commentOnly[i] = true; continue }
    if (!free || !/^[A-Za-z_]/.test(code)) continue
    const command = /^([A-Za-z_]+)/.exec(code)![1]!
    if (!ISABELLE_COMMANDS.has(command)) continue
    // The name: after the command (and an optional "(in locale)" or attribute list), else on the next line.
    const strip = (part: string) => part.replace(/\(in\s+[^)]*\)|\[[^\]]*\]/g, " ")
    const own = strip(code.slice(command.length))
    const rest = own.trim() ? own : strip(` ${lines[i + 1] ?? ""}`)
    const text = /^\s*(?:\\<open>|")([^"\\]{1,60})/.exec(rest)?.[1]?.trim()
    const name = /^\s*([A-Za-z_][\w'.]*)/.exec(rest)?.[1]
    // crunch: `crunch f, g for prop[wp]: P` (current l4v, `for` often on the next line) or `crunch prop[wp]: f, g`
    const both = `${own} ${strip(lines[i + 1] ?? "")}`
    const modern = command.startsWith("crunch") ? /^\s*([\w'.]+(?:\s*,\s*[\w'.]+)*)\s+for\s+([\w'.]+)/.exec(both) : null
    const classic = command.startsWith("crunch") && !modern ? /^\s*([\w'.]+)\s*:\s*([\w'.]+)/.exec(rest) : null
    const label = ["chapter", "section", "subsection", "subsubsection", "text", "txt"].includes(command) ? text
      : modern ? `${modern[1]} for ${modern[2]}` : classic ? `${classic[1]}: ${classic[2]}` : name ?? text
    starts.push({ line: i, name: label ? `${command} ${label}` : command })
  }
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j], size, () => [])
}

/**
 * Haskell (.hs) and literate Haskell (.lhs, Bird style: code lines start with "> ", everything else is prose): a unit
 * starts at a top-level declaration (a type signature `name :: …`, `data`, `newtype`, `type`, `class`, `instance`), and
 * owns the prose or comment lines just above it. Equations that follow their signature stay with it.
 */
export function haskellUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  const literate = extname(relpath).toLowerCase() === ".lhs"
  const lines = foldLicense(source.replace(/\r\n?/g, "\n").split("\n"))
  source = lines.join("\n")
  const starts: Declaration[] = []
  const prose: boolean[] = []
  let block = 0
  let last: string | undefined
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    const isCode = !literate || /^>( |$)/.test(raw)
    if (!isCode) { if (raw.trim()) prose[i] = true; continue }
    const code = literate ? raw.slice(2) : raw
    const wasBlock = block > 0
    block += (code.match(/\{-/g) ?? []).length - (code.match(/-\}/g) ?? []).length
    if (wasBlock || /^\s*(--|\{-)/.test(code)) { if (code.trim()) prose[i] = true; continue }
    if (!/^[A-Za-z_(]/.test(code) || /^(module|import|where)\b/.test(code)) continue
    const keyword = /^(data|newtype|type\s+family|type|class|instance)\s+(?:\([^)]*\)\s*=>\s*)?([A-Z][\w'.]*(?:\s+[A-Z(][\w'. ()]*)?)/.exec(code)
    const signature = /^\(?([a-z_][\w']*|[!#$%&*+./<=>?@\\^|~-]+)\)?\s*::/.exec(code)
    const equation = /^([a-z_][\w']*)\b/.exec(code)?.[1]
    const name = keyword ? `${keyword[1]} ${keyword[2]!.trim()}` : signature?.[1] ?? (equation !== last ? equation : undefined)
    if (!name) continue
    last = signature?.[1] ?? equation
    if (signature || keyword || name !== last || !starts.length || starts.at(-1)!.name !== name) starts.push({ line: i, name })
  }
  // Collapse an equation that directly follows its own signature into the signature's unit.
  const merged = starts.filter((start, k) => k === 0 || start.name !== starts[k - 1]!.name)
  // Literate Haskell needs a blank line between prose and code: the prose before that blank line belongs to the code.
  return groupDeclarations(relpath, source, lines, merged, j => !!prose[j] || (!lines[j]!.trim() && j > 0 && !!prose[j - 1]), size, () => [])
}

/** XML element names whose `name` (or `id`) attribute names a unit: seL4's interface descriptions, Microkit systems,
 *  repo manifests. */
const XML_NAMED = /^\s*<(interface|method|syscall|struct|api|config|project|remote|protection_domain|memory_region|virtual_machine|channel|domain|session|test|set)\b[^>]*?\b(?:name|id|path)="([^"]+)"/

/** XML (seL4's interface and syscall descriptions, manifests, test lists) and Microkit .system files. */
export function xmlUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  const lines = foldLicense(source.replace(/\r\n?/g, "\n").split("\n"))
  source = lines.join("\n")
  const starts: Declaration[] = []
  const commentOnly: boolean[] = []
  let comment = false
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    const wasComment = comment
    if (raw.includes("<!--")) comment = !raw.slice(raw.lastIndexOf("<!--")).includes("-->")
    else if (comment && raw.includes("-->")) comment = false
    if (wasComment || /^\s*<!--/.test(raw)) { if (raw.trim()) commentOnly[i] = true; continue }
    const m = XML_NAMED.exec(raw)
    if (m) starts.push({ line: i, name: `${m[1]} ${m[2]}` })
  }
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j], size, () => [])
}

/** Line-based files whose units start at a pattern: seL4 bitfield specs, assembly, makefiles. */
function patternUnits(relpath: string, source: string, size: number, start: RegExp, comment: RegExp): Omit<Unit, "id">[] {
  const lines = foldLicense(source.replace(/\r\n?/g, "\n").split("\n"))
  source = lines.join("\n")
  const starts: Declaration[] = []
  const commentOnly: boolean[] = []
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    if (comment.test(raw)) { commentOnly[i] = true; continue }
    const m = start.exec(raw)
    if (m) starts.push({ line: i, name: m.slice(1).filter(Boolean).join(" ") })
  }
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j], size, () => [])
}

/** The units of an opt-in file type (see OPT_IN_FILES), or undefined for other files. */
function optInUnits(relpath: string, source: string, size: number): Omit<Unit, "id">[] | undefined {
  const ext = extname(relpath).toLowerCase()
  const name = basename(relpath)
  if (ext === ".thy" || name === "ROOT" || name === "ROOTS") return isabelleUnits(relpath, source, size)
  if (ext === ".lhs" || ext === ".hs") return haskellUnits(relpath, source, size)
  if (ext === ".xml" || ext === ".system") return xmlUnits(relpath, source, size)
  if (ext === ".bf" || ext === ".pbf") return patternUnits(relpath, source, size, /^(block|tagged_union|base)\s+([A-Za-z_]\w*)?/, /^\s*--/)
  if (ext === ".s") return patternUnits(relpath, source, size, /^(?:BEGIN_FUNC|ENTRY|FUNC)\(\s*(\w+)\s*\)|^([A-Za-z_][\w.$]*):(?!=)/, /^\s*(\/\/|#(?!\s*(define|if|include|else|endif))|\/?\*)/)
  if (ext === ".mk" || name === "Makefile" || name === "GNUmakefile") return patternUnits(relpath, source, size, /^([A-Za-z_$.][\w.%/${}()-]*(?:\s+[\w.%/${}()-]+)*)\s*:(?![:=])|^(define)\s+(\w+)/, /^\s*#/)
  if (OPT_IN_FILES.has(ext) || !ext) return chunk(source, size * 2).map(text => ({ heading: [relpath], text: `${relpath}\n\n${text}` }))
  return undefined
}

/** Top-level declarations of one source file with the comments above them, in groups of about UNIT_CHARS. */
export function codeUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  const ext = extname(relpath).toLowerCase()
  if (ext === ".jai") return jaiUnits(relpath, source, size)
  if (PYTHON_FILES.has(ext)) return pythonUnits(relpath, source, size)
  if (ext === ".td") return tablegenUnits(relpath, source, size)
  if (ext === ".jl") return juliaUnits(relpath, source, size)
  const special = optInUnits(relpath, source, size)
  if (special) return special
  const odin = ext === ".odin"
  const raw = source.replace(/\r\n?/g, "\n").split("\n")
  const lines = odin ? raw : trimBoilerplate(raw, "c")
  source = lines.join("\n")
  // A declaration starts at depth 0 on a line that is not a comment/blank/closing brace; it owns the comment lines just above it.
  const starts: { line: number; name: string }[] = []
  let depth = 0, inBlock = false, transparent = 0
  const nameOf = (line: string): string | undefined => {
    if (odin) {
      const m = /^\s*(?:@\([^)]*\)\s*)*([A-Za-z_][\w]*(?:\s*,\s*[A-Za-z_]\w*)*)\s*:[:=]/.exec(line) ?? /^\s*(foreign\s+import\s+\w+|when\b|foreign\s+\w+)/.exec(line)
      return m?.[1]?.trim()
    }
    if (/^\s*#\s*define\s+(\w+)/.test(line)) return /^\s*#\s*define\s+(\w+)/.exec(line)![1]
    if (/^\s*#/.test(line)) return undefined
    const t = /^\s*(?:typedef\s+)?(?:struct|union|enum|class)\s+(\w+)/.exec(line); if (t) return t[1]
    const f = /([A-Za-z_]\w*)\s*\([^;]*$|([A-Za-z_]\w*)\s*\(.*\)\s*(?:const\s*)?[{;]?\s*$/.exec(line); if (f && !/^\s*(if|for|while|switch|return)\b/.test(line)) return f[1] ?? f[2]
    const v = /([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*(?:=|;)/.exec(line); return v?.[1]
  }
  const commentOnly: boolean[] = []
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    let line = raw
    if (inBlock) { const end = line.indexOf("*/"); if (end < 0) { commentOnly[i] = true; continue } line = line.slice(end + 2); inBlock = false; if (!line.trim()) { commentOnly[i] = true; continue } }
    const code = line.replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`/g, '""').replace(/\/\*.*?\*\//g, "")
    const open = code.indexOf("/*")
    const stripped = (open >= 0 ? code.slice(0, open) : code).replace(/\/\/.*$/, "")
    if (open >= 0) inBlock = true
    if (!stripped.trim() && raw.trim() && (open >= 0 || /^\s*\/\//.test(raw) || /\*\//.test(raw))) commentOnly[i] = true
    if (!stripped.trim() && /^\s*(@\(|#\+)/.test(raw)) commentOnly[i] = true
    if (depth === 0 && stripped.trim() && !/^\s*[})\]]/.test(stripped)) {
      const name = nameOf(stripped)
      if (name) starts.push({ line: i, name })
    }
    // extern "C" { … } and namespace blocks do not nest declarations.
    if (depth === 0 && /^\s*(extern\s*""|namespace\b[^{(;]*)\s*\{\s*$/.test(stripped)) { transparent++; continue }
    for (const ch of stripped) {
      if (ch === "{" || ch === "(") depth++
      else if (ch === "}" || ch === ")") { if (depth > 0) depth--; else if (ch === "}" && transparent > 0) transparent-- }
    }
  }
  // Each declaration's span begins at its leading comment block. Inside foreign/struct/enum blocks the members carry
  // the names people search for (e.g. CreateWindow).
  const member = odin ? /^[ \t]+([A-Za-z_]\w*)\s*::/gm : /^[ \t]{0,4}(?:[A-Z_][\w]*\s+)?(?:const\s+)?(?:struct\s+)?[A-Za-z_]\w*[\s*]+([A-Za-z_]\w*)\s*\([^;{]*\)\s*;/gm
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j] || /^\s*@\(/.test(lines[j]!), size, part => [...part.matchAll(member)].map(m => m[1]!))
}

// ------------------------------------------------------------------ Jai

/** Directives that start a top-level statement worth its own entry (as opposed to modifiers such as #c_call). */
const JAI_TOP_DIRECTIVES = /^\s*(#(?:import|load|run|insert|if|assert|scope_file|scope_export|scope_module|module_parameters|add_context|placeholder|program_export|library|system_library|foreign_library|foreign_system_library|poke_name|note))\b(?:,\w+)*\s*(?:"([^"]*)"|\(?\s*([A-Za-z_]\w*))?/

/** The name a top-level Jai line declares, if any: `name :: …`, `name: T`, `name := …`, `operator + :: …`, directives. */
export function jaiDeclarationName(line: string): string | undefined {
  const operator = /^\s*(operator\s*(?:\[\]=?|\*=|\/=|\+=|-=|%=|==|!=|<=|>=|<<|>>|[-+*\/%<>!&|^~=]+))\s*::/.exec(line)
  if (operator) return operator[1]!.replace(/\s+/g, " ")
  const declared = /^\s*(?:using\s+)?([A-Za-z_][\w]*(?:\s*,\s*[A-Za-z_]\w*)*)\s*:(?!=\s*=)/.exec(line)
  if (declared && !/^\s*(if|else|for|while|case|return|defer|using|push_context|break|continue|remove)\b/.test(line)) return declared[1]!.replace(/\s+/g, "")
  const directive = JAI_TOP_DIRECTIVES.exec(line)
  if (directive) return [directive[1], directive[2] ? `"${directive[2]}"` : directive[3]].filter(Boolean).join(" ")
  return undefined
}

/**
 * Jai source → top-level declarations with their comments. A small scanner knows Jai's lexical rules: nested block
 * comments, `//` comments, string literals, and `#string IDENT` here-strings that end at the first line starting
 * (after spaces) with IDENT. Backticks are not quotes in Jai (they mark macro backticks). Top-level `#if`/`else`
 * blocks are transparent (their contents are declarations of the file).
 */
export function jaiUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n")
  const starts: Declaration[] = []
  const commentOnly: boolean[] = []
  let depth = 0, comment = 0
  let here: string | undefined
  const transparent: number[] = []
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    // Where this line's code starts: after a here-string's terminator, the rest of its line is code (`END, a, b);`).
    let j = 0
    const closesHere = here !== undefined
    if (here !== undefined) {
      const trimmed = raw.trimStart()
      if (!trimmed.startsWith(here) || /[\w]/.test(trimmed[here.length] ?? "")) continue
      j = raw.length - trimmed.length + here.length
      here = undefined
    }
    // The code on this line with comments removed and string contents blanked (strings become ""); `named` keeps
    // the string contents so that `#import "Basic"` stays recognisable.
    let code = "", named = ""
    while (j < raw.length) {
      if (comment > 0) {
        if (raw.startsWith("/*", j)) { comment++; j += 2 } else if (raw.startsWith("*/", j)) { comment--; j += 2 } else j++
        continue
      }
      if (raw.startsWith("//", j)) break
      if (raw.startsWith("/*", j)) { comment++; j += 2; continue }
      const ch = raw[j]!
      if (ch === "\"") {
        const from = j
        j++
        while (j < raw.length && raw[j] !== "\"") j += raw[j] === "\\" ? 2 : 1
        j++; code += "\"\""; named += raw.slice(from, j)
        continue
      }
      const string = /^#string(?:,\w+)*\s+([A-Za-z_]\w*)/.exec(raw.slice(j))
      if (string) { here = string[1]!; code += "#string"; named += "#string"; break }
      code += ch; named += ch; j++
    }
    const stripped = code.trim()
    if (!stripped) { if (raw.trim() && !closesHere) commentOnly[i] = true; continue }
    if (depth === 0 && !closesHere && !/^[})\]]/.test(stripped)) {
      const name = jaiDeclarationName(named)
      if (name) starts.push({ line: i, name })
    }
    // `#if X {` and `} else {` at the top level: their contents are top-level declarations.
    const opensTransparent = depth === 0 && /^(#if\b.*|\}?\s*else\b.*)\{\s*$/.test(stripped) && !/\}\s*$/.test(stripped.replace(/^\}/, ""))
    for (const ch of code) {
      if (ch === "{" || ch === "(" || ch === "[") depth++
      else if (ch === "}" || ch === ")" || ch === "]") {
        if (depth > 0) depth--
        else if (ch === "}" && transparent.length) transparent.pop()
      }
    }
    if (opensTransparent && depth === 1) { depth = 0; transparent.push(i) }
  }
  // Struct and enum members, and procedures inside foreign blocks, are searchable by name.
  const member = /^[ \t]+([A-Za-z_]\w*)\s*(?::|;\s*$)/gm
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j] || /^\s*@\w/.test(lines[j]!), size, part => [...part.matchAll(member)].map(m => m[1]!).filter(name => !/^(if|else|for|while|case|return|defer|using|it|it_index)$/.test(name)))
}

// ------------------------------------------------------------------ Python and Cython

/** Columns of leading whitespace (a tab advances to the next multiple of 8, as in Python). */
function indentOf(line: string): number {
  let n = 0
  for (const ch of line) {
    if (ch === " ") n++
    else if (ch === "\t") n += 8 - (n % 8)
    else break
  }
  return n
}

/** What one logical Python (or Cython) line declares: a function, a class, the main block, or module-level names. */
export function pythonDeclaration(line: string): { readonly name: string; readonly kind: "def" | "class" | "value" | "main" } | undefined {
  const s = line.trim().replace(/\s+#.*$/, "")
  let m: RegExpExecArray | null
  if ((m = /^(?:async\s+)?def\s+([A-Za-z_]\w*)/.exec(s))) return { name: m[1]!, kind: "def" }
  if ((m = /^class\s+([A-Za-z_]\w*)/.exec(s))) return { name: m[1]!, kind: "class" }
  if (/^if\s+__name__\s*==/.test(s)) return { name: "__main__", kind: "main" }
  // Cython: cdef classes, extern blocks, structs, typedefs, functions and variables.
  if ((m = /^cdef\s+(?:(?:public|api|readonly|final)\s+)*class\s+([A-Za-z_]\w*)/.exec(s))) return { name: m[1]!, kind: "class" }
  if ((m = /^cdef\s+extern\s+from\s+([^\s:]+)/.exec(s))) return { name: `extern from ${m[1]}`, kind: "value" }
  if ((m = /^c?(?:type)?def\s+(?:packed\s+)?(?:struct|union|enum|cppclass|fused)\s+([A-Za-z_]\w*)/.exec(s))) return { name: m[1]!, kind: "value" }
  if ((m = /^ctypedef\s+.*\(\s*\*\s*([A-Za-z_]\w*)\s*\)/.exec(s))) return { name: m[1]!, kind: "value" }
  if ((m = /^ctypedef\s+.*?([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*:?$/.exec(s))) return { name: m[1]!, kind: "value" }
  if (/^c?p?def\s/.test(s)) {
    if ((m = /^c?p?def\s+(?:[^(=]*?\s)?\**([A-Za-z_]\w*)\s*\(/.exec(s))) return { name: m[1]!, kind: "def" }
    if ((m = /^c?p?def\s+(?:[^=]*?\s)?\**([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*(?:=|$)/.exec(s))) return { name: m[1]!, kind: "value" }
    return undefined
  }
  if ((m = /^type\s+([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*=/.exec(s))) return { name: m[1]!, kind: "value" }
  if ((m = /^([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*(?::\s*[^=]+)?=(?!=)/.exec(s))) return { name: m[1]!.split(/\s*,\s*/).join(", "), kind: "value" }
  return undefined
}

/** Where a string that starts before `from` ends (just after `delim`), or -1 when it continues past this line. */
function closeOf(line: string, from: number, delim: string): number {
  for (let k = from; k < line.length; k++) {
    if (line[k] === "\\") { k++; continue }
    if (line.startsWith(delim, k)) return k + delim.length
  }
  return -1
}

const GALLERY_DOC = /^(?:[ \t]*#[^\n]*\n|[ \t]*\n)*[ \t]*[rRuU]?("""|''')([\s\S]*?)\1/
const RST_TITLE = /(?:^|\n)\S[^\n]*\n([=\-~^"*+#`':.])\1{2,}[ \t]*(?:\n|$)/

/** A sphinx-gallery script (tutorials under docs/): a docstring with a reStructuredText title, then cells of comments and code. */
export function isGalleryScript(source: string): boolean {
  if ((source.match(/^#{20,}[ \t]*\r?\n#( |\r?$)/gm) ?? []).length + (source.match(/^# %%/gm) ?? []).length < 2) return false
  const doc = GALLERY_DOC.exec(source.replace(/\r\n?/g, "\n"))
  return !!doc && RST_TITLE.test(doc[2]!)
}

/** A sphinx-gallery script → its reStructuredText and code, split at its section titles. */
function galleryUnits(relpath: string, source: string): Omit<Unit, "id">[] {
  const text = source.replace(/\r\n?/g, "\n")
  const doc = GALLERY_DOC.exec(text)!
  const parts: string[] = [doc[2]!.trim()]
  for (const cell of text.slice(doc.index + doc[0].length).split(/^(?:#{20,}[ \t]*|# %%.*)$/m)) {
    const lines = cell.replace(/^\n+/, "").split("\n")
    let k = 0
    const prose: string[] = []
    while (k < lines.length && /^#( |$)/.test(lines[k]!)) prose.push(lines[k++]!.replace(/^# ?/, ""))
    const code = lines.slice(k).join("\n").trim()
    if (prose.length) parts.push(prose.join("\n"))
    if (code) parts.push(`\`\`\`python\n${code}\n\`\`\``)
  }
  return rstUnits(parts.join("\n\n")).map(unit => ({ ...unit, heading: [relpath, ...unit.heading] }))
}

/**
 * Python (and Cython) source → declarations with the comments above them. A small scanner follows strings
 * (triple-quoted ones across lines), comments, brackets and backslash continuations, so only real statements count.
 * Module-level functions, classes and assignments are listed; methods are listed as `Class.method` (one level deep);
 * the bodies of `if`/`try`/`with` blocks at those levels count as the level itself (e.g. `if TYPE_CHECKING:`).
 * Decorators belong to what they decorate. sphinx-gallery tutorials are split like documents instead.
 */
export function pythonUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  if (isGalleryScript(source)) return galleryUnits(relpath, source)
  const lines = trimBoilerplate(source.replace(/\r\n?/g, "\n").split("\n"), "python")
  source = lines.join("\n")
  const starts: Declaration[] = []
  const commentOnly: boolean[] = []
  /** Indentation levels whose statements are listed: the module, class bodies, transparent blocks. */
  const levels: { indent: number; owner?: string }[] = [{ indent: 0 }]
  let depth = 0, continued = false
  let quote: string | undefined
  /** A class or transparent block whose body level is set by its first statement. */
  let pending: { indent: number; owner?: string } | undefined
  let decorator: number | undefined
  /** Functions defined inside other code (real statements, not examples in docstrings). */
  const nested = new Set<string>()
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    // A def or class at the margin while brackets look open: the scanner lost track (an unusual string); start over.
    if (quote === undefined && (depth > 0 || continued) && /^(?:async\s+def|def|class)\s+[A-Za-z_]/.test(raw)) { depth = 0; continued = false }
    const logical = quote === undefined && depth === 0 && !continued
    let j = 0, code = ""
    if (quote !== undefined) {
      const end = closeOf(raw, 0, quote)
      if (end < 0) continue
      j = end; quote = undefined
    }
    while (j < raw.length) {
      const ch = raw[j]!
      if (ch === "#") break
      if (ch === "\"" || ch === "'") {
        const triple = raw.startsWith(ch.repeat(3), j) ? ch.repeat(3) : undefined
        const end = closeOf(raw, j + (triple ? 3 : 1), triple ?? ch)
        code += "\"\""
        if (end < 0) { if (triple) quote = triple; j = raw.length; break }
        j = end
        continue
      }
      code += ch; j++
    }
    for (const ch of code) {
      if (ch === "(" || ch === "[" || ch === "{") depth++
      else if (ch === ")" || ch === "]" || ch === "}") depth = Math.max(0, depth - 1)
    }
    continued = quote === undefined && /\\$/.test(code.trimEnd())
    if (!logical) continue
    const trimmed = raw.trim()
    if (!trimmed) continue
    if (trimmed.startsWith("#")) { commentOnly[i] = true; continue }
    const indent = indentOf(raw)
    if (pending) { if (indent > pending.indent) levels.push({ indent, ...(pending.owner && { owner: pending.owner }) }); pending = undefined }
    while (levels.length > 1 && levels.at(-1)!.indent > indent) levels.pop()
    const level = levels.at(-1)!
    if (indent !== level.indent) {
      decorator = undefined
      const inner = /^(?:async\s+)?c?p?def\s+(?:[^(=]*?\s)?\**([A-Za-z_]\w*)\s*\(/.exec(trimmed)
      if (inner) nested.add(inner[1]!)
      continue
    }
    if (trimmed.startsWith("@")) { decorator ??= i; continue }
    const at = decorator ?? i
    decorator = undefined
    const found = pythonDeclaration(trimmed)
    if (!found) {
      if (/^(?:if|elif|else|try|except|finally|with|async\s+with)\b/.test(trimmed)) pending = { indent, ...(level.owner && { owner: level.owner }) }
      continue
    }
    if (level.owner) {
      if (found.kind === "def" || found.kind === "class") starts.push({ line: at, name: `${level.owner}.${found.name}` })
      continue
    }
    starts.push({ line: at, name: found.name })
    if (found.kind === "class") pending = { indent, owner: found.name }
  }
  // Nested functions are searchable by name.
  const member = /^[ \t]+(?:async\s+)?(?:c?p?def)\s+(?:[^(=\n]*?\s)?\**([A-Za-z_]\w*)\s*\(/gm
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j], size, part => [...part.matchAll(member)].map(m => m[1]!).filter(name => nested.has(name)))
}

// ------------------------------------------------------------------ Julia

/** Keywords that open a block closed by `end`; counted only outside brackets, where `end` and `begin` are indices. */
const JULIA_OPENERS = new Set(["function", "macro", "struct", "module", "baremodule", "begin", "let", "if", "for", "while", "try", "do", "quote"])
const JULIA_NAME = String.raw`[\p{L}_][\p{L}\p{N}_!]*`

/**
 * The name a top-level Julia statement defines, if any. `code`: the statement with strings emptied (`""`) and
 * comments removed, joined across lines while brackets were open; `title`: its first string (for `@testset "…"`).
 * Functions and macros, structs and abstract/primitive types, modules, constants, one-line methods (`f(x) = …`,
 * `Base.show(io, x) = …`, `Base.:*(a, b) = …`) and macro calls that open a block (`@testset "…" begin`).
 */
export function juliaDeclaration(code: string, title = ""): string | undefined {
  let rest = code.trim()
  const macros: string[] = []
  for (let m; (m = new RegExp(String.raw`^((?:${JULIA_NAME}\.)*@${JULIA_NAME})(?:\s+|(?=""))`, "u").exec(rest)); rest = rest.slice(m[0].length)) macros.push(m[1]!)
  if (macros.length) rest = rest.replace(new RegExp(String.raw`^(?:${JULIA_NAME})?""\s*`, "u"), "")
  let m = /^function\s+(\([^()]*\)|[^\s({]+)/u.exec(rest)
  if (m) return m[1]
  if ((m = /^macro\s+([^\s(]+)/u.exec(rest))) return `@${m[1]}`
  if ((m = new RegExp(String.raw`^(?:mutable\s+)?struct\s+(${JULIA_NAME})`, "u").exec(rest))) return m[1]
  if ((m = new RegExp(String.raw`^(?:abstract|primitive)\s+type\s+(${JULIA_NAME})`, "u").exec(rest))) return m[1]
  if ((m = new RegExp(String.raw`^(?:bare)?module\s+(${JULIA_NAME})`, "u").exec(rest))) return `module ${m[1]}`
  if ((m = new RegExp(String.raw`^(?:global\s+)?const\s+(?:global\s+)?(${JULIA_NAME})`, "u").exec(rest))) return m[1]
  // f(x) = …, f(x)::T where {T} = …, Base.:+(a, b) = …, (obj::Callable)(x) = …: the call's ")" followed by "=".
  m = new RegExp(String.raw`^((?:${JULIA_NAME}\.)*(?::?${JULIA_NAME}|:?[-+*/\\^%&|<>=!~÷⋅×⊗⊕∘≈≤≥≠]+|\([^()]*\)))\s*(?:\{[^{}]*\})?\(`, "u").exec(rest)
  if (m && !JULIA_OPENERS.has(m[1]!) && !["return", "elseif", "else", "end", "using", "import", "export", "include"].includes(m[1]!)) {
    let depth = 0, k = m[0].length - 1
    for (; k < rest.length; k++) {
      if ("([{".includes(rest[k]!)) depth++
      else if (")]}".includes(rest[k]!) && --depth === 0) break
    }
    if (k < rest.length && /^\s*(?:::\s*[^=]+?)?\s*(?:where\b[^=]*?)?\s*=(?![=>])/u.test(rest.slice(k + 1))) return m[1]
  }
  if (macros.length && (/^(?:begin|let|for|while|quote)\b/.test(rest) || /\bdo\b/.test(rest))) return `${macros.join(" ")}${title ? ` "${title}"` : ""}`
  return undefined
}

/** What the Julia scanner carries from line to line: block and bracket depth, open strings and interpolations, comments. */
interface JuliaScan {
  depth: number
  brackets: number
  comment: number
  readonly stack: ({ readonly delim: string; readonly interp: boolean } | { parens: number })[]
  previous: string
}

/**
 * One line of Julia: updates the scan state and returns the line's code with strings emptied and comments removed.
 * `'` after a name, a closing bracket or another `'` is the adjoint/prime operator (`A'`, `i''`), else a character.
 */
function juliaLine(raw: string, scan: JuliaScan, modules: number[]): { code: string; title?: string } {
  /** `title`: the text of the line's first string (only while that string is open: `collecting`). */
  let code = "", title: string | undefined, collecting = false, j = 0
  while (j < raw.length) {
    if (scan.comment > 0) {
      if (raw.startsWith("=#", j)) { scan.comment--; j += 2 }
      else if (raw.startsWith("#=", j)) { scan.comment++; j += 2 }
      else j++
      continue
    }
    const inner = scan.stack.at(-1)
    if (inner && "delim" in inner) {
      if (raw[j] === "\\") { j += 2; continue }
      if (raw.startsWith(inner.delim, j)) { scan.stack.pop(); if (!scan.stack.length) collecting = false; j += inner.delim.length; continue }
      if (inner.interp && raw.startsWith("$(", j)) { scan.stack.push({ parens: 1 }); j += 2; continue }
      if (collecting && title !== undefined && scan.stack.length === 1 && title.length < 60) title += raw[j]!
      j++
      continue
    }
    const top = !inner
    const ch = raw[j]!
    if (ch === "#") { if (raw.startsWith("#=", j)) { scan.comment++; j += 2; continue } break }
    if (ch === "\"" || ch === "`") {
      const triple = raw.startsWith(ch.repeat(3), j)
      const prefixed = j > 0 && /[\p{L}\p{N}_]/u.test(raw[j - 1]!)
      scan.stack.push({ delim: triple ? ch.repeat(3) : ch, interp: !prefixed })
      if (top) { code += "\"\""; if (title === undefined) { title = ""; collecting = true } }
      j += triple ? 3 : 1
      continue
    }
    if (ch === "'") {
      const literal = /[\p{L}\p{N}_)\]}'.!]/u.test(j > 0 ? raw[j - 1]! : "") ? undefined : /^'(?:\\.[^']{0,8}|[^\\'])'/u.exec(raw.slice(j))
      if (literal) { if (top) code += "''"; j += literal[0].length }
      else { if (top) code += "'"; j++ }
      continue
    }
    if (inner && "parens" in inner) {
      if (ch === "(") inner.parens++
      else if (ch === ")" && --inner.parens === 0) scan.stack.pop()
      j++
      continue
    }
    if ("([{".includes(ch)) { scan.brackets++; code += ch; j++; continue }
    if (")]}".includes(ch)) { scan.brackets = Math.max(0, scan.brackets - 1); code += ch; j++; continue }
    const word = /^[\p{L}_][\p{L}\p{N}_]*/u.exec(raw.slice(j))?.[0]
    if (word) {
      const before = j > 0 ? raw[j - 1]! : ""
      const symbol = before === "." || before === "@" || (before === ":" && raw[j - 2] !== ":")
      if (!symbol && scan.brackets === 0) {
        if (JULIA_OPENERS.has(word) || (word === "type" && (scan.previous === "abstract" || scan.previous === "primitive"))) scan.depth++
        else if (word === "end") {
          scan.depth = Math.max(0, scan.depth - 1)
          while (modules.length && scan.depth < modules.at(-1)!) modules.pop()
        }
      }
      scan.previous = word
      code += word
      j += word.length
      continue
    }
    code += ch
    j++
  }
  return title === undefined ? { code } : { code, title }
}

/**
 * Julia → top-level definitions with the docstrings and comments above them, in groups of about `size` characters.
 * Module bodies count as top level; definitions inside functions, `begin`/`let` blocks or `@testset`s do not.
 */
export function juliaUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  const lines = trimBoilerplate(source.replace(/\r\n?/g, "\n").split("\n"), "python")
  source = lines.join("\n")
  const starts: Declaration[] = []
  const commentOnly: boolean[] = []
  const scan: JuliaScan = { depth: 0, brackets: 0, comment: 0, stack: [], previous: "" }
  /** Block depths at which a module body starts: statements there are top level too. */
  const modules: number[] = []
  /** A statement that began at top level: its first line, code so far and first string. */
  let pending: { line: number; code: string; title?: string } | undefined
  /** The first line of a docstring waiting for the definition it documents. */
  let doc: number | undefined
  /** Functions defined inside other code (from code, not from docstrings), searchable as members. */
  const nested = new Set<string>()
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    // A definition keyword at the margin while only brackets look open: the scanner lost track; start over there.
    if (!scan.stack.length && !scan.comment && scan.brackets > 0 && /^(?:function|macro|(?:mutable\s+)?struct|module|abstract\s+type|const)\s/.test(raw)) {
      scan.brackets = 0
      scan.depth = modules.at(-1) ?? 0
      pending = undefined
    }
    const base = modules.at(-1) ?? 0
    const atTop = !pending && !scan.stack.length && !scan.comment && !scan.brackets && scan.depth === base
    const startsInComment = scan.comment > 0
    const { code, title } = juliaLine(raw, scan, modules)
    if (!atTop && !pending) { const inner = /^\s*function\s+([^\s({]+)/u.exec(code); if (inner) nested.add(inner[1]!) }
    if (atTop) {
      if (!code.trim()) { if (raw.trim() && (startsInComment || /^\s*#/.test(raw))) commentOnly[i] = true; continue }
      pending = { line: i, code: "", ...(title !== undefined && { title }) }
    }
    if (!pending) continue
    pending.code += ` ${code}`
    if (pending.title === undefined && title !== undefined) pending.title = title
    if ((scan.stack.length || scan.brackets || scan.comment) && i - pending.line < 40) continue
    const statement = pending.code.trim()
    const first = pending.line
    const firstString = pending.title
    pending = undefined
    // A docstring alone (`"""…"""`, `@doc raw"""…"""`) documents the next definition, which then starts at it.
    const afterDoc = statement.replace(new RegExp(String.raw`^(?:@doc\s+)?(?:${JULIA_NAME})?""\s*`, "u"), "")
    if (afterDoc !== statement && !afterDoc) { doc ??= first; continue }
    // A bare name documented by the docstring before it, or by one in the same statement (`@doc "…" name`).
    const documented = (doc !== undefined || afterDoc !== statement) && new RegExp(String.raw`^(?:${JULIA_NAME}\.)*${JULIA_NAME}$`, "u").test(afterDoc)
    const name = juliaDeclaration(afterDoc !== statement ? afterDoc : statement, firstString?.trim()) ?? (documented ? afterDoc : undefined)
    if (name) {
      starts.push({ line: afterDoc !== statement ? first : doc ?? first, name })
      if (name.startsWith("module ") && scan.depth > (modules.at(-1) ?? 0)) modules.push(scan.depth)
    }
    doc = undefined
  }
  // Functions defined inside other code (inner helpers, methods made in `let` blocks) are searchable by name.
  const member = /^[ \t]+function\s+([^\s({]+)/gmu
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j], size, part => [...part.matchAll(member)].map(m => m[1]!).filter(name => nested.has(name)))
}

// ------------------------------------------------------------------ reStructuredText

/**
 * reStructuredText → units following its section titles: a title line under a line of one repeated punctuation
 * character (optionally also above it). As in docutils, a style's level is the order in which it first appears.
 * Code fences (in converted tutorial scripts) are left alone.
 */
export function rstUnits(text: string): Omit<Unit, "id">[] {
  const lines = text.replace(/\r\n?/g, "\n").split("\n")
  const adornment = (line: string | undefined) => line !== undefined && /^([!-/:-@[-`{-~])\1{2,}[ \t]*$/.test(line) ? line[0]! : undefined
  const styles: string[] = []
  const units: Omit<Unit, "id">[] = []
  const path: string[] = []
  let buffer = "", fence = false
  const flush = () => { for (const part of chunk(buffer)) units.push({ heading: [...path].filter(Boolean), text: part }); buffer = "" }
  const title = (style: string, name: string) => {
    flush()
    let level = styles.indexOf(style)
    if (level < 0) { styles.push(style); level = styles.length - 1 }
    path.length = level
    path[level] = name
  }
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]!
    if (/^```/.test(line)) fence = !fence
    // Comments (`.. text` that is no directive, target, substitution or footnote), e.g. license headers, are dropped
    // together with their indented continuation lines.
    const remark = !fence && /^\.\.(?:[ \t]+(.*))?$/.exec(line)
    if (remark && !/^(?:[\w:+.-]+::|_|\||\[)/.test(remark[1] ?? "")) {
      while (i + 1 < lines.length && (/^[ \t]+\S/.test(lines[i + 1]!) || (!lines[i + 1]!.trim() && /^[ \t]+\S/.test(lines.slice(i + 2).find(next => next.trim()) ?? "")))) i++
      continue
    }
    if (!fence) {
      const next = lines[i + 1]
      const over = adornment(line)
      if (over && next?.trim() && !adornment(next) && adornment(lines[i + 2]) === over) { title(`o${over}`, next.trim()); i += 2; continue }
      const under = adornment(next)
      if (under && line.trim() && !/^\s/.test(line) && !adornment(line) && (i === 0 || !lines[i - 1]!.trim()) && next!.trim().length >= Math.min(line.trim().length, 3)) { title(`u${under}`, line.trim()); i += 1; continue }
    }
    buffer += `${line}\n`
  }
  flush()
  return units.filter(unit => unit.text.length > 40)
}

// ------------------------------------------------------------------ TableGen

/**
 * TableGen (.td: LLVM and MLIR records, MLIR's operation and pass definitions) → top-level records with the comments
 * above them. Code blocks `[{ … }]`, strings and comments are skipped; `let … in {`, `foreach … in {` and
 * `if … then {` blocks are transparent. A record's label carries the first string argument of its parent class,
 * which is an operation's mnemonic or a pass's flag: `StableHLO_AbsOp "abs"`, `RefineShapesPass "stablehlo-refine-shapes"`.
 */
export function tablegenUnits(relpath: string, source: string, size = CODE_UNIT_CHARS): Omit<Unit, "id">[] {
  const lines = trimBoilerplate(source.replace(/\r\n?/g, "\n").split("\n"), "c")
  source = lines.join("\n")
  const starts: Declaration[] = []
  const commentOnly: boolean[] = []
  /** Depths inside transparent blocks; `opener`: the depth of a `let`/`foreach`/`if`/`else` whose `{` is still to come. */
  const transparent: number[] = []
  let opener: number | undefined
  let depth = 0, comment = false, block = false
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i]!
    const top = !comment && !block && depth === (transparent.at(-1) ?? 0)
    let text = "", j = 0
    while (j < raw.length) {
      if (block) { const end = raw.indexOf("}]", j); if (end < 0) { j = raw.length; break } block = false; j = end + 2; continue }
      if (comment) { const end = raw.indexOf("*/", j); if (end < 0) { j = raw.length; break } comment = false; j = end + 2; continue }
      if (raw.startsWith("//", j)) break
      if (raw.startsWith("/*", j)) { comment = true; j += 2; continue }
      if (raw.startsWith("[{", j)) { block = true; j += 2; text += " "; continue }
      const ch = raw[j]!
      if (ch === "\"") { j++; while (j < raw.length && raw[j] !== "\"") j += raw[j] === "\\" ? 2 : 1; j++; text += "\"\""; continue }
      text += ch; j++
    }
    const stripped = text.trim()
    if (top && !stripped && raw.trim()) commentOnly[i] = true
    else if (top && stripped) {
      const m = /^(def|defm|class|multiclass|defset|defvar)\b\s*([A-Za-z_][\w#]*)?/.exec(stripped) ?? /\bin\s+(def|defm)\s+([A-Za-z_][\w#]*)/.exec(stripped)
      if (m) {
        const keyword = m[1]!
        const head = lines.slice(i, i + 6).join(" ").split(/[{;]/)[0]!
        const mnemonic = keyword === "def" || keyword === "defm" ? /:\s*[A-Za-z_][\w:]*\s*<\s*"([^"]+)"/.exec(head)?.[1] : undefined
        starts.push({ line: i, name: `${keyword === "def" ? "" : `${keyword} `}${m[2] ?? "(anonymous)"}${mnemonic ? ` "${mnemonic}"` : ""}` })
      }
    }
    // `let … in {`, `foreach … in {`, `if … then {` and `} else {` (possibly over several lines) open transparent blocks.
    if (top && /^(?:let|foreach|if)\b/.test(stripped)) opener = depth
    else if (top && /^\}\s*else\b/.test(stripped)) opener = depth - 1
    for (const ch of text) {
      if (ch === "{" || ch === "[" || ch === "(" || ch === "<") depth++
      else if (ch === "}" || ch === "]" || ch === ")" || ch === ">") { depth = Math.max(0, depth - 1); while (transparent.length && depth < transparent.at(-1)!) transparent.pop() }
    }
    if (opener !== undefined && depth === opener + 1 && /\{$/.test(stripped)) { transparent.push(depth); opener = undefined }
    else if (opener !== undefined && depth <= opener && /;$/.test(stripped)) opener = undefined
  }
  // Records inside multiclasses and transparent blocks are searchable by name (not those in code blocks' text).
  const member = /^[ \t]+(?:def|defm)\s+([A-Za-z_][\w#]*)/gm
  return groupDeclarations(relpath, source, lines, starts, j => !!commentOnly[j], size, part => [...part.replace(/\[\{[\s\S]*?(?:\}\]|$)/g, "").matchAll(member)].map(m => m[1]!))
}

/**
 * A changelog with versioned headings ("Version: beta 0.2.032, 26 November 2026", "## 1.2.0 - 2026-01-02",
 * "v1.2.0 (2026-01-02)") → one section per version, split further when long. The heading is the version line.
 */
export function changelogUnits(text: string): Omit<Unit, "id">[] {
  const units: Omit<Unit, "id">[] = []
  const lines = text.replace(/\r\n?/g, "\n").split("\n")
  const isVersion = (line: string) => /^(?:#{1,3}\s*)?(?:Version:?\s+)?(?:beta\s+)?v?\d+\.\d+(?:\.\d+)?\b.*$/i.test(line.trim()) && line.trim().length < 120 && !/^\s/.test(line)
  let heading = "(start)"
  let buffer: string[] = []
  const flush = () => {
    const body = buffer.join("\n").replace(/^[-=\s]+\n/, "").replace(/\n{3,}/g, "\n\n").trim()
    if (body.length > 20 || heading !== "(start)") for (const [index, part] of chunk(body || "(no notes)").entries()) units.push({ heading: [`${heading}${index ? ` (part ${index + 1})` : ""}`], text: `${heading}\n\n${part}` })
    buffer = []
  }
  for (const line of lines) {
    if (isVersion(line)) { flush(); heading = line.trim().replace(/^#+\s*/, ""); continue }
    buffer.push(line)
  }
  flush()
  return units.filter(unit => unit.text.length > 10)
}

/**
 * A `*` pattern over relative paths, in one pass: `**\/` is any number of folders (also none), `**` anything, `*`
 * anything within a name. A pattern that matches a folder also matches everything in it ("modules/*\/examples").
 */
export function pathPattern(pattern: string): RegExp {
  return new RegExp(`^${pattern.split(/(\*\*\/|\*\*|\*)/).map(part => part === "**/" ? "(?:.*/)?" : part === "**" ? ".*" : part === "*" ? "[^/]*" : part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join("")}(?:/|$)`)
}

/**
 * A `paths` entry with `*` ("docs/*.md", "spec/abstract/*.thy", "**\/ROOT"): `base` is the folder before the first
 * pattern segment, `match` tells whether a file or folder matches (a matching folder counts with everything in it),
 * and `descend` whether a folder can hold matches (on the way to `base`, or inside it no deeper than the pattern
 * reaches; any depth with `**`). Used to index a tree and to prune a download alike.
 */
export function pathSelector(pattern: string): { readonly base: string; readonly match: (rel: string) => boolean; readonly descend: (rel: string) => boolean } {
  const segments = pattern.replace(/^\/+|\/+$/g, "").split("/")
  const base = segments.slice(0, Math.max(0, segments.findIndex(segment => segment.includes("*")))).join("/")
  const regex = pathPattern(segments.join("/"))
  const deep = pattern.includes("**")
  return {
    base,
    match: rel => regex.test(rel),
    descend: rel => base === rel || base.startsWith(`${rel}/`) || ((!base || rel.startsWith(`${base}/`)) && (deep || rel.split("/").length < segments.length)),
  }
}

export interface TreeOptions { readonly paths?: readonly string[]; readonly exclude?: readonly string[]; readonly extensions?: readonly string[]; readonly signal?: AbortSignal; readonly maxFileBytes?: number }

/**
 * The files of a source tree that get indexed: code files and README/Markdown under the kept paths. `paths` entries are
 * folders or files, or `*` patterns ("docs/*.md", "spec/abstract/*.thy", "**\/ROOT"). `exclude` entries are path
 * prefixes, or `*` patterns over the whole relative path ("**\/windows.jai", "modules/*\/examples"). Plain text files
 * (.txt) and the OPT_IN_FILES types are kept only when `extensions` lists them; an `extensions` entry without a leading
 * dot names whole files (ROOT, Makefile).
 */
export async function sourceTreeFiles(root: string, options: TreeOptions = {}): Promise<{ rel: string; path: string; size: number; mtimeMs: number }[]> {
  // Unit tests drown real API matches in search results: skip them, except under a path the reference keeps on purpose.
  const kept = (rel: string) => (options.paths ?? []).some(path => { const p = path.replace(/\/$/, ""); return /(^|\/)tests?(\/|$)/.test(p) && (rel === p || rel.startsWith(`${p}/`)) })
  const patterns = (options.exclude ?? []).filter(pattern => pattern.includes("*")).map(pathPattern)
  const excluded = (rel: string) => (options.exclude ?? []).some(pattern => !pattern.includes("*") && (rel === pattern || rel.startsWith(`${pattern.replace(/\/$/, "")}/`)))
    || patterns.some(pattern => pattern.test(rel))
    || /(^|\/)(\.git|node_modules|build|\.build|\.pixi)(\/|$)/.test(rel)
    || (!kept(rel) && (/(^|\/)(tests?|__tests__|testdata|test_data)(\/|$)/.test(rel) || /(^|\/)(test_[^/]*|[^/]*_tests?)\.(py|c|cc|cpp|rs|odin|jai)$/.test(rel)))
  const listed = new Set((options.extensions ?? []).map(entry => entry.startsWith(".") ? entry.toLowerCase() : entry))
  /** Whether `extensions` names file types (not only whole files): then it also limits the code files. */
  const types = [...listed].some(entry => entry.startsWith("."))
  const wanted = (path: string) => {
    const name = basename(path)
    const ext = extname(name).toLowerCase()
    if (ext === ".md" || ext === ".markdown" || ext === ".rst") return true
    if (listed.has(name) && !name.startsWith(".")) return true
    if (ext === ".txt" || OPT_IN_FILES.has(ext)) return listed.has(ext)
    return CODE_FILES.has(ext) && (!types || listed.has(ext))
  }
  const files: { rel: string; path: string; size: number; mtimeMs: number }[] = []
  const seen = new Set<string>()
  const add = async (path: string, rel: string) => {
    if (seen.has(rel)) return
    const info = await stat(path).catch(() => undefined)
    if (info?.isFile() && info.size <= (options.maxFileBytes ?? 2 * 1024 * 1024)) { seen.add(rel); files.push({ rel, path, size: info.size, mtimeMs: info.mtimeMs }) }
  }
  /** `only`: a `paths` pattern (pathSelector): the files it matches, and the folders that can hold such files. */
  const walk = async (dir: string, rel: string, only?: ReturnType<typeof pathSelector>): Promise<void> => {
    options.signal?.throwIfAborted()
    for (const entry of (await readdir(dir, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
      const childRel = rel ? `${rel}/${entry.name}` : entry.name
      if (excluded(childRel)) continue
      if (entry.isDirectory()) {
        if (!only || only.match(childRel)) await walk(join(dir, entry.name), childRel)
        else if (only.descend(childRel)) await walk(join(dir, entry.name), childRel, only)
        continue
      }
      if (entry.isFile() && wanted(entry.name) && (!only || only.match(childRel))) await add(join(dir, entry.name), childRel)
    }
  }
  for (const top of options.paths?.length ? options.paths : [""]) {
    if (top.includes("*")) {
      const selector = pathSelector(top)
      const info = await stat(join(root, selector.base)).catch(() => undefined)
      if (info?.isDirectory()) await walk(join(root, selector.base), selector.base, selector)
      continue
    }
    const target = join(root, top)
    const info = await stat(target).catch(() => undefined)
    if (!info) continue
    if (info.isDirectory()) await walk(target, top.replace(/\/$/, ""))
    else if (info.isFile() && wanted(top)) await add(target, top)
  }
  return files
}

/** Every code file and README/Markdown under the kept paths of a source tree, as units headed by file and declaration. */
export async function sourceTreeUnits(root: string, options: TreeOptions = {}): Promise<Omit<Unit, "id">[]> {
  const units: Omit<Unit, "id">[] = []
  for (const file of await sourceTreeFiles(root, options)) {
    options.signal?.throwIfAborted()
    const ext = extname(file.rel).toLowerCase()
    const text = await readFile(file.path, "utf8")
    if (ext === ".rst") units.push(...rstUnits(text).map(unit => ({ ...unit, heading: [file.rel, ...unit.heading] })))
    else if (ext === ".md" || ext === ".markdown" || ext === ".txt") units.push(...markdownUnits(text).map(unit => ({ ...unit, heading: [file.rel, ...unit.heading] })))
    else units.push(...codeUnits(file.rel, text))
  }
  return units
}

function notebookText(json: string): string {
  try {
    const notebook = JSON.parse(json) as { cells?: { cell_type: string; source: string | string[] }[] }
    return (notebook.cells ?? []).map(cell => {
      const source = Array.isArray(cell.source) ? cell.source.join("") : cell.source ?? ""
      return cell.cell_type === "code" ? `\`\`\`\n${source}\n\`\`\`` : source
    }).join("\n\n")
  } catch { return "" }
}

// ------------------------------------------------------------------ index store
//
// Layout under <data>/library/:
//   sources/<key>.jsonl       one source: line 1 describes it, then one section per line (written once per change)
//   info/<key>.json           the description plus each section's byte offset in the .jsonl (rebuilt from it if lost)
//   index-v3.json             keyword index header: source keys, terms, sizes
//   index-v3.<id>.bin         uint32 arrays: section source, unit id and length; term offsets and counts; postings as
//                             (section, count) pairs
//   mirror/<key>--<n>.md      one small file per section for the meaning-based engine
// A process keeps one Library per data folder (OpenCode loads plugins once per project location), the index lives in
// typed arrays, and section texts are read from disk one section at a time.

interface IndexHeader {
  version: 3
  /** Unique per rebuild: names the matching .bin file. */
  id: string
  keys: string[]
  sections: number
  terms: string[]
  pairs: number
}

interface LoadedIndex {
  readonly id: string
  readonly keys: readonly string[]
  readonly sectionSource: Uint32Array
  readonly sectionUnit: Uint32Array
  readonly lengths: Uint32Array
  readonly average: number
  readonly terms: ReadonlyMap<string, number>
  readonly termOffsets: Uint32Array
  readonly termCounts: Uint32Array
  readonly postings: Uint32Array
  /** Mirror file name → section, built on first use by meaning-based search. */
  byName?: Map<string, number>
}

interface InfoFile extends StoredInfo { sourceStamp: number; offsets: number[] }
interface Entry { readonly item: StoredInfo; readonly stamp: number; readonly offsets: readonly number[] }

const EMPTY_INDEX: LoadedIndex = { id: "", keys: [], sectionSource: new Uint32Array(), sectionUnit: new Uint32Array(), lengths: new Uint32Array(), average: 0, terms: new Map(), termOffsets: new Uint32Array(), termCounts: new Uint32Array(), postings: new Uint32Array() }
const CHUNK = 1 << 22
/** Without named sources, the best-matching source may give this many sections; every other source gives 2. */
const BEST_SOURCE_SECTIONS = 4
/** The factor by which a field's sources rank higher in library_search (the others are not hidden). */
const FIELD_BOOST = 1.5

/**
 * Library instances shared within this process, one per data folder and copy of this file. OpenCode evaluates the
 * plugin once per project location, so several copies of this module run side by side: copies of the same file share
 * one library, and use another copy's instance only through its methods (a copy cannot touch another's #fields).
 */
const shared: Map<string, Library> = ((globalThis as Record<symbol, unknown>)[Symbol.for("oc-knowhow.libraries.v2")] ??= new Map()) as Map<string, Library>
const MODULE_FILE = (() => { const url = import.meta.url.replace(/[?#].*$/, ""); try { return fileURLToPath(url) } catch { return url } })()
let moduleHash: string | undefined
/** This file's path and contents: a changed or different copy (a newer release, a development checkout) never shares. */
function moduleKey(): string {
  try { moduleHash ??= createHash("sha256").update(readFileSync(MODULE_FILE)).digest("hex").slice(0, 16) } catch { moduleHash ??= VERSION }
  return `${MODULE_FILE}:${moduleHash}`
}

/** Byte offsets where the lines of a file start. */
function lineStarts(bytes: Uint8Array): number[] {
  const starts = [0]
  for (let at = bytes.indexOf(10); at >= 0; at = bytes.indexOf(10, at + 1)) starts.push(at + 1)
  return starts
}

export class Library {
  readonly root: string
  readonly sourcesDir: string
  readonly infoDir: string
  readonly mirror: string
  #index?: LoadedIndex
  #indexStamp?: number
  #info = new Map<string, Entry>()
  progress?: Progress
  /** The last update asked for: running, or waiting for the one before it. */
  #tail?: SyncRun
  /** An update that has not started yet: later requests join it. */
  #waiting?: SyncRun
  #refs = 0
  #sharedKey?: string

  constructor(dataDirectory: string, private readonly runtime: () => Promise<Runtime | undefined>) {
    this.root = join(dataDirectory, "library")
    this.sourcesDir = join(this.root, "sources")
    this.infoDir = join(this.root, "info")
    this.mirror = join(this.root, "mirror")
  }

  /** The process-wide library for a data folder: every plugin instance (one per project location) shares it. */
  static shared(dataDirectory: string, runtime: () => Promise<Runtime | undefined>): Library {
    const key = `${moduleKey()}:${resolve(dataDirectory)}`
    let library = shared.get(key)
    if (!library) { library = new Library(dataDirectory, runtime); library.#sharedKey = key; shared.set(key, library) }
    return library
  }

  /** `shared`, counting users: when the last one releases it (plugin unloaded or updated), its memory is let go. */
  static acquire(dataDirectory: string, runtime: () => Promise<Runtime | undefined>): Library {
    // A method call, not `library.#refs++`: the instance may come from another copy of this module.
    return Library.shared(dataDirectory, runtime).retain()
  }

  /** An update (reading sources, building the indexes) is running or waiting: searches may miss what it adds. */
  get updating(): boolean {
    return this.#tail !== undefined
  }

  /** Counts one more user of a shared library (see `acquire`). */
  retain(): this {
    this.#refs++
    return this
  }

  release(): void {
    if (--this.#refs > 0) return
    const drop = () => {
      if (this.#refs > 0 || !this.#sharedKey || shared.get(this.#sharedKey) !== this) return
      // Updates finish first (a new instance must not start a second one on the same folder meanwhile).
      if (this.#tail) { void this.#tail.done.then(drop, drop); return }
      shared.delete(this.#sharedKey)
      this.#index = undefined; this.#indexStamp = undefined; this.#info.clear()
    }
    drop()
  }

  #file = (key: string) => join(this.sourcesDir, `${key}.jsonl`)
  #infoFile = (key: string) => join(this.infoDir, `${key}.json`)
  static key = (library: string, source: string) => `${library}--${source}`

  /** Every stored source (without section texts). Rereads entries another process changed. */
  async stored(): Promise<StoredInfo[]> {
    await mkdir(this.sourcesDir, { recursive: true })
    await mkdir(this.infoDir, { recursive: true })
    const names = await readdir(this.sourcesDir)
    const result: StoredInfo[] = []
    const seen = new Set<string>()
    for (const name of names) {
      if (!name.endsWith(".jsonl")) continue
      const key = name.slice(0, -6)
      const entry = await this.#entry(key)
      if (!entry) continue
      seen.add(key)
      result.push(entry.item)
    }
    for (const key of [...this.#info.keys()]) if (!seen.has(key)) this.#info.delete(key)
    return result
  }

  /** A source's description and section offsets: cached, else from its sidecar, else from the .jsonl itself. */
  async #entry(key: string): Promise<Entry | undefined> {
    const stamp = await stat(this.#file(key)).then(info => info.mtimeMs, () => undefined)
    if (stamp === undefined) { this.#info.delete(key); return undefined }
    const cached = this.#info.get(key)
    if (cached && cached.stamp === stamp) return cached
    let entry: Entry | undefined
    try {
      const { sourceStamp, offsets, ...item } = JSON.parse(await readFile(this.#infoFile(key), "utf8")) as InfoFile
      if (sourceStamp === stamp && Array.isArray(offsets)) entry = { item, stamp, offsets }
    } catch {}
    if (!entry) {
      try {
        const bytes = await readFile(this.#file(key))
        const starts = lineStarts(bytes)
        const item = JSON.parse(bytes.subarray(0, starts[1]! - 1).toString("utf8")) as StoredInfo
        const offsets = starts.slice(1)
        entry = { item: { ...item, sections: Math.max(0, offsets.length - 1) }, stamp, offsets }
        await this.#writeInfo(key, entry)
      } catch { return undefined }
    }
    this.#info.set(key, entry)
    return entry
  }

  async #writeInfo(key: string, entry: Entry) {
    await mkdir(this.infoDir, { recursive: true })
    const temporary = `${this.#infoFile(key)}.${process.pid}.${randomBytes(4).toString("hex")}.tmp`
    await writeFile(temporary, JSON.stringify({ ...entry.item, sourceStamp: entry.stamp, offsets: entry.offsets }))
    await rename(temporary, this.#infoFile(key))
  }

  /** All sections of one source, read from disk. */
  async units(key: string): Promise<Unit[]> {
    const text = await readFile(this.#file(key), "utf8").catch(() => undefined)
    if (!text) return []
    const lines = text.split("\n")
    return lines.slice(1).filter(Boolean).map(line => JSON.parse(line) as Unit)
  }

  /** Sections `from`…`to` of one source, reading only their bytes. */
  async #sections(key: string, from: number, to = from): Promise<Unit[]> {
    const entry = await this.#entry(key)
    if (!entry) return []
    const last = Math.min(to, entry.item.sections - 1)
    if (from < 0 || from > last) return []
    try {
      const start = entry.offsets[from]!, end = entry.offsets[last + 1]!
      const handle = await open(this.#file(key), "r")
      try {
        const buffer = Buffer.alloc(end - start)
        await handle.read(buffer, 0, end - start, start)
        return buffer.toString("utf8").split("\n").filter(Boolean).map(line => JSON.parse(line) as Unit)
      } finally { await handle.close() }
    } catch {
      // Replaced by another process between reading the offsets and the file: read it whole.
      this.#info.delete(key)
      return (await this.units(key)).slice(from, last + 1)
    }
  }

  /**
   * Brings the index in line with the given libraries: new and changed sources are converted, removed ones dropped.
   * One run at a time per library (every project location shares it). A request made while a run is going waits for it
   * and then syncs; requests made meanwhile join that waiting run, and the last one's libraries win. Pass a function
   * to have the libraries read when the run starts: a request queued behind a long run then syncs what is on disk by
   * then, not what was there when it was made. A waiting run whose libraries equal those the run before it just synced
   * returns that result.
   */
  sync(libraries: Libraries, signal?: AbortSignal): Promise<SyncReport> {
    return this.reconcile(libraries, signal).then(result => result.report)
  }

  /** `sync`, also returning the libraries the run synced (read when it started). */
  reconcile(libraries: Libraries, signal?: AbortSignal): Promise<SyncResult> {
    const waiting = this.#waiting
    if (waiting) {
      waiting.libraries = libraries
      waiting.signal = signal
      return waiting.done
    }
    const previous = this.#tail
    const run: SyncRun = { libraries, ...(signal && { signal }), done: undefined as unknown as Promise<SyncResult> }
    run.done = (async (): Promise<SyncResult> => {
      const before = previous ? await previous.done.catch(() => undefined) : undefined
      if (this.#waiting === run) this.#waiting = undefined
      const wanted = typeof run.libraries === "function" ? await run.libraries() : run.libraries
      if (before && JSON.stringify(before.libraries) === JSON.stringify(wanted)) return before
      return { report: await this.#sync(wanted, run.signal), libraries: wanted }
    })().finally(() => { if (this.#tail === run) { this.#tail = undefined; this.progress = undefined } })
    this.#tail = run
    if (previous) this.#waiting = run
    return run.done
  }

  async #sync(libraries: readonly LibrarySpec[], signal?: AbortSignal): Promise<SyncReport> {
    await mkdir(this.mirror, { recursive: true })
    await this.#cleanTemporary()
    const report: SyncReport = { added: 0, updated: 0, removed: 0, unchanged: 0, failed: [] }
    const wanted = new Map<string, { library: LibrarySpec; source: SourceInput }>()
    for (const library of libraries) for (const source of library.sources) wanted.set(Library.key(library.id, source.id), { library, source })
    const existing = await this.stored()
    const changed = new Set<string>()
    for (const item of existing) {
      const key = Library.key(item.library, item.meta.id)
      if (!wanted.has(key)) {
        await unlink(this.#file(key)).catch(() => {}); await unlink(this.#infoFile(key)).catch(() => {})
        this.#info.delete(key); report.removed++
      }
    }
    const current = new Map(existing.map(item => [Library.key(item.library, item.meta.id), item]))
    let done = 0
    for (const [key, { library, source }] of wanted) {
      signal?.throwIfAborted()
      this.progress = { step: `Reading ${source.title}`, done: done++, total: wanted.size }
      const fingerprint = await this.#fingerprint(source, signal)
      const old = current.get(key)
      // A tree read in an older format, otherwise unchanged, keeps its sections unless it holds a file type whose
      // reading changed since (the upgrade then re-reads a few trees, not the whole library).
      const kept = !!old && old.fingerprint !== fingerprint && !old.error && await this.#keepsFormat(source, old.fingerprint, fingerprint, signal)
      if (old && (old.fingerprint === fingerprint || kept)) {
        if (JSON.stringify(old.meta) !== JSON.stringify(metaOf(source)) || kept) {
          // Description changes (catalog entries, references.json) don't need a re-read; the texts stay as they are.
          const { sections: _, ...rest } = old
          await this.#save(key, { ...rest, meta: metaOf(source), fingerprint, units: await this.units(key) })
          if (JSON.stringify(old.meta) !== JSON.stringify(metaOf(source))) changed.add(key)
        }
        report.unchanged++
        continue
      }
      let units: Omit<Unit, "id">[] = [], error: string | undefined
      try { units = source.kind === "link" ? [] : await this.#convert(source, signal) }
      catch (cause) { if (signal?.aborted) throw cause; error = cause instanceof Error ? cause.message : String(cause); report.failed.push({ source: source.title, error }) }
      const stored: Stored = { version: 1, library: library.id, meta: metaOf(source), kind: source.kind, ...(source.path && { path: source.path }), fingerprint, units: units.map((unit, id) => ({ id, ...unit })), ...(error && { error }), indexedAt: new Date().toISOString() }
      await this.#save(key, stored)
      changed.add(key)
      if (old) report.updated++; else report.added++
    }
    const header = await this.#header()
    let stale = !header || header.keys.length !== wanted.size || header.keys.some(key => !wanted.has(key))
    if (!stale && header && !changed.size && !report.removed) {
      // The mirror (one file per section, for the meaning-based engine) must match the index; rebuild it if not.
      const files = (await readdir(this.mirror).catch(() => [] as string[])).length
      stale = files !== header.sections
    }
    if (changed.size || report.removed || stale) {
      this.progress = { step: "Building the index", done: wanted.size, total: wanted.size + 1 }
      await this.#rebuild(changed)
      const runtime = await this.runtime()
      if (runtime) {
        this.progress = { step: "Building the meaning-based index (first time can take several minutes)", done: wanted.size, total: wanted.size + 1 }
        await colgrep(runtime, this.mirror, "index warm-up", 1, signal, 60 * 60_000).catch(() => {})
      }
    }
    return report
  }

  /** Leftovers of interrupted writes (another process may still be writing a recent one). */
  async #cleanTemporary() {
    const now = Date.now()
    for (const dir of [this.root, this.sourcesDir, this.infoDir]) {
      for (const name of await readdir(dir).catch(() => [] as string[])) {
        if (!name.endsWith(".tmp")) continue
        const path = join(dir, name)
        const info = await stat(path).catch(() => undefined)
        if (info && now - info.mtimeMs > 10 * 60_000) await unlink(path).catch(() => {})
      }
    }
  }

  async #save(key: string, stored: Stored) {
    await mkdir(this.sourcesDir, { recursive: true })
    const { units, ...rest } = stored
    const item: StoredInfo = { ...rest, sections: units.length }
    const lines = [JSON.stringify(item), ...units.map(unit => JSON.stringify(unit))]
    const offsets: number[] = []
    let position = Buffer.byteLength(lines[0]!) + 1
    for (let i = 1; i < lines.length; i++) { offsets.push(position); position += Buffer.byteLength(lines[i]!) + 1 }
    offsets.push(position)
    const temporary = `${this.#file(key)}.${process.pid}.${randomBytes(4).toString("hex")}.tmp`
    await writeFile(temporary, `${lines.join("\n")}\n`)
    await rename(temporary, this.#file(key))
    const stamp = await stat(this.#file(key)).then(info => info.mtimeMs, () => -1)
    const entry: Entry = { item, stamp, offsets }
    await this.#writeInfo(key, entry)
    this.#info.set(key, entry)
  }

  /** What identifies a source's content: file size and time, or for deep trees every kept file's. */
  async #fingerprint(source: SourceInput, signal?: AbortSignal): Promise<string> {
    if (source.kind === "link" || !source.path) return `link:${source.url ?? ""}`
    // The last part names the format the source was read in; it changes when the reading changes (see READ_CHANGES),
    // and an upgrade then re-reads only the sources that contain an affected file type.
    const tree = source.kind === "source-tree" ? TREE_FORMAT : source.kind === "file" && FILE_RESPLIT.has(extname(source.path).toLowerCase()) ? "v3" : "v2"
    const options = `${source.version ?? ""}:${(source.paths ?? []).join(",")}:${(source.exclude ?? []).join(",")}:${(source.extensions ?? []).join(",")}:${tree}`
    try {
      if (source.kind === "source-tree" && source.deep) {
        const files = await sourceTreeFiles(source.path, { paths: source.paths, exclude: source.exclude, extensions: source.extensions, signal })
        return `tree:${hash(files.map(file => `${file.rel}:${file.size}:${Math.round(file.mtimeMs)}`).join("\n"))}:${options}`
      }
      const info = await stat(source.path)
      return `${source.kind}:${info.size}:${Math.round(info.mtimeMs)}:${options}`
    } catch { return "missing" }
  }

  /**
   * Whether a stored source tree, whose fingerprint differs from `fresh` only in its format token, can keep its
   * sections: none of its files is of a type whose reading changed since that format.
   */
  async #keepsFormat(source: SourceInput, stored: string, fresh: string, signal?: AbortSignal): Promise<boolean> {
    if (source.kind !== "source-tree" || !source.path) return false
    const token = /:(v\d+)$/.exec(stored)?.[1]
    if (!token || stored.slice(0, -token.length) !== fresh.slice(0, -TREE_FORMAT.length) || !fresh.endsWith(`:${TREE_FORMAT}`)) return false
    const changed = changedSince(token)
    if (!changed) return false
    if (!changed.size) return true
    const files = await sourceTreeFiles(source.path, { paths: source.paths, exclude: source.exclude, extensions: source.extensions, signal }).catch(() => undefined)
    return !!files && !files.some(file => changed.has(extname(file.rel).toLowerCase()))
  }

  async #convert(source: SourceInput, signal?: AbortSignal): Promise<Omit<Unit, "id">[]> {
    const path = source.path!
    if (source.kind === "source-tree") return sourceTreeUnits(path, { paths: source.paths, exclude: source.exclude, extensions: source.extensions, signal })
    if (source.kind === "changelog") return changelogUnits(await readFile(path, "utf8"))
    if (source.kind === "gnuplot-source") {
      const units: Omit<Unit, "id">[] = []
      const demos = join(path, "demo")
      for (const name of (await readdir(demos)).filter(name => name.endsWith(".dem")).sort()) units.push(demoUnit(name, await readFile(join(demos, name), "utf8")))
      units.push(...gnuplotDocUnits(await readFile(join(path, "docs", "gnuplot.doc"), "utf8")))
      return units
    }
    const extension = extname(path).toLowerCase()
    if (extension === ".pdf") {
      const extracted = await extractDocument(await readBounded(path, 300 * 1024 * 1024, signal), "pdf", signal, 20 * 60_000, { outline: true, maxPages: 5000 })
      return pdfUnits(extracted)
    }
    if (extension === ".html" || extension === ".htm") return markdownUnits(htmlToText(await readFile(path, "utf8")))
    if (extension === ".ipynb") return markdownUnits(notebookText(await readFile(path, "utf8")))
    if (CODE_FILES.has(extension) && !TEXT_FILES.has(extension)) return codeUnits(basename(path), await readFile(path, "utf8"))
    const kind = documentKind(path)
    if (kind) {
      const extracted = await extractDocument(await readBounded(path, 100 * 1024 * 1024, signal), kind, signal, 5 * 60_000)
      return extracted.sections.flatMap(section => chunk(section.text).map(text => ({ heading: [section.label], text })))
    }
    if (TEXT_FILES.has(extension)) {
      const text = await readFile(path, "utf8")
      if (extension === ".rst") return rstUnits(text)
      if (extension === ".py") return pythonUnits(basename(path), text)
      return [".md", ".markdown", ".txt"].includes(extension) ? markdownUnits(text) : chunk(text).map(text => ({ heading: [basename(path)], text }))
    }
    throw new Error(`Unsupported file type ${extension}`)
  }

  /**
   * Keyword index (BM25 postings) over every stored section, plus one small file per section for the meaning-based
   * engine. Pass 1 reads one source at a time and records each section's (term, count) pairs in compact chunks; pass 2
   * places them by term. Memory stays near the size of the finished index; mirror files are rewritten only for sources
   * that changed.
   */
  async #rebuild(changed: ReadonlySet<string>): Promise<void> {
    const infos = await this.stored()
    const keys = infos.map(info => Library.key(info.library, info.meta.id))
    const termIds = new Map<string, number>()
    let df = new Uint32Array(1 << 16)
    const sectionSource: number[] = [], sectionUnit: number[] = [], lengths: number[] = [], distinct: number[] = []
    const chunks: Uint32Array[] = []
    let current = new Uint32Array(CHUNK), used = 0
    const push = (value: number) => { if (used === CHUNK) { chunks.push(current); current = new Uint32Array(CHUNK); used = 0 } current[used++] = value }
    const expected = new Set<string>()
    const existing = new Set(await readdir(this.mirror).catch(() => [] as string[]))
    for (const [source, info] of infos.entries()) {
      const key = keys[source]!
      for (const unit of await this.units(key)) {
        sectionSource.push(source); sectionUnit.push(unit.id)
        const counts = new Map<number, number>()
        for (const term of terms(`${info.meta.title} ${unit.heading.join(" ")} ${unit.text}`)) {
          let id = termIds.get(term)
          if (id === undefined) { id = termIds.size; termIds.set(term, id) }
          counts.set(id, (counts.get(id) ?? 0) + 1)
        }
        let length = 0
        for (const [id, count] of counts) {
          length += count
          if (id >= df.length) { const grown = new Uint32Array(df.length * 2); grown.set(df); df = grown }
          df[id] = df[id]! + 1
          push(id); push(count)
        }
        lengths.push(length); distinct.push(counts.size)
        const name = mirrorName(key, unit.id)
        expected.add(name)
        if (!existing.has(name) || changed.has(key)) await writeFile(join(this.mirror, name), `${info.meta.title} — ${unit.heading.join(" › ")}${unit.pages ? ` (p. ${unit.pages[0]}${unit.pages[1] !== unit.pages[0] ? `–${unit.pages[1]}` : ""})` : ""}\n\n${unit.text}\n`)
      }
    }
    chunks.push(current.subarray(0, used))
    for (const name of existing) if (!expected.has(name)) await unlink(join(this.mirror, name)).catch(() => {})
    // Pass 2: one array holds everything; postings of each term are in section order.
    const n = lengths.length, t = termIds.size
    let pairs = 0
    for (let id = 0; id < t; id++) pairs += df[id]!
    const data = new Uint32Array(3 * n + 2 * t + 2 * pairs)
    data.set(sectionSource, 0); data.set(lengths, 2 * n); data.set(sectionUnit, n)
    const termOffsets = data.subarray(3 * n, 3 * n + t), termCounts = data.subarray(3 * n + t, 3 * n + 2 * t)
    let offset = 0
    for (let id = 0; id < t; id++) { termOffsets[id] = offset; termCounts[id] = df[id]!; offset += df[id]! }
    const cursor = termOffsets.slice()
    const postings = data.subarray(3 * n + 2 * t)
    let chunk = 0, at = 0
    const next = () => { if (at === chunks[chunk]!.length) { chunk++; at = 0 } return chunks[chunk]![at++]! }
    for (let section = 0; section < n; section++) {
      for (let k = distinct[section]!; k > 0; k--) {
        const id = next(), count = next()
        const slot = cursor[id]!
        cursor[id] = slot + 1
        postings[2 * slot] = section; postings[2 * slot + 1] = count
      }
    }
    chunks.length = 0
    const termList = new Array<string>(t)
    for (const [term, id] of termIds) termList[id] = term
    termIds.clear()
    const indexId = `${Date.now().toString(36)}${randomBytes(3).toString("hex")}`
    const header: IndexHeader = { version: 3, id: indexId, keys, sections: n, terms: termList, pairs }
    const binary = join(this.root, `index-v3.${indexId}.bin`)
    await writeFile(`${binary}.${process.pid}.tmp`, new Uint8Array(data.buffer, data.byteOffset, data.byteLength))
    await rename(`${binary}.${process.pid}.tmp`, binary)
    const temporary = join(this.root, `index-v3.json.${process.pid}.${randomBytes(4).toString("hex")}.tmp`)
    await writeFile(temporary, JSON.stringify(header))
    await rename(temporary, join(this.root, "index-v3.json"))
    // Older index files: keep recent ones for a while (another process may still be reading them).
    for (const name of await readdir(this.root)) {
      if (!/^index-v3\.\w+\.bin$/.test(name) || name === `index-v3.${indexId}.bin`) continue
      const info = await stat(join(this.root, name)).catch(() => undefined)
      if (info && Date.now() - info.mtimeMs > 10 * 60_000) await unlink(join(this.root, name)).catch(() => {})
    }
    this.#index = loadIndex(header, data)
    this.#indexStamp = await stat(join(this.root, "index-v3.json")).then(info => info.mtimeMs, () => undefined)
  }

  async #header(): Promise<IndexHeader | undefined> {
    try { return JSON.parse(await readFile(join(this.root, "index-v3.json"), "utf8")) as IndexHeader } catch { return undefined }
  }

  async #loadIndex(): Promise<LoadedIndex> {
    // Reload when index-v3.json was rewritten (by this process or another, e.g. `pixi run library download`).
    const file = join(this.root, "index-v3.json")
    const stamp = await stat(file).then(info => info.mtimeMs, () => undefined)
    if (this.#index && stamp === this.#indexStamp) return this.#index
    this.#indexStamp = stamp
    try {
      const header = JSON.parse(await readFile(file, "utf8")) as IndexHeader
      const bytes = await readFile(join(this.root, `index-v3.${header.id}.bin`))
      const data = bytes.byteOffset % 4 === 0 ? new Uint32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength >> 2) : new Uint32Array(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength))
      this.#index = loadIndex(header, data)
    } catch { this.#index = EMPTY_INDEX }
    return this.#index
  }

  keyword(index: LoadedIndex, query: string, allowed: (position: number) => boolean, k: number): [number, number][] {
    const wanted = [...new Set(terms(query))]
    const n = index.lengths.length
    const scores = new Map<number, number>()
    for (const term of wanted) {
      const id = index.terms.get(term)
      if (id === undefined) continue
      const offset = index.termOffsets[id]!, df = index.termCounts[id]!
      const idf = Math.log(1 + (n - df + 0.5) / (df + 0.5))
      for (let i = offset * 2, end = (offset + df) * 2; i < end; i += 2) {
        const position = index.postings[i]!, tf = index.postings[i + 1]!
        if (!allowed(position)) continue
        scores.set(position, (scores.get(position) ?? 0) + idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * index.lengths[position]! / Math.max(1, index.average))))
      }
    }
    return [...scores].sort((a, b) => b[1] - a[1]).slice(0, k)
  }

  async search(query: string, options: { limit?: number; sources?: readonly string[]; fields?: readonly string[]; mode?: "auto" | "semantic" | "keyword"; signal?: AbortSignal } = {}): Promise<{ hits: SearchHit[]; mode: string; note?: string }> {
    const index = await this.#loadIndex()
    const stored = new Map((await this.stored()).map(item => [Library.key(item.library, item.meta.id), item]))
    const fields = options.fields?.map(field => field.toLowerCase())
    const okSource = (item: StoredInfo | undefined) => !!item && (!options.sources?.length || options.sources.includes(item.meta.id))
    const sourceOk = index.keys.map(key => okSource(stored.get(key)))
    const allowed = (position: number) => sourceOk[index.sectionSource[position]!] === true
    // A field is a preference, not a filter: agents often pick a broad or wrong field, and a filter then hides the
    // source with the answer (skill-uptake evaluation, Dec 2026). Sections of the field's sources score higher (below).
    const fieldOk = fields?.length ? index.keys.map(key => (stored.get(key)?.meta.fields ?? []).some(field => fields.includes(field.toLowerCase()))) : undefined
    const preferred = (position: number) => fieldOk?.[index.sectionSource[position]!] === true
    const limit = options.limit ?? 8
    const pool = Math.max(limit * 8, 60)
    const rankings: number[][] = []
    let mode = options.mode === "keyword" ? "keyword" : "semantic", note: string | undefined
    if (mode !== "semantic" || options.mode === "auto" || options.mode === undefined) rankings.push(this.keyword(index, query, allowed, pool).map(([position]) => position))
    if (mode === "semantic") {
      const runtime = await this.runtime()
      if (!runtime) { mode = "keyword"; note = "Meaning-based search is not set up; keyword ranking was used (Settings → Know-how)." }
      else {
        try {
          const byName = index.byName ??= (() => {
            const names = new Map<string, number>()
            for (let position = 0; position < index.lengths.length; position++) names.set(mirrorName(index.keys[index.sectionSource[position]!]!, index.sectionUnit[position]!), position)
            return names
          })()
          const hits = await colgrep(runtime, this.mirror, query, pool * (options.sources?.length || fields?.length ? 4 : 1), options.signal)
          const positions = hits.flatMap(hit => { const position = byName.get(basename(hit.file)); return position !== undefined && allowed(position) ? [position] : [] })
          // With a field (and no named sources) only an unfiltered search's depth is ranked: the field re-ranks, it
          // adds no candidates of its own.
          rankings.push(fields?.length && !options.sources?.length ? positions.slice(0, pool) : positions)
          mode = rankings.length > 1 ? "hybrid" : "semantic"
        } catch (error) { if (options.signal?.aborted) throw error; note = `Meaning-based search failed (${error instanceof Error ? error.message : String(error)}); keyword ranking was used.`; mode = "keyword" }
      }
    }
    const fused = new Map<number, number>()
    for (const ranking of rankings) ranking.forEach((position, rank) => fused.set(position, (fused.get(position) ?? 0) + 1 / (60 + rank + 1)))
    if (fieldOk) for (const [position, score] of fused) if (preferred(position)) fused.set(position, score * FIELD_BOOST)
    // Spread results over sources, unless the caller asked for particular sources (then depth within them is wanted).
    // The best-matching source may give more: the answer is often in a section next to its best one.
    let best: string | undefined
    const capOf = (key: string) => options.sources?.length ? limit : key === best ? BEST_SOURCE_SECTIONS : 2
    const perSource = new Map<string, number>()
    const hits: SearchHit[] = []
    for (const [position, score] of [...fused].sort((a, b) => b[1] - a[1])) {
      const key = index.keys[index.sectionSource[position]!]!
      const item = stored.get(key)
      if (!item) continue
      if ((perSource.get(key) ?? 0) >= capOf(key)) continue
      const unit = (await this.#sections(key, index.sectionUnit[position]!))[0]
      if (!unit) continue
      perSource.set(key, (perSource.get(key) ?? 0) + 1)
      best ??= key
      hits.push({
        ref: `${key}#${unit.id}`, source: item.meta.id, title: item.meta.title, status: item.meta.status ?? "unknown",
        where: where(unit), excerpt: excerpt(unit.text, query), score: Number(score.toFixed(5)),
        ...(item.meta.status && item.meta.status !== "current" && { note: `${item.meta.status}${item.meta.supersededBy ? ` (see ${item.meta.supersededBy})` : ""}${item.meta.note ? `: ${item.meta.note}` : ""}` }),
      })
      if (hits.length >= limit) break
    }
    return { hits, mode, ...(note && { note }) }
  }

  async read(ref: string, options: { neighbors?: number } = {}): Promise<{ text: string; previous?: string; next?: string; meta: SourceMeta; where: string } | undefined> {
    const match = /^(.+)#(\d+)$/.exec(ref.trim())
    if (!match) throw new Error(`Not a section reference: ${ref} (expected <source ref>#<n>, as returned by library_search)`)
    const item = await this.find(match[1]!)
    if (!item) return undefined
    const key = Library.key(item.library, item.meta.id)
    const id = Number(match[2])
    const from = Math.max(0, id - (options.neighbors ?? 0)), to = Math.min(item.sections - 1, id + (options.neighbors ?? 0))
    const units = await this.#sections(key, from, to)
    if (!units.length) return undefined
    return {
      meta: item.meta, where: units.length === 1 ? where(units[0]!) : `${where(units[0]!)} … ${where(units.at(-1)!)}`,
      text: units.map(unit => `### ${where(unit)}\n\n${unit.text}`).join("\n\n"),
      ...(from > 0 && { previous: `${key}#${from - 1}` }), ...(to < item.sections - 1 && { next: `${key}#${to + 1}` }),
    }
  }

  /**
   * A stored source by its id or full key (`<library>--<id>`). A bare id can name a link in the references and the
   * user's own copy in a folder; the one with text wins.
   */
  async find(sourceOrKey: string): Promise<StoredInfo | undefined> {
    const stored = await this.stored()
    const exact = stored.find(entry => Library.key(entry.library, entry.meta.id) === sourceOrKey)
    if (exact) return exact
    const byId = stored.filter(entry => entry.meta.id === sourceOrKey)
    return byId.find(entry => entry.sections > 0) ?? byId[0]
  }

  /** Headings of a source (its table of contents) with section references. */
  async outline(sourceId: string): Promise<{ ref: string; where: string }[]> {
    const item = await this.find(sourceId)
    if (!item) return []
    const key = Library.key(item.library, item.meta.id)
    const seen = new Set<string>()
    return (await this.units(key)).flatMap(unit => { const label = unit.heading.join(" › "); if (seen.has(label)) return []; seen.add(label); return [{ ref: `${key}#${unit.id}`, where: where(unit) }] })
  }

  async clear(): Promise<void> { await rm(this.root, { recursive: true, force: true }); this.#index = undefined; this.#indexStamp = undefined; this.#info.clear() }
}

function loadIndex(header: IndexHeader, data: Uint32Array): LoadedIndex {
  const n = header.sections, t = header.terms.length
  let at = 0
  const take = (count: number) => { const view = data.subarray(at, at + count); at += count; return view }
  const sectionSource = take(n), sectionUnit = take(n), lengths = take(n), termOffsets = take(t), termCounts = take(t), postings = take(2 * header.pairs)
  let sum = 0
  for (const length of lengths) sum += length
  const terms = new Map<string, number>()
  header.terms.forEach((term, id) => terms.set(term, id))
  return { id: header.id, keys: header.keys, sectionSource, sectionUnit, lengths, average: sum / Math.max(1, n), terms, termOffsets, termCounts, postings }
}

const mirrorName = (key: string, unit: number) => `${key}--${unit}.md`.replace(/[^\w.-]/g, "_")

export interface SyncReport { added: number; updated: number; removed: number; unchanged: number; failed: { source: string; error: string }[] }

const metaOf = (source: SourceInput): SourceMeta => {
  const { kind: _, path: __, paths: ___, exclude: ____, extensions: _____, deep: ______, version, ...meta } = source
  return { ...meta, ...(version && !meta.edition && { edition: version }) }
}
export const where = (unit: Unit) => `${unit.heading.join(" › ") || "(start)"}${unit.pages ? `, p. ${unit.pages[0]}${unit.pages[1] !== unit.pages[0] ? `–${unit.pages[1]}` : ""}` : ""}`

/** The part of a section around the best matching words. */
export function excerpt(text: string, query: string, size = 1200): string {
  if (text.length <= size) return text
  const words = new Set(terms(query))
  let best = 0, bestScore = -1
  for (let start = 0; start < text.length; start += 200) {
    const score = terms(text.slice(start, start + size)).filter(term => words.has(term)).length
    if (score > bestScore) { best = start; bestScore = score }
  }
  return `${best > 0 ? "…" : ""}${text.slice(best, best + size)}${best + size < text.length ? "…" : ""}`
}

// ------------------------------------------------------------------ private folders

export interface FolderCatalogEntry extends Partial<SourceMeta> {
  readonly file: string
  readonly kind?: "file" | "source-tree"
  readonly skip?: boolean
  readonly paths?: readonly string[]
  readonly exclude?: readonly string[]
  readonly extensions?: readonly string[]
  readonly version?: string
}

/** A folder as a library: every supported file, described by the folder's catalog.json where present. */
/**
 * A folder as a library: every supported file, described by the folder's catalog.json where present. A catalog entry
 * for a sub-folder with `"kind": "source-tree"` turns that folder (e.g. a cloned repository) into one source, indexed
 * like a source tree (`paths`, `exclude`, `extensions`); `"skip": true` leaves a file or folder out.
 */
export async function folderSources(folder: string): Promise<SourceInput[]> {
  let catalog: FolderCatalogEntry[] = []
  try { catalog = (JSON.parse(await readFile(join(folder, "catalog.json"), "utf8")) as { sources?: FolderCatalogEntry[] }).sources ?? [] } catch {}
  const clean = (path: string) => path.replace(/^\.\//, "").replace(/\/+$/, "")
  const described = new Map(catalog.map(entry => [clean(entry.file), entry]))
  const trees = catalog.filter(entry => (entry as { kind?: string }).kind === "source-tree" && !(entry as { skip?: boolean }).skip).map(entry => clean(entry.file))
  const skipped = catalog.filter(entry => (entry as { skip?: boolean }).skip).map(entry => clean(entry.file))
  const files: string[] = []
  const walk = async (directory: string, depth: number) => {
    if (depth > 6) return
    for (const entry of await readdir(directory, { withFileTypes: true }).catch(() => [])) {
      if (entry.name.startsWith(".")) continue
      const path = join(directory, entry.name)
      const rel = relative(folder, path).split(sep).join("/")
      if (entry.isDirectory()) { if (!trees.includes(rel) && !skipped.includes(rel)) await walk(path, depth + 1) }
      else if (entry.isFile() && LIBRARY_FILES.has(extname(entry.name).toLowerCase()) && rel !== "catalog.json") files.push(rel)
    }
  }
  await walk(folder, 0)
  const used = new Set<string>()
  const unique = (id: string) => { let result = id; while (used.has(result)) result = `${id}-${used.size}`; used.add(result); return result }
  const sources: SourceInput[] = []
  for (const tree of trees.sort()) {
    const entry = described.get(tree)!
    const info = await stat(join(folder, tree)).catch(() => undefined)
    if (!info?.isDirectory()) continue
    const { file: _, kind: __, ...meta } = entry as FolderCatalogEntry & { kind?: string }
    sources.push({ ...meta, id: unique(entry.id ?? slug(basename(tree))), title: entry.title ?? basename(tree).replace(/[_-]+/g, " "), status: entry.status ?? "unknown", kind: "source-tree", path: join(folder, tree), deep: true })
  }
  for (const file of files.sort()) {
    const entry = described.get(file)
    if (entry && (entry as { skip?: boolean }).skip) continue
    const { file: _, ...meta } = entry ?? { file }
    const { kind: _k, skip: _s, ...fileMeta } = meta as FolderCatalogEntry
    sources.push({ ...fileMeta, id: unique(entry?.id ?? slug(basename(file, extname(file)))), title: entry?.title ?? basename(file, extname(file)).replace(/[_-]+/g, " "), status: entry?.status ?? "unknown", kind: "file", path: join(folder, file) })
  }
  return sources
}

export const libraryId = (folder: string) => `lib-${hash(folder).slice(0, 10)}`
/** Unpacks a .tar.gz into a folder with `tar`: the plugin's own bsdtar, or the system's tar when none is given. */
export async function untar(archive: string, into: string, tar = "tar"): Promise<void> { await mkdir(into, { recursive: true }); await run(tar, ["-xzf", archive, "-C", into], { timeout: 300_000 }) }
