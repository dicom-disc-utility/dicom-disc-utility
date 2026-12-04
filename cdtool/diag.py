"""Diagnostic log and the export for the support team.

Always on. Everything the program does is written here at debug level: start-up, every screen action and
call into the engine, reading discs, building and checking disc images, burning, and every DICOM
conversation (who connected to whom, what was offered and accepted, the result of each image sent or
received, every error). It is kept for 24 hours on this computer - one file per hour in the 'logs' folder
beside the settings - and older files are deleted by the program itself.

It carries patient IDs, accession numbers and study/image UIDs, so studies can be traced. Patient names,
dates of birth and other personal details are blanked out before anything is written.
Image data is never written to it. It leaves the computer only inside an export made with export() below, which is
locked with the support team's public key: only the matching private key, kept by Support and itself
protected by a password, can open it (tools/support_exports.py).
"""
from __future__ import annotations

import base64
import functools
import hashlib
import io
import json
import logging
import logging.handlers
import os
import platform
import re
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__, store

KEEP_HOURS = 24
FORMAT = "DDU-SUPPORT-1"
FORMATS = (FORMAT, "SDU-SUPPORT-1")          # the second: files made before the program was renamed
log = logging.getLogger("cdtool")
_lock = threading.Lock()
_ready = False


def folder() -> Path:
    p = store.home() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def prune(now: float | None = None) -> int:
    """Delete log files older than 24 hours. Returns how many went."""
    cutoff = (now or time.time()) - KEEP_HOURS * 3600
    gone = 0
    for f in folder().glob("*.log*"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
                gone += 1
        except OSError:
            pass
    return gone


# ---------------------------------------------------------------- personal details kept out of the log
# Kept (for tracing): patient ID, accession number, UIDs. Blanked: names, date of birth, other names,
# address, phone, mother's birth name - wherever they appear: our own lines, the screens' calls and answers,
# and the DICOM library's dumps of what was searched for or received.
HIDDEN = "<hidden>"
_TAGS = r"0010,0010|0010,0030|0010,1001|0010,1005|0010,1040|0010,1060|0010,2154|0010,0032"
_KEYS = (r"patient_name|patient_name_raw|name|name_raw|birth_date|dob|PatientName|PatientBirthDate|"
         r"PatientBirthTime|OtherPatientNames|PatientBirthName|PatientAddress|PatientTelephoneNumbers|"
         r"PatientMotherBirthName|patient")
_RULES = [
    (re.compile(r"(\((?:" + _TAGS + r")\)\s+\w\w\s+)\[[^\]]*\]", re.I), r"\1[" + HIDDEN + "]"),       # dataset dumps
    (re.compile(r'("(?:' + _KEYS + r')"\s*:\s*)"(?:[^"\\]|\\.)*"'), r'\1"' + HIDDEN + '"'),             # JSON-style
    (re.compile(r"('(?:" + _KEYS + r")'\s*:\s*)'(?:[^'\\]|\\.)*'"), r"\1'" + HIDDEN + "'"),             # dict-style
    (re.compile(r"((?:PatientName|PatientBirthDate|Patient's Name|Patient's Birth Date)\s*[=:]\s*)\S[^,;|]*"),
     r"\1" + HIDDEN),
]


def scrub(text: str) -> str:
    for rx, rep in _RULES:
        text = rx.sub(rep, text)
    return text


class _Scrub(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            if record.exc_info and not record.exc_text:
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            record.msg, record.args = scrub(msg), None
            if record.exc_text:
                record.exc_text = scrub(record.exc_text)
        except Exception:
            pass
        return True


def setup(name: str = "program") -> logging.Logger:
    """Start writing the diagnostic log. Safe to call more than once."""
    global _ready
    with _lock:
        if _ready:
            return log
        gone = prune()
        h = logging.handlers.TimedRotatingFileHandler(folder() / f"{name}.log", when="H", interval=1,
                                                      backupCount=KEEP_HOURS, encoding="utf-8", delay=True)
        h.addFilter(_Scrub())
        h.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(process)d %(threadName)s %(levelname)s "
                                         "%(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
        root = logging.getLogger()
        root.addHandler(h)
        root.setLevel(logging.DEBUG)
        for noisy in ("pydicom", "PIL", "comtypes", "urllib3", "asyncio", "clr_loader", "pythonnet"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        logging.getLogger("pywebview").setLevel(logging.INFO)
        logging.getLogger("pynetdicom").setLevel(logging.DEBUG)    # the whole DICOM conversation

        def on_crash(kind, exc, tb):
            log.critical("unhandled %s", kind, exc_info=(type(exc), exc, tb))
        prev = sys.excepthook
        sys.excepthook = lambda t, e, tb: (on_crash("error", e, tb), prev(t, e, tb))
        threading.excepthook = lambda a: on_crash(f"error in thread {a.thread.name if a.thread else '?'}",
                                                  a.exc_value, a.exc_traceback)
        _ready = True
    log.info("== %s started: version %s | %s | Python %s | packaged=%s | %s | user %s | computer %s | "
             "%d old log file(s) removed", name, __version__, platform.platform(), platform.python_version(),
             bool(getattr(sys, "frozen", False)), sys.executable, _user(), platform.node(), gone)
    return log


def _user() -> str:
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        return "?"


# ---------------------------------------------------------------- tracing the screens' calls
# calls whose arguments are personal details passed one by one (no field names to blank by)
BLANK_ARGS = {"log_add", "find_patients"}
QUIET = {"drives", "view_image", "log_list", "version", "settings_dirty", "close_asked", "program_path",
         "diag_ui", "diag_js", "settings_get", "burn_progress"}          # called often: logged only when they fail


def _brief(v, depth: int = 0):
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    if isinstance(v, str):
        return v if len(v) <= 160 else f"<text {len(v)} chars>"
    if isinstance(v, dict) and depth < 2:
        return {k: _brief(x, depth + 1) for k, x in list(v.items())[:30]}
    if isinstance(v, (list, tuple)) and depth < 2:
        return [_brief(x, depth + 1) for x in v[:12]] + ([f"... {len(v)} in all"] if len(v) > 12 else [])
    return f"<{type(v).__name__}{' ' + str(len(v)) if hasattr(v, '__len__') else ''}>"


def _text(v) -> str:
    s = json.dumps(_brief(v), ensure_ascii=False, default=str)
    return s if len(s) <= 1500 else s[:1500] + "..."


def traced(fn):
    name = fn.__name__

    @functools.wraps(fn)
    def run(*a, **k):
        t0 = time.monotonic()
        try:
            r = fn(*a, **k)
        except Exception:
            log.exception("screen call %s raised", name)
            raise
        bad = isinstance(r, dict) and r.get("ok") is False and not r.get("cancelled")
        if name not in QUIET or bad:
            args = ["<hidden>"] * len(a[1:]) if name in BLANK_ARGS else list(a[1:]) + ([k] if k else [])
            if name == "log_add" and len(a) >= 5:
                args = [a[1], "<hidden>", "<hidden>", a[4]]          # what was done and its result; who and how, hidden
            log.log(logging.WARNING if bad else logging.INFO, "screen call %s %s -> %s (%.0f ms)", name,
                    _text(args), _text(r), (time.monotonic() - t0) * 1000)
        return r
    return run


def trace_api(cls):
    """Wrap every public method of the screens' Api so each call, its answer and its time are logged."""
    for n, f in list(vars(cls).items()):
        if callable(f) and not n.startswith("_"):
            setattr(cls, n, traced(f))
    return cls


# ---------------------------------------------------------------- export for Support
def public_key_path() -> Path:
    return Path(os.environ.get("CDTOOL_SUPPORT_KEY") or Path(__file__).resolve().parent / "keys" / "support_key.pub")


def _public_key():
    from cryptography.hazmat.primitives import serialization
    p = public_key_path()
    if not p.is_file():
        from .brand import B
        raise RuntimeError(f"This copy of the program was built without the support team's key, so it cannot "
                           f"make a support file. Ask {B['support']} for an up-to-date copy.")
    key = serialization.load_pem_public_key(p.read_bytes())
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return key, hashlib.sha256(der).hexdigest()[:16]


README = """This file is for {{support}}.

It holds the last 24 hours of records from {{product}} on one computer, so the support team can see what
the program did. It is locked: only the support team can open it. Opening it here will show only this
note and two files that cannot be read. Send this whole .zip file to {{support}} as it is.
"""


def export(dest: str | Path, about: dict) -> dict:
    """Write the locked support file to dest (.zip). Returns {"path", "bytes", "files"}."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    pub, key_id = _public_key()
    for h in logging.getLogger().handlers:
        try:
            h.flush()
        except Exception:
            pass
    inner = io.BytesIO()
    names = []
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder().glob("*.log*")):
            try:
                z.writestr(f"logs/{f.name}", f.read_bytes())
                names.append(f"logs/{f.name}")
            except OSError as exc:
                log.warning("export: could not read %s: %s", f.name, exc)
        for n in ("activity.jsonl", "settings.json"):
            f = store.home() / n
            if f.is_file():
                z.writestr(n, f.read_bytes())
                names.append(n)
        z.writestr("about.json", json.dumps(about, indent=2, ensure_ascii=False, default=str))
        names.append("about.json")
    data = inner.getvalue()
    aes = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    sealed = AESGCM(aes).encrypt(nonce, data, FORMAT.encode())
    wrapped = pub.encrypt(aes, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    header = {"format": FORMAT, "key_id": key_id, "made": datetime.now().isoformat(timespec="seconds"),
              "version": __version__, "computer": platform.node(),
              "wrapped_key": base64.b64encode(wrapped).decode(), "nonce": base64.b64encode(nonce).decode()}
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as z:
        from .brand import fill
        z.writestr("README.txt", fill(README))
        z.writestr("support_data.json", json.dumps(header, indent=2))
        z.writestr("support_data.enc", sealed)
    part.replace(dest)
    log.info("support export written: %s (%d bytes, %d files inside, key %s)", dest, dest.stat().st_size, len(names), key_id)
    return {"path": str(dest), "bytes": dest.stat().st_size, "files": len(names)}


def open_export(src: str | Path, private_key_pem: bytes, password: str) -> bytes:
    """Support side only: the inner zip from a support file. Raises ValueError on a wrong key or password."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    with zipfile.ZipFile(src) as z:
        header = json.loads(z.read("support_data.json"))
        sealed = z.read("support_data.enc")
    if header.get("format") not in FORMATS:
        raise ValueError("This is not a support file from this program.")
    try:
        key = serialization.load_pem_private_key(private_key_pem, password.encode())
    except (ValueError, TypeError) as exc:
        raise ValueError("The password is wrong for this key.") from exc
    try:
        aes = key.decrypt(base64.b64decode(header["wrapped_key"]),
                          padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
        return AESGCM(aes).decrypt(base64.b64decode(header["nonce"]), sealed, header["format"].encode())
    except Exception as exc:
        raise ValueError(f"This file was locked with a different key ({header.get('key_id')}).") from exc
