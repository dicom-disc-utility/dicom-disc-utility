"""Burn a staging folder to disc with the burning API built into Windows (IMAPI2).

Windows only. Needs pywin32. NOT YET PROVEN ON A REAL BURNER - phase 1 test.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger("cdtool.burn")
FS_ISO9660 = 1
FS_JOLIET = 2


def _com():
    if sys.platform != "win32":
        raise RuntimeError("Burning only works on Windows")
    try:
        import pythoncom
        import win32com.client as wc
    except ImportError as exc:
        raise RuntimeError("pywin32 is not installed (pip install pywin32)") from exc
    pythoncom.CoInitialize()
    return wc


E_ACCESSDENIED = -2147024891            # 0x80070005


def _why(exc: Exception) -> str:
    """Turn a Windows burning error into something a person can act on."""
    codes = [getattr(exc, "hresult", None)]
    info = getattr(exc, "excepinfo", None)
    if info and len(info) > 5:
        codes.append(info[5])
    if E_ACCESSDENIED in codes:
        return ("Windows refused this program access to the disc burner (access denied). On a "
                "managed computer this is usually a policy that blocks writing to CD/DVD - ask IT.")
    return f"Windows could not open the disc burner ({exc})"


def _recorder(wc, master, index: int):
    rec = wc.Dispatch("IMAPI2.MsftDiscRecorder2")
    try:
        rec.InitializeDiscRecorder(master.Item(index))
    except Exception as exc:
        raise RuntimeError(_why(exc)) from exc
    return rec


def list_drives() -> list[dict]:
    """Every optical recorder Windows can see. A drive Windows will not let us open
    is still listed, with an "error" saying why, instead of stopping the whole list."""
    wc = _com()
    master = wc.Dispatch("IMAPI2.MsftDiscMaster2")
    drives = []
    for i in range(master.Count):
        try:
            rec = _recorder(wc, master, i)
            drives.append({
                "index": i,
                "id": master.Item(i),
                "name": f"{rec.VendorId.strip()} {rec.ProductId.strip()}",
                "letters": [str(v) for v in rec.VolumePathNames],
            })
        except RuntimeError as exc:
            drives.append({"index": i, "id": master.Item(i), "name": "Disc drive", "letters": [], "error": str(exc)})
    return drives


def media_status(index: int = 0) -> dict:
    """Is there a blank, writable disc in the drive, and how big is it?"""
    wc = _com()
    master = wc.Dispatch("IMAPI2.MsftDiscMaster2")
    try:
        rec = _recorder(wc, master, index)
    except RuntimeError as exc:
        return {"ready": False, "blocked": True, "reason": str(exc)}
    fmt = wc.Dispatch("IMAPI2.MsftDiscFormat2Data")
    try:
        if not fmt.IsRecorderSupported(rec):
            raise RuntimeError("not a writer")
        fmt.Recorder = rec
    except Exception:
        # A read-only drive, or a disc image opened in Windows (it shows up as a drive): not a burner.
        return {"ready": False, "writer": False, "reason": "this drive cannot write discs"}
    fmt.ClientName = "CDTool"
    try:
        if not fmt.IsCurrentMediaSupported(rec):
            return {"ready": False, "reason": "no writable disc in the drive"}
        try:
            speed = int(fmt.CurrentWriteSpeed)           # sectors (2048 bytes) a second, for the time estimate
        except Exception:
            speed = 0
        return {
            "ready": True,
            "blank": bool(fmt.MediaHeuristicallyBlank),
            "free_bytes": int(fmt.FreeSectorsOnMedia) * 2048,
            "total_bytes": int(fmt.TotalSectorsOnMedia) * 2048,
            "write_bytes_per_sec": speed * 2048,
        }
    except Exception:
        return {"ready": False, "reason": "the disc in the drive could not be read"}


def burn(folder: str | Path, index: int = 0, label: str = "DICOM") -> str:
    """Burn the folder as a closed (finalised) data disc. Returns the drive letter."""
    folder = Path(folder).resolve()
    if not (folder / "DICOMDIR").is_file():
        raise ValueError(f"{folder} has no DICOMDIR - build the disc layout first")
    wc = _com()
    master = wc.Dispatch("IMAPI2.MsftDiscMaster2")
    if master.Count == 0:
        raise RuntimeError("No disc burner found")
    rec = _recorder(wc, master, index)

    fmt = wc.Dispatch("IMAPI2.MsftDiscFormat2Data")
    fmt.Recorder = rec
    fmt.ClientName = "CDTool"
    fmt.ForceMediaToBeClosed = True          # finalise: readable everywhere, no appending
    if not fmt.IsCurrentMediaSupported(rec):
        raise RuntimeError("No writable disc in the drive")
    if not fmt.MediaHeuristicallyBlank:
        raise RuntimeError("The disc is not blank")

    image = wc.Dispatch("IMAPI2FS.MsftFileSystemImage")
    image.ChooseImageDefaults(rec)
    image.FileSystemsToCreate = FS_ISO9660 | FS_JOLIET
    image.VolumeName = label[:16].upper()
    image.Root.AddTree(str(folder), False)   # False = folder contents at the disc root
    stream = image.CreateResultImage().ImageStream

    fmt.Write(stream)                        # blocks until the burn finishes
    try:
        rec.EjectMedia()                     # eject + reload so Windows re-reads the disc
        rec.CloseTray()
    except Exception:
        pass
    letters = [str(v) for v in rec.VolumePathNames]
    return letters[0] if letters else ""


def _stream_on_file(path: Path):
    """A Windows read-only stream over a file, as the burning service wants it."""
    import ctypes
    import pythoncom
    ptr = ctypes.c_void_p()
    STGM_READ_SHARE_DENY_WRITE = 0x20
    hr = ctypes.windll.shlwapi.SHCreateStreamOnFileW(ctypes.c_wchar_p(str(path)), STGM_READ_SHARE_DENY_WRITE, ctypes.byref(ptr))
    if hr != 0 or not ptr.value:
        raise RuntimeError(f"Windows could not open the disc image for burning (0x{hr & 0xFFFFFFFF:08X})")
    return pythoncom.ObjectFromAddress(ptr.value, pythoncom.IID_IStream)


# ---------------------------------------------------------------------------
# True progress. Windows reports each step of a burn (getting ready, writing, closing the disc) and how
# many sectors are written. The burn process writes the latest report to a small file beside its result
# file; the program reads it to draw the ring. If the reports never arrive, the program keeps its estimate.
# ---------------------------------------------------------------------------
ACTIONS = {0: "ready", 1: "ready", 2: "ready", 3: "ready", 4: "writing", 5: "closing", 6: "done", 7: "checking"}


def write_progress(path: str | Path | None, **data) -> None:
    if not path:
        return
    import json
    import os
    import time
    try:
        p = Path(path)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(dict(data, t=time.time())), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def _events_class(progress: str | Path | None):
    seen = {"last": None}

    class _Events:
        def OnUpdate(self, obj, args):
            try:
                import win32com.client as wc
                a = wc.Dispatch(args)
                act = int(a.CurrentAction)
                start, total, last = int(a.StartLba), int(a.SectorCount), int(a.LastWrittenLba)
                done = max(0, min(total, last - start)) if act >= 4 else 0
                write_progress(progress, step=ACTIONS.get(act, "writing"), action=act, done=done, total=total,
                               elapsed=int(a.ElapsedTime), remaining=int(a.RemainingTime))
                if act != seen["last"]:
                    seen["last"] = act
                    log.info("burn progress: step %s (%d), %d of %d sectors", ACTIONS.get(act, act), act, done, total)
            except Exception as exc:
                log.debug("burn progress report not read: %s", exc)
    return _Events


def burn_image(image: str | Path, index: int = 0, progress: str | Path | None = None) -> str:
    """Burn a disc image (.iso) as a closed (finalised) disc. Returns the drive letter.

    The image is the one already written and checked, so a burned disc and a saved image
    are the same thing. NOT YET PROVEN ON A REAL BURNER.
    """
    image = Path(image).resolve()
    size = image.stat().st_size
    if size == 0 or size % 2048:
        raise ValueError("That file is not a whole disc image")
    wc = _com()
    master = wc.Dispatch("IMAPI2.MsftDiscMaster2")
    if master.Count == 0:
        raise RuntimeError("No disc burner found")
    rec = _recorder(wc, master, index)
    log.info("burn: image %s (%d bytes) on drive %d %s %s", image, size, index, rec.VendorId.strip(), rec.ProductId.strip())
    try:
        fmt = wc.DispatchWithEvents("IMAPI2.MsftDiscFormat2Data", _events_class(progress))
    except Exception as exc:                 # no progress reports: the burn itself is unaffected
        log.warning("burn: progress reports not available (%s) - the program shows its estimate", exc)
        fmt = wc.Dispatch("IMAPI2.MsftDiscFormat2Data")
    fmt.Recorder = rec
    fmt.ClientName = "CDTool"
    fmt.ForceMediaToBeClosed = True          # finalise: readable everywhere, no appending
    if not fmt.IsCurrentMediaSupported(rec):
        raise RuntimeError("No writable disc in the drive")
    if not fmt.MediaHeuristicallyBlank:
        raise RuntimeError("The disc is not blank")
    free = int(fmt.FreeSectorsOnMedia) * 2048
    if size > free:
        raise RuntimeError(f"The disc is too small: {size // 1_000_000} MB needed, {free // 1_000_000} MB free")
    log.info("burn: media type %s, blank=%s, %d bytes free - writing", fmt.CurrentPhysicalMediaType,
             fmt.MediaHeuristicallyBlank, free)
    fmt.Write(_stream_on_file(image))        # blocks until the burn finishes
    log.info("burn: write finished")
    # No eject here. Many drives (laptop-style trays) cannot pull the tray back in, and the first real
    # burn showed the read-back check starting while the tray was on its way out. The check that
    # follows waits for Windows to show the new disc, and only opens the drive if it never does.
    letters = [str(v) for v in rec.VolumePathNames]
    return letters[0] if letters else ""


# ---------------------------------------------------------------------------
# Burning runs in a process of its own (see app.Api.burn). If the write is refused,
# never comes back, or the person cancels, the program ends that process and then
# tries to let go of the drive, instead of freezing with the disc spinning.
# ---------------------------------------------------------------------------
_CFA_KEYS = (r"SOFTWARE\Policies\Microsoft\Windows Defender\Windows Defender Exploit Guard\Controlled Folder Access",
             r"SOFTWARE\Microsoft\Windows Defender\Windows Defender Exploit Guard\Controlled Folder Access")
SECURITY_BLOCK = ("Windows security may stop this burn: 'Controlled folder access' is on and this program "
                  "is not on its allowed list. You can still try. Saving a disc image is not affected.")
SECURITY_MAYBE = ("Windows 'Controlled folder access' is switched on. It blocks programs it has not been told to "
                  "allow from writing to discs, and this program cannot see whether it is on that list. If it "
                  "has been allowed, carry on. Saving a disc image is not affected.")
BLOCKED_HELP = ("Security software stopped this program writing to the disc. In Windows Security this is "
                "'Controlled folder access' (Virus & threat protection > Ransomware protection > Allow an app); "
                "other antivirus products have a similar setting. Allow this program there or ask IT, "
                "then try again with a new blank disc.")


def security_block(program: str | None = None) -> str | None:
    """A plain reason why Windows security will refuse a burn by this program, or None.

    Reads the 'Controlled folder access' switch and its allowed-programs list. When they
    cannot be read the answer is None (not known), and the burn itself reports a refusal.
    """
    if sys.platform != "win32":
        return None
    import winreg
    program = (program or sys.executable).lower()
    on, allowed, readable = False, set(), False
    for key in _CFA_KEYS:
        for view in (winreg.KEY_WOW64_64KEY,):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as k:
                    try:
                        on = on or int(winreg.QueryValueEx(k, "EnableControlledFolderAccess")[0]) == 1
                    except OSError:
                        pass
                    try:
                        with winreg.OpenKey(k, "AllowedApplications") as apps:
                            readable = True
                            i = 0
                            while True:
                                try:
                                    allowed.add(str(winreg.EnumValue(apps, i)[0]).lower())
                                except OSError:
                                    break
                                i += 1
                    except OSError:
                        pass
            except OSError:
                continue
    if not on or program in allowed:
        return None
    # Windows normally hides the allowed list from ordinary users, so "not allowed" often cannot be told
    # from "allowed". Say only what is known.
    return SECURITY_BLOCK if readable else SECURITY_MAYBE


def release(index: int = 0, tries: int = 8, wait: float = 2.0) -> bool:
    """After a burn that was stopped: ask the drive to stop and open. True if it answered."""
    import time
    for _ in range(tries):
        try:
            eject(index)
            return True
        except Exception:
            time.sleep(wait)
    return False


def burn_worker(image: str, index: int, report: str) -> int:
    """The burn process. Writes one line to the report file: 'OK <drive letter>' or 'FAILED <reason>'."""
    import os
    import time
    fake = os.environ.get("CDTOOL_FAKE_BURN")           # tests only: ok / refused / hang - never touches a drive
    try:
        progress = str(report) + ".progress"
        if fake == "hang":
            time.sleep(3600)
        if fake == "slow":                                  # tests: a pretend burn that reports progress for a few seconds
            for step, n in (("ready", 0), ("writing", 0), ("writing", 2500), ("writing", 5000), ("writing", 7500),
                            ("writing", 10000), ("closing", 10000)):
                write_progress(progress, step=step, done=n, total=10000, elapsed=0, remaining=0)
                time.sleep(0.8)
        if fake == "refused":
            raise RuntimeError(_why_write(_FakeDenied()))
        letter = "T:\\" if fake in ("ok", "slow") else burn_image(image, index, progress)
        line = f"OK {letter}"
    except RuntimeError as exc:
        line = f"FAILED {exc}"
        log.warning("burn: %s", exc)
    except Exception as exc:
        line = f"FAILED {_why_write(exc)}"
        log.exception("burn: write failed")
    log.info("burn result: %s", line)
    Path(report).write_text(line, encoding="utf-8")
    return 0 if line.startswith("OK") else 1


class _FakeDenied(Exception):
    hresult = E_ACCESSDENIED


def _why_write(exc: Exception) -> str:
    """Turn a failure during the write into something a person can act on."""
    codes = [getattr(exc, "hresult", None)]
    info = getattr(exc, "excepinfo", None)
    if info and len(info) > 5:
        codes.append(info[5])
    if E_ACCESSDENIED in codes:
        return BLOCKED_HELP
    text = (info[2] if info and len(info) > 2 and info[2] else str(exc)).strip()
    return f"The drive reported a problem while writing: {text}. Use a new blank disc for the next try."


def eject(index: int = 0) -> None:
    """Open the drive tray. NOT YET PROVEN ON A REAL BURNER."""
    wc = _com()
    master = wc.Dispatch("IMAPI2.MsftDiscMaster2")
    if master.Count == 0:
        raise RuntimeError("No disc burner found")
    rec = _recorder(wc, master, index)
    rec.EjectMedia()
