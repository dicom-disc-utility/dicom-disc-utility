"""Smoke test without a burner: sample images -> zip (+ junk) -> build -> verify -> tamper."""
import shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path
from pydicom.data import get_testdata_file

root = Path(__file__).resolve().parents[1]
tmp = Path(tempfile.mkdtemp(prefix="cdtool_smoke_"))
names = ["CT_small.dcm", "MR_small.dcm", "rtplan.dcm", "JPEG2000.dcm"]
z = tmp / "exam.zip"
with zipfile.ZipFile(z, "w") as zf:
    for n in names:
        zf.write(get_testdata_file(n), f"study/{n}")
    zf.write(get_testdata_file("CT_small.dcm"), "study/copy_of_ct.dcm")   # duplicate
    zf.writestr("study/notes.txt", "not dicom")
run = lambda *a: subprocess.run([sys.executable, "-m", "cdtool", *a], cwd=root, text=True, capture_output=True)
out = tmp / "disc"
r = run("build", str(z), str(out)); print(r.stdout, r.stderr); assert r.returncode == 0
assert (out / "DICOMDIR").is_file() and (out / "README.TXT").is_file()
r = run("verify", str(out), str(out)); print(r.stdout); assert r.returncode == 0
victim = next(p for p in out.rglob("IM*") if p.is_file())
victim.write_bytes(victim.read_bytes()[:-10])
r = run("verify", str(out), str(out)); print(r.stdout); assert r.returncode == 1
print("LAYOUT:", sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()))
shutil.rmtree(tmp); print("SMOKE OK")
