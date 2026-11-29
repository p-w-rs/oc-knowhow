# env: openxla
# expect-contains: OK
# needs: metal
# Shows: IREE's Metal path on Apple silicon: the metal-spirv target generates SPIR-V, SPIRV-Cross
#   turns it into MSL, and (by default) `xcrun metal`/`metallib` compile MSL into a .metallib that is
#   embedded in the .vmfb. If the Xcode "Metal Toolchain" component is not installed, the default
#   fails at compile time; --iree-metal-compile-to-metallib=false embeds the MSL source instead and
#   the Metal HAL driver compiles it at load time (newLibraryWithSource). Runs on the Mac GPU and
#   compares with the CPU result. Also shows the codegen strategy (SPIR-V pipeline, workgroup size).
# JAX on the CPU gives the reference results: on an NVIDIA GPU, JAX's default float32 matmul precision is reduced
# (TF32-like, ~1e-3 relative error), too loose for these comparisons
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import re
import shutil
import subprocess
import sys
import tempfile

import jax
import jax.numpy as jnp
import numpy as np

import iree.compiler as ireec
import iree.runtime as ireert

if sys.platform != "darwin" or "metal" not in ireert.query_available_drivers():
    print("SKIP: no Metal HAL driver in this runtime (macOS wheels only)")
    sys.exit(0)
assert "metal-spirv" in ireec.query_available_targets()


def model(x, w, b):
    y = x @ w + b
    y = jnp.tanh(y) * y
    return jax.nn.softmax(y, axis=-1)


rng = np.random.default_rng(0)
x = rng.standard_normal((64, 128), dtype=np.float32)
w = rng.standard_normal((128, 256), dtype=np.float32) * 0.1
b = rng.standard_normal((256,), dtype=np.float32)
ref = np.asarray(jax.jit(model)(x, w, b))
work = tempfile.mkdtemp(prefix="iree04_")
src = os.path.join(work, "model.mlir")
with open(src, "w") as f:
    f.write(jax.jit(model).lower(x, w, b).as_text())
IREE_COMPILE = shutil.which("iree-compile")

# 1) Default: try to build a .metallib offline (needs `xcrun metal` and `xcrun metallib`).
r = subprocess.run([IREE_COMPILE, src, "--iree-hal-target-device=metal", "-o",
                    os.path.join(work, "default.vmfb")], capture_output=True, text=True)
if r.returncode == 0:
    print("default compile (offline .metallib) succeeded: Metal Toolchain is installed")
else:
    first = [l for l in r.stderr.splitlines() if "error" in l][:2]
    print("default compile failed (expected without the Xcode Metal Toolchain):")
    for l in first:
        print("   ", l[:150])
    assert "MTLLibrary" in r.stderr or "metal" in r.stderr

# 2) Embed MSL source instead; the runtime compiles it with the Metal framework at load time.
dump = os.path.join(work, "dump")
vmfb = os.path.join(work, "metal.vmfb")
subprocess.run([IREE_COMPILE, src, "-o", vmfb, "--iree-hal-target-device=metal",
                "--iree-metal-compile-to-metallib=false", "--iree-opt-level=O2",
                f"--iree-hal-dump-executable-files-to={dump}"], check=True)
files = sorted(os.listdir(dump))
print("dump:", [f for f in files if f.endswith((".spv", ".metal"))])
assert any(f.endswith(".spv") for f in files) and any(f.endswith(".metal") for f in files)

cfg = "".join(open(os.path.join(dump, f)).read() for f in files if f.startswith("configured_"))
print("SPIR-V codegen strategies:", sorted(set(re.findall(r"spirv_pipeline<(\w+)> workgroup_size = (\[[^\]]*\])", cfg))))
tgt = re.search(r'#iree_gpu\.target<arch = "(\w+)", features = "([^"]*)"', cfg)
print("GPU target:", tgt.group(1), tgt.group(2), "subgroup sizes",
      re.search(r"subgroup_size_choices = (\[[^\]]*\])", cfg).group(1))

msl = open(os.path.join(dump, [f for f in files if f.endswith(".metal")][0])).read()
kernel = re.search(r"kernel void (\w+)\(", msl).group(1)
print("first MSL kernel:", kernel)
assert "#include <metal_stdlib>" in msl

# 3) Run on the GPU with the Python runtime ("metal" driver) and compare with JAX (CPU).
config = ireert.Config("metal")
print("device:", config.device)
ctx = ireert.SystemContext(config=config)
ctx.add_vm_module(ireert.VmModule.mmap(config.vm_instance, vmfb))
out = ctx.modules.jit_model.main(x, w, b).to_host()
err = float(np.max(np.abs(out - ref)))
print(f"metal result vs JAX: max |diff| = {err:.2e}")
np.testing.assert_allclose(out, ref, rtol=1e-4, atol=1e-5)

# Same module through the CLI on the Metal device.
for name, arr in (("x", x), ("w", w), ("b", b), ("ref", ref)):
    np.save(os.path.join(work, f"{name}.npy"), arr)
cli = subprocess.run([shutil.which("iree-run-module"), "--device=metal", f"--module={vmfb}",
                      "--function=main", f"--input=@{work}/x.npy", f"--input=@{work}/w.npy",
                      f"--input=@{work}/b.npy", f"--expected_output=@{work}/ref.npy"],
                     capture_output=True, text=True)
print("iree-run-module --device=metal:", cli.stdout.strip().splitlines()[-1])
assert cli.returncode == 0, cli.stderr
print("OK")
