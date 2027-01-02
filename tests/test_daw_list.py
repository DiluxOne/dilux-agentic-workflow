"""#108: `daw list`, every ticket of a workspace and the phase of each part.

Every test runs on local bare repositories standing in for the workspace's
origin and its members' origins, with sibling clones next to each other, as a
family lays them out. The clock and the process table are fakes passed to
`daw_list.rows`, never read from the environment. No model, no forge, no
network.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
DAW = os.path.join(SCRIPTS, "daw.py")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import daw_tickets  # noqa: E402
import family_kit  # noqa: E402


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


class Clock:
    def __init__(self, at=2_000_000_000):
        self.at = at

    def __call__(self):
        return self.at


class Procs:
    """A process table where no process exists (owners are on other hosts)."""

    def started(self, pid):
        return None


def repo(tmp_path, name):
    """`<name>.git`, a bare origin, and `<name>`, its clone, side by side."""
    origin = tmp_path / "origins" / (name + ".git")
    origin.parent.mkdir(exist_ok=True)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    clone = tmp_path / "work" / name
    clone.mkdir(parents=True)
    git(clone, "init", "-q", "-b", "main")
    (clone / "README.md").write_text("# %s\n" % name)
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "init")
    git(clone, "remote", "add", "origin", str(origin))
    git(clone, "push", "-q", "origin", "main")
    return clone


def named(tmp_path, clone, slug):
    """`clone`, its origin written as GitHub's `slug`: what a part, or a
    Workspace row, that says an owner is compared with."""
    family_kit.repoint(clone, slug, tmp_path / "origins" / (clone.name + ".git"))
    return clone


def record(root, ticket, title, parts, tier=None):
    """A record pushed to the registry `root` names, as `daw new` writes it."""
    remote, ref = daw_tickets.registry(str(root))
    tip = daw_tickets.ensure(str(root), remote, ref)
    path = "%s/%s.md" % (daw_tickets.FOLDER, ticket)
    tier = tier or {"FEAT": "FEATURE", "FIX": "FIX", "DISC": "DISCOVERY"}[ticket.split("-")[0]]
    text = daw_tickets.render({
        "id": ticket, "title": title, "tier": tier, "created-by": "Tess T <tess@example.test>",
        "created": "2026-01-01T00:00:00Z",
        "parts": [{"repo": r, "depends": [], "status": s} for r, s in parts]}, path)
    sha = daw_tickets._commit(str(root), tip, {path: text}, "seed %s" % ticket)
    assert daw_tickets._push(str(root), remote, sha) is None


def raw_record(root, ticket, text):
    """A record file pushed as is, whatever it holds."""
    remote, ref = daw_tickets.registry(str(root))
    tip = daw_tickets.ensure(str(root), remote, ref)
    path = "%s/%s.md" % (daw_tickets.FOLDER, ticket)
    sha = daw_tickets._commit(str(root), tip, {path: text}, "raw %s" % ticket)
    assert daw_tickets._push(str(root), remote, sha) is None


def branch(clone, name, ticket, phase, owner=None):
    """Origin's `name` holds `daw/tickets/<ticket>/state.json` at `phase`; the
    clone keeps no local branch of it."""
    git(clone, "checkout", "-q", "-b", name, "main")
    folder = clone / "daw" / "tickets" / ticket
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps(
        {"phase": phase, "tier": "FEATURE", "ticket": ticket, "owner": owner,
         "history": []}, indent=2) + "\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "state of %s" % ticket)
    git(clone, "push", "-q", "origin", name)
    git(clone, "checkout", "-q", "main")
    git(clone, "branch", "-q", "-D", name)


def daw_list(cwd, *args):
    return subprocess.run([sys.executable, DAW, "list", *args, "--repo", str(cwd)],
                          capture_output=True, text=True, cwd=str(cwd))


def module():
    """`daw_list`, once it exists: without it, a failed assertion that says
    so, never an ImportError."""
    path = os.path.join(SCRIPTS, "daw_list.py")
    assert os.path.isfile(path), "daw/scripts/daw_list.py does not exist: there is no `daw list`"
    import daw_list as dl
    return dl


def rows(root, **kw):
    dl = module()
    kw.setdefault("now", Clock())
    kw.setdefault("proc", Procs())
    kw.setdefault("host", "this-host")
    return dl.rows(str(root), **kw)


@pytest.fixture()
def family(tmp_path, env):
    """A workspace `ws` (its own registry) and two members, `api` and `web`."""
    ws = repo(tmp_path, "ws")
    api = repo(tmp_path, "api")
    web = repo(tmp_path, "web")
    return ws, api, web


# ── C1: one row per part, each with the phase of its own branch at origin ────

def test_c1_three_records_one_across_two_repositories_give_four_rows(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    record(ws, "FEAT-2", "checkout", [("api", "active"), ("web", "pending")])
    record(ws, "FIX-3", "typo", [("web", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE")
    branch(api, "feat/FEAT-2-checkout", "FEAT-2", "PLAN")
    branch(web, "feat/FEAT-2-checkout", "FEAT-2", "VERIFY")
    branch(web, "fix/FIX-3-typo", "FIX-3", "DEFINE")
    # A decoy: FEAT-11 is not FEAT-1, and must not lend it its phase.
    branch(api, "feat/FEAT-11-other", "FEAT-11", "CLOSEOUT")

    r = daw_list(ws, "--json")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert len(got) == 4
    seen = {(row["id"], row["repo"]): row for row in got}
    assert {k: v["phase"] for k, v in seen.items()} == {
        ("FEAT-1", "api"): "CODE", ("FEAT-2", "api"): "PLAN",
        ("FEAT-2", "web"): "VERIFY", ("FIX-3", "web"): "DEFINE"}
    assert seen[("FEAT-2", "web")]["status"] == "pending"
    assert seen[("FEAT-2", "web")]["title"] == "checkout"
    assert seen[("FIX-3", "web")]["tier"] == "FIX"
    assert all(row["unknown"] is None and row["parked"] == "" for row in got)

    text = daw_list(ws)
    assert text.returncode == 0, text.stderr
    lines = text.stdout.splitlines()
    assert lines[0].split("|")[0].strip() == "ID"
    body = [ln for ln in lines[1:] if ln.strip() and not set(ln) <= set("-+| ")]
    assert len(body) == 4
    assert any("FEAT-1 " in ln and "CODE" in ln for ln in body)
    assert not any("CLOSEOUT" in ln for ln in body)


def test_c1_the_phase_is_origins_not_a_local_branch(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE")
    # A local branch with another phase: origin's is the one that counts.
    git(api, "checkout", "-q", "-b", "feat/FEAT-1-catalog", "main")
    (api / "daw" / "tickets" / "FEAT-1").mkdir(parents=True)
    (api / "daw" / "tickets" / "FEAT-1" / "state.json").write_text(
        '{"phase": "CLOSEOUT", "history": []}\n')
    git(api, "add", "-A")
    git(api, "commit", "-q", "-m", "local only")
    git(api, "checkout", "-q", "main")
    assert [r["phase"] for r in rows(ws)] == ["CODE"]


def test_c1_a_part_with_no_branch_stays_with_its_status_and_no_phase(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "done"), ("web", "pending")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CLOSEOUT")
    got = {r["repo"]: r for r in rows(ws)}
    assert set(got) == {"api", "web"}
    assert got["web"]["phase"] == "" and got["web"]["owner"] is None
    assert got["web"]["status"] == "pending" and got["web"]["unknown"] is None


def test_c1_a_member_lists_its_workspaces_registry(family, tmp_path):
    ws, api, web = family
    named(tmp_path, ws, "o/ws")
    record(ws, "FEAT-1", "catalog", [("api", "active"), ("ws", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE")
    branch(ws, "feat/FEAT-1-catalog", "FEAT-1", "PLAN")
    (api / "AGENTS.md").write_text("# api\n\n## Repo family\n\n| Field | Value |\n"
                                   "|---|---|\n| Workspace | o/ws |\n")
    git(api, "add", "AGENTS.md")
    git(api, "commit", "-q", "-m", "agents")
    got = {r["repo"]: r["phase"] for r in rows(api)}
    assert got == {"api": "CODE", "ws": "PLAN"}


def test_c1_a_record_that_breaks_its_schema_is_a_row_never_dropped(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    raw_record(ws, "FEAT-9", "# FEAT-9: broken\n\nnot a header\n")
    got = {r["id"]: r for r in rows(ws)}
    assert set(got) == {"FEAT-1", "FEAT-9"}
    assert got["FEAT-9"]["phase"] == "unknown"
    assert "FEAT-9.md" in got["FEAT-9"]["unknown"]


# ── C2: the owner, its expiry, and `orphaned` by this machine's clock ────────

NOW = 2_000_000_000


def owner(who="Alice A <alice@example.test>", taken_at=NOW - 600, host="other-host"):
    import daw_lease
    return {"who": who, "session": "s-1", "host": host, "pid": 4242, "pid_started": "1",
            "taken_at": daw_lease.iso(taken_at)}


def heartbeat(clone, ticket, at):
    """Origin's `refs/daw/heartbeat/<ticket>` beat at `at`, as the owner's
    heartbeat process leaves it."""
    import daw_lease
    assert daw_lease.beat(str(clone), ticket, "s-1", at) is None


def test_c2_an_old_heartbeat_is_orphaned_by_the_injected_clock(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE", owner=owner(taken_at=NOW - 7200))
    heartbeat(api, "FEAT-1", NOW - 3600)         # an hour old: past 30 + 5 minutes
    [row] = rows(ws, now=Clock(NOW))
    assert row["orphaned"] is True and row["unknown"] is None
    assert row["owner"]["who"] == "Alice A <alice@example.test>"
    daw_list = module()
    assert "orphaned" in daw_list.render_table([row]).splitlines()[2].split(" | ")[5]


def test_c2_a_fresh_heartbeat_shows_who_and_when_the_lease_runs_out(family):
    import daw_lease
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE", owner=owner(taken_at=NOW - 7200))
    heartbeat(api, "FEAT-1", NOW - 60)
    [row] = rows(ws, now=Clock(NOW))
    assert row["orphaned"] is False and row["unknown"] is None
    # The heartbeat plus the lease (30) plus the clock tolerance (5).
    assert row["owner"] == {"who": "Alice A <alice@example.test>",
                            "expires_at": daw_lease.iso(NOW - 60 + 35 * 60)}
    daw_list = module()
    cell = daw_list.render_table([row]).splitlines()[2].split(" | ")[5]
    assert "Alice A" in cell and daw_lease.iso(NOW - 60 + 35 * 60) in cell


def test_c2_with_no_heartbeat_the_lease_runs_from_taken_at(family):
    import daw_lease
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE", owner=owner(taken_at=NOW - 600))
    [row] = rows(ws, now=Clock(NOW))
    assert row["orphaned"] is False
    assert row["owner"]["expires_at"] == daw_lease.iso(NOW - 600 + 35 * 60)
    [late] = rows(ws, now=Clock(NOW + 3600))
    assert late["orphaned"] is True


def test_c2_a_heartbeat_that_cannot_be_read_is_unknown_never_orphaned(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE", owner=owner(taken_at=NOW - 7200))
    # Origin's heartbeat ref names a blob: listed, and no commit time to read.
    blob = subprocess.run(["git", "-C", str(api), "hash-object", "-w", "--stdin"], input="x",
                          capture_output=True, text=True).stdout.strip()
    git(api, "push", "-q", "origin", "%s:refs/daw/heartbeat/FEAT-1" % blob)
    [row] = rows(ws, now=Clock(NOW))
    assert row["orphaned"] is False
    assert row["unknown"] and "heartbeat" in row["unknown"]
    assert row["phase"] == "CODE"


def test_c2_no_owner_is_an_empty_column(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE")
    [row] = rows(ws, now=Clock(NOW))
    assert row["owner"] is None and row["orphaned"] is False and row["unknown"] is None


# ── C3: the filters, and --json ──────────────────────────────────────────────

@pytest.fixture()
def owned(family):
    """Alice owns FEAT-1, Mariana FEAT-2 in api, nobody FEAT-2 in web, Bob FIX-3."""
    import daw_lease
    ws, api, web = family
    taken = daw_lease.real_clock() - 60
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    record(ws, "FEAT-2", "checkout", [("api", "active"), ("web", "pending")])
    record(ws, "FIX-3", "typo", [("web", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE", owner=owner(taken_at=taken))
    branch(api, "feat/FEAT-2-checkout", "FEAT-2", "PLAN",
           owner=owner("Mariana M <mariana@example.test>", taken_at=taken))
    branch(web, "feat/FEAT-2-checkout", "FEAT-2", "VERIFY")
    branch(web, "fix/FIX-3-typo", "FIX-3", "DEFINE",
           owner=owner("Bob B <bob@example.test>", taken_at=taken))
    return ws, api, web


def listed(ws, *args):
    r = daw_list(ws, "--json", *args)
    assert r.returncode == 0, r.stderr
    return sorted((row["id"], row["repo"]) for row in json.loads(r.stdout))


def test_c3_owner_alice_json_prints_only_alices_rows_as_json(owned):
    ws, api, web = owned
    r = daw_list(ws, "--owner", "alice", "--json")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert [(row["id"], row["repo"]) for row in got] == [("FEAT-1", "api")]
    assert got[0]["owner"]["who"] == "Alice A <alice@example.test>"
    assert got[0]["owner"]["expires_at"]


@pytest.mark.parametrize("who", ["Alice A", "alice a", "ALICE@example.test", "Alice"])
def test_c3_owner_matches_the_whole_name_the_email_or_its_local_part(owned, who):
    ws, api, web = owned
    assert listed(ws, "--owner", who) == [("FEAT-1", "api")]


@pytest.mark.parametrize("who", ["ana", "ali", "example.test", "Alice A <alice@example.test", ""])
def test_c3_owner_is_never_a_substring(owned, who):
    ws, api, web = owned
    assert listed(ws, "--owner", who) == []


def test_c3_mine_is_this_repositorys_user_email(owned):
    ws, api, web = owned
    git(ws, "config", "user.email", "BOB@example.test")
    assert listed(ws, "--mine") == [("FIX-3", "web")]


def test_c3_mine_with_no_email_fails_and_says_so(owned, tmp_path, monkeypatch):
    ws, api, web = owned
    bare = tmp_path / "no-identity.gitconfig"
    bare.write_text("[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(bare))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    r = daw_list(ws, "--mine")
    assert r.returncode == 2
    assert "user.email" in r.stderr and r.stdout == ""


def test_c3_phase_status_and_tier_are_exact_ignoring_case(owned):
    ws, api, web = owned
    assert listed(ws, "--phase", "code") == [("FEAT-1", "api")]
    assert listed(ws, "--phase", "COD") == []
    assert listed(ws, "--status", "PENDING") == [("FEAT-2", "web")]
    assert listed(ws, "--tier", "fix") == [("FIX-3", "web")]
    assert listed(ws, "--tier", "feature", "--phase", "verify") == \
        [("FEAT-2", "web")]


# ── C4: a part that cannot be read is unknown, with the reason ───────────────

def test_c4_a_part_with_no_sibling_clone_is_unknown_with_the_reason(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active"), ("mobile", "pending")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE")
    r = daw_list(ws, "--json")
    assert r.returncode == 0, r.stderr
    got = {row["repo"]: row for row in json.loads(r.stdout)}
    assert got["api"]["phase"] == "CODE" and got["api"]["unknown"] is None
    assert got["mobile"]["phase"] == "unknown"
    assert "no clone of mobile" in got["mobile"]["unknown"]
    text = daw_list(ws)
    assert text.returncode == 0
    assert any("mobile" in ln and "unknown" in ln and "no clone" in ln
               for ln in text.stdout.splitlines())


def test_c4_a_part_whose_origin_is_gone_is_unknown_with_the_reason(family, tmp_path):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active"), ("web", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE")
    branch(web, "feat/FEAT-1-catalog", "FEAT-1", "PLAN")
    shutil.rmtree(str(tmp_path / "origins" / "web.git"))
    got = {r["repo"]: r for r in rows(ws)}
    assert got["api"]["phase"] == "CODE"
    assert got["web"]["phase"] == "unknown"
    assert "origin of web cannot be read" in got["web"]["unknown"]


def test_c4_a_clone_with_no_origin_is_unknown(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("web", "active")])
    git(web, "remote", "remove", "origin")
    [row] = rows(ws)
    assert row["phase"] == "unknown" and "no remote `origin`" in row["unknown"]


def test_c4_two_branches_naming_the_id_are_unknown_naming_both(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    branch(api, "feat/FEAT-1-catalog", "FEAT-1", "CODE")
    branch(api, "fix/FEAT-1-again", "FEAT-1", "PLAN")
    [row] = rows(ws)
    assert row["phase"] == "unknown"
    assert "feat/FEAT-1-catalog" in row["unknown"] and "fix/FEAT-1-again" in row["unknown"]


def test_c4_a_repository_name_that_is_no_path_segment_is_refused(family, tmp_path):
    # Since #146 the record's parser refuses `api/` before `daw list` sees it,
    # so `clone_of`'s own refusal is asked directly: it is what stands between
    # a name and a directory next to this one, whoever calls it.
    ws, api, web = family
    for name in ("api/", "", ".", "..", "o/.."):
        clone, why = module().clone_of(str(ws), name)
        assert clone is None and "not a repository name" in why, name
    named(tmp_path, api, "o/api")
    assert module().clone_of(str(ws), "o/api") == (str(api), None)


def test_c4_a_record_naming_no_path_segment_is_an_unknown_row(family):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    text = daw_tickets.render({
        "id": "FEAT-2", "title": "bad", "tier": "FEATURE",
        "created-by": "Tess T <tess@example.test>", "created": "2026-01-01T00:00:00Z",
        "parts": [{"repo": "api", "depends": [], "status": "active"}]},
        "%s/FEAT-2.md" % daw_tickets.FOLDER)
    assert "| api |" in text
    raw_record(ws, "FEAT-2", text.replace("| api |", "| api/ |", 1))
    got = {r["id"]: r for r in rows(ws)}
    assert set(got) == {"FEAT-1", "FEAT-2"}
    assert got["FEAT-2"]["phase"] == "unknown"
    assert "breaks its schema" in got["FEAT-2"]["unknown"]


def test_c4_a_registry_that_cannot_be_read_exits_2(family, tmp_path):
    ws, api, web = family
    record(ws, "FEAT-1", "catalog", [("api", "active")])
    shutil.rmtree(str(tmp_path / "origins" / "ws.git"))
    r = daw_list(ws)
    assert r.returncode == 2 and "daw list:" in r.stderr and r.stdout == ""


# ── C5: --repos a,b over standalone repositories, writing nothing ────────────

def snapshot(tmp_path):
    """Every origin's refs, and every clone's branches, commits and files."""
    seen = {}
    for origin in sorted((tmp_path / "origins").iterdir()):
        seen[str(origin)] = git(origin, "for-each-ref", "--format=%(refname) %(objectname)")
    for clone in sorted((tmp_path / "work").iterdir()):
        seen[str(clone)] = (
            git(clone, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"),
            git(clone, "rev-parse", "HEAD"),
            git(clone, "status", "--porcelain", "--untracked-files=all", "--ignored"),
            git(clone, "config", "--local", "--list"))
    return seen


@pytest.fixture()
def standalone(tmp_path, env):
    """Two standalone repositories, `a` and `b`, each with its own registry."""
    a = repo(tmp_path, "a")
    b = repo(tmp_path, "b")
    record(a, "FEAT-1", "alpha", [("a", "active")])
    record(a, "FIX-2", "alpha fix", [("a", "pending")])
    record(b, "FEAT-1", "beta", [("b", "active")])
    branch(a, "feat/FEAT-1-alpha", "FEAT-1", "CODE")
    branch(b, "feat/FEAT-1-beta", "FEAT-1", "PLAN")
    return a, b


def test_c5_repos_a_b_shows_both_and_writes_nothing(standalone, tmp_path):
    a, b = standalone
    before = snapshot(tmp_path)
    r = daw_list(a, "--repos", "a,b", "--json")
    assert r.returncode == 0, r.stderr
    got = sorted((row["repo"], row["id"], row["title"], row["phase"])
                 for row in json.loads(r.stdout))
    assert got == [("a", "FEAT-1", "alpha", "CODE"), ("a", "FIX-2", "alpha fix", ""),
                   ("b", "FEAT-1", "beta", "PLAN")]
    text = daw_list(a, "--repos", "a,b")
    assert text.returncode == 0, text.stderr
    assert any("beta" in ln and "PLAN" in ln for ln in text.stdout.splitlines())
    # Only the tracking refs a fetch updates move; nothing else anywhere.
    after = snapshot(tmp_path)
    assert after == before


def test_c5_repos_takes_a_path_from_anywhere(standalone, tmp_path):
    a, b = standalone
    r = daw_list(a, "--repos", "%s,%s" % (b, a), "--json")
    assert r.returncode == 0, r.stderr
    assert sorted((row["repo"], row["phase"]) for row in json.loads(r.stdout)) == \
        [("a", ""), ("a", "CODE"), ("b", "PLAN")]


def test_c5_repos_lists_each_repositorys_own_registry_not_its_workspaces(standalone):
    a, b = standalone
    # Even a repository that names a workspace is read from its own origin.
    (b / "AGENTS.md").write_text("# b\n\n## Repo family\n\n| Field | Value |\n"
                                 "|---|---|\n| Workspace | o/a |\n")
    git(b, "add", "AGENTS.md")
    git(b, "commit", "-q", "-m", "agents")
    r = daw_list(a, "--repos", "b", "--json")
    assert r.returncode == 0, r.stderr
    assert [(row["repo"], row["title"]) for row in json.loads(r.stdout)] == [("b", "beta")]


def test_c5_an_entry_with_no_clone_is_one_unknown_row_and_the_rest_still_list(
        standalone, tmp_path):
    a, b = standalone
    r = daw_list(a, "--repos", "a,missing,o/elsewhere,b", "--json")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert sorted(row["repo"] for row in got if row["unknown"] is None) == ["a", "a", "b"]
    bad = {row["repo"]: row for row in got if row["unknown"]}
    assert set(bad) == {"missing", "o/elsewhere"}
    for row in bad.values():
        assert row["phase"] == "unknown"
        assert "clone it" in row["unknown"] and "path" in row["unknown"]


def test_c5_a_path_over_200_characters_keeps_the_remedy_and_the_paths_end(standalone, tmp_path):
    a, b = standalone
    deep = tmp_path.joinpath(*(["d" * 60] * 4), "the-missing-clone")
    assert len(str(deep)) > 200
    r = daw_list(a, "--repos", "a,%s" % deep, "--json")
    assert r.returncode == 0, r.stderr
    [row] = [row for row in json.loads(r.stdout) if row["unknown"]]
    assert row["phase"] == "unknown"
    assert row["unknown"].endswith(module()._FIX), row["unknown"]
    assert "the-missing-clone" in row["unknown"]


def test_c4_every_reason_keeps_daws_words_whole_with_a_long_name(tmp_path):
    dl = module()
    long = "x" * 300
    _, why = dl.clone_of(str(tmp_path / "root"), long + "/..")
    assert why.endswith("is not a repository name DAW can look for next to this one"), why
    deep = tmp_path.joinpath(*(["d" * 60] * 4), "root")
    _, why = dl.clone_of(str(deep), "the-missing-part")
    assert why.endswith("/the-missing-part to read it from"), why
    row = dl._unknown(dl._row("FEAT-1", {}, "r", ""), "said: " + dl._o("e" * 400 + " the end"))
    assert row["unknown"].startswith("said: ") and row["unknown"].endswith(" the end")
    assert len(row["unknown"]) < 200


@pytest.mark.parametrize("given", ["", ",", " , "])
def test_c5_repos_with_no_entry_fails_and_never_lists_this_registry(standalone, given):
    a, _ = standalone
    r = daw_list(a, "--repos", given, "--json")
    assert r.returncode == 2, r.stdout
    assert r.stdout == ""
    assert "--repos" in r.stderr and "names no repository" in r.stderr


def test_c5_an_entry_whose_registry_cannot_be_read_is_one_unknown_row(standalone, tmp_path):
    a, b = standalone
    shutil.rmtree(str(tmp_path / "origins" / "b.git"))
    r = daw_list(a, "--repos", "a,b", "--json")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert sorted(row["id"] for row in got if row["repo"] == "a") == ["FEAT-1", "FIX-2"]
    [row] = [row for row in got if row["repo"] == "b"]
    assert row["phase"] == "unknown" and row["unknown"]


# ── C6: local bare repositories only, and every rule has a fault it catches ──

RULES_108 = (
    "daw list matches a ticket's branch by a substring of its ID",
    "daw list takes a heartbeat it cannot read as orphaned",
    "daw list drops a part whose repository is missing",
    "daw list picks the first of several branches naming a ticket",
    "daw list --owner matches a substring of a name",
    "the lease ignores the clock tolerance",
    "daw list drops a part with no branch",
    "daw list drops a record that breaks its schema",
    "daw list --repos stops at an entry with no clone",
    "daw list --repos reads an entry's workspace registry, not its own",
    "daw list cuts an unknown row's reason, remedy and all, at 200 characters",
)


def test_c6_every_rule_has_a_mutation_in_the_list():
    import re
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in RULES_108 if r not in listed]
    assert not missing, "rules of #108 with no fault in scripts/mutate.py: %s" % missing


def test_c6_the_tests_use_local_bare_repositories_fakes_and_no_model_or_forge():
    import re
    with open(__file__, encoding="utf-8") as fh:
        src = fh.read()
    assert '"init", "-q", "--bare"' in src
    assert "class Clock" in src and "class Procs" in src
    assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|curl)["']""", src)
    assert not re.search(r"""(https?|ssh)://""", src.split("# ── C6")[0])
    module()
    with open(os.path.join(SCRIPTS, "daw_list.py"), encoding="utf-8") as fh:
        lst = fh.read()
    # It only reads: no push, commit, checkout or branch of its own, no forge,
    # and nothing in the environment fakes the clock.
    assert not re.search(r"""["'](push|commit|checkout|switch|branch|update-ref)["']""", lst)
    assert "import forge" not in lst and "os.environ" not in lst and "getenv(" not in lst


# ── #154: what each ticket waits on ──────────────────────────────────────────

@pytest.fixture()
def waits(tmp_path, env, monkeypatch):
    """A registry whose tickets wait on each other, and a `gh` that lists no
    merged pull request in acme/api."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import blockers_kit as kit
    from fakecli import FakeCLI
    ws, api = (named(tmp_path, repo(tmp_path, name), "acme/" + name) for name in ("ws", "api"))
    cli = FakeCLI(tmp_path, monkeypatch)
    cli.add("gh", {"pr list --repo acme/api": {"out": "[]"}})

    def add(ticket, status="active", by=(), root=ws):
        kit.record(root, ticket, parts=(("acme/api", status),), by=by)
    return ws, api, cli, add


def judged(row):
    """The row's `blocked`, or a word no test expects when it has none."""
    return row.get("blocked", "no such field")


def held(row):
    return row.get("blocked_by", [])


def test_154_c5_a_dropped_blocker_is_shown_with_the_command_that_removes_the_link(waits):
    ws, api, cli, add = waits
    add("FEAT-1", "dropped: the idea did not survive")
    add("FEAT-2", by=("FEAT-1",))
    add("FEAT-3")
    r = daw_list(ws)
    assert r.returncode == 0, r.stderr
    head = [c.strip() for c in r.stdout.splitlines()[0].split("|")]
    assert head[-2:] == ["Blocked by", "Reason"], head
    [line] = [ln for ln in r.stdout.splitlines() if ln.startswith("FEAT-2")]
    cell = line.split("|")[head.index("Blocked by")]
    assert "FEAT-1" in cell and "dropped" in cell, line
    assert "daw unblock FEAT-2 --by FEAT-1" in cell, line

    r = daw_list(ws, "--json")
    got = {row["id"]: row for row in json.loads(r.stdout)}
    [b] = held(got["FEAT-2"])
    assert judged(got["FEAT-2"]) == "blocked"
    assert (b["id"], b["state"], b["remove"]) == (
        "FEAT-1", "dropped", "daw unblock FEAT-2 --by FEAT-1"), b
    assert "dropped" in b["reason"], b
    assert judged(got["FEAT-3"]) == "clear" and held(got["FEAT-3"]) == []
    # A finished ticket waits on nothing: it is not asked about.
    assert judged(got["FEAT-1"]) is None and held(got["FEAT-1"]) == []
    assert cli.calls("gh") == [], "a dropped blocker needs no word of the forge"


def test_154_c5_the_filters_keep_what_is_blocked_and_what_waits_on_a_ticket(waits):
    ws, api, cli, add = waits
    add("FEAT-1")
    add("FEAT-2", by=("FEAT-1",))
    add("FEAT-3", by=("FEAT-2", "FEAT-1"))
    add("FEAT-4", by=("FEAT-99",))                   # refused: no such ticket

    def ids(*args):
        r = daw_list(ws, *args, "--json")
        assert r.returncode == 0, r.stderr
        return [row["id"] for row in json.loads(r.stdout)]
    assert ids("--blocked") == ["FEAT-2", "FEAT-3", "FEAT-4"]
    assert ids("--blocked-by", "feat-1") == ["FEAT-2", "FEAT-3"]
    assert ids("--blocked-by", "FEAT-2") == ["FEAT-3"]
    assert ids("--blocked-by", "FEAT-9") == [], "FEAT-99 is not FEAT-9"
    # Each pull request is asked about once for the whole list.
    r = daw_list(ws, "--blocked")
    assert "FEAT-4" in r.stdout and "refused" in r.stdout and "FEAT-99" in r.stdout, r.stdout


def test_154_c5_a_blocker_that_no_longer_blocks_is_not_a_filters_answer(waits):
    ws, api, cli, add = waits
    add("FEAT-1")
    add("FEAT-2", by=("FEAT-1",))
    cli.add("gh", {"pr list --repo acme/api": {"out": json.dumps(
        [{"number": 4, "headRefName": "feat/FEAT-1-x", "state": "MERGED"}])}})
    r = daw_list(ws, "--json")
    [row] = [row for row in json.loads(r.stdout) if row["id"] == "FEAT-2"]
    assert judged(row) == "clear" and [b["state"] for b in held(row)] == ["clear"], row
    assert json.loads(daw_list(ws, "--blocked", "--json").stdout) == []
    assert json.loads(daw_list(ws, "--blocked-by", "FEAT-1", "--json").stdout) == []


def test_154_c5_a_forge_that_fails_is_asked_once_and_every_ticket_says_unknown(waits):
    ws, api, cli, add = waits
    cli.add("gh", {"pr list": {"rc": 1, "err": "error connecting to api.github.com\n"}})
    for n in (1, 2, 3):
        add("FEAT-%d" % n)
        add("FEAT-1%d" % n, by=("FEAT-%d" % n,))
    r = daw_list(ws)
    assert r.returncode == 0, r.stderr
    said = [ln for ln in r.stdout.splitlines() if "error connecting" in ln]
    assert len(said) == 3 and all("unknown" in ln for ln in said), r.stdout
    assert len(cli.calls("gh")) == 1, cli.calls("gh")


def test_154_c5_a_ticket_whose_links_cannot_be_read_says_why(waits):
    ws, api, cli, add = waits
    add("FEAT-1", by=("FEAT-2",))
    add("FEAT-2", by=("FEAT-1",))
    r = daw_list(ws, "--json")
    rows_ = json.loads(r.stdout)
    assert [judged(row) for row in rows_] == ["refused", "refused"], rows_
    [cycle] = [b for b in held(rows_[0]) if b["id"] is None]
    assert "FEAT-1 -> FEAT-2 -> FEAT-1" in cycle["reason"], cycle
    assert "FEAT-1 -> FEAT-2 -> FEAT-1" in daw_list(ws).stdout


def test_154_c5_repos_reads_each_registrys_own_links(waits, tmp_path):
    ws, api, cli, add = waits
    solo = repo(tmp_path, "solo")
    add("FEAT-1", "dropped: no")
    add("FEAT-2", by=("FEAT-1",))
    add("FEAT-1", root=solo)
    add("FEAT-2", root=solo)
    r = daw_list(ws, "--repos", "ws,solo", "--json")
    assert r.returncode == 0, r.stderr
    assert [judged(row) for row in json.loads(r.stdout)] == [None, "blocked", "clear", "clear"]


def test_154_c5_repos_asks_each_repositorys_own_issues(waits):
    ws, api, cli, add = waits
    import blockers_kit as kit
    (ws / ".daw").mkdir()
    (ws / ".daw" / "config.yml").write_text("version: 2\ntickets:\n  id-source: issue\n")
    git(ws, "add", "-A")
    git(ws, "commit", "-q", "-m", "config")
    git(ws, "push", "-q", "origin", "main")
    # A record in api's own registry, and then api joins ws's family.
    kit.record(api, "FEAT-5", issue="https://github.com/acme/api/issues/5")
    (api / "AGENTS.md").write_text("# api\n\n## Repo family\n\n| Field | Value |\n"
                                   "|---|---|\n| Workspace | acme/ws |\n")
    git(api, "add", "AGENTS.md")
    git(api, "commit", "-q", "-m", "agents")
    cli.add("gh", {"api repos/{owner}/{repo}/issues/5/dependencies/blocked_by?per_page=100":
                   {"out": "[]"}})
    r = daw_list(ws, "--repos", "api", "--json")
    assert [judged(row) for row in json.loads(r.stdout)] == ["clear"], r.stdout + r.stderr
    where = [d for c, d in zip(cli.calls("gh"), cli.cwds("gh")) if "dependencies" in c[-1]]
    assert where == [os.path.realpath(str(api))], where
