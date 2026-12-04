"""A burn that is refused, stuck or cancelled must come back with a plain message, quickly.

No drive is touched: CDTOOL_FAKE_BURN makes the burn process pretend (ok / refused / hang).
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
os.environ["CDTOOL_HOME"] = tempfile.mkdtemp(prefix="cdtool_bg_")

from cdtool import burn  # noqa: E402
from cdtool.app import Api  # noqa: E402

real_check = burn.security_block
burn.security_block = lambda program=None: None          # this test is about the burn process, not this PC's settings
api = Api()
assert api.inspect(str(root / "test data" / "sample_exam.zip"))["ok"]
assert api.build()["ok"]

os.environ["CDTOOL_FAKE_BURN"] = "ok"
r = api.burn(0); print("ok      ->", r); assert r["ok"] and r["letter"]
from cdtool import store
assert store.load_settings()["security_ok_for"] == "", "a pretend burn must not mark this copy as allowed"

os.environ["CDTOOL_FAKE_BURN"] = "slow"                   # a pretend burn that reports its progress
seen = []
def watch():
    while not api._burning: time.sleep(0.05)
    while api._burning:
        p = api.burn_progress()
        if p.get("step"): seen.append((p["step"], p.get("done")))
        time.sleep(0.3)
threading.Thread(target=watch, daemon=True).start()
r = api.burn(0); time.sleep(0.4)
steps = [s for s, _ in seen]; done = [d for s, d in seen if s == "writing"]
print("progress ->", sorted(set(steps)), "writing", done[:1], "...", done[-1:]); assert r["ok"]
assert "ready" in steps and "writing" in steps and "closing" in steps and done == sorted(done) and done[-1] == 10000, seen
assert api.burn_progress().get("step") is None, "no progress once the burn has ended"

os.environ["CDTOOL_FAKE_BURN"] = "refused"
r = api.burn(0); print("refused ->", r["error"][:95]); assert not r["ok"] and "Security software stopped" in r["error"] and "new blank disc" in r["error"]

os.environ["CDTOOL_FAKE_BURN"] = "hang"
threading.Timer(2.0, api.burn_cancel).start()
t0 = time.monotonic(); r = api.burn(0); took = time.monotonic() - t0
print(f"cancel  -> {took:.1f}s", r["error"][:70]); assert not r["ok"] and r["stopped"] == "cancelled" and took < 15

os.environ["CDTOOL_BURN_LIMIT"] = "3"
t0 = time.monotonic(); r = api.burn(0); took = time.monotonic() - t0
print(f"stuck   -> {took:.1f}s", r["error"][:70]); assert not r["ok"] and r["stopped"] == "timeout" and took < 20
assert api._burning is False and api.burn_cancel()["running"] is False

# read-back check: waits for the disc to show up; says plainly when it never does
import shutil
late = Path(tempfile.mkdtemp(prefix="cdtool_late_")) / "disc"
os.environ["CDTOOL_VERIFY_WAIT"], os.environ["CDTOOL_VERIFY_WAIT2"] = "1", "3"
r = api.verify(str(late)); print("never shows ->", r["error"][:80]); assert not r["ok"] and r["not_seen"]
os.environ["CDTOOL_VERIFY_WAIT2"] = "20"
threading.Timer(4.0, lambda: shutil.copytree(api._stage, late)).start()
t0 = time.monotonic(); r = api.verify(str(late)); took = time.monotonic() - t0
print(f"shows late  -> checked after {took:.1f}s, problems={r.get('problems')}"); assert r["ok"] and r["problems"] == [] and took > 3
shutil.rmtree(late.parent, ignore_errors=True)

# the real setting on this PC, read only
print("this PC, for this Python:", real_check() or "no block found")
api.reset()
print("BURN GUARD OK")
