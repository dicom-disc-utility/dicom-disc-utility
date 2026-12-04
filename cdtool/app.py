"""Desktop front end: a local web UI in its own window (pywebview).

Run:  py -m cdtool.app
Everything the screens do goes through the Api class below, which only
calls the engine modules (ingest, disc, burn, net, store). The only network
use is DICOM to the one gateway named in Connection settings.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import __version__, burn as burner, diag, disc, iso, net, store, support_code, view
from .brand import B, render_ui
from .ingest import IngestResult, ingest

# Direct retrieval is switched on per computer with a code from support: one code per customer site,
# checked on this computer (see support_code.py).

UI = Path(__file__).parent / "ui" / "index.html"


def _date(d: str) -> str:
    return f"{d[6:8]}/{d[4:6]}/{d[0:4]}" if len(d) == 8 and d.isdigit() else ""


def _viewer() -> Path | None:
    """The viewer folder to carry on the disc, or None (not installed, or switched off)."""
    return store.viewer_dir() if store.load_settings()["viewer_on_disc"] else None


def _viewer_bytes() -> int:
    return store.viewer_bytes() if _viewer() else 0


def summarise(result: IngestResult, source: str) -> dict:
    studies = []
    for items in result.studies().values():
        a = items[0]
        studies.append({
            "study_uid": a.study_uid,
            "patient_name": a.patient_name.replace("^", " ").strip(),
            "patient_id": a.patient_id,
            "birth_date": _date(a.birth_date),
            "study_date": _date(a.study_date),
            "description": a.study_desc,
            "accession": a.accession,
            "modality": "/".join(sorted({i.modality for i in items if i.modality})),
            "series": len({i.series_uid for i in items}),
            "images": len(items),
            "bytes": sum(i.size for i in items),
        })
    return {
        "source": Path(source).name,
        "images": len(result.instances),
        "bytes": result.total_bytes,
        "viewer_bytes": _viewer_bytes(),
        "disc_bytes": result.total_bytes + _viewer_bytes(),
        "media": disc.media_for(result.total_bytes + _viewer_bytes()),
        "cd_bytes": disc.CD_BYTES,
        "dvd_bytes": disc.DVD_BYTES,
        "patients": len(result.patients()),
        "studies": studies,
        "skipped": [{"file": f, "reason": r} for f, r in result.skipped],
    }


class Api:
    """Called from the page as window.pywebview.api.<name>(). Always returns a dict."""

    def __init__(self) -> None:
        # Underscore on purpose: the window library exposes every PUBLIC attribute of this object
        # to the page and walks into it. A public "window" made it crawl the whole native window
        # (thousands of properties) at start-up, so the page gave up waiting for the engine.
        self._window = None
        self._result: IngestResult | None = None
        self._stage_root: Path | None = None
        self._stage: Path | None = None
        self._manifest: dict | None = None
        self._iso: Path | None = None        # the one checked disc image; burning and saving both use it
        self._last_tick = 0.0
        self._view: list[dict] = []
        self._burn_stop = threading.Event()  # set by burn_cancel()
        self._burning = False
        self._dirty = False                  # the page says when connection settings are changed but not saved
        self._close_ok = False               # the person has answered the closing question
        self._close_asked = False            # the page confirmed it is showing the closing question
        self._close_tries = 0
        diag.setup()

    # -- helpers ---------------------------------------------------------
    def _ok(self, **kw) -> dict:
        return {"ok": True, **kw}

    def _fail(self, exc: Exception) -> dict:
        return {"ok": False, "error": str(exc) or type(exc).__name__}

    def _dialog(self, kind: str, **kw):
        import webview
        fd = getattr(webview, "FileDialog", None)          # pywebview 6
        const = getattr(fd, kind) if fd else getattr(webview, f"{kind}_DIALOG")
        return self._window.create_file_dialog(const, **kw)

    def _conn(self, form: dict | None = None) -> net.Conn:
        s = dict(store.load_settings(), **{k: v for k, v in (form or {}).items() if k in store.DEFAULTS})
        problems = store.validate(s)
        if problems:
            raise net.NetError("Connection settings are not complete. " + " ".join(problems))
        return net.Conn(str(s["gateway_host"]).strip(), int(s["gateway_port"]), str(s["gateway_ae"]).strip(),
                        str(s["local_ae"]).strip(), int(s["local_port"]))

    def _progress(self, done: int, total: int) -> None:
        """Tell the page how far a transfer has got (at most ~8 times a second)."""
        now = time.monotonic()
        if self._window and (now - self._last_tick > 0.12 or done >= total > 0):
            self._last_tick = now
            try:
                self._window.evaluate_js(f"window.onEngineProgress && window.onEngineProgress({int(done)},{int(total)})")
            except Exception:
                pass

    def reset(self) -> dict:
        if self._result:
            self._result.cleanup()
        if self._stage_root:
            shutil.rmtree(self._stage_root, ignore_errors=True)
        self._result = self._stage_root = self._stage = self._manifest = self._iso = None
        self._view = []
        view.clear()
        return self._ok()

    # -- step 1: source --------------------------------------------------
    def version(self) -> dict:
        return self._ok(version=__version__)

    def pick_zip(self) -> dict:
        got = self._dialog("OPEN", file_types=("Zip files (*.zip)", "All files (*.*)"))
        return self._ok(path=got[0] if got else "")

    def pick_folder(self) -> dict:
        got = self._dialog("FOLDER")
        return self._ok(path=got[0] if got else "")

    def inspect(self, path: str) -> dict:
        try:
            self.reset()
            self._result = ingest(path)
            if not self._result.instances:
                return {"ok": False, "error": "No DICOM images were found in that source.",
                        "skipped": len(self._result.skipped)}
            return self._ok(summary=summarise(self._result, path))
        except Exception as exc:
            return self._fail(exc)

    # -- step 2: build the disc layout ------------------------------------
    def build(self) -> dict:
        try:
            if not self._result:
                raise RuntimeError("Choose a source first")
            self._stage_root = Path(tempfile.mkdtemp(prefix="cdtool_stage_"))
            self._stage = self._stage_root / "disc"
            self._iso = None
            self._manifest = disc.build(self._result, self._stage, viewer=_viewer())
            m = self._manifest
            # One route: the disc image is written and read back here, once. Burning writes this
            # image to the disc; saving copies it. So a burned disc and a saved image are the same.
            out = iso.write_iso(self._stage, self._stage_root / "disc.iso")
            problems = iso.verify_iso(out["path"], m)
            if problems:
                raise RuntimeError("The disc image failed its own check: " + "; ".join(problems[:3]))
            self._iso = Path(out["path"])
            return self._ok(images=m["images"], bytes=out["bytes"], files=len(m["files"]), viewer=m["viewer"],
                            left_out=[{"file": f, "modality": mod, "reason": why}
                                      for f, mod, why in m["left_out"]])
        except Exception as exc:
            return self._fail(exc)

    # -- step 3: burner ---------------------------------------------------
    def drives(self) -> dict:
        try:
            out = []
            for d in burner.list_drives():
                d = dict(d, status=burner.media_status(d["index"]))
                d.pop("id", None)
                if d["status"].get("writer", True):            # leave out drives that cannot write at all
                    out.append(d)
            chosen = store.load_settings()["burner"]
            out.sort(key=lambda d: (d["name"] != chosen if chosen else False, not d["status"].get("ready"),
                                    not d["status"].get("blank"), d["index"]))
            # A warning only: the burn is still allowed, because this check cannot see every security product.
            return self._ok(drives=out, chosen=chosen, security_note=self._security_note())
        except Exception as exc:
            return self._fail(exc)

    def burn(self, index: int = 0) -> dict:
        try:
            if not self._iso:
                raise RuntimeError("Prepare the disc first")
            if self._burning:
                raise RuntimeError("A burn is already running")
            r = self._burn(int(index))
            if r["ok"] and not os.environ.get("CDTOOL_FAKE_BURN"):
                store.set_security_ok(sys.executable)          # a real burn worked, so nothing is blocking this copy
            elif r.get("stopped") == "timeout" and burner.security_block():
                r["error"] += " " + burner.BLOCKED_HELP
            return r
        except Exception as exc:
            return self._fail(exc)

    def _burn(self, index: int) -> dict:
        """Burn in a process of its own, so a write that is refused, stuck or cancelled can be
        ended cleanly and the drive let go, instead of the whole program freezing."""
        report = self._stage_root / "burn_result.txt"
        report.unlink(missing_ok=True)
        self._progress_file = Path(str(report) + ".progress")
        self._progress_file.unlink(missing_ok=True)
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--burn-image", str(self._iso), str(index), str(report)]
            cwd = None
        else:
            cmd = [sys.executable, "-m", "cdtool.start", "--burn-image", str(self._iso), str(index), str(report)]
            cwd = str(Path(__file__).resolve().parents[1])
        size = self._iso.stat().st_size
        diag.log.info("burn process starting: %s", cmd)
        # Slowest sensible burn (about 1x CD speed = 150 KB a second) plus closing the disc, then some.
        limit = float(os.environ.get("CDTOOL_BURN_LIMIT") or (size / 150_000 + 600))
        self._burn_stop.clear()
        self._burning = True
        started = time.monotonic()
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            stopped = ""
            while proc.poll() is None:
                if self._burn_stop.wait(0.4):
                    stopped = "cancelled"
                elif time.monotonic() - started > limit:
                    stopped = "timeout"
                if stopped:
                    if os.name == "nt":                        # the packaged program is two processes deep: end the whole tree
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    else:
                        proc.kill()
                    try:
                        proc.wait(10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    break
            diag.log.info("burn process ended after %.0f s, exit %s, stopped=%s", time.monotonic() - started, proc.returncode, stopped or "no")
            if stopped:
                fake = bool(os.environ.get("CDTOOL_FAKE_BURN"))
                freed = True if fake else burner.release(index)
                what = ("The burn was cancelled." if stopped == "cancelled" else
                        f"The burn did not finish in {int(limit // 60)} minutes and was stopped.")
                drive = (" That disc cannot be used again. The drive has been opened: put in a new blank disc." if freed else
                         " That disc cannot be used again, and the drive is still busy from the stopped burn: unplug "
                         "the burner, wait a few seconds and plug it back in, then put in a new blank disc. The "
                         "program notices the new disc by itself.")
                return {"ok": False, "stopped": stopped, "drive_released": freed,
                        "error": what + drive}
            line = report.read_text(encoding="utf-8").strip() if report.is_file() else ""
            if line.startswith("OK"):
                return self._ok(letter=line[2:].strip())
            reason = line[6:].strip() if line.startswith("FAILED") else "The burn stopped without saying why."
            return {"ok": False, "error": reason}
        finally:
            self._burning = False

    def _security_note(self) -> str:
        if store.load_settings()["security_ok_for"].lower() == sys.executable.lower():
            return ""
        return burner.security_block() or ""

    def security_allowed(self) -> dict:
        """The person says this copy has been allowed in their security software: stop warning about it."""
        try:
            store.set_security_ok(sys.executable)
            return self._ok()
        except Exception as exc:
            return self._fail(exc)

    def open_security(self) -> dict:
        """Open the Windows Security page where a program is allowed to write (ransomware protection)."""
        try:
            os.startfile("windowsdefender://RansomwareProtection")     # noqa: S606 - a fixed Windows settings link
            return self._ok()
        except Exception:
            try:
                os.startfile("windowsdefender:")
                return self._ok()
            except Exception as exc:
                return self._fail(exc)

    def program_path(self) -> dict:
        return self._ok(path=sys.executable)

    def set_burner(self, name: str) -> dict:
        try:
            store.set_burner(str(name or ""))
            return self._ok(name=str(name or ""))
        except Exception as exc:
            return self._fail(exc)

    def burn_progress(self) -> dict:
        """The latest report from the burn process: step, sectors done and total. Empty when there is none."""
        try:
            import json
            f = getattr(self, "_progress_file", None)
            if not (self._burning and f and f.is_file()):
                return self._ok()
            p = json.loads(f.read_text(encoding="utf-8"))
            if time.time() - float(p.get("t", 0)) > 20:        # stale: the reports stopped coming
                return self._ok()
            return self._ok(**{k: p[k] for k in ("step", "done", "total", "elapsed", "remaining") if k in p})
        except Exception:
            return self._ok()

    def burn_cancel(self) -> dict:
        """Stop a burn that is running. The burn call itself then returns with the outcome."""
        self._burn_stop.set()
        return self._ok(running=self._burning)

    def save_iso(self) -> dict:
        """Save the prepared disc as a disc image (.iso) file, then read it back and check it."""
        try:
            if not self._iso or not self._manifest:
                raise RuntimeError("Prepare the disc first")
            name = f"{B['disc_title']} {datetime.now():%Y-%m-%d %H%M}.iso"
            got = self._dialog("SAVE", save_filename=name, file_types=("Disc image (*.iso)",))
            if not got:
                return self._ok(path="")                       # the person closed the chooser
            dest = got if isinstance(got, str) else got[0]
            dest = Path(dest)
            if dest.suffix.lower() != ".iso":
                dest = dest.with_name(dest.name + ".iso")
            part = dest.with_name(dest.name + ".part")
            shutil.copyfile(self._iso, part)
            part.replace(dest)                                 # never a half-written image under the real name
            problems = iso.verify_iso(dest, self._manifest)
            return self._ok(path=str(dest), bytes=dest.stat().st_size, images=self._manifest["images"], problems=problems)
        except Exception as exc:
            return self._fail(exc)

    def eject(self, index: int = 0) -> dict:
        try:
            burner.eject(int(index))
            return self._ok()
        except Exception as exc:
            return self._fail(exc)

    # -- step 4: verify ---------------------------------------------------
    def verify(self, disc_path: str, index: int = 0) -> dict:
        """Read the burned disc back and compare every file. Waits for Windows to show the new disc
        first; if it never does, opens the drive once so the person can push the tray back in."""
        try:
            if not self._manifest:
                raise RuntimeError("Nothing to verify against")
            root = Path(disc_path)
            want = self._manifest["files"].get("DICOMDIR")

            def shown() -> bool:
                try:
                    return (root / "DICOMDIR").is_file() and disc._sha256(root / "DICOMDIR") == want
                except OSError:
                    return False

            def wait(seconds: float) -> bool:
                end = time.monotonic() + seconds
                while True:
                    if shown():
                        return True
                    if time.monotonic() >= end:
                        return False
                    time.sleep(1.5)

            opened = False
            if not wait(float(os.environ.get("CDTOOL_VERIFY_WAIT") or 30)):
                if not os.environ.get("CDTOOL_FAKE_BURN"):
                    try:
                        burner.eject(int(index))                # Windows has not noticed the new disc: reload it
                        opened = True
                    except Exception:
                        pass
                if not wait(float(os.environ.get("CDTOOL_VERIFY_WAIT2") or 150)):
                    return {"ok": False, "not_seen": True, "opened": opened,
                            "error": ("The burn finished, but Windows is not showing the new disc yet, so it has not "
                                      "been checked. Push the drive tray in (or take the disc out and put it back), "
                                      "wait a few seconds, then choose Check the disc again.")}
            last = None
            for _ in range(3):                                  # a disc that has only just appeared can fail a read once
                try:
                    problems = disc.verify(root, self._manifest)
                    return self._ok(problems=problems, files=len(self._manifest["files"]),
                                    images=self._manifest["images"], opened=opened)
                except OSError as exc:
                    last = exc
                    time.sleep(4)
            return {"ok": False, "error": ("The disc could not be read back just now, so it has not been checked "
                                           f"({type(last).__name__}). Choose Check the disc again.")}
        except Exception as exc:
            return self._fail(exc)


    # -- basic image viewer (pictures made in memory from the files in hand) --
    def view_open(self, study_uids: list) -> dict:
        try:
            if not self._result:
                raise RuntimeError("There are no images in hand to view yet")
            self._view = view.series_list(self._result, [str(u) for u in study_uids])
            if not self._view:
                raise RuntimeError("Those images are not on this computer yet, so they cannot be viewed")
            return self._ok(series=[{k: s[k] for k in ("study_uid", "name", "modality", "count")} for s in self._view])
        except Exception as exc:
            return self._fail(exc)

    def view_image(self, series: int, index: int, thumb: bool = False) -> dict:
        try:
            path, frame = self._view[int(series)]["frames"][int(index)]
            return self._ok(**view.render(path, frame, box=160 if thumb else 768))
        except Exception as exc:
            return self._fail(exc)

    # -- settings, activity log ---------------------------------------------
    def settings_get(self) -> dict:
        return self._ok(settings=store.load_settings(), viewer_available=store.viewer_dir() is not None,
                        viewer_bytes=store.viewer_bytes())

    def set_viewer_on_disc(self, on: bool) -> dict:
        try:
            store.set_viewer_on_disc(bool(on))
            return self._ok(on=bool(on))
        except Exception as exc:
            return self._fail(exc)

    def settings_save(self, form: dict) -> dict:
        try:
            form = {k: v for k, v in (form or {}).items() if k not in ("direct_retrieval", "direct_retrieval_site", "viewer_on_disc", "burner", "security_ok_for")}   # each has its own switch
            return self._ok(settings=store.save_settings(form))
        except Exception as exc:
            return self._fail(exc)

    def test_connection(self, form: dict | None = None) -> dict:
        try:
            conn = self._conn(form)
            net.echo(conn)
            return self._ok(message=f"The gateway answered ({conn.where()})")
        except Exception as exc:
            return self._fail(exc)

    def set_direct_retrieval(self, on: bool, code: str = "") -> dict:
        try:
            if on and not support_code.available():
                return {"ok": False, "error": "This copy of the program was built without a support code key, so "
                                              "direct retrieval cannot be switched on. Ask for a copy from your support team."}
            site = support_code.check(code) if on else ""
            if on and not site:
                return {"ok": False, "error": f"That code was not recognised. Check it with {B['support']}."}
            store.set_direct_retrieval(bool(on), site or "")
            store.add_log("Settings", "-", f"Direct retrieval turned on on this computer with the code issued for {site}" if on
                          else "Direct retrieval turned off on this computer", "Changed")
            return self._ok(on=bool(on), site=site or "")
        except Exception as exc:
            return self._fail(exc)

    # -- closing the program with unsaved connection settings -----------------
    def settings_dirty(self, on: bool) -> dict:
        self._dirty = bool(on)
        return self._ok()

    def close_asked(self) -> dict:
        self._close_asked = True
        return self._ok()

    def close_now(self) -> dict:
        self._close_ok = True
        threading.Thread(target=self._window.destroy, daemon=True).start()
        return self._ok()

    def _on_closing(self):
        """Window is about to close. False cancels it, so the page can ask about unsaved settings first."""
        if not self._dirty or self._close_ok:
            return True
        self._close_tries += 1
        if self._close_tries > 1 and not self._close_asked:
            return True                      # the page never showed the question: never trap the person in the program
        self._close_asked = False

        def ask():
            try:
                self._window.evaluate_js("window.askClose && window.askClose()")
            except Exception:
                self._close_tries = 99
        threading.Thread(target=ask, daemon=True).start()
        return False

    # -- diagnostic log and the support file -------------------------------------
    def diag_ui(self, text: str) -> dict:
        diag.log.info("screen: %s", str(text)[:300])
        return self._ok()

    def diag_js(self, message: str, where: str = "") -> dict:
        diag.log.error("screen error: %s at %s", str(message)[:500], str(where)[:200])
        return self._ok()

    def support_export(self) -> dict:
        """Save the last 24 hours of records as one locked .zip for the support team."""
        try:
            name = f"{B['product']} support file {platform.node()} {datetime.now():%Y-%m-%d %H%M}.zip"
            got = self._dialog("SAVE", save_filename=name, file_types=("Support file (*.zip)",))
            if not got:
                return {"ok": False, "cancelled": True}
            dest = Path(got if isinstance(got, str) else got[0])
            if dest.suffix.lower() != ".zip":
                dest = dest.with_name(dest.name + ".zip")
            try:
                drives = burner.list_drives()
            except Exception as exc:
                drives = f"could not list: {exc}"
            about = {"version": __version__, "made": datetime.now().isoformat(timespec="seconds"),
                     "computer": platform.node(), "windows": platform.platform(), "python": platform.python_version(),
                     "packaged": bool(getattr(sys, "frozen", False)), "program": sys.executable,
                     "viewer_pack": str(store.viewer_dir() or ""), "drives": drives, "settings": store.load_settings()}
            r = diag.export(dest, about)
            store.add_log("Support", "-", f"Support file saved: {dest.name} (last 24 hours, locked for {B['support']})", "Saved")
            return self._ok(path=r["path"], name=dest.name, bytes=r["bytes"])
        except Exception as exc:
            return self._fail(exc)

    def log_add(self, action: str, patient: str, detail: str, result: str) -> dict:
        try:
            store.add_log(str(action), str(patient), str(detail), str(result))
            return self._ok()
        except Exception as exc:
            return self._fail(exc)

    def log_list(self) -> dict:
        try:
            rows = []
            for r in store.read_log():
                try:
                    t = datetime.fromisoformat(r["at"]).strftime("%d/%m/%Y %H:%M")
                except (KeyError, ValueError):
                    t = ""
                rows.append({"t": t, "action": r.get("action", ""), "patient": r.get("patient", ""),
                             "detail": r.get("detail", ""), "result": r.get("result", ""), "user": r.get("user", "")})
            return self._ok(rows=rows)
        except Exception as exc:
            return self._fail(exc)

    # -- direct retrieval (hidden fallback): search, then C-MOVE to this PC ----
    def search(self, q: dict) -> dict:
        try:
            if not store.load_settings()["direct_retrieval"]:
                raise net.NetError("Direct retrieval is not switched on for this computer.")
            today = date.today()
            span = {"Today": 0, "Last 7 days": 7, "Last 12 months": 365}.get(str(q.get("date", "")))
            when = "" if span is None else f"{(today - timedelta(days=span)):%Y%m%d}-{today:%Y%m%d}"
            found = net.find_studies(self._conn(), name=str(q.get("name", "")), patient_id=str(q.get("patient_id", "")),
                                     accession=str(q.get("accession", "")), study_date=when)
            for s in found:
                s["birth_date"], s["study_date"], s["bytes"] = _date(s["birth_date"]), _date(s["study_date"]), 0
            found.sort(key=lambda s: (s["patient_name"], s["study_date"][6:] + s["study_date"][3:5] + s["study_date"][:2]), reverse=True)
            return self._ok(studies=found)
        except Exception as exc:
            return self._fail(exc)

    def retrieve(self, study_uids: list, expected: int = 0) -> dict:
        try:
            if not store.load_settings()["direct_retrieval"]:
                raise net.NetError("Direct retrieval is not switched on for this computer.")
            self.reset()
            work = Path(tempfile.mkdtemp(prefix="cdtool_"))
            try:
                r = net.retrieve(self._conn(), [str(u) for u in study_uids], work,
                                 on_progress=self._progress, expected=int(expected or 0))
                self._result = ingest(work)
            except Exception:
                shutil.rmtree(work, ignore_errors=True)
                raise
            self._result.work_dir = work                       # wiped by reset() like an unpacked zip
            if not self._result.instances:
                self.reset()
                raise net.NetError(" ".join(r["problems"]) or "Nothing was received from the gateway.")
            summary = summarise(self._result, f"{B['remote']} search")
            summary["source"] = f"{B['remote']} search"
            warnings = list(r["problems"])
            if r["failed"]:
                warnings.append(f"The gateway reported {r['failed']} image(s) it could not send.")
            return self._ok(summary=summary, warnings=warnings)
        except Exception as exc:
            return self._fail(exc)

    # -- import: find the patient, send with corrections ----------------------
    def find_patients(self, name: str = "", birth_date: str = "") -> dict:
        try:
            if not store.load_settings()["direct_retrieval"]:
                raise net.NetError(f"Looking patients up in {B['remote']} is not switched on for this computer.")
            name, dob = str(name or "").strip(), net.to_da(str(birth_date or ""))
            if not name:
                raise net.NetError("Enter the patient's name to search.")
            out = []
            for p in net.find_patients(self._conn(), name=name):
                same_name = p["name"].upper() == name.upper()
                same_dob = bool(dob) and p["birth_date"] == dob
                if same_name and same_dob:
                    match, tone = "Name and date of birth", "ok"
                elif same_dob:
                    match, tone = "Date of birth, similar name", "warn"
                elif same_name:
                    match, tone = "Name only - date of birth differs", "warn"
                else:
                    match, tone = "Similar name only", "warn"
                out.append({"name": p["name"], "name_raw": p["name_raw"], "id": p["id"], "dob": _date(p["birth_date"]),
                            "match": match, "tone": tone, "studies": p["studies"]})
            out.sort(key=lambda p: p["tone"] != "ok")
            return self._ok(patients=out)
        except Exception as exc:
            return self._fail(exc)

    def send(self, job: dict) -> dict:
        """job = {studies:[uid], patient_id, patient_name, birth_date, accessions:{uid: acc}}"""
        try:
            if not self._result:
                raise RuntimeError("Read a disc first")
            wanted = {str(u) for u in job.get("studies", [])}
            acc = {str(k): str(v or "") for k, v in (job.get("accessions") or {}).items()}
            base = {"PatientID": str(job.get("patient_id", "")).strip(),
                    "PatientName": str(job.get("patient_name", "")).strip(),
                    "PatientBirthDate": net.to_da(str(job.get("birth_date", "")))}
            if not base["PatientID"]:
                raise RuntimeError("A patient ID is needed before sending")
            files = [(i.path, dict(base, AccessionNumber=acc.get(i.study_uid, "")))
                     for i in self._result.instances if i.study_uid in wanted]
            conn = self._conn()
            r = net.send(conn, files, on_progress=self._progress)
            return self._ok(sent=r["sent"], changed=r["changed"],
                            route={"workstation": conn.local_ae, "gateway": conn.gateway_ae,
                                   "address": f"{conn.host}:{conn.port}"},
                            failed=[{"file": f, "reason": why} for f, why in r["failed"]])
        except Exception as exc:
            return self._fail(exc)


diag.trace_api(Api)


def main() -> None:
    import webview
    api = Api()
    width, height = 1200, 900                 # tall enough that no page needs a scroll bar when it opens
    try:
        screen = webview.screens[0]
        width, height = min(width, max(980, screen.width - 40)), min(height, max(660, screen.height - 80))
    except Exception:
        pass
    api._window = webview.create_window(
        B["product"], render_ui().as_uri(), js_api=api,
        width=width, height=height, min_size=(980, 660), background_color="#131117")
    api._window.events.closing += api._on_closing
    try:
        webview.start()
    finally:
        api.reset()                       # wipe temp copies of patient images


if __name__ == "__main__":
    main()
