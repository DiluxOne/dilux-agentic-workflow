"""#236 C6: a script starts git, `gh` and `az` through `ask.py` only.

This reads the syntax tree of every file of `daw/scripts/`. It refuses a call
that starts one of the three outside `ask.py`, and one whose program cannot be
read from the source, unless `EXCEPTIONS` names it with its reason; and an
exception whose call is gone. It also refuses a function that asks and is not
in `ASKS`, which says what it does when it could not ask: C3's tests
(`tests/test_ask_guards*.py`, over `tests/ask_guards_kit.py`) fail the questions of every
one that `protects`.
"""
import ast
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "daw", "scripts")

USE = {"git": "`ask.git(root, ...)` or one of its named questions",
       "gh": "`ask.gh(cwd, ...)`", "az": "`ask.az(cwd, ...)`"}
UNREAD = "start it with its program written there, or through `ask.py`"

# Every call that starts a program.
STARTERS = {"subprocess." + f for f in ("run", "Popen", "call", "check_call", "check_output",
                                        "getoutput", "getstatusoutput")} | {
    "os.system", "os.popen", "os.posix_spawn", "os.posix_spawnp", "pty.spawn",
    "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell"} | {
    "os.exec" + f for f in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")} | {
    "os.spawn" + f for f in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
SHELLS = ("sh", "bash", "zsh", "dash", "cmd", "powershell", "pwsh", "env")

# (file, function, why): a call the rule refuses, and that stays.
EXCEPTIONS = [
    ("check_facts.py", "git", "the engine copies this one file, with nothing of DAW beside it "
                              "(#150); it keeps the rule by itself"),
    ("daw_tests.py", "run", "the project's own test command, `tests.local.command`"),
    ("daw_verify.py", "_check_receipt", "one of DAW's validators, with this Python"),
    ("headless.py", "run", "the coding tool of the run, as its adapter's recipe names it"),
]

# ── What each function that asks does when it could not ask ──────────────────

PROTECTS, REPORTS, NOTICE = "protects", "reports", "notice"
ASKERS = {"git", "gh", "az", "toplevel", "branch", "remote_url", "commit", "head", "file_at",
          "holds", "has_commit", "default_branch"}
# Functions that only pass a question on: who calls them is who asks.
WRAPPERS = {
    "daw_blocks.py": {"_git", "_must", "_names", "_holds"},
    "daw_specs.py": {"_git"},
    "forge.py": {"_asked", "_gh_call", "_az_call", "_gh_api"},
}


def _kinds(**files):
    out = {}
    for kind, listed in files.items():
        for name, functions in listed.items():
            out.update({(name, f): kind for f in functions.split()})
    return out


ASKS = _kinds(
    # A guard, a gate, or a step that looks before it writes or cleans: it
    # refuses, or raises for the step that called it to refuse.
    protects={
        "daw_blockers.py": "Asker._has_registry",
        "daw_blocks.py": "_worktrees _Blocks._has _Blocks._save _Blocks._changed "
                         "_Blocks._put_back _Blocks._attempt _Blocks._commit _Blocks._check_start "
                         "_Blocks._unjudged _Blocks._worktree _Blocks._hand_on _Blocks._remove "
                         "_Blocks._integrate _Blocks._clash _Blocks._undo for_session",
        "daw_coverage.py": "merge_base changed_lines measure_base base_floor",
        "daw_lease.py": "has_origin _ls_remote _fetch push state_at fetch_heartbeat "
                        "ticket_branch remote_heads ticket_ref ticket_worktree _checkout "
                        "apart _catch_up _commit checkpoint release_committed",
        "daw_levels.py": "_changed _tests _at_head",
        "daw_run.py": "scrub_changes",
        "daw_specs.py": "_blob_at _commit_at _listed_at _archived_here _approved _index_entries "
                        "_stage _index_as _not_ignored _in_index _not_by_hand _way_back "
                        "_merge_head _base_now _as_staged _in_conflict _files_sealed _files_at "
                        "_changed _described_at",
        "daw_state.py": "current_branch",
        "daw_steps.py": "changed _differ _gained left_out",
        "daw_tickets.py": "load_notes load_prd _workspace_clone probe fetch names_at load load_all _author "
                          "_signs _commit _push repo_name inside_checkout unpublished",
        "daw_verify.py": "_registry",
        "daw_whole.py": "_at_the_tip _on_the_branch whole",
        "daw_workspace.py": "agents_text _own_slug holds_map _default_branch _from_clone",
        "family_catalog.py": "write_members _standing bootstrap _push_map _map_pull_request",
        "family_index_pr.py": "_ws_slug publish _leash merge _row_ticket update_row",
        "hook-gate.py": "staged_ticket_folder_altered",
        "ticket_worktree.py": "_toplevel _worktrees _default_ref open_wt close_wt",
        "transition.py": "signing_blocked _commit_folder _commit_and_push _settle_closed_folders "
                         "_default_branch _open_branch _resume_checkout _pre_pause_header",
        "validate-transition.py": "_branch_insertions _commit_evidence_missing "
                                  "_specs_uncommitted _pr_evidence_missing "
                                  "_journal_prefix_rewritten",
    },
    # A step that tells: it says that it could not look. `forge.py` answers
    # NO_VERDICT with the reason, and who asked it does what its own kind says.
    reports={
        "daw_lease.py": "describe",
        "daw_list.py": "is_clone main",
        "family_catalog.py": "fetch_remote candidate_repos sweep_repo _forge_head_sha _diff_files",
        "family_impact.py": "_fetch _default_branch _read_clone _standing_repo_freshness",
        "family_next.py": "_read_index main",
        "forge.py": "resolve known _target _gh_list _gh_view _gh_mine _az_list _az_view _az_mine "
                    "_gh_head _gh_file _az_file _az_default_branch _az_ref _gh_file_at "
                    "_az_file_at _gh_facts _az_facts _gh_merged_page _az_merged_page _gh_repos _az_repos _gh_tarball "
                    "_az_zip create_issue _gh_issue_type issue_view _gh_blockers _az_related",
        "session-boot.py": "awaiting_review",
    },
    # It never blocks: it says so, and goes on.
    notice={
        "daw_coverage.py": "_drop_worktree",
        "daw_lease.py": "local_heartbeat beat delete_heartbeat undo_index _undo _drop_apart",
        "daw_receipt.py": "_git_config",
        "family_index_pr.py": "_catch_up",
        "hook-gate.py": "consume_spent_merge consume_spent_proposal",
        "ticket_worktree.py": "_forget",
        "transition.py": "_back_to_default _undo_resume_checkout",
        "validate-transition.py": "source_changed_in_no_source_phase",
    },
)


# ── Reading a file ───────────────────────────────────────────────────────────

def functions(tree):
    """[(first line, last line, name)] of the outermost functions, a method as
    `Class.method`: a function inside another one is the outer's."""
    out = []
    for node in tree.body:
        inside = [(node, "")] if not isinstance(node, ast.ClassDef) else [
            (sub, node.name + ".") for sub in node.body]
        out += [(sub.lineno, sub.end_lineno, prefix + sub.name) for sub, prefix in inside
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return out


def function_at(spans, line):
    return next((name for first, last, name in spans if first <= line <= last), "<module>")


def _dotted(node, names):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    parts.append(names.get(node.id, node.id) if isinstance(node, ast.Name) else "")
    return ".".join(reversed(parts))


def _imported(tree):
    """{the name used here: what it is}, for an import under another name."""
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update({one.asname: one.name for one in node.names if one.asname})
        elif isinstance(node, ast.ImportFrom):
            names.update({one.asname or one.name: "%s.%s" % (node.module or "", one.name)
                          for one in node.names})
    return names


def _program(call, starter):
    """The program a call starts, as the source writes it, or None."""
    given = call.args[0] if call.args else next(
        (k.value for k in call.keywords if k.arg == "args"), None)
    if any(k.arg == "shell" for k in call.keywords):
        return None
    if starter.startswith("os.spawn"):                      # its first argument is a mode
        given = call.args[1] if len(call.args) > 1 else None
    while isinstance(given, ast.BinOp):                     # ["git", ...] + args
        given = given.left
    first = given.elts[0] if isinstance(given, (ast.List, ast.Tuple)) and given.elts else given
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value.split():
        word = first.value.split()[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        return None if word in SHELLS else word.rsplit(".", 1)[0] if "." in word else word
    if isinstance(first, ast.Attribute) and _dotted(first, {}) == "sys.executable":
        return "python"
    return None


def starts(source):
    """[(line, program or None, function)]: every call of `source` that starts
    a program; one named without being called has no program to read."""
    tree = ast.parse(source)
    names, spans, found, called = _imported(tree), functions(tree), [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _dotted(node.func, names) in STARTERS:
            called.add(node.func)
            found.append((node.lineno, _program(node, _dotted(node.func, names))))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)) and node not in called \
                and _dotted(node, names) in STARTERS:
            found.append((node.lineno, None))
        elif isinstance(node, ast.ImportFrom) and any(
                one.name == "*" and node.module in ("subprocess", "os", "pty")
                for one in node.names):
            found.append((node.lineno, None))
    return [(line, program, function_at(spans, line)) for line, program in sorted(
        set(found), key=lambda pair: (pair[0], str(pair[1])))]


def asking(source, name):
    """{function: the first line where it asks} of a file."""
    tree = ast.parse(source)
    spans, out = functions(tree), {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "ask"
                and f.attr in ASKERS) or (isinstance(f, ast.Name)
                                          and f.id in WRAPPERS.get(name, ())):
            who = function_at(spans, node.lineno)
            if who not in WRAPPERS.get(name, ()):
                out[who] = min(node.lineno, out.get(who, node.lineno))
    return out


_SPANS = {}


def askers(frame):
    """[(file, function)] of `daw/scripts/` a running question comes through,
    the nearest first: neither `ask.py`'s nor a wrapper."""
    found = []
    while frame is not None:
        path = os.path.abspath(frame.f_code.co_filename)
        name = os.path.basename(path)
        if os.path.dirname(path) == SCRIPTS and name != "ask.py":
            if path not in _SPANS:
                with open(path, encoding="utf-8") as fh:
                    _SPANS[path] = functions(ast.parse(fh.read()))
            who = function_at(_SPANS[path], frame.f_lineno)
            if who not in WRAPPERS.get(name, ()):
                found.append((name, who))
        frame = frame.f_back
    return found


def _files(top):
    for name in sorted(os.listdir(top)):
        if name.endswith(".py") and name != "ask.py":
            with open(os.path.join(top, name), encoding="utf-8") as fh:
                yield name, fh.read()


def problems(top, exceptions):
    """What is wrong in `top`, a sentence each."""
    said, needed = [], set()
    for name, source in _files(top):
        for line, program, function in starts(source):
            if program is not None and program not in USE:
                continue
            if any((name, function) == e[:2] for e in exceptions):
                needed.add((name, function))
                continue
            said.append("daw/scripts/%s:%d: %s outside ask.py: %s" % (
                name, line, "`%s` is started" % program if program
                else "a program is started that cannot be read from here,",
                "use " + USE[program] if program else UNREAD))
    return said + ["daw/scripts/%s: `%s` starts nothing the rule refuses any more: take it out of "
                   "EXCEPTIONS" % e[:2] for e in exceptions if e[:2] not in needed]


def unlisted(top, asks):
    """The functions that ask and are not in `asks`, and the ones listed that
    ask nothing any more, a sentence each."""
    said, there = [], set()
    for name, source in _files(top):
        for function, line in sorted(asking(source, name).items()):
            there.add((name, function))
            if (name, function) not in asks:
                said.append("daw/scripts/%s:%d: `%s` asks, and ASKS does not say what it does when "
                            "it could not ask: `protects`, `reports` or `notice`"
                            % (name, line, function))
    return said + ["daw/scripts/%s: `%s` asks nothing any more: take it out of ASKS" % key
                   for key in sorted(asks) if key not in there]


# ── C6 ───────────────────────────────────────────────────────────────────────

def test_c6_git_and_the_forges_are_started_by_ask_and_the_exceptions():
    said = problems(SCRIPTS, EXCEPTIONS)
    assert not said, "\n" + "\n".join(said)


def test_c6_every_function_that_asks_says_what_it_does_when_it_could_not():
    said = unlisted(SCRIPTS, ASKS)
    assert not said, "\n" + "\n".join(said)


def test_c6_every_exception_says_why():
    assert all(why.strip() for _, _, why in EXCEPTIONS)


# Each way to start one, the line it is on, and the program that can be read.
WAYS = [
    ("import subprocess\n\nsubprocess.run(['git', 'status'])\n", 3, "git"),
    ("import subprocess as sp\nsp.Popen(['gh', 'pr'] + more)\n", 2, "gh"),
    ("from subprocess import run as go\ngo(('/usr/bin/az', 'x'))\n", 2, "az"),
    ("import subprocess\nsubprocess.check_output(args=['git.exe'])\n", 2, "git"),
    ("import os\nos.system('git status | cat')\n", 2, "git"),
    ("import os\nos.popen('gh pr list')\n", 2, "gh"),
    ("import os\nos.execvp('az', ['az'])\n", 2, "az"),
    ("import os\nos.spawnlp(os.P_WAIT, 'git', 'git')\n", 2, "git"),
    ("import subprocess\nsubprocess.run(argv)\n", 2, None),
    ("import subprocess\nsubprocess.run([tool, 'x'])\n", 2, None),
    ("import subprocess\nsubprocess.run(['sh', '-c', 'git status'])\n", 2, None),
    ("import subprocess\nsubprocess.run('ls', shell=True)\n", 2, None),
    ("import subprocess\nstart = subprocess.run\n", 2, None),
    ("from subprocess import *\n", 1, None),
]


@pytest.mark.parametrize("source, line, program", WAYS)
def test_c6_each_way_to_start_one_is_refused_naming_file_line_and_what_to_use(tmp_path, source,
                                                                              line, program):
    (tmp_path / "new.py").write_text(source, encoding="utf-8")
    said, = problems(str(tmp_path), [])
    assert said.startswith("daw/scripts/new.py:%d: " % line), said
    assert ("`%s` is started" % program in said and "use `ask.%s(" % program in said) if program \
        else ("cannot be read" in said and "ask.py" in said), said


def test_c6_another_program_and_the_ones_ask_starts_pass(tmp_path):
    (tmp_path / "new.py").write_text(
        '"""It never runs subprocess.run(["git"])."""\nimport subprocess, sys, ask\n'
        "subprocess.run(['ps', '-o'])\nsubprocess.call([sys.executable, 'x'])\n"
        "ask.git('.', 'status')\nask.gh('.', 'pr')\n", encoding="utf-8")
    (tmp_path / "ask.py").write_text("import subprocess\nsubprocess.run(['git'])\n")
    assert problems(str(tmp_path), []) == []


def test_c6_an_exception_covers_its_function_and_one_nobody_needs_is_refused(tmp_path):
    (tmp_path / "a.py").write_text("import subprocess\n\n\ndef one():\n    subprocess.run(['git'])\n"
                                   "\n\ndef two():\n    subprocess.run(['git'])\n")
    one = ("a.py", "one", "why")
    said, = problems(str(tmp_path), [one])
    assert said.startswith("daw/scripts/a.py:9: `git` is started")
    said = problems(str(tmp_path), [one, ("a.py", "two", "why"), ("a.py", "gone", "why"),
                                    ("b.py", "one", "why")])
    assert [s.split(" starts nothing")[0] for s in said] == ["daw/scripts/a.py: `gone`",
                                                             "daw/scripts/b.py: `one`"]


def test_c6_a_function_that_asks_and_is_not_listed_is_refused(tmp_path):
    (tmp_path / "a.py").write_text(
        "import ask\n\n\nclass Step:\n    def look(self):\n"
        "        def inner():\n            return ask.head('.')\n        return inner()\n")
    said, = unlisted(str(tmp_path), {})
    assert said.startswith("daw/scripts/a.py:7: `Step.look` asks"), said
    listed = {("a.py", "Step.look"): PROTECTS}
    assert unlisted(str(tmp_path), listed) == []
    said, = unlisted(str(tmp_path), {**listed, ("a.py", "gone"): NOTICE})
    assert "`gone` asks nothing any more" in said
