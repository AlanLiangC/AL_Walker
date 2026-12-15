"""Depth-aware RGB lighting for both CityNav UE backends, including sensor capture.

Both inputs are captured from the display camera, never from a displaced sensor.
The renderer owns the geometry. The final pass uses eye-space Z in meters.
"""
import ctypes as ct
from functools import lru_cache
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from typing import NamedTuple

import numpy as np

from city_skies import SKY_HDRIS


class Look(NamedTuple):
    # Output levels at input luminance 0 / 32 / 96 / 176 / 255, calibrated
    # separately for the native automotive camera and the synthetic ACES pass.
    carla: tuple
    unreal: tuple
    shadows: tuple
    highlights: tuple
    saturation: float
    air: tuple
    extinction: float
    scatter: float
    sky: tuple
    bloom: float
    wet: float = 0
    snow: float = 0
    rain: float = 0


LOOKS = {
    'daylight': Look((3, 26, 95, 185, 250), (5, 34, 104, 186, 249),
                     (.88, .99, 1.11), (1.07, 1.01, .92), 1.24,
                     (167, 197, 219), .011, .33, (1.04, 1.40, 1.92), .09),
    'midday': Look((4, 34, 112, 190, 249), (6, 42, 114, 191, 250),
                   (.78, .98, 1.18), (1.01, 1.01, .98), 1.21,
                   (139, 190, 229), .009, .30, (1.65, 2.65, 4.1), .10),
    'overcast': Look((7, 38, 111, 188, 242), (7, 33, 100, 178, 240),
                     (.78, .96, 1.10), (.93, 1.01, 1.09), 1.08,
                     (157, 174, 191), .031, .51, (.62, .76, .96), .06),
    'morning-mist': Look((8, 39, 102, 173, 241), (6, 30, 93, 172, 238),
                         (.72, .93, 1.06), (.93, 1, 1.04), .98,
                         (202, 215, 219), .069, .965, (1.05, 1.28, 1.36), .12),
    'after-rain': Look((2, 25, 91, 178, 246), (3, 28, 100, 187, 249),
                       (.71, .92, 1.13), (1.09, 1.03, .89), 1.3,
                       (157, 195, 214), .018, .35, (.85, 1.15, 1.46), .15, wet=.78),
    'golden-hour': Look((4, 24, 94, 181, 251), (4, 30, 96, 186, 250),
                        (1.07, .80, .67), (1.31, .94, .50), 1.07,
                        (255, 154, 58), .039, .64, (2.0, .72, .20), .19),
    'blue-hour': Look((4, 46, 124, 205, 253), (5, 38, 103, 189, 250),
                      (.55, .86, 1.52), (1.05, .97, 1.07), 1.29,
                      (58, 99, 178), .032, .57, (.13, .27, .77), .27),
    'dry-night': Look((2, 47, 123, 200, 251), (3, 36, 105, 194, 251),
                      (.77, .95, 1.14), (1.39, .98, .57), 1.24,
                      (55, 77, 109), .023, .37, (.022, .051, .11), .37),
    'rainy-night': Look((3, 45, 125, 208, 253), (3, 35, 102, 194, 251),
                        (.47, .93, 1.37), (1.33, 1.00, .72), 1.4,
                        (21, 68, 100), .036, .52, (.008, .032, .084), .42, wet=1, rain=1),
    'light-snow': Look((9, 43, 116, 191, 249), (6, 39, 108, 190, 248),
                       (.79, .92, 1.17), (.97, 1.01, 1.09), 1.14,
                       (193, 207, 227), .037, .69, (1.28, 1.45, 1.72), .13, snow=1),
}

# A task's art preset specifies its light and palette. A downpour and a wet
# street share the same palette but have different visibility and precipitation.
# Use CityNav's domain visibility (m) and precipitation rates for automatic views.
WEATHER = {
    'storm': LOOKS['after-rain']._replace(extinction=1/12, scatter=.65, rain=2.25, wet=1),
    'storm-night': LOOKS['rainy-night']._replace(extinction=1/9.5, scatter=.74, rain=2.55),
    'fog': LOOKS['morning-mist']._replace(extinction=1/7.3, scatter=.965),
    'blizzard': LOOKS['light-snow']._replace(extinction=1/8.7, scatter=.88, snow=2.70),
}


@lru_cache(maxsize=1)
def _kernel():
    source = Path(__file__).with_suffix('.cpp')
    # Compile inside a private directory. The library stays mapped after unlink.
    with TemporaryDirectory(prefix='citynav-lens-') as work:
        so = Path(work) / 'lens.so'
        args = ['c++', '-std=c++17', '-O3', '-march=native', '-fno-math-errno', '-fPIC', '-shared',
                str(source), '-o', so]
        # Some Linux distributions ship clang without the OpenMP development package.
        if subprocess.run([*args, '-fopenmp'], capture_output=True).returncode:
            subprocess.run(args, check=True)
        fn = ct.CDLL(str(so)).citynav_render
    fn.argtypes = [ct.c_void_p] * 7 + [ct.c_int] * 4 + [ct.c_uint32]
    fn.restype = None
    return fn


@lru_cache(maxsize=10)
def _sky(look):
    import cv2
    path = Path(__file__).resolve().parents[2] / 'assets/visual/street-kit/skies' / SKY_HDRIS[look]
    env = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if env is None:
        raise FileNotFoundError(path)
    # Only the upper hemisphere is visible. Keep the orientation of each sky
    # fixed in the world as the camera turns. The source has a 2:1 aspect ratio.
    rgb = cv2.resize(env[:len(env)//2], (2048, 512), interpolation=cv2.INTER_AREA)[:, :, ::-1]
    radiance = np.minimum(rgb, 16) * np.array(LOOKS[look].sky, np.float32)
    mapped = np.sqrt(radiance / (.58 + radiance))
    return np.ascontiguousarray(np.rint(mapped * 255), dtype=np.uint8)


@lru_cache(maxsize=2 * (len(LOOKS) + len(WEATHER)))
def _tables(p, native):
    gray = np.arange(256)
    levels = np.interp(gray, [0, 32, 96, 176, 255], p.carla if native else p.unreal)
    mix = np.clip((gray - 28) / 161, 0, 1)[:, None]
    mix = mix * mix * (3 - 2 * mix)
    tint = np.array(p.shadows) * (1 - mix) + np.array(p.highlights) * mix
    base = tint * levels[:, None]
    # Smooth shoulder to keep the colors of lamps and lit signs.
    knee = np.maximum(base - 210, 0)
    base = np.minimum(base, 210) + 45 * knee / (45 + knee)
    lut = np.column_stack((base, np.full(256, p.saturation * (1.17 if native else .96))))
    distance = np.arange(1601) * .1
    opacity = p.scatter * (1 - np.exp(-p.extinction * np.maximum(distance - 1.8, 0)))
    return np.ascontiguousarray(lut, np.float32), opacity.astype(np.float32)


def present(bgra, depth, state, look, *, native):
    """Return a separate BGRA frame. Neither camera input is modified."""
    height, width = bgra.shape[:2]
    if bgra.dtype != np.uint8 or bgra.shape != (height, width, 4) or not bgra.flags.c_contiguous:
        raise ValueError('Expected contiguous BGRA bytes')
    if depth.ndim != 2 or min(depth.shape) < 2 or depth.shape[0] > height or depth.shape[1] > width:
        raise ValueError('Missing display-camera depth')
    depth = np.ascontiguousarray(depth, np.float32)
    camera = state['camera']
    eye = camera['eye']
    dx, dy, dz = np.subtract(camera['target'], eye)
    pitch = math.atan2(dy, math.hypot(dx, dz))
    yaw = math.atan2(dz, dx)
    focal = width / (2 * math.tan(math.radians(camera['fov']) / 2))
    p = LOOKS[look] if state.get('look') else WEATHER.get(state.get('domain'), LOOKS[look])
    levels, opacity = _tables(p, native)
    sky = _sky(look)
    # CARLA's packed depth clips at 1 km. The synthetic scene clips at camera.far.
    far = 999.0 if native else camera['far'] - .2
    t = state.get('renderTime', state['tick'] * .05)
    params = np.array([*eye, math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch),
                       focal, far, t, *p.air, p.bloom, p.wet, p.snow, p.rain,
                       look == 'golden-hour', native], dtype=np.float32)
    if params.shape != (19,) or not np.isfinite(params).all() or not (focal > 0 and far > 0):
        raise ValueError('Invalid display camera or simulation time')
    result = np.empty_like(bgra)
    buffers = (bgra, depth, sky, levels, opacity, params, result)
    _kernel()(*(a.ctypes.data for a in buffers), width, height, depth.shape[1], depth.shape[0], state['seed'])
    return result
