"""Branding: every name, word and picture a person sees that depends on who ships the program.

The program itself is neutral (DICOM Disc Utility). A brand pack is a folder under cdtool/brands/<id>/
holding brand.json (the words) and the pictures (logo.png, logo-dark.png, app.ico, view.ico and
launcher.exe - the disc's start program, built with that brand's icon).

Which pack is used: the CDTOOL_BRAND setting, else cdtool/brands/active.txt (written by 'Build exe.bat'),
else cdtool/brands/default.txt, else "neutral".
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

BRANDS = Path(__file__).resolve().parent / "brands"
UI_SRC = Path(__file__).resolve().parent / "ui"
NEUTRAL = {
    "product": "DICOM Disc Utility",
    "remote": "PACS",
    "gateway_title": "PACS",
    "support": "your support team",
    "gateway_ae": "PACS",
    "volume_label": "DICOM",
    "disc_title": "Patient images",
    "code_prefix": "DDU",
    "logo_alt": "DICOM Disc Utility",
    "caption": "",
    "banner": "",
}
PICTURES = ("logo.png", "logo-dark.png", "app.ico", "view.ico", "launcher.exe")


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def active_id() -> str:
    for choice in (os.environ.get("CDTOOL_BRAND", ""), _read(BRANDS / "active.txt"), _read(BRANDS / "default.txt")):
        if choice and (BRANDS / choice / "brand.json").is_file():
            return choice
    return "neutral"


def folder() -> Path:
    return BRANDS / active_id()


def _load() -> dict:
    data = dict(NEUTRAL)
    try:
        data.update(json.loads((folder() / "brand.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    data["id"] = active_id()
    return data


B = _load()


def picture(name: str) -> Path:
    """A brand picture; the neutral one when the pack does not have it."""
    for f in (folder() / name, BRANDS / "neutral" / name):
        if f.is_file():
            return f
    return folder() / name


def fill(text: str) -> str:
    """Put the brand's words into text written with {{product}}, {{remote}} and so on."""
    for k, v in B.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


def render_ui(dest: str | Path | None = None) -> Path:
    """The screens with this brand's words and pictures, in a folder of their own. Returns index.html."""
    dest = Path(dest or tempfile.mkdtemp(prefix="cdtool_ui_"))
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(UI_SRC, dest)
    (dest / "assets").mkdir(exist_ok=True)
    for name in ("logo.png", "logo-dark.png"):
        shutil.copyfile(picture(name), dest / "assets" / name)
    index = dest / "index.html"
    index.write_text(fill(index.read_text(encoding="utf-8")), encoding="utf-8")
    return index
