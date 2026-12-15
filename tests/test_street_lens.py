"""CPU regressions for the shared visual and sensor rendering paths."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

from services.eden.photo import PhotoRenderer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools/visual'))
from street_lens import LOOKS, SKY_HDRIS, present  # noqa: E402
from native_city import _aligned_depth  # noqa: E402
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

    def test_weather_survives_episode_palette_but_manual_style_overrides_it(self):
        for domain, look in [('storm', 'after-rain'), ('storm-night', 'rainy-night'),
                             ('blizzard', 'light-snow'), ('fog', 'morning-mist')]:
            automatic = self.frame(look, domain=domain, episodeLook=look)
            manual = present(self.pixels, self.z, self.state | {'domain': domain, 'look': look}, look, native=False)
            self.assertTrue(np.any(automatic != manual))
            np.testing.assert_array_equal(manual, self.frame(look))
            if domain != 'fog':
                self.assertTrue(np.any(automatic != self.frame(look, domain=domain, episodeLook=look, tick=21)))

    def test_depth_sharing_requires_matching_projection(self):
        depth = {'camera': self.camera, 'fov': self.camera['fov']}
        self.assertTrue(_aligned_depth(self.camera, None))
        self.assertTrue(_aligned_depth(self.camera, depth))
        self.assertTrue(_aligned_depth(self.camera | {'target': [1, 1.2, 0]}, depth))
        self.assertFalse(_aligned_depth(self.camera | {'eye': [1, 1.2, 0]}, depth))
        self.assertFalse(_aligned_depth(self.camera | {'target': [4, 1.2, 1]}, depth))
        self.assertFalse(_aligned_depth(self.camera | {'fov': 76}, depth))

    def renderer(self, backend='carla'):
        catalog = dict(scenes=['city'], episodes={'demo': 'city'}, domains=['outdoor'],
                       looks=['daylight'], presentationLooks=list(LOOKS), actorKeys=[])
        return PhotoRenderer((), None, ROOT / 'assets/visual/rain-junction.json', '0',
                             backend=backend, catalog=catalog)

    @patch.dict(os.environ)
    def test_ue_sensor_capture_defaults_to_cinematic(self):
        os.environ.pop('CITYNAV_PRESENTATION', None)
        body = self.state | dict(scene='city', episodeId='demo', domain='outdoor', signals={}, actors=[],
                                 nativeSensors=True)
        for backend in ('carla', 'unreal'):
            renderer = self.renderer(backend)
            self.assertEqual(renderer.profiles()[0]['defaultPresentation'], 'cinematic')
            self.assertTrue(renderer.valid(body))
            self.assertTrue(renderer.valid(body | dict(look='light-snow')))
            self.assertTrue(renderer.valid(body | dict(presentation='standard')))
            self.assertTrue(renderer.valid(body | dict(presentation='cinematic', look='light-snow')))
            self.assertFalse(renderer.valid(body | dict(presentation='standard', look='light-snow')))
            self.assertFalse(renderer.valid(body | dict(presentation='unknown')))
            self.assertFalse(renderer.valid(body | dict(presentation=None)))
            self.assertFalse(renderer.valid(body | dict(presentation='cinematic', look='invalid')))

    @patch.dict(os.environ)
    def test_renderer_defaults_and_capabilities(self):
        body = self.state | dict(scene='city', episodeId='demo', domain='outdoor', signals={}, actors=[])
        os.environ['CITYNAV_PRESENTATION'] = 'standard'
        renderer = self.renderer()
        self.assertEqual(renderer.profiles()[0]['defaultPresentation'], 'standard')
        self.assertFalse(renderer.valid(body | dict(look='light-snow')))
        self.assertTrue(renderer.valid(body | dict(look='light-snow', presentation='cinematic')))
        self.assertFalse(self.renderer('rtx').valid(body | dict(presentation='standard')))
        del os.environ['CITYNAV_PRESENTATION']
        with patch('services.eden.photo.shutil.which', return_value=None):
            renderer = self.renderer()
            self.assertEqual(renderer.profiles()[0]['defaultPresentation'], 'standard')
            self.assertFalse(renderer.valid(body | dict(presentation='cinematic')))
            os.environ['CITYNAV_PRESENTATION'] = 'cinematic'
            with self.assertRaises(RuntimeError):
                self.renderer()
