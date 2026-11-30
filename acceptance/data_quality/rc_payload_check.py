"""Release candidate (rc2: memory guard, one-lender row cache): financial results unchanged.

  python acceptance/data_quality/rc_payload_check.py

Recomputes the dashboard payload for every matrix lender at 2026-09-30 / $350,000, Full history and every horizon
window, in one process (so the one-lender cache is exercised: every lender evicts the previous one), and compares every
leaf with the accepted Step 6 payloads (runs/w_full, runs/w_hz), which were validated against the independent oracle
and the generated workbooks. Permitted differences: none.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
os.environ["FBX_APP_DATA"] = tempfile.mkdtemp(prefix="fbx_rc_check_")


def main():
    import capture as CP
    import regress4 as R4
    from webapp import analysis as AN
    from webapp import generator_bridge as GB
    from webapp import settings
    rep = {"bank_cache": settings.BANK_CACHE, "payloads": 0, "leaves": 0, "differences": []}
    for hk, spec in [("full", ("full",))] + list(CP.HORIZONS.items()):
        for slug, name, state, cert in CP.LENDERS:
            p = "20260930"
            tag = f"{p}_{slug}_350000" + ("" if hk == "full" else f"_{hk}")
            ref = HERE / "runs" / ("w_full" if hk == "full" else "w_hz") / "payloads" / f"{tag}.json.gz"
            sel = GB.resolve(p, name, state, cert or None, None)
            AN._result_cache.clear()                    # recompute, never served from the payload cache
            mine = CP.flatten(json.loads(json.dumps(AN.compute(p, sel, 350000, AN.horizon(p, *spec)), default=str)))
            theirs = R4.load(ref)
            rep["payloads"] += 1
            rep["leaves"] += len(theirs)
            for k in sorted(set(mine) | set(theirs)):
                if not R4.same(mine.get(k, "<absent>"), theirs.get(k, "<absent>")):
                    rep["differences"].append({"tag": tag, "path": k, "rc": mine.get(k, "<absent>"),
                                               "accepted": theirs.get(k, "<absent>")})
            print(tag, len([d for d in rep["differences"] if d["tag"] == tag]), flush=True)
    rep["n_differences"] = len(rep["differences"])
    rep["differences"] = rep["differences"][:200]
    (HERE / "reports" / "rc_payload_check.json").write_text(json.dumps(rep, indent=1, default=str))
    print({k: v for k, v in rep.items() if k != "differences"})


if __name__ == "__main__":
    main()
