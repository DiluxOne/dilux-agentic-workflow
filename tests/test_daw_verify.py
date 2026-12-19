"""#105: `daw verify`, the pull request check that recomputes a ticket's proof.

One ticket is built once, with the real `transition.py` and the real
validators (the walk `tests/test_ticket_proof.py` already makes: an OpenSpec
change validated and its define gate claimed, a spec validated and its gate
claimed), plus a SAST report validated against a fixed day. Every case copies
that repository, changes one thing, and runs `daw verify` on a detached
checkout, as CI does, naming the pull request's branch. No model, no real CI:
a forge, when one is asked, is a fake `gh` on PATH (`tests/fakecli.py`).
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
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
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


def _recorded_workspace(repo):
    with open(folder(repo) / "config.json", encoding="utf-8") as fh:
        return json.load(fh)["workspace"]


def test_c7_the_recorded_workspace_commit_at_the_forge_passes(member):
    repo, fakes = member
    assert _recorded_workspace(repo)["sha"] == WS_SHA
    fakes.add("gh", {"api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {"out": WS_SHA + "\n"},
                     "api repos/%s/contents/.daw/config.yml?ref=%s" % (WS, WS_SHA):
                         _contents(WS_TEXT)})
    r = verify(repo)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert any("V4-config" in ln and WS_SHA in ln for ln in lines(r, "PASS")), r.stdout[-2000:]
    assert ["api", "repos/%s/commits/%s" % (WS, WS_SHA), "--jq", ".sha"] in fakes.calls("gh")


def test_c7_a_recorded_workspace_sha_the_forge_does_not_have_fails_naming_it(member):
    repo, fakes = member
    fakes.add("gh", {"api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {
        "rc": 1, "err": "gh: No commit found for SHA: %s (HTTP 422)\n" % WS_SHA}})
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:] + r.stderr[-2000:]
    failed = [ln for ln in lines(r, "FAIL") if "V4-config" in ln]
    assert failed and WS_SHA in failed[0], "\n".join(lines(r, "FAIL")) or r.stdout[-2000:]


def test_c7_a_workspace_file_that_differs_at_that_commit_fails(member):
    repo, fakes = member
    fakes.add("gh", {"api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {"out": WS_SHA + "\n"},
                     "api repos/%s/contents/.daw/config.yml?ref=%s" % (WS, WS_SHA):
                         _contents("version: 1\nforge: azure\n")})
    r = verify(repo)
    assert r.returncode == 1, r.stdout[-3000:]
    assert any("V4-config" in ln and WS_SHA in ln for ln in lines(r, "FAIL")), r.stdout[-2000:]


@pytest.mark.parametrize("answer", [
    {},                                                   # gh answers nothing it is asked
    {"api repos/%s/commits/%s --jq .sha" % (WS, WS_SHA): {
        "rc": 1, "err": "gh: HTTP 401: Bad credentials\n"}},
], ids=["no-answer", "unauthenticated"])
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
