import { test } from "node:test"
import assert from "node:assert/strict"
import { spawnSync } from "node:child_process"
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { fileURLToPath } from "node:url"

// --remote with stand-in ssh and rsync (nothing leaves this computer): the results stay with the kit on the remote
// machine, and this computer gets a copy of the output only when --work names a folder for it.
// Stand-ins: the remote run prints its examples and the summary; every other ssh and rsync call just succeeds.
const scripts = fileURLToPath(new URL(".", import.meta.url))
const SUMMARY = "1 ok, 0 failed, 0 skipped (linux)"

function files(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir, { recursive: true, withFileTypes: true }).filter(entry => entry.isFile()).map(entry => join(entry.parentPath, entry.name))
}

for (const [script, kind] of [["compiler-examples.mjs", "compilers"], ["jai-examples.mjs", "jai"], ["sel4-examples.mjs", "sel4"]] as const) {
  test(`${script} --remote keeps the results on the remote machine, in the kit`, () => {
    const base = mkdtempSync(join(tmpdir(), "oc-knowhow-remote-"))
    try {
      const bin = join(base, "bin"), data = join(base, "data"), temp = join(base, "tmp")
      for (const dir of [bin, data, temp]) mkdirSync(dir)
      writeFileSync(join(bin, "ssh"), `#!/bin/sh\ncase "$*" in *"examples.mjs --root examples"*) printf 'ok   demo/a (1 s)\\n${SUMMARY}\\n' ;; esac\nexit 0\n`)
      writeFileSync(join(bin, "rsync"), "#!/bin/sh\nexit 0\n")
      for (const tool of ["ssh", "rsync"]) chmodSync(join(bin, tool), 0o755)
      const env = { ...process.env, PATH: `${bin}:${process.env.PATH}`, OC_KNOWHOW_DATA_DIR: data, TMPDIR: temp }
      const run = (...extra: string[]) => spawnSync(process.execPath, [join(scripts, script), "--remote", "box", "--kit", "k", "--skill", "demo", ...extra], { env, encoding: "utf8", timeout: 60_000 })

      const plain = run()
      assert.equal(plain.status, 0, plain.stderr)
      assert.ok(plain.stdout.includes(SUMMARY), "the remote output is shown")
      assert.deepEqual([...files(data), ...files(temp)], [], "nothing is written into this computer's data or temporary folders")
      assert.ok(plain.stdout.includes(`Results are kept on box in ~/oc-validate/${kind}/k/run.`), plain.stdout)

      const copy = join(base, "copy")
      const kept = run("--work", copy)
      assert.equal(kept.status, 0, kept.stderr)
      assert.ok(readFileSync(join(copy, "results-box-demo.txt"), "utf8").includes(SUMMARY), "--work keeps a copy of the output")
      assert.ok(kept.stdout.includes(`A copy of this output: ${join(copy, "results-box-demo.txt")}`), kept.stdout)
      assert.deepEqual([...files(data), ...files(temp)], [])
    } finally { rmSync(base, { recursive: true, force: true }) }
  })
}
