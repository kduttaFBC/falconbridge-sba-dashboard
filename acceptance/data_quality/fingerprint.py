"""App-code fingerprint: SHA-256 over (path, SHA-256) of every generator and web-application source file
(bank_workbook_generator/*.py, webapp/**/*.py|html|js|css), sorted by path. Tests and acceptance scripts are excluded,
so evidence runs can be tied to one application version.  python acceptance/data_quality/fingerprint.py"""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def fingerprint():
    files = sorted(list((ROOT / "bank_workbook_generator").glob("*.py")) +
                   [p for p in (ROOT / "webapp").rglob("*") if p.suffix in (".py", ".html", ".js", ".css")
                    and "vendor" not in p.parts and "__pycache__" not in p.parts])
    h = hashlib.sha256()
    for p in files:
        h.update(f"{p.relative_to(ROOT)}\0{hashlib.sha256(p.read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest(), len(files)


if __name__ == "__main__":
    fp, n = fingerprint()
    print(fp, n)
