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
# Pending methodology (Stream B / Stream C): sections whose methodology awaits client confirmation are shown only when
# this is "1". Off by default; production does not set it. Provisional sections are never saved or audited.
ENABLE_PENDING_METHODOLOGY = os.environ.get("FBX_ENABLE_PENDING_METHODOLOGY","0")=="1"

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


# Methodology awaiting client confirmation (Stream B: cumulative prepayment / loss by loan age, webapp/loan_age.py).
# OFF by default and in production: every page, payload, saved analysis, audit download and workbook is then exactly
# as without the feature. "1" shows the provisional figures on the live dashboard and Compare Lenders only; they are
# never stored in a saved analysis or an audit download.
ENABLE_PENDING_METHODOLOGY = os.environ.get("FBX_ENABLE_PENDING_METHODOLOGY", "0") == "1"
