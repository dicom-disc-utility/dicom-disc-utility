"""Disc image test: sample images -> disc layout -> .iso -> read back and compare -> tamper."""
import shutil, sys, tempfile, zipfile
from pathlib import Path
from pydicom.data import get_testdata_file
root = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(root))
from cdtool import disc, iso
from cdtool.brand import B
from cdtool.ingest import ingest

tmp = Path(tempfile.mkdtemp(prefix="cdtool_iso_"))
try:
    z = tmp / "exam.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for n in ("CT_small.dcm", "MR_small.dcm", "rtplan.dcm"):
            zf.write(get_testdata_file(n), f"study/{n}")
    res = ingest(z); stage = tmp / "disc"; manifest = disc.build(res, stage)
    out = iso.write_iso(stage, tmp / "out" / "Patient disc")             # no extension given on purpose
    print("written:", Path(out["path"]).name, out["bytes"], "bytes,", out["files"], "files")
    assert out["path"].endswith(".iso") and out["files"] == len(manifest["files"]) and out["bytes"] % 2048 == 0
    assert not list((tmp / "out").glob("*.part"))
    assert iso.verify_iso(out["path"], manifest) == [], iso.verify_iso(out["path"], manifest)
    # the raw image is a real ISO 9660 volume with our label
    with open(out["path"], "rb") as f:
        f.seek(16 * 2048); pvd = f.read(2048)
    assert pvd[1:6] == b"CD001" and pvd[40:72].decode().strip() == B["volume_label"], pvd[:80]
    # tamper: flip bytes inside one stored image and the check must notice
    data = bytearray(Path(out["path"]).read_bytes()); needle = (stage / "PT000000/ST000000/SE000000/IM000000").read_bytes()[-64:]
    i = bytes(data).find(needle); assert i > 0; data[i + 10] ^= 0xFF
    bad = tmp / "bad.iso"; bad.write_bytes(data)
    p = iso.verify_iso(bad, manifest); print("tampered ->", p); assert p and p[0].startswith("different")
    assert iso.verify_iso(z, manifest)[0].startswith("the disc image could not be opened")
    print("ISO TEST OK")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
