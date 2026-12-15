"""Gymnasium adapter for CityNav social navigation; native RGB is opt-in.

Each environment owns one Node simulation process. Diagnostics stay in info;
the policy observation contains only sensor arrays, validity masks and route.
Native camera/range channels use the requested simulation tick synchronously.
"""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import uuid

import gymnasium as gym
import numpy as np
from PIL import Image
import requests


class CityNavSocialEnv(gym.Env):
    metadata = {"render_modes": ["rgb_array"], "render_fps": 20}

    def __init__(self, episode="transit-07-s01", robot="go2", *, endpoint=None,
                 method=None, ticks=1, sensors=None, render_mode=None, presentation=None):
        super().__init__()
        if not isinstance(ticks, int) or not 1 <= ticks <= 20:
            raise ValueError("ticks must be between 1 and 20")
        method=method or ('city-native' if episode.startswith('native-') else 'city-ue')
        if presentation not in (None, 'standard', 'cinematic'):
            raise ValueError('Unknown lighting mode')
        self.presentation = presentation
        self.episode, self.robot, self.endpoint = episode, robot, endpoint
        self.method, self.ticks, self.sensors, self.render_mode = method, ticks, sensors, render_mode
        self.action_space = gym.spaces.Box(-1, 1, shape=(3,), dtype=np.float32)
        self.observation_space = gym.spaces.Dict({
            "lidar":gym.spaces.Box(0,1,(361,),np.float32),
            "lidar_mask":gym.spaces.MultiBinary(361),
            "imu":gym.spaces.Box(-np.inf,np.inf,(6,),np.float32),
            "gps":gym.spaces.Box(-np.inf,np.inf,(4,),np.float32),
            "route":gym.spaces.Box(-np.inf,np.inf,(64,2),np.float32),
            "route_mask":gym.spaces.MultiBinary(64),
            **({"rgb": gym.spaces.Box(0,255,(540,960,3),np.uint8)} if endpoint else {}),
            **({"depth":gym.spaces.Box(0,1000,(144,256),np.float32)}
                if endpoint and method in ('city-native','city-ue') and sensors and any(s['type']=='depth' for s in sensors) else {}),
        })
        self._process = None
        self._sequence = 0
        self._stream = str(uuid.uuid4())
        self._http = requests.Session()
        self._http.trust_env = False
        self._last_image = None

    def _call(self, command, **payload):
        if self._process is None:
            root = Path(__file__).resolve().parents[2]
            self._process = subprocess.Popen(["node", str(root/"tools/social/worker.mjs")], cwd=root,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._sequence += 1
        request = {"id":self._sequence, "command":command, **payload}
        self._process.stdin.write(json.dumps(request,allow_nan=False)+"\n")
        self._process.stdin.flush()
        line = self._process.stdout.readline()
        if not line:
            raise RuntimeError("CityNav simulation worker exited")
        result = json.loads(line)
        if result.get("id") != self._sequence or "error" in result:
            raise RuntimeError(result.get("error","Invalid simulation response"))
        messages=result["observation"]
        observation={"lidar":np.ones(361,dtype=np.float32),"lidar_mask":np.zeros(361,dtype=np.int8),
            "imu":np.zeros(6,dtype=np.float32),"gps":np.zeros(4,dtype=np.float32),
            "route":np.zeros((64,2),dtype=np.float32),"route_mask":np.zeros(64,dtype=np.int8)}
        for measurement in messages["sensors"]:
            if not measurement.get("available"):continue
            if measurement["type"]=="lidar":
                ranges=np.asarray(measurement["ranges"],dtype=np.float32)[:361]
                observation["lidar"][:len(ranges)]=np.clip(ranges/measurement["maxRange"],0,1)
                observation["lidar_mask"][:len(ranges)]=1
            elif measurement["type"]=="imu":
                observation["imu"][:]=measurement["angularVelocity"]+measurement["specificForce"]
            elif measurement["type"]=="gps" and measurement.get("fix"):
                observation["gps"][:]=measurement["localPosition"]+[1]
        route=np.asarray(messages["mission"]["route"],dtype=np.float32)
        if len(route)>64:route=route[np.linspace(0,len(route)-1,64).astype(int)]
        observation["route"][:len(route)]=route
        observation["route_mask"][:len(route)]=1
        if self.endpoint:
            key = str(uuid.uuid4())
            capture_sensors = self.method=='city-native' or 'depth' in self.observation_space.spaces
            response = self._http.post(self.endpoint.rstrip("/")+"/eden/photo/frame", json={
                **result["visual"], "key":key,"stream":self._stream,"method":self.method,
                **({"presentation":self.presentation} if self.presentation else {}),
                **({"nativeSensors":True} if capture_sensors else {})}, timeout=900)
            response.raise_for_status()
            if (response.headers.get("X-CityNav-Frame") != key or
                    response.headers.get("X-CityNav-Tick") != str(result["info"]["simTick"])):
                raise RuntimeError("Native observation does not match the simulation tick")
            lighting = response.headers.get('X-CityNav-Presentation')
            if self.presentation and lighting != self.presentation:
                raise RuntimeError('Renderer did not apply the requested lighting')
            if lighting:
                result['info']['presentation'] = lighting
            self._last_image = np.asarray(Image.open(BytesIO(response.content)).convert("RGB"),dtype=np.uint8)
            observation["rgb"] = self._last_image.copy()
            if capture_sensors:
                native=self._http.get(self.endpoint.rstrip('/')+'/eden/photo/sensors/'+key,timeout=30)
                native.raise_for_status();native=native.json()
                if native['sampleTick']!=result['info']['simTick']:
                    raise RuntimeError('Native range sensors do not match the RGB tick')
                if self.method=='city-native':
                    ranges=np.asarray(native['lidar']['ranges'],dtype=np.float32)[:361]
                    observation['lidar'][:]=1;observation['lidar_mask'][:]=0
                    observation['lidar'][:len(ranges)]=np.clip(ranges/native['lidar']['maxRange'],0,1)
                    observation['lidar_mask'][:len(ranges)]=1
                    result['info']['nativeSensorFrame']=native['frame']
                if 'depth' in self.observation_space.spaces:
                    observation['depth']=np.asarray(native['depthMeters'],dtype=np.float32).reshape(144,256)
                result['info']['synchronousNative']=True
        return observation, result

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        options = options or {}
        config = {"episodeId":options.get("episode",self.episode), "robotId":self.robot}
        if self.endpoint and self.method=='city-native':config['synchronousNative']=True
        config["seed"] = int(self.np_random.integers(0,2**32)) if seed is None else int(seed)
        if options.get("domain") is not None:config["domain"]=options["domain"]
        if self.sensors is not None:
            config["sensors"] = self.sensors
        self._stream = str(uuid.uuid4())
        observation, result = self._call("reset", config=config)
        return observation, result["info"]

    def step(self, action):
        action = np.asarray(action,dtype=np.float32)
        if action.shape != (3,) or not np.isfinite(action).all() or (np.abs(action)>1).any():
            raise ValueError("action must be finite [throttle, turn, brake] in [-1,1]")
        observation, result = self._call("step", action={"throttle":float(action[0]),
            "turn":float(action[1]),"brake":bool(action[2]>.5)}, ticks=self.ticks)
        return observation, result["reward"], result["terminated"], result["truncated"], result["info"]

    def render(self):
        return None if self._last_image is None else self._last_image.copy()

    def close(self):
        if self._process is not None:
            try:
                self._process.stdin.write('{"command":"close"}\n')
                self._process.stdin.flush()
                self._process.wait(timeout=3)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                self._process.kill()
                self._process.wait()
            self._process.stdin.close()
            self._process.stdout.close()
            self._process = None
        self._http.close()
