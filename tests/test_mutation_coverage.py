"""Every refusal of #100 has a fault the suite catches, and no test of it
reaches a real forge (C9).

`scripts/mutate.py` injects one fault per refusal; this pins that each one is
in its list, so deleting a fault is a red test rather than a smaller
measurement. And the tests of #100 ask `gh`, `az` and `git fetch` only through
the fakes of `tests/fakecli.py`, put first on PATH: none of them runs a forge
CLI itself, so none needs a login, a network or a paid model.
"""
import importlib.util
import os
import re
import subprocess
import sys

import fault_kit as kit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REFUSALS = (
    "any gh error reads as a workspace with no config file",
    "any az error reads as a workspace with no config file",
    "a path climbing out with `..` is asked of the forge",
    "gh's answer is read as a file whatever its shape",
    "az's item is read whatever commit it names",
    "two `## Repo family` sections read as the first",
    "two Workspace rows read as the first",
    "a Workspace row naming two slugs is not refused as two families",
    "a Workspace field that is not a slug names a workspace",
    "an uncommitted Workspace row chooses where the organization's rules come from",
    "the workspace reads itself as a member of its own family",
    "an unreachable workspace reads as one with no config",
    "a sibling clone that cannot be fetched is read stale",
    "the family scripts hand an Azure DevOps workspace to gh",
    "a repository file relaxing the organization's rule does not name both files",
    "a ticket name that climbs out of .daw-sessions/ names a recorded config",
    "a recorded config whose texts were edited is read",
    "a recorded config whose effective was edited is read",
    "a ticket past CLASSIFY reads the live config instead of its record",
    "an unreachable workspace lets the ticket leave CLASSIFY",
    "a config that does not resolve lets the ticket leave CLASSIFY",
    "the edge out of CLASSIFY needs no recorded config",
    "the hook lets a Write leave CLASSIFY with no recorded config",
    "a recorded config the journal does not witness is honoured",
    "an edited recorded config is not refused as tampered by the gate",
    "`config` may change after the ticket left CLASSIFY",
    "`config` may appear mid-ticket",
    "`config` may be anything but `{workspace_sha, digest}`",
    "an idle state keeps the last ticket's recorded config",
    "/daw-init replaces an existing `## Repo family` section without --force",
    "/daw-init records a workspace that is not a slug",
    "/daw-init prints any --owners value into the proposal",
)

# The rules of #106 (tickets are born in the registry): each has its fault.
REGISTRY_RULES = (
    "daw new reuses the highest number instead of taking the next",
    "daw new gives up on a push that lost a race instead of retrying",
    "daw new retries a push the remote refused for good",
    "daw new forces its push over another clone's record",
    "daw new reads an unreachable origin as an empty registry",
    "daw new opens the issue before it knows the record has somewhere to go",
    "a failure after the issue opened, other than a refused push, does not name the issue",
    "daw new opens the issue before it knows git can sign the record as someone",
    "daw new --issue opens another issue instead of reading the one named",
    "daw new writes a second record for an issue that has one",
    "daw new --issue under another tier writes a second ticket for the issue",
    "a title with a `|` or a newline reaches the record",
    "a record's table is read without its rules",
    "a record's header is read without its schema",
    "one broken record blocks daw new for everyone",
    "daw new skips a broken record without naming it",
    "a record filed under another ID is read as that ID's",
    "the gate lets an ID with no record leave CLASSIFY",
    "the hook lets a Write leave CLASSIFY with an ID that has no record",
    "transition.py judges the registry without fetching it",
    "transition.py lets an ID with no record leave CLASSIFY",
    "a Write of a ticket record is not sent to daw new",
    "the agent may write the registry branch through the shell",
    "a quoted ref slips past the hook's registry-write check",
    "/daw-init leaves a missing registry branch missing",
)

# The rules of #107 (the multirepo index becomes the ticket record): each has its fault.
FAMILY_RULES_107 = (
    "a split's rows may be names that are not slugs",
    "a slug segment may start with `-`",
    "a slug segment may start with `_`, which the forge refuses",
    "a slug may have four segments",
    "a dependency cycle is written into the record",
    "daw split rewrites a record already split",
    "daw part writes done with no merged pull request",
    "daw part reads a forge that cannot be asked as a merge",
    "daw part gives up on a push that lost a race",
    "daw part sets a done part back to pending",
    "daw part on a legacy initiative writes the record",
    "Azure DevOps counts a completed pull request that did not merge",
    "az's answer of the wrong shape reads as none merged",
    "the split's pause takes a record with no split as its proof",
    "the family walk reads a forge with no verdict as a merge",
    "the family walk ignores the record and reads only the index",
    "verify passes a done part with no merge",
    "verify passes a done part when the forge cannot be asked",
    "verify reads a family member with no workspace clone as no verdict",
    "verify passes a family section it cannot read",
    "verify passes a registry that cannot be fetched",
)

# The rules of #207 (a FEATURE's change is applied and archived by DAW): each has its fault.
SPECS_RULES_207 = (
    "a change adds a requirement the description already has",
    "a change that modifies a requirement twice keeps the last text only",
    "a requirement with only a number for a name is written",
    "a RENAMED section with no pair in it renames nothing and says nothing",
    "the ticket's own numbers are written in the descriptions",
    "a heading inside a code fence cuts the requirement it is in",
    "a commit git cannot read is a capability with no description",
    "a blob git lost is a capability with no description",
    "the step writes over a description somebody edited",
    "the step writes through a symlink",
    "the step runs where git ignores openspec/",
    "a run after a cut one is undone to the half-done tree",
    "an archived folder does not keep its first date",
    "a run after a cut one witnesses its receipt twice",
    "a step that fails halfway leaves what it wrote",
    "the step does not stage what it wrote",
    "the undo leaves the index as the step left it",
    "going back drops an edit made after the step",
    "going back trusts a receipt nobody witnessed",
    "the step runs for a ticket classified before it",
    "daw verify takes a specs receipt of any shape",
    "daw verify takes another change's specs receipt",
    "daw verify does not ask where the change was archived",
    "daw verify takes an archived change edited after it was applied",
    "daw verify takes a specs receipt the journal does not witness",
    "the edge into CLOSEOUT applies nothing",
    "going back from CLOSEOUT leaves the change applied",
    "a transition that does not land leaves the change applied",
    "a new FEATURE does not record `specs`",
    "a DISCOVERY ticket records `specs`, which no step serves",
    "a ticket in the legacy state file records `specs`",
    "a resumed ticket loses its `specs`",
    "the hook lets `specs` be dropped or changed mid-ticket",
    "the hook lets `specs` be dropped on the way back from a pause",
    "an IDLE state may keep `specs`",
    "a FEATURE may leave CLASSIFY with no `specs`",
    "the hook does not ask for `specs` on the edge out of CLASSIFY",
    "the commit gate does not see a new file of openspec/",
    "the commit gate asks for openspec/ of a ticket classified before",
    "a change open and archived at once is read from one of the two",
    "a ticket's change is lost once it is archived",
    "archiving a change drops the approvals that seal it",
)

# The rules of #208 (the change is applied again over what the default branch has): each has its fault.
SPECS_RULES_208 = (
    "the changes under a ticket are applied in the order of their IDs",
    "a change the base has already is applied again",
    "an older base counts what the branch took later",
    "a receipt under this ticket that nobody witnessed is used",
    "a change archived under this ticket with no receipt is passed over",
    "a change under this ticket is written over what the default branch changed",
    "the edge that approves a change does not record what it was approved against",
    "a commit git cannot read is recorded as what was approved",
    "an approval that leaves a requirement out is taken",
    "a ticket approved before this is compared with nothing",
    "an approval of the change as it was before counts for it as it is",
    "a requirement both tickets changed is written over",
    "a name both tickets added is no conflict",
    "only one of the requirements in conflict is shown",
    "a conflict does not show what is there now",
    "a conflict shows a credential and drives the terminal",
    "what the command prints can drive the terminal",
    "in an open merge the descriptions are read at the old base",
    "a merge of two branches at once is taken for one",
    "a merge older than what the branch took is taken",
    "daw specs apply writes over an edit nobody committed",
    "daw specs apply writes over an edit made in an open merge",
    "before CLOSEOUT the change is written in the descriptions",
    "the receipt is written again once the pull request is open",
    "the receipt keeps the base the branch left behind",
    "a closed ticket's descriptions are nobody's",
    "a receipt written to fit an edited change is witnessed",
    "daw specs apply leaves git's conflict on what it wrote",
    "daw specs apply that fails halfway leaves what it wrote",
    "going back drops what the default branch brought",
    "a refused daw specs apply exits 0",
    "daw specs apply does not wait for a transition to end",
)

# The rules of #209 (daw verify recomputes the descriptions): each has its fault.
SPECS_RULES_209 = (
    "the step's receipt may be missing at CLOSEOUT",
    "closing the ticket lets its receipt go",
    "a receipt of any shape is recomputed",
    "a receipt of another change is recomputed",
    "an archived change edited after it was applied is recomputed",
    "the edited file of an archived change is not named",
    "a commit's files are sealed in another order than the disk's",
    "a receipt that does not recompute at its own base passes",
    "a rebase makes an honest receipt a forged one",
    "a rebase takes the ticket under this one out of its receipt",
    "a description that is not what the changes make passes",
    "a description no change touches may be edited",
    "a description nobody committed yet is not seen",
    "before CLOSEOUT the ticket's change is expected in the descriptions",
    "a ticket already merged is applied once more over the default branch",
    "a stale description does not name daw specs apply as its way out",
    "a requirement two tickets changed passes",
    "a row carries the texts of the requirements in conflict",
    "an older change archived by hand is behind its description",
    "a description that is a symlink passes",
    "the ticket under this one is not named over its description",
    "a refusal that names no file passes",
    "what git cannot answer passes V7",
    "a requirement's name writes a row of its own",
    "the changes older tickets left open are not named",
    "a change the branch closed is named as left open",
    "daw verify does not ask V7",
    "closing the ticket switches V7 off",
    "a ticket with no `specs` is asked V7",
    "a V7 that cannot run passes",
    "a receipt a newer one replaced fails V1",
    "a receipt is superseded by one that is not there",
    "a receipt is superseded by one the journal witnessed before it",
    "a superseded receipt is asked whether it was spent",
    "an impact scan's receipt a newer one replaced fails V1",
    "the receipts of daw test are not ones a gate reads",
    "a receipt of daw test the journal does not witness passes",
)

# The rules of #210 (each scenario a ticket writes names its test): each has its fault.
SCENARIO_TESTS_210 = (
    "the step does not look a scenario's test up",
    "the step says a test is missing and not which scenario's",
    "the step looks up the test of a requirement the change removes",
    "the step asks a ticket approved before for its tests",
    "a test behind a symlink is a test of this repository",
    "a TEST line that is not well formed is passed over by the step",
    "a test whose name is only part of another exists",
    "a test with no name exists in any file",
    "a pipe is opened to look for a test",
    "a TEST line names a file outside the repository",
    "a TEST line inside a code fence is one",
    "a TEST line outside a scenario is one",
    "a TEST line under no requirement is left out of the define seal",
    "a TEST line is part of its scenario's sentence",
    "a TEST line that is not well formed is left out of the define seal",
    "the TEST lines PLAN writes drop the approval of DEFINE",
    "DEFINE's receipt seals the TEST lines PLAN writes later",
    "the TEST lines PLAN writes drop what the change was approved against",
    "the define seal leaves TEST lines out of files nobody parses",
    "a scenario with no TEST line passes",
    "a scenario with two TEST lines passes",
    "a TEST line that is not well formed passes the Spec",
    "a TEST line names a test the Spec does not require",
    "a test of the same name in a file the block does not list is the Required one",
    "a removed requirement owes a test",
    "PLAN edits the change DEFINE approved",
    "a change no receipt of DEFINE names is taken as approved",
    "validating the change again from PLAN approves an edit",
    "a receipt of DEFINE written after its edge stands in for a missing one",
    "a Spec approved before is asked for its tests",
    "a ticket whose state cannot be read is not asked for its tests",
    "the Spec's receipt does not say how many scenarios name a test",
    "daw verify does not compare the tests a Spec's receipt counts",
)

# The rules of #211 (a FIX and a QUICK-FIX say what they do to what is described): each has its fault.
FIX_RULES_211 = (
    "a document that says it twice is read once",
    "a line that says another thing reads as no line",
    "the template's placeholder is a reason",
    "a line in an example is the document's",
    "the RCA's receipt does not seal its change",
    "a state nobody can read is a ticket that owes nothing",
    "a `specs` DAW never writes is a ticket classified before",
    "a QUICK-FIX has a change",
    "a FIX says the behaviour is unchanged and has a change that alters it",
    "a FIX says neither",
    "the line in the change's own proposal is not read",
    "a fix closes over a description edited by hand",
    "a hand edit staged and put back on disk is not seen",
    "a new description nobody added to git is not seen",
    "a description reached through a symlink is not seen",
    "what the ticket under a fix applied is an edit by hand",
    "what the fix's own change wrote is an edit by hand",
    "a description in conflict is the one git had",
    "the command that puts a staged description back leaves it staged",
    "the command that puts it back names an unquoted path",
    "a finished run is undone to the witness the cut one left",
    "the receipt of a fix does not say why",
    "a FEATURE may have a receipt of no change",
    "a receipt of no change names what it changed",
    "a receipt gives a reason the approved document does not",
    "going back does not take the receipt of a fix back",
    "the approval of a fix with no change asks for one",
    "daw specs apply asks a fix with no change for one",
    "a scenario a MODIFIED drops is not named",
    "a requirement renamed in the same change drops nothing",
    "a REMOVED requirement drops its scenarios",
    "the trial in DEFINE does not apply the change",
    "a change that does not apply passes DEFINE",
    "a base git cannot say passes for a change that applies",
    "the change is tried again once the ticket left DEFINE",
    "a FEATURE's change is not tried in DEFINE",
    "F-PRD-14 is not asked of a fix",
    "a state that cannot be read passes F-PRD-14",
    "a FEATURE says the behaviour is unchanged beside its requirements",
    "the change of a FIX is not judged with its RCA",
    "a fix is asked to invent an NFR",
    "a FIX's change earns a receipt apart from its RCA",
    "an RCA that names itself a split index skips F-PRD-14",
    "an RCA that names itself a multirepo index skips F-PRD-14",
    "the receipt of an RCA does not name the change it seals",
    "the status box does not say why the descriptions stay",
    "a FIX leaves CLASSIFY without `specs`",
    "the define gate of a FIX does not see its change edited",
    "a FIX classified before is asked for a receipt over its change",
    "a change opens the define gate of a QUICK-FIX",
    "the fix-plan of a FIX with a change may not name it",
    "a fix-plan of two changes passes as one with none",
    "the tests a fix-plan names are not read",
    "a fix-plan approved before the FIX had a change spares its tests",
    "the step does not look up the tests of a FIX whose fix-plan was approved before it had a change",
    "PLAN edits the RCA DEFINE approved with its change",
    "a FIX owes the tests of a change that is not its own",
)

# The rules of #212 (a described test stays, and CI proves the descriptions): each has its fault.
SPECS_RULES_212 = (
    "a described test the branch removed passes",
    "a test the merge base had lost already fails the branch",
    "a test the ticket under this one brought may go",
    "a test the ticket's own change brought may go after the step",
    "a test the ticket has still to write fails before CLOSEOUT",
    "a requirement the change removes owes its test until CLOSEOUT",
    "a change that does not apply lets every test go",
    "only the descriptions the ticket touches are asked for their tests",
    "a capability in conflict is asked for its tests",
    "a capability in conflict before CLOSEOUT stops V7",
    "a TEST line taken out by hand takes its test with it",
    "a Spec approved before #210 owes the tests its change brought",
    "the Spec of the ticket under this one is looked for among this one's receipts",
    "a symlink at the merge base stops V7",
    "a test file at the merge base that is no UTF-8 stops V7",
    "a description with CRLF at the merge base names no test",
    "a test git cannot read at the merge base was never there",
    "the row names one removed test of several",
    "the row does not say which scenario lost its test",
    "the OpenSpec check takes an example without the four operations",
    "a validator that had nothing to validate passes",
    "a description the validator refuses passes",
    "a validator that refuses nothing passes",
    "the validator's exit is not read",
    "a validator that gives no result passes",
    "the validator is given the descriptions before the change",
    "a validator that could not be asked passes",
    "the validator is installed with its install scripts",
    "the validator sees this process's environment",
    "the validator reports its use",
    "a Node too old for the validator is not named",
    "a validator that hangs is waited for",
    "the validator is not pinned to one version",
    "the required checks do not wait for the OpenSpec validator",
    "the required checks do not read what the OpenSpec validator said",
    "CI does not run the OpenSpec validator",
    "make pre-pr does not run the OpenSpec validator where npm is",
    "make pre-pr leaves the OpenSpec validator out and does not say so",
    "a package under the validator has no hash",
)

# The tests of #100, #106 and #107, and the ones that reach a forge's CLI through the code.
NEW_TESTS = ("test_config_record.py", "test_daw_init.py", "test_daw_workspace.py",
             "test_mutation_coverage.py", "test_daw_new.py", "test_ticket_registry_gate.py",
             "test_ticket_record_hook.py", "test_family_parts.py")
FORGE_TESTS = ("test_config_record.py", "test_daw_init.py", "test_daw_new.py",
               "test_family_parts.py")


def test_every_refusal_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in REFUSALS if r not in listed]
    assert not missing, "refusals of #100 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in REGISTRY_RULES if r not in listed]
    assert not missing, "rules of #106 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in FAMILY_RULES_107 if r not in listed]
    assert not missing, "rules of #107 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in SPECS_RULES_207 if "#207: " + r not in listed]
    assert not missing, "rules of #207 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in SPECS_RULES_208 if "#208: " + r not in listed]
    assert not missing, "rules of #208 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in SPECS_RULES_209 if "#209: " + r not in listed]
    assert not missing, "rules of #209 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in SCENARIO_TESTS_210 if "#210: " + r not in listed]
    assert not missing, "rules of #210 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in FIX_RULES_211 if "#211: " + r not in listed]
    assert not missing, "rules of #211 with no fault in scripts/mutate.py: %s" % missing
    missing = [r for r in SPECS_RULES_212 if "#212: " + r not in listed]
    assert not missing, "rules of #212 with no fault in scripts/mutate.py: %s" % missing


def test_107_the_family_tests_reach_no_forge_no_network_and_no_model():
    """C8: #107's criteria run on fake `gh` and `az` (tests/fakecli.py) and
    local bare repositories: no forge CLI is run by a test itself, no URL is
    cloned, and no model is named."""
    for name in ("test_family_parts.py", "test_family_next.py", "test_family_index_pr.py",
                 "test_daw_verify.py", "test_forge.py"):
        src = _source(name)
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude)["']""", src), name
    parts = _source("test_family_parts.py")
    assert "FakeCLI(tmp_path, monkeypatch)" in parts
    assert '"init", "-q", "--bare"' in parts, "the registry is a local bare repository"
    assert not re.search(r"(clone|remote\W+add|fetch)[^\n]*https?://", parts), \
        "test_family_parts.py wires a remote it could reach"


def test_212_the_tests_of_the_descriptions_reach_no_network_and_no_model():
    """C9 of #212: every test of `openspec/specs/` runs on temporary
    repositories. None runs a forge's CLI, a model's or npm itself, and none
    wires a remote it could reach. The two whose code would ask one of them put
    a stand-in first on PATH: the whole flow, which also proves that nothing
    asked it, and the check that installs the OpenSpec validator."""
    names = sorted(n for n in os.listdir(os.path.join(ROOT, "tests"))
                   if re.match(r"test_specs_\w+\.py$", n)) + ["test_openspec_validator.py"]
    assert {"test_specs_apply.py", "test_specs_fix.py", "test_specs_flow.py", "test_specs_merge.py",
            "test_specs_upgrade.py", "test_specs_verify.py"} <= set(names), names
    for name in names:
        src = _source(name)
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|npm|npx|node)["']""", src), name
        assert not re.search(r"""(clone|fetch|pull|push|remote\W+(add|set-url))[^\n]*(https?|ssh)://""",
                             src), "%s wires a remote it could reach" % name
    flow = _source("test_specs_flow.py")
    for said in ("FakeCLI(tmp_path, monkeypatch)", 'monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")',
                 "dict.fromkeys(NEVER_ASKED, [])"):
        assert said in flow, "test_specs_flow.py no longer proves that it asks nobody: " + said
    never = re.search(r"^NEVER_ASKED = \((.*)\)$", flow, re.M).group(1)
    assert re.findall(r'"(\w+)"', never) == ["npm", "npx", "node", "claude", "opencode", "az"]
    validator = _source("test_openspec_validator.py")
    assert 'monkeypatch.setenv("PATH", "%s%s%s" % (here, os.pathsep, os.environ["PATH"]))' in validator


# #103: every check that moved into a ticket's folder has its fault (C9).
REFUSALS_103 = (
    "a validator writes its receipt to .daw-sessions/ on a ticket's branch",
    "a ticket's receipt carries no moment",
    "a gate reads a ticket's receipts from .daw-sessions/",
    "a ticket's receipts are witnessed by the root journal",
    "a ticket's journal removed whole reads as unknown, not removed",
    "the spent records of a ticket are not read from its folder",
    "a ticket's transitions are journalled at the root, not in its folder",
    "the root journal keeps no mirror of a ticket's transitions",
    "history.md is not regenerated at a transition",
    "a hand-edited history.md is not refused",
    "a ticket opened before #103 is refused for a history.md it never had",
    "a missing history.md beside the ticket's journal is not refused",
    "a ticket opened before #103 loses the config it recorded in .daw-sessions/",
    "a stale .daw-sessions config takes a new ticket's record from its folder",
    "a ticket opened before #103 has its config's witness read from its folder",
    "a rewritten prefix of a ticket's journal is not refused",
    "the pre hook never asks the ticket's proof",
    "the post hook never asks the ticket's proof",
    "a write to a ticket's receipts, journal or history gets no reason of its own",
    "the shell guard gives no reason of its own for a ticket's proof",
    "a ticket's recorded config is written to .daw-sessions/",
    "the recorded config's witness goes to the root journal",
    "the recorded config's witness is read from the root journal",
    "the evidence an edge accepted is not copied into the ticket's folder",
    "a block review is copied under the whole N/M marker",
    "a block review is copied only on a move that adds a history entry",
    "the impact verdict is copied on every transition",
    "a go-back proposal no gate reads is copied into the ticket's folder",
    "a gate reads evidence only from .daw-work/",
    "a refused edge out of CLASSIFY leaves its config in an unborn folder",
)


def test_103_every_check_that_moved_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in REFUSALS_103 if r not in listed]
    assert not missing, "checks of #103 with no fault in scripts/mutate.py: %s" % missing


def test_103_every_fault_still_applies_where_it_was_written():
    """A fault whose anchor is gone injects nothing and is reported caught. In a
    copy of the tree it asks nothing, as `every_fault_applies` says, and is no
    skip: "Test first" runs this file in such a copy and takes a skip for a test
    that did not run."""
    kit.every_fault_applies()


def test_103_the_ticket_proof_tests_reach_no_forge_and_no_model():
    src = _source("test_ticket_proof.py")
    assert not re.search(r"""\[\s*["'](gh|az|opencode|claude)["']""", src)
    assert '"clone", "-q", "--branch"' in src, "the clone is what C2-C7 are about"


def _source(name):
    path = os.path.join(ROOT, "tests", name)
    assert os.path.isfile(path), "tests/%s is missing" % name
    with open(os.path.join(ROOT, "tests", name), encoding="utf-8") as fh:
        return fh.read()


def test_no_new_test_runs_a_forge_cli_itself():
    for name in NEW_TESTS + ("test_forge.py",):
        src = _source(name)
        assert not re.search(r"""\[\s*["'](gh|az)["']""", src), \
            "%s runs gh or az itself instead of a fake on PATH" % name


def test_the_tests_that_reach_a_forge_put_the_fakes_first_on_path():
    for name in FORGE_TESTS:
        src = _source(name)
        assert "from fakecli import FakeCLI" in src, name
        assert "FakeCLI(tmp_path, monkeypatch)" in src, name
    fake = _source("fakecli.py")
    # The fake answers only the routes a test gave it; anything else fails.
    assert 'sys.stderr.write("no route for: %s\\n" % line)' in fake
    assert "if \"fetch\" in args:" in fake, "the fake git lets a fetch reach the network"


# #105 C10: `daw verify`'s checks each have a fault the suite catches, and its
# tests run on temporary repositories and fake forge CLIs: no paid model, no
# real CI.
REFUSALS_105 = (
    "verify lets a branch that names no ticket pass",
    "verify passes a receipt that is not the one its validator computes",
    "verify does not read a validator's failure on the committed artifact as a failure",
    "verify re-runs SAST without the day it is asked on",
    "verify passes a gate the state claims with no receipt",
    "verify passes a receipt no validator is recorded as writing",
    "verify refuses a SAST receipt for the day it was earned",
    "verify passes a journal that is not the state's history",
    "verify passes a run that does not replay",
    "verify passes a history.md that is not the journal's",
    "verify passes an edited recorded config",
    "verify asks the forge with a recorded workspace that is not {slug, sha}",
    "verify passes a workspace commit the forge does not have",
    "verify passes when the forge cannot be asked",
    "a workspace repo the token cannot read reads as no such commit",
    "gh's no-such-commit reads as no verdict",
    "verify lets a legacy ticket pass where the config forbids it",
    "a validator under --check still writes its receipt and journal line",
    "a validator under --check still writes its report",
    "a detached checkout ignores the branch verify names",
    "the GitHub template checks the pull request out without its history",
    "the Azure template hands the pipeline a secret beyond its own token",
)
# Each rule `daw verify` prints, and `--check`, named by at least one fault.
RULES_105 = {"V0": "names no ticket", "V1": "its validator computes",
             "V2": "claims with no receipt", "V3": "journal that is not the state's history",
             "V4": "edited recorded config", "V5": "legacy ticket", "--check": "under --check"}


def test_105_every_check_of_daw_verify_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in REFUSALS_105 if r not in listed]
    assert not missing, "checks of #105 with no fault in scripts/mutate.py: %s" % missing
    for rule, words in RULES_105.items():
        assert any(words in r for r in REFUSALS_105), "%s has no fault" % rule


def test_105_the_verify_tests_reach_no_real_forge_no_model_and_no_ci():
    for name in ("test_daw_verify.py", "test_ci_templates.py"):
        src = _source(name)
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude)["']""", src), name
        # The templates' tests read the token's NAME out of the YAML; they
        # run nothing.
        assert "subprocess" not in src or name == "test_daw_verify.py", name
    verify = _source("test_daw_verify.py")
    assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "AZURE" + "_DEVOPS")), verify)
    assert "from fakecli import FakeCLI" in verify
    assert "FakeCLI(tmp_path, monkeypatch)" in verify
    assert "tmp_path_factory.mktemp(" in verify and "make_repo(base)" in verify


# #109 C8: each limit and each refusal of the parked state has a fault the
# suite catches, and its tests run on temporary repositories with no model.
REFUSALS_109 = (
    "a parked ticket walks forward",
    "validate() lets a parked ticket's forward edge through",
    "transition.py asks a parked ticket for its gates before it names the park",
    "going back from a parked ticket is refused",
    "a pause of a parked ticket is refused",
    "reaching IDLE keeps the ticket parked",
    "the gate counter never parks at limits.gate-attempts",
    "F-PRD-LOOP ignores limits.gate-attempts",
    "F-SPEC-LOOP ignores limits.gate-attempts",
    "a validator under --check counts a gate attempt",
    "an unpark does not start its counter again",
    "the review counter never parks at limits.review-rounds",
    "the same review written again is a new round",
    "a passing review is counted as a failed round",
    "a run that moved nothing is complete",
    "the ticket's run minutes never park at limits.ticket-minutes",
    "a repository may raise limits.gate-attempts",
    "a repository may raise limits.review-rounds",
    "a repository may raise limits.ticket-minutes",
    "a limit of 0 is accepted",
    "daw unpark leaves the ticket parked",
    "a go-back approval passes another proposal",
    "a corrupt state reads as not parked",
    "the hook's corrupt-state finding does not say the ticket is parked",
    "a park leaves the ticket record's row as it was",
    "a verdict word that only starts with fail is a failed round",
    "an abandon leaves the ticket record's row parked",
    "a repaired state leaves the ticket record's row at corrupt-state",
    "a pause clears parked",
    "a write of the state clears parked",
    "validate() lets a pause clear parked",
    "a refused config falls back to the schema's limits",
    "a refused config takes a level's limits.gate-attempts over a lower one",
    "the agent's shell may unpark its own ticket",
    "an import of daw_park's unpark slips past the hook",
    "a review left by an earlier ticket counts as this one's round",
    "a shell write of parked passes the post hook's replay",
    "the replay lets a pause clear parked",
)
# Each limit of `limits.*` named by at least one fault.
LIMITS_109 = ("gate-attempts", "review-rounds", "ticket-minutes")


def test_109_every_limit_and_refusal_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in REFUSALS_109 if r not in listed]
    assert not missing, "limits and refusals of #109 with no fault in scripts/mutate.py: %s" \
        % missing
    for limit in LIMITS_109:
        assert sum(limit in r for r in REFUSALS_109) >= 2, "%s has too few faults" % limit
    # The ceiling the validators used to hold is gone, and so is its fault.
    assert not any("LOOP_CEILING" in r for r in listed)


def test_109_the_park_tests_reach_no_forge_and_no_model():
    src = _source("test_park.py")
    assert not re.search(r"""\[\s*["'](gh|az|opencode|claude)["']""", src)
    assert '"init", "-q", "--bare"' in src, "every test pushes to a bare origin of its own"
    assert "tmp_path" in src


# #111 C7: each rule of the worker's identity has a fault the suite catches,
# and its tests run on a local bare repository and fake `gh`/`az`: no forge,
# no network, no paid model.
RULES_111 = (
    "a worker's commit carries the person as its author",
    "a worker's commit carries the person as its committer",
    "the approving person is not journalled in `by`",
    "a worker starts without worker.identity",
    "forge_env does not hand DAW_GITHUB_TOKEN to the forge CLI",
    "forge_env keeps the tokens the person's shell would pass on",
    "a forge question drops the env it was handed",
    "gh runs outside the worker's environment",
    "the boot's gh runs outside the worker's environment",
    "az runs outside the worker's environment",
    "redact leaves the credential in the text",
    "redact does not say it replaced anything",
    "a journal line is written unredacted",
    "the gate's journal append skips redaction",
    "the journal's copy of the history skips redaction",
    "a receipt's journal line skips redaction",
    "a lease's journal line skips redaction",
    "the state a transition writes skips redaction",
    "the evidence copied into the ticket's folder skips redaction",
    "daw report prints the credential",
    "a run with full access starts without DAW_ISOLATED=1",
    "the receipt dedupe compares the unredacted record with the redacted last line",
)


def test_111_every_rule_of_the_worker_identity_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in RULES_111 if r not in listed]
    assert not missing, "rules of #111 with no fault in scripts/mutate.py: %s" % missing


def test_111_the_worker_tests_reach_no_real_forge_and_no_model():
    src = _source("test_worker_identity.py")
    assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|codex)["']""", src), \
        "test_worker_identity.py runs a forge CLI or a model itself"
    assert "from fakecli import FakeCLI" in src
    assert "FakeCLI(tmp_path, monkeypatch)" in src
    assert '"init", "-q", "--bare"' in src, "the push goes to a local bare repository"
    assert not re.search("|".join(("ANTHROPIC" + "_API_KEY", "OPENAI" + "_API_KEY")), src)


# ── #152: a new Spec's facts, the impact scan and the re-check (C7) ──────────
#
# Every rule F-SPEC-20 to F-SPEC-26, the widened W-SPEC-03, the old-ticket rule
# (C6), the record and re-check of the facts (C3) and the impact scan's
# validator and gate (C4), each named by at least one fault, and their tests
# run on temporary git repositories with fixtures standing in for the scanner:
# no forge, no paid model.
RULES_152 = ("F-SPEC-20", "F-SPEC-21", "F-SPEC-22", "F-SPEC-23", "F-SPEC-24", "F-SPEC-25",
             "F-SPEC-26", "W-SPEC-03", "C3", "C4", "C6")
TESTS_152 = ("test_spec_facts.py", "test_facts_recheck.py", "test_impact_scan.py")


def test_152_every_rule_and_gate_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = [re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()]
    mine = [name for name in listed if name.startswith("#152 ")]
    for rule in RULES_152:
        assert any(name.startswith("#152 %s:" % rule) for name in mine), \
            "%s of #152 has no fault in scripts/mutate.py" % rule
    for gate in ("the facts gate disappears from the hook",
                 "the facts gate disappears from the sanctioned helper",
                 "the impact scan gate disappears from the hook",
                 "the impact scan gate disappears from the sanctioned helper",
                 "daw verify passes a stale fact"):
        assert any(gate in name for name in mine), "no fault removes: %s" % gate


def test_152_the_tests_reach_no_forge_and_no_model():
    for name in TESTS_152:
        src = _source(name)
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|codex)["']""", src), name
        assert "tmp_path" in src, name
        assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "ANTHROPIC")), src), name


# #160 C7: each rule of `/daw-explore` and of the DISCOVERY tier's retirement
# has a fault the suite catches, and its tests run on local bare repositories
# with no forge, no network and no paid model.
RULES_160 = (
    "daw new lets a new ticket into DISCOVERY",
    "the validator lets a new ticket enter DISCOVERY",
    "the graph has an edge into DISCOVERY again",
    "the notes are not written in the record's commit",
    "the registry listing counts the notes as records",
    "daw explore writes a proposal inside a ticket",
    "daw explore approve creates every proposed ticket, not only the approved ones",
    "an empty daw explore approve creates every proposed ticket",
    "daw new takes its notes through a symlink",
    "daw new pushes notes read from outside the checkout",
    "daw new pushes notes read from the repository's .git directory",
    "daw new pushes notes read from a gitignored file",
    "an unexpected error mid approve loses the marks of the tickets created before it",
    "a rerun of daw explore approve opens a second issue for the same ticket",
    "an open DISCOVERY ticket can no longer close",
    "the DISCOVERY refusal blocks the resume of a paused ticket",
    "DISCOVERY closes with no commit and no pull request",
)


def test_160_every_rule_of_daw_explore_has_a_mutation_in_the_list():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    missing = [r for r in RULES_160 if r not in listed]
    assert not missing, "rules of #160 with no fault in scripts/mutate.py: %s" % missing


def test_160_the_explore_tests_reach_no_forge_and_no_model():
    src = _source("test_daw_explore.py")
    assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|codex)["']""", src)
    assert '"init", "-q", "--bare"' in src, "every test pushes to a bare origin of its own"
    assert not re.search("|".join(("ANTHROPIC" + "_API_KEY", "OPENAI" + "_API_KEY")), src)


# ── #118: blocks declare their order, and CODE runs them several at once (C6) ─
#
# Each rule, with its fault in scripts/mutate.py and the test that fails when
# the fault is in: the validator's four rules, the setting's two directions, the
# block's scope, the place and the order a block starts in, the conflict's
# restart, the counters, the final check, what may land and what a new start
# takes as done. Their tests run on temporary repositories with a fake tool.
RULES_118 = {
    "F-SPEC-11: a block that does not say what it waits for passes":
        "test_c1_a_block_with_no_readable_line_fails_f_spec_11_naming_it",
    "F-SPEC-11: a block with two `Depends on:` lines is read by its first":
        "test_c1_two_lines_in_one_block_are_no_order",
    "F-SPEC-11: a spec approved before is asked for the line":
        "test_c1_a_spec_approved_before_keeps_the_prose_rule_and_its_receipt",
    "F-SPEC-11: the receipt does not say the blocks declare an order":
        "test_c1_a_sound_order_passes_and_the_receipt_counts_the_blocks",
    "F-SPEC-11: daw verify does not compare the blocks a Spec's receipt counts":
        "test_verify_compares_what_the_specs_receipt_counts",
    "F-SPEC-17: a dependency on a block the spec does not have passes":
        "test_c1_a_dependency_on_a_block_that_does_not_exist_fails_f_spec_17_naming_it",
    "F-SPEC-17: a block number declared twice passes":
        "test_c1_a_block_number_declared_twice_fails_f_spec_17",
    "F-SPEC-18: a cycle passes": "test_c1_a_cycle_fails_f_spec_18_and_prints_it",
    "F-SPEC-19: two blocks that may run at once list the same file":
        "test_c2_two_independent_blocks_with_one_file_fail_naming_both_and_the_file",
    "F-SPEC-19: an order through another block is not one":
        "test_c2_a_file_shared_in_order_passes_also_through_another_block",
    "F-SPEC-19: another spelling of a path is another file":
        "test_c2_another_spelling_of_the_path_is_the_same_file",
    "setting: a repository says how many blocks run at once":
        "test_118_a_repository_cannot_set_how_many_blocks_run_at_once",
    "setting: a person runs more blocks at once than the organization allows":
        "test_118_a_person_raises_their_own_and_never_past_the_organization",
    "scope: a block's run writes any file of the ticket":
        "test_c4_any_other_file_is_refused_naming_the_block_and_the_path",
    "scope: a block's run writes outside the repository, another block's worktree say":
        "test_c4_a_path_outside_the_repository_is_refused_too",
    "scope: a link leads a block's write into another block's file":
        "test_c4_a_link_is_judged_by_where_it_leads_and_by_its_name",
    "scope: a value that names no block is no scope at all":
        "test_c4_a_value_that_names_no_block_refuses_every_write",
    "scope: a block's run moves its ticket": "test_a_blocks_run_moves_no_ticket",
    "slots: more blocks run at once than `parallel.blocks`":
        "test_c3_two_blocks_run_at_once_and_the_third_starts_when_one_is_integrated",
    "order: a block starts before the ones it depends on are integrated":
        "test_c3_a_block_waits_for_every_block_it_depends_on",
    "conflict: the next attempt starts from the old commit":
        "test_c5_a_conflict_fails_the_second_block_which_starts_again_from_the_new_commit",
    "conflict: the merge that failed is left in the ticket's checkout":
        "test_c5_conflicts_count_towards_the_review_limit",
    "conflict: what the last attempt did is lost with its worktree":
        "test_c5_work_left_by_a_run_that_was_stopped_is_handed_on_as_a_patch",
    "counters: a failed attempt is no round of its block":
        "test_the_review_limit_parks_and_the_blocks_at_work_finish_and_are_recorded",
    "counters: every block climbs the first one's ladder":
        "test_the_ladder_climbs_for_the_block_that_failed_and_no_other",
    "counters: the minutes of a block's runs are not the ticket's":
        "test_the_runs_minutes_count_towards_the_tickets",
    "counters: a block starts after the ticket is parked":
        "test_the_review_limit_parks_and_the_blocks_at_work_finish_and_are_recorded",
    "final: the blocks are never tested together":
        "test_when_every_block_is_integrated_one_run_proves_them_all",
    "final: a block whose test fails once they are together does not go back":
        "test_a_block_whose_test_fails_once_they_are_together_goes_back",
    "final: required tests that could not start are taken as done":
        "test_a_final_run_that_cannot_start_is_recorded_and_parks_where_tests_are_required",
    "final: tests that could not start leave no receipt":
        "test_a_final_run_that_cannot_start_is_recorded_and_parks_where_tests_are_required",
    "landing: a file the block does not list is integrated":
        "test_a_file_the_block_does_not_list_fails_the_attempt_and_never_lands",
    "landing: what a reviewer changed is integrated":
        "test_a_failed_review_corrects_in_the_same_worktree_with_what_it_said",
    "landing: a review with no verdict passes":
        "test_a_review_without_a_clear_pass_is_a_failure",
    "landing: a block is integrated under step-by-step with nobody's approval":
        "test_under_step_by_step_a_reviewed_block_waits_for_its_commits_approval",
    "start: an integrated block is implemented again":
        "test_a_stop_file_stops_every_block_and_the_next_run_goes_on",
    "start: a block whose text changed since is taken as done":
        "test_a_block_whose_text_changed_since_is_implemented_again",
    "start: a closeout left uncommitted refuses blocks that are all integrated":
        "test_a_closeout_left_uncommitted_goes_on_when_every_block_is_integrated",
    "start: a block that goes back starts over work that is not committed":
        "test_a_block_that_goes_back_does_not_start_over_an_uncommitted_closeout",
    "start: the blocks run in worktrees that have no hooks":
        "test_the_blocks_do_not_start_where_nothing_would_judge_them",
    "start: the hooks of a block's run judge the ticket's checkout":
        "test_c3_each_run_is_the_blocks_own_and_its_reviews_are_other_runs",
}
TESTS_118 = ("test_spec_blocks.py", "test_block_scope.py", "test_parallel_blocks.py")


def test_118_c6_every_rule_has_a_mutation_and_the_test_that_kills_it():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    mine = {name[len("#118 "):] for name in listed if name.startswith("#118 ")}
    assert mine == set(RULES_118), "only in one of the two lists: %s" % (mine ^ set(RULES_118))
    for rule in ("F-SPEC-11", "F-SPEC-17", "F-SPEC-18", "F-SPEC-19", "scope", "slots", "order",
                 "conflict", "counters", "final"):
        assert any(name.startswith(rule + ":") for name in mine), "%s has no fault" % rule
    source = "\n".join(_source(name) for name in TESTS_118 + ("test_daw_config_levels.py",
                                                              "test_specs_verify.py"))
    for name, test in RULES_118.items():
        assert "\ndef %s(" % test in source, "%s: no test %s" % (name, test)


def test_118_c6_every_criterion_runs_on_temporary_repositories_with_a_fake_tool():
    text = {name: _source(name) for name in TESTS_118}
    for n in range(1, 6):
        assert any("\ndef test_c%d_" % n in src for src in text.values()), "no test for C%d" % n
    for name, src in text.items():
        assert "tmp_path" in src, name
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|codex|copilot|gemini)["']""",
                             src), "%s starts a real tool" % name
        assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "ANTHROPIC")), src), name
    # The one place that starts `daw run` or `daw blocks` with a tool to start
    # puts the fake one first on PATH.
    src = text["test_parallel_blocks.py"]
    assert 'out["PATH"] = str(fake_tool(self.top)) + os.pathsep' in src
    assert src.count("live.start(") == 1 and "env=self.environ(**fake)" in src
    assert "subprocess.run(" not in src


# #154: a ticket waits on another. Each rule, with its fault in
# scripts/mutate.py and the test that fails when the fault is in: when a
# blocker is closed and merged, the registry and the record, who may write a
# link, the one source, the forge's relation, what is refused, the verdict's
# order, what is not known, the run, the list and the moves.
RULES_154 = {
    "closed: a blocker still open on origin stops blocking once it merged":
        "test_c1_blocked_until_the_blocker_is_closed_with_its_parts_merged",
    "closed: a CLOSEOUT somebody still owns is closed":
        "test_c1_blocked_until_the_blocker_is_closed_with_its_parts_merged",
    "closed: a paused blocker is closed":
        "test_c1_blocked_until_the_blocker_is_closed_with_its_parts_merged",
    "closed: the first of several branches naming the blocker is read":
        "test_c1_a_branch_or_a_state_that_cannot_be_read_is_unknown",
    "closed: a state that cannot be read is an open one":
        "test_c1_a_branch_or_a_state_that_cannot_be_read_is_unknown",
    "merged: a closed blocker with nothing merged stops blocking":
        "test_c1_blocked_until_the_blocker_is_closed_with_its_parts_merged",
    "merged: a row that says done stands in for the forge":
        "test_c1_the_forge_decides_whatever_the_rows_say",
    "merged: one part's merge is enough":
        "test_c1_every_part_has_to_merge_and_a_dropped_part_does_not_count",
    "merged: a dropped part has to merge too":
        "test_c1_every_part_has_to_merge_and_a_dropped_part_does_not_count",
    "merged: an unsplit ticket's repository is never found on the forge":
        "test_c1_an_unsplit_ticket_is_asked_in_the_repository_its_clone_comes_from",
    "registry: one that cannot be fetched holds no links":
        "test_c1_a_registry_that_cannot_be_fetched_is_unknown",
    "registry: a repository with no origin that fetched one before has none":
        "test_c1_a_registry_that_cannot_be_fetched_is_unknown",
    "record: another write of the record loses its links":
        "test_c1_the_link_survives_every_other_write_of_the_record",
    "record: a blocker named twice is taken":
        "test_c1_the_field_is_a_list_of_ids_none_twice",
    "record: a blocker may be any text":
        "test_c1_the_field_is_a_list_of_ids_none_twice",
    "person: a run writes what its ticket waits on":
        "test_c1_both_commands_are_a_persons_never_a_runs",
    "person: the agent's shell unblocks its own ticket":
        "test_c1_the_agents_shell_cannot_unblock_its_ticket",
    "person: an import of daw_blockers' unblock slips past the hook":
        "test_c1_the_agents_shell_cannot_unblock_its_ticket",
    "source: under issue the record's field is ignored in silence":
        "test_c2_a_record_that_carries_the_field_is_refused_and_never_merged",
    "source: under issue the forge's relation is never asked":
        "test_c2_the_answer_is_the_relation_github_has",
    "source: under counter the forge's relation is asked":
        "test_c2_under_counter_the_forges_relation_is_never_read",
    "source: under issue daw block writes the record":
        "test_c2_daw_block_writes_nothing_and_names_the_forges_command",
    "source: daw block reads the settings of the folder it is called from":
        "test_c2_daw_block_reads_the_settings_from_a_folder_below_the_root",
    "source: a family's issues are asked in the member":
        "test_c2_a_familys_issues_are_asked_in_the_workspace",
    "source: daw list --repos asks an entry's workspace for its issues":
        "test_154_c5_repos_asks_each_repositorys_own_issues",
    "forge: an issue of another repository is read as this one's":
        "test_c2_a_blocking_issue_that_is_no_ticket_here_is_refused_naming_it",
    "forge: a blocking issue with no ticket is ignored":
        "test_c2_a_blocking_issue_that_is_no_ticket_here_is_refused_naming_it",
    "forge: a full page is the whole relation":
        "test_c2_an_answer_that_is_not_the_whole_relation_is_unknown",
    "forge: an issue of another shape is left out of the relation":
        "test_c2_an_answer_that_is_not_the_whole_relation_is_unknown",
    "forge: an issue closed as not planned is closed work":
        "test_c2_an_issue_closed_as_not_planned_is_a_dropped_blocker",
    "forge: Azure DevOps' successor blocks its predecessor":
        "test_c2_azures_predecessor_blocks_and_its_successor_does_not",
    "forge: a work item in a state DAW does not know is closed":
        "test_c2_which_work_item_states_close_a_blocker",
    "forge: a removed work item is only an open one":
        "test_c2_which_work_item_states_close_a_blocker",
    "forge: a work item of another shape has no predecessors":
        "test_c2_a_work_item_of_another_shape_is_unknown",
    "refused: a ticket may wait on itself":
        "test_c3_a_missing_blocker_and_itself_are_not_written",
    "refused: a blocker with no record may be written":
        "test_c3_a_missing_blocker_and_itself_are_not_written",
    "refused: a blocker whose record is broken is one with no record":
        "test_c3_what_is_read_wrong_is_refused_naming_the_tickets_and_unblock_repairs_it",
    "refused: the walk asks what blocks a ticket whose record is broken":
        "test_c3_an_open_blocker_whose_record_is_broken_is_refused_naming_it",
    "refused: a cycle is written":
        "test_c3_a_cycle_is_not_written_and_is_named",
    "refused: a cycle in the records is read as a wait":
        "test_c3_what_is_read_wrong_is_refused_naming_the_tickets_and_unblock_repairs_it",
    "refused: a link is judged before the race and not after it":
        "test_c3_two_clones_cannot_write_the_two_halves_of_a_cycle",
    "refused: a cycle on the forge is read as a wait":
        "test_c3_a_cycle_on_the_forge_is_named_and_each_issue_is_asked_once",
    "refused: the walk goes on through closed issues":
        "test_c3_the_walk_stops_at_a_closed_blocker",
    "order: a wait hides what is refused":
        "test_c3_every_reason_is_listed_and_refused_comes_first",
    "order: what is not known hides a wait":
        "test_c3_every_reason_is_listed_and_refused_comes_first",
    "unknown: a relation the forge cannot give is no relation":
        "test_c4_a_forge_that_does_not_answer_is_unknown_and_an_unattended_start_is_refused",
    "unknown: a merge the forge cannot confirm is a merge":
        "test_c4_a_merge_the_forge_cannot_confirm_is_unknown",
    "unknown: an error nobody expected clears the ticket":
        "test_c4_an_error_nobody_expected_is_unknown_never_clear",
    "unknown: a forge that is down is waited for once per question":
        "test_c4_a_forge_that_failed_once_is_not_waited_for_again",
    "unknown: where the links are is read again for every ticket":
        "test_c4_where_the_links_are_is_asked_once_for_a_whole_listing",
    "unknown: a repository the forge does not find is the forge down":
        "test_c4_a_forge_that_failed_once_is_not_waited_for_again",
    "unknown: the forge's words reach the terminal as they came":
        "test_c4_what_the_forge_says_is_printed_without_its_control_characters",
    "unknown: the relation is asked in the process's own environment":
        "test_c4_the_forge_is_asked_in_the_environment_it_is_given",
    "unknown: the merge is asked in the process's own environment":
        "test_c4_the_forge_is_asked_in_the_environment_it_is_given",
    "run: daw run starts a ticket that waits":
        "test_c6_daw_run_refuses_a_blocked_ticket_before_it_takes_it",
    "run: daw run starts a ticket nobody could judge":
        "test_c4_a_merge_the_forge_cannot_confirm_is_unknown",
    "list: a dropped blocker unblocks in silence":
        "test_154_c5_a_dropped_blocker_is_shown_with_the_command_that_removes_the_link",
    "list: a dropped blocker is shown as any other":
        "test_154_c5_a_dropped_blocker_is_shown_with_the_command_that_removes_the_link",
    "list: a finished ticket is asked about":
        "test_154_c5_a_dropped_blocker_is_shown_with_the_command_that_removes_the_link",
    "list: --blocked filters nothing":
        "test_154_c5_the_filters_keep_what_is_blocked_and_what_waits_on_a_ticket",
    "list: --blocked-by keeps a ticket whose wait is over":
        "test_154_c5_a_blocker_that_no_longer_blocks_is_not_a_filters_answer",
    "list: a cycle is not shown":
        "test_154_c5_a_ticket_whose_links_cannot_be_read_says_why",
    "move: a transition does not ask what the ticket waits on":
        "test_c6_from_any_phase_a_session_is_warned_and_goes_on_and_a_run_is_refused",
    "move: a run is only warned":
        "test_c6_from_any_phase_a_session_is_warned_and_goes_on_and_a_run_is_refused",
    "move: a session is refused":
        "test_c6_from_any_phase_a_session_is_warned_and_goes_on_and_a_run_is_refused",
    "move: a session goes on with no warning":
        "test_c6_from_any_phase_a_session_is_warned_and_goes_on_and_a_run_is_refused",
    "move: a preview asks the forge":
        "test_c6_going_back_an_abandon_and_a_preview_ask_nothing",
    "move: a refused resume leaves the checkout on the ticket's branch":
        "test_c6_a_refused_resume_puts_the_checkout_back_and_a_warned_one_goes_on",
}
TESTS_154 = ("test_ticket_blockers.py", "test_ticket_blockers_forge.py",
             "test_ticket_blockers_moves.py")


def test_154_c7_every_rule_has_a_mutation_and_the_test_that_kills_it():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    mine = {name[len("#154 "):] for name in listed if name.startswith("#154 ")}
    assert mine == set(RULES_154), "only in one of the two lists: %s" % (mine ^ set(RULES_154))
    for rule in ("closed", "merged", "registry", "record", "person", "source", "forge", "refused",
                 "order", "unknown", "run", "list", "move"):
        assert any(name.startswith(rule + ":") for name in mine), "%s has no fault" % rule
    source = "\n".join(_source(name) for name in TESTS_154 + ("test_daw_list.py",))
    for name, test in RULES_154.items():
        assert "\ndef %s(" % test in source, "%s: no test %s" % (name, test)


def test_154_c7_every_criterion_runs_on_local_repositories_with_a_fake_forge():
    text = {name: _source(name) for name in TESTS_154 + ("test_daw_list.py", "blockers_kit.py")}
    for n in range(1, 7):
        assert any(re.search(r"\ndef test_(154_)?c%d_" % n, src) for src in text.values()), \
            "no test for C%d" % n
    for name, src in text.items():
        # No test starts a forge's CLI or an agent tool itself: `gh` and `az`
        # are the fakes `FakeCLI` puts first on PATH, and `daw run` starts the
        # fake tool.
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|codex|copilot|gemini)["']""",
                             src), "%s starts a real tool" % name
        assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "ANTHROPIC")), src), name
    for name in TESTS_154:
        assert "from fakecli import FakeCLI" in text[name], name
        assert "tmp_path" in text[name], name
    # Every origin is a bare repository beside the clone.
    assert '"init", "-q", "--bare"' in text["blockers_kit.py"]
    assert "http" not in text["blockers_kit.py"], "an origin of a test is not on this disk"
    moves = text["test_ticket_blockers_moves.py"]
    assert "PATH=str(stub.parent) + os.pathsep" in moves and "fake_tool.py" in moves


# #234: the tests that look at a running program wait and read in one way. Each
# rule, with its fault in scripts/mutate.py and the test that fails when the
# fault is in: how a file still being written is read, how a wait ends and what
# its failure says, that nothing is left running, what the check of tests/
# refuses, its exceptions, and the fake tool's held step.
RULES_234 = {
    "read: a last line that is half written is read":
        "test_c1_a_half_written_last_line_is_left_for_the_next_read",
    "read: a broken line in the middle is skipped":
        "test_c2_a_broken_line_that_ends_is_an_error_naming_the_file_and_the_line",
    "wait: a program that ended is waited for":
        "test_c3_a_program_that_ended_first_ends_the_wait_with_its_code_and_output",
    "wait: a wait for what the test did not start ends in silence at the limit":
        "test_c4_a_wait_for_what_the_test_did_not_start_has_the_same_limit",
    "failure: it loses the program's exit code":
        "test_c3_a_program_that_ended_first_ends_the_wait_with_its_code_and_output",
    "failure: it loses the program's output":
        "test_c3_a_program_that_ended_first_ends_the_wait_with_its_code_and_output",
    "failure: it does not say what was waited for":
        "test_c4_at_the_limit_the_program_is_ended_and_no_process_of_it_is_left",
    "end: a tool the program started outlives the limit":
        "test_c4_at_the_limit_the_program_is_ended_and_no_process_of_it_is_left",
    "end: a test that fails leaves its program running":
        "test_c3_a_program_is_never_left_running_when_a_test_fails",
    "refused: a test may sleep":
        "test_c5_each_way_to_write_one_is_refused_naming_file_line_and_what_to_use",
    "refused: a test may start a thread":
        "test_c5_each_way_to_write_one_is_refused_naming_file_line_and_what_to_use",
    "refused: a test may start a program and leave it":
        "test_c5_each_way_to_write_one_is_refused_naming_file_line_and_what_to_use",
    "refused: a call inside a program held as text is not seen":
        "test_c5_each_way_to_write_one_is_refused_naming_file_line_and_what_to_use",
    "exceptions: one call's exception covers its whole file":
        "test_c5_an_exception_covers_its_file_and_its_call_and_no_other",
    "exceptions: one nothing needs any more passes":
        "test_c6_an_exception_nothing_needs_any_more_is_refused_naming_it",
    "order: a held step of the fake tool goes on by itself":
        "test_c7_a_held_step_nobody_lets_go_fails_and_never_goes_on_by_itself",
}


def test_234_c8_every_rule_has_a_mutation_and_the_test_that_kills_it():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    mine = {name[len("#234 "):] for name in listed if name.startswith("#234 ")}
    assert mine == set(RULES_234), "only in one of the two lists: %s" % (mine ^ set(RULES_234))
    source = _source("test_live.py") + _source("test_live_rule.py")
    for name, test in RULES_234.items():
        assert "\ndef %s(" % test in source, "%s: no test %s" % (name, test)


# ── #236 C7: every rule of asking has a fault, and names the test that kills it ──
#
# The faults of scripts/mutate.py that start with `#236 `: what ask.py takes for
# an answer and for a failure, what each kind of step does when it could not
# ask, the two reports of the issue, and the check that nothing else starts git
# or a forge's CLI.
RULES_236 = {
    "ask: a value of a question nobody could ask reads as empty":
        "test_c1_one_that_fails_is_could_not_ask_with_what_it_said",
    "ask: a complaint beside an exit the caller named is still a no":
        "test_c1_a_no_with_a_complaint_is_a_failure_unless_it_is_an_act",
    "ask: a sentence that only quotes a known no is one":
        "test_c1_a_text_that_only_quotes_a_known_no_is_a_failure",
    "ask: what the program started outlives the limit":
        "test_c1_one_that_does_not_finish_is_ended_with_all_it_started",
    "ask: git may stop to ask a person":
        "test_c1_nothing_asked_can_prompt",
    "ask: a reason carries the credentials of a URL":
        "test_c1_the_reason_is_one_short_line_with_no_credential",
    "ask: a command goes on past a question nobody caught":
        "test_c1_a_command_ends_with_2_and_one_line",
    "answers: a folder that is not a repository is a failure":
        "test_c2_a_folder_that_is_not_a_repository_is_an_answer",
    "answers: a broken repository is one that is not there":
        "test_c2_a_broken_repository_is_not_one_that_is_not_there",
    "answers: a detached HEAD cannot be asked about":
        "test_c2_no_remote_a_detached_head_and_no_file_are_answers",
    "answers: a commit git cannot read has no such file":
        "test_c2_a_commit_git_cannot_read_is_not_a_file_that_is_not_there",
    "guards: the hook lets through what it could not look at":
        "test_c3_each_question_that_fails_refuses_the_step",
    "guards: after a command, a question that failed is no finding":
        "test_after_a_command_it_says_it_could_not_look_never_that_the_state_is_corrupt",
    "guards: a gate whose evidence could not be asked for is claimed":
        "test_c3_each_question_that_fails_refuses_the_step",
    "guards: the pr gate passes when its forge could not be asked":
        "test_c4_a_failing_list_is_no_verdict",
    "guards: the pr gate says nothing where no forge can be asked":
        "test_236_on_a_host_no_forge_answers_for_the_gate_passes_and_says_so",
    "guards: a receipt whose number the forge has nothing under locks the ticket":
        "test_236_a_receipt_whose_number_the_forge_has_nothing_under_asks_by_the_branch",
    "guards: a hook waits for git longer than its tool waits for the hook":
        "test_a_hooks_own_guards_wait_no_longer_than_ten_seconds_for_git",
    "guards: a run commits what it could not search for credentials":
        "test_c3_each_question_that_fails_refuses_the_step",
    "guards: a clone nobody could look at is written":
        "test_c3_each_question_that_fails_refuses_the_step",
    "guards: a broken git stops a repository with no ticket":
        "test_a_repository_that_does_not_use_daw_is_not_stopped_by_a_broken_git",
    "notices: a hook that only records refuses":
        "test_a_hook_that_only_records_goes_on_and_says_it_on_stderr",
    "notices: one that could not look says nothing":
        "test_c1_a_notice_is_said_once_per_reason",
    "index: a row nobody could read is of the initiative's own ticket":
        "test_c4_an_index_that_cannot_be_read_stops_and_asks_nothing_else",
    "family: a clone whose fetch failed is a plain one":
        "test_c5_a_sibling_whose_fetch_failed_is_an_old_copy_and_says_why",
    "family: the ticket's repository is fetched whatever git said":
        "test_c5_the_tickets_repository_whose_fetch_failed_is_not_fetched_nor_merged",
    "blockers: a part git cannot read hides another that is open":
        "test_236_a_part_git_cannot_read_hides_no_other_part_that_is_open",
    "family: a record nobody could read is not said":
        "test_236_a_record_that_could_not_be_read_is_said_before_the_index_answers",
    "check: a script may start git by itself":
        "test_c6_each_way_to_start_one_is_refused_naming_file_line_and_what_to_use",
    "check: a program that cannot be read passes":
        "test_c6_each_way_to_start_one_is_refused_naming_file_line_and_what_to_use",
    "check: an exception whose call is gone passes":
        "test_c6_an_exception_covers_its_function_and_one_nobody_needs_is_refused",
    "check: a function that asks and says nothing of itself passes":
        "test_c6_a_function_that_asks_and_is_not_listed_is_refused",
}


def test_c7_every_rule_of_asking_has_a_mutation_and_the_test_that_kills_it():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    mine = {name[len("#236 "):] for name in listed if name.startswith("#236 ")}
    assert mine == set(RULES_236), "only in one of the two lists: %s" % (mine ^ set(RULES_236))
    source = "".join(_source(f) for f in (
        "test_ask.py", "test_ask_answers.py", "test_ask_guards.py",
        "test_ask_guards_tickets.py", "test_ask_guards_specs.py", "test_ask_rule.py",
        "test_forge.py", "test_family_index_pr.py", "test_family_impact.py",
        "test_family_next.py", "test_ticket_blockers.py"))
    for name, test in RULES_236.items():
        assert "\ndef %s(" % test in source, "%s: no test %s" % (name, test)


# #233: a fault is judged by the check known to catch it. Each rule, by the
# criterion it belongs to, with its faults in scripts/mutate.py. What catches
# each is its line in scripts/catchers.d/, which `mutate.py` runs to say so.
RULES_233 = {
    "C1: only the test a line names runs": (
        "#233: every fault pays for the whole suite again, whatever its lines say",
        "a line whose catcher stayed green beside a red one is not named",
        "a line whose catcher stayed green beside a red one undoes the kill",
        "#233: a line may name a fault the list does not have",
        "#233: a line may name a test the tree does not have"),
    "C2: only the unit of the check runs, and only its own words count": (
        "#233: --unit runs every unit of the suite",
        "#233: a check counts as red because another check of its unit is",
        "#233: the unit of a catcher stops at another check's red",
        "#233: a shared helper going red for any label is the one a line names"),
    "C3: with no catcher red, the whole suite answers": (
        "#233: a fault its catchers miss survives without the whole suite being asked",
        "#233: a line that does not work alone is proposed all the same",
        "#233: a test is red in every mutated copy, for the anchor the fault itself replaced",
        "#233: a fault that survived leaves the run green",
        "#233: a catcher that hangs is waited for until the job is cancelled",
        "#233: a catcher that hangs undoes the red another one had already given"),
    "C4: a catcher already red stops its shard": (
        "#233: a catcher that is red with no fault injected is believed",
        "#233: a test that is skipped passes for a catcher that is green"),
    "C5: a fault the change adds comes with its line": (
        "#233: a fault a change adds needs no line",
        "#233: a fault the base already had with no line is asked for one",
        "#233: two faults may share a description, and a line could mean either"),
    "C6: a change selects the faults it can alter the answer of": (
        "#233: a fault the change adds or alters is not selected",
        "#233: a line the change alters does not select its fault",
        "#233: a touched file selects none of the faults that break it",
        "#233: a touched test file selects none of the faults it catches",
        "#233: a touched unit selects none of the faults it catches",
        "#233: the code every unit of the suite shares is no unit's",
        "#233: adding a fault selects every one that breaks mutate.py",
        "#233: a shard may slice another list than the plan's"),
    "C7: a change to the judging runs the whole list": (
        "a change to how a fault is judged narrows the mutation run instead of running it whole",
        "#233: a change to the reader of the lines is not one to how a fault is judged"),
    "C8: once a week and by hand, and not on a push": (
        "#233: a push to main starts the whole list again",
        "#233: the weekly run measures nothing"),
    "C9: every check is in the lines or in the ledger, and not in both": (
        "#233: a check no line names and the ledger does not carry is not said",
        "#233: a check a line names may stay in the ledger"),
    "C10: no job runs the whole suite per fault, and the load is a job of its own": (
        "#233: a job runs the whole list again to compare the ledger",
        "#233: the coverage waits for the runs of tests/ under load",
        "#233: the artifact actions of the mutations are named by a tag that can move",
        "the fast layer's 50 runs in CI go back to 5 in each of 10 jobs"),
    "C11: the shards come from what the catchers cost": (
        "a fault is priced at its copy of the tree, and not at what its catchers run",
        "a fault with no line is priced as if something were known to catch it",
        "a catcher with no measured cost is planned as free",
        "the plan aims a shard at its whole limit, not two thirds of it",
        "the plan forgets the baselines a shard pays",
        "#233: the faults of one catcher are scattered over the shards",
        "#233: a plan of more jobs than GitHub starts is handed to it"),
}


def test_233_c12_every_rule_has_a_fault_with_the_line_that_says_what_catches_it():
    spec = importlib.util.spec_from_file_location(
        "mutate_233", os.path.join(ROOT, "scripts", "mutate.py"))
    mutate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate)
    listed = {label for label, _ in mutate.MUTATIONS}
    ruled = [label for faults in RULES_233.values() for label in faults]
    assert len(ruled) == len(set(ruled)), "a fault is written under two rules"
    assert [rule.split(":")[0] for rule in RULES_233] == ["C%d" % n for n in range(1, 12)]
    missing = sorted(set(ruled) - listed)
    assert not missing, "rules of #233 with no fault in scripts/mutate.py: %s" % missing
    mine = {label for label in listed if label.startswith("#233: ")}
    assert mine <= set(ruled), "faults of #233 under no rule here: %s" % sorted(mine - set(ruled))
    # The reader refuses a line whose test or check is not in the tree, so one
    # that is read names something the suite runs.
    lines = mutate.read_catchers()
    bare = [label for label in ruled if not lines.get(label)]
    assert not bare, "faults of #233 with no line in scripts/catchers.d/: %s" % bare


# ── #248 C5: what keeps git from cleaning up behind a test has a fault each ───
#
# The faults of scripts/mutate.py that start with `#248 `: each key in the two
# places tests/conftest.py turns it off, what the machine passes to git, what
# the check of tests/ refuses, how far it reads, and its exceptions.
RULES_248 = {
    "environment: maintenance.auto is as git has it":
        "test_c2_another_global_configuration_turns_nothing_on",
    "environment: gc.auto is as git has it":
        "test_c1_the_environment_turns_each_key_off_where_there_is_no_repository",
    "environment: what the machine already passes to git is lost":
        "test_c1_what_the_machine_already_passes_to_git_is_kept_and_the_two_keys_win",
    "template: a new repository does not say maintenance.auto":
        "test_c3_a_script_that_drops_every_variable_of_git_finds_both_keys_off",
    "template: a new repository does not say gc.auto":
        "test_c1_every_new_repository_says_each_key_itself",
    "refused: a test may turn a key on":
        "test_c4_each_way_is_refused_naming_the_file_the_line_and_what_to_do",
    "refused: a test may touch the variables":
        "test_c4_each_way_is_refused_naming_the_file_the_line_and_what_to_do",
    "refused: a process may be given an environment of its own":
        "test_c4_each_way_is_refused_naming_the_file_the_line_and_what_to_do",
    "refused: a test may empty os.environ":
        "test_c4_each_way_is_refused_naming_the_file_the_line_and_what_to_do",
    "read: a program held as text is not":
        "test_c4_each_way_is_refused_naming_the_file_the_line_and_what_to_do",
    "read: who calls a helper that hands its environment on is not":
        "test_c4_a_helper_of_another_file_is_followed_to_who_calls_it",
    "exceptions: one covers its whole file":
        "test_c4_an_exception_covers_its_file_and_what_it_names_and_no_other",
    "exceptions: one nothing needs any more passes":
        "test_c4_an_exception_nothing_needs_any_more_is_refused_naming_it",
}


def test_248_c5_every_rule_has_a_mutation_and_the_test_that_kills_it():
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"), "--list"],
                         capture_output=True, text=True, check=True).stdout
    listed = {re.sub(r"^\s*\d+\.\s*", "", line).strip() for line in out.splitlines()}
    mine = {name[len("#248 "):] for name in listed if name.startswith("#248 ")}
    assert mine == set(RULES_248), "only in one of the two lists: %s" % (mine ^ set(RULES_248))
    source = _source("test_git_maintenance.py") + _source("test_git_maintenance_rule.py")
    for name, test in RULES_248.items():
        assert "\ndef %s(" % test in source, "%s: no test %s" % (name, test)


# ── #156: every rule of a split by part has a fault and the test that kills it ─
#
# The faults of scripts/mutate.py that start with `#156: `: what a record by
# part promises, what a split's plan may say, the PRD's copy, `daw part` and
# `daw notes` by letter, each reader of a part, and the size DEFINE decides.
RULES_156 = {
    "#156: record: a criterion may be in two parts":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: record: a part's criterion may be anything":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: a part may take no criterion":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: record: a dropped part has to keep a criterion":
        "test_c2_a_dropped_part_gives_its_criteria_away_and_a_dropped_criterion_has_its_reason",
    "#156: record: the criteria do not add up to the header's count":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: a dropped criterion is lost from the count":
        "test_c2_a_dropped_part_gives_its_criteria_away_and_a_dropped_criterion_has_its_reason",
    "#156: record: a criterion may be dropped and taken":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: it may say no count and no word on how it was split":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: how it was split may be any word":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: one by repository may carry what only a part has":
        "test_c2_a_record_by_repository_takes_nothing_of_one_by_part",
    "#156: record: a letter may be any name":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: a letter may have two rows":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: a part's ticket may be another part's":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: a dependency or a status of a part is not checked":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: record: a reader's rules are not asked when it is read":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: a writer's rules are not asked when it is written":
        "test_c2_a_record_by_repository_takes_nothing_of_one_by_part",
    "#156: contract: its owner may be no part":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: contract: its owner may be a dropped part":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: contract: no part has to be who uses it":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: contract: one may be offered twice":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: contract: its test may name none":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: contract: a cell of it may be empty or hold a `|`":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: reason: a cell of it may be empty or hold a newline":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: reason: it may be about nothing in the record":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: text may follow its tables":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: a row may be short of a cell":
        "test_c2_a_record_by_part_that_breaks_a_rule_is_refused_by_line",
    "#156: record: the contracts are lost on the next write":
        "test_c1_every_other_write_keeps_the_contracts_and_the_reasons",
    "#156: record: the reasons are lost on the next write":
        "test_c1_every_other_write_keeps_the_contracts_and_the_reasons",
    "#156: record: a parked part does not say so":
        "test_c1_a_record_by_part_reads_and_writes_the_same_text",
    "#156: text: a `|`, a newline or a control character reaches the record":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: text: an empty one reaches the record":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: part_of: a registry nobody can name is `no part`":
        "test_c1_part_of_raises_when_the_registry_cannot_be_named",
    "#156: part_of: a letter the record does not have is one of its parts":
        "test_c1_part_of_is_the_record_and_the_row_of_a_parts_ticket",
    "#156: part_of: a record by repository has parts by letter":
        "test_c7_every_reader_of_a_record_of_107_answers_as_before",
    "#156: part_of: a part of a DOC or a TASK is no part":
        "test_c1_a_ticket_of_each_type_is_split_and_its_parts_are_found",
    "#156: part: done by letter asks for the parent's merge":
        "test_c1_daw_part_moves_one_letter_and_done_needs_its_own_merge",
    "#156: part: a part is dropped by its letter with its criteria in it":
        "test_c6_no_writer_drops_a_part_with_its_criteria_in_it",
    "#156: part: a repository's name moves every part in it":
        "test_c2_daw_part_names_the_letters_when_it_is_given_another_name",
    "#156: split: the PRD's copy is not in the record's commit":
        "test_c1_eleven_criteria_in_one_repository_become_parts_each_with_its_ticket",
    "#156: split: --check writes the record":
        "test_c1_check_prints_the_split_and_writes_nothing",
    "#156: plan: a criterion may be left out":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: a part may take a criterion the PRD does not have":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: a part may use what no contract offers":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: a split may have one part":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: the letters may come in any order":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: there may be more parts than letters":
        "test_c2_more_parts_than_letters_are_refused",
    "#156: plan: a part may be over the ceiling with no reason":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: a part over the ceiling is refused with its reason too":
        "test_c1_a_part_over_the_ceiling_is_written_with_its_reason",
    "#156: plan: the organization's ceiling is not read":
        "test_c2_the_ceiling_is_the_organizations",
    "#156: plan: a key nobody knows is passed over":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: a missing key is not named":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: of a key written twice the last one counts":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: a list may be a text":
        "test_c2_a_faulty_split_is_refused_naming_the_fault_and_nothing_is_pushed",
    "#156: plan: one outside the checkout is pushed":
        "test_c2_the_plan_is_a_file_this_checkout_would_publish",
    "#156: plan: one the repository keeps unpublished is pushed":
        "test_c2_the_plan_is_a_file_this_checkout_would_publish",
    "#156: plan: one of any size is read":
        "test_c2_the_plan_is_a_file_this_checkout_would_publish",
    "#156: plan: the first part is active even when it waits on another":
        "test_c1_the_first_part_that_waits_on_none_is_active",
    "#156: flag: --part is passed over":
        "test_c2_the_old_part_flag_is_refused_naming_from",
    "#156: prd: a PRD behind a symlink is copied":
        "test_c2_a_prd_behind_a_symlink_is_not_copied",
    "#156: prd: one with no criterion is split":
        "test_c2_a_ticket_with_no_prd_or_no_criterion_is_not_split",
    "#156: prd: a copy that says other criteria is written":
        "test_c2_a_copy_that_would_lose_a_criterion_is_not_written",
    "#156: prd: a criterion's text is its first line":
        "test_c1_a_prd_in_one_file_is_copied_as_it_is",
    "#156: how: a run says it was approved":
        "test_c1_a_run_says_headless_and_splits_only_its_own_ticket",
    "#156: how: another ticket's autonomy is this one's":
        "test_c1_the_split_reads_the_autonomy_of_its_own_tickets_state",
    "#156: how: the record's autonomy is not read":
        "test_c1_the_split_says_autopilot_when_the_ticket_is_in_it",
    "#156: how: a state nobody can read is a person's approval":
        "test_c1_a_state_that_cannot_be_read_stops_the_split",
    "#156: run: one splits another ticket":
        "test_c1_a_run_says_headless_and_splits_only_its_own_ticket",
    "#156: run: a block's run splits its ticket":
        "test_c1_a_run_says_headless_and_splits_only_its_own_ticket",
    "#156: notes: a criterion the copy lacks is not named":
        "test_c1_notes_says_when_the_copy_lacks_a_criterion_of_the_part",
    "#156: notes: a part is shown the contracts of others":
        "test_c1_notes_of_a_part_leaves_out_the_contracts_of_others",
    "#156: notes: what the copy holds can drive the terminal":
        "test_c1_what_the_copy_holds_cannot_drive_the_terminal",
    "#156: next: the forge is asked for the parent's merge":
        "test_c5_the_next_part_waits_for_the_one_before_its_own_merge",
    "#156: next: a forge that does not answer is no merge":
        "test_c5_the_walk_gives_no_verdict_when_the_forge_does_not_answer",
    "#156: next: a dropped part is asked about":
        "test_c5_the_walk_ends_when_every_part_is_done_or_dropped",
    "#156: next: two parts of one repository share its checkout":
        "test_c5_two_parts_ready_in_one_repository_have_a_checkout_each",
    "#156: next: two parts of two repositories have a worktree each":
        "test_c5_two_parts_ready_in_two_repositories_have_their_clones",
    "#156: next: a part's ID names no walk":
        "test_c5_the_walk_takes_the_id_both_ways_and_a_parts_too",
    "#156: blocked: a part waits on nothing":
        "test_c5_a_part_waits_on_the_merge_of_each_part_it_depends_on",
    "#156: blocked: a part's wait is over by the parent's merge":
        "test_c5_a_part_waits_on_the_merge_of_each_part_it_depends_on",
    "#156: blocked: a part's wait nobody can judge is a wait":
        "test_c5_a_part_waits_on_the_merge_of_each_part_it_depends_on",
    "#156: blocked: a part does not wait on what its parent waits on":
        "test_c5_a_part_waits_on_what_its_parent_waits_on",
    "#156: blocked: a part that waits on a dropped one goes on":
        "test_c5_a_part_that_waits_on_a_dropped_one_says_who_repairs_it",
    "#156: blocked: a part of a record nobody can read waits on nothing":
        "test_c5_a_part_of_a_record_that_cannot_be_read_is_refused",
    "#156: blocked: a ticket waits on the parent's branch and not on its parts'":
        "test_c5_a_ticket_waits_on_every_part_of_the_one_it_waits_on",
    "#156: blocked: a ticket waits on the parent's merge and not on its parts'":
        "test_c5_a_ticket_waits_on_every_part_of_the_one_it_waits_on",
    "#156: blocked: under issue the parent's closed issue ends its parts":
        "test_c5_under_issue_the_parents_issue_is_closed_and_so_is_each_part",
    "#156: classify: a part is no ticket":
        "test_c5_a_part_leaves_classify_with_its_parents_tier_title_and_autonomy",
    "#156: classify: a part that is over starts again":
        "test_c5_what_is_no_open_part_does_not_leave_classify",
    "#156: classify: a part takes another tier or autonomy":
        "test_c5_the_hook_holds_a_part_to_its_parents_record_too",
    "#156: classify: the helper does not fill what the parent's record says":
        "test_c5_a_part_leaves_classify_with_its_parents_tier_title_and_autonomy",
    "#156: classify: the helper writes the parent's title over the one it was given":
        "test_c5_a_part_that_waits_is_said_to_a_person_and_stops_a_run",
    "#156: parent: it moves while a part is open":
        "test_c5_the_parent_makes_no_move_but_its_pause_while_a_part_is_open",
    "#156: parent: its pause is refused":
        "test_c5_the_parent_makes_no_move_but_its_pause_while_a_part_is_open",
    "#156: parent: an edge stamped with a part's ID moves it":
        "test_c5_the_parent_makes_no_move_but_its_pause_while_a_part_is_open",
    "#156: parent: another clone classifies it again":
        "test_c5_the_parent_makes_no_move_but_its_pause_while_a_part_is_open",
    "#156: parent: once its parts are over it takes their code":
        "test_c5_once_no_part_is_open_the_parent_ends_and_has_no_code",
    "#156: parent: a registry nobody could ask lets it move":
        "test_c5_a_ticket_not_split_by_part_moves_as_before",
    "#156: parent: the hook does not hold it":
        "test_c5_the_helper_and_the_hook_hold_the_parent",
    "#156: parent: the helper does not hold it":
        "test_c5_the_helper_and_the_hook_hold_the_parent",
    "#156: parent: a run starts on it":
        "test_c5_no_run_starts_on_the_parent",
    "#156: list: a part has the parent's ID and phase":
        "test_c5_the_list_has_a_row_for_each_part_with_its_own_phase",
    "#156: list: a finished part is asked about until they all are":
        "test_c5_the_list_has_a_row_for_each_part_with_its_own_phase",
    "#156: park: a part's park marks no row":
        "test_c5_a_parked_part_is_marked_in_its_row_of_the_parents_record",
    "#156: park: the parent's park marks the first part of its repository":
        "test_c5_the_parents_own_park_works_and_says_that_no_row_shows_it",
    "#156: prd: a part's criteria are counted from AC-01":
        "test_c5_a_parts_prd_has_exactly_the_criteria_of_its_row",
    "#156: prd: a part may leave a criterion of its row out":
        "test_c5_a_parts_prd_has_exactly_the_criteria_of_its_row",
    "#156: prd: a part may take a criterion of another":
        "test_c5_a_parts_prd_has_exactly_the_criteria_of_its_row",
    "#156: prd: a part whose record cannot be read passes":
        "test_c5_a_registry_nobody_can_read_passes_no_parts_prd",
    "#156: prd: the letter of a part's change is a capital":
        "test_c5_a_parts_prd_has_exactly_the_criteria_of_its_row",
    "#156: verify: a part's branch is judged as no family":
        "test_c5_verify_asks_the_merge_of_each_part_a_part_depends_on",
    "#156: verify: a part done is judged by the parent's merge":
        "test_c5_verify_fails_the_parent_while_a_part_is_open",
    "#156: verify: the parent passes with a part open":
        "test_c5_verify_fails_the_parent_while_a_part_is_open",
    "#156: verify: the receipts are computed again before the registry is fetched":
        "test_c5_verify_reads_the_row_of_a_part_it_had_never_fetched",
    "#156: verify: no contract's test is looked for":
        "test_c5_verify_on_a_parts_branch_runs_every_check_of_it",
    "#156: verify: a contract's test that is not there passes":
        "test_c5_verify_wants_the_test_of_a_contract_where_it_is_owned_and_used",
    "#156: verify: a contract's test that is skipped passes":
        "test_c5_verify_wants_the_test_of_a_contract_where_it_is_owned_and_used",
    "#156: verify: a contract's test is read outside the checkout":
        "test_c5_verify_reads_no_test_outside_the_checkout",
    "#156: verify: a contract of another repository has its test here":
        "test_c5_verify_says_the_contract_of_another_repository_or_still_to_merge",
    "#156: verify: a contract whose owner has not merged has its test here":
        "test_c5_verify_says_the_contract_of_another_repository_or_still_to_merge",
    "#156: drop: a criterion may be left with nobody":
        "test_c6_a_part_is_dropped_only_with_a_destination_for_each_criterion",
    "#156: drop: what is given is not written in the other part":
        "test_c6_a_part_is_dropped_only_with_a_destination_for_each_criterion",
    "#156: drop: a person's reason is not written":
        "test_c6_a_part_is_dropped_only_with_a_destination_for_each_criterion",
    "#156: drop: a criterion may have two destinations":
        "test_c6_a_destination_that_is_none_is_refused",
    "#156: drop: another part's criterion may be given":
        "test_c6_a_destination_that_is_none_is_refused",
    "#156: drop: a criterion may go to what is no other open part":
        "test_c6_a_destination_that_is_none_is_refused",
    "#156: drop: a criterion may go to a part that is over":
        "test_c6_a_criterion_is_not_given_to_a_part_that_is_over",
    "#156: drop: a reason may be empty or hold a `|`":
        "test_c6_a_destination_that_is_none_is_refused",
    "#156: drop: a part goes over the ceiling with no reason":
        "test_c6_a_part_that_grows_over_the_ceiling_needs_its_reason",
    "#156: drop: a part that has its reason is asked for another":
        "test_c6_a_part_that_grows_over_the_ceiling_needs_its_reason",
    "#156: drop: a reason nobody needs is passed over":
        "test_c6_a_part_that_grows_over_the_ceiling_needs_its_reason",
    "#156: drop: the organization's ceiling is not read":
        "test_c6_the_ceiling_of_a_drop_is_the_organizations",
    "#156: drop: a run drops a criterion":
        "test_c6_a_run_gives_a_criterion_to_a_part_and_drops_none",
    "#156: drop: a run gives no criterion away":
        "test_c6_a_run_gives_a_criterion_to_a_part_and_drops_none",
    "#156: drop: a contract an open part uses is left with no owner":
        "test_c6_a_part_that_owns_what_an_open_part_uses_is_not_dropped",
    "#156: drop: a contract only parts that are over use holds its owner":
        "test_c6_a_contract_nobody_open_uses_goes_with_its_owner_and_its_reasons",
    "#156: drop: the reasons of a contract that went are left behind":
        "test_c6_a_contract_nobody_open_uses_goes_with_its_owner_and_its_reasons",
    "#156: drop: what waited on the part waits for a merge that never comes":
        "test_c6_what_waited_on_a_dropped_part_waits_on_who_took_its_criteria",
    "#156: drop: what waited on the part does not wait on who took its criteria":
        "test_c6_what_waited_on_a_dropped_part_waits_on_who_took_its_criteria",
    "#156: drop: its flags are passed over with another status":
        "test_c6_the_flags_of_a_drop_go_with_nothing_else",
    "#156: contract: a run corrects one":
        "test_c6_only_a_person_corrects_a_contract_that_is_there",
    "#156: contract: one is corrected with no change":
        "test_c6_a_correction_that_says_nothing_or_breaks_the_record_is_refused",
    "#156: contract: one is corrected with no reason":
        "test_c6_a_correction_that_says_nothing_or_breaks_the_record_is_refused",
    "#156: contract: its new owner may be over":
        "test_c6_a_correction_that_says_nothing_or_breaks_the_record_is_refused",
    "#156: contract: the same correction is written again":
        "test_c6_a_contract_is_corrected_in_the_one_row_every_part_reads",
    "#156: contract: why it was corrected is not written":
        "test_c6_a_contract_is_corrected_in_the_one_row_every_part_reads",
    "#156: contract: a part that is over is not told apart":
        "test_c6_a_contract_is_corrected_in_the_one_row_every_part_reads",
    "#156: drop: a contract's name runs in the command that is copied":
        "test_c6_a_contracts_name_cannot_run_in_the_command_it_is_named_in",
    "#156: config: the ceiling with no config is another":
        "test_156_the_ceiling_of_a_part_is_seven_or_what_the_organization_says",
    "#156: scope: two lines of one name are read as one":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: scope: a module named twice is two":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: scope: the template's line says a module":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: scope: an empty name is a module":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: scope: a line that goes on is cut where it breaks":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: scope: a line in a code fence says the modules":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: scope: a line of any section says the modules":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: size: the limits are not those of the ticket's config":
        "test_c3_the_limits_are_the_organizations",
    "#156: size: limits nobody can read are the defaults":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: size: as many criteria as the limit are over it":
        "test_c3_a_prd_under_both_limits_goes_to_plan_as_before",
    "#156: size: as many modules as the limit are over it":
        "test_c3_a_prd_under_both_limits_goes_to_plan_as_before",
    "#156: size: no number of modules is over the limit":
        "test_c3_over_either_limit_the_helper_refuses_plan_naming_both_answers",
    "#156: size: a ticket no registry gave is asked":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: size: a ticket of a PRD in one file is asked":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: size: a fix is asked":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: size: a DOC or a TASK is not asked":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: config: how many modules with no config is another":
        "test_156_a_ticket_touches_three_modules_or_what_the_organization_says",
    "#156: prd: a change in DEFINE says no modules and passes":
        "test_c3_a_change_in_define_says_its_modules_in_one_line_of_its_impact",
    "#156: prd: the change of a fix owes its modules":
        "test_c3_only_define_asks_for_the_modules_and_never_of_a_fix",
    "#156: prd: a ticket past DEFINE is asked for its modules":
        "test_c3_only_define_asks_for_the_modules_and_never_of_a_fix",
    "#156: prd: a state nobody can read is past DEFINE":
        "test_c3_only_define_asks_for_the_modules_and_never_of_a_fix",
    "#156: prd: the warning takes a line nobody gave for a person's":
        "test_c3_the_validator_names_the_limit_passed_and_the_persons_reason",
    "#156: prd: the warning does not show the person's reason":
        "test_c3_the_validator_names_the_limit_passed_and_the_persons_reason",
    "#156: prd: the warning asks a part for a split":
        "test_c4_the_whole_flow_from_one_prd_to_the_end_of_its_parent",
    "#156: gate: the helper does not hold the size":
        "test_c3_over_either_limit_the_helper_refuses_plan_naming_both_answers",
    "#156: gate: the hook does not hold the size":
        "test_c3_over_a_limit_the_hook_refuses_plan_too",
    "#156: gate: an edge that passes `define` is asked for the size":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: gate: an edge that does not claim `define` is asked for the size":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: gate: a size nobody knows is under the limits":
        "test_c3_the_gate_asks_only_the_ticket_whose_size_define_decides",
    "#156: gate: a reason written by hand keeps the ticket whole":
        "test_c3_a_line_nobody_gave_opens_nothing",
    "#156: gate: a run is told it may keep the ticket whole":
        "test_c4_a_run_that_does_not_split_gets_no_plan_and_cannot_keep_it_whole",
    "#156: keep: any record of the journal witnesses any reason":
        "test_c3_a_line_nobody_gave_opens_nothing",
    "#156: keep: a run keeps the ticket whole":
        "test_c3_what_cannot_be_kept_whole_is_refused",
    "#156: keep: a part is told that it is no ticket":
        "test_c3_what_cannot_be_kept_whole_is_refused",
    "#156: keep: a reason is empty or writes a line of its own":
        "test_c3_a_reason_that_is_none_is_refused",
    "#156: keep: a ticket past DEFINE is kept whole":
        "test_c3_what_cannot_be_kept_whole_is_refused",
    "#156: keep: a ticket whose size is not asked is kept whole":
        "test_c3_what_cannot_be_kept_whole_is_refused",
    "#156: keep: a split ticket is kept whole":
        "test_c3_what_cannot_be_kept_whole_is_refused",
    "#156: keep: a ticket under both limits is kept whole":
        "test_c3_what_cannot_be_kept_whole_is_refused",
    "#156: keep: a proposal is written through a symlink":
        "test_c3_what_cannot_be_kept_whole_is_refused",
    "#156: keep: it goes with a plan or a check":
        "test_c3_a_reason_that_is_none_is_refused",
    "#156: keep: a second reason is written beside the first":
        "test_c3_another_reason_takes_the_place_of_the_first",
    "#156: keep: the proposal stays changed when the journal cannot be written":
        "test_c3_a_reason_the_journal_cannot_witness_is_not_in_the_prd",
    "#156: keep: nobody is told to validate the change again":
        "test_c3_the_persons_reason_is_in_the_prd_and_opens_plan_once_validated",
    "#156: box: the limits passed are not shown":
        "test_c3_the_box_of_a_split_says_which_limits_are_passed",
    "#156: box: nobody is told that the modules are not said":
        "test_c3_the_box_says_when_the_prd_does_not_name_its_modules",
    "#156: box: the pause to take is not printed":
        "test_c3_the_split_of_an_approved_prd_ends_with_the_pause_to_take",
    "#156: rules: the size has a box and a question of its own":
        "test_c3_the_split_is_in_the_box_that_approves_the_prd_and_nothing_else_asks",
    "#156: rules: the box over a limit asks twice":
        "test_c3_the_split_is_in_the_box_that_approves_the_prd_and_nothing_else_asks",
    "#156: run: nobody tells DEFINE to split alone":
        "test_c4_the_prompt_of_define_says_to_split_with_no_question",
    "#156: run: a part or a fix is told to split":
        "test_c4_only_a_ticket_whose_size_is_asked_is_told_to_split",
    "#156: run: every phase is told to split":
        "test_c4_only_a_ticket_whose_size_is_asked_is_told_to_split",
    "#156: run: a ticket that was split is closed":
        "test_c4_a_run_over_a_limit_ends_split_and_paused_with_nothing_asked",
    "#156: run: a record nobody can read is a closed ticket's":
        "test_c4_a_run_that_finds_its_ticket_closed_says_so",
    "#156: run: the split ticket's state is gone before the run reads it":
        "test_c4_a_run_over_a_limit_ends_split_and_paused_with_nothing_asked",
    "#156: pause: one that announces a split nobody wrote is taken":
        "test_c4_a_pause_that_announces_a_split_nobody_wrote_is_refused",
    "#156: pause: a ticket of a PRD in one file is asked for its record":
        "test_c4_a_pause_that_announces_a_split_nobody_wrote_is_refused",
    "#156: pause: an ID no registry gave is asked for its record":
        "test_c4_a_pause_that_announces_a_split_nobody_wrote_is_refused",
    "#156: pause: a registry nobody could ask has the split":
        "test_c4_a_pause_that_announces_a_split_nobody_wrote_is_refused",
}


def faults_and_rules_agree(prefix, rules):
    """Each fault of `mutate.py` whose label starts with `prefix` is in `rules`, with the test that
    kills it, and nothing else is."""
    spec = importlib.util.spec_from_file_location(
        "mutate_of_rules", os.path.join(ROOT, "scripts", "mutate.py"))
    mutate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mutate)
    mine = {label for label, _ in mutate.MUTATIONS if label.startswith(prefix)}
    assert mine == set(rules), "only in one of the two lists: %s" % (mine ^ set(rules))
    # The line that says what catches it names the same test, and the reader of
    # the lines refuses one that is not in the tree.
    lines = mutate.read_catchers()
    for name, test in rules.items():
        caught = [c.what for c in lines.get(name, [])]
        assert len(caught) == 1 and caught[0].endswith(".py::" + test), "%s: %s" % (name, caught)


def test_156_every_rule_has_a_mutation_and_the_test_that_kills_it():
    faults_and_rules_agree("#156: ", RULES_156)


def test_156_the_tests_reach_no_forge_no_network_and_no_model():
    parts, define = _source("test_split_parts.py"), _source("test_split_define.py")
    assert "from fakecli import FakeCLI" in parts
    # The flow's `gh` is the fake of the parts' tests, and its tool the fixtures'.
    assert re.search(r"from test_split_parts import \([^)]*\bforge\b", define)
    assert '"fixtures", "fake_tool.py"' in define
    # Both forges are fakes: an Azure DevOps part asks the `az` of `fakecli.py`.
    assert "from fakecli import FakeCLI" in define and '.add("az", ' in define
    for text in (parts, define):
        assert "from blockers_kit import" in text
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|codex|copilot|gemini)["']""", text)
        assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "ANTHROPIC", "https?://")),
                             text)
    # A test for each criterion of #156; C8 is this file's.
    for n in range(1, 8):
        assert "\ndef test_c%d_" % n in parts + define, "no test for C%d" % n


def test_c8_each_part_of_156_has_its_faults_and_the_whole_flow_its_test():
    define = {name for name, test in RULES_156.items()
              if "\ndef %s(" % test in _source("test_split_define.py")}
    for kind in ("scope", "size", "prd", "gate", "keep", "box", "rules", "run", "pause"):
        assert any(name.startswith("#156: %s: " % kind) for name in define), "no fault of " + kind
    assert "\ndef test_c4_the_whole_flow_from_one_prd_to_the_end_of_its_parent(" in _source(
        "test_split_define.py")


# The rules of #157 (`daw whole`: P1, #279; P2, #280; P3, #281; P4, #282), each with the fault
# that breaks it and the test that goes red.
RULES_157 = {
    "#157: merges: one page is every merge":
        "test_157_github_lists_every_merge_of_the_ticket_from_both_pages",
    "#157: merges: one with no commit is left out":
        "test_157_github_a_failure_or_a_merge_with_no_commit_is_no_verdict",
    "#157: merges: a page gh could not give has none":
        "test_157_github_a_failure_or_a_merge_with_no_commit_is_no_verdict",
    "#157: merges: of a wrong shape az answers, the rest is every merge":
        "test_157_azure_a_failure_or_a_merge_with_no_commit_is_no_verdict",
    "#157: merges: a pull request that was closed is a merge":
        "test_157_github_lists_every_merge_of_the_ticket_from_both_pages",
    "#157: test: a file nobody could read does not have it":
        "test_c7_a_test_file_nobody_can_read_is_no_verdict_and_never_missing",
    "#157: verify: a contract's test nobody could read fails":
        "test_c7_a_test_file_nobody_can_read_is_no_verdict_and_never_missing",
    "#157: record: one by repository may be closed":
        "test_c1_only_a_record_by_part_has_them",
    "#157: record: one by repository may have results":
        "test_c1_only_a_record_by_part_has_them",
    "#157: record: closed may be any word":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: what is not closed does not say so":
        "test_c1_every_criterion_met_closes_the_parent_and_records_each",
    "#157: record: closed is lost on the next write":
        "test_c1_every_criterion_met_closes_the_parent_and_records_each",
    "#157: record: the results are lost on the next write":
        "test_c1_every_criterion_met_closes_the_parent_and_records_each",
    "#157: record: a result's cell may drive the terminal":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a result may be of no criterion":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a criterion may have two results":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a result's test may name none":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a result may be any word":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a result may be of no repository":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a result may be of no commit":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a result may rest on no merge":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a result may rest on the merge of no part":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: record: a merge that does not parse is passed over":
        "test_c1_a_whole_that_breaks_a_rule_is_refused_by_line",
    "#157: standing: a criterion with no result is no reason":
        "test_c1_with_a_part_in_another_repository_it_records_its_own_and_does_not_close",
    "#157: standing: a criterion not met is no reason":
        "test_c1_a_criterion_that_fails_is_recorded_and_the_parent_stays_open",
    "#157: standing: another repository answers for a part":
        "test_c1_standing_says_what_is_missing_and_what_is_not_met",
    "#157: standing: a dropped part is still to answer":
        "test_c1_a_dropped_part_is_asked_nothing_and_its_criteria_are_who_took_thems",
    "#157: result: a test outside the checkout is run":
        "test_c1_a_test_that_is_not_there_or_is_skipped_is_never_run",
    "#157: result: a test that is not there is run":
        "test_c1_a_test_that_is_not_there_or_is_skipped_is_never_run",
    "#157: result: a test skipped in its source is run":
        "test_c1_a_test_that_is_not_there_or_is_skipped_is_never_run",
    "#157: result: a test nobody could read is run":
        "test_c7_a_test_file_nobody_can_read_is_no_verdict_and_never_missing",
    "#157: result: a command that does not parse is a failure":
        "test_c7_a_command_that_cannot_start_is_no_verdict",
    "#157: result: a command that cannot start is a failure":
        "test_c7_a_command_that_cannot_start_is_no_verdict",
    "#157: result: a test that did not end failed":
        "test_c1_a_test_that_does_not_end_is_timed_out",
    "#157: result: a runner that found no test failed":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: an exit 0 hides that nothing ran":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: any exit is met":
        "test_c1_a_criterion_that_fails_is_recorded_and_the_parent_stays_open",
    "#157: result: a skip of unittest is met":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: a go package with no test to run ran one":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: a skip of go is met":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: a summary in colour is not read":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: jest and vitest that found none ran one":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: what jest counts in all ran":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: what pytest left out ran":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: result: a summary with one that passed is a skip":
        "test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran",
    "#157: refused: a part's own ID is no ticket at all":
        "test_c1_what_has_no_parts_here_is_refused",
    "#157: refused: a record that is not by part is looked at":
        "test_c1_what_has_no_parts_here_is_refused",
    "#157: refused: a ticket with a part open is looked at":
        "test_c1_an_open_part_is_refused_with_the_commands_that_end_it",
    "#157: refused: a repository's name has to be written alike":
        "test_c1_the_repository_is_compared_without_case",
    "#157: refused: a checkout that is not the tip is looked at":
        "test_c1_a_checkout_that_is_not_the_tip_or_not_clean_is_refused",
    "#157: refused: a checkout with edits is looked at":
        "test_c1_a_checkout_that_is_not_the_tip_or_not_clean_is_refused",
    "#157: refused: a file the person's git hides is no edit":
        "test_c1_a_checkout_that_is_not_the_tip_or_not_clean_is_refused",
    "#157: refused: a part with no merge is looked at":
        "test_c1_a_part_with_no_merge_is_refused",
    "#157: refused: a part merged into another branch is looked at":
        "test_c1_a_part_merged_only_into_another_branch_is_refused",
    "#157: no verdict: a forge silent on the tip is a refusal":
        "test_c7_a_forge_that_cannot_be_asked_is_no_verdict",
    "#157: no verdict: a forge silent on a merge is no merge":
        "test_c7_a_forge_that_cannot_be_asked_is_no_verdict",
    "#157: no verdict: a shallow clone says that a part did not merge":
        "test_c7_a_shallow_clone_does_not_say_that_a_part_did_not_merge",
    "#157: no verdict: a change nobody can read names no test":
        "test_c7_a_change_nobody_can_read_is_no_verdict",
    "#157: no verdict: with no test command every test is met":
        "test_c7_with_no_test_command_there_is_no_verdict",
    "#157: no verdict: of two tests of a criterion the first is its own":
        "test_c7_a_criterion_that_names_two_tests_or_one_no_cell_holds_is_no_verdict",
    "#157: no verdict: a test no cell can hold is run first":
        "test_c7_a_criterion_that_names_two_tests_or_one_no_cell_holds_is_no_verdict",
    "#157: no verdict: a Spec nobody can read marks no level":
        "test_c7_a_spec_nobody_can_read_says_no_level",
    "#157: no verdict: a person git does not know waits for the tests":
        "test_c7_no_identity_to_write_as_stops_it_before_a_test_runs",
    "#157: level: every test runs with the command of none":
        "test_c1_a_test_runs_with_the_command_of_the_level_its_spec_marks",
    "#157: level: a test its Spec names alone has none":
        "test_c1_a_test_runs_with_the_command_of_the_level_its_spec_marks",
    "#157: level: a fix-plan marks none":
        "test_c1_a_test_runs_with_the_command_of_the_level_its_spec_marks",
    "#157: run: a criterion that names no test is met":
        "test_c1_a_criterion_with_no_test_line_is_missing_and_never_passed_over",
    "#157: run: a test two criteria share runs twice":
        "test_c1_each_test_runs_once_and_alone_and_two_criteria_share_it",
    "#157: write: a checkout that moved is written of":
        "test_c1_a_checkout_that_moved_while_the_tests_ran_proves_nothing",
    "#157: write: rows that changed are written over":
        "test_c1_rows_that_changed_while_the_tests_ran_are_not_written_over",
    "#157: write: what a part waits on may change under it":
        "test_c1_rows_that_changed_while_the_tests_ran_are_not_written_over",
    "#157: write: one another run closed is written over":
        "test_c1_a_record_closed_meanwhile_is_left_as_it_is",
    "#157: write: the last repository to check leaves it open":
        "test_c5_the_last_repository_checked_closes_it",
    "#157: write: it closes with a criterion not met":
        "test_c1_a_criterion_that_fails_is_recorded_and_the_parent_stays_open",
    "#157: write: the results of another repository are lost":
        "test_c5_the_last_repository_checked_closes_it",
    "#157: write: the result of a criterion nobody has is kept":
        "test_c1_the_rows_of_criteria_no_part_has_go",
    "#157: write: the criteria another part took have two results":
        "test_c1_the_rows_of_criteria_no_part_has_go",
    "#157: write: a closed one is looked at again":
        "test_c1_every_criterion_met_closes_the_parent_and_records_each",
    "#157: said: what a test prints drives the terminal":
        "test_c1_what_a_test_prints_cannot_drive_the_terminal",
    "#157: said: a criterion not met exits 0":
        "test_c1_a_criterion_that_fails_is_recorded_and_the_parent_stays_open",
    "#157: standing: a result from before a later merge stands":
        "test_c6_a_close_is_refused_for_what_was_checked_before_a_later_merge",
    "#157: standing: an old result that is not met is no older":
        "test_c6_standing_says_each_merge_a_result_did_not_have",
    "#157: standing: the merge of another part makes no result old":
        "test_c6_a_close_is_refused_for_what_was_checked_before_a_later_merge",
    "#157: standing: a part a result did not know of is no news":
        "test_c6_standing_says_each_merge_a_result_did_not_have",
    "#157: merges: what a dropped part merged is asked":
        "test_c5_the_walk_ends_when_every_part_is_done_or_dropped",
    "#157: close: one with a part open closes":
        "test_c5_what_has_nothing_to_close_is_refused",
    "#157: close: one whose parts were all dropped closes":
        "test_c5_what_has_nothing_to_close_is_refused",
    "#157: close: a closed one is asked about again":
        "test_c5_a_close_from_what_is_recorded_runs_nothing",
    "#157: close: the forge is not asked again what merged":
        "test_c5_a_forge_that_does_not_answer_closes_nothing",
    "#157: close: what is missing does not stop it":
        "test_c5_a_close_is_refused_naming_the_repository_with_no_result",
    "#157: close: one thing that is missing is named, and not the rest":
        "test_c5_a_close_is_refused_naming_the_repository_with_no_result",
    "#157: close: a record whose parts changed is closed":
        "test_c5_a_record_that_changed_while_the_forge_was_asked_is_not_closed",
    "#157: close: what it asks is the record it read first":
        "test_c5_a_record_that_changed_while_the_forge_was_asked_is_not_closed",
    "#157: close: stopped stays in what is closed":
        "test_c5_a_close_takes_off_why_it_was_stopped",
    "#157: close: the flag runs the tests":
        "test_c5_a_close_from_what_is_recorded_runs_nothing",
    "#157: unchecked: a closed one still waits for its check":
        "test_c5_only_a_ticket_whose_parts_are_over_waits_for_its_check",
    "#157: unchecked: one with a part open waits for its check":
        "test_c5_only_a_ticket_whose_parts_are_over_waits_for_its_check",
    "#157: unchecked: one whose parts were all dropped waits for its check":
        "test_c5_only_a_ticket_whose_parts_are_over_waits_for_its_check",
    "#157: unchecked: what is missing nowhere is asked of a repository":
        "test_c5_a_reason_of_no_repository_names_none",
    "#157: walk: what nobody checked is ready to close":
        "test_280_parts_all_over_and_not_closed_are_unchecked_and_nothing_else_is",
    "#157: walk: it does not ask whether a split was checked":
        "test_c5_until_it_is_closed_every_reader_says_what_is_missing",
    "#157: walk: a forge silent on the merges is no later merge":
        "test_c5_the_walk_gives_no_verdict_when_the_merges_cannot_be_read",
    "#157: walk: a later merge is not said":
        "test_c6_a_close_is_refused_for_what_was_checked_before_a_later_merge",
    "#157: walk: a part with no merge is not said":
        "test_c5_the_walk_says_a_part_the_forge_has_no_merge_of",
    "#157: parent: merged and not checked, it ends":
        "test_c5_until_its_parts_are_checked_together_the_parent_takes_its_pause_alone",
    "#157: run: merged and not checked, a part is next":
        "test_c5_until_it_is_closed_every_reader_says_what_is_missing",
    "#157: reopen: what is not met opens no part":
        "test_c2_a_criterion_not_met_opens_one_more_part_with_it_alone",
    "#157: reopen: the criteria that were met beside it move too":
        "test_c2_every_criterion_not_met_goes_to_the_one_part_in_order",
    "#157: reopen: the new part waits on another":
        "test_c2_reopen_takes_the_letter_after_the_last_and_waits_on_nobody",
    "#157: reopen: the new part is in another repository":
        "test_c2_with_a_part_in_another_repository_the_new_one_is_in_this",
    "#157: reopen: the letter is the number of the parts":
        "test_c2_reopen_takes_the_letter_after_the_last_and_waits_on_nobody",
    "#157: reopen: a letter follows z":
        "test_c4_reopen_stops_after_two_or_with_no_letter_left",
    "#157: reopen: the reason of the new part is not written":
        "test_c2_a_criterion_not_met_opens_one_more_part_with_it_alone",
    "#157: reopen: the parts opened before are not counted":
        "test_c2_what_fails_again_opens_a_second_part",
    "#157: reopen: a third part opens":
        "test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why",
    "#157: write: stopped stays once every criterion is met":
        "test_c4_a_fix_merged_after_closes_it_and_stopped_goes",
    "#157: write: stopped goes with another repository's criterion not met":
        "test_c4_with_what_another_repository_did_not_meet_it_is_stopped_still",
    "#157: standing: stopped holds the parent alone":
        "test_c4_standing_says_it_is_stopped_last_and_never_alone",
    "#157: standing: nobody says that it is stopped":
        "test_c4_standing_says_it_is_stopped_last_and_never_alone",
    "#157: park: a stopped parent is not parked":
        "test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why",
    "#157: park: one that cannot be made reads as nothing written":
        "test_c4_a_park_that_cannot_be_made_never_hides_what_was_written",
    "#157: park: one there is already is written over":
        "test_c4_asked_again_it_writes_nothing_and_leaves_the_park_there_is",
    "#157: park: whether it is parked is this clone's copy to say":
        "test_c4_a_parent_parked_for_something_else_stays_so",
    "#157: park: this checkout moves to the parent's branch":
        "test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why",
    "#157: park: a branch on origin alone is not found":
        "test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why",
    "#157: park: the temporary worktree stays":
        "test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why",
    "#157: record: one by repository may have parts the check opened":
        "test_c1_only_a_record_by_part_has_them",
    "#157: record: one by repository may be stopped":
        "test_c1_only_a_record_by_part_has_them",
    "#157: record: the parts the check opened are lost on the next write":
        "test_c1_every_other_writer_keeps_them",
    "#157: record: stopped is lost on the next write":
        "test_c1_every_other_writer_keeps_them",
    "#157: record: stopped may drive the terminal":
        "test_c4_a_stopped_that_is_not_one_plain_line_is_refused",
    "#157: record: the check may have opened what is no part":
        "test_c2_a_record_with_opened_parts_that_breaks_a_rule_is_refused",
    "#157: record: the check may have opened one part twice":
        "test_c2_a_record_with_opened_parts_that_breaks_a_rule_is_refused",
    "#157: record: the check may have opened three":
        "test_c2_a_record_with_opened_parts_that_breaks_a_rule_is_refused",
    "#157: record: a done part may take no criterion with none opened":
        "test_c2_a_record_with_opened_parts_that_breaks_a_rule_is_refused",
    "#157: record: an open part may take no criterion once one was opened":
        "test_c2_a_record_with_opened_parts_that_breaks_a_rule_is_refused",
    "#157: notes: why the part was opened is not said":
        "test_c2_notes_of_the_part_say_why_it_was_opened",
    "#157: notes: a part is told the reasons of others":
        "test_c2_notes_of_the_part_say_why_it_was_opened",
    "#157: said: the part that was opened is not named":
        "test_c2_a_criterion_not_met_opens_one_more_part_with_it_alone",
    "#157: refused: a ticket with no record is one not split":
        "test_c1_what_has_no_parts_here_is_refused",
    "#157: refused: what is no ticket is asked of the registry":
        "test_c1_what_has_no_parts_here_is_refused",
    "#157: refused: a ticket with no part here is looked at":
        "test_c1_what_has_no_parts_here_is_refused",
    "#157: no verdict: an origin no forge has is a refusal":
        "test_c7_an_origin_on_no_forge_is_no_verdict",
    "#157: reopen: the part opens on the record it read first":
        "test_c2_a_push_that_lost_its_race_opens_it_on_the_new_tip",
    "#157: flow: a split is written with no test of the whole flow":
        "test_c3_only_a_doc_ticket_is_split_with_no_test_of_the_whole_flow",
    "#157: flow: a DOC ticket owes the test of the whole flow":
        "test_c3_only_a_doc_ticket_is_split_with_no_test_of_the_whole_flow",
    "#157: flow: the one a DOC ticket names is not looked at":
        "test_c3_only_a_doc_ticket_is_split_with_no_test_of_the_whole_flow",
    "#157: flow: any part may carry it":
        "test_c3_a_plan_whose_flow_is_not_the_last_parts_is_refused",
    "#157: flow: what a part waits on through another does not count":
        "test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent",
    "#157: flow: any key goes in the one of a plan":
        "test_c3_a_plan_whose_flow_is_not_the_last_parts_is_refused",
    "#157: flow: the split does not write it":
        "test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent",
    "#157: flow: the box does not show who carries it":
        "test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent",
    "#157: flow: DEFINE is not told to name one":
        "test_c3_the_documents_say_a_plan_that_daw_split_takes",
    "#157: flow: one by repository may have it":
        "test_c1_only_a_record_by_part_has_them",
    "#157: flow: what is no part may carry it":
        "test_282_a_flow_that_breaks_a_rule_is_refused",
    "#157: flow: a part that was dropped may carry it":
        "test_282_a_flow_that_breaks_a_rule_is_refused",
    "#157: flow: a part with no criterion may carry it":
        "test_282_a_flow_that_breaks_a_rule_is_refused",
    "#157: flow: its test may drive the terminal":
        "test_282_a_flow_that_breaks_a_rule_is_refused",
    "#157: flow: its test may name none":
        "test_282_a_flow_that_breaks_a_rule_is_refused",
    "#157: flow: it is lost on the next write":
        "test_c1_every_other_writer_keeps_them",
    "#157: flow: a result of it needs no line":
        "test_282_a_flow_that_breaks_a_rule_is_refused",
    "#157: flow: it may have two results":
        "test_282_a_flow_that_breaks_a_rule_is_refused",
    "#157: flow: it stays with the part that was dropped":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: of several the first letter takes it over":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: a part another waits on takes it over":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: a done part takes it over before an open one":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: a done part of any repository takes it over":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: a repository written another way is another":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: a done part left with no criterion takes it over":
        "test_c3_a_done_part_left_with_no_criterion_does_not_take_the_flow_over",
    "#157: flow: what came of it stays when it goes":
        "test_c3_with_no_part_left_to_carry_it_the_flow_goes_with_what_came_of_it",
    "#157: flow: who carries it after a drop merges before another":
        "test_c3_the_part_that_carries_it_is_the_last_one_after_any_drop",
    "#157: flow: what a part that is over waited on is waited on still":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: who carries it waits twice on what it waited on":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: a drop does not say who carries it":
        "test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left",
    "#157: flow: a drop does not say that it goes":
        "test_c3_with_no_part_left_to_carry_it_the_flow_goes_with_what_came_of_it",
    "#157: flow: it keeps no parent open":
        "test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent",
    "#157: flow: the repository of another part answers for it":
        "test_282_standing_asks_the_flow_of_the_repository_of_the_part_that_carries_it",
    "#157: flow: its test is not run":
        "test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent",
    "#157: flow: it is run where no part carries it":
        "test_c3_the_flow_of_another_repository_is_asked_there_and_kept",
    "#157: flow: its result goes before the criteria":
        "test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent",
    "#157: flow: the level its own part marks is not the first":
        "test_c3_the_flow_runs_once_with_the_command_of_the_level_a_spec_marks",
    "#157: flow: the level another part marked is not asked":
        "test_c3_the_flow_runs_once_with_the_command_of_the_level_a_spec_marks",
    "#157: flow: the first part that marked it says its level":
        "test_c3_the_flow_runs_once_with_the_command_of_the_level_a_spec_marks",
    "#157: flow: one that changed while the tests ran is written over":
        "test_c3_a_flow_that_changed_while_the_tests_ran_is_not_written_over",
    "#157: flow: what another repository answered is lost":
        "test_c3_the_flow_of_another_repository_is_asked_there_and_kept",
    "#157: flow: it is counted as a criterion":
        "test_c3_the_commit_of_the_check_counts_the_criteria_and_not_the_flow",
    "#157: flow: alone, it opens what every part took":
        "test_282_reopen_moves_the_criteria_not_met_and_else_those_of_the_part_with_the_flow",
    "#157: flow: beside a criterion, what its part took opens too":
        "test_282_reopen_moves_the_criteria_not_met_and_else_those_of_the_part_with_the_flow",
    "#157: flow: the reason of the new part does not name it":
        "test_282_reopen_moves_the_criteria_not_met_and_else_those_of_the_part_with_the_flow",
    "#157: flow: the part that opens does not carry it":
        "test_282_reopen_moves_the_criteria_not_met_and_else_those_of_the_part_with_the_flow",
    "#157: flow: it moves to a repository without its test":
        "test_282_reopen_moves_the_criteria_not_met_and_else_those_of_the_part_with_the_flow",
    "#157: flow: nobody says that the part that opened carries it":
        "test_c3_the_whole_flow_that_keeps_failing_stops_as_a_criterion_does",
    "#157: flow: the notes of its part do not say its test":
        "test_c3_the_notes_of_the_part_that_carries_it_say_its_test_and_no_others_do",
    "#157: flow: the notes of every part say its test":
        "test_c3_the_notes_of_the_part_that_carries_it_say_its_test_and_no_others_do",
}


def test_157_every_rule_has_a_mutation_and_the_test_that_kills_it():
    faults_and_rules_agree("#157: ", RULES_157)


def test_157_each_of_its_parts_has_its_faults_and_the_whole_flow_its_test():
    for kind in ("merges", "record", "standing", "result", "refused", "no verdict", "level", "run",
                 "write", "said", "close", "unchecked", "walk", "parent", "reopen", "park", "notes",
                 "flow"):
        assert any(name.startswith("#157: %s: " % kind) for name in RULES_157), "no fault of " + kind
    flow = _source("test_split_whole_flow.py")
    assert "\ndef test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent(" in flow
    # A test for each criterion of #157; C8 is this file's.
    whole = _source("test_split_whole.py") + flow
    for n in range(1, 8):
        assert "\ndef test_c%d_" % n in whole, "no test for C%d" % n


def test_157_the_tests_reach_no_forge_no_network_and_no_model():
    """Local repositories, whose `git` names a forge that only the fake `gh` answers for."""
    whole, flow = _source("test_split_whole.py"), _source("test_split_whole_flow.py")
    for text in (whole, flow):
        assert "from fakecli import FakeCLI" in text and "FakeCLI(tmp_path, monkeypatch)" in text
        assert "from blockers_kit import" in text
        assert not re.search(r"""\[\s*["'](gh|az|opencode|claude|codex|copilot|gemini)["']""", text)
        assert not re.search("|".join(("API" + "_KEY", "GH" + "_TOKEN", "ANTHROPIC", "urllib",
                                       "requests")), text)
        # The one address is the name `origin` is given, and nobody opens it.
        assert set(re.findall(r"https?://[^\s\"']*", text)) <= {"https://github.com/acme/"}
