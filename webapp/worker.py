"""Workbook generation in its own process: python -m webapp.worker <job folder>.

The web process starts one worker per job (webapp.app.runner), streams its log lines and enforces a time limit, so a
slow or stuck generation can never hold the web process, and the generator's memory is returned when the job ends.
The worker calls the existing generator unchanged and writes result.json (or error.txt) into the job folder.

Exit codes: 0 generated; 2 refused by the generator (its message in error.txt); 1 unexpected error (error.txt).
"""
import json
import sys
import traceback
from pathlib import Path

from . import generator_bridge as GB
from . import settings

B_LABEL = GB.B.threshold_label


def RESOLUTION_LABEL(sel):
    return f"{GB.RESOLUTION_TEXT[sel['status']]} (FDIC cert {sel['cert'] or 'none'}; LocationID " \
           f"{', '.join(sel['location_ids'])})"


def generate_job(p, job_dir, log):
    """The generation and the executed checks for one job (unchanged from the in-process runner)."""
    sel = GB.resolve(p["period"], p["bank_name"], p["bank_state"], p.get("cert"), p.get("location_ids"))
    inputs = settings.environment()["generation"] + ": " + "; ".join(
        f"{k}={v}" for k, v in (("period", p["period"]), ("bank-name", p["bank_name"]), ("bank-state", p["bank_state"]),
                                ("fdic-cert", p.get("cert")), ("location-id", ",".join(p.get("location_ids") or [])))
        if v)
    threshold = p.get("threshold") or GB.GC.BENCHMARK_STANDARD_MIN
    inputs += f"; threshold={threshold}"
    # Step 6: the horizon selected on the dashboard. A job without one is Full history by its own record (jobs created
    # before Step 6, or from a Full-history page); a job with one can never produce a Full-history workbook.
    hsel = p.get("horizon") or {"kind": "full"}
    if hsel["kind"] != "full":
        inputs += f"; horizon={hsel['kind']}" + (f" {hsel['start']}..{hsel['end']}" if hsel["kind"] == "custom" else "")
    out, info = GB.generate(p["period"], sel, job_dir, inputs, log, threshold=threshold,
                            horizon={k: hsel.get(k) for k in ("kind", "start", "end", "criteria") if k in hsel or k != "criteria"})
    checks, gi, n_val, sha = GB.post_checks(out)
    wb_t, n_ta, titles = gi.pop("_threshold"), gi.pop("_threshold_checks"), gi.pop("_titles")
    hs_ = gi.pop("_horizon_sheet")
    hz = info["horizon"]
    problems = horizon_mismatch(hsel, hz, gi, hs_)
    if problems:                                          # never deliver a workbook for another population
        raise SystemExit("Not generated: the workbook's analysis horizon does not match the selected horizon ("
                         + "; ".join(problems) + "). No workbook was delivered.")
    ext = info["extract"]
    executed = [
        ("Lender identity resolved by the generator's rules", True, RESOLUTION_LABEL(sel)),
        ("Single SBA AsOfDate for the lender's records equals the selected period", True, str(info["as_of"])),
        ("Every benchmark loan carries the same AsOfDate (checked by the generator)", True, str(info["as_of"])),
        ("Eligible loans written to the FOIA sheet", True, f"{info['rows']:,} of {ext['total_records']:,} records"
         + (f" ({ext['eligible']:,} eligible; {info['rows']:,} approved {hz['start']} to {hz['end']})"
            if hz["filter"] else "")),
        ("Workbook analysis horizon equals the selected horizon (Generation_Info"
         + (", Analysis_Horizon sheet)" if hz["filter"] else ")"), True,
         f"{hz['label']}: approved {hz['start'] or 'first record'} to {hz['end']}; performance through {hz['as_of']}"),
        ("Workbook threshold equals the selected threshold (Threshold_Analysis!B3, group headings)",
         wb_t == threshold and all(B_LABEL(threshold) in t for t in titles),
         f"${wb_t:,}; " + " | ".join(titles)),
    ] + [(c, ok, detail) for c, ok, detail in checks]
    return {"file": out.name, "sha256": sha, "horizon": hz, "size": out.stat().st_size, "checks": executed, "threshold": threshold,
            "validation_sheet_checks": n_val, "threshold_sheet_checks": n_ta, "generation_info": list(gi.items()),
            "selection": {k: sel[k] for k in ("bank_name", "bank_state", "cert", "location_ids", "status")}}


def horizon_mismatch(requested, hz, gi, sheet):
    """Every place the workbook records its horizon must agree with the request (and, for a job submitted from the
    dashboard, with the window the server resolved at submission). Returns the disagreements."""
    out = []
    if hz["kind"] != requested["kind"]:
        out.append(f"kind {hz['kind']} instead of {requested['kind']}")
    exp = requested.get("resolved")
    if exp and (hz["start"], hz["end"], hz["as_of"]) != (exp.get("start"), exp["end"], exp["as_of"]) and hz["filter"]:
        out.append(f"window {hz['start']}..{hz['end']} instead of {exp.get('start')}..{exp['end']}")
    want = requested.get("criteria")                 # §9.12: the workbook applies exactly the requested criteria
    got = ({"threshold": hz["threshold"], "segment": hz["segment"], "include_na": hz["include_na"]}
           if hz.get("basis") == "disbursement" else None)
    if want != got:
        out.append(f"criteria {got} instead of {want}")
    if gi.get("Analysis horizon: kind") != requested["kind"]:
        out.append(f"Generation_Info kind {gi.get('Analysis horizon: kind')!r}")
    if hz["filter"]:
        if not sheet:
            out.append("Analysis_Horizon sheet missing")
        elif (sheet["kind"], sheet["start"], sheet["end"], sheet["as_of"]) != (hz["kind"], hz["start"], hz["end"],
                                                                              hz["as_of"]):
            out.append(f"Analysis_Horizon sheet {sheet}")
    elif sheet:
        out.append("an Analysis_Horizon sheet in a Full-history workbook")
    return out


def _write(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def main(argv):
    job_dir = Path(argv[1]).resolve()
    job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))

    def log(msg):
        print("LOG " + str(msg).replace("\n", " "), flush=True)
    try:
        result = generate_job(job["params"], job_dir, log)
    except SystemExit as e:                                   # the generator reports refusals this way
        _write(job_dir / "error.txt", str(e.code if e.code is not None else e))
        return 2
    except Exception as e:                                    # noqa: BLE001 - reported to the analyst
        _write(job_dir / "error.txt", f"{type(e).__name__}: {e}")
        traceback.print_exc()
        return 1
    _write(job_dir / "result.json", json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
