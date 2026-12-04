"""Basic image viewer engine: turn the images already read from a zip, folder or disc
into pictures the screens can show.

For checking that the right patient and the right images are in hand - not for diagnosis.
Nothing is written to disk and nothing leaves the computer: each picture is made in memory
from the file and handed to the window.
"""
from __future__ import annotations

import base64
import io
from pathlib import Path

import pydicom

from .ingest import IngestResult

_SORT_TAGS = ["InstanceNumber", "NumberOfFrames", "Rows", "Columns", "SOPClassUID"]


def series_list(result: IngestResult, study_uids: list[str]) -> list[dict]:
    """One entry per series of the given studies, in study order. Each has "frames":
    a list of (path, frame index or None) - multi-frame objects are spread out."""
    out = []
    for uid in study_uids:
        by_series: dict[str, list] = {}
        for inst in result.instances:
            if inst.study_uid == uid:
                by_series.setdefault(inst.series_uid, []).append(inst)
        for items in by_series.values():
            rows = []
            for inst in items:
                try:
                    head = pydicom.dcmread(inst.path, stop_before_pixels=True, specific_tags=_SORT_TAGS)
                except Exception:
                    head = None
                try:
                    number = int(head.get("InstanceNumber") or 0) if head is not None else 0
                except (TypeError, ValueError):
                    number = 0
                has_pixels = bool(head is not None and head.get("Rows") and head.get("Columns"))
                try:
                    n_frames = int(head.get("NumberOfFrames") or 1) if has_pixels else 1
                except (TypeError, ValueError):
                    n_frames = 1
                rows.append((number, inst.path.name, inst.path, n_frames, has_pixels))
            rows.sort(key=lambda r: (r[0], r[1]))
            frames = []
            for _, _, path, n_frames, has_pixels in rows:
                if n_frames > 1:
                    frames.extend((path, k) for k in range(n_frames))
                else:
                    frames.append((path, None))
            first = items[0]
            try:
                order = int(first.series_number or 0)
            except ValueError:
                order = 0
            name = first.series_desc or (f"Series {first.series_number}" if first.series_number else first.modality or "Series")
            out.append({"study_uid": uid, "name": name, "modality": first.modality, "order": order,
                        "count": len(frames), "frames": frames})
    out.sort(key=lambda s: (study_uids.index(s["study_uid"]), s["order"], s["name"]))
    return out


_LAST: dict = {"path": None, "ds": None}     # the file being looked at, kept open between pictures


def clear() -> None:
    _LAST["path"] = _LAST["ds"] = None


def _open(path: Path):
    """Moving through a many-frame file asks for the same file again and again: read it once."""
    if _LAST["path"] != path:
        _LAST["path"], _LAST["ds"] = path, pydicom.dcmread(path)
    return _LAST["ds"]


def _to_8bit(ds, frame):
    import numpy as np
    from pydicom.pixels import apply_modality_lut, apply_voi_lut, convert_color_space, pixel_array

    samples = int(ds.get("SamplesPerPixel", 1) or 1)
    if frame is not None:
        arr = pixel_array(ds, index=int(frame))          # this one frame only, not the whole run
    else:
        arr = ds.pixel_array
    photometric = str(ds.get("PhotometricInterpretation", "") or "")
    if samples > 1:
        if photometric.startswith("YBR_FULL"):
            try:
                arr = convert_color_space(arr, photometric, "RGB")
            except Exception:
                pass
        if arr.dtype != np.uint8:
            top = float(arr.max()) or 1.0
            arr = (arr.astype("float32") * (255.0 / top)).astype("uint8")
        return arr, "RGB"
    if photometric == "PALETTE COLOR":
        from pydicom.pixels import apply_color_lut
        rgb = apply_color_lut(arr, ds)
        return (rgb >> 8).astype("uint8") if rgb.dtype != np.uint8 else rgb, "RGB"
    data = apply_modality_lut(arr, ds).astype("float32")
    windowed = False
    if ds.get("WindowCenter") not in (None, "") or "VOILUTSequence" in ds:
        try:
            data = apply_voi_lut(data if "VOILUTSequence" not in ds else arr, ds).astype("float32")
            windowed = True
        except Exception:
            windowed = False
    lo, hi = (float(data.min()), float(data.max())) if windowed else tuple(float(v) for v in np.percentile(data, (0.5, 99.5)))
    if hi <= lo:
        lo, hi = float(data.min()), float(data.max())
    if hi <= lo:
        hi = lo + 1.0
    data = np.clip((data - lo) * (255.0 / (hi - lo)), 0, 255).astype("uint8")
    if photometric == "MONOCHROME1":
        data = 255 - data
    return data, "L"


def render(path: Path, frame: int | None = None, box: int = 768) -> dict:
    """{"src": data URL of a square PNG, "info": {...}} or {"src": "", "text": why there is no picture}."""
    from PIL import Image

    ds = _open(path)
    info = {"rows": int(ds.get("Rows", 0) or 0), "cols": int(ds.get("Columns", 0) or 0),
            "kind": str(getattr(ds.get("SOPClassUID", ""), "name", "") or "")}
    if "PixelData" not in ds and "FloatPixelData" not in ds and "DoubleFloatPixelData" not in ds:
        kind = info["kind"] or "This object"
        return {"src": "", "info": info, "text": f"{kind} - no picture to show. It is on the disc and will be copied or sent like the images."}
    try:
        data, mode = _to_8bit(ds, frame)
    except Exception as exc:
        return {"src": "", "info": info,
                "text": f"This image could not be drawn here ({type(exc).__name__}). The file itself is unchanged."}
    img = Image.fromarray(data, mode)
    scale = min(box / img.width, box / img.height)
    size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    img = img.resize(size, Image.LANCZOS if scale < 1 else Image.BILINEAR)
    canvas = Image.new("RGB" if mode == "RGB" else "L", (box, box), 0)
    canvas.paste(img, ((box - size[0]) // 2, (box - size[1]) // 2))
    buf = io.BytesIO()
    canvas.save(buf, "PNG", optimize=False, compress_level=3)
    return {"src": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii"), "info": info}
