# env: tinygrad
# Shows: one tinygrad kernel rendered by every renderer that works without its hardware (Metal, Clang C, LLVM IR,
# PTX, CUDA C, AMD LLVM IR -> a real AMDGPU ELF, OpenCL, WGSL, raw x86-64 machine code), and the DEV names of renderers.
# Metal is rendered on macOS only (its renderer loads Apple's MTLCompiler framework).
import platform
import sys

from tinygrad import Tensor, Device
from tinygrad.helpers import Target
from tinygrad.device import renderer_name, select_renderer
from tinygrad.codegen import to_program
from tinygrad.renderer import Compiler, tc
from tinygrad.renderer.cstyle import ClangRenderer, MetalRenderer, OpenCLRenderer, CUDARenderer
from tinygrad.renderer.llvmir import CPULLVMRenderer, AMDLLVMRenderer
from tinygrad.renderer.ptx import PTXRenderer
from tinygrad.renderer.wgsl import WGSLRenderer
from tinygrad.renderer.x86 import X86Renderer

# a kernel AST: the scheduler's SINK for one CALL (16 dot products of length 64). Tensor.empty: no data is needed to codegen.
a, b = Tensor.empty(16, 64, device="CPU"), Tensor.empty(16, 64, device="CPU")
ast = (a * b).sum(axis=1).schedule_linear().src[-1].src[0]
print("kernel AST root:", ast.op, ast.arg)

class CUDASourceOnly(CUDARenderer):
  # CUDARenderer.__init__ builds an NVRTC compiler (on macOS it starts a docker compile server). Keep only the renderer half.
  def __init__(self, target:Target):
    super(CUDARenderer, self).__init__(target)
    self.compiler, self.tensor_cores = Compiler(), tc.get_cuda(target.arch)

host = "arm64,native" if platform.machine() in ("arm64", "aarch64") else "x86_64,native"
renderers = {
  "CLANG (C)":        ClangRenderer(Target("CPU", arch=host)),
  "CPU LLVM IR":      CPULLVMRenderer(Target("CPU", arch=host)),
  # MetalRenderer builds its compiler in __init__ through macOS's private MTLCompiler framework (objc): macOS only
  **({"METAL":        MetalRenderer(Target("METAL", arch="Apple8"))} if sys.platform == "darwin" else {}),
  "OPENCL":           OpenCLRenderer(Target("CL")),
  "WGSL":             WGSLRenderer(Target("WEBGPU")),
  "PTX sm_89":        PTXRenderer(Target("CUDA", arch="sm_89")),      # device CUDA -> PTXCompiler only fills in .target/.version
  "CUDA C sm_89":     CUDASourceOnly(Target("CUDA", arch="sm_89")),
  "AMD LLVM gfx1100": AMDLLVMRenderer(Target("AMD", arch="gfx1100")), # libLLVM's AMDGPU backend compiles it here, no GPU needed
  "X86-64 (no LLVM)": X86Renderer(Target("CPU", arch="x86_64")),     # tinygrad's own instruction selection + regalloc + encoder
}
markers = {"CLANG (C)": "void r_", "CPU LLVM IR": "define void @r_", "METAL": "kernel void r_", "OPENCL": "__kernel void r_",
           "WGSL": "@compute", "PTX sm_89": ".visible .entry r_", "CUDA C sm_89": '__global__', "AMD LLVM gfx1100": "amdgpu_kernel"}
for name, ren in renderers.items():
  prg = to_program(ast, ren)                       # PROGRAM(SINK, LINEAR, SOURCE, BINARY)
  sink, lin, source, binary = prg.src
  print(f"\n===== {name}: {type(ren).__name__} + {type(ren.compiler).__name__}  kernel {sink.arg.function_name}"
        f"  global={prg.arg.global_size} local={prg.arg.local_size} uops={len(lin.src)} binary={len(binary.arg)}B")
  print("      opts:", [f"{o.op.name}({o.axis},{o.arg})" for o in sink.arg.applied_opts])
  print("\n".join("      | " + l for l in source.arg.strip().split("\n")[:9]))
  if name in markers: assert markers[name] in source.arg, (name, markers[name])
  if name == "AMD LLVM gfx1100": assert binary.arg[:4] == b"\x7fELF", "AMD kernels are ELF code objects"
  # an assembled PROGRAM: SOURCE is the UIR text of the instruction LINEAR, BINARY the raw machine code (ends with RET)
  if name == "X86-64 (no LLVM)": assert "X86Ops.RET" in source.arg and binary.arg[-1] == 0xC3
  if ren.has_local: assert prg.arg.local_size != (1, 1, 1), "GPU renderers get local (workgroup) dims from the heuristic"
  else: assert prg.arg.global_size == (1, 1, 1), "CPU renderers keep every range as a loop"

# the DEV=<device>:<renderer> spelling: renderer_name() strips 'Renderer' and the device prefix (device.py:344)
print()
for dev in ["CPU", *(["METAL"] if sys.platform == "darwin" else []), "CUDA", "NV", "AMD", "NULL"]:  # ops_metal imports objc
  names = [renderer_name(r, dev) for r in Device.get_class(dev).renderers]
  print(f"DEV={dev}:<renderer> choices: {names[:12]}{' ...' if len(names) > 12 else ''}")
assert [renderer_name(r, "NV") for r in Device.get_class("NV").renderers] == ["CUDA", "PTX", "CC", "NAK"]  # NVCC on NV is 'CC'
r = select_renderer(Target.parse("NULL:AMDLLVM:gfx1100"))
print("select_renderer(Target.parse('NULL:AMDLLVM:gfx1100')) ->", type(r).__name__, r.target, f"{len(r.tensor_cores)} tensor cores")
assert type(r) is AMDLLVMRenderer
