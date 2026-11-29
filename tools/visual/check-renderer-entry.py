"""Check the real UE launch route, renderer switching and the bundled offline UI."""
import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import urlencode

from playwright.async_api import async_playwright, expect


async def check(args):
    args.output.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(args=[
            "--no-sandbox", "--disable-dev-shm-usage", "--use-gl=angle",
            "--use-angle=vulkan", "--disable-vulkan-surface",
        ])
        page = await browser.new_page(viewport={"width": 1500, "height": 940})
        errors = []
        frame_requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: frame_requests.append(req.post_data_json)
                if req.method=="POST" and req.url.endswith('/eden/photo/frame') else None)
        await page.add_init_script("""
          window.photoEvents=[];
          addEventListener('citynav-eden',e=>{
            if(e.detail.type==='photo-present') photoEvents.push(e.detail);
          });
        """)
        held = asyncio.Event()
        requested = asyncio.Event()

        async def delayed_first(route):
            if not requested.is_set():
                requested.set()
            await held.wait()
            await route.continue_()

        await page.route('**/eden/photo/frame', delayed_first)
        query = {'edenDiagnostics': '1'}
        if args.episode:
            query['episode'] = args.episode
        await page.goto(args.url + '/?' + urlencode(query))
        await asyncio.wait_for(requested.wait(), timeout=30)
        if args.method=='city-native':await expect(page.locator('#viewport')).to_have_attribute('data-native-pending','')
        await expect(page.locator('[data-eden=photo]')).to_have_attribute('aria-pressed','true')
        await expect(page.locator('#photo-playback')).to_have_count(0)
        try:
            await page.locator('#run').click()
            await page.wait_for_function('CityNav.snapshot().time>=.3',timeout=5000)
            assert await page.evaluate('photoEvents.length') == 0
        finally:
            held.set()
        await page.wait_for_function("photoEvents.at(-1)?.realtime",timeout=930_000)
        await page.locator('#run').click()
        await page.unroute('**/eden/photo/frame', delayed_first)
        await page.wait_for_function("document.querySelector('#eden-status').dataset.state==='ready'",
                                     timeout=120_000)
        await page.goto(args.url + '/?' + urlencode({**query, 'capture': 'step'}))
        await page.wait_for_function("method=>photoEvents.at(-1)?.method===method&&photoEvents.at(-1).realtime",
                                     arg=args.method, timeout=930_000)
        await expect(page.locator("#photo-method")).to_have_value(args.method)
        await expect(page.locator("[data-eden=photo]")).to_have_attribute("aria-pressed", "true")
        await expect(page.locator("#photo-playback")).to_have_count(0)
        await expect(page.locator("#render-backend")).to_contain_text(args.backend)
        await expect(page.locator("#reference-style")).to_have_value("domain")
        await expect(page.locator("#domain-label")).to_contain_text(args.label)
        await page.screenshot(path=args.output / "native-day.png")
        initial = await page.evaluate("({url:location.href,backend:document.querySelector('#render-backend').textContent,frame:photoEvents.at(-1)})")
        await page.locator("[data-eden=original]").click()
        await expect(page.locator("#render-backend")).to_have_text("WebGL 原画")
        await expect(page.locator("#eden-output")).to_be_hidden()
        await page.screenshot(path=args.output / "geometry-preview.png")
        await page.locator("[data-eden=photo]").click()
        await expect(page.locator("#render-backend")).to_contain_text(args.backend, timeout=120_000)
        previous = await page.evaluate("photoEvents.at(-1).frameId")
        await page.locator("#reference-controls summary").click()
        await page.locator("#reference-style").select_option("overcast")
        await page.locator("#reference-start").click()
        await page.wait_for_function("id=>photoEvents.at(-1)?.frameId!==id", arg=previous, timeout=120_000)
        await expect(page.locator("#photo-method")).to_have_value(args.method)
        await expect(page.locator("#render-backend")).to_contain_text(args.backend)
        await page.screenshot(path=args.output / "ue-overcast.png")
        assert frame_requests and all(state['imageFormat']=='jpeg' for state in frame_requests)

        async def unavailable_frame(route):
            await route.fulfill(status=503)

        await page.route('**/eden/photo/frame', unavailable_frame)
        await page.locator('#run').click()
        await expect(page.locator('#eden-status')).to_contain_text('渲染失败')
        before_error=await page.evaluate('CityNav.snapshot().time')
        await page.wait_for_function('t=>CityNav.snapshot().time>=t+.2',arg=before_error,timeout=5000)
        await page.locator('#run').click()
        await page.unroute('**/eden/photo/frame', unavailable_frame)
        await page.goto(args.url + '/?' + urlencode({**query, 'renderer': 'original'}))
        await page.wait_for_function("!!window.CityNav")
        await expect(page.locator("#render-backend")).to_have_text("WebGL 原画")
        await expect(page.locator("[data-eden=original]")).to_have_attribute("aria-pressed", "true")
        root = Path(__file__).resolve().parents[2]
        await page.goto((root / "index.html").as_uri())
        await page.wait_for_function("!!window.CityNav")
        await expect(page.locator("#render-backend")).to_have_text("WebGL 原画")
        await expect(page.locator("#eden-controls")).to_be_hidden()
        assert not errors, errors
        result = {"initial": initial, "ueAutoStart": True, "jpegOnly":True,
                  "simulationAdvancesBeforeFirstFrame":True, "simulationAdvancesAfterCameraError":True,
                  "oldCaptureLinkUsesRealtime":True, "manualSwitch": True,
                  "styleSwitch": True, "originalOverride": True, "offlineBundle": True, "pageErrors": errors}
        (args.output / "entry.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(result, ensure_ascii=False), flush=True)
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8788")
    parser.add_argument("--episode", help="Override the service's default episode")
    parser.add_argument("--method", default="city-native")
    parser.add_argument("--backend", default="原生城市")
    parser.add_argument("--label", default="原生城市街区")
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(check(parser.parse_args()))
