"""Saved settings and the activity log for this computer.

Both live in the signed-in user's own profile, so no administrator rights are
needed to install or run:

  Windows   %LOCALAPPDATA%\\<program name>\\       (the brand's product name)
  elsewhere ~/.local/share/<program-name>/          (development only)

Set CDTOOL_HOME to put them somewhere else (used by the tests).
The log holds patient names, so it stays on this computer and is never sent anywhere.
"""
from __future__ import annotations

import getpass
import json
import os
from datetime import datetime
from pathlib import Path

from .brand import B

DEFAULTS = {
    "gateway_host": "",
    "gateway_port": 104,
    "gateway_ae": B["gateway_ae"],
    "local_ae": "DISCUTILITY",
    "local_port": 1004,
    "direct_retrieval": False,          # hidden fallback; switched on with a support code
    "direct_retrieval_site": "",        # the site the support code was issued for
    "security_ok_for": "",              # this copy's path, once the user says it is allowed or a burn has worked
    "burner": "",                       # name of the burner to use; empty = the first one that is ready
    "viewer_on_disc": True,             # put the image viewer on every disc when the viewer pack is installed
}


def home() -> Path:
    if os.environ.get("CDTOOL_HOME"):
        p = Path(os.environ["CDTOOL_HOME"])
    elif os.name == "nt":
        p = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / B["product"]
    else:
        p = Path.home() / ".local" / "share" / B["product"].lower().replace(" ", "-")
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------- settings
def _ae_ok(v: str) -> bool:
    return 0 < len(v) <= 16 and v.isascii() and v.isprintable() and "\\" not in v and v == v.strip()


def validate(s: dict) -> list[str]:
    """Plain-language problems with a settings dict ([] = fine)."""
    out = []
    if not str(s.get("gateway_host", "")).strip():
        out.append("Enter the gateway address.")
    for key, label in (("gateway_port", "Gateway port"), ("local_port", "Receiving port")):
        try:
            if not 1 <= int(s.get(key)) <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            out.append(f"{label} must be a number from 1 to 65535.")
    for key, label in (("gateway_ae", "Gateway name"), ("local_ae", "Workstation name")):
        if not _ae_ok(str(s.get(key, ""))):
            out.append(f"{label} must be 1 to 16 plain characters with no backslash.")
    return out


def load_settings() -> dict:
    s = dict(DEFAULTS)
    f = home() / "settings.json"
    if f.is_file():
        try:
            s.update({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k in DEFAULTS})
        except (ValueError, OSError):
            pass                                    # unreadable file = start from the defaults
    return s


def save_settings(new: dict) -> dict:
    s = load_settings()
    s.update({k: v for k, v in new.items() if k in DEFAULTS})
    s["gateway_host"] = str(s["gateway_host"]).strip()
    s["gateway_ae"], s["local_ae"] = str(s["gateway_ae"]).strip(), str(s["local_ae"]).strip()
    problems = validate(s)
    if problems:
        raise ValueError(" ".join(problems))
    s["gateway_port"], s["local_port"] = int(s["gateway_port"]), int(s["local_port"])
    s["direct_retrieval"], s["viewer_on_disc"] = bool(s["direct_retrieval"]), bool(s["viewer_on_disc"])
    f = home() / "settings.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, f)
    return s


def set_direct_retrieval(on: bool, site: str = "") -> dict:
    """The one setting the settings form cannot change (it needs the support code)."""
    s = load_settings()
    s["direct_retrieval"] = bool(on)
    s["direct_retrieval_site"] = str(site) if on else ""
    f = home() / "settings.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, f)
    return s


def set_security_ok(path: str) -> dict:
    s = load_settings()
    s["security_ok_for"] = str(path or "")
    f = home() / "settings.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, f)
    return s


def set_burner(name: str) -> dict:
    s = load_settings()
    s["burner"] = str(name or "").strip()
    f = home() / "settings.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, f)
    return s


def set_viewer_on_disc(on: bool) -> dict:
    """A switch that must work before the connection settings are filled in."""
    s = load_settings()
    s["viewer_on_disc"] = bool(on)
    f = home() / "settings.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, f)
    return s


# ---------------------------------------------------------------- viewer pack
VIEWER_EXE = "Weasis.exe"


def viewer_dir() -> Path | None:
    """Folder holding the image viewer that goes on discs, or None if it is not installed.

    Looked for beside the program first (how the installer lays it down), then in this
    user's data folder. Set CDTOOL_VIEWER to point somewhere else.
    """
    import sys
    spots = []
    if os.environ.get("CDTOOL_VIEWER"):
        spots.append(Path(os.environ["CDTOOL_VIEWER"]))
    spots.append(Path(sys.executable).resolve().parent / "viewer")
    spots.append(home() / "viewer")
    for p in spots:
        if (p / VIEWER_EXE).is_file():
            return p
    return None


def viewer_bytes() -> int:
    d = viewer_dir()
    return sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) if d else 0


# ---------------------------------------------------------------- activity log
def add_log(action: str, patient: str, detail: str, result: str) -> dict:
    row = {"at": datetime.now().isoformat(timespec="seconds"), "user": getpass.getuser(),
           "action": action, "patient": patient, "detail": detail, "result": result}
    with open(home() / "activity.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def read_log(limit: int = 300) -> list[dict]:
    """Newest first."""
    f = home() / "activity.jsonl"
    if not f.is_file():
        return []
    rows = []
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows[::-1][:limit]
