"""Read an exam zip or a folder and work out which files are DICOM.

Nothing here talks to the network or the burner. It only reads files,
checks them and groups them patient > study > series.
"""
from __future__ import annotations

import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pydicom
from pydicom.errors import InvalidDicomError

# Tags needed for the summary screen. Pixel data is never loaded here.
_WANTED = [
    "PatientID", "PatientName", "PatientBirthDate",
    "StudyInstanceUID", "StudyDate", "StudyDescription", "AccessionNumber",
    "SeriesInstanceUID", "SeriesNumber", "SeriesDescription", "Modality",
    "SOPInstanceUID", "SOPClassUID",
]
_DICOMDIR_CLASS = "1.2.840.10008.1.3.10"  # an index file, not an image


@dataclass
class Instance:
    path: Path
    size: int
    patient_id: str
    patient_name: str
    birth_date: str
    study_uid: str
    study_date: str
    study_desc: str
    accession: str
    series_uid: str
    series_number: str
    series_desc: str
    modality: str
    sop_uid: str
    transfer_syntax: str


@dataclass
class IngestResult:
    work_dir: Path | None                    # temp folder to wipe afterwards (zip source)
    instances: list[Instance] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)   # (file, reason)

    @property
    def total_bytes(self) -> int:
        return sum(i.size for i in self.instances)

    def patients(self) -> dict[str, list[Instance]]:
        out: dict[str, list[Instance]] = {}
        for i in self.instances:
            out.setdefault(i.patient_id or "(no patient ID)", []).append(i)
        return out

    def studies(self) -> dict[str, list[Instance]]:
        out: dict[str, list[Instance]] = {}
        for i in self.instances:
            out.setdefault(i.study_uid, []).append(i)
        return out

    def cleanup(self) -> None:
        if self.work_dir and self.work_dir.exists():
            shutil.rmtree(self.work_dir, ignore_errors=True)


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extract, refusing any entry that would land outside dest."""
    root = dest.resolve()
    for member in zf.infolist():
        target = (dest / member.filename).resolve()
        if root != target and root not in target.parents:
            raise ValueError(f"Unsafe path inside zip: {member.filename}")
    if any(member.flag_bits & 0x1 for member in zf.infolist()):
        raise ValueError("That zip is password-protected. Unzip it in Windows first, then use 'or choose a folder'.")
    if all(member.compress_type in _OWN_METHODS for member in zf.infolist()):
        zf.extractall(dest)
    else:
        _windows_extract(Path(zf.filename), dest, zf.infolist())


_OWN_METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA}
_OTHER_ZIP = ("That zip was made with a compression method this program cannot open by itself. "
              "Unzip it in Windows first, then use 'or choose a folder'.")


def _windows_extract(zip_path: Path, dest: Path, members: list) -> None:
    """Zips made with a method Python cannot read (old 'Implode' zips; 'Deflate64', which Windows
    itself uses for very large files): let Windows' own zip support unpack them, then check
    that every file arrived at its full size."""
    import sys
    import time
    if sys.platform != "win32":
        raise ValueError(_OTHER_ZIP)
    files = [m for m in members if not m.is_dir()]
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        shell = win32com.client.Dispatch("Shell.Application")
        src, dst = shell.NameSpace(str(zip_path.resolve())), shell.NameSpace(str(dest.resolve()))
        if src is None or dst is None:
            raise ValueError(_OTHER_ZIP)
        dst.CopyHere(src.Items(), 4 | 16 | 512 | 1024)     # no progress box, yes to all, no prompts, no error boxes
        want = {(dest / m.filename).resolve(): m.file_size for m in files}
        deadline = time.monotonic() + 60 + sum(want.values()) / 2_000_000
        while time.monotonic() < deadline:
            if all(p.is_file() and p.stat().st_size == size for p, size in want.items()):
                return
            time.sleep(0.3)
    except ValueError:
        raise
    except Exception:
        pass
    raise ValueError(_OTHER_ZIP)


def _read_one(path: Path) -> Instance | str:
    """Return an Instance, or a string saying why the file was skipped."""
    try:
        ds = pydicom.dcmread(path, stop_before_pixels=True, specific_tags=_WANTED)
    except InvalidDicomError:
        return "not a DICOM file"
    except Exception as exc:                       # truncated or corrupt
        return f"unreadable ({type(exc).__name__})"
    if str(ds.get("SOPClassUID", "")) == _DICOMDIR_CLASS or path.name.upper() == "DICOMDIR":
        return "existing DICOMDIR index (rebuilt on the new disc)"
    missing = [t for t in ("SOPInstanceUID", "StudyInstanceUID", "SeriesInstanceUID") if not ds.get(t)]
    if missing:
        return "missing " + ", ".join(missing)
    g = lambda tag: str(ds.get(tag, "") or "")
    return Instance(
        path=path, size=path.stat().st_size,
        patient_id=g("PatientID"), patient_name=g("PatientName"), birth_date=g("PatientBirthDate"),
        study_uid=g("StudyInstanceUID"), study_date=g("StudyDate"), study_desc=g("StudyDescription"),
        accession=g("AccessionNumber"),
        series_uid=g("SeriesInstanceUID"), series_number=g("SeriesNumber"),
        series_desc=g("SeriesDescription"), modality=g("Modality"),
        sop_uid=g("SOPInstanceUID"),
        transfer_syntax=str(getattr(ds.file_meta, "TransferSyntaxUID", "") or ""),
    )


def ingest(source: str | Path) -> IngestResult:
    """source = a .zip file or a folder. Returns everything found."""
    source = Path(source)
    if not source.exists():
        raise FileNotFoundError(source)
    work_dir = None
    if source.is_file():
        if not zipfile.is_zipfile(source):
            raise ValueError(f"{source.name} is not a zip file")
        work_dir = Path(tempfile.mkdtemp(prefix="cdtool_"))
        with zipfile.ZipFile(source) as zf:
            _safe_extract(zf, work_dir)
        scan_root = work_dir
    else:
        scan_root = source
    result = IngestResult(work_dir=work_dir)
    seen: set[str] = set()
    for path in sorted(p for p in scan_root.rglob("*") if p.is_file()):
        got = _read_one(path)
        rel = str(path.relative_to(scan_root))
        if isinstance(got, str):
            result.skipped.append((rel, got))
        elif got.sop_uid in seen:
            result.skipped.append((rel, "duplicate image"))
        else:
            seen.add(got.sop_uid)
            result.instances.append(got)
    import logging
    lg = logging.getLogger("cdtool.ingest")
    lg.info("read %s: %d image(s), %d skipped, %d patient(s), %d stud(ies)", source, len(result.instances),
            len(result.skipped), len(result.patients()), len(result.studies()))
    for items in result.studies().values():
        a = items[0]
        lg.info("  study %s: patient %s, accession %s, %s, %d image(s)", a.study_uid, a.patient_id, a.accession,
                a.study_desc, len(items))
    for rel, why in result.skipped[:200]:
        lg.debug("  skipped %s: %s", rel, why)
    return result
