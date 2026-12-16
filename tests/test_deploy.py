"""Step 6c: deploy a proposed fix from the phone (design 2.3; human rulings
2026-12-10, items 11-12).

The web offers the button only for a fix whose tests passed and that touches
nothing the laptop must review; the fixer checks the request and the code,
starts the executor inside the deploy window or holds the order until it
opens; the executor checks everything again from git and the suite's own
result, then fast-forwards the server's repository and checkout.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dashboard import actions, investigations, views
from dashboard import digest as dg
from dashboard import feed as feedmod
from test_actions import (NOW, OWNER, Ctl, Env, _load, call, code_at, confirm, env, execute, fixer,  # noqa: F401
                          preview, queued)
from test_dashboard import ROOT, site  # noqa: F401 - the shared fixtures

inv = _load("investigate", ROOT / "ops" / "investigator" / "investigate.py")

REPORT = "a1b2c3d4e5f6" + "0" * 20
LOGIN = "Tailscale-User-Login"
#: 17:00 ET on a Tuesday: inside the deploy window
OPEN = datetime(2026, 12, 15, 22, 0, tzinfo=timezone.utc)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main"]


def _git(*args: str, cwd: Path | None = None) -> str:
    out = subprocess.run(GIT + (["-C", str(cwd)] if cwd else []) + list(args), check=True, capture_output=True,
                         text=True)
    return out.stdout.strip()


# -- one window, three places ----------------------------------------------------------------------

def test_the_deploy_window_is_one_rule_in_three_places():
    start = datetime(2026, 12, 13, 0, 0, tzinfo=timezone.utc)            # a Sunday, into the week
    for i in range(8 * 24 * 4):
        at = start + timedelta(minutes=15 * i)
        assert investigations.deploy_window(at) == fixer.deploy_window(at) == inv.suite_window(at), at
    assert not fixer.deploy_window(datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc))     # 09:00 ET
    assert fixer.deploy_window(datetime(2026, 12, 15, 21, 30, tzinfo=timezone.utc))        # 16:30 ET
    assert not fixer.deploy_window(datetime(2026, 12, 15, 13, 0, tzinfo=timezone.utc))     # 08:00 ET
    opens = fixer.next_window(datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc))          # 10:00 ET
    assert opens == datetime(2026, 12, 15, 21, 30, tzinfo=timezone.utc)


# -- the web ---------------------------------------------------------------------------------------

def _fix(folder: Path, **change) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    report = {"id": REPORT, "incident": "gap:main:2026-12-15", "title": "Data gap (main)", "status": "done",
              "summary": "A dropped connection", "finished_at": NOW.isoformat()}
    fix = {"report_id": REPORT, "status": "proposed", "branch": f"fix/{REPORT[:12]}", "commit": "c" * 40,
           "base": "b" * 40, "summary": "Retry the read once more", "why": "w", "tests": "t", "risks": "none known",
           "files": [{"path": "src/signals/x.py", "added": 3, "removed": 1}], "laptop_review": [],
           "golden_pending": [], "diff": "+x", "suite": {"status": "passed", "tests": 2500, "skipped": 4},
           "written_at": NOW.isoformat(), **change}
    (folder / f"{REPORT}.json").write_text(json.dumps(report))
    (folder / f"{REPORT}.fix.json").write_text(json.dumps(fix))
    return fix


def test_deploy_from_the_phone_waits_for_the_window_then_starts_once(env):
    _fix(env.folder / "reports")
    status, _, html = call(env.sock, "GET", f"/investigation?id={REPORT}", [(LOGIN, OWNER)])
    link = f"/action?do=deploy&amp;fix={REPORT}&amp;commit={'c' * 40}"
    assert status == 200 and link in html and "Install this fix" in html
    status, _, html, session, fields = preview(env, f"do=deploy&fix={REPORT}&commit={'c' * 40}")
    assert status == 200 and f"HIGH RISK: install fix/{REPORT[:12]}" in html and "Type <b>install</b>" in html
    assert "at 16:30 ET today" in html and "Retry the read once more" in html
    assert set(fields) == {"csrf", "do", "fix", "commit", "expires", "token"}
    fields = dict(fields, typed="install", reason="the fix for the gap", code=code_at(NOW))
    assert confirm(env, session, dict(fields, typed="main"))[0] == 400
    assert confirm(env, session, dict(fields, commit="d" * 40))[0] == 400      # not the commit the preview showed
    status, headers, _ = confirm(env, session, fields)
    assert status == 303
    ctl = Ctl()
    [row] = fixer.process_queue(NOW, env.paths, ctl)
    assert row["outcome"] == "waiting" and ctl.calls == [] and "16:30 ET" in row["why"]
    assert row["target"] == f"fix/{REPORT[:12]} at {'c' * 12}"
    rid = headers["location"].split("=")[1]
    order = json.loads((env.state / "approved" / f"{rid}.json").read_text())
    assert (order["action"], order["account"], order["report_id"], order["commit"]) == \
        ("deploy", "install", REPORT, "c" * 40)
    opens = datetime.fromisoformat(order["not_before"])
    assert opens.astimezone(views.NY).strftime("%H:%M") == "16:30" and opens > NOW
    # the 5-minute pass: nothing before the window, the start once inside it, never again
    assert fixer.start_waiting_deploys(opens - timedelta(minutes=1), env.state, {}, lambda: None, ctl) == []
    rows = fixer.run_once(opens + timedelta(minutes=2), env.state, ctl)
    assert [r["outcome"] for r in rows] == ["started"]
    assert ctl.calls == [["start", "--no-block", f"agentic-action@{rid}.service"]]
    assert fixer.run_once(opens + timedelta(minutes=7), env.state, ctl) == [] and len(ctl.calls) == 1
    # the action log has it, and so does the fix card
    trail = [a for a in actions.read_audit(env.state / "audit.jsonl") if a.id == rid]
    assert [a.outcome for a in trail] == ["started", "waiting"]
    history = actions.deploys(REPORT, env.results, trail)
    assert history[0]["outcome"] == "started" and history[0]["commit"] == "c" * 12


def test_a_deploy_inside_the_window_starts_at_once_and_a_stale_wait_is_dropped(env):
    request = actions.build_request(env.key_bytes(), action="deploy", params={"fix": REPORT, "commit": "c" * 40},
                                    login=OWNER, now=OPEN.timestamp(), typed="install", reason="ship it",
                                    code=code_at(OPEN))
    actions.write_request(request, env.queue)
    ctl = Ctl()
    [row] = fixer.process_queue(OPEN, env.paths, ctl)
    assert row["outcome"] == "started" and ctl.calls == [["start", "--no-block", f"agentic-action@{request['id']}.service"]]
    order = json.loads((env.state / "approved" / f"{request['id']}.json").read_text())
    assert "not_before" not in order
    # a waiting order whose window never came (the timer was down) is dropped, once
    old = {"id": "e" * 32, "action": "deploy", "account": "install", "report_id": REPORT, "commit": "c" * 40,
           "login": OWNER, "reason": "x", "approved_at": (OPEN - timedelta(hours=25)).isoformat(),
           "not_before": (OPEN - timedelta(hours=18)).isoformat()}
    (env.state / "approved" / f"{'e' * 32}.json").write_text(json.dumps(old))
    rows = fixer.run_once(OPEN, env.state, ctl)
    assert [r["outcome"] for r in rows] == ["expired"] and len(ctl.calls) == 1
    assert fixer.run_once(OPEN + timedelta(minutes=5), env.state, ctl) == []


@pytest.mark.parametrize("params,typed,why", [
    ({"fix": REPORT}, "install", "not a proposed fix"),
    ({"fix": REPORT, "commit": "c" * 39}, "install", "not a proposed fix"),
    ({"fix": "../x", "commit": "c" * 40}, "install", "not a proposed fix"),
    ({"fix": REPORT, "commit": "c" * 40}, "main", "account name typed does not match"),
])
def test_the_fixer_refuses_a_malformed_deploy(env, params, typed, why):
    request = actions.build_request(env.key_bytes(), action="deploy", params=params, login=OWNER,
                                    now=OPEN.timestamp(), typed=typed, reason="ship it", code=code_at(OPEN))
    actions.write_request(request, env.queue)
    ctl = Ctl()
    [row] = fixer.process_queue(OPEN, env.paths, ctl)
    assert row["outcome"] == "refused" and why in row["why"] and ctl.calls == []
    assert not (env.state / "approved").exists()


@pytest.mark.parametrize("change,commit,why", [
    ({"suite": {"status": "failed", "tests": 2500, "failures": 2}}, "c" * 40, "Only a fix whose tests passed"),
    ({"suite": {"status": "waiting"}}, "c" * 40, "Only a fix whose tests passed"),
    ({"laptop_review": ["src/risk_gate/gate.py"]}, "c" * 40, "Review on the laptop"),
    ({"golden_pending": ["src/research/prompts.py"]}, "c" * 40, "golden replay"),
    ({"status": "declined"}, "c" * 40, "Nothing to deploy"),
    ({}, "d" * 40, "newer commit"),
])
def test_no_deploy_form_for_a_fix_that_cannot_ship_from_the_phone(env, change, commit, why):
    _fix(env.folder / "reports", **change)
    status, _, html, _, fields = preview(env, f"do=deploy&fix={REPORT}&commit={commit}")
    assert status == 403 and why in html and "token" not in fields
    if commit == "c" * 40:
        _, _, page = call(env.sock, "GET", f"/investigation?id={REPORT}", [(LOGIN, OWNER)])
        assert "do=deploy" not in page


def test_the_card_shows_a_deploy_done_and_offers_no_second(env):
    _fix(env.folder / "reports")
    rid = "f" * 32
    env.state.mkdir(parents=True, exist_ok=True)
    (env.state / "audit.jsonl").write_text(json.dumps(
        {"at": NOW.isoformat(), "id": rid, "action": "deploy", "target": f"fix/{REPORT[:12]} at {'c' * 12}",
         "outcome": "started", "why": "ok", "login": OWNER}) + "\n")
    env.results.mkdir(parents=True, exist_ok=True)
    (env.results / f"{rid}.json").write_text(json.dumps(
        {"id": rid, "action": "deploy", "report_id": REPORT, "commit": "c" * 40, "exit": 0, "output": "Deployed",
         "finished_at": NOW.isoformat()}))
    _, _, html = call(env.sock, "GET", f"/investigation?id={REPORT}", [(LOGIN, OWNER)])
    assert "deployed" in html and f"/actions?id={rid}" in html and "do=deploy" not in html


# -- the executor: everything again, from git ------------------------------------------------------

class Repo:
    """The server's repository, its checkout, the investigator's proposals
    repository with one fix branch, and the suite's results folder."""

    def __init__(self, tmp: Path, files: dict[str, str] | None = None):
        self.origin, self.work = tmp / "agentic.git", tmp / "Agentic"
        self.proposals, self.suite = tmp / "proposals.git", tmp / "suite"
        _git("init", "-q", "--bare", str(self.origin))
        _git("clone", "-q", str(self.origin), str(self.work))
        (self.work / "src" / "signals").mkdir(parents=True)
        (self.work / "src" / "signals" / "x.py").write_text("A = 1\n")
        _git("add", ".", cwd=self.work)
        _git("commit", "-q", "-m", "base", cwd=self.work)
        _git("push", "-q", "origin", "HEAD:main", cwd=self.work)
        self.base = _git("rev-parse", "HEAD", cwd=self.work)
        clone = tmp / "investigator-work"
        _git("clone", "-q", str(self.origin), str(clone))
        for name, text in (files or {"src/signals/x.py": "A = 2\n"}).items():
            (clone / name).parent.mkdir(parents=True, exist_ok=True)
            (clone / name).write_text(text)
        _git("add", "-A", cwd=clone)
        _git("commit", "-q", "-m", "Retry the read once more", cwd=clone)
        self.sha = _git("rev-parse", "HEAD", cwd=clone)
        _git("init", "-q", "--bare", str(self.proposals))
        _git("push", "-q", str(self.proposals), f"HEAD:refs/heads/fix/{REPORT[:12]}", cwd=clone)
        self.clone = clone
        self.suite.mkdir()
        self.passed()

    def passed(self, **change) -> None:
        (self.suite / f"{self.sha}.json").write_text(json.dumps(
            {"sha": self.sha, "status": "passed", "tests": 2500, "failures": 0, "errors": 0, **change}))

    def order(self) -> dict:
        return {"id": "e" * 32, "action": "deploy", "account": "install", "report_id": REPORT, "commit": self.sha,
                "login": OWNER, "reason": "ship it"}

    def deploy(self, now: datetime = OPEN, order: dict | None = None):
        return execute.deploy(order or self.order(), root=self.work, proposals=self.proposals, suite=self.suite,
                              now=lambda: now)

    def heads(self) -> tuple[str, str]:
        return (_git("rev-parse", "HEAD", cwd=self.work),
                _git("--git-dir", str(self.origin), "rev-parse", "refs/heads/main"))


def test_the_executor_fast_forwards_main_and_the_checkout(tmp_path):
    repo = Repo(tmp_path)
    code, out, facts = repo.deploy()
    assert code == 0 and f"main {repo.base[:12]} -> {repo.sha[:12]}" in out and "nothing was restarted" in out, out
    assert repo.heads() == (repo.sha, repo.sha)
    assert (repo.work / "src" / "signals" / "x.py").read_text() == "A = 2\n"
    assert facts == {"branch": f"fix/{REPORT[:12]}", "commit": repo.sha, "old": repo.base,
                     "files": ["src/signals/x.py"]}
    # the same order again: the fix is no longer one commit on today's main
    with pytest.raises(execute.Refused, match="not one commit on today's main"):
        repo.deploy()


def test_through_run_the_result_is_written_and_carded(tmp_path):
    repo = Repo(tmp_path)
    folder = tmp_path / "approved"
    folder.mkdir()
    (folder / f"{'e' * 32}.json").write_text(json.dumps(repo.order()))
    alerts = []
    result = execute.run("e" * 32, approved=folder, results=tmp_path / "results", fixer_uid=os.getuid(),
                         alert=lambda *a: alerts.append(a), now=lambda: OPEN,
                         deploy_paths={"root": repo.work, "proposals": repo.proposals, "suite": repo.suite})
    assert result["exit"] == 0 and result["report_id"] == REPORT and result["commit"] == repo.sha
    assert alerts[0][1] == f"Dashboard: deploy fix/{REPORT[:12]} done"
    assert actions.deploys(REPORT, tmp_path / "results", [actions.Entry(
        NOW.isoformat(), "e" * 32, "deploy", f"fix/{REPORT[:12]} at {repo.sha[:12]}", "started", "")])[0]["outcome"] \
        == "deployed"


@pytest.mark.parametrize("setup,why", [
    (lambda r: (r.suite / f"{r.sha}.json").unlink(), "no test-suite result"),
    (lambda r: r.passed(status="failed", failures=1), "did not pass on exactly this commit"),
    (lambda r: r.passed(sha="0" * 40), "did not pass on exactly this commit"),
    (lambda r: r.passed(tests=0), "did not pass on exactly this commit"),
    (lambda r: (r.work / "src" / "signals" / "x.py").write_text("local\n"), "local changes"),
])
def test_the_executor_refuses_without_a_passing_suite_or_on_a_dirty_checkout(tmp_path, setup, why):
    repo = Repo(tmp_path)
    setup(repo)
    with pytest.raises(execute.Refused, match=why):
        repo.deploy()
    assert _git("--git-dir", str(repo.origin), "rev-parse", "refs/heads/main") == repo.base


def test_the_executor_refuses_outside_the_window(tmp_path):
    repo = Repo(tmp_path)
    with pytest.raises(execute.Refused, match="outside the deploy window"):
        repo.deploy(datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc))             # 10:00 ET
    assert repo.heads() == (repo.base, repo.base)


def test_the_executor_refuses_a_branch_that_moved_or_code_that_moved(tmp_path):
    repo = Repo(tmp_path)
    (repo.clone / "src" / "signals" / "x.py").write_text("A = 3\n")                 # a reply: a new commit
    _git("commit", "-q", "-am", "again", cwd=repo.clone)
    _git("push", "-q", "--force", str(repo.proposals), f"HEAD:refs/heads/fix/{REPORT[:12]}", cwd=repo.clone)
    with pytest.raises(execute.Refused, match="has moved on since you approved it"):
        repo.deploy()
    repo = Repo(tmp_path / "second")
    (repo.work / "laptop.txt").write_text("a laptop deploy")                         # main moved since the fix
    _git("add", "laptop.txt", cwd=repo.work)
    _git("commit", "-q", "-m", "laptop", cwd=repo.work)
    _git("push", "-q", "origin", "HEAD:main", cwd=repo.work)
    with pytest.raises(execute.Refused, match="not one commit on today's main"):
        repo.deploy()
    assert _git("--git-dir", str(repo.origin), "rev-parse", "refs/heads/main") != repo.sha


@pytest.mark.parametrize("files,why", [
    ({"src/risk_gate/gate.py": "x = 1\n"}, "review on the laptop: it changes src/risk_gate/gate.py"),
    ({"CLAUDE.md": "# no\n"}, "review on the laptop"),
    ({"SESSION_NOTES.md": "no\n"}, "review on the laptop"),
    ({"ops/fixer/fixer.py": "x\n"}, "review on the laptop"),
    ({"src/research/scoring.py": "x = 1\n"}, "golden replay"),
    ({"src/signals/x.py": "SYSTEM_PROMPT = 'be bold'\n"}, "golden replay"),
])
def test_the_executor_applies_the_investigators_own_rule(tmp_path, files, why):
    repo = Repo(tmp_path, files)
    with pytest.raises(execute.Refused, match=why):
        repo.deploy()
    assert repo.heads() == (repo.base, repo.base)


def test_an_untracked_file_in_the_way_stops_it_before_anything_moves(tmp_path):
    repo = Repo(tmp_path, {"docs/new.md": "new\n"})
    (repo.work / "docs").mkdir()
    (repo.work / "docs" / "new.md").write_text("mine\n")
    with pytest.raises(execute.Refused, match="untracked file the fix adds: docs/new.md"):
        repo.deploy()
    assert repo.heads() == (repo.base, repo.base)


def test_a_repository_another_user_owns_is_read_through_its_own_upload_pack(tmp_path):
    """In production the proposals repository is the investigator's and the
    checkout is agentic's: only commands reading the proposals see another owner."""
    repo = Repo(tmp_path)

    def other_owner(cmd, **kw):
        foreign = any(str(repo.proposals) in str(c) for c in cmd)
        return subprocess.run(cmd, env=dict(os.environ, GIT_TEST_ASSUME_DIFFERENT_OWNER="1") if foreign else None,
                              **kw)

    plain = other_owner(["git", "-C", str(repo.work), "-c", "safe.directory=*", "fetch", "-q", str(repo.proposals),
                         f"refs/heads/fix/{REPORT[:12]}"], capture_output=True, text=True)
    assert plain.returncode != 0 and "dubious ownership" in plain.stderr
    code, out, _ = execute.deploy(repo.order(), root=repo.work, proposals=repo.proposals, suite=repo.suite,
                                  runner=other_owner, now=lambda: OPEN)
    assert code == 0, out


def test_the_executor_rechecks_a_deploy_order(tmp_path):
    base = {"action": "deploy", "account": "install", "report_id": REPORT, "commit": "c" * 40, "login": OWNER,
            "reason": "ship it"}
    for change, why in (({"account": "main"}, "not on the allowlist"), ({"commit": "c" * 12}, "malformed"),
                        ({"report_id": "x"}, "malformed")):
        folder = tmp_path / why.replace(" ", "_") / str(len(change))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{'d' * 32}.json").write_text(json.dumps({"id": "d" * 32, **base, **change}))
        with pytest.raises(execute.Refused, match=why):
            execute.load_order("d" * 32, folder, fixer_uid=os.getuid())


def test_the_executor_knows_where_the_repository_is():
    """ROOT was ops/ until 6c (parents[1] of ops/fixer/execute.py): the halt and
    resume commands ran from ops/ (the unit's PYTHONPATH hid it) and a phone
    tightening would have looked for ops/config/lab.yaml."""
    assert execute.ROOT == ROOT and (execute.ROOT / "config" / "lab.yaml").is_file()
    assert (execute.ROOT / "ops" / "investigator" / "investigate.py").is_file()


def test_the_action_unit_reads_the_investigators_state_read_only():
    unit = (ROOT / "ops" / "fixer" / "agentic-action@.service").read_text()
    assert "SupplementaryGroups=investigator" in unit
    assert "ReadOnlyPaths=-/var/lib/agentic-investigator" in unit
    assert execute.PROPOSALS.parent == execute.SUITE.parent == Path("/var/lib/agentic-investigator")
    assert execute.UPLOAD_PACK == inv.UPLOAD_PACK


# -- the Digest and the feed ---------------------------------------------------------------------

def test_a_waiting_deploy_and_github_behind_are_grey_notes():
    feed = {"written_at": NOW.isoformat(), "alerts": [], "github": {"behind": 2, "subjects": ["a", "b"]},
            "actions": [{"at": (NOW - timedelta(hours=1)).isoformat(), "id": "a" * 32, "action": "deploy",
                         "target": f"fix/{REPORT[:12]} at {'c' * 12}", "outcome": "waiting", "why": "16:30"}]}
    st = dg.status(feed, NOW)
    texts = [i.text for i in st.notes]
    assert any(t.startswith(f"dashboard: deploy fix/{REPORT[:12]} at {'c' * 12} waiting") for t in texts)
    assert "GitHub behind by 2 commits made on the server; the laptop's next session pulls them" in texts
    assert st.red == []
    assert not any("GitHub" in i.text for i in dg.status(dict(feed, github={"behind": 0}), NOW).notes)


def test_github_behind_counts_the_servers_commits_past_the_laptops_ref(tmp_path):
    repo = Repo(tmp_path)
    _git("--git-dir", str(repo.origin), "update-ref", feedmod.GITHUB_REF, repo.base)
    feed: dict = {}
    feedmod.github_section(feed, repo.work)
    assert feed["github"] == {"behind": 0, "subjects": []}
    repo.deploy()
    feedmod.github_section(feed, repo.work)
    assert feed["github"] == {"behind": 1, "subjects": ["Retry the read once more"]}
    _git("--git-dir", str(repo.origin), "update-ref", "-d", feedmod.GITHUB_REF)
    with pytest.raises(RuntimeError, match="failed"):                    # unknown is never a silent zero
        feedmod.github_section(feed, repo.work)


def test_every_section_the_feed_defines_is_run():
    text = (ROOT / "src" / "dashboard" / "feed.py").read_text()
    defined = set(re.findall(r"^def (\w+_section)\(", text, re.M))
    body = text[text.index("\ndef run("):]
    assert defined and all(f"{name}(" in body for name in defined), defined - {
        n for n in defined if f"{n}(" in body}


def test_install_is_the_typed_word_in_the_web_the_fixer_and_the_executor():
    # the overhaul, decision 3 (human ruling 2026-12-15): "install" replaces "deploy"
    assert actions.DEPLOY == fixer.DEPLOY == execute.DEPLOY == "install"
    assert actions.confirm_name("deploy", {"fix": REPORT, "commit": "c" * 40}) == "install"
