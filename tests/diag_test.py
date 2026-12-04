"""Diagnostic log and the locked support file: logged, kept 24 hours, opened only with the right key and password."""
import io, json, os, shutil, sys, tempfile, time, types, zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root)); sys.path.insert(0, str(root / "tools"))
tmp = Path(tempfile.mkdtemp(prefix="cdtool_diag_"))
os.environ["CDTOOL_HOME"] = str(tmp / "home")
sys.modules.setdefault("webview", types.ModuleType("webview"))

import support_exports as se
kid = se.make_key("correct horse battery", tmp / "keys" / "k.key", tmp / "keys" / "k.pub")    # sets CDTOOL_SUPPORT_KEY

from cdtool import app, diag, store
old = diag.folder() / "program.log.2000-01-01_00"; old.write_text("old"); os.utime(old, (time.time() - 30 * 3600,) * 2)
api = app.Api()                                     # starts the log; the 30-hour-old file must go
assert not old.exists(), "a log file older than 24 hours was kept"

from pydicom.data import get_testdata_file
disc = tmp / "disc"; disc.mkdir(); shutil.copy(get_testdata_file("CT_small.dcm"), disc / "CT_small.dcm")
r = api.inspect(str(disc)); assert r["ok"]
api.settings_save({"gateway_host": "127.0.0.1", "gateway_port": 9, "gateway_ae": "NOBODY", "local_ae": "DISCUTILITY", "local_port": 1004})
assert not api.test_connection()["ok"]              # a failure must be in the log with its reason
api.diag_ui("page import"); api.diag_js("TypeError: x is undefined", "index.html:12")
api.log_add("Import", "TEST ROW NAME", "an activity row", "Sent")

out = tmp / "Support export.zip"
api._dialog = lambda kind, **kw: str(out)
e = api.support_export(); assert e["ok"] and Path(e["path"]) == out, e
with zipfile.ZipFile(out) as z:
    assert sorted(z.namelist()) == ["README.txt", "support_data.enc", "support_data.json"]
    sealed = z.read("support_data.enc")
assert b"CT_small" not in sealed and b"1CT1" not in sealed, "the support file must not be readable without the key"

key = (tmp / "keys" / "k.key").read_bytes()
for wrong in ("wrong password",):
    try: diag.open_export(out, key, wrong); raise SystemExit("opened with a wrong password")
    except ValueError as exc: print("wrong password ->", exc)
se.make_key("another password!", tmp / "keys2" / "o.key", tmp / "keys2" / "o.pub")
try: diag.open_export(out, (tmp / "keys2" / "o.key").read_bytes(), "another password!"); raise SystemExit("opened with another key")
except ValueError as exc: print("other key ->", exc)

opened = se.open_file(out, tmp / "keys" / "k.key", "correct horse battery", tmp / "opened")
logs = "".join(p.read_text(encoding="utf-8") for p in (opened / "logs").glob("*"))
about = json.loads((opened / "about.json").read_text(encoding="utf-8"))
need = ["started", "screen call inspect", "1CT1", "screen call test_connection", "No answer from the gateway",
        "screen: page import", "screen error: TypeError", "NOBODY"]
missing = [n for n in need if n not in logs]
assert not missing, missing
# personal details: the patient ID stays for tracing; the name and date of birth never reach the log
leaked = [w for w in ("CompressedSamples", "CT1^", "TEST ROW NAME", "19970430", "30/04/1997") if w in logs]
assert not leaked, f"personal details in the diagnostic log: {leaked}"
from cdtool.diag import scrub
dump = "(0010,0010) PN [Smith^John]   # 1 PatientName\n(0010,0030) DA [19610704]  # 1 PatientBirthDate\n(0010,0020) LO [MRN123]  # 1 PatientID"
assert scrub(dump).count("<hidden>") == 2 and "MRN123" in scrub(dump) and "Smith" not in scrub(dump), scrub(dump)
assert "Smith" not in scrub('{"patient_name": "Smith^John", "patient_id": "MRN123"}') and "MRN123" in scrub('{"patient_name": "Smith^John", "patient_id": "MRN123"}')
assert (opened / "settings.json").is_file() and (opened / "activity.jsonl").is_file() and about["version"]
assert "pixel" not in logs.lower() and len(logs) < 2_000_000
print(f"opened: {sorted(p.name for p in opened.rglob('*') if p.is_file())} | log {len(logs):,} chars | key {kid}")
api.reset()
print("DIAG OK")
