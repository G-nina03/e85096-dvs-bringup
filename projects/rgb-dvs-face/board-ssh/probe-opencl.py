"""Probe a private userspace driver without changing ICD or system settings."""
import ctypes as c
import json
from pathlib import Path
import sys

lib = c.CDLL(str(Path(sys.argv[1]).resolve()))
lib.clGetPlatformIDs.argtypes = [c.c_uint, c.POINTER(c.c_void_p), c.POINTER(c.c_uint)]
lib.clGetDeviceIDs.argtypes = [c.c_void_p, c.c_ulong, c.c_uint, c.POINTER(c.c_void_p), c.POINTER(c.c_uint)]
lib.clGetPlatformInfo.argtypes = [c.c_void_p, c.c_uint, c.c_size_t, c.c_void_p, c.POINTER(c.c_size_t)]
lib.clGetDeviceInfo.argtypes = [c.c_void_p, c.c_uint, c.c_size_t, c.c_void_p, c.POINTER(c.c_size_t)]
lib.clCreateContext.argtypes = [c.c_void_p, c.c_uint, c.POINTER(c.c_void_p), c.c_void_p, c.c_void_p, c.POINTER(c.c_int)]
lib.clCreateContext.restype = c.c_void_p
lib.clReleaseContext.argtypes = [c.c_void_p]
def info(fn, handle, key):
    buf = c.create_string_buffer(8192)
    status = fn(handle, key, len(buf), buf, None)
    return buf.value.decode(errors='replace') if status == 0 else {'error': status}

count = c.c_uint()
status = lib.clGetPlatformIDs(0, None, c.byref(count))
print('OPENCL_PLATFORM', json.dumps({'status': status, 'count': count.value}), flush=True)
if status != 0 or not count.value:
    sys.exit(1)
platforms = (c.c_void_p * count.value)()
lib.clGetPlatformIDs(count, platforms, None)
for platform in platforms:
    print('PLATFORM', info(lib.clGetPlatformInfo, platform, 0x0902), flush=True)
    devices = (c.c_void_p * 8)()
    n = c.c_uint()
    status = lib.clGetDeviceIDs(platform, 4, 8, devices, c.byref(n))
    print('GPU_DEVICES', status, n.value, flush=True)
    if status == 0:
        for device in list(devices)[:n.value]:
            print('GPU_DEVICE', json.dumps({
                'name': info(lib.clGetDeviceInfo, device, 0x102B),
                'version': info(lib.clGetDeviceInfo, device, 0x102F),
                'driver': info(lib.clGetDeviceInfo, device, 0x102D)}), flush=True)
            error = c.c_int()
            selected = c.c_void_p(device)
            context = lib.clCreateContext(None, 1, c.byref(selected), None, None, c.byref(error))
            print('CREATE_CONTEXT', error.value, bool(context), flush=True)
            if not context or error.value != 0:
                sys.exit(1)
            lib.clReleaseContext(context)
