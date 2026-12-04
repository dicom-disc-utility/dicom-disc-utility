"""Support team side of the support file: make the key pair once, then open support files.

    python tools\\support_exports.py make-key            create the key pair (asks for a password, twice)
    python tools\\support_exports.py open <file.zip>     open a support file a site sent (asks for the password)

make-key writes:
  - the PRIVATE key, locked with the password, to the folder given by --keys (default: _support_keys beside
    the project). Keep it safe and keep a copy: without it, and its password, no support file can be opened.
    It is never put in the project or in GitHub.
  - the PUBLIC key into cdtool\\keys\\support_key.pub, which goes into every build. A support file is locked
    with it, and only the private key can open it again.
Making a new key pair means support files made by older builds can only be opened with the old private key,
so make-key will not replace an existing key unless --replace is given.
"""
import argparse
import getpass
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DEFAULT_KEYS = ROOT.parent / "_support_keys"
KEY_NAME = "support_files.key"
def _older_keys(folder: Path) -> list:
    """Private key files under an earlier name, so a key made before a rename still opens files."""
    return sorted(p for p in folder.glob("*support*.key") if p.name != KEY_NAME) if folder.is_dir() else []


def make_key(password: str, key_file: Path, pub_file: Path) -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.BestAvailableEncryption(password.encode())))
    pub_file.parent.mkdir(parents=True, exist_ok=True)
    pub_file.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                       serialization.PublicFormat.SubjectPublicKeyInfo))
    from cdtool import diag
    import os
    os.environ["CDTOOL_SUPPORT_KEY"] = str(pub_file)
    return diag._public_key()[1]


def open_file(src: Path, key_file: Path, password: str, out: Path | None = None) -> Path:
    from cdtool import diag
    import io
    data = diag.open_export(src, key_file.read_bytes(), password)
    out = out or src.with_name(src.stem + " (opened)")
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():                        # names come from our own export; still never leave 'out'
            target = (out / n).resolve()
            if out.resolve() not in target.parents:
                raise ValueError(f"Unexpected name inside the file: {n}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(n))
    return out


def main(argv) -> int:
    ap = argparse.ArgumentParser(description="DICOM Disc Utility - support files")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make-key")
    m.add_argument("--keys", type=Path, default=DEFAULT_KEYS)
    m.add_argument("--replace", action="store_true")
    o = sub.add_parser("open")
    o.add_argument("file", type=Path)
    o.add_argument("--key", type=Path, default=DEFAULT_KEYS / KEY_NAME)
    a = ap.parse_args(argv)
    if a.cmd == "make-key":
        key_file = a.keys / KEY_NAME
        if _older_keys(a.keys) and not a.replace:
            print(f"A key already exists in {a.keys}. Not replaced. Use --replace only if you mean it.")
            return 1
        if key_file.exists() and not a.replace:
            print(f"A key already exists: {key_file}\nNot replaced. Use --replace only if you mean it.")
            return 1
        while True:
            p1 = getpass.getpass("Password for the support key (12 characters or more): ")
            if len(p1) < 12:
                print("Too short.")
                continue
            if getpass.getpass("Same password again: ") == p1:
                break
            print("They did not match. Try again.")
        kid = make_key(p1, key_file, ROOT / "cdtool" / "keys" / "support_key.pub")
        print(f"\nDone. Key id {kid}.\n  Private key (keep safe, keep a copy): {key_file}\n"
              f"  Public key for the program: {ROOT / 'cdtool' / 'keys' / 'support_key.pub'}")
        return 0
    if not a.key.is_file():
        older = _older_keys(a.key.parent)
        if older:
            a.key = older[0]
    if not a.key.is_file():
        print(f"No private key at {a.key}. Use --key to say where it is.")
        return 1
    try:
        out = open_file(a.file, a.key, getpass.getpass("Password for the support key: "))
    except ValueError as exc:
        print(exc)
        return 1
    print(f"Opened into: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
