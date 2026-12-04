"""Command line for phase 1.

  python -m cdtool inspect  <zip-or-folder>
  python -m cdtool build    <zip-or-folder> <staging-folder> [--overwrite]
  python -m cdtool drives
  python -m cdtool burn     <staging-folder> [--drive N]
  python -m cdtool iso      <staging-folder> <file.iso>
  python -m cdtool verify   <disc-or-folder> <staging-folder>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, burn as burner, disc, iso
from .ingest import ingest


def _mb(n: int) -> str:
    return f"{n / 1_000_000:,.1f} MB"


def _date(d: str) -> str:
    return f"{d[6:8]}/{d[4:6]}/{d[0:4]}" if len(d) == 8 and d.isdigit() else (d or "-")


def _report(result) -> None:
    patients = result.patients()
    print(f"Images: {len(result.instances)}   Size: {_mb(result.total_bytes)}   "
          f"Fits: {disc.media_for(result.total_bytes)}")
    if len(patients) > 1:
        print(f"WARNING: {len(patients)} different patients in this source")
    for study_uid, items in result.studies().items():
        a = items[0]
        series = {i.series_uid for i in items}
        mods = "/".join(sorted({i.modality for i in items if i.modality}))
        print(f"  {a.patient_name or '-'} | ID {a.patient_id or '-'} | DOB {_date(a.birth_date)}")
        print(f"    {_date(a.study_date)}  {mods or '-'}  {a.study_desc or '-'}  "
              f"acc {a.accession or '-'}  {len(series)} series, {len(items)} images")
    if result.skipped:
        print(f"Skipped {len(result.skipped)} file(s):")
        for name, why in result.skipped[:20]:
            print(f"    {name}: {why}")
        if len(result.skipped) > 20:
            print(f"    ... and {len(result.skipped) - 20} more")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cdtool", description=f"CD Import and Burn core {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect"); p.add_argument("source")
    p = sub.add_parser("build"); p.add_argument("source"); p.add_argument("out")
    p.add_argument("--overwrite", action="store_true")
    sub.add_parser("drives")
    p = sub.add_parser("burn"); p.add_argument("folder"); p.add_argument("--drive", type=int, default=0)
    p = sub.add_parser("iso"); p.add_argument("folder"); p.add_argument("file")
    p = sub.add_parser("verify"); p.add_argument("disc"); p.add_argument("folder")
    a = ap.parse_args(argv)

    try:
        if a.cmd in ("inspect", "build"):
            result = ingest(a.source)
            try:
                _report(result)
                if not result.instances:
                    print("Nothing to burn: no DICOM images found.")
                    return 2
                if a.cmd == "build":
                    if disc.media_for(result.total_bytes) == "TOO LARGE":
                        print("Too large for one DVD. Split the study.")
                        return 2
                    m = disc.build(result, a.out, overwrite=a.overwrite)
                    print(f"Disc layout written: {a.out}  ({m['images']} images, {_mb(m['bytes'])})")
                    if m["left_out"]:
                        print(f"WARNING: {len(m['left_out'])} file(s) LEFT OFF the disc (cannot be indexed):")
                        for name, mod, why in m["left_out"]:
                            print(f"    {name} [{mod or '-'}]: {why}")
            finally:
                result.cleanup()
        elif a.cmd == "drives":
            drives = burner.list_drives()
            if not drives:
                print("No disc burner found.")
                return 2
            for d in drives:
                print(f"[{d['index']}] {d['name']}  {' '.join(d['letters'])}  {d.get('error') or burner.media_status(d['index'])}")
        elif a.cmd == "burn":
            print("Burning - do not remove the disc...")
            letter = burner.burn(a.folder, index=a.drive)
            print(f"Burn finished. Disc at {letter or '(reinsert the disc)'}")
        elif a.cmd == "iso":
            out = iso.write_iso(a.folder, a.file)
            manifest = json.loads(Path(a.folder).with_suffix(".manifest.json").read_text())
            problems = iso.verify_iso(out["path"], manifest)
            if problems:
                print(f"DISC IMAGE FAILED ITS CHECK - {len(problems)} problem(s):")
                for line in problems[:20]:
                    print("  " + line)
                return 1
            print(f"Disc image saved and checked: {out['path']}  ({_mb(out['bytes'])}, {out['files']} files)")
        elif a.cmd == "verify":
            manifest = json.loads(Path(a.folder).with_suffix(".manifest.json").read_text())
            problems = disc.verify(a.disc, manifest)
            if problems:
                print(f"VERIFY FAILED - {len(problems)} problem(s):")
                for line in problems[:20]:
                    print("   ", line)
                return 1
            print(f"Verified: {len(manifest['files'])} files match, index lists {manifest['images']} images.")
    except (FileNotFoundError, FileExistsError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
