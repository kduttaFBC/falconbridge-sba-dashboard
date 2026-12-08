"""Stream D acceptance: the Excel workbook and the benchmark caches are unchanged by the bank CRE / Non-CRE split.

1. Workbook: US Metro Bank (FDIC 58310, CA, 2026-06-30) is generated three times - with the code at fe09d16 (a
   `git archive` of that commit, run in a subprocess), and with this branch's code with the pending-methodology flag
   off and on (FBX_CRE_TERM_MONTHS=180, the setting that changes the most). Every cell of every sheet (values and
   formulas, sheet order and states) must be identical; only Generation_Info run timestamps / durations / paths and
   the generator's own run-specific identifiers are ignored and listed.
2. Benchmark caches: the release population (benchmark_population_<release>.bin) and the default grouping
   (benchmark_<release>.json) are rebuilt from the FOIA files with this branch's code into a temporary cache folder and
   compared byte for byte with the files already in output/.cache (built by the confirmed code). Build time and peak
   memory of the population and of the term-band file are reported.

    FBX_APP_DATA=$(mktemp -d) .venv/bin/python acceptance/cre/flag_off_identity.py --tmp DIR
"""
import argparse
import io
import json
import os
import resource
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "fe09d16"
PERIOD, CERT, NAME, STATE = "2026-06-30", "58310", "US Metro Bank", "CA"


def gen(tree, out, env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("FBX_ENABLE_PENDING_METHODOLOGY", "FBX_CRE_TERM_MONTHS")}
    env.update(env_extra, PYTHONDONTWRITEBYTECODE="1")
    t = time.time()
    r = subprocess.run([sys.executable, "bank_workbook_generator/generate_bank_workbook.py", "--as-of", PERIOD,
                        "--fdic-cert", CERT, "--bank-name", NAME, "--bank-state", STATE, "--output-dir", str(out)],
                       cwd=tree, env=env, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr[-3000:])
    files = sorted(Path(out).glob("*.xlsx"))
    assert len(files) == 1, files
    return files[0], round(time.time() - t, 1)


def cells(path):
    from openpyxl import load_workbook
    wb = load_workbook(path)
    out = {"_sheets": [(ws.title, ws.sheet_state) for ws in wb]}
    for ws in wb:
        out[ws.title] = {c.coordinate: (str(c.value), c.number_format) for row in ws.iter_rows() for c in row
                         if c.value is not None}
    return out


VOLATILE = ("Generated", "Generation time", "Run", "Duration", "Output", "Generated on", "Generation started",
            "Generation finished", "Elapsed", "Workbook file", "Output folder", "Python", "Host")


def diff(a, b):
    out, ignored = [], []
    if a["_sheets"] != b["_sheets"]:
        out.append(("sheets", a["_sheets"], b["_sheets"]))
    for s in a:
        if s == "_sheets":
            continue
        for k in sorted(set(a[s]) | set(b.get(s, {}))):
            x, y = a[s].get(k), b.get(s, {}).get(k)
            if x != y:
                (ignored if s == "Generation_Info" else out).append((s, k, x, y))
    return out, ignored


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp", required=True)
    ap.add_argument("--skip-cache", action="store_true")
    a = ap.parse_args()
    tmp = Path(a.tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    old = tmp / "fe09d16"
    if not old.exists():
        old.mkdir()
        raw = subprocess.run(["git", "-C", str(ROOT), "archive", BASE], capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(raw)) as t:
            t.extractall(old, filter="data")
        for link in ("source_data", "reference", "protected_config", "output"):
            (old / link).symlink_to((ROOT / link).resolve() if link != "output" else ROOT / link)
    report = {}
    books = {}
    for tag, tree, env in (("fe09d16", old, {}), ("branch_flag_off", ROOT, {}),
                           ("branch_flag_on_180", ROOT, {"FBX_ENABLE_PENDING_METHODOLOGY": "1",
                                                         "FBX_CRE_TERM_MONTHS": "180"})):
        out = tmp / f"wb_{tag}"
        for f in out.glob("*.xlsx") if out.exists() else []:
            f.unlink()
        out.mkdir(exist_ok=True)
        path, secs = gen(tree, out, env)
        books[tag] = cells(path)
        report[f"workbook_{tag}"] = {"file": str(path), "seconds": secs}
    for tag in ("branch_flag_off", "branch_flag_on_180"):
        d, ign = diff(books["fe09d16"], books[tag])
        report[f"workbook_diff_{tag}"] = {"differences": len(d), "first": d[:10],
                                          "generation_info_ignored": [x[:2] for x in ign]}
    if not a.skip_cache:
        sys.path.insert(0, str(ROOT / "bank_workbook_generator"))
        import config as C
        import benchmark as B
        folder = str(ROOT / "source_data" / PERIOD.replace("-", ""))
        live = C.CACHE_DIR
        C.CACHE_DIR = tmp / "cache"
        C.CACHE_DIR.mkdir(exist_ok=True)
        for f in C.CACHE_DIR.iterdir():
            f.unlink()
        t = time.time()
        B.aggregate(folder, progress=lambda *_: None)
        report["population_build_seconds"] = round(time.time() - t, 1)
        rss1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        same = {}
        for n in (f"benchmark_population_{Path(folder).name}.bin", f"benchmark_{Path(folder).name}.json"):
            same[n] = (C.CACHE_DIR / n).read_bytes() == (live / n).read_bytes()
        report["cache_byte_identical_to_live"] = same
        t = time.time()
        band = B.term_bands(folder, progress=lambda *_: None)
        report["termband_build_seconds"] = round(time.time() - t, 1)
        f = C.CACHE_DIR / f"benchmark_termband_{Path(folder).name}.bin"
        report["termband_file_bytes"] = f.stat().st_size
        report["termband_loans"] = len(band)
        report["termband_identical_to_live_copy"] = f.read_bytes() == (live / f.name).read_bytes() \
            if (live / f.name).exists() else "no live copy"
        report["termband_in_memory_bytes"] = band.itemsize * len(band)
        report["population_file_bytes"] = (C.CACHE_DIR / f"benchmark_population_{Path(folder).name}.bin").stat().st_size
        report["peak_rss_mib_after_population"] = round(rss1 / 2**20, 1)
        report["peak_rss_mib_after_termband"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 1)
        t = time.time()
        B._TERMBANDS.clear()
        B.term_bands(folder, progress=lambda *_: None)
        report["termband_load_seconds"] = round(time.time() - t, 2)
        t = time.time()
        B.aggregate_cre(folder, progress=lambda *_: None, months=180)
        report["aggregate_180_seconds"] = round(time.time() - t, 1)
    print(json.dumps(report, indent=1, default=str))
    (tmp / "flag_off_identity.json").write_text(json.dumps(report, indent=1, default=str))
    bad = sum(report[f"workbook_diff_{t}"]["differences"] for t in ("branch_flag_off", "branch_flag_on_180"))
    bad += 0 if a.skip_cache else sum(not v for v in report["cache_byte_identical_to_live"].values())
    print(f"\nDIFFERENCES: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
