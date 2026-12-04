"""Live check against a real DICOM server: the local Orthanc test gateway (not the stand-in).

Runs the same Api the screens call: test connection, a two-patient import (each patient sent
under its own ID), then the support-code search and a retrieve of what was just sent.

Needs Orthanc running on 127.0.0.1 (DICOM 104, web 8042) with this workstation registered as
DISCUTILITY on port 1004. Development only; uses pydicom's own sample images, no patient data.
"""
import json, os, shutil, sys, tempfile, types, urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
tmp = Path(tempfile.mkdtemp(prefix="cdtool_live_"))
os.environ["CDTOOL_HOME"] = str(tmp / "home")
sys.modules.setdefault("webview", types.ModuleType("webview"))

from pydicom.data import get_testdata_file
os.environ.setdefault("CDTOOL_SUPPORT_CODE_KEY", "00112233445566778899aabbccddeeff")   # a test key when the build key is absent
from cdtool import app, store, support_code

WEB = "http://127.0.0.1:8042"


def web(path, body=None):
    req = urllib.request.Request(WEB + path, data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def ok(r, what):
    assert r.get("ok"), f"{what}: {r.get('error')}"
    return r


disc = tmp / "patient_disc"; disc.mkdir()
for n in ("CT_small.dcm", "MR_small.dcm"):
    shutil.copy(get_testdata_file(n), disc / n)

api = app.Api()
ok(api.settings_save({"gateway_host": "127.0.0.1", "gateway_port": 104, "gateway_ae": "ORTHANC",
                      "local_ae": "DISCUTILITY", "local_port": 1004}), "save settings")
ok(api.test_connection(), "test connection"); print("connection test: answered")

# --- import: two patients on one disc, each sent under its own ID
studies = ok(api.inspect(str(disc)), "read disc")["summary"]["studies"]
assert len({s["patient_id"] for s in studies}) == 2, studies
sent_as = {}
for n, s in enumerate(sorted(studies, key=lambda s: s["modality"])):
    new_id = f"LIVE-{s['modality']}-{n + 1}"
    r = ok(api.send({"studies": [s["study_uid"]], "patient_id": new_id, "patient_name": s["patient_name"].replace(" ", "^"),
                     "birth_date": "", "accessions": {s["study_uid"]: f"LIVEACC{n + 1}"}}), "send")
    assert r["sent"] == s["images"] and not r["failed"], r
    sent_as[new_id] = s
    print(f"sent {s['modality']} disc ID {s['patient_id']} as {new_id}:", r["route"])
for new_id, s in sent_as.items():
    found = web("/tools/find", {"Level": "Study", "Query": {"PatientID": new_id}, "Expand": True})
    assert len(found) == 1, (new_id, len(found))
    tags = found[0]["MainDicomTags"]; inst = web(f"/studies/{found[0]['ID']}/instances")[0]["ID"]
    meta = web(f"/instances/{inst}/metadata?expand")
    assert tags["StudyInstanceUID"] == s["study_uid"] and meta["RemoteAET"] == "DISCUTILITY", (tags, meta)
    print(f"  Orthanc holds {new_id}: accession {tags.get('AccessionNumber')}, received from {meta['RemoteAET']} calling {meta.get('CalledAET')}")

# --- hidden search and retrieve: refused without the code, works with it
assert not api.search({"patient_id": "LIVE-CT-1"})["ok"], "search must be off until the support code is entered"
assert not api.set_direct_retrieval(True, "WRONG")["ok"]
ok(api.set_direct_retrieval(True, support_code.make("TESTSITE")), "support code")
hits = ok(api.search({"patient_id": "LIVE-CT-1"}), "search")["studies"]
assert len(hits) == 1 and hits[0]["study_uid"] == sent_as["LIVE-CT-1"]["study_uid"], hits
print("search by ID:", hits[0]["patient_name"], "|", hits[0]["patient_id"], "|", hits[0]["modality"], "|", hits[0]["images"], "image(s)")
got = ok(api.retrieve([hits[0]["study_uid"]], expected=hits[0]["images"]), "retrieve")
back = got["summary"]["studies"]
assert len(back) == 1 and back[0]["patient_id"] == "LIVE-CT-1" and back[0]["images"] == sent_as["LIVE-CT-1"]["images"], back
print("retrieved:", back[0]["images"], "image(s) for", back[0]["patient_id"], "| warnings:", got["warnings"])
api.reset()
# the diagnostic log of this run: IDs kept for tracing, names and dates of birth never written
logs = "".join(f.read_text(encoding="utf-8") for f in (tmp / "home" / "logs").glob("*"))
assert "LIVE-CT-1" in logs and "LIVEACC1" in logs, "the patient ID and accession must be in the log for tracing"
leaked = [w for w in ("CompressedSamples", "CT1^", "MR1^") if w in logs]
assert not leaked, f"personal details in the diagnostic log: {leaked}"
print("diagnostic log: IDs kept, names hidden -", logs.count("<hidden>"), "values blanked")
shutil.rmtree(tmp, ignore_errors=True)
print("ORTHANC LIVE OK")
