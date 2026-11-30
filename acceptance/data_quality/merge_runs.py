"""Merge partial capture runs (run in parallel by lender group) into one label.

  python acceptance/data_quality/merge_runs.py --into baseline --from baseline RUNDIR/b1 RUNDIR/b2 ...
Later sources win for the same file; index entries are merged; every source's provenance is kept.
"""
import argparse
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--into", required=True)
    ap.add_argument("--sources", nargs="+", required=True, help="run directories (absolute or relative to runs/)")
    a = ap.parse_args()
    dst = HERE / "runs" / a.into
    tmp = HERE / "runs" / f".{a.into}.merging"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    index, prov = {"payloads": {}, "workbooks": {}}, {}
    for s in a.sources:
        src = Path(s) if Path(s).is_absolute() else HERE / "runs" / s
        for sub in ("payloads", "membership", "workbook_extract"):
            for f in (src / sub).glob("*.json.gz") if (src / sub).exists() else []:
                (tmp / sub).mkdir(exist_ok=True)
                shutil.copy2(f, tmp / sub / f.name)
        if (src / "index.json").exists():
            ix = json.loads((src / "index.json").read_text())
            for k in index:
                index[k].update(ix.get(k, {}))
        if (src / "provenance.json").exists():
            prov[str(src.name)] = json.loads((src / "provenance.json").read_text())
    (tmp / "index.json").write_text(json.dumps(index, indent=1))
    (tmp / "provenance.json").write_text(json.dumps({"merged_from": prov}, indent=1))
    if dst.exists():
        shutil.rmtree(dst)
    tmp.rename(dst)
    print(a.into, "payloads", len(index["payloads"]), "workbooks", len(index["workbooks"]))


if __name__ == "__main__":
    main()
