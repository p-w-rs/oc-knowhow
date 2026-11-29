# env: tvm
# expect-contains: OK 06_rpc_local
# needs: metal
# Shows: TVM RPC end to end on localhost (offline): a tracker and an RPC server registered under a key, a client
# session obtained from the tracker, upload of an exported .tar (linked ON THE SERVER by its system compiler),
# remote load_module, remote tensors on the server's CPU and Metal GPU (device_type encoded as type + 128*(sess+1)),
# a remote run checked against numpy, time_evaluator executed remotely, LocalSession, and whether the minrpc
# popen server can be built from this wheel.
import os
import tempfile

import numpy as np

import tvm
from tvm import rpc
from tvm.rpc import tracker as rpc_tracker
from tvm.script import tirx as T

N = 1 << 16


@T.prim_func(s_tir=True)
def addone(A: T.Buffer((N,), "float32"), B: T.Buffer((N,), "float32")):
    T.func_attr({"global_symbol": "addone"})
    for i in range(N):
        with T.sblock("B"):
            vi = T.axis.spatial(N, i)
            B[vi] = A[vi] + T.float32(1)


sch = tvm.s_tir.Schedule(addone)
bx, tx = sch.split(sch.get_loops(sch.get_sblock("B"))[0], factors=[None, 256])
sch.bind(bx, "blockIdx.x")
sch.bind(tx, "threadIdx.x")
gpu_ex = tvm.compile(sch.mod, target=tvm.target.Target({"kind": "metal", "host": "llvm"}))
cpu_ex = tvm.compile(addone, target="llvm")
work = tempfile.mkdtemp()
gpu_tar, cpu_tar = os.path.join(work, "addone_metal.tar"), os.path.join(work, "addone_cpu.tar")
gpu_ex.export_library(gpu_tar)  # .tar = objects only; the server links them (cross-compile friendly)
cpu_ex.export_library(cpu_tar)

tracker = rpc_tracker.Tracker("127.0.0.1", port=9190, port_end=9290, silent=True)
server = rpc.Server(host="127.0.0.1", port=9100, port_end=9190, tracker_addr=("127.0.0.1", tracker.port),
                    key="mac-metal", silent=True)
print(f"tracker on :{tracker.port}, server on :{server.port} (key mac-metal)")
try:
    tsess = rpc.connect_tracker("127.0.0.1", tracker.port)
    remote = tsess.request("mac-metal", priority=1, session_timeout=60)
    print("tracker summary:", {k: v for k, v in tsess.summary().items() if k != "queue_info"})

    rdev = remote.metal()
    rcpu = remote.cpu()
    print("remote devices:", rdev, "device_type", rdev.dlpack_device_type(), "| cpu device_type",
          rcpu.dlpack_device_type(), "(= base type + 128 * (session table index + 1))")
    assert rdev.dlpack_device_type() % 128 == int(tvm.metal().dlpack_device_type())
    assert rdev.dlpack_device_type() >= 128

    remote.upload(gpu_tar)
    remote.upload(cpu_tar)
    back = remote.download("addone_cpu.tar")  # tvm.rpc.server.download (src/runtime/rpc/rpc_server_env.cc:49)
    assert bytes(back) == open(cpu_tar, "rb").read()
    print("upload/download round trip OK:", len(back), "bytes")
    try:  # client.py calls tvm.rpc.server.listdir, which no server registers at the pin
        remote.listdir(".")
    except AttributeError as err:
        print("remote.listdir ->", err)
    rmod = remote.load_module("addone_metal.tar")
    print("remote module kind:", rmod.kind)
    assert rmod.kind == "rpc"

    a = np.random.rand(N).astype("float32")
    ra = tvm.runtime.tensor(a, rdev)  # allocated on the server's GPU, data copied over the socket
    rb = tvm.runtime.empty((N,), "float32", rdev)
    rmod["addone"](ra, rb)
    np.testing.assert_allclose(rb.numpy(), a + 1, rtol=1e-6)
    print("remote Metal run matches numpy")

    timer = rmod.time_evaluator("addone", rdev, number=20, repeat=3)
    print(f"remote time_evaluator (timed on the server): median {timer(ra, rb).median * 1e6:.1f} us")

    rcmod = remote.load_module("addone_cpu.tar")
    rca, rcb = tvm.runtime.tensor(a, rcpu), tvm.runtime.empty((N,), "float32", rcpu)
    rcmod["addone"](rca, rcb)
    np.testing.assert_allclose(rcb.numpy(), a + 1, rtol=1e-6)
    print("remote CPU run matches numpy")

    linked = remote.download_linked_module("addone_cpu.tar")
    print("download_linked_module: got a", len(linked), "byte shared library linked on the server")

    f = remote.get_function("runtime.NumThreads")
    print("remote global runtime.NumThreads() ->", f())
finally:
    server.terminate()
    tracker.terminate()

# LocalSession: the same API, in-process (useful for code paths shared by local and remote runs).
# Its devices are session-encoded too, so modules must also come through the session (upload + load_module);
# a plain module rejects them: "Mismatched A.device_type on argument #0 ... expected cpu".
local = rpc.LocalSession()
local.upload(cpu_tar)
lmod = local.load_module("addone_cpu.tar")
la, lb = tvm.runtime.tensor(a, local.cpu()), tvm.runtime.empty((N,), "float32", local.cpu())
lmod["addone"](la, lb)
np.testing.assert_allclose(lb.numpy(), a + 1, rtol=1e-6)
print("\nLocalSession run OK; module kind", lmod.kind, "| local cpu device:", local.cpu(),
      "type", local.cpu().dlpack_device_type())

# minrpc: rpc.with_minrpc() compiles src/runtime/rpc/minrpc/posix_popen_server into the exported library.
try:
    rpc.minrpc.find_minrpc_server_libpath()
    print("minrpc popen server source found")
except RuntimeError as err:
    print("minrpc ->", str(err).splitlines()[0][:200])
print("\nOK 06_rpc_local")
