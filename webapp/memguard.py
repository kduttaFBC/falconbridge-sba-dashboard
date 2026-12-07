"""Workbook generation memory guard (release rc1): refuses a generation that would not fit the server's memory BEFORE
the generation process starts. No financial calculation is involved; an allowed job is generated exactly as before.

Measured (release candidate, peak resident memory of `python -m webapp.worker`, see
acceptance/data_quality/reports/RELEASE_READINESS.md and runs/capacity/):
    US Metro Full history      937 loans    709 MiB
    Bank of Hope Full history  36,979      1,184 MiB
    Wells Fargo Last 20 years  61,189      1,953 MiB
    Wells Fargo FY2000 onward  83,688      2,271 MiB
    Wells Fargo Full history   117,216     2,666 MiB
Estimate = MARGIN x (BASE + PER_LOAN x loans in the SELECTED population), an upper envelope of every measurement
(the analysis horizon's population, not the lender's Full history).

Only one generation runs at a time (one generation thread; the job queue is serial), so the instance holds at most
the web process plus one generation. A job is allowed when
    estimate + web peak  <=  LIMIT,   web peak = max(web now, min(web now + RESERVE, WEB_MAX))
RESERVE: room for one dashboard calculation running at the same time (a large lender adds about 0.43 GiB).
WEB_MAX: the web process's measured plateau (about 1.0 GiB with one lender's rows cached, FBX_BANK_CACHE=1, across the
seven largest lenders and both releases) plus a margin: freed memory is reused, so the web process does not grow past
it. The one-off cold data-quality build after a restart (peak 1.19 GB) is excluded by refusing generation until the
release's data-quality cache exists (generation_ready).
The check runs when the workbook is requested (an immediate, explained refusal) and again when the job actually
starts (the web process's memory may have changed while it waited in the queue).

FBX_MEMORY_LIMIT_MB (default 2048, the hosted plan's 2 GB; 0 disables the guard), FBX_MEMORY_RESERVE_MB (default 450),
FBX_WEB_MAX_MB (default 1150).
"""
import os
import subprocess

BASE_MIB = 700.0
PER_LOAN_MIB = 0.0205
MARGIN = 1.10


def limit_mib():
    return int(os.environ.get("FBX_MEMORY_LIMIT_MB", "2048"))


def reserve_mib():
    return int(os.environ.get("FBX_MEMORY_RESERVE_MB", "450"))


def web_max_mib():
    return int(os.environ.get("FBX_WEB_MAX_MB", "1150"))


def worker_estimate_mib(loans):
    return MARGIN * (BASE_MIB + PER_LOAN_MIB * loans)


def web_rss_mib():
    """Current resident memory of this (web) process in MiB."""
    try:
        with open("/proc/self/status") as f:                       # Linux (Render)
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True).stdout
    return int(out.strip() or 0) / 1024


def check(loans):
    lim = limit_mib()
    est, web = worker_estimate_mib(loans), web_rss_mib()
    peak = max(web, min(web + reserve_mib(), web_max_mib()))
    return {"ok": lim <= 0 or est + peak <= lim, "loans": loans, "estimate_mib": round(est), "web_mib": round(web),
            "web_peak_mib": round(peak), "limit_mib": lim, "available_mib": round(lim - peak)}


def assess(sel, h, rows_in_window):
    """sel: resolved lender (its 'selected' entries carry the Full-history eligible counts); h: horizon with filter /
    start / end (the RESOLVED window); rows_in_window: callable giving the loans of a filtering window exactly (used
    only when the Full-history count alone does not fit)."""
    full = sum(int(x.get("eligible") or 0) for x in sel.get("selected") or [])
    r = check(full)
    r["population"] = "Full history"
    if r["ok"] or not (h and h.get("filter")):
        return r
    r = check(rows_in_window())
    r["population"] = f"loans approved {h['start']} to {h['end']}"
    return r


def not_ready(period):
    return (f"Not generated: the server is still preparing the data-quality information of the {period[:4]}-"
            f"{period[4:6]}-{period[6:]} release (once after each restart; it takes a few minutes). Open a dashboard "
            f"for this release, wait a few minutes and request the workbook again. Nothing was started.")


def refusal(r, bank):
    return (f"Not generated: the Excel workbook for {bank} ({r['loans']:,} loans, {r['population']}) needs an estimated "
            f"{r['estimate_mib']:,} MiB of memory, and the server can safely provide {max(r['available_mib'], 0):,} MiB "
            f"for one workbook now ({r['limit_mib']:,} MiB in total). It was not started, to protect the service for "
            f"every user. Choose a shorter analysis horizon, or ask FalconBridge for this workbook to be produced "
            f"offline. The dashboard, saved analyses and Compare Lenders are not affected.")


# Excel audit downloads (webapp/audit_export.py) are built in the web process, one at a time, streamed to a temporary
# file. Measured (2026-12-02, acceptance/audit/run_audit_matrix.py): Python peak under 5 MiB for every section and
# lender tested; the dominant memory is the lender's rows, already held by the dashboard cache. The estimate below is
# deliberately conservative (base + per record) and refuses only when the web process is already near the limit.
AUDIT_BASE_MIB = 60.0
AUDIT_PER_RECORD_MIB = 0.004


def audit_check(records):
    lim = limit_mib()
    est, web = AUDIT_BASE_MIB + AUDIT_PER_RECORD_MIB * records, web_rss_mib()
    return {"ok": lim <= 0 or web + est <= lim - reserve_mib(), "records": records, "estimate_mib": round(est),
            "web_mib": round(web), "limit_mib": lim}
