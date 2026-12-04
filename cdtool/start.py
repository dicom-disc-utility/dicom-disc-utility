"""Start the desktop program without ever failing silently.

Run:  pyw -m cdtool.start      (what 'Start Disc Utility.bat' does)

The program is started with no console window, so an error at start-up would
otherwise vanish. Anything that stops it starting is shown in a message box and
written to start_error.txt in the program folder.
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path


def _folder() -> Path:
    """Where to leave the error note: beside the .exe when packaged, else the program folder."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _tell(text: str) -> None:
    try:
        (_folder() / "start_error.txt").write_text(text, encoding="utf-8")
    except OSError:
        pass
    try:
        import ctypes
        from .brand import B
        ctypes.windll.user32.MessageBoxW(0, text[-1500:], f"{B['product']} could not start", 0x10)
    except Exception:
        print(text, file=sys.stderr)


def _self_check(report: str, sample: str) -> int:
    """Packaging check, no window: can this copy read a zip, draw pictures and write a disc image?
    Started with CDTOOL_SELFCHECK=<report file> and CDTOOL_SAMPLE=<exam zip>."""
    lines = []
    try:
        from . import __version__, store
        from .app import Api
        from pydicom.pixels.decoders import JPEG2000Decoder, JPEGBaseline8BitDecoder, JPEGLosslessSV1Decoder, RLELosslessDecoder
        lines.append(f"version {__version__}")
        for d in (JPEGBaseline8BitDecoder, JPEGLosslessSV1Decoder, JPEG2000Decoder, RLELosslessDecoder):
            lines.append(f"decoder {d.UID.name}: {'available' if d.is_available else 'MISSING'}")
        lines.append(f"viewer pack: {store.viewer_dir() or 'not installed'}")
        api = Api()
        r = api.inspect(sample)
        lines.append(f"read zip: {r.get('ok')} images={r.get('summary', {}).get('images')}")
        o = api.view_open([s["study_uid"] for s in r["summary"]["studies"]])
        drawn = sum(1 for s, se in enumerate(o["series"]) for i in range(se["count"]) if api.view_image(s, i).get("src"))
        lines.append(f"pictures drawn: {drawn}")
        b = api.build()
        lines.append(f"disc image: ok={b.get('ok')} bytes={b.get('bytes')} files={b.get('files')} viewer={b.get('viewer')} {b.get('error', '')}")
        d = api.drives()
        lines.append("drives: " + "; ".join(f"{x['name']} {x['status']}" for x in d.get("drives", [])) if d.get("ok") else f"drives: {d.get('error')}")
        import os, threading, time
        from . import burn as _burn
        lines.append("security check for this copy: " + (_burn.security_block() or "no block found"))
        _burn.security_block = lambda program=None: None      # below: the burn process only pretends, no drive is touched
        os.environ["CDTOOL_FAKE_BURN"] = "ok"
        lines.append(f"burn process, pretend ok: {api.burn(0)}")
        os.environ["CDTOOL_FAKE_BURN"] = "hang"
        threading.Timer(2.0, api.burn_cancel).start()
        t0 = time.monotonic()
        r = api.burn(0)
        lines.append(f"burn process, pretend stuck then cancelled: back in {time.monotonic() - t0:.1f}s stopped={r.get('stopped')}")
        api.reset()
        lines.append("SELF CHECK DONE")
        code = 0
    except Exception:
        lines.append(traceback.format_exc())
        code = 1
    Path(report).write_text("\n".join(lines), encoding="utf-8")
    return code


_ONE_COPY = None                     # kept for the life of the program: while it exists, no second copy opens


def _already_open() -> bool:
    """True when this program is already open for this user on this computer. Then that window is
    brought to the front instead of opening a second one, so two windows never share the burner.
    The burn process the program starts for itself is not affected (it never comes through here)."""
    global _ONE_COPY
    if sys.platform != "win32":
        return False
    import ctypes
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.CreateMutexW.restype = ctypes.c_void_p
    from .brand import B
    product = B["product"]
    _ONE_COPY = k32.CreateMutexW(None, False, "Local\\" + product.replace(" ", "") + ".OneCopy")
    if k32.GetLastError() != 183:                          # ERROR_ALREADY_EXISTS
        return False
    from ctypes import wintypes
    found = []                                             # the visible window with our title (the window library also
                                                           # keeps hidden helper windows, which FindWindow can return)
    def each(h, _):
        n = u32.GetWindowTextLengthW(h)
        if n and u32.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(h, buf, n + 1)
            if buf.value == product:
                found.append(h)
        return True
    u32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
    hwnd = found[0] if found else None
    if hwnd:
        u32.ShowWindow(hwnd, 9 if u32.IsIconic(hwnd) else 5)   # SW_RESTORE / SW_SHOW
        u32.SetForegroundWindow(hwnd)
    else:
        u32.MessageBoxW(0, f"{product} is already open on this computer, but its window could not "
                           "be found. It may still be starting - wait a moment and look for it on the taskbar.",
                        product, 0x40)
    return True


def run() -> int:
    import os
    if len(sys.argv) == 5 and sys.argv[1] == "--burn-image":      # the burn process started by the program itself
        from . import burn, diag
        diag.setup("burn")                                       # its own file: two processes never share one
        return burn.burn_worker(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    if os.environ.get("CDTOOL_SELFCHECK"):
        return _self_check(os.environ["CDTOOL_SELFCHECK"], os.environ.get("CDTOOL_SAMPLE", ""))
    if _already_open():
        try:
            from . import diag
            diag.setup()
            diag.log.info("a second copy was started; the open window was brought to the front instead")
        except Exception:
            pass
        return 0
    try:
        from . import app                 # imported here so a missing module is caught below
        from . import diag
        diag.setup()
        app.main()
        return 0
    except ModuleNotFoundError as exc:
        fix = ("This copy was packaged without it - it needs rebuilding." if getattr(sys, "frozen", False)
               else "Run 'Install requirements.bat' in the program folder, then start it again.")
        _tell(f"A part the program needs is not installed: {exc.name}\n\n{fix}")
    except Exception:
        _tell("The program stopped while starting.\n\n" + traceback.format_exc())
    return 1


if __name__ == "__main__":
    sys.exit(run())
