# env: openxla
# expect-contains: OK
# Shows: cross-compiling one model for GPUs that are not present: CUDA (sm_120, Blackwell RTX PRO),
#   ROCm (gfx942, MI300) and Vulkan SPIR-V, dumping the device code (PTX, AMDGPU asm/HSACO, SPIR-V).
#   Compilation needs only the compiler target plugin, not the GPU or its driver. The macOS
#   iree-base-compiler wheel is built without the CUDA and ROCm targets (compiler/setup.py uses
#   IREE_TARGET_BACKEND_CUDA/ROCM=OFF unless the build sets them; the Linux release build turns
#   them on), so on the Mac those parts print SKIP with the compiler's own error message.
#   If a CUDA/HIP HAL driver is available (Linux runtime wheel + GPU), it also runs the module
#   and compares with JAX.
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

# name, required backend, device flags, file suffixes we expect in the dump, runtime driver
CONFIGS = [
    ("cuda-sm_120", "cuda",
     ["--iree-hal-target-device=cuda", "--iree-cuda-target=sm_120"], (".ptx",), "cuda"),
    ("rocm-gfx942", "rocm",
     ["--iree-hal-target-device=hip", "--iree-rocm-target=gfx942"], (".hsaco", ".rocmasm"), "hip"),
    # Vulkan accepts the same arch names (sm_*, gfx*, rdna3, ...) and builds a SPIR-V target env
    # from them; the default target is the conservative vp_android_baseline_2022 profile.
    ("vulkan-sm_120", "vulkan-spirv",
     ["--iree-hal-target-device=vulkan", "--iree-vulkan-target=sm_120"], (".spv",), "vulkan"),
]

compiled = 0
for name, backend, flags, suffixes, driver in CONFIGS:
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
    if driver not in drivers:
        print(f"    run: no '{driver}' HAL driver in this runtime (it runs on a machine with that GPU and driver)")
    elif driver == "vulkan":
        # A machine can have several Vulkan devices (integrated GPU, NVIDIA, Mesa's software rasterizer). The module was
        # compiled for sm_120, so pick the NVIDIA one: its vulkan:// id is the same UUID as the cuda:// device. Run it with
        # the command-line tool; the Python runtime's to_host() on Vulkan imports a NumPy array that is not page aligned,
        # which the driver refuses ("does not satisfy Vulkan minImportedHostPointerAlignment 4096").
        listing = subprocess.run([shutil.which("iree-run-module"), "--list_devices"], capture_output=True, text=True).stdout
        cuda_ids = [l.split("cuda://GPU-")[1].replace("-", "").lower() for l in listing.split() if l.startswith("cuda://GPU-")]
        vk = [l for l in listing.split() if l.startswith("vulkan://GPU-") and l.split("GPU-")[1].lower() in cuda_ids]
        print(f"    vulkan devices: {sum(l.startswith('vulkan://') for l in listing.split())}; the NVIDIA one: {vk[:1]}")
        if not vk:
            print("    run: no NVIDIA Vulkan device here")
            continue
        for path, arr in (("x", x), ("w", w), ("b", b), ("ref", ref)):
            np.save(os.path.join(work, f"{path}.npy"), arr)
        run = subprocess.run([shutil.which("iree-run-module"), f"--device={vk[0]}", f"--module={vmfb}", "--function=main",
                              *(f"--input=@{work}/{p}.npy" for p in ("x", "w", "b")),
                              f"--expected_output=@{work}/ref.npy", "--expected_f32_threshold=1e-4"],
                             capture_output=True, text=True)
        print(f"    run on {vk[0][:24]}…: exit {run.returncode}, {run.stdout.strip().splitlines()[-1][:120]}")
        assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    else:  # cuda, hip: the Python runtime
        try:
            config = ireert.Config(driver)
        except Exception as e:  # driver compiled in but no device
            print(f"    run: no {driver} device ({str(e).splitlines()[0][:100]})")
            continue
        ctx = ireert.SystemContext(config=config)
        ctx.add_vm_module(ireert.VmModule.mmap(config.vm_instance, vmfb))
        out = ctx.modules.jit_model.main(x, w, b).to_host()
        np.testing.assert_allclose(out, ref, rtol=1e-4, atol=1e-5)
        print(f"    run on {driver}: matches JAX (max |diff| {np.max(np.abs(out - ref)):.1e})")

assert compiled >= 1  # vulkan-spirv is in every release compiler wheel
print("OK")
