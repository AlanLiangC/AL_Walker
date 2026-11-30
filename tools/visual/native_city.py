"""A resident CARLA UE5 renderer controlled by immutable CityNav states.

CARLA supplies original maps, assets and geometry sensors. CityNav remains the
owner of robot/crowd/vehicle transforms and traffic phases, with synchronous
ticks used only to evaluate the native scene and capture matched sensors.
"""
import atexit
import json
import math
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import time

import numpy as np
from fast_png import PngEncoder
from fast_jpeg import JpegEncoder
from native_vehicle_catalog import blueprints as vehicle_blueprints

PARTITIONED_TOWNS = {'Town11','Town12','Town13','Town15','Eixample','EixampleDemo'}

def carla_module(root):
    sys.path.insert(0,str(root/"python"))
    import carla
    return carla


class NativeServer:
    def __init__(self, root, gpu="3", port=24561, town="Town10HD_Opt"):
        self.root, self.port = Path(root), port
        self.carla = carla_module(self.root)
        package = self.root/"release"
        executable = next(package.glob("**/CarlaUnreal/Binaries/Linux/CarlaUnreal-Linux-Shipping"),None)
        if executable is None:
            executable = next(package.glob("**/CarlaUnreal/Binaries/Linux/CarlaUnreal"),None)
        if executable is None:
            raise FileNotFoundError("Prepared CARLA native executable is missing")
        self.runtime = self.root/"runtime"
        for name in ("saved","xdg-cache","xdg-config","xdg-data","xdg-runtime","tmp"):
            path=self.runtime/name
            path.mkdir(parents=True,exist_ok=True)
            if os.getuid()==0:
                os.chown(path,65534,65534)
        # Never attach to or stop someone else's simulator on the chosen port.
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1",port))==0:
                raise RuntimeError(f"Native simulator port {port} is already occupied")
        # Shipping builds compile out -ExecCmds and command-line INI overrides.
        # Use the generated user config under this runtime's explicit UserDir.
        config_dir=self.runtime/'saved/Saved/Config/Linux'
        config_dir.mkdir(parents=True,exist_ok=True)
        settings={'r.VSync':0,'t.MaxFPS':240,'r.ViewDistanceScale':.8,
            'r.MotionBlurQuality':0,
            'r.Shadow.Virtual.ResolutionLodBiasDirectional':0,'r.Shadow.Virtual.ResolutionLodBiasLocal':0,
            'r.Shadow.DistanceScale':1,'r.Shadow.Virtual.UseFarShadowCulling':1,
            'r.Streaming.PoolSize':8192,'r.Streaming.FullyLoadUsedTextures':0}
        config=config_dir/'Engine.ini'
        config.write_text('[SystemSettings]\n'+''.join(f'{k}={v}\n' for k,v in settings.items()))
        if os.getuid()==0:os.chown(config_dir,65534,65534);os.chown(config,65534,65534)
        args=[str(executable),"CarlaUnreal","-RenderOffScreen","-vulkan","-nosound","-unattended",
              "-NoSplash","-NoMessaging","-NoTraceServer","-nocrashreports","-corelimit=12","-quality-level=Epic",
              # Only the unused spectator viewport uses this size. Sensor
              # render targets have their own resolution and post processing.
              "-ResX=320","-ResY=180",f"-carla-rpc-port={port}",f"-graphicsadapter={gpu}",
              f"-UserDir={self.runtime/'saved'}",f"-abslog={self.runtime/'saved/native.log'}"]
        if os.getuid()==0:
            args[:0]=["setpriv","--reuid=65534","--regid=65534","--clear-groups","--pdeathsig","TERM","--"]
        env={**os.environ,"XDG_CACHE_HOME":str(self.runtime/"xdg-cache"),
             "XDG_CONFIG_HOME":str(self.runtime/"xdg-config"),"XDG_DATA_HOME":str(self.runtime/"xdg-data"),
             "XDG_RUNTIME_DIR":str(self.runtime/"xdg-runtime"),"TMPDIR":str(self.runtime/"tmp")}
        icd=Path("/etc/vulkan/icd.d/nvidia_icd.json")
        if icd.exists():env.setdefault("VK_DRIVER_FILES",str(icd))
        self.log=(self.runtime/"console.log").open("wb")
        self.process=subprocess.Popen(args,cwd=executable.parents[3],env=env,
            stdin=subprocess.DEVNULL,stdout=self.log,stderr=self.log)
        atexit.register(self.close)
        print(f'native-city: engine process {self.process.pid}',file=sys.stderr,flush=True)
        deadline=time.monotonic()+300
        while True:
            if self.process.poll() is not None:
                raise RuntimeError(f"Native UE process exited ({self.process.returncode}); see {self.runtime/'console.log'}")
            try:
                with socket.create_connection(('127.0.0.1',port),timeout=.5):pass
                self.client=self.carla.Client("127.0.0.1",port,2)
                self.client.set_timeout(3)
                self.client.get_server_version()
                break
            except (RuntimeError,OSError):
                if time.monotonic()>deadline:raise TimeoutError("Native UE startup timed out")
                time.sleep(.5)
        self.client.set_timeout(120)
        print('native-city: RPC ready',file=sys.stderr,flush=True)
        self.world=self.client.get_world()
        self.towns={Path(name).name:name for name in self.client.get_available_maps()}
        self.load_town(town)

    def load_town(self, name):
        town=Path(name).name
        if town not in self.towns:
            raise RuntimeError(f"CARLA map {town} is not installed")
        if Path(self.world.get_map().name).name!=town:
            self.world=self.client.load_world(self.towns[town])
        print('native-city: map '+self.world.get_map().name,file=sys.stderr,flush=True)
        settings=self.world.get_settings()
        settings.synchronous_mode=True;settings.fixed_delta_seconds=1/30
        settings.substepping=True;settings.max_substep_delta_time=.01;settings.max_substeps=10
        self.partitioned=town in PARTITIONED_TOWNS
        self.streaming_anchor=None
        self.anchor_location=None
        if self.partitioned:
            settings.tile_stream_distance=280
            settings.actor_active_distance=280
        self.world.apply_settings(settings)
        print('native-city: synchronous clock ready',file=sys.stderr,flush=True)
        self.world.set_pedestrians_seed(2718)
        self.world.get_spectator().set_transform(self.carla.Transform(
            self.carla.Location(z=5000),self.carla.Rotation(pitch=90)))
        self.world.tick()
        self.active_town=town
        return self.world

    def stream_at(self, x, z, height=0):
        if not self.partitioned:
            return
        # World Partition needs a hero actor as its streaming source. Keep the
        # reference actor below the scene and outside all sensor rays.
        pose=self.carla.Transform(self.carla.Location(x=x,y=z,z=height-40))
        if self.streaming_anchor is None:
            blueprint=self.world.get_blueprint_library().find('vehicle.mini.cooper')
            blueprint.set_attribute('role_name','hero')
            anchor=self.world.spawn_actor(blueprint,pose)
            anchor.set_simulate_physics(False)
            self.streaming_anchor=anchor
        else:
            self.streaming_anchor.set_transform(pose)
        self.anchor_location=(x,z)

    def close(self):
        if hasattr(self,"process") and self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill();self.process.wait()
        if hasattr(self,"log"):self.log.close()


class NativeCity:
    def __init__(self, root, gpu="3", port=24561):
        self.server=NativeServer(root,gpu,port)
        self.carla=self.server.carla;self.client=self.server.client;self.world=self.server.world
        self.root=Path(root)
        self.encoder=PngEncoder()
        self.jpeg=JpegEncoder(self.root/'jpeg-cache')
        self.bind_world()

    def bind_world(self):
        self.world=self.server.world
        self.actors={};self.sensors=[];self.sensor_key=None;self.context=None
        self.bone_rest={};self.last_pose={};self.last_transforms={}
        self.new_walkers=set();self.pose_shown=set();self.light_states={}
        self.last_camera=None;self.settled_context=None
        self.lights=list(self.world.get_actors().filter("traffic.traffic_light*"))
        for light in self.lights:light.freeze(True)
        self.blueprints=self.world.get_blueprint_library()
        self.walkers=sorted(self.blueprints.filter("walker.pedestrian.*"),key=lambda x:x.id)
        self.cars=vehicle_blueprints(self.blueprints)
        town=self.server.active_town
        map_file=self.root/'map.json' if town=='Town10HD_Opt' else self.root/'maps'/f'{town}.json'
        self.map_data=json.loads(map_file.read_text())
        signals=[c for c in self.map_data.get("crossings",[]) if c["mode"]=="signal"]
        self.light_crossings={}
        for light in self.lights:
            location=light.get_location()
            self.light_crossings[light.id]=[c["id"] for c in signals if
                math.hypot(location.x-c["center"][0],location.y-c["center"][1])<28]

    def _transform(self,eye,target):
        c=self.carla;dx=target[0]-eye[0];dy=target[2]-eye[2];dz=target[1]-eye[1]
        return c.Transform(c.Location(x=eye[0],y=eye[2],z=eye[1]),c.Rotation(
            yaw=math.degrees(math.atan2(dy,dx)),pitch=math.degrees(math.atan2(dz,math.hypot(dx,dy)))))

    def _collector(self,blueprint,transform):
        actor=self.world.spawn_actor(blueprint,transform)
        images=queue.Queue(maxsize=8)
        def put(data):
            try:images.put_nowait(data)
            except queue.Full:
                try:images.get_nowait()
                except queue.Empty:pass
                try:images.put_nowait(data)
                except queue.Full:pass
        actor.listen(put)
        self.sensors.append(actor)
        return actor,images

    def _destroy_sensors(self):
        for sensor in self.sensors:
            sensor.stop()
            sensor.destroy()
        self.sensors=[]

    def _configure_sensors(self,camera,native=False,rig=()):
        self.depth_config=next((s for s in rig if s['type']=='depth'),None)
        self.lidar_config=next((s for s in rig if s['type']=='lidar'),None)
        depth_fov=self.depth_config['fov'] if self.depth_config else camera['fov']
        lidar_range=self.lidar_config['range'] if self.lidar_config else 35
        lidar_fov=self.lidar_config['fov'] if self.lidar_config else 240
        lidar_rays=self.lidar_config['rays'] if self.lidar_config else 91
        screen_percentage=66.7 if native else 60
        key=(camera["fov"],native,depth_fov,lidar_range,lidar_fov,lidar_rays,screen_percentage)
        if key==self.sensor_key:return
        self._destroy_sensors()
        capture_hz=20 if native else 30
        settings=self.world.get_settings();settings.fixed_delta_seconds=1/capture_hz
        self.world.apply_settings(settings)
        transform=self._transform(camera["eye"],camera["target"])
        blueprint=self.blueprints.find("sensor.camera.rgb")
        for k,v in {"image_size_x":"960","image_size_y":"540","fov":str(camera["fov"]),
                    "sensor_tick":"0.0","motion_blur_intensity":"0.0","post_process_profile":"AutomotiveHDRClean",
                    "use_ray_tracing":"true",
                    "enable_dlss":"true","dlss_screen_percentage":str(screen_percentage),"lens_k":"0"}.items():
            if blueprint.has_attribute(k):blueprint.set_attribute(k,v)
        self.rgb,self.rgb_queue=self._collector(blueprint,transform)
        self.depth=self.depth_queue=None
        self.lidar=self.lidar_queue=None
        if native:
            blueprint=self.blueprints.find("sensor.camera.depth")
            for k,v in {"image_size_x":"256","image_size_y":"144","fov":str(depth_fov),"sensor_tick":"0.0"}.items():
                blueprint.set_attribute(k,v)
            self.depth,self.depth_queue=self._collector(blueprint,transform)
            blueprint=self.blueprints.find("sensor.lidar.ray_cast")
            settings={"channels":"1","upper_fov":"0","lower_fov":"0","range":str(lidar_range),
                "points_per_second":str(max(10800,math.ceil(lidar_rays*360/lidar_fov*capture_hz*2))),
                "rotation_frequency":str(capture_hz),"sensor_tick":"0.0",
                "dropoff_general_rate":"0","dropoff_intensity_limit":"0","dropoff_zero_intensity":"0"}
            for k,v in settings.items():
                if blueprint.has_attribute(k):blueprint.set_attribute(k,v)
            self.lidar,self.lidar_queue=self._collector(blueprint,transform)
        self.sensor_key=key

    def _set_weather(self,state):
        domain,look=state["domain"],state.get("look")
        effective=look or (
            "rainy-night" if domain in ("night","storm-night") else
            "light-snow" if domain=="blizzard" else
            "morning-mist" if domain=="fog" else
            "after-rain" if domain in ("wet","storm") else "daylight"
        )
        night=effective in ("rainy-night","dry-night","blue-hour")
        self.night=night
        presets={
            "daylight":     dict(cloudiness=22,sun_altitude_angle=42,sun_azimuth_angle=135,precipitation=0,precipitation_deposits=0,wetness=0,fog_density=2,fog_distance=65,fog_falloff=1.0,wind_intensity=10,scattering_intensity=1.0,mie_scattering_scale=0.03,rayleigh_scattering_scale=0.0331),
            "midday":       dict(cloudiness=8,sun_altitude_angle=76,sun_azimuth_angle=165,precipitation=0,precipitation_deposits=0,wetness=0,fog_density=1,fog_distance=80,fog_falloff=1.0,wind_intensity=8,scattering_intensity=0.8,mie_scattering_scale=0.015,rayleigh_scattering_scale=0.0331),
            "overcast":     dict(cloudiness=92,sun_altitude_angle=36,sun_azimuth_angle=130,precipitation=0,precipitation_deposits=0,wetness=0,fog_density=6,fog_distance=45,fog_falloff=1.0,wind_intensity=14,scattering_intensity=0.9,mie_scattering_scale=0.04,rayleigh_scattering_scale=0.0331),
            "after-rain":   dict(cloudiness=68,sun_altitude_angle=28,sun_azimuth_angle=115,precipitation=0,precipitation_deposits=84,wetness=95,fog_density=5,fog_distance=50,fog_falloff=1.0,wind_intensity=16,scattering_intensity=1.1,mie_scattering_scale=0.04,rayleigh_scattering_scale=0.0331),
            "morning-mist": dict(cloudiness=38,sun_altitude_angle=11,sun_azimuth_angle=85,precipitation=0,precipitation_deposits=0,wetness=18,fog_density=26,fog_distance=14,fog_falloff=1.2,wind_intensity=6,scattering_intensity=1.8,mie_scattering_scale=0.08,rayleigh_scattering_scale=0.038),
            "golden-hour":  dict(cloudiness=34,sun_altitude_angle=5.5,sun_azimuth_angle=235,precipitation=0,precipitation_deposits=0,wetness=0,fog_density=6,fog_distance=38,fog_falloff=1.0,wind_intensity=10,scattering_intensity=2.4,mie_scattering_scale=0.09,rayleigh_scattering_scale=0.048),
            "blue-hour":    dict(cloudiness=28,sun_altitude_angle=-2.2,sun_azimuth_angle=245,precipitation=0,precipitation_deposits=0,wetness=0,fog_density=8,fog_distance=32,fog_falloff=1.0,wind_intensity=8,scattering_intensity=2.0,mie_scattering_scale=0.05,rayleigh_scattering_scale=0.065),
            "rainy-night":  dict(cloudiness=88,sun_altitude_angle=-28,sun_azimuth_angle=130,precipitation=80,precipitation_deposits=88,wetness=96,fog_density=14,fog_distance=22,fog_falloff=1.0,wind_intensity=44,scattering_intensity=1.2,mie_scattering_scale=0.05,rayleigh_scattering_scale=0.0331),
            "dry-night":    dict(cloudiness=18,sun_altitude_angle=-32,sun_azimuth_angle=130,precipitation=0,precipitation_deposits=0,wetness=0,fog_density=4,fog_distance=48,fog_falloff=1.0,wind_intensity=8,scattering_intensity=0.8,mie_scattering_scale=0.03,rayleigh_scattering_scale=0.0331),
            "light-snow":   dict(cloudiness=95,sun_altitude_angle=22,sun_azimuth_angle=120,precipitation=28,precipitation_deposits=18,wetness=28,fog_density=18,fog_distance=18,fog_falloff=1.1,wind_intensity=22,scattering_intensity=1.5,mie_scattering_scale=0.06,rayleigh_scattering_scale=0.040),
        }
        params=dict(presets.get(effective,presets["daylight"]))
        if not look:
            if domain=="storm":
                params.update(cloudiness=98,precipitation=92,precipitation_deposits=92,wetness=98,fog_density=24,fog_distance=14,wind_intensity=75)
            elif domain=="storm-night":
                params.update(cloudiness=98,precipitation=95,precipitation_deposits=95,wetness=98,fog_density=28,fog_distance=12,wind_intensity=80)
            elif domain=="fog":
                params.update(cloudiness=85,fog_density=58,fog_distance=4,fog_falloff=1.4,wind_intensity=4)
            elif domain=="blizzard":
                params.update(cloudiness=100,precipitation=75,fog_density=48,fog_distance=7,wind_intensity=65)
        weather=self.carla.WeatherParameters(**params)
        self.world.set_weather(weather)

    def _update_actors(self,state,commands):
        c=self.carla;wanted={a["id"] for a in state["actors"]}
        for key in list(self.actors):
            if key not in wanted:self.actors.pop(key)[0].destroy()
        for row in state["actors"]:
            kind=row["mesh"].split(":",1)[0]
            if kind=="bike":
                # A motorcycle must never silently replace a cyclist.
                candidates=[b for b in self.blueprints.filter("vehicle.*") if "bicycle" in b.id or
                    any(name in b.id for name in ("crossbike","diamondback","gazelle","century"))]
                if not candidates:continue
            else:candidates=self.walkers if kind=="pedestrian" else self.cars
            stable=(sum((i+1)*ord(ch) for i,ch in enumerate(row["id"]))+state["seed"]*17)&0xffffffff
            yaw=math.degrees(row["yaw"])-90
            if row["id"] not in self.actors:
                blueprint=candidates[stable%len(candidates)]
                if row.get('nativeBlueprint'):
                    blueprint=next((b for b in candidates if b.id==row['nativeBlueprint']),None)
                    if blueprint is None:raise RuntimeError('Unknown native vehicle '+row['nativeBlueprint'])
                if blueprint.has_attribute("is_invincible"):blueprint.set_attribute("is_invincible","true")
                if kind!="pedestrian" and blueprint.has_attribute("color"):
                    value=row["mesh"].split(":",1)[1].lstrip("#")
                    blueprint.set_attribute("color",','.join(str(int(value[i:i+2],16)) for i in (0,2,4)))
                # Spawn in an empty staging column, then apply the canonical
                # transform in the batch below. Spawning above the destination
                # can intersect a canopy/bridge before physics is disabled.
                actor=self.world.try_spawn_actor(blueprint,c.Transform(c.Location(
                    x=0,y=0,z=1000+len(self.actors)*10),c.Rotation(yaw=yaw)))
                if actor is None:raise RuntimeError(f"Unable to spawn native actor {row['id']}")
                actor.set_simulate_physics(False)
                if kind!='pedestrian' and hasattr(actor,'set_light_state'):
                    actor.set_light_state(c.VehicleLightState(
                        c.VehicleLightState.Position|c.VehicleLightState.LowBeam
                        if self.night else c.VehicleLightState.NONE))
                bottom=actor.bounding_box.location.z-actor.bounding_box.extent.z
                offset=-bottom+(0 if kind=="pedestrian" else .015)
                self.actors[row["id"]]=(actor,offset)
                if kind=='pedestrian':self.new_walkers.add(actor.id)
            actor,offset=self.actors[row["id"]]
            target=(row['x'],row['z'],row['y']+offset,yaw)
            if self.last_transforms.get(actor.id)!=target:
                commands.append(c.command.ApplyTransform(actor.id,c.Transform(c.Location(
                    x=row["x"],y=row["z"],z=row["y"]+offset),c.Rotation(yaw=yaw))))
                self.last_transforms[actor.id]=target
            if kind=="pedestrian" and actor.id not in self.new_walkers:
                distance=math.hypot(row['x']-state['camera']['eye'][0],row['z']-state['camera']['eye'][2])
                if distance<35:self._pose(actor,row,16 if distance>12 else 32)

    def _pose(self,actor,row,steps=32):
        # Explicit bone poses keep the native people attached to canonical
        # CityNav transforms instead of letting an independent walker AI move.
        if actor.id not in self.bone_rest:
            actor.get_pose_from_animation()
            bones=actor.get_bones().bone_transforms
            if not bones:return
            self.bone_rest[actor.id]={b.name:b.relative for b in bones}
        phase=row.get("walkPhase")
        pose_key=None if phase is None else round(phase*steps)
        if actor.id in self.last_pose and self.last_pose[actor.id]==pose_key:return
        self.last_pose[actor.id]=pose_key
        wave=0 if phase is None else math.sin(phase*math.tau)
        changes=[];c=self.carla
        for name,rest in self.bone_rest[actor.id].items():
            lower=name.lower();angle=0
            side=-1 if lower.endswith('__r') or lower.endswith('_r') else 1
            if 'thigh' in lower:angle=wave*side*24
            elif 'leg' in lower and 'thigh' not in lower:angle=max(0,-wave*side)*30
            elif 'arm' in lower and 'fore' not in lower:angle=-wave*side*15
            else:continue
            rotation=c.Rotation(pitch=rest.rotation.pitch+angle,yaw=rest.rotation.yaw,roll=rest.rotation.roll)
            changes.append((name,c.Transform(rest.location,rotation)))
        if changes:
            actor.set_bones(c.WalkerBoneControlIn(changes))
            if actor.id not in self.pose_shown:
                actor.show_pose()
                self.pose_shown.add(actor.id)

    @staticmethod
    def _matched(images,frame):
        deadline=time.monotonic()+30
        while True:
            image=images.get(timeout=max(.01,deadline-time.monotonic()))
            if image.frame==frame:return image
            if image.frame>frame:raise RuntimeError("Native camera skipped the requested frame")

    def capture(self,state):
        start=time.perf_counter()
        town=Path(state.get('nativeMap','Town10HD_Opt')).name
        if town!=self.server.active_town:
            self._destroy_sensors()
            self.server.load_town(town)
            self.bind_world()
        context=(state["episodeId"],state["seed"],state["domain"],state.get("look"))
        camera=state['camera']
        previous_key=self.sensor_key
        camera_cut=self.last_camera is None or math.dist(camera['eye'],self.last_camera['eye'])>3
        if self.last_camera is not None:
            a=np.subtract(camera['target'],camera['eye']);b=np.subtract(self.last_camera['target'],self.last_camera['eye'])
            camera_cut=camera_cut or np.dot(a,b)<.5*np.linalg.norm(a)*np.linalg.norm(b)
        self.last_camera=camera
        if self.server.partitioned:
            x,y,z=camera['eye']
            anchor=self.server.anchor_location
            if anchor is None or math.dist(anchor,(x,z))>25:
                self.server.stream_at(x,z,y)
        if context!=self.context:
            self._set_weather(state)
            for actor,_ in self.actors.values():actor.destroy()
            self.actors.clear()
            self.bone_rest.clear()
            self.last_pose.clear()
            self.last_transforms.clear()
            self.new_walkers.clear()
            self.pose_shown.clear()
            self.context=context
        native=bool(state.get("nativeSensors"))
        self._configure_sensors(state["camera"],native,state.get('nativeRig',()))
        transform=self._transform(state["camera"]["eye"],state["camera"]["target"])
        commands=[self.carla.command.ApplyTransform(self.rgb.id,transform)]
        if self.depth:
            camera=self.depth_config['camera'] if self.depth_config else state['camera']
            commands.append(self.carla.command.ApplyTransform(self.depth.id,
                self._transform(camera['eye'],camera['target'])))
        if self.lidar:
            camera=self.lidar_config['camera'] if self.lidar_config else state['camera']
            commands.append(self.carla.command.ApplyTransform(self.lidar.id,
                self._transform(camera['eye'],camera['target'])))
        self._update_actors(state,commands)
        # All native lights are frozen; only the authoritative task phase changes them.
        for light in self.lights:
            pedestrian_green=any(state["signals"].get(key,False) for key in self.light_crossings[light.id])
            if self.light_states.get(light.id)!=pedestrian_green:
                light.set_state(self.carla.TrafficLightState.Red if pedestrian_green else self.carla.TrafficLightState.Green)
                self.light_states[light.id]=pedestrian_green
        updated=time.perf_counter()
        errors=[r.error for r in self.client.apply_batch_sync(commands,False) if r.has_error()]
        if errors:raise RuntimeError(errors[0])
        frame=self.world.tick()
        if self.new_walkers:
            self.new_walkers.clear()
            for row in state['actors']:
                actor,_=self.actors.get(row['id'],(None,0))
                if actor and row['mesh'].startswith('pedestrian:'):
                    self._pose(actor,row)
        if camera_cut or previous_key!=self.sensor_key or context!=getattr(self,'settled_context',None):
            # Reset/teleport and sensor changes invalidate temporal history.
            # Settle without advancing the authoritative CityNav clock.
            for _ in range(12):frame=self.world.tick()
            self.settled_context=context
        image=self._matched(self.rgb_queue,frame)
        pixels=np.frombuffer(image.raw_data,dtype=np.uint8).reshape(image.height,image.width,4)
        native_data=None
        if self.depth:
            depth=self._matched(self.depth_queue,frame)
            rgba=np.frombuffer(depth.raw_data,dtype=np.uint8).reshape(depth.height,depth.width,4).astype(np.float32)
            meters=(rgba[...,2]+256*rgba[...,1]+65536*rgba[...,0])*(1000/16777215)
            native_data={"frame":frame,"sampleTick":state["tick"],"width":256,"height":144,
                         "depthMeters":meters.astype(np.float64).round(4).reshape(-1).tolist(),
                         "synchronous":True,"depthSensorId":self.depth_config['id'] if self.depth_config else None,
                         "depthEncoding":"meters-carla-packed24"}
            def intrinsics(width,height,fov):
                focal=width/(2*math.tan(math.radians(fov)/2))
                return {'width':width,'height':height,'fx':focal,'fy':focal,'cx':width/2,'cy':height/2}
            native_data['rgbIntrinsics']=intrinsics(960,540,state['camera']['fov'])
            native_data['depthIntrinsics']=intrinsics(256,144,
                self.depth_config['fov'] if self.depth_config else state['camera']['fov'])
            scan=self._matched(self.lidar_queue,frame)
            cloud=np.frombuffer(scan.raw_data,dtype=np.float32).reshape(-1,4)
            angles=np.arctan2(cloud[:,1],cloud[:,0]);distances=np.linalg.norm(cloud[:,:3],axis=1)
            fov=math.radians(self.lidar_config['fov'] if self.lidar_config else 240)
            rays=self.lidar_config['rays'] if self.lidar_config else 91
            maximum=self.lidar_config['range'] if self.lidar_config else 35
            bins=np.rint((angles+fov/2)/fov*(rays-1)).astype(int)
            ranges=np.full(rays,maximum,dtype=np.float32)
            valid=(bins>=0)&(bins<rays)
            np.minimum.at(ranges,bins[valid],distances[valid])
            native_data['lidar']={'ranges':ranges.astype(np.float64).round(4).tolist(),'angleMin':-fov/2,
                'angleStep':fov/(rays-1),'maxRange':maximum,'sampleTick':state['tick'],
                'sensorId':self.lidar_config['id'] if self.lidar_config else None,
                'mount':'configured-lidar' if self.lidar_config else 'rgb-camera','frame':frame}
        captured=time.perf_counter();jpeg=state.get("imageFormat")=="jpeg"
        if jpeg:
            data=self.jpeg.encode(pixels)
        else:data=self.encoder.encode(pixels[...,2::-1].copy())
        end=time.perf_counter()
        return {"ms":(end-start)*1000,"timings":{"state":(updated-start)*1000,
            "renderReadback":(captured-updated)*1000,"encode":(end-captured)*1000},
            "contentType":"image/jpeg" if jpeg else "image/png","nativeFrame":frame,
            **({"nativeSensors":native_data} if native_data else {})},data

    def close(self):
        for actor in self.sensors:
            try:actor.stop();actor.destroy()
            except RuntimeError:pass
        for actor,_ in self.actors.values():
            try:actor.destroy()
            except RuntimeError:pass
        self.server.close()
        self.encoder.close()
