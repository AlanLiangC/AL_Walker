"""Depth-aware attenuation and deterministic precipitation for CityNav RGB."""
import ctypes
import hashlib
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw


def native_haze(cache):
    source = Path(__file__).with_suffix(".c")
    version = hashlib.blake2s(source.read_bytes(), digest_size=6).hexdigest()
    library = cache / f"weather-{version}.so"
    try:
        if not library.is_file():
            with TemporaryDirectory(dir=cache) as temporary:
                output = Path(temporary) / library.name
                subprocess.run(["cc", "-O3", "-shared", "-fPIC", source, "-o", output],
                               check=True, capture_output=True)
                os.replace(output, library)
        function = ctypes.CDLL(str(library)).citynav_haze
    except (OSError, subprocess.CalledProcessError):
        return None
    function.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    function.restype = None
    return function


class Atmosphere:
    def __init__(self, settings, seed, haze):
        self.haze = haze
        self.tint = np.rint(np.asarray(settings["haze"])*255).astype(np.uint16)
        meters = np.arange(641, dtype=np.float32)/4
        weights = settings["scatter"] * (1-np.exp(-(meters/settings["visibility"])**1.42))
        self.opacity = np.rint(weights*256).astype(np.uint16)
        self.tint_product = self.opacity[:, None]*self.tint
        self.snow = settings["snow"]
        self.wind = settings["wind"]
        count = int(360*settings["rain"])
        generator = np.random.default_rng(seed)
        self.drops = generator.uniform(0, 1, (count, 3)).astype(np.float32)
        self.drops *= (26, 26, 8)

    def apply(self, rgb, depth, camera_matrix, fov, tick):
        if self.haze:
            self.haze(rgb.ctypes.data, depth.ctypes.data, depth.size,
                      self.opacity.ctypes.data, self.tint_product.ctypes.data)
        else:
            bins = (np.fmin(np.fmax(depth, 0), 160)*4).astype(np.uint16)
            bins[np.isnan(depth)] = 640
            through = 256-self.opacity[bins]
            for channel in range(3):
                rgb[..., channel] = (rgb[..., channel]*through+self.tint_product[bins, channel]) >> 8
        if not len(self.drops):
            return rgb

        height, width = depth.shape
        elapsed = tick*.05
        eye = camera_matrix[3, :3]
        points = self.drops.copy()
        points[:, 0] += elapsed*self.wind*4
        points[:, :2] = (points[:, :2]-eye[:2]+13)%26-13
        points[:, 2] = (points[:, 2]-elapsed*(1.3 if self.snow else 7.5))%8-eye[2]
        relative = points@camera_matrix[:3, :3].T
        front = -relative[:, 2]
        visible = (front > .65)&(front < 19)
        points, relative, front = points[visible], relative[visible], front[visible]
        focal = width/(2*math.tan(math.radians(fov)/2))
        x = np.rint(width/2 + focal*relative[:, 0]/front).astype(np.int32)
        y = np.rint(height/2 - focal*relative[:, 1]/front).astype(np.int32)
        onscreen = (x >= 0)&(x < width)&(y >= 0)&(y < height)
        x, y, distance = x[onscreen], y[onscreen], np.linalg.norm(points[onscreen], axis=1)
        visible = distance < depth[y, x]
        image = Image.fromarray(rgb)
        draw = ImageDraw.Draw(image, "RGBA")
        for u, v, meters in zip(x[visible], y[visible], distance[visible]):
            if self.snow:
                radius = max(1, int(min(3, 5/meters)))
                draw.ellipse((u-radius, v-radius, u+radius, v+radius),
                             fill=(242, 247, 252, int(95/(1+.16*meters))))
            else:
                length = int(min(19, 4+16/meters))
                draw.line((u, v, u+int(length*self.wind), v+length),
                          fill=(180, 196, 214, int(48/(1+.10*meters))))
        return np.asarray(image)
