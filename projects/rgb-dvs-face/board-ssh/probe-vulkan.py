"""Enumerate compute GPUs through one private Vulkan ICD manifest."""
import ctypes as c
import json
import os
from pathlib import Path

root = Path.home() / '.e850-star'
manifest = root / 'vendor-probe' / 'khadas-vulkan.json'
manifest.write_text(json.dumps({'file_format_version': '1.0.0', 'ICD': {
    'library_path': str(root / 'vendor-probe' / 'libMali-khadas-r44.so'), 'api_version': '1.1.0'}}))
os.environ['VK_ICD_FILENAMES'] = str(manifest)
os.environ['VK_LOADER_LAYERS_DISABLE'] = '~all~'
vk = c.CDLL('libvulkan.so.1')

class App(c.Structure):
    _fields_ = [('type', c.c_uint), ('next', c.c_void_p), ('name', c.c_char_p),
                ('version', c.c_uint), ('engine', c.c_char_p), ('engine_version', c.c_uint), ('api', c.c_uint)]
class Create(c.Structure):
    _fields_ = [('type', c.c_uint), ('next', c.c_void_p), ('flags', c.c_uint),
                ('app', c.POINTER(App)), ('layers', c.c_uint), ('layer_names', c.c_void_p),
                ('extensions', c.c_uint), ('extension_names', c.c_void_p)]
app = App(0, None, b'E850 project probe', 1, None, 0, 1 << 22)
config = Create(1, None, 0, c.pointer(app), 0, None, 0, None)
instance = c.c_void_p()
vk.vkCreateInstance.argtypes = [c.POINTER(Create), c.c_void_p, c.POINTER(c.c_void_p)]
vk.vkEnumeratePhysicalDevices.argtypes = [c.c_void_p, c.POINTER(c.c_uint), c.POINTER(c.c_void_p)]
vk.vkGetPhysicalDeviceProperties.argtypes = [c.c_void_p, c.c_void_p]
vk.vkDestroyInstance.argtypes = [c.c_void_p, c.c_void_p]
status = vk.vkCreateInstance(c.byref(config), None, c.byref(instance))
print('VULKAN_INSTANCE', status, flush=True)
if status:
    raise SystemExit(1)
try:
    count = c.c_uint()
    status = vk.vkEnumeratePhysicalDevices(instance, c.byref(count), None)
    print('VULKAN_DEVICES', status, count.value, flush=True)
    if status or not count.value:
        raise SystemExit(1)
    devices = (c.c_void_p * count.value)()
    vk.vkEnumeratePhysicalDevices(instance, c.byref(count), devices)
    for device in devices:
        props = c.create_string_buffer(4096)
        vk.vkGetPhysicalDeviceProperties(device, props)
        words = c.cast(props, c.POINTER(c.c_uint))
        print('VULKAN_GPU', json.dumps({'name': props.raw[20:276].split(b'\0')[0].decode(),
            'vendor': words[2], 'device_type': words[4], 'api_version': words[0]}), flush=True)
finally:
    vk.vkDestroyInstance(instance, None)
