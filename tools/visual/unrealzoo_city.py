"""A resident UnrealZoo 3.1.1 (UE 5.7) renderer controlled by immutable CityNav states.

Runs the shared read-only UnrealZoo_UE5_7 package through an isolated symlinked
runtime slot (zero writes to the shared UnrealZoo directory), captures frames
over Linux POSIX shared memory (`/dev/shm`, bypassing UnrealCV's Windows-only
`mmap(tagname=...)` bug), drives visually audited civilian-only SmartLocomotion
pedestrians and grounded DD_Vehicles_Advanced vehicles, applies all 10 CityNav
visual styles with depth-aware atmosphere/precipitation, and serves CityNav's
standard photo-worker capture contract.
"""
import atexit
from hashlib import blake2s
import json
import math
import mmap
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np

from fast_jpeg import JpegEncoder
from fast_png import PngEncoder
from rtx_weather import Atmosphere, native_haze


DEFAULT_UNREALZOO_ROOT = Path(
    os.environ.get(
        "CITYNAV_UNREALZOO_ROOT",
        "/inspire/qb-ilm2/project/spatiotemporal-intelligence-research/public/inspire_shared/copy/limy/socialnavigation/UnrealZoo_standalone_3.1.1",
    )
)
WIDTH = 960
HEIGHT = 540
UNREALCV_MAGIC = 0x9E2B83C1

# Visually audited BP_Character set_app whitelist (all 18 IDs inspected):
#   Excluded: 2, 16 (duplicates of 1, 15); 6, 7 (tactical vests); 10, 11, 12 (invisible/broken).
FEMALE_CIVILIAN_APP_IDS = (4, 5)
MALE_CIVILIAN_APP_IDS = (1, 3, 8, 9, 13, 14, 15, 17, 18)
CIVILIAN_APP_IDS = (1, 3, 4, 5, 8, 9, 13, 14, 15, 17, 18)

PEDESTRIAN_BLUEPRINT = "/Game/SmartLocomotion/Blueprints/BP_Character.BP_Character_C"
PEDESTRIAN_Z_OFFSET_CM = 90.0  # BP_Character capsule half-height above street surface
VEHICLE_Z_OFFSET_CM = 2.0      # DD_Vehicles_Advanced pivot is at wheel-bottom contact

VEHICLE_CATALOG = {
    "sedan": (
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Cars/Sedan/BP_Sedan_child_base.BP_Sedan_child_base_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Cars/Sedan/BP_Sedan_child_extras.BP_Sedan_child_extras_C",
    ),
    "hatchback": (
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Cars/Hatchback/BP_Hatchback_child_base.BP_Hatchback_child_base_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Cars/Hatchback/BP_Hatchback_child_extras.BP_Hatchback_child_extras_C",
    ),
    "taxi": (
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Cars/Sedan/BP_Sedan_child_taxi.BP_Sedan_child_taxi_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Cars/Hatchback/BP_Hatchback_child_taxi.BP_Hatchback_child_taxi_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/SUV/BP_SUV_child_taxi.BP_SUV_child_taxi_C",
    ),
    "suv": (
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/SUV/BP_SUV_child_base.BP_SUV_child_base_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/SUV/BP_SUV_child_extras.BP_SUV_child_extras_C",
    ),
    "van": (
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/SUV/BP_SUV_child_extras.BP_SUV_child_extras_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/SUV/BP_SUV_child_base.BP_SUV_child_base_C",
    ),
    "police": (
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Cars/Sedan/BP_Sedan_child_police.BP_Sedan_child_police_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/SUV/BP_SUV_child_police.BP_SUV_child_police_C",
    ),
    "motorbike": (
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Bikes/Custom/BP_Custom_Base.BP_Custom_Base_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Bikes/Naked/BP_Naked_Base.BP_Naked_Base_C",
        "/Game/DD_Vehicles_Advanced/Blueprints/Vehicles/Bikes/Enduro/BP_Enduro_Base.BP_Enduro_Base_C",
    ),
}

# Curated high-value UnrealZoo urban / transit / neighborhood maps
SUPPORTED_MAPS = (
    "DowntownWest",
    "JapanTrainStation_Optimised",
    "SuburbNeighborhood_Day",
    "SuburbNeighborhood_Night",
    "ModularVictorianCity",
    "ModularNeighborhood",
    "RussianWinterTownDemo01",
    "Venice",
    "LV_Bazaar",
    "Old_Town",
)

# All 10 CityNav visual styles: engine light settings + fast physical grade + depth atmosphere
STYLE_PRESETS = {
    "daylight": {
        "dir_intensity": 3.2, "sky_intensity": 2.8, "sun_rot": (-38.0, -35.0, 0.0), "sharpen": 0.45,
        "gain": (1.04, 1.03, 1.01), "gamma": (0.97, 0.98, 0.99), "bias": (2, 1, 0), "sat": 1.0,
        "atmosphere": None,
    },
    "midday": {
        "dir_intensity": 4.4, "sky_intensity": 3.4, "sun_rot": (-66.0, -20.0, 0.0), "sharpen": 0.50,
        "gain": (1.12, 1.11, 1.08), "gamma": (0.92, 0.93, 0.95), "bias": (5, 4, 2), "sat": 1.0,
        "atmosphere": None,
    },
    "overcast": {
        "dir_intensity": 1.2, "sky_intensity": 3.1, "sun_rot": (-44.0, -30.0, 0.0), "sharpen": 0.40,
        "gain": (0.94, 0.97, 1.02), "gamma": (1.02, 1.00, 0.98), "bias": (2, 4, 8), "sat": 0.76,
        "atmosphere": {"haze": (0.68, 0.72, 0.77), "scatter": 0.28, "visibility": 52.0, "rain": 0.0, "snow": False, "wind": 0.12},
    },
    "after-rain": {
        "dir_intensity": 1.8, "sky_intensity": 2.4, "sun_rot": (-28.0, -52.0, 0.0), "sharpen": 0.55,
        "gain": (0.92, 0.98, 1.07), "gamma": (1.05, 1.01, 0.97), "bias": (-4, -1, 5), "sat": 1.10,
        "wet_sheen": 0.22,
        "atmosphere": {"haze": (0.60, 0.67, 0.76), "scatter": 0.24, "visibility": 48.0, "rain": 0.0, "snow": False, "wind": 0.14},
    },
    "morning-mist": {
        "dir_intensity": 2.0, "sky_intensity": 2.6, "sun_rot": (-14.0, 78.0, 0.0), "sharpen": 0.35,
        "gain": (1.03, 1.02, 1.00), "gamma": (0.97, 0.98, 0.99), "bias": (6, 8, 10), "sat": 0.85,
        "atmosphere": {"haze": (0.78, 0.83, 0.88), "scatter": 0.48, "visibility": 28.0, "rain": 0.0, "snow": False, "wind": 0.05},
    },
    "golden-hour": {
        "dir_intensity": 3.6, "sky_intensity": 2.0, "sun_rot": (-8.0, -125.0, 0.0), "sharpen": 0.45,
        "gain": (1.18, 0.98, 0.74), "gamma": (0.93, 1.01, 1.12), "bias": (10, 2, -8), "sat": 1.15,
        "atmosphere": {"haze": (0.88, 0.66, 0.44), "scatter": 0.30, "visibility": 44.0, "rain": 0.0, "snow": False, "wind": 0.08},
    },
    "blue-hour": {
        "dir_intensity": 0.55, "sky_intensity": 1.35, "sun_rot": (-4.0, -115.0, 0.0), "sharpen": 0.45,
        "gain": (0.58, 0.72, 1.00), "gamma": (1.20, 1.10, 0.94), "bias": (-2, 4, 16), "sat": 0.92,
        "atmosphere": {"haze": (0.22, 0.32, 0.50), "scatter": 0.36, "visibility": 38.0, "rain": 0.0, "snow": False, "wind": 0.08},
    },
    "rainy-night": {
        "dir_intensity": 0.18, "sky_intensity": 0.50, "sun_rot": (-30.0, -40.0, 0.0), "sharpen": 0.50,
        "gain": (0.48, 0.56, 0.72), "gamma": (1.22, 1.14, 1.02), "bias": (-2, 1, 9), "sat": 0.88,
        "wet_sheen": 0.28, "night_lamp_glow": True,
        "atmosphere": {"haze": (0.14, 0.19, 0.29), "scatter": 0.42, "visibility": 30.0, "rain": 1.15, "snow": False, "wind": 0.26},
    },
    "dry-night": {
        "dir_intensity": 0.20, "sky_intensity": 0.55, "sun_rot": (-30.0, -40.0, 0.0), "sharpen": 0.45,
        "gain": (0.50, 0.54, 0.68), "gamma": (1.20, 1.16, 1.05), "bias": (-1, 0, 7), "sat": 0.84,
        "night_lamp_glow": True,
        "atmosphere": {"haze": (0.12, 0.15, 0.24), "scatter": 0.30, "visibility": 44.0, "rain": 0.0, "snow": False, "wind": 0.05},
    },
    "light-snow": {
        "dir_intensity": 2.2, "sky_intensity": 3.3, "sun_rot": (-32.0, -40.0, 0.0), "sharpen": 0.40,
        "gain": (0.98, 1.03, 1.10), "gamma": (0.94, 0.93, 0.91), "bias": (8, 11, 16), "sat": 0.76,
        "atmosphere": {"haze": (0.84, 0.88, 0.94), "scatter": 0.38, "visibility": 36.0, "rain": 1.25, "snow": True, "wind": 0.22},
    },
}


def _wrap_deg(angle):
    return (angle + 180.0) % 360.0 - 180.0


def _stable_index(key, count):
    digest = blake2s(str(key).encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "little") % count


def _build_channel_luts(preset):
    """Precompute 256-entry uint8 tone/exposure/color-temperature LUTs for R, G, B."""
    x = np.linspace(0.0, 1.0, 256, dtype=np.float32)
    luts = []
    for c in range(3):
        gain = preset["gain"][c]
        gamma = preset["gamma"][c]
        bias = preset["bias"][c]
        y = np.power(x, gamma) * (255.0 * gain) + bias
        luts.append(np.clip(np.rint(y), 0, 255).astype(np.uint8))
    return tuple(luts)


def _camera_matrix(eye, target):
    """Build right-handed CityNav camera matrix compatible with rtx_weather.Atmosphere."""
    e = np.asarray(eye, dtype=np.float32)
    t = np.asarray(target, dtype=np.float32)
    forward = t - e
    norm = float(np.linalg.norm(forward))
    if norm < 1e-6:
        forward = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    else:
        forward /= norm
    up_ref = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    right = np.cross(forward, up_ref)
    rnorm = float(np.linalg.norm(right))
    if rnorm < 1e-6:
        right = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    else:
        right /= rnorm
    up = np.cross(right, forward)
    # Match rtx_weather's Z-up world convention: (x_east, y_south, z_up)
    mat = np.eye(4, dtype=np.float32)
    mat[0, :3] = (right[0], right[2], right[1])
    mat[1, :3] = (up[0], up[2], up[1])
    mat[2, :3] = (-forward[0], -forward[2], -forward[1])
    mat[3, :3] = (e[0], e[2], e[1])
    return mat


class UnrealCVClient:
    """Minimal, timeout-safe pure-Python UnrealCV 1.3.2 TCP + POSIX shm client.

    Avoids UnrealCV's Windows-only `mmap(..., tagname=...)` bug and blocking-forever
    `connect()`, and supports 1-RTT pipelined command batches (`request_batch`).
    """

    def __init__(self, host="127.0.0.1", port=9012):
        self.host = host
        self.port = int(port)
        self.sock = None
        self._msg_id = 0
        self._shm_cache = {}

    def connect(self, timeout=2.0):
        self.disconnect()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.settimeout(timeout)
        try:
            s.connect((self.host, self.port))
            greeting = self._recv_payload(s)
            if greeting and greeting.startswith(b"connected"):
                self.sock = s
                return True
        except OSError:
            pass
        try:
            s.close()
        except OSError:
            pass
        return False

    def is_connected(self):
        return self.sock is not None

    def close_shm(self):
        for fd, mm in self._shm_cache.values():
            try:
                mm.close()
            except Exception:
                pass
            try:
                os.close(fd)
            except Exception:
                pass
        self._shm_cache.clear()

    def disconnect(self):
        self.close_shm()
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    @staticmethod
    def _recv_exact(sock, nbytes):
        buf = bytearray(nbytes)
        view = memoryview(buf)
        got = 0
        while got < nbytes:
            n = sock.recv_into(view[got:], nbytes - got)
            if n <= 0:
                return None
            got += n
        return bytes(buf)

    @classmethod
    def _recv_payload(cls, sock):
        header = cls._recv_exact(sock, 8)
        if not header:
            return None
        magic, size = struct.unpack("<II", header)
        if magic != UNREALCV_MAGIC:
            raise RuntimeError(f"Unexpected UnrealCV magic 0x{magic:08x}")
        return cls._recv_exact(sock, size)

    @staticmethod
    def _strip_id(payload):
        colon = payload.find(b":")
        if colon > 0 and payload[:colon].isdigit():
            body = payload[colon + 1:]
        else:
            body = payload
        try:
            return body.decode("utf-8")
        except UnicodeDecodeError:
            return body

    def _frame(self, cmd):
        raw = f"{self._msg_id}:{cmd}".encode("utf-8")
        self._msg_id += 1
        return struct.pack("<II", UNREALCV_MAGIC, len(raw)) + raw

    def request(self, cmd, timeout=10.0):
        if self.sock is None:
            raise ConnectionError("UnrealCV client is not connected")
        self.sock.settimeout(timeout)
        self.sock.sendall(self._frame(cmd))
        payload = self._recv_payload(self.sock)
        if payload is None:
            self.disconnect()
            raise ConnectionError(f"UnrealCV disconnected while handling: {cmd}")
        return self._strip_id(payload)

    def request_batch(self, cmds, timeout=15.0, use_vbatch=True):
        if not cmds:
            return []
        if self.sock is None:
            raise ConnectionError("UnrealCV client is not connected")
        self.sock.settimeout(timeout)
        if use_vbatch and len(cmds) > 1:
            all_cmds = [f"vbatch{len(cmds)}", *cmds]
            wire = b"".join(self._frame(cmd) for cmd in all_cmds)
            self.sock.sendall(wire)
            marker = self._recv_payload(self.sock)
            if marker is None:
                self.disconnect()
                raise ConnectionError("UnrealCV disconnected during vbatch marker")
            results = []
            for idx in range(len(cmds)):
                payload = self._recv_payload(self.sock)
                if payload is None:
                    self.disconnect()
                    raise ConnectionError(f"UnrealCV disconnected during vbatch item {idx}: {cmds[idx]}")
                results.append(self._strip_id(payload))
            return results
        wire = b"".join(self._frame(cmd) for cmd in cmds)
        self.sock.sendall(wire)
        results = []
        for idx in range(len(cmds)):
            payload = self._recv_payload(self.sock)
            if payload is None:
                self.disconnect()
                raise ConnectionError(f"UnrealCV disconnected during batch item {idx}: {cmds[idx]}")
            results.append(self._strip_id(payload))
        return results

    def decode_shared_response(self, resp, cmd="shared"):
        """Decode a `*_shared` JSON response and read raw NumPy buffer directly from `/dev/shm`."""
        if isinstance(resp, bytes):
            resp = resp.decode("utf-8", errors="replace")
        if not isinstance(resp, str) or resp.lstrip().lower().startswith("error"):
            raise RuntimeError(f"Shared capture failed for '{cmd}': {resp!r}")
        meta = json.loads(resp)
        name = meta["name"].lstrip("/")
        num_bytes = int(meta["num_bytes"])
        shape = tuple(int(v) for v in meta["shape"])
        dtype = np.dtype(meta["dtype"])
        shm_path = Path("/dev/shm") / name
        if not shm_path.exists():
            raise FileNotFoundError(f"POSIX shared memory segment missing: {shm_path}")
        key = (str(shm_path), num_bytes)
        if key not in self._shm_cache:
            fd = os.open(str(shm_path), os.O_RDONLY)
            mm = mmap.mmap(fd, num_bytes, access=mmap.ACCESS_READ)
            self._shm_cache[key] = (fd, mm)
        _, mm = self._shm_cache[key]
        view = np.frombuffer(mm, dtype=dtype, count=num_bytes // dtype.itemsize).reshape(shape)
        arr = view.copy()
        del view
        return arr, meta

    def read_shared(self, cmd, timeout=8.0):
        """Invoke a `*_shared` command and read raw NumPy buffer directly from `/dev/shm`."""
        return self.decode_shared_response(self.request(cmd, timeout=timeout), cmd=cmd)


class UnrealZooServer:
    """Manages an isolated UnrealZoo UE 5.7 headless instance with zero shared-dir writes."""

    def __init__(
        self,
        root=DEFAULT_UNREALZOO_ROOT,
        gpu="1",
        port=9012,
        map_name="DowntownWest",
        runtime_dir=None,
        width=WIDTH,
        height=HEIGHT,
    ):
        self.root = Path(root).resolve()
        self.gpu = str(gpu)
        self.port = int(port)
        self.width = int(width)
        self.height = int(height)
        self.active_map = None
        self.process = None
        self.log_handle = None
        self.client = UnrealCVClient("127.0.0.1", self.port)

        self._owns_runtime = runtime_dir is None
        if runtime_dir is None:
            self._tempdir = tempfile.TemporaryDirectory(prefix=f"citynav-uzoo-{self.port}-")
            self.runtime = Path(self._tempdir.name)
        else:
            self._tempdir = None
            self.runtime = Path(runtime_dir).resolve()
            self.runtime.mkdir(parents=True, exist_ok=True)

        self.binary = self._prepare_isolated_slot()
        atexit.register(self.close)
        self.load_map(map_name)

    def _prepare_isolated_slot(self):
        src_linux = self.root / "UnrealZoo_UE5_7_Linux_v3.1.1/Linux"
        src_bin = src_linux / "UnrealZoo_UE5_7/Binaries/Linux"
        src_exe = src_bin / "UnrealZoo_UE5_7"
        if not src_exe.is_file():
            raise FileNotFoundError(f"UnrealZoo binary not found: {src_exe}")

        slot = self.runtime / "slot"
        linux_dir = slot / "Linux"
        proj_dir = linux_dir / "UnrealZoo_UE5_7"
        bin_dir = proj_dir / "Binaries/Linux"
        bin_dir.mkdir(parents=True, exist_ok=True)

        for rel, target in (
            (linux_dir / "Engine", src_linux / "Engine"),
            (proj_dir / "Content", src_linux / "UnrealZoo_UE5_7/Content"),
            (proj_dir / "Plugins", src_linux / "UnrealZoo_UE5_7/Plugins"),
        ):
            if not rel.exists() and not rel.is_symlink():
                os.symlink(target, rel)

        dst_exe = bin_dir / "UnrealZoo_UE5_7"
        for item in src_bin.iterdir():
            if item.name in ("unrealcv.ini", "UnrealZoo_UE5_7.debug", "UnrealZoo_UE5_7.sym"):
                continue
            dst = bin_dir / item.name
            if item.name == "UnrealZoo_UE5_7":
                if not dst.is_file() or dst.stat().st_size != item.stat().st_size:
                    shutil.copy2(item, dst)
            elif not dst.exists() and not dst.is_symlink():
                os.symlink(item, dst)

        ini_path = bin_dir / "unrealcv.ini"
        ini_path.write_text(
            f"[UnrealCV.Core]\nPort={self.port}\nWidth={self.width}\nHeight={self.height}\n"
            "EnableInput=false\nEnableRightEye=false\n"
        )

        dirs = [self.runtime, slot, linux_dir, proj_dir, proj_dir / "Binaries", bin_dir]
        for sub in ("saved", "xdg-cache", "xdg-config", "xdg-data", "xdg-runtime", "tmp", "cache"):
            p = self.runtime / sub
            p.mkdir(parents=True, exist_ok=True)
            dirs.append(p)
        if os.getuid() == 0:
            for p in dirs + [ini_path]:
                try:
                    os.chown(p, 65534, 65534)
                except OSError:
                    pass
        return dst_exe

    @staticmethod
    def _ensure_port_free(port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError as err:
                raise RuntimeError(f"UnrealZoo port {port} is already occupied") from err

    def _stop_process(self):
        self.client.disconnect()
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process = None
        if self.log_handle is not None:
            try:
                self.log_handle.close()
            except OSError:
                pass
            self.log_handle = None
        # Clean up stale UDS socket file if created by UE
        uds = Path(f"/tmp/unrealcv_{self.port}.socket")
        if uds.exists():
            try:
                uds.unlink()
            except OSError:
                pass

    def load_map(self, map_name):
        map_name = Path(str(map_name)).name
        if self.active_map == map_name and self.process is not None and self.process.poll() is None and self.client.is_connected():
            return
        self._stop_process()
        self._ensure_port_free(self.port)

        env = os.environ.copy()
        env["CUDA_VISIBLE_DEVICES"] = self.gpu
        icd = Path("/etc/vulkan/icd.d/nvidia_icd.json")
        if icd.exists():
            env.setdefault("VK_DRIVER_FILES", str(icd))
        env["XDG_CACHE_HOME"] = str(self.runtime / "xdg-cache")
        env["XDG_CONFIG_HOME"] = str(self.runtime / "xdg-config")
        env["XDG_DATA_HOME"] = str(self.runtime / "xdg-data")
        env["XDG_RUNTIME_DIR"] = str(self.runtime / "xdg-runtime")
        env["TMPDIR"] = str(self.runtime / "tmp")

        cmd = [
            str(self.binary),
            "UnrealZoo_UE5_7",
            map_name,
            "-RenderOffScreen",
            "-vulkan",
            "-nosound",
            "-unattended",
            "-NoSplash",
            "-NoMessaging",
            "-NoTraceServer",
            "-nocrashreports",
            f"-ResX={self.width}",
            f"-ResY={self.height}",
            f"-graphicsadapter={self.gpu}",
            f"-UserDir={self.runtime / 'saved'}",
            "-ini:GameUserSettings:[ScalabilityGroups]:sg.ShadowQuality=0",
        ]
        if os.getuid() == 0:
            cmd[:0] = ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups", "--pdeathsig", "TERM", "--"]

        log_path = self.runtime / "ue.log"
        self.log_handle = log_path.open("wb")
        self.process = subprocess.Popen(
            cmd,
            cwd=str(self.binary.parent),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=self.log_handle,
            stderr=self.log_handle,
        )
        print(f"unrealzoo-city: process {self.process.pid} loading {map_name} on GPU {self.gpu} port {self.port}", file=sys.stderr, flush=True)

        # Direct UnrealCV connect (never use a throwaway TCP probe socket!)
        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"UnrealZoo exited ({self.process.returncode}); see {log_path}")
            if self.client.connect(timeout=2.0):
                break
            time.sleep(0.35)
        if not self.client.is_connected():
            raise TimeoutError(f"Timed out connecting to UnrealZoo on port {self.port}")

        # Wait for active level & camera registration before sending world commands
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"UnrealZoo exited during level load ({self.process.returncode})")
            cids = str(self.client.request("vget /cameras/ids", timeout=5.0)).strip()
            if cids and cids != "[]" and "error" not in cids.lower():
                break
            time.sleep(0.35)
        else:
            raise TimeoutError(f"UnrealZoo map '{map_name}' did not register camera 0")

        self.client.request_batch([
            "vrun sg.ShadowQuality 1",
            "vrun r.MotionBlurQuality 0",
            "vrun r.Tonemapper.Sharpen 0.45",
            "vset /camera/0/use_fast_capture 1",
        ], use_vbatch=False)
        # Allow initial PSO / scene-proxy ticks to settle cleanly
        time.sleep(0.5)
        self.active_map = map_name
        print(f"unrealzoo-city: map {map_name} ready", file=sys.stderr, flush=True)

    def close(self):
        self._stop_process()
        if self._tempdir is not None:
            try:
                self._tempdir.cleanup()
            except OSError:
                pass
            self._tempdir = None


class UnrealZooCity:
    """Authoritative CityNav state -> UnrealZoo 3.1.1 live capture renderer."""

    def __init__(
        self,
        root=DEFAULT_UNREALZOO_ROOT,
        gpu="1",
        port=9012,
        map_name="DowntownWest",
        runtime_dir=None,
    ):
        self.server = UnrealZooServer(
            root=root, gpu=gpu, port=port, map_name=map_name, runtime_dir=runtime_dir
        )
        self.client = self.server.client
        self.cache_dir = self.server.runtime / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.encoder = PngEncoder()
        self.jpeg = JpegEncoder(self.cache_dir / "jpeg")
        self._haze_fn = native_haze(self.cache_dir)
        self._luts = {name: _build_channel_luts(cfg) for name, cfg in STYLE_PRESETS.items()}

        self.frame_index = 0
        self.context = None
        self.effective_look = "daylight"
        self.atmosphere = None
        self.directional_light = None
        self.last_fov = None
        self.last_cam = None
        self.actors = {}        # citynav_id -> {"ue_name", "kind", "bp", "app_id", "z_offset"}
        self.actor_motion = {}  # citynav_id -> motion state dict
        self._bind_map()

    def _bind_map(self):
        self.actors.clear()
        self.actor_motion.clear()
        self.context = None
        self.last_fov = None
        self.last_cam = None
        self.directional_light = None
        try:
            objs = str(self.client.request("vget /objects", timeout=10.0)).split()
            self.directional_light = next((o for o in objs if "directionallight" in o.lower()), None)
        except Exception:
            self.directional_light = None

    @staticmethod
    def _resolve_look(state):
        look = state.get("look") or state.get("episodeLook")
        if look in STYLE_PRESETS:
            return look
        domain = state.get("domain", "clear")
        if domain in ("night", "storm-night"):
            return "rainy-night"
        if domain == "blizzard":
            return "light-snow"
        if domain == "fog":
            return "morning-mist"
        if domain in ("wet", "storm"):
            return "after-rain"
        return "daylight"

    def _apply_style(self, state):
        look = self._resolve_look(state)
        preset = STYLE_PRESETS[look]
        self.effective_look = look

        cmds = [
            f"vset /light/directional/intensity {preset['dir_intensity']:.2f}",
            f"vset /light/skylight/intensity {preset['sky_intensity']:.2f}",
            f"vrun r.Tonemapper.Sharpen {preset['sharpen']:.2f}",
        ]
        if self.directional_light:
            p, y, r = preset["sun_rot"]
            cmds.append(f"vset /object/{self.directional_light}/rotation {p:.1f} {y:.1f} {r:.1f}")
        try:
            self.client.request_batch(cmds, timeout=8.0)
        except Exception:
            pass

        atmo_cfg = preset.get("atmosphere")
        if atmo_cfg:
            seed = int(state.get("seed", 7)) & 0xFFFFFFFF
            self.atmosphere = Atmosphere(atmo_cfg, seed, self._haze_fn)
        else:
            self.atmosphere = None

    @staticmethod
    def _select_pedestrian_app(row):
        mesh = str(row.get("mesh", "")).lower()
        key = f"{row['id']}:{mesh}"
        if any(tok in mesh for tok in ("female", "woman", "f-", "f2-", "f3-", "f4-")):
            return FEMALE_CIVILIAN_APP_IDS[_stable_index(key, len(FEMALE_CIVILIAN_APP_IDS))]
        if any(tok in mesh for tok in ("male", "man", "m-", "m2-", "m3-", "m4-")):
            return MALE_CIVILIAN_APP_IDS[_stable_index(key, len(MALE_CIVILIAN_APP_IDS))]
        return CIVILIAN_APP_IDS[_stable_index(key, len(CIVILIAN_APP_IDS))]

    @staticmethod
    def _select_vehicle_blueprint(row):
        mesh = str(row.get("mesh", "")).lower()
        if "taxi" in mesh:
            cat = "taxi"
        elif any(k in mesh for k in ("motorbike", "moto", "scooter")):
            cat = "motorbike"
        elif any(k in mesh for k in ("van", "truck", "delivery", "bus")):
            cat = "van"
        elif "suv" in mesh:
            cat = "suv"
        elif "police" in mesh:
            cat = "police"
        elif "hatch" in mesh or "compact" in mesh:
            cat = "hatchback"
        else:
            cat = "sedan"
        pool = VEHICLE_CATALOG[cat]
        return pool[_stable_index(row["id"], len(pool))]

    @staticmethod
    def _safe_ue_name(actor_id, kind):
        digest = blake2s(actor_id.encode("utf-8"), digest_size=6).hexdigest()
        prefix = "cn_ped_" if kind == "pedestrian" else "cn_veh_"
        return f"{prefix}{digest}"

    def _sync_actors(self, state):
        rows = [row for row in state.get("actors", []) if not row["mesh"].startswith("bike:")]
        wanted = {row["id"] for row in rows}
        tick = int(state.get("tick", 0))
        render_time = state.get("renderTime")

        # Destroy actors no longer present in CityNav state
        destroy_cmds = []
        for aid in list(self.actors):
            if aid not in wanted:
                destroy_cmds.append(f"vset /object/{self.actors[aid]['ue_name']}/destroy")
                del self.actors[aid]
                self.actor_motion.pop(aid, None)
        if destroy_cmds:
            self.client.request_batch(destroy_cmds, timeout=10.0)

        update_cmds = []
        for row in rows:
            aid = row["id"]
            mesh = str(row.get("mesh", ""))
            kind = "pedestrian" if mesh.startswith("pedestrian") else "vehicle"
            x_cm = float(row["x"]) * 100.0
            y_cm = float(row["z"]) * 100.0
            z_cm = float(row["y"]) * 100.0
            target_yaw = _wrap_deg(math.degrees(float(row["yaw"])) - 90.0)

            spawned = aid not in self.actors
            if spawned:
                ue_name = self._safe_ue_name(aid, kind)
                if kind == "pedestrian":
                    bp = PEDESTRIAN_BLUEPRINT
                    z_off = PEDESTRIAN_Z_OFFSET_CM
                    app_id = self._select_pedestrian_app(row)
                else:
                    bp = self._select_vehicle_blueprint(row)
                    z_off = VEHICLE_Z_OFFSET_CM
                    app_id = None

                # Spawn sequentially so actor is guaranteed registered before set_app / rotation.
                # Note: Do NOT call `set_phy 0` on BP_Character (crashes UE5 CharacterMovement).
                self.client.request(
                    f"vset /objects/spawn_from_path {bp} {ue_name} {x_cm:.2f} {y_cm:.2f} {z_cm + z_off:.2f}",
                    timeout=12.0,
                )
                init_cmds = [f"vset /object/{ue_name}/rotation 0.00 {target_yaw:.2f} 0.00"]
                if app_id is not None:
                    init_cmds.insert(0, f"vbp {ue_name} set_app {app_id}")
                self.client.request_batch(init_cmds, timeout=10.0)

                self.actors[aid] = {
                    "ue_name": ue_name, "kind": kind, "bp": bp,
                    "app_id": app_id, "z_offset": z_off,
                }
                self.actor_motion[aid] = {
                    "x": float(row["x"]), "y": float(row["y"]), "z": float(row["z"]),
                    "yaw": target_yaw, "speed": 0.0, "pitch": 0.0, "roll": 0.0,
                    "tick": tick, "render_time": render_time,
                    "last_loc": None, "last_rot": None, "last_move": None, "crouched": False,
                }

            info = self.actors[aid]
            ue_name = info["ue_name"]
            z_off = info["z_offset"]
            motion = self.actor_motion[aid]

            dt = 0.0
            if not spawned:
                if render_time is not None and motion["render_time"] is not None:
                    cand = float(render_time) - float(motion["render_time"])
                    if 0.002 < cand < 0.5:
                        dt = cand
                if dt == 0.0:
                    cand = (tick - motion["tick"]) * 0.05
                    if 0.002 < cand < 0.5:
                        dt = cand

            dx = float(row["x"]) - motion["x"]
            dz = float(row["z"]) - motion["z"]
            dy = float(row["y"]) - motion["y"]
            ds = math.hypot(dx, dz)
            teleported = spawned or ds > (2.5 if kind == "pedestrian" else 4.0)

            if teleported:
                disp_yaw = target_yaw
                motion["speed"] = 0.0
                motion["pitch"] = 0.0
                motion["roll"] = 0.0
            elif dt > 0.0:
                dyaw = _wrap_deg(target_yaw - motion["yaw"])
                max_turn = (420.0 if kind == "pedestrian" else 180.0) * dt
                disp_yaw = _wrap_deg(motion["yaw"] + max(-max_turn, min(max_turn, dyaw)))
                inst_speed = ds / dt
                motion["speed"] = 0.35 * motion["speed"] + 0.65 * inst_speed
                if kind == "vehicle":
                    slope_pitch = math.degrees(math.atan2(dy, ds)) if ds > 0.03 else motion["pitch"] * 0.85
                    motion["pitch"] = 0.65 * motion["pitch"] + 0.35 * max(-10.0, min(10.0, slope_pitch))
                    yaw_rate = math.radians(dyaw) / dt
                    motion["roll"] = 0.65 * motion["roll"] + 0.35 * max(-1.8, min(1.8, -motion["speed"] * yaw_rate * 0.25))
            else:
                disp_yaw = target_yaw

            loc_key = (round(x_cm, 1), round(y_cm, 1), round(z_cm + z_off, 1))
            if motion["last_loc"] != loc_key:
                update_cmds.append(f"vset /object/{ue_name}/location {x_cm:.2f} {y_cm:.2f} {z_cm + z_off:.2f}")
                motion["last_loc"] = loc_key

            rot_key = (round(motion["pitch"], 1), round(disp_yaw, 1), round(motion["roll"], 1))
            if motion["last_rot"] != rot_key:
                update_cmds.append(f"vset /object/{ue_name}/rotation {motion['pitch']:.2f} {disp_yaw:.2f} {motion['roll']:.2f}")
                motion["last_rot"] = rot_key

            if kind == "pedestrian":
                social_pose = str(row.get("socialPose") or "").lower()
                want_crouch = social_pose in ("crouch", "sit", "seated", "cafe")
                if want_crouch != motion["crouched"]:
                    update_cmds.append(f"vbp {ue_name} {'set_crouch' if want_crouch else 'set_standup'}")
                    motion["crouched"] = want_crouch

                walk_phase = row.get("walkPhase")
                if walk_phase is None or want_crouch:
                    move_cmd = (0, 0)
                elif not teleported and dt > 0.0:
                    # Couple SmartLocomotion linear command to real m/s ground speed
                    vel_pct = 0 if motion["speed"] < 0.08 else int(min(100, max(20, round(motion["speed"] * 52.0))))
                    turn_cmd = int(max(-20, min(20, round(_wrap_deg(target_yaw - motion["yaw"]) * 0.5))))
                    move_cmd = (turn_cmd, vel_pct)
                else:
                    move_cmd = (0, 65 if walk_phase is not None else 0)

                if motion["last_move"] != move_cmd:
                    update_cmds.append(f"vbp {ue_name} set_move {move_cmd[0]} {move_cmd[1]}")
                    motion["last_move"] = move_cmd

            motion["x"] = float(row["x"])
            motion["y"] = float(row["y"])
            motion["z"] = float(row["z"])
            motion["yaw"] = disp_yaw
            motion["tick"] = tick
            motion["render_time"] = render_time

        return update_cmds

    def _build_camera_cmds(self, camera):
        eye = camera["eye"]
        target = camera["target"]
        ex, ey, ez = float(eye[0]) * 100.0, float(eye[2]) * 100.0, float(eye[1]) * 100.0
        dx = float(target[0]) - float(eye[0])
        dy_h = float(target[2]) - float(eye[2])
        dz_u = float(target[1]) - float(eye[1])
        yaw = math.degrees(math.atan2(dy_h, dx))
        pitch = math.degrees(math.atan2(dz_u, max(1e-6, math.hypot(dx, dy_h))))
        fov = float(camera.get("fov", 75.0))

        cam_key = (round(ex, 1), round(ey, 1), round(ez, 1), round(pitch, 2), round(yaw, 2))
        cmds = []
        if self.last_cam != cam_key:
            cmds.append(f"vset /camera/0/location {ex:.2f} {ey:.2f} {ez:.2f}")
            cmds.append(f"vset /camera/0/rotation {pitch:.3f} {yaw:.3f} 0.000")
            self.last_cam = cam_key
        if self.last_fov is None or abs(fov - self.last_fov) > 1e-2:
            cmds.append(f"vset /camera/0/fov {fov:.2f}")
            self.last_fov = fov
        return cmds

    def _grade_and_atmosphere(self, bgra, depth_m, state):
        """Apply fast uint8/int16 physical LUT color grading + depth-occluded haze/rain/snow."""
        preset = STYLE_PRESETS[self.effective_look]
        r_lut, g_lut, b_lut = self._luts[self.effective_look]

        # Pure uint8 LUT pass (~0.8 ms at 960x540)
        rgb = np.empty((bgra.shape[0], bgra.shape[1], 3), dtype=np.uint8)
        rgb[..., 0] = r_lut[bgra[..., 2]]
        rgb[..., 1] = g_lut[bgra[..., 1]]
        rgb[..., 2] = b_lut[bgra[..., 0]]

        sat = preset.get("sat", 1.0)
        if abs(sat - 1.0) > 0.02:
            # Fast int32 fixed-point saturation (no int16 overflow, ~2ms vs 20ms float32)
            s_q = int(round(sat * 256))
            inv_q = 256 - s_q
            r32 = rgb[..., 0].astype(np.int32)
            g32 = rgb[..., 1].astype(np.int32)
            b32 = rgb[..., 2].astype(np.int32)
            luma = (r32 * 77 + g32 * 150 + b32 * 29) >> 8
            rgb[..., 0] = np.clip((luma * inv_q + r32 * s_q) >> 8, 0, 255).astype(np.uint8)
            rgb[..., 1] = np.clip((luma * inv_q + g32 * s_q) >> 8, 0, 255).astype(np.uint8)
            rgb[..., 2] = np.clip((luma * inv_q + b32 * s_q) >> 8, 0, 255).astype(np.uint8)

        # Subtle wet-pavement glossy contrast / reflection cue in lower third for wet styles
        wet = preset.get("wet_sheen", 0.0)
        if wet > 0.0:
            h = rgb.shape[0]
            band = slice(int(h * 0.62), h)
            sub = rgb[band].astype(np.int32)
            hi = np.maximum(0, sub - 125)
            lo = np.minimum(sub, 125)
            rgb[band] = np.clip((lo * int(256 * (1.0 - wet * 0.30)) + hi * int(256 * (1.0 + wet * 1.15))) >> 8, 0, 255).astype(np.uint8)

        # Warm urban streetlight/window highlight preservation on night styles
        if preset.get("night_lamp_glow"):
            src_r = bgra[..., 2].astype(np.int32)
            src_g = bgra[..., 1].astype(np.int32)
            src_b = bgra[..., 0].astype(np.int32)
            bright = np.maximum(0, ((src_r * 4 + src_g * 3 + src_b) >> 3) - 180)
            if np.any(bright > 4):
                rgb[..., 0] = np.minimum(255, rgb[..., 0].astype(np.int32) + ((bright * 3) >> 1)).astype(np.uint8)
                rgb[..., 1] = np.minimum(255, rgb[..., 1].astype(np.int32) + bright).astype(np.uint8)
                rgb[..., 2] = np.minimum(255, rgb[..., 2].astype(np.int32) + (bright >> 1)).astype(np.uint8)

        if self.atmosphere is not None and depth_m is not None:
            cam = state["camera"]
            cam_mat = _camera_matrix(cam["eye"], cam["target"])
            rgb = self.atmosphere.apply(
                rgb,
                np.ascontiguousarray(depth_m, dtype=np.float32),
                cam_mat,
                float(cam.get("fov", 75.0)),
                int(state.get("tick", 0)),
            )

        return np.ascontiguousarray(rgb)

    @staticmethod
    def _build_native_sensors(depth_m, state, frame):
        """Return the camera's depth pass at the CityNav observation resolution."""
        h, w = depth_m.shape[:2]
        # Clean nearest/area downsample to 256x144
        ys = np.linspace(0, h - 1, 144).astype(np.int32)
        xs = np.linspace(0, w - 1, 256).astype(np.int32)
        d_small = depth_m[np.ix_(ys, xs)]
        d_small = np.where(np.isfinite(d_small) & (d_small > 0.0), d_small, 300.0)

        fov = float(state["camera"].get("fov", 75.0))

        def intrinsics(width, height, fov_deg):
            focal = width / (2.0 * math.tan(math.radians(fov_deg) / 2.0))
            return {"width": width, "height": height, "fx": focal, "fy": focal, "cx": width / 2.0, "cy": height / 2.0}

        return {
            "frame": frame,
            "sampleTick": int(state.get("tick", 0)),
            "width": 256,
            "height": 144,
            "depthMeters": d_small.astype(np.float64).round(4).reshape(-1).tolist(),
            "synchronous": False,
            "depthSensorId": "unrealzoo-depth-0",
            "depthEncoding": "meters-unrealzoo-float32",
            "rgbIntrinsics": intrinsics(WIDTH, HEIGHT, fov),
            "depthIntrinsics": intrinsics(256, 144, fov),
        }

    def capture(self, state):
        start = time.perf_counter()
        map_name = Path(str(state.get("nativeMap") or state.get("unrealzooMap") or self.server.active_map or "DowntownWest")).name
        if map_name != self.server.active_map:
            self.server.load_map(map_name)
            self._bind_map()

        context = (state.get("episodeId"), state.get("seed"), state.get("domain"), state.get("look"), state.get("episodeLook"))
        if context != self.context:
            self._apply_style(state)
            self.context = context

        frame_cmds = self._build_camera_cmds(state["camera"])
        frame_cmds.extend(self._sync_actors(state))
        updated = time.perf_counter()

        need_depth = bool(state.get("nativeSensors")) or self.atmosphere is not None
        frame_cmds.append("vget /camera/0/lit_shared")
        if need_depth:
            frame_cmds.append("vget /camera/0/depth_shared")
        replies = self.client.request_batch(frame_cmds, timeout=12.0, use_vbatch=False)
        bgra, _ = self.client.decode_shared_response(replies[-2 if need_depth else -1], cmd="vget /camera/0/lit_shared")
        depth_m = None
        if need_depth:
            depth_raw, _ = self.client.decode_shared_response(replies[-1], cmd="vget /camera/0/depth_shared")
            depth_cm = depth_raw[..., 0] if depth_raw.ndim == 3 else depth_raw
            depth_m = depth_cm.astype(np.float32, copy=False) * np.float32(.01)
        captured = time.perf_counter()

        rgb = self._grade_and_atmosphere(bgra, depth_m, state)
        graded = time.perf_counter()

        self.frame_index += 1
        native_data = self._build_native_sensors(depth_m, state, self.frame_index) if state.get("nativeSensors") and depth_m is not None else None

        jpeg = state.get("imageFormat") == "jpeg"
        data = self.jpeg.encode(rgb) if jpeg else self.encoder.encode(rgb)
        end = time.perf_counter()

        meta = {
            "ms": (end - start) * 1000.0,
            "timings": {
                "state": (updated - start) * 1000.0,
                "renderReadback": (captured - updated) * 1000.0,
                "grade": (graded - captured) * 1000.0,
                "encode": (end - graded) * 1000.0,
            },
            "contentType": "image/jpeg" if jpeg else "image/png",
            "nativeFrame": self.frame_index,
            "nativeMap": self.server.active_map,
            "look": self.effective_look,
        }
        if native_data is not None:
            meta["nativeSensors"] = native_data
        return meta, data

    def close(self):
        try:
            destroy_cmds = [f"vset /object/{info['ue_name']}/destroy" for info in self.actors.values()]
            if destroy_cmds and self.client.is_connected():
                self.client.request_batch(destroy_cmds, timeout=5.0)
        except Exception:
            pass
        self.actors.clear()
        self.server.close()
        self.encoder.close()
