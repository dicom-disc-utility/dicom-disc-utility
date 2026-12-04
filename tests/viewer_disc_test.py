"""Disc with the viewer on it: built, written as a disc image and read back.

Usage:  python tests/viewer_disc_test.py <viewer folder> [where to keep the .iso]
Needs the viewer pack (a folder holding Weasis.exe); it is not part of this repository.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
tmp = Path(tempfile.mkdtemp(prefix="cdtool_vd_"))
os.environ["CDTOOL_HOME"] = str(tmp / "home")
os.environ["CDTOOL_VIEWER"] = sys.argv[1]

from cdtool import store  # noqa: E402
from cdtool.app import Api  # noqa: E402

try:
    assert store.viewer_dir(), "no Weasis.exe in " + sys.argv[1]
    api = Api()
    r = api.inspect(str(root / "test data" / "sample_exam.zip"))
    assert r["ok"], r
    s = r["summary"]
    assert s["viewer_bytes"] > 50_000_000 and s["disc_bytes"] == s["bytes"] + s["viewer_bytes"], s
    print(f"review: images {s['bytes']:,} bytes + viewer {s['viewer_bytes']:,} bytes -> {s['media']}")
    b = api.build()
    assert b["ok"] and b["viewer"] and not b["left_out"], b
    m = api._manifest
    names = set(m["files"])
    assert "DICOMDIR" in names and "View images.bat" in names and "VIEWER/Weasis.exe" in names and "README.TXT" in names
    assert "START - View images.exe" in names and "autorun.inf" in names and "VIEWER/view.ico" in names
    assert "Weasis" in (api._stage / "README.TXT").read_text()
    print(f"disc image: {b['bytes']:,} bytes, {b['files']} files, read back and matched")
    if len(sys.argv) > 2:
        shutil.copyfile(api._iso, sys.argv[2]); print("kept:", sys.argv[2])
    # switched off -> plain disc again
    api.set_viewer_on_disc(False)
    r2 = api.inspect(str(root / "test data" / "sample_exam.zip"))
    assert r2["summary"]["viewer_bytes"] == 0
    b2 = api.build()
    assert b2["ok"] and not b2["viewer"] and "VIEWER/Weasis.exe" not in api._manifest["files"]
    print(f"switched off: {b2['bytes']:,} bytes, {b2['files']} files")
    api.reset()
    print("VIEWER DISC OK")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
