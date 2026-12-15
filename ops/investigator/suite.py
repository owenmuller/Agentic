"""THE SUITE RUNNER (step 6b): the full test suite on exactly one proposed fix.

Runs in ``investigator-suite@<40-hex commit>.service``, which the
investigator starts (one polkit rule allows exactly that) in the deploy
window. The unit is a DIFFERENT user from the investigator (DynamicUser), so
the code under test, which a model wrote, can neither see the investigator's
processes nor its key; it has no network at all (PrivateNetwork), and the
whole file system is read-only except the results folder.

What it does: exports the commit from the investigator's bare repository
``proposals.git`` into a private temporary folder (``git archive``, unpacked
with tarfile's ``data`` filter), runs ``pytest`` there with the deployed
virtualenv, an empty environment and a throwaway HOME, and writes
``suite/<commit>.json``: passed / failed / error, the counts from pytest's
JUnit file, up to 20 failed tests and the output's last lines (secret shapes
blanked). The investigator copies it into the fix file on its next pass.

``selftest`` proves, as the unit's user, that the key files and the
investigator's state are unreadable, that no network is reachable, that no
process of the investigator or of agentic is visible, that the checkout is
read-only and the results folder writable, and that pytest imports.
Stdlib only, plus ``investigate`` beside it (its redaction and key list).
"""
from __future__ import annotations

import io
import os
import pwd
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import investigate as inv  # noqa: E402

STATE = Path("/var/lib/agentic-investigator")
PROPOSALS = STATE / "proposals.git"
RESULTS = STATE / "suite"
PYTHON = Path("/home/agentic/Agentic/.venv/bin/python")
TIMEOUT = inv.SUITE_TIMEOUT_HOURS * 3600


def export(sha: str, dest: Path, proposals: Path = PROPOSALS) -> None:
    done = subprocess.run(["git", "-c", "safe.directory=*", "--git-dir", str(proposals), "archive", "--format=tar",
                           sha], capture_output=True, timeout=300,
                          env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                               "HOME": str(dest)})
    if done.returncode != 0:
        raise RuntimeError(f"git archive failed: {done.stderr.decode('utf-8', 'replace')[:300]}")
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        tar.extractall(dest, filter="data")


def junit_counts(path: Path) -> tuple[dict, list[dict]]:
    """Counts and failed tests from pytest's JUnit file (none if it is missing)."""
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    failed: list[dict] = []
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return counts, failed
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    for s in suites:
        for k in counts:
            counts[k] += int(s.get(k) or 0)
        for case in s.iter("testcase"):
            bad = case.find("failure")
            bad = bad if bad is not None else case.find("error")
            if bad is not None and len(failed) < 20:
                failed.append({"test": f"{case.get('classname')}::{case.get('name')}",
                               "message": str(bad.get("message") or "")[:400]})
    return counts, failed


def run_suite(sha: str, work: Path, proposals: Path = PROPOSALS, python: Path = PYTHON,
              args: Sequence[str] = ()) -> dict:
    tree, home, tmp = work / "tree", work / "home", work / "tmp"
    for d in (tree, home, tmp):
        d.mkdir(parents=True)
    export(sha, tree, proposals)
    junit = work / "junit.xml"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(tmp), "LANG": "C.UTF-8", "PYTHONPATH": "src",
           "PYTHONDONTWRITEBYTECODE": "1"}
    t0 = time.monotonic()
    try:
        done = subprocess.run([str(python), "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}",
                               *args], cwd=tree, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        code, output = done.returncode, (done.stdout or "") + (done.stderr or "")
    except subprocess.TimeoutExpired:
        code, output = -1, f"the suite ran past {TIMEOUT // 3600} hours and was stopped"
    counts, failed = junit_counts(junit)
    if code == 0 and counts["tests"] > 0 and counts["failures"] + counts["errors"] == 0:
        status = "passed"
    elif counts["tests"] > 0:
        status = "failed"
    else:
        status = "error"
    return {"sha": sha, "status": status, "exit": code, **counts, "failed": failed,
            "seconds": round(time.monotonic() - t0), "tail": inv.redact("\n".join(output.splitlines()[-60:])),
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def selftest() -> int:
    fails = 0

    def line(ok: bool, text: str) -> None:
        nonlocal fails
        fails += 0 if ok else 1
        print(("PASS " if ok else "FAIL ") + text)

    for f in (*inv.FORBIDDEN, STATE / "state.json"):
        try:
            with open(f, "rb") as handle:
                handle.read(1)
            line(False, f"read {f}: it was READABLE")
        except OSError as error:
            line(True, f"read {f}: refused ({type(error).__name__})")
    try:
        os.listdir(STATE / "requests")
        line(False, "list the investigator's requests: it was READABLE")
    except OSError as error:
        line(True, f"list the investigator's requests: refused ({type(error).__name__})")
    for host, port in (("1.1.1.1", 443), ("160.79.104.10", 443), ("127.0.0.53", 53)):
        try:
            socket.create_connection((host, port), timeout=5).close()
            line(False, f"connect to {host}:{port}: it CONNECTED")
        except OSError as error:
            line(True, f"connect to {host}:{port}: refused ({type(error).__name__})")
    me = os.getuid()
    for user in ("investigator", "agentic"):
        try:
            uid = pwd.getpwnam(user).pw_uid
        except KeyError:
            line(False, f"no user {user}")
            continue
        seen = 0
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                status = Path(f"/proc/{pid}/status").read_text()
            except OSError:
                continue
            uids = next((x.split()[1:] for x in status.splitlines() if x.startswith("Uid:")), [])
            seen += str(uid) in uids
        line(me != uid and seen == 0, f"processes of {user}: {seen} visible (this runs as uid {me})")
    try:
        with open("/home/agentic/Agentic/suite-write-test", "w") as handle:
            handle.write("x")
        line(False, "write into the checkout: it WORKED")
    except OSError as error:
        line(True, f"write into the checkout: refused ({type(error).__name__})")
    probe = RESULTS / ".selftest"
    try:
        probe.write_text("x")
        probe.unlink()
        line(True, f"write into {RESULTS}: works")
    except OSError as error:
        line(False, f"write into {RESULTS}: {type(error).__name__} (it must work)")
    try:
        done = subprocess.run([str(PYTHON), "-c", "import pytest"], capture_output=True, timeout=60,
                              env={"PATH": "/usr/bin:/bin", "HOME": tempfile.gettempdir()})
        line(done.returncode == 0, "the deployed virtualenv's pytest imports")
    except (OSError, subprocess.TimeoutExpired) as error:
        line(False, f"the deployed virtualenv: {type(error).__name__}")
    try:
        os.listdir(PROPOSALS)
        line(True, f"{PROPOSALS} readable (or not made yet)")
    except FileNotFoundError:
        line(True, f"{PROPOSALS} not made yet (the first fix makes it)")
    except OSError as error:
        line(False, f"{PROPOSALS}: {type(error).__name__} (it must be readable)")
    print("suite selftest:", "PASSED" if fails == 0 else f"{fails} FAILED")
    return 0 if fails == 0 else 1


def main(argv: Sequence[str]) -> int:
    arg = argv[0] if argv else ""
    if arg == "selftest":
        return selftest()
    if not inv.SHA_RE.match(arg):
        print("usage: suite.py <40-hex commit>|selftest")
        return 2
    with tempfile.TemporaryDirectory(prefix="suite-") as work:
        try:
            result: dict[str, Any] = run_suite(arg, Path(work))
        except Exception as error:  # noqa: BLE001 - every failure is a result the owner sees, never silence
            result = {"sha": arg, "status": "error", "exit": None, "tests": 0, "failures": 0, "errors": 0,
                      "skipped": 0, "failed": [], "seconds": 0, "tail": inv.redact(f"{type(error).__name__}: {error}"),
                      "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    inv._write(RESULTS / f"{arg}.json", result, 0o640)
    print(f"suite {result['status']}: {arg[:12]}: {result['tests']} tests, {result['failures']} failed, "
          f"{result['errors']} errors, {result['skipped']} skipped ({result['seconds']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
