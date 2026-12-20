"""Show only the calibration GUI process started for this project."""
import ctypes
from ctypes import wintypes
import sys

pid = int(sys.argv[1])
user32 = ctypes.windll.user32
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
found = []


@callback
def visit(handle, unused):
    process = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(process))
    if process.value == pid:
        name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(handle, name, 256)
        if name.value == 'TkTopLevel':
            user32.ShowWindow(handle, 9)
            user32.SetForegroundWindow(handle)
            found.append(int(handle))
    return True


user32.EnumWindows(visit, 0)
print('Calibration windows shown:', found)
