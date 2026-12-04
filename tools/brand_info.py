"""Prints one brand value for 'Build exe.bat':  python tools/brand_info.py <brand> <field>"""
import json, sys
from pathlib import Path

brands = Path(__file__).resolve().parents[1] / "cdtool" / "brands"
brand, field = sys.argv[1], sys.argv[2]
data = {"product": "DICOM Disc Utility"}
f = brands / brand / "brand.json"
if f.is_file():
    data.update(json.loads(f.read_text(encoding="utf-8")))
print(data.get(field, ""))
