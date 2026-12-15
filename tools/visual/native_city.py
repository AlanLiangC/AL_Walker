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
        self.root, self.port = Path(root).resolve(), port
        self.carla = carla_module(self.root)
        package = self.root/"release"
        executable = next(package.glob("**/CarlaUnreal/Binaries/Linux/CarlaUnreal-Linux-Shipping"),None)
        if executable is None:
            executable = next(package.glob("**/CarlaUnreal/Binaries/Linux/CarlaUnreal"),None)
        if executable is None:
            raise FileNotFoundError("Prepared CARLA native executable is missing")
        self.runtime = self.root/("runtime" if port==24561 else f"runtime-{port}")
        self.runtime.mkdir(parents=True,exist_ok=True)
        if os.getuid()==0:
            os.chown(self.runtime,65534,65534)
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
        settings={
            'r.VSync':0,'t.MaxFPS':240,
            'r.ViewDistanceScale':1.0,
            'r.MotionBlurQuality':0,
            'r.DepthOfFieldQuality':0,
            'r.SceneColorFringeQuality':0,
            'r.LensFlareQuality':0,
            'r.Tonemapper.Sharpen':0.5,
            'r.MaxAnisotropy':16,
            'r.VT.MaxAnisotropy':16,
            'r.MipMapLODBias':-0.25,
            'r.Streaming.MipBias':0,
            'r.Streaming.Boost':2,
            'r.Shadow.Virtual.ResolutionLodBiasDirectional':0,
            'r.Shadow.Virtual.ResolutionLodBiasLocal':0,
            'r.Shadow.DistanceScale':1,'r.Shadow.Virtual.UseFarShadowCulling':1,
            'r.Streaming.PoolSize':8192,'r.Streaming.FullyLoadUsedTextures':0,
        }
        config=config_dir/'Engine.ini'
        config.write_text('[SystemSettings]\n'+''.join(f'{k}={v}\n' for k,v in settings.items()))
        if os.getuid()==0:
            for p in (self.runtime/'saved/Saved',self.runtime/'saved/Saved/Config',config_dir,config):
                os.chown(p,65534,65534)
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


def _wrap_deg(angle):
    return ((angle + 180.0) % 360.0) - 180.0


def _aligned_depth(camera, sensor):
    """CARLA uses a pinhole camera. The target's distance does not affect its pose."""
    if not sensor:
        return True
    other=sensor['camera']
    if sensor['fov']!=camera['fov'] or math.dist(camera['eye'],other['eye'])>1e-5:
        return False
    a=np.subtract(camera['target'],camera['eye'])
    b=np.subtract(other['target'],other['eye'])
    length_a,length_b=math.hypot(*a),math.hypot(*b)
    return length_a>0 and length_b>0 and math.dist(a/length_a,b/length_b)<1e-6


def _depth_meters(image):
    rgba=np.frombuffer(image.raw_data,dtype=np.uint8).reshape(image.height,image.width,4).astype(np.float32)
    return (rgba[...,2]+256*rgba[...,1]+65536*rgba[...,0])*(1000/16777215)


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
        self.carla_map=self.world.get_map()
        self.actors={};self.sensors=[];self.sensor_key=None;self.context=None
        self.episode_context=None
        self.actor_motion={};self.last_transforms={};self.last_walker_cmd={}
        self.ground_cache={}
        self.road_height_offsets={}
        self.light_states={};self.fixed_dt=1/30
        self.night=False;self.weather_look="daylight";self.weather_domain="ideal"
        self.cinematic=False
        self.original_lights=[]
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

    def _depth_sensor(self,transform,fov):
        blueprint=self.blueprints.find("sensor.camera.depth")
        for k,v in {"image_size_x":"256","image_size_y":"144","fov":str(fov),"sensor_tick":"0.0"}.items():
            blueprint.set_attribute(k,v)
        return self._collector(blueprint,transform)

    def _configure_sensors(self,camera,native=False,rig=()):
        if not native:
            rig=()
        self.depth_config=next((s for s in rig if s['type']=='depth'),None)
        self.lidar_config=next((s for s in rig if s['type']=='lidar'),None)
        depth_fov=self.depth_config['fov'] if self.depth_config else camera['fov']
        lidar_range=self.lidar_config['range'] if self.lidar_config else 35
        lidar_fov=self.lidar_config['fov'] if self.lidar_config else 240
        lidar_rays=self.lidar_config['rays'] if self.lidar_config else 91
        screen_percentage=100
        # Share the normal RGB-D rig's depth. A displaced policy camera must never
        # determine which objects occlude the atmosphere in the RGB view.
        separate_depth=self.cinematic and not _aligned_depth(camera,self.depth_config)
        key=(camera["fov"],native,depth_fov,lidar_range,lidar_fov,lidar_rays,screen_percentage,
             self.cinematic,separate_depth)
        if key==self.sensor_key:return
        self._destroy_sensors()
        capture_hz=20 if native else 30
        self.fixed_dt=1/capture_hz
        settings=self.world.get_settings();settings.fixed_delta_seconds=self.fixed_dt
        self.world.apply_settings(settings)
        transform=self._transform(camera["eye"],camera["target"])
        blueprint=self.blueprints.find("sensor.camera.rgb")
        for k,v in {"image_size_x":"960","image_size_y":"540","fov":str(camera["fov"]),
                    "sensor_tick":"0.0","motion_blur_intensity":"0.0","post_process_profile":"AutomotiveHDRClean",
                    "use_ray_tracing":"true",
                    "enable_dlss":"false","dlss_screen_percentage":str(screen_percentage),"lens_k":"0"}.items():
            if blueprint.has_attribute(k):blueprint.set_attribute(k,v)
        self.rgb,self.rgb_queue=self._collector(blueprint,transform)
        self.depth=self.depth_queue=None
        self.lens_depth=self.lens_depth_queue=None
        self.lidar=self.lidar_queue=None
        if native or self.cinematic:
            self.depth,self.depth_queue=self._depth_sensor(transform,depth_fov)
        if separate_depth:
            self.lens_depth,self.lens_depth_queue=self._depth_sensor(transform,camera['fov'])
        if native:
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
        effective=look or state.get("episodeLook") or (
            "rainy-night" if domain in ("night","storm-night") else
            "light-snow" if domain=="blizzard" else
            "morning-mist" if domain=="fog" else
            "after-rain" if domain in ("wet","storm") else "daylight"
        )
        night=effective in ("rainy-night","dry-night","blue-hour")
        self.night=night
        self.weather_look=effective
        self.weather_domain=domain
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
        if self.cinematic:
            # The presentation pass projects precipitation from CityNav time.
            # Keep native wet materials, but suppress the built-in rain sprites.
            params.update(precipitation=0)
            if effective=='light-snow':
                params.update(wetness=0,precipitation_deposits=0,cloudiness=88)
            elif effective=='golden-hour':
                params.update(sun_altitude_angle=6.6,sun_azimuth_angle=326,cloudiness=14)
            elif effective=='rainy-night' and (look or domain!='storm-night'):
                params.update(wetness=100,precipitation_deposits=95,cloudiness=57)
            elif effective=='after-rain' and (look or domain!='storm'):
                params.update(cloudiness=34,sun_altitude_angle=23)
        weather=self.carla.WeatherParameters(**params)
        self.world.set_weather(weather)
        if self.cinematic or self.original_lights:
            self._street_lights()

    def _street_lights(self):
        """Apply lamp settings together, including when the first capture is at night."""
        manager=self.world.get_lightmanager()
        for lights,levels,colors in self.original_lights:
            manager.set_intensities(lights,levels)
            manager.set_colors(lights,colors)
            if not self.night:
                manager.turn_off(lights)
        self.original_lights.clear()
        if not (self.cinematic and self.night):
            return
        wet=self.weather_look=='rainy-night'
        for group,scale,tint in (
            (self.carla.LightGroup.Street,2.5 if wet else 1.65,(255,200,147) if wet else (255,177,96)),
            (self.carla.LightGroup.Building,3.1,(255,187,110)),
        ):
            lights=manager.get_all_lights(group)
            if lights:
                levels=[light.intensity for light in lights]
                self.original_lights.append((lights,levels,[light.color for light in lights]))
                manager.set_intensities(lights,[level*scale for level in levels])
                manager.set_color(lights,self.carla.Color(*tint))
                manager.turn_on(lights)

    def _ground_z(self,x,y,z,kind):
        if kind=="pedestrian":return y
        key=(round(x*2),round(z*2),round(y))
        if key not in self.ground_cache:
            c=self.carla
            wp=self.carla_map.get_waypoint(c.Location(x=x,y=z,z=y),
                project_to_road=True,lane_type=c.LaneType.Driving)
            if wp is not None and math.hypot(wp.transform.location.x-x,wp.transform.location.y-z)<3.5:
                gz=float(wp.transform.location.z)
                surface=(wp.road_id,wp.lane_id,round(wp.s/4),round(gz))
                if surface not in self.road_height_offsets:
                    # OpenDRIVE and the rendered pavement can differ by several
                    # centimeters. Calibrate each lane segment against its actual road mesh.
                    hits=self.world.cast_ray(c.Location(x=x,y=z,z=gz+.35),c.Location(x=x,y=z,z=gz-.35))
                    road_heights=[hit.location.z for hit in hits if hit.label in (c.CityObjectLabel.Roads,c.CityObjectLabel.RoadLines)]
                    self.road_height_offsets[surface]=min(road_heights,key=lambda h:abs(h-gz))-gz if road_heights else 0.0
                self.ground_cache[key]=gz+self.road_height_offsets[surface]
            else:
                self.ground_cache[key]=None
        gz=self.ground_cache[key]
        if gz is None:return y
        return gz if abs(gz-y)<2.2 else y

    def _vehicle_base_lights(self):
        vls=self.carla.VehicleLightState
        look,domain=self.weather_look,self.weather_domain
        if self.night or domain in ("night","storm-night"):
            bits=vls.Position|vls.LowBeam
        elif look in ("morning-mist","light-snow") or domain in ("fog","blizzard"):
            bits=vls.Position|vls.LowBeam|vls.Fog
        elif look in ("after-rain","golden-hour") or domain in ("wet","storm"):
            bits=vls.Position|vls.LowBeam
        elif look=="overcast":
            bits=vls.Position
        else:
            bits=vls.NONE
        return int(bits)

    def _update_actors(self,state,commands):
        c=self.carla;wanted={a["id"] for a in state["actors"]}
        for key in list(self.actors):
            if key not in wanted:
                actor,_=self.actors.pop(key)
                self.actor_motion.pop(key,None)
                self.last_transforms.pop(actor.id,None)
                self.last_walker_cmd.pop(actor.id,None)
                actor.destroy()
        cam_eye=state['camera']['eye']
        cam_tgt=state['camera']['target']
        cfx=cam_tgt[0]-cam_eye[0];cfz=cam_tgt[2]-cam_eye[2]
        cfn=math.hypot(cfx,cfz) or 1.0
        cfx/=cfn;cfz/=cfn
        tick=state.get('tick',0)
        render_time=state.get('renderTime')
        base_lights=self._vehicle_base_lights()
        vls=c.VehicleLightState
        vwl=getattr(c,'VehicleWheelLocation',None)
        for row in state["actors"]:
            kind=row["mesh"].split(":",1)[0]
            if kind=="bike":
                # A motorcycle must never silently replace a cyclist.
                candidates=[b for b in self.blueprints.filter("vehicle.*") if "bicycle" in b.id or
                    any(name in b.id for name in ("crossbike","diamondback","gazelle","century"))]
                if not candidates:continue
            else:candidates=self.walkers if kind=="pedestrian" else self.cars
            stable=(sum((i+1)*ord(ch) for i,ch in enumerate(row["id"]))+state["seed"]*17)&0xffffffff
            target_yaw=math.degrees(row["yaw"])-90.0
            spawned=row["id"] not in self.actors
            if spawned:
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
                    x=0,y=0,z=1000+len(self.actors)*10),c.Rotation(yaw=target_yaw)))
                if actor is None:raise RuntimeError(f"Unable to spawn native actor {row['id']}")
                actor.set_simulate_physics(False)
                bb=actor.bounding_box
                bottom=bb.location.z-bb.extent.z
                if kind=="pedestrian":
                    # Short/child rigs (0051/0052) have a higher capsule bottom offset (~29mm)
                    # than adult rigs (~4mm). Subtract it so shoes stay flush on pavement.
                    offset=-bottom-(0.029 if abs(bb.location.z)>=0.2 else 0.004)
                elif kind=="bike":
                    offset=max(0.0,-bottom)
                else:
                    offset=max(-0.005,-bottom-0.008)
                wheel_radius=0.34
                wheel_override=False
                if kind not in ("pedestrian","bike") and hasattr(actor,"set_wheel_animation_override"):
                    try:
                        phys=actor.get_physics_control()
                        if phys.wheels:
                            r_cm=getattr(phys.wheels[0],"wheel_radius",getattr(phys.wheels[0],"radius",34.0))
                            if r_cm>5.0:wheel_radius=r_cm/100.0
                        actor.set_wheel_animation_override(True)
                        wheel_override=True
                    except (RuntimeError,AttributeError):
                        wheel_override=False
                if kind!="pedestrian" and hasattr(actor,"set_light_state"):
                    commands.append(c.command.SetVehicleLightState(actor.id,vls(base_lights)))
                self.actors[row["id"]]=(actor,offset)
                ground_y=self._ground_z(row["x"],row["y"],row["z"],kind)
                self.actor_motion[row["id"]]={
                    "x":row["x"],"y":ground_y,"z":row["z"],"yaw":target_yaw,
                    "tick":tick,"render_time":render_time,
                    "speed":0.0,"walk_speed":1.15 if (kind=="pedestrian" and row.get("walkPhase") is not None) else 0.0,
                    "accel":0.0,"yaw_rate":0.0,"pitch":0.0,"roll":0.0,
                    "steer_deg":0.0,"wheel_pitch":0.0,"last_steer":0.0,"last_wheel_pitch":0.0,
                    "light_bits":base_lights,"wheel_radius":wheel_radius,"wheel_override":wheel_override,
                    "idle_ticks":0,
                }
            actor,offset=self.actors[row["id"]]
            motion=self.actor_motion[row["id"]]
            dt=0.0
            if not spawned:
                if render_time is not None and motion["render_time"] is not None:
                    cand=render_time-motion["render_time"]
                    if 0.002<cand<0.5:dt=cand
                if dt==0.0:
                    cand=(tick-motion["tick"])*0.05
                    if 0.002<cand<0.5:dt=cand
            raw_y=self._ground_z(row["x"],row["y"],row["z"],kind)
            dx=row["x"]-motion["x"];dz=row["z"]-motion["z"]
            ds=math.hypot(dx,dz)
            teleported=spawned or ds>(2.5 if kind=="pedestrian" else 4.0)
            ground_y=raw_y if teleported else (0.5*motion["y"]+0.5*raw_y)
            dy=ground_y-motion["y"]
            if teleported:
                disp_yaw=target_yaw
                motion["speed"]=0.0;motion["accel"]=0.0;motion["yaw_rate"]=0.0
                motion["pitch"]=0.0;motion["roll"]=0.0
            else:
                dyaw=_wrap_deg(target_yaw-motion["yaw"])
                if dt>0.0:
                    max_turn=(420.0 if kind=="pedestrian" else 180.0)*dt
                    step_yaw=max(-max_turn,min(max_turn,dyaw))
                    disp_yaw=_wrap_deg(motion["yaw"]+step_yaw)
                    inst_speed=ds/dt
                    inst_accel=(inst_speed-motion["speed"])/dt
                    inst_yaw_rate=math.radians(dyaw)/dt
                    motion["speed"]=0.35*motion["speed"]+0.65*inst_speed
                    motion["accel"]=0.6*motion["accel"]+0.4*max(-8.0,min(6.0,inst_accel))
                    motion["yaw_rate"]=0.55*motion["yaw_rate"]+0.45*max(-2.5,min(2.5,inst_yaw_rate))
                else:
                    disp_yaw=motion["yaw"] if abs(dyaw)<12.0 else target_yaw
            if kind=="pedestrian":
                phase=row.get("walkPhase")
                if phase is None:
                    motion["idle_ticks"]+=1
                    target_walk=0.0
                elif dt>0.0 and not teleported:
                    # Couple AnimBlueprint stride speed 1:1 to actual ground displacement per CARLA tick.
                    step_ratio=max(0.7,min(1.4,dt/max(self.fixed_dt,1e-3)))
                    target_walk=min(2.4,(ds/dt)*step_ratio)
                    motion["idle_ticks"]=0 if ds>0.002 else motion["idle_ticks"]+1
                    if motion["idle_ticks"]>=4:target_walk=0.0
                elif spawned:
                    target_walk=1.15
                else:
                    target_walk=motion["walk_speed"]
                if target_walk<0.05:
                    motion["walk_speed"]=0.0 if motion["walk_speed"]<0.15 else motion["walk_speed"]*0.35
                else:
                    alpha=0.50 if target_walk>=motion["walk_speed"] else 0.60
                    motion["walk_speed"]=(1.0-alpha)*motion["walk_speed"]+alpha*target_walk
                target=(round(row['x'],3),round(row['z'],3),round(ground_y+offset,3),round(disp_yaw,1),0.0,0.0)
                if self.last_transforms.get(actor.id)!=target:
                    commands.append(c.command.ApplyTransform(actor.id,c.Transform(c.Location(
                        x=row["x"],y=row["z"],z=ground_y+offset),c.Rotation(yaw=disp_yaw))))
                    self.last_transforms[actor.id]=target
                # Drive CARLA's native 35-bone mocap AnimBlueprint via batched WalkerControl.
                # With simulate_physics=False this produces 0.000m position drift while rendering
                # natural gait, knee/ankle articulation, arm swing, and smooth idle posture.
                rad=math.radians(disp_yaw)
                cmd_key=(round(disp_yaw,1),round(motion["walk_speed"],2))
                if self.last_walker_cmd.get(actor.id)!=cmd_key:
                    commands.append(c.command.ApplyWalkerControl(actor.id,c.WalkerControl(
                        direction=c.Vector3D(math.cos(rad),math.sin(rad),0.0),
                        speed=float(motion["walk_speed"]))))
                    self.last_walker_cmd[actor.id]=cmd_key
            else:
                if not teleported and dt>0.0:
                    slope_pitch=math.degrees(math.atan2(dy,ds)) if ds>0.03 else motion["pitch"]*0.85
                    slope_pitch=max(-12.0,min(12.0,slope_pitch))
                    dyn_pitch=max(-1.2,min(0.7,motion["accel"]*0.2))
                    dyn_roll=max(-1.8,min(1.8,-motion["speed"]*motion["yaw_rate"]*0.28))
                    motion["pitch"]=0.65*motion["pitch"]+0.35*(slope_pitch+dyn_pitch)
                    motion["roll"]=0.65*motion["roll"]+0.35*dyn_roll
                    target_steer=math.degrees(math.atan2(2.65*motion["yaw_rate"],max(motion["speed"],1.6)))
                    target_steer=max(-30.0,min(30.0,target_steer))
                    motion["steer_deg"]=0.55*motion["steer_deg"]+0.45*target_steer
                    if ds>0.001:
                        motion["wheel_pitch"]=(motion["wheel_pitch"]+math.degrees(ds/motion["wheel_radius"]))%360.0
                target=(row['x'],row['z'],ground_y+offset,disp_yaw,round(motion["pitch"],2),round(motion["roll"],2))
                if self.last_transforms.get(actor.id)!=target:
                    commands.append(c.command.ApplyTransform(actor.id,c.Transform(c.Location(
                        x=row["x"],y=row["z"],z=ground_y+offset),
                        c.Rotation(pitch=motion["pitch"],yaw=disp_yaw,roll=motion["roll"]))))
                    self.last_transforms[actor.id]=target
                if hasattr(actor,"set_light_state"):
                    lights=base_lights
                    if (not spawned and dt>0.0 and motion["speed"]<0.35) or motion["accel"]<-0.65:
                        lights|=int(vls.Brake)
                    if motion["steer_deg"]>10.0:lights|=int(vls.RightBlinker)
                    elif motion["steer_deg"]<-10.0:lights|=int(vls.LeftBlinker)
                    if lights!=motion["light_bits"]:
                        commands.append(c.command.SetVehicleLightState(actor.id,vls(lights)))
                        motion["light_bits"]=lights
                if motion["wheel_override"] and vwl is not None:
                    rx=row['x']-cam_eye[0];rz=row['z']-cam_eye[2]
                    dist=math.hypot(rx,rz)
                    if dist<28.0 and (rx*cfx+rz*cfz)>-2.0:
                        if abs(motion["steer_deg"]-motion["last_steer"])>0.6:
                            actor.set_wheel_steer_direction(vwl.FL_Wheel,motion["steer_deg"])
                            actor.set_wheel_steer_direction(vwl.FR_Wheel,motion["steer_deg"])
                            motion["last_steer"]=motion["steer_deg"]
                        if abs(_wrap_deg(motion["wheel_pitch"]-motion["last_wheel_pitch"]))>2.5:
                            wp=motion["wheel_pitch"]
                            actor.set_wheel_pitch_angle(vwl.FL_Wheel,wp)
                            actor.set_wheel_pitch_angle(vwl.FR_Wheel,wp)
                            actor.set_wheel_pitch_angle(vwl.BL_Wheel,wp)
                            actor.set_wheel_pitch_angle(vwl.BR_Wheel,wp)
                            motion["last_wheel_pitch"]=wp
            motion["x"]=row["x"];motion["y"]=ground_y;motion["z"]=row["z"]
            motion["yaw"]=disp_yaw;motion["tick"]=tick;motion["render_time"]=render_time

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
        episode_context=(state["episodeId"],state["seed"])
        self.cinematic=state.get("presentation")=="cinematic"
        context=(*episode_context,state["domain"],state.get("look"),state.get("episodeLook"),self.cinematic)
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
            self.context=context
        if episode_context!=self.episode_context:
            for actor,_ in self.actors.values():actor.destroy()
            self.actors.clear()
            self.actor_motion.clear()
            self.last_transforms.clear()
            self.last_walker_cmd.clear()
            self.episode_context=episode_context
        native=bool(state.get("nativeSensors"))
        self._configure_sensors(state["camera"],native,state.get('nativeRig',()))
        transform=self._transform(state["camera"]["eye"],state["camera"]["target"])
        commands=[self.carla.command.ApplyTransform(self.rgb.id,transform)]
        if self.lens_depth:
            commands.append(self.carla.command.ApplyTransform(self.lens_depth.id,transform))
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
        if camera_cut or previous_key!=self.sensor_key or context!=getattr(self,'settled_context',None):
            # Reset/teleport and sensor changes invalidate temporal history.
            # Settle without advancing the authoritative CityNav clock.
            for _ in range(12):frame=self.world.tick()
            self.settled_context=context
        image=self._matched(self.rgb_queue,frame)
        pixels=np.frombuffer(image.raw_data,dtype=np.uint8).reshape(image.height,image.width,4)
        native_data=None
        depth_packet=b""
        if self.depth:
            meters=_depth_meters(self._matched(self.depth_queue,frame))
        if self.lens_depth:
            lens_meters=_depth_meters(self._matched(self.lens_depth_queue,frame))
        if native:
            values=meters.astype(np.float64).round(4).reshape(-1)
            native_data={"frame":frame,"sampleTick":state["tick"],"width":256,"height":144,
                         "synchronous":True,"depthSensorId":self.depth_config['id'] if self.depth_config else None,
                         "depthEncoding":"meters-carla-packed24"}
            if state.get("packetSensors"):
                depth_packet=values.astype("<f4").tobytes()
            else:
                native_data["depthMeters"]=values.tolist()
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
        if self.cinematic:
            from street_lens import present
            pixels=present(pixels,lens_meters if self.lens_depth else meters,state,self.weather_look,native=True)
        graded=time.perf_counter()
        if jpeg:
            data=self.jpeg.encode(pixels)
        else:data=self.encoder.encode(pixels[...,2::-1].copy())
        end=time.perf_counter()
        return {"ms":(end-start)*1000,"timings":{"state":(updated-start)*1000,
            "renderReadback":(captured-updated)*1000,"encode":(end-graded)*1000,
            **({"presentation":(graded-captured)*1000} if self.cinematic else {})},
            "contentType":"image/jpeg" if jpeg else "image/png","nativeFrame":frame,
                **({"nativeSensors":native_data} if native_data else {})},data,depth_packet

    def close(self):
        for actor in self.sensors:
            try:actor.stop();actor.destroy()
            except RuntimeError:pass
        for actor,_ in self.actors.values():
            try:actor.destroy()
            except RuntimeError:pass
        self.server.close()
        self.encoder.close()
