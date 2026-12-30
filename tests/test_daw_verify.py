"""#105: `daw verify`, the pull request check that recomputes a ticket's proof.

One ticket is built once, with the real `transition.py` and the real
validators (the walk `tests/test_ticket_proof.py` already makes: an OpenSpec
change validated and its define gate claimed, a spec validated and its gate
claimed), plus a SAST report validated against a fixed day. Every case copies
that repository, changes one thing, and runs `daw verify` on a detached
checkout, as CI does, naming the pull request's branch. No model, no real CI:
a forge, when one is asked, is a fake `gh` on PATH (`tests/fakecli.py`).
The copies take `.git` whole, so git's background maintenance stays off in
every repository built here (#196): it could remove a file mid-copy.
"""
import base64
import datetime
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from fakecli import FakeCLI
from registry_seed import seed  # #106: a ticket is born in the registry

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")


def _load(name):
    spec = importlib.util.spec_from_file_location(
        "verify_fixture_" + name, os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P = _load("test_ticket_proof")          # the ticket walk, read rather than copied
V = _load("test_validators")            # the SAST report and its suppression block
TICKET, BRANCH = P.TICKET, P.BRANCH
SAST = "docs/daw/security/sast-%s.md" % TICKET
# The day the SAST report was validated on, and the last day its one
# suppression is in date: verify on the day after it is past its review date.
EARNED = datetime.date(2026, 3, 2)
DUE = datetime.date(2026, 3, 10)


def _sast_report():
    skill = open(os.path.join(ROOT, "skills", "daw-security-sast", "SKILL.md"),
                 encoding="utf-8").read()
    at = skill.index("### The report, in the shape the validator reads")
    body = re.search(r"```markdown\n(.*?)```", skill[at:], re.S).group(1)
    body = body.replace("{ticket}", TICKET)
    return V._with(body, V._suppression(EARNED.isoformat(), DUE.isoformat()))


def _set_env(home, mp):
    cfg = home / ".gitconfig"
    # No background maintenance (#196): `repo` and `member` copy `.git` whole,
    # and a gc or maintenance a commit starts could remove a file mid-copy.
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n"
                   "[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n")
    mp.setenv("HOME", str(home))
    mp.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    mp.delenv("CLAUDE_PROJECT_DIR", raising=False)
    mp.delenv("DAW_BRANCH", raising=False)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The one ticket every case copies: built once (the suite's time budget, #138)."""
    base = tmp_path_factory.mktemp("verify")
    home = base / "home"
    home.mkdir()
    with pytest.MonkeyPatch.context() as mp:
        _set_env(home, mp)
        repo = P.make_repo(base)
        P.to_plan(repo)
        P.earn_spec(repo)
        P.write(repo, SAST, _sast_report())
        P.ok(P.run(repo, os.path.join(SCRIPTS, "validate_sast.py"), SAST, "--tier", "FEATURE",
                   "--today", EARNED.isoformat()))
        P.commit_docs(repo, "docs: the SAST report")
        P.git(repo, "add", "--", "daw/tickets")
        P.git(repo, "commit", "-q", "-m", "chore(daw): the SAST receipt")
    return base


@pytest.fixture()
def repo(built, tmp_path, monkeypatch):
    """A copy of the built ticket, checked out detached, as CI checks it out."""
    work = tmp_path / "w"
    shutil.copytree(str(built), str(work), symlinks=True)
    _set_env(work / "home", monkeypatch)
    r = work / "first"
    P.git(r, "checkout", "-q", "--detach")
    return r


def _maintenance_config(repo):
    """What `git config --get` answers for the two keys that keep git's
    background maintenance from running while `shutil.copytree` copies `.git`
    (#196): an empty answer when a key is not set."""
    return {key: P.git(repo, "config", "--get", key, check=False)
            for key in ("maintenance.auto", "gc.auto")}


@pytest.mark.parametrize("key, value", [("maintenance.auto", "false"), ("gc.auto", "0")])
def test_196_c3_set_env_turns_each_maintenance_key_off(key, value, tmp_path, monkeypatch):
    """Each key alone: the configuration `_set_env` writes loses either and this fails."""
    _set_env(tmp_path, monkeypatch)
    assert P.git(tmp_path, "config", "--global", "--get", key, check=False) == value


def test_196_c1_the_built_repository_runs_no_background_maintenance(built, monkeypatch):
    _set_env(built / "home", monkeypatch)
    assert _maintenance_config(built / "first") == {"maintenance.auto": "false",
                                                   "gc.auto": "0"}


def verify(repo, *extra, branch=BRANCH, today=EARNED):
    argv = [sys.executable, DAW, "verify", "--repo", str(repo)]
    if branch is not None:
        argv += ["--branch", branch]
    if today is not None:
        argv += ["--today", today.isoformat()]
    return subprocess.run(argv + list(extra), capture_output=True, text=True, cwd=str(repo),
                          timeout=300)


def status(repo):
    return P.git(repo, "status", "--porcelain", "--untracked-files=all")


def lines(r, verdict):
    return [ln for ln in r.stdout.splitlines() if ln.startswith(verdict + " ")]


def folder(repo):
    return repo / "daw" / "tickets" / TICKET


def receipt(repo, prefix):
    names = [n for n in os.listdir(folder(repo) / "receipts") if n.startswith(prefix + "-")]
    assert len(names) == 1, names
    return folder(repo) / "receipts" / names[0]


def commit_all(repo, message):
    P.git(repo, "add", "-A")
    P.git(repo, "commit", "-q", "-m", message)


# ── C1: an unedited ticket passes, and every validator's table is printed ────

def test_c1_an_unedited_ticket_passes_and_prints_every_validators_table(repo):
    before = status(repo)
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    out = r.stdout
    assert out.rstrip().splitlines()[-1] == "PASSED", out[-1500:]
    # Each receipt's validator, its table in full.
    for header in ("/daw-validate-prd openspec/changes/", "/daw-validate-spec ",
                   "/daw-validate-sast "):
        assert header in out, header + " is not in the output:\n" + out[-3000:]
    assert "F-SAST-19" in out and "F-PRD-LOOP" in out, out[-3000:]
    # One line per check, each with its rule.
    for rule in ("V1-receipt", "V2-gate", "V3-journal", "V4-config"):
        assert any(rule in ln for ln in lines(r, "PASS")), rule + " passed nowhere:\n" + out[-2000:]
    assert not lines(r, "FAIL") and not lines(r, "NO VERDICT"), out[-2000:]
    # It only reads: nothing in the checkout changed.
    assert status(repo) == before


def test_c1_json_says_the_same_for_machines(repo):
    r = verify(repo, "--json")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    data = json.loads(r.stdout)
    assert data["ticket"] == TICKET and data["result"] == "PASSED"
    assert {c["verdict"] for c in data["checks"]} == {"PASS"}
    assert all({"rule", "verdict", "subject", "reason"} <= set(c) for c in data["checks"])


# ── C2: the spec edited after its receipt, and committed ─────────────────────

def test_c2_a_spec_edited_after_its_receipt_fails_naming_the_spec_receipt(repo):
    spec_receipt = receipt(repo, "spec-validated")
    rel = "daw/tickets/%s/receipts/%s" % (TICKET, spec_receipt.name)
    with open(repo / P.SPEC, "a", encoding="utf-8") as fh:
        fh.write("\nOne more sentence nobody validated.\n")
    commit_all(repo, "docs: the spec, edited after its approval")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    assert r.stdout.rstrip().splitlines()[-1].startswith("FAILED ("), r.stdout[-1500:]
    failed = [ln for ln in lines(r, "FAIL") if "V1-receipt" in ln]
    assert any(rel in ln and P.SPEC in ln for ln in failed), "\n".join(lines(r, "FAIL"))
    # The other receipts still pass: the failure is the spec's, and only it.
    assert any("prd-validated-" in ln for ln in lines(r, "PASS")), r.stdout[-2000:]


# ── C3: a receipt file edited by hand ────────────────────────────────────────

@pytest.mark.parametrize("edit", [
    lambda text: text.replace("tier: FEATURE", "tier: FIX"),
    lambda text: text.replace("openspec: openspec/changes/", "openspec: openspec/changes/x"),
    lambda text: text + "reviewed: by hand\n",
], ids=["tier", "openspec-seal", "extra-line"])
def test_c3_a_receipt_edited_by_hand_fails_naming_it(repo, edit):
    path = receipt(repo, "spec-validated")
    rel = "daw/tickets/%s/receipts/%s" % (TICKET, path.name)
    text = path.read_text(encoding="utf-8")
    edited = edit(text)
    assert edited != text
    path.write_text(edited, encoding="utf-8")
    commit_all(repo, "chore: a receipt, edited")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    failed = [ln for ln in lines(r, "FAIL") if "V1-receipt" in ln]
    assert any(rel in ln for ln in failed), "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


def test_c3_a_receipt_renamed_to_another_digest_fails_naming_it(repo):
    path = receipt(repo, "sast-validated")
    forged = path.with_name("sast-validated-0123456789ab")
    path.rename(forged)
    commit_all(repo, "chore: a receipt, renamed")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any("V1-receipt" in ln and forged.name in ln for ln in lines(r, "FAIL")), \
        "\n".join(lines(r, "FAIL"))


# ── C4: a transition removed from the journal; a gate claimed with no receipt ─

def test_c4_a_journal_with_a_transition_removed_fails_naming_it(repo):
    path = folder(repo) / "journal.jsonl"
    kept, removed = [], None
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        rec = json.loads(line) if line.strip() else {}
        if removed is None and rec.get("from") == "DEFINE" and rec.get("to") == "PLAN":
            removed = rec
            continue
        kept.append(line)
    assert removed is not None, "the fixture's journal has no DEFINE → PLAN"
    path.write_text("".join(kept), encoding="utf-8")
    commit_all(repo, "chore: a transition, dropped from the journal")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    failed = [ln for ln in lines(r, "FAIL") if "V3-journal" in ln]
    assert any("DEFINE → PLAN" in ln and re.search(r"transition \d+", ln) for ln in failed), \
        "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


@pytest.mark.parametrize("how", ["claimed", "receipt-deleted"])
def test_c4_a_gate_the_state_claims_with_no_receipt_fails_naming_the_gate(repo, how):
    state_path = folder(repo) / "state.json"
    if how == "claimed":
        gate = "threat"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["gates"][gate] = True
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    else:
        gate = "spec"
        receipt(repo, "spec-validated").unlink()
    commit_all(repo, "chore: a gate with no receipt")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    assert any(ln.startswith("FAIL V2-gate %s:" % gate) for ln in lines(r, "FAIL")), \
        "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


# ── C5: a receipt's age is not a failure; an expired suppression is ──────────

def test_c5_a_spec_receipt_earned_last_week_passes_today(repo):
    path = receipt(repo, "spec-validated")
    week_ago = (EARNED - datetime.timedelta(days=7)).isoformat()
    text = re.sub(r"^at: \d{4}-\d\d-\d\d", "at: " + week_ago, path.read_text(encoding="utf-8"),
                  flags=re.M)
    assert "at: " + week_ago in text
    path.write_text(text, encoding="utf-8")
    commit_all(repo, "chore: the spec receipt, as earned a week ago")
    r = verify(repo, today=EARNED)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert any(path.name in ln for ln in lines(r, "PASS")), r.stdout[-2000:]


def test_c5_a_sast_suppression_that_expired_yesterday_fails_naming_it(repo):
    sast = receipt(repo, "sast-validated")
    assert verify(repo, today=DUE).returncode == 0          # its last day in date
    r = verify(repo, today=DUE + datetime.timedelta(days=1))
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    failed = [ln for ln in lines(r, "FAIL") if "V1-receipt" in ln and sast.name in ln]
    assert failed, "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]
    assert "F-SAST-19" in failed[0] and "S-01" in failed[0] \
        and "due %s" % DUE.isoformat() in failed[0], failed[0]


# ── C7: the workspace commit the ticket recorded, asked of the forge ─────────

WS, WS_SHA = "acme/ws", "a" * 40
WS_TEXT = "version: 1\nforge: github\n"
FAMILY = ("## Repo family\n\n| Field | Value |\n|---|---|\n| Family | fam |\n"
          "| Workspace | %s |\n| Provides | api |\n| Consumed by | none |\n"
          "| Consumes | none |\n" % WS)


def _contents(text):
    return {"out": json.dumps({"type": "file", "encoding": "base64",
                               "content": base64.b64encode(text.encode()).decode()})}


WS_REPO = {"out": json.dumps({"full_name": WS, "default_branch": "main"})}


def _ws_default_routes():
    """The workspace's file at its default branch, as CLASSIFY reads it."""
    return {"api repos/%s" % WS: {"out": json.dumps({"default_branch": "main"})},
            "api repos/%s/commits/main --jq .sha" % WS: {"out": WS_SHA + "\n"},
            "api repos/%s/contents/.daw/config.yml?ref=%s" % (WS, WS_SHA): _contents(WS_TEXT)}


@pytest.fixture(scope="module")
def built_member(tmp_path_factory):
    """A ticket of a family member: its organization level is the workspace's
    file, read through a fake `gh` when the ticket left CLASSIFY."""
    base = tmp_path_factory.mktemp("verify-member")
    home = base / "home"
    home.mkdir()
    with pytest.MonkeyPatch.context() as mp:
        _set_env(home, mp)
        FakeCLI(base, mp).add("gh", _ws_default_routes())
        repo = P.make_repo(base)
        P.write(repo, "AGENTS.md", "# member\n\n" + FAMILY)
        P.git(repo, "add", "AGENTS.md")
        P.git(repo, "commit", "-q", "-m", "docs: the family")
        # A family's ticket is born in its workspace's registry (#106): a
        # clone of the workspace beside the member names it.
        ws_origin = base / "ws.git"
        P.git(base, "init", "-q", "--bare", "-b", "main", str(ws_origin))
        P.git(base, "clone", "-q", str(ws_origin), str(base / "ws"))
        seed(repo, TICKET)
        P.ok(P.transition(repo, "--to", "CLASSIFY", "--action", "classify: the catalog",
                          "--write"))
        P.write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
        # The impact verdict a family member leaves CLASSIFY with, and the
        # receipt `family_impact.py --validate` writes for it.
        verdict = "impacta: este repo. Sin impacto: el resto, por sus razones.\n"
        P.write(repo, ".daw-work/impact-%s.md" % TICKET, verdict)
        P.write(repo, ".daw-sessions/impact-validated-%s"
                % hashlib.sha256(verdict.encode()).hexdigest()[:12], "x\n")
        P.ok(P.transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket", TICKET,
                          "--title", "the catalog", "--branch-name", "product-catalog",
                          "--action", "classified: a feature", "--write"))
    return base


@pytest.fixture()
def member(built_member, tmp_path, monkeypatch):
    work = tmp_path / "m"
    shutil.copytree(str(built_member), str(work), symlinks=True)
    _set_env(work / "home", monkeypatch)
    r = work / "first"
    P.git(r, "checkout", "-q", "--detach")
    return r, FakeCLI(tmp_path, monkeypatch)


def test_196_c2_the_built_member_repository_runs_no_background_maintenance(built_member,
                                                                          monkeypatch):
    _set_env(built_member / "home", monkeypatch)
    assert _maintenance_config(built_member / "first") == {"maintenance.auto": "false",
                                                          "gc.auto": "0"}


def _recorded_workspace(repo):
    with open(folder(repo) / "config.json", encoding="utf-8") as fh:
        return json.load(fh)["workspace"]


def test_c7_the_recorded_workspace_commit_at_the_forge_passes(member):
    repo, fakes = member
    assert _recorded_workspace(repo)["sha"] == WS_SHA
    fakes.add("gh", {"api repos/%s" % WS: WS_REPO,
                     "api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {"out": WS_SHA + "\n"},
                     "api repos/%s/contents/.daw/config.yml?ref=%s" % (WS, WS_SHA):
                         _contents(WS_TEXT)})
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert any("V4-config" in ln and WS_SHA in ln for ln in lines(r, "PASS")), r.stdout[-2000:]
    assert ["api", "repos/%s/commits/%s" % (WS, WS_SHA), "--jq", ".sha"] in fakes.calls("gh")


def test_c7_a_recorded_workspace_sha_the_forge_does_not_have_fails_naming_it(member):
    repo, fakes = member
    fakes.add("gh", {"api repos/%s" % WS: WS_REPO,
                     "api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {
        "rc": 1, "err": "gh: No commit found for SHA: %s (HTTP 422)\n" % WS_SHA}})
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    failed = [ln for ln in lines(r, "FAIL") if "V4-config" in ln]
    assert failed and WS_SHA in failed[0], "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


def test_c7_a_workspace_file_that_differs_at_that_commit_fails(member):
    repo, fakes = member
    fakes.add("gh", {"api repos/%s" % WS: WS_REPO,
                     "api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {"out": WS_SHA + "\n"},
                     "api repos/%s/contents/.daw/config.yml?ref=%s" % (WS, WS_SHA):
                         _contents("version: 1\nforge: azure\n")})
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any("V4-config" in ln and WS_SHA in ln for ln in lines(r, "FAIL")), r.stdout[-2000:]


@pytest.mark.parametrize("answer", [
    {},                                                   # gh answers nothing it is asked
    {"api repos/%s" % WS: WS_REPO,
     "api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {
        "rc": 1, "err": "gh: HTTP 401: Bad credentials\n"}},
    # A private workspace `github.token` cannot see: GitHub answers 404 for the
    # repository and its commits alike, which says nothing about the commit.
    {"api repos/%s" % WS: {"rc": 1, "err": "gh: Not Found (HTTP 404)\n"},
     "api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {
        "rc": 1, "err": "gh: Not Found (HTTP 404)\n"}},
], ids=["no-answer", "unauthenticated", "repo-unreadable"])
def test_c7_a_forge_that_cannot_be_asked_is_no_verdict_and_never_passes(member, answer):
    repo, fakes = member
    fakes.add("gh", answer)
    r = verify(repo)
    assert r.returncode == 2, r.stdout[-3000:] + r.stderr[-2000:]
    assert any("V4-config" in ln and WS_SHA in ln for ln in lines(r, "NO VERDICT")), \
        r.stdout[-2000:]
    assert r.stdout.rstrip().splitlines()[-1].startswith("FAILED ("), r.stdout[-500:]


# ── C9: a branch that names no ticket ────────────────────────────────────────

def test_c9_a_branch_that_names_no_ticket_fails_by_default_saying_so(repo):
    r = verify(repo, branch="chore/tidy-up")
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    failed = lines(r, "FAIL")
    assert len(failed) == 1 and failed[0].startswith("FAIL V0-no-ticket `chore/tidy-up`"), failed
    assert "names no ticket" in failed[0] and "verify.allow-no-ticket" in failed[0], failed[0]
    assert r.stdout.rstrip().splitlines()[-1] == "FAILED (1)", r.stdout[-500:]


def test_c9_a_detached_head_with_no_branch_named_fails_saying_so(repo):
    r = verify(repo, branch=None)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    assert any(ln.startswith("FAIL V0-no-ticket") and "--branch" in ln
               for ln in lines(r, "FAIL")), r.stdout[-1000:]


def test_c9_the_organization_may_let_a_branch_with_no_ticket_pass(repo):
    P.write(repo, ".daw/config.yml", "version: 2\nverify:\n  allow-no-ticket: true\n")
    commit_all(repo, "chore: branches with no ticket pass")
    r = verify(repo, branch="chore/tidy-up")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert any(ln.startswith("PASS V0-no-ticket") and "allow-no-ticket" in ln
               for ln in lines(r, "PASS")), r.stdout[-1000:]


# ── C10: each check has a test its mutation fails ────────────────────────────
#
# The criteria above reach V0, V1, V2's gates, V3's journal, V4's forge and
# `--check`. These reach the rest, so every fault `scripts/mutate.py` injects
# in `daw_verify.py` is caught by a test that names it.

def test_c10_a_receipt_no_validator_is_recorded_as_writing_fails_v2(repo):
    spec = receipt(repo, "spec-validated")
    path = folder(repo) / "journal.jsonl"
    kept = [ln for ln in path.read_text(encoding="utf-8").splitlines(keepends=True)
            if not (ln.strip() and json.loads(ln).get("record") == "receipt"
                    and json.loads(ln).get("name") == spec.name)]
    path.write_text("".join(kept), encoding="utf-8")
    commit_all(repo, "chore: a receipt's record, dropped")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any(ln.startswith("FAIL V2-gate daw/tickets/%s/receipts/%s" % (TICKET, spec.name))
               and "no validator is recorded" in ln for ln in lines(r, "FAIL")), \
        "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


def test_c10_a_state_that_does_not_replay_fails_v3(repo):
    path = folder(repo) / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["phase"] == "PLAN"
    state["phase"] = "VERIFY"                 # no history entry ever took it there
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    commit_all(repo, "chore: the phase, moved by hand")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any("V3-journal" in ln and "does not replay" in ln for ln in lines(r, "FAIL")), \
        "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


def test_c10_a_history_that_is_not_the_journals_fails_v3_naming_it(repo):
    path = folder(repo) / "history.md"
    path.write_text(path.read_text(encoding="utf-8").replace("DEFINE → PLAN", "DEFINE → CODE"),
                    encoding="utf-8")
    commit_all(repo, "chore: history.md, edited")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any(ln.startswith("FAIL V3-journal daw/tickets/%s/history.md" % TICKET)
               for ln in lines(r, "FAIL")), "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


def test_c10_an_edited_recorded_config_fails_v4_naming_it(repo):
    path = folder(repo) / "config.json"
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["effective"] = dict(rec.get("effective") or {}, forge="azure")
    path.write_text(json.dumps(rec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    commit_all(repo, "chore: the recorded config, edited")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any(ln.startswith("FAIL V4-config daw/tickets/%s/config.json" % TICKET)
               for ln in lines(r, "FAIL")), "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


@pytest.mark.parametrize("workspace", ["DiluxOne/workspace", ["DiluxOne/workspace"],
                                       {"slug": "DiluxOne/workspace"}],
                         ids=["string", "list", "no-sha"])
def test_c10_a_recorded_workspace_that_is_not_slug_and_sha_fails_v4_naming_it(repo, workspace):
    """A hand-edited `workspace` whose `sha` is still the state's (none: this
    ticket recorded no workspace), so `verify_record` lets it through, is a
    FAIL line naming config.json, never a traceback or a question to a forge.
    One with a `sha` the state did not record is `verify_record`'s to refuse."""
    path = folder(repo) / "config.json"
    rec = json.loads(path.read_text(encoding="utf-8"))
    assert not rec.get("workspace"), rec
    rec["workspace"] = workspace
    path.write_text(json.dumps(rec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    commit_all(repo, "chore: the recorded workspace, edited")
    r = verify(repo)
    assert "Traceback" not in r.stderr, r.stderr[-2000:]
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    assert any(ln.startswith("FAIL V4-config daw/tickets/%s/config.json" % TICKET)
               and "`workspace`" in ln for ln in lines(r, "FAIL")), \
        "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


def test_c10_a_claimed_sast_gate_is_judged_by_todays_rerun_not_its_receipts_day(repo):
    """The SAST receipt was earned on EARNED; V1 re-runs it against the day
    verify is asked on, so V2 does not refuse it for its date."""
    path = folder(repo) / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["gates"]["sast"] = True
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    commit_all(repo, "chore: the sast gate")
    r = verify(repo, today=DUE)
    assert r.returncode == 0, r.stdout[-3000:]
    assert any(ln.startswith("PASS V2-gate sast") for ln in lines(r, "PASS")), r.stdout[-2000:]


@pytest.mark.parametrize("allow", [None, "false"])
def test_c10_a_legacy_ticket_is_not_verifiable_and_passes_only_where_allowed(repo, allow):
    P.write(repo, ".daw-state.json", json.dumps({"phase": "CODE", "tier": "FIX",
                                                 "ticket": "OLD-1", "history": []}))
    if allow is not None:
        P.write(repo, ".daw/config.yml", "version: 2\nverify:\n  allow-legacy: %s\n" % allow)
    commit_all(repo, "chore: a legacy ticket")
    r = verify(repo, branch="fix/OLD-1-old-bug")
    verdict = "PASS" if allow is None else "FAIL"
    assert r.returncode == (0 if allow is None else 1), r.stdout[-3000:]
    got = [ln for ln in lines(r, verdict) if ln.startswith(verdict + " V5-legacy")]
    assert got and "not verifiable" in got[0], r.stdout[-2000:]


def test_c10_every_verify_test_runs_on_temporary_repositories_and_fake_forges():
    with open(os.path.abspath(__file__), encoding="utf-8") as fh:
        src = fh.read()
    # No forge CLI, no model CLI, no key: git, python and the fakes on PATH.
    assert not re.search(r"""\[\s*["'](gh|az|opencode|claude)["']""", src)
    assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "AZURE" + "_DEVOPS")), src)
    assert "FakeCLI(tmp_path, monkeypatch)" in src and "tmp_path_factory.mktemp(" in src


def test_c10_an_open_legacy_state_does_not_excuse_the_ticket_the_branch_names(repo):
    """V5 is for a ticket with no folder. A pull request that adds an open
    legacy state beside its ticket's folder has that folder verified anyway."""
    P.write(repo, ".daw-state.json", json.dumps({"phase": "CODE", "tier": "FIX",
                                                 "ticket": "OLD-1", "history": []}))
    with open(repo / P.SPEC, "a", encoding="utf-8") as fh:
        fh.write("\nOne more sentence nobody validated.\n")
    commit_all(repo, "chore: a legacy state, and the spec edited")
    r = verify(repo)
    assert r.returncode != 0, r.stdout[-3000:]
    assert not any("V5-legacy" in ln and "not verifiable" in ln for ln in r.stdout.splitlines())
    assert any("V1-receipt" in ln and "spec-validated-" in ln for ln in lines(r, "FAIL")), \
        r.stdout[-2000:]


# ── #209: a receipt a later one replaced, and the receipts no validator writes ─

def receipt_rel(name):
    return "daw/tickets/%s/receipts/%s" % (TICKET, name)


def _reword(repo):
    with open(repo / P.SPEC, "a", encoding="utf-8") as fh:
        fh.write("\nOne more sentence.\n")


def _validated_again(repo):
    """The Spec, edited and validated again on its branch: `(the first receipt, the new one)`."""
    first = receipt(repo, "spec-validated").name
    P.git(repo, "checkout", "-q", BRANCH)
    _reword(repo)
    P.ok(P.run(repo, os.path.join(SCRIPTS, "validate_spec.py"), P.SPEC, "--tier", "FEATURE"))
    new, = [n for n in os.listdir(folder(repo) / "receipts")
            if n.startswith("spec-validated-") and n != first]
    return first, new


def _rows(r, name):
    return [ln for ln in r.stdout.splitlines() if receipt_rel(name) + ":" in ln
            and re.match("(PASS|FAIL|NO VERDICT) V", ln)]


@pytest.mark.parametrize("spent", [False, True], ids=["replaced", "by-a-loop"])
def test_209_a_replaced_receipt_is_superseded_and_passes(repo, spent):
    if spent:
        # The corrective loop that is why the Spec was validated again.
        with open(folder(repo) / "journal.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"record": "spent", "gates": ["spec"], "ticket": TICKET}) + "\n")
    first, new = _validated_again(repo)
    commit_all(repo, "docs: the spec, validated again")
    r = verify(repo)
    assert _rows(r, first) == ["PASS V1-receipt %s: superseded by %s" % (receipt_rel(first), new)], \
        r.stdout[-3000:]
    assert all(ln.startswith("PASS") for ln in _rows(r, new)) and _rows(r, new), r.stdout[-3000:]
    assert r.returncode == 0, r.stdout[-3000:]


def test_209_a_superseded_receipt_is_still_one_a_validator_wrote(repo):
    first, _ = _validated_again(repo)
    forged = "spec-validated-0123456789ab"
    shutil.copy(folder(repo) / "receipts" / first, folder(repo) / "receipts" / forged)
    commit_all(repo, "docs: the spec, and a receipt by hand")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert [ln.split(" ")[:2] for ln in _rows(r, forged)] == [["FAIL", "V1-receipt"],
                                                              ["FAIL", "V2-gate"]], r.stdout[-3000:]


@pytest.mark.parametrize("how", ["edited-again", "gone", "older"])
def test_209_a_receipt_no_newer_one_replaced_still_fails(repo, how):
    first, new = _validated_again(repo)
    if how == "edited-again":
        _reword(repo)                                   # neither is of this text
    elif how == "gone":
        os.unlink(folder(repo) / "receipts" / new)
    else:                                               # the journal says the first came last
        path = folder(repo) / "journal.jsonl"
        kept = path.read_text(encoding="utf-8").splitlines(keepends=True)
        old = next(ln for ln in kept if json.loads(ln).get("name") == first)
        path.write_text("".join(kept) + old, encoding="utf-8")
    commit_all(repo, "docs: the spec")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any(ln.startswith("FAIL V1-receipt") for ln in _rows(r, first)), r.stdout[-3000:]


SCAN = "Spec: %s sha256:%s\nUndeclared:\n- none\nWriters:\n- %s\n"


def _scan_receipt(repo, writer):
    """The scan in the ticket's evidence, and the receipt of it, witnessed."""
    import impact_scan
    text = SCAN % (P.SPEC, "0" * 64, writer)
    P.write(repo, "daw/tickets/%s/evidence/%s" % (TICKET, impact_scan.scan_name(TICKET)), text)
    name = impact_scan.receipt_name(text)
    P.write(repo, receipt_rel(name), "x\n")
    with open(folder(repo) / "journal.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "receipt", "name": name, "ticket": TICKET}) + "\n")
    return name


def test_209_a_replaced_impact_scan_receipt_is_superseded(repo, monkeypatch):
    monkeypatch.syspath_prepend(SCRIPTS)
    first, new = _scan_receipt(repo, "none"), _scan_receipt(repo, "app/export.py")
    commit_all(repo, "chore: a scan, made again")
    r = verify(repo)
    assert _rows(r, first) == ["PASS V1-receipt %s: superseded by %s" % (receipt_rel(first), new)], \
        r.stdout[-3000:]
    assert [ln.split(" ")[0] for ln in _rows(r, new)] == ["PASS"], r.stdout[-3000:]


JSON_RECEIPTS = ["test-red-1.json", "test-green-12.json", "test-coverage.json",
                 "test-coverage-base.json"]


def _json_receipts(repo, monkeypatch, names):
    monkeypatch.syspath_prepend(SCRIPTS)
    import daw_tests
    P.git(repo, "checkout", "-q", BRANCH)
    for name in names:
        daw_tests.write_receipt(str(repo), TICKET, name, {"exit_code": 0, "ticket": TICKET})


def test_209_the_receipts_of_daw_test_and_of_coverage_pass(repo, monkeypatch):
    _json_receipts(repo, monkeypatch, JSON_RECEIPTS)
    commit_all(repo, "chore: the project's tests ran")
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:]
    for name in JSON_RECEIPTS:
        assert [ln.split(" ")[:2] for ln in _rows(r, name)] == [["PASS", "V1-receipt"]], name


def test_209_one_of_those_edited_or_of_another_name_fails_naming_it(repo, monkeypatch):
    others = ["test-blue-1.json", "test-red-1.json.bak"]
    _json_receipts(repo, monkeypatch, JSON_RECEIPTS + others)
    for name in JSON_RECEIPTS:
        path = folder(repo) / "receipts" / name
        path.write_text(path.read_text(encoding="utf-8").replace("0", "1"), encoding="utf-8")
    commit_all(repo, "chore: the receipts, edited")
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    for name in JSON_RECEIPTS + others:
        failed, = [ln for ln in _rows(r, name) if ln.startswith("FAIL")]
        assert ("journal" if name in JSON_RECEIPTS else "not a receipt any gate reads") in failed


# ── #107: V6-family, each `done` part of a split has its merge at the forge ──

GH_API_SEARCH = "pr list --repo owner/api --state merged --search head:%s --limit 100" % TICKET
GH_API_ALL = "pr list --repo owner/api --state merged --limit 1000"


def _push_parts(repo, parts):
    """The ticket's record rewritten on the registry with `parts`, pushed as a
    hand would push it: `daw verify` must not take its word."""
    sys.path.insert(0, SCRIPTS)
    import daw_tickets as dt
    remote, ref = dt.registry(str(repo))
    tip = dt.fetch(str(repo), remote, ref)
    rec = dt.load(str(repo), TICKET, ref)
    path = "%s/%s.md" % (dt.FOLDER, TICKET)
    sha = dt._commit(str(repo), tip, {path: dt.render(dict(rec, parts=parts), path)}, "by hand")
    assert dt._push(str(repo), remote, sha) is None
    P.git(repo, "update-ref", "-d", ref)     # verify fetches it again, as CI does


SPLIT_DONE = [{"repo": "owner/api", "depends": [], "status": "done"},
              {"repo": "owner/web", "depends": ["owner/api"], "status": "pending"}]


def _v6(r, verdict):
    return [ln for ln in lines(r, verdict) if "V6-family" in ln]


def test_107_a_ticket_that_is_not_a_family_passes_v6(repo):
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:]
    assert any("not a family" in ln for ln in _v6(r, "PASS")), r.stdout[-2000:]


def test_107_a_done_part_with_its_merge_passes(repo, tmp_path, monkeypatch):
    _push_parts(repo, SPLIT_DONE)
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {GH_API_SEARCH: {"out": json.dumps(
        [{"number": 5, "headRefName": "feat/%s-x" % TICKET, "state": "MERGED"}])}})
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
    assert any("owner/api" in ln and "#5" in ln for ln in _v6(r, "PASS")), r.stdout[-2000:]
    # Only the done part is asked of the forge.
    assert {c[3] for c in fakes.calls("gh") if c[:2] == ["pr", "list"]} == {"owner/api"}


def test_107_a_done_part_with_no_merge_fails_naming_it(repo, tmp_path, monkeypatch):
    _push_parts(repo, SPLIT_DONE)
    FakeCLI(tmp_path, monkeypatch).add("gh", {GH_API_SEARCH: {"out": "[]"},
                                              GH_API_ALL: {"out": json.dumps(
        [{"number": 6, "headRefName": "feat/%s1-y" % TICKET, "state": "MERGED"}])}})
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any("`done` with no merge in owner/api" in ln for ln in _v6(r, "FAIL")), \
        r.stdout[-2000:]


def test_107_a_forge_that_cannot_be_asked_is_no_verdict(repo, tmp_path, monkeypatch):
    _push_parts(repo, SPLIT_DONE)
    FakeCLI(tmp_path, monkeypatch).add("gh", {"pr list": {"rc": 1, "err": "HTTP 502: down\n"}})
    r = verify(repo)
    assert r.returncode == 2, r.stdout[-3000:]
    assert any("HTTP 502" in ln for ln in _v6(r, "NO VERDICT")), r.stdout[-2000:]


def test_107_no_registry_remote_is_not_applicable(repo):
    P.git(repo, "remote", "remove", "origin")
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:]
    assert any("not applicable" in ln for ln in _v6(r, "PASS")), r.stdout[-2000:]


def test_107_a_registry_that_cannot_be_fetched_is_no_verdict(repo, tmp_path):
    P.git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    r = verify(repo)
    assert r.returncode == 2, r.stdout[-3000:]
    assert any("gone.git" in ln or "cannot be reached" in ln for ln in _v6(r, "NO VERDICT")), \
        r.stdout[-2000:]


def test_107_a_family_member_with_no_workspace_clone_is_not_applicable(member):
    """A CI checkout of a family member has no clone of the workspace beside
    it: V6 cannot name the registry, and says it does not apply, rather than
    turning every ticket of every member into NO VERDICT."""
    repo, fakes = member
    P.write(repo, "AGENTS.md", "# member\n\n" + FAMILY)
    P.git(repo, "add", "AGENTS.md")
    P.git(repo, "commit", "-q", "-m", "docs: the family")
    shutil.rmtree(str(repo.parent / "ws"))
    fakes.add("gh", {"api repos/%s" % WS: WS_REPO,
                     "api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {"out": WS_SHA + "\n"},
                     "api repos/%s/contents/.daw/config.yml?ref=%s" % (WS, WS_SHA):
                         _contents(WS_TEXT)})
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    passed = _v6(r, "PASS")
    assert passed and "not applicable" in passed[0] and "clone it there" in passed[0], \
        r.stdout[-2000:]
    assert not _v6(r, "NO VERDICT"), r.stdout[-2000:]
    assert not [c for c in fakes.calls("gh") if c[:2] == ["pr", "list"]], fakes.calls("gh")


def test_107_a_family_section_that_cannot_be_read_is_no_verdict(member):
    repo, _ = member
    P.write(repo, "AGENTS.md", "# member\n\n" + FAMILY.replace("| Workspace | %s |" % WS,
                                                               "| Workspace | not a slug |"))
    P.git(repo, "add", "AGENTS.md")
    P.git(repo, "commit", "-q", "-m", "docs: a broken family")
    r = verify(repo)
    assert any("the registry cannot be named" in ln for ln in _v6(r, "NO VERDICT")), \
        r.stdout[-3000:] + r.stderr[-2000:]
