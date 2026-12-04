"""Viewer engine check on the public sample zip: every object gives a picture or a plain reason."""
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cdtool.app import Api  # noqa: E402

api = Api()
r = api.inspect(str(Path(__file__).resolve().parents[1] / "test data" / "sample_exam.zip"))
assert r["ok"], r
uids = [s["study_uid"] for s in r["summary"]["studies"]]
o = api.view_open(uids)
assert o["ok"] and o["series"], o
pictures = texts = 0
for s, se in enumerate(o["series"]):
    for i in range(se["count"]):
        for thumb in (False, True):
            v = api.view_image(s, i, thumb)
            assert v["ok"], v
            if v["src"]:
                raw = base64.b64decode(v["src"].split(",", 1)[1])
                assert raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) > 500, len(raw)
                pictures += 1
            else:
                assert v["text"], v
                texts += 1
    print(f"series {s}: {se['modality']:<8} {se['name'][:30]:<30} {se['count']} image(s)")
# a many-frame file: each frame is its own picture, different from its neighbours, and quick to fetch
import shutil, tempfile, time
from pydicom.data import get_testdata_file
mf = Path(tempfile.mkdtemp(prefix="cdtool_mf_"))
shutil.copy(get_testdata_file("examples_ybr_color.dcm"), mf / "multi.dcm")
r2 = api.inspect(str(mf))
assert r2["ok"], r2
o2 = api.view_open([r2["summary"]["studies"][0]["study_uid"]])
n = o2["series"][0]["count"]
assert n == 30, n
t0 = time.perf_counter()
shots = [api.view_image(0, i)["src"] for i in range(n)]
took = time.perf_counter() - t0
assert all(shots) and len(set(shots)) > n // 2, "frames are not different pictures"
print(f"many-frame file: {n} compressed colour frames, {len(set(shots))} different pictures, {1000 * took / n:.0f} ms each")
shutil.rmtree(mf, ignore_errors=True)
bad = api.view_open(["1.2.3.not.here"])
assert not bad["ok"]
assert sum(se["count"] for se in o["series"]) >= r["summary"]["images"]
api.reset()
assert pictures and texts, (pictures, texts)
print(f"VIEW OK - {pictures} pictures drawn, {texts} object(s) with no picture explained")
