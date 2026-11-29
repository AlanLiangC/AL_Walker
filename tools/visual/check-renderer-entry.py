"""Check the real UE launch route, renderer switching and the bundled offline UI."""
import argparse
import asyncio
import json
from pathlib import Path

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
        page.on("pageerror", lambda error: errors.append(str(error)))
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
        await page.goto(args.url + '/?episode=boulevard-01-e02&edenDiagnostics=1')
        await asyncio.wait_for(requested.wait(), timeout=30)
        await expect(page.locator('[data-eden=realtime]')).to_have_attribute('aria-pressed','true')
        await page.locator('#run').click()
        await page.wait_for_timeout(400)
        assert await page.evaluate('CityNav.snapshot().time') == 0, 'Simulation advanced before the first UE image'
        held.set()
        await page.wait_for_function('CityNav.snapshot().time>0.1',timeout=930000)
        await page.locator('#run').click()
        await page.unroute('**/eden/photo/frame', delayed_first)
        await page.goto(args.url + "/?episode=boulevard-01-e02&edenDiagnostics=1&capture=step")
        await page.wait_for_function("photoEvents.at(-1)?.method==='city-ue'", timeout=930_000)
        await expect(page.locator("#photo-method")).to_have_value("city-ue")
        await expect(page.locator("[data-eden=photo]")).to_have_attribute("aria-pressed", "true")
        await expect(page.locator("#render-backend")).to_contain_text("Unreal Engine 5")
        await expect(page.locator("#reference-style")).to_have_value("domain")
        await expect(page.locator("#domain-label")).to_contain_text("城市主干道 · 中心街坊 · 晴天户外")
        await page.screenshot(path=args.output / "ue-boulevard.png")
        initial = await page.evaluate("({url:location.href,backend:document.querySelector('#render-backend').textContent,frame:photoEvents.at(-1)})")
        await page.locator("[data-eden=original]").click()
        await expect(page.locator("#render-backend")).to_have_text("WebGL 原画")
        await expect(page.locator("#eden-output")).to_be_hidden()
        await page.screenshot(path=args.output / "webgl-boulevard.png")
        await page.locator("[data-eden=photo]").click()
        await expect(page.locator("#render-backend")).to_contain_text("Unreal Engine 5", timeout=120_000)
        previous = await page.evaluate("photoEvents.at(-1).frameId")
        await page.locator("#reference-style").select_option("overcast")
        await page.locator("#reference-start").click()
        await page.wait_for_function("id=>photoEvents.at(-1)?.frameId!==id", arg=previous, timeout=120_000)
        await expect(page.locator("#photo-method")).to_have_value("city-ue")
        await expect(page.locator("#render-backend")).to_contain_text("Unreal Engine 5")
        await page.screenshot(path=args.output / "ue-overcast.png")
        await page.goto(args.url + "/?episode=boulevard-01-e02&renderer=original")
        await page.wait_for_function("!!window.CityNav")
        await expect(page.locator("#render-backend")).to_have_text("WebGL 原画")
        await expect(page.locator("[data-eden=original]")).to_have_attribute("aria-pressed", "true")
        root = Path(__file__).resolve().parents[2]
        await page.goto((root / "index.html").as_uri())
        await page.wait_for_function("!!window.CityNav")
        await expect(page.locator("#render-backend")).to_have_text("WebGL 原画")
        await expect(page.locator("#eden-controls")).to_be_hidden()
        assert not errors, errors
        result = {"initial": initial, "ueAutoStart": True, "realtimeAutoStart":True,
                  "firstFrameGatesSimulation":True, "manualSwitch": True,
                  "styleSwitch": True, "originalOverride": True, "offlineBundle": True, "pageErrors": errors}
        (args.output / "entry.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(result, ensure_ascii=False), flush=True)
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8788")
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(check(parser.parse_args()))
