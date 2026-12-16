"""Saved analyses: app_data/analyses/<id>/analysis.json - the criteria, the frozen dashboard figures, the source release
and calculation version, and the workbook job generated for exactly the same criteria. A saved analysis is never
recomputed or overwritten; every new analysis gets a new id.

Step 7 (schema 2): every new analysis also records its analytical BASIS, read from the frozen payload at the moment of
saving (nothing is recalculated): the FOIA release (period, reporting date, source files and their SHA-256), the
lender identity, the threshold, the analysis horizon as selected AND as resolved (approval window, observation date -
a relative horizon such as "Last 5 years" keeps the dates it resolved to when saved), the benchmark population and its
industries, the data-quality classification and every version identifier. Reopening shows exactly that basis; the
integrity check refuses a record whose basis no longer matches its own frozen figures.

Analyses saved before Step 7 have no basis (and no schema). They are NOT migrated or rewritten: their basis is derived
in memory, read-only, as Full history - the behaviour they were saved with - and anything they did not record is
reported as "not recorded", never assumed."""
import hashlib
import json
import uuid
from datetime import datetime

from . import benchmark_analysis as BA
from . import settings
from .jobs import JOB_ID

DIR = settings.APP_DATA_DIR / "analyses"
SCHEMA = 2
NOT_RECORDED = "not recorded"


def _industries_digest(payload):
    """The benchmark's industry population: the matched industries (benchmark.total.sector rows), as a count and a
    SHA-256 of the sorted names, so two analyses can be shown to use the same industry population."""
    ind = (((payload.get("benchmark") or {}).get("total") or {}).get("sector")) or []
    names = sorted(str(x.get("name")) for x in ind if isinstance(x, dict))
    return {"count": len(names), "sha256": hashlib.sha256("\n".join(names).encode()).hexdigest()} if names else None


# Consolidated selection criteria (§9.12, client approval 2026-12-14) carried by a frozen horizon. The stored basis
# keeps its format (so any version of the application, including the previous production release, opens and checks a
# record exactly as before); basis_of() completes the horizon IN MEMORY from the analysis's own frozen figures, so
# everything rebuilt from a saved analysis (Compare, drill-downs, the By-industry year, audit downloads, wording) uses
# the analysis's own criteria. Analyses with the earlier (ApprovalDate) criteria have none and are unchanged.
CRITERIA_KEYS = ("basis", "segment", "threshold", "include_na")


def criteria_of(h):
    """The consolidated criteria of a frozen horizon dict, or {} for the earlier criteria (or no horizon)."""
    if h and h.get("basis") == "disbursement":
        return {k: h.get(k) for k in CRITERIA_KEYS}
    return {}


def basis(payload, selection=None):
    """The analytical basis of a frozen dashboard payload (pure: reads the payload only)."""
    c = payload.get("criteria") or {}
    h = c.get("horizon")
    dq = payload.get("data_quality") or {}
    versions = payload.get("versions") or {}
    if h:
        hz = {"recorded": True, "kind": h["kind"], "label": h["label"], "filter": bool(h["filter"]),
              "start": h["start"], "end": h["end"], "as_of": h.get("as_of"), "description": h.get("description"),
              "methodology": versions.get("horizon_methodology", NOT_RECORDED)}
    else:                                    # saved before analysis horizons existed: Full history, as it was saved
        hz = {"recorded": False, "kind": "full", "label": "Full history", "filter": False, "start": None, "end": None,
              "as_of": c.get("as_of"), "description": "Full history (saved before analysis horizons; no horizon "
                                                       "metadata recorded)", "methodology": NOT_RECORDED}
    if selection is not None:
        hz["selection"] = selection
    files = [{"name": f.get("name"), "sha256": f.get("sha256")} for f in dq.get("files") or []]
    bp = payload.get("benchmark_population") or {}
    return {
        "release": {"period": c.get("period"), "as_of": c.get("as_of"),
                    "files": files or [{"name": n, "sha256": None} for n in (payload.get("release") or {}).get("files", [])]},
        "lender": {"bank_name": c.get("bank_name"), "bank_state": c.get("bank_state"), "cert": c.get("cert"),
                   "location_ids": c.get("location_ids"), "status": c.get("status")},
        "threshold": c.get("threshold"),
        "horizon": hz,
        "empty": bool(payload.get("empty")),
        "benchmark": {"method": "industry-matched SBA 7(a) benchmark, same approval window as the lender" if h else
                      "industry-matched SBA 7(a) benchmark (Full history)",
                      "loans": bp.get("loans"), "orig": bp.get("orig"), "industries": bp.get("industries"),
                      "industry_list": _industries_digest(payload)},
        "data_quality": {"version": dq.get("version", NOT_RECORDED),
                         "selected_scope": ((dq.get("scopes") or {}).get("selected") or {}).get("label")},
        "versions": {k: versions.get(k, NOT_RECORDED) for k in sorted(set(versions) | {"generator", "dashboard",
                                                                                        "financial_methodology"})},
        "calculation_version": payload.get("calculation_version", NOT_RECORDED),
    }


# Display-only blocks that are never part of a client record in this release: "loan_age" (approved 8 December 2026,
# derived on display from the stored static pool). The saving route stores AN.compute(provisional=False)'s payload,
# which never has it; this guards any other caller. Saved records keep exactly the e2da3f8 payload (no new keys).
NOT_SAVED = ("loan_age",)
# Live-only display copies: refused outright (a caller passing one has the wrong payload, not one to clean up).
REFUSED = ("provisional_naics", "provisional_cre")


def save(owner, payload, job_id, view, selection=None, cpr_n=None, sba=None):
    """cpr_n: the N of the Average Implied CPR chosen when saving (rule C-13), a display choice kept beside "view",
    outside the frozen figures and the basis; reopening recalculates the average from the frozen annual rates."""
    bad = [k for k in REFUSED if k in payload]
    if bad:                                  # R-5 / Stream D live display copies: never saved
        raise ValueError(f"a live-dashboard payload ({', '.join(bad)}) must not be saved; save the "
                         "AN.compute(..., provisional=False) payload")
    payload = {k: v for k, v in payload.items() if k not in NOT_SAVED}
    payload = BA.strip(payload)              # the SBA static pool section is never stored in a client record
    a = {"id": uuid.uuid4().hex, "owner": owner, "created": datetime.now().isoformat(timespec="seconds"),
         "schema": SCHEMA, "criteria": payload["criteria"], "view": view, "job_id": job_id,
         "basis": basis(payload, selection), "payload": payload}
    if cpr_n is not None:
        a["cpr_n"] = int(cpr_n)
    if sba:                                  # SBA industry section: industry ("" = All Industries) and its own N
        a["sba_industry"] = str(sba.get("industry") or "")
        if sba.get("n") is not None:
            a["sba_n"] = int(sba["n"])
    d = DIR / a["id"]
    d.mkdir(parents=True, exist_ok=False)
    tmp = d / "analysis.json.tmp"
    tmp.write_text(json.dumps(a, default=str), encoding="utf-8")
    tmp.replace(d / "analysis.json")
    return a


def basis_of(a):
    """The recorded basis, or (analysis saved before Step 7) one derived in memory from its frozen payload, with the
    horizon completed by the consolidated criteria of the frozen payload when it has them. The file is never
    rewritten and integrity() still checks the stored basis against its own figures."""
    b = a["basis"] if a.get("basis") else basis(a.get("payload") or {"criteria": a.get("criteria") or {}})
    hz = b.get("horizon") or {}
    missing = {k: v for k, v in criteria_of(((a.get("payload") or {}).get("criteria") or {}).get("horizon")).items()
               if k not in hz}
    return dict(b, horizon=dict(hz, **missing)) if missing else b


def integrity(a, job=None):
    """Problems that make a saved analysis untrustworthy (empty list = consistent):
    the recorded basis must equal the basis of its own frozen figures, and its Excel job (when recorded) must carry
    the same approval window. A legacy analysis has no recorded basis to contradict."""
    problems = []
    if not a.get("basis"):
        return problems
    rec = dict(a["basis"])
    rec_h = {k: v for k, v in rec["horizon"].items() if k != "selection"}
    now = json.loads(json.dumps(basis(a["payload"]), default=str))
    if {**rec, "horizon": rec_h} != now:
        diff = sorted(k for k in set(now) | set(rec) if (rec_h if k == "horizon" else rec.get(k)) != now.get(k))
        problems.append("the recorded analytical basis does not match the saved figures (" + ", ".join(diff) + ")")
    if job is not None:
        jh = (job.get("params") or {}).get("horizon") or {"kind": "full"}
        if rec_h["filter"]:
            r = jh.get("resolved") or {}
            if (r.get("start"), r.get("end")) != (rec_h["start"], rec_h["end"]):
                problems.append(f"its Excel workbook job covers {r.get('start')} to {r.get('end')}, not the saved "
                                f"window {rec_h['start']} to {rec_h['end']}")
        elif jh.get("kind", "full") != "full":
            problems.append("its Excel workbook job has an analysis horizon but the saved analysis is Full history")
    return problems


def version_changes(b, current):
    """Version identifiers that differ between the saved basis and the running application (shown on reopening;
    the saved figures are never recalculated)."""
    out = []
    for k in sorted(set(current) | set(b.get("versions") or {})):
        old, new = (b.get("versions") or {}).get(k, NOT_RECORDED), current.get(k)
        if new is not None and old != new:
            out.append({"name": k, "saved": old, "current": new})
    return out


def load(analysis_id):
    if not JOB_ID.match(analysis_id or ""):
        return None
    f = DIR / analysis_id / "analysis.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def listing(owner):
    out = []
    if DIR.is_dir():
        for d in DIR.iterdir():
            a = load(d.name)
            if a and a["owner"] == owner:
                a["basis"] = basis_of(a)
                a.pop("payload", None)
                out.append(a)
    return sorted(out, key=lambda a: a["created"], reverse=True)
