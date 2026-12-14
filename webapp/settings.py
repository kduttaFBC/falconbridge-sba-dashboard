"""Settings for the browser prototype. Every path can be overridden by an environment variable so the same code can
later run on Render with a persistent disk (nothing is deployed in this phase)."""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GENERATOR_DIR = PROJECT_ROOT / "bank_workbook_generator"
APP_DATA_DIR = Path(os.environ.get("FBX_APP_DATA", PROJECT_ROOT / "app_data")).resolve()
JOBS_DIR = APP_DATA_DIR / "jobs"
AUDIT_LOG = APP_DATA_DIR / "audit.log"

HOST = os.environ.get("FBX_HOST", "127.0.0.1")
PORT = int(os.environ.get("FBX_PORT", "8000"))
AUTH_MODE = os.environ.get("FBX_AUTH_MODE", "local")     # "local": single user, loopback only; "preview": named users
#   "public": NO sign-in (approved by FalconBridge 2026-11-11 for the client demonstration); every visitor is PUBLIC_USER
PREVIEW_USERS_SPEC = os.environ.get("FBX_PREVIEW_USERS", "")   # preview mode: user:scrypt-hash entries (Render secret)
LOCAL_USER = "local"
PUBLIC_USER = "public"


def environment():
    """Wording that describes where the application runs (header tag, view footer, workbook Generation_Info):
    'local' mode runs on the analyst's computer; 'preview' and 'public' modes run on the hosted server (Render).
    Display text only - it does not affect any calculation."""
    if AUTH_MODE in ("preview", "public"):
        return {"hosted": True, "tag": "Hosted preview", "footer": "Hosted preview",
                "processing": "processed on FalconBridge's hosted application server", "generation": "web application (hosted)"}
    return {"hosted": False, "tag": "Local", "footer": "Local demonstration",
            "processing": "processed on this computer only", "generation": "web application (local)"}
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"] + [
    h.strip() for h in os.environ.get("FBX_ALLOWED_HOSTS", "").split(",") if h.strip()]   # e.g. the Render hostname
JOB_TIMEOUT = int(os.environ.get("FBX_JOB_TIMEOUT", "300"))
# rc1: lenders whose raw loan rows the web process keeps in memory (about 0.3-0.4 GiB each for the largest lenders).
# 1 bounds the web process; a lender's rows are read again when needed (no result changes). Was 4.
BANK_CACHE = int(os.environ.get("FBX_BANK_CACHE", "1"))   # seconds; a generation is stopped after this
ENABLE_PENDING_METHODOLOGY = os.environ.get("FBX_ENABLE_PENDING_METHODOLOGY","0")=="1"
APPROVED_METHODOLOGY = os.environ.get("FBX_APPROVED_METHODOLOGY","1")=="1"
# Consolidated selection criteria (client approval 2026-12-14, MASTER_EXECUTION_PLAN §9.12): FirstDisbursementDate
# horizon, horizon on every SBA source, Total / Standard / Small segment and the N/A option on every calculation.
# FBX_CONSOLIDATED_CRITERIA=0 restores the earlier (ApprovalDate) criteria. Read at call time (tests may set it).
CONSOLIDATED_CRITERIA = os.environ.get("FBX_CONSOLIDATED_CRITERIA", "1") == "1"

# Validated deliverables and client files: the app never writes inside these folders.
PROTECTED_DIRS = [PROJECT_ROOT / d for d in ("output", "baseline", "reference", "source_data", "foia_processing")]


# Operational and preview application data (saved analyses, jobs, audit log). Automated tests must never write here.
# FBX_OPERATIONAL_APP_DATA adds further folders (os.pathsep-separated), e.g. another checkout's app_data.
OPERATIONAL_APP_DATA = [(PROJECT_ROOT / "app_data").resolve()] + [
    Path(p).resolve() for p in os.environ.get("FBX_OPERATIONAL_APP_DATA", "").split(os.pathsep) if p.strip()]


class TestIsolationError(RuntimeError):
    """Raised when automated tests would use operational or preview application data."""


def under_test():
    import sys
    return os.environ.get("FBX_TEST_ISOLATION") == "1" or "pytest" in sys.modules


def check_test_isolation(app_data=None):
    """Under automated tests the application data folder must be a temporary folder (inside the system temp
    directory) and must not be, contain or sit inside any operational folder. Enforced when this module is imported,
    so no test can save, generate or audit into real data, whatever FBX_APP_DATA the shell passes in."""
    import tempfile
    d = Path(app_data or APP_DATA_DIR).resolve()
    tmp = Path(tempfile.gettempdir()).resolve()
    if tmp not in d.parents:
        raise TestIsolationError(f"Automated tests must use a temporary application data folder; {d} is not inside "
                                 f"{tmp}. Refusing to run (tests/conftest.py sets one).")
    for op in OPERATIONAL_APP_DATA:
        if d == op or op in d.parents or d in op.parents:
            raise TestIsolationError(f"Automated tests must not use operational application data {op} ({d}).")


if under_test():
    check_test_isolation()


def check_app_data_location():
    for d in PROTECTED_DIRS:
        d = d.resolve()
        if APP_DATA_DIR == d or d in APP_DATA_DIR.parents:
            raise SystemExit(f"FBX_APP_DATA ({APP_DATA_DIR}) must not be inside protected folder {d}.")


# Methodology switches (8 December 2026 release; webapp/methodology.py holds the wording and the startup report).
#   APPROVED_METHODOLOGY (FBX_APPROVED_METHODOLOGY, default "1"): the sections FalconBridge confirmed on 8 December 2026
#     (loan age by vintage pool, SBA benchmark triangles and loan-age curves, bank CRE / Non-CRE at 120 months, N/A and
#     missing NAICS excluded from industry analysis) are shown on live dashboards. Any other value is the EMERGENCY KILL
#     SWITCH: every output is then the one before these sections (e2da3f8 plus the Prepayments year selector).
#   ENABLE_PENDING_METHODOLOGY (FBX_ENABLE_PENDING_METHODOLOGY, default "0", off in production): only the parts still
#     awaiting the client (Q-4: SBA liquidation / gross charge-off / loss severity by vintage and its liquidation
#     measure) and exploratory settings overrides (FBX_LOAN_AGE_SETTINGS, FBX_BENCHMARK_TRIANGLE_SETTINGS,
#     FBX_CRE_TERM_MONTHS, FBX_NAICS_SETTINGS). With it off those variables are NOT read (an invalid value can never
#     stop the start-up); the start-up log says they are ignored. The kill switch overrides both.
# CRE / Non-CRE term proxy: CRE = TermInMonths > CRE_TERM_MONTHS. Approved: 120 (FalconBridge's Orig_v2 rule, "GT 10
# Yrs"; client decision 5, 8 December 2026). 180 is NOT approved; it is accepted only as an exploratory override with
# the pending switch on, and any other value then refuses to start. The SBA benchmark and the Excel workbook always use
# 120.
CRE_TERM_CHOICES = (120, 180)
CRE_TERM_APPROVED = 120


def parse_cre_term(text):
    t = (text or "").strip()
    if t == "":
        return CRE_TERM_APPROVED
    if not t.isdigit() or int(t) not in CRE_TERM_CHOICES:
        raise SystemExit(f"FBX_CRE_TERM_MONTHS={text!r} is not supported: the CRE / Non-CRE term threshold must be "
                         f"120 or 180 months (CRE = TermInMonths > threshold). The application was not started.")
    return int(t)


CRE_TERM_MONTHS = (parse_cre_term(os.environ.get("FBX_CRE_TERM_MONTHS", "")) if ENABLE_PENDING_METHODOLOGY
                   else CRE_TERM_APPROVED)
