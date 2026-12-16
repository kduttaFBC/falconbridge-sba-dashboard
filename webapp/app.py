"""FalconBridge SBA FOIA browser prototype - local, single user, 127.0.0.1 only.

Flow: reporting period -> state and bank (or search by name / FDIC certificate) -> confirm lender identity ->
dashboard for an original loan balance threshold -> Excel workbook generated for the same criteria (queued, one at a
time) -> download; analyses can be saved and reopened. Every figure and workbook comes from the generator's own
modules. No Microsoft 365 sign-in, external distribution or hosting in this phase.
"""
import csv
import io
import json
import logging
from datetime import date
import re
import hashlib
import hmac
import os
import queue
import secrets
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import analysis as AN
from . import audit_export as AX
from . import traceability as TR
from intelligence import cleanroom_foia as CR

from . import claims_assessment as CA
from . import compare as CMP
from . import memguard as MG
from . import evidence_sections as ES
from . import generator_bridge as GB
from . import implied_cpr as ICPR
from . import lending_activity as LA
from . import loan_age as LAG
from . import loan_age_exact as EXL
from . import methodology as M
from . import naics_exclusion as NX
from . import presentation as PR
from . import preview_auth as PA
from . import saved as SV
from . import settings
from .jobs import JobManager, audit

settings.check_app_data_location()
M.validate_overrides()        # pending switch on: an invalid override stops the start-up with its reason; off: not read
M.report()                    # one start-up line: switch states, overrides ignored
HERE = Path(__file__).parent
log = logging.getLogger("fbx.app")
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.globals["environment"] = settings.environment     # header / footer wording (local vs hosted)
templates.env.globals["TRACE"] = TR.REGISTRY                      # metric traceability (documentation only)
templates.env.globals["AUDIT_SECTIONS"] = AX.SECTIONS
app = FastAPI(title="FalconBridge SBA FOIA - preliminary", docs_url=None, redoc_url=None, openapi_url=None)
class HostCheck(TrustedHostMiddleware):
    """Host-header check for every route except /healthz, which a hosting platform's health checker may call with an
    internal host name (it returns only {"status": "ok"})."""
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/healthz":
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


app.add_middleware(HostCheck, allowed_hosts=settings.ALLOWED_HOSTS)
PREVIEW_USERS = PA.parse_users(settings.PREVIEW_USERS_SPEC)
SECURITY_HEADERS = {"Strict-Transport-Security": "max-age=31536000", "X-Frame-Options": "DENY",
                    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"}


@app.middleware("http")
async def preview_gate(request: Request, call_next):
    """Preview mode: every path except /healthz requires a named user's credentials (HTTP Basic over HTTPS)."""
    if settings.AUTH_MODE not in ("preview", "public"):
        return await call_next(request)
    if settings.AUTH_MODE == "public":                      # no sign-in (approved 2026-11-11); headers still apply
        request.state.user = settings.PUBLIC_USER
    elif request.url.path != "/healthz":
        fwd = request.headers.get("x-forwarded-for", "")
        ip = fwd.split(",")[0].strip() or (request.client.host if request.client else "?")
        if PA.locked(ip):
            return PlainTextResponse("Too many failed sign-in attempts. Try again in 15 minutes.", status_code=429)
        user = PA.authenticate(PREVIEW_USERS, request.headers.get("authorization"), ip)
        if user is None:
            return PlainTextResponse("Sign-in required.", status_code=401, headers={
                "WWW-Authenticate": 'Basic realm="FalconBridge SBA preview", charset="UTF-8"'})
        request.state.user = user
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
_SECRET = secrets.token_bytes(32)                       # new per server start; forms carry an HMAC token
FORM_TOKEN = hmac.new(_SECRET, b"fbx-form", hashlib.sha256).hexdigest()


def current_user(request: Request):
    """Local mode: the single local analyst. Preview mode: the named user signed in by preview_gate. (The full sign-in
    and organization system replaces this in a later, approved phase.)"""
    if settings.AUTH_MODE == "local":
        return settings.LOCAL_USER
    if settings.AUTH_MODE in ("preview", "public") and getattr(request.state, "user", None):
        return request.state.user
    raise HTTPException(503, "Sign-in is not configured.")


def check_form(request: Request, token: str):
    if not hmac.compare_digest(token or "", FORM_TOKEN):
        raise HTTPException(403, "Invalid form token - reload the page and try again.")
    origin = request.headers.get("origin")
    if origin and urlparse(origin).hostname not in settings.ALLOWED_HOSTS:
        raise HTTPException(403, "Cross-site request refused.")


def page(request, template, **ctx):
    ctx.update(request=request, token=FORM_TOKEN, version=GB.GENERATOR_VERSION)
    return templates.TemplateResponse(request, template, ctx)


def page_data(payload):
    """The dashboard's embedded JSON: the payload without arrays the page script never reads (memory, R-2026-12-08b
    I-7). Approved sections only, so the kill-switch page is unchanged: the bank Non-CRE / CRE industry rows (the page
    reads bank.full.total.industry only; the server-side views use them before this point) and the Lending Activity
    N/A-excluded rows when they are the Industries-tab rows themselves (the page falls back to those)."""
    if "provisional_cre" not in payload and "provisional_naics" not in payload:
        return payload
    out = dict(payload)
    if "provisional_cre" in payload:
        out["bank"] = {h: {g: ({k: v for k, v in blk.items() if k != "industry"} if g in ("noncre", "cre") else blk)
                           for g, blk in grp.items()} for h, grp in payload["bank"].items()}
    nx = payload.get("provisional_naics")
    views = (nx or {}).get("views") or {}
    la, it = views.get("lending_activity"), views.get("industries_tab")
    if la and it and la.get("table_rows") is it.get("rows"):
        out["provisional_naics"] = dict(nx, views=dict(views, lending_activity={k: v for k, v in la.items()
                                                                                if k != "table_rows"}))
    return out


def valid_period(period):
    if period not in GB.periods():
        raise HTTPException(404, "Unknown reporting period.")
    return period


def generation_ready(period):
    """The release's data-quality cache must exist before a generation starts (its one-off build is the web process's
    largest memory peak; the worker would otherwise build it too)."""
    return MG.limit_mib() <= 0 or (GB.GC.CACHE_DIR / f"data_quality_{Path(GB.periods()[period]).name}.json").exists()


def generation_guard(period, sel, h):
    """Memory guard (webapp/memguard.py) for the SELECTED population: the Full-history count first (no data loaded);
    only when that does not fit and a window is selected, the loans approved in the window are counted exactly."""
    if not generation_ready(period):
        return {"ok": False, "not_ready": True}

    def rows_in_window():
        ext, _ = AN.bank_data(period, sel)
        return len(GB.HZ.select_disclosed(ext["rows"], h)[0])
    return MG.assess(sel, h, rows_in_window)


def _job_guard(job, log):
    """The guard again when the job starts, with the window recorded in the job (never resolved again)."""
    p = job["params"]
    hz = p.get("horizon") or {"kind": "full"}
    h = ({"filter": True, "start": hz["resolved"]["start"], "end": hz["resolved"]["end"]}
         if hz.get("kind", "full") != "full" else {"filter": False})
    if hz.get("criteria"):                       # §9.12: the same criteria as the job's workbook
        h.update(basis="disbursement", **hz["criteria"])
    try:
        sel = GB.resolve(p["period"], p["bank_name"], p["bank_state"], p.get("cert") or None, p.get("location_ids") or None)
    except GB.SelectionError:
        return                                   # the worker reports the identity problem itself
    r = generation_guard(p["period"], sel, h)
    if not r["ok"]:
        raise SystemExit(MG.not_ready(p["period"]) if r.get("not_ready") else
                         MG.refusal(r, f"{sel['bank_name']}, {sel['bank_state']}"))
    if r["limit_mib"] > 0:
        log(f"Memory check: {r['loans']:,} loans ({r['population']}), estimated {r['estimate_mib']:,} MiB; "
            f"available {r['available_mib']:,} MiB of {r['limit_mib']:,} MiB")


def runner(job, job_dir, log):
    """Generate in a separate process (webapp.worker) with a time limit. The web process only streams the worker's log
    and reads its result, so a slow or stuck generation cannot hold the web process; on timeout the worker's whole
    process group is stopped and the job fails with an explicit message."""
    job_dir = Path(job_dir)
    _job_guard(job, log)                                      # rc1 memory guard, before the worker process exists
    for name in ("result.json", "error.txt"):
        (job_dir / name).unlink(missing_ok=True)
    env = dict(os.environ, FBX_APP_DATA=str(settings.APP_DATA_DIR), PYTHONUNBUFFERED="1")
    proc = subprocess.Popen([sys.executable, "-m", "webapp.worker", str(job_dir)], cwd=str(settings.PROJECT_ROOT),
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                            start_new_session=True)
    lines = queue.Queue()

    def pump():                                               # worker output -> queue; None marks the end
        for x in proc.stdout:
            lines.put(x)
        lines.put(None)
    threading.Thread(target=pump, daemon=True).start()
    deadline, done = time.monotonic() + settings.JOB_TIMEOUT, False
    while not done:
        try:
            line = lines.get(timeout=max(0.1, min(1.0, deadline - time.monotonic())))
        except queue.Empty:
            line = ""
        if line is None:
            done = True
        elif line.startswith("LOG "):
            log(line[4:].rstrip("\n"))
        if not done and time.monotonic() > deadline:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            for f in job_dir.glob("*.xlsx"):                  # never leave a partial workbook behind
                f.unlink(missing_ok=True)
            raise SystemExit(f"Not generated: workbook generation exceeded the {settings.JOB_TIMEOUT}-second time "
                             "limit and was stopped. No workbook was produced; try again or contact the administrator.")
    code = proc.wait()
    if code != 0:
        err = job_dir / "error.txt"
        for f in job_dir.glob("*.xlsx"):
            f.unlink(missing_ok=True)
        raise SystemExit(err.read_text(encoding="utf-8") if err.exists() else f"Generation process failed (exit {code}).")
    return json.loads((job_dir / "result.json").read_text(encoding="utf-8"))


jobs = JobManager(runner)


@app.exception_handler(HTTPException)
def http_error(request: Request, exc: HTTPException):
    resp = templates.TemplateResponse(request, "error.html", {"request": request, "detail": exc.detail, "token": "",
                                                               "version": GB.GENERATOR_VERSION}, status_code=exc.status_code)
    return resp


@app.exception_handler(AN.LenderBusy)
def lender_busy(request: Request, exc: AN.LenderBusy):
    """Memory protection (§9.11.2): another lender's records are still in use; retryable, nothing was loaded."""
    headers = {"Retry-After": "30"}
    if "application/json" in request.headers.get("accept", "") or request.url.path.endswith((".csv", ".xlsx")) \
            or "/exact-loan-age/" in request.url.path:
        return JSONResponse({"detail": str(exc), "retryable": True}, status_code=503, headers=headers)
    return templates.TemplateResponse(request, "error.html", {"request": request, "detail": str(exc), "token": "",
                                                               "version": GB.GENERATOR_VERSION}, status_code=503,
                                      headers=headers)


# ---------------------------------------------------------------- pages
@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, period: str = "", q: str = ""):
    current_user(request)
    periods = list(GB.periods())
    if not periods:
        return page(request, "index.html", periods=[], period="", q=q, hits=None, total=0, message=(
            "No SBA FOIA release found in source_data/. Prepare a release with fix_foia.py first."))
    period = period if period in periods else periods[-1]
    hits, total, message = None, 0, None
    if q.strip():
        if len(q.strip()) < 2:
            message = "Type at least 2 characters (part of the bank name, or the FDIC certificate number)."
        else:
            try:
                hits, total = GB.search(period, q)
            except GB.SourceError as e:
                message = f"The selected release cannot be used: {e}"
            if hits == []:
                message = "No bank with eligible loans matches that text. Try a shorter or different spelling."
    return page(request, "index.html", periods=periods, period=period, q=q, hits=hits, total=total, message=message,
                norm=GB.S.norm_id, states=GB.states(period), default_threshold=GB.GC.BENCHMARK_STANDARD_MIN)


@app.get("/api/states")
def api_states(request: Request, period: str):
    current_user(request)
    valid_period(period)
    return [{"state": s, "label": s or "(no state published)", "banks": n} for s, n in GB.states(period)]


@app.get("/api/banks")
def api_banks(request: Request, period: str, state: str):
    current_user(request)
    valid_period(period)
    return GB.banks(period, state)


@app.get("/confirm", response_class=HTMLResponse)
def confirm(request: Request, period: str, name: str, state: str, cert: str = "", loc: list[str] = Query(default=[]),
            threshold: str = ""):
    current_user(request)
    valid_period(period)
    entry = GB.entry(period, name, state)
    if entry is None:
        raise HTTPException(404, "Bank not found in this release.")
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
        error = None
    except GB.SelectionError as e:
        sel, error = None, str(e)
    choose_cert = error is not None and len(entry["certs"]) > 1 and (not cert or GB.S.norm_id(cert) not in entry["certs"])
    links = {c: "/confirm?" + urlencode({"period": period, "name": name, "state": state, "cert": c,
                                         "threshold": threshold})
             for c in entry["certs"] if c}
    return page(request, "confirm.html", period=period, name=name, state=state, cert=cert, loc=loc or [], entry=entry,
                sel=sel, error=error, choose_cert=choose_cert, cert_links=links, threshold=threshold or
                f"{GB.GC.BENCHMARK_STANDARD_MIN:,}", resolution=GB.RESOLUTION_TEXT.get(sel["status"]) if sel else None)


@app.post("/jobs")
def create_job(request: Request, token: str = Form(""), period: str = Form(...), name: str = Form(...),
               state: str = Form(...), cert: str = Form(""), loc: list[str] = Form(default=[]), threshold: str = Form(""),
               horizon: str = Form(""), hstart: str = Form(""), hend: str = Form(""), hpin: str = Form(""), seg: str = Form(""), na: str = Form("")):
    user = current_user(request)
    check_form(request, token)
    valid_period(period)
    t, terr = AN.parse_threshold(threshold)
    if terr:
        raise HTTPException(400, terr)
    try:                                         # resolve again on the server: nothing from the browser is trusted
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError as e:
        raise HTTPException(400, f"Lender identity is ambiguous: {e}")
    try:                                         # Step 6: an invalid horizon is refused, never replaced by Full history
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
    except GB.HZ.HorizonError as e:
        raise HTTPException(400, f"Analysis horizon not valid: {e}")
    r = generation_guard(period, sel, h)          # rc1 memory guard: refused before any generation starts
    if not r["ok"]:
        audit(user, "generation_refused_memory", period=period, bank_name=sel["bank_name"], **{
            k: r.get(k) for k in ("not_ready", "loans", "estimate_mib", "web_mib", "available_mib", "limit_mib")})
        raise HTTPException(409, MG.not_ready(period) if r.get("not_ready") else
                            MG.refusal(r, f"{sel['bank_name']}, {sel['bank_state']}"))
    job = submit_job(user, period, sel, cert, loc, t, h)
    return RedirectResponse(f"/jobs/{job['id']}", status_code=303)


def job_horizon(h):
    """The horizon recorded with a job: the selection the generator resolves again, plus the window the server
    resolved now; the worker refuses to deliver a workbook whose horizon differs from either."""
    crit = ({"criteria": {"threshold": h["threshold"], "segment": h["segment"], "include_na": h["include_na"]}}
            if GB.HZ.is_consolidated(h) else {})     # §9.12: the generator applies the same criteria
    if not h or not h["filter"]:
        return {"kind": "full", **crit}
    return {"kind": h["kind"], "start": h["start"] if h["kind"] == "custom" else None,
            "end": h["end"] if h["kind"] == "custom" else None, "label": h["label"],
            "resolved": {"start": h["start"], "end": h["end"], "as_of": h["as_of"]}, **crit}


def submit_job(user, period, sel, cert, loc, threshold, h=None):
    hz = job_horizon(h)
    job = jobs.submit(user, {"period": period, "bank_name": sel["bank_name"], "bank_state": sel["bank_state"],
                             "cert": cert or None, "location_ids": loc or None, "threshold": threshold,
                             "horizon": hz})
    audit(user, "submit", job=job["id"], period=period, bank_name=sel["bank_name"], bank_state=sel["bank_state"],
          cert=cert or None, threshold=threshold, horizon=hz["kind"], hstart=(hz.get("resolved") or {}).get("start"),
          hend=(hz.get("resolved") or {}).get("end"))
    return job


# ---------------------------------------------------------------- dashboard
VIEWS = ("total", "above", "below", "both")


def _criteria_query(period, name, state, cert, loc, threshold, h=None):
    """Query string of one analysis. A date-filtered horizon travels with it (Step 7): a custom window by its dates, a
    relative one by its kind PLUS the window it resolved to (hpin), so a link can never silently move the window."""
    q = [("period", period), ("name", name), ("state", state), ("cert", cert or "")] + [("loc", x) for x in loc or []] \
        + [("threshold", str(threshold))]
    if h and h.get("filter"):
        q.append(("horizon", h["kind"]))
        if h["kind"] == "custom":
            q += [("hstart", h["start"]), ("hend", h["end"])]
        else:
            q.append(("hpin", f"{h['start']}..{h['end']}"))
    if GB.HZ.is_consolidated(h):                             # §9.12: every link and request carries the criteria
        q += [("seg", h["segment"]), ("na", "1" if h["include_na"] else "0")]
    return urlencode(q)


def resolve_pinned(period, horizon, hstart, hend, hpin="", threshold="", seg="", na=""):
    """The resolved horizon; with hpin (the window a saved analysis or the page on screen resolved to) the resolution
    must give exactly those dates, otherwise HorizonError - the window is never moved silently."""
    h = AN.horizon(period, horizon or "full", hstart or None, hend or None)
    if hpin:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\.\d{4}-\d{2}-\d{2}", hpin) or not h["filter"]:
            raise GB.HZ.HorizonError("the pinned approval window is not valid")
        if f"{h['start']}..{h['end']}" != hpin:
            a, b = hpin.split("..")
            raise GB.HZ.HorizonError(
                f"this analysis covered loans {GB.HZ.verb(h)} {a} to {b}, but '{h['label']}' now resolves to {h['start']} to "
                f"{h['end']} for this release. It is not shown with a different window; choose the analysis horizon "
                f"again, or open the saved analysis to see its figures as saved")
    if not settings.CONSOLIDATED_CRITERIA:
        return h
    t, terr = AN.parse_threshold(threshold)                  # §9.12: segment and N/A option of the analysis
    if (na or "0") not in ("0", "1"):
        raise GB.HZ.HorizonError("the N/A industry option must be 0 (excluded) or 1 (included)")
    return AN.criteria(h, GB.GC.BENCHMARK_STANDARD_MIN if terr else t, seg or "total", na == "1")


def with_loan_age(payload):
    """Approved methodology (client decision 2, 8 December 2026; settings.APPROVED_METHODOLOGY): a shallow copy of the
    payload with the cumulative-by-loan-age block (webapp/loan_age.py) for display, derived from the payload's own
    static pool (a saved analysis: its frozen static pool). The payload is not changed, so saved records, audit
    downloads and workbooks never carry it. Kill switch: the payload itself."""
    if not M.approved() or payload.get("empty") or not payload.get("static_pool"):
        return payload
    return dict(payload, loan_age=LAG.panel(payload["static_pool"]))


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, period: str, name: str, state: str, cert: str = "",
              loc: list[str] = Query(default=[]), threshold: str = "", view: str = "both", tab: str = "overview",
              horizon: str = "", hstart: str = "", hend: str = "", hpin: str = "", seg: str = "", na: str = "", la_ind: str = "", la_na: str = "",
              cpr_n: str = ""):
    user = current_user(request)
    valid_period(period)
    t, terr = AN.parse_threshold(threshold)
    try:                                                   # exact loan-age SBA benchmark options (approved view only)
        exact = AN.exact_options(la_ind, la_na)
    except ValueError as e:
        raise HTTPException(400, str(e))
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        return RedirectResponse("/confirm?" + urlencode({"period": period, "name": name, "state": state,
                                                         "cert": cert, "threshold": threshold}), status_code=303)
    if terr:
        t = GB.GC.BENCHMARK_STANDARD_MIN
    form = {"period": period, "name": name, "state": state, "cert": cert, "loc": loc, "threshold": f"{t:,}",
            "horizon": horizon or "full", "hstart": hstart, "hend": hend, "cpr_n": cpr_n.strip()[:12]}
    # Step 5: the analysis horizon. An invalid selection is rejected with its reason and no figures; it never falls
    # back to Full history (6A). Step 7: a pinned window (hpin) must resolve to exactly the same dates.
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
        herr = None
    except GB.HZ.HorizonError as e:
        h, herr = None, str(e)
    if h and h["filter"] and h["kind"] != "custom":
        form["hpin"] = f"{h['start']}..{h['end']}"          # Save / Excel post the window shown on this page
    if h and GB.HZ.is_consolidated(h):                       # §9.12: every form of the page carries the criteria
        form.update(seg=h["segment"], na="1" if h["include_na"] else "0")
    payload = AN.compute(period, sel, t, h, exact=exact) if h else AN.criteria_only(period, sel, t, herr)
    if M.approved() and h and not GB.HZ.is_consolidated(h):          # R-5 (approved 8 December 2026): display copy only (never saved or audited)
        payload = NX.display_payload(period, sel, payload, h)
    payload = ICPR.display_payload(payload, cpr_n)   # Annual Implied CPR (C-12 population, C-13 N): display copy, last
    audit(user, "dashboard", period=period, bank_name=sel["bank_name"], bank_state=sel["bank_state"],
          cert=sel["cert"], threshold=t, horizon=(h or {}).get("kind"), hstart=(h or {}).get("start"),
          hend=(h or {}).get("end"), horizon_error=herr)
    return page(request, "dashboard.html", payload=payload, data=json.dumps(page_data(payload), default=str),
                view=view if view in VIEWS else "both", tab=tab, threshold_error=terr, saved=None,
                horizon_error=herr, horizon_kinds=[(k, GB.HZ.LABELS[k]) for k in GB.HZ.KINDS],
                form=form, query=_criteria_query(period, name, state, cert, loc, t, h),
                crit=h if h and GB.HZ.is_consolidated(h) else None, segments=GB.HZ.SEGMENT_LABELS)


CHIPS = ((150000, "$150K"), (350000, "$350K"), (500000, "$500K"), (1000000, "$1M"), (1250000, "$1.25M"))


def _compare_page(request, *, period, periods, t, terr, columns, problems, too_many, keys, tab, h, mode,
                  saved_items=None, compat=None, horizon_error=None, form_h=None):
    any_pre = any(c["pre"] for c in columns)
    partial_year = next((c["_partial_year"] for c in columns if c.get("_partial_year")), None)
    recent_from = next((c["_recent_from"] for c in columns if c.get("_recent_from")), None)
    la = CMP.loan_age(columns)                 # pending methodology: None unless the flag is on (live comparison only)
    if la:                                     # R-17: implied CPR of each lender's displayed pooled prepayment curve
        la["cpr_rows"] = ICPR.compare_rows(columns, len(la["measures"][0]["rows"]))
    extra = {"loan_age": la, "loan_age_data": json.dumps(la["chart"])} if la else {}
    return page(request, "compare.html", periods=periods, period=period, threshold=f"{t:,}", t=t, threshold_error=terr,
                columns=columns, problems=problems, too_many=too_many, max_lenders=CMP.MAX_LENDERS,
                bench_groups=CMP.bench_groups(columns), bench_measures=CMP.BENCH_MEASURES, small_sample=CMP.SMALL_SAMPLE,
                primary=CMP.PRIMARY, tab=tab if tab in ("lenders", "benchmark", "trends") else "lenders",
                measures=CMP.MEASURES, diff_keys=CMP.DIFF_KEYS, any_pre=any_pre, severity_note=AN.IN.SEVERITY_NOTE,
                pv=GB.HZ.verb(h), cons_on=settings.CONSOLIDATED_CRITERIA,
                keys=keys, partial_year=partial_year, W=CMP.scope(h), mode=mode, saved_items=saved_items or [],
                compat=compat, horizon_error=horizon_error, form_h=form_h or {"horizon": "full"},
                horizon_kinds=[(k, GB.HZ.LABELS[k]) for k in GB.HZ.KINDS],
                chart_data=json.dumps({"lenders": [{"name": c["name"], "state": c["state"], "cert": c["cert"],
                                                    "color": c["color"], **c["series"]} for c in columns],
                                       "partial_year": partial_year, "recent_from": recent_from,
                                       "small_sample": CMP.SMALL_SAMPLE}),
                chips=CHIPS, cre_all=bool(columns) and all(c.get("provisional_cre") for c in columns),
                na_note=M.BENCHMARK_NA_NOTE if M.approved() and columns and not GB.HZ.is_consolidated(h) else None, **extra)


@app.get("/compare", response_class=HTMLResponse)
def compare(request: Request, period: str = "", threshold: str = "", l: list[str] = Query(default=[]),
            tab: str = "lenders", horizon: str = "", hstart: str = "", hend: str = "", hpin: str = "", seg: str = "", na: str = ""):
    """Several lenders side by side: each column is that lender's own dashboard payload (AN.compute, same cache), with
    its own industry-matched SBA benchmark. Nothing is aggregated across lenders. Step 7: one analysis horizon,
    resolved once for the release, applies to every column (an invalid one shows no figures, never Full history)."""
    user = current_user(request)
    periods = list(GB.periods())
    period = period if period in periods else periods[-1]
    t, terr = AN.parse_threshold(threshold)
    if terr:
        t = GB.GC.BENCHMARK_STANDARD_MIN
    form_h = {"horizon": horizon or "full", "hstart": hstart, "hend": hend, "seg": seg or "total", "na": na or "0",
              "criteria": settings.CONSOLIDATED_CRITERIA}
    try:
        h, herr = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na), None
    except GB.HZ.HorizonError as e:
        h, herr = None, str(e)
    wanted, seen = [], set()
    for x in l:
        p = CMP.parse_lender(x)
        if p and (p["state"], p["cert"], p["name"]) not in seen:
            seen.add((p["state"], p["cert"], p["name"]))
            wanted.append(p)
    too_many = len(wanted) > CMP.MAX_LENDERS
    wanted = wanted[:CMP.MAX_LENDERS]
    columns, problems = [], []
    extra = [("horizon", h["kind"])] + ([("hstart", h["start"]), ("hend", h["end"])] if h["kind"] == "custom" else
                                        [("hpin", f"{h['start']}..{h['end']}")]) if h and h["filter"] else []
    if h and GB.HZ.is_consolidated(h):           # §9.12: the dashboards linked from the columns use the same criteria
        extra += [("seg", h["segment"]), ("na", "1" if h["include_na"] else "0")]
    for p in wanted if h else []:
        key = CMP.lender_key(p["state"], p["cert"], p["name"])
        try:
            sel = GB.resolve(period, p["name"], p["state"], p["cert"] or None, None)
        except GB.SelectionError as e:
            entry = GB.entry(period, p["name"], p["state"])
            certs = [c for c in (entry or {}).get("certs", []) if c and c != p["cert"]]
            problems.append({"name": p["name"], "state": p["state"], "key": key, "error": str(e),
                             "choices": [(c, CMP.lender_key(p["state"], c, p["name"])) for c in certs]})
            continue
        except Exception as e:                    # unknown bank / unusable release: report it, keep other lenders
            problems.append({"name": p["name"], "state": p["state"], "key": key, "error": str(e), "choices": []})
            continue
        payload = AN.compute(period, sel, t, h)
        if payload.get("empty"):                  # no loans in the window: no column (never a column of zeros)
            problems.append({"name": p["name"], "state": p["state"], "key": key, "choices": [],
                             "error": f"no eligible loan was {GB.HZ.verb(h)} in the selected period ({h['start']} to {h['end']})"})
            continue
        col = CMP.column(payload, period, p["cert"], t, extra)
        col.update(color=CMP.COLORS[len(columns)], _partial_year=payload.get("partial_year"),
                   _recent_from=(payload.get("seasoning") or {}).get("recent_from"))
        if M.approved():
            col["_loan_age"] = with_loan_age(payload).get("loan_age")
        columns.append(col)
    if columns:
        audit(user, "compare", period=period, threshold=t, horizon=h["kind"], hstart=h["start"] if h["filter"] else None,
              hend=h["end"] if h["filter"] else None, lenders=[(c["name"], c["state"], c["cert"]) for c in columns])
    keys = [CMP.lender_key(p["state"], p["cert"], p["name"]) for p in wanted]
    return _compare_page(request, period=period, periods=periods, t=t, terr=terr, columns=columns, problems=problems,
                         too_many=too_many, keys=keys, tab=tab, h=h, mode="live", horizon_error=herr, form_h=form_h)


@app.get("/compare/saved", response_class=HTMLResponse)
def compare_saved(request: Request, a: list[str] = Query(default=[]), tab: str = "lenders"):
    """Saved analyses side by side, from their FROZEN figures. They are shown together only when their analytical
    bases are identical (release and source files, reporting date, approval window, threshold, calculation versions);
    otherwise every difference is listed with its reason and no figures are shown. Nothing is recalculated or
    normalised; the saved records are only read."""
    user = current_user(request)
    ids = list(dict.fromkeys(x for x in a if x))
    if len(ids) < 2:
        raise HTTPException(400, "Select two or more saved analyses to compare.")
    if len(ids) > CMP.MAX_LENDERS:
        raise HTTPException(400, f"Up to {CMP.MAX_LENDERS} saved analyses can be compared at once.")
    items = []
    for i in ids:
        x = SV.load(i)
        if x is None:
            raise HTTPException(404, "Saved analysis not found.")
        if x["owner"] != user:
            raise HTTPException(403, "This analysis belongs to another user.")
        bad = SV.integrity(x, jobs.load(x["job_id"]))
        if bad:
            raise HTTPException(409, "A selected saved analysis cannot be used: " + "; ".join(bad) + ".")
        c = x["criteria"]
        items.append({"id": x["id"], "a": x, "basis": SV.basis_of(x), "created": x["created"],
                      "title": f"{c['bank_name']}, {c['bank_state']} (saved {x['created'].replace('T', ' ')[:16]})"})
    compat = CMP.compatibility(items)
    b0 = items[0]["basis"]
    columns, problems = [], []
    if compat["ok"]:
        for it in items:
            x = it["a"]
            try:
                col = CMP.column(x["payload"], x["criteria"]["period"], x["criteria"]["cert"], x["criteria"]["threshold"],
                                 dashboard=f"/analyses/{x['id']}")
            except (KeyError, TypeError):
                problems.append({"name": x["criteria"]["bank_name"], "state": x["criteria"]["bank_state"], "key": "",
                                 "choices": [], "error": "this saved analysis was saved by an earlier dashboard version "
                                                         "and lacks figures the comparison needs; it is not changed"})
                continue
            col.update(color=CMP.COLORS[len(columns)], _partial_year=x["payload"].get("partial_year"),
                       _recent_from=(x["payload"].get("seasoning") or {}).get("recent_from"), saved=it["title"])
            if M.approved():                      # derived from the frozen static pool (nothing recalculated)
                col["_loan_age"] = with_loan_age(x["payload"]).get("loan_age")
            columns.append(col)
    audit(user, "compare_saved", analyses=ids, compatible=compat["ok"], reasons=compat["reasons"])
    periods = list(GB.periods())
    h = b0["horizon"] if compat["ok"] else None
    return _compare_page(request, period=b0["release"]["period"] or "", periods=periods,
                         t=b0["threshold"] if isinstance(b0["threshold"], int) else 0, terr=None, columns=columns,
                         problems=problems, too_many=False, keys=[], tab=tab, h=h, mode="saved",
                         saved_items=items, compat=compat)


@app.post("/analyses")
def save_analysis(request: Request, token: str = Form(""), period: str = Form(...), name: str = Form(...),
                  state: str = Form(...), cert: str = Form(""), loc: list[str] = Form(default=[]),
                  threshold: str = Form(""), view: str = Form("both"), horizon: str = Form(""),
                  hstart: str = Form(""), hend: str = Form(""), hpin: str = Form(""), seg: str = Form(""), na: str = Form(""),
                  cpr_n: str = Form(""), sba_ind: str = Form(""), sba_n: str = Form("")):
    """Step 7: saves the analysis under its analysis horizon (Full history when none is selected). The horizon is
    resolved on the server, must match the window shown when one is pinned, and is recorded both as selected and as
    resolved. An invalid or empty selection saves nothing (never Full history instead)."""
    user = current_user(request)
    check_form(request, token)
    valid_period(period)
    t, terr = AN.parse_threshold(threshold)
    if terr:
        raise HTTPException(400, terr)
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError as e:
        raise HTTPException(400, f"Lender identity is ambiguous: {e}")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
    except GB.HZ.HorizonError as e:
        raise HTTPException(400, f"Analysis horizon not valid: {e}. Nothing was saved.")
    payload = AN.saved_payload(AN.compute(period, sel, t, h, provisional=False))   # Stream D: confirmed figures only
    if payload.get("empty"):
        raise HTTPException(400, f"Not saved: no eligible loan of {sel['bank_name']} was {GB.HZ.verb(h)} in the selected "
                                 f"period ({h['start']} to {h['end']}). Nothing was saved and no workbook was generated.")
    n_saved = None                                   # C-13: the Average Implied CPR's N, recorded with the analysis
    if M.approved():
        acpr = ICPR.annual(payload.get("prepayment"), h, empty=payload.get("empty"), n=cpr_n)
        ni = (acpr or {}).get("n_input")
        if ni and ni["message"]:
            raise HTTPException(400, "Not saved: " + ni["message"].replace(" is shown.", " would be shown.") +
                                " Nothing was saved and no workbook was generated.")
        n_saved = ni["selected"] if ni else None
    sba_saved = None                                 # the SBA industry section's industry and N (16 December 2026)
    if M.approved() and (sba_ind or sba_n.strip()):
        try:
            _, sec = AN.sba_industry(period, sel, h, sba_ind or None)
        except ValueError as e:
            raise HTTPException(400, f"Not saved: {e} Nothing was saved and no workbook was generated.")
        sv = ICPR.sba_view(sec, h, sba_n, sba_ind or None)
        si = (sv.get("annual") or {}).get("n_input")
        if si and si["message"]:
            raise HTTPException(400, "Not saved (SBA industry section): " + si["message"].replace(" is shown.", " would be shown.")
                                + " Nothing was saved and no workbook was generated.")
        sba_saved = {"industry": sba_ind, "n": si["selected"] if si else None}
    job = submit_job(user, period, sel, cert, loc, t, h)
    selection = {"kind": h["kind"], "start": hstart or None, "end": hend or None} if h["kind"] == "custom" \
        else {"kind": h["kind"]}
    a = SV.save(user, payload, job["id"], view if view in VIEWS else "both", selection, cpr_n=n_saved, sba=sba_saved)
    audit(user, "save_analysis", analysis=a["id"], job=job["id"], period=period, bank_name=sel["bank_name"],
          bank_state=sel["bank_state"], cert=sel["cert"], threshold=t, horizon=h["kind"],
          hstart=h["start"] if h["filter"] else None, hend=h["end"] if h["filter"] else None, cpr_n=n_saved, sba=sba_saved)
    return RedirectResponse(f"/analyses/{a['id']}", status_code=303)


@app.get("/analyses", response_class=HTMLResponse)
def analyses(request: Request):
    user = current_user(request)
    items = SV.listing(user)
    for a in items:
        a["job"] = jobs.load(a["job_id"])
    return page(request, "analyses.html", items=items)


@app.get("/analyses/{analysis_id}", response_class=HTMLResponse)
def open_analysis(request: Request, analysis_id: str, view: str = "", tab: str = "overview", cpr_n: str = ""):
    """Reopens the frozen figures exactly as saved - never recalculated, whatever the current release or version.
    Step 7: the recorded basis is checked against the saved figures and the workbook job; a mismatch is refused.
    Version identifiers that changed since saving are shown; an analysis saved before Step 7 opens as Full history."""
    user = current_user(request)
    a = SV.load(analysis_id)
    if a is None:
        raise HTTPException(404, "Saved analysis not found.")
    if a["owner"] != user:
        raise HTTPException(403, "This analysis belongs to another user.")
    job = jobs.load(a["job_id"])
    problems = SV.integrity(a, job)
    if problems:
        audit(user, "open_analysis_refused", analysis=a["id"], problems=problems)
        raise HTTPException(409, "This saved analysis cannot be opened: " + "; ".join(problems) + ". The record has not "
                                 "been changed.")
    c, b = a["criteria"], SV.basis_of(a)
    if "insights" not in a["payload"]:                # saved before the summary existed: derive from frozen figures
        a["payload"]["insights"] = AN.IN.build(a["payload"])
    loc = c["location_ids"] if c["status"] == "RESTRICTED_TO_LOCATION_IDS" else []
    hz = b["horizon"]
    audit(user, "open_analysis", analysis=a["id"])
    n = cpr_n if cpr_n.strip() else a.get("cpr_n")   # C-13: the link's N, else the N saved with the analysis
    shown = ICPR.display_payload(a["payload"], n)    # Annual Implied CPR (C-12: frozen prepayment section); record unchanged
    return page(request, "dashboard.html", payload=shown, data=json.dumps(shown, default=str),
                view=view if view in VIEWS else a["view"], tab=tab, threshold_error=None,
                saved={"id": a["id"], "created": a["created"], "job": job, "basis": b, "legacy": not a.get("basis"),
                       "sba_industry": a.get("sba_industry"), "sba_n": a.get("sba_n"),
                       "version_changes": SV.version_changes(b, AN.current_versions()),
                       "methodology_note": M.SAVED_NOTE if M.approved() else None},
                form={"period": c["period"], "name": c["bank_name"], "state": c["bank_state"], "cert": c["cert"] or "",
                      "loc": loc, "threshold": f"{c['threshold']:,}"},
                query=_criteria_query(c["period"], c["bank_name"], c["bank_state"], c["cert"], loc, c["threshold"],
                                      hz if hz["filter"] else None))


# ------------------------------------------------------------------------------------------------------------------
# Executive / Lender view, Analyst evidence view and Lender claims assessment (local demonstration).
# All three read the same frozen Saved Analysis through the same evidence pack (webapp/presentation.py); nothing here
# calculates a financial figure, and nothing is sent to any external service.
EV_ID = re.compile(r"^EV-[0-9a-f]{24}$")


def owned_analysis(request, analysis_id):
    user = current_user(request)
    a = SV.load(analysis_id)
    if a is None:
        raise HTTPException(404, "Saved analysis not found.")
    if a["owner"] != user:
        raise HTTPException(403, "This analysis belongs to another user.")
    return user, a


def insight_analysis(request, analysis_id):
    """The Executive summary, Analyst evidence, Claims assessment and Benchmark Intelligence views describe a
    Full-history analysis (their wording, evidence pack and clean-room validation assume every approval year). An
    analysis saved under a date-filtered horizon is refused there with the reason, rather than shown with wording that
    misdescribes its period (H-4, open). Its dashboard, workbook and comparison are available."""
    user, a = owned_analysis(request, analysis_id)
    h = SV.basis_of(a)["horizon"]
    if h["filter"]:
        raise HTTPException(409, f"This view is not yet available for an analysis saved with an analysis horizon "
                                 f"({h['label']}: loans {GB.HZ.verb(h)} {h['start']} to {h['end']}). Its wording and evidence "
                                 f"checks are written for Full history and would misdescribe the selected period. Open "
                                 f"the saved analysis dashboard (/analyses/{a['id']}) or its Excel workbook instead.")
    return user, a


def _validations(analysis_id):
    """Stored clean-room validation records of one analysis (integrity-checked; an altered file is refused)."""
    try:
        return CR.load_records(str(settings.APP_DATA_DIR), analysis_id)
    except Exception as e:                                   # noqa: BLE001 - reported, never silently ignored
        raise HTTPException(409, f"A stored validation record failed its integrity check: {e}")


def _switcher(user, current):
    return [{"id": x["id"], "label": f"{x['criteria']['bank_name']}, {x['criteria']['bank_state']} - "
             f"{x['criteria']['as_of']} - ${x['criteria']['threshold']:,} - saved {x['created'].replace('T', ' ')[:16]}",
             "current": x["id"] == current}
            for x in SV.listing(user) if not x["basis"]["horizon"]["filter"]]       # Full-history analyses only


@app.get("/analyses/{analysis_id}/executive", response_class=HTMLResponse)
def executive_view(request: Request, analysis_id: str, mode: str = ""):
    user, a = insight_analysis(request, analysis_id)
    model = PR.build(a, validations=_validations(a["id"]))
    audit(user, "executive_view", analysis=a["id"], mode=mode or "standard")
    if mode == "present":
        # presentation mode receives ONLY the allow-listed subset; the full model never reaches the template
        return page(request, "present.html", present=PR.presentation(model))
    return page(request, "executive.html", m=model, analyses=_switcher(user, a["id"]), section="executive")


@app.get("/analyses/{analysis_id}/evidence", response_class=HTMLResponse)
def evidence_view(request: Request, analysis_id: str, ev: list[str] = Query(default=[])):
    user, a = insight_analysis(request, analysis_id)
    vals = _validations(a["id"])
    model = PR.build(a, validations=vals, lookup=[x for x in ev[:20] if EV_ID.match(x)])
    model["sections"] = ES.build_sections(model, PR.pack_for(a, vals))        # same pack, regrouped like the dashboard
    audit(user, "evidence_view", analysis=a["id"])
    return page(request, "evidence.html", m=model, analyses=_switcher(user, a["id"]), section="evidence")


@app.get("/analyses/{analysis_id}/claims", response_class=HTMLResponse)
def claims_view(request: Request, analysis_id: str, claim: str = "", preset: str = "", metric: str = "",
                population: str = "", period: str = ""):
    user, a = insight_analysis(request, analysis_id)
    vals = _validations(a["id"])
    model = PR.build(a, validations=vals)
    presets = dict(CA.PRESETS)
    text = presets.get(preset, claim)[:500]
    result = None
    if text or preset or claim:
        result = CA.assess(PR.pack_for(a, vals), text, {"metric": metric if metric in CA.METRICS else "",
                                                  "population": population if population in CA.POPULATIONS else "",
                                                  "period": period if re.fullmatch(r"\d{4}-\d{2}-\d{2}", period) else ""})
        audit(user, "claim_assessment", analysis=a["id"], assessment=result["assessment_id"], outcome=result["outcome"])
    return page(request, "claims.html", m=model, analyses=_switcher(user, a["id"]), section="claims",
                presets=CA.PRESETS, text=text, result=result,
                chosen={"metric": metric, "population": population, "period": period})


# ------------------------------------------------------------------------------------------------------------------
# Loan-level drill-down (Phase 1). The loans behind one displayed figure, from the same eligible rows and definitions
# as the dashboard (webapp/lending_activity.py). Borrower name and street are never returned. Every response states the
# population and whether the loans reproduce the displayed aggregate.
def _loans_json(user, period, sel, dim, value, displayed_activity, context, horz=None):
    """horz: the analysis horizon of the displayed figures (Step 7 fix): under a date-filtered horizon only loans
    approved in its window are listed, so the drill-down reconciles with the figures on screen, not Full history."""
    if dim not in LA.DIMENSIONS or not value or len(value) > 300:
        raise HTTPException(400, "Unknown drill-down selection.")
    ext, _ = AN.bank_data(period, sel)
    rows = (GB.HZ.select_disclosed(ext["rows"], horz)[0] if horz and (horz.get("filter") or GB.HZ.is_consolidated(horz))
            else ext["rows"])
    sm = AN.status_map()
    shown_as_of = (displayed_activity or {}).get("as_of")
    as_of = date.fromisoformat(shown_as_of) if shown_as_of else GB.S.snapshot_as_of(
        GB.S.build_lists(ext["rows"])["as_of_values"], GB.period_date(period))
    data = LA.loan_rows(LA.select(rows, sm, dim, value, as_of=as_of), sm)
    agg = LA.aggregate(displayed_activity, dim, value)
    checks = LA.reconcile(data["totals"], agg)
    audit(user, "loan_drilldown", context=context, bank_name=sel["bank_name"], bank_state=sel["bank_state"],
          dim=dim, value=value, loans=data["totals"]["loans"])
    return JSONResponse({"dimension": dim, "value": value, "selection": LA.describe(dim, value),
                         "population": LA.population_text(horz),
                         "bank": f"{sel['bank_name']}, {sel['bank_state']}",
                         "as_of": (displayed_activity or {}).get("as_of", ""), "columns": data["columns"],
                         "loans": data["loans"], "totals": data["totals"], "displayed": agg,
                         "reconciles": bool(checks) and all(checks.values()), "checks": checks,
                         "hidden_fields": list(LA.HIDDEN_FIELDS),
                         "amounts": "original approval amounts and gross charge-offs; not current balances"})


@app.get("/dashboard/loans")
def dashboard_loans(request: Request, period: str, name: str, state: str, dim: str, value: str, cert: str = "",
                    loc: list[str] = Query(default=[]), threshold: str = "", horizon: str = "", hstart: str = "",
                    hend: str = "", hpin: str = "", seg: str = "", na: str = ""):
    user = current_user(request)
    valid_period(period)
    t, terr = AN.parse_threshold(threshold)
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        raise HTTPException(400, "Lender identity is ambiguous.")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
    except GB.HZ.HorizonError as e:
        raise HTTPException(400, f"Analysis horizon not valid: {e}")
    payload = AN.compute(period, sel, GB.GC.BENCHMARK_STANDARD_MIN if terr else t, h, provisional=False)
    return _loans_json(user, period, sel, dim, value, payload.get("activity"), "dashboard", h)


@app.get("/dashboard/prepayment/industries")
def dashboard_prepayment_industries(request: Request, period: str, name: str, state: str, year: int, cert: str = "",
                                    loc: list[str] = Query(default=[]), horizon: str = "", hstart: str = "",
                                    hend: str = "", hpin: str = "", threshold: str = "", seg: str = "", na: str = ""):
    """Prepayments, By industry: one selected year on request (the page holds only the last complete year)."""
    current_user(request)
    valid_period(period)
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        raise HTTPException(400, "Lender identity is ambiguous.")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
    except GB.HZ.HorizonError as e:
        raise HTTPException(400, f"Analysis horizon not valid: {e}")
    try:
        res = AN.prepayment_industry_year(period, sel, h, year)
    except ValueError as e:
        raise HTTPException(400, str(e))
    res = NX.industry_year_view(res)      # decision 1: the same industries as the page's default year (live only)
    return dict(res, source="Calculated on request from the release")


@app.get("/dashboard/exact-loan-age/section")
def dashboard_exact_loan_age_section(request: Request, period: str, name: str, state: str, cert: str = "",
                                     loc: list[str] = Query(default=[]), threshold: str = "", horizon: str = "",
                                     hstart: str = "", hend: str = "", hpin: str = "", seg: str = "", na: str = "", la_ind: str = "", la_na: str = ""):
    """Exact loan age: the card's section (lender total and vintages, SBA benchmark total), calculated when the card is
    opened rather than with every dashboard (memory, §9.11). Approved methodology only; no borrower data."""
    current_user(request)
    valid_period(period)
    if not M.approved():
        raise HTTPException(404, "Not available.")
    t, terr = AN.parse_threshold(threshold)
    if terr:
        t = GB.GC.BENCHMARK_STANDARD_MIN
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        raise HTTPException(400, "Lender identity is ambiguous.")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
        mode, inc = AN.exact_options(la_ind, la_na)
    except (GB.HZ.HorizonError, ValueError) as e:
        raise HTTPException(400, str(e))
    return AN.exact_section(period, sel, t, h, mode, inc)


@app.get("/dashboard/exact-loan-age/industries")
def dashboard_exact_loan_age_industries(request: Request, period: str, name: str, state: str, m: str = "cum_prepay",
                                        cert: str = "", loc: list[str] = Query(default=[]), horizon: str = "",
                                        hstart: str = "", hend: str = "", hpin: str = "", threshold: str = "", seg: str = "", na: str = ""):
    """Exact loan age, lender By industry: one measure on request (the page holds only the vintages). Approved
    methodology only; no borrower data."""
    current_user(request)
    valid_period(period)
    if not M.approved():
        raise HTTPException(404, "Not available.")
    if m not in EXL.MEASURES:
        raise HTTPException(400, f"Measure must be one of {', '.join(EXL.MEASURES)}.")
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        raise HTTPException(400, "Lender identity is ambiguous.")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
    except GB.HZ.HorizonError as e:
        raise HTTPException(400, f"Analysis horizon not valid: {e}")
    return {"measure": m, "rows": AN.exact_industries(period, sel, h, m), "source": "Calculated on request from the release"}


@app.get("/dashboard/exact-loan-age.csv")
def dashboard_exact_loan_age_csv(request: Request, period: str, name: str, state: str, cert: str = "",
                                 loc: list[str] = Query(default=[]), horizon: str = "", hstart: str = "", hend: str = "",
                                 hpin: str = "", threshold: str = "", seg: str = "", na: str = "", la_ind: str = "", la_na: str = ""):
    """Exact loan-age tables (FalconBridge workbook tabs CumPrepay_by_LoanAge / CumChgOff_by_LoanAge) as one CSV: the
    lender's Total, vintage and industry rows and the SBA benchmark total of the selected options, with the counts and
    amounts behind every percentage. Approved methodology only; computed on request; no borrower data."""
    user = current_user(request)
    valid_period(period)
    if not M.approved():
        raise HTTPException(404, "Not available.")
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        raise HTTPException(400, "Lender identity is ambiguous.")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
        mode, inc = AN.exact_options(la_ind, la_na)
    except (GB.HZ.HorizonError, ValueError) as e:
        raise HTTPException(400, str(e))
    res = AN.exact_tables(period, sel, h, mode, inc)
    audit(user, "exact_loan_age_csv", period=period, bank_name=sel["bank_name"], bank_state=sel["bank_state"],
          cert=sel["cert"], horizon=h.get("kind"), hstart=h.get("start"), hend=h.get("end"), la_ind=mode, la_na=inc)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["FalconBridge SBA dashboard - exact loan-age tables", EXL.LABEL])
    w.writerow(["Lender", sel["bank_name"], sel["bank_state"], sel["cert"] or ""])
    w.writerow(["As-of date", res["as_of"].isoformat(), "Analysis horizon", h.get("description") or h.get("label")])
    w.writerow(["Method", EXL.CONVENTION])
    w.writerow(["Lender population", res["population"]["lender"]])
    w.writerow(["SBA population", res["population"]["sba"]])
    d = res["sba"]["disclosure"]
    w.writerow(["SBA loans left out", f"no readable {GB.HZ.date_field(h)} under the horizon: {d['no_approval_date']['loans']} "
                f"(${d['no_approval_date']['orig']:,.2f})", f"N/A or missing NAICS: {d['na']['loans']} (${d['na']['orig']:,.2f})"])
    w.writerow([])
    cols = ["Population", "Group type", "Group", "Group loans", "Group original amount", "Age (years)",
            "Loans at least this old", "Original amount (denominator)", "Paid in full within age (original amount)",
            "Charged off within age (original amount)", "Gross charge-off amount within age",
            "Cumulative prepayment %", "Cumulative default %", "Cumulative gross charge-off %",
            "Average annual CPR through age", "Average annual CDR through age", "Contributing vintages",
            "Limited vintage coverage", "Small sample", "Historical payoff dates: understated", "Includes pre-2005 loans"]
    w.writerow(cols)

    def rows_of(pop, kind, name, g):
        for a in g["ages"]:
            w.writerow([pop, kind, name, g["loans"], f"{g['orig']:.2f}", a["age"], a["loans"], f"{a['orig']:.2f}",
                        f"{a['prepaid']:.2f}", f"{a['default_orig']:.2f}", f"{a['gross_co']:.2f}",
                        repr(a["cum_prepay"]), repr(a["cum_default"]), repr(a["cum_gross_co"]),
                        "" if a["cpr"] is None else repr(a["cpr"]), "" if a["cdr"] is None else repr(a["cdr"]),
                        a["vintages"], a["limited"], a["small"], a["pif_warn"], a["pif_info"]])
        if not g["ages"]:
            w.writerow([pop, kind, name, g["loans"], f"{g['orig']:.2f}"] + [""] * (len(cols) - 5))
    L = res["lender"]
    rows_of("Lender", "Total", "Total", L["total"])
    for v in sorted(L["vintage"], key=lambda x: (x == EXL.DX, -x if isinstance(x, int) else 0)):   # newest first
        rows_of("Lender", "Vintage", v, L["vintage"][v])
    for n in EXL.industry_order(L["industry"]):                    # the workbook's order, as on the page
        rows_of("Lender", "Industry", n, L["industry"][n])
    rows_of("SBA benchmark", "Total", "Total", res["sba"]["total"])
    fname = re.sub(r"[^A-Za-z0-9]+", "_", f"{sel['bank_name']}_{sel['bank_state']}_{period}_exact_loan_age").strip("_")
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'})


def _json_refusal(status, detail):
    """A refusal of the SBA industry section's on-request routes, as JSON so the page can state the reason."""
    return JSONResponse({"detail": detail}, status_code=status)


@app.get("/dashboard/prepayment/sba-industry")
def dashboard_sba_industry(request: Request, period: str, name: str, state: str, cert: str = "",
                           loc: list[str] = Query(default=[]), horizon: str = "", hstart: str = "", hend: str = "",
                           hpin: str = "", threshold: str = "", seg: str = "", na: str = "", industry: str = "",
                           sba_n: str = ""):
    """SBA-only industry section (client request 16 December 2026), on request: the lender's industries under the
    page's criteria (the dropdown) and the selected industry's SBA figures, every N's average included (N then changes
    on the page without a request). industry "" = All Industries. Nothing is stored."""
    current_user(request)
    valid_period(period)
    if not M.approved():
        return _json_refusal(404, "Not available.")
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        return _json_refusal(400, "Lender identity is ambiguous.")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
    except GB.HZ.HorizonError as e:
        return _json_refusal(400, f"Analysis horizon not valid: {e}")
    t, terr = AN.parse_threshold(threshold)          # the threshold exactly as the dashboard route resolves it
    if terr:
        t = GB.GC.BENCHMARK_STANDARD_MIN
    try:
        industries, sec = AN.sba_industry(period, sel, h, industry or None, threshold=t)
    except ValueError as e:
        return _json_refusal(400, str(e))
    return {"industries": industries, "view": ICPR.sba_view(sec, h, sba_n, industry or None),
            "source": "Calculated on request from the release"}


@app.get("/analyses/{analysis_id}/prepayment/sba-industry")
def analysis_sba_industry(request: Request, analysis_id: str, industry: str | None = None, sba_n: str = ""):
    """The same for a saved analysis: calculated on request from the source release with the saved criteria and
    frozen AsOfDate, only when that source is provably the one the analysis was saved from (saved_source_problems);
    otherwise refused with the reason (never a newer dataset). industry None = the industry saved with the analysis."""
    user, a = owned_analysis(request, analysis_id)
    if not M.approved():
        return _json_refusal(404, "Not available.")
    c = a["criteria"]
    if industry is None:
        industry = a.get("sba_industry") or ""
    try:
        sel = GB.resolve(c["period"], c["bank_name"], c["bank_state"], c["cert"] or None,
                         c["location_ids"] if c["status"] == "RESTRICTED_TO_LOCATION_IDS" else None)
    except GB.SelectionError:
        return _json_refusal(409, "The saved lender identity no longer resolves in this release.")
    horz = (a["payload"].get("criteria") or {}).get("horizon") or SV.basis_of(a)["horizon"]
    ext, _ = AN.bank_data(c["period"], sel)
    rows = (GB.HZ.select_disclosed(ext["rows"], horz)[0] if horz.get("filter") or GB.HZ.is_consolidated(horz)
            else ext["rows"])
    problems, _ = saved_source_problems(a, c["period"], ext, rows)
    del ext, rows
    if problems:
        return _json_refusal(409, "The SBA industry section is calculated from the source release, which cannot be "
                                 "verified as this analysis's source: " + "; ".join(problems) + ". Nothing else changes.")
    try:
        industries, sec = AN.sba_industry(c["period"], sel, horz, industry or None,
                                          date.fromisoformat(a["payload"]["criteria"]["as_of"]), live=False)
    except ValueError as e:
        return _json_refusal(400, str(e))
    return {"industries": industries, "view": ICPR.sba_view(sec, horz, sba_n or a.get("sba_n"), industry or None),
            "source": f"Calculated on request from release {c['period']} (verified as the saved source); not part of "
                      "the saved figures"}


@app.get("/analyses/{analysis_id}/prepayment/industries")
def analysis_prepayment_industries(request: Request, analysis_id: str, year: int):
    """The same for a saved analysis. Its saved year is returned as saved (frozen figures). Any other year is
    calculated on request from the source release, only when that source is provably the one the analysis was saved
    from (saved_source_problems, as for audit downloads); it is not part of the saved figures."""
    user, a = owned_analysis(request, analysis_id)
    pp = a["payload"].get("prepayment") or {}
    if not pp.get("available"):
        raise HTTPException(409, "This saved analysis holds no prepayment and liquidation figures.")
    if year == pp.get("last_complete_year"):
        return {"engine": pp.get("engine"), "year": year, "partial": False, "months": 12,
                "pif_dates_caveat": year < AN.PP.PIF_DATES_RELIABLE_FROM, "benchmark": bool(pp.get("benchmark")),
                "industries": pp.get("industries") or [], "source": "Saved figures"}
    c = a["criteria"]
    try:
        sel = GB.resolve(c["period"], c["bank_name"], c["bank_state"], c["cert"] or None,
                         c["location_ids"] if c["status"] == "RESTRICTED_TO_LOCATION_IDS" else None)
    except GB.SelectionError:
        raise HTTPException(409, "The saved lender identity no longer resolves in this release.")
    horz = SV.basis_of(a)["horizon"]
    ext, _ = AN.bank_data(c["period"], sel)
    rows = (GB.HZ.select_disclosed(ext["rows"], horz)[0] if horz.get("filter") or GB.HZ.is_consolidated(horz)
            else ext["rows"])
    problems, _ = saved_source_problems(a, c["period"], ext, rows)
    if problems:
        raise HTTPException(409, "Other years cannot be shown for this saved analysis: " + "; ".join(problems)
                                 + ". Its saved figures are unchanged.")
    try:
        res = AN.prepayment_industry_year(c["period"], sel, horz, year, date.fromisoformat(a["payload"]["criteria"]["as_of"]))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return dict(res, source=f"Calculated on request from release {c['period']} (verified as the saved source); "
                            "not part of the saved figures")


@app.get("/analyses/{analysis_id}/loans")
def analysis_loans(request: Request, analysis_id: str, dim: str, value: str):
    user, a = owned_analysis(request, analysis_id)
    c = a["criteria"]
    try:
        sel = GB.resolve(c["period"], c["bank_name"], c["bank_state"], c["cert"] or None,
                         c["location_ids"] if c["status"] == "RESTRICTED_TO_LOCATION_IDS" else None)
    except GB.SelectionError:
        raise HTTPException(409, "The saved lender identity no longer resolves in this release.")
    # reconciled against the figures FROZEN in the Saved Analysis (absent in analyses saved before Phase 1), with the
    # approval window as saved (its frozen dates; never resolved again)
    return _loans_json(user, c["period"], sel, dim, value, a["payload"].get("activity"), f"analysis {a['id']}",
                       SV.basis_of(a)["horizon"])


_audit_lock = threading.Lock()


def saved_source_problems(a, period, ext, rows):
    """A saved analysis's audit download is rebuilt from the source release, so it is served only when that source is
    provably the one the analysis was saved from: (1) every source file recorded at saving is present with the same
    SHA-256 (analyses saved without hashes: same file names), and (2) the eligible and analysis populations rebuilt now
    equal the counts frozen in the analysis. Returns (problems, verification text for the download)."""
    b = SV.basis_of(a)
    rec = [f for f in (b.get("release") or {}).get("files") or [] if f.get("name")]
    cur = {f["name"]: f.get("sha256") for f in AN.dq_release(period).get("files", [])}
    problems = []
    if (b.get("release") or {}).get("period") not in (None, period):
        problems.append(f"it was saved from release {b['release']['period']}, not {period}")
    if not rec:
        problems.append("its source files were not recorded when it was saved")
    hashed = [f for f in rec if f.get("sha256")]
    for f in rec:
        if f["name"] not in cur:
            problems.append(f"source file {f['name']} is no longer in the {period} release folder")
        elif f.get("sha256") and f["sha256"] != cur[f["name"]]:
            problems.append(f"source file {f['name']} has changed since the analysis was saved (SHA-256 differs)")
    if set(cur) - {f["name"] for f in rec} and rec:
        problems.append("the release folder holds source files that the analysis did not use: "
                        + ", ".join(sorted(set(cur) - {f["name"] for f in rec})))
    ident = a["payload"].get("identity") or {}
    for key, n, what in (("eligible", len(ext["rows"]), "eligible loans"), ("in_horizon", len(rows), "analysis loans")):
        if ident.get(key) is not None and ident[key] != n:
            problems.append(f"the source now gives {n:,} {what}, the saved analysis {ident[key]:,}")
    counts = f"{len(ext['rows']):,} eligible and {len(rows):,} analysis loans, equal to the saved counts"
    if hashed and len(hashed) == len(rec):
        note = (f"Verified: the {len(rec)} source file(s) of release {period} have the SHA-256 checksums recorded when "
                f"the analysis was saved; {counts}.")
    else:
        # no (or incomplete) checksums recorded: names and counts are consistency checks, NOT proof of unchanged files
        note = (f"NOT FULLY VERIFIABLE: this analysis was saved without SHA-256 checksums for "
                f"{'any' if not hashed else 'all'} of its source files, so it cannot be proven that the release "
                f"{period} files read now are the ones it was saved from. Only consistency checks were possible "
                f"({len(hashed)} of {len(rec)} file(s) checksum-verified; file names identical; {counts}); these do not "
                f"establish integrity as a checksum does.")
    return problems, note


def _audit_response(user, period, sel, section, payload, horz, threshold, source, context, saved=None):
    """Section-specific Excel audit download (webapp/audit_export.py): built on request for the signed-in owner,
    one at a time, inside the memory guard; the temporary file is deleted after sending; never stored.
    saved: the saved analysis - its frozen figures are reconciled only against the very source it was saved from.
    Available in every access mode, public (no sign-in) included, by client decision 2026-12-02; never contains
    borrower name, street, city or ZIP."""
    if section not in AX.SECTIONS:
        raise HTTPException(400, "Unknown audit section.")
    payload = AN.BA.strip(payload)          # provisional methodology is never in an audit download
    if payload.get("empty") or "bank" not in payload:
        raise HTTPException(409, "No loans in this analysis: there is nothing to audit.")
    if section == "prepayment" and not (payload.get("prepayment") or {}).get("available"):
        raise HTTPException(409, "This analysis holds no prepayment and liquidation figures (saved before the section "
                                 "existed, or no loan disbursed by the reporting date). The other audit downloads are "
                                 "available.")
    if section == "activity" and not payload.get("activity"):
        raise HTTPException(409, "This saved analysis was saved before Lending Activity existed: it holds no Lending "
                                 "Activity figures to reconcile. The other audit downloads are available.")
    ext, _ = AN.bank_data(period, sel)
    filt = bool(horz and horz.get("filter"))
    rows = GB.HZ.select_disclosed(ext["rows"], horz)[0] if filt or GB.HZ.is_consolidated(horz) else ext["rows"]
    integrity = None
    if saved is not None:
        problems, note = saved_source_problems(saved, period, ext, rows)
        if problems:
            audit(user, "audit_download_refused_source", analysis=saved["id"], section=section, problems=problems)
            raise HTTPException(409, "The audit download for this saved analysis was not produced: "
                                     + "; ".join(problems) + ". Its saved figures are unchanged.")
        integrity = note
        changed = SV.version_changes(SV.basis_of(saved), AN.current_versions())
        if changed:
            source += "; versions changed since saving (a FAIL can reflect them): " + ", ".join(
                f"{v['name']} saved {v['saved']}, now {v['current']}" for v in changed)
        if section == "eligibility" and "eligibility" not in payload:
            # saved before the reconciliation existed: derived now from the verified source (not a frozen figure)
            payload = dict(payload, eligibility=AN.eligibility_for(period, sel, ext, rows, payload, horz, threshold))
            source += "; eligibility reconciliation derived at download from the verified source (not saved)"
    records = len(ext["rows"]) + (len(ext.get("excluded_rows", [])) if section == "eligibility" else 0)
    g = MG.audit_check(records)
    if not g["ok"]:
        audit(user, "audit_download_refused_memory", section=section, bank_name=sel["bank_name"], **g)
        raise HTTPException(503, f"The audit download needs about {g['estimate_mib']} MiB and the server cannot safely "
                                 "provide it now. Please try again in a few minutes.")
    if not _audit_lock.acquire(blocking=False):
        raise HTTPException(429, "Another audit download is being prepared. Please try again in a moment.")
    try:
        as_of = date.fromisoformat(payload["criteria"]["as_of"])
        tabs = None
        if section in ("eligibility", "benchmark"):
            labels = [r["name"] for r in payload["bank"]["full"]["total"]["industry"]]
            cons = GB.HZ.is_consolidated(horz)    # §9.12: the benchmark of the same criteria, Full history included
            # this request holds the lender's records: never AN._lock here (bench_data takes AN._sba_lock itself)
            tabs = GB.B.tables(AN.bench_data(period, threshold, horz if (filt or cons) else None), labels, as_of.year)
        release = None
        if section == "prepayment" and (payload.get("prepayment") or {}).get("benchmark"):
            if GB.HZ.is_consolidated(horz):       # the SBA grid of the same criteria, as on the dashboard (AN._sba_lock)
                release = AN.sba_source(period, horz, "pp", sorted({r[GB.GC.F_SECTOR] for r in rows}))
            else:
                release = AN.PP.release_grid(GB.periods()[period], progress=lambda *_: None)
        path, st = AX.build(section, payload, ext, rows, as_of, AN.status_map(), horz, threshold, tabs=tabs,
                            source=source, integrity=integrity, release=release)
    finally:
        _audit_lock.release()
    audit(user, "audit_download", context=context, section=section, bank_name=sel["bank_name"],
          bank_state=sel["bank_state"], records=st["loans"])
    stem = re.sub(r"[^A-Za-z0-9]+", "_", sel["bank_name"]).strip("_")
    return FileResponse(path, filename=f"Audit_{section}_{stem}_{as_of:%Y%m%d}.xlsx",
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        background=BackgroundTask(os.unlink, path))


@app.get("/dashboard/audit.xlsx")
def dashboard_audit(request: Request, period: str, name: str, state: str, section: str, cert: str = "",
                    loc: list[str] = Query(default=[]), threshold: str = "", horizon: str = "", hstart: str = "",
                    hend: str = "", hpin: str = "", seg: str = "", na: str = ""):
    user = current_user(request)
    valid_period(period)
    t, terr = AN.parse_threshold(threshold)
    t = GB.GC.BENCHMARK_STANDARD_MIN if terr else t
    try:
        sel = GB.resolve(period, name, state, cert or None, loc or None)
    except GB.SelectionError:
        raise HTTPException(400, "Lender identity is ambiguous.")
    try:
        h = resolve_pinned(period, horizon, hstart, hend, hpin, threshold, seg, na)
    except GB.HZ.HorizonError as e:
        raise HTTPException(400, f"Analysis horizon not valid: {e}")
    payload = AN.compute(period, sel, t, h, provisional=False)       # Stream D: audit downloads unchanged
    return _audit_response(user, period, sel, section, payload, h, t, "Dashboard (current calculation)", "dashboard")


@app.get("/analyses/{analysis_id}/audit.xlsx")
def analysis_audit(request: Request, analysis_id: str, section: str):
    user, a = owned_analysis(request, analysis_id)
    problems = SV.integrity(a, jobs.load(a["job_id"]))
    if problems:
        audit(user, "audit_download_refused", analysis=a["id"], problems=problems)
        raise HTTPException(409, "This saved analysis cannot be audited: " + "; ".join(problems) + ". The record has "
                                 "not been changed.")
    c = a["criteria"]
    try:
        sel = GB.resolve(c["period"], c["bank_name"], c["bank_state"], c["cert"] or None,
                         c["location_ids"] if c["status"] == "RESTRICTED_TO_LOCATION_IDS" else None)
    except GB.SelectionError:
        raise HTTPException(409, "The saved lender identity no longer resolves in this release.")
    return _audit_response(user, c["period"], sel, section, a["payload"], SV.basis_of(a)["horizon"],
                           a["payload"]["criteria"]["threshold"], f"Saved analysis {a['id']} (frozen figures)",
                           f"analysis {a['id']}", saved=a)


def owned_job(request, job_id):
    user = current_user(request)
    job = jobs.load(job_id)
    if job is None:
        raise HTTPException(404, "Report not found.")
    if job["owner"] != user:
        raise HTTPException(403, "This report belongs to another user.")
    return user, job


@app.get("/jobs", response_class=HTMLResponse)
def history(request: Request):
    user = current_user(request)
    return page(request, "history.html", jobs=jobs.list(user))


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str):
    _, job = owned_job(request, job_id)
    return page(request, "job.html", job=job)


@app.get("/jobs/{job_id}/download")
def download(request: Request, job_id: str):
    user, job = owned_job(request, job_id)
    if job["status"] != "succeeded":
        raise HTTPException(409, "The workbook is not ready.")
    job_dir = (settings.JOBS_DIR / job["id"]).resolve()
    path = (job_dir / job["result"]["file"]).resolve()
    if path.parent != job_dir or path.suffix != ".xlsx" or not path.is_file():
        raise HTTPException(404, "File not available.")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if sha != job["result"]["sha256"]:
        raise HTTPException(409, "The stored file no longer matches its recorded checksum; it was not served.")
    audit(user, "download", job=job["id"], file=path.name, sha256=sha)
    return FileResponse(path, filename=path.name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# Benchmark Intelligence Phase A (investigative comparisons; webapp/benchmark_view.py). The route answers 404 unless
# FBX_BENCHMARK_INTEL=enabled, so the Executive Summary, dashboard and every existing route are unchanged.
from . import benchmark_view as BV  # noqa: E402
BV.register(app, owned_analysis=insight_analysis, page=page, audit=audit, switcher=_switcher)
