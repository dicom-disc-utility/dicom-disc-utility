"""Support codes: one per site, checked offline. No network, no files."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os
os.environ.setdefault("CDTOOL_SUPPORT_CODE_KEY", "00112233445566778899aabbccddeeff")   # a test key when the build key is absent
from cdtool import support_code as sc
P = sc.prefix()

a, b = sc.make("NORTHGATE"), sc.make("westside")
assert a.startswith(f"{P}-NORTHGATE-") and b.startswith(f"{P}-WESTSIDE-") and a.split("-")[2] != b.split("-")[2]
assert sc.check(a) == "NORTHGATE" and sc.check("  " + b.lower() + " ") == "WESTSIDE"            # case and spaces forgiven
assert sc.check(a.replace("NORTHGATE", "WESTSIDE")) is None, "a code must not carry over to another site"
assert sc.check(a[:-1] + ("2" if a[-1] != "2" else "3")) is None and sc.check(f"{P}-4821") is None and sc.check("") is None
assert sc.make("north gate") == a and sc.make("NORTH-GATE") == a
for bad in ("A", "TOOLONGSITETAG1", "N@ME"):
    try: sc.make(bad); raise SystemExit(f"accepted a bad site tag: {bad}")
    except ValueError: pass
sc.REVOKED.add("NORTHGATE")
assert sc.check(a) is None and sc.check(b) == "WESTSIDE"
sc.REVOKED.clear()
print("SUPPORT CODE OK -", "example shape:", f"{P}-<SITE>-" + "X" * len(a.split("-")[2]))
