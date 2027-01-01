"""#102 C7: a ticket opened before the update keeps `.daw-state.json` until it
closes, judged by today's rules and paths, and no new ticket starts in that
checkout while it is open.

The legacy ticket is opened the way it was before #102 (an explicit `--state`
naming the legacy file) and then driven as the model drives it now, with no
`--state`: the resolver finds the legacy file. No model, no network.
"""
import hashlib
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GATE = os.path.join(SCRIPTS, "hook-gate.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
LEGACY = ".daw-state.json"
sys.path.insert(0, os.path.join(ROOT, "tests"))
import legacy_tiers  # noqa: E402  (a ticket opened before the types, #261)
TICKET = "FIX-003"


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    d = tmp_path / "project"
    d.mkdir()
    git(d, "init", "-q", "-b", "main")
    (d / "README.md").write_text("# project\n")
    (d / ".gitignore").write_text(".daw-state.json\n.daw-sessions/\n.daw-work/\n"
                                  ".daw-journal.jsonl\n")
    git(d, "add", "-A")
    git(d, "commit", "-q", "-m", "init")
    git(d, "checkout", "-q", "-b", "fix/FIX-003-typo-log")
    return d


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def receipt(repo, rel, prefix, tier="QUICK-FIX"):
    text = (repo / rel).read_text()
    name = "%s-validated-%s" % (prefix, hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    (repo / ".daw-sessions").mkdir(exist_ok=True)
    (repo / ".daw-sessions" / name).write_text("%s\ntier: %s\n" % (os.path.basename(rel), tier))
    with open(repo / ".daw-journal.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "receipt", "name": name, "file": os.path.basename(rel),
                             "tier": tier}, sort_keys=True) + "\n")


def doc(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def legacy_ticket_in_define(repo):
    """Opened before the update: the state is the legacy file at the root."""
    r = transition(repo, "--state", LEGACY, "--to", "CLASSIFY", "--action", "classify: a typo",
                   "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text("Nothing to report.\n")
    r = subprocess.run([sys.executable, *legacy_tiers.legacy_argv(repo.parent), "--state", LEGACY,
                        "--to", "DEFINE", "--tier", "QUICK-FIX", "--ticket", TICKET, "--title",
                        "a typo", "--action", "classified", "--write"],
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 0, r.stderr


def state(repo):
    return json.loads((repo / LEGACY).read_text())


def pre_hook(repo, rel):
    event = json.dumps({"tool_name": "Write",
                        "tool_input": {"file_path": rel, "content": "x = 1\n"}})
    return subprocess.run([sys.executable, GATE, "--mode", "pre", "--graph", GRAPH,
                           "--repo", str(repo)], input=event, capture_output=True, text=True)


def test_c7_a_legacy_ticket_continues_to_closeout_on_todays_paths(repo):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    legacy_ticket_in_define(repo)
    head = git(repo, "rev-parse", "HEAD")
    assert daw_state.resolve(str(repo)) == ("legacy", str(repo / LEGACY), None)

    # Judged by today's rules: no source in DEFINE, read from the legacy file.
    r = pre_hook(repo, "src/app.py")
    assert r.returncode == 2 and "DEFINE" in r.stderr, r.stderr
    # A new ticket cannot start while it is open.
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: another thing", "--write")
    assert r.returncode == 2
    assert "legacy" in r.stderr and "Finish or pause it" in r.stderr, r.stderr

    doc(repo, "docs/daw/prd/fix-%s.md" % TICKET, "# Fix\n\nThe typo.\n")
    receipt(repo, "docs/daw/prd/fix-%s.md" % TICKET, "prd")
    for args in (("--claim", "define"), ("--to", "CODE", "--action", "brief approved")):
        r = transition(repo, *args, "--write")
        assert r.returncode == 0, r.stderr
    assert state(repo)["phase"] == "CODE"
    assert pre_hook(repo, "src/app.py").returncode == 0     # CODE writes source

    doc(repo, "docs/daw/reports/tests-%s.md" % TICKET, "# Tests\n\nAll green.\n")
    receipt(repo, "docs/daw/reports/tests-%s.md" % TICKET, "tests")
    doc(repo, "docs/daw/security/sast-%s.md" % TICKET, "# SAST\n\nNothing found.\n")
    receipt(repo, "docs/daw/security/sast-%s.md" % TICKET, "sast")
    doc(repo, "docs/daw/specs/decisions-%s.md" % TICKET,
        "No decisions were approved outside the spec during this ticket.\n")
    for args in (("--claim", "tests", "--claim", "sast"),
                 ("--to", "CLOSEOUT", "--action", "implemented")):
        r = transition(repo, *args, "--write")
        assert r.returncode == 0, r.stderr
    assert state(repo)["phase"] == "CLOSEOUT"

    # Today's paths, all the way: no ticket folder, no CLASSIFY file, no
    # commit of DAW's, and the branch is the one the ticket was opened on.
    assert not (repo / "daw").exists()
    assert not (repo / ".daw-sessions" / "classify.json").exists()
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "fix/FIX-003-typo-log"
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: another thing", "--write")
    assert r.returncode == 2 and "legacy" in r.stderr


def test_c7_once_the_legacy_ticket_is_closed_a_new_ticket_starts_in_the_classify_file(repo):
    sys.path.insert(0, SCRIPTS)
    import daw_state
    legacy_ticket_in_define(repo)
    r = transition(repo, "--to", "IDLE", "--action", "abandon: not worth it", "--write")
    assert r.returncode == 0, r.stderr
    assert state(repo)["phase"] == "IDLE"
    assert daw_state.resolve(str(repo))[0] == "none"
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: another thing", "--write")
    assert r.returncode == 0, r.stderr
    assert (repo / ".daw-sessions" / "classify.json").is_file()
    assert state(repo)["phase"] == "IDLE"          # the legacy file is left as it closed


def post_hook(repo, gate=GATE):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": "true"}})
    return subprocess.run([sys.executable, gate, "--mode", "post", "--graph", GRAPH,
                           "--repo", str(repo)], input=event, capture_output=True, text=True)


@pytest.mark.parametrize("kept", [0, 1])       # lost whole, or cut before the edge
def test_261_an_old_ticket_is_told_from_a_new_one_by_its_journal(repo, kept):
    """A state with an old tier and no journal of its edge is what somebody writes
    by hand to walk the short path, so it is refused. Its owner may also have lost
    the journal: the refusal says to restore it, and the ticket then goes on."""
    legacy_ticket_in_define(repo)
    # The hook of before the update is what wrote the edge in the journal.
    before = os.path.join(legacy_tiers.legacy_method(repo.parent), "scripts", "hook-gate.py")
    for gate in (before, GATE):
        r = post_hook(repo, gate)
        assert r.returncode == 0, r.stderr
    journal = repo / ".daw-journal.jsonl"
    whole = journal.read_text(encoding="utf-8")
    edges = [ln for ln in whole.splitlines(True) if "to" in json.loads(ln)]
    assert [json.loads(ln)["to"] for ln in edges] == ["CLASSIFY", "DEFINE"], whole
    journal.unlink()
    if kept:
        journal.write_text(edges[0], encoding="utf-8")
    r = post_hook(repo)
    assert r.returncode == 2 and "QUICK-FIX is no longer a tier" in r.stderr, r.stderr
    assert "if the journal was lost, a person restores it" in r.stderr, r.stderr
    journal.write_text(whole, encoding="utf-8")
    r = post_hook(repo)
    assert r.returncode == 0, r.stderr
    doc(repo, "docs/daw/prd/fix-%s.md" % TICKET, "# Fix\n\nThe typo.\n")
    receipt(repo, "docs/daw/prd/fix-%s.md" % TICKET, "prd")
    for args in (("--claim", "define"), ("--to", "CODE", "--action", "brief approved")):
        r = transition(repo, *args, "--write")
        assert r.returncode == 0, r.stderr
    assert state(repo)["phase"] == "CODE"


def written_receipt(repo, rel, prefix, tier="QUICK-FIX"):
    """A receipt written by the validators' own writer, `daw_receipt.write`."""
    sys.path.insert(0, SCRIPTS)
    import daw_receipt
    text = (repo / rel).read_text()
    return daw_receipt.write(str(repo / rel), prefix, text, tier=tier, root=str(repo))


def test_103_c8_a_legacy_tickets_receipts_and_journal_stay_where_they_are(repo):
    """#103 C8: worked to CLOSEOUT, a legacy ticket's receipts stay in
    `.daw-sessions/`, its journal in `.daw-journal.jsonl` and its config
    record in `.daw-sessions/config-<ticket>.json`; no ticket folder appears."""
    sys.path.insert(0, SCRIPTS)
    import daw_state
    legacy_ticket_in_define(repo)
    where = daw_state.proof_location(str(repo))
    assert where == {"ticket": None, "receipts": str(repo / ".daw-sessions"),
                     "journal": str(repo / ".daw-journal.jsonl"),
                     "evidence": str(repo / ".daw-work")}, where
    assert daw_state.config_path(str(repo), TICKET) == str(
        repo / ".daw-sessions" / ("config-%s.json" % TICKET))
    assert (repo / ".daw-sessions" / ("config-%s.json" % TICKET)).is_file()

    names = []
    doc(repo, "docs/daw/prd/fix-%s.md" % TICKET, "# Fix\n\nThe typo.\n")
    names.append(written_receipt(repo, "docs/daw/prd/fix-%s.md" % TICKET, "prd"))
    for args in (("--claim", "define"), ("--to", "CODE", "--action", "brief approved")):
        r = transition(repo, *args, "--write")
        assert r.returncode == 0, r.stderr
    doc(repo, "docs/daw/reports/tests-%s.md" % TICKET, "# Tests\n\nAll green.\n")
    names.append(written_receipt(repo, "docs/daw/reports/tests-%s.md" % TICKET, "tests"))
    doc(repo, "docs/daw/security/sast-%s.md" % TICKET, "# SAST\n\nNothing found.\n")
    names.append(written_receipt(repo, "docs/daw/security/sast-%s.md" % TICKET, "sast"))
    doc(repo, "docs/daw/specs/decisions-%s.md" % TICKET,
        "No decisions were approved outside the spec during this ticket.\n")
    for args in (("--claim", "tests", "--claim", "sast"),
                 ("--to", "CLOSEOUT", "--action", "implemented")):
        r = transition(repo, *args, "--write")
        assert r.returncode == 0, r.stderr
    assert state(repo)["phase"] == "CLOSEOUT"

    for name in names:
        receipt_file = repo / ".daw-sessions" / name
        assert receipt_file.is_file(), name
        assert not any(ln.startswith("at: ") for ln in receipt_file.read_text().splitlines())
    with open(repo / ".daw-journal.jsonl", encoding="utf-8") as fh:
        recorded = {json.loads(ln).get("name") for ln in fh if ln.strip()}
    assert set(names) <= recorded
    assert not (repo / "daw").exists()
