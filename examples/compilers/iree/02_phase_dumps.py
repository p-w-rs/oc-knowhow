# env: openxla
# expect-contains: OK
# Shows: the IREE compilation pipeline phase by phase. Compiles one JAX function with
#   iree-compile --compile-to=<phase> for every phase and prints what is new at each boundary
#   (dialects/ops that appear), then shows how --iree-opt-level changes dispatch formation
#   (aggressive fusion), how to print IR after one named pass, and how --compile-from resumes.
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


def model(x, w, b):
    y = x @ w + b
    y = jnp.tanh(y) * y
    return jax.nn.softmax(y, axis=-1)


x = np.ones((4, 8), np.float32)
w = np.ones((8, 16), np.float32)
b = np.zeros((16,), np.float32)
work = tempfile.mkdtemp(prefix="iree02_")
src = os.path.join(work, "model.mlir")
with open(src, "w") as f:
    f.write(jax.jit(model).lower(x, w, b).as_text())

IREE_COMPILE = shutil.which("iree-compile")
TARGET = ["--iree-input-type=stablehlo", "--iree-hal-target-device=local",
          "--iree-hal-local-target-device-backends=llvm-cpu", "--iree-llvmcpu-target-cpu=host"]


def compile_to(phase, extra=(), inp=src):
    out = os.path.join(work, f"{phase}.mlir")
    r = subprocess.run([IREE_COMPILE, inp, *TARGET, f"--compile-to={phase}", "-o", out, *extra],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    with open(out) as f:
        return f.read()


# Phase names come from IREEVMPipelinePhase (compiler/src/iree/compiler/Pipelines/Pipelines.h).
# For each phase: a marker that must appear in the IR after that phase.
PHASES = [
    ("input", "linalg.matmul"),                       # StableHLO -> linalg/arith/tensor + util.func
    ("abi", "hal.tensor.import"),                     # public funcs take !hal.buffer_view
    ("preprocessing", "#hal.device.target<\"local\""),  # target devices materialized as util.global
    ("global-optimization", "linalg.softmax"),        # generalize/raise/propagate (softmax raised)
    ("dispatch-creation", "flow.dispatch.workgroups"),  # fusion groups -> isolated dispatches
    ("flow", "flow.executable"),                      # dispatches outlined into executables
    ("stream", "stream.cmd.execute"),                 # resources, allocation, async scheduling
    ("executable-sources", "hal.interface.binding.subspan"),  # per-target hal.executable.variant
    ("executable-configurations", "translation_info"),  # codegen strategy chosen per dispatch
    ("executable-targets", "llvm.func"),              # codegen done (LLVM dialect for llvm-cpu)
    ("hal", "hal.command_buffer.dispatch"),           # host program in HAL ops; executables serialized
    ("vm", "vm.module"),                              # host program as VM ops (-> bytecode)
]

prev_ops = set()
op_re = re.compile(r"\b((?:util|linalg|flow|stream|hal|vm|iree_tensor_ext|iree_codegen|llvm|tensor|arith)"
                   r"\.[a-z_][a-z0-9_.]*)")
for phase, marker in PHASES:
    ir = compile_to(phase, extra=["--iree-opt-level=O2"])
    assert marker in ir, (phase, marker)
    ops = set(op_re.findall(ir))
    new = sorted(o for o in ops - prev_ops if not o.startswith(("arith.", "tensor.")))
    print(f"--compile-to={phase:<26} {len(ir.splitlines()):4d} lines  new ops: {', '.join(new[:7])}"
          + (" ..." if len(new) > 7 else ""))
    prev_ops |= ops
    if phase == "dispatch-creation":
        n_disp = ir.count("flow.dispatch.workgroups(")
    if phase == "executable-configurations":
        pipes = sorted(set(re.findall(r"pipeline = (#iree_cpu\.pipeline<\w+>)", ir)))
        cfg = re.search(r"lowering_config = (#iree_cpu\.lowering_config<[^>]*>)", ir).group(1)
        print("    codegen pipelines:", pipes)
        print("    e.g. lowering_config:", cfg)
    if phase == "executable-targets":
        print("    workgroup counts:", re.findall(r"hal\.return (%c\d+, %c\d+, %c\d+)", ir))
print("dispatches at O2:", n_disp)
assert n_disp == 2

# Dispatch formation depends on the optimization level: FormDispatchRegions with aggressive fusion
# (default from O2 via --iree-dispatch-creation-opt-level) may fuse a producer into a root through
# its `ins` operands; without it, only through DPS `outs` (inits), so the epilogue goes with the matmul.
def fusion_after_form_dispatch_regions(level):
    r = subprocess.run([IREE_COMPILE, src, *TARGET, f"--iree-opt-level={level}", "-o", os.devnull,
                        "--mlir-print-ir-after=iree-dispatch-creation-form-dispatch-regions"],
                       capture_output=True, text=True, check=True)
    ir = r.stderr  # IR printing goes to stderr
    header = ir.splitlines()[0]
    regions = ir.split("flow.dispatch.region")[1:]
    summary = []
    for reg in regions:
        body = reg.split("flow.return")[0]
        kinds = []
        if "linalg.matmul" in body or '"reduction"]' in body and "mulf" in body:
            kinds.append("matmul")
        if "math.tanh" in body:
            kinds.append("tanh-epilogue")
        if "linalg.softmax" in body:
            kinds.append("softmax")
        summary.append("+".join(kinds))
    return header, summary


for level in ("O0", "O2"):
    header, summary = fusion_after_form_dispatch_regions(level)
    opts = re.search(r"\{(aggressive-fusion=\w+)", header).group(1)
    print(f"{level}: FormDispatchRegionsPass{{{opts} ...}} -> dispatch regions: {summary}")
    assert opts == ("aggressive-fusion=false" if level == "O0" else "aggressive-fusion=true")
    if level == "O0":
        assert summary == ["matmul+tanh-epilogue", "softmax"], summary
    else:
        assert summary == ["matmul", "tanh-epilogue+softmax"], summary

# Resume compilation from a saved phase (e.g. after hand-editing flow IR).
flow_ir = os.path.join(work, "flow.mlir")
vmfb = os.path.join(work, "resumed.vmfb")
subprocess.run([IREE_COMPILE, flow_ir, "--compile-from=flow", *TARGET[1:], "-o", vmfb], check=True)
out = subprocess.run([shutil.which("iree-run-module"), f"--module={vmfb}", "--device=local-sync",
                      "--function=main", "--input=4x8xf32=1", "--input=8x16xf32=1", "--input=16xf32=0"],
                     capture_output=True, text=True, check=True).stdout
print("resumed from flow; result row 0:", out.splitlines()[2][:60])
assert "0.0625" in out  # all logits equal -> uniform softmax over 16 columns
print("OK")
