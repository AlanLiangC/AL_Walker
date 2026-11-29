"""Drive a UE5 episode from asynchronous JPEG observations in a real browser."""
import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright


async def check(args):
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(args=['--no-sandbox','--disable-dev-shm-usage',
            '--use-gl=angle','--use-angle=vulkan','--disable-vulkan-surface'])
        page = await browser.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        await page.goto(args.url+'/?renderer=original&episode='+args.episode)
        await page.wait_for_function('!!window.CityNav')
        requested, release = asyncio.Event(), asyncio.Event()

        async def hold_first_frame(route):
            if not requested.is_set():
                requested.set()
                await release.wait()
            await route.continue_()

        await page.route('**/eden/photo/frame', hold_first_frame)
        await page.evaluate("""async ({episode,method})=>{
          CityNav.policy.reset({episodeId:episode,robotId:'go2'});
          window.live=await CityNav.rendered.openLive({method});
          window.firstFrame=live.next();
        }""", {'episode':args.episode,'method':args.method})
        try:
            await asyncio.wait_for(requested.wait(), timeout=15)
            await page.wait_for_function('CityNav.snapshot().time >= .2', timeout=5000)
            before = await page.evaluate('CityNav.snapshot().time')
            assert await page.evaluate('live.act({throttle:.2}).accepted')
            await page.wait_for_function('t=>CityNav.snapshot().time>=t+.2', arg=before, timeout=5000)
            assert await page.evaluate('live.act({throttle:0,brake:true}).accepted')
            advanced_while_waiting = await page.evaluate('CityNav.snapshot().time')
        finally:
            release.set()
        result = await page.evaluate("""async seconds=>{
          const canvas=new OffscreenCanvas(16,9),ctx=canvas.getContext('2d',{willReadFrequently:true});
          let frame=await firstFrame;
          const samples=[],start=performance.now();
          const initial=CityNav.snapshot();
          try {
            while (!frame.done&&performance.now()<start+seconds*1000) {
              const picture=await createImageBitmap(frame.image);
              ctx.drawImage(picture,0,0,16,9);
              picture.close();
              const pixels=ctx.getImageData(5,4,6,2).data;
              const light=pixels.filter((_,i)=>i%4===1).reduce((sum,value)=>sum+value,0)/12;
              const action={throttle:light>128?.42:.55,turn:0};
              const applied=live.act(action);
              samples.push({simTick:frame.simTick,sampleTime:frame.observation.time,media:frame.image.type,
                sensors:!!frame.nativeSensors,ageMs:frame.ageMs,accepted:applied.accepted});
              frame=await live.next({timeoutMs:5000});
            }
            const final=CityNav.snapshot();
            return {samples,seconds:(performance.now()-start)/1000,time:final.time-initial.time,
              traveled:final.traveled-initial.traveled};
          } finally {
            live.close();
          }
        }""", args.seconds)
        await browser.close()
    rows = result['samples']
    assert len(rows)>=5 and all(row['media']=='image/jpeg' and not row['sensors'] for row in rows), result
    assert all(round(row['sampleTime']*20)==row['simTick'] for row in rows), result
    assert len({row['simTick'] for row in rows})==len(rows), result
    assert .9<=result['time']/result['seconds']<=1.05, result
    assert result['traveled']>.15 and sum(row['accepted'] for row in rows)>=5, result
    assert not errors, errors
    result['observationHz']=len(rows)/result['seconds']
    result['actionHz']=sum(row['accepted'] for row in rows)/result['seconds']
    result['clockRate']=result['time']/result['seconds']
    result['simSecondsBeforeFirstFrame']=advanced_while_waiting
    result['method']=args.method
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='samples'}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='http://127.0.0.1:8771')
    parser.add_argument('--episode',default='native-01-e02')
    parser.add_argument('--method',choices=('city-native','city-ue'),default='city-native')
    parser.add_argument('--seconds',type=float,default=5)
    parser.add_argument('--output',type=Path,required=True)
    asyncio.run(check(parser.parse_args()))
