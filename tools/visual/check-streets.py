"""Replay equal-length UE RGB-D probes across the synthetic street families."""

import argparse
import csv
import json
import math
from pathlib import Path
from subprocess import check_output
from uuid import uuid4

import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[2]
FAMILIES = "waterfront boulevard oldtown market nightmarket park transit plaza office school works depot campus clinic".split()
STATES = """
import {CityEngine} from './src/engine.mjs'
import {visualState} from './src/visual-state.mjs'
import {forward} from './src/math.mjs'
const [episodeId, count] = process.argv.slice(1)
const e=new CityEngine({episodeId,robotId:'go2',domain:'outdoor',sensors:[]}), frames=[]
for(let i=0;i<=Number(count);i++) {
  const {x,y,z,yaw}=e.player,f=forward(yaw)
  frames.push(visualState(e,{eye:[x,y+1.28,z],target:[x+4*f[0],y+1.04,z+4*f[1]],fov:78,far:160}))
  e.step({throttle:.35,turn:.05},1)
}
console.log(JSON.stringify({frames,buildings:e.world.layout.buildings}))
"""


def views(state, buildings):
    # Diagnostic cameras do not move the robot, traffic or simulation clock.
    def view(x, z, tx, tz, pitch, fov=78):
        return dict(
            state,
            camera=dict(
                eye=[x, 1.38, z], target=[tx, 1.38 + pitch, tz], fov=fov, far=160
            ),
        )

    x, _, z = state["camera"]["eye"]
    for deg in (45, 90, 175, 257, 315):
        a = math.radians(deg)
        yield str(deg), view(x, z, x + math.sin(a) * 5, z + math.cos(a) * 5, 0.16)
    for kind in ("pedestrian", "car", "bike", "van"):
        actors = [r for r in state["actors"] if r["mesh"].startswith(kind + ":")]
        if actors:
            person = kind == "pedestrian"
            obj = actors[-1] if person else actors[0]
            x, z, yaw = obj["x"], obj["z"], obj["yaw"] + 0.71
            dist = 2.6 if person else 4.8
            yield (
                kind,
                view(
                    x + math.sin(yaw) * dist, z + math.cos(yaw) * dist, x, z, -0.32, 68
                ),
            )
    for n, b in enumerate(
        sorted(buildings, key=lambda b: -(b["x2"] - b["x1"]) * (b["z2"] - b["z1"]))[:3]
    ):
        x = (b["x1"] + b["x2"]) * 0.5
        sign = 1 if b["z1"] + b["z2"] <= 0 else -1
        z = b["z2"] if sign == 1 else b["z1"]
        yield "shop" + str(n), view(x - 4, z + sign * 6, x, z, 1)


def probe(args):
    output = args.output
    output.mkdir(exist_ok=True, parents=True)
    stream = str(uuid4())
    client = requests.Session()
    client.trust_env = False
    api = args.url.rstrip("/") + "/eden/photo/"
    for family in args.families:
        episode = family + (
            "-01-e01"
            if family in ("campus", "clinic", "office", "works")
            else "-01-s14"
        )
        raw = json.loads(
            check_output(
                [
                    "node",
                    "--input-type=module",
                    "--eval",
                    STATES,
                    episode,
                    str(args.frames),
                ],
                cwd=ROOT,
            )
        )
        frames = raw["frames"]
        look = "dry-night" if family == "nightmarket" else "daylight"
        tag = family if look == "daylight" else family + "-" + look

        def frame(state, label=None):
            key = str(uuid4())
            result = client.post(
                api + "frame",
                json=dict(
                    state,
                    stream=stream,
                    key=key,
                    method="city-ue",
                    look=look,
                    imageFormat="jpeg",
                    nativeSensors=True,
                    **({"presentation": args.presentation} if args.presentation else {}),
                ),
                timeout=930,
            )
            result.raise_for_status()
            assert result.headers["X-CityNav-Frame"] == key
            assert int(result.headers["X-CityNav-Tick"]) == state["tick"]
            assert "X-CityNav-Native-Sensors" in result.headers
            mode = result.headers["X-CityNav-Presentation"]
            assert not args.presentation or args.presentation == mode
            if label:
                (output / f"{tag}-{label}.jpg").write_bytes(result.content)
            if label == "start":
                packet = client.get(api + "sensors/" + key, timeout=20)
                packet.raise_for_status()
                depth = packet.json()
                assert depth["sampleTick"] == state["tick"]
                values = np.asarray(depth["depthMeters"])
                assert (
                    values.size == 256 * 144
                    and np.isfinite(values).all()
                    and values.max() > values.min()
                )
                (output / f"{tag}-depth.json").write_text(json.dumps(depth))
            return float(result.headers["X-CityNav-Render-Ms"]), mode

        first, mode = frame(frames[0], "start")
        times = [frame(state)[0] for state in frames[1:]]
        (output / f"{tag}-time.json").write_text(
            json.dumps(dict(load=first, times=times, presentation=mode))
        )
        print(
            episode,
            "first",
            first,
            "motion p50/p95",
            np.percentile(times, [50, 95]),
            flush=True,
        )
        if not args.no_views:
            for name, state in views(frames[0], raw["buildings"]):
                frame(state, name)
    client.close()


def summarize(folder):
    records = []
    for f in sorted(folder.glob("*-time.json")):
        record = json.loads(f.read_text())
        records.append(
            (f.name.removesuffix("-time.json"), [record["load"]], record["times"])
        )
    if not records:
        raise ValueError(f"No timing files in {folder}")
    with (folder / "timing.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "scene",
                "first_median_ms",
                "moving_frames",
                "p50_ms",
                "p95_ms",
                "max_ms",
                "over_50ms",
            ]
        )
        combined = (
            "all",
            [t for _, loads, _ in records for t in loads],
            [t for _, _, ts in records for t in ts],
        )
        for name, loads, ts in records + [combined]:
            writer.writerow(
                [
                    name,
                    round(float(np.median(loads)), 2),
                    len(ts),
                    *np.percentile(ts, [50, 95, 100]).round(2),
                    sum(t > 50 for t in ts),
                ]
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8771")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--frames", type=int, default=45)
    parser.add_argument("--presentation", choices=("cinematic", "standard"))
    parser.add_argument("--families", nargs="+", choices=FAMILIES, default=FAMILIES)
    parser.add_argument("--no-views", action="store_true")
    parser.add_argument("--summarize-only", action="store_true")
    args = parser.parse_args()
    if args.frames <= 0:
        parser.error("--frames must be positive")
    if not args.summarize_only:
        probe(args)
    summarize(args.output)
