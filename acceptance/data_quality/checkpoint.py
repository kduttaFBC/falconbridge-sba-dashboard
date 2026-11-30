"""Reproducible, uncommitted checkpoint of the worktree (no Git commit, branch, tag or stash is created).

  python acceptance/data_quality/checkpoint.py create step2     # snapshot code + evidence
  python acceptance/data_quality/checkpoint.py verify step2     # rebuild from the snapshot and prove it is identical

A checkpoint in acceptance/data_quality/checkpoints/<name>/ (git-ignored, written read-only) holds:
  code.patch        git diff --binary <base commit> of every tracked file changed in the worktree
  untracked.tar.gz  every untracked, non-ignored file (new source files, tests, evidence scripts)
  manifest.json     base commit, branch, SHA-256 of every changed / new file, SHA-256 of the patch and archive,
                    SHA-256 of every evidence file listed below, and the commands to restore
  evidence/         copies of the regression reports, run indexes and provenance, the F3 report and the test log
Large evidence (captured runs, generated workbooks) stays in place and is pinned by SHA-256 in the manifest; the
Wells Fargo workbooks of both runs are copied into evidence/wellsfargo/ because they are needed for desktop Excel.
`verify` applies the patch and archive to a fresh detached worktree at the base commit and compares every hash.
"""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def sh(*cmd, cwd=ROOT, binary=False):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, check=True)
    return r.stdout if binary else r.stdout.decode()


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def evidence_files(run_labels, base_runs):
    out = []
    for label in run_labels:
        d = HERE / "runs" / label
        out += [p for p in d.rglob("*") if p.is_file() and "lo_profile" not in p.parts]
    for d in base_runs:
        out += [p for p in Path(d).rglob("*") if p.is_file() and "lo_profile" not in p.parts]
    return sorted(out)


def create(name, runs, base_runs, wf):
    cp = HERE / "checkpoints" / name
    if cp.exists():
        sys.exit(f"{cp} exists; checkpoints are never overwritten")
    cp.mkdir(parents=True)
    base = sh("git", "merge-base", "HEAD", "HEAD").strip()
    (cp / "code.patch").write_bytes(sh("git", "diff", "--binary", base, binary=True))
    changed = [x for x in sh("git", "diff", "--name-only", base).splitlines() if x]
    untracked = [x for x in sh("git", "ls-files", "--others", "--exclude-standard").splitlines() if x]
    with tarfile.open(cp / "untracked.tar.gz", "w:gz") as t:
        for f in untracked:
            t.add(ROOT / f, arcname=f)
    ev = cp / "evidence"
    ev.mkdir()
    for pat in ("*.json", "*.md", "*.csv"):
        for f in (HERE / "reports").glob(pat):
            shutil.copy2(f, ev / f.name)
    for f in HERE.glob("*.md"):                                         # README, outstanding-items register
        shutil.copy2(f, ev / f.name)
    for label in runs:
        for f in ("index.json", "provenance.json"):
            if (HERE / "runs" / label / f).exists():
                shutil.copy2(HERE / "runs" / label / f, ev / f"{label}_{f}")
    for f in list(HERE.glob("pytest_*.log")) + list((HERE / "reports").glob("*.txt")):
        shutil.copy2(f, ev / f.name)
    (ev / "wellsfargo").mkdir()
    for tag, p in wf.items():
        shutil.copy2(p, ev / "wellsfargo" / f"{tag}_{Path(p).name}")
    big = evidence_files(runs, base_runs)
    manifest = {"name": name, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "base_commit": base,
                "branch": sh("git", "rev-parse", "--abbrev-ref", "HEAD").strip(),
                "committed": False, "files_changed": {f: sha(ROOT / f) for f in changed},
                "files_new": {f: sha(ROOT / f) for f in untracked},
                "patch_sha256": sha(cp / "code.patch"), "untracked_sha256": sha(cp / "untracked.tar.gz"),
                "evidence_copies": {str(p.relative_to(cp)): sha(p) for p in sorted(ev.rglob("*")) if p.is_file()},
                "evidence_in_place": {str(p): sha(p) for p in big},
                "restore": ["git worktree add --detach <dir> " + base, "cd <dir> && git apply --binary code.patch",
                            "tar -xzf untracked.tar.gz -C <dir>"]}
    (cp / "manifest.json").write_text(json.dumps(manifest, indent=1))
    for p in cp.rglob("*"):
        if p.is_file():
            p.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    print(f"checkpoint {name}: {len(changed)} changed + {len(untracked)} new files; "
          f"{len(manifest['evidence_copies'])} evidence copies; {len(big)} in-place evidence files pinned")


def verify(name):
    cp = HERE / "checkpoints" / name
    m = json.loads((cp / "manifest.json").read_text())
    problems = []
    if sha(cp / "code.patch") != m["patch_sha256"] or sha(cp / "untracked.tar.gz") != m["untracked_sha256"]:
        problems.append("patch or archive altered")
    tmp = Path(tempfile.mkdtemp(prefix=f"verify_{name}_")) / "wt"
    sh("git", "worktree", "add", "--detach", str(tmp), m["base_commit"])
    try:
        if (cp / "code.patch").stat().st_size:
            sh("git", "apply", "--binary", str(cp / "code.patch"), cwd=tmp)
        with tarfile.open(cp / "untracked.tar.gz") as t:
            t.extractall(tmp, filter="data")
        for group in ("files_changed", "files_new"):
            for f, h in m[group].items():
                if not (tmp / f).exists() or sha(tmp / f) != h:
                    problems.append(f"{f} differs from the checkpoint")
        for rel, h in m["evidence_copies"].items():
            if sha(cp / rel) != h:
                problems.append(f"evidence copy {rel} altered")
        missing = [p for p, h in m["evidence_in_place"].items() if not Path(p).exists() or sha(p) != h]
        problems += [f"in-place evidence changed or missing: {p}" for p in missing[:20]]
    finally:
        sh("git", "worktree", "remove", "--force", str(tmp))
    print(f"verify {name}: " + ("REPRODUCED - every file and evidence hash matches" if not problems
                                 else f"{len(problems)} problem(s): " + "; ".join(problems[:10])))
    return not problems


if __name__ == "__main__":
    cmd, name = sys.argv[1], sys.argv[2]
    if cmd == "create" and name == "step3":
        wf3 = HERE / "runs/t1/workbooks/generated/20260930_wellsfargo_350000/Wells_Fargo_Bank_National_Association_SD_20260930.xlsx"
        create(name, ["step3", "t0", "t1", "t2", "t3", "t4"], [], {"step3": str(wf3)})
    elif cmd == "create" and name == "step4":
        create(name, ["u_full", "u_full_a", "u_full_b", "u_hz", "u_hz_a", "u_hz_b", "u_hz_c", "u_wb"], [], {})
    elif cmd == "create" and name == "step5":
        create(name, ["v_full", "v_full_a", "v_full_b", "v_hz", "v_hz_a", "v_hz_b", "v_hz_c", "v_wb"], [], {})
    elif cmd == "create" and name == "rc2":         # release candidate rc1 + memory guard (final)
        create(name, ["capacity", "job_timing"], [], {})
    elif cmd == "create" and name == "rc1":         # release candidate: Step 7 code + capacity evidence
        create(name, ["capacity", "job_timing"], [], {})
    elif cmd == "create" and name == "step7":
        create(name, ["x_saved_a", "x_saved_b", "x_saved_c", "x_saved_hz", "x_saved_full", "x_saved_all", "x_wb_saved",
                      "job_timing"], [], {})
    elif cmd == "create" and name == "step6":
        create(name, ["w_full", "w_full_a", "w_full_b", "w_full_c", "w_hz", "w_hz_a", "w_hz_b", "w_hz_c",
                      "w_wb_hz", "w_wb_full"], [], {})
    elif cmd == "create":
        base_runs = [str(ROOT.parent / "falconbridge-sba-generator-base" / "acceptance" / "data_quality" / "runs" / b)
                     for b in ("b1", "b2", "b3", "b4")]
        wf = {"baseline": str(Path(base_runs[0]) / "workbooks/generated/20260930_wellsfargo_350000/"
                              "Wells_Fargo_Bank_National_Association_SD_20260930.xlsx"),
              "step2": str(HERE / "runs/s1/workbooks/generated/20260930_wellsfargo_350000/"
                           "Wells_Fargo_Bank_National_Association_SD_20260930.xlsx")}
        create(name, ["baseline", "baseline_serial", "step2", "s0", "s1", "s2", "s3", "s4"], base_runs, wf)
    else:
        sys.exit(0 if verify(name) else 1)
