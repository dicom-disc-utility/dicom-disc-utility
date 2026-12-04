"""Make or check a support code for direct retrieval. For the support team only; not shipped to customers.
Needs the support code key: keys/support_code.key in cdtool, or CDTOOL_SUPPORT_CODE_KEY.

    python tools\\make_support_code.py NORTHGATE            -> the code for that site
    python tools\\make_support_code.py NORTHGATE WESTSIDE   -> several at once
    python tools\\make_support_code.py --check DDU-NORTHGATE-XXXXXX   -> which site a code belongs to
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cdtool import support_code


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "--check":
        for code in argv[1:]:
            site = support_code.check(code)
            print(f"{code}: " + (f"valid, issued for {site}" if site else "NOT valid"))
        return 0
    for site in argv:
        try:
            print(support_code.make(site))
        except ValueError as exc:
            print(f"{site}: {exc}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
