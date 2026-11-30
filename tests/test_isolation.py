"""Deliberate tests of the test-data isolation safeguard (tests/conftest.py, webapp.settings.check_test_isolation)."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import conftest as CF
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def test_session_uses_a_temporary_folder_outside_operational_data():
    d = settings.APP_DATA_DIR
    assert Path(tempfile.gettempdir()).resolve() in d.parents
    for op in CF.OPERATIONAL:
        assert d != op and op not in d.parents
    assert (ROOT / "app_data").resolve() in settings.OPERATIONAL_APP_DATA


@pytest.mark.parametrize("bad", ["worktree", "inside", "main", "parent", "not_temp"])
def test_settings_refuse_operational_or_non_temporary_folders(bad, tmp_path):
    main = ROOT.parent / ROOT.name.split("-dq")[0] / "app_data"
    target = {"worktree": ROOT / "app_data", "inside": ROOT / "app_data" / "analyses", "main": main,
              "parent": ROOT, "not_temp": Path.home() / "fbx_not_temporary"}[bad]
    env = {**os.environ, "FBX_APP_DATA": str(target), "FBX_TEST_ISOLATION": "1",
           "FBX_OPERATIONAL_APP_DATA": str(main)}
    r = subprocess.run([PY, "-c", "import webapp.settings"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "TestIsolationError" in r.stderr, (bad, r.stderr[-400:])
    assert not (Path.home() / "fbx_not_temporary").exists()


def test_settings_accept_a_temporary_folder(tmp_path):
    env = {**os.environ, "FBX_APP_DATA": str(tmp_path / "data"), "FBX_TEST_ISOLATION": "1"}
    r = subprocess.run([PY, "-c", "import webapp.settings as s; print(s.APP_DATA_DIR)"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-400:]


def test_guard_is_not_applied_outside_tests(tmp_path):
    """The preview server and acceptance scripts keep using their configured folder (no pytest, no flag)."""
    env = {k: v for k, v in os.environ.items() if k != "FBX_TEST_ISOLATION"}
    env["FBX_APP_DATA"] = str(ROOT / "app_data")
    r = subprocess.run([PY, "-c", "import webapp.settings as s; print(s.APP_DATA_DIR)"], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == str((ROOT / "app_data").resolve())


def _inner_suite(tmp_path, body):
    """Runs a small pytest session in a copy of conftest.py with FBX_APP_DATA pointing at a stand-in 'operational'
    folder - the exact mistake that caused the Step 6 test writes."""
    op = tmp_path / "operational_app_data"
    (op / "analyses").mkdir(parents=True)
    (op / "audit.log").write_text("legitimate line\n")
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "conftest.py").write_text((ROOT / "tests" / "conftest.py").read_text())
    (suite / "test_inner.py").write_text(body)
    env = {**os.environ, "FBX_APP_DATA": str(op), "FBX_OPERATIONAL_APP_DATA": str(op), "PYTHONPATH": str(ROOT)}
    env.pop("FBX_TEST_ISOLATION", None)
    r = subprocess.run([PY, "-m", "pytest", "-p", "no:cacheprovider", str(suite)], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    return op, r


def test_inherited_operational_folder_is_ignored_and_nothing_is_written(tmp_path):
    op, r = _inner_suite(tmp_path, f"""
import os
from webapp import settings
def test_writes_go_to_a_temporary_folder():
    assert str(settings.APP_DATA_DIR) != {str(tmp_path / 'operational_app_data')!r}
    settings.AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
    settings.AUDIT_LOG.open("a").write("test line\\n")
""")
    assert r.returncode == 0, r.stdout[-1500:]
    assert "inherited FBX_APP_DATA ignored" in r.stdout
    assert (op / "audit.log").read_text() == "legitimate line\n"
    assert sorted(p.name for p in op.rglob("*")) == ["analyses", "audit.log"]


def test_tripwire_fails_the_session_when_operational_data_changes(tmp_path):
    op, r = _inner_suite(tmp_path, f"""
from pathlib import Path
def test_writes_into_operational_data_directly():
    Path({str(tmp_path / 'operational_app_data' / 'analyses' / 'intruder.json')!r}).write_text("{{}}")
""")
    assert r.returncode == 3, r.stdout[-1500:]
    assert "TEST ISOLATION FAILURE" in r.stdout and "intruder.json" in r.stdout
