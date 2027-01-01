"""#103: a ticket's proof lives in its folder, `daw/tickets/<ID>/`, on its branch.

Receipts (`receipts/`), the ticket's journal (`journal.jsonl`), the evidence the
gates read (`evidence/`), the recorded config (`config.json`) and a readable
view of the journal (`history.md`) are written there by DAW's scripts and
committed with the ticket, so a fresh clone of the branch judges the gates on
the same files the first machine did.

Every test builds a temporary repository with a bare `origin`, walks the
ticket with `transition.py --write` and the real validators, and, where the
criterion says so, clones the branch into a second directory and evaluates
the gate there. No model and no forge: `forge.py` stays unconfigured.
"""
import datetime
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import legacy_tiers  # noqa: E402  (a ticket opened before the types, #261)
from registry_seed import seed  # noqa: E402  (#106: a ticket is born in the registry)
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GATE = os.path.join(SCRIPTS, "hook-gate.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
TICKET = "FEAT-001"
BRANCH = "feat/FEAT-001-product-catalog"
SPEC = "docs/daw/specs/spec-FEAT-001.md"


def _fixture(marker, tag):
    """The healthy spec the suite already carries, read rather than copied."""
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        suite = fh.read()
    at = suite.index(marker)
    return suite[suite.index("\n", at) + 1:suite.index("\n" + tag, at)]


def _openspec_define():
    """The OpenSpec change the define suite already carries (#101), read rather than copied."""
    spec = importlib.util.spec_from_file_location(
        "openspec_define_fixture", os.path.join(ROOT, "tests", "test_openspec_define.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# A FEATURE classified since #101 (`what: openspec`) defines an OpenSpec change,
# and its spec links that change and covers every FR and AC of it.
_OS = _openspec_define()
CHANGE = _OS.CHANGE
# The test each scenario of the change names (#210), in the file Block 1 lists.
TESTS = "tests/test_public.py"
SCENARIO_TESTS = {"AC-01": "test_form_visible", "AC-02": "test_campo_faltante_devuelve_400",
                  "AC-03": "test_columnas", "AC-04": "test_export_grande"}
SPEC_TEXT = _OS.linked(_fixture('cat > "$VS/spec-FEAT-001.md" <<\'SPECEOF\'', "SPECEOF").replace(
    "| PRD | docs/daw/prd/prd-FEAT-001.md |\n", "").replace(
    "| FR-01 | Block 1 |", "| FR-01 | Block 1 |\n| FR-02 | Block 1 |").replace(
    "— rutas del formulario\n", "— rutas del formulario\n- `%s` (new) — sus pruebas\n"
    % TESTS).replace(
    "- [ ] test_form_visible — validates AC-01",
    "- [ ] test_form_visible — validates AC-01\n- [ ] test_columnas — validates AC-03\n"
    "- [ ] test_export_grande — validates AC-04"))


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def run(repo, *argv, stdin=None):
    return subprocess.run([sys.executable, *argv], capture_output=True, text=True,
                          cwd=str(repo), input=stdin)


def transition(repo, *args):
    return run(repo, TRANSITION, "--graph", GRAPH, *args)


def ok(r):
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    return r


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return home


def make_repo(tmp_path):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "first"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    (repo / ".gitignore").write_text(".daw-sessions/\n.daw-work/\n.daw-journal.jsonl\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "fetch", "-q", "origin")
    seed(repo, TICKET)
    return repo


def write(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def folder(repo):
    return repo / "daw" / "tickets" / TICKET


def journal(repo):
    with open(folder(repo) / "journal.jsonl", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def commit_docs(repo, message):
    """The agent's own commit of its documents (DAW commits only its folder)."""
    paths = [p for p in ("docs", "openspec") if (repo / p).exists()]
    git(repo, "add", "--", *paths)
    git(repo, "commit", "-q", "-m", message, "--", *paths)


def to_plan(repo):
    """A FEATURE walked from IDLE to PLAN with its define gate earned."""
    ok(transition(repo, "--to", "CLASSIFY", "--action", "classify: the catalog", "--write"))
    write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
    ok(transition(repo, "--to", "DEFINE", "--type", "FEAT", "--ticket", TICKET,
                  "--title", "the catalog", "--branch-name", "product-catalog",
                  "--action", "classified: a feature", "--write"))
    _OS.write_change(repo)
    ok(run(repo, os.path.join(SCRIPTS, "validate_prd.py"), CHANGE, "--tier", "FEAT"))
    commit_docs(repo, "docs: the OpenSpec change")
    ok(transition(repo, "--claim", "define", "--write"))
    ok(transition(repo, "--to", "PLAN", "--action", "prd approved", "--write"))


def name_tests(repo, tests=SCENARIO_TESTS):
    """PLAN's one edit of the change: the TEST line of each scenario (#210)."""
    path = repo / CHANGE / _OS.CAPABILITY
    out, ac = [], None
    for ln in path.read_text(encoding="utf-8").split("\n"):
        head = ln.partition("#### Scenario: ")[2]
        ac = head.split()[0] if head else ac
        out.append(ln)
        if ln.startswith("- **THEN**") and ac in tests:
            out.append("- **TEST** %s::%s" % (TESTS, tests[ac]))
    path.write_text("\n".join(out), encoding="utf-8")


def earn_spec(repo):
    """The spec validated and its gate claimed: the claim's commit carries the receipt."""
    name_tests(repo)
    write(repo, SPEC, SPEC_TEXT)
    r = ok(run(repo, os.path.join(SCRIPTS, "validate_spec.py"), SPEC, "--tier", "FEAT"))
    assert "Receipt: daw/tickets/%s/receipts/spec-validated-" % TICKET in r.stdout, r.stdout[-500:]
    commit_docs(repo, "docs: the spec")
    ok(transition(repo, "--claim", "spec", "--write"))


def receipt_names(repo):
    d = folder(repo) / "receipts"
    return sorted(os.listdir(d)) if d.is_dir() else []


# ── C1: the receipt and its record live in the ticket's folder ───────────────

def test_c1_the_spec_receipt_is_in_the_folder_and_its_record_in_the_journal(tmp_path, env):
    repo = make_repo(tmp_path)
    to_plan(repo)
    earn_spec(repo)

    specs = [n for n in receipt_names(repo) if n.startswith("spec-validated-")]
    assert len(specs) == 1, receipt_names(repo)
    with open(folder(repo) / "receipts" / specs[0], encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert lines[0] == "spec-FEAT-001.md"
    assert "tier: FEAT" in lines
    assert any(ln.startswith("at: ") for ln in lines), lines

    records = [e for e in journal(repo)
               if e.get("record") == "receipt" and e.get("name") == specs[0]]
    assert records and records[-1].get("at"), journal(repo)

    sessions = repo / ".daw-sessions"
    stray = [n for n in (os.listdir(sessions) if sessions.is_dir() else [])
             if "-validated-" in n or n.startswith("config-")]
    assert stray == [], stray
    # The claim's commit carries the receipt and the journal with it.
    committed = git(repo, "ls-tree", "-r", "--name-only", "HEAD", "--", "daw/tickets/FEAT-001/")
    assert "daw/tickets/FEAT-001/receipts/" + specs[0] in committed.splitlines(), committed
    assert "daw/tickets/FEAT-001/journal.jsonl" in committed.splitlines(), committed


# ── C2: a fresh clone of the branch opens the gate on what was committed ─────

def clone(repo, tmp_path, name="second", branch=BRANCH):
    """The ticket's branch, pushed and cloned on "another machine": nothing of
    the first checkout's `.daw-sessions/`, `.daw-work/` or root journal."""
    git(repo, "push", "-q", "origin", branch)
    other = tmp_path / name
    git(tmp_path, "clone", "-q", "--branch", branch, str(tmp_path / "origin.git"), str(other))
    assert not (other / ".daw-sessions").exists() and not (other / ".daw-journal.jsonl").exists()
    return other


def spec_gate(repo):
    """The spec gate, asked as the model asks it: a claim, previewed."""
    return transition(repo, "--claim", "spec")


def test_c2_a_fresh_clone_opens_the_spec_gate_on_the_committed_receipt(tmp_path, env):
    repo = make_repo(tmp_path)
    to_plan(repo)
    earn_spec(repo)
    assert spec_gate(repo).returncode == 0

    other = clone(repo, tmp_path)
    r = spec_gate(other)
    assert r.returncode == 0, r.stderr
    assert "PREVIEW" in r.stderr
    # The same receipt and the same journal the first machine wrote.
    assert receipt_names(other) == receipt_names(repo)
    assert journal(other) == journal(repo)


# ── C3: an artifact edited after its receipt is refused in the clone ─────────

def test_c3_the_spec_edited_after_its_receipt_is_refused_in_the_clone(tmp_path, env):
    repo = make_repo(tmp_path)
    to_plan(repo)
    earn_spec(repo)
    other = clone(repo, tmp_path)
    assert spec_gate(other).returncode == 0

    with open(other / SPEC, "a", encoding="utf-8") as fh:
        fh.write("\nOne more sentence nobody validated.\n")
    r = spec_gate(other)
    assert r.returncode == 2, r.stderr
    assert "no validation receipt" in r.stderr or "there is none for its current content" in r.stderr, \
        r.stderr
    # The receipt is still there: it names the bytes that were validated.
    assert any(n.startswith("spec-validated-") for n in receipt_names(other))


# ── C4: a receipt whose journal record was removed is unwitnessed ────────────

def _drop_receipt_records(repo, prefix):
    path = folder(repo) / "journal.jsonl"
    kept = [line for line in path.read_text(encoding="utf-8").splitlines(keepends=True)
            if not (line.strip() and json.loads(line).get("record") == "receipt"
                    and str(json.loads(line).get("name", "")).startswith(prefix))]
    path.write_text("".join(kept), encoding="utf-8")


@pytest.mark.parametrize("where", ["first", "clone"])
def test_c4_a_receipt_whose_record_was_removed_is_refused_as_unwitnessed(tmp_path, env, where):
    repo = make_repo(tmp_path)
    to_plan(repo)
    earn_spec(repo)
    target = clone(repo, tmp_path) if where == "clone" else repo
    assert spec_gate(target).returncode == 0

    _drop_receipt_records(target, "spec-validated-")
    r = spec_gate(target)
    assert r.returncode == 2, r.stderr
    assert "no validator is recorded as having written it" in r.stderr, r.stderr
    assert "daw/tickets/FEAT-001/receipts/spec-validated-" in r.stderr, r.stderr


def test_c4_a_ticket_journal_removed_whole_witnesses_nothing(tmp_path, env):
    repo = make_repo(tmp_path)
    to_plan(repo)
    earn_spec(repo)
    other = clone(repo, tmp_path)
    os.unlink(folder(other) / "journal.jsonl")
    r = spec_gate(other)
    assert r.returncode == 2, r.stderr
    assert "no validator is recorded as having written it" in r.stderr, r.stderr


# ── C5: history.md edited by hand is refused by the next hook ────────────────

def hook(repo, mode, rel="docs/daw/prd/notes.md"):
    event = {"tool_name": "Write", "tool_input": {"file_path": rel, "content": "notes\n"}}
    return subprocess.run([sys.executable, GATE, "--mode", mode, "--graph", GRAPH,
                           "--repo", str(repo)], input=json.dumps(event),
                          capture_output=True, text=True, cwd=str(repo))


def to_define(repo):
    ok(transition(repo, "--to", "CLASSIFY", "--action", "classify: the catalog", "--write"))
    write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
    ok(transition(repo, "--to", "DEFINE", "--type", "FEAT", "--ticket", TICKET,
                  "--title", "the catalog", "--branch-name", "product-catalog",
                  "--action", "classified: a feature", "--write"))


def test_c5_history_is_the_journal_one_line_per_transition(tmp_path, env):
    repo = make_repo(tmp_path)
    to_define(repo)
    lines = [ln for ln in (folder(repo) / "history.md").read_text().splitlines()
             if ln.startswith("- ")]
    assert len(lines) == 2, lines
    assert " · IDLE → CLASSIFY · t <t@t> · attended" in lines[0], lines
    assert " · CLASSIFY → DEFINE · t <t@t> · attended" in lines[1], lines
    assert hook(repo, "pre").returncode == 0
    assert hook(repo, "post").returncode == 0


@pytest.mark.parametrize("mode", ["pre", "post"])
def test_c5_a_hand_edited_history_is_refused_naming_the_first_line_that_differs(
        tmp_path, env, mode):
    repo = make_repo(tmp_path)
    to_define(repo)
    path = folder(repo) / "history.md"
    text = path.read_text()
    lines = text.splitlines()
    n = next(i for i, ln in enumerate(lines) if "CLASSIFY → DEFINE" in ln)
    lines[n] = lines[n].replace("CLASSIFY → DEFINE", "CLASSIFY → CODE")
    path.write_text("\n".join(lines) + "\n")

    r = hook(repo, mode)
    assert r.returncode == 2, r.stdout + r.stderr
    out = r.stdout + r.stderr
    assert "history.md" in out and "line %d" % (n + 1) in out, out
    assert "CLASSIFY → CODE" in out and "CLASSIFY → DEFINE" in out, out


def test_c5_a_missing_history_is_a_difference_too(tmp_path, env):
    repo = make_repo(tmp_path)
    to_define(repo)
    os.unlink(folder(repo) / "history.md")
    r = hook(repo, "pre")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "history.md" in r.stdout + r.stderr and "missing" in r.stdout + r.stderr


@pytest.mark.parametrize("mode", ["pre", "post"])
def test_c5_a_ticket_opened_before_103_is_not_refused_for_a_history_never_written(
        tmp_path, env, mode):
    """A folder with `state.json` and its transitions only in the root journal
    (no `journal.jsonl`, no `history.md`, neither ever committed) is a ticket
    opened before #103: the hooks let it work, and its next transition writes
    both files."""
    repo = make_repo(tmp_path)
    to_define(repo)
    root_journal = (repo / ".daw-journal.jsonl").read_text()
    assert "CLASSIFY" in root_journal and TICKET in root_journal
    # Before #103 every record was in the root journal and the config in
    # `.daw-sessions/`: the transitions are mirrored there already, the rest
    # (the config's witness) is moved, and the config with it.
    with open(repo / ".daw-journal.jsonl", "a", encoding="utf-8") as fh:
        for line in journal(repo):
            if "from" not in line:
                fh.write(json.dumps(line, sort_keys=True) + "\n")
    (repo / ".daw-sessions").mkdir(exist_ok=True)
    (repo / ".daw-sessions" / ("config-%s.json" % TICKET)).write_bytes(
        (folder(repo) / "config.json").read_bytes())
    git(repo, "rm", "-q", "--", "daw/tickets/%s/journal.jsonl" % TICKET,
        "daw/tickets/%s/history.md" % TICKET, "daw/tickets/%s/config.json" % TICKET)
    git(repo, "commit", "-q", "-m", "the folder as it was before #103")
    assert (folder(repo) / "state.json").exists()

    r = hook(repo, mode)
    assert r.returncode == 0, r.stdout + r.stderr

    _OS.write_change(repo)
    ok(run(repo, os.path.join(SCRIPTS, "validate_prd.py"), CHANGE, "--tier", "FEAT"))
    commit_docs(repo, "docs: the OpenSpec change")
    ok(transition(repo, "--claim", "define", "--write"))
    ok(transition(repo, "--to", "PLAN", "--action", "prd approved", "--write"))
    assert (folder(repo) / "journal.jsonl").exists()
    assert not (folder(repo) / "config.json").exists()
    assert "DEFINE → PLAN" in (folder(repo) / "history.md").read_text()
    r = hook(repo, mode)
    assert r.returncode == 0, r.stdout + r.stderr


def test_c5_a_stale_sessions_config_does_not_take_a_new_tickets_record(tmp_path, env):
    """A `.daw-sessions/config-<ID>.json` left by an abandoned run of the same
    ticket id is not a ticket opened before #103: the new ticket, whose folder
    holds no `state.json` when it leaves CLASSIFY, records its config in its
    folder, and its later edges read it there."""
    repo = make_repo(tmp_path)
    (repo / ".daw-sessions").mkdir(exist_ok=True)
    stale = repo / ".daw-sessions" / ("config-%s.json" % TICKET)
    stale.write_text('{"digest": "stale"}\n')
    to_define(repo)
    assert (folder(repo) / "config.json").exists()
    assert stale.read_text() == '{"digest": "stale"}\n'
    r = hook(repo, "pre")
    assert r.returncode == 0, r.stdout + r.stderr
    _OS.write_change(repo)
    ok(run(repo, os.path.join(SCRIPTS, "validate_prd.py"), CHANGE, "--tier", "FEAT"))
    commit_docs(repo, "docs: the OpenSpec change")
    ok(transition(repo, "--claim", "define", "--write"))
    ok(transition(repo, "--to", "PLAN", "--action", "prd approved", "--write"))


def test_c5_a_rewritten_journal_prefix_is_refused_by_the_hook(tmp_path, env):
    repo = make_repo(tmp_path)
    to_define(repo)
    path = folder(repo) / "journal.jsonl"
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(ln for ln in lines if '"record": "gates"' not in ln))
    r = hook(repo, "pre")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "append-only" in r.stdout + r.stderr


# ── C6: the agent cannot write the receipts, the journal or the history ──────

DAW_ONLY_REASON = "only DAW's validators and transition.py write it"


@pytest.mark.parametrize("rel", [
    "daw/tickets/FEAT-001/receipts/spec-validated-0123456789ab",
    "daw/tickets/FEAT-001/journal.jsonl",
    "daw/tickets/FEAT-001/history.md",
])
def test_c6_a_write_to_the_folders_proof_is_refused_with_its_reason(tmp_path, env, rel):
    repo = make_repo(tmp_path)
    to_define(repo)
    r = hook(repo, "pre", rel=rel)
    assert r.returncode == 2, r.stdout + r.stderr
    assert DAW_ONLY_REASON in r.stdout + r.stderr, r.stdout + r.stderr
    assert not (repo / rel).exists() or rel.endswith(("journal.jsonl", "history.md"))


@pytest.mark.parametrize("command", [
    "printf 'spec-FEAT-001.md\\n' > daw/tickets/FEAT-001/receipts/spec-validated-0123456789ab",
    "echo '{\"record\": \"receipt\"}' >> daw/tickets/FEAT-001/journal.jsonl",
    "sed -i 's/DEFINE/CODE/' daw/tickets/FEAT-001/history.md",
])
def test_c6_the_shell_guard_gives_the_same_reason(tmp_path, env, command):
    repo = make_repo(tmp_path)
    to_define(repo)
    event = {"tool_name": "Bash", "tool_input": {"command": command}}
    r = subprocess.run([sys.executable, GATE, "--mode", "pre", "--graph", GRAPH,
                        "--repo", str(repo)], input=json.dumps(event),
                       capture_output=True, text=True, cwd=str(repo))
    assert r.returncode == 2, r.stdout + r.stderr
    assert DAW_ONLY_REASON in r.stdout + r.stderr, r.stdout + r.stderr


def test_c6_the_state_keeps_its_own_reason(tmp_path, env):
    repo = make_repo(tmp_path)
    to_define(repo)
    r = hook(repo, "pre", rel="daw/tickets/FEAT-001/state.json")
    assert r.returncode == 2
    assert DAW_ONLY_REASON not in r.stdout + r.stderr


# ── C7: dates, in a fresh clone ──────────────────────────────────────────────

SAST = "docs/daw/security/sast-FEAT-001.md"
SAST_TEXT = _fixture('cat > "$VTM/sast-FEAT-001.md" <<SASTEOF', "SASTEOF")

ASK_GATE = """
import importlib.util, json, sys
sys.path.insert(0, sys.argv[1])
import daw_state
spec = importlib.util.spec_from_file_location("vt", sys.argv[1] + "/validate-transition.py")
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
kind, path, ticket = daw_state.resolve(".")
state = json.load(open(path, encoding="utf-8"))
print(vt.gate_evidence_missing(daw_state.root_of(path), state, [sys.argv[2]]) or "OPEN")
"""


def gate(repo, name):
    """A gate asked directly, as the hooks ask it, of the checkout at `repo`."""
    r = run(repo, "-c", ASK_GATE, SCRIPTS, name)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def _backdate(repo, prefix, when):
    """The receipt's moment, set back to `when`: the receipt file's `at:` line
    and its journal record's `at`, as if it had been earned then."""
    for name in receipt_names(repo):
        if name.startswith(prefix):
            path = folder(repo) / "receipts" / name
            path.write_text("".join(ln if not ln.startswith("at: ") else "at: %s\n" % when
                                    for ln in path.read_text().splitlines(keepends=True)))
    path = folder(repo) / "journal.jsonl"
    out = []
    for line in path.read_text().splitlines():
        rec = json.loads(line)
        if rec.get("record") == "receipt" and str(rec.get("name", "")).startswith(prefix):
            rec["at"] = when
        out.append(json.dumps(rec, sort_keys=True))
    path.write_text("\n".join(out) + "\n")


def test_c7_yesterdays_sast_receipt_is_refused_and_last_weeks_spec_opens(tmp_path, env):
    today = datetime.date.today()
    yesterday = (today - datetime.timedelta(days=1)).isoformat()
    last_week = (today - datetime.timedelta(days=7)).isoformat() + "T10:00:00Z"
    repo = make_repo(tmp_path)
    to_plan(repo)
    # Reviewed yesterday, due yesterday: valid on the day it was validated,
    # expired today.
    write(repo, SAST, SAST_TEXT.replace("$SAST_D", yesterday).replace("$SAST_RB", yesterday))
    ok(run(repo, os.path.join(SCRIPTS, "validate_sast.py"), SAST, "--tier", "FEAT",
           "--today", yesterday))
    name_tests(repo)
    write(repo, SPEC, SPEC_TEXT)
    ok(run(repo, os.path.join(SCRIPTS, "validate_spec.py"), SPEC, "--tier", "FEAT"))
    commit_docs(repo, "docs: the spec and the SAST report")
    _backdate(repo, "spec-validated-", last_week)
    ok(transition(repo, "--claim", "spec", "--write"))
    assert any(n.startswith("sast-validated-") for n in receipt_names(repo))

    # The local gate refuses it today; the clone refuses it the same way.
    local = gate(repo, "sast")
    assert "earned against the date %s" % yesterday in local, local
    other = clone(repo, tmp_path)
    assert gate(other, "sast") == local
    # Run again today, the validator itself refuses the expired suppression.
    r = run(other, os.path.join(SCRIPTS, "validate_sast.py"), SAST, "--tier", "FEAT")
    assert r.returncode != 0 and "F-SAST-19" in r.stdout + r.stderr

    # The spec receipt carries no date the gate reads: a week old, it opens.
    with open(folder(other) / "receipts" / next(
            n for n in receipt_names(other) if n.startswith("spec-validated-"))) as fh:
        assert "at: %s\n" % last_week in fh.read()
    assert gate(other, "spec") == "OPEN"
    assert spec_gate(other).returncode == 0


# ── C9: the other checks that moved, each with a fault the suite catches ─────

@pytest.mark.parametrize("where", ["first", "clone"])
def test_c9_a_spent_record_in_the_folders_journal_applies(tmp_path, env, where):
    """The corrective loop's `spent` record, in the ticket's journal, refuses a
    receipt written before it, on the first machine and in a clone."""
    repo = make_repo(tmp_path)
    to_plan(repo)
    earn_spec(repo)
    with open(folder(repo) / "journal.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"record": "spent", "gates": ["spec"], "ticket": TICKET,
                             "phase": "PLAN", "at": "2026-01-01T00:00:00Z"},
                            sort_keys=True) + "\n")
    git(repo, "add", "--", "daw/tickets/")
    git(repo, "commit", "-q", "-m", "the loop", "--", "daw/tickets/")
    target = clone(repo, tmp_path) if where == "clone" else repo
    r = spec_gate(target)
    assert r.returncode == 2, r.stderr
    assert "cleared by a corrective loop" in r.stderr, r.stderr


def test_c9_a_folder_deleted_whole_is_refused_on_this_machine(tmp_path, env):
    """The root journal's mirror lines still name the ticket, so deleting its
    folder (state, journal and all) is an erased history, not an IDLE."""
    import shutil
    repo = make_repo(tmp_path)
    to_define(repo)
    shutil.rmtree(folder(repo))
    r = hook(repo, "pre")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "is gone" in r.stdout + r.stderr, r.stdout + r.stderr


def test_c9_a_clone_reads_the_evidence_the_edge_accepted(tmp_path, env):
    """The context check DAW copied into `evidence/` when the ticket left
    CLASSIFY is what a clone, with no `.daw-work/`, reads."""
    repo = make_repo(tmp_path)
    to_define(repo)
    copy = folder(repo) / "evidence" / ("context-check-%s.md" % TICKET)
    assert copy.read_text() == "Nothing to report.\n"
    assert any(e.get("record") == "evidence" and e.get("name") == copy.name
               for e in journal(repo))
    other = clone(repo, tmp_path)
    probe = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("vt", sys.argv[1] + "/validate-transition.py")
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
state = json.load(open(sys.argv[2], encoding="utf-8"))
edge = next(e for e in state["history"] if e["from"] == "CLASSIFY")
old = {"phase": "CLASSIFY", "history": state["history"][:state["history"].index(edge)]}
print(vt.context_check_missing(".", old, state) or "OPEN")
"""
    r = run(other, "-c", probe, SCRIPTS, str(folder(other) / "state.json"))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "OPEN", r.stdout


def to_code(repo, impact=None):
    """A QUICK-FIX opened before #261, walked from IDLE into CODE; `impact`, when
    given, is the impact verdict the agent left in `.daw-work/` before leaving CLASSIFY."""
    ok(transition(repo, "--to", "CLASSIFY", "--action", "classify: a typo", "--write"))
    write(repo, ".daw-work/context-check-%s.md" % TICKET, "Nothing to report.\n")
    if impact is not None:
        write(repo, ".daw-work/impact-%s.md" % TICKET, impact)
    legacy_tiers.leave_classify(repo.parent, repo, "QUICK-FIX", TICKET, "--title", "a typo",
                                "--branch-name", "log-typo", "--action", "classified")
    rel = "docs/daw/prd/fix-%s.md" % TICKET
    write(repo, rel, "# Fix\n\nThe typo.\n")
    sys.path.insert(0, SCRIPTS)
    import daw_receipt
    daw_receipt.write(str(repo / rel), "prd", (repo / rel).read_text(), tier="QUICK-FIX",
                      root=str(repo))
    commit_docs(repo, "docs: the fix")
    ok(transition(repo, "--claim", "define", "--write"))
    ok(transition(repo, "--to", "CODE", "--action", "brief approved", "--write"))


def evidence_records(repo, name):
    return [e for e in journal(repo) if e.get("record") == "evidence" and e.get("name") == name]


VT_PROBE = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("vt", sys.argv[1] + "/validate-transition.py")
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
print(vt.block_review_missing(".", None, "1/2") or "OPEN")
"""


def test_c9_a_block_review_is_copied_by_the_block_update_and_read_in_a_clone(tmp_path, env):
    """`--block 1/2` (an in-phase update, no history entry) spends block 1's
    reviews: DAW copies `review-block-1.md`, named by the block number alone,
    into `evidence/` in the commit of that update, and a clone reads it."""
    repo = make_repo(tmp_path)
    to_code(repo)
    body = "verifier: PASS, spec met\narch: PASS, conventions kept\n"
    write(repo, ".daw-work/review-block-1.md", body)
    ok(transition(repo, "--block", "1/2", "--write"))
    copy = folder(repo) / "evidence" / "review-block-1.md"
    assert copy.read_text() == body
    assert not (folder(repo) / "evidence" / "review-block-1").exists()
    assert len(evidence_records(repo, "review-block-1.md")) == 1
    committed = git(repo, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert "daw/tickets/%s/evidence/review-block-1.md" % TICKET in committed, committed
    assert hook(repo, "pre").returncode == 0

    other = clone(repo, tmp_path, branch="fix/%s-log-typo" % TICKET)
    assert not (other / ".daw-work").exists()
    r = run(other, "-c", VT_PROBE, SCRIPTS)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "OPEN", r.stdout


def test_c9_the_impact_verdict_is_copied_only_on_the_edge_that_reads_it(tmp_path, env):
    """The impact verdict is read on CLASSIFY -> DEFINE alone: copied there,
    and a draft left in `.daw-work/` is not copied again by later steps."""
    repo = make_repo(tmp_path)
    to_code(repo, impact="Sin impacto: one repo.\n")
    name = "impact-%s.md" % TICKET
    write(repo, ".daw-work/" + name, "edited after the edge\n")
    write(repo, ".daw-work/review-block-1.md", "verifier: PASS\narch: PASS\n")
    ok(transition(repo, "--block", "1/2", "--write"))
    assert (folder(repo) / "evidence" / name).read_text() == "Sin impacto: one repo.\n"
    assert len(evidence_records(repo, name)) == 1


def test_c9_a_go_back_proposal_is_not_copied(tmp_path, env):
    """The go-back gate reads this session's proposal and seal, never a copy,
    so DAW keeps none: nothing a gate does not read sits in `evidence/`."""
    repo = make_repo(tmp_path)
    to_code(repo)
    write(repo, ".daw-work/goback-proposal.txt", "correction: CODE -> DEFINE, the brief named "
          "the wrong file\n")
    write(repo, ".daw-sessions/goback-seen", "0" * 64 + "\n")
    ok(transition(repo, "--to", "DEFINE", "--action", "back: the brief named the wrong file",
                  "--write"))
    names = os.listdir(folder(repo) / "evidence")
    assert not [n for n in names if n.startswith("goback")], names
    assert not [e for e in journal(repo) if e.get("record") == "evidence"
                and str(e.get("name", "")).startswith("goback")]


def test_c9_every_test_here_is_local_with_a_second_clone_and_no_forge():
    import re
    with open(os.path.abspath(__file__), encoding="utf-8") as fh:
        src = fh.read()
    assert '"clone", "-q", "--branch"' in src
    assert str(tmp_dir_marker()) in src
    # No forge CLI, no model CLI, no key: everything runs on git and python.
    assert not re.search(r"""\[\s*["'](gh|az|opencode|claude)["']""", src)
    assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "AZURE" + "_DEVOPS")), src)


def tmp_dir_marker():
    """Every repository here is made under pytest's `tmp_path`."""
    return "make_repo(tmp_path)"


def test_c5_a_crlf_checkout_of_the_history_and_journal_is_not_a_difference(tmp_path, env):
    """`core.autocrlf` writes CRLF over the committed LF: git's rendering of
    the same lines, never a hand edit."""
    repo = make_repo(tmp_path)
    to_define(repo)
    for name in ("history.md", "journal.jsonl"):
        path = folder(repo) / name
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert hook(repo, "pre").returncode == 0
    assert hook(repo, "post").returncode == 0
