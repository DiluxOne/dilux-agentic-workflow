"""#286: a changed screen owes an e2e test before VERIFY closes.

In a repository with `tests.levels.e2e` set up, a screen is a changed file that
its `asks` matches and that is no test. `daw_levels.screen_missing` says that no
test of that level goes with it: none added or edited under its `paths`, and
none there already that the Spec marks `(e2e)`. The edge VERIFY -> CLOSEOUT asks
it of the working tree, through `transition.py` and both hooks, and `daw verify`
of the commits alone, as `V9-screen`.

One DOC is walked by the real scripts, in a repository with a bare `origin`, and
`daw verify` runs on a clone, as CI does. The rest are walked by hand. No model
and no forge.
"""
import importlib.util
import json
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name):
    spec = importlib.util.spec_from_file_location("steps_screen_" + name,
                                                  os.path.join(ROOT, "tests", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = _load("test_steps_real")            # a ticket walked by hand, and what changed in it
S, P, D, vt = R.S, R.P, R.D, R.vt
SCREEN, E2E, UNIT = "src/web/page.tsx", "e2e/page.spec.ts", "src/web/page.test.tsx"
LEVELS = """version: 2
tests:
  local:
    command: "true"
    paths: ["checks/**"]
  levels:
    unit:
      paths: ["src/**/*.test.tsx", "tests/**"]
    e2e:
      asks: ["src/web/**", "docs/site/**"]
      paths: ["e2e/**"]
"""
SPEC = "docs/daw/specs/spec-TASK-007.md"
SAID = "no test of the level `e2e` goes with it"
SHOWS = "test('shows the page', async () => {})\n"


def missing(repo, state, commits=False):
    """The answer, "" when nothing is missing. Asked for inside a test: without
    the rule the test fails an assertion."""
    import daw_levels
    assert hasattr(daw_levels, "screen_missing"), "daw_levels has no `screen_missing`"
    return daw_levels.screen_missing(str(repo), state, commits) or ""


def spec(*tests, files=("src/list.py",)):
    """A Spec of one block, each of `tests` a bullet of its Required tests."""
    return "# Spec\n\n## Block 1: It\n\n**Files**\n%s\n**Required tests**\n%s" % (
        "".join("- `%s` (new): it\n" % f for f in files), "".join("- [ ] %s\n" % t for t in tests))


def configured(root, config=LEVELS):
    """The ticket's branch again, from a default branch with this config, a
    screen and an e2e test of it."""
    P.git(root, "checkout", "-q", "main")
    P.write(root, ".daw/config.yml", config)
    P.write(root, SCREEN, "export const page = 1\n")
    P.write(root, E2E, SHOWS)
    R.committed(root, "the page")
    P.git(root, "checkout", "-q", "-B", "chore/it")
    return root


@pytest.fixture()
def web(tmp_path, monkeypatch):
    return configured(R.project.__wrapped__(tmp_path, monkeypatch))


def in_verify(repo, **more):
    return R.in_code(repo, "VERIFY", **more)


def closing(old):
    """The write that closes VERIFY, as a hand would write it."""
    return S.moved(old, "CLOSEOUT", passed=S.whys("TASK", "verify"))


def edited(repo, rel=SCREEN):
    P.write(repo, rel, "export const page = 2\n")


# ── C6: VERIFY does not close on a screen with no e2e test ───────────────────

@pytest.fixture(scope="module")
def walked(tmp_path_factory):
    """A DOC over a page of the site, walked by the real scripts to VERIFY with
    every gate passed. Its page is a screen, and no e2e test goes with it."""
    base = tmp_path_factory.mktemp("screen")
    with pytest.MonkeyPatch.context() as mp:
        walk = S.G.opener()
        make = walk.make_repo

        def made(where):
            repo = make(where)
            P.write(repo, ".daw/config.yml", LEVELS)
            P.write(repo, E2E, SHOWS)
            walk.git(repo, "add", "-A")
            walk.git(repo, "commit", "-q", "-m", "the levels")
            walk.git(repo, "push", "-q", "origin", "main")
            return repo
        walk.make_repo = made
        repo = S.G.in_classify(base, mp, walk, S.DOC)
        S.opened(walk, repo, "DOC", "--file", "docs/site/index.md")
        for phase in ("PLAN", "CODE"):
            walk.ok(S.edge(walk, repo, phase))
        P.write(repo, "docs/site/index.md", "# The site\n")
        S.documents(walk, repo, S.DOC)
        walk.commit_docs(repo, "docs: the site")
        walk.ok(S.edge(walk, repo, "VERIFY"))
    return base


def v9(repo):
    """`daw verify`'s rows of the rule, `[(verdict, what it says)]`."""
    r = D.verify(repo, "--json", branch=S.G.TYPES["DOC"][2], today=None)
    return [(c["verdict"], c["reason"]) for c in json.loads(r.stdout)["checks"]
            if c["rule"] == "V9-screen"]


def test_c6_verify_closes_only_once_an_e2e_test_goes_with_the_screen(walked, tmp_path,
                                                                     monkeypatch):
    repo = R.V.copy_of(walked, tmp_path, monkeypatch)
    before = S.G.saved_state(repo, S.DOC)
    assert before["phase"] == "VERIFY"
    r = R.to(repo, "CLOSEOUT")
    assert r.returncode == 2 and S.G.saved_state(repo, S.DOC) == before, r.stdout + r.stderr
    for said in (SAID, "`docs/site/index.md`", "`src/web/**`", "`docs/site/**`", "`e2e/**`",
                 "Go back to CODE and add or edit one", "go back to PLAN and mark"):
        assert said in r.stderr, r.stderr
    # The pull request is not ready either, whatever its phase.
    there = R.ci(repo, tmp_path, S.G.TYPES["DOC"][2])
    # What a build leaves in the checkout is no test of it.
    P.write(there, "e2e/left.feature", OUTLINE)
    (verdict, why), = v9(there)
    assert verdict == "FAIL" and why in r.stderr, why
    # A Spec that marks the test that is there is enough, for both.
    P.write(repo, "docs/daw/specs/spec-%s.md" % S.DOC,
            spec("`%s::shows the page` (e2e)" % E2E, files=("docs/site/index.md",)))
    P.git(repo, "add", "docs/daw")
    P.git(repo, "commit", "-q", "-m", "docs: the spec")
    R.P.ok(R.to(repo, "CLOSEOUT"))
    S.G.hooks_pass(repo)
    P.git(repo, "push", "-q", "origin", "HEAD")
    P.git(there, "fetch", "-q", "origin")
    P.git(there, "checkout", "-q", "--detach", "origin/" + S.G.TYPES["DOC"][2])
    assert [verdict for verdict, _ in v9(there)] == ["PASS"]


@pytest.fixture()
def receipts_given(monkeypatch):
    """Every gate has its receipt: what is left to ask is the edge."""
    for gate in vt.GATE_EVIDENCE:
        monkeypatch.setitem(vt.GATE_EVIDENCE, gate, lambda *_: None)


def test_c6_a_state_written_by_hand_is_refused_by_both_hooks(web, receipts_given):
    code = R.in_code(web, gates={"tests": True, "sast": True})
    old = S.moved(code, "VERIFY")
    S.documents(P, web, "TASK-007")
    edited(web)
    # The edge into VERIFY does not ask it, nor does the one back to CODE.
    for before, after in ((code, old), (old, dict(S.moved(old, "CODE"), gates={}))):
        assert S.pre(web, before, after) == "", after["phase"]
    assert R.lands(web, old) == ""
    for why in (S.pre(web, old, closing(old)), R.lands(web, closing(old))):
        assert SAID in why and "`%s`" % SCREEN in why, why
    P.write(web, E2E, SHOWS + "test('shows it again', async () => {})\n")
    for why in (S.pre(web, old, closing(old)), R.lands(web, closing(old))):
        assert SAID not in why, why


def test_c6_a_step_the_ticket_owes_is_refused_before_it(web):
    """Going back for it may change the rest."""
    old = in_verify(web, gates={"verify": True})
    edited(web)
    R.sensitive(web)
    # This edge passed it, or an earlier one did.
    for new, said in ((closing(old), "it passes `verify`"),
                      (S.moved(old, "CLOSEOUT"), "DEFINE->PLAN was taken")):
        why = S.pre(web, old, new)
        assert said in why and SAID not in why, why


# ── What a screen is ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("command, screens", [
    ("echo 'x' >> src/web/page.tsx", ["src/web/page.tsx"]),
    ("echo 'x' > src/web/new.css", ["src/web/new.css"]),
    ("git rm -q src/web/page.tsx", ["src/web/page.tsx"]),
    ("git mv src/web/page.tsx src/page.tsx", ["src/web/page.tsx"]),
    ("git mv src/old.py src/web/old.py", ["src/web/old.py"]),
    ("echo 'x' >> src/list.py", []),
    ("echo 'x' > src/web/page.test.tsx", []),
    ("mkdir checks && echo 'x' > checks/web.py", []),
])
def test_a_screen_is_a_changed_file_asks_matches_and_no_test(web, command, screens):
    state = in_verify(web)
    assert missing(web, state) == ""
    R.shell(web, command)
    why = missing(web, state)
    assert (SAID in why) is bool(screens), why
    for rel in screens:
        assert "`%s`" % rel in why, why
    R.committed(web, "feat: it")
    assert missing(web, state, commits=True) == why


def test_a_test_that_asks_matches_is_no_screen(tmp_path, monkeypatch):
    """`tests.local.paths` and the `paths` of every level, inside what `asks` names."""
    web = configured(R.project.__wrapped__(tmp_path, monkeypatch), LEVELS.replace(
        '["checks/**"]', '["src/web/checks/**"]').replace('["e2e/**"]', '["src/web/e2e/**"]'))
    state = in_verify(web)
    for rel in ("src/web/checks/a.py", UNIT, "src/web/e2e/pages.ts"):
        P.write(web, rel, "x = 1\n")
        assert missing(web, state) == "", rel
    edited(web)
    assert "`%s`" % SCREEN in missing(web, state)


def test_what_the_default_branch_brings_is_no_screen_of_the_ticket(web):
    state = in_verify(web)
    R.main_moves(web, SCREEN)
    P.git(web, "merge", "-q", "--no-commit", "--no-ff", "main")
    assert missing(web, state) == ""
    P.git(web, "commit", "-q", "-m", "merge main")
    assert missing(web, state) == "" == missing(web, state, commits=True)
    # Nor is an e2e test that it brings one of the ticket's.
    edited(web)
    R.committed(web, "feat: the page")
    R.main_moves(web, "e2e/theirs.feature")
    P.git(web, "merge", "-q", "--no-edit", "main")
    assert SAID in missing(web, state)


# ── What a test of that level is ─────────────────────────────────────────────

OUTLINE = "Feature: the page\n  Scenario: it shows\n"


@pytest.mark.parametrize("command, counts, says", [
    ("echo \"test('again', () => {})\" >> e2e/page.spec.ts", True, ""),
    ("echo \"test('new', () => {})\" > e2e/new.spec.ts", True, ""),
    ("printf 'def test_new():\\n    pass\\n' > e2e/test_new.py", True, ""),
    ("echo 'Feature: it' > e2e/new.feature", True, ""),
    ("git mv e2e/page.spec.ts e2e/home.spec.ts", True, ""),
    ("git rm -q e2e/page.spec.ts", False, ""),
    ("echo \"test.skip('later', () => {})\" > e2e/page.spec.ts", False,
     "`e2e/page.spec.ts` has no test that is not skipped"),
    ("echo 'export const go = 1' > e2e/go.ts", False, "`e2e/go.ts` has no test"),
    ("echo 'def test_new(:' > e2e/test_new.py", False, "`e2e/test_new.py` cannot be read: line 1"),
    ("mkdir tests && echo \"test('new', () => {})\" > tests/new.test.tsx", False, ""),
    ("ln -s ../outside.feature e2e/new.feature && echo 'Feature: it' > outside.feature", False, ""),
])
def test_an_added_or_edited_test_counts_when_it_is_there_and_not_skipped(web, command, counts,
                                                                         says):
    state = in_verify(web)
    edited(web)
    assert SAID in missing(web, state)
    R.shell(web, command)
    why = missing(web, state)
    assert (why == "") is counts and says in why, why
    # Of the commits alone, not until it is committed.
    P.git(web, "add", SCREEN)
    P.git(web, "commit", "-q", "-m", "feat: the page", "--", SCREEN)
    assert SAID in missing(web, state, commits=True)
    R.committed(web, "test: it")
    assert missing(web, state, commits=True) == why


def test_an_unread_file_that_was_removed_is_no_test(web):
    P.git(web, "checkout", "-q", "main")
    P.write(web, "e2e/old.feature", OUTLINE)
    R.committed(web, "an outline")
    P.git(web, "checkout", "-q", "-B", "chore/it")
    state = in_verify(web)
    edited(web)
    P.git(web, "rm", "-q", "e2e/old.feature")
    assert SAID in missing(web, state)
    R.committed(web)
    assert SAID in missing(web, state, commits=True)


@pytest.mark.parametrize("name", ["spec", "fix"])
@pytest.mark.parametrize("mark, counts", [
    ("`e2e/page.spec.ts::shows the page` (e2e)", True),
    ("`./e2e/page.spec.ts::shows the page` (e2e)", True),
    ("`e2e/outline.feature::it shows` (e2e)", True),
    ("`e2e/outline.feature::it hides` (e2e)", False),
    ("`e2e/page.spec.ts::shows the page` (unit)", False),
    ("`e2e/page.spec.ts::shows the page`", False),
    ("`e2e/page.spec.ts::hides the page` (e2e)", False),
    ("`e2e/page.spec.ts::was there` (e2e)", False),
    ("`e2e/page.spec.ts::comes later` (e2e)", False),
    ("`e2e/gone.spec.ts::shows the page` (e2e)", False),
    ("`src/web/page.test.tsx::shows the page` (e2e)", False),
    ("`e2e/../src/web/page.test.tsx::shows the page` (e2e)", False),
    ("`e2e/link.spec.ts::shows the page` (e2e)", False),
    ("`e2e/linked/page.spec.ts::shows the page` (e2e)", False),
    ("`e2e/broken.py::test_it` (e2e)", False),
])
def test_a_marked_test_counts_when_it_is_there_and_not_skipped(web, name, mark, counts):
    """Nothing of the change touches it: the mark says that it covers the screen."""
    P.git(web, "checkout", "-q", "main")
    P.write(web, E2E, SHOWS + "// test('was there', () => {})\ntest.skip('comes later', () => {})\n")
    P.write(web, "e2e/outline.feature", OUTLINE)
    P.write(web, "e2e/broken.py", "def test_it(:\n")
    P.write(web, UNIT, SHOWS)
    P.write(web, "other/page.spec.ts", SHOWS)
    os.symlink("page.spec.ts", web / "e2e/link.spec.ts")
    os.symlink("../other", web / "e2e/linked")
    R.committed(web, "more tests")
    P.git(web, "checkout", "-q", "-B", "chore/it")
    state = in_verify(web)
    edited(web)
    P.write(web, "docs/daw/specs/%s-TASK-007.md" % name, spec(mark) if name == "spec" else
            "# The fix\n\n## Tests\n- %s\n" % mark)
    why = missing(web, state)
    assert (why == "") is counts, why
    R.committed(web)
    assert missing(web, state, commits=True) == why


def test_a_marked_test_with_no_file_is_looked_for_in_the_files_of_its_block(web):
    state = in_verify(web)
    edited(web)
    P.write(web, SPEC, spec("`shows the page` (e2e)"))
    assert SAID in missing(web, state)
    P.write(web, SPEC, spec("`shows the page` (e2e)", files=("src/list.py", E2E)))
    assert missing(web, state) == ""
    # The commits hold no Spec that says so yet.
    P.git(web, "commit", "-q", "-m", "feat: it", "--", SCREEN)
    assert SAID in missing(web, state, commits=True)


# ── Where it is asked ────────────────────────────────────────────────────────

@pytest.mark.parametrize("config", [
    "version: 2\n",
    LEVELS.replace('      asks: ["src/web/**", "docs/site/**"]\n', ""),
    LEVELS.replace('      paths: ["e2e/**"]\n', '      ticket: "FEAT-012"\n'),
    LEVELS[:LEVELS.index("    e2e:")],
    LEVELS[:LEVELS.index("    e2e:")] + '    e2e:\n      none: "it has no screen"\n',
], ids=["no-levels", "no-asks", "no-paths", "no-e2e", "none"])
def test_a_level_that_is_not_set_up_asks_for_nothing_and_starts_no_git(tmp_path, monkeypatch,
                                                                       config):
    import ask
    web = configured(R.project.__wrapped__(tmp_path, monkeypatch), config)
    state = in_verify(web)
    edited(web)
    monkeypatch.setattr(ask, "_start", lambda *_: pytest.fail("it started git"))
    assert missing(web, state) == "" == missing(web, state, commits=True)


def test_the_levels_are_the_ones_the_ticket_recorded(web):
    state = in_verify(web)
    edited(web)
    P.write(web, ".daw/config.yml", "version: 2\n")
    assert SAID in missing(web, state)
    # A state that lost its `config` has the one its journal witnessed.
    lost = dict(state, config=None)
    assert SAID in missing(web, lost)
    # A record that is not the one the state sealed is no answer, nor is one nobody
    # witnessed.
    unknown = "whether a changed screen owes an e2e test is not known"
    other = dict(state, config={"digest": "0" * 64, "workspace_sha": None})
    assert missing(web, other).startswith(unknown)
    os.unlink(web / ".daw-journal.jsonl")
    assert missing(web, lost).startswith(unknown) and SAID in missing(web, state)


def test_a_closed_ticket_is_asked_by_what_its_last_entry_left(web):
    state = in_verify(web)
    edited(web)
    R.committed(web)
    done = dict(S.moved(dict(closing(state)), "IDLE"), gates={}, **dict.fromkeys(
        ("ticket", "tier", "graph", "steps", "config", "what")))
    assert SAID in missing(web, done, commits=True)
    P.write(web, SPEC, spec("`%s::shows the page` (e2e)" % E2E))
    R.committed(web, "docs: the spec")
    assert missing(web, done, commits=True) == ""


def test_a_ticket_of_version_1_is_asked_nothing_new(web):
    import daw_verify
    old = S.state("VERIFY", ticket="FEAT-001", tier="FEATURE", history=[
        S.entry("IDLE", "CLASSIFY", ticket="FEAT-001"),
        S.entry("CODE", "VERIFY", ticket="FEAT-001", tier="FEATURE")])
    edited(web)
    last = S.entry("VERIFY", "CLOSEOUT", ticket="FEAT-001", tier="FEATURE")
    graph = vt.graph_for(S.GRAPH, old)
    assert vt.passed_refusal(str(web), dict(old, phase="CLOSEOUT", history=old["history"] + [last]),
                             graph, [last]) is None
    run = daw_verify.Run(True)
    missing(web, in_verify(web))
    daw_verify._check_screen(run, str(web), "FEAT-001", old)
    assert run.checks == []


def test_git_not_answering_is_no_unchanged_screen(web, monkeypatch):
    import ask
    import daw_verify
    state, real = in_verify(web), ask._start
    edited(web)
    P.write(web, E2E, SHOWS + SHOWS)
    R.committed(web)
    assert missing(web, state) == "" == missing(web, state, commits=True)

    def refuses(word):
        monkeypatch.setattr(ask, "_start", lambda argv, *rest: (
            (None, None, None, "it was made to fail") if word in argv else real(argv, *rest)))

    for word, asked in (("diff", (False, True)), ("ls-tree", (True,)), ("show", (True,))):
        refuses(word)
        for commits in asked:
            with pytest.raises(ask.CouldNotAsk, match="it was made to fail"):
                missing(web, state, commits)
        run = daw_verify.Run(True)
        daw_verify._check_screen(run, str(web), "TASK-007", state)
        assert [(c["rule"], c["verdict"]) for c in run.checks] == [("V9-screen", "NO VERDICT")]
        assert "made to fail" in run.checks[0]["reason"]


def test_the_refusal_is_one_line_with_a_few_names(web):
    state = in_verify(web)
    for n in range(25):
        P.write(web, "src/web/p%02d.css" % n, "x\n")
    P.write(web, "src/web/a\x1bb`c.css", "x\n")
    why = missing(web, state)
    assert "`src/web/a\ufffdb'c.css`" in why and "`, `src/web/p18.css` and 6 more" in why, why
    assert "\n" not in why


def test_it_is_asked_of_the_folder_daw_is_in(web):
    """A project in a folder of its repository: its globs are the folder's."""
    sub = web / "packages" / "shop"
    sub.mkdir(parents=True)
    P.write(sub, ".daw/config.yml", LEVELS)
    state = in_verify(sub)
    edited(sub)
    assert "`%s`" % SCREEN in missing(sub, state)
    P.write(sub, E2E, SHOWS)
    assert missing(sub, state) == ""
    R.committed(sub)
    assert missing(sub, state, commits=True) == ""
    subprocess.run(["git", "-C", str(sub), "rm", "-q", "-f", E2E], check=True)
    R.committed(sub, "gone")
    assert SAID in missing(sub, state, commits=True)
