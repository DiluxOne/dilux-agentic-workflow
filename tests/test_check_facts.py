"""#150: `daw/scripts/check_facts.py` checks a text's facts about the code
against the files of the checkout's `HEAD` commit.

Every test builds a small repository in `tmp_path` (fixed author, committer and
dates, the global and system git config isolated), runs the script as a
subprocess with the interpreter running the suite, and reads its exit code and
its JSON. No network, no model, no forge.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "daw", "scripts", "check_facts.py")


@pytest.fixture()
def gitenv(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n"
                   "[init]\n\tdefaultBranch = main\n[safe]\n\tbareRepository = explicit\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var, value in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@t"),
                       ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@t"),
                       ("GIT_AUTHOR_DATE", "2026-01-01T00:00:00Z"),
                       ("GIT_COMMITTER_DATE", "2026-01-01T00:00:00Z")):
        monkeypatch.setenv(var, value)
    return home


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def make_repo(root, files, links=None, uncommitted=None):
    """A repository at `root` with `files` committed, and its HEAD."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            path.write_bytes(body)
        else:
            path.write_text(body, encoding="utf-8")
    for rel, target in (links or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "fixture")
    for rel, body in (uncommitted or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return git(root, "rev-parse", "HEAD")


def section(*items, title="Facts about the code", level=2):
    return "# A Spec\n\nSome prose.\n\n%s %s\n\n%s\n\n## Next\n\nMore prose.\n" % (
        "#" * level, title, "\n".join(items))


def run(tmp_path, repo, text, *args, as_json=True, script=SCRIPT):
    assert os.path.exists(str(script)), "%s does not exist" % script
    path = tmp_path / "text.md"
    path.write_text(text, encoding="utf-8")
    argv = [sys.executable, str(script), "--text", str(path), "--checkout", str(repo), *args]
    if as_json:
        argv.append("--json")
    r = subprocess.run(argv, capture_output=True, text=True)
    assert r.stdout.strip(), "the script printed nothing: %s" % r.stderr[-500:]
    data = json.loads(r.stdout) if as_json else None
    return r.returncode, data, r


def fact(data, fid):
    return next(f for f in data["facts"] if f["id"] == fid)


def codes(data):
    return [e["code"] for e in data["errors"]]


CODE = "import os\n\n\ndef main(argv=None):\n    return 0\n"


def quote(fid, file, line, text, supports="C1"):
    return "- %s quote supports: %s\n  file: %s\n  line: %s\n  text: `%s`" % (
        fid, supports, file, line, text)


# ── C1: a quote is confirmed, moved, missing or ambiguous ──────────────────

def test_c1_a_quote_at_its_line_is_confirmed(tmp_path, gitenv):
    repo = tmp_path / "repo"
    sha = make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/main.py", 4, "def main(argv=None):")))
    assert rc == 0, data
    assert data["format"] == 1 and data["commit"] == sha and data["ok"] is True
    f = fact(data, "FACT-01")
    assert f["state"] == "confirmed" and f["code"] is None
    assert f["kind"] == "quote" and f["supports"] == ["C1"]
    assert f["found"] == [{"file": "app/main.py", "line": 4}]
    assert data["errors"] == []


def test_c1_a_quote_once_at_another_line_is_moved_and_passes(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/main.py", 1, "def main(argv=None):")))
    assert rc == 0, data
    assert data["ok"] is True
    f = fact(data, "FACT-01")
    assert f["state"] == "moved" and f["code"] is None
    assert f["found"] == [{"file": "app/main.py", "line": 4}]


def test_c1_a_quote_not_in_the_file_is_no_text_and_exit_1(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/main.py", 4, "def run(argv):")))
    assert rc == 1, data
    assert data["ok"] is False
    f = fact(data, "FACT-01")
    assert f["state"] == "refuted" and f["code"] == "E-NO-TEXT" and f["found"] == []
    assert codes(data) == ["E-NO-TEXT"]
    assert data["errors"][0]["id"] == "FACT-01"


def test_c1_a_quote_twice_and_not_at_its_line_is_ambiguous_and_exit_1(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE + "\n\ndef main(argv=None):\n    return 1\n"})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/main.py", 2, "def main(argv=None):")))
    assert rc == 1, data
    f = fact(data, "FACT-01")
    assert f["state"] == "refuted" and f["code"] == "E-AMBIGUOUS"
    assert f["found"] == [{"file": "app/main.py", "line": 4}, {"file": "app/main.py", "line": 8}]


def test_c1_a_quote_at_its_line_and_elsewhere_too_is_confirmed(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE + "\n\ndef main(argv=None):\n    return 1\n"})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/main.py", 8, "def main(argv=None):")))
    assert rc == 0, data
    assert fact(data, "FACT-01")["state"] == "confirmed"


def test_c1_a_quote_of_a_file_not_in_head_is_no_file(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/other.py", 4, "def main(")))
    assert rc == 1, data
    assert fact(data, "FACT-01")["code"] == "E-NO-FILE"


def test_c1_the_text_report_names_each_fact_and_the_verdict(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, _, r = run(tmp_path, repo, section(quote("FACT-01", "app/main.py", 1, "def main(argv=None):")),
                   as_json=False)
    assert rc == 0
    assert "FACT-01" in r.stdout and "moved" in r.stdout and "app/main.py:4" in r.stdout


def test_c1_a_missing_section_could_not_check_and_exit_2(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo, "# A Spec\n\nNo facts here.\n")
    assert rc == 2 and data["ok"] is False
    assert codes(data) == ["E-SECTION"]


def test_c1_a_malformed_item_is_form_and_exit_2_with_the_facts_unverified(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    text = section(quote("FACT-01", "app/main.py", 4, "def main(argv=None):"),
                   quote("FACT-02", "app/main.py", "four", "def main(argv=None):"),
                   quote("FACT-1", "app/main.py", 4, "def main(argv=None):"),
                   quote("FACT-01", "app/main.py", 4, "def main(argv=None):"))
    rc, data, _ = run(tmp_path, repo, text)
    assert rc == 2 and data["ok"] is False
    assert codes(data) == ["E-FORMAT", "E-ID", "E-ID"]
    assert {f["id"]: f["state"] for f in data["facts"]} == {"FACT-01": "unverified",
                                                           "FACT-02": "unverified"}


def test_c1_head_is_read_never_the_working_tree(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE}, uncommitted={"app/main.py": "def run(argv):\n"})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/main.py", 1, "def run(argv):")))
    assert rc == 1, data
    assert fact(data, "FACT-01")["code"] == "E-NO-TEXT"


def test_c1_a_checkout_that_is_not_a_repository_could_not_check(tmp_path, gitenv):
    empty = tmp_path / "empty"
    empty.mkdir()
    rc, data, _ = run(tmp_path, empty, section(quote("FACT-01", "a.py", 1, "x = 1")))
    assert rc == 2 and data["ok"] is False and data["commit"] is None
    assert fact(data, "FACT-01")["state"] == "unverified"


# ── C2: an absent text, and its control search ─────────────────────────────

def absent(fid, text, where, control, supports="C2"):
    return "- %s absent supports: %s\n  text: `%s`\n  in: %s\n  control: `%s`" % (
        fid, supports, text, where, control)


TREE = {
    "app/a.py": "import subprocess\nsubprocess.run(['ls'])\n",
    "app/b.py": "import os\nos.system('ls')\n",
    "lib/c.py": "import os\nos.system('pwd')\nos.system('id')\n",
    "docs/x.md": "os.system is never called\n",
}


def test_c2_an_absent_text_that_appears_is_found_with_every_place(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(absent("FACT-01", "os.system(", "app/, lib", "import")))
    assert rc == 1 and data["ok"] is False
    f = fact(data, "FACT-01")
    assert f["state"] == "refuted" and f["code"] == "E-FOUND"
    assert f["found"] == [{"file": "app/b.py", "line": 2}, {"file": "lib/c.py", "line": 2},
                          {"file": "lib/c.py", "line": 3}]
    assert codes(data) == ["E-FOUND"]
    for place in ("app/b.py:2", "lib/c.py:2", "lib/c.py:3"):
        assert place in data["errors"][0]["message"]


def test_c2_a_control_that_matches_nothing_is_control(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(absent("FACT-01", "eval(", "app/", "never_written(")))
    assert rc == 1
    f = fact(data, "FACT-01")
    assert f["state"] == "refuted" and f["code"] == "E-CONTROL" and f["found"] == []
    assert codes(data) == ["E-CONTROL"]


def test_c2_found_and_control_are_both_reported_the_first_is_the_code(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(absent("FACT-01", "os.system(", "lib", "never_written(")))
    assert rc == 1
    assert fact(data, "FACT-01")["code"] == "E-FOUND"
    assert codes(data) == ["E-FOUND", "E-CONTROL"]


def test_c2_an_absent_that_holds_says_where_it_looked_never_nobody(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    text = section(absent("FACT-01", "os.system(", "app/a.py", "subprocess.run("))
    rc, data, _ = run(tmp_path, repo, text)
    assert rc == 0 and data["ok"] is True
    f = fact(data, "FACT-01")
    assert f["state"] == "confirmed" and f["code"] is None and f["found"] == []
    rc, _, r = run(tmp_path, repo, text, as_json=False)
    assert rc == 0
    assert "this text does not appear in app/a.py" in r.stdout
    assert "nobody" not in r.stdout.lower()


def test_c2_the_search_is_literal_never_a_regular_expression(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"a.py": "x = 'a.c'\nimport os\n"})
    rc, data, _ = run(tmp_path, repo, section(absent("FACT-01", "a.*", "a.py", "import os")))
    assert rc == 0, data
    rc, data, _ = run(tmp_path, repo, section(absent("FACT-01", "abc", "a.py", "a.c")))
    assert rc == 0, data
    rc, data, _ = run(tmp_path, repo, section(absent("FACT-01", "x = 'a.c'", "a.py", "import os")))
    assert rc == 1 and fact(data, "FACT-01")["code"] == "E-FOUND"


def test_c2_a_place_to_look_that_is_not_in_head_is_no_file(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(absent("FACT-01", "eval(", "nowhere/", "import")))
    assert rc == 1 and fact(data, "FACT-01")["code"] == "E-NO-FILE"


def test_c2_a_binary_file_is_skipped_and_named(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/a.py": "import os\n", "app/blob.bin": b"\x00\x01os.system(\n"})
    rc, data, r = run(tmp_path, repo, section(absent("FACT-01", "os.system(", "app", "import os")),
                      as_json=False)
    assert rc == 0, r.stdout
    assert "app/blob.bin, binary" in r.stdout


# ── C3: the full list of the files that match a search ─────────────────────

def writers(fid, search, where, files, supports="C3"):
    return "- %s writers supports: %s\n  search: `%s`\n  in: %s\n  files: %s" % (
        fid, supports, search, where, files)


def test_c3_a_writers_list_that_is_the_set_that_matches_holds(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(writers("FACT-01", "os.system(", "app/, lib/",
                                                      "lib/c.py, app/b.py")))
    assert rc == 0, data
    f = fact(data, "FACT-01")
    assert f["state"] == "confirmed" and f["code"] is None
    assert f["found"] == [{"file": "app/b.py", "line": 2}, {"file": "lib/c.py", "line": 2},
                          {"file": "lib/c.py", "line": 3}]


def test_c3_a_writers_list_that_misses_a_file_names_it(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(writers("FACT-01", "os.system(", "app/, lib/",
                                                      "app/b.py")))
    assert rc == 1 and data["ok"] is False
    f = fact(data, "FACT-01")
    assert f["state"] == "refuted" and f["code"] == "E-WRITERS"
    assert codes(data) == ["E-WRITERS"]
    message = data["errors"][0]["message"]
    assert "lib/c.py" in message and "the list misses it" in message
    assert "app/b.py" not in message


def test_c3_a_writers_list_that_names_a_file_that_does_not_match_names_it(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(writers("FACT-01", "os.system(", "app/, lib/",
                                                      "app/a.py, app/b.py, lib/c.py")))
    assert rc == 1
    assert fact(data, "FACT-01")["code"] == "E-WRITERS"
    message = data["errors"][0]["message"]
    assert "app/a.py" in message and "no line of it" in message
    assert "lib/c.py" not in message


def test_c3_a_file_outside_where_it_looks_does_not_count(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, TREE)
    rc, data, _ = run(tmp_path, repo, section(writers("FACT-01", "os.system", "app/",
                                                      "app/b.py, docs/x.md")))
    assert rc == 1
    assert "docs/x.md" in data["errors"][0]["message"]


# ── C4: paths that leave the checkout or go through a link; credentials ────

LINKED = {"real/x.py": "import os\nos.system('ls')\n", "app/a.py": "import os\n"}
LINKS = {"lnk": "real", "app/out": "/etc/hostname", "app/up": "../real/x.py"}


@pytest.mark.parametrize("path", ["../x.py", "/etc/hostname", "app/../real/x.py", "./app/a.py",
                                  "app//a.py", "C:/x.py", "app\\a.py", "a" * 4097])
def test_c4_a_path_that_leaves_the_checkout_is_refused(tmp_path, gitenv, path):
    repo = tmp_path / "repo"
    make_repo(repo, LINKED)
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", path, 1, "import os")))
    assert rc == 2 and data["ok"] is False
    assert fact(data, "FACT-01")["state"] == "unverified"
    assert codes(data) == ["E-PATH"]


@pytest.mark.parametrize("item", [
    quote("FACT-01", "lnk/x.py", 1, "import os"),
    quote("FACT-01", "lnk", 1, "real"),
    quote("FACT-01", "app/out", 1, "localhost"),
    quote("FACT-01", "app/up", 1, "import os"),
    absent("FACT-01", "os.system(", "lnk/", "import os"),
    writers("FACT-01", "import os", "app/", "app/a.py, app/up"),
])
def test_c4_a_path_through_a_link_is_refused(tmp_path, gitenv, item):
    repo = tmp_path / "repo"
    make_repo(repo, LINKED, links=LINKS)
    rc, data, _ = run(tmp_path, repo, section(item))
    assert rc == 2 and data["ok"] is False
    assert fact(data, "FACT-01")["state"] == "unverified"
    assert codes(data) == ["E-PATH"]


def test_c4_a_link_under_a_directory_is_never_followed_and_is_named(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, LINKED, links=LINKS)
    text = section(absent("FACT-01", "os.system(", "app/", "import os"))
    rc, data, _ = run(tmp_path, repo, text)
    assert rc == 0, data
    rc, _, r = run(tmp_path, repo, text, as_json=False)
    assert "app/out, a link" in r.stdout and "app/up, a link" in r.stdout


CREDENTIAL_KINDS = ["github", "aws", "private-key", "password", "slack", "jwt", "bearer", "base64"]


def credentials():
    """Built at run time, so no credential shape sits in the repository."""
    return [
        "ghp_" + "A1b2C3d4" * 5,
        "AKIA" + "ABCDEFGH23456789",
        "-----BEGIN RSA " + "PRIVATE KEY-----",
        "pass" + "word = hunter2hunter2",
        "xox" + "b-1234567890-abcdefghij",
        "eyJ" + "hbGciOi.eyJ" + "zdWIiOi.sig",
        "Author" + "ization: Bearer abc.def",
        "c2VjcmV0IGtleSBmb3IgdGhlIHRlc3Qx" + "MjM0NTY3OA==",
    ]


@pytest.mark.parametrize("secret", credentials(), ids=CREDENTIAL_KINDS)
@pytest.mark.parametrize("where", ["quote", "absent-text", "absent-control", "writers"])
def test_c4_a_credential_is_refused_and_appears_in_no_output(tmp_path, gitenv, secret, where):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/a.py": "import os\n%s\n" % secret})
    item = {
        "quote": quote("FACT-01", "app/a.py", 2, secret),
        "absent-text": absent("FACT-01", secret, "app/", "import os"),
        "absent-control": absent("FACT-01", "eval(", "app/", secret),
        "writers": writers("FACT-01", secret, "app/", "app/a.py"),
    }[where]
    for as_json in (True, False):
        rc, data, r = run(tmp_path, repo, section(item), as_json=as_json)
        assert rc == 2
        assert secret not in r.stdout and secret not in r.stderr
        assert "E-SECRET" in r.stdout
        if as_json:
            assert fact(data, "FACT-01")["state"] == "unverified"
            assert codes(data) == ["E-SECRET"]


def test_c4_code_that_names_a_credential_prefix_can_still_be_quoted(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/a.py": 'PREFIXES = ("ghp_", "sk-")\n'})
    rc, data, _ = run(tmp_path, repo, section(quote("FACT-01", "app/a.py", 1, 'PREFIXES = ("ghp_", "sk-")')))
    assert rc == 0, data


# ── C5: assumptions, and a false one never changes the verdict ─────────────

def assume(aid, state, text, cited=None, supports="C5"):
    return "- %s %s%s supports: %s\n  text: `%s`" % (
        aid, state, " fact: %s" % cited if cited else "", supports, text)


HOLDS = quote("FACT-01", "app/main.py", 4, "def main(argv=None):")


def test_c5_a_false_assumption_with_facts_that_hold_is_a_false_and_exit_0(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, r = run(tmp_path, repo, section(HOLDS, assume("ASSUME-01", "false", "the hook runs on every edit")))
    assert rc == 0, data
    assert data["ok"] is True
    assert data["assumptions"] == [{"id": "ASSUME-01", "state": "false", "fact": None,
                                    "supports": ["C5"], "code": "A-FALSE"}]
    assert codes(data) == ["A-FALSE"]
    rc, _, r = run(tmp_path, repo, section(HOLDS, assume("ASSUME-01", "false", "x")), as_json=False)
    assert rc == 0 and "A-FALSE" in r.stdout


def test_c5_a_confirmed_assumption_follows_its_fact(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo, section(
        HOLDS, quote("FACT-02", "app/main.py", 1, "def gone():"),
        assume("ASSUME-01", "confirmed", "main takes an argv", "FACT-01"),
        assume("ASSUME-02", "confirmed", "gone exists", "FACT-02"),
        assume("ASSUME-03", "unverified", "the forge answers within a minute")))
    assert rc == 1, data
    by = {a["id"]: a for a in data["assumptions"]}
    assert by["ASSUME-01"]["state"] == "confirmed" and by["ASSUME-01"]["code"] is None
    assert by["ASSUME-01"]["fact"] == "FACT-01"
    assert by["ASSUME-02"]["state"] == "false" and by["ASSUME-02"]["code"] == "A-FALSE"
    assert by["ASSUME-03"]["state"] == "unverified" and by["ASSUME-03"]["code"] is None
    assert codes(data) == ["E-NO-TEXT", "A-FALSE"]


@pytest.mark.parametrize("item", [
    assume("ASSUME-01", "probable", "x"),
    assume("ASSUME-01", "confirmed", "x"),
    assume("ASSUME-01", "confirmed", "x", "FACT-09"),
    assume("ASSUME-01", "false", "x", "FACT-01"),
    assume("ASSUME-01", "unverified", "x", "FACT-01"),
])
def test_c5_an_assumption_badly_written_is_assumption_and_exit_2(tmp_path, gitenv, item):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo, section(HOLDS, item))
    assert rc == 2 and data["ok"] is False, data
    assert codes(data) == ["E-ASSUMPTION"]
    assert data["assumptions"][0]["code"] == "E-ASSUMPTION"


# ── C6: the script alone, on the examples, against the JSON Schema ─────────

EXAMPLES = os.path.join(ROOT, "daw", "rules", "examples", "check-facts")
SCHEMA = os.path.join(ROOT, "daw", "check-facts.schema.json")
UNCHECKED = ("E-SECTION", "E-FORMAT", "E-ID", "E-PATH", "E-QUOTE", "E-SECRET", "E-ASSUMPTION")


def schema_errors(value, schema, where="$"):
    """The subset of JSON Schema the report's schema uses, by hand: the suite
    has no `jsonschema` package."""
    out = []
    if "const" in schema and value != schema["const"]:
        out.append("%s: %r is not %r" % (where, value, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        out.append("%s: %r is not one of %r" % (where, value, schema["enum"]))
    if "type" in schema:
        kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        check = {"object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list),
                 "string": lambda v: isinstance(v, str), "boolean": lambda v: isinstance(v, bool),
                 "null": lambda v: v is None,
                 "integer": lambda v: isinstance(v, int) and not isinstance(v, bool)}
        if not any(check[k](value) for k in kinds):
            return out + ["%s: %r is not %s" % (where, value, "/".join(kinds))]
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                out.append("%s: %s is missing" % (where, key))
        for key, item in value.items():
            if key in props:
                out += schema_errors(item, props[key], "%s.%s" % (where, key))
            elif schema.get("additionalProperties") is False:
                out.append("%s: %s is not allowed" % (where, key))
    if isinstance(value, list) and "items" in schema:
        for n, item in enumerate(value):
            out += schema_errors(item, schema["items"], "%s[%d]" % (where, n))
    return out


def expected_exit(report):
    if report["ok"]:
        return 0
    if (report["commit"] is None or any(e["code"] in UNCHECKED for e in report["errors"])
            or any(f["state"] == "unverified" for f in report["facts"])):
        return 2
    return 1


def cases():
    return sorted(d for d in os.listdir(EXAMPLES) if os.path.isdir(os.path.join(EXAMPLES, d)))


def tree_of(base):
    out = {}
    for top, _, names in os.walk(base):
        for name in names:
            path = os.path.join(top, name)
            with open(path, "rb") as fh:
                out[os.path.relpath(path, base).replace(os.sep, "/")] = fh.read()
    return out


def test_c6_the_schema_is_the_prds_shape_and_the_validator_bites():
    assert os.path.exists(SCHEMA), "daw/check-facts.schema.json does not exist"
    with open(SCHEMA, encoding="utf-8") as fh:
        schema = json.load(fh)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert sorted(schema["required"]) == sorted(["format", "commit", "ok", "facts", "assumptions", "errors"])
    good = {"format": 1, "commit": None, "ok": False, "facts": [], "assumptions": [], "errors": []}
    assert schema_errors(good, schema) == []
    assert schema_errors(dict(good, extra=1), schema)
    assert schema_errors(dict(good, format=2), schema)
    assert schema_errors(dict(good, facts=[{"id": "FACT-01", "kind": "quote", "supports": [],
                                             "state": "holds", "found": [], "code": None}]), schema)
    assert schema_errors(dict(good, errors=[{"code": "E-NEW", "id": None, "line": None,
                                             "message": ""}]), schema)


def test_c6_there_is_an_example_of_every_code_and_state():
    assert os.path.isdir(EXAMPLES), "daw/rules/examples/check-facts/ does not exist"
    seen_codes, seen_states, args = set(), set(), set()
    for case in cases():
        with open(os.path.join(EXAMPLES, case, "expected.json"), encoding="utf-8") as fh:
            report = json.load(fh)
        seen_codes |= {e["code"] for e in report["errors"]}
        seen_states |= {f["state"] for f in report["facts"]}
        with open(os.path.join(EXAMPLES, case, "args"), encoding="utf-8") as fh:
            args.add(fh.read().strip())
    assert seen_codes == {"E-SECTION", "E-FORMAT", "E-ID", "E-PATH", "E-QUOTE", "E-SECRET",
                          "E-NO-FILE", "E-NO-TEXT", "E-AMBIGUOUS", "E-FOUND", "E-CONTROL",
                          "E-WRITERS", "E-ASSUMPTION", "A-FALSE"}
    assert seen_states == {"confirmed", "moved", "refuted", "unverified"}
    assert any(a.startswith("--section") for a in args)
    assert any(os.path.isdir(os.path.join(EXAMPLES, c, "uncommitted")) for c in cases())


@pytest.mark.parametrize("case", cases() if os.path.isdir(EXAMPLES) else ["(no examples)"])
def test_c6_the_script_alone_gives_each_examples_json_which_passes_the_schema(tmp_path, gitenv, case):
    src = os.path.join(EXAMPLES, case)
    assert os.path.isdir(src), "daw/rules/examples/check-facts/ has no examples"
    alone = tmp_path / "alone"
    alone.mkdir()
    script = alone / "check_facts.py"
    with open(SCRIPT, "rb") as fh:
        script.write_bytes(fh.read())
    links = {}
    if os.path.exists(os.path.join(src, "links")):
        with open(os.path.join(src, "links"), encoding="utf-8") as fh:
            for line in fh.read().splitlines():
                if line.strip():
                    name, _, target = line.partition(" -> ")
                    links[name.strip()] = target.strip()
    uncommitted = {k: v.decode() for k, v in tree_of(os.path.join(src, "uncommitted")).items()}
    repo = tmp_path / "repo"
    sha = make_repo(repo, tree_of(os.path.join(src, "repo")), links=links, uncommitted=uncommitted)
    with open(os.path.join(src, "args"), encoding="utf-8") as fh:
        extra = fh.read().strip()
    argv = [sys.executable, "-I", str(script), "--text", os.path.join(src, "text.md"),
            "--checkout", str(repo), "--json"]
    if extra:
        flag, _, value = extra.partition(" ")
        argv += [flag, value]
    r = subprocess.run(argv, capture_output=True, text=True, cwd=str(alone))
    got = json.loads(r.stdout)
    with open(os.path.join(src, "expected.json"), encoding="utf-8") as fh:
        want = json.load(fh)
    if want["commit"] == "<HEAD>":
        want["commit"] = sha
    assert got == want
    assert r.returncode == expected_exit(want)
    with open(SCHEMA, encoding="utf-8") as fh:
        assert schema_errors(got, json.load(fh)) == []
    assert os.listdir(str(alone)) == ["check_facts.py"], "the script wrote something beside itself"


# ── C7: each rule has a fault in scripts/mutate.py that this suite catches ──

def test_c7_two_sections_with_the_title_are_refused(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    item = quote("FACT-01", "app/main.py", 4, "def main(argv=None):")
    rc, data, _ = run(tmp_path, repo, section(item) + "\n### Facts about the code\n\n" + item + "\n")
    assert rc == 2 and codes(data) == ["E-SECTION"]


def test_c7_an_unknown_key_is_form(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    item = quote("FACT-01", "app/main.py", 4, "def main(argv=None):") + "\n  regex: `def .*`"
    rc, data, _ = run(tmp_path, repo, section(item))
    assert rc == 2 and codes(data) == ["E-FORMAT"]
    assert fact(data, "FACT-01")["state"] == "unverified"


def test_c7_a_checkout_below_the_top_of_its_repository_is_refused(tmp_path, gitenv):
    repo = tmp_path / "repo"
    make_repo(repo, {"app/main.py": CODE})
    rc, data, _ = run(tmp_path, repo / "app", section(quote("FACT-01", "app/main.py", 4, "def main(")))
    assert rc == 2 and data["commit"] is None and codes(data) == ["E-PATH"]


def test_c7_anything_unexpected_is_exit_2_and_prints_no_text(monkeypatch, tmp_path, capsys):
    import importlib.util
    assert os.path.exists(SCRIPT), "daw/scripts/check_facts.py does not exist"
    spec = importlib.util.spec_from_file_location("check_facts", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def broken(*_):
        raise ValueError("the searched text")
    monkeypatch.setattr(module, "run", broken)
    assert module.main(["--text", "x", "--checkout", str(tmp_path), "--json"]) == 2
    out = capsys.readouterr()
    assert "ValueError" in out.err and "the searched text" not in out.out + out.err


RULES_150 = (
    "check_facts: a quote not at its line is confirmed",
    "check_facts: a quote once at another line is refuted instead of moved",
    "check_facts: a quote not in the file passes",
    "check_facts: a quote at two other lines is read as moved",
    "check_facts: the working tree is read instead of HEAD",
    "check_facts: a path through a link is followed",
    "check_facts: a path with `..` is accepted",
    "check_facts: a path with a drive is accepted",
    "check_facts: a link under a directory searched is read and not named",
    "check_facts: a text that looks like a credential is matched",
    "check_facts: a long base64 run is not read as a credential",
    "check_facts: the refusal of a credential prints it",
    "check_facts: a false assumption changes the exit code",
    "check_facts: a false assumption is not reported",
    "check_facts: an assumption confirmed by a refuted fact stays confirmed",
    "check_facts: an assumption confirmed with no fact is accepted",
    "check_facts: a run that could not check exits 0",
    "check_facts: an absent text that appears passes",
    "check_facts: an absent whose control matches nothing passes",
    "check_facts: a writers list that misses a file passes",
    "check_facts: a writers list that names a file that does not match passes",
    "check_facts: a place to look that is not in HEAD is searched as empty",
    "check_facts: two sections with the title read as the first",
    "check_facts: an ID written twice is read twice",
    "check_facts: an unknown key is ignored",
    "check_facts: a text over 200 characters is matched",
    "check_facts: a heading inside a fenced block ends the section",
    "check_facts: a search is read as a regular expression",
    "check_facts: a checkout below the top of its repository reads the whole repository",
    "check_facts: a crash exits 1, read as a refuted fact",
)


def _mutations():
    import importlib.util
    spec = importlib.util.spec_from_file_location("daw_mutate", os.path.join(ROOT, "scripts", "mutate.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.MUTATIONS


def test_c7_every_rule_of_the_checker_has_a_mutation_in_the_list():
    listed = {label: apply for label, apply in _mutations()}
    missing = [r for r in RULES_150 if r not in listed]
    assert not missing, "rules of #150 with no fault in scripts/mutate.py: %s" % missing
    with open(SCRIPT, encoding="utf-8") as fh:
        source = fh.read()
    for rule in RULES_150:
        probe = listed[rule].probe
        assert probe[0] == "text" and probe[1] == "daw/scripts/check_facts.py", rule
        assert source.count(probe[2]) >= 1, "the fault %r no longer finds its anchor" % rule

