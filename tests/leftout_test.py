"""Nothing is silently dropped from a disc.

Objects the standard index refuses (missing instance number, study time, ...) must still go on
the disc, unchanged, and be listed in the index. Only an object missing something that must
not be invented is left out - and then it is reported, and the README counts what is really there.
"""
import hashlib, shutil, sys, tempfile, warnings
from pathlib import Path
import pydicom
from pydicom.data import get_testdata_file
from pydicom.fileset import FileSet
root = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(root))
from cdtool import disc, iso
from cdtool.ingest import ingest
warnings.simplefilter("ignore")
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()

tmp = Path(tempfile.mkdtemp(prefix="cdtool_left_")); src = tmp / "src"; src.mkdir()
try:
    def variant(sample, name, strip=(), blank=(), new_uids=True):
        ds = pydicom.dcmread(get_testdata_file(sample))
        for k in strip:
            if k in ds: del ds[k]
        for k in blank: setattr(ds, k, "")
        if new_uids:
            ds.SOPInstanceUID = pydicom.uid.generate_uid(); ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
            ds.SeriesInstanceUID = pydicom.uid.generate_uid(); ds.StudyInstanceUID = pydicom.uid.generate_uid()
        ds.save_as(src / name, enforce_file_format=True)
    shutil.copy(get_testdata_file("CT_small.dcm"), src / "ct_plain.dcm")                      # goes the normal way
    shutil.copy(get_testdata_file("rtplan.dcm"), src / "rtplan.dcm")                          # no instance number
    variant("CT_small.dcm", "ct_no_instance_number.dcm", strip=["InstanceNumber"])
    variant("MR_small.dcm", "mr_no_study_time_blank_series.dcm", strip=["StudyTime"], blank=["SeriesNumber"])
    variant("CT_small.dcm", "ct_no_study_id.dcm", strip=["StudyID"])
    for extra in ("reportsi.dcm", "test-SR.dcm", "waveform_ecg.dcm"):                         # reports and a waveform
        shutil.copy(get_testdata_file(extra), src / extra)
    variant("CT_small.dcm", "ct_no_dates_at_all.dcm", strip=["StudyDate", "SeriesDate", "AcquisitionDate", "ContentDate", "InstanceCreationDate"])
    res = ingest(src); print("read:", len(res.instances), "objects, skipped:", res.skipped)
    out = tmp / "disc"; m = disc.build(res, out)
    print("on disc:", m["images"], "| studies", m["studies"], "| patients", m["patients"])
    print("stand-ins:"); [print("   ", f, "->", k) for f, k in m["stand_ins"]]
    print("left out:"); [print("   ", f, mod, "-", why) for f, mod, why in m["left_out"]]
    names_out = {f for f, _, _ in m["left_out"]}
    assert names_out == {"ct_no_dates_at_all.dcm"}, names_out                                  # the only thing that may be refused
    assert m["images"] == len(res.instances) - 1
    filled = dict(m["stand_ins"])
    assert filled["rtplan.dcm"] == ["InstanceNumber"] and "StudyTime" in filled["mr_no_study_time_blank_series.dcm"] and "SeriesNumber" in filled["mr_no_study_time_blank_series.dcm"]
    assert filled["ct_no_instance_number.dcm"] == ["InstanceNumber"] and filled["ct_no_study_id.dcm"] == ["StudyID"]
    # every object on the disc is the ORIGINAL file, byte for byte - stand-ins live in the index only
    originals = {sha(i.path): i.path.name for i in res.instances}
    disc_files = [p for p in out.rglob("*") if p.is_file() and p.name not in ("DICOMDIR", "README.TXT")]
    assert len(disc_files) == m["images"] and all(sha(p) in originals for p in disc_files), "a file on the disc differs from its source"
    assert "InstanceNumber" not in pydicom.dcmread(next(p for p in disc_files if originals[sha(p)] == "rtplan.dcm"))
    # the index opens, lists everything, and the checks pass for folder and disc image
    fs = FileSet(out / "DICOMDIR"); assert len(fs) == m["images"]
    types = sorted({str(r.DirectoryRecordType) for r in pydicom.dcmread(out / "DICOMDIR").DirectoryRecordSequence})
    print("index record types:", types); assert "RT PLAN" in types and "SR DOCUMENT" in types
    assert disc.verify(out, m) == []
    img = iso.write_iso(out, tmp / "t.iso"); assert iso.verify_iso(img["path"], m) == []
    readme = (out / "README.TXT").read_text(); line = next(l for l in readme.splitlines() if l.startswith("Studies"))
    print("README:", line); assert f"Studies: {m['studies']}" in line and f"Images: {m['images']}" in line
    assert m["studies"] == len({str(i.StudyInstanceUID) for i in fs})
    print("LEFT-OUT TEST OK")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
