"""The name of the microphone macOS uses now. Reading it needs no microphone permission and opens nothing."""
from __future__ import annotations

import ctypes
import sys


def name() -> str:
    if sys.platform != "darwin":
        return ""
    audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    text = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

    class Address(ctypes.Structure):
        _fields_ = [(part, ctypes.c_uint32) for part in ("selector", "scope", "element")]

    def read(target: int, selector: bytes, out) -> bool:
        address = Address(int.from_bytes(selector, "big"), int.from_bytes(b"glob", "big"), 0)
        size = ctypes.c_uint32(ctypes.sizeof(out))
        return audio.AudioObjectGetPropertyData(ctypes.c_uint32(target), ctypes.byref(address), 0, None, ctypes.byref(size), ctypes.byref(out)) == 0

    device, label = ctypes.c_uint32(), ctypes.c_void_p()
    if not read(1, b"dIn ", device) or not device.value or not read(device.value, b"lnam", label) or not label.value:
        return ""
    text.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    text.CFStringGetCString.restype = ctypes.c_ubyte
    text.CFRelease.argtypes = [ctypes.c_void_p]
    try:
        buffer = ctypes.create_string_buffer(1024)
        return buffer.value.decode("utf-8", "replace") if text.CFStringGetCString(label, buffer, len(buffer), 0x08000100) else ""
    finally:
        text.CFRelease(label)
