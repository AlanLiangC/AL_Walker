"""Capture CityNav's standard and cinematic views at identical states through Eden."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import numpy as np
from PIL import Image
import requests

from city_skies import SKY_HDRIS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from services.eden.photo_packet import MEDIA_TYPE, unpack_frame  # noqa: E402


STATES = """
import {CityEngine} from './src/engine.mjs';
import {visualState} from './src/visual-state.mjs';
import {forward} from './src/math.mjs';
const [episodeId,count]=process.argv.slice(1);
const e=new CityEngine({episodeId,robotId:'go2',domain:'outdoor',sensors:[]});
const frames=[];
for(let i=0;i<=Number(count);i++){
  const {x,y,z,yaw}=e.player, f=forward(yaw);
  const camera={eye:[x,y+1.28,z],target:[x+4*f[0],y+1.04,z+4*f[1]],fov:78,far:160};
  const state=visualState(e,camera);
  if (state.nativeMap) state.nativeRig=[
    {id:'depth',type:'depth',fov:camera.fov,camera},
    {id:'scan',type:'lidar',range:35,fov:240,rays:361,camera},
  ];
  frames.push(state);
  e.step({throttle:.35,turn:.05},1);
}
console.log(JSON.stringify(frames));
"""


def check(args):
    states = json.loads(subprocess.check_output(
        ['node', '--input-type=module', '--eval', STATES, args.episode, str(args.frames)],
        cwd=ROOT, text=True))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'states.json').write_text(json.dumps(states, separators=(',', ':')))
    method = 'city-native' if states[0].get('nativeMap') else 'city-ue'
    results = []
    with requests.Session() as client:
        client.trust_env = False
        profile = client.get(args.url + '/eden/photo/config', timeout=10)
        profile.raise_for_status()
        renderer = next(m for m in profile.json()['methods'] if m['id'] == method)
        assert set(renderer['presentationLooks']) == set(SKY_HDRIS)
        stream = str(uuid4())

        def frame(state, look, mode=None, *, sensors='packet', moving=False, save=False):
            key = str(uuid4())
            body = dict(state, stream=stream, key=key, method=method, look=look,
                        imageFormat='jpeg', nativeSensors=bool(sensors))
            if mode:
                body['presentation'] = mode
            mode = mode or renderer['defaultPresentation']
            headers = {'Accept': MEDIA_TYPE} if sensors == 'packet' else {}
            res = client.post(args.url + '/eden/photo/frame', json=body, headers=headers, timeout=930)
            res.raise_for_status()
            h = res.headers
            assert h['X-CityNav-Frame'] == key and int(h['X-CityNav-Tick']) == state['tick']
            assert h['X-CityNav-Presentation'] == mode
            assert ('X-CityNav-Native-Sensors' in h) == bool(sensors)
            rgb = res.content
            if sensors == 'packet':
                assert h['Content-Type'] == MEDIA_TYPE
                rgb, content_type, packet, raw = unpack_frame(res.content)
                assert content_type == 'image/jpeg'
                depth = np.frombuffer(raw, dtype='<f4')
            elif sensors:
                response = client.get(args.url + '/eden/photo/sensors/' + key, timeout=20)
                response.raise_for_status()
                packet = response.json()
                depth = np.asarray(packet.pop('depthMeters'), np.float32)
            if sensors:
                assert packet['sampleTick'] == state['tick'] and packet['synchronous']
                assert (packet['width'], packet['height']) == (256, 144)
                assert depth.size == 256 * 144 and np.isfinite(depth).all() and np.ptp(depth) > 0
                if method == 'city-native':
                    scan = packet['lidar']
                    assert scan['sampleTick'] == packet['sampleTick'] and scan['frame'] == packet['frame']
                    camera, lidar = state['nativeRig']
                    assert np.isfinite(scan['ranges']).all() and len(scan['ranges']) == lidar['rays']
                    assert scan['sensorId'] == lidar['id'] and packet['depthSensorId'] == camera['id']
                    assert np.isclose(packet['depthIntrinsics']['fx'], 128 / np.tan(np.deg2rad(camera['fov'] / 2)))
                    assert np.isclose(packet['rgbIntrinsics']['fx'], 480 / np.tan(np.deg2rad(state['camera']['fov'] / 2)))
            timings = dict(item.split(';dur=') for item in h['Server-Timing'].split(', '))
            assert ('presentation' in timings) == (mode == 'cinematic')
            with Image.open(BytesIO(rgb)) as image:
                assert image.size == (960, 540) and image.format == 'JPEG'
                if not moving:
                    luma = np.asarray(image.convert('L'))
                    assert np.percentile(luma, 95) - np.percentile(luma, 5) > 6
            if save:
                prefix = args.output / f'{mode}-{look}'
                prefix.with_suffix('.jpg').write_bytes(rgb)
                prefix.with_suffix('.json').write_text(json.dumps(packet, indent=2))
                np.save(prefix.with_suffix('.npy'), depth.reshape(144, 256))
            results.append(dict(mode=mode, look=look, sensors=sensors, tick=state['tick'], moving=moving,
                                rendererMs=float(h['X-CityNav-Render-Ms']),
                                presentationMs=float(timings.get('presentation', 0))))
            if sensors:
                return depth

        # Exercise the service default, RGB-only streaming and the JSON side channel.
        frame(states[0], 'daylight')
        frame(states[0], 'daylight', 'cinematic', sensors=None)
        aligned = frame(states[0], 'daylight', 'cinematic', sensors='json')
        if method == 'city-native':
            # Verify that a second optical axis does not overwrite the policy's
            # depth or lidar. Turning the depth camera must change its measurement.
            state = states[0]
            eye = state['camera']['eye']
            target = state['camera']['target']
            side = dict(eye=eye, target=[eye[0] + target[2] - eye[2], target[1],
                                         eye[2] - target[0] + eye[0]], fov=52)
            rig = [dict(state['nativeRig'][0], id='side-depth', camera=side, fov=52),
                   dict(state['nativeRig'][1], id='short-scan', rays=157, fov=175)]
            displaced = frame(dict(state, nativeRig=rig), 'daylight', 'cinematic')
            assert np.mean(np.abs(aligned - displaced) > .1) > .05
        for look in args.looks:
            if look in renderer['looks']:
                frame(states[0], look, 'standard', save=True)
            frame(states[0], look, 'cinematic', save=True)
            print(args.episode, look, 'OK', flush=True)

        # Compare the same moving, synchronized rig after both scene loads have settled.
        motion_look = next((k for k in reversed(args.looks) if k in renderer['looks']), 'daylight')
        for mode in ('standard', 'cinematic'):
            frame(states[0], motion_look, mode)
            for state in states[1:]:
                frame(state, motion_look, mode, moving=True)
            rows = [r for r in results if r['moving'] and r['mode'] == mode]
            if rows:
                for metric in ('rendererMs', 'presentationMs'):
                    print(mode, motion_look, metric, 'p50/p95',
                          np.percentile([r[metric] for r in rows], [50, 95]).round(2), flush=True)
    (args.output / 'results.json').write_text(json.dumps(results, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8771')
    parser.add_argument('--episode', default='native-01-s14')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--looks', nargs='+', choices=SKY_HDRIS, default=list(SKY_HDRIS))
    parser.add_argument('--frames', type=int, default=20)
    check(parser.parse_args())
