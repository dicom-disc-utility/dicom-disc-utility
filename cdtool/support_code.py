"""Support codes for direct retrieval: one per customer site, checked on the computer with no network.

A code reads <PREFIX>-<SITE>-<CHECK>, for example DDU-NORTHGATE-7K2QDM (the prefix comes from the brand). SITE is a short tag Support chooses for
the customer (2 to 12 letters and digits). CHECK is worked out from SITE and a secret key (kept out of the source), so a code for one
site cannot be turned into a code for another, and the activity log can say whose code was used.

Limits, stated plainly: the key ships inside the program, so this keeps honest users out and makes a leaked
code traceable to one site; it is not protection against someone who takes the program apart. A code cannot
be withdrawn from computers already switched on with it; add its SITE to REVOKED and it stops working for
new switch-ons from the next build.

Codes are made with tools/make_support_code.py, which is not part of the packaged program.
"""
import hashlib, hmac, os, re
from pathlib import Path

def _key() -> bytes:
    """The secret that codes are worked out from. It is never in the source code: it comes from
    CDTOOL_SUPPORT_CODE_KEY, or from keys/support_code.key put in at build time. Without it no code is valid."""
    hexkey = os.environ.get("CDTOOL_SUPPORT_CODE_KEY", "").strip()
    if not hexkey:
        try:
            hexkey = (Path(__file__).resolve().parent / "keys" / "support_code.key").read_text(encoding="ascii").strip()
        except OSError:
            return b""
    try:
        return bytes.fromhex(hexkey)
    except ValueError:
        return b""


def available() -> bool:
    return len(_key()) >= 16


def prefix() -> str:
    from .brand import B
    return B["code_prefix"]
_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"        # no 0/O or 1/I, so a code read out over the phone survives
_SITE = re.compile(r"^[A-Z0-9]{2,12}$")
REVOKED: set[str] = set()


def _check(site: str) -> str:
    n = int.from_bytes(hmac.new(_key(), site.encode("ascii"), hashlib.sha256).digest()[:8], "big")
    return "".join(_ALPHABET[(n >> (5 * i)) & 31] for i in range(6))


def make(site: str) -> str:
    """The code for a site tag. Raises ValueError when the tag is not 2 to 12 letters and digits."""
    site = re.sub(r"[\s_-]+", "", str(site)).upper()
    if not _SITE.match(site):
        raise ValueError("A site tag is 2 to 12 letters and digits, for example NORTHGATE.")
    if not available():
        raise ValueError("No support code key is set up, so codes cannot be made.")
    return f"{prefix()}-{site}-{_check(site)}"


def check(code: str) -> str | None:
    """The site a code was issued for, or None when the code is not valid."""
    parts = re.sub(r"\s+", "", str(code)).upper().split("-")
    if len(parts) != 3 or parts[0] != prefix() or not available() or not _SITE.match(parts[1]) or parts[1] in REVOKED:
        return None
    return parts[1] if hmac.compare_digest(parts[2], _check(parts[1])) else None
