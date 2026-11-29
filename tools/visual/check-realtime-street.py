"""Measure presented UE frames and real simulation time in the actual browser."""
import argparse
import asyncio
import copy
import json
from pathlib import Path

import numpy as np
from playwright.async_api import async_playwright, expect


def native_rss():
    """Optional Linux metric for the local capture editor, independent of Chromium."""
    project=str(Path(__file__).resolve().parents[2]/'.eden/unreal/project/CityNavUE.uproject').encode()
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            command=(proc/'cmdline').read_bytes().split(b'\0')
            if (project in command and command[0].endswith(b'/UnrealEditor')) or (
                    command[0].endswith(b'/CarlaUnreal-Linux-Shipping') and any(b'24561' in a for a in command)):
                return int(next(line.split()[1] for line in (proc/'status').read_text().splitlines()
                                if line.startswith('VmRSS:')))/1024
        except (OSError,StopIteration):
            continue


async def check(args):
    args.output.mkdir(parents=True,exist_ok=True)
    async with async_playwright() as driver:
        browser=await driver.chromium.launch(args=['--no-sandbox','--disable-dev-shm-usage',
            '--use-gl=angle','--use-angle=vulkan','--disable-vulkan-surface'])
        page=await browser.new_page(viewport={'width':1500,'height':940})
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.add_init_script("""
          window.framesUE=[];window.requestsUE=0;
          const originalFetch=fetch;
          window.fetch=(url,...args)=>{
            if(String(url).endsWith('/photo/frame')) requestsUE++;
            return originalFetch(url,...args);
          };
          addEventListener('citynav-eden',e=>{
            if(e.detail.type==='photo-present'&&e.detail.realtime) framesUE.push(e.detail);
          });
        """)
        await page.goto(args.url+'/?episode='+args.episode+'&edenDiagnostics=1')
        await page.wait_for_function("framesUE.length>0||document.querySelector('#eden-status').dataset.state==='fallback'",timeout=930000)
        assert await page.evaluate('framesUE.length>0'),await page.locator('#eden-status').text_content()
        await expect(page.locator('[data-eden=photo]')).to_have_attribute('aria-pressed','true')
        await expect(page.locator('#photo-playback')).to_have_count(0)
        if args.look:
            previous=await page.evaluate('framesUE.at(-1).frameId')
            await page.locator('#reference-controls summary').click()
            await page.locator('#reference-style').select_option(args.look)
            await page.locator('#reference-start').click()
            await page.wait_for_function("id=>framesUE.at(-1)?.frameId!==id||document.querySelector('#eden-status').dataset.state==='fallback'",arg=previous,timeout=930000)
            assert await page.evaluate('id=>framesUE.at(-1)?.frameId!==id',previous),await page.locator('#eden-status').text_content()
        if args.latency_ms:
            network=await page.context.new_cdp_session(page)
            await network.send('Network.enable')
            await network.send('Network.emulateNetworkConditions',{'offline':False,'latency':args.latency_ms,
                'downloadThroughput':64*1024*1024,'uploadThroughput':16*1024*1024})
        await page.locator('#run').click()
        await page.keyboard.down('w')
        await page.wait_for_timeout(3000)
        start=await page.evaluate("({at:performance.now(),tick:CityNav.snapshot().time,from:framesUE.length,requests:requestsUE})")
        rss_start=native_rss()
        await page.wait_for_timeout(args.seconds*1000)
        end=await page.evaluate("({at:performance.now(),time:CityNav.snapshot().time,frames:framesUE,requests:requestsUE})")
        rss_end=native_rss()
        await page.keyboard.up('w')
        await page.locator('#run').click()
        await page.wait_for_function("document.querySelector('#eden-status').dataset.state==='ready'",timeout=120000)
        await page.screenshot(path=args.output/'driving.png')
        records=end['frames'][start['from']:]
        intervals=np.diff([f['at'] for f in records])
        seconds=(end['at']-start['at'])/1000
        rate=len(records)/seconds
        speed=(end['time']-start['tick'])/seconds
        assert .95<speed<1.05,('simulation slowed down',speed)
        assert len({f['frameId'] for f in records})==len(records)
        assert any(f['presentationTime'] is not None for f in records)
        assert not errors,errors
        result={'episode':args.episode,'look':args.look or 'domain','networkLatencyMs':args.latency_ms,
            'frames':len(records),'seconds':seconds,'fps':rate,
            'requestFps':(end['requests']-start['requests'])/seconds,
            'intervalMs':{'median':float(np.median(intervals)),'p95':float(np.percentile(intervals,95))},
            'renderMs':{'median':float(np.median([f['renderMs'] for f in records])),
                        'p95':float(np.percentile([f['renderMs'] for f in records],95))},
            'simulationRate':speed,'pageErrors':errors,'records':records}
        if rss_start is not None and rss_end is not None:
            result['nativeRssMiB']={'start':rss_start,'end':rss_end,'growth':rss_end-rss_start}
        (args.output/'realtime.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps({k:v for k,v in result.items() if k!='records'}),flush=True)
        assert rate>=args.min_fps,('presented FPS below target',rate,args.min_fps)
        assert np.percentile(intervals,95)<=50,('unstable frame pacing',np.percentile(intervals,95))
        if rss_start is not None and rss_end is not None:
            assert rss_end-rss_start<256,('native memory grows during continuous capture',rss_start,rss_end)
        await page.locator('#return-to-start').click()
        await page.wait_for_function("document.querySelector('#eden-status').dataset.state==='ready'",timeout=120000)
        await page.screenshot(path=args.output/'ready.png')
        await expect(page.locator('#eden-status')).to_have_text('画面已就绪')
        await browser.close()


async def run(args):
    if args.windows==1:
        return await check(args)
    base=args.output
    records=[];failures=[]
    for window in range(args.windows):
        current=copy.copy(args);current.output=base/('window-%02d'%window)
        try:await check(current)
        except AssertionError as error:failures.append({'window':window,'error':str(error)})
        records.append(json.loads((current.output/'realtime.json').read_text()))
    seconds=sum(r['seconds'] for r in records)
    result={'windows':args.windows,'episodeResetBetweenWindows':True,'seconds':seconds,
        'fps':sum(r['frames'] for r in records)/seconds,'minimumWindowFps':min(r['fps'] for r in records),
        'maximumWindowP95Ms':max(r['intervalMs']['p95'] for r in records),
        'nativeRssMiB':{'start':records[0].get('nativeRssMiB',{}).get('start'),
                        'end':records[-1].get('nativeRssMiB',{}).get('end')},'failures':failures}
    (base/'soak.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result),flush=True)
    assert not failures,failures


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',default='http://127.0.0.1:8788')
    parser.add_argument('--seconds',type=int,default=10)
    parser.add_argument('--windows',type=int,default=1,help='Repeat in the same native process, resetting between windows')
    parser.add_argument('--episode',default='boulevard-01-e02')
    parser.add_argument('--look')
    parser.add_argument('--latency-ms',type=int,default=0)
    parser.add_argument('--min-fps',type=float,default=29.5)
    parser.add_argument('--output',type=Path,required=True)
    asyncio.run(run(parser.parse_args()))
