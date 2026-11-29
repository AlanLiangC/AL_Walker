"""Smoke-test every authored layout and visual preset against the native RTX server."""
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
import { CityEngine } from './src/engine.mjs';
import { tasks } from './src/city.mjs';
import { sceneCatalog, episodeCatalog, challengeCatalog } from './src/scene-families.mjs';
import { domainProfiles } from './src/domain.mjs';
import { referenceStyles } from './src/reference-styles.mjs';
import { visualState } from './src/visual-state.mjs';
import { forward } from './src/math.mjs';

function state(episodeId,domain,look,seed,classic=false) {
  const world=new CityEngine({...(classic?{taskId:episodeId}:{episodeId}),domain,seed});
  const {x,y,z,yaw}=world.player,f=forward(yaw);
  const camera={eye:[x,y+.66,z],target:[x+4*f[0],y+.60,z+4*f[1]],fov:70,far:160};
  return {...visualState(world,camera),...(look?{look}:{})};
}
const layouts=sceneCatalog.map(({id,family})=>({key:id,group:'layout',family,state:state(id+'-e02')}));
layouts.push({key:'classic-city',group:'layout',family:'classic-city',
  state:state(tasks[0].id,'outdoor',undefined,undefined,true)});
const legacy=tasks.map(({id})=>({key:id,group:'classic-task',state:state(id,'outdoor',undefined,undefined,true)}));
const domains=Object.keys(domainProfiles).map(id=>({key:id,group:'domain',state:state('boulevard-09-x06',id)}));
const looks=referenceStyles.map(([id])=>({key:id,group:'look',state:state('boulevard-01-e02','outdoor',id)}));
const custom=state('transit-09-x06','storm-night',undefined,713781);
const cases=[...layouts,...legacy,...domains,...looks,{key:'custom-seed',group:'seed',state:custom}];
const defined=new Set();
for (const episode of [...episodeCatalog,...challengeCatalog]) {
  for (const actor of new CityEngine({episodeId:episode.id}).actors) {
    defined.add(actor.kind+':'+actor.color);
  }
}
for (const task of tasks) {
  for (const actor of new CityEngine({taskId:task.id}).actors) defined.add(actor.kind+':'+actor.color);
}
console.log(JSON.stringify({cases,episodeCount:episodeCatalog.length+challengeCatalog.length+tasks.length,
  actorKeys:[...defined]}));
"""


def check(args):
    args.output.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[2]
    info = json.loads(subprocess.check_output(["node", "--input-type=module", "--eval", STATES],
                                              cwd=root, text=True))
    supported = json.loads(subprocess.check_output(
        ["node", root / "tools/visual/export-scene.mjs", "--catalog"], text=True))
    assert info["episodeCount"] == len(supported["episodes"])
    assert set(info["actorKeys"]) <= set(supported["actorKeys"])
    samples = set()
    with requests.Session() as session:
        session.trust_env = False
        profile = session.get(f"{args.url}/eden/photo/config", timeout=15)
        profile.raise_for_status()
        live = next(method for method in profile.json()["methods"] if method["id"] == args.method)
        for name in ("scenes", "domains", "looks"):
            assert set(live[name]) == set(supported[name])
        endpoint = f"{args.url}/eden/photo/frame"
        records = []
        for case in info["cases"]:
            category, name, state = case["group"], case["key"], case["state"]
            if args.group and category not in args.group:
                continue
            if args.families_only and category == "layout" and case["family"] in samples:
                continue
            key = str(uuid4())
            start = time.perf_counter()
            response = session.post(endpoint, json=state | {"method":args.method, "key":key}, timeout=930)
            response.raise_for_status()
            elapsed = round((time.perf_counter() - start)*1000, 1)
            assert response.headers["X-CityNav-Frame"] == key
            assert int(response.headers["X-CityNav-Tick"]) == state["tick"]
            with Image.open(BytesIO(response.content)) as frame:
                assert frame.size == (live["width"], live["height"])
                pixels = np.asarray(frame.convert("RGB"))
                luma = pixels.mean(axis=2)
                contrast = round(float(np.percentile(luma, 95)-np.percentile(luma, 5)), 2)
                assert contrast > 5, (category, name, contrast)
            family = case.get("family")
            if family is None or family not in samples:
                (args.output / f"{category}-{name}.png").write_bytes(response.content)
                samples.add(family)
            records.append({"case":name, "group":category, "episode":state["episodeId"],
                            "actors":len(state["actors"]), "firstFrameMs":elapsed, "contrast":contrast})
            if len(records) % 12 == 0:
                print(f"{len(records)} {args.method} frames verified", flush=True)
        invalid = session.post(endpoint, json=state | {"key":str(uuid4()), "method":args.method,
                                                       "scene":"unknown"}, timeout=10)
        assert invalid.status_code == 400
    content = {"method": args.method, "episodeMetadata": info["episodeCount"], "frames": records,
               "layoutFrames": sum(row["group"] == "layout" for row in records),
               "domainFrames": sum(row["group"] == "domain" for row in records),
               "styleFrames": sum(row["group"] == "look" for row in records),
               "classicRoutedFrames": sum(row["group"] == "classic-task" for row in records),
               "medianSwitchMs": statistics.median(row["firstFrameMs"] for row in records)}
    (args.output / "catalog.json").write_text(json.dumps(content, ensure_ascii=False, indent=2))
    print(json.dumps({key: value for key,value in content.items() if key != "frames"}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8771")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--method", choices=("city-rtx", "city-ue"), default="city-rtx")
    parser.add_argument("--families-only", action="store_true")
    parser.add_argument("--group", action="append", choices=("layout", "classic-task", "domain", "look", "seed"))
    check(parser.parse_args())
