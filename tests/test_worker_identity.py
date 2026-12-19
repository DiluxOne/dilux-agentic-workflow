"""#111: the worker's own identity, each rule called directly.

`daw run` (#112) and `daw worker` (#113) are not here yet: each criterion
calls the piece they will call (`daw/scripts/daw_worker.py`). Every test runs
against a local bare repository and fake `gh`/`az` (`tests/fakecli.py`); no
forge, no network, no model.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import daw_worker  # noqa: E402
from fakecli import FakeCLI  # noqa: E402

WORKER = {"name": "DAW Worker", "email": "daw-worker@example.org"}
PERSON = ("Ana Person", "ana@example.org")
TOKEN = "ghp_fakeTOKENvalue0123456789abcdef"
AZ_TOKEN = "azpat-fake-0123456789"


def git(cwd, *args, env=None, check=True):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    if check:
        assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = %s\n\temail = %s\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n" % PERSON)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    for var in ("CLAUDE_PROJECT_DIR", "DAW_GITHUB_TOKEN", "DAW_AZURE_TOKEN", "GH_TOKEN",
                "GITHUB_TOKEN", "AZURE_DEVOPS_EXT_PAT", "DAW_ISOLATED", "GIT_AUTHOR_NAME",
                "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(var, raising=False)
    return home


def write_config(repo, body):
    (repo / ".daw").mkdir(exist_ok=True)
    (repo / ".daw" / "config.yml").write_text("version: 2\n" + body)


def worker_config(repo, extra=""):
    write_config(repo, "worker:\n  identity:\n    name: %s\n    email: %s\n    github: daw-bot\n%s"
                 % (WORKER["name"], WORKER["email"], extra))


def make_repo(tmp_path):
    """A bare origin with `main`, and a clone of it."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    (repo / "README.md").write_text("# project\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    return origin, repo


def journal(repo, ticket):
    path = repo / "daw" / "tickets" / ticket / "journal.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# ── C1: the worker's commits carry its identity; the approver is journalled ──

def test_c1_a_worker_commit_and_push_carry_the_worker_identity(tmp_path, home, monkeypatch):
    fake = FakeCLI(tmp_path, monkeypatch).git().add("gh")
    origin, repo = make_repo(tmp_path)
    worker_config(repo)
    found, why = daw_worker.identity(str(repo))
    assert why is None and found["name"] == WORKER["name"], why
    env = daw_worker.git_env(found)

    folder = repo / "daw" / "tickets" / "FEAT-007"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text("{}\n")
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "-m", "daw: FEAT-007 PLAN -> CODE", env=env)
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/feat/FEAT-007-x", env=env)
    assert any("push" in argv for argv in fake.calls("git")), "the push went through git"

    who = git(origin, "log", "-1", "--format=%an|%ae|%cn|%ce", "refs/heads/feat/FEAT-007-x")
    assert who == "%s|%s|%s|%s" % (WORKER["name"], WORKER["email"],
                                   WORKER["name"], WORKER["email"])

    assert daw_worker.record_approval(str(repo), "FEAT-007", "ana (Ana Person)", "PLAN -> CODE")
    approvals = [e for e in journal(repo, "FEAT-007") if e.get("record") == "approval"]
    assert approvals and approvals[-1]["by"] == "ana (Ana Person)"
    assert approvals[-1]["step"] == "PLAN -> CODE"
    assert WORKER["name"] not in approvals[-1]["by"]


def test_c1_git_env_leaves_the_base_untouched():
    base = {"PATH": "/bin"}
    env = daw_worker.git_env(WORKER, base)
    assert base == {"PATH": "/bin"}
    assert env["GIT_COMMITTER_EMAIL"] == WORKER["email"]
    assert env["GIT_AUTHOR_EMAIL"] == WORKER["email"]


# ── C2: no worker.identity, no worker ─────────────────────────────────────────

def test_c2_a_worker_without_identity_refuses_naming_the_key(tmp_path, home):
    _, repo = make_repo(tmp_path)
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False
    assert "worker.identity" in why

    write_config(repo, "forge: github\n")
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False and "worker.identity" in why


def test_c2_an_identity_without_email_refuses(tmp_path, home):
    _, repo = make_repo(tmp_path)
    write_config(repo, "worker:\n  identity:\n    name: DAW Worker\n    email: \"\"\n")
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False and "worker.identity.email" in why


def test_c2_an_invalid_config_refuses_with_a_sentence(tmp_path, home):
    _, repo = make_repo(tmp_path)
    write_config(repo, "worker:\n  identity:\n    name: DAW Worker\n")
    ok, why = daw_worker.may_start(str(repo))
    assert ok is False and "worker.identity" in why


def test_c2_a_worker_with_its_identity_may_start(tmp_path, home):
    _, repo = make_repo(tmp_path)
    worker_config(repo)
    assert daw_worker.may_start(str(repo)) == (True, None)


def test_c2_a_repository_level_cannot_set_the_identity(tmp_path, home):
    """`fixed`: only the organization says who the worker is."""
    import daw_config
    ws = tmp_path / "ws"
    ws.mkdir()
    write_config(ws, "forge: github\n")
    _, repo = make_repo(tmp_path)
    worker_config(repo)
    with pytest.raises(daw_config.Invalid) as err:
        daw_config.resolve(daw_config.levels_for(str(repo), workspace=str(ws)))
    assert "`worker`" in str(err.value) and "organization" in str(err.value)


# ── C3: the forge's credential travels in the environment only ───────────────

_ENV_CLI = r'''#!{py}
import json, os, sys
with open({log!r}, "a") as fh:
    fh.write(json.dumps({{"argv": sys.argv[1:], "token": os.environ.get("GH_TOKEN"),
                         "github_token": os.environ.get("GITHUB_TOKEN"),
                         "pat": os.environ.get("AZURE_DEVOPS_EXT_PAT")}}) + "\n")
sys.stdout.write("[]")
'''


def env_gh(tmp_path, monkeypatch, name="gh"):
    """A fake `gh` (or `az`) that records its argv and the tokens its
    environment holds, and answers an empty list."""
    fake = FakeCLI(tmp_path, monkeypatch)
    log = os.path.join(fake.bin, name + ".env.jsonl")
    fake._write(name, _ENV_CLI.format(py=sys.executable, log=log))
    def calls():
        with open(log) as fh:
            return [json.loads(line) for line in fh if line.strip()]
    return fake, calls


def files_holding(top, value, skip):
    hits = []
    for base, dirs, files in os.walk(str(top)):
        if os.path.abspath(base).startswith(skip):
            continue
        for name in files:
            path = os.path.join(base, name)
            try:
                with open(path, "rb") as fh:
                    if value.encode() in fh.read():
                        hits.append(path)
            except OSError:
                continue
    return hits


def test_c3_the_token_reaches_gh_in_its_environment_never_its_argv(tmp_path, home, monkeypatch):
    import forge
    fake, calls = env_gh(tmp_path, monkeypatch)
    _, repo = make_repo(tmp_path)
    worker_config(repo)
    monkeypatch.setenv("DAW_GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("GITHUB_TOKEN", "the-persons-own-token")

    env = daw_worker.forge_env()
    assert forge.pr_list_by_head(str(repo), "feat/FEAT-007-x", env=env) == []

    seen = calls()
    assert seen, "the fake gh was asked"
    assert all(c["token"] == TOKEN for c in seen)
    assert all(c["github_token"] is None for c in seen), "the person's token was dropped"
    assert not any(TOKEN in arg for c in seen for arg in c["argv"])
    assert files_holding(tmp_path, TOKEN, os.path.abspath(fake.bin)) == []


def test_c3_without_env_forge_inherits_the_environment_as_today(tmp_path, home, monkeypatch):
    import forge
    _, calls = env_gh(tmp_path, monkeypatch)
    _, repo = make_repo(tmp_path)
    monkeypatch.setenv("GH_TOKEN", "the-persons-own-token")
    monkeypatch.setenv("DAW_GITHUB_TOKEN", TOKEN)
    assert forge.pr_list_by_head(str(repo), "feat/FEAT-007-x") == []
    assert calls()[-1]["token"] == "the-persons-own-token"


def test_c3_the_boot_question_runs_gh_in_the_worker_environment(tmp_path, home, monkeypatch):
    import forge
    _, calls = env_gh(tmp_path, monkeypatch)
    _, repo = make_repo(tmp_path)
    monkeypatch.setenv("DAW_GITHUB_TOKEN", TOKEN)
    prs, why = forge.open_prs_by_me(str(repo), env=daw_worker.forge_env())
    assert why is None and prs == [], why
    assert calls()[-1]["token"] == TOKEN
    assert not any(TOKEN in arg for c in calls() for arg in c["argv"])


def test_c3_az_receives_the_azure_token_in_its_environment(tmp_path, home, monkeypatch):
    import forge
    _, calls = env_gh(tmp_path, monkeypatch, "az")
    _, repo = make_repo(tmp_path)
    git(repo, "remote", "set-url", "origin", "https://dev.azure.com/org/proj/_git/repo")
    write_config(repo, "forge: azure\n")
    monkeypatch.setenv("DAW_AZURE_TOKEN", AZ_TOKEN)
    monkeypatch.setenv("AZURE_DEVOPS_EXT_PAT", "the-persons-own-pat")
    forge.issue_view(str(repo), 5, env=daw_worker.forge_env())
    seen = calls()
    assert seen and all(c["pat"] == AZ_TOKEN for c in seen)
    assert not any(AZ_TOKEN in arg for c in seen for arg in c["argv"])


def test_c3_forge_env_maps_and_drops():
    base = {"PATH": "/bin", "DAW_GITHUB_TOKEN": TOKEN, "DAW_AZURE_TOKEN": AZ_TOKEN,
            "GH_TOKEN": "x", "GITHUB_TOKEN": "y", "AZURE_DEVOPS_EXT_PAT": "z"}
    env = daw_worker.forge_env(base)
    assert env["GH_TOKEN"] == TOKEN and "GITHUB_TOKEN" not in env
    assert env["AZURE_DEVOPS_EXT_PAT"] == AZ_TOKEN
    assert base["GH_TOKEN"] == "x", "the base is not changed"

    env = daw_worker.forge_env({"PATH": "/bin", "GH_TOKEN": "x", "GITHUB_TOKEN": "y",
                                "AZURE_DEVOPS_EXT_PAT": "z", "DAW_GITHUB_TOKEN": ""})
    assert env == {"PATH": "/bin"}, "no DAW_* value: the CLI's own login, nothing inherited"


# ── C4: a credential that leaks into what DAW writes is replaced, and said ───

def _module(name, rel):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_c4_redact_replaces_the_value_and_says_so():
    env = {"DAW_GITHUB_TOKEN": TOKEN, "DAW_AZURE_TOKEN": AZ_TOKEN}
    text, replaced = daw_worker.redact("gh said %s and az said %s" % (TOKEN, AZ_TOKEN), env)
    assert replaced is True
    assert TOKEN not in text and AZ_TOKEN not in text
    assert "[redacted: DAW_GITHUB_TOKEN]" in text and "[redacted: DAW_AZURE_TOKEN]" in text

    assert daw_worker.redact("gh said %s" % TOKEN, {}) == ("gh said %s" % TOKEN, False)
    assert daw_worker.redact("nothing here", env) == ("nothing here", False)
    assert daw_worker.redact("x", {"DAW_GITHUB_TOKEN": ""}) == ("x", False)

    odd = 'to"k\\en'
    line = json.dumps({"note": odd})
    text, replaced = daw_worker.redact(line, {"DAW_GITHUB_TOKEN": odd})
    assert replaced and json.loads(text)["note"] == "[redacted: DAW_GITHUB_TOKEN]"

    data, replaced = daw_worker.redact_bytes(b"\xff\xfe" + TOKEN.encode(), env)
    assert replaced and TOKEN.encode() not in data


def test_c4_a_journal_line_holding_the_token_is_redacted(tmp_path, home, monkeypatch):
    vt = _module("vt_worker_identity", "daw/scripts/validate-transition.py")
    import daw_lease
    repo = tmp_path / "legacy"
    repo.mkdir()
    state = repo / ".daw-state.json"
    state.write_text('{"phase": "IDLE"}\n')
    monkeypatch.setenv("DAW_GITHUB_TOKEN", TOKEN)
    vt._journal_append(str(state), [{"record": "notice", "note": "gh: bad token " + TOKEN}])
    text = (repo / ".daw-journal.jsonl").read_text()
    assert TOKEN not in text and "[redacted: DAW_GITHUB_TOKEN]" in text

    state.write_text(json.dumps({"phase": "CLASSIFY", "history": [
        {"from": "IDLE", "to": "CLASSIFY", "action": "classify " + TOKEN,
         "timestamp": "2026-12-19T00:00:00Z"}]}))
    vt.record_journal(str(state))
    text = (repo / ".daw-journal.jsonl").read_text()
    assert "classify [redacted: DAW_GITHUB_TOKEN]" in text and TOKEN not in text

    import daw_receipt
    daw_receipt.witness(str(repo), "config-" + TOKEN)
    assert TOKEN not in (repo / ".daw-journal.jsonl").read_text()

    path, _ = daw_lease._journal(str(repo), "FEAT-009", {"record": "lease", "note": TOKEN})
    text = open(path).read()
    assert TOKEN not in text and "[redacted: DAW_GITHUB_TOKEN]" in text

    assert daw_worker.record_approval(str(repo), "FEAT-009", "ana " + TOKEN, "PLAN -> CODE")
    assert TOKEN not in open(path).read()


def test_c4_a_repeated_receipt_holding_the_token_is_journalled_once(tmp_path, home,
                                                                     monkeypatch):
    """The repeat check compares like with like: the record as it is written,
    redacted, against the last line, which was written redacted."""
    import daw_receipt
    art = tmp_path / "docs" / "daw" / "prd" / ("prd-%s.md" % TOKEN)
    art.parent.mkdir(parents=True)
    art.write_text("# PRD\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DAW_GITHUB_TOKEN", TOKEN)
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:00:00Z")
    daw_receipt.write(str(art), "prd", "# PRD\n", tier="FEATURE")
    monkeypatch.setattr(daw_receipt, "now_iso", lambda: "2026-01-01T10:00:42Z")
    daw_receipt.write(str(art), "prd", "# PRD\n", tier="FEATURE")
    text = (tmp_path / ".daw-journal.jsonl").read_text()
    recs = [json.loads(line) for line in text.splitlines() if line.strip()]
    recs = [r for r in recs if r.get("record") == "receipt"]
    assert TOKEN not in text
    assert len(recs) == 1, "a repeat holding the token was journalled again: %r" % recs


def test_c4_a_transition_redacts_its_state_journal_history_and_evidence(tmp_path, home,
                                                                         monkeypatch):
    proof = _module("proof_worker_identity", "tests/test_ticket_proof.py")
    repo = proof.make_repo(tmp_path)
    monkeypatch.setenv("DAW_GITHUB_TOKEN", TOKEN)
    proof.ok(proof.transition(repo, "--to", "CLASSIFY", "--action",
                              "classify: the catalog " + TOKEN, "--write"))
    proof.write(repo, ".daw-work/context-check-%s.md" % proof.TICKET,
                "gh printed %s\n" % TOKEN)
    proof.ok(proof.transition(repo, "--to", "DEFINE", "--tier", "FEATURE", "--ticket",
                              proof.TICKET, "--title", "the catalog", "--branch-name",
                              "product-catalog", "--action", "classified " + TOKEN, "--write"))
    folder = proof.folder(repo)
    written = [folder / "state.json", folder / "journal.jsonl", folder / "history.md",
               folder / "evidence" / ("context-check-%s.md" % proof.TICKET)]
    for path in written:
        text = path.read_text()
        assert TOKEN not in text, path
    assert "[redacted: DAW_GITHUB_TOKEN]" in written[0].read_text()
    assert "[redacted: DAW_GITHUB_TOKEN]" in written[3].read_text()
    # The redacted history and its journal still agree: the next step lands.
    proof._OS.write_change(repo)
    proof.ok(proof.run(repo, os.path.join(SCRIPTS, "validate_prd.py"), proof.CHANGE,
                       "--tier", "FEATURE"))
    proof.commit_docs(repo, "docs: the OpenSpec change")
    proof.ok(proof.transition(repo, "--claim", "define", "--write"))
    assert TOKEN not in (folder / "journal.jsonl").read_text()


def test_c4_daw_report_redacts_the_token(tmp_path, home):
    report = _module("report_worker_identity", "tests/test_daw_report.py")
    journal = report._fixture_journal()
    journal[0]["model"] = "leaked-" + TOKEN
    repo = report._repo(tmp_path, journal)
    env = dict(os.environ, DAW_GITHUB_TOKEN=TOKEN)
    for args in ((), ("--json",)):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "daw.py"), "report",
                            "FEAT-001", *args, "--repo", str(repo)],
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr
        assert TOKEN not in r.stdout and "[redacted: DAW_GITHUB_TOKEN]" in r.stdout


# ── C5: the tool's widest permission mode only where isolation is stated ─────

def test_c5_full_access_without_daw_isolated_is_refused_naming_it(tmp_path, home):
    _, repo = make_repo(tmp_path)
    worker_config(repo, "run:\n  full-access: true\n")
    ok, why = daw_worker.full_access_allowed(str(repo), env={})
    assert ok is False and "DAW_ISOLATED" in why
    ok, why = daw_worker.full_access_allowed(str(repo), env={"DAW_ISOLATED": "yes"})
    assert ok is False and "DAW_ISOLATED" in why
    assert daw_worker.full_access_allowed(str(repo), env={"DAW_ISOLATED": "1"}) == (True, None)


def test_c5_full_access_is_false_by_default(tmp_path, home):
    _, repo = make_repo(tmp_path)
    assert daw_worker.full_access_allowed(str(repo), env={}) == (True, None)
    worker_config(repo)
    assert daw_worker.full_access_allowed(str(repo), env={}) == (True, None)


def test_c5_only_the_organization_turns_full_access_on(tmp_path, home):
    import daw_config
    ws = tmp_path / "ws"
    ws.mkdir()
    write_config(ws, "forge: github\n")
    _, repo = make_repo(tmp_path)
    write_config(repo, "run:\n  full-access: true\n")
    with pytest.raises(daw_config.Invalid) as err:
        daw_config.resolve(daw_config.levels_for(str(repo), workspace=str(ws)))
    assert "run" in str(err.value) and "organization" in str(err.value)


def test_c5_unreadable_settings_refuse_full_access(tmp_path, home):
    _, repo = make_repo(tmp_path)
    write_config(repo, "run:\n  full-access: maybe\n")
    ok, why = daw_worker.full_access_allowed(str(repo), env={"DAW_ISOLATED": "1"})
    assert ok is False and "run.full-access" in why


# ── C6: an interactive session pushes as the person, as today ────────────────

def test_c6_an_interactive_transition_pushes_as_the_person(tmp_path, home, monkeypatch):
    push = _module("push_worker_identity", "tests/test_ticket_push.py")
    origin = push.make_origin(tmp_path)
    repo = push.clone(tmp_path, origin, "a")
    worker_config(repo)
    monkeypatch.setenv("DAW_GITHUB_TOKEN", TOKEN)
    push.open_ticket(repo)
    tip = push.origin_tip(origin)
    assert tip, "the transition pushed the ticket's branch"
    who = git(origin, "log", "-1", "--format=%an|%ae|%cn|%ce", tip)
    assert who == "%s|%s|%s|%s" % (PERSON + PERSON)
    assert WORKER["email"] not in git(origin, "log", "--format=%ae %ce", tip)
