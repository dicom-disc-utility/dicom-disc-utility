"""Save the disc contents as a disc image (.iso) file instead of burning them.

The image holds exactly the staging folder that would be burned: DICOMDIR,
the image files and the README, as a standard ISO 9660 disc with Joliet
names. It needs no burner and no special rights. Windows opens an .iso with a
double-click (it appears as a drive), and any burning program can write it to
a disc later.
"""
from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path

import pycdlib
import pydicom

_BLOCK = 2048


_LEVEL1 = re.compile(r"^[A-Z0-9_]{1,8}(\.[A-Z0-9_]{0,3})?$")


def _iso_name(name: str, is_dir: bool, plain: bool = True) -> str:
    """Name for the basic (ISO 9660) directory. The DICOM part of the disc only uses upper
    case 8.3 names; the viewer's files do not, so with a viewer the relaxed form is used."""
    if not plain:
        return name if is_dir else f"{name};1"
    name = name.upper()
    if is_dir:
        return name
    return f"{name};1" if "." in name else f"{name}.;1"


def _all_level1(folder: Path) -> bool:
    for p in folder.rglob("*"):
        n = p.name.upper()
        if not _LEVEL1.match(n) or (p.is_dir() and "." in n):
            return False
    return True


def _label() -> str:
    from .brand import B
    return B["volume_label"]


def write_iso(folder: str | Path, dest: str | Path, label: str | None = None) -> dict:
    """Write folder (a built disc layout) to dest as an .iso. Returns {"path", "bytes", "files"}."""
    folder, dest = Path(folder).resolve(), Path(dest)
    if not (folder / "DICOMDIR").is_file():
        raise ValueError(f"{folder} has no DICOMDIR - build the disc layout first")
    if dest.suffix.lower() != ".iso":
        dest = dest.with_name(dest.name + ".iso")
    dest.parent.mkdir(parents=True, exist_ok=True)
    plain = _all_level1(folder)              # True for a disc with no viewer on it
    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=1 if plain else 4, joliet=3, vol_ident=(label or _label())[:16].upper())
    n = 0
    try:
        for p in sorted(folder.rglob("*")):
            rel = p.relative_to(folder).parts
            iso_path = "/" + "/".join(_iso_name(part, True, plain) for part in rel[:-1] + (() if p.is_file() else rel[-1:]))
            joliet = "/" + "/".join(rel)
            if p.is_dir():
                iso.add_directory(iso_path, joliet_path=joliet)
            else:
                parent = iso_path.rstrip("/")
                iso.add_file(str(p), f"{parent}/{_iso_name(rel[-1], False, plain)}", joliet_path=joliet)
                n += 1
        from .disc import HIDDEN_ON_DISC
        for name in HIDDEN_ON_DISC:              # still there, just not shown unless hidden files are switched on
            p = folder / name
            if p.exists():
                iso.set_hidden(iso_path="/" + _iso_name(name, p.is_dir(), plain))
                iso.set_hidden(joliet_path="/" + name)
        tmp = dest.with_name(dest.name + ".part")
        iso.write(str(tmp))
    finally:
        iso.close()
    tmp.replace(dest)                        # never leave a half-written image under the real name
    return {"path": str(dest), "bytes": dest.stat().st_size, "files": n}


def verify_iso(path: str | Path, manifest: dict) -> list[str]:
    """Read the image back and compare every file with the manifest. [] = identical."""
    problems = []
    iso = pycdlib.PyCdlib()
    try:
        iso.open(str(path))
    except Exception as exc:
        return [f"the disc image could not be opened ({type(exc).__name__})"]
    try:
        if not iso.has_joliet():
            return ["the disc image has no long file names (Joliet)"]
        for rel, digest in manifest["files"].items():
            buf = io.BytesIO()
            try:
                iso.get_file_from_iso_fp(buf, joliet_path="/" + rel)
            except Exception:
                problems.append(f"missing: {rel}")
                continue
            if hashlib.sha256(buf.getvalue()).hexdigest() != digest:
                problems.append(f"different: {rel}")
        if not problems:
            # Final check: the index inside the image opens and lists every image.
            buf = io.BytesIO()
            iso.get_file_from_iso_fp(buf, joliet_path="/DICOMDIR")
            buf.seek(0)
            index = pydicom.dcmread(buf)
            listed = sum(1 for rec in index.get("DirectoryRecordSequence", []) if "ReferencedFileID" in rec)
            if listed != manifest["images"]:
                problems.append(f"DICOMDIR lists {listed} images, expected {manifest['images']}")
    finally:
        iso.close()
    return problems
