"""Network engine test on this machine only: Disc Utility <-> fake gateway.

Covers: test connection, search, patient look-up, retrieve (C-MOVE into our
listener), then send with corrections and a check of what the gateway received.
Uses pydicom's built-in sample images. No real gateway, no patient data.
"""
import os, shutil, sys, tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root)); sys.path.insert(0, str(root / "tests"))
tmp = Path(tempfile.mkdtemp(prefix="cdtool_net_"))
os.environ["CDTOOL_HOME"] = str(tmp / "home")

from cdtool import net, store
from cdtool.ingest import ingest
from fake_gateway import FakeGateway

GW_PORT, MY_PORT = 21112, 21113
gw = FakeGateway("PACS", GW_PORT, inbox=tmp / "inbox", known={"DISCUTILITY": ("127.0.0.1", MY_PORT)}).start()
conn = net.Conn("127.0.0.1", GW_PORT, "PACS", "DISCUTILITY", MY_PORT, timeout=10)
try:
    # 1 test connection - good, then wrong port
    net.echo(conn); print("echo ok")
    try:
        net.echo(net.Conn("127.0.0.1", GW_PORT + 50, timeout=3)); raise SystemExit("echo to a dead port should fail")
    except net.NetError as e:
        print("dead port ->", e)

    # 2 search
    try:
        net.find_studies(conn); raise SystemExit("an empty search should be refused")
    except net.NetError as e:
        print("empty search ->", e)
    all_ = net.find_studies(conn, study_date="19000101-")
    print("studies:", [(s["patient_name"], s["patient_id"], s["modality"], s["images"]) for s in all_])
    assert len(all_) == 2
    ct = net.find_studies(conn, name="compressedsamples ct1")
    assert len(ct) == 1 and ct[0]["modality"] == "CT", ct
    assert net.find_studies(conn, name="nobody at all") == []
    pts = net.find_patients(conn, name="compressedsamples")
    print("patients:", [(p["name"], p["id"], p["studies"]) for p in pts]); assert len(pts) == 2 and pts[0]["studies"] == 1

    # 3 retrieve both studies into a folder, then read it with the normal pipeline
    seen = []
    r = net.retrieve(conn, [s["study_uid"] for s in all_], tmp / "got", on_progress=lambda d, t: seen.append(d))
    print("retrieve:", r, "progress:", seen); assert r["received"] == 2 and not r["problems"]
    res = ingest(tmp / "got"); assert len(res.instances) == 2 and not res.skipped, res.skipped

    # 3b unknown workstation name is explained
    try:
        net.retrieve(net.Conn("127.0.0.1", GW_PORT, "PACS", "STRANGER", MY_PORT + 1, timeout=10), [all_[0]["study_uid"]], tmp / "x")
        raise SystemExit("unknown workstation should fail")
    except net.NetError as e:
        print("unknown workstation ->", e)

    # 4 send with corrections; the files on 'the disc' must not change
    before = {i.path: i.path.read_bytes() for i in res.instances}
    files = [(i.path, {"PatientID": "PAT000123", "PatientName": "TEST^PATIENT ONE",
                       "PatientBirthDate": net.to_da("04/07/1961"),
                       "AccessionNumber": "ACC0046100" if i.modality == "CT" else ""}) for i in res.instances]
    s = net.send(conn, files, on_progress=lambda d, t: None)
    print("send:", s); assert s["sent"] == 2 and not s["failed"] and s["changed"] == 2
    assert all(p.read_bytes() == b for p, b in before.items()), "disc files were modified"
    assert len(gw.received) == 2
    for ds in gw.received:
        assert ds.PatientID == "PAT000123" and str(ds.PatientName) == "TEST^PATIENT ONE" and ds.PatientBirthDate == "19610704"
        old = ds.OriginalAttributesSequence[0]
        assert old.ModifiedAttributesSequence[0].PatientID == {"CT": "1CT1", "MR": "4MR1"}[ds.Modality], "original value not kept"
        assert old.ModifyingSystem == net.PRODUCT and "PatientID" in old.ModifiedAttributesSequence[0]
        if ds.Modality == "CT":
            assert ds.AccessionNumber == "ACC0046100"
        print(" received", ds.Modality, "as", ds.PatientID, "| disc said", old.ModifiedAttributesSequence[0].PatientID,
              "| pixels kept:", "PixelData" in ds)
    # sending again with nothing to change adds no modification record
    gw.received.clear()
    s = net.send(conn, [(p, {}) for p in before])
    assert s["sent"] == 2 and s["changed"] == 0 and "OriginalAttributesSequence" not in gw.received[0]

    # 5 settings and log
    try:
        store.save_settings({"gateway_host": "", "local_ae": "THIS NAME IS FAR TOO LONG"}); raise SystemExit("bad settings saved")
    except ValueError as e:
        print("bad settings ->", e)
    store.save_settings({"gateway_host": "10.20.30.40", "gateway_port": "104", "local_ae": "FRONTDESK01"})
    assert store.load_settings()["gateway_port"] == 104 and store.load_settings()["direct_retrieval"] is False
    store.add_log("Import", "TEST PATIENT ONE", "2 images sent as ID PAT000123 (disc ID 1CT1)", "Sent")
    store.add_log("Burn", "TEST PATIENT TWO", "CT, CD", "Verified")
    log = store.read_log(); assert [r["action"] for r in log] == ["Burn", "Import"] and log[0]["user"]
    print("settings + log ok:", sorted(p.name for p in (tmp / "home").iterdir()))
    print("NET LOOPBACK OK")
finally:
    gw.stop(); shutil.rmtree(tmp, ignore_errors=True)
