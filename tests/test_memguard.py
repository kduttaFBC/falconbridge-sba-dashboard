"""rc1 memory guard (webapp/memguard.py): refuses unsafe workbook generations before any generation process starts,
on the SELECTED population; dashboards, saved analyses and Compare Lenders are unaffected; results unchanged."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from webapp import analysis as AN
from webapp import app as A
from webapp import generator_bridge as GB
from webapp import memguard as MG
from webapp import saved as SV
from webapp import settings

ROOT = Path(__file__).resolve().parents[1]
P = "20260930"
pytestmark = pytest.mark.skipif(not (ROOT / "source_data" / P).exists(), reason="release folder absent")
client = TestClient(A.app)
WF = {"name": "Wells Fargo Bank National Association", "state": "SD", "cert": "3511"}
UM = {"name": "US Metro Bank", "state": "CA", "cert": "58310"}
MEASURED = [(937, 709), (36979, 1184), (61189, 1953), (83688, 2271), (117216, 2666), (117468, 2655)]   # loans, MiB


@pytest.fixture
def guard_on(monkeypatch):
    """The hosted configuration: 2 GiB, with a fresh web process of 300 MiB."""
    monkeypatch.setenv("FBX_MEMORY_LIMIT_MB", "2048")
    monkeypatch.setattr(MG, "web_rss_mib", lambda: 300.0)
    monkeypatch.setattr(A, "generation_ready", lambda period: True)


def test_estimate_is_an_upper_envelope_of_every_measurement():
    for loans, mib in MEASURED:
        assert MG.worker_estimate_mib(loans) >= mib * 1.05, (loans, mib)


def test_rule_counts_the_web_process_and_a_concurrent_dashboard(monkeypatch):
    monkeypatch.setenv("FBX_MEMORY_LIMIT_MB", "2048")
    for web, peak in ((300, 750), (900, 1150), (1300, 1300)):
        monkeypatch.setattr(MG, "web_rss_mib", lambda w=web: float(w))
        r = MG.check(1000)
        assert r["web_peak_mib"] == peak and r["available_mib"] == 2048 - peak
        assert r["ok"] == (MG.worker_estimate_mib(1000) + peak <= 2048)
    monkeypatch.setenv("FBX_MEMORY_LIMIT_MB", "0")
    assert MG.check(10 ** 6)["ok"]                                         # 0 disables (local offline use)


def test_unsafe_request_is_refused_before_any_job_with_the_reason(guard_on, monkeypatch):
    submitted = []
    monkeypatch.setattr(A.jobs, "submit", lambda owner, params: submitted.append(params) or {"id": "0" * 32})
    r = client.post("/jobs", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **WF})
    assert r.status_code == 409 and "Not generated" in r.text and "117,455 loans" in r.text
    assert "dashboard, saved analyses and Compare Lenders are not affected" in r.text and not submitted


def test_the_selected_horizon_population_decides_not_full_history(guard_on, monkeypatch):
    submitted = []
    monkeypatch.setattr(A.jobs, "submit", lambda owner, params: submitted.append(params) or {"id": "0" * 32})
    r = client.post("/jobs", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **WF, "horizon": "5y",
                                   "hpin": "2021-10-01..2026-09-30"}, follow_redirects=False)
    assert r.status_code == 303 and submitted and submitted[0]["horizon"]["kind"] == "5y"
    sel = GB.resolve(P, WF["name"], WF["state"], WF["cert"], None)
    h = AN.horizon(P, "5y")
    g = A.generation_guard(P, sel, h)
    n = len(GB.HZ.select_disclosed(AN.bank_data(P, sel)[0]["rows"], h)[0])
    assert g["ok"] and g["loans"] == n < 10000 and g["population"].startswith("loans approved 2021-10-01")


def test_job_start_refuses_before_the_worker_process_exists(guard_on, monkeypatch, tmp_path):
    def no_worker(*a, **k):
        raise AssertionError("the worker process must not be started")
    monkeypatch.setattr(A.subprocess, "Popen", no_worker)
    job = {"id": "1" * 32, "params": {"period": P, "bank_name": WF["name"], "bank_state": WF["state"],
                                      "cert": WF["cert"], "location_ids": None, "threshold": 350000,
                                      "horizon": {"kind": "full"}}}
    with pytest.raises(SystemExit) as e:
        A.runner(job, tmp_path, lambda m: None)
    assert "Not generated" in str(e.value) and "117,455 loans" in str(e.value)
    monkeypatch.setattr(A, "generation_ready", lambda period: False)
    with pytest.raises(SystemExit) as e:
        A.runner(job, tmp_path, lambda m: None)
    assert "still preparing the data-quality information" in str(e.value)


def test_saving_dashboards_and_compare_still_work_when_generation_is_refused(guard_on, monkeypatch):
    queued = []
    monkeypatch.setattr(A.jobs, "submit", lambda owner, params: queued.append(params) or
                        {"id": "2" * 32, "params": params})
    r = client.post("/analyses", data={"token": A.FORM_TOKEN, "period": P, "threshold": "350000", **UM},
                    follow_redirects=False)
    assert r.status_code == 303 and SV.load(r.headers["location"].rsplit("/", 1)[1])
    assert client.get("/dashboard", params={"period": P, "threshold": "350000", **WF}).status_code == 200
    assert client.get("/compare", params=[("period", P), ("l", f"{WF['state']}|{WF['cert']}|{WF['name']}"),
                                          ("l", f"{UM['state']}|{UM['cert']}|{UM['name']}")]).status_code == 200


def test_smaller_row_cache_changes_no_result(monkeypatch):
    sel = GB.resolve(P, UM["name"], UM["state"], UM["cert"], None)
    assert settings.BANK_CACHE == 1
    AN._result_cache.clear()
    first = json.dumps(AN.compute(P, sel, 350000), default=str, sort_keys=True)
    other = GB.resolve(P, WF["name"], WF["state"], WF["cert"], None)
    AN.bank_data(P, other)                                  # evicts US Metro's rows (one lender cached)
    AN._result_cache.clear()
    assert json.dumps(AN.compute(P, sel, 350000), default=str, sort_keys=True) == first


def test_simultaneous_submissions_cannot_bypass_the_guard(guard_on, monkeypatch, tmp_path):
    """Release check: submissions arriving at the same moment are queued and generated ONE at a time (one generation
    thread), and each job is checked again when it starts, against the memory present then - so a burst of requests
    can neither run two generations together nor reuse an earlier, more favourable check."""
    import threading
    import time
    from webapp import jobs as J
    seen, active, peak, lock = [], [0], [0], threading.Lock()
    web = {"mib": 300.0}
    monkeypatch.setattr(MG, "web_rss_mib", lambda: web["mib"])

    def fake_runner(job, job_dir, log):
        A._job_guard(job, log)                        # the real guard, exactly as A.runner calls it
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.3)
        web["mib"] = 1600.0                           # memory rose while this job ran
        with lock:
            active[0] -= 1
        seen.append(job["id"])
        return {"file": "x.xlsx"}

    m = J.JobManager(fake_runner)
    params = {"period": P, "bank_name": WF["name"], "bank_state": WF["state"], "cert": WF["cert"],
              "location_ids": None, "threshold": 350000,
              "horizon": {"kind": "5y", "resolved": {"start": "2021-10-01", "end": "2026-09-30", "as_of": "2026-09-30"}}}
    ids = []
    ts = [threading.Thread(target=lambda: ids.append(m.submit("local", params)["id"])) for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert m.wait_idle(timeout=300), "timeout: the generation queue was not idle after 300 s (job states: " + \
        ", ".join(f"{s['status']} {s.get('seconds')}" for s in (m.load(i) for i in ids)) + ")"
    states = [m.load(i) for i in ids]
    assert peak[0] == 1 and m.max_running_seen == 1                       # never two generations at once
    assert sum(s["status"] == "succeeded" for s in states) == 1           # the first fits at 300 MiB ...
    refused = [s for s in states if s["status"] == "failed"]
    assert len(refused) == 2 and all("Not generated" in s["error"] for s in refused)   # ... the rest re-checked: refused
