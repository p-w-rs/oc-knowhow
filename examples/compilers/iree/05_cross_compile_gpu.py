# env: openxla
# expect-contains: OK
# Shows: cross-compiling one model for GPUs that are not present: CUDA (sm_120, Blackwell RTX PRO),
#   ROCm (gfx942, MI300) and Vulkan SPIR-V, dumping the device code (PTX, AMDGPU asm/HSACO, SPIR-V).
#   Compilation needs only the compiler target plugin, not the GPU or its driver. The macOS
#   iree-base-compiler wheel is built without the CUDA and ROCm targets (compiler/setup.py uses
#   IREE_TARGET_BACKEND_CUDA/ROCM=OFF unless the build sets them; the Linux release build turns
#   them on), so on the Mac those parts print SKIP with the compiler's own error message.
#   Hopper and datacenter Blackwell (sm_90, sm_100) are not IREE 3.14 targets: compiling for them fails.
#   Then, on a machine with an NVIDIA or AMD GPU, it compiles the model again for that GPU's own architecture,
#   runs it (CUDA, Vulkan, HIP) and compares with JAX.
# JAX on the CPU gives the reference results: on an NVIDIA GPU, JAX's default float32 matmul precision is reduced
# (TF32-like, ~1e-3 relative error), too loose for these comparisons
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import ctypes
import glob
import re
import shutil
import subprocess
import tempfile

import jax
import jax.numpy as jnp
import numpy as np

import iree.compiler as ireec
import iree.runtime as ireert


def model(x, w, b):
    y = x @ w + b
    y = jnp.tanh(y) * y
    return jax.nn.softmax(y, axis=-1)


rng = np.random.default_rng(0)
x = rng.standard_normal((64, 128), dtype=np.float32)
w = rng.standard_normal((128, 256), dtype=np.float32) * 0.1
b = rng.standard_normal((256,), dtype=np.float32)
ref = np.asarray(jax.jit(model)(x, w, b))
work = tempfile.mkdtemp(prefix="iree05_")
src = os.path.join(work, "model.mlir")
with open(src, "w") as f:
    f.write(jax.jit(model).lower(x, w, b).as_text())

IREE_COMPILE = shutil.which("iree-compile")
backends = ireec.query_available_targets()
drivers = ireert.query_available_drivers()
print("compiler target backends:", backends)
print("runtime HAL drivers:     ", drivers)

# name, required backend, device flags, file suffixes we expect in the dump
CONFIGS = [
    ("cuda-sm_120", "cuda",
     ["--iree-hal-target-device=cuda", "--iree-cuda-target=sm_120"], (".ptx",)),
    ("rocm-gfx942", "rocm",
     ["--iree-hal-target-device=hip", "--iree-rocm-target=gfx942"], (".hsaco", ".rocmasm")),
    # Vulkan accepts the same arch names (sm_*, gfx*, rdna3, ...) and builds a SPIR-V target env
    # from them; the default target is the conservative vp_android_baseline_2022 profile.
    ("vulkan-sm_120", "vulkan-spirv",
     ["--iree-hal-target-device=vulkan", "--iree-vulkan-target=sm_120"], (".spv",)),
]

compiled = 0
for name, backend, flags, suffixes in CONFIGS:
    dump = os.path.join(work, f"dump_{name}")
    vmfb = os.path.join(work, f"{name}.vmfb")
    r = subprocess.run([IREE_COMPILE, src, "-o", vmfb, "--iree-opt-level=O2", *flags,
                        f"--iree-hal-dump-executable-files-to={dump}"],
                       capture_output=True, text=True)
    if backend not in backends:
        msg = next((l for l in r.stderr.splitlines() if "error" in l or "Unknown" in l), r.stderr)
        print(f"[{name}] SKIP: target '{backend}' not in this compiler build -> {msg.strip()[:160]}")
        assert r.returncode != 0
        continue
    assert r.returncode == 0, r.stderr[-3000:]
    compiled += 1
    files = sorted(os.listdir(dump))
    hits = [f for f in files if f.endswith(suffixes)]
    print(f"[{name}] compiled {os.path.getsize(vmfb)} bytes; device code files: {hits}")
    assert hits, files
    cfg = "".join(open(os.path.join(dump, f)).read() for f in files if f.startswith("configured_"))
    print(f"    strategies: {sorted(set(re.findall(r'pipeline = (#iree_gpu\.[a-z_]*pipeline<\w+>|#iree_codegen[^,]*)', cfg)))[:4]}")
    if name.startswith("cuda"):
        ptx = open(os.path.join(dump, [f for f in hits if f.endswith('.ptx')][0])).read()
        print("    PTX header:", [l for l in ptx.splitlines() if l.startswith((".version", ".target"))])
        assert ".target sm_120" in ptx
    if name.startswith("rocm"):
        asm = [f for f in files if f.endswith(".rocmasm")]
        if asm:
            text = open(os.path.join(dump, asm[0])).read()
            print("    amdgcn target line:", next((l.strip() for l in text.splitlines() if "amdgcn" in l), "?")[:100])

assert compiled >= 1  # vulkan-spirv is in every release compiler wheel

# Hopper (sm_90) and datacenter Blackwell (sm_100, sm_103) have no entry in KnownTargets.cpp, so the CUDA target attaches
# no #iree_gpu.target and configuration fails; sm_80, sm_86, sm_87, sm_89, sm_120 and sm_121 work.
if "cuda" in backends:
    r = subprocess.run([IREE_COMPILE, src, "-o", os.path.join(work, "sm_90a.vmfb"),
                        "--iree-hal-target-device=cuda", "--iree-cuda-target=sm_90a"], capture_output=True, text=True)
    err = next((l.split("error: ", 1)[1] for l in r.stderr.splitlines() if "error: " in l), r.stderr.strip())
    print(f"[cuda-sm_90a] exit {r.returncode}: {err[:90]}")
    assert r.returncode != 0 and "missing GPU target" in r.stderr


# ---- the GPUs of this machine: compile for their own architecture, run, compare with JAX on the CPU
def local_nvidia_archs():
    """sm_XY of each CUDA device, read through the driver library (absent: no NVIDIA driver here)."""
    try:
        cu = ctypes.CDLL("libcuda.so.1")
    except OSError:
        return []
    n = ctypes.c_int()
    if cu.cuInit(0) != 0 or cu.cuDeviceGetCount(ctypes.byref(n)) != 0:
        return []
    archs = []
    for i in range(n.value):
        dev, major, minor = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        cu.cuDeviceGet(ctypes.byref(dev), i)
        cu.cuDeviceGetAttribute(ctypes.byref(major), 75, dev)  # CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR
        cu.cuDeviceGetAttribute(ctypes.byref(minor), 76, dev)  # CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR
        archs.append(f"sm_{major.value}{minor.value}")
    return archs


def local_amd_archs():
    """gfx names of the AMD GPUs that the amdgpu kernel driver (KFD) exposes."""
    archs = set()
    for props in glob.glob("/sys/class/kfd/kfd/topology/nodes/*/properties"):
        try:  # a container may only read its own GPUs' nodes: the others raise PermissionError
            with open(props) as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for line in lines:
            key, _, value = line.partition(" ")
            if key == "gfx_target_version" and int(value) > 0:  # 0 on CPU nodes; 90402 = gfx942, 90010 = gfx90a
                v = int(value)
                archs.add(f"gfx{v // 10000}{(v // 100) % 100:x}{v % 100:x}")
    return sorted(archs)


def compile_for(name, flags):
    vmfb = os.path.join(work, f"local-{name}.vmfb")
    r = subprocess.run([IREE_COMPILE, src, "-o", vmfb, "--iree-opt-level=O2", *flags], capture_output=True, text=True)
    return vmfb, r


def run_python(driver, vmfb):
    config = ireert.Config(driver)
    ctx = ireert.SystemContext(config=config)
    ctx.add_vm_module(ireert.VmModule.mmap(config.vm_instance, vmfb))
    out = ctx.modules.jit_model.main(x, w, b).to_host()
    np.testing.assert_allclose(out, ref, rtol=1e-4, atol=1e-5)
    return np.max(np.abs(out - ref))


nv, amd = local_nvidia_archs(), local_amd_archs()
print(f"\nGPUs on this machine: NVIDIA {nv or 'none'}; AMD {amd or 'none'}")
if nv and "cuda" in backends and "cuda" in drivers:
    arch = nv[0]
    vmfb, r = compile_for("cuda", ["--iree-hal-target-device=cuda", f"--iree-cuda-target={arch}"])
    if r.returncode and "missing GPU target" in r.stderr:
        # not an IREE target (see above): PTX for Ampere runs on every later GPU (the driver JIT-compiles it)
        print(f"[cuda {arch}] not an IREE target; compiling for sm_80 instead")
        arch = "sm_80"
        vmfb, r = compile_for("cuda", ["--iree-hal-target-device=cuda", f"--iree-cuda-target={arch}"])
    assert r.returncode == 0, r.stderr[-3000:]
    print(f"[cuda {arch}] run on cuda: matches JAX (max |diff| {run_python('cuda', vmfb):.1e})")

    # Vulkan: a machine can have several Vulkan devices (integrated GPU, NVIDIA, Mesa's llvmpipe); the NVIDIA one has
    # the same UUID as its cuda:// device. Run with the command-line tool: the Python runtime's to_host() on Vulkan
    # imports a NumPy array that is not page aligned, which the driver refuses ("does not satisfy Vulkan
    # minImportedHostPointerAlignment 4096").
    if "vulkan-spirv" in backends and "vulkan" in drivers:
        listing = subprocess.run([shutil.which("iree-run-module"), "--list_devices"], capture_output=True, text=True).stdout
        cuda_ids = [l.split("cuda://GPU-")[1].replace("-", "").lower() for l in listing.split() if l.startswith("cuda://GPU-")]
        vk = [l for l in listing.split() if l.startswith("vulkan://GPU-") and l.split("GPU-")[1].lower() in cuda_ids]
        print(f"vulkan devices: {sum(l.startswith('vulkan://') for l in listing.split())}; the NVIDIA one: {vk[:1]}")
        if vk:
            vmfb, r = compile_for("vulkan", ["--iree-hal-target-device=vulkan", f"--iree-vulkan-target={arch}"])
            assert r.returncode == 0, r.stderr[-3000:]
            for name, arr in (("x", x), ("w", w), ("b", b), ("ref", ref)):
                np.save(os.path.join(work, f"{name}.npy"), arr)
            run = subprocess.run([shutil.which("iree-run-module"), f"--device={vk[0]}", f"--module={vmfb}",
                                  "--function=main", *(f"--input=@{work}/{p}.npy" for p in ("x", "w", "b")),
                                  f"--expected_output=@{work}/ref.npy", "--expected_f32_threshold=1e-4"],
                                 capture_output=True, text=True)
            last = (run.stdout.strip().splitlines() or [run.stderr.strip()])[-1]
            print(f"[vulkan {arch}] run on {vk[0][:24]}…: exit {run.returncode}, {last[:100]}")
            assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
if amd and "rocm" in backends and "hip" in drivers:
    arch = amd[0]
    vmfb, r = compile_for("hip", ["--iree-hal-target-device=hip", f"--iree-rocm-target={arch}"])
    assert r.returncode == 0, r.stderr[-3000:]
    print(f"[hip {arch}] run on hip: matches JAX (max |diff| {run_python('hip', vmfb):.1e})")
print("OK")
