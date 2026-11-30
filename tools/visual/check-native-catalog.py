"""Verify native UE scene coverage with synchronized sensor captures."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4

import numpy as np
from PIL import Image
import requests


STATES = """
import { CityEngine } from './src/engine.mjs';
import { sceneCatalog,episodeCatalog,challengeCatalog,socialCatalog } from './src/scene-families.mjs';
import { visualState } from './src/visual-state.mjs';
import { forward } from './src/math.mjs';
const all=process.argv.includes('--all-episodes');
const extended=process.argv.includes('--extended');
const scenes=sceneCatalog.filter(scene=>scene.family==='native');
const cases=scenes.flatMap(scene=>{
  const list=[...episodeCatalog,...challengeCatalog,...socialCatalog].filter(ep=>ep.sceneId===scene.id&&
    (!extended||ep.routeTier==='extended'));
  const sample=list.find(ep=>ep.id===scene.id+(extended?'-e21':'-e02'));
  return (all?[sample,...list.filter(ep=>ep!==sample)]:[sample]).map(ep=>{
    const engine=new CityEngine({episodeId:ep.id});
    const {x,y,z,yaw}=engine.player,[dx,dz]=forward(yaw);
    return visualState(engine,{eye:[x,y+.66,z],target:[x+4*dx,y+.60,z+4*dz],fov:70,far:160});
  });
});
console.log(JSON.stringify(cases));
"""


def check(args):
    root = Path(__file__).resolve().parents[2]
    flags = ['--all-episodes'] if args.all_episodes else []
    if args.extended:
        flags.append('--extended')
    cases = json.loads(subprocess.check_output(
        ['node', '--input-type=module', '--eval', STATES, '--', *flags], cwd=root, text=True))
    expected = {state['scene'] for state in cases}
    if args.scene:
        if not set(args.scene)<=expected:
            raise ValueError('Unknown native scene in --scene')
        cases = [state for state in cases if state['scene'] in args.scene]
    args.output.mkdir(parents=True, exist_ok=True)
    records = []
    samples = set()
    with requests.Session() as client, (args.output/'frames.jsonl').open('w',buffering=1) as progress:
        client.trust_env = False
        profile = client.get(args.url+'/eden/photo/config', timeout=15)
        profile.raise_for_status()
        native = next(method for method in profile.json()['methods'] if method['id']=='city-native')
        assert {state['scene'] for state in cases} <= set(native['scenes']), native['scenes']
        for state in cases:
            scene, episode = state['scene'], state['episodeId']
            key = str(uuid4())
            sensors = scene not in samples
            start = time.perf_counter()
            response = client.post(args.url+'/eden/photo/frame', json=state | {
                'method':'city-native', 'key':key, 'nativeSensors':sensors}, timeout=420)
            if not response.ok:
                raise RuntimeError(f'{episode}: {response.status_code} {response.text[:500]}')
            assert response.headers['X-CityNav-Frame']==key, episode
            assert int(response.headers['X-CityNav-Tick'])==state['tick'], episode
            with Image.open(BytesIO(response.content)) as frame:
                assert frame.size==(960,540), episode
                luma = np.asarray(frame.convert('L'))
                contrast = float(np.percentile(luma,95)-np.percentile(luma,5))
                assert contrast>5, (episode,contrast)
            if sensors:
                payload = client.get(args.url+'/eden/photo/sensors/'+key, timeout=15)
                payload.raise_for_status()
                sample = payload.json()
                assert sample['synchronous'] and sample['sampleTick']==sample['lidar']['sampleTick']==state['tick'], episode
                assert sample['frame']==sample['lidar']['frame'], episode
                assert len(sample['depthMeters'])==sample['width']*sample['height'], episode
                assert any(.1<d<50 for d in sample['depthMeters']), episode
                assert len(sample['lidar']['ranges'])>=8, episode
                (args.output/f'{scene}.png').write_bytes(response.content)
                samples.add(scene)
            record = {'episode':episode, 'scene':scene, 'map':state['nativeMap'], 'sensors':sensors,
                      'frameMs':round((time.perf_counter()-start)*1000), 'contrast':round(contrast,2)}
            records.append(record)
            progress.write(json.dumps(record,ensure_ascii=False)+'\n')
            if sensors or len(records)%20==0:
                print(json.dumps(record,ensure_ascii=False), flush=True)
    (args.output/'catalog.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')
    print(f'{len(records)} native episode frames verified across {len(samples)} districts',flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='http://127.0.0.1:8771')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--all-episodes',action='store_true')
    parser.add_argument('--extended',action='store_true',help='Use the long-distance episode set')
    parser.add_argument('--scene',action='append',help='Include only this district')
    check(parser.parse_args())
