"""The suite's declared totals live where no other pull request writes (#144).

Every pull request that added a check or a mutation edited the same lines at
the top of `scripts/verify_install.sh` (`EXPECT_MUTATIONS=`, `EXPECT_CHECKS=`,
the `UNITS` table), so two open at once always conflicted there, and neither
side of the conflict was ever the right number. The totals are now declared in
`scripts/totals.d/`, `base.txt` once and one `<issue>.txt` per issue, the way
`changelog.d/<issue>.md` holds the changelog, and `scripts/suite_totals.py`
adds them up. The guard is as strong as before: the number the suite finds must
equal the number declared, a removal has to say what and why, and nothing in
the environment can soften it.

The fixture suite is built from the real suite's own lines: its totals block,
its unit machinery, its mutation count and its final count, so what is tested
here is the code that runs.
"""
import os
import re
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")
READER = os.path.join(ROOT, "scripts", "suite_totals.py")


def git(repo, *argv, check=True):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    r = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main",
                        *argv], cwd=repo, capture_output=True, text=True, env=env, timeout=60)
    if check:
        assert r.returncode == 0, r.stdout + r.stderr
    return r


def between(text, begin, end):
    assert begin in text and end in text, "the suite lost its marker %r or %r" % (begin, end)
    return text[text.index(begin):text.index(end)]


def suite_parts(suite_text):
    """The real suite's lines the fixture runs: its totals, its units, its two counts."""
    totals = between(suite_text, "# ── totals: begin ──", "# ── totals: end ──")
    machinery = between(suite_text, "# ── units: begin ──", "# ── units: end ──")
    mut = re.search(r'^MUT_N="\$\(python3 .*\n(?:.*\n){3}', suite_text, re.M)
    assert mut, "the suite no longer counts the mutation list"
    final = re.search(r'^if \[ "\$EXPECT_CHECKS" -le 0 \]; then\n(?:.*\n)*?^fi\n', suite_text, re.M)
    assert final, "the suite no longer settles its check total at the end"
    return totals, machinery, mut.group(0), final.group(0)


BASE_UNITS = [("alpha", 3), ("beta", 2)]
BASE_MUTATIONS = ["the first fault", "the second fault", "the third fault"]


def write_mutate(path, labels):
    body = ["import sys", "MUTATIONS = ["] + ["    %r," % l for l in labels] + [
        "]",
        "if sys.argv[1:] == ['--list']:",
        "    for i, label in enumerate(MUTATIONS, 1):",
        "        print('%4d. %s' % (i, label))",
        ""]
    path.write_text("\n".join(body), encoding="utf-8")


def write_suite(path, suite_text=None):
    """A suite of two units: alpha owns the mutation count and two checks, beta
    two checks and the final count."""
    totals, machinery, mut, final = suite_parts(suite_text or open(SUITE, encoding="utf-8").read())
    body = ["#!/usr/bin/env bash", "set -uo pipefail",
            'SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"',
            totals,
            'SUITE_SHARDS="$SELF/scripts/suite_shards.py"',
            "FAILS=0; CHECKS=0",
            'ok()  { CHECKS=$((CHECKS+1)); echo "ok $1"; }',
            'bad() { CHECKS=$((CHECKS+1)); FAILS=$((FAILS+1)); echo "bad $1"; }',
            machinery,
            "if unit alpha; then",
            mut.rstrip("\n"),
            'ok "alpha-1"',
            "",
            'ok "alpha-2"',
            "fi",
            "if unit beta; then",
            'ok "beta-1"',
            final.rstrip("\n"),
            "fi",
            "settle_units",
            "exit $(( FAILS > 0 ))", ""]
    path.write_text("\n".join(body), encoding="utf-8")


def fixture_repo(tmp_path, name="repo", reader=READER, suite_text=None):
    root = tmp_path / name
    scripts = root / "scripts"
    (scripts / "totals.d").mkdir(parents=True)
    shutil.copy(reader, scripts / "suite_totals.py")
    (scripts / "totals.d" / "base.txt").write_text(
        "mutations %d\n" % len(BASE_MUTATIONS)
        + "".join("checks %s %d\n" % u for u in BASE_UNITS), encoding="utf-8")
    write_mutate(scripts / "mutate.py", BASE_MUTATIONS)
    write_suite(scripts / "verify_install.sh", suite_text)
    return root


def run_suite(root, env=None):
    return subprocess.run(["bash", str(root / "scripts" / "verify_install.sh")], capture_output=True,
                          text=True, timeout=120, env=env)


def totals(root, env=None):
    return subprocess.run([sys.executable, str(root / "scripts" / "suite_totals.py")],
                          capture_output=True, text=True, timeout=60, env=env)


def declared(out):
    """{'mutations': n, 'checks': n, 'units': {id: n}} from the reader's output."""
    got = {"units": {}}
    for line in out.splitlines():
        parts = line.split()
        if parts[0] in ("mutations", "checks"):
            got[parts[0]] = int(parts[1])
        elif parts[0] == "unit":
            got["units"][parts[1]] = int(parts[2])
    return got


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


# ── C1: two pull requests that add to one unit do not conflict ───────────────

def test_c1_two_branches_that_add_to_one_unit_merge_without_conflict(tmp_path):
    root = fixture_repo(tmp_path)
    assert run_suite(root).returncode == 0, run_suite(root).stdout
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    suite = root / "scripts" / "verify_install.sh"
    mutate = root / "scripts" / "mutate.py"

    # Issue 201 adds a check at the top of alpha and a mutation at the top of the list.
    git(root, "checkout", "-qb", "feat/201")
    edit(suite, 'ok "alpha-1"\n', 'ok "alpha-1"\nok "alpha-201"\n')
    edit(mutate, "    'the first fault',\n", "    'the first fault',\n    'a fault of 201',\n")
    (root / "scripts" / "totals.d" / "201.txt").write_text(
        "# #201: one check, one fault\nmutations +1\nchecks alpha +1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "201")
    assert run_suite(root).returncode == 0, run_suite(root).stdout

    # Issue 202, from the same commit, adds to the same unit and the same list, lower down.
    git(root, "checkout", "-q", "main")
    git(root, "checkout", "-qb", "feat/202")
    edit(suite, 'ok "alpha-2"\n', 'ok "alpha-2"\nok "alpha-202"\n')
    edit(mutate, "    'the third fault',\n", "    'the third fault',\n    'a fault of 202',\n")
    (root / "scripts" / "totals.d" / "202.txt").write_text(
        "mutations +1\nchecks alpha +1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "202")
    assert run_suite(root).returncode == 0, run_suite(root).stdout

    # One merges, then the other: no conflict anywhere, and both are counted.
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-edit", "feat/201")
    merged = git(root, "merge", "--no-edit", "feat/202", check=False)
    assert merged.returncode == 0, "the second merge conflicted:\n" + merged.stdout + merged.stderr
    assert not git(root, "diff", "--name-only", "--diff-filter=U").stdout.strip()

    out = totals(root)
    assert out.returncode == 0, out.stderr
    got = declared(out.stdout)
    assert got["mutations"] == len(BASE_MUTATIONS) + 2
    assert got["units"] == {"alpha": 5, "beta": 2}
    assert got["checks"] == 7
    run = run_suite(root)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "ok all 7 checks ran" in run.stdout, run.stdout
    assert "ok 5 mutations" in run.stdout, run.stdout


def test_c1_the_suite_reads_its_totals_from_the_declarations():
    out = subprocess.run([sys.executable, READER], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got = declared(out.stdout)
    labels = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                            capture_output=True, text=True, timeout=60).stdout
    assert got["mutations"] == len(re.findall(r"^ *[0-9]+\. ", labels, re.M))
    assert got["checks"] == sum(got["units"].values()) > 0
    suite = open(SUITE, encoding="utf-8").read()
    for pin in ("EXPECT_CHECKS", "EXPECT_MUTATIONS"):
        assert not re.search(r"^%s=[0-9]" % pin, suite, re.M), "%s is still a number in the suite" % pin
    assert not re.search(r"^UNITS='", suite, re.M), "the suite still carries a UNITS table"


# ── C2: a deletion nobody declared fails, with both numbers ─────────────────

def test_c2_a_mutation_deleted_with_no_declaration_fails_with_both_numbers(tmp_path):
    root = fixture_repo(tmp_path)
    write_mutate(root / "scripts" / "mutate.py", BASE_MUTATIONS[:-1])
    run = run_suite(root)
    assert run.returncode != 0, run.stdout
    assert "bad expected 3 mutations, found 2" in run.stdout, run.stdout


def test_c2_a_check_deleted_with_no_declaration_fails_with_both_numbers(tmp_path):
    root = fixture_repo(tmp_path)
    edit(root / "scripts" / "verify_install.sh", 'ok "alpha-2"\n', "")
    run = run_suite(root)
    assert run.returncode != 0, run.stdout
    assert "bad unit alpha ran 2 checks and is pinned to 3" in run.stdout, run.stdout
    assert "bad only 4 of 5 checks ran" in run.stdout, run.stdout


def test_c2_an_addition_nobody_declared_fails_too(tmp_path):
    root = fixture_repo(tmp_path)
    edit(root / "scripts" / "verify_install.sh", 'ok "beta-1"\n', 'ok "beta-1"\nok "beta-2"\nok "beta-3"\n')
    run = run_suite(root)
    assert run.returncode != 0, run.stdout
    assert "bad unit beta ran 4 checks and is pinned to 2" in run.stdout, run.stdout


# ── C3: a declared removal passes, and says what and why ────────────────────
# Each rule is a function of the reader it judges, so C5 can hand it the reader
# with the rule's fault applied and see it fail.

def refused(root, declaration, name="203.txt"):
    (root / "scripts" / "totals.d" / name).write_text(declaration, encoding="utf-8")
    out = totals(root)
    return out


def rule_a_declared_removal_passes(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "declared", reader=reader)
    edit(root / "scripts" / "verify_install.sh", 'ok "alpha-2"\n', "")
    write_mutate(root / "scripts" / "mutate.py", BASE_MUTATIONS[:-1])
    (root / "scripts" / "totals.d" / "203.txt").write_text(
        '# #203: one check and one fault retired\n'
        'checks alpha -1 "alpha-2, which asserted what alpha-1 does": a duplicate\n'
        'mutations -1 "the third fault": the code it broke was deleted\n', encoding="utf-8")
    out = totals(root)
    assert out.returncode == 0, out.stderr
    assert declared(out.stdout) == {"mutations": 2, "checks": 4, "units": {"alpha": 2, "beta": 2}}
    run = run_suite(root)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "ok all 4 checks ran" in run.stdout and "ok 2 mutations" in run.stdout, run.stdout


def rule_a_removal_needs_its_reason(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "no-reason", reader=reader)
    for line in ('checks alpha -1 "alpha-2"\n', 'checks alpha -1 "alpha-2":\n',
                 'checks alpha -1 "alpha-2":   \n', 'checks alpha -1\n'):
        out = refused(root, "# a comment\n" + line)
        assert out.returncode == 2, (line, out.stdout)
        assert "totals.d/203.txt:2" in out.stderr, (line, out.stderr)


def rule_a_removal_needs_its_name(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "no-name", reader=reader)
    for line in ('checks alpha -1 "": a duplicate\n', 'checks alpha -1 " ": a duplicate\n',
                 'mutations -1 "": the code is gone\n', "checks alpha -1: a duplicate\n"):
        out = refused(root, line)
        assert out.returncode == 2, (line, out.stdout)
        assert "totals.d/203.txt:1" in out.stderr, (line, out.stderr)


def rule_a_removed_mutation_is_gone_from_the_list(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "still-listed", reader=reader)
    out = refused(root, 'mutations -1 "the second fault": no longer needed\n')
    assert out.returncode == 2, out.stdout
    assert "totals.d/203.txt:1" in out.stderr and "still in" in out.stderr, out.stderr


def rule_no_pin_goes_below_zero(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "negative", reader=reader)
    out = refused(root, 'checks beta -3 "every beta check": the unit is gone\n')
    assert out.returncode == 2, out.stdout
    assert "totals.d/203.txt:1" in out.stderr and "below zero" in out.stderr, out.stderr


def test_c3_a_declared_removal_passes(tmp_path):
    rule_a_declared_removal_passes(tmp_path)


def test_c3_a_removal_without_its_reason_is_refused(tmp_path):
    rule_a_removal_needs_its_reason(tmp_path)


def test_c3_a_removal_without_its_name_is_refused(tmp_path):
    rule_a_removal_needs_its_name(tmp_path)


def test_c3_a_mutation_declared_removed_and_still_listed_is_refused(tmp_path):
    rule_a_removed_mutation_is_gone_from_the_list(tmp_path)


def test_c3_a_removal_below_zero_is_refused(tmp_path):
    rule_no_pin_goes_below_zero(tmp_path)


def test_c3_the_refusal_stops_the_suite_before_any_check(tmp_path):
    root = fixture_repo(tmp_path)
    (root / "scripts" / "totals.d" / "203.txt").write_text('checks alpha -1 "alpha-2"\n')
    run = run_suite(root)
    assert run.returncode == 2, run.stdout
    assert "ok " not in run.stdout, run.stdout
    assert "totals.d/203.txt:1" in run.stderr, run.stderr


# ── C4: no variable in the environment changes a total ──────────────────────

def softening_env():
    """Every total named, each set to what would turn a short run green."""
    return dict(os.environ, EXPECT_CHECKS="3", EXPECT_MUTATIONS="2", UNITS="alpha:1\nbeta:2",
                _TOTALS="mutations 2\nchecks 3\nunit alpha 1\nunit beta 2")


def rule_the_reader_ignores_the_environment(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "reader-env", reader=reader)
    plain, soft = totals(root), totals(root, env=softening_env())
    assert plain.returncode == soft.returncode == 0, plain.stderr + soft.stderr
    assert soft.stdout == plain.stdout, (plain.stdout, soft.stdout)


def rule_the_suite_ignores_the_environment(tmp_path, reader=READER, suite_text=None):
    root = fixture_repo(tmp_path, "suite-env", reader=reader, suite_text=suite_text)
    # Each total set from outside: to the numbers that would hide a short run,
    # and to zero, which once printed "not pinned yet" as a pass.
    envs = [softening_env(), dict(os.environ, EXPECT_CHECKS="0", EXPECT_MUTATIONS="0")]
    green = run_suite(root)
    assert green.returncode == 0, green.stdout + green.stderr
    for env in envs:
        soft = run_suite(root, env=env)
        assert (soft.returncode, soft.stdout) == (0, green.stdout), soft.stdout + soft.stderr
    # A check and a mutation lost with nothing declared: red, and red the same way
    # whatever the environment says.
    edit(root / "scripts" / "verify_install.sh", 'ok "alpha-2"\n', "")
    write_mutate(root / "scripts" / "mutate.py", BASE_MUTATIONS[:-1])
    red = run_suite(root)
    assert red.returncode != 0, red.stdout
    for env in envs:
        soft = run_suite(root, env=env)
        assert (soft.returncode, soft.stdout) == (red.returncode, red.stdout), soft.stdout


def rule_the_suite_assigns_the_totals_only_from_the_reader(suite_text=None):
    suite = suite_text or open(SUITE, encoding="utf-8").read()
    code = [ln for ln in suite.splitlines() if not ln.lstrip().startswith("#")]
    reader = [ln for ln in code if re.match(r"^_TOTALS=", ln)]
    assert reader == ['_TOTALS="$(python3 "$SELF/scripts/suite_totals.py")" \\'], reader
    for pin in ("EXPECT_CHECKS", "EXPECT_MUTATIONS", "UNITS"):
        assigned = [ln for ln in code if re.match(r"^\s*(?:export\s+|declare\s+\S+\s+|local\s+)?%s=" % pin, ln)]
        assert len(assigned) == 1, (pin, assigned)
        assert assigned[0].startswith('%s="$(printf \'%%s\\n\' "$_TOTALS" | sed -n ' % pin), assigned
        assert assigned[0].endswith(')"'), assigned
        soft = [ln for ln in code if re.search(r"\$\{%s:?[-=+?]" % pin, ln)]
        assert not soft, (pin, soft)
    for name in ("_TOTALS",):
        assert not [ln for ln in code if re.search(r"\$\{%s:?[-=+?]" % name, ln)], name


def test_c4_the_reader_gives_the_same_totals_whatever_the_environment(tmp_path):
    rule_the_reader_ignores_the_environment(tmp_path)


def test_c4_the_suite_gives_the_same_verdict_whatever_the_environment(tmp_path):
    rule_the_suite_ignores_the_environment(tmp_path)


def test_c4_the_suite_assigns_the_totals_only_from_the_reader():
    rule_the_suite_assigns_the_totals_only_from_the_reader()


def test_c4_the_reader_takes_no_argument_and_reads_no_variable():
    src = open(READER, encoding="utf-8").read()
    assert not re.search(r"\benviron\b|getenv", src), "suite_totals.py reads the environment"
    out = subprocess.run([sys.executable, READER, "--dir", "/tmp"], capture_output=True, text=True)
    assert out.returncode == 2, out.stdout


# ── C5: each new rule has a fault, and its test catches it ──────────────────

def rule_only_named_files_are_read(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "names", reader=reader)
    for stray in ("notes.txt", "201.txt.orig", ".201.txt", "201.md", "pr-201.txt"):
        path = root / "scripts" / "totals.d" / stray
        path.write_text("checks alpha +40\n", encoding="utf-8")
        out = totals(root)
        assert out.returncode == 2, (stray, out.stdout)
        assert stray in out.stderr and "is not base.txt or <issue>.txt" in out.stderr, out.stderr
        path.unlink()


def rule_every_issue_is_summed(tmp_path, reader=READER):
    root = fixture_repo(tmp_path, "summed", reader=reader)
    d = root / "scripts" / "totals.d"
    (d / "9.txt").write_text("checks gamma +4\nmutations +1\n", encoding="utf-8")
    (d / "10.txt").write_text("checks alpha +2\n", encoding="utf-8")
    (d / "1000.txt").write_text('checks gamma -1 "gamma-4": a duplicate\nchecks delta +1\n',
                                encoding="utf-8")
    out = totals(root)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == [
        "mutations 4", "checks 11", "unit alpha 5", "unit beta 2", "unit gamma 3 new",
        "unit delta 1 new"], out.stdout


def test_c5_only_base_and_issue_files_are_read(tmp_path):
    rule_only_named_files_are_read(tmp_path)


def test_c5_every_issue_file_is_summed_in_order(tmp_path):
    rule_every_issue_is_summed(tmp_path)


def mutations():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        import mutate
    finally:
        sys.path.pop(0)
    return dict(mutate.MUTATIONS)


def with_reader(rule):
    return lambda tmp, root: rule(tmp, reader=str(root / "scripts" / "suite_totals.py"))


def with_suite(rule):
    return lambda tmp, root: rule(
        tmp, suite_text=(root / "scripts" / "verify_install.sh").read_text(encoding="utf-8"))


# The fault in `mutate.py --list` for each rule, and the rule's test.
FAULTS = {
    "the check total becomes a knob the environment can turn again": with_suite(
        rule_the_suite_ignores_the_environment),
    "the mutation total becomes a knob the environment can turn": with_suite(
        rule_the_suite_ignores_the_environment),
    "the unit pins become a knob the environment can turn": with_suite(
        rule_the_suite_ignores_the_environment),
    "the declared totals take a number from the environment again": with_reader(
        rule_the_reader_ignores_the_environment),
    "a declared removal is accepted without its reason": with_reader(rule_a_removal_needs_its_reason),
    "a declared removal is accepted without its name": with_reader(rule_a_removal_needs_its_name),
    "a file in totals.d named other than base.txt or <issue>.txt is read": with_reader(
        rule_only_named_files_are_read),
    "the issues' declarations are ignored, and only base.txt is summed": with_reader(
        rule_every_issue_is_summed),
    "a unit's pin is accepted below zero": with_reader(rule_no_pin_goes_below_zero),
    "a mutation declared removed is accepted while still in the list": with_reader(
        rule_a_removed_mutation_is_gone_from_the_list),
}


def test_c5_every_rule_has_its_fault_in_the_mutation_list():
    listed = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                            capture_output=True, text=True, timeout=60).stdout
    labels = set(re.findall(r"^ *[0-9]+\. (.*)$", listed, re.M))
    missing = [label for label in FAULTS if label not in labels]
    assert not missing, "no fault in mutate.py --list for: %s" % missing


@pytest.mark.parametrize("label", sorted(FAULTS))
def test_c5_each_fault_makes_the_test_of_its_rule_fail(tmp_path, label):
    fault = mutations()[label]
    root = tmp_path / "mutated"
    (root / "scripts" / "totals.d").mkdir(parents=True)
    for rel in ("scripts/suite_totals.py", "scripts/verify_install.sh", "scripts/totals.d/base.txt"):
        shutil.copy(os.path.join(ROOT, rel), root / rel)
    assert fault(str(root)) is None, "the fault no longer applies"
    with pytest.raises(AssertionError):
        FAULTS[label](tmp_path, root)


@pytest.mark.parametrize("label", sorted(FAULTS))
def test_c5_the_rule_passes_without_its_fault(tmp_path, label):
    root = tmp_path / "clean"
    (root / "scripts" / "totals.d").mkdir(parents=True)
    for rel in ("scripts/suite_totals.py", "scripts/verify_install.sh", "scripts/totals.d/base.txt"):
        shutil.copy(os.path.join(ROOT, rel), root / rel)
    FAULTS[label](tmp_path, root)
