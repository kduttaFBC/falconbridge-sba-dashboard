"""Capture the application's results for the regression matrix (Step 1 baseline, and again after each change).

What is captured, per (release, lender, threshold):
  payload     every leaf of the dashboard payload (webapp.analysis.compute), keyed by a stable path
  membership  the loans of every bank block (full / FY2000 x total / above / below), as content hashes of the
              published CSV row (the same key the independent oracle computes from the raw files)
  workbook    generation outcome (file or refusal message); after LibreOffice recalculation: every formula
              (FOIA helper formulas as per-column patterns), every computed value outside the FOIA tab, FOIA helper
              error counts, and every Validation / Threshold_Analysis check with its outcome
  provenance  release files (size, SHA-256), AsOfDate, git commit, generator / calculation versions, tool versions

This script calls the application (that is what is being captured). The independent oracle is oracle.py.
Usage: python acceptance/data_quality/capture.py --label baseline [--workbooks] [--only SLUG ...]
Outputs (git-ignored, confidential data): acceptance/data_quality/runs/<label>/
"""
import argparse
import gzip
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("FBX_APP_DATA", str(ROOT / "app_data"))

from openpyxl import load_workbook  # noqa: E402

from webapp import analysis as AN  # noqa: E402
from webapp import generator_bridge as GB  # noqa: E402

TA, S = GB.TA, GB.S
HERE = Path(__file__).resolve().parent
SOFFICE = "/opt/homebrew/bin/soffice"
RELEASES = ("20260630", "20260930")
THRESHOLDS = (350000, 1250000)
# (slug, BankName, BankState, FDIC cert or "")
LENDERS = [
    ("finwise", "FinWise Bank", "UT", "35323"),
    ("usmetro", "US Metro Bank", "CA", "58310"),
    ("shoreham", "Shoreham Bank", "RI", "27417"),
    ("wellsfargo", "Wells Fargo Bank National Association", "SD", "3511"),
    ("citizens_mo", "Citizens Bank", "MO", "22601"),
    ("lendistry", "Lendistry SBLC, LLC", "CA", ""),
    ("bankofhope", "Bank of Hope", "CA", "26610"),
    ("grasshopper", "Grasshopper Bank National Association", "NY", "59113"),
    ("abc_tx", "American Bank of Commerce", "TX", "18609"),
    ("centrust", "CenTrust Bank, A Division of SmartBiz Bank National Association", "IL", "58158"),
    ("preferred_bidco", "Preferred Capital BIDCO, Inc.", "CO", ""),
    ("citizens_wi", "Citizens Bank", "WI", "13055"),
]
# Workbooks: every lender at 2026-09-30 / $350K; the others below at the remaining release / threshold combinations.
# Wells Fargo (117k loans) is generated and recalculated once (2026-09-30 / $350K) to bound run time.
HORIZONS = {"5y": ("5y",), "10y": ("10y",), "20y": ("20y",), "fy2000": ("fy2000",),
            "custom_2006_2012": ("custom", "2006-10-01", "2012-09-30"), "boundary_day": ("custom", "2016-10-01", "2016-10-01"),
            "pre_fy2000": ("custom", "1995-01-01", "2001-12-31")}
WB_ALL_COMBOS = {"finwise", "usmetro", "shoreham", "lendistry", "grasshopper", "abc_tx", "centrust",
                 "preferred_bidco", "citizens_wi", "citizens_mo", "bankofhope"}


def row_key(values):
    """Identity of a published FOIA row: SHA-256 of its field values in file order (oracle computes the same)."""
    return hashlib.sha256("\x1f".join(values).encode("utf-8")).hexdigest()[:20]


def flatten(obj, path="", out=None):
    out = {} if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            flatten(v, f"{path}.{k}" if path else str(k), out)
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            key = i
            if isinstance(v, dict):
                for idk in ("year", "period", "name", "status", "group", "label", "key", "id"):
                    if idk in v and isinstance(v[idk], (str, int)):
                        key = f"{idk}={v[idk]}"
                        break
            flatten(v, f"{path}[{key}]", out)
    else:
        out[path] = obj if isinstance(obj, (int, float, str, bool)) or obj is None else str(obj)
    return out


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(data, f, default=str, sort_keys=True)


def provenance():
    rel = {}
    for p in RELEASES:
        folder = GB.periods()[p]
        rel[p] = {"folder": str(Path(folder).resolve()),
                  "files": [{"name": f.name, "bytes": f.stat().st_size, "sha256": S.sha256(f)} for f in S.source_files(folder)]}
    def run(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, timeout=60).stdout.strip()
        except Exception as e:                                   # noqa: BLE001
            return f"unavailable: {e}"
    return {"captured": time.strftime("%Y-%m-%d %H:%M:%S"), "git_head": run(["git", "rev-parse", "HEAD"]),
            "git_branch": run(["git", "rev-parse", "--abbrev-ref", "HEAD"]),
            "git_status": run(["git", "status", "--short"]), "generator_version": GB.GENERATOR_VERSION,
            "calculation_version": AN.CALC_VERSION, "python": sys.version, "platform": platform.platform(),
            "libreoffice": run([SOFFICE, "--version"]), "template": str(GB.GC.TEMPLATE_PATH),
            "template_sha256": S.sha256(GB.GC.TEMPLATE_PATH), "releases": rel}


def membership(rows, threshold):
    keys = {r_id: row_key(list(r.values())) for r_id, r in enumerate(rows)}
    blocks = {}
    for h in ("full", "fy2000"):
        hrows = [i for i, r in enumerate(rows) if h == "full" or TA.in_fy2000(r)]
        for g in ("total", "above", "below"):
            sel = [i for i in hrows if g == "total" or TA.is_above(rows[i], threshold) == (g == "above")]
            blocks[f"{h}.{g}"] = sorted(keys[i] for i in sel)
    return blocks


ROWNUM = re.compile(r"(?<![A-Za-z$])(\$?[A-Z]{1,3})(\d+)(?!\d)")


def _norm(formula, row):
    """Relative form of a FOIA row formula: references to the formula's own row become {r}."""
    return ROWNUM.sub(lambda m: f"{m.group(1)}{{r}}" if m.group(2) == str(row) else m.group(0), formula)


def extract_workbook(gen_path, recalc_path):
    """Formulas from the generated file, values from the recalculated file."""
    out = {"formulas": {}, "foia_patterns": {}, "values": {}, "foia_errors": {}, "checks": {}, "summary": {}}
    wb = load_workbook(gen_path, read_only=True)
    for ws in wb.worksheets:
        if ws.title == "FOIA":
            pats = {}
            for r_i, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                for c_i, v in enumerate(row, start=1):
                    if isinstance(v, str) and v.startswith("="):
                        pats.setdefault(str(c_i), {}).setdefault(_norm(v, r_i), 0)
                        pats[str(c_i)][_norm(v, r_i)] += 1
            out["foia_patterns"] = pats
            continue
        f = {}
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    f[c.coordinate] = c.value
        out["formulas"][ws.title] = f
    wb.close()
    if not recalc_path or not Path(recalc_path).exists():
        return out
    wb = load_workbook(recalc_path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        if ws.title == "FOIA":
            errs = {}
            for row in ws.iter_rows(min_row=2, values_only=True):
                for c_i, v in enumerate(row, start=1):
                    if isinstance(v, str) and v.startswith("#") or (isinstance(v, str) and v.startswith("Err:")):
                        errs[str(c_i)] = errs.get(str(c_i), 0) + 1
            out["foia_errors"] = errs
            continue
        vals = {}
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None and hasattr(c, "coordinate"):
                    vals[c.coordinate] = c.value if isinstance(c.value, (int, float, str, bool)) else str(c.value)
        out["values"][ws.title] = vals
    wb.close()
    out["checks"], out["summary"] = checks_from(out["values"])
    return out


def _outcome(v):
    if v in ("PASS", "FAIL"):
        return v
    if v is None or v == "":
        return "MISSING"
    return f"ERROR({v})" if isinstance(v, str) and (v.startswith("#") or v.startswith("Err:")) else f"OTHER({v})"


def checks_from(values):
    """Every check row of Validation (result in I, from row 6) and Threshold_Analysis (result in G after the
    'Checks - workbook formulas' heading), with outcome PASS / FAIL / ERROR / MISSING / OTHER."""
    checks, summary = {}, {}
    v = values.get("Validation", {})
    rows = sorted({int(re.sub(r"\D", "", k)) for k in v if k.startswith("B")})
    for r in rows:
        if r < 6:
            continue
        checks[f"Validation!{r}"] = {"section": v.get(f"A{r}"), "check": v.get(f"B{r}"), "cell": v.get(f"C{r}"),
                                     "expected": v.get(f"F{r}"), "workbook": v.get(f"G{r}"),
                                     "outcome": _outcome(v.get(f"I{r}"))}
    summary["Validation"] = {k: v.get(k) for k in ("A3", "B3", "C3", "D3", "E3", "F3", "G3", "H3")}
    t = values.get("Threshold_Analysis", {})
    head = next((int(re.sub(r"\D", "", k)) for k, x in t.items() if k.startswith("A") and isinstance(x, str)
                 and x.startswith("Checks - workbook formulas")), None)
    if head:
        r = head + 2
        while t.get(f"B{r}") is not None:
            checks[f"Threshold_Analysis!{r}"] = {"section": t.get(f"A{r}"), "check": t.get(f"B{r}"),
                                                 "cell": t.get(f"C{r}"), "expected": t.get(f"D{r}"),
                                                 "workbook": t.get(f"E{r}"), "outcome": _outcome(t.get(f"G{r}"))}
            r += 1
    summary["Threshold_Analysis"] = {k: t.get(k) for k in ("A5", "B5", "C5", "D5", "E5", "F5", "G5", "H5")}
    return checks, summary


def recalc(gen_path, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    prof = outdir.parent / "lo_profile"
    t0 = time.time()
    subprocess.run([SOFFICE, f"-env:UserInstallation=file://{prof}", "--headless", "--calc", "--convert-to", "xlsx",
                    "--outdir", str(outdir), str(gen_path)], capture_output=True, timeout=3600)
    p = outdir / Path(gen_path).name
    return (p if p.exists() else None), round(time.time() - t0, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--workbooks", action="store_true")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--skip-payloads", action="store_true")
    ap.add_argument("--horizons", action="store_true", help="payloads for the horizon windows of oracle_horizon.py")
    a = ap.parse_args()
    out = HERE / "runs" / a.label
    out.mkdir(parents=True, exist_ok=True)
    (out / "provenance.json").write_text(json.dumps(provenance(), indent=1))
    index = {"payloads": {}, "workbooks": {}}
    idx_path = out / "index.json"
    if idx_path.exists():
        index = json.loads(idx_path.read_text())
    for slug, name, state, cert in LENDERS:
        if a.only and slug not in a.only:
            continue
        for p in RELEASES:
            sel = GB.resolve(p, name, state, cert or None, None)
            if a.horizons:
                ext, _ = AN.bank_data(p, sel)
                for hk, spec in HORIZONS.items():
                    h = AN.horizon(p, *spec)
                    rows_h = GB.HZ.select(ext["rows"], h)
                    for t in THRESHOLDS:
                        tag = f"{p}_{slug}_{t}_{hk}"
                        pay = AN.compute(p, sel, t, h)
                        dump(out / "payloads" / f"{tag}.json.gz", flatten(pay))
                        dump(out / "membership" / f"{tag}.json.gz", membership(rows_h, t))
                        index["payloads"][tag] = {"in_horizon": len(rows_h), "horizon": [h["start"], h["end"]]}
                    print("horizon", p, slug, hk, len(rows_h), flush=True)
                idx_path.write_text(json.dumps(index, indent=1, default=str))
                continue
            if not a.skip_payloads:
                ext, _ = AN.bank_data(p, sel)
                for t in THRESHOLDS:
                    tag = f"{p}_{slug}_{t}"
                    t0 = time.time()
                    pay = AN.compute(p, sel, t)
                    dump(out / "payloads" / f"{tag}.json.gz", flatten(pay))
                    dump(out / "membership" / f"{tag}.json.gz", membership(ext["rows"], t))
                    index["payloads"][tag] = {"seconds": round(time.time() - t0, 1), "eligible": len(ext["rows"])}
                    print("payload", tag, index["payloads"][tag], flush=True)
            if a.workbooks:
                for t in THRESHOLDS:
                    tag = f"{p}_{slug}_{t}"
                    wanted = (p == "20260930" and t == 350000) or slug in WB_ALL_COMBOS
                    if not wanted:
                        continue
                    gdir = out / "workbooks" / "generated" / tag
                    rec = {"tag": tag}
                    t0 = time.time()
                    try:
                        path, _ = GB.generate(p, sel, gdir, "regression capture", log=lambda *x: None, threshold=t)
                        rec.update(status="generated", file=str(path), gen_seconds=round(time.time() - t0, 1))
                        rpath, secs = recalc(path, out / "workbooks" / "recalc" / tag)
                        rec.update(recalc_file=str(rpath) if rpath else None, recalc_seconds=secs)
                        ext_wb = extract_workbook(path, rpath)
                        dump(out / "workbook_extract" / f"{tag}.json.gz", ext_wb)
                        oc = {}
                        for c in ext_wb["checks"].values():
                            k = c["outcome"].split("(")[0]
                            oc[k] = oc.get(k, 0) + 1
                        rec.update(check_outcomes=oc, reported_summary=ext_wb["summary"], foia_errors=ext_wb["foia_errors"])
                    except SystemExit as e:
                        rec.update(status="refused", message=str(e))
                    except Exception as e:                       # noqa: BLE001 - recorded as a defect, never hidden
                        rec.update(status="error", message=f"{type(e).__name__}: {e}")
                    index["workbooks"][tag] = rec
                    print("workbook", tag, {k: rec.get(k) for k in ("status", "check_outcomes", "recalc_seconds")}, flush=True)
                    idx_path.write_text(json.dumps(index, indent=1, default=str))
            idx_path.write_text(json.dumps(index, indent=1, default=str))


if __name__ == "__main__":
    main()
