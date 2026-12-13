"""CPU regressions for display-camera rendering. No simulator or GPU is needed."""
from pathlib import Path
import sys
import unittest

import numpy as np

from services.eden.photo import PhotoRenderer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools/visual'))
from street_lens import LOOKS, SKY_HDRIS, present  # noqa: E402
sys.path.pop(0)


class TestStreetLens(unittest.TestCase):
    def setUp(self):
        self.camera = {'eye': [0, 1.2, 0], 'target': [4, 1.2, 0], 'fov': 78, 'far': 160}
        self.state = {'camera': self.camera, 'tick': 20, 'seed': 2718}
        self.pixels = np.full((180, 320, 4), 72, np.uint8)
        self.pixels[:, :, 3] = 255
        self.z = np.full((45, 80), 30, np.float32)

    def frame(self, look, **state):
        return present(self.pixels, self.z, self.state | state, look, native=False)

    def test_all_looks_preserve_input_and_projection(self):
        pixels, z = self.pixels.copy(), self.z.copy()
        self.assertEqual(set(LOOKS), set(SKY_HDRIS))
        self.assertEqual(len(LOOKS), 10)
        colors = set()
        for look in LOOKS:
            image = self.frame(look)
            self.assertEqual(image.shape, pixels.shape)
            self.assertTrue(np.all(image[:, :, 3] == 255))
            colors.add(tuple(np.median(image[:, :, :3], axis=(0, 1))))
        self.assertEqual(len(colors), 10)
        np.testing.assert_array_equal(self.pixels, pixels)
        np.testing.assert_array_equal(self.z, z)

    def test_precipitation_follows_sim_time_and_depth(self):
        for key in ['light-snow', 'rainy-night']:
            self.z[:, :40] = .5  # nearer than any particle
            now = self.frame(key)
            np.testing.assert_array_equal(now, self.frame(key, renderTime=1.0, tick=22))
            later = self.frame(key, tick=21)
            np.testing.assert_array_equal(now[:, :159], later[:, :159])
            self.assertGreater(np.count_nonzero(now[:, 161:] != later[:, 161:]), 100)
            np.testing.assert_array_equal(now, self.frame(key))

    def test_sky_tracks_heading_and_haze_tracks_distance(self):
        self.z[:, :40] = 3
        a = self.frame('morning-mist')
        self.assertGreater(int(a[90, 240, 1]) - int(a[90, 80, 1]), 70)
        self.z[:, 40:] = 160
        b = self.frame('daylight')
        c = self.frame('daylight', camera=self.camera | {'target': [0, 1.2, 4]})
        np.testing.assert_array_equal(b[:, :150], c[:, :150])
        self.assertTrue(np.any(b[:70, 170:] != c[:70, 170:]))
        np.testing.assert_array_equal(b[110:, 170:], c[110:, 170:])

    def test_preview_and_sensor_requests_are_distinct(self):
        catalog = dict(scenes=['city'], episodes={'demo': 'city'}, domains=['outdoor'],
                       looks=['daylight'], presentationLooks=list(LOOKS), actorKeys=[])
        renderer = PhotoRenderer((), None, ROOT / 'assets/visual/rain-junction.json', '0',
                                 backend='carla', catalog=catalog)
        body = self.state | dict(scene='city', episodeId='demo', domain='outdoor', signals={}, actors=[])
        self.assertTrue(renderer.valid(body | dict(nativeSensors=True)))
        self.assertFalse(renderer.valid(body | dict(look='light-snow')))
        self.assertFalse(renderer.valid(body | dict(presentation='unknown')))
        preview = body | dict(presentation='cinematic', look='light-snow')
        self.assertTrue(renderer.valid(preview))
        self.assertFalse(renderer.valid(preview | dict(nativeSensors=True)))
        self.assertFalse(renderer.valid(preview | dict(look='invalid')))
