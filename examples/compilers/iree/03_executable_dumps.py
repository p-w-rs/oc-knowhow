# env: openxla
# expect-contains: OK
# Shows: what the llvm-cpu backend produces for each dispatch and how to get at it:
#   --iree-hal-dump-executable-files-to=DIR writes, per executable, the source (flow->hal) listing,
#   the "configured" listing (translation_info / lowering_config chosen), a standalone benchmark
#   module, the LLVM IR at three points (.codegen/.linked/.optimized .ll/.bc), the object (.o),
#   the assembly (.s) and the final embedded-ELF (.so). Then benchmarks one dispatch in isolation
#   (compile the *_benchmark.mlir, run iree-benchmark-module) and the whole function.
# JAX on the CPU gives the reference results: on an NVIDIA GPU, JAX's default float32 matmul precision is reduced
# (TF32-like, ~1e-3 relative error), too loose for these comparisons
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import glob
import re
import shutil
import subprocess
import tempfile

import jax
import jax.numpy as jnp
import numpy as np


def model(x, w, b):
    y = x @ w + b
    y = jnp.tanh(y) * y
    return jax.nn.softmax(y, axis=-1)


x = np.ones((4, 8), np.float32)
w = np.ones((8, 16), np.float32)
b = np.zeros((16,), np.float32)
work = tempfile.mkdtemp(prefix="iree03_")
src = os.path.join(work, "model.mlir")
with open(src, "w") as f:
    f.write(jax.jit(model).lower(x, w, b).as_text())

dump = os.path.join(work, "dump")
vmfb = os.path.join(work, "model.vmfb")
subprocess.run([shutil.which("iree-compile"), src, "-o", vmfb,
                "--iree-hal-target-device=local", "--iree-hal-local-target-device-backends=llvm-cpu",
                "--iree-llvmcpu-target-cpu=host", "--iree-opt-level=O2",
                f"--iree-hal-dump-executable-files-to={dump}"], check=True)

files = sorted(os.listdir(dump))
print(f"{len(files)} files in the dump dir:")
for f in files:
    print(f"  {os.path.getsize(os.path.join(dump, f)):7d}  {f}")

# Which flag wrote which file (all set at once by the meta flag):
#   --iree-hal-dump-executable-sources-to        <module>_<executable>.mlir          (after MaterializeInterfaces)
#   --iree-hal-dump-executable-configurations-to configured_<module>_<executable>.mlir (after ConfigureExecutables)
#   --iree-hal-dump-executable-benchmarks-to     <module>_<executable>_<variant>_benchmark.mlir
#   --iree-hal-dump-executable-intermediates-to  .codegen/.linked/.optimized .ll+.bc, .o, .s
#   --iree-hal-dump-executable-binaries-to       .so (the embedded ELF that goes into the .vmfb)
kinds = {
    "sources": [f for f in files if re.fullmatch(r"jit_model_main_dispatch_\d+\.mlir", f)],
    "configured": [f for f in files if f.startswith("configured_")],
    "benchmarks": [f for f in files if f.endswith("_benchmark.mlir")],
    "llvm_ir": [f for f in files if f.endswith(".ll")],
    "asm": [f for f in files if f.endswith(".s")],
    "binary": [f for f in files if f.endswith(".so")],
}
for k, v in kinds.items():
    assert v, (k, files)
assert {re.search(r"\.(codegen|linked|optimized)\.ll$", f).group(1) for f in kinds["llvm_ir"]} == \
    {"codegen", "linked", "optimized"}

# The configured listing records the codegen strategy chosen by LLVMCPUSelectLoweringStrategy.
cfg = open(os.path.join(dump, kinds["configured"][0])).read()
print("translation_info:", re.search(r"translation_info = (#iree_codegen\.translation_info<[^\n]*?>)\}", cfg).group(1))

# The optimized LLVM IR: one function per dispatch plus the library query entry point.
ll = open(os.path.join(dump, [f for f in kinds["llvm_ir"] if ".optimized." in f][0])).read()
defs = re.findall(r"^define [^@]*@(\w+)", ll, re.M)
print("optimized.ll defines:", [d for d in defs if d.startswith(("main_", "iree_hal_executable_library_query"))])
assert "iree_hal_executable_library_query" in defs  # the embedded-ELF ABI entry point
assert any(d.startswith("main_dispatch_0") for d in defs)

# Assembly for the matmul dispatch: on Apple silicon expect NEON fmla on 4 x f32 lanes.
asm = open(os.path.join(dump, kinds["asm"][0])).read()
body = asm.split("main_dispatch_0_matmul_like_4x16x8_f32:")[1].split(".Lfunc_end")[0]
fmla = [l.strip() for l in body.splitlines() if "fmla" in l]
print(f"matmul dispatch asm: {len(fmla)} fmla instructions, e.g. {fmla[:2]}")
if os.uname().machine == "arm64":
    assert fmla, "expected NEON fmla in the arm64 matmul dispatch"

# Benchmark one dispatch in isolation: the dumped benchmark module is a complete program whose
# exported function runs the dispatch N times on zero-filled buffers.
bench_src = os.path.join(dump, [f for f in kinds["benchmarks"] if "dispatch_0" in f][0])
bench_vmfb = os.path.join(work, "bench0.vmfb")
subprocess.run([shutil.which("iree-compile"), bench_src, "-o", bench_vmfb], check=True)
r = subprocess.run([shutil.which("iree-benchmark-module"), f"--module={bench_vmfb}", "--device=local-task",
                    "--batch_size=100", "--benchmark_min_time=0.05s"],
                   capture_output=True, text=True, check=True)
line = [l for l in r.stdout.splitlines() if l.startswith("BM_")][0]
print("dispatch benchmark:", re.sub(r"\s+", " ", line)[:140])

# Benchmark the whole exported function.
r = subprocess.run([shutil.which("iree-benchmark-module"), f"--module={vmfb}", "--device=local-task",
                    "--function=main", "--input=4x8xf32=1", "--input=8x16xf32=1", "--input=16xf32=0",
                    "--benchmark_min_time=0.05s"], capture_output=True, text=True, check=True)
line = [l for l in r.stdout.splitlines() if l.startswith("BM_main")][0]
print("function benchmark:", re.sub(r"\s+", " ", line))
print("OK")
