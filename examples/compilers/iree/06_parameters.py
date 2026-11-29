# env: openxla
# expect-contains: OK
# Shows: IREE "parameters" (externalized weights).
#   (a) A JAX 0.12 gotcha first: jit(f).lower() hoists closed-over arrays larger than
#       jax_embedded_constants_max_bytes (default 1024) into extra *arguments* tagged
#       {jax.const = true}; compiled with IREE as-is, main() then expects the weights as inputs.
#       Raise the limit (or use jax.export, which embeds them) to get dense constants in the IR.
#   (b) iree-compile --iree-parameter-export=<scope>=<file>.irpa moves constant-initialized
#       util.globals above --iree-parameter-export-minimum-size out of the .vmfb into an IREE
#       Parameter Archive; the globals become #flow.parameter.named<"scope"::"key"> and are loaded
#       at init time through the io_parameters VM module. Second gotcha: the ExportParameters pass
#       (end of global optimization) only looks at util.global ops, while frontend weights arrive
#       as inline arith.constant tensors (outlined to globals only later, in the flow phase), so
#       nothing is exported unless constants are outlined first:
#       --iree-preprocessing-pass-pipeline="builtin.module(iree-flow-outline-constants)".
#   (c) Run with iree-run-module --parameters=scope=file.irpa and from Python with
#       ParameterIndex + create_io_parameters_module; swap weights without recompiling.
# JAX on the CPU gives the reference results: on an NVIDIA GPU, JAX's default float32 matmul precision is reduced
# (TF32-like, ~1e-3 relative error), too loose for these comparisons
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import re
import shutil
import subprocess
import tempfile

import jax
import jax.numpy as jnp
import numpy as np

import iree.runtime as ireert

rng = np.random.default_rng(0)
W1 = rng.standard_normal((256, 512), dtype=np.float32) * 0.05  # 512 KiB
W2 = rng.standard_normal((512, 64), dtype=np.float32) * 0.05   # 128 KiB


def mlp(x):  # weights are closed over -> become stablehlo.constant in the IR
    return jnp.maximum(x @ W1, 0.0) @ W2


x = rng.standard_normal((8, 256), dtype=np.float32)
ref = np.asarray(jax.jit(mlp)(x))
work = tempfile.mkdtemp(prefix="iree06_")
src = os.path.join(work, "mlp.mlir")

# (a) default JAX 0.12 lowering: the two weight matrices become leading arguments.
hoisted = jax.jit(mlp).lower(x).as_text()
sig = re.search(r"func\.func public @main\(([^)]*)\)", hoisted).group(1)
print("default lowering, main args:", re.sub(r"%arg\d+: ", "", sig))
assert hoisted.count("jax.const = true") == 2
# Embed them instead (jax.export also embeds them).
jax.config.update("jax_embedded_constants_max_bytes", 1 << 30)
text = jax.jit(mlp).lower(x).as_text()
assert "jax.const" not in text
with open(src, "w") as f:
    f.write(text)
print("with jax_embedded_constants_max_bytes raised:",
      len(re.findall(r"stablehlo\.constant dense<\"0x", text)), "large dense constants inline,",
      f"{len(text) // 1024} KiB of MLIR text")

IREE_COMPILE = shutil.which("iree-compile")
TARGET = ["--iree-hal-target-device=local", "--iree-hal-local-target-device-backends=llvm-cpu",
          "--iree-llvmcpu-target-cpu=host"]

# Baseline: weights embedded in the module.
inline_vmfb = os.path.join(work, "inline.vmfb")
subprocess.run([IREE_COMPILE, src, *TARGET, "-o", inline_vmfb], check=True)

EXPORT = ["--iree-parameter-export-minimum-size=65536"]
OUTLINE = ["--iree-preprocessing-pass-pipeline=builtin.module(iree-flow-outline-constants)"]

# Without outlining, nothing is exported (the constants are not util.globals yet).
irpa0 = os.path.join(work, "nothing.irpa")
subprocess.run([IREE_COMPILE, src, *TARGET, "-o", os.devnull, f"--iree-parameter-export=model={irpa0}",
                *EXPORT], check=True)
print("export without outlining constants -> archive written:", os.path.exists(irpa0))
assert not os.path.exists(irpa0)

# Outline constants to globals first, then export every one >= 64 KiB under scope "model".
irpa = os.path.join(work, "weights.irpa")
param_vmfb = os.path.join(work, "params.vmfb")
subprocess.run([IREE_COMPILE, src, *TARGET, *OUTLINE, "-o", param_vmfb,
                f"--iree-parameter-export=model={irpa}", *EXPORT], check=True)
print(f"inline .vmfb {os.path.getsize(inline_vmfb):8d} bytes")
print(f"param  .vmfb {os.path.getsize(param_vmfb):8d} bytes + .irpa {os.path.getsize(irpa)} bytes")
assert os.path.getsize(param_vmfb) < os.path.getsize(inline_vmfb) / 4

# What the compiler did: globals backed by named parameters (look right after global optimization).
gopt = subprocess.run([IREE_COMPILE, src, *TARGET, *OUTLINE, "--compile-to=global-optimization",
                       f"--iree-parameter-export=model={os.path.join(work, 'tmp.irpa')}", *EXPORT],
                      capture_output=True, text=True, check=True).stdout
params = re.findall(r'util\.global private @(\w+) [^\n]*= #flow\.parameter\.named<"model"::"([^"]+)">', gopt)
print("globals now initialized from parameters:", params)
assert len(params) == 2

# Inspect the archive.
dump = subprocess.run([shutil.which("iree-dump-parameters"), f"--parameters=model={irpa}"],
                      capture_output=True, text=True, check=True).stdout
print("\n".join("  " + l for l in dump.strip().splitlines()[-4:]))

# Run with the CLI: the scope given on --parameters must match the one compiled in.
np.save(os.path.join(work, "x.npy"), x)
np.save(os.path.join(work, "ref.npy"), ref)
run = subprocess.run([shutil.which("iree-run-module"), f"--module={param_vmfb}", "--device=local-task",
                      f"--parameters=model={irpa}", "--function=main", f"--input=@{work}/x.npy",
                      f"--expected_output=@{work}/ref.npy"], capture_output=True, text=True)
print("iree-run-module with --parameters:", run.stdout.strip().splitlines()[-1])
assert run.returncode == 0, run.stderr

# Without the parameters the module fails during initialization (__init loads the globals).
bad = subprocess.run([shutil.which("iree-run-module"), f"--module={param_vmfb}", "--device=local-task",
                      "--function=main", f"--input=@{work}/x.npy"], capture_output=True, text=True)
err = next((l for l in bad.stderr.splitlines() if "NOT_FOUND" in l or "parameter" in l.lower()
            or "io_parameters" in l), bad.stderr.strip().splitlines()[-1] if bad.stderr else "")
print("without --parameters: rc", bad.returncode, "->", err.strip()[:150])
assert bad.returncode != 0

# Python: load the archive into a ParameterIndex and expose it as the io_parameters VM module.
config = ireert.Config("local-task")
index = ireert.ParameterIndex()
index.load(irpa)
print("index keys:", [k for k, _ in index.items()])
param_module = ireert.create_io_parameters_module(config.vm_instance, index.create_provider(scope="model"))
modules = ireert.load_vm_modules(
    param_module,
    ireert.create_hal_module(config.vm_instance, config.device),
    ireert.VmModule.mmap(config.vm_instance, param_vmfb),
    config=config)
out = modules[-1].main(x).to_host()
np.testing.assert_allclose(out, ref, rtol=1e-4, atol=1e-5)
print("python runtime with io_parameters module: matches JAX")

# Swap in different weights without recompiling: build a new archive with the same keys.
keys = [k for k, _ in index.items()]
new_index = ireert.ParameterIndex()
for k, entry in index.items():
    arr = ireert.parameter_index_entry_as_numpy_flat_ndarray(entry)
    new_index.add_buffer(k, (np.zeros_like(arr)).tobytes())
zero_irpa = os.path.join(work, "zeros.irpa")
new_index.create_archive_file(zero_irpa)
run0 = subprocess.run([shutil.which("iree-run-module"), f"--module={param_vmfb}", "--device=local-task",
                       f"--parameters=model={zero_irpa}", "--function=main", f"--input=@{work}/x.npy"],
                      capture_output=True, text=True, check=True).stdout
print("same module, zeroed weights:", run0.strip().splitlines()[2][:50], "...")
assert re.search(r"8x64xf32=\[0 0 0", run0)
print("OK")
