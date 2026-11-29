# env: tvm
# expect-contains: OK 01_targets
# Shows: TVM 0.27 Target construction (JSON dicts, tags, tag+overrides, bare kinds), what the per-kind
# canonicalizers add (llvm mtriple/feature.*, cuda arch), host targets, the removed CLI-string form, and which
# backends/codegens/runtimes this installation actually has.
import json

import tvm
from tvm.target import Target

print("tvm", tvm.__version__, "| loaded libs:", sorted(tvm.base._LOADED_LIBS))

# 1. A bare kind name. The llvm canonicalizer fills mtriple from the host when neither mtriple nor mcpu is given
#    (src/target/canonicalizer/llvm/canonicalize.cc). str(target) is JSON.
t = Target("llvm")
print("\n[llvm] str():", str(t))
assert t.kind.name == "llvm" and "mtriple" in t.attrs and "cpu" in t.keys
# Quirk at the pin: on Apple Silicon the host triple is "arm64-apple-darwin...". The A-profile canonicalizer
# tests startswith("aarch64") for AArch64 and startswith("arm") for AArch32 (arm_aprofile.cc IsAArch64/IsAArch32),
# so an "arm64-..." triple is classified as AArch32: feature.is_aarch64 == False. Without mcpu, LLVM's "generic"
# CPU also reports no dotprod/i8mm. Spell the triple as aarch64-... and give mcpu to get real features.
if t.attrs["mtriple"].startswith("arm64"):
    print("[llvm] host triple starts with arm64 -> is_aarch64 =", t.features.is_aarch64)
    assert t.features.is_aarch64 is False
    m1 = Target({"kind": "llvm", "mtriple": "aarch64-apple-macos", "mcpu": "apple-m1"})
    print("[llvm] aarch64-apple-macos + apple-m1 ->", {k: v for k, v in m1.attrs.items() if k.startswith("feature.")})
    assert m1.features.is_aarch64 and m1.features.has_dotprod

# 2. JSON dict for a cross target: Arm A-profile canonicalizer adds feature.* flags from LLVM's CPU tables and
#    the keys arm_cpu/cpu.
arm = Target({"kind": "llvm", "mtriple": "aarch64-linux-gnu", "mcpu": "cortex-a78"})
feats = {k: v for k, v in arm.attrs.items() if k.startswith("feature.")}
print("\n[aarch64] keys:", list(arm.keys), "features:", feats)
assert "arm_cpu" in arm.keys and arm.features.is_aarch64 and arm.features.has_dotprod

# 3. Old CLI-style strings are rejected in 0.27.
try:
    Target("llvm -mcpu=apple-m1")
    raise AssertionError("CLI target strings should be rejected")
except ValueError as err:
    msg = str(err).splitlines()[0]
    print("\n[cli string] ValueError:", msg[:160], "...")
    assert "no longer supported" in msg

# 4. CUDA: without a GPU the canonicalizer warns and defaults arch to sm_50; give arch explicitly when
#    cross-compiling. arch >= 90 from a device gets the 'a' suffix.
cuda_explicit = Target({"kind": "cuda", "arch": "sm_120"})
print("\n[cuda] explicit:", cuda_explicit.attrs["arch"], "| warp:", cuda_explicit.attrs["thread_warp_size"],
      "| max_num_threads:", cuda_explicit.attrs["max_num_threads"])
cuda_guess = Target("cuda")  # without a GPU: logs "Unable to detect CUDA version, default to "-arch=sm_50" instead"
if tvm.cuda().exist:
    local = "sm_" + tvm.cuda().compute_version.replace(".", "")
    print(f"[cuda] arch from this machine's GPU ({local}):", cuda_guess.attrs["arch"])
    # src/backend/cuda/codegen/target_kind.cc: from compute capability 9.0 on, the 'a' (arch-specific) suffix is added
    assert cuda_guess.attrs["arch"] == (local + "a" if int(local[3:]) >= 90 else local)
else:
    print("[cuda] guessed arch on a machine without CUDA:", cuda_guess.attrs["arch"])
    assert cuda_guess.attrs["arch"] == "sm_50"
try:
    Target({"kind": "cuda", "arch": "120"})
    raise AssertionError("bad arch accepted")
except ValueError as err:
    print("[cuda] bad arch ->", str(err).splitlines()[0][:140])

# 5. Tags: plain, and tag + overrides (dict with "tag" and no "kind").
tags = tvm.target.list_tags()
by_prefix = {}
for name in tags:
    by_prefix.setdefault(name.split("/")[0], 0)
    by_prefix[name.split("/")[0]] += 1
print("\n[tags] count by vendor:", dict(sorted(by_prefix.items())))
m2 = Target("apple/m2-gpu")
print("[tags] apple/m2-gpu:", m2.kind.name, dict(m2.attrs), "host:", m2.host.kind.name, m2.host.attrs["mcpu"])
rtx = Target({"tag": "nvidia/geforce-rtx-5060-ti", "max_threads_per_block": 512})
print("[tags] rtx-5060-ti + override:", rtx.attrs["arch"], rtx.attrs["max_threads_per_block"], "tag:", rtx.tag)
assert m2.host.kind.name == "llvm" and rtx.attrs["arch"] == "sm_120" and rtx.attrs["max_threads_per_block"] == 512

# 6. Host targets: Target(device, host) or "host" inside the dict; with_host() returns a copy.
metal = Target({"kind": "metal", "host": {"kind": "llvm", "mtriple": "arm64-apple-macos"}})
print("\n[host] metal defaults:", {k: metal.attrs[k] for k in sorted(metal.attrs)})
print("[host] export():", json.dumps({k: str(v) for k, v in metal.export().items() if k != "host"}))
assert metal.attrs["max_function_args"] == 31 and metal.host.kind.name == "llvm"
assert Target("metal").with_host("llvm").host.kind.name == "llvm"

# 7. Options a kind accepts (the schema used to validate dicts).
print("\n[schema] webgpu options:", sorted(tvm.target.TargetKind.options_from_name("webgpu")))
print("[schema] llvm options:", sorted(tvm.target.TargetKind.options_from_name("llvm")))
try:
    Target({"kind": "llvm", "mcpuu": "x"})
    raise AssertionError("unknown key accepted")
except ValueError as err:
    print("[schema] unknown key ->", str(err).splitlines()[0][:110])

# 8. What this installation can do: codegens ("target.build.<kind>") vs runtimes (device_api.<name>).
print("\n[registry] kinds:", sorted(Target.list_kinds()))
for kind in ["llvm", "c", "cuda", "cuda_host", "nvptx", "metal", "rocm", "vulkan", "opencl", "webgpu", "hexagon", "trn"]:
    has_cg = tvm.get_global_func(f"target.build.{kind}", allow_missing=True) is not None
    print(f"  codegen {kind:9s} {'yes' if has_cg else 'NO'}")
for dev in ["cpu", "metal", "cuda", "opencl", "vulkan", "rocm"]:
    print(f"  runtime {dev:7s} {tvm.runtime.enabled(dev)}")
print("Target.from_device(cpu):", Target.from_device("cpu"))
if tvm.metal().exist:
    print("Target.from_device(metal):", Target.from_device("metal"))
print("\nOK 01_targets")
