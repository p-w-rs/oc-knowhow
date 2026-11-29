# env: openxla
# expect-contains: OK
# Shows the XLA FFI C ABI (xla/ffi/api/c_api.h) end to end with a handler written in pure Python
# via ctypes: XLA_FFI_CallFrame / XLA_FFI_Args / XLA_FFI_Buffer / XLA_FFI_Attrs layouts, the
# registration-time *metadata call* (call frame whose extension_start is a Metadata extension; the
# handler reports the FFI API version it was built against and XLA checks it is in [0.1, 0.5]),
# destination-passing results, attributes (sorted by name, scalars), and error propagation through
# api->XLA_FFI_Error_Create. JAX side: jax.ffi.register_ffi_target(..., platform="cpu",
# api_version=1) registers for XLA platform "Host"; jax.ffi.ffi_call emits a stablehlo.custom_call
# with api_version = 4 (typed FFI) that XLA:CPU runs as a CustomCallThunk.
# Real handlers are C++ (xla/ffi/api/ffi.h, XLA_FFI_DEFINE_HANDLER); this is a teaching sketch only.
# XLA:CPU is what this example studies; on a machine with a GPU JAX would pick the GPU (see 06_gpu_pipeline.py)
import os

os.environ.setdefault("JAX_PLATFORMS", "cpu")

import ctypes as C

import jax
import jax.numpy as jnp
import numpy as np

# ---- C ABI mirrors (LP64: size_t/pointers 8 bytes, enums 4 bytes) ----
class InternalExtension(C.Structure):  # c_api.h:60
    _fields_ = [("struct_size", C.c_size_t), ("type", C.c_int), ("next", C.c_void_p)]

class ApiVersion(C.Structure):  # c_api.h:140
    _fields_ = [("struct_size", C.c_size_t), ("extension_start", C.c_void_p),
                ("major_version", C.c_int), ("minor_version", C.c_int)]

class Metadata(C.Structure):  # c_api.h:815
    _fields_ = [("struct_size", C.c_size_t), ("api_version", ApiVersion),
                ("traits", C.c_uint32), ("state_type_id", C.c_int64)]

class MetadataExtension(C.Structure):  # c_api.h:828
    _fields_ = [("extension_base", InternalExtension), ("metadata", C.POINTER(Metadata))]

class Args(C.Structure):  # c_api.h:457 (XLA_FFI_Rets has the same layout)
    _fields_ = [("struct_size", C.c_size_t), ("extension_start", C.c_void_p), ("size", C.c_int64),
                ("types", C.POINTER(C.c_int)), ("args", C.POINTER(C.c_void_p))]

class ByteSpan(C.Structure):
    _fields_ = [("ptr", C.c_char_p), ("len", C.c_size_t)]

class Scalar(C.Structure):
    _fields_ = [("dtype", C.c_int), ("value", C.c_void_p)]

class Attrs(C.Structure):  # c_api.h:481
    _fields_ = [("struct_size", C.c_size_t), ("extension_start", C.c_void_p), ("size", C.c_int64),
                ("types", C.POINTER(C.c_int)), ("names", C.POINTER(C.POINTER(ByteSpan))),
                ("attrs", C.POINTER(C.c_void_p))]

class CallFrame(C.Structure):  # c_api.h:493
    _fields_ = [("struct_size", C.c_size_t), ("extension_start", C.POINTER(InternalExtension)),
                ("api", C.c_void_p), ("ctx", C.c_void_p), ("stage", C.c_int),
                ("args", Args), ("rets", Args), ("attrs", Attrs), ("future", C.c_void_p)]

class Buffer(C.Structure):  # c_api.h:273
    _fields_ = [("struct_size", C.c_size_t), ("extension_start", C.c_void_p), ("dtype", C.c_int),
                ("data", C.c_void_p), ("rank", C.c_int64), ("dims", C.POINTER(C.c_int64))]

class ErrorCreateArgs(C.Structure):  # struct XLA_FFI_Error_Create_Args
    _fields_ = [("struct_size", C.c_size_t), ("extension_start", C.c_void_p),
                ("message", C.c_char_p), ("errc", C.c_int)]

XLA_FFI_Extension_Metadata, STAGE_EXECUTE = 1, 3
F32, ATTR_SCALAR, ERR_INVALID_ARGUMENT = 11, 3, 3  # XLA_FFI_DataType_F32, AttrType_SCALAR, errc
HANDLER = C.CFUNCTYPE(C.c_void_p, C.POINTER(CallFrame))
ERROR_CREATE = C.CFUNCTYPE(C.c_void_p, C.POINTER(ErrorCreateArgs))
seen = {"metadata_calls": 0, "execute_calls": 0}
_keep = []


def make_error(api_ptr, msg: str):
    # XLA_FFI_Api: struct_size, extension_start, XLA_FFI_Api_Version (24 bytes), internal_api, then
    # function pointers; XLA_FFI_Error_Create is the first one (c_api.h:841).
    fn_addr = C.c_void_p.from_address(api_ptr + 8 + 8 + C.sizeof(ApiVersion) + 8).value
    buf = C.create_string_buffer(msg.encode())
    _keep.append(buf)
    args = ErrorCreateArgs(C.sizeof(ErrorCreateArgs), None, C.cast(buf, C.c_char_p),
                           ERR_INVALID_ARGUMENT)
    return ERROR_CREATE(fn_addr)(C.byref(args))


def make_handler(claimed_version):
    def handler(frame_ptr):
        frame = frame_ptr.contents
        try:
            ext = frame.extension_start
            if ext and ext.contents.type == XLA_FFI_Extension_Metadata:
                # Registration-time probe (xla/ffi/invoke.cc GetMetadata): report our API version.
                seen["metadata_calls"] += 1
                md = C.cast(ext, C.POINTER(MetadataExtension)).contents.metadata.contents
                md.api_version.major_version, md.api_version.minor_version = claimed_version
                md.traits = 0
                return None
            assert frame.stage == STAGE_EXECUTE, frame.stage
            seen["execute_calls"] += 1
            attrs = {}
            for i in range(frame.attrs.size):
                span = frame.attrs.names[i].contents
                name = C.string_at(span.ptr, span.len).decode()
                assert frame.attrs.types[i] == ATTR_SCALAR
                sc = C.cast(frame.attrs.attrs[i], C.POINTER(Scalar)).contents
                attrs[name] = C.c_float.from_address(sc.value).value if sc.dtype == F32 else None
            seen["attr_names"] = list(attrs)
            x = C.cast(frame.args.args[0], C.POINTER(Buffer)).contents
            y = C.cast(frame.rets.args[0], C.POINTER(Buffer)).contents
            if x.dtype != F32:
                return make_error(frame.api, f"py_axpb: expected f32 input, got XLA dtype {x.dtype}")
            shape = tuple(x.dims[i] for i in range(x.rank))
            seen["shape"] = shape
            xin = np.ctypeslib.as_array(C.cast(x.data, C.POINTER(C.c_float)), shape=shape)
            yout = np.ctypeslib.as_array(C.cast(y.data, C.POINTER(C.c_float)), shape=shape)
            yout[...] = attrs["a"] * xin + attrs["b"]  # write into the preallocated result buffer
            return None
        except Exception as e:  # never let a Python exception escape into XLA
            return make_error(frame.api, f"py_axpb raised {e!r}")
    cfunc = HANDLER(handler)
    _keep.append(cfunc)  # the trampoline must outlive every compiled executable that uses it
    return jax.ffi.pycapsule(C.cast(cfunc, C.c_void_p).value)


# jaxlib queues registrations until the CPU client exists (xla_client.py register_custom_call_target /
# make_cpu_client); initialize the backend first so registration (and its errors) happen right here.
jax.devices()

# 1) A handler claiming FFI API 0.99 is rejected at registration by the version check.
try:
    jax.ffi.register_ffi_target("py_too_new", make_handler((0, 99)), platform="cpu", api_version=1)
    raise SystemExit("expected registration to fail")
except Exception as e:
    print(f"registration with API 0.99 rejected: {type(e).__name__}: {e}")
    assert "incompatible with the framework's API version" in str(e)

# 2) A correct handler: registration calls it once with the metadata extension.
jax.ffi.register_ffi_target("py_axpb", make_handler((0, 5)), platform="cpu", api_version=1)
print("metadata probe calls so far (one per registration attempt):", seen["metadata_calls"])
assert seen["metadata_calls"] >= 1


def axpb(x, a, b):
    call = jax.ffi.ffi_call("py_axpb", jax.ShapeDtypeStruct(x.shape, x.dtype))
    return call(x, a=np.float32(a), b=np.float32(b))  # kwargs become typed FFI attributes


x = jnp.arange(12, dtype=jnp.float32).reshape(3, 4)
f = jax.jit(lambda x: axpb(jnp.sin(x), 2.0, 0.5) * 3.0)
print("\n" + "\n".join(l.strip() for l in f.lower(x).as_text().splitlines() if "custom_call" in l))
compiled_hlo = f.lower(x).compile().as_text()
print("\n".join(l.strip() for l in compiled_hlo.splitlines() if "custom-call(" in l))
y = f(x)
np.testing.assert_allclose(np.asarray(y), (2.0 * np.sin(np.asarray(x)) + 0.5) * 3.0, rtol=1e-6)
print(f"\nexecute calls: {seen['execute_calls']}, attrs seen (sorted by name): {seen['attr_names']},"
      f" shape {seen['shape']}")
assert seen["attr_names"] == ["a", "b"] and seen["shape"] == (3, 4)

# 3) Error propagation: returning an XLA_FFI_Error surfaces as a Python exception.
try:
    jax.jit(lambda v: axpb(v, 1.0, 0.0))(jnp.arange(4, dtype=jnp.int32)).block_until_ready()
    raise SystemExit("expected the handler error to propagate")
except Exception as e:
    print(f"handler error surfaced as {type(e).__name__}: {str(e).splitlines()[0]}")
    assert "expected f32 input" in str(e)
print("OK: pure-Python XLA FFI handler registered (version-checked), executed and errored correctly")
