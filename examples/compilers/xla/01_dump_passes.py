# env: openxla
# expect-contains: OK
# Shows: XLA_FLAGS dumping (--xla_dump_to, --xla_dump_hlo_as_text, --xla_dump_hlo_pass_re=.*,
# --xla_dump_hlo_module_re), the dump file name grammar, which HLO passes actually changed the module
# (with pass_re=.* only changing passes get a snapshot), and the before/after-optimization HLO.
# XLA:CPU is what this example studies; on a machine with a GPU JAX would pick the GPU (see 06_gpu_pipeline.py)
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import re
import tempfile
from collections import Counter

DUMP = tempfile.mkdtemp(prefix="xla_dump_")
# XLA_FLAGS is parsed once, when the first backend is created: set it before using jax.
os.environ["XLA_FLAGS"] = (
    f"--xla_dump_to={DUMP} --xla_dump_hlo_as_text --xla_dump_hlo_pass_re=.*"
    " --xla_dump_hlo_module_re=jit_gelu_mlp"
)

import jax  # noqa: E402
import jax.numpy as jnp  # noqa: E402


def gelu_mlp(x, w, b):
    h = jnp.dot(x, w) + b
    return 0.5 * h * (1.0 + jnp.tanh(0.79788456 * (h + 0.044715 * h**3)))


def hlo_body(text: str) -> str:
    """Drop the FileNames/FunctionNames/FileLocations/StackFrames tables at the top of new dumps."""
    head, _, rest = text.partition("\n\n")
    i = rest.find("\n%") if rest.startswith("FileNames") else -1
    if i < 0:
        i = rest.find("\nENTRY") if rest.startswith("FileNames") else 0
    return head + "\n" + rest[i:]


x = jnp.ones((64, 128), jnp.float32)
w = jnp.ones((128, 256), jnp.float32) * 0.01
b = jnp.zeros((256,), jnp.float32)
out = jax.jit(gelu_mlp)(x, w, b).block_until_ready()
assert out.shape == (64, 256)

files = sorted(os.listdir(DUMP))
mods = sorted({f.split(".")[0] for f in files if f.startswith("module_")})
print(f"dump dir {DUMP}: {len(files)} files, modules {mods}")
assert len(mods) == 1, "--xla_dump_hlo_module_re restricts the dump to matching module names"

# module_<id>.<name>.<step>.<pipeline>.after_<pass>.before_<next pass>.txt  (xla/service/dump.cc)
pat = re.compile(r"module_\d+\.jit_gelu_mlp\.(\d{4})\.([^.]+)\.after_([^.]+)(?:\.before_([^.]+))?\.txt$")
steps = sorted((int(m[1]), m[2], m[3]) for f in files if (m := pat.match(f)))
print(f"\n{len(steps)} snapshots: every pipeline dumps 'after_pipeline-start', then only passes that changed HLO")
for idx, pipeline, after in steps:
    if after != "pipeline-start":
        print(f"  step {idx:04d}  pipeline={pipeline:42s} pass={after}")
changed_passes = [a for _, _, a in steps if a != "pipeline-start"]
print("pipelines seen:", ", ".join(Counter(p for _, p, _ in steps)))

for suffix in ("before_optimizations.txt", "cpu_after_optimizations.txt",
               "cpu_after_optimizations-buffer-assignment.txt",
               "cpu_after_optimizations-memory-usage-report.txt", "debug_options"):
    hit = [f for f in files if f.endswith(suffix)]
    print(f"  {suffix:50s} {'found' if hit else 'MISSING'}")
    assert hit, suffix
print("  object files:", [f for f in files if ".obj-file." in f])

read = lambda suffix: open(os.path.join(DUMP, next(f for f in files if f.endswith(suffix)))).read()
before, after = read(".before_optimizations.txt"), read(".cpu_after_optimizations.txt")
print("\n--- before_optimizations (HLO converted from JAX's StableHLO; no layouts chosen yet, no fusion) ---")
print(hlo_body(before)[:1500])
print("--- cpu_after_optimizations (scheduled; layouts {1,0}; fusions; backend_config) ---")
print(hlo_body(after)[-1800:])

assert "is_scheduled=true" in after and "is_scheduled=true" not in before
assert " fusion(" in after and " fusion(" not in before
assert {"layout-assignment", "fusion", "copy-insertion"} <= set(changed_passes), changed_passes
print("OK: pass names above come straight from the dump file names")
