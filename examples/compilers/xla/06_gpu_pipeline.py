# env: openxla
# platforms: linux
# needs: cuda
# timeout: 1200
# expect-contains: OK
# Shows: XLA:GPU through JAX on an NVIDIA GPU, for a bf16 matmul + tanh + softmax. Each configuration runs in a fresh
# process because XLA_FLAGS is read once, when the backend is created:
#   (1) the dump of the GPU module: the final file name (sm_<cc>_gpu_after_optimizations), the GPU pipelines and the
#       passes that changed the module, and the GPU-only files (thunk sequence, autotuning results, target config);
#   (2) code-generator dumps, which need --xla_dump_emitter_re (a regex over emitter names such as "llvm", "ptx",
#       "triton-fusion", "mlir-fusion"): Triton IR per fusion, LLVM IR and the PTX with its header lines;
#   (3) which emitter each fusion got (backend_config "kind": __triton_nested_gemm_fusion, __triton, … or a
#       __cublas$lt$matmul custom call) with the defaults, with autotuning off, and with Triton GEMM disabled;
#   (4) the "autotuner" → "config-assigner" rename, and why disabling that pass breaks Triton fusions;
#   (5) CUDA-graph command buffers after the thunk passes; (6) which PJRT plugin library JAX loaded.
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter

CHILD = r'''
import json
import jax, jax.numpy as jnp
import numpy as np

def f(a, b):
    return jax.nn.softmax(jnp.tanh(a @ b), axis=-1)

ka, kb = jax.random.split(jax.random.key(0))
a = (jax.random.normal(ka, (1024, 512), jnp.float32) * 0.05).astype(jnp.bfloat16)
b = (jax.random.normal(kb, (512, 2048), jnp.float32) * 0.05).astype(jnp.bfloat16)
c = jax.jit(f).lower(a, b).compile()
gpu = np.asarray(c(a, b).block_until_ready(), np.float32)
cpu = jax.devices("cpu")[0]
ref = np.asarray(jax.jit(f)(jax.device_put(a, cpu), jax.device_put(b, cpu)), np.float32)
print(json.dumps({"backend": jax.default_backend(), "device": jax.devices()[0].device_kind,
                  "text": c.as_text(), "maxdiff": float(np.abs(gpu - ref).max())}))
'''


def run(flags="", dump=None, check=True):
    env = dict(os.environ, XLA_PYTHON_CLIENT_PREALLOCATE="false")
    if dump:
        flags = (f"--xla_dump_to={dump} --xla_dump_hlo_as_text --xla_dump_hlo_pass_re=.* "
                 f"--xla_dump_hlo_module_re=jit_f {flags}")
    env["XLA_FLAGS"] = flags.strip()
    r = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, text=True, env=env, timeout=900)
    if r.returncode != 0:
        if check:
            raise SystemExit(f"child failed with XLA_FLAGS={flags!r}:\n{r.stderr[-3000:]}")
        return {"ok": False, "stderr": r.stderr}
    res = json.loads(r.stdout.strip().splitlines()[-1])
    res.update(ok=True, stderr=r.stderr)
    return res


def emitters(text):
    entry = text[text.index("\nENTRY"):]
    fusions = []
    for line in entry.splitlines():
        if " fusion(" in line:
            kind = re.search(r'"kind":"([^"]+)"', line)
            fusions.append(kind[1] if kind else re.search(r"kind=(k\w+)", line)[1])
    calls = re.findall(r'custom_call_target="([^"]+)"', entry)
    return {"fusions": fusions, "custom_calls": calls}


# (1) default compile with a full dump (plus the emitter dumps of (2))
dump = tempfile.mkdtemp(prefix="xla_gpu_dump_")
res = run("--xla_dump_emitter_re=llvm|ptx|triton-fusion", dump=dump)
print(f"backend {res['backend']} on {res['device']}; GPU vs CPU max |diff| {res['maxdiff']:.2e}")
assert res["backend"] == "gpu", res["backend"]
assert res["maxdiff"] < 2e-2, res["maxdiff"]

files = sorted(os.listdir(dump))
final = [f for f in files if f.endswith("gpu_after_optimizations.txt")]
print("final optimized module:", final)
assert len(final) == 1, final
# The dump also holds the CPU reference compile and the small jit modules of jax.random (module_0000 …); keep only
# the files of the GPU compile of f.
gpu_mod = final[0].split(".")[0]
mine = [f for f in files if f.startswith(gpu_mod + ".")]
print(f"files of the GPU module {gpu_mod}: {len(mine)} (the whole dump folder: {len(files)})")
pat = re.compile(r"module_\d+\.jit_f\.(\d{4})\.([^.]+)\.after_([^.]+)(?:\.before_([^.]+))?\.txt$")
steps = sorted((int(m[1]), m[2], m[3]) for f in mine if (m := pat.match(f)))
pipelines = Counter(p for _, p, _ in steps)
print(f"\n{len(steps)} pass snapshots in {len(pipelines)} pipelines: {', '.join(pipelines)}")
changed = [(p, a) for _, p, a in steps if a != "pipeline-start"]
for p, a in changed:
    print(f"  {p:45s} {a}")
names = {a for _, a in changed}
for expected in ("priority-fusion", "config-assigner", "triton-gemm-rewriter", "cublas-gemm-rewriter",
                 "triton-softmax-rewriter", "multi_output_fusion", "rematerialization", "latency-hiding-scheduler"):
    print(f"  pass {expected:28s} {'changed the module' if expected in names else '-'}")
assert {"priority-fusion", "config-assigner"} <= names, names

print("\nGPU-only files of this module:")
for suffix in ("after_spmd_partitioner.txt", "before_config_assignment.txt", "autotune_results.pbtxt",
               "gpu_target_config.pbtxt", "thunk_sequence.txt", "thunk_metadata.txt", "priority_fusion_dump.txt",
               "thunk_sequence_after_thunk_passes.txt"):
    hit = [f for f in mine if f.endswith(suffix)]
    print(f"  {suffix:40s} {'found' if hit else '-'}")

# (2) code-generator dumps (only with --xla_dump_emitter_re)
for label, pattern in [("Triton IR (per fusion)", "*.ttir.txt"), ("LLVM IR", "*.ll"), ("PTX", "*.ptx")]:
    hits = sorted(os.path.basename(p) for p in glob.glob(os.path.join(dump, gpu_mod + "*" + pattern[1:])))
    print(f"  {label:24s} {len(hits):3d} file(s) {[h[len(gpu_mod) + 1:][:70] for h in hits[:3]]}")
ptx = sorted(glob.glob(os.path.join(dump, gpu_mod + "*.ptx")))
if ptx:
    head = [l[:110] for l in open(ptx[0]).read().splitlines()[:40] if l.startswith(("// Fingerprint", "// GpuKernelSpec", ".version", ".target"))]
    print("  first PTX file header:", head)

after = open(os.path.join(dump, final[0])).read()
default = emitters(after)
print("\n(3) emitters with the defaults:", default)
no_autotune = emitters(run("--xla_gpu_autotune_level=0")["text"])
print("    with --xla_gpu_autotune_level=0:", no_autotune)
no_triton = emitters(run("--xla_gpu_enable_triton_gemm=false")["text"])
print("    with --xla_gpu_enable_triton_gemm=false:", no_triton)
assert any("gemm" in k for k in default["fusions"]), f"expected a Triton GEMM fusion: {default}"
assert any("cublas" in k for k in no_triton["custom_calls"]), f"Triton off should leave cuBLASLt: {no_triton}"

# (4) the rename warning; the autotuner (config-assigner) also *assigns* tile configs, so without it Triton fusions
# have none and compilation fails
renamed = run("--xla_disable_hlo_passes=autotuner", check=False)
warning = next((l for l in renamed["stderr"].splitlines() if "renamed to config-assigner" in l), None)
error = next((l for l in renamed["stderr"].splitlines() if "INVALID_ARGUMENT" in l), None)
print("\n(4) --xla_disable_hlo_passes=autotuner:")
print("    warning:", warning.split("] ")[-1].strip() if warning else "-")
print("    result:", "compiles" if renamed["ok"] else (error or "fails").split("INVALID_ARGUMENT: ")[-1][:110])
assert warning

# (5) command buffers: runs of at least xla_gpu_graph_min_graph_size (default 5) eligible thunks become one CUDA graph
def command_buffers(flags):
    d = tempfile.mkdtemp(prefix="xla_gpu_cmdbuf_")
    run(flags, dump=d)
    texts = [open(p).read() for p in glob.glob(os.path.join(d, "*thunk_sequence*.txt"))]
    return any("CommandBuffer" in t for t in texts), len(texts)


for flags in ("", "--xla_gpu_graph_min_graph_size=1"):
    found, n = command_buffers(flags)
    print(f"\n(5) command buffers{' with ' + flags if flags else ' with the defaults'}: "
          f"{'a CommandBufferThunk' if found else 'none'} (in {n} thunk-sequence file(s))")

# (6) the PJRT plugin JAX loaded
import jax_plugins  # noqa: E402

libs = sorted({os.path.relpath(p, d) for d in jax_plugins.__path__
               for p in glob.glob(os.path.join(d, "**", "*.so"), recursive=True)})
print("\n(6) shared libraries under jax_plugins:", [l for l in libs if "pjrt" in l or "plugin" in l][:6])
print("OK")
