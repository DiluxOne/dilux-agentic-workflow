"""#106: tickets are born in the registry, `daw new`.

Every test runs on local bare repositories (the registry's remote is a bare
`origin`), a fake forge for gh and az (tests/fakecli.py), and no model. The
record lives at `daw/tickets/<ID>.md` on the branch `daw/tickets`, which
`daw new` writes with git's plumbing and pushes without force.
"""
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

import family_kit  # noqa: E402
from fakecli import FakeCLI  # noqa: E402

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


def clone(tmp_path, origin, name, id_source=None):
    """A committed clone of `origin`; `id_source` writes `.daw/config.yml`."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# project\n")
    if id_source:
        (repo / ".daw").mkdir()
        (repo / ".daw" / "config.yml").write_text(
            "version: 2\ntickets:\n  id-source: %s\n" % id_source)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    if not git(origin, "rev-parse", "--verify", "--quiet", "refs/heads/main", check=False):
        git(repo, "push", "-q", "origin", "main")
    return repo


def daw_new(repo, *args):
    return subprocess.run([sys.executable, DAW, "new", *args], capture_output=True, text=True,
                          cwd=str(repo))


def records(origin):
    """The record files on the registry branch of `origin`."""
    out = git(origin, "ls-tree", "-r", "--name-only", BRANCH, check=False)
    return sorted(p for p in out.splitlines() if p.endswith(".md") and "README" not in p)


def record_text(origin, ticket):
    return git(origin, "show", "%s:daw/tickets/%s.md" % (BRANCH, ticket))


# ── C1: an empty registry, `counter`: FEAT-001, one part row ─────────────────

def test_c1_counter_on_an_empty_registry_writes_feat_001(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project", id_source="counter")
    head = git(repo, "rev-parse", "HEAD")

    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 0, r.stderr
    assert "FEAT-001" in r.stdout

    assert records(origin) == ["daw/tickets/FEAT-001.md"]
    text = record_text(origin, "FEAT-001")
    lines = text.splitlines()
    assert lines[0] == "# FEAT-001: x"
    assert "- Tier: FEAT" in lines
    assert "- Created by: Tess T <tess@example.test>" in lines
    assert any(l.startswith("- Created: ") for l in lines)
    assert not any(l.startswith("- Issue:") for l in lines)
    assert "| Repo | Depends on | Status |" in lines
    rows = [l for l in lines if l.startswith("| ") and "Repo" not in l]
    assert rows == ["| project | - | active |"]
    # The commit is the person's own, and the checkout was never touched.
    author = git(origin, "log", "-1", "--format=%an <%ae>", BRANCH)
    assert author == "Tess T <tess@example.test>"
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(repo, "status", "--porcelain") == ""
    # The record reads back through the one reader.
    import daw_tickets
    rec = daw_tickets.parse(text, "FEAT-001.md")
    assert rec["id"] == "FEAT-001" and rec["tier"] == "FEAT"
    assert rec["parts"] == [{"repo": "project", "depends": [], "status": "active"}]
    # The registry is never merged into main.
    assert records_on(origin, "refs/heads/main") == []


def records_on(origin, ref):
    out = git(origin, "ls-tree", "-r", "--name-only", ref, check=False)
    return [p for p in out.splitlines() if p.startswith("daw/tickets/")]


def test_c1_the_next_counter_is_the_highest_plus_one(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")         # no file: counter is the default
    for _ in range(2):
        assert daw_new(repo, "--type", "FEAT", "--title", "x").returncode == 0
    r = daw_new(repo, "--tier", "BUG", "--title", "a fix")
    assert r.returncode == 0, r.stderr
    r = daw_new(repo, "--type", "BUG", "--title", "another fix")
    assert r.returncode == 0, r.stderr
    assert records(origin) == ["daw/tickets/FEAT-001.md", "daw/tickets/FEAT-002.md",
                               "daw/tickets/FIX-001.md", "daw/tickets/FIX-002.md"]


def test_c1_the_number_keeps_its_digits_past_999(tmp_path, env):
    import daw_tickets
    assert daw_tickets.next_id("FEAT", []) == "FEAT-001"
    assert daw_tickets.next_id("FEAT", ["FEAT-999.md", "FIX-1200.md"]) == "FEAT-1000"
    assert daw_tickets.next_id("FEAT", ["FEAT-1000.md", "FEAT-7.md"]) == "FEAT-1001"


def test_c1_free_takes_no_id_and_a_bad_title_is_refused(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    r = daw_new(repo, "--tier", "FREE", "--title", "x")
    assert r.returncode != 0 and "FREE" in r.stderr
    for title in ("a | b", "-x", ""):
        r = daw_new(repo, "--type", "FEAT", "--title", title)
        assert r.returncode != 0, title
    r = daw_new(repo, "--type", "FEAT", "--title", "two\nlines")
    assert r.returncode != 0
    assert records(origin) == []


# ── C2: two clones at the same time get two IDs ──────────────────────────────

def race_hook(repo, script, times=1):
    """A `pre-push` hook in `repo` that runs `script` (shell) on its first
    `times` pushes: the remote's tip moves between the advertisement and the
    push, deterministically."""
    hook = repo / ".git" / "hooks" / "pre-push"
    count = repo / ".git" / "race-count"
    hook.write_text("#!/bin/sh\nn=$(cat %s 2>/dev/null || echo 0)\n"
                    "if [ \"$n\" -lt %d ]; then echo $((n+1)) > %s\n%s\nfi\nexit 0\n"
                    % (count, times, count, script))
    hook.chmod(0o755)
    return count


def test_c2_two_clones_racing_get_two_ids(tmp_path, env):
    origin = make_origin(tmp_path)
    a = clone(tmp_path, origin, "a", id_source="counter")
    b = tmp_path / "b"
    git(tmp_path, "clone", "-q", str(origin), str(b))
    assert daw_new(b, "--type", "FEAT", "--title", "first").returncode == 0
    race_hook(a, "%s %s new --repo %s --type FEAT --title 'from b' >/dev/null 2>&1"
              % (sys.executable, DAW, b))

    r = daw_new(a, "--type", "FEAT", "--title", "from a")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-003"
    assert records(origin) == ["daw/tickets/FEAT-001.md", "daw/tickets/FEAT-002.md",
                               "daw/tickets/FEAT-003.md"]
    assert record_text(origin, "FEAT-002").splitlines()[0] == "# FEAT-002: from b"
    assert record_text(origin, "FEAT-003").splitlines()[0] == "# FEAT-003: from a"
    # Never forced: every record commit sits on the one before it.
    log = git(origin, "log", "--format=%s", BRANCH).splitlines()
    assert log[:3] == ["daw: FEAT-003 from a", "daw: FEAT-002 from b", "daw: FEAT-001 first"]


def test_c2_a_tip_that_moved_after_the_fetch_is_never_overwritten(tmp_path, env):
    """Another clone pushes between `daw new`'s fetch and its push: the push
    is refused ("fetch first") and rebuilt on the new tip. A forced push would
    land, and take the other clone's commit with it."""
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "checkout", "-q", "--orphan", "daw/tickets")
    git(other, "rm", "-rq", "--cached", ".")
    git(other, "commit", "-q", "--allow-empty", "-m", "registry")
    git(other, "push", "-q", "origin", "daw/tickets")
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

    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 0, r.stderr
    assert count.is_file()
    log = git(origin, "log", "--format=%s", BRANCH).splitlines()
    assert log == ["daw: FEAT-001 x", "moved under it", "registry"]


def test_c2_a_refusal_that_is_not_a_race_fails_at_once(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    assert daw_new(repo, "--type", "FEAT", "--title", "first").returncode == 0
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'no records today' >&2\nexit 1\n")
    hook.chmod(0o755)
    calls = race_hook(repo, "true", times=100)
    r = daw_new(repo, "--type", "FEAT", "--title", "second")
    assert r.returncode == 2
    assert "refused" in r.stderr and "no ID was allocated" in r.stderr
    assert calls.read_text().strip() == "1"           # one attempt: a retry changes nothing
    assert records(origin) == ["daw/tickets/FEAT-001.md"]


# ── C3: `issue`: the forge opens 123, the record is FEAT-123 with its link ────

GH_URL = "git@github.com:o/project.git"
AZ_URL = "git@ssh.dev.azure.com:v3/o/p/project"
AZ_ITEM = {"id": 123, "_links": {"html": {"href": "https://dev.azure.com/o/p/_workitems/edit/123"}}}


def forge_origin(tmp_path, monkeypatch, url):
    """A bare repository the forge-shaped `url` reaches through a fake `ssh`:
    the remote parses as GitHub or Azure DevOps, and is a local directory."""
    hosts = tmp_path / "hosts"
    path = url.split(":", 1)[1]
    origin = hosts / path
    origin.parent.mkdir(parents=True, exist_ok=True)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    ssh = tmp_path / "fake-ssh"
    ssh.write_text('#!/bin/sh\nfor last; do :; done\ncd %s && exec sh -c "$last"\n' % hosts)
    ssh.chmod(0o755)
    monkeypatch.setenv("GIT_SSH_COMMAND", str(ssh))
    return origin


def gh_issue(number, url, kind=None):
    """What gh answers of the issue `number` at `url`, whose type is `kind`."""
    host, _, path = url.split("://")[1].partition("/")
    return {"issue view %d" % number: {"out": json.dumps({"number": number, "url": url})},
            "api --hostname %s repos/%s" % (host, path): {"out": json.dumps(
                {"number": number, "html_url": url, "type": kind and {"id": 1, "name": kind}})}}


def issue_repo(tmp_path, monkeypatch, url):
    origin = forge_origin(tmp_path, monkeypatch, url)
    repo = clone(tmp_path, origin, "project", id_source="issue")
    git(repo, "remote", "set-url", "origin", url)
    return origin, repo


@pytest.mark.parametrize("provider", ("gh", "az"))
def test_c3_issue_source_takes_the_forges_number_and_link(tmp_path, env, monkeypatch, provider):
    fake = FakeCLI(tmp_path, monkeypatch)
    if provider == "gh":
        origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
        fake.add("gh", {"issue create": {"out": "https://github.com/o/project/issues/123\n"}})
        link = "https://github.com/o/project/issues/123"
    else:
        origin, repo = issue_repo(tmp_path, monkeypatch, AZ_URL)
        fake.add("az", {"boards work-item create": {"out": json.dumps(AZ_ITEM)}})
        link = "https://dev.azure.com/o/p/_workitems/edit/123"

    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-123"
    assert records(origin) == ["daw/tickets/FEAT-123.md"]
    text = record_text(origin, "FEAT-123")
    assert text.splitlines()[0] == "# FEAT-123: x"
    assert "- Issue: %s" % link in text.splitlines()
    assert "| project | - | active |" in text.splitlines()

    calls = fake.calls(provider)
    assert len(calls) == 1
    if provider == "gh":
        assert calls[0][:4] == ["issue", "create", "--title", "x"]
    else:
        assert calls[0][:5] == ["boards", "work-item", "create", "--title", "x"]
        assert calls[0][calls[0].index("--type") + 1] == "Task"
        assert calls[0][calls[0].index("--org") + 1] == "https://dev.azure.com/o"
        assert calls[0][calls[0].index("--project") + 1] == "p"


def test_c3_an_answer_that_is_not_an_issue_allocates_nothing(tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    fake.add("gh", {"issue create": {"out": "created, probably\n"}})
    r = daw_new(repo, "--type", "BUG", "--title", "x")
    assert r.returncode == 2 and "not an issue" in r.stderr
    assert records(origin) == []


# ── C4: origin or the forge cannot be reached: nothing is allocated ──────────

def local_refs(repo):
    return git(repo, "for-each-ref", "--format=%(refname)").splitlines()


@pytest.mark.parametrize("source", ["counter", "issue"])
def test_c4_an_unreachable_origin_allocates_nothing(tmp_path, env, monkeypatch, source):
    fake = FakeCLI(tmp_path, monkeypatch)
    fake.add("gh", {"issue create": {"out": "https://github.com/o/project/issues/1\n"}})
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project", id_source=source)
    git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))

    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 2
    assert "cannot be reached" in r.stderr and "gone.git" in r.stderr
    assert not any("daw/tickets" in ref for ref in local_refs(repo))
    assert records(origin) == []
    assert fake.calls("gh") == []                  # no issue opened for a record with nowhere to go
    assert "FEAT-" not in r.stdout


@pytest.mark.parametrize("provider", ("gh", "az"))
def test_c4_an_unreachable_forge_allocates_nothing(tmp_path, env, monkeypatch, provider):
    fake = FakeCLI(tmp_path, monkeypatch)
    url = GH_URL if provider == "gh" else AZ_URL
    origin, repo = issue_repo(tmp_path, monkeypatch, url)
    fake.add(provider, {"issue create": {"err": "error connecting to api.github.com\n", "rc": 1},
                        "boards work-item create": {"err": "Failed to establish a connection\n",
                                                    "rc": 1}})
    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 2
    assert "could not open the issue" in r.stderr and "no ID was allocated" in r.stderr
    assert ("error connecting" in r.stderr) if provider == "gh" else ("az:" in r.stderr)
    assert records(origin) == []
    assert "FEAT-" not in r.stdout


# ── C5: an issue opened whose record could not be pushed is named, and reused ─

def test_c5_five_rejections_name_the_issue_and_issue_n_reuses_it(tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    issue = "https://github.com/o/project/issues/123"
    fake.add("gh", dict(gh_issue(123, issue), **{"issue create": {"out": issue + "\n"}}))
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    # Another writer holds the registry, and moves its tip under each push.
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "checkout", "-q", "--orphan", "daw/tickets")
    git(other, "rm", "-rq", "--cached", ".")
    git(other, "commit", "-q", "--allow-empty", "-m", "registry")
    git(other, "push", "-q", "origin", "daw/tickets")
    count = race_hook(repo, "git -C %s commit -q --allow-empty -m moved && "
                            "git -C %s push -q origin daw/tickets" % (other, other), times=5)

    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 2
    assert count.read_text().strip() == "5"                 # five attempts, then it stops
    assert "#123" in r.stderr and issue in r.stderr
    assert "--issue 123" in r.stderr
    assert records(origin) == []

    r = daw_new(repo, "--type", "FEAT", "--title", "x", "--issue", "123")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-123"
    assert records(origin) == ["daw/tickets/FEAT-123.md"]
    assert "- Issue: %s" % issue in record_text(origin, "FEAT-123").splitlines()
    verbs = [c[:2] for c in fake.calls("gh")]
    # No second issue opened: the one there is read, and then its type.
    assert verbs == [["issue", "create"], ["issue", "view"], ["api", "--hostname"]]

    # The same issue twice is one record: the second is refused.
    r = daw_new(repo, "--type", "FEAT", "--title", "x", "--issue", "123")
    assert r.returncode == 2 and "already has a record" in r.stderr


def test_c5_issue_n_with_another_tier_is_refused_when_the_issue_has_a_ticket(
        tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    issue = "https://github.com/o/project/issues/123"
    fake.add("gh", gh_issue(123, issue))
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    r = daw_new(repo, "--type", "FEAT", "--title", "x", "--issue", "123")
    assert r.returncode == 0, r.stderr
    for tier in ("BUG", "TASK"):
        r = daw_new(repo, "--type", tier, "--title", "x", "--issue", "123")
        assert r.returncode == 2, tier
        assert "issue 123 already has a record" in r.stderr and "FEAT-123.md" in r.stderr
    assert records(origin) == ["daw/tickets/FEAT-123.md"]


def test_c5_a_collision_after_the_issue_opened_names_it_and_the_remedy(
        tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    issue = "https://github.com/o/project/issues/123"
    fake.add("gh", {"issue create": {"out": issue + "\n"}})
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    push_raw(repo, {"daw/tickets/FIX-123.md": GOOD.replace("FEAT-001", "FIX-123")
                    .replace("Tier: FEATURE", "Tier: FIX")})
    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 2
    assert "#123" in r.stderr and issue in r.stderr and "FIX-123.md" in r.stderr
    assert "--issue 123" in r.stderr
    assert records(origin) == ["daw/tickets/FIX-123.md"]


def test_c5_a_record_given_to_the_issue_during_the_retries_names_it_and_the_remedy(
        tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    issue = "https://github.com/o/project/issues/123"
    fake.add("gh", {"issue create": {"out": issue + "\n"}})
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    # The registry exists; on the record's first push, another clone records
    # the same issue under FIX.
    import daw_tickets as dt
    dt.ensure(str(repo), *dt.registry(str(repo)))
    other = clone(tmp_path, origin, "other")
    fix = GOOD.replace("FEAT-001", "FIX-123").replace("Tier: FEATURE", "Tier: FIX")
    script = tmp_path / "other.py"
    script.write_text(
        "import sys; sys.path.insert(0, %r)\n"
        "import daw_tickets as dt\n"
        "remote, ref = dt.registry(%r)\n"
        "tip = dt.ensure(%r, remote, ref)\n"
        "assert dt._push(%r, remote, dt._commit(%r, tip, {'daw/tickets/FIX-123.md': %r}, 'x')) "
        "is None\n"
        % (str(SCRIPTS), str(other), str(other), str(other), str(other), fix))
    race_hook(repo, "%s %s >%s 2>&1" % (sys.executable, script, tmp_path / "other.log"))
    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 2, r.stderr + (tmp_path / "other.log").read_text()
    assert "FIX-123 was given a record by someone else" in r.stderr
    assert "#123" in r.stderr and issue in r.stderr and "--issue 123" in r.stderr
    assert records(origin) == ["daw/tickets/FIX-123.md"]


def test_c5_a_fetch_that_fails_on_the_retry_names_the_issue_and_the_remedy(
        tmp_path, env, monkeypatch):
    """The push loses a race, and the network drops before the fetch that
    would rebuild it: the issue exists, so the error names it and --issue."""
    fake = FakeCLI(tmp_path, monkeypatch)
    issue = "https://github.com/o/project/issues/123"
    fake.add("gh", {"issue create": {"out": issue + "\n"}})
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "checkout", "-q", "--orphan", "daw/tickets")
    git(other, "rm", "-rq", "--cached", ".")
    git(other, "commit", "-q", "--allow-empty", "-m", "registry")
    git(other, "push", "-q", "origin", "daw/tickets")
    ssh = tmp_path / "fake-ssh"
    # The tip moves under the push, then every later connection fails.
    race_hook(repo, "git -C %s commit -q --allow-empty -m moved && "
                    "git -C %s push -q origin daw/tickets && "
                    "printf '#!/bin/sh\\necho network down >&2\\nexit 255\\n' > %s"
              % (other, other, ssh))
    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 2
    assert "network down" in ssh.read_text()
    assert "#123" in r.stderr and issue in r.stderr and "--issue 123" in r.stderr
    assert records(origin) == []
    assert [c[:2] for c in fake.calls("gh")] == [["issue", "create"]]


def test_c5_a_missing_git_identity_fails_before_any_issue_opens(tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    fake.add("gh", {"issue create": {"out": "https://github.com/o/project/issues/123\n"}})
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    import daw_tickets as dt
    dt.ensure(str(repo), *dt.registry(str(repo)))  # the registry exists: only the record is left
    bare = tmp_path / "no-identity.gitconfig"
    bare.write_text("[user]\n\tuseConfigOnly = true\n[commit]\n\tgpgsign = false\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(bare))
    for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(var, raising=False)
    r = daw_new(repo, "--type", "FEAT", "--title", "x")
    assert r.returncode == 2
    assert "no identity" in r.stderr
    assert fake.calls("gh") == []                  # no issue left behind without a record
    assert records(origin) == []


def test_c5_issue_takes_digits_only(tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    fake.add("gh", {})
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    for bad in ("-1", "12a", "0", "１２"):
        r = daw_new(repo, "--type", "BUG", "--title", "x", "--issue", bad)
        assert r.returncode == 2, bad
    assert fake.calls("gh") == []


# ── C8: a record whose table breaks the schema is refused, naming the line ───

GOOD = ("# FEAT-001: x\n\n- Tier: FEAT\n- Created by: t <t@t>\n- Created: 2026-01-01T00:00:00Z\n"
        "\n| Repo | Depends on | Status |\n|------|------------|--------|\n"
        "| project | - | active |\n")


def push_raw(repo, files):
    import daw_tickets as dt
    remote, ref = dt.registry(str(repo))
    tip = dt.ensure(str(repo), remote, ref)
    sha = dt._commit(str(repo), tip, files, "raw")
    assert dt._push(str(repo), remote, sha) is None
    dt.fetch(str(repo), remote, ref)


def test_c8_a_corrupted_record_is_named_and_skipped_by_daw_new_and_refused_by_the_reader(
        tmp_path, env):
    import daw_tickets
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    bad = GOOD.replace("| project | - | active |", "| project | - | finished |")
    push_raw(repo, {"daw/tickets/FEAT-001.md": bad})

    with pytest.raises(daw_tickets.Invalid) as exc:
        daw_tickets.load(str(repo), "FEAT-001")
    assert "daw/tickets/FEAT-001.md:9" in str(exc.value) and "finished" in str(exc.value)

    # One broken record blocks nobody: daw new names it, skips it, and its ID
    # stays taken.
    r = daw_new(repo, "--type", "FEAT", "--title", "y")
    assert r.returncode == 0, r.stderr
    assert "skipped" in r.stderr and "daw/tickets/FEAT-001.md:9" in r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-002"
    assert records(origin) == ["daw/tickets/FEAT-001.md", "daw/tickets/FEAT-002.md"]
    assert record_text(origin, "FEAT-001") == bad.strip()        # left as it was


@pytest.mark.parametrize("old,new,line", [
    ("| project | - | active |", "| project | - |", 9),                       # a missing cell
    ("| project | - | active |", "| project | web | active |", 9),             # no such repo
    ("| project | - | active |", "| project | - | dropped: |", 9),            # no reason
    ("| project | - | active |\n", "| project | - | active |\n| project | - | done |\n", 10),
    ("|------|------------|--------|", "| -- | -- | -- |", 8),                  # no separator
    ("| Repo | Depends on | Status |", "| Repo | Status |", 7),               # wrong head
    ("- Tier: FEAT", "- Tier: FREE", None),                               # not a tier
    ("- Tier: FEAT", "- Tier: BUG", 1),                                   # FEAT is not FIX
    ("- Created: 2026-01-01T00:00:00Z", "- Created: yesterday", None),
    ("- Tier: FEAT\n", "- Tier: FEAT\n- Owner: me\n", 4),               # no such field
    ("# FEAT-001: x", "# FEAT-001 x", 1),
])
def test_c8_the_reader_refuses_each_break(old, new, line):
    import daw_tickets
    assert daw_tickets.parse(GOOD, "r.md")["parts"][0]["status"] == "active"
    text = GOOD.replace(old, new)
    assert text != GOOD
    with pytest.raises(daw_tickets.Invalid) as exc:
        daw_tickets.parse(text, "r.md")
    if line:
        assert "r.md:%d" % line in str(exc.value), str(exc.value)


def test_c8_render_refuses_what_parse_would_refuse():
    import daw_tickets
    rec = daw_tickets.parse(GOOD, "r.md")
    assert daw_tickets.render(rec, "r.md") == GOOD
    rec["parts"][0]["status"] = "finished"
    with pytest.raises(daw_tickets.Invalid):
        daw_tickets.render(rec, "r.md")
    rec = daw_tickets.parse(GOOD, "r.md")
    rec["tier"] = "FREE"
    with pytest.raises(daw_tickets.Invalid):
        daw_tickets.render(rec, "r.md")
    two = GOOD.replace("| project | - | active |",
                       "| project | - | active |\n| web | project | pending |")
    parts = daw_tickets.parse(two, "r.md")["parts"]
    assert parts[1] == {"repo": "web", "depends": ["project"], "status": "pending"}


# ── C9: a standalone repository keeps its registry in itself ─────────────────

def test_c9_a_standalone_repository_holds_its_own_registry(tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    fake.add("gh", {})
    # A workspace clone sits next to it, and is none of its business.
    ws_origin = make_origin(tmp_path, "ws")
    clone(tmp_path, ws_origin, "ws")
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    (repo / "AGENTS.md").write_text("# project\n\nNo family here.\n")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-q", "-m", "agents")

    r = daw_new(repo, "--type", "BUG", "--title", "a bug")
    assert r.returncode == 0, r.stderr
    assert records(origin) == ["daw/tickets/FIX-001.md"]
    assert git(ws_origin, "for-each-ref", "refs/heads/daw") == ""
    assert git(repo, "rev-parse", "refs/remotes/origin/daw/tickets") == \
        git(origin, "rev-parse", BRANCH)
    assert fake.calls("gh") == []


def test_c9_a_family_member_writes_to_its_workspace(tmp_path, env, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch)
    fake.add("gh", {})                       # the forge does not answer: the clone does
    ws_origin = make_origin(tmp_path, "ws")
    family_kit.repoint(clone(tmp_path, ws_origin, "ws"), "o/ws", ws_origin)
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    (repo / "AGENTS.md").write_text("# project\n\n## Repo family\n\n| Field | Value |\n"
                                    "|---|---|\n| Workspace | o/ws |\n")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-q", "-m", "agents")

    r = daw_new(repo, "--type", "FEAT", "--title", "across repos")
    assert r.returncode == 0, r.stderr
    assert records(ws_origin) == ["daw/tickets/FEAT-001.md"]
    assert git(origin, "for-each-ref", "refs/heads/daw") == ""
    assert "| project | - | active |" in record_text(ws_origin, "FEAT-001").splitlines()


def family_member(tmp_path, origin_name, name):
    origin = make_origin(tmp_path, origin_name)
    repo = clone(tmp_path, origin, name)
    (repo / "AGENTS.md").write_text("# %s\n\n## Repo family\n\n| Field | Value |\n"
                                    "|---|---|\n| Workspace | o/ws |\n" % name)
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-q", "-m", "agents")
    return repo


def test_c9_a_familys_issues_are_the_workspaces_so_members_never_share_a_number(
        tmp_path, env, monkeypatch):
    # Issue numbers are per repository: a member's issue #5 and its sibling's
    # #5 would both be FEAT-5. Under `issue` a family opens and reads its
    # issues in the workspace, so one numbering serves every member.
    fake = FakeCLI(tmp_path, monkeypatch)
    ws_origin = make_origin(tmp_path, "ws")
    ws = clone(tmp_path, ws_origin, "ws", id_source="issue")
    family_kit.repoint(ws, "o/ws", ws_origin)
    project = family_member(tmp_path, "project", "project")
    web = family_member(tmp_path, "web", "web")

    fake.add("gh", {"issue create": {"out": "https://github.com/o/ws/issues/5\n"}})
    r = daw_new(project, "--type", "FEAT", "--title", "first")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-5"

    fake.add("gh", dict(gh_issue(5, "https://github.com/o/ws/issues/5"),
                        **{"issue create": {"out": "https://github.com/o/ws/issues/6\n"}}))
    r = daw_new(web, "--type", "FEAT", "--title", "second")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-6"
    assert "| web | - | active |" in record_text(ws_origin, "FEAT-6").splitlines()

    r = daw_new(web, "--type", "BUG", "--title", "again", "--issue", "5")
    assert r.returncode == 2 and "FEAT-5" in r.stderr, r.stderr

    assert records(ws_origin) == ["daw/tickets/FEAT-5.md", "daw/tickets/FEAT-6.md"]
    assert [c[:2] for c in fake.calls("gh") if c[:1] == ["issue"]] == \
        [["issue", "create"], ["issue", "create"], ["issue", "view"]]
    issue_cwds = [d for c, d in zip(fake.calls("gh"), fake.cwds("gh")) if c[:1] == ["issue"]]
    assert issue_cwds == [os.path.realpath(ws)] * 3


# ── C10: no model, no real forge: fakes on PATH, local bare remotes ──────────

def _tools(tmp_path):
    """A directory holding only git, its transport helpers, sh and python3."""
    import shutil
    tools = tmp_path / "tools"
    tools.mkdir()
    exec_path = subprocess.run(["git", "--exec-path"], capture_output=True,
                               text=True).stdout.strip()
    for name, src in (("git", shutil.which("git")), ("sh", shutil.which("sh")),
                      ("python3", sys.executable),
                      ("git-upload-pack", os.path.join(exec_path, "git-upload-pack")),
                      ("git-receive-pack", os.path.join(exec_path, "git-receive-pack"))):
        assert src and os.path.exists(src), name
        os.symlink(src, str(tools / name))
    return tools


@pytest.mark.parametrize("provider", ("gh", "az"))
def test_c10_daw_new_reaches_no_model_and_no_real_forge(tmp_path, env, monkeypatch, provider):
    import shutil
    for key in list(os.environ):
        if key.startswith(("ANTHROPIC", "CLAUDE", "OPENAI", "OPENCODE")):
            monkeypatch.delenv(key)
    fake = FakeCLI(tmp_path, monkeypatch)
    fake.add("gh", {"issue create": {"out": "https://github.com/o/project/issues/123\n"}})
    fake.add("az", {"boards work-item create": {"out": json.dumps(AZ_ITEM)}})
    tools = _tools(tmp_path)
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL if provider == "gh" else AZ_URL)
    path = fake.bin + os.pathsep + str(tools)
    monkeypatch.setenv("PATH", path)
    # The only gh and az are the fakes; there is no model CLI at all.
    assert shutil.which("gh", path=path) == os.path.join(fake.bin, "gh")
    assert shutil.which("az", path=path) == os.path.join(fake.bin, "az")
    for cli in ("claude", "opencode", "codex", "gemini", "curl", "ssh"):
        assert shutil.which(cli, path=path) is None, cli
    # The remote is a local bare repository, reached through the fake ssh.
    assert (origin / "HEAD").is_file() and git(origin, "rev-parse", "--is-bare-repository") \
        == "true"

    r = subprocess.run([sys.executable, DAW, "new", "--type", "FEAT", "--title", "x"],
                       capture_output=True, text=True, cwd=str(repo),
                       env=dict(os.environ, PATH=path))
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-123"
    assert records(origin) == ["daw/tickets/FEAT-123.md"]
    assert len(fake.calls(provider)) == 1
    other = "az" if provider == "gh" else "gh"
    assert fake.calls(other) == []


# ── The setup: /daw-init creates the registry and prints its protection ──────

INIT = os.path.join(SCRIPTS, "daw_init.py")


def test_daw_init_creates_the_registry_once_and_prints_its_protection(tmp_path, env,
                                                                      monkeypatch):
    origin, repo = forge_origin(tmp_path, monkeypatch, GH_URL), None
    repo = clone(tmp_path, origin, "project")
    git(repo, "remote", "set-url", "origin", GH_URL)
    r = subprocess.run([sys.executable, INIT, "--repo", str(repo), "--registry"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Created the ticket registry" in r.stdout
    assert "Block force pushes" in r.stdout and "Restrict deletions" in r.stdout
    assert "Force push (rewrite history" not in r.stdout          # GitHub's, not Azure's
    readme = git(origin, "show", "%s:daw/tickets/README.md" % BRANCH)
    assert "never merged" in readme
    assert git(origin, "rev-list", "--count", BRANCH) == "1"     # an orphan commit
    assert git(origin, "merge-base", "main", BRANCH, check=False) == ""
    r = subprocess.run([sys.executable, INIT, "--repo", str(repo), "--registry"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "already there" in r.stdout
    assert git(origin, "rev-list", "--count", BRANCH) == "1"


def test_daw_init_prints_azures_protection(tmp_path, env, monkeypatch):
    origin = forge_origin(tmp_path, monkeypatch, AZ_URL)
    repo = clone(tmp_path, origin, "project")
    git(repo, "remote", "set-url", "origin", AZ_URL)
    r = subprocess.run([sys.executable, INIT, "--repo", str(repo), "--registry"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Force push (rewrite history and delete branches)" in r.stdout
    assert "Deny" in r.stdout and "Block force pushes" not in r.stdout


def test_daw_init_says_why_when_origin_is_down(tmp_path, env):
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    git(repo, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    r = subprocess.run([sys.executable, INIT, "--repo", str(repo), "--registry"],
                       capture_output=True, text=True)
    assert r.returncode == 1 and "cannot be reached" in r.stderr


def test_c8_a_record_whose_file_names_another_id_is_refused(tmp_path, env):
    import daw_tickets
    origin = make_origin(tmp_path)
    repo = clone(tmp_path, origin, "project")
    push_raw(repo, {"daw/tickets/FEAT-002.md": GOOD})
    tip = git(repo, "rev-parse", "refs/remotes/origin/daw/tickets")
    with pytest.raises(daw_tickets.Invalid) as exc:
        daw_tickets.load_all(str(repo), tip)
    assert "FEAT-002.md:1" in str(exc.value)
    r = daw_new(repo, "--type", "FEAT", "--title", "y")
    assert r.returncode == 0 and "FEAT-002.md:1" in r.stderr
    assert r.stdout.splitlines()[0] == "FEAT-003"


# ── #261: with `--issue`, the type is the one the issue has on the forge ─────

ISSUE = "https://github.com/o/project/issues/123"


def taken(tmp_path, monkeypatch, routes, *args, url=GH_URL, provider="gh"):
    """`daw new --issue 123` on a forge that answers `routes`."""
    fake = FakeCLI(tmp_path, monkeypatch).add(provider, routes)
    origin, repo = issue_repo(tmp_path, monkeypatch, url)
    return origin, fake, daw_new(repo, "--title", "x", "--issue", "123", *args)


def az_item(kind):
    return {"boards work-item show": {"out": json.dumps(
        dict(AZ_ITEM, fields={"System.WorkItemType": kind} if kind else {}))}}


@pytest.mark.parametrize("name, type_, ticket", [
    ("Bug", "BUG", "FIX-123"), ("bug", "BUG", "FIX-123"), ("Feature", "FEAT", "FEAT-123"),
    ("User Story", "FEAT", "FEAT-123"), ("Product Backlog Item", "FEAT", "FEAT-123"),
    ("Requirement", "FEAT", "FEAT-123"), ("Docs", "DOC", "DOC-123"),
    ("Documentation", "DOC", "DOC-123"), ("Task", "TASK", "TASK-123")])
def test_261_the_issues_type_is_the_tickets(tmp_path, env, monkeypatch, name, type_, ticket):
    origin, fake, r = taken(tmp_path, monkeypatch, gh_issue(123, ISSUE, name))
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == ticket and "type %s from its issue" % type_ in r.stdout
    text = record_text(origin, ticket).splitlines()
    assert "- Tier: " + type_ in text and "- Issue: " + ISSUE in text


def test_261_every_name_of_the_table_is_one_of_the_four_types():
    import daw_steps
    import daw_tickets
    assert set(daw_tickets.FORGE_TYPES.values()) == set(daw_steps.TYPES)
    assert all(name == name.lower() for name in daw_tickets.FORGE_TYPES)


def test_261_a_type_the_issue_contradicts_is_refused_and_writes_nothing(tmp_path, env,
                                                                         monkeypatch):
    origin, fake, r = taken(tmp_path, monkeypatch, gh_issue(123, ISSUE, "Bug"), "--type", "FEAT")
    assert r.returncode == 2 and r.stdout == ""
    for said in ("issue 123 has the type Bug", "`--type FEAT`", "change the issue's type",
                 "leave `--type` out", "No ID was allocated"):
        assert said in r.stderr, r.stderr
    assert records(origin) == []


def test_261_a_type_the_issue_agrees_with_is_taken(tmp_path, env, monkeypatch):
    origin, fake, r = taken(tmp_path, monkeypatch, gh_issue(123, ISSUE, "Bug"), "--type", "BUG")
    assert r.returncode == 0 and records(origin) == ["daw/tickets/FIX-123.md"], r.stderr
    assert r.stderr == "" and "from its issue" not in r.stdout


@pytest.mark.parametrize("name, said", [(None, "has no type on the forge"),
                                        ("Epic", "has the type Epic on the forge, which DAW does not know")])
def test_261_an_issue_that_says_nothing_asks_for_the_type(tmp_path, env, monkeypatch, name, said):
    (tmp_path / "with").mkdir()
    origin, fake, r = taken(tmp_path, monkeypatch, gh_issue(123, ISSUE, name))
    assert r.returncode == 2 and said in r.stderr and "`--type`" in r.stderr, r.stderr
    assert records(origin) == []
    # The person's is taken, and a name nobody knows is said.
    origin, fake, r = taken(tmp_path / "with", monkeypatch, gh_issue(123, ISSUE, name),
                            "--type", "DOC")
    assert r.returncode == 0 and records(origin) == ["daw/tickets/DOC-123.md"], r.stderr
    assert ("which DAW does not know" in r.stderr) is (name is not None), r.stderr


def test_261_a_name_of_the_forge_is_printed_escaped_and_cut_short(tmp_path, env, monkeypatch):
    origin, fake, r = taken(tmp_path, monkeypatch,
                            gh_issue(123, ISSUE, "\x1b[2J" + "z" * 500), "--type", "DOC")
    assert r.returncode == 0 and "\x1b" not in r.stderr and "\\x1b[2Jzz" in r.stderr
    assert "z" * 61 not in r.stderr


@pytest.mark.parametrize("answer, said", [
    ({"rc": 1, "err": "gh: Not Found (HTTP 404)\n"}, "404"),
    ({"out": "nothing of use"}, "not the type of issue 123"),
    ({"out": json.dumps({"number": 124, "type": {"name": "Bug"}})}, "not the type of issue 123"),
    ({"out": json.dumps({"number": 123, "type": "Bug"})}, "not the type of issue 123"),
    ({"out": json.dumps({"number": 123, "type": {"name": " "}})}, "not the type of issue 123")])
def test_261_a_type_that_could_not_be_read_is_a_reason_and_never_no_type(
        tmp_path, env, monkeypatch, answer, said):
    routes = gh_issue(123, ISSUE)
    routes["api --hostname github.com repos/o/project/issues/123"] = answer
    origin, fake, r = taken(tmp_path, monkeypatch, routes, "--type", "BUG")
    assert r.returncode == 2 and said in r.stderr, r.stderr
    assert "could not be read from the forge" in r.stderr and records(origin) == []


def test_261_a_url_that_names_no_repository_is_not_asked_about(tmp_path, env, monkeypatch):
    url = "https://github.com/o/../issues/123"
    origin, fake, r = taken(tmp_path, monkeypatch, {
        "issue view 123": {"out": json.dumps({"number": 123, "url": url})}}, "--type", "BUG")
    assert r.returncode == 2 and "names no repository" in r.stderr, r.stderr
    assert [c[0] for c in fake.calls("gh")] == ["issue"] and records(origin) == []


@pytest.mark.parametrize("kind, args, got", [
    ("Bug", (), "FIX-123"), ("User Story", (), "FEAT-123"),
    # `daw new` opens a Task for every ticket there, so a Task contradicts nothing.
    ("Task", ("--type", "FEAT"), "FEAT-123"),
    ("Task", (), "which DAW opens every item with"),
    ("Bug", ("--type", "FEAT"), "change the issue's type"),
    (None, ("--type", "FEAT"), "no type for work item 123")])
def test_261_azure_says_the_type_of_its_work_item(tmp_path, env, monkeypatch, kind, args, got):
    origin, fake, r = taken(tmp_path, monkeypatch, az_item(kind), *args, url=AZ_URL,
                            provider="az")
    assert len(fake.calls("az")) == 1              # the answer it already has says it
    if got.endswith("-123"):
        assert r.returncode == 0 and r.stdout.splitlines()[0] == got, r.stderr
        assert r.stderr == ""
    else:
        assert r.returncode == 2 and got in r.stderr and records(origin) == [], r.stderr


def test_261_with_no_issue_the_type_is_owed(tmp_path, env):
    origin = make_origin(tmp_path)
    r = daw_new(clone(tmp_path, origin, "project"), "--title", "x")
    assert r.returncode == 2 and "`--type` says what the ticket is" in r.stderr
    assert "FEAT, BUG, DOC or TASK" in r.stderr and "--issue" in r.stderr
    assert git(origin, "for-each-ref", "--format=%(refname)") == "refs/heads/main"


@pytest.mark.parametrize("tier, type_", [("FEATURE", "FEAT"), ("FIX", "BUG"),
                                         ("QUICK-FIX", "BUG")])
def test_261_an_old_tier_opens_nothing_and_names_its_type(tmp_path, env, monkeypatch, tier, type_):
    fake = FakeCLI(tmp_path, monkeypatch).add("gh", gh_issue(123, ISSUE, "Bug"))
    origin, repo = issue_repo(tmp_path, monkeypatch, GH_URL)
    for more in ((), ("--issue", "123")):
        r = daw_new(repo, "--tier", tier, "--title", "x", *more)
        assert r.returncode == 2 and "%s no longer opens a ticket" % tier in r.stderr, r.stderr
        assert "`--type %s`" % type_ in r.stderr
        assert ("`--type TASK` or `--type DOC`" in r.stderr) is (tier == "QUICK-FIX")
    assert fake.calls("gh") == [] and records(origin) == []
