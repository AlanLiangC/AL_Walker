"""JPEG 94 / 4:4:4 with the system codec's SIMD fast DCT."""
import ctypes
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image


class JpegEncoder:
    def __init__(self, cache):
        self.library=None
        source=Path(__file__).with_suffix('.c')
        cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
        target=cache/(sha256(source.read_bytes()).hexdigest()[:16]+'.so')
        try:
            if not target.exists():
                with TemporaryDirectory(dir=cache) as directory:
                    pending=Path(directory)/'jpeg.so'
                    subprocess.run(['cc','-O3','-shared','-fPIC',str(source),'-o',str(pending),'-ljpeg'],
                        check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    pending.replace(target)
            self.library=ctypes.CDLL(str(target))
            encode=self.library.city_jpeg_encode
            encode.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p),ctypes.POINTER(ctypes.c_ulong)]
            encode.restype=ctypes.c_int
            self.library.city_jpeg_free.argtypes=[ctypes.c_void_p]
        except (OSError,subprocess.CalledProcessError):
            self.library=None

    def encode(self,rgb,quality=94):
        if rgb.dtype!=np.uint8 or rgb.ndim!=3 or rgb.shape[2] not in (3,4):
            raise ValueError('JPEG input must be RGB or BGRA uint8')
        rgb=np.ascontiguousarray(rgb)
        if self.library:
            output=ctypes.c_void_p();size=ctypes.c_ulong()
            result=self.library.city_jpeg_encode(rgb.ctypes.data,rgb.shape[1],rgb.shape[0],rgb.shape[2],quality,
                ctypes.byref(output),ctypes.byref(size))
            if result!=0:raise RuntimeError('JPEG encoder failed')
            try:return ctypes.string_at(output,size.value)
            finally:self.library.city_jpeg_free(output)
        if rgb.shape[2]==4:rgb=rgb[...,2::-1].copy()
        output=BytesIO();Image.fromarray(rgb).save(output,format='JPEG',quality=quality,subsampling=0)
        return output.getvalue()
