"""Test data isolation (Step 7 safeguard).

pytest loads this file before any test module, so it decides the application data folder before webapp.settings is
first imported (settings fixes the folder at import; a test module that sets FBX_APP_DATA later has no effect).

1. FBX_APP_DATA is ALWAYS replaced by a fresh temporary folder. An inherited value (for example a preview server's
   folder exported in the shell) is ignored and reported, never used.
2. webapp.settings refuses to load under pytest unless the folder is inside the system temp directory and outside every
   operational folder (settings.check_test_isolation).
3. Tripwire: every operational application data folder is fingerprinted (path, size, modification time) when the
   session starts and again when it ends; any change fails the session and lists the changed files.
   Operational folders: this checkout's app_data, the app_data of sibling checkouts of the project, and
   FBX_OPERATIONAL_APP_DATA (os.pathsep-separated). Note: using a preview server on those folders while the suite runs
   also trips it - by design, the run then cannot vouch that it wrote nothing.
"""
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INHERITED_APP_DATA = os.environ.get("FBX_APP_DATA")
os.environ["FBX_APP_DATA"] = tempfile.mkdtemp(prefix="fbx_test_app_data_")
os.environ["FBX_TEST_ISOLATION"] = "1"
# rc1 memory guard: off for functional tests (the test process itself holds many payloads, so its memory says nothing
# about the hosted server); tests/test_memguard.py switches it on and tests it deliberately.
os.environ["FBX_MEMORY_LIMIT_MB"] = "0"
# Consolidated criteria (§9.12): the existing tests verify the earlier criteria; tests/test_consolidated_criteria.py
# switches it on (monkeypatch settings.CONSOLIDATED_CRITERIA) and tests it deliberately.
os.environ["FBX_CONSOLIDATED_CRITERIA"] = "0"


def operational_dirs():
    dirs = {(ROOT / "app_data").resolve()}
    stem = ROOT.name.split("-dq")[0]
    for sib in ROOT.parent.glob(stem + "*"):
        if (sib / "app_data").is_dir():
            dirs.add((sib / "app_data").resolve())
    for p in os.environ.get("FBX_OPERATIONAL_APP_DATA", "").split(os.pathsep):
        if p.strip():
            dirs.add(Path(p).resolve())
    os.environ["FBX_OPERATIONAL_APP_DATA"] = os.pathsep.join(str(d) for d in sorted(dirs))
    return sorted(dirs)


def snapshot(dirs):
    out = {}
    for d in dirs:
        if not d.exists():
            out[str(d)] = None
            continue
        for p in d.rglob("*"):
            st = p.lstat()
            out[str(p)] = ("d", 0, 0) if p.is_dir() else ("f", st.st_size, st.st_mtime_ns)
    return out


def changes(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


OPERATIONAL = operational_dirs()
_BEFORE = {}


def pytest_configure(config):
    _BEFORE.update(snapshot(OPERATIONAL))


def pytest_report_header(config):
    lines = [f"test application data: {os.environ['FBX_APP_DATA']} (temporary)",
             "operational application data guarded: " + ", ".join(str(d) for d in OPERATIONAL)]
    if INHERITED_APP_DATA:
        lines.append(f"inherited FBX_APP_DATA ignored: {INHERITED_APP_DATA}")
    return lines


def pytest_sessionfinish(session, exitstatus):
    ch = changes(_BEFORE, snapshot(OPERATIONAL))
    if ch:
        tr = session.config.pluginmanager.get_plugin("terminalreporter")
        msg = f"TEST ISOLATION FAILURE: {len(ch)} change(s) in operational application data: " + "; ".join(ch[:20])
        if tr:
            tr.write_line(msg, red=True, bold=True)
        session.exitstatus = 3
