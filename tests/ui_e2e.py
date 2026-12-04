"""End-to-end test of the real screens against the real engine, with no desktop window.

The page (cdtool/ui/index.html) is opened in headless Chrome. window.pywebview.api
is provided by the real Api class from cdtool.app, which talks DICOM to
tests/fake_gateway.py on this machine. Only the file chooser is stubbed.

Needs: pip install playwright (plus a Chrome/Chromium). Development only.
"""
import asyncio, json, os, shutil, sys, tempfile, types
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root)); sys.path.insert(0, str(root / "tests"))
tmp = Path(tempfile.mkdtemp(prefix="cdtool_e2e_"))
os.environ["CDTOOL_HOME"] = str(tmp / "home")
sys.modules.setdefault("webview", types.ModuleType("webview"))       # the window library is not needed here

from playwright.async_api import async_playwright
from pydicom.data import get_testdata_file
sys.path.insert(0, str(root / "tools"))
import support_exports
support_exports.make_key("e2e test password", tmp / "keys" / "e2e.key", tmp / "keys" / "e2e.pub")   # a throwaway key for this run
from cdtool import app, store, support_code
from cdtool.brand import B, render_ui
os.environ.setdefault("CDTOOL_SUPPORT_CODE_KEY", "00112233445566778899aabbccddeeff")   # a test key when the build key is absent
GW_AE = B["gateway_ae"]
from fake_gateway import FakeGateway

GW_PORT, MY_PORT = 22112, 22113
SHOTS = Path(os.environ.get("E2E_SHOTS", tmp / "shots")); SHOTS.mkdir(parents=True, exist_ok=True)
disc = tmp / "patient_disc"; disc.mkdir()
for n in ("CT_small.dcm", "MR_small.dcm"):
    shutil.copy(get_testdata_file(n), disc / n)


class FakeWindow:
    def __init__(self, page, loop): self.page, self.loop = page, loop
    def evaluate_js(self, js): asyncio.run_coroutine_threadsafe(self.page.evaluate(js), self.loop)
    destroyed = 0
    def destroy(self): FakeWindow.destroyed += 1


async def main():
    gw = FakeGateway(GW_AE, GW_PORT, inbox=tmp / "inbox", known={"FRONTDESK01": ("127.0.0.1", MY_PORT)}).start()
    api = app.Api()
    api._dialog = lambda kind, **kw: str(tmp / "saved disc.iso") if kind == "SAVE" else [str(disc)]   # the only stub: what the user chose
    loop = asyncio.get_running_loop()
    async with async_playwright() as p:
        try: b = await p.chromium.launch(channel="msedge") if sys.platform == "win32" else await p.chromium.launch()
        except Exception: b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        pg = await b.new_page(viewport={"width": 1280, "height": 900})
        api._window = FakeWindow(pg, loop)
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error" and "ERR_FILE_NOT_FOUND" not in m.text else None)
        public = [n for n in dir(api) if not n.startswith("_")]
        assert all(callable(getattr(api, n)) for n in public), "Api has a public non-method attribute: the window library would crawl it"
        names = public
        for n in names:
            async def bridge(*a, _n=n): return await loop.run_in_executor(None, lambda: getattr(api, _n)(*a))
            await pg.expose_function("py_" + n, bridge)
        await pg.add_init_script("window.pywebview = {api: Object.fromEntries(%s.map(n => [n, (...a) => window['py_' + n](...a)]))};" % json.dumps(names))
        await pg.goto(render_ui(tmp / "ui").as_uri()); await pg.wait_for_timeout(600)
        text = lambda sel: pg.inner_text(sel)
        shot = lambda name: pg.screenshot(path=str(SHOTS / name))

        assert "real" in (await pg.get_attribute("body", "class") or ""), "page did not attach to the engine"
        print("banner:", await text("#demobar"))

        # --- the window's opening size (1200 x 900, less its frame): no page needs a scroll bar
        await pg.set_viewport_size({"width": 1184, "height": 861})
        for name in ("home", "burn", "import", "log", "settings"):
            await pg.click(f"a[data-page={name}]"); await pg.wait_for_timeout(150)
            over = await pg.evaluate(f"(() => {{ const b = document.querySelector('#p-{name} .body'); return b ? b.scrollHeight - b.clientHeight : 0; }})()")
            assert over <= 1, f"page {name} overflows by {over}px at the opening size"
        print("opening size: no page scrolls")
        await pg.set_viewport_size({"width": 1280, "height": 900})

        # --- settings: bad save is refused, test connection fails then passes, save sticks
        await pg.click("a[data-page=settings]")
        assert await pg.input_value("#sGwAe") == GW_AE and await pg.input_value("#sHost") == ""
        await pg.click("#saveSettings"); await pg.wait_for_timeout(300); print("save with no address ->", await text("#saveState"))
        await pg.fill("#sHost", "127.0.0.1"); await pg.fill("#sPort", str(GW_PORT + 40)); await pg.fill("#sLocalAe", "FRONTDESK01"); await pg.fill("#sLocalPort", str(MY_PORT))
        # unsaved changes: the bar says so, and leaving the page asks first
        assert "not saved" in await text("#saveHint") and "dirty" in (await pg.get_attribute("#saveBar", "class"))
        await shot("0_settings_unsaved.png")
        await pg.click("a[data-page=burn]"); await pg.wait_for_selector("#leave.on"); await pg.click("#leaveStay")
        assert await pg.is_visible("#p-settings") and not await pg.is_visible("#leave"); print("leave with unsaved changes -> asked, stayed")
        # closing the whole program with unsaved changes asks too: stay keeps it open, 'close without saving' closes it
        assert api._on_closing() is False, "closing with unsaved settings must be held back"
        await pg.wait_for_selector("#leave.on"); assert await text("#leaveSave") == "Save and close" and await text("#leaveDrop") == "Close without saving"
        await pg.click("#leaveStay"); await pg.wait_for_timeout(150)
        assert FakeWindow.destroyed == 0 and await pg.text_content("#leaveSave") == "Save and continue" and "dirty" in (await pg.get_attribute("#saveBar", "class"))
        assert api._on_closing() is False; await pg.wait_for_selector("#leave.on"); await pg.click("#leaveDrop"); await pg.wait_for_timeout(400)
        assert FakeWindow.destroyed == 1 and api._on_closing() is True; print("close with unsaved changes -> asked; stay kept it open, close without saving closed it")
        api._close_ok = False; api._close_tries = 0
        await pg.click("#testConn"); await pg.wait_for_selector("#connState .dot.bad", timeout=40000); print("test, wrong port ->", await text("#connState"))
        await pg.fill("#sPort", str(GW_PORT)); await pg.click("#testConn"); await pg.wait_for_selector("#connState .dot.ok", timeout=20000); print("test ->", await text("#connState")); assert "NOT SAVED" in await text("#connState")
        await pg.click("#saveSettings"); await pg.wait_for_selector("#saveState .dot.ok"); assert store.load_settings()["gateway_port"] == GW_PORT; assert "dirty" not in (await pg.get_attribute("#saveBar", "class"))
        await shot("1_settings_saved.png")

        # --- direct retrieval hidden; wrong code; right code
        await pg.click("a[data-page=burn]"); assert not await pg.is_visible("#searchCard")
        await pg.click("a[data-page=settings]"); await pg.fill("#advCode", "wrong"); await pg.click("#advBtn"); await pg.wait_for_timeout(300)
        print("wrong code ->", await text("#advMsg")); assert store.load_settings()["direct_retrieval"] is False
        await pg.fill("#advCode", f"{support_code.prefix()}-4821".lower()); await pg.click("#advBtn"); await pg.wait_for_timeout(300)
        assert store.load_settings()["direct_retrieval"] is False, "the old fixed code must no longer work"
        await pg.fill("#advCode", support_code.make("TESTSITE").lower()); await pg.click("#advBtn"); await pg.wait_for_timeout(300)
        assert store.load_settings()["direct_retrieval"] is True and store.load_settings()["direct_retrieval_site"] == "TESTSITE"
        print("right code ->", await text("#advState")); assert "TESTSITE" in await text("#advState")
        await pg.click("a[data-page=burn]"); assert await pg.is_visible("#searchCard")

        # --- burn from direct retrieval: empty search refused, real search, retrieve, review, prepare
        await pg.click("#openSearch"); await pg.click("#doSearch"); await pg.wait_for_selector("#searchError .banner"); print("empty search ->", (await text("#searchError")).replace("\n", " "))
        await pg.fill("#qName", "compressedsamples"); await pg.click("#doSearch"); await pg.wait_for_selector("#resultRows tr.pick")
        print("results:", [(await r.inner_text()).replace("\n", " | ").replace("\t", " ") for r in await pg.query_selector_all("#resultRows tr.pick")])
        assert await pg.locator("#resultRows [data-view]").count() == 0, "search results must not offer View before Retrieve"
        await shot("2_search_results.png")
        await pg.click("#resAll"); await pg.click("#retrieve"); await pg.wait_for_selector("#v2.on", timeout=30000)
        print("review:", await text("#tPatients"), "patients,", await text("#tStudies"), "studies,", await text("#tImages"), "images,", await text("#tSize"), "| banners:", (await text("#reviewBanners")).replace("\n", " ")[:120])
        assert await text("#tImages") == "2"
        await shot("3_review_after_retrieve.png")

        # --- real viewer: the picture comes from the engine, not from the drawn demo
        await pg.click("#studyRows [data-view]"); await pg.wait_for_selector("#viewer.on")
        lit = "() => { const c = document.getElementById('vCanvas'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 0; i < d.length; i += 4000) if (d[i] > 40) n++; return c.width === 768 && n > 20; }"
        await pg.wait_for_function(lit, timeout=20000)
        note = await text("#vNote"); print("viewer:", note, "|", (await text("#vCount")), "| corner:", repr(await text("#vBR")))
        assert "not for diagnosis" in note.lower() and (await text("#vBR")) == ""
        # a study that is not on this computer: the message only, never the previous picture behind it
        await pg.evaluate("openViewer({study_uid: '1.2.3.not.here', patient_name: 'Nobody'})"); await pg.wait_for_selector("#vText.on")
        assert not await pg.evaluate(lit), "the previous picture was left on screen behind the message"
        print("not on this computer ->", await text("#vText"))
        await pg.click("#vClose"); await pg.click("#studyRows [data-view]"); await pg.wait_for_function(lit, timeout=20000)
        await shot("3a_viewer_real.png")
        await pg.click("#vMode"); await pg.wait_for_selector("#vGrid.on .thumb"); await pg.wait_for_timeout(800); await shot("3a_viewer_grid.png")
        await pg.click("#vClose"); assert not await pg.is_visible("#viewer")
        await pg.click("#prepare"); await pg.wait_for_selector("#v3.on", timeout=20000)
        print("disc contents:", (await text("#v3 .kv")).replace("\n", " | "), "|| burner:", await text("#dState"), "/", await text("#burnNote"))
        assert api._stage and (api._stage / "DICOMDIR").is_file(), "disc layout was not built from the retrieved images"

        # --- save the same disc as an .iso, read back and checked by the engine
        await pg.click("#saveIso"); await pg.wait_for_selector("#v4.on", timeout=30000)
        print("iso:", await text("#doneTitle"), "|", await text("#doneText"), "| eject shown:", await pg.is_visible("#ejectBtn"))
        from cdtool import iso as _iso
        assert await text("#doneTitle") == "Disc image saved" and (tmp / "saved disc.iso").is_file() and _iso.verify_iso(tmp / "saved disc.iso", api._manifest) == []
        await shot("3b_disc_image_saved.png")
        # --- burn asks first: "No" leaves everything as it was and nothing is started
        api.drives = lambda: {"ok": True, "chosen": "", "security_note": "Windows security may stop this burn: test note.",
                              "drives": [{"index": 0, "name": "TEST BURNER", "letters": ["T:\\"], "status": {"ready": True, "blank": True, "free_bytes": 700000000, "total_bytes": 700000000}}]}
        started = []
        api.burn = lambda index=0: started.append(index) or {"ok": False, "error": "test: not burning"}
        await pg.click("#backBurn")          # a real drive check may be in flight; the stand-in is picked up by the next one
        await pg.wait_for_function("() => document.getElementById('dName').textContent.includes('TEST BURNER') && !document.getElementById('burn').disabled", timeout=15000)
        assert await pg.is_visible("#secNote") and "may stop this burn" in await text("#secText")
        await pg.click("#burn"); await pg.wait_for_selector("#sure.on")
        print("are you sure ->", (await text("#sureText")).replace("\n", " ")[:150])
        await pg.click("#sureNo"); await pg.wait_for_timeout(300)
        assert not started and not await pg.is_visible("#sure") and await pg.is_enabled("#burn")
        await pg.click("#secHelp"); assert "Controlled folder access" in await text("#secSteps")
        note = {"n": "Windows security may stop this burn: test note."}
        _d = api.drives; api.drives = lambda: dict(_d(), security_note=note["n"])
        api.security_allowed = lambda: note.update(n="") or {"ok": True}
        await pg.click("#secDone"); await pg.wait_for_timeout(700)
        assert not await pg.is_visible("#secNote") and await pg.is_enabled("#burn"); print("I have allowed it -> warning hidden")
        await pg.click("#saveIso"); await pg.wait_for_selector("#v4.on", timeout=30000)
        # --- after saving, go back: the same prepared disc can be saved again (or burned)
        await pg.click("#backBurn"); await pg.wait_for_timeout(600)
        assert await pg.is_visible("#saveIso") and await pg.is_enabled("#saveIso")
        await pg.click("#saveIso"); await pg.wait_for_selector("#doneTitle:has-text('Disc image saved')", timeout=30000)
        print("back after saving -> saved the same disc a second time")

        # --- import: read 'the disc', find the patient, correct details, send
        await pg.click("a[data-page=import]"); await pg.click("#readDisc"); await pg.wait_for_selector("#i2.on", timeout=20000)
        await pg.click("#impRows tr.pick >> nth=1"); await pg.wait_for_timeout(150)          # untick the MR: send the CT only
        await pg.fill("#mName", "nobody here"); await pg.click("#mSearch"); await pg.wait_for_selector("#matchRows td.empty"); print("no match ->", await text("#matchRows"))
        await pg.fill("#mName", "CompressedSamples MR1"); await pg.click("#mSearch"); await pg.wait_for_selector("#matchRows tr.pick")
        print("matches:", [(await r.inner_text()).replace("\n", " | ").replace("\t", " ") for r in await pg.query_selector_all("#matchRows tr.pick")])
        await pg.click("#matchRows tr.pick >> nth=0"); await pg.click("#tagEdit")
        acc_inputs = await pg.query_selector_all('#changeGrid input[data-k^="acc:"]'); assert len(acc_inputs) == 1
        await acc_inputs[0].fill("ACC0046100"); await pg.fill('#changeGrid input[data-k="dob"]', "04/07/1961")
        await pg.eval_on_selector("#p-import .body", "e=>e.scrollTop=e.scrollHeight"); await shot("4_import_editing.png")
        await pg.click("#tagEdit"); print("to send:", (await text("#changeGrid")).replace("\n", " | "))
        before = {f.name: f.read_bytes() for f in disc.iterdir()}
        await pg.click("#impSend"); await pg.wait_for_selector("#i4.on", timeout=30000)
        print("done:", await text("#impDoneText"), "| problems:", await text("#impProblems"))
        route = await text("#impRoute"); print("route:", route)
        assert route.startswith(f"Sent as workstation FRONTDESK01 to {GW_AE} at 127.0.0.1:"), route
        await shot("5_import_done.png")
        assert {f.name: f.read_bytes() for f in disc.iterdir()} == before, "the disc was modified"
        assert len(gw.received) == 1, len(gw.received)
        ds = gw.received[0]; old = ds.OriginalAttributesSequence[0].ModifiedAttributesSequence[0]
        print("gateway received:", ds.Modality, "PatientID", ds.PatientID, "| name", ds.PatientName, "| born", ds.PatientBirthDate, "| accession", ds.AccessionNumber, "|| disc said ID", old.PatientID, "name", old.PatientName)
        assert ds.Modality == "CT" and ds.PatientID == "4MR1" and str(ds.PatientName) == "CompressedSamples^MR1" and ds.PatientBirthDate == "19610704" and ds.AccessionNumber == "ACC0046100" and old.PatientID == "1CT1"

        # --- two patients ticked: a tab each, own details each, nothing goes until both are ready, each filed under its own ID
        await pg.click("#impMore"); await pg.wait_for_selector("#i2.on")
        await pg.click("#impRows tr.pick >> nth=0"); await pg.click("#impRows tr.pick >> nth=1"); await pg.wait_for_selector("#patTabs .ptab >> nth=1")
        assert await pg.locator("#patTabs .ptab").count() == 2 and await pg.is_disabled("#impSend") and "2 different patients" in await text("#impPickedText")
        await pg.click("#mSearch"); await pg.wait_for_selector("#mManual"); await pg.click("#mManual")
        await pg.fill("#changeGrid input[data-k=id]", "P-FIRST"); await pg.click("#tagEdit"); await pg.wait_for_timeout(200)
        assert await pg.is_disabled("#impSend") and "Still to do" in await text("#impNeed")
        assert "on" in (await pg.get_attribute("#patTabs .ptab >> nth=1", "class")), "after Apply the next patient's tab should open"
        first_disc = (await pg.inner_text("#patTabs .ptab >> nth=0")); second_disc = (await pg.inner_text("#patTabs .ptab >> nth=1"))
        await pg.click("#mSearch"); await pg.wait_for_selector("#mManual"); await pg.click("#mManual")
        assert await pg.input_value("#changeGrid input[data-k=id]") == "", "the second patient must not inherit the first one's ID"
        await pg.fill("#changeGrid input[data-k=id]", "P-SECOND"); await pg.eval_on_selector("#p-import .body", "e=>e.scrollTop=e.scrollHeight"); await shot("5a_two_patients.png")
        await pg.click("#tagEdit"); await pg.wait_for_timeout(200)
        assert await pg.is_enabled("#impSend") and not await pg.is_visible("#impNeed")
        await pg.click("#impSend"); await pg.wait_for_selector("#i4.on", timeout=40000)
        print("two patients ->", await text("#impDoneText"))
        assert len(gw.received) == 3, len(gw.received)
        got = {str(d.OriginalAttributesSequence[0].ModifiedAttributesSequence[0].PatientID): d.PatientID for d in gw.received[1:]}
        want = {("1CT1" if "CT1" in first_disc else "4MR1"): "P-FIRST", ("1CT1" if "CT1" in second_disc else "4MR1"): "P-SECOND"}
        print("  disc ID -> sent as:", got); assert got == want and len(got) == 2, (got, want)

        # --- gateway down mid-way: a clear message, back on the match step
        gw.stop()
        # --- done screen: send more from the same disc (sent study marked, nothing ticked), or a different disc
        print("done ->", await text("#impMoreText"))
        await pg.click("#impMore"); await pg.wait_for_selector("#i2.on")
        assert "Sent" in await text("#impRows") and await pg.locator("#impRows input:checked").count() == 0 and await pg.is_disabled("#impSend")
        assert api._result is not None, "the disc must still be in hand after a send"
        await pg.click("#impBack"); await pg.click("#readDisc"); await pg.wait_for_selector("#i2.on", timeout=20000)
        await pg.click("#impRows tr.pick >> nth=1"); await pg.wait_for_timeout(150)          # one patient for these checks
        await pg.click("#mSearch"); await pg.wait_for_selector("#matchRows td.empty", timeout=40000); print("gateway down ->", await text("#matchRows"))

        # --- nobody matches: enter the details by hand; no ID means no sending
        await pg.click("#mManual"); await pg.wait_for_selector("#changeGrid input[data-k=id]")
        assert await pg.is_disabled("#impSend")
        await pg.click("#tagEdit"); await pg.wait_for_timeout(200)
        assert await pg.is_disabled("#impSend") and await pg.is_visible("#impNeed") and "Not entered yet" in await text("#changeGrid")
        await pg.click("#tagEdit"); await pg.fill("#changeGrid input[data-k=id]", "MRN-7788"); await pg.click("#tagEdit"); await pg.wait_for_timeout(200)
        assert not await pg.is_disabled("#impSend") and not await pg.is_visible("#impNeed")
        print("manual entry -> send enabled only once an ID is typed:", (await text("#matchRows")).replace("\n", " ")[-110:])

        # --- look-up hidden (the normal state): import goes straight to typing the details
        await pg.click("a[data-page=settings]"); await pg.click("#advBtn"); await pg.wait_for_timeout(300)
        assert store.load_settings()["direct_retrieval"] is False
        await pg.click("a[data-page=import]"); await pg.click("#impBack"); await pg.click("#readDisc"); await pg.wait_for_selector("#i2.on", timeout=20000)
        assert await pg.locator("#patTabs .ptab").count() == 2, "look-up hidden, two patients: two tabs straight away"
        await pg.click("#impRows tr.pick >> nth=1"); await pg.wait_for_timeout(150)          # one patient for these checks
        await pg.wait_for_selector("#changeGrid input[data-k=id]")
        assert not await pg.is_visible("#mSearch") and not await pg.is_visible("#matchCard") and await pg.is_disabled("#impSend")
        print("look-up hidden ->", await text("#findTitle"), "| send disabled until an ID is typed")
        disc_id = (await pg.inner_text("#changeGrid > div:nth-child(6)")).strip()
        await pg.eval_on_selector("#p-import .body", "e=>e.scrollTop=e.scrollHeight"); await shot("7_copy_buttons.png")
        await pg.click("#changeGrid [data-cp=id]"); assert await pg.input_value("#changeGrid input[data-k=id]") == disc_id and disc_id
        await pg.click("#changeGrid [data-cp=name]"); assert "^" in await pg.input_value("#changeGrid input[data-k=name]")
        await pg.click("#tagEdit"); await pg.wait_for_timeout(200); assert await pg.is_enabled("#impSend")
        print("copy from the disc ->", disc_id, "| send enabled")
        # --- send with no gateway answering: the reason appears above the Send button and the details are kept
        await pg.click("#impSend"); await pg.wait_for_selector("#sendFail .banner", timeout=90000)
        fail = (await text("#sendFail")).replace("\n", " ")
        assert "Nothing was sent" in fail and await pg.is_visible("#i2") and await pg.is_enabled("#impSend") and disc_id in await text("#changeGrid")
        print("send, gateway down ->", fail[:150])
        assert api.find_patients("Anyone")["ok"] is False

        # --- support file: saved, locked, opens with the right key
        api._dialog = lambda kind, **kw: str(tmp / "support file") if kind == "SAVE" else [str(disc)]
        await pg.click("a[data-page=log]"); await pg.click("#diagExport"); await pg.wait_for_selector("#diagMsg .dot.ok", timeout=30000)
        print("support file ->", await text("#diagMsg"))
        inner = support_exports.open_file(tmp / "support file.zip", tmp / "keys" / "e2e.key", "e2e test password", tmp / "opened")
        assert "screen call send" in "".join(p.read_text(encoding="utf-8") for p in (inner / "logs").glob("*")), "the send is not in the support file"
        api._dialog = lambda kind, **kw: str(tmp / "saved disc.iso") if kind == "SAVE" else [str(disc)]

        # --- activity log, read back from disk
        await pg.click("a[data-page=log]"); await pg.wait_for_selector("#logRows tr")
        rows = [(await r.inner_text()).replace("\n", " ").replace("\t", " | ") for r in await pg.query_selector_all("#logRows tr")]
        print("log:"); [print("  ", r) for r in rows]
        assert any("Disc image" in r and "Verified" in r for r in rows) and any("Import" in r and "ACC0046100" in r for r in rows) and any('patient ID "1CT1" to "4MR1"' in r and 'date of birth' in r and 'accession of' in r for r in rows) and any("Direct retrieval turned on" in r for r in rows)
        await shot("6_log.png")
        print("PAGE ERRORS:", errs); assert not errs
        await b.close()
    api.reset()
    print("UI E2E OK")

try:
    asyncio.run(main())
finally:
    shutil.rmtree(tmp, ignore_errors=True) if not os.environ.get("E2E_SHOTS") else None
