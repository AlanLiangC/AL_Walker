"""Capture CityNav's standard and cinematic views at identical states through Eden."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import statistics
import subprocess
from uuid import uuid4

import numpy as np
from PIL import Image
import requests

from city_skies import SKY_HDRIS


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
  frames.push(visualState(e,camera));
  e.step({throttle:.35,turn:.05},1);
}
console.log(JSON.stringify(frames));
"""


def check(args):
    states = json.loads(subprocess.check_output(
        ['node', '--input-type=module', '--eval', STATES, args.episode, str(args.frames)],
        cwd=Path(__file__).resolve().parents[2], text=True))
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

        def frame(state, look, cinematic, *, sensors=False):
            key = str(uuid4())
            body = dict(state, stream=stream, key=key, method=method, look=look,
                        imageFormat='jpeg', nativeSensors=sensors)
            if cinematic:
                body['presentation'] = 'cinematic'
            res = client.post(args.url + '/eden/photo/frame', json=body, timeout=930)
            if cinematic and sensors:
                assert res.status_code == 400
                return
            res.raise_for_status()
            h = res.headers
            assert h['X-CityNav-Frame'] == key and int(h['X-CityNav-Tick']) == state['tick']
            assert h.get('X-CityNav-Presentation') == ('cinematic' if cinematic else None)
            assert ('X-CityNav-Native-Sensors' in h) == sensors
            if sensors:
                packet = client.get(args.url + '/eden/photo/sensors/' + key, timeout=20).json()
                assert packet['sampleTick'] == state['tick'] and len(packet['depthMeters']) == 256 * 144
                if method == 'city-native':
                    assert packet['lidar']['sampleTick'] == packet['sampleTick']
            timings = dict(item.split(';dur=') for item in h['Server-Timing'].split(', '))
            assert ('presentation' in timings) == cinematic
            mode = 'cinematic' if cinematic else 'standard'
            with Image.open(BytesIO(res.content)) as image:
                assert image.size == (960, 540) and image.format == 'JPEG'
                luma = np.asarray(image.convert('L'))
                assert np.percentile(luma, 95) - np.percentile(luma, 5) > 6
            if not sensors and state['tick'] == states[0]['tick']:
                (args.output / f'{mode}-{look}.jpg').write_bytes(res.content)
            results.append(dict(mode=mode, look=look, sensors=sensors, tick=state['tick'],
                                rendererMs=float(h['X-CityNav-Render-Ms']),
                                presentationMs=float(timings.get('presentation', 0))))

        frame(states[0], 'daylight', True, sensors=True)
        for look in args.looks:
            if look in renderer['looks']:
                frame(states[0], look, False)
            frame(states[0], look, True)
            print(args.episode, look, 'OK', flush=True)
        for state in states[1:]:
            frame(state, args.looks[-1], True)
        frame(states[0], 'daylight', False, sensors=True)
    (args.output / 'results.json').write_text(json.dumps(results, indent=2))
    moving = [row for row in results if row['tick'] != states[0]['tick']]
    if moving:
        for metric in ('rendererMs', 'presentationMs'):
            print(metric, 'median', round(statistics.median(r[metric] for r in moving), 2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8771')
    parser.add_argument('--episode', default='native-01-s14')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--looks', nargs='+', choices=SKY_HDRIS, default=list(SKY_HDRIS))
    parser.add_argument('--frames', type=int, default=20)
    check(parser.parse_args())
