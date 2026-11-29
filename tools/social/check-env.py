"""Verify clean Gym observations and optional matched native RGB/depth/LiDAR."""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import numpy as np
from gymnasium.utils.env_checker import check_env
from PIL import Image
from services.social import CityNavSocialEnv


def check(args):
    env=CityNavSocialEnv(episode='transit-07-s01')
    try:check_env(env,skip_render_check=True)
    finally:env.close()
    result={'gymnasiumCheck':True}
    if args.endpoint:
        sensors=[{'id':'front','type':'rgb','height':.66,'forward':.25,'fov':86},
                 {'id':'depth','type':'depth','height':.66,'forward':.25,'fov':86},
                 {'id':'scan','type':'lidar','height':.55,'fov':240,'range':35,'rays':361},
                 {'id':'imu','type':'imu'},{'id':'gps','type':'gps'}]
        env=CityNavSocialEnv(episode='native-01-s01',endpoint=args.endpoint,
                            method='city-native',sensors=sensors)
        try:
            obs,info=env.reset(seed=1729)
            frames=[];latencies=[]
            for i in range(args.steps):
                start=time.perf_counter()
                obs,reward,terminated,truncated,info=env.step(np.array([.08,0,0],np.float32))
                latencies.append((time.perf_counter()-start)*1000)
                frames.append(info['nativeSensorFrame'])
                assert info['simTick']==i+1 and info['synchronousNative']
                assert env.observation_space.contains(obs)
                assert np.isfinite(obs['depth']).all() and np.isfinite(obs['lidar']).all()
                assert not terminated and not truncated,info
            assert len(set(frames))==len(frames)
            assert (obs['lidar_mask']==1).sum()==361
            assert (obs['lidar']<.99).sum()>20
            assert np.percentile(obs['depth'],10)<30
            assert obs['rgb'].std()>20
            args.output.mkdir(parents=True,exist_ok=True)
            Image.fromarray(obs['rgb']).save(args.output/'native-rgb.png')
            np.savez_compressed(args.output/'native-ranges.npz',depth=obs['depth'],
                                lidar=obs['lidar'],mask=obs['lidar_mask'])
            result['native']={'steps':args.steps,'lastSimTick':info['simTick'],
                'sameFrameRgbDepthLidar':True,'rgbShape':list(obs['rgb'].shape),
                'depthShape':list(obs['depth'].shape),'lidarRays':int(obs['lidar_mask'].sum()),
                'medianStepMs':float(np.median(latencies)),'p95StepMs':float(np.percentile(latencies,95)),
                'stepsPerSecond':1000/float(np.mean(latencies))}
        finally:env.close()
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/'env.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint',help='Photo service base URL, e.g. http://127.0.0.1:8788')
    parser.add_argument('--steps',type=int,default=30)
    parser.add_argument('--output',type=Path,default=Path('.eden/results/native-city/gym'))
    check(parser.parse_args())
