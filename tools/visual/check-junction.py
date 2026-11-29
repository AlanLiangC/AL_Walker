"""Check both CityNav input loops against the local RTX render service."""
import argparse
import asyncio
import base64
from io import BytesIO
import json
from pathlib import Path
from statistics import median, quantiles
import uuid

import av
import numpy as np
from PIL import Image
from playwright.async_api import async_playwright, expect
import requests


POLICY_PROBE = """
async ({episode,classic,domain,seed,look,actions,method,referenceMethod}) => {
  const config={...(classic?{taskId:episode}:{episodeId:episode}),robotId:'go2',recordTrajectory:true,
    ...(domain?{domain}:{}),...(seed===null?{}:{seed})};
  const style=look??undefined;
  CityNav.policy.reset(config);
  const first=CityNav.snapshot();
  const imageStats=async frame=>{
    const bitmap=await createImageBitmap(frame.image);
    const canvas=new OffscreenCanvas(72,40),ctx=canvas.getContext('2d',{willReadFrequently:true});
    ctx.drawImage(bitmap,0,0,72,40);
    const data=ctx.getImageData(0,0,72,40).data;
    const bands=[0,0];
    let minimum=255,maximum=0;
    for(let i=0;i<data.length;i+=4){
      const y=(data[i]+data[i+1]+data[i+2])/3;
      bands[(i/4)%72>=36?1:0]+=y;
      minimum=Math.min(minimum,y);
      maximum=Math.max(maximum,y);
    }
    const dimensions=[bitmap.width,bitmap.height];
    bitmap.close();
    const bytes=new Uint8Array(await frame.image.arrayBuffer());
    const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),
      b=>b.toString(16).padStart(2,'0')).join('');
    return {dimensions,bands,contrast:maximum-minimum,hash};
  };
  const save=async frame=>{
    const png=new Uint8Array(await frame.image.arrayBuffer());
    return btoa(Array.from(png,b=>String.fromCharCode(b)).join(''));
  };
  const rtxFrames=[],pathFrames=[];
  let frame=await CityNav.rendered.observe({method,style});
  const opening=await save(frame);
  const records=[];
  let staleRejected=false;
  for(let i=0;i<actions;i++){
    const stats=await imageStats(frame);
    if(i%2===0) rtxFrames.push(await save(frame));
    const turn=stats.bands[0]<stats.bands[1]?0.16:-0.16;
    const action={throttle:stats.contrast>30?0.53:0.32,turn};
    const previous=frame.observationId,t0=performance.now();
    const tick=frame.simTick;
    frame=await CityNav.rendered.step(action,{observationId:previous,ticks:2});
    records.push({tick,next:frame.simTick,action,renderMs:frame.renderMs,timings:frame.timings,
      latencyMs:performance.now()-t0,...stats});
    if(i===0){
      try{await CityNav.rendered.step(action,{observationId:previous,ticks:2});}
      catch{staleRejected=true;}
    }
  }
  const end=CityNav.snapshot();
  const last=await save(frame);
  CityNav.policy.reset(config);
  const reference=await CityNav.rendered.observe({method:referenceMethod,style});
  const pathStats=await imageStats(reference);
  frame=reference;
  const pathTimes=[];
  for(let i=0;i<actions;i++){
    if(i%2===0) pathFrames.push(await save(frame));
    frame=await CityNav.rendered.step(records[i].action,{observationId:frame.observationId,ticks:2});
    pathTimes.push(frame.renderMs);
  }
  const sameTrajectory=JSON.stringify(end)===JSON.stringify(CityNav.snapshot());
  return {opening,path:pathFrames[0],last,rtxFrames,pathFrames,pathStats,pathTimes,records,staleRejected,sameTrajectory,
    displacement:Math.hypot(end.player.x-first.player.x,end.player.z-first.player.z),
    actorDisplacement:Math.max(...end.actors.map((a,i)=>Math.hypot(a.x-first.actors[i].x,a.z-first.actors[i].z)))};
}
"""


SIGNAL_STATES = """
import {CityEngine} from './src/engine.mjs';
import {lightPoles} from './src/city.mjs';
import {visualState} from './src/visual-state.mjs';
{
  const [episodeId,domain,seed,classic]=process.argv.slice(1);
  const engine=new CityEngine({...(classic?{taskId:episodeId}:{episodeId}),
    ...(domain?{domain}:{}),...(seed?{seed:Number(seed)}:{})});
  const post=classic?lightPoles[0]:engine.world.layout.posts.find(item=>['signal','guard'].includes(
    engine.world.crossings.find(c=>c.id===item.crossing).mode));
  if (!post) {
    console.log('{}');
    process.exit(0);
  }
  const ground=engine.world.surfaceAt(post.x,post.z);
  const height=ground+(classic?2.635:engine.world.layout.authored?2.315:2.395);
  const camera={eye:[post.x+2.5,height,post.z],target:[post.x,height,post.z],fov:65,far:50};
  const states={};
  for(let i=0;i<800;i++){
    const state=visualState(engine,camera);
    states[state.signals[post.crossing]?'green':'red']??=state;
    if(states.red&&states.green) break;
    engine.step({throttle:0,turn:0,brake:true});
  }
  console.log(JSON.stringify(states));
}
"""


async def check_signals(args, method):
    process = await asyncio.create_subprocess_exec("node", "--input-type=module", "--eval", SIGNAL_STATES, args.episode,
        args.domain or "", "" if args.seed is None else str(args.seed),
        "classic" if args.classic else "",
        cwd=Path(__file__).resolve().parents[2], stdout=asyncio.subprocess.PIPE)
    output, _ = await process.communicate()
    assert process.returncode == 0
    states = json.loads(output)
    if not states:
        return {}
    evidence = {}
    for name in ("red", "green"):
        state = states[name]
        key = str(uuid.uuid4())
        response = await asyncio.to_thread(requests.post, f"{args.url}/eden/photo/frame",
            json={**state, "key":key, "method":method, **({"look": args.look} if args.look else {})}, timeout=30)
        response.raise_for_status()
        assert response.headers["x-citynav-frame"] == key
        assert int(response.headers["x-citynav-tick"]) == state["tick"]
        data = response.content
        image = Image.open(BytesIO(data)).convert("RGB")
        w, h = image.size
        rgb = np.array(image.crop((w//2-36,h//2-78,w//2+36,h//2+78)), dtype=np.float32)
        red, green, blue = rgb.transpose(2,0,1)
        counts = {"red": int(((red>100)&(red>green*1.45)&(red>blue*1.45)).sum()),
                  "green": int(((green>100)&(green>red*1.45)&(green>blue*1.20)).sum())}
        evidence[name] = {"tick":state["tick"],**counts}
        suffix = "-live" if method == args.method else ""
        (args.output / f"signal{suffix}-{name}.png").write_bytes(data)
    assert evidence["red"]["red"] > 10 and evidence["green"]["green"] > 10, evidence
    assert evidence["red"]["red"] > evidence["green"]["red"]*2, evidence
    assert evidence["green"]["green"] > evidence["red"]["green"]*2, evidence
    return evidence


def compare_sequence(directory, count, name):
    with av.open(str(directory / name), "w", options={"movflags":"+faststart"}) as video:
        stream = video.add_stream("libx264", rate=5)
        for index in range(count):
            with Image.open(directory / f"rtx-{index:02d}.png") as left, Image.open(directory / f"path-{index:02d}.png") as right:
                images = np.concatenate((np.array(left.convert("RGB")), np.array(right.convert("RGB"))), axis=1)
            if index == 0:
                stream.height, stream.width = images.shape[:2]
                stream.pix_fmt = "yuv420p"
            frame = av.VideoFrame.from_ndarray(images, format="rgb24")
            for packet in stream.encode(frame):
                video.mux(packet)
        for packet in stream.encode():
            video.mux(packet)


async def verify(args):
    args.output.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(args=[
            "--no-sandbox", "--disable-dev-shm-usage",
            "--use-gl=angle", "--use-angle=vulkan", "--disable-vulkan-surface",
        ])
        page = await browser.new_page(viewport={"width": 1500, "height": 940})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.add_init_script("""
            window.photoEvents=[];
            addEventListener('citynav-eden',event=>{
                if(event.detail.type==='photo-present') photoEvents.push(event.detail);
            });
        """)
        selection = "scene=classic-city" if args.classic else f"episode={args.episode}"
        await page.goto(f"{args.url}/src/?eden=/eden&{selection}&view=robot&edenCompare=1&edenDiagnostics=1")
        await page.wait_for_function("!!window.CityNav")
        if args.classic or args.domain or args.seed is not None:
            await page.locator("#configure").click()
            if args.classic:
                await page.locator("#task-select").select_option(args.episode)
            if args.domain:
                await page.locator("#domain-select").select_option(args.domain)
            if args.seed is not None:
                await page.locator("#seed").fill(str(args.seed))
            await page.locator("#load-setup").click()
            await expect(page.locator("#setup")).not_to_be_visible()
        await page.locator("[data-eden=photo]").click()
        await page.locator("#photo-method").select_option(args.method)
        await page.wait_for_function("method=>photoEvents.some(e=>e.method===method)", arg=args.method, timeout=930000)
        if args.look:
            await page.locator("#reference-style").select_option(args.look)
            first = await page.evaluate("photoEvents.at(-1).frameId")
            await page.locator("#reference-start").click()
            await page.wait_for_function("id=>photoEvents.at(-1).frameId!==id", arg=first, timeout=120000)
        await page.locator("#run").click()
        await page.keyboard.down("w")
        await page.wait_for_function("CityNav.snapshot().traveled > 0.45", timeout=60000)
        await page.keyboard.up("w")
        await page.keyboard.down("d")
        await page.wait_for_function("Math.abs(CityNav.snapshot().player.yawRate)>0.1", timeout=30000)
        await page.keyboard.up("d")
        await page.locator("#run").click()
        await expect(page.locator("#run-state")).to_have_attribute("data-state", "paused")
        keyboard = await page.evaluate("""method => ({
          traveled: CityNav.snapshot().traveled, events: photoEvents.filter(e=>e.method===method)
        })""", args.method)
        assert len({event["simTick"] for event in keyboard["events"]}) >= 3
        await page.wait_for_function("document.querySelector('#eden-status').dataset.state==='ready'")
        assert all(event["originalTick"] == event["simTick"] for event in keyboard["events"])
        await page.screenshot(path=args.output / "keyboard.png")
        await page.locator("#return-to-start").click()
        assert await page.evaluate("CityNav.snapshot().time") == 0
        await page.locator("[data-eden=original]").click()

        result = await page.evaluate(POLICY_PROBE, {
            "episode": args.episode, "domain": args.domain, "seed": args.seed,
            "look": args.look, "actions": args.actions, "classic": args.classic, "method": args.method,
            "referenceMethod": args.reference_method,
        })
        for name in ("opening", "path", "last"):
            (args.output / f"{name}.png").write_bytes(base64.b64decode(result.pop(name)))
        for mode in ("rtx", "path"):
            for index, frame in enumerate(result.pop(mode+"Frames")):
                (args.output / f"{mode}-{index:02d}.png").write_bytes(base64.b64decode(frame))
        records = result["records"]
        assert result["staleRejected"] and result["actorDisplacement"] > 0.1 and result["displacement"] > 0.1
        assert result["sameTrajectory"]
        assert all(row["next"] == row["tick"]+2 and row["contrast"] > 30 for row in records)
        assert len({row["hash"] for row in records}) == len(records)
        assert result["pathStats"]["contrast"] > 30 and not errors, errors
        result["keyboard"] = keyboard
        result["method"] = args.method
        result["referenceMethod"] = args.reference_method
        result["signals"] = await check_signals(args, args.reference_method)
        result["rtxSignals"] = await check_signals(args, args.method)
        result["medianRenderMs"] = median(row["renderMs"] for row in records)
        result["medianLoopMs"] = median(row["latencyMs"] for row in records)
        result["p95LoopMs"] = quantiles((row["latencyMs"] for row in records), n=20, method="inclusive")[18]
        result["maxLoopMs"] = max(row["latencyMs"] for row in records)
        result["referenceMs"] = median(result["pathTimes"])
        video_name = "ue-vs-rtx-path.mp4" if args.method == "city-ue" else "rtx-vs-path.mp4"
        compare_sequence(args.output, (args.actions+1)//2, video_name)
        (args.output / "closed-loop.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps({key: result[key] for key in ("displacement", "actorDisplacement", "medianRenderMs",
                         "medianLoopMs", "p95LoopMs", "maxLoopMs", "referenceMs")}, indent=2), flush=True)
        await browser.close()
        if args.max_p95 is not None:
            assert result["p95LoopMs"] <= args.max_p95, f'{result["p95LoopMs"]:.1f} ms exceeds {args.max_p95:g} ms'


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8771")
    parser.add_argument("--episode", default="boulevard-09-x06")
    parser.add_argument("--classic", action="store_true")
    parser.add_argument("--domain")
    parser.add_argument("--look")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--actions", type=int, default=16)
    parser.add_argument("--method", choices=("city-rtx", "city-ue"), default="city-rtx")
    parser.add_argument("--reference-method", default="city-path")
    parser.add_argument("--max-p95", type=float)
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(verify(parser.parse_args()))
