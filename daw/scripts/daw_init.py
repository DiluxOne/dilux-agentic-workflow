#!/usr/bin/env python3
"""daw-init, the mechanical half: writes `.daw/config.yml`, and asks nothing.

The skill (`skills/daw-init/SKILL.md`) talks to the person; this does the work,
deterministically, and is what the tests call — the same split as
`daw-family-impact` and `family_impact.py`.

    daw_init.py --repo . [--force]
    daw_init.py --repo . --family alone|family [--workspace <slug>] [--owners <@team>] [--force]
    daw_init.py --repo . --tests yes
    daw_init.py --repo . [--tests yes] --levels yes
    daw_init.py --repo . --registry

Every run also proposes `tests.local`, the command DAW runs the project's
tests with (#114), from the repository's files: `pyproject.toml`,
`pytest.ini`, `setup.cfg` or `conftest.py` is pytest; `go.mod` is `go test`;
a `package.json` with a `test` script is `npm test`. It prints the proposal
and writes nothing; `--tests yes`, once the person confirmed it, adds it to
`.daw/config.yml` (creating the file, or moving a `version: 1` one to
`version: 2`). With no match it proposes nothing and says so.

With it comes `tests.coverage` (#155) when the coverage tool is recognised:
`pytest-cov` named in `pyproject.toml`, `setup.cfg`, `requirements*.txt` or
`tox.ini` adds `--cov --cov-branch --cov-report=xml:coverage.xml` to the
command and proposes `coverage.xml` in Cobertura; a coverage provider in
`package.json` (`@vitest/coverage-*`, jest's `collectCoverage`, `c8`, `nyc`)
proposes `coverage/lcov.info` in LCOV, with `--coverage` and the lcov reporter
added for vitest and jest. Floor 90. Nothing for a tool it does not recognise
(Go's cover profile is neither format), and it never installs anything.

And `tests.levels` (#250), from the folders that are there: `tests/<level>/` or
`test/<level>/` for `unit`, `integration` and `e2e`, and `e2e/` for `e2e`, with
the command of the `tests.local` proposal, or Playwright's for an `e2e` beside a
`playwright.config.*`. It proposes no `asks` and no `none`: which files ask for
a level, and why one is not needed, are the person's to say. `--levels yes`
writes it, under the `tests:` the file has or as a new one; with `--tests yes`
in the same run, both, tests first.

`--registry` creates the ticket registry (#106), the branch `daw/tickets` on
the registry's remote (this repository's origin, or the workspace's in a
family), when it is missing: an orphan commit holding `daw/tickets/README.md`,
pushed without force, by the same function `daw new` uses. It then prints the
protection to apply on the forge (no force push, no deletion, no pull request
required), and changes none of it: that is the person's step.

`--family family --workspace <slug>` records the workspace in the `## Repo
family` section of AGENTS.md (the Field/Value table, Family and Workspace) and
prints how to protect the workspace's `.daw/config.yml`, which is the
organization level of every member: a CODEOWNERS line on GitHub
(`owner/repo`), the steps of a required-reviewer branch policy on Azure DevOps
(`org/project/repo`). It prints the proposal and runs no forge CLI: changing a
forge's protection is the person's step. `--family alone` records nothing: the
repository's own file is its organization level.

There is no format to choose: a new ticket's what is an OpenSpec change (#101),
recorded in the ticket's state, so the file holds `version: 1` and the
settings the project sets by hand later.

In a repository with no `openspec/` it creates OpenSpec's layout —
`openspec/project.md`, `openspec/specs/`, `openspec/changes/` — so the first
change has somewhere to go, and suggests `openspec init` for OpenSpec's own
agent files, which stays the user's step. Offline and deterministic: it starts
no other program and reaches no network. An `openspec/` that exists, in any
shape, is never touched.

It writes only inside the repository: `.daw/config.yml`, and `openspec/` when
it creates one. What it wrote
is read back through `daw_config`, the one reader, so a file this leaves behind
is one the schema accepts. An existing config is never overwritten without
`--force`, and never while a ticket is running: the settings decide which rules
the ticket is held to, and they do not change under it.

Exit: 0 = written · 1 = refused (nothing written) · 2 = what was written does
not validate.
"""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_config  # noqa: E402 — same directory, resolved above
import daw_levels  # noqa: E402

HEADER = ("# DAW's settings for this project, validated against daw/config.schema.json.\n"
          "# Written by /daw-init; edit it between tickets, never during one.\n")


class Refused(Exception):
    """Nothing was written, and this says why."""


def _inside(repo, path):
    """`path` resolves inside `repo`: no symlink carries a write out of it."""
    real, root = os.path.realpath(path), os.path.realpath(repo)
    return real == root or real.startswith(root + os.sep)


def _phase(repo):
    """The pipeline's phase, IDLE when nothing has started, None when unreadable."""
    import daw_state
    path = daw_state.state_path(repo)
    if not os.path.exists(path):
        return "IDLE"
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return (data.get("phase") or "IDLE") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


PROJECT_MD = """# Project context

What every OpenSpec change in this repository can assume. Fill it in once; the
changes under `changes/` describe what each one adds, and `specs/` holds what
the project already does.

## Purpose

## Tech stack

## Conventions
"""
KEEP = "# Kept so git keeps the folder. OpenSpec writes here.\n"


def scaffold_openspec(repo):
    """OpenSpec's layout, when the repository has none. Returns what it made.

    Anything already named `openspec` — a folder, a file, a symlink — is left
    exactly as it is, and nothing is made.
    """
    base = os.path.join(repo, "openspec")
    if os.path.lexists(base):
        return []
    made = []
    for sub in ("specs", "changes"):
        os.makedirs(os.path.join(base, sub))
        with open(os.path.join(base, sub, ".gitkeep"), "w", encoding="utf-8") as fh:
            fh.write(KEEP)
        made.append("openspec/%s/" % sub)
    with open(os.path.join(base, "project.md"), "w", encoding="utf-8") as fh:
        fh.write(PROJECT_MD)
    made.insert(0, "openspec/project.md")
    return made


def render():
    return HEADER + "version: 1\n"


def write_config(repo, force=False):
    """Write `.daw/config.yml` and read it back. Returns its path."""
    if not os.path.isdir(repo):
        raise Refused("%s is not a directory" % repo)
    phase = _phase(repo)
    if phase != "IDLE":
        raise Refused("the pipeline is in %s, not IDLE: a ticket's settings do not change "
                      "under it. Finish or pause the ticket, then run this again"
                      % (phase or "an unreadable state"))
    folder = os.path.join(repo, ".daw")
    path = os.path.join(repo, daw_config.CONFIG)
    for p in (folder, path):
        if os.path.lexists(p) and (os.path.islink(p) or not _inside(repo, p)):
            raise Refused("%s is a symlink; the settings are written in the repository itself"
                          % os.path.relpath(p, repo))
    if os.path.lexists(path) and not force:
        raise Refused("%s already exists; pass --force to replace it" % daw_config.CONFIG)
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    # A leftover `.tmp` is removed rather than opened: if it were a symlink,
    # `open(tmp, "w")` would write through it to wherever it points.
    if os.path.lexists(tmp):
        os.remove(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(render())
    os.replace(tmp, path)
    return path


# ── the test command (#114) ──────────────────────────────────────────────────

PYTEST = {"command": "python3 -m pytest", "select": "{tests}",
          "paths": ["tests/**", "**/test_*.py", "**/*_test.py"]}
GO = {"command": "go test ./...", "select": "-run {tests}", "paths": ["**/*_test.go"]}
# jest and vitest read a positional argument as a path pattern, never a test's
# name, so the npm proposal selects by name (review of #143).
NPM = {"command": "npm test --", "select": "--testNamePattern={tests}",
       "paths": ["**/*.test.*", "**/*.spec.*"]}


def propose_tests(repo):
    """`(tests.local, why)` read from the repository's files, or `(None, None)`."""
    for name in ("pyproject.toml", "pytest.ini", "setup.cfg", "conftest.py"):
        if os.path.isfile(os.path.join(repo, name)):
            return PYTEST, name
    if os.path.isfile(os.path.join(repo, "go.mod")):
        return GO, "go.mod"
    try:
        with open(os.path.join(repo, "package.json"), encoding="utf-8") as fh:
            pkg = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError):
        pkg = None
    if isinstance(pkg, dict) and isinstance(pkg.get("scripts"), dict) \
            and isinstance(pkg["scripts"].get("test"), str):
        return NPM, "package.json's `test` script"
    return None, None


# ── the coverage report (#155) ───────────────────────────────────────────────

PYTEST_COV = " --cov --cov-branch --cov-report=xml:coverage.xml"
VITEST_COV = " --coverage --coverage.reporter=lcov"
JEST_COV = " --coverage --coverageReporters=lcov"


def _names_pytest_cov(repo):
    names = ["pyproject.toml", "setup.cfg", "tox.ini"]
    try:
        names += sorted(n for n in os.listdir(repo) if re.match(r"^requirements.*\.txt$", n))
    except OSError:
        pass
    for name in names:
        try:
            with open(os.path.join(repo, name), encoding="utf-8", errors="replace") as fh:
                if re.search(r"\bpytest[-_]cov\b", fh.read(), re.IGNORECASE):
                    return name
        except OSError:
            continue
    return None


def propose_coverage(repo, local):
    """`(tests.local, tests.coverage, why)`: the command with the coverage flags
    the recognised tool needs, and the report it then writes; `(local, None,
    None)` for a tool it does not recognise. It installs nothing."""
    if local is None:
        return None, None, None
    if local is PYTEST:
        why = _names_pytest_cov(repo)
        if why:
            return (dict(local, command=local["command"] + PYTEST_COV),
                    {"report": "coverage.xml", "format": "cobertura", "floor": 90},
                    "pytest-cov in %s" % why)
        return local, None, None
    if local is NPM:
        try:
            with open(os.path.join(repo, "package.json"), encoding="utf-8") as fh:
                pkg = json.load(fh)
        except (OSError, ValueError, UnicodeDecodeError):
            return local, None, None
        deps = {}
        for key in ("dependencies", "devDependencies"):
            if isinstance(pkg.get(key), dict):
                deps.update(pkg[key])
        script = str((pkg.get("scripts") or {}).get("test") or "")
        jest = pkg.get("jest") if isinstance(pkg.get("jest"), dict) else {}
        lcov = {"report": "coverage/lcov.info", "format": "lcov", "floor": 90}
        vitest = [d for d in deps if d.startswith("@vitest/coverage-")]
        if vitest:
            return dict(local, command=local["command"] + VITEST_COV), lcov, vitest[0]
        if jest.get("collectCoverage") is True:
            return (dict(local, command=local["command"] + JEST_COV), lcov,
                    "jest's `collectCoverage`")
        for tool in ("c8", "nyc"):
            if tool in deps or re.search(r"(^|\s)%s(\s|$)" % tool, script):
                # They wrap the runner inside the script, so the reporter is
                # theirs to set there (`--reporter=lcov`): the command stays.
                return local, lcov, "%s (run it with `--reporter=lcov`)" % tool
    return local, None, None


def render_tests(local, coverage=None):
    text = ("tests:\n  local:\n    command: %s\n    select: %s\n    paths: [%s]\n"
            % (json.dumps(local["command"]), json.dumps(local["select"]),
               ", ".join(json.dumps(p) for p in local["paths"])))
    if coverage:
        text += ("  coverage:\n    report: %s\n    format: %s\n    floor: %d\n"
                 % (json.dumps(coverage["report"]), coverage["format"], coverage["floor"]))
    return text


def _settings_file(repo):
    """`(path, text)` of `.daw/config.yml`, the text None when there is no
    file. Refused while a ticket is running, and through a symlink."""
    phase = _phase(repo)
    if phase != "IDLE":
        raise Refused("the pipeline is in %s, not IDLE: a ticket's settings do not change "
                      "under it" % (phase or "an unreadable state"))
    folder = os.path.join(repo, ".daw")
    path = os.path.join(repo, daw_config.CONFIG)
    for p in (folder, path):
        if os.path.lexists(p) and (os.path.islink(p) or not _inside(repo, p)):
            raise Refused("%s is a symlink; the settings are written in the repository itself"
                          % os.path.relpath(p, repo))
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return path, fh.read()
    except FileNotFoundError:
        return path, None


def _added(old, block):
    """`old` (None: no file yet) as a `version: 2` file with `block` at its end."""
    if old is None:
        return HEADER + "version: 2\n" + block
    return _version_2(old).rstrip("\r\n") + "\n" + block


def _version_2(text):
    """`text` saying `version: 2`, which nests, where it said 1."""
    return re.sub(r"^(version\s*:\s*)1(?=\s|$)", r"\g<1>2", text, count=1, flags=re.MULTILINE)


def _replace_settings(repo, path, old, text):
    """Write `text` to `path` and read it back; `old`, the bytes it had, goes
    back when it does not validate."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    try:
        daw_config.load(repo)
    except daw_config.Invalid:
        if old is None:
            os.remove(path)
        else:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(old)
        raise


def write_tests(repo, local, coverage=None):
    """Add `tests.local` (and `tests.coverage`, when given) to `.daw/config.yml`
    and read it back. Returns its path."""
    path, old = _settings_file(repo)
    if old is not None and re.search(r"^tests\s*:", old, re.MULTILINE):
        raise Refused("%s already sets `tests`; edit it there" % daw_config.CONFIG)
    _replace_settings(repo, path, old, _added(old, render_tests(local, coverage)))
    return path


def _said(write, key):
    """Run `write`, which adds `key` to the settings. 0, or the exit code of
    its refusal, said on stderr."""
    try:
        write()
    except (Refused, OSError) as why:
        print("daw_init: nothing written: %s" % why, file=sys.stderr)
        return 1
    except daw_config.Invalid as why:
        print("daw_init: %s left as it was: with `%s` it does not validate: %s"
              % (daw_config.CONFIG, key, why), file=sys.stderr)
        return 2
    return 0


def tests_main(repo):
    local, _ = propose_tests(repo)
    if local is None:
        print("daw_init: nothing written: no test command to propose (no pyproject.toml, "
              "pytest.ini, setup.cfg, conftest.py, go.mod or package.json `test` script). Set "
              "`tests.local` in %s by hand." % daw_config.CONFIG, file=sys.stderr)
        return 1
    local, coverage, _ = propose_coverage(repo, local)
    code = _said(lambda: write_tests(repo, local, coverage), "tests")
    if code:
        return code
    print("Wrote `tests.local` to %s: DAW runs `%s` (`daw test red|green <block>`)."
          % (daw_config.CONFIG, local["command"]))
    if coverage:
        print("Wrote `tests.coverage`: `daw test green` reads `%s` (%s) and VERIFY holds the "
              "change's lines to %d%% (F-VER-08)." % (coverage["report"], coverage["format"],
                                                      coverage["floor"]))
    return 0


def print_tests_proposal(repo):
    local, why = propose_tests(repo)
    if local is None:
        print("No test command proposed: none of pyproject.toml, pytest.ini, setup.cfg, "
              "conftest.py, go.mod or a package.json `test` script is here. Set `tests.local` "
              "in %s by hand to have DAW run the tests." % daw_config.CONFIG)
        return
    local, coverage, cov_why = propose_coverage(repo, local)
    print("Proposed, from %s, the command DAW runs the tests with (not written):" % why)
    if coverage:
        print("and the coverage report it writes, from %s, which VERIFY measures (F-VER-08):"
              % cov_why)
    print("")
    for line in render_tests(local, coverage).splitlines():
        print("    " + line)
    print("")
    if not coverage:
        print("No coverage report proposed: no coverage tool DAW recognises (pytest-cov, "
              "@vitest/coverage-*, jest's collectCoverage, c8, nyc), so coverage stays the "
              "model's report, not measured. Set `tests.coverage` by hand to measure it.")
    print("Confirm it with `daw_init.py --repo . --tests yes`, or set `tests.local` by hand.")


# ── the test levels (#250) ───────────────────────────────────────────────────

# Playwright's `--grep` runs the tests whose title matches, `|` between names.
PLAYWRIGHT = {"command": "npx playwright test", "select": "--grep={tests}"}


def _level_folders(level):
    return ["tests/" + level, "test/" + level] + (["e2e"] if level == "e2e" else [])


def propose_levels(repo):
    """`tests.levels` read from the folders that are there, `{level: {paths,
    command, select}}`, empty when none is. The command is the one proposed for
    `tests.local`, without the coverage flags, which are the whole suite's; a
    level has none when no runner is recognised."""
    local = propose_tests(repo)[0]
    runs = {k: local[k] for k in ("command", "select")} if local else {}
    playwright = glob.glob(os.path.join(glob.escape(repo), "playwright.config.*"))
    levels = {}
    for level in daw_levels.LEVELS:
        here = [f for f in _level_folders(level)
                if os.path.isdir(os.path.join(repo, *f.split("/")))]
        if here:
            levels[level] = dict(PLAYWRIGHT if level == "e2e" and playwright else runs,
                                 paths=[f + "/**" for f in here])
    return levels


def render_levels(levels, indent="  "):
    """`levels:` and what it holds, to go under `tests:` at `indent`."""
    out = [indent + "levels:"]
    for level, given in levels.items():
        out.append("%s  %s:" % (indent, level))
        for key in ("command", "select"):
            if key in given:
                out.append("%s    %s: %s" % (indent, key, json.dumps(given[key])))
        out.append("%s    paths: [%s]" % (indent, ", ".join(json.dumps(p) for p in given["paths"])))
    return "\n".join(out) + "\n"


def _under_tests(text, levels):
    """`text` with `levels` after the last line of its `tests:` block, at the
    indentation the block has. The block is there and holds something: the
    config's reader read it."""
    lines = text.splitlines(True)
    start = next(i for i, line in enumerate(lines) if re.match(r"tests\s*:", line))
    indent, last = None, start
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if not line.strip():
            continue
        if not line.startswith(" "):
            if line.startswith("#"):
                continue
            break
        last = i
        if indent is None and not line.strip().startswith("#"):
            indent = line[:len(line) - len(line.lstrip())]
    if not lines[last].endswith("\n"):
        lines[last] += "\n"
    return "".join(lines[:last + 1]) + render_levels(levels, indent) + "".join(lines[last + 1:])


def write_levels(repo, levels):
    """Add `tests.levels` to `.daw/config.yml` and read it back. Returns its path."""
    path, old = _settings_file(repo)
    tests = daw_config.read_text(old, daw_config.CONFIG).get("tests") if old is not None else None
    if tests and "levels" in tests:
        raise Refused("%s already sets `tests.levels`; edit it there" % daw_config.CONFIG)
    text = (_under_tests(old, levels) if tests
            else _added(old, "tests:\n" + render_levels(levels)))
    _replace_settings(repo, path, old, text)
    return path


NO_LEVELS = ("no tests/<level>/ or test/<level>/ folder for unit, integration or e2e, and no "
             "e2e/. Set `tests.levels` in %s by hand to declare one" % daw_config.CONFIG)


def levels_main(repo):
    levels = propose_levels(repo)
    if not levels:
        print("daw_init: nothing written: no test level to propose: %s." % NO_LEVELS,
              file=sys.stderr)
        return 1
    code = _said(lambda: write_levels(repo, levels), "tests.levels")
    if code:
        return code
    print("Wrote `tests.levels` to %s: %s. Once `tests.local.command` is set, their files count as "
          "test files, and `daw test` runs each test with its level's command."
          % (daw_config.CONFIG, ", ".join(levels)))
    return 0


def print_levels_proposal(repo):
    levels = propose_levels(repo)
    print("")
    if not levels:
        print("No test level proposed: %s." % NO_LEVELS)
        return
    print("Proposed, from the folders that are here, the levels of the tests (not written):")
    print("")
    print("    tests:")
    for line in render_levels(levels).splitlines():
        print("    " + line)
    print("")
    print("It proposes no `asks` and no `none`, which are yours to say: `asks: [\"src/web/**\"]` "
          "under a level is the files whose change asks for a test of it, and `none: \"<why>\"`, "
          "alone under a level, is why this project needs none.")
    print("Confirm it with `daw_init.py --repo . --levels yes` (add `--tests yes` to write both), "
          "or set `tests.levels` by hand.")


# ── the family question (#100) ───────────────────────────────────────────────

FAMILY_SECTION = re.compile(r"^##\s+Repo family\s*$", re.MULTILINE | re.IGNORECASE)
_OWNER = re.compile(r"^@?[A-Za-z0-9][A-Za-z0-9._/-]*$")


def render_family(slug):
    family = slug.split("/")[0]
    return ("## Repo family\n\n| Field | Value |\n|---|---|\n| Family | %s |\n"
            "| Workspace | %s |\n" % (family, slug))


def write_family(repo, slug, force=False):
    """Record `slug` as the workspace in AGENTS.md. Returns the workspace as
    `daw_workspace.declared` reads it back."""
    import daw_workspace
    try:
        ws = daw_workspace.declared(render_family(slug))
    except daw_workspace.Invalid as why:
        raise Refused(str(why))
    phase = _phase(repo)
    if phase != "IDLE":
        raise Refused("the pipeline is in %s, not IDLE: the workspace decides a ticket's "
                      "organization level, and it does not change under it"
                      % (phase or "an unreadable state"))
    path = os.path.join(repo, "AGENTS.md")
    if os.path.lexists(path) and (os.path.islink(path) or not _inside(repo, path)):
        raise Refused("AGENTS.md is a symlink; the section is written in the repository itself")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = ""
    found = FAMILY_SECTION.search(text)
    if found and not force:
        raise Refused("AGENTS.md already has a `## Repo family` section; pass --force to "
                      "replace it")
    if found:
        rest = text[found.end():]
        nxt = re.search(r"^##\s+", rest, re.MULTILINE)
        tail = rest[nxt.start():] if nxt else ""
        text = text[:found.start()] + render_family(slug) + ("\n" + tail if tail else "")
    else:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + render_family(slug)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return ws


def protection(ws, owners=None):
    """How to protect the workspace's `.daw/config.yml`, as text to print."""
    if ws["provider"] == "github":
        return ("Protect the organization's config: in the workspace %s, add this line to "
                "CODEOWNERS (`.github/CODEOWNERS`), and require a code owner's review in the "
                "default branch's protection:\n\n    /.daw/config.yml %s\n"
                % (ws["slug"], owners or "<owners>"))
    org, project, repo = ws["slug"].split("/")
    return ("Protect the organization's config: in the workspace %s, add a branch policy "
            "on its default branch:\n\n"
            "  1. Project settings > Repositories > %s > Policies > the default branch.\n"
            "  2. Required reviewers: add %s, path filter /.daw/config.yml, required.\n\n"
            "Or with az, run:\n\n"
            "    az repos policy required-reviewer create --org https://dev.azure.com/%s "
            "--project %s --repository-id <id of %s> --branch <default branch> "
            "--path-filter /.daw/config.yml --required-reviewer-ids %s "
            "--message \"The organization's DAW config\" --blocking true --enabled true\n"
            % (ws["slug"], repo, owners or "<reviewers>", org, project, repo,
               owners or "<reviewers>"))


def registry_protection(provider):
    """How to protect the registry branch `daw/tickets` on `provider`'s forge."""
    github = ("On GitHub: Settings > Rules > Rulesets > New branch ruleset. Target the "
              "branch `daw/tickets`; turn on \"Block force pushes\" and \"Restrict "
              "deletions\"; leave \"Require a pull request before merging\" off, because "
              "`daw new` pushes each record straight to it. Bypass list: empty.")
    azure = ("On Azure DevOps: Project settings > Repositories > the repository > Security "
             "> the branch `daw/tickets`: set \"Force push (rewrite history and delete "
             "branches)\" to Deny for Contributors; add no branch policy (no required "
             "reviewer) on it, because `daw new` pushes each record straight to it.")
    if provider == "github":
        return github
    if provider == "azure":
        return azure
    return github + "\n\n" + azure


def registry_main(repo):
    import daw_tickets
    import forge
    try:
        remote, ref = daw_tickets.registry(repo)
        existed = daw_tickets.fetch(repo, remote, ref) is not None
        if not existed:
            daw_tickets.ensure(repo, remote, ref)
    except daw_tickets.Failed as why:
        print("daw_init: the ticket registry was not created: %s" % why, file=sys.stderr)
        return 1
    if existed:
        print("The ticket registry, the branch `%s` on `%s`, is already there: left as it is."
              % (daw_tickets.BRANCH, remote))
    else:
        print("Created the ticket registry: the branch `%s` on `%s`, holding %s. It is never "
              "merged into anything." % (daw_tickets.BRANCH, remote, daw_tickets.README))
    print("")
    print("Protect it:")
    print("")
    import daw_workspace
    try:
        ws = daw_workspace.find(repo)
    except daw_workspace.Invalid:
        ws = daw_workspace.NO_FAMILY
    except ask.CouldNotAsk as why:
        ask.notice("which forge to protect it on is not known, so each one's way is here", why)
        ws = daw_workspace.NO_FAMILY
    print(registry_protection(forge.resolve(repo) if ws == daw_workspace.NO_FAMILY
                              else ws["provider"]))
    print("")
    print("This is a proposal: nothing was changed on the forge's settings.")
    return 0


def family_main(repo, choice, slug, owners, force):
    if choice == "alone":
        print("Alone: no `## Repo family` recorded. This repository's own .daw/config.yml "
              "is its organization level, and nothing is read from another repository.")
        return 0
    if not slug:
        print("daw_init: nothing written: a family needs --workspace <owner/repo> on GitHub "
              "or <org/project/repo> on Azure DevOps", file=sys.stderr)
        return 1
    if owners is not None and not _OWNER.match(owners):
        print("daw_init: nothing written: --owners %r is not a team or a user (@org/team)"
              % owners, file=sys.stderr)
        return 1
    try:
        ws = write_family(repo, slug, force)
    except (Refused, OSError) as why:
        print("daw_init: nothing written: %s" % why, file=sys.stderr)
        return 1
    print("Wrote AGENTS.md § Repo family: Workspace %s. When a ticket leaves CLASSIFY, the "
          "workspace's .daw/config.yml is read and recorded as the organization level."
          % ws["slug"])
    print("")
    print(protection(ws, owners))
    print("This is a proposal: nothing was changed on the forge.")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    what = ap.add_mutually_exclusive_group()
    what.add_argument("--family", choices=("alone", "family"),
                      help="does this repository work alone, or in a family")
    what.add_argument("--registry", action="store_true",
                      help="create the ticket registry branch daw/tickets when it is missing, "
                           "and print its protection")
    ap.add_argument("--workspace", default=None,
                    help="with --family family: the workspace, owner/repo or org/project/repo")
    ap.add_argument("--owners", default=None,
                    help="with --family family: who owns the workspace's .daw/config.yml")
    ap.add_argument("--tests", choices=("yes",),
                    help="write the proposed `tests.local` to .daw/config.yml (once confirmed)")
    ap.add_argument("--levels", choices=("yes",),
                    help="write the proposed `tests.levels` to .daw/config.yml (once confirmed); "
                         "with --tests yes, after it")
    ap.add_argument("--force", action="store_true",
                    help="replace an existing .daw/config.yml, or `## Repo family` section")
    args = ap.parse_args()
    repo = os.path.abspath(args.repo)
    if args.tests or args.levels:
        code = tests_main(repo) if args.tests else 0
        return code or (levels_main(repo) if args.levels else 0)
    if args.registry:
        return registry_main(repo)
    if args.family:
        return family_main(repo, args.family, args.workspace, args.owners, args.force)
    try:
        write_config(repo, args.force)
    except (Refused, OSError) as why:
        print("daw_init: nothing written: %s" % why, file=sys.stderr)
        return 1
    try:
        data = daw_config.load(repo)
    except daw_config.Invalid as why:
        print("daw_init: wrote %s and it does not validate: %s" % (daw_config.CONFIG, why),
              file=sys.stderr)
        return 2
    print("Wrote %s: version: %s" % (daw_config.CONFIG, data["version"]))
    try:
        made = scaffold_openspec(repo)
    except OSError as why:
        print("daw_init: could not create openspec/: %s" % why, file=sys.stderr)
        return 1
    if made:
        print("Created OpenSpec's layout, ready for a first change: %s" % ", ".join(made))
        print("Next, if you use the OpenSpec CLI: run `openspec init` for its own agent files. "
              "It is yours to run; DAW does not run it.")
    else:
        print("openspec/ is already here: left as it is.")
    print_tests_proposal(repo)
    print_levels_proposal(repo)
    return 0


if __name__ == "__main__":
    sys.exit(ask.answered("daw init", main))
