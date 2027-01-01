"""#160: `/daw-explore` takes the place of the DISCOVERY tier.

Every test runs on local bare repositories (the registry's remote is a bare
`origin`), with no network and no model. The skill's rules are enforced by
`daw explore` (`daw/scripts/daw_explore.py`): it keeps its proposal in
`.daw-work/explore/`, which is gitignored, and creates a ticket only through
`daw_tickets.new`, with its notes in the record's own commit.
"""
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
sys.path.insert(0, SCRIPTS)

BRANCH = "refs/heads/daw/tickets"


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = Tess T\n\temail = tess@example.test\n[commit]\n"
                   "\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return home


def make_origin(tmp_path, name="project"):
    origin = tmp_path / (name + ".git")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    return origin


def clone(tmp_path, origin, name):
    """A committed clone of `origin` that ignores DAW's runtime, as `daw init` writes it."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    (repo / ".gitignore").write_text(".daw-state.json\n.daw-sessions/\n.daw-work/\n"
                                     ".daw-journal.jsonl\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    if not git(origin, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False):
        git(repo, "push", "-q", "origin", "main")
    else:
        git(repo, "fetch", "-q", "origin")
    return repo


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True,
                          cwd=str(repo))


def entry(title, tier="FEAT", **kw):
    e = {"title": title, "tier": tier, "for": "people who %s" % title,
         "decided": ["it is small"], "open": ["how big the first cut is"],
         "waits-for": ["nothing"]}
    e.update(kw)
    return e


def propose(tmp_path, repo, entries):
    path = tmp_path / "proposal.json"
    path.write_text(json.dumps({"tickets": entries}))
    return daw(repo, "explore", "propose", "--file", str(path))


def snapshot(repo):
    """What a run must leave as it found: branches, HEAD, status, DAW's state."""
    return {
        "head": git(repo, "rev-parse", "HEAD"),
        "branches": git(repo, "for-each-ref", "--format=%(refname)", "refs/heads"),
        "status": git(repo, "status", "--porcelain", "--untracked-files=all"),
        "tickets_dir": os.path.isdir(os.path.join(str(repo), "daw", "tickets")),
        "state": [p for p in (".daw-state.json", ".daw-sessions/classify.json")
                  if os.path.exists(os.path.join(str(repo), p))],
    }


def records(origin):
    out = git(origin, "ls-tree", "-r", "--name-only", BRANCH, check=False)
    return sorted(p for p in out.splitlines() if p.endswith(".md") and "README" not in p
                  and not p.startswith("daw/tickets/notes/"))


# ── C1: nothing approved leaves nothing behind ───────────────────────────────

@pytest.mark.parametrize("ending", [("explore", "end"), ("explore", "approve")])
def test_c1_nothing_approved_leaves_no_ticket_branch_state_or_change(tmp_path, env, ending):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    before = snapshot(repo)

    r = propose(tmp_path, repo, [entry("export the report"), entry("a faster search", "BUG")])
    assert r.returncode == 0, r.stderr
    assert "1." in r.stdout and "export the report" in r.stdout
    assert "2." in r.stdout and "a faster search" in r.stdout
    assert os.path.isfile(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))

    r = daw(repo, *ending)
    assert r.returncode == 0, r.stderr
    assert not os.path.exists(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))

    assert snapshot(repo) == before
    assert git(origin, "for-each-ref", "--format=%(refname)") == "refs/heads/main"
    assert records(origin) == []


def test_c1_a_broken_proposal_is_refused_and_creates_nothing(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    before = snapshot(repo)
    bad = entry("x")
    del bad["waits-for"]
    r = propose(tmp_path, repo, [bad])
    assert r.returncode == 2 and "waits-for" in r.stderr
    r = propose(tmp_path, repo, [entry("x", "DISCOVERY")])
    assert r.returncode == 2 and "FEAT, BUG, DOC or TASK" in r.stderr
    # A tier of before the types, as a proposal kept before #261 may hold: its type is named.
    for tier, type_ in (("FEATURE", "FEAT"), ("FIX", "BUG"), ("QUICK-FIX", "BUG")):
        r = propose(tmp_path, repo, [entry("x", tier)])
        assert r.returncode == 2 and "ticket 1: %s no longer" % tier in r.stderr, r.stderr
        assert "`--type %s`" % type_ in r.stderr, r.stderr
    for tier in ("EPIC", ["FEAT"]):
        r = propose(tmp_path, repo, [entry("x", tier)])
        assert r.returncode == 2 and "is not FEAT, BUG, DOC or TASK" in r.stderr, r.stderr
    r = propose(tmp_path, repo, [entry("-rf a flag")])
    assert r.returncode == 2 and "title" in r.stderr
    assert not os.path.exists(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))
    assert snapshot(repo) == before
    assert records(origin) == []


# ── C2: only what is approved is created, with its notes ─────────────────────

def notes_path(ticket):
    return "daw/tickets/notes/%s.md" % ticket


def test_c2_only_the_approved_ticket_is_created_with_its_notes(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    before = snapshot(repo)
    r = propose(tmp_path, repo, [entry("export the report"),
                                 entry("a faster search", "BUG",
                                       decided=["the index stays"], open=["which field first"],
                                       **{"waits-for": ["the new index"]})])
    assert r.returncode == 0, r.stderr

    r = daw(repo, "explore", "approve", "2")
    assert r.returncode == 0, r.stderr
    assert "FIX-001" in r.stdout

    assert records(origin) == ["daw/tickets/FIX-001.md"]
    tip_files = git(origin, "show", "--name-only", "--format=", BRANCH).splitlines()
    assert sorted(tip_files) == ["daw/tickets/FIX-001.md", notes_path("FIX-001")], \
        "the notes were not written in the record's own commit"
    notes = git(origin, "show", "%s:%s" % (BRANCH, notes_path("FIX-001")))
    for said in ("a faster search", "the index stays", "which field first", "the new index"):
        assert said in notes
    assert "export the report" not in notes
    assert not os.path.exists(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))
    assert snapshot(repo) == before


def test_c2_a_number_out_of_the_list_creates_nothing(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    assert propose(tmp_path, repo, [entry("one"), entry("two")]).returncode == 0
    for bad in (["3"], ["0"], ["1", "1"], ["1", "3"]):
        r = daw(repo, "explore", "approve", *bad)
        assert r.returncode == 2, (bad, r.stdout)
    assert records(origin) == []
    assert os.path.isfile(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))


def test_c2_a_rerun_after_the_issue_was_opened_opens_no_second_issue(tmp_path, env, monkeypatch):
    """`daw new` opened the forge's issue and then failed to push the record:
    the rerun of `approve` passes that issue on, and never opens another."""
    import daw_explore
    import daw_tickets
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    assert propose(tmp_path, repo, [entry("dark mode")]).returncode == 0
    asked = []

    def new(root, tier, title, issue=None, err=None, notes=None):
        asked.append(issue)
        if len(asked) == 1:
            raise daw_tickets._opened_but({"number": 7, "url": "https://forge.test/7"},
                                          "the push was refused", tier, title)
        return {"id": "FEAT-7", "path": "daw/tickets/FEAT-7.md", "issue": "https://forge.test/7"}

    monkeypatch.setattr(daw_tickets, "new", new)
    with pytest.raises(daw_explore.Refused, match="#7"):
        daw_explore.approve(str(repo), [1])
    assert daw_explore.load(str(repo))[0]["issue"] == "7"
    daw_explore.approve(str(repo), [1])
    assert asked == [None, "7"]
    assert daw_explore.load(str(repo)) is None


def test_c2_an_unexpected_error_mid_approve_keeps_what_was_created_marked(
        tmp_path, env, monkeypatch):
    """The first ticket was created, the second met an error nobody expected
    (a KeyboardInterrupt, a bug): the first stays marked, so the rerun never
    creates it twice."""
    import daw_explore
    import daw_tickets
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    assert propose(tmp_path, repo, [entry("dark mode"), entry("light mode")]).returncode == 0
    asked = []

    def new(root, tier, title, issue=None, err=None, notes=None):
        asked.append(title)
        if len(asked) == 2:
            raise RuntimeError("an error nobody planned for")
        return {"id": "FEAT-%d" % len(asked), "path": "daw/tickets/FEAT-1.md", "issue": None}

    monkeypatch.setattr(daw_tickets, "new", new)
    with pytest.raises(RuntimeError):
        daw_explore.approve(str(repo), [1, 2])
    kept = daw_explore.load(str(repo))
    assert kept[0].get("created") == "FEAT-1" and not kept[1].get("created")
    with pytest.raises(daw_explore.Refused, match="already created"):
        daw_explore.approve(str(repo), [1])


def test_c2_a_new_proposal_names_no_issue_already_opened(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    r = propose(tmp_path, repo, [entry("dark mode", issue="7")])
    assert r.returncode != 0 and "issue" in (r.stdout + r.stderr)
    assert not os.path.exists(os.path.join(str(repo), ".daw-work", "explore", "proposal.json"))


def test_c2_notes_never_count_as_records_or_ids(tmp_path, env):
    import daw_tickets
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    assert propose(tmp_path, repo, [entry("one"), entry("two")]).returncode == 0
    r = daw(repo, "explore", "approve", "1", "2")
    assert r.returncode == 0, r.stderr
    assert records(origin) == ["daw/tickets/FEAT-001.md", "daw/tickets/FEAT-002.md"]
    tip = git(origin, "rev-parse", BRANCH)
    assert daw_tickets.names_at(str(origin), tip) == ["FEAT-001.md", "FEAT-002.md"]
    assert sorted(daw_tickets.load_all(str(origin), tip)) == ["FEAT-001", "FEAT-002"]
    r = daw(repo, "new", "--type", "FEAT", "--title", "three")
    assert r.returncode == 0 and "FEAT-003" in r.stdout
    # The ticket made without notes has none, and the others kept theirs.
    names = git(origin, "ls-tree", "-r", "--name-only", BRANCH).splitlines()
    assert notes_path("FEAT-001") in names and notes_path("FEAT-002") in names
    assert notes_path("FEAT-003") not in names


# ── C3: another clone starts DEFINE from the notes; the gate is untouched ────

def _vt():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "vt_explore", os.path.join(SCRIPTS, "validate-transition.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_c3_another_clone_has_the_notes_and_the_define_gate_still_asks(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    assert propose(tmp_path, repo, [entry("export the report",
                                          open=["which format the accountant reads"])]
                   ).returncode == 0
    r = daw(repo, "explore", "approve", "1")
    assert r.returncode == 0, r.stderr

    other = clone(tmp_path, origin, "elsewhere")     # never saw the proposal
    assert not os.path.exists(os.path.join(str(other), ".daw-work"))
    r = daw(other, "notes", "FEAT-001")
    assert r.returncode == 0, r.stderr
    assert "export the report" in r.stdout
    assert "which format the accountant reads" in r.stdout
    assert "never an approved PRD" in r.stdout
    assert git(other, "status", "--porcelain") == "", "the notes landed in the checkout"

    # The notes are never the change, its validation or the approval: the
    # gate asks for the OpenSpec change, then for its validation.
    vt = _vt()
    root = os.path.realpath(str(other))
    state = {"ticket": "FEAT-001", "tier": "FEAT", "what": "openspec", "phase": "DEFINE"}
    why = vt._prd_receipt_missing(root, state)
    assert why and "openspec/changes/feat-001-" in why, why
    change = os.path.join(root, "openspec", "changes", "feat-001-report-export")
    os.makedirs(os.path.join(change, "specs", "report"))
    with open(os.path.join(change, "proposal.md"), "w") as fh:
        fh.write(r.stdout)                            # the notes, pasted in as the change
    with open(os.path.join(change, "specs", "report", "spec.md"), "w") as fh:
        fh.write("## ADDED Requirements\n")
    why = vt._prd_receipt_missing(root, state)
    assert why and "validate_prd.py" in why, why


def test_c3_daw_notes_says_when_a_ticket_has_none(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    assert daw(repo, "new", "--type", "BUG", "--title", "plain").returncode == 0
    r = daw(repo, "notes", "FIX-001")
    assert r.returncode == 1 and "no notes" in r.stdout
    r = daw(repo, "notes", "../../etc/passwd")
    assert r.returncode == 2


def test_c3_daw_new_takes_notes_from_a_regular_file_only(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    notes = repo / "notes.md"
    notes.write_text("# what we found\n")
    link = repo / "link.md"
    link.symlink_to(notes)
    r = daw(repo, "new", "--type", "BUG", "--title", "linked", "--notes", str(link))
    assert r.returncode == 2 and "symlink" in r.stderr
    assert records(origin) == []
    r = daw(repo, "new", "--type", "BUG", "--title", "noted", "--notes", str(notes))
    assert r.returncode == 0, r.stderr
    assert git(origin, "show", "%s:%s" % (BRANCH, notes_path("FIX-001"))) == "# what we found"


def test_c3_daw_new_refuses_notes_from_outside_the_checkout(tmp_path, env):
    """The notes are pushed to the registry branch every clone reads: a file
    out of the checkout (a key in the home) is never read, nor recorded."""
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    secret = tmp_path / "id_key"
    secret.write_text("a key of the home\n")
    r = daw(repo, "new", "--type", "BUG", "--title", "outside", "--notes", str(secret))
    assert r.returncode == 2 and "outside this checkout" in r.stderr, r.stderr
    assert records(origin) == []
    link = repo / "inside.md"
    link.symlink_to(secret)
    r = daw(repo, "new", "--type", "BUG", "--title", "through a link", "--notes", str(link))
    assert r.returncode == 2 and "outside this checkout" in r.stderr, r.stderr
    assert records(origin) == []


def test_c3_daw_new_refuses_notes_from_git_metadata_or_an_ignored_file(tmp_path, env):
    """Inside the checkout is not enough: `.git/` (its config, a remote's
    credentials) and a gitignored file (a `.env`) are what a repository keeps
    unpublished, and the notes are published to every clone. The scratch of
    `/daw-explore`, `.daw-work/`, is ignored too and stays taken."""
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    (repo / ".gitignore").write_text(".env\n.daw-work/\n")
    (repo / ".env").write_text("TOKEN=not-for-the-registry\n")
    for bad, why in ((repo / ".git" / "config", ".git"), (repo / ".env", "ignored")):
        r = daw(repo, "new", "--type", "BUG", "--title", "leak", "--notes", str(bad))
        assert r.returncode == 2 and why in r.stderr, r.stderr
        assert records(origin) == []
    scratch = repo / ".daw-work" / "explore"
    scratch.mkdir(parents=True)
    (scratch / "notes.md").write_text("# kept while we talked\n")
    r = daw(repo, "new", "--type", "BUG", "--title", "noted",
            "--notes", str(scratch / "notes.md"))
    assert r.returncode == 0, r.stderr
    assert git(origin, "show", "%s:%s" % (BRANCH, notes_path("FIX-001"))) == "# kept while we talked"


def test_c3_daw_new_reads_its_notes_without_importing_daw_explore():
    """`daw_explore` imports `daw_tickets`; the way back would be a cycle."""
    with open(os.path.join(SCRIPTS, "daw_tickets.py"), encoding="utf-8") as fh:
        src = fh.read()
    assert not re.search(r"^\s*(import|from)\s+daw_explore\b", src, re.M)


def test_c3_define_reads_the_notes_first_and_they_are_never_the_approval():
    with open(os.path.join(ROOT, "daw", "rules", "define.instructions.md")) as fh:
        text = fh.read()
    assert "daw notes <ID>" in text
    at = text.index("daw notes <ID>")
    said = text[at:at + 1200]
    assert "still open" in said and "never" in said and "approv" in said


# ── C4: inside a ticket, explore only reads ──────────────────────────────────

TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")


def transition(repo, *args):
    return subprocess.run([sys.executable, TRANSITION, "--graph", GRAPH, *args],
                          capture_output=True, text=True, cwd=str(repo))


def ticket_in_code(tmp_path, ticket="FEAT-007"):
    """`ticket` opened through the pipeline, on its branch, and in CODE, with a
    receipt in its folder."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from registry_seed import seed
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    seed(repo, ticket)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    (repo / ".daw-work").mkdir(exist_ok=True)
    (repo / ".daw-work" / ("context-check-%s.md" % ticket)).write_text("Nothing to report.\n")
    r = transition(repo, "--to", "DEFINE", "--type", "FEAT", "--ticket", ticket,
                   "--title", "the ticket", "--branch-name", "product-catalog",
                   "--action", "classified: a feature", "--write")
    assert r.returncode == 0, r.stderr
    folder = repo / "daw" / "tickets" / ticket
    st = json.loads((folder / "state.json").read_text())
    st["phase"] = "CODE"
    (folder / "state.json").write_text(json.dumps(st, indent=2))
    (folder / "receipts").mkdir(exist_ok=True)
    (folder / "receipts" / "tests-red-1").write_text("red\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the ticket in CODE")
    return origin, repo


def tree_bytes(repo):
    """Every file of the checkout but `.git`, with its bytes."""
    out = {}
    for base, dirs, files in os.walk(str(repo)):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            p = os.path.join(base, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, str(repo))] = fh.read()
    return out


def test_c4_inside_a_ticket_in_code_explore_changes_nothing(tmp_path, env):
    origin, repo = ticket_in_code(tmp_path)
    before = (tree_bytes(repo), snapshot(repo),
              git(origin, "for-each-ref", "--format=%(refname) %(objectname)"))

    r = daw(repo, "explore")
    assert r.returncode == 0, r.stderr
    assert "FEAT-007" in r.stdout
    r = propose(tmp_path, repo, [entry("an idea for later")])
    assert r.returncode == 2 and "FEAT-007" in r.stderr and "CODE" in r.stderr, r.stderr
    for ending in (("approve", "1"), ("approve",), ("end",)):
        r = daw(repo, "explore", *ending)
        assert r.returncode == 2 and "FEAT-007" in r.stderr, (ending, r.stdout, r.stderr)

    after = (tree_bytes(repo), snapshot(repo),
             git(origin, "for-each-ref", "--format=%(refname) %(objectname)"))
    assert after == before


def test_c4_inside_a_ticket_explore_prints_the_ticket_s_notes(tmp_path, env):
    origin, repo = ticket_in_code(tmp_path)
    import daw_tickets
    root = str(repo)
    remote, ref = daw_tickets.registry(root)
    tip = daw_tickets.fetch(root, remote, ref)
    sha = daw_tickets._commit(root, tip, {daw_tickets.notes_path("FEAT-007"): "# found\n- x\n"},
                              "notes")
    assert daw_tickets._push(root, remote, sha) is None
    r = daw(repo, "explore")
    assert r.returncode == 0, r.stderr
    assert "# found" in r.stdout


# ── C5: DISCOVERY is refused for a new ticket, naming /daw-explore ───────────

@pytest.mark.parametrize("extra", [[], ["--issue", "5"]])
def test_c5_daw_new_refuses_discovery_naming_the_skill(tmp_path, env, extra):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    r = daw(repo, "new", "--tier", "DISCOVERY", "--title", "a question", *extra)
    assert r.returncode == 2
    assert "/daw-explore" in r.stderr, r.stderr
    assert records(origin) == []
    assert git(origin, "for-each-ref", "--format=%(refname)") == "refs/heads/main"


def test_c5_the_graph_has_no_way_into_discovery_and_keeps_its_close():
    with open(GRAPH) as fh:
        graph = json.load(fh)
    tier = graph["tiers"]["DISCOVERY"]
    assert "CLASSIFY->DISCOVERY" not in tier
    assert tier["DISCOVERY->IDLE"]["gates"] == ["commit", "pr"]
    for name, edges in graph["tiers"].items():
        assert not any(k.endswith("->DISCOVERY") for k in edges), name


def test_c5_the_validator_refuses_entering_discovery_naming_the_skill():
    vt = _vt()
    with open(GRAPH) as fh:
        graph = json.load(fh)
    stamp = "2026-01-01T00:00:00Z"
    old = {"phase": "CLASSIFY", "tier": None, "ticket": None, "gates": {},
           "history": [{"from": "IDLE", "to": "CLASSIFY", "timestamp": stamp,
                        "action": "classify: a question"}]}
    new = json.loads(json.dumps(old))
    new.update({"phase": "DISCOVERY", "tier": "DISCOVERY", "ticket": "DISC-001",
                "title": "a question"})
    new["history"].append({"from": "CLASSIFY", "to": "DISCOVERY", "timestamp": stamp,
                           "action": "classified: an idea", "tier": "DISCOVERY",
                           "ticket": "DISC-001"})
    with pytest.raises(vt.Block) as exc:
        vt.validate(old, new, graph)
    assert "/daw-explore" in str(exc.value), str(exc.value)


def test_c5_transition_to_discovery_is_refused_naming_the_skill(tmp_path, env):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from registry_seed import seed
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    seed(repo, "DISC-001")
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: the request", "--write")
    assert r.returncode == 0, r.stderr
    r = transition(repo, "--to", "DISCOVERY", "--tier", "DISCOVERY", "--ticket", "DISC-001",
                   "--title", "a question", "--branch-name", "a-question",
                   "--action", "classified: an idea", "--write")
    assert r.returncode != 0
    assert "/daw-explore" in r.stderr + r.stdout, r.stderr
    assert not (repo / "daw" / "tickets" / "DISC-001").exists()


def test_c5_classify_offers_the_skill_and_has_no_discovery_tier():
    with open(os.path.join(ROOT, "daw", "rules", "classify.instructions.md")) as fh:
        text = fh.read()
    assert "/daw-explore" in text
    rows = [l for l in text.splitlines() if l.startswith("|") and "DISCOVERY" in l
            and "/daw-explore" not in l]
    assert rows == [], rows
    assert os.path.isfile(os.path.join(ROOT, "skills", "daw-explore", "SKILL.md"))


# ── C6: a DISCOVERY ticket opened before the update goes on and closes ───────

def open_legacy_discovery(tmp_path, repo, ticket="DISC-001", short="market-research"):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from legacy_discovery import legacy_transition
    from registry_seed import seed
    seed(repo, ticket)
    r = transition(repo, "--to", "CLASSIFY", "--action", "classify: research", "--write")
    assert r.returncode == 0, r.stderr
    r = legacy_transition(tmp_path, repo, "--to", "DISCOVERY", "--tier", "DISCOVERY",
                          "--ticket", ticket, "--title", "market research",
                          "--branch-name", short, "--action", "classified: a discovery",
                          "--write")
    assert r.returncode == 0, r.stderr
    return "discovery/%s-%s" % (ticket, short)


def test_c6_an_open_discovery_ticket_pauses_resumes_closes_and_verifies(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    branch = open_legacy_discovery(tmp_path, repo)
    assert git(repo, "symbolic-ref", "--short", "HEAD") == branch

    # It goes on, on the method as it is now: a pause and a resume...
    r = transition(repo, "--to", "IDLE", "--action", "pause: later", "--write")
    assert r.returncode == 0, r.stderr
    git(repo, "checkout", "-q", branch)
    r = transition(repo, "--to", "DISCOVERY", "--action", "resume: back to it", "--write")
    assert r.returncode == 0, r.stderr
    # ...and its close, with its own gates.
    r = transition(repo, "--to", "IDLE", "--action", "done: the discovery closed", "--write")
    assert r.returncode != 0, "DISCOVERY closed without its commit and pr gates"
    for args in (("--claim", "commit"), ("--claim", "pr"),
                 ("--to", "IDLE", "--action", "done: the discovery closed")):
        r = transition(repo, *args, "--write")
        assert r.returncode == 0, (args, r.stderr)
    st = json.loads((repo / "daw" / "tickets" / "DISC-001" / "state.json").read_text())
    assert st["phase"] == "IDLE"

    # `daw verify` passes the ticket's pull request, on a detached checkout of
    # its branch, as CI reads it (the closing write stays in the working tree).
    ci = tmp_path / "ci"
    git(repo, "worktree", "add", "-q", "--detach", str(ci), branch)
    r = daw(ci, "verify", "--branch", branch, "--repo", str(ci))
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1500:]
    assert r.stdout.rstrip().splitlines()[-1] == "PASSED"


def test_c6_disc_ids_stay_taken_and_are_never_given_out_again(tmp_path, env):
    import daw_tickets
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from registry_seed import seed
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    seed(repo, "DISC-001", "FEAT-001")
    tip = git(origin, "rev-parse", BRANCH)
    names = daw_tickets.names_at(str(origin), tip)
    assert "DISC-001.md" in names
    assert sorted(daw_tickets.load_all(str(origin), tip)) == ["DISC-001", "FEAT-001"]
    assert daw_tickets.PREFIX["DISCOVERY"] == "DISC"
    assert daw_tickets.issue_taken(["DISC-7.md"], 7) == "DISC-7.md"
    r = daw(repo, "new", "--tier", "DISCOVERY", "--title", "again")
    assert r.returncode == 2
    r = daw(repo, "new", "--type", "FEAT", "--title", "next")
    assert r.returncode == 0 and "FEAT-002" in r.stdout
    assert records(origin) == ["daw/tickets/DISC-001.md", "daw/tickets/FEAT-001.md",
                               "daw/tickets/FEAT-002.md"]


def test_c6_the_discovery_rules_say_they_are_for_tickets_already_open():
    with open(os.path.join(ROOT, "daw", "rules", "discovery.instructions.md")) as fh:
        head = fh.read()[:1500]
    assert "/daw-explore" in head and "opened before" in head
