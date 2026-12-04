"""Burn step screen behaviour with a pretend engine (no drive is touched):
- 'Save as disc image' cannot be pressed while a burn runs;
- after a cancelled burn its message stays while the spent disc is in, and goes once a new blank disc is ready;
- the time estimate allows for drives running below their stated speed.
Needs playwright (development only)."""
import asyncio, sys
from pathlib import Path
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cdtool.brand import render_ui
UI = render_ui()
BLANK = {"ready": True, "blank": True, "free_bytes": 736960512, "write_bytes_per_sec": 3686400}
STUB = """(() => {
  window.__drive = %s; window.__burnRunning = false;
  const d = () => ({ok:true, drives:[{index:0, name:"TEST BURNER", letters:["T:\\\\"], status: window.__drive}]});
  bridge = {version: async () => ({ok:true, version:"test"}), drives: async () => d(), burn_cancel: async () => ({ok:true}),
    burn: async () => { window.__burnRunning = true; await new Promise(r => setTimeout(r, 6000)); window.__burnRunning = false;
      window.__drive = {ready:false, reason:'the disc in the drive could not be read'};   // the spent disc is still in
      return {ok:false, stopped:"cancelled", drive_released:false, error:"The burn was cancelled. That disc cannot be used again, and the drive is still busy."}; },
    burn_progress: async () => window.__progress || {ok:true},
    log_add: async () => ({ok:true}), diag_ui: async () => ({ok:true}), diag_js: async () => ({ok:true}), settings_get: async () => ({ok:true, settings:{}})};
  S.summary = {source:"test.zip", images:2, bytes:145e6, media:"CD", studies:[{patient_name:"TEST", description:"Study"}]};
  S.built = {images:2, bytes:145029120, files:425, viewer:true, left_out:[]};
  pageNow("burn"); go(3); checkDrive();
})()"""


async def main():
    async with async_playwright() as p:
        try: b = await p.chromium.launch(channel="msedge") if sys.platform == "win32" else await p.chromium.launch()
        except Exception: b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1280, "height": 900})
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(UI.as_uri()); await pg.wait_for_timeout(1500)
        import json
        await pg.evaluate(STUB % json.dumps(BLANK))
        await pg.wait_for_function("!document.getElementById('burn').disabled", timeout=10000)
        await pg.click("#burn"); await pg.click("#sureYes")
        await pg.wait_for_function("window.__burnRunning", timeout=5000)
        assert await pg.is_disabled("#saveIso"), "Save as disc image must not be pressable during a burn"
        eta = await pg.inner_text("#burnPct"); print("estimate shown:", eta)
        assert "2:" in eta, f"145 MB on a 24x drive should be estimated at about two minutes, not {eta}"
        await pg.evaluate("window.__progress = {ok:true, step:'writing', done:4500, total:10000}")
        await pg.wait_for_function("document.getElementById('burnPct').textContent.startsWith('Writing')", timeout=3000)
        real = await pg.inner_text("#burnPct"); print("drive's own report shown:", real); assert real == "Writing - 45%", real
        await pg.evaluate("window.__progress = {ok:true, step:'closing', done:10000, total:10000}")
        await pg.wait_for_function("document.getElementById('burnPct').textContent === 'Closing the disc'", timeout=3000)
        await pg.wait_for_selector("#burnFailMsg", timeout=10000)
        assert await pg.is_enabled("#saveIso"), "Save as disc image must come back after the burn stops"
        await pg.evaluate("checkDrive()"); await pg.wait_for_timeout(800)
        assert await pg.locator("#burnFailMsg").count() == 1, "the cancel message must stay while the spent disc is in"
        await pg.evaluate("window.__drive = %s" % json.dumps(BLANK)); await pg.evaluate("checkDrive(true)")
        await pg.wait_for_function("!document.getElementById('burnFailMsg')", timeout=8000)
        assert not errs, errs
        print("BURN SCREEN OK")
        await b.close()

asyncio.run(main())
