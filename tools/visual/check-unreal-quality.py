"""Replay fixed CityNav states for paired UE image and end-to-end latency comparisons."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import statistics
import subprocess
import time
from uuid import uuid4

import numpy as np
from PIL import Image
import requests


STATES = """
import {CityEngine} from './src/engine.mjs';
import {visualState} from './src/visual-state.mjs';
import {forward} from './src/math.mjs';
const actions=Number(process.argv[1]);
const cases=[
  ['day','bistro-01-e02','outdoor','daylight'],
  ['rain','bistro-01-e02','storm-night','rainy-night'],
  ['cross','bistro-01-e03','outdoor','daylight'],
  ['boulevard','boulevard-01-e02','outdoor','daylight'],
  ['overcast','bistro-01-e02','outdoor','overcast'],
  ['golden','bistro-01-e02','outdoor','golden-hour'],
  ['dry-night','bistro-01-e02','storm-night','dry-night'],
  ['snow','school-02-x02',undefined,'light-snow'],
];
console.log(JSON.stringify(cases.map(([name,episodeId,domain,look])=>{
  const engine=new CityEngine({episodeId,domain});
  const frames=[];
  for(let i=0;i<=actions;i++){
    const {x,y,z,yaw}=engine.player,f=forward(yaw);
    const camera={eye:[x,y+.66,z],target:[x+4*f[0],y+.60,z+4*f[1]],fov:70,far:160};
    frames.push({...visualState(engine,camera),look});
    engine.step({throttle:.5,turn:i%16<8?.12:-.12},2);
  }
  return {name,frames};
})));
"""


def summary(values):
    return {"median": round(statistics.median(values), 2),
            "p95": round(float(np.percentile(values, 95)), 2)}


def check(args):
    args.output.mkdir(parents=True, exist_ok=True)
    if args.states:
        cases = json.loads(args.states.read_text())
        cases = [{**case, "frames": case["frames"][:args.actions + 1]} for case in cases]
    else:
        cases = json.loads(subprocess.check_output(
            ["node", "--input-type=module", "--eval", STATES, str(args.actions)],
            cwd=Path(__file__).resolve().parents[2], text=True))
    (args.output / "states.json").write_text(json.dumps(cases, separators=(",", ":")))
    records = {}
    with requests.Session() as session:
        session.trust_env = False
        for case in cases:
            name, frames = case["name"], case["frames"]
            if args.case and name not in args.case:
                continue
            rows = []
            for repeat in range(args.rounds):
                stream = str(uuid4())
                # Prewarm only the initial fixed pose. Measured frames advance normally.
                for index, state in enumerate([frames[0]] * args.warmup + frames):
                    key = str(uuid4())
                    start = time.perf_counter()
                    response = session.post(f"{args.url}/eden/photo/frame", json={
                        **state, "key": key, "stream": stream, "method": "city-ue", "imageFormat":args.format}, timeout=930)
                    response.raise_for_status()
                    elapsed = (time.perf_counter() - start) * 1000
                    assert response.headers["X-CityNav-Frame"] == key
                    assert int(response.headers["X-CityNav-Tick"]) == state["tick"]
                    if index < args.warmup:
                        continue
                    timings = {item.split(";dur=")[0]: float(item.split(";dur=")[1])
                               for item in response.headers.get("Server-Timing", "").split(", ") if item}
                    rows.append({"round": repeat, "tick": state["tick"], "httpMs": round(elapsed, 2),
                                 "renderMs": float(response.headers["X-CityNav-Render-Ms"]),
                                 "bytes": len(response.content), "timings": timings})
                    frame = index - args.warmup
                    if repeat == 0 and (frame % 8 == 0 or frame == len(frames) - 1):
                        suffix='jpg' if args.format=='jpeg' else 'png'
                        (args.output / f"{name}-{frame:03d}.{suffix}").write_bytes(response.content)
                        pixels = np.asarray(Image.open(BytesIO(response.content)).convert("RGB"))
                        assert pixels.shape == (540, 960, 3)
                        assert np.percentile(pixels, 95) - np.percentile(pixels, 5) > 10
            records[name] = {"httpMs": summary([row["httpMs"] for row in rows]),
                             "renderMs": summary([row["renderMs"] for row in rows]),
                             "timings": {key: summary([row["timings"][key] for row in rows])
                                         for key in rows[0]["timings"]}, "records": rows}
            (args.output / "results.json").write_text(json.dumps(records, indent=2))
            print(name, json.dumps({key: val for key, val in records[name].items() if key != "records"}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8788")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--states", type=Path)
    parser.add_argument("--case", action="append")
    parser.add_argument("--actions", type=int, default=48)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--warmup", type=int, default=8)
    parser.add_argument("--format", choices=('png','jpeg'), default='png')
    check(parser.parse_args())
