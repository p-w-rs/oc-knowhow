# env: openxla
# expect-contains: OK
# Shows: JAX -> StableHLO text -> iree-compile (llvm-cpu) -> .vmfb, then running it three ways:
#   (1) iree.runtime Python API, (2) the iree-run-module CLI, (3) inspecting the module with
#   iree-dump-module and as a ZIP (the .vmfb is a FlatBuffer wrapped in a "polyglot" zip).
# JAX on the CPU gives the reference results: on an NVIDIA GPU, JAX's default float32 matmul precision is reduced
# (TF32-like, ~1e-3 relative error), too loose for these comparisons
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

import jax
import jax.numpy as jnp
import numpy as np

import iree.compiler as ireec
import iree.compiler.version  # not imported by `import iree.compiler`
import iree.runtime as ireert
import iree.runtime.version  # same: must be imported explicitly

print("iree compiler", ireec.version.VERSION, ireec.version.REVISIONS)
print("iree runtime ", ireert.version.VERSION)


def model(x, w, b):
    # matmul + bias + gelu-ish + row softmax: enough to get several dispatches
    y = x @ w + b
    y = jnp.tanh(y) * y
    return jax.nn.softmax(y, axis=-1)


rng = np.random.default_rng(0)
x = rng.standard_normal((4, 8), dtype=np.float32)
w = rng.standard_normal((8, 16), dtype=np.float32)
b = rng.standard_normal((16,), dtype=np.float32)
ref = np.asarray(jax.jit(model)(x, w, b))

stablehlo = jax.jit(model).lower(x, w, b).as_text()  # StableHLO MLIR text
assert "stablehlo.dot_general" in stablehlo

work = tempfile.mkdtemp(prefix="iree01_")
src = os.path.join(work, "model.mlir")
with open(src, "w") as f:
    f.write(stablehlo)

# --- (A) Python compiler API (legacy-style flag --iree-hal-target-backends under the hood) ---
vmfb_a = ireec.compile_str(
    stablehlo,
    target_backends=["llvm-cpu"],
    input_type="stablehlo",
    extra_args=["--iree-llvmcpu-target-cpu=host"],
)
print(f"compile_str -> {len(vmfb_a)} bytes, magic {vmfb_a[:4]!r}")

# --- (B) iree-compile CLI with the current device-centric flags ---
iree_compile = shutil.which("iree-compile")
vmfb_path = os.path.join(work, "model_cpu.vmfb")
cmd = [
    iree_compile, src, "-o", vmfb_path,
    "--iree-input-type=stablehlo",
    "--iree-hal-target-device=local",
    "--iree-hal-local-target-device-backends=llvm-cpu",
    "--iree-llvmcpu-target-cpu=host",
    "--iree-opt-level=O2",
]
subprocess.run(cmd, check=True)
print("iree-compile CLI ->", os.path.getsize(vmfb_path), "bytes")

# --- (1) Run with the Python runtime ---
config = ireert.Config("local-task")  # multithreaded CPU driver; "local-sync" = inline, single thread
ctx = ireert.SystemContext(config=config)
vm_module = ireert.VmModule.mmap(config.vm_instance, vmfb_path)
ctx.add_vm_module(vm_module)
print("module:", vm_module)  # exported functions incl. __init
main = ctx.modules[vm_module.name]["main"]
print("reflection:", main.vm_function.reflection)
out = main(x, w, b)  # numpy in, DeviceArray out
got = out.to_host()
np.testing.assert_allclose(got, ref, rtol=1e-5, atol=1e-6)
print("python runtime result matches JAX, max |diff| =", float(np.max(np.abs(got - ref))))

# Same thing with the convenience loader on the compile_str bytes.
bound = ireert.load_vm_flatbuffer(vmfb_a, driver="local-sync")
np.testing.assert_allclose(bound.main(x, w, b).to_host(), ref, rtol=1e-5, atol=1e-6)
print("load_vm_flatbuffer(local-sync) result matches JAX")

# --- (2) Run with the CLI; inputs as .npy files, expected output checked by the tool itself ---
for name, arr in (("x", x), ("w", w), ("b", b), ("ref", ref)):
    np.save(os.path.join(work, f"{name}.npy"), arr)
run = subprocess.run(
    [shutil.which("iree-run-module"), "--device=local-task", f"--module={vmfb_path}",
     "--function=main",
     f"--input=@{work}/x.npy", f"--input=@{work}/w.npy", f"--input=@{work}/b.npy",
     f"--expected_output=@{work}/ref.npy"],
    capture_output=True, text=True)
print("iree-run-module rc", run.returncode)
print("\n".join(run.stdout.strip().splitlines()[:6]))
assert run.returncode == 0, run.stderr
assert "[SUCCESS]" in run.stdout

# Text inputs work too: "<shape>x<type>=<values>"
run2 = subprocess.run(
    [shutil.which("iree-run-module"), "--device=local-sync", f"--module={vmfb_path}",
     "--function=main",
     "--input=4x8xf32=" + " ".join(map(str, x.ravel().tolist())),
     "--input=8x16xf32=" + " ".join(map(str, w.ravel().tolist())),
     "--input=16xf32=" + " ".join(map(str, b.ravel().tolist()))],
    capture_output=True, text=True, check=True)
lines = run2.stdout.strip().splitlines()
print("text-input run:", [l[:60] for l in lines[:3]])
assert lines[0] == "EXEC @main" and lines[1].startswith("result[0]: hal.buffer_view")
assert lines[2].startswith("4x16xf32=")

# --- (3) Inspect the module ---
dump = subprocess.run([shutil.which("iree-dump-module"), vmfb_path],
                      capture_output=True, text=True, check=True).stdout
keep = re.compile(r"^\s*(Module Dependencies|hal, version|Exported Functions|\[\s*\d+\] main\(|"
                  r"\[\s*\d+\] __init|iree\.abi\.declaration|\.rodata\[|FlatBuffer:|Bytecode:)")
for line in dump.splitlines():
    if keep.search(line):
        print("  dump:", line.strip()[:120])
# The dispatch names the compiler chose survive as rodata strings (one per executable export).
dispatches = sorted(set(re.findall(r"`(main_dispatch_\d+_[A-Za-z0-9_]+)", dump)))
print("dispatch exports:", dispatches)
assert len(dispatches) >= 2, dispatches  # matmul(+bias+tanh*y fused) and softmax
assert "embedded-elf-arm_64" in dump or "embedded-elf-x86_64" in dump

assert zipfile.is_zipfile(vmfb_path)
with zipfile.ZipFile(vmfb_path) as z:
    names = z.namelist()
print("zip view of the .vmfb:", names)
assert "module.fb" in names and any(n.endswith(".so") for n in names), names
print("OK")
