"""#107: the multirepo index becomes the ticket record's table of parts.

A split across repositories is a table of parts (repository, depends on,
status) in the ticket record on the registry branch `daw/tickets`, and a part's
status changes through `daw part`, which writes `done` only when the forge
confirms the merge. `daw split` writes a record by part since #156
(tests/test_split_parts.py); the records of #107 are seeded here as it wrote
them, and keep working. Every test runs on local bare repositories and fake `gh`
and `az` (tests/fakecli.py), with no model and no network.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)

from fakecli import FakeCLI  # noqa: E402

BRANCH = "refs/heads/daw/tickets"
TICKET = "FEAT-009"


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


def make_repo(tmp_path, name="api"):
    """A committed clone of a bare `origin`, with FEAT-009's record born on
    the registry with its one birth row, as `daw new` writes it."""
    origin = tmp_path / (name + ".git")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# %s\n" % name)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    seed(repo, [{"repo": name, "depends": [], "status": "active"}])
    return repo, origin


def seed(repo, parts, ticket=TICKET):
    import daw_tickets as dt
    root = str(repo)
    remote, ref = dt.registry(root)
    tip = dt.ensure(root, remote, ref)
    path = "%s/%s.md" % (dt.FOLDER, ticket)
    text = dt.render({"id": ticket, "title": "split across repositories", "tier": "FEATURE",
                      "created-by": "t <t@t>", "created": "2026-01-01T00:00:00Z",
                      "parts": parts}, path)
    sha = dt._commit(root, tip, {path: text}, "seed %s" % ticket)
    assert dt._push(root, remote, sha) is None
    dt.fetch(root, remote, ref)


SPLIT = [{"repo": "owner/api", "depends": [], "status": "active"},
         {"repo": "owner/web", "depends": ["owner/api"], "status": "pending"}]


def plan(repo, *parts):
    """`.daw-work/plan.json`, a split in `(slug, the letters it waits on)`, one
    criterion each, and the PRD it takes them from."""
    prd = repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)
    prd.parent.mkdir(parents=True, exist_ok=True)
    prd.write_text("".join("- AC-%02d (FR-01): WHEN x, THEN y.\n" % n
                           for n in range(1, len(parts) + 1)))
    path = repo / ".daw-work" / "plan.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"why": "two repositories", "contracts": [], "flow": {
        "part": "abc"[len(parts) - 1], "test": "tests/test_shop.py::test_buy"}, "parts": [
        {"part": "abc"[n], "repo": slug, "criteria": ["AC-%02d" % (n + 1)], "depends": list(deps),
         "uses": [], "ships": "its part"} for n, (slug, deps) in enumerate(parts)]}))
    return str(path)


def daw(repo, *args):
    return subprocess.run([sys.executable, DAW, *args], capture_output=True, text=True,
                          cwd=str(repo))


def record_text(origin, ticket=TICKET):
    return git(origin, "show", "%s:daw/tickets/%s.md" % (BRANCH, ticket))


def parts_on(origin, ticket=TICKET):
    import daw_tickets
    return daw_tickets.parse(record_text(origin, ticket) + "\n", "%s.md" % ticket)["parts"]


# ── C1: the split writes the record, and no index file ───────────────────────

def _pause(repo):
    vt = _load("vt_family_parts", "daw/scripts/validate-transition.py")
    hist = [{"timestamp": "2026-08-06T10:00:00Z", "from": "IDLE", "to": "CLASSIFY",
             "action": "x", "tier": "FEATURE", "ticket": TICKET},
            {"timestamp": "2026-08-06T10:01:00Z", "from": "CLASSIFY", "to": "DEFINE",
             "action": "x", "tier": "FEATURE", "ticket": TICKET}]
    old = {"phase": "DEFINE", "tier": "FEATURE", "ticket": TICKET, "title": "t",
           "gates": {}, "history": hist}
    new = dict(old, phase="IDLE", tier=None, ticket=None, title=None,
               history=hist + [{"timestamp": "2026-08-06T10:02:00Z", "from": "DEFINE",
                                "to": "IDLE", "tier": "FEATURE", "ticket": TICKET,
                                "action": "pause: multirepo split into owner/api, owner/web"}])
    return vt.family_split_pause_missing(str(repo), old, new)


def test_c1_a_split_has_two_parts_in_order_and_no_index(tmp_path, env):
    repo, origin = make_repo(tmp_path)
    # Before the split, the pause has nothing to stand on: no index, no parts.
    assert _pause(repo) is not None

    seed(repo, SPLIT)
    assert record_text(origin).endswith(
        "| Repo | Depends on | Status |\n|------|------------|--------|\n"
        "| owner/api | - | active |\n| owner/web | owner/api | pending |")
    assert parts_on(origin) == SPLIT
    # No index file, in the tree or on the registry branch.
    assert not (repo / "docs" / "daw" / "prd").exists()
    assert git(repo, "status", "--porcelain") == ""
    on_registry = git(origin, "ls-tree", "-r", "--name-only", BRANCH).splitlines()
    assert not any(p.startswith("docs/") for p in on_registry)
    # The pause gate takes the record as its proof.
    assert _pause(repo) is None


def test_c1_a_split_is_written_once_and_never_rewritten(tmp_path, env):
    repo, origin = make_repo(tmp_path)
    seed(repo, SPLIT)
    before = record_text(origin)

    r = daw(repo, "split", TICKET, "--from", plan(repo, ("owner/api", ""), ("owner/web", "a")))
    assert r.returncode == 2
    assert "already split" in r.stderr and "daw part" in r.stderr
    assert record_text(origin) == before


@pytest.mark.parametrize("parts,said", [
    ([("api", ""), ("owner/web", "a")], "owner/repo"),
    ([("owner/api", ""), ("owner/web", "az")], "`z`"),
    ([("-x/api", ""), ("owner/web", "a")], "-x"),
    ([("owner/a..b", ""), ("owner/web", "a")], "a..b"),
    ([("o/p/r/s", ""), ("owner/web", "a")], "o/p/r/s"),
])
def test_c1_a_split_of_rows_that_are_not_slugs_writes_nothing(tmp_path, env, parts, said):
    repo, origin = make_repo(tmp_path)
    before = record_text(origin)
    r = daw(repo, "split", TICKET, "--from", plan(repo, *parts))
    assert r.returncode == 2, r.stdout
    assert said in r.stderr
    assert record_text(origin) == before


def test_c1_a_ticket_with_no_record_is_refused(tmp_path, env):
    repo, origin = make_repo(tmp_path)
    plan(repo, ("owner/api", ""), ("owner/web", "a"))
    prd = repo / "docs" / "daw" / "prd"
    (prd / ("prd-%s.md" % TICKET)).rename(prd / "prd-FEAT-010.md")
    r = daw(repo, "split", "FEAT-010", "--from", ".daw-work/plan.json")
    assert r.returncode == 2 and "FEAT-010" in r.stderr and "no record" in r.stderr


# ── C2: `daw part … --status done` writes `done` once the forge confirms ─────

GH_SEARCH = "pr list --repo owner/api --state merged --search head:FEAT-009 --limit 100"
GH_ALL = "pr list --repo owner/api --state merged --limit 1000"


def gh_merged(*heads, number=12):
    """The fake `gh`'s answer: a merged PR per head, numbered from `number`."""
    return json.dumps([{"number": number + i, "headRefName": h, "state": "MERGED"}
                       for i, h in enumerate(heads)])


def split_repo(tmp_path):
    repo, origin = make_repo(tmp_path)
    seed(repo, SPLIT)
    return repo, origin


def test_c2_done_is_written_and_pushed_when_gh_confirms_the_merge(tmp_path, env, monkeypatch):
    repo, origin = split_repo(tmp_path)
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {
        GH_SEARCH: {"out": gh_merged("feat/FEAT-009-x")}}).add("az", {})

    r = daw(repo, "part", TICKET, "owner/api", "--status", "done")
    assert r.returncode == 0, r.stderr
    assert "#12" in r.stdout
    assert parts_on(origin) == [
        {"repo": "owner/api", "depends": [], "status": "done"},
        {"repo": "owner/web", "depends": ["owner/api"], "status": "pending"}]
    calls = fakes.calls("gh")
    assert calls and calls[0][:4] == ["pr", "list", "--repo", "owner/api"]
    assert "head:FEAT-009" in calls[0] and fakes.calls("az") == []
    log = git(origin, "log", "--format=%s", BRANCH).splitlines()
    assert log[0] == "daw: %s owner/api -> done" % TICKET


def test_c2_a_status_that_needs_no_forge_is_written_without_asking_it(
        tmp_path, env, monkeypatch):
    repo, origin = split_repo(tmp_path)
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", {}).add("az", {})
    r = daw(repo, "part", TICKET, "owner/web", "--status", "active")
    assert r.returncode == 0, r.stderr
    assert parts_on(origin)[1]["status"] == "active"
    r = daw(repo, "part", TICKET, "owner/web", "--status", "dropped: the web part moved")
    assert r.returncode == 0, r.stderr
    assert parts_on(origin)[1]["status"] == "dropped: the web part moved"
    assert fakes.calls("gh") == []


def test_c2_a_racing_push_is_fetched_and_the_change_reapplied(tmp_path, env, monkeypatch):
    """Another clone pushes to the registry between `daw part`'s fetch and its
    push: the push is refused, fetched again, and the one change re-applied
    on the new tip. Never forced: the other commit stays."""
    repo, origin = split_repo(tmp_path)
    FakeCLI(tmp_path, monkeypatch).add("gh", {GH_SEARCH: {"out": gh_merged("feat/FEAT-009-x")}})
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "daw/tickets", str(origin), str(other))
    count = repo / ".git" / "moved-count"
    hook = repo / ".git" / "hooks" / "reference-transaction"
    hook.write_text(
        "#!/bin/sh\n[ \"$1\" = committed ] || exit 0\n"
        "grep -q refs/remotes/origin/daw/tickets || exit 0\n"
        "[ -f %s ] && exit 0\necho 1 > %s\n"
        "unset GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE GIT_PREFIX GIT_QUARANTINE_PATH\n"
        "git -C %s commit -q --allow-empty -m 'moved under it' && "
        "git -C %s push -q origin daw/tickets\nexit 0\n" % (count, count, other, other))
    hook.chmod(0o755)
    # The fetch writes the tracking ref, which is what fires the hook.
    git(repo, "update-ref", "-d", "refs/remotes/origin/daw/tickets")

    r = daw(repo, "part", TICKET, "owner/api", "--status", "done")
    assert r.returncode == 0, r.stderr
    assert count.is_file()
    log = git(origin, "log", "--format=%s", BRANCH).splitlines()
    assert log[:2] == ["daw: %s owner/api -> done" % TICKET, "moved under it"]
    assert parts_on(origin)[0]["status"] == "done"


# ── C4: no merge, or no answer, and `done` is refused ────────────────────────

def test_c4_done_with_no_merged_pr_is_refused_and_nothing_written(tmp_path, env, monkeypatch):
    repo, origin = split_repo(tmp_path)
    before = record_text(origin)
    FakeCLI(tmp_path, monkeypatch).add("gh", {
        GH_SEARCH: {"out": gh_merged("feat/FEAT-0091-y")},
        GH_ALL: {"out": gh_merged("feat/FEAT-0091-y", "chore/FEAT-009-row-api")}})

    r = daw(repo, "part", TICKET, "owner/api", "--status", "done")
    assert r.returncode == 2
    assert "no merged pull request names FEAT-009 in owner/api" in r.stderr
    assert record_text(origin) == before


def test_c4_a_forge_that_cannot_be_asked_is_no_verdict_naming_the_error(
        tmp_path, env, monkeypatch):
    repo, origin = split_repo(tmp_path)
    before = record_text(origin)
    FakeCLI(tmp_path, monkeypatch).add("gh", {
        "pr list": {"rc": 1, "err": "HTTP 502: Bad Gateway (https://api.github.com/graphql)\n"}})

    r = daw(repo, "part", TICKET, "owner/api", "--status", "done")
    assert r.returncode == 2
    assert "no verdict" in r.stderr and "HTTP 502" in r.stderr
    assert "no merged pull request" not in r.stderr        # a failure is never "none"
    assert record_text(origin) == before


def test_c4_an_unknown_row_a_bad_status_and_done_going_back_are_refused(
        tmp_path, env, monkeypatch):
    repo, origin = split_repo(tmp_path)
    FakeCLI(tmp_path, monkeypatch).add("gh", {GH_SEARCH: {"out": gh_merged("feat/FEAT-009-x")}})
    before = record_text(origin)
    r = daw(repo, "part", TICKET, "owner/nope", "--status", "active")
    assert r.returncode == 2 and "no part `owner/nope`" in r.stderr
    r = daw(repo, "part", TICKET, "owner/web", "--status", "dropped:")
    assert r.returncode == 2 and "dropped: <why>" in r.stderr
    r = daw(repo, "part", TICKET, "owner/web", "--status", "merged")
    assert r.returncode == 2
    assert record_text(origin) == before

    assert daw(repo, "part", TICKET, "owner/api", "--status", "done").returncode == 0
    r = daw(repo, "part", TICKET, "owner/api", "--status", "pending")
    assert r.returncode == 2 and "does not go back" in r.stderr
    r = daw(repo, "part", TICKET, "owner/api", "--status", "dropped: given up after all")
    assert r.returncode == 0, r.stderr


# ── C5: one checker: slugs of two or three segments, no unknown dependency,
#        no cycle, and one row is a split ────────────────────────────────────

RECORD = """# FEAT-009: split across repositories

- Tier: FEATURE
- Created by: t <t@t>
- Created: 2026-01-01T00:00:00Z

| Repo | Depends on | Status |
|------|------------|--------|
{rows}"""


def record(*rows):
    return RECORD.format(rows="".join(r + "\n" for r in rows))


def test_c5_an_org_project_repo_slug_parses_and_renders():
    import daw_tickets
    text = record("| org/project/api | - | active |",
                  "| org/project/web | org/project/api | pending |")
    rec = daw_tickets.parse(text, "r.md")
    assert rec["parts"][0]["repo"] == "org/project/api"
    assert rec["parts"][1]["depends"] == ["org/project/api"]
    assert daw_tickets.is_split(rec)
    assert daw_tickets.render(rec, "r.md") == text


@pytest.mark.parametrize("rows,line,said", [
    (["| owner/api | - | active |", "| owner/web | owner/nope | pending |"], 10, "owner/nope"),
    (["| owner/api | owner/web | active |", "| owner/web | owner/api | pending |"], 10,
     "owner/api -> owner/web -> owner/api"),
    (["| owner/a | owner/c | active |", "| owner/b | owner/a | pending |",
      "| owner/c | owner/b | pending |"], 11, "cycle"),
    (["| owner/api | - | active |", "| owner/-web | - | pending |"], 10, "-web"),
    (["| owner/api | - | active |", "| o/p/r/s | - | pending |"], 10, "o/p/r/s"),
    (["| owner/api | - | active |", "| owner/.hidden | - | pending |"], 10, ".hidden"),
    # forge.py refuses a segment that starts with `_`: the record must too, or
    # a part could be split whose `done` no forge question could ever confirm.
    (["| owner/api | - | active |", "| owner/_web | - | pending |"], 10, "_web"),
])
def test_c5_an_unknown_dependency_a_cycle_or_a_bad_slug_is_refused_by_line(rows, line, said):
    import daw_tickets
    with pytest.raises(daw_tickets.Invalid) as exc:
        daw_tickets.parse(record(*rows), "r.md")
    assert "r.md:%d" % line in str(exc.value), str(exc.value)
    assert said in str(exc.value), str(exc.value)


def test_c5_a_cycle_is_refused_by_the_split_and_nothing_written(tmp_path, env):
    repo, origin = make_repo(tmp_path)
    before = record_text(origin)
    r = daw(repo, "split", TICKET, "--from", plan(repo, ("owner/api", "b"), ("owner/web", "a")))
    assert r.returncode == 2 and "cycle" in r.stderr
    assert record_text(origin) == before


def test_c5_a_one_row_split_is_accepted(tmp_path, env):
    repo, origin = make_repo(tmp_path)
    seed(repo, [{"repo": "org/project/api", "depends": [], "status": "active"}])
    assert parts_on(origin) == [{"repo": "org/project/api", "depends": [], "status": "active"}]
    assert _pause(repo) is None


LEGACY = """# Parent PRD: Checkout

| Metric | Value |
|--------|-------|
| Ticket | CHK-1 |
| Status | Multirepo split |

## Repos

| Repo | Ticket | Scope | Depends on | Status |
|---|---|---|---|---|
{rows}"""


def test_c5_the_legacy_index_reads_org_project_repo_and_takes_one_row(tmp_path):
    vt = _load("vt_family_parts_c5", "daw/scripts/validate-transition.py")
    one = LEGACY.format(rows="| org/project/api | CHK-1 | the api | none | active |\n")
    rows = vt.parse_family_rows(one)
    assert [r["repo"] for r in rows] == ["org/project/api"]
    index = tmp_path / "prd-CHK-1.md"
    index.write_text(one)
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "validate_prd.py"), str(index),
                        "--tier", "FEATURE"], capture_output=True, text=True, cwd=str(tmp_path))
    assert r.returncode == 0, r.stdout
    assert "F-PRD-12" in r.stdout


def test_c2_a_status_the_row_already_has_writes_no_commit(tmp_path, env, monkeypatch):
    repo, origin = split_repo(tmp_path)
    FakeCLI(tmp_path, monkeypatch).add("gh", {})
    tip = git(origin, "rev-parse", BRANCH)
    r = daw(repo, "part", TICKET, "owner/web", "--status", "pending")
    assert r.returncode == 0, r.stderr
    assert git(origin, "rev-parse", BRANCH) == tip
