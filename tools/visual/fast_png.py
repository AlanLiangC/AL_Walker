"""Lossless RGB PNG output for the interactive renderer."""
import ctypes
import struct
import zlib

import numpy as np


def chunk(kind, data):
    crc = zlib.crc32(data, zlib.crc32(kind))
    return b"".join((struct.pack(">I", len(data)), kind, data, struct.pack(">I", crc)))


class PngEncoder:
    def __init__(self):
        self.compressor = None
        try:
            library = ctypes.CDLL("libdeflate.so.0")
        except OSError:
            return
        library.libdeflate_alloc_compressor.argtypes = [ctypes.c_int]
        library.libdeflate_alloc_compressor.restype = ctypes.c_void_p
        library.libdeflate_free_compressor.argtypes = [ctypes.c_void_p]
        compress = library.libdeflate_zlib_compress
        compress.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
        compress.restype = ctypes.c_size_t
        self.library = library
        self.compressor = library.libdeflate_alloc_compressor(1)

    def close(self):
        if self.compressor:
            self.library.libdeflate_free_compressor(self.compressor)
            self.compressor = None

    def encode(self, rgb):
        height, width, _ = rgb.shape
        scanlines = np.empty((height, width * 3 + 1), dtype=np.uint8)
        scanlines[:, 0] = 1  # PNG Sub filter, with unsigned byte wraparound.
        samples = scanlines[:, 1:].reshape(rgb.shape)
        samples[:, 0] = rgb[:, 0]
        np.subtract(rgb[:, 1:], rgb[:, :-1], out=samples[:, 1:])
        if self.compressor:
            encoded = np.empty(scanlines.size + 65536, dtype=np.uint8)
            length = self.library.libdeflate_zlib_compress(
                self.compressor, scanlines.ctypes.data, scanlines.size, encoded.ctypes.data, encoded.size)
            data = memoryview(encoded)[:length] if length else zlib.compress(scanlines, 1)
        else:
            data = zlib.compress(scanlines, 1)
        header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        return b"".join((b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", header), chunk(b"IDAT", data), chunk(b"IEND", b"")))
