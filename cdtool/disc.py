"""Build the disc contents in a staging folder: DICOMDIR + image files + README.

The folder is a complete, standard DICOM disc layout. Burning it is a
separate step (burn.py) so the layout can be checked without a burner.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pydicom
from pydicom.datadict import dictionary_VR, keyword_for_tag
from pydicom.fileset import FileSet, RecordNode

from .brand import B, fill, picture
from pydicom.tag import Tag

from .ingest import IngestResult

CD_BYTES = 700 * 1000 * 1000          # nominal CD-R
DVD_BYTES = 4_700 * 1000 * 1000       # nominal single-layer DVD-R
OVERHEAD = 1.03                       # file system + index allowance

README_TEXT = """\
MEDICAL IMAGES - CONFIDENTIAL PATIENT INFORMATION

This disc holds medical images in standard DICOM format.
Open the file DICOMDIR with any DICOM viewer, or import the disc
into your imaging system.

Created: {created}
Studies: {studies}    Images: {images}

If you are not the intended recipient, do not open or copy this disc.
Return it to the sender.
"""

README_VIEWER = """
TO LOOK AT THE IMAGES ON A WINDOWS PC
Double-click "START - View images" on this disc. It starts the Weasis
viewer carried on the disc (64-bit Windows; nothing is installed).
The first start from a disc can take a minute.
Weasis is free open-source software (weasis.org). It is provided for
convenience and is not a certified medical device: it must not be used
for diagnosis.
"""

VIEWER_FOLDER = "VIEWER"
VIEWER_LAUNCHER = "View images.bat"          # plain fallback, hidden on the disc
START_PROGRAM = "START - View images.exe"    # what the person double-clicks; has its own icon
ASSETS = Path(__file__).parent / "disc_assets"
# Shown on the disc only to people who ask to see hidden files: the viewer's own files are not
# for opening by hand (its second program, the Dicomizer, is not a viewer and confused a tester).
HIDDEN_ON_DISC = (VIEWER_FOLDER, VIEWER_LAUNCHER, "autorun.inf")
AUTORUN_TEXT = """[autorun]
label={{disc_title}}
icon=VIEWER\\view.ico
action=View the images on this disc
open=START - View images.exe
"""
LAUNCHER_TEXT = """@echo off
rem Opens the images on this disc with the viewer carried on the disc (64-bit Windows).
setlocal enabledelayedexpansion
set "HERE=%~dp0"
if not exist "%HERE%VIEWER\\Weasis.exe" (
  echo The viewer is not on this disc. Open the file DICOMDIR with any DICOM viewer.
  pause
  exit /b 1
)
set "ARGS="
for /d %%D in ("%HERE%PT*") do (
  set "P=%%~fD"
  set "ARGS=!ARGS! -l !P:\\=/!"
)
echo Starting the viewer - the first start from a disc can take a minute...
start "" "%HERE%VIEWER\\Weasis.exe" "$dicom:get!ARGS!"
"""


def media_for(total_bytes: int) -> str:
    need = total_bytes * OVERHEAD
    if need <= CD_BYTES:
        return "CD"
    if need <= DVD_BYTES:
        return "DVD"
    return "TOO LARGE"


# ---------------------------------------------------------------------------
# Objects the standard index cannot describe as they stand
#
# The disc index (DICOMDIR) insists on a few values per object - an instance
# number, a series number, a study ID, a study date and time. Real files often
# leave some of them out or empty, and reports, plans and documents are the
# usual offenders. Leaving those objects off the disc is not acceptable, so
# when the plain route refuses one we build its index entry from a COPY of its
# header with stand-in values for exactly the missing items. The object's own
# file goes onto the disc untouched; only the index line carries the stand-in.
# ---------------------------------------------------------------------------
_TAG_IN_ERROR = re.compile(r"\(([0-9A-Fa-f]{4}),\s*([0-9A-Fa-f]{4})\)")
_DATE_FALLBACKS = ("SeriesDate", "AcquisitionDate", "ContentDate", "InstanceCreationDate")
_TIME_FALLBACKS = ("SeriesTime", "AcquisitionTime", "ContentTime", "InstanceCreationTime")


def _stand_in(ds, keyword: str, counter: int):
    """A value for the index only, or None if nothing honest can be put there."""
    if keyword == "InstanceNumber":
        return counter
    if keyword == "StudyDate":
        return next((str(ds.get(k)) for k in _DATE_FALLBACKS if ds.get(k)), None)
    if keyword == "StudyTime":
        return next((str(ds.get(k)) for k in _TIME_FALLBACKS if ds.get(k)), "000000")
    if keyword == "StudyID":
        return "1"
    try:
        vr = dictionary_VR(keyword)
    except KeyError:
        return None
    if vr in ("IS", "DS", "US", "UL", "SS", "SL"):
        return 0
    if vr in ("LO", "SH", "CS", "PN", "ST", "LT", "UT"):
        return "UNKNOWN"
    return None                              # dates with no fallback, UIDs, sequences: do not invent


def _add_with_stand_ins(fs: FileSet, path: Path, counter: int) -> list[str]:
    """Add an object the plain route refused. Returns the names of the items given stand-ins.

    Raises ValueError when a missing item is one that must not be invented.
    """
    head = pydicom.dcmread(path, stop_before_pixels=True)
    filled: list[str] = []
    for _ in range(12):
        try:
            records = list(fs._recordify(head))
            break
        except ValueError as exc:
            m = _TAG_IN_ERROR.search(str(exc))
            keyword = keyword_for_tag(Tag(int(m.group(1), 16), int(m.group(2), 16))) if m else ""
            value = _stand_in(head, keyword, counter) if keyword and keyword not in filled else None
            if value is None:
                raise
            setattr(head, keyword, value)
            filled.append(keyword)
    else:
        raise ValueError("too many items missing for the disc index")
    node = None
    for record in records:
        child = RecordNode(record)
        if node is not None:
            child.parent = node
        node = child
    fs.add_custom(path, node)                # the file itself is taken from path, unchanged
    return filled


def build(result: IngestResult, out_dir: str | Path, overwrite: bool = False,
          viewer: str | Path | None = None) -> dict:
    """Write the disc layout to out_dir. Returns a small manifest dict.

    viewer = folder holding the image viewer to carry on the disc (copied as it is), or None.
    """
    out_dir = Path(out_dir)
    if not result.instances:
        raise ValueError("No DICOM images to write")
    if out_dir.exists() and any(out_dir.iterdir()):
        if not overwrite:
            raise FileExistsError(f"{out_dir} is not empty (use --overwrite)")
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    fs = FileSet()
    fs.ID = B["volume_label"][:16].upper()   # volume label, max 16 chars
    left_out = []                            # objects that could not go on the disc at all
    stand_ins = []                           # (file, [items]) listed in the index with a stand-in value
    added = []                               # (SOP instance UID, study UID, patient ID, original file)
    for n, inst in enumerate(result.instances, start=1):
        try:
            fs.add(inst.path)
            added.append((inst.sop_uid, inst.study_uid, inst.patient_id, inst.path))
        except ValueError as exc:            # the index needs a value this object does not have
            try:
                filled = _add_with_stand_ins(fs, inst.path, n)
                added.append((inst.sop_uid, inst.study_uid, inst.patient_id, inst.path))
                stand_ins.append((inst.path.name, filled))
            except Exception as exc2:
                why = str(exc2 if isinstance(exc2, ValueError) else exc)
                left_out.append((inst.path.name, inst.modality, why.split(":")[-1].split(". ")[0].strip()))
    if len(fs) == 0:
        raise ValueError("None of the images could be indexed for the disc")
    fs.write(out_dir)                        # lays out the folders, writes DICOMDIR
    written = {str(i.SOPInstanceUID): Path(i.path) for i in fs}
    for sop, _, _, src in added:             # every object on the disc is the original file, byte for byte
        shutil.copyfile(src, written[sop])
    n_studies, n_patients = len({a[1] for a in added}), len({a[2] or "(no patient ID)" for a in added})

    created = datetime.now().strftime("%d %b %Y %H:%M")
    (out_dir / "README.TXT").write_text(
        README_TEXT.format(created=created, studies=n_studies, images=len(fs)) + (README_VIEWER if viewer else ""),
        encoding="ascii", errors="replace", newline="\r\n")
    if viewer:
        shutil.copytree(viewer, out_dir / VIEWER_FOLDER)
        (out_dir / VIEWER_LAUNCHER).write_text(LAUNCHER_TEXT, encoding="ascii", newline="\r\n")
        if picture("launcher.exe").is_file():
            shutil.copyfile(picture("launcher.exe"), out_dir / START_PROGRAM)
            shutil.copyfile(picture("view.ico"), out_dir / VIEWER_FOLDER / "view.ico")
            (out_dir / "autorun.inf").write_text(fill(AUTORUN_TEXT), encoding="ascii", errors="replace", newline="\r\n")

    files = {}
    for p in sorted(x for x in out_dir.rglob("*") if x.is_file()):
        files[p.relative_to(out_dir).as_posix()] = _sha256(p)
    manifest = {
        "created": created,
        "images": len(fs),
        "viewer": bool(viewer),
        "left_out": left_out,
        "stand_ins": stand_ins,
        "studies": n_studies,
        "patients": n_patients,
        "bytes": sum(p.stat().st_size for p in out_dir.rglob("*") if p.is_file()),
        "files": files,
    }
    # Kept beside the staging folder, never on the disc.
    out_dir.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(disc_root: str | Path, manifest: dict) -> list[str]:
    """Compare a burned disc (or any copy) with the manifest. [] = identical."""
    disc_root = Path(disc_root)
    problems = []
    for rel, digest in manifest["files"].items():
        p = disc_root / rel
        if not p.is_file():
            problems.append(f"missing: {rel}")
        elif _sha256(p) != digest:
            problems.append(f"different: {rel}")
    if not problems:
        # Final check: the index opens and lists every image.
        fs = FileSet(disc_root / "DICOMDIR")
        if len(fs) != manifest["images"]:
            problems.append(f"DICOMDIR lists {len(fs)} images, expected {manifest['images']}")
    return problems
